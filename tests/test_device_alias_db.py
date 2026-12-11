"""P2-11a 设备别名：归一规则（Python 和库里的 device_alias_norm 对拍）、迁移 99zq 的形状 / 授权 / 反向 SQL、
管理平台三个接口的越权（6 个角色 + AI 巡检账号）、跨代理商隔离、开关关 404、归一后重名 409。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_device_alias_db

库用例要 TEST_DB_DSN（CI 的 python-tests 有临时库），没设时跳过。自己建站（借演示站的租户和组织节点）和代理商，用完删掉；
接口走 newco_api 账号的连接池（同时验证 99zq 的授权够用、不多给）。
"""
import os
import re
import unittest
import uuid
from pathlib import Path
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import api_admin, devalias

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
INIT = ROOT / "deploy" / "db" / "init"
MIGRATION = INIT / "99zq-device-alias.sql"
ROLLBACK = ROOT / "deploy" / "db" / "rollback" / "99zq-device-alias.sql"
CUSTOMER_SIDE = ("demo-admin", "east", "demo-operator", "viewer", "ai-agent")   # 租户管理员（只读演示账号）、管理员、运维员、巡查员、AI 巡检
# 另加 setUpClass 里建的 tadm（能写的租户管理员）
BASE = "/api/admin/projects/{station_id}/devices/{device_id}/aliases"
# 归一对拍样例：全部全角可见字符、全角空格、ASCII 可见字符、非 ASCII 字母（不该变）、中文、首尾 / 中间空格、表情
SAMPLES = ("".join(chr(c) for c in range(0xFF01, 0xFF5F)), "　ＣＨ－１　", "".join(chr(c) for c in range(0x20, 0x7F)),
           "ΑΒΓ Ωmega ДЖ Éé ß", "1号冷机", "  2 号 泵  ", "冷却塔＃３", "a b", "🙂 CT-1", "", "   ", "　　",
           "ｱｲｳ", "①②", "Ｃｈｉｌｌｅｒ　Ａ", "it's", "a\\b")


# 合并前（origin/main 9455de7）/api/admin/me 的实际响应，PROJECT_DEVICE_CONFIG=0、ENERGY_CONFIG=1、PROJECT_STAGE_FLOW=0。
# 来源：git archive 9455de7 导出到临时目录，在 CI 同样的种子库上用 TestClient 以 platform-admin / agent_demo 登录取 GET /api/admin/me，
# 原样写在这里（caps 写成 {功能: (access, scope)}；代理商的 id / 名称由夹具从种子里查，见 _me_baseline）。
ME_CAPS_BASELINE = {
    "platform-admin": {
        "account": ("rw", "self"), "agents": ("rw", "platform"), "alarms": ("rw", "platform"), "audit": ("ro", "platform"),
        "brand": ("rw", "platform"), "devices": ("rw", "platform"), "gateways": ("rw", "platform"),
        "licenses": ("rw", "platform"), "maintenance": ("rw", "platform"), "models": ("rw", "platform"),
        "overview": ("ro", "platform"), "projects": ("rw", "platform"), "registry": ("rw", "platform"),
        "settings": ("rw", "platform"), "twin_layout": ("rw", "platform"), "twin_models": ("ro", "platform"),
        "users": ("rw", "platform")},
    "agent_demo": {
        "account": ("rw", "self"), "agents": ("ro", "agent"), "alarms": ("rw", "agent"), "audit": ("ro", "agent"),
        "brand": ("rw", "agent"), "devices": ("rw", "agent"), "gateways": ("rw", "agent"), "licenses": ("ro", "agent"),
        "maintenance": ("rw", "agent"), "models": ("ro", "agent"), "overview": ("ro", "agent"), "projects": ("rw", "agent"),
        "registry": ("rw", "agent"), "settings": ("none", None), "twin_layout": ("rw", "agent"),
        "twin_models": ("none", None), "users": ("rw", "agent")},
}

