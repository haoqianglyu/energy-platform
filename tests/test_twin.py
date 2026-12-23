"""数字孪生状态映射和数据契约（newco/twin.py；口径见 twin/fable-review-v1.md 第 2–4 条）。"""
import unittest

from newco import twin
from newco.twin import compressor_state as cs


class CompressorStateTest(unittest.TestCase):
    def test_fixed_load_unload_stop(self):
        load = cs("fixed", 37, 36.0, "GOOD", 1.0)
        self.assertEqual(load["state"], "LOAD")
        self.assertTrue(load["delivering"] and load["running"])
        unload = cs("fixed", 37, 12.0, "GOOD", 1.0)          # 32% 额定
        self.assertEqual(unload["state"], "UNLOAD")
        self.assertEqual(unload["label"], "运行卸载")
        self.assertFalse(unload["delivering"])                  # 卸载：支路无气流
        self.assertTrue(unload["running"])                      # 主机转速不变（只作运行示意）
        stop = cs("fixed", 37, 0.5, "GOOD", 1.0)
        self.assertEqual(stop["state"], "STOP")
        self.assertFalse(stop["running"] or stop["delivering"])
        self.assertIsNone(load["load_pct"])                     # 定频机不显示负载百分比

    def test_thresholds(self):
        self.assertEqual(cs("fixed", 100, 60.0, "GOOD", 0)["state"], "LOAD")
        self.assertEqual(cs("fixed", 100, 59.9, "GOOD", 0)["state"], "UNLOAD")
        self.assertEqual(cs("fixed", 100, 5.0, "GOOD", 0)["state"], "UNLOAD")
        self.assertEqual(cs("fixed", 100, 4.9, "GOOD", 0)["state"], "STOP")

    def test_offline_vs_unknown(self):
        t = cs("fixed", 37, 30.0, "GOOD", 16.0)                  # 数据超时
        self.assertEqual((t["state"], t["reason"]), ("OFFLINE", "timeout"))
        self.assertEqual(cs("fixed", 37, None, None, None)["state"], "OFFLINE")
        g = cs("fixed", 37, 30.0, "GOOD", 1.0, gateway_online=False)
        self.assertEqual((g["state"], g["reason"]), ("OFFLINE", "gateway"))
        p = cs("fixed", 37, None, None, None, pending=True)
        self.assertEqual((p["state"], p["reason"], p["label"]), ("OFFLINE", "pending", "离线（未接入）"))
        self.assertEqual(cs("fixed", 37, 30.0, "BAD", 1.0)["state"], "UNKNOWN")       # 有数据但质量差
        self.assertEqual(cs("fixed", 37, None, "GOOD", 1.0)["state"], "UNKNOWN")
        self.assertEqual(cs("fixed", 0, 10.0, "GOOD", 1.0)["state"], "UNKNOWN")       # 没有额定功率

    def test_fault_only_with_signal(self):
        self.assertNotEqual(cs("fixed", 37, 0.0, "GOOD", 1.0)["state"], "FAULT")      # 停机不等于故障
        self.assertEqual(cs("fixed", 37, 0.0, "GOOD", 1.0, fault=True)["state"], "FAULT")
        self.assertEqual(cs("fixed", 37, 30.0, "GOOD", 30.0, fault=True)["state"], "OFFLINE")  # 离线优先

    def test_vsd_load_by_power(self):
        r = cs("vsd", 55, 27.5, "GOOD", 1.0)
        self.assertEqual(r["state"], "RUN")
        self.assertAlmostEqual(r["load_pct"], 50.0)
        self.assertTrue(r["delivering"])
        self.assertEqual(cs("vsd", 55, 16.5, "GOOD", 1.0)["state"], "RUN")   # 30%：变频机没有「卸载」
        self.assertEqual(cs("vsd", 55, 1.0, "GOOD", 1.0)["state"], "STOP")
        self.assertEqual(cs("vsd", 55, 70.0, "GOOD", 1.0)["load_pct"], 120.0)  # 上限截断

    def test_start_stop_two_states(self):
        states = {cs("start_stop", 0.6, p, "GOOD", 1.0)["state"] for p in (0.0, 0.05, 0.2, 0.35, 0.6, 0.7)}
        self.assertEqual(states, {"RUN", "STOP"})


