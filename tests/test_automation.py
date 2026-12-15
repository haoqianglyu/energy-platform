"""自动化 A 期 N3：automation 服务骨架、通知任务展开 / 路由、投递发送（newco/automation；设计 §6.2、§6.4 标 N3 的行、§6.6、§9、§11.2 N3）。

不外发：发送走真的 notify_wire.send，但传输层是 httpx.MockTransport、解析是假的。库用例要 TEST_DB_DSN；展开和发送都以 newco_auto 的身份跑（顺带验证 99zz 的授权够用），在回滚的事务里做。
"""
import functools
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
import uuid
from datetime import timedelta
from pathlib import Path
from unittest import mock

import httpx
import yaml

from newco import notify_wire
from newco.automation import __main__ as service
from newco.automation import notify_loop as nl

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
LAB, OTHER = 7, 8


def task(**kw):
    return {"kind": "triggered", "rule": "pressure_low", "suppressed": False, "severity": "critical", "simulated": False,
            "station_id": OTHER, "agent_id": 1, "tenant_id": "t", "stale": False, "ended": False, **kw}


def sub(**kw):
    return {"channel_id": 1, "url_hash": b"h", "owner_kind": "platform", "agent_id": None, "tenant_id": None, "station_id": None,
            "is_fallback": False, "scope": "all", "station_ids": [], "min_severity": "warning", "include_simulated": False, **kw}


class RouteTest(unittest.TestCase):
    def test_skip_reason(self):
        for kw, want in (({}, None), ({"kind": "reopened"}, None), ({"kind": "unsuppressed"}, None),
                         ({"kind": "recovered"}, "before_n6"), ({"kind": "escalate"}, "before_n6"),
                         ({"kind": "assigned"}, "no_personal"), ({"rule": "ur_12"}, "rule_no_notify"),
                         ({"rule": "urgent"}, None), ({"suppressed": True}, "suppressed"),
                         ({"stale": True, "severity": "warning"}, "stale"), ({"kind": "reopened", "stale": True, "severity": "warning"}, "stale"),
                         ({"stale": True}, None), ({"kind": "reopened", "stale": True}, None), ({"kind": "unsuppressed", "stale": True}, None),
                         ({"stale": True, "ended": True}, "stale"), ({"ended": True}, "ended"),
                         ({"rule": "gateway_new_ip", "ended": True}, None),             # 一次性事件：开出即带 ended_at
                         ({"rule": "gateway_new_ip", "ended": True, "stale": True}, "stale")):
            self.assertEqual(nl.skip_reason(task(**kw)), want, kw)

    def test_matches(self):
        own_station = {"owner_kind": "station", "station_id": OTHER, "tenant_id": "t"}
        for t, s, want in (
                ({}, {}, True),
                ({"severity": "warning"}, {}, True),
                ({"severity": "warning"}, {"min_severity": "critical"}, False),
                ({}, {"min_severity": "critical"}, True),
                ({"severity": "info"}, {}, False),                                   # 一般级不即时发
                ({}, {"scope": "stations", "station_ids": [OTHER]}, True),
                ({}, {"scope": "stations", "station_ids": [99]}, False),
                ({"simulated": True}, {}, False),
                ({"simulated": True}, {"include_simulated": True}, True),
                ({}, {"owner_kind": "agent", "agent_id": 1}, True),
                ({}, {"owner_kind": "agent", "agent_id": 2}, False),                 # 换了服务商
                ({}, own_station, True),
                ({"station_id": 99}, own_station, False),
                ({"tenant_id": "t2"}, own_station, False)):                          # 站换了客户
            self.assertEqual(nl.matches(sub(**s), task(**t)), want, (t, s))

    def test_guard(self):
        self.assertIs(nl.FULL_SPAM_GUARD, False)   # N6b 才改
        for s, want in (({}, False), ({"is_fallback": True}, True),
                        ({"scope": "stations", "station_ids": [LAB]}, True),
                        ({"scope": "stations", "station_ids": [LAB, OTHER]}, False),
                        ({"owner_kind": "station", "station_id": LAB}, True),
                        ({"owner_kind": "station", "station_id": OTHER}, False),
                        ({"owner_kind": "agent", "agent_id": 1}, False)):
            self.assertEqual(nl.guard_ok(sub(**s), LAB), want, s)
        self.assertFalse(nl.guard_ok(sub(scope="stations", station_ids=[LAB]), None))   # 库里没有实验台
        with mock.patch.object(nl, "FULL_SPAM_GUARD", True):
            self.assertTrue(nl.guard_ok(sub(), LAB))

    def test_route(self):
        fb = sub(channel_id=2, is_fallback=True, url_hash=b"f")
        self.assertEqual(nl.route(task(), [sub(), fb, fb], LAB), ({2: b"f"}, None))   # 普通群被挡；同一渠道两条订阅只算一次
        self.assertEqual(nl.route(task(), [sub()], LAB), ({}, "spam_guard"))
        self.assertEqual(nl.route(task(severity="info"), [fb], LAB), ({}, "no_channel"))

    def test_yaml_simulated_same_as_api(self):
        from newco import api
        self.assertEqual(nl.yaml_simulated(), api.STATION_CFG["simulated"])


