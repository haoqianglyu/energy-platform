"""P1-11 许可记产品模块（99zk-license-products.sql + newco/products.py + api_admin 许可 / 签合同接口 + /api/stations）数据库集成测试，
以 newco_api 库账号经真实中间件跑。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_license_products_db

没设 TEST_DB_DSN 时跳过（CI 的 python-tests 有临时库）。测试数据一律 zz-p111 前缀，clean() 收拾。
钉住的东西：迁移连跑两遍（含 99g / 99zj 级联重跑）结果相同、现有许可两个都开、CHECK；回滚 SQL 先备份再删、重上后恢复；
视图 station_license_products；sign_project 带 / 不带模块（库函数两个签名、接口）；续费 / 改到期日带 / 不带模块；加购对齐到期日；
6 个角色越权；PRODUCT_ENFORCE 开 / 关（设备运维页拦、公共页不拦、未开通不拦、鉴权在前）；客户侧拿到 products 拿不到内部字段。
"""
import os
import pathlib
import shutil
import subprocess
import unittest
from datetime import timedelta
from unittest import mock

DSN = os.environ.get("TEST_DB_DSN")
INIT = pathlib.Path(__file__).resolve().parents[1] / "deploy" / "db" / "init"
MIG = INIT / "99zk-license-products.sql"
SIX = (("platform-admin", "platform_admin"), ("agent_demo", "agent_admin"), ("demo-admin", "tenant_admin"),
       ("lab", "site_manager"), ("demo-operator", "operator"), ("viewer", "viewer"))
APP_BODY = {"customer_name": "zz-p111 客户", "address": "江苏省无锡市新吴区长江路 11 号 zz-p111", "project_name": "zz-p111 站",
            "station_type": "air_compressor", "contact_name": "李四", "contact_phone": "13900000000", "city_code": "320200"}
