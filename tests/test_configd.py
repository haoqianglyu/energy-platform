"""二期第 11 段：配置下发 configd（newco/configd.py + api_admin_configpush.py + 99w-config-push.sql）。

纯逻辑用例直接跑；库用例要 TEST_DB_DSN（CI / 服务器临时库）。用假 broker（记录保留消息、PUBACK 可控）和可拨的时钟跑完整状态机：
正常、离线后上线、回执 rejected、超时三次、被新任务顶掉；回滚出新序号；caps 无 config.v1 → 409；首次下发只能平台；
私钥不进日志 / 接口；configd 重启不重发已 applied 的任务。签名私钥每次临时生成。
"""
import base64
import datetime as dt
import json
import logging
import os
import tempfile
import unittest
from unittest import mock
import uuid
from pathlib import Path

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import configd, mqttauth

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parent.parent


class SigningTest(unittest.TestCase):
    def test_roundtrip_and_tamper(self):
        s = configd.Signer.generate()
        content = {"buses": [{"code": "rs485-a"}], "min_gateway_version": "2.1.0", "名称": "站"}
        msg = configd.build_message(s, "gw-a", 3, "a1b2c3d4e5f6", content, "2026-11-16T10:00:00+00:00")
        p = configd.verify_envelope(msg, s.public_b64, "gw-a", 0)
        self.assertEqual((p["gateway"], p["seq"], p["cfg_version"], p["min_gateway_version"], p["config"]), ("gw-a", 3, "a1b2c3d4e5f6", "2.1.0", content))
        env = json.loads(msg)
        bad = dict(env, payload=env["payload"].replace('"seq":3', '"seq":4'))
        with self.assertRaises(ValueError):
            configd.verify_envelope(json.dumps(bad), s.public_b64, "gw-a", 0)
        configd.verify_envelope(msg, s.public_b64, "gw-a", 2)
        for gw, cur in (("gw-b", 0), ("gw-a", 3), ("gw-a", 9)):
            with self.assertRaises(ValueError):
                configd.verify_envelope(msg, s.public_b64, gw, cur)
        for junk in ("[]", "1", "{", '{"kid":"x","payload":"[]","sig":""}'):
            with self.assertRaises(ValueError):
                configd.verify_envelope(junk, s.public_b64, "gw-a", 0)
        with self.assertRaises(ValueError):   # kid 不符
            configd.verify_envelope(json.dumps(dict(env, kid="0" * 16)), s.public_b64, "gw-a", 0)
        with self.assertRaises(ValueError):   # 别的私钥签的
            configd.verify_envelope(msg, configd.Signer.generate().public_b64, "gw-a", 0)
        pl = json.loads(env["payload"])
        pl["config"]["x"] = 1                   # 改内容但用合法签名重签 → sha256 不符
        text = configd.canonical(pl)
        forged = configd.canonical({"kid": s.kid, "payload": text, "sig": s.sign(text.encode())})
        with self.assertRaises(ValueError):
            configd.verify_envelope(forged, s.public_b64, "gw-a", 0)

    def test_key_loading_and_no_leak(self):
        s = configd.Signer.generate()
        pem = s.private_pem()
        from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
        seed = s._key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
        for data in (pem, seed, base64.b64encode(seed)):
            self.assertEqual(configd.Signer.from_bytes(data).public_b64, s.public_b64)
        self.assertNotIn(base64.b64encode(seed).decode(), repr(s) + str(s))
        with self.assertRaises(ValueError):
            configd.Signer.from_bytes(b"short")
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "k.pem"
            self.assertEqual(configd.main(["genkey", "--out", str(out)]), 0)
            self.assertEqual(out.stat().st_mode & 0o777, 0o400)
            configd.Signer.from_file(out)

    def test_acl_topics(self):
        lines = mqttauth.acl_lines({"id": "gw-a", "tenant_id": "t1", "station_code": "s1"})
        self.assertIn("topic read v1/t1/s1/gw-a/config", lines)
        self.assertIn("topic write v1/t1/s1/gw-a/config/ack", lines)
        self.assertNotIn("topic write v1/t1/s1/gw-a/config", lines)   # 网关不能写自己的期望配置
        static = (ROOT / "deploy/mosquitto/acl.static").read_text(encoding="utf-8").split("user configd\n", 1)[1].split("\n\n")[0]
        self.assertEqual(static.strip().splitlines(), ["topic write v1/+/+/+/config", "topic read v1/+/+/+/config/ack",
                                                       "topic write v1/+/+/+/ota", "topic read v1/+/+/+/ota/ack",
                                                       "topic read v1/+/+/+/status"])   # 不能读遥测

    def test_ota_acl_topics(self):
        lines = mqttauth.acl_lines({"id": "gw-a", "tenant_id": "t1", "station_code": "s1"})
        self.assertIn("topic read v1/t1/s1/gw-a/ota", lines)
        self.assertIn("topic write v1/t1/s1/gw-a/ota/ack", lines)
        self.assertNotIn("topic write v1/t1/s1/gw-a/ota", lines)      # 网关不能给自己下升级指令

    def test_ota_info(self):
        ok = {"slot": "a", "arch": "aarch64", "python": "3.11", "base": 1, "prev": "0.4.0", "floor": "0.4.0"}
        self.assertEqual(configd.ota_info({**ok, "extra": "x", "url": {"a": 1}}), ok)
        for o in (None, "a", 3, [], ["slot"], {}):
            self.assertEqual(configd.ota_info(o), {}, o)
        for k, bad in (("slot", "c"), ("slot", "ab"), ("arch", "armv7l"), ("arch", "aarch64\n"), ("python", "3"), ("python", "3.123"),
                       ("prev", "0.4"), ("prev", "00.4.0"), ("floor", "0.4.0\n"), ("floor", None), ("slot", ["a"]),
                       ("base", 0), ("base", True), ("base", "1"), ("base", 10 ** 9)):
            got = configd.ota_info({**ok, k: bad})
            self.assertEqual(got, {x: v for x, v in ok.items() if x != k}, (k, bad))

    def test_flags_default_off(self):
        env = os.environ.pop("CONFIG_PUSH", None)
        try:
            self.assertFalse(configd.enabled())
            from newco import api_admin_configpush as CP
            self.assertFalse(CP.enabled())
        finally:
            if env is not None:
                os.environ["CONFIG_PUSH"] = env
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("profiles: [configd]", compose)
        self.assertIn("99w-config-push.sql", compose)
        self.assertIn("99zzi-gateway-ota.sql", compose)
        self.assertIn("99zzj-ota-alarm.sql", compose)
        self.assertIn("99zzk-ota-resume.sql", compose)
        self.assertIn("99zzl-device-spec-rated.sql", compose)


