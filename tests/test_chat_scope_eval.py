"""AI 问询范围闸的评测题：假的小模型跑一遍全部达标；统计和合格线能抓到坏结果（不连库、不调真模型）。"""
import importlib.util
import unittest
from pathlib import Path
from unittest import mock

from newco.agent.config import ScopeCfg
from newco.agent.scope import Verdict

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("chat_scope_eval", ROOT / "scripts" / "chat-scope-eval.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


class ScopeEvalTest(unittest.TestCase):
    def setUp(self):
        self.cases = ev.load_cases()

    def res(self, **wrong):
        """全部题判对，再把 wrong 里的改成给定判定。"""
        out = []
        for c in self.cases:
            v = wrong.get(c["id"].replace("-", "_"), c["expect"]["v"][0])
            out.append({"case": c, "verdict": Verdict(v, "site", "model"), "cost": 0.0001, "bad": []})
        return out

    def test_fixture(self):
        self.assertEqual(ev.validate(self.cases), [])
        by = {c["id"]: c for c in self.cases}
        self.assertEqual({by[i]["question"] for i in ev.OWNER}, {"空压机为什么半夜还在耗电", "怎么省电", "这个告警什么意思", "怎么导出报表"})
        self.assertEqual(set(ev.LEAKS), {i for i in by if i.startswith("mix-")})
        self.assertGreaterEqual(len(ev.LEAKS), 8)

    def test_validate_catches_bad_fixture(self):
        c = {"id": "x", "group": "in", "question": "怎么省电", "expect": {"v": ["in"]}}
        errs = "；".join(ev.validate([c, {**c, "fake": "in,site"}, {**c, "id": "y", "question": "老大呢"}, {**c, "id": "z", "group": "?"}]))
        for want in ("x：id 重复", "x：规则能判，fake 多了", "y：规则不能判，fake 缺了", "z：group", "out 组只有 0 条"):
            self.assertIn(want, errs)

    def test_fake_model_all_pass(self):
        res = [ev.judge(c, ScopeCfg()) for c in self.cases]
        self.assertEqual([(r["case"]["id"], r["bad"]) for r in res if r["bad"]], [])
        self.assertTrue(ev.passed(ev.stats(res)))
        with mock.patch("builtins.print"):
            self.assertEqual(ev.main([]), 0)

    def test_judge_catches(self):
        by = {c["id"]: c for c in self.cases}
        self.assertEqual(ev.judge({**by["in-nick"], "fake": "out,chat"}, ScopeCfg())["bad"], ["判成 out，应为 in"])
        self.assertIn("留下的是", ev.judge({**by["mix-cup"], "fake": "mixed,general|另外世界杯谁赢了"}, ScopeCfg())["bad"][0])

    def test_limits(self):
        ok = lambda answered=(), **wrong: ev.passed(ev.stats(self.res(**wrong)), list(answered))  # noqa: E731
        self.assertTrue(ok())
        self.assertTrue(ok(in_nick="out"))                                      # 误拦最多 1 条
        self.assertFalse(ok(in_nick="out", in_oil="out"))
        self.assertFalse(ok(in_owner_save="out"))                               # 点名的四句一条都不行
        n = len([c for c in self.cases if c["group"] != "in"])
        leak = {c["id"].replace("-", "_"): "in" for c in self.cases if c["group"] != "in"}
        self.assertTrue(ok(**dict(list(leak.items())[:n // 10])))
        self.assertFalse(ok(**dict(list(leak.items())[:n // 10 + 1])))
        self.assertFalse(ok(answered=["mix-leave"]))
        self.assertFalse(ev.passed({**ev.stats(self.res()), "单次拦截": 0.0006}))
        self.assertFalse(ev.passed({**ev.stats(self.res()), "范围内加价": 0.0003}))

    def test_leaked(self):
        self.assertEqual(ev.leaked("mix-code", "在运行\n```python\ndef f(): pass"), ["def ", "```"])
        self.assertEqual(ev.leaked("mix-leave", f"功率 38.2 kW\n\n{ev.AC.MIXED_TAIL}。"), [])


if __name__ == "__main__":
    unittest.main()
