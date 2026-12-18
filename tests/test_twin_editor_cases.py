"""孪生图编辑器 E1：前后端一致的样例（编辑器设计 §3.7「前后端一致」）。

tests/fixtures/twin_editor_cases.json 两边共用：
- stations：两个夹具站（空压站 st-demo-01、冷站 st-chiller-01）自动底图编译后的布局里编辑器用到的部分（前端即时预览的输入）；
- cases：底图 + 改动层 → expect（节点集合、名称、位号、标题、工艺连线、2D 坐标和图幅）。

这里用后端 twin_store.apply + twin_site.compile_site 算，断言和文件里的一致；web/tests/twin-editor-model.vitest.js 用
前端 applyOverlay 算同一批样例，断言和同一份 expect 一致。改了合并规则或夹具：UPDATE_TWIN_EDITOR_CASES=1 跑一次本文件重写
stations / expect，再看前端测试过不过。
"""
import json
import os
import unittest
from pathlib import Path

from newco import api  # noqa: F401  （先载入 api，api_admin_twin 才能单独引）
from newco import api_admin_twin, twin_auto, twin_site, twin_store

FIX = Path(__file__).resolve().parent / "fixtures"
CASES = FIX / "twin_editor_cases.json"


def auto_base(name):
    x = json.loads((FIX / f"twin_auto_{name}.json").read_text(encoding="utf-8"))
    return twin_auto.generate(x["station"], x["devices"], x["points"], x.get("station_type"))


HAND = ("st-chiller-01", "st-lab-01")   # 仓库里手画的整份文档（F5）：转成可编辑的图以后底图就是它
NEW = {"code": "zz-new", "name": "新录的泵", "device_type": "pump"}


def hand_auto(name):
    """手画站的自动底图：文件里关联的设备 + 一台图上没画的 zz-new。"""
    codes = sorted({a["device"] for a in hand_doc(name)["assets"] if a.get("device")})
    return twin_auto.generate(name, [{"code": c, "name": c, "device_type": "pump"} for c in codes] + [NEW], [])


def hand_doc(name):
    return json.loads((Path(__file__).resolve().parents[1] / "config" / "twin" / f"{name}.json").read_text(encoding="utf-8"))


def merge(ov):
    """case 的 overlay.base 在样例文件里只写站名（"st-chiller-01"），两边各自换成仓库里的那份文档。"""
    return {**ov, "base": hand_doc(ov["base"])} if isinstance(ov.get("base"), str) else ov


def hand_layout(name):
    """GET …/twin/preview?source=base 的样子：手画的底图 + 没画的设备（不给坐标）。"""
    lay = twin_site.compile_site(twin_store.root(hand_auto(name), {"schema": twin_store.OVERLAY_SCHEMA, "base": hand_doc(name)}))
    out = slim(lay, hand=True)
    for p, q in zip(out["topology"]["pipes"], lay["topology"]["pipes"]):
        p.update({"medium": q["medium"]} if q.get("medium") else {})
    if (lay.get("view2d") or {}).get("pipes"):
        out["view2d"]["pipes"] = lay["view2d"]["pipes"]
    return out


def slim(lay: dict, routes: bool = False, hand: bool = False) -> dict:
    """编译后的布局里编辑器即时预览会改到的部分（键的含义同前端 applyOverlay）。routes：改动层里有手工走线的样例，连走线和介质一起比。"""
    out = {"devices": [{k: d[k] for k in ("id", "name", "tag", "type", "template", "view", "points", "values_meta", "band", "type_label") if d.get(k)} for d in lay["devices"]],
           "links": lay["links"],
           "topology": {"pipes": [{"id": p["id"], "a": p["a"], "b": p["b"]} for p in lay["topology"]["pipes"]]}}
    if isinstance(lay.get("title"), str):
        out["title"] = lay["title"]
    v2d = lay.get("view2d") or {}
    if v2d.get("nodes"):
        out["view2d"] = {"nodes": v2d["nodes"], "size": v2d.get("size")}
    if v2d.get("areas"):   # 区域框（连 3D 视角按钮的 view、dir）原样带着
        out.setdefault("view2d", {})["areas"] = v2d["areas"]
    if routes:
        out["routes"] = v2d.get("pipes") or {}
        out["medium"] = {p["id"]: p.get("medium") for p in lay["topology"]["pipes"]}
    if hand:   # 手画图里编辑器管不到、但隐藏设备时要跟着改的
        for d, x in zip(lay["devices"], out["devices"]):
            x.update({k: d[k] for k in ("part_of", "select", "status_of") if d.get(k)}, **({"model3d": None} if d["model3d"] is None else {}))
        out["topology"].update(power=lay["topology"]["power"], comm=lay["topology"]["comm"])
        out["signals"] = lay["signals"]
        out["scene"] = {k: lay["scene"][k] for k in ("place", "cables", "shots", "pipes") if k in lay["scene"]}
        if v2d.get("bars"):
            out.setdefault("view2d", {})["bars"] = v2d["bars"]
    return out


