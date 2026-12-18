"""「对不上的数」接口：SQL 真跑、五种条目、已经配好的拒收不再列、开关、权限、缓存和条数上限。

没设 TEST_DB_DSN 时跳过（CI 有临时库）。造数沿用用能分析的库测试：自己建站、用完删；接口走 newco_api 账号（同时验证库授权够用）。
"""
import json
import os
import unittest
import uuid
from datetime import timedelta
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import api_energy as AE
from newco import energy as E
from newco import mismatch as M
from tests import test_energy_analysis_db as base
from tests.test_admin_rules_db import RulesApiBase

DSN, SH, DAY = base.DSN, base.SH, base.DAY
# 加这个功能之前 /api/stations 的完整响应（在 origin/main c5922a6d 上用同一份测试数据、同一个账号跑出来的；id、code 按本次建的站代入）
BASE_TOP = {"tenant": {"id": "t-demo", "name": "AI 节能示范项目"}, "license_enforced": False, "product_enforced": False,
            "product_pages": {"energy_analysis": "energy", "realtime": "ops", "report": "ops"}, "energy_config": True}
BASE_NODE = {"name": "测试站·对不上的数", "status": "active", "online": False, "simulated": False, "products": ["energy", "ops"],
             "license": {"state": "suspended", "starts_on": None, "ends_on": None, "days_left": None, "reminder": None, "blocked": False, "products": None}}
