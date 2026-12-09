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

    def need_psql(self):
        """没有 psql 就跳过——必须在删索引之前调（服务器 test-db.sh 的镜像里没有 psql：先删后跳会把索引弄丢，连累后面的用例）"""
        exe = shutil.which("psql")
        if not exe:
            if os.environ.get("CI"):
                raise RuntimeError("CI 里有 TEST_DB_DSN 但找不到 psql")
            self.skipTest("没有 psql")
        return exe

    def psql(self, *extra):
        # 超时 120 秒：迁移里的 lock_timeout 被误删时，这里报超时失败，而不是整套测试挂住
        return subprocess.run([self.need_psql(), DSN, "-X", "-q", "-v", "ON_ERROR_STOP=1", *extra, "-f", str(MIG)],
                              capture_output=True, text=True, timeout=120, env={**os.environ, "PGCLIENTENCODING": "UTF8"})

    def index_state(self):
        """父索引是否 VALID（None = 不存在）；各块上这个索引的块名集合"""
        row = self.su.execute("SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                              "WHERE c.relname = %s AND c.relnamespace = 'public'::regnamespace", (INDEX,)).fetchone()
        chunks = {r[0] for r in self.su.execute(
            "SELECT k.chunk_name FROM timescaledb_information.chunks k JOIN pg_indexes x "
            "  ON x.schemaname = k.chunk_schema AND x.tablename = k.chunk_name "
            "WHERE k.hypertable_name = 'telemetry' AND x.indexdef LIKE '%%INCLUDE (value, quality)%%'").fetchall()}
        return (row[0] if row else None), chunks

    def chunk_indexes(self):
        """失败时的诊断：样本所在块上的全部索引和是否 VALID / READY"""
        return self.su.execute(
            "SELECT c.relname, i.indisvalid, i.indisready, pg_get_indexdef(i.indexrelid) FROM pg_index i "
            "JOIN pg_class c ON c.oid = i.indexrelid JOIN timescaledb_information.chunks k "
            "  ON i.indrelid = format('%%I.%%I', k.chunk_schema, k.chunk_name)::regclass "
            "WHERE k.hypertable_name = 'telemetry' AND k.range_start <= %s AND k.range_end > %s", (T0, T0)).fetchall()

    def chunk_of(self, t):
        return self.su.execute("SELECT chunk_name, is_compressed FROM timescaledb_information.chunks "
                               "WHERE hypertable_name = 'telemetry' AND range_start <= %s AND range_end > %s", (t, t)).fetchone()

    def test_migration_builds_on_existing_chunks(self):
        """线上真正要做的事：表里已有块（含压缩块）时逐块建。先删掉索引，造一个压缩块，再用 psql 跑迁移（和 migrate.sh 一样逐条执行）。
        CI 初始化时 telemetry 是空的，99zh 第一次跑时没有块可建，所以要在这里补这条路径。"""
        self.need_psql()
        old = T0 - timedelta(days=30)
        self.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) "
                        "VALUES (%s, 't-demo', %s, 1.0, 'GOOD', 'GOOD')", (old, self.pid))
        try:
            old_chunk = self.chunk_of(old)[0]
            self.su.execute("SELECT compress_chunk(format('%%I.%%I', chunk_schema, chunk_name)::regclass, if_not_compressed => true) "
                            "FROM timescaledb_information.chunks WHERE hypertable_name = 'telemetry' AND chunk_name = %s", (old_chunk,))
            self.assertTrue(self.chunk_of(old)[1])
            self.su.execute(f"DROP INDEX {INDEX}")
            self.assertEqual(self.index_state(), (None, set()))
            # 放在一个事务里跑必须报错（transaction_per_chunk 不允许），而且不留下索引
            r = self.psql("--single-transaction")
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual(self.index_state()[0], None)
            # 逐条执行：成功、父索引 VALID、样本所在的未压缩块上建了；再跑一遍也成功（幂等）
            for _ in range(2):
                r = self.psql()
                self.assertEqual(r.returncode, 0, r.stderr)
                valid, chunks = self.index_state()
                self.assertTrue(valid)
                self.assertIn(self.chunk_of(T0)[0], chunks)
                self.assertLessEqual(self.uncompressed_chunks(), chunks)   # 每个未压缩块都建了
            # 压缩块：迁移不报错、仍是压缩的、数据照常读得到
            self.assertTrue(self.chunk_of(old)[1])
            self.assertEqual(self.su.execute("SELECT count(*) FROM telemetry WHERE point_id = %s AND time = %s",
                                             (self.pid, old)).fetchone()[0], 1)
        finally:
            if self.index_state()[0] is not True:
                self.psql()
            self.su.execute("SELECT drop_chunks('telemetry', older_than => %s::timestamptz, newer_than => %s::timestamptz)",
                            (old + timedelta(days=2), old - timedelta(days=2)))

    def uncompressed_chunks(self):
        return {r[0] for r in self.su.execute("SELECT chunk_name FROM timescaledb_information.chunks "
                                              "WHERE hypertable_name = 'telemetry' AND NOT is_compressed").fetchall()}

    def test_migration_recovers_from_real_partial_failure(self):
        """真实的「建到一半」：另一个会话锁住最后建的那一块（ROW EXCLUSIVE，和入库写入一样），迁移逐块建到它时等锁 5 秒超时（55P03）
        失败 → 父索引 INVALID、前面的块已经建好、被锁的块没有；放开锁后重跑本文件（migrate.sh 的自动重试就是重跑）
        → 先删再建，父索引 VALID，所有未压缩块都有。
        逐块建按块的创建顺序走，所以这里新建一个块（窗口外的一天，样本只此一条），它就是最后建的。"""
        import psycopg
        self.need_psql()
        other = T0 + timedelta(days=200)
        holder = None
        try:
            self.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) "
                            "VALUES (%s, 't-demo', %s, 1.0, 'GOOD', 'GOOD')", (other, self.pid))
            locked = self.su.execute(
                "SELECT format('%%I.%%I', k.chunk_schema, k.chunk_name), k.chunk_name, "
                "  format('%%I.%%I', k.chunk_schema, k.chunk_name)::regclass::oid = "
                "  (SELECT max(format('%%I.%%I', chunk_schema, chunk_name)::regclass::oid) FROM timescaledb_information.chunks "
                "   WHERE hypertable_name = 'telemetry' AND NOT is_compressed) "
                "FROM timescaledb_information.chunks k WHERE k.hypertable_name = 'telemetry' AND k.range_start <= %s AND k.range_end > %s",
                (other, other)).fetchone()
            self.assertTrue(locked[2], "这一块应是最新建的未压缩块")
            self.su.execute(f"DROP INDEX {INDEX}")
            holder = psycopg.connect(DSN)
            holder.execute(f"LOCK TABLE {locked[0]} IN ROW EXCLUSIVE MODE")
            r = self.psql()
            self.assertNotEqual(r.returncode, 0)
            self.assertRegex(r.stderr, "lock timeout|55P03")
            valid, chunks = self.index_state()
            self.assertIs(valid, False, self.chunk_indexes())
            self.assertNotIn(locked[1], chunks)
            self.assertTrue(chunks & (self.uncompressed_chunks() - {locked[1]}),    # 前面的块已经建好：真的是「建到一半」
                            f"失败时没有任何块建好：{chunks}")
            holder.rollback()
            r = self.psql()
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("先删掉再重建", r.stderr)
            valid, chunks = self.index_state()
            self.assertTrue(valid)
            self.assertLessEqual(self.uncompressed_chunks(), chunks)
            self.assertIn(locked[1], chunks)
        finally:
            if holder is not None:
                holder.close()
            if self.index_state()[0] is not True:
                self.su.execute(f"DROP INDEX IF EXISTS {INDEX}")
                r = self.psql()
                self.assertEqual(r.returncode, 0, f"清理时重建索引失败，后面的用例会受影响：{r.stderr}")
            self.su.execute("SELECT drop_chunks('telemetry', older_than => %s::timestamptz, newer_than => %s::timestamptz)",
                            (other + timedelta(days=1), other - timedelta(days=1)))

    def test_raw_scan_is_index_only(self):
        """两条查询用到的四列都在索引里：按测点取一段原始数据可以只读索引（少带一列就只能回表，这条会红）。
        数据量小的时候规划器未必选它，所以先清理样本所在的块（可见性标上），再关掉顺序扫描和位图扫描；
        enable_indexscan 不能关——它关了只读索引扫描也一起关（PostgreSQL 文档）。普通索引扫描要回表，比只读索引贵，规划器会选后者。
        这里验的是「能不能」，线上「选不选」靠上线后的 EXPLAIN 核实。"""
        chunk = self.su.execute("SELECT format('%%I.%%I', chunk_schema, chunk_name) FROM timescaledb_information.chunks "
                                "WHERE hypertable_name = 'telemetry' AND range_start <= %s AND range_end > %s", (T0, T0)).fetchone()[0]
        self.su.execute(f"VACUUM (ANALYZE) {chunk}")
        with self.su.transaction():
            for knob in ("enable_seqscan", "enable_bitmapscan"):
                self.su.execute(f"SET LOCAL {knob} = off")
            plan = "\n".join(r[0] for r in self.su.execute(
                "EXPLAIN (COSTS OFF) SELECT time, value, quality FROM telemetry "
                "WHERE point_id = %s AND quality = 'GOOD' AND time >= %s AND time < %s",
                (self.pid, T0, T0 + timedelta(minutes=1))).fetchall())
        self.assertIn("Index Only Scan", plan, f"{plan}\n{self.chunk_indexes()}")
        self.assertIn("point_time_cover_idx", plan)

    def test_real_queries_are_index_only(self):
        """两条实际查询（machine_window、runs() 取跳变那条）的执行计划：telemetry 上只读索引、不回表。
        做法：请求一次 /api/runs，把这次请求里所有读 telemetry 的语句和参数原样记下来，再逐条 EXPLAIN。
        查询将来多读一列（比如 time_quality）就只能回表，这条会红。"""
        import contextlib
        from unittest import mock

        from newco import api_ai
        seen, orig = [], api_ai.limited

        class Recorder:
            def __init__(self, c):
                self.c = c

            def execute(self, sql, params=None, **kw):
                if "FROM telemetry" in sql:
                    seen.append((sql, params))
                return self.c.execute(sql, params, **kw)

            def __getattr__(self, name):
                return getattr(self.c, name)

        @contextlib.contextmanager
        def recording(**kw):
            with orig(**kw) as c:
                yield Recorder(c)

        ms = lambda t: int(t.timestamp() * 1000)  # noqa: E731
        with mock.patch.object(api_ai, "limited", recording):
            r = self.client.get("/api/runs", params={"station_id": STATION, "machine": self.machine,
                                                     "start": ms(T0 + timedelta(seconds=5)), "end": ms(T0 + timedelta(seconds=40))},
                                cookies={self.auth.COOKIE: self.tok})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(seen), 2, [q for q, _ in seen])   # machine_window + 取跳变
        chunk = self.su.execute("SELECT format('%%I.%%I', chunk_schema, chunk_name) FROM timescaledb_information.chunks "
                                "WHERE hypertable_name = 'telemetry' AND range_start <= %s AND range_end > %s", (T0, T0)).fetchone()[0]
        self.su.execute(f"VACUUM (ANALYZE) {chunk}")
        for sql, params in seen:
            with self.su.transaction():
                for knob in ("enable_seqscan", "enable_bitmapscan"):
                    self.su.execute(f"SET LOCAL {knob} = off")
                plan = "\n".join(x[0] for x in self.su.execute("EXPLAIN (COSTS OFF) " + sql, params).fetchall())
            scans = [ln.strip() for ln in plan.splitlines() if "Scan" in ln and "_chunk" in ln]
            self.assertTrue(scans, plan)
            for ln in scans:
                self.assertTrue(ln.startswith("->  Index Only Scan") or ln.startswith("Index Only Scan"), plan)
                self.assertIn("point_time_cover_idx", ln, plan)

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
            before = c.execute("SHOW work_mem").fetchone()[0], c.execute("SHOW effective_io_concurrency").fetchone()[0]
        with api_ai.limited(raw_scan=True) as c:
            self.assertEqual(c.execute("SHOW work_mem").fetchone()[0], "32MB")
            self.assertEqual(c.execute("SHOW effective_io_concurrency").fetchone()[0], "32")   # CI / 线上是 Linux，设得上
            self.assertEqual(c.execute("SELECT 1").fetchone()[0], 1)   # 第二项设不上时外层事务也没坏
        with self.pool.connection() as c:
            self.assertEqual((c.execute("SHOW work_mem").fetchone()[0], c.execute("SHOW effective_io_concurrency").fetchone()[0]),
                             before)


if __name__ == "__main__":
    unittest.main()
