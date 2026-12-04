"""数据监控纯函数：质量判定、越限、粒度、缺数断开、统计、告警曲线映射。"""
import unittest

from newco import monitor as M


class QualityTest(unittest.TestCase):
    def q(self, **kw):
        base = dict(status="active", quality="GOOD", age_s=1, good_age_s=1, expected_interval_s=1, gateway_online=True)
        base.update(kw)
        return M.classify(**base)["q"]

    def test_ok_stale_offline_thresholds(self):
        self.assertEqual(self.q(), "ok")
        self.assertEqual(self.q(age_s=14, good_age_s=14), "ok")       # max(15, 3×1)
        self.assertEqual(self.q(age_s=16, good_age_s=16), "stale")
        self.assertEqual(self.q(age_s=61, good_age_s=61), "offline")  # max(60, 3×1) = 告警阈值
        # 60 s 周期的电能：超时 180 s，断线 180 s
        self.assertEqual(self.q(age_s=100, good_age_s=100, expected_interval_s=60), "ok")
        self.assertEqual(self.q(age_s=200, good_age_s=200, expected_interval_s=60), "offline")

    def test_gateway_and_bad_quality(self):
        self.assertEqual(self.q(gateway_online=False), "offline")
        r = M.classify(status="active", quality="BAD_OPEN", age_s=1, good_age_s=40, expected_interval_s=1, gateway_online=True)
        self.assertEqual((r["q"], r["reason"]), ("offline", "传感器断线（< 3.8 mA）"))
        self.assertEqual(self.q(status="pending"), "pending")
        self.assertEqual(self.q(age_s=None, good_age_s=None), "offline")

    def test_bad_comm_grace_three_cycles(self):
        """偶发 BAD_COMM（实验台电表丢帧）：最近 3 个周期里有过有效值 → 不判通讯失败（容忍连续 1–2 次）；连续 3 次 → 判。"""
        def cl(**kw):
            base = dict(status="active", quality="BAD_COMM", expected_interval_s=1, gateway_online=True)
            base.update(kw)
            return M.classify(**base)
        self.assertEqual(cl(age_s=0.5, good_age_s=1.5)["q"], "ok")          # 连续 1 次
        self.assertEqual(cl(age_s=0.5, good_age_s=2.5)["q"], "ok")          # 连续 2 次
        self.assertEqual(cl(age_s=0.5, good_age_s=2.495)["q"], "ok")        # 时间戳抖动
        for gap in (2.995, 3.0, 3.004):                                      # 连续 3 次（含毫秒抖动）：判
            r = cl(age_s=0.5, good_age_s=0.5 + gap)
            self.assertEqual((r["q"], r["reason"]), ("offline", "通讯失败"), gap)
        self.assertEqual(cl(age_s=5, good_age_s=6)["q"], "ok")              # 入库 / 刷新延迟不影响：按两条的时间差算
        self.assertEqual(cl(age_s=1, good_age_s=None)["q"], "offline")      # 从没有过有效值
        # 60 s 周期的电能：容错 < 150 s（无数据阈值 180 s 之内，这两条真的钉住容错逻辑）
        self.assertEqual(cl(age_s=1, good_age_s=120, expected_interval_s=60)["q"], "ok")
        self.assertEqual(cl(age_s=1, good_age_s=170, expected_interval_s=60)["q"], "offline")
        self.assertEqual(cl(age_s=0.5, good_age_s=1.5, expected_interval_s=None)["q"], "ok")   # 没配周期按 1 s
        # 容错期内照常判超时：有效值本身已经旧了
        self.assertEqual(cl(age_s=14, good_age_s=16)["q"], "stale")
        # 只对 BAD_COMM：传感器断线 / 超量程 / 配置错照旧立即显示
        for q in ("BAD_OPEN", "BAD_OVER", "BAD_CONFIG", "BAD"):
            self.assertEqual(cl(quality=q, age_s=0.5, good_age_s=1.5)["q"], "offline", q)
        self.assertEqual(cl(gateway_online=False, age_s=0.5, good_age_s=1.5)["q"], "offline")   # 网关离线优先

    def test_bad_comm_with_collector_backoff(self):
        """设备真断开：网关连续失败 FAIL_BACKOFF_N 次后降频到 BACKOFF_S，后面的 BAD_COMM 不再每拍上报。
        容错窗口必须在降频前收口，否则降频期间页面一直显示「正常」（Opus 第 1 轮必须修 1）。"""
        from newco import collector as C
        n = C.FAIL_BACKOFF_N
        self.assertLessEqual(M.BAD_COMM_GRACE_CYCLES, n)
        for now in (n, 5, 10, 20, 29):   # 第 n 次失败之后的任何时刻（降频到 BACKOFF_S 的下一次读之前）
            r = M.classify(status="active", quality="BAD_COMM", age_s=now - n, good_age_s=now,
                           expected_interval_s=1, gateway_online=True)
            self.assertEqual((r["q"], r["reason"]), ("offline", "通讯失败"), now)

    def test_limits(self):
        cfg = {"defaults": {"u": {"low": 198, "high": 242}}, "derived": {"pressure_high_margin_mpa": 0.05, "power_high_ratio": 1.15},
               "stations": {"st-x": {"meter-1:u": None}}}
        rules = {"pressure_low": {"min_mpa": 0.5}}
        lim = M.limits_for("p_tank", {"code": "ai", "max_unload_mpa": 0.75}, "st-a", cfg, rules)
        self.assertEqual(lim, {"low": 0.5, "high": 0.8})
        self.assertEqual(M.check_limit(0.81, lim), "high")
        self.assertEqual(M.check_limit(0.49, lim), "low")
        self.assertIsNone(M.check_limit(0.7, lim))
        self.assertEqual(M.limits_for("p_total", {"code": "m", "measures_rated_kw": 37}, "st-a", cfg, rules), {"high": 42.55})
        self.assertIsNone(M.limits_for("u", {"code": "meter-1"}, "st-x", cfg, rules))
        self.assertIsNone(M.limits_for("pf_total", {"code": "m"}, "st-a", cfg, rules))