class TankBandTest(unittest.TestCase):
    BAND = {"low_mpa": 0.52, "high_mpa": 0.78, "load_mpa": 0.57, "unload_mpa": 0.75}

    def test_band(self):
        self.assertEqual(twin.tank_band(0.50, self.BAND), "LOW")
        self.assertEqual(twin.tank_band(0.57, self.BAND), "NORMAL")    # 到加载线：正常循环
        self.assertEqual(twin.tank_band(0.75, self.BAND), "NORMAL")    # 到卸载线：正常循环，不变色
        self.assertEqual(twin.tank_band(0.79, self.BAND), "HIGH")
        self.assertEqual(twin.tank_band(None, self.BAND), "UNKNOWN")
        self.assertEqual(twin.tank_band(0.6, None), "MEASURED")


def _layout():
    raw = twin.load_layout("st-demo-01")
    devs = [{"code": f"c{i}", "name": f"{i}# 空压机", "kind": "compressor", "model": "SIM", "measures": None,
             "rated": {"rated_kw": 37, "drive": "fixed", "fad_m3min": 6.0, "load_mpa": 0.6, "unload_mpa": 0.7}}
            for i in (1, 2, 3)]
    pst = {f"meter-c{i}:{k}": "active" for i in (1, 2, 3) for k in ("p_total", "energy_imp_kwh")}
    pst.update({"ai8-01:p_tank": "active", "ai8-01:p_outlet": "active"})
    return twin.resolve_layout(raw, devs, pst)


