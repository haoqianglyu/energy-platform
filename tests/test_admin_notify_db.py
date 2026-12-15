"""自动化 A 期 N4a：通知渠道接口（newco/api_admin_notify.py，开关 NOTIFY_CHANNELS，默认关）。
越权矩阵（6 角色 + 演示账号 + ai-agent + ai-chat，服务商甲 × 乙，站点管理员 × 别的站）× 每个接口；每个用例结束时扫描全部响应和新增审计，
不许有明文地址、令牌、密钥、手机号全号（能改这个渠道的账号看自己渠道的手机号除外）。接口以 newco_api 的库权限跑。不查真 DNS、不发任何请求。
要 TEST_DB_DSN；除并发用例外都在 force_rollback 的事务里。"""
import datetime as dt
import json
import os
import re
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import yaml

from newco import api
from newco import api_admin_notify as N
from newco import notify_wire as wire

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
BASE = N.BASE
MOBILE = "138" + "0000" + "1111"
KEYS = wire.keygen()
ENV = {"NOTIFY_CHANNELS": "1", "NOTIFY_PUBLIC_KEY": KEYS["NOTIFY_PUBLIC_KEY"], "NOTIFY_HASH_KEY": KEYS["NOTIFY_HASH_KEY"]}


def wecom():
    return "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?" + "key=" + str(uuid.uuid4())


def ding():
    return "https://oapi.dingtalk.com/robot/send?" + "access_token=" + uuid.uuid4().hex * 2, "SEC" + uuid.uuid4().hex


