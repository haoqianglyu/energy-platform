"""P1-17 贴牌：库和接口的端到端（迁移 99zp、谁看到谁的牌子、越权、只有平台能开通、图片上传 / 缓存头、审计）。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_brand_db

库用例要 TEST_DB_DSN（CI 的 python-tests 有临时库），没设时跳过。自己建租户、两家代理商、直营项目和各角色账号，用完删掉；
接口走 newco_api 账号的连接池（同时验证 99zp 的授权够用、不多给）。不碰种子里的示例代理商。
"""
import os
import re
import unittest
import uuid

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from tests.test_brand import MIGRATION, b64, make_png, rollback_sql

DSN = os.environ.get("TEST_DB_DSN")
SEED_CUSTOMERS = ("demo-admin", "east", "demo-operator", "viewer", "ai-agent")   # 种子里的客户侧账号（含只读演示账号、AI 巡检账号）


def _strip_tx(sql: str) -> str:
    return re.sub(r"^\s*(BEGIN|COMMIT);\s*$", "", sql, flags=re.M)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class BrandDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool

        from newco import auth
        cls.auth = auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=4, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.tokens, cls.users = {}, []
        cls.tag = tag = uuid.uuid4().hex[:6]
        cls.tenant = f"zz-br-{tag}"
        cls.addClassCleanup(cls._finish)
        q = lambda sql, *a: cls.su.execute(sql, a).fetchone()   # noqa: E731
        cls.q = staticmethod(q)
        q("INSERT INTO tenant (id, name) VALUES (%s, 'zz 贴牌测试租户') RETURNING id", cls.tenant)
        ou = q("INSERT INTO org_unit (tenant_id, name, kind) VALUES (%s, 'zz 贴牌厂', 'site') RETURNING id", cls.tenant)[0]
        cls.agA = q("INSERT INTO agent (code, name) VALUES (%s, '测试代理甲') RETURNING id", f"zz-br-a-{tag}")[0]
        cls.agB = q("INSERT INTO agent (code, name) VALUES (%s, '测试代理乙') RETURNING id", f"zz-br-b-{tag}")[0]
        cls.direct = q("SELECT id FROM agent WHERE is_direct")[0]

        def station(code, agent):
            return q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                     cls.tenant, ou, f"zz-br-{code}-{tag}", f"zz 贴牌 {code}", agent)[0]
        cls.sA, cls.sB, cls.sD = station("a", cls.agA), station("b", cls.agB), station("d", cls.direct)

        def user(key, grants):
            login = f"zz-br-{key}-{tag}"
            tenant = None if all(r == "agent_admin" for r, _ in grants) else cls.tenant
            uid = q("INSERT INTO users (tenant_id, login, display_name) VALUES (%s, %s, %s) RETURNING id", tenant, login, login)[0]
            cls.users.append(uid)
            for role, target in grants:
                if role == "agent_admin":
                    q("INSERT INTO user_scopes (user_id, role, agent_id) VALUES (%s, 'agent_admin', %s) RETURNING id", uid, target)
                else:
                    q("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) VALUES (%s, %s, %s, %s) RETURNING id",
                      uid, cls.tenant, role, target)
            cls.login(key, login)
        user("admA", [("agent_admin", cls.agA)])
        user("admB", [("agent_admin", cls.agB)])
        user("tadm", [("tenant_admin", None)])          # 整个租户：甲、乙、直营三个项目都看得到
        user("sm", [("site_manager", cls.sA)])
        user("op", [("operator", cls.sA)])
        user("vwA", [("viewer", cls.sA)])
        user("vwB", [("viewer", cls.sB)])
        user("vwD", [("viewer", cls.sD)])
        user("mix", [("viewer", cls.sA), ("viewer", cls.sB)])   # 跨两家代理商
        for login in ("platform-admin", *SEED_CUSTOMERS):
            cls.login(login, login)
        cls.customers = ("tadm", "sm", "op", "vwA", "vwB", "vwD", "mix", *SEED_CUSTOMERS)
        cls.agent_codes = {cls.agA: f"zz-br-a-{tag}", cls.agB: f"zz-br-b-{tag}"}

    @classmethod
    def login(cls, key, login):
        tok = cls.auth.new_token()
        cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                       "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (cls.auth.token_hash(tok), login))
        cls.tokens[key] = tok

    @classmethod
    def _finish(cls):
        try:
            if not hasattr(cls, "sD"):   # setUpClass 中途失败：只清已建的
                cls.su.execute("DELETE FROM org_unit WHERE tenant_id = %s", (cls.tenant,))
                cls.su.execute("DELETE FROM tenant WHERE id = %s", (cls.tenant,))
                cls.su.execute("DELETE FROM agent WHERE code LIKE %s", (f"zz-br-%-{cls.tag}",))
                return
            cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
            cls.su.execute("DELETE FROM agent_brand WHERE agent_id IN (%s, %s, %s)", (cls.agA, cls.agB, cls.direct))
            cls.su.execute("DELETE FROM user_scopes WHERE user_id = ANY(%s)", (cls.users,))
            cls.su.execute("DELETE FROM users WHERE id = ANY(%s)", (cls.users,))
            cls.su.execute("DELETE FROM station WHERE tenant_id = %s", (cls.tenant,))
            cls.su.execute("DELETE FROM org_unit WHERE tenant_id = %s", (cls.tenant,))
            cls.su.execute("DELETE FROM tenant WHERE id = %s", (cls.tenant,))
            cls.su.execute("DELETE FROM agent WHERE id IN (%s, %s)", (cls.agA, cls.agB))
        finally:
            api.pool = cls._orig
            cls.pool.close()
            cls.su.close()

    def setUp(self):
        self.su.execute("DELETE FROM agent_brand WHERE agent_id IN (%s, %s)", (self.agA, self.agB))
        self.su.execute("UPDATE agent SET status = 'active' WHERE id IN (%s, %s)", (self.agA, self.agB))
        self.audit0 = self.q("SELECT coalesce(max(id), 0) FROM audit_log")[0]   # 审计只追加：每个用例只看自己写的

    # ---------- 工具 ----------
    def req(self, who, method, path, **kw):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        if who:
            cl.cookies.set(self.auth.COOKIE, self.tokens[who])
        return cl.request(method, path, **kw)

    def ok(self, r, status=200):
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def enable(self, agent, name="甲方节能", **more):
        return self.ok(self.req("platform-admin", "PATCH", f"/api/admin/agents/{agent}/brand",
                                json={"brand_name": name, "enabled": True, **more}))

    def brand(self, who, station=None):
        return self.ok(self.req(who, "GET", "/api/brand", params={"station_id": station} if station else None))

    def row(self, agent):
        return self.su.execute("SELECT enabled, brand_name, tagline, support_phone, show_powered_by, md5(logo_light), md5(icon) "
                               "FROM agent_brand WHERE agent_id = %s", (agent,)).fetchone()

    def audits(self, agent, prefix="brand."):
        return self.su.execute("SELECT action, detail, actor_login FROM audit_log WHERE target_type = 'agent' AND target_id = %s "
                               "AND action LIKE %s AND id > %s ORDER BY id", (str(agent), prefix + "%", self.audit0)).fetchall()

    def admin_calls(self, agent):
        base = f"/api/admin/agents/{agent}/brand"
        return [("GET", base, None), ("PATCH", base, {"tagline": "改一下"}),
                ("PUT", f"{base}/images/icon", {"png_base64": b64(make_png(64, 64))}),
                ("DELETE", f"{base}/images/icon", None)]

    # ---------- 越权 ----------
    def test_admin_permissions(self):
        """客户侧（含只读演示账号、AI 账号）全部 403、未登录 401；代理商乙读写甲 → 403、不改库；平台改不存在的代理商 404、代理商 403；
        请求体不合法时也先按权限拒（客户侧给坏图 / 超长名称仍是 403）。代理商甲、平台对甲都能读写。"""
        self.enable(self.agA, tagline="原副标题")
        before, n_audit = self.row(self.agA), len(self.audits(self.agA))
        bad = [("PATCH", f"/api/admin/agents/{self.agA}/brand", {"brand_name": "字" * 30}),
               ("PUT", f"/api/admin/agents/{self.agA}/brand/images/logo_light", {"png_base64": b64(b"<svg/>")})]
        for who in self.customers:
            for m, p, b in self.admin_calls(self.agA) + bad:
                with self.subTest(who=who, m=m, p=p):
                    self.assertEqual(self.req(who, m, p, json=b).status_code, 403)
        for m, p, b in self.admin_calls(self.agA):
            with self.subTest(who=None, m=m):
                self.assertEqual(self.req(None, m, p, json=b).status_code, 401)
        for m, p, b in self.admin_calls(self.agA) + bad:
            with self.subTest(who="admB", m=m, p=p):
                r = self.req("admB", m, p, json=b)
                self.assertEqual((r.status_code, r.json()["code"]), (403, "out_of_scope"))
        self.assertEqual(self.row(self.agA), before)
        self.assertEqual(len(self.audits(self.agA)), n_audit)
        missing = 10 ** 9
        for m, p, b in self.admin_calls(missing):
            with self.subTest(missing=m):
                self.assertEqual(self.req("platform-admin", m, p, json=b).status_code, 404)
                self.assertEqual(self.req("admA", m, p, json=b).status_code, 403)
        for who in ("admA", "platform-admin"):
            for m, p, b in self.admin_calls(self.agA):
                with self.subTest(ok=who, m=m):
                    self.assertEqual(self.req(who, m, p, json=b).status_code, 200)

    def test_only_platform_sets_enabled_and_powered_by(self):
        """代理商改 enabled / show_powered_by 的值 → 403，整个请求不生效（连同一起给的名称）；带了但值没变 → 照常保存、不多记日志
        （设置页整表提交，决策 P1-17 第 1 条）。平台开通要先有名称；开通后不能清空名称。"""
        p = f"/api/admin/agents/{self.agA}/brand"
        d = self.ok(self.req("admA", "PATCH", p, json={"brand_name": "甲方节能", "show_powered_by": True, "enabled": False}))
        self.assertEqual((d["brand_name"], d["enabled"], d["show_powered_by"]), ("甲方节能", False, True))   # 还没有行：和缺省值比
        self.assertEqual([a for a, _, _ in self.audits(self.agA)], ["brand.update"])
        self.assertEqual(self.audits(self.agA)[0][1]["after"], {"brand_name": "甲方节能"})
        for body in ({"enabled": True}, {"show_powered_by": False}, {"brand_name": "换个名", "enabled": True},
                     {"brand_name": "换个名", "show_powered_by": False, "enabled": False}):
            with self.subTest(body=body):
                r = self.req("admA", "PATCH", f"/api/admin/agents/{self.agA}/brand", json=body)
                self.assertEqual((r.status_code, r.json()["code"]), (403, "forbidden"))
        self.assertEqual(self.row(self.agA)[:2], (False, "甲方节能"))
        d = self.ok(self.req("admA", "GET", f"/api/admin/agents/{self.agA}/brand"))
        self.assertEqual((d["can_set_enabled"], d["can_set_powered_by"], d["enabled"]), (False, False, False))
        # 平台：没有名称不能开通
        r = self.req("platform-admin", "PATCH", f"/api/admin/agents/{self.agB}/brand", json={"enabled": True})
        self.assertEqual((r.status_code, r.json()["code"]), (422, "brand_invalid"))
        self.assertIsNone(self.row(self.agB))                                   # 整个事务回滚，连空行都没留下
        d = self.ok(self.req("platform-admin", "PATCH", f"/api/admin/agents/{self.agA}/brand",
                             json={"enabled": True, "show_powered_by": False}))
        self.assertEqual((d["enabled"], d["show_powered_by"], d["can_set_enabled"]), (True, False, True))
        for who in ("admA", "platform-admin"):
            r = self.req(who, "PATCH", f"/api/admin/agents/{self.agA}/brand", json={"brand_name": "  "})
            self.assertEqual((r.status_code, r.json()["code"]), (422, "brand_invalid"), who)
        self.assertEqual(self.row(self.agA)[:2], (True, "甲方节能"))
        acts = [a for a, _, _ in self.audits(self.agA)]
        self.assertEqual(acts, ["brand.update", "brand.enable", "brand.update"])   # 名称（代理商）→ 开通 → 关「技术支持」
        # 开通后代理商按 GET 的结果整表回填提交：值都没变的两项忽略，只改副标题
        full = {k: d[k] for k in ("brand_name", "enabled", "show_powered_by")} | {"tagline": "整表提交"}
        self.assertEqual(self.ok(self.req("admA", "PATCH", p, json=full))["tagline"], "整表提交")
        self.assertEqual(self.row(self.agA)[:3], (True, "甲方节能", "整表提交"))
        self.assertEqual([a for a, _, _ in self.audits(self.agA)][3:], ["brand.update"])
        self.assertEqual(self.audits(self.agA)[-1][1]["after"], {"tagline": "整表提交"})
        r = self.req("admA", "PATCH", p, json={**full, "show_powered_by": True, "tagline": "不该写进去"})
        self.assertEqual((r.status_code, r.json()["code"]), (403, "forbidden"))
        self.assertEqual(self.row(self.agA)[2], "整表提交")
        self.ok(self.req("platform-admin", "PATCH", f"/api/admin/agents/{self.agA}/brand", json={"enabled": False}))
        self.assertEqual(self.audits(self.agA)[-1][0], "brand.disable")
        # 直营不能设
        for m, p, b in [*self.admin_calls(self.direct)[1:], ("PATCH", f"/api/admin/agents/{self.direct}/brand", {})]:
            with self.subTest(direct=m, body=b):
                r = self.req("platform-admin", m, p, json=b)
                self.assertEqual((r.status_code, r.json()["code"]), (409, "conflict"))

    def test_validation(self):
        p = f"/api/admin/agents/{self.agA}/brand"
        for body in ({}, {"tagline": ""}, {"brand_name": "  ", "show_powered_by": True}):   # 什么都没改：不建空行、不记日志
            with self.subTest(noop=body):
                self.assertFalse(self.ok(self.req("platform-admin", "PATCH", p, json=body))["configured"])
        self.assertEqual((self.row(self.agA), self.audits(self.agA)), (None, []))
        self.assertEqual(self.ok(self.req("admA", "DELETE", f"{p}/images/icon"))["configured"], False)
        self.assertIsNone(self.row(self.agA))
        for body, code in (({"brand_name": "字" * 21}, "brand_invalid"), ({"tagline": "x" * 41}, "brand_invalid"),
                           ({"support_phone": "abc"}, "brand_invalid"), ({"support_email": "nobody"}, "brand_invalid"),
                           ({"brand_name": "a\tb"}, "brand_invalid"), ({"enabled": None}, "brand_invalid"),
                           ({"unknown": 1}, "validation_failed"), ({"brand_name": 3}, "validation_failed")):
            with self.subTest(body=body):
                r = self.req("admA", "PATCH", p, json=body)
                self.assertEqual(r.json()["code"], code, r.text)
        r = self.req("platform-admin", "PATCH", p, json={"show_powered_by": 1})       # 只认 JSON 布尔
        self.assertEqual((r.status_code, r.json()["code"]), (422, "validation_failed"))
        self.assertIsNone(self.row(self.agA))
        d = self.ok(self.req("admA", "PATCH", p, json={"brand_name": " 甲方 ", "tagline": "副标题", "support_phone": "0510-1234 5678",
                                                        "support_email": "s@example.com", "support_name": "王", "support_hours": "9–18"}))
        self.assertEqual((d["brand_name"], d["support"]["phone"], d["updated_by"]), ("甲方", "0510-1234 5678", f"zz-br-admA-{self.tag}"))
        d = self.ok(self.req("admA", "PATCH", p, json={"tagline": "", "support_email": None}))   # 清空
        self.assertEqual((d["tagline"], d["support"]["email"], d["support"]["phone"]), (None, None, "0510-1234 5678"))
        (_, det, _), = self.audits(self.agA)[-1:]
        self.assertEqual(det["before"], {"tagline": "副标题", "support_email": "s@example.com"})
        self.assertEqual(det["after"], {"tagline": None, "support_email": None})
        n = len(self.audits(self.agA))
        self.ok(self.req("admA", "PATCH", p, json={"tagline": None}))                   # 没变化不记
        self.assertEqual(len(self.audits(self.agA)), n)

    # ---------- 谁看到谁的牌子 ----------
    def test_resolution(self):
        """未开通 → 缺省；开通后甲的客户、甲的管理员看到甲；平台始终缺省；直营缺省；跨两家按 station_id；看不到的项目 403；代理商停用 → 缺省。"""
        for who in ("vwA", "admA", "platform-admin", "vwD", "mix"):
            with self.subTest(off=who):
                b = self.brand(who)
                self.assertEqual((b["source"], b["name"], b["show_powered_by"], b["logo_light_url"]), ("default", "刻度云", False, None))
        self.enable(self.agA, "甲方节能", support_phone="0510-1", tagline="甲副标题")
        for who, station in (("vwA", None), ("sm", None), ("op", None), ("admA", None), ("mix", self.sA), ("tadm", self.sA),
                             ("vwA", str(self.sA)), ("vwA", f"zz-br-a-{self.tag}"), ("admA", self.sA)):
            with self.subTest(on=who, station=station):
                b = self.brand(who, station)
                self.assertEqual((b["source"], b["name"], b["tagline"], b["support"]["phone"], b["show_powered_by"]),
                                 ("agent", "甲方节能", "甲副标题", "0510-1", True))
        for who, station in (("platform-admin", None), ("platform-admin", self.sA), ("vwD", None), ("vwB", None),
                             ("mix", self.sB), ("tadm", self.sD), ("admB", None), ("east", None)):
            with self.subTest(default=who, station=station):
                self.assertEqual(self.brand(who, station)["source"], "default")
        self.enable(self.agB, "乙方能源")
        self.assertEqual(self.brand("mix", self.sB)["name"], "乙方能源")
        self.assertEqual(self.brand("mix", self.sA)["name"], "甲方节能")
        # 不传 station_id：按看板缺省选中的项目（sA 的 id 比 sB 小、都不在 stations.yaml 的顺序里 → sA）
        st = self.ok(self.req("mix", "GET", "/api/stations"))["default_station_id"]
        self.assertEqual(st, self.sA)
        self.assertEqual(self.brand("mix"), self.brand("mix", st))
        self.assertEqual(self.brand("mix")["name"], "甲方节能")
        denied = []
        for who, station in (("vwA", self.sB), ("vwB", self.sA), ("admA", self.sB), ("vwA", 10 ** 9), ("vwA", "zz-no-such-code")):
            with self.subTest(denied=who, station=station):
                r = self.req(who, "GET", "/api/brand", params={"station_id": station})
                self.assertEqual((r.status_code, r.json()["code"]), (403, "out_of_scope"))
                denied.append(r.json())
        self.assertEqual(len({str(x) for x in denied}), 1)                       # 无权和不存在：整个响应体相同
        self.su.execute("UPDATE agent SET status = 'disabled' WHERE id = %s", (self.agA,))
        self.assertEqual(self.brand("vwA")["source"], "default")
        self.su.execute("UPDATE agent SET status = 'active' WHERE id = %s", (self.agA,))
        self.ok(self.req("platform-admin", "PATCH", f"/api/admin/agents/{self.agA}/brand", json={"enabled": False}))
        self.assertEqual(self.brand("vwA")["source"], "default")
        self.assertEqual(self.req(None, "GET", "/api/brand").status_code, 401)
        self.assertEqual(self.req(None, "GET", f"/api/brand/logo/{self.agA}/icon").status_code, 401)

    def test_agent_admin_of_two_follows_dashboard_default(self):
        """同时管两家代理商的管理员，不传 station_id：按看板缺省选中的项目，不按代理商 id 小的那家（决策 P1-17 第 4 条）。
        （库里不允许一个账号既是代理商管理员又是客户侧角色：user_scopes_owner_chk，所以跨两家只能是管两家。）
        造法：新代理商 Y（id 比乙大）接手 sA（id 比 sB 小，是看板缺省），账号管乙和 Y：min(代理商 id) = 乙，看板缺省 = sA = Y。"""
        agY = self.q("INSERT INTO agent (code, name) VALUES (%s, '测试代理戊') RETURNING id", f"zz-br-y-{self.tag}")[0]
        self.su.execute("UPDATE station SET agent_id = %s WHERE id = %s", (agY, self.sA))
        try:
            uid = self.q("INSERT INTO users (login, display_name) VALUES (%s, %s) RETURNING id", f"zz-br-admBY-{self.tag}", "乙戊")[0]
            self.users.append(uid)
            for ag in (self.agB, agY):
                self.q("INSERT INTO user_scopes (user_id, role, agent_id) VALUES (%s, 'agent_admin', %s) RETURNING id", uid, ag)
            self.login("admBY", f"zz-br-admBY-{self.tag}")
            self.enable(self.agB, "乙方能源")
            self.enable(agY, "戊方节能")
            self.assertGreater(agY, self.agB)
            st = self.ok(self.req("admBY", "GET", "/api/stations"))["default_station_id"]
            self.assertEqual(st, self.sA)
            self.assertEqual(self.brand("admBY"), self.brand("admBY", st))
            self.assertEqual(self.brand("admBY")["name"], "戊方节能")
            self.assertEqual(self.brand("admBY", self.sB)["name"], "乙方能源")   # 切到乙的项目照样换牌
        finally:
            self.su.execute("UPDATE station SET agent_id = %s WHERE id = %s", (self.agA, self.sA))
            self.su.execute("DELETE FROM agent_brand WHERE agent_id = %s", (agY,))
            self.su.execute("DELETE FROM user_scopes WHERE agent_id = %s", (agY,))
            self.su.execute("DELETE FROM agent WHERE id = %s", (agY,))

    def test_agent_admin_without_projects_previews_own(self):
        """名下还没有项目的代理商管理员（看不到任何项目）：不传 station_id 时看自己代理商的牌子（预览）。"""
        ag = self.q("INSERT INTO agent (code, name) VALUES (%s, '测试代理丙') RETURNING id", f"zz-br-c-{self.tag}")[0]
        try:
            uid = self.q("INSERT INTO users (login, display_name) VALUES (%s, %s) RETURNING id", f"zz-br-admC-{self.tag}", "丙")[0]
            self.users.append(uid)
            self.q("INSERT INTO user_scopes (user_id, role, agent_id) VALUES (%s, 'agent_admin', %s) RETURNING id", uid, ag)
            self.login("admC", f"zz-br-admC-{self.tag}")
            self.assertEqual(self.brand("admC")["source"], "default")
            self.enable(ag, "丙方")
            self.assertEqual(self.brand("admC")["name"], "丙方")
        finally:
            self.su.execute("DELETE FROM agent_brand WHERE agent_id = %s", (ag,))
            self.su.execute("DELETE FROM user_scopes WHERE agent_id = %s", (ag,))
            self.su.execute("DELETE FROM agent WHERE id = %s", (ag,))

    def test_agent_disable_enable_keeps_brand(self):
        """走真实的停用 / 启用代理商接口：停用时客户看到刻度云、品牌数据不动；重新启用后原样恢复（决策 P1-17 第 2 条）。"""
        self.enable(self.agA, "甲方节能", tagline="甲副标题", support_phone="0510-1")
        self.ok(self.req("admA", "PUT", f"/api/admin/agents/{self.agA}/brand/images/icon", json={"png_base64": b64(make_png(64, 64))}))
        before_brand, before_row = self.brand("vwA"), self.row(self.agA)
        self.assertEqual(before_brand["source"], "agent")
        self.assertIsNotNone(before_brand["icon_url"])
        code = self.agent_codes[self.agA]
        try:
            self.ok(self.req("platform-admin", "POST", f"/api/admin/agents/{self.agA}/disable", json={"confirm": code}))
            b = self.brand("vwA")
            self.assertEqual((b["source"], b["name"], b["icon_url"]), ("default", "刻度云", None))
            self.assertEqual(self.req("vwA", "GET", before_brand["icon_url"]).status_code, 403)   # 图也取不到
            self.assertEqual(self.row(self.agA), before_row)                                      # 品牌数据不清
            self.ok(self.req("platform-admin", "POST", f"/api/admin/agents/{self.agA}/enable", json={"confirm": code}))
            self.assertEqual(self.brand("vwA"), before_brand)                                      # 原样恢复
            self.assertEqual(self.row(self.agA), before_row)
            self.assertEqual(self.req("vwA", "GET", before_brand["icon_url"]).status_code, 200)
        finally:
            self.login("admA", f"zz-br-admA-{self.tag}")   # 停用会清掉该代理商管理员的会话，后面的用例要重新登录

    def test_default_support_from_platform_settings(self):
        old = self.su.execute("SELECT value FROM platform_setting WHERE key = 'support.phone'").fetchone()
        try:
            self.su.execute("INSERT INTO platform_setting (key, value) VALUES ('support.phone', '\"400-000-0000\"') "
                            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value")
            self.assertEqual(self.brand("vwA")["support"]["phone"], "400-000-0000")
        finally:
            if old is None:
                self.su.execute("DELETE FROM platform_setting WHERE key = 'support.phone'")
            else:
                self.su.execute("UPDATE platform_setting SET value = %s WHERE key = 'support.phone'", (old[0],))

    # ---------- 图片 ----------
    def test_images(self):
        """上传 → 摘要 / 地址带版本；取图：Content-Type、nosniff、ETag、带当前版本长期缓存、If-None-Match 304；
        没开通时只有平台和本代理商管理员能看（预览），开通后本代理商名下项目的账号能看，别家 403；坏图 422；删图；审计不含内容。"""
        logo = make_png(480, 120)
        p = f"/api/admin/agents/{self.agA}/brand/images/logo_light"
        d = self.ok(self.req("admA", "PUT", p, json={"png_base64": b64(logo)}))
        img = d["images"]["logo_light"]
        self.assertEqual((img["bytes"], img["width"], img["height"], d["images"]["icon"]), (len(logo), 480, 120, None))
        url = img["url"]
        self.assertRegex(url, rf"^/api/brand/logo/{self.agA}/logo_light\?v=[0-9a-f]{{16}}$")
        for who, status in (("platform-admin", 200), ("admA", 200), ("vwA", 403), ("admB", 403), ("vwB", 403)):
            with self.subTest(off=who):
                self.assertEqual(self.req(who, "GET", url).status_code, status)
        self.enable(self.agA)
        self.assertEqual(self.brand("vwA")["logo_light_url"], url)
        r = self.req("vwA", "GET", url)
        self.assertEqual((r.status_code, r.content, r.headers["content-type"], r.headers["x-content-type-options"]),
                         (200, logo, "image/png", "nosniff"))
        self.assertIn("immutable", r.headers["cache-control"])
        etag = r.headers["etag"]
        r2 = self.req("vwA", "GET", url.split("?")[0])
        self.assertEqual((r2.headers["cache-control"], r2.headers["etag"]), ("private, no-cache", etag))
        r3 = self.req("vwA", "GET", url.split("?")[0], headers={"If-None-Match": f'W/{etag}, "x"'})
        self.assertEqual((r3.status_code, r3.content), (304, b""))
        for who in ("vwB", "admB", "vwD", "east"):
            with self.subTest(on=who):
                self.assertEqual(self.req(who, "GET", url).status_code, 403)
        self.assertEqual(self.req("vwA", "GET", f"/api/brand/logo/{self.agA}/icon").status_code, 404)        # 没传
        self.assertEqual(self.req("vwA", "GET", f"/api/brand/logo/{self.agA}/favicon").status_code, 422)     # 种类白名单
        self.assertEqual(self.req("platform-admin", "GET", f"/api/brand/logo/{10 ** 9}/icon").status_code, 404)
        self.assertEqual(self.req("vwA", "GET", f"/api/brand/logo/{10 ** 9}/icon").status_code, 403)
        # 坏图：不改库
        for kind, data in (("logo_light", b"<svg onload=alert(1)/>"), ("logo_light", logo + b"junk"), ("icon", make_png(64, 32)),
                           ("logo_dark", make_png(2000, 100)), ("icon", make_png(64, 64, pad=300 * 1024))):
            with self.subTest(bad=kind, n=len(data)):
                r = self.req("platform-admin", "PUT", f"/api/admin/agents/{self.agA}/brand/images/{kind}", json={"png_base64": b64(data)})
                self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(self.req("admA", "PUT", p, json={"png_base64": "x" * 400000}).json()["code"], "validation_failed")
        self.assertEqual(self.row(self.agA)[6], None)
        # 同一张再传：不改、不记日志；换一张：地址变
        n = len(self.audits(self.agA, "brand.image"))
        self.ok(self.req("admA", "PUT", p, json={"png_base64": b64(logo)}))
        self.assertEqual(len(self.audits(self.agA, "brand.image")), n)
        logo2 = make_png(480, 121)
        url2 = self.ok(self.req("admA", "PUT", p, json={"png_base64": b64(logo2)}))["images"]["logo_light"]["url"]
        self.assertNotEqual(url2, url)
        self.assertEqual(self.req("vwA", "GET", url2).content, logo2)
        acts = self.audits(self.agA, "brand.image")
        self.assertEqual([a for a, _, _ in acts], ["brand.image_set", "brand.image_set"])
        det = acts[-1][1]
        self.assertEqual((det["kind"], det["bytes"], det["width"], det["height"], det["before"]["bytes"]), ("logo_light", len(logo2), 480, 121, len(logo)))
        self.assertEqual(len(det["sha256"]), 64)
        self.assertLess(len(str(det)), 600)                                           # 只记摘要，不记图片内容
        # 删
        d = self.ok(self.req("admA", "DELETE", p))
        self.assertIsNone(d["images"]["logo_light"])
        self.assertIsNone(self.brand("vwA")["logo_light_url"])
        self.assertEqual(self.req("vwA", "GET", url2).status_code, 404)
        self.ok(self.req("admA", "DELETE", p))                                          # 再删一次：照常返回、不记日志
        self.assertEqual([a for a, _, _ in self.audits(self.agA, "brand.image")][-1:], ["brand.image_delete"])
        self.assertEqual(len(self.audits(self.agA, "brand.image")), 3)

    def test_concurrent_writes_audit_before(self):
        """同一家的两次修改排队：后到的请求在前一个事务提交后才读旧值，审计的 before 是前一个写进去的值（第一次保存、还没有行时也一样）。"""
        import threading
        import time
        out = {}

        def patch(key, body):
            out[key] = self.req("admA", "PATCH", f"/api/admin/agents/{self.agA}/brand", json=body)
        with self.su.transaction():   # 模拟另一个请求：拿着同一把锁、写进第一行，还没提交
            self.su.execute("SELECT pg_advisory_xact_lock(7204, %s)", (self.agA,))
            self.su.execute("INSERT INTO agent_brand (agent_id, tagline) VALUES (%s, '先到的')", (self.agA,))
            t = threading.Thread(target=patch, args=("b", {"tagline": "后到的"}))
            t.start()
            time.sleep(0.5)
            self.assertTrue(t.is_alive())                                              # 在排队
        t.join(10)
        self.assertEqual(out["b"].status_code, 200, out["b"].text)
        (_, det, _), = self.audits(self.agA)
        self.assertEqual((det["before"], det["after"]), ({"tagline": "先到的"}, {"tagline": "后到的"}))

    def test_audit_visibility(self):
        """brand.* 记在代理商甲名下：甲的管理员在操作日志里看得到，乙的看不到；客户侧看不到（内部类）。"""
        self.ok(self.req("admA", "PATCH", f"/api/admin/agents/{self.agA}/brand", json={"tagline": "zz 可见性"}))
        for who, want in (("admA", 1), ("admB", 0), ("vwA", 0), ("platform-admin", 1)):
            with self.subTest(who=who):
                r = self.ok(self.req(who, "GET", "/api/admin/audit", params={"category": "agent", "page_size": 100}))
                hits = [x for x in r["items"] if x["action"] == "brand.update" and x["target_id"] == str(self.agA) and x["id"] > self.audit0]
                self.assertEqual(len(hits), want)

    # ---------- 迁移 ----------
    def test_migration_grants_idempotent_and_rollback(self):
        """newco_api 不能 DELETE、不能写 subdomain；迁移连跑两遍不报错；反向 SQL 删表和台账行，再正迁回来。"""
        import psycopg.errors as E
        self.enable(self.agA)
        with self.pool.connection() as c:
            for sql in ("DELETE FROM agent_brand WHERE agent_id = %s", "UPDATE agent_brand SET subdomain = 'x' WHERE agent_id = %s",
                        "UPDATE agent_brand SET agent_id = agent_id WHERE agent_id = %s"):
                with self.subTest(sql=sql), self.assertRaises(E.InsufficientPrivilege):
                    c.execute(sql, (self.agA,))
        with self.assertRaises(E.CheckViolation):
            self.su.execute("UPDATE agent_brand SET logo_light = decode(repeat('00', 262145), 'hex') WHERE agent_id = %s", (self.agA,))
        with self.assertRaises(E.CheckViolation):
            self.su.execute("UPDATE agent_brand SET brand_name = '' WHERE agent_id = %s", (self.agA,))
        self.su.execute(MIGRATION.read_text(encoding="utf-8"))   # 原样再跑两遍（含 BEGIN / COMMIT）
        self.su.execute(MIGRATION.read_text(encoding="utf-8"))
        self.assertEqual(self.row(self.agA)[:2], (True, "甲方节能"))
        with self.su.transaction(force_rollback=True):
            self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL, "
                            "applied_at timestamptz NOT NULL DEFAULT now(), run_count integer NOT NULL DEFAULT 1)")
            self.su.execute("INSERT INTO schema_migrations (filename, sha256) VALUES ('99zp-agent-brand.sql', 'x') ON CONFLICT DO NOTHING")
            self.su.execute(_strip_tx(rollback_sql()))
            self.assertIsNone(self.q("SELECT to_regclass('agent_brand')")[0])
            self.assertIsNone(self.q("SELECT 1 FROM schema_migrations WHERE filename = '99zp-agent-brand.sql'"))
            self.su.execute(_strip_tx(MIGRATION.read_text(encoding="utf-8")))
            self.su.execute(_strip_tx(MIGRATION.read_text(encoding="utf-8")))
            self.assertIsNotNone(self.q("SELECT to_regclass('agent_brand')")[0])


if __name__ == "__main__":
    unittest.main()
