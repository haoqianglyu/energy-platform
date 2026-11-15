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
        c.execute("DELETE FROM user_scopes WHERE user_id IN (SELECT id FROM users WHERE login LIKE 'zz-t5-%') "
                  "OR granted_by IN (SELECT id FROM users WHERE login LIKE 'zz-t5-%')")
        c.execute("DELETE FROM user_scopes WHERE granted_by IS NOT NULL AND user_id IN "
                  "(SELECT id FROM users WHERE login IN ('lab', 'viewer', 'demo-operator'))")   # 第 8 段测试追加的授权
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
                    if login == "demo-admin" and want:
                        want = "ro"   # 演示账号密码公开，authz.READONLY_LOGINS：全部降成只读（第 8 段）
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


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AccountsDbTest(AdminDbTest):
    """第 8 段：99e-accounts.sql + 账号与授权接口 + 改密 + 谁能看我的数据。授权矩阵每一格（§1.3 细则 2）。"""
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        su = cls.su
        for login, role, station in (("zz-t5-sm", "site_manager", "st-demo-01"), ("zz-t5-ta", "tenant_admin", None)):
            uid = su.execute("INSERT INTO users (tenant_id, login, display_name) VALUES ('t-demo', %s, %s) RETURNING id",
                             (login, login)).fetchone()[0]
            su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) "
                       "SELECT %s, 't-demo', %s, (SELECT id FROM station WHERE code = %s)", (uid, role, station))
            cls.tokens[login] = cls.session(login)

    def mk(self, who, login, station, role="operator", status=201, **kw):
        r = self.req(who, "POST", "/api/admin/users", json={"login": login, "display_name": login, "password": PW,
                     "station_id": self.sid[station], "role": role, **kw})
        self.assertEqual(r.status_code, status, f"{who} {role}@{station}: {r.text}")
        return r.json()

    def uid(self, login):
        return self.su.execute("SELECT id FROM users WHERE login = %s", (login,)).fetchone()[0]

    def test_grant_matrix(self):
        # 管理员（site_manager @ st-demo-01）：只能在自己的站授运维员 / 巡查员
        out = self.mk("zz-t5-sm", "zz-t5-op1", "st-demo-01", "operator")
        self.assertTrue(out["created"])
        self.mk("zz-t5-sm", "zz-t5-v1", "st-demo-01", "viewer")
        self.mk("zz-t5-sm", "zz-t5-sm2", "st-demo-01", "site_manager", status=403)    # 管理员授管理员 → 403
        self.mk("zz-t5-sm", "zz-t5-op2", "st-lab-01", "operator", status=403)         # 管理员碰别的项目 → 403
        self.mk("zz-t5-sm", "zz-t5-x", "st-demo-01", "tenant_admin", status=400)
        g = self.su.execute("SELECT us.granted_by, us.tenant_id, u.created_by FROM user_scopes us JOIN users u ON u.id = us.user_id "
                            "WHERE u.login = 'zz-t5-op1'").fetchone()
        self.assertEqual((g[0], g[1], g[2]), (self.uid("zz-t5-sm"), "t-demo", self.uid("zz-t5-sm")))
        a = self.last_audit("grant.create", target_id=str(out["grant"]["id"]))
        self.assertEqual((a[1], a[8], a[9]), ("zz-t5-sm", self.sid["st-demo-01"], "t-demo"))
        self.assertIsNotNone(self.last_audit("user.create", target_id=str(out["id"])))
        # 代理商管理员：只能在本代理商的站（实验台、冷站属于无锡示例代理商；st-demo-01 属于直营）
        self.mk("agent_demo", "zz-t5-ag1", "st-lab-01", "site_manager")
        self.mk("agent_demo", "zz-t5-ag2", "st-demo-01", "viewer", status=403)          # 代理商甲给别人的站授权 → 403
        # 租户管理员（非演示账号）：本租户任一站，三个项目角色
        self.mk("zz-t5-ta", "zz-t5-ta1", "st-chiller-01", "site_manager")
        # 平台管理员：任意站
        self.mk("platform-admin", "zz-t5-pa1", "st-demo-01", "site_manager")
        # 运维员 / 巡查员 / 演示账号（只读）：不能授
        for who in ("demo-operator", "viewer", "demo-admin"):
            self.mk(who, f"zz-t5-{who}", "st-demo-01", "viewer", status=403)
        # 已存在：同租户 → 追加授权（200）；别的租户 / 平台侧 → 409 且不透露
        r = self.mk("zz-t5-sm", "lab", "st-demo-01", "viewer", status=200)
        self.assertFalse(r["created"])
        r = self.req("zz-t5-sm", "POST", "/api/admin/users", json={"login": "platform-admin", "display_name": "x",
                     "password": PW, "station_id": self.sid["st-demo-01"], "role": "viewer"})
        self.assertEqual(r.status_code, 409)
        self.assertNotIn("tenant", r.text)
        self.mk("zz-t5-sm", "zz-t5-op1", "st-demo-01", "operator", status=409)   # 同一授权仍有效

    def test_revoke_disable_reset(self):
        self.mk("zz-t5-sm", "zz-t5-r1", "st-demo-01", "operator")
        uid = self.uid("zz-t5-r1")
        tok = self.session("zz-t5-r1")
        gid = self.su.execute("SELECT id FROM user_scopes WHERE user_id = %s", (uid,)).fetchone()[0]
        self.assertEqual(self.req("zz-t5-sm", "POST", f"/api/admin/grants/{gid}/revoke", json={}).status_code, 400)
        self.assertEqual(self.req("zz-t5-sm", "POST", f"/api/admin/grants/{gid}/revoke",
                                  json={"confirm": "zz-t5-r1"}).status_code, 200)
        self.assertEqual(self.req("zz-t5-r1", "GET", "/api/auth/me", tok=tok).json()["scopes"], [])   # 立即生效
        self.assertIsNotNone(self.last_audit("grant.revoke", target_id=str(gid)))
        # 重新授权 = 同一行改回（G6）
        r = self.req("zz-t5-sm", "POST", f"/api/admin/users/{uid}/grants", json={"station_id": self.sid["st-demo-01"], "role": "operator"})
        self.assertEqual((r.status_code, r.json()["id"]), (201, gid), r.text)
        # 到期日：带时区、晚于现在
        self.assertEqual(self.req("zz-t5-sm", "PATCH", f"/api/admin/grants/{gid}", json={"expires_at": "2020-01-01T00:00:00+08:00"}).status_code, 400)
        self.assertEqual(self.req("zz-t5-sm", "PATCH", f"/api/admin/grants/{gid}", json={"expires_at": "2099-01-01T00:00:00+08:00"}).status_code, 200)
        # 账号只在本项目：管理员可停用 / 重置密码；停用清掉会话
        self.assertEqual(self.req("zz-t5-sm", "POST", f"/api/admin/users/{uid}/disable", json={}).status_code, 400)
        self.assertEqual(self.req("zz-t5-sm", "POST", f"/api/admin/users/{uid}/disable", json={"confirm": "zz-t5-r1"}).status_code, 200)
        self.assertEqual(self.req("zz-t5-r1", "GET", "/api/auth/me", tok=tok).status_code, 401)
        self.assertEqual(self.req("zz-t5-sm", "POST", f"/api/admin/users/{uid}/enable", json={"confirm": "zz-t5-r1"}).status_code, 200)
        self.assertEqual(self.req("zz-t5-sm", "POST", f"/api/admin/users/{uid}/reset-password",
                                  json={"confirm": "zz-t5-r1", "password": "pw-new-123456"}).status_code, 200)
        # 账号在别的项目也有授权 → 管理员不能停用 / 重置（只能撤本项目）；平台可以
        self.req("platform-admin", "POST", f"/api/admin/users/{uid}/grants", json={"station_id": self.sid["st-lab-01"], "role": "viewer"})
        for act in ("disable", "reset-password"):
            self.assertEqual(self.req("zz-t5-sm", "POST", f"/api/admin/users/{uid}/{act}",
                                      json={"confirm": "zz-t5-r1", "password": "pw-new-123456"}).status_code, 403, act)
        self.assertEqual(len(self.su.execute("SELECT 1 FROM audit_log WHERE action = 'user.disable' AND target_id = %s",
                                             (str(uid),)).fetchall()), 1)
        # 不能动自己、平台管理员、其他管理员；平台管理员也不能停用平台管理员（含自己）
        pa, sm = self.uid("platform-admin"), self.uid("zz-t5-sm")
        self.assertEqual(self.req("zz-t5-sm", "POST", f"/api/admin/users/{sm}/disable", json={"confirm": "zz-t5-sm"}).status_code, 403)
        self.assertEqual(self.req("zz-t5-sm", "POST", f"/api/admin/users/{self.uid('lab')}/disable", json={"confirm": "lab"}).status_code, 403)
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/users/{pa}/disable", json={"confirm": "platform-admin"}).status_code, 403)
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/users/{pa}/reset-password",
                                  json={"confirm": "platform-admin", "password": "pw-new-123456"}).status_code, 403)
        # 管理员不能撤别人的管理员授权、不能撤别的项目上的授权
        lab_g = self.su.execute("SELECT id FROM user_scopes WHERE user_id = %s AND role = 'viewer' AND station_id = %s",
                                (uid, self.sid["st-lab-01"])).fetchone()[0]
        self.assertEqual(self.req("zz-t5-sm", "POST", f"/api/admin/grants/{lab_g}/revoke", json={"confirm": "zz-t5-r1"}).status_code, 403)
        self.assertEqual(self.req("zz-t5-sm", "POST", "/api/admin/grants/999999999/revoke", json={"confirm": "x"}).status_code, 403)
        self.assertEqual(self.req("platform-admin", "POST", "/api/admin/grants/999999999/revoke", json={"confirm": "x"}).status_code, 404)

    def test_users_list_scope(self):
        self.mk("zz-t5-sm", "zz-t5-l1", "st-demo-01", "viewer")
        got = {u["login"]: u for u in self.req("zz-t5-sm", "GET", "/api/admin/users").json()["users"]}
        self.assertIn("zz-t5-l1", got)
        self.assertTrue(got["zz-t5-l1"]["manageable"])
        self.assertFalse(got["zz-t5-sm"]["manageable"])            # 自己
        self.assertNotIn("agent_demo", got)                        # 代理商管理员不在客户的账号列表里
        self.assertTrue(all(g["station_id"] in (self.sid["st-demo-01"], None) for u in got.values() for g in u["grants"]))
        self.assertEqual(self.req("zz-t5-sm", "GET", f"/api/admin/users?station_id={self.sid['st-lab-01']}").status_code, 403)
        for who, code in (("viewer", 403), ("demo-operator", 403), ("demo-admin", 200), ("agent_demo", 200), ("platform-admin", 200)):
            self.assertEqual(self.req(who, "GET", "/api/admin/users").status_code, code, who)

    def test_station_access(self):
        lab = self.sid["st-lab-01"]
        r = self.req("lab", "GET", "/api/stations/st-lab-01/access")
        self.assertEqual(r.status_code, 200, r.text)
        acc = r.json()["access"]
        self.assertEqual(sum(a["role"] == "platform_admin" for a in acc), 1)
        self.assertEqual([a["display_name"] for a in acc if a["role"] == "platform_admin"], ["刻度云平台运维"])
        self.assertTrue(any(a["role"] == "agent_admin" and "login" not in a for a in acc))
        self.assertTrue(any(a.get("login") == "lab" for a in acc))
        for who, code in (("agent_demo", 200), ("platform-admin", 200), ("viewer", 403)):
            self.assertEqual(self.req(who, "GET", f"/api/stations/{lab}/access").status_code, code, who)
        self.assertEqual(self.req("agent_demo", "GET", "/api/stations/st-demo-01/access").status_code, 403)
        self.assertEqual(self.req("platform-admin", "GET", "/api/stations/zz-none/access").status_code, 404)

    def test_change_password(self):
        self.mk("zz-t5-sm", "zz-t5-pw", "st-demo-01", "viewer")
        t1, t2 = self.session("zz-t5-pw"), self.session("zz-t5-pw")
        bad = self.req("x", "POST", "/api/auth/password", tok=t1, json={"old_password": "nope", "new_password": "pw-new-123456"})
        self.assertEqual(bad.status_code, 400)
        ok = self.req("x", "POST", "/api/auth/password", tok=t1, json={"old_password": PW, "new_password": "pw-new-123456"})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(self.req("x", "GET", "/api/auth/me", tok=t1).status_code, 200)
        self.assertEqual(self.req("x", "GET", "/api/auth/me", tok=t2).status_code, 401)   # 其他会话清掉
        a = self.last_audit("auth.password", actor_id=self.uid("zz-t5-pw"), result="ok")
        self.assertEqual(a[9], "t-demo")
        mine = self.req("x", "GET", "/api/admin/audit?mine=1", tok=t1).json()["items"]
        self.assertTrue(any(i["action"] == "auth.password" for i in mine))
        self.assertEqual(self.req("demo-admin", "POST", "/api/auth/password",
                                  json={"old_password": "x", "new_password": "pw-new-123456"}).status_code, 403)

    def test_grant_cap(self):
        from newco import authz
        n = self.su.execute("SELECT count(*) FROM user_scopes WHERE station_id = %s AND role = ANY(%s) AND "
                            "(expires_at IS NULL OR expires_at > now())", (self.sid["st-demo-01"], list(authz.PROJECT_ROLES))).fetchone()[0]
        old, authz.MAX_GRANTS_PER_STATION = authz.MAX_GRANTS_PER_STATION, n
        try:
            self.mk("zz-t5-sm", "zz-t5-cap", "st-demo-01", "viewer", status=409)
        finally:
            authz.MAX_GRANTS_PER_STATION = old

    def test_rls_floor(self):
        """api 库账号直接插 platform_admin / tenant_admin 仍被行级策略拒绝；改不了 platform_admin 行的到期。"""
        uid, pid = self.uid("zz-t5-sm"), self.uid("agent_demo")   # 平台侧账号过归属触发器，才看得到行级策略
        with self.pool.connection() as c:
            for role, tenant, who in (("platform_admin", None, pid), ("tenant_admin", "t-demo", uid)):
                with self.assertRaises(self.psycopg.errors.InsufficientPrivilege, msg=role):
                    c.execute("INSERT INTO user_scopes (user_id, tenant_id, role) VALUES (%s, %s, %s)", (who, tenant, role))
            with self.assertRaises(self.psycopg.errors.InsufficientPrivilege):   # 项目角色不带站
                c.execute("INSERT INTO user_scopes (user_id, tenant_id, role) VALUES (%s, 't-demo', 'viewer')", (uid,))
            n = c.execute("UPDATE user_scopes SET expires_at = now() WHERE role = 'platform_admin'").rowcount
            self.assertEqual(n, 0)
            names = dict(c.execute("SELECT code, name FROM roles").fetchall())
        self.assertEqual((names["site_manager"], names["operator"], names["viewer"]), ("管理员", "运维员", "巡查员"))


for _n in [n for n in vars(AdminDbTest) if n.startswith("test_")]:
    setattr(AccountsDbTest, _n, None)   # 只跑本类自己的用例，不重复跑父类的