class InboundAckTest(unittest.TestCase):
    """回执处理失败不能被 PUBACK：库错误重试后退出（broker 重投）；消息本身的问题丢弃并确认。"""

    def test_handle_or_exit(self):
        import psycopg

        class C:
            closed = broken = False

        class E:
            def __init__(self, exc):
                self.exc, self.n = exc, 0

            def handle(self, *_):
                self.n += 1
                if self.exc:
                    raise self.exc

        self.assertTrue(configd._handle_or_exit(C(), E(None), "t", b"{}"))
        self.assertTrue(configd._handle_or_exit(C(), E(KeyError("x")), "t", b"{}"))
        bad = C()
        bad.broken = True
        e = E(psycopg.OperationalError("lock timeout"))
        with self.assertRaises(SystemExit):
            configd._handle_or_exit(bad, e, "t", b"{}")
        self.assertEqual(e.n, 1)


class LinkTest(unittest.TestCase):
    def test_enqueue_nonblocking_and_reset_always_stops_loop(self):
        import queue as Q
        link = configd._Link.__new__(configd._Link)
        link.inbox, link.dropped, link.gen = Q.Queue(maxsize=1), 0, 1
        link._enqueue(1)
        self.assertFalse(link.overflow)
        link._enqueue(2)            # 满了：不阻塞，计数，置重连标志
        self.assertEqual((link.inbox.qsize(), link.dropped, link.overflow), (1, 1, True))

        class Cli:
            acked = []

            def ack(self, mid, qos):
                self.acked.append(mid)
        link.cli = Cli()
        link.ack(0, 7, 1)           # 旧代次：不确认
        link.ack(1, 8, 1)
        self.assertEqual(Cli.acked, [8])

        class Old:
            on_message = "cb"
            stopped = False

            def disconnect(self):
                raise RuntimeError("boom")

            def loop_stop(self):
                self.stopped = True
        old = Old()
        link.cli, link._new = old, lambda: None
        link.reset()
        self.assertTrue(old.stopped)
        self.assertIsNone(old.on_message)


