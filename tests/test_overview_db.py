"""运营概览（GET /api/admin/overview + 99k-admin-overview.sql 每日快照）数据库集成测试，以 newco_api 库账号经真实中间件跑。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_overview_db

没设 TEST_DB_DSN 时跳过（scripts/test-db.sh 在服务器上建临时库跑）。
"""
import os
import unittest
from datetime import date

DSN = os.environ.get("TEST_DB_DSN")
CUSTOMER = ("demo-admin", "lab", "demo-operator", "viewer")   # 客户侧四个角色
TITLE = "zz-ov-test"


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class OverviewDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth, overview
        cls.api, cls.auth, cls.ov = api, auth, overview
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.su.execute("GRANT USAGE ON SCHEMA public TO newco_api")
        cls.su.execute("GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, ingest_batch, roles TO newco_api")
        cls.su.execute("DELETE FROM alarm WHERE title = %s", (TITLE,))
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.tokens = {}
        for login in ("platform-admin", "agent_demo", *CUSTOMER):
            tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                           "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (auth.token_hash(tok), login))
            cls.tokens[login] = tok
        cls.agent_sids = {r[0] for r in cls.su.execute(
            "SELECT s.id FROM station s JOIN user_scopes us ON us.agent_id = s.agent_id JOIN users u ON u.id = us.user_id "
            "WHERE u.login = 'agent_demo' AND us.role = 'agent_admin'").fetchall()}
        cls.all_sids = {r[0] for r in cls.su.execute("SELECT id FROM station").fetchall()}

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM alarm WHERE title = %s", (TITLE,))
        cls.su.execute("DELETE FROM admin_daily_snapshot WHERE day = %s", (date(2000, 1, 1),))
        cls.api.pool = cls._orig_pool
        cls.pool.close()
        cls.su.close()

    def get(self, who):
        self.client.cookies.clear()
        return self.client.get("/api/admin/overview", cookies={self.auth.COOKIE: self.tokens[who]})

    def add_alarm(self, sid, severity="critical"):
        self.su.execute("INSERT INTO alarm (tenant_id, station_id, rule, severity, title, started_at) "
                        "SELECT tenant_id, id, 'zz', %s, %s, now() FROM station WHERE id = %s", (severity, TITLE, sid))

    def test_customer_roles_forbidden(self):
        for who in CUSTOMER:
            with self.subTest(who=who):
                self.assertEqual(self.get(who).status_code, 403)

    def test_shape_and_zero_fill(self):
        r = self.get("platform-admin")
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual(len(d["alarms"]["days"]), 30)
        self.assertEqual(len(d["gateways"]["days"]), 7)
        self.assertEqual(d["alarms"]["days"][-1]["date"], d["alarms"]["to"])
        self.assertEqual(d["alarms"]["days"][0]["date"], d["alarms"]["from"])
        self.assertTrue(all(set(x) == {"date", "critical", "warning", "info"} for x in d["alarms"]["days"]))
        self.assertEqual([x["status"] for x in d["projects"]["by_status"]], ["pending", "online", "offline"])
        self.assertEqual(sum(x["count"] for x in d["projects"]["by_status"]), len(self.all_sids))
        self.assertLessEqual(len(d["alarms"]["top"]), 5)
        self.assertLessEqual(len(d["licenses"]["soonest"]), 5)
        for x in d["gateways"]["days"]:
            self.assertTrue(x["online_rate"] is None or 0 <= x["online_rate"] <= 1)

    def test_matches_list_filters(self):
        def n(path):
            self.client.cookies.clear()
            return self.client.get(path, cookies={self.auth.COOKIE: self.tokens["platform-admin"]}).json()
        d = self.get("platform-admin").json()
        self.assertEqual(d["summary"]["gateways_offline"], len(n("/api/admin/gateways?status=offline")["gateways"]))
        self.assertEqual(d["summary"]["licenses_expiring_30d"], len(n("/api/admin/projects?license_state=expiring")["projects"]))
        for row in d["projects"]["by_status"]:
            self.assertEqual(row["count"], len(n(f"/api/admin/projects?status={row['status']}")["projects"]))

    def test_agent_scoped(self):
        self.assertTrue(self.agent_sids, "种子数据里 agent_demo 应有名下站")
        outside = sorted(self.all_sids - self.agent_sids)
        base_p = self.get("platform-admin").json()
        base_a = self.get("agent_demo").json()
        self.add_alarm(sorted(self.agent_sids)[0])
        if outside:
            self.add_alarm(outside[0])
        p, a = self.get("platform-admin").json(), self.get("agent_demo").json()
        self.assertEqual(a["summary"]["alarms_critical_active"] - base_a["summary"]["alarms_critical_active"], 1)
        self.assertEqual(p["summary"]["alarms_critical_active"] - base_p["summary"]["alarms_critical_active"],
                         2 if outside else 1)
        self.assertEqual(a["alarms"]["days"][-1]["critical"] - base_a["alarms"]["days"][-1]["critical"], 1)
        self.assertEqual(sum(x["count"] for x in a["projects"]["by_status"]), len(self.agent_sids))
        self.assertTrue({x["station_id"] for x in a["alarms"]["top"]} <= self.agent_sids)
        self.assertTrue({x["station_id"] for x in a["licenses"]["soonest"]} <= self.agent_sids)

    def test_snapshot_idempotent(self):
        day = date(2000, 1, 1)
        with self.pool.connection() as c:   # newco_api 账号：验证授权
            n1 = self.ov.write_snapshot(c, day)
            t1 = self.su.execute("SELECT max(taken_at) FROM admin_daily_snapshot WHERE day = %s", (day,)).fetchone()[0]
            n2 = self.ov.write_snapshot(c, day)
        self.assertEqual(n1, len(self.all_sids))
        self.assertEqual(n2, 0)   # 当天先写的为准（DO NOTHING），重写不覆盖
        t2 = self.su.execute("SELECT max(taken_at) FROM admin_daily_snapshot WHERE day = %s", (day,)).fetchone()[0]
        self.assertEqual(t1, t2)
        rows = self.su.execute("SELECT count(*), count(DISTINCT station_id) FROM admin_daily_snapshot WHERE day = %s",
                               (day,)).fetchone()
        self.assertEqual(rows, (len(self.all_sids), len(self.all_sids)))