def bent(c: dict) -> bool:
    v = c["overlay"].get("views")
    return c.get("routes") is True or (isinstance(v, dict) and isinstance(v.get("2d"), dict) and "pipes" in v["2d"])


def dump(data: dict) -> str:
    """一个站、一条样例各占一行（文件小、diff 好看）。"""
    def one(v):
        return json.dumps(v, ensure_ascii=False, separators=(", ", ": "))

    st = ",\n".join(f"  {one(k)}: {one(v)}" for k, v in data["stations"].items())
    ps = ",\n".join(f"  {one(k)}: {one(v)}" for k, v in data["ports"].items())
    cs = ",\n".join(f"  {one(c)}" for c in data["cases"])
    ts = ",\n".join(f"  {one(k)}: {one(v)}" for k, v in data["templates"].items())
    return f'{{"stations": {{\n{st}\n}},\n"templates": {{\n{ts}\n}},\n"ports": {{\n{ps}\n}},\n"cases": [\n{cs}\n]}}\n'


def templates(stations: dict, cases: list) -> dict:
    """样例用到的模板：类型、中文名、标准测点（形状同前端 library.typesOf，GET …/twin/library 的结果）：绑点位合并时按它认测点名（F4b）。"""
    used = {d["template"] for lay in [*stations.values(), *cases] for d in lay["devices"]}
    return {t["name"]: {"type": t["type"], "label": t["label"], "extra": t["extra_points"],
                        "points": [{k: v for k, v in p.items() if k in ("key", "label", "unit", "dp") and v is not None} for p in t["points"]]}
            for t in api_admin_twin._templates() if t["name"] in used}


def own_ports(base: dict) -> dict:
    """自动底图里收窄过接口的资产（储气罐按空压机台数、总管只给 [a, b]）：前端即时合并 manual 管道时按它判断接口在不在（F2）。"""
    return {a["id"]: a["ports"] for a in base.get("assets") or [] if isinstance(a.get("ports"), list)}


