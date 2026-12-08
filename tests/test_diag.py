"""诊断公式单元测试（newco/diag.py，方案第 5、6 节）。"""
import unittest

from newco import diag
from newco.diag import LeakSlot, MachineAgg, PressureAgg
from newco.diag_task import load_yaml

CFG = load_yaml("diag.yaml")
RULES = load_yaml("alarm-rules.yaml")["rules"]


class FormulaTest(unittest.TestCase):
    def test_load_rate(self):
        r = diag.load_rate(1800, 600, 3600)          # 加载 30 min、卸载 10 min、停机 20 min
        self.assertAlmostEqual(r["load_unload_pct"], 75.0)
        self.assertAlmostEqual(r["load_total_pct"], 50.0)
        self.assertIsNone(diag.load_rate(0, 0, 3600)["load_unload_pct"])

    def test_specific_power(self):
        # 6.2 m³/min 加载 60 min → V = 372 m³；E = 40 kWh → SP = 60×40/372 = 6.45 kW/(m³/min)
        v = diag.produced_m3(6.2, 3600)
        self.assertAlmostEqual(v, 372.0)
        self.assertAlmostEqual(diag.specific_power(40, v), 60 * 40 / 372)
        self.assertIsNone(diag.specific_power(40, 0))

    def test_band_and_cycles(self):
        self.assertAlmostEqual(diag.band(PressureAgg(p5=0.60, p95=0.72)), 0.12)
        self.assertIsNone(diag.band(PressureAgg()))
        self.assertAlmostEqual(diag.cycles_per_h(7, 1800), 14.0)    # 半小时 7 次 → 14 次/h

    def test_annualize(self):
        # 2 h 有效数据里空载 10 kWh → 5 kWh/h × 6000 h = 30000 kWh
        self.assertAlmostEqual(diag.annualize(10, 7200, 6000), 30000)
        self.assertIsNone(diag.annualize(10, 0, 6000))

    def test_band_saving(self):
        # 带宽 0.13 → 目标 0.05，平均压力降 0.04 MPa → 0.4 × (6%, 8%)
        lo, hi = diag.band_saving_fraction(0.13, 0.05, (0.06, 0.08), 0.5)
        self.assertAlmostEqual(lo, 0.024)
        self.assertAlmostEqual(hi, 0.032)
        self.assertEqual(diag.band_saving_fraction(0.04, 0.05, (0.06, 0.08), 0.5), (0.0, 0.0))

    def test_leak_no_demand(self):
        fad = {"c1": 6.2, "c2": 6.2}
        slots = [
            LeakSlot("a", 1800, 1.0, {"c1": 360, "c2": 0}),      # 6.2 × 360/1800 = 1.24
            LeakSlot("b", 1800, 1.0, {"c1": 340, "c2": 0}),      # 1.171 ← 最低
            LeakSlot("c", 1800, 1.0, {"c1": 100, "c2": 100}),    # 两台机同时加载：不适用
            LeakSlot("d", 1800, 0.5, {"c1": 10, "c2": 0}),       # 覆盖率不足
        ]
        r = diag.leak_no_demand(slots, fad, 0.9)
        self.assertEqual(r["slot_start"], "b")
        self.assertAlmostEqual(r["q_leak_m3min"], 6.2 * 340 / 1800)
        self.assertEqual(r["slots_valid"], 2)
        # 和方案公式 Q_load × t_load / (t_load + t_unload) 一致（单机、槽内只有加载/卸载）
        self.assertAlmostEqual(r["q_leak_m3min"], 6.2 * 340 / (340 + 1460))
        self.assertIsNone(diag.leak_no_demand(slots[2:], fad, 0.9))

    def test_refresh_hourly_keeps_rows_of_machine_without_meter(self):
        """机器没有功率测点（电表被移出项目）时，小时聚合算出来是 0：只补没有的行，不覆盖电表移出前已经算好的那一两个小时。"""
        from datetime import datetime, timedelta, timezone
        from unittest import mock

        from newco import diag_task
        now = datetime(2026, 12, 8, 10, 30, tzinfo=timezone.utc)
        c = mock.MagicMock()
        c.execute.return_value.fetchone.return_value = [now.replace(minute=0)]      # max(hour) = 10:00
        ctx = {"id": 1, "tenant": "t", "points": {}, "by_key": {},
               "machines": [{"code": "c1", "name": "1#", "rated": {}, "p_pid": None, "iv": 1}]}
        cfg = {"assumptions": {"extrapolation_days": 14}, "state": {"load_ratio": 0.6, "stop_ratio": 0.05}}
        self.assertEqual(diag_task.refresh_hourly(c, ctx, cfg, now), 2)             # 9 点、10 点两个小时
        writes = [a.args for a in c.execute.call_args_list if "INSERT INTO diag_hourly" in a.args[0] and a.args[1][2] == "c1"]
        self.assertEqual([w[1][3] for w in writes], [now.replace(minute=0) - timedelta(hours=1), now.replace(minute=0)])
        for sql, _ in writes:
            self.assertIn("DO NOTHING", sql)
            self.assertNotIn("DO UPDATE", sql)
        # 有功率测点的机器照旧覆盖重算
        ctx["machines"][0]["p_pid"] = 7
        c.reset_mock()

        def run(sql, *_):
            r = mock.MagicMock()
            r.fetchone.return_value = [now.replace(minute=0)] if "max(hour)" in sql else [0] * 8
            return r
        c.execute.side_effect = run
        diag_task.refresh_hourly(c, ctx, cfg, now)
        writes = [a.args[0] for a in c.execute.call_args_list if "INSERT INTO diag_hourly" in a.args[0] and a.args[1][2] == "c1"]
        self.assertTrue(writes and all("DO UPDATE" in s for s in writes))

    def test_leak_no_demand_machine_removed_after_slot_cached(self):
        """夜间槽按当时的机器清单缓存到第二天。机器被移出项目后产气量表里没有它：不能抛错（否则这个站的诊断整轮失败）。"""
        idle = diag.LeakSlot(start="x", window_s=600, coverage=1.0, load_s={"c1": 120.0, "c2": 0.0}, pavg=0.7)
        busy = diag.LeakSlot(start="y", window_s=600, coverage=1.0, load_s={"c1": 0.0, "c2": 60.0}, pavg=0.7)
        r = diag.leak_no_demand([idle, busy], {"c1": 6.0}, 0.9)      # c2 已移出：它没加载的槽照算，它加载的槽不用
        self.assertEqual((r["slot_start"], r["slots_valid"]), ("x", 1))
        self.assertAlmostEqual(r["q_leak_m3min"], 6.0 * 120 / 600)
        self.assertIsNone(diag.leak_no_demand([busy], {"c1": 6.0}, 0.9))


