"""AI 巡检 / 日报：时间挨得近的两条告警不混成一件事（规划条目 21）。假模型 + 假工具，不连网络、数据库，模型调用 0 次。

覆盖：告警进提示词带对象、所属网关、起止时间（没恢复的写「仍在持续」）；事实表里一条告警一个编号（规则|对象|开始时刻）；
系统提示词第 8 条（什么情况下才能把两条告警说成同一件事）；日报时间线的告警行带起止和对象；取数工具把对象带出来；
两段回放数据（tests/fixtures/：patrol_replay_synthetic.json 是造的；patrol_replay_20261204.json 来自 12 月 4 日彩排的线上只读导出、
已改名），前端测试 web/tests/ai.test.mjs 读同样两份。站名、站码、网关编号全是编的 / 改过的。
"""
import json
import pathlib
import re
import unittest
from datetime import date, datetime

from newco.agent.config import AgentCfg, InsightCfg, LoopCfg, ModelCfg, PlatformCfg
from newco.agent.insight import (GATEWAY_RULES, ONGOING, SYSTEM, Call, InsightRunner, alarm_ids, alarm_objects, annotate_alarms,
                                 facts_for, slim)
from newco.agent.llm import ModelReply, ToolCall
from newco.agent import insight
from newco.agent.loop import Agent
from newco.agent.tools import data
from newco.agent.tools.base import Registry
from tests import test_insight as ti   # 只借假模型和假工具；不 import 用例类（discover 会在本模块再跑一遍）

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
FIXTURE = FIXTURES / "patrol_replay_synthetic.json"
D = "2026-11-13T"
OV = {**ti.OVERVIEW, "site": {"code": "st-lab-01", "name": "滨江二号空压站"},
      "gateways": [{"id": "gw-a-01", "online": True, "age_s": 0.4}, {"id": "gw-b-01", "online": True, "age_s": 0.6}],
      "devices": [{"code": "meter-a1", "name": "A 区电表", "gateway": "gw-a-01", "points": []},
                  {"code": "meter-a2", "name": "A 区二号电表", "gateway": "gw-a-01", "points": []},
                  {"code": "ai-b1", "name": "B 区采集器", "gateway": "gw-b-01", "points": []}]}


def alarm(rule, subject, start, end, dur, title=None, sev="警告", **kw):
    """get_alarms 工具返回的一条（start / end 只写时分秒，日期固定 11-13）。subject=None → 不带这个字段（旧结果）。"""
    a = {"title": title or f"{subject} {rule}", "rule": rule, "severity": sev, "start": f"{D}{start}+08:00",
         "end": f"{D}{end}+08:00" if end else None, "active": end is None, "duration_s": dur, "desc": "d", "acked": False, **kw}
    return a if subject is None else {**a, "subject": subject}


# 两条相隔 5 分钟、对象无关的告警：同一条规则、同样的时长，分别在两个网关下面
TWO = {"total": 2, "by_rule": {"测点无数据": {"count": 2, "total_duration_s": 120}},
       "items": [alarm("测点无数据", "meter-a1", "17:51:00", "17:52:00", 60), alarm("测点无数据", "ai-b1", "17:56:00", "17:57:00", 60)]}
ID_A, ID_B = "测点无数据|meter-a1|2026-11-13T17:51:00", "测点无数据|ai-b1|2026-11-13T17:56:00"


def runner(model, alarms, **kw):
    return InsightRunner(ti.cfg(), ti.registry({"get_site_overview": OV, "get_alarms": alarms}), model, now=lambda: ti.NOW, **kw)


def alarm_items(prompt: str) -> list[dict]:
    """提示词里「告警记录」那一段的 items（模拟模型读到的告警清单）。"""
    m = re.search(r"^### C\d+ 告警记录（.*\n(.*)$", prompt, re.M)
    return json.loads(m.group(1))["items"]


class TwoUnrelatedAlarmsTest(unittest.TestCase):
    def test_prompt_and_fact_table_keep_two_alarms_apart(self):
        """钉（验收：造两条相隔 5 分钟、对象无关的告警，事实表里是两个编号）：
        ① 进提示词的每条告警带对象（位号加名称）、所属网关、开始和结束时间；
        ② 事实表里一条告警一行，编号 = 规则|对象|开始时刻，两条同规则的告警是两个编号；
        ③ 模型分两条发现各引用一条，落库的证据是两条、名称带各自的开始时刻（同规则、同时长也不会被并成一条）。
        去掉 slim 里的 object / gateway / end、去掉 facts_for 里逐条告警那一行、把编号改回只用规则名 → 红。"""
        def answer(msgs):
            p = msgs[-1]["content"]
            fa, fb = (ti.fact_id(p, "告警记录", f"items[{i}].duration_s") for i in (ID_A, ID_B))
            return {"summary": "整体正常，有两起互不相关的测点无数据。", "findings": [
                {"key": "data_quality", "title": "两处测点短时无数据", "level": "提示", "evidence": [{"fact": fa}, {"fact": fb}],
                 "cause": "时间接近，未确认相关。", "suggestion": "分别检查两处接线。", "saving": None}]}
        m = ti.FakeModel(answer)
        out = runner(m, TWO).patrol("st-lab-01", ti.NOW)
        self.assertEqual(out.status, "ok", out.error)
        prompt = m.calls[0]["messages"][-1]["content"]
        self.assertEqual(alarm_items(prompt), [
            {"id": ID_A, "title": "meter-a1 测点无数据", "rule": "测点无数据", "severity": "警告", "object": "meter-a1 A 区电表",
             "gateway": "gw-a-01", "start": f"{D}17:51:00+08:00", "end": f"{D}17:52:00+08:00", "duration_s": 60, "active": False,
             "desc": "d"},
            {"id": ID_B, "title": "ai-b1 测点无数据", "rule": "测点无数据", "severity": "警告", "object": "ai-b1 B 区采集器",
             "gateway": "gw-b-01", "start": f"{D}17:56:00+08:00", "end": f"{D}17:57:00+08:00", "duration_s": 60, "active": False,
             "desc": "d"}])
        rows = re.findall(r"^F\d+ C\d+ (items\[.*) = (.*)$", prompt, re.M)
        self.assertEqual(rows, [(f"items[{ID_A}].duration_s", "60 s"), (f"items[{ID_B}].duration_s", "60 s")])
        ev = out.payload["findings"][0]["evidence"]
        self.assertEqual([(e["label"], e["value"], e["unit"]) for e in ev],
                         [("告警持续 · 11-13 17:51 meter-a1 测点无数据", 60, "s"), ("告警持续 · 11-13 17:56 ai-b1 测点无数据", 60, "s")])
        self.assertEqual(out.payload["checks"]["unverified_numbers"], {})
        self.assertEqual(out.payload["usage"]["model_calls"], 1)

    def test_daily_timeline_two_rows_with_span_and_object(self):
        """钉（验收：时间线是两行）：日报时间线里这两条告警各占一行，每行带完整的开始 / 结束时刻、对象键和所属网关，
        前端靠这几项决定能不能合并。去掉 _timeline 里的 _alarm_span → 红。"""
        m = ti.FakeModel(lambda msgs: {"summary": "正常。", "findings": []})
        out = runner(m, TWO).daily_report("st-lab-01", date(2026, 11, 13))
        self.assertEqual(out.status, "ok", out.error)
        rows = [e for e in out.payload["timeline"] if e["kind"] == "alarm"]
        self.assertEqual(rows, [
            {"time": "17:51", "event": "警告告警：meter-a1 测点无数据，持续 60 秒", "kind": "alarm", "start_at": f"{D}17:51:00+08:00",
             "end_at": f"{D}17:52:00+08:00", "active": False, "objects": ["meter-a1"], "gateway": "gw-a-01"},
            {"time": "17:56", "event": "警告告警：ai-b1 测点无数据，持续 60 秒", "kind": "alarm", "start_at": f"{D}17:56:00+08:00",
             "end_at": f"{D}17:57:00+08:00", "active": False, "objects": ["ai-b1"], "gateway": "gw-b-01"}])
        self.assertIn("- 17:51 警告告警：meter-a1 测点无数据，持续 60 秒\n- 17:56 警告告警：ai-b1 测点无数据，持续 60 秒",
                      out.payload["markdown"])

    def test_still_active_alarm(self):
        """钉：还没恢复的告警，进提示词的 end 写「仍在持续」；时间线那一行 end_at 为空、active 为真。
        slim 里把 end 改回原值（None）→ 红。"""
        al = {"total": 1, "items": [alarm("测点无数据", "ai-b1", "21:00:00", None, 3900)]}
        m = ti.FakeModel(lambda msgs: {"summary": "正常。", "findings": []})
        out = runner(m, al).daily_report("st-lab-01", date(2026, 11, 13))
        it = alarm_items(m.calls[0]["messages"][-1]["content"])[0]
        self.assertEqual((it["end"], it["active"]), ("仍在持续", True))
        row = next(e for e in out.payload["timeline"] if e["kind"] == "alarm")
        self.assertEqual((row["end_at"], row["active"], row["event"]), (None, True, "警告告警：ai-b1 测点无数据（进行中）"))
        self.assertEqual(ONGOING, "仍在持续")

    def test_system_prompt_has_merge_rule(self):
        """钉：系统提示词有一条讲「什么情况下才能把两条告警说成同一件事」：先核对起止时间有没有重叠、对象是不是同一个或上下级，
        不满足就分开写，拿不准也分开写并注明「时间接近，未确认相关」。「只输出 JSON」仍是最后一条。删掉第 8 条 → 红。"""
        rule = SYSTEM.split("\n8. ", 1)[1].split("\n9. ", 1)[0]
        for words in ("把两条告警说成同一件事", "起止时间有重叠", "对象是同一个，或者是上下级",
                      "上下级只有一种：一条是网关离线（rule 是「网关离线」），另一条的 gateway 就是这个网关",
                      "站级告警和没接网关的设备没有这一项", "没有 gateway 的告警不和任何网关算上下级",
                      "同一个网关下面的两台设备是平级，不算上下级",
                      "时间不重叠，或者对象无关，就当两件事分开讲", "开始时间只差几分钟不说明它们有关系",
                      "拿不准的", "也分开讲，并注明「时间接近，未确认相关」",
                      "分开讲不要求各占一条发现", "可以放在同一条发现里分句写，写明是两件事", "不要为了少写几条把它们说成一件事",
                      "end 写「仍在持续」", "对象写着「全站」的是站级告警（例如出口压力低），没有具体设备",
                      "它和设备、网关的告警不算同一个对象，也不算上下级", "两条站级告警类型（rule）相同才算同一个对象",
                      "告警的 id 只用来对上事实表里 items[id] 那一行", "证据（evidence）仍然只写事实编号（F…）",
                      "id 不要写进任何文字，也不要当事实编号用"):
            self.assertIn(words, rule, words)
        self.assertTrue(SYSTEM.rstrip().endswith("9. 只输出一个 JSON 对象，不要输出其他文字、不要 markdown 代码块。"))
        self.assertEqual(re.findall(r"^(\d+)\. ", SYSTEM, re.M), [str(i) for i in range(1, 10)])


