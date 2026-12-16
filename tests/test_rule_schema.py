"""自动化 A 期 R3a：规则内容的校验（newco/rule_schema.py）。纯函数，不要库。rule() / low() / CTX 判定核心的用例也用。"""
import copy
import json
import unittest
from pathlib import Path

from newco import device_types, rule_schema as S


def rule(trigger=None, conds=None, op="and", for_s=0, clear_after_s=None, sev="critical", **kw):
    c = {"schema": S.SCHEMA, "trigger": low() if trigger is None else trigger, "hold": {"for_s": for_s},
         "actions": [{"type": "alarm", "severity": sev}], **kw}
    if clear_after_s is not None:
        c["hold"]["clear_after_s"] = clear_after_s
    if conds is not None:
        c["conditions"] = {"op": op, "items": conds}
    return c


def low(**kw):
    return {"type": "threshold", "targets": [1], "key": "p_outlet", "op": "<", "value": 0.6, **kw}


CTX = S.Context({
    1: S.Device("ai8", "出口总管压力变送器", {"p_outlet": S.Point("", "MPa", 1, (0, 1.6))}),
    2: S.Device("c1", "1# 空压机", {}, runs=True),
    3: S.Device("tank", "储气罐压力变送器", {"p_tank": S.Point("", "MPa", 1)}),
    4: S.Device("chw", "冷机", {"run": S.Point(), "fault": S.Point(), "chw_supply_c": S.Point("", "°C", 60)}, runs=True),
    5: S.Device("box", "没有读数的箱子"),
    6: S.Device("m1", "1# 空压机电表", {"p_total": S.Point("", "kW", 1), "energy_imp_kwh": S.Point("", "kWh", 60)}),
}, frozenset({2026}), (2026,))


class BuilderTest(unittest.TestCase):
    def test_what_the_builder_sends(self):
        """搭建页填出来的规则（前端测试 web/tests/rule-builder.vitest.js 断言存的就是这几份）：格式都过。"""
        sent = json.loads((Path(__file__).parent / "fixtures/rule_builder_sent.json").read_text(encoding="utf-8"))
        self.assertEqual({c["trigger"]["type"] for c in sent.values()}, {"threshold", "schedule", "state_change", "data_gap"})
        self.assertEqual({x["type"] for c in sent.values() for _, x in S.leaves(c)}, {"compare", "period", "state", "fresh"})
        for name, c in sent.items():
            with self.subTest(name):
                self.assertEqual(S.check_shape(c), [])


