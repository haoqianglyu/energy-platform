"""历史曲线「全站总功率」多块电表求和（newco/api.py _series_rows）。不连库：用假游标看走了哪条查询、结果怎么整理。

P1-06 回归：聚合分支里单表的 return 曾经少缩进一级，多表（n > 1）且 bucket > 0 时 rows 没赋值就被用到，
UnboundLocalError，接口 500；多表求和那条查询永远走不到。真实聚合结果的断言在 tests/test_db_monitor.py（要库）。
"""
import unittest
from datetime import datetime, timedelta, timezone

from newco import api

# 取最近的整点：_series_rows 对 760 天以前的区间改查小时表，日期写死的话过两年这里的断言会变
T1 = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) - timedelta(days=7)


class FakeCursor:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        return self

    def fetchall(self):
        return self.rows


class SeriesSumTest(unittest.TestCase):
    def rows(self, n, bucket, span, rows):
        c = FakeCursor(rows)
        out = api._series_rows(c, {"ids": list(range(1, n + 1)), "iv": 1}, T1 - span, T1, bucket)
        self.assertEqual(len(c.calls), 1)
        return out, c.calls[0]

    def test_multi_meter_aggregated_does_not_crash(self):
        """出图格 < 1 小时（窗口 ≤ 10 天）按 1 分钟判，查 telemetry_1m"""
        for bucket, span in [(60, timedelta(hours=6)), (900, timedelta(days=5))]:
            with self.subTest(bucket=bucket, span=span):
                out, (sql, params) = self.rows(3, bucket, span, [(1000, 70.0, 2), (2000, None, 0)])
                self.assertIn("FROM telemetry_1m ", sql)
                self.assertIn("point_id = ANY(%(ids)s)", sql)
                self.assertIn("CASE WHEN count(avg) = %(n)s THEN sum(avg) END", sql)   # 缺一块表的格子不出数
                self.assertEqual((params["ids"], params["n"], params["b"]), ([1, 2, 3], 3, bucket))
                # [ms, 平均, 最小, 最大, 有效秒数]：求和后的最小 / 最大没有意义，给 None；有效秒数 = 所有表都有数的分钟数 × 60
                self.assertEqual(out, [[1000, 70.0, None, None, 120.0], [2000, None, None, None, 0.0]])

    def test_multi_meter_by_hour(self):
        """出图格 1 小时 / 1 天（窗口 > 10 天）、或区间早于 1m 保留期（760 天）：按小时判，查 telemetry_1h（不再宽松相加，也不查 1d），
        每块表要达到「满小时样本数」（前后 3 小时内的最大值）的 90%（决策记录 2026-12-09）"""
        old = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) - timedelta(days=800)
        for bucket, t0 in [(3600, T1 - timedelta(days=30)), (3600, T1 - timedelta(days=180)), (86400, T1 - timedelta(days=400)),
                           (900, old)]:
            with self.subTest(bucket=bucket, t0=t0):
                c = FakeCursor([(1000, 70.0, 2), (2000, None, 0)])
                out = api._series_rows(c, {"ids": [1, 2, 3], "iv": 1}, t0, t0 + timedelta(days=30), bucket)
                (sql, params), = c.calls
                self.assertIn("FROM telemetry_1h ", sql)
                self.assertNotIn("telemetry_1d", sql)
                self.assertIn("max(n_good) OVER (PARTITION BY point_id ORDER BY bucket", sql)
                self.assertIn("RANGE BETWEEN make_interval(hours => %(nb)s) PRECEDING AND make_interval(hours => %(nb)s) FOLLOWING", sql)
                self.assertIn("n_good > 0 AND n_good >= %(r)s * full_n", sql)       # 只有坏质量样本的小时不算完整
                self.assertIn("bucket >= %(t0)s - make_interval(hours => %(nb)s)", sql)   # 区间外的邻近小时也参与「满小时」
                self.assertIn("bucket < %(t1)s + make_interval(hours => %(nb)s)", sql)    # 右边同理
                self.assertIn("FROM h WHERE bucket >= %(t0)s AND bucket < %(te)s GROUP BY bucket", sql)
                self.assertEqual(params["te"], t0 + timedelta(days=30))           # 区间早已结束：输出到区间终点
                self.assertEqual((params["n"], params["r"], params["nb"], params["b"]), (3, 0.9, 3, bucket))
                self.assertEqual(out, [[1000, 70.0, None, None, 7200.0], [2000, None, None, None, 0.0]])   # 完整小时数 × 3600

    def test_unfinished_hour_cut(self):
        """多表按小时判时，还没结束的小时（含整点后 10 分钟内刚结束的那小时）不输出：分界 = (now − 10 分钟) 取整点。
        单表、派生、原始值、按分钟判都没有分界（照旧）。"""
        multi, single = {"ids": [1, 2, 3]}, {"ids": [1]}
        h9 = datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)
        for now, cut in [(h9 + timedelta(minutes=5), h9 - timedelta(hours=1)), (h9 + timedelta(minutes=10), h9),
                         (h9 + timedelta(minutes=59), h9), (h9 + timedelta(minutes=9, seconds=59), h9 - timedelta(hours=1))]:
            self.assertEqual(api._site_hour_cut(multi, now - timedelta(days=30), 3600, now), cut, now)
            self.assertEqual(api._site_hour_cut(multi, now - timedelta(days=400), 86400, now), cut, now)
        now = h9 + timedelta(minutes=40)
        self.assertEqual(api._site_hour_cut(multi, now - timedelta(days=800), 900, now), h9)    # 早于 1m 保留期也按小时判
        for pt, t0, b in [(single, now - timedelta(days=30), 3600), ({**multi, "derived": {"x": 1}}, now - timedelta(days=30), 3600),
                          (multi, now - timedelta(days=5), 900), (multi, now - timedelta(hours=6), 0)]:
            self.assertIsNone(api._site_hour_cut(pt, t0, b, now), (pt, b))

    def test_unfinished_hour_not_output_and_not_a_gap(self):
        """窗口到现在（30 天、小时格，现在是 :40）：SQL 只输出到本小时之前；结尾缺数也只算到本小时起点——最后一个点是上一小时时，
        不再出现「上一整点 → 现在」那段灰带（以前每小时约 :30–:54 会有 1 个半小时的「无数据」）。上一个已结束的小时真缺数时照样算缺数。"""
        from unittest import mock
        now = datetime.now(timezone.utc).replace(minute=40, second=0, microsecond=0)
        t0, cut = now - timedelta(days=30), now.replace(minute=0)
        ms = lambda d: int(d.timestamp() * 1000)  # noqa: E731
        pt = {"ids": [1, 2], "iv": 1, "unit": "kW", "name": "全站总功率", "key": "p_total", "device": None, "device_name": None,
              "virtual": True}
        prev, prev2 = cut - timedelta(hours=1), cut - timedelta(hours=2)
        with mock.patch.object(api._time, "time", return_value=now.timestamp()):
            for last, tail in [(prev, []), (prev2, [[ms(prev2), ms(cut)]])]:
                with mock.patch.object(api, "_resolve_point", return_value=pt), \
                        mock.patch.object(api, "_series_rows", return_value=[[ms(last), 70.0, None, None, 3600.0]]):
                    out = api.history_series(None, {"id": 1}, ["p_total"], t0, now, 3600)[0]
                self.assertEqual(out["gaps"], [[ms(t0), ms(last)]] + tail, last)
            for b, start in [(3600, t0), (86400, now - timedelta(days=400)), (900, now - timedelta(days=800))]:
                c = FakeCursor([])     # 小时格、日格、760 天前起始的细格：窗口到现在时都截到分界
                api._series_rows(c, {"ids": [1, 2], "iv": 1}, start, now, b)
                self.assertEqual(c.calls[0][1]["te"], cut, b)
            c = FakeCursor([])         # 区间早已结束：截到区间终点
            api._series_rows(c, {"ids": [1, 2], "iv": 1}, now - timedelta(days=900), now - timedelta(days=800), 86400)
            self.assertEqual(c.calls[0][1]["te"], now - timedelta(days=800))

    def test_single_meter_aggregated_unchanged(self):
        out, (sql, params) = self.rows(1, 900, timedelta(days=5), [(1000, 45.0, 40.0, 50.0, 15), (2000, None, None, None, None)])
        self.assertIn("point_id = %(id)s", sql)
        self.assertEqual(params["id"], 1)
        self.assertEqual(out, [[1000, 45.0, 40.0, 50.0, 900], [2000, None, None, None, None]])

    def test_raw_branches_unchanged(self):
        out, (sql, _) = self.rows(2, 0, timedelta(hours=1), [(1000, 70.0)])
        self.assertIn("FROM telemetry WHERE point_id = ANY", sql)
        self.assertEqual(out, [[1000, 70.0, None, None, None]])
        out, (sql, _) = self.rows(1, 0, timedelta(hours=1), [(1000, 50.0)])
        self.assertIn("FROM telemetry WHERE point_id = %s", sql)
        self.assertEqual(out, [[1000, 50.0, None, None, None]])


if __name__ == "__main__":
    unittest.main()