class CompositeTest(unittest.TestCase):
    def machines(self):
        # 2 h：c1 常加载；c2 加卸载；c3 变频（比功率不可估）
        return [MachineAgg("c1", 6.2, "fixed", good_s=7200, load_s=7200, kwh=80),
                MachineAgg("c2", 6.2, "fixed", good_s=7200, load_s=3600, unload_s=3600, kwh=40 + 12, unload_kwh=12,
                           cycles=30),
                MachineAgg("c3", 6.0, "vsd", good_s=7200, stop_s=7200)]

    def test_window_metrics(self):
        w = diag.window_metrics(self.machines(), PressureAgg(good_s=7200, p5=0.6, p50=0.66, p95=0.72), 7200, 0.68)
        self.assertEqual(w["load_rate_pct"], 75.0)                   # (100 + 50) / 2，c3 不在运行
        self.assertEqual(w["unload_kwh"], 12)
        self.assertAlmostEqual(w["sp"]["value"], round(60 * 132 / (6.2 * 120 + 6.2 * 60), 2))
        self.assertEqual(w["sp"]["excluded"], ["c3"])
        self.assertEqual(w["pressure"]["band_mpa"], 0.12)
        self.assertEqual(w["cycles_per_h_max"], 15.0)
        self.assertIsNone(w["machines"][2]["sp"])

    def test_waste(self):
        ms = self.machines()
        leak = {"q_leak_m3min": 1.2, "slot_start": "x", "slot_min": 30, "slots_valid": 3, "p_avg_mpa": 0.68}
        w = diag.waste_estimate(ms, 0.13, 7200, leak, CFG, 2 / 24, sim_truth_leak=1.15)
        items = {i["key"]: i for i in w["items"]}
        u = CFG["assumptions"]["extrapolation_uncertainty"]
        # 空载：12 kWh / 2 h × 6000 h = 36000 kWh = 3.6 万 kWh，±15%
        self.assertEqual(items["unload"]["kwh_wan"], [round(3.6 * (1 - u), 2), round(3.6 * (1 + u), 2)])
        self.assertEqual(items["unload"]["cny_wan"], [round(3.6 * (1 - u) * 0.75, 2), round(3.6 * (1 + u) * 0.75, 2)])
        # 泄漏：加载比功率 = 60 × (132−12) / (744+372) = 6.45；1.2 × 6.45 × 6000 = 46452 kWh，±20%
        sp_load = 60 * 120 / (6.2 * 120 + 6.2 * 60)
        self.assertAlmostEqual(items["leak"]["kwh_wan"][0], round(1.2 * sp_load * 6000 * 0.8 / 1e4, 2))
        self.assertEqual(items["leak"]["detail"]["error_pct"], round((1.2 - 1.15) / 1.15 * 100, 1))
        # 压力带：全年 132/2×6000 = 39.6 万 kWh × (2.4%, 3.2%) × (1∓15%)
        self.assertAlmostEqual(items["band"]["kwh_wan"][0], round(39.6 * 0.024 * (1 - u), 2))
        self.assertAlmostEqual(items["band"]["kwh_wan"][1], round(39.6 * 0.032 * (1 + u), 2))
        self.assertAlmostEqual(w["kwh_wan"][0], sum(i["kwh_wan"][0] for i in w["items"]), places=2)
        self.assertEqual(w["assumptions"]["price_cny_per_kwh"], 0.75)
        self.assertEqual(w["assumptions"]["hours_per_year"], 6000)
        self.assertEqual(w["assumptions"]["coverage_pct"], 100)

    def test_waste_without_leak(self):
        w = diag.waste_estimate(self.machines(), None, 7200, None, CFG, 2 / 24)
        items = {i["key"]: i for i in w["items"]}
        self.assertTrue(items["leak"]["unavailable"])
        self.assertTrue(items["band"]["unavailable"])


