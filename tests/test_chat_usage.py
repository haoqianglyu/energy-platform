"""平台使用题（AI_CHAT_SCOPE 开着、归类 usage）：一次不带工具的调用，只按功能清单答；编出来的名称换成「不确定」。不连库、不调真模型。"""
import logging
import pathlib
import re
import unittest
from unittest import mock

from newco import agent_chat as AC
from newco.agent import chat, prompts, scope
from newco.agent.config import load
from newco.agent.insight import cost_cny
from newco.agent.llm import ModelError, ModelReply
from tests.test_chat_logic import OTHER_NAME, FakeModel, cfg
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

    def test_other_brackets_are_checked(self):
        for text in ("点【报表中心】里的【一键导出】。", "点『一键导出』。", "点**一键导出**。", "点“一键导出”按钮。", '点"一键导出" 按钮。'):
            self.assertEqual(ask_usage("怎么导出报表", line(text))[1]["answer"], AC.USAGE_UNSURE_TEXT, text)
        for ok in ("点**导出 CSV**，时间选“昨日”。", GOOD + "\n**注意**：CSV 可以用 Excel 打开。", GOOD + f"短信通知：{AC.USAGE_UNSURE_TEXT}。"):
            self.assertEqual(ask_usage("怎么导出报表", line(ok))[1]["answer"], ok)

    def test_other_site_is_masked(self):
        out = ask_usage(f"{OTHER_NAME}的报表怎么导出", line(f"{OTHER_NAME}的曲线在「历史曲线」页点「导出 CSV」。"))[1]
        self.assertNotIn(OTHER_NAME, out["answer"])

    def test_mixed_has_tail(self):
        for small in ("mixed,write|怎么导出报表", "mixed,write|抄错的一段"):
            _, out, *_, h = ask_usage("怎么导出报表，顺便给我写首诗", line(GOOD), small=[line(small)])
            self.assertEqual((len(h.calls), out["answer"].count(AC.MIXED_TAIL)), (1, 1))

    def test_cap_after_small_model(self):
        _, out, *_, h = ask_usage("怎么导出报表，顺便给我写首诗", line(GOOD), small=[line("mixed,write|怎么导出报表")], spent=AC.DAILY_CAP_CNY - 0.00001)
        self.assertEqual((out["answer"], h.calls), (AC.REFUSED_TEXT, []))

    def test_data_question_with_page_word_gets_help(self):
        _, _, _, model, _, _, h = ask_usage("告警页面上2号空压机有几条", script=overview())
        self.assertEqual(h.calls, [])
        self.assertIn(prompts.PLATFORM_HELP, user_msg(model))

    def test_operation_request_keeps_its_answer(self):
        for q in ("可以帮我把干燥机打开吗", "能不能帮我打开冷却塔", "在页面帮我打开冷却塔", "帮我把空压机关掉，按钮在哪", "能不能在页面上帮我停掉空压机"):
            _, out, *_, h = ask_usage(q, script=overview())
            self.assertEqual(h.calls, [], q)
            self.assertIn("不能远程操作", out["answer"])

    def test_open_a_page_is_not_an_operation(self):
        for q in ("能不能帮我打开历史曲线页面", "麻烦打开一下告警页面"):
            _, out, *_, h = ask_usage(q, line(GOOD))
            self.assertEqual((out["answer"], len(h.calls)), (GOOD, 1), q)

    def test_previous_question_and_price(self):
        _, out, *_, h = ask_usage("在哪个页面", line(GOOD, 1_000_000, 0), prev="怎么导出报表", small=[line("in,usage", 0, 0)])
        self.assertIn("上一问：怎么导出报表", h.calls[0]["messages"][1]["content"])
        self.assertEqual(out["cost_cny_est"], round(cost_cny({"prompt_tokens": 1_000_000, "completion_tokens": 0}, cfg().insight), 5))

    def test_helper_config(self):
        a = chat.Answerer(load())
        with mock.patch("newco.agent.llm.OpenAICompatModel") as m:
            a.helper()
        c = m.call_args.args[0]
        self.assertEqual((c.model, c.max_tokens, c.max_retries), (a.cfg.model.model, AC.USAGE_MAX_TOKENS, 0))

    def test_unsure_with_numbers_goes_to_tools(self):
        """带编号、「多少」又要导出的：模型答不确定就再去查一遍数据。"""
        for text in (AC.USAGE_UNSURE_TEXT, "点「一键导出」。"):
            _, out, *_, h = ask_usage("3号空压机昨天用电多少导出一下", line(text), script=overview())
            self.assertEqual((out["answer"], len(h.calls)), ("现在停机", 1))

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
        cut = ModelReply(content="在「历史曲线」页", finish_reason="length", usage={"prompt_tokens": 1, "completion_tokens": 500, "total_tokens": 501})
        for r in (line(""), line("need_data"), line("NEED DATA"), cut):
            self.assertEqual(ask_usage("怎么导出报表", r, script=overview())[1]["answer"], "现在停机")

    def test_how_to_with_numbers(self):
        """带编号、「几点」的也走清单：实测这几句进工具循环会编按钮和时间。"""
        for q in ("历史曲线能导出 Excel 吗", "日报几点出", "怎么看2号空压机昨天用了多少电，是在哪个页面", "怎么看历史曲线", "日报在哪看", "在哪看告警", "怎么确认告警", "怎么确认2号的告警",
                  "告警怎么确认", "怎么确认这条告警", "怎么把告警确认掉", "曲线怎么看", "电费在哪看", "怎么看历史数据", "哪里能看到压力曲线"):
            _, out, *_, h = ask_usage(q, line(GOOD))
            self.assertEqual((out["answer"], len(h.calls)), (GOOD, 1), q)
        for q in ("昨天的日报几点的告警最多", "日报几点的压力最低", "怎么看待这个告警", "怎么看电费这么高", "曲线怎么看着不对", "告警怎么看待", "怎么确认干燥机坏了", "怎么确认空压机漏气", "怎么看空压机效率高不高", "哪里用电最多，看一下", "哪里漏气了帮我看看", "2号空压机几点停的", "昨天报告里说了几条告警", "本页几台在线"):
            self.assertEqual(scope.in_cat(scope.norm(q)), "site", q)

    def test_data_question_has_no_help(self):
        _, _, _, model, _, _, h = ask_usage("怎么省电", script=overview())
        self.assertEqual(h.calls, [])
        self.assertNotIn("平台功能清单，", user_msg(model))

    def test_flag_off(self):
        _, out, _, model, _, _, h = ask_usage("怎么导出报表", script=overview(), flag="0")
        self.assertEqual((out["answer"], h.calls, user_msg(model)), ("现在停机", [], "怎么导出报表"))


