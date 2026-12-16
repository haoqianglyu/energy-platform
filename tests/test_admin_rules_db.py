"""自动化 A 期 R4a：规则接口（newco/api_admin_rules.py，开关 AUTOMATION_RULES，默认关）。
越权矩阵按（方法，路径）× 6 角色 + 演示账号 + ai-agent + ai-chat + 别的服务商；草稿并发、删除、同名、审计、只读角色看不到草稿。
接口以 newco_api 的库权限跑。要 TEST_DB_DSN；除并发用例外都在 force_rollback 的事务里。"""
import json
import os
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import yaml

from newco import api
from newco import api_admin_rules as R
from newco import rule_data
from newco import rule_schema as S
from newco.diag_task import lock_alarm_eval

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
WRITERS, READERS = ("platform", "A"), ("tenant", "manager", "operator", "viewer", "demo-admin", "ai-agent")


class StaticTest(unittest.TestCase):
    def test_off_by_default(self):
        env = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"]["api"]["environment"]
        self.assertEqual(env["AUTOMATION_RULES"], "${AUTOMATION_RULES:-0}")

    def test_openapi_names_do_not_clash(self):
        """模型不能和别的模块重名：重名时两边在接口文档里都会改成带模块前缀的长名，照名字引用的前端测试和调用方就断了。"""
        self.assertEqual([k for k in api.app.openapi()["components"]["schemas"] if k.startswith("newco__api_admin_rule")], [])

    def test_jsonb_limits(self):
        for bad in ({"a": "x\u0000"}, {"a": "\ud800"}, {"a": float("nan")}):
            with self.subTest(ascii(bad)), self.assertRaises(R.ApiError) as cm:
                R._jsonb(bad)
            self.assertEqual(cm.exception.status_code, 422)
        with self.assertRaises(R.ApiError) as cm:
            R._jsonb({"a": "中" * 22000})
        self.assertEqual(cm.exception.status_code, 413)
        R._jsonb({"a": "\\u0000 是字面的反斜杠"})


def seen(q, rid) -> dict:
    """发布要带的「上次读到的状态和版本」，取库里现在的。q（sql，参数……）→ 一行。"""
    r = q("SELECT r.status, v.seq FROM auto_rule r LEFT JOIN auto_rule_version v ON v.id = r.published_id WHERE r.id = %s", rid) or ("draft", None)
    return {"seen_status": r[0], "seen_seq": r[1]}


