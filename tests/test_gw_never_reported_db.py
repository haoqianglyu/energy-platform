"""网关登记后从未上报过数据 = 接入中（s47）：站里已有接通的测点时也不算离线，不报「网关离线」，挂在它下面的测点不报「测点无数据」；
一旦上报过（哪怕很久以前），超时照常算离线、照常告警。没设 TEST_DB_DSN 时跳过。只建 gw-t-never 及其设备，用完删除。"""
import os
import unittest
import uuid

DSN = os.environ.get("TEST_DB_DSN")
GW = "gw-t-never"
RULES = {"gateway_offline": {"severity": "critical", "max_age_s": 60}, "point_stale": {"severity": "warning", "max_age_s": 60}}


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class NeverReportedDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.c = psycopg.connect(DSN, autocommit=True)
        cls.clean()
        cls.sid = cls.c.execute("SELECT id FROM station WHERE code = 'st-lab-01'").fetchone()[0]
        # 下面自建的 active 测点让本站不再整站接入中（PENDING_SQL 不成立），测的正是「网关从未上报」这条分支
        cls.c.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status) VALUES (%s, 't-demo', %s, '从未上报测试', 'active')",
                      (GW, cls.sid))
        dev = cls.c.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, gateway_id) "
                            "VALUES ('t-demo', %s, 'never-dev', '从未上报测试设备', 'other', %s) RETURNING id", (cls.sid, GW)).fetchone()[0]
        cls.c.execute("INSERT INTO point (tenant_id, device_id, key, status) VALUES ('t-demo', %s, 'p_x', 'active')", (dev,))

    @classmethod
    def clean(cls):
        cls.c.execute("DELETE FROM ingest_batch WHERE gateway_id = %s", (GW,))
        cls.c.execute("DELETE FROM point WHERE device_id IN (SELECT id FROM device WHERE code = 'never-dev')")
        cls.c.execute("DELETE FROM device WHERE code = 'never-dev'")
        cls.c.execute("DELETE FROM gateway WHERE id = %s", (GW,))

    @classmethod
    def tearDownClass(cls):
        cls.clean()
        cls.c.close()

    def setUp(self):
        self.c.execute("DELETE FROM ingest_batch WHERE gateway_id = %s", (GW,))   # 每个用例从「从未上报」开始

    def status(self):
        from newco import api_admin as adm
        py = {g["id"]: g["status"] for g in adm._gateway_rows(self.c, ["g.id = %s"], [GW])}[GW]
        sql = self.c.execute(f"SELECT x.st FROM {adm.GATEWAY_FROM} WHERE x.id = %(g)s",
                             {"_stale": adm.A.monitor.STALE_MIN_S, "g": GW}).fetchone()[0]
        self.assertEqual(py, sql)   # 列表（SQL）与运营概览（Python）同口径
        return py

    def alarms(self):
        from newco import diag, diag_task
        snap = diag_task.alarm_snapshot(self.c, {"id": self.sid, "gateways": [GW]}, RULES, None)
        return diag.eval_alarms(snap, RULES), snap["stale"]

    def test_never_then_reported(self):
        self.assertEqual(self.status(), "pending")
        out, stale = self.alarms()
        self.assertNotIn(("gateway_offline", GW), out)
        self.assertNotIn("never-dev", stale)
        # 上报过一次（2 小时前）→ 之后断了就是离线，照常告警
        self.c.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, n_rows, ts_recv) "
                       "VALUES ('t-demo', %s, %s, 1, 1, 1, now() - interval '2 hours')", (GW, uuid.uuid4()))
        self.assertEqual(self.status(), "offline")
        out, stale = self.alarms()
        self.assertIn(("gateway_offline", GW), out)
        self.assertIn("never-dev", stale)   # 测点超时候选恢复（网关离线时 eval_alarms 本来就压住测点无数据）

    def test_old_gateway_without_batches_is_offline(self):
        # ingest_batch 只留 30 天：登记超过 30 天、查不到批次（可能是断了 30 天以上被清掉）→ 照常离线、照常告警
        self.c.execute("UPDATE gateway SET created_at = now() - interval '31 days' WHERE id = %s", (GW,))
        try:
            self.assertEqual(self.status(), "offline")
            out, stale = self.alarms()
            self.assertIn(("gateway_offline", GW), out)
            self.assertIn("never-dev", stale)
        finally:
            self.c.execute("UPDATE gateway SET created_at = now() WHERE id = %s", (GW,))


if __name__ == "__main__":
    unittest.main()
