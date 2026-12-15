"""组态孪生图 PR-3：改动层合并 twin_store.apply / build（纯函数）和 _twin_layout 的读取顺序（假连接，不连库）。

库层（迁移、不可变、发布后布局、站间隔离、授权）见 tests/test_twin_store_db.py。
"""
import copy
import itertools
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from psycopg import errors as pg_errors

from newco import twin, twin_auto, twin_site, twin_store

FIX = Path(__file__).resolve().parent / "fixtures"
OV = twin_store.OVERLAY_SCHEMA


def fixture(name):
    x = json.loads((FIX / f"twin_auto_{name}.json").read_text(encoding="utf-8"))
    return x["station"], x["devices"], x["points"], x.get("station_type")


def base(name, drop=()):
    code, devs, pts, stype = fixture(name)
    return twin_auto.generate(code, [d for d in devs if d["code"] not in drop], pts, stype)


def errors(doc):
    return [i for i in twin_site.compile_site(doc)["issues"] if i["level"] == "error"]


def overlap(nodes):
    """2D 节点两两重叠（中心距横向 < NODE_W 且纵向 < NODE_H）。"""
    return [(a, b) for (a, p), (b, q) in itertools.combinations(nodes.items(), 2)
            if abs(p[0] - q[0]) < twin_store.NODE_W and abs(p[1] - q[1]) < twin_store.NODE_H]


