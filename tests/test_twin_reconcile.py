"""组态孪生图 PR-2：逐项降级 twin.reconcile()（计划 §4.3）、无测点卡片状态、自动底图的采集设备绑点、现有站回归。纯函数，不连库。

库层（_twin_layout 的 TWIN_AUTO 开关、别站引用的隔离）见 tests/test_twin_layout_db.py。
"""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from newco import twin, twin_auto, twin_site

CONFIG = Path(__file__).resolve().parent.parent / "config" / "twin"
STATIONS = ("st-demo-01", "st-demo-02", "st-demo-03", "st-lab-01", "st-chiller-01")


def station_db(code: str):
    """按「文件里引用的设备 / 测点都在本站」造本站清单（线上 5 个站都是这样：否则早就在显示默认图了）。"""
    raw = json.loads((CONFIG / f"{code}.json").read_text(encoding="utf-8"))
    lay = twin_site.compile_site(raw) if twin_site.is_site_config(raw) else raw
    codes = sorted({d["device"] for d in lay["devices"] if d.get("device")})
    pts = {r: "active" for d in lay["devices"] for r in (d.get("points") or {}).values()}
    return [{"code": c, "name": c, "kind": "other", "model": None, "rated": {}, "measures": None, "retired": False} for c in codes], pts


def load_fixed(code, devs, pst):
    found = []

    def fix(doc):
        doc, iss = twin.reconcile(doc, devs, pst)
        found.extend(iss)
        return doc
    return twin.load_layout(code, "t-demo", fix=fix), found


V1 = {"version": 1, "station": "st-x", "devices": [
    {"id": "c1", "type": "compressor", "device": "c1", "points": {"p_kw": "m1:p_total"}},
    {"id": "c2", "type": "compressor", "device": "c2", "name": "2# 机", "points": {"p_kw": "m2:p_total"}},
    {"id": "v1", "type": "tank", "points": {"p": "ai:p_tank"}},
    {"id": "ws", "type": "workshop"}],
    "links": [["c1", "v1"], ["c2", "v1"], ["v1", "ws"], ["gone", "ws"]]}
V2 = {"schema": twin_site.SCHEMA_V2, "station": "st-x", "assets": [
    {"id": "c1", "template": "compressor.screw", "device": "c1", "name": "1# 机"},
    {"id": "c2", "template": "compressor.screw", "device": "c2", "name": "2# 机"},
    {"id": "v1", "template": "tank.vertical", "name": "罐", "ports": ["in1", "in2", "out"]},
    {"id": "ws", "template": "zone.workshop", "name": "车间"}],
    "bindings": {"c1": {"p_kw": "m1:p_total"}, "c2": {"p_kw": "m2:p_total", "energy": {"point": "m2:energy_imp_kwh"}},
                 "v1": {"p": "ai:p_tank"}},
    "topology": {"pipes": [{"from": "c1:out", "to": "v1:in1"}, {"from": "c2:out", "to": "v1:in2"},
                           {"from": "gone:out", "to": "v1:out"}, {"from": "v1:out", "to": "ws:a"}]},
    "views": {"2d": {"nodes": {"c1": [100, 100]}, "pipes": {"p4": [[0, 0], [10, 0]]}}}}
OWN = [{"code": c, "name": c, "kind": "compressor", "model": None, "rated": {}, "measures": None} for c in ("c1", "c2")]
PST = {"m1:p_total": "active", "m2:p_total": "active", "m2:energy_imp_kwh": "active", "ai:p_tank": "active"}


