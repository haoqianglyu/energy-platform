"""孪生图管理接口（newco/api_admin_twin.py，组态孪生图 PR-4）数据库集成测试：以 newco_api 库账号经真实中间件跑。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_admin_twin_db

没设 TEST_DB_DSN 时跳过（CI 的 python-tests 有临时库）。测试数据一律 zz-twin-p4 前缀，clean() 收拾。
两个站：A（示例代理商名下，3 台空压机 + 计量 c1 的电表）、B（别的代理商名下，1 块电表）。6 个种子账号：平台管理员、
代理商管理员 agent_demo（管 A 不管 B）、租户管理员 demo-admin（演示账号，只读名单）、lab / demo-operator / viewer（另授 A 的
管理员 / 运维员 / 巡查员）。钉住：6 角色 × 11 个接口的权限矩阵；代理商碰别家项目 404；只读账号写 403；draft_rev 冲突 409；
发布 422 带逐项清单；发布 / 回滚 / 撤回后看板布局立即是新内容；rollback_of；每个写接口一行审计；512 KB 上限 413；导入坏 JSON 422。
"""
import json
import os
import unittest
from unittest import mock

DSN = os.environ.get("TEST_DB_DSN")
SEED = "st-demo-01"
ST_A, ST_B = "zz-twin-p4a", "zz-twin-p4b"
OV = "newco.twin.overlay/1"
SIX = (("platform-admin", "platform_admin"), ("agent_demo", "agent_admin"), ("demo-admin", "tenant_admin"),
       ("lab", "site_manager"), ("demo-operator", "operator"), ("viewer", "viewer"))
WRITERS = ("platform-admin", "agent_demo")
ACTIONS = ("twin_layout.draft_save", "twin_layout.draft_discard", "twin_layout.import", "twin_layout.publish",
           "twin_layout.rollback", "twin_layout.withdraw")


def ov(**kw):
    return {"schema": OV, **kw}


