"""P1-15 用能分析接口的切分（大类 / 细分 / 设备 / 区域）和趋势（newco/api_energy.py），不连库：电表清单和小时聚合换成假的。

库里真跑 SQL、权限、开关见 tests/test_energy_analysis_db.py。
"""
import unittest
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import api_energy as AE
from newco import energy as E
from tests.test_energy_calc import H, bj, counter, meter, power


class BreakdownTest(unittest.TestCase):
    """接口的切分（大类 / 细分 / 设备 / 区域）和趋势：库换成假的行。统计「昨天」= 12-09。"""
    now = bj(2026, 12, 10, 12)
    st = {"id": 7, "tz": "Asia/Shanghai"}

    def setUp(self):
        self.ms = [
            meter(1, "main-1", is_total=True, cap_kw=500), meter(2, "main-2", is_total=True, cap_kw=500),
            meter(3, "m-ch1", category="hvac", category_name="暖通空调", category_sort=10, subitem_id=11, subitem_name="主机",
                  measures_code="ch-1", measures_name="1# 冷机", area_id=5, area_name="一车间", cap_kw=200),
            meter(4, "m-ch2", category="hvac", category_name="暖通空调", category_sort=10, subitem_id=11, subitem_name="主机",
                  area_id=6, area_name="二车间", area_parent_id=5, cap_kw=200),
            meter(5, "m-pump", category="hvac", category_name="暖通空调", category_sort=10, cap_kw=200),
            meter(6, "m-air", category="power", category_name="动力", category_sort=40, subitem_id=21, subitem_name="空压",
                  e_pid=None, p_pid=99),
            meter(7, "m-misc"),
        ]
        t = bj(2026, 12, 9) - H
        self.e = {1001: counter(t, 25, 100), 1002: counter(t, 25, 50), 1003: counter(t, 25, 40), 1004: counter(t, 25, 30),
                  1005: counter(t, 25, 10, skip=(2,)), 1007: counter(t, 25, 5)}
        self.p = {99: power(t, 25, 20)}

    def call(self, by="category", category=None, subitem=None, ms=None, rng=("yesterday", None, None)):
        ms = self.ms if ms is None else ms
        tz, now, t0, t1, p0, p1 = AE._window(self.st, *rng, now=self.now)
        with mock.patch.object(E, "load_meters", return_value=ms), \
                mock.patch.object(E, "fetch_rows", return_value=(self.e, self.p)):
            return AE.breakdown_data(None, self.st, tz, now, t0, t1, p0, p1, by, category, subitem)

    def test_by_category(self):
        d = self.call()
        self.assertEqual(d["total"]["kwh"], 3600.0)                          # 两块总表相加
        self.assertAlmostEqual(d["classified"]["kwh"], 24 * 70 + 230 - 10 * 1 / 60 + 480, places=3)
        self.assertEqual([i["key"] for i in d["items"]], ["hvac", "power"])
        hv = d["items"][0]
        self.assertEqual((hv["meters"], hv["incomplete"]), (3, True))
        self.assertAlmostEqual(hv["coverage"], 71 / 72, places=4)
        self.assertTrue(d["items"][1]["estimated"])
        self.assertAlmostEqual(hv["share"], hv["kwh"] / 3600, places=4)
        self.assertFalse(d["unclassified"]["over_total"])
        self.assertAlmostEqual(d["prev"]["total_kwh"], 150 * 59 / 60, places=3)   # 前天只有 23 点那小时（小时内首值到末值）
        self.assertTrue(d["prev"]["incomplete"])

    def test_by_subitem_and_device(self):
        d = self.call("subitem", "hvac")
        self.assertEqual([(i["key"], i["name"], i["meters"]) for i in d["items"]], [("11", "主机", 2), ("none", "未细分", 1)])
        self.assertAlmostEqual(sum(i["share"] for i in d["items"]), 1.0, places=3)
        d = self.call("device", "hvac", "11")
        self.assertEqual([(i["key"], i["name"], i["device_code"]) for i in d["items"]],
                         [("m-ch1", "1# 冷机", "ch-1"), ("m-ch2", "表 m-ch2", None)])
        self.assertEqual(d["items"][0]["avg_kw"], 40.0)
        d = self.call("device", "hvac", "none")
        self.assertEqual([i["key"] for i in d["items"]], ["m-pump"])
        self.assertEqual(self.call("device", "hvac")["items"][0]["meter_code"], "m-ch1")

    def test_by_area(self):
        d = self.call("area")
        got = {i["key"]: (i["name"], i["meters"], i["parent_id"]) for i in d["items"]}
        self.assertEqual(got, {"5": ("一车间", 1, None), "6": ("二车间", 1, 5), "none": ("未划区域", 3, None)})

    def test_no_total_uncategorized_item(self):
        ms = [m for m in self.ms if not m.is_total]
        d = self.call(ms=ms)
        self.assertTrue(d["no_total"])
        self.assertIsNone(d["unclassified"])
        self.assertEqual(d["items"][-1]["key"], E.UNCATEGORIZED)
        self.assertAlmostEqual(sum(i["kwh"] for i in d["items"]), d["total"]["kwh"], places=3)

    def test_over_total(self):
        self.e[1001] = counter(bj(2026, 12, 9) - H, 25, 10)
        self.e[1002] = counter(bj(2026, 12, 9) - H, 25, 10)
        d = self.call()
        self.assertEqual((d["unclassified"]["kwh"], d["unclassified"]["over_total"]), (None, True))
        self.assertLessEqual(sum(i["share"] for i in d["items"]), 1.0001)   # 分母取较大的分项合计

    def test_trend_day_and_hour(self):
        tz, now, t0, t1, _, _ = AE._window(self.st, "yesterday", None, None, now=self.now)
        with mock.patch.object(E, "load_meters", return_value=self.ms), \
                mock.patch.object(E, "fetch_rows", return_value=(self.e, self.p)):
            d = AE.trend_data(None, self.st, tz, now, t0, t1, "day")
            h = AE.trend_data(None, self.st, tz, now, t0, t1, "hour")
        self.assertEqual([s["key"] for s in d["series"]], ["hvac", "power", E.UNCLASSIFIED])
        self.assertEqual(len(d["buckets"]), 1)
        self.assertEqual(d["total"]["kwh"], [3600.0])
        stacked = sum(s["kwh"][0] for s in d["series"])
        self.assertAlmostEqual(stacked, 3600.0, places=3)                   # 堆起来等于总用电
        self.assertEqual(len(h["buckets"]), 24)
        self.assertEqual(h["buckets"][0], "2026-12-09T00:00:00+08:00")
        self.assertTrue(h["series"][0]["incomplete"][1])                    # m-pump 缺 01 点那小时
        self.assertFalse(h["series"][0]["incomplete"][2])

    def test_avg_kw_uses_actual_duration(self):
        """平均功率按实际时长：当前小时只过了 30 分钟，40 kW 的表平均功率仍是 40（评审建议 8）。"""
        now = bj(2026, 12, 9, 2, 30)
        self.e = {1003: counter(bj(2026, 12, 9) - H, 4, 40)}
        self.e[1003][E.floor_hour(now)] = (self.e[1003][E.floor_hour(now)][0], self.e[1003][E.floor_hour(now) - H][1] + 20)
        tz, _, t0, _, p0, p1 = AE._window(self.st, "today", None, None, now=now)
        ms = [m for m in self.ms if m.code == "m-ch1"]
        with mock.patch.object(E, "load_meters", return_value=ms), mock.patch.object(E, "fetch_rows", return_value=(self.e, {})):
            d = AE.breakdown_data(None, self.st, tz, now, t0, now, p0, p1, "device", "hvac", None)
        self.assertAlmostEqual(d["items"][0]["kwh"], 100.0, places=3)
        self.assertAlmostEqual(d["items"][0]["avg_kw"], 40.0, places=3)

    def test_trend_day_long_range_is_linear(self):
        """按日 trend 每块表只遍历一次（评审必须修 2）：80 块表 × 366 天，汇总在 2 秒内（以前按格反复扫整段约 16 秒）。"""
        import time
        t0, now = bj(2025, 12, 10), bj(2026, 12, 10, 12)
        sl = E.slots(t0, now, now)
        ms = [meter(i, f"m{i:03d}", category=("hvac", "power")[i % 2], category_name="x", cap_kw=100) for i in range(80)]
        ms.append(meter(999, "main", is_total=True, cap_kw=10000))
        calcs = {m.id: E.Calc(kwh={b: 1.0 for b, _ in sl}, present={b for b, _ in sl}, expected={b for b, _ in sl}) for m in ms}
        with mock.patch.object(E, "load_meters", return_value=ms), mock.patch.object(E, "compute", return_value=calcs):
            started = time.perf_counter()
            d = AE.trend_data(None, self.st, E.ZoneInfo("Asia/Shanghai"), now, t0, now, "day")
            took = time.perf_counter() - started
        self.assertEqual(len(d["buckets"]), 366)
        self.assertEqual(d["total"]["kwh"][0], 24.0)
        self.assertEqual(d["series"][0]["kwh"][0], 40 * 24.0)
        self.assertLess(took, 2.0)


