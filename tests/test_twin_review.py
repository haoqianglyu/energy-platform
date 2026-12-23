"""系统猜的、还没核对的（改动层 review，规划 G3）：合并时一律当没绑；格式写坏的不让存。"""
import unittest

from newco import twin_auto, twin_site, twin_store

OV = {"schema": twin_store.OVERLAY_SCHEMA}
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

    def test_auto_binding_not_touched(self):
        """自动底图按标准测点绑上的不是猜的：review 里误写了它也不摘。"""
        D, _, base = compiled({"review": {"bind:c1.p_kw": {"src": "rule", "conf": "mid", "ref": "ai:x1"}}})
        self.assertEqual(base["bindings"]["c1"]["p_kw"], "meter-c1:p_total")
        self.assertIn("p_kw", D["c1"]["points"])

    def test_dotted_ids(self):
        self.assertEqual(twin_store.guessed({"review": {"bind:a.b.p": {}, "asset:a": {}, "bind:x": {}, 3: {}}}), [("a.b", "p")])
        self.assertEqual(twin_store.guessed({"review": ["x"]}), [])
        self.assertEqual(twin_store.guessed(None), [])

    def test_shape(self):
        ok = {"review": {"bind:v1.p": {"src": "ai", "conf": "low", "why": "x", "ref": "ai:x1"}, "asset:d1": {"src": "rule", "conf": "mid"}, "pipe:p9": {"src": "rule", "conf": "chosen"}},
              "starter": {"template": "air", "params": {"wet": True}}}
        self.assertEqual(twin_store.review_issues(ok), [])
        self.assertEqual(twin_store.review_issues({}), [])
        for bad in ({"review": []}, {"review": {"x": {"src": "rule", "conf": "mid"}}}, {"review": {"bind:v1.p": {"src": "rule", "conf": "mid"}}}, {"review": {"bind:v1.p": {"src": "rule", "conf": "mid", "ref": "没有冒号"}}},
                    {"review": {"asset:d": {"src": "人", "conf": "mid"}}}, {"review": {"asset:d": {"src": "rule", "conf": "mid", "why": "长" * 201}}}, {"review": {"asset:d": {"src": "rule", "conf": "mid", "ref": "a:b"}}},
                    {"review": {f"asset:d{i}": {"src": "rule", "conf": "mid"} for i in range(501)}}, {"starter": "air"}, {"starter": {"params": {}}}):
            self.assertEqual(len(twin_store.review_issues(bad)), 1, str(bad)[:80])


if __name__ == "__main__":
    unittest.main()
