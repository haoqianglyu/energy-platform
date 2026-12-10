"""日报文案小修（运维核对 12-10 实验台日报发现的 6 处）+ 第 1 轮评审 + 产品决策 A1 / B1。
时长 / 单位统一由 fmt_qty 写成人话（只换 KEY_META 登记过的时长字段）、告警规则一律写中文名、样本数不带测点单位、
节省量太小只写「可忽略（年省不足 10 元）」、跨进当天的状态类告警按真实恢复时刻写进「当天经过」、
一次性事件只在发生当天计数 / 进回顾 / 喂给 AI、不算进行中。
假数据，不连网络、数据库，模型调用 0 次。数值取自那份日报的形状，站名、编号都是编的。"""
import json
import math
import pathlib
import unittest
from unittest import mock
from datetime import date, datetime, timedelta, timezone

import yaml

from newco.agent import insight, saving_rule
from newco.agent.insight import Call, Fact, facts_for, fill_placeholders, fmt_qty, materialize, render_markdown
from newco.agent.llm import ModelReply, ToolCall
from newco.agent.tools import compressor, timeutil as tu
from newco.alarm_names import EVENT_RULES, RULE_NAME
from newco.diag_task import EXTERNAL_RULES, RULE_MODULE
from tests import test_insight as ti   # 只借假模型和假工具

DAY = date(2026, 12, 9)
CST = timezone(timedelta(hours=8))
T0, T1 = datetime(2026, 12, 9, tzinfo=CST), datetime(2026, 12, 10, tzinfo=CST)


def fact(fid, value, unit, label, path):
    return Fact(fid, "get_history", "罐压曲线 · 12-09 00:00–24:00", path, value, unit, label)


def payload(**kw):
    return {"date": "2026-12-09", "range": "12-09 00:00–24:00", "summary": "s", **kw}


def alarm(rule_id, title, start, end=None, sev="警告", active=None, **kw):
    return {"rule_id": rule_id, "rule": RULE_NAME.get(rule_id, rule_id), "title": title, "severity": sev, "start": start, "end": end,
            "active": end is None if active is None else active, "duration_s": 60, "object_key": f"网关/gw-1/{title}",
            "gateway": "gw-1", "acked": False, **kw}