BOTH, OPS, ENERGY = ["energy", "ops"], ["ops"], ["energy"]


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class LicenseProductsDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth, license
        cls.psycopg, cls.api, cls.auth, cls.license = psycopg, api, auth, license
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.su.execute("GRANT USAGE ON SCHEMA public TO newco_api")
        cls.su.execute("GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, ingest_batch, roles TO newco_api")
        cls.clean()
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.tokens = {}
        for login, _ in SIX:
            t = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                           "FROM users WHERE login = %s", (auth.token_hash(t), login))
            cls.tokens[login] = t
        cls.agent = cls.su.execute("SELECT agent_id FROM user_scopes WHERE role = 'agent_admin' AND user_id = "
                                   "(SELECT id FROM users WHERE login = 'agent_demo')").fetchone()[0]

    @classmethod
    def clean(cls):
        c = cls.su
        made = c.execute("SELECT station_id, tenant_id FROM project_application WHERE customer_name LIKE 'zz-p111%' "
                         "AND station_id IS NOT NULL").fetchall()
        c.execute("DELETE FROM project_application WHERE customer_name LIKE 'zz-p111%'")
        for sid, tid in made:
            ou = c.execute("DELETE FROM station WHERE id = %s RETURNING org_unit_id", (sid,)).fetchone()   # 许可行随站级联删
            if ou:
                c.execute("DELETE FROM org_unit WHERE id = %s", (ou[0],))
            if not c.execute("SELECT 1 FROM station WHERE tenant_id = %s", (tid,)).fetchone():
                c.execute("DELETE FROM org_unit WHERE tenant_id = %s", (tid,))
                c.execute("DELETE FROM tenant WHERE id = %s", (tid,))
        c.execute("DELETE FROM station_license WHERE note LIKE 'zz-p111%%'")

    @classmethod
    def tearDownClass(cls):
        cls.clean()
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
        cls.api.pool = cls._orig_pool
        cls.pool.close()
        cls.su.close()

    def req(self, who, method, path, **kw):
        self.client.cookies.clear()
        return self.client.request(method, path, cookies={self.auth.COOKIE: self.tokens[who]}, **kw)

    def lead_project(self, name):
        r = self.req("platform-admin", "POST", "/api/admin/applications", json={**APP_BODY, "project_name": name, "agent_id": self.agent})
        self.assertEqual(r.status_code, 201, r.text)
        with mock.patch.dict(os.environ, {"PROJECT_STAGE_FLOW": "1"}):
            r = self.req("platform-admin", "POST", f"/api/admin/applications/{r.json()['id']}/approve", json={"comment": "ok"})
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["station_id"]
        return sid, self.su.execute("SELECT code FROM station WHERE id = %s", (sid,)).fetchone()[0]

    def sign_body(self, code, **kw):
        on = self.license.today()
        return {"contract_no": "zz-p111-HT", "signed_on": on.isoformat(), "license_starts_on": on.isoformat(),
                "license_ends_on": (on + timedelta(days=364)).isoformat(), "confirm": code, **kw}

    def signed_project(self, name, products=None):
        sid, code = self.lead_project(name)
        body = self.sign_body(code, **({"products": products} if products is not None else {}))
        r = self.req("platform-admin", "POST", f"/api/admin/projects/{sid}/sign", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return sid, code, r.json()

    def rows(self, sid):
        return self.su.execute("SELECT kind, starts_on, ends_on, products FROM station_license WHERE station_id = %s ORDER BY id",
                               (sid,)).fetchall()

    def view(self, sid):
        return self.su.execute("SELECT products FROM station_license_products WHERE station_id = %s", (sid,)).fetchone()[0]

    # ---------- 迁移 ----------
    def test_1_migration_defaults_check_and_rerun(self):
        self.assertEqual(self.su.execute("SELECT DISTINCT products FROM station_license WHERE created_by IS NULL").fetchall(), [(BOTH,)])
        col = self.su.execute("SELECT is_nullable, column_default FROM information_schema.columns "
                              "WHERE table_name = 'station_license' AND column_name = 'products'").fetchone()
        self.assertEqual(col, ("NO", "'{energy,ops}'::text[]"))
        sid = self.su.execute("SELECT min(station_id) FROM station_license").fetchone()[0]
        for bad in ("{}", "{x}", "{energy,x}", "{{energy},{ops}}"):
            with self.subTest(bad=bad), self.psycopg.connect(DSN) as c:
                with self.assertRaises(self.psycopg.errors.CheckViolation):
                    c.execute("INSERT INTO station_license (station_id, kind, starts_on, products) VALUES (%s, 'internal', current_date, %s)",
                              (sid, bad))
                c.rollback()
        with self.psycopg.connect(DSN) as c, self.assertRaises(self.psycopg.errors.NotNullViolation):
            c.execute("INSERT INTO station_license (station_id, kind, starts_on, products) VALUES (%s, 'internal', current_date, NULL)", (sid,))
        with self.pool.connection() as c, self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE station_license SET products = '{ops}' WHERE id = (SELECT min(id) FROM station_license)")   # 只追加
        exe = shutil.which("psql")
        if not exe:
            if os.environ.get("CI"):
                raise RuntimeError("CI 里有 TEST_DB_DSN 但找不到 psql")
            self.skipTest("没有 psql")

        def state():
            return (self.su.execute("SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
                                    "WHERE table_name = 'station_license' ORDER BY column_name").fetchall(),
                    self.su.execute("SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'station_license'::regclass "
                                    "ORDER BY 1").fetchall(),
                    self.su.execute("SELECT pg_get_viewdef('station_license_products'::regclass)").fetchone(),
                    self.su.execute("SELECT oid::regprocedure::text FROM pg_proc WHERE proname = 'sign_project' ORDER BY 1").fetchall(),
                    self.su.execute("SELECT products, count(*) FROM station_license GROUP BY 1 ORDER BY 1").fetchall())

        def run(f):
            r = subprocess.run([exe, DSN, "-X", "-q", "-v", "ON_ERROR_STOP=1", "-f", str(f)], capture_output=True, text=True,
                               env={**os.environ, "PGCLIENTENCODING": "UTF8"})
            self.assertEqual(r.returncode, 0, f"{f.name}: {r.stderr}")
        got = []
        for _ in range(2):
            run(MIG)
            got.append(state())
        # scripts/migrate.sh 级联：前面的 99g / 99zj 重跑（station_license_state 换回 9 列定义）后本文件再跑，都不报错、结果不变
        for f in ("99g-license.sql", "99zj-project-stage.sql", MIG.name):
            run(INIT / f)
        got.append(state())
        self.assertEqual(got[0], got[1])
        self.assertEqual(got[0], got[2])
        self.assertEqual(len(got[0][3]), 2)                                  # 6 参数、7 参数两个签名都在

    def test_2_rollback_backup_and_restore(self):
        """文件头的回滚 SQL → 重新上迁移 → 恢复 SQL，原文都能执行：先备份再删列、视图和 7 参数函数没了、6 参数版和状态视图还在；
        重新上迁移后全是两个都开；恢复后按备份写回、备份表删掉。全程在不提交的事务里。"""
        text = MIG.read_text(encoding="utf-8").splitlines()

        def block(start, end):
            a = next(i for i, x in enumerate(text) if x.startswith(start))
            b = next(i for i, x in enumerate(text) if x.startswith(end))
            body = [x[3:] for x in text[a + 1:b]]
            self.assertEqual((body[0], body[-1]), ("BEGIN;", "COMMIT;"))
            return "\n".join(body[1:-1])
        rollback, restore = block("-- 回滚开始", "-- 回滚结束"), block("-- 恢复开始", "-- 恢复结束")
        forward = "\n".join(x for x in text if x.strip() not in ("BEGIN;", "COMMIT;"))
        sid, _, _ = self.signed_project("zz-p111 回滚站", OPS)
        before = self.su.execute("SELECT id, station_id, products FROM station_license ORDER BY id").fetchall()
        with self.psycopg.connect(DSN) as c:
            try:
                c.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL, "
                          "applied_at timestamptz NOT NULL DEFAULT now(), run_count integer NOT NULL DEFAULT 1)")
                c.execute("INSERT INTO schema_migrations (filename, sha256) VALUES ('99zk-license-products.sql', 'x') ON CONFLICT DO NOTHING")
                c.execute(rollback)
                cols = {r[0] for r in c.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'station_license'")}
                self.assertNotIn("products", cols)
                self.assertIsNone(c.execute("SELECT to_regclass('station_license_products')").fetchone()[0])
                self.assertIsNone(c.execute("SELECT to_regprocedure('sign_project(bigint,bigint,text,date,date,date,text[])')").fetchone()[0])
                self.assertIsNotNone(c.execute("SELECT to_regprocedure('sign_project(bigint,bigint,text,date,date,date)')").fetchone()[0])
                self.assertEqual(c.execute("SELECT state FROM station_license_state WHERE station_id = %s", (sid,)).fetchone()[0], "active")
                lead_sid = c.execute("SELECT id FROM station WHERE stage = 'lead' AND NOT EXISTS (SELECT 1 FROM station_license l "
                                           "WHERE l.station_id = station.id) LIMIT 1").fetchone()
                if lead_sid:                                           # 重建的状态视图是 99zj 口径（未开通只给跟进阶段）
                    self.assertEqual(c.execute("SELECT state FROM station_license_state WHERE station_id = %s", lead_sid).fetchone()[0],
                                     "not_activated")
                for role in ("newco_api", "newco_agent"):              # 重建后重新授权
                    if c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
                        self.assertTrue(c.execute("SELECT has_table_privilege(%s, 'station_license_state', 'SELECT')", (role,)).fetchone()[0])
                self.assertEqual(c.execute("SELECT id, station_id, products FROM license_products_backup_99zk ORDER BY id").fetchall(), before)
                self.assertEqual(c.execute("SELECT count(*) FROM schema_migrations WHERE filename = '99zk-license-products.sql'").fetchone()[0], 0)
                c.execute(forward)                                     # 回滚后再上：新列全是两个都开
                self.assertEqual(c.execute("SELECT products FROM station_license_products WHERE station_id = %s", (sid,)).fetchone()[0], BOTH)
                c.execute(restore)                                     # 恢复：按备份写回
                self.assertEqual(c.execute("SELECT id, station_id, products FROM station_license ORDER BY id").fetchall(), before)
                self.assertEqual(c.execute("SELECT products FROM station_license_products WHERE station_id = %s", (sid,)).fetchone()[0], OPS)
                self.assertIsNone(c.execute("SELECT to_regclass('license_products_backup_99zk')").fetchone()[0])
            finally:
                c.rollback()
        self.assertEqual(self.view(sid), OPS)

    # ---------- 库函数 sign_project 两个签名 ----------
    def test_3_sign_project_db_function(self):
        on = self.license.today()
        args = ("zz-p111-HT", on, on, on + timedelta(days=30))
        sid6, _ = self.lead_project("zz-p111 六参数站")
        sid7, _ = self.lead_project("zz-p111 七参数站")
        with self.pool.connection() as c:                              # newco_api 身份
            c.execute("SELECT sign_project(%s, NULL, %s, %s, %s, %s)", (sid6, *args))          # 旧调用：两个都开
            for bad in ([], ["x"], ["ops", None], None):
                with self.subTest(bad=bad), self.assertRaises(self.psycopg.errors.InvalidParameterValue):
                    c.execute("SELECT sign_project(%s, NULL, %s, %s, %s, %s, %s::text[])", (sid7, *args, bad))
            self.assertEqual(self.su.execute("SELECT stage FROM station WHERE id = %s", (sid7,)).fetchone()[0], "lead")   # 被拒的没改阶段
            c.execute("SELECT sign_project(%s, NULL, %s, %s, %s, %s, %s)", (sid7, *args, ["ops", "energy", "ops"]))   # 去重、排序
        self.assertEqual([r[3] for r in self.rows(sid6)], [BOTH])
        self.assertEqual([r[3] for r in self.rows(sid7)], [BOTH])
        self.assertEqual(self.su.execute("SELECT stage FROM station WHERE id = %s", (sid7,)).fetchone()[0], "signed")

    # ---------- 接口：签合同、续费、改期、加购；视图；6 个角色 ----------
    def test_4_sign_renew_add_and_six_roles(self):
        sid, _, out = self.signed_project("zz-p111 默认站")                   # 不带模块 = 两个都开
        self.assertEqual((out["products"], self.view(sid)), (BOTH, BOTH))
        sid, code, out = self.signed_project("zz-p111 运维站", ["ops", "ops"])
        self.assertEqual((out["products"], self.view(sid)), (OPS, OPS))
        a = self.su.execute("SELECT detail FROM audit_log WHERE action = 'project.sign' AND target_id = %s", (str(sid),)).fetchone()[0]
        self.assertEqual(a["products"], OPS)
        lead_sid, lead_code = self.lead_project("zz-p111 未开通站")
        self.assertIsNone(self.view(lead_sid))                                # 没有许可行 = NULL
        self.assertIsNone(self.req("platform-admin", "GET", f"/api/admin/projects/{lead_sid}/license").json()["products"])
        for bad in ([], ["x"], "ops"):
            with self.subTest(bad=bad):
                r = self.req("platform-admin", "POST", f"/api/admin/projects/{lead_sid}/sign", json=self.sign_body(lead_code, products=bad))
                self.assertEqual(r.status_code, 422)

        lic, on = f"/api/admin/projects/{sid}/license", self.license.today()
        end1, end2 = on + timedelta(days=500), on + timedelta(days=600)
        r = self.req("platform-admin", "POST", f"{lic}/end-date", json={"ends_on": end1.isoformat(), "confirm": code})
        self.assertEqual((r.status_code, r.json()["products"]), (200, OPS))  # 不带模块：沿用当前那一行（不是列缺省值）
        r = self.req("platform-admin", "POST", f"{lic}/renew", json={"starts_on": on.isoformat(), "ends_on": end2.isoformat(), "confirm": code})
        self.assertEqual(r.json()["products"], OPS)
        r = self.req("platform-admin", "POST", f"{lic}/end-date", json={"ends_on": end2.isoformat(), "products": ["energy", "ops"], "confirm": code})
        self.assertEqual(r.json()["products"], BOTH)
        r = self.req("platform-admin", "POST", f"{lic}/renew", json={"starts_on": on.isoformat(), "ends_on": end2.isoformat(),
                                                                       "products": ENERGY, "confirm": code})
        self.assertEqual(r.json()["products"], ENERGY)
        self.assertEqual(self.req("platform-admin", "POST", f"{lic}/renew", json={
            "starts_on": on.isoformat(), "ends_on": end2.isoformat(), "products": [], "confirm": code}).status_code, 422)
        # 加购（减购）：追加一行，类型、起止日期对齐当前许可
        n = len(self.rows(sid))
        r = self.req("platform-admin", "POST", f"{lic}/products", json={"products": ["ops", "energy"], "confirm": code})
        self.assertEqual(r.status_code, 200, r.text)
        rows = self.rows(sid)
        self.assertEqual(len(rows), n + 1)
        self.assertEqual(rows[-1], ("paid", on, end2, BOTH))                  # 到期日 = 当前到期日
        self.assertEqual((r.json()["products"], r.json()["history"][0]["products"], r.json()["ends_on"]), (BOTH, BOTH, end2.isoformat()))
        a = self.su.execute("SELECT detail FROM audit_log WHERE action = 'license.set_products' AND target_id = %s ORDER BY id DESC LIMIT 1",
                            (str(sid),)).fetchone()[0]
        self.assertEqual((a["products"], a["from_products"], a["ends_on"]), (BOTH, ENERGY, end2.isoformat()))
        r = self.req("platform-admin", "POST", f"{lic}/products", json={"products": BOTH, "confirm": code})
        self.assertEqual(r.status_code, 400)                                  # 和当前相同
        self.assertEqual(self.req("platform-admin", "POST", f"{lic}/products", json={"products": OPS, "confirm": "x"}).json()["code"],
                         "confirm_required")
        r = self.req("platform-admin", "POST", f"/api/admin/projects/{lead_sid}/license/products", json={"products": OPS, "confirm": lead_code})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "state_changed"))   # 跟进阶段：先签合同
        self.assertEqual(len(self.rows(sid)), n + 1)
        # 内部许可加购后仍是内部、无止期
        isid, icode = self.lead_project("zz-p111 内部站")
        self.su.execute("UPDATE station SET stage = 'delivered' WHERE id = %s", (isid,))
        self.su.execute("INSERT INTO station_license (station_id, kind, starts_on, products) VALUES (%s, 'internal', %s, '{ops}')", (isid, on))
        r = self.req("platform-admin", "POST", f"/api/admin/projects/{isid}/license/products", json={"products": BOTH, "confirm": icode})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.rows(isid)[-1], ("internal", on, None, BOTH))
        # 已交付但没有许可行：不能加购
        self.su.execute("DELETE FROM station_license WHERE station_id = %s", (isid,))
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/projects/{isid}/license/products",
                                  json={"products": OPS, "confirm": icode}).status_code, 400)

        n = len(self.rows(sid))
        for login, role in SIX[1:]:                                          # 只有平台管理员能写
            with self.subTest(role=role):
                self.assertEqual(self.req(login, "POST", f"{lic}/products", json={"products": OPS, "confirm": code}).status_code, 403)
                self.assertEqual(self.req(login, "POST", f"{lic}/renew", json={"starts_on": on.isoformat(), "ends_on": end2.isoformat(),
                                                                                "products": OPS, "confirm": code}).status_code, 403)
                self.assertEqual(self.req(login, "POST", f"/api/admin/projects/{lead_sid}/sign",
                                          json=self.sign_body(lead_code, products=OPS)).status_code, 403)
        self.assertEqual(len(self.rows(sid)), n)
        self.assertIsNone(self.view(lead_sid))

    # ---------- 客户侧拿得到 products、拿不到内部字段；看板站点列表带 products ----------
    def test_5_customer_side(self):
        lab = self.req("lab", "GET", "/api/stations").json()
        lab_sid = lab["stations"][0]["id"]
        self.assertEqual(lab["product_pages"], {"energy_analysis": "energy", "realtime": "ops", "report": "ops"})
        self.assertFalse(lab["product_enforced"])
        lid = self.su.execute("INSERT INTO station_license (station_id, kind, starts_on, note, products) VALUES (%s, 'internal', current_date, "
                              "'zz-p111 客户侧', '{energy}') RETURNING id", (lab_sid,)).fetchone()[0]
        try:
            st = next(s for s in self.req("lab", "GET", "/api/stations").json()["stations"] if s["id"] == lab_sid)
            self.assertEqual((st["products"], st["license"]["products"]), (ENERGY, ENERGY))
            self.assertFalse({"note", "kind", "license_id"} & set(st["license"]))
            node = []
            def walk(n):
                for ch in n.get("children", []):
                    (node.append(ch) if ch.get("type") == "station" and ch["id"] == lab_sid else walk(ch))
            for t in self.req("lab", "GET", "/api/stations").json()["tree"]:
                walk(t)
            self.assertEqual(node[0]["products"], ENERGY)
            for path in (f"/api/admin/projects/{lab_sid}", f"/api/admin/projects/{lab_sid}/license"):
                d = self.req("lab", "GET", path).json()
                lic = d.get("license", d)
                self.assertEqual(lic["products"], ENERGY, path)
                self.assertFalse({"note", "kind", "license_id", "history", "contract_no"} & (set(lic) | set(d)), path)
                self.assertNotIn("zz-p111 客户侧", self.req("lab", "GET", path).text)
            items = self.req("lab", "GET", "/api/admin/licenses", params={"page_size": 100}).json()["items"]
            self.assertEqual(next(x for x in items if x["station_id"] == lab_sid)["products"], ENERGY)
            full = self.req("platform-admin", "GET", f"/api/admin/projects/{lab_sid}").json()["license"]
            self.assertEqual((full["products"], full["license_id"]), (ENERGY, lid))
        finally:
            self.su.execute("DELETE FROM station_license WHERE id = %s", (lid,))

    # ---------- 拦截：PRODUCT_ENFORCE 开 / 关 ----------
    def test_6_gate_on_off(self):
        e_sid, _, _ = self.signed_project("zz-p111 能源站", ENERGY)
        o_sid, _, _ = self.signed_project("zz-p111 运维拦截站", OPS)
        lead_sid, _ = self.lead_project("zz-p111 跟进拦截站")
        gated = lambda s: [("GET", f"/api/realtime?station_id={s}", None), ("GET", f"/api/stations/{s}/twin/layout", None),  # noqa: E731
                           ("GET", f"/api/stations/{s}/twin/live", None), ("GET", f"/api/sites/{s}/ai/latest", None),
                           ("GET", f"/api/sites/{s}/ai/patrols", None), ("GET", f"/api/sites/{s}/ai/reports", None),
                           ("GET", f"/api/sites/{s}/ai/daily", None),
                           ("POST", f"/api/sites/{s}/ai/feedback", {"insight_id": 0, "finding_key": "", "useful": True})]
        public = lambda s: [("GET", f"/api/overview?station_id={s}", None), ("GET", f"/api/history/points?station_id={s}", None),  # noqa: E731
                            ("GET", f"/api/alarms?station_id={s}", None), ("GET", f"/api/runs?station_id={s}&start=0", None),
                            ("GET", f"/api/admin/projects/{s}", None)]

        def code(method, path, body, who="platform-admin"):
            r = self.req(who, method, path, **({"json": body} if body is not None else {}))
            return r.status_code, (r.json().get("code") if r.headers.get("content-type", "").startswith("application/json") else None), r
        with mock.patch.dict(os.environ, {"PRODUCT_ENFORCE": "1"}):
            self.assertTrue(self.req("platform-admin", "GET", "/api/stations").json()["product_enforced"])
            for m, p, b in gated(e_sid):
                with self.subTest(enforce=1, path=p):
                    st, c, r = code(m, p, b)
                    self.assertEqual((st, c, r.json()["detail"]), (403, "product_not_enabled", "该项目未开通设备运维模块"))
            for s in (o_sid, lead_sid):                                     # 开通了运维 / 未开通（没有许可行）不拦
                for m, p, b in gated(s):
                    with self.subTest(enforce=1, path=p):
                        self.assertNotEqual(code(m, p, b)[1], "product_not_enabled")
            for m, p, b in public(e_sid):                                   # 公共页、底座不拦
                with self.subTest(enforce=1, public=p):
                    self.assertNotEqual(code(m, p, b)[1], "product_not_enabled")
            st, c, _ = code("GET", f"/api/realtime?station_id={e_sid}", None, who="lab")   # 鉴权在前：看不到的站照旧是越权的 403
            self.assertEqual(st, 403)
            self.assertNotEqual(c, "product_not_enabled")
            # 加购运维后立即放行
            code_e = self.su.execute("SELECT code FROM station WHERE id = %s", (e_sid,)).fetchone()[0]
            self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/projects/{e_sid}/license/products",
                                      json={"products": BOTH, "confirm": code_e}).status_code, 200)
            self.assertNotEqual(code(*gated(e_sid)[0])[1], "product_not_enabled")
            self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/projects/{e_sid}/license/products",
                                      json={"products": ENERGY, "confirm": code_e}).status_code, 200)
            self.assertEqual(code(*gated(e_sid)[0])[1], "product_not_enabled")
        with mock.patch.dict(os.environ, {"PRODUCT_ENFORCE": "0"}):
            for m, p, b in gated(e_sid):
                with self.subTest(enforce=0, path=p):
                    self.assertNotEqual(code(m, p, b)[1], "product_not_enabled")

    # ---------- 评审第 1 轮：未开通的站在站点列表里按两个都开；AI 巡检账号（newco_agent）读得到模块视图 ----------
    def test_7_lead_station_list_both_and_agent_reads(self):
        lead_sid, _ = self.lead_project("zz-p111 未开通列表站")
        st = next(s for s in self.req("platform-admin", "GET", "/api/stations").json()["stations"] if s["id"] == lead_sid)
        self.assertEqual((st["products"], st["license"]["products"]), (BOTH, None))   # 未开通：列表按两个都开（同拦截口径）
        with self.psycopg.connect(DSN) as c:                                          # AI 巡检账号读许可（agent/store.py → license.load）
            c.execute("SET ROLE newco_agent")
            self.assertIn(lead_sid, self.license.load(c, [lead_sid]))


    # ---------- AI 巡检选站：agent 的 Store.products 读到的就是当前许可行的模块（没有许可行 = None）；用 newco_agent 账号读，权限一起验 ----------
    def test_8_agent_store_products(self):
        from psycopg.conninfo import make_conninfo

        from newco.agent.config import InsightCfg
        from newco.agent.store import Store
        agent_dsn = make_conninfo(DSN, options="-c role=newco_agent")
        e_sid, e_code, _ = self.signed_project("zz-p111 巡检只开能源", products=["energy"])
        b_sid, b_code, _ = self.signed_project("zz-p111 巡检两个都开", products=["ops", "energy"])
        lead_sid, lead_code = self.lead_project("zz-p111 巡检未开通")

        def products(sid, code):
            tenant = self.su.execute("SELECT tenant_id FROM station WHERE id = %s", (sid,)).fetchone()[0]
            return Store(InsightCfg(tenant=tenant), conninfo=agent_dsn).products(code)
        self.assertEqual(products(e_sid, e_code), ["energy"])
        self.assertEqual(products(b_sid, b_code), BOTH)
        self.assertIsNone(products(lead_sid, lead_code))

if __name__ == "__main__":
    unittest.main()
