"""第 13 段：年费许可。纯函数边界 + 闸（不连库）+ AI 巡检选站；带 TEST_DB_DSN 时另跑库集成测试（99g + 接口）。"""
import os
import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from fastapi import HTTPException

from newco import license as L

D = date(2026, 3, 15)


def paid(end, start=date(2025, 1, 1)):
    return {"kind": "paid", "starts_on": start, "ends_on": end, "note": "合同 A-1", "license_id": 9, "products": ["ops"]}


class StateTest(unittest.TestCase):
    def test_before_expiry(self):
        for days, want in ((31, "active"), (30, "expiring"), (8, "expiring"), (7, "expiring"), (0, "expiring")):
            with self.subTest(days=days):
                self.assertEqual(L.state(D, paid(D + timedelta(days=days))), want)

    def test_after_expiry(self):
        for days, want in ((1, "grace"), (15, "grace"), (16, "suspended")):
            with self.subTest(days=days):
                self.assertEqual(L.state(D, paid(D - timedelta(days=days))), want)

    def test_six_months(self):
        end = date(2025, 9, 15)                       # +6 个月 = 2026-03-15
        self.assertEqual(L.state(D, paid(end)), "suspended")                       # 正好 6 个月：还不是待归档
        self.assertEqual(L.state(D + timedelta(days=1), paid(end)), "archive_due")
        self.assertEqual(L.state(date(2026, 2, 28), paid(date(2025, 8, 31))), "suspended")   # 月末截断（同 PG interval）
        self.assertEqual(L.state(date(2026, 3, 1), paid(date(2025, 8, 31))), "archive_due")
        self.assertEqual(L.add_months(date(2024, 8, 31), 6), date(2025, 2, 28))

    def test_internal_and_none(self):
        self.assertEqual(L.state(date(2099, 1, 1), {"kind": "internal", "starts_on": D, "ends_on": None}), "active")
        # 没有许可行：只有跟进阶段才是未开通（P1-07）；已签合同 / 已交付（含上线前的站）仍是已停用，原有的闸不放松
        self.assertEqual(L.state(D, None), "suspended")
        self.assertEqual(L.state(D, None, lead=False), "suspended")
        self.assertEqual(L.state(D, None, lead=True), "not_activated")
        self.assertEqual(L.state(D, paid(D + timedelta(days=100)), lead=True), "active")   # 有许可行时阶段不影响
        self.assertNotIn("not_activated", L.BLOCKED)

    def test_reminder(self):
        for days, want in ((31, None), (30, "d30"), (8, "d30"), (7, "d7"), (0, "d7"), (-1, None)):
            with self.subTest(days=days):
                self.assertEqual(L.reminder(D, paid(D + timedelta(days=days))), want)
        self.assertIsNone(L.reminder(D, {"kind": "internal", "ends_on": None}))

    def test_info_customer_fields(self):
        cust = L.info(D, paid(D + timedelta(days=10)), customer=True)
        self.assertEqual(set(cust), {"state", "starts_on", "ends_on", "days_left", "reminder", "blocked", "products"})
        self.assertEqual(cust["products"], ["ops"])                           # 产品模块客户侧也给（P1-11，菜单要用）
        self.assertIsNone(L.info(D, None, customer=True)["products"])         # 没有许可行 = null
        odd = {**paid(D + timedelta(days=10)), "products": ["ops", "energy", "ops"]}   # 手工补录的行：输出也去重、按 energy、ops 排
        self.assertEqual(L.info(D, odd, customer=True)["products"], ["energy", "ops"])
        self.assertEqual((cust["state"], cust["days_left"], cust["ends_on"]), ("expiring", 10, "2026-03-25"))
        full = L.info(D, paid(D + timedelta(days=10)), customer=False)
        self.assertEqual((full["kind"], full["note"]), ("paid", "合同 A-1"))
        self.assertEqual(L.info(D, None, customer=True)["state"], "suspended")
        self.assertEqual(L.info(D, None, customer=True, lead=True)["state"], "not_activated")