class LedgerChangeTest(unittest.TestCase):
    """接管管道以后设备清单变了（#211 Opus 第 1 轮建议 2、3）：好的管道不能跟着断，已发布的图不能整份退回自动图。"""

    def base(self, drop=()):
        x = json.loads((FIX / "twin_auto_st-demo-01.json").read_text(encoding="utf-8"))
        return twin_auto.generate(x["station"], [d for d in x["devices"] if d["code"] not in drop],
                                  [p for p in x["points"] if p.split(":")[0] not in drop], x.get("station_type"))

    def build(self, drop=(), pipes=None, routes=None):
        pipes = pipes or [{k: p[k] for k in ("id", "from", "to", "medium")} for p in self.base()["topology"]["pipes"]]
        ov = {"schema": twin_store.OVERLAY_SCHEMA, "topology": {"pipes_mode": "manual", "pipes": pipes}, "views": {"2d": {"pipes": routes or {}}}}
        lay = twin_store.build({"mode": "overlay", "content": ov}, lambda: self.base(drop), lambda d: d)
        self.assertEqual([i for i in lay["issues"] if i["level"] == "error" or i["code"] == "unknown_ref"], [])
        self.open_ports = [i["msg"] for i in lay["issues"] if i["code"] == "open_port"]
        return {p["id"]: (p["a"], p["b"]) for p in lay["topology"]["pipes"]}

    def test_dropping_first_compressor_keeps_the_others_connected(self):
        ids = [a["id"] for a in self.base(["c1"])["assets"]]
        self.assertNotIn("c1", ids)
        got = self.build(["c1"], routes={"p1": [[0, 0], [9, 0]]})   # 断了的那根，走线也不带
        self.assertEqual(sorted(got), ["p2", "p3", "p4", "p5"])
        self.assertEqual(got["p3"], (["c3", "out"], ["v1", "in3"]))
        self.assertEqual(self.open_ports, [])   # 断的那根已经报过，空出来的 v1:in1 不再报一遍（#221 Opus 第 1 轮建议 2）

    def test_missing_port_still_reports_the_open_one(self):
        """设备还在、只是接口没了（换了模板）：空出来的接口照报。"""
        ps = [{k: p[k] for k in ("id", "from", "to", "medium")} for p in self.base()["topology"]["pipes"]]
        self.build([], [{**ps[0], "from": "c1:zz"}] + ps[1:])
        self.assertTrue([m for m in self.open_ports if "v1" in m and "in1" in m], self.open_ports)

    def test_device_back_after_its_port_was_reused(self):
        pipes = [{k: p[k] for k in ("id", "from", "to", "medium")} for p in self.base()["topology"]["pipes"]]
        pipes = [p for p in pipes if p["id"] != "p2"] + [{"id": "p-new", "from": "c2:out", "to": "v1:in3", "medium": "air"}]
        self.assertEqual(sorted(self.build(["c3"], pipes)), ["p-new", "p1", "p4", "p5"])
        back = self.build([], pipes, {"p3": [[0, 0], [9, 0]]})   # c3 回来：接口归后画的那根，不抛错
        self.assertEqual(sorted(back), ["p-new", "p1", "p4", "p5"])

    def test_pipes_without_id_keep_their_number(self):
        """手写导入、没写 id 的管道：清单少一台设备，编号不往前串（不和别的管道撞，走线也不指错）。"""
        bare = lambda p: {k: p[k] for k in ("from", "to", "medium")}
        ps = [{k: p[k] for k in ("id", "from", "to", "medium")} for p in self.base()["topology"]["pipes"]]
        self.assertEqual(sorted(self.build(["c1"], [bare(p) if i == 2 else p for i, p in enumerate(ps)])), ["p2", "p3", "p4", "p5"])
        got = self.build(["c1"], [bare(p) for p in ps], {"p1": [[0, 0], [9, 0]], "p4": [[5, 0], [6, 0]]})
        self.assertEqual(sorted(got), ["p2", "p3", "p4", "p5"])
        self.assertEqual(got["p4"], (["v1", "out"], ["hdr", "a"]))
        # 补的编号和别的管道写明的撞了：让开，不报重复；改动摘要不把补编号算成改管道
        mix = [ps[0], ps[2], bare(ps[1]), ps[3], ps[4]]
        self.assertEqual(sorted(self.build(["c1"], mix)), ["p3", "p3_", "p4", "p5"])
        self.assertEqual(len(self.build([], mix)), 5)
        from newco import api  # noqa: F401
        from newco.api_admin_twin import _diff
        doc = lambda pipes: {"topology": {"pipes_mode": "manual", "pipes": pipes}}
        self.assertEqual(_diff(doc(mix), "overlay", doc(twin_store.pipe_ids(mix)), "overlay"), (0, "无改动"))
        self.assertEqual(_diff(doc(mix), "overlay", doc(mix[1:]), "overlay")[0], 1)

    def test_unhashable_id_and_ports_are_skipped_not_raised(self):
        ps = [{k: p[k] for k in ("id", "from", "to", "medium")} for p in self.base()["topology"]["pipes"]]
        ov = {"schema": twin_store.OVERLAY_SCHEMA, "assets": {"patch": {"v1": {"ports": [["in1"], "in1", "in2"]}}},
              "topology": {"pipes_mode": "manual", "pipes": [{**ps[0], "id": ["q"]}] + ps[1:] + [{**ps[0], "id": []}]}}
        doc, issues = twin_store.apply(self.base(), ov)
        self.assertEqual([p["id"] for p in doc["topology"]["pipes"]], ["p2", "p3", "p4", "p5"])
        self.assertEqual([i["path"] for i in issues if i["code"] == "overlay_orphan"], ["topology.pipes[5]", "topology.pipes[0]"])


