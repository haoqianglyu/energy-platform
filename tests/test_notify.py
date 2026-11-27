"""二期第 17 段 PR-B1：newco/notify.py 的纯逻辑（判定顺序、接收人、快照、线程不退出、lifespan 启动）。库里的行为见 test_notify_db.py。"""
import asyncio
import os
import threading
import time
import unittest
from dataclasses import replace
from unittest import mock

from newco import notify as N

A = N.Alarm(id=1, station_id=7, rule="cycles_high", module="aircomp", severity="warning", title="加卸载频繁", descr="1 小时 30 次",
            active=True, acked=False, closed=False, suppressed=False, in_maint=False, onboarding=False, assignee_id=None,
            notify=True, notify_roles=("site_manager", "operator"))
# 该站上的人 → 角色（authz.station_users 的形状）：6 个角色 + AI 巡检账号（viewer）+ demo-admin（tenant_admin，只读）+ 兼两角色
U = {1: frozenset({"platform_admin"}), 2: frozenset({"agent_admin"}), 3: frozenset({"tenant_admin"}), 4: frozenset({"site_manager"}),
     5: frozenset({"operator"}), 6: frozenset({"viewer"}), 7: frozenset({"viewer"}), 8: frozenset({"tenant_admin"}),
     9: frozenset({"viewer", "operator"})}
RO = {8}


class JudgeTest(unittest.TestCase):
    def test_trigger_kinds_order(self):
        for kind in ("triggered", "reopened", "unsuppressed"):
            self.assertIsNone(N.judge(kind, A, None, False))
            # 按方案 §3.3 第 3 行的顺序：命中靠前的那条
            self.assertEqual(N.judge(kind, replace(A, closed=True, acked=True, active=False), None, False), "closed")
            self.assertEqual(N.judge(kind, replace(A, acked=True, suppressed=True), None, False), "acked")
            self.assertEqual(N.judge(kind, replace(A, suppressed=True, notify=False), None, False), "maintenance")
            self.assertEqual(N.judge(kind, replace(A, in_maint=True, notify=False), None, False), "maintenance")
            self.assertEqual(N.judge(kind, replace(A, notify=False, onboarding=True), None, False), "level_off")
            self.assertEqual(N.judge(kind, replace(A, onboarding=True), None, False), "onboarding")

    def test_stale(self):
        self.assertIsNone(N.judge("triggered", A, None, True))                       # 还在触发：照发
        self.assertEqual(N.judge("triggered", replace(A, active=False), None, True), "stale")
        self.assertEqual(N.judge("recovered", replace(A, active=False), None, True), "stale")
        self.assertEqual(N.judge("triggered", replace(A, active=False, closed=True), None, True), "stale")   # 过期先于其他原因
        self.assertIsNone(N.judge("triggered", replace(A, active=False), None, False))

    def test_recovered(self):
        self.assertIsNone(N.judge("recovered", replace(A, active=False, acked=True, suppressed=True), None, False))
        self.assertEqual(N.judge("recovered", A, None, False), "reopened")

    def test_assigned(self):
        a = replace(A, assignee_id=5, suppressed=True, notify=False)   # 指派不看级别和屏蔽
        self.assertIsNone(N.judge("assigned", a, N.Event(actor_id=4, to=5), False))
        self.assertEqual(N.judge("assigned", a, N.Event(actor_id=5, to=5), False), "no_recipient")   # 指派给自己
        self.assertEqual(N.judge("assigned", a, N.Event(actor_id=4, to=9), False), "no_recipient")   # 已改派
        self.assertEqual(N.judge("assigned", a, N.Event(actor_id=4, to=None), False), "no_recipient")
        self.assertEqual(N.judge("assigned", a, None, False), "no_recipient")

    def test_escalate_not_in_b1(self):
        self.assertEqual(N.judge("escalate", A, None, False), "unsupported")