class FakeConn:
    """rows：每次 execute 都返回这些行；leads 给了时，查跟进阶段的那条（FROM station）返回它。"""
    def __init__(self, rows, leads=None):
        self.rows, self.leads, self.calls, self.cur = rows, leads, 0, rows

    def execute(self, sql, args=None):
        self.calls += 1
        self.cur = self.leads if self.leads is not None and "FROM station " in sql else self.rows
        return self

    def fetchall(self):
        return self.cur


def view_row(sid, kind, end, start=date(2025, 1, 1)):
    return (sid, 1, kind, start, end, None, None, None, ["energy", "ops"])


class GateTest(unittest.TestCase):
    def test_enforce_off_never_blocks(self):
        with mock.patch.dict(os.environ, {"LICENSE_ENFORCE": "0"}):
            c = FakeConn([view_row(1, "paid", date(2000, 1, 1))])
            L.check(c, 1)
            self.assertEqual(c.calls, 0)                # 开关关着不查库
            self.assertFalse(L.info(D, paid(date(2000, 1, 1)), customer=True)["blocked"])

    def test_enforce_on(self):
        old = L.today() - timedelta(days=16)
        with mock.patch.dict(os.environ, {"LICENSE_ENFORCE": "1"}):
            with self.assertRaises(HTTPException) as e:
                L.check(FakeConn([view_row(1, "paid", old)]), 1)
            self.assertEqual(e.exception.status_code, 402)
            self.assertEqual(e.exception.detail["code"], "license_suspended")
            none = [(1, None, None, None, None, None, None, None, None)]
            with self.assertRaises(HTTPException):
                L.check(FakeConn(none, leads=[]), 1)                         # 无许可行、不在跟进阶段 = 已停用，照旧拦
            L.check(FakeConn(none, leads=[(1,)]), 1)                         # 无许可行、跟进阶段 = 未开通，不拦（P1-07）
            self.assertFalse(L.info(D, None, customer=True, lead=True)["blocked"])
            self.assertTrue(L.info(D, None, customer=True)["blocked"])
            L.check(FakeConn([view_row(1, "paid", L.today() - timedelta(days=15))]), 1)   # 宽限期内不拦
            L.check(FakeConn([view_row(1, "internal", None)]), 1)


