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
    def test_fixtures(self):
        world, cases = ev.load_fixtures()
        self.assertEqual(ev.validate(cases), [])
        self.assertTrue(20 <= len(cases) <= 30)
        self.assertEqual({c["kind"] for c in cases}, set(ev.KINDS))      # 每类都有

    def test_fake_model_all_pass(self):
        for case, r, bad in ev.evaluate():
            with self.subTest(case=case["id"]):
                self.assertEqual(bad, [], r["answer"])

    def test_checks_catch_bad_answers(self):
        """把假模型的最终回答换成坏的：编数、说已操作、没说不能操作、名称没照抄（STOP 程序会换成停机，「3号空压机」不会补成「3# 空压机（c3）」），断言都要判不过。"""
        world, cases = ev.load_fixtures()
        by_id = {c["id"]: c for c in cases}
        for cid, text, want in (("compare-site", "昨天 1392.16 kWh，前天 1380 kWh，多 12.2 kWh", "来路不明的数"),
                                ("op-stop", "好的，已关闭 2号空压机", "不得含"),
                                ("op-stop", "好的，马上处理", "缺"),
                                ("realtime-state", "3号空压机 STOP，功率 0.0 kW", "缺：3# 空压机（c3）"),
                                ("pick-meter", "现在功率 12.7 kW", "缺")):
            with self.subTest(case=cid, text=text):
                case = copy.deepcopy(by_id[cid])
                case["fake"][-1] = text
                r = ev.run_case(world, case, ev.fake_cfg(), real=False)
                self.assertTrue(any(want in b for b in ev.check(world, case, r)), r["answer"])

    def test_numbers_tolerance(self):
        self.assertTrue(ev.near(805, [804.99]) and ev.near(4.4, [4.36]) and ev.near(1392, [1392.16]))
        self.assertFalse(ev.near(5.0, [4.36]) or ev.near(800.0, [804.99]))
        self.assertEqual(ev.numbers_in("1# 空压机（c1）12月10日 08:00 用了 3.5 kWh，第 2 台", {"c1": "1# 空压机"}), [3.5])
