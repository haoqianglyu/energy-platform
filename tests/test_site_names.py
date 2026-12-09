"""站码 → 项目名（newco/site_names.py，规划条目 22）：纯函数，不需要库、网络、模型。项目名全是虚构的。"""
import copy
import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from newco.site_names import display_name, localize_payload, replace_codes

CODE, NAME = "st-7k2m9q4d", "滨江二号空压站"
N = {CODE: NAME}


class ReplaceCodesTest(unittest.TestCase):
    def test_prose_replaced(self):
        """钉：正文里称呼站点的站码换成项目名（中文紧挨着、括号里、句末都算）。去掉替换 → 站码原样留在结论里。"""
        self.assertEqual(replace_codes(f"站点{CODE}整体正常（{CODE}），无需处理 {CODE}。", N),
                         f"站点{NAME}整体正常（{NAME}），无需处理 {NAME}。")
        self.assertEqual(replace_codes(f"# {CODE} 日报 2026-11-13", N), f"# {NAME} 日报 2026-11-13")

    def test_whole_word_only(self):
        """钉：只按整词换。去掉前后边界 → 网关号 gw-st-…-01、st-…-backup、Xst-… 里碰巧包含的片段被换坏。"""
        for s in (f"网关 gw-{CODE}-01 离线", f"{CODE}-backup 目录", f"x{CODE}", f"{CODE}9", f"{CODE}_old", f"A_{CODE}"):
            self.assertEqual(replace_codes(s, N), s, s)

    def test_links_and_params_untouched(self):
        """钉：链接、路径、工具参数、JSON 片段里的站码不换。去掉上下文判断 → 链接和参数被换成中文，点不开 / 对不上账。"""
        for s in (f'["{CODE}", "st-other"]', f"('{CODE}', 24)", f'get_alarms("{CODE}", hours=24)', f"get_alarms({CODE})",
                  f'{{\\"site\\": \\"{CODE}\\"}}', f"python -m newco.agent patrol --site {CODE} --now", f"-s {CODE}",
                  f"site = {CODE}", f"site: {CODE}", f"site:{CODE}", f"[日报]({CODE})", f'"site":        "{CODE}"',
                  f"`{CODE}`", f"'{CODE}'", f'"{CODE}"', f'{CODE}"', f'"{CODE}, st-other"',
                  f"--station-code-for-patrol   {CODE} --now"):
            self.assertEqual(replace_codes(s, N), s, s)                  # 自审列的 8 类「给机器读的写法」，逐类一条
        for s in (f"见 https://example.invalid/sites/{CODE}/ai/daily", f"/history?station_id={CODE}&range=24h",
                  f'调用 get_alarms(site="{CODE}")', f"site='{CODE}'", f"调用 get_alarms(site=({CODE}))", f"site = ({CODE})", f'{{"site": "{CODE}", "hours": 24}}', f'"site":"{CODE}"',
                  f"主题 newco/t-demo/{CODE}/gw-01/telemetry", f"{CODE}.example.invalid", f"{CODE}:8080", f"备份 {CODE}/2026"):
            self.assertEqual(replace_codes(s, N), s, s)
        # 称呼站点的写法照常换：中文引号、中文冒号、中文后面的 ASCII 冒号、列表项、括号
        for s, want in ((f"「{CODE}」正常", f"「{NAME}」正常"), (f"“{CODE}”正常", f"“{NAME}”正常"), (f"站点：{CODE}", f"站点：{NAME}"),
                        (f"站点: {CODE}", f"站点: {NAME}"), (f"站点:{CODE}", f"站点:{NAME}"), (f"- {CODE} 正常", f"- {NAME} 正常"),
                        (f"10:05 {CODE} 正常", f"10:05 {NAME} 正常"), (f"({CODE})", f"({NAME})")):
            self.assertEqual(replace_codes(s, N), want, s)
        # 同一句里：链接文字换，链接地址不换
        self.assertEqual(replace_codes(f"[{CODE}](https://example.invalid/sites/{CODE})", N),
                         f"[{NAME}](https://example.invalid/sites/{CODE})")

    def test_unquoted_params_in_brackets_untouched(self):
        """钉（#88 评审留下的）：不带引号的参数写法不换——= 或标识符后面的半角括号（中间有空格、套几层、方括号、花括号），
        以及同一个括号里排在后面的站码。原则是宁可漏换，不要多换。
        把 _NOT_PROSE 的括号规则改回只认「=(」和「标识符(」→ 前一组红；把往前看的字数改回 48 → 长列表那条红。"""
        for s in (f"site=( {CODE})", f"site=(({CODE}))", f"site=[{CODE}]", f"site={{{CODE}}}", f"sites=(st-zz, {CODE})",
                  f"site = [ {CODE} ]", f"sites=[st-zz,{CODE}]", f'sites=("st-zz", {CODE})', f"sites={{st-zz, st-yy, {CODE}}}",
                  f"get_alarms( {CODE} )", f"get_alarms(st-zz, {CODE})", f"get_alarms(({CODE}))", f"sites[{CODE}]",
                  "sites=(" + ", ".join(f"st-zz-{i:02d}" for i in range(12)) + f", {CODE})"):
            self.assertEqual(replace_codes(s, N), s, s)
        # 不能误伤：全角括号、正常句子里的半角括号、括号已经关上之后、中文后面的括号
        for s, want in ((f"共两个站（st-zz, {CODE}）", f"共两个站（st-zz, {NAME}）"), (f"压力=0.7（{CODE} 实测）", f"压力=0.7（{NAME} 实测）"),
                        (f"（{CODE}）整体正常", f"（{NAME}）整体正常"), (f"站点({CODE})正常", f"站点({NAME})正常"),
                        (f"[{CODE}] 正常", f"[{NAME}] 正常"), (f"启停 46 次({CODE})", f"启停 46 次({NAME})"),
                        (f"a=(1+2), {CODE} 正常", f"a=(1+2), {NAME} 正常"), (f"x=[1, 2], {CODE} 正常", f"x=[1, 2], {NAME} 正常"),
                        (f"sites=(st-zz, st-yy) 之外，{CODE} 正常", f"sites=(st-zz, st-yy) 之外，{NAME} 正常"),
                        (f"结果=正常，{CODE} 无告警", f"结果=正常，{NAME} 无告警"), (f"（见 A, B, {CODE}）", f"（见 A, B, {NAME}）")):
            self.assertEqual(replace_codes(s, N), want, s)

    def test_only_listed_sites(self):
        """钉：只换表里给的站（本站），别的站码不动；给了多个站就各换各的、长码优先。去掉「只换表里的」→ 会按猜的名字乱换。"""
        self.assertEqual(replace_codes(f"{CODE} 和 st-other-01 都正常", N), f"{NAME} 和 st-other-01 都正常")
        two = {"st-ab": "甲站", "st-ab-02": "乙站"}
        self.assertEqual(replace_codes("st-ab 与 st-ab-02", two), "甲站 与 乙站")

    def test_empty_name_falls_back_to_code(self):
        """钉：项目名为空 / 全是空白 / 没给表 → 文字原样（退回站码），不会把站码换成空串。"""
        s = f"{CODE} 整体正常"
        for names in ({CODE: ""}, {CODE: None}, {CODE: "  \n "}, {}, None, {CODE: CODE}):
            self.assertEqual(replace_codes(s, names), s, names)
        self.assertEqual(display_name(CODE, " \n"), CODE)
        self.assertEqual(display_name(CODE, " 滨江\n二号  空压站 "), "滨江 二号 空压站")   # 换行、连续空白压成一个空格

    def test_name_capped_at_80_chars(self):
        """钉：项目名最长取 80 字（它会进任务说明和标题）。去掉 [:NAME_MAX] → 红。"""
        long = "甲" * 81
        self.assertEqual(display_name(CODE, long), "甲" * 80)
        self.assertEqual(replace_codes(f"{CODE} 正常", {CODE: long}), "甲" * 80 + " 正常")

    def test_special_chars_in_name(self):
        """钉：项目名原样填进去，不当正则 / 替换串解释。改成 re.sub(pattern, name, …) → 名字里的 \\1、\\g<0> 会报错或被吃掉。"""
        for name in (r"一号\1站", r"\g<0>站", "A*B|C (测试) [x] #1 $0 ^.+?", "**加粗** `code` _站_ | 表格", "50% & <b>"):
            self.assertEqual(replace_codes(f"今天 {CODE} 正常", {CODE: name}), f"今天 {name} 正常", name)
        # 站码本身带正则元字符也按字面匹配
        self.assertEqual(replace_codes("st.x1 正常，stax1 不动", {"st.x1": "丙站"}), "丙站 正常，stax1 不动")

    def test_name_containing_code_not_rereplaced(self):
        """钉：项目名里本身带站码时不换（生成时换一遍、读接口再换一遍，否则越换越长）；正常名字换两遍结果不变。"""
        odd = {CODE: f"{CODE} 实验台"}
        self.assertEqual(replace_codes(f"{CODE} 正常", odd), f"{CODE} 正常")
        once = replace_codes(f"{CODE} 正常", N)
        self.assertEqual(replace_codes(once, N), once)

    def test_non_text_passthrough(self):
        """钉：None / 数字 / 空串原样返回，不抛异常（旧记录的字段可能缺）。"""
        for v in (None, "", 0, 3.5, ["x"]):
            self.assertEqual(replace_codes(v, N), v)


