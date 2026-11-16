"""列表分页 P7 站房类型字典的数据库测试。没设 TEST_DB_DSN 时跳过（服务器临时库跑）。
迁移 99s 连跑两遍不出错；新增类型能报备、能在项目筛选里筛到；被引用后改编码 409；停用后报备 409、旧项目名称照常；
至少保留一个启用的；代理商只读启用的且不带引用数；代理商 / 客户调写接口 403。"""
import os
import unittest
from pathlib import Path

DSN = os.environ.get("TEST_DB_DSN")
MIGRATION = Path(__file__).resolve().parent.parent / "deploy" / "db" / "init" / "99s-station-type.sql"


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class StationTypesDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth
        cls.api, cls.auth = api, auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.toks = []
        cls.plat = cls._tok(cls.su.execute("SELECT id FROM users WHERE login = 'platform-admin'").fetchone()[0])
        cls.agent_id = cls.su.execute("INSERT INTO agent (code, name, status, region_codes) VALUES ('zz-p7-ag', 'ZZ 七段代理商', 'active', "
                                      "%s) RETURNING id", (["330100"],)).fetchone()[0]
        ag_uid = cls.su.execute("INSERT INTO users (tenant_id, login, display_name) VALUES (NULL, 'zz-p7-agadm', 'x') RETURNING id").fetchone()[0]
        cls.su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, agent_id) VALUES (%s, NULL, 'agent_admin', %s)",
                       (ag_uid, cls.agent_id))
        cls.agent = cls._tok(ag_uid)
        cu_uid = cls.su.execute("INSERT INTO users (tenant_id, login, display_name) VALUES ('t-demo', 'zz-p7-cust', 'x') RETURNING id").fetchone()[0]
        cls.su.execute("INSERT INTO user_scopes (user_id, tenant_id, role) VALUES (%s, 't-demo', 'tenant_admin')", (cu_uid,))
        cls.cust = cls._tok(cu_uid)
        cls.station = cls.su.execute("SELECT id, station_type FROM station ORDER BY id LIMIT 1").fetchone()

    @classmethod
    def _tok(cls, uid):
        t = cls.auth.new_token()
        cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')",
                       (cls.auth.token_hash(t), uid))
        cls.toks.append(t)
        return t

    @classmethod
    def tearDownClass(cls):
        su = cls.su
        su.execute("UPDATE station SET station_type = %s WHERE id = %s", (cls.station[1], cls.station[0]))
        su.execute("DELETE FROM project_application WHERE agent_id = %s", (cls.agent_id,))
        su.execute("UPDATE station_type SET status = 'active' WHERE code IN ('air_compressor', 'chiller', 'other')")
        su.execute("DELETE FROM station_type WHERE code LIKE 'zz_p7%'")
        su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.toks],))
        su.execute("DELETE FROM user_scopes WHERE user_id IN (SELECT id FROM users WHERE login LIKE 'zz-p7-%')")
        su.execute("DELETE FROM users WHERE login LIKE 'zz-p7-%'")
        su.execute("DELETE FROM agent WHERE id = %s", (cls.agent_id,))
        cls.api.pool = cls._orig
        cls.pool.close()
        su.close()

    def call(self, method, path, tok, _code=200, json=None, **params):
        self.client.cookies.clear()
        r = self.client.request(method, path, params=params, json=json, cookies={self.auth.COOKIE: tok})
        self.assertEqual(r.status_code, _code, f"{method} {path}: {r.text}")
        return r.json()

    def file(self, code, _code=None):
        body = {"agent_id": self.agent_id, "customer_name": "ZZ 七段客户", "address": "浙江省杭州市西湖区文三路 1 号",
                "city_code": "330100", "project_name": f"ZZ 七段项目 {code}", "station_type": code}
        self.client.cookies.clear()
        r = self.client.post("/api/admin/applications", json=body, cookies={self.auth.COOKIE: self.plat})
        if _code is None:
            self.assertIn(r.status_code, (200, 201), r.text)
        else:
            self.assertEqual(r.status_code, _code, r.text)
        return r.json()

    def test_migration_twice(self):
        sql = MIGRATION.read_text()
        for _ in range(2):
            self.su.execute(sql)
        n = self.su.execute("SELECT count(*) FROM pg_constraint WHERE conname IN "
                            "('station_station_type_fk', 'project_application_station_type_fk')").fetchone()[0]
        self.assertEqual(n, 2)
        self.assertEqual(self.su.execute("SELECT count(*) FROM pg_constraint WHERE conname = 'project_application_type_chk'").fetchone()[0], 0)
        # 未被引用的种子改了编码后再跑迁移：不按旧编码补回来
        free = self.su.execute("SELECT code FROM station_type t WHERE code IN ('chiller', 'other') AND NOT EXISTS "
                               "(SELECT 1 FROM station s WHERE s.station_type = t.code) AND NOT EXISTS "
                               "(SELECT 1 FROM project_application p WHERE p.station_type = t.code) ORDER BY code LIMIT 1").fetchone()
        self.assertIsNotNone(free, "临时库里没有未被引用的种子类型")
        self.su.execute("UPDATE station_type SET code = 'zz_p7_renamed' WHERE code = %s", (free[0],))
        try:
            self.su.execute(sql)
            self.assertIsNone(self.su.execute("SELECT 1 FROM station_type WHERE code = %s", (free[0],)).fetchone())
        finally:
            self.su.execute("UPDATE station_type SET code = %s WHERE code = 'zz_p7_renamed'", (free[0],))
        seeds = dict(self.su.execute("SELECT code, name FROM station_type WHERE code IN ('air_compressor', 'chiller', 'other')").fetchall())
        self.assertEqual(seeds, {"air_compressor": "空压站", "chiller": "冷站", "other": "其他"})

    def test_lifecycle(self):
        code = "zz_p7_boiler"
        got = self.call("POST", "/api/admin/station-types", self.plat, 201, json={"code": code, "name": "锅炉房", "sort": 99})
        self.assertEqual((got["status"], got["locked"], got["project_count"]), ("active", False, 0))
        self.call("POST", "/api/admin/station-types", self.plat, 409, json={"code": code, "name": "重复"})
        self.call("POST", "/api/admin/station-types", self.plat, 400, json={"code": "Bad-Code", "name": "x"})
        # 代理商只读：看得到启用的新类型，不带引用数
        ag = {x["code"]: x for x in self.call("GET", "/api/admin/station-types", self.agent)["items"]}
        self.assertIn(code, ag)
        self.assertNotIn("project_count", ag[code])
        self.assertNotIn("locked", ag[code])
        # 未被引用时可改编码，再改回
        self.call("PATCH", f"/api/admin/station-types/{code}", self.plat, json={"code": code + "x"})
        self.call("PATCH", f"/api/admin/station-types/{code}x", self.plat, json={"code": code})
        # 能报备
        app = self.file(code)
        self.assertEqual(app.get("station_type_name", "锅炉房"), "锅炉房")
        # 能在项目筛选里筛到：把一个项目改成这个类型
        self.su.execute("UPDATE station SET station_type = %s WHERE id = %s", (code, self.station[0]))
        res = self.call("GET", "/api/admin/projects", self.plat, station_type=code, facets="station_type")
        self.assertEqual([p["id"] for p in res["items"]], [self.station[0]])
        self.assertEqual(res["items"][0]["station_type_name"], "锅炉房")
        self.assertEqual(res["facet_labels"]["station_type"][code]["name"], "锅炉房")
        # 被引用后锁定：改编码 409，改名称照常
        st = {x["code"]: x for x in self.call("GET", "/api/admin/station-types", self.plat)["items"]}[code]
        self.assertTrue(st["locked"])
        self.assertEqual(st["project_count"], 1)
        self.call("PATCH", f"/api/admin/station-types/{code}", self.plat, 409, json={"code": "zz_p7_other"})
        self.call("PATCH", f"/api/admin/station-types/{code}", self.plat, json={"name": "锅炉站"})
        # 停用：报备 409 station_type_disabled，旧项目名称照常，仍能筛，代理商看不到
        self.call("POST", f"/api/admin/station-types/{code}/disable", self.plat)
        err = self.file(code, 409)
        self.assertEqual(err.get("code") or err.get("error", {}).get("code") or err.get("detail", {}).get("code"), "station_type_disabled", err)
        res = self.call("GET", "/api/admin/projects", self.plat, station_type=code, facets="station_type")
        self.assertEqual(res["items"][0]["station_type_name"], "锅炉站")
        self.assertEqual(res["facet_labels"]["station_type"][code]["status"], "disabled")
        self.assertNotIn(code, [x["code"] for x in self.call("GET", "/api/admin/station-types", self.agent)["items"]])
        self.call("POST", f"/api/admin/station-types/{code}/enable", self.plat)
        self.file(code)
        # 未知类型报备 400
        self.file("zz_p7_nope", 400)

    def test_last_active(self):
        self.su.execute("UPDATE station_type SET status = 'disabled' WHERE code <> 'other'")
        try:
            self.call("POST", "/api/admin/station-types/other/disable", self.plat, 409)
        finally:
            self.su.execute("UPDATE station_type SET status = 'active' WHERE code IN ('air_compressor', 'chiller')")

    def test_write_forbidden(self):
        writes = [("POST", "/api/admin/station-types", {"code": "zz_p7_x", "name": "x"}),
                  ("PATCH", "/api/admin/station-types/other", {"name": "x"}),
                  ("POST", "/api/admin/station-types/other/disable", None),
                  ("POST", "/api/admin/station-types/other/enable", None)]
        for tok in (self.agent, self.cust):
            for m, p, body in writes:
                self.call(m, p, tok, 403, json=body)
        self.call("GET", "/api/admin/station-types", self.cust, 403)
        self.assertEqual(self.su.execute("SELECT name FROM station_type WHERE code = 'other'").fetchone()[0], "其他")
        self.assertIsNone(self.su.execute("SELECT 1 FROM station_type WHERE code = 'zz_p7_x'").fetchone())


if __name__ == "__main__":
    unittest.main()