class HistoryTest(unittest.TestCase):
    def test_bucket(self):
        self.assertEqual(M.pick_bucket(3600), 0)
        self.assertEqual(M.pick_bucket(86400), 60)
        self.assertEqual(M.pick_bucket(7 * 86400), 900)
        self.assertEqual(M.pick_bucket(30 * 86400), 3600)
        self.assertEqual(M.pick_bucket(180 * 86400), 3600)
        self.assertEqual(M.pick_bucket(365 * 86400), 86400)
        self.assertEqual(M.coarsen_bucket(60, 300), 300)     # 手机 24 h
        self.assertEqual(M.coarsen_bucket(900, 300), 900)    # 只变粗
        self.assertEqual(M.coarsen_bucket(60, 7), 60)        # 白名单外忽略
        self.assertEqual(M.coarsen_bucket(60, None), 60)

    def test_gaps(self):
        rows = [[0, 1.0], [1000, 1.0], [60000, 2.0], [61000, 2.0]]
        out, gaps = M.with_gaps(rows, 15000, t0_ms=0, t1_ms=120000)
        self.assertEqual(out[2], [1001, None])          # 断点：前端不连线
        self.assertEqual(gaps, [[1000, 60000], [61000, 120000]])
        out, gaps = M.with_gaps([], 15000, t0_ms=0, t1_ms=1000000)
        self.assertEqual((out, gaps), ([], [[0, 1000000]]))

    def test_stats_energy(self):
        rows = [[0, 10.0, 8.0, 12.0], [60000, 20.0, 18.0, 22.0], [120000, None, None, None]]
        s = M.series_stats(rows, "kW", 60)
        self.assertEqual((s["min"], s["max"], s["avg"]), (8.0, 22.0, 15.0))
        self.assertAlmostEqual(s["kwh"], 0.5)           # (10 + 20) kW × 1 min
        raw = M.series_stats([[0, 36.0], [1000, 36.0], [600000, 36.0]], "kW", 0)
        self.assertAlmostEqual(raw["kwh"], 36 * 16 / 3600)   # 间隔 > 15 s 的段不外推


class AlarmPointsTest(unittest.TestCase):
    def test_mapping(self):
        ctx = {"machines": {"c2": "meter-c2"}, "outlet": "ai8-01:p_outlet", "pressure": "ai8-01:p_tank",
               "devices": {"meter-c3": ["i_a", "p_total"], "em300-1": ["rssi_dbm", "temp_c"]}}
        self.assertEqual(M.alarm_points("cycles_high", "c2", ctx), ["meter-c2:p_total"])
        self.assertEqual(M.alarm_points("pressure_low", "", ctx), ["ai8-01:p_outlet"])
        self.assertEqual(M.alarm_points("point_stale", "meter-c3", ctx), ["meter-c3:p_total"])
        self.assertEqual(M.alarm_points("lora_offline", "em300-1", ctx), ["em300-1:temp_c"])
        self.assertEqual(M.alarm_points("sensor_open", "ai8-lab:p_tank", ctx), ["ai8-lab:p_tank"])
        self.assertEqual(M.alarm_points("gateway_offline", "gw-1", ctx), ["site:p_total"])


if __name__ == "__main__":
    unittest.main()