class AlarmRuleTest(unittest.TestCase):
    def snap(self, **kw):
        s = {"gateways": {"gw-1": 2.0}, "stale": {}, "window_s": 3600, "outlet_avg": 0.62,
             "machines": [{"id": "c2", "name": "2# 空压机", "cycles": 14, "good_s": 3600},
                          {"id": "c1", "name": "1# 空压机", "cycles": 12, "good_s": 3600},
                          {"id": "c3", "name": "3# 空压机", "cycles": 30, "good_s": 600}],   # 覆盖率不足，不判
             "band_mpa": 0.11, "band_samples": 3600}
        s.update(kw)
        return s

    def test_rules(self):
        a = diag.eval_alarms(self.snap(), RULES)
        self.assertEqual(set(a), {("cycles_high", "c2"), ("band_wide", "")})
        self.assertIn("14 次", a[("cycles_high", "c2")]["desc"])

    def test_pressure_low_hysteresis(self):
        self.assertIn(("pressure_low", ""), diag.eval_alarms(self.snap(outlet_avg=0.49), RULES))
        self.assertNotIn(("pressure_low", ""), diag.eval_alarms(self.snap(outlet_avg=0.505), RULES))
        # 已在告警中：要回到 下限 + 0.01 以上才恢复
        self.assertIn(("pressure_low", ""), diag.eval_alarms(self.snap(outlet_avg=0.505), RULES, {("pressure_low", "")}))

    def test_offline_suppresses_stale(self):
        stale = {"meter-c3": ["p_total", "u_a"]}
        a = diag.eval_alarms(self.snap(stale=stale), RULES)
        self.assertIn(("point_stale", "meter-c3"), a)
        a = diag.eval_alarms(self.snap(stale=stale, gateways={"gw-1": 95.0}), RULES)
        self.assertIn(("gateway_offline", "gw-1"), a)
        self.assertNotIn(("point_stale", "meter-c3"), a)
        self.assertIn(("gateway_offline", "gw-1"), diag.eval_alarms(self.snap(gateways={"gw-1": None}), RULES))


if __name__ == "__main__":
    unittest.main()
