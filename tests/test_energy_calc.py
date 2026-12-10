"""P1-15 电量口径（newco/energy.py），不连库：小时聚合的行直接喂。

接口的切分和趋势见 tests/test_energy_api.py；库里真跑 SQL、权限、开关见 tests/test_energy_analysis_db.py。
"""
import os
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

from newco import energy as E

SH = ZoneInfo("Asia/Shanghai")
UTC = timezone.utc
H = timedelta(hours=1)


def bj(*a):
    return datetime(*a, tzinfo=SH)


def counter(t0, hours, kw, start=1000.0, skip=(), jumps=None):
    """每小时匀速 kw 的电能表：{UTC 小时格: (first_v, last_v)}。skip = 缺的小时序号；jumps = {序号: 本小时末值额外加的量}。"""
    out, v = {}, start
    b = E.floor_hour(t0)
    for i in range(hours):
        first = v + kw / 60.0      # 第一条在 1 分钟后
        v += kw
        v += (jumps or {}).get(i, 0.0)
        if i not in skip:
            out[b + i * H] = (first, v)
    return out


def power(t0, hours, kw, skip=()):
    b = E.floor_hour(t0)
    return {b + i * H: (kw, kw * 1.1) for i in range(hours) if i not in skip}


def meter(i, code, **kw):
    kw.setdefault("e_pid", 1000 + i)
    return E.Meter(id=i, code=code, name="表 " + code, **kw)


class SlotsTest(unittest.TestCase):
    def test_day_boundary_in_station_tz(self):
        """北京时间的自然日 = UTC 前一天 16:00 起 24 个整点格。"""
        t0, t1 = bj(2026, 12, 9), bj(2026, 12, 10)
        sl = E.slots(t0, t1, bj(2026, 12, 11), SH)
        self.assertEqual(len(sl), 24)
        self.assertEqual(sl[0][0], datetime(2026, 12, 8, 16, tzinfo=UTC))
        self.assertTrue(all(w == 1.0 for _, w in sl))

    def test_partial_end_hour_prorated_only_when_hour_ended(self):
        now = bj(2026, 12, 9, 15, 20)
        sl = E.slots(bj(2026, 12, 8), bj(2026, 12, 8, 15, 20), now, SH)   # 昨天 0 点到昨天此刻（环比）
        self.assertEqual(len(sl), 16)
        self.assertAlmostEqual(sl[-1][1], 1 / 3)
        sl2 = E.slots(bj(2026, 12, 9), now, now, SH)                     # 今天到现在：当前小时读数本来就只到现在
        self.assertEqual((len(sl2), sl2[-1][1]), (16, 1.0))

    def test_day_buckets_cross_month(self):
        d = E.day_buckets(bj(2026, 11, 30), bj(2026, 12, 2), SH)
        self.assertEqual([a.date() for a, _ in d], [date(2026, 11, 30), date(2026, 12, 1)])
        self.assertEqual(len(E.hour_set(*d[1])), 24)

    def test_half_hour_timezone_hour_belongs_to_one_day(self):
        """+05:30 的站：自然日边界向前取整到整点，边界那一小时只归一天（评审建议 2）。"""
        kol = ZoneInfo("Asia/Kolkata")
        days = E.day_buckets(datetime(2026, 12, 1, tzinfo=kol), datetime(2026, 12, 3, tzinfo=kol), kol)
        a, b = (E.hour_set(x, y) for x, y in days)
        self.assertEqual(a & b, set())
        self.assertEqual((len(a), len(b)), (24, 24))

    def test_half_hour_timezone_day_sum_matches_hour_set(self):
        """+05:30 的站，Codex 第 1 轮必须修 1：一整天 10 kW 汇总 = 240（不是把边界那半小时也算进来的 245），
        和 hour_set（按日趋势）是同一批小时；相邻两天各算各的，不重复、不漏，合起来 = 两天一起算。"""
        kol = ZoneInfo("Asia/Kolkata")
        d1, d2, d3 = (datetime(2026, 1, d, tzinfo=kol) for d in (1, 2, 3))
        now = d3 + timedelta(days=1)
        m = meter(1, "m", e_pid=None, p_pid=1)

        def day(a, b):
            sl = E.slots(a, b, now, kol)
            return sl, E.meter_calc(m, {}, power(a - H, 80, 10), sl, now)
        sl1, c1 = day(d1, d2)
        sl2, c2 = day(d2, d3)
        _, both = day(d1, d3)
        self.assertEqual(sum(c1.kwh.values()), 240.0)
        self.assertEqual({b for b, _ in sl1}, E.hour_set(d1, d2))
        self.assertTrue(all(w == 1.0 for _, w in sl1 + sl2))
        self.assertEqual({b for b, _ in sl1} & {b for b, _ in sl2}, set())
        self.assertEqual(sum(c1.kwh.values()) + sum(c2.kwh.values()), sum(both.kwh.values()))
        self.assertEqual(sum(both.kwh.values()), 480.0)

    def test_half_hour_timezone_cutoff_still_prorated(self):
        """非整点时区里，环比用的「昨天此刻」不是自然日边界，最后一格照旧按比例（只把 0 点那种边界取整）。"""
        kol = ZoneInfo("Asia/Kolkata")
        now = datetime(2026, 1, 2, 10, 20, tzinfo=kol)                  # UTC 04:50
        sl = E.slots(datetime(2026, 1, 1, tzinfo=kol), now - timedelta(days=1), now, kol)
        self.assertEqual(sl[-1][0], datetime(2026, 1, 1, 4, tzinfo=UTC))
        self.assertAlmostEqual(sl[-1][1], 50 / 60)
        self.assertEqual(len(sl), 11)                                   # 前一天 18:00 UTC 到 04:00 UTC 那格


