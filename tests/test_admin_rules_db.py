"""自动化 A 期 R4a：规则接口（newco/api_admin_rules.py，开关 AUTOMATION_RULES，默认关）。
越权矩阵按（方法，路径）× 6 角色 + 演示账号 + ai-agent + ai-chat + 别的服务商；草稿并发、删除、同名、审计、只读角色看不到草稿。
接口以 newco_api 的库权限跑。要 TEST_DB_DSN；都在 force_rollback 的事务里。"""
import json
import os
import unittest
import uuid
from pathlib import Path
from unittest import mock

import yaml

from newco import api
from newco import api_admin_rules as R
from newco import rule_schema as S

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
WRITERS, READERS = ("platform", "A"), ("tenant", "manager", "operator", "viewer", "demo-admin", "ai-agent")


class StaticTest(unittest.TestCase):
    def test_off_by_default(self):
        env = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"]["api"]["environment"]
        self.assertEqual(env["AUTOMATION_RULES"], "${AUTOMATION_RULES:-0}")

    def test_jsonb_limits(self):
        for bad in ({"a": "x\u0000"}, {"a": "\ud800"}, {"a": float("nan")}):
            with self.subTest(ascii(bad)), self.assertRaises(R.ApiError) as cm:
                R._jsonb(bad)
            self.assertEqual(cm.exception.status_code, 422)
        with self.assertRaises(R.ApiError) as cm:
            R._jsonb({"a": "中" * 22000})
        self.assertEqual(cm.exception.status_code, 413)
        R._jsonb({"a": "\\u0000 是字面的反斜杠"})


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class RulesApiTest(unittest.TestCase):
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
            for m, p in (("GET", "/rules"), ("POST", "/rules"), ("GET", "/library")):
                self.assertEqual(self.req("platform", m, p, {"name": "zz"} if m == "POST" else None, 404).json()["code"], "feature_disabled")
            me = self.req("platform", "GET", "/api/admin/me", want=200).json()
            self.assertNotIn("automation", me["caps"])
            self.assertNotIn("automation", me["features"])
            self.req("platform", "GET", "/api/admin/audit?category=automation", want=400)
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


if __name__ == "__main__":
    unittest.main()
