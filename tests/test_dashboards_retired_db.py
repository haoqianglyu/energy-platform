"""看板各处的「当前状态」不含已移出项目的设备（device.status = retired）；历史曲线里它们的测点仍然可选（P1-06b 之二）。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_dashboards_retired_db

没设 TEST_DB_DSN 时跳过（CI 的 python-tests 有临时库）。

自己建一个站（只借演示站的租户和组织节点）：两块采集模块 AI0（旧）/ AI1 都有储气罐压力，两台空压机 C1 / C2 各一块电表 M1 / M2，
外加一块总进线表 MAIN。每个用例从「全部在用」开始，移出其中几台，对照移出前后的结果；最后都移回，结果要和开始一样。
"""
import os
import unittest

DSN = os.environ.get("TEST_DB_DSN")
SEED_STATION = "st-demo-01"
STATION = "tst-db-retired"
AI0, AI1, C1, C2, M1, M2, MAIN = (f"tst-dr-{x}" for x in ("ai0", "ai1", "c1", "c2", "m1", "m2", "main"))
DEVICES = [(AI0, "ai_module", {}), (AI1, "ai_module", {}), (C1, "compressor", {"rated_kw": 11}), (C2, "compressor", {"rated_kw": 11}),
           (M1, "meter", {}), (M2, "meter", {}), (MAIN, "meter", {"role": "main"})]