class AlarmObjectTest(unittest.TestCase):
    OBJS = alarm_objects(OV)

    def marked(self, *items):
        c = Call("get_alarms", {}, "告警记录", ok=True, result={"items": list(items)})
        annotate_alarms(c, self.OBJS)
        return c

    def test_object_forms(self):
        """钉：对象的几种写法——设备「位号 名称」加所属网关；网关「网关 编号」，所属网关是它自己；位号:测点 按设备找；
        空串 = 站级告警，写成「全站（站级告警，没有具体设备）」，不留空（对象键带规则名，不同类型的站级告警不算同一个对象，
        也没有所属网关，和设备、网关的告警都合不到一起）；总览里没有的位号只写位号、不给网关；
        工具没给 subject → 「未知」，不给对象键（不和任何告警合并）。"""
        src = [alarm("测点无数据", "meter-a1", "17:51:00", "17:52:00", 60), alarm("网关离线", "gw-a-01", "17:51:00", "18:06:00", 900),
               alarm("传感器断线", "ai-b1:p_out", "17:56:00", "17:58:00", 120), alarm("出口压力低", "", "18:34:00", "18:35:00", 60),
               alarm("测点无数据", "gone-x9", "19:00:00", "19:01:00", 60), alarm("测点无数据", None, "19:05:00", "19:06:00", 60)]
        keep = json.dumps(src, ensure_ascii=False)
        c = self.marked(*src)
        self.assertEqual(json.dumps(src, ensure_ascii=False), keep)      # 不改工具返回的原对象
        got = [(a.get("object"), a.get("object_key"), a.get("gateway")) for a in c.result["items"]]
        self.assertEqual(got, [("meter-a1 A 区电表", "meter-a1", "gw-a-01"), ("网关 gw-a-01", "网关/gw-a-01", "gw-a-01"),
                               ("ai-b1:p_out B 区采集器", "ai-b1", "gw-b-01"),
                               ("全站（站级告警，没有具体设备）", "全站/出口压力低", None),
                               ("gone-x9", "gone-x9", None), (None, None, None)])
        shown = slim("get_alarms", c.result)["items"]
        self.assertEqual([(a["object"], a.get("gateway")) for a in shown][-3:], [("全站（站级告警，没有具体设备）", None), ("gone-x9", None), ("未知", None)])
        self.assertEqual([a["id"] for a in shown][3:], ["出口压力低|全站|2026-11-13T18:34:00", "测点无数据|gone-x9|2026-11-13T19:00:00",
                                                       "测点无数据|未知|2026-11-13T19:05:00"])

    def test_device_code_same_as_gateway_id(self):
        """钉：位号和网关编号撞名（一台设备的位号正好等于另一个网关的编号）时不会错并。对象是网关还是设备按规则定
        （rule_id 属于 GATEWAY_RULES → 网关，其余 → 设备）：设备「gw-a-01」挂在 gw-b-01 下，它的测点无数据写成设备、
        所属网关是 gw-b-01，对象键和网关 gw-a-01 的也不一样；时间线上它和 gw-a-01 的离线各占一行。
        把判定改回「总览里有这个网关编号就当网关」→ 红。没有 rule_id（旧结果）又撞名时分不清：只写名字，不给所属网关。"""
        ov = {**OV, "devices": OV["devices"] + [{"code": "gw-a-01", "name": "撞名的采集器", "gateway": "gw-b-01", "points": []}]}
        objs = alarm_objects(ov)
        src = [alarm("网关离线", "gw-a-01", "17:51:00", "18:06:00", 900, rule_id="gateway_offline"),
               alarm("测点无数据", "gw-a-01", "17:53:00", "17:58:00", 300, rule_id="point_stale"),
               alarm("配置下发失败", "gw-gone-9", "17:54:00", "17:55:00", 60, rule_id="config_push_failed"),
               alarm("测点无数据", "gw-a-01", "17:56:00", "17:57:00", 60), alarm("网关离线", "gw-b-01", "17:57:00", "17:58:00", 60)]
        c = Call("get_alarms", {}, "告警记录", ok=True, result={"total": 5, "items": src})
        annotate_alarms(c, objs)
        self.assertEqual([(a.get("object"), a.get("object_key"), a.get("gateway")) for a in c.result["items"]], [
            ("网关 gw-a-01", "网关/gw-a-01", "gw-a-01"), ("gw-a-01 撞名的采集器", "gw-a-01", "gw-b-01"),
            ("网关 gw-gone-9", "网关/gw-gone-9/配置下发失败", "gw-gone-9"),   # 总览里已经没有的网关，按规则仍认得出是网关；不是网关离线，键带规则名
            ("gw-a-01", "gw-a-01", None), ("网关 gw-b-01", "网关/gw-b-01", "gw-b-01")])
        self.assertEqual(len(set(alarm_ids(src))), 5)
        self.assertEqual(GATEWAY_RULES, {"gateway_offline", "config_push_failed", "gateway_new_ip", "gateway_hw_serial_dup", "ota_failed"})
        from newco.diag_task import EXTERNAL_RULES   # 别的进程开的三条规则对象都是网关；这里新增了要回来看 GATEWAY_RULES
        self.assertEqual(set(EXTERNAL_RULES) | {"gateway_offline"}, set(GATEWAY_RULES))
        m = ti.FakeModel(lambda msgs: {"summary": "正常。", "findings": []})
        out = InsightRunner(ti.cfg(), ti.registry({"get_site_overview": ov, "get_alarms": {"total": 2, "items": src[:2]}}), m,
                            now=lambda: ti.NOW).daily_report("st-lab-01", date(2026, 11, 13))
        rows = [e for e in out.payload["timeline"] if e["kind"] == "alarm"]
        self.assertEqual([(e["time"], e["objects"], e["gateway"]) for e in rows],
                         [("17:51", ["网关/gw-a-01"], "gw-a-01"), ("17:53", ["gw-a-01"], "gw-b-01")])

    def daily(self, ov, items, reply=None):
        say = reply or (lambda msgs: {"summary": "正常。", "findings": []})
        m = ti.FakeModel(say, say)
        out = InsightRunner(ti.cfg(), ti.registry({"get_site_overview": ov, "get_alarms": {"total": len(items), "items": items}}), m,
                            now=lambda: ti.NOW).daily_report("st-lab-01", date(2026, 11, 13))
        self.assertEqual(out.status, "ok", out.error)
        return out, m

    def test_unknown_object_rows_stay_apart(self):
        """钉：对象不明的告警各写各的——同一分钟、同一条规则、都没有 subject 的两条，时间线上是两行（不并成「× 2」），
        对象键是空的、没有所属网关。把分组键里兜底的序号去掉 → 并成一行，红。"""
        out, _ = self.daily(OV, [alarm("测点无数据", None, "17:51:00", "17:52:00", 60, title="甲 测点无数据"),
                                 alarm("测点无数据", None, "17:51:30", "17:52:30", 60, title="乙 测点无数据")])
        rows = [e for e in out.payload["timeline"] if e["kind"] == "alarm"]
        self.assertEqual([(e["event"], e["objects"], e["gateway"]) for e in rows],
                         [("警告告警：甲 测点无数据，持续 60 秒", [], None), ("警告告警：乙 测点无数据，持续 60 秒", [], None)])

    def test_end_at_is_real_recovery_time_across_midnight(self):
        """钉：日报里时长是裁剪到当天的（23:50 开始、次日 00:10 恢复的告警，当天只算 600 秒），但时间线的 end_at 要给真实的
        恢复时刻（次日 00:10），前端才写得出「次日 00:10」。改成一律「开始 + 时长」→ 变成当天 24:00，红。
        工具没给 end 的（旧结果）才用开始 + 时长。"""
        a = {**alarm("测点无数据", "meter-a1", "23:50:00", "23:59:59", 1200), "end": "2026-11-14T00:10:00+08:00"}
        out, _ = self.daily(OV, [a, {k: v for k, v in alarm("测点无数据", "ai-b1", "10:00:00", "10:01:00", 60).items() if k != "end"}])
        rows = {e["time"]: e for e in out.payload["timeline"] if e["kind"] == "alarm"}
        self.assertEqual((rows["23:50"]["start_at"], rows["23:50"]["end_at"]), ("2026-11-13T23:50:00+08:00", "2026-11-14T00:10:00+08:00"))
        self.assertEqual(rows["23:50"]["event"], "警告告警：meter-a1 测点无数据，持续 10 分钟")
        self.assertEqual(rows["10:00"]["end_at"], "2026-11-13T10:01:00+08:00")

    def test_same_device_different_points_one_object(self):
        """钉：同一台设备不同测点的告警算同一个对象——「c1:p_out」和「c1」的对象键都是位号 c1（设备没接网关时，时间线上靠对象键
        合并）；给模型看的 object 仍写全（带测点）。两条的编号仍然不同。把对象键改回整串 subject → 红。"""
        ov = {**OV, "devices": OV["devices"] + [{"code": "c1", "name": "1# 空压机", "points": []}]}
        src = [alarm("传感器断线", "c1:p_out", "10:00:00", "10:30:00", 1800), alarm("加卸载频繁", "c1", "10:10:00", "10:20:00", 600),
               alarm("传感器断线", "x9:p_out", "10:00:00", "10:30:00", 1800)]
        c = Call("get_alarms", {}, "告警记录", ok=True, result={"total": 3, "items": src})
        annotate_alarms(c, alarm_objects(ov))
        self.assertEqual([(a["object"], a["object_key"], a.get("gateway")) for a in c.result["items"]],
                         [("c1:p_out 1# 空压机", "c1", None), ("c1 1# 空压机", "c1", None), ("x9:p_out", "x9", None)])
        self.assertEqual(len(set(alarm_ids(src))), 3)
        out, _ = self.daily(ov, src[:2])
        self.assertEqual([e["objects"] for e in out.payload["timeline"] if e["kind"] == "alarm"], [["c1"], ["c1"]])

    def test_object_name_digits_are_not_known_values(self):
        """钉（自审建议 2）：告警对象里的设备名称是称呼，名称里的数字不算「可以出现在文字里的数」。日报，设备叫
        「37kW 冷却水泵 6#」，模型写「水泵功率 37 kW，今天启停 6 次」→ 两个数都标未核实，并触发一次改写（和改之前一样）。
        把 object 从不算数的键里去掉 → 不标了，红。网关编号、告警编号同理。"""
        ov = {**OV, "devices": OV["devices"] + [{"code": "pump-7", "name": "37kW 冷却水泵 6#", "gateway": "gw-a-01", "points": []}]}
        out, m = self.daily(ov, [alarm("测点无数据", "pump-7", "17:51:00", "17:52:00", 60)],
                            lambda msgs: {"summary": "水泵功率 37 kW，今天启停 6 次。", "findings": []})
        self.assertIn('"object":"pump-7 37kW 冷却水泵 6#"', m.calls[0]["messages"][-1]["content"])
        self.assertEqual(out.payload["checks"]["unverified_numbers"], {"summary": ["37 kW", "6 次"]})
        self.assertEqual(len(m.calls), 2)
        # 所属网关的编号同理（编号里带空格和数字的少见，但不拦的话「gw 6」里的 6 会让「6 次」算核实过）
        ov = {**OV, "devices": OV["devices"] + [{"code": "pump-7", "name": "冷却水泵", "gateway": "gw 6", "points": []}]}
        out, m = self.daily(ov, [alarm("测点无数据", "pump-7", "17:51:00", "17:52:00", 60)],
                            lambda msgs: {"summary": "今天启停 6 次。", "findings": []})
        self.assertIn('"gateway":"gw 6"', m.calls[0]["messages"][-1]["content"])
        self.assertEqual(out.payload["checks"]["unverified_numbers"], {"summary": ["6 次"]})

    def test_alarm_without_duration(self):
        """钉：接口没给时长（duration_s 为空）的告警不报错：进提示词，事实表里不给它单独的一行（没有可引用的数），
        别的告警照常有。去掉「时长是数才加行」的判断 → 报错，红。"""
        m = ti.FakeModel(lambda msgs: {"summary": "正常。", "findings": []})
        out = runner(m, {"total": 2, "items": [alarm("测点无数据", "meter-a1", "17:51:00", "17:52:00", None),
                                               alarm("测点无数据", "ai-b1", "17:56:00", "17:57:00", 60)]}).patrol("st-lab-01", ti.NOW)
        self.assertEqual(out.status, "ok", out.error)
        p = m.calls[0]["messages"][-1]["content"]
        self.assertEqual(re.findall(r"^F\d+ C\d+ items\[(.*)\]\.duration_s = ", p, re.M), ["测点无数据|ai-b1|2026-11-13T17:56:00"])
        self.assertEqual(len(alarm_items(p)), 2)

    def test_evidence_label_keeps_status_when_title_is_long(self):
        """钉：证据名称截到 40 字。「告警持续」放在最前面，标题再长，截掉的也只是标题的尾巴，看得出这个数是持续时长。"""
        long = "储气罐出口总管压力变送器（量程 0–1.6 MPa，二号厂房东侧）测点长时间无有效数据"
        al = {"total": 1, "items": [alarm("测点无数据", "meter-a1", "17:51:00", "17:52:00", 60, title=long)]}

        def answer(msgs):
            return {"summary": "正常。", "findings": [{"key": "a", "title": "测点无数据", "level": "提示", "cause": "见证据。", "suggestion": "复查。",
                                                      "evidence": [{"fact": ti.fact_id(msgs[-1]["content"], "告警记录", "items[测点无数据|meter-a1|2026-11-13T17:51:00].duration_s")}]}]}
        out = runner(ti.FakeModel(answer), al).patrol("st-lab-01", ti.NOW)
        self.assertEqual(out.status, "ok", out.error)
        label = out.payload["findings"][0]["evidence"][0]["label"]
        self.assertEqual(len(label), 40)
        self.assertTrue(label.startswith("告警持续 · 11-13 17:51 储气罐出口总管压力变送器"), label)

    def test_same_minute_rows_ordered_by_real_start(self):
        """钉（Opus 第 1 轮必须修 1）：接口给的告警是开始时间倒序，同一分钟里的几行（网关离线 11:13:00、它下面设备的测点无数据
        11:13:08）在时间线上要按真实开始时刻排：网关离线在前。把排序键改回只按 HH:MM → 设备那行排在前面，红。"""
        fx = json.loads((FIXTURES / "patrol_replay_20261204.json").read_text(encoding="utf-8"))
        items = [dict(a) for a in fx["alarms"]["items"]]
        for a in items:
            if a["rule"] == "gateway_offline":
                a["started_at"], a["duration_s"] = "2026-12-04T11:13:00+08:00", 28
        rows = replay_timeline({**fx, "alarms": {**fx["alarms"], "items": items}})
        got = [(e["time"], e["event"]) for e in rows if e["kind"] == "alarm"][:3]
        self.assertEqual(got[0], ("11:13", "严重告警：网关 gw-replay-b1 离线，持续 28 秒"))
        self.assertEqual(sorted(got[1:]), [("11:13", "警告告警：meter-c1 测点无数据，持续 2 分钟"), ("11:13", "警告告警：pump-1 测点无数据，持续 14 分钟")])

    def test_same_minute_group_scope_by_kind(self):
        """钉：同一分钟、同一条规则时，分组范围分清「网关」和「对象」：没接网关的设备 gw-a-01（位号恰好和网关编号一样）
        和挂在网关 gw-a-01 下的 meter-a1 不并成一行；每行的所属网关就是这一行每条的所属网关。把范围的类别去掉 → 并成一行，红。"""
        ov = {**OV, "devices": OV["devices"] + [{"code": "gw-a-01", "name": "撞名的采集器", "points": []}]}
        out, _ = self.daily(ov, [alarm("测点无数据", "gw-a-01", "17:51:00", "17:52:00", 60, rule_id="point_stale"),
                                 alarm("测点无数据", "meter-a1", "17:51:10", "17:52:00", 50, rule_id="point_stale")])
        rows = [e for e in out.payload["timeline"] if e["kind"] == "alarm"]
        self.assertEqual([(e["objects"], e["gateway"]) for e in rows], [(["gw-a-01"], None), (["meter-a1"], "gw-a-01")])

    def test_each_row_end_is_its_own_objects_end(self):
        """钉（Opus 第 1 轮建议 2、第 2 轮建议 1）：一行只有一个对象，end_at 就是这个对象自己的恢复时刻。12 月 4 日 meter-c1 11:15:52、
        pump-1 11:27:48（原来并成一行，meter-c1 被记成 11:27:48）。同一台设备两个测点同一分钟并成一行时：一条还在持续
        （接口把进行中的排前面）、一条 17:52 恢复 → end_at 为空、active；两条 17:58、17:52 恢复（先后两种顺序）→ 取最晚的 17:58。
        把「有一条没恢复就为空」去掉，或 max 改成 min → 红。"""
        fx = json.loads((FIXTURES / "patrol_replay_20261204.json").read_text(encoding="utf-8"))
        ends = {e["objects"][0]: (e["end_at"], e["active"]) for e in replay_timeline(fx) if e["kind"] == "alarm"}
        self.assertEqual(ends["meter-c1"], ("2026-12-04T11:15:52+08:00", False))
        self.assertEqual(ends["pump-1"], ("2026-12-04T11:27:48+08:00", False))
        self.assertEqual(ends["c1"], (None, True))

        def row(*items):
            out, _ = self.daily(OV, list(items))
            return [(e["objects"], e["end_at"], e["active"]) for e in out.payload["timeline"] if e["kind"] == "alarm"]
        self.assertEqual(row(alarm("传感器断线", "ai-b1:p1", "17:51:10", None, 600), alarm("传感器断线", "ai-b1:p2", "17:51:00", "17:52:00", 60)),
                         [(["ai-b1"], None, True)])
        self.assertEqual(row(alarm("传感器断线", "ai-b1:p1", "17:51:10", "17:58:00", 410), alarm("传感器断线", "ai-b1:p2", "17:51:00", "17:52:00", 60)),
                         [(["ai-b1"], f"{D}17:58:00+08:00", False)])
        self.assertEqual(row(alarm("传感器断线", "ai-b1:p1", "17:51:10", "17:52:00", 50), alarm("传感器断线", "ai-b1:p2", "17:51:00", "17:58:00", 420)),
                         [(["ai-b1"], f"{D}17:58:00+08:00", False)])

    def test_one_alarm_one_id(self):
        """钉：一条告警一个编号。规则、对象、开始时刻都一样（正常不会有）时也不重：后面的加 ~。方括号换成下划线
        （编号要放进事实表的 items[…] 里）。去掉防重 → 两行事实同一个路径，模型引用时分不清。"""
        a = alarm("测点无数据", None, "17:51:00", "17:52:00", 60)
        self.assertEqual(alarm_ids([a, dict(a), dict(a), alarm("测点无数据", "x[1]", "17:51:00", "17:52:00", 60)]),
                         ["测点无数据|未知|2026-11-13T17:51:00", "测点无数据|未知|2026-11-13T17:51:00~",
                          "测点无数据|未知|2026-11-13T17:51:00~~", "测点无数据|x_1_|2026-11-13T17:51:00"])
        c = self.marked(a, dict(a))
        paths = [f.path for f in facts_for(c, 1)]
        self.assertEqual(len(paths), len(set(paths)))

    def test_same_minute_rows_split_by_object(self):
        """钉：时间线上「同一分钟同一类告警并成一行」只并同一个对象的（同一台设备几个测点一起报）；不同设备哪怕在同一个网关下
        也各占一行——哪几台算一件交给前端按各自的开始 / 恢复时刻判断（Codex 第 1 轮必须修 1）。
        同一分钟三条测点无数据：两条在 gw-a-01 下的两台设备、一条在 gw-b-01 下 → 三行；ai-b1 两个测点 → 一行「× 2」。
        把分组改回按网关 → meter-a1、meter-a2 并成一行，红。"""
        al = {"total": 5, "items": [alarm("测点无数据", "meter-a1", "17:53:05", "17:58:00", 295),
                                    alarm("测点无数据", "meter-a2", "17:53:40", None, 500),
                                    alarm("测点无数据", "ai-b1", "17:53:50", "17:54:50", 60),
                                    alarm("传感器断线", "ai-b1:p1", "18:10:05", "18:12:00", 115),
                                    alarm("传感器断线", "ai-b1:p2", "18:10:20", "18:11:00", 40)]}
        m = ti.FakeModel(lambda msgs: {"summary": "正常。", "findings": []})
        out = runner(m, al).daily_report("st-lab-01", date(2026, 11, 13))
        rows = [e for e in out.payload["timeline"] if e["kind"] == "alarm"]
        self.assertEqual([(e["time"], e["event"], e["objects"], e["gateway"], e["start_at"], e["end_at"], e["active"]) for e in rows], [
            ("17:53", "警告告警：meter-a1 测点无数据，持续 4 分钟", ["meter-a1"], "gw-a-01", f"{D}17:53:05+08:00", f"{D}17:58:00+08:00", False),
            ("17:53", "警告告警：meter-a2 测点无数据（进行中）", ["meter-a2"], "gw-a-01", f"{D}17:53:40+08:00", None, True),
            ("17:53", "警告告警：ai-b1 测点无数据，持续 60 秒", ["ai-b1"], "gw-b-01", f"{D}17:53:50+08:00", f"{D}17:54:50+08:00", False),
            ("18:10", "警告告警：传感器断线 × 2（ai-b1:p1 传感器断线、ai-b1:p2 传感器断线）", ["ai-b1"], "gw-b-01", f"{D}18:10:05+08:00",
             f"{D}18:12:00+08:00", False)])

    def test_gateway_recovery_between_two_devices(self):
        """钉（Codex 第 1 轮必须修 1，前后端共用 tests/fixtures/timeline_gateway_recovery.json）：网关 11:13:00–11:13:20 离线，
        它下面 a 11:13:10、b 11:13:30、c 11:13:40 开始，同一分钟同一规则。后端每台一行、各带自己的开始时刻（不再压成「× 3」
        只留最早的 11:13:10），网关离线排第一；前端测试读同一份断言 a 并进网关那一件、b 和 c 各自一行。"""
        fx = json.loads((FIXTURES / "timeline_gateway_recovery.json").read_text(encoding="utf-8"))
        c = Call("get_alarms", {}, "告警记录", ok=True, result={"items": fx["items"]})
        self.assertEqual(insight._timeline({"告警记录": c}, [], date.fromisoformat(fx["day"])), fx["timeline"])
        self.assertEqual([(e["objects"], e["start_at"][11:19]) for e in fx["timeline"]],
                         [(["网关/gw-x"], "11:13:00"), (["a"], "11:13:10"), (["b"], "11:13:30"), (["c"], "11:13:40")])

    def test_non_alarm_rows_stay_after_alarms_in_same_minute(self):
        """钉（Opus 第 2 轮细节 1）：同一分钟里，没有开始时刻的行（巡检首次发现、启停统计）照原来排在告警后面；告警之间按真实开始时刻。"""
        c = Call("get_alarms", {}, "告警记录", ok=True, result={"items": [
            {**alarm("测点无数据", "meter-a1", "18:00:30", "18:01:00", 30), "object_key": "meter-a1", "gateway": "gw-a-01"},
            {**alarm("测点无数据", "ai-b1", "18:00:10", "18:01:00", 50), "object_key": "ai-b1", "gateway": "gw-b-01"}]})
        tl = insight._timeline({"告警记录": c, "启停分析": Call("analyze_compressor_runs", {}, "启停分析", ok=True,
                                                               result={"starts_by_hour": {"11-13 18:00": 5}})},
                               [{"time": "18:00", "title": "测点无数据", "level": "提示", "key": "k", "status": "ok"}], date(2026, 11, 13))
        self.assertEqual([(e["time"], e["kind"], e.get("start_at", "")[11:19]) for e in tl][:3],
                         [("18:00", "alarm", "18:00:10"), ("18:00", "alarm", "18:00:30"), ("18:00", "stat", "")])

    def test_old_shape_without_subject_still_works(self):
        """钉：工具结果里没有 subject / end（旧结果、别的来源）不报错：对象写「未知」，时间线那一行没有对象键和网关，
        结束时刻按开始 + 时长算。"""
        m = ti.FakeModel(lambda msgs: {"summary": "正常。", "findings": []})
        out = InsightRunner(ti.cfg(), ti.registry(), m, now=lambda: ti.NOW).daily_report("st-lab-01", date(2026, 11, 13))
        self.assertEqual(out.status, "ok", out.error)
        self.assertEqual({a["object"] for a in alarm_items(m.calls[0]["messages"][-1]["content"])}, {"未知"})
        rows = [e for e in out.payload["timeline"] if e["kind"] == "alarm"]
        self.assertEqual([(e["time"], e["objects"], e["gateway"], e["end_at"]) for e in rows],
                         [("17:51", [], None, "2026-11-13T18:06:52+08:00"), ("18:34", [], None, "2026-11-13T18:34:40+08:00")])

    def test_model_followup_alarms_also_marked(self):
        """钉：模型补查的 get_alarms 结果同样补对象和编号（不然补查回来的告警又是「未知」）。去掉补查后的 _mark_alarms → 红。"""
        args = json.dumps({"site": "st-lab-01", "hours": 2})
        m = ti.FakeModel(lambda msgs: ModelReply(content=None, tool_calls=[ToolCall("t1", "get_alarms", args)]),
                         lambda msgs: {"summary": "正常。", "findings": []})
        out = runner(m, TWO).patrol("st-lab-01", ti.NOW)
        self.assertEqual(out.status, "ok", out.error)
        p = m.calls[-1]["messages"][-1]["content"]
        extra = json.loads(re.search(r"^### C\d+ 补查 get_alarms（.*\n(.*)$", p, re.M).group(1))["items"]
        self.assertEqual([(a["id"], a["object"], a["gateway"]) for a in extra],
                         [(ID_A, "meter-a1 A 区电表", "gw-a-01"), (ID_B, "ai-b1 B 区采集器", "gw-b-01")])

    def test_long_alarm_list_drops_whole_items(self):
        """钉：告警清单超过单个工具结果的篇幅上限时，从后往前整条去掉并注明条数，不从一条告警的中间截断
        （截断后那条的起止时间、对象缺一半，模型没法核对）。去掉 _fit_alarms → 这一段不是合法 JSON，红。"""
        al = {"total": 20, "items": [alarm("测点无数据", "meter-a1", f"{h:02d}:00:00", f"{h:02d}:05:00", 300,
                                           desc="p_total、energy_imp_kwh 超过 60 s 无有效数据（阈值 = max(60, 3 × 预期周期)）" * 3)
                                     for h in range(20)]}
        m = ti.FakeModel(lambda msgs: {"summary": "正常。", "findings": []})
        out = runner(m, al).patrol("st-lab-01", ti.NOW)
        self.assertEqual(out.status, "ok", out.error)
        line = re.search(r"^### C\d+ 告警记录（.*\n(.*)$", m.calls[0]["messages"][-1]["content"], re.M).group(1)
        self.assertLessEqual(len(line), ti.cfg().loop.max_tool_result_chars)
        got = json.loads(line)
        self.assertTrue(0 < len(got["items"]) < 20)
        n = len(got["items"])
        self.assertEqual(got["items_note"], f"篇幅有限，这里只列出前 {n} 条明细，另有 {20 - n} 条没有列出（没有它们的对象和起止时间）；"
                                            "事实表里 items[…].duration_s 仍然每条一行，多出来的就是没列出的那几条，引用它们时不要推断对象和先后")
        p = m.calls[0]["messages"][-1]["content"]
        self.assertEqual(len(re.findall(r"^F\d+ C\d+ items\[.*\]\.duration_s = ", p, re.M)), 20)   # 事实表仍是 20 行，说明里讲了
        # 说明里的「前 N 条」「另有 M 条」不算可以引用的数（说明只在拼提示词时加，不进已知数值）：模型照抄这两个数仍标未核实
        say = lambda msgs: {"summary": f"另有 {20 - n} 条待查，已看 {n} 条。", "findings": []}  # noqa: E731
        m2 = ti.FakeModel(say, say)
        out2 = runner(m2, al).patrol("st-lab-01", ti.NOW)
        self.assertEqual(out2.payload["checks"]["unverified_numbers"].get("summary"), [f"{20 - n} 条", f"{n} 条"])
        self.assertGreater(20 - n, 1)
        self.assertTrue(all(a["end"] and a["object"] == "meter-a1 A 区电表" for a in got["items"]))

    def test_single_alarm_over_limit_keeps_zero_items_and_note(self):
        """钉（Codex 第 1 轮必须修 2）：单条告警本身就超过上限（描述 7000 字）→ 一条也不留，只留完整的说明，结果是合法 JSON；
        明细以外的部分（按类型汇总）本身也放不下 → 只留总条数和说明。原来至少留一条，再被 _clip_json 从中间截断 → 红。"""
        n = 6000
        s = insight._clip_json(insight._fit_alarms({"items": [{"object": "a", "desc": "甲" * 7000}]}, n), n)
        got = json.loads(s)
        self.assertEqual(got["items"], [])
        self.assertEqual(got["items_note"], "篇幅有限，1 条明细一条也没有列出（没有它们的对象和起止时间）；"
                                            "事实表里 items[…].duration_s 仍然每条一行，多出来的就是没列出的那几条，引用它们时不要推断对象和先后")
        # 前两条放得下、第三条超长：留两条
        got = json.loads(insight._clip_json(insight._fit_alarms(
            {"items": [{"object": "a", "desc": "短"}, {"object": "b", "desc": "短"}, {"object": "c", "desc": "甲" * 7000}]}, n), n))
        self.assertEqual([a["object"] for a in got["items"]], ["a", "b"])
        self.assertTrue(got["items_note"].startswith("篇幅有限，这里只列出前 2 条明细，另有 1 条没有列出"))
        # 按类型汇总本身就超长
        r = {"total": 3, "by_rule": {f"规则{i}": {"count": i, "total_duration_s": i} for i in range(400)},
             "items": [{"object": "a", "desc": "短"}]}
        s = insight._clip_json(insight._fit_alarms(r, n), n)
        got = json.loads(s)
        self.assertLessEqual(len(s), n)
        self.assertEqual(set(got), {"total", "items", "items_note"})
        self.assertEqual((got["total"], got["items"]), (3, []))
        self.assertTrue(got["items_note"].endswith("；按类型的汇总也因篇幅没有列出，见事实表"))

    def test_long_alarm_list_note_never_clipped(self):
        """钉（Opus 第 1 轮建议 1）：去尾时连末尾的说明一起量长度——不管每条多长，结果都是完整、合法的 JSON，说明一字不少，
        长度不超上限。原来只按不带说明的长度留 40 字余量：每条 desc 164 字、20 条时说明被从中间截断。把量长度改回不带说明 → 红。"""
        n = ti.cfg().loop.max_tool_result_chars
        for size in range(120, 220, 4):
            al = {"total": 20, "items": [alarm("测点无数据", "meter-a1", f"{h:02d}:00:00", f"{h:02d}:05:00", 300, desc="数" * size)
                                         for h in range(20)]}
            c = Call("get_alarms", {}, "告警记录", ok=True, result=al)
            annotate_alarms(c, alarm_objects(OV))
            s = insight._clip_json(insight._fit_alarms(slim("get_alarms", c.result, "告警记录"), n), n)
            got = json.loads(s)    # 合法 JSON（被 _clip_json 截过就不是）
            self.assertLessEqual(len(s), n)
            k = len(got["items"])
            if k < 20:
                self.assertTrue(got["items_note"].startswith(f"篇幅有限，这里只列出前 {k} 条明细，另有 {20 - k} 条没有列出"), size)
                self.assertTrue(got["items_note"].endswith("引用它们时不要推断对象和先后"), size)


