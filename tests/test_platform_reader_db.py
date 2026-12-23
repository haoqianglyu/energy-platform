"""P2-12c 问答专用全站只读账号 ai-chat（迁移 99zt）：规划 phase2-model-ai.md 2.4 节 P2-12c「验收」六组，连库走真实中间件。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_platform_reader_db

① 越权矩阵：看板读接口对每个站 200；从 app.routes 枚举 /api/admin/ 下全部 GET（两个显式例外）和全部非 GET（登录 / 退出例外）逐个 403。
② 巡检零影响：ai-agent 的可见站仍只有 st-lab-01，别的站照旧 403；巡检客户端仍读 NEWCO_API_USER。
③ 客户显示零影响：用户列表、人数统计、指派候选人、assignee_lost、「谁能看我的数据」在迁移前后逐条相同。
④ 新建的站（另一个租户、不做任何授权）立即可读。
⑤ 登录限制：带 X-Forwarded-For 拒绝且不计账号限流键；没密码登不上；管理平台停用 / 启用 / 重置密码 403；SQL 停用后旧会话 401。
⑥ 迁移连跑两遍、正迁 → 反向 → 再正迁；手工停用后再跑迁移仍是停用；同名租户账号报错不登记。
库用例要 TEST_DB_DSN（CI 的 python-tests 有临时库），没设时跳过。自建的租户 / 站 / 账号带 zz-pr- 前缀，用完删掉；
ai-chat 的密码哈希测试里临时设置，结束时恢复成原值（种子库里为空）。
"""
import os
import re
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from newco import api  # noqa: F401  先加载 api（路由由它挂载）

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "deploy/db/init/99zt-platform-reader.sql"
ROLLBACK = ROOT / "deploy/db/rollback/99zt-platform-reader.sql"
PW = "zz-ai-chat-test-pw-1"
XFF = {"X-Forwarded-For": "203.0.113.7"}
# 越权矩阵的显式例外（名单外多一个能过就挂）
ADMIN_GET_OK = {"/api/admin/me", "/api/admin/settings/public"}
WRITE_OK = {("POST", "/api/auth/login"), ("POST", "/api/auth/logout")}
SWITCHES_ON = {"PROJECT_DEVICE_CONFIG": "1", "ENERGY_CONFIG": "1", "CONFIG_PUSH": "1", "MQTT_DB_AUTH": "1", "AI_CHAT": "1",
               "MODEL_SPEC": "1", "PROFILE_AI_IMPORT": "1", "TWIN_AI_SUGGEST": "1", "AGENT_MODELS": "1", "MODEL_REVIEW": "1", "AUTOMATION_RULES": "1", "GATEWAY_OTA": "1", "DATA_MISMATCH": "1", "GATEWAY_PROVISION": "1", "AI_CHAT_SCOPE": "1", "AI_CHAT_FILES": "1"}   # #159 规格、P2-28a 点表 AI 导入的接口关时 404，要开着才能测到 403
REQUIRED_QUERY = {"since": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(), "address": "无锡", "draft_rev": "1", "points": "site:p_total", "start": "0",
                  "model_id": "1", "variant_id": "1", "filename": "a.csv"}   # P2-28a 上传
# 看板读接口（问答工具现在用到的几类）
# 管理平台之外的 GET 里按「站点可见」放行、全站只读账号可读的（显式名单）。名单外的看板 GET 一律要 403：以后新加的接口
# （例如问答取结果、找设备，只给平台管理员）合入后自动进 test_02b，要放行就在这里登记并说明理由
DASH_GET_OK = {"/api/auth/me", "/api/health", "/api/stations", "/api/points", "/api/series", "/api/latest", "/api/points/{point_id}/series",
               "/api/overview", "/api/stations/{station}/twin/layout", "/api/stations/{station}/twin/live", "/api/realtime",
               "/api/history", "/api/history/points", "/api/alarms", "/api/alarms/{alarm_id}", "/api/sites/{site}/ai/latest",
               "/api/sites/{site}/ai/patrols", "/api/sites/{site}/ai/reports", "/api/sites/{site}/ai/daily", "/api/runs",
               "/api/stations/{station}/energy/breakdown", "/api/stations/{station}/energy/trend", "/api/brand",
               "/api/stations/{station}/mismatches",   # 看板总览「对不上的数」：能看站的都能看，用例在 test_mismatch_db
               "/api/brand/logo/{agent_id}/{kind}",
               "/api/gateway/ota/a/{sha256}",   # 网关下载升级包：不认会话，只认升级指令里的令牌，没有就 404；用例在 test_api_ota_db
               "/api/sites/{site}/devices/find"}   # P2-12b 放宽给全站只读账号（问答 agent 找设备），用例在 test_devfind_db
