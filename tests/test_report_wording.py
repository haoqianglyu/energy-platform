"""日报文案小修（运维核对 12-10 实验台日报发现的 6 处）：时长 / 单位统一由 fmt_qty 写成人话、告警规则一律写中文名、
样本数不带测点单位、节省量太小只写「可忽略」、跨进当天仍未恢复的状态类告警在「当天经过」里写「仍在持续」。
假数据，不连网络、数据库，模型调用 0 次。数值取自那份日报的形状，站名、编号都是编的。"""
import pathlib
import unittest
from datetime import date

import yaml

from newco.agent import insight
from newco.agent.insight import Call, Fact, facts_for, fill_placeholders, fmt_qty, materialize, render_markdown
from newco.alarm_names import RULE_NAME
from newco.diag_task import EXTERNAL_RULES, RULE_MODULE

DAY = date(2026, 12, 9)


def fact(fid, value, unit, label, path="x"):
    return Fact(fid, "get_history", "罐压曲线 · 12-09 00:00–24:00", path, value, unit, label)


def payload(**kw):
    return {"date": "2026-12-09", "range": "12-09 00:00–24:00", "summary": "s", **kw}


class DurationWordingTest(unittest.TestCase):
    """第 1、2 条：「86400 s 秒」「1440.0 min 分钟」「0.0 min 分钟」。"""

    def test_fmt_qty(self):
        cases = [((86400, "s"), "约 1 天"), ((45, "s"), "45 秒"), ((1440.0, "min"), "约 1 天"), ((0.0, "min"), "0 分钟"),
                 ((12.5, "min"), "12.5 分钟"), ((90, "min"), "1 小时 30 分钟"), ((0.5, "h"), "0.5 小时"), ((30, "h"), "约 1 天 6 小时"),
                 ((0.8, "MPa"), "0.8 MPa"), ((3.0, "%"), "3.0%"), ((1, ""), "1"), ((95, "s"), "1 分钟 35 秒")]
        self.assertEqual([fmt_qty(*a) for a, _ in cases], [b for _, b in cases])

    def test_minute_placeholder_unit_not_doubled(self):
        """模型写「{F40} 分钟」「{F21} 分钟运行」：分钟单位的事实换成人话，多写的「分钟 / min」吞掉，且不算未核实。"""
        facts = [fact("F40", 1440.0, "min", "missing_data_min"), fact("F21", 0.0, "min", "运行时长")]
        by = {f.id: f for f in facts}
        self.assertEqual(fill_placeholders("缺失时长 {F40} 分钟，{F21} 分钟运行；{F21}min。", by, {}, []),
                         "缺失时长 约 1 天，0 分钟运行；0 分钟。")
        summary, _, checks = materialize({"summary": "缺失 {F40} 分钟，运行 {F21} 分钟。", "findings": []}, facts, [], [])
        self.assertEqual((summary, checks["unverified_numbers"]), ("缺失 约 1 天，运行 0 分钟。", {}))

    def test_markdown_evidence_kpi_review_readable(self):
        """依据、告警回顾里的秒数 / 分钟数也走 fmt_qty；一次性事件（网关来源 IP 变化）累计持续写「一次性事件」不写时长。"""
        p = payload(findings=[{"level": "提示", "title": "t", "evidence": [
            {"label": "告警持续 · 12-03 05:48 网关离线", "value": 86400, "unit": "s"},
            {"label": "运行时长", "value": 0.0, "unit": "min"}, {"label": "停机 / 卸载压力", "value": 0.8, "unit": "MPa"}]}],
            alarm_review=[{"title": "网关离线", "rule_id": "gateway_offline", "count": 1, "severity": "严重", "total_duration_s": 86400},
                          {"title": "网关来源 IP 变化", "rule_id": "gateway_new_ip", "count": 1, "severity": "警告",
                           "total_duration_s": 86400}])
        md = render_markdown(p, "实验站")
        self.assertIn("- 依据：告警持续 · 12-03 05:48 网关离线 约 1 天；运行时长 0 分钟；停机 / 卸载压力 0.8 MPa", md)
        self.assertIn("| 网关离线 | 1 | 严重 | 约 1 天 |", md)
        self.assertIn("| 网关来源 IP 变化 | 1 | 警告 | 一次性事件 |", md)
        self.assertNotIn("86400", md)

    def test_kpi_subs_readable(self):
        runs = {"energy_kwh": 0.055, "energy_running_kwh": 0.007, "idle_kw": 0.002, "starts": 0, "starts_per_h_avg": 0.0,
                "starts_per_h_max": 0, "frequent_threshold_per_h": 12, "duty_pct": 0.0, "run_time_min": 0.0, "avg_run_min": 1.5,
                "data_coverage_pct": 99.9}
        stats = {"total": 1, "active": 0, "span_s": 86400.0, "gateway_offline_s": 5400.0, "gateway_offline_n": 2, "by_rule": []}
        by = {"启停分析": Call("analyze_compressor_runs", {}, "启停分析", ok=True, result=runs)}
        k = {x["key"]: x["sub"] for x in insight._daily_kpis(by, DAY, stats)[0]}
        self.assertEqual(k["duty_pct"], "运行 0 分钟 · 平均每次 1 分钟 30 秒")
        self.assertEqual(k["gateway_online_pct"], "离线 2 次 · 1 小时 30 分钟")