class GatewayNameDurationTest(unittest.TestCase):
    """12-09 线上第一次巡检（实验台，模型调用 0 次的回放）发现的两处：对象只写网关编号；summary 写成「已持续 551820 s 秒」。
    另外「网关来源 IP 变化」是一次性事件（库里要等下次再换 IP 才结束），进提示词不给持续时长，不写「仍在持续」。"""
    OV_NAMED = {**OV, "gateways": [{"id": "gw-a-01", "name": "A 区网关", "online": True, "age_s": 0.4},
                                   {"id": "gw-b-01", "name": "", "online": True, "age_s": 0.6}]}

    def marked(self, *items):
        c = Call("get_alarms", {}, "告警记录", ok=True, result={"items": list(items)})
        annotate_alarms(c, alarm_objects(self.OV_NAMED))
        return c

    def test_gateway_object_has_name(self):
        """钉：网关告警的对象写「网关 名称（编号）」，没有名称的照旧写编号；所属网关 / 对象键仍是编号（合并、时间线不变）。"""
        c = self.marked(alarm("网关离线", "gw-a-01", "17:51:00", "18:06:00", 900, rule_id="gateway_offline"),
                        alarm("网关离线", "gw-b-01", "17:51:00", "18:06:00", 900, rule_id="gateway_offline"))
        got = [(a["object"], a["object_key"], a["gateway"]) for a in c.result["items"]]
        self.assertEqual(got, [("网关 A 区网关（gw-a-01）", "网关/gw-a-01", "gw-a-01"), ("网关 gw-b-01", "网关/gw-b-01", "gw-b-01")])
        self.assertEqual(insight._gateway_state(self.OV_NAMED)["label"], "A 区网关（gw-a-01）、gw-b-01")

    def test_human_duration(self):
        cases = {0: "0 秒", 45: "45 秒", 600: "10 分钟", 3600: "1 小时", 12000: "3 小时 20 分钟", 86400: "约 1 天",
                 551820: "约 6 天 9 小时", 1209599: "约 13 天 23 小时"}
        self.assertEqual({k: insight.human_duration(k) for k in cases}, cases)

    def test_duration_placeholder_readable(self):
        """回归样例（12-09 15:05 那次的写法）：summary 里 {F…} 引用告警持续秒数，后面模型又写了「秒」→
        代码换成「约 6 天 9 小时」，吞掉多写的「秒」，且这几个数算核对过（不进 unverified_numbers）。"""
        c = self.marked(alarm("网关离线", "gw-a-01", "05:48:00", None, 551820, rule_id="gateway_offline"))
        facts = facts_for(c, 1)
        fid = next(f.id for f in facts if f.path.endswith(".duration_s"))
        for tail in (" 秒。", "秒。", " s。", "。"):
            raw = {"summary": f"网关离线，已持续 {{{fid}}}{tail}", "findings": []}
            summary, _, checks = insight.materialize(raw, facts, [], [c])
            self.assertEqual(summary, "网关离线，已持续 约 6 天 9 小时。", tail)
            self.assertEqual(checks["unverified_numbers"], {}, tail)
        summary, _, checks = insight.materialize({"summary": "已持续 551820 s 秒", "findings": []}, facts, [], [c])
        self.assertEqual(checks["unverified_numbers"], {})      # 原样照抄秒数仍算核对过（只是不好看；提示词要求用占位符）

    def test_duration_fragment_only_exempt_where_filled(self):
        """只有占位符换出来的那段人话时长免核；模型自己写的「9 小时」「20 分钟」仍算未核实（不把拆出来的数当已知值）。
        吞单位只吞「秒钟 / 秒 / s」本身，不吞「秒表」、不吞「s2」。"""
        c = self.marked(alarm("网关离线", "gw-a-01", "05:48:00", None, 551820, rule_id="gateway_offline"))
        facts = facts_for(c, 1)
        fid = next(f.id for f in facts if f.path.endswith(".duration_s"))
        _, _, checks = insight.materialize({"summary": f"已持续 {{{fid}}}，其中 9 小时、20 分钟无数据。", "findings": []}, facts, [], [c])
        self.assertEqual(checks["unverified_numbers"].get("summary"), ["9 小时", "20 分钟"])
        bad = []
        by = {f.id: f for f in facts}
        self.assertEqual(insight.fill_placeholders(f"{{{fid}}} 秒钟", by, {}, bad), "约 6 天 9 小时")
        self.assertEqual(insight.fill_placeholders(f"{{{fid}}} 秒表", by, {}, bad), "约 6 天 9 小时 秒表")
        self.assertEqual(insight.fill_placeholders(f"{{{fid}}} s2", by, {}, bad), "约 6 天 9 小时 s2")

    def test_gateway_name_digits_not_values(self):
        """网关名称里的数字不算已知值（「37 kW 网关」不能让模型写的「37 kW」过核），在文字里引用名称也不报未核实。"""
        ov = Call("get_site_overview", {}, "站点总览", ok=True,
                  result={**self.OV_NAMED, "gateways": [{"id": "gw-a-01", "name": "37 kW 网关", "online": True, "age_s": 0.4},
                                                        {"id": "gw-b-01", "name": "2 号网关", "online": True, "age_s": 0.6}]})
        _, _, checks = insight.materialize({"summary": "2 号网关在线，37 kW 网关在线；有 37 kW 异常。", "findings": []}, [], [], [ov])
        self.assertEqual(checks["unverified_numbers"].get("summary"), ["37 kW"])

    def test_new_ip_event_rule_summary_has_no_duration(self):
        """真实 get_alarms 结果还有按规则的汇总 by_rule：一次性事件的累计时长也不给模型、不进事实表（只留条数）；
        counts 里「进行中」含一次性事件时附一句说明。别的规则的汇总照旧。巡检和日报都经 slim，同一处处理。"""
        c = self.marked(alarm("网关来源 IP 变化", "gw-a-01", "05:48:00", None, 551820, rule_id="gateway_new_ip"),
                        alarm("网关离线", "gw-b-01", "17:51:00", None, 900, rule_id="gateway_offline"))
        c.result = {**c.result, "counts": {"active": 2}, "by_rule": {"网关来源 IP 变化": {"count": 1, "total_duration_s": 551820},
                                                                      "网关离线": {"count": 1, "total_duration_s": 900}}}
        sl = slim("get_alarms", c.result)
        self.assertEqual(sl["by_rule"], {"网关来源 IP 变化": {"count": 1}, "网关离线": {"count": 1, "total_duration_s": 900}})
        self.assertIn("1 条一次性事件（网关来源 IP 变化）", sl["counts_note"])
        self.assertFalse([f.path for f in facts_for(c, 1) if "网关来源 IP 变化" in f.path and f.path.endswith("duration_s")])
        c.result = {**c.result, "items": [c.result["items"][1]]}
        self.assertNotIn("counts_note", slim("get_alarms", c.result))

    def test_new_ip_is_event_without_duration(self):
        """钉：网关来源 IP 变化进提示词时 end 写「一次性事件」、没有 duration_s / active，事实表里也没有它的持续时长；
        别的告警照旧。系统提示词第 8 条说明怎么写这类事件、时长要用占位符。"""
        c = self.marked(alarm("网关来源 IP 变化", "gw-a-01", "05:48:00", None, 551820, rule_id="gateway_new_ip", desc="新 IP"),
                        alarm("网关离线", "gw-b-01", "17:51:00", None, 900, rule_id="gateway_offline"))
        ev, other = slim("get_alarms", c.result)["items"]
        self.assertEqual((ev["end"], ev["object"], ev["desc"]), (insight.EVENT, "网关 A 区网关（gw-a-01）", "新 IP"))
        self.assertNotIn("duration_s", ev)
        self.assertNotIn("active", ev)
        self.assertEqual((other["end"], other["duration_s"]), (ONGOING, 900))
        self.assertEqual([f.path for f in facts_for(c, 1) if f.path.startswith("items[")],
                         ["items[网关离线|gw-b-01|2026-11-13T17:51:00].duration_s"])
        rule = SYSTEM.split("\n8. ", 1)[1].split("\n9. ", 1)[0]
        for words in ("end 写「一次性事件」的（例如网关来源 IP 变化）是某一刻发生的事", "不说「仍在持续」",
                      "写持续时长时用占位符 {F…}", "后面不要再写「秒」等单位"):
            self.assertIn(words, rule, words)
        self.assertEqual(insight.EVENT_RULES, frozenset({"gateway_new_ip"}))


