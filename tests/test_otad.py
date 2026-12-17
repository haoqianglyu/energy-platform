"""网关远程升级的平台引擎（newco/otad.py）。纯逻辑直接跑；库用例要 TEST_DB_DSN：假 broker + 可拨的时钟 + 用 configd 的库账号跑状态机，
发出去的指令都用网关升级器那份验签代码验一遍。"""
import datetime as dt
import json
import os
import unittest
import uuid
from unittest import mock

from newco import api  # noqa: F401  先加载 api（同 test_configd）
from newco import configd, otad
from newco.ota.verify import verify_command
from test_configd import FakeBroker

DSN = os.environ.get("TEST_DB_DSN")
STATS = {"baseline": {"s": 900, "attempts": 900, "ok": 890, "ratio": 0.99}, "trial": {"s": 600, "attempts": 600, "ok": 590, "ratio": 0.98}}


class PureTest(unittest.TestCase):
    def test_off_by_default(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("GATEWAY_OTA", None)
            self.assertFalse(otad.enabled())

    def test_parse_ack(self):
        ok = {"n": 3, "seq": 7, "phase": "trial", "result": None, "reason": "", "detail": "", "from": "0.4.0", "waiting": "network", "stats": STATS,
              "progress": {"bytes": 5, "size": 9}, "elapsed_s": 10}
        self.assertEqual(otad.parse_ack({**ok, "token": "x", "junk": ["y"] * 5000}), ok)
        self.assertIsNone(otad.parse_ack({**ok, "seq": None})["seq"])
        for k, v in (("n", 0), ("n", True), ("n", "3"), ("n", 2 ** 60), ("seq", -1), ("seq", "7"), ("phase", "x"), ("phase", None), ("phase", []), ("result", "x"), ("result", {})):
            with self.subTest(k=k, v=v):
                try:
                    self.assertIsNone(otad.parse_ack({**ok, k: v}))
                except TypeError:
                    self.fail("不可哈希的值不能抛错")
        got = otad.parse_ack({**ok, "reason": "a\0b\n" + "长" * 999, "from": "0.4", "stats": {"baseline": {"ratio": "1", "ok": float("nan"), "s": 1}, "trial": 3},
                              "progress": {"bytes": -1, "size": 9}, "waiting": 5})
        self.assertEqual((got["reason"][:3], len(got["reason"]), got["stats"]), ("ab长", 300, {"baseline": {"s": 1}}))
        self.assertTrue({"from", "progress", "waiting"}.isdisjoint(got))
        self.assertLess(len(json.dumps(got)), 4000)

    def test_stage_sizes(self):
        for n, want in ((1, [1]), (2, [1, 2]), (3, [1, 2, 3]), (5, [1, 2, 3, 5]), (10, [1, 2, 5, 10]), (30, [1, 3, 15, 30]), (300, [1, 30, 150, 300])):
            self.assertEqual(otad.stage_sizes(n), want)
        for n in range(1, 400):
            s = otad.stage_sizes(n)
            self.assertEqual((s, s[-1], len(s) <= 4), (sorted(set(s)), n, True))

    def test_pause_at(self):
        self.assertEqual([otad.pause_at(n) for n in (1, 20, 21, 150)], [1, 1, 2, 8])

    def test_worse(self):
        for a, b, want in ((1, .69, True), (1, .71, False), (.2, .1, True), (0, 0, False), (None, .1, False), (.5, None, False)):
            s = {"baseline": {"ratio": a} if a is not None else {}, "trial": {"ratio": b} if b is not None else {}}
            self.assertEqual(otad.worse(s), want, (a, b))
        self.assertFalse(otad.worse(None))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class EngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.cd = psycopg.connect(DSN, autocommit=True)
        cls.cd.execute("SET ROLE newco_configd")                # 同时验证 GRANT 够用
        cls.sid, cls.tenant, cls.code = cls.su.execute("SELECT id, tenant_id, code FROM station ORDER BY id LIMIT 1").fetchone()
        cls.signer = configd.Signer.generate()

    @classmethod
    def tearDownClass(cls):
        cls.cd.close()
        cls.su.close()

    def setUp(self):
        self.t, self.on, self.broker = dt.datetime.now(dt.timezone.utc), True, FakeBroker()
        self.eng = configd.Engine(self.cd, self.broker.publish, self.signer, now=lambda: self.t, pushing=lambda: False)
        self.ota = otad.OtaEngine(self.cd, self.broker.publish, self.signer, now=lambda: self.t, on=lambda: self.on)
        self.eng.on_ota_ack = self.ota.on_ack
        self.n, self.gws, self.ver = 0, [], f"9.{uuid.uuid4().int % 9999}.{uuid.uuid4().int % 9999}"
        self.rel = self.q("INSERT INTO gateway_release (version, manifest, kid, git_sha, rollback_floor, min_from, base_layout, buffer_writes, buffer_reads, "
                          "keys_seq, status) VALUES (%s, %s, %s, %s, '0.4.0', '0.4.0', 1, 1, '{1}', 1, 'ready') RETURNING id", self.ver, "m" * 2000, "0" * 16, "0" * 40)[0]
        self.ro = self.q("INSERT INTO gateway_rollout (release_id, stage_sizes, status, stage, window_start, window_end) VALUES (%s, '{1,9}', 'running', 1, '00:00', '24:00') "
                         "RETURNING id", self.rel)[0]
        self.addCleanup(self.clean)

    def clean(self):
        x = self.su.execute
        x("DELETE FROM gateway_rollout_target WHERE rollout_id = %s", (self.ro,))
        x("DELETE FROM gateway_rollout WHERE id = %s", (self.ro,))
        x("DELETE FROM gateway_release WHERE id = %s", (self.rel,))
        for g in self.gws:
            x("DELETE FROM alarm WHERE subject = %s", (g,))
            for tab in ("gateway_ota_state", "gateway_config_state", "ingest_batch"):
                x(f"DELETE FROM {tab} WHERE gateway_id = %s", (g,))
            x("DELETE FROM gateway WHERE id = %s", (g,))

    # ---------- 工具 ----------
    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def add(self, status="queued", online=True, data=True, stage=1):
        g = f"gw-zo{uuid.uuid4().hex[:6]}"
        self.gws.append(g)
        self.q("INSERT INTO gateway (id, tenant_id, station_id, name, status, config_source) VALUES (%s, %s, %s, 'ota', 'active', 'yaml') RETURNING id",
               g, self.tenant, self.sid)
        self.online(g, online)
        if data:
            self.data(g, -60)
        self.q("INSERT INTO gateway_rollout_target (rollout_id, gateway_id, stage, ord, to_version, status) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
               self.ro, g, stage, len(self.gws), self.ver, status)
        return g

    def topic(self, g, kind="ota"):
        return f"v1/{self.tenant}/{self.code}/{g}/{kind}"

    def online(self, g, on=True, version="0.4.0", caps=("ota.v1",)):
        self.eng.handle(self.topic(g, "status"), json.dumps({"status": "online", "version": version, "caps": caps} if on else {"status": "offline"}).encode())

    def data(self, g, at=0):
        self.su.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, n_rows, ts_recv) VALUES (%s, %s, %s, 1, 1, 1, %s)",
                        (self.tenant, g, uuid.uuid4(), self.t + dt.timedelta(seconds=at)))

    def ack(self, g, phase, result=None, seq=None, n=None, **kw):
        self.n += not n
        self.eng.handle(self.topic(g, "ota/ack"), json.dumps({"gateway": g, "n": n or self.n, "seq": seq or self.seq(g), "phase": phase, "result": result, **kw}).encode())

    def seq(self, g):
        return self.row(g, "cmd_seq")

    def row(self, g, *cols):
        r = self.q(f"SELECT {', '.join(cols or ('status',))} FROM gateway_rollout_target WHERE gateway_id = %s", g)
        return r if len(cols) > 1 else r[0]

    def tick(self, s=0):
        self.t += dt.timedelta(seconds=s)
        self.ota.tick()

    def cmd(self, g):
        m = self.broker.retained.get(self.topic(g))
        return m and verify_command(m, self.signer.public_b64, g)

    def alarm(self, g):
        r = self.q("SELECT descr FROM alarm WHERE rule = 'ota_failed' AND subject = %s AND ended_at IS NULL", g)
        return r and r[0]

    def to_trial(self, g):
        self.tick()
        self.ack(g, "trial")
        self.assertEqual(self.row(g), "trial")

    # ---------- 走通 ----------
    def test_install(self):
        g = self.add()
        self.tick()
        c = self.cmd(g)
        self.assertEqual((c["action"], c["seq"], c["rollout"], c["release"], c["artifact_path"]), ("install", 1, self.ro, "m" * 2000, "/api/gateway/ota/a/"))
        import hashlib
        self.assertEqual(self.row(g, "status", "cmd_seq", "token_hash", "from_version"), ("sent", 1, hashlib.sha256(c["token"].encode()).hexdigest(), "0.4.0"))
        self.tick(60)
        self.assertEqual(self.broker.count(self.topic(g)), 1)                  # 没到重发的点
        for phase, st in (("accepted", "accepted"), ("downloading", "accepted"), ("baseline", "accepted"), ("trial", "trial")):
            self.ack(g, phase)
            self.assertEqual(self.row(g, "status", "phase"), (st, phase))
        self.ack(g, "baseline", n=2)                                            # 旧编号：不理
        self.assertEqual(self.row(g), "trial")
        self.online(g, version=self.ver)
        self.ack(g, "idle", "committed", stats=STATS)
        self.tick(5)
        self.assertEqual(self.row(g), "trial")                                  # 等数据
        self.data(g)
        self.tick(5)
        self.assertEqual(self.row(g, "status", "needs_review", "clear_pending"), ("confirmed", False, True))
        self.tick(5)
        self.assertIsNone(self.cmd(g))
        self.assertFalse(self.row(g, "clear_pending"))
        self.assertIsNone(self.alarm(g))

    def test_nothing_sent_when_not_allowed(self):
        g = self.add()
        for off, on in ((lambda: setattr(self, "on", False), lambda: setattr(self, "on", True)),
                        (lambda: self.online(g, caps=("config.v1",)), lambda: self.online(g)), (lambda: self.online(g, False), lambda: self.online(g)),
                        (lambda: self.su.execute("UPDATE gateway SET status = 'disabled' WHERE id = %s", (g,)),
                         lambda: self.su.execute("UPDATE gateway SET status = 'active' WHERE id = %s", (g,))),
                        (lambda: self.su.execute("UPDATE gateway_rollout SET status = 'paused' WHERE id = %s", (self.ro,)),
                         lambda: self.su.execute("UPDATE gateway_rollout SET status = 'running' WHERE id = %s", (self.ro,))),
                        (lambda: self.su.execute("UPDATE gateway_release SET status = 'yanked' WHERE id = %s", (self.rel,)),
                         lambda: (self.su.execute("UPDATE gateway_release SET status = 'ready' WHERE id = %s", (self.rel,)), self.rollout(status="running")))):
            off()
            self.tick()
            self.assertEqual((self.row(g, "status", "message"), self.broker.log), (("queued", None), []))
            on()
        self.tick()
        self.assertEqual(self.row(g), "sent")

    def test_same_bytes_after_lost_puback(self):
        g = self.add()
        self.broker.ack = False
        self.tick()
        first = self.row(g, "status", "message")
        self.assertEqual(first[0], "queued")
        self.ack(g, "accepted")                                                 # 其实发到了：回执照收
        self.assertEqual(self.row(g), "accepted")
        g2 = self.add()
        self.tick()
        msg = self.row(g2, "message")
        self.broker.ack = True
        self.tick()
        self.assertEqual((self.broker.retained[self.topic(g2)], self.row(g2)), (msg, "sent"))

    # ---------- 等不到 ----------
    def test_resend_then_timeout(self):
        g = self.add()
        self.tick()
        msg = self.broker.retained[self.topic(g)]
        for s in (120, 300, 900):
            self.tick(s)
        self.assertEqual([p for _, p in self.broker.log], [msg] * 4)
        self.eng.handle(self.topic(g, "ota/ack"), json.dumps({"n": 9, "seq": None, "phase": "idle", "result": "rejected", "reason": "bad_kid", "detail": "钥匙不对"}).encode())
        self.tick(900)
        self.assertEqual(self.row(g), "timeout")
        self.assertIn("钥匙不对", self.alarm(g))
        self.tick()
        c = self.cmd(g)                                                          # 万一它其实在做：叫停
        self.assertEqual((c["action"], c["seq"], self.seq(g)), ("abort", 2, 1))
        self.tick(otad.ABORT_KEEP_S)
        self.tick()
        self.assertIsNone(self.cmd(g))

    def test_offline_withdrawn_then_same_command(self):
        g = self.add()
        self.tick()
        msg = self.broker.retained[self.topic(g)]
        self.online(g, False)
        self.tick(10)
        self.assertEqual(self.row(g), "waiting")
        self.online(g)
        self.tick(10)
        self.assertEqual(self.row(g, "status", "resumes"), ("sent", 1))
        self.online(g, False)
        self.tick(10)
        self.tick(otad.OFFLINE_S)
        self.assertEqual((self.row(g), self.cmd(g)), ("queued", None))
        self.tick(86400)
        self.assertEqual(self.row(g), "queued")
        self.online(g)
        self.tick()
        self.assertEqual((self.row(g), self.broker.retained[self.topic(g)]), ("sent", msg))

    def test_accepted_too_long(self):
        g = self.add()
        self.tick()
        self.ack(g, "downloading", progress={"bytes": 1, "size": 9})
        self.tick(otad.ACCEPTED_MAX_S - 60)
        self.assertEqual(self.row(g), "accepted")
        self.tick(120)
        self.tick()
        self.assertEqual((self.row(g), self.cmd(g)["action"]), ("timeout", "abort"))
        self.ack(g, "idle", "aborted", reason="平台取消")
        self.tick()
        self.assertEqual((self.row(g), self.cmd(g)), ("timeout", None))

    def test_trial_without_result(self):
        g, off = self.add(), self.add()
        self.to_trial(g)
        self.ack(off, "trial")
        self.online(off, False)
        self.tick(otad.TRIAL_MAX_S + 10)
        self.assertEqual((self.row(g), self.row(off)), ("timeout", "trial"))
        self.tick()
        self.assertEqual(self.cmd(g)["action"], "install")                      # 不叫停；它还在试运行，指令先留着
        self.ack(g, "idle", "rolled_back", reason="B1")                          # 晚到的结果只记录，这时才清
        self.tick()
        self.assertEqual((self.row(g), self.row(g, "report")["result"], self.cmd(g)), ("timeout", "rolled_back", None))
        self.tick(otad.SILENT_MAX_S)
        self.assertEqual(self.row(off), "timeout")

    # ---------- 结果 ----------
    def test_failures(self):
        for phase, result, kw, want, says in (
                ("idle", "rejected", {"reason": "disk_low", "detail": "磁盘剩余不足 1 GB"}, "failed", "磁盘剩余不足 1 GB"),
                ("idle", "failed", {"reason": "download_timeout"}, "failed", "download_timeout"),
                ("idle", "aborted", {"reason": "本机关掉了远程升级"}, "failed", "本机关掉了"),
                ("idle", "rolled_back", {"reason": "B1: 卡死", "control": "n/a"}, "rolled_back", "B1: 卡死"),
                ("idle", "rolled_back", {"reason": "B5: em-01", "control": "recovered"}, "rolled_back", "B5: em-01"),
                ("idle", "emergency_fallback", {"reason": "连续退出"}, "failed", "连续退出")):
            with self.subTest(result=result, control=kw.get("control")):
                g = self.add()
                self.to_trial(g)
                self.ack(g, phase, result, **kw)
                self.assertEqual(self.row(g), want)
                self.assertIn(says, self.alarm(g))
                self.tick()
                self.assertIsNone(self.cmd(g))
                self.assertEqual(self.rollout()[0], "paused")
                self.rollout(status="running", resumed_at=self.t)                # 接着试下一种
                self.t += dt.timedelta(seconds=1)

    def test_control_then_inconclusive(self):
        g = self.add()
        self.to_trial(g)
        self.ack(g, "idle", "rolled_back", reason="B5: em-01", control="pending")
        self.tick(otad.TRIAL_MAX_S + 10)
        self.assertEqual(self.row(g, "status", "phase"), ("trial", "control"))
        self.ack(g, "idle", "rolled_back", reason="B5: em-01", control="not_recovered")
        self.assertEqual((self.row(g), self.alarm(g)), ("inconclusive", None))

    def test_committed_but_no_data_or_wrong_version(self):
        g, same, quiet, away = self.add(), self.add(), self.add(data=False), self.add()
        self.tick()
        for x in (g, same, quiet, away):
            self.ack(x, "trial")
            self.online(x, version="0.4.0" if x == same else self.ver)
            self.ack(x, "idle", "committed", stats={**STATS, "trial": {"ratio": 0.5}})
        self.data(same, 5)
        self.online(away, False)
        self.tick(10)
        self.assertEqual(self.row(quiet, "status", "needs_review"), ("confirmed", True))       # 升级前就没数据：不要求
        self.tick(otad.DATA_S)
        self.assertEqual([self.row(x) for x in (g, same, away)], ["failed", "failed", "trial"])
        self.assertIn("没有新数据", self.alarm(g))
        self.assertIn("0.4.0", self.alarm(same))
        self.tick(3600)
        self.online(away, version=self.ver)                                      # 断了一小时回来：从上线那刻重新等
        self.tick(5)
        self.assertEqual(self.row(away), "trial")
        self.data(away)
        self.tick(5)
        self.assertEqual(self.row(away), "confirmed")

    def test_emergency_after_confirmed(self):
        g = self.add(data=False)
        self.to_trial(g)
        self.online(g, version=self.ver)
        self.ack(g, "idle", "committed")
        self.tick(5)
        self.assertEqual(self.row(g), "confirmed")
        self.ack(g, "idle", "emergency_fallback", reason="连续 5 次短命")
        self.assertEqual(self.row(g), "confirmed")
        self.assertIn("连续 5 次短命", self.alarm(g))

    # ---------- 整个任务 ----------
    def rollout(self, **kw):
        if kw:
            self.su.execute(f"UPDATE gateway_rollout SET {', '.join(f'{k} = %s' for k in kw)} WHERE id = %s", (*kw.values(), self.ro))
        return self.q("SELECT status, pause_reason, stage_done_at, finished_at FROM gateway_rollout WHERE id = %s", self.ro)

    def finish(self, g, result="committed", **kw):
        """走到有结果为止。"""
        self.ack(g, "trial")
        if result == "committed":
            self.online(g, version=self.ver)
        self.ack(g, "idle", result, **kw)
        self.data(g, 1)
        self.tick(5)

    def test_rollout_stages_and_done(self):
        a, b = self.add(), self.add("pending", stage=2)
        self.tick()
        self.assertEqual((self.row(a), self.row(b), self.rollout()[2]), ("sent", "pending", None))       # 下一批等人放
        self.finish(a)
        self.tick(60)
        st, _, done, _ = self.rollout()
        self.assertEqual((st, done), ("running", self.row(a, "finished_at")))
        self.assertEqual(self.row(b), "pending")
        self.rollout(stage=2)
        self.su.execute("UPDATE gateway_rollout_target SET status = 'queued' WHERE gateway_id = %s", (b,))
        self.tick()
        self.assertEqual((self.row(b), self.rollout()[2]), ("sent", None))
        self.finish(b)
        self.tick()
        self.assertEqual((self.rollout()[0], self.rollout()[3]), ("done", self.t))

    def test_auto_pause(self):
        fail = {"reason": "disk_full", "detail": "磁盘写满"}
        for name, step, says in (("失败", lambda g: self.ack(g, "idle", "failed", **fail), "磁盘写满"),
                                 ("回滚", lambda g: self.finish(g, "rolled_back", reason="B1"), "B1"),
                                 ("超时", lambda g: (self.ack(g, "trial"), self.tick(otad.TRIAL_MAX_S + 60)), "没有结果"),
                                 ("确认后崩溃", lambda g: (self.finish(g), self.ack(g, "idle", "emergency_fallback", reason="短命")), "短命"),
                                 ("下架", lambda g: self.su.execute("UPDATE gateway_release SET status = 'yanked' WHERE id = %s", (self.rel,)), "下架")):
            with self.subTest(name):
                self.su.execute("DELETE FROM gateway_rollout_target WHERE rollout_id = %s", (self.ro,))
                self.rollout(status="running", pause_reason="", stage=1)
                g, mate, later = self.add(), self.add(), self.add("pending", stage=2)
                self.tick()
                self.ack(mate, "trial")
                wait = self.add()
                self.online(wait, False)
                step(g)
                self.tick()
                self.assertEqual((self.rollout()[0], says in self.rollout()[1]), ("paused", True), self.rollout())
                self.online(wait)
                self.tick()
                self.assertEqual((self.row(mate) in ("trial", "timeout"), self.row(wait), self.row(later)), (True, "queued", "pending"))    # 发出去的走完，没发的不发

    def test_no_pause_for_inconclusive(self):
        g, other = self.add(), self.add()
        self.tick()
        self.finish(g, "rolled_back", reason="B5", control="not_recovered")
        self.tick()
        self.assertEqual((self.rollout()[0], self.row(other)), ("running", "sent"))

    def test_resume_is_not_paused_again(self):
        """点了继续，之前那台失败不再是由头；再失败一台才又停。"""
        a, b, c = self.add(), self.add(), self.add()
        self.tick()
        self.ack(a, "idle", "failed", reason="x")
        self.tick()
        self.assertEqual(self.rollout()[0], "paused")
        self.t += dt.timedelta(seconds=60)
        self.rollout(status="running", pause_reason="", resumed_at=self.t)
        self.tick(5)
        self.assertEqual(self.rollout()[0], "running")
        self.ack(b, "idle", "failed", reason="y")
        self.tick(5)
        self.assertEqual((self.rollout()[0], "失败 2 台" in self.rollout()[1]), ("paused", True))
        self.ack(c, "idle", "failed", reason="z")
        self.tick(60)
        self.rollout(status="running", resumed_at=self.t, stage_sizes=[3])
        self.tick(5)
        self.assertEqual(self.rollout()[0], "done")

    def test_skip_after_a_day(self):
        off, blink, caps = self.add(online=False), self.add(online=False), self.add()
        self.online(caps, caps=())
        self.su.execute("UPDATE gateway_rollout_target SET updated_at = %s WHERE rollout_id = %s", (self.t, self.ro))
        self.tick()
        self.assertEqual([self.row(x, "reason") for x in (off, caps)], ["网关不在线", "网关没有开启远程升级"])       # 页面上看得出在等什么
        self.tick(otad.SKIP_S - 600)
        self.rollout(window_start="00:00", window_end="00:01")      # 上线过一会儿，只是不在时段里
        self.online(blink)
        self.tick()
        self.online(blink, False)
        self.online(off, False)                                     # 重连后又收到一遍保留的「离线」，不重新计
        self.online(caps, caps=())
        self.tick(700)
        self.assertEqual([self.row(x) for x in (off, blink, caps)], ["skipped", "queued", "skipped"])
        self.tick(otad.SKIP_S + 60)
        self.assertEqual([self.row(x) for x in (blink, caps)], ["skipped"] * 2)
        self.assertIn("不在线", self.row(off, "reason"))
        self.assertIsNone(self.alarm(off))

    def test_skip_counts_again_after_switch_off(self):
        """急停了几天再开：这几天没看着，不能一开就跳过。"""
        g = self.add(online=False)
        self.tick()
        self.on = False
        self.tick(3 * otad.SKIP_S)
        self.on = True
        self.tick(5)
        self.assertEqual(self.row(g), "queued")
        self.tick(otad.SKIP_S + 60)
        self.assertEqual(self.row(g), "skipped")

    def test_skip_stops_what_was_sent(self):
        """发出过又撤回的：网关可能其实接了，跳过时也要叫停。"""
        g = self.add()
        self.tick()
        self.online(g, False)
        self.tick()
        self.tick(otad.OFFLINE_S + 5)
        self.assertEqual((self.row(g), self.cmd(g)), ("queued", None))
        self.tick()
        self.tick(otad.SKIP_S + 60)
        self.tick()
        self.assertEqual((self.row(g), self.cmd(g)["action"]), ("skipped", "abort"))

    def test_window(self):
        """缺省 10:00–16:00，北京时间。"""
        self.rollout(window_start="10:00", window_end="16:00")
        day = self.t.date() + dt.timedelta(days=1)
        for utc, want in (("01:59", "queued"), ("08:00", "queued"), ("02:00", "sent"), ("07:59", "sent")):
            g = self.add()
            self.t = dt.datetime.fromisoformat(f"{day}T{utc}+00:00")
            self.tick()
            self.assertEqual(self.row(g), want, utc)
            self.su.execute("DELETE FROM gateway_rollout_target WHERE gateway_id = %s", (g,))

    def test_in_flight_limit(self):
        with mock.patch.object(otad, "MAX_IN_FLIGHT", 2):
            a, b, c = self.add(), self.add(), self.add()
            self.tick()
            self.assertEqual([self.row(x) for x in (a, b, c)], ["sent", "sent", "queued"])
            self.ack(a, "accepted")
            self.tick()
            self.assertEqual(self.row(c), "queued")
            self.online(b, False)                           # 掉线等着的也占着名额：它一上线就接着做
            self.tick()
            self.tick(5)
            self.assertEqual([self.row(x) for x in (b, c)], ["waiting", "queued"])
            self.online(b)
            self.tick(5)
            self.assertEqual([self.row(x) for x in (b, c)], ["sent", "queued"])
            self.ack(a, "trial")                                                # 试运行的不占名额
            self.tick()
            self.assertEqual(self.row(c), "sent")

    def test_waits_for_config_push(self):
        g = self.add()
        self.gws.remove(g)                       # 配置版本删不掉，这台网关留在临时库里
        cid = self.q("INSERT INTO gateway_config (gateway_id, seq, cfg_version, content) VALUES (%s, 1, %s, '{}') RETURNING id", g, uuid.uuid4().hex[:12])[0]
        self.q("INSERT INTO gateway_config_push (gateway_id, config_id, seq, initiator_role, status) VALUES (%s, %s, 1, 'platform', 'received') RETURNING id", g, cid)
        self.tick()
        self.assertEqual(self.row(g), "queued")
        self.su.execute("UPDATE gateway_config_push SET status = 'applied', finished_at = %s WHERE gateway_id = %s", (self.t, g))
        self.tick(otad.CONFIG_QUIET_S - 60)
        self.assertEqual(self.row(g), "queued")
        self.tick(120)
        self.assertEqual(self.row(g), "sent")

    # ---------- 取消、换序号、重试 ----------
    def test_cancel(self):
        pend, que, sent, acc, tri = (self.add(s) for s in ("pending", "queued", "queued", "queued", "queued"))
        self.online(que, False)
        self.tick()
        self.ack(acc, "downloading")
        self.ack(tri, "trial")
        self.su.execute("UPDATE gateway_rollout SET status = 'cancelled' WHERE id = %s", (self.ro,))
        self.tick()
        self.assertEqual([self.row(x) for x in (pend, que, sent, acc, tri)], ["cancelled"] * 4 + ["trial"])
        self.assertEqual([(self.cmd(x) or {}).get("action") for x in (pend, que, sent, acc, tri)], [None, None, "abort", "abort", "install"])
        self.assertEqual([self.alarm(x) for x in (sent, acc)], [None, None])
        self.ack(acc, "idle", "aborted", reason="平台取消")
        self.tick()
        self.assertEqual((self.cmd(acc), self.row(acc)), (None, "cancelled"))

    # ---------- broker 上留着什么 ----------
    def cancel_all(self):
        self.su.execute("UPDATE gateway_rollout SET status = 'cancelled' WHERE id = %s", (self.ro,))

    def test_unknown_publish_then_paused(self):
        """发出去了但没等到 PUBACK，接着任务暂停、网关离线：当作可能已发出，撤掉。"""
        g, real = self.add(), self.broker.publish
        self.ota.publish = lambda *a: real(*a) and False
        self.tick()
        self.ota.publish = real
        self.assertEqual((self.row(g), self.cmd(g)["action"]), ("queued", "install"))
        self.su.execute("UPDATE gateway_rollout SET status = 'paused' WHERE id = %s", (self.ro,))
        self.online(g, False)
        self.tick(5)
        self.assertIsNone(self.cmd(g))

    def test_crash_between_publish_and_commit(self):
        g = self.add()
        with mock.patch.object(self.ota, "publish", lambda *a: self.broker.publish(*a) and 1 / 0), self.assertRaises(ZeroDivisionError):
            self.tick()
        self.assertEqual((self.row(g, "status", "clear_pending"), self.cmd(g)["action"]), (("queued", True), "install"))
        self.on = False
        self.tick()
        self.assertIsNone(self.cmd(g))

    def test_switch_off_withdraws(self):
        """急停：网关还没接的撤回来，开关再打开也要它在线才重新发。"""
        off, on = self.add(), self.add()
        self.tick()
        msg = self.broker.retained[self.topic(on)]
        self.online(off, False)
        self.on = False
        self.tick(5)
        self.assertEqual([(self.row(x), self.cmd(x)) for x in (off, on)], [("queued", None)] * 2)
        self.ack(on, "accepted")                                # 撤之前它已经拿走了：指令放回去，让它走完
        self.tick(5)
        self.assertEqual((self.row(on), self.broker.retained[self.topic(on)]), ("accepted", msg))
        self.on = True
        self.tick(5)
        self.assertEqual((self.row(off), self.cmd(off)), ("queued", None))

    def test_withdrawn_without_puback_then_accepted(self):
        """撤回的空消息 broker 收下了、PUBACK 没回来，网关这时说在做了：指令照样放回去。"""
        off, idle = self.add(), self.add()
        self.tick()
        msg, real = {g: self.broker.retained[self.topic(g)] for g in (off, idle)}, self.broker.publish
        self.online(idle, False)
        self.tick(5)
        self.assertEqual(self.row(idle), "waiting")
        self.on = False
        self.ota.publish = lambda *a: real(*a) and False
        self.tick(5)
        self.ota.publish = real
        self.assertEqual([(self.row(g), self.cmd(g)) for g in (off, idle)], [("sent", None), ("waiting", None)])
        for g in (off, idle):
            self.online(g)
            self.ack(g, "accepted")
        self.tick(5)
        self.assertEqual({g: self.broker.retained.get(self.topic(g)) for g in (off, idle)}, msg)

    def test_cancelled_then_switch_off(self):
        g = self.add()
        self.tick()
        self.cancel_all()
        self.broker.ack = False                                 # 叫停时 broker 正好断着，接着开关关了
        self.tick()
        self.broker.ack, self.on = True, False
        self.tick(5)
        self.assertEqual((self.row(g), self.cmd(g)["action"]), ("cancelled", "abort"))

    def test_abort_waits_for_offline_gateway(self):
        """装好了在断网等着的网关，回来之前叫停一直在。"""
        g = self.add()
        self.tick()
        self.ack(g, "baseline")
        self.online(g, False)
        self.cancel_all()
        self.tick()
        for _ in range(72):
            self.tick(3600)
        self.assertEqual((self.row(g), self.cmd(g)["action"]), ("cancelled", "abort"))
        self.online(g)
        self.tick(1800)
        self.assertEqual(self.cmd(g)["action"], "abort")
        self.tick(3600)
        self.tick(3600)
        self.tick()
        self.assertIsNone(self.cmd(g))

    def test_accepted_after_withdrawn(self):
        g = self.add()
        self.tick()
        self.online(g, False)
        self.tick(5)
        self.tick(otad.OFFLINE_S)
        self.assertIsNone(self.cmd(g))
        self.online(g)
        self.ack(g, "accepted")
        self.ack(g, "trial")
        self.tick(5)
        self.assertEqual((self.row(g), self.cmd(g)["action"]), ("trial", "install"))
        n = self.broker.count(self.topic(g))
        self.tick(600)
        self.assertEqual(self.broker.count(self.topic(g)), n)

    def test_old_abort_does_not_clear_new_command(self):
        g = self.add()
        self.tick()
        self.cancel_all()
        self.tick()
        self.tick(otad.ABORT_KEEP_S - 600)
        ro2 = self.q("INSERT INTO gateway_rollout (release_id, stage_sizes, status, stage, window_start, window_end) "
                     "VALUES (%s, '{1}', 'running', 1, '00:00', '24:00') RETURNING id", self.rel)[0]
        self.addCleanup(self.su.execute, "DELETE FROM gateway_rollout WHERE id = %s", (ro2,))
        self.addCleanup(self.su.execute, "DELETE FROM gateway_rollout_target WHERE rollout_id = %s", (ro2,))
        self.q("INSERT INTO gateway_rollout_target (rollout_id, gateway_id, stage, ord, to_version, status) VALUES (%s, %s, 1, 1, %s, 'queued') RETURNING id",
               ro2, g, self.ver)
        self.tick()
        c = self.cmd(g)
        self.assertEqual((c["action"], c["rollout"]), ("install", ro2))
        self.ack(g, "accepted", seq=c["seq"])
        for _ in range(5):
            self.tick(3600)
        self.assertEqual(self.cmd(g)["action"], "install")

    # ---------- 试运行里断网、晚到的结果、恢复过的库 ----------
    def test_offline_during_trial(self):
        g = self.add()
        self.to_trial(g)
        self.online(g, False)
        self.tick(3 * 3600)
        self.online(g, version=self.ver)
        self.tick(5)
        self.assertEqual(self.row(g), "trial")
        self.ack(g, "idle", "committed")
        self.data(g, 1)
        self.tick(5)
        self.assertEqual((self.row(g), self.alarm(g)), ("confirmed", None))

    def test_late_success_clears_alarm(self):
        g = self.add()
        self.to_trial(g)
        self.online(g, False)
        self.tick(otad.SILENT_MAX_S + 10)
        self.assertEqual((self.row(g), bool(self.alarm(g)), self.cmd(g)["action"]), ("timeout", True, "install"))      # 它可能还在试运行，指令先留着
        self.ack(g, "idle", "committed", running=self.ver)
        self.tick(5)
        self.assertEqual((self.row(g), self.alarm(g), self.cmd(g)), ("timeout", None, None))
        self.assertIn("后来报升级成功", self.row(g, "reason"))

    def test_trial_ack_after_timeout(self):
        """先判了超时，之后才收到「在试运行」：记下切换时间（重试要等它的结果），状态不变。"""
        g = self.add()
        self.tick()
        self.ack(g, "installing")
        self.online(g, False)
        self.tick(otad.ACCEPTED_MAX_S + 10)
        self.assertEqual((self.row(g), self.row(g, "switched_at")), ("timeout", None))
        self.online(g)
        self.ack(g, "trial")
        self.assertEqual(self.row(g), "timeout")
        self.assertIsNotNone(self.row(g, "switched_at"))

    def test_already_there_clears_alarm(self):
        """重试排着队，上线时已经是目标版本：记跳过，上一次开的告警也关掉。"""
        g = self.add()
        self.tick()
        self.ack(g, "idle", "failed")
        self.assertTrue(self.alarm(g))
        self.su.execute("UPDATE gateway_rollout_target SET status = 'queued', cmd_seq = NULL, token_hash = NULL, finished_at = NULL WHERE gateway_id = %s", (g,))
        self.su.execute("UPDATE gateway_rollout SET status = 'running', resumed_at = now() + interval '1 day'")
        self.su.execute("UPDATE gateway_config_state SET sw_version = %s WHERE gateway_id = %s", (self.ver, g))
        self.tick(5)
        self.assertEqual((self.row(g), self.alarm(g)), ("skipped", None))

    def test_skip_keeps_alarm_while_old_trial_runs(self):
        """报的是目标版本，可上一次接受了还没报结果：可能正在试运行，之后会退回旧版本，告警要留着。重试的、另建任务的都一样。"""
        for again in ("retry", "new"):
            with self.subTest(again):
                g = self.add()
                self.tick()
                self.ack(g, "baseline")
                old = self.seq(g)
                self.online(g, False)
                self.tick(otad.ACCEPTED_MAX_S + 10)
                self.assertTrue(self.alarm(g))
                if again == "retry":         # 和重试接口改的列相同
                    self.su.execute("UPDATE gateway_rollout_target SET status = 'queued', reason = '', finished_at = NULL, cmd_seq = NULL, token_hash = NULL, "
                                    "updated_at = now() WHERE gateway_id = %s", (g,))
                else:
                    ro = self.q("INSERT INTO gateway_rollout (release_id, stage_sizes, status, stage, window_start, window_end) VALUES (%s, '{1}', 'draft', 1, '00:00', '24:00') "
                                "RETURNING id", self.rel)[0]
                    self.addCleanup(self.su.execute, "DELETE FROM gateway_rollout WHERE id = %s", (ro,))
                    self.addCleanup(self.su.execute, "DELETE FROM gateway_rollout_target WHERE rollout_id = %s", (ro,))
                    self.q("INSERT INTO gateway_rollout_target (rollout_id, gateway_id, stage, ord, to_version, status) VALUES (%s, %s, 1, 1, %s, 'queued') RETURNING id", ro, g, self.ver)
                    self.su.execute("UPDATE gateway_rollout SET status = 'cancelled' WHERE id = %s", (self.ro,))
                self.su.execute("UPDATE gateway_rollout SET status = 'running', resumed_at = %s WHERE id = %s", (self.t, self.ro if again == "retry" else ro))
                self.online(g, version=self.ver)
                self.tick(5)
                self.assertEqual(self.q("SELECT status FROM gateway_rollout_target WHERE gateway_id = %s ORDER BY id DESC LIMIT 1", g)[0], "skipped")
                self.online(g, version="0.4.0")
                self.ack(g, "idle", "rolled_back", seq=old)
                self.tick(5)
                self.assertTrue(self.alarm(g))

    def test_ack_of_another_rollout(self):
        g = self.add()
        self.tick()
        self.ack(g, "idle", "committed", rollout=self.ro + 1)
        self.assertEqual(self.row(g, "status", "last_n"), ("sent", 0))
        self.ack(g, "accepted", rollout=self.ro)
        self.assertEqual(self.row(g), "accepted")

    def test_one_failing_send_does_not_block_others(self):
        a, b = self.add(), self.add()
        self.su.execute("INSERT INTO gateway_ota_state (gateway_id, cmd_seq) VALUES (%s, %s)", (a, 2 ** 31 - 1))
        with self.assertLogs("newco.otad", "ERROR"):
            self.tick()
        self.assertEqual((self.row(a), self.row(b)), ("queued", "sent"))

    def test_stale_sequence(self):
        """库从备份恢复，序号退回去了：按网关报的水位接着编。"""
        g = self.add()
        self.tick()
        self.ack(g, "idle", "rejected", reason="stale", watermark=41)
        self.assertEqual(self.row(g, "status", "resumes"), ("queued", 1))
        self.tick()
        self.assertEqual((self.cmd(g)["seq"], self.row(g)), (42, "sent"))
        self.ack(g, "idle", "rejected", reason="stale", watermark=2 ** 31 - 1)
        self.assertEqual(self.row(g), "failed")
        self.assertIn("reset-ota-trust", self.alarm(g))

    def test_retry_starts_clean(self):
        """api 的重试 = 状态改回 queued，清掉序号、信封、令牌；其余由引擎重置。旧的清理不能盖掉新指令。"""
        g = self.add()
        self.to_trial(g)
        self.ack(g, "idle", "rolled_back", reason="B1", control="recovered")
        self.su.execute("UPDATE gateway_rollout_target SET status = 'queued', cmd_seq = NULL, message = NULL, token_hash = NULL WHERE gateway_id = %s", (g,))
        self.broker.ack = False
        self.tick()
        self.broker.ack = True
        self.tick()
        self.tick()
        self.assertEqual((self.cmd(g)["seq"], self.cmd(g)["action"]), (2, "install"))
        self.assertEqual(self.row(g, "status", "attempts", "report", "reason", "switched_at", "finished_at", "last_n", "clear_pending"),
                         ("sent", 1, None, "", None, None, 0, False))

    def test_switch_off_keeps_records_and_clears(self):
        g, done = self.add(), self.add()
        self.tick()
        self.on = False
        self.ack(g, "trial")
        self.ack(done, "idle", "failed", reason="disk_full")
        self.tick(99999)
        self.assertEqual((self.row(g), self.row(done), self.cmd(done)), ("trial", "failed", None))

    def test_junk_and_foreign_acks(self):
        g = self.add()
        self.tick()
        with self.assertLogs("newco.otad", "WARNING"):
            self.eng.handle(self.topic(g, "ota/ack"), b'{"n": "x"}')
        self.eng.handle(self.topic(g, "ota/ack"), b"\xff")
        self.ack(g, "trial", seq=99)
        self.assertEqual(self.row(g, "status", "last_n"), ("sent", 0))

    def test_one_bad_row_does_not_stop_others(self):
        a, b = self.add(), self.add()
        self.tick()
        self.online(a, False)
        self.online(b, False)
        real = self.ota._waiting

        def waiting(t):
            if t["gateway_id"] == a:
                self.cd.execute("SELECT 1/0")
            real(t)
        self.tick(5)
        self.online(a)
        self.online(b)
        with mock.patch.object(self.ota, "_waiting", waiting), self.assertLogs("newco.otad", "ERROR"):
            self.tick(5)
        self.assertEqual((self.row(a), self.row(b)), ("waiting", "sent"))


if __name__ == "__main__":
    unittest.main()
