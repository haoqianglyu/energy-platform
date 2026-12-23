"""系统猜的、还没核对的（改动层 review，规划 G3）：合并时一律当没绑；格式写坏的不让存。"""
import json
import unittest

from newco import twin, twin_auto, twin_site, twin_store

OV = {"schema": twin_store.OVERLAY_SCHEMA}
G = {"src": "rule", "conf": "mid", "why": "按名称猜的", "ref": "ai:x1"}
DEVS = [{"code": "c1", "name": "1# 空压机", "device_type": "compressor"}, {"code": "meter-c1", "name": "电表", "device_type": "power_meter", "measures": "c1"},
        {"code": "ai", "name": "采集模块", "device_type": "ai_module"}]


def compiled(ov, points=("meter-c1:p_total", "ai:x1")):
    base = twin_auto.generate("zz", DEVS, points, "air_compressor")
    doc, issues = twin_store.apply(base, {**OV, **ov})
    return {d["id"]: d for d in twin_site.compile_site(doc)["devices"]}, issues, base


class Review(unittest.TestCase):
    def test_guess_never_reaches_layout(self):
        g = {"src": "rule", "conf": "mid", "why": "按名称猜的", "ref": "ai:x1"}
        D, issues, _ = compiled({"review": {"bind:v1.p": g}, "starter": {"template": "air", "params": {}}})
        self.assertEqual((D["v1"].get("points") or {}, issues), ({}, []))
        # 直接写进 bindings、只打了标记的也不生效（手写 / 导入的改动层）
        D, _, _ = compiled({"review": {"bind:v1.p": g}, "bindings": {"v1": {"p": "ai:x1"}}})
        self.assertEqual(D["v1"].get("points") or {}, {})
        # 核对过的（review 里没有了）照常
        D, _, _ = compiled({"bindings": {"v1": {"p": "ai:x1"}}})
        self.assertIn("p", D["v1"]["points"])

    def test_auto_binding_marked_is_unbound(self):
        """自动底图绑上的，只要还打着待核对的标记，客户那边同样按没接数据。"""
        D, _, base = compiled({"review": {"bind:c1.p_kw": {"src": "rule", "conf": "mid", "ref": "ai:x1"}}})
        self.assertEqual(base["bindings"]["c1"]["p_kw"], "meter-c1:p_total")
        self.assertNotIn("p_kw", D["c1"].get("points") or {})

    def test_odd_keys_still_match(self):
        """大小写写岔、图元编号和测点名里带点：照样认得出。"""
        for aid, key, mark in (("v1", "p", "bind:v1.P"), ("v1", "p", "bind:V1.p"), ("ai", "x.a", "bind:ai.x.a"), ("ai", "x ", "bind:ai.x")):
            D, _, _ = compiled({"review": {mark: G}, "bindings": {aid: {key: "ai:x1"}}})
            self.assertEqual(D[aid].get("points") or {}, {}, mark)
        self.assertEqual(twin_store.guessed({"review": {"bind:a.b.p": {}, "asset:a": {}, 3: {}}}), {"a.b.p"})
        self.assertEqual((twin_store.guessed({"review": ["x"]}), twin_store.guessed(None)), (set(), set()))

    def test_whole_documents(self):
        """整份文档、自带底图、旧格式里带着标记的：绑定不生效，标记、理由、向导答案不进布局。"""
        full = {"schema": "newco.twin.site/2", "station": "zz", "assets": [{"id": "v1", "template": "tank.vertical", "name": "湿罐"}], "bindings": {"v1": {"p": "ai:x1"}},
                "topology": {"pipes": []}, "views": {"2d": {"nodes": {"v1": [100, 100]}}}, "review": {"bind:v1.p": G}, "starter": {"template": "air", "params": {}}}
        old = {"version": 1, "station": "zz", "devices": [{"id": "v1", "type": "tank", "points": {"p": "ai:x1"}}], "links": [], "review": {"bind:v1.p": G}, "starter": {"template": "air"}}
        clean = {k: v for k, v in full.items() if k not in ("review", "starter")}
        for name, mode, content in (("full", "full", full), ("旧格式", "full", old), ("底图里带标记", "overlay", {**OV, "base": full}), ("标记在外、绑定在底图", "overlay", {**OV, "base": clean, "review": {"bind:v1.p": G}})):
            lay = twin.resolve_layout(twin_store.build({"id": 1, "mode": mode, "content": content}, dict, lambda d: d), [], {"ai:x1": "active"})
            v1 = next(d for d in lay["devices"] if d["id"] == "v1")
            self.assertEqual(v1.get("points") or {}, {}, name)
            self.assertNotIn("按名称猜的", json.dumps(lay, ensure_ascii=False), name)
            self.assertFalse({"review", "starter"} & set(lay), name)

    def test_shape(self):
        ok = {"review": {"bind:v1.p": {"src": "ai", "conf": "low", "why": "x", "ref": "ai:x1"}, "asset:d1": {"src": "rule", "conf": "mid"}, "pipe:p9": {"src": "rule", "conf": "chosen"}},
              "starter": {"template": "air", "params": {"wet": True}}}
        self.assertEqual(twin_store.review_issues(ok), [])
        self.assertEqual(twin_store.review_issues({}), [])
        for bad in ({"review": []}, {"review": {"x": {"src": "rule", "conf": "mid"}}}, {"review": {"bind:v1.p": {"src": "rule", "conf": "mid"}}}, {"review": {"bind:v1": G}}, {"review": {"bind:v1.p\u200b": G}}, {"review": {"bind:v1.p": {"src": "rule", "conf": "mid", "ref": "没有冒号"}}},
                    {"review": {"asset:d": {"src": "人", "conf": "mid"}}}, {"review": {"asset:d": {"src": "rule", "conf": "mid", "why": "长" * 201}}}, {"review": {"asset:d": {"src": "rule", "conf": "mid", "ref": "a:b"}}},
                    {"review": {f"asset:d{i}": {"src": "rule", "conf": "mid"} for i in range(501)}}, {"starter": "air"}, {"starter": {"params": {}}}):
            self.assertEqual(len(twin_store.review_issues(bad)), 1, str(bad)[:80])


if __name__ == "__main__":
    unittest.main()