class DurationWordingTest(unittest.TestCase):
    """第 1、2 条：「86400 s 秒」「1440.0 min 分钟」「0.0 min 分钟」；评审：只换登记过的时长字段、边界统一。"""

    def test_fmt_qty(self):
        inf, nan = float("inf"), float("nan")
        cases = [((86400, "s", "duration_s"), "约 1 天"), ((45, "s", "duration_s"), "45 秒"),
                 ((1440.0, "min", "missing_data_min"), "约 1 天"), ((0.0, "min", "run_time_min"), "0 分钟"),
                 ((12.5, "min", "run_time_min"), "12.5 分钟"), ((90, "min", "run_time_min"), "1 小时 30 分钟"),
                 ((1 / 3, "h", "covered_h"), "20 分钟"), ((30, "h", "covered_h"), "约 1 天 6 小时"),
                 ((95, "s", "total_duration_s"), "1 分钟 35 秒"), ((59.96, "min", "run_time_min"), "1 小时"),
                 ((59.94, "min", "run_time_min"), "59.9 分钟"),
                 # 没登记的（速率、按后缀猜的）不换
                 ((30.0, "h", "starts_per_h"), "30.0 h"), ((86400, "s", None), "86400 s"), ((2.5, "min", "dpdt_mpa_per_min"), "2.5 min"),
                 # 边界：没有值 / 不是有限数 / 负时长 → 「—」；长小数收到 4 位有效数字
                 ((None, "s", "duration_s"), "—"), ((None, "MPa"), "—"), ((inf, "s", "duration_s"), "—"), ((nan, "MPa"), "—"),
                 ((-5, "min", "run_time_min"), "—"), ((-5, "s", "duration_s"), "—"), ((-0.1, "MPa"), "-0.1 MPa"),
                 ((1 / 3, "MPa"), "0.3333 MPa"), ((0.1 + 0.2, "%"), "0.3%"), ((0.8, "MPa"), "0.8 MPa"), ((3.0, "%"), "3.0%"),
                 ((1, ""), "1"), (([0.1, 0.2], "kWh/年"), "0.1–0.2 kWh/年"), (([1, None], "kWh"), "—")]
        self.assertEqual([fmt_qty(*a) for a, _ in cases], [b for _, b in cases])

    def test_minute_placeholder_unit_not_doubled(self):
        """模型写「{F40} 分钟」「{F21} 分钟运行」：登记过的分钟字段换成人话，多写的「分钟 / min」吞掉，且不算未核实。"""
        facts = [fact("F40", 1440.0, "min", "缺数时长", "series[lab:p_tank].missing_data_min"),
                 fact("F21", 0.0, "min", "运行时长", "run_time_min")]
        by = {f.id: f for f in facts}
        self.assertEqual(fill_placeholders("缺失时长 {F40} 分钟，{F21} 分钟运行；{F21}min。", by, {}, []),
                         "缺失时长 约 1 天，0 分钟运行；0 分钟。")
        summary, _, checks = materialize({"summary": "缺失 {F40} 分钟，运行 {F21} 分钟。", "findings": []}, facts, [], [])
        self.assertEqual((summary, checks["unverified_numbers"]), ("缺失 约 1 天，运行 0 分钟。", {}))

    def test_rate_placeholder_not_turned_into_duration(self):
        f = fact("F3", 30.0, "h", "starts_per_h", "starts_per_h")
        self.assertEqual(fill_placeholders("每小时 {F3}", {"F3": f}, {}, []), "每小时 30.0 h")
        self.assertEqual(fill_placeholders("{F3} 小时内", {"F3": f}, {}, []), "30.0 h 小时内")   # 不是时长：后面的字不当多写的单位吞掉

    def test_exempt_fragment_only_whole(self):
        """评审建议 1：「0 分钟」是代码填的，但不能从模型自己写的「30 分钟」里抠掉一截（否则 3 碰上已知值 3.0 就漏核）。"""
        facts = [fact("F1", 0.0, "min", "运行时长", "run_time_min"), fact("F2", 3.0, "%", "x", "x_pct")]
        _, _, checks = materialize({"summary": "运行 {F1}，停机超过 30 分钟。", "findings": []}, facts, [], [])
        self.assertEqual(checks["unverified_numbers"].get("summary"), ["30 分钟"])

    def test_markdown_and_payload_text_same(self):
        """依据、告警回顾：markdown 和 payload 的 text / duration_text（网页显示）同一写法；一次性事件写「一次性事件」。"""
        facts = [Fact("F14", "get_alarms", "告警记录", "items[网关离线|gw-1|2026-12-03T05:48:03].duration_s", 86400, "s", "告警持续 · 网关离线"),
                 fact("F21", 0.0, "min", "运行时长", "run_time_min"), fact("F2", 0.8, "MPa", "停机 / 卸载压力", "unload_mpa")]
        _, f, _ = materialize({"summary": "s", "findings": [{"key": "a", "title": "t", "level": "提示",
                                                              "evidence": [{"fact": "F14"}, {"fact": "F21"}, {"fact": "F2"}]}]},
                              facts, [], [])
        self.assertEqual([e["text"] for e in f[0]["evidence"]], ["约 1 天", "0 分钟", "0.8 MPa"])
        stats = {"total": 2, "active": 1, "span_s": 86400.0, "gateway_offline_s": 0.0, "gateway_offline_n": 0, "by_rule": [
            {"rule": "gateway_offline", "severity": "critical", "count": 1, "total_duration_s": 86400, "active": 1, "first": "x"},
            {"rule": "gateway_new_ip", "severity": "warning", "count": 1, "total_duration_s": 0, "active": 0, "first": "x"}]}
        review = insight._daily_kpis({}, DAY, stats)[1]
        self.assertEqual([r["duration_text"] for r in review], ["约 1 天", "一次性事件"])
        md = render_markdown(payload(findings=f, alarm_review=review), "实验站")
        self.assertIn("- 依据：告警持续 · 网关离线 约 1 天；运行时长 0 分钟；停机 / 卸载压力 0.8 MPa", md)
        self.assertIn("| 网关离线 | 1 | 严重 | 约 1 天 |", md)
        self.assertIn("| 网关来源 IP 变化 | 1 | 警告 | 一次性事件 |", md)
        self.assertNotIn("86400", md)
        # 旧记录（没有 text / duration_text）也按同一口径写
        old = render_markdown(payload(findings=[{"level": "提示", "title": "t", "evidence": [
            {"label": "持续", "value": 86400, "unit": "s", "path": "items[x].duration_s"}]}],
            alarm_review=[{"title": "网关离线", "rule_id": "gateway_offline", "count": 1, "severity": "严重", "total_duration_s": 86400}]), "实验站")
        self.assertIn("- 依据：持续 约 1 天", old)
        self.assertIn("| 网关离线 | 1 | 严重 | 约 1 天 |", old)

    def test_kpi_subs_readable(self):
        runs = {"energy_kwh": 0.055, "energy_running_kwh": 0.007, "idle_kw": 0.002, "starts": 0, "starts_per_h_avg": 0.0,
                "starts_per_h_max": 0, "frequent_threshold_per_h": 12, "duty_pct": 0.0, "run_time_min": 0.0, "avg_run_min": 1.5,
                "data_coverage_pct": 99.9}
        stats = {"total": 1, "active": 0, "span_s": 86400.0, "gateway_offline_s": 5400.0, "gateway_offline_n": 2, "by_rule": []}
        by = {"启停分析": Call("analyze_compressor_runs", {}, "启停分析", ok=True, result=runs)}
        k = {x["key"]: x["sub"] for x in insight._daily_kpis(by, DAY, stats)[0]}
        self.assertEqual(k["duty_pct"], "运行 0 分钟 · 平均每次 1.5 分钟")
        self.assertEqual(k["gateway_online_pct"], "离线 2 次 · 1 小时 30 分钟")


