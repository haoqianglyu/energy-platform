"""/api/runs 的扫描兜底参数（不要库）：接口确实带上了；第二项设不上时不连累外层事务。库上的行为见 test_runs_cover_idx_db。"""
import contextlib
import unittest
from unittest import mock

import psycopg

from newco import api  # noqa: F401  先加载 api，免得 api_ai 循环导入
from newco import api_ai


class FakeConn:
    """记录执行过的语句；effective_io_concurrency 设不上（模拟没有 posix_fadvise 的平台）"""

    def __init__(self, fail_io=True):
        self.sql, self.fail_io, self.savepoints = [], fail_io, []

    def execute(self, sql, *a):
        if self.fail_io and "effective_io_concurrency" in sql:
            raise psycopg.errors.InvalidParameterValue("effective_io_concurrency must be set to 0 on platforms that lack posix_fadvise()")
        self.sql.append(sql)

    @contextlib.contextmanager
    def transaction(self):
        self.savepoints.append("open")
        try:
            yield
        except Exception:
            self.savepoints.append("rolled back")
            raise
        self.savepoints.append("released")


class RawScanTuningTest(unittest.TestCase):
    def test_second_knob_failure_is_contained(self):
        c = FakeConn(fail_io=True)
        api_ai._raw_scan_tuning(c)   # 不抛
        self.assertEqual(c.sql, ["SET LOCAL work_mem = '32MB'"])
        self.assertEqual(c.savepoints, ["open", "rolled back"])   # 失败的那一项在保存点里回滚，外层事务不受影响

    def test_both_knobs_set_inside_savepoint(self):
        c = FakeConn(fail_io=False)
        api_ai._raw_scan_tuning(c)
        self.assertEqual(c.sql, ["SET LOCAL work_mem = '32MB'", "SET LOCAL effective_io_concurrency = 32"])
        self.assertEqual(c.savepoints, ["open", "released"])

    def test_runs_endpoint_asks_for_tuning(self):
        """/api/runs 打开连接时带 raw_scan=True（去掉它这条会红）"""
        seen = []

        @contextlib.contextmanager
        def fake_limited(**kw):
            seen.append(kw)
            raise RuntimeError("stop here")
            yield

        with mock.patch.object(api_ai, "limited", fake_limited), self.assertRaises(RuntimeError):
            api_ai.runs({"id": 1, "tz": "Asia/Shanghai"}, start=1_700_000_000_000, end=1_700_003_600_000, machine=None)
        self.assertEqual(seen, [{"statement_ms": 20_000, "raw_scan": True}])


if __name__ == "__main__":
    unittest.main()
