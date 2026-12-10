"""看板各处的「当前状态」不含已移出项目的设备（device.status = retired）；历史曲线里它们的测点仍然可选（P1-06b 之二）。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_dashboards_retired_db

没设 TEST_DB_DSN 时跳过（CI 的 python-tests 有临时库）。

自己建一个站（只借演示站的租户和组织节点）：两块采集模块 AI0（旧）/ AI1 都有储气罐压力，两台空压机 C1 / C2 各一块电表 M1 / M2，
外加一块总进线表 MAIN。每个用例从「全部在用」开始，移出其中几台，对照移出前后的结果；最后都移回，结果要和开始一样。
"""
import copy
import os
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

DSN = os.environ.get("TEST_DB_DSN")
SEED_STATION = "st-demo-01"
STATION = "tst-db-retired"
AI0, AI1, C1, C2, M1, M2, MAIN = (f"tst-dr-{x}" for x in ("ai0", "ai1", "c1", "c2", "m1", "m2", "main"))
DEVICES = [(AI0, "ai_module", {}), (AI1, "ai_module", {}), (C1, "compressor", {"rated_kw": 11}), (C2, "compressor", {"rated_kw": 11}),
           (M1, "meter", {}), (M2, "meter", {}), (MAIN, "meter", {"role": "main"})]
POINTS = [(AI0, "p_tank"), (AI1, "p_tank"), (M1, "p_total"), (M2, "p_total"), (MAIN, "p_total")]


def set_total(c, device_id, on: bool):
    """把一块表设成 / 取消总表。P1-13a 起各处读 energy_meter.is_total；rated.role 一并改，数据形状同迁移回填后的冷站种子。"""
    c.execute("UPDATE device SET rated = %s::jsonb WHERE id = %s", ('{"role": "main"}' if on else "{}", device_id))
    c.execute("INSERT INTO energy_meter (device_id, station_id, is_total) SELECT id, station_id, %s FROM device WHERE id = %s "
              "ON CONFLICT (device_id) DO UPDATE SET is_total = EXCLUDED.is_total", (on, device_id))