class RuleNameTest(unittest.TestCase):
    """第 3 条：告警回顾 / 依据里直接写了规则 id「gateway_new_ip」。"""

    def test_every_known_rule_has_chinese_name(self):
        rules = set(RULE_MODULE) | set(EXTERNAL_RULES)
        for p in (pathlib.Path(__file__).parents[1] / "config" / "scenes").glob("*.yaml"):
            rules |= {r["rule"] for r in (yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("alarms") or []}
        self.assertEqual(sorted(r for r in rules if r not in RULE_NAME), [])
        self.assertEqual(RULE_NAME["gateway_new_ip"], "网关来源 IP 变化")

    def test_review_uses_chinese_name_and_title_fallback(self):
        stats = {"total": 2, "active": 1, "span_s": 86400.0, "gateway_offline_s": 0.0, "gateway_offline_n": 0, "by_rule": [
            {"rule": "gateway_new_ip", "severity": "warning", "count": 1, "total_duration_s": 86400, "active": 1,
             "first": "2026-12-03T05:48:03+08:00", "sample_title": "网关来源 IP 变化"},
            {"rule": "brand_new_rule", "severity": "info", "count": 1, "total_duration_s": 60, "active": 0,
             "first": "2026-12-09T01:00:00+08:00", "sample_title": "新规则标题"}]}
        review = insight._daily_kpis({}, DAY, stats)[1]
        self.assertEqual([(r["rule"], r["title"], r["rule_id"]) for r in review],
                         [("网关来源 IP 变化", "网关来源 IP 变化", "gateway_new_ip"), ("新规则标题", "新规则标题", "brand_new_rule")])


class SampleCountUnitTest(unittest.TestCase):
    """第 4 条：「ai8-lab:p_tank 样本数 0 MPa」——样本数带了测点单位；出口压力那条引用 p_tank 是模型引错测点（提示词约束）。"""

    def test_stats_n_is_count_not_mpa(self):
        c = Call("get_history", {}, "罐压曲线", ok=True, result={"series": [
            {"id": "lab:p_tank", "unit": "MPa", "stats": {"n": 0, "min": 0.5, "avg": 0.6}, "missing_data_min": 1440.0, "n_gaps": 1}]})
        got = {f.path: (f.label, f.unit) for f in facts_for(c, 1)}
        self.assertEqual(got["series[lab:p_tank].stats.n"], ("lab:p_tank 样本数", "个"))
        self.assertEqual(got["series[lab:p_tank].stats.min"][1], "MPa")
        self.assertEqual(got["series[lab:p_tank].stats.avg"][1], "MPa")

    def test_prompt_forbids_borrowing_other_point_as_evidence(self):
        rule = insight.SYSTEM.split("\n5. ", 1)[1].split("\n6. ", 1)[0]
        for words in ("证据必须是这条发现所讲的那个测点", "不要拿别的测点凑证据", "沿用巡检发现，未复核"):
            self.assertIn(words, rule, words)
        self.assertIn("没有该测点数据」时可以为空", insight.FORMAT)


class NegligibleSavingTest(unittest.TestCase):
    """第 5 条：「0.1–0.1 kWh/年 ≈ 0.0–0.1 元/年」→ 年省不到 10 元（无电费时不到 10 kWh）只写「可忽略」。"""

    def test_threshold(self):
        neg = insight.saving_negligible
        self.assertTrue(neg({"kwh_per_year": [0.1, 0.1], "cny_per_year": [0.0, 0.1]}))
        self.assertFalse(neg({"kwh_per_year": [5.9, 7.9], "cny_per_year": [4.4, 10.0]}))   # 上限到 10 元就照常报
        self.assertTrue(neg({"kwh_per_year": 9.9, "cny_per_year": None}))
        self.assertFalse(neg({"kwh_per_year": 34.0, "cny_per_year": None}))
        self.assertFalse(neg(None))

    def test_materialize_and_markdown(self):
        sv = [{"id": "S1", "name": "停机压力 0.8 → 0.7", "kwh_per_year": [0.1, 0.1], "cny_per_year": [0.0, 0.1], "pct": [3.0, 4.0],
               "method": "× 年电量 1.8 kWh", "is_estimate": True, "source_tool": "estimate_saving"},
              {"id": "S2", "name": "堵漏", "kwh_per_year": 340.0, "cny_per_year": 255.0, "method": "m2"}]
        raw = {"summary": "s", "findings": [{"key": "a", "title": "t", "level": "提示", "evidence": [], "saving": "S1"},
                                            {"key": "b", "title": "t", "level": "提示", "evidence": [], "saving": "S2"}]}
        _, f, _ = materialize(raw, [], sv, [])
        self.assertEqual([x["saving"].get("negligible") for x in f], [True, None])
        md = render_markdown(payload(findings=f), "实验站")
        self.assertIn("- 节省（估算）：可忽略；× 年电量 1.8 kWh", md)
        self.assertNotIn("0.1–0.1 kWh/年", md)
        self.assertIn("- 节省（估算）：340.0 kWh/年 ≈ 255.0 元/年；m2", md)
        prompt = insight.build_user_prompt("任务", [], [], sv, 40000)
        self.assertIn("依据 × 年电量 1.8 kWh（量太小，报告里只写「可忽略」", prompt)
        self.assertNotIn("依据 m2（量太小", prompt)


class CarriedOverAlarmTimelineTest(unittest.TestCase):
    """第 6 条：12-03 开始、当天仍未恢复的告警，「当天经过」里一行都没有。
    状态类告警跨进当天 → 00:00 一行写「自 12-03 05:48 起，仍在持续」（当天恢复的写几点恢复）；
    一次性事件（网关来源 IP 变化，#97）是那一刻的事：前几天的不进当天经过，当天发生的写「（一次性事件）」不写进行中。"""

    def timeline(self, *items):
        return insight._timeline({"告警记录": Call("get_alarms", {}, "告警记录", ok=True, result={"items": list(items)})}, [], DAY)

    @staticmethod
    def a(rule_id, title, start, end=None, sev="警告"):
        return {"rule_id": rule_id, "rule": title, "title": title, "severity": sev, "start": start, "end": end,
                "active": end is None, "duration_s": 60, "object_key": f"网关/gw-1/{title}", "gateway": "gw-1"}

    def test_state_alarm_carried_over(self):
        rows = self.timeline(self.a("gateway_offline", "网关 gw-1 离线", "2026-12-03T05:48:03+08:00"),
                             self.a("point_stale", "测点无数据", "2026-12-08T23:00:00+08:00", "2026-12-09T01:30:00+08:00"))
        self.assertEqual([(r["time"], r["event"], r["active"]) for r in rows],
                         [("00:00", "警告告警：网关 gw-1 离线（自 12-03 05:48 起，仍在持续）", True),
                          ("00:00", "警告告警：测点无数据（自 12-08 23:00 起，01:30 恢复）", False)])
        self.assertEqual(rows[0]["start_at"], "2026-12-03T05:48:03+08:00")

    def test_event_rule_not_ongoing(self):
        rows = self.timeline(self.a("gateway_new_ip", "网关来源 IP 变化", "2026-12-03T05:48:03+08:00"),
                             self.a("gateway_new_ip", "网关来源 IP 变化", "2026-12-09T06:00:00+08:00"))
        self.assertEqual([(r["time"], r["event"]) for r in rows], [("06:00", "警告告警：网关来源 IP 变化（一次性事件）")])


if __name__ == "__main__":
    unittest.main()
