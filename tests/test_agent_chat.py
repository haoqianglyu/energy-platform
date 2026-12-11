"""P2-12a 问答任务通道的不连库部分：开关默认关、serve 只在开关开时起问答线程、假应答的停止条件、步骤 / 失败文字的白名单、
迁移和反向 SQL 的形状、compose、接口文档（权限、限流、错误码）。连库的在 tests/test_agent_chat_db.py。"""
import os
import re
import threading
import unittest
from pathlib import Path
from unittest import mock

from newco import agent_chat as AC
from newco import api  # noqa: F401  先加载 api（api_admin 和它互相引用）
from newco import api_admin, audit, errors
from newco.agent import chat, taskq

ROOT = Path(__file__).resolve().parents[1]
MIG = (ROOT / "deploy/db/init/99zs-agent-chat.sql").read_text(encoding="utf-8")
RB = (ROOT / "deploy/db/rollback/99zs-agent-chat.sql").read_text(encoding="utf-8")


class FakeQueue:
    def __init__(self, accept: int = 99):
        self.steps, self.done, self.accept = [], [], accept

    def add_step(self, tid, text):
        if len(self.steps) >= self.accept:
            return False
        self.steps.append(text)
        return True

    def finish(self, tid, status, **kw):
        self.done.append((status, kw))
        return True

    def fail(self, tid, reason, tokens=0, cost=0.0):
        return self.finish(tid, "failed", fail_reason=reason)


def task(left=100.0):
    import time
    return taskq.Task(1, left, time.monotonic() + left, {})


