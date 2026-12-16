"""自动化 A 期 R3b：判定核心和一句人话（newco/rule_core.py）。纯函数，不要库。"""
import unittest
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from newco import device_types
from newco import rule_core as C
from newco import rule_schema as S
from tests.test_rule_schema import CTX, low, rule

TZ = ZoneInfo("Asia/Shanghai")
T0 = datetime(2026, 12, 16, 10, 0, tzinfo=TZ)   # 周三


def rd(v=0.7, age=1.0, q="GOOD", good=None, iv=1, **kw):
    return C.Reading(v, q, age, age if good is None and q == "GOOD" else good, iv, **kw)


class Sim:
    """按固定间隔喂 step，记事件发生在第几秒。"""

    def __init__(self, content, subject=1, cal=None, t0=T0, every=10):
        self.c, self.subject, self.cal, self.t0, self.every = content, subject, cal or C.Calendar(TZ), t0, every
        self.st, self.t, self.log = C.State(), 0, []

    def run(self, seconds, units, version=None, roundtrip=False):
        for _ in range(seconds // self.every):
            self.st, ev = C.step(self.c, self.subject, self.st, C.Inputs(units, self.cal, 86400), self.t0 + timedelta(seconds=self.t), version)
            if roundtrip:   # 存进库再读出来
                self.st = C.State(**asdict(self.st))
            self.log += [(self.t, e.kind) for e in ev]
            self.t += self.every
        return self

    def skip(self, seconds):
        self.t += seconds
        return self


def unit(v, **kw):
    return {1: C.Unit({"p_outlet": rd(v, **kw)})}


LOST = {1: C.Unit({"p_outlet": rd(0.5, age=100)})}
OFF = {1: C.Unit({"p_outlet": rd(0.5)}, online=False)}


class StepTest(unittest.TestCase):
    def test_hold_then_fire_once(self):
        s = Sim(rule(for_s=60)).run(50, unit(0.5)).run(10, unit(0.7)).run(120, unit(0.5))
        self.assertEqual(s.log, [(120, "fire")])   # 第一次只攒了 50 秒就断了，从 60 秒重新算
        self.assertEqual(Sim(rule()).run(30, unit(0.5)).log, [(0, "fire")])
        self.assertEqual(Sim(rule()).run(30, unit(0.6)).log, [])   # 低于，不含相等

    def test_clear_after_and_hysteresis(self):
        c = rule(low(clear=0.62), clear_after_s=30)
        s = Sim(c).run(10, unit(0.5)).run(60, unit(0.61))           # 回到 0.61：没到恢复值，一直开着
        self.assertEqual((s.log, s.st.phase), ([(0, "fire")], "active"))
        s.run(20, unit(0.62)).run(10, unit(0.61))                    # 刚够恢复值又掉回去：恢复重新计时
        self.assertEqual(s.st.phase, "active")
        s.run(40, unit(0.62))
        self.assertEqual(s.log, [(0, "fire"), (130, "clear")])
        s.run(10, unit(0.61))                                         # 恢复后按触发值判
        self.assertEqual((s.st.phase, len(s.log)), ("idle", 2))
        c = rule({**low(op=">=", value=0.8), "clear": 0.75}, clear_after_s=0)
        self.assertEqual(Sim(c).run(10, unit(0.8)).run(10, unit(0.76)).run(10, unit(0.75)).log, [(0, "fire"), (20, "clear")])

    def test_clear_after_default(self):
        self.assertEqual(Sim(rule()).run(10, unit(0.5)).run(200, unit(0.7)).log, [(0, "fire"), (130, "clear")])

    def test_unknown_freezes(self):
        """数据不可信：不开、不恢复、计时冻结；只在刚变成判不了时给一次 unknown。"""
        for bad in (LOST, OFF, unit(0.5, q="BAD_COMM"), {}, {1: C.Unit({})}):
            s = Sim(rule(for_s=60)).run(30, unit(0.5)).run(40, bad)
            self.assertEqual((s.log, s.st.phase), ([(30, "unknown")], "pending"))
            s.run(60, unit(0.5))   # 已攒 20 秒（0→20），冻结 50 秒（20→70），再攒 40 秒
            self.assertEqual(s.log, [(30, "unknown"), (110, "fire")], bad)
        s = Sim(rule(clear_after_s=60)).run(10, unit(0.5)).run(30, unit(0.7)).run(50, LOST)
        self.assertEqual((s.log, s.st.phase), ([(0, "fire"), (40, "unknown")], "clearing"))
        s.run(60, unit(0.7))
        self.assertEqual(s.log[-1], (130, "clear"))
        s = Sim(rule()).run(10, unit(0.5)).run(3600, LOST)
        self.assertEqual((s.log, s.st.phase), ([(0, "fire"), (10, "unknown")], "active"))

    def test_restart_gap(self):
        """空档超过 60 秒：攒到一半的从头来；已开的告警保持，恢复重新计时。60 秒以内照接。"""
        s = Sim(rule(for_s=60)).run(50, unit(0.5)).skip(60).run(60, unit(0.5))
        self.assertEqual(s.log, [])
        self.assertEqual(s.run(10, unit(0.5)).log, [(170, "fire")])
        self.assertEqual(Sim(rule(for_s=60)).run(50, unit(0.5)).skip(50).run(10, unit(0.5)).log, [(100, "fire")])
        s = Sim(rule(clear_after_s=60)).run(10, unit(0.5)).run(50, unit(0.7)).skip(600).run(60, unit(0.7))
        self.assertEqual((s.log, s.st.phase), ([(0, "fire")], "clearing"))
        self.assertEqual(s.run(10, unit(0.7)).log[-1], (720, "clear"))

    def test_new_version(self):
        s = Sim(rule(for_s=60)).run(50, unit(0.5), 1).run(60, unit(0.5), 2)
        self.assertEqual(s.log, [])                      # 换版本：从头计
        s.run(10, unit(0.5), 2).run(100, unit(0.5), 3)   # 已开的告警按新版本接着判，不重开
        self.assertEqual((s.log, s.st.phase, s.st.version_id), ([(110, "fire")], "active", 3))

    def test_roundtrip_same_result(self):
        """每轮把状态存一次再读出来（线上）和一直留在内存里（回放）结果相同。"""
        def play(roundtrip):
            s = Sim(rule(low(clear=0.62), for_s=40, clear_after_s=30))
            for v, n in ((0.5, 30), (0.7, 10), (0.5, 60), (None, 40), (0.61, 30), (0.65, 20), (None, 20), (0.65, 40), (0.5, 100)):
                s.run(n, LOST if v is None else unit(v), roundtrip=roundtrip)
            return s.log, s.st
        a = play(False)
        self.assertEqual([k for _, k in a[0]], ["fire", "unknown", "unknown", "clear", "fire"])
        self.assertEqual(play(True), a)

    def test_average(self):
        c = rule(low(agg="avg", window_s=300))
        self.assertEqual(Sim(c).run(10, unit(0.9, avg={300: 0.5})).log, [(0, "fire")])
        self.assertEqual(Sim(c).run(10, unit(0.5, avg={300: 0.9})).log, [])
        self.assertEqual(Sim(c).run(10, unit(0.5, avg={300: None})).log, [(0, "unknown")])


class EvaluateTest(unittest.TestCase):
    def ev(self, content, units=None, subject=1, now=T0, cal=None, back=86400):
        return C.evaluate(content, subject, C.Inputs(units or {}, cal or C.Calendar(TZ), back), now, False)[0]

    def test_states(self):
        def st(to, u):
            return self.ev(rule({"type": "state_change", "targets": [1], "to": to}), {1: u})
        for run, want in ((True, (True, False)), (False, (False, True)), (None, (None, None))):
            self.assertEqual((st("running", C.Unit(running=run)), st("stopped", C.Unit(running=run))), want)
        self.assertEqual([st("fault", C.Unit({"fault": rd(v)})) for v in (1, 0)], [True, False])
        self.assertIsNone(st("fault", C.Unit({"fault": rd(1, age=999)})))
        dead, live = rd(1, age=100), rd(1)
        self.assertEqual(st("offline", C.Unit({"a": dead, "b": C.Reading()})), True)
        self.assertEqual(st("offline", C.Unit({"a": dead, "b": live})), False)
        self.assertEqual(st("offline", C.Unit({"a": rd(1, age=170, iv=60)})), False)   # 慢测点按它自己的周期
        for to in S.STATES:   # 网关断了：另有「网关离线」告警，这里不判
            self.assertIsNone(st(to, C.Unit({"a": dead, "fault": rd(1)}, online=False, running=True)))
        self.assertIsNone(st("offline", C.Unit()))

    def test_data_gap(self):
        def gap(readings, online=True, **kw):
            return self.ev(rule({"type": "data_gap", "targets": [1], "gap_s": 600, **kw}), {1: C.Unit(readings, online)})
        old, new, bad = rd(1, age=600), rd(1, age=599), rd(1, age=1, q="BAD_COMM", good=700)
        self.assertEqual((gap({"a": old}), gap({"a": new}), gap({"a": bad}), gap({"a": C.Reading()})), (True, False, True, True))
        self.assertFalse(gap({"a": old, "b": new}))                  # 没指定读数：整台都没数据才算
        self.assertTrue(gap({"a": old, "b": new}, keys=["a", "b"]))  # 指定了：断一个就算
        self.assertIsNone(gap({"a": old}, online=False))
        self.assertTrue(gap({"a": old}, keys=["a", "zz"]))           # zz 已经撤掉：断了的照样算
        self.assertIsNone(gap({"a": new}, keys=["a", "zz"]))

    def test_not_found_needs_enough_lookback(self):
        """「没找到 GOOD」只说明回看的那段时间里没有：看得不够远就按未知，不提前报中断。"""
        none, old, new = C.Reading(), rd(1, age=700), rd(1, age=1)
        gap = {"type": "data_gap", "targets": [1], "gap_s": 3600}
        for rs, keys, back, want in (
                ({"a": none}, None, 600, None), ({"a": none}, None, 3600, True), ({"a": none}, ["a"], 600, None), ({"a": none}, ["a"], 3600, True),
                ({"a": none, "b": new}, None, 600, False), ({"a": none, "b": old}, None, 600, False),
                ({"a": none, "b": new}, ["a", "b"], 600, None), ({"a": none, "b": rd(1, age=3600)}, ["a", "b"], 600, True)):
            c = rule({**gap, **({"keys": keys} if keys else {})})
            self.assertIs(self.ev(c, {1: C.Unit(rs)}, back=back), want, (rs, keys, back))
            self.assertEqual(C.needs(c).lookback_s, 3600)
        off = rule({"type": "state_change", "targets": [1], "to": "offline"})
        slow = {1: C.Unit({"a": C.Reading(iv=900)})}   # 15 分钟一条的读数：看够 45 分钟才能说离线
        self.assertEqual([self.ev(off, slow, back=b) for b in (600, 2700)], [None, True])
        c = rule(conds=[{"type": "fresh", "devices": [1], "within_s": 7200}])
        self.assertEqual(C.needs(c).lookback_s, 7200)
        self.assertEqual(C.needs(rule(conds=[{"type": "fresh", "devices": [1]}])).lookback_s, S.FRESH_S)

    def test_three_valued_and_or(self):
        t, f, u = ({"type": "compare", "device": i, "key": "p_tank", "op": "<", "value": 1} for i in (10, 11, 12))
        units = {**unit(0.5), 10: C.Unit({"p_tank": rd(0.5)}), 11: C.Unit({"p_tank": rd(2)}), 12: C.Unit({"p_tank": rd(0.5, age=999)})}
        for op, items, want in (("and", [t, t], True), ("and", [t, f], False), ("and", [t, u], None), ("and", [f, u], False),
                                ("or", [f, f], False), ("or", [f, t], True), ("or", [u, t], True), ("or", [u, f], None),
                                ("and", [t, {"op": "or", "items": [f, t]}], True), ("or", [f, {"op": "and", "items": [t, u]}], None)):
            self.assertIs(self.ev(rule(conds=items, op=op), units), want, (op, want))
        self.assertIs(self.ev(rule(conds=[f]), {**units, **LOST}), False)   # 触发读数断了，但条件已经不成立
        self.assertIs(self.ev(rule(conds=[t]), {**units, **unit(0.7)}), False)

    def test_fresh_makes_whole_rule_unknown(self):
        fresh = {"type": "fresh", "devices": ["$target", 10], "within_s": 30}
        yes = {"type": "state", "device": 2, "is": "running"}
        ok = {**unit(0.5), 2: C.Unit(running=True), 10: C.Unit({"a": rd(1, age=30)})}
        self.assertTrue(self.ev(rule(conds=[fresh]), ok))
        for op in ("and", "or"):
            self.assertIsNone(self.ev(rule(conds=[yes, fresh], op=op), {**ok, 10: C.Unit({"a": rd(1, age=31)})}))
        self.assertIsNone(self.ev(rule(conds=[fresh]), {**ok, 10: C.Unit({"a": rd(1, age=1)}, online=False)}))   # 网关断了，最后一条再新也不算
        later = {"type": "fresh", "devices": [1]}
        self.assertIsNone(self.ev(rule(conds=[fresh, later]), {**ok, 10: C.Unit({"a": rd(1, age=31)})}))         # 前一条不新鲜，后一条新鲜
        self.assertIsNone(self.ev(rule(conds=[fresh, later]), {**ok, 1: unit(0.7)[1], 10: C.Unit({"a": rd(1, age=31)})}))   # 触发不成立也一样：不能在数据不可信时恢复

    def test_period(self):
        cal = C.Calendar(TZ, {date(2026, 12, 18): "holiday", date(2026, 12, 19): "workday"}, {date(2026, 12, 17): "off", date(2026, 12, 19): "off"})

        def at(p, day, hm, c=cal):
            return C.in_period(p, datetime(2026, 12, day, *hm, tzinfo=TZ).astimezone(timezone.utc), c)
        day = {"during": ["08:00", "20:00"]}
        self.assertEqual([at(day, 16, t) for t in ((7, 59), (8, 0), (19, 59), (20, 0))], [False, True, True, False])
        night = {"during": ["20:00", "07:00"], "days": "workday"}
        plain = C.Calendar(TZ)
        # 周五 18 日晚上到周六凌晨算周五；周六晚上、周日凌晨不算
        self.assertEqual([at(night, d, t, plain) for d, t in ((18, (23, 0)), (19, (6, 59)), (19, (7, 0)), (19, (23, 0)), (20, (3, 0)), (21, (3, 0)))],
                         [True, True, False, False, False, False])
        wd = {"days": "workday"}
        self.assertEqual([at(wd, d, (9, 0)) for d in (16, 17, 18, 19, 20)], [True, False, False, False, False])   # 例外日压过法定、调休
        self.assertTrue(at(wd, 19, (9, 0), C.Calendar(TZ, cal.holidays)))                                          # 调休上班
        self.assertTrue(at({**wd, "calendar": False}, 17, (9, 0)))
        self.assertEqual([at({"days": "offday"}, d, (9, 0)) for d in (16, 17)], [False, True])
        self.assertEqual([at({"days": [6, 7]}, d, (9, 0)) for d in (18, 19, 20)], [False, True, True])
        self.assertEqual([at({"at": "08:30"}, 16, t) for t in ((8, 29), (8, 30), (8, 31))], [False, True, False])

    def test_schedule_at_fires_once_a_day(self):
        s = Sim(rule({"type": "schedule", "at": "10:01"}), subject=None).run(86400 + 600, {})
        self.assertEqual([k for _, k in s.log], ["fire", "clear", "fire", "clear"])
        self.assertEqual((s.log[0][0], s.log[2][0]), (60, 86460))

    def test_needs_covers_everything_used(self):
        c = rule(low(targets=[1, 2], agg="avg", window_s=300), [
            {"type": "state", "device": 3, "is": "running"}, {"type": "state", "device": 4, "is": "fault"}, {"type": "state", "device": "$target", "is": "offline"},
            {"op": "or", "items": [{"type": "compare", "device": 5, "key": "p_tank", "op": "<", "value": 1}, {"type": "fresh", "devices": [6, "$target"]}]}])
        n = C.needs(c)
        self.assertEqual(n.readings, {(1, "p_outlet"), (2, "p_outlet"), (4, "fault"), (5, "p_tank")})
        self.assertEqual((n.averages, n.running, n.whole), ({(1, "p_outlet", 300), (2, "p_outlet", 300)}, {3}, {1, 2, 6}))
        n = C.needs(rule({"type": "data_gap", "targets": [1], "gap_s": 60, "keys": ["a"]}))
        self.assertEqual((n.readings, n.whole), ({(1, "a")}, frozenset()))
        self.assertEqual(C.needs(rule({"type": "data_gap", "targets": [1], "gap_s": 60})).whole, {1})

    def test_detail_for_run_record(self):
        ok, d = C.evaluate(rule(conds=[{"type": "compare", "device": 3, "key": "p_tank", "op": "<", "value": 1}]), 1,
                           C.Inputs({**unit(0.5), 3: C.Unit({"p_tank": rd(0.8)})}, C.Calendar(TZ)), T0, False)
        self.assertEqual((ok, d), (True, {"value": 0.5, "limit": 0.6, "ok": True, "conditions": [{"value": 0.8, "ok": True}]}))


class SentenceTest(unittest.TestCase):
    NAMES = C.Names({i: d.name for i, d in CTX.devices.items()} | {7: "2# 空压机", 8: "3# 空压机", 9: "4# 空压机"}, frozenset({"p_outlet", "p_tank"}))

    def say(self, *a, names=None, action=False, **kw):
        c = rule(*a, **kw)
        self.assertFalse([i for i in S.check_shape(c)])
        return C.sentence(c, names or self.NAMES, action)

    def test_design_example(self):
        self.assertEqual(self.say(low(clear=0.62), [
            {"type": "period", "during": ["08:00", "20:00"], "days": "workday"},
            {"op": "or", "items": [{"type": "state", "device": 2, "is": "running"}, {"type": "compare", "device": 3, "key": "p_tank", "op": "<", "value": 0.65}]}],
            for_s=300, action=True),
            "工作日 08:00 到 20:00，出口压力低于 0.6 MPa，并且（1# 空压机正在运行，或者储气罐压力低于 0.65 MPa），连续 5 分钟，就产生一条严重级告警。")

    def test_variants(self):
        run, off = {"type": "state", "device": 2, "is": "running"}, {"type": "state", "device": 4, "is": "offline"}
        for want, args, kw in (
            ("出口压力 5 分钟平均值低于 0.6 MPa", (low(agg="avg", window_s=300),), {}),
            ("1# 空压机、2# 空压机其中任意一台正在运行，连续 30 分钟", ({"type": "state_change", "targets": [2, 7], "to": "running"},), {"for_s": 1800}),
            ("1# 空压机等 4 台设备其中任意一台有故障", ({"type": "state_change", "targets": [2, 7, 8, 9], "to": "fault"},), {}),
            ("1# 空压机电表超过 10 分钟没有数据", ({"type": "data_gap", "targets": [6], "gap_s": 600},), {}),
            ("1# 空压机电表的总有功功率超过 90 秒没有数据", ({"type": "data_gap", "targets": [6], "gap_s": 90, "keys": ["p_total"]},), {}),
            ("每天 20:00，并且1# 空压机正在运行", ({"type": "schedule", "at": "20:00"}, [run]), {}),
            ("休息日 20:00 到次日 07:00", ({"type": "schedule", "during": ["20:00", "07:00"], "days": "offday"},), {}),
            ("每周六、周日，1# 空压机正在运行", ({"type": "state_change", "targets": [2], "to": "running"}, [{"type": "period", "days": [7, 6]}]), {}),
            ("出口压力低于 0.6 MPa，并且（1# 空压机正在运行，或者冷机离线）", (low(), [run, off]), {"op": "or"}),
            ("出口压力低于 0.6 MPa，并且（1# 空压机正在运行，或者（1# 空压机正在运行，并且冷机离线））",
             (low(), [run, {"op": "and", "items": [run, off]}]), {"op": "or"}),
            ("出口压力低于 0.6 MPa，并且1# 空压机正在运行，并且冷机离线", (low(), [{"op": "and", "items": [run, off]}]), {"op": "or"}),
            ("出口压力低于 0.6 MPa，并且1# 空压机正在运行，并且冷机离线", (low(), [run, off]), {}),
            ("出口压力低于 0.6 MPa，并且1# 空压机 3 分钟内有数据", (low(), [{"type": "fresh", "devices": [2]}]), {}),
        ):
            with self.subTest(want=want):
                self.assertEqual(self.say(*args, **kw), want)

    def test_signal_names_read_well(self):
        for key, want in (("run", "运行信号高于 0.5"), ("fault", "故障信号高于 0.5"), ("power_on", "通电状态高于 0.5")):
            self.assertIn(want, C.sentence(rule(low(key=key, op=">", value=0.5)), C.Names({1: "冷机"})))

    def test_names_numbers_and_days_are_exact(self):
        names = C.Names({1: "表"}, frozenset({"p_outlet", "p_discharge"}))
        self.assertNotEqual(self.say(names=names), self.say(low(key="p_discharge"), names=names))   # 空压站和水泵的出口压力
        self.assertEqual((C.key_name("p_discharge"), C.key_name("u"), C.key_name("u_ab")), ("出口压力（水泵）", "电压", "AB 线电压"))
        said = {}
        for k in device_types.keys():   # 任何两个读数不能念成一样
            self.assertNotIn(C.key_name(k), said, k)
            said[C.key_name(k)] = k
        self.assertEqual(self.say(low(key="energy_imp_kwh", op=">", value=1234567), names=names), "表的" + C.key_name("energy_imp_kwh") + "高于 1234567 kWh")
        self.assertEqual(self.say({"type": "schedule", "at": "20:00", "days": "workday", "calendar": False}), "周一到周五 20:00")
        self.assertEqual(self.say({"type": "data_gap", "targets": [6], "gap_s": 600, "keys": ["p_total", "energy_imp_kwh"]}),
                         f"1# 空压机电表的总有功功率、{C.key_name('energy_imp_kwh')}其中任意一个超过 10 分钟没有数据")

    def test_device_name_shown_when_key_not_unique(self):
        self.assertEqual(self.say(names=C.Names(self.NAMES.devices)), "出口总管压力变送器的出口压力低于 0.6 MPa")
        self.assertEqual(self.say(low(targets=[1, 3])), "出口总管压力变送器、储气罐压力变送器其中任意一台的出口压力低于 0.6 MPa")
        self.assertEqual(self.say(low(targets=[99]), names=C.Names({})), "设备 99（已移出）的出口压力低于 0.6 MPa")

    def test_target_in_condition(self):
        self.assertEqual(self.say(low(targets=[1, 3]), [{"type": "compare", "device": "$target", "key": "p_tank", "op": ">=", "value": 1}]),
                         "出口总管压力变送器、储气罐压力变送器其中任意一台的出口压力低于 0.6 MPa，并且这台设备的储气罐压力不低于 1 MPa")

    def test_extras(self):
        """那句话没说到的：恢复、标题，设备太多时全部列出来。"""
        for want, c in (
            ([("怎样算恢复", "出口压力回到 0.62 MPa 以上，持续 2 分钟"), ("告警标题", "压力低")], rule(low(clear=0.62), actions=[{"type": "alarm", "severity": "info", "title": "压力低"}])),
            ([("怎样算恢复", "出口压力回到 0.75 MPa 以下，或者别的条件不满足了"), ("告警标题", "用规则名")], rule(low(op=">", value=0.8, clear=0.75), [{"type": "period", "days": "workday"}], clear_after_s=0)),
            ([("怎样算恢复", "出口压力不再低于 0.6 MPa，持续 1 分钟"), ("告警标题", "用规则名")], rule(clear_after_s=60)),
            ([("怎样算恢复", "出口压力高于 0.6 MPa，持续 2 分钟"), ("告警标题", "用规则名")], rule(low(op="<="))),
            ([("怎样算恢复", "出口压力 5 分钟平均值低于 0.6 MPa，持续 2 分钟"), ("告警标题", "用规则名")], rule(low(op=">=", agg="avg", window_s=300))),
            ([("怎样算恢复", "出口压力 5 分钟平均值回到 0.62 MPa 以上，持续 2 分钟"), ("告警标题", "用规则名")], rule(low(clear=0.62, agg="avg", window_s=300))),
            ([("设备", "1# 空压机、2# 空压机、3# 空压机、设备 99（已移出）"), ("怎样算恢复", "上面说的情况没有了，持续 2 分钟"), ("告警标题", "用规则名")], rule({"type": "state_change", "targets": [2, 7, 8, 99], "to": "fault"})),
        ):
            self.assertEqual(C.extras(c, self.NAMES), want)

    def test_facts(self):
        """判定过程逐条写成话：拿 evaluate 真判出来的 detail 去对，组里的条件也一条条对上。"""
        on_run = {"type": "state", "device": 2, "is": "running"}
        c = rule(low(clear=0.62), [{"type": "period", "during": ["08:00", "20:00"]}, {"op": "or", "items": [on_run, {"type": "compare", "device": 3, "key": "p_tank", "op": "<", "value": 0.65}]},
                                   {"type": "fresh", "devices": ["$target"]}])

        def said(c, subject, units, is_open=False, names=self.NAMES, who="same"):
            _, d = C.evaluate(c, subject, C.Inputs(units, C.Calendar(TZ)), T0, is_open)
            return [(f["text"], f["value"], f["ok"]) for f in C.facts(c, subject if who == "same" else who, d, names)]
        units = {**unit(0.61), 2: C.Unit(running=True), 3: C.Unit({"p_tank": rd(0.8123456)})}
        rest = [("每天 08:00 到 20:00", None, True), ("1# 空压机正在运行", None, True), ("储气罐压力低于 0.65 MPa", "0.8123 MPa", False), ("出口总管压力变送器 3 分钟内有数据", None, True)]
        self.assertEqual(said(c, 1, units), [("出口压力低于 0.6 MPa", "0.61 MPa", False), *rest])
        self.assertEqual(said(c, 1, units, True), [("出口压力低于 0.62 MPa", "0.61 MPa", True), *rest])   # 开着时按恢复值判
        lost = said(c, 1, {1: C.Unit({"p_outlet": rd(0.5, age=999, good=999)})})
        self.assertEqual([x[1:] for x in lost], [(None, None), (None, True), (None, None), (None, None), (None, None)])
        many = rule({"type": "state_change", "targets": [2, 7], "to": "running"}, [{"type": "state", "device": "$target", "is": "running"}])
        self.assertEqual([x[0] for x in said(many, 7, {7: C.Unit(running=True)})], ["2# 空压机正在运行"] * 2)   # 只说触发的那台
        self.assertEqual([x[0] for x in said(many, 7, {}, who=None)], ["这台设备正在运行"] * 2)                # 已经移出，不知道是哪台
        gap = rule({"type": "data_gap", "targets": [6], "gap_s": 600})
        for age, ok, want in ((730, True, "已经 12 分钟没有数据"), (59, True, "已经 59 秒没有数据"), (None, None, None), (0, False, None)):   # 数据回来了就不说「已经 0 秒」
            self.assertEqual([tuple(f.values())[:3] for f in C.facts(gap, 6, {"value": age, "limit": 600, "ok": ok}, self.NAMES)], [("1# 空压机电表超过 10 分钟没有数据", want, ok)])
        at = rule({"type": "schedule", "at": "10:00"})
        self.assertEqual(said(at, None, {}), [("每天 10:00", None, True)])
        self.assertEqual(C.facts(c, 1, {"reason": "target_removed"}, self.NAMES), [])

    def test_facts_say_who_is_to_blame(self):
        """「或者」里的几条标出在哪一处、第几组；只有真让整条规则不成立的才算原因。"""
        p, q = {"type": "period", "during": ["08:00", "20:00"]}, {"type": "period", "during": ["09:00", "18:00"]}
        s, k = {"type": "state", "device": 2, "is": "running"}, {"type": "compare", "device": 3, "key": "p_tank", "op": "<", "value": 0.65}
        T, F, N, G = True, False, None, lambda op, *xs: {"op": op, "items": list(xs)}
        for conds, op, oks, want in (
            ([p, G("or", s, k)], "and", (F, F, T), [(N, N, T), (2, N, F), (2, N, F)]),        # 时段过了；空压机停着不是原因，储气罐那条还成立
            ([p, G("or", s, k)], "and", (T, F, F), [(N, N, F), (2, N, T), (2, N, T)]),
            ([p, G("or", s, k)], "and", (T, F, N), [(N, N, F), (2, N, F), (2, N, F)]),
            ([G("or", p, q), G("or", s, k)], "and", (F, F, F, T), [(1, N, T), (1, N, T), (2, N, F), (2, N, F)]),
            ([G("and", p, s), G("or", k)], "and", (T, F, F), [(N, N, F), (N, N, T), (N, N, T)]),
            ([p, s], "or", (F, F), [(1, N, T)] * 2), ([p, s], "or", (F, T), [(1, N, F)] * 2),
            ([G("and", p, s), k], "or", (T, F, F), [(1, 1, F), (1, 1, T), (1, 2, T)]), ([G("and", p, s), k], "or", (T, F, T), [(1, 1, F), (1, 1, F), (1, 2, F)]),
            ([G("or", p, s), k], "or", (F, F, F), [(1, N, T)] * 3), ([G("and", p, s)], "or", (F, T), [(N, N, T), (N, N, F)]),
        ):
            with self.subTest(op=op, oks=oks):
                got = C.facts(rule(conds=conds, op=op), 1, {"ok": True, "value": 0.5, "limit": 0.6, "conditions": [{"ok": x} for x in oks]}, self.NAMES)
                self.assertEqual([(f["any"], f["alt"], f["blocks"]) for f in got[1:]], want)
                self.assertEqual(got[0]["blocks"], False)
        self.assertEqual(C.facts(rule(), 1, {"ok": False, "value": 0.7, "limit": 0.6}, self.NAMES)[0]["blocks"], True)

    def test_facts_survive_bad_records(self):
        """运行记录里的东西不对（手改过、以后改了格式）：读不出的当没有，不抛错。"""
        gap, low_ = rule({"type": "data_gap", "targets": [6], "gap_s": 600}), rule(conds=[{"type": "compare", "device": 3, "key": "p_tank", "op": "<", "value": 0.65}])
        bad = ("坏", True, [1], {"a": 1}, 10**400, float("inf"), float("nan"), None)
        for c, subj in ((gap, 6), (low_, 1)):
            clean = C.facts(c, subj, {"ok": True}, self.NAMES)
            for x in bad:
                with self.subTest(x=str(x)[:9]):
                    self.assertEqual(C.facts(c, subj, {"ok": True, "value": x, "limit": x}, self.NAMES), clean)
                    self.assertEqual(C.facts(c, subj, {"ok": x if x is not True else "x"}, self.NAMES)[0]["ok"], None)
                    one = C.facts(low_, 1, {"ok": True, "conditions": [x]}, self.NAMES)
                    self.assertEqual([(f["value"], f["ok"]) for f in one[1:]], [(None, None)])
                    self.assertEqual(C.facts(low_, 1, {"ok": True, "conditions": x}, self.NAMES)[0]["ok"], True)
                    self.assertEqual(C.facts(low_, 1, {"ok": True, "conditions": [{"value": x, "ok": "x"}]}, self.NAMES)[1]["value"], None)

    def test_parts_styles(self):
        parts = C.sentence_parts(rule(for_s=60, sev="warning"), self.NAMES)
        self.assertEqual(parts, [("出口压力低于 0.6 MPa", "b"), ("，连续 ", ""), ("1 分钟", "b"), ("，就产生一条", ""), ("警告级告警", "warning"), ("。", "")])


if __name__ == "__main__":
    unittest.main()