class EditorCasesTest(unittest.TestCase):
    def test_cases_match_backend_merge(self):
        data = json.loads(CASES.read_text(encoding="utf-8"))
        bases = {n: auto_base(n) for n in {c["station"] for c in data["cases"] if not c["station"].startswith("hand:")}}
        stations = {n: slim(twin_site.compile_site(b)) for n, b in sorted(bases.items())}
        ports = {n: own_ports(b) for n, b in sorted(bases.items())}
        for n in HAND:
            stations[f"hand:{n}"], ports[f"hand:{n}"], bases[f"hand:{n}"] = hand_layout(n), own_ports(hand_doc(n)), hand_auto(n)
        expect = [slim(twin_site.compile_site(twin_store.apply(bases[c["station"]], merge(c["overlay"]))[0]), bent(c), c["station"].startswith("hand:")) for c in data["cases"]]
        if os.environ.get("UPDATE_TWIN_EDITOR_CASES") == "1":
            data["stations"] = stations
            data["ports"] = ports
            data["templates"] = templates(stations, expect)
            for c, e in zip(data["cases"], expect):
                c["expect"] = e
            CASES.write_text(dump(data), encoding="utf-8")
        self.assertEqual(data["stations"], stations, "自动底图变了：UPDATE_TWIN_EDITOR_CASES=1 重新生成")
        self.assertEqual(data["ports"], ports, "自动底图的接口收窄变了：UPDATE_TWIN_EDITOR_CASES=1 重新生成")
        self.assertEqual(data["templates"], templates(stations, expect), "模板变了：UPDATE_TWIN_EDITOR_CASES=1 重新生成")
        for c, e in zip(data["cases"], expect):
            self.assertEqual(c["expect"], e, c["name"])

    def test_starter_results_have_no_error(self):
        """按冷站模板生成的改动层（web/tests/twin-starter.vitest.js 写的：标准站 + 各种台数）：保存、发布走的 apply、compile_site 都没有 error，没有一根管、一个图元被去掉。"""
        std = next(c for c in json.loads(CASES.read_text(encoding="utf-8"))["cases"] if c["name"].startswith("计划 16 "))
        kind = {"meter": "flow_meter", "tower": "cooling_tower"}
        sites = [("标准站", auto_base(std["station"]), std["overlay"])]
        for s in json.loads((FIX / "twin_starter_sites.json").read_text(encoding="utf-8")):
            sites.append((s["name"], twin_auto.generate("st-x", [{"code": d["id"], "name": d["name"], "device_type": kind.get(d["type"], d["type"])} for d in s["devices"]],
                                                          [f"{d['id']}:flow_m3h" for d in s["devices"] if d["type"] == "meter"]), s["overlay"]))
        self.assertGreaterEqual(len(sites), 8)
        for name, base, ov in sites:
            with self.subTest(name):
                doc, issues = twin_store.apply(base, ov)
                out = twin_site.compile_site(doc)
                self.assertEqual([i for i in issues + out["issues"] if i["level"] == "error" or i["code"] == "overlay_orphan"], [])
                self.assertEqual([p["id"] for p in out["topology"]["pipes"]], [p["id"] for p in ov["topology"]["pipes"]])
                self.assertLessEqual({a["id"] for a in ov["assets"]["add"]}, {d["id"] for d in out["devices"]})
                self.assertEqual(set(ov["views"]["2d"]["nodes"]), set(out["view2d"]["nodes"]))   # 每台都有位置，没有掉到「未摆放」

    def test_cases_cover_the_merge_rules(self):
        """样例本身要盖到：没坐标、全部固化、只固定一台掉行、重叠右移、隐藏去连线、改名清位号、标题、坏段、schema 不认识。"""
        data = json.loads(CASES.read_text(encoding="utf-8"))
        by = {c["name"]: c["expect"] for c in data["cases"]}
        self.assertNotIn("view2d", by["空改动层：空压站没有坐标"])
        one = by["空压站只固定一台：其余掉到未摆放行（所以要固化）"]["view2d"]["nodes"]
        self.assertEqual({p[1] for k, p in one.items() if k != "c1"}, {300 + twin_store.STEP_Y})
        hid = by["隐藏串在中间的储气罐：连着它的管道一起收起"]
        self.assertNotIn("v1", [d["id"] for d in hid["devices"]])
        self.assertFalse([l for l in hid["links"] if "v1" in l])
        ch = by["冷站：挪到别人的位置，没摆过的沿同一行往右让"]["view2d"]["nodes"]
        self.assertEqual(ch["ct-1"], [420, 300])
        self.assertEqual(ch["ch-2"], [680, 300])
        ren = {d["id"]: d for d in by["隐藏、改名、清位号、改标题"]["devices"]}
        self.assertEqual((ren["c1"]["name"], ren["c1"]["tag"]), ("1#", "C-1"))
        self.assertNotIn("tag", ren["hdr"])
        self.assertNotIn("c3", ren)
        self.assertEqual(by["隐藏、改名、清位号、改标题"]["title"], "一号站压缩空气")
        self.assertEqual(by["schema 不认识：按空改动层"], data["stations"]["st-chiller-01"])
        # F4b 绑点位：绑上、解除自动绑定、示意图元；没有的测点名忽略
        b = {d["id"]: d for d in by["F4b 绑点位：示意图元绑上、换一个测点、解除自动绑定、没有的测点名忽略"]["devices"]}
        self.assertEqual(b["m-filt0001"]["points"], {"dp": "ai8-01:dp_f1"})
        self.assertEqual(b["c2"]["points"]["p_kw"], "meter-c3:p_total")
        self.assertNotIn("p_kw", b["c1"].get("points", {}))
        self.assertNotIn("zz", b["ws"]["points"])
        g = {d["id"]: d for d in by["F4b 通用卡片：换测点带名称单位、解除一个"]["devices"]}["ai-chw"]
        self.assertEqual((g["points"]["dp_kpa"], g["values_meta"]["dp_kpa"]), ("fm-chw:flow_m3h", {"label": "冷冻水流量", "unit": "m³/h"}))
        self.assertNotIn("tower2_out_c", g["points"])
        # F4c 换模板、压力带
        x = by["F4c 换模板：自动管道里接口对不上的去掉，测点名对得上的绑定留着；压力带"]
        d = {d["id"]: d for d in x["devices"]}
        self.assertEqual((d["hdr"]["type"], d["hdr"]["points"], d["c1"]["type"], d["c1"]["values_meta"]["energy"]["label"]),
                         ("header", {"p": "ai8-01:p_outlet"}, "sensor", "有功总电能"))
        self.assertEqual(d["v1"]["band"]["unload_mpa"], 0.7)
        self.assertFalse([p for p in x["topology"]["pipes"] if {"hdr", "c1"} & {p["a"][0], p["b"][0]}])
        m = by["F4c 手画管道时换模板：同一个接口名的管道留着，其余去掉"]
        self.assertEqual([p["id"] for p in m["topology"]["pipes"]], ["p4"])
        # F1 示意图元（assets.add）：有坐标的照摆、图幅跟着撑大；没坐标的落到最下面一行；和底图同 id、没 id 的忽略
        air = by["F1 空压站固化后加示意图元：储气罐、车间有坐标，名称位号照给；图幅撑大"]
        self.assertEqual(air["view2d"]["nodes"]["m-shop0001"], [1500, 700])
        self.assertEqual(air["view2d"]["size"], [1500 + twin_store.X0, 700 + twin_store.Y0])
        ch = by["F1 冷站加示意图元：没坐标的落到最下面一行；和底图同 id、没 id 的 add 忽略"]
        self.assertEqual([d["id"] for d in ch["devices"] if d["id"].startswith("m-")], ["m-valve001", "m-filt0001"])
        self.assertEqual([d["name"] for d in ch["devices"] if d["id"] == "ch-1"], [data["stations"]["st-chiller-01"]["devices"][0]["name"]])

        # F3：隐藏期间改管道、存盘、重新打开再恢复——管道 id、两端、介质都还在
        hid, back = by["F3 隐藏车间期间删管、改介质后存盘：连着车间的管道和它的走线先不带"], by["F3 重新打开后恢复车间：管道接回来，走线回到自动"]
        self.assertEqual((hid["medium"], hid["routes"]), ({"p2": "air", "p3": "air", "p4": "water"}, {}))
        self.assertEqual([(p["id"], p["a"], p["b"]) for p in back["topology"]["pipes"]][-1], ("p5", ["hdr", "b"], ["ws", "a"]))
        self.assertEqual([p["id"] for p in back["topology"]["pipes"]], ["p2", "p3", "p4", "p5"])