class ToolFieldsTest(unittest.TestCase):
    """取数工具把告警的对象、设备的所属网关带出来（接口本来就返回，工具原来丢掉了）。"""

    def tools(self, fx):
        class Api:
            def get(self, path, params=None):
                return {"/api/realtime": fx["realtime"], "/api/overview": fx["overview"], "/api/alarms": fx["alarms"]}[path]
        return {t.name: t for t in data.build(Api())}

    def test_subject_and_gateway_passed_through(self):
        """钉：get_alarms 每条带 subject、rule_id（/api/alarms 的 subject、rule 原样）、起止时间；get_site_overview 的设备带 gateway
        （/api/realtime 的 gateway 原样）。字段清单写死：以后再往工具结果里加设备 / 告警信息，要回来看可见范围。
        去掉 data.py 里的 subject 或 gateway → 红。"""
        fx = json.loads(FIXTURE.read_text(encoding="utf-8"))
        t = self.tools(fx)
        al = t["get_alarms"].fn(site=fx["site"], hours=24)
        self.assertEqual(set(al["items"][0]), {"title", "rule", "rule_id", "severity", "site", "subject", "start", "end", "active",
                                               "duration_s", "desc", "trigger_rule", "acked"})
        self.assertEqual([a["rule_id"] for a in al["items"][-2:]], ["point_stale", "gateway_offline"])
        self.assertEqual([(a["subject"], a["end"]) for a in al["items"][:1] + al["items"][-1:]],
                         [("lora-b2", None), ("gw-a-01", "2026-11-20T18:06:10+08:00")])
        ov = t["get_site_overview"].fn(site=fx["site"])
        self.assertEqual([(d["code"], d["gateway"]) for d in ov["devices"]],
                         [("meter-a1", "gw-a-01"), ("ai-b1", "gw-b-01"), ("lora-b2", "gw-b-01")])
        self.assertEqual(set(ov["devices"][0]), {"code", "name", "type", "model", "status", "gateway", "points"})


