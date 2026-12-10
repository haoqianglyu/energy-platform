"""数据库集成测试（审查 E11 / E13 / E14 + 历史曲线聚合 + 实时质量）。需要一个可写的 TimescaleDB 测试库：

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_db_monitor

没设 TEST_DB_DSN 时跳过。scripts/test-db.sh 在服务器上建临时库 newco_test（10/30/40–95 初始化脚本）、跑完删除。
测试只在站 st-demo-01 下新建 tst-* 设备，时间放在 2026-01-01，不碰其他数据。
"""
import os
import unittest
from datetime import datetime, timedelta, timezone

DSN = os.environ.get("TEST_DB_DSN")
T0 = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)


def _series_rows_hourly(c, pt, t0, t1):
    """按小时判的那条路（出图格 1 小时）"""
    from newco.api import _series_rows
    return _series_rows(c, pt, t0, t1, 3600)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class DbMonitorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.c = psycopg.connect(DSN, autocommit=True)
        c = cls.c
        cls.sid = c.execute("SELECT id FROM station WHERE code = 'st-demo-01'").fetchone()[0]
        c.execute("DELETE FROM telemetry WHERE point_id IN (SELECT p.id FROM point p JOIN device d ON d.id = p.device_id "
                  "WHERE d.code LIKE 'tst-%%')")
        c.execute("DELETE FROM point WHERE device_id IN (SELECT id FROM device WHERE code LIKE 'tst-%%')")
        c.execute("DELETE FROM device WHERE code LIKE 'tst-%%'")
        cls.pid = {}
        for code, kind, rated in [("tst-c1", "compressor", '{"rated_kw": 75, "drive": "fixed", "fad_m3min": 13}'),
                                  ("tst-c2", "compressor", '{"rated_kw": 75, "drive": "fixed", "fad_m3min": 13}')]:
            c.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, rated) VALUES ('t-demo', %s, %s, %s, %s, %s)",
                      (cls.sid, code, code, kind, rated))
        for i in (1, 2):
            did = c.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, measures_device_id) "
                            "SELECT 't-demo', %s, %s, %s, 'meter', id FROM device WHERE code = %s AND station_id = %s RETURNING id",
                            (cls.sid, f"tst-m{i}", f"tst-m{i}", f"tst-c{i}", cls.sid)).fetchone()[0]
            for key, iv in (("p_total", 5), ("energy_imp_kwh", 60)):
                cls.pid[(i, key)] = c.execute(
                    "INSERT INTO point (tenant_id, device_id, key, unit, expected_interval_s) VALUES ('t-demo', %s, %s, %s, %s) "
                    "RETURNING id", (did, key, "kW" if key == "p_total" else "kWh", iv)).fetchone()[0]

    @classmethod
    def tearDownClass(cls):
        cls.c.close()

    def put(self, pid, rows, quality="GOOD"):
        with self.c.cursor().copy("COPY telemetry (time, tenant_id, point_id, value, quality, time_quality) FROM STDIN") as cp:
            for t, v in rows:
                cp.write_row((t, "t-demo", pid, v, quality, "SYNCED"))

    def machine(self, i):
        return {"code": f"tst-c{i}", "rated": {"rated_kw": 75, "drive": "fixed", "fad_m3min": 13},
                "p_pid": self.pid[(i, "p_total")], "iv": 5}

    def test_e11_time_weighted_5s(self):
        from newco.diag_task import machine_window
        # 1 h，5 s 一条，60 kW（加载）：以前按条数计 = 720 s / 0.0167 kWh
        t = T0
        self.put(self.pid[(1, "p_total")], [(t + timedelta(seconds=5 * k), 60.0) for k in range(720)])
        a = machine_window(self.c, self.machine(1), t, t + timedelta(hours=1), {"state": {"load_ratio": 0.6, "stop_ratio": 0.05}})
        self.assertAlmostEqual(a.good_s, 3600, delta=1)
        self.assertAlmostEqual(a.load_s, 3600, delta=1)
        self.assertAlmostEqual(a.kwh, 60.0, delta=0.1)

    def test_e11_gap_not_extrapolated(self):
        from newco.diag_task import machine_window
        t = T0 + timedelta(hours=2)
        self.put(self.pid[(2, "p_total")], [(t + timedelta(seconds=5 * k), 30.0) for k in range(360)])   # 只有前 30 min
        a = machine_window(self.c, self.machine(2), t, t + timedelta(hours=1), {"state": {"load_ratio": 0.6, "stop_ratio": 0.05}})
        self.assertAlmostEqual(a.good_s, 1800 + 10, delta=1)     # 最后一条最多算 cap = max(15, 3×5) 秒
        self.assertAlmostEqual(a.unload_s, a.good_s, delta=0.1)   # 30 kW < 60% × 75 → 卸载

    def test_e13_energy_hourly_and_missing_meter(self):
        """电量（P1-15 口径，newco/energy.py）：小时聚合末值相邻相减。75 kW 机 60 s 一读、每次 1.25 kWh，每小时 75 kWh；
        第 2 小时中间回退（换表 / 清零）→ 这一小时不计、算一次分段；物理上不可能的跳变（1 h 多出 500 kWh）也不计；
        另一块表整段没数 → 一个小时都没有，调用方不得当成全站。"""
        from newco import energy as E
        t = T0 + timedelta(hours=4)
        vals, e = [], 1000.0
        for k in range(4 * 60):
            vals.append((t + timedelta(seconds=60 * k), e))
            e += 1.25
            if k == 90:
                e -= 900          # 第 2 小时（k 60–119）里回退
            if k == 170:
                e += 500          # 第 3 小时里跳变
        self.put(self.pid[(1, "energy_imp_kwh")], vals)
        self.c.execute("CALL refresh_continuous_aggregate('telemetry_1h', %s, %s)", (t - timedelta(hours=2), t + timedelta(hours=6)))
        m1 = E.Meter(id=1, code="tst-m1", name="tst-m1", cap_kw=75, e_pid=self.pid[(1, "energy_imp_kwh")])
        m2 = E.Meter(id=2, code="tst-m2", name="tst-m2", cap_kw=75, e_pid=self.pid[(2, "energy_imp_kwh")])
        r = E.compute(self.c, [m1, m2], t + timedelta(hours=1), t + timedelta(hours=4), t + timedelta(days=1), timezone.utc)
        self.assertEqual(r[1].jumps, 2)
        self.assertAlmostEqual(sum(r[1].kwh.values()), 75.0, delta=0.01)    # 只有第 4 小时
        self.assertEqual(len(r[1].present), 3)
        self.assertEqual((len(r[2].present), len(r[2].expected)), (0, 3))

    def test_e14_virtual_total_missing_meter(self):
        from newco.api import _series_rows
        t = T0 + timedelta(hours=8)
        self.put(self.pid[(1, "p_total")], [(t + timedelta(seconds=k), 50.0) for k in range(10)])
        self.put(self.pid[(2, "p_total")], [(t + timedelta(seconds=k), 20.0) for k in range(5)])   # 后 5 s 缺表
        pt = {"ids": [self.pid[(1, "p_total")], self.pid[(2, "p_total")]], "unit": "kW"}
        rows = _series_rows(self.c, pt, t, t + timedelta(seconds=10), 0)
        self.assertEqual([r[1] for r in rows[:5]], [70.0] * 5)
        self.assertEqual([r[1] for r in rows[5:]], [None] * 5)   # 缺表：不画「总功率下降」

    def test_history_aggregate_from_cagg(self):
        from newco.api import _series_rows
        t = T0 + timedelta(days=2)
        pid = self.pid[(1, "p_total")]
        self.put(pid, [(t + timedelta(seconds=10 * k), 40.0 + (k % 2) * 10) for k in range(6 * 60 * 3)])   # 3 h
        self.c.execute("CALL refresh_continuous_aggregate('telemetry_1m', %s, %s)", (t, t + timedelta(hours=4)))
        rows = _series_rows(self.c, {"ids": [pid], "unit": "kW"}, t, t + timedelta(hours=3), 900)
        self.assertEqual(len(rows), 12)
        self.assertAlmostEqual(rows[0][1], 45.0, delta=0.01)
        self.assertEqual((rows[0][2], rows[0][3]), (40.0, 50.0))

    def test_history_aggregate_sum_multi_meter(self):
        """全站总功率（多块电表）走聚合表：1m / 1h / 1d 三张都要能求和；缺一块表的格子不出数（P1-06 回归：
        以前 n > 1 且 bucket > 0 时 UnboundLocalError，历史曲线查 2 小时以上就 500）。"""
        from newco.api import _series_rows
        t = T0 + timedelta(days=5)
        a, b = self.pid[(1, "p_total")], self.pid[(2, "p_total")]
        self.put(a, [(t + timedelta(seconds=10 * k), 50.0) for k in range(6 * 60 * 3)])   # 3 h
        self.put(b, [(t + timedelta(seconds=10 * k), 20.0) for k in range(6 * 60 * 2)])   # 只有前 2 h，第 3 小时缺表
        for v in ("telemetry_1m", "telemetry_1h", "telemetry_1d"):
            self.c.execute(f"CALL refresh_continuous_aggregate('{v}', %s, %s)", (t - timedelta(days=1), t + timedelta(days=2)))
        pt = {"ids": [a, b], "unit": "kW"}
        rows = _series_rows(self.c, pt, t, t + timedelta(hours=3), 900)                    # 查 telemetry_1m
        self.assertEqual(len(rows), 12)
        self.assertEqual([round(r[1], 3) for r in rows[:8]], [70.0] * 8)
        self.assertEqual([r[1] for r in rows[8:]], [None] * 4)                             # 缺表：不画成「总功率掉到 50」
        self.assertEqual([r[4] for r in rows[:8]], [900.0] * 8)                            # 有效时长 = 两块表都有数的分钟数 × 60
        self.assertEqual([r[4] for r in rows[8:]], [0.0] * 4)
        rows = _series_rows(self.c, pt, t, t + timedelta(hours=3), 3600)                   # 小时格：按小时判（两块表前 2 h 都满）
        self.assertEqual([None if r[1] is None else round(r[1], 3) for r in rows], [70.0, 70.0, None])
        self.assertEqual([r[4] for r in rows], [3600.0, 3600.0, 0.0])
        # 1d：按小时判，两块表都完整的小时（前 2 h）才算，天值 = 这两小时的均值，有效时长 = 2 h（以前是两块表日均值直接相加）
        rows = _series_rows(self.c, pt, t, t + timedelta(days=1), 86400)
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0][1], 70.0, delta=0.01)
        self.assertEqual(rows[0][4], 7200.0)

    def test_history_multi_meter_no_stitching(self):
        """严格口径（决策记录 2026-12-09）：A 表只有前半小时、B 表只有后半小时，不能拼成一格「完整」的小时 / 天。
        对照：两块表整小时都有数的那一小时照常求和。"""
        from newco.api import _series_rows
        t = T0 + timedelta(days=7)
        a, b = self.pid[(1, "p_total")], self.pid[(2, "p_total")]
        self.put(a, [(t + timedelta(seconds=10 * k), 50.0) for k in range(6 * 60)])          # 第 1 小时整小时
        self.put(b, [(t + timedelta(seconds=10 * k), 20.0) for k in range(6 * 60)])
        h2 = t + timedelta(hours=1)
        self.put(a, [(h2 + timedelta(seconds=10 * k), 50.0) for k in range(6 * 30)])          # 第 2 小时：A 前半、B 后半
        self.put(b, [(h2 + timedelta(minutes=30, seconds=10 * k), 20.0) for k in range(6 * 30)])
        for v in ("telemetry_1m", "telemetry_1h", "telemetry_1d"):
            self.c.execute(f"CALL refresh_continuous_aggregate('{v}', %s, %s)", (t - timedelta(days=1), t + timedelta(days=2)))
        pt = {"ids": [a, b], "unit": "kW"}
        rows = _series_rows(self.c, pt, t, t + timedelta(hours=2), 3600)
        self.assertEqual([None if r[1] is None else round(r[1], 3) for r in rows], [70.0, None])
        self.assertEqual([r[4] for r in rows], [3600.0, 0.0])
        rows = _series_rows(self.c, pt, t, t + timedelta(days=1), 86400)
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0][1], 70.0, delta=0.01)
        self.assertEqual(rows[0][4], 3600.0)                                                # 只有第 1 小时算数

    def hourly(self, t, plan):
        """plan：[(A 这小时的样本数, B 这小时的样本数, 采样间隔秒)]，从 t 起逐小时写；样本数 0 = 这小时没数"""
        a, b = self.pid[(1, "p_total")], self.pid[(2, "p_total")]
        for h, (na, nb, step) in enumerate(plan):
            base = t + timedelta(hours=h)
            self.put(a, [(base + timedelta(seconds=step * k), 50.0) for k in range(na)])
            self.put(b, [(base + timedelta(seconds=step * k), 20.0) for k in range(nb)])
        for v in ("telemetry_1h", "telemetry_1d"):
            self.c.execute(f"CALL refresh_continuous_aggregate('{v}', %s, %s)", (t - timedelta(days=1), t + timedelta(days=3)))
        return {"ids": [a, b], "unit": "kW"}

    def complete_hours(self, pt, t, hours):
        rows = _series_rows_hourly(self.c, pt, t, t + timedelta(hours=hours))
        return [r[1] is not None for r in rows]

    def test_history_multi_meter_hour_threshold(self):
        """按小时判的门槛：每块表达到「满小时样本数」的 90% 才算完整（恰好 90% 算），B 表 95% 算、89% 不算、80% 不算。
        「满小时样本数」取前后 3 小时内的最大值，不看配置的采集周期（这里配置是 5 s，实际 10 s 一条）。"""
        t = T0 + timedelta(days=9)
        pt = self.hourly(t, [(360, 360, 10), (360, 342, 10), (360, 324, 10), (360, 320, 10), (360, 288, 10), (360, 360, 10)])
        self.assertEqual(self.complete_hours(pt, t, 6), [True, True, True, False, False, True])

    def test_history_multi_meter_rate_change(self):
        """采样周期中途变了（演示站：先 10 秒一条的预灌，后 1 秒一条的实时）：只在切换处前后 3 小时内判空，两段各自照常算。
        如果「满小时样本数」取整个窗口的最大值，前面 10 秒一条的那 12 小时会全部判空（只有 10%）。"""
        t = T0 + timedelta(days=12)
        pt = self.hourly(t, [(360, 360, 10)] * 12 + [(3600, 3600, 1)] * 12)
        ok = self.complete_hours(pt, t, 24)
        self.assertEqual(ok[:9], [True] * 9)                     # 离切换处 3 小时以外的预灌小时照常算
        self.assertEqual(ok[9:12], [False] * 3)                  # 切换前 3 小时：邻近有 1 秒一条的小时，判空
        self.assertEqual(ok[12:], [True] * 12)

    def test_history_multi_meter_neighbor_outside_range(self):
        """「满小时样本数」也看查询区间外的邻近小时：10:00 两表各满（360），11:00 各只有一半（180）。
        只查 [11:00, 12:00)：11:00 仍判空（参考值 360 来自区间外的 10:00），不会因为区间切掉了 10:00 就以 180 为满而判完整。"""
        t = T0 + timedelta(days=18)
        pt = self.hourly(t, [(360, 360, 10), (180, 180, 10)])
        rows = _series_rows_hourly(self.c, pt, t + timedelta(hours=1), t + timedelta(hours=2))
        self.assertEqual([r[1] for r in rows], [None])
        rows = _series_rows_hourly(self.c, pt, t, t + timedelta(hours=1))    # 只查 10:00：右边是更少的小时，照常算
        self.assertEqual([round(r[1], 3) for r in rows], [70.0])

    def test_history_multi_meter_neighbor_outside_range_right(self):
        """右边界同理：10:00 两表各只有一半（180），11:00 各满（360）。只查 [10:00, 11:00)：10:00 判空，
        参考值 360 来自区间右边的 11:00（没有向右多取的话会以自己的 180 为满而判完整）。"""
        t = T0 + timedelta(days=24)
        pt = self.hourly(t, [(180, 180, 10), (360, 360, 10)])
        rows = _series_rows_hourly(self.c, pt, t, t + timedelta(hours=1))
        self.assertEqual([r[1] for r in rows], [None])

    def test_history_multi_meter_neighbor_by_time_not_rows(self):
        """「前后 3 小时」按时间取，不按行数取：00:00 两表 1 秒一条（3600），中间断 10 小时没数，11:00 各 10 秒一条（360）。
        11:00 的邻域里只有它自己，判完整；按行数取（前 3 行）会把 10 小时前的 3600 拉进来而判空。"""
        t = T0 + timedelta(days=27)
        pt = self.hourly(t, [(3600, 3600, 1)] + [(0, 0, 10)] * 10 + [(360, 360, 10)])
        rows = _series_rows_hourly(self.c, pt, t, t + timedelta(hours=12))    # 区间含断档两侧：按行数取会把 00:00 拉进 11:00 的邻域
        self.assertEqual([round(r[1], 3) for r in rows], [70.0, 70.0])

    def test_history_multi_meter_unfinished_hour_not_output(self):
        """还没结束的小时（含整点后 10 分钟内刚结束的那小时）不输出：分界前 3 个满小时照常 70，分界那小时样本还少，不出行
        （以前它判空、在曲线右端画「无数据」）。用真实的「现在」：分界 = (now − 10 分钟) 取整点，这几小时都不在将来。"""
        from newco.api import _site_hour_cut
        from newco.api import _series_rows
        now = datetime.now(timezone.utc)
        cut = _site_hour_cut({"ids": [1, 2]}, now - timedelta(days=1), 3600, now)
        t = cut - timedelta(hours=3)
        pt = self.hourly(t, [(360, 360, 10)] * 3 + [(12, 12, 10)])
        rows = _series_rows(self.c, pt, t, cut + timedelta(hours=2), 3600, now)   # 同一个「现在」，不会跨过 :10 差一小时
        self.assertEqual([(r[0], round(r[1], 3)) for r in rows],
                         [(int((t + timedelta(hours=h)).timestamp() * 1000), 70.0) for h in range(3)])

    def test_history_multi_meter_unfinished_hour_not_in_day(self):
        """日格：还没结束的小时不进当天的均值和有效秒数（kwh 按有效秒数算）。分界前 3 小时和分界那小时每块表都是 12 个样本
        （样本数一样，分界那小时本身也过得了 90% 门槛，只有截断能把它挡在外面），分界那小时 A 表值不同（500）：
        日格的值仍是 70、有效秒数 = 该日里分界前的小时数 × 3600。"""
        from newco.api import _series_rows, _site_hour_cut
        now = datetime.now(timezone.utc)
        cut = _site_hour_cut({"ids": [1, 2]}, now - timedelta(days=400), 86400, now)
        t = cut - timedelta(hours=3)
        pt = self.hourly(t, [(12, 12, 10)] * 3)
        a = self.pid[(1, "p_total")]
        self.put(a, [(cut + timedelta(seconds=10 * k), 500.0) for k in range(12)])
        self.put(self.pid[(2, "p_total")], [(cut + timedelta(seconds=10 * k), 20.0) for k in range(12)])
        for v in ("telemetry_1h", "telemetry_1d"):
            self.c.execute(f"CALL refresh_continuous_aggregate('{v}', %s, %s)", (t - timedelta(days=1), t + timedelta(days=3)))
        rows = _series_rows(self.c, pt, t, cut + timedelta(hours=2), 86400, now)
        want = {}
        for h in range(3):
            day = (t + timedelta(hours=h)).replace(hour=0)
            want[int(day.timestamp() * 1000)] = want.get(int(day.timestamp() * 1000), 0) + 3600
        self.assertEqual([(r[0], round(r[1], 3), r[4]) for r in rows], [(k, 70.0, float(v)) for k, v in sorted(want.items())])

    def test_history_multi_meter_bad_quality_whole_neighborhood(self):
        """B 表前后 3 小时都只有坏质量样本（满小时样本数 = 0）：仍不算完整，不能只剩 A 表的数冒充总功率。
        这是 n_good > 0 那一条在守的情形（没有它，0 ≥ 0.9 × 0 成立）。"""
        t = T0 + timedelta(days=21)
        a, b = self.pid[(1, "p_total")], self.pid[(2, "p_total")]
        for h in range(8):
            base = t + timedelta(hours=h)
            self.put(a, [(base + timedelta(seconds=10 * k), 50.0) for k in range(360)])
            self.put(b, [(base + timedelta(seconds=10 * k), 20.0) for k in range(360)], quality="BAD")
        for v in ("telemetry_1h", "telemetry_1d"):
            self.c.execute(f"CALL refresh_continuous_aggregate('{v}', %s, %s)", (t - timedelta(days=1), t + timedelta(days=2)))
        rows = _series_rows_hourly(self.c, {"ids": [a, b], "unit": "kW"}, t, t + timedelta(hours=8))
        self.assertEqual([r[1] for r in rows], [None] * 8)

    def test_history_multi_meter_bad_quality_only(self):
        """一块表这一小时只有坏质量样本（n_good = 0）：不算完整，不能只剩另一块表的数冒充总功率（E14 同类）"""
        t = T0 + timedelta(days=15)
        a, b = self.pid[(1, "p_total")], self.pid[(2, "p_total")]
        for h in range(3):
            base = t + timedelta(hours=h)
            self.put(a, [(base + timedelta(seconds=10 * k), 50.0) for k in range(360)])
            self.put(b, [(base + timedelta(seconds=10 * k), 20.0) for k in range(360)], quality="GOOD" if h != 1 else "BAD")
        for v in ("telemetry_1h", "telemetry_1d"):
            self.c.execute(f"CALL refresh_continuous_aggregate('{v}', %s, %s)", (t - timedelta(days=1), t + timedelta(days=2)))
        rows = _series_rows_hourly(self.c, {"ids": [a, b], "unit": "kW"}, t, t + timedelta(hours=3))
        self.assertEqual([None if r[1] is None else round(r[1], 3) for r in rows], [70.0, None, 70.0])

    def test_history_long_range_from_1h_1d(self):
        """> 10 天查 telemetry_1h、> 180 天查 telemetry_1d（99i）；first_v / last_v 给电量计数器算 last − first。"""
        from newco.api import _series_rows
        t = T0 + timedelta(days=3)
        pid = self.pid[(1, "p_total")]
        self.put(pid, [(t + timedelta(seconds=60 * k), 10.0 + k) for k in range(120)])   # 2 h，每分钟 1 点
        for v in ("telemetry_1h", "telemetry_1d"):
            self.c.execute(f"CALL refresh_continuous_aggregate('{v}', %s, %s)", (t - timedelta(days=1), t + timedelta(days=2)))
        rows = _series_rows(self.c, {"ids": [pid], "unit": "kW"}, t, t + timedelta(hours=2), 3600)
        self.assertEqual(len(rows), 2)
        self.assertAlmostEqual(rows[0][1], 10.0 + 29.5, delta=0.01)
        self.assertEqual(rows[0][4], 3600)
        rows = _series_rows(self.c, {"ids": [pid], "unit": "kW"}, t, t + timedelta(days=1), 86400)
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0][1], 10.0 + 59.5, delta=0.01)
        f, l = self.c.execute("SELECT first_v, last_v FROM telemetry_1h WHERE point_id = %s AND bucket = %s", (pid, t)).fetchone()
        self.assertEqual((f, l), (10.0, 69.0))


if __name__ == "__main__":
    unittest.main()
