"""迁移 99zg（ingest_batch.gateway_id 的 n_distinct 固定为 500）：可重复执行；「最近上报」关联子查询对还没上报过的新网关
走 (gateway_id, ts_recv) 索引，不按时间索引逐行过滤。没设 TEST_DB_DSN 时跳过（CI python-tests 有临时库）。

计划断言用 generic plan（plan_cache_mode = force_generic_plan）：关联子查询里的 g.id 是参数，规划器按 1/n_distinct 估行数，
和生产页面卡住时同一个口径。造数在不提交的事务里（ANALYZE 的统计随事务回滚）。"""
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

DSN = os.environ.get("TEST_DB_DSN")
MIG = Path(__file__).resolve().parent.parent / "deploy" / "db" / "init" / "99zg-ingest-batch-stats.sql"
Q = ("SELECT max(ts_recv) FROM ingest_batch WHERE gateway_id = $1 AND ts_recv > now() - interval '30 days'")


def index_names(node) -> set:
    out = {node["Index Name"]} if "Index Name" in node else set()
    if node.get("Node Type") == "Seq Scan" and node.get("Relation Name") == "ingest_batch":
        out.add("<seq scan>")
    for ch in node.get("Plans", []):
        out |= index_names(ch)
    return out


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class IngestBatchStatsTest(unittest.TestCase):
    def psql(self):
        exe = shutil.which("psql")
        if not exe:
            if os.environ.get("CI"):
                raise RuntimeError("CI 里有 TEST_DB_DSN 但找不到 psql")
            self.skipTest("没有 psql")
        r = subprocess.run([exe, DSN, "-X", "-q", "-v", "ON_ERROR_STOP=1", "-f", str(MIG)], capture_output=True, text=True,
                           timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_idempotent_and_new_gateway_uses_gateway_index(self):
        import psycopg
        self.psql()
        self.psql()   # 重跑不报错
        with psycopg.connect(DSN) as c:
            opts = c.execute("SELECT attoptions FROM pg_attribute WHERE attrelid = 'ingest_batch'::regclass "
                             "AND attname = 'gateway_id'").fetchone()[0]
            self.assertIn("n_distinct=500", opts or [])
            # 一个上报很多的老网关（30 天内 4 万批），新网关一条没有
            c.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, n_rows, ts_recv) "
                      "SELECT 't-zz', 'zz-gw-busy', '00000000-0000-0000-0000-0000000000aa', i, i, 1, "
                      "now() - (i * interval '1 minute') FROM generate_series(1, 40000) i")
            c.execute("ANALYZE ingest_batch")
            c.execute("SET LOCAL plan_cache_mode = force_generic_plan")
            c.execute(f"PREPARE zz_last(text) AS {Q}")
            plan = c.execute("EXPLAIN (FORMAT JSON) EXECUTE zz_last('zz-gw-new')").fetchone()[0]
            plan = plan if isinstance(plan, list) else json.loads(plan)
            used = index_names(plan[0]["Plan"])
            self.assertIn("ingest_batch_gateway_recv_idx", used, used)
            self.assertNotIn("ingest_batch_recv_idx", used, used)
            self.assertNotIn("<seq scan>", used, used)
            self.assertIsNone(c.execute("EXECUTE zz_last('zz-gw-new')").fetchone()[0])
            self.assertIsNotNone(c.execute("EXECUTE zz_last('zz-gw-busy')").fetchone()[0])
            c.rollback()


if __name__ == "__main__":
    unittest.main()
