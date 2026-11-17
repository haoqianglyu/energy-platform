"""ingest 准入控制（二期第 9 段）数据库集成测试：REGISTRY_ENFORCE 开 / 关、db 网关不建测点、拒收记录去重计数。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_ingest_admission_db

没设 TEST_DB_DSN 时跳过。只写 st-lab-01 下 2026-01-02 的数据和 gw-lab-01 的拒收记录，用完删除、恢复 config_source。
"""
import os
import unittest
import uuid
from datetime import timedelta

from tests.test_ingest_db import DSN, INGEST_DSN, T0, batch

PT = lambda d, k: {"d": d, "k": k, "v": 1.0, "q": "GOOD", "u": "kW"}   # noqa: E731


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AdmissionDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from newco import ingest
        cls.ingest = ingest
        cls.c = psycopg.connect(DSN, autocommit=True)
        cls.meter = cls.c.execute("SELECT d.id, s.id, s.agent_id FROM device d JOIN station s ON s.id = d.station_id "
                                  "WHERE s.code = 'st-lab-01' AND d.code = 'meter-c1'").fetchone()
        cls.model = cls.c.execute("SELECT min(id) FROM device_model").fetchone()[0]
        cls.clean()
        # 测试专用设备：归 gw-lab-01 采，但不在设备库登记
        cls.c.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, gateway_id) "
                      "SELECT 't-demo', id, 'adm-dev', '准入测试', 'other', 'gw-lab-01' FROM station WHERE code = 'st-lab-01'")

    @classmethod
    def clean(cls):
        cls.c.execute("DELETE FROM telemetry WHERE time >= %s AND time < %s AND point_id IN (SELECT p.id FROM point p "
                      "JOIN device d ON d.id = p.device_id JOIN station s ON s.id = d.station_id WHERE s.code = 'st-lab-01')",
                      (T0 - timedelta(days=1), T0 + timedelta(days=1)))
        cls.c.execute("DELETE FROM ingest_batch WHERE gateway_id = 'gw-lab-01' AND cfg_version = 'test'")
        cls.c.execute("DELETE FROM ingest_reject WHERE gateway_id = 'gw-lab-01'")
        cls.c.execute("DELETE FROM telemetry WHERE point_id IN (SELECT p.id FROM point p JOIN device d ON d.id = p.device_id "
                      "WHERE d.code = 'adm-dev')")
        cls.c.execute("DELETE FROM point WHERE key LIKE 'adm_%%' OR device_id IN (SELECT id FROM device WHERE code = 'adm-dev')")
        cls.c.execute("DELETE FROM device_asset WHERE sn LIKE 'TEST-ADM-%%'")
        cls.c.execute("UPDATE gateway SET config_source = 'yaml' WHERE id = 'gw-lab-01'")

    @classmethod
    def tearDownClass(cls):
        cls.clean()
        cls.c.execute("DELETE FROM device WHERE code = 'adm-dev'")
        cls.c.close()

    def setUp(self):
        self.clean()
        self.sess = str(uuid.uuid4())

    def store(self, enforce):
        return self.ingest.Store(INGEST_DSN, enforce=enforce)

    def register_meter(self):
        if self.c.execute("SELECT 1 FROM device d WHERE d.id = %s AND (d.asset_id IS NOT NULL OR EXISTS "
                          "(SELECT 1 FROM device_asset a WHERE a.device_id = d.id))", (self.meter[0],)).fetchone():
            return   # 种子里已登记
        if self.model is None:
            self.skipTest("库里没有型号（device_model 为空）")
        self.c.execute("INSERT INTO device_asset (model_id, sn, ownership, status, agent_id, station_id, device_id) "
                       "VALUES (%s, %s, 'customer', 'installed', %s, %s, %s)",
                       (self.model, f"TEST-ADM-{uuid.uuid4().hex[:8]}", self.meter[2], self.meter[1], self.meter[0]))

    def n_rows(self, dev, key):
        return self.c.execute(
            "SELECT count(*) FROM telemetry t JOIN point p ON p.id = t.point_id JOIN device d ON d.id = p.device_id "
            "JOIN station s ON s.id = d.station_id WHERE s.code = 'st-lab-01' AND d.code = %s AND p.key = %s "
            "AND t.time >= %s AND t.time < %s", (dev, key, T0 - timedelta(days=1), T0 + timedelta(days=1))).fetchone()[0]

    def rejects(self):
        return self.c.execute("SELECT device_code, point_key, reason, count FROM ingest_reject WHERE gateway_id = 'gw-lab-01' "
                              "ORDER BY 1, 2, 3").fetchall()

    def test_off_unregistered_device_still_written(self):
        b = batch(self.sess, 1, [T0], dev="adm-dev", key="adm_ch1")
        self.assertEqual(self.store(False).write_batch("t-demo", "st-lab-01", "gw-lab-01", b), "ok")
        self.assertEqual(self.n_rows("adm-dev", "adm_ch1"), 1)        # 开关关：未在设备库登记照常写
        self.assertEqual(self.rejects(), [])

    def test_off_records_existing_drops(self):
        b = batch(self.sess, 1, [T0, T0 + timedelta(seconds=1)])
        for s in b["samples"]:
            s["points"] += [PT("dlx-c1", "p_total"), PT("ghost-1", "a"), PT("ghost-1", "b")]
        self.assertEqual(self.store(False).write_batch("t-demo", "st-lab-01", "gw-lab-01", b), "ok")
        self.assertEqual(self.n_rows("meter-c1", "p_total"), 2)
        self.assertEqual(self.rejects(), [("dlx-c1", "", "device_wrong_gateway", 2), ("ghost-1", "", "device_unknown", 4)])

    def test_on_mixed_batch(self):
        self.register_meter()
        s = self.store(True)
        b = batch(self.sess, 1, [T0, T0 + timedelta(seconds=1)])
        for x in b["samples"]:
            x["points"].append(PT("adm-dev", "adm_ch1"))
        self.assertEqual(s.write_batch("t-demo", "st-lab-01", "gw-lab-01", b), "ok")
        self.assertEqual(self.n_rows("meter-c1", "p_total"), 2)    # 已登记设备照常写
        self.assertEqual(self.n_rows("adm-dev", "adm_ch1"), 0)     # 未登记设备不写
        self.assertIsNone(self.c.execute("SELECT 1 FROM point p JOIN device d ON d.id = p.device_id "
                                         "WHERE d.code = 'adm-dev' AND p.key = 'adm_ch1'").fetchone())
        self.assertEqual(self.rejects(), [("adm-dev", "", "device_unregistered", 2)])
        # 重复批次：不重复计数；下一批累加
        self.assertEqual(s.write_batch("t-demo", "st-lab-01", "gw-lab-01", b), "dup")
        b2 = batch(self.sess, 3, [T0 + timedelta(seconds=2)])
        b2["samples"][0]["points"].append(PT("adm-dev", "adm_ch2"))
        self.assertEqual(s.write_batch("t-demo", "st-lab-01", "gw-lab-01", b2), "ok")
        self.assertEqual(self.rejects(), [("adm-dev", "", "device_unregistered", 3)])

    def test_on_all_rejected_still_acks(self):
        b = batch(self.sess, 1, [T0], dev="adm-dev", key="adm_ch1")
        self.assertEqual(self.store(True).write_batch("t-demo", "st-lab-01", "gw-lab-01", b), "ok")
        n = self.c.execute("SELECT n_rows FROM ingest_batch WHERE session_uuid = %s", (self.sess,)).fetchone()[0]
        self.assertEqual(n, 0)

    def test_db_gateway_unknown_key_not_created(self):
        self.register_meter()
        self.c.execute("UPDATE gateway SET config_source = 'db' WHERE id = 'gw-lab-01'")
        b = batch(self.sess, 1, [T0])
        b["samples"][0]["points"] += [PT("meter-c1", "adm_new"), PT("meter-c1", "adm_new")]
        self.assertEqual(self.store(True).write_batch("t-demo", "st-lab-01", "gw-lab-01", b), "ok")
        self.assertEqual(self.n_rows("meter-c1", "p_total"), 1)    # 点表里有的照常写
        self.assertIsNone(self.c.execute("SELECT 1 FROM point WHERE key = 'adm_new'").fetchone())
        self.assertEqual(self.rejects(), [("meter-c1", "adm_new", "point_unknown", 2)])

    def test_db_gateway_off_unchanged(self):
        self.c.execute("UPDATE gateway SET config_source = 'db' WHERE id = 'gw-lab-01'")
        b = batch(self.sess, 1, [T0], key="adm_new")
        self.assertEqual(self.store(False).write_batch("t-demo", "st-lab-01", "gw-lab-01", b), "ok")
        self.assertEqual(self.n_rows("meter-c1", "adm_new"), 1)    # 开关关：和现在一样自动建测点

    def test_unregistered_rule_snapshot(self):
        from newco import diag, diag_task
        b = batch(self.sess, 1, [T0])
        b["samples"][0]["points"].append(PT("ghost-1", "a"))
        self.store(False).write_batch("t-demo", "st-lab-01", "gw-lab-01", b)
        rules = {"unregistered_device": {"severity": "warning", "window_s": 600}}
        snap = diag_task.alarm_snapshot(self.c, {"gateways": ["gw-lab-01"]}, rules, None)
        out = diag.eval_alarms(snap, rules)
        self.assertIn(("unregistered_device", "ghost-1"), out)
        self.c.execute("UPDATE ingest_reject SET last_at = now() - interval '1 hour' WHERE gateway_id = 'gw-lab-01'")
        snap = diag_task.alarm_snapshot(self.c, {"gateways": ["gw-lab-01"]}, rules, None)
        self.assertEqual(diag.eval_alarms(snap, rules), {})     # 窗口外 → 恢复


    def test_reject_write_locked_still_acks(self):
        """拒收表被锁住：拒收写入超时放弃，入库和 ACK 不受影响，下一批照常写拒收。"""
        import time

        import psycopg
        b = batch(self.sess, 1, [T0])
        b["samples"][0]["points"].append(PT("ghost-1", "a"))
        with psycopg.connect(DSN) as blocker:
            blocker.execute("LOCK TABLE ingest_reject IN EXCLUSIVE MODE")
            t = time.monotonic()
            self.assertEqual(self.store(False).write_batch("t-demo", "st-lab-01", "gw-lab-01", b), "ok")
            self.assertLess(time.monotonic() - t, 5)
        self.assertEqual(self.n_rows("meter-c1", "p_total"), 1)
        self.assertEqual(self.rejects(), [])
        b2 = batch(self.sess, 2, [T0 + timedelta(seconds=5)])
        b2["samples"][0]["points"].append(PT("ghost-1", "a"))
        self.assertEqual(self.store(False).write_batch("t-demo", "st-lab-01", "gw-lab-01", b2), "ok")
        self.assertEqual(self.rejects(), [("ghost-1", "", "device_unknown", 1)])

    def test_alarm_stations_include_rejects(self):
        from newco import diag_task
        b = batch(self.sess, 1, [T0])
        b["samples"][0]["points"].append(PT("ghost-1", "a"))
        self.store(False).write_batch("t-demo", "st-lab-01", "gw-lab-01", b)
        sts = diag_task.alarm_stations(self.c)
        self.assertIn(("t-demo", "st-lab-01"), sts)
        self.assertTrue(set(diag_task.active_stations(self.c)) <= set(sts))

if __name__ == "__main__":
    unittest.main()
