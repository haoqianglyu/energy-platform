"""管理平台第 5 段（99d-audit-agent.sql + newco/api_admin.py + newco/audit.py）数据库集成测试，以 newco_api 库账号经真实中间件跑。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_admin_db

没设 TEST_DB_DSN 时跳过（scripts/test-db.sh 在服务器上建临时库跑）。审计表只追加，测试写进去的审计行留在临时库里（库跑完即删）。
"""
import os
import time
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone

DSN = os.environ.get("TEST_DB_DSN")
T0 = datetime(2026, 1, 6, 8, 0, tzinfo=timezone(timedelta(hours=8)))
LOGINS = ("platform-admin", "demo-admin", "agent_demo", "viewer", "lab", "east", "demo-operator")
SIX = {"platform-admin": "platform_admin", "agent_demo": "agent_admin", "demo-admin": "tenant_admin",
       "lab": "site_manager", "demo-operator": "operator", "viewer": "viewer"}   # 六个角色各一个账号（demo-operator 另有一站 viewer）
PW = "pw-t5-123456"
CREDIT = "91320200MA1XXXXX0Y"
LIC = {"license_starts_on": "2026-01-01", "license_ends_on": "2026-12-31"}   # 第 13 段：通过必须带许可起止日期（PROJECT_STAGE_FLOW 关，默认）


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
        if c.execute("SELECT to_regclass('project_application')").fetchone()[0]:   # 第 10 段：登记单及其建出的站 / 组织 / 客户
            made = c.execute("SELECT station_id, tenant_id FROM project_application WHERE customer_name LIKE 'zz-t5%' "
                             "AND station_id IS NOT NULL").fetchall()
            c.execute("DELETE FROM project_application WHERE customer_name LIKE 'zz-t5%' "
                      "OR agent_id IN (SELECT id FROM agent WHERE code LIKE 'zz-t5-%')")
            for sid, tid in made:
                ou = c.execute("DELETE FROM station WHERE id = %s RETURNING org_unit_id", (sid,)).fetchone()
                if ou:
                    c.execute("DELETE FROM org_unit WHERE id = %s", (ou[0],))
                if tid != "t-demo" and not c.execute("SELECT 1 FROM station WHERE tenant_id = %s", (tid,)).fetchone():
                    c.execute("DELETE FROM org_unit WHERE tenant_id = %s", (tid,))
                    c.execute("DELETE FROM tenant WHERE id = %s", (tid,))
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
                     json={"code": code, "name": f"测试服务商 {code}", "region": "无锡", "region_codes": ["320200", "320500"],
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
        rows = r.json()["items"]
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
        # 服务商管理员：列表只有自己；看别人的详情 403；不能写
        r = self.req("agent_demo", "GET", "/api/admin/agents")
        self.assertEqual([x["code"] for x in r.json()["items"]], ["ag-wuxi-demo"])
        self.assertEqual(self.req("agent_demo", "GET", f"/api/admin/agents/{a['id']}").status_code, 403)
        self.assertEqual(self.req("agent_demo", "PATCH", f"/api/admin/agents/{a['id']}", json={"name": "x"}).status_code, 403)
        for who in ("demo-admin", "viewer"):
            self.assertEqual(self.req(who, "GET", "/api/admin/agents").status_code, 403)
            self.assertEqual(self.req(who, "GET", "/api/admin/audit").status_code, 200)   # 5b：客户侧也能看（本范围）

    # ---------- 每类事件一条审计，字段齐全 ----------
    def test_audit_events(self):
        c = self.client
        uid = self.su.execute("SELECT id FROM users WHERE login = 'platform-admin'").fetchone()[0]
        # 服务商写接口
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

    def test_login_same_account_at_once(self):
        """同一账号两处同时登录：都成功、都有会话、记上登录时间。以前拿着 FOR SHARE 又改同一行，两边互相等，库判死锁，其中一处 500。"""
        import threading
        a = self.new_agent("zz-t5-twice")
        self.req("platform-admin", "POST", f"/api/admin/agents/{a['id']}/users", json={"login": "zz-t5-twice-u", "display_name": "x", "password": PW})
        both, check, codes = threading.Barrier(2), self.auth.verify_password, []

        def verify(*args):   # 两边都锁着账号行以后才往下走；10 秒等不齐就抛错，用例失败
            both.wait(10)
            return check(*args)

        def go():
            from fastapi.testclient import TestClient
            codes.append(TestClient(self.api.app, raise_server_exceptions=False).post("/api/auth/login", json={"username": "zz-t5-twice-u", "password": PW}).status_code)
        with mock.patch.object(self.auth, "verify_password", verify):
            ts = [threading.Thread(target=go) for _ in range(2)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
        self.assertEqual(codes, [200, 200])
        self.assertEqual(self.su.execute("SELECT count(s.*), u.last_login_at > now() - interval '1 minute' FROM users u JOIN auth_session s ON s.user_id = u.id "
                                         "WHERE u.login = 'zz-t5-twice-u' GROUP BY u.id").fetchone(), (2, True))

    def test_login_when_last_login_not_written(self):
        """登录时间写不进去：会话已经发了，登录照样成功、带 cookie。"""
        a = self.new_agent("zz-t5-nolast")
        self.req("platform-admin", "POST", f"/api/admin/agents/{a['id']}/users", json={"login": "zz-t5-nolast-u", "display_name": "x", "password": PW})
        self.su.execute("CREATE FUNCTION zz_no_last() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'no'; END $$")
        self.su.execute("CREATE TRIGGER zz_no_last BEFORE UPDATE OF last_login_at ON users FOR EACH ROW EXECUTE FUNCTION zz_no_last()")
        try:
            self.client.cookies.clear()
            with self.assertLogs("api", "WARNING"):
                r = self.client.post("/api/auth/login", json={"username": "zz-t5-nolast-u", "password": PW})
        finally:
            self.su.execute("DROP FUNCTION zz_no_last() CASCADE")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.cookies.get(self.auth.COOKIE))

    def test_login_vs_reset_and_disable(self):
        """登录已读到账号行、还没发会话时来了重置密码 / 停用：后者要排队，清掉这次登录刚发的会话。"""
        import threading
        a, real = self.new_agent("zz-t5-race"), self.auth.verify_password
        for act, extra in (("reset-password", {"password": "new-" + PW}), ("disable", {})):
            with self.subTest(act):
                login = f"zz-t5-race-{act}"
                self.req("platform-admin", "POST", f"/api/admin/agents/{a['id']}/users", json={"login": login, "display_name": "x", "password": PW})
                uid = self.su.execute("SELECT id FROM users WHERE login = %s", (login,)).fetchone()[0]
                read, go, out = threading.Event(), threading.Event(), {}

                def verify(*args):
                    read.set()
                    go.wait(10)
                    return real(*args)

                def sign_in():
                    from fastapi.testclient import TestClient
                    out["login"] = TestClient(self.api.app).post("/api/auth/login", json={"username": login, "password": PW}).status_code

                def admin():
                    out["admin"] = self.req("platform-admin", "POST", f"/api/admin/users/{uid}/{act}", json={"confirm": login, **extra}).status_code
                with mock.patch.object(self.auth, "verify_password", verify):
                    t1, t2 = threading.Thread(target=sign_in), threading.Thread(target=admin)
                    t1.start()
                    self.assertTrue(read.wait(10))
                    t2.start()
                    # 看到管理请求真的在等数据库锁，才放登录往下走
                    waiting, end = False, time.monotonic() + 5
                    while not waiting and t2.is_alive() and time.monotonic() < end:
                        waiting = self.su.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                                                  "AND wait_event_type = 'Lock'").fetchone()[0] > 0
                        time.sleep(0.02)
                    go.set()
                    t1.join(10)
                    t2.join(10)
                self.assertTrue(waiting)
                self.assertEqual(out, {"login": 200, "admin": 200})
                self.assertEqual(self.su.execute("SELECT count(*) FROM auth_session WHERE user_id = %s", (uid,)).fetchone()[0], 0)

    # ---------- 保持登录：勾了 30 天、不勾 12 小时；改密码 / 停用立刻失效 ----------
    def test_remember_login(self):
        a = self.new_agent("zz-t5-keep")
        self.req("platform-admin", "POST", f"/api/admin/agents/{a['id']}/users",
                 json={"login": "zz-t5-keep-u", "display_name": "x", "password": PW})

        def login(remember=None):
            self.client.cookies.clear()
            body = {"username": "zz-t5-keep-u", "password": PW, **({} if remember is None else {"remember": remember})}
            r = self.client.post("/api/auth/login", json=body)
            self.assertEqual(r.status_code, 200, r.text)
            tok = r.cookies.get(self.auth.COOKIE)
            secs = self.su.execute("SELECT extract(epoch FROM expires_at - now()) FROM auth_session WHERE token_hash = %s",
                                   (self.auth.token_hash(tok),)).fetchone()[0]
            return tok, float(secs), r.headers["set-cookie"]
        for remember, want in ((None, 12 * 3600), (False, 12 * 3600), (True, 30 * 86400)):
            with self.subTest(remember=remember):
                tok, secs, cookie = login(remember)
                self.assertAlmostEqual(secs, want, delta=60)
                self.assertIn(f"Max-Age={want}", cookie)
                self.assertNotIn(PW, cookie)
                self.assertEqual(self.last_audit("auth.login")[10], {"remember": bool(remember)})
        keep, _, _ = login(True)
        other, _, _ = login(True)
        # 改密码：这台设备留着，别的保持登录的会话立刻失效
        r = self.req(None, "POST", "/api/auth/password", tok=other,
                     json={"old_password": PW, "new_password": PW + "-new"})
        self.assertEqual((r.status_code, r.json()["sessions_revoked"]), (200, 4), r.text)   # 循环里 3 个 + keep
        # 改密码这台换了新令牌、到期时间不变（还是 30 天）；旧令牌和别的会话都作废
        new = r.cookies.get(self.auth.COOKIE)
        self.assertTrue(new and new != other)
        self.assertAlmostEqual(int(r.headers["set-cookie"].split("Max-Age=")[1].split(";")[0]), 30 * 86400, delta=60)
        for tok, code in ((keep, 401), (other, 401), (new, 200)):
            self.assertEqual(self.req(None, "GET", "/api/auth/me", tok=tok).status_code, code)
        # 停用账号：剩下的 30 天会话也立刻失效
        uid = self.su.execute("SELECT id FROM users WHERE login = 'zz-t5-keep-u'").fetchone()[0]
        r = self.req("platform-admin", "POST", f"/api/admin/users/{uid}/disable", json={"confirm": "zz-t5-keep-u"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.req(None, "GET", "/api/auth/me", tok=new).status_code, 401)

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
        # 服务商管理员：看不到别的服务商的记录，即使带 agent_id 参数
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
                self.assertNotIn("models_own", me["caps"])   # 开关 AGENT_MODELS 关着不出这一格（P2-06b）
                self.assertNotIn("automation", me["caps"])   # 开关 AUTOMATION_RULES 关着也一样（自动化 A 期 R4）
                for f, row_ in EXPECTED.items():
                    if f in ("models_own", "automation"):
                        continue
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
        # 具体口径：lab（无锡实验室管理员）看到本站告警确认和账号操作，看不到本站的换服务商 / 登记审核和别的站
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
        # 服务商管理员：只能在本服务商的站（实验台、冷站属于无锡示例服务商；st-demo-01 属于直营）
        self.mk("agent_demo", "zz-t5-ag1", "st-lab-01", "site_manager")
        self.mk("agent_demo", "zz-t5-ag2", "st-demo-01", "viewer", status=403)          # 服务商甲给别人的站授权 → 403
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
        got = {u["login"]: u for u in self.req("zz-t5-sm", "GET", "/api/admin/users", params={"page_size": 100}).json()["items"]}
        self.assertIn("zz-t5-l1", got)
        self.assertTrue(got["zz-t5-l1"]["manageable"])
        self.assertFalse(got["zz-t5-sm"]["manageable"])            # 自己
        self.assertNotIn("agent_demo", got)                        # 服务商管理员不在客户的账号列表里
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
        t3 = ok.cookies.get(self.auth.COOKIE)   # 这台换了新令牌，旧令牌和其他会话都清掉
        self.assertEqual(self.req("x", "GET", "/api/auth/me", tok=t3).status_code, 200)
        self.assertEqual(self.req("x", "GET", "/api/auth/me", tok=t1).status_code, 401)
        self.assertEqual(self.req("x", "GET", "/api/auth/me", tok=t2).status_code, 401)
        t1 = t3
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

    def test_grant_cap_restore(self):
        from newco import authz
        out = self.mk("zz-t5-sm", "zz-t5-cap2", "st-demo-01", "viewer")
        gid = out["grant"]["id"]
        self.assertEqual(self.req("zz-t5-sm", "POST", f"/api/admin/grants/{gid}/revoke", json={"confirm": "zz-t5-cap2"}).status_code, 200)
        n = self.su.execute("SELECT count(*) FROM user_scopes WHERE station_id = %s AND role = ANY(%s) AND "
                            "(expires_at IS NULL OR expires_at > now())", (self.sid["st-demo-01"], list(authz.PROJECT_ROLES))).fetchone()[0]
        old, authz.MAX_GRANTS_PER_STATION = authz.MAX_GRANTS_PER_STATION, n
        try:   # 改到期日恢复已撤销的授权也占配额
            r = self.req("zz-t5-sm", "PATCH", f"/api/admin/grants/{gid}", json={"expires_at": "2099-01-01T00:00:00+08:00"})
            self.assertEqual(r.status_code, 409, r.text)
        finally:
            authz.MAX_GRANTS_PER_STATION = old
        r = self.req("zz-t5-sm", "PATCH", f"/api/admin/grants/{gid}", json={"expires_at": "2099-01-01T00:00:00+08:00"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_readonly_login_writes(self):
        for method, path, body in (("POST", "/api/alarms/ack", {"ids": [1]}), ("POST", "/api/alarms/1/ack", {}),
                                   ("POST", "/api/sites/st-demo-01/ai/feedback", {}),
                                   ("POST", "/api/admin/applications/1/approve", {}),
                                   ("POST", "/api/admin/applications/1/reject", {}),
                                   ("POST", "/api/admin/projects/1/agent", {"agent_id": 1}),
                                   ("POST", "/api/admin/users", {}), ("PATCH", "/api/admin/grants/1", {})):
            with self.subTest(path=path):
                r = self.req("demo-admin", method, path, json=body)
                self.assertEqual((r.status_code, r.json().get("detail")), (403, "read-only account"))
        self.assertEqual(self.req("demo-admin", "GET", "/api/admin/projects?page_size=100").status_code, 200)

    def test_access_agent_granter(self):
        self.mk("agent_demo", "zz-t5-agv", "st-lab-01", "viewer")
        name = self.su.execute("SELECT a.name FROM agent a JOIN user_scopes us ON us.agent_id = a.id JOIN users u ON u.id = us.user_id "
                               "WHERE u.login = 'agent_demo' AND us.role = 'agent_admin'").fetchone()[0]
        acc = self.req("lab", "GET", "/api/stations/st-lab-01/access").json()["access"]
        self.assertEqual(next(a for a in acc if a.get("login") == "zz-t5-agv")["granted_by"], name)
        acc = self.req("platform-admin", "GET", "/api/stations/st-lab-01/access").json()["access"]
        self.assertEqual(next(a for a in acc if a.get("login") == "zz-t5-agv")["granted_by"], "agent_demo")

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


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ProjectsDbTest(AdminDbTest):
    """第 10 段：99f-project.sql + 登记 / 审核 / 换服务商 / 项目列表。"""
    CUSTOMERS = ("demo-admin", "lab", "demo-operator", "viewer")

    def submit(self, who="agent_demo", status=201, **kw):
        body = {"customer_name": "zz-t5 客户甲", "address": "江苏省无锡市新吴区长江路 7 号 zz-t5", "project_name": "zz-t5 一号空压站",
                "station_type": "air_compressor", "contact_name": "李四", "contact_phone": "13900000000", "city_code": "320200", **kw}
        r = self.req(who, "POST", "/api/admin/applications", json=body)
        self.assertEqual(r.status_code, status, f"{who}: {r.text}")
        return r.json()

    def agent_id(self, code):
        return self.su.execute("SELECT id FROM agent WHERE code = %s", (code,)).fetchone()[0]

    def demo_agent(self):
        return self.su.execute("SELECT agent_id FROM user_scopes WHERE role = 'agent_admin' AND user_id = "
                               "(SELECT id FROM users WHERE login = 'agent_demo')").fetchone()[0]

    def test_submit_scope_and_flags(self):
        mine = self.demo_agent()
        other = self.new_agent("zz-t5-p1")["id"]
        a = self.submit(credit_code=CREDIT)                               # 只管一个服务商：可省 agent_id
        self.assertEqual((a["agent_id"], a["status"], a["city_code"]), (mine, "pending", "320200"))
        self.assertEqual(a["flags"]["city_source"], "address")
        self.submit(agent_id=other, status=403)                           # 服务商管理员不能以别家提交
        for who in self.CUSTOMERS:                                        # 客户侧：登记 / 列表 / 详情一律 403
            with self.subTest(who=who):
                self.submit(who, status=403)
                self.assertEqual(self.req(who, "GET", "/api/admin/applications").status_code, 403)
                self.assertEqual(self.req(who, "GET", f"/api/admin/applications/{a['id']}").status_code, 403)
        direct = self.agent_id("ag-direct")
        b = self.submit("platform-admin", agent_id=direct, credit_code=CREDIT, address="上海市浦东新区张江路 1 号",
                        project_name="zz-t5 直营冷站", station_type="chiller", city_code="310100")
        self.assertFalse(b["flags"]["cross_region"])                      # 直营不判跨区
        dups = b["flags"]["duplicates"]                                   # 平台看得到命中的是哪条在审登记
        hit = next(x for x in dups if x["kind"] == "application" and x["id"] == a["id"])
        self.assertEqual(hit["level"], "strong")
        self.assertIn("zz-t5 客户甲", hit["name"])
        c = self.submit("platform-admin", agent_id=other, address="江苏省常州市武进区 zz-t5 路 1 号",
                        project_name="zz-t5 跨区站", city_code="320400")
        self.assertTrue(c["flags"]["cross_region"])                       # 常州不在 无锡 / 苏州 里（按市判）
        body = {"agent_id": other, "customer_name": "zz-t5 旧客户端", "address": "江苏省无锡市新吴区 zz-t5", "project_name": "zz-t5 旧",
                "station_type": "air_compressor"}
        r = self.req("platform-admin", "POST", "/api/admin/applications", json=body)   # P1-04：旧客户端不带市 → 422，不入库
        self.assertEqual((r.status_code, r.json()["code"]), (422, "validation_failed"), r.text)
        self.submit("platform-admin", agent_id=other, address="江阴市澄江街道 zz-t5", city_code="320000", status=400)   # 省级码不在市字典
        d = self.submit("platform-admin", agent_id=other, address="江阴市澄江街道 zz-t5", city_code="320200",
                        project_name="zz-t5 手选市")
        self.assertEqual((d["city_code"], d["flags"]["city_source"], d["flags"]["cross_region"]), ("320200", "manual", False))
        # 服务商看自己的单子：被别家登记命中时只显示提示，不给对方名称
        e = self.submit(address="江苏省无锡市新吴区长江路7号zz-t5 二期", project_name="zz-t5 二期", credit_code=CREDIT)
        self.assertEqual(e["flags"]["duplicate_hint"], "与已有项目疑似重复")
        self.assertNotIn("duplicates", e["flags"])
        self.assertNotIn("直营冷站", self.req("agent_demo", "GET", f"/api/admin/applications/{e['id']}").text)
        got = {x["id"] for x in self.req("agent_demo", "GET", "/api/admin/applications", params={"page_size": 100}).json()["items"]}
        self.assertIn(a["id"], got)
        self.assertNotIn(b["id"], got)
        self.assertEqual(self.req("agent_demo", "GET", f"/api/admin/applications/{b['id']}").status_code, 403)
        self.assertIsNotNone(self.last_audit("project.submit", target_id=str(a["id"])))

    def test_city_selected_wins_and_mismatch(self):
        """P1-04 / 问题 21 按建议 A：以所选为准入库并建站，记 city_mismatch + address_city，跨区两个市都算；服务商也看得到这两项。"""
        other = self.new_agent("zz-t5-p104")["id"]   # 新服务商负责无锡 / 苏州
        a = self.submit("platform-admin", agent_id=other, address="江苏省常州市武进区 zz-t5 路 2 号", city_code="320200",
                        project_name="zz-t5 不一致站")
        self.assertEqual((a["city_code"], a["flags"]["city_mismatch"], a["flags"]["address_city"], a["flags"]["city_source"]),
                         ("320200", True, "320400", "manual"))
        self.assertTrue(a["flags"]["cross_region"])                       # 所选无锡在区内，地址常州不在 → 跨区
        self.assertTrue(self.last_audit("project.submit", target_id=str(a["id"]))[10]["city_mismatch"])
        row = self.su.execute("SELECT city_code, flags->>'city_mismatch' FROM project_application WHERE id = %s", (a["id"],)).fetchone()
        self.assertEqual(row, ("320200", "true"))
        mine = self.submit(address="江苏省常州市武进区 zz-t5 路 3 号", project_name="zz-t5 不一致站乙")   # 服务商自己的单子
        got = self.req("agent_demo", "GET", f"/api/admin/applications/{mine['id']}").json()["flags"]
        self.assertEqual((got["city_mismatch"], got["address_city"]), (True, "320400"))
        out = self.req("platform-admin", "POST", f"/api/admin/applications/{a['id']}/approve", json=LIC).json()
        self.assertEqual(self.su.execute("SELECT city_code FROM station WHERE id = %s", (out["station_id"],)).fetchone()[0], "320200")
        same = self.submit("platform-admin", agent_id=other, address="江苏省苏州市吴中区 zz-t5", city_code="320500",
                           project_name="zz-t5 一致站")
        self.assertEqual((same["flags"]["city_mismatch"], same["flags"]["cross_region"], same["flags"]["city_source"]),
                         (False, False, "address"))
        # 地址解析接口：平台 / 服务商可用，客户侧 403
        r = self.req("agent_demo", "GET", "/api/admin/applications/resolve-city", params={"address": "江苏省常州市武进区"})
        self.assertEqual((r.status_code, r.json()), (200, {"city_code": "320400"}))
        r = self.req("platform-admin", "GET", "/api/admin/applications/resolve-city", params={"address": "江阴市澄江街道"})
        self.assertEqual(r.json(), {"city_code": None})
        for who in self.CUSTOMERS:
            with self.subTest(who=who):
                self.assertEqual(self.req(who, "GET", "/api/admin/applications/resolve-city",
                                          params={"address": "江苏省无锡市"}).status_code, 403)

    def test_approve_reject_withdraw(self):
        mine = self.demo_agent()
        a = self.submit(credit_code=CREDIT)
        for who in ("agent_demo", *self.CUSTOMERS):                        # 审核只有平台
            with self.subTest(who=who):
                self.assertEqual(self.req(who, "POST", f"/api/admin/applications/{a['id']}/approve", json=LIC).status_code, 403)
        r = self.req("platform-admin", "POST", f"/api/admin/applications/{a['id']}/approve", json={"comment": "资料齐全", **LIC})
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        self.assertEqual((out["status"], out["review_comment"]), ("approved", "资料齐全"))
        st = self.su.execute("SELECT s.code, s.agent_id, s.station_type, s.city_code, t.credit_code, t.name, o.kind "
                             "FROM station s JOIN tenant t ON t.id = s.tenant_id JOIN org_unit o ON o.id = s.org_unit_id "
                             "WHERE s.id = %s", (out["station_id"],)).fetchone()
        self.assertRegex(st[0], r"^st-[0-9a-f]{8}$")
        self.assertEqual(st[1:], (mine, "air_compressor", "320200", CREDIT, "zz-t5 客户甲", "factory"))
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/applications/{a['id']}/approve",
                                  json=LIC).status_code, 409)                # 不能审两次
        # 同信用代码第二张通过 → 复用客户
        b = self.submit(project_name="zz-t5 二号站", credit_code=CREDIT, address="江苏省无锡市锡山区 zz-t5 路")
        out2 = self.req("platform-admin", "POST", f"/api/admin/applications/{b['id']}/approve", json=LIC).json()
        self.assertEqual(out2["tenant_id"], out["tenant_id"])
        self.assertTrue(self.last_audit("project.approve", target_id=str(b["id"]))[10]["tenant_reused"])
        # 服务商能看到自己的项目和审核意见
        self.assertEqual(self.req("agent_demo", "GET", f"/api/admin/applications/{a['id']}").json()["review_comment"], "资料齐全")
        self.assertEqual(self.req("agent_demo", "GET", f"/api/admin/projects/{out['station_id']}").status_code, 200)
        # 驳回：要意见 + confirm
        c = self.submit(project_name="zz-t5 驳回站", address="江苏省无锡市滨湖区 zz-t5 路")
        url = f"/api/admin/applications/{c['id']}/reject"
        self.assertEqual(self.req("platform-admin", "POST", url, json={"confirm": "zz-t5 驳回站"}).status_code, 400)
        self.assertEqual(self.req("platform-admin", "POST", url, json={"comment": "地址不全"}).status_code, 400)
        r = self.req("platform-admin", "POST", url, json={"comment": "地址不全", "confirm": "zz-t5 驳回站"})
        self.assertEqual(r.json()["status"], "rejected")
        self.assertEqual(self.req("agent_demo", "GET", f"/api/admin/applications/{c['id']}").json()["review_comment"], "地址不全")
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/applications/{c['id']}/approve", json=LIC).status_code, 409)
        # 撤回
        d = self.submit(project_name="zz-t5 撤回站", address="江苏省无锡市梁溪区 zz-t5 路")
        self.assertEqual(self.req("agent_demo", "POST", f"/api/admin/applications/{d['id']}/withdraw").json()["status"], "withdrawn")
        self.assertEqual(self.req("agent_demo", "POST", f"/api/admin/applications/{d['id']}/withdraw").status_code, 409)
        # api 账号不能绕过函数直接置 approved（CHECK 兜底）
        with self.pool.connection() as conn, self.assertRaises(self.psycopg.errors.CheckViolation):
            conn.execute("UPDATE project_application SET status = 'approved' WHERE id = %s", (d["id"],))

    def test_approve_concurrent(self):
        import threading
        a = self.submit(project_name="zz-t5 并发站", address="江苏省无锡市惠山区 zz-t5 路")
        reviewer = self.su.execute("SELECT id FROM users WHERE login = 'platform-admin'").fetchone()[0]
        c1 = self.psycopg.connect(DSN)
        c2 = self.psycopg.connect(DSN, autocommit=True)
        try:
            c1.execute("SET ROLE newco_api")
            c2.execute("SET ROLE newco_api")
            c1.execute("SELECT * FROM approve_project_application(%s, %s, NULL, '2026-01-01', '2026-12-31')", (a["id"], reviewer))   # 持锁未提交
            err = []

            def second():
                try:
                    c2.execute("SELECT * FROM approve_project_application(%s, %s, NULL, '2026-01-01', '2026-12-31')", (a["id"], reviewer))
                except Exception as e:   # noqa: BLE001
                    err.append(e)
            t = threading.Thread(target=second)
            t.start()
            t.join(1.0)
            self.assertTrue(t.is_alive())          # 第二个在等行锁
            c1.commit()
            t.join(10)
            self.assertEqual(len(err), 1)
            self.assertIsInstance(err[0], self.psycopg.errors.ObjectNotInPrerequisiteState)
        finally:
            c1.close()
            c2.close()
        self.assertEqual(self.su.execute("SELECT count(*) FROM project_application WHERE id = %s AND status = 'approved'",
                                         (a["id"],)).fetchone()[0], 1)

    def test_change_agent_and_projects_scope(self):
        mine = self.demo_agent()
        a = self.submit()
        sid = self.req("platform-admin", "POST", f"/api/admin/applications/{a['id']}/approve", json=LIC).json()["station_id"]
        code = self.su.execute("SELECT code FROM station WHERE id = %s", (sid,)).fetchone()[0]
        other = self.new_agent("zz-t5-p2")["id"]
        url = f"/api/admin/projects/{sid}/agent"
        for who in ("agent_demo", *self.CUSTOMERS):
            with self.subTest(who=who):
                self.assertEqual(self.req(who, "POST", url, json={"agent_id": other, "confirm": code}).status_code, 403)
        self.assertEqual(self.req("platform-admin", "POST", url, json={"agent_id": other}).status_code, 400)   # 没 confirm
        r = self.req("platform-admin", "POST", url, json={"agent_id": other, "confirm": code})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["agent"]["id"], other)
        d = self.last_audit("project.change_agent", target_id=str(sid))[10]
        self.assertEqual((d["from_agent_id"], d["to_agent_id"]), (mine, other))
        self.assertEqual(self.req("agent_demo", "GET", f"/api/admin/projects/{sid}").status_code, 403)   # 原服务商立即看不到
        self.assertEqual(d["applications_moved"], 1)
        self.assertEqual(self.su.execute("SELECT agent_id FROM project_application WHERE id = %s", (a["id"],)).fetchone()[0], other)
        self.assertEqual(self.req("agent_demo", "GET", f"/api/admin/applications/{a['id']}").status_code, 403)   # 登记单跟着走
        self.assertNotIn(a["id"], [x["id"] for x in self.req("agent_demo", "GET", "/api/admin/applications", params={"page_size": 100}).json()["items"]])
        self.assertNotIn(sid, [p["id"] for p in self.req("agent_demo", "GET", "/api/admin/projects?page_size=100").json()["items"]])
        # 旧接口 PUT 挂站：从非直营服务商改挂也要 confirm（第 5 段遗留）
        put = f"/api/admin/agents/{mine}/stations/{sid}"
        self.assertEqual(self.req("platform-admin", "PUT", put).status_code, 400)
        self.assertEqual(self.req("platform-admin", "PUT", put, json={"confirm": code}).status_code, 200)
        r = self.req("agent_demo", "GET", f"/api/admin/projects/{sid}")             # 新服务商打开详情：200，带登记单
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["application"]["id"], a["id"])
        # 项目列表范围：平台全部；服务商本服务商；客户侧本租户 / 本项目，字段裁剪
        allp = {p["id"]: p for p in self.req("platform-admin", "GET", "/api/admin/projects?page_size=100").json()["items"]}
        self.assertIn(sid, allp)
        self.assertIn("application_id", allp[sid])
        ag = {p["id"] for p in self.req("agent_demo", "GET", "/api/admin/projects?page_size=100").json()["items"]}
        self.assertEqual(ag, {s for s, in self.su.execute("SELECT id FROM station WHERE agent_id = %s", (mine,)).fetchall()})
        f = {p["id"] for p in self.req("platform-admin", "GET", f"/api/admin/projects?agent_id={mine}&page_size=100").json()["items"]}
        self.assertEqual(f, ag)
        for who in self.CUSTOMERS:
            with self.subTest(who=who):
                r = self.req(who, "GET", "/api/admin/projects?page_size=100")
                self.assertEqual(r.status_code, 200)
                ps = r.json()["items"]
                self.assertNotIn(sid, [p["id"] for p in ps])                   # 新客户的站：别的租户看不到
                for p in ps:
                    self.assertNotIn("application_id", p)
                    self.assertNotIn("city_code", p)
                    self.assertEqual(set(p["agent"]), {"name", "contact_name", "contact_phone"})
                    self.assertIn(p["status"], ("pending", "online", "offline"))
                self.assertEqual(self.req(who, "GET", f"/api/admin/projects/{sid}").status_code, 403)
        v = {p["id"] for p in self.req("viewer", "GET", "/api/admin/projects?page_size=100").json()["items"]}
        vis = set(self.req("viewer", "GET", "/api/stations").json()["stations"] and
                  [s["id"] for s in self.req("viewer", "GET", "/api/stations").json()["stations"]])
        self.assertEqual(v, vis)                                                # 巡查员 = 自己持有角色的站
        self.assertEqual(self.req("platform-admin", "GET", "/api/admin/projects/99999999").status_code, 404)
        self.assertEqual(self.req("viewer", "GET", "/api/admin/projects/99999999").status_code, 403)


