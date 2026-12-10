"""实时监控不显示已移出项目的设备（device.status = retired）：不占设备卡片，不计入摘要和总功率（P1-06）。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_realtime_retired_db

没设 TEST_DB_DSN 时跳过（CI 的 python-tests 有临时库）。

用自己建的一个站（不借演示站）：站里只有两块电表、没有总进线表、没有网关，每块表一条刚写的有效功率，
所以移出前、移出后、移回后的总功率和摘要都是确定的数，不看库里别的数据。
"""
import os
import unittest

DSN = os.environ.get("TEST_DB_DSN")
SEED_STATION = "st-demo-01"     # 只借它的租户和组织节点
STATION = "tst-rt-retired"
M1, M2, COMP = "tst-rt-m1", "tst-rt-m2", "tst-rt-c1"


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
        cls.addClassCleanup(cls._restore)   # 下面建数据出错时 tearDownClass 不会跑，池子要还回去、建了一半的数据要清掉
        cls.cleanup()
        cls.tenant, ou = cls.su.execute("SELECT tenant_id, org_unit_id FROM station WHERE code = %s", (SEED_STATION,)).fetchone()
        sid, tz = cls.su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name) VALUES (%s, %s, %s, '测试站·移出') "
                                 "RETURNING id, timezone", (cls.tenant, ou, STATION)).fetchone()
        cls.st = {"id": sid, "code": STATION, "name": "测试站·移出", "tz": tz}
        cls.dev, cls.pt = {}, {}
        for code in (M1, M2):
            cls.dev[code] = cls.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind) VALUES (%s, %s, %s, %s, 'meter') "
                                           "RETURNING id", (cls.tenant, sid, code, "测试电表 " + code)).fetchone()[0]
            cls.pt[code] = cls.su.execute("INSERT INTO point (tenant_id, device_id, key, unit, expected_interval_s) "
                                          "VALUES (%s, %s, 'p_total', 'kW', 5) RETURNING id", (cls.tenant, cls.dev[code])).fetchone()[0]

    @classmethod
    def cleanup(cls):
        in_station = "(SELECT d.id FROM device d JOIN station s ON s.id = d.station_id WHERE s.code = %s)"
        cls.su.execute(f"DELETE FROM telemetry WHERE point_id IN (SELECT id FROM point WHERE device_id IN {in_station})", (STATION,))
        cls.su.execute(f"DELETE FROM point WHERE device_id IN {in_station}", (STATION,))
        cls.su.execute("UPDATE device SET measures_device_id = NULL WHERE station_id IN (SELECT id FROM station WHERE code = %s)", (STATION,))
        cls.su.execute("DELETE FROM device WHERE station_id IN (SELECT id FROM station WHERE code = %s)", (STATION,))
        cls.su.execute("DELETE FROM gateway WHERE station_id IN (SELECT id FROM station WHERE code = %s)", (STATION,))
        cls.su.execute("DELETE FROM station WHERE code = %s", (STATION,))

    @classmethod
    def _restore(cls):
        try:
            cls.cleanup()
        finally:
            cls.api.pool = cls._orig_pool
            cls.pool.close()
            cls.su.close()

    def setUp(self):
        self.su.execute("UPDATE device SET status = 'active', measures_device_id = NULL WHERE station_id = %s", (self.st["id"],))

    def realtime(self):
        """每次查之前各写一条「刚刚」的有效功率（M1 = 10 kW，M2 = 12.5 kW），免得用例跑得慢时样本过期。"""
        for code, kw in ((M1, 10.0), (M2, 12.5)):
            self.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) "
                            "VALUES (clock_timestamp(), %s, %s, %s, 'GOOD', 'GOOD')", (self.tenant, self.pt[code], kw))
        return self.api._realtime(self.st)

    def shape(self, r):
        return {"devices": [d["code"] for d in r["devices"]], "n_devices": r["summary"]["devices"], "n_points": r["summary"]["points"],
                "n_ok": r["summary"]["ok"], "total_kw": r["process"]["total_kw"], "total_partial": r["process"]["total_partial"]}

    def test_retired_device_leaves_realtime(self):
        both = {"devices": [M1, M2], "n_devices": 2, "n_points": 2, "n_ok": 2, "total_kw": 22.5, "total_partial": None}
        self.assertEqual(self.shape(self.realtime()), both)

        # 移出 M2：卡片、摘要、总功率都只剩 M1。总功率是 10 kW，不是空（移出的表不能让总功率变成「缺数」）
        self.su.execute("UPDATE device SET status = 'retired' WHERE id = %s", (self.dev[M2],))
        self.assertEqual(self.shape(self.realtime()),
                         {"devices": [M1], "n_devices": 1, "n_points": 1, "n_ok": 1, "total_kw": 10.0, "total_partial": None})

        # 移回（status 改回 active）：卡片、摘要、总功率全部恢复
        self.su.execute("UPDATE device SET status = 'active' WHERE id = %s", (self.dev[M2],))
        self.assertEqual(self.shape(self.realtime()), both)

    def test_gateways_carry_name(self):
        """站点总览的 gateways 每台带名称（没填名称是空串）：AI 巡检的告警对象写「网关 名称（编号）」要用。"""
        for gid, nm in (("gw-zz-rtname-1", "测试网关甲"), ("gw-zz-rtname-2", "")):
            self.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status) VALUES (%s, %s, %s, %s, 'active')",
                            (gid, self.tenant, self.st["id"], nm))
            self.addCleanup(self.su.execute, "DELETE FROM gateway WHERE id = %s", (gid,))
        got = sorted((g["id"], g["name"]) for g in self.realtime()["gateways"])
        self.assertEqual(got, [("gw-zz-rtname-1", "测试网关甲"), ("gw-zz-rtname-2", "")])

    def test_retired_machine_not_shown_on_its_meter(self):
        """电表还在用、它计量的空压机已移出：电表卡片不再挂这台机器，「共几台」「运行几台」都不算它；移回后恢复。"""
        mid = self.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, rated) VALUES (%s, %s, %s, '测试空压机', "
                              "'compressor', '{\"rated_kw\": 11}') RETURNING id", (self.tenant, self.st["id"], COMP)).fetchone()[0]
        try:
            self.su.execute("UPDATE device SET measures_device_id = %s WHERE id = %s", (mid, self.dev[M1]))

            def machine(r):
                card = next(d for d in r["devices"] if d["code"] == M1)
                return (card["machine"] or {}).get("code"), r["process"]["machines"], r["process"]["running"]

            # 10 kW / 额定 11 kW：在运行
            self.assertEqual(machine(self.realtime()), (COMP, 1, 1))
            self.su.execute("UPDATE device SET status = 'retired' WHERE id = %s", (mid,))
            after = self.realtime()
            self.assertEqual(machine(after), (None, 0, 0))
            self.assertEqual(self.shape(after)["total_kw"], 22.5)      # 电表本身还在，功率照算
            self.su.execute("UPDATE device SET status = 'active' WHERE id = %s", (mid,))
            self.assertEqual(machine(self.realtime()), (COMP, 1, 1))
        finally:
            self.su.execute("UPDATE device SET measures_device_id = NULL WHERE id = %s", (self.dev[M1],))
            self.su.execute("DELETE FROM device WHERE id = %s", (mid,))


if __name__ == "__main__":
    unittest.main()
