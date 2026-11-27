"""二期第 16 段 PR-B 纯逻辑：维护窗口时长上限、人工关闭原因、处置函数的 SQL 形状、请求体校验、能力表里的告警 / 维护窗口格。
库里的端到端结果见 tests/test_admin_alarms_db.py。"""
import unittest

from pydantic import ValidationError

from newco import api, authz  # noqa: F401  先导入 api（api_admin_alarms 由它挂载）
from newco import alarm_lifecycle as L
from newco import api_admin_alarms as M

H, D = 3600, 86400
USER = {"id": 7, "login": "u", "display_name": "U", "tenant_id": "t-demo"}


class FakeConn:
    def __init__(self):
        self.calls = []

    def execute(self, sql, args=None):
        self.calls.append((sql, args))
        return self

    def fetchone(self):
        return (1,)


def principal(role, login="u", sids=(1, 2)):
    tid = None if role in ("platform_admin", "agent_admin") else "t-demo"
    return authz.from_rows({**USER, "login": login}, [(role, role, tid, None, None, None, None, 3 if role == "agent_admin" else None,
                                                       None, list(sids))])


class MaintLimitTest(unittest.TestCase):
    def test_per_role(self):
        self.assertEqual(L.MAINT_MAX_S, {"platform_admin": 30 * D, "agent_admin": 7 * D, "tenant_admin": 7 * D,
                                         "site_manager": 7 * D, "operator": 24 * H})
        self.assertEqual(L.max_window_s({"operator"}), 24 * H)
        self.assertEqual(L.max_window_s({"platform_admin"}), 30 * D)
        for r in ("agent_admin", "tenant_admin", "site_manager"):
            self.assertEqual(L.max_window_s({r}), 7 * D, r)

    def test_highest_role_wins(self):
        self.assertEqual(L.max_window_s({"operator", "site_manager"}), 7 * D)   # 同站既是运维员又是管理员 → 7 天
        self.assertEqual(L.max_window_s({"viewer", "operator"}), 24 * H)
        self.assertEqual(L.max_window_s({"platform_admin", "operator"}), 30 * D)

    def test_no_write_role(self):
        self.assertIsNone(L.max_window_s({"viewer"}))
        self.assertIsNone(L.max_window_s(()))
        self.assertIsNone(L.max_window_s(None))

    def test_every_writer_has_a_limit(self):
        """能力表里对 maintenance 有写权限的角色都必须有上限（否则接口按无权处理）。"""
        writers = {r for r, a in authz.ADMIN_CAPS["maintenance"].items() if a == "rw"}
        self.assertEqual(writers, set(L.MAINT_MAX_S))
        self.assertTrue(all(L.MAINT_MAX_S[r] <= 30 * D for r in writers))   # 库层 CHECK 30 天


class CapsTest(unittest.TestCase):
    def test_viewer_ai_and_readonly_cannot_write(self):
        for P in (principal("viewer"), principal("viewer", login="ai-agent"), principal("tenant_admin", login="demo-admin")):
            for f in ("alarms", "maintenance"):
                self.assertIsNotNone(P.admin_scope(f), f)
                self.assertIsNone(P.admin_scope(f, write=True), (P.user["login"], f))

    def test_writers(self):
        for role in ("platform_admin", "agent_admin", "tenant_admin", "site_manager", "operator"):
            for f in ("alarms", "maintenance"):
                self.assertIsNotNone(principal(role).admin_scope(f, write=True), (role, f))


class LifecycleSqlTest(unittest.TestCase):
    def test_ack_sql_unchanged(self):
        """看板两个确认接口改用 ack()：SQL 与 PR-A 的逐字相同（确认人 / 时间只在首次写，updated_at 照旧刷新）。"""
        c = FakeConn()
        self.assertEqual(L.ack(c, 42, USER), (1,))
        sql, args = c.calls[0]
        self.assertEqual(sql, "UPDATE alarm SET acked_by = CASE WHEN acked_at IS NULL THEN %s ELSE acked_by END, "
                              "acked_by_id = CASE WHEN acked_at IS NULL THEN %s ELSE acked_by_id END, "
                              "acked_at = coalesce(acked_at, now()), updated_at = now() WHERE id = %s RETURNING id, acked_at")
        self.assertEqual(args, ("u", 7, 42))

    def test_close_rejects_system_reasons(self):
        self.assertEqual(L.CLOSE_REASONS, ("fixed", "threshold", "false_alarm", "commissioning", "other"))
        for r in ("auto_recovered", "expired", "legacy", "nope"):
            c = FakeConn()
            with self.assertRaises(ValueError):
                L.close(c, 1, r, None, USER)
            self.assertEqual(c.calls, [])
        c = FakeConn()
        L.close(c, 1, "fixed", "ok", USER)
        self.assertEqual(len(c.calls), 1)   # 只改状态列；closed 事件由触发器写
        self.assertNotIn("alarm_event", c.calls[0][0])
        self.assertNotIn("updated_at", c.calls[0][0])

    def test_assign_and_note_write_events(self):
        c = FakeConn()
        L.assign(c, 5, 2, 12, None, USER)
        self.assertIn("UPDATE alarm SET assignee_id", c.calls[0][0])
        self.assertIn("INSERT INTO alarm_event", c.calls[1][0])
        self.assertEqual(c.calls[1][1][:5], (5, 2, "assigned", 7, "u"))
        self.assertEqual(c.calls[1][1][5].obj, {"from": None, "to": 12})
        c = FakeConn()
        L.add_note(c, 5, 2, "hi", USER)
        self.assertEqual(len(c.calls), 1)
        self.assertEqual(c.calls[0][1][2], "note")
        self.assertEqual(c.calls[0][1][5].obj, {"text": "hi"})