def rename(code, name):
    return ov(assets={"patch": {code: {"name": name}}})


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AdminTwinDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth, authz
        cls.psycopg, cls.api, cls.auth, cls.authz = psycopg, api, auth, authz
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.clean()
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        su = cls.su
        tenant, ou = su.execute("SELECT tenant_id, org_unit_id FROM station WHERE code = %s", (SEED,)).fetchone()
        cls.tenant = tenant
        cls.agent = su.execute("SELECT agent_id FROM user_scopes WHERE role = 'agent_admin' AND user_id = "
                               "(SELECT id FROM users WHERE login = 'agent_demo')").fetchone()[0]
        other = su.execute("SELECT id FROM agent WHERE id <> %s ORDER BY id LIMIT 1", (cls.agent,)).fetchone()[0]
        cls.sid = {}
        for code, ag in ((ST_A, cls.agent), (ST_B, other)):
            cls.sid[code] = su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, %s, %s) "
                                       "RETURNING id", (tenant, ou, code, "测试站·" + code, ag)).fetchone()[0]
        a, b = cls.sid[ST_A], cls.sid[ST_B]
        cls.dev = {}
        for d in ("c1", "c2", "c3"):
            cls.dev[d] = su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, device_type, rated) "
                                    "VALUES (%s, %s, %s, %s, 'compressor', 'compressor', '{\"rated_kw\": 11}') RETURNING id",
                                    (tenant, a, f"{ST_A}-{d}", f"{d} 号机")).fetchone()[0]
        for sid, code, meas in ((a, f"{ST_A}-m1", cls.dev["c1"]), (b, f"{ST_B}-m1", None)):
            m = su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, device_type, measures_device_id) "
                           "VALUES (%s, %s, %s, '电表', 'meter', 'power_meter', %s) RETURNING id", (tenant, sid, code, meas)).fetchone()[0]
            su.execute("INSERT INTO point (tenant_id, device_id, key, status, expected_interval_s) VALUES (%s, %s, 'p_total', 'active', 5)",
                       (tenant, m))
        for login, role in (("lab", "site_manager"), ("demo-operator", "operator"), ("viewer", "viewer")):
            su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) SELECT id, %s, %s, %s FROM users WHERE login = %s",
                       (tenant, role, a, login))
        cls.tokens = {}
        for login, _ in SIX:
            t = auth.new_token()
            su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                       "FROM users WHERE login = %s", (auth.token_hash(t), login))
            cls.tokens[login] = t

    @classmethod
    def wipe(cls):
        st = "(SELECT id FROM station WHERE code = ANY(%s))"
        with cls.su.transaction():
            cls.su.execute("SET LOCAL session_replication_role = replica")   # 版本行不可变：只在测试里绕过触发器
            cls.su.execute(f"DELETE FROM twin_layout WHERE station_id IN {st}", ([ST_A, ST_B],))
            cls.su.execute(f"DELETE FROM twin_layout_version WHERE station_id IN {st}", ([ST_A, ST_B],))
            cls.su.execute(f"DELETE FROM audit_log WHERE station_id IN {st}", ([ST_A, ST_B],))

    @classmethod
    def clean(cls):
        codes = [ST_A, ST_B]
        st = "(SELECT id FROM station WHERE code = ANY(%s))"
        cls.wipe()
        cls.su.execute(f"DELETE FROM user_scopes WHERE station_id IN {st}", (codes,))
        cls.su.execute(f"DELETE FROM point WHERE device_id IN (SELECT id FROM device WHERE station_id IN {st})", (codes,))
        cls.su.execute(f"UPDATE device SET measures_device_id = NULL WHERE station_id IN {st}", (codes,))
        cls.su.execute(f"DELETE FROM device WHERE station_id IN {st}", (codes,))
        cls.su.execute("DELETE FROM station WHERE code = ANY(%s)", (codes,))

    @classmethod
    def tearDownClass(cls):
        try:
            cls.clean()
            cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
        finally:
            cls.api.pool = cls._orig_pool
            cls.pool.close()
            cls.su.close()

    def setUp(self):
        self.wipe()
        with self.api._cache_lock:
            self.api._cache.clear()

    # ---------- 小工具 ----------
    def req(self, who, method, path, **kw):
        self.client.cookies.clear()
        return self.client.request(method, path, cookies={self.auth.COOKIE: self.tokens[who]}, **kw)

    def url(self, tail="", st=ST_A):
        return f"/api/admin/projects/{self.sid[st]}/twin{tail}"

    def ok(self, r, code=200):
        self.assertEqual(r.status_code, code, r.text)
        return r.json()

    def rev(self, st=ST_A):
        return self.ok(self.req("platform-admin", "GET", self.url("/draft", st)))["draft_rev"]

    def save(self, content, who="platform-admin", mode="overlay", st=ST_A):
        return self.ok(self.req(who, "PUT", self.url("/draft", st), json={"draft_rev": self.rev(st), "mode": mode, "content": content}))

    def publish(self, content, who="platform-admin", note="", mode="overlay"):
        self.save(content, who, mode)
        return self.ok(self.req(who, "POST", self.url("/publish"), json={"draft_rev": self.rev(), "note": note}), 201)

    def board(self, code=f"{ST_A}-c1"):
        lay = self.ok(self.req("platform-admin", "GET", f"/api/stations/{self.sid[ST_A]}/twin/layout"))
        return lay, next((d for d in lay["devices"] if d.get("device") == code), None)

    def audits(self, action):
        return self.su.execute("SELECT actor_login, detail FROM audit_log WHERE station_id = %s AND action = %s ORDER BY id",
                               (self.sid[ST_A], action)).fetchall()

    def calls(self, st=ST_A, rev=0):
        """11 个接口，请求体都合法（权限判断在请求体校验之后）。"""
        u = lambda t="": self.url(t, st)   # noqa: E731
        return [("GET", u(), None), ("GET", u("/preview?source=auto"), None), ("GET", u("/versions"), None), ("GET", u("/draft"), None),
                ("GET", u("/export?source=auto"), None),
                ("PUT", u("/draft"), {"draft_rev": rev, "mode": "overlay", "content": ov()}),
                ("DELETE", u(f"/draft?draft_rev={rev}"), None),
                ("POST", u("/import"), {"draft_rev": rev, "content": ov(), "check_only": True}),
                ("POST", u("/publish"), {"draft_rev": rev}),
                ("POST", u("/rollback"), {"seq": 1, "confirm": st}),
                ("POST", u("/withdraw"), {"confirm": st})]

    # ---------- 权限 ----------
    def test_matrix_six_roles(self):
        """6 角色 × 11 个接口（A 站）：读都 200；写只有平台 / 代理商过了权限（后面按业务状态 2xx / 409 / 404），其余 403。"""
        for login, role in SIX:
            for method, path, body in self.calls():
                with self.subTest(role=role, method=method, path=path):
                    r = self.req(login, method, path, json=body)
                    if method == "GET":
                        self.assertEqual(r.status_code, 200, r.text)
                    elif login in WRITERS:
                        self.assertNotIn(r.status_code, (401, 403, 422), r.text)
                    else:
                        self.assertEqual(r.status_code, 403, r.text)
                        self.assertEqual(r.json()["code"], "readonly_account" if login == "demo-admin" else "forbidden")
        self.assertEqual(self.su.execute("SELECT count(*) FROM twin_layout_version WHERE station_id = %s", (self.sid[ST_A],)).fetchone()[0], 0)

    def test_tenant_admin_not_readonly_still_cannot_write(self):
        """去掉只读名单后租户管理员仍写不了（拦它的是能力表，不只是演示账号名单）；状态里 can_edit 为假。"""
        with mock.patch.object(self.authz, "READONLY_LOGINS", frozenset()):
            for method, path, body in self.calls()[5:]:
                with self.subTest(path=path, method=method):
                    r = self.req("demo-admin", method, path, json=body)
                    self.assertEqual((r.status_code, r.json()["code"]), (403, "forbidden"), r.text)
            self.assertFalse(self.ok(self.req("demo-admin", "GET", self.url()))["can_edit"])

    def test_readonly_list_blocks_agent_writes(self):
        """只读名单里的账号（演示账号）：能力表里的 rw 降成 ro，写一律 403，读照常、can_edit 为假。"""
        with mock.patch.object(self.authz, "READONLY_LOGINS", frozenset({"agent_demo"})):
            for method, path, body in self.calls():
                with self.subTest(path=path, method=method):
                    r = self.req("agent_demo", method, path, json=body)
                    self.assertEqual(r.status_code, 200 if method == "GET" else 403, r.text)
            self.assertFalse(self.ok(self.req("agent_demo", "GET", self.url()))["can_edit"])
        self.assertTrue(self.ok(self.req("agent_demo", "GET", self.url()))["can_edit"])

    def test_other_projects_out_of_scope(self):
        """代理商碰别家代理商的项目、管理员碰没授权的项目：读写一律 404（同 api_admin_devcfg）；平台管理员照常。不存在的项目 404。"""
        for login in ("agent_demo", "lab"):
            for method, path, body in self.calls(ST_B):
                with self.subTest(who=login, method=method, path=path):
                    r = self.req(login, method, path, json=body)
                    self.assertEqual(r.status_code, 403 if login == "lab" and method != "GET" else 404, r.text)
        self.assertEqual(self.req("platform-admin", "GET", self.url(st=ST_B)).status_code, 200)
        self.assertEqual(self.req("platform-admin", "GET", "/api/admin/projects/999999999/twin").status_code, 404)
        self.assertEqual(self.su.execute("SELECT count(*) FROM twin_layout WHERE station_id = %s", (self.sid[ST_B],)).fetchone()[0], 0)

    def test_mixed_role_agent_only_writes_own_agent_projects(self):
        """混合角色（库里的授权约束现在造不出来，这里直接构造 Principal）：甲站代理商管理员、乙站只是巡查员 → 乙站能读不能写（404），
        can_edit 为假（同 api_admin_devcfg._visible，Codex P1）。"""
        uid = self.su.execute("SELECT id FROM users WHERE login = 'agent_demo'").fetchone()[0]
        user = {"id": uid, "login": "agent_demo", "display_name": "示例代理商管理员", "tenant_id": None}
        P = self.authz.from_rows(user, [("agent_admin", "代理商管理员", None, None, None, None, None, self.agent, "示例代理商", [self.sid[ST_A]]),
                                        ("viewer", "巡查员", self.tenant, "示例集团", None, ST_B, ST_B, None, None, [self.sid[ST_B]])])
        with mock.patch.object(self.authz, "principal", lambda c, request: P):
            self.assertFalse(self.ok(self.req("agent_demo", "GET", self.url(st=ST_B)))["can_edit"])
            for method, path, body in self.calls(ST_B)[5:]:
                with self.subTest(method=method, path=path):
                    self.assertEqual(self.req("agent_demo", method, path, json=body).status_code, 404)
            self.assertTrue(self.ok(self.req("agent_demo", "GET", self.url()))["can_edit"])
            self.save(ov(), who="agent_demo")

    # ---------- 草稿 ----------
    def test_draft_rev_conflict(self):
        r = self.save(rename(f"{ST_A}-c1", "甲改的"), who="agent_demo")
        self.assertEqual(r["draft_rev"], 1)
        r = self.req("platform-admin", "PUT", self.url("/draft"), json={"draft_rev": 0, "mode": "overlay", "content": ov()})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "draft_conflict"))
        d = r.json()["detail"]
        self.assertEqual((d["draft_rev"], d["by"]), (1, "示例代理商管理员"))
        self.assertTrue(d["at"])
        self.assertEqual(self.ok(self.req("platform-admin", "GET", self.url("/draft")))["content"], rename(f"{ST_A}-c1", "甲改的"))
        for method, path, body in (("DELETE", self.url("/draft?draft_rev=0"), None), ("POST", self.url("/publish"), {"draft_rev": 0}),
                                   ("POST", self.url("/import"), {"draft_rev": 0, "content": ov()})):
            self.assertEqual(self.req("platform-admin", method, path, json=body).json()["code"], "draft_conflict", path)
        # 「用我的覆盖」：先 GET 最新 draft_rev 再存
        self.assertEqual(self.save(ov())["draft_rev"], 2)
        self.ok(self.req("platform-admin", "DELETE", self.url("/draft?draft_rev=2")))
        d = self.ok(self.req("platform-admin", "GET", self.url("/draft")))
        self.assertEqual((d["content"], d["draft_rev"]), (None, 3))

    def test_size_limit(self):
        big = ov(title="x" * (512 * 1024))
        for method, path, body in (("PUT", self.url("/draft"), {"draft_rev": 0, "mode": "overlay", "content": big}),
                                   ("POST", self.url("/import"), {"draft_rev": 0, "content": big})):
            r = self.req("platform-admin", method, path, json=body)
            self.assertEqual((r.status_code, r.json()["code"]), (413, "too_large"), path)
        ok = ov(title="x" * (512 * 1024 - 100))   # 紧凑 JSON 刚好在上限内
        self.save(ok)

    def test_mode_must_match(self):
        r = self.req("platform-admin", "PUT", self.url("/draft"), json={"draft_rev": 0, "mode": "full", "content": ov()})
        self.assertEqual((r.status_code, r.json()["code"]), (422, "twin_invalid"))
        self.assertEqual(r.json()["detail"][0]["code"], "mode_mismatch")

    # ---------- 导入 ----------
    def test_import_bad_json_itemized(self):
        r = self.req("platform-admin", "POST", self.url("/import"), content=b'{"draft_rev": 0, "content": {', headers={"Content-Type": "application/json"})
        self.assertEqual((r.status_code, r.json()["code"]), (422, "validation_failed"))
        cases = {"unknown_format": {"foo": 1},
                 "other_station": {"station": "st-demo-02", "version": 1, "devices": []},
                 "point_gone": ov(bindings={f"{ST_A}-c1": {"p_kw": f"{ST_B}-m1:p_total"}}),          # 别站测点
                 "unknown_template": {"schema": "newco.twin.site/2", "assets": [{"id": "x", "template": "no.such"}]}}
        for code, content in cases.items():
            with self.subTest(code=code):
                r = self.req("platform-admin", "POST", self.url("/import"), json={"draft_rev": 0, "content": content})
                self.assertEqual((r.status_code, r.json()["code"]), (422, "twin_invalid"), r.text)
                items = r.json()["detail"]
                self.assertTrue(all({"level", "code", "msg"} <= set(i) for i in items))
                self.assertIn("error", {i["level"] for i in items})
                if code != "unknown_template":
                    self.assertIn(code, {i["code"] for i in items}, items)
        self.assertIsNone(self.ok(self.req("platform-admin", "GET", self.url("/draft")))["content"])
        self.assertEqual(self.audits("twin_layout.import"), [])

    def test_import_check_only_then_save_and_export_roundtrip(self):
        auto = self.ok(self.req("platform-admin", "GET", self.url("/export?source=auto")))
        self.assertEqual(auto["schema"], "newco.twin.site/2")
        r = self.ok(self.req("agent_demo", "POST", self.url("/import"), json={"draft_rev": 0, "content": auto, "check_only": True}))
        self.assertEqual((r["saved"], r["mode"], r["counts"]["error"]), (False, "full", 0))
        self.assertIsNone(self.ok(self.req("platform-admin", "GET", self.url("/draft")))["content"])
        r = self.ok(self.req("agent_demo", "POST", self.url("/import"), json={"draft_rev": 0, "content": auto}))
        self.assertEqual((r["saved"], r["draft_rev"]), (True, 1))
        d = self.ok(self.req("platform-admin", "GET", self.url("/draft")))
        self.assertEqual((d["mode"], d["content"]), ("full", auto))
        e = self.req("platform-admin", "GET", self.url("/export?source=draft"))
        self.assertEqual(e.json(), auto)
        self.assertIn("attachment", e.headers["content-disposition"])
        self.assertEqual([a[0] for a in self.audits("twin_layout.import")], ["agent_demo"])

    # ---------- 发布 ----------
    def test_publish_422_itemized_and_nothing_written(self):
        self.save(ov(bindings={f"{ST_A}-c2": {"p_kw": f"{ST_B}-m1:p_total"}}))
        prev = self.ok(self.req("platform-admin", "GET", self.url("/preview?source=draft")))
        self.assertEqual(prev["counts"]["error"], 1)
        r = self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": 1})
        self.assertEqual((r.status_code, r.json()["code"]), (422, "twin_invalid"), r.text)
        self.assertEqual([(i["level"], i["code"]) for i in r.json()["detail"] if i["level"] == "error"], [("error", "point_gone")])
        self.save({"schema": "newco.twin.site/2", "assets": [{"id": "x", "template": "no.such"}]}, mode="full")
        r = self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": 2})
        self.assertEqual(r.status_code, 422)
        self.assertTrue([i for i in r.json()["detail"] if i["level"] == "error"])
        self.assertEqual(self.su.execute("SELECT count(*) FROM twin_layout_version WHERE station_id = %s", (self.sid[ST_A],)).fetchone()[0], 0)
        self.assertEqual(self.audits("twin_layout.publish"), [])
        r = self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": 2})
        self.ok(self.req("platform-admin", "DELETE", self.url("/draft?draft_rev=2")))
        r = self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": 3})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "state_changed"))

    def test_publish_rollback_withdraw_board_immediate(self):
        """发布后看板布局立即是新版本（缓存已清）；回滚生成新版本、rollback_of 正确；撤回回到自动 / 默认图。"""
        c1 = f"{ST_A}-c1"
        _, d = self.board()
        self.assertEqual(d["name"], "c1 号机")                            # 先把旧布局放进缓存
        v1 = self.publish(rename(c1, "一号"), who="agent_demo")
        self.assertEqual((v1["seq"], v1["current"], v1["rollback_of_seq"], v1["note"]), (1, True, None, "改属性 1 台"))
        self.assertEqual(self.board()[1]["name"], "一号")
        v2 = self.publish(rename(c1, "二号"), note="现场改名")
        self.assertEqual((v2["seq"], v2["note"], v2["summary"]), (2, "现场改名", "改属性 1 台"))
        self.assertEqual(self.board()[1]["name"], "二号")
        st = self.ok(self.req("platform-admin", "GET", self.url()))
        self.assertEqual((st["source"], st["published"]["seq"], st["draft"]), ("db", 2, None))
        r = self.req("platform-admin", "POST", self.url("/rollback"), json={"seq": 1, "confirm": "wrong"})
        self.assertEqual((r.status_code, r.json()["code"]), (400, "confirm_required"))
        r = self.req("platform-admin", "POST", self.url("/rollback"), json={"seq": 2, "confirm": ST_A})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "state_changed"))
        self.assertEqual(self.req("platform-admin", "POST", self.url("/rollback"), json={"seq": 9, "confirm": ST_A}).status_code, 404)
        self.save(rename(c1, "草稿里的"))                                 # 回滚不动草稿
        v3 = self.ok(self.req("agent_demo", "POST", self.url("/rollback"), json={"seq": 1, "confirm": ST_A}), 201)
        self.assertEqual((v3["seq"], v3["rollback_of_seq"], v3["note"]), (3, 1, "回滚到第 1 版"))
        row = self.su.execute("SELECT v.rollback_of, v.content, t.published_id, t.draft FROM twin_layout t JOIN twin_layout_version v "
                              "ON v.id = t.published_id WHERE t.station_id = %s", (self.sid[ST_A],)).fetchone()
        self.assertEqual((row[0], row[1], row[2]), (v1["id"], rename(c1, "一号"), v3["id"]))
        self.assertEqual(row[3], rename(c1, "草稿里的"))
        self.assertEqual(self.board()[1]["name"], "一号")
        items = self.ok(self.req("platform-admin", "GET", self.url("/versions")))["items"]
        self.assertEqual([(i["seq"], i["current"]) for i in items], [(3, True), (2, False), (1, False)])
        r = self.req("platform-admin", "POST", self.url("/withdraw"), json={"confirm": "x"})
        self.assertEqual(r.status_code, 400)
        w = self.ok(self.req("platform-admin", "POST", self.url("/withdraw"), json={"confirm": ST_A}))
        self.assertIn(w["source"], ("auto", "default"))
        self.assertEqual(self.board()[1]["name"], "c1 号机")
        self.assertEqual(self.req("platform-admin", "POST", self.url("/withdraw"), json={"confirm": ST_A}).status_code, 409)
        self.assertIsNone(self.ok(self.req("platform-admin", "GET", self.url()))["published"])
        v4 = self.ok(self.req("platform-admin", "POST", self.url("/rollback"), json={"seq": 2, "confirm": ST_A}), 201)   # 撤回后重新发布
        self.assertEqual((v4["seq"], v4["rollback_of_seq"]), (4, 2))
        self.assertEqual(self.board()[1]["name"], "二号")

    def test_every_write_audited(self):
        c1 = f"{ST_A}-c1"
        self.save(ov())
        self.ok(self.req("agent_demo", "DELETE", self.url(f"/draft?draft_rev={self.rev()}")))
        self.ok(self.req("agent_demo", "POST", self.url("/import"), json={"draft_rev": self.rev(), "content": rename(c1, "导入的")}))
        self.ok(self.req("agent_demo", "POST", self.url("/publish"), json={"draft_rev": self.rev()}), 201)
        self.publish(rename(c1, "再改"))
        self.ok(self.req("platform-admin", "POST", self.url("/rollback"), json={"seq": 1, "confirm": ST_A}), 201)
        self.ok(self.req("platform-admin", "POST", self.url("/withdraw"), json={"confirm": ST_A}))
        for a in ACTIONS:
            with self.subTest(action=a):
                self.assertTrue(self.audits(a), a)
        self.assertEqual(self.audits("twin_layout.publish")[0][0], "agent_demo")
        detail = self.audits("twin_layout.rollback")[0][1]
        self.assertEqual((detail["seq"], detail["rollback_of_seq"]), (3, 1))
        n = self.su.execute("SELECT count(*) FROM audit_log WHERE station_id = %s AND action LIKE 'twin_layout.%%'", (self.sid[ST_A],)).fetchone()[0]
        self.assertEqual(n, 8)   # 存草稿 ×2、丢弃、导入、发布 ×2、回滚、撤回
        # 被拒的写操作不记
        self.req("lab", "PUT", self.url("/draft"), json={"draft_rev": 0, "mode": "overlay", "content": ov()})
        self.assertEqual(self.su.execute("SELECT count(*) FROM audit_log WHERE station_id = %s AND action LIKE 'twin_layout.%%'",
                                         (self.sid[ST_A],)).fetchone()[0], n)

    def test_all_nodes_3d_only_publishes(self):
        """PR-3 Codex 第 2 轮建议 1：改动层把所有节点都改成 view: "3d" 不再退回自动图；冷站式底图（带坐标）上也不报错。"""
        auto = self.ok(self.req("platform-admin", "GET", self.url("/export?source=auto")))
        content = ov(assets={"patch": {a["id"]: {"view": "3d"} for a in auto["assets"]}}, views={"2d": {"nodes": {f"{ST_A}-c1": [100, 100]}}})
        self.publish(content)
        lay, _ = self.board()
        self.assertIsNone(lay["layout_warning"])
        self.assertEqual(self.ok(self.req("platform-admin", "GET", self.url()))["source"], "db")

    def test_status_preview_devices_and_new_device(self):
        """状态 / 预览的设备上图数；改动层摆过坐标后新加的设备记 new_device、算未摆放；隐藏的算隐藏。"""
        c1, c2 = f"{ST_A}-c1", f"{ST_A}-c2"
        st = self.ok(self.req("viewer", "GET", self.url()))
        self.assertEqual((st["source"], st["published"], st["draft"], st["draft_rev"], st["can_edit"]), (st["source"], None, None, 0, False))
        self.assertIn(st["source"], ("auto", "default"))
        self.publish(ov(assets={"hide": [c2]}, views={"2d": {"nodes": {c1: [200, 200]}}}))
        new = self.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, device_type, rated) VALUES (%s, %s, %s, '四号机', "
                              "'compressor', 'compressor', '{}') RETURNING id", (self.tenant, self.sid[ST_A], f"{ST_A}-c4")).fetchone()[0]
        try:
            st = self.ok(self.req("viewer", "GET", self.url()))
            self.assertEqual(st["devices"]["hidden"], 1)
            self.assertGreaterEqual(st["devices"]["unplaced"], 1)
            p = self.ok(self.req("viewer", "GET", self.url("/preview?source=published")))
            nd = [i for i in p["issues"] if i["code"] == "new_device"]
            self.assertIn((f"{ST_A}-c4", "四号机"), {(i["device"], i["name"]) for i in nd})
            self.assertEqual(p["used"], "pick")
            # 草稿：状态里问题数按草稿算，改动数和当前发布比
            self.save(ov(assets={"hide": [c2]}, views={"2d": {"nodes": {c1: [400, 200]}}}))
            st = self.ok(self.req("platform-admin", "GET", self.url()))
            self.assertEqual((st["issues"]["of"], st["draft"]["changes"], st["draft"]["summary"], st["draft"]["base_seq"]),
                             ("draft", 1, "移动 1 台", 1))
            self.assertEqual(self.ok(self.req("platform-admin", "GET", self.url("/preview?seq=1")))["source"], "version")
            self.assertEqual(self.req("platform-admin", "GET", self.url("/preview?seq=7")).status_code, 404)
        finally:
            self.su.execute("DELETE FROM device WHERE id = %s", (new,))

    def test_customer_sees_platform_publisher_masked(self):
        self.publish(ov(), who="platform-admin")
        self.publish(rename(f"{ST_A}-c1", "x"), who="agent_demo")
        by = lambda who: [i["created_by"] for i in self.ok(self.req(who, "GET", self.url("/versions")))["items"]]   # noqa: E731
        self.assertEqual(by("viewer"), ["示例代理商管理员", "刻度云平台运维"])
        self.assertEqual(by("agent_demo")[0], "示例代理商管理员")
        self.assertNotEqual(by("platform-admin")[1], "刻度云平台运维")

    def test_customer_sees_draft_editor_masked(self):
        """自审必须修 1：草稿的「谁改的」按客户侧遮挡平台账号（状态、草稿接口；发布 / 丢弃后 draft_by 是操作人，同样遮）。"""
        self.save(rename(f"{ST_A}-c1", "x"), who="platform-admin")
        pa = self.ok(self.req("platform-admin", "GET", self.url("/draft")))["by"]
        self.assertNotEqual(pa, "刻度云平台运维")
        self.assertEqual(self.ok(self.req("viewer", "GET", self.url()))["draft"]["by"], "刻度云平台运维")
        self.assertEqual(self.ok(self.req("viewer", "GET", self.url("/draft")))["by"], "刻度云平台运维")
        self.assertEqual(self.ok(self.req("agent_demo", "GET", self.url("/draft")))["by"], pa)   # 本代理商项目上的代理商看原名
        self.ok(self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": self.rev()}), 201)
        self.assertEqual(self.ok(self.req("viewer", "GET", self.url("/draft")))["by"], "刻度云平台运维")
        self.save(ov(), who="agent_demo")
        self.assertEqual(self.ok(self.req("viewer", "GET", self.url("/draft")))["by"], "示例代理商管理员")

    def test_board_warning_unchanged_for_overlay_orphan(self):
        """自审建议 1：已发布的改动层只有孤儿项时，看板 layout_warning 仍为 None（改动层合并问题只给管理接口）；预览里有 info。"""
        self.publish(ov(assets={"hide": ["no-such-node"]}))
        self.assertIsNone(self.board()[0]["layout_warning"])
        p = self.ok(self.req("platform-admin", "GET", self.url("/preview?source=published")))
        self.assertIn(("info", "overlay_orphan"), {(i["level"], i["code"]) for i in p["issues"]})

    def test_jsonb_bigger_than_text_is_413(self):
        """自审建议 2：紧凑 JSON 文本没超、库里 jsonb 存储超了 512 KB（库 CHECK）→ 413，不是 500。"""
        content = ov(views={"2d": {"notes": [{"at": [1, 1], "text": ""}] * 12000}})
        self.assertLess(len(json.dumps(content, separators=(",", ":")).encode()), 512 * 1024)
        self.assertGreater(self.su.execute("SELECT pg_column_size(%s::jsonb)", (json.dumps(content),)).fetchone()[0], 512 * 1024)
        for method, path, body in (("PUT", self.url("/draft"), {"draft_rev": 0, "mode": "overlay", "content": content}),
                                   ("POST", self.url("/import"), {"draft_rev": 0, "content": content})):
            r = self.req("platform-admin", method, path, json=body)
            self.assertEqual((r.status_code, r.json()["code"]), (413, "too_large"), path)

    def test_foreign_device_full_and_added_node_binding_422(self):
        """自审建议 4：整份 schema 2 / 旧格式里挂别站设备、改动层新加的节点绑别站测点 → 导入 / 发布 422（device_gone / point_gone error）。"""
        auto = self.ok(self.req("platform-admin", "GET", self.url("/export?source=auto")))
        auto["assets"].append({"id": "zz", "template": "generic.card", "device": f"{ST_B}-m1"})
        legacy = {"version": 1, "devices": [{"id": "c1", "type": "compressor", "device": f"{ST_A}-c1"},
                                            {"id": "x", "type": "compressor", "device": f"{ST_B}-m1"}], "links": []}
        added = ov(assets={"add": [{"id": "m-x", "template": "generic.card", "name": "x"}]}, bindings={"m-x": {"run": f"{ST_B}-m1:p_total"}})
        for name, content, code in (("schema2", auto, "device_gone"), ("legacy", legacy, "device_gone"), ("added", added, "point_gone")):
            with self.subTest(name=name):
                r = self.req("platform-admin", "POST", self.url("/import"), json={"draft_rev": self.rev(), "content": content})
                self.assertEqual(r.status_code, 422, r.text)
                self.assertIn(("error", code), {(i["level"], i["code"]) for i in r.json()["detail"]})
                self.save(content, mode="overlay" if name == "added" else "full")
                r = self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": self.rev()})
                self.assertEqual(r.status_code, 422, r.text)
                self.assertIn(("error", code), {(i["level"], i["code"]) for i in r.json()["detail"]})
        self.assertEqual(self.su.execute("SELECT count(*) FROM twin_layout_version WHERE station_id = %s", (self.sid[ST_A],)).fetchone()[0], 0)

    def test_drafts_never_reach_board(self):
        """草稿 / 导入不影响看板：只有发布才变。"""
        self.save(rename(f"{ST_A}-c1", "草稿名"))
        self.assertEqual(self.board()[1]["name"], "c1 号机")
        self.assertEqual(json.dumps(self.board()[0]).count("草稿名"), 0)


if __name__ == "__main__":
    unittest.main()