class ServiceTest(unittest.TestCase):
    def test_startup_problem(self):
        ok = {"DB_PASSWORD": "x", **notify_wire.keygen()}
        self.assertIn("AUTO_DB_PASSWORD", service.startup_problem({}))
        self.assertIsNone(service.startup_problem({"DB_PASSWORD": "x"}))            # 开关关不要求钥匙
        self.assertIsNone(service.startup_problem({"DB_PASSWORD": "x", "ALARM_NOTIFY": "true"}))   # 只认 1
        on = {**ok, "ALARM_NOTIFY": "1", "ADMIN_DOMAIN": "admin.example.com"}
        self.assertIsNone(service.startup_problem(on))
        for bad in ("", "https://x"):
            self.assertIn("ADMIN_DOMAIN", service.startup_problem({**on, "ADMIN_DOMAIN": bad}))
        for name in ("NOTIFY_SECRET_KEY", "NOTIFY_HASH_KEY"):
            for bad in ("", "bad-key!!", "c2hvcnQtc2VjcmV0"):
                p = service.startup_problem({**on, name: bad})
                self.assertIn(name, p)
                if bad:
                    self.assertNotIn(bad, p)

    def test_bad_key_exits_loudly_without_key_in_log(self):
        env = {**os.environ, "DB_PASSWORD": "x", "ALARM_NOTIFY": "1", "NOTIFY_SECRET_KEY": "c2hvcnQtc2VjcmV0"}
        r = subprocess.run([sys.executable, "-m", "newco.automation"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("NOTIFY_SECRET_KEY 长度不对", r.stderr)
        self.assertNotIn("c2hvcnQtc2VjcmV0", r.stdout + r.stderr)

    def test_dead_thread_exits_and_http_log_quiet(self):
        """线程意外结束 → 进程以 1 退出（不留空壳）；httpx 的 INFO 日志会写完整地址，必须压掉。"""
        for name in ("httpx", "httpcore"):
            lg = logging.getLogger(name)
            self.addCleanup(lg.setLevel, lg.level)
            lg.setLevel(logging.NOTSET)
        for s in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, s, signal.getsignal(s))
        with mock.patch.dict(os.environ, {"DB_PASSWORD": "x", "ALARM_NOTIFY": "0"}), mock.patch.object(nl, "run", lambda *a: None), \
                mock.patch("logging.basicConfig"), self.assertLogs("automation") as cm:
            got = []
            t = threading.Timer(10, signal.raise_signal, (signal.SIGTERM,))   # 没发现线程死掉时别挂住测试
            t.daemon = True
            t.start()
            try:
                got.append(service.main())
            finally:
                t.cancel()
        self.assertEqual(got, [1])
        self.assertIn("意外退出", "\n".join(cm.output))
        for name in ("httpx", "httpcore"):
            self.assertFalse(logging.getLogger(name).isEnabledFor(logging.INFO))

    def test_stop_waits_for_delivery_in_flight(self):
        for s in (signal.SIGTERM, signal.SIGINT):
            self.addCleanup(signal.signal, s, signal.getsignal(s))
        done = []

        def run(stop, *a):
            os.kill(os.getpid(), signal.SIGTERM)
            stop.wait(5)
            time.sleep(0.5)   # 正在发的那一条
            done.append(1)
        with mock.patch.dict(os.environ, {"DB_PASSWORD": "x", "ALARM_NOTIFY": "0"}), mock.patch.object(nl, "run", run), \
                mock.patch("logging.basicConfig"):
            self.assertEqual((service.main(), done), (0, [1]))

    def test_lock_number_unique(self):
        from newco import diag_task as d
        self.assertNotIn(nl.LOCK_NOTIFY_SEND, (d.LOCK_DIAG, d.LOCK_ALARM, d.LOCK_LIFECYCLE))

    def test_compose(self):
        svc = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"]
        a = svc["automation"]
        self.assertEqual((a["profiles"], a["mem_limit"], a["restart"], a["environment"]["DB_USER"], a["environment"]["ALARM_NOTIFY"]),
                         (["automation"], "200m", "unless-stopped", "newco_auto", "${ALARM_NOTIFY:-0}"))
        self.assertEqual(a["environment"]["ADMIN_DOMAIN"], "${ADMIN_DOMAIN:-}")
        self.assertGreater(service.JOIN_S, notify_wire.SEND_DEADLINE_S)
        self.assertGreater(int(a["stop_grace_period"].removesuffix("s")), service.JOIN_S)
        holders = [n for n, s in svc.items() if "NOTIFY_SECRET_KEY" in str(s.get("environment"))]
        self.assertEqual(holders, ["automation"])   # 私钥只给这一个容器
        deploy = (ROOT / "scripts/deploy.sh").read_text(encoding="utf-8")
        self.assertIn("SERVICES=${SERVICES:-mosquitto ingest api agent caddy}", deploy)   # 缺省部署不带它


class RunLoopTest(unittest.TestCase):
    def test_errors_redacted_and_loop_survives(self):
        """一轮报错、连接断开都不退出线程，日志过脱敏。"""
        stop, conns = threading.Event(), []

        class C:
            closed = False

            def __init__(self):
                conns.append(self)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, *a):
                return mock.Mock(fetchone=lambda: (True,))
        rounds, purges = [], []

        def tick(c, *a):
            rounds.append(c)
            if len(rounds) == 2:
                c.closed = True   # 第二轮：连接断了 → 重连
            if len(rounds) == 3:
                stop.set()
                return 0
            raise RuntimeError("boom 13800001111 https://x/?key=" + "-".join(("fake", "value", "only")))
        with mock.patch.multiple(nl, tick=tick, purge_daily=lambda c, last: purges.append(last), ROUND_S=0.01, RECONNECT_S=0.01), self.assertLogs("automation.notify") as cm:
            nl.run(stop, C, True)
        self.assertEqual((len(rounds), len(conns), purges), (3, 2, [None]))   # 每轮处理完顺带清理
        logs = "\n".join(cm.output)
        self.assertIn("boom", logs)
        for leak in ("13800001111", "fake-value-only"):
            self.assertNotIn(leak, logs)


    def test_purge_once_a_day_per_process(self):
        """清过的日期留在循环里，同一进程不重复清；重启从头再来。"""
        c, rounds, purges = mock.MagicMock(closed=False), [], []
        c.__enter__.return_value = c

        def tick(*a):
            rounds.append(1)
            if len(rounds) % 3 == 0:
                stop.set()

        def purge(_, last):
            purges.append(last)
            return "今天"
        with mock.patch.multiple(nl, tick=tick, purge_daily=purge, ROUND_S=0.01):
            for _ in range(2):
                stop = threading.Event()
                nl.run(stop, lambda: c, False)
        self.assertEqual(purges, [None, "今天", "今天"] * 2)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class DbCase(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.c = psycopg.connect(DSN)
        self.addCleanup(self.c.close)      # 不提交：关连接即回滚
        self.c.execute("SET lock_timeout = '3s'")   # 有的用例要 ALTER TABLE：拿不到锁就失败，不挂住
        self.c.execute("UPDATE notify_task SET status = 'skipped' WHERE status = 'pending'")
        self.c.execute("UPDATE notify_delivery SET status = 'skipped' WHERE status IN ('queued', 'held', 'sending')")
        self.c.execute("UPDATE notify_channel SET enabled = false, is_fallback = false")
        self.c.execute("UPDATE station SET simulated = false WHERE code IN ('st-demo-01', 'st-lab-01')")
        self.demo, self.agent = self.q("SELECT id, agent_id FROM station WHERE code = 'st-demo-01'")
        self.lab = self.q("SELECT id FROM station WHERE code = 'st-lab-01'")[0]
        self.n = 0

    def q(self, sql, *a):
        return self.c.execute(sql, a).fetchone()

    def alarm(self, station=None, rule=None, severity="critical", subject=""):
        """插一条告警，触发器入队；返回任务 id。"""
        self.n += 1
        aid = self.q("INSERT INTO alarm (tenant_id, station_id, rule, severity, subject, title, started_at) "
                     "SELECT tenant_id, id, %s, %s, %s, 'zz', now() FROM station WHERE id = %s RETURNING id",
                     rule or f"zz_n3_{self.n}", severity, subject, station or self.demo)[0]
        return self.q("SELECT id FROM notify_task WHERE alarm_id = %s", aid)[0]

    def others(self, su):
        """给真提交的用例隔离别人的数据：预置一个外部告警任务和几条外部投递，连同库里已有的没处理完的一起锁住（消费者靠
        SKIP LOCKED 跳过），用例结束时核对状态没变。要在用例插自己的数据之前调。"""
        import psycopg
        self.c.rollback()   # 放掉 setUp 的行锁
        name, rows, lock = f"zz-{uuid.uuid4().hex}", [], psycopg.connect(DSN)

        def finish():
            lock.close()
            try:
                for t, want in rows:
                    self.assertEqual(su.execute(f"SELECT id, status, reason FROM {t} WHERE id = ANY(%s) ORDER BY id",
                                                ([r[0] for r in want],)).fetchall(), want)
            finally:
                su.execute("DELETE FROM alarm WHERE rule = %s", (name,))
                su.execute("DELETE FROM notify_delivery WHERE channel_id IN (SELECT id FROM notify_channel WHERE name = %s)", (name,))
                su.execute("DELETE FROM notify_channel WHERE name = %s", (name,))
        self.addCleanup(finish)   # 先登记再造数据：中途出错也放锁、删掉
        su.execute("INSERT INTO alarm (tenant_id, station_id, rule, severity, title, started_at) SELECT tenant_id, id, %s, 'critical', "
                   "'zz', now() FROM station WHERE code = 'st-demo-01'", (name,))
        cid = su.execute("INSERT INTO notify_channel (name, kind, owner_kind, url_enc, url_tail, url_hash) VALUES (%s, 'wecom', 'platform', "
                         "'e', 'abcd', %s) RETURNING id", (name, name.encode())).fetchone()[0]
        su.execute("INSERT INTO notify_delivery (channel_id, url_hash, kind, status, due_at, lease_until) SELECT %s, 'h', 'test', s, "
                   "now() - interval '2 days', CASE WHEN s = 'sending' THEN now() - interval '1 day' END "
                   "FROM unnest('{queued,held,sending}'::text[]) s", (cid,))
        for t, st in (("notify_task", "'pending'"), ("notify_delivery", "'queued', 'held', 'sending'")):
            rows.append((t, lock.execute(f"SELECT id, status, reason FROM {t} WHERE status IN ({st}) ORDER BY id FOR UPDATE").fetchall()))
        self.assertGreaterEqual([len(r) for _, r in rows], [1, 3])

    def channel(self, sub_kw=None, **kw):
        self.n += 1
        row = {"name": "zz", "kind": "wecom", "owner_kind": "platform", "url_enc": b"e", "url_tail": "abcd",
               "url_hash": b"zz%d" % self.n, "enabled": True, **kw}
        cols = ", ".join(row)
        cid = self.q(f"INSERT INTO notify_channel ({cols}, verified_at) VALUES ({', '.join(['%s'] * len(row))}, now()) RETURNING id",
                     *row.values())[0]
        s = {"channel_id": cid, **(sub_kw or {})}
        self.c.execute(f"INSERT INTO notify_subscription ({', '.join(s)}) VALUES ({', '.join(['%s'] * len(s))})", list(s.values()))
        return cid

    def expand(self, sim=(), on=True):
        self.c.execute("SET LOCAL ROLE newco_auto")
        n = nl.tick(self.c, on, set(sim))
        self.c.execute("RESET ROLE")
        return n

    def state(self, tid):
        return self.q("SELECT status, reason, recipients, done_at IS NOT NULL FROM notify_task WHERE id = %s", tid)

    def sent_to(self, tid):
        return {r[0] for r in self.c.execute("SELECT channel_id FROM notify_delivery WHERE task_id = %s", (tid,))}


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ExpandDbTest(DbCase):
    def test_switch_off_marks_due_only(self):
        self.channel(is_fallback=True)
        due, later = self.alarm(), self.alarm()
        self.c.execute("UPDATE notify_task SET due_at = now() + interval '1 hour' WHERE id = %s", (later,))
        self.assertEqual(self.expand(on=False), 1)
        self.assertEqual(self.state(due), ("skipped", "disabled", None, True))
        self.assertEqual(self.state(later)[0], "pending")
        self.assertEqual((self.sent_to(due), self.sent_to(later)), (set(), set()))

    def test_expand_once(self):
        fb = self.channel(is_fallback=True)
        tid = self.alarm()
        self.assertEqual(self.expand(), 1)
        self.assertEqual(self.state(tid), ("done", None, 1, True))
        self.assertEqual(self.q("SELECT channel_id, kind, status, attempts, body, url_hash = "
                                "(SELECT url_hash FROM notify_channel WHERE id = channel_id) FROM notify_delivery WHERE task_id = %s", tid),
                         (fb, "alarm", "queued", 0, None, True))
        self.assertEqual(self.expand(), 0)
        self.c.execute("UPDATE notify_task SET status = 'pending' WHERE id = %s", (tid,))   # 任务被重新领到：幂等键兜底
        self.assertEqual(self.expand(), 1)
        self.assertEqual(self.q("SELECT count(*) FROM notify_delivery WHERE task_id = %s", tid)[0], 1)

    def test_expand_due_only(self):
        self.channel(is_fallback=True)
        later = self.alarm()
        self.c.execute("UPDATE notify_task SET due_at = now() + interval '1 hour' WHERE id = %s", (later,))
        self.assertEqual(self.expand(), 0)
        self.assertEqual((self.state(later)[0], self.sent_to(later)), ("pending", set()))

    def test_expand_all_or_nothing(self):
        """第二个任务出错：第一个已插的投递和任务状态一起回滚；重试后各一条。"""
        fb = self.channel(is_fallback=True)
        ids, real, calls = [self.alarm(), self.alarm()], nl.route, []

        def route(*a):
            calls.append(1)
            if len(calls) == 2:
                self.assertEqual(self.q("SELECT count(*) FROM notify_delivery WHERE task_id = ANY(%s)", ids)[0], 1)
                raise RuntimeError("boom")
            return real(*a)
        with mock.patch.object(nl, "route", route), self.assertRaisesRegex(RuntimeError, "boom"):
            self.expand()
        self.c.execute("RESET ROLE")
        self.assertEqual([(self.state(i)[0], self.sent_to(i)) for i in ids], [("pending", set())] * 2)
        self.assertEqual(self.expand(), 2)
        self.assertEqual([self.q("SELECT count(*) FROM notify_delivery WHERE task_id = %s", i)[0] for i in ids], [1, 1])
        self.assertEqual(self.sent_to(ids[0]), {fb})

    def test_locked_task_skipped_not_waited(self):
        """另一个连接锁着第一条：展开和标掉都处理第二条，不等、不报锁超时。"""
        import psycopg
        su = psycopg.connect(DSN, autocommit=True)
        self.addCleanup(su.close)
        alarms = [r[0] for r in su.execute(
            "INSERT INTO alarm (tenant_id, station_id, rule, severity, title, started_at) SELECT tenant_id, id, %s || g, "
            "'critical', 'zz', now() FROM station, generate_series(1, 2) g WHERE code = 'st-demo-01' RETURNING id",
            (f"zz_n3_lock_{uuid.uuid4().hex}_",))]   # 每次唯一：上次被强杀留下的行不会撞 alarm_open_uniq
        self.addCleanup(su.execute, "DELETE FROM alarm WHERE id = ANY(%s)", (alarms,))   # 只删自己插的
        self.addCleanup(self.c.rollback)
        # self.c 的 now() 停在事务开头，到点时间往前拨
        ids = sorted(r[0] for r in su.execute("UPDATE notify_task SET due_at = now() - interval '1 hour' WHERE alarm_id = ANY(%s) "
                                              "RETURNING id", (alarms,)))
        self.channel(is_fallback=True)
        self.c.execute("SET LOCAL lock_timeout = '1s'")
        for on, done in ((True, "done"), (False, "skipped")):
            self.c.execute("SAVEPOINT one")
            with su.transaction():
                su.execute("SELECT 1 FROM notify_task WHERE id = %s FOR UPDATE", (ids[0],))
                self.assertEqual(self.expand(on=on), 1)
            self.assertEqual([self.state(i)[0] for i in ids], ["pending", done])
            self.assertEqual(self.expand(on=on), 1)   # 放锁后下一轮补上
            self.assertEqual([self.state(i)[0] for i in ids], [done, done])
            self.c.execute("ROLLBACK TO one")

    def test_switch_off_in_batches(self):
        for _ in range(3):
            self.alarm()
        self.c.execute("INSERT INTO notify_delivery (channel_id, url_hash, kind) SELECT %s, 'h', 'test' FROM generate_series(1, 3)", (self.channel(),))
        for how in ("hashjoin", "mergejoin", "hashagg", "sort", "material"):   # 逼出嵌套循环：表被分析过后会自己选到，批量上限也要作数
            self.c.execute(f"SET LOCAL enable_{how} = off")
        with mock.patch.object(nl, "SKIP_BATCH", 2):
            self.assertEqual([self.expand(on=False) for _ in range(3)], [4, 2, 0])

    def test_skips(self):
        self.channel(is_fallback=True)
        want = {}
        for kind, reason in (("recovered", "before_n6"), ("assigned", "no_personal")):
            tid = self.alarm()
            self.c.execute("UPDATE notify_task SET kind = %s WHERE id = %s", (kind, tid))
            want[tid] = reason
        tid = self.alarm()
        want[self.q("INSERT INTO notify_task (alarm_id, station_id, kind, level) SELECT alarm_id, station_id, 'escalate', 1 "
                    "FROM notify_task WHERE id = %s RETURNING id", tid)[0]] = "before_n6"
        want[self.alarm(rule="ur_99")] = "rule_no_notify"
        hidden = self.alarm()
        self.c.execute("UPDATE alarm SET suppressed = true WHERE id = (SELECT alarm_id FROM notify_task WHERE id = %s)", (hidden,))
        want[hidden] = "suppressed"
        old, over = self.alarm(severity="warning"), self.alarm()
        self.c.execute("UPDATE notify_task SET created_at = now() - interval '31 minutes' WHERE id = %s", (old,))
        self.c.execute("UPDATE alarm SET ended_at = now() WHERE id = (SELECT alarm_id FROM notify_task WHERE id = %s)", (over,))
        want.update({old: "stale", over: "ended"})
        self.expand()
        for t, reason in want.items():
            self.assertEqual((self.state(t), self.sent_to(t)), (("skipped", reason, 0, True), set()))
        self.assertEqual(self.state(tid)[0], "done")

    def test_guard_and_owner(self):
        self.channel()                                                            # 普通平台群，订全部站
        self.channel(owner_kind="agent", agent_id=self.agent)
        lab = self.channel({"scope": "stations", "station_ids": [self.lab]})
        off = self.channel({"scope": "stations", "station_ids": [self.lab]}, enabled=False)
        sub_off = self.channel({"scope": "stations", "station_ids": [self.lab], "enabled": False})
        a, b = self.alarm(), self.alarm(self.lab)
        self.expand()
        self.assertEqual(self.state(a), ("skipped", "spam_guard", 0, True))
        self.assertEqual(self.sent_to(b), {lab})
        self.assertFalse({off, sub_off} & self.sent_to(b))
        # 防刷屏合完以后：服务商群只在站还归它时收得到
        other = self.q("INSERT INTO agent (code, name) VALUES ('zz-n3', 'zz') RETURNING id")[0]
        mine = self.channel(owner_kind="agent", agent_id=other)
        with mock.patch.object(nl, "FULL_SPAM_GUARD", True):
            before = self.alarm()
            self.expand()
            self.c.execute("UPDATE station SET agent_id = %s WHERE id = %s", (other, self.demo))
            after = self.alarm()
            self.expand()
        self.assertNotIn(mine, self.sent_to(before))
        self.assertIn(mine, self.sent_to(after))
        self.assertEqual(len(self.sent_to(before)), len(self.sent_to(after)))     # 旧服务商的群不再收

    def test_simulated(self):
        fb = self.channel(is_fallback=True)
        ids = []
        for flag, yaml_sim in ((True, ()), (None, ("st-demo-01",)), (False, ("st-demo-01",))):   # 库里的值优先，空才看配置
            self.c.execute("UPDATE station SET simulated = %s WHERE id = %s", (flag, self.demo))
            ids.append(self.alarm())
            self.expand(yaml_sim)
        self.assertEqual([self.sent_to(i) for i in ids], [set(), set(), {fb}])
        self.assertEqual(self.state(ids[0])[1], "no_channel")

    def test_process_lock_and_fast_stop(self):
        """真进程、开关关：锁被占时不干活；放开后拿到锁标掉任务；SIGTERM 几秒内以 0 退出。"""
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        su = psycopg.connect(DSN, autocommit=True)
        self.addCleanup(su.close)
        self.others(su)
        i = conninfo_to_dict(DSN)
        env = {**os.environ, "DB_HOST": i["host"], "DB_NAME": i["dbname"], "DB_USER": i["user"], "DB_PASSWORD": i.get("password") or "x",
               "PGPORT": str(i.get("port", 5432)), "ALARM_NOTIFY": "0"}
        su.execute("SELECT pg_advisory_lock(%s)", (nl.LOCK_NOTIFY_SEND,))
        tid = su.execute("INSERT INTO alarm (tenant_id, station_id, rule, severity, title, started_at) SELECT tenant_id, id, %s, 'critical', "
                         "'zz', now() FROM station WHERE code = 'st-demo-01' RETURNING id", (f"zz_n3_proc_{uuid.uuid4().hex}",)).fetchone()[0]
        self.addCleanup(su.execute, "DELETE FROM alarm WHERE id = %s", (tid,))   # 规则名每次唯一、只删自己插的：不会等 others 锁住的残留行
        status = "SELECT status FROM notify_task WHERE alarm_id = %s"

        def start():
            p = subprocess.Popen([sys.executable, "-m", "newco.automation"], cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True)
            self.addCleanup(p.stdout.close)
            self.addCleanup(lambda: p.poll() is None and (p.kill(), p.wait()))
            killer = threading.Timer(30, p.kill)   # 该出的日志一直不出时不挂住整套测试：杀掉后读到结尾，下面的退出码断言失败
            killer.start()
            self.addCleanup(killer.cancel)
            return p

        def finish(p):
            t0 = time.monotonic()
            p.send_signal(signal.SIGTERM)
            self.assertEqual(p.wait(10), 0)
            self.assertLess(time.monotonic() - t0, 6)
            return p.stdout.read()

        p = start()
        for line in p.stdout:
            if "另一个进程持有发送锁" in line or "重连" in line:
                break
        self.assertEqual(su.execute(status, (tid,)).fetchone()[0], "pending")
        finish(p)
        su.execute("SELECT pg_advisory_unlock(%s)", (nl.LOCK_NOTIFY_SEND,))
        p = start()
        deadline = time.monotonic() + 15
        while su.execute(status, (tid,)).fetchone()[0] == "pending" and time.monotonic() < deadline:
            time.sleep(0.2)
        self.assertEqual(su.execute(status, (tid,)).fetchone()[0], "skipped")
        self.assertIn("已停止", finish(p))


SECRET = "SEC" + "a1b2c3d4" * 4
OK = {"errcode": 0}


def real(prefix, i):
    """假令牌运行时拼（gitleaks）。"""
    return "-".join(("fake", prefix, str(i), "token"))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class SendDbTest(DbCase):
    """发送走真的 notify_wire.send（假传输层）。self.c 的 now() 停在事务开头，「过了多久」靠把库里的时间往前拨。"""

    def setUp(self):
        super().setUp()
        keys = notify_wire.keygen()
        self.sk, self.pub = notify_wire.load_secret_key(keys), notify_wire.load_public_key(keys)
        self.seen, self.reply, self.stop = [], lambda req: OK, threading.Event()

        def handler(req):
            self.seen.append(req)
            r = self.reply(req)
            return r if isinstance(r, httpx.Response) else httpx.Response(200, json=r)
        p = mock.patch.object(notify_wire, "send", functools.partial(
            notify_wire.send, transport=httpx.MockTransport(handler), resolve=lambda h: ["203.119.0.10"]))
        p.start()
        self.addCleanup(p.stop)

    def bot(self, kind="wecom", **kw):
        """一个能解密出地址的机器人（不同调用是不同机器人）。"""
        self.n += 1
        self.token = real(kind, self.n)
        base = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=" if kind == "wecom" else "https://oapi.dingtalk.com/robot/send?access_token="
        return {"kind": kind, "url_enc": notify_wire.seal(self.pub, base + self.token, purpose="url"), "url_hash": b"bot%d" % self.n,
                "secret_enc": notify_wire.seal(self.pub, SECRET, purpose="secret") if kind == "dingtalk" else None, **kw}

    def lab_channel(self, bot=None, **kw):
        return self.channel({"scope": "stations", "station_ids": [self.lab]}, **(bot or self.bot()), **kw)

    def run_send(self, on=True, sim=()):
        self.c.execute("SET LOCAL ROLE newco_auto")
        nl.tick(self.c, on, set(sim), self.stop, self.sk, "admin.example.com")
        self.c.execute("RESET ROLE")

    def row(self, tid, cid, cols="status, reason, attempts"):
        return self.q(f"SELECT {cols} FROM notify_delivery WHERE task_id = %s AND channel_id = %s", tid, cid)

    def wait_s(self, tid, cid):
        return self.row(tid, cid, "extract(epoch FROM due_at - now())::int")[0]

    def make_due(self):
        self.c.execute("UPDATE notify_delivery SET due_at = now() WHERE status = 'queued'")

    def notified(self, tid):
        return [r[0]["status"] for r in self.c.execute(
            "SELECT detail FROM alarm_event WHERE kind = 'notified' AND alarm_id = (SELECT alarm_id FROM notify_task WHERE id = %s)", (tid,))]

    def test_sent_once(self):
        cid = self.lab_channel(mention_mobiles=["13800001111"])
        tid = self.alarm(self.lab, "pressure_low")
        self.run_send()
        self.run_send()
        self.assertEqual(self.row(tid, cid, "status, reason, attempts, http_status, errcode, sent_at = now(), lease_until"),
                         ("sent", None, 1, 200, 0, True, None))
        self.assertEqual((len(self.seen), self.notified(tid)), (1, ["sent"]))
        text = json.loads(self.seen[0].content)["text"]
        aid = self.q("SELECT alarm_id FROM notify_task WHERE id = %s", tid)[0]
        for part in ("严重告警", "出口压力低", f"https://admin.example.com/alarms/{aid}"):
            self.assertIn(part, text["content"])
        self.assertEqual(text["mentioned_mobile_list"], ["13800001111"])
        self.assertEqual(self.row(tid, cid, "body")[0], text["content"])
        warn = self.alarm(self.lab)
        self.c.execute("UPDATE alarm SET severity = 'warning' WHERE id = (SELECT alarm_id FROM notify_task WHERE id = %s)", (warn,))
        self.run_send()
        self.assertNotIn("mentioned_mobile_list", json.loads(self.seen[1].content)["text"])   # 重要级不 @

    def test_retry_then_failed(self):
        cid, tid = self.lab_channel(), self.alarm(self.lab)
        self.reply = lambda req: httpx.Response(502)
        for n, wait in enumerate((10, 60, 300), 1):
            self.run_send()
            self.assertEqual((self.row(tid, cid), self.wait_s(tid, cid)), (("queued", "retry", n), wait))
            self.run_send()   # 没到点不发
            self.assertEqual((len(self.seen), self.notified(tid)), (n, []))
            self.make_due()
        self.run_send()
        self.make_due()
        self.run_send()
        self.assertEqual((self.row(tid, cid), len(self.seen), self.notified(tid)), (("failed", "send_failed", 4), 4, ["failed"]))

    def test_rejected_not_retried_and_nothing_leaks(self):
        """对方把地址、令牌、密钥、手机号原样回显：库里和日志里都没有。"""
        mobile = "13800001111"
        cid, tid = self.lab_channel(self.bot("dingtalk"), mention_mobiles=[mobile]), self.alarm(self.lab)
        token = self.token
        for name in ("httpx", "httpcore"):
            self.addCleanup(logging.getLogger(name).setLevel, logging.getLogger(name).level)
        service.quiet_http_logs()   # 和服务入口一样；httpx 的 INFO 会写完整地址
        self.reply = lambda req: {"errcode": 300005, "errmsg": f"bad {token} {SECRET} {mobile} {req.url}"}
        with self.assertLogs(level="DEBUG") as cm:
            self.run_send()
        self.assertIn(token, str(self.seen[0].url))   # 令牌确实发出去过，下面的断言才有意义
        self.assertEqual((self.row(tid, cid), self.notified(tid)), (("failed", "send_failed", 1), ["failed"]))
        logs = "\n".join(r.getMessage() for r in cm.records)
        stored = "".join(str(r) for r in self.c.execute("SELECT error, body FROM notify_delivery WHERE task_id = %s", (tid,)))
        stored += str(self.c.execute("SELECT detail FROM alarm_event WHERE kind = 'notified'").fetchall())
        self.assertIn("300005", logs)
        for leak in (token, SECRET, mobile):
            self.assertNotIn(leak, logs + stored)

    def test_bad_channel_does_not_block_others(self):
        bad, good = self.lab_channel({**self.bot(), "url_enc": b"broken"}), self.lab_channel()
        tid = self.alarm(self.lab)
        self.run_send()
        self.assertEqual((self.row(tid, bad)[0], self.row(tid, good)[0], len(self.seen)), ("failed", "sent", 1))
        odd, token = self.lab_channel(), self.token   # 意料之外的异常：也只算这一条失败

        def reply(req):
            if token in str(req.url):
                raise RuntimeError("boom " + token)
            return OK
        self.reply = reply
        tid = self.alarm(self.lab)
        self.run_send()
        self.assertEqual((self.row(tid, odd)[:2], self.row(tid, good)[0]), (("queued", "retry"), "sent"))
        self.assertNotIn(token, self.row(tid, odd, "error")[0])

    def test_rate_limited_by_remote(self):
        """不计次、按家顺延；同一机器人排队的一起顺延（含之后新展开的），别的机器人照发。"""
        for kind, reply, wait in (("wecom", {"errcode": 45009}, 60), ("wecom", httpx.Response(429), 60),
                                  ("dingtalk", {"errcode": 410100}, 600), ("dingtalk", {"errcode": 130101}, 60)):
            with self.subTest(kind=kind, wait=wait):
                self.c.execute("SAVEPOINT one")
                self.seen.clear()
                cid, token = self.lab_channel(self.bot(kind)), self.token
                other = self.lab_channel()
                self.reply = lambda req, r=reply, t=token: r if t in str(req.url) else OK
                tids = [self.alarm(self.lab), self.alarm(self.lab)]
                self.run_send()
                tids.append(self.alarm(self.lab))
                self.run_send()
                self.assertEqual([(self.row(t, cid), self.wait_s(t, cid)) for t in tids], [(("queued", "rate_limited", 0), wait)] * 3)
                self.assertEqual([self.row(t, other)[0] for t in tids], ["sent"] * 3)
                self.assertEqual(sum(token in str(r.url) for r in self.seen), 1)
                self.c.execute("ROLLBACK TO one")

    def test_fifteen_per_minute_per_bot(self):
        """同一机器人登记成两个渠道，合计 15 条 / 分；满了顺延到最早一条滑出窗口，不堵别的机器人。"""
        bot = self.bot()
        a, b, other = self.lab_channel(bot), self.lab_channel(bot), self.lab_channel()
        for cid, n in ((a, 8), (b, 6)):
            self.c.execute("INSERT INTO notify_delivery (channel_id, url_hash, kind, status, sent_at) SELECT %s, %s, 'system', 'sent', "
                           "now() - interval '20 seconds' FROM generate_series(1, %s)", (cid, bot["url_hash"], n))
        t1, t2 = self.alarm(self.lab), self.alarm(self.lab)
        self.run_send()
        mine = [self.row(t, c) + (self.wait_s(t, c),) for t in (t1, t2) for c in (a, b)]
        self.assertEqual([m[0] for m in mine].count("sent"), 1)   # 第 15 条
        self.assertIn(("queued", "rate_limited", 0, 40), mine)
        self.assertEqual([self.row(t, other)[0] for t in (t1, t2)], ["sent", "sent"])

    def test_dedup_30_minutes(self):
        bot = self.bot()
        a, b = self.lab_channel(bot), self.lab_channel(bot)
        first = self.alarm(self.lab, "zz_n3_same")
        self.run_send()
        self.assertEqual(sorted(self.row(first, c)[:2] for c in (a, b)), [("sent", None), ("skipped", "dedup")])
        for ago, want in (("29 minutes", "skipped"), ("31 minutes", "sent")):
            self.c.execute("UPDATE alarm SET ended_at = now() WHERE rule = 'zz_n3_same' AND ended_at IS NULL")
            self.c.execute("UPDATE notify_delivery SET sent_at = now() - %s::interval WHERE status = 'sent'", (ago,))
            tid = self.alarm(self.lab, "zz_n3_same")
            self.run_send()
            self.assertIn(want, {self.row(tid, c)[0] for c in (a, b)})
        self.assertEqual(len(self.seen), 2)

    def test_dedup_only_same_station_rule_subject(self):
        """别的对象、别的站、别的规则、同一告警的其他类投递：都不算重复，照发。"""
        bot = self.bot()
        cid = self.channel(**bot, is_fallback=True)
        tids = [self.alarm(self.lab, "zz_n3_d", subject="c1"), self.alarm(self.lab, "zz_n3_d", subject="c2"),
                self.alarm(self.demo, "zz_n3_d", subject="c1"), self.alarm(self.lab, "zz_n3_d2", subject="c1")]
        for kind, alarm in (("recovered", self.q("SELECT alarm_id FROM notify_task WHERE id = %s", tids[0])[0]), ("test", None)):
            self.c.execute("INSERT INTO notify_delivery (alarm_id, channel_id, url_hash, kind, status, sent_at) VALUES (%s, %s, %s, %s, 'sent', now())",
                           (alarm, cid, bot["url_hash"], kind))
        self.run_send()
        self.assertEqual([self.row(t, cid)[:2] for t in tids], [("sent", None)] * 4)

    def test_late_critical_still_sent(self):
        """严重级还没恢复：晚了 31 分钟，展开和发送前都照发；已恢复的不发。"""
        late = "UPDATE notify_task SET kind = %s, created_at = now() - interval '31 minutes' WHERE id = %s"
        cid = self.lab_channel()
        for kind in ("triggered", "reopened", "unsuppressed"):
            for expanded in (False, True):
                for ended in (False, True):
                    with self.subTest(kind=kind, expanded=expanded, ended=ended):
                        self.seen.clear()
                        tid = self.alarm(self.lab)
                        if expanded:
                            self.expand()
                        self.c.execute(late, (kind, tid))
                        if ended:
                            self.c.execute("UPDATE alarm SET ended_at = now() WHERE id = (SELECT alarm_id FROM notify_task WHERE id = %s)", (tid,))
                        self.run_send()
                        self.assertEqual(len(self.seen), 0 if ended else 1)
                        self.assertEqual((self.row(tid, cid) or self.state(tid))[:2], ("skipped", "stale") if ended else ("sent", None))

    def test_rate_limit_leaves_in_flight_alone(self):
        """限频只顺延排队中的：在途的不动；租约过期的由领取处理——次数用完就 failed，没用完的排队等，不超过 4 次。"""
        bot = self.bot()
        cid = self.lab_channel(bot)
        tids = [self.alarm(self.lab) for _ in range(4)]
        self.expand()
        for tid, n, lease in ((tids[1], 4, "-1 second"), (tids[2], 1, "-1 second"), (tids[3], 1, "1 minute")):
            self.c.execute("UPDATE notify_delivery SET status = 'sending', attempts = %s, lease_until = now() + %s::interval WHERE task_id = %s",
                           (n, lease, tid))
        self.reply = lambda req: httpx.Response(429)
        self.run_send()
        self.assertEqual([self.row(t, cid) for t in tids], [("queued", "rate_limited", 0), ("failed", "lease_expired", 4),
                                                            ("queued", "rate_limited", 1), ("sending", None, 1)])
        self.assertEqual((len(self.seen), self.wait_s(tids[2], cid)), (1, 60))

    def test_unreachable_bot_yields_to_others(self):
        """连不上的机器人：发过一次后它排队中的后移 10 秒、不计次，别的机器人先发。对方有回应的失败不后移。"""
        dead, token = self.lab_channel(), self.token
        good = self.lab_channel()
        tids = [self.alarm(self.lab) for _ in range(3)]

        def reply(req):
            if token in str(req.url):
                raise httpx.ConnectError("refused")
            return OK
        self.reply = reply
        self.run_send()
        self.assertEqual([(self.row(t, dead), self.wait_s(t, dead)) for t in tids],
                         [(("queued", "retry", 1), 10)] + [(("queued", "bot_unreachable", 0), 10)] * 2)
        self.assertEqual([self.row(t, good)[0] for t in tids], ["sent"] * 3)
        self.make_due()
        self.seen.clear()
        self.reply = lambda req: httpx.Response(502)
        self.run_send()
        self.assertEqual((len(self.seen), [self.row(t, dead)[2] for t in tids]), (3, [2, 1, 1]))

    def test_yield_on_local_timeout_but_not_on_bad_secret(self):
        """读正文时总时长用完（本机侧，带 HTTP 状态）：也让位。解不开地址（不可重试）：不让位，各自立刻失败。"""
        slow, bad = self.lab_channel(), self.lab_channel({**self.bot(), "url_enc": b"broken"})
        tids = [self.alarm(self.lab) for _ in range(3)]
        with mock.patch.object(notify_wire, "send", lambda *a, **kw: notify_wire.Outcome("failed", True, 200, None, "超过总时长", local=True)):
            self.run_send()
        self.assertEqual([self.row(t, slow) for t in tids], [("queued", "retry", 1)] + [("queued", "bot_unreachable", 0)] * 2)
        self.assertEqual([self.row(t, bad) for t in tids], [("failed", "send_failed", 1)] * 3)

    def test_timeline_failure_does_not_resend(self):
        cid, tid = self.lab_channel(), self.alarm(self.lab)
        self.c.execute("ALTER TABLE alarm_event ADD CONSTRAINT zz_fail CHECK (kind <> 'notified') NOT VALID")
        with self.assertLogs("automation.notify", "ERROR") as cm:
            self.run_send()
        self.run_send()
        self.assertEqual((self.row(tid, cid), len(self.seen), self.notified(tid)), (("sent", None, 1), 1, []))
        self.assertIn("时间线没写进去", cm.output[0])

    def test_odd_reply_is_recorded(self):
        """对方回的 errmsg 带 NUL、errcode 超 int4：照样记上失败，夹着 NUL 的令牌也打码。"""
        cid, token = self.lab_channel(), self.token
        for code, stored in ((93000, 93000), (2**31, None), (-2**40, None)):
            tid = self.alarm(self.lab)
            self.reply = lambda req, c=code: {"errcode": c, "errmsg": "bad\0 " + token[:6] + "\0" + token[6:]}
            self.run_send()
            status, errcode, error = self.row(tid, cid, "status, errcode, error")
            self.assertEqual((status, errcode), ("failed", stored))
            self.assertIn(f"{code} bad", error)
            self.assertNotIn(token, error)

    def test_round_time_limit(self):
        cid, tid = self.lab_channel(), self.alarm(self.lab)
        with mock.patch.object(nl, "SEND_ROUND_S", 0):
            self.run_send()
        self.assertEqual((self.row(tid, cid)[0], len(self.seen)), ("queued", 0))
        self.run_send()
        self.assertEqual(self.row(tid, cid)[0], "sent")

    def test_simulated_rechecked_by_config(self):
        """展开后站变成模拟站（库里为空、配置里是）：发送前按配置判，不发。"""
        cid, tid = self.lab_channel(), self.alarm(self.lab)
        self.expand()
        self.c.execute("UPDATE station SET simulated = NULL WHERE id = %s", (self.lab,))
        self.run_send(sim=("st-lab-01",))
        self.assertEqual((self.row(tid, cid)[:2], self.seen), (("skipped", "no_channel"), []))

    def test_recheck_before_sending(self):
        """展开之后、发送之前变了的，一律不发。"""
        other = self.q("INSERT INTO agent (code, name) VALUES ('zz-n3s', 'zz') RETURNING id")[0]
        alarm = "UPDATE alarm SET {} WHERE id = (SELECT alarm_id FROM notify_task WHERE id = %(t)s)"
        own = {"owner_kind": "agent", "agent_id": self.q("SELECT agent_id FROM station WHERE id = %s", self.lab)[0]}
        for reason, sql, kw in (
                ("channel_disabled", "UPDATE notify_channel SET enabled = false WHERE id = %(c)s", {}),
                ("url_changed", "UPDATE notify_channel SET url_hash = 'new' WHERE id = %(c)s", {}),
                ("no_channel", f"UPDATE station SET agent_id = {other} WHERE id = {self.lab}", own),   # 换了服务商：旧群不再收
                ("no_channel", "DELETE FROM notify_subscription WHERE channel_id = %(c)s", {}),
                ("spam_guard", "UPDATE notify_subscription SET scope = 'all', station_ids = '{}' WHERE channel_id = %(c)s", {}),
                ("suppressed", alarm.format("suppressed = true"), {}),
                ("ended", alarm.format("ended_at = now()"), {}),
                ("stale", "UPDATE notify_task SET created_at = now() - interval '31 minutes' WHERE id = %(t)s", {}),
                (None, "UPDATE notify_task SET created_at = now() - interval '29 minutes' WHERE id = %(t)s", {})):
            with self.subTest(reason=reason, sql=sql):
                self.c.execute("SAVEPOINT one")
                self.seen.clear()
                cid, tid = self.lab_channel(**kw), self.alarm(self.lab, severity="warning")
                self.expand()
                self.assertEqual(self.row(tid, cid)[0], "queued")
                self.c.execute(sql, {"c": cid, "t": tid})
                self.run_send()
                self.assertEqual(self.row(tid, cid), ("skipped", reason, 0) if reason else ("sent", None, 1))
                self.assertEqual(len(self.seen), 0 if reason else 1)
                self.c.execute("ROLLBACK TO one")

    def test_one_shot_event_is_sent(self):
        """gateway_new_ip 开出时就带 ended_at：照样入队、展开、发出；放久了按时效跳过。"""
        cid = self.lab_channel()
        for n, (age, want) in enumerate((("0 minutes", ("sent", None)), ("31 minutes", ("skipped", "stale")))):
            gw = f"zz-n3-gw{n}"
            self.c.execute("INSERT INTO gateway (id, tenant_id, station_id) SELECT %s, tenant_id, id FROM station WHERE id = %s", (gw, self.lab))
            self.c.execute("SELECT _raise_gateway_alarm(%s, 'gateway_new_ip', '网关来源 IP 变化', 'zz')", (gw,))
            tid, ended = self.q("SELECT t.id, a.ended_at = a.started_at FROM notify_task t JOIN alarm a ON a.id = t.alarm_id WHERE a.subject = %s", gw)
            self.assertTrue(ended)
            self.expand()
            self.c.execute("UPDATE notify_task SET created_at = now() - %s::interval WHERE id = %s", (age, tid))
            self.run_send()
            self.assertEqual(self.row(tid, cid)[:2], want)
        self.assertIn("网关来源 IP 变化", json.loads(self.seen[0].content)["text"]["content"])

    def test_lease(self):
        cid, tid = self.lab_channel(), self.alarm(self.lab)
        self.expand()
        d = nl.claim(self.c, set())
        self.assertEqual(self.row(tid, cid, "status, attempts, extract(epoch FROM lease_until - now())::int"), ("sending", 1, 60))
        self.run_send()
        self.assertEqual(len(self.seen), 0)   # 租约没过期：不重发
        self.c.execute("UPDATE notify_delivery SET lease_until = now() - interval '1 second' WHERE id = %s", (d["id"],))
        again = nl.claim(self.c, set())       # 过期：重新领走，计次
        self.assertEqual((again["id"], again["attempts"]), (d["id"], 2))
        late = notify_wire.Outcome("failed", False, 404, None, "x")
        with self.assertLogs("automation.notify", "WARNING"):
            self.assertFalse(nl.record(self.c, d, "b", late))   # 第一次的结果晚到
        self.assertFalse(nl.record(self.c, {**again, "lease_until": again["lease_until"] - timedelta(seconds=1)}, "b", late))
        self.assertEqual((self.row(tid, cid), self.notified(tid)), (("sending", None, 2), []))
        self.assertTrue(nl.record(self.c, again, "b", notify_wire.Outcome("sent", False, 200, 0)))
        self.assertEqual((self.row(tid, cid), self.notified(tid)), (("sent", None, 2), ["sent"]))

    def test_expired_lease_is_not_resent_forever(self):
        cid, tid = self.lab_channel(), self.alarm(self.lab)
        self.expand()
        self.c.execute("UPDATE notify_delivery SET status = 'sending', attempts = 4, lease_until = now() WHERE task_id = %s", (tid,))
        self.run_send()
        self.assertEqual((self.row(tid, cid), self.seen, self.notified(tid)), (("failed", "lease_expired", 4), [], ["failed"]))

    def test_switch_off_clears_deliveries(self):
        cid = self.lab_channel()
        ids = {s: self.q("INSERT INTO notify_delivery (channel_id, url_hash, kind, status, due_at, lease_until) VALUES (%s, 'h', 'test', %s, "
                         "now() + interval '1 hour', now() + %s::interval) RETURNING id", cid, s.split()[0], lease)[0]
               for s, lease in (("queued", None), ("held", None), ("sending", "1 minute"), ("sending expired", "-1 second"))}
        self.run_send(on=False)
        got = {s: self.q("SELECT status, reason FROM notify_delivery WHERE id = %s", i) for s, i in ids.items()}
        off = ("skipped", "disabled")
        self.assertEqual((got, self.seen), ({"queued": off, "held": off, "sending": ("sending", None), "sending expired": off}, []))

    def test_test_message(self):
        """测试消息先发；渠道没启用也发；换了地址或放了 30 分钟不发。"""
        fb = self.channel(**self.bot(), is_fallback=True)
        tid = self.alarm(self.lab)
        self.expand()
        new = {k: self.channel(**self.bot(), name=f"zz{k}", enabled=False) for k in ("ok", "changed", "stale")}
        ids = {k: self.q("SELECT notify_request_test(%s, NULL)", c)[0] for k, c in new.items()}
        self.c.execute("UPDATE notify_channel SET url_hash = 'new' WHERE id = %s", (new["changed"],))
        self.c.execute("UPDATE notify_delivery SET created_at = now() - interval '31 minutes' WHERE id = %s", (ids["stale"],))
        self.run_send()
        self.assertEqual({k: self.q("SELECT status, reason FROM notify_delivery WHERE id = %s", i) for k, i in ids.items()},
                         {"ok": ("sent", None), "changed": ("skipped", "url_changed"), "stale": ("skipped", "stale")})
        texts = [json.loads(r.content)["text"]["content"] for r in self.seen]
        self.assertEqual((len(texts), self.row(tid, fb)[0]), (2, "sent"))
        self.assertTrue(texts[0].startswith("刻度云通知测试：zzok，"), texts[0])

    def chan(self, cid, cols="enabled, fail_streak, disabled_reason"):
        return self.q(f"SELECT {cols} FROM notify_channel WHERE id = %s", cid)

    def streak(self, cid, n):
        self.c.execute("UPDATE notify_channel SET fail_streak = %s WHERE id = %s", (n, cid))

    def system(self):
        return self.c.execute("SELECT channel_id, body, status, task_id, alarm_id FROM notify_delivery WHERE kind = 'system' ORDER BY id").fetchall()

    def audits(self, cid):
        return self.c.execute("SELECT agent_id, station_id, tenant_id, detail FROM audit_log WHERE action = 'notify.channel_auto_disable' "
                              "AND target_id = %s", (str(cid),)).fetchall()

    def test_five_failures_disable_channel(self):
        """连续 5 条最终失败：停用 + 审计 + 兜底群一条系统消息；已领走的、排队的不会再停一次。"""
        fb = self.channel(**self.bot(), is_fallback=True)
        self.c.execute("UPDATE notify_subscription SET enabled = false WHERE channel_id = %s", (fb,))
        tenant = self.q("SELECT tenant_id, agent_id FROM station WHERE id = %s", self.lab)
        cid = self.lab_channel(name="值班 +86 138-0000-1111 https://x.example/private", owner_kind="station", station_id=self.lab, tenant_id=tenant[0])
        token, rev = self.token, self.chan(cid, "rev")[0]
        self.reply = lambda req: {"errcode": 93000, "errmsg": "bad"} if token in str(req.url) else OK
        for n in range(1, 5):
            self.alarm(self.lab, severity="warning")
            self.run_send()
            self.assertEqual(self.chan(cid), (True, n, None))
        self.assertEqual((self.system(), self.audits(cid), self.chan(cid, "rev")[0]), ([], [], rev))
        tids = [self.alarm(self.lab, severity="warning") for _ in range(3)]
        self.expand()
        a, b = nl.claim(self.c, set()), nl.claim(self.c, set())
        bad = notify_wire.Outcome("failed", False, 200, 93000, "bad")
        self.c.execute("SET LOCAL ROLE newco_auto")
        self.assertTrue(nl.record(self.c, a, "x", bad) and nl.record(self.c, b, "x", bad))
        self.c.execute("RESET ROLE")
        self.assertEqual(self.chan(cid), (False, 5, "连续 5 次发送失败，自动停用"))
        self.assertEqual(self.chan(cid, "rev")[0], rev + 1)
        self.run_send()
        self.assertEqual(self.row(tids[2], cid)[:2], ("skipped", "channel_disabled"))
        (agent, station, ten, detail), = self.audits(cid)
        self.assertEqual((agent, station, ten, detail["fail_streak"]), (tenant[1], self.lab, tenant[0], 5))
        (to, body, status, task_id, alarm_id), = self.system()
        self.assertEqual((to, status, task_id, alarm_id), (fb, "sent", None, None))
        self.assertIn("通知渠道已自动停用", body)
        self.assertIn("渠道：值班 138****1111 ***\n", body)
        self.assertEqual(detail["name"], "值班 138****1111 ***")
        self.assertIn("还有 2 条待发告警不会再发到这个群", body)   # 已领走的一条 + 排着的一条
        self.assertEqual(json.loads(self.seen[-1].content)["text"], {"content": body})   # 真发到兜底群，不 @ 人
        self.assertNotIn(token, body + str(detail))

    def test_disable_message_counts_waiting_alarms(self):
        """排队、攒着、别的在途的告警投递都算；有结果的、测试消息、别的渠道的不算；没有就不写。"""
        fb, cid, other = self.channel(**self.bot(), is_fallback=True), self.lab_channel(), self.lab_channel()
        self.assertEqual(fb, self.q("SELECT id FROM notify_channel WHERE is_fallback")[0])
        d = {"id": 1, "channel_id": cid, "name": "zz", "is_fallback": False, "now": self.q("SELECT now()")[0],
             "agent_id": None, "station_id": None, "tenant_id": None}
        nl.auto_disabled(self.c, d, 5)
        self.assertNotIn("待发告警", self.system()[0][1])
        aid = self.q("SELECT alarm_id FROM notify_task WHERE id = %s", self.alarm(self.lab))[0]
        for n, (to, kind, status) in enumerate([(cid, "alarm", s) for s in ("queued", "held", "sending", "sent", "failed", "skipped")]
                                               + [(cid, "test", "queued"), (other, "alarm", "queued")]):
            self.c.execute("INSERT INTO notify_delivery (task_id, alarm_id, channel_id, url_hash, kind, status) VALUES (%s, %s, %s, 'h', %s, %s)",
                           (*((None, None) if kind == "test" else (-n - 1, aid)), to, kind, status))
        nl.auto_disabled(self.c, d, 5)
        self.assertIn("还有 3 条待发告警", self.system()[1][1])

    def test_no_response_never_disables(self):
        """本机出口断了：所有机器人都连不上。各 5 条最终失败后都还启用、不计数；严重级照样走未送达提醒。"""
        import ssl
        fb, cid = self.channel(**self.bot(), is_fallback=True), self.lab_channel()
        for exc in (httpx.ConnectTimeout("t"), httpx.ConnectError("refused"), httpx.ReadTimeout("t"), ssl.SSLError("x")):
            with self.subTest(type(exc).__name__):
                self.c.execute("SAVEPOINT one")
                tids = [self.alarm(self.lab) for _ in range(5)]

                def reply(req, exc=exc):
                    raise exc
                self.reply = reply
                for _ in range(21):   # 每轮每个机器人只试一条（其余让位）
                    self.run_send()
                    self.make_due()
                self.assertEqual([self.row(t, c)[0] for t in tids for c in (fb, cid)], ["failed"] * 10)
                self.assertEqual([self.chan(c) for c in (fb, cid)], [(True, 0, None)] * 2)
                self.assertEqual(sum("严重告警通知未送达" in r[1] for r in self.system()), 5)
                self.c.execute("ROLLBACK TO one")

    def test_concurrent_failures_disable_once(self):
        """两条连接同时记第 5 次失败：后到的等行锁，看到已停用就不再停。"""
        import psycopg
        su, a, b = (psycopg.connect(DSN, autocommit=True) for _ in range(3))
        for c in (su, a, b):
            self.addCleanup(c.close)
        self.c.rollback()
        bot = self.bot(name=f"zz-{uuid.uuid4().hex}", owner_kind="platform", url_tail="abcd", enabled=True, fail_streak=4)
        self.addCleanup(su.execute, "DELETE FROM notify_channel WHERE name = %s", (bot["name"],))
        cid = su.execute(f"INSERT INTO notify_channel ({', '.join(bot)}, verified_at) VALUES ({', '.join(['%s'] * len(bot))}, now()) RETURNING id",
                         list(bot.values())).fetchone()[0]
        d, calls = {**bot, "channel_id": cid}, []
        with mock.patch.object(nl, "auto_disabled", lambda c, d, n: calls.append(n)):   # 审计表只追加，不真提交
            t = threading.Thread(target=nl.count_failure, args=(b, d), daemon=True)
            with a.transaction():
                nl.count_failure(a, d)
                t.start()
                end = time.monotonic() + 10
                while time.monotonic() < end and not su.execute("SELECT cardinality(pg_blocking_pids(%s))", (b.info.backend_pid,)).fetchone()[0]:
                    time.sleep(0.02)
                self.assertLess(time.monotonic(), end)
            t.join(10)
        self.assertEqual((calls, su.execute("SELECT enabled, fail_streak FROM notify_channel WHERE id = %s", (cid,)).fetchone()), ([5], (False, 5)))

    def test_what_counts_as_failure(self):
        """成功清零；限频、重试中、本机侧失败、结果没记上、测试消息、换了机器人的旧结果都不计。"""
        cid, out = self.lab_channel(), notify_wire.Outcome
        for what, o, sql, want in (
                ("最终失败", out("failed", False, 404), None, 4), ("成功", out("sent", False, 200, 0), None, 0),
                ("限频", out("rate_limited", False, 429), None, 3), ("还要重试", out("failed", True, 502), None, 3),
                ("本机侧", out("failed", False, 200, local=True), None, 3), ("没有响应", out("failed", False), None, 3),
                ("5xx", out("failed", False, 502), None, 4),
                ("换了地址", out("failed", False, 404), "url_hash = 'new'", 3), ("换了密钥", out("sent", False, 200, 0), "secret_enc = 'new'", 3)):
            with self.subTest(what):
                self.c.execute("SAVEPOINT one")
                self.streak(cid, 3)
                self.alarm(self.lab)
                self.expand()
                d = nl.claim(self.c, set())
                if sql:
                    self.c.execute(f"UPDATE notify_channel SET {sql}, verified_at = now() WHERE id = %s", (cid,))
                    self.c.execute("UPDATE notify_channel SET enabled = true, verified_at = now() WHERE id = %s", (cid,))
                self.assertTrue(nl.record(self.c, d, "b", o))
                self.assertEqual(self.chan(cid, "fail_streak")[0], want)
                self.c.execute("ROLLBACK TO one")
        self.streak(cid, 4)
        tid = self.alarm(self.lab)
        self.expand()
        self.c.execute("UPDATE notify_delivery SET status = 'sending', attempts = 4, lease_until = now() WHERE task_id = %s", (tid,))
        for reply in ({"errcode": 93000}, OK):
            self.q("SELECT notify_request_test(%s, NULL)", cid)
            self.reply = lambda req, r=reply: r
            self.run_send()
        self.assertEqual((self.row(tid, cid)[1], len(self.seen), self.chan(cid)), ("lease_expired", 2, (True, 4, None)))

    def test_critical_undelivered_tells_fallback(self):
        fb = self.channel(**self.bot(), is_fallback=True)
        self.c.execute("UPDATE notify_subscription SET enabled = false WHERE channel_id = %s", (fb,))
        cid = self.lab_channel({**self.bot(), "url_enc": b"broken"}, name="值班群")   # 本机侧失败不计次，但照样没送达
        self.alarm(self.lab, severity="warning")
        self.run_send()
        self.assertEqual(self.system(), [])
        tid = self.alarm(self.lab, "pressure_low")
        self.run_send()
        (to, body, status, *_), = self.system()
        self.assertEqual((to, status, self.chan(cid)), (fb, "sent", (True, 0, None)))
        for part in ("严重告警通知未送达", "值班群", "出口压力低", str(self.q("SELECT alarm_id FROM notify_task WHERE id = %s", tid)[0])):
            self.assertIn(part, body)
        self.assertEqual(self.notified(tid), ["failed"])   # 系统消息发出去不算这条告警发过
        lost = self.alarm(self.lab)   # 次数用完、结果没记上的也要告诉
        self.expand()
        self.c.execute("UPDATE notify_delivery SET status = 'sending', attempts = 4, lease_until = now() WHERE task_id = %s", (lost,))
        self.run_send()
        self.assertEqual(len(self.system()), 2)

    def test_fallback_failure_does_not_loop(self):
        """兜底群自己失败、被停用：不再产生系统消息，只有审计和 error 日志。没有兜底群也只记日志。"""
        fb = self.channel(**self.bot(), is_fallback=True)
        self.reply = lambda req: {"errcode": 93000}
        self.alarm()
        self.run_send()
        self.assertEqual((self.system(), self.chan(fb)[:2]), ([], (True, 1)))   # 还启用着，也不给自己发
        self.streak(fb, 3)
        self.alarm()
        self.c.execute("INSERT INTO notify_delivery (channel_id, url_hash, kind, body) SELECT id, url_hash, 'system', 'zz' FROM notify_channel WHERE id = %s", (fb,))
        with self.assertLogs("automation.notify", "ERROR") as cm:
            self.run_send()
        self.assertEqual((len(self.system()), self.chan(fb)[:2], len(self.audits(fb))), (1, (False, 5), 1))
        logs = "\n".join(cm.output)
        for part in ("严重告警通知未送达", "通知渠道已自动停用", "这就是兜底群", "没送达兜底群"):
            self.assertIn(part, logs)
        cid = self.lab_channel()
        self.streak(cid, 4)
        self.alarm(self.lab)
        with self.assertLogs("automation.notify", "ERROR") as cm:
            self.run_send()
        self.assertEqual((len(self.system()), self.chan(cid)[0], len(self.audits(cid))), (1, False, 1))
        self.assertIn("没有可用的兜底群", "\n".join(cm.output))

    def test_system_message_only_to_current_fallback(self):
        old = self.channel(**self.bot(), is_fallback=True)
        self.c.execute("INSERT INTO notify_delivery (channel_id, url_hash, kind, body) SELECT id, url_hash, 'system', 'zz' FROM notify_channel WHERE id = %s", (old,))
        self.c.execute("UPDATE notify_channel SET is_fallback = false WHERE id = %s", (old,))
        with self.assertLogs("automation.notify", "ERROR"):
            self.run_send()
        self.assertEqual((self.seen, self.system()[0][2]), ([], "skipped"))

    def test_system_message_when_fallback_disabled_meanwhile(self):
        fb = self.channel(**self.bot(), is_fallback=True)
        did = self.q("INSERT INTO notify_delivery (channel_id, url_hash, kind, body) SELECT id, url_hash, 'system', 'zz' FROM notify_channel "
                     "WHERE id = %s RETURNING id", fb)[0]
        self.c.execute("UPDATE notify_channel SET enabled = false WHERE id = %s", (fb,))
        with self.assertLogs("automation.notify", "ERROR"):
            self.run_send()
        self.assertEqual((self.seen, self.q("SELECT status, reason FROM notify_delivery WHERE id = %s", did)), ([], ("skipped", "channel_disabled")))

    def test_side_writes_do_not_roll_back_result(self):
        """测通时间、未送达提醒写不进去：只记日志，投递的结果照记、不重发。"""
        self.channel(**self.bot(), is_fallback=True)
        self.c.execute("UPDATE notify_subscription SET enabled = false")
        new = self.channel(**self.bot(), enabled=False)
        self.c.execute("UPDATE notify_channel SET verified_at = NULL WHERE id = %s", (new,))
        did = self.q("SELECT notify_request_test(%s, NULL)", new)[0]
        self.c.execute("ALTER TABLE notify_channel ADD CONSTRAINT zz_fail CHECK (verified_at IS NULL) NOT VALID")
        with self.assertLogs("automation.notify", "ERROR") as cm:
            self.run_send()
        self.run_send()
        self.assertEqual((self.q("SELECT status FROM notify_delivery WHERE id = %s", did)[0], len(self.seen)), ("sent", 1))
        self.assertIn("测通时间没写进去", cm.output[0])
        self.c.execute("ALTER TABLE notify_channel DROP CONSTRAINT zz_fail")
        cid, tid = self.lab_channel(), self.alarm(self.lab)
        self.c.execute("ALTER TABLE notify_delivery ADD CONSTRAINT zz_fail CHECK (kind <> 'system') NOT VALID")
        self.reply = lambda req: {"errcode": 93000}
        with self.assertLogs("automation.notify", "ERROR") as cm:
            self.run_send()
        self.run_send()
        self.assertEqual((self.row(tid, cid)[0], len(self.seen), self.notified(tid), self.chan(cid, "fail_streak")[0]), ("failed", 2, ["failed"], 1))
        self.assertIn("未送达提醒没写进去", cm.output[0])

    def test_disable_is_atomic(self):
        """审计写不进去：停用一起回滚，投递的失败照记；不会出现「停了但没审计」。"""
        cid = self.lab_channel()
        self.streak(cid, 4)
        self.reply = lambda req: {"errcode": 93000}
        self.c.execute("ALTER TABLE audit_log ADD CONSTRAINT zz_fail CHECK (action NOT LIKE 'notify.%') NOT VALID")
        tid = self.alarm(self.lab, severity="warning")
        with self.assertLogs("automation.notify", "ERROR") as cm:
            self.run_send()
        self.assertEqual((self.row(tid, cid)[0], self.chan(cid)), ("failed", (True, 4, None)))
        self.assertIn("连续失败次数没写进去", "\n".join(cm.output))

    def test_verified_at(self):
        """测试成功写测通时间；失败不写；在途时换了地址或密钥，结果不算到新的头上。"""
        for what, reply, sql, want in (("成功", OK, None, True), ("失败", {"errcode": 93000}, None, False),
                                       ("换地址", OK, "url_hash = 'new'", False), ("换密钥", OK, "secret_enc = 'new'", False),
                                       ("重新加密", OK, "url_enc = 'new'", False)):
            with self.subTest(what):
                cid = self.channel(**self.bot("dingtalk"), enabled=False)
                self.c.execute("UPDATE notify_channel SET verified_at = NULL WHERE id = %s", (cid,))
                did = self.q("SELECT notify_request_test(%s, NULL)", cid)[0]

                def answer(req, sql=sql, cid=cid, reply=reply):
                    if sql:
                        self.c.execute("RESET ROLE")
                        self.c.execute(f"UPDATE notify_channel SET {sql} WHERE id = %s", (cid,))
                        self.c.execute("SET LOCAL ROLE newco_auto")
                    return reply
                self.reply = answer
                self.run_send()
                self.assertEqual(self.q("SELECT status FROM notify_delivery WHERE id = %s", did)[0], "sent" if reply is OK else "failed")
                self.assertEqual(self.chan(cid, "verified_at IS NOT NULL, fail_streak, enabled"), (want, 0, False))

    def test_purge_daily(self):
        """90 天前的投递每天清一次、分批、跳过被锁的；任务不删。"""
        import psycopg
        cid, tid = self.lab_channel(), self.alarm(self.lab)
        self.c.execute("UPDATE notify_task SET created_at = now() - interval '91 days' WHERE id = %s", (tid,))
        add = ("INSERT INTO notify_delivery (channel_id, url_hash, kind, status, created_at) SELECT %s, 'h', 'test', 'sent', "
               "now() - make_interval(days => %s) FROM generate_series(1, %s)")
        self.c.execute(add, (cid, 89, 2))
        self.c.execute(add, (cid, 91, 3))

        def purge(last):
            self.c.execute("SET LOCAL ROLE newco_auto")
            out = nl.purge_daily(self.c, last)
            self.c.execute("RESET ROLE")
            return out, self.q("SELECT count(*) FROM notify_delivery WHERE channel_id = %s", cid)[0]
        today = self.q("SELECT now()::date")[0]
        with mock.patch.object(nl, "PURGE_BATCH", 2):
            self.assertEqual([purge(None), purge(None)], [(None, 3), (today, 2)])
            self.c.execute(add, (cid, 91, 1))
            self.assertEqual(purge(today), (today, 3))                        # 今天清过了
            self.assertEqual(purge(today - timedelta(days=1)), (today, 2))    # 第二天再清
            self.assertEqual(purge(None), (today, 2))                         # 同一天重启又跑一次：没到期的不动
        self.assertEqual(self.state(tid)[0], "pending")
        su = psycopg.connect(DSN, autocommit=True)
        self.addCleanup(su.close)
        self.c.rollback()
        name = f"zz-{uuid.uuid4().hex}"
        self.addCleanup(su.execute, "DELETE FROM notify_channel WHERE name = %s", (name,))
        cid = su.execute("INSERT INTO notify_channel (name, kind, owner_kind) VALUES (%s, 'wecom', 'platform') RETURNING id", (name,)).fetchone()[0]
        self.addCleanup(su.execute, "DELETE FROM notify_delivery WHERE channel_id = %s", (cid,))
        su.execute(add, (cid, 91, 2))
        self.addCleanup(self.c.rollback)
        self.c.execute("SET LOCAL lock_timeout = '1s'")
        with su.transaction():
            su.execute("SELECT 1 FROM notify_delivery WHERE id = (SELECT min(id) FROM notify_delivery WHERE channel_id = %s) FOR UPDATE", (cid,))
            self.assertEqual(purge(None)[1], 1)

    def test_purge_keeps_what_is_still_needed(self):
        """没结果的、刚发出的、告警没恢复或恢复不满 90 天的都留着；有结果且都过期的才删。"""
        cid, want = self.lab_channel(), {}
        for n, (status, sent, ended, kept) in enumerate((
                ("queued", None, 100, True), ("held", None, 100, True), ("sending", None, 100, True),
                ("sent", 0, 100, True), ("sent", 89, 100, True), ("sent", 100, None, True), ("sent", 100, 89, True), ("failed", None, None, True),
                ("sent", 91, 91, False), ("failed", None, 91, False), ("skipped", None, 91, False), ("merged", None, 91, False))):
            aid = self.q("SELECT alarm_id FROM notify_task WHERE id = %s", self.alarm(self.lab))[0]
            self.c.execute("UPDATE alarm SET started_at = now() - interval '200 days', ended_at = now() - make_interval(days => %s) WHERE id = %s",
                           (ended, aid))
            did = self.q("INSERT INTO notify_delivery (task_id, alarm_id, channel_id, url_hash, kind, status, created_at, sent_at) VALUES "
                         "(%s, %s, %s, 'h', 'alarm', %s, now() - interval '100 days', now() - make_interval(days => %s)) RETURNING id",
                         -n - 1, aid, cid, status, sent)[0]
            want[did] = kept
        self.c.execute("SET LOCAL ROLE newco_auto")
        nl.purge_daily(self.c, None)
        self.c.execute("RESET ROLE")
        left = {r[0] for r in self.c.execute("SELECT id FROM notify_delivery WHERE channel_id = %s", (cid,))}
        self.assertEqual({i: i in left for i in want}, want)

    def test_http_outside_transaction_and_stop(self):
        """真提交：发 HTTP 时连接不在事务里、别的连接已看得到 sending；停止信号来了不发下一条。"""
        import psycopg
        su, auto = psycopg.connect(DSN, autocommit=True), psycopg.connect(DSN, autocommit=True)
        self.addCleanup(su.close)
        self.addCleanup(auto.close)
        self.others(su)
        auto.execute("SET lock_timeout = '1s'")   # 没跳过被锁的行就报错，不挂住
        bot = self.bot(name=f"zz-{uuid.uuid4().hex}", owner_kind="platform", url_tail="abcd")
        cid = su.execute(f"INSERT INTO notify_channel ({', '.join(bot)}) VALUES ({', '.join(['%s'] * len(bot))}) RETURNING id",
                         list(bot.values())).fetchone()[0]
        self.addCleanup(su.execute, "DELETE FROM notify_channel WHERE id = %s", (cid,))
        self.addCleanup(su.execute, "DELETE FROM notify_delivery WHERE channel_id = %s", (cid,))
        status = "SELECT array_agg(status ORDER BY id) FROM notify_delivery WHERE channel_id = %s"
        su.execute("INSERT INTO notify_delivery (channel_id, url_hash, kind, due_at) SELECT %s, %s, 'test', now() - interval '1 day' "
                   "FROM generate_series(1, 2)", (cid, bot["url_hash"]))
        auto.execute("SET ROLE newco_auto")
        during = []

        def reply(req):
            during.append((auto.info.transaction_status.name, su.execute(status, (cid,)).fetchone()[0]))
            self.stop.set()
            return OK
        self.reply = reply
        self.assertEqual(nl.send_due(auto, self.stop, self.sk, "admin.example.com", set()), 1)
        self.assertEqual(during, [("IDLE", ["sending", "queued"])])
        self.assertEqual(su.execute(status, (cid,)).fetchone()[0], ["sent", "queued"])


if __name__ == "__main__":
    unittest.main()
