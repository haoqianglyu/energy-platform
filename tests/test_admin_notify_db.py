"""自动化 A 期 N4：通知渠道、订阅、发送记录接口（newco/api_admin_notify.py，开关 NOTIFY_CHANNELS，默认关）。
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

    def test_reasons_all_have_text(self):
        """发送循环会写的原因编码，接口都有中文说明；没有多余的。"""
        src = (ROOT / "newco/automation/notify_loop.py").read_text(encoding="utf-8")
        pats = (r'(?:return|else) "([a-z]\w+)"', r"reason = '(\w+)'", r'"(?:queued|failed|skipped)", "(\w+)"', r'reason: str = "(\w+)"',
                r'row\[1\], "(\w+)"', r'"(\w+)" if hit', r'return "(\w+)" if')
        self.assertEqual({x for p in pats for x in re.findall(p, src)} - {"done"}, set(N.REASONS))   # done 是任务状态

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

    def sub(self, ch, **kw):
        """直接插一条订阅，返回 id。"""
        row = {"channel_id": ch["id"], "scope": "stations" if kw.get("station_ids") else "all", **kw}
        return self.q(f"INSERT INTO notify_subscription ({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))}) RETURNING id", *row.values())[0]

    def subs(self, who, ch, want=200):
        return self.req(who, "GET", f"/{ch['id']}/subscriptions", want=want).json()

    def write_sub(self, who, ch, want, sid=None, **kw):
        """新建（没给 sid）或修改订阅，rev 取最新的。"""
        return self.req(who, "PATCH" if sid else "POST", f"/{ch['id']}/subscriptions" + (f"/{sid}" if sid else ""), {"rev": self.rev(ch["id"]), **kw}, want).json()

    def drop_sub(self, who, ch, sid, want, **kw):
        return self.req(who, "DELETE", f"/{ch['id']}/subscriptions/{sid}", want=want, params={"rev": self.rev(ch["id"]), **kw}).json()

    def alarm(self, station):
        return self.q("INSERT INTO alarm (tenant_id, station_id, rule, severity, subject, title, started_at) "
                      "SELECT tenant_id, id, %s, 'critical', '', 'zz', now() FROM station WHERE id = %s RETURNING id", "zz_" + uuid.uuid4().hex[:8], station)[0]

    def dlv(self, ch, alarm=None, **kw):
        row = {"channel_id": ch["id"], "url_hash": b"zz", "kind": "recovered" if alarm else "system", "status": "sent", "alarm_id": alarm, **kw}
        return self.q(f"INSERT INTO notify_delivery ({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))}) RETURNING id", *row.values())[0]

    def sent(self, who, query="", want=200):
        """发送记录的 id，新的在前。"""
        r = self.req(who, "GET", "/api/admin/notify/deliveries?page_size=100" + query, want=want).json()
        return [x["id"] for x in r["items"]] if want == 200 else r

    # ---------- 越权 ----------
    SEES = {"platform": ("P", "A", "B", "s1", "s2"), "A": ("A", "s1"), "B": ("B", "s2"), "tenant": ("s1",), "manager": ("s1",), "operator": ("s1",), "demo-admin": ("s1",)}
    READONLY = ("operator", "demo-admin")
    DENIED = ("viewer", "ai-agent", "ai-chat")

    def calls(self, ch):
        """作用在一个渠道上的每个接口：(方法, 路径, 请求体, 成功码, 是不是写)。"""
        i, name = ch["id"], ch["name"]
        tid = self.q("SELECT notify_request_test(%s, NULL)", i)[0]
        r, subs = {"rev": self.rev(i)}, f"/{i}/subscriptions"
        one = f"{subs}/{self.sub(ch)}"
        return [("GET", subs, None, 200, False), ("POST", subs, r, 201, True), ("PATCH", one, {**r, "enabled": False}, 200, True),
                ("DELETE", f"{one}?rev={r['rev']}", None, 200, True), ("GET", f"/api/admin/notify/deliveries?channel_id={i}", None, 200, False),
                ("GET", f"/{i}", None, 200, False), ("GET", f"/{i}/test/{tid}", None, 200, False), ("PATCH", f"/{i}", {**r, "name": "zz 新名"}, 200, True),
                ("POST", f"/{i}/address", {**r, "url": wecom()}, 200, True), ("POST", f"/{i}/enable", r, 200, True),
                ("POST", f"/{i}/void", {**r, "confirm": name}, 200, True), ("POST", f"/{i}/test", None, 202, True), ("POST", f"/{i}/disable", r, 200, True)]

    def test_matrix(self):
        """完整性按（方法, 路径）比。不针对某个渠道的三个各有自己的矩阵：test_list_summary_and_masking、test_create_matrix。"""
        routes = {(m, re.sub(r"\{\w+\}", "#", r.path).removeprefix(BASE)) for r in N.router.routes for m in r.methods}
        others = {("GET", ""), ("POST", ""), ("GET", "/api/admin/notify/summary")}
        als = {x: self.alarm(sid) for x, sid in (("s1", self.s1), ("s2", self.s2))}
        for k, ch in self.ch.items():
            self.verify(ch["id"])
            calls = self.calls(ch)
            self.assertEqual({(m, re.sub(r"\d+", "#", p.split("?")[0])) for m, p, *_ in calls} | others, routes)   # 漏掉任何一个方法都会露出来
            rows = {None: self.dlv(ch), **{x: self.dlv(ch, al) for x, al in als.items()}}
            for who in (*self.SEES, *self.DENIED):
                sees = k in self.SEES.get(who, ())
                if who not in self.DENIED:   # 发送记录：看得到渠道，且告警所在的站也看得到；系统消息只看渠道
                    want = {d for x, d in rows.items() if sees and (x is None or x in self.SEES[who])}
                    self.assertEqual(set(self.sent(who)) & set(rows.values()), want, (who, k))
                    self.assertEqual(sees and set(self.sent(who, f"&channel_id={ch['id']}")) & set(rows.values()), sees and want, (who, k))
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
            self.req(who, "GET", "/api/admin/notify/deliveries", want=403)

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
        rows = {self.dlv(ch)} | ({self.dlv(ch, self.alarm(ch["station_id"]))} if ch["station_id"] else set())
        self.assertEqual(rows & set(self.sent(who)), rows if sees else set(), who)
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
        self.su.execute("DELETE FROM alarm WHERE station_id = %s", (self.s2,))   # 有告警引用着也换不了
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
        calls = [*self.calls(self.ch["P"]), ("GET", "", None, 0, 0), ("POST", "", {"url": wecom()}, 0, 0), ("GET", "/x", None, 0, 0), ("GET", "/api/admin/notify/summary", None, 0, 0),
                 ("GET", "/api/admin/notify/deliveries", None, 0, 0)]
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
                path, old = re.sub(r"rev=\d+", f"rev={ch['rev']}", path), body and {**body, "rev": ch["rev"]}
                self.assertEqual(self.req("platform", method, path, old, 409).json()["code"], "state_changed", path)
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

    # ---------- 订阅 ----------
    def test_sub_crud_and_audit(self):
        ch = self.ch["s1"]
        x = self.write_sub("manager", ch, 201)
        self.assertEqual({k: x[k] for k in ("scope", "stations", "min_severity", "digest_info", "quiet_start", "quiet_end", "include_simulated", "enabled", "scope_note", "channel_rev")},
                         {"scope": "all", "stations": [], "min_severity": "warning", "digest_info": True, "quiet_start": "22:00", "quiet_end": "07:00",
                          "include_simulated": False, "enabled": True, "scope_note": "只有本项目", "channel_rev": ch["rev"] + 1})
        y = self.write_sub("manager", ch, 200, x["id"], min_severity="critical", quiet_start="23:30", scope="stations", station_ids=[self.s1, self.s1])
        self.assertEqual((y["min_severity"], y["quiet_start"], y["quiet_end"], [s["id"] for s in y["stations"]], y["channel_rev"]),
                         ("critical", "23:30", "07:00", [self.s1], ch["rev"] + 2))
        self.assertEqual(self.write_sub("manager", ch, 200, x["id"], min_severity="critical")["channel_rev"], ch["rev"] + 2)   # 没有变化：不推进 rev、不记审计
        self.assertEqual(self.write_sub("manager", ch, 200, x["id"], scope="all")["stations"], [])
        self.drop_sub("manager", self.ch["s1"], self.sub(self.ch["s2"]), 404)   # 别的渠道的订阅
        self.assertEqual(self.drop_sub("manager", ch, x["id"], 200), {"deleted": x["id"], "channel_rev": ch["rev"] + 4})
        self.assertEqual(self.subs("manager", ch), {"items": [], "channel_rev": ch["rev"] + 4})
        items = self.req("manager", "GET", f"/api/admin/audit?category=notify&target_id={ch['id']}", want=200).json()["items"]
        self.assertEqual([i["action_name"] for i in items], ["删除通知订阅", "修改通知订阅", "修改通知订阅", "新建通知订阅", "新建通知渠道"])
        d = self.q("SELECT detail FROM audit_log WHERE action = 'notify.subscription_update' ORDER BY id LIMIT 1 OFFSET (SELECT count(*) - 2 FROM audit_log WHERE action = 'notify.subscription_update')")[0]
        self.assertEqual((d["subscription_id"], d["before"]["min_severity"], d["after"]["min_severity"]), (x["id"], "warning", "critical"))
        d = self.q("SELECT detail FROM audit_log WHERE action = 'notify.subscription_delete' ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual(d["before"], {"scope": "all", "station_ids": [], "min_severity": "critical", "digest_info": True, "quiet_start": "23:30", "quiet_end": "07:00",
                                       "include_simulated": False, "enabled": True})   # 删掉的是什么查得到
        same = self.write_sub("manager", ch, 201, quiet_start="08:00", quiet_end="08:00")   # 相同 = 不静默，不拒绝
        self.assertEqual((same["quiet_start"], same["quiet_end"]), ("08:00", "08:00"))
        for m in (N.SubscriptionOut, N.SubscriptionPatch, N.SubscriptionCreate):
            self.assertTrue(all("相同 = 不静默" in m.model_fields[f].description for f in ("quiet_start", "quiet_end")))
        who = lambda: self.q("SELECT created_by, updated_by FROM notify_subscription WHERE id = %s", same["id"])   # noqa: E731
        uid = {w: self.q("SELECT user_id FROM auth_session WHERE token_hash = %s", self.auth.token_hash(self.tok[w]))[0] for w in ("manager", "A")}
        self.assertEqual(who(), (uid["manager"], uid["manager"]))
        self.write_sub("A", ch, 200, same["id"], digest_info=False)
        self.assertEqual(who(), (uid["manager"], uid["A"]))
        for bad in ({"min_severity": "info"}, {"quiet_start": "24:00"}, {"quiet_end": "7:00"}, {"quiet_end": "07:00\n"}, {"scope": "stations"}, {"scope": "stations", "station_ids": []},
                    {"scope": "all", "station_ids": [self.s1]}, {"station_ids": [self.s1]}, {"zz": 1}, {"scope": "stations", "station_ids": [0]}):
            self.write_sub("manager", ch, 422, **bad)
        for _ in range(N.MAX_SUBS):
            self.sub(ch)
        self.assertEqual(self.write_sub("manager", ch, 409)["code"], "limit_reached")

    def test_sub_scope(self):
        """平台渠道任意站；服务商渠道只名下站；站点渠道只本站。不许订的和不存在的同一句 404。"""
        for k, note in (("P", "平台上全部项目，以后新增的自动包含"), ("A", "本服务商名下全部项目：以后新增的自动包含，换走的不再发"), ("s1", "只有本项目")):
            self.assertEqual(self.write_sub("platform", self.ch[k], 201)["scope_note"], note)
        self.assertEqual(self.write_sub("platform", self.ch["P"], 201, scope="stations", station_ids=[self.s1, self.s2])["scope_note"], "指定的 2 个项目")
        ids = {"s1": self.s1, "s2": self.s2, "no": N.BIG}
        for who, k, ok in (("platform", "P", ("s1", "s2")), ("platform", "A", ("s1",)), ("A", "A", ("s1",)), ("platform", "s1", ("s1",)), ("A", "s1", ("s1",)), ("manager", "s1", ("s1",))):
            said = set()
            for name, sid in ids.items():
                with self.subTest(who=who, channel=k, station=name):
                    r = self.write_sub(who, self.ch[k], 201 if name in ok else 404, scope="stations", station_ids=sorted({ids[ok[0]], sid}))
                    said |= set() if name in ok else {r["detail"]}
            self.assertEqual(said, {"有项目不存在，或不能订到这个渠道"})
            x = self.sub(self.ch[k])
            self.write_sub(who, self.ch[k], 404, x, scope="stations", station_ids=[N.BIG])

    def test_sub_station_moved(self):
        """服务商渠道订的站换走：标「已不在范围」，原服务商看不到新站名；发送记录里那个站的告警也看不到了，系统消息还在。"""
        a = self.ch["A"]
        self.su.execute("UPDATE station SET agent_id = %s WHERE id = %s", (self.A, self.s2))
        x = self.write_sub("A", a, 201, scope="stations", station_ids=[self.s1, self.s2])
        self.assertEqual([(s["name"], s["in_range"]) for s in x["stations"]][1], ("zz 别的站", True))
        mine, moved, system = self.dlv(a, self.alarm(self.s1)), self.dlv(a, self.alarm(self.s2)), self.dlv(a)
        self.assertEqual(self.sent("A", f"&channel_id={a['id']}"), [system, moved, mine])
        self.su.execute("UPDATE station SET agent_id = %s, name = 'zz 换手后的名字' WHERE id = %s", (self.B, self.s2))
        r = self.req("A", "GET", f"/{a['id']}/subscriptions", want=200)
        self.assertNotIn("zz 换手后的名字", r.text)
        s = {s["id"]: s for s in r.json()["items"][0]["stations"]}
        self.assertEqual(s[self.s2], {"id": self.s2, "name": None, "in_range": False, "note": "已不在范围，不会发送"})
        self.assertTrue(s[self.s1]["in_range"] and s[self.s1]["name"])
        self.assertEqual(self.subs("platform", a)["items"][0]["stations"][1]["name"], "zz 换手后的名字")
        self.write_sub("A", a, 404, x["id"], station_ids=[self.s1, self.s2])
        self.write_sub("A", a, 200, x["id"], min_severity="critical")   # 不动项目清单的修改不受影响
        self.assertEqual(self.sent("A", f"&channel_id={a['id']}"), [system, mine])
        self.assertEqual(self.sent("platform", f"&channel_id={a['id']}"), [system, moved, mine])
        self.sent("B", f"&channel_id={a['id']}", 404)
        self.assertFalse({mine, moved, system} & set(self.sent("B")))

    def test_will_send(self):
        p, a, lab = self.ch["P"], self.ch["A"], self.q("SELECT id FROM station WHERE code = 'st-lab-01'")[0]
        every, only = self.sub(p), self.sub(p, station_ids=[lab])
        notes = lambda ch: {x["id"]: (x["will_send"], x["send_note"][:5]) for x in self.subs("platform", ch)["items"]}   # noqa: E731
        self.assertEqual(notes(p), {every: (False, "渠道没启用"), only: (False, "渠道没启用")})
        self.su.execute("UPDATE notify_channel SET enabled = true, verified_at = now() WHERE id = ANY(%s)", ([p["id"], a["id"], self.ch["s2"]["id"]],))
        self.assertEqual(notes(p), {every: (False, "普通群暂时"), only: (True, "会发送")})
        with mock.patch("newco.automation.notify_loop.FULL_SPAM_GUARD", True):   # 和发送循环是同一份判断
            self.assertEqual(notes(p)[every], (True, "会发送"))
            gone = self.sub(a, station_ids=[self.s2])
            self.assertEqual(notes(a), {gone: (False, "订的项目都")})
            own = self.sub(self.ch["s2"])
            self.assertEqual(notes(self.ch["s2"])[own], (True, "会发送"))
            self.su.execute("UPDATE station SET tenant_id = %s, org_unit_id = (SELECT org_unit_id FROM station WHERE id = %s) WHERE id = %s", (self.t1, self.s1, self.s2))
            self.assertEqual(notes(self.ch["s2"])[own], (False, "订的项目都"))
        self.su.execute("UPDATE notify_channel SET is_fallback = true WHERE id = %s", (p["id"],))
        self.su.execute("UPDATE notify_subscription SET enabled = false WHERE id = %s", (only,))
        self.assertEqual(notes(p), {every: (True, "会发送"), only: (False, "订阅已停用")})

    def test_fallback_sub(self):
        """设成兜底群就自动有一条全部项目 + 严重的订阅；最后一条不许删、停用、缩小范围，取消兜底群之后可以。"""
        p = self.ch["P"]
        self.sub(p, station_ids=[self.s1])
        off = self.sub(p, enabled=False)   # 停用的、只订几个站的都不算
        ok = {"confirm": p["name"]}
        put = lambda on: self.req("platform", "PATCH", f"/{p['id']}", {"rev": self.rev(p["id"]), "is_fallback": on, **ok}, 200).json()["subscription_hint"]   # noqa: E731
        self.assertIsNone(put(True))
        items = self.subs("platform", p)["items"]
        auto = items[-1]
        self.assertEqual((len(items), auto["scope"], auto["min_severity"], auto["enabled"]), (3, "all", "critical", True))
        d = self.q("SELECT target_id, detail FROM audit_log WHERE action = 'notify.subscription_create' ORDER BY id DESC LIMIT 1")
        self.assertEqual((d[0], d[1]["auto"], d[1]["subscription_id"]), (str(p["id"]), True, auto["id"]))
        for bad in ({"enabled": False}, {"scope": "stations", "station_ids": [self.s1]}):
            self.assertEqual(self.write_sub("platform", p, 409, auto["id"], **bad, **ok)["code"], "conflict")
        self.assertEqual(self.drop_sub("platform", p, auto["id"], 409, **ok)["code"], "conflict")
        self.assertEqual(self.drop_sub("platform", p, auto["id"], 400)["code"], "confirm_required")
        self.assertEqual(self.write_sub("platform", p, 400)["code"], "confirm_required")
        self.write_sub("platform", p, 200, auto["id"], min_severity="warning", **ok)   # 放宽、收回到只收严重都行
        self.write_sub("platform", p, 200, auto["id"], min_severity="critical", **ok)
        self.drop_sub("platform", p, off, 200, **ok)
        other = self.write_sub("platform", p, 201, **ok)["id"]
        self.drop_sub("platform", p, auto["id"], 200, **ok)   # 还有别的一条顶着
        self.drop_sub("platform", p, other, 409, **ok)
        put(False)
        put(True)
        self.assertEqual(len(self.subs("platform", p)["items"]), 2)   # 已有的够用，不再建
        self.assertIn("订阅还在", put(False))   # 取消兜底群不删订阅，提示一句
        self.drop_sub("platform", p, other, 200)
        self.assertIsNone(self.req("platform", "PATCH", f"/{p['id']}", {"rev": self.rev(p["id"]), "mention_mobiles": []}, 200).json()["subscription_hint"])
        new = self.body(owner_kind="platform", is_fallback=True)
        ch = self.req("platform", "POST", "", {**new, "confirm": new["name"]}, 201).json()
        self.assertEqual([(x["scope"], x["min_severity"]) for x in self.subs("platform", ch)["items"]], [("all", "critical")])

    def test_fallback_sub_rolls_back(self):
        """自动建订阅失败、它的审计失败：渠道、订阅、审计一起回滚，新建和修改两条路都是。"""
        p = self.ch["P"]
        new = self.body(owner_kind="platform", is_fallback=True)
        state = lambda: [self.su.execute(x).fetchall() for x in (   # noqa: E731
            "SELECT id, is_fallback, rev FROM notify_channel ORDER BY id", "SELECT id FROM notify_subscription ORDER BY id", "SELECT count(*) FROM audit_log")]
        before, real = state(), N.audit

        def broken(c, request, action, *a, **kw):
            if action == "notify.subscription_create":
                raise RuntimeError("zz")
            return real(c, request, action, *a, **kw)
        for what in ("订阅", "审计"):
            for method, path, body in (("PATCH", f"/{p['id']}", {"rev": p["rev"], "is_fallback": True, "confirm": p["name"]}), ("POST", "", {**new, "confirm": new["name"]})):
                with self.subTest(what=what, method=method):
                    with self.su.transaction(force_rollback=True), mock.patch.object(N, "audit", broken if what == "审计" else real):
                        if what == "订阅":
                            self.su.execute("REVOKE INSERT ON notify_subscription FROM newco_api")
                        self.req("platform", method, path, body, 500)
                        self.assertEqual(state(), before)
                    with self.su.transaction(force_rollback=True):
                        self.req("platform", method, path, body, 200 if method == "PATCH" else 201)   # 不注入时同一个请求是成的

    # ---------- 发送记录 ----------
    def test_deliveries(self):
        ch, al = self.ch["s1"], self.alarm(self.s1)
        at = "2026-01-0{}T00:00:00+08:00".format
        ids = [self.dlv(ch, al, status="failed", reason="send_failed", error=f"zz key={'ab' * 9} {MOBILE}", body="zz 正文", created_at=at(1)),
               self.dlv(ch, al, status="skipped", reason="zz_new", created_at=at(2)), self.dlv(ch, created_at=at(3))]
        here = f"&channel_id={ch['id']}"
        r = self.req("operator", "GET", "/api/admin/notify/deliveries?x=1" + here, want=200)
        self.assertNotIn("zz 正文", r.text)
        x = r.json()["items"]
        self.assertEqual([i["id"] for i in x], ids[::-1])
        self.assertEqual((x[2]["error"], x[2]["reason_text"], x[1]["reason_text"], x[0]["reason_text"]), ("zz key=*** 138****1111", "发送失败，已不再重试", "其他原因", None))
        self.assertEqual((x[2]["station_id"], x[2]["alarm_id"], x[2]["channel_name"], x[0]["station_id"]), (self.s1, al, ch["name"], None))
        for query, want in (("&status=failed,skipped", ids[1::-1]), ("&status=sent", ids[2:]), (f"&alarm_id={al}", ids[1::-1]),
                            ("&since=2026-01-02T00:00:00", ids[:0:-1]), ("&until=2026-01-02T00:00:00", ids[:1])):   # 不带时区按北京时间；含 since 不含 until
            self.assertEqual(self.sent("manager", here + query), want, query)
        self.assertEqual(self.sent("B", f"&alarm_id={al}"), [])
        for bad in ("&status=zz", "&since=2026-01-02T00:00:00&until=2026-01-02T00:00:00", "&cursor=zz"):
            self.sent("manager", here + bad, 400)
        got, cur = [], ""
        while cur is not None:
            p = self.req("manager", "GET", "/api/admin/notify/deliveries?page_size=2" + here + (f"&cursor={cur}" if cur else ""), want=200).json()
            got.append([i["id"] for i in p["items"]])
            cur = p["next_cursor"]
        self.assertEqual(got, [ids[:0:-1], ids[:1]])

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
            su.execute("DELETE FROM notify_subscription WHERE channel_id = %s", (cid,))
            su.execute("DELETE FROM notify_channel WHERE id = %s", (cid,))
            su.execute("DELETE FROM auth_session WHERE user_id = %s", (uid,))
            su.execute("DELETE FROM user_scopes WHERE user_id = %s", (uid,))
            su.execute("UPDATE users SET status = 'disabled' WHERE id = %s", (uid,))   # 审计只追加、引用着账号，删不掉
        self.addCleanup(clean)

    def together(self, calls, in_order=False):
        """in_order：一个排上队了再发下一个，放开后就按这个先后执行；状态码也按这个先后返回。"""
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
                jobs, waiting, end = [], 0, time.monotonic() + 20
                while waiting < n and time.monotonic() < end:
                    while len(jobs) < (waiting + 1 if in_order else n):
                        jobs.append(ex.submit(one, calls[len(jobs)]))
                    time.sleep(0.05)
                    waiting = self.su.execute("SELECT count(*) FROM pg_stat_activity WHERE application_name = %s AND wait_event_type = 'Lock'", (app,)).fetchone()[0]
            self.assertEqual(waiting, n, "请求没有全部排队等锁，并发没造出来")
            out = [j.result(timeout=20) for j in jobs]
            return out if in_order else sorted(out)

    def test_parallel_tests_never_exceed_limit(self):
        """8 个并发的发送测试：正好 3 个成功。"""
        self.assertEqual(self.together([("POST", "/test", None)] * 8), [202] * 3 + [429] * 5)
        self.assertEqual(self.su.execute("SELECT count(*) FROM notify_delivery WHERE channel_id = %s", (self.cid,)).fetchone()[0], 3)

    def test_same_rev_only_one_wins(self):
        """带同一个 rev 的并发写：只成功一个，另一个 409，只记一条审计。"""
        self.assertEqual(self.together([("PATCH", "", {"rev": 1, "name": f"zz 并发 {x}"}) for x in "甲乙"]), [200, 409])
        self.assertEqual(self.su.execute("SELECT rev FROM notify_channel WHERE id = %s", (self.cid,)).fetchone()[0], 2)
        self.assertEqual(self.su.execute("SELECT count(*) FROM audit_log WHERE target_type = 'notify_channel' AND target_id = %s", (str(self.cid),)).fetchone()[0], 1)

    def test_subscriptions_share_channel_rev(self):
        """两个人同时建订阅，或一个改渠道一个建订阅：渠道 rev 只放过一个。"""
        self.assertEqual(self.together([("POST", "/subscriptions", {"rev": 1})] * 2), [201, 409])
        self.assertEqual(self.together([("DELETE", "/subscriptions/%d?rev=2" % self.su.execute("SELECT id FROM notify_subscription WHERE channel_id = %s", (self.cid,)).fetchone(), None),
                                        ("PATCH", "", {"rev": 2, "name": "zz 并发"})]), [200, 409])

    def test_fallback_vs_last_subscription(self):
        """设兜底群和删除 / 调窄唯一的合格订阅撞在一起，两种先后、后到的带旧 rev 或新 rev：最后要么是兜底群且有合格订阅，要么不是兜底群。"""
        full = "SELECT count(*) FROM notify_subscription WHERE channel_id = %s AND enabled AND scope = 'all'"
        station = self.su.execute("SELECT min(id) FROM station").fetchone()[0]
        for how in ("DELETE", "PATCH"):
            for first in ("兜底", "订阅"):
                for late in (1, 2):
                    with self.subTest(how=how, first=first, late_rev=late):
                        self.su.execute("DELETE FROM notify_subscription WHERE channel_id = %s", (self.cid,))
                        self.su.execute("UPDATE notify_channel SET is_fallback = false, rev = 1 WHERE id = %s", (self.cid,))
                        sid = self.su.execute("INSERT INTO notify_subscription (channel_id, scope) VALUES (%s, 'all') RETURNING id", (self.cid,)).fetchone()[0]
                        a, b = (1, late) if first == "兜底" else (late, 1)
                        up = ("PATCH", "", {"rev": a, "is_fallback": True, "confirm": "zz"})
                        cut = (("DELETE", f"/subscriptions/{sid}?rev={b}&confirm=zz", None) if how == "DELETE" else
                               ("PATCH", f"/subscriptions/{sid}", {"rev": b, "confirm": "zz", "scope": "stations", "station_ids": [station]}))
                        got = self.together([up, cut] if first == "兜底" else [cut, up], in_order=True)
                        fallback = self.su.execute("SELECT is_fallback FROM notify_channel WHERE id = %s", (self.cid,)).fetchone()[0]
                        n = self.su.execute(full, (self.cid,)).fetchone()[0]
                        # 后到的：旧 rev 一律 409；新 rev 时，删 / 调窄被兜底群挡住，设兜底群则成功并补建一条
                        self.assertEqual((got, fallback, n), ([200, 409], True, 1) if first == "兜底" else ([200, 409], False, 0) if late == 1 else ([200, 200], True, 1))


if __name__ == "__main__":
    unittest.main()