class ReconcileTest(unittest.TestCase):
    def codes(self, issues):
        return sorted((i["code"], i["ref"]) for i in issues)

    def test_clean_doc_unchanged(self):
        for raw in (V1, V2):
            raw = copy.deepcopy(raw)
            if "links" in raw:
                raw["links"] = raw["links"][:3]
            else:
                del raw["topology"]["pipes"][2]
            doc, issues = twin.reconcile(raw, OWN, PST)
            self.assertEqual((doc, issues), (raw, []))

    def test_does_not_mutate_input(self):
        for raw in (V1, V2):
            before = copy.deepcopy(raw)
            twin.reconcile(raw, OWN[:1], {})
            self.assertEqual(raw, before)

    def test_v1_device_gone_keeps_node(self):
        doc, issues = twin.reconcile(V1, OWN[:1], PST)            # c2 不在本站
        c2 = next(d for d in doc["devices"] if d["id"] == "c2")
        self.assertEqual((c2.get("device"), c2["points"], c2["name"], c2["type"]), (None, {}, "2# 机", "compressor"))
        self.assertIn(("device_gone", "c2"), self.codes(issues))
        lay = twin.resolve_layout(doc, OWN[:1], PST)              # 其余节点正常、能出图
        self.assertEqual([d["id"] for d in lay["devices"]], ["c1", "c2", "v1", "ws"])
        self.assertEqual(lay["devices"][0]["points"]["p_kw"]["status"], "active")

    def test_v1_point_gone_and_link_dropped(self):
        pst = {k: v for k, v in PST.items() if k != "ai:p_tank"}
        doc, issues = twin.reconcile(V1, OWN, pst)
        self.assertEqual(next(d for d in doc["devices"] if d["id"] == "v1")["points"], {})
        self.assertEqual(doc["links"], [["c1", "v1"], ["c2", "v1"], ["v1", "ws"]])   # 只少一端没了的那根
        self.assertEqual(self.codes(issues), [("pipe_dropped", "gone>ws"), ("point_gone", "v1")])
        twin.resolve_layout(doc, OWN, pst)                       # 以前 resolve_layout 抛 ValueError

    def test_v2_device_point_pipe(self):
        pst = {k: v for k, v in PST.items() if k != "ai:p_tank"}
        doc, issues = twin.reconcile(V2, OWN[:1], pst)
        self.assertEqual(self.codes(issues), [("device_gone", "c2"), ("pipe_dropped", "p3"), ("point_gone", "v1")])
        a = {x["id"]: x for x in doc["assets"]}
        self.assertNotIn("device", a["c2"])
        self.assertNotIn("c2", doc["bindings"])
        self.assertEqual(doc["bindings"]["v1"], {})
        out = twin_site.compile_site(doc)
        self.assertEqual([i for i in out["issues"] if i["level"] == "error"], [])
        # 后面的管道保留原编号（views.2d.pipes 按 id 对应，不因删了前面一根而错位）
        self.assertEqual([p["id"] for p in out["topology"]["pipes"]], ["p1", "p2", "p4"])
        self.assertEqual(out["links"], [["c1", "v1"], ["c2", "v1"], ["v1", "ws"]])

    def test_structure_errors_left_to_compile(self):
        # 文档结构坏 / 模板没了：reconcile 不修，compile_site 报 error，api 仍退回自动图
        bad = copy.deepcopy(V2)
        bad["assets"][0]["template"] = "no.such"
        doc, _ = twin.reconcile(bad, OWN, PST)
        self.assertTrue(any(i["code"] == "unknown_template" for i in twin_site.compile_site(doc)["issues"]))
        for junk in ({"schema": twin_site.SCHEMA_V2, "assets": "x"}, {"version": 1, "devices": None}):
            self.assertEqual(twin.reconcile(junk, OWN, PST), (junk, []))

    def test_ownership_list_feeds_reconcile(self):
        # check_ownership 留着：两种格式都给出不属于本站的清单（reconcile 按它摘）
        self.assertEqual(sorted(twin.check_ownership(V2, OWN[:1], {})),
                         ["device c2", "point ai:p_tank", "point m1:p_total", "point m2:energy_imp_kwh", "point m2:p_total"])
        self.assertEqual(twin.check_ownership(V1, OWN, PST), [])

    def test_other_station_refs_never_resolved(self):
        """隔离：布局引用别站的设备 / 测点 → 摘掉后 resolve 只用本站清单，结果里没有别站的名称、型号。"""
        other = {"code": "c2", "name": "别站·2# 机", "model": "OTHER-M", "kind": "compressor", "rated": {"rated_kw": 99}}
        doc, _ = twin.reconcile(V1, OWN[:1], {k: v for k, v in PST.items() if not k.startswith("m2")})
        lay = twin.resolve_layout(doc, OWN[:1], PST)
        dump = json.dumps(lay, ensure_ascii=False)
        self.assertNotIn(other["name"], dump)
        self.assertNotIn(other["model"], dump)
        self.assertNotIn("m2:p_total", dump)