def replay_timeline(fx: dict) -> list[dict]:
    """用一份回放样例（可以是改过的副本）经真实的取数工具生成日报，返回时间线。"""
    class Api:
        def get(self, path, params=None):
            return {"/api/realtime": fx["realtime"], "/api/overview": fx["overview"], "/api/alarms": fx["alarms"]}[path]
    reg = Registry()
    for t in data.build(Api()):
        reg.register(t)
    cfg = AgentCfg(model=ModelCfg(), platform=PlatformCfg(), loop=LoopCfg(tool_timeout_s=2), sites={},
                   insight=InsightCfg(run_timeout_s=30))
    m = ti.FakeModel(lambda msgs: {"summary": "正常。", "findings": []})
    now = datetime.fromisoformat(fx["now"])
    out = InsightRunner(cfg, reg, m, now=lambda: now).daily_report(fx["site"], date.fromisoformat(fx["day"]))
    assert out.status == "ok", out.error
    return out.payload["timeline"]


class ReplayBase:
    """回放用例（REVIEW.md 第 11 节的回放集）：一份样例经真实的取数工具（data.build）走一遍日报和巡检。子类指定样例文件。"""
    NAME = ""

    @classmethod
    def setUpClass(cls):
        cls.fx = fx = json.loads((FIXTURES / cls.NAME).read_text(encoding="utf-8"))

        class Api:
            def get(self, path, params=None):
                return {"/api/realtime": fx["realtime"], "/api/overview": fx["overview"], "/api/alarms": fx["alarms"]}[path]
        cls.reg = Registry()
        for t in data.build(Api()):
            cls.reg.register(t)
        cls.cfg = AgentCfg(model=ModelCfg(), platform=PlatformCfg(), loop=LoopCfg(tool_timeout_s=2), sites={},
                           insight=InsightCfg(run_timeout_s=30))
        cls.now = datetime.fromisoformat(fx["now"])

    def run_daily(self):
        m = ti.FakeModel(lambda msgs: {"summary": "正常。", "findings": []})
        out = InsightRunner(self.cfg, self.reg, m, now=lambda: self.now).daily_report(self.fx["site"],
                                                                                    date.fromisoformat(self.fx["day"]))
        self.assertEqual(out.status, "ok", out.error)
        return out, m

    def test_daily_timeline_matches_expected(self):
        """钉：这一段数据生成的日报时间线（告警行的起止、对象、所属网关）和 expected.timeline 完全一样。
        前端测试读同一份 expected.timeline，断言合并后是 expected.rows 那几行。"""
        out, _ = self.run_daily()
        self.assertEqual(out.payload["timeline"], self.fx["expected"]["timeline"])

    def test_prompt_has_one_id_per_alarm(self):
        """钉：每条告警在事实表里一个编号，互不相同；每条进提示词的告警都有对象、所属网关（有的话）、开始和结束时间，
        还没恢复的那条写「仍在持续」；提示词里没有站码。模型调用 1 次（假模型）。"""
        out, m = self.run_daily()
        p = m.calls[0]["messages"][-1]["content"]
        n = len(self.fx["alarms"]["items"])
        ids = re.findall(r"^F\d+ C\d+ items\[(.*)\]\.duration_s = ", p, re.M)
        self.assertEqual(ids, self.fx["expected"]["alarm_ids"])
        self.assertEqual(len(set(ids)), n)
        items = alarm_items(p)
        self.assertEqual([[a["id"], a["object"], a.get("gateway"), a["start"], a["end"]] for a in items],
                         self.fx["expected"]["prompt_alarms"])
        self.assertTrue(all(a["object"] and a["start"] and a["end"] for a in items))
        self.assertEqual([a["end"] for a in items if a["active"]], ["仍在持续"])
        self.assertNotIn(self.fx["site"], p)
        self.assertEqual(len(m.calls), 1)


