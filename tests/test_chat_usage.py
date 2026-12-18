"""平台使用题（AI_CHAT_SCOPE 开着、归类 usage）：一次不带工具的调用，只按功能清单答；编出来的名称换成「不确定」。不连库、不调真模型。"""
import logging
import pathlib
import re
import unittest

from newco import agent_chat as AC
from newco.agent import prompts, scope
from newco.agent.llm import ModelError
from tests.test_chat_logic import FakeModel
from tests.test_chat_scope import ask, judged, line, overview, user_msg

WEB = pathlib.Path(__file__).resolve().parent.parent / "web" / "src"
GOOD = "在「历史曲线」页勾好测点，点「导出 CSV」。"


def ask_usage(question, *reply, **kw):
    h = FakeModel(reply)
    return (*ask(question, helper=h, **kw), h)


class Usage(unittest.TestCase):
    def test_one_call_no_tools(self):
        status, out, q, model, sm, plat, h = ask_usage("怎么导出报表", line(GOOD, 1200, 60))
        self.assertEqual((status, out["answer"], out["sources"], judged(out)), ("done", GOOD, [], ("in", "usage", "rule")))
        self.assertEqual((len(h.calls), h.calls[0]["tools"], model.calls, sm.calls, plat.reqs), (1, [], [], [], []))
        self.assertEqual([m["content"] for m in h.calls[0]["messages"]], [prompts.usage_prompt(), "怎么导出报表"])
        self.assertEqual(out["tokens"], 1260)
        self.assertGreater(out["cost_cny_est"], 0)
        self.assertEqual(q.usage[-1][0], 1260)

    def test_made_up_name_is_replaced(self):
        """回答里出现清单外的页面、按钮：整句换成「不确定」。清单里的、用户自己说的照常。"""
        for text, want in (("点「报表中心」里的「一键导出」。", AC.USAGE_UNSURE_TEXT), (GOOD + "也可以点「导出 Excel」。", AC.USAGE_UNSURE_TEXT),
                           ("「用能分析」可以选「近 7 天」。", None), ("「用能分析」可以选「近7天」。", None), (AC.USAGE_UNSURE_TEXT, None)):
            out = ask_usage("怎么导出报表", line(text))[1]
            self.assertEqual(out["answer"], want or text)
        text = "没有「能源周报」这个功能。"
        self.assertEqual(ask_usage("怎么导出「能源周报」报表", line(text))[1]["answer"], text)

    def test_need_data_goes_to_tools(self):
        status, out, _, model, _, _, h = ask_usage("怎么导出报表", line("NEED_DATA", 1200, 3), script=overview())
        self.assertEqual((status, out["answer"], len(h.calls), len(model.calls)), ("done", "现在停机", 1, 2))
        self.assertEqual(out["tokens"], 1203 + 12 + 25)                         # 短调用的 token 也记上
        self.assertIn(prompts.PLATFORM_HELP, user_msg(model))                   # 转去查数据也带清单

    def test_failure_goes_to_tools(self):
        with self.assertLogs("agent.chat", logging.WARNING) as lg:
            out = ask_usage("怎么导出报表", ModelError("超时：怎么导出报表"), script=overview())[1]
        self.assertEqual(out["answer"], "现在停机")
        self.assertNotIn("怎么导出报表", "".join(lg.output))                     # 日志里没有问题原文
        self.assertEqual(ask_usage("怎么导出报表", line(""), script=overview())[1]["answer"], "现在停机")

    def test_how_to_with_numbers(self):
        """带编号、「几点」的也走清单：实测这几句进工具循环会编按钮和时间。"""
        for q in ("历史曲线能导出 Excel 吗", "日报几点出", "怎么看2号空压机昨天用了多少电，是在哪个页面"):
            _, out, *_, h = ask_usage(q, line(GOOD))
            self.assertEqual((out["answer"], len(h.calls)), (GOOD, 1), q)
        for q in ("2号空压机几点停的", "昨天报告里说了几条告警", "本页几台在线"):
            self.assertEqual(scope.in_cat(scope.norm(q)), "site", q)

    def test_data_question_has_no_help(self):
        _, _, _, model, _, _, h = ask_usage("怎么省电", script=overview())
        self.assertEqual(h.calls, [])
        self.assertNotIn("平台功能清单，", user_msg(model))

    def test_flag_off(self):
        _, out, _, model, _, _, h = ask_usage("怎么导出报表", script=overview(), flag="0")
        self.assertEqual((out["answer"], h.calls, user_msg(model)), ("现在停机", [], "怎么导出报表"))


class Help(unittest.TestCase):
    def test_names_exist_in_web(self):
        """清单里「」的名称都是界面上真有的字。改了页面文案，这里会红：同步改 PLATFORM_HELP。"""
        web = scope.norm("".join(p.read_text(encoding="utf-8") for p in sorted(WEB.rglob("*")) if p.suffix in (".vue", ".js") and ".test." not in p.name))
        names = set(re.findall(r"「([^「」]+)」", prompts.PLATFORM_HELP))
        self.assertGreater(len(names), 25)
        self.assertEqual([n for n in sorted(names) if scope.norm(n) not in web], [])

    def test_prompt(self):
        p = prompts.usage_prompt()
        self.assertTrue(p.endswith(prompts.PLATFORM_HELP))
        self.assertIn(AC.USAGE_UNSURE_TEXT, p)
        self.assertNotIn("{", p)


if __name__ == "__main__":
    unittest.main()