class FakeConn:
    """apply_alarms 用：记录 SQL；查「最近恢复的同一告警」时返回 self.prev。"""
    def __init__(self, prev=None):
        self.sql, self.prev = [], prev

    def execute(self, sql, params=None):
        self.sql.append(sql.split()[0])
        prev = self.prev if sql.startswith("SELECT id FROM alarm") else None

        class R:
            def fetchone(_s):
                return prev
        return R()


class AlarmDebounceTest(unittest.TestCase):
    def setUp(self):
        from newco import diag, diag_task
        self.diag, self.task = diag, diag_task
        self.rules = {"band_wide": {"severity": "info", "threshold_mpa": 0.08, "clear_below_mpa": 0.07, "min_samples": 1,
                                    "min_duration_s": 300, "clear_after_s": 120}}
        self.ctx = {"id": 1, "tenant": "t"}

    def snap(self, band):
        return {"band_mpa": band, "band_samples": 3600}

    def test_hysteresis(self):
        ev = self.diag.eval_alarms
        self.assertIn(("band_wide", ""), ev(self.snap(0.081), self.rules))
        self.assertNotIn(("band_wide", ""), ev(self.snap(0.075), self.rules))
        # 已开：0.075 仍在恢复阈值 0.07 之上 → 继续成立
        self.assertIn(("band_wide", ""), ev(self.snap(0.075), self.rules, {("band_wide", "")}))
        self.assertNotIn(("band_wide", ""), ev(self.snap(0.069), self.rules, {("band_wide", "")}))

    def test_min_duration_and_clear_after(self):
        active = self.diag.eval_alarms(self.snap(0.09), self.rules)
        lt, ft = {}, {}
        c = FakeConn()
        self.assertEqual(self.task.apply_alarms(c, self.ctx, active, {}, lt, 0, self.rules, ft), [])      # 刚成立
        self.assertEqual(self.task.apply_alarms(c, self.ctx, active, {}, lt, 200, self.rules, ft), [])    # 200 s < 300 s
        self.assertEqual(self.task.apply_alarms(c, self.ctx, {}, {}, lt, 250, self.rules, ft), [])       # 中断 → 重新计时
        self.assertEqual(self.task.apply_alarms(c, self.ctx, active, {}, lt, 260, self.rules, ft), [])
        self.assertEqual(self.task.apply_alarms(c, self.ctx, active, {}, lt, 560, self.rules, ft), ["open band_wide/"])
        open_rows = {("band_wide", ""): 9}
        self.assertEqual(self.task.apply_alarms(c, self.ctx, {}, open_rows, lt, 600, self.rules, ft), [])  # 40 s < 120 s
        self.assertEqual(self.task.apply_alarms(c, self.ctx, {}, open_rows, lt, 690, self.rules, ft), ["clear band_wide/"])

    def test_merge_reopen(self):
        active = self.diag.eval_alarms(self.snap(0.09), {"band_wide": {**self.rules["band_wide"], "min_duration_s": 0}})
        c = FakeConn(prev=(42,))
        acts = self.task.apply_alarms(c, self.ctx, active, {}, {}, 0, {}, {}, merge_window_s=600)
        self.assertEqual(acts, ["reopen band_wide/"])
        self.assertNotIn("INSERT", c.sql)