class ExistingStationsTest(unittest.TestCase):
    def test_five_stations_unchanged(self):
        """5 个现有站：引用都在本站时，加了 reconcile 的结果和以前（不核对）逐字段相同，没有问题项。"""
        for code in STATIONS:
            devs, pst = station_db(code)
            raw, found = load_fixed(code, devs, pst)
            self.assertEqual(found, [], code)
            self.assertEqual(raw, twin.load_layout(code, "t-demo"), code)
            self.assertEqual(twin.check_ownership(raw, devs, pst), [], code)

    def test_lab_device_removed_keeps_rest(self):
        devs, pst = station_db("st-lab-01")
        gone = devs[0]["code"]
        raw, found = load_fixed("st-lab-01", devs[1:], {k: v for k, v in pst.items() if not k.startswith(gone + ":")})
        self.assertIn("device_gone", {i["code"] for i in found})
        self.assertEqual(len(raw["devices"]), 32)                 # 一个节点都没少
        self.assertEqual([i for i in raw["issues"] if i["level"] == "error"], [])

    def test_bind_hints_do_not_change_compile(self):
        """templates.yaml 的 bind 提示只给自动底图用：去掉后编译 st-lab-01 / st-chiller-01 结果相同。"""
        T = twin_site.load_templates()
        bare = copy.deepcopy(T)
        for t in bare.values():
            for spec in ((t or {}).get("points") or {}).values():
                if isinstance(spec, dict):
                    spec.pop("bind", None)
        self.assertNotEqual(bare, T)
        for code in ("st-lab-01", "st-chiller-01"):
            raw = json.loads((CONFIG / f"{code}.json").read_text(encoding="utf-8"))
            self.assertEqual(twin_site.compile_site(raw, bare), twin_site.compile_site(raw, T), code)


class NoPointCardTest(unittest.TestCase):
    def live(self, devices):
        return twin.build_live({"devices": devices}, {}, gateway_online=True, gateway_age_s=0.5, diag_1h=None, alarms=[])["devices"]

    def test_generic_card_without_points_is_no_point(self):
        doc = twin_auto.generate("st-x", [{"code": "x1", "name": "未知设备", "kind": "other", "device_type": "boiler"}], [])
        lay = twin.resolve_layout(twin_site.compile_site(doc), [], {})
        d = self.live(lay["devices"])["x1"]
        self.assertEqual((d["state"], d["label"]), ("NO_POINT", "无测点"))

    def test_same_types_without_points(self):
        devs = [{"id": t, "type": t, "points": {}} for t in ("sensor", "panel", "module")]
        self.assertEqual({k: v["state"] for k, v in self.live(devs).items()}, dict.fromkeys(("sensor", "panel", "module"), "NO_POINT"))

    def test_card_with_points_still_offline(self):
        dev = {"id": "s1", "type": "sensor", "points": {"temp_c": "s1:temp_c"}, "values_meta": {"temp_c": {"label": "温度"}}}
        lay = twin.resolve_layout({"devices": [dev], "links": []}, [], {"s1:temp_c": "active"})
        self.assertEqual(self.live(lay["devices"])["s1"]["state"], "OFFLINE")   # 有测点、没数据：仍是离线


