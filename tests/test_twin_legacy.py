"""旧格式（version 1）的手画图转成可编辑的（编辑器设计 §4.10，F5b）：转前、转后编译出的布局逐项比。

前端那一半（2D 走线、3D 模型参数和摆位）在 web/tests/twin-legacy-upgrade.vitest.js，用这里生成的 tests/fixtures/twin_legacy_upgrade.json。
更新：UPDATE_TWIN_LEGACY=1 python -m unittest tests.test_twin_legacy
"""
import copy
import json
import os
import unittest
from pathlib import Path

from newco import twin, twin_auto, twin_legacy, twin_site, twin_store

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "twin_legacy_upgrade.json"
SITES = ("st-demo-01", "st-demo-02", "st-demo-03")
FILES = {**{n: ROOT / "config" / "twin" / f"{n}.json" for n in SITES}, "demo-b": ROOT / "tests" / "fixtures" / "twin_demo_site.json"}


def load(name):
    return json.loads(FILES[name].read_text(encoding="utf-8"))


def both(name):
    """(转之前看板拿到的布局, 转成改动层再合并编译后的布局, 和原来不一样的地方)；台账按文件里关联的设备编。"""
    raw = load(name)
    devs = [{"code": c, "name": c, "kind": "compressor", "device_type": "compressor", "model": "M", "rated": {"rated_kw": 37}} for c in sorted({d["device"] for d in raw["devices"] if d.get("device")})]
    stat = {r: "active" for d in raw["devices"] for r in (d.get("points") or {}).values()}
    doc, notes = twin_legacy.upgrade(raw)
    auto = twin_auto.generate(raw["station"], devs, [])
    merged, issues = twin_store.apply(auto, twin_store.convert(doc, auto))
    assert issues == [], issues
    return twin.resolve_layout(raw, devs, stat), twin.resolve_layout(twin_site.compile_site(merged), devs, stat), notes


def editable(name):
    """(自动底图, 转出来的改动层)；台账比文件多一台转之前就录了、图上没画的 zz-new（转完在「已隐藏」里）。"""
    raw = load(name)
    devs = [{"code": c, "name": c, "device_type": "compressor"} for c in sorted({d["device"] for d in raw["devices"] if d.get("device")})]
    auto = twin_auto.generate(raw["station"], [*devs, {"code": "zz-new", "name": "新录的机", "device_type": "compressor"}], [])
    return auto, twin_store.convert(twin_legacy.upgrade(raw)[0], auto)


def view(d):
    """一台设备看板用得到的字段；pos / size 旧格式才有（3D 用，前端那边比模型参数），grade 没有地方用。"""
    return {k: v for k, v in d.items() if k not in ("pos", "size", "grade", "template", "type_label", "model3d", "values_meta")}


