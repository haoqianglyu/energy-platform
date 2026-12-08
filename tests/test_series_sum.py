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
        for bucket, span, tbl, grain in [(60, timedelta(hours=6), "telemetry_1m", 60), (900, timedelta(days=5), "telemetry_1m", 60),
                                         (3600, timedelta(days=30), "telemetry_1h", 3600), (86400, timedelta(days=400), "telemetry_1d", 86400)]:
            with self.subTest(bucket=bucket):
                out, (sql, params) = self.rows(3, bucket, span, [(1000, 70.0, 2), (2000, None, 0)])
                self.assertIn(f"FROM {tbl} ", sql)
                self.assertIn("point_id = ANY(%(ids)s)", sql)
                self.assertIn("CASE WHEN count(avg) = %(n)s THEN sum(avg) END", sql)   # 缺一块表的格子不出数
                self.assertEqual((params["ids"], params["n"], params["b"]), ([1, 2, 3], 3, bucket))
                # [ms, 平均, 最小, 最大, 有效秒数]：求和后的最小 / 最大没有意义，给 None；有效秒数 = 有数的格数 × 源表粒度
                self.assertEqual(out, [[1000, 70.0, None, None, 2.0 * grain], [2000, None, None, None, 0.0]])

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