class RulesApiBase(unittest.TestCase):
    """建两个服务商、两个站、各种角色和一台有读数的设备；R4b 的用例也用。"""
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
        for p in (mock.patch.object(api, "pool", _OnePool(self.su)), mock.patch.dict(os.environ, {"AUTOMATION_RULES": "1"})):
            p.start()
            self.addCleanup(p.stop)
        self.tok, self.uid = {}, {}
        self.audit0 = self.q("SELECT coalesce(max(id), 0) FROM audit_log")[0]
        self.A, self.B = (self.q("INSERT INTO agent (code, name) VALUES (%s, %s) RETURNING id", f"zz-ru-{uuid.uuid4().hex[:6]}", f"zz服务商{x}")[0] for x in "甲乙")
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
            uid = self.q("INSERT INTO users (login, display_name, password_hash, tenant_id) VALUES (%s, %s, 'x', %s) RETURNING id",
                         f"zz-ru-{who}-{uuid.uuid4().hex[:6]}", f"zz {who}", kw.get("tenant_id"))[0]
            cols = {"user_id": uid, "role": role, **kw}
            self.su.execute(f"INSERT INTO user_scopes ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})", tuple(cols.values()))
            self.session(who, uid)
        self.su.execute("UPDATE users SET status = 'active' WHERE login IN ('demo-admin', 'ai-agent', 'ai-chat')")
        for login in ("demo-admin", "ai-agent", "ai-chat"):
            self.session(login, self.q("SELECT id FROM users WHERE login = %s", login)[0])
        self.su.execute("INSERT INTO user_scopes (user_id, role, tenant_id, station_id) VALUES (%s, 'viewer', %s, %s)", (self.uid["ai-agent"], self.t1, self.s1))   # 种子里它只管实验台
        # 一台有读数的在用设备
        self.dev = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind) SELECT tenant_id, id, 'zz-pt', 'zz 压力变送器', 'sensor' FROM station WHERE id = %s RETURNING id", self.s1)[0]
        for key, unit in (("p_outlet", "MPa"), ("x_zz", "")):
            self.su.execute("INSERT INTO point (tenant_id, device_id, key, unit) SELECT tenant_id, id, %s, %s FROM device WHERE id = %s", (key, unit, self.dev))

    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def session(self, who, uid):
        self.uid[who], self.tok[who] = uid, self.auth.new_token()
        self.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')", (self.auth.token_hash(self.tok[who]), uid))

    def req(self, who, method, path, body=None, want=None, sid=None, **kw):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app, raise_server_exceptions=False)
        cl.cookies.set(self.auth.COOKIE, self.tok[who])
        if body is not None:
            kw["json"] = body
            if path.endswith(("/publish", "/rollback")) and body.keys() & {"draft_rev", "seq"} and "seen_status" not in body:   # 没写看到的状态：就当看到的是最新的
                kw["json"] = {**seen(self.q, path.split("/")[-2]), **body}
        r = cl.request(method, path if path.startswith("/api") else f"/api/admin/projects/{sid or self.s1}/automation{path}", **kw)
        if want:
            self.assertEqual(r.status_code, want, f"{who} {method} {path}: {r.text}")
        return r

    def content(self, **kw):
        return {"schema": S.SCHEMA, "trigger": {"type": "threshold", "targets": [self.dev], "key": "p_outlet", "op": "<", "value": 0.6, **kw},
                "hold": {"for_s": 300}, "actions": [{"type": "alarm", "severity": "critical"}]}

    def create(self, name="zz 规则", content=None, who="platform", want=201):
        return self.req(who, "POST", "/rules", {"name": name, "content": content}, want).json()

    def publish(self, rid, keep_draft=False):
        """发布接口在 R4b：这里直接写库。"""
        vid = self.q("INSERT INTO auto_rule_version (rule_id, station_id, seq, content, sentence) SELECT id, station_id, 1, %s, 'zz' FROM auto_rule WHERE id = %s RETURNING id",
                     json.dumps(self.content()), rid)[0]
        self.su.execute("UPDATE auto_rule SET status = 'enabled', published_id = %s, draft = CASE WHEN %s THEN draft END WHERE id = %s", (vid, keep_draft, rid))
        return vid

    def audits(self):
        return [r[0] for r in self.su.execute("SELECT action FROM audit_log WHERE id > %s AND action LIKE 'automation.%%' ORDER BY id", (self.audit0,))]


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class RulesApiTest(RulesApiBase):
    def test_list_says_whether_rules_are_judged(self):
        """判定线程的心跳：没有过、刚刚有、过了一分钟。看得到列表的人都看得到。"""
        self.su.execute("DELETE FROM auto_heartbeat")
        for age, want in ((None, False), (50, True), (61, False)):
            if age is not None:
                self.su.execute("INSERT INTO auto_heartbeat (thread, at) VALUES ('rules', now() - make_interval(secs => %s)) ON CONFLICT (thread) DO UPDATE SET at = excluded.at", (age,))
            for who in ("A", "viewer"):
                got = self.req(who, "GET", "/rules", want=200).json()
                self.assertEqual((got["judging"], got["judged_at"] is not None), (want, age is not None), (who, age))

    # ---------- 权限 ----------
    def test_permission_matrix(self):
        rid = self.create()["id"]
        self.publish(rid)
        calls = {("GET", "/rules"): None, ("GET", "/rules/{rid}"): None, ("GET", "/library"): None, ("POST", "/rules"): {"name": "zz 新"},
                 ("PATCH", "/rules/{rid}"): {"name": "zz 改"}, ("PUT", "/rules/{rid}/draft"): {"draft_rev": 1, "content": {}},
                 ("DELETE", "/rules/{rid}/draft"): None, ("DELETE", "/rules/{rid}"): None}
        have = {(m, r.path.split("/automation", 1)[1]) for r in R.router.routes for m in r.methods}
        self.assertEqual(have, set(calls))   # 新接口要进这张表
        for (m, path), body in calls.items():
            p, kw = path.replace("{rid}", str(rid)), {"params": {"draft_rev": 99}} if m == "DELETE" else {}
            read = m == "GET" and path != "/library"
            for who in READERS:
                with self.subTest(who=who, m=m, path=path):
                    self.req(who, m, p, body, 200 if read else 403, **kw)
            self.req("B", m, p, body, 404, **kw)                  # 别的服务商：当作不存在
            self.req("ai-chat", m, p, body, 403, **kw)            # 全站只读账号进不了管理平台
            for who in WRITERS:                                    # 本服务商：能写；拿别的站 → 404
                self.assertNotIn(self.req(who, m, p, body, **kw).status_code, (401, 403, 404, 500), (who, m, path))
                self.su.execute("UPDATE auto_rule SET draft_rev = 1 WHERE id = %s", (rid,))
                self.su.execute("DELETE FROM auto_rule WHERE name = 'zz 新'")
            self.req("A", m, p, body, 404, sid=self.s2, **kw)
            if "{rid}" in path:                                    # 规则不在路径上的那个站
                self.req("platform", m, p, body, 404, sid=self.s2, **kw)
        self.assertEqual(self.q("SELECT status FROM auto_rule WHERE id = %s", rid)[0], "enabled")

    def test_switch_off(self):
        with mock.patch.dict(os.environ, {"AUTOMATION_RULES": "0"}):
            for r in R.router.routes:
                for m in r.methods:
                    p = r.path.replace("{station_id}", str(self.s1)).replace("{rid}", "1")
                    self.assertEqual(self.req("platform", m, p, {"name": "zz"} if m == "POST" else None, 404).json()["code"], "feature_disabled", (m, p))
            off = {who: self.req(who, "GET", "/api/admin/me", want=200).json() for who in (*WRITERS, *READERS)}
            self.req("platform", "GET", "/api/admin/audit?category=automation", want=400)
        for who, was in off.items():   # 开着时只多这两个键，别的一字不差
            me = self.req(who, "GET", "/api/admin/me", want=200).json()
            self.assertEqual((me["caps"].pop("automation")["access"], me["features"].pop("automation")), ("rw" if who in WRITERS else "ro", True))
            self.assertEqual(me, was)
        me = self.req("viewer", "GET", "/api/admin/me", want=200).json()
        self.assertEqual((me["features"]["automation"], me["caps"]["automation"]["access"]), (True, "ro"))
        self.create()
        self.assertTrue(self.req("platform", "GET", "/api/admin/audit?category=automation", want=200).json()["items"])

    def test_readers_never_see_drafts(self):
        mark = "zz-secret-draft"
        rid, only = self.create()["id"], self.create(mark)["id"]
        self.publish(rid)
        rev = self.req("A", "GET", f"/rules/{rid}").json()["draft"]["rev"]
        self.req("A", "PUT", f"/rules/{rid}/draft", {"draft_rev": rev, "content": {"schema": S.SCHEMA, "note": mark}}, 200)
        self.assertTrue(self.req("A", "GET", f"/rules/{rid}", want=200).json()["has_draft"])
        for who in READERS:
            page, one = self.req(who, "GET", "/rules", want=200), self.req(who, "GET", f"/rules/{rid}", want=200)
            self.assertEqual(([r["id"] for r in page.json()["items"]], page.json()["counts"], page.json()["can_edit"]),
                             ([rid], {"draft": 0, "enabled": 1, "disabled": 0}, False))
            self.assertEqual((one.json()["draft"], one.json()["has_draft"], one.json()["can_edit"]), (None, False, False))
            self.assertNotIn(mark, page.text + one.text)
            self.req(who, "GET", f"/rules/{only}", want=404)
            self.assertEqual(self.req(who, "GET", "/rules?status=draft", want=200).json()["total"], 0)
        # 草稿填得完整、和现行版本不一样：级别和一句人话仍是现行版本的（能改规则的人看列表也是）
        new = self.content(value=0.123) | {"actions": [{"type": "alarm", "severity": "info"}]}
        self.assertEqual(self.req("A", "PUT", f"/rules/{rid}/draft", {"draft_rev": rev + 1, "content": new}, 200).json()["issues"], [])
        for who in (*READERS, "A"):
            row, one = self.req(who, "GET", "/rules?status=enabled", want=200).json()["items"][0], self.req(who, "GET", f"/rules/{rid}", want=200).json()
            for r in (row, one):
                self.assertEqual(r["severity"], "critical", who)
                self.assertIn("低于 0.6 MPa", r["sentence"])
            self.assertIn("0.6", "".join(p[0] for p in one["parts"]))
            if who != "A":
                self.assertNotIn("0.123", json.dumps([row, one]))

    def test_no_account_mixes_writer_and_customer_roles(self):
        """「在甲站能写、在乙站只能读」的混合账号库里建不出来（user_scopes_owner_chk）：两个方向都试。哪天放开了，这里会红，要补混合范围的用例。"""
        from psycopg import errors
        for who, role, cols in (("A", "viewer", {"tenant_id": self.t2, "station_id": self.s2}), ("viewer", "agent_admin", {"agent_id": self.A}), ("tenant", "platform_admin", {})):
            row = {"user_id": self.uid[who], "role": role, **cols}
            with self.subTest(who=who, role=role), self.assertRaises(errors.CheckViolation), self.su.transaction():
                self.su.execute(f"INSERT INTO user_scopes ({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))})", tuple(row.values()))

    def test_audit_does_not_leak_drafts(self):
        """操作日志的列表、条数、导出：客户侧和别的服务商看不到规则的任何记录。"""
        mark = "zz-audit-draft"
        rid = self.create(mark)["id"]
        self.req("A", "PUT", f"/rules/{rid}/draft", {"draft_rev": 1, "content": self.content()}, 200)
        since = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for who in (*READERS, "B"):
            for path in ("/api/admin/audit?category=automation&with_total=1", "/api/admin/audit?with_total=1", f"/api/admin/audit/export?category=automation&since={since}"):
                r = self.req(who, "GET", path)
                self.assertIn(r.status_code, (200, 403), (who, path, r.text))
                self.assertNotIn(mark, r.text, (who, path))
                self.assertNotIn("automation.", r.text, (who, path))
                if r.status_code == 200 and "category" in path and "total" in path:
                    self.assertEqual(r.json()["total"], 0, who)
        for who in WRITERS:
            self.assertIn(mark, self.req(who, "GET", "/api/admin/audit?category=automation", want=200).text)
            self.assertIn(mark, self.req(who, "GET", f"/api/admin/audit/export?category=automation&since={since}", want=200).text)

    def test_customer_sees_platform_label(self):
        rid = self.create()["id"]
        self.publish(rid)
        self.su.execute("SELECT auto_rule_disable(%s, %s, %s, '检修')", (self.s1, rid, self.uid["platform"]))
        self.assertEqual(self.req("tenant", "GET", f"/rules/{rid}", want=200).json()["disabled_by"], R.PLATFORM_ACTOR_LABEL)
        self.assertEqual(self.req("A", "GET", f"/rules/{rid}", want=200).json()["disabled_by"], "zz platform")

    # ---------- 草稿 ----------
    def test_create_and_read(self):
        r = self.create("  zz 出口压力偏低 ", self.content(), "A")
        self.assertEqual((r["name"], r["status"], r["severity"], r["seq"], r["content"], r["draft"]["rev"], r["draft"]["issues"], r["draft"]["by"]),
                         ("zz 出口压力偏低", "draft", "critical", None, None, 1, [], "zz A"))
        self.assertTrue(r["sentence"].endswith("出口压力低于 0.6 MPa，连续 5 分钟"), r["sentence"])
        self.assertEqual("".join(p[0] for p in r["draft"]["sentence"]), r["sentence"] + "，就产生一条严重级告警。")
        empty = self.create("zz 空的")
        self.assertEqual((empty["severity"], empty["sentence"], empty["draft"]["sentence"]), (None, None, None))
        self.assertIn("trigger.type", [i["path"] for i in empty["draft"]["issues"]])
        page = self.req("A", "GET", "/rules?page_size=1", want=200).json()
        self.assertEqual((page["total"], page["items"][0]["id"], page["counts"]["draft"]), (2, empty["id"], 2))
        self.assertEqual(self.audits(), ["automation.rule_create"] * 2)

    def test_names(self):
        self.create("zz 一")
        self.assertEqual(self.create("zz 一", want=409)["code"], "already_exists")
        two = self.create("zz 二")["id"]
        self.assertEqual(self.req("A", "PATCH", f"/rules/{two}", {"name": "zz 一"}, 409).json()["code"], "already_exists")
        self.assertEqual(self.req("A", "PATCH", f"/rules/{two}", {"name": "zz 三"}, 200).json()["name"], "zz 三")
        self.req("A", "PATCH", f"/rules/{two}", {"name": "zz 三"}, 200)   # 没变：不记审计
        for bad in ("", "  ", "x" * 61, "a\nb"):
            self.req("A", "PATCH", f"/rules/{two}", {"name": bad}, 422)
        self.assertEqual(self.audits(), ["automation.rule_create"] * 2 + ["automation.rule_rename"])

    def test_draft_conflict(self):
        rid = self.create()["id"]
        path = f"/rules/{rid}/draft"
        self.assertEqual(self.req("A", "PUT", path, {"draft_rev": 1, "content": self.content()}, 200).json()["rev"], 2)
        bad = self.req("platform", "PUT", path, {"draft_rev": 1, "content": {}}, 409).json()
        self.assertEqual((bad["code"], bad["detail"]["draft_rev"], bad["detail"]["by"]), ("draft_conflict", 2, "zz A"))
        self.req("A", "PUT", path, {"draft_rev": 2, "content": self.content(value=0.5)}, 200)
        self.assertEqual(self.q("SELECT draft -> 'trigger' ->> 'value', draft_rev FROM auto_rule WHERE id = %s", rid), ("0.5", 3))
        self.assertEqual(self.audits(), ["automation.rule_create", "automation.rule_draft_save"])   # 同一个人接着改只记一条
        self.req("platform", "PUT", path, {"draft_rev": 3, "content": {}}, 200)                     # 没填完也能存
        self.assertEqual(self.audits()[-1], "automation.rule_draft_save")
        self.req("A", "PUT", path, {"draft_rev": 4, "content": {"a": "x" * 70000}}, 413)
        self.req("A", "PUT", path, {"draft_rev": 4, "content": {"a": "\u0000"}}, 422)
        self.assertEqual(self.q("SELECT draft_rev FROM auto_rule WHERE id = %s", rid)[0], 4)

    def test_draft_audit_window(self):
        """窗口按上次记审计的时间算，不按上次保存：一直在改的也每 10 分钟有一条。"""
        for logged, want in (("11 minutes", 1), ("9 minutes", 0)):
            with self.subTest(logged=logged):
                rid = self.create("zz " + logged)["id"]
                self.su.execute("UPDATE auto_rule SET draft = '{}', draft_by = %s, draft_at = now() - interval '1 minute' WHERE id = %s", (self.uid["A"], rid))
                self.su.execute("INSERT INTO audit_log (at, actor_id, action, target_type, target_id, station_id) VALUES (now() - %s::interval, %s, 'automation.rule_draft_save', 'auto_rule', %s, %s)",
                                (logged, self.uid["A"], str(rid), self.s1))
                n = len(self.audits())
                for rev in (1, 2):   # 记过一条以后，窗口内接着存不再记
                    self.req("A", "PUT", f"/rules/{rid}/draft", {"draft_rev": rev, "content": self.content()}, 200)
                self.assertEqual(len(self.audits()) - n, want)

    def test_any_json_is_4xx_not_500(self):
        """原始 HTTP 请求体：NUL、孤立代理字符、极大数、超深嵌套、超限；新建、存草稿、改名都不 500、不留半截数据。"""
        rid = self.create()["id"]
        deep = '{"a":' * 5000 + "1" + "}" * 5000
        deep_list = '{"a":' + "[" * 100000 + "]" * 100000 + "}"
        head = {"content-type": "application/json"}
        nest = [f(n) for n in (R.MAX_DEPTH, 260, 300, 1000, 3000) for f in (lambda n: '{"a":' * (n + 1) + "1" + "}" * (n + 1), lambda n: '{"a":' + "[" * n + "]" * n + "}")]
        for raw in (*nest, '{"a":"\\u0000"}', '{"a":"\\ud800"}', '{"\\ud800":1}', '{"a":NaN}', '{"a":1e999}', deep, deep_list, '{"a":"' + "x" * 70000 + '"}', '{"a":1' + "0" * 5000 + "}"):
            for m, p, body in (("POST", "/rules", '{"name":"zz 新","content":%s}' % raw), ("PUT", f"/rules/{rid}/draft", '{"draft_rev":1,"content":%s}' % raw)):
                with self.subTest(raw[:40], m=m):
                    self.assertIn(self.req("A", m, p, content=body, headers=head).status_code, (400, 413, 422))
        for name in ('"\\ud800"', '"a\\u0000"', "1", "null", "{}"):
            for m, p in (("POST", "/rules"), ("PATCH", f"/rules/{rid}")):
                with self.subTest(name, m=m):
                    self.assertIn(self.req("A", m, p, content='{"name":%s}' % name, headers=head).status_code, (400, 422))
        self.assertEqual(self.q("SELECT count(*), max(draft_rev), max(name) FROM auto_rule WHERE station_id = %s", self.s1), (1, 1, "zz 规则"))
        edge = 1
        for _ in range(R.MAX_DEPTH - 1):
            edge = [edge]
        for ok in ({"a": edge}, {"a": 10**400}, {"a": [[[]]] * 100}, {"trigger": {"type": "threshold", "value": -10**400}}):   # 存得下的怪内容：存，问题清单照回
            rev = self.q("SELECT draft_rev FROM auto_rule WHERE id = %s", rid)[0]
            self.assertTrue(self.req("A", "PUT", f"/rules/{rid}/draft", content=json.dumps({"draft_rev": rev, "content": ok}), headers=head, want=200).json()["issues"])
            self.req("A", "GET", f"/rules/{rid}", want=200)   # 存进去的都读得出来

    def test_discard_goes_back_to_published(self):
        rid = self.create()["id"]
        self.assertEqual(self.req("A", "DELETE", f"/rules/{rid}/draft?draft_rev=1", want=409).json()["code"], "conflict")   # 没发布过
        vid = self.publish(rid)
        self.assertEqual(self.req("A", "PUT", f"/rules/{rid}/draft", {"draft_rev": 1, "content": {}}, 200).json()["base_seq"], 1)
        self.assertEqual(self.q("SELECT draft_base_id FROM auto_rule WHERE id = %s", rid)[0], vid)
        self.assertEqual(self.req("A", "DELETE", f"/rules/{rid}/draft?draft_rev=1", want=409).json()["code"], "draft_conflict")
        r = self.req("A", "DELETE", f"/rules/{rid}/draft?draft_rev=2", want=200).json()
        self.assertEqual((r["has_draft"], r["draft"]["content"], r["draft"]["rev"], r["seq"]), (False, None, 3, 1))
        self.req("A", "DELETE", f"/rules/{rid}/draft?draft_rev=3", want=200)   # 已经没有：什么都不做
        self.assertEqual(self.audits(), ["automation.rule_create", "automation.rule_draft_save", "automation.rule_draft_discard"])

    def test_delete_only_never_published(self):
        rid = self.create("zz 删", self.content())["id"]
        self.req("A", "DELETE", f"/rules/{rid}", want=422)                  # 要带 draft_rev
        self.assertEqual(self.req("A", "DELETE", f"/rules/{rid}?draft_rev=0", want=409).json()["code"], "draft_conflict")
        self.req("A", "DELETE", f"/rules/{rid}?draft_rev=1", want=200)
        self.assertIsNone(self.q("SELECT 1 FROM auto_rule WHERE id = %s", rid))
        act, name, says = self.q("SELECT action, detail ->> 'name', detail ->> 'sentence' FROM audit_log WHERE id > %s ORDER BY id DESC LIMIT 1", self.audit0)
        self.assertEqual((act, name), ("automation.rule_delete", "zz 删"))
        self.assertIn("出口压力低于 0.6 MPa", says)
        again = self.create("zz 删")["id"]                                   # 名字可以再用
        self.publish(again)
        for sql in ("SELECT 1", "SELECT auto_rule_disable(%s, %s, %s, 'zz')"):   # 启用中、停用后都删不掉
            self.su.execute(sql, (self.s1, again, self.uid["A"]) if "%s" in sql else None)
            self.assertEqual(self.req("A", "DELETE", f"/rules/{again}?draft_rev=1", want=409).json()["code"], "conflict")

    # ---------- 列表、下拉 ----------
    def test_stats_and_open_alarms(self):
        rid = self.create()["id"]
        vid = self.publish(rid)
        for ago in ("1 day", "6 days", "8 days"):
            self.su.execute("INSERT INTO auto_rule_run (rule_id, version_id, station_id, kind, at) VALUES (%s, %s, %s, 'fired', now() - %s::interval)", (rid, vid, self.s1, ago))
        self.su.execute("INSERT INTO auto_rule_run (rule_id, version_id, station_id, kind) VALUES (%s, %s, %s, 'cleared')", (rid, vid, self.s1))
        for subject, rule in (("zz-1", f"ur_{rid}"), ("zz-2", f"ur_{rid}"), ("zz-1", f"ur_{rid}0")):
            self.su.execute("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at) VALUES (%s, %s, %s, %s, 'warning', 'zz', now())",
                            (self.t1, self.s1, rule, subject))
        r = self.req("viewer", "GET", f"/rules/{rid}", want=200).json()
        self.assertEqual((r["fired_7d"], r["open_alarms"], r["seq"], r["parts"][-2]), (2, 2, 1, ["严重级告警", "critical"]))
        row = self.req("viewer", "GET", "/rules?status=enabled", want=200).json()["items"][0]
        self.assertEqual((row["fired_7d"], row["last_fired_at"], row["severity"]), (2, r["last_fired_at"], "critical"))

    def test_library(self):
        devs = {d["id"]: d for d in self.req("A", "GET", "/library", want=200).json()["devices"]}
        self.assertEqual([p["key"] for p in devs[self.dev]["points"]], ["p_outlet"])   # 自定义点不能做规则
        self.assertEqual(devs[self.dev]["states"], ["offline"])
        self.su.execute("UPDATE point SET status = 'pending' WHERE device_id = %s", (self.dev,))
        self.assertNotIn(self.dev, {d["id"] for d in self.req("A", "GET", "/library", want=200).json()["devices"]})

    def test_library_range_and_meter(self):
        """量程：设备自己改过的优先；没有运行信号的设备，有量它的电表和额定功率才判断得出运行。"""
        self.su.execute("UPDATE device SET overrides = %s WHERE id = %s", (json.dumps({"points": {"p_outlet": {"range": [0, 1.6]}}}), self.dev))
        comp = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, rated) VALUES (%s, %s, 'zz-c', 'zz 空压机', 'compressor', '{}') RETURNING id", self.t1, self.s1)[0]
        meter = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, measures_device_id) VALUES (%s, %s, 'zz-m', 'zz 电表', 'meter', %s) RETURNING id", self.t1, self.s1, comp)[0]
        self.su.execute("INSERT INTO point (tenant_id, device_id, key, unit) VALUES (%s, %s, 'p_total', 'kW')", (self.t1, meter))

        def lib():
            return {d["id"]: d for d in self.req("A", "GET", "/library", want=200).json()["devices"]}
        self.assertEqual(lib()[self.dev]["points"][0]["range"], [0, 1.6])
        self.assertNotIn(comp, lib())
        self.su.execute("UPDATE device SET rated = '{\"rated_kw\": 37}' WHERE id = %s", (comp,))
        self.assertEqual((lib()[comp]["states"], lib()[comp]["points"]), (["running", "stopped"], []))
        r = self.create("zz 超量程", self.content(value=2))
        self.assertEqual([(i["code"], i["path"]) for i in r["draft"]["issues"]], [("out_of_range", "trigger.value")])
        # 只认在用的、已接入的电表
        for sql, back in (("UPDATE device SET status = 'retired' WHERE id = %s", "UPDATE device SET status = 'active' WHERE id = %s"),
                          ("UPDATE device SET kind = 'sensor' WHERE id = %s", "UPDATE device SET kind = 'meter' WHERE id = %s"),
                          ("UPDATE point SET status = 'pending' WHERE device_id = %s", "UPDATE point SET status = 'active' WHERE device_id = %s")):
            with self.subTest(sql):
                self.su.execute(sql, (meter,))
                self.assertNotIn(comp, lib())
                self.su.execute(back, (meter,))
                self.assertIn(comp, lib())

    def test_site_data(self):
        """rule_data 的口径：已移出的设备不算；量程先用设备改过的、再用点表的；自己有运行信号的不靠电表；上报周期照测点。"""
        def site():
            return rule_data.load_site(self.su, self.s1)
        with self.su.transaction():   # 造一份点表（只为量程，外键链不走）
            self.su.execute("SET LOCAL session_replication_role = replica")
            prof = self.q("INSERT INTO model_profile (model_id, variant_id, version, transport, content) VALUES (-1, -1, 1, 'modbus', %s) RETURNING id",
                          json.dumps({"points": [{"key": "t_zz", "range": [5, 6]}, {"key": "p_outlet", "range": [0, 1.0]}]}))[0]
            self.su.execute("UPDATE device SET profile_id = %s WHERE id = %s", (prof, self.dev))
            self.su.execute("SET LOCAL session_replication_role = origin")
        self.su.execute("UPDATE point SET expected_interval_s = 900 WHERE device_id = %s AND key = 'p_outlet'", (self.dev,))
        p = site().devices[self.dev].points["p_outlet"]
        self.assertEqual((p.range, p.iv, p.unit), ((0, 1.0), 900, "MPa"))
        self.assertEqual([i["code"] for i in self.create("zz 慢", self.content() | {"trigger": {"type": "data_gap", "targets": [self.dev], "gap_s": 600}})["draft"]["issues"]], ["gap_too_short"])
        self.su.execute("UPDATE device SET overrides = %s WHERE id = %s", (json.dumps({"points": {"p_outlet": {"range": [0, 1.6]}}}), self.dev))
        self.assertEqual(site().devices[self.dev].points["p_outlet"].range, (0, 1.6))
        chiller = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, rated) VALUES (%s, %s, 'zz-ch', 'zz 冷机', 'compressor', '{\"rated_kw\": 90}') RETURNING id", self.t1, self.s1)[0]
        meter = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, measures_device_id) VALUES (%s, %s, 'zz-cm', 'zz 冷机电表', 'meter', %s) RETURNING id", self.t1, self.s1, chiller)[0]
        for d, k in ((chiller, "run"), (chiller, "fault"), (meter, "p_total")):
            self.su.execute("INSERT INTO point (tenant_id, device_id, key) VALUES (%s, %s, %s)", (self.t1, d, k))
        s = site()
        self.assertTrue(s.devices[chiller].runs)
        self.assertNotIn(chiller, s.meters)
        self.su.execute("DELETE FROM point WHERE device_id = %s AND key = 'run'", (chiller,))
        self.assertEqual(site().meters[chiller], (meter, 90.0))
        rid = self.create("zz 移出")["id"]
        self.su.execute("UPDATE device SET status = 'retired' WHERE id = %s", (self.dev,))
        self.assertNotIn(self.dev, site().devices)
        self.assertNotIn(self.dev, {d["id"] for d in self.req("A", "GET", "/library", want=200).json()["devices"]})
        got = self.req("A", "PUT", f"/rules/{rid}/draft", {"draft_rev": 1, "content": self.content()}, 200).json()["issues"]
        self.assertIn(("device_gone", "trigger.targets"), [(i["code"], i["path"]) for i in got])

    def test_calendar_years(self):
        """12 月起连明年的节假日一起查。"""
        self.su.execute("DELETE FROM cn_calendar")
        self.su.execute("INSERT INTO cn_calendar (day, kind) VALUES ('2031-10-01', 'holiday'), ('2033-01-01', 'holiday')")
        site = rule_data.load_site(self.su, self.s1)
        for at, years, have in ((datetime(2031, 11, 30), (2031,), {2031}), (datetime(2031, 12, 1), (2031, 2032), {2031}), (datetime(2032, 12, 1), (2032, 2033), {2033})):
            ctx = rule_data.context(self.su, site, at)
            self.assertEqual((tuple(ctx.years), ctx.calendar_years), (years, have))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ConcurrentBase(unittest.TestCase):
    """真连接、真提交：先占住规则行（或站锁 7202），等请求都排上队再一起放开。"""
    def setUp(self):
        import psycopg

        from newco import auth
        self.su = su = psycopg.connect(DSN, autocommit=True)
        self.addCleanup(su.close)
        self.tok = auth.new_token()
        self.sid, tenant = su.execute("SELECT id, tenant_id FROM station WHERE code = 'st-demo-01'").fetchone()
        self.uid = uid = su.execute("INSERT INTO users (login, display_name, password_hash) VALUES (%s, 'zz', 'x') RETURNING id", ("zz-ru-" + uuid.uuid4().hex[:8],)).fetchone()[0]
        su.execute("INSERT INTO user_scopes (user_id, role) VALUES (%s, 'platform_admin')", (uid,))
        su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')", (auth.token_hash(self.tok), uid))
        self.tenant, self.rids = tenant, []
        self.rid = self.add_rule()

        def clean():
            with su.transaction():
                su.execute("SET LOCAL session_replication_role = replica")   # 版本只增不改、和规则互相引用：清测试数据时绕过
                for t, k in (("auto_rule_state", "rule_id"), ("auto_rule_run", "rule_id"), ("auto_rule_version", "rule_id"), ("auto_rule", "id")):
                    su.execute(f"DELETE FROM {t} WHERE {k} = ANY(%s)", (self.rids,))
            su.execute("DELETE FROM auth_session WHERE user_id = %s", (uid,))
            su.execute("DELETE FROM user_scopes WHERE user_id = %s", (uid,))
            su.execute("UPDATE users SET status = 'disabled' WHERE id = %s", (uid,))   # 审计只追加、引用着账号，删不掉
        self.addCleanup(clean)

    def add_rule(self, draft="{}"):
        rid = self.su.execute("INSERT INTO auto_rule (tenant_id, station_id, name, draft, draft_rev) VALUES (%s, %s, %s, %s, 1) RETURNING id",
                              (self.tenant, self.sid, "zz " + uuid.uuid4().hex[:8], draft)).fetchone()[0]
        self.rids.append(rid)
        return rid

    def publish(self):
        with self.su.transaction():
            vid = self.su.execute("INSERT INTO auto_rule_version (rule_id, station_id, seq, content, sentence) VALUES (%s, %s, 1, '{}', 'zz') RETURNING id", (self.rid, self.sid)).fetchone()[0]
            self.su.execute("UPDATE auto_rule SET status = 'enabled', published_id = %s, draft_base_id = %s WHERE id = %s", (vid, vid, self.rid))

    def together(self, calls, station=False, in_turn=False):
        """calls：（方法，路径，请求体[，规则 id]）或 'disable'（停用函数）。station = 占站锁，不占规则行。in_turn = 一个排上队了再发下一个，按 calls 的先后拿锁。返回各自的状态码（停用成功 = 200）。"""
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import auth
        n, app = len(calls), "zz-ru-" + uuid.uuid4().hex[:8]

        def one(call):
            if call == "disable":
                with pool.connection() as c:
                    c.execute("SELECT auto_rule_disable(%s, %s, %s, 'zz')", (self.sid, self.rid, self.uid))
                return 200
            cl = TestClient(api.app)
            cl.cookies.set(auth.COOKIE, self.tok)
            return cl.request(call[0], f"/api/admin/projects/{self.sid}/automation/rules/{call[3] if len(call) > 3 else self.rid}{call[1]}", json=call[2]).status_code
        with ConnectionPool(DSN, min_size=n, max_size=n, kwargs={"autocommit": True, "application_name": app}, configure=lambda c: c.execute("SET ROLE newco_api") and None) as pool, \
                mock.patch.object(api, "pool", pool), mock.patch.dict(os.environ, {"AUTOMATION_RULES": "1"}), ThreadPoolExecutor(n) as ex:
            with psycopg.connect(DSN) as hold:
                if station:
                    lock_alarm_eval(hold, self.sid)
                else:
                    hold.execute("SELECT 1 FROM auto_rule WHERE id = %s FOR UPDATE", (self.rid,))
                jobs, end, waiting = [], time.monotonic() + 20, 0
                for k, x in enumerate(calls, 1):
                    jobs.append(ex.submit(one, x))
                    while waiting < k and (in_turn or k == n) and time.monotonic() < end:
                        time.sleep(0.05)
                        waiting = self.su.execute("SELECT count(*) FROM pg_stat_activity WHERE application_name = %s AND wait_event_type = 'Lock'", (app,)).fetchone()[0]
            self.assertEqual(waiting, n, "请求没有全部排队等锁，并发没造出来")
            return [j.result(timeout=20) for j in jobs]   # 死锁会在这里变成 500 或抛错

    def row(self, cols):
        return self.su.execute(f"SELECT {cols} FROM auto_rule WHERE id = %s", (self.rid,)).fetchone()


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ConcurrentTest(ConcurrentBase):
    def test_same_rev_only_one_save_wins(self):
        got = self.together([("PUT", "/draft", {"draft_rev": 1, "content": {"who": i}}) for i in range(4)])
        self.assertEqual(sorted(got), [200, 409, 409, 409])
        self.assertEqual(self.row("draft, draft_rev"), ({"who": got.index(200)}, 2))
        self.assertEqual(self.su.execute("SELECT count(*) FROM audit_log WHERE target_type = 'auto_rule' AND target_id = %s", (str(self.rid),)).fetchone()[0], 1)

    def test_save_against_delete(self):
        save, gone = self.together([("PUT", "/draft", {"draft_rev": 1, "content": {"a": 1}}), ("DELETE", "?draft_rev=1", None)])
        self.assertIn((save, gone, self.row("draft_rev")), ((200, 409, (2,)), (404, 200, None)))

    def test_save_and_discard_against_disable(self):
        """停用先拿站锁 7202 再锁规则行，存 / 丢草稿只锁规则行：不死锁，各自的结果都在。"""
        self.publish()
        save, drop, off = self.together([("PUT", "/draft", {"draft_rev": 1, "content": {"a": 1}}), ("DELETE", "/draft?draft_rev=1", None), "disable"])
        self.assertEqual((sorted((save, drop)), off), ([200, 409], 200))
        self.assertEqual(self.row("status, draft_rev, draft, draft_base_id IS NULL"), ("disabled", 2, {"a": 1} if save == 200 else None, save != 200))


if __name__ == "__main__":
    unittest.main()
