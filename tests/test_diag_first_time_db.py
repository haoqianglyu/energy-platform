"""diag_task.FIRST_TIME_SQL / backfill.FIRST_REAL_SQL（每点 LATERAL ORDER BY time LIMIT 1 再 min）与旧写法
min(time) WHERE point_id = ANY(..) 结果逐例一致：严格 > 下界、空点集、无数据点、重复点、多点取最早。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_diag_first_time_db

用会话临时表 telemetry（pg_temp 优先于 public）遮住真表，不碰库里数据。没设 TEST_DB_DSN 时跳过。
"""
import os
import unittest
from datetime import datetime, timedelta, timezone

DSN = os.environ.get("TEST_DB_DSN")
OLD = "SELECT min(time) FROM telemetry WHERE point_id = ANY(%s) AND time > %s"
OLD_BACKFILL = ("SELECT min(time) FROM telemetry WHERE point_id = ANY(%s) AND time > now() - interval '90 days' "
                "AND time_quality <> %s")


class DiagCleanupTest(unittest.TestCase):
    """run_diag 的清理：恢复超时 / 释放会话锁任一步失败都关闭连接，不把持锁连接还回池。"""

    class Conn:
        def __init__(self, fail_on=None):
            self.fail_on, self.sql, self.closed, self.broken = fail_on, [], False, False

        def execute(self, sql, params=None):
            self.sql.append(sql)
            if self.fail_on and self.fail_on in sql:
                raise RuntimeError("boom")

        def close(self):
            self.closed = True

    def test_ok(self):
        from newco.diag_task import _diag_cleanup
        c = self.Conn()
        _diag_cleanup(c)
        self.assertFalse(c.closed)
        self.assertEqual(len(c.sql), 2)

    def test_reset_fails_closes(self):
        from newco.diag_task import _diag_cleanup
        c = self.Conn("RESET")
        _diag_cleanup(c)
        self.assertTrue(c.closed)

    def test_unlock_fails_closes(self):
        from newco.diag_task import _diag_cleanup
        c = self.Conn("unlock")
        _diag_cleanup(c)
        self.assertTrue(c.closed)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class FirstTimeDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.c = psycopg.connect(DSN, autocommit=True)
        cls.c.execute("CREATE TEMP TABLE telemetry (time timestamptz NOT NULL, point_id int NOT NULL, "
                      "time_quality text NOT NULL DEFAULT 'DEVICE')")
        cls.c.execute("CREATE INDEX ON pg_temp.telemetry (point_id, time DESC)")
        cls.now = datetime.now(timezone.utc).replace(microsecond=0)
        n = cls.now
        rows = [(n - timedelta(days=20), 1, "DEVICE"), (n - timedelta(days=5), 1, "DEVICE"), (n - timedelta(days=1), 1, "DEVICE"),
                (n - timedelta(days=3), 2, "DEVICE"), (n - timedelta(hours=2), 2, "DEVICE"),
                (n - timedelta(days=10), 3, "SIM_BACKFILL"), (n - timedelta(days=2), 3, "DEVICE"),
                (n - timedelta(days=200), 4, "DEVICE")]
        with cls.c.cursor() as cur:
            cur.executemany("INSERT INTO telemetry (time, point_id, time_quality) VALUES (%s, %s, %s)", rows)

    @classmethod
    def tearDownClass(cls):
        cls.c.close()

    def test_diag_same_as_old(self):
        from newco.diag_task import first_time
        n = self.now
        cases = [[], [9], [4], [1], [2], [1, 2], [2, 1, 2], [1, 2, 3, 4, 9]]
        bounds = [n - timedelta(days=14), n - timedelta(days=5), n - timedelta(days=3), n, n - timedelta(days=400)]
        for pids in cases:
            for b in bounds:
                old = self.c.execute(OLD, (pids, b)).fetchone()[0]
                with self.subTest(pids=pids, bound=b):
                    self.assertEqual(first_time(self.c, pids, b), old)
        # 严格 >：下界恰好等于某点时间时不取该点
        self.assertEqual(first_time(self.c, [1], n - timedelta(days=5)), n - timedelta(days=1))
        self.assertIsNone(first_time(self.c, [], n - timedelta(days=14)))

    def test_backfill_same_as_old(self):
        from newco.backfill import FIRST_REAL_SQL, MARK
        for pids in ([], [9], [3], [4], [1, 3], [1, 2, 3, 4]):
            with self.subTest(pids=pids):
                self.assertEqual(self.c.execute(FIRST_REAL_SQL, (pids, MARK)).fetchone()[0],
                                 self.c.execute(OLD_BACKFILL, (pids, MARK)).fetchone()[0])


if __name__ == "__main__":
    unittest.main()
