"""二期第 17 段 PR-F：指派候选人接口 GET /api/admin/alarms/{id}/assignees 和 authz.station_users 的数据库测试，以 newco_api 库账号
经真实中间件跑。没设 TEST_DB_DSN 时跳过（CI python-tests 有临时库）。编号对应 s17-rescope §1.2 的验收 1–4（5 = test_openapi /
test_admin_caps / test_authz；第 16 段的 test_admin_alarms_db 不改断言）。test_01 和它的夹具从 #58（feat/p2-17b1-notify-loop，
8e32924）的 test_notify_db.py test_b01 搬来。

写的东西都带 zz-s17f 前缀（账号、组织 / 站 / 代理商 / 租户、告警规则 zz_s17f*），整类结束删掉；指派写的审计只追加，留在临时库。
「项目甲」= st-lab-01（无锡示例代理商，agent_demo 管），「项目乙」= st-demo-01（直营），「深层站」挂在三级组织树最底下、属停用代理商，
「乙租户站」在另一个租户。"""
import os
import unittest

DSN = os.environ.get("TEST_DB_DSN")
Q = "zz_s17f"
QL = "zz-s17f"
# 发会话的账号（停用账号登录不了，不发）
CALLERS = ("pa", "ag", "agx", "ta", "ta2", "sm", "op", "mix", "op2", "vw", "ai", "ro", "ou", "exp")


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AlarmAssigneesDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth
        cls.api, cls.auth = api, auth
        su = cls.su = psycopg.connect(DSN, autocommit=True)
        su.execute("GRANT USAGE ON SCHEMA public TO newco_api")
        su.execute("GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, ingest_batch, roles TO newco_api")
        cls.clean_all()
        sid = dict(su.execute("SELECT code, id FROM station").fetchall())
        cls.SA, cls.SB = sid["st-lab-01"], sid["st-demo-01"]
        cls.tenant = su.execute("SELECT tenant_id FROM station WHERE id = %s", (cls.SA,)).fetchone()[0]
        # 组织树多级（甲 → 乙 → 丙，站挂在丙）、停用代理商、另一个租户
        direct = su.execute("SELECT id FROM agent WHERE code = 'ag-direct'").fetchone()[0]
        dis_ag = su.execute("INSERT INTO agent (code, name, status) VALUES (%s, %s, 'disabled') RETURNING id",
                            (QL + "-ag", QL + " 停用代理商")).fetchone()[0]
        ou = []
        for i in range(3):
            ou.append(su.execute("INSERT INTO org_unit (tenant_id, name, kind, parent_id) VALUES (%s, %s, 'site', %s) RETURNING id",
                                 (cls.tenant, f"{QL} 节点{i}", ou[-1] if ou else None)).fetchone()[0])
        cls.SX = su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                            (cls.tenant, ou[2], QL + "-sx", QL + " 深层站", dis_ag)).fetchone()[0]
        su.execute("INSERT INTO tenant (id, name) VALUES (%s, %s)", (QL + "-t2", QL + " 乙租户"))
        ou2 = su.execute("INSERT INTO org_unit (tenant_id, name, kind) VALUES (%s, %s, 'site') RETURNING id",
                         (QL + "-t2", QL + " 乙厂")).fetchone()[0]
        cls.ST2 = su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                             (QL + "-t2", ou2, QL + "-st2", QL + " 乙租户站", direct)).fetchone()[0]
        cls.uid = {k: su.execute("SELECT id FROM users WHERE login = %s", (v,)).fetchone()[0] for k, v in
                   {"pa": "platform-admin", "ag": "agent_demo", "ro": "demo-admin", "ai": "ai-agent", "lab": "lab",
                    "dop": "demo-operator"}.items()}

        def user(key, grants, tenant=None, status="active"):
            tenant = None if tenant == "platform" else tenant or cls.tenant
            u = cls.uid[key] = su.execute("INSERT INTO users (tenant_id, login, display_name, status) VALUES (%s, %s, %s, %s) "
                                          "RETURNING id", (tenant, f"{QL}-{key}", f"{QL}-{key}", status)).fetchone()[0]
            for role, col, val, exp in grants:
                su.execute(f"INSERT INTO user_scopes (user_id, tenant_id, role, {col}, expires_at) VALUES (%s, %s, %s, %s, {exp})",
                           (u, tenant, role, val))
        G = "NULL"
        user("ta", [("tenant_admin", "station_id", None, G)])
        user("ta2", [("tenant_admin", "station_id", None, G)], tenant=QL + "-t2")
        user("sm", [("site_manager", "station_id", cls.SA, G)])
        user("op", [("operator", "station_id", cls.SA, G)])
        user("op2", [("operator", "station_id", cls.SB, G)])
        user("vw", [("viewer", "station_id", cls.SA, G)])
        user("mix", [("operator", "station_id", cls.SA, G), ("site_manager", "station_id", cls.SA, G)])   # 同站两个角色 → 取高的
        user("dis", [("operator", "station_id", cls.SA, G)], status="disabled")
        user("exp", [("operator", "station_id", cls.SA, "now() - interval '1 minute'"),
                     ("viewer", "station_id", cls.SB, "now() + interval '1 day'")])
        user("ou", [("operator", "org_unit_id", ou[0], G), ("viewer", "org_unit_id", ou[1], G)])
        user("agd", [("agent_admin", "agent_id", dis_ag, G)], tenant="platform")   # 代理商管理员是平台侧账号
        # 另一个代理商（直营，项目乙和乙租户站都属它，跨租户）的管理员。平台侧账号只能有平台 / 代理商角色（99c 归属触发器），
        # 所以代理商管理员看得到的站都是本代理商的，候选人按代理商口径（不做客户侧过滤）
        user("agx", [("agent_admin", "agent_id", direct, G)], tenant="platform")
        cls.tokens = {}
        for k in CALLERS:
            tok = auth.new_token()
            su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')",
                       (auth.token_hash(tok), cls.uid[k]))
            cls.tokens[k] = tok
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=3, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        # 每个站一条未关闭的告警
        cls.alarm = {}
        for key, station in (("A", cls.SA), ("B", cls.SB), ("X", cls.SX), ("T2", cls.ST2)):
            tid = su.execute("SELECT tenant_id FROM station WHERE id = %s", (station,)).fetchone()[0]
            cls.alarm[key] = su.execute("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at) "
                                        "VALUES (%s, %s, %s, 'zz', 'warning', %s, now()) RETURNING id",
                                        (tid, station, Q, QL)).fetchone()[0]

    @classmethod
    def clean_all(cls):
        su = cls.su
        su.execute("DELETE FROM alarm WHERE rule LIKE %s", (Q + "%",))
        su.execute("DELETE FROM auth_session WHERE user_id IN (SELECT id FROM users WHERE login LIKE %s)", (QL + "-%",))
        su.execute("DELETE FROM users WHERE login LIKE %s", (QL + "-%",))   # user_scopes 级联
        su.execute("DELETE FROM station WHERE code LIKE %s", (QL + "-%",))
        su.execute("DELETE FROM org_unit WHERE name LIKE %s AND parent_id IS NOT NULL", (QL + "%",))
        su.execute("DELETE FROM org_unit WHERE name LIKE %s AND parent_id IS NOT NULL", (QL + "%",))
        su.execute("DELETE FROM org_unit WHERE name LIKE %s", (QL + "%",))
        su.execute("DELETE FROM tenant WHERE id = %s", (QL + "-t2",))
        su.execute("DELETE FROM agent WHERE code = %s", (QL + "-ag",))

    @classmethod
    def tearDownClass(cls):
        cls.api.pool = cls._orig_pool
        cls.pool.close()
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
        cls.clean_all()
        cls.su.close()

    def tearDown(self):
        self.su.execute("UPDATE alarm SET assignee_id = NULL WHERE rule LIKE %s", (Q + "%",))

    # ---------- 工具 ----------
    def req(self, who, method, path, **kw):
        self.client.cookies.clear()
        cookies = {self.auth.COOKIE: self.tokens[who]} if who else {}
        return self.client.request(method, path, cookies=cookies, **kw)

    def cands(self, who, key):
        """调用者看到的候选人：{账号键: role}（本类没登记的账号记成 #id，例如别的测试文件留下的同站账号）。"""
        r = self.req(who, "GET", f"/api/admin/alarms/{self.alarm[key]}/assignees")
        self.assertEqual(r.status_code, 200, f"{who} @ {key}: {r.text}")
        items = r.json()["items"]
        inv = {v: k for k, v in self.uid.items()}
        self.assertEqual(len({i["id"] for i in items}), len(items), "同一个人只出现一次")
        return {inv.get(i["id"], f"#{i['id']}"): i["role"] for i in items}

    def assign(self, who, key, to_id):
        return self.req(who, "POST", f"/api/admin/alarms/{self.alarm[key]}/assign", json={"assignee_id": to_id})

    # ---------- 1. 反查和正查等价（#58 test_b01） ----------
    def test_01_station_users_equals_load(self):
        from newco import authz
        su = self.su
        # 全站只读账号（P2-12c，登记在 platform_reader，例如 ai-chat）排除在外：它不是站上的人，正查（会话里带登记标记时）看得见全部站，
        # 反查有意不含它（不进用户列表、人数统计、指派候选人）。这里另外钉住它在任何站的反查里都不出现
        readers = {r[0] for r in su.execute("SELECT user_id FROM platform_reader")}
        self.assertTrue(readers)
        users = [u for u in su.execute("SELECT id, login, status FROM users").fetchall() if u[0] not in readers]
        stations = [r[0] for r in su.execute("SELECT id FROM station")]
        rev = {s: authz.station_users(su, s) for s in stations}
        self.assertFalse(readers & {uid for r in rev.values() for uid in r})
        for uid, login, status in users:
            p = authz.load(su, {"id": uid})
            for s in stations:
                want = p.roles(s) if status == "active" else None   # 停用账号一律不出现
                self.assertEqual(rev[s].get(uid), want, f"{login} @ 站 {s}")
        # 钉几个关键格，防止两边一起错
        u = self.uid
        self.assertEqual(rev[self.SX].get(u["ou"]), frozenset({"operator", "viewer"}))   # 组织树多级：两个上级节点的授权
        self.assertNotIn(u["agd"], rev[self.SX])                                         # 停用代理商
        self.assertNotIn(u["exp"], rev[self.SA])                                         # 过期授权
        self.assertEqual(rev[self.SB].get(u["exp"]), frozenset({"viewer"}))              # 未过期的照常
        self.assertNotIn(u["dis"], rev[self.SA])                                         # 停用账号
        self.assertEqual(rev[self.SA].get(u["ta"]), frozenset({"tenant_admin"}))          # 整租户
        self.assertNotIn(u["ta2"], rev[self.SA])                                         # 别的租户
        self.assertEqual(rev[self.ST2].get(u["ta2"]), frozenset({"tenant_admin"}))
        self.assertEqual(rev[self.SA].get(u["ag"]), frozenset({"agent_admin"}))           # 代理商（甲站属 agent_demo）
        self.assertNotIn(u["ag"], rev[self.SB])
        self.assertEqual(rev[self.ST2].get(u["pa"]), frozenset({"platform_admin"}))

    # ---------- 2. 指派接口接受的集合 = 调用者自己的候选人列表（二期第 18 段 PR-G 起由「子集」改成「相等」，s18-design §2.2 / §2.6 第 5、8 条） ----------
    def test_02_candidates_are_assignable(self):
        users = self.su.execute("SELECT id, login FROM users").fetchall()
        seen = 0
        # 每个有写能力的调用者，在每个看得到的站上：全库账号逐个调指派，200 的集合恰好等于他看到的候选人
        for who in ("pa", "ag", "agx", "ta", "ta2", "sm", "op", "mix", "op2", "ou"):
            for key in self.alarm:
                r = self.req(who, "GET", f"/api/admin/alarms/{self.alarm[key]}/assignees")
                if r.status_code == 403:
                    continue
                self.assertEqual(r.status_code, 200, f"{who} @ {key}: {r.text}")
                ids = {i["id"] for i in r.json()["items"]}
                self.assertTrue(ids, f"{who} @ {key}")
                ok = set()
                for uid, login in users:
                    a = self.assign(who, key, uid)
                    self.assertIn(a.status_code, (200, 422), f"{who} @ {key} → {login}: {a.text}")
                    if a.status_code == 200:
                        ok.add(uid)
                    else:
                        self.assertEqual(a.json()["code"], "invalid_assignee")
                self.assertEqual(ok, ids, f"{who} @ {key}")
                seen += len(ok)
        self.assertGreater(seen, 30)
        r = self.assign("pa", "A", self.uid["ro"])   # 只读账号（demo-admin）不在候选里，也指派不进去了
        self.assertEqual((r.status_code, r.json()["code"]), (422, "invalid_assignee"))

    # ---------- 3. 客户侧过滤；不该出现的人不出现在任何人的列表里；角色 = 该站最高角色 ----------
    def test_03_customer_side_and_exclusions(self):
        # 平台 / 本代理商：内部账号照列，角色取该站上的最高角色
        for who in ("pa", "ag"):
            got = self.cands(who, "A")
            self.assertEqual({k: got.get(k) for k in ("pa", "ag", "agx", "ta", "sm", "op", "mix", "lab")},
                             {"pa": "platform_admin", "ag": "agent_admin", "agx": None, "ta": "tenant_admin",
                              "sm": "site_manager", "op": "operator", "mix": "site_manager", "lab": "site_manager"}, who)
        # 客户侧（租户管理员、管理员、运维员）在项目甲：没有平台管理员和代理商管理员
        for who in ("ta", "sm", "op"):
            got = self.cands(who, "A")
            self.assertEqual(got, {"ta": "tenant_admin", "sm": "site_manager", "op": "operator", "mix": "site_manager",
                                   "lab": "site_manager"}, who)
        # 项目乙：直营代理商管理员看得到平台管理员和自己；运维员乙看不到这两个
        for who in ("pa", "agx"):
            got = self.cands(who, "B")
            self.assertEqual({k: got.get(k) for k in ("pa", "agx", "ag", "op2", "op", "ta")},
                             {"pa": "platform_admin", "agx": "agent_admin", "ag": None, "op2": "operator", "op": None,
                              "ta": "tenant_admin"}, who)
        got = self.cands("op2", "B")
        self.assertEqual({k: got.get(k) for k in ("pa", "agx", "op2", "ta")}, {"pa": None, "agx": None, "op2": "operator",
                                                                           "ta": "tenant_admin"})
        # 深层站（停用代理商）：经两级组织节点授权的运维员在；停用代理商的管理员不在；租户管理员看不到平台管理员
        self.assertEqual(self.cands("ta", "X").get("ou"), "operator")
        self.assertNotIn("pa", self.cands("ta", "X"))
        got = self.cands("pa", "X")
        self.assertEqual((got.get("ou"), got.get("pa")), ("operator", "platform_admin"))
        self.assertNotIn("agd", got)
        # 乙租户站：只有乙租户的人（和平台给平台看）
        self.assertEqual(self.cands("ta2", "T2"), {"ta2": "tenant_admin"})
        self.assertEqual(self.cands("agx", "T2"), {"pa": "platform_admin", "agx": "agent_admin", "ta2": "tenant_admin"})
        # 巡查员、AI 巡检账号、别的项目的运维员、停用账号、过期授权、只读账号、停用代理商的管理员不在任何人的列表里
        never = {"vw", "ai", "dis", "exp", "ro", "agd"}
        for who in ("pa", "ag", "agx", "ta", "ta2", "sm", "op", "mix", "op2", "ou"):
            for key in self.alarm:
                r = self.req(who, "GET", f"/api/admin/alarms/{self.alarm[key]}/assignees")
                if r.status_code != 200:
                    continue
                got = self.cands(who, key)
                self.assertEqual(never & set(got), set(), f"{who} @ {key}")
                if key == "A":
                    self.assertNotIn("op2", got, who)
                if key == "B":
                    self.assertNotIn("op", got, who)
                self.assertLessEqual(set(got.values()), {"platform_admin", "agent_admin", "tenant_admin", "site_manager", "operator"})
        # 返回字段
        r = self.req("op", "GET", f"/api/admin/alarms/{self.alarm['A']}/assignees").json()["items"]
        self.assertEqual({tuple(sorted(i)) for i in r}, {("display_name", "id", "login", "role")})
        self.assertEqual([i["role"] for i in r], ["tenant_admin", "site_manager", "site_manager", "site_manager", "operator"])   # 角色从高到低
        self.assertEqual([i["login"] for i in r][1:4], ["lab", QL + "-mix", QL + "-sm"])   # 同角色按登录名

    # ---------- 4. 越权 ----------
    def test_04_forbidden(self):
        A = f"/api/admin/alarms/{self.alarm['A']}/assignees"
        for who in ("vw", "ai", "ro", "exp"):   # 没有写能力（巡查员 / AI 巡检账号 / 只读账号 / 运维员授权已过期、只剩乙站巡查员）
            r = self.req(who, "GET", A)
            self.assertEqual((r.status_code, r.json()["code"]), (403, "forbidden"), f"{who}: {r.text}")
        for who, key in (("op", "B"), ("op2", "A"), ("sm", "X"), ("ta2", "A"), ("ta", "T2"), ("ag", "B"), ("ag", "X"),
                         ("agx", "A"), ("ou", "A")):
            r = self.req(who, "GET", f"/api/admin/alarms/{self.alarm[key]}/assignees")
            self.assertEqual((r.status_code, r.json()["code"]), (403, "out_of_scope"), f"{who} @ {key}: {r.text}")
        missing = self.su.execute("SELECT coalesce(max(id), 0) + 1000 FROM alarm").fetchone()[0]
        r = self.req("pa", "GET", f"/api/admin/alarms/{missing}/assignees")
        self.assertEqual((r.status_code, r.json()["code"]), (404, "not_found"))
        for who in ("ag", "ta", "op"):
            r = self.req(who, "GET", f"/api/admin/alarms/{missing}/assignees")
            self.assertEqual((r.status_code, r.json()["code"]), (403, "out_of_scope"), who)
        self.assertEqual(self.req(None, "GET", A).status_code, 401)


if __name__ == "__main__":
    unittest.main()