class ResolveTest(unittest.TestCase):
    now = bj(2026, 12, 9, 15, 20)

    def r(self, rng=None, s=None, e=None):
        return E.resolve(rng, s, e, SH, self.now)

    def test_presets(self):
        self.assertEqual(self.r("today"), (bj(2026, 12, 9), self.now, bj(2026, 12, 8), bj(2026, 12, 8, 15, 20)))
        self.assertEqual(self.r("yesterday"), (bj(2026, 12, 8), bj(2026, 12, 9), bj(2026, 12, 7), bj(2026, 12, 8)))
        # 7d：本期 12-03 0 点到现在（6 天 15:20），上期等长：11-26 0 点到 12-02 15:20
        self.assertEqual(self.r("7d"), (bj(2026, 12, 3), self.now, bj(2026, 11, 26), bj(2026, 12, 2, 15, 20)))
        t0, t1, p0, p1 = self.r("this_month")
        self.assertEqual((t0, p0, p1), (bj(2026, 12, 1), bj(2026, 11, 1), bj(2026, 11, 9, 15, 20)))
        self.assertEqual(self.r("last_month"), (bj(2026, 11, 1), bj(2026, 12, 1), bj(2026, 10, 1), bj(2026, 11, 1)))

    def test_this_month_prev_capped_at_month_end(self):
        now = bj(2026, 3, 31, 12)   # 3 月 31 日：上月 2 月只有 28 天，环比截到 3 月 1 日
        t0, t1, p0, p1 = E.resolve("this_month", None, None, SH, now)
        self.assertEqual((p0, p1), (bj(2026, 2, 1), bj(2026, 3, 1)))

    def test_last_month_across_year(self):
        now = bj(2027, 1, 5)
        self.assertEqual(E.resolve("last_month", None, None, SH, now)[:3], (bj(2026, 12, 1), bj(2027, 1, 1), bj(2026, 11, 1)))

    def test_custom(self):
        t0, t1, p0, p1 = self.r(None, date(2026, 11, 28), date(2026, 12, 2))
        self.assertEqual((t0, t1, p0, p1), (bj(2026, 11, 28), bj(2026, 12, 3), bj(2026, 11, 23), bj(2026, 11, 28)))
        self.assertEqual(self.r(None, date(2026, 12, 8), date(2026, 12, 31))[1], self.now)   # 截到现在

    def test_prev_same_length(self):
        """环比上期和本期等长（评审必须修 4）：7d、自定义到今天，上期都只取到对应时刻；历史整段的自定义范围上期是整段。"""
        for args in (("7d",), ("today",), (None, date(2026, 12, 5), date(2026, 12, 9)), (None, date(2026, 12, 1), date(2026, 12, 20)),
                     (None, date(2026, 11, 1), date(2026, 11, 3)), ("yesterday",)):
            with self.subTest(args=args):
                t0, t1, p0, p1 = self.r(*args)
                self.assertEqual(p1 - p0, t1 - t0)
                self.assertLessEqual(p1, t0)
        t0, t1, p0, p1 = self.r(None, date(2026, 12, 5), date(2026, 12, 9))
        self.assertEqual((p0, p1), (bj(2026, 11, 30), bj(2026, 12, 4, 15, 20)))

    def test_invalid(self):
        for a in (("today", date(2026, 12, 1), None), (None, date(2026, 12, 1), None), (None, date(2026, 12, 5), date(2026, 12, 1)),
                  (None, date(2026, 12, 10), date(2026, 12, 11)), (None, date(2025, 1, 1), date(2026, 12, 1)), ("2d", None, None)):
            with self.subTest(a=a), self.assertRaises(ValueError):
                self.r(*a)