def _strip_tx(sql: str) -> str:
    return re.sub(r"^\s*(BEGIN|COMMIT);\s*$", "", sql, flags=re.M)


class AliasPureTest(unittest.TestCase):
    def test_norm_rules(self):
        """全角转半角、只 ASCII 小写、去首尾半角空格；中间空格、中文、非 ASCII 字母不动。"""
        self.assertEqual(devalias.norm("　ＣＨ－１ "), "ch-1")
        self.assertEqual(devalias.norm(" Chiller-A "), "chiller-a")
        self.assertEqual(devalias.norm("１号 冷机"), "1号 冷机")
        self.assertEqual(devalias.norm("ΑΒΓ É"), "ΑΒΓ É")          # 不用 str.lower()
        self.assertEqual(devalias.norm("　 　"), "")

    def test_clean(self):
        self.assertEqual(devalias.clean("  1号冷机　"), "1号冷机")
        self.assertEqual(len(devalias.clean("冷" * 40)), 40)
        for bad in ("", "   ", "　", "冷" * 41, "a\tb", "a\nb", "a‎b", "a b", "a\x7fb"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                devalias.clean(bad)

    def test_flag_default_off(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AI_CHAT", None)
            self.assertIs(devalias.enabled(), False)
            for v, want in (("0", False), ("1", True), ("true", False)):
                os.environ["AI_CHAT"] = v
                self.assertIs(devalias.enabled(), want)

    def test_endpoints_documented(self):
        """读写都是能力表 devices（写 = 平台 + 代理商管理员），分组「设备与网关」，错误码写进了文档。"""
        spec = api.app.openapi()
        p, pd = spec["paths"][BASE], spec["paths"][BASE + "/{alias_id}"]
        for op, write in ((p["get"], False), (p["post"], True), (pd["delete"], True)):
            perm = op["x-permission"]
            self.assertEqual((perm["kind"], perm["feature"], perm["write"]), ("admin", "devices", write))
            self.assertIn("404", op["responses"])
        self.assertEqual(p["post"]["x-permission"]["roles"], ["platform_admin", "agent_admin"])
        self.assertIn("409", p["post"]["responses"])
        self.assertNotIn("patch", p)                                    # 改别名 = 删了重加

    def test_audit_actions_internal(self):
        """别名的审计是内部类（同 device_config.*）：不进客户可见的操作日志；有中文名。"""
        from newco import audit
        for a in ("device_alias.create", "device_alias.delete"):
            self.assertFalse(any(a.startswith(x) for x in api_admin.CUSTOMER_AUDIT_PREFIXES), a)
            self.assertNotEqual(audit.action_name(a), a)

    def test_migration_shape(self):
        """99zq：幂等写法、lock_timeout、newco_api 不给 UPDATE、不给 newco_agent；反向 SQL 先备份再删表、删台账行；
        compose 挂载和开关；init 目录没有回滚文件；文件名排在 99zp 之后。"""
        sql = MIGRATION.read_text(encoding="utf-8")
        body = sql[sql.index("\nBEGIN;"):]
        self.assertIn("SET LOCAL lock_timeout = '5s';", body)
        self.assertIn("CREATE TABLE IF NOT EXISTS device_alias", body)
        self.assertIn("CREATE OR REPLACE FUNCTION device_alias_norm", body)
        self.assertIn("REFERENCES device(id) ON DELETE CASCADE", body)
        self.assertNotRegex(body, r"GRANT[^;]*UPDATE[^;]*device_alias")
        self.assertNotIn("newco_agent", body)
        self.assertTrue(body.rstrip().endswith("COMMIT;"))
        rb = ROLLBACK.read_text(encoding="utf-8").strip().splitlines()
        rb = [x for x in rb if not x.startswith("--")]
        self.assertEqual(rb[:2], ["BEGIN;", "SET LOCAL lock_timeout = '5s';"])
        self.assertLess(rb.index(next(x for x in rb if x.startswith("CREATE TABLE device_alias_backup_99zq"))),
                        rb.index("DROP TABLE IF EXISTS device_alias;"))
        self.assertEqual(rb[-2:], ["DELETE FROM schema_migrations WHERE filename = '99zq-device-alias.sql';", "COMMIT;"])
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("./deploy/db/init/99zq-device-alias.sql:/docker-entrypoint-initdb.d/99zq-device-alias.sql:ro", compose)
        self.assertIn("AI_CHAT: ${AI_CHAT:-0}", compose)
        self.assertEqual(list(INIT.glob("*rollback*")), [])
        names = sorted(p.name for p in INIT.glob("[4-9]*.sql"))
        self.assertEqual(names[names.index(MIGRATION.name) - 1], "99zp-agent-brand.sql")   # 合并时排在最后（99zp 之后）


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AliasDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool

        from newco import auth
        cls.psycopg, cls.auth = psycopg, auth
        cls._flag = os.environ.get("AI_CHAT")
        os.environ["AI_CHAT"] = "1"
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=4, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.stations, cls.tokens = [], {}
        cls.addClassCleanup(cls._finish)
        q = lambda sql, *a: cls.su.execute(sql, a).fetchone()   # noqa: E731
        cls.q = staticmethod(q)
        for login in ("platform-admin", "agent_demo", *CUSTOMER_SIDE):
            tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                           "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (auth.token_hash(tok), login))
            cls.tokens[login] = tok
        cls.agent_a = q("SELECT agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id "
                        "WHERE u.login = 'agent_demo' AND s.role = 'agent_admin' LIMIT 1")[0]
        tag = uuid.uuid4().hex[:6]
        cls.agent_b = q("INSERT INTO agent (code, name) VALUES (%s, %s) RETURNING id", f"zz-al-{tag}", f"测试代理乙 {tag}")[0]
        cls.tenant, cls.ou = q("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'")
        # 种子里的租户管理员 demo-admin 是只读演示账号：另建一个能写的租户管理员；再建代理商乙的管理员（跨代理商隔离两个方向都测）
        cls.users = []
        for login, sql, arg in (("tadm", "INSERT INTO user_scopes (user_id, tenant_id, role) VALUES (%s, %s, 'tenant_admin')", cls.tenant),
                                ("agB", "INSERT INTO user_scopes (user_id, role, agent_id) VALUES (%s, 'agent_admin', %s)", cls.agent_b)):
            uid = q("INSERT INTO users (tenant_id, login, display_name) VALUES (%s, %s, %s) RETURNING id",
                    cls.tenant if login == "tadm" else None, f"zz-al-{login}-{tag}", login)[0]
            cls.users.append(uid)
            cls.su.execute(sql, (uid, arg))
            tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')",
                           (auth.token_hash(tok), uid))
            cls.tokens[login] = tok

    @classmethod
    def _finish(cls):
        try:
            if cls.stations:
                cls.su.execute("DELETE FROM device WHERE station_id = ANY(%s)", (cls.stations,))   # 别名随设备级联删
                cls.su.execute("DELETE FROM station WHERE id = ANY(%s)", (cls.stations,))
        finally:
            cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
            cls.su.execute("DELETE FROM user_scopes WHERE user_id = ANY(%s)", (cls.users,))
            cls.su.execute("DELETE FROM users WHERE id = ANY(%s)", (cls.users,))
            cls.su.execute("DELETE FROM agent WHERE id = %s", (cls.agent_b,))
            if cls._flag is None:
                os.environ.pop("AI_CHAT", None)
            else:
                os.environ["AI_CHAT"] = cls._flag
            api.pool = cls._orig
            cls.pool.close()
            cls.su.close()

    # ---------- 造数据 ----------
    def station(self, agent=None):
        sid = self.q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, '测试站·别名', %s) RETURNING id",
                     self.tenant, self.ou, f"zz-al-{uuid.uuid4().hex[:8]}", agent or self.agent_a)[0]
        self.stations.append(sid)
        return sid

    def dev(self, sid, code=None, managed_by="db", status="active"):
        code = code or f"zz-d{uuid.uuid4().hex[:6]}"
        return self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, managed_by, status) "
                      "VALUES (%s, %s, %s, %s, 'compressor', %s, %s) RETURNING id",
                      self.tenant, sid, code, "测试 " + code, managed_by, status)[0]

    def add_raw(self, did, alias, source="manual"):
        return self.q("INSERT INTO device_alias (device_id, alias, source) VALUES (%s, %s, %s) RETURNING id", did, alias, source)[0]

    def aliases(self, *dids):
        return self.su.execute("SELECT device_id, alias, source FROM device_alias WHERE device_id = ANY(%s) ORDER BY id",
                               (list(dids),)).fetchall()

    def audits(self, sid):
        return self.su.execute("SELECT action, target_id, detail, actor_login FROM audit_log WHERE station_id = %s "
                               "AND action LIKE 'device_alias.%%' ORDER BY id", (sid,)).fetchall()

    def req(self, who, method, path, **kw):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        if who:
            cl.cookies.set(self.auth.COOKIE, self.tokens[who])
        return cl.request(method, path, **kw)

    def url(self, sid, did, aid=None):
        return BASE.format(station_id=sid, device_id=did) + (f"/{aid}" if aid is not None else "")

    def add(self, sid, did, alias, who="platform-admin"):
        return self.req(who, "POST", self.url(sid, did), json={"alias": alias})

    def calls(self, sid, did, aid):
        """三个接口各一条，外加「请求体本身就不对」的：权限 / 开关 / 可见范围要先于内容校验。"""
        return [("GET", self.url(sid, did), None), ("POST", self.url(sid, did), {"alias": "zz 新别名"}),
                ("POST", self.url(sid, did), {"alias": "   "}), ("POST", self.url(sid, did), {"alias": "冷" * 41}),
                ("DELETE", self.url(sid, did, aid), None)]

    # ---------- 权限 ----------
    def test_roles_and_scope(self):
        """客户侧四个角色和 AI 巡检账号 403、未登录 401、代理商对别家项目 404（跨代理商隔离）、项目路径里塞别的项目的设备 / 别名 404，
        被拒的都不改库、不记审计。平台管理员任意项目、代理商本代理商项目都能读写。"""
        st, other = self.station(self.agent_a), self.station(self.agent_b)
        d, d_o = self.dev(st), self.dev(other)
        a, a_o = self.add_raw(d, "zz 甲"), self.add_raw(d_o, "zz 乙")
        mine, theirs = self.calls(st, d, a), self.calls(other, d_o, a_o)
        before = self.aliases(d, d_o)
        for who in (*CUSTOMER_SIDE, "tadm"):
            for m, p, b in mine:
                with self.subTest(who=who, m=m, p=p, b=b):
                    self.assertEqual(self.req(who, m, p, json=b).status_code, 403)
        for m, p, b in mine:
            with self.subTest(who=None, m=m, p=p):
                self.assertEqual(self.req(None, m, p, json=b).status_code, 401)
        crossed = theirs + [("GET", self.url(st, d_o), None), ("POST", self.url(st, d_o), {"alias": "x"}),   # 别家设备挂在自己项目路径下
                            ("DELETE", self.url(st, d_o, a_o), None), ("DELETE", self.url(st, d, a_o), None)]   # 别家的别名挂在自己设备下
        for m, p, b in crossed:
            with self.subTest(agent="other", m=m, p=p):
                r = self.req("agent_demo", m, p, json=b)
                self.assertEqual((r.status_code, r.json()["code"]), (404, "not_found"))
        for m, p, b in mine:                                                     # 反方向：代理商乙看不到甲的项目
            with self.subTest(agent="B", m=m, p=p):
                self.assertEqual(self.req("agB", m, p, json=b).status_code, 404)
        self.assertEqual(self.req("platform-admin", "DELETE", self.url(st, d, a_o)).status_code, 404)   # 平台也不能跨设备删
        self.assertEqual(self.aliases(d, d_o), before)
        self.assertEqual((self.audits(st), self.audits(other)), ([], []))
        # 允许的：代理商本代理商项目、平台任意项目
        for who, sid, did in (("agent_demo", st, d), ("platform-admin", other, d_o)):
            with self.subTest(ok=who):
                r = self.req(who, "GET", self.url(sid, did))
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(r.json()["device_id"], did)
                r = self.add(sid, did, "zz 新别名", who)
                self.assertEqual(r.status_code, 201, r.text)
                new = r.json()
                self.assertEqual((new["alias"], new["source"]), ("zz 新别名", "manual"))
                self.assertEqual([x["alias"] for x in self.req(who, "GET", self.url(sid, did)).json()["items"]][-1], "zz 新别名")
                r = self.req(who, "DELETE", self.url(sid, did, new["id"]))
                self.assertEqual((r.status_code, r.json()["id"]), (200, new["id"]))
                self.assertEqual([x[0] for x in self.audits(sid)], ["device_alias.create", "device_alias.delete"])
        self.assertEqual(self.audits(st)[0][3], "agent_demo")
        self.assertEqual(self.audits(st)[0][2]["alias"], "zz 新别名")
        r = self.add(st, d, "zz 看操作人", "agent_demo")
        self.assertEqual(self.q("SELECT created_by FROM device_alias WHERE id = %s", r.json()["id"]),
                         self.q("SELECT id FROM users WHERE login = 'agent_demo'"))
        self.assertEqual(self.q("SELECT created_by FROM device_alias WHERE id = %s", a), (None,))   # 造数据那条没动

    def test_flag_off_404(self):
        """AI_CHAT=0：三个接口对平台管理员也 404（别名内容不合格也是 404；请求体结构错误由 FastAPI 先回 422，同现有开关），不改库。"""
        st = self.station()
        d = self.dev(st)
        a = self.add_raw(d, "zz 甲")
        with mock.patch.dict(os.environ, {"AI_CHAT": "0"}):
            for m, p, b in self.calls(st, d, a) + [("DELETE", self.url(st, d, 999999999), None)]:
                with self.subTest(m=m, p=p, b=b):
                    r = self.req("platform-admin", m, p, json=b)
                    self.assertEqual((r.status_code, r.json()["code"]), (404, "not_found"))
        self.assertEqual(self.aliases(d), [(d, "zz 甲", "manual")])

    def _me_baseline(self, who):
        """合并前的 /api/admin/me 完整响应（features 不含 ai_chat）。"""
        caps = {k: {"access": a, "scope": sc} for k, (a, sc) in ME_CAPS_BASELINE[who].items()}
        features = {"project_device_config": False, "energy_config": True, "project_stage_flow": False}
        if who == "platform-admin":
            return {"username": "platform-admin", "display_name": "平台管理员", "tenant_id": None, "roles": ["platform_admin"],
                    "role": "platform_admin", "role_name": "平台管理员", "customer_side": False, "caps": caps, "features": features,
                    "scopes": [{"kind": "platform", "label": "全部（整个平台）", "org_unit": None, "role": "platform_admin",
                                "role_name": "平台管理员", "station": None, "tenant_id": None}]}
        name = self.q("SELECT name FROM agent WHERE id = %s", self.agent_a)[0]
        return {"username": "agent_demo", "display_name": "示例代理商管理员", "tenant_id": None, "roles": ["agent_admin"],
                "role": "agent_admin", "role_name": "代理商管理员", "customer_side": False, "caps": caps, "features": features,
                "scopes": [{"agent": {"id": self.agent_a, "name": name}, "kind": "agent", "label": f"代理商「{name}」名下全部站点",
                            "org_unit": None, "role": "agent_admin", "role_name": "代理商管理员", "station": None, "tenant_id": None}]}

    def test_flag_off_old_responses_match_baseline(self):
        """开关关着时旧接口和合并前（origin/main 9455de7）逐字段相同，对照写死的基线，不是本分支开 / 关互比：
        /api/admin/me（平台管理员、代理商管理员）除 features.ai_chat = false 外整份和合并前相同；
        设备有别名时，项目用电配置（电表）的响应仍是合并前的字段和值。"""
        st = self.station()
        meter = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, managed_by) "
                       "VALUES (%s, %s, 'zz-m1', '测试电表', 'meter', 'db') RETURNING id", self.tenant, st)[0]
        self.add_raw(meter, "zz 总表")
        env = {"AI_CHAT": "0", "PROJECT_DEVICE_CONFIG": "0", "ENERGY_CONFIG": "1", "PROJECT_STAGE_FLOW": "0"}
        with mock.patch.dict(os.environ, env):
            me = {who: self.req(who, "GET", "/api/admin/me").json() for who in ("platform-admin", "agent_demo")}
            meters = self.req("platform-admin", "GET", f"/api/admin/projects/{st}/energy-meters").json()
        # /api/admin/me：除 features.ai_chat 外，整份响应和合并前的基线逐字段相同（平台管理员、代理商管理员各一份）
        for who in ("platform-admin", "agent_demo"):
            with self.subTest(who=who):
                self.assertEqual(me[who]["features"].pop("ai_chat"), False)
                self.assertEqual(me[who]["features"].pop("model_spec"), False)   # #159 加的键，关时为 false
                self.assertEqual(me[who], self._me_baseline(who))
        with mock.patch.dict(os.environ, {**env, "PROJECT_DEVICE_CONFIG": "1", "ENERGY_CONFIG": "0", "PROJECT_STAGE_FLOW": "1"}):
            self.assertEqual(self.req("platform-admin", "GET", "/api/admin/me").json()["features"],
                             {"project_device_config": True, "energy_config": False, "project_stage_flow": True, "ai_chat": False, "model_spec": False})
        # 合并前的项目用电配置：字段集合和值（没配置的电表）
        self.assertEqual(meters, {"station_id": st, "items": [{
            "device_id": meter, "code": "zz-m1", "name": "测试电表", "status": "active", "configured": False, "is_total": False,
            "category_code": None, "category_name": None, "category_status": None, "subitem_id": None, "subitem_name": None,
            "area_id": None, "measures_device_id": None, "max_kw": None, "updated_at": None}]})

    def test_manual_cap_concurrent(self):
        """第 20、21 个手工别名并发加：advisory 锁让两个请求排队，最后只有 20 个 manual（一个 201、一个 409 limit_reached）。
        处理函数在拿锁之后、数数量之前调 devalias.norm，这里让它慢 0.5 秒：没有锁时两个请求都会数到 19、都插进去。"""
        import threading
        import time
        st = self.station()
        d = self.dev(st)
        for i in range(devalias.MAX_MANUAL - 1):
            self.add_raw(d, f"zz 预置 {i}")
        real = devalias.norm

        def slow(s):
            time.sleep(0.5)
            return real(s)
        codes = []
        with mock.patch.object(devalias, "norm", slow):
            ts = [threading.Thread(target=lambda n=n: codes.append(self.add(st, d, f"zz 并发 {n}").status_code)) for n in (1, 2)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
        self.assertEqual(sorted(codes), [201, 409])
        self.assertEqual(self.q("SELECT count(*) FROM device_alias WHERE device_id = %s AND source = 'manual'", d), (devalias.MAX_MANUAL,))

    # ---------- 校验 ----------
    def test_normalized_duplicates(self):
        """同一台设备下归一后重名 409 already_exists（全角 / 大小写 / 首尾空白；学来的也算）；别的设备可以同名；
        空、超长、控制字符 422；YAML 管理的、已移出的设备也能加；删了可以重加；手工别名上限 409 limit_reached。"""
        st = self.station()
        d, d2 = self.dev(st), self.dev(st)
        r = self.add(st, d, "  CH-1 冷机　")
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["alias"], "CH-1 冷机")
        for dup in ("ch-1 冷机", "ＣＨ－１　冷机", "　Ch-1 冷机 "):
            with self.subTest(dup=dup):
                r = self.add(st, d, dup)
                self.assertEqual((r.status_code, r.json()["code"]), (409, "already_exists"))
                self.assertIn("CH-1 冷机", r.json()["detail"])
        self.assertEqual(self.add(st, d, "CH-1  冷机").status_code, 201)            # 中间空格个数不同不算重名（留给找设备）
        self.assertEqual(self.add(st, d2, "ch-1 冷机").status_code, 201)            # 别的设备可以同名（找设备时按歧义处理）
        self.add_raw(d, "学来的", "learned")
        r = self.add(st, d, " 学来的 ")
        self.assertEqual((r.status_code, r.json()["code"]), (409, "already_exists"))
        for bad in ("", "   ", "　", "冷" * 41, "a\nb", "a‮b"):
            with self.subTest(bad=bad):
                r = self.add(st, d, bad)
                self.assertEqual((r.status_code, r.json()["code"]), (422, "validation_failed"))
        self.assertEqual(self.add(st, d, "冷" * 40).status_code, 201)
        self.assertEqual(self.req("platform-admin", "POST", self.url(st, d), json={"alias": "x", "source": "learned"}).status_code, 422)
        for kw in ({"managed_by": "yaml"}, {"status": "retired"}):
            with self.subTest(**kw):
                self.assertEqual(self.add(st, self.dev(st, **kw), "zz 别名").status_code, 201)
        # 删了重加
        aid = next(x["id"] for x in self.req("platform-admin", "GET", self.url(st, d)).json()["items"] if x["alias"] == "CH-1 冷机")
        self.assertEqual(self.req("platform-admin", "DELETE", self.url(st, d, aid)).status_code, 200)
        self.assertEqual(self.req("platform-admin", "DELETE", self.url(st, d, aid)).status_code, 404)
        self.assertEqual(self.add(st, d, "ch-1 冷机").status_code, 201)
        # 上限：手工 20 个（学来的不算）
        n = self.q("SELECT count(*) FROM device_alias WHERE device_id = %s AND source = 'manual'", d)[0]
        for i in range(devalias.MAX_MANUAL - n):
            self.assertEqual(self.add(st, d, f"zz 填充 {i}").status_code, 201)
        r = self.add(st, d, "zz 再来一个")
        self.assertEqual((r.status_code, r.json()["code"]), (409, "limit_reached"))
        items = self.req("platform-admin", "GET", self.url(st, d)).json()["items"]
        self.assertEqual(len(items), devalias.MAX_MANUAL + 1)
        self.assertEqual([x["source"] for x in items].count("learned"), 1)

    def test_sql_and_python_norm_agree(self):
        """库里的 device_alias_norm 和 devalias.norm 对同一批样例结果相同；生成列 alias_norm 就是它。"""
        for s in SAMPLES:
            with self.subTest(s=s):
                self.assertEqual(self.q("SELECT device_alias_norm(%s)", s)[0], devalias.norm(s))
        st = self.station()
        d = self.dev(st)
        aid = self.add_raw(d, "ＣＨ－１ 冷机")
        self.assertEqual(self.q("SELECT alias, alias_norm FROM device_alias WHERE id = %s", aid), ("ＣＨ－１ 冷机", "ch-1 冷机"))

    # ---------- 库 ----------
    def test_constraints_and_cascade(self):
        """库里兜底：归一后重名、超长、归一后为空、source 不认识都拒；删设备时别名级联删掉。"""
        st = self.station()
        d = self.dev(st)
        self.add_raw(d, "Pump A")
        E = self.psycopg.errors
        for alias, src, err in (("ｐｕｍｐ ａ", "manual", E.UniqueViolation), ("冷" * 41, "manual", E.CheckViolation),
                                ("　 ", "manual", E.CheckViolation), ("x", "auto", E.CheckViolation)):
            with self.subTest(alias=alias, src=src), self.assertRaises(err):
                self.add_raw(d, alias, src)
        self.su.execute("DELETE FROM device WHERE id = %s", (d,))
        self.assertEqual(self.aliases(d), [])

    def test_db_grants_rollback_and_rerun(self):
        """newco_api：能查、按列插（含 learned）、删；不能改、不能自己写 id / created_at；newco_agent 读不到。
        迁移原样连跑两遍不报错；反向 SQL 先备份再删表、函数和台账行；之后再正迁（都在事务里做，最后回滚）。"""
        st = self.station()
        d = self.dev(st)
        aid = self.add_raw(d, "zz 原有")
        E = self.psycopg.errors
        with self.pool.connection() as c:
            for sql, args in (("UPDATE device_alias SET alias = 'x' WHERE id = %s", (aid,)),
                              ("INSERT INTO device_alias (id, device_id, alias) VALUES (-1, %s, 'x')", (d,)),
                              ("INSERT INTO device_alias (device_id, alias, created_at) VALUES (%s, 'x', now())", (d,))):
                with self.subTest(sql=sql), self.assertRaises(E.InsufficientPrivilege):
                    c.execute(sql, args)
            lid = c.execute("INSERT INTO device_alias (device_id, alias, source) VALUES (%s, 'zz 学来', 'learned') RETURNING id",
                            (d,)).fetchone()[0]
            c.execute("SELECT id, alias_norm FROM device_alias WHERE id = %s", (lid,)).fetchone()
            c.execute("DELETE FROM device_alias WHERE id = %s", (lid,))
        with self.su.transaction(force_rollback=True):
            self.su.execute("SET LOCAL ROLE newco_agent")
            with self.assertRaises(E.InsufficientPrivilege), self.su.transaction():
                self.su.execute("SELECT 1 FROM device_alias")
            self.su.execute("RESET ROLE")
            fwd = _strip_tx(MIGRATION.read_text(encoding="utf-8"))
            self.su.execute(fwd)
            self.su.execute(fwd)                                                  # 连跑两遍（幂等）
            self.assertEqual(self.aliases(d), [(d, "zz 原有", "manual")])          # 重跑不动已有数据
            self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL, "
                            "applied_at timestamptz NOT NULL DEFAULT now(), run_count integer NOT NULL DEFAULT 1)")
            self.su.execute("INSERT INTO schema_migrations (filename, sha256) VALUES ('99zq-device-alias.sql', 'x') ON CONFLICT DO NOTHING")
            self.su.execute(_strip_tx(ROLLBACK.read_text(encoding="utf-8")))
            self.assertEqual(self.q("SELECT to_regclass('device_alias'), to_regprocedure('device_alias_norm(text)')"), (None, None))
            self.assertIsNone(self.q("SELECT 1 FROM schema_migrations WHERE filename = '99zq-device-alias.sql'"))
            self.assertIn((d, "zz 原有", "manual"),
                          self.su.execute("SELECT device_id, alias, source FROM device_alias_backup_99zq").fetchall())
            self.su.execute(fwd)                                                  # 再正迁
            self.assertEqual(self.q("SELECT count(*) FROM device_alias WHERE device_id = %s", d), (0,))
            self.su.execute("SET LOCAL ROLE newco_api")
            self.su.execute("INSERT INTO device_alias (device_id, alias) VALUES (%s, 'zz 再正迁')", (d,))


if __name__ == "__main__":
    unittest.main()
