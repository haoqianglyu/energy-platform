"""/api/runs 近 24 小时超时的修复：99zh 的带值索引 + 接口事务内的兜底参数。以 newco_api 库账号经真实中间件跑。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_runs_cover_idx_db

没设 TEST_DB_DSN 时跳过（scripts/test-db.sh 在服务器上建临时库跑）。
样本写在 2021-03-01（远离其他测试和当前时间），用完删掉。
"""
import os
import pathlib
import shutil
import subprocess
import unittest
from datetime import datetime, timedelta, timezone

DSN = os.environ.get("TEST_DB_DSN")
STATION = "st-demo-01"
METER = "meter-c1"
MIG = pathlib.Path(__file__).resolve().parents[1] / "deploy" / "db" / "init" / "99zh-telemetry-cover-idx.sql"
INDEX = "telemetry_point_time_cover_idx"
T0 = datetime(2021, 3, 1, 0, 0, 0, tzinfo=timezone.utc)
# 每段 10 秒：停、开、停、开 —— 两次启动；窗口从第一段中间开始，窗口起点是停机
PATTERN = [0.0] * 10 + [1e6] * 10 + [0.0] * 10 + [1e6] * 10


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class RunsCoverIdxDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth
        cls.api, cls.auth = api, auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.su.execute("GRANT USAGE ON SCHEMA public TO newco_api")
        cls.su.execute("GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, roles TO newco_api")
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.tok = auth.new_token()
        cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                       "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = 'platform-admin'",
                       (auth.token_hash(cls.tok),))
        cls.su.execute("INSERT INTO point (tenant_id, device_id, key, unit) SELECT d.tenant_id, d.id, 'p_total', 'kW' "
                       "FROM device d JOIN station s ON s.id = d.station_id WHERE s.code = %s AND d.code = %s "
                       "ON CONFLICT (device_id, key) DO NOTHING", (STATION, METER))
        cls.pid, cls.machine = cls.su.execute(
            "SELECT p.id, c.code FROM point p JOIN device m ON m.id = p.device_id JOIN device c ON c.id = m.measures_device_id "
            "JOIN station s ON s.id = m.station_id WHERE s.code = %s AND m.code = %s AND p.key = 'p_total'",
            (STATION, METER)).fetchone()
        cls._wipe()
        for i, v in enumerate(PATTERN):
            cls.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) "
                           "VALUES (%s, 't-demo', %s, %s, 'GOOD', 'GOOD')", (T0 + timedelta(seconds=i), cls.pid, v))

    @classmethod
    def _wipe(cls):
        cls.su.execute("DELETE FROM telemetry WHERE point_id = %s AND time >= %s AND time < %s",
                       (cls.pid, T0 - timedelta(hours=1), T0 + timedelta(hours=1)))

    @classmethod
    def tearDownClass(cls):
        cls._wipe()
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = %s", (cls.auth.token_hash(cls.tok),))
        cls.api.pool = cls._orig_pool
        cls.pool.close()
        cls.su.close()

    def test_index_shape(self):
        """父表上有这个索引、VALID，键是 (point_id, time DESC)，带上 value、quality；样本所在的块上也建了"""
        valid, definition = self.su.execute(
            "SELECT i.indisvalid, pg_get_indexdef(i.indexrelid) FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
            "WHERE c.relname = %s AND c.relnamespace = 'public'::regnamespace", (INDEX,)).fetchone()
        self.assertTrue(valid)
        self.assertIn('(point_id, "time" DESC) INCLUDE (value, quality)', definition)
        on_chunk = self.su.execute(
            "SELECT count(*) FROM pg_indexes x JOIN timescaledb_information.chunks k "
            "  ON k.chunk_schema = x.schemaname AND k.chunk_name = x.tablename "
            "WHERE k.hypertable_name = 'telemetry' AND k.range_start <= %s AND k.range_end > %s "
            "  AND x.indexdef LIKE '%%INCLUDE (value, quality)%%'", (T0, T0)).fetchone()[0]
        self.assertEqual(on_chunk, 1)
        # 旧索引还在：99i 的重排任务和重排策略按名字用它
        self.assertEqual(self.su.execute("SELECT count(*) FROM pg_class WHERE relname = 'telemetry_point_time_idx'").fetchone()[0], 1)

    def test_migration_reruns(self):
        """迁移可重复执行（scripts/migrate.sh 可能重跑）"""
        exe = shutil.which("psql")
        if not exe:
            if os.environ.get("CI"):
                raise RuntimeError("CI 里有 TEST_DB_DSN 但找不到 psql")
            self.skipTest("没有 psql")
        for _ in range(2):
            r = subprocess.run([exe, DSN, "-X", "-q", "-v", "ON_ERROR_STOP=1", "-f", str(MIG)], capture_output=True, text=True,
                               env={**os.environ, "PGCLIENTENCODING": "UTF8"})
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_raw_scan_is_index_only(self):
        """两条查询用到的四列都在索引里：按测点取一段原始数据可以只读索引（少带一列就只能回表，这条会红）。
        数据量小的时候规划器未必选它，所以关掉别的路；这里验的是「能不能」，线上「选不选」靠上线后的 EXPLAIN 核实。"""
        with self.su.transaction():
            for knob in ("enable_seqscan", "enable_bitmapscan", "enable_indexscan"):
                self.su.execute(f"SET LOCAL {knob} = off")
            plan = "\n".join(r[0] for r in self.su.execute(
                "EXPLAIN (COSTS OFF) SELECT time, value, quality FROM telemetry "
                "WHERE point_id = %s AND quality = 'GOOD' AND time >= %s AND time < %s",
                (self.pid, T0, T0 + timedelta(minutes=1))).fetchall())
        self.assertIn("Index Only Scan", plan)
        self.assertIn("point_time_cover_idx", plan)

    def test_runs_endpoint_unchanged(self):
        """接口结果不变：两段运行、两次启动；带着兜底参数以 newco_api 账号能跑通"""
        ms = lambda t: int(t.timestamp() * 1000)  # noqa: E731
        r = self.client.get("/api/runs", params={"station_id": STATION, "machine": self.machine,
                                                 "start": ms(T0 + timedelta(seconds=5)), "end": ms(T0 + timedelta(seconds=40))},
                            cookies={self.auth.COOKIE: self.tok})
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(j["machine"], self.machine)
        self.assertEqual(j["starts"], 2)
        self.assertEqual([(x["start_ms"], x.get("end_ms")) for x in j["runs"]],
                         [(ms(T0 + timedelta(seconds=10)), ms(T0 + timedelta(seconds=20))),
                          (ms(T0 + timedelta(seconds=30)), None)])
        self.assertEqual(j["good_s"], 35.0)
        self.assertEqual(j["run_s"], 20.0)

    def test_tuning_is_transaction_local(self):
        """兜底参数只在本事务内：事务里是 32MB，出了事务连接恢复原值"""
        from newco import api_ai
        with self.pool.connection() as c:
            before = c.execute("SHOW work_mem").fetchone()[0]
        with api_ai.limited(raw_scan=True) as c:
            self.assertEqual(c.execute("SHOW work_mem").fetchone()[0], "32MB")
            self.assertEqual(c.execute("SELECT 1").fetchone()[0], 1)   # 第二项设不上时外层事务也没坏
        with self.pool.connection() as c:
            self.assertEqual(c.execute("SHOW work_mem").fetchone()[0], before)
            self.assertNotEqual(c.execute("SHOW statement_timeout").fetchone()[0], "20s")


if __name__ == "__main__":
    unittest.main()