class Help(unittest.TestCase):
    def test_names_at_their_place(self):
        """清单里每个「」名称都登记了出处，在那个源文件里（去掉注释）真是界面上的一段字。改菜单、按钮的名字，这里会红：同步改 PLATFORM_HELP。"""
        places = {
            "nav.js": ["总览", "实时监控", "历史曲线", "告警", "用能分析", "诊断报告", "节能对比"],
            "admin/nav.js": ["告警中心", "维护窗口", "用户与权限", "设备台账", "网关状态", "操作日志"],
            "views/Overview.vue": ["导出日报", "诊断报告"], "components/ai/AiBar.vue": ["结论与依据"], "components/twin/ProcessCard.vue": ["3D 孪生", "展示模式"],
            "views/Realtime.vue": ["只看异常", "历史曲线"], "views/History.vue": ["导出 CSV", "分栏", "叠加双轴"], "views/Report.vue": ["导出 PDF"],
            "views/Alarms.vue": ["当前", "未确认", "历史", "全部"], "components/kd/AlarmTable.vue": ["确认"], "components/MobileTabbar.vue": ["更多"], "admin/views/Logs.vue": ["导出 CSV"],
            "components/UserMenu.vue": ["管理平台", "谁能看我的数据", "修改密码", "退出登录"], "components/AppHeader.vue": ["管理平台", "谁能看我的数据", "修改密码", "退出登录"]}
        for p, names in places.items():
            s = re.sub(r"<!--.*?-->|/\*.*?\*/|(?m:(?:^|\s)//[^\n]*$)", "", (WEB / p).read_text(encoding="utf-8"), flags=re.S)
            for n in names:
                with self.subTest(p=p, n=n):
                    self.assertRegex(s, rf"title: '{n}'" if p.endswith("nav.js") else rf"[>'\"}}\s]{n}(?:[\s↗]*[<'\"{{]|\s*$)")
        self.assertEqual(set(re.findall(r"「([^「」]+)」", prompts.PLATFORM_HELP)) - {n for ns in places.values() for n in ns}, set(), "清单里新写的名称要登记出处")

    def test_prompt(self):
        p = prompts.usage_prompt()
        self.assertTrue(p.endswith(prompts.PLATFORM_HELP))
        self.assertIn(AC.USAGE_UNSURE_TEXT, p)
        self.assertNotIn("{", p)


if __name__ == "__main__":
    unittest.main()
