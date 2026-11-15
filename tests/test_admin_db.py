"""管理平台第 5 段（99d-audit-agent.sql + newco/api_admin.py + newco/audit.py）数据库集成测试，以 newco_api 库账号经真实中间件跑。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_admin_db

没设 TEST_DB_DSN 时跳过（scripts/test-db.sh 在服务器上建临时库跑）。审计表只追加，测试写进去的审计行留在临时库里（库跑完即删）。
"""
import os
import unittest
from datetime import datetime, timedelta, timezone

DSN = os.environ.get("TEST_DB_DSN")
T0 = datetime(2026, 1, 6, 8, 0, tzinfo=timezone(timedelta(hours=8)))
LOGINS = ("platform-admin", "demo-admin", "agent_demo", "viewer", "lab", "east", "demo-operator")
SIX = {"platform-admin": "platform_admin", "agent_demo": "agent_admin", "demo-admin": "tenant_admin",
       "lab": "site_manager", "demo-operator": "operator", "viewer": "viewer"}   # 六个角色各一个账号（demo-operator 另有一站 viewer）
PW = "pw-t5-123456"
CREDIT = "91320200MA1XXXXX0Y"   # 格式合法的统一社会信用代码（测试用）


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AdminDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth
        cls.psycopg, cls.api, cls.auth = psycopg, api, auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.su.execute("GRANT USAGE ON SCHEMA public TO newco_api")
        cls.su.execute("GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, ingest_batch, roles "
                       "TO newco_api")
        cls.clean()
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.tokens = {}
        for login in LOGINS:
            cls.tokens[login] = cls.session(login)
        cls.sid = dict(cls.su.execute("SELECT code, id FROM station").fetchall())

    @classmethod
    def session(cls, login):
        tok = cls.auth.new_token()
        cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                       "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (cls.auth.token_hash(tok), login))
        return tok

    @classmethod
    def clean(cls):
        c = cls.su
        c.execute("DELETE FROM auth_session WHERE user_id IN (SELECT id FROM users WHERE login LIKE 'zz-t5-%')")
        c.execute("DELETE FROM user_scopes WHERE user_id IN (SELECT id FROM users WHERE login LIKE 'zz-t5-%')")
        c.execute("DELETE FROM users WHERE login LIKE 'zz-t5-%'")
        c.execute("UPDATE station SET agent_id = NULL WHERE agent_id IN (SELECT id FROM agent WHERE code LIKE 'zz-t5-%')")
        c.execute("DELETE FROM agent WHERE code LIKE 'zz-t5-%'")
        c.execute("DELETE FROM station WHERE code LIKE 'zz-t5-%'")
        c.execute("DELETE FROM alarm WHERE subject = 'zz-t5'")

    @classmethod
    def tearDownClass(cls):
        cls.clean()
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)",
                       ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
        cls.api.pool = cls._orig_pool
        cls.pool.close()
        cls.su.close()

    def req(self, who, method, path, tok=None, **kw):
        self.client.cookies.clear()
        return self.client.request(method, path, cookies={self.auth.COOKIE: tok or self.tokens[who]}, **kw)

    def last_audit(self, action, **where):
        cond = "".join(f" AND {k} = %({k})s" for k in where)
        return self.su.execute(f"SELECT actor_id, actor_login, actor_role, actor_agent_id, action, target_type, target_id, "
                               f"agent_id, station_id, tenant_id, detail, ip, result FROM audit_log WHERE action = %(a)s{cond} "
                               f"ORDER BY id DESC LIMIT 1", {"a": action, **where}).fetchone()

    def new_agent(self, code="zz-t5-a", **extra):
        r = self.req("platform-admin", "POST", "/api/admin/agents",
                     json={"code": code, "name": f"测试代理商 {code}", "region": "无锡", "region_codes": ["320200", "320500"],
                           "contact_name": "张三", "contact_phone": "13800000000", **extra})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    # ---------- 审计表：只追加 ----------
    def test_audit_append_only(self):
        errs = self.psycopg.errors
        with self.pool.connection() as c:   # api 账号：能插能读，不能改删
            aid = c.execute("INSERT INTO audit_log (action) VALUES ('zz.t5') RETURNING id").fetchone()[0]
            self.assertEqual(c.execute("SELECT action FROM audit_log WHERE id = %s", (aid,)).fetchone()[0], "zz.t5")
            for sql in ("UPDATE audit_log SET action = 'x' WHERE id = %s", "DELETE FROM audit_log WHERE id = %s"):
                with self.subTest(sql=sql), self.assertRaises(errs.InsufficientPrivilege):
                    c.execute(sql, (aid,))
            with self.assertRaises(errs.InsufficientPrivilege):
                c.execute("TRUNCATE audit_log")
        for sql in ("UPDATE audit_log SET action = 'x' WHERE id = %s", "DELETE FROM audit_log WHERE id = %s"):
            with self.subTest(owner=sql), self.assertRaises(errs.InsufficientPrivilege):   # 表 owner 也被触发器拦
                self.su.execute(sql, (aid,))
        with self.assertRaises(errs.InsufficientPrivilege):
            self.su.execute("TRUNCATE audit_log")

    # ---------- 直营 + 回填 + 默认触发器 ----------
    def test_direct_agent_and_station_backfill(self):
        r = self.su.execute("SELECT id, name, status FROM agent WHERE is_direct").fetchall()
        self.assertEqual(len(r), 1)
        direct = r[0][0]
        self.assertEqual(self.su.execute("SELECT code FROM agent WHERE id = %s", (direct,)).fetchone()[0], "ag-direct")
        self.assertEqual(self.su.execute("SELECT count(*) FROM station WHERE agent_id IS NULL").fetchone()[0], 0)
        self.assertEqual(self.su.execute("SELECT is_nullable FROM information_schema.columns "
                                         "WHERE table_name = 'station' AND column_name = 'agent_id'").fetchone()[0], "NO")
        demo = {c for (c,) in self.su.execute("SELECT code FROM station WHERE agent_id = %s", (direct,)).fetchall()}
        self.assertLessEqual({"st-demo-01", "st-demo-02", "st-demo-03"}, demo)
        st = self.su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name) SELECT tenant_id, org_unit_id, "
                             "'zz-t5-st', 'x' FROM station WHERE code = 'st-demo-01' RETURNING agent_id").fetchone()[0]
        self.assertEqual(st, direct)
        with self.assertRaises(self.psycopg.errors.UniqueViolation):   # 直营最多一行
            self.su.execute("INSERT INTO agent (code, name, is_direct) VALUES ('zz-t5-d2', 'x', true)")
        with self.assertRaises(self.psycopg.errors.CheckViolation):    # 库层兜底：直营不能停用
            self.su.execute("UPDATE agent SET status = 'disabled' WHERE id = %s", (direct,))
        # 接口：直营不能停用、不能改编码
        r = self.req("platform-admin", "POST", f"/api/admin/agents/{direct}/disable", json={"confirm": "ag-direct"})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.req("platform-admin", "PATCH", f"/api/admin/agents/{direct}", json={"code": "x"}).status_code, 422)
        self.assertEqual(self.req("platform-admin", "DELETE", f"/api/admin/agents/{direct}/stations/{self.sid['st-demo-01']}")
                         .status_code, 400)

    # ---------- 列表 / 新建 / 编辑：新字段 ----------
    def test_agents_list_fields_and_validation(self):
        a = self.new_agent(credit_code=CREDIT.lower())
        self.assertEqual((a["region_codes"], a["credit_code"], a["status"], a["is_direct"]),
                         (["320200", "320500"], CREDIT, "active", False))
        r = self.req("platform-admin", "GET", "/api/admin/agents")
        self.assertEqual(r.status_code, 200)
        rows = r.json()["agents"]
        self.assertTrue(rows[0]["is_direct"])   # 直营置顶
        self.assertNotIn("stations", r.json())
        mine = next(x for x in rows if x["code"] == "zz-t5-a")
        for k in ("status", "contact_name", "contact_phone", "credit_code", "region_codes", "project_count", "user_count"):
            self.assertIn(k, mine)
        bad = [{"region_codes": ["320000"]}, {"region_codes": ["abc"]}, {"credit_code": "123"}, {"contact_phone": "123"},
               {"name": ""}]
        for body in bad:
            with self.subTest(body=body):
                self.assertIn(self.req("platform-admin", "PATCH", f"/api/admin/agents/{a['id']}", json=body).status_code,
                              (400, 422))
        r = self.req("platform-admin", "PATCH", f"/api/admin/agents/{a['id']}", json={"region_codes": ["320200", "310100"]})
        self.assertEqual((r.status_code, r.json()["region_codes"]), (200, ["320200", "310100"]))
        log = self.last_audit("agent.update", target_id=str(a["id"]))
        self.assertEqual(log[10]["before"]["region_codes"], ["320200", "320500"])
        self.assertEqual(self.req("platform-admin", "POST", "/api/admin/agents",
                                  json={"code": "zz-t5-b", "name": "b", "credit_code": CREDIT}).status_code, 409)
        # 代理商管理员：列表只有自己；看别人的详情 403；不能写
        r = self.req("agent_demo", "GET", "/api/admin/agents")
        self.assertEqual([x["code"] for x in r.json()["agents"]], ["ag-wuxi-demo"])
        self.assertEqual(self.req("agent_demo", "GET", f"/api/admin/agents/{a['id']}").status_code, 403)
        self.assertEqual(self.req("agent_demo", "PATCH", f"/api/admin/agents/{a['id']}", json={"name": "x"}).status_code, 403)
        for who in ("demo-admin", "viewer"):
            self.assertEqual(self.req(who, "GET", "/api/admin/agents").status_code, 403)
            self.assertEqual(self.req(who, "GET", "/api/admin/audit").status_code, 200)   # 5b：客户侧也能看（本范围）

    # ---------- 每类事件一条审计，字段齐全 ----------
    def test_audit_events(self):
        c = self.client
        uid = self.su.execute("SELECT id FROM users WHERE login = 'platform-admin'").fetchone()[0]
        # 代理商写接口
        a = self.new_agent("zz-t5-ev")
        aid, st3 = a["id"], self.sid["st-demo-03"]
        self.assertEqual(self.req("platform-admin", "PATCH", f"/api/admin/agents/{aid}", json={"note": "改备注"}).status_code, 200)
        self.assertEqual(self.req("platform-admin", "PUT", f"/api/admin/agents/{aid}/stations/{st3}").status_code, 200)
        self.assertEqual(self.req("platform-admin", "DELETE", f"/api/admin/agents/{aid}/stations/{st3}").status_code, 200)
        r = self.req("platform-admin", "POST", f"/api/admin/agents/{aid}/users",
                     json={"login": "zz-t5-ev-u", "display_name": "x", "password": PW})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/agents/{aid}/disable", json={}).status_code, 400)
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/agents/{aid}/disable",
                                  json={"confirm": "zz-t5-ev"}).status_code, 200)
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/agents/{aid}/enable",
                                  json={"confirm": "zz-t5-ev"}).status_code, 200)
        for action, ttype, tid in (("agent.create", "agent", aid), ("agent.update", "agent", aid),
                                   ("agent.attach_station", "station", st3), ("agent.detach_station", "station", st3),
                                   ("agent.create_user", "user", None), ("agent.disable", "agent", aid),
                                   ("agent.enable", "agent", aid)):
            with self.subTest(action=action):
                log = self.last_audit(action, agent_id=aid)
                self.assertIsNotNone(log)
                self.assertEqual(log[:4], (uid, "platform-admin", "platform_admin", None))
                self.assertEqual((log[5], log[12]), (ttype, "ok"))
                if tid is not None:
                    self.assertEqual(log[6], str(tid))
                self.assertTrue(log[11])   # ip（测试客户端是 testclient）
        self.assertEqual(self.last_audit("agent.attach_station", agent_id=aid)[8:10], (st3, "t-demo"))
        # 登录成功 / 失败 / 退出
        c.cookies.clear()
        self.assertEqual(c.post("/api/auth/login", json={"username": "zz-t5-ev-u", "password": "wrong-pw"}).status_code, 401)
        self.assertEqual(self.last_audit("auth.login_failed")[1:2] + self.last_audit("auth.login_failed")[12:],
                         ("zz-t5-ev-u", "failed"))
        r = c.post("/api/auth/login", json={"username": "zz-t5-ev-u", "password": PW})
        self.assertEqual(r.status_code, 200, r.text)
        log = self.last_audit("auth.login")
        self.assertEqual((log[1], log[2], log[3], log[12]), ("zz-t5-ev-u", "agent_admin", aid, "ok"))
        tok = r.cookies.get(self.auth.COOKIE)
        self.assertEqual(self.req(None, "POST", "/api/auth/logout", tok=tok).status_code, 200)
        self.assertEqual(self.last_audit("auth.logout")[1], "zz-t5-ev-u")
        # 确认告警（单条 + 批量）
        ins = ("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at, ended_at) "
               "VALUES ('t-demo', %s, 'gateway_offline', 'zz-t5', 'warning', 't', %s, %s) RETURNING id")
        lab = self.sid["st-lab-01"]
        a1 = self.su.execute(ins, (lab, T0, T0 + timedelta(minutes=5))).fetchone()[0]
        a2 = self.su.execute(ins, (lab, T0 + timedelta(minutes=1), T0 + timedelta(minutes=5))).fetchone()[0]
        self.assertEqual(self.req("agent_demo", "POST", f"/api/alarms/{a1}/ack").status_code, 200)
        log = self.last_audit("alarm.ack", target_id=str(a1))
        demo_ag = self.su.execute("SELECT id FROM agent WHERE code = 'ag-wuxi-demo'").fetchone()[0]
        self.assertEqual((log[1], log[2], log[3], log[7], log[8], log[9]), ("agent_demo", "agent_admin", demo_ag, demo_ag, lab, "t-demo"))
        self.assertEqual(self.req("agent_demo", "POST", "/api/alarms/ack", json={"ids": [a2]}).status_code, 200)
        self.assertIsNotNone(self.last_audit("alarm.ack", target_id=str(a2)))

    # ---------- 停用：会话清掉、不能再登录、名下项目不变 ----------
    def test_disable_agent_kills_sessions(self):
        a = self.new_agent("zz-t5-off")
        st3 = self.sid["st-demo-03"]
        self.req("platform-admin", "PUT", f"/api/admin/agents/{a['id']}/stations/{st3}")
        self.req("platform-admin", "POST", f"/api/admin/agents/{a['id']}/users",
                 json={"login": "zz-t5-off-u", "display_name": "x", "password": PW})
        tok = self.session("zz-t5-off-u")
        self.assertEqual(self.req(None, "GET", "/api/stations", tok=tok).status_code, 200)
        r = self.req("platform-admin", "POST", f"/api/admin/agents/{a['id']}/disable", json={"confirm": "wrong"})
        self.assertEqual(r.status_code, 400)
        r = self.req("platform-admin", "POST", f"/api/admin/agents/{a['id']}/disable", json={"confirm": "zz-t5-off"})
        self.assertEqual((r.status_code, r.json()["status"]), (200, "disabled"))
        self.assertEqual(self.req(None, "GET", "/api/auth/me", tok=tok).status_code, 401)
        self.client.cookies.clear()
        r = self.client.post("/api/auth/login", json={"username": "zz-t5-off-u", "password": PW})
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(self.last_audit("auth.login_failed")[12], "denied")
        self.assertEqual(self.su.execute("SELECT agent_id FROM station WHERE id = %s", (st3,)).fetchone()[0], a["id"])
        # 别的账号可见范围不变
        r = self.req("demo-admin", "GET", "/api/stations")
        self.assertIn("st-demo-03", {s["code"] for s in r.json()["stations"]})
        # 启用后能登录
        self.req("platform-admin", "POST", f"/api/admin/agents/{a['id']}/enable", json={"confirm": "zz-t5-off"})
        self.client.cookies.clear()
        self.assertEqual(self.client.post("/api/auth/login", json={"username": "zz-t5-off-u", "password": PW}).status_code, 200)
        self.req("platform-admin", "DELETE", f"/api/admin/agents/{a['id']}/stations/{st3}")

    # ---------- 操作日志：范围 / 筛选 / 分页 ----------
    def test_audit_list_scope(self):
        a = self.new_agent("zz-t5-log")
        r = self.req("platform-admin", "GET", "/api/admin/audit", params={"agent_id": a["id"]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual({i["action"] for i in r.json()["items"]}, {"agent.create"})
        r = self.req("platform-admin", "GET", "/api/admin/audit", params={"page_size": 1, "page": 2})
        self.assertEqual((len(r.json()["items"]), r.json()["page"]), (1, 2))
        self.assertGreaterEqual(r.json()["total"], 2)
        future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        self.assertEqual(self.req("platform-admin", "GET", "/api/admin/audit", params={"since": future}).json()["total"], 0)
        r = self.req("platform-admin", "GET", "/api/admin/audit", params={"target_type": "agent", "target_id": str(a["id"])})
        self.assertEqual(r.json()["total"], 1)
        # 代理商管理员：看不到别的代理商的记录，即使带 agent_id 参数
        demo_ag = self.su.execute("SELECT id FROM agent WHERE code = 'ag-wuxi-demo'").fetchone()[0]
        self.req("agent_demo", "POST", "/api/alarms/ack", json={"ids": [0]})   # 无审计（skipped），只是确认接口通
        r = self.req("agent_demo", "GET", "/api/admin/audit", params={"page_size": 200})
        self.assertEqual(r.status_code, 200)
        for it in r.json()["items"]:
            self.assertTrue(it["actor_agent_id"] == demo_ag or it["agent_id"] == demo_ag
                            or it["station_id"] in (self.sid["st-lab-01"], self.sid["st-chiller-01"]), it)
        self.assertEqual(self.req("agent_demo", "GET", "/api/admin/audit", params={"agent_id": a["id"]}).json()["total"], 0)


    # ---------- 第 5b 段：六个角色 × 管理平台接口（§1.3 矩阵） ----------
    def test_six_roles_me_and_agents(self):
        from tests.test_admin_caps import EXPECTED, KIND, ROLES
        demo_ag = self.su.execute("SELECT id FROM agent WHERE code = 'ag-wuxi-demo'").fetchone()[0]
        for login, role in SIX.items():
            with self.subTest(login=login):
                me = self.req(login, "GET", "/api/admin/me")
                self.assertEqual(me.status_code, 200, me.text)
                me = me.json()
                self.assertEqual(me["role"], role)
                for f, row_ in EXPECTED.items():
                    want = row_[ROLES.index(role)]
                    if login == "demo-operator" and f in ("users",):
                        want = None   # operator + viewer 都没有这一格
                    self.assertEqual(me["caps"][f]["access"], want or "none", f)
                    if want and f != "account":
                        self.assertEqual(me["caps"][f]["scope"], KIND[role], f)
                platform_side = role in ("platform_admin", "agent_admin")
                for path in ("/api/admin/agents", f"/api/admin/agents/{demo_ag}"):
                    self.assertEqual(self.req(login, "GET", path).status_code, 200 if platform_side else 403, path)
                self.assertEqual(self.req(login, "PATCH", f"/api/admin/agents/{demo_ag}", json={}).status_code,
                                 200 if role == "platform_admin" else 403)
                self.assertEqual(self.req(login, "POST", "/api/admin/agents", json={"code": "zz-t5-x", "name": "x"}).status_code,
                                 403 if role != "platform_admin" else 201)
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/api/admin/me").status_code, 401)

    def test_six_roles_audit_scope(self):
        from newco import authz
        sid, demo_ag = self.sid, self.su.execute("SELECT id FROM agent WHERE code = 'ag-wuxi-demo'").fetchone()[0]
        uid = dict(self.su.execute("SELECT login, id FROM users WHERE login = ANY(%s)", (list(SIX),)).fetchall())
        seeds = [("alarm.ack", sid["st-lab-01"], "platform-admin", "platform_admin"),
                 ("user.create", sid["st-lab-01"], "lab", "site_manager"),
                 ("agent.attach_station", sid["st-lab-01"], "platform-admin", "platform_admin"),
                 ("project.review", sid["st-lab-01"], "platform-admin", "platform_admin"),
                 ("alarm.ack", sid["st-demo-01"], "demo-operator", "operator"),
                 ("license.renew", sid["st-demo-03"], "platform-admin", "platform_admin"),
                 ("auth.login", None, "viewer", "viewer"),
                 ("auth.login", None, "demo-operator", "operator")]
        ids = {}
        for action, st, who, role in seeds:
            r = self.su.execute("INSERT INTO audit_log (actor_id, actor_login, actor_role, action, target_type, target_id, "
                                "station_id, agent_id, tenant_id, ip, detail) SELECT %s, %s, %s, %s, 'zz', 'zz-t5b', %s, "
                                "s.agent_id, s.tenant_id, '9.9.9.9', '{}' FROM (SELECT 1) one LEFT JOIN station s ON s.id = %s "
                                "RETURNING id, agent_id", (uid[who], who, role, action, st, st, )).fetchone()
            ids[r[0]] = (action, st, who, r[1])
        cust_ok = ("user.", "grant.", "alarm.ack", "license.")
        for login, role in SIX.items():
            with self.subTest(login=login):
                P = authz.load(self.su, {"id": uid[login], "login": login, "display_name": "", "tenant_id": None})
                if role == "platform_admin":
                    want = set(ids)
                elif role == "agent_admin":
                    ag_st = {x[0] for x in self.su.execute("SELECT id FROM station WHERE agent_id = %s", (demo_ag,)).fetchall()}
                    want = {i for i, (a, st, w, ag) in ids.items() if ag == demo_ag or st in ag_st}
                else:
                    want = {i for i, (a, st, w, ag) in ids.items() if st in P.stations and a.startswith(cust_ok)}
                r = self.req(login, "GET", "/api/admin/audit", params={"target_id": "zz-t5b", "page_size": 200})
                self.assertEqual(r.status_code, 200, r.text)
                items = r.json()["items"]
                self.assertEqual({i["id"] for i in items}, want)
                if role in authz.CUSTOMER_ROLES:
                    self.assertTrue(all(i["action"] not in ("agent.attach_station", "project.review", "auth.login") for i in items))
                    for i in items:
                        self.assertFalse({"ip", "agent_id", "actor_agent_id"} & set(i), i)
                        if i["actor_role"] == "platform_admin":
                            self.assertEqual((i["actor_login"], i["actor_id"]), ("刻度云平台运维", None))
                    self.assertEqual(self.req(login, "GET", "/api/admin/audit", params={"agent_id": demo_ag}).status_code, 400)
                else:
                    self.assertTrue(all("ip" in i for i in items))
                # 我的账号：本人的登录 / 告警确认
                r = self.req(login, "GET", "/api/admin/audit", params={"mine": 1, "target_id": "zz-t5b"})
                self.assertEqual(r.status_code, 200, r.text)
                mine = {i for i, (a, st, w, ag) in ids.items() if w == login and a.startswith(("auth.", "alarm.ack"))}
                self.assertEqual({i["id"] for i in r.json()["items"]}, mine)
        # 具体口径：lab（无锡实验室管理员）看到本站告警确认和账号操作，看不到本站的换代理商 / 报备审核和别的站
        lab = {i["action"] for i in self.req("lab", "GET", "/api/admin/audit", params={"target_id": "zz-t5b"}).json()["items"]}
        self.assertEqual(lab, {"alarm.ack", "user.create"})

    def test_auth_audit_has_tenant(self):
        tok = self.session("viewer")
        self.req("viewer", "POST", "/api/auth/logout", tok=tok)
        self.assertEqual(self.last_audit("auth.logout")[9], "t-demo")


if __name__ == "__main__":
    unittest.main()