class BodyTest(unittest.TestCase):
    def test_close_body(self):
        for r in L.CLOSE_REASONS:
            M.AlarmCloseBody(reason=r)
        for r in ("auto_recovered", "expired", "legacy"):
            with self.assertRaises(ValidationError):
                M.AlarmCloseBody(reason=r)
        with self.assertRaises(ValidationError):
            M.AlarmCloseBody(reason="fixed", note="x" * 1001)
        with self.assertRaises(ValidationError):
            M.AlarmCloseBody(reason="fixed", extra=1)

    def test_note_body(self):
        self.assertEqual(M.AlarmNoteBody(text="  hi ").text, "hi")
        for bad in ("", "   ", "x" * 1001):
            with self.assertRaises(ValidationError):
                M.AlarmNoteBody(text=bad)

    def test_window_body(self):
        with self.assertRaises(ValidationError):
            M.MaintWindowBody(station_id=1, ends_at="2026-11-27T10:00:00+08:00", reason="  ")
        with self.assertRaises(ValidationError):
            M.MaintWindowBody(station_id=1, ends_at="2026-11-27T10:00:00+08:00", reason="r", confirm="x")
        with self.assertRaises(ValidationError):
            M.AlarmAssignBody(assignee_id=1, note="x")


class LifecycleJobTest(unittest.TestCase):
    """run_lifecycle（第 17 段 PR-0）：锁只拿一次；归档、解除屏蔽各一个嵌套事务，一个出错只回滚它自己，另一个照常执行。"""

    def worker(self):
        from contextlib import contextmanager
        from unittest import mock

        from newco import diag_task as DT
        log = []

        class Conn:
            def execute(self, sql, args=None):
                log.append(("sql", sql))
                return mock.Mock(fetchone=lambda: (True,))

            @contextmanager
            def transaction(self):
                log.append("begin")
                try:
                    yield
                except BaseException:
                    log.append("rollback")
                    raise
                log.append("commit")

        @contextmanager
        def connection():
            yield Conn()
        w = DT.Worker(mock.MagicMock())
        w.pool = mock.Mock(connection=connection)
        return w, log

    def run_with(self, archive=None, unsuppress=None):
        from unittest import mock
        w, log = self.worker()
        calls = []

        def step(name, exc):
            def f(*a, **k):
                calls.append(name)
                if exc:
                    raise exc
                return 1
            return f
        with mock.patch.object(L, "archive_expired", step("archive", archive)), \
                mock.patch.object(L, "unsuppress_expired", step("unsuppress", unsuppress)), \
                self.assertLogs("diag", "INFO") as logs:
            w.run_lifecycle()
        return calls, log, "\n".join(logs.output)

    def test_archive_error_does_not_block_unsuppress(self):
        calls, log, out = self.run_with(archive=RuntimeError("x"))
        self.assertEqual(calls, ["archive", "unsuppress"])
        self.assertEqual([x for x in log if isinstance(x, str)], ["begin", "begin", "rollback", "begin", "commit", "commit"])
        self.assertIn("archive_expired failed", out)
        self.assertIn("0 expired, 1 unsuppressed", out)
        self.assertEqual(sum("advisory" in x[1] for x in log if isinstance(x, tuple)), 1)   # 锁只拿一次

    def test_unsuppress_error_does_not_block_archive(self):
        calls, log, out = self.run_with(unsuppress=RuntimeError("x"))
        self.assertEqual(calls, ["archive", "unsuppress"])
        self.assertEqual([x for x in log if isinstance(x, str)], ["begin", "begin", "commit", "begin", "rollback", "commit"])
        self.assertIn("unsuppress_expired failed", out)
        self.assertIn("1 expired, 0 unsuppressed", out)


if __name__ == "__main__":
    unittest.main()