class AcqMeasuresTest(unittest.TestCase):
    @staticmethod
    def dev(code, device_type, **kw):
        return {"code": code, "name": code, "kind": "other", "device_type": device_type, **kw}

    def test_vfd_points_bound_to_measured_pump(self):
        devs = [self.dev("p1", "pump"), self.dev("vf1", "vfd", measures="p1")]
        doc = twin_auto.generate("st-x", devs, ["vf1:run", "vf1:fault", "vf1:freq_hz", "vf1:p_total"])
        self.assertEqual([a["id"] for a in doc["assets"]], ["p1"])           # 变频器不单独出节点
        self.assertEqual(doc["bindings"]["p1"], {"run": "vf1:run", "fault": "vf1:fault", "freq_hz": "vf1:freq_hz",
                                                 "p_kw": "vf1:p_total"})
        self.assertEqual([i for i in twin_site.compile_site(doc)["issues"] if i["level"] == "error"], [])

    def test_self_point_wins_over_measuring_device(self):
        devs = [self.dev("p1", "pump"), self.dev("vf1", "vfd", measures="p1")]
        doc = twin_auto.generate("st-x", devs, ["p1:run", "vf1:run", "vf1:freq_hz"])
        self.assertEqual(doc["bindings"]["p1"], {"run": "p1:run", "freq_hz": "vf1:freq_hz"})

    def test_generic_card_lists_measuring_device_points(self):
        devs = [self.dev("x1", "boiler"), self.dev("th1", "th_sensor", measures="x1")]
        doc = twin_auto.generate("st-x", devs, ["th1:temp_c"])
        self.assertEqual(doc["bindings"]["x1"]["temp_c"]["point"], "th1:temp_c")


class _Conn:
    """api._twin_layout 用到的三句 SQL 的假连接（不连库也能把接口层的分支跑一遍；真库版本见 test_twin_layout_db）。"""
    def __init__(self, devices, points, station_type=None):
        self.rows = {"device": devices, "point": points, "station": [(station_type,)]}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        key = "point" if "FROM point" in sql else "device" if "FROM device" in sql else "station"
        return mock.Mock(fetchall=lambda: self.rows[key], fetchone=lambda: self.rows[key][0])