class CheckTest(unittest.TestCase):
    def codes(self, content, level="error"):
        return [(i["code"], i["path"]) for i in S.check(content, CTX) if i["level"] == level]

    def ok(self, content):
        self.assertEqual(S.check(content, CTX), [])

    def test_valid(self):
        self.ok(rule())
        self.ok(rule(low(clear=0.62), for_s=300, conds=[
            {"type": "period", "during": ["08:00", "20:00"], "days": "workday"},
            {"op": "or", "items": [{"type": "state", "device": 2, "is": "running"},
                                   {"type": "compare", "device": 3, "key": "p_tank", "op": "<", "value": 0.65}]}]))
        self.ok(rule({"type": "state_change", "targets": [2, 4], "to": "running"}, [{"type": "state", "device": "$target", "is": "running"}]))
        self.ok(rule({"type": "state_change", "targets": [4], "to": "fault"}))
        self.ok(rule({"type": "data_gap", "targets": [6], "gap_s": 600}))
        self.ok(rule({"type": "data_gap", "targets": [6], "gap_s": 600, "keys": []}))   # 空 = 整台设备
        self.ok(rule({"type": "schedule", "at": "20:00", "days": [6, 7]}))
        self.ok(rule({"type": "schedule", "at": "20:00"}, [{"type": "state", "device": 2, "is": "running"}], for_s=30))
        self.ok(rule({"type": "schedule", "during": ["20:00", "07:00"]}, [{"type": "state", "device": 2, "is": "running"}], for_s=1800))
        self.ok(rule(low(agg="avg", window_s=300)))
        self.ok(rule(actions=[{"type": "alarm", "severity": "info", "title": "压力低"}, {"type": "notify"}]))

    def test_not_yet(self):
        """A+ 和后面 PR 才做的：一律拒，不能发布了却不生效。"""
        msgs = [S.check(c, CTX)[0]["msg"] for c in (rule({"type": "alarm"}), rule(conds=[{"type": "count"}]),
                                                    rule(actions=[{"type": "alarm", "severity": "info"}, {"type": "ai_note"}]),
                                                    rule(actions=[{"type": "alarm", "severity": "info"}, {"type": "log"}]))]
        self.assertEqual(["A+" in m for m in msgs], [True, True, True, False])
        self.assertEqual(self.codes(rule({"type": "alarm"})), [("not_yet", "trigger.type")])
        self.assertEqual(self.codes(rule(conds=[{"type": "count"}])), [("not_yet", "conditions.items.0.type")])
        for k in ("assign", "log", "ai_note"):
            self.assertEqual(self.codes(rule(actions=[{"type": "alarm", "severity": "info"}, {"type": k}])), [("not_yet", "actions.1.type")])
        self.assertEqual(self.codes(rule(actions=[{"type": "alarm", "severity": "info"}, {"type": "notify", "channel_ids": [1]}])),
                         [("not_yet", "actions.1.channel_ids")])

    def test_shape_errors(self):
        period = {"type": "period", "during": ["08:00", "20:00"]}
        cases = [
            ({"schema": "newco.rule/2"}, "schema"), ([], ""),
            (rule(extra=1), "extra"), (rule(low(foo=1)), "trigger.foo"),
            (rule({}), "trigger.type"), (rule({"type": "threshold", "targets": [1]}), "trigger.key"),
            (rule(low(targets=[])), "trigger.targets"), (rule(low(targets=[1, 1])), "trigger.targets"), (rule(low(targets=[True])), "trigger.targets"),
            (rule(low(targets=list(range(51)))), "trigger.targets"),
            (rule(low(op="==")), "trigger.op"), (rule(low(value="0.6")), "trigger.value"), (rule(low(value=float("nan"))), "trigger.value"),
            (rule(low(value=True)), "trigger.value"), (rule(low(agg="avg")), "trigger.window_s"), (rule(low(window_s=60)), "trigger.window_s"),
            (rule(low(agg="max")), "trigger.agg"),
            (rule({"type": "schedule"}), "trigger.during"), (rule({"type": "schedule", "at": "24:00"}), "trigger.at"),
            (rule({"type": "schedule", "at": "20:00", "during": ["20:00", "21:00"]}), "trigger.during"),
            (rule({"type": "schedule", "during": ["20:00", "20:00"]}), "trigger.during"),
            (rule({"type": "schedule", "at": "20:00", "days": [0]}), "trigger.days"),
            (rule({"type": "state_change", "targets": [2], "to": "on"}), "trigger.to"),
            (rule({"type": "data_gap", "targets": [6], "gap_s": 59}), "trigger.gap_s"),
            (rule({"type": "data_gap", "targets": [6], "gap_s": 600, "keys": ["p_total"] * 2}), "trigger.keys"),
            (rule(conds=[{"op": "and", "items": []}]), "conditions.items.0.items"),
            (rule(conds=[{"op": "and", "items": [{"op": "and", "items": [period]}]}]), "conditions.items.0.items.0"),   # 第三层
            (rule(conds=[period], op="xor"), "conditions.op"), (rule(conds=[period] * 11), "conditions"),
            (rule(conds=[{"type": "period"}]), "conditions.items.0.during"), (rule(conds=["x"]), "conditions.items.0.type"),
            (rule(conds=[{"type": "fresh", "devices": []}]), "conditions.items.0.devices"),
            (rule({"type": "schedule", "at": "20:00"}, [{"type": "state", "device": "$target", "is": "running"}]), "conditions.items.0.device"),
            (rule(low(agg="avg", window_s=59)), "trigger.window_s"), (rule(low(agg="avg", window_s=3601)), "trigger.window_s"),
            (rule({"type": "data_gap", "targets": [6], "gap_s": 7 * 86400 + 1}), "trigger.gap_s"),
            (rule({"type": "data_gap", "targets": [6], "gap_s": 600, "keys": [f"k{i}" for i in range(21)]}), "trigger.keys"),
            (rule(conds=[{"op": "and", "items": [period] * 6}] * 2), "conditions"),   # 每组没超、合起来超了
            (rule(conds=[{"type": "fresh", "devices": [1], "within_s": 29}]), "conditions.items.0.within_s"),
            (rule(conds=[{"type": "fresh", "devices": [1], "within_s": 86401}]), "conditions.items.0.within_s"),
            (rule(conds=[{**period, "calendar": 1}]), "conditions.items.0.calendar"), (rule({"type": "schedule", "at": "1０:00"}), "trigger.at"),
            (rule(actions=[{"type": "alarm", "severity": "info", "title": "x" * 61}]), "actions.0.title"),
            (rule(actions=[{"type": "alarm", "severity": "info"}] + [{"type": "notify"}] * 10), "actions"),
            (rule(for_s=86401), "hold.for_s"), (rule(for_s=1.5), "hold.for_s"), (rule(clear_after_s=-1), "hold.clear_after_s"),
            (rule(actions=[]), "actions"), (rule(actions=[{"type": "notify"}]), "actions"), (rule(actions=[{"type": "x"}]), "actions.0.type"),
            (rule(actions=[{"type": "alarm", "severity": "info"}] * 2), "actions.1"), (rule(sev="high"), "actions.0.severity"),
            (rule(actions=[{"type": "alarm", "severity": "info", "title": " "}]), "actions.0.title"),
        ]
        for content, path in cases:
            with self.subTest(path=path, content=content):
                got = S.check(content, CTX)
                self.assertIn(path, [i["path"] for i in got if i["level"] == "error"])
                json.dumps(got, ensure_ascii=False)

    def test_at_most_20_keys(self):
        keys = sorted(device_types.keys())
        ctx = S.Context({1: S.Device("x", "x", {k: S.Point() for k in keys})})
        for n, want in ((20, []), (21, [("bad_value", "trigger.keys")])):
            got = S.check(rule({"type": "data_gap", "targets": [1], "gap_s": 600, "keys": keys[:n]}), ctx)
            self.assertEqual([(i["code"], i["path"]) for i in got], want)

    def test_exactly_at_limits(self):
        many = S.Context({i: CTX.devices[1] for i in range(1, 51)})
        self.assertEqual(S.check(rule(low(targets=list(range(1, 51)))), many), [])
        for c in (rule(low(agg="avg", window_s=60)), rule(low(agg="avg", window_s=3600)), rule(conds=[{"type": "fresh", "devices": [1], "within_s": 30}]),
                  rule(conds=[{"type": "fresh", "devices": [1], "within_s": 86400}]), rule({"type": "data_gap", "targets": [6], "gap_s": 60}),
                  rule({"type": "data_gap", "targets": [6], "gap_s": 7 * 86400}), rule(conds=[{"type": "state", "device": 2, "is": "running"}] * 10),
                  rule(for_s=86400, clear_after_s=86400), rule(actions=[{"type": "alarm", "severity": "info", "title": "x" * 60}])):
            self.ok(c)

    def test_fresh_only_in_and(self):
        """不新鲜时整条规则都不判，所以只能是「必须满足」的条件。"""
        run, fresh = {"type": "state", "device": 2, "is": "running"}, {"type": "fresh", "devices": [1]}
        for c, path in ((rule(conds=[run, fresh], op="or"), "conditions.items.1.type"),
                        (rule(conds=[run, {"op": "and", "items": [run, fresh]}], op="or"), "conditions.items.1.items.1.type"),
                        (rule(conds=[{"op": "or", "items": [fresh, run]}]), "conditions.items.0.items.0.type")):
            self.assertEqual(self.codes(c), [("bad_value", path)])
        for c in (rule(conds=[run, fresh]), rule(conds=[{"op": "and", "items": [run, fresh]}]), rule(conds=[fresh], op="or"), rule(conds=[{"op": "or", "items": [fresh]}])):   # 只有一条时「或者」等于「并且」
            self.ok(c)

    def test_num_text(self):
        self.assertEqual([S.num_text(v) for v in (0.6, 12, 12.0, 1234567, 1234568.5, 0.00001, -3, 1e16)],
                         ["0.6", "12", "12", "1234567", "1234568.5", "0.00001", "-3", "10000000000000000"])

    def test_garbage_never_raises(self):
        """草稿什么都可能是：每个位置换成各种类型的值，校验只报问题、不抛错。"""
        full = rule(low(clear=0.62, agg="avg", window_s=60), [
            {"type": "period", "during": ["08:00", "20:00"], "days": [1], "calendar": True}, {"type": "fresh", "devices": ["$target"], "within_s": 60},
            {"op": "or", "items": [{"type": "state", "device": 2, "is": "running"}, {"type": "compare", "device": 3, "key": "p_tank", "op": "<", "value": 1}]}],
            actions=[{"type": "alarm", "severity": "info", "title": "x"}, {"type": "notify", "channel_ids": []}])
        self.ok(full)

        def walk(node, path=()):
            yield path
            for k, v in (node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()):
                yield from walk(v, (*path, k))
        n = 0
        for path in list(walk(full)):
            for junk in (None, 1, -1, 1.5, "x", "", [], {}, [[]], [{}], {"type": []}, True, float("inf"), 10**400, -10**400):
                c = copy.deepcopy(full)
                if path:
                    at = c
                    for k in path[:-1]:
                        at = at[k]
                    at[path[-1]] = junk
                else:
                    c = junk
                S.check(c, CTX)
                n += 1
        self.assertGreater(n, 400)

    def test_huge_draft_is_bounded(self):
        empty = {"op": "and", "items": []}
        for c in (rule(conds=[empty] * 100000), rule(conds=[{"op": "and", "items": [empty] * 100000}]), rule(conds=[{"op": "or", "items": ["x"] * 100000}] * 10),
                  rule(**{f"k{i}": 1 for i in range(100000)}), rule(low(**{f"k{i}": 1 for i in range(100000)})), rule(actions=["x"] * 100000),
                  rule(low(**{"x" * 1000000: 1})), rule(**{"x" * 1000000: 1}), rule(low(targets=[1] * 100000)), rule(conds=[{"type": "fresh", "devices": ["x"] * 50}] * 10)):
            got = S.check(c, CTX)
            self.assertTrue(0 < len(got) <= S.MAX_ISSUES, len(got))
            self.assertLess(len(json.dumps(got)), 20000)
        class Days(list):   # 超长列表先按长度拒，不逐项看
            def __iter__(self):
                raise AssertionError("逐项遍历了")
        for c in (rule({"type": "schedule", "at": "20:00", "days": Days([1] * 8)}), rule(conds=[{"type": "period", "days": Days([1] * 8)}])):
            self.assertEqual([i["path"].rsplit(".", 1)[-1] for i in S.check(c, CTX)], ["days"])
        none = S.Context({i: S.Device(str(i), str(i)) for i in range(1, 51)}, years=(2027,))   # 引用这一步也有上限，截断时错误优先
        got = S.check(rule({"type": "schedule", "at": "20:00", "days": "workday"}, [{"type": "fresh", "devices": list(range(1, 51))}] * 10), none)
        self.assertEqual((len(got), {i["level"] for i in got}), (S.MAX_ISSUES, {"error"}))

    def test_references(self):
        cases = [
            (rule(low(targets=[1, 99])), ("device_gone", "trigger.targets")),
            (rule(low(targets=[1, 3])), ("point_gone", "trigger.key")),
            (rule(low(key="x_abc")), ("bad_key", "trigger.key")), (rule(low(key="nope")), ("bad_key", "trigger.key")),
            (rule(low(value=2)), ("out_of_range", "trigger.value")), (rule(low(clear=1.7)), ("out_of_range", "trigger.clear")),
            (rule({"type": "state_change", "targets": [1], "to": "running"}), ("no_run_state", "trigger.to")),
            (rule({"type": "state_change", "targets": [2], "to": "fault"}), ("no_fault_state", "trigger.to")),
            (rule({"type": "state_change", "targets": [5], "to": "offline"}), ("no_points", "trigger.to")),
            (rule({"type": "data_gap", "targets": [5], "gap_s": 600}), ("no_points", "trigger.targets")),
            (rule({"type": "data_gap", "targets": [6], "gap_s": 170, "keys": ["p_total", "energy_imp_kwh"]}), ("gap_too_short", "trigger.gap_s")),
            (rule(conds=[{"type": "fresh", "devices": [5]}]), ("no_points", "conditions.items.0.devices")),
            (rule(conds=[{"type": "state", "device": 99, "is": "running"}]), ("device_gone", "conditions.items.0.device")),
            (rule(conds=[{"op": "or", "items": [{"type": "compare", "device": 3, "key": "p_outlet", "op": "<", "value": 1}]}]),
             ("point_gone", "conditions.items.0.items.0.key")),
            (rule({"type": "schedule", "at": "20:00"}, for_s=31), ("at_with_hold", "hold.for_s")),
        ]
        for content, want in cases:
            with self.subTest(want=want):
                self.assertIn(want, self.codes(content))

    def test_clear_direction(self):
        for op, good, bad in (("<", 0.62, (0.6, 0.5)), ("<=", 0.62, (0.6, 0.5)), (">", 0.58, (0.6, 0.7)), (">=", 0.58, (0.6, 0.7))):
            self.assertEqual(self.codes(rule(low(op=op, clear=good))), [])
            for b in bad:
                self.assertEqual(self.codes(rule(low(op=op, clear=b))), [("clear_direction", "trigger.clear")], (op, b))

    def test_warnings(self):
        def warn(c):
            self.assertEqual(self.codes(c), [])
            return self.codes(c, "warn")
        self.assertEqual(warn(rule({"type": "threshold", "targets": [4], "key": "chw_supply_c", "op": ">", "value": 12}, for_s=60)), [("slow_point", "hold.for_s")])
        self.assertEqual(warn(rule({"type": "threshold", "targets": [4], "key": "chw_supply_c", "op": ">", "value": 12}, for_s=180)), [])
        self.ok(rule({"type": "data_gap", "targets": [6], "gap_s": 170}))   # 整台都断才算：看报得最勤的读数
        chw = {"type": "threshold", "targets": [4], "key": "chw_supply_c", "op": ">", "value": 12}
        self.assertEqual(warn(rule({**chw, "agg": "avg", "window_s": 60}, for_s=180)), [("slow_point", "trigger.window_s")])
        slow = S.Context({1: S.Device("x", "x", {"p_outlet": S.Point("", "", 600)})})
        self.assertEqual([i["code"] for i in S.check(rule(conds=[{"type": "fresh", "devices": [1]}], for_s=1800), slow)], ["slow_point"])
        for iv, want in ((60, []), (61, ["slow_point"])):   # 3 个周期正好等于缺省的 180 秒：不提醒
            ctx = S.Context({1: S.Device("x", "x", {"p_outlet": S.Point("", "", iv)})})
            self.assertEqual([i["code"] for i in S.check(rule(conds=[{"type": "fresh", "devices": [1]}], for_s=1800), ctx)], want)
        for iv, want in ((1200, "不少于 3600 秒"), (1201, "按当前读数判断")):   # 建议的值不能超过这一栏填得下的
            ctx = S.Context({1: S.Device("x", "x", {"p_outlet": S.Point("", "", iv)})})
            self.assertIn(want, S.check(rule(low(agg="avg", window_s=600), for_s=7200), ctx)[0]["msg"])
        two = S.Context({1: S.Device("a", "a", {"p_total": S.Point("", "", 60)}), 2: S.Device("b", "b", {"p_total": S.Point("", "", 300)})})
        self.assertEqual([i["code"] for i in S.check(rule({"type": "data_gap", "targets": [1, 2], "gap_s": 600}), two)], ["gap_too_short"])   # 看最慢的那台
        self.assertEqual(warn(rule(low(value=0))), [("never_fires", "trigger.value")])
        self.assertEqual(warn(rule(low(op=">", value=1.6))), [("never_fires", "trigger.value")])
        self.ok(rule(low(op="<=", value=0)))
        fresh = {"type": "fresh", "devices": ["$target"]}
        self.assertEqual(warn(rule({"type": "data_gap", "targets": [6], "gap_s": 600}, [fresh])), [("never_fires", "conditions.items.0")])
        self.ok(rule({"type": "data_gap", "targets": [6], "gap_s": 600, "keys": ["p_total"]}, [fresh]))   # 指定读数断了，别的还在报
        for at, during, want in (("20:00", ["08:00", "10:00"], [("never_fires", "conditions.items.0.during")]), ("08:00", ["08:00", "10:00"], []),
                                 ("10:00", ["08:00", "10:00"], [("never_fires", "conditions.items.0.during")]), ("03:00", ["20:00", "07:00"], [])):
            self.assertEqual(warn(rule({"type": "schedule", "at": at}, [{"type": "period", "during": during}])), want, (at, during))
        short = {"type": "period", "during": ["08:00", "08:30"]}
        self.assertEqual(warn(rule(conds=[short], for_s=1800)), [("never_fires", "hold.for_s")])
        self.assertEqual(warn(rule(conds=[short], op="or", for_s=1800)), [])
        self.assertEqual(warn(rule(conds=[{"op": "or", "items": [short, {"type": "state", "device": 2, "is": "running"}]}], for_s=1800)), [])
        for days, want in (([6], [("never_fires", "hold.for_s")]), ([1, 3], [("never_fires", "hold.for_s")]), ([1, 7], []), (list(range(1, 8)), [])):
            self.assertEqual(warn(rule(conds=[{"type": "period", "days": days}], for_s=86400)), want, days)   # 相邻两天连着算
        self.assertEqual(warn(rule({"type": "schedule", "at": "20:00"}, [{"type": "period", "during": ["08:00", "10:00"]}, {"type": "state", "device": 2, "is": "running"}], op="or")), [])
        self.assertEqual(warn(rule({"type": "data_gap", "targets": [6, 1], "gap_s": 600}, [{"type": "fresh", "devices": [6]}])), [])      # 另一台还会触发
        self.assertEqual(warn(rule({"type": "data_gap", "targets": [6], "gap_s": 600}, [{**fresh, "within_s": 601}])), [])               # 断了 600 到 601 秒之间会触发
        ctx = S.Context(CTX.devices, frozenset({2026}), (2026, 2027))
        wd = {"type": "period", "days": "workday"}
        self.assertEqual([(i["level"], i["code"]) for i in S.check(rule(conds=[wd]), ctx)], [("warn", "no_calendar")])
        self.assertEqual(S.check(rule(conds=[{**wd, "calendar": False}]), ctx), [])


if __name__ == "__main__":
    unittest.main()