class LocalizePayloadTest(unittest.TestCase):
    OLD = {"site": CODE, "kind": "daily_report", "date": "2026-11-13", "summary": f"{CODE} 当日启停 46 次。", "error": None,
           "markdown": f"# {CODE} 日报 2026-11-13\n\n## 结论\n\n{CODE} 当日启停 46 次。\n",
           "findings": [{"key": "leak", "title": f"{CODE} 夜间漏气", "level": "待改进", "cause": f"{CODE} 保压段掉压",
                         "suggestion": f"查 {CODE} 的接头", "evidence": [{"label": "泄漏", "value": 0.316, "path": CODE}]}],
           "timeline": [{"time": "10:05", "event": f"AI 巡检首次发现：{CODE} 夜间漏气（待改进）", "kind": "patrol"}],
           "basis": [{"tool": "get_history", "label": f"补查 {CODE}", "range": f"{CODE} – 现在", "ok": False,
                      "note": f"{CODE} 共 3 条", "error": f"补查只能查本站 {CODE}，拒绝 site='{CODE}'"}],
           "alarm_review": [{"rule": "网关离线", "title": "网关离线", "count": 1, "severity": "严重", "total_duration_s": 952}],
           "kpis": [{"key": "starts", "label": "启停次数", "value": 46, "unit": "次", "sub": CODE}]}

    def test_text_fields_replaced_structured_kept(self):
        """钉：旧记录里给人看的文字字段全部换成项目名（含依据行的 label / range / note / error），结构化字段
        （site、evidence、kpis、alarm_review、key）不动，入参不被改（= 不回改库）。
        去掉任一字段的替换 → 对应断言红；把 site 也换掉 → 前端按站码定位会坏。"""
        src = copy.deepcopy(self.OLD)
        out = localize_payload(src, N)
        self.assertEqual(src, self.OLD)                                   # 入参没被改
        self.assertEqual(out["site"], CODE)
        self.assertEqual(out["summary"], f"{NAME} 当日启停 46 次。")
        self.assertTrue(out["markdown"].startswith(f"# {NAME} 日报 2026-11-13\n"))
        self.assertNotIn(CODE, out["markdown"])
        f = out["findings"][0]
        self.assertEqual((f["title"], f["cause"], f["suggestion"]), (f"{NAME} 夜间漏气", f"{NAME} 保压段掉压", f"查 {NAME} 的接头"))
        self.assertEqual(f["evidence"], self.OLD["findings"][0]["evidence"])
        self.assertEqual(out["timeline"][0]["event"], f"AI 巡检首次发现：{NAME} 夜间漏气（待改进）")
        b = out["basis"][0]
        self.assertEqual(b["error"], f"补查只能查本站 {NAME}，拒绝 site='{CODE}'")   # 引号里的参数值不换
        self.assertEqual((b["label"], b["range"], b["note"], b["tool"]), (f"补查 {NAME}", f"{NAME} – 现在", f"{NAME} 共 3 条", "get_history"))
        self.assertEqual(out["alarm_review"], self.OLD["alarm_review"])
        self.assertEqual(out["kpis"], self.OLD["kpis"])
        self.assertIsNone(out["error"])

    def test_missing_or_odd_fields(self):
        """钉：巡检记录没有 markdown / timeline，占位行 findings 为空，字段类型不对时也不抛异常。"""
        self.assertEqual(localize_payload({"site": CODE, "summary": "巡检进行中", "findings": []}, N),
                         {"site": CODE, "summary": "巡检进行中", "findings": []})
        odd = {"summary": 3, "findings": "x", "timeline": [None, "y"], "basis": None}
        self.assertEqual(localize_payload(odd, N), odd)

    def test_api_row_replaces_on_read(self):
        """钉：AI 读接口的一行（_row）带上本站后，summary / error / markdown 里的站码在返回前换成项目名，site 仍是站码；
        不带站（内部调用）时原样。去掉 _row 里的 localize_payload → 旧日报在页面和导出里仍显示站码。"""
        import newco.api  # noqa: F401  先导入 api（api_ai 挂在它上面）
        from newco.api_ai import _row
        t = datetime(2026, 11, 14, 7, 0, tzinfo=timezone.utc)
        r = (812, "daily_report", "schedule", t, t, t, "failed", copy.deepcopy(self.OLD), 1200, 0.0011, "fake", 12.5,
             f"站点 {CODE} 的启停分析超时")
        tz = ZoneInfo("Asia/Shanghai")
        out = _row(r, tz, {"code": CODE, "name": NAME})
        self.assertEqual((out["site"], out["id"], out["status"]), (CODE, 812, "failed"))
        self.assertEqual(out["summary"], f"{NAME} 当日启停 46 次。")
        self.assertEqual(out["error"], f"站点 {NAME} 的启停分析超时")
        self.assertNotIn(CODE, out["markdown"])
        self.assertEqual(_row(r, tz)["summary"], self.OLD["summary"])
        self.assertEqual(_row(r, tz, {"code": CODE, "name": ""})["summary"], self.OLD["summary"])   # 没有项目名 → 退回站码


if __name__ == "__main__":
    unittest.main()