class FakeBroker:
    def __init__(self):
        self.retained, self.log, self.ack = {}, [], True

    def publish(self, topic, payload, retain):
        if not self.ack:
            return False
        self.log.append((topic, payload))
        if retain:
            if payload:
                self.retained[topic] = payload
            else:
                self.retained.pop(topic, None)
        return True

    def count(self, topic):
        return sum(1 for t, p in self.log if t == topic and p)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ConfigdDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import auth
        cls.auth = auth
        cls._flag = os.environ.get("CONFIG_PUSH")
        os.environ["CONFIG_PUSH"] = "1"
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls.cd = psycopg.connect(DSN, autocommit=True)
        cls.cd.execute("SET ROLE newco_configd")     # 用 configd 账号：同时验证 GRANT 够用
        cls._orig, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.tokens = {}
        for login in ("platform-admin", "agent_demo"):
            tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                           "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (auth.token_hash(tok), login))
            cls.tokens[login] = tok
        q = lambda sql, *a: cls.su.execute(sql, a).fetchone()   # noqa: E731
        cls.q = staticmethod(q)
        agent = q("SELECT agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id "
                  "WHERE u.login = 'agent_demo' AND s.role = 'agent_admin' LIMIT 1")[0]
        cls.sid, cls.tenant, cls.code = q("SELECT id, tenant_id, code FROM station WHERE agent_id = %s ORDER BY id LIMIT 1", agent)
        cls.signer = configd.Signer.generate()
        cls.t = [dt.datetime.now(dt.timezone.utc)]
        cls.broker = FakeBroker()
        cls.eng = configd.Engine(cls.cd, cls.broker.publish, cls.signer, now=lambda: cls.t[0], pushing=lambda: True)

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
        if cls._flag is None:
            os.environ.pop("CONFIG_PUSH", None)
        else:
            os.environ["CONFIG_PUSH"] = cls._flag
        api.pool = cls._orig
        cls.pool.close()
        cls.cd.close()
        cls.su.close()

    # --- 工具 ---
    def setUp(self):
        self.t[0] = dt.datetime.now(dt.timezone.utc)
        self.eng.heartbeat()

    def gw(self, caps=True) -> str:
        from psycopg.types.json import Jsonb
        gid = f"gw-zc{uuid.uuid4().hex[:6]}"
        self.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status, config_source, caps) VALUES (%s, %s, %s, 'cfg', 'active', 'db', %s)",
                        (gid, self.tenant, self.sid, Jsonb({"config.v1": True} if caps else {})))
        self.submit(gid)
        return gid

    def submit(self, gid, bad=False) -> int:
        from psycopg.types.json import Jsonb
        n = self.q("SELECT coalesce(max(seq), 0) + 1 FROM gateway_config WHERE gateway_id = %s", gid)[0]
        content = {"n": n} if bad else {"schema": 1, "gateway": {"id": gid, "tenant": self.tenant, "site": self.code},
                                        "simulator": {"n": n}, "buses": [], "templates": {}, "devices": []}   # 要过 cfgcheck
        self.su.execute("INSERT INTO gateway_config (gateway_id, seq, cfg_version, content) VALUES (%s, %s, %s, %s)",
                        (gid, n, f"{n:012x}", Jsonb(content)))
        return n

    def topic(self, gid, kind="config"):
        return f"v1/{self.tenant}/{self.code}/{gid}/{kind}"

    def status(self, gid, online=True, **kw):
        if online:
            kw.setdefault("caps", ["config.v1"])
        self.eng.handle(self.topic(gid, "status"), json.dumps({"status": "online" if online else "offline", **kw}).encode())

    def ack(self, gid, seq, st, **kw):
        self.eng.handle(self.topic(gid, "config/ack"), json.dumps({"gateway": gid, "seq": seq, "status": st, **kw}).encode())

    def req(self, who, path, body):
        self.client.cookies.clear()
        return self.client.post(path, json=body, cookies={self.auth.COOKIE: self.tokens[who]})

    def push(self, gid, who="platform-admin", **body):
        return self.req(who, f"/api/admin/gateways/{gid}/config-push", {"confirm": gid, **body})

    def st(self, pid):
        return self.q("SELECT status, attempts, reason FROM gateway_config_push WHERE id = %s", pid)

    def advance(self, s):
        self.t[0] += dt.timedelta(seconds=s)

    def apply_ok(self, gid, pid):
        seq = self.q("SELECT seq FROM gateway_config_push WHERE id = %s", pid)[0]
        ver = self.q("SELECT k.cfg_version FROM gateway_config_push p JOIN gateway_config k ON k.id = p.config_id WHERE p.id = %s", pid)[0]
        self.ack(gid, seq, "received")
        self.ack(gid, seq, "applied")
        self.su.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, cfg_version, n_rows, ts_recv) "
                        "VALUES (%s, %s, %s, 1, 1, %s, 1, %s)", (self.tenant, gid, uuid.uuid4(), ver, self.t[0] + dt.timedelta(seconds=5)))
        self.eng.tick()
        self.assertEqual(self.st(pid)[0], "applied")

    # --- 用例 ---
    def test_normal_and_restart_no_resend(self):
        gid = self.gw()
        self.status(gid, caps=["config.v1"], cfg_version="000000000000")
        with self.assertLogs("newco.configd", level="DEBUG") as logs:
            r = self.push(gid)
            self.assertEqual(r.status_code, 202, r.text)
            self.assertNotIn("sig", r.text)
            pid = r.json()["id"]
            self.eng.tick()
            self.assertEqual(self.st(pid)[0], "sent")
            p = configd.verify_envelope(self.broker.retained[self.topic(gid)], self.signer.public_b64, gid, 0)
            self.assertEqual((p["gateway"], p["seq"]), (gid, 1))
            self.apply_ok(gid, pid)
        pem = self.signer.private_pem().decode()
        body = "".join(pem.splitlines()[1:-1])
        self.assertFalse(any(body[:40] in x for x in logs.output))
        n = self.broker.count(self.topic(gid))
        restarted = configd.Engine(self.cd, self.broker.publish, self.signer, now=lambda: self.t[0], pushing=lambda: True)
        self.advance(3600)
        restarted.tick()
        self.status(gid, cfg_version=f"{1:012x}", cfg_seq=1)
        restarted.reconcile()
        self.assertEqual(self.broker.count(self.topic(gid)), n)
        self.assertEqual(self.q("SELECT drift, running_seq FROM gateway_config_state WHERE gateway_id = %s", gid), (False, 1))
        self.assertEqual(self.push(gid).json()["code"], "state_changed")   # 已生效的最新版本不重发

    def test_offline_then_online(self):
        gid = self.gw()
        self.status(gid, online=False)
        pid = self.push(gid).json()["id"]
        self.eng.tick()
        self.assertEqual(self.st(pid)[0], "waiting")
        self.advance(7200)
        self.eng.tick()
        self.assertEqual(self.st(pid)[:2], ("waiting", 1))    # 离线不算失败、不重发
        self.status(gid)
        self.eng.tick()
        self.assertEqual(self.st(pid)[0], "sent")
        self.assertIn(self.topic(gid), self.broker.retained)

    def test_rejected_reverts_desired_and_clears_retained(self):
        gid = self.gw()
        self.status(gid)
        p1 = self.push(gid).json()["id"]
        self.eng.tick()
        self.apply_ok(gid, p1)
        c1 = self.q("SELECT desired_config_id FROM gateway WHERE id = %s", gid)[0]
        self.submit(gid)
        p2 = self.push(gid).json()["id"]
        self.eng.tick()
        self.ack(gid, 2, "rejected", reason="sha256 不符")
        self.assertEqual(self.st(p2)[0], "failed")
        self.assertIn("rejected", self.st(p2)[2])
        self.assertEqual(self.q("SELECT desired_config_id FROM gateway WHERE id = %s", gid)[0], c1)
        self.assertNotIn(self.topic(gid), self.broker.retained)
        self.eng.reconcile()

    def test_timeout_after_three_retries(self):
        gid = self.gw()
        self.status(gid)
        pid = self.push(gid).json()["id"]
        self.eng.tick()
        for wait, attempts in ((61, 2), (301, 3), (901, 4)):
            self.advance(wait)
            self.eng.tick()
            self.assertEqual(self.st(pid)[:2], ("sent", attempts))
        self.advance(901)
        self.eng.tick()
        self.assertEqual(self.st(pid)[0], "timeout")
        self.assertEqual(self.broker.count(self.topic(gid)), 4)
        self.assertEqual(len({p for t, p in self.broker.log if t == self.topic(gid) and p}), 1)   # 重发同一字节
        self.assertIsNotNone(self.q("SELECT id FROM alarm WHERE rule = 'config_push_failed' AND subject = %s AND ended_at IS NULL", gid))
        self.assertIsNone(self.q("SELECT desired_config_id FROM gateway WHERE id = %s", gid)[0])

    def test_online_without_caps_clears_caps(self):
        gid = self.gw()
        self.status(gid, caps=None)                  # cloud → local：在线但不报 caps
        self.assertEqual(self.q("SELECT caps FROM gateway WHERE id = %s", gid)[0], {})
        self.assertNotIn(self.push(gid).status_code, (200, 201))

    def test_rolled_back_after_applied(self):
        """第 12 段：网关切换后观察窗内自动回滚，rolled_back 晚于 applied 到达 → 任务改 failed、期望版本指回上一版。"""
        gid = self.gw()
        self.status(gid)
        p1 = self.push(gid).json()["id"]
        self.eng.tick()
        self.apply_ok(gid, p1)
        c1 = self.q("SELECT desired_config_id FROM gateway WHERE id = %s", gid)[0]
        self.submit(gid)
        p2 = self.push(gid).json()["id"]
        self.eng.tick()
        self.apply_ok(gid, p2)
        self.assertEqual(self.st(p2)[0], "applied")
        self.ack(gid, 1, "rolled_back")           # 不是最新 applied：迟到的回滚回执不改历史
        self.assertEqual(self.st(p1)[0], "applied")
        self.ack(gid, 2, "rolled_back", reason="GOOD 比例腰斩")
        self.assertEqual(self.st(p2)[0], "failed")
        self.assertIn("rolled_back", self.st(p2)[2])
        self.assertIsNotNone(self.q("SELECT id FROM alarm WHERE rule = 'config_push_failed' AND subject = %s AND ended_at IS NULL", gid))
        self.assertEqual(self.q("SELECT desired_config_id FROM gateway WHERE id = %s", gid)[0], c1)
        self.ack(gid, 1, "rejected")              # 已 applied 的任务收到 rejected 仍不改（只有 rolled_back 可以）
        self.assertEqual(self.st(p1)[0], "applied")

    def test_caps_lost_before_publish_and_retry(self):
        gid = self.gw()
        self.status(gid)
        p1 = self.push(gid).json()["id"]
        self.su.execute("UPDATE gateway SET caps = '{}'::jsonb WHERE id = %s", (gid,))
        self.eng.tick()
        self.assertEqual(self.st(p1)[0], "failed")
        self.assertIn("gateway_caps_missing", self.st(p1)[2])
        self.assertNotIn(self.topic(gid), self.broker.retained)
        self.status(gid)                          # caps 恢复
        self.submit(gid)
        p2 = self.push(gid).json()["id"]
        self.eng.tick()
        self.assertEqual(self.st(p2)[0], "sent")
        self.su.execute("UPDATE gateway SET caps = '{}'::jsonb WHERE id = %s", (gid,))
        self.advance(configd.WAITS_S[0] + 1)
        self.eng.tick()
        self.assertEqual(self.st(p2)[0], "failed")
        self.assertIn("gateway_caps_missing", self.st(p2)[2])

    def test_agent_pushes_cancelled_on_handover(self):
        """换服务商（三个入口）：原服务商排着、已发没回执的下发都不再发，broker 上留着的也清掉；平台发起的、网关已收下的不动。"""
        code = "st-zc" + uuid.uuid4().hex[:8]
        sid, agent = self.q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) SELECT tenant_id, org_unit_id, %s, %s, agent_id "
                            "FROM station WHERE id = %s RETURNING id, agent_id", code, code, self.sid)
        self.su.execute("INSERT INTO station_license (station_id, kind, starts_on, note) VALUES (%s, 'internal', current_date, %s)", (sid, code))   # 站留着不删，每站都要有许可
        other = self.q("INSERT INTO agent (name, code) VALUES (%s, %s) RETURNING id", "测试服务商 " + code, "zc" + uuid.uuid4().hex[:6])[0]
        direct = self.q("SELECT id FROM agent WHERE is_direct")[0]
        cls, old = type(self), (self.sid, self.code)
        cls.sid, cls.code = sid, code
        self.addCleanup(lambda: (setattr(cls, "sid", old[0]), setattr(cls, "code", old[1])))
        self.addCleanup(self.su.execute, "UPDATE gateway_config_push SET status = 'failed', clear_pending = false WHERE status IN "   # 别的用例数 broker 日志
                        "('queued', 'sent', 'waiting', 'received') AND gateway_id IN (SELECT id FROM gateway WHERE station_id = %s)", (sid,))
        call = lambda m, path, body=None: self.client.request(   # noqa: E731
            m, path, json=body, cookies={self.auth.COOKIE: self.tokens["platform-admin"]})
        ways = {"change": (lambda: call("POST", f"/api/admin/projects/{sid}/agent", {"agent_id": other, "confirm": code}), other),
                "attach": (lambda: call("PUT", f"/api/admin/agents/{other}/stations/{sid}", {"confirm": code}), other),
                "detach": (lambda: call("DELETE", f"/api/admin/agents/{agent}/stations/{sid}"), direct)}

        def ready():
            gid = self.gw()
            self.status(gid)
            base = self.push(gid).json()["id"]
            self.eng.tick()
            self.apply_ok(gid, base)
            self.submit(gid)
            return gid, self.q("SELECT desired_config_id FROM gateway WHERE id = %s", gid)[0]

        for way, (go, to) in ways.items():
            with self.subTest(way=way):
                self.su.execute("UPDATE station SET agent_id = %s WHERE id = %s", (agent, sid))
                queued, want_q = ready()
                sent, want_s = ready()
                offline, _ = ready()
                stacked, _ = ready()
                under, _ = ready()
                taken, _ = ready()
                mine, _ = ready()
                p = {"sent": self.push(sent, "agent_demo").json()["id"], "taken": self.push(taken, "agent_demo").json()["id"],
                     "stacked1": self.push(stacked, "agent_demo").json()["id"]}
                p["under1"] = self.push(under).json()["id"]              # 平台发的，离线没收到，又被原服务商还没发的顶掉
                self.status(offline, online=False)
                self.status(under, online=False)
                p["offline"] = self.push(offline, "agent_demo").json()["id"]
                self.eng.tick()
                self.ack(taken, self.q("SELECT seq FROM gateway_config_push WHERE id = %s", p["taken"])[0], "received")
                p["queued"] = self.push(queued, "agent_demo").json()["id"]
                self.submit(stacked)                                     # 发出去的一个，被又一个还没发的顶掉
                p["stacked2"] = self.push(stacked, "agent_demo").json()["id"]
                self.submit(under)
                p["under2"] = self.push(under, "agent_demo").json()["id"]
                p["mine"] = self.push(mine).json()["id"]
                self.assertEqual([self.st(p[k])[0] for k in ("queued", "sent", "offline", "taken", "stacked1", "stacked2", "under1", "under2", "mine")],
                                 ["queued", "sent", "waiting", "received", "superseded", "queued", "superseded", "queued", "queued"])
                before = {g: self.broker.count(self.topic(g)) for g in (queued, sent, offline, stacked, under)}
                r = go()
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(self.q("SELECT agent_id FROM station WHERE id = %s", sid)[0], to)
                self.assertEqual(self.q("SELECT detail->>'pushes_cancelled' FROM audit_log WHERE station_id = %s ORDER BY id DESC LIMIT 1", sid)[0], "5")
                self.status(offline)
                self.status(under)
                for _ in range(3):
                    self.advance(configd.WAITS_S[0] + 1)
                    self.eng.tick()
                self.assertEqual({g: self.broker.count(self.topic(g)) for g in before}, before)   # 一个都没再发
                for g in (sent, offline, stacked, under):
                    self.assertNotIn(self.topic(g), self.broker.retained)
                self.assertEqual({self.st(p[k])[0] for k in ("queued", "sent", "offline", "stacked2", "under2")}, {"superseded"})
                self.assertIn("换了服务商", self.st(p["sent"])[2])
                self.assertEqual((self.st(p["taken"])[0], self.st(p["mine"])[0]), ("received", "sent"))
                for g, want in ((queued, want_q), (sent, want_s)):
                    self.assertEqual(self.q("SELECT desired_config_id FROM gateway WHERE id = %s", g)[0], want)
                self.assertEqual(self.push(sent, "agent_demo").status_code, 404)
                self.submit(sent)                                        # 之后平台的下发照常，不被旧清理盖掉
                new = self.push(sent).json()["id"]
                self.eng.tick()
                self.assertEqual(self.st(new)[0], "sent")
                self.assertIn(self.topic(sent), self.broker.retained)

    def test_agent_push_waiting_for_lock_during_handover(self):
        """原服务商的下发请求进来时还有权，等网关锁的时候项目换走了：拿到锁再核一次，404。"""
        from newco import api_admin_configpush as CP
        from newco import authz
        from newco.errors import ApiError
        gid = self.gw()
        agent = self.q("SELECT agent_id FROM station WHERE id = %s", self.sid)[0]
        sc = authz.AdminScope(feature=CP.FEATURE, kind="agent", station_ids=frozenset({self.sid}), agent_ids=frozenset({agent}),
                              tenant_ids=frozenset(), roles=frozenset({"agent_admin"}), access="rw")
        with self.pool.connection() as c, c.transaction():
            self.assertEqual(CP._gateway(c, sc, gid, lock=True)[0], gid)
        self.su.execute("UPDATE station SET agent_id = (SELECT id FROM agent WHERE is_direct) WHERE id = %s", (self.sid,))
        try:
            with self.pool.connection() as c, self.assertRaises(ApiError):
                with c.transaction():
                    CP._gateway(c, sc, gid, lock=True)
        finally:
            self.su.execute("UPDATE station SET agent_id = %s WHERE id = %s", (agent, self.sid))

    def test_switch_to_yaml_with_push_in_flight(self):
        """切回本机（Codex 第 13 段必修 1）：有进行中任务 → 接口 409 push_in_progress；
        绕过接口改库（或接口检查后的竞态），configd 取任务 / 重发时复查 config_source，任务 failed 并清保留消息。"""
        gid = self.gw()
        self.status(gid)
        url = f"/api/admin/gateways/{gid}/config-source"
        p1 = self.push(gid).json()["id"]
        r = self.req("platform-admin", url, {"confirm_id": gid, "config_source": "yaml"})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "push_in_progress"), r.text)
        self.assertEqual(self.q("SELECT config_source FROM gateway WHERE id = %s", gid)[0], "db")
        self.su.execute("UPDATE gateway SET config_source = 'yaml' WHERE id = %s", (gid,))   # 取任务前已切走
        self.eng.tick()
        self.assertEqual(self.st(p1)[0], "failed")
        self.assertIn("gateway_caps_missing", self.st(p1)[2])
        self.assertNotIn(self.topic(gid), self.broker.retained)
        self.su.execute("UPDATE gateway SET config_source = 'db' WHERE id = %s", (gid,))
        self.submit(gid)
        p2 = self.push(gid).json()["id"]
        self.eng.tick()
        self.assertEqual(self.st(p2)[0], "sent")
        self.assertIn(self.topic(gid), self.broker.retained)
        self.su.execute("UPDATE gateway SET config_source = 'yaml' WHERE id = %s", (gid,))   # 已发出、重发前切走
        self.advance(configd.WAITS_S[0] + 1)
        self.eng.tick()
        self.assertEqual(self.st(p2)[0], "failed")
        self.assertNotIn(self.topic(gid), self.broker.retained)
        self.su.execute("UPDATE gateway SET config_source = 'db' WHERE id = %s", (gid,))
        r = self.req("platform-admin", url, {"confirm_id": gid, "config_source": "yaml"})   # 没有在途任务 → 可以切
        self.assertEqual((r.status_code, r.json()["config_source"]), (200, "yaml"), r.text)

    def test_caps_checked_inside_gateway_lock(self):
        """首次发布的 caps 复查和发布在同一把网关锁里（第 1 轮建议）。"""
        gid = self.gw()
        self.status(gid)
        p1 = self.push(gid).json()["id"]
        depth, seen = [0], []
        orig_tx, orig_caps = self.eng._gw_tx, self.eng._caps_ok

        import contextlib

        @contextlib.contextmanager
        def tx(g):
            with orig_tx(g):
                depth[0] += 1
                try:
                    yield
                finally:
                    depth[0] -= 1

        def caps(g):
            seen.append(depth[0])
            return orig_caps(g)
        self.eng._gw_tx, self.eng._caps_ok = tx, caps
        self.eng.tick()
        self.assertEqual(self.st(p1)[0], "sent")
        self.assertTrue(seen and all(x > 0 for x in seen), seen)

    def test_push_precheck_422(self):
        gid = self.gw()
        self.status(gid)
        self.submit(gid, bad=True)
        r = self.push(gid)
        self.assertEqual((r.status_code, r.json()["code"]), (422, "config_invalid"), r.text)

    def test_superseded_and_late_ack_ignored(self):
        gid = self.gw()
        self.status(gid)
        p1 = self.push(gid).json()["id"]
        self.eng.tick()
        self.submit(gid)
        self.assertEqual(self.push(gid, seq=1).json()["code"], "config_seq_stale")
        p2 = self.push(gid).json()["id"]
        self.assertEqual(self.st(p1)[0], "superseded")
        self.ack(gid, 1, "applied")               # 被顶掉任务的迟到回执
        self.assertEqual(self.st(p1)[0], "superseded")
        self.assertEqual(self.st(p2)[0], "queued")

    def test_rollback_new_seq_and_rules(self):
        gid = self.gw()
        self.status(gid)
        p1 = self.push(gid).json()["id"]
        self.eng.tick()
        self.apply_ok(gid, p1)
        self.submit(gid)
        r = self.req("platform-admin", f"/api/admin/gateways/{gid}/config-rollback", {"to_seq": 2, "confirm": gid})
        self.assertEqual(r.json()["code"], "state_changed")    # seq 2 没生效过
        r = self.req("platform-admin", f"/api/admin/gateways/{gid}/config-rollback", {"to_seq": 1, "confirm": "x"})
        self.assertEqual(r.json()["code"], "confirm_required")
        r = self.req("platform-admin", f"/api/admin/gateways/{gid}/config-rollback", {"to_seq": 1, "confirm": gid})
        self.assertEqual(r.status_code, 202, r.text)
        self.assertEqual((r.json()["seq"], r.json()["kind"]), (3, "rollback"))
        orig = self.q("SELECT id FROM gateway_config WHERE gateway_id = %s AND seq = 1", gid)[0]
        self.assertEqual(self.q("SELECT rollback_of, cfg_version FROM gateway_config WHERE gateway_id = %s AND seq = 3", gid),
                         (orig, f"{1:012x}"))

    def test_caps_missing_409_and_agent_first_push(self):
        gid = self.gw(caps=False)
        self.assertEqual((self.push(gid).status_code, self.push(gid).json()["code"]), (409, "gateway_caps_missing"))
        gid = self.gw()
        self.status(gid)
        r = self.push(gid, who="agent_demo")
        self.assertEqual((r.status_code, r.json()["code"]), (403, "first_push_by_platform"))
        p1 = self.push(gid).json()["id"]
        self.eng.tick()
        self.apply_ok(gid, p1)
        self.submit(gid)
        r = self.push(gid, who="agent_demo")
        self.assertEqual(r.status_code, 202, r.text)
        self.assertEqual(r.json()["initiator_role"], "agent")

    def test_push_waits_for_ota(self):
        """网关正在升级程序：下发和回滚都 409；升级完了、或者两天没动静的，不挡。"""
        gid = self.gw()
        self.status(gid)
        tid = self.target(gid)
        for st in ("sent", "waiting", "accepted", "trial"):
            self.su.execute("UPDATE gateway_rollout_target SET status = %s, updated_at = now() WHERE id = %s", (st, tid))
            r = self.push(gid)
            self.assertEqual((r.status_code, r.json()["code"]), (409, "ota_in_progress"), r.text)
        r = self.req("platform-admin", f"/api/admin/gateways/{gid}/config-rollback", {"confirm": gid, "to_seq": 1})
        self.assertEqual(r.json()["code"], "ota_in_progress")
        self.su.execute("UPDATE gateway_rollout_target SET updated_at = now() - interval '49 hours' WHERE id = %s", (tid,))
        self.assertEqual(self.push(gid).status_code, 202)
        self.submit(gid)
        self.su.execute("UPDATE gateway_rollout_target SET status = 'confirmed', updated_at = now() WHERE id = %s", (tid,))
        self.assertEqual(self.push(gid).status_code, 202)

    def test_configd_down_503_and_flag_off_404(self):
        gid = self.gw()
        self.su.execute("UPDATE configd_heartbeat SET beat_at = now() - interval '10 minutes'")
        self.assertEqual(self.push(gid).json()["code"], "configd_unavailable")
        os.environ["CONFIG_PUSH"] = "0"
        try:
            self.assertEqual(self.push(gid).status_code, 404)
        finally:
            os.environ["CONFIG_PUSH"] = "1"

    def test_state_endpoint_and_drift(self):
        gid = self.gw()
        self.status(gid, cfg_version="ffffffffffff")
        pid = self.push(gid).json()["id"]
        self.eng.tick()
        self.ack(gid, 1, "rejected", reason="x")
        self.su.execute("UPDATE gateway SET desired_config_id = (SELECT id FROM gateway_config WHERE gateway_id = %s AND seq = 1) WHERE id = %s", (gid, gid))
        self.eng.reconcile()
        self.client.cookies.clear()
        r = self.client.get(f"/api/admin/gateways/{gid}/config-push", cookies={self.auth.COOKIE: self.tokens["platform-admin"]})
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertTrue(j["drift"] and j["caps_ok"] and j["online"])
        self.assertEqual(j["pushes"][0]["id"], pid)
        self.assertNotIn("sig", r.text)

    def test_sw_version(self):
        """网关自报的程序版本入库、列表返回；离线保留最后一次；在线却没报 / 格式不对清空，不留旧版本号。"""
        gid = self.gw()
        sw = lambda: self.q("SELECT sw_version FROM gateway_config_state WHERE gateway_id = %s", gid)[0]   # noqa: E731

        def listed():
            self.client.cookies.clear()
            r = self.client.get("/api/admin/gateways", params={"q": gid}, cookies={self.auth.COOKIE: self.tokens["platform-admin"]})
            self.assertEqual(r.status_code, 200, r.text)
            return [g["sw_version"] for g in r.json()["items"] if g["id"] == gid]

        self.assertEqual(listed(), [None])          # 还没连上过：没有状态行
        self.status(gid, version="0.2.1")
        self.assertEqual((sw(), listed()), ("0.2.1", ["0.2.1"]))
        self.status(gid, version="0.3.0")           # 升级后重新上线
        self.assertEqual(sw(), "0.3.0")
        self.status(gid, online=False)
        self.assertEqual((sw(), listed()), ("0.3.0", ["0.3.0"]))
        for bad in ("0.3.0\n", "v0.3", "", "1.2.3.4.5", 3, None, {"a": 1}, "0.3.0\u0000", "<b>1</b>"):
            self.status(gid, version="0.3.0")
            self.status(gid, version=bad)
            self.assertIsNone(sw(), bad)
            self.assertTrue(self.q("SELECT online FROM gateway_config_state WHERE gateway_id = %s", gid)[0])
        self.status(gid, version="0.3.0")
        self.status(gid)
        self.assertIsNone(sw())

    def test_ota_info_saved(self):
        """网关自报的架构 / Python / 升级信息入库；在线却没报就清空，离线保留。"""
        gid = self.gw()
        row = lambda: self.q("SELECT sw_arch, sw_python, ota FROM gateway_config_state WHERE gateway_id = %s", gid)   # noqa: E731
        o = {"slot": "b", "arch": "x86_64", "python": "3.12", "base": 1, "prev": "0.4.0", "floor": "0.4.0"}
        self.status(gid, version="0.4.1", ota=o)
        self.assertEqual(row(), ("x86_64", "3.12", o))
        self.status(gid, online=False)
        self.assertEqual(row(), ("x86_64", "3.12", o))
        self.status(gid, version="0.4.1", ota={"arch": "mips", "python": "3.12", "junk": "y" * 5000})
        self.assertEqual(row(), (None, "3.12", {"python": "3.12"}))
        self.status(gid, version="0.3.0")           # 换回不支持升级的旧程序
        self.assertEqual(row(), (None, None, None))

    def target(self, gid, status="pending"):
        """建一个版本 + 任务 + 这台网关的目标，返回目标 id。"""
        v = f"9.{uuid.uuid4().int % 9999}.{uuid.uuid4().int % 9999}"
        rel = self.q("INSERT INTO gateway_release (version, manifest, kid, git_sha, rollback_floor, min_from, base_layout, buffer_writes, buffer_reads, keys_seq) "
                     "VALUES (%s, %s, %s, %s, '0.4.0', '0.4.0', 1, 1, '{1}', 1) RETURNING id", v, "x" * 100, "0" * 16, "0" * 40)[0]
        ro = self.q("INSERT INTO gateway_rollout (release_id, stage_sizes) VALUES (%s, '{1}') RETURNING id", rel)[0]
        tid = self.q("INSERT INTO gateway_rollout_target (rollout_id, gateway_id, stage, ord, to_version, status, message) "
                     "VALUES (%s, %s, 1, 1, %s, %s, 'secret') RETURNING id", ro, gid, v, status)[0]

        def clean():
            for sql in ("DELETE FROM gateway_rollout_target WHERE rollout_id = %s", "DELETE FROM gateway_rollout WHERE id = %s"):
                self.su.execute(sql, (ro,))
            self.su.execute("DELETE FROM gateway_release WHERE id = %s", (rel,))
            self.su.execute("DELETE FROM alarm WHERE rule = 'ota_failed' AND subject = %s", (gid,))
        self.addCleanup(clean)
        return tid

    def test_ota_tables_rights_and_alarm(self):
        import psycopg
        gid = self.gw()
        tid = self.target(gid)
        n = lambda: self.q("SELECT count(*), count(ended_at) FROM alarm WHERE rule = 'ota_failed' AND subject = %s", gid)   # noqa: E731
        with self.assertRaises(psycopg.errors.CheckViolation):                   # 没失败的目标开不了告警
            self.cd.execute("SELECT raise_ota_alarm(%s, 'x')", (tid,))
        self.cd.execute("UPDATE gateway_rollout_target SET status = 'rolled_back', reason = 'B1' WHERE id = %s", (tid,))
        for _ in range(2):
            self.cd.execute("SELECT raise_ota_alarm(%s, '试运行没过，已退回 0.4.0')", (tid,))
        self.assertEqual(n(), (1, 0))                                            # 重复调用只有一条
        self.cd.execute("SELECT clear_ota_alarm(%s)", (gid,))
        self.assertEqual(n(), (1, 1))
        self.cd.execute("INSERT INTO gateway_ota_state (gateway_id, cmd_seq) VALUES (%s, 1)", (gid,))
        self.addCleanup(self.su.execute, "DELETE FROM gateway_ota_state WHERE gateway_id = %s", (gid,))
        denied = psycopg.errors.InsufficientPrivilege
        with self.pool.connection() as c:
            self.assertEqual(c.execute("SELECT status FROM gateway_rollout_target WHERE id = %s", (tid,)).fetchone(), ("rolled_back",))
            for sql in ("SELECT message FROM gateway_rollout_target", "SELECT * FROM gateway_rollout_target",     # 指令信封里有下载令牌
                        "UPDATE gateway_release SET manifest = 'x'", "UPDATE gateway_ota_state SET cmd_seq = 0",
                        "SELECT raise_ota_alarm(1, 'x')", "DELETE FROM gateway_release"):
                with self.assertRaises(denied, msg=sql):
                    c.execute(sql)
        for sql in ("INSERT INTO gateway_rollout (release_id, stage_sizes) VALUES (1, '{1}')", "UPDATE gateway_rollout SET stage = 4",
                    "UPDATE gateway_release SET status = 'ready'", "SELECT * FROM alarm"):     # 放行和发版本只有 api（人）能做
            with self.assertRaises(denied, msg=sql):
                self.cd.execute(sql)

    def test_ota_one_active(self):
        import psycopg
        gid = self.gw()
        a, b = self.target(gid, "queued"), self.target(gid)
        with self.assertRaises(psycopg.errors.UniqueViolation):                  # 一台网关最多一个没走完的升级
            self.su.execute("UPDATE gateway_rollout_target SET status = 'queued' WHERE id = %s", (b,))
        run = "UPDATE gateway_rollout SET status = %s WHERE id = (SELECT rollout_id FROM gateway_rollout_target WHERE id = %s)"
        self.su.execute(run, ("paused", a))
        with self.assertRaises(psycopg.errors.UniqueViolation):                  # 全平台最多一个在跑或暂停的任务
            self.su.execute(run, ("running", b))

    def test_bad_messages_and_clear_retry(self):
        gid = self.gw()
        for raw in (b'{"status":"online","caps":["config.v1"],"cfg_seq":1099511627776,"cfg_version":"a\\u0000b","hw_serial":"x\\u0000"}', b"[" * 5000, b"\xff"):
            self.eng.handle(self.topic(gid, "status"), raw)
        self.eng.handle(self.topic(gid, "config/ack"), json.dumps({"seq": True, "status": "applied"}).encode())
        self.assertEqual(self.q("SELECT running_seq, running_cfg_version FROM gateway_config_state WHERE gateway_id = %s", gid), (None, None))
        pid = self.push(gid).json()["id"]
        self.eng.tick()
        self.broker.ack = False
        self.ack(gid, 1, "rejected", reason="bad\x00\x1b[31m")
        self.assertEqual(self.q("SELECT clear_pending FROM gateway_config_push WHERE id = %s", pid)[0], True)
        self.assertNotIn("\x00", self.st(pid)[2])
        self.broker.ack = True
        self.eng.tick()
        self.assertNotIn(self.topic(gid), self.broker.retained)
        self.assertEqual(self.q("SELECT clear_pending FROM gateway_config_push WHERE id = %s", pid)[0], False)

    def test_flapping_keeps_clock_and_superseded_not_resent(self):
        gid = self.gw()
        self.status(gid)
        p1 = self.push(gid).json()["id"]
        self.eng.tick()
        first = self.q("SELECT next_retry_at FROM gateway_config_push WHERE id = %s", p1)[0]
        for _ in range(3):   # 30 s 抖一次：计时不重置
            self.advance(30)
            self.status(gid, online=False)
            self.eng.tick()
            self.status(gid)
            self.eng.tick()
        self.assertGreaterEqual(self.q("SELECT next_retry_at FROM gateway_config_push WHERE id = %s", p1)[0], first)
        self.assertEqual(self.q("SELECT resumes FROM gateway_config_push WHERE id = %s", p1)[0], 3)
        self.submit(gid)
        p2 = self.push(gid).json()["id"]
        n = self.broker.count(self.topic(gid))
        self.advance(3600)
        self.eng.tick()          # p1 已 superseded：到点也不能重发旧包；p2 发出
        payloads = [p for t, p in self.broker.log[-3:] if t == self.topic(gid) and p]
        self.assertEqual([json.loads(json.loads(x)["payload"])["seq"] for x in payloads], [2])
        self.assertEqual(self.broker.count(self.topic(gid)), n + 1)
        self.ack(gid, 1, "received")   # 迟到回执不复活
        self.assertEqual((self.st(p1)[0], self.st(p2)[0]), ("superseded", "sent"))

    def test_ack_while_queued_after_publish_failure(self):
        """PUBACK 没收到（任务仍 queued、信封已落库），网关却已收到并回执：回执照收，不会判超时。"""
        gid = self.gw()
        self.status(gid)
        pid = self.push(gid).json()["id"]
        self.broker.ack = False
        self.eng.tick()
        self.broker.ack = True
        self.assertEqual(self.st(pid)[0], "queued")
        issued = self.q("SELECT issued_at FROM gateway_config_push WHERE id = %s", pid)[0]
        self.advance(60)            # 回执晚于信封落库：界必须是 issued_at，不是回执时刻
        self.ack(gid, 1, "received")
        self.assertEqual(self.st(pid)[0], "received")
        # 崩溃窗口里新版本数据先入库（空批次不算），之后才补收 applied：仍判 applied
        ver = f"{1:012x}"
        self.su.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, cfg_version, n_rows, ts_recv) "
                        "VALUES (%s, %s, %s, 1, 1, %s, 0, %s)", (self.tenant, gid, uuid.uuid4(), ver, issued + dt.timedelta(seconds=1)))
        # 信封落库前的同版本数据（回滚 / 重推复用版本号）不算
        self.su.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, cfg_version, n_rows, ts_recv) "
                        "VALUES (%s, %s, %s, 3, 3, %s, 3, %s)", (self.tenant, gid, uuid.uuid4(), ver, issued - dt.timedelta(seconds=1)))
        self.ack(gid, 1, "applied")
        self.eng.tick()
        self.assertEqual(self.st(pid)[0], "received")    # n_rows = 0 不算新版本数据
        self.su.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, cfg_version, n_rows, ts_recv) "
                        "VALUES (%s, %s, %s, 2, 2, %s, 3, %s)", (self.tenant, gid, uuid.uuid4(), ver, issued + dt.timedelta(seconds=2)))
        self.advance(120)
        self.eng.tick()
        self.assertEqual(self.st(pid)[0], "applied")

    def test_diag_does_not_close_external_alarm(self):
        from newco import diag_task
        self.assertIn("config_push_failed", diag_task.EXTERNAL_RULES)
        self.assertIn("ota_failed", diag_task.EXTERNAL_RULES)
        logging.getLogger("newco.configd").debug("noop")