class LayoutLiveTest(unittest.TestCase):
    def test_layout_files(self):
        for code in ("st-demo-01", "st-demo-02", "st-demo-03", "st-lab-01"):
            raw = twin.load_layout(code)
            self.assertIsNotNone(raw, code)
            self.assertEqual(raw["station"], code)
            ids = {d["id"] for d in raw["devices"]}
            for a, b in raw["links"]:
                self.assertIn(a, ids)
                self.assertIn(b, ids)
        self.assertIsNone(twin.load_layout("../etc/passwd"))

    def test_resolve(self):
        lay = _layout()
        c1 = next(d for d in lay["devices"] if d["id"] == "c1")
        self.assertEqual((c1["rated_kw"], c1["drive"], c1["name"]), (37, "fixed", "1# 空压机"))
        self.assertIn("meter-c1", c1["alarm_subjects"])
        v1 = next(d for d in lay["devices"] if d["id"] == "v1")
        self.assertIn("band_wide", v1["alarm_rules"])
        d1 = next(d for d in lay["devices"] if d["id"] == "d1")
        self.assertFalse(d1["has_points"])
        with self.assertRaises(ValueError):
            twin.resolve_layout({"devices": [{"id": "x", "type": "spaceship"}], "links": []}, [], {})

    def test_live(self):
        lay = _layout()
        latest = {"meter-c1:p_total": (36.0, "GOOD", 1.0, "active"), "meter-c2:p_total": (11.0, "GOOD", 1.0, "active"),
                  "meter-c3:p_total": (0.0, "GOOD", 40.0, "active"),
                  "ai8-01:p_tank": (0.61, "GOOD", 1.0, "active"), "ai8-01:p_outlet": (0.59, "GOOD", 1.0, "active")}
        alarms = [{"id": "1", "rule": "band_wide", "subject": "", "severity": "info", "title": "储气罐压力带偏宽", "active": True},
                  {"id": "2", "rule": "cycles_high", "subject": "c2", "severity": "warning", "title": "2# 加卸载频繁", "active": True},
                  {"id": "3", "rule": "cycles_high", "subject": "c1", "severity": "warning", "title": "已恢复", "active": False}]
        live = twin.build_live(lay, latest, gateway_online=True, gateway_age_s=0.5, diag_1h=None, alarms=alarms)
        dv = live["devices"]
        self.assertEqual([dv[c]["state"] for c in ("c1", "c2", "c3")], ["LOAD", "UNLOAD", "OFFLINE"])
        self.assertEqual(dv["v1"]["state"], "NORMAL")
        self.assertEqual(dv["d1"]["state"], "NO_POINT")
        self.assertEqual(dv["v2"]["state"], "NO_POINT")                  # 干罐没有压力测点
        self.assertEqual(dv["hdr"]["values"][0]["kind"], "measured")
        self.assertEqual(dv["v1"]["alarm"]["severity"], "info")
        self.assertEqual(dv["c2"]["alarm"]["severity"], "warning")
        self.assertIsNone(dv["c1"]["alarm"])                            # 已恢复的告警不高亮
        kinds = {v["key"]: v["kind"] for v in dv["c1"]["values"]}
        self.assertEqual(kinds, {"p_kw": "measured", "flow_est": "estimated", "airflow": "illustrative"})
        for d in dv.values():
            for v in d["values"]:
                self.assertIn(v["kind"], ("measured", "estimated", "illustrative"))
                self.assertIn("unit", v)
                self.assertIn("quality", v)
        self.assertEqual(next(v for v in dv["c2"]["values"] if v["key"] == "airflow")["value"], "断")
        stale = next(v for v in dv["c3"]["values"] if v["key"] == "p_kw")
        self.assertEqual((stale["value"], stale["quality"]), (None, "STALE"))
        # c3 离线 → 站供气量不可估
        self.assertIsNone(live["summary"]["supply_est"]["value"])
        self.assertEqual(live["summary"]["running"], 2)

    def test_live_supply_estimate(self):
        lay = _layout()
        latest = {f"meter-c{i}:p_total": (p, "GOOD", 1.0, "active") for i, p in ((1, 36.0), (2, 36.0), (3, 0.0))}
        live = twin.build_live(lay, latest, gateway_online=True, gateway_age_s=0.5, diag_1h=None, alarms=[])
        self.assertAlmostEqual(live["summary"]["supply_est"]["value"], 12.0)
        self.assertEqual(live["summary"]["supply_est"]["kind"], "estimated")
        self.assertEqual(live["devices"]["v1"]["state"], "OFFLINE")     # 罐压测点没有数据