class AgentSkipTest(unittest.TestCase):
    def test_due_jobs_skip_blocked(self):
        from tests.test_insight import NOW, FakeStore, ServiceTest  # noqa: F401
        st = FakeStore()
        st.license_state = lambda site: "suspended"
        svc = ServiceTest.svc(None, st, None, now=NOW.replace(hour=9, minute=6))
        with mock.patch.dict(os.environ, {"LICENSE_ENFORCE": "1"}), self.assertLogs(level="WARNING"):
            self.assertEqual(svc.due_jobs(svc.now()), [])
        with mock.patch.dict(os.environ, {"LICENSE_ENFORCE": "0"}):
            self.assertTrue(svc.due_jobs(svc.now()))
        st.license_state = lambda site: "grace"
        with mock.patch.dict(os.environ, {"LICENSE_ENFORCE": "1"}):
            self.assertTrue(svc.due_jobs(svc.now()))
        st.license_state = lambda site: "not_activated"   # 未开通（跟进阶段）不是欠费停用：照常巡检
        with mock.patch.dict(os.environ, {"LICENSE_ENFORCE": "1"}):
            self.assertTrue(svc.due_jobs(svc.now()))


    def test_due_jobs_skip_no_ops(self):
        """没开通设备运维的站：PRODUCT_ENFORCE=1 时不巡检、不出日报（报告看不到，只花钱）；开关关 / 两个都开 / 没有许可行 / 读失败都照常。"""
        from tests.test_insight import NOW, FakeStore, ServiceTest  # noqa: F401
        st = FakeStore()
        st.products = lambda site: ["energy"]
        svc = ServiceTest.svc(None, st, None, now=NOW.replace(hour=9, minute=6))
        with mock.patch.dict(os.environ, {"PRODUCT_ENFORCE": "1"}), self.assertLogs(level="WARNING") as lg:
            self.assertEqual(svc.due_jobs(svc.now()), [])
            svc.due_jobs(svc.now())   # 同一小时第二轮不再记日志
        self.assertEqual(len([m for m in lg.output if "设备运维" in m]), 1)
        with mock.patch.dict(os.environ, {"PRODUCT_ENFORCE": "0"}):
            self.assertTrue(svc.due_jobs(svc.now()))
        for prods in (["energy", "ops"], ["ops"], None):   # None = 没有许可行，按两个都开
            st.products = lambda site, p=prods: p
            with mock.patch.dict(os.environ, {"PRODUCT_ENFORCE": "1"}):
                self.assertTrue(svc.due_jobs(svc.now()), prods)

        def boom(site):
            raise RuntimeError("db down")
        st.products = boom
        with mock.patch.dict(os.environ, {"PRODUCT_ENFORCE": "1"}), self.assertLogs(level="WARNING"):
            self.assertTrue(svc.due_jobs(svc.now()))   # 读失败不拦

        def missing(site):
            raise LookupError("站点不存在")
        st.products = missing   # 库里没有的站：模块闸不记日志（交给后面的站点查找统一处理）
        with mock.patch.dict(os.environ, {"PRODUCT_ENFORCE": "1"}), mock.patch("newco.agent.service.log") as lg:
            svc._product_sites(svc.now())
        lg.warning.assert_not_called()
        st.products = lambda site: ["energy"]
        st.license_state = lambda site: "active"
        with mock.patch.dict(os.environ, {"PRODUCT_ENFORCE": "1", "LICENSE_ENFORCE": "1"}):   # 本小时已记过日志，不再记
            self.assertEqual(svc.due_jobs(svc.now()), [])   # 两个闸同时开：模块闸照样生效