class RuleNameTest(unittest.TestCase):
    """第 3 条：告警回顾 / 依据里直接写了规则 id「gateway_new_ip」。"""

    def test_every_known_rule_has_chinese_name(self):
        rules = set(RULE_MODULE) | set(EXTERNAL_RULES) | set(EVENT_RULES)
        root = pathlib.Path(__file__).parents[1] / "config"
        for p in (root / "scenes").glob("*.yaml"):
            rules |= {r["rule"] for r in (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("alarms") or []}
        rules |= set((yaml.safe_load((root / "alarm-rules.yaml").read_text(encoding="utf-8")) or {}).get("rules") or {})
        self.assertEqual(sorted(r for r in rules if r not in RULE_NAME), [])
        self.assertEqual(RULE_NAME["gateway_new_ip"], "网关来源 IP 变化")

    def test_review_uses_chinese_name_and_title_fallback(self):
        stats = {"total": 2, "active": 0, "span_s": 86400.0, "gateway_offline_s": 0.0, "gateway_offline_n": 0, "by_rule": [
            {"rule": "gateway_new_ip", "severity": "warning", "count": 1, "total_duration_s": 0, "active": 0,
             "first": "2026-12-09T05:48:03+08:00", "sample_title": "网关来源 IP 变化"},
            {"rule": "brand_new_rule", "severity": "info", "count": 1, "total_duration_s": 60, "active": 0,
             "first": "2026-12-09T01:00:00+08:00", "sample_title": "新规则标题"}]}
        review = insight._daily_kpis({}, DAY, stats)[1]
        self.assertEqual([(r["rule"], r["title"], r["rule_id"]) for r in review],
                         [("网关来源 IP 变化", "网关来源 IP 变化", "gateway_new_ip"), ("新规则标题", "新规则标题", "brand_new_rule")])

    def test_fallback_review_keeps_rule_id(self):
        """没有库时退回明细：回顾也带 rule_id，一次性事件照样写「一次性事件」。"""
        c = Call("get_alarms", {}, "告警记录", ok=True, result={"total": 1, "items": [
            alarm("gateway_new_ip", "网关来源 IP 变化", "2026-12-09T05:48:03+08:00", active=True)]})
        review = insight._daily_kpis({"告警记录": c}, DAY, None, T0, T1)[1]
        self.assertEqual([(r["rule"], r.get("rule_id"), r["duration_text"]) for r in review],
                         [("网关来源 IP 变化", "gateway_new_ip", "一次性事件")])


class SampleCountUnitTest(unittest.TestCase):
    """第 4 条：「ai8-lab:p_tank 样本数 0 MPa」——样本数带了测点单位；出口压力那条引用 p_tank 是模型引错测点（日报任务说明约束）。"""

    def test_stats_n_is_count_not_mpa_and_names(self):
        c = Call("get_history", {}, "罐压曲线", ok=True, result={"series": [
            {"id": "lab:p_tank", "unit": "MPa", "stats": {"n": 0, "min": 0.5, "avg": 0.6}, "missing_data_min": 1440.0, "n_gaps": 1,
             "row_step_min": 60.0}]})
        got = {f.path: (f.label, f.unit) for f in facts_for(c, 1)}
        self.assertEqual(got["series[lab:p_tank].stats.n"], ("lab:p_tank 样本数", "个"))
        self.assertEqual(got["series[lab:p_tank].stats.min"][1], "MPa")
        self.assertEqual(got["series[lab:p_tank].stats.avg"][1], "MPa")
        # 和「样本数」一样带上测点（补查几个测点时分得清是哪个）
        self.assertEqual(got["series[lab:p_tank].missing_data_min"], ("lab:p_tank 缺数时长", "min"))
        self.assertEqual(got["series[lab:p_tank].n_gaps"], ("lab:p_tank 缺数段数", "段"))
        self.assertEqual(got["series[lab:p_tank].row_step_min"], ("lab:p_tank 每行时间跨度", "min"))

    def test_evidence_rule_only_in_daily_task(self):
        """测点约束只进日报的任务说明（每小时巡检没有可沿用的巡检发现），措辞里不出现「工具结果」。"""
        rule = insight.DAILY_EVIDENCE_RULE
        for words in ("证据必须是这条发现所讲的那个测点", "不要拿别的测点凑证据", "沿用巡检发现，未复核"):
            self.assertIn(words, rule, words)
        self.assertNotIn("工具结果", rule)
        self.assertNotIn("沿用巡检发现", insight.SYSTEM)
        m = ti.FakeModel(lambda msgs: {"summary": "正常。", "findings": []})
        insight.InsightRunner(ti.cfg(), ti.registry(), m, now=lambda: ti.NOW).daily_report("st-lab-01", date(2026, 11, 13))
        self.assertIn(rule, m.calls[0]["messages"][-1]["content"])
        m2 = ti.FakeModel(lambda msgs: {"summary": "正常。", "findings": []})
        insight.InsightRunner(ti.cfg(), ti.registry(), m2, now=lambda: ti.NOW).patrol("st-lab-01", ti.NOW)
        self.assertNotIn("沿用巡检发现", "".join(str(x.get("content")) for x in m2.calls[0]["messages"]))


class NegligibleSavingTest(unittest.TestCase):
    """第 5 条 + 产品决策 A1：上限严格小于、有电价只按金额否则按电量、未取整原值先判、文案「可忽略（年省不足 10 元）」、
    排在节省机会最后、网页 / markdown / JSON 同一判定。"""

    def test_threshold(self):
        neg = saving_rule.saving_negligible
        self.assertEqual((saving_rule.NEGLIGIBLE_SAVING_YUAN, saving_rule.NEGLIGIBLE_SAVING_KWH), (10, 10))
        self.assertTrue(neg([0.1, 0.1], [0.0, 0.1]))
        self.assertTrue(neg([5.9, 7.9], [4.4, 9.99]))
        self.assertFalse(neg([5.9, 7.9], [4.4, 10.0]))      # 严格小于：上限到 10 元就照常报
        self.assertFalse(neg([1, 5], [30, 50]))             # 有电价只按金额：电量再小也不算
        self.assertTrue(neg([500, 900], [3, 5]))            # 有电价只按金额：电量再大也算
        self.assertTrue(neg(9.9, None))                      # 没有电价才按电量
        self.assertFalse(neg(10, None))
        self.assertFalse(neg(None, None))
        self.assertFalse(neg([1, math.nan], None))
        self.assertEqual(saving_rule.negligible_text([0, 0.1]), "可忽略（年省不足 10 元）")
        self.assertEqual(saving_rule.negligible_text(None), "可忽略（年省不足 10 kWh）")

    def test_tool_judges_raw_value_before_rounding(self):
        """estimate_saving：年省电费原值 9.96 元（取整后 10.0）→ 用原值判，可忽略；电价高的照常。"""
        class Api:
            def get(self, path, params):
                if path == "/api/history":
                    t = tu.ms(tu.now()) - 3600_000
                    return {"bucket_s": 60, "series": [{"id": "m:p", "data": [[t + 60_000 * k, 0.6 if k % 10 else 0.014, 0.014, 0.6]
                                                                                for k in range(60)]},
                                                        {"id": "a:p", "data": [[t, 0.7, 0.6, 0.8]]}]}
                return {"starts": 1, "starts_by_hour": {}, "runs": [], "threshold_kw": 0.03, "run_s": 60, "good_s": 3600, "kwh": 0.01}

        def measure(price):
            cfg = {"power_point": "m:p", "pressure_point": "a:p", "atm_point": "e:p", "run_kw_threshold": 0.1, "rated_kw": 0.6,
                   "frequent_starts_per_h": 12, "hours_per_year": 6000, "price_cny_per_kwh": price, "start_mpa": 0.5, "stop_mpa": 0.8,
                   "no_use_window": "00:30-05:30", "volume_l": 12.4}
            tools = {t.name: t for t in compressor.build(Api(), {"s1": cfg})}
            return tools["estimate_saving"].fn("s1", hours=24)["measures"][0]
        m = measure(4.15)
        self.assertEqual((m["cny_per_year"][1], m["negligible"]), (10.0, True))
        self.assertFalse(measure(30)["negligible"])
        sv = insight.saving_candidates([Call("estimate_saving", {}, "节能估算", ok=True, result={"measures": [m]})])
        self.assertTrue(sv[0]["negligible"])                  # 候选带着工具的判定走，不按取整后的 10.0 重判
        # 泄漏年耗电（estimate_leak.leak_cost_estimate）用同一个 cost_fields：标量也按原值判
        self.assertEqual(compressor.cost_fields(2.4, 4.15), {"kwh_per_year": 2.4, "cny_per_year": 10.0, "negligible": True})
        self.assertEqual(compressor.cost_fields([2.0, 2.4], 30)["negligible"], False)

    def test_materialize_markdown_order_and_prompt(self):
        sv = [{"id": "S1", "name": "停机压力 0.8 → 0.7", "kwh_per_year": [0.1, 0.1], "cny_per_year": [0.0, 0.1], "pct": [3.0, 4.0],
               "method": "× 年电量 1.8 kWh", "is_estimate": True, "source_tool": "estimate_saving", "negligible": True},
              {"id": "S2", "name": "堵漏", "kwh_per_year": 340.0, "cny_per_year": 255.0, "method": "m2", "negligible": False}]
        raw = {"summary": "s", "findings": [{"key": "aa", "title": "t", "level": "提示", "evidence": [], "saving": "S1"},
                                            {"key": "bb", "title": "t", "level": "提示", "evidence": [], "saving": "S2"},
                                            {"key": "cc", "title": "t", "level": "待改进", "evidence": [], "saving": None}]}
        _, f, _ = materialize(raw, [], sv, [])
        self.assertEqual([x["key"] for x in f], ["cc", "bb", "aa"])     # 同级里可忽略的排最后
        a = next(x for x in f if x["key"] == "aa")["saving"]
        self.assertEqual((a["negligible"], a["negligible_text"], a["kwh_per_year"]), (True, "可忽略（年省不足 10 元）", [0.1, 0.1]))
        self.assertNotIn("negligible", next(x for x in f if x["key"] == "bb")["saving"])
        md = render_markdown(payload(findings=f), "实验站")
        self.assertIn("- 节省（估算）：可忽略（年省不足 10 元）\n", md)
        self.assertNotIn("0.1–0.1", md)
        self.assertIn("- 节省（估算）：340.0 kWh/年 ≈ 255.0 元/年；m2", md)
        prompt = insight.build_user_prompt("任务", [], [], sv, 40000)
        self.assertIn("依据 × 年电量 1.8 kWh（量太小，报告里只写「可忽略」", prompt)
        self.assertNotIn("依据 m2（量太小", prompt)

    def test_negligible_placeholder_has_no_number(self):
        """评审第 2 轮建议 2：模型不听提示词、在文字里写了 {S1} / {S1.cny}，可忽略的节省也不出数字，直接换成那句话（不算未核实）。"""
        sv = [{"id": "S1", "name": "n", "kwh_per_year": [0.1, 0.1], "cny_per_year": [0.0, 0.1], "pct": [3.0, 4.0], "negligible": True},
              {"id": "S2", "name": "m", "kwh_per_year": 340.0, "cny_per_year": 255.0, "pct": 18.2, "negligible": False}]
        by = {s["id"]: s for s in sv}
        self.assertEqual(fill_placeholders("年省 {S1}，约 {S1.cny} 元/年，比例 {S1.pct}；另一条 {S2.cny}。", {}, by, []),
                         "年省 可忽略（年省不足 10 元），约 可忽略（年省不足 10 元），比例 可忽略（年省不足 10 元）；另一条 255.0 元/年。")
        self.assertEqual(fill_placeholders("节电 {S1.pct}%，{S2.pct}", {}, by, []), "节电 可忽略（年省不足 10 元），18.2%")   # 第 3 轮细节 1
        summary, _, checks = materialize({"summary": "调低停机压力年省 {S1.kwh} kWh/年。", "findings": []}, [], sv, [])
        self.assertEqual((summary, checks["unverified_numbers"]), ("调低停机压力年省 可忽略（年省不足 10 元）。", {}))

    def test_leak_measure_carries_raw_flag(self):
        """评审第 2 轮细节 1：estimate_saving 里「查漏堵漏」那条带着 estimate_leak 按原值的判定（原值 9.96 元，取整后 10.0）。"""
        class Api:
            def get(self, path, params):
                if path == "/api/history" and params.get("start"):
                    t0, kw, p, pr = params["start"], [], [], 0.8
                    for k in range((params["end"] - t0) // 60000):
                        t, run = t0 + 60000 * k, k % 60 in (40, 41)
                        kw.append([t] + [0.6 if run else 0.014] * 3)
                        if run:
                            lo, pr = pr, 0.8
                            p.append([t, pr, lo, pr])
                        else:
                            pr -= 0.003
                            p.append([t, pr, pr, pr])
                    return {"bucket_s": 60, "series": [{"id": "m:p", "data": kw}, {"id": "a:p", "data": p}, {"id": "e:p", "data": []}]}
                return {"starts": 0, "starts_by_hour": {}, "runs": [], "threshold_kw": 0.03, "run_s": 0, "good_s": 3600, "kwh": 0.01}
        cfg = {"power_point": "m:p", "pressure_point": "a:p", "atm_point": "e:p", "run_kw_threshold": 0.1, "rated_kw": 0.6,
               "frequent_starts_per_h": 12, "hours_per_year": 6000, "price_cny_per_kwh": 9.96 / 117.2, "start_mpa": 0.5,
               "stop_mpa": 0.8, "no_use_window": "00:30-05:30", "volume_l": 12.4}
        tools = {t.name: t for t in compressor.build(Api(), {"s1": cfg})}
        # 钉住「现在」：_leak 把无用气时段截到当前时刻，北京时间 00:30–05:30 跑会数据不够、没有「查漏」那条（CI 偶发失败）
        noon = datetime(2026, 12, 9, 12, 0, tzinfo=CST)
        with mock.patch.object(tu, "now", lambda tz=tu.TZ: noon):
            r = tools["estimate_saving"].fn("s1", hours=24)
        leak = next(m for m in r["measures"] if m["name"].startswith("查漏"))
        self.assertEqual((leak["cny_per_year"], leak["negligible"]), (10.0, True))
        sv = insight.saving_candidates([Call("estimate_saving", {}, "节能估算", ok=True, result=r)])
        self.assertTrue(next(s for s in sv if s["name"].startswith("查漏"))["negligible"])

    def test_candidate_without_tool_flag_judged_on_rounded(self):
        sv = insight.saving_candidates([Call("estimate_leak", {}, "泄漏估算", ok=True, result={
            "leak_cost_estimate": {"kwh_per_year": 3.0, "cny_per_year": 2.3, "basis": "b"}})])
        self.assertTrue(sv[0]["negligible"])


class CarriedOverAlarmTimelineTest(unittest.TestCase):
    """第 6 条 + 评审必须修：前几天开始、跨进当天的状态类告警，按真实恢复时刻（end）和报告日 24:00 比，不看生成时刻的 active。
    一次性事件（B1）是那一刻的事：往日的不进当天经过；当天发生的写「（一次性事件）」、不算进行中。"""

    def timeline(self, *items):
        return insight._timeline({"告警记录": Call("get_alarms", {}, "告警记录", ok=True, result={"items": list(items)})}, [], DAY)

    def rows(self, *items):
        return [(r["time"], r["event"], r["active"], r["end_at"]) for r in self.timeline(*items)]

    def test_state_alarm_carried_over(self):
        D0 = "2026-12-09T00:00:00+08:00"
        got = self.timeline(
            alarm("gateway_offline", "网关 gw-1 离线", "2026-12-03T05:48:03+08:00"),                                  # 仍未恢复
            alarm("point_stale", "测点无数据", "2026-12-08T23:00:00+08:00", "2026-12-09T01:30:00+08:00"),            # 当天恢复
            alarm("lora_offline", "LoRa 离线", "2026-12-07T10:00:00+08:00", "2026-12-10T03:00:00+08:00"),            # 次日 03:00 恢复
            alarm("plug_off", "插座断电", "2026-12-01T08:00:00+08:00", "2026-12-12T08:00:00+08:00", active=True))    # 重新生成旧日报：更晚恢复
        self.assertEqual([(r["time"], r["event"], r["active"], r["end_at"], r["day_start_at"]) for r in got], [   # 同在 00:00，按真实开始排
            ("00:00", "警告告警：插座断电，自 12-01 08:00 起，至 24:00 未恢复", False, "2026-12-12T08:00:00+08:00", D0),
            ("00:00", "警告告警：网关 gw-1 离线，自 12-03 05:48 起仍在持续", True, None, D0),
            ("00:00", "警告告警：LoRa 离线，自 12-07 10:00 起，至 24:00 未恢复", False, "2026-12-10T03:00:00+08:00", D0),
            ("00:00", "警告告警：测点无数据，自 12-08 23:00 起，01:30 恢复", False, "2026-12-09T01:30:00+08:00", D0)])
        self.assertEqual(got[1]["start_at"], "2026-12-03T05:48:03+08:00")

    def test_event_rule_not_ongoing(self):
        got = self.timeline(alarm("gateway_new_ip", "网关来源 IP 变化", "2026-12-03T05:48:03+08:00"),
                            alarm("gateway_new_ip", "网关来源 IP 变化", "2026-12-09T06:00:00+08:00"))
        self.assertEqual([(r["time"], r["event"], r["active"], r["end_at"]) for r in got],
                         [("06:00", "警告告警：网关来源 IP 变化（一次性事件）", False, "2026-12-09T06:00:00+08:00")])


FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "timeline_carried_over.json"


def carried_over_items():
    """跨日 / 一次性事件的五种情况（对象各不相同、不挂网关：前端各占一行，便于逐行断言）。"""
    def a(rule_id, code, title, start, end=None, active=None):
        return {**alarm(rule_id, title, start, end, active=active), "object_key": code, "gateway": None}
    return [a("gateway_offline", "网关/gw-1", "网关 gw-1 离线", "2026-12-03T05:48:03+08:00"),                       # 仍未恢复
            a("point_stale", "c1", "测点无数据", "2026-12-08T23:00:00+08:00", "2026-12-09T01:30:00+08:00"),          # 当天恢复
            a("lora_offline", "lora-1", "LoRa 离线", "2026-12-07T10:00:00+08:00", "2026-12-10T03:00:00+08:00"),     # 次日恢复（生成前）
            a("plug_off", "pl", "插座断电", "2026-12-01T08:00:00+08:00", "2026-12-12T08:00:00+08:00", active=True),  # 跨多日、更晚恢复
            a("gateway_new_ip", "网关/gw-2/网关来源 IP 变化", "网关来源 IP 变化", "2026-12-03T05:48:03+08:00"),       # 往日一次性事件
            a("gateway_new_ip", "网关/gw-2/网关来源 IP 变化", "网关来源 IP 变化", "2026-12-09T06:00:00+08:00")]      # 当天一次性事件


class TimelineFixtureTest(unittest.TestCase):
    def test_shared_fixture_matches_backend(self):
        """web/tests/ai.test.mjs 读同一份夹具断言前端 groupTimeline 的最终结果；这里钉住夹具就是后端此刻的输出。"""
        rows = insight._timeline({"告警记录": Call("get_alarms", {}, "告警记录", ok=True, result={"items": carried_over_items()})},
                                 [], DAY)
        self.assertEqual(rows, json.loads(FIXTURE.read_text(encoding="utf-8"))["rows"])


class EventCountTest(unittest.TestCase):
    """产品决策 B1：一次性事件只在发生当天的日报里计数、进回顾；「告警 N 条」、回顾、「进行中」、喂给 AI 的事实共用同一份过滤结果。"""

    ITEMS = [alarm("gateway_new_ip", "网关来源 IP 变化", "2026-12-03T05:48:03+08:00"),              # 往日的一次性事件，库里还没结束
             alarm("gateway_new_ip", "网关来源 IP 变化", "2026-12-09T06:00:00+08:00"),              # 当天的一次性事件
             alarm("gateway_offline", "网关 gw-1 离线", "2026-12-08T23:00:00+08:00")]               # 跨日的状态类，仍在持续

    def test_fallback_detail_path(self):
        c = Call("get_alarms", {}, "告警记录", ok=True, result={"total": 3, "returned": 3, "items": [dict(a) for a in self.ITEMS],
                                                              "by_rule": {}})
        insight._clip_alarm_result(c, T0, T1)
        r = c.result
        self.assertEqual((r["total"], r["returned"], r["day_counts"]["total"]), (2, 2, 2))
        self.assertEqual([a["start"][:10] for a in r["items"]], ["2026-12-09", "2026-12-08"])
        self.assertEqual(r["by_rule"], {"网关来源 IP 变化": {"count": 1, "total_duration_s": 0},
                                        "网关离线": {"count": 1, "total_duration_s": 86400}})
        k, review, _ = insight._daily_kpis({"告警记录": c}, DAY, None, T0, T1)
        al = next(x for x in k if x["key"] == "alarms")
        self.assertEqual((al["value"], al["sub"]), (2, "警告 2 · 进行中 1"))        # 当天的 IP 变化不算进行中
        self.assertEqual([(g["rule"], g["count"]) for g in review], [("网关来源 IP 变化", 1), ("网关离线", 1)])
        facts = facts_for(c, 1)
        self.assertFalse([f.path for f in facts if "2026-12-03" in f.path])          # 往日的一次性事件不进 AI 输入
        self.assertEqual(next(f.value for f in facts if f.path == "total"), 2)
        self.assertEqual(insight._basis([c])[0]["note"], "2 条")

    def test_db_stats_active_excludes_events(self):
        stats = {"total": 2, "active": 2, "span_s": 86400.0, "gateway_offline_s": 0.0, "gateway_offline_n": 0, "by_rule": [
            {"rule": "gateway_new_ip", "severity": "warning", "count": 1, "total_duration_s": 0, "active": 1, "first": "x"},
            {"rule": "gateway_offline", "severity": "warning", "count": 1, "total_duration_s": 60, "active": 1, "first": "x"}]}
        al = next(x for x in insight._daily_kpis({}, DAY, stats)[0] if x["key"] == "alarms")
        self.assertEqual(al["sub"], "警告 2 · 进行中 1")

    @staticmethod
    def _followup_prompt(al, start, end):
        args = json.dumps({"site": "st-lab-01", "start": start, "end": end})
        m = ti.FakeModel(lambda msgs: ModelReply(content=None, tool_calls=[ToolCall("t1", "get_alarms", args)]),
                         lambda msgs: {"summary": "正常。", "findings": []})
        insight.InsightRunner(ti.cfg(), ti.registry({"get_alarms": al}), m, now=lambda: ti.NOW).daily_report("st-lab-01",
                                                                                                             date(2026, 11, 13))
        return "".join(str(x.get("content") or "") for x in m.calls[-1]["messages"] if isinstance(x, dict))

    def test_followup_get_alarms_filtered_too(self):
        """评审第 2 轮建议 1：日报里模型补查报告日的 get_alarms，和预取同一套（往日一次性事件不进 AI 输入、时长裁剪到当天）。"""
        al = {"total": 2, "items": [
            {"title": "网关来源 IP 变化", "rule": "网关来源 IP 变化", "rule_id": "gateway_new_ip", "severity": "警告", "subject": "gw-x",
             "start": "2026-11-10T05:48:03+08:00", "end": None, "active": True, "duration_s": 300000, "acked": False},
            {"title": "测点无数据", "rule": "测点无数据", "rule_id": "point_stale", "severity": "警告", "subject": "c1",
             "start": "2026-11-12T23:50:00+08:00", "end": "2026-11-13T00:10:00+08:00", "active": False, "duration_s": 1200,
             "acked": False}]}
        txt = self._followup_prompt(al, "2026-11-13 00:00", "2026-11-14 00:00")
        self.assertIn("补查 get_alarms", txt)
        self.assertIn("2026-11-12T23:50", txt)
        self.assertNotIn("2026-11-10", txt)
        self.assertNotIn("= 1200 s", txt)        # 补查的也裁剪到当天（600 s）

    def test_followup_other_period_not_clipped(self):
        """第 3 轮建议 1：补查近 7 天看趋势：时长、条数照原时段（不按报告日裁成 0 s、不生成 day_counts），
        只做 B1：去 counts、去往日和报告日 24:00 及以后的一次性事件；total 改成过滤后的条数。"""
        al = {"total": 4, "counts": {"unacked": 14}, "by_rule": {}, "items": [
            {"title": "网关离线", "rule": "网关离线", "rule_id": "gateway_offline", "severity": "严重", "subject": "gw-x",
             "start": "2026-11-08T10:00:00+08:00", "end": "2026-11-08T11:00:00+08:00", "active": False, "duration_s": 3600, "acked": False},
            {"title": "网关来源 IP 变化", "rule": "网关来源 IP 变化", "rule_id": "gateway_new_ip", "severity": "警告", "subject": "gw-x",
             "start": "2026-11-10T05:48:03+08:00", "end": None, "active": True, "duration_s": 0, "acked": False},
            {"title": "网关来源 IP 变化", "rule": "网关来源 IP 变化", "rule_id": "gateway_new_ip", "severity": "警告", "subject": "gw-y",
             "start": "2026-11-14T00:00:00+08:00", "end": None, "active": True, "duration_s": 0, "acked": False},
            {"title": "网关来源 IP 变化", "rule": "网关来源 IP 变化", "rule_id": "gateway_new_ip", "severity": "警告", "subject": "gw-z",
             "start": "2026-11-13T09:00:00+08:00", "end": None, "active": True, "duration_s": 0, "acked": False}]}
        txt = self._followup_prompt(al, "2026-11-07 00:00", "2026-11-14 00:00")
        self.assertIn("= 3600 s", txt)            # 预取那份按报告日裁成 0；补查那份保留原时段的 1 h
        self.assertIn("2026-11-13T09:00", txt)
        self.assertNotIn("2026-11-10", txt)
        self.assertNotIn("2026-11-14T00:00", txt)
        self.assertNotIn('"unacked":14', txt.replace(" ", ""))
        c = Call("get_alarms", {}, "补查", ok=True, result=al)
        c.result = insight._drop_off_day_events(al, ti.datetime(2026, 11, 13, tzinfo=ti.TZ), ti.datetime(2026, 11, 14, tzinfo=ti.TZ))[0]
        self.assertEqual((c.result["total"], c.result["returned"], "day_counts" in c.result, "counts" in c.result), (2, 2, False, False))
        self.assertEqual(c.result["by_rule"], {"网关离线": {"count": 1, "total_duration_s": 3600},
                                               "网关来源 IP 变化": {"count": 1, "total_duration_s": 0}})

    def test_event_at_day_end_excluded(self):
        """Codex 第 2 轮：接口按 started_at <= until 取数，报告日 24:00 整点发生的 IP 变化也会回来 → [t0, t1) 外，不算。"""
        c = Call("get_alarms", {}, "告警记录", ok=True, result={"total": 1, "items": [
            alarm("gateway_new_ip", "网关来源 IP 变化", "2026-12-10T00:00:00+08:00")]})
        insight._clip_alarm_result(c, T0, T1)
        self.assertEqual((c.result["items"], c.result["total"], c.result["day_counts"]["total"]), ([], 0, 0))
        self.assertEqual(insight.slim("get_alarms", c.result)["items"], [])

    def test_truncated_total_not_passed_through(self):
        """Codex 第 2 轮：接口共 5 条只返回 3 条（含 1 条往日 IP 变化）→ total 不沿用接口的 5，也不是 5 − 1；
        只给过滤后能核实的 2 条，标 truncated、写明未核实；关键数字注明「仅按前 2 条明细统计」。有数据库聚合时用聚合的总数。"""
        items = [alarm("gateway_new_ip", "网关来源 IP 变化", "2026-12-03T05:48:03+08:00"),
                 alarm("gateway_offline", "网关 gw-1 离线", "2026-12-09T01:00:00+08:00", "2026-12-09T02:00:00+08:00"),
                 alarm("point_stale", "测点无数据", "2026-12-09T03:00:00+08:00", "2026-12-09T03:10:00+08:00")]
        c = Call("get_alarms", {}, "告警记录", ok=True, result={"total": 5, "items": [dict(a) for a in items]})
        insight._clip_alarm_result(c, T0, T1)
        r = c.result
        self.assertEqual((r["total"], r["truncated"], r["day_counts"]["total"]), (2, True, 2))
        self.assertIn("不要当作总数引用", r["total_note"])
        self.assertIn("明细被截断", r["day_counts_note"])
        al = next(x for x in insight._daily_kpis({"告警记录": c}, DAY, None, T0, T1)[0] if x["key"] == "alarms")
        self.assertEqual(al["value"], 2)
        self.assertIn("仅按前 2 条明细统计", al["sub"])
        c2 = Call("get_alarms", {}, "告警记录", ok=True, result={"total": 5, "items": [dict(a) for a in items]})
        insight._clip_alarm_result(c2, T0, T1, {"total": 7, "unacked": 3})
        self.assertEqual((c2.result["total"], c2.result["day_counts"], "total_note" in c2.result), (7, {"total": 7, "unacked": 3}, False))

    def test_old_result_without_rule_id_by_name(self):
        self.assertTrue(insight.is_event({"rule": "网关来源 IP 变化"}))
        self.assertFalse(insight.is_event({"rule": "网关离线"}))
        self.assertFalse(insight.is_event({"rule_id": "gateway_offline", "rule": "网关来源 IP 变化"}))

    def test_event_rules_single_constant(self):
        from newco import alarm_kinds
        self.assertIs(EVENT_RULES, alarm_kinds.EVENT_RULES)   # 第 3 轮建议 2：告警中心和日报只有一份清单
        self.assertEqual(EVENT_RULES, frozenset({"gateway_new_ip"}))
        self.assertIs(insight.EVENT_RULES, EVENT_RULES)
        from newco.agent import store
        self.assertIs(store.EVENT_RULES, EVENT_RULES)


if __name__ == "__main__":
    unittest.main()
