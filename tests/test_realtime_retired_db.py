"""实时监控不显示已移出项目的设备（device.status = retired）：不占设备卡片，不计入摘要和总功率（P1-06）。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_realtime_retired_db

没设 TEST_DB_DSN 时跳过（CI 的 python-tests 有临时库）。
"""
import os
import unittest

DSN = os.environ.get("TEST_DB_DSN")
STATION = "st-demo-01"
DEV = "tst-rt-meter"


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class RealtimeRetiredDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool

        from newco import api
        cls.api = api
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True})
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.addClassCleanup(cls._restore)   # 下面建数据出错时 tearDownClass 不会跑，池子也要还回去
        sid, name, tz, tenant = cls.su.execute("SELECT id, name, timezone, tenant_id FROM station WHERE code = %s", (STATION,)).fetchone()
        cls.st = {"id": sid, "code": STATION, "name": name, "tz": tz}
        cls.cleanup()
        # 一块新电表，带一条刚刚的功率样本
        cls.did = cls.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind) VALUES (%s, %s, %s, '测试电表', 'meter') "
                                 "RETURNING id", (tenant, sid, DEV)).fetchone()[0]
        cls.pid = cls.su.execute("INSERT INTO point (tenant_id, device_id, key, unit, expected_interval_s) VALUES (%s, %s, 'p_total', 'kW', 5) "
                                 "RETURNING id", (tenant, cls.did)).fetchone()[0]
        cls.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) "
                       "VALUES (date_trunc('second', now()) - interval '2 seconds', %s, %s, 12.5, 'GOOD', 'GOOD')", (tenant, cls.pid))

    @classmethod
    def cleanup(cls):
        cls.su.execute("DELETE FROM telemetry WHERE point_id IN (SELECT p.id FROM point p JOIN device d ON d.id = p.device_id WHERE d.code = %s)", (DEV,))
        cls.su.execute("DELETE FROM point WHERE device_id IN (SELECT id FROM device WHERE code = %s)", (DEV,))
        cls.su.execute("DELETE FROM device WHERE code = %s", (DEV,))

    @classmethod
    def _restore(cls):
        cls.api.pool = cls._orig_pool
        cls.pool.close()
        cls.su.close()

    @classmethod
    def tearDownClass(cls):
        cls.cleanup()

    def realtime(self):
        return self.api._realtime(self.st)

    def test_retired_device_leaves_realtime(self):
        self.su.execute("UPDATE device SET status = 'active' WHERE id = %s", (self.did,))
        before = self.realtime()
        codes = [d["code"] for d in before["devices"]]
        self.assertIn(DEV, codes)
        card = next(d for d in before["devices"] if d["code"] == DEV)
        self.assertEqual([(p["key"], p["value"]) for p in card["points"]], [("p_total", 12.5)])

        self.su.execute("UPDATE device SET status = 'retired' WHERE id = %s", (self.did,))
        after = self.realtime()
        # 只少了这一台，其余设备原样（顺序、测点都不变）
        self.assertNotIn(DEV, [d["code"] for d in after["devices"]])
        self.assertEqual([d["code"] for d in after["devices"]], [c for c in codes if c != DEV])
        self.assertEqual(after["summary"]["devices"], before["summary"]["devices"] - 1)
        self.assertEqual(after["summary"]["points"], before["summary"]["points"] - 1)
        # 总功率不再算这块表。站里有总进线表（rated.role = main）时总功率只看总表，这块分表本来就不参与，不比
        has_main = self.su.execute("SELECT count(*) FROM device WHERE station_id = %s AND kind = 'meter' AND status <> 'retired' "
                                   "AND rated->>'role' = 'main'", (self.st["id"],)).fetchone()[0]
        if not has_main:
            pb, pa = before["process"], after["process"]
            if pb["total_kw"] is not None:      # 各表都有数：总和少掉这块表的 12.5
                self.assertAlmostEqual(pa["total_kw"], pb["total_kw"] - 12.5, places=2)
            elif pa["total_kw"] is None:        # 有表没数（临时库里的模拟表没有新数据）：参与求和的表少一块
                self.assertEqual((pa["total_partial"] or {"of": 0})["of"], pb["total_partial"]["of"] - 1)

        # 移回（status 改回 active）立刻回到实时页
        self.su.execute("UPDATE device SET status = 'active' WHERE id = %s", (self.did,))
        self.assertIn(DEV, [d["code"] for d in self.realtime()["devices"]])

    def test_retired_machine_not_shown_on_its_meter(self):
        """电表还在用、它计量的空压机已移出：电表卡片不再挂这台机器，「共几台」「运行几台」都不算它。"""
        tenant = self.su.execute("SELECT tenant_id FROM device WHERE id = %s", (self.did,)).fetchone()[0]
        mid = self.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, rated) VALUES (%s, %s, %s, '测试空压机', "
                              "'compressor', '{\"rated_kw\": 75}') RETURNING id", (tenant, self.st["id"], DEV + "-c")).fetchone()[0]
        try:
            self.su.execute("UPDATE device SET status = 'active', measures_device_id = %s WHERE id = %s", (mid, self.did))
            before = self.realtime()
            card = next(d for d in before["devices"] if d["code"] == DEV)
            self.assertEqual((card["machine"] or {}).get("code"), DEV + "-c")

            self.su.execute("UPDATE device SET status = 'retired' WHERE id = %s", (mid,))
            after = self.realtime()
            card = next(d for d in after["devices"] if d["code"] == DEV)
            self.assertIsNone(card["machine"])
            self.assertEqual(after["process"]["machines"], before["process"]["machines"] - 1)
            self.assertLessEqual(after["process"]["running"], after["process"]["machines"])
        finally:
            self.su.execute("UPDATE device SET measures_device_id = NULL WHERE id = %s", (self.did,))
            self.su.execute("DELETE FROM device WHERE id = %s", (mid,))


if __name__ == "__main__":
    unittest.main()
