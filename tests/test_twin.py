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


if __name__ == "__main__":
    unittest.main()