class PubkeyInteropTest(unittest.TestCase):
    def test_configd_pubkey_loads_on_gateway(self):
        """configd genkey / pubkey 打印的 `kid=… public=…` 存成文件，网关 load_public_key 直接加载；纯 base64 照旧；kid 不符 → 拒。"""
        import contextlib
        import io
        import tempfile
        from pathlib import Path

        from newco import configd, gwconfig
        with tempfile.TemporaryDirectory() as d:
            key, pub = Path(d, "k"), Path(d, "platform-pubkey")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(configd.main(["genkey", "--out", str(key)]), 0)
                self.assertEqual(configd.main(["pubkey", "--key", str(key)]), 0)
            gen_line, pub_line = out.getvalue().strip().splitlines()
            self.assertEqual(gen_line, pub_line)
            s = configd.Signer.from_file(key)
            pub.write_text(pub_line + "\n")
            self.assertEqual(gwconfig.load_public_key(pub), s.public_b64)
            pub.write_text(s.public_b64 + "\n")
            self.assertEqual(gwconfig.load_public_key(pub), s.public_b64)
            for bad in (pub_line.replace(f"kid={s.kid}", "kid=" + "0" * 16), pub_line.replace(" public=", " pub="), "kid=abc public=xx"):
                pub.write_text(bad)
                with self.assertRaises(ValueError):
                    gwconfig.load_public_key(pub)



