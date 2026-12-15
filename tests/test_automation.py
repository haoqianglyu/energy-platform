"""自动化 A 期 N3a：automation 服务骨架 + 通知任务展开 / 路由（newco/automation；设计 §6.2、§6.4 标 N3 的行、§9、§11.2 N3）。

不外发：N3a 没有发送环节。库用例要 TEST_DB_DSN；展开都以 newco_auto 的身份跑（顺带验证 99zz 的授权够用），在回滚的事务里做。
"""
import logging
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import yaml

from newco import notify_wire
from newco.automation import __main__ as service
from newco.automation import notify_loop as nl

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
LAB, OTHER = 7, 8


def task(**kw):
    return {"kind": "triggered", "rule": "pressure_low", "suppressed": False, "severity": "critical", "simulated": False,
            "station_id": OTHER, "agent_id": 1, "tenant_id": "t", **kw}


def sub(**kw):
    return {"channel_id": 1, "url_hash": b"h", "owner_kind": "platform", "agent_id": None, "tenant_id": None, "station_id": None,
            "is_fallback": False, "scope": "all", "station_ids": [], "min_severity": "warning", "include_simulated": False, **kw}


class RouteTest(unittest.TestCase):
    def test_skip_reason(self):
        for kw, want in (({}, None), ({"kind": "reopened"}, None), ({"kind": "unsuppressed"}, None),
                         ({"kind": "recovered"}, "before_n6"), ({"kind": "escalate"}, "before_n6"),
                         ({"kind": "assigned"}, "no_personal"), ({"rule": "ur_12"}, "rule_no_notify"),
                         ({"rule": "urgent"}, None), ({"suppressed": True}, "suppressed")):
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
        on = {**ok, "ALARM_NOTIFY": "1"}
        self.assertIn("N3b", service.startup_problem(on))                           # 钥匙齐了也不能开：还没有发送环节
        with mock.patch.object(nl, "SENDER_READY", True):
            self.assertIsNone(service.startup_problem(on))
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

    def test_lock_number_unique(self):
        from newco import diag_task as d
        self.assertNotIn(nl.LOCK_NOTIFY_SEND, (d.LOCK_DIAG, d.LOCK_ALARM, d.LOCK_LIFECYCLE))

    def test_compose(self):
        svc = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"]
        a = svc["automation"]
        self.assertEqual((a["profiles"], a["mem_limit"], a["restart"], a["environment"]["DB_USER"], a["environment"]["ALARM_NOTIFY"]),
                         (["automation"], "200m", "unless-stopped", "newco_auto", "${ALARM_NOTIFY:-0}"))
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
        rounds = []

        def tick(c, on, sim):
            rounds.append(c)
            if len(rounds) == 2:
                c.closed = True   # 第二轮：连接断了 → 重连
            if len(rounds) == 3:
                stop.set()
                return 0
            raise RuntimeError("boom 13800001111 https://x/?key=" + "-".join(("fake", "value", "only")))
        with mock.patch.multiple(nl, tick=tick, ROUND_S=0.01, RECONNECT_S=0.01), self.assertLogs("automation.notify") as cm:
            nl.run(stop, C, True)
        self.assertEqual((len(rounds), len(conns)), (3, 2))
        logs = "\n".join(cm.output)
        self.assertIn("boom", logs)
        for leak in ("13800001111", "fake-value-only"):
            self.assertNotIn(leak, logs)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ExpandDbTest(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.c = psycopg.connect(DSN)
        self.addCleanup(self.c.close)      # 不提交：关连接即回滚
        self.c.execute("UPDATE notify_task SET status = 'skipped' WHERE status = 'pending'")
        self.c.execute("UPDATE notify_channel SET enabled = false")
        self.c.execute("UPDATE station SET simulated = false WHERE code IN ('st-demo-01', 'st-lab-01')")
        self.demo, self.agent = self.q("SELECT id, agent_id FROM station WHERE code = 'st-demo-01'")
        self.lab = self.q("SELECT id FROM station WHERE code = 'st-lab-01'")[0]
        self.n = 0

    def q(self, sql, *a):
        return self.c.execute(sql, a).fetchone()

    def alarm(self, station=None, rule=None):
        """插一条严重告警，触发器入队；返回任务 id。"""
        self.n += 1
        aid = self.q("INSERT INTO alarm (tenant_id, station_id, rule, severity, title, started_at) "
                     "SELECT tenant_id, id, %s, 'critical', 'zz', now() FROM station WHERE id = %s RETURNING id",
                     rule or f"zz_n3_{self.n}", station or self.demo)[0]
        return self.q("SELECT id FROM notify_task WHERE alarm_id = %s", aid)[0]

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
            "INSERT INTO alarm (tenant_id, station_id, rule, severity, title, started_at) SELECT tenant_id, id, 'zz_n3_lock' || g, "
            "'critical', 'zz', now() FROM station, generate_series(1, 2) g WHERE code = 'st-demo-01' RETURNING id")]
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
        with mock.patch.object(nl, "SKIP_BATCH", 2):
            self.assertEqual([self.expand(on=False) for _ in range(3)], [2, 1, 0])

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
        self.c.rollback()
        i = conninfo_to_dict(DSN)
        env = {**os.environ, "DB_HOST": i["host"], "DB_NAME": i["dbname"], "DB_USER": i["user"], "DB_PASSWORD": i.get("password") or "x",
               "PGPORT": str(i.get("port", 5432)), "ALARM_NOTIFY": "0"}
        su.execute("SELECT pg_advisory_lock(%s)", (nl.LOCK_NOTIFY_SEND,))
        su.execute("DELETE FROM alarm WHERE rule = 'zz_n3_proc'")
        self.addCleanup(su.execute, "DELETE FROM alarm WHERE rule = 'zz_n3_proc'")
        tid = su.execute("WITH a AS (INSERT INTO alarm (tenant_id, station_id, rule, severity, title, started_at) SELECT tenant_id, id, "
                         "'zz_n3_proc', 'critical', 'zz', now() FROM station WHERE code = 'st-demo-01' RETURNING id) SELECT id FROM a").fetchone()[0]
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


if __name__ == "__main__":
    unittest.main()