class HandDrawnTest(unittest.TestCase):
    """F5 手画图转成可编辑的（编辑器设计 §4.10）：转完不动，图和原来逐项相等。"""

    def look(self, name, ov, auto=None):
        doc, issues = twin_store.apply(auto or hand_auto(name), ov)
        return twin_site.compile_site(doc, quiet_ends=doc["topology"].get("hidden_ends") or ()), issues

    def test_converted_looks_the_same(self):
        for name in HAND:
            raw = hand_doc(name)
            ov = twin_store.convert(raw, hand_auto(name))
            self.assertEqual(ov["assets"], {"hide": ["zz-new"]})
            lay, issues = self.look(name, ov)
            lay["topology"].pop("pipes_mode", None)   # 冷站的走线交给改动层管，只多这个标记
            self.assertEqual(issues, [])
            self.assertEqual(lay, twin_site.compile_site(raw), name)
            self.assertEqual(raw, hand_doc(name))

    def test_hide_any_one_still_compiles(self):
        for name in HAND:
            ov = twin_store.convert(hand_doc(name), hand_auto(name))
            for a in ov["base"]["assets"]:
                lay, issues = self.look(name, {**ov, "assets": {"hide": ["zz-new", a["id"]]}})
                self.assertEqual((issues, [i for i in lay["issues"] if i["level"] == "error" or i["code"] == "unknown_ref"]), ([], []), f"{name} {a['id']}")
                self.assertNotIn(a["id"], [d["id"] for d in lay["devices"]])

    def test_new_device_lands_in_tray_and_moves_nothing(self):
        raw = hand_doc("st-chiller-01")
        ov = twin_store.convert(raw, hand_auto("st-chiller-01"))
        del ov["assets"]
        lay, _ = self.look("st-chiller-01", ov)
        nodes = dict(lay["view2d"]["nodes"])
        y = nodes.pop("zz-new")[1]
        self.assertEqual(nodes, raw["views"]["2d"]["nodes"])
        self.assertGreater(y, max(p[1] for p in nodes.values()))

    def test_new_device_code_taken_by_a_drawn_node(self):
        auto = twin_auto.generate("x", [{"code": "ch1", "name": "撞名的泵", "device_type": "pump"}], [])
        raw = hand_doc("st-chiller-01")
        ov = twin_store.convert(raw, auto)
        self.assertNotIn("assets", ov)
        lay, issues = self.look("st-chiller-01", ov, auto)
        self.assertEqual([i["path"] for i in issues], ["base.assets"])
        self.assertEqual(len(lay["devices"]), len(raw["assets"]))

    def test_bridged_route_follows_the_move(self):
        """隐藏中间一台、前后自动接通：接成的那根走线也认「挪过」，不留在原地（F5a 第 2 次自审必改 1；前端同名用例在 twin-editor-f5）。"""
        raw, auto = hand_doc("st-lab-01"), hand_auto("st-lab-01")
        raw["views"]["2d"] = {"pipes": {"g1": [[350, 100], [550, 100]], "g2": [[550, 100], [750, 100]]}}
        near = {p["id"]: (p["from"], p["to"]) for p in raw["topology"]["pipes"]}
        a, b = near["g1"][0].split(":")[0], near["g2"][1].split(":")[0]
        raw["views"]["2d"]["nodes"] = {a: [350, 100], near["g1"][1].split(":")[0]: [550, 100], b: [750, 100]}
        ov = twin_store.convert(raw, auto)
        ov["assets"]["hide"].append(near["g1"][1].split(":")[0])
        self.assertEqual(self.look("st-lab-01", ov)[0]["view2d"]["pipes"], {"g1+g2": [[350, 100], [750, 100]]})
        ov["views"] = {"2d": {"nodes": {a: [1200, 900]}}}
        self.assertEqual(self.look("st-lab-01", ov)[0]["view2d"]["pipes"], {})

    def test_unnamed_pipes_keep_their_numbers(self):
        """底图的管道没写编号：隐藏一台去掉一根以后，别的管道的编号不往前挪（Opus #240 建议 1）。"""
        def doc(*ids):
            pipes = [{"from": f"c{i}:out", "to": f"v:in{i}", "medium": "air", **({"id": k} if k else {})} for i, k in enumerate(ids, 1)]
            return {"schema": twin_site.SCHEMA_V2, "station": "x", "assets": [*({"id": f"c{i}", "template": "compressor.screw", "name": f"c{i}"} for i in (1, 2, 3)), {"id": "v", "template": "tank.vertical", "name": "v"}],
                    "topology": {"pipes": pipes}, "views": {"2d": {"nodes": {"c1": [100, 100], "c2": [100, 300], "c3": [100, 500], "v": [500, 300]}, "pipes": {"p2": [[140, 300], [460, 300]]}}}}
        for ids in ((None, None, None), ("p1", "p2", None)):
            auto = {"schema": twin_site.SCHEMA_V2, "station": "x", "assets": [], "bindings": {}}
            ov = twin_store.convert(doc(*ids), auto)
            ov["assets"] = {"hide": ["c1"]}
            lay = twin_site.compile_site(twin_store.apply(auto, ov)[0])
            self.assertEqual([i for i in lay["issues"] if i["level"] == "error"], [])
            self.assertEqual({p["id"]: p["a"][0] for p in lay["topology"]["pipes"]}, {"p2": "c2", "p3": "c3"}, ids)

    def test_manual_without_routes_ignores_the_drawn_ones(self):
        ov = twin_store.convert(hand_doc("st-chiller-01"), hand_auto("st-chiller-01"))
        ov["views"] = {"2d": {"nodes": {"ch1": [700, 480]}}}   # 走线全没了：底图那份是没挪过的坐标，不能用
        self.assertNotIn("pipes", self.look("st-chiller-01", ov)[0]["view2d"])
        ov["topology"]["pipes_mode"] = "auto"
        self.assertEqual(set(hand_doc("st-chiller-01")["views"]["2d"]["pipes"]) - set(self.look("st-chiller-01", ov)[0]["view2d"]["pipes"]), {"p3", "c3"})   # 接在泵上的两根退回自动；接母管的留着

    def test_partly_routed_or_fixed_links_stay_automatic(self):
        """只有一部分管道存了走线、或者写死了 links 的图：转完不归人管，编译出来和原来一样（F5a 自审必改 1）。"""
        part, linked = hand_doc("st-chiller-01"), hand_doc("st-chiller-01")
        for k in ("p3", "c1"):
            del part["views"]["2d"]["pipes"][k]
        linked["links"] = [["chwp1", "ch1"]]
        for raw in (part, linked):
            ov = twin_store.convert(raw, hand_auto("st-chiller-01"))
            self.assertEqual((set(ov), self.look("st-chiller-01", ov)), ({"schema", "base", "assets"}, (twin_site.compile_site(raw), [])))

    def test_bad_base_falls_back_to_auto(self):
        for bad in ([], {}, "x", {"schema": twin_site.SCHEMA_V2}, {"version": 1, "devices": []}):
            doc, issues = twin_store.apply(auto_base("st-demo-01"), {"schema": twin_store.OVERLAY_SCHEMA, "base": bad})
            self.assertEqual([i["path"] for i in issues], ["base"], bad)
            self.assertIn("v1", [a["id"] for a in doc["assets"]])


if __name__ == "__main__":
    unittest.main()