class ConnLogTest(unittest.TestCase):
    def test_parse_and_tail(self):
        line = "1763337600: New client connected from 180.114.222.91:49958 as gw-lab-01-edge (p2, c1, k30, u'gw-lab-01')."
        at, ip, user = configd.parse_conn_line(line)
        self.assertEqual((ip, user, at.year), ("180.114.222.91", "gw-lab-01", 2025))
        self.assertIsNone(configd.parse_conn_line("1763337600: New client connected from bad:1 as x (p2, c1, k30, u'gw')."))
        self.assertIsNone(configd.parse_conn_line("1763337600: Client gw-x-edge disconnected."))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "m.log"
            p.write_text(line + "\n1763337601: New client connected from 1.2.3.4:5 as x (p2, c1, k30, u'gw-b')")
            t = configd.ConnLog(str(p))
            self.assertEqual([e[2] for e in t.poll()], ["gw-lab-01"])   # 半行先留着
            with p.open("a") as f:
                f.write(".\n")
            self.assertEqual([e[1] for e in t.poll()], ["1.2.3.4"])
            self.assertEqual(t.poll(), [])
            p.write_text(line + "\n")   # 截断 → 从头读
            self.assertEqual(len(t.poll()), 1)

    def test_poll_open_error_degrades(self):
        # 文件存在但打不开（权限 0600 / IO 错误）→ 返回空、只告警一次，不抛异常（Codex 审 PR #44 P1）
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "m.log"
            p.write_text("1763337600: New client connected from 1.2.3.4:5 as x (p2, c1, k30, u'gw-b').\n")
            t = configd.ConnLog(str(p))
            with mock.patch("builtins.open", side_effect=PermissionError(13, "denied")), \
                    self.assertLogs(configd.log, "WARNING") as cm:
                self.assertEqual(t.poll(), [])
                self.assertEqual(t.poll(), [])
            self.assertEqual(len(cm.output), 1)
            self.assertEqual([e[2] for e in t.poll()], ["gw-b"])   # 恢复后照常读


class ConnReSpaceIdTest(__import__("unittest").TestCase):
    """client id 含空格 / 括号也要取到行尾 u'用户名'（不能借怪 client id 躲开新 IP 记录）。"""

    def test_client_id_with_spaces(self):
        from newco.configd import CONN_RE
        m = CONN_RE.match("1700000000: New client connected from 1.2.3.4:49958 as evil id (x) (p2, c1, k60, u'gw-y').")
        self.assertIsNotNone(m)
        self.assertEqual((m.group(2), m.group(4)), ("1.2.3.4", "gw-y"))
        m = CONN_RE.match("1700000000: New client connected from 1.2.3.4:49958 as gw-x-edge (p2, c1, k60, u'gw-x').")
        self.assertEqual(m.group(4), "gw-x")