class StaticTest(unittest.TestCase):
    def test_compose_api_has_no_private_key(self):
        env = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"]["api"]["environment"]
        self.assertEqual(env["NOTIFY_CHANNELS"], "${NOTIFY_CHANNELS:-0}")
        self.assertLessEqual({"NOTIFY_PUBLIC_KEY", "NOTIFY_HASH_KEY"}, set(env))
        self.assertNotIn("${NOTIFY_SECRET_KEY", str(env))

    def test_api_never_sends_or_decrypts(self):
        src = (ROOT / "newco/api_admin_notify.py").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"\b(?:wire\.(?:send|open_sealed|load_secret_key|render\w*|build_payload)|httpx|requests)\b", src), [])

    def test_names(self):
        for ok in ("一厂值班群", "值班 2026-12-15", "18:00-24:00 夜班", "A.B 组", "3 号站 1380000"):
            self.assertEqual(N._name(f" {ok} "), ok)
        for bad in ("", " ", "a\nb", "a​b", "x" * 61, "群 https://a.example/x", "www.abc", "群 abc.com", "Ｗｗｗ.abc.ｃｎ", "值班" + MOBILE,
                    "值班138  0000  1111", "2 138–0000–1111", "(138)00001111", "+86 138.0000.1111", "１３８００００１１１１", "a\u2028b", "a\u2029b", "SEC" + "a1" * 16, uuid.uuid4().hex):
            with self.subTest(bad), self.assertRaises(N.ApiError) as cm:
                N._name(bad)
            self.assertEqual(cm.exception.status_code, 422)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class NotifyApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg

        from newco import auth
        cls.auth = auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)

    def setUp(self):
        from tests.test_model_spec_db import _OnePool
        self.enterContext(self.su.transaction(force_rollback=True))
        self.depths = []   # 查 DNS 时占着几条库连接：scan 里要求都是 0
        self.dns = mock.Mock(side_effect=lambda host: self.depths.append(api.pool.depth) or ["203.119.0.10"])
        for p in (mock.patch.object(api, "pool", _OnePool(self.su)), mock.patch.dict(os.environ, ENV), mock.patch.object(wire, "_system_resolve", self.dns)):
            p.start()
            self.addCleanup(p.stop)
        self.secrets, self.texts, self.tok = set(), [], {}
        self.audit0 = self.q("SELECT coalesce(max(id), 0) FROM audit_log")[0]
        self.su.execute("UPDATE notify_channel SET is_fallback = false")
        self.A, self.B = (self.q("INSERT INTO agent (code, name) VALUES (%s, %s) RETURNING id", f"zz-nt-{uuid.uuid4().hex[:6]}", f"zz服务商{x}")[0] for x in "甲乙")
        self.s1, self.t1 = self.q("SELECT id, tenant_id FROM station WHERE code = 'st-demo-01'")
        self.t2 = "zz-" + uuid.uuid4().hex[:8]
        self.su.execute("INSERT INTO tenant (id, name) VALUES (%s, 'zz 别的客户')", (self.t2,))
        ou = self.q("INSERT INTO org_unit (tenant_id, name) VALUES (%s, 'zz') RETURNING id", self.t2)[0]
        self.s2 = self.q("INSERT INTO station (tenant_id, org_unit_id, code, name) VALUES (%s, %s, %s, 'zz 别的站') RETURNING id", self.t2, ou, self.t2)[0]
        for s, a in ((self.s1, self.A), (self.s2, self.B)):
            self.su.execute("UPDATE station SET agent_id = %s WHERE id = %s", (a, s))
        at = {"tenant_id": self.t1, "station_id": self.s1}
        for who, role, kw in (("platform", "platform_admin", {}), ("A", "agent_admin", {"agent_id": self.A}), ("B", "agent_admin", {"agent_id": self.B}),
                              ("tenant", "tenant_admin", {"tenant_id": self.t1}), ("manager", "site_manager", at), ("operator", "operator", at), ("viewer", "viewer", at)):
            uid = self.q("INSERT INTO users (login, display_name, password_hash, tenant_id) VALUES (%s, 'zz', 'x', %s) RETURNING id",
                         f"zz-nt-{who}-{uuid.uuid4().hex[:6]}", kw.get("tenant_id"))[0]
            cols = {"user_id": uid, "role": role, **kw}
            self.su.execute(f"INSERT INTO user_scopes ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})", tuple(cols.values()))
            self.session(who, uid)
        self.su.execute("UPDATE users SET status = 'active' WHERE login IN ('demo-admin', 'ai-agent', 'ai-chat')")
        for login in ("demo-admin", "ai-agent", "ai-chat"):
            self.session(login, self.q("SELECT id FROM users WHERE login = %s", login)[0])
        self.ch = {k: self.make(owner) for k, owner in (("P", {"owner_kind": "platform"}), ("A", {"owner_kind": "agent", "agent_id": self.A}),
                   ("B", {"owner_kind": "agent", "agent_id": self.B}), ("s1", {"owner_kind": "station", "station_id": self.s1}),
                   ("s2", {"owner_kind": "station", "station_id": self.s2}))}
        self.addCleanup(self.scan)

    def scan(self):
        """全部响应 + 新增审计：没有明文地址、令牌、密钥；审计里没有手机号全号。"""
        audits = "\n".join(str(r) for r in self.su.execute("SELECT action, detail::text FROM audit_log WHERE id > %s", (self.audit0,)))
        self.assertTrue(self.texts and audits)
        self.assertEqual(set(self.depths), {0})
        for s in self.secrets:
            self.assertNotIn(s, audits)
            for t in self.texts:
                self.assertNotIn(s, t)
        self.assertNotIn(MOBILE, audits)

    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def session(self, who, uid):
        self.tok[who] = t = self.auth.new_token()
        self.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')", (self.auth.token_hash(t), uid))

    def req(self, who, method, path, body=None, want=None, **kw):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app, raise_server_exceptions=False)
        cl.cookies.set(self.auth.COOKIE, self.tok[who])
        if body is not None:
            kw["json"] = body
            for k in ("url", "secret"):
                if len(v := str(body.get(k) or "")) >= 16:
                    self.secrets |= {v, v.split("=")[-1]}
        r = cl.request(method, path if path.startswith("/api") else BASE + path, **kw)
        self.texts.append(r.text + str(dict(r.headers)))
        if want:
            self.assertEqual(r.status_code, want, f"{who} {method} {path}: {r.text}")
        return r

    def body(self, **kw):
        return {"name": "zz 群 " + uuid.uuid4().hex[:4], "kind": "wecom", "url": wecom(), "mention_mobiles": [MOBILE], **kw}

    def make(self, owner, who="platform", **kw):
        return self.req(who, "POST", "", self.body(**owner, **kw), 201).json()

    def rev(self, cid):
        return self.q("SELECT rev FROM notify_channel WHERE id = %s", cid)[0]

    def act(self, what, cid, want=200, who="platform", **kw):
        return self.req(who, "POST", f"/{cid}/{what}", {"rev": self.rev(cid), **kw}, want).json()

    def verify(self, cid):
        self.su.execute("UPDATE notify_channel SET verified_at = now() WHERE id = %s", (cid,))

    # ---------- 越权 ----------
    SEES = {"platform": ("P", "A", "B", "s1", "s2"), "A": ("A", "s1"), "B": ("B", "s2"), "tenant": ("s1",), "manager": ("s1",), "operator": ("s1",), "demo-admin": ("s1",)}
    READONLY = ("operator", "demo-admin")
    DENIED = ("viewer", "ai-agent", "ai-chat")

    def calls(self, ch):
        """作用在一个渠道上的每个接口：(方法, 路径, 请求体, 成功码, 是不是写)。"""
        i, name = ch["id"], ch["name"]
        tid = self.q("SELECT notify_request_test(%s, NULL)", i)[0]
        r = {"rev": self.rev(i)}
        return [("GET", f"/{i}", None, 200, False), ("GET", f"/{i}/test/{tid}", None, 200, False), ("PATCH", f"/{i}", {**r, "name": "zz 新名"}, 200, True),
                ("POST", f"/{i}/address", {**r, "url": wecom()}, 200, True), ("POST", f"/{i}/enable", r, 200, True),
                ("POST", f"/{i}/void", {**r, "confirm": name}, 200, True), ("POST", f"/{i}/test", None, 202, True), ("POST", f"/{i}/disable", r, 200, True)]

    def test_matrix(self):
        paths = {re.sub(r"\{\w+\}", "#", r.path).removeprefix(BASE): r for r in N.router.routes}
        for k, ch in self.ch.items():
            self.verify(ch["id"])
            calls = self.calls(ch)
            self.assertEqual({re.sub(r"\d+", "#", p) for _, p, *_ in calls} | {"", "/api/admin/notify/summary"}, set(paths))   # 新加接口忘了进矩阵会露出来
            for who in (*self.SEES, *self.DENIED):
                sees = k in self.SEES.get(who, ())
                for method, path, body, ok, write in calls:
                    want = 403 if who in self.DENIED or (write and who in self.READONLY) else ok if sees else 404
                    with self.subTest(who=who, channel=k, call=(method, path)), self.su.transaction(force_rollback=True):
                        if path.endswith("/disable"):
                            self.su.execute("UPDATE notify_channel SET enabled = true WHERE id = %s", (ch["id"],))
                        self.req(who, method, path, body, want)

    def test_list_summary_and_masking(self):
        self.su.execute("UPDATE notify_channel SET disabled_reason = 'zz 自动停用' WHERE id = ANY(%s)", ([c["id"] for c in self.ch.values()],))
        ours = {c["id"]: k for k, c in self.ch.items()}
        for who, sees in self.SEES.items():
            r = self.req(who, "GET", "?page_size=100", want=200).json()
            got = {ours[x["id"]]: x for x in r["items"] if x["id"] in ours}
            self.assertEqual((set(got), r["total"]), (set(sees), len(r["items"])), who)
            self.assertEqual(self.req(who, "GET", "/api/admin/notify/summary", want=200).json(), {"auto_disabled": len(sees)}, who)
            ro = who in self.READONLY
            for x in got.values():
                self.assertEqual((x["writable"], x["mention_mobiles"]), (not ro, ["138****1111"] if ro else [MOBILE]), who)
            self.assertEqual(MOBILE in self.req(who, "GET", f"/{self.ch[sees[0]]['id']}").text, not ro)
        for who in self.DENIED:
            self.req(who, "GET", "", want=403)
            self.req(who, "GET", "/api/admin/notify/summary", want=403)

    def test_patch_mobiles_and_name(self):
        cid, new = self.ch["s1"]["id"], "139" + "0000" + "2222"
        r = self.req("manager", "PATCH", f"/{cid}", {"rev": self.rev(cid), "mention_mobiles": [new]}, 200).json()
        self.assertEqual(r["mention_mobiles"], [new])
        self.assertEqual(self.q("SELECT mention_mobiles FROM notify_channel WHERE id = %s", cid)[0], [new])
        detail = self.q("SELECT detail::text FROM audit_log WHERE action = 'notify.channel_update' ORDER BY id DESC LIMIT 1")[0]
        self.assertIn("139****2222", detail)
        self.assertNotIn(new, detail)
        for bad in ({"name": "值班" + MOBILE}, {"name": "群 abc.com"}, {"mention_mobiles": ["123"]}):
            self.req("manager", "PATCH", f"/{cid}", {"rev": self.rev(cid), **bad}, 422)

    def test_summary_counts_only_auto_disabled(self):
        a, s = self.ch["A"]["id"], self.ch["s1"]["id"]
        self.su.execute("UPDATE notify_channel SET disabled_reason = 'zz 自动停用', verified_at = now() WHERE id = %s", (s,))
        count = lambda: self.req("A", "GET", "/api/admin/notify/summary", want=200).json()["auto_disabled"]   # noqa: E731
        self.assertEqual(count(), 1)      # A 从没启用过，不算
        self.verify(a)
        self.act("enable", a, who="A")
        self.act("disable", a, who="A")   # 手工停用，不算
        self.assertEqual(count(), 1)
        self.act("enable", s, who="A")
        self.assertEqual(count(), 0)

    def test_last_sent_and_audit_name(self):
        """最近发送不含测试消息；库里的旧名字带手机号，审计里也打码（scan 查全号）。"""
        cid = self.ch["P"]["id"]
        for kind, ago in (("test", 1), ("system", 2)):
            self.su.execute("INSERT INTO notify_delivery (channel_id, url_hash, kind, status, sent_at) SELECT id, url_hash, %s, 'sent', "
                            "now() - make_interval(hours => %s) FROM notify_channel WHERE id = %s", (kind, ago, cid))
        got = self.req("platform", "GET", f"/{cid}").json()["last_sent_at"]
        self.assertTrue(self.q("SELECT %s::timestamptz = now() - interval '2 hours'", got)[0])
        self.su.execute("UPDATE notify_channel SET name = %s WHERE id = %s", ("zz" + MOBILE, cid))
        self.req("platform", "POST", f"/{cid}/test", want=202)
        self.assertEqual(self.q("SELECT detail->>'name' FROM audit_log ORDER BY id DESC LIMIT 1")[0], "zz138****1111")

    def test_create_matrix(self):
        owners = {"P": {"owner_kind": "platform"}, "A": {"owner_kind": "agent", "agent_id": self.A}, "B": {"owner_kind": "agent", "agent_id": self.B},
                  "s1": {"owner_kind": "station", "station_id": self.s1}, "s2": {"owner_kind": "station", "station_id": self.s2}}
        for who in (*self.SEES, *self.DENIED):
            for k, owner in owners.items():
                with self.subTest(who=who, owner=k):
                    if who in self.DENIED + self.READONLY or (who != "platform" and k == "P") or (who in ("tenant", "manager") and k in "AB"):
                        want = 403
                    else:
                        want = 201 if k in self.SEES[who] else 404
                    self.dns.reset_mock()
                    self.req(who, "POST", "", self.body(**owner), want)
                    self.assertEqual(self.dns.called, want == 201)   # 没权限的在检查地址之前就拒了
        for bad in ({"owner_kind": "agent", "agent_id": N.BIG}, {"owner_kind": "station", "station_id": N.BIG}):
            self.req("platform", "POST", "", self.body(**bad), 404)
        self.req("platform", "POST", "", self.body(owner_kind="platform", agent_id=self.A), 422)

    def logged(self, who, query="&category=notify"):
        """这个账号的操作日志里看得到哪几个渠道的记录。"""
        ours = {str(c["id"]): k for k, c in self.ch.items()}
        r = self.req(who, "GET", "/api/admin/audit?page_size=100" + query, want=200).json()
        return {ours[x["target_id"]] for x in r["items"] if x["target_type"] == "notify_channel" and x["target_id"] in ours}

    def access(self, who, k, sees):
        """who 在列表、停用数、每个单渠道接口上对渠道 k 的范围一致。"""
        ch = self.ch[k]
        self.su.execute("UPDATE notify_channel SET enabled = false, disabled_reason = 'zz' WHERE id = %s", (ch["id"],))
        before = self.req(who, "GET", "/api/admin/notify/summary", want=200).json()["auto_disabled"]
        with self.su.transaction(force_rollback=True):
            self.su.execute("UPDATE notify_channel SET disabled_reason = NULL WHERE id = %s", (ch["id"],))
            self.assertEqual(before - self.req(who, "GET", "/api/admin/notify/summary").json()["auto_disabled"], int(sees), who)
        self.assertEqual(ch["id"] in [x["id"] for x in self.req(who, "GET", "?page_size=100", want=200).json()["items"]], sees, who)
        self.verify(ch["id"])
        for method, path, body, ok, _ in self.calls(ch):
            with self.su.transaction(force_rollback=True):
                if path.endswith("/disable"):
                    self.su.execute("UPDATE notify_channel SET enabled = true WHERE id = %s", (ch["id"],))
                self.su.execute("UPDATE notify_delivery SET created_at = now() - interval '2 minutes' WHERE channel_id = %s", (ch["id"],))   # 别撞上限频
                self.req(who, method, path, body, ok if sees else 404)

    def test_station_moved_to_other_agent(self):
        """站从乙换到甲：渠道接口跟着站走，乙马上什么都看不到。操作日志照所有动作的通用口径（不为通知单独改）：新服务商甲看得到这个站的全部记录；
        乙只剩自己任内的旧记录（写审计时存了当时的服务商），换手之后的新操作看不到。"""
        self.assertEqual((self.logged("A"), self.logged("B")), ({"A", "s1"}, {"B", "s2"}))
        self.access("B", "s2", True)
        self.access("A", "s2", False)
        self.su.execute("UPDATE station SET agent_id = %s WHERE id = %s", (self.A, self.s2))
        self.assertEqual(self.logged("A"), {"A", "s1", "s2"})
        s2 = self.ch["s2"]["id"]
        self.req("A", "PATCH", f"/{s2}", {"rev": self.rev(s2), "mention_mobiles": []}, 200)
        acts = lambda who: [x["action"] for x in self.req(who, "GET", f"/api/admin/audit?target_type=notify_channel&target_id={s2}", want=200).json()["items"]]   # noqa: E731
        self.assertEqual((acts("A"), acts("B")), (["notify.channel_update", "notify.channel_create"], ["notify.channel_create"]))
        self.access("A", "s2", True)
        self.access("B", "s2", False)
        self.req("B", "POST", "", self.body(owner_kind="station", station_id=self.s2), 404)

    def test_station_moved_to_other_customer(self):
        """站换了客户：原客户留下的站点渠道和它的日志，新旧客户都看不到。st-demo-01 有设备和测点按 (客户, 站) 外键引用着，
        换不了客户，所以用新建的空站 s2。"""
        uid = self.q("INSERT INTO users (login, display_name, password_hash, tenant_id) VALUES (%s, 'zz', 'x', %s) RETURNING id", "zz-nt-old-" + self.t2, self.t2)[0]
        self.su.execute("INSERT INTO user_scopes (user_id, role, tenant_id) VALUES (%s, 'tenant_admin', %s)", (uid, self.t2))
        self.session("old", uid)
        self.assertEqual((self.logged("old"), self.logged("tenant")), ({"s2"}, {"s1"}))
        self.access("old", "s2", True)
        self.access("tenant", "s2", False)
        self.su.execute("UPDATE station SET tenant_id = %s, org_unit_id = (SELECT org_unit_id FROM station WHERE id = %s) WHERE id = %s", (self.t1, self.s1, self.s2))
        self.assertEqual((self.logged("old"), self.logged("tenant")), (set(), {"s1"}))
        self.access("old", "s2", False)
        self.access("tenant", "s2", False)

    def test_customer_audit(self):
        """租户管理员、站点管理员看得到自己站点渠道的操作（字段照客户侧裁），其他客户侧角色和演示账号看不到；平台、服务商的渠道客户看不到。"""
        for who in ("tenant", "manager"):
            for query in ("", "&category=notify", "&action=notify.channel_create"):
                self.assertEqual(self.logged(who, query), {"s1"}, (who, query))
        r = self.req("manager", "GET", "/api/admin/audit?category=notify").json()["items"][0]
        self.assertEqual((r["actor_login"], r["action_name"]), ("刻度云平台运维", "新建通知渠道"))
        self.assertFalse({"ip", "agent_id", "actor_agent_id"} & set(r))
        for who in ("operator", "viewer", "demo-admin", "ai-agent"):
            for query in ("", "&category=notify"):
                self.assertEqual(self.logged(who, query), set(), (who, query))
        self.req("ai-chat", "GET", "/api/admin/audit", want=403)

    def test_void_while_test_in_flight(self):
        """发送循环领走测试之后渠道被作废：旧结果不写测通，填回同一地址也要重测。没作废的照常测通。"""
        from newco.automation import notify_loop as nl
        self.su.execute("UPDATE notify_delivery SET status = 'skipped' WHERE status IN ('queued', 'held', 'sending')")
        for void in (True, False):
            with self.subTest(void=void):
                url = wecom()
                ch = self.make({"owner_kind": "platform"}, url=url)
                cid = ch["id"]
                tid = self.req("platform", "POST", f"/{cid}/test", want=202).json()["test_id"]
                d = nl.claim(self.su, set())
                self.assertEqual(d["id"], tid)
                if void:
                    self.act("void", cid, confirm=ch["name"])
                    self.act("address", cid, url=url)
                self.assertTrue(nl.record(self.su, d, "zz", wire.Outcome("sent", http_status=200, errcode=0)))
                r = self.req("platform", "GET", f"/{cid}/test/{tid}").json()
                self.assertEqual((r["status"], r["verified"]), ("sent", not void))
                self.act("enable", cid, 409 if void else 200)

    def test_manager_here_operator_there(self):
        """同一账号在本站是管理员、在别的站是运维员：别的站的渠道看得到（手机号遮住）、改不了、也建不了。"""
        uid = self.q("SELECT user_id FROM auth_session WHERE token_hash = %s", self.auth.token_hash(self.tok["manager"]))[0]
        ou = self.q("SELECT org_unit_id FROM station WHERE id = %s", self.s1)[0]
        s3 = self.q("INSERT INTO station (tenant_id, org_unit_id, code, name) VALUES (%s, %s, %s, 'zz 同客户另一站') RETURNING id",
                    self.t1, ou, "zz-" + uuid.uuid4().hex[:8])[0]
        ch = self.make({"owner_kind": "station", "station_id": s3})
        self.su.execute("INSERT INTO user_scopes (user_id, role, tenant_id, station_id) VALUES (%s, 'operator', %s, %s)", (uid, self.t1, s3))
        self.verify(ch["id"])
        for method, path, body, ok, write in self.calls(ch):
            self.req("manager", method, path, body, 403 if write else ok)
        x = self.req("manager", "GET", f"/{ch['id']}").json()
        self.assertEqual((x["writable"], x["mention_mobiles"]), (False, ["138****1111"]))
        self.req("manager", "POST", "", self.body(owner_kind="station", station_id=s3), 404)
        self.req("manager", "PATCH", f"/{self.ch['s1']['id']}", {"rev": 1, "name": "zz 本站"}, 200)
        # 操作日志按站分别判：只看得到自己是管理员的那个站；导出同一个范围
        here, there = str(self.ch["s1"]["id"]), str(ch["id"])
        for query in ("", "&category=notify", "&action=notify.channel_create"):
            ids = {x["target_id"] for x in self.req("manager", "GET", "/api/admin/audit?page_size=100" + query, want=200).json()["items"]
                   if x["target_type"] == "notify_channel"}
            self.assertIn(here, ids, query)
            self.assertNotIn(there, ids, query)
        for cid, seen in ((here, True), (there, False)):
            r = self.req("manager", "GET", f"/api/admin/audit/export?since=2020-01-01&until=2020-01-02&target_type=notify_channel&target_id={cid}", want=200)
            empty = len(r.text.splitlines())
            since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            r = self.req("manager", "GET", f"/api/admin/audit/export?since={since}&target_type=notify_channel&target_id={cid}", want=200)
            self.assertEqual(len(r.text.splitlines()) > empty, seen)
            self.assertNotIn("zz-nt-platform", r.text)   # 平台操作人照客户侧裁

    # ---------- 开关和钥匙 ----------
    def test_switch_off(self):
        on = self.req("platform", "GET", "/api/admin/me").json()
        self.assertEqual((on["features"].pop("notify_channels"), on["caps"].pop("notify_channels")), (True, {"access": "rw", "scope": "platform"}))
        calls = [*self.calls(self.ch["P"]), ("GET", "", None, 0, 0), ("POST", "", {"url": wecom()}, 0, 0), ("GET", "/x", None, 0, 0), ("GET", "/api/admin/notify/summary", None, 0, 0)]
        for off in ("0", "", "true"):
            with mock.patch.dict(os.environ, {"NOTIFY_CHANNELS": off}):
                self.assertEqual(self.req("platform", "GET", "/api/admin/me").text, json.dumps(on, ensure_ascii=False, separators=(",", ":")))
                for method, path, body, *_ in calls:
                    self.req("platform", method, path, body, 404)
                self.req("platform", "POST", "", want=404, content="{bad", headers={"Content-Type": "application/json"})
                self.req("platform", "PUT", "", {}, 404)
                self.assertEqual(self.req("platform", "GET", "").text, self.req("platform", "GET", "/api/admin/zz-none").text)
                self.req("tenant", "GET", "/api/admin/audit?category=notify", want=400)
                self.assertEqual(self.logged("tenant", ""), set())

    def test_keys_missing_or_bad(self):
        import base64
        zero = base64.b64encode(bytes(32)).decode()
        stop = ("/disable", "/void")   # 停用和作废不用钥匙：地址泄漏时钥匙坏了也要能停
        writes = [x for x in self.calls(self.ch["s1"]) if x[4] and not x[1].endswith(stop)] + [("POST", "", self.body(owner_kind="platform"), 0, 0)]
        for env in ({"NOTIFY_PUBLIC_KEY": ""}, {"NOTIFY_HASH_KEY": ""}, {"NOTIFY_PUBLIC_KEY": "zz不是base64"}, {"NOTIFY_PUBLIC_KEY": zero}, {"NOTIFY_HASH_KEY": "QUJD"}):
            with mock.patch.dict(os.environ, env):
                for method, path, body, *_ in writes:
                    r = self.req("platform", method, path, body, 409).json()
                    self.assertEqual((r["code"], r["detail"]), ("not_configured", "通知密钥未配置，请联系平台管理员"))
                self.req("platform", "GET", "", want=200)
        i, name = self.ch["s1"]["id"], self.ch["s1"]["name"]
        self.verify(i)
        self.su.execute("UPDATE notify_channel SET enabled = true WHERE id = %s", (i,))
        with mock.patch.dict(os.environ, {"NOTIFY_PUBLIC_KEY": "", "NOTIFY_HASH_KEY": ""}):
            self.req("platform", "POST", f"/{i}/disable", {"rev": self.rev(i)}, 200)
            self.req("platform", "POST", f"/{i}/void", {"rev": self.rev(i), "confirm": name}, 200)
        self.assertEqual(self.q("SELECT enabled, url_enc, url_hash, secret_enc FROM notify_channel WHERE id = %s", i), (False, None, None, None))

    # ---------- 地址、测试、启停、作废 ----------
    def test_sealed_and_validation(self):
        url, sec = ding()
        ch = self.req("platform", "POST", "", self.body(owner_kind="platform", kind="dingtalk", url=url, secret=sec), 201).json()
        enc, senc = self.q("SELECT url_enc, secret_enc FROM notify_channel WHERE id = %s", ch["id"])
        sk = wire.load_secret_key(KEYS)
        self.assertEqual((wire.open_sealed(sk, enc, purpose="url"), wire.open_sealed(sk, senc, purpose="secret")), (url, sec))
        self.assertEqual((ch["url_tail"], ch["has_secret"], ch["enabled"], ch["verified_at"]), (url[-4:], True, False, None))
        p = {"owner_kind": "platform"}
        for bad in ({"url": wecom().replace("https", "http")}, {"url": wecom().replace("qyapi", "evil")}, {"url": "x" * 601}, {"url": 5}, {"url": wecom(), "zz": 1},
                    {"kind": "dingtalk", "url": url}, {"kind": "dingtalk", "url": url, "secret": "abc" * 9}, {"secret": sec}, {"mention_mobiles": [MOBILE] * 6},
                    {"mention_mobiles": ["1３800001111"]}, {"name": "zz " + MOBILE}, {"name": "a\0b"}):
            r = self.req("platform", "POST", "", self.body(**p, **bad), 422)
            self.assertTrue(all(set(d) <= {"type", "loc", "msg"} for d in r.json()["detail"]), r.text)
        for key in ("AbCd1234", wecom(), MOBILE):   # 把令牌、地址当键名交上来：不回显
            r = self.req("platform", "POST", "", self.body(**p, **{key: 1}), 422)
            self.assertEqual(r.json()["detail"][0]["loc"], ["body", "未知字段"])
            self.assertNotIn(key, r.text)
        self.assertEqual(self.req("platform", "POST", "", self.body(**p, mention_mobiles=["1"]), 422).json()["detail"][0]["loc"], ["body", "mention_mobiles", 0])
        self.req("platform", "POST", "", {"url": wecom()}, 422)   # 缺字段：缺省会带回整个请求体
        for ips in (["10.0.0.1"], OSError("x")):
            self.dns.side_effect = [ips]
            self.req("platform", "POST", "", self.body(**p), 503)

    def test_test_enable_flow(self):
        cid = self.ch["s1"]["id"]
        self.act("enable", cid, 409, who="manager")
        t = self.req("manager", "POST", f"/{cid}/test", want=202).json()
        self.assertEqual((t["status"], t["done"], t["verified"]), ("queued", False, False))
        self.assertEqual(self.q("SELECT kind, body, requested_by IS NOT NULL FROM notify_delivery WHERE id = %s", t["test_id"]), ("test", None, True))
        self.su.execute("UPDATE notify_delivery SET status = 'failed', error = %s WHERE id = %s", (f"zz key={'ab' * 9} {MOBILE}", t["test_id"]))
        r = self.req("operator", "GET", f"/{cid}/test/{t['test_id']}", want=200).json()
        self.assertEqual((r["done"], r["error"]), (True, "zz key=*** 138****1111"))
        self.req("platform", "GET", f"/{self.ch['P']['id']}/test/{t['test_id']}", want=404)   # 别的渠道的测试
        self.su.execute("UPDATE notify_channel SET verified_at = now(), fail_streak = 5, disabled_reason = 'zz' WHERE id = %s", (cid,))
        self.assertEqual(self.req("manager", "GET", f"/{cid}").json()["fail_streak"], 5)   # 测通本身不清零
        on = self.act("enable", cid, who="manager")
        self.assertEqual((on["enabled"], on["fail_streak"], on["disabled_reason"]), (True, 0, None))
        self.act("enable", cid, 409)
        off = self.act("disable", cid)
        self.assertEqual((off["enabled"], off["verified_at"] is not None), (False, True))
        self.act("disable", cid, 409)
        self.act("enable", cid)
        got = [r[0] for r in self.su.execute("SELECT action FROM audit_log WHERE id > %s AND target_id = %s AND station_id = %s ORDER BY id", (self.audit0, str(cid), self.s1))]
        self.assertEqual(got, ["notify.channel_" + x for x in ("create", "test", "enable", "disable", "enable")])

    def test_rate_limit(self):
        cid = self.ch["P"]["id"]
        for _ in range(3):
            self.req("platform", "POST", f"/{cid}/test", want=202)
        r = self.req("platform", "POST", f"/{cid}/test", want=429)
        self.assertEqual((r.json()["code"], r.headers["retry-after"]), ("rate_limited", str(r.json()["retry_after_s"])))
        self.assertTrue(1 <= r.json()["retry_after_s"] <= 60)
        self.req("platform", "POST", f"/{self.ch['A']['id']}/test", want=202)   # 按渠道算
        self.su.execute("UPDATE notify_delivery SET created_at = now() - interval '61 seconds' WHERE channel_id = %s", (cid,))
        self.req("platform", "POST", f"/{cid}/test", want=202)

    def test_address_change_needs_retest(self):
        url, sec = ding()
        cid = self.make({"owner_kind": "agent", "agent_id": self.A}, kind="dingtalk", url=url, secret=sec)["id"]
        url2, sec2 = ding()
        for what, body in (("换地址", {"url": url2, "secret": sec2}), ("只换密钥", {"secret": sec}), ("同一地址重新提交", {"url": url2, "secret": sec})):
            with self.subTest(what):
                self.verify(cid)
                self.act("enable", cid, who="A")
                self.su.execute("UPDATE notify_channel SET enabled = false, fail_streak = 5, disabled_reason = 'zz 自动停用' WHERE id = %s", (cid,))
                r = self.act("address", cid, who="A", **body)
                self.assertEqual((r["fail_streak"], r["disabled_reason"]), (0, None))   # 旧机器人的失败不算到新的头上
                self.verify(cid)
                self.act("enable", cid, who="A")
                r = self.act("address", cid, who="A", **body)
                self.assertEqual((r["enabled"], r["verified_at"], r["url_tail"]), (False, None, url2[-4:]))
                self.act("enable", cid, 409, who="A")
        self.act("address", cid, 422, url=url)   # 钉钉换地址要带新密钥
        self.act("address", cid, 422)

    def test_void(self):
        url, sec = ding()
        ch = self.make({"owner_kind": "platform"}, kind="dingtalk", url=url, secret=sec)
        cid = ch["id"]
        self.verify(cid)
        self.act("enable", cid)
        self.su.execute("UPDATE notify_channel SET disabled_reason = 'zz' WHERE id = %s", (cid,))
        self.assertEqual(self.act("void", cid, 400)["code"], "confirm_required")
        self.act("void", cid, 400, confirm="别的")
        v = self.act("void", cid, confirm=ch["name"])
        self.assertEqual((v["enabled"], v["url_tail"], v["has_secret"], v["verified_at"], v["disabled_reason"]), (False, None, False, None, None))
        self.assertEqual(self.q("SELECT num_nonnulls(url_enc, url_hash, secret_enc) FROM notify_channel WHERE id = %s", cid)[0], 0)
        self.req("platform", "POST", f"/{cid}/test", want=409)
        self.act("enable", cid, 409)
        self.act("void", cid, 409, confirm=ch["name"])
        self.act("address", cid, 409, secret=sec)
        self.act("address", cid, url=url, secret=sec)
        self.req("platform", "POST", f"/{cid}/test", want=202)

    def test_rev_conflict(self):
        ch = self.ch["P"]
        self.verify(ch["id"])
        self.req("platform", "PATCH", f"/{ch['id']}", {"rev": ch["rev"], "name": "zz 先改"}, 200)
        for method, path, body, _, write in self.calls(ch):
            if write and not path.endswith("/test"):
                self.assertEqual(self.req("platform", method, path, {**body, "rev": ch["rev"]}, 409).json()["code"], "state_changed", path)
        self.assertEqual(self.q("SELECT name FROM notify_channel WHERE id = %s", ch["id"])[0], "zz 先改")

    def test_duplicate_hint(self):
        url = wecom()
        b = self.make({"owner_kind": "agent", "agent_id": self.B}, url=url)
        self.assertIsNone(b["duplicate_hint"])
        a = self.make({"owner_kind": "agent", "agent_id": self.A}, who="A", url=url)
        self.assertIn("已在别处登记", a["duplicate_hint"])
        self.assertNotIn(b["name"], a["duplicate_hint"])
        p = self.make({"owner_kind": "platform"}, url=url)
        self.assertTrue(a["name"] in p["duplicate_hint"] and b["name"] in p["duplicate_hint"])
        r = self.act("address", self.ch["s1"]["id"], who="manager", url=url)
        self.assertEqual([n in r["duplicate_hint"] for n in (a["name"], b["name"], p["name"], "已在别处登记")], [False, False, False, True])

    def test_fallback(self):
        p, a = self.ch["P"], self.ch["A"]
        self.req("A", "PATCH", f"/{a['id']}", {"rev": a["rev"], "is_fallback": True, "confirm": a["name"]}, 422)
        self.req("A", "POST", "", self.body(owner_kind="platform", is_fallback=True), 403)
        patch = lambda want, **kw: self.req("platform", "PATCH", f"/{p['id']}", {"rev": self.rev(p["id"]), **kw}, want)   # noqa: E731
        patch(400, is_fallback=True)
        patch(200, is_fallback=True, confirm=p["name"])
        dup = self.body(owner_kind="platform", is_fallback=True)
        self.req("platform", "POST", "", dup, 400)
        self.assertEqual(self.req("platform", "POST", "", {**dup, "confirm": dup["name"]}, 409).json()["code"], "conflict")
        self.verify(p["id"])
        self.assertEqual(self.act("enable", p["id"], 400)["code"], "confirm_required")
        self.act("enable", p["id"], confirm=p["name"])
        for what in ("disable", "address", "void"):
            self.assertEqual(self.act(what, p["id"], 400, **({"url": wecom()} if what == "address" else {}))["code"], "confirm_required")
        patch(400, name="zz 改名")
        patch(400, is_fallback=False)
        self.act("disable", p["id"], confirm=p["name"])
        patch(200, is_fallback=False, confirm=p["name"])

    def test_audit_scope(self):
        """平台渠道的审计只给平台看：不记操作人所属服务商；服务商渠道、站点渠道记归属。"""
        uid = self.q("SELECT user_id FROM auth_session WHERE token_hash = %s", self.auth.token_hash(self.tok["platform"]))[0]
        self.su.execute("INSERT INTO user_scopes (user_id, role, agent_id) VALUES (%s, 'agent_admin', %s)", (uid, self.A))   # 平台账号同时挂着服务商授权
        self.req("platform", "POST", f"/{self.ch['P']['id']}/test", want=202)
        rows = {r[0]: r[1:] for r in self.su.execute("SELECT target_id::bigint, actor_agent_id, agent_id, station_id FROM audit_log WHERE id > %s ORDER BY id", (self.audit0,))}
        self.assertEqual([rows[self.ch[k]["id"]] for k in ("P", "A", "s1")], [(None, None, None), (None, self.A, None), (None, self.A, self.s1)])


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ConcurrentTest(unittest.TestCase):
    """真连接、真提交：先占住渠道行，等请求都排上队再一起放开。"""
    def setUp(self):
        import psycopg

        from newco import auth
        self.su = su = psycopg.connect(DSN, autocommit=True)
        self.addCleanup(su.close)
        login, self.tok = "zz-nt-" + uuid.uuid4().hex[:8], auth.new_token()
        uid = su.execute("INSERT INTO users (login, display_name, password_hash) VALUES (%s, 'zz', 'x') RETURNING id", (login,)).fetchone()[0]
        su.execute("INSERT INTO user_scopes (user_id, role) VALUES (%s, 'platform_admin')", (uid,))
        su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')", (auth.token_hash(self.tok), uid))
        self.cid = cid = su.execute("INSERT INTO notify_channel (name, kind, owner_kind, url_enc, url_tail, url_hash) VALUES "
                                    "('zz', 'wecom', 'platform', 'x', 'abcd', %s) RETURNING id", (uuid.uuid4().bytes,)).fetchone()[0]

        def clean():
            su.execute("DELETE FROM notify_delivery WHERE channel_id = %s", (cid,))
            su.execute("DELETE FROM notify_channel WHERE id = %s", (cid,))
            su.execute("DELETE FROM auth_session WHERE user_id = %s", (uid,))
            su.execute("DELETE FROM user_scopes WHERE user_id = %s", (uid,))
            su.execute("UPDATE users SET status = 'disabled' WHERE id = %s", (uid,))   # 审计只追加、引用着账号，删不掉
        self.addCleanup(clean)

    def together(self, calls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import auth
        n, app = len(calls), "zz-nt-" + uuid.uuid4().hex[:8]

        def one(call):
            cl = TestClient(api.app)
            cl.cookies.set(auth.COOKIE, self.tok)
            return cl.request(call[0], f"{BASE}/{self.cid}{call[1]}", json=call[2]).status_code
        with ConnectionPool(DSN, min_size=n, max_size=n, kwargs={"autocommit": True, "application_name": app}, configure=lambda c: c.execute("SET ROLE newco_api") and None) as pool, \
                mock.patch.object(api, "pool", pool), mock.patch.dict(os.environ, ENV), ThreadPoolExecutor(n) as ex:
            with psycopg.connect(DSN) as hold:
                hold.execute("SELECT 1 FROM notify_channel WHERE id = %s FOR UPDATE", (self.cid,))
                jobs = [ex.submit(one, x) for x in calls]
                end = time.monotonic() + 20
                waiting = 0
                while waiting < n and time.monotonic() < end:
                    time.sleep(0.05)
                    waiting = self.su.execute("SELECT count(*) FROM pg_stat_activity WHERE application_name = %s AND wait_event_type = 'Lock'", (app,)).fetchone()[0]
            self.assertEqual(waiting, n, "请求没有全部排队等锁，并发没造出来")
            return sorted(j.result(timeout=20) for j in jobs)

    def test_parallel_tests_never_exceed_limit(self):
        """8 个并发的发送测试：正好 3 个成功。"""
        self.assertEqual(self.together([("POST", "/test", None)] * 8), [202] * 3 + [429] * 5)
        self.assertEqual(self.su.execute("SELECT count(*) FROM notify_delivery WHERE channel_id = %s", (self.cid,)).fetchone()[0], 3)

    def test_same_rev_only_one_wins(self):
        """带同一个 rev 的并发写：只成功一个，另一个 409，只记一条审计。"""
        self.assertEqual(self.together([("PATCH", "", {"rev": 1, "name": f"zz 并发 {x}"}) for x in "甲乙"]), [200, 409])
        self.assertEqual(self.su.execute("SELECT rev FROM notify_channel WHERE id = %s", (self.cid,)).fetchone()[0], 2)
        self.assertEqual(self.su.execute("SELECT count(*) FROM audit_log WHERE target_type = 'notify_channel' AND target_id = %s", (str(self.cid),)).fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