class ReviewFixesTest(unittest.TestCase):
    """codex-review-v1 / fable-review-impl-v1 修复项。"""

    def test_bad_quality_masked(self):
        lay = _layout()
        latest = {"meter-c1:p_total": (36.0, "GOOD", 1.0, "active"), "meter-c2:p_total": (36.0, "GOOD", 1.0, "active"),
                  "meter-c3:p_total": (0.0, "GOOD", 1.0, "active"),
                  "ai8-01:p_tank": (0.61, "BAD", 1.0, "active"), "ai8-01:p_outlet": (0.59, "UNCERTAIN", 1.0, "active")}
        dv = twin.build_live(lay, latest, gateway_online=True, gateway_age_s=0.5, diag_1h=None, alarms=[])["devices"]
        tank = dv["v1"]["values"][0]
        self.assertEqual((tank["value"], tank["quality"]), (None, "BAD"))      # BAD 不再作为读数显示
        self.assertEqual(dv["v1"]["state"], "UNKNOWN")
        self.assertIsNone(dv["hdr"]["values"][0]["value"])

    def test_total_kw_partial(self):
        lay = _layout()
        latest = {"meter-c1:p_total": (36.0, "GOOD", 1.0, "active"), "meter-c2:p_total": (12.0, "GOOD", 1.0, "active"),
                  "meter-c3:p_total": (30.0, "GOOD", 40.0, "active")}             # c3 超时
        tot = twin.build_live(lay, latest, gateway_online=True, gateway_age_s=0.5, diag_1h=None, alarms=[])["summary"]["total_kw"]
        self.assertIsNone(tot["value"])
        self.assertEqual((tot["subtotal"], tot["covered"]), (48.0, [2, 3]))
        latest["meter-c3:p_total"] = (0.0, "GOOD", 1.0, "active")
        tot = twin.build_live(lay, latest, gateway_online=True, gateway_age_s=0.5, diag_1h=None, alarms=[])["summary"]["total_kw"]
        self.assertEqual((tot["value"], tot["covered"]), (48.0, [3, 3]))

    def test_drive_specific_diag(self):
        md = {"load_unload_pct": 80.0, "cycles_per_h": 9.0, "cycles": 9, "kwh": 30.0, "unload_kwh": 2.0, "run_pct": 95.0,
              "starts": 3, "starts_per_h": 3.0, "coverage_pct": 99.0}
        fx = twin.machine_diag("fixed", md, {})
        self.assertEqual((fx["mode"], fx["cycles_per_h"]), ("load_unload", 9.0))
        vs = twin.machine_diag("vsd", md, {})
        self.assertEqual(vs["mode"], "vsd")
        self.assertNotIn("cycles_per_h", vs)
        self.assertNotIn("unload_kwh", vs)
        ss = twin.machine_diag("start_stop", md, {})
        self.assertEqual((ss["mode"], ss["starts_per_h"]), ("start_stop", 3.0))
        self.assertIn("积分", fx["kwh_basis"])                                 # 电量是积分估算，不是电表读数

    def test_layout_tenant_isolation(self):
        self.assertIsNotNone(twin.load_layout("st-demo-01", "t-demo"))
        self.assertIsNone(twin.load_layout("st-demo-01", "t-other"))         # 别的租户同名站不套用
        self.assertIsNone(twin.load_layout("st-demo-01", "../x"))

    def test_ownership(self):
        raw = twin.load_layout("st-demo-01", "t-demo")
        devs = [{"code": c} for c in ("c1", "c2", "c3")]
        pst = {f"meter-c{i}:{k}": "active" for i in (1, 2, 3) for k in ("p_total", "energy_imp_kwh")}
        pst.update({"ai8-01:p_tank": "active", "ai8-01:p_outlet": "active"})
        self.assertEqual(twin.check_ownership(raw, devs, pst), [])
        self.assertTrue(twin.check_ownership(raw, devs[:2], pst))            # 少一台机
        del pst["ai8-01:p_tank"]
        self.assertIn("point ai8-01:p_tank", twin.check_ownership(raw, devs, pst))

    def test_treatment_drop_and_setpoint_source(self):
        lay = _layout()
        v1 = next(d for d in lay["devices"] if d["id"] == "v1")
        self.assertEqual(v1["band"]["source"], "manual")
        latest = {"ai8-01:p_tank": (0.598, "GOOD", 1.0, "active"), "ai8-01:p_outlet": (0.540, "GOOD", 1.0, "active")}
        drop = twin.build_live(lay, latest, gateway_online=True, gateway_age_s=0.5, diag_1h=None, alarms=[])["summary"]["treatment_drop"]
        self.assertAlmostEqual(drop["value"], 0.058)
        self.assertTrue(drop["warn"])
        latest["ai8-01:p_outlet"] = (0.560, "GOOD", 1.0, "active")
        drop = twin.build_live(lay, latest, gateway_online=True, gateway_age_s=0.5, diag_1h=None, alarms=[])["summary"]["treatment_drop"]
        self.assertFalse(drop["warn"])

    def test_alarm_counts(self):
        lay = _layout()
        alarms = [{"rule": "x", "severity": "warning", "title": "a", "active": True, "acked": False},
                  {"rule": "y", "severity": "info", "title": "b", "active": True, "acked": True},
                  {"rule": "z", "severity": "critical", "title": "c", "active": False, "acked": False}]
        s = twin.build_live(lay, {}, gateway_online=True, gateway_age_s=0.5, diag_1h=None, alarms=alarms)["summary"]
        self.assertEqual((s["alarms_active"], s["alarms_unacked"], s["alarms_active_unacked"]), (2, 2, 1))

    def test_thresholds_single_source(self):
        import yaml
        cfg = yaml.safe_load((twin.CONFIG_DIR.parent / "diag.yaml").read_text(encoding="utf-8"))["state"]
        self.assertEqual((twin.LOAD_RATIO, twin.STOP_RATIO), (cfg["load_ratio"], cfg["stop_ratio"]))