class BackfillTest(unittest.TestCase):
    """预灌：和实时模拟同一模型、同一点表；1 h 快跑检查测点齐全、取值合理、夜间低用气。"""
    def run_site(self, path, hours=1, start_h=10):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from newco import backfill
        from newco.pointmap import load_site
        site = load_site(path)
        t0 = datetime(2026, 11, 1, start_h, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()
        return list(backfill.gen_station(site, t0, t0 + hours * 3600, 10))

    def test_sim_station(self):
        rows = self.run_site("config/site-sim.yaml")
        keys = {(d, k) for _, d, k, _, _ in rows}
        self.assertIn(("meter-c1", "p_total"), keys)
        self.assertIn(("ai8-01", "p_tank"), keys)
        p = [v for _, d, k, v, _ in rows if k == "p_tank"]
        self.assertTrue(0.5 < sum(p) / len(p) < 0.8)
        kw = [v for _, d, k, v, _ in rows if k == "p_total"]
        self.assertTrue(max(kw) > 30)                       # 白天有机组加载
        ts = sorted({t for t, *_ in rows})
        self.assertAlmostEqual(ts[1] - ts[0], 10, delta=0.6)

    def test_lab_bench(self):
        rows = self.run_site("config/site-lab.yaml")
        keys = {(d, k) for _, d, k, _, _ in rows}
        for want in [("meter-c1", "p_total"), ("ai8-lab", "p_outlet"), ("env-1", "temp_c"), ("em300-1", "temp_c"),
                     ("uc100-1", "rh_pct")]:
            self.assertIn(want, keys)
        kw = [v for _, d, k, v, _ in rows if k == "p_total"]
        self.assertTrue(max(kw) > 0.4 and min(kw) < 0.05)    # 启停：运行 0.55–0.6 kW，停机只有电源 14 W
        em = [t for t, d, k, *_ in rows if d == "em300-1" and k == "temp_c"]
        self.assertTrue(25 <= len(em) <= 31)                 # 120 s 一次（真机 EM300 配置）+ 丢包


class RecordingConn(FakeConn):
    """同 FakeConn，另记完整 SQL 和参数（第 16 段：INSERT 带 prev_alarm_id）。"""
    def __init__(self, prev=None):
        super().__init__(prev)
        self.full = []

    def execute(self, sql, params=None):
        self.full.append((sql, params))
        return super().execute(sql, params)


class AlarmLifecycleSqlTest(unittest.TestCase):
    """第 16 段 apply_alarms 的两条 SQL：重开只看最近一条且排除人工关闭；新建带 prev_alarm_id，module 仍是最后一个参数。"""
    def setUp(self):
        from newco import diag, diag_task
        self.task = diag_task
        rules = {"band_wide": {"severity": "info", "threshold_mpa": 0.08, "clear_below_mpa": 0.07, "min_samples": 1,
                               "min_duration_s": 0, "clear_after_s": 120, "_module": "aircomp"}}
        self.rules = rules
        self.active = diag.eval_alarms({"band_mpa": 0.09, "band_samples": 3600}, rules)
        self.ctx = {"id": 1, "tenant": "t"}

    def test_insert_carries_prev_alarm_id(self):
        c = RecordingConn(prev=None)
        acts = self.task.apply_alarms(c, self.ctx, self.active, {}, {}, 0, self.rules, {}, merge_window_s=600)
        self.assertEqual(acts, ["open band_wide/"])
        self.assertEqual(c.sql, ["SELECT", "INSERT"])
        sql, params = c.full[1]
        self.assertIn("prev_alarm_id", sql)
        self.assertEqual(params[-1], "aircomp")                 # module 仍排最后
        self.assertEqual(params[-5:-1], (1, "band_wide", "", 600))   # 子查询：同站 / 规则 / 对象、合并窗口
        sel = c.full[0][0]
        self.assertTrue(sel.startswith("SELECT id FROM alarm"))
        self.assertIn("close_reason = 'auto_recovered'", sel)
        self.assertIn("FOR UPDATE", sel)

    def test_no_merge_window_skips_select(self):
        c = RecordingConn(prev=(42,))
        self.task.apply_alarms(c, self.ctx, self.active, {}, {}, 0, self.rules, {}, merge_window_s=0)
        self.assertEqual(c.sql, ["INSERT"])                      # merge_window_s = 0：不查可重开的，同上线前
        self.assertEqual(c.full[0][1][-2:], (0, "aircomp"))

    def test_reopen_has_no_insert(self):
        c = RecordingConn(prev=(42,))
        acts = self.task.apply_alarms(c, self.ctx, self.active, {}, {}, 0, self.rules, {}, merge_window_s=600)
        self.assertEqual(acts, ["reopen band_wide/"])
        self.assertEqual(c.sql, ["SELECT", "UPDATE"])
        self.assertEqual(c.full[1][1][-1], 42)


class ArchiveDaysTest(unittest.TestCase):
    def test_env(self):
        from newco.alarm_lifecycle import archive_days
        self.assertEqual(archive_days({}), 7)
        self.assertEqual(archive_days({"ALARM_ARCHIVE_DAYS": ""}), 7)
        self.assertEqual(archive_days({"ALARM_ARCHIVE_DAYS": "0"}), 0)
        self.assertEqual(archive_days({"ALARM_ARCHIVE_DAYS": " 14 "}), 14)
        self.assertEqual(archive_days({"ALARM_ARCHIVE_DAYS": "abc"}), 0)   # 回滚开关写错 → 不归档
        self.assertEqual(archive_days({"ALARM_ARCHIVE_DAYS": "-3"}), 0)
        self.assertEqual(archive_days({"ALARM_ARCHIVE_DAYS": "off"}), 0)

    def test_zero_days_no_sql(self):
        from newco.alarm_lifecycle import archive_expired
        c = RecordingConn()
        self.assertEqual(archive_expired(c, 0), 0)
        self.assertEqual(c.full, [])

    def test_worker_job_wired(self):
        from unittest import mock

        from newco import diag_task as DT
        w = DT.Worker(mock.MagicMock(), stations=[("t", "st-demo-01")])
        w.run_lifecycle()                                        # 固定站点模式不跑
        w.pool.connection.assert_not_called()
        self.assertNotIn(DT.LOCK_LIFECYCLE, (DT.LOCK_DIAG, DT.LOCK_ALARM))