class ApplyTest(unittest.TestCase):
    def test_empty_overlay_keeps_base(self):
        for name in ("st-demo-01", "st-chiller-01"):
            b = base(name)
            doc, issues = twin_store.apply(b, {"schema": OV})
            self.assertEqual(issues, [])
            for k in ("assets", "bindings", "topology", "views", "schema", "station"):
                self.assertEqual(doc.get(k), b.get(k), (name, k))
            self.assertNotIn("generated", doc)
            self.assertEqual(errors(doc), [])

    def test_does_not_mutate_inputs(self):
        b, ov = base("st-chiller-01"), {"schema": OV, "assets": {"hide": ["ct-1"], "patch": {"ch-1": {"name": "x"}}},
                                       "views": {"2d": {"nodes": {"ch-2": [1, 2]}}}}
        b0, ov0 = copy.deepcopy(b), copy.deepcopy(ov)
        twin_store.apply(b, ov)
        self.assertEqual((b, ov), (b0, ov0))

    def test_hide_source_leaves_no_open_port(self):
        """E3d 修 2：隐藏空压机（源头，没有进口）后，储气罐原来接它的进口空着，是人有意的，不报 open_port；
        从来没接过管的接口（这里是人加的一台罐）照旧报。"""
        b = base("st-demo-01")
        v9 = {**copy.deepcopy(next(a for a in b["assets"] if a["id"] == "v1")), "id": "v9", "name": "新罐"}
        doc, _ = twin_store.apply(b, {"schema": OV, "assets": {"hide": ["c1"], "add": [v9]}})
        self.assertEqual(doc["topology"]["hidden_ends"], ["v1:in1"])
        ov = {"schema": OV, "assets": {"hide": ["c1"], "add": [v9]}}
        ports = lambda mode, content: [i["msg"] for i in twin_store.build({"mode": mode, "content": content}, lambda: b, lambda d: d)["issues"]
                                       if i["code"] == "open_port"]
        opened = ports("overlay", ov)
        self.assertFalse([m for m in opened if m.startswith("v1：")], opened)
        self.assertTrue([m for m in opened if m.startswith("v9：")], opened)
        self.assertEqual(errors(doc), [])
        # 整份（导入 / 手写）文档自己带 hidden_ends 不算数：照报（自审 3）；compile_site 也不读文档里的这个字段
        self.assertTrue([m for m in ports("full", doc) if m.startswith("v1：")])
        self.assertTrue([m for m in twin_site.compile_site(doc)["issues"] if m["code"] == "open_port" and m["msg"].startswith("v1：")])
        doc, _ = twin_store.apply(b, {"schema": OV})   # 没隐藏：不带 hidden_ends
        self.assertNotIn("hidden_ends", doc["topology"])

    def test_full_document_cannot_suppress_real_open_port(self):
        b = base("st-demo-01")
        b["topology"]["pipes"] = [p for p in b["topology"]["pipes"] if "v1:in1" not in (p.get("from"), p.get("to"))]
        b["topology"]["hidden_ends"] = ["v1:in1"]
        issues = twin_site.compile_site(b)["issues"]
        self.assertTrue(any(i["code"] == "open_port" and "v1：接口 in1" in i["msg"] for i in issues))
        # 整份走 twin_store.build（发布 / 草稿 full 模式）也一样
        issues = twin_store.build({"mode": "full", "content": b}, lambda: self.fail("full 不该算底图"), lambda d: d)["issues"]
        self.assertTrue(any(i["code"] == "open_port" and "v1：接口 in1" in i["msg"] for i in issues))

    def test_hidden_ends_skips_ports_still_piped(self):
        """隐藏设备的邻居接口如果还被别的管子用着（以后隐藏搭桥会这样），不进 hidden_ends。"""
        b = base("st-demo-01")
        b["topology"]["pipes"].append({"from": "c1:out", "to": "hdr:a"})   # hdr:a 另有 v1:out → hdr:a
        doc, _ = twin_store.apply(b, {"schema": OV, "assets": {"hide": ["c1"]}})
        self.assertEqual(doc["topology"]["hidden_ends"], ["v1:in1"])

    def test_hide_removes_node_bindings_pipes_coords(self):
        doc, issues = twin_store.apply(base("st-demo-01"), {"schema": OV, "assets": {"hide": ["c3"]}})
        self.assertEqual(issues, [])
        self.assertNotIn("c3", [a["id"] for a in doc["assets"]])
        self.assertNotIn("c3", doc["bindings"])
        self.assertFalse([p for p in doc["topology"]["pipes"] if "c3:" in p["from"] + p["to"]])
        self.assertEqual([i for i in errors(doc)], [])
        doc, _ = twin_store.apply(base("st-chiller-01"), {"schema": OV, "assets": {"hide": ["ct-1"]}})
        self.assertNotIn("ct-1", doc["views"]["2d"]["nodes"])

    def test_patch_name_tag_and_null(self):
        doc, issues = twin_store.apply(base("st-demo-01"), {"schema": OV, "assets": {"patch": {
            "c1": {"name": "1# 螺杆机", "tag": "C-01", "device": "other-c9", "id": "zz"}, "v1": {"tag": None}}}})
        a = {x["id"]: x for x in doc["assets"]}
        self.assertEqual((a["c1"]["name"], a["c1"]["tag"], a["c1"]["device"]), ("1# 螺杆机", "C-01", "c1"))   # id / device 改不了
        self.assertNotIn("tag", a["v1"])
        self.assertEqual(issues, [])

    def test_add_without_device(self):
        doc, issues = twin_store.apply(base("st-demo-01"), {"schema": OV, "assets": {"add": [
            {"id": "m-f1", "template": "filter.line", "name": "前置过滤器", "tag": "F-01", "device": "c2"},
            {"id": "c1", "template": "filter.line"}, {"template": "filter.line"}]}})
        a = {x["id"]: x for x in doc["assets"]}
        self.assertEqual(a["m-f1"], {"id": "m-f1", "template": "filter.line", "name": "前置过滤器", "tag": "F-01"})
        self.assertEqual(a["c1"]["template"], "compressor.screw")       # 同 id 的不盖底图
        self.assertEqual([(i["code"], i["path"]) for i in issues], [("overlay_orphan", "assets.add[1]"), ("overlay_orphan", "assets.add[2]")])

    def test_bindings_null_unbinds_and_adds(self):
        doc, issues = twin_store.apply(base("st-demo-01"), {"schema": OV, "bindings": {
            "c1": {"energy": None, "p_kw": "meter-c2:p_total"}, "c2": {"p_kw": None, "energy": None}, "gone": {"p": "x:y"}}})
        self.assertEqual(doc["bindings"]["c1"], {"p_kw": "meter-c2:p_total"})
        self.assertNotIn("c2", doc["bindings"])
        self.assertEqual([i["code"] for i in issues], ["overlay_orphan"])

    def test_pipes_manual_replaces_auto(self):
        ov = {"schema": OV, "assets": {"hide": ["c3"]},
              "topology": {"pipes_mode": "manual", "pipes": [{"id": "m1", "from": "c1:out", "to": "v1:in1"},
                                                             {"id": "m2", "from": "c3:out", "to": "v1:in3"}]}}
        doc, issues = twin_store.apply(base("st-demo-01"), ov)
        self.assertEqual([p["id"] for p in doc["topology"]["pipes"]], ["m1"])
        self.assertEqual(issues, [])   # 另一头是隐藏的节点：留着等恢复，不报
        gone = {**ov, "assets": {}, "topology": {**ov["topology"], "pipes": [{"id": "m2", "from": "gone-1:out", "to": "v1:in3"}]}}
        self.assertEqual([(i["code"], i["path"]) for i in twin_store.apply(base("st-demo-01"), gone)[1]], [("overlay_orphan", "topology.pipes[0]")])
        self.assertEqual(errors(doc), [])
        doc, _ = twin_store.apply(base("st-demo-01"), {"schema": OV, "topology": {"pipes_mode": "auto", "pipes": [{"from": "c1:out"}]}})
        self.assertEqual(doc["topology"], base("st-demo-01")["topology"])   # auto：改动层的 pipes 不用

    def test_orphans_ignored_and_positions_only(self):
        ov = {"schema": OV, "assets": {"hide": ["nope-1"], "patch": {"nope-2": {"name": "x"}}},
              "views": {"2d": {"nodes": {"nope-3": [1, 1], "ch-1": "bad"}, "labels": {"nope-4": "x", "ch-1": "y"}},
                        "3d": {"place": {"nope-5": {"pos": [0, 0]}, "ch-1": {"pos": [1, 2]}}}}}
        doc, issues = twin_store.apply(base("st-chiller-01"), ov)
        self.assertEqual([i["code"] for i in issues], ["overlay_orphan"] * 5)
        self.assertEqual(doc["views"]["2d"]["nodes"], base("st-chiller-01")["views"]["2d"]["nodes"])
        self.assertEqual(doc["views"]["2d"]["labels"], {"ch-1": "y"})
        self.assertEqual(doc["views"]["3d"]["place"], {"ch-1": {"pos": [1, 2]}})
        for i in issues:
            for mark in ("nope", "ch-1"):
                self.assertNotIn(mark, i["msg"])

    def test_bad_sections_never_raise(self):
        b = base("st-demo-01")
        for ov in ({"schema": "x"}, None, [], {"schema": OV, "assets": [], "bindings": 3, "views": {"2d": []}, "topology": "x"},
                   {"schema": OV, "assets": {"hide": {}, "patch": [], "add": {}}, "views": {"3d": {"place": []}}}):
            doc, issues = twin_store.apply(b, ov)
            self.assertEqual(doc["assets"], b["assets"], ov)
            self.assertTrue(all(i["code"] == "overlay_bad" for i in issues), ov)

    def test_pinned_coords_win_unmoved_follow_base(self):
        b = base("st-chiller-01")
        doc, _ = twin_store.apply(b, {"schema": OV, "views": {"2d": {"nodes": {"ch-1": [700, 120, 90]}, "size": [1600, 900]}}})
        n = doc["views"]["2d"]["nodes"]
        self.assertEqual(n["ch-1"], [700, 120, 90])
        self.assertEqual(n["ch-2"], b["views"]["2d"]["nodes"]["ch-2"])      # 没动过的跟着底图
        self.assertEqual(doc["views"]["2d"]["size"], [1600, 900])
        self.assertEqual(overlap(n), [])

    def test_pinned_a_no_overlap_after_middle_removed(self):
        """PR-1 评审建议 1：改动层固定了 A（cwp-1）的坐标；底图删掉同排中间一台（chwp-2）后后面整体左移，A 不和别的节点重叠。"""
        b = base("st-chiller-01")
        a = [x + 10 for x in b["views"]["2d"]["nodes"]["cwp-1"]]   # 人把 A 拖了一点
        ov = {"schema": OV, "views": {"2d": {"nodes": {"cwp-1": a}}}}
        smaller = base("st-chiller-01", drop=("chwp-2",))
        self.assertEqual(smaller["views"]["2d"]["nodes"]["cwp-2"], b["views"]["2d"]["nodes"]["cwp-1"])   # 前提：底图确实左移了
        doc, _ = twin_store.apply(smaller, ov)
        n = doc["views"]["2d"]["nodes"]
        self.assertEqual(n["cwp-1"], a)
        self.assertEqual(overlap(n), [])
        self.assertEqual(set(n), {x["id"] for x in smaller["assets"]})
        self.assertGreaterEqual(doc["views"]["2d"]["size"][0], max(p[0] for p in n.values()))
        self.assertEqual(errors(doc), [])

    def test_added_node_gets_coords_on_schematic_base(self):
        """Opus 第 1 轮建议 1：底图带坐标（冷站）、改动层没摆任何节点（或摆的全是孤儿）时，add 的节点也放进「未摆放」行，
        不缺坐标（坐标式渲染器只画有坐标的节点）；底图节点坐标不变。"""
        b = base("st-chiller-01")
        add = {"add": [{"id": "m-x", "template": "generic.card", "name": "人加的卡片"}]}
        for nodes in (None, {"gone-1": [100, 100]}):
            ov = {"schema": OV, "assets": add, **({"views": {"2d": {"nodes": nodes}}} if nodes else {})}
            doc, _ = twin_store.apply(b, ov)
            n = doc["views"]["2d"]["nodes"]
            self.assertIn("m-x", n, nodes)
            self.assertEqual({k: v for k, v in n.items() if k != "m-x"}, b["views"]["2d"]["nodes"], nodes)
            self.assertGreater(n["m-x"][1], max(p[1] for p in b["views"]["2d"]["nodes"].values()))
            self.assertEqual(overlap(n), [])
            self.assertGreaterEqual(doc["views"]["2d"]["size"][1], n["m-x"][1])
            self.assertEqual(errors(doc), [])

    def test_all_nodes_3d_only_no_crash(self):
        """PR-3 Codex 第 2 轮建议 1（转 PR-4）：改动层把所有节点都改成 view: "3d"（只在 3D 里画）时，2D 没有节点可摆，
        合并不抛异常（以前 max() 空序列 ValueError → 整份退回自动图）；2D 不留空的 nodes（空 nodes 会走坐标式渲染器画成空图）。"""
        for name, pins in (("st-chiller-01", None), ("st-demo-01", None), ("st-chiller-01", "first")):
            b = base(name)
            ids = [a["id"] for a in b["assets"]]
            ov = {"schema": OV, "assets": {"patch": {i: {"view": "3d"} for i in ids}}}
            if pins:
                ov["views"] = {"2d": {"nodes": {ids[0]: [100, 100]}}}
            doc, _ = twin_store.apply(b, ov)
            n = (doc.get("views", {}).get("2d") or {}).get("nodes")
            self.assertTrue(n is None or (n and all(len(p) in (2, 3) for p in n.values())), (name, pins, n))
            self.assertEqual(errors(doc), [], (name, pins))

    def test_air_station_pins_place_rest_in_unplaced_row(self):
        """空压站底图不给坐标：改动层摆了一台，其余放到最下面一行（否则坐标式渲染器画不出没坐标的节点）。"""
        doc, _ = twin_store.apply(base("st-demo-01"), {"schema": OV, "views": {"2d": {"nodes": {"c1": [300, 200]}}}})
        n = doc["views"]["2d"]["nodes"]
        self.assertEqual(set(n), {"c1", "c2", "c3", "v1", "hdr", "ws"})
        self.assertEqual(n["c1"], [300, 200])
        self.assertTrue(all(p[1] > 200 for k, p in n.items() if k != "c1"))
        self.assertEqual(overlap(n), [])
        doc, _ = twin_store.apply(base("st-demo-01"), {"schema": OV})
        self.assertNotIn("views", doc)                                 # 没摆过：仍走前端自动排布

    def test_nested_refs_after_base_changed(self):
        """底图变了（设备没了、型号换了模板）：改动层里挂在没了的节点上的 3D 摆放、接口不存在的手工管道、新模板里没有的绑定
        逐项忽略，编译没有 error（不整份退回自动图，计划 §4.3）。"""
        ov = {"schema": OV, "assets": {"patch": {"c2": {"template": "generic.card"}}},
              "bindings": {"c1": {"no_such_key": "meter-c1:p_total"}},
              "topology": {"pipes_mode": "manual", "pipes": [{"id": "m1", "from": "c1:out", "to": "v1:in1"},
                                                             {"id": "m2", "from": "c1:nope", "to": "v1:in2"},
                                                             {"id": "m3", "from": "c3:out", "to": "v1:in9"}]},
              "views": {"2d": {"size": [1, 2, 3], "nodes": {"c1": [100, 100]}},
                        "3d": {"place": {"c1": {"on": "gone-1", "slot": "x"}, "v1": {"pos": [0, 0]}}}}}
        doc, issues = twin_store.apply(base("st-demo-01"), ov)
        self.assertEqual(errors(doc), [])
        self.assertEqual([p["id"] for p in doc["topology"]["pipes"]], ["m1"])
        self.assertEqual(doc["views"]["3d"]["place"], {"v1": {"pos": [0, 0]}})
        self.assertNotIn("no_such_key", doc["bindings"]["c1"])
        self.assertIn("c2", doc["bindings"])                            # generic.card 可以带任意读数（extra_points），不删
        self.assertEqual(doc["views"]["2d"]["size"][1:], [640])            # 坏的 size（3 个数）按默认 1400 × 640 起算
        self.assertEqual(sum(i["code"] == "overlay_orphan" for i in issues), 4)   # 绑定 1、管道 2、3D 摆放 1
        doc, _ = twin_store.apply(base("st-demo-01"), {"schema": OV, "assets": {"patch": {"v1": {"template": "filter.line"}}}})
        self.assertEqual(errors(doc), [])                               # 罐换成过滤器：旧绑定 p 不在新模板里，去掉
        self.assertNotIn("v1", doc["bindings"])

    def test_bars_kept_and_reach_compiled_layout(self):
        # 编辑器 F0：改动层认 views.2d.bars（长母管）；以前合并时只抄 size / pipes / labels / notes / areas，母管条存不进去
        bar = [[200, 300], [900, 300]]
        doc, issues = twin_store.apply(base("st-chiller-01"), {"schema": OV, "views": {"2d": {"bars": {"ch-1": bar}}}})
        self.assertEqual(issues, [])
        self.assertEqual(doc["views"]["2d"]["bars"], {"ch-1": bar})
        self.assertEqual(twin_site.compile_site(doc)["view2d"]["bars"], {"ch-1": bar})
        # 空压站（底图不带坐标）：人摆过节点 + 母管，一起留下
        doc, issues = twin_store.apply(base("st-demo-01"), {"schema": OV, "views": {"2d": {"nodes": {"hdr": [600, 300]}, "bars": {"hdr": bar}}}})
        self.assertEqual(issues, [])
        self.assertEqual(doc["views"]["2d"]["bars"], {"hdr": bar})
        self.assertEqual(errors(doc), [])

    def test_bars_change_counted_in_diff(self):
        # 改动摘要把母管条算进「改图幅 / 3D 等」（F0 Opus 第 1 轮细节 1）
        from newco import api  # noqa: F401  先载入 api，api_admin_twin 才能单独导入
        from newco.api_admin_twin import _diff
        old = {"schema": OV, "views": {"2d": {"bars": {"ch-1": [[0, 0], [1, 1]]}}}}
        new = {"schema": OV, "views": {"2d": {"bars": {"ch-1": [[0, 0], [2, 1]]}}}}
        self.assertEqual(_diff(old, "overlay", new, "overlay"), (1, "改图幅 / 3D 等 1 处"))

    def test_bars_orphans_and_bad_shapes_ignored_item_by_item(self):
        good = [[0, 10], [500, 10]]
        ov = {"schema": OV, "assets": {"hide": ["ct-1"]},
              "views": {"2d": {"bars": {"ch-1": good, "nope-1": good, "ct-1": good, "ch-2": [[0, 0]], "chwp-1": [[0, 0], [1, "x"]],
                                        "chwp-2": [[0, 0, 90], [1, 1]], "cwp-1": "bad"}}}}
        doc, issues = twin_store.apply(base("st-chiller-01"), ov)
        self.assertEqual(doc["views"]["2d"]["bars"], {"ch-1": good})   # 隐藏的、图上没有的、两端坐标不对的都去掉
        # 隐藏的 ct-1 静默忽略（问题 B = A：指向隐藏节点的都不报，恢复后原样回来），其余 5 项照报
        self.assertEqual([(i["code"], i["path"]) for i in issues], [("overlay_orphan", "views.2d.bars")] * 5)
        for i in issues:
            for mark in ("nope", "ct-1", "ch-2", "chwp", "cwp"):
                self.assertNotIn(mark, i["msg"])   # 只写第几项，不写 id
        # 有项但全部无效 → 底图的母管保留并提示；显式 {} → 清空；整段类型不对 → overlay_bad、底图的母管保留
        b0 = base("st-chiller-01")
        b0["views"]["2d"]["bars"] = {"ch-1": good, "ch-2": [[0, 40], [500, 40]]}
        doc, issues = twin_store.apply(b0, {"schema": OV, "views": {"2d": {"bars": {"nope": good}}}})
        self.assertEqual(doc["views"]["2d"]["bars"], b0["views"]["2d"]["bars"])
        self.assertIn("保留底图的母管", issues[-1]["msg"])
        doc, _ = twin_store.apply(base("st-chiller-01"), {"schema": OV, "views": {"2d": {"bars": {"nope": good}}}})
        self.assertNotIn("bars", doc["views"]["2d"])   # 底图本来没有：不留空的
        b = base("st-chiller-01")
        b["views"]["2d"]["bars"] = {"ch-1": good}
        doc, issues = twin_store.apply(b, {"schema": OV, "views": {"2d": {"bars": ["x"]}}})
        self.assertEqual(doc["views"]["2d"]["bars"], {"ch-1": good})
        self.assertEqual([i["code"] for i in issues], ["overlay_bad"])
        doc, issues = twin_store.apply(b, {"schema": OV, "views": {"2d": {"bars": {}}}})   # 改动层给空的 = 把底图的母管都去掉
        self.assertNotIn("bars", doc["views"]["2d"])
        self.assertEqual(issues, [])

    def test_title(self):
        doc, _ = twin_store.apply(base("st-demo-01"), {"schema": OV, "title": "1 号空压站 · 工艺流程"})
        self.assertEqual(doc["title"], "1 号空压站 · 工艺流程")


