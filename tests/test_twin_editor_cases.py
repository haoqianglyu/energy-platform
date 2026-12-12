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

from newco import twin_auto, twin_site, twin_store

FIX = Path(__file__).resolve().parent / "fixtures"
CASES = FIX / "twin_editor_cases.json"


def auto_base(name):
    x = json.loads((FIX / f"twin_auto_{name}.json").read_text(encoding="utf-8"))
    return twin_auto.generate(x["station"], x["devices"], x["points"], x.get("station_type"))


def slim(lay: dict) -> dict:
    """编译后的布局里编辑器即时预览会改到的部分（键的含义同前端 applyOverlay）。"""
    out = {"devices": [{k: d[k] for k in ("id", "name", "tag", "type", "template", "view") if k in d} for d in lay["devices"]],
           "links": lay["links"],
           "topology": {"pipes": [{"id": p["id"], "a": p["a"], "b": p["b"]} for p in lay["topology"]["pipes"]]}}
    if isinstance(lay.get("title"), str):
        out["title"] = lay["title"]
    v2d = lay.get("view2d") or {}
    if v2d.get("nodes"):
        out["view2d"] = {"nodes": v2d["nodes"], "size": v2d.get("size")}
    return out


def dump(data: dict) -> str:
    """一个站、一条样例各占一行（文件小、diff 好看）。"""
    def one(v):
        return json.dumps(v, ensure_ascii=False, separators=(", ", ": "))

    st = ",\n".join(f"  {one(k)}: {one(v)}" for k, v in data["stations"].items())
    ps = ",\n".join(f"  {one(k)}: {one(v)}" for k, v in data["ports"].items())
    cs = ",\n".join(f"  {one(c)}" for c in data["cases"])
    return f'{{"stations": {{\n{st}\n}},\n"ports": {{\n{ps}\n}},\n"cases": [\n{cs}\n]}}\n'


def own_ports(base: dict) -> dict:
    """自动底图里收窄过接口的资产（储气罐按空压机台数、总管只给 [a, b]）：前端即时合并 manual 管道时按它判断接口在不在（F2）。"""
    return {a["id"]: a["ports"] for a in base.get("assets") or [] if isinstance(a.get("ports"), list)}


class EditorCasesTest(unittest.TestCase):
    def test_cases_match_backend_merge(self):
        data = json.loads(CASES.read_text(encoding="utf-8"))
        bases = {n: auto_base(n) for n in {c["station"] for c in data["cases"]}}
        stations = {n: slim(twin_site.compile_site(b)) for n, b in sorted(bases.items())}
        ports = {n: own_ports(b) for n, b in sorted(bases.items())}
        expect = [slim(twin_site.compile_site(twin_store.apply(bases[c["station"]], c["overlay"])[0])) for c in data["cases"]]
        if os.environ.get("UPDATE_TWIN_EDITOR_CASES") == "1":
            data["stations"] = stations
            data["ports"] = ports
            for c, e in zip(data["cases"], expect):
                c["expect"] = e
            CASES.write_text(dump(data), encoding="utf-8")
        self.assertEqual(data["stations"], stations, "自动底图变了：UPDATE_TWIN_EDITOR_CASES=1 重新生成")
        self.assertEqual(data["ports"], ports, "自动底图的接口收窄变了：UPDATE_TWIN_EDITOR_CASES=1 重新生成")
        for c, e in zip(data["cases"], expect):
            self.assertEqual(c["expect"], e, c["name"])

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
        # F1 示意图元（assets.add）：有坐标的照摆、图幅跟着撑大；没坐标的落到最下面一行；和底图同 id、没 id 的忽略
        air = by["F1 空压站固化后加示意图元：储气罐、车间有坐标，名称位号照给；图幅撑大"]
        self.assertEqual(air["view2d"]["nodes"]["m-shop0001"], [1500, 700])
        self.assertEqual(air["view2d"]["size"], [1500 + twin_store.X0, 700 + twin_store.Y0])
        ch = by["F1 冷站加示意图元：没坐标的落到最下面一行；和底图同 id、没 id 的 add 忽略"]
        self.assertEqual([d["id"] for d in ch["devices"] if d["id"].startswith("m-")], ["m-valve001", "m-filt0001"])
        self.assertEqual([d["name"] for d in ch["devices"] if d["id"] == "ch-1"], [data["stations"]["st-chiller-01"]["devices"][0]["name"]])


TEMPLATE_PORTS = FIX / "twin_template_ports.json"
# 夹具里的一句说明：web/tests/check-dist 要每个夹具都有一段源码里没有的文字当标记（确认打包产物没带夹具）
NOTE = "F2 接口位置表核对用：templates.yaml 里会进 2D 的模板和接口（本文件由 test_twin_editor_cases.py 生成）"


class TemplatePortsTest(unittest.TestCase):
    """F2 接口位置表（web/src/twin/ports.js）要盖到每个模板的每个接口：这里把 templates.yaml 里会进 2D 的模板（不是部件）
    的类型和接口写成 tests/fixtures/twin_template_ports.json，web/tests/twin-editor-f2-ports.vitest.js 拿它核对前端的表。
    模板加了接口：UPDATE_TWIN_EDITOR_CASES=1 跑一次本文件重写夹具，前端测试就会提醒补位置。"""

    def test_fixture_matches_templates_yaml(self):
        T = twin_site.load_templates()
        want = {"_note": NOTE, **{k: {"type": t.get("type"), "ports": list(t.get("ports") or [])} for k, t in sorted(T.items()) if t.get("type") != "part"}}
        if os.environ.get("UPDATE_TWIN_EDITOR_CASES") == "1":
            TEMPLATE_PORTS.write_text("{\n" + ",\n".join(f"  {json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}" for k, v in want.items()) + "\n}\n", encoding="utf-8")
        self.assertEqual(json.loads(TEMPLATE_PORTS.read_text(encoding="utf-8")), want, "模板接口变了：UPDATE_TWIN_EDITOR_CASES=1 重新生成，再补 ports.js")


if __name__ == "__main__":
    unittest.main()
