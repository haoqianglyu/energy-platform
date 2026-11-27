"""11-27 实验台误报：pressure_low 只在空压机运行时判（when: machine_running）；电量 point_stale 实验台持续 150 s 才开。"""
import unittest
from unittest import mock

from newco import diag
from newco.diag_task import apply_alarms, load_yaml, machines_running, rules_for

LOW = {"outlet_avg": 0.0}
KEY = ("pressure_low", "")


def pl_rule(**kw):
    return {"pressure_low": {"severity": "warning", "min_mpa": 0.10, "clear_hysteresis_mpa": 0.01, "avg_s": 10,
                             "min_duration_s": 10, **kw}}


class EvalTest(unittest.TestCase):
    def test_without_when_unchanged(self):
        self.assertIn(KEY, diag.eval_alarms({**LOW, "machines_running": False}, pl_rule()))

    def test_running_judges(self):
        self.assertIn(KEY, diag.eval_alarms({**LOW, "machines_running": True}, pl_rule(when="machine_running")))
        self.assertNotIn(KEY, diag.eval_alarms({"outlet_avg": 0.5, "machines_running": True}, pl_rule(when="machine_running")))

    def test_all_stopped_not_active_even_if_open(self):
        r = pl_rule(when="machine_running")
        self.assertNotIn(KEY, diag.eval_alarms({**LOW, "machines_running": False}, r))
        self.assertNotIn(KEY, diag.eval_alarms({**LOW, "machines_running": False}, r, {KEY}))

    def test_unknown_power_no_new_but_keeps_open(self):
        r = pl_rule(when="machine_running")
        self.assertNotIn(KEY, diag.eval_alarms({**LOW, "machines_running": None}, r))
        self.assertIn(KEY, diag.eval_alarms({**LOW, "machines_running": None}, r, {KEY}))

    def test_stopped_open_alarm_clears_after_clear_after_s(self):
        r = pl_rule(when="machine_running")
        c = mock.MagicMock()
        open_rows, last = {KEY: 7}, {KEY: 0.0}
        active = diag.eval_alarms({**LOW, "machines_running": False}, r, set(open_rows))
        self.assertEqual(apply_alarms(c, {"id": 1, "tenant": "t"}, active, open_rows, last, 10.0, rules=r, first_true={}), [])
        self.assertEqual(apply_alarms(c, {"id": 1, "tenant": "t"}, active, open_rows, last, 31.0, rules=r, first_true={}),
                         ["clear pressure_low/"])


class MachinesRunningTest(unittest.TestCase):
    def ctx(self, *ms):
        return {"machines": [{"code": f"c{i}", "rated": {"rated_kw": kw}, "p_pid": pid, "iv": 1}
                             for i, (kw, pid) in enumerate(ms)]}

    def conn(self, values):
        c = mock.MagicMock()
        c.execute.side_effect = lambda sql, args: mock.Mock(fetchone=mock.Mock(
            return_value=None if values.get(args[0]) is None else (values[args[0]],)))
        return c

    def test_no_power_points_judges(self):
        self.assertIs(machines_running(self.conn({}), self.ctx((0.6, None)), 0.05), True)
        self.assertIs(machines_running(self.conn({}), {"machines": []}, 0.05), True)

    def test_lab_idle_and_running(self):
        ctx = self.ctx((0.6, 11))
        self.assertIs(machines_running(self.conn({11: 0.003}), ctx, 0.05), False)   # 待机 3 W < 30 W
        self.assertIs(machines_running(self.conn({11: 0.56}), ctx, 0.05), True)
        self.assertIsNone(machines_running(self.conn({11: None}), ctx, 0.05))       # 缺数

    def test_any_running_wins_over_unknown(self):
        ctx = self.ctx((37, 1), (37, 2))
        self.assertIs(machines_running(self.conn({1: None, 2: 20.0}), ctx, 0.05), True)
        self.assertIsNone(machines_running(self.conn({1: None, 2: 0.1}), ctx, 0.05))


class SnapshotWiringTest(unittest.TestCase):
    """alarm_snapshot → eval_alarms 接线：带 when 时才查运行状态，结果真正决定开不开（Codex #53 第 1 轮）。"""

    def snap(self, rules, running):
        from newco import diag_task as DT
        c = mock.MagicMock()
        c.execute.return_value.fetchall.return_value = []
        c.execute.return_value.fetchone.return_value = (0.0,)   # 出口压力均值 0
        ctx = {"gateways": [], "machines": []}
        with mock.patch.object(DT, "pt", return_value=5), \
                mock.patch.object(DT, "machines_running", return_value=running) as mr:
            out = DT.alarm_snapshot(c, ctx, rules, None)
        return out, mr

    def test_when_queries_and_decides(self):
        r = pl_rule(when="machine_running", point="ai8-lab:p_outlet")
        s, mr = self.snap(r, False)
        mr.assert_called_once()
        self.assertIs(s["machines_running"], False)
        self.assertNotIn(KEY, diag.eval_alarms(s, r))
        s, _ = self.snap(r, True)
        self.assertIn(KEY, diag.eval_alarms(s, r))
        s, _ = self.snap(r, None)
        self.assertNotIn(KEY, diag.eval_alarms(s, r))
        self.assertIn(KEY, diag.eval_alarms(s, r, {KEY}))

    def test_without_when_no_query(self):
        r = pl_rule(point="ai8-01:p_outlet")
        s, mr = self.snap(r, False)
        mr.assert_not_called()
        self.assertNotIn("machines_running", s)
        self.assertIn(KEY, diag.eval_alarms(s, r))


class ConfigTest(unittest.TestCase):
    def test_lab_only(self):
        y = load_yaml("alarm-rules.yaml")
        lab, demo = rules_for(y, "st-lab-01"), rules_for(y, "st-demo-01")
        self.assertEqual(lab["pressure_low"]["when"], "machine_running")
        self.assertNotIn("when", demo["pressure_low"])
        self.assertEqual(lab["point_stale"]["min_duration_s"], 150)
        self.assertEqual(lab["point_stale"]["max_age_s"], demo["point_stale"]["max_age_s"])   # 阈值不变，只加防抖
        self.assertNotIn("min_duration_s", demo["point_stale"])

    def test_lab_point_stale_debounce(self):
        r = rules_for(load_yaml("alarm-rules.yaml"), "st-lab-01")
        c, k = mock.MagicMock(), ("point_stale", "meter-c1")
        a = {k: {"severity": "warning", "title": "t", "desc": "d", "value": 181, "threshold": 180}}
        first = {}
        self.assertEqual(apply_alarms(c, {"id": 1, "tenant": "t"}, a, {}, {}, 0.0, rules=r, first_true=first), [])
        self.assertEqual(apply_alarms(c, {"id": 1, "tenant": "t"}, a, {}, {}, 149.0, rules=r, first_true=first), [])
        self.assertEqual(apply_alarms(c, {"id": 1, "tenant": "t"}, a, {}, {}, 150.0, rules=r, first_true=first),
                         ["open point_stale/meter-c1"])


if __name__ == "__main__":
    unittest.main()