class HideBridgeTest(unittest.TestCase):
    """问题 B = A（编辑器设计 §9）：隐藏恰好一进一出、介质相同的节点，前后两台自动接上；分支、介质不同、手工管道照旧。
    底图：st-demo-01 + 过滤器 f1、冷干机 d1，罐 → f1 → d1 → 总管 → 车间 = p4、p5、p6、p7。"""

    def chain(self):
        code, devs, pts, stype = fixture("st-demo-01")
        extra = [{"code": c, "name": c, "kind": "other", "model": None, "rated": {}, "measures": None, "retired": False,
                  "device_type": t, "twin_template": tpl} for c, t, tpl in
                 (("f1", "x_filter", "filter.line"), ("d1", "x_dryer", "dryer.refrigerated"))]
        b = twin_auto.generate(code, devs + extra, pts, stype)
        self.assertEqual([(p["id"], p["from"], p["to"]) for p in b["topology"]["pipes"][3:]],
                         [("p4", "v1:out", "f1:in"), ("p5", "f1:out", "d1:in"), ("p6", "d1:out", "hdr:a"), ("p7", "hdr:b", "ws:a")])
        return b

    def pipes(self, doc):
        return [(p["id"], p["from"], p["to"], p.get("medium")) for p in doc["topology"]["pipes"]]

    def links(self, doc):
        return twin_site.compile_site(doc)["links"]

    def test_single_hide_in_chain(self):
        b = self.chain()
        ov = {"schema": OV, "assets": {"hide": ["f1"]},
              "views": {"2d": {"pipes": {"p4": [[1, 1], [2, 2]], "p5": [[3, 3], [4, 4]], "p6": [[5, 5], [6, 6]]}}}}
        doc, issues = twin_store.apply(b, ov)
        self.assertEqual(issues, [])
        self.assertEqual(self.pipes(doc)[3:], [("p4+p5", "v1:out", "d1:in", "air"), ("p6", "d1:out", "hdr:a", "air"),
                                               ("p7", "hdr:b", "ws:a", "air")])
        self.assertEqual(doc["views"]["2d"]["pipes"], {"p4+p5": [[1, 1], [4, 4]], "p6": [[5, 5], [6, 6]]})   # 两段走线接成一根
        out = twin_site.compile_site(doc)
        self.assertEqual([i for i in out["issues"] if i["level"] == "error" or i["code"] == "unknown_ref"], [])
        self.assertIn(["v1", "d1"], out["links"])
        self.assertFalse([lk for lk in out["links"] if "f1" in lk])
        b0 = copy.deepcopy(b)
        doc, _ = twin_store.apply(b, {"schema": OV, "assets": {"hide": ["hdr"]}})   # 总管一进一出：罐后的 d1 直接到车间
        self.assertIn(("p6+p7", "d1:out", "ws:a", "air"), self.pipes(doc))
        self.assertEqual(b, b0)   # 不改入参

    def test_two_adjacent_hidden(self):
        b = self.chain()
        for hide in (["f1", "d1"], ["d1", "f1"]):   # 和隐藏顺序无关，id 一样
            doc, issues = twin_store.apply(b, {"schema": OV, "assets": {"hide": hide}})
            self.assertEqual(issues, [])
            self.assertEqual(self.pipes(doc)[3:], [("p4+p5+p6", "v1:out", "hdr:a", "air"), ("p7", "hdr:b", "ws:a", "air")])
            self.assertEqual(errors(doc), [])
        doc, _ = twin_store.apply(b, {"schema": OV, "assets": {"hide": ["f1", "d1", "hdr"]}})   # 一路隐藏到总管：罐直连车间
        self.assertEqual(self.pipes(doc)[3:], [("p4+p5+p6+p7", "v1:out", "ws:a", "air")])

    def hide_with(self, pipes, hide=("f1",)):
        b = self.chain()
        b["topology"]["pipes"] = b["topology"]["pipes"][:3] + pipes
        doc, _ = twin_store.apply(b, {"schema": OV, "assets": {"hide": list(hide)}})
        return self.pipes(doc)[3:]

    def test_direction_and_loop_edges(self):
        pa = {"id": "x1", "from": "v1:out", "to": "f1:in", "medium": "air"}
        pb = {"id": "x2", "from": "f1:out", "to": "d1:in", "medium": "air"}
        self.assertEqual(self.hide_with([pb, pa]), [("x1+x2", "v1:out", "d1:in", "air")])   # 出管排在入管前面：仍按流向接
        cases = {
            "A → h ← B": [pa, {"id": "x2", "from": "d1:out", "to": "f1:out", "medium": "air"}],
            "A ← h → B": [{"id": "x1", "from": "f1:in", "to": "v1:out", "medium": "air"}, pb],
            "A → h → A": [pa, {"id": "x2", "from": "f1:out", "to": "v1:in3", "medium": "air"}],
            "一进一出外加 h → h": [pa, pb, {"id": "x3", "from": "f1:out", "to": "f1:in", "medium": "air"}],
            "两进一出": [pa, pb, {"id": "x3", "from": "c1:out", "to": "f1:in", "medium": "air"}],
        }
        for name, pipes in cases.items():
            self.assertEqual(self.hide_with(pipes), [], name)   # 不接、不生成自环，连着 h 的都去掉

    def test_kind_kept_only_when_same(self):
        pa = {"id": "x1", "from": "v1:out", "to": "f1:in", "medium": "air", "kind": "hose"}
        pb = {"id": "x2", "from": "f1:out", "to": "d1:in", "medium": "air", "kind": "hose"}
        b = self.chain()
        b["topology"]["pipes"] = b["topology"]["pipes"][:3] + [pa, pb]
        doc, _ = twin_store.apply(b, {"schema": OV, "assets": {"hide": ["f1"]}})
        self.assertEqual(doc["topology"]["pipes"][3]["kind"], "hose")
        b["topology"]["pipes"][4] = {**pb, "kind": "pipe"}
        doc, _ = twin_store.apply(b, {"schema": OV, "assets": {"hide": ["f1"]}})
        self.assertEqual(doc["topology"]["pipes"][3], {"id": "x1+x2", "from": "v1:out", "to": "d1:in", "medium": "air"})

    def test_routes_joined_in_flow_order(self):
        b = self.chain()
        r = {"p4": [[100, 100], [100, 200], [150, 200]], "p5": [[150, 200], [300, 200], [300, 250]], "p6": [[300, 280], [300, 400]]}
        doc, _ = twin_store.apply(b, {"schema": OV, "assets": {"hide": ["f1"]}, "views": {"2d": {"pipes": r}}})
        self.assertEqual(doc["views"]["2d"]["pipes"]["p4+p5"], [[100, 100], [100, 200], [300, 200], [300, 250]])
        doc, _ = twin_store.apply(b, {"schema": OV, "assets": {"hide": ["d1", "f1"]}, "views": {"2d": {"pipes": r}}})
        self.assertEqual(doc["views"]["2d"]["pipes"], {"p4+p5+p6": [[100, 100], [100, 200], [300, 200], [300, 400]]})   # 不留中间那根
        for bad in ({"p4": r["p4"]}, {"p4": r["p4"], "p5": "x"}):   # 一根没走线 / 走线格式不对：新管道不带走线，旧的都拿掉
            doc, _ = twin_store.apply(b, {"schema": OV, "assets": {"hide": ["f1"]}, "views": {"2d": {"pipes": bad}}})
            self.assertEqual(doc["views"]["2d"]["pipes"], {})
        b["views"] = {"3d": {"pipes": {"p4": {"od": 10, "via": [[0, 0, 0]]}, "p5": {"od": 10, "via": [[1, 1, 1]]}, "p6": {"y": 1}}}}
        doc, _ = twin_store.apply(b, {"schema": OV, "assets": {"hide": ["f1"]}})
        self.assertEqual(doc["views"]["3d"]["pipes"], {"p4+p5": {"od": 10, "via": [[0, 0, 0], [1, 1, 1]]}, "p6": {"y": 1}})
        doc, _ = twin_store.apply(b, {"schema": OV, "assets": {"hide": ["d1"]}})   # 3D 覆盖没有共同的：不带，旧 id 不留
        self.assertEqual(doc["views"]["3d"]["pipes"], {"p4": {"od": 10, "via": [[0, 0, 0]]}})
        self.assertFalse([i for i in twin_site.compile_site(doc)["issues"] if i["code"] == "unknown_ref"])

    def test_chiller_bridge_on_bar_has_route(self):
        """冷站（坐标式 2D，只画有走线的管道）：泵挂在母管上，隐藏后新管道一端是母管，靠拼起来的走线画出来。"""
        b = json.loads((Path(twin_store.__file__).resolve().parent.parent / "config/twin/st-chiller-01.json").read_text(encoding="utf-8"))
        doc, issues = twin_store.apply(b, {"schema": OV, "assets": {"hide": ["chwp1"]}})
        self.assertEqual(issues, [])
        p = next(p for p in doc["topology"]["pipes"] if p["id"] == "p1+p3")
        self.assertEqual((p["from"], p["to"], p["medium"]), ("rh:out1", "ch1:evapIn", "chw_r"))
        self.assertIn("rh", doc["views"]["2d"]["bars"])
        self.assertEqual(doc["views"]["2d"]["pipes"]["p1+p3"], [[520, 570], [520, 422]])
        self.assertFalse({"p1", "p3"} & set(doc["views"]["2d"]["pipes"]))
        out = twin_site.compile_site(doc)
        self.assertFalse([i for i in out["issues"] if i.get("path", "").startswith("views.2d.pipes")])
        # 前端渲染测试（web/tests/twin-hide-bridge.vitest.js）用的样例必须和这里算出来的一致
        fx = json.loads((Path(__file__).resolve().parent.parent / "web/tests/fixtures/twin-hide-bridge-chiller.json").read_text(encoding="utf-8"))
        self.assertEqual((fx["hide"], fx["replaces"]), ("chwp1", ["p1", "p3"]))
        self.assertEqual(fx["pipe"], next(q for q in out["topology"]["pipes"] if q["id"] == "p1+p3"))
        self.assertEqual(fx["route"], out["view2d"]["pipes"]["p1+p3"])

    def test_branch_or_mixed_medium_not_bridged(self):
        b = self.chain()
        doc, issues = twin_store.apply(b, {"schema": OV, "assets": {"hide": ["v1"]}})   # 罐三进一出：不接，连着的都去掉
        self.assertEqual(issues, [])
        self.assertEqual([p[0] for p in self.pipes(doc)], ["p5", "p6", "p7"])
        self.assertEqual(errors(doc), [])
        doc, _ = twin_store.apply(b, {"schema": OV, "assets": {"hide": ["c1"]}})   # 只有一根出管：照旧去掉
        self.assertEqual([p[0] for p in self.pipes(doc)], ["p2", "p3", "p4", "p5", "p6", "p7"])
        mixed = copy.deepcopy(b)
        mixed["topology"]["pipes"][4]["medium"] = "water"   # p5（f1 → d1）换介质
        doc, _ = twin_store.apply(mixed, {"schema": OV, "assets": {"hide": ["f1"]}})
        self.assertEqual([p[0] for p in self.pipes(doc)][3:], ["p6", "p7"])
        doc, _ = twin_store.apply(mixed, {"schema": OV, "assets": {"hide": ["f1", "v1"]}})   # 罐是分支、f1 前面没人可接
        self.assertEqual([p[0] for p in self.pipes(doc)], ["p6", "p7"])

    def test_restore_brings_pipes_back(self):
        b = self.chain()
        ov = {"schema": OV, "assets": {"hide": ["f1"], "patch": {"f1": {"name": "前置过滤器"}}},
              "bindings": {"f1": {"dp": "ai8-01:p1"}},
              "views": {"2d": {"nodes": {"f1": [500, 300]}}, "3d": {"place": {"f1": {"pos": [1, 2]}, "c1": {"on": "f1", "slot": "top"}}}}}
        _, issues = twin_store.apply(b, ov)
        self.assertEqual(issues, [])   # 指向隐藏节点的项不报（§3.6），隐藏时编辑器不用拿掉
        ov["assets"]["hide"] = []
        doc, _ = twin_store.apply(b, ov)
        self.assertEqual(doc["topology"], b["topology"])
        self.assertEqual(next(a for a in doc["assets"] if a["id"] == "f1")["name"], "前置过滤器")
        self.assertEqual(doc["views"]["2d"]["nodes"]["f1"], [500, 300])
        self.assertEqual(doc["views"]["3d"]["place"]["c1"], {"on": "f1", "slot": "top"})   # 挂在隐藏节点上的摆放：隐藏时不报，恢复后回来
        _, issues = twin_store.apply(b, {"schema": OV, "assets": {"patch": {"gone-1": {"name": "x"}}}})
        self.assertEqual([i["code"] for i in issues], ["overlay_orphan"])   # 真没有的节点照旧报

    def test_manual_pipes_untouched(self):
        b = self.chain()
        manual = [{"id": "m1", "from": "v1:out", "to": "f1:in", "medium": "air"},
                  {"id": "m2", "from": "f1:out", "to": "d1:in", "medium": "air"},
                  {"id": "m3", "from": "d1:out", "to": "hdr:a", "medium": "air"}]
        ov = {"schema": OV, "assets": {"hide": ["f1"]}, "topology": {"pipes_mode": "manual", "pipes": manual},
              "views": {"2d": {"pipes": {"m1": [[1, 1], [2, 2]]}}}}
        doc, issues = twin_store.apply(b, ov)
        self.assertEqual([p["id"] for p in doc["topology"]["pipes"]], ["m3"])   # 不自动接；连着 f1 的先不画、不报（恢复后原样回来）
        self.assertEqual(issues, [])
        self.assertEqual(doc["topology"]["hidden_ends"], ["d1:in", "v1:out"])
        self.assertEqual(doc["views"]["2d"]["pipes"], {})   # 先不画的管道，走线也先不带，免得编译报「走线不是拓扑里的管路」（F3a）
        self.assertEqual(ov["views"]["2d"]["pipes"], {"m1": [[1, 1], [2, 2]]})   # 改动层里留着，恢复后原样回来
        self.assertEqual(doc["topology"]["pipes_mode"], "manual")
        # 编译后还带着 pipes_mode（前端按接口走线靠它），空出来的两个口不报 open_port；自动的图不带
        lay = twin_store.build({"mode": "overlay", "content": ov}, lambda: copy.deepcopy(b), lambda d: d)
        self.assertEqual(lay["topology"]["pipes_mode"], "manual")
        self.assertEqual([i for i in lay["issues"] if i["code"] == "open_port" and any(k in i["msg"] for k in ("v1：接口 out ", "d1：接口 in "))], [])
        auto = twin_store.build({"mode": "overlay", "content": {"schema": OV}}, lambda: copy.deepcopy(b), lambda d: d)
        self.assertNotIn("pipes_mode", auto["topology"])
        doc, issues = twin_store.apply(b, {**ov, "assets": {}})
        self.assertEqual(([p["id"] for p in doc["topology"]["pipes"]], issues), (["m1", "m2", "m3"], []))
        self.assertEqual(doc["views"]["2d"]["pipes"], {"m1": [[1, 1], [2, 2]]})   # 手工走线不动

    def test_bridged_ends_not_quiet(self):
        """接上了的两头不进 hidden_ends（隐藏搭桥 × E3d 的 quiet_ends：桥之后再减）"""
        b = self.chain()
        doc, issues = twin_store.apply(b, {"schema": OV, "assets": {"hide": ["f1"]}})
        self.assertEqual(issues, [])
        self.assertNotIn("hidden_ends", doc["topology"])
        # 接不上（隐藏源头空压机 c1，没有上游）：罐的进口进 hidden_ends；走 build 时不报 open_port
        ov = {"schema": OV, "assets": {"hide": ["c1"]}}
        doc, _ = twin_store.apply(copy.deepcopy(b), ov)
        self.assertEqual(doc["topology"]["hidden_ends"], ["v1:in1"])
        got = twin_store.build({"mode": "overlay", "content": ov}, lambda: copy.deepcopy(b), lambda d: d)["issues"]
        self.assertEqual([i["msg"] for i in got if i["code"] == "open_port"], [])

    def test_bars_on_hidden_node_silent(self):
        """指向隐藏节点的 views.2d.bars 和 nodes 一样静默忽略（第 3 轮 Opus 建议）；真不存在的照旧报"""
        b = self.chain()
        ov = {"schema": OV, "assets": {"hide": ["hdr"]}, "views": {"2d": {"bars": {"hdr": [[0, 0], [100, 0]], "nope": [[0, 0], [1, 0]]}}}}
        _, issues = twin_store.apply(b, ov)
        self.assertEqual([(i["code"], i["path"]) for i in issues], [("overlay_orphan", "views.2d.bars")])
        self.assertIn("第 2 项", issues[0]["msg"])

    def test_issues_do_not_leak_ids(self):
        b = self.chain()
        ov = {"schema": OV, "assets": {"hide": ["f1", "nope-x"], "patch": {"nope-y": {"name": "x"}}}}
        doc, issues = twin_store.apply(b, ov)
        self.assertEqual(len(issues), 2)
        for i in issues:
            self.assertFalse(any(x in i["msg"] + i["path"] for x in ("f1", "nope", "v1", "d1")), i)
        self.assertEqual(errors(doc), [])