GW = "tst-dr-gw"                 # 只在网关设备数那条用例里建，用完就删（站里多一台没上报过的网关会让实时页把测点判成断线）
OLD_C2 = "old-c2"                # 手写孪生布局里 C2 那个节点的 id（故意和设备 code 不同，看名字退回成节点 id）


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
        set_total(cls.c, cls.dev[MAIN], True)
        for meter, comp in ((M1, C1), (M2, C2)):
            cls.c.execute("UPDATE device SET measures_device_id = %s WHERE id = %s", (cls.dev[comp], cls.dev[meter]))
        for code, key in POINTS:
            cls.pt[code] = cls.c.execute("INSERT INTO point (tenant_id, device_id, key, status, expected_interval_s) "
                                         "VALUES (%s, %s, %s, 'active', 5) RETURNING id", (cls.tenant, cls.dev[code], key)).fetchone()[0]

    @classmethod
    def clean(cls):
        st = "(SELECT id FROM station WHERE code = %s)"
        dv = f"(SELECT id FROM device WHERE station_id IN {st})"
        cls.c.execute(f"DELETE FROM alarm WHERE station_id IN {st}", (STATION,))      # alarm_event 跟着级联删
        cls.c.execute(f"DELETE FROM telemetry WHERE point_id IN (SELECT id FROM point WHERE device_id IN {dv})", (STATION,))
        cls.c.execute(f"DELETE FROM point WHERE device_id IN {dv}", (STATION,))
        cls.c.execute(f"UPDATE device SET measures_device_id = NULL WHERE station_id IN {st}", (STATION,))
        cls.c.execute(f"DELETE FROM device WHERE station_id IN {st}", (STATION,))
        cls.c.execute(f"DELETE FROM gateway WHERE station_id IN {st}", (STATION,))
        cls.c.execute(f"DELETE FROM diag_hourly WHERE station_id IN {st}", (STATION,))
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

    def fresh(self):
        """清掉 api 的短缓存（孪生布局缓存 30 s、场景取数 2 s）：改了设备状态之后要重新查库。"""
        with self.api._cache_lock:
            self.api._cache.clear()

    def feed(self, **kw):
        """给电表写一条刚采到的有效功率，例：feed(**{M1: 10.0})。"""
        for code, v in kw.items():
            self.c.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) "
                           "VALUES (clock_timestamp(), %s, %s, %s, 'GOOD', 'GOOD')", (self.tenant, self.pt[code], v))

    def test_series_site_total_uses_main_meter_only(self):
        """近期曲线（/api/series、/api/points/site:p_total/series 用的 _point_series）的全站总功率和历史曲线同口径：
        有在用的总进线表就只用它，不把总表和分表加在一起；总表移出后才按分表合计。
        钉的是 _point_series 里 p_total 走 _site_power_rows——改回「所有在用电表之和」时第一步得 52.5。"""
        wipe = lambda: self.c.execute("DELETE FROM telemetry WHERE point_id = ANY(%s)", (list(self.pt.values()),))   # noqa: E731
        wipe()                    # 别的用例写过的样本不要混进同一格
        self.addCleanup(wipe)     # 自己写的也清掉：别的用例默认总表从没上过数
        ts = self.c.execute("SELECT date_trunc('second', clock_timestamp())").fetchone()[0]
        for code, v in ((M1, 10.0), (M2, 12.5), (MAIN, 30.0)):   # 同一个采样时刻三块表各一条
            self.c.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) "
                           "VALUES (%s, %s, %s, %s, 'GOOD', 'GOOD')", (ts, self.tenant, self.pt[code], v))
        last = lambda: self.api._point_series(self.c, self.st, "site:p_total", 5, None)["data"][-1][1]   # noqa: E731
        self.assertAlmostEqual(last(), 30.0)
        self.assertEqual(self.api._resolve_point(self.c, self.st, "site:p_total")["ids"], [self.pt[MAIN]])   # 历史曲线用的是同一块表
        self.retire(MAIN)
        self.assertAlmostEqual(last(), 22.5)
        self.assertEqual(sorted(self.api._resolve_point(self.c, self.st, "site:p_total")["ids"]), sorted([self.pt[M1], self.pt[M2]]))
        self.restore()
        self.assertAlmostEqual(last(), 30.0)

    def hand_layout(self):
        """假装这个站有一份手写孪生布局（两台机各一个节点，功率取各自的电表）；每次返回一份新的，免得被改。"""
        raw = {"version": 1, "station": STATION, "devices": [
            {"id": C1, "type": "compressor", "device": C1, "points": {"p_kw": f"{M1}:p_total"}},
            {"id": OLD_C2, "type": "compressor", "device": C2, "points": {"p_kw": f"{M2}:p_total"}}], "links": []}
        from newco import twin
        # 照常把调用方的逐项核对（fix）作用在文档上：否则 _twin_layout 传进来的 reconcile 被吞掉，「已移出不算别站」钉不住
        return mock.patch.object(twin, "load_layout", side_effect=lambda *a, fix=None, **k: (fix or (lambda d: d))(copy.deepcopy(raw)))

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

    def caveat(self):
        """「全站总功率」虚拟点上要直接显示在页面上的口径说明（没有这个点或没有说明 = None）。"""
        out = self.api.history_points(self.st)["groups"]
        return next((p.get("caveat") for g in out if g["device"] == "site" for p in g["points"]), None)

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
        self.assertEqual(self.caveat(), note)                                            # 页面直接显示的那句（不只在悬停提示里）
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

    def test_two_main_meters_removed_only_when_both_are(self):
        """钉 _main_meter_removed 里的「AND NOT bool_or(d.status <> 'retired')」：两块总表只移出一块不算「总表已移出」，
        总功率仍然只用剩下那块总表，各处不带说明；两块都移出才算，改按分表合计。删掉那半句，「移出一块」这步就红。"""
        set_total(self.c, self.dev[M1], True)
        self.addCleanup(set_total, self.c, self.dev[M1], False)
        note = self.api.MAIN_REMOVED_NOTE
        self.addCleanup(self.c.execute, "DELETE FROM telemetry WHERE point_id = %s", (self.pt[MAIN],))   # 别的用例默认 MAIN 从没上过数
        rows, is_main, removed = self.power()
        self.assertEqual((len(rows), is_main, removed), (1, True, False))                # 两块总表都在用：只用其中一块总表
        self.retire(M1)
        self.assertEqual(self.power(), ([self.pt[MAIN]], True, False))                   # 移出一块：还有总表，用剩下那块
        self.assertEqual((self.picker()[1], self.caveat()), (None, None))                # 有总表就没有「全站」这个虚拟点
        self.assertEqual(self.api._resolve_point(self.c, self.st, "site:p_total")["device_name"], "总进线电表")
        self.feed(**{MAIN: 30.0, M2: 12.5})
        proc = self.api._realtime(self.st)["process"]
        self.assertEqual((proc["total_kw"], proc["total_note"]), (30.0, None))           # 只读总表，不加分表，不带说明
        self.retire(MAIN)
        self.assertEqual(self.power(), ([self.pt[M2]], False, True))                     # 两块都移出：算「总表已移出」
        self.assertEqual(self.caveat(), note)

    def test_main_removed_with_single_sub_meter_still_explains(self):
        """钉 history_points 里「总表被移出时只剩一块分表也出站级点」（第 1 轮评审）：移出 MAIN 和 M2、只留 M1，
        选择器里仍有带 caveat 的「全站总功率」，取数就是 M1，实时页带说明。
        对照：本来就没有总表、只有一块表的站，不出这个点，也不带说明。"""
        note = self.api.MAIN_REMOVED_NOTE
        self.retire(MAIN, M2)
        self.assertEqual(self.power(), ([self.pt[M1]], False, True))
        groups, vnote = self.picker()
        self.assertEqual(groups, [(AI0, False), (AI1, False), (M1, False), (M2, True), (MAIN, True)])
        self.assertEqual((vnote, self.caveat()), (f"{note}（1 块电表）", note))
        site = self.api._resolve_point(self.c, self.st, "site:p_total")
        self.assertEqual((site["ids"], site["device_name"], site["virtual"]), ([self.pt[M1]], f"全站（{note}）", True))
        self.assertEqual(self.api._meter_points(self.c, self.sid, "p_total"), [self.pt[M1]])    # 在用的电表只剩这一块
        self.feed(**{M1: 10.0, M2: 12.5})                                                # 已移出的 M2 还在上数也不算
        proc = self.api._realtime(self.st)["process"]
        self.assertEqual((proc["total_kw"], proc["total_partial"], proc["total_note"]), (10.0, None, note))
        # 对照：MAIN 不是总表（本站本来就没有总表），同样只留 M1 在用
        set_total(self.c, self.dev[MAIN], False)
        try:
            self.assertEqual(self.power(), ([self.pt[M1]], False, False))
            self.assertEqual((self.picker()[1], self.caveat()), (None, None))            # 没有「全站」虚拟点
            proc = self.api._realtime(self.st)["process"]
            self.assertEqual((proc["total_kw"], proc["total_note"]), (10.0, None))
            self.assertEqual(self.api._resolve_point(self.c, self.st, "site:p_total")["device_name"], "全站（各电表之和）")
        finally:
            set_total(self.c, self.dev[MAIN], True)

    def test_main_removed_and_one_sub_meter_silent_gives_both_hints(self):
        """钉 _realtime 的 total_partial 和 total_note 互不排斥（第 1 轮评审）：总表移出、两块分表只有一块有新数据，
        总功率为空，同时给出「缺表」和「总表已移出，按分表合计」，页面两句都要显示。"""
        self.c.execute("DELETE FROM telemetry WHERE point_id = ANY(%s)", ([self.pt[M1], self.pt[M2]],))   # 别的用例可能刚写过数
        self.retire(MAIN)
        self.feed(**{M1: 10.0})                                                          # M2 没有数
        proc = self.api._realtime(self.st)["process"]
        self.assertEqual((proc["total_kw"], proc["total_partial"], proc["total_note"]),
                         (None, {"covered": 1, "of": 2}, self.api.MAIN_REMOVED_NOTE))
        self.feed(**{M2: 12.5})                                                          # 补上：缺表提示消失，说明还在
        proc = self.api._realtime(self.st)["process"]
        self.assertEqual((proc["total_kw"], proc["total_partial"], proc["total_note"]), (22.5, None, self.api.MAIN_REMOVED_NOTE))

    def test_alarm_detail_prefers_devices_in_use(self):
        """钉 alarm_detail 里两句 SQL 的顺序（第 1 轮评审）：
        机器 → 电表：同一台机挂着已移出的旧表和在用的新表时取在用的（旧表 id 更小，光按 id 排会取到旧表）；
        只剩已移出的表时仍取它（老告警还能看）。被测设备 → 测点（sensor_open 取第一项）同理，在用模块上的排前面。"""
        from fastapi.testclient import TestClient

        from newco import auth
        tok = auth.new_token()
        n = self.c.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                           "FROM users WHERE login = 'platform-admin'", (auth.token_hash(tok),)).rowcount
        self.assertEqual(n, 1, "临时库里没有 platform-admin")
        self.addCleanup(self.c.execute, "DELETE FROM auth_session WHERE token_hash = %s", (auth.token_hash(tok),))
        # C1 上挂两块表：M1（id 小，当旧表）和 M2（当新表）；两块采集模块的储气罐压力都标成量 C1
        self.c.execute("UPDATE device SET measures_device_id = %s WHERE id = %s", (self.dev[C1], self.dev[M2]))
        self.addCleanup(self.c.execute, "UPDATE device SET measures_device_id = %s WHERE id = %s", (self.dev[C2], self.dev[M2]))
        self.c.execute("UPDATE point SET measures_device_id = %s WHERE id = ANY(%s)", (self.dev[C1], [self.pt[AI0], self.pt[AI1]]))
        self.addCleanup(self.c.execute, "UPDATE point SET measures_device_id = NULL WHERE id = ANY(%s)", ([self.pt[AI0], self.pt[AI1]],))
        self.addCleanup(self.c.execute, "DELETE FROM alarm WHERE station_id = %s", (self.sid,))
        aid = {rule: self.c.execute(
            "INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at) "
            "VALUES (%s, %s, %s, %s, 'warning', '测试告警', now() - interval '1 hour') RETURNING id",
            (self.tenant, self.sid, rule, C1)).fetchone()[0] for rule in ("cycles_high", "sensor_open")}
        client = TestClient(self.api.app)

        def points():
            out = []
            for rule in ("cycles_high", "sensor_open"):
                r = client.get(f"/api/alarms/{aid[rule]}", cookies={auth.COOKIE: tok})
                self.assertEqual(r.status_code, 200, r.text)
                out.append(r.json()["points"])
            return out
        self.assertEqual(points(), [[f"{M1}:p_total"], [f"{AI0}:p_tank"]])               # 都在用：取 id 小的，顺序固定
        self.retire(M1, AI0)
        self.assertEqual(points(), [[f"{M2}:p_total"], [f"{AI1}:p_tank"]])               # 旧的移出：取在用的那块
        self.retire(M2, AI1)
        self.assertEqual(points(), [[f"{M1}:p_total"], [f"{AI0}:p_tank"]])               # 只剩已移出的：仍然给出曲线用的测点

    def test_no_main_meter_station_has_no_note(self):
        """本来就没有总表的站（空压站）：分表之和是正常口径，不能带「总表已移出」的说明。"""
        set_total(self.c, self.dev[MAIN], False)
        try:
            self.assertEqual(self.power(), ([self.pt[M1], self.pt[M2], self.pt[MAIN]], False, False))
            self.assertEqual(self.picker()[1], "3 块电表之和")
            self.retire(MAIN)
            self.assertEqual(self.power(), ([self.pt[M1], self.pt[M2]], False, False))  # 移出一块分表：合计里少它，不是变空
            self.assertEqual(self.picker()[1], "2 块电表之和")
            self.assertIsNone(self.caveat())
        finally:
            set_total(self.c, self.dev[MAIN], True)

    def test_overview_and_twin_exclude_retired(self):
        self.retire(C2)                 # 机器移出：不在机组清单、不在设备清单、孪生自动布局不给它节点；它的电表还在
        machines, devices, status, _ = self.meta()
        self.assertEqual((machines, C2 in devices, M2 in devices, status), ({C1: self.pt[M1]}, False, True, "active"))
        self.assertEqual(self.twin_compressors()[0], [C1])
        self.retire(M1)                 # 电表移出：机器还在，但没有功率测点了；孪生上这台机没有功率读数
        self.assertEqual(self.meta()[0], {C1: None})
        self.assertEqual(self.twin_compressors(), ([C1], {}))
        self.assertEqual(sorted(self.api._meter_points(self.c, self.sid, "p_total")), sorted([self.pt[M2], self.pt[MAIN]]))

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

    # ---- 自审补的：下面每条钉住产品代码里的一个条件，把那个条件删掉这条就红 ----
    def test_hourly_trend_counts_machines_in_use_only(self):
        """钉 _hourly_trend 的「if subj not in in_use: continue」：已移出的机器这个小时还有小时聚合，也不算进小趋势。"""
        self.addCleanup(self.c.execute, "DELETE FROM diag_hourly WHERE station_id = %s", (self.sid,))
        self.c.execute("DELETE FROM diag_hourly WHERE station_id = %s", (self.sid,))
        for code, kwh in ((C1, 5.0), (C2, 7.0)):     # 两台机当前这个小时各一行小时聚合
            self.c.execute("INSERT INTO diag_hourly (tenant_id, station_id, subject, hour, good_s, load_s, unload_s, kwh) "
                           "VALUES (%s, %s, %s, date_trunc('hour', now()), 3600, 1800, 1800, %s)", (self.tenant, self.sid, code, kwh))
        trend = lambda: self.api._hourly_trend(  # noqa: E731
            self.sid, self.api._station_meta(self.c, self.sid), ZoneInfo(self.st["tz"]))["hours"]
        self.assertEqual([h["kwh"] for h in trend()], [12.0])       # 两台都在用：5 + 7
        self.retire(C2)
        self.assertEqual([h["kwh"] for h in trend()], [5.0])        # C2 移出：只剩 C1 的
        self.restore()
        self.assertEqual([h["kwh"] for h in trend()], [12.0])

    def test_hand_layout_keeps_nodes_of_retired_devices(self):
        """钉 _twin_layout 里 check_ownership(raw, every, every_pstat)：归属校验用全部设备。手写布局里留着已移出的设备
        不算配置错——整份布局不能被换成自动布局，节点还在（名字退回成节点 id），它的测点标「缺失」。"""
        def nodes():
            self.fresh()
            lay = self.api._twin_layout(self.st)
            return (lay["layout_warning"], lay.get("generated"),
                    {d["id"]: (d["name"], {k: v["status"] for k, v in d["points"].items()}) for d in lay["devices"]})
        with self.hand_layout():
            self.assertEqual(nodes(), (None, None, {C1: ("测试 " + C1, {"p_kw": "active"}), OLD_C2: ("测试 " + C2, {"p_kw": "active"})}))
            self.retire(C2, M1)        # 一台机、另一台机的电表被移出：布局照用，没有「已改用自动布局」的提示
            self.assertEqual(nodes(), (None, None, {C1: ("测试 " + C1, {"p_kw": "missing"}), OLD_C2: (OLD_C2, {"p_kw": "active"})}))

    def test_twin_live_treats_points_of_retired_devices_as_missing(self):
        """钉 _twin_live 取实时值那句 SQL 的 IN_USE：布局还引用着已移出电表的测点时，不取它的实时值（哪怕它还在上数）。"""
        def kw(node):
            self.fresh()
            dev = self.api._twin_live(self.st)["devices"][node]
            return next(v["value"] for v in dev["values"] if v["key"] == "p_kw")
        with self.hand_layout():
            self.feed(**{M1: 10.0, M2: 12.5})
            self.assertEqual((kw(C1), kw(OLD_C2)), (10.0, 12.5))
            self.retire(M1)
            self.feed(**{M1: 10.0, M2: 12.5})       # 移出后网关还没换配置，旧表照样上数
            self.assertEqual((kw(C1), kw(OLD_C2)), (None, 12.5))
        self.fresh()

    def test_realtime_point_measures_hides_retired_device(self):
        """钉 _realtime 测点查询里 LEFT JOIN device md 的 IN_USE：测点上「测 xx」不带已移出设备的名字，测点本身还在。"""
        self.c.execute("UPDATE point SET measures_device_id = %s WHERE id = %s", (self.dev[C1], self.pt[AI1]))
        self.addCleanup(self.c.execute, "UPDATE point SET measures_device_id = NULL WHERE id = %s", (self.pt[AI1],))

        def measures():
            card = next(d for d in self.api._realtime(self.st)["devices"] if d["code"] == AI1)
            return [(p["key"], p["measures"]) for p in card["points"]]
        self.assertEqual(measures(), [("p_tank", {"code": C1, "name": "测试 " + C1})])
        self.retire(C1)
        self.assertEqual(measures(), [("p_tank", None)])

    def test_gateway_device_count_excludes_retired(self):
        """钉 api_admin 两处网关「设备数」子查询里的 d.status <> 'retired'：_gateway_rows（运营概览、项目详情）
        和 gateways_list（网关状态页）都不数已移出的设备。"""
        from fastapi.testclient import TestClient

        from newco import api_admin, auth
        tok = auth.new_token()
        n = self.c.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                           "FROM users WHERE login = 'platform-admin'", (auth.token_hash(tok),)).rowcount
        self.assertEqual(n, 1, "临时库里没有 platform-admin")
        self.addCleanup(self.c.execute, "DELETE FROM auth_session WHERE token_hash = %s", (auth.token_hash(tok),))
        self.c.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status) VALUES (%s, %s, %s, '看板移出测试', 'active')",
                       (GW, self.tenant, self.sid))
        self.addCleanup(self.c.execute, "DELETE FROM gateway WHERE id = %s", (GW,))
        self.c.execute("UPDATE device SET gateway_id = %s WHERE id = ANY(%s)", (GW, [self.dev[x] for x in (M1, M2, MAIN)]))
        self.addCleanup(self.c.execute, "UPDATE device SET gateway_id = NULL WHERE station_id = %s", (self.sid,))   # 后登记的先跑：先解绑再删网关
        client = TestClient(self.api.app)

        def counts():
            rows = api_admin._gateway_rows(self.c, ["g.id = %s"], [GW])
            r = client.get("/api/admin/gateways", params={"q": GW, "page_size": 100}, cookies={auth.COOKIE: tok})
            self.assertEqual(r.status_code, 200, r.text)
            return [g["devices"] for g in rows], [g["devices"] for g in r.json()["items"] if g["id"] == GW]
        self.assertEqual(counts(), ([3], [3]))
        self.retire(MAIN)
        self.assertEqual(counts(), ([2], [2]))
        self.retire(M1, M2)
        self.assertEqual(counts(), ([0], [0]))

    def test_scene_energy_today_uses_main_meter_in_use_only(self):
        """钉 _scene_env 取总进线表那句 SQL 的 IN_USE 和 ORDER BY d.id：冷站「今日电量」只读在用的总表；
        总表被移出后取不到表，energy_today 为 None（页面显示为空），不会一直读已移出那块表。"""
        def energy_point(code):
            pid = self.c.execute("INSERT INTO point (tenant_id, device_id, key, status, expected_interval_s) "
                                 "VALUES (%s, %s, 'energy_imp_kwh', 'active', 60) RETURNING id", (self.tenant, self.dev[code])).fetchone()[0]
            self.addCleanup(self.c.execute, "DELETE FROM point WHERE id = %s", (pid,))
            return pid
        e_main = energy_point(MAIN)
        scene = {"refs": {"p1": f"{M1}:p_total"}, "derived": {}, "_compiled": {}, "_order": []}   # 最小的场景配置：一个引用、没有派生量
        used = []

        def fake_energy(c, meters, start, end):   # 不真的算电量（要 1 分钟连续聚合），只记下用了哪块表
            used.append(meters)
            return {"kwh": 12.3, "first_t": None, "missing": []}

        def today():
            self.fresh()
            used.clear()
            return self.api._scene_env(self.st)["env"]["energy_today"], list(used)
        with mock.patch.object(self.api, "_scene", return_value=scene), mock.patch.object(self.api, "_energy", side_effect=fake_energy):
            self.assertEqual(today(), (12.3, [[(e_main, 600.0)]]))
            self.retire(MAIN)
            self.assertEqual(today(), (None, []))                    # 总表移出：没有表可读，今日电量为空
            self.restore()
            # 两块在用的总表（配置上不该有，万一有）：固定取设备 id 最小的那块，不看库里行的物理顺序
            e_m1 = energy_point(M1)
            set_total(self.c, self.dev[M1], True)
            self.addCleanup(set_total, self.c, self.dev[M1], False)
            self.assertEqual(today(), (12.3, [[(e_m1, 600.0)]]))
            self.retire(M1)
            self.assertEqual(today(), (12.3, [[(e_main, 600.0)]]))   # 小 id 的那块移出：换成在用的那块
        self.fresh()


if __name__ == "__main__":
    unittest.main()