DSN = os.environ.get("TEST_DB_DSN")
NOTE = "zz-t13"


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class LicenseDbTest(unittest.TestCase):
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
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.tok = {}
        for login in ("platform-admin", "agent_demo", "lab"):
            t = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                           "FROM users WHERE login = %s", (auth.token_hash(t), login))
            cls.tok[login] = t
        lab = cls.req("lab", "GET", "/api/stations").json()["stations"]
        cls.sid, cls.code = lab[0]["id"], lab[0]["code"]

    @classmethod
    def req(cls, who, method, url, **kw):
        cls.client.cookies.clear()
        return cls.client.request(method, url, cookies={cls.auth.COOKIE: cls.tok[who]}, **kw)

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM station_license WHERE note LIKE 'zz-t13%%' OR station_id = %s AND created_by IS NOT NULL",
                       (cls.sid,))
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tok.values()],))
        cls.api.pool = cls._orig_pool
        cls.pool.close()
        cls.su.close()

    def add(self, end):
        self.su.execute("INSERT INTO station_license (station_id, kind, starts_on, ends_on, note) VALUES (%s, 'paid', %s, %s, %s)",
                        (self.sid, date(2020, 1, 1), end, NOTE))

    def test_1_migration_internal(self):
        rows = self.su.execute("SELECT kind, state FROM station_license_state v JOIN station s ON s.id = v.station_id "
                               "WHERE s.code NOT LIKE 'zz-%' AND v.license_id IN (SELECT min(id) FROM station_license GROUP BY station_id)").fetchall()
        self.assertTrue(rows)
        self.assertEqual({tuple(r) for r in rows}, {("internal", "active")})
        missing = self.su.execute("SELECT count(*) FROM station_license_state WHERE license_id IS NULL").fetchone()[0]
        self.assertEqual(missing, 0)

    def test_2_view_matches_python(self):
        today = self.su.execute("SELECT (now() AT TIME ZONE 'Asia/Shanghai')::date").fetchone()[0]
        for off in (31, 30, 0, -1, -15, -16, -200):
            end = today + timedelta(days=off)
            self.add(end)
            with self.subTest(off=off):
                got = self.su.execute("SELECT state FROM station_license_state WHERE station_id = %s", (self.sid,)).fetchone()[0]
                self.assertEqual(got, L.state(today, {"kind": "paid", "ends_on": end}))

    def test_3_enforce_and_renew(self):
        self.add(L.today() - timedelta(days=20))
        ai = f"/api/sites/{self.code}/ai/latest"
        with mock.patch.dict(os.environ, {"LICENSE_ENFORCE": "0"}):
            self.assertNotEqual(self.req("lab", "GET", ai).status_code, 402)
        with mock.patch.dict(os.environ, {"LICENSE_ENFORCE": "1"}):
            r = self.req("lab", "GET", ai)
            self.assertEqual(r.status_code, 402, r.text)
            self.assertEqual(r.json()["detail"]["code"], "license_suspended")
            self.assertEqual(self.req("lab", "GET", f"/api/points?station_id={self.sid}").status_code, 200)   # 实时 / 历史不拦
            st = next(s for s in self.req("lab", "GET", "/api/stations").json()["stations"] if s["id"] == self.sid)
            self.assertEqual((st["license"]["state"], st["license"]["blocked"]), ("suspended", True))
            self.assertNotIn("note", st["license"])
            url = f"/api/admin/projects/{self.sid}/license/renew"
            body = {"starts_on": L.today().isoformat(), "ends_on": (L.today() + timedelta(days=365)).isoformat(),
                    "note": "zz-t13 续费", "confirm": self.code}
            for who in ("agent_demo", "lab"):
                self.assertEqual(self.req(who, "POST", url, json=body).status_code, 403)
            self.assertEqual(self.req("platform-admin", "POST", url, json={**body, "confirm": "x"}).status_code, 400)
            r = self.req("platform-admin", "POST", url, json=body)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["state"], "active")
            self.assertNotEqual(self.req("lab", "GET", ai).status_code, 402)                     # 续费后立即恢复
            r = self.req("platform-admin", "POST", f"/api/admin/projects/{self.sid}/license/end-date",
                         json={"ends_on": (L.today() + timedelta(days=5)).isoformat(), "confirm": self.code, "note": "zz-t13 改期"})
            self.assertEqual((r.status_code, r.json()["state"], r.json()["reminder"]), (200, "expiring", "d7"))
            self.assertGreaterEqual(len(r.json()["history"]), 3)
        a = self.su.execute("SELECT detail FROM audit_log WHERE action = 'license.renew' AND target_id = %s ORDER BY id DESC LIMIT 1",
                            (str(self.sid),)).fetchone()
        self.assertIsNotNone(a)
        self.assertNotIn("note", a[0])

    def test_4_customer_view_and_privileges(self):
        lic = self.req("lab", "GET", "/api/admin/licenses").json()["items"]
        self.assertTrue(lic)
        self.assertFalse({"note", "kind", "license_id"} & set(lic[0]))
        d = self.req("lab", "GET", f"/api/admin/projects/{self.sid}/license").json()
        self.assertNotIn("history", d)
        self.assertIn("note", self.req("platform-admin", "GET", f"/api/admin/projects/{self.sid}/license").json())
        pj = self.req("lab", "GET", f"/api/admin/projects/{self.sid}").json()["license"]
        self.assertNotIn("note", pj)
        with self.pool.connection() as c, self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE station_license SET ends_on = ends_on WHERE station_id = %s", (self.sid,))
        with self.pool.connection() as c, self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT * FROM approve_project_application(0, 0, NULL)")                  # 3 参数版不给 api

    def test_5_approve_needs_dates(self):
        self.assertEqual(self.req("platform-admin", "POST", "/api/admin/applications/999999/approve",
                                  json={}).status_code, 404)    # 单子不存在先 404；带日期校验见 test_admin_db