class DiffMoveTest(unittest.TestCase):
    """改动摘要的「移动」只数位置真变了的（E3d 修 3：第一次拖动会把整张图固化进 nodes）"""

    def diff(self, old, new, base2d=None):
        import newco.api  # noqa: F401  先载 api，避开循环导入
        from newco.api_admin_twin import _diff
        n2 = lambda nodes, auto=None: {"schema": twin_store.OVERLAY_SCHEMA, "views": {"2d": {"nodes": nodes, **({"auto": auto} if auto else {})}}}
        return _diff(n2(*old) if old else None, "overlay" if old else None, n2(*new), "overlay", base2d)[1]

    def test_first_drag_with_all_frozen_counts_one(self):
        auto = {"c1": [100, 100], "c2": [300, 100], "v1": [200, 300]}
        self.assertEqual(self.diff(({},), ({**auto, "c1": [150, 120]}, auto)), "移动 1 台")
        # 已发布版挪过，草稿挪回原处：相对发布版是挪了 1 台；从没发布过挪动、停在自动位置的不算
        self.assertEqual(self.diff(({**auto, "c1": [150, 120]}, auto), (dict(auto), auto)), "移动 1 台")
        self.assertEqual(self.diff(({},), (dict(auto), auto)), "无改动")

    def test_base_coords_count_as_auto(self):
        base = {"nodes": {"ch1": [10, 10], "ch2": [20, 20]}}
        self.assertEqual(self.diff(({"ch1": [50, 50]},), ({"ch1": [50, 50], "ch2": [20, 20]},), base), "无改动")
        self.assertEqual(self.diff(({},), ({"ch1": [11, 10], "ch2": [20, 20]},), base), "移动 1 台")
        # 自动位置从已发布版读：发布版挪过 c1，草稿重新排布（nodes / auto 都清了）→ c1 回到自动位置，算挪了 1 台
        auto = {"c1": [100, 100], "c2": [300, 100], "v1": [200, 300]}
        self.assertEqual(self.diff(({**auto, "c1": [150, 120]}, auto), ({},)), "移动 1 台")
        # 没记自动位置的旧草稿照旧按键数（多报，不少报）
        self.assertEqual(self.diff(({},), ({"x": [1, 1], "y": [2, 2]},)), "移动 2 台")

    def elem(self, old, new):
        base = {"schema": "newco.twin.overlay/1"}
        from newco.api_admin_twin import _diff
        return _diff({**base, **old}, "overlay", {**base, **new}, "overlay")

    def test_schematic_elements_count_once(self):
        """加 / 删示意图元只记一次：它的坐标、绑定、标签、3D 位置和自动撑大的图幅都不另算；改名算改属性，不是删一个加一个。"""
        nodes = {"c1": [100, 80]}
        was = {"views": {"2d": {"nodes": nodes}}}
        el = {"id": "m-aaaaaaaa", "template": "tank.vertical", "name": "储气罐"}
        now = {"assets": {"add": [el], "patch": {el["id"]: {"tag": "V-9"}}}, "bindings": {el["id"]: {"p": "x"}},
               "views": {"2d": {"nodes": {**nodes, el["id"]: [300, 80]}, "size": [1600, 640], "labels": {el["id"]: [1, 1]}},
                         "3d": {"place": {el["id"]: {"at": [0, 0]}}}}}
        self.assertEqual(self.elem(was, now), (1, "加示意图元 1 个"))
        self.assertEqual(self.elem({**was, "views": {**was["views"], "3d": {"place": {"c1": {"at": [1, 1]}}}}},
                                   {**now, "views": {**now["views"], "3d": {"place": {"c1": {"at": [1, 1]}, el["id"]: {"at": [0, 0]}}}}}),
                         (1, "加示意图元 1 个"))
        self.assertEqual(self.elem(now, was), (1, "删示意图元 1 个"))
        ren = {**now, "assets": {**now["assets"], "add": [{**el, "name": "缓冲罐"}]}}
        self.assertEqual(self.elem(now, ren), (1, "改属性 1 台"))
        both = {**ren, "assets": {"add": ren["assets"]["add"], "patch": {el["id"]: {"tag": "V-8"}}}}
        self.assertEqual(self.elem(now, both), (1, "改属性 1 台"))
        mv = {**now, "views": {**now["views"], "2d": {**now["views"]["2d"], "nodes": {**nodes, el["id"]: [360, 80]}}}}
        self.assertEqual(self.elem(now, mv), (1, "移动 1 台"))
        other = {**now, "assets": {"add": [{**el, "id": "m-bbbbbbbb"}]}}
        self.assertEqual(self.elem({"assets": {"add": [el]}}, {"assets": other["assets"]}), (2, "加示意图元 1 个、删示意图元 1 个"))

    def test_device_and_new_element_changed_in_the_same_sections(self):
        """同一步里原有设备和新图元都落在同几段里：新图元只算一次，原有设备的改动一处不少（#216 Opus 第 1 轮建议）。"""
        def doc(name, p, xy, lab, at, extra=False):
            m = lambda d, v: {**d, **({"m-1": v} if extra else {})}
            return {"assets": {"patch": m({"c1": {"name": name}}, {"tag": "V-1"}), **({"add": [{"id": "m-1", "template": "tank.vertical"}]} if extra else {})},
                    "bindings": m({"c1": {"p": p}}, {"p": "x"}),
                    "views": {"2d": {"nodes": m({"c1": xy}, [300, 80]), "labels": m({"c1": lab}, [1, 1])}, "3d": {"place": m({"c1": {"at": at}}, {"at": [0, 0]})}}}
        a, b = doc("旧", "p1", [100, 80], [5, 5], [1, 1]), doc("新", "p2", [140, 80], [6, 6], [2, 2], True)
        self.assertEqual(self.elem(a, b), (6, "移动 1 台、改属性 1 台、加示意图元 1 个、改绑定 1 台、改图幅 / 3D 等 2 处"))
        self.assertEqual(self.elem(b, a), (6, "移动 1 台、改属性 1 台、删示意图元 1 个、改绑定 1 台、改图幅 / 3D 等 2 处"))

    def test_notes_and_areas_counted_one_by_one(self):
        from newco.api_admin_twin import _diff
        v = lambda **k: {"views": {"2d": k}}
        n = lambda t, x=0: {"at": [x, 0], "text": t}
        box = {"rect": [0, 0, 90, 90], "label": "一期"}
        self.assertEqual(self.elem({}, v(notes=[n("甲"), n("乙")], areas=[box])), (3, "改文字和区域框 3 处"))
        self.assertEqual(self.elem(v(notes=[n("甲"), n("乙")]), v(notes=[n("甲"), n("乙", 10)])), (1, "改文字和区域框 1 处"))
        self.assertEqual(self.elem(v(notes=[n("甲"), n("甲")]), v(notes=[n("甲")])), (1, "改文字和区域框 1 处"))
        self.assertEqual(self.elem({"title": "a"}, {"title": "b"}), (1, "改标题 1 处"))
        # 底图自带的框：第一次加框会把它抄进改动层，只算新加的；删光（写空数组）算删了一处
        d = lambda new: _diff({}, "overlay", new, "overlay", {"areas": [box]})
        self.assertEqual(d(v(areas=[box, {"rect": [1, 1, 50, 50]}])), (1, "改文字和区域框 1 处"))
        self.assertEqual(d(v(areas=[])), (1, "改文字和区域框 1 处"))
        self.assertEqual(self.elem({}, v(notes=[None, "x"])), (2, "改文字和区域框 2 处"))   # 坏的项也不报错

    def test_size_alone_and_bad_add_do_not_break_diff(self):
        self.assertEqual(self.elem({}, {"views": {"2d": {"size": [1600, 640]}}}), (1, "改图幅 / 3D 等 1 处"))
        self.assertEqual(self.elem({}, {"assets": {"add": [None, {"id": 3}, "x"]}}), (0, "无改动"))
        # 明写的空段（清空底图的这一段）照算一处
        for v, name in (({"2d": {"labels": {}}}, "改图幅 / 3D 等"), ({"2d": {"pipes": {}}}, "改走线"), ({"3d": {"place": {}}}, "改图幅 / 3D 等")):
            self.assertEqual(self.elem({}, {"views": v}), (1, f"{name} 1 处"))
        # id 重复：合并时只认第一个，摘要也看第一个
        dup = lambda name: {"assets": {"add": [{"id": "m-1", "name": name}, {"id": "m-1", "name": "Z"}]}}
        self.assertEqual(self.elem(dup("A"), dup("B")), (1, "改属性 1 台"))


