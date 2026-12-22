"""问答里数字的位数（newco/agent/units.py）：和看板 fmtNum / fmtKwh 同一份用例；非零不写成 0；按工具结果的形状逐处取。"""
import json
import unittest
from pathlib import Path

from newco.agent import units

CASES = json.loads((Path(__file__).parent / "fixtures/num-format.json").read_text(encoding="utf-8"))["cases"]


class UnitsTest(unittest.TestCase):
    def test_same_as_board(self):
        for v, unit, shown in CASES:
            with self.subTest(v=v, unit=unit):
                got = units.tidy_kwh(v) if unit == "period_kwh" else units.tidy(v, unit)
                board = float(shown.replace(" ", "").replace(",", ""))
                self.assertEqual(got, board if board or not v else v)   # 看板显示成 0 的非零数：这里留着

    def test_nonzero_never_zero(self):
        for v, unit, want in ((0.004, "kW", 0.004), (0.00042, "MPa", 0.0004), (-0.0031, "kW", -0.003), (0.3, "dBm", 0.3),
                              (0.04, "°C", 0.04), (0.0, "kW", 0.0)):
            with self.subTest(v=v, unit=unit):
                self.assertEqual(units.tidy(v, unit), want)
        self.assertEqual((units.tidy_kwh(0.04), units.tidy_kwh(0.0)), (0.04, 0.0))

    def test_non_numbers_kept(self):
        for v in (None, "停机", True, 3, float("inf")):
            self.assertIs(units.tidy(v, "kW"), v)
            self.assertIs(units.tidy_kwh(v), v)

    def test_changes_from_raw_values(self):
        """评审 r1：1392.45 和 1391.52 取整后一样，差要用原值算；缺数的日子跳过；没有电量的比平均值。"""
        day = lambda ds, kwh, t: {"date": ds, "series": [{"id": "m:p_total", "unit": "kW", "stats": {"avg": 58.0, "kwh": kwh}},   # noqa: E731
                                                         {"id": "t:temp_c", "unit": "°C", "stats": {"avg": t}}]}
        v = units.tidy_result("get_daily", {"days": [day("d1", 1391.52, 20.04), day("d2", None, None), day("d3", 1392.45, 21.5)]})
        self.assertEqual([d["series"][0]["stats"]["kwh"] for d in v["days"]], [1392, None, 1392])
        self.assertIn({"id": "m:p_total", "what": "电量", "date": "d3", "than": "d1", "unit": "kWh", "diff": 0.9, "pct": 0.1}, v["changes"])
        self.assertIn({"id": "t:temp_c", "what": "平均值", "date": "d3", "than": "d1", "unit": "°C", "diff": 1.5, "pct": 7.3}, v["changes"])

    def test_changes_partial_day(self):
        """评审 r2：今天只算到现在，和昨天整天比要带说明。"""
        day = lambda ds, kwh, whole: {"date": ds, "whole_day": whole, "series": [{"id": "m:e", "kwh": kwh}]}   # noqa: E731
        ch = units.tidy_result("get_daily", {"days": [day("d1", 100.0, True), day("d2", 110.0, True), day("d3", 40.0, False)]})["changes"]
        self.assertEqual([("partial" in c, c["diff"]) for c in ch], [(False, 10.0), (True, -70.0)])
        self.assertIn("d3 还没过完", ch[1]["partial"])

    def test_two_meters_same_day(self):
        """评审 r2：同一天两块表 804.49 和 803.51，取整都是 804，会答成一样多：这时留 2 位。"""
        for a, b, want in ((804.49, 803.51, [804.49, 803.51]), (804.49, 790.1, [804, 790]), (804.49, 804.49, [804, 804])):
            with self.subTest(a=a, b=b):
                v = units.tidy_result("get_daily", {"days": [{"date": "d", "series": [{"id": "a:e", "kwh": a}, {"id": "b:p", "stats": {"kwh": b}}]}]})
                x, y = v["days"][0]["series"]
                self.assertEqual([x["kwh"], y["stats"]["kwh"]], want)

    def test_shapes(self):
        rt = units.tidy_result("get_realtime", {"points": [{"id": "m:p_total", "value": 39.372588, "unit": "kW"}, {"id": "x", "value": None, "unit": None}]})
        self.assertEqual([p["value"] for p in rt["points"]], [39.4, None])
        h = units.tidy_result("get_history", {"series": [{"id": "m:p_total", "unit": "kW", "stats": {"avg": 12.3456, "kwh": 804.9912, "n": 60},
                                                         "rows": [["10:00", 12.3456, 0.04012, 39.372588]]}, {"id": "y", "error": "测点不存在"}]})
        self.assertEqual(h["series"][0]["stats"], {"avg": 12.3, "kwh": 804.99, "n": 60})
        self.assertEqual(h["series"][0]["rows"], [["10:00", 12.3, 0.04, 39.4]])
        d = units.tidy_result("get_daily", {"days": [{"series": [{"id": "m:energy_imp_kwh", "unit": "kWh", "kwh": 73.1834}]}, {"error": "这一天还没到"}]})
        self.assertEqual(d["days"][0]["series"][0]["kwh"], 73.2)
        self.assertNotIn("changes", d)
        o = units.tidy_result("get_site_overview", {
            "process": {"total_kw": 39.37, "p_tank": 0.634567, "running": 1}, "machines": [{"p_kw": 39.37, "rated_kw": 37}],
            "today": {"energy_today_kwh": 1013.7}, "diag": {"1h": {"kwh": 36.254, "pressure_mpa": {"p5": 0.61234}}}})
        self.assertEqual(o, {"process": {"total_kw": 39.4, "p_tank": 0.635, "running": 1}, "machines": [{"p_kw": 39.4, "rated_kw": 37}],
                             "today": {"energy_today_kwh": 1014}, "diag": {"1h": {"kwh": 36.3, "pressure_mpa": {"p5": 0.612}}}})
        a = {"items": [{"desc": "39.372588 kW"}]}
        self.assertIs(units.tidy_result("get_alarms", a), a)
