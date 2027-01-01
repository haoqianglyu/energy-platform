"""自动化 A 期 R5b：规则判定循环（newco/automation/rules_loop.py）。规则走接口发布，判定以 newco_auto 的身份跑（顺带验证 99zze 的授权够用）。
库用例在一个回滚的事务里，now() 不动：过了几秒 = 把状态、告警、运行记录的时间往前挪几秒。没设 TEST_DB_DSN 时跳过。"""
import json
import os
import random
import re
import signal
import threading
import unittest
import uuid
from datetime import timedelta
from pathlib import Path
from unittest import mock

import yaml

from newco import api  # noqa: F401 —— 先加载 api，再取别的路由模块（它们互相引用）
from newco import rule_core as C
from newco.automation import __main__ as service
from newco.automation import notify_loop, rules_loop as L
from newco.diag_task import ALARM_STATION_LOCK, LOCK_ALARM, LOCK_DIAG, LOCK_LIFECYCLE
from tests.test_admin_rules_db import DSN, RulesApiBase

ROOT = Path(__file__).resolve().parent.parent


class WiringTest(unittest.TestCase):
    def test_lock_and_clock(self):
        self.assertEqual(len({L.LOCK_RULES, notify_loop.LOCK_NOTIFY_SEND, LOCK_DIAG, LOCK_ALARM, LOCK_LIFECYCLE}), 5)
        src = Path(L.__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"datetime\.now|utcnow|time\.time\(", src))   # 判定时刻只用库的 now()

    def test_compose(self):
        env = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"]["automation"]["environment"]
        self.assertEqual(env["AUTOMATION_RULES"], "${AUTOMATION_RULES:-0}")

    def started(self, on):
        for s in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, s, signal.getsignal(s))
        ran, both = [], threading.Barrier(2 if on else 1, timeout=5)

        def run(name):
            def f(stop, *a):
                ran.append(name)
                both.wait()
                if name == "notify":
                    os.kill(os.getpid(), signal.SIGTERM)
                stop.wait(5)
            return f
        with mock.patch.dict(os.environ, {"DB_PASSWORD": "x", "ALARM_NOTIFY": "0", "AUTOMATION_RULES": "1" if on else "0"}), mock.patch("logging.basicConfig"), \
                mock.patch.object(notify_loop, "run", run("notify")), mock.patch.object(L, "run", run("rules")):
            self.assertEqual(service.main(), 0)
        return sorted(ran)

    def test_thread_only_when_switched_on(self):
        self.assertEqual(self.started(False), ["notify"])
        self.assertEqual(self.started(True), ["notify", "rules"])

    def test_dead_rules_thread_ends_process(self):
        for s in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, s, signal.getsignal(s))
        with mock.patch.dict(os.environ, {"DB_PASSWORD": "x", "ALARM_NOTIFY": "0", "AUTOMATION_RULES": "1"}), mock.patch("logging.basicConfig"), \
                mock.patch.object(notify_loop, "run", lambda stop, *a: stop.wait(5)), mock.patch.object(L, "run", lambda *a: None), self.assertLogs("automation", "ERROR") as cm:
            t = threading.Timer(10, signal.raise_signal, (signal.SIGTERM,))   # 没发现线程死掉时别挂住测试
            t.daemon = True
            t.start()
            self.addCleanup(t.cancel)
            self.assertEqual(service.main(), 1)
        self.assertIn("rules", cm.output[0])


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class LoopTest(RulesApiBase):
    def setUp(self):
        super().setUp()
        self.pid = self.q("SELECT id FROM point WHERE device_id = %s AND key = 'p_outlet'", self.dev)[0]
        self.su.execute("UPDATE point SET expected_interval_s = 1 WHERE id = %s", (self.pid,))

    # ---------- 夹具 ----------
    def make(self, name="zz 压力低", for_s=0, clear_after_s=0, content=None, **kw):
        c = content or {**self.content(**kw), "hold": {"for_s": for_s, "clear_after_s": clear_after_s}}
        rid = self.create(name, c, "A")["id"]
        self.req("A", "POST", f"/rules/{rid}/publish", {"draft_rev": 1}, 201)
        return rid

    def put(self, value, age=1, quality="GOOD", pid=None, clear=True):
        """最新一条读数。"""
        pid = pid or self.pid
        if clear:
            self.su.execute("DELETE FROM telemetry WHERE point_id = %s", (pid,))
        if value is not None:
            self.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) VALUES (now() - make_interval(secs => %s), %s, %s, %s, %s, 'GOOD')",
                            (age, self.t1, pid, value, quality))

    def later(self, s):
        """过 s 秒。"""
        for t, cols in (("auto_rule_state", "cond_since clear_since unknown_since last_eval_at"), ("alarm", "started_at ended_at closed_at"), ("auto_rule_run", "at")):
            where = "WHERE rule LIKE 'ur\\_%%'" if t == "alarm" else ""
            self.su.execute(f"UPDATE {t} SET " + ", ".join(f"{c} = {c} - make_interval(secs => %(s)s)" for c in cols.split()) + " " + where, {"s": s})

    def tick(self, n=1, every=10):
        for i in range(n):
            if i:
                self.later(every)
            self.su.execute("SET LOCAL ROLE newco_auto")
            try:
                L.tick(self.su, 600, 0.05)
            finally:
                self.su.execute("RESET ROLE")

    def alarms(self, rid):
        return self.su.execute("SELECT id, subject, ended_at IS NULL FROM alarm WHERE rule = %s ORDER BY id", (f"ur_{rid}",)).fetchall()

    def kinds(self, rid):
        return [r[0] for r in self.su.execute("SELECT kind FROM auto_rule_run WHERE rule_id = %s ORDER BY id", (rid,))]

    def phase(self, rid, subject="zz-pt"):
        r = self.q("SELECT phase FROM auto_rule_state WHERE rule_id = %s AND subject = %s", rid, subject)
        return r and r[0]

    # ---------- 开、恢复 ----------
    def test_fire_and_clear(self):
        rid = self.make(for_s=30, clear_after_s=20, clear=0.62)
        self.put(0.7)
        self.tick()
        self.assertEqual((self.phase(rid), self.alarms(rid)), ("idle", []))
        self.put(0.523456)
        self.later(10)
        self.tick(3)
        self.assertEqual((self.phase(rid), self.alarms(rid)), ("pending", []))
        self.later(10)
        self.tick()
        (aid, _, _), = self.alarms(rid)
        row = self.q("SELECT station_id, tenant_id, subject, severity, title, module, device_id, value, threshold, suppressed, descr FROM alarm WHERE id = %s", aid)
        self.assertEqual(row[:10], (self.s1, self.t1, "zz-pt", "critical", "zz 压力低", "automation", self.dev, 0.523456, 0.6, False))
        self.assertEqual(row[10].split("规则：")[0], "zz 压力变送器，出口压力 0.5235 MPa。")
        self.assertIn("低于 0.6 MPa，连续 30 秒", row[10])
        self.assertEqual(self.q("SELECT phase, alarm_id, last_values ->> 'value' FROM auto_rule_state WHERE rule_id = %s", rid), ("active", aid, "0.523456"))
        run = self.q("SELECT kind, alarm_id, subject, detail ->> 'value' FROM auto_rule_run WHERE rule_id = %s", rid)
        self.assertEqual(run, ("fired", aid, "zz-pt", "0.523456"))
        seen = self.req("viewer", "GET", f"/api/alarms?station_id={self.s1}", want=200).json()["items"]
        self.assertEqual([a["rule_name"] for a in seen if a["id"] == str(aid)], ["zz 压力低"])
        self.later(10)
        self.put(0.61)      # 过了触发值、没到恢复值：不算恢复
        self.tick(5)
        self.assertEqual(self.phase(rid), "active")
        self.put(0.63)
        self.later(10)
        self.tick(2)
        self.assertEqual(self.phase(rid), "clearing")
        self.later(10)
        self.tick()
        self.assertEqual((self.phase(rid), self.alarms(rid), self.kinds(rid)), ("idle", [(aid, "zz-pt", False)], ["fired", "cleared"]))
        self.assertIsNone(self.q("SELECT alarm_id FROM auto_rule_state WHERE rule_id = %s", rid)[0])
        self.assertEqual([r[0] for r in self.su.execute("SELECT kind FROM alarm_event WHERE alarm_id = %s ORDER BY id", (aid,))], ["triggered", "recovered"])

    def test_merge_window(self):
        """恢复后 10 分钟内再触发：重开原来那条；关掉了的或过了 10 分钟：新开一条。"""
        rid = self.make()

        def once():
            self.put(0.5)
            self.tick()
            self.put(0.7)
            self.later(10)
            self.tick()
            return [a[0] for a in self.alarms(rid)]
        one = once()
        self.later(500)
        self.assertEqual(once(), one)
        self.later(700)
        two = once()
        self.assertEqual(len(two), 2)
        self.su.execute("UPDATE alarm SET closed_at = now(), closed_by = %s, close_reason = 'fixed' WHERE id = %s", (self.uid["A"], two[1]))
        self.later(10)
        three = once()
        self.assertEqual((len(three), self.q("SELECT prev_alarm_id FROM alarm WHERE id = %s", three[2])[0]), (3, two[1]))

    def test_maintenance_window(self):
        rid = self.make()
        self.su.execute("INSERT INTO maintenance_window (tenant_id, station_id, reason, starts_at, ends_at, planned_ends_at, created_by_login) VALUES (%s, %s, 'zz', now() - interval '1 hour', now() + interval '1 hour', now() + interval '1 hour', 'zz')", (self.t1, self.s1))
        self.put(0.5)
        self.tick()
        self.assertEqual((self.kinds(rid), self.q("SELECT suppressed FROM alarm WHERE rule = %s", f"ur_{rid}")[0]), (["suppressed"], True))

    # ---------- 判不了 ----------
    def test_low_freq_gateway_uses_its_period(self):
        """登记过周期的低频网关：3 倍周期内照判，超过才算离线（99zzr 视图 gateway_live）。"""
        gw = "zz-gw-" + uuid.uuid4().hex[:6]
        self.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name, low_freq_period_s) VALUES (%s, %s, %s, 'zz', 60)", (gw, self.t1, self.s1))
        self.su.execute("UPDATE device SET gateway_id = %s WHERE id = %s", (gw, self.dev))
        self.su.execute("UPDATE point SET expected_interval_s = 120 WHERE id = %s", (self.pid,))
        rid = self.make()
        self.put(0.5, age=200)      # 点本身还没过期（3 × 120 秒），网关过了 3 × 60 秒
        self.tick()
        self.assertEqual((self.alarms(rid), self.kinds(rid)), ([], ["skipped_unknown"]))
        self.put(0.5, age=100)
        self.later(10)
        self.tick()
        self.assertEqual(len(self.alarms(rid)), 1)

    def test_gateway_offline_neither_opens_nor_clears(self):
        gw = "zz-gw-" + uuid.uuid4().hex[:6]
        self.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name) VALUES (%s, %s, %s, 'zz')", (gw, self.t1, self.s1))
        self.su.execute("UPDATE device SET gateway_id = %s WHERE id = %s", (gw, self.dev))

        def batch(age):
            self.su.execute("DELETE FROM ingest_batch WHERE gateway_id = %s", (gw,))
            self.su.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, n_rows, ts_recv) VALUES (%s, %s, gen_random_uuid(), 1, 1, 1, now() - make_interval(secs => %s))", (self.t1, gw, age))
        rid = self.make()
        batch(40)
        self.put(0.5)
        self.tick()
        self.assertEqual((self.alarms(rid), self.kinds(rid)), ([], ["skipped_unknown"]))
        batch(20)
        self.later(10)
        self.tick()
        self.assertEqual(len(self.alarms(rid)), 1)
        self.put(0.7)
        batch(40)
        self.later(10)
        self.tick(5)
        self.assertTrue(self.alarms(rid)[0][2])
        self.assertEqual(self.kinds(rid), ["skipped_unknown", "fired"])   # 10 分钟内同一个对象只记一条
        batch(1)
        self.later(10)
        self.tick()
        self.assertFalse(self.alarms(rid)[0][2])
        batch(40)
        self.later(700)
        self.tick()
        self.assertEqual(self.kinds(rid), ["skipped_unknown", "fired", "cleared", "skipped_unknown"])

    def test_bad_stale_and_odd_values(self):
        rid = self.make()
        for v, age, q in ((0.5, 1, "BAD_OPEN"), (0.5, 61, "GOOD"), (None, 0, ""), (float("nan"), 1, "GOOD"), (float("-inf"), 1, "GOOD")):
            with self.subTest(v=v, age=age, q=q):
                self.put(v, age, q)
                self.tick()
                self.assertEqual((self.alarms(rid), self.q("SELECT unknown_since IS NULL FROM auto_rule_state WHERE rule_id = %s", rid)[0]), ([], False))

    def test_slow_reading_is_looked_up_far_enough(self):
        """900 秒一报的读数，最新一条在 1000 秒前：照样判得出（只看 10 分钟会一直判不了）。"""
        self.su.execute("UPDATE point SET expected_interval_s = 900 WHERE id = %s", (self.pid,))
        rid = self.make()
        self.put(0.5, 1000)
        self.tick()
        self.assertEqual(len(self.alarms(rid)), 1)

    def test_data_gap(self):
        rid = self.make(content={**self.content(), "trigger": {"type": "data_gap", "targets": [self.dev], "gap_s": 3600}, "hold": {"for_s": 0, "clear_after_s": 0}})
        self.put(0.7, 3500)
        self.tick()
        self.assertEqual(self.alarms(rid), [])
        self.put(0.7, 3700)
        self.put(0.7, 5, "BAD_OPEN", clear=False)   # 还在报、但都不是好数据：照样算断了
        self.later(10)
        self.tick()
        self.assertEqual(self.q("SELECT descr FROM alarm WHERE rule = %s", f"ur_{rid}")[0], "zz 压力变送器。规则：zz 压力变送器超过 1 小时没有数据")
        short = self.make("zz 断 2 分钟", content={**self.content(), "trigger": {"type": "data_gap", "targets": [self.dev], "gap_s": 120}, "hold": {"for_s": 0}})
        self.put(0.7, 200)
        self.later(10)
        self.tick()
        self.assertEqual(self.q("SELECT descr, value, threshold FROM alarm WHERE rule = %s", f"ur_{short}"), ("zz 压力变送器，已经 3 分钟没有数据。规则：zz 压力变送器超过 2 分钟没有数据", 200, 120))

    # ---------- 各种开始方式 ----------
    def test_running_by_signal_or_meter(self):
        comp = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, rated) VALUES (%s, %s, 'zz-c', 'zz 空压机', 'compressor', '{\"rated_kw\": 100}') RETURNING id", self.t1, self.s1)[0]
        meter = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, measures_device_id) VALUES (%s, %s, 'zz-m', 'zz 电表', 'meter', %s) RETURNING id", self.t1, self.s1, comp)[0]
        kw = self.q("INSERT INTO point (tenant_id, device_id, key, unit, expected_interval_s) VALUES (%s, %s, 'p_total', 'kW', 1) RETURNING id", self.t1, meter)[0]
        rid = self.make(content={**self.content(), "trigger": {"type": "state_change", "targets": [comp], "to": "running"}, "hold": {"for_s": 0, "clear_after_s": 0}})

        def is_open():
            self.later(10)
            self.tick()
            return any(a[2] for a in self.alarms(rid))
        self.put(4.9, pid=kw)
        self.assertFalse(is_open())
        self.put(5, pid=kw)      # 5% 额定功率起算运行，同诊断
        self.assertTrue(is_open())
        self.put(None, pid=kw)   # 电表没数：判不了，保持
        self.assertTrue(is_open())
        gw = "zz-gw-" + uuid.uuid4().hex[:6]
        self.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name) VALUES (%s, %s, %s, 'zz')", (gw, self.t1, self.s1))
        self.su.execute("UPDATE device SET gateway_id = %s WHERE id = %s", (gw, meter))
        self.put(0, pid=kw)      # 电表的网关断了：它最后那条不算数，保持
        self.assertTrue(is_open())
        run = self.q("INSERT INTO point (tenant_id, device_id, key, expected_interval_s) VALUES (%s, %s, 'run', 1) RETURNING id", self.t1, comp)[0]
        self.put(0, pid=run)     # 有自己的运行信号就不看电表
        self.assertFalse(is_open())
        self.put(1, pid=run)
        self.assertTrue(is_open())

    def test_average(self):
        rid = self.make(agg="avg", window_s=60)
        self.put(0.5)
        self.tick()
        self.assertEqual((self.alarms(rid), self.kinds(rid)), ([], ["skipped_unknown"]))   # 窗口里数据不到一半
        self.su.execute("DELETE FROM telemetry WHERE point_id = %s", (self.pid,))
        self.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) SELECT now() - make_interval(secs => i), %s, %s, CASE WHEN i %% 2 = 0 THEN 0.4 ELSE 0.7 END, 'GOOD', 'GOOD' "
                        "FROM generate_series(0, 59) i", (self.t1, self.pid))
        self.later(10)
        self.tick()
        self.assertAlmostEqual(self.q("SELECT value FROM alarm WHERE rule = %s", f"ur_{rid}")[0], 0.55)
        self.su.execute("UPDATE telemetry SET value = 9, quality = 'BAD_OPEN' WHERE point_id = %s AND time < now() - interval '40 seconds'", (self.pid,))   # 坏数据不进平均
        rid = self.make("zz 再来", agg="avg", window_s=60)
        self.later(10)
        self.tick()
        self.assertAlmostEqual(self.q("SELECT value FROM alarm WHERE rule = %s", f"ur_{rid}")[0], 0.55, 1)

    def test_average_at_the_limit(self):
        """读数停在触发值上不动：库里求平均带浮点尾数，不能因此算「低于」「高于」。"""
        for v, w, op in ((0.6, 300, "<"), (0.7, 60, ">"), (7.1, 60, ">"), (0.8, 60, "<")):
            with self.subTest(v=v):
                self.su.execute("DELETE FROM telemetry WHERE point_id = %s", (self.pid,))
                self.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) SELECT now() - make_interval(secs => i), %s, %s, %s, 'GOOD', 'GOOD' FROM generate_series(0, %s) i",
                                (self.t1, self.pid, v, w - 1))
                rid = self.make(f"zz 平均 {v}", agg="avg", window_s=w, op=op, value=v)
                self.tick()
                self.assertEqual((self.alarms(rid), self.phase(rid)), ([], "idle"))

    def test_new_version_updates_open_alarm(self):
        """告警开着时发布新版本：级别、标题、说明跟上，当时的读数不动；不是每轮都写。"""
        rid = self.make()
        self.put(0.5)
        self.tick()
        new = {**self.content(value=0.55), "hold": {"for_s": 0}, "actions": [{"type": "alarm", "severity": "info", "title": "zz 新标题"}]}
        self.req("A", "PUT", f"/rules/{rid}/draft", {"draft_rev": 2, "content": new}, 200)
        self.req("A", "POST", f"/rules/{rid}/publish", {"draft_rev": 3}, 201)
        self.later(10)
        self.tick()
        row = self.q("SELECT severity, title, value, ended_at IS NULL, descr FROM alarm WHERE rule = %s", f"ur_{rid}")
        self.assertEqual(row[:4], ("info", "zz 新标题", 0.5, True))
        self.assertIn("低于 0.55 MPa", row[4])
        self.su.execute("UPDATE alarm SET title = 'zz 手改' WHERE rule = %s", (f"ur_{rid}",))
        self.later(10)
        self.tick()
        self.assertEqual(self.q("SELECT title FROM alarm WHERE rule = %s", f"ur_{rid}")[0], "zz 手改")

    def test_heartbeat_stops_when_nothing_is_judged(self):
        """一条都没判成（例如授权没跑上）不写心跳；没有规则要判、或有一条判成了，照写。"""
        def beat():
            self.su.execute("DELETE FROM auto_heartbeat")
            self.tick()
            return self.q("SELECT count(*) FROM auto_heartbeat")[0]
        self.assertEqual(beat(), 1)
        rid = self.make()
        with mock.patch.object(L, "load_inputs", side_effect=RuntimeError("zz")), self.assertLogs("automation.rules", "ERROR"):
            self.assertEqual(beat(), 0)
        with mock.patch.object(L, "eval_rule", side_effect=RuntimeError("zz")), self.assertLogs("automation.rules", "ERROR"):
            self.assertEqual(beat(), 0)
        self.make("zz 二")
        real = L.eval_rule
        with mock.patch.object(L, "eval_rule", lambda c, st, r, *a: real(c, st, r, *a) if r.id != rid else 1 / 0), self.assertLogs("automation.rules", "ERROR"):
            self.assertEqual(beat(), 1)

    def test_schedule_whole_station(self):
        at = self.q("SELECT to_char(now() AT TIME ZONE timezone, 'HH24:MI') FROM station WHERE id = %s", self.s1)[0]
        rid = self.make(content={**self.content(), "trigger": {"type": "schedule", "at": at}, "hold": {"for_s": 0}})
        self.tick()
        self.assertEqual(self.q("SELECT subject, device_id, title, value FROM alarm WHERE rule = %s", f"ur_{rid}"), ("", None, "zz 压力低", None))

    def test_calendar(self):
        """项目例外日盖过法定节假日。"""
        tz = L.ZoneInfo(self.q("SELECT timezone FROM station WHERE id = %s", self.s1)[0])
        today = self.q("SELECT (now() AT TIME ZONE %s)::date", tz.key)[0]
        self.su.execute("DELETE FROM cn_calendar")
        self.su.execute("INSERT INTO cn_calendar (day, kind) VALUES (%s, 'holiday'), (%s, 'workday')", (today, today + timedelta(days=9)))
        cal = L.load_calendar(self.su, self.s1, tz)
        self.assertEqual((cal.holidays, cal.exceptions, cal.is_workday(today)), ({today: "holiday"}, {}, False))
        self.su.execute("INSERT INTO auto_calendar_day (station_id, day, kind) VALUES (%s, %s, 'on'), (%s, %s, 'off')", (self.s1, today, self.s2, today))
        self.su.execute("INSERT INTO cn_calendar (day, kind) VALUES (%s, 'holiday'), (%s, 'holiday')", (today - timedelta(days=1), today + timedelta(days=1)))
        self.assertEqual(set(L.load_calendar(self.su, self.s1, tz).holidays), {today + timedelta(days=i) for i in (-1, 0, 1)})   # 昨天也要：跨零点的时段算在开始那天
        self.assertTrue(L.load_calendar(self.su, self.s1, tz).is_workday(today))

    # ---------- 和别处一起 ----------
    def test_device_removed_or_dropped_from_rule(self):
        two = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind) VALUES (%s, %s, 'zz-p2', 'zz 二号', 'sensor') RETURNING id", self.t1, self.s1)[0]
        p2 = self.q("INSERT INTO point (tenant_id, device_id, key, unit, expected_interval_s) VALUES (%s, %s, 'p_outlet', 'MPa', 1) RETURNING id", self.t1, two)[0]
        rid = self.make(targets=[self.dev, two])
        self.put(0.5)
        self.put(0.5, pid=p2)
        self.tick()
        self.assertEqual({a[1:] for a in self.alarms(rid)}, {("zz-pt", True), ("zz-p2", True)})
        quiet = self.make("zz 没触发的", targets=[two], value=0.1)
        self.tick()
        self.assertEqual(self.phase(quiet, "zz-p2"), "idle")
        self.req("A", "PUT", f"/rules/{rid}/draft", {"draft_rev": 2, "content": {**self.content(), "hold": {"for_s": 0}}}, 200)   # 新版本不管二号了
        self.req("A", "POST", f"/rules/{rid}/publish", {"draft_rev": 3}, 201)
        self.later(10)
        self.tick()
        self.assertEqual((dict((a[1], a[2]) for a in self.alarms(rid)), self.phase(rid, "zz-p2")), ({"zz-pt": True, "zz-p2": False}, None))
        self.assertEqual(self.q("SELECT detail FROM auto_rule_run WHERE rule_id = %s AND kind = 'cleared'", rid)[0], {"reason": "target_removed"})
        self.su.execute("UPDATE device SET status = 'retired' WHERE id = %s", (self.dev,))
        self.later(10)
        self.tick()
        self.assertEqual((dict((a[1], a[2]) for a in self.alarms(rid)), self.phase(rid)), ({"zz-pt": False, "zz-p2": False}, None))
        self.su.execute("UPDATE device SET status = 'retired' WHERE id = %s", (two,))
        self.later(10)
        self.tick()
        self.assertIsNone(self.phase(quiet, "zz-p2"))   # 没开着告警的，状态也清掉

    def test_alarm_table_wins(self):
        """告警在别处结束了：从头计时再开，不当它还开着；告警开着、状态丢了：接着管，不重复开。"""
        rid = self.make(for_s=20)
        self.put(0.5)
        self.tick(3)
        (aid, _, _), = self.alarms(rid)
        self.su.execute("UPDATE alarm SET ended_at = now() WHERE id = %s", (aid,))
        self.later(10)
        self.tick()
        self.assertEqual((self.phase(rid), self.alarms(rid)), ("pending", [(aid, "zz-pt", False)]))
        self.later(10)
        self.tick(2)
        self.assertEqual(self.alarms(rid), [(aid, "zz-pt", True)])
        self.su.execute("DELETE FROM auto_rule_state WHERE rule_id = %s", (rid,))
        self.later(10)
        self.tick()
        self.assertEqual((self.alarms(rid), self.q("SELECT phase, alarm_id FROM auto_rule_state WHERE rule_id = %s", rid)), ([(aid, "zz-pt", True)], ("active", aid)))
        self.put(0.7)
        self.later(10)
        self.tick()
        self.assertFalse(self.alarms(rid)[0][2])

    def test_disabled_rule_and_builtin_alarms_left_alone(self):
        rid = self.make()
        self.put(0.5)
        builtin = self.q("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at) VALUES (%s, %s, 'point_stale', 'zz-pt', 'warning', 'zz', now()) RETURNING id", self.t1, self.s1)[0]
        self.req("A", "POST", f"/rules/{rid}/disable", {"reason": "zz"}, 200)
        self.tick()
        self.assertEqual((self.alarms(rid), self.phase(rid), self.q("SELECT ended_at FROM alarm WHERE id = %s", builtin)[0]), ([], None, None))
        other = self.make("zz 还启用的")   # 同一个站还有启用的规则，这个站照判，停用的那条仍然不判
        self.tick()
        self.assertEqual((len(self.alarms(other)), self.alarms(rid)), (1, []))

    def test_station_lock_before_reading(self):
        """先拿站锁再读规则：不然停用、移出刚结束的告警会被这一轮用旧规则重开。"""
        self.make()
        real, held = L.load_rules, []

        def spy(c, sid):
            held.append(self.q("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND granted AND pid = pg_backend_pid() AND classid = %s AND objid = %s", ALARM_STATION_LOCK, sid)[0])
            return real(c, sid)
        with mock.patch.object(L, "load_rules", spy), mock.patch.object(L, "lock_alarm_eval", wraps=L.lock_alarm_eval) as lock:   # 发布也拿过这把锁、事务没结束还在手里，所以也看有没有去拿
            self.tick()
        self.assertEqual((held, [x.args[1] for x in lock.call_args_list]), ([1], [self.s1]))

    def test_one_bad_rule_does_not_stop_others(self):
        bad, good = self.make("zz 坏的"), self.make("zz 好的")
        self.put(0.5)
        real = L.alarm_write.open_or_reopen

        def flaky(c, ctx, rule, *a):
            real(c, ctx, rule, *a)
            if rule == f"ur_{bad}":
                c.execute("SELECT 1 / 0")   # 写了一半再出错：这条规则的全部退回
        with mock.patch.object(L.alarm_write, "open_or_reopen", flaky), self.assertLogs("automation.rules", "ERROR"):
            self.tick()
        self.assertEqual((self.alarms(bad), self.kinds(bad), self.phase(bad), len(self.alarms(good))), ([], [], None, 1))
        self.assertIsNotNone(self.q("SELECT at FROM auto_heartbeat WHERE thread = 'rules'"))

    # ---------- 计时状态存库 ----------
    def test_stored_state_equals_memory(self):
        """随机序列：状态每轮存库再读出来，和一直留在内存里判的结果一轮不差（越限、好、判不了、停一阵、换版本）。"""
        rnd, n = random.Random(68), 0
        for for_s, clear_s in ((30, 20), (0, 30), (90, 0)):
            rid = self.make(f"zz 随机 {for_s}", for_s=for_s, clear_after_s=clear_s)
            content = self.q("SELECT v.content FROM auto_rule r JOIN auto_rule_version v ON v.id = r.published_id WHERE r.id = %s", rid)[0]
            mem, t, rev = C.State(), 0, 2
            base = self.q("SELECT now()")[0]
            for i in range(400):
                gap = rnd.choice([10] * 12 + [60, 61, 70, 200])
                t += gap
                self.later(gap)
                if i % 12 == 0 or rnd.random() < 0.25:
                    v, q = rnd.choice([(0.5, "GOOD"), (0.5, "GOOD"), (0.7, "GOOD"), (0.5, "BAD_OPEN")])
                    self.put(v, quality=q)
                if rnd.random() < 0.02:
                    self.req("A", "PUT", f"/rules/{rid}/draft", {"draft_rev": rev, "content": content}, 200)
                    self.req("A", "POST", f"/rules/{rid}/publish", {"draft_rev": rev + 1}, 201)
                    rev += 2
                vid = self.q("SELECT published_id FROM auto_rule WHERE id = %s", rid)[0]
                unit = C.Unit({"p_outlet": C.Reading(v, q, 1, 1 if q == "GOOD" else None, 1)})
                mem, ev = C.step(content, self.dev, mem, C.Inputs({self.dev: unit}, C.Calendar(L.ZoneInfo("Asia/Shanghai")), 600), base + timedelta(seconds=t), vid)
                before = self.kinds(rid)
                self.tick()
                got = [k for k in self.kinds(rid)[len(before):] if k != "skipped_unknown"]
                self.assertEqual(got, [{"fire": "fired", "clear": "cleared"}[e.kind] for e in ev if e.kind != "unknown"], (for_s, i))
                self.assertEqual(self.phase(rid), mem.phase, (for_s, i))
                n += len(got)
        self.assertGreater(n, 20)   # 真的开过、恢复过

    def test_writes_only_when_needed(self):
        rid = self.make()
        self.put(0.7)

        def at():
            return self.q("SELECT last_eval_at = now() FROM auto_rule_state WHERE rule_id = %s", rid)[0]
        self.tick()
        self.later(50)
        self.tick()
        self.assertFalse(at())
        self.later(10)
        self.tick()
        self.assertTrue(at())

    def test_purge(self):
        rid = self.make()
        self.su.execute("INSERT INTO auto_rule_run (rule_id, version_id, station_id, kind, at) SELECT id, published_id, station_id, 'fired', now() - d * interval '1 day' FROM auto_rule, unnest(ARRAY[179, 181, 200]) d WHERE id = %s", (rid,))
        today = self.q("SELECT now()::date")[0]
        with mock.patch.object(L, "PURGE_BATCH", 1):
            self.assertIsNone(L.purge_daily(self.su, None))
        self.assertEqual(L.purge_daily(self.su, None), today)
        self.assertEqual(len(self.kinds(rid)), 1)

    def test_grants_are_narrow(self):
        from psycopg import errors
        aid = self.q("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at) VALUES (%s, %s, 'zz', '', 'info', 'zz', now()) RETURNING id", self.t1, self.s1)[0]
        self.su.execute("SET LOCAL ROLE newco_auto")
        for sql in ("UPDATE alarm SET acked_at = now() WHERE id = %s", "UPDATE alarm SET closed_at = now() WHERE id = %s", "UPDATE alarm SET assignee_id = 1 WHERE id = %s",
                    "UPDATE alarm SET suppressed = true WHERE id = %s", "DELETE FROM alarm WHERE id = %s", "UPDATE device SET name = 'x' WHERE id = %s",
                    "DELETE FROM telemetry WHERE point_id = %s", "SELECT password_hash FROM users WHERE id = %s", "SELECT * FROM auth_session WHERE user_id = %s"):
            with self.subTest(sql), self.assertRaises(errors.InsufficientPrivilege), self.su.transaction():
                self.su.execute(sql, (aid,))
        self.su.execute("RESET ROLE")


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class MigrationTest(unittest.TestCase):
    def test_rerun_rollback_and_reapply(self):
        import psycopg
        name = "99zze-automation-eval.sql"
        self.assertGreater(name, "99zzd-automation-rules.sql")
        self.assertIn(f"./deploy/db/init/{name}:/docker-entrypoint-initdb.d/{name}:ro", (ROOT / "compose.yaml").read_text(encoding="utf-8"))
        fwd, rb = ((ROOT / d / name).read_text(encoding="utf-8").replace("\nBEGIN;\n", "\n").replace("\nCOMMIT;", "\n") for d in ("deploy/db/init", "deploy/db/rollback"))
        grants = """SELECT (SELECT array_agg((table_name, column_name, privilege_type)::text ORDER BY (table_name, column_name, privilege_type)::text) FROM information_schema.column_privileges WHERE grantee = 'newco_auto'),
                           has_sequence_privilege('newco_auto', 'alarm_id_seq', 'USAGE')"""
        with psycopg.connect(DSN, autocommit=True) as c, c.transaction(force_rollback=True):
            c.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL)")
            c.execute("INSERT INTO schema_migrations VALUES (%s, 'x') ON CONFLICT DO NOTHING", (name,))
            was = c.execute(grants).fetchone()
            c.execute(fwd)
            self.assertEqual(c.execute(grants).fetchone(), was)
            c.execute(rb)
            self.assertEqual(c.execute("SELECT has_table_privilege('newco_auto', 'telemetry', 'SELECT'), has_any_column_privilege('newco_auto', 'alarm', 'INSERT, UPDATE'), "
                                       "has_table_privilege('newco_auto', 'alarm', 'SELECT'), (SELECT count(*) FROM schema_migrations WHERE filename = %s)", (name,)).fetchone(), (False, False, True, 0))
            c.execute(fwd)
            self.assertEqual(c.execute(grants).fetchone(), was)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class RunTest(unittest.TestCase):
    def test_only_one_process_judges(self):
        """另一个进程拿着判定锁：不判；放开后接着判；停止信号到了就退出。"""
        import psycopg
        ticks, stop = threading.Event(), threading.Event()
        with psycopg.connect(DSN, autocommit=True) as other, mock.patch.object(L, "LOCK_RETRY_S", 0.05), mock.patch.object(L, "ROUND_S", 0), \
                mock.patch.object(L, "tick", lambda *a: ticks.set()), mock.patch.object(L, "purge_daily", lambda c, last: last):
            other.execute("SELECT pg_advisory_lock(%s)", (L.LOCK_RULES,))
            t = threading.Thread(target=L.run, args=(stop, lambda: psycopg.connect(DSN, autocommit=True)), daemon=True)
            t.start()
            self.assertFalse(ticks.wait(0.6))
            other.execute("SELECT pg_advisory_unlock(%s)", (L.LOCK_RULES,))
            self.assertTrue(ticks.wait(5))
            stop.set()
            t.join(5)
            self.assertFalse(t.is_alive())

    def test_survives_errors_and_reconnects(self):
        import psycopg
        stop, seen = threading.Event(), []

        def tick(c, *a):
            seen.append(id(c))
            if len(seen) == 1:
                raise ValueError("zz")       # 一轮出错：同一条连接接着判
            if len(seen) == 2:
                c.close()                    # 连接断了：重连
                raise psycopg.OperationalError("zz")
            stop.set()
        with mock.patch.object(L, "RECONNECT_S", 0.05), mock.patch.object(L, "tick", tick), mock.patch.object(L, "purge_daily", lambda c, last: last), \
                mock.patch.object(L, "max", lambda *a: 0.01, create=True), self.assertLogs("automation.rules", "ERROR") as cm:
            t = threading.Thread(target=L.run, args=(stop, lambda: psycopg.connect(DSN, autocommit=True)), daemon=True)
            t.start()
            t.join(10)
            self.assertFalse(t.is_alive())
        self.assertEqual((len(seen), len(cm.records)), (3, 2))


if __name__ == "__main__":
    unittest.main()