class BuildTest(unittest.TestCase):
    @staticmethod
    def ident(d):
        return d

    def test_overlay_compiles(self):
        calls = []
        b = base("st-demo-01")
        out = twin_store.build({"id": 1, "mode": "overlay", "content": {"schema": OV, "assets": {"patch": {"c1": {"name": "新名"}}}}},
                               lambda: calls.append(1) or b, self.ident)
        self.assertEqual(calls, [1])
        self.assertEqual({d["id"]: d.get("name") for d in out["devices"]}["c1"], "新名")
        self.assertEqual(out["schema"], twin_site.SCHEMA_V2)

    def test_full_does_not_touch_base(self):
        doc = {"version": 1, "devices": [{"id": "a", "type": "compressor", "device": "c1"}], "links": []}
        out = twin_store.build({"id": 2, "mode": "full", "content": doc}, lambda: self.fail("full 不该算底图"), self.ident)
        self.assertEqual(out, doc)
        self.assertIsNot(out, doc)

    def test_bad_versions_raise(self):
        for v in ({"mode": "full", "content": []}, {"mode": "weird", "content": {}}, {"mode": "overlay", "content": None}):
            with self.assertRaises(ValueError):
                twin_store.build(v, dict, self.ident)
        with self.assertRaises(twin.LayoutError), self.assertLogs("twin", "WARNING"):
            twin_store.build({"mode": "full", "content": {"schema": twin_site.SCHEMA_V2, "assets": [{"id": "a", "template": "no.such"}]}},
                             dict, self.ident)

    def test_published_row_shapes(self):
        conn = mock.Mock()
        for row, want in ((None, None), ((None,), None), (("chiller",), None),
                          ((5, "overlay", {"schema": OV}), {"id": 5, "mode": "overlay", "content": {"schema": OV}})):
            conn.execute.return_value.fetchone.return_value = row
            self.assertEqual(twin_store.published(conn, 1, "t"), want)
        sql, params = conn.execute.call_args[0]
        self.assertIn("v.station_id = t.station_id", sql)
        self.assertEqual(params, (1, "t"))


