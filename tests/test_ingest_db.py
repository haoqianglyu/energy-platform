"""ingest 数据库集成测试：实时 / 重复 / 补传去重、设备归属网关、超前时间、未登记网关、混跑保护。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test [TEST_INGEST_DSN=postgresql://newco_ingest:...@db/newco_test] \
        python -m unittest tests.test_ingest_db

没设 TEST_DB_DSN 时跳过（scripts/test-db.sh 在服务器上建临时库跑）。只写 st-lab-01 下 2026-01-02 的数据，用完删除。
"""
import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone

DSN = os.environ.get("TEST_DB_DSN")
INGEST_DSN = os.environ.get("TEST_INGEST_DSN") or DSN   # 可选：用 newco_ingest 账号跑 Store（验证权限够用）
T0 = datetime(2026, 1, 2, 0, 0, tzinfo=timezone.utc)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def batch(session, seq_from, times, dev="meter-c1", key="p_total", gw="gw-lab-01", push=False):
    return {"v": 1, "gateway": gw, "session": session, "seq_from": seq_from, "seq_to": seq_from + len(times) - 1,
            "cfg_version": "test", "samples": [
                {"seq": seq_from + i, "ts": iso(t), "time_quality": "SYNCED", "time_source": "ns" if push else "gateway",
                 "points": [{"d": dev, "k": key, "v": float(i), "q": "GOOD", "u": "kW"}]} for i, t in enumerate(times)]}


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class IngestDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from newco import ingest
        cls.ingest = ingest
        cls.c = psycopg.connect(DSN, autocommit=True)
        cls.pid = cls.c.execute(
            "SELECT p.id FROM point p JOIN device d ON d.id = p.device_id JOIN station s ON s.id = d.station_id "
            "WHERE s.code = 'st-lab-01' AND d.code = 'meter-c1' AND p.key = 'p_total'").fetchone()
        cls.clean()

    @classmethod
    def clean(cls):
        cls.c.execute("DELETE FROM telemetry WHERE time >= %s AND time < %s AND point_id IN (SELECT p.id FROM point p "
                      "JOIN device d ON d.id = p.device_id JOIN station s ON s.id = d.station_id WHERE s.code = 'st-lab-01')",
                      (T0 - timedelta(days=1), T0 + timedelta(days=1)))
        cls.c.execute("DELETE FROM ingest_batch WHERE gateway_id = 'gw-lab-01' AND cfg_version = 'test'")

    @classmethod
    def tearDownClass(cls):
        cls.clean()
        cls.c.close()

    def setUp(self):
        self.clean()
        self.t = [1000.0]
        self.s = self.ingest.Store(INGEST_DSN, clock=lambda: self.t[0])
        self.sess = str(uuid.uuid4())

    def rows(self, dev="meter-c1", key="p_total"):
        return self.c.execute(
            "SELECT t.time, t.value FROM telemetry t JOIN point p ON p.id = t.point_id JOIN device d ON d.id = p.device_id "
            "JOIN station s ON s.id = d.station_id WHERE s.code = 'st-lab-01' AND d.code = %s AND p.key = %s "
            "AND t.time >= %s AND t.time < %s ORDER BY 1", (dev, key, T0 - timedelta(days=1), T0 + timedelta(days=1))).fetchall()

    def test_live_dup_and_backfill_dedup(self):
        ts = [T0 + timedelta(seconds=i) for i in range(5)]
        self.assertEqual(self.s.write_batch("t-demo", "st-lab-01", "gw-lab-01", batch(self.sess, 1, ts[:3])), "ok")
        self.assertEqual(self.s.write_batch("t-demo", "st-lab-01", "gw-lab-01", batch(self.sess, 1, ts[:3])), "dup")
        # 超时重发走补传主题、批次相同 → dup
        self.assertEqual(self.s.write_batch("t-demo", "st-lab-01", "gw-lab-01", batch(self.sess, 1, ts[:3]), backfill=True), "dup")
        # 新会话（缓存库重建）补传同一时段：(测点, 时间) 已有的跳过，只写新的两秒
        s2 = str(uuid.uuid4())
        self.t[0] += self.ingest.SESSION_LOCK_S + 1          # 旧会话已停发（否则是混跑冲突）
        self.assertEqual(self.s.write_batch("t-demo", "st-lab-01", "gw-lab-01", batch(s2, 1, ts), backfill=True), "ok")
        got = self.rows()
        self.assertEqual([r[0] for r in got], ts)
        self.assertEqual(len({r[0] for r in got}), 5)

    def test_backfill_older_than_live_is_written(self):
        """断网恢复：实时数据先到，补传的更早数据后到，都要写（推送型也一样）。"""
        live = T0 + timedelta(minutes=5)
        self.s.write_batch("t-demo", "st-lab-01", "gw-lab-01", batch(self.sess, 400, [live], dev="em300-1", key="temp_c", push=True))
        old = [T0 + timedelta(minutes=1), T0 + timedelta(minutes=2)]
        self.assertEqual(self.s.write_batch("t-demo", "st-lab-01", "gw-lab-01",
                                            batch(self.sess, 100, old, dev="em300-1", key="temp_c", push=True), backfill=True), "ok")
        self.assertEqual([r[0] for r in self.rows("em300-1", "temp_c")], old + [live])
        # 同样的旧数据走实时主题（旧行为：推送型比已写入的旧 → 视为重发丢弃）
        self.s.write_batch("t-demo", "st-lab-01", "gw-lab-01",
                           batch(self.sess, 200, [T0 + timedelta(minutes=3)], dev="em300-1", key="temp_c", push=True))
        self.assertEqual(len(self.rows("em300-1", "temp_c")), 3)

    def test_device_must_belong_to_gateway(self):
        # dlx-c1 在 st-lab-01 下但不归任何网关采；ai8-01 不在这个站
        b = batch(self.sess, 1, [T0])
        b["samples"][0]["points"] += [{"d": "dlx-c1", "k": "p_total", "v": 1, "q": "GOOD", "u": "kW"},
                                      {"d": "ai8-01", "k": "p_tank", "v": 1, "q": "GOOD", "u": "MPa"}]
        self.assertEqual(self.s.write_batch("t-demo", "st-lab-01", "gw-lab-01", b), "ok")
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.rows("dlx-c1", "p_total"), [])
        n = self.c.execute("SELECT n_rows FROM ingest_batch WHERE session_uuid = %s", (self.sess,)).fetchone()[0]
        self.assertEqual(n, 1)

    def test_ownership_cache_expires(self):
        self.c.execute("UPDATE device SET gateway_id = NULL WHERE code = 'env-1' AND station_id = "
                       "(SELECT id FROM station WHERE code = 'st-lab-01')")
        try:
            self.s.write_batch("t-demo", "st-lab-01", "gw-lab-01", batch(self.sess, 1, [T0], dev="env-1", key="temp_c"))
            self.assertEqual(self.rows("env-1", "temp_c"), [])
            self.c.execute("UPDATE device SET gateway_id = 'gw-lab-01' WHERE code = 'env-1' AND station_id = "
                           "(SELECT id FROM station WHERE code = 'st-lab-01')")
            self.s.write_batch("t-demo", "st-lab-01", "gw-lab-01", batch(self.sess, 2, [T0 + timedelta(seconds=1)], dev="env-1", key="temp_c"))
            self.assertEqual(self.rows("env-1", "temp_c"), [])        # 还在缓存期
            self.t[0] += self.ingest.CACHE_TTL_S + 1
            self.s.write_batch("t-demo", "st-lab-01", "gw-lab-01", batch(self.sess, 3, [T0 + timedelta(seconds=2)], dev="env-1", key="temp_c"))
            self.assertEqual(len(self.rows("env-1", "temp_c")), 1)
        finally:
            self.c.execute("UPDATE device SET gateway_id = 'gw-lab-01' WHERE code = 'env-1' AND station_id = "
                           "(SELECT id FROM station WHERE code = 'st-lab-01')")

    def test_future_samples_dropped(self):
        fut = datetime.now(timezone.utc) + timedelta(hours=2)
        self.s.write_batch("t-demo", "st-lab-01", "gw-lab-01", batch(self.sess, 1, [T0, fut]))
        self.assertEqual([r[0] for r in self.rows()], [T0])

    def test_unregistered_and_wrong_site(self):
        with self.assertRaises(self.ingest.NotRegistered):
            self.s.write_batch("t-demo", "st-demo-01", "gw-lab-01", batch(self.sess, 1, [T0]))
        with self.assertRaises(self.ingest.NotRegistered):
            self.s.write_batch("t-demo", "st-lab-01", "gw-nope", batch(self.sess, 1, [T0], gw="gw-nope"))
        with self.assertRaises(self.ingest.BadMessage):
            self.s.write_batch("t-demo", "st-lab-01", "gw-lab-01", batch(self.sess, 1, [T0], gw="gw-sim-01"))

    def test_session_conflict(self):
        self.s.write_batch("t-demo", "st-lab-01", "gw-lab-01", batch(self.sess, 1, [T0]))
        with self.assertRaises(self.ingest.Conflict):
            self.s.write_batch("t-demo", "st-lab-01", "gw-lab-01", batch(str(uuid.uuid4()), 1, [T0 + timedelta(seconds=1)]))
        self.assertEqual(len(self.rows()), 1)