POINTS = [(AI0, "p_tank"), (AI1, "p_tank"), (M1, "p_total"), (M2, "p_total"), (MAIN, "p_total")]


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class DashboardsRetiredDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg.types.json import Jsonb
        from psycopg_pool import ConnectionPool

        from newco import api
        cls.api = api
        cls.c = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True})
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.addClassCleanup(cls._finish)
        cls.clean()
        cls.tenant, ou = cls.c.execute("SELECT tenant_id, org_unit_id FROM station WHERE code = %s", (SEED_STATION,)).fetchone()
        cls.sid, tz = cls.c.execute("INSERT INTO station (tenant_id, org_unit_id, code, name) VALUES (%s, %s, %s, '测试站·看板移出') "
                                    "RETURNING id, timezone", (cls.tenant, ou, STATION)).fetchone()
        cls.st = {"id": cls.sid, "code": STATION, "name": "测试站·看板移出", "tz": tz, "tenant_id": cls.tenant}
        cls.dev, cls.pt = {}, {}
        for code, kind, rated in DEVICES:
            cls.dev[code] = cls.c.execute(
                "INSERT INTO device (tenant_id, station_id, code, name, kind, rated) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                (cls.tenant, cls.sid, code, "测试 " + code, kind, Jsonb(rated))).fetchone()[0]
        for meter, comp in ((M1, C1), (M2, C2)):
            cls.c.execute("UPDATE device SET measures_device_id = %s WHERE id = %s", (cls.dev[comp], cls.dev[meter]))
        for code, key in POINTS:
            cls.pt[code] = cls.c.execute("INSERT INTO point (tenant_id, device_id, key, status, expected_interval_s) "
                                         "VALUES (%s, %s, %s, 'active', 5) RETURNING id", (cls.tenant, cls.dev[code], key)).fetchone()[0]

    @classmethod
    def clean(cls):
        st = "(SELECT id FROM station WHERE code = %s)"
        dv = f"(SELECT id FROM device WHERE station_id IN {st})"
        cls.c.execute(f"DELETE FROM telemetry WHERE point_id IN (SELECT id FROM point WHERE device_id IN {dv})", (STATION,))
        cls.c.execute(f"DELETE FROM point WHERE device_id IN {dv}", (STATION,))
        cls.c.execute(f"UPDATE device SET measures_device_id = NULL WHERE station_id IN {st}", (STATION,))
        cls.c.execute(f"DELETE FROM device WHERE station_id IN {st}", (STATION,))
        cls.c.execute("DELETE FROM station WHERE code = %s", (STATION,))

    @classmethod
    def _finish(cls):
        try:
            cls.clean()
        finally:
            cls.api.pool = cls._orig_pool
            cls.pool.close()
            cls.c.close()

    def setUp(self):
        self.c.execute("UPDATE device SET status = 'active' WHERE station_id = %s", (self.sid,))

    def retire(self, *codes):
        self.c.execute("UPDATE device SET status = 'retired' WHERE id = ANY(%s)", ([self.dev[x] for x in codes],))

    def restore(self):
        self.c.execute("UPDATE device SET status = 'active' WHERE station_id = %s", (self.sid,))

    # ---- 各处的结果，整理成好比的形状 ----
    def power(self):
        """历史曲线「全站总功率」用哪些表、是不是总表、总表是不是被移出了。"""
        rows = self.api._site_power_rows(self.c, self.sid)
        return [r[0] for r in rows], any(r[2] for r in rows), self.api._main_meter_removed(self.c, self.sid)

    def picker(self):
        """测点选择器：[(设备, 是否已移出)]，按页面上的顺序；加上「全站总功率」虚拟点的说明（没有这个点 = None）。"""
        out = self.api.history_points(self.st)["groups"]
        note = next((p.get("note") for g in out if g["device"] == "site" for p in g["points"]), None)
        return [(g["device"], g["retired"]) for g in out if g["device"] != "site"], note

    def meta(self):
        m = self.api._station_meta(self.c, self.sid)
        return ({x["code"]: x["p_pid"] for x in m["machines"]}, sorted(d["code"] for d in m["devices"]), m["status"],
                m["site_points"].get("p_tank"))

    def twin_compressors(self):
        lay = self.api._twin_layout(self.st)
        return sorted(d["device"] for d in lay["devices"] if d["type"] == "compressor"), \
            {k: v["status"] for d in lay["devices"] for k, v in d["points"].items() if d.get("device") == C1}

    def pending(self):
        return self.c.execute(f"SELECT {self.api.PENDING_SQL} FROM station s WHERE s.id = %s", (self.sid,)).fetchone()[0]

    def everything(self):
        return self.power(), self.picker(), self.meta(), self.twin_compressors(), self.pending(), \
            sorted(self.api._meter_points(self.c, self.sid, "p_total"))

    # ---- 用例 ----
    def test_baseline_then_restore_is_identical(self):
        base = self.everything()
        self.assertEqual(base[0], ([self.pt[MAIN]], True, False))                      # 有总表：只用总表
        self.assertEqual(base[1], ([(AI0, False), (AI1, False), (M1, False), (M2, False), (MAIN, False)], None))
        self.assertEqual(base[2], ({C1: self.pt[M1], C2: self.pt[M2]}, sorted(self.dev), "active", self.pt[AI0]))
        self.assertEqual(base[3], ([C1, C2], {"p_kw": "active"}))
        self.assertEqual(base[4:], (False, sorted([self.pt[M1], self.pt[M2], self.pt[MAIN]])))
        self.retire(AI0, C2, M1, MAIN)
        self.assertNotEqual(self.everything(), base)
        self.restore()
        self.assertEqual(self.everything(), base)                                       # 移回后和开始完全一样

    def test_main_meter_removed_falls_back_to_sum_with_note(self):
        note = self.api.MAIN_REMOVED_NOTE
        self.retire(MAIN)
        self.assertEqual(self.power(), ([self.pt[M1], self.pt[M2]], False, True))       # 按分表合计，并且知道是总表被移出了
        groups, vnote = self.picker()
        self.assertEqual(groups, [(AI0, False), (AI1, False), (M1, False), (M2, False), (MAIN, True)])   # 已移出的排最后，仍然可选
        self.assertEqual(vnote, f"{note}（2 块电表）")
        site = self.api._resolve_point(self.c, self.st, "site:p_total")
        self.assertEqual((site["ids"], site["device_name"]), ([self.pt[M1], self.pt[M2]], f"全站（{note}）"))
        old = self.api._resolve_point(self.c, self.st, f"{MAIN}:p_total")                # 显式选已移出的表：能取，名字带后缀
        self.assertEqual((old["ids"], old["device_name"]), ([self.pt[MAIN]], "测试 " + MAIN + self.api.RETIRED_SUFFIX))
        # 实时页：总功率 = 两块分表之和，带说明；不是空
        for code, kw in ((M1, 10.0), (M2, 12.5)):
            self.c.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) "
                           "VALUES (clock_timestamp(), %s, %s, %s, 'GOOD', 'GOOD')", (self.tenant, self.pt[code], kw))
        proc = self.api._realtime(self.st)["process"]
        self.assertEqual((proc["total_kw"], proc["total_note"]), (22.5, note))
        self.restore()                                                                   # 总表移回：不再有说明（总表自己没数，总功率为空）
        proc = self.api._realtime(self.st)["process"]
        self.assertEqual((proc["total_kw"], proc["total_note"]), (None, None))
        self.assertEqual(self.picker()[1], None)

    def test_no_main_meter_station_has_no_note(self):
        """本来就没有总表的站（空压站）：分表之和是正常口径，不能带「总表已移出」的说明。"""
        self.c.execute("UPDATE device SET rated = '{}' WHERE id = %s", (self.dev[MAIN],))
        try:
            self.assertEqual(self.power(), ([self.pt[M1], self.pt[M2], self.pt[MAIN]], False, False))
            self.assertEqual(self.picker()[1], "3 块电表之和")
            self.retire(MAIN)
            self.assertEqual(self.power(), ([self.pt[M1], self.pt[M2]], False, False))  # 移出一块分表：合计里少它，不是变空
            self.assertEqual(self.picker()[1], "2 块电表之和")
        finally:
            self.c.execute("UPDATE device SET rated = '{\"role\": \"main\"}' WHERE id = %s", (self.dev[MAIN],))

    def test_overview_and_twin_exclude_retired(self):
        self.retire(C2)                 # 机器移出：不在机组清单、不在设备清单、孪生自动布局不给它节点；它的电表还在
        machines, devices, status, _ = self.meta()
        self.assertEqual((machines, C2 in devices, M2 in devices, status), ({C1: self.pt[M1]}, False, True, "active"))
        self.assertEqual(self.twin_compressors()[0], [C1])
        self.retire(M1)                 # 电表移出：机器还在，但没有功率测点了；孪生上这台机没有功率读数
        self.assertEqual(self.meta()[0], {C1: None})
        self.assertEqual(self.twin_compressors(), ([C1], {}))
        self.assertEqual(self.api._meter_points(self.c, self.sid, "p_total"), [self.pt[M2], self.pt[MAIN]])

    def test_site_alias_moves_to_module_in_use(self):
        self.assertEqual(self.api._site_points(self.c, self.sid)["p_tank"], self.pt[AI0])
        self.retire(AI0)                # 旧模块移出：site:p_tank 指向在用的那块；旧模块的历史按 设备:测点 仍能取
        self.assertEqual(self.api._site_points(self.c, self.sid)["p_tank"], self.pt[AI1])
        self.assertEqual(self.api._resolve_point(self.c, self.st, "site:p_tank")["ids"], [self.pt[AI1]])
        self.assertEqual(self.api._resolve_point(self.c, self.st, f"{AI0}:p_tank")["ids"], [self.pt[AI0]])

    def test_all_removed_station_is_pending_and_admin_lists_exclude(self):
        from newco import api_admin
        count = lambda: self.c.execute(f"SELECT count(*) FROM {api_admin.DEVICE_FROM} WHERE x.sid = %s", (self.sid,)).fetchone()[0]  # noqa: E731
        self.assertEqual((self.pending(), count()), (False, len(DEVICES)))
        self.retire(MAIN)
        self.assertEqual((self.pending(), count()), (False, len(DEVICES) - 1))          # 设备台账只列在用的
        self.retire(*self.dev)
        self.assertEqual((self.pending(), count(), self.meta()[2]), (True, 0, "pending"))   # 全部移出 = 等待接入
        self.assertEqual(self.picker()[0], [(AI0, True), (AI1, True), (M1, True), (M2, True), (MAIN, True)])  # 历史仍然可选


if __name__ == "__main__":
    unittest.main()