# ---------------------------------------------------------------- 接口层（假连接）
class _Conn:
    """_twin_layout 的几句 SQL：设备、测点、站房类型、已发布版本（pub：None / 版本元组 / 异常）。"""
    def __init__(self, devices, points, pub=None, station_type=None):
        self.rows = {"device": devices, "point": points, "station": [(station_type,)], "twin": [pub] if pub else []}
        self.pub = pub

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        if "twin_layout" in sql and isinstance(self.pub, Exception):
            raise self.pub
        key = "twin" if "twin_layout" in sql else "point" if "FROM point" in sql else "device" if "FROM device" in sql else "station"
        rows = self.rows[key]
        return mock.Mock(fetchall=lambda: rows, fetchone=lambda: rows[0] if rows else None)


class ApiDbLayoutTest(unittest.TestCase):
    ST = {"id": 1, "code": "tst-p3", "name": "测试站", "tenant_id": "t-x"}
    DEVS = [("c1", "1# 机", "compressor", "M", {"rated_kw": 11}, None, False, "compressor", None, "asset"),
            ("c2", "2# 机", "compressor", "M", {"rated_kw": 11}, None, False, "compressor", None, "asset"),
            ("m1", "电表", "meter", None, {}, "c1", False, "power_meter", None, "acq")]
    PTS = [("m1", "p_total", "active", False)]

    def layout(self, pub=None, auto=None, file=None):
        from newco import api, cfglocal
        env = {k: v for k, v in os.environ.items() if k != "TWIN_AUTO"} | ({"TWIN_AUTO": auto} if auto is not None else {})
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(api, "pool", mock.Mock(connection=lambda: _Conn(self.DEVS, self.PTS, pub))), \
                mock.patch.object(api, "station_simulated", return_value=False):
            f = None
            if file is not None:
                f = Path(d) / "f.json"
                f.write_text(json.dumps(file, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(cfglocal, "twin_file", return_value=f):
                return api._twin_layout(self.ST)

    HAND = {"version": 1, "devices": [{"id": "hand", "type": "compressor", "device": "c1"}], "links": []}

    def test_no_published_same_as_before(self):
        """表空（查不到）：和没有数据库时逐字段相同（文件、自动图、开关关的老默认图三种来源）。"""
        for auto in (None, "1"):
            for file in (None, self.HAND):
                want = self.layout(None, auto, file)
                self.assertEqual(self.layout(("x",), auto, file), want)   # 假连接回一列（同旧测试的 station 行）也当没有
        self.assertEqual([d["id"] for d in self.layout(None, None, self.HAND)["devices"]], ["hand"])

    def test_overlay_wins_over_file_and_ignores_switch(self):
        ov = {"schema": OV, "assets": {"hide": ["c2"], "patch": {"c1": {"name": "1# 螺杆机"}}},
              "views": {"2d": {"nodes": {"c1": [500, 300]}}}}
        for auto in (None, "1"):
            lay = self.layout((9, "overlay", ov), auto, self.HAND)
            dv = {d["id"]: d for d in lay["devices"]}
            self.assertEqual(lay["schema"], twin_site.SCHEMA_V2)       # 开关关也合并到通用自动底图
            self.assertNotIn("c2", dv)
            self.assertNotIn("hand", dv)                                # 数据库优先于文件
            self.assertEqual(dv["c1"]["name"], "1# 螺杆机")
            self.assertEqual(lay["view2d"]["nodes"]["c1"], [500, 300])
            self.assertEqual(dv["c1"]["points"]["p_kw"], {"point": "m1:p_total", "status": "active"})
            self.assertIsNone(lay["layout_warning"])
            self.assertNotIn("generated", lay)

    def test_full_used_as_is(self):
        full = {"version": 1, "devices": [{"id": "x", "type": "compressor", "device": "c2", "name": "整份"}], "links": []}
        lay = self.layout((3, "full", full), None, self.HAND)
        self.assertEqual([(d["id"], d["name"]) for d in lay["devices"]], [("x", "整份")])
        self.assertIsNone(lay["layout_warning"])

    def test_db_read_error_falls_through(self):
        want = self.layout(None, None, self.HAND)
        for exc in (pg_errors.UndefinedTable("relation twin_layout does not exist"), pg_errors.InsufficientPrivilege("no"),
                    pg_errors.OperationalError("down")):
            with self.assertLogs("twin", "WARNING") as logs:
                self.assertEqual(self.layout(exc, None, self.HAND), want)
            self.assertIn("读已发布版本失败", logs.output[0])

    def test_five_stations_read_error_same_as_no_db(self):
        """Codex 第 1 轮必须修 1（不连库版本，库版本见 test_twin_store_db）：5 个现有站，读版本表抛表不存在 / 权限不足 / 连接错，
        后面的设备、测点查询照常 → TWIN_AUTO 关、开下布局和不读版本表（表空）逐字段相同，仍是文件来源。"""
        from tests.test_twin_reconcile import STATIONS, station_db
        from newco import api
        for code in STATIONS:
            devs, pst = station_db(code)
            rows = [(d["code"], d["name"], d["kind"], None, {}, None, False, None, None, None) for d in devs]
            prow = [(r.split(":", 1)[0], r.split(":", 1)[1], "active", False) for r in pst]
            st = {"id": 1, "code": code, "name": code, "tenant_id": "t-demo"}
            for auto in (None, "1"):
                env = {k: v for k, v in os.environ.items() if k != "TWIN_AUTO"} | ({"TWIN_AUTO": auto} if auto else {})

                def run(pub):
                    with mock.patch.dict(os.environ, env, clear=True), \
                            mock.patch.object(api, "pool", mock.Mock(connection=lambda: _Conn(rows, prow, pub))), \
                            mock.patch.object(api, "station_simulated", return_value=False):
                        return api._twin_layout(st)
                want = run(None)
                self.assertNotIn("generated", want, code)
                for exc in (pg_errors.UndefinedTable("x"), pg_errors.InsufficientPrivilege("x"), pg_errors.OperationalError("x")):
                    with self.assertLogs("twin", "WARNING"):
                        self.assertEqual(run(exc), want, (code, auto, type(exc).__name__))

    def test_broken_published_falls_back_to_auto(self):
        bad = {"schema": twin_site.SCHEMA_V2, "assets": [{"id": "a", "template": "no.such"}]}
        with self.assertLogs("twin", "WARNING"):
            lay = self.layout((4, "full", bad), None, self.HAND)
        self.assertEqual((lay["generated"], lay["layout_warning"]), (True, "已发布的布局有 1 处错误，已改用自动布局"))
        lay = self.layout((4, "full", ["x"]), None, self.HAND)
        self.assertEqual((lay["generated"], lay["layout_warning"]), (True, "已发布的布局结构有误，已改用自动布局"))

    def test_published_fallback_response_is_plain_auto(self):
        """#132 Codex 第 1 轮：已发布版本各种退回（编译错误、结构有误、设备都不在本站），看板整份响应除提示外和
        「没有任何布局」时逐字段相同，提示是固定文案；带标记的节点 id / 模板 / 类型 / 设备编码哪个字段都不出现。"""
        mark = "zzmark9"
        cases = {
            "编译错误": ({"schema": twin_site.SCHEMA_V2, "assets": [{"id": f"{mark}-n", "template": f"{mark}.tpl", "name": mark}]},
                     "已发布的布局有 1 处错误，已改用自动布局"),
            "结构有误": ({"version": 1, "devices": [{"id": f"{mark}-n", "type": f"{mark}-type", "device": "c1"}], "links": []},
                     "已发布的布局结构有误，已改用自动布局"),
            "设备都不在本站": ({"version": 1, "devices": [{"id": f"{mark}-n", "type": "compressor", "device": f"{mark}-dev",
                                                     "name": mark}], "links": []},
                        "已发布的布局里的设备都不在本站，已改用自动布局"),
        }
        for auto in (None, "1"):
            plain = self.layout(None, auto, None)
            for name, (doc, msg) in cases.items():
                with self.assertLogs("twin", "WARNING"):
                    lay = self.layout((4, "full", doc), auto, self.HAND)
                self.assertEqual(lay["layout_warning"], msg, (name, auto))
                self.assertNotIn(mark, json.dumps(lay, ensure_ascii=False), (name, auto))
                self.assertEqual({k: v for k, v in lay.items() if k != "layout_warning"},
                                 {k: v for k, v in plain.items() if k != "layout_warning"}, (name, auto))

    def test_published_foreign_refs_item_by_item(self):
        full = {"version": 1, "devices": [{"id": "a", "type": "compressor", "device": "c1"},
                                          {"id": "z", "type": "compressor", "device": "other-c9", "name": "别站设备"}], "links": []}
        with self.assertLogs("twin", "WARNING") as logs:
            lay = self.layout((5, "full", full))
        self.assertEqual([d["id"] for d in lay["devices"]], ["a"])
        self.assertRegex(lay["layout_warning"], r"^已发布的布局有 1 项与本站对不上")
        self.assertNotIn("别站设备", json.dumps(lay, ensure_ascii=False) + "\n".join(logs.output))
        self.assertNotIn("other-c9", json.dumps(lay, ensure_ascii=False))   # 别站设备编码：整份响应哪里都没有（#132）

    def test_all_devices_foreign_falls_back(self):
        """PR-2 Opus 第 2 轮建议 1：逐项核对后有 device_gone、且没有任何节点还关联本站设备（整份拷错）→ 当作不可用，退回自动图。"""
        wrong = {"version": 1, "devices": [{"id": "z1", "type": "compressor", "device": "other-c9", "name": "别站设备"},
                                           {"id": "v1", "type": "tank", "name": "罐"}], "links": [["z1", "v1"]]}
        for auto, want_schema in ((None, None), ("1", twin_site.SCHEMA_V2)):
            with self.assertLogs("twin", "WARNING") as logs:
                lay = self.layout(None, auto, wrong)
            self.assertEqual((lay["generated"], lay["layout_warning"]), (True, "手写布局里的设备都不在本站，已改用自动布局"))
            self.assertEqual(lay.get("schema"), want_schema)           # 开关关：老的默认图；开：通用自动底图
            self.assertEqual({d["id"] for d in lay["devices"]} >= {"c1", "c2"}, True)
            self.assertNotIn("别站设备", json.dumps(lay, ensure_ascii=False) + "\n".join(logs.output))
        # 还有一个节点关联本站设备：照旧逐项摘、不退回
        keep = copy.deepcopy(wrong)
        keep["devices"].append({"id": "k", "type": "compressor", "device": "c1"})
        with self.assertLogs("twin", "WARNING"):
            lay = self.layout(None, None, keep)
        self.assertNotIn("generated", lay)
        self.assertEqual([d["id"] for d in lay["devices"]], ["v1", "k"])
        # 带 device 的节点都没了，但罐还绑着本站测点：仍关联本站，不退回
        keep = copy.deepcopy(wrong)
        keep["devices"][1]["points"] = {"p": "m1:p_total"}
        with self.assertLogs("twin", "WARNING"):
            lay = self.layout(None, None, keep)
        self.assertEqual(([d["id"] for d in lay["devices"]], lay.get("generated")), (["v1"], None))
        # 没有 device_gone（只有虚拟节点的手写图）：不退回
        lay = self.layout(None, None, {"version": 1, "devices": [{"id": "v1", "type": "tank"}], "links": []})
        self.assertEqual(([d["id"] for d in lay["devices"]], lay["layout_warning"]), (["v1"], None))


if __name__ == "__main__":
    unittest.main()