class LegacyUpgradeTest(unittest.TestCase):
    def test_repo_sites_look_the_same(self):
        for name in SITES:
            with self.subTest(name):
                old, new, notes = both(name)
                one = [d["name"] for d in old["devices"] if d["type"] == "tank" and sum(b == d["id"] for _, b in old["links"]) == 1]
                self.assertEqual([n["msg"] for n in notes], [f"{'、'.join(one)}：3D 里进气管接在罐上的位置低一些，2D 不变"] if one else [])   # 只差这一处，转完也说
                self.assertEqual([i for i in new["issues"] if i["level"] == "error"], [])
                self.assertEqual([view(d) for d in new["devices"]], [view(d) for d in old["devices"]])
                for k in ("title", "links", "station"):
                    self.assertEqual(new[k], old[k], k)
                self.assertEqual(new.get("signals") or [], old.get("signals") or [])
                self.assertFalse((new.get("view2d") or {}).get("nodes"))   # 没有坐标：照旧自动排布

    def test_goes_on_being_edited(self):
        """转完接着改：逐台隐藏都编得出来、只少这一台；后录一台只多它，摆过的图里它排在「未摆放」、别的坐标不动。"""
        for name in SITES:
            auto, ov = editable(name)
            whole, issues = twin_store.apply(auto, ov)
            whole, ids = twin_site.compile_site(whole), [a["id"] for a in ov["base"]["assets"]]
            self.assertEqual((issues, ov["assets"], [d["id"] for d in whole["devices"]]), ([], {"hide": ["zz-new"]}, ids), name)
            frozen = {**ov, "views": {"2d": {"nodes": {a: [100 + 150 * i, 200] for i, a in enumerate(ids)}}}}
            for o in (ov, frozen):
                for gone in ids:
                    with self.subTest(name, gone=gone, frozen=o is frozen):
                        doc, issues = twin_store.apply(auto, {**o, "assets": {"hide": ["zz-new", gone]}})
                        lay = twin_site.compile_site(doc, quiet_ends=doc["topology"].get("hidden_ends") or ())
                        self.assertEqual((issues, [i for i in lay["issues"] if i["level"] == "error" or i["code"] == "unknown_ref"]), ([], []))
                        self.assertEqual([d["id"] for d in lay["devices"]], [x for x in ids if x != gone])
                        self.assertNotIn(gone, [x for e in lay["links"] for x in e])
                        nodes = (lay.get("view2d") or {}).get("nodes") or {}
                        self.assertEqual(nodes, {k: v for k, v in frozen["views"]["2d"]["nodes"].items() if k != gone} if o is frozen else {})
                o = {k: v for k, v in o.items() if k != "assets"}   # 转完以后才录的：不在隐藏清单里
                doc, issues = twin_store.apply(auto, o)
                lay = twin_site.compile_site(doc)
                self.assertEqual((issues, [i for i in lay["issues"] if i["level"] == "error"], [d["id"] for d in lay["devices"]]), ([], [], [*ids, "zz-new"]), name)
                self.assertEqual((lay["links"], [d for d in lay["devices"] if d["id"] != "zz-new"]), (whole["links"], whole["devices"]), name)
                nodes = dict((lay.get("view2d") or {}).get("nodes") or {})
                if "views" in o:
                    self.assertGreater(nodes.pop("zz-new")[1], 200, name)
                    self.assertEqual(nodes, frozen["views"]["2d"]["nodes"], name)
                else:
                    self.assertEqual(nodes, {}, name)

    def test_demo_file_says_what_changed(self):
        old, new, notes = both("demo-b")
        self.assertEqual([d["id"] for d in new["devices"]], [d["id"] for d in old["devices"]])
        self.assertEqual([i for i in new["issues"] if i["level"] == "error"], [])
        cards = [d["id"] for d in new["devices"] if d["template"] == twin_legacy.CARD and next(o for o in old["devices"] if o["id"] == d["id"])["type"] != "sensor"]
        name = {d["id"]: d["name"] for d in old["devices"]}
        said = {w for n in notes if "读数卡片" in n["msg"] for w in n["msg"].split("：")[0].split("、")}
        self.assertLessEqual({name[i] for i in cards}, said)
        heard = {w for n in notes for w in n["msg"].split("：")[0].split("、")}   # 3D 模型会换的每台都点到名
        self.assertLessEqual({d["name"] for d in old["devices"] if d["type"] in ("sensor", "panel", "gateway", "regulator", "pump", "module")}, heard)
        for o, d in zip(old["devices"], new["devices"]):   # 图元可能换，读数一条不少
            self.assertEqual(d["points"], o["points"], d["id"])

    def test_ports_never_shared_and_extra_links_reported(self):
        raw = {"version": 1, "devices": [{"id": f"c{i}", "type": "compressor"} for i in range(10)] + [{"id": "v", "type": "tank"}], "links": [[f"c{i}", "v"] for i in range(10)]}
        doc, notes = twin_legacy.upgrade(raw)
        self.assertEqual([p["to"] for p in doc["topology"]["pipes"]], [f"v:in{i}" for i in range(1, 9)])
        self.assertEqual([n["path"] for n in notes], ["links"])
        self.assertIn("2 根", notes[0]["msg"])
        self.assertIn("c8 → v、c9 → v", notes[0]["msg"])

    def test_single_inlet_tank_is_reported(self):
        up = lambda n: [x["msg"] for x in twin_legacy.upgrade({"version": 1, "devices": [{"id": "v", "name": "干罐", "type": "tank"}, *({"id": f"c{i}", "type": "compressor"} for i in range(n))], "links": [[f"c{i}", "v"] for i in range(n)]})[1]]
        self.assertEqual(up(1), ["干罐：3D 里进气管接在罐上的位置低一些，2D 不变"])
        self.assertEqual((up(0), up(2)), ([], []))

    def test_header_extra_outlets_reported(self):
        up = lambda n: [x["msg"] for x in twin_legacy.upgrade({"version": 1, "devices": [{"id": "h", "name": "总管", "type": "header"}, *({"id": f"w{i}", "type": "workshop"} for i in range(n))], "links": [["h", f"w{i}"] for i in range(n)]})[1]]
        self.assertTrue(any(m.startswith("总管：") and "3D" in m for m in up(2)))
        self.assertEqual(up(1), [])

    def test_extra_points_keep_alarm_link(self):
        raw = {"version": 1, "devices": [{"id": "c", "type": "compressor", "points": {"p_kw": "m1:p_total", "t_dis": "ai8:t"}, "alarm_rules": ["x"]},
                                         {"id": "v", "type": "tank", "points": {"p": "ai8:p1", "p2": "ai9:p_tank"}}, {"id": "h", "type": "header", "points": {"p": "ai8:p2", "q": "ai7:p_outlet"}, "alarm_subjects": ["ai1"]}]}
        pick = lambda r: [(d["alarm_subjects"], d["alarm_rules"]) for d in twin.resolve_layout(r, [], {})["devices"]]
        doc, _ = twin_legacy.upgrade(raw)
        self.assertEqual(pick(twin_site.compile_site(doc)), pick(raw))

    def test_plug_and_lora_gateway_keep_their_look(self):
        raw = {"version": 1, "devices": [{"id": "s", "type": "plug", "points": {"on": "a:power_on"}}, {"id": "g", "type": "lora_gw", "points": {"n1": "b:rssi", "n2": "c:rssi"}, "values_meta": {"n1": {"label": "1"}, "n2": {"label": "2"}}}]}
        doc, notes = twin_legacy.upgrade(raw)
        self.assertEqual([d["type"] for d in twin_site.compile_site(doc)["devices"]], ["plug", "lora_gw"])
        self.assertEqual(list(doc["bindings"]["g"]), ["n1", "n2"])
        self.assertFalse([n for n in notes if "读数卡片" in n["msg"]])

    def test_extra_points_keep_the_machine(self):
        """空压机、储气罐、总管多绑的测点本来就不显示：模板不换，状态、管道都在。"""
        raw = {"version": 1, "devices": [{"id": "c", "name": "一号机", "type": "compressor", "points": {"p_kw": "m/p", "t_dis": "m/t"}, "load_mpa": 0.6},
                                         {"id": "v", "type": "tank", "points": {"p": "m/v", "temp": "m/t"}}, {"id": "s", "type": "rack", "view": "3d"}], "links": [["c", "v"]]}
        doc, notes = twin_legacy.upgrade(raw)
        self.assertEqual([a["template"] for a in doc["assets"]], ["compressor.screw", "tank.vertical", twin_legacy.CARD])
        self.assertEqual({k: list(v) for k, v in doc["bindings"].items()}, {"c": ["p_kw"], "v": ["p"]})
        self.assertEqual((doc["assets"][2]["view"], len(doc["topology"]["pipes"])), ("3d", 1))
        msgs = [n["msg"] for n in notes]
        for want in ("一号机：多绑的测点（t_dis）", "v：多绑的测点（temp）", "一号机：图上写的加载", "s：没有对应的图元"):
            self.assertTrue(any(m.startswith(want) for m in msgs), (want, msgs))

    def test_bad_bits_are_skipped_not_raised(self):
        raw = {"version": 1, "devices": [1, {"type": "tank"}, {"id": ["x"], "type": "tank"}, {"id": "a", "type": ["x"]}, {"id": "b", "type": "tank", "points": [], "values_meta": 3, "size": [None, "x"]}, {"id": "c", "type": "compressor", "size": ["1"]}, {"id": "d", "type": "tank", "size": ["1", True]}],
               "links": [3, ["a"], ["b", ["c"]], ["b", "b"], ["b", "zz"]], "signals": [1, ["a", 2], ["a", "b"]]}
        was = copy.deepcopy(raw)
        doc, _ = twin_legacy.upgrade(raw)
        self.assertEqual(raw, was)
        self.assertEqual(([a["id"] for a in doc["assets"]], doc["topology"]["pipes"], doc["signals"]), (["a", "b", "c", "d"], [], [["a", "b"]]))
        twin_site.compile_site(doc)

    def test_links_of_wrong_type_ignored(self):
        for bad in (5, True, "x", {"a": 1}):
            doc, _ = twin_legacy.upgrade({"version": 1, "devices": [{"id": "c1", "type": "compressor"}], "links": bad})
            self.assertEqual(doc["topology"]["pipes"], [], bad)

    def test_fixture_for_the_front_end(self):
        data = {n: dict(zip(("old", "new"), both(n)[:2])) for n in FILES}
        for n in SITES:   # 编辑器接着改用：底图（preview?source=base 编译的那份，含后录的 zz-new）+ 转出来的改动层
            auto, ov = editable(n)
            data[n].update(base=twin_site.compile_site(twin_store.root(auto, ov)), ov=ov)
        if os.environ.get("UPDATE_TWIN_LEGACY") == "1":
            FIXTURE.write_text("{\n" + ",\n".join(f"  {json.dumps(n)}: {json.dumps(v, ensure_ascii=False)}" for n, v in data.items()) + "\n}\n", encoding="utf-8")
        self.assertEqual(json.loads(FIXTURE.read_text(encoding="utf-8")), json.loads(json.dumps(data)), "改了转换规则要更新样例（见文件头）")


if __name__ == "__main__":
    unittest.main()
