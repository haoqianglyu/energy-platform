"""运营概览口径（newco/overview.py）纯逻辑测试；库里的端到端见 tests/test_overview_db.py。"""
import unittest
from datetime import date, datetime

from newco import overview as ov


class OverviewHelpers(unittest.TestCase):
    def test_day_range(self):
        d = ov.day_range(date(2026, 11, 15), 30)
        self.assertEqual((len(d), d[0], d[-1]), (30, date(2026, 10, 17), date(2026, 11, 15)))

    def test_zero_fill(self):
        days = ov.day_range(date(2026, 11, 15), 3)
        out = ov.zero_fill_alarms(days, [(date(2026, 11, 14), "critical", 2), (date(2026, 11, 14), "info", 1)])
        self.assertEqual(out, [{"date": "2026-11-13", "critical": 0, "warning": 0, "info": 0},
                               {"date": "2026-11-14", "critical": 2, "warning": 0, "info": 1},
                               {"date": "2026-11-15", "critical": 0, "warning": 0, "info": 0}])

    def test_online_rates(self):
        now = datetime(2026, 11, 15, 9, 30, tzinfo=ov.TZ)   # 今天已过 10 个整点小时
        days = ov.day_range(now.date(), 2)
        out = ov.online_rates(days, {date(2026, 11, 14): 24, date(2026, 11, 15): 10}, 2, now)
        self.assertEqual([x["online_rate"] for x in out], [0.5, 0.5])
        self.assertEqual([x["online_rate"] for x in ov.online_rates(days, {}, 0, now)], [None, None])