BASE_STATION = {**BASE_NODE, "path": ["AI 节能示范项目", "华东一厂", "测试站·对不上的数"], "roles": ["platform_admin"]}
NOW = DAY + timedelta(days=1, hours=10)   # 「昨天」= DAY


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class MismatchDbTest(unittest.TestCase):
    q, station, dev, feed, refresh, _finish = (base.EnergyAnalysisDbTest.__dict__[k] for k in ("q", "station", "dev", "feed", "refresh", "_finish"))
    get, fresh = base.EnergyAnalysisDbTest.get, base.EnergyAnalysisDbTest.fresh

    @classmethod
    def build_day_station(cls):
        """一个站：总表 100 kW、分表 60 kW（缺口 40 %）；一台设备缺两个测点；一台设备停了；整台网关没上报；拒收两条。"""
        st = cls.st = cls.station("测试站·对不上的数")
        cls.gws = [f"zz-mm-{uuid.uuid4().hex[:8]}" for _ in range(2)]
        for g in cls.gws:
            cls.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name) VALUES (%s, %s, %s, %s)", (g, cls.tenant, st["id"], "测试网关"))
        cls.addClassCleanup(cls.clean)   # 比基类的清理先跑
        old = DAY - timedelta(days=3)

        def add(code, gw, points, kind="meter"):
            did = cls.dev(st, code, kind=kind)
            cls.su.execute("UPDATE device SET gateway_id = %s, created_at = %s WHERE id = %s", (gw, old, did))
            return did, [cls.q("INSERT INTO point (tenant_id, device_id, key, name, status, created_at) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                               cls.tenant, did, k, f"测点{k}", s, old)[0] for k, s in points]
        a, b = cls.gws
        for code, kw, total in (("main", 100, True), ("sub", 60, False)):
            did, (pid,) = add(code, a, [(E.E_KEY, "active")])
            cls.su.execute("INSERT INTO energy_meter (device_id, is_total) VALUES (%s, %s)", (did, total))
            cls.feed(pid, DAY - timedelta(hours=1), NOW, base.EnergyAnalysisDbTest.counter(kw))
        _, pids = add("part", a, [("t1", "active"), ("t2", "pending"), ("t3", "pending")], "sensor")
        cls.feed(pids[0], NOW - timedelta(hours=1), NOW, lambda t: 1.0)
        _, pids = add("dead", a, [("t1", "active")], "sensor")
        cls.feed(pids[0], DAY - timedelta(hours=2), DAY - timedelta(hours=1), lambda t: 1.0)
        add("off1", b, [("t1", "pending")], "sensor")
        add("off2", b, [("t1", "active")], "sensor")
        cls.su.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, n_rows, ts_recv) VALUES (%s, %s, %s, 1, 1, 1, %s)",
                       (cls.tenant, a, uuid.uuid4(), NOW - timedelta(minutes=1)))
        rej = [(a, "ghost", "", "device_unknown", NOW), (a, "part", "t1", "point_unknown", NOW), (a, "part", "zz", "point_unknown", NOW),
               (a, "main", "", "device_unknown", NOW), (a, "long-ago", "", "device_unknown", NOW - timedelta(hours=25)),
               (a, "off1", "", "device_wrong_gateway", NOW)]
        for r in rej:
            cls.su.execute("INSERT INTO ingest_reject (tenant_id, gateway_id, device_code, point_key, reason, count, last_at) "
                           "VALUES (%s, %s, %s, %s, %s, 1, %s)", (cls.tenant, *r))
        cls.refresh(DAY - timedelta(hours=3), NOW + timedelta(hours=1))

    @classmethod
    def clean(cls):
        for sql in ("DELETE FROM ingest_reject WHERE gateway_id = ANY(%s)", "DELETE FROM ingest_batch WHERE gateway_id = ANY(%s)",
                    "UPDATE device SET gateway_id = NULL WHERE gateway_id = ANY(%s)", "DELETE FROM gateway WHERE id = ANY(%s)"):
            cls.su.execute(sql, (cls.gws,))

    @classmethod
    def setUpClass(cls):
        os.environ["DATA_MISMATCH"] = "1"
        cls.addClassCleanup(os.environ.pop, "DATA_MISMATCH", None)
        base.EnergyAnalysisDbTest.__dict__["setUpClass"].__func__(cls)

    def setUp(self):
        self.fresh()

    def collect(self, now=NOW, st=None):
        with self.pool.connection() as c:
            return M.collect(c, (st or self.st)["id"], SH, now)

    def test_five_kinds(self):
        d = self.collect()
        self.assertEqual((d["pending"], d["checks"], d["truncated"], d["total"]), (False, {"energy": "ok"}, False, len(d["items"])))
        a, b = self.gws[:2]
        self.assertEqual([(i["kind"], i["target"]["code"], i["target"]["gateway_id"]) for i in d["items"]],
                         [("silent", "dead", a), ("silent", None, b), ("reject", "ghost", a), ("reject", "off1", a), ("reject", "part", a),
                          ("energy_gap", "main", None), ("points", "part", a)])
        by = {(i["kind"], i["target"]["code"]): i["reason"] for i in d["items"]}
        self.assertIn("40%", by["energy_gap", "main"])
        self.assertIn("：zz", by["reject", "part"])          # t1 已经在点表里了，不再列
        self.assertNotIn("t1", by["reject", "part"])
        self.assertIn("2 个从来没有过有效数据", by["points", "part"])
        self.assertIn("2 台设备", by["silent", None])

    def test_incomplete_yesterday_not_compared(self):
        d = self.collect(now=NOW + timedelta(days=1))        # 「昨天」只有上午有数
        self.assertEqual(d["checks"]["energy"], "incomplete")
        self.assertNotIn("energy_gap", {i["kind"] for i in d["items"]})

    def test_pending_station_lists_nothing(self):
        st = self.station()
        did = self.dev(st, "new")
        self.su.execute("INSERT INTO point (tenant_id, device_id, key, status) VALUES (%s, %s, 't', 'pending')", (self.tenant, did))
        self.assertEqual((self.collect(st=st)["pending"], self.collect(st=st)["items"]), (True, []))

    def mini(self, *devs, gateway=True):
        """另建一个站，不动公用的那个。devs：(编码, {测点: 状态}, 设备列)；返回 (站, 网关, {编码: (设备 id, {测点: id})})。"""
        st, gw, old = self.station("测试站·对不上的数 2"), f"zz-mm-{uuid.uuid4().hex[:8]}", NOW - timedelta(days=3)
        self.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name) VALUES (%s, %s, %s, '测试网关')", (gw, self.tenant, st["id"]))
        self.gws.append(gw)
        self.su.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, n_rows, ts_recv) VALUES (%s, %s, %s, 1, 1, 1, %s)",
                        (self.tenant, gw, uuid.uuid4(), NOW - timedelta(minutes=1)))
        out = {}
        for code, points, cols in devs:
            did = self.dev(st, code, kind="meter" if E.E_KEY in points else "sensor")
            for k, v in {"gateway_id": gw, "created_at": old, "managed_by": "db", **cols}.items():
                self.su.execute(f"UPDATE device SET {k} = %s WHERE id = %s", (v, did))
            out[code] = did, {k: self.q("INSERT INTO point (tenant_id, device_id, key, status, created_at) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                                        self.tenant, did, k, s, old)[0] for k, s in points.items()}
        return st, gw, out

    def model(self):
        """一个型号 + 点表（k1、k2 两个测点）→ (型号 id, 点表 id)。"""
        tag = uuid.uuid4().hex[:8]
        bid = self.q("SELECT id FROM device_brand WHERE code = 'generic'")[0]
        cat = self.q("SELECT code FROM device_category ORDER BY code LIMIT 1")[0]
        mid = self.q("INSERT INTO device_model (category_code, brand_id, model_no) VALUES (%s, %s, %s) RETURNING id", cat, bid, f"zz-{tag}")[0]
        vid = self.q("INSERT INTO model_variant (model_id) VALUES (%s) RETURNING id", mid)[0]
        pid = self.q("INSERT INTO model_profile (model_id, variant_id, version, transport, content) VALUES (%s, %s, 1, 'modbus', %s) RETURNING id",
                     mid, vid, json.dumps({"points": [{"key": "k1"}, {"key": "k2"}]}))[0]
        for t, i in (("device_model", mid), ("model_variant", vid), ("model_profile", pid)):
            self.addCleanup(self.su.execute, f"DELETE FROM {t} WHERE id = %s", (i,))
        return mid, pid

    def reject(self, gw, *rows):
        for code, key, reason in rows:
            self.su.execute("INSERT INTO ingest_reject (tenant_id, gateway_id, device_code, point_key, reason, count, last_at) "
                            "VALUES (%s, %s, %s, %s, %s, 1, %s)", (self.tenant, gw, code, key, reason, NOW))

    def found(self, st):
        return {(i["kind"], i["target"]["code"]) for i in self.collect(st=st)["items"]}

    def test_bad_quality_rows_are_not_data(self):
        """断电、断线、地址配错：采集端照样每轮写空行（BAD_COMM）。"""
        st, _, d = self.mini(("unplugged", {"t": "active"}, {}), ("half", {"ok": "active", "wrong": "active"}, {}), ("stopped", {"t": "active"}, {}))
        for pid in (d["unplugged"][1]["t"], d["half"][1]["wrong"], d["stopped"][1]["t"]):
            self.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) SELECT g, %s, %s, NULL, 'BAD_COMM', 'SYNCED' "
                            "FROM generate_series(%s::timestamptz, %s::timestamptz, '1 minute') g", (self.tenant, pid, NOW - timedelta(hours=30), NOW))
        self.feed(d["half"][1]["ok"], NOW - timedelta(hours=1), NOW, lambda t: 1.0)
        self.feed(d["stopped"][1]["t"], NOW - timedelta(hours=40), NOW - timedelta(hours=39), lambda t: 1.0)
        self.refresh(NOW - timedelta(hours=42), NOW + timedelta(hours=1))
        by = {i["target"]["code"]: (i["kind"], i["reason"]) for i in self.collect(st=st)["items"]}
        self.assertEqual(by["unplugged"], ("silent", "配好以后一次有效数据都没有"))
        self.assertEqual(by["half"], ("points", "1 个从来没有过有效数据：wrong"))
        self.assertEqual(by["stopped"], ("silent", f"最后一次有效数据在 {(NOW - timedelta(hours=40)).astimezone(SH):%m-%d %H} 点多"))

    def test_data_between_3h_and_24h_counts(self):
        st, _, d = self.mini(("a", {"t": "active"}, {}))
        self.feed(d["a"][1]["t"], NOW - timedelta(hours=10), NOW - timedelta(hours=9), lambda t: 1.0)
        self.refresh(NOW - timedelta(hours=12), NOW + timedelta(hours=1))
        self.assertEqual(self.found(st), set())

    def test_not_collected_any_more(self):
        """换点表后的旧测点、停用的测点、站点 YAML 里去掉的设备：都不列；刚装回来的设备给一小时。"""
        mid, pid = self.model()
        st, gw, d = self.mini(("new-table", {"k1": "active", "k2": "active", "zz_old": "active"},
                               {"profile_id": pid, "overrides": json.dumps({"points": {"k2": {"disabled": True}}})}),
                              ("yaml-gone", {"t": "pending"}, {"managed_by": "yaml"}), ("back", {"t": "active"}, {}))
        self.addCleanup(self.su.execute, "UPDATE device SET profile_id = NULL WHERE id = %s", (d["new-table"][0],))
        self.feed(d["new-table"][1]["k1"], NOW - timedelta(hours=1), NOW, lambda t: 1.0)
        self.assertEqual(self.found(st), {("silent", "yaml-gone"), ("silent", "back")})   # 网关没有总线记录（不是 YAML 导入的）：照列
        self.su.execute("INSERT INTO gateway_bus (gateway_id, code, driver) VALUES (%s, 'b1', 'modbus_rtu')", (gw,))
        self.addCleanup(self.su.execute, "DELETE FROM gateway_bus WHERE gateway_id = %s", (gw,))
        self.assertEqual(self.found(st), {("silent", "back")})
        self.su.execute("ALTER TABLE device_asset_event DISABLE TRIGGER device_asset_event_guard")
        self.addCleanup(self.su.execute, "ALTER TABLE device_asset_event ENABLE TRIGGER device_asset_event_guard")
        aid = self.q("INSERT INTO device_asset (model_id, sn) VALUES (%s, %s) RETURNING id", mid, uuid.uuid4().hex)[0]
        self.addCleanup(self.su.execute, "DELETE FROM device_asset WHERE id = %s", (aid,))
        self.addCleanup(self.su.execute, "DELETE FROM device_asset_event WHERE asset_id = %s", (aid,))
        self.su.execute("INSERT INTO device_asset_event (asset_id, at, action, to_status, station_id, device_id) VALUES (%s, %s, 'install', 'installed', %s, %s)",
                        (aid, NOW - timedelta(minutes=30), st["id"], d["back"][0]))
        self.assertEqual(self.found(st), set())

    def test_rejects_already_fixed(self):
        mid, _ = self.model()
        st, gw, d = self.mini(("no-gw", {"t": "active"}, {"gateway_id": None}), ("reg", {"t": "active"}, {}), ("unreg", {"t": "active"}, {}))
        aid = self.q("INSERT INTO device_asset (model_id, sn) VALUES (%s, %s) RETURNING id", mid, uuid.uuid4().hex)[0]
        self.su.execute("UPDATE device SET asset_id = %s WHERE id = %s", (aid, d["reg"][0]))
        self.addCleanup(self.su.execute, "DELETE FROM device_asset WHERE id = %s", (aid,))
        self.addCleanup(self.su.execute, "UPDATE device SET asset_id = NULL WHERE id = %s", (d["reg"][0],))
        self.reject(gw, ("no-gw", "", "device_wrong_gateway"), ("reg", "", "device_unregistered"), ("unreg", "", "device_unregistered"))
        self.assertEqual({c for k, c in self.found(st) if k == "reject"}, {"no-gw", "unreg"})

    def test_only_old_table_points_is_not_pending(self):
        """唯一接过数据的是旧点表的测点：项目不是「还在接入」，条目照出。"""
        _, pid = self.model()
        st, gw, d = self.mini(("a", {"k1": "pending", "k2": "pending", "zz_old": "active"}, {"profile_id": pid}))
        self.addCleanup(self.su.execute, "UPDATE device SET profile_id = NULL WHERE id = %s", (d["a"][0],))
        self.reject(gw, ("ghost", "", "device_unknown"))
        self.assertIs(self.collect(st=st)["pending"], False)
        self.assertEqual(self.found(st), {("silent", "a"), ("reject", "ghost")})

    def test_only_yaml_removed_device_had_data(self):
        st, gw, _ = self.mini(("gone", {"t": "active"}, {"managed_by": "yaml"}), ("new", {"t": "pending"}, {}))
        self.su.execute("INSERT INTO gateway_bus (gateway_id, code, driver) VALUES (%s, 'b1', 'modbus_rtu')", (gw,))
        self.addCleanup(self.su.execute, "DELETE FROM gateway_bus WHERE gateway_id = %s", (gw,))
        self.assertIs(self.collect(st=st)["pending"], False)
        self.assertEqual(self.found(st), {("silent", "new")})

    def test_reject_count_is_real(self):
        st, gw, _ = self.mini(("a", {"t": "active"}, {}))
        self.su.execute("INSERT INTO ingest_reject (tenant_id, gateway_id, device_code, point_key, reason, count, last_at) "
                        "SELECT %s, %s, 'x' || lpad(g::text, 4, '0'), '', 'device_unknown', 1, %s FROM generate_series(1, 2500) g", (self.tenant, gw, NOW))
        # 同一站的第二台网关（编号排在后面）：一台设备 6000 个未知测点 + 一台没配的设备，都不能被挤掉
        g2 = "zzz-" + gw
        self.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name) VALUES (%s, %s, %s, '测试网关')", (g2, self.tenant, st["id"]))
        self.gws.append(g2)
        self.su.execute("INSERT INTO ingest_reject (tenant_id, gateway_id, device_code, point_key, reason, count, last_at) "
                        "SELECT %s, %s, 'many', 'k' || lpad(g::text, 4, '0'), 'point_unknown', 1, %s FROM generate_series(1, 6000) g", (self.tenant, g2, NOW))
        self.reject(g2, ("zz-ghost", "", "device_unknown"))
        rej = [i for i in self.collect(st=st)["items"] if i["kind"] == "reject"]
        mine = {g: [i for i in rej if i["target"]["gateway_id"] == g] for g in (gw, g2)}
        self.assertEqual((len(mine[gw]), mine[gw][-1]["reason"]), (21, "一共 2500 条，这里只列前 20 条"))
        self.assertEqual([i["target"]["code"] for i in mine[g2]], ["many", "zz-ghost"])
        self.assertTrue(mine[g2][0]["reason"].endswith("：k0001、k0002、k0003、k0004、k0005 等 6000 个"))

    def test_over_total_from_db(self):
        st, _, d = self.mini(("main", {E.E_KEY: "active"}, {}), ("s1", {E.E_KEY: "active"}, {}), ("s2", {E.E_KEY: "active"}, {}))
        for code, kw, cat in (("main", 100, None), ("s1", 60, "power"), ("s2", 43, "hvac")):
            did, pts = d[code]
            self.su.execute("INSERT INTO energy_meter (device_id, is_total, category_code) VALUES (%s, %s, %s)", (did, cat is None, cat))
            self.feed(pts[E.E_KEY], DAY - timedelta(hours=1), NOW, base.EnergyAnalysisDbTest.counter(kw))
        self.refresh(DAY - timedelta(hours=3), NOW + timedelta(hours=1))
        (it,) = self.collect(st=st)["items"]
        self.assertEqual((it["kind"], it["target"]["code"]), ("energy_over", "main"))
        self.assertIn("多出 72.0 kWh", it["reason"])   # (60 + 43 − 100) × 24

    def test_201_items_and_raw_reject_code_over_http(self):
        """接口用真实时间：设备 3 天前配好、从来没有数据。编号是网关随便报的，原样当文字返回。"""
        st, gw, _ = self.mini(*[(f"d{i:03}", {"t": "active"}, {}) for i in range(200)])
        url, code = f"/api/stations/{st['code']}/mismatches", "<img src=x onerror=1>'; --"
        self.su.execute("UPDATE ingest_batch SET ts_recv = now() WHERE gateway_id = %s", (gw,))
        d = self.get(url).json()
        self.assertEqual((len(d["items"]), d["total"], d["truncated"]), (200, 200, False))
        self.reject(gw, (code, "", "device_unknown"))
        self.su.execute("UPDATE ingest_reject SET last_at = now() WHERE gateway_id = %s", (gw,))
        self.fresh()
        d = self.get(url).json()
        self.assertEqual((len(d["items"]), d["total"], d["truncated"]), (200, 201, True))
        self.su.execute("UPDATE device SET status = 'retired' WHERE station_id = %s AND code <> 'd000'", (st["id"],))
        self.fresh()
        self.assertEqual([i["target"]["code"] for i in self.get(url).json()["items"]], ["d000", code])

    def test_api_switch_and_cache(self):
        url = f"/api/stations/{self.st['code']}/mismatches"
        r = self.get(url)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["station_id"], self.st["id"])
        self.assertEqual(self.get(url).json()["computed_at"], r.json()["computed_at"])
        on = self.get("/api/stations").json()
        self.assertIs(on.pop("mismatch"), True)
        with mock.patch.dict(os.environ, {"DATA_MISMATCH": "0"}):
            r = self.get(url)
            self.assertEqual((r.status_code, r.json()["code"]), (404, "feature_disabled"))
            off = self.get("/api/stations").json()
            self.assertEqual(off, on)   # 别的字段一个不差
            me = {"id": self.st["id"], "code": self.st["code"]}
            demo = self.q("SELECT id FROM station WHERE code = %s", api.STATION_CFG["default"])[0]
            self.assertEqual({k: v for k, v in off.items() if k not in ("tree", "stations")}, {**BASE_TOP, "default_station_id": demo})
            self.assertEqual([x for x in off["stations"] if x["id"] == me["id"]], [{**BASE_STATION, **me}])
            nodes = list(off["tree"])
            for n in nodes:
                nodes += n.get("children", [])
            self.assertEqual([n for n in nodes if n["type"] == "station" and n["id"] == me["id"]], [{**BASE_NODE, **me, "type": "station"}])


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class MismatchScopeTest(RulesApiBase):
    """6 个角色 + AI 只读账号：看得到的项目 200，别家的 403；没登录 401。"""
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict(os.environ, {"DATA_MISMATCH": "1"}))
        with AE._cache_lock:
            AE._cache.clear()

    def test_roles(self):
        def codes(sid):
            return {w: self.req(w, "GET", f"/api/stations/{sid}/mismatches").status_code for w in self.tok if w not in ("demo-admin", "ai-chat")}
        mine = {"platform": 200, "A": 200, "B": 403, "tenant": 200, "manager": 200, "operator": 200, "viewer": 200, "ai-agent": 200}
        self.assertEqual(codes(self.s1), mine)
        self.assertEqual(codes(self.s2), {w: 200 if w in ("platform", "B") else 403 for w in mine})
        self.assertEqual(self.req("ai-chat", "GET", f"/api/stations/{self.s1}/mismatches").status_code, 200)   # 全站只读
        from fastapi.testclient import TestClient
        self.assertEqual(TestClient(api.app).get(f"/api/stations/{self.s1}/mismatches").status_code, 401)


if __name__ == "__main__":
    unittest.main()