class ReplayTest(ReplayBase, unittest.TestCase):
    """造的数据：7 条告警，其中 ai-b1 的两条「测点无数据」同规则、同时长（原来只有 by_rule 一行）。"""
    NAME = "patrol_replay_synthetic.json"

    def test_fixture_is_marked_synthetic(self):
        self.assertTrue(self.fx["说明"].startswith("造的数据，不是线上导出的"))
        self.assertEqual(len(self.fx["expected"]["alarm_ids"]), 7)

    def test_patrol_prompt_lists_device_gateways(self):
        """钉：巡检（不是日报）的提示词里，站点总览的每台设备带所属网关，告警清单同样带对象。"""
        m = ti.FakeModel(lambda msgs: {"summary": "正常。", "findings": []})
        out = InsightRunner(self.cfg, self.reg, m, now=lambda: self.now).patrol(self.fx["site"], self.now)
        self.assertEqual(out.status, "ok", out.error)
        p = m.calls[0]["messages"][-1]["content"]
        self.assertIn('"code":"ai-b1","name":"B 区模拟量采集器","type":"采集器","model":null,"status":"正常","gateway":"gw-b-01"', p)
        self.assertEqual(len(alarm_items(p)), 7)


class Replay20261204Test(ReplayBase, unittest.TestCase):
    """12 月 4 日彩排那天演示站的 6 条告警（线上只读导出，已改名）：网关离线 31 秒 → 同一网关下三台设备测点无数据 →
    全站出口压力低 → 一台没接网关的空压机加卸载频繁、仍在持续。"""
    NAME = "patrol_replay_20261204.json"

    def test_fixture_source_and_renamed(self):
        """钉：样例写明来源和已改名；里面没有域名、邮箱、http 链接，站码和网关编号是假的（st-replay- / gw-replay- 开头）。"""
        raw = (FIXTURES / self.NAME).read_text(encoding="utf-8")
        self.assertTrue(self.fx["说明"].startswith("来源：2026-12-04 彩排那天演示站的线上只读导出"))
        self.assertIn("已改名", self.fx["说明"])
        self.assertEqual(re.findall(r"https?://|@|\.(?:com|cn|net|io)\b", raw), [])
        self.assertEqual(set(re.findall(r"\bst-[a-z0-9-]+", raw)), {"st-replay-1204"})
        self.assertEqual(set(re.findall(r"\bgw-[a-z0-9-]+", raw)), {"gw-replay-b1"})

    def test_six_alarms_objects(self):
        """钉：6 条告警 6 个编号。网关离线的对象是网关；三台设备的所属网关都是它；出口压力低是站级告警（没有具体设备、
        没有所属网关）；1# 空压机没接在网关下（没有所属网关），仍在持续。"""
        out, m = self.run_daily()
        got = {a["title"]: (a["object"], a.get("gateway"), a["end"]) for a in alarm_items(m.calls[0]["messages"][-1]["content"])}
        self.assertEqual(got, {
            "网关 gw-replay-b1 离线": ("网关 gw-replay-b1", "gw-replay-b1", "2026-12-04T11:13:28+08:00"),
            "meter-c1 测点无数据": ("meter-c1 1# 空压机电表", "gw-replay-b1", "2026-12-04T11:15:52+08:00"),
            "pump-1 测点无数据": ("pump-1 1# 冷却水泵（变频）", "gw-replay-b1", "2026-12-04T11:27:48+08:00"),
            "ai8-01 测点无数据": ("ai8-01 压力采集模块（8CH）", "gw-replay-b1", "2026-12-04T11:15:52+08:00"),
            "出口压力低于下限": ("全站（站级告警，没有具体设备）", None, "2026-12-04T11:16:54+08:00"),
            "1# 空压机（GA37） 加卸载频繁": ("c1 1# 空压机（GA37）", None, "仍在持续")})
        self.assertEqual(len(self.fx["expected"]["alarm_ids"]), 6)

    def test_recorded_reports_only_had_per_rule_rows(self):
        """钉（对照当时的记录）：当时 4 份日报引用的告警证据全是按规则汇总的 by_rule.<规则>.…（三条测点无数据只有「3 条 / 1075 s」
        一行）；现在同一段数据的事实表里三条各有一行，时长分别是 164 / 880 / 31 s。当时记录的时间线只有 time / event / kind。"""
        rec = self.fx["recorded"]
        self.assertTrue(rec["evidence_paths"] and all(p.startswith("by_rule.") for p in rec["evidence_paths"]))
        self.assertTrue(all(set(e) == {"time", "event", "kind"} for e in rec["timeline"]))
        # 当时的时间线把同一分钟的 pump-1、meter-c1 写成一条「测点无数据 × 2」；现在两台各占一行，其余几行文字一样
        old = [e["event"] for e in rec["timeline"]]
        self.assertIn("警告告警：测点无数据 × 2（pump-1 测点无数据、meter-c1 测点无数据）", old)
        new = [e["event"] for e in self.fx["expected"]["timeline"]]
        self.assertEqual([x for x in old if "× 2" not in x], [x for x in new if "pump-1" not in x and "meter-c1" not in x])
        _, m = self.run_daily()
        p = m.calls[0]["messages"][-1]["content"]
        stale = re.findall(r"^F\d+ C\d+ items\[测点无数据\|(.*?)\|.*\]\.duration_s = (\d+) s$", p, re.M)
        self.assertEqual(sorted(stale), [("ai8-01", "31"), ("meter-c1", "164"), ("pump-1", "880")])
        self.assertIn("by_rule.测点无数据.total_duration_s = 1075 s", p)