class MeterCalcTest(unittest.TestCase):
    t0, t1 = bj(2026, 12, 9), bj(2026, 12, 10)
    now = bj(2026, 12, 11)

    def calc(self, m, e=None, p=None, t0=None, t1=None, now=None):
        t0, t1, now = t0 or self.t0, t1 or self.t1, now or self.now
        return E.meter_calc(m, e or {}, p or {}, E.slots(t0, t1, now, SH), now)

    def test_hourly_last_minus_last(self):
        """含区间前一小时的末值做基准：24 小时 × 10 kW = 240 kWh，每小时 10。"""
        m = meter(1, "m1", cap_kw=20)
        c = self.calc(m, counter(self.t0 - H, 25, 10))
        self.assertAlmostEqual(sum(c.kwh.values()), 240)
        self.assertEqual((len(c.present), len(c.expected), c.jumps, c.estimated), (24, 24, 0, False))

    def test_no_baseline_uses_in_hour_first(self):
        """区间前一小时没有数（刚装表）：第一小时只算小时内首值到末值。"""
        m = meter(1, "m1", cap_kw=20)
        c = self.calc(m, counter(self.t0, 24, 10))
        self.assertAlmostEqual(sum(c.kwh.values()), 230 + 10 * 59 / 60)

    def test_rollback_not_counted_one_segment(self):
        """读数回退（换表清零）：那一小时不计，算一次分段，后面照常。"""
        m = meter(1, "m1", cap_kw=20)
        c = self.calc(m, counter(self.t0 - H, 25, 10, jumps={5: -5000}))
        self.assertEqual(c.jumps, 1)
        self.assertAlmostEqual(sum(c.kwh.values()), 230)

    def test_jump_over_physical_limit(self):
        """跳变超过 额定 × 1 h × 1.5：不计。上限依次取计量对象额定 → max_kw → 电表额定。"""
        e = counter(self.t0 - H, 25, 10, jumps={3: 25})   # 第 3 小时 35 kWh
        self.assertEqual(self.calc(meter(1, "m1", cap_kw=20), e).jumps, 1)        # 20 × 1.5 = 30 < 35
        self.assertEqual(self.calc(meter(1, "m1", cap_kw=30), e).jumps, 0)        # 45 ≥ 35
        self.assertEqual(E.static_cap_kw("37", None, "600"), 37.0)
        self.assertEqual(E.static_cap_kw(None, 15.0, "600"), 15.0)
        self.assertEqual(E.static_cap_kw("bad", None, "600"), 600.0)
        self.assertIsNone(E.static_cap_kw(None, None, None))

    def test_jump_cap_from_measured_power_and_uncapped(self):
        """没有任何额定：用这块表这小时和上一小时实测功率最大值；连功率都没有，只认回退（uncapped）。"""
        e = counter(self.t0 - H, 25, 10, jumps={3: 500})
        m = meter(1, "m1", p_pid=9)
        c = self.calc(m, e, power(self.t0 - H, 25, 10))   # 最大 11 kW × 1.5 = 16.5 < 510
        self.assertEqual((c.jumps, c.uncapped), (1, False))
        c2 = self.calc(meter(1, "m1"), e)
        self.assertEqual((c2.jumps, c2.uncapped), (0, True))
        self.assertAlmostEqual(sum(c2.kwh.values()), 740)

    def test_missing_hours(self):
        """缺两小时：覆盖率 22 / 24；缺的小时之后那一小时只算小时内（不把缺掉的电量挪过来）。"""
        m = meter(1, "m1", cap_kw=20)
        c = self.calc(m, counter(self.t0 - H, 25, 10, skip=(5, 6)))
        self.assertEqual((len(c.present), len(c.expected)), (22, 24))
        self.assertAlmostEqual(sum(c.kwh.values()), 210 + 10 * 59 / 60)

    def test_current_hour_without_data_is_not_missing(self):
        now = bj(2026, 12, 9, 3, 2)
        c = self.calc(meter(1, "m1", cap_kw=20), counter(self.t0 - H, 4, 10), now=now, t1=now)   # 到 03:00 前有数，03 点这格还没数
        self.assertEqual((len(c.present), len(c.expected)), (3, 3))
        c2 = self.calc(meter(1, "m1", cap_kw=20), counter(self.t0 - H, 3, 10), now=now, t1=now)  # 02 点那格也没数：算缺
        self.assertEqual((len(c2.present), len(c2.expected)), (2, 3))

    def test_power_only_estimated(self):
        m = meter(1, "m1", e_pid=None, p_pid=9)
        c = self.calc(m, None, power(self.t0, 24, 8, skip=(0,)))
        self.assertTrue(c.estimated)
        self.assertAlmostEqual(sum(c.kwh.values()), 8 * 23)
        self.assertEqual((len(c.present), len(c.expected)), (23, 24))
        now = bj(2026, 12, 9, 1, 30)   # 当前小时按已过的时长
        c2 = self.calc(m, None, power(self.t0, 2, 8), now=now, t1=now)
        self.assertAlmostEqual(sum(c2.kwh.values()), 8 + 4)

    def test_no_points_all_missing(self):
        c = self.calc(meter(1, "m1", e_pid=None), None, None)
        self.assertEqual((len(c.present), len(c.expected), c.kwh), (0, 24, {}))

    def test_cross_month_daily_sum(self):
        """跨月：11-30 和 12-01 两个自然日，按站点时区切；各 24 × 10。"""
        t0, t1 = bj(2026, 11, 30), bj(2026, 12, 2)
        c = self.calc(meter(1, "m1", cap_kw=20), counter(t0 - H, 49, 10), t0=t0, t1=t1)
        days = E.day_buckets(t0, t1, SH)
        per = [sum(v for b, v in c.kwh.items() if b in E.hour_set(a, z)) for a, z in days]
        self.assertEqual([round(x, 6) for x in per], [240, 240])

    def test_timezone_boundary(self):
        """北京时间 0 点 = UTC 16 点：UTC 16 点前的电量算前一天。"""
        t0 = bj(2026, 12, 9)
        e = counter(t0 - 2 * H, 4, 10, jumps={1: 5})   # UTC 15 点那格（北京 23 点，属于 12-08）多 5 kWh
        c = self.calc(meter(1, "m1", cap_kw=20), e, t0=t0, t1=t0 + 2 * H)
        self.assertAlmostEqual(sum(c.kwh.values()), 20)
        c8 = self.calc(meter(1, "m1", cap_kw=20), e, t0=t0 - H, t1=t0)
        self.assertAlmostEqual(sum(c8.kwh.values()), 15)