DASH = ("/api/overview", "/api/realtime", "/api/alarms")


def _strip_tx(sql: str) -> str:
    return re.sub(r"^\s*(BEGIN|COMMIT);\s*$", "", sql, flags=re.M)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class PlatformReaderDbTest(unittest.TestCase):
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
        cls._orig_limiter = api.limiter
        cls.tokens, cls.users = {}, []
        cls.tag = tag = uuid.uuid4().hex[:6]
        cls.tenant, cls.tenant2 = f"zz-pr-{tag}", f"zz-pr2-{tag}"
        cls.addClassCleanup(cls._finish)
        q = cls.q
        cls.hash0, cls.status0 = q("SELECT password_hash, status FROM users WHERE login = 'ai-chat'")
        q("INSERT INTO tenant (id, name) VALUES (%s, 'zz 全站只读测试租户') RETURNING id", cls.tenant)
        cls.ou = q("INSERT INTO org_unit (tenant_id, name, kind) VALUES (%s, 'zz 只读测试厂', 'site') RETURNING id", cls.tenant)[0]
        cls.sA = q("INSERT INTO station (tenant_id, org_unit_id, code, name) VALUES (%s, %s, %s, 'zz 只读测试站') RETURNING id",
                   cls.tenant, cls.ou, f"zz-pr-a-{tag}")[0]
        cls.lab = q("SELECT id FROM station WHERE code = 'st-lab-01'")[0]

        def user(key, role):
            login = f"zz-pr-{key}-{tag}"
            uid = q("INSERT INTO users (tenant_id, login, display_name) VALUES (%s, %s, %s) RETURNING id", cls.tenant, login, login)[0]
            cls.users.append(uid)
            q("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) VALUES (%s, %s, %s, %s) RETURNING id",
              uid, cls.tenant, role, None if role == "tenant_admin" else cls.sA)
            cls.login(key, login)
        user("ta", "tenant_admin")
        user("sm", "site_manager")
        user("op", "operator")
        user("vw", "viewer")
        for key, login in (("pa", "platform-admin"), ("ag", "agent_demo"), ("ai", "ai-agent"), ("ro", "demo-admin")):
            cls.login(key, login)
        cls.relogin_reader()
        cls.alarm = q("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at, assignee_id) "
                      "VALUES (%s, %s, 'zz_pr', 'zz', 'warning', 'zz 只读测试', now(), %s) RETURNING id",
                      cls.tenant, cls.sA, q("SELECT id FROM users WHERE login = %s", f"zz-pr-op-{tag}")[0])[0]

    @classmethod
    def q(cls, sql, *a):
        return cls.su.execute(sql, a).fetchone()

    @classmethod
    def login(cls, key, login):
        tok = cls.auth.new_token()
        cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                       "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (cls.auth.token_hash(tok), login))
        cls.tokens[key] = tok

    @classmethod
    def relogin_reader(cls):
        """ai-chat 设上测试密码、启用、发一个会话（迁移往返会重建账号，id 会变）。"""
        cls.su.execute("UPDATE users SET password_hash = %s, status = 'active' WHERE login = 'ai-chat'",
                       (cls.auth.hash_password(PW),))
        cls.reader = cls.q("SELECT id FROM users WHERE login = 'ai-chat'")[0]
        cls.login("chat", "ai-chat")

    @classmethod
    def _finish(cls):
        try:
            su = cls.su
            su.execute("DELETE FROM alarm WHERE rule = 'zz_pr'")
            su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
            su.execute("DELETE FROM users WHERE id = ANY(%s)", (cls.users,))
            for t in (cls.tenant, cls.tenant2):
                su.execute("DELETE FROM station WHERE tenant_id = %s", (t,))
                su.execute("DELETE FROM org_unit WHERE tenant_id = %s", (t,))
                su.execute("DELETE FROM tenant WHERE id = %s", (t,))
            su.execute("UPDATE users SET password_hash = %s, status = %s WHERE login = 'ai-chat'", (cls.hash0, cls.status0))
        finally:
            api.pool, api.limiter = cls._orig, cls._orig_limiter
            cls.pool.close()
            cls.su.close()

    def setUp(self):
        api.limiter = self.auth.FailLimiter()
        self.audit0 = self.q("SELECT coalesce(max(id), 0) FROM audit_log")[0]

    # ---------- 工具 ----------
    def req(self, who, method, path, **kw):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        if who:
            cl.cookies.set(self.auth.COOKIE, self.tokens[who])
        return cl.request(method, path, **kw)

    def get(self, who, path, **params):
        return self.req(who, "GET", path, params=params)

    def do_login(self, username="ai-chat", password=PW, headers=None):
        return self.req(None, "POST", "/api/auth/login", json={"username": username, "password": password}, headers=headers or {})

    @staticmethod
    def _routes(with_template=False):
        """(方法, 填好路径参数的路径, 必填查询参数)。路径参数：int 型填 1，uuid 型填全 0，其余（站码、site、kind 等）填 st-lab-01。必填查询参数要在 REQUIRED_QUERY 登记一个能通过校验的值（否则会在鉴权之前 422）。"""
        from uuid import UUID

        from fastapi.routing import APIRoute
        from starlette.routing import Route

        def required(d):
            return [p.alias for p in d.query_params if p.required] + [n for sub in d.dependencies for n in required(sub)]
        for r in api.app.routes:
            if isinstance(r, Route):
                need = required(r.dependant) if isinstance(r, APIRoute) else []
                ints = {p.alias for p in r.dependant.path_params if p.field_info.annotation is int} if isinstance(r, APIRoute) else set()
                uuids = {p.alias for p in r.dependant.path_params if p.field_info.annotation is UUID} if isinstance(r, APIRoute) else set()
                path = re.sub(r"\{(\w+)(?::\w+)?\}", lambda g: "1" if g.group(1) in ints else str(UUID(int=0)) if g.group(1) in uuids else "st-lab-01", r.path)
                for m in sorted(r.methods or ()):
                    if m != "HEAD":
                        yield (m, path, need, r.path) if with_template else (m, path, need)

    def _query(self, method, path, need):
        missing = [n for n in need if n not in REQUIRED_QUERY]
        self.assertFalse(missing, f"{method} {path}: 必填查询参数 {missing} 要在 REQUIRED_QUERY 里登记")
        return {n: REQUIRED_QUERY[n] for n in need}

    # ---------- ① 越权矩阵 ----------
    def test_01_dashboard_reads_every_station(self):
        import time
        stations = [r[0] for r in self.su.execute("SELECT id FROM station ORDER BY id")]
        hour_ago = int(time.time() * 1000) - 3600_000
        ok = {}
        for sid in stations:
            for path, extra in (*((p, {}) for p in DASH), ("/api/history", {"points": "site:p_total", "range": "1h"}),
                                ("/api/runs", {"start": hour_ago})):
                r = self.get("chat", path, station_id=sid, **extra)
                if path in DASH:
                    self.assertEqual(r.status_code, 200, f"{path} @ {sid}: {r.text[:200]}")
                    continue
                # history / runs 依赖站上的设备（没有电表 / 空压机的站回 404 not_found，平台管理员也一样）：和平台管理员逐站同码
                pa = self.get("pa", path, station_id=sid, **extra)
                self.assertEqual((r.status_code, r.json().get("code") if r.status_code != 200 else None),
                                 (pa.status_code, pa.json().get("code") if pa.status_code != 200 else None), f"{path} @ {sid}")
                self.assertIn(r.status_code, (200, 404), f"{path} @ {sid}: {r.text[:200]}")
                ok[path] = ok.get(path, 0) + (r.status_code == 200)
        self.assertTrue(ok["/api/history"] and ok["/api/runs"], ok)
        r = self.get("chat", "/api/stations")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(sorted(s["id"] for s in r.json()["stations"]), stations)
        self.assertTrue(all(s["roles"] == ["platform_reader"] for s in r.json()["stations"]))

    def test_02_admin_gets_forbidden(self):
        from unittest import mock
        # 功能开关全开时逐个 403（开关关着的接口在鉴权之前就 404，开着才测得到鉴权）；开关缺省时也一个都不成功
        for env, want in ((SWITCHES_ON, {403}), ({}, {403, 404})):
            seen = []
            with mock.patch.dict(os.environ, env):
                for m, path, need in self._routes():
                    if m != "GET" or not path.startswith("/api/admin/") or path in ADMIN_GET_OK:
                        continue
                    r = self.get("chat", path, **self._query(m, path, need))
                    seen.append(path)
                    self.assertIn(r.status_code, want, f"{env} GET {path}: {r.status_code} {r.text[:200]}")
            self.assertGreater(len(seen), 40)
        me = self.get("chat", "/api/admin/me")
        self.assertEqual(me.status_code, 200)
        body = me.json()
        self.assertIsNone(body["role"])
        self.assertEqual(body["scopes"], [])
        self.assertEqual(body["roles"], [])
        self.assertTrue(body["caps"] and all(v == {"access": "none", "scope": None} for v in body["caps"].values()), body["caps"])
        pub = self.get("chat", "/api/admin/settings/public")
        self.assertEqual(pub.status_code, 200)
        self.assertEqual(set(pub.json()), {"support"})
        # 点名几个有实际管理数据的
        for path in ("/api/admin/users", "/api/admin/audit", "/api/admin/projects", "/api/admin/alarms"):
            self.assertEqual(self.get("chat", path).status_code, 403, path)
        # 按角色判的看板接口：「谁能看我的数据」
        self.assertEqual(self.get("chat", f"/api/stations/{self.sA}/access").status_code, 403)

    def test_02b_other_gets_forbidden(self):
        from unittest import mock
        # 同 test_02：开关全开（含 AI_CHAT，问答取结果、找设备关着时先 404）逐个 403；开关缺省时一个都不成功
        for env, want in ((SWITCHES_ON, {403}), ({}, {403, 404})):
            seen = []
            with mock.patch.dict(os.environ, env):
                for m, path, need, tmpl in self._routes(with_template=True):
                    if m != "GET" or tmpl.startswith("/api/admin/") or tmpl in DASH_GET_OK or not tmpl.startswith("/api/"):
                        continue
                    seen.append(tmpl)
                    r = self.get("chat", path, **self._query(m, path, need))
                    self.assertIn(r.status_code, want, f"{env} GET {tmpl}: {r.status_code} {r.text[:200]}")
            self.assertIn("/api/stations/{station}/access", seen)

    def test_03_all_writes_forbidden(self):
        n = self.q("SELECT count(*) FROM audit_log")[0]
        seen = 0
        for m, path, need in self._routes():
            if m == "GET" or (m, path) in WRITE_OK:
                continue
            r = self.req("chat", m, path, json={}, params=self._query(m, path, need))
            seen += 1
            self.assertEqual(r.status_code, 403, f"{m} {path}: {r.status_code} {r.text[:200]}")
            self.assertEqual(r.json()["code"], "readonly_account", f"{m} {path}")
        self.assertGreater(seen, 60)
        # 告警确认（按角色判）、日报反馈（只看站点可见）这类，在中间件就拦下，什么都没写
        self.assertEqual(self.req("chat", "POST", f"/api/alarms/{self.alarm}/ack").status_code, 403)
        self.assertIsNone(self.q("SELECT acked_at FROM alarm WHERE id = %s", self.alarm)[0])
        self.assertEqual(self.q("SELECT count(*) FROM audit_log")[0], n)

    def test_04_other_roles_unchanged(self):
        """6 个角色 + 两个种子账号：会话里的 user 与合并前逐字段相同（不带 platform_reader 键），Principal = 旧 load（SCOPE_SQL）。"""
        from newco import authz
        with self.pool.connection() as c:
            for key in ("pa", "ag", "ta", "sm", "op", "vw", "ai", "ro"):
                u = api._session_user(self.tokens[key])
                self.assertEqual(set(u), {"id", "login", "display_name", "tenant_id"}, key)
                old = authz.from_rows(u, c.execute(authz.SCOPE_SQL, {"u": u["id"]}).fetchall())
                new = authz.load(c, u)
                self.assertEqual(new, old, key)
                self.assertEqual(new.admin_me(), old.admin_me(), key)
                self.assertNotIn(authz.PLATFORM_READER, {r for rs in new.stations.values() for r in rs}, key)
            u = api._session_user(self.tokens["chat"])
            self.assertIs(u["platform_reader"], True)

    # ---------- ② 巡检零影响 ----------
    def test_05_patrol_unchanged(self):
        from newco.agent import config as agent_config
        with self.pool.connection() as c:
            from newco import authz
            P = authz.load(c, api._session_user(self.tokens["ai"]))
        self.assertEqual(set(P.stations), {self.lab})
        self.assertEqual(self.get("ai", "/api/overview", station_id=self.sA).status_code, 403)   # 没授权的站：巡检照旧查不到
        self.assertEqual(self.get("chat", "/api/overview", station_id=self.sA).status_code, 200)
        pc = agent_config.load(ROOT / "config/agent.yaml").platform   # 巡检 / 日报 / 命令行的客户端读的账号变量不变
        self.assertEqual((pc.user_env, pc.password_env), ("NEWCO_API_USER", "NEWCO_API_PASSWORD"))

    def test_05b_patrol_overlay_unauthorized_site_still_fails(self):
        """config-local 叠加一个 ai-agent 没授权的站（排定时巡检）：巡检用的工具客户端（PlatformAPI + 巡检第一步 get_site_overview，
        按 NEWCO_API_USER 登录）照旧拿到 403、巡检失败，不会因为 ai-chat 看得见这个站而跑起来；ai-chat 的密码也配上，排除两边串号。"""
        import shutil
        import tempfile
        from fastapi.testclient import TestClient
        from unittest import mock

        from newco import cfglocal
        from newco.agent import config as agent_config
        from newco.agent.tools import ToolError, data
        from newco.agent.tools.platform_api import PlatformAPI
        code = self.q("SELECT code FROM station WHERE id = %s", self.sA)[0]
        d = tempfile.mkdtemp()
        Path(d, "ai-sites.yaml").write_text(f"sites:\n  - {{tenant: {self.tenant}, site: {code}}}\n")
        hash_ai = self.q("SELECT password_hash FROM users WHERE login = 'ai-agent'")[0]
        self.su.execute("UPDATE users SET password_hash = %s WHERE login = 'ai-agent'", (self.auth.hash_password(PW),))
        cfglocal._cache.clear()
        env = {cfglocal.ENV: d, "NEWCO_API_USER": "ai-agent", "NEWCO_API_PASSWORD": PW,
               "NEWCO_CHAT_API_USER": "ai-chat", "NEWCO_CHAT_API_PASSWORD": PW, "NEWCO_PLATFORM_URL": "http://testserver"}
        try:
            with mock.patch.dict(os.environ, env):
                cfg = agent_config.load(ROOT / "config/agent.yaml")
                self.assertIn(code, cfg.insight.sites)                       # 叠加后确实排了巡检
                cl = PlatformAPI(cfg.platform, transport=TestClient(api.app)._transport)
                self.assertEqual(cl.user, "ai-agent")
                tools = {t.name: t for t in data.build(cl, cfg.sites)}
                with self.assertRaisesRegex(ToolError, "403"):
                    tools["get_site_overview"].fn(site=code)
                self.assertTrue(tools["get_site_overview"].fn(site="st-lab-01"))   # 授权的站照常
        finally:
            self.su.execute("UPDATE users SET password_hash = %s WHERE login = 'ai-agent'", (hash_ai,))
            cfglocal._cache.clear()
            shutil.rmtree(d, ignore_errors=True)

    # ---------- ③ 客户显示零影响 ----------
    def _customer_view(self):
        out = {}
        for who in ("pa", "ag", "ta", "sm"):
            for path, params in (("/api/admin/users", {"facets": "role"}), ("/api/admin/users", {"station_id": self.sA}),
                                 (f"/api/admin/alarms/{self.alarm}/assignees", {}), ("/api/admin/alarms", {"station_id": self.sA}),
                                 (f"/api/stations/{self.sA}/access", {})):
                r = self.get(who, path, **params)
                body = r.json()
                if path == "/api/admin/alarms" and r.status_code == 200:
                    body = [(i["id"], i.get("assignee_lost")) for i in body["items"]]
                out[(who, path, str(params))] = (r.status_code, body)
        return out

    def test_06_customer_display_same_before_after_migration(self):
        from newco import authz
        after = self._customer_view()
        self.su.execute("DELETE FROM users WHERE login = 'ai-chat'")   # = 迁移前：没有这个账号（登记行、会话级联删除）
        try:
            before = self._customer_view()
        finally:
            self.su.execute(MIGRATION.read_text())   # 中途失败也把账号和登记补回来，不留给后面的用例
        again = self._customer_view()
        self.relogin_reader()
        self.assertEqual(before, after)
        self.assertEqual(again, before)
        lost = {k[0]: v for k, v in after.items() if k[1] == "/api/admin/alarms"}
        for who in ("pa", "ta", "sm"):   # 服务商 agent_demo 管不到这个直营外的测试站，列表为空
            self.assertEqual(lost[who], (200, [(str(self.alarm), False)]), who)
        self.assertEqual(authz.station_users(self.su, self.sA).get(self.reader), None)
        self.assertEqual(self.q("SELECT count(*) FROM user_scopes WHERE user_id = %s", self.reader)[0], 0)

    # ---------- ④ 新站自动可读 ----------
    def test_07_new_station_visible_without_grant(self):
        q = self.q
        q("INSERT INTO tenant (id, name) VALUES (%s, 'zz 只读测试乙租户') RETURNING id", self.tenant2)
        ou = q("INSERT INTO org_unit (tenant_id, name, kind) VALUES (%s, 'zz 乙厂', 'site') RETURNING id", self.tenant2)[0]
        sid = q("INSERT INTO station (tenant_id, org_unit_id, code, name) VALUES (%s, %s, %s, 'zz 乙站') RETURNING id",
                self.tenant2, ou, f"zz-pr2-{self.tag}")[0]
        self.assertEqual(self.get("chat", "/api/overview", station_id=sid).status_code, 200)
        self.assertIn(sid, [s["id"] for s in self.get("chat", "/api/stations").json()["stations"]])
        self.assertEqual(self.get("ta", "/api/overview", station_id=sid).status_code, 403)   # 别人照旧看不到

    # ---------- ⑤ 登录限制 ----------
    def test_08_login_restrictions(self):
        r = self.do_login(headers=XFF)
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["code"], "invalid_credentials")
        self.assertNotIn("set-cookie", r.headers)
        row = self.q("SELECT action, result, detail->>'reason' FROM audit_log WHERE id > %s AND target_id = %s ORDER BY id DESC LIMIT 1",
                     self.audit0, str(self.reader))
        self.assertEqual(row, ("auth.login_failed", "failed", "forwarded"))
        for _ in range(10):
            self.assertIn(self.do_login(headers=XFF).status_code, (401, 429))
        self.assertEqual(self.do_login(headers=XFF).status_code, 429)          # 这个 IP 被限流
        self.assertEqual(api.limiter.retry_after(("user", "ai-chat")), 0)      # 账号键没计
        self.assertEqual(self.do_login(headers={"X-Forwarded-For": ""}).status_code, 401)   # 空头也算带了
        # 换大小写（账号限流键是小写）也只计 IP 键
        for _ in range(12):
            self.assertIn(self.do_login("AI-Chat", "x", {"X-Forwarded-For": "203.0.113.8"}).status_code, (401, 429))
        self.assertEqual(api.limiter.retry_after(("user", "ai-chat")), 0)
        # Opus 复现：另有一个真实账号 AI-Chat（只差大小写；现在建账号接口已拒，这里直接写库模拟历史数据），
        # 10 个不同的公网 IP 带 XFF 用它错密码登录，账号键 ai-chat 仍是 0，内网 ai-chat 用正确密码照常登录
        twin = self.q("INSERT INTO users (tenant_id, login, display_name, password_hash) VALUES (%s, 'AI-Chat', 'zz 同名异写', %s) "
                      "RETURNING id", self.tenant, self.auth.hash_password(PW))[0]
        self.users.append(twin)
        self.addCleanup(self.su.execute, "DELETE FROM users WHERE id = %s", (twin,))   # 留着它，后面重跑 99zt 会按设计报错中止
        for i in range(10):
            self.assertEqual(self.do_login("AI-Chat", "wrong-pw", {"X-Forwarded-For": f"198.51.100.{20 + i}"}).status_code, 401)
        self.assertEqual(api.limiter.retry_after(("user", "ai-chat")), 0)
        self.assertEqual(self.do_login().status_code, 200)
        # 建账号接口拒绝和登记账号只差大小写的登录名
        r = self.req("pa", "POST", "/api/admin/users", json={"login": "Ai-CHAT", "display_name": "x", "password": "zz-pass-1234",
                                                           "role": "viewer", "station_id": self.sA})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "already_exists"), r.text)
        ag = self.q("SELECT id FROM agent WHERE is_direct")[0]
        r = self.req("pa", "POST", f"/api/admin/agents/{ag}/users", json={"login": "AI-chat", "display_name": "x", "password": "zz-pass-1234"})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "already_exists"), r.text)
        self.assertEqual(self.q("SELECT count(*) FROM users WHERE lower(login) = 'ai-chat'")[0], 2)
        ok = self.do_login()                                                   # 内网直连：成功
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["scopes"], [])
        tok = ok.cookies.get(self.auth.COOKIE)
        self.tokens["chat2"] = tok
        self.assertEqual(self.get("chat2", "/api/overview", station_id=self.sA).status_code, 200)
        self.assertEqual(self.req("chat2", "POST", "/api/auth/logout").status_code, 200)   # 退出放行
        self.assertEqual(self.get("chat2", "/api/stations").status_code, 401)
        # 别的账号带 XFF 照常（经 Caddy 的正常登录）
        self.su.execute("UPDATE users SET password_hash = %s WHERE id = ANY(%s)", (self.auth.hash_password(PW), self.users))
        self.assertEqual(self.do_login(f"zz-pr-vw-{self.tag}", PW, XFF | {"X-Forwarded-For": "198.51.100.3"}).status_code, 200)
        # 没密码登不上
        self.su.execute("UPDATE users SET password_hash = NULL WHERE id = %s", (self.reader,))
        try:
            self.assertEqual(self.do_login().status_code, 401)
        finally:
            self.relogin_reader()

    def test_09_admin_cannot_manage_and_sql_disable_kills_session(self):
        h0 = self.q("SELECT password_hash, status FROM users WHERE id = %s", self.reader)
        for action, body in (("disable", {"confirm": "ai-chat"}), ("enable", {"confirm": "ai-chat"}),
                             ("reset-password", {"confirm": "ai-chat", "password": "zz-new-pass-123"})):
            r = self.req("pa", "POST", f"/api/admin/users/{self.reader}/{action}", json=body)
            self.assertEqual(r.status_code, 403, f"{action}: {r.text}")
        self.assertEqual(self.q("SELECT password_hash, status FROM users WHERE id = %s", self.reader), h0)
        self.assertEqual(self.get("chat", "/api/stations").status_code, 200)
        self.su.execute("UPDATE users SET status = 'disabled' WHERE login = 'ai-chat'")   # 紧急关闭（运维 SQL）
        try:
            self.assertEqual(self.get("chat", "/api/stations").status_code, 401)
            self.assertEqual(self.do_login().status_code, 401)
        finally:
            self.relogin_reader()

    def test_10_request_log(self):
        with self.assertLogs("newco.platform_reader", "INFO") as cm:
            self.get("chat", "/api/overview", station_id=self.sA)
            self.req("chat", "GET", "/api/realtime", params={"station_id": self.sA}, headers={"X-Chat-Task": "42"})
            self.req("chat", "GET", "/api/realtime", params={"station_id": self.sA}, headers={"X-Chat-Task": "42\nx"})
            self.req("chat", "POST", f"/api/alarms/{self.alarm}/ack")
            self.req("chat", "POST", f"/api/alarms/{self.alarm}/ack", headers={"X-Chat-Task": "42"})
        self.assertEqual([r.levelname for r in cm.records], ["WARNING", "INFO", "WARNING", "WARNING", "WARNING"])
        self.assertIn("任务外读取", cm.records[0].getMessage())
        self.assertIn("task=42", cm.records[1].getMessage())
        self.assertIn("任务外读取", cm.records[2].getMessage())
        for rec in cm.records[3:]:   # 写请求不论带不带任务 id 都记成「写请求」，不算进任务外读取
            self.assertIn("写请求（已拒绝）", rec.getMessage())
            self.assertNotIn("任务外读取", rec.getMessage())
        with self.assertNoLogs("newco.platform_reader", "INFO"):
            self.get("vw", "/api/overview", station_id=self.sA)
        with self.assertLogs("newco.platform_reader", "INFO") as cm:   # 退出放行，单独记「退出」
            self.assertEqual(self.req("chat", "POST", "/api/auth/logout").status_code, 200)
        self.assertIn("退出", cm.records[0].getMessage())
        self.assertNotIn("已拒绝", cm.records[0].getMessage())
        self.relogin_reader()

    # ---------- ⑥ 迁移往返 ----------
    def test_11_migration_round_trip(self):
        su = self.su
        su.execute(MIGRATION.read_text())
        su.execute(MIGRATION.read_text())
        self.assertEqual(self.q("SELECT count(*) FROM platform_reader pr JOIN users u ON u.id = pr.user_id WHERE u.login = 'ai-chat'")[0], 1)
        # 授权：newco_api 只 SELECT，newco_agent 没有
        privs = su.execute("SELECT grantee, privilege_type FROM information_schema.table_privileges "
                           "WHERE table_name = 'platform_reader' AND grantee LIKE 'newco%%'").fetchall()
        self.assertEqual(privs, [("newco_api", "SELECT")])
        # 手工停用后再跑迁移：仍是停用，密码也不动
        su.execute("UPDATE users SET status = 'disabled' WHERE login = 'ai-chat'")
        h = self.q("SELECT password_hash FROM users WHERE login = 'ai-chat'")[0]
        su.execute(MIGRATION.read_text())
        self.assertEqual(self.q("SELECT status, password_hash FROM users WHERE login = 'ai-chat'"), ("disabled", h))
        su.execute("UPDATE users SET status = 'active' WHERE login = 'ai-chat'")
        # 反向 SQL（台账表只由 migrate.sh 建，临时库里可能没有）
        had_ledger = self.q("SELECT to_regclass('schema_migrations')")[0] is not None
        ledger0 = self.q("SELECT sha256, applied_at, run_count FROM schema_migrations WHERE filename = '99zt-platform-reader.sql'") \
            if had_ledger else None
        su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL, "
                   "applied_at timestamptz NOT NULL DEFAULT now(), run_count integer NOT NULL DEFAULT 1)")
        su.execute("INSERT INTO schema_migrations (filename, sha256) VALUES ('99zt-platform-reader.sql', 'x') ON CONFLICT DO NOTHING")
        try:
            su.execute(ROLLBACK.read_text())
            self.assertIsNone(self.q("SELECT to_regclass('platform_reader')")[0])
            self.assertEqual(self.q("SELECT status, password_hash FROM users WHERE login = 'ai-chat'"), ("disabled", None))
            self.assertEqual(self.q("SELECT count(*) FROM auth_session WHERE user_id = %s", self.reader)[0], 0)
            self.assertEqual(self.q("SELECT count(*) FROM schema_migrations WHERE filename = '99zt-platform-reader.sql'")[0], 0)
            self.assertEqual(self.q("SELECT count(*) FROM platform_reader_backup_99zt")[0], 1)
            # 再正迁：表和登记回来了，账号仍是停用（重新合入要手工启用）
            su.execute(MIGRATION.read_text())
            self.assertEqual(self.q("SELECT count(*) FROM platform_reader WHERE user_id = %s", self.reader)[0], 1)
            self.assertEqual(self.q("SELECT status FROM users WHERE login = 'ai-chat'")[0], "disabled")
        finally:
            su.execute("DROP TABLE IF EXISTS platform_reader_backup_99zt")
            if not had_ledger:
                su.execute("DROP TABLE IF EXISTS schema_migrations")
            else:   # 指向用 migrate.sh 建过的库时，把 99zt 原来的台账行放回去（没有就删掉测试插的）
                su.execute("DELETE FROM schema_migrations WHERE filename = '99zt-platform-reader.sql'")
                if ledger0:
                    su.execute("INSERT INTO schema_migrations (filename, sha256, applied_at, run_count) "
                               "VALUES ('99zt-platform-reader.sql', %s, %s, %s)", ledger0)
            if self.q("SELECT to_regclass('platform_reader')")[0] is None:
                su.execute(MIGRATION.read_text())
            self.relogin_reader()

    def test_12_migration_refuses_tenant_account_named_ai_chat(self):
        import psycopg
        with self.assertRaisesRegex(psycopg.errors.RaiseException, "99zt"):
            with self.su.transaction(force_rollback=True):
                self.su.execute("DELETE FROM users WHERE login = 'ai-chat'")
                self.su.execute("INSERT INTO users (tenant_id, login, display_name) VALUES ('t-demo', 'ai-chat', '同名租户账号')")
                self.su.execute(_strip_tx(MIGRATION.read_text()))
        self.assertEqual(self.q("SELECT tenant_id FROM users WHERE id = %s", self.reader), (None,))
        # 还没登记的平台侧 ai-chat：已有密码、或已有有效会话，都算冲突（否则原持有人被升级成全站只读）
        for setup in ("UPDATE users SET password_hash = 'x' WHERE login = 'ai-chat'",
                      "INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT '\\x01', id, now() + interval '1 hour' "
                      "FROM users WHERE login = 'ai-chat'"):
            with self.assertRaisesRegex(psycopg.errors.RaiseException, "还没登记"), self.su.transaction(force_rollback=True):
                self.su.execute("DELETE FROM users WHERE login = 'ai-chat'")
                self.su.execute("INSERT INTO users (tenant_id, login, display_name) VALUES (NULL, 'ai-chat', '同名平台账号')")
                self.su.execute(setup)
                self.su.execute(_strip_tx(MIGRATION.read_text()))
        # 库里另有只差大小写的账号（AI-Chat）：报错中止，先人工处理（带 XFF 时它会被当成登记账号拒绝登录）
        with self.assertRaisesRegex(psycopg.errors.RaiseException, "只差大小写"), self.su.transaction(force_rollback=True):
            self.su.execute("INSERT INTO users (tenant_id, login, display_name) VALUES (%s, 'AI-Chat', 'zz 同名异写')", (self.tenant,))
            self.su.execute(_strip_tx(MIGRATION.read_text()))
        # 已登记（有密码、有会话，正常运行状态）：重跑不报错
        self.assertIsNotNone(self.q("SELECT password_hash FROM users WHERE id = %s", self.reader)[0])
        self.assertTrue(self.q("SELECT count(*) FROM auth_session WHERE user_id = %s AND expires_at > now()", self.reader)[0])
        self.su.execute(MIGRATION.read_text())


if __name__ == "__main__":
    unittest.main()
