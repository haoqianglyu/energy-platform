"""代理商层（99b-agent-org.sql + api 可见范围 / 管理接口）数据库集成测试：经 api 的真实中间件和路由，以 newco_api 库账号跑。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_agent_org_db

没设 TEST_DB_DSN 时跳过（scripts/test-db.sh 在服务器上建临时库跑）。
回归：现有账号（viewer / lab / east / demo-admin / platform-admin）可见范围不变；agent_demo 只看到实验台 + 冷站，越权 403；
管理接口只给平台管理员；api 库账号的行级权限只允许新建 agent_admin 授权。测试建的数据用完删除。
"""
import os
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone

DSN = os.environ.get("TEST_DB_DSN")
INIT = Path(__file__).resolve().parents[1] / "deploy" / "db" / "init"
T0 = datetime(2026, 1, 5, 8, 0, tzinfo=timezone(timedelta(hours=8)))
ALL = {"st-demo-01", "st-demo-02", "st-demo-03", "st-lab-01", "st-chiller-01"}
EXPECT = {
    "viewer": {"st-demo-01", "st-chiller-01"},            # 华东一厂（冷站挂在华东一厂下）
    "lab": {"st-lab-01"},
    "east": {"st-demo-01", "st-chiller-01", "st-demo-02"},
    "demo-admin": ALL,
    "platform-admin": ALL,
    "agent_demo": {"st-lab-01", "st-chiller-01"},
}


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AgentOrgDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth
        cls.psycopg, cls.api, cls.auth = psycopg, api, auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        # 测试库不跑 20-roles.sh（角色是集群级的，已存在），补上它对本库的基础授权（与 20-roles.sh 一致）
        cls.su.execute("GRANT USAGE ON SCHEMA public TO newco_api")
        cls.su.execute("GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, ingest_batch, roles "
                       "TO newco_api")
        cls.clean()
        # api 用 newco_api 身份连测试库（行级权限 / 列权限都按线上账号生效）
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)   # 不进 with：不跑 lifespan（不起诊断线程）
        cls.tokens = {}
        for login in [*EXPECT, "demo-operator"]:
            tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                           "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (auth.token_hash(tok), login))
            cls.tokens[login] = tok
        cls.sid = dict(cls.su.execute("SELECT code, id FROM station WHERE tenant_id = 't-demo'").fetchall())

    @classmethod
    def clean(cls):
        c = cls.su
        c.execute("DELETE FROM users WHERE login LIKE 'zz-test-%'")
        c.execute("UPDATE station SET agent_id = NULL WHERE agent_id IN (SELECT id FROM agent WHERE code LIKE 'zz-test-%')")  # 触发器落回直营
        c.execute("DELETE FROM agent WHERE code LIKE 'zz-test-%'")
        c.execute("DELETE FROM alarm WHERE subject = 'zz-test' AND started_at < '2026-02-01'")
        c.execute("DELETE FROM user_scopes WHERE tenant_id = 'zz-test-t2'")
        c.execute("DELETE FROM station WHERE tenant_id = 'zz-test-t2'")
        c.execute("DELETE FROM org_unit WHERE tenant_id = 'zz-test-t2'")
        c.execute("DELETE FROM tenant WHERE id = 'zz-test-t2'")
        c.execute("ALTER TABLE user_scopes DROP CONSTRAINT IF EXISTS zz_test_keep")

    @classmethod
    def tearDownClass(cls):
        cls.clean()
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)",
                       ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
        cls.api.pool = cls._orig_pool
        cls.pool.close()
        cls.su.close()

    def req(self, login, method, path, **kw):
        self.client.cookies.clear()
        return self.client.request(method, path, cookies={self.auth.COOKIE: self.tokens[login]}, **kw)

    def visible(self, login):
        r = self.req(login, "GET", "/api/stations")
        self.assertEqual(r.status_code, 200, r.text)
        return {s["code"] for s in r.json()["stations"]}

    # ---------- 可见范围 ----------
    def test_visible_stations_unchanged_and_agent(self):
        for login, want in EXPECT.items():
            with self.subTest(login=login):
                self.assertEqual(self.visible(login), want)

    def test_agent_demo_forbidden_elsewhere(self):
        for code in ("st-demo-01", "st-demo-02", "st-demo-03"):
            with self.subTest(code=code):
                self.assertEqual(self.req("agent_demo", "GET", f"/api/points?station_id={code}").status_code, 403)
                self.assertEqual(self.req("agent_demo", "GET", f"/api/points?station_id={self.sid[code]}").status_code, 403)
        self.assertEqual(self.req("agent_demo", "GET", "/api/points?station_id=st-lab-01").status_code, 200)
        self.assertEqual(self.req("agent_demo", "GET", "/api/points?station_id=st-chiller-01").status_code, 200)
        self.assertEqual(self.req("agent_demo", "GET", "/api/admin/model-library").status_code, 403)   # 旧 3D 图元模板页；新型号库走 /api/admin/models
        # 第 5 段起代理商管理员能看代理商列表，但只有自己
        r = self.req("agent_demo", "GET", "/api/admin/agents")
        self.assertEqual([a["code"] for a in r.json()["items"]], ["ag-wuxi-demo"])
        self.assertEqual(self.req("agent_demo", "POST", "/api/admin/agents", json={"code": "zz-test-x", "name": "x"}).status_code, 403)
        self.assertEqual(self.req("agent_demo", "GET", "/api/alarms?station_id=st-demo-02").status_code, 403)

    def test_me_agent_scope(self):
        me = self.req("agent_demo", "GET", "/api/auth/me").json()
        self.assertEqual(me["roles"], ["agent_admin"])
        self.assertEqual(me["scopes"][0]["kind"], "agent")
        self.assertIn("示例代理商（无锡）", me["scopes"][0]["label"])
        v = self.req("viewer", "GET", "/api/auth/me").json()
        self.assertEqual([s["kind"] for s in v["scopes"]], ["org_unit"])
        self.assertNotIn("agent", v["scopes"][0])

    def test_ack_roles(self):
        ins = ("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at, ended_at) "
               "VALUES ('t-demo', %s, 'gateway_offline', 'zz-test', 'warning', 't', %s, %s) RETURNING id")
        lab = self.su.execute(ins, (self.sid["st-lab-01"], T0, T0 + timedelta(minutes=5))).fetchone()[0]
        chiller = self.su.execute(ins, (self.sid["st-chiller-01"], T0, T0 + timedelta(minutes=5))).fetchone()[0]
        demo1 = self.su.execute(ins, (self.sid["st-demo-01"], T0, T0 + timedelta(minutes=5))).fetchone()[0]
        self.assertEqual(self.req("viewer", "POST", f"/api/alarms/{chiller}/ack").status_code, 403)       # viewer 只看
        self.assertEqual(self.req("agent_demo", "POST", f"/api/alarms/{demo1}/ack").status_code, 403)    # 不在代理商名下
        self.assertEqual(self.req("agent_demo", "POST", f"/api/alarms/{lab}/ack").status_code, 200)
        self.assertEqual(self.req("demo-operator", "POST", f"/api/alarms/{demo1}/ack").status_code, 200)  # 原有行为不变

    def test_expired_scope_not_effective(self):
        """授权 expires_at 设为过去 → 该账号看不到对应站，接口 403；未来 / 空 = 生效（99c-authz.sql）。"""
        uid = self.su.execute("INSERT INTO users (tenant_id, login, display_name) VALUES ('t-demo', 'zz-test-exp', 'x') "
                              "RETURNING id").fetchone()[0]
        st2 = self.sid["st-demo-02"]
        sc = self.su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id, expires_at) "
                             "VALUES (%s, 't-demo', 'operator', %s, now() + interval '1 day') RETURNING id", (uid, st2)).fetchone()[0]
        tok = self.auth.new_token()
        self.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')",
                        (self.auth.token_hash(tok), uid))
        self.tokens["zz-test-exp"] = tok
        self.assertEqual(self.visible("zz-test-exp"), {"st-demo-02"})
        self.assertEqual(self.req("zz-test-exp", "GET", f"/api/points?station_id={st2}").status_code, 200)
        self.su.execute("UPDATE user_scopes SET expires_at = now() - interval '1 second' WHERE id = %s", (sc,))
        self.assertEqual(self.visible("zz-test-exp"), set())
        self.assertEqual(self.req("zz-test-exp", "GET", f"/api/points?station_id={st2}").status_code, 403)
        self.assertEqual(self.req("zz-test-exp", "GET", "/api/points?station_id=st-demo-02").status_code, 403)
        me = self.req("zz-test-exp", "GET", "/api/auth/me").json()
        self.assertEqual((me["roles"], me["scopes"]), ([], []))
        # 其他账号不受影响
        self.assertEqual(self.visible("east"), EXPECT["east"])

    # ---------- 管理接口 ----------
    def test_admin_agents_crud(self):
        for login in ("demo-admin", "viewer", "lab"):
            self.assertEqual(self.req(login, "GET", "/api/admin/agents").status_code, 403)
        r = self.req("platform-admin", "GET", "/api/admin/agents")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("stations", r.json())   # 第 5 段起列表不再带全部站
        demo = next(a for a in r.json()["items"] if a["code"] == "ag-wuxi-demo")
        self.assertEqual((demo["project_count"], demo["user_count"]), (2, 1))
        demo = self.req("platform-admin", "GET", f"/api/admin/agents/{demo['id']}").json()
        self.assertNotIn("stations", demo)   # P6：项目页签改用 /api/admin/projects?agent_id=
        ps = self.req("platform-admin", "GET", f"/api/admin/projects?agent_id={demo['id']}").json()
        self.assertEqual({s["code"] for s in ps["items"]}, {"st-lab-01", "st-chiller-01"})
        self.assertEqual(ps["total"], demo["project_count"])
        self.assertNotIn("users", demo)   # P5：账号页签改用 /api/admin/users?agent_id=
        r = self.req("platform-admin", "GET", f"/api/admin/users?agent_id={demo['id']}").json()
        self.assertEqual([u["login"] for u in r["items"]], ["agent_demo"])

        r = self.req("platform-admin", "POST", "/api/admin/agents", json={"code": "zz-test-a", "name": "测试代理商", "region": "苏州"})
        self.assertEqual(r.status_code, 201, r.text)
        aid = r.json()["id"]
        self.assertEqual(self.req("platform-admin", "POST", "/api/admin/agents", json={"code": "zz-test-a", "name": "x"}).status_code, 409)
        self.assertEqual(self.req("platform-admin", "POST", "/api/admin/agents", json={"code": "Bad Code", "name": "x"}).status_code, 400)
        r = self.req("platform-admin", "PATCH", f"/api/admin/agents/{aid}", json={"name": "测试代理商（改名）"})
        self.assertEqual((r.status_code, r.json()["name"], r.json()["region"]), (200, "测试代理商（改名）", "苏州"))
        self.assertEqual(self.req("platform-admin", "PATCH", "/api/admin/agents/999999", json={"name": "x"}).status_code, 404)

        st3 = self.sid["st-demo-03"]
        self.assertEqual(self.req("platform-admin", "PUT", f"/api/admin/agents/{aid}/stations/{st3}").status_code, 200)
        self.assertEqual(self.req("platform-admin", "PUT", f"/api/admin/agents/{aid}/stations/999999").status_code, 404)
        r = self.req("platform-admin", "POST", f"/api/admin/agents/{aid}/users",
                     json={"login": "zz-test-u1", "display_name": "测试代理商管理员", "password": "pw-123456"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/agents/{aid}/users",
                                  json={"login": "zz-test-u1", "display_name": "x", "password": "pw-123456"}).status_code, 409)
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/agents/{aid}/users",
                                  json={"login": "zz-test-u2", "display_name": "x", "password": "short"}).status_code, 422)
        self.assertEqual(self.req("demo-admin", "POST", f"/api/admin/agents/{aid}/users",
                                  json={"login": "zz-test-u3", "display_name": "x", "password": "pw-123456"}).status_code, 403)
        # 新账号能用密码登录，只看到挂上的 3 号站；平台侧账号（tenant_id 空）
        self.client.cookies.clear()
        r = self.client.post("/api/auth/login", json={"username": "zz-test-u1", "password": "pw-123456"})
        self.assertEqual(r.status_code, 200, r.text)
        tok = r.cookies.get(self.auth.COOKIE)   # cookie 带 Secure，http 测试客户端不会自动回传
        self.assertTrue(tok)
        self.client.cookies.clear()
        st = self.client.get("/api/stations", cookies={self.auth.COOKIE: tok}).json()
        self.assertEqual({s["code"] for s in st["stations"]}, {"st-demo-03"})
        self.assertIsNone(self.su.execute("SELECT tenant_id FROM users WHERE login = 'zz-test-u1'").fetchone()[0])
        self.client.cookies.clear()
        # 其他账号不受影响
        self.assertEqual(self.visible("viewer"), EXPECT["viewer"])
        # 移出：回到运营方直属
        self.assertEqual(self.req("platform-admin", "DELETE", f"/api/admin/agents/{aid}/stations/{st3}").status_code, 200)
        self.assertEqual(self.req("platform-admin", "DELETE", f"/api/admin/agents/{aid}/stations/{st3}").status_code, 404)
        # 移出 = 移回直营（第 5 段起 station.agent_id 非空）
        self.assertEqual(self.su.execute("SELECT a.code FROM station s JOIN agent a ON a.id = s.agent_id WHERE s.id = %s",
                                         (st3,)).fetchone()[0], "ag-direct")

    # ---------- 库层：约束 + api 账号的行级 / 列权限 ----------
    def test_api_role_can_only_create_agent_admin(self):
        errs = self.psycopg.errors
        uid = self.su.execute("SELECT id FROM users WHERE login = 'lab'").fetchone()[0]
        aid = self.su.execute("SELECT id FROM agent WHERE code = 'ag-wuxi-demo'").fetchone()[0]
        pid = self.su.execute("SELECT id FROM users WHERE login = 'agent_demo'").fetchone()[0]   # 平台侧账号（过归属触发器，看行级权限）
        bad = [
            ("INSERT INTO user_scopes (user_id, tenant_id, role) VALUES (%s, NULL, 'platform_admin')", (pid,)),
            ("INSERT INTO user_scopes (user_id, tenant_id, role) VALUES (%s, 't-demo', 'tenant_admin')", (uid,)),
            # 第 8 段（99e）起项目角色可插，但必须带 station_id；组织节点 / 整租户级仍不行
            ("INSERT INTO user_scopes (user_id, tenant_id, role, org_unit_id) "
             "VALUES (%s, 't-demo', 'operator', (SELECT org_unit_id FROM station WHERE code = 'st-demo-02'))", (uid,)),
            ("INSERT INTO user_scopes (user_id, tenant_id, role) VALUES (%s, 't-demo', 'viewer')", (uid,)),
        ]
        with self.pool.connection() as c:
            for sql, args in bad:
                with self.subTest(sql=sql), self.assertRaises(errs.InsufficientPrivilege):
                    c.execute(sql, args)
            # 列权限：第 8 段（99e）起可建租户账号、改密码哈希（应用层判谁能做）；仍不能改登录名 / 租户 / 角色、不能删
            with self.assertRaises(errs.InsufficientPrivilege):
                c.execute("UPDATE users SET login = 'x' WHERE login = 'admin'")
            with self.assertRaises(errs.InsufficientPrivilege):
                c.execute("UPDATE users SET tenant_id = NULL WHERE login = 'admin'")
            with self.assertRaises(errs.InsufficientPrivilege):
                c.execute("UPDATE user_scopes SET role = 'platform_admin' WHERE user_id = %s", (uid,))
            with self.assertRaises(errs.InsufficientPrivilege):
                c.execute("DELETE FROM user_scopes WHERE user_id = %s", (uid,))
        # 约束：agent_admin 不能带租户 / 必须有代理商；其他角色不能带代理商
        for sql, args in [
            ("INSERT INTO user_scopes (user_id, tenant_id, role, agent_id) VALUES (%s, 't-demo', 'agent_admin', %s)", (uid, aid)),
            ("INSERT INTO user_scopes (user_id, tenant_id, role) VALUES (%s, NULL, 'agent_admin')", (uid,)),
            ("INSERT INTO user_scopes (user_id, tenant_id, role, agent_id) VALUES (%s, 't-demo', 'viewer', %s)", (uid, aid)),
            ("INSERT INTO user_scopes (user_id, tenant_id, role, agent_id) VALUES (%s, NULL, 'platform_admin', %s)", (uid, aid)),
        ]:
            with self.subTest(sql=sql), self.assertRaises(errs.CheckViolation):
                self.su.execute(sql, args)

    def test_migration_shape(self):
        names = {r[0] for r in self.su.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid = 'user_scopes'::regclass AND contype = 'c'").fetchall()}
        self.assertEqual(names, {"user_scopes_one_target", "user_scopes_platform_no_tenant", "user_scopes_platform_whole",
                                 "user_scopes_agent_scope"})
        n = self.su.execute("SELECT count(*) FROM user_scopes us JOIN users u ON u.id = us.user_id "
                            "WHERE u.login = 'agent_demo'").fetchone()[0]
        self.assertEqual(n, 1)
        cols = {r[0] for r in self.su.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'user_scopes'").fetchall()}
        self.assertLessEqual({"granted_by", "expires_at"}, cols)


    # ---------- 第 2 段：授权归属触发器 / 站码全局唯一 / 迁移重跑 ----------
    def _other_tenant_station(self):
        c = self.su
        self.addCleanup(self.clean)   # 测试站不能留到别的用例（平台管理员会看到它）
        c.execute("INSERT INTO tenant (id, name) VALUES ('zz-test-t2', '测试租户二') ON CONFLICT DO NOTHING")
        r = c.execute("SELECT org_unit_id, id FROM station WHERE code = 'zz-test-st'").fetchone()
        if r:
            return r
        ou = c.execute("INSERT INTO org_unit (tenant_id, name) VALUES ('zz-test-t2', '测试厂') RETURNING id").fetchone()[0]
        st = c.execute("INSERT INTO station (tenant_id, org_unit_id, code, name) VALUES ('zz-test-t2', %s, 'zz-test-st', 'x') "
                       "RETURNING id", (ou,)).fetchone()[0]
        return ou, st

    def test_scope_owner_trigger(self):
        errs, su = self.psycopg.errors, self.su
        uid = dict(su.execute("SELECT login, id FROM users WHERE login IN ('lab', 'agent_demo', 'platform-admin')").fetchall())
        aid = su.execute("SELECT id FROM agent WHERE code = 'ag-wuxi-demo'").fetchone()[0]
        ou2, st2 = self._other_tenant_station()
        # 现有种子数据全部合规
        n = su.execute("SELECT count(*) FROM user_scopes us JOIN users u ON u.id = us.user_id "
                       "WHERE user_scopes_owner_violation(u.tenant_id, us.tenant_id, us.role) IS NOT NULL").fetchone()[0]
        self.assertEqual(n, 0)
        bad = [   # 以表 owner（postgres，不受行级权限限制）插入，只有触发器能拦
            ("租户账号 + platform_admin", "INSERT INTO user_scopes (user_id, tenant_id, role) VALUES (%s, NULL, 'platform_admin')",
             (uid["lab"],)),
            ("租户账号 + agent_admin", "INSERT INTO user_scopes (user_id, tenant_id, role, agent_id) "
             "VALUES (%s, NULL, 'agent_admin', %s)", (uid["lab"], aid)),
            ("平台侧账号 + viewer", "INSERT INTO user_scopes (user_id, tenant_id, role, station_id) VALUES (%s, 't-demo', 'viewer', %s)",
             (uid["agent_demo"], self.sid["st-lab-01"])),
            ("平台管理员 + tenant_admin", "INSERT INTO user_scopes (user_id, tenant_id, role) VALUES (%s, 't-demo', 'tenant_admin')",
             (uid["platform-admin"],)),
            ("租户账号 + 别的租户的站", "INSERT INTO user_scopes (user_id, tenant_id, role, station_id) "
             "VALUES (%s, 'zz-test-t2', 'viewer', %s)", (uid["lab"], st2)),
            ("租户账号 + 别的租户整体", "INSERT INTO user_scopes (user_id, tenant_id, role) VALUES (%s, 'zz-test-t2', 'tenant_admin')",
             (uid["lab"],)),
            ("改已有授权的租户", "UPDATE user_scopes SET tenant_id = 'zz-test-t2', org_unit_id = %s, station_id = NULL "
             "WHERE user_id = %s AND role = 'site_manager'", (ou2, uid["lab"])),
            ("改账号租户绕过", "UPDATE users SET tenant_id = 'zz-test-t2' WHERE id = %s", (uid["lab"],)),
            ("平台侧账号改成租户账号", "UPDATE users SET tenant_id = 't-demo' WHERE id = %s", (uid["agent_demo"],)),
        ]
        for name, sql, args in bad:
            with self.subTest(name), self.assertRaises(errs.CheckViolation):
                su.execute(sql, args)
        # 自己租户的 tenant_id + 别的租户的站：外键 (tenant_id, station_id) 就拦了
        with self.assertRaises(errs.ForeignKeyViolation):
            su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) VALUES (%s, 't-demo', 'viewer', %s)",
                       (uid["lab"], st2))
        # 合规的仍能插：租户账号 + 本租户的站
        su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) VALUES (%s, 't-demo', 'viewer', %s) "
                   "ON CONFLICT DO NOTHING RETURNING id", (uid["lab"], self.sid["st-demo-02"]))
        su.execute("DELETE FROM user_scopes WHERE user_id = %s AND role = 'viewer' AND station_id = %s",
                   (uid["lab"], self.sid["st-demo-02"]))
        self.assertEqual(self.visible("lab"), EXPECT["lab"])

    def test_scope_owner_trigger_locks_user_row(self):
        """归属触发器对账号行取 FOR SHARE：另一事务正在改该账号（持行锁）时，新增授权必须等它提交，
        不能读旧租户后交错提交（关口 A Codex 3）。外键只取 KEY SHARE，不会等。"""
        import psycopg
        a = psycopg.connect(DSN)            # 事务 A：改账号（不提交）
        b = psycopg.connect(DSN, autocommit=True)
        try:
            a.execute("UPDATE users SET display_name = display_name WHERE login = 'lab'")
            b.execute("SET lock_timeout = '300ms'")
            with self.assertRaises(self.psycopg.errors.LockNotAvailable):
                b.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) "
                          "SELECT id, 't-demo', 'viewer', %s FROM users WHERE login = 'lab'", (self.sid["st-demo-02"],))
        finally:
            a.rollback(); a.close(); b.close()
        self.assertEqual(self.visible("lab"), EXPECT["lab"])

    def test_station_code_global_unique(self):
        ou2, _ = self._other_tenant_station()
        with self.assertRaises(self.psycopg.errors.UniqueViolation):
            self.su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name) VALUES ('zz-test-t2', %s, 'st-lab-01', 'x')",
                            (ou2,))
        r = self.req("lab", "GET", "/api/points?station_id=zz-test-st")   # 别的租户的站码：403，不串站
        self.assertEqual(r.status_code, 403)

    def test_migration_rerun_keeps_constraints(self):
        su = self.su
        su.execute("ALTER TABLE user_scopes ADD CONSTRAINT zz_test_keep CHECK (true)")   # 模拟后面文件加的 CHECK
        for _ in range(2):
            for f in ("99b-agent-org.sql", "99c-authz.sql", "99d-audit-agent.sql"):
                su.execute((INIT / f).read_text())
        names = {r[0] for r in su.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid = 'user_scopes'::regclass AND contype = 'c'").fetchall()}
        self.assertEqual(names, {"user_scopes_one_target", "user_scopes_platform_no_tenant", "user_scopes_platform_whole",
                                 "user_scopes_agent_scope", "zz_test_keep"})
        su.execute("ALTER TABLE user_scopes DROP CONSTRAINT zz_test_keep")
        trg = {r[0] for r in su.execute("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal "
                                        "AND tgrelid IN ('user_scopes'::regclass, 'users'::regclass)").fetchall()}
        self.assertLessEqual({"user_scopes_owner_chk", "users_tenant_scope_chk"}, trg)
        self.assertIsNotNone(su.execute("SELECT 1 FROM pg_indexes WHERE indexname = 'station_code_uniq'").fetchone())
        for login, codes in EXPECT.items():
            with self.subTest(login=login):
                self.assertEqual(self.visible(login), codes)
        with self.assertRaises(self.psycopg.errors.CheckViolation):   # 触发器重跑后仍生效
            su.execute("INSERT INTO user_scopes (user_id, tenant_id, role) "
                       "SELECT id, NULL, 'platform_admin' FROM users WHERE login = 'lab'")


if __name__ == "__main__":
    unittest.main()