class FlagAndThread(unittest.TestCase):
    def test_default_off(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AI_CHAT", None)
            self.assertFalse(AC.enabled())
            self.assertIsNone(chat.start("host=nowhere", threading.Event()))
        for v in ("0", "", "true", "yes"):
            with mock.patch.dict(os.environ, {"AI_CHAT": v}):
                self.assertFalse(AC.enabled(), v)

    def test_serve_starts_chat_thread_only_when_on(self):
        """main_serve：开关关时不起问答线程（巡检照旧）；开时用巡检同一份库连接参数起一个。"""
        from newco.agent import service
        svc = mock.Mock()
        svc.store.conninfo = "host=db dbname=newco"
        with mock.patch.object(service, "build_service", return_value=svc), mock.patch.object(service.signal, "signal"), \
                mock.patch.object(chat, "TaskQueue") as tq, mock.patch.object(threading.Thread, "start") as start, \
                mock.patch.object(threading.Thread, "join") as join:
            for flag, started in (("0", 0), ("1", 1)):
                start.reset_mock()
                with mock.patch.dict(os.environ, {"AI_CHAT": flag}):
                    self.assertEqual(service.main_serve(mock.Mock()), 0)
                self.assertEqual(start.call_count, started, flag)
            self.assertIs(tq.call_args.args[0], chat.SPEC)
            self.assertEqual(join.call_count, 1)   # 巡检调度退出后等问答线程收尾
        self.assertEqual(svc.serve.call_count, 2)

    def test_spec_matches_shared_numbers(self):
        self.assertEqual((chat.SPEC.queue_timeout_s, chat.SPEC.total_timeout_s, chat.SPEC.min_budget_s), (60, 240, 10))
        self.assertEqual((AC.DAILY_CAP_CNY, AC.RATE_PER_MIN, AC.RATE_WINDOW_S), (5.0, 6, 60))
        self.assertNotIn("question", chat.SPEC.result_cols)
        self.assertNotIn("status", chat.SPEC.result_cols)


class FakeAnswer(unittest.TestCase):
    def test_writes_all_steps_then_done(self):
        q = FakeQueue()
        chat.fake_answer(q, task(), sleep=lambda s: None)
        self.assertEqual(q.steps, [AC.STEP_TEXTS[k] for k in chat.FAKE_STEPS])
        self.assertEqual(q.done, [("done", {"answer": chat.FAKE_ANSWER, "sources": [], "tokens": 0, "cost_cny_est": 0})])

    def test_stops_when_row_no_longer_running(self):
        q = FakeQueue(accept=2)
        chat.fake_answer(q, task(), sleep=lambda s: None)
        self.assertEqual(len(q.steps), 2)
        self.assertEqual(q.done, [])

    def test_budget_used_up(self):
        q = FakeQueue()
        chat.fake_answer(q, task(left=-1), sleep=lambda s: None)
        self.assertEqual((q.steps, q.done), ([], [("failed", {"fail_reason": "timeout"})]))

    def test_finish_rejects_unknown_columns(self):
        q = taskq.TaskQueue(chat.SPEC, connect=lambda: None)
        for col in ("question", "user_id", "station_id", "created_at", "started_at"):
            with self.subTest(col=col), self.assertRaises(ValueError):
                q.finish(1, "done", **{col: 1})


class _Cur:
    def __init__(self, rowcount=0, row=None):
        self.rowcount, self._row = rowcount, row

    def fetchone(self):
        return self._row


class _Tx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeConn:
    """假连接：记下执行过的语句；broken=True 时第一条非 LISTEN 语句抛 OSError（模拟断线）。queued = 待领的任务 id。"""
    def __init__(self, broken=False, queued=()):
        self.broken, self.queued, self.closed, self.log = broken, list(queued), False, []

    def execute(self, q, args=()):
        text = repr(q)
        self.log.append(text)
        if "LISTEN" in text:
            return _Cur()
        if self.broken:
            raise OSError("server closed the connection unexpectedly")
        if "FOR UPDATE SKIP LOCKED" in text:
            return _Cur(row=(self.queued.pop(0), 1.0, 1, 2, "问题", None, None) if self.queued else None)
        return _Cur(rowcount=1 if "status = 'running'" in text else 0)

    def transaction(self):
        return _Tx()

    def notifies(self, timeout=None, stop_after=None):
        return iter(())

    def close(self):
        self.closed = True


class Reconnect(unittest.TestCase):
    def test_serve_reconnects_after_connection_error(self):
        """第一条连接上的语句抛错（断线）→ 关掉它、线程不退出；下一轮新连接上重新 LISTEN，之后照常领任务交给处理函数。"""
        conns = [FakeConn(broken=True), FakeConn(queued=[42])]
        made = []

        def connect():
            made.append(conns[len(made)])
            return made[-1]
        q = taskq.TaskQueue(chat.SPEC, connect)
        stop, handled = threading.Event(), []

        def handle(q_, t):
            handled.append(t.id)
            stop.set()
        with self.assertLogs("agent.taskq", "ERROR") as cm:
            q.serve(handle, stop, poll_s=0, retry_s=0)
        self.assertIn("领取线程出错", "\n".join(cm.output))
        self.assertEqual(len(made), 2)
        self.assertTrue(conns[0].closed)
        self.assertTrue(any("LISTEN" in x and "agent_chat" in x for x in conns[1].log))   # 新连接重新 LISTEN
        self.assertEqual(handled, [42])
        self.assertTrue(conns[1].closed)   # 退出时关连接


class Wording(unittest.TestCase):
    def test_step_and_fail_texts_are_fixed_chinese(self):
        """步骤 / 失败说明是固定中文句：没有 ASCII 字母和数字（站码、id、SQL、英文错误都进不来）。"""
        for t in (*AC.STEP_TEXTS.values(), *AC.FAIL_TEXTS.values(), chat.FAKE_ANSWER):
            with self.subTest(t=t):
                self.assertIsNone(re.search(r"[A-Za-z0-9]", t))
        self.assertEqual(set(AC.FAIL_TEXTS), {"queue_timeout", "timeout", "internal"})
        with self.assertRaises(KeyError):
            AC.step_text("正在查 st-demo-01")

    def test_audit_label_and_category(self):
        self.assertEqual(audit.action_name("ai.chat_ask"), "AI 问答提问")
        self.assertEqual(api_admin.AUDIT_CATEGORIES["ai"], ("ai.",))
        self.assertFalse(any(p.startswith("ai.") for p in api_admin.CUSTOMER_AUDIT_PREFIXES))
        for flag, ok in (("0", False), ("1", True)):
            with mock.patch.dict(os.environ, {"AI_CHAT": flag}):
                conds, args = [], {}
                if ok:
                    api_admin.audit_filters(conds, args, False, category="ai", result=None, actor=None)
                    self.assertEqual(conds, ["l.action LIKE ANY(%(cat_like)s)"])
                else:
                    with self.assertRaises(Exception) as cm:
                        api_admin.audit_filters(conds, args, False, category="ai", result=None, actor=None)
                    self.assertEqual(cm.exception.status_code, 400)

    def test_error_codes(self):
        self.assertEqual(errors.CODES["daily_quota_exceeded"][0], 429)
        self.assertEqual(errors.CODES["rate_limited"][0], 429)


class Migration(unittest.TestCase):
    def test_shape(self):
        self.assertTrue(MIG.split("BEGIN;", 1)[1].lstrip().startswith("SET LOCAL lock_timeout = '5s';"))
        self.assertTrue(MIG.rstrip().endswith("COMMIT;"))
        self.assertIn("CREATE TABLE IF NOT EXISTS agent_chat", MIG)
        self.assertEqual(len(re.findall(r"CREATE INDEX IF NOT EXISTS", MIG)), len(re.findall(r"CREATE INDEX", MIG)))
        for st in AC.STATUSES:
            self.assertIn(f"'{st}'", MIG)
        for col in ("steps", "sources", "candidates", "tools", "tokens", "cost_cny_est", "session_id", "picked_device_id",
                    "started_at", "finished_at"):
            self.assertRegex(MIG, rf"\n    {col}\s")

    def test_grants_minimal(self):
        sql = re.sub(r"--[^\n]*", "", MIG)
        grants = re.findall(r"GRANT [^;]+;", sql)
        api = [g for g in grants if g.rstrip(";").endswith("newco_api")]
        agent = [g for g in grants if g.rstrip(";").endswith("newco_agent")]
        self.assertEqual(sorted(api), sorted([
            "GRANT SELECT ON agent_chat TO newco_api;",
            "GRANT INSERT (station_id, user_id, session_id, question, picked_device_id) ON agent_chat TO newco_api;",
            "GRANT USAGE ON SEQUENCE agent_chat_id_seq TO newco_api;"]))
        self.assertEqual(len(agent), 2)
        self.assertIn("GRANT SELECT ON agent_chat TO newco_agent;", agent)
        upd = next(g for g in agent if g.startswith("GRANT UPDATE"))
        cols = set(re.search(r"\(([^)]*)\)", upd).group(1).replace("\n", " ").replace(" ", "").split(","))
        self.assertEqual(cols, {"status", "answer", "candidates", "tools", "steps", "sources", "tokens", "cost_cny_est",
                                "fail_reason", "started_at", "finished_at"})
        self.assertEqual(len(grants), 5)

    def test_rollback_and_compose(self):
        order = [RB.index(x) for x in ("CREATE TABLE agent_chat_backup_99zs AS SELECT * FROM agent_chat",
                                       "DROP TABLE IF EXISTS agent_chat",
                                       "DELETE FROM schema_migrations WHERE filename = '99zs-agent-chat.sql'", "COMMIT;")]
        self.assertEqual(order, sorted(order))
        self.assertIn("SET LOCAL lock_timeout = '5s'", RB)
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("./deploy/db/init/99zs-agent-chat.sql:/docker-entrypoint-initdb.d/99zs-agent-chat.sql:ro", compose)
        agent = compose.split("\n  agent:\n", 1)[1].split("\n  llm-relay:\n", 1)[0]
        self.assertIn("AI_CHAT: ${AI_CHAT:-0}", agent)
        self.assertNotIn("DASHSCOPE", compose.split("\n  api:\n", 1)[1].split("\n  agent:\n", 1)[0])   # 密钥不进 api

    def test_filename_sorts_last(self):
        """排在 main 上已有的、和在途的 99zq（#151）/ 99zr（#153）之后。"""
        names = sorted(p.name for p in (ROOT / "deploy/db/init").glob("[4-9]*.sql"))
        self.assertTrue(all(n < "99zs-agent-chat.sql" for n in names[:names.index("99zs-agent-chat.sql")]))
        self.assertLess("99zr-model-spec.sql", "99zs-agent-chat.sql")
        self.assertIn("99zq-device-alias.sql", names[:names.index("99zs-agent-chat.sql")])


class ApiDoc(unittest.TestCase):
    def test_platform_only_and_rate_doc(self):
        from newco.api import app
        spec = app.openapi()
        ask = spec["paths"]["/api/sites/{site}/ai/chat"]["post"]
        get = spec["paths"]["/api/sites/{site}/ai/chat/{chat_id}"]["get"]
        for op in (ask, get):
            self.assertEqual(op["x-permission"]["roles"], ["platform_admin"])
            self.assertIn("404", op["responses"])
        self.assertIn("429", ask["responses"])
        self.assertIn("daily_quota_exceeded", ask["x-rate-limit"])
        self.assertIn("202", ask["responses"])


if __name__ == "__main__":
    unittest.main()