for _name in dir(AdminDbTest):   # 第 5 段的用例不在这里重跑（本类各用例留下的审计行会干扰按行比对的范围测试）
    if _name.startswith("test_") and _name not in ProjectsDbTest.__dict__:
        setattr(ProjectsDbTest, _name, None)


class LedgerDbTest(AdminDbTest):
    """第 15 段：99h-retention.sql + 设备台账 / 网关状态只读列表 + 改保留天数。"""
    test_six_roles_audit_scope = None   # 基类这条按固定 target_id 播种审计行（只追加表），同库重跑会撞上一次的行

    def ids(self, who, path, key):
        path += ("&" if "?" in path else "?") + "page_size=100"
        r = self.req(who, "GET", path)
        self.assertEqual(r.status_code, 200, f"{who} {path}: {r.text}")
        return {x["project"]["id"] for x in r.json()[key]}, r.json()

    def test_devices_gateways_scope(self):
        projects = {who: {p["id"] for p in self.req(who, "GET", "/api/admin/projects?page_size=100").json()["items"]} for who in SIX}
        all_dev, _ = self.ids("platform-admin", "/api/admin/devices", "items")
        self.assertTrue(all_dev)
        for who in SIX:
            for path, key in (("/api/admin/devices", "items"), ("/api/admin/gateways", "items")):
                seen, body = self.ids(who, path, key)
                self.assertLessEqual(seen, projects[who], f"{who} {path} 越出项目范围")
                for x in body[key]:
                    self.assertNotIn("config", x)
                    self.assertNotIn("token", x)
            for m in ("POST", "PUT", "DELETE"):   # 一期没有任何写接口
                self.assertIn(self.req(who, m, "/api/admin/devices").status_code, (403, 404, 405))   # 403 = 写请求来源校验先拦
        _, body = self.ids("platform-admin", "/api/admin/devices?kind=meter", "items")
        self.assertTrue(all(d["kind"] == "meter" for d in body["items"]))
        _, g = self.ids("platform-admin", "/api/admin/gateways", "items")
        self.assertEqual(sum(g["counts"].values()), len(g["items"]))
        self.assertTrue(all(x["status"] in ("online", "offline", "pending") for x in g["items"]))
        _, off = self.ids("platform-admin", "/api/admin/gateways?status=offline", "items")
        self.assertEqual(len(off["items"]), g["counts"]["offline"])
        sid = next(iter(projects["viewer"]))
        seen, _ = self.ids("viewer", f"/api/admin/devices?station_id={sid}", "items")
        self.assertLessEqual(seen, {sid})
        other = next(iter(all_dev - projects["viewer"]), None)
        if other is not None:   # 带别人的 station_id 也只得到空列表（范围先过滤）
            seen, _ = self.ids("viewer", f"/api/admin/devices?station_id={other}", "items")
            self.assertEqual(seen, set())

    def test_retention(self):
        st = self.su.execute("SELECT s.id, s.code, s.tenant_id FROM station s ORDER BY s.id LIMIT 1").fetchone()
        try:
            self.assertEqual(self.req("platform-admin", "GET", f"/api/admin/projects/{st[0]}").json()["retention_days"], 90)
            url = f"/api/admin/projects/{st[0]}/retention"
            for who in ("agent_demo", "demo-admin", "lab", "demo-operator", "viewer"):
                self.assertEqual(self.req(who, "PATCH", url, json={"days": 180, "confirm": st[1]}).status_code, 403, who)
            self.assertEqual(self.req("platform-admin", "PATCH", url, json={"days": 180}).status_code, 400)
            self.assertEqual(self.req("platform-admin", "PATCH", url, json={"days": 89, "confirm": st[1]}).status_code, 422)
            r = self.req("platform-admin", "PATCH", url, json={"days": 180, "confirm": st[1]})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["retention_days"], 180)
            a = self.last_audit("tenant.retention")
            self.assertEqual((a[8], a[9], a[10]["from_days"], a[10]["to_days"]), (st[0], st[2], 90, 180))
            with self.assertRaises(self.psycopg.errors.CheckViolation):
                self.su.execute("UPDATE tenant SET raw_retention_days = 30 WHERE id = %s", (st[2],))
        finally:
            self.su.execute("UPDATE tenant SET raw_retention_days = 90 WHERE id = %s", (st[2],))

    def test_station_address(self):
        """改项目地址（开关 ADMIN_STATION_ADDRESS_EDIT）：平台 / 本服务商可改，只改 station，不动 tenant.address；相同值不写不记审计。"""
        S, D = self.sid["st-lab-01"], self.sid["st-demo-01"]   # S 属无锡示例服务商（agent_demo 管），D 属直营
        old = {i: self.su.execute("SELECT s.address, s.city_code, t.address FROM station s JOIN tenant t ON t.id = s.tenant_id "
                                  "WHERE s.id = %s", (i,)).fetchone() for i in (S, D)}
        url = lambda i: f"/api/admin/projects/{i}/address"   # noqa: E731
        body = {"address": "  江苏省无锡市新吴区长江路 9 号 zz-t5  ", "city_code": "320200"}
        n = lambda: self.su.execute("SELECT count(*) FROM audit_log WHERE action = 'station.address'").fetchone()[0]   # noqa: E731
        priv = lambda t, col: self.su.execute("SELECT has_column_privilege('newco_api', %s, %s, 'UPDATE')", (t, col)).fetchone()[0]   # noqa: E731
        self.assertEqual((priv("station", "address"), priv("station", "city_code"), priv("tenant", "address"), priv("station", "code")),
                         (True, True, False, False))   # 迁移 99zza 只放开这两列（name 由 99zzm 放开）
        try:
            with mock.patch.dict(os.environ, {"ADMIN_STATION_ADDRESS_EDIT": "0"}):
                self.assertEqual(self.req("platform-admin", "PATCH", url(S), json=body).status_code, 404)
                self.assertEqual(self.req("platform-admin", "PATCH", url(S), json={"x": 1}).status_code, 404)   # 关时请求体不对也是 404
                self.assertNotIn("station_address_edit", self.req("platform-admin", "GET", "/api/admin/me").json()["features"])
            with mock.patch.dict(os.environ, {"ADMIN_STATION_ADDRESS_EDIT": "1"}):
                self.assertTrue(self.req("platform-admin", "GET", "/api/admin/me").json()["features"]["station_address_edit"])
                for who in ("lab", "demo-operator", "viewer", "demo-admin"):   # 客户侧 / 只读账号
                    self.assertEqual(self.req(who, "PATCH", url(S), json=body).status_code, 403, who)
                self.assertEqual(self.req("agent_demo", "PATCH", url(D), json=body).status_code, 403)   # 别的服务商（直营）的项目
                self.assertEqual(self.req("agent_demo", "PATCH", url(999999), json=body).status_code, 403)
                self.assertEqual(self.req("platform-admin", "PATCH", url(999999), json=body).status_code, 404)
                for bad in ({**body, "city_code": "320000"}, {**body, "city_code": "x"}, {**body, "address": "   "}, {**body, "address": "无锡"},
                            {**body, "address": "江苏省无锡市\n长江路"}, {**body, "address": "江苏省无锡市\u2028长江路"}, {**body, "address": "无" * 201}):
                    self.assertEqual(self.req("platform-admin", "PATCH", url(S), json=bad).status_code, 400, bad)
                self.assertEqual(self.req("platform-admin", "PATCH", url(S), json={**body, "tenant": "x"}).status_code, 422)
                before = n()
                r = self.req("platform-admin", "PATCH", url(S), json=body)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual((r.json()["address"], r.json()["city_code"]), ("江苏省无锡市新吴区长江路 9 号 zz-t5", "320200"))
                a = self.last_audit("station.address")
                self.assertEqual((a[1], a[5], a[6], a[8]), ("platform-admin", "station", str(S), S))
                self.assertEqual(a[10], {"station_code": "st-lab-01", "from_address": old[S][0], "to_address": "江苏省无锡市新吴区长江路 9 号 zz-t5",
                                         "from_city_code": old[S][1], "to_city_code": "320200"})
                self.assertEqual(n(), before + 1)
                cat = self.req("platform-admin", "GET", "/api/admin/audit", params={"category": "project", "action": "station.address"})
                self.assertEqual(cat.status_code, 200, cat.text)   # 「项目」类别筛得到
                self.assertIn("station.address", [it["action"] for it in cat.json()["items"]])
                self.assertEqual(self.req("platform-admin", "PATCH", url(S), json=body).status_code, 200)   # 相同值：不写、不记
                self.assertEqual(n(), before + 1)
                r = self.req("agent_demo", "PATCH", url(S), json={"address": "江苏省苏州市吴中区木渎镇 1 号 zz-t5", "city_code": "320500"})
                self.assertEqual((r.status_code, r.json()["city_code"]), (200, "320500"), r.text)
                a = self.last_audit("station.address")
                self.assertEqual((a[1], a[7], a[10]["from_city_code"]), ("agent_demo", self.su.execute(
                    "SELECT agent_id FROM station WHERE id = %s", (S,)).fetchone()[0], "320200"))
                self.assertEqual(n(), before + 2)
                for i in (S, D):   # 客户地址不动
                    self.assertEqual(self.su.execute("SELECT t.address FROM station s JOIN tenant t ON t.id = s.tenant_id WHERE s.id = %s",
                                                     (i,)).fetchone()[0], old[i][2])
        finally:
            self.su.execute("UPDATE station SET address = %s, city_code = %s WHERE id = %s", (old[S][0], old[S][1], S))

    def test_station_rename(self):
        """改项目名称：权限、开关同改地址；去空格、必填、最多 100 字、可重名；同值不写不记审计；同名的组织节点一起改；登记单和站码不动。"""
        S, D = self.sid["st-lab-01"], self.sid["st-demo-01"]   # S 归 agent_demo，D 归直营
        q = lambda sql, *a: self.su.execute(sql, a).fetchone()   # noqa: E731
        url = lambda i: f"/api/admin/projects/{i}/name"   # noqa: E731
        n = lambda: q("SELECT count(*) FROM audit_log WHERE action = 'station.rename'")[0]   # noqa: E731
        priv = lambda t, col: q("SELECT has_column_privilege('newco_api', %s, %s, 'UPDATE')", t, col)[0]   # noqa: E731
        self.assertEqual((priv("station", "name"), priv("org_unit", "name"), priv("station", "code"), priv("org_unit", "parent_id"), priv("tenant", "name")),
                         (True, True, False, False, False))   # 迁移 99zzm 只放开这两列
        code, old, ou0, tid, aid = q("SELECT code, name, org_unit_id, tenant_id, agent_id FROM station WHERE id = %s", S)
        dname = q("SELECT name FROM station WHERE id = %s", D)[0]
        # 照登记通过的样子：同名的组织节点，下面只有这一个站
        ou = q("INSERT INTO org_unit (tenant_id, name, kind) VALUES (%s, %s, 'factory') RETURNING id", tid, old)[0]
        ouname = lambda: q("SELECT name FROM org_unit WHERE id = %s", ou)[0]   # noqa: E731
        app = q("INSERT INTO project_application (agent_id, submitted_by, customer_name, address, city_code, project_name, station_type, status, station_id, tenant_id) "
                "SELECT %s, id, 'zz-t5 示例客户', 'zz-t5 示例路 1 号', '320200', %s, 'air_compressor', 'approved', %s, %s FROM users WHERE login = 'agent_demo' RETURNING id",
                aid, old, S, tid)[0]
        kid = None
        try:
            self.su.execute("UPDATE station SET org_unit_id = %s WHERE id = %s", (ou, S))
            with mock.patch.dict(os.environ, {"ADMIN_STATION_ADDRESS_EDIT": "0"}):
                self.assertEqual(self.req("platform-admin", "PATCH", url(S), json={"x": 1}).status_code, 404)
            with mock.patch.dict(os.environ, {"ADMIN_STATION_ADDRESS_EDIT": "1"}):
                before = n()
                for bad, st in (("", 400), ("  \u3000 ", 400), ("长" * 101, 400), ("上\n下", 400), ("a\x00b", 400), ("长" * 401, 422), (None, 422)):
                    self.assertEqual(self.req("platform-admin", "PATCH", url(S), json={"name": bad}).status_code, st, bad)
                self.assertEqual(self.req("platform-admin", "PATCH", url(S), json={"name": "x", "code": "y"}).status_code, 422)
                self.assertEqual(self.req("platform-admin", "PATCH", url(999999), json={"name": "x"}).status_code, 404)
                r = self.req("agent_demo", "PATCH", url(D), json={"name": "zz-t5 越权"})
                self.assertEqual((r.status_code, r.json()["code"]), (403, "out_of_scope"))
                for who in ("demo-admin", "lab", "demo-operator", "viewer"):
                    self.assertEqual(self.req(who, "PATCH", url(S), json={"name": "zz-t5 越权"}).status_code, 403, who)
                self.assertEqual(self.req("platform-admin", "PATCH", url(S), json={"name": f"  {old} "}).status_code, 200)   # 没变
                self.assertEqual((n(), q("SELECT name FROM station WHERE id = %s", S)[0]), (before, old))

                self.assertEqual(self.req("platform-admin", "GET", "/api/overview", params={"station_id": S}).json()["site"]["name"], old)   # 先让看板缓存里有旧名
                r = self.req("agent_demo", "PATCH", url(S), json={"name": "  zz-t5 示范项目  "})
                self.assertEqual((r.status_code, r.json()["name"], r.json()["code"]), (200, "zz-t5 示范项目", code), r.text)
                a = self.last_audit("station.rename")
                self.assertEqual((a[1], a[7], a[8], a[9]), ("agent_demo", aid, S, tid))
                self.assertEqual(a[10], {"station_code": code, "from_name": old, "to_name": "zz-t5 示范项目"})
                self.assertEqual((n(), ouname()), (before + 1, "zz-t5 示范项目"))
                self.assertEqual(q("SELECT project_name FROM project_application WHERE id = %s", app)[0], old)   # 登记单不动
                logs = self.req("platform-admin", "GET", "/api/admin/audit", params={"category": "project", "action": "station.rename"}).json()["items"]
                self.assertEqual(logs[0]["action_name"], "修改项目名称")
                # 列表、看板切换处、总览立即是新名
                items = self.req("platform-admin", "GET", "/api/admin/projects", params={"q": "zz-t5 示范"}).json()["items"]
                self.assertEqual([it["id"] for it in items], [S])
                st = next(x for x in self.req("platform-admin", "GET", "/api/stations").json()["stations"] if x["id"] == S)
                self.assertEqual((st["name"], st["path"][-2:]), ("zz-t5 示范项目", ["zz-t5 示范项目"] * 2))
                self.assertEqual(self.req("platform-admin", "GET", "/api/overview", params={"station_id": S}).json()["site"]["name"], "zz-t5 示范项目")

                self.assertEqual(self.req("platform-admin", "PATCH", url(S), json={"name": dname}).status_code, 200)   # 可以和别的项目重名
                self.assertEqual(ouname(), dname)
                # 节点下面还有下级、还有别的站、或者早就不同名：节点不动
                kid = q("INSERT INTO org_unit (tenant_id, parent_id, name, kind) VALUES (%s, %s, 'zz-t5 下级', 'factory') RETURNING id", tid, ou)[0]
                self.assertEqual(self.req("platform-admin", "PATCH", url(S), json={"name": "zz-t5 二"}).status_code, 200)
                self.assertEqual(ouname(), dname)
                self.su.execute("DELETE FROM org_unit WHERE id = %s", (kid,))
                kid = None
                self.assertEqual(self.req("platform-admin", "PATCH", url(S), json={"name": "zz-t5 三"}).status_code, 200)
                self.assertEqual(ouname(), dname)
                self.su.execute("UPDATE org_unit SET name = 'zz-t5 三' WHERE id = %s", (ou,))
                other = q("INSERT INTO station (tenant_id, org_unit_id, code, name) VALUES (%s, %s, 'zz-t5-rename', 'zz-t5 邻站') RETURNING id", tid, ou)[0]
                try:
                    self.assertEqual(self.req("platform-admin", "PATCH", url(S), json={"name": "zz-t5 四"}).status_code, 200)
                    self.assertEqual(ouname(), "zz-t5 三")
                finally:
                    self.su.execute("DELETE FROM station WHERE id = %s", (other,))
        finally:
            self.su.execute("UPDATE station SET name = %s, org_unit_id = %s WHERE id = %s", (old, ou0, S))
            self.su.execute("DELETE FROM project_application WHERE id = %s", (app,))
            self.su.execute("DELETE FROM org_unit WHERE id = ANY(%s)", ([x for x in (kid, ou) if x],))
            self.api.drop_cached(f"slow:{S}", f"scene-meta:{S}", f"twin-layout:{S}")

    @mock.patch.dict(os.environ, {"ADMIN_STATION_ADDRESS_EDIT": "1"})
    def test_station_edit_agent_changed_while_waiting(self):
        """改地址 / 改名称等行锁时，项目被换给了别的服务商：原服务商 403，什么都不写。"""
        import threading
        S = self.sid["st-lab-01"]
        cur = lambda: self.su.execute("SELECT name, address, city_code, agent_id FROM station WHERE id = %s", (S,)).fetchone()   # noqa: E731
        old, direct = cur(), self.su.execute("SELECT id FROM agent WHERE is_direct").fetchone()[0]
        for path, body in (("name", {"name": "zz-t5 等锁"}), ("address", {"address": "江苏省无锡市新吴区长江路 9 号 zz-t5", "city_code": "320200"})):
            with self.subTest(path), self.psycopg.connect(DSN) as other:
                got = []
                try:
                    other.execute("UPDATE station SET agent_id = %s WHERE id = %s", (direct, S))
                    pid = other.info.backend_pid
                    t = threading.Thread(target=lambda: got.append(self.req("agent_demo", "PATCH", f"/api/admin/projects/{S}/{path}", json=body)))
                    t.start()
                    for _ in range(200):   # 确认请求真的在等这把行锁，再提交
                        if self.su.execute("SELECT count(*) FROM pg_stat_activity WHERE %s = ANY(pg_blocking_pids(pid))", (pid,)).fetchone()[0]:
                            break
                        time.sleep(0.05)
                    else:
                        self.fail("请求没有等在行锁上")
                    other.commit()
                    t.join(10)
                    self.assertEqual((got[0].status_code, got[0].json()["code"]), (403, "out_of_scope"))
                    self.assertEqual(cur(), (*old[:3], direct))
                finally:
                    other.rollback()
                    self.su.execute("UPDATE station SET agent_id = %s WHERE id = %s", (old[3], S))