class CacheTest(unittest.TestCase):
    """缓存（评审必须修 3）：只缓存预设范围，条目有上限，过期的写入时清掉。"""

    def setUp(self):
        AE._cache.clear()
        self.addCleanup(AE._cache.clear)

    def test_custom_range_not_cached(self):
        calls = []
        fn = lambda: calls.append(1) or len(calls)   # noqa: E731
        self.assertEqual((AE.cached("k", fn, False), AE.cached("k", fn, False)), (1, 2))
        self.assertEqual(len(AE._cache), 0)
        self.assertEqual((AE.cached("p", fn, True), AE.cached("p", fn, True)), (3, 3))

    def test_bounded_and_expired_purged(self):
        with mock.patch.object(AE, "CACHE_MAX", 5):
            for i in range(12):
                AE.cached(f"k{i}", lambda: i, True)
            self.assertEqual(list(AE._cache), [f"k{i}" for i in range(7, 12)])
        t = AE._time.monotonic()
        with mock.patch.object(AE._time, "monotonic", return_value=t + AE.CACHE_S + 1):
            AE.cached("new", lambda: 0, True)
        self.assertEqual(list(AE._cache), ["new"])

    def test_same_key_concurrent_computed_once(self):
        """同键并发合并（第 2 轮建议 1）：两个请求同时要同一个键，只算一次，后到的拿前一个的结果。"""
        import threading
        import time
        calls, out = [], []

        def fn():
            calls.append(1)
            time.sleep(0.2)
            return len(calls)
        ts = [threading.Thread(target=lambda: out.append(AE.cached("same", fn, True))) for _ in range(3)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual((len(calls), out), (1, [1, 1, 1]))

    def test_endpoint_custom_range_bypasses_cache(self):
        st = {"id": 7, "tz": "Asia/Shanghai", "code": "x"}
        with mock.patch.object(AE, "_station", return_value=st), mock.patch.object(AE, "_limited", return_value={"ok": 1}) as lim, \
                mock.patch.object(AE.A, "pool", mock.MagicMock()), mock.patch.object(AE, "_check_drill"):
            AE.energy_breakdown("x", None, range=None, start=E.date(2026, 1, 1), end=E.date(2026, 1, 2), by="category",
                                category=None, subitem=None)
            AE.energy_trend("x", None, range=None, start=E.date(2026, 1, 1), end=E.date(2026, 1, 2), interval="day")
            self.assertEqual(len(AE._cache), 0)
            AE.energy_breakdown("x", None, range="7d", start=None, end=None, by="category", category=None, subitem=None)
            AE.energy_breakdown("x", None, range="7d", start=None, end=None, by="category", category=None, subitem=None)
        self.assertEqual(lim.call_count, 3)
        self.assertEqual(len(AE._cache), 1)


if __name__ == "__main__":
    unittest.main()
