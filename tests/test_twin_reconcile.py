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
FIX = Path(__file__).resolve().parent / "fixtures"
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


# 拷错文件时节点本身就带着别站的编码 / 名称 / 型号：这些标记任何地方（布局、live、问题项、日志）都不能出现
FOREIGN = ("other-c9", "别站设备", "秘密型号", "other-m9:p_total", "OT-9")


class ReconcileTest(unittest.TestCase):
    def codes(self, issues):
        return sorted((i["code"], i["path"]) for i in issues)

    def test_clean_doc_unchanged(self):
        for raw in (V1, V2):
            raw = copy.deepcopy(raw)
            if "links" in raw:
                raw["links"] = raw["links"][:3]
            else:   # 删了第 3 根，原来的 p4 成了 p3（走线跟着改，不然是悬空引用）
                del raw["topology"]["pipes"][2]
                raw["views"]["2d"]["pipes"] = {"p3": raw["views"]["2d"]["pipes"]["p4"]}
            doc, issues = twin.reconcile(raw, OWN, PST)
            self.assertEqual((doc, issues), (raw, []))

    def test_does_not_mutate_input(self):
        for raw in (V1, V2):
            before = copy.deepcopy(raw)
            twin.reconcile(raw, OWN[:1], {})
            self.assertEqual(raw, before)

    def test_v1_device_gone_removes_node_and_links(self):
        doc, issues = twin.reconcile(V1, OWN[:1], PST)            # c2 不在本站：整个节点连同它的连线摘掉
        self.assertEqual([d["id"] for d in doc["devices"]], ["c1", "v1", "ws"])
        self.assertEqual(doc["links"], [["c1", "v1"], ["v1", "ws"]])
        self.assertEqual(self.codes(issues), [("device_gone", "devices[1]"), ("pipe_dropped", "links[1]"), ("pipe_dropped", "links[3]")])
        lay = twin.resolve_layout(doc, OWN[:1], PST)              # 其余节点正常、能出图
        self.assertEqual(lay["devices"][0]["points"]["p_kw"]["status"], "active")

    def test_v1_point_gone_and_link_dropped(self):
        pst = {k: v for k, v in PST.items() if k != "ai:p_tank"}
        doc, issues = twin.reconcile(V1, OWN, pst)
        self.assertEqual(next(d for d in doc["devices"] if d["id"] == "v1")["points"], {})
        self.assertEqual(doc["links"], [["c1", "v1"], ["c2", "v1"], ["v1", "ws"]])   # 只少一端没了的那根
        self.assertEqual(self.codes(issues), [("pipe_dropped", "links[3]"), ("point_gone", "devices[2]")])
        twin.resolve_layout(doc, OWN, pst)                       # 以前 resolve_layout 抛 ValueError

    def test_v2_device_point_pipe(self):
        pst = {k: v for k, v in PST.items() if k != "ai:p_tank"}
        doc, issues = twin.reconcile(V2, OWN[:1], pst)
        self.assertEqual(self.codes(issues), [("device_gone", "assets[1]"), ("pipe_dropped", "topology.pipes[1]"),
                                              ("pipe_dropped", "topology.pipes[2]"), ("point_gone", "assets[2]")])
        self.assertEqual([x["id"] for x in doc["assets"]], ["c1", "v1", "ws"])
        self.assertNotIn("c2", doc["bindings"])
        self.assertEqual(doc["bindings"]["v1"], {})
        out = twin_site.compile_site(doc)
        self.assertEqual([i for i in out["issues"] if i["level"] == "error"], [])
        # 后面的管道保留原编号（views.2d.pipes 按 id 对应，不因删了前面一根而错位）
        self.assertEqual([p["id"] for p in out["topology"]["pipes"]], ["p1", "p4"])
        self.assertEqual(out["links"], [["c1", "v1"], ["v1", "ws"]])

    def test_v2_gone_node_scrubbed_everywhere(self):
        """被摘的节点在 schema 2 里所有引用它的地方都清掉：编译出的 issues（随布局下发）里也不出现它的 id。"""
        raw = copy.deepcopy(V2)
        raw["assets"][1].update(id="other-c9", device="other-c9", name="别站设备", model="秘密型号", tag="OT-9")
        raw["bindings"]["other-c9"] = raw["bindings"].pop("c2")
        raw["topology"]["pipes"][1] = {"id": "zz-pipe9", "from": "other-c9:out", "to": "v1:in2"}
        raw["topology"]["power"] = [{"from": "other-c9", "to": "c1"}, {"from": "c1", "to": "v1"}]
        raw["topology"]["comm"] = [{"id": "b1", "master": "c1", "members": ["other-c9", "v1"]}, {"id": "b2", "master": "other-c9", "members": []}]
        raw["assets"][2]["part_of"] = "other-c9"
        raw["views"] = {"2d": {"nodes": {"other-c9": [1, 1], "c1": [2, 2]}, "labels": {"other-c9": {"at": [1, 1]}}, "pipes": {"zz-pipe9": [[0, 0], [1, 1]]}},
                        "3d": {"place": {"other-c9": {"pos": [0, 0]}, "ws": {"on": "other-c9", "slot": "level1"}}, "pipes": {"zz-pipe9": {}},
                               "cables": [{"id": "k", "from": "other-c9", "to": "c1"}], "shots": [{"id": "s", "targets": ["other-c9", "c1"]}]}}
        doc, issues = twin.reconcile(raw, OWN[:1], {**PST, "m2:p_total": "x"})
        out = twin_site.compile_site(doc)
        self.assertEqual([i for i in out["issues"] if i["level"] == "error"], [])
        for blob in (json.dumps(out, ensure_ascii=False), json.dumps(issues, ensure_ascii=False)):
            for mark in FOREIGN + ("zz-pipe9",):
                self.assertNotIn(mark, blob)
        self.assertEqual(out["topology"]["power"], [{"from": "c1", "to": "v1", "kind": "ac"}])
        self.assertEqual([b["id"] for b in out["topology"]["comm"]], ["b1"])

    def test_v2_coords_only_for_gone_node(self):
        # 2D 坐标只给了被摘的节点：去掉空的 nodes，前端回到自动排布，不画成一张空的坐标图
        raw = copy.deepcopy(V2)
        raw["views"]["2d"]["nodes"] = {"c2": [100, 100]}
        doc, _ = twin.reconcile(raw, OWN[:1], PST)
        self.assertNotIn("nodes", doc["views"]["2d"])
        self.assertNotIn("nodes", twin_site.compile_site(doc).get("view2d") or {})

    def test_foreign_node_fields_never_reach_layout(self):
        """Codex 第 1 轮必须修 1：节点的 id / 名称 / 型号 / 位号本身就是别站的，摘掉后布局和问题项里都没有。"""
        v1 = {"version": 1, "devices": [
            {"id": "a", "type": "compressor", "device": "c1", "points": {"p_kw": "m1:p_total"}},
            {"id": "other-c9", "type": "compressor", "device": "other-c9", "name": "别站设备", "model": "秘密型号", "tag": "OT-9",
             "points": {"p_kw": "other-m9:p_total"}},
            {"id": "v1", "type": "tank", "points": {"p": "other-m9:p_total"}}], "links": [["a", "v1"], ["other-c9", "v1"]],
            "signals": [["other-c9", "a"]]}
        doc, issues = twin.reconcile(v1, OWN, PST)
        lay = twin.resolve_layout(doc, OWN, PST)
        for blob in (json.dumps(lay, ensure_ascii=False), json.dumps(issues, ensure_ascii=False)):
            for mark in FOREIGN:
                self.assertNotIn(mark, blob)
        self.assertEqual([d["id"] for d in lay["devices"]], ["a", "v1"])
        self.assertEqual(lay["devices"][0]["points"]["p_kw"]["status"], "active")

    def test_issue_messages_have_positions_only(self):
        """问题项会进日志：只写文件里的位置和条数，不写节点 id、名称、设备编码、测点引用、管道 id。"""
        for raw in (V1, V2):
            doc, issues = twin.reconcile(raw, OWN[:1], {})
            self.assertTrue({"device_gone", "point_gone", "pipe_dropped"} <= {i["code"] for i in issues})
            words = {n.get(k) for n in raw.get("assets") or raw["devices"] for k in ("id", "name", "device")} | set(PST) | {"gone", "p3"}
            for i in issues:
                self.assertEqual(set(i), {"level", "code", "path", "msg"})
                self.assertTrue(i["msg"].startswith(i["path"] + "："))
                rest = i["msg"][len(i["path"]):]
                for w in filter(None, words):
                    self.assertNotIn(w, rest, i)

    def test_dangling_refs_removed_item_by_item(self):
        """PR-9a（#132 Opus 老问题 1）：文件本身指向图上没有的 id（不是别站设备，摘别站节点管不到）——part_of / select / status_of、
        2D 坐标 / 标签 / 母管 / 走线、3D 走线 / 线缆 / 分镜——逐项去掉，记 ref_dangling（只写位置和条数）；编译不再有 unknown_ref。"""
        raw = copy.deepcopy(V2)
        raw["assets"][2].update(part_of="zz-foreign-b9", select="zz-foreign-b8")
        raw["assets"][3]["status_of"] = "zz-foreign-b6"
        raw["views"] = {"2d": {"nodes": {"c1": [1, 1], "zz-foreign-b7": [2, 2]}, "labels": {"zz-foreign-b5": {}}, "bars": {"zz-foreign-b4": {}},
                               "pipes": {"p1": [[0, 0], [1, 1]], "zz-pipe-b3": [[0, 0], [1, 1]]}},
                        "3d": {"pipes": {"zz-pipe-b2": {}}, "cables": [{"id": "k1", "from": "c1", "to": "zz-foreign-b1"}, {"id": "k2", "from": "c1", "to": "v1"}],
                               "shots": [{"id": "s", "targets": ["c1", "zz-foreign-b0"], "show": ["zz-foreign-b0"]}]}}
        doc, issues = twin.reconcile(raw, OWN, PST)
        out = twin_site.compile_site(doc)
        self.assertEqual([i for i in out["issues"] if i["code"] == "unknown_ref"], [])
        for blob in (json.dumps(out, ensure_ascii=False), json.dumps(issues, ensure_ascii=False)):
            self.assertNotIn("zz-foreign", blob)
            self.assertNotIn("zz-pipe", blob)
        self.assertEqual(self.codes(i for i in issues if i["code"] == "ref_dangling"), sorted(("ref_dangling", p) for p in (
            "assets[2].part_of", "assets[2].select", "assets[3].status_of", "views.2d.nodes", "views.2d.labels", "views.2d.bars",
            "views.2d.pipes", "views.3d.pipes", "views.3d.cables[0]", "views.3d.shots[0].targets", "views.3d.shots[0].show")))
        self.assertEqual(out["view2d"]["nodes"], {"c1": [1, 1]})
        self.assertEqual([c["id"] for c in out["scene"]["cables"]], ["k2"])
        self.assertEqual(out["scene"]["shots"][0]["targets"], ["c1"])
        for i in issues:   # 位置里不带 id（字典的键就是 id，只写到容器为止）
            self.assertTrue(i["msg"].startswith(i["path"] + "："))
        # 2D 坐标全是悬空的：去掉空的 nodes，回到自动排布（同摘别站节点）
        raw["views"]["2d"]["nodes"] = {"zz-foreign-b7": [2, 2]}
        self.assertNotIn("nodes", twin.reconcile(raw, OWN, PST)[0]["views"]["2d"])

    def test_dangling_positions_are_file_positions(self):
        """自审建议 1：前面有节点被摘（device_gone）时，悬空引用的位置仍是文件里的下标（不是摘完后的）。"""
        raw = copy.deepcopy(V2)
        raw["assets"][3]["select"] = "zz-nope"                 # 文件里第 4 个；前面的 c2 会被摘
        doc, issues = twin.reconcile(raw, OWN[:1], PST)
        self.assertIn(("device_gone", "assets[1]"), self.codes(issues))
        self.assertIn(("ref_dangling", "assets[3].select"), self.codes(issues))
        v1 = copy.deepcopy(V1)
        v1["links"] = v1["links"][:3]
        v1["signals"] = [["c1", "c2"], ["c1", "v1"], ["c1", "zz-q"], ["c1", "v1"], ["zz-q", "v1"]]
        doc, issues = twin.reconcile(v1, OWN[:1], PST)            # c2 被摘：第 0 条静默删（device_gone 已记）
        self.assertEqual([p for c, p in self.codes(issues) if c == "ref_dangling"], ["signals[2]", "signals[4]"])
        self.assertEqual(doc["signals"], [["c1", "v1"], ["c1", "v1"]])

    def test_dangling_cable_position_is_file_position(self):
        """#140 Opus 第 1 轮细节 1：第 0 根线缆连着被摘节点（静默删，device_gone 已记）、第 1 根悬空 → 记 cables[1]，不是删后的 [0]。"""
        raw = copy.deepcopy(V2)
        raw["views"] = {"3d": {"cables": [{"id": "k0", "from": "c2", "to": "c1"}, {"id": "k1", "from": "c1", "to": "zz-nope"},
                                          {"id": "k2", "from": "c1", "to": "v1"}]}}
        doc, issues = twin.reconcile(raw, OWN[:1], PST)
        self.assertEqual([p for c, p in self.codes(issues) if c == "ref_dangling"], ["views.3d.cables[1]"])
        self.assertEqual([c["id"] for c in doc["views"]["3d"]["cables"]], ["k2"])

    def test_v1_dangling_signals_removed(self):
        raw = copy.deepcopy(V1)
        raw["links"] = raw["links"][:3]
        raw["signals"] = [["c1", "v1"], ["zz-foreign-b9", "c1"]]
        doc, issues = twin.reconcile(raw, OWN, PST)
        self.assertEqual(doc["signals"], [["c1", "v1"]])
        self.assertEqual(self.codes(issues), [("ref_dangling", "signals[1]")])
        self.assertNotIn("zz-foreign", json.dumps(twin.resolve_layout(doc, OWN, PST)))

    def test_structure_errors_left_to_compile(self):
        # 文档结构坏 / 模板没了 / 一端没写接口的悬空管道：reconcile 不修，compile_site 报 error，api 仍退回自动图
        bad = copy.deepcopy(V2)
        bad["assets"][0]["template"] = "no.such"
        bad["topology"]["pipes"].append({"from": "c1:out"})
        doc, _ = twin.reconcile(bad, OWN, PST)
        codes = {i["code"] for i in twin_site.compile_site(doc)["issues"]}
        self.assertTrue({"unknown_template", "dangling_pipe"} <= codes)
        for junk in ({"schema": twin_site.SCHEMA_V2, "assets": "x"}, {"version": 1, "devices": None}):
            self.assertEqual(twin.reconcile(junk, OWN, PST), (junk, []))

    def test_ownership_list_feeds_reconcile(self):
        # check_ownership 留着：两种格式都给出不属于本站的清单（reconcile 按同一份清单摘）
        self.assertEqual(sorted(twin.check_ownership(V2, OWN[:1], {})),
                         ["device c2", "point ai:p_tank", "point m1:p_total", "point m2:energy_imp_kwh", "point m2:p_total"])
        self.assertEqual(twin.check_ownership(V1, OWN, PST), [])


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
        self.assertEqual([i["code"] for i in found].count("device_gone"), 1)
        self.assertEqual(len(raw["devices"]), 31)                 # 只少那一个节点，其余照常、编译无 error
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

    def test_same_types_without_points_unchanged(self):
        # 只限自动底图的 generic.card：手写布局里无绑定的 sensor / panel / module / lora_gw 保持合并前的显示
        devs = [{"id": t, "type": t, "points": {}} for t in ("sensor", "panel", "module", "lora_gw")]
        self.assertEqual({k: (v["state"], v["label"]) for k, v in self.live(devs).items()},
                         {"sensor": ("OFFLINE", "离线"), "panel": ("OFFLINE", "离线"), "module": ("OFFLINE", "离线"),
                          "lora_gw": ("OFFLINE", "0/0 节点在线")})

    def test_switch_off_baseline_frozen_on_96cf2e0(self):
        """Codex 第 1 轮必须修 2：开关关，手写旧格式布局（演示工厂 B + 无绑定的 sensor / panel / module / lora_gw + 引用已移出
        设备的节点）走 _twin_layout + build_live 的完整输出，和合并前 96cf2e0 上算出的基线逐字段相同（生成方法见生成脚本）。"""
        import importlib.util
        spec = importlib.util.spec_from_file_location("twin_off_baseline_gen", FIX / "twin_off_baseline_gen.py")
        gen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gen)
        want = json.loads((FIX / "twin_off_baseline.json").read_text(encoding="utf-8"))
        want.pop("_note")
        self.assertEqual(gen.compute(), want)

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
        """引用别站设备的节点整个摘掉（节点的 id / 名称 / 型号 / 位号就是别站的）；布局、live、日志里都没有这些标记。"""
        raw = {"version": 1, "devices": [
            {"id": "a", "type": "compressor", "device": "c1", "points": {"p_kw": "m1:p_total"}},
            {"id": "other-c9", "type": "compressor", "device": "other-c9", "name": "别站设备", "model": "秘密型号", "tag": "OT-9",
             "points": {"p_kw": "other-m9:p_total"}},
            {"id": "v1", "type": "tank", "points": {"p": "other-m9:p_total"}}], "links": [["a", "v1"], ["other-c9", "v1"]]}
        with self.assertLogs("twin", "WARNING") as logs:
            lay = self.layout("1", raw)
        self.assertNotIn("generated", lay)
        self.assertEqual(lay["layout_warning"], "手写布局有 3 项与本站对不上（设备 / 测点不在本站、管道缺一端或引用了图上没有的设备），已逐项摘除，其余照常显示")
        self.assertEqual([(d["id"], d.get("device"), list(d["points"])) for d in lay["devices"]], [("a", "c1", ["p_kw"]), ("v1", None, [])])
        live = twin.build_live(lay, {"m1:p_total": (5.0, "GOOD", 1.0, "active"), "other-m9:p_total": (987.6, "GOOD", 1.0, "active")},
                               gateway_online=True, gateway_age_s=1.0, diag_1h=None, alarms=[])
        self.assertEqual(live["devices"]["a"]["values"][0]["value"], 5.0)
        for blob in (json.dumps(lay, ensure_ascii=False), json.dumps(live, ensure_ascii=False), "\n".join(logs.output)):
            for mark in FOREIGN + ("987.6",):
                self.assertNotIn(mark, blob)

    def test_retired_refs_are_not_foreign(self):
        """已移出的设备 / 测点仍算本站的：手写布局引用它们，节点、device 和绑定都在，没有提示（Opus 第 1 轮必须修 1）。"""
        self.DEVS = self.DEVS + [("r1", "旧机", "compressor", None, {}, None, True, "compressor", None, "asset")]
        self.PTS = self.PTS + [("r1", "p_total", "active", True)]
        raw = {"version": 1, "devices": [{"id": "old", "type": "compressor", "device": "r1", "points": {"p_kw": "r1:p_total"}}], "links": []}
        lay = self.layout(None, raw)
        self.assertIsNone(lay["layout_warning"])
        self.assertEqual([(d["id"], d.get("device"), d["points"]) for d in lay["devices"]],
                         [("old", "r1", {"p_kw": {"point": "r1:p_total", "status": "missing"}})])

    def test_malformed_values_never_500(self):
        """设备 / 测点 / id 是 null、数字、数组这类坏值：逐项摘掉或退回自动图，接口不抛异常（以前这类值让整份作废）。"""
        v1 = lambda **kw: {"version": 1, "devices": [{"id": "a", "type": "compressor", "device": "c1", "points": {"p_kw": "m1:p_total"}, **kw}],   # noqa: E731
                           "links": []}
        lay = self.layout(None, v1(points={"p_kw": None}))
        self.assertEqual((lay["devices"][0]["points"], lay["layout_warning"][:9]), ({}, "手写布局有 1 项"))
        lay = self.layout(None, v1(device=7))                      # 设备是坏值：当作不属于本站，整个节点摘掉
        # 摘完后没有节点关联本站设备 → 退回自动图（PR-3，PR-2 Opus 第 2 轮建议 1；原断言是摘完剩空图）
        self.assertEqual((lay["generated"], lay["layout_warning"]), (True, "手写布局里的设备都不在本站，已改用自动布局"))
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

    def test_dangling_refs_never_reach_board(self):
        """#132 Opus 老问题 1 原样复现：config-local 手写文件一个节点 part_of = zz-foreign-b9、views.2d.nodes 多一个 zz-foreign-b7。
        以前看板布局的 devices[].part_of、view2d.nodes、issues[].msg 里都有这两个串；现在整份布局都没有，提示只给条数。"""
        raw = {"schema": twin_site.SCHEMA_V2, "assets": [{"id": "c1", "template": "compressor.screw", "device": "c1", "part_of": "zz-foreign-b9"},
                                                         {"id": "ws", "template": "zone.workshop", "name": "车间"}],
               "views": {"2d": {"nodes": {"c1": [100, 100], "ws": [300, 100], "zz-foreign-b7": [500, 100]}}}}
        for auto in (None, "1"):
            with self.assertLogs("twin", "WARNING"):
                lay = self.layout(auto, raw)
            body = json.dumps(lay, ensure_ascii=False)
            self.assertNotIn("zz-foreign-b9", body)
            self.assertNotIn("zz-foreign-b7", body)
            self.assertEqual(set(lay["view2d"]["nodes"]), {"c1", "ws"})
            self.assertEqual(lay["layout_warning"], "手写布局有 2 项与本站对不上（设备 / 测点不在本站、管道缺一端或引用了图上没有的设备），已逐项摘除，其余照常显示")

    def test_structure_error_warning_is_generic(self):
        """看板对所有能看站的人：编译错误只给通用说明，不带出错节点 id / 模板名（整份拷错时节点 id 可能是别站设备编码）；
        原文只给管理接口（按编辑权限，见 test_admin_twin_db）。"""
        raw = {"schema": twin_site.SCHEMA_V2, "assets": [{"id": "zz-other-site-dev9", "template": "no.such.tpl"}]}
        for auto in (None, "1"):
            with self.assertLogs("twin", "WARNING"):
                lay = self.layout(auto, raw)
            self.assertEqual(lay["layout_warning"], "手写布局有 1 处错误，已改用自动布局")
            body = json.dumps(lay, ensure_ascii=False)
            self.assertNotIn("zz-other-site-dev9", body)
            self.assertNotIn("no.such.tpl", body)


    def test_hand_file_fallback_response_is_plain_auto(self):
        """#132 Codex 第 1 轮：手写文件各种退回（编译错误、结构有误、设备都不在本站），看板整份响应除提示外和「没有文件」时
        逐字段相同，提示是固定文案；带标记的节点 id / 模板 / 类型 / 设备编码哪个字段都不出现。"""
        mark = "zzmark9"
        cases = {
            "编译错误": ({"schema": twin_site.SCHEMA_V2, "assets": [{"id": f"{mark}-n", "template": f"{mark}.tpl", "name": mark}]},
                     False, "手写布局有 1 处错误，已改用自动布局"),
            "结构有误": ({"version": 1, "devices": [{"id": f"{mark}-n", "type": f"{mark}-type", "device": "c1"}], "links": []},
                     True, "手写布局结构有误，已改用自动布局"),
            "设备都不在本站": ({"version": 1, "devices": [{"id": f"{mark}-n", "type": "compressor", "device": f"{mark}-dev",
                                                     "name": mark}], "links": []},
                        False, "手写布局里的设备都不在本站，已改用自动布局"),
        }
        for auto in (None, "1"):
            plain = self.layout(auto)
            for name, (doc, repo, msg) in cases.items():
                with self.assertLogs("twin", "WARNING"):
                    lay = self.layout(auto, doc, repo=repo)
                self.assertEqual(lay["layout_warning"], msg, (name, auto))
                self.assertNotIn(mark, json.dumps(lay, ensure_ascii=False), (name, auto))
                self.assertEqual({k: v for k, v in lay.items() if k != "layout_warning"},
                                 {k: v for k, v in plain.items() if k != "layout_warning"}, (name, auto))

    def test_local_file_ignored_response_is_plain(self):
        """#132 Codex 第 2 轮：config-local 文件被整份忽略（结构非法、站码不符、不是 JSON）时，看板整份响应和「没有文件」时
        逐字段相同：文件名、内容、异常原文哪里都不出现。"""
        from newco import cfglocal
        mark = "zzmark9"
        bodies = {
            "结构非法": json.dumps({"version": 1, "devices": [{"id": f"{mark}-n", "type": f"{mark}-type", "device": "c1"}], "links": []}),
            "站码不符": json.dumps({"version": 1, "station": f"{mark}-st", "devices": [{"id": f"{mark}-n", "type": "compressor",
                                                                                 "device": "c1"}], "links": []}),
            "不是 JSON": f"{{{mark} 不是 JSON",
            "读不了": None,   # read_text 抛 OSError（异常原文带文件名和标记）
        }
        for auto in (None, "1"):
            plain = self.layout(auto)
            for name, body in bodies.items():
                with tempfile.TemporaryDirectory() as d:
                    f = Path(d) / f"{mark}-file.json"
                    f.write_text(body or "{}", encoding="utf-8")
                    real_read = Path.read_text

                    def read(path, *a, **k):
                        if body is None and path == f:
                            raise OSError(f"[Errno 13] {mark} 读不了: '{path}'")
                        return real_read(path, *a, **k)
                    env = {k: v for k, v in os.environ.items() if k != "TWIN_AUTO"} | ({"TWIN_AUTO": auto} if auto else {})
                    with mock.patch.dict(os.environ, env, clear=True), \
                            mock.patch.object(self.api, "pool", mock.Mock(connection=lambda: _Conn(self.DEVS, self.PTS))), \
                            mock.patch.object(self.api, "station_simulated", return_value=False), \
                            mock.patch.object(cfglocal, "twin_file", return_value=f), \
                            mock.patch.object(Path, "read_text", read):   # 主机文件的告警按键限频，这里不断言日志
                        lay = self.api._twin_layout(self.ST)
                self.assertNotIn(mark, json.dumps(lay, ensure_ascii=False), (name, auto))
                self.assertEqual(lay, plain, (name, auto))

if __name__ == "__main__":
    unittest.main()