class PickTest(unittest.TestCase):
    def test_trigger_matrix(self):
        self.assertEqual(N.pick("triggered", A, None, U, RO, set()), [4, 5, 9])
        self.assertEqual(N.pick("reopened", replace(A, module="platform"), None, U, RO, set()), [1, 4, 5, 9])   # 平台规则加平台管理员
        wide = replace(A, notify_roles=("site_manager", "operator", "tenant_admin", "agent_admin"))
        self.assertEqual(N.pick("unsuppressed", wide, None, U, RO, set()), [2, 3, 4, 5, 9])   # demo-admin 排除
        self.assertEqual(N.pick("triggered", replace(A, notify_roles=()), None, U, RO, set()), [])

    def test_recovered_and_assigned(self):
        self.assertEqual(N.pick("recovered", A, None, U, RO, {4, 5, 8, 42}), [4, 5])   # 42 现在看不到该站；8 只读
        self.assertEqual(N.pick("recovered", A, None, U, RO, set()), [])
        self.assertEqual(N.pick("assigned", A, N.Event(actor_id=4, to=5), U, RO, set()), [5])
        self.assertEqual(N.pick("assigned", A, N.Event(actor_id=4, to=42), U, RO, set()), [])   # 已看不到该站
        self.assertEqual(N.pick("assigned", A, N.Event(actor_id=4, to=8), U, RO, set()), [])

    def test_message(self):
        m = N.message("recovered", replace(A, title="x" * 300, descr="y" * 900))
        self.assertEqual((len(m.title), len(m.body), m.title[:4], m.kind, m.severity), (200, 500, "已恢复：", "recovered", "warning"))
        self.assertEqual(N.message("triggered", A).title, "加卸载频繁")
        self.assertEqual(N.message("assigned", replace(A, title="")).title, "指派给你：cycles_high")
        self.assertEqual(set(N.TITLE_PREFIX), {"triggered", "reopened", "unsuppressed", "recovered", "assigned"})
        self.assertEqual(set(N.CHANNELS), {"inapp"})

    def test_switch(self):
        for v in ("1", " 1 ", "0", "yes", "true", ""):   # 只认 1；其他值按关并记一次日志
            with mock.patch.dict(os.environ, {"ALARM_NOTIFY": v}), self.assertLogs("notify") as lg:
                N.log.info("zz")
                self.assertEqual(N.enabled_from_env(), v.strip() == "1", v)
            self.assertEqual(any("按关处理" in m for m in lg.output), v.strip() not in ("0", "1"), v)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(N.enabled_from_env())

    def test_lock_key_distinct(self):
        from newco.diag_task import LOCK_ALARM, LOCK_DIAG, LOCK_LIFECYCLE
        self.assertNotIn(N.LOCK_NOTIFY, {LOCK_ALARM, LOCK_DIAG, LOCK_LIFECYCLE})


class ThreadTest(unittest.TestCase):
    def test_round_errors_do_not_kill_thread(self):
        calls = []

        def boom(self_):
            calls.append(1)
            raise RuntimeError("zz")
        with mock.patch.object(N, "INTERVAL_S", 0.01), mock.patch.object(N.Notifier, "run_once", boom), \
                self.assertLogs("notify", "ERROR"):
            n = N.Notifier(pool=None, enabled=True)
            n.thread.start()
            deadline = time.monotonic() + 5
            while len(calls) < 3 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(n.thread.is_alive())
            n.shutdown()
        self.assertGreaterEqual(len(calls), 3)
        self.assertFalse(n.thread.is_alive())
        self.assertEqual(n.thread.name, "notify")

    def test_shutdown_stops_picking_new_tasks(self):
        """停机信号来了：做完手上这个任务就结束本轮，不再取新的。"""
        class Pool:
            def connection(self):
                return mock.MagicMock()
        n = N.Notifier(Pool(), enabled=True)
        picked = []

        def one(c):
            picked.append(1)
            n.stop.set()   # 处理第一个任务期间收到停机
            return True
        with mock.patch.object(n, "_one", one):
            self.assertEqual(n.run_once(), 1)
        self.assertEqual(len(picked), 1)
        n.stop.clear()
        with mock.patch.object(n, "_one", mock.Mock(side_effect=[True, True, False])) as m:
            self.assertEqual(n.run_once(), 2)
        self.assertEqual(m.call_count, 3)

    def test_lifespan_starts_next_to_worker(self):
        from newco import api
        started = []

        class Fake:
            def __init__(self, name):
                self.name = name

            def __call__(self, pool, *a, **k):
                started.append((self.name, "init"))
                return self

            def start(self):
                started.append((self.name, "start"))

            def shutdown(self):
                started.append((self.name, "stop"))

        async def go():
            async with api.lifespan(api.app):
                pass
        for flag, want in (("1", [("diag", "init"), ("notify", "init"), ("diag", "start"), ("notify", "start"),
                                  ("notify", "stop"), ("diag", "stop")]), ("0", [])):
            started.clear()
            with mock.patch.dict(os.environ, {"DIAG_WORKER": flag}), mock.patch.object(api, "Worker", Fake("diag")), \
                    mock.patch.object(N, "Notifier", Fake("notify")), mock.patch.object(api.pool, "open"), \
                    mock.patch.object(api.pool, "close"), mock.patch("newco.mqttauth.refresh"), mock.patch("logging.basicConfig"):
                asyncio.run(go())
            self.assertEqual(started, want, flag)
        self.assertFalse(any(t.name == "notify" for t in threading.enumerate()))


if __name__ == "__main__":
    unittest.main()