class AdminMatrixDbTest(AdminDbTest):
    """第 16 段：六角色 × 全部 /api/admin/* 接口越权矩阵（§1.3）。每格断言「放行（≠403）」或「403」；
    所有失败格收集起来一次报出，并把 角色 × 接口 → 实际状态码 打到 stdout。放行的写接口尽量带错的 confirm（400，不改数据）；
    不得不改的用 zz-t5- 前缀，clean() 收拾。tenant_admin 列用非演示账号 zz-t5-mx-ta（demo-admin 在只读名单，另列 RO）。"""
    test_six_roles_audit_scope = None   # 同 LedgerDbTest：基类这条同库重跑会撞上一次的审计行
    COLS = (("P", "platform-admin"), ("AG", "agent_demo"), ("TA", "zz-t5-mx-ta"), ("SM", "lab"),
            ("OP", "demo-operator"), ("VW", "viewer"), ("RO", "demo-admin"))

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        su = cls.su
        cls.ag = dict(su.execute("SELECT code, id FROM agent").fetchall())
        cls.B = su.execute("INSERT INTO agent (code, name) VALUES ('zz-t5-mxb', '矩阵服务商乙') RETURNING id").fetchone()[0]
        cls.S, cls.D = cls.sid["st-lab-01"], cls.sid["st-demo-01"]   # S 属无锡示例服务商、lab 管；D 属直营（「项目 B」）

        def user(login, role, station, tenant="t-demo"):
            uid = su.execute("INSERT INTO users (tenant_id, login, display_name) VALUES (%s, %s, %s) RETURNING id",
                             (tenant, login, login)).fetchone()[0]
            gid = su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) VALUES (%s, %s, %s, %s) "
                             "RETURNING id", (uid, tenant, role, station)).fetchone()[0]
            return uid, gid
        user("zz-t5-mx-ta", "tenant_admin", None)
        cls.tokens["zz-t5-mx-ta"] = cls.session("zz-t5-mx-ta")
        cls.U1, cls.g1 = user("zz-t5-mx-u1", "operator", cls.S)
        cls.U2, cls.g2 = user("zz-t5-mx-u2", "operator", cls.D)

        def submit(who, **kw):
            body = {"customer_name": "zz-t5 矩阵客户", "address": "江苏省无锡市新吴区长江路 9 号 zz-t5", "project_name": "zz-t5 矩阵站",
                    "station_type": "air_compressor", "contact_name": "李四", "contact_phone": "13900000000", "city_code": "320200", **kw}
            cls.client.cookies.clear()
            r = cls.client.request("POST", "/api/admin/applications", json=body, cookies={cls.auth.COOKIE: cls.tokens[who]})
            assert r.status_code == 201, r.text
            return r.json()["id"]
        cls.A1 = submit("agent_demo", project_name="zz-t5 矩阵站甲")
        cls.A2 = submit("platform-admin", agent_id=cls.ag["ag-direct"], project_name="zz-t5 矩阵直营站",
                        address="上海市浦东新区张江路 9 号 zz-t5", station_type="chiller", city_code="310100")

    @mock.patch.dict(os.environ, {"ADMIN_STATION_ADDRESS_EDIT": "1"})   # 改项目地址那一行要开关开着（关时人人 404）
    def test_matrix(self):
        fails, table, rows = [], {}, []
        cols = self.COLS
        allow = ("放行", lambda s: s not in (401, 403, 422) and s < 500)
        deny = ("403", lambda s: s == 403)
        rej = ("400/403", lambda s: s in (400, 403))

        def cell(row, col, who, method, path, want, body=None):
            r = self.req(who, method, path, json=body) if method != "GET" else self.req(who, method, path)
            good = want[1](r.status_code)
            if row not in table:
                table[row] = {}
                rows.append(row)
            table[row][col] = f"{r.status_code}" + ("" if good else "!")
            if not good:
                fails.append(f"{row} | {col}({who}) {method} {path}: expected {want[0]}, got {r.status_code} {r.text[:160]}")
            return r

        projects = {}
        for col, who in cols:
            r = self.req(who, "GET", "/api/admin/projects?page_size=100")
            projects[col] = {p["id"] for p in r.json()["items"]} if r.status_code == 200 else set()
        own = {col: (self.S if self.S in ps else min(ps, default=self.S)) for col, ps in projects.items()}
        code = {v: k for k, v in self.sid.items()}
        S, D, B, A1, A2, U1, g1 = self.S, self.D, self.B, self.A1, self.A2, self.U1, self.g1
        wuxi, direct = self.ag["ag-wuxi-demo"], self.ag["ag-direct"]
        n = [0]

        def login(col):
            n[0] += 1
            return f"zz-t5-mx-c{n[0]}-{col.lower()}"

        R = {"P", "AG", "TA", "SM", "OP", "VW", "RO"}
        # (行名, method, path(col), 放行的列, body(col))
        spec = [
            ("GET me", "GET", lambda c: "/api/admin/me", R, None),
            ("GET agents", "GET", lambda c: "/api/admin/agents", {"P", "AG"}, None),
            ("GET agents/{own}", "GET", lambda c: f"/api/admin/agents/{wuxi if c == 'AG' else B}", {"P", "AG"}, None),
            ("POST agents", "POST", lambda c: "/api/admin/agents", {"P"}, lambda c: {"code": "zz-t5-mxb", "name": "重复"}),
            ("PATCH agents/{id}", "PATCH", lambda c: f"/api/admin/agents/{B if c == 'P' else wuxi}", {"P"},
             lambda c: {"note": "zz-t5 matrix"}),
            ("POST agents/{id}/disable", "POST", lambda c: f"/api/admin/agents/{B}/disable", {"P"}, lambda c: {"confirm": "x"}),
            ("POST agents/{id}/enable", "POST", lambda c: f"/api/admin/agents/{B}/enable", {"P"}, lambda c: {"confirm": "x"}),
            ("PUT agents/{id}/stations/{s}", "PUT", lambda c: f"/api/admin/agents/{B}/stations/{S}", {"P"}, lambda c: {}),
            ("DELETE agents/{id}/stations/{s}", "DELETE", lambda c: f"/api/admin/agents/{direct}/stations/{D}", {"P"},
             lambda c: {}),
            ("POST agents/{id}/users", "POST", lambda c: f"/api/admin/agents/{B}/users", {"P"},
             lambda c: {"login": login(c), "display_name": "x", "password": PW}),
            ("GET audit", "GET", lambda c: "/api/admin/audit", R, None),
            ("GET users", "GET", lambda c: "/api/admin/users", {"P", "AG", "TA", "SM", "RO"}, None),
            ("POST users", "POST", lambda c: "/api/admin/users", {"P", "AG", "TA", "SM"},
             lambda c: {"login": login(c), "display_name": "x", "password": PW, "station_id": S, "role": "operator"}),
            ("POST users/{id}/grants", "POST", lambda c: f"/api/admin/users/{U1}/grants", {"P", "AG", "TA", "SM"},
             lambda c: {"station_id": S, "role": "operator"}),   # 已有同一授权 → 放行的列 409
            ("PATCH grants/{id}", "PATCH", lambda c: f"/api/admin/grants/{g1}", {"P", "AG", "TA", "SM"},
             lambda c: {"expires_at": None}),
            ("POST grants/{id}/revoke", "POST", lambda c: f"/api/admin/grants/{g1}/revoke", {"P", "AG", "TA", "SM"},
             lambda c: {"confirm": "x"}),
            ("POST users/{id}/disable", "POST", lambda c: f"/api/admin/users/{U1}/disable", {"P", "AG", "TA", "SM"},
             lambda c: {"confirm": "x"}),
            ("POST users/{id}/enable", "POST", lambda c: f"/api/admin/users/{U1}/enable", {"P", "AG", "TA", "SM"},
             lambda c: {"confirm": "x"}),
            ("POST users/{id}/reset-password", "POST", lambda c: f"/api/admin/users/{U1}/reset-password",
             {"P", "AG", "TA", "SM"}, lambda c: {"confirm": "x", "password": PW}),
            ("GET stations/{own}/access", "GET", lambda c: f"/api/stations/{code[own[c]]}/access",
             {"P", "AG", "TA", "SM", "RO"}, None),
            ("POST applications", "POST", lambda c: "/api/admin/applications", {"P", "AG"},
             lambda c: {"customer_name": "zz-t5 矩阵客户", "address": "江苏省无锡市新吴区长江路 9 号 zz-t5",
                        "project_name": f"zz-t5 矩阵新登记 {c}", "station_type": "air_compressor", "contact_name": "李四",
                        "contact_phone": "13900000000", "city_code": "320200", **({"agent_id": wuxi} if c == "P" else {})}),
            ("GET applications", "GET", lambda c: "/api/admin/applications", {"P", "AG"}, None),
            ("GET applications/{id}", "GET", lambda c: f"/api/admin/applications/{A1}", {"P", "AG"}, None),
            ("POST applications/{id}/withdraw", "POST", lambda c: f"/api/admin/applications/{A1}/withdraw", {"P", "AG"},
             lambda c: {}),
            ("POST applications/{id}/approve", "POST", lambda c: f"/api/admin/applications/{A1}/approve", {"P"},
             lambda c: {}),   # 不带许可日期 → 平台 400（PROJECT_STAGE_FLOW 关，默认）
            ("POST applications/{id}/reject", "POST", lambda c: f"/api/admin/applications/{A1}/reject", {"P"},
             lambda c: {"comment": "x", "confirm": "x"}),
            ("GET projects", "GET", lambda c: "/api/admin/projects", R, None),
            ("GET projects/{own}", "GET", lambda c: f"/api/admin/projects/{own[c]}", R, None),
            ("POST projects/{s}/agent", "POST", lambda c: f"/api/admin/projects/{own[c]}/agent", {"P"},
             lambda c: {"agent_id": B, "confirm": "x"}),
            ("GET licenses", "GET", lambda c: "/api/admin/licenses", R, None),
            ("GET projects/{own}/license", "GET", lambda c: f"/api/admin/projects/{own[c]}/license", R, None),
            ("POST license/renew", "POST", lambda c: f"/api/admin/projects/{own[c]}/license/renew", {"P"},
             lambda c: {"starts_on": "2027-01-01", "ends_on": "2027-12-31", "confirm": "x"}),
            ("POST license/end-date", "POST", lambda c: f"/api/admin/projects/{own[c]}/license/end-date", {"P"},
             lambda c: {"ends_on": "2027-12-31", "confirm": "x"}),
            ("GET devices", "GET", lambda c: "/api/admin/devices", R, None),
            ("GET gateways", "GET", lambda c: "/api/admin/gateways", R, None),
            ("PATCH projects/{s}/retention", "PATCH", lambda c: f"/api/admin/projects/{own[c]}/retention", {"P"},
             lambda c: {"days": 180, "confirm": "x"}),
            ("PATCH projects/{s}/address", "PATCH", lambda c: f"/api/admin/projects/{own[c]}/address", {"P", "AG"},
             lambda c: {"address": "江苏省无锡市新吴区长江路 9 号", "city_code": "000000"}),   # city_code 不在字典 → 放行的列 400，不改数据
            ("PATCH projects/{s}/name", "PATCH", lambda c: f"/api/admin/projects/{own[c]}/name", {"P", "AG"}, lambda c: {"name": " "}),   # 空名 → 放行的列 400
        ]
        bodies = {}
        for row, method, path, ok, body in spec:
            for col, who in cols:
                r = cell(row, col, who, method, path(col), allow if col in ok else deny, body(col) if body else None)
                bodies[(row, col)] = r

        def keys(o):
            if isinstance(o, dict):
                for k, v in o.items():
                    yield k
                    yield from keys(v)
            elif isinstance(o, list):
                for v in o:
                    yield from keys(v)
        for col, who in cols:   # 字段泄露：客户侧许可不带 note；设备 / 网关一律不带 config / token
            for row in ("GET licenses", "GET projects/{own}/license"):
                r = bodies[(row, col)]
                if col not in ("P", "AG") and r.status_code == 200 and "note" in set(keys(r.json())):
                    fails.append(f"leak | {col}({who}) {row}: 客户侧响应带 note")
            for row in ("GET devices", "GET gateways"):
                r = bodies[(row, col)]
                if r.status_code == 200 and {"config", "token"} & set(keys(r.json())):
                    fails.append(f"leak | {col}({who}) {row}: 带 config / token 字段")

        all_st = projects["P"]
        empty = ("403/空", None)
        for col, who in cols:   # 范围外 station_id：空列表或 403
            if col == "P":
                continue
            other = min(all_st - projects[col], default=None)
            if other is None:
                continue
            for path, key in ((f"/api/admin/devices?station_id={other}", "items"),
                              (f"/api/admin/gateways?station_id={other}", "items"),
                              (f"/api/admin/users?station_id={other}", "items")):
                r = self.req(who, "GET", path)
                good = r.status_code == 403 or (r.status_code == 200 and key in r.json() and not r.json()[key])
                row = f"GET {path.split('?')[0][11:]}?station_id=范围外"
                cell_ok = (empty[0], lambda s, g=good: g)
                if row not in table:
                    table[row] = {}
                    rows.append(row)
                table[row][col] = f"{r.status_code}" + ("" if good else "!")
                if not good:
                    fails.append(f"{row} | {col}({who}) {path}: expected {cell_ok[0]}, got {r.status_code} {r.text[:160]}")

        # (a) 服务商甲碰服务商乙 / 直营的对象
        for row, method, path, body in (
                ("(a) GET agents/{B}", "GET", f"/api/admin/agents/{B}", None),
                ("(a) GET agents/{direct}", "GET", f"/api/admin/agents/{direct}", None),
                ("(a) PATCH agents/{B}", "PATCH", f"/api/admin/agents/{B}", {"note": "x"}),
                ("(a) GET projects/{D}", "GET", f"/api/admin/projects/{D}", None),
                ("(a) GET projects/{D}/license", "GET", f"/api/admin/projects/{D}/license", None),
                ("(a) PATCH projects/{D}/address", "PATCH", f"/api/admin/projects/{D}/address",
                 {"address": "上海市浦东新区张江路 9 号", "city_code": "310100"}),
                ("(a) PATCH projects/{D}/name", "PATCH", f"/api/admin/projects/{D}/name", {"name": "zz-t5 越权"}),
                ("(a) GET applications/{A2 direct}", "GET", f"/api/admin/applications/{A2}", None),
                ("(a) POST applications/{A2}/withdraw", "POST", f"/api/admin/applications/{A2}/withdraw", {}),
                ("(a) POST applications agent_id=direct", "POST", "/api/admin/applications",
                 {"agent_id": direct, "customer_name": "zz-t5 越权", "address": "江苏省无锡市新吴区长江路 9 号 zz-t5",
                  "project_name": "zz-t5 越权", "station_type": "air_compressor", "contact_name": "李四",
                  "contact_phone": "13900000000", "city_code": "320200"}),
                ("(a) POST users @D", "POST", "/api/admin/users",
                 {"login": "zz-t5-mx-a1", "display_name": "x", "password": PW, "station_id": D, "role": "viewer"})):
            cell(row, "AG", "agent_demo", method, path, deny, body)
        for path, key in ((f"/api/admin/devices?station_id={D}", "items"), (f"/api/admin/gateways?station_id={D}", "items"),
                          (f"/api/admin/applications?agent_id={direct}", "items"),
                          (f"/api/admin/projects?agent_id={direct}", "items"),
                          (f"/api/admin/users?station_id={D}", "items")):
            r = self.req("agent_demo", "GET", path)
            good = r.status_code == 403 or (r.status_code == 200 and key in r.json() and not r.json()[key])
            row = f"(a) GET {path[11:]}"
            table[row] = {"AG": f"{r.status_code}" + ("" if good else "!")}
            rows.append(row)
            if not good:
                fails.append(f"{row} | AG: expected 403 或空列表, got {r.status_code} {r.text[:200]}")

        # (b) 项目 A（S）的管理员碰项目 B（D）的账号 / 授权；带正确 confirm，确认是权限挡住而不是 confirm
        for row, method, path, body in (
                ("(b) POST users @D", "POST", "/api/admin/users",
                 {"login": "zz-t5-mx-b1", "display_name": "x", "password": PW, "station_id": D, "role": "operator"}),
                ("(b) POST users/{U1}/grants @D", "POST", f"/api/admin/users/{U1}/grants", {"station_id": D, "role": "viewer"}),
                ("(b) POST users/{U2}/grants @D", "POST", f"/api/admin/users/{self.U2}/grants", {"station_id": D, "role": "viewer"}),
                ("(b) PATCH grants/{g2}", "PATCH", f"/api/admin/grants/{self.g2}", {"expires_at": None}),
                ("(b) POST grants/{g2}/revoke", "POST", f"/api/admin/grants/{self.g2}/revoke", {"confirm": "zz-t5-mx-u2"}),
                ("(b) POST users/{U2}/disable", "POST", f"/api/admin/users/{self.U2}/disable", {"confirm": "zz-t5-mx-u2"}),
                ("(b) POST users/{U2}/reset-password", "POST", f"/api/admin/users/{self.U2}/reset-password",
                 {"confirm": "zz-t5-mx-u2", "password": PW}),
                ("(b) GET stations/{D}/access", "GET", f"/api/stations/{code[D]}/access", None)):
            cell(row, "SM", "lab", method, path, deny, body)
        # (c) 管理员授管理员 / 租户管理员 / 服务商管理员（在自己的站）；后两者角色校验先拦 → 400
        for role, want in (("site_manager", deny), ("tenant_admin", rej), ("agent_admin", rej)):
            cell(f"(c) POST users role={role} @S", "SM", "lab", "POST", "/api/admin/users",
                 want, {"login": f"zz-t5-mx-c-{role[:2]}", "display_name": "x", "password": PW, "station_id": S, "role": role})
            cell(f"(c) POST users/{{U1}}/grants role={role} @S", "SM", "lab", "POST", f"/api/admin/users/{U1}/grants",
                 want, {"station_id": S, "role": role})

        w = max(len(r) for r in rows)
        print("\n" + "matrix".ljust(w) + " " + " ".join(c.rjust(4) for c, _ in cols))
        for r in rows:
            print(r.ljust(w) + " " + " ".join(table[r].get(c, "-").rjust(4) for c, _ in cols))
        self.assertEqual(fails, [], "\n" + "\n".join(fails))
