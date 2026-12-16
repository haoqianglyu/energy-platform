"""自动化 A 期 R5b：判定线程和别的写告警的路径同时跑（真连接、真提交）：发布 / 回滚 / 停用、设备移出、关闭告警、现有告警评估；
以及整条路：服务真的起来（开关开 / 关）→ 规则开告警 → 通知循环不发。没设 TEST_DB_DSN 时跳过。"""
import json
import os
import signal
import threading
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from newco import api
from newco import diag_task as DT
from newco import rule_schema as S
from newco.automation import __main__ as service
from newco.automation import notify_loop, rules_loop as L
from tests.test_admin_rules_db import DSN, ConcurrentBase, seen


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class RulesConcurrentTest(ConcurrentBase):
    def setUp(self):
        super().setUp()
        su, self.code = self.su, "zz-" + uuid.uuid4().hex[:8]
        self.dev = su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, managed_by) VALUES (%s, %s, %s, 'zz 压力变送器', 'sensor', 'db') RETURNING id", (self.tenant, self.sid, self.code)).fetchone()[0]
        self.pid = su.execute("INSERT INTO point (tenant_id, device_id, key, unit, expected_interval_s) VALUES (%s, %s, 'p_outlet', 'MPa', 60) RETURNING id", (self.tenant, self.dev)).fetchone()[0]

        def clean():
            with su.transaction():
                su.execute("SET LOCAL session_replication_role = replica")
                ids = [r[0] for r in su.execute("SELECT id FROM alarm WHERE subject = %s", (self.code,))]
                for t in ("notify_delivery", "notify_task", "notification", "alarm_event"):
                    su.execute(f"DELETE FROM {t} WHERE alarm_id = ANY(%s)", (ids,))
                su.execute("DELETE FROM alarm WHERE id = ANY(%s)", (ids,))
                su.execute("DELETE FROM telemetry WHERE point_id = %s", (self.pid,))
                su.execute("DELETE FROM point WHERE id = %s", (self.pid,))
                su.execute("DELETE FROM device WHERE id = %s", (self.dev,))
                su.execute("DELETE FROM auto_heartbeat")
        self.addCleanup(clean)
        self.put(0.5)
        self.name = su.execute("SELECT name FROM auto_rule WHERE id = %s", (self.rid,)).fetchone()[0]
        self.version(self.content())

    # ---------- 夹具 ----------
    def content(self, value=0.6):
        return {"schema": S.SCHEMA, "trigger": {"type": "threshold", "targets": [self.dev], "key": "p_outlet", "op": "<", "value": value},
                "hold": {"for_s": 0, "clear_after_s": 0}, "actions": [{"type": "alarm", "severity": "critical"}]}

    def version(self, content):
        """直接写库发布一版。"""
        with self.su.transaction():
            vid = self.su.execute("INSERT INTO auto_rule_version (rule_id, station_id, seq, content, sentence) SELECT %s, %s, coalesce(max(seq), 0) + 1, %s, 'zz' FROM auto_rule_version WHERE rule_id = %s RETURNING id",
                                  (self.rid, self.sid, json.dumps(content), self.rid)).fetchone()[0]
            self.su.execute("UPDATE auto_rule SET status = 'enabled', published_id = %s, draft = %s WHERE id = %s", (vid, json.dumps(content), self.rid))

    def put(self, value):
        self.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) VALUES (clock_timestamp(), %s, %s, %s, 'GOOD', 'GOOD')", (self.tenant, self.pid, value))

    def connect(self, name="zz-loop", role="newco_auto"):
        import psycopg
        c = psycopg.connect(DSN, autocommit=True, application_name=name, options="-c lock_timeout=10s")
        c.execute(f"SET ROLE {role}")
        return c

    def tick(self):
        with self.connect() as c:
            L.tick(c, 600, 0.05)

    def alarms(self):
        return self.su.execute("SELECT id, ended_at IS NULL, closed_at IS NOT NULL FROM alarm WHERE rule = %s ORDER BY id", (f"ur_{self.rid}",)).fetchall()

    def state(self):
        return self.su.execute("SELECT phase, alarm_id FROM auto_rule_state WHERE rule_id = %s", (self.rid,)).fetchone()

    def waiting(self, app):
        end = time.monotonic() + 10
        while time.monotonic() < end:
            if self.su.execute("SELECT count(*) FROM pg_stat_activity WHERE application_name = %s AND wait_event_type = 'Lock'", (app,)).fetchone()[0]:
                return
            time.sleep(0.02)
        self.fail(f"{app} 没有等锁，并发没造出来")

    def both_orders(self, call, want=(200, 201)):
        """接口写和判一轮撞在一起，两种先后各跑一次；返回后面那一轮之前的样子由调用方看。call() 返回（方法, 路径, 请求体）。
        先后一：判到一半（已经读完规则），接口来了 → 接口等这一轮写完。先后二：接口的事务还没提交，判定来了 → 判定等它提交。"""
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import auth
        app = "zz-api-" + uuid.uuid4().hex[:6]

        def go(pool):
            cl = TestClient(api.app)
            cl.cookies.set(auth.COOKIE, self.tok)
            method, path, body = call()
            return cl.request(method, path, json=body)
        for first in ("判定先", "接口先"):
            inside, release = threading.Event(), threading.Event()

            def pause(real, *a, **kw):
                inside.set()
                self.assertTrue(release.wait(20))
                return real(*a, **kw)
            real_inputs, real_commit = L.load_inputs, self.hook()
            with self.subTest(first=first), ConnectionPool(DSN, min_size=2, max_size=2, kwargs={"autocommit": True, "application_name": app}, configure=lambda c: c.execute("SET ROLE newco_api") and None) as pool, \
                    mock.patch.object(api, "pool", pool), mock.patch.dict(os.environ, {"AUTOMATION_RULES": "1", "PROJECT_DEVICE_CONFIG": "1"}), ThreadPoolExecutor(2) as ex:
                if first == "判定先":
                    with mock.patch.object(L, "load_inputs", lambda *a: pause(real_inputs, *a)):
                        t = ex.submit(self.tick)
                        self.assertTrue(inside.wait(10))
                        w = ex.submit(go, pool)
                        try:
                            self.waiting(app)
                        finally:
                            release.set()
                        t.result(20)
                        r = w.result(20)
                else:
                    target, name = real_commit
                    with mock.patch.object(target, name, lambda *a, _r=getattr(target, name), **kw: pause(_r, *a, **kw)):
                        w = ex.submit(go, pool)
                        self.assertTrue(inside.wait(10))
                        t = ex.submit(self.tick)
                        try:
                            self.waiting("zz-loop")
                        finally:
                            release.set()
                        r = w.result(20)
                        t.result(20)
                self.assertIn(r.status_code, want, r.text)
                yield first

    target = None

    def hook(self):
        """接口在哪一步停住：写审计时（拿了锁、改完了、没提交）。"""
        from newco import api_admin_devcfg, api_admin_rule_versions
        return (api_admin_devcfg if self.target == "devcfg" else api_admin_rule_versions), "audit"

    def rule_path(self, what):
        return f"/api/admin/projects/{self.sid}/automation/rules/{self.rid}/{what}"

    # ---------- 和接口 ----------
    def test_disable(self):
        """停用完没有开着的告警、没有残留的计时；撞上的那一轮不会用旧规则重开。"""
        for first in self.both_orders(lambda: ("POST", self.rule_path("disable"), {"reason": "zz"})):
            self.assertEqual(([a[1] for a in self.alarms() if a[1]], self.state()), ([], None), first)
            self.tick()
            self.assertFalse([a for a in self.alarms() if a[1]])
            self.su.execute("UPDATE auto_rule SET status = 'enabled' WHERE id = %s", (self.rid,))
            self.tick()
            self.assertEqual((self.state()[0], len([a for a in self.alarms() if a[1]])), ("active", 1))   # 先开着一条，再换另一种先后

    def test_publish(self):
        """发布一版不再成立的：撞上的那一轮按哪一版判都行，下一轮一定按新的——告警恢复。"""
        def call():
            rev = self.su.execute("UPDATE auto_rule SET draft = %s, draft_rev = draft_rev + 1 WHERE id = %s RETURNING draft_rev", (json.dumps(self.content(0.4)), self.rid)).fetchone()[0]
            return "POST", self.rule_path("publish"), {"draft_rev": rev, **seen(lambda sql, *a: self.su.execute(sql, a).fetchone(), self.rid)}
        for first in self.both_orders(call):
            self.tick()
            self.assertEqual(([a for a in self.alarms() if a[1]], self.state()[0]), ([], "idle"), first)
            self.version(self.content())
            self.tick()
            self.assertEqual(len([a for a in self.alarms() if a[1]]), 1)

    def test_rollback(self):
        self.version(self.content(0.4))
        self.tick()
        self.assertEqual(self.alarms(), [])
        for first in self.both_orders(lambda: ("POST", self.rule_path("rollback"), {"seq": 1, **seen(lambda sql, *a: self.su.execute(sql, a).fetchone(), self.rid)})):
            self.tick()
            self.assertEqual((len([a for a in self.alarms() if a[1]]), self.state()[0]), (1, "active"), first)
            self.version(self.content(0.4))
            self.tick()
            self.assertFalse([a for a in self.alarms() if a[1]])

    def test_device_removed(self):
        self.target = "devcfg"
        for first in self.both_orders(lambda: ("POST", f"/api/admin/config-devices/{self.dev}/remove", {"confirm": self.code, "reason": "zz"})):
            self.assertFalse([a for a in self.alarms() if a[1]], first)
            self.tick()
            self.assertEqual(([a for a in self.alarms() if a[1]], self.state()), ([], None), first)
            self.su.execute("UPDATE device SET status = 'active' WHERE id = %s", (self.dev,))
            self.put(0.5)
            self.tick()
            self.assertEqual(len([a for a in self.alarms() if a[1]]), 1)

    def test_close_against_reopen(self):
        """合并窗口里要重开时正好有人在关：关完就不重开它，另开一条，接着上一条。"""
        self.tick()
        self.put(0.9)
        self.tick()
        (aid, is_open, _), = self.alarms()
        self.assertFalse(is_open)
        self.put(0.5)
        with self.connect("zz-close", "newco_api") as hold, ThreadPoolExecutor(1) as ex:
            with hold.transaction():
                hold.execute("SELECT 1 FROM alarm WHERE id = %s FOR UPDATE", (aid,))
                hold.execute("UPDATE alarm SET closed_at = now(), closed_by = %s, close_reason = 'fixed' WHERE id = %s", (self.uid, aid))
                t = ex.submit(self.tick)
                self.waiting("zz-loop")
            t.result(20)
        got = self.alarms()
        self.assertEqual([a[1:] for a in got], [(False, True), (True, False)])
        self.assertEqual(self.su.execute("SELECT prev_alarm_id FROM alarm WHERE id = %s", (got[1][0],)).fetchone()[0], aid)

    # ---------- 和现有告警评估 ----------
    def test_against_builtin_evaluation(self):
        """两条线程在同一个站上各跑很多轮：现有评估恢复它自己的、不碰规则的；规则线程反过来。都不出错、不互相等死。"""
        from psycopg_pool import ConnectionPool
        builtin = self.su.execute("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at) VALUES (%s, %s, 'zz_builtin', %s, 'info', 'zz', now()) RETURNING id",
                                  (self.tenant, self.sid, self.code)).fetchone()[0]
        self.tick()
        (mine, _, _), = self.alarms()
        real = DT.apply_alarms

        def only_ours(c, ctx, active, open_rows, *a, **kw):   # 只让它管本用例那条，别动演示站别的告警
            return real(c, ctx, {}, {k: v for k, v in open_rows.items() if k[1] == self.code}, *a, **kw)
        with ConnectionPool(DSN, min_size=1, max_size=2, kwargs={"autocommit": True}) as pool, mock.patch.object(DT, "apply_alarms", only_ours), mock.patch.object(DT, "CLEAR_AFTER_S", 0), \
                self.assertNoLogs("automation.rules", "ERROR"), self.assertNoLogs("diag", "ERROR"), ThreadPoolExecutor(2) as ex:
            w = DT.Worker(pool, stations=[(self.tenant, "st-demo-01")])
            jobs = [ex.submit(lambda f=f: [f() for _ in range(15)]) for f in (self.tick, w.run_alarms)]
            for j in jobs:
                j.result(60)
            self.assertEqual(self.alarms(), [(mine, True, False)])
            self.assertEqual(self.su.execute("SELECT repeat_count FROM alarm WHERE id = %s", (mine,)).fetchone()[0], 0)   # 误恢复过的话，规则线程下一轮会重开同一条，这里就不是 0
            self.assertTrue(self.su.execute("SELECT ended_at IS NOT NULL FROM alarm WHERE id = %s", (builtin,)).fetchone()[0])
            self.su.execute("UPDATE alarm SET ended_at = NULL WHERE id = %s", (builtin,))
            self.put(0.9)
            self.tick()
        self.assertEqual((self.alarms(), self.su.execute("SELECT ended_at IS NULL FROM alarm WHERE id = %s", (builtin,)).fetchone()[0]), ([(mine, False, False)], True))

    # ---------- 一个站出错、时钟不准 ----------
    def test_one_station_fails_the_other_is_judged(self):
        """两个站都有越限的规则，其中一个站取数时真的 SQL 报错（事务作废）：另一个照判，心跳照写。两种先后都试。"""
        su, code = self.su, "zz-" + uuid.uuid4().hex[:8]
        other = su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name) SELECT tenant_id, org_unit_id, %s, 'zz 另一个站' FROM station WHERE id = %s RETURNING id", (code, self.sid)).fetchone()[0]
        dev = su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind) VALUES (%s, %s, %s, 'zz', 'sensor') RETURNING id", (self.tenant, other, code)).fetchone()[0]
        pid = su.execute("INSERT INTO point (tenant_id, device_id, key, unit, expected_interval_s) VALUES (%s, %s, 'p_outlet', 'MPa', 60) RETURNING id", (self.tenant, dev)).fetchone()[0]
        rid = su.execute("INSERT INTO auto_rule (tenant_id, station_id, name, draft, draft_rev) VALUES (%s, %s, %s, '{}', 1) RETURNING id", (self.tenant, other, code)).fetchone()[0]

        def clean():
            with su.transaction():
                su.execute("SET LOCAL session_replication_role = replica")
                for t in ("notify_task", "alarm_event"):
                    su.execute(f"DELETE FROM {t} WHERE alarm_id IN (SELECT id FROM alarm WHERE station_id = %s)", (other,))
                for t, k, v in (("alarm", "station_id", other), ("auto_rule_state", "rule_id", rid), ("auto_rule_run", "rule_id", rid), ("auto_rule_version", "rule_id", rid),
                                ("auto_rule", "id", rid), ("telemetry", "point_id", pid), ("point", "id", pid), ("device", "id", dev), ("station", "id", other)):
                    su.execute(f"DELETE FROM {t} WHERE {k} = %s", (v,))
        self.addCleanup(clean)
        su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) VALUES (clock_timestamp(), %s, %s, 0.5, 'GOOD', 'GOOD')", (self.tenant, pid))
        with su.transaction():
            vid = su.execute("INSERT INTO auto_rule_version (rule_id, station_id, seq, content, sentence) VALUES (%s, %s, 1, %s, 'zz') RETURNING id",
                             (rid, other, json.dumps(self.content() | {"trigger": self.content()["trigger"] | {"targets": [dev]}}))).fetchone()[0]
            su.execute("UPDATE auto_rule SET status = 'enabled', published_id = %s WHERE id = %s", (vid, rid))
        real = L.load_inputs
        for bad, good, good_rid in ((self.sid, other, rid), (other, self.sid, self.rid)):
            def inputs(c, sid, *a, _bad=bad):
                return real(c, sid, *a) if sid != _bad else c.execute("SELECT 1/0")
            with self.subTest(bad=bad), mock.patch.object(L, "load_inputs", inputs), self.assertLogs("automation.rules", "ERROR") as logs:
                su.execute("DELETE FROM auto_heartbeat")
                self.tick()
            self.assertEqual(len(logs.records), 1)
            self.assertIn(str(bad), logs.records[0].getMessage())
            self.assertEqual(su.execute("SELECT station_id, count(*) FROM alarm WHERE rule = %s AND ended_at IS NULL GROUP BY 1", (f"ur_{good_rid}",)).fetchall(), [(good, 1)])
            self.assertEqual(su.execute("SELECT count(*) FROM auto_heartbeat").fetchone()[0], 1)

    def test_process_clock_one_hour_fast(self):
        """服务器进程的时钟快一小时：要攒 10 分钟的规则不会提前开，记下的时刻都是库的。"""
        from datetime import datetime as real
        ahead = 3600

        class Fast(real):
            @classmethod
            def now(cls, tz=None):
                return real.fromtimestamp(real.now().timestamp() + ahead, tz)
        self.version(self.content() | {"hold": {"for_s": 600, "clear_after_s": 0}})
        self.tick()   # 准的时钟先判一轮，开始攒时间
        t = time.time
        with mock.patch.object(L, "datetime", Fast, create=True), mock.patch.object(L.rule_core, "datetime", Fast), mock.patch.object(L.rule_data, "datetime", Fast), mock.patch("time.time", lambda: t() + ahead):
            self.tick()
            self.assertEqual((self.state(), self.alarms()), (("pending", None), []))
            self.version(self.content())
            self.tick()
        self.assertEqual(self.state()[0], "active")
        off = self.su.execute("SELECT max(abs(extract(epoch FROM clock_timestamp() - x))) FROM (SELECT started_at x FROM alarm WHERE rule = %(c)s UNION ALL SELECT last_eval_at FROM auto_rule_state WHERE rule_id = %(r)s "
                              "UNION ALL SELECT at FROM auto_rule_run WHERE rule_id = %(r)s UNION ALL SELECT at FROM auto_heartbeat WHERE thread = 'rules') t", {"c": f"ur_{self.rid}", "r": self.rid}).fetchone()[0]
        self.assertLess(off, 60)

    # ---------- 整个服务 ----------
    def serve(self, on):
        """真的起服务，跑到规则线程有过心跳（开）或等两秒（关），再发停止信号。"""
        for s in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, s, signal.getsignal(s))
        self.su.execute("DELETE FROM auto_heartbeat")
        seen = []

        def watch():
            end = time.monotonic() + (15 if on else 2)
            while time.monotonic() < end:
                if self.su2.execute("SELECT count(*) FROM auto_heartbeat").fetchone()[0]:
                    seen.append(1)
                    break
                time.sleep(0.05)
            signal.raise_signal(signal.SIGTERM) if threading.current_thread() is threading.main_thread() else os.kill(os.getpid(), signal.SIGTERM)
        with self.connect("zz-watch", "postgres") as self.su2, mock.patch.object(service, "_connect", self.connect), mock.patch("logging.basicConfig"), \
                mock.patch.dict(os.environ, {"DB_PASSWORD": "x", "ALARM_NOTIFY": "0", "AUTOMATION_RULES": "1" if on else "0"}):
            t = threading.Thread(target=watch, daemon=True)
            t.start()
            self.assertEqual(service.main(), 0)
            t.join(20)
        return bool(seen)

    def test_service_off_then_on(self):
        """开关关：启用着的规则越限了也什么都不写；开：开出告警。"""
        counts = "SELECT (SELECT count(*) FROM auto_rule_state), (SELECT count(*) FROM auto_rule_run), (SELECT count(*) FROM auto_heartbeat), (SELECT count(*) FROM alarm)"
        self.su.execute("DELETE FROM auto_heartbeat")
        was = self.su.execute(counts).fetchone()
        self.assertFalse(self.serve(False))
        self.assertEqual(self.su.execute(counts).fetchone(), was)
        self.assertTrue(self.serve(True))
        self.assertEqual([a[1] for a in self.alarms()], [True])

    def test_never_reaches_a_group(self):
        """规则真的开出来的告警，走完通知循环（开关关、开各一遍，群都订着）：任务标掉，一条投递都没有，没有人去发。"""
        for on, want in ((False, "disabled"), (True, "rule_no_notify")):
            with self.subTest(on=on):
                self.su.execute("UPDATE alarm SET ended_at = now() - interval '1 hour', closed_at = now(), close_reason = 'fixed', closed_by = %s WHERE rule = %s", (self.uid, f"ur_{self.rid}"))
                self.su.execute("DELETE FROM auto_rule_state WHERE rule_id = %s", (self.rid,))
                self.tick()
                aid = self.alarms()[-1][0]
                with self.connect("zz-notify") as c, c.transaction(force_rollback=True), mock.patch.object(notify_loop.notify_wire, "send") as send, mock.patch.object(notify_loop, "FULL_SPAM_GUARD", True):
                    c.execute("RESET ROLE")
                    c.execute("UPDATE notify_task SET status = 'skipped' WHERE status = 'pending' AND alarm_id <> %s", (aid,))
                    c.execute("UPDATE notify_delivery SET status = 'skipped' WHERE status IN ('queued', 'held', 'sending')")
                    c.execute("UPDATE station SET simulated = false WHERE id = %s", (self.sid,))
                    for fb in (True, False):
                        ch = c.execute("INSERT INTO notify_channel (name, kind, owner_kind, url_enc, url_tail, url_hash, enabled, is_fallback, verified_at) VALUES ('zz', 'wecom', 'platform', 'e', 'abcd', %s, true, %s, now()) RETURNING id",
                                       (uuid.uuid4().bytes, fb)).fetchone()[0]
                        c.execute("INSERT INTO notify_subscription (channel_id) VALUES (%s)", (ch,))
                    self.assertEqual(c.execute("SELECT status FROM notify_task WHERE alarm_id = %s", (aid,)).fetchall(), [("pending",)])   # 真的排上队了
                    c.execute("SET ROLE newco_auto")
                    notify_loop.tick(c, on, set(), threading.Event(), b"k" * 32, "https://example.invalid")
                    c.execute("RESET ROLE")
                    self.assertEqual(c.execute("SELECT status, reason FROM notify_task WHERE alarm_id = %s", (aid,)).fetchall(), [("skipped", want)])
                    self.assertEqual(c.execute("SELECT count(*) FROM notify_delivery WHERE alarm_id = %s OR status = 'queued'", (aid,)).fetchone()[0], 0)
                    send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