class ApiLayoutTest(unittest.TestCase):
    """接口层 _twin_layout：TWIN_AUTO 开关、逐项降级的提示、结构坏仍退回。"""
    ST = {"id": 1, "code": "tst-p2", "name": "测试站", "tenant_id": "t-x"}
    DEVS = [("c1", "1# 机", "compressor", "M", {"rated_kw": 11}, None, False, "compressor", None, "asset"),
            ("m1", "电表", "meter", None, {}, "c1", False, "power_meter", None, "acq"),
            ("x1", "锅炉", "other", None, {}, None, False, "boiler", None, None)]
    PTS = [("m1", "p_total", "active", False)]

    def setUp(self):
        from newco import api
        self.api = api

    def layout(self, auto=None, file=None, repo=False):
        """file：手写布局；默认放进 config-local（走真实的 load_layout），repo=True 当作仓库文件（不做主机文件的预校验）。"""
        from newco import cfglocal
        env = {k: v for k, v in os.environ.items() if k != "TWIN_AUTO"} | ({"TWIN_AUTO": auto} if auto is not None else {})
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(self.api, "pool", mock.Mock(connection=lambda: _Conn(self.DEVS, self.PTS))), \
                mock.patch.object(self.api, "station_simulated", return_value=False):
            f = None
            if file is not None:
                f = Path(d) / "f.json"
                f.write_text(json.dumps(file, ensure_ascii=False), encoding="utf-8")
            if repo:
                fake = (lambda *a, fix=None, **k: twin_site.compile_site(fix(copy.deepcopy(file))) if twin_site.is_site_config(file)
                        else fix(copy.deepcopy(file)))
                with mock.patch.object(twin, "load_layout", side_effect=fake):
                    return self.api._twin_layout(self.ST)
            with mock.patch.object(cfglocal, "twin_file", return_value=f):
                return self.api._twin_layout(self.ST)

    def test_auto_off_same_as_default_layout(self):
        devs = [{"code": r[0], "name": r[1], "kind": r[2], "model": r[3], "rated": r[4], "measures": r[5]} for r in self.DEVS]
        want = twin.resolve_layout(twin.default_layout("tst-p2", devs), devs, {"m1:p_total": "active"})
        for auto in (None, "", "0", "off"):
            lay = self.layout(auto)
            self.assertEqual({k: lay[k] for k in want}, want)
            self.assertIsNone(lay["layout_warning"])

    def test_auto_on(self):
        for auto in ("1", "true", " ON "):
            lay = self.layout(auto)
            self.assertEqual(lay["schema"], twin_site.SCHEMA_V2)
            dv = {d["id"]: d for d in lay["devices"]}
            self.assertEqual(set(dv), {"c1", "x1", "v1", "hdr", "ws"})
            self.assertEqual(dv["x1"]["template"], "generic.card")
            self.assertEqual(dv["c1"]["points"]["p_kw"], {"point": "m1:p_total", "status": "active"})

    def test_foreign_refs_item_by_item(self):
        raw = {"version": 1, "devices": [{"id": "a", "type": "compressor", "device": "c1", "points": {"p_kw": "m1:p_total"}},
                                         {"id": "b", "type": "compressor", "device": "other-c9", "points": {"p_kw": "other-m9:p_total"}},
                                         {"id": "v1", "type": "tank", "points": {"p": "other-ai:p_tank"}}],
               "links": [["a", "v1"], ["b", "v1"]]}
        lay = self.layout("1", raw)
        self.assertNotIn("generated", lay)
        self.assertEqual(lay["layout_warning"], "手写布局有 2 项与本站对不上（设备 / 测点不在本站或管道缺一端），已逐项摘除，其余照常显示")
        self.assertEqual([(d["id"], d.get("device"), list(d["points"])) for d in lay["devices"]],
                         [("a", "c1", ["p_kw"]), ("b", None, []), ("v1", None, [])])
        self.assertNotIn("other-", json.dumps(lay))

    def test_malformed_values_never_500(self):
        """设备 / 测点 / id 是 null、数字、数组这类坏值：逐项摘掉或退回自动图，接口不抛异常（以前这类值让整份作废）。"""
        v1 = lambda **kw: {"version": 1, "devices": [{"id": "a", "type": "compressor", "device": "c1", "points": {"p_kw": "m1:p_total"}, **kw}],   # noqa: E731
                           "links": []}
        lay = self.layout(None, v1(points={"p_kw": None}))
        self.assertEqual((lay["devices"][0]["points"], lay["layout_warning"][:9]), ({}, "手写布局有 1 项"))
        lay = self.layout(None, v1(device=7))
        self.assertEqual((lay["devices"][0].get("device"), lay["devices"][0]["points"]), (None, {}))
        for bad in (v1(type="spaceship"), {"version": 1, "devices": [{"id": ["x"], "type": "tank"}], "links": []}):
            lay = self.layout(None, bad, repo=True)                # 仓库文件：以前 resolve_layout 抛异常 → 500
            self.assertEqual((lay["generated"], lay["layout_warning"]), (True, "手写布局结构有误，已改用自动布局"))
            self.assertNotIn("layout_warning", {k: v for k, v in self.layout(None, bad).items() if v})   # 主机文件：照旧整份忽略
        v2 = {"schema": twin_site.SCHEMA_V2, "assets": [{"id": ["x"], "template": "tank.vertical"}]}
        self.assertTrue(self.layout(None, v2)["generated"])
        v2 = {"schema": twin_site.SCHEMA_V2, "assets": [{"id": "a", "template": "tank.vertical"}], "bindings": {"a": {"p": {"point": ["x"]}}}}
        lay = self.layout(None, v2)
        self.assertEqual((lay["devices"][0]["id"], lay["devices"][0]["points"]), ("a", {}))

    def test_local_file_dangling_link_only_drops_link(self):
        raw = {"version": 1, "devices": [{"id": "a", "type": "compressor", "device": "c1"}], "links": [["a", "gone"]]}
        lay = self.layout(None, raw)                               # config-local 文件：以前整份被忽略，现在只删这根
        self.assertNotIn("generated", lay)
        self.assertEqual(lay["links"], [])

    def test_structure_error_falls_back(self):
        raw = {"schema": twin_site.SCHEMA_V2, "assets": [{"id": "a", "template": "no.such"}]}
        lay = self.layout(None, raw)
        self.assertEqual((lay["version"], lay["generated"]), (1, True))
        self.assertIn("已改用自动布局", lay["layout_warning"])
        self.assertEqual(self.layout("1", raw)["schema"], twin_site.SCHEMA_V2)   # 开关开：退回的是通用自动底图


if __name__ == "__main__":
    unittest.main()