class ChatToolResultTest(unittest.TestCase):
    """命令行问答（python -m newco.agent ask / chat）用的是同一套取数工具，工具结果不经 slim、原样（截到 6000 字）给模型。"""

    def test_twenty_alarms_not_truncated_and_no_code_only_fields(self):
        """钉（自审建议 6）：20 条真实长度的告警（12 月 4 日样例的 6 条循环凑数），问答里工具结果不截断、是完整的 JSON、20 条都在；
        只给程序用的 rule_id 不进问答的提示词（不占篇幅）；subject（告警对象）进，这是新增给模型看的字段。
        去掉 loop 里去 rule_id 的那一步 → 超过 6000 字被从中间截断，红。巡检 / 日报直接调工具，照常拿得到 rule_id。"""
        fx = json.loads((FIXTURES / "patrol_replay_20261204.json").read_text(encoding="utf-8"))
        src = fx["alarms"]["items"]
        alarms = {**fx["alarms"], "total": 20, "items": [src[i % len(src)] for i in range(20)]}

        class Api:
            def get(self, path, params=None):
                return {"/api/realtime": fx["realtime"], "/api/overview": fx["overview"], "/api/alarms": alarms}[path]
        reg = Registry()
        for t in data.build(Api()):
            reg.register(t)
        raw = reg.run("get_alarms", {"site": fx["site"], "hours": 24})
        self.assertEqual({a["rule_id"] for a in raw["items"]}, {"gateway_offline", "point_stale", "pressure_low", "cycles_high"})

        class Model:
            calls = []

            def complete(self, messages, tools, *, timeout_s, tool_choice=None):
                self.calls.append([dict(x) for x in messages])
                if len(self.calls) == 1:
                    return ModelReply(content=None, tool_calls=[ToolCall(id="c1", name="get_alarms",
                                                                         arguments=json.dumps({"site": fx["site"], "hours": 24}))], usage={})
                return ModelReply(content="完成", usage={})
        m = Model()
        r = Agent(m, reg, LoopCfg(tool_timeout_s=2), "SYS").ask("今天有哪些告警")
        self.assertEqual(r.answer, "完成")
        content = next(x["content"] for x in m.calls[-1] if x["role"] == "tool")
        self.assertLessEqual(len(content), LoopCfg().max_tool_result_chars)
        self.assertNotIn("已截断", content)
        got = json.loads(content)
        self.assertEqual(len(got["items"]), 20)
        self.assertNotIn("rule_id", content)
        self.assertEqual(got["items"][0]["subject"], src[0]["subject"])


if __name__ == "__main__":
    unittest.main()