class SummaryTest(unittest.TestCase):
    t0, t1, now = bj(2026, 12, 9), bj(2026, 12, 10), bj(2026, 12, 11)

    def run_calc(self, meters, rows):
        sl = E.slots(self.t0, self.t1, self.now, SH)
        return {m.id: E.meter_calc(m, rows.get(m.id, {}), {}, sl, self.now) for m in meters}

    def test_multiple_totals_summed(self):
        ms = [meter(1, "t1", is_total=True, cap_kw=100), meter(2, "t2", is_total=True, cap_kw=100),
              meter(3, "s1", category="hvac", cap_kw=100)]
        rows = {1: counter(self.t0 - H, 25, 30), 2: counter(self.t0 - H, 25, 20), 3: counter(self.t0 - H, 25, 40)}
        s = E.station_summary(ms, self.run_calc(ms, rows))
        self.assertEqual((s["total"]["kwh"], s["total"]["meters"], s["total"]["source"]), (1200.0, 2, "total_meters"))
        self.assertEqual((s["classified"]["kwh"], s["unclassified"]["kwh"], s["no_total"]), (960.0, 240.0, False))

    def test_no_total(self):
        ms = [meter(3, "s1", category="hvac", cap_kw=100), meter(4, "s2", cap_kw=100)]
        rows = {3: counter(self.t0 - H, 25, 10), 4: counter(self.t0 - H, 25, 5)}
        s = E.station_summary(ms, self.run_calc(ms, rows))
        self.assertEqual((s["total"]["kwh"], s["total"]["source"], s["classified"]["kwh"]), (360.0, "all_meters", 240.0))
        self.assertIsNone(s["unclassified"])
        self.assertEqual((s["no_total"], s["no_total_message"]), (True, E.NO_TOTAL_MSG))

    def test_negative_unclassified_and_tolerance(self):
        """容差 max(2 %, 1 kWh)：总表 1000、分表 1015 → 显示 0 不提示；分表 1030 → 不给数、over_total。"""
        with mock.patch.dict(os.environ, {E.TOL_PCT_ENV: "", E.TOL_MIN_ENV: ""}):
            t = E.Agg(kwh=1000.0)
            self.assertEqual(E.unclassified(t, E.Agg(kwh=1015.0))["kwh"], 0.0)
            self.assertFalse(E.unclassified(t, E.Agg(kwh=1015.0))["over_total"])
            u = E.unclassified(t, E.Agg(kwh=1030.0))
            self.assertEqual((u["kwh"], u["over_total"], u["message"]), (None, True, E.OVER_TOTAL_MSG))
            self.assertTrue(E.unclassified(E.Agg(kwh=10.0), E.Agg(kwh=11.5))["over_total"])     # 小总表按 1 kWh 下限
            self.assertFalse(E.unclassified(E.Agg(kwh=10.0), E.Agg(kwh=10.9))["over_total"])

    def test_incomplete_propagates(self):
        ms = [meter(1, "t1", is_total=True, cap_kw=100), meter(3, "s1", category="hvac", cap_kw=100)]
        rows = {1: counter(self.t0 - H, 25, 30, skip=(3,)), 3: counter(self.t0 - H, 25, 10)}
        s = E.station_summary(ms, self.run_calc(ms, rows))
        self.assertTrue(s["total"]["incomplete"])
        self.assertAlmostEqual(s["total"]["coverage"], 23 / 24, places=4)
        self.assertFalse(s["classified"]["incomplete"])
        self.assertTrue(s["unclassified"]["incomplete"])


if __name__ == "__main__":
    unittest.main()