class SimulatorRestartTest(unittest.TestCase):
    def _plant(self):
        import random
        import yaml
        from newco.simulator import Plant
        cfg = yaml.safe_load((twin.CONFIG_DIR.parent / "site-sim.yaml").read_text(encoding="utf-8"))["simulator"]
        pl = Plant(cfg, random.Random(1))
        # 钉到白天（10:00 站点时区）：clock0 默认取墙钟，落在 night 低用气时段（00:00–06:00）时预跑后
        # 不会有机组加载，测试结果随运行时刻变化（CI 跑在 UTC，北京时间夜里即 UTC 16–22 点必挂）。
        from datetime import datetime
        pl.clock0 = datetime(2026, 1, 5, 10, 0, tzinfo=pl.tz).timestamp()
        return pl

    def test_warm_up_leaves_stop(self):
        from newco.simulator import warm_up
        pl = self._plant()
        self.assertTrue(all(c.state == "STOP" for c in pl.comps))
        warm_up(pl, 900, 0.5)
        self.assertTrue(any(c.state == "LOAD" for c in pl.comps))
        self.assertEqual(pl.t, 0.0)

    def test_save_restore(self):
        import tempfile
        from pathlib import Path
        from newco.simulator import restore_state, save_state, warm_up
        a = self._plant()
        warm_up(a, 600, 0.5)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.json"
            save_state(a, f)
            b = self._plant()
            self.assertTrue(restore_state(b, f))
            self.assertEqual([c.state for c in a.comps], [c.state for c in b.comps])
            self.assertAlmostEqual(a.p, b.p)
            self.assertAlmostEqual(a.comps[0].energy_kwh, b.comps[0].energy_kwh)
            self.assertFalse(restore_state(self._plant(), f, now=__import__("time").time() + 7200))   # 过期


class FlowUnit(unittest.TestCase):
    def test_flow_shows_point_unit(self):
        """车间流量按测点自己的单位写：m³/min 的流量计不能写成模板的 m³/h（差 60 倍）；没填单位、不是流量单位的照模板写。"""
        lay = {"devices": [{"id": "w", "type": "workshop", "name": "A 车间", "points": {"flow": "fm:f"}, "values_meta": {"flow": {"label": "用气流量", "unit": "m³/h", "dp": 1}}}], "links": []}
        lay = twin.resolve_layout(lay, [], {"fm:f": "active"})
        for own, want in (("m³/min", "m³/min"), ("Nm³/h", "Nm³/h"), ("m³/h", "m³/h"), (None, "m³/h"), ("kW", "m³/h")):
            v = twin.build_live(lay, {"fm:f": (12.4, "GOOD", 1.0, "active", 1, own)}, gateway_online=True, gateway_age_s=1, diag_1h=None, alarms=[])["devices"]["w"]["values"][0]
            self.assertEqual((v["value"], v["unit"]), (12.4, want), own)
        v = twin.build_live(lay, {"fm:f": (0.352, "GOOD", 1.0, "active", 1, "m³/min")}, gateway_online=True, gateway_age_s=1, diag_1h=None, alarms=[])["devices"]["w"]["values"][0]
        self.assertEqual(v["value"], 0.35)   # 单位大、数小：不按模板的一位小数取整成 0.4


if __name__ == "__main__":
    unittest.main()
