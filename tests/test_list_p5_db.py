"""列表分页 P5（代理商、报备单、账号）数据库测试。没设 TEST_DB_DSN 时跳过（服务器临时库跑）。
逐页翻到底每行恰好一次、越界页 total、facets 不应用本维度、view=brief / ids、账号按账号分页（多条授权只占一行）、待审核角标 total。"""
import os
import unittest

DSN = os.environ.get("TEST_DB_DSN")
N_AGENTS = 25


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ListP5DbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth
        cls.api, cls.auth = api, auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.su.execute("GRANT USAGE ON SCHEMA public TO newco_api")
        cls.su.execute("GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, ingest_batch, roles "
                       "TO newco_api")
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.tok = auth.new_token()
        n = cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                           "FROM users WHERE login = 'platform-admin'", (auth.token_hash(cls.tok),)).rowcount
        assert n == 1, "临时库里没有 platform-admin"
        for i in range(N_AGENTS):
            cls.su.execute("INSERT INTO agent (code, name, status, region_codes) VALUES (%s, %s, %s, %s)",
                           (f"zz-p5-{i:02d}", f"ZZ 五段 {i:02d}", "disabled" if i % 5 == 0 else "active",
                            ["330100"] if i % 2 else ["320500"]))
        # 一个账号挂多条授权：给已有的一个站级账号在其他站上补 viewer 授权
        r = cls.su.execute("SELECT us.user_id FROM user_scopes us WHERE us.station_id IS NOT NULL "
                           "AND (us.expires_at IS NULL OR us.expires_at > now()) ORDER BY us.user_id LIMIT 1").fetchone()
        cls.multi = r[0] if r else None
        if cls.multi:
            cls.su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) SELECT %s, s.tenant_id, 'viewer', s.id "
                           "FROM station s WHERE NOT EXISTS (SELECT 1 FROM user_scopes x WHERE x.user_id = %s AND x.station_id = s.id)",
                           (cls.multi, cls.multi))

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = %s", (cls.auth.token_hash(cls.tok),))
        cls.api.pool = cls._orig
        cls.pool.close()
        cls.su.close()   # 造的数据随临时库一起删

    def get(self, path, _code=200, **p):
        self.client.cookies.clear()
        r = self.client.get(path, params=p, cookies={self.auth.COOKIE: self.tok})
        self.assertEqual(r.status_code, _code, r.text)
        return r.json()

    def walk(self, path, size, **p):
        seen, page = [], 1
        while True:
            r = self.get(path, page=page, page_size=size, **p)
            seen += [x["id"] for x in r["items"]]
            if page * size >= r["total"]:
                return seen, r["total"]
            page += 1

    def test_agents_pages_each_once_and_out_of_range(self):
        ids, total = self.walk("/api/admin/agents", 7, q="zz-p5")
        self.assertEqual(total, N_AGENTS)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), N_AGENTS)
        r = self.get("/api/admin/agents", q="zz-p5", page=99, page_size=10)
        self.assertEqual((r["items"], r["total"]), ([], N_AGENTS))
        self.get("/api/admin/agents", 400, sort="bogus")
        self.get("/api/admin/agents", 400, status="nope")
        self.get("/api/admin/agents", 400, province="3301")

    def test_agents_facets_filters_brief_ids(self):
        r = self.get("/api/admin/agents", q="zz-p5", status="active", facets="status,province", summary=1)
        self.assertEqual(r["total"], 20)
        self.assertEqual(r["facets"]["status"], {"active": 20, "disabled": 5})   # status 维度不应用 status 筛选
        self.assertEqual(sum(r["facets"]["province"].values()), 20)               # province 维度应用 status 筛选
        self.assertEqual(r["facets"]["province"].get("330000"), sum(1 for i in range(N_AGENTS) if i % 2 and i % 5))
        self.assertGreaterEqual(r["summary"]["agents"], N_AGENTS)
        r = self.get("/api/admin/agents", q="zz-p5", province="330000")
        self.assertEqual(r["total"], sum(1 for i in range(N_AGENTS) if i % 2))
        r = self.get("/api/admin/agents", view="brief", q="zz-p5-03")
        self.assertEqual(set(r["items"][0]), {"id", "code", "name", "status", "is_direct", "region_codes"})
        one = r["items"][0]["id"]
        r = self.get("/api/admin/agents", view="brief", ids=str(one))
        self.assertEqual([x["id"] for x in r["items"]], [one])
        r = self.get("/api/admin/agents", sort="name", q="zz-p5", page_size=3)
        self.assertEqual([x["code"] for x in r["items"]], ["zz-p5-00", "zz-p5-01", "zz-p5-02"])

    def test_users_paged_by_account(self):
        ids, total = self.walk("/api/admin/users", 3)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), total)
        want = self.su.execute("SELECT count(DISTINCT user_id) FROM user_scopes WHERE expires_at IS NULL OR expires_at > now()").fetchone()[0]
        self.assertEqual(total, want)
        if self.multi:
            n = self.su.execute("SELECT count(*) FROM user_scopes WHERE user_id = %s AND (expires_at IS NULL OR expires_at > now())",
                                (self.multi,)).fetchone()[0]
            self.assertGreaterEqual(n, 2)
            r = self.get("/api/admin/users", page_size=100)
            rows = [u for u in r["items"] if u["id"] == self.multi]
            self.assertEqual(len(rows), 1)
            self.assertEqual(len(rows[0]["grants"]), n)
        r = self.get("/api/admin/users", facets="role", role="viewer")
        self.assertEqual(r["total"], r["facets"]["role"].get("viewer", 0))
        self.assertEqual(r["total_all"], want)
        self.get("/api/admin/users", 400, role="nope")

    def test_applications_pending_badge_and_facets(self):
        want = self.su.execute("SELECT count(*) FROM project_application WHERE status = 'pending'").fetchone()[0]
        r = self.get("/api/admin/applications", status="pending", page_size=1, facets="status", summary=1)
        self.assertEqual(r["total"], want)
        self.assertEqual(r["summary"]["pending"], want)
        allr = self.su.execute("SELECT count(*) FROM project_application").fetchone()[0]
        self.assertEqual(sum(r["facets"]["status"].values()), allr)
        ids, total = self.walk("/api/admin/applications", 2)
        self.assertEqual((len(ids), len(set(ids)), total), (allr, allr, allr))
        self.get("/api/admin/applications", 400, status="nope")

    def test_applications_refill_keeps_scope_after_agent_change(self):
        """项目换代理商后旧代理商看不到报备单；先取 id、补全前被转走（竞态）也不能把详情给旧代理商。"""
        from unittest import mock

        from newco import api_admin, listing
        a_old, a_new = (self.su.execute("INSERT INTO agent (code, name, status, region_codes) VALUES (%s, %s, 'active', %s) RETURNING id",
                                        (f"zz-p5-mv{i}", f"ZZ 五段换代理 {i}", ["330100"])).fetchone()[0] for i in (0, 1))
        uid = self.su.execute("INSERT INTO users (tenant_id, login, display_name) VALUES (NULL, 'zz-p5-agadm', 'x') RETURNING id").fetchone()[0]
        self.su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, agent_id) VALUES (%s, NULL, 'agent_admin', %s)", (uid, a_old))
        tok = self.auth.new_token()
        self.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')",
                        (self.auth.token_hash(tok), uid))
        app = lambda: self.su.execute(
            "INSERT INTO project_application (agent_id, submitted_by, customer_name, address, city_code, project_name, station_type, flags) "
            "VALUES (%s, %s, 'ZZ 客户', '浙江省杭州市西湖区', '330100', 'ZZ 换代理项目', %s, '{}') RETURNING id",
            (a_old, uid, next(iter(api_admin.STATION_TYPES)))).fetchone()[0]

        def mine():
            self.client.cookies.clear()
            r = self.client.get("/api/admin/applications", params={"page_size": 100}, cookies={self.auth.COOKIE: tok})
            self.assertEqual(r.status_code, 200, r.text)
            return [x["id"] for x in r.json()["items"]]

        try:
            moved = app()
            self.assertIn(moved, mine())
            self.su.execute("UPDATE project_application SET agent_id = %s WHERE id = %s", (a_new, moved))
            self.assertNotIn(moved, mine())
            race = app()
            orig = listing.fetch_page

            def fetch_then_move(*a, **kw):   # 第一次查询（取本页 id）之后、补全之前，项目换了代理商
                res = orig(*a, **kw)
                self.su.execute("UPDATE project_application SET agent_id = %s WHERE id = %s", (a_new, race))
                return res
            with mock.patch.object(listing, "fetch_page", fetch_then_move):
                got = mine()
            self.assertNotIn(race, got)
        finally:
            self.su.execute("DELETE FROM auth_session WHERE token_hash = %s", (self.auth.token_hash(tok),))


if __name__ == "__main__":
    unittest.main()
