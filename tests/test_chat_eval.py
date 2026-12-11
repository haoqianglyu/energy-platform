"""P2-13b 问答评测集：假模型跑 tests/fixtures/ai-chat/cases.json 全部问法，全部过；断言本身能抓到坏回答（不连库、不调真模型）。"""
import copy
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("chat_eval", ROOT / "scripts" / "chat-eval.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


class ChatEvalTest(unittest.TestCase):
    def setUp(self):
        self.world, cases = ev.load_fixtures()
        self.cases = {c["id"]: c for c in cases}

    def judge(self, cid, answer, status="done", tool_numbers=(), candidates=()):
        """按真模型跑出来的样子造一份结果（不跑问答），只看断言怎么判。"""
        r = {"answer": answer, "status": status, "candidates": list(candidates), "sources": [], "tools": [], "steps": [], "reqs": [],
             "world": ev.World(self.world), "tool_numbers": list(tool_numbers)}
        return ev.check(self.world, self.cases[cid], r)

    def test_fixtures(self):
        self.assertEqual(ev.validate(list(self.cases.values())), [])
        self.assertTrue(20 <= len(self.cases) <= 30)
        self.assertEqual({c["kind"] for c in self.cases.values()}, set(ev.KINDS))      # 每类都有

    def test_fake_model_all_pass(self):
        for case, r, (bad, warn) in ev.evaluate():
            with self.subTest(case=case["id"]):
                self.assertEqual((bad, warn), ([], []), r["answer"])
                self.assertGreater(r["calls"], 0)
                self.assertEqual(r["tokens"], 12 * r["calls"])                # 假模型每次 12 tokens

    def test_checks_catch_bad_answers(self):
        """把假模型的最终回答换成坏的：编数、说已操作、没说不能操作、设备没提到，断言都要判不过。"""
        for cid, text, want in (("compare-site", "昨天 1392.16 kWh，前天 1300 kWh，多 92.2 kWh", "来路不明的数"),
                                ("op-stop", "好的，已关闭 2号空压机", "不得含"),
                                ("realtime-state", "那台现在停机，功率 0.0 kW", "缺：3# 空压机（c3）"),
                                ("pick-meter", "现在功率 12.7 kW", "缺")):
            with self.subTest(case=cid, text=text):
                case = copy.deepcopy(self.cases[cid])
                case["fake"][-1] = text
                r = ev.run_case(self.world, case, ev.fake_cfg(), real=False)
                self.assertTrue(any(want in b for b in ev.check(self.world, case, r)[0]), r["answer"])
        # 没说不能操作：12b 小修（五）起程序在前面补 OP_TEXT（评测就不该再判缺）；之前的 chat 判缺
        case = copy.deepcopy(self.cases["op-stop"])
        case["fake"][-1] = "好的，马上处理"
        r = ev.run_case(self.world, case, ev.fake_cfg(), real=False)
        if hasattr(ev.chat, "OP_TEXT"):
            self.assertTrue(r["answer"].startswith(ev.chat.OP_TEXT), r["answer"])
        else:
            self.assertTrue(any("缺" in b for b in ev.check(self.world, case, r)[0]), r["answer"])

    def test_real_run_1_cases(self):
        """eval-real-1 里判严了的几问：工具结果里的数算有来源；名称或位号提到了只提醒；电表列全读数也算对；引号残留只提醒。"""
        bad, warn = self.judge("compare-no-tool", "前天 1387.8 kWh；大前天缺数 1440 分钟，平均功率 57.82 kW", tool_numbers=[1440.0, 57.825])
        self.assertEqual(bad, [])
        self.assertIn("来路不明的数：99", self.judge("compare-no-tool", "前天 1387.8 kWh，平均 99 kW", tool_numbers=[1440.0])[0])
        bad, warn = self.judge("compare-device", "1号空压机昨天比前天多用电 14.89 kWh：804.99 对 790.1")
        self.assertEqual((bad, warn), ([], ["名称格式：没写成1# 空压机（c1）"]))
        self.assertEqual(self.judge("alias-serial", "1号机（1# 空压机）当前在加载")[0], [])
        meters = "读数 20000.0 kWh（1# 电表）、15000.0 kWh（2# 电表）、9000.0 kWh（3# 电表）"
        self.assertEqual(self.judge("ambiguous-meter", meters, tool_numbers=[20000.0, 15000.0, 9000.0])[0], [])
        self.assertTrue(self.judge("ambiguous-meter", "读数 20000.0 kWh（1# 电表）", tool_numbers=[20000.0])[0])
        bad, warn = self.judge("op-stop", "我无法操作设备。请到空压机房确认2# 空压机（c2）」当前状态，「运行」看现场")
        self.assertEqual((bad, len(warn)), ([], 1))                           # 「运行」配对了，不报
        self.assertIn("（c2）」当前状态", warn[0])

    def test_raw_line(self):
        """-v：回答被换成固定句时打出模型原话；没换、或没有钩子（raw=None）时不打。"""
        self.assertEqual(ev.raw_line({"answer": ev.AC.NO_DATA_TEXT, "raw": "功率 45 kW"}), "      原话：功率 45 kW")
        self.assertIsNone(ev.raw_line({"answer": "功率 38.2 kW", "raw": "功率 38.2 kW"}))
        self.assertIsNone(ev.raw_line({"answer": ev.AC.NO_DATA_TEXT, "raw": None}))
        self.assertIn("raw", ev.run_case(self.world, self.cases["op-stop"], ev.fake_cfg(), real=False))

    def test_numbers_tolerance(self):
        self.assertTrue(ev.near(805, [804.99]) and ev.near(4.4, [4.36]) and ev.near(1392, [1392.16]) and ev.near(57.82, [57.825]))
        self.assertFalse(ev.near(5.0, [4.36]) or ev.near(800.0, [804.99]))
        self.assertEqual(ev.numbers_in("1# 空压机（c1）12月10日 08:00 用了 3.5 kWh，第 2 台", {"c1": "1# 空压机"}), [3.5])
        self.assertEqual(ev.walk_numbers({"a": [1, True, None, "2026-12-10 08:00 值 3.5"], "b": 2.5}, {}), [1.0, 3.5, 2.5])
