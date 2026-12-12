"""P1-07 项目阶段（99zj-project-stage.sql + newco/stage.py + api_admin 的审核 / 签合同 / 交付）数据库集成测试，以 newco_api 库账号经真实中间件跑。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_project_stage_db

没设 TEST_DB_DSN 时跳过（CI 的 python-tests 有临时库）。测试数据一律 zz-p107 前缀，clean() 收拾。
钉住的东西：审核通过 = 跟进、不建许可（许可状态「未开通」）；签合同才建 paid 许可；只有平台管理员能标记（6 个角色）；
阶段流转写操作日志；跟进阶段续费 / 改期 409（两个开关 2×2）、已有 paid 或不在跟进时签合同拒绝；并发审核 / 签合同（都走接口）只成功一个；PROJECT_STAGE_ENFORCE 开时跟进阶段的 14 个写接口 409（停用网关不拦）、关时不拦；读接口和移出不拦；迁移幂等、回滚 SQL 可执行。
"""
import itertools
import os
import pathlib
import shutil
import subprocess
import unittest
from datetime import date, timedelta
from unittest import mock

DSN = os.environ.get("TEST_DB_DSN")
MIG = pathlib.Path(__file__).resolve().parents[1] / "deploy" / "db" / "init" / "99zj-project-stage.sql"
SIX = (("platform-admin", "platform_admin"), ("agent_demo", "agent_admin"), ("demo-admin", "tenant_admin"),
       ("lab", "site_manager"), ("demo-operator", "operator"), ("viewer", "viewer"))
GW, GW2 = "zz-p107-gw", "zz-p107-gw2"
APP_BODY = {"customer_name": "zz-p107 客户", "address": "江苏省无锡市新吴区长江路 11 号 zz-p107", "project_name": "zz-p107 跟进站",
            "station_type": "air_compressor", "contact_name": "李四", "contact_phone": "13900000000", "city_code": "320200"}


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ProjectStageDbTest(unittest.TestCase):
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
                                  configure=cls._configure)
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

    pool_pids: set[int] = set()   # 测试连接池（接口请求用的连接）的后端 pid：并发用例只认这几条连接在等锁

    @classmethod
    def _configure(cls, conn):
        cls.pool_pids.add(conn.info.backend_pid)
        conn.execute("SET ROLE newco_api")
        # 并发用例的请求要有界：等锁最多 15 秒、单条语句最多 30 秒，测试失败时也不会在后台一直挂着
        conn.execute("SET lock_timeout = '15s'")
        conn.execute("SET statement_timeout = '30s'")

    @classmethod
    def clean(cls):
        c = cls.su
        made = c.execute("SELECT station_id, tenant_id FROM project_application WHERE customer_name LIKE 'zz-p107%' "
                         "AND station_id IS NOT NULL").fetchall()
        sids = [m[0] for m in made]
        c.execute("DELETE FROM device WHERE station_id = ANY(%s)", (sids,))
        c.execute("DELETE FROM gateway_bus WHERE gateway_id IN (SELECT id FROM gateway WHERE station_id = ANY(%s))", (sids,))
        c.execute("DELETE FROM gateway WHERE station_id = ANY(%s)", (sids,))
        c.execute("DELETE FROM project_application WHERE customer_name LIKE 'zz-p107%'")
        for sid, tid in made:
            ou = c.execute("DELETE FROM station WHERE id = %s RETURNING org_unit_id", (sid,)).fetchone()
            if ou:
                c.execute("DELETE FROM org_unit WHERE id = %s", (ou[0],))
            if not c.execute("SELECT 1 FROM station WHERE tenant_id = %s", (tid,)).fetchone():
                c.execute("DELETE FROM org_unit WHERE tenant_id = %s", (tid,))
                c.execute("DELETE FROM tenant WHERE id = %s", (tid,))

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

    def audit(self, action, sid):
        return self.su.execute("SELECT actor_login, actor_role, detail, station_id FROM audit_log WHERE action = %s AND target_id = %s "
                               "ORDER BY id DESC LIMIT 1", (action, str(sid))).fetchone()

    def lead_project(self, name):
        r = self.req("platform-admin", "POST", "/api/admin/applications", json={**APP_BODY, "project_name": name, "agent_id": self.agent})
        self.assertEqual(r.status_code, 201, r.text)
        app_id = r.json()["id"]
        # PROJECT_STAGE_FLOW 开：通过 = 跟进；旧前端仍会带许可日期，忽略，不建许可
        with mock.patch.dict(os.environ, {"PROJECT_STAGE_FLOW": "1"}):
            r = self.req("platform-admin", "POST", f"/api/admin/applications/{app_id}/approve",
                         json={"comment": "ok", "license_starts_on": "2026-01-01", "license_ends_on": "2026-12-31"})
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["station_id"]
        code, tid = self.su.execute("SELECT code, tenant_id FROM station WHERE id = %s", (sid,)).fetchone()
        return app_id, sid, code, tid

    def sign_body(self, code, **kw):
        on = self.license.today()
        return {"contract_no": "zz-p107-HT", "signed_on": on.isoformat(), "license_starts_on": on.isoformat(),
                "license_ends_on": (on + timedelta(days=364)).isoformat(), "confirm": code, **kw}

    # ---------- 迁移 ----------
    def test_1_migration_defaults_and_rerun(self):
        rows = self.su.execute("SELECT DISTINCT stage FROM station WHERE id NOT IN "
                               "(SELECT station_id FROM project_application WHERE station_id IS NOT NULL)").fetchall()
        self.assertEqual(rows, [("delivered",)])                       # 现有站（不是经登记建的）回填已交付
        with self.psycopg.connect(DSN) as c:
            with self.assertRaises(self.psycopg.errors.CheckViolation):
                c.execute("UPDATE station SET stage = 'xx' WHERE id = (SELECT min(id) FROM station)")
            c.rollback()
        with self.pool.connection() as c, self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE station SET stage = 'lead' WHERE id = (SELECT min(id) FROM station)")   # api 账号只能经库函数改
        exe = shutil.which("psql")
        if not exe:
            if os.environ.get("CI"):
                raise RuntimeError("CI 里有 TEST_DB_DSN 但找不到 psql")
            self.skipTest("没有 psql")

        def state():
            return (self.su.execute("SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
                                    "WHERE table_name = 'station' ORDER BY column_name").fetchall(),
                    self.su.execute("SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid IN "
                                    "('station'::regclass, 'admin_daily_snapshot'::regclass) ORDER BY 1").fetchall(),
                    self.su.execute("SELECT pg_get_viewdef('station_license_state'::regclass)").fetchone())
        got = []
        for _ in range(2):
            r = subprocess.run([exe, DSN, "-X", "-q", "-v", "ON_ERROR_STOP=1", "-f", str(MIG)], capture_output=True, text=True,
                               env={**os.environ, "PGCLIENTENCODING": "UTF8"})
            self.assertEqual(r.returncode, 0, r.stderr)
            got.append(state())
        self.assertEqual(got[0], got[1])                                   # 连跑两遍结果相同
        self.assertIn("not_activated", got[0][2][0])

    def test_2_rollback_sql(self):
        """文件头的回滚 SQL → 重新上迁移 → 恢复 SQL，原文都能执行：回滚后列、函数没了、阶段存进备份表、视图回到旧口径；
        重新上迁移后全是 delivered；恢复后阶段和合同字段回来、备份表删掉。全程在不提交的事务里。"""
        text = MIG.read_text(encoding="utf-8").splitlines()

        def block(start, end):
            a = next(i for i, x in enumerate(text) if x.startswith(start))
            b = next(i for i, x in enumerate(text) if x.startswith(end))
            body = [x[3:] for x in text[a + 1:b]]
            self.assertEqual((body[0], body[-1]), ("BEGIN;", "COMMIT;"))
            return "\n".join(body[1:-1])
        rollback, restore = block("-- 回滚开始", "-- 回滚结束"), block("-- 恢复开始", "-- 恢复结束")
        forward = "\n".join(x for x in text if x.strip() not in ("BEGIN;", "COMMIT;"))
        _, sid, code, _ = self.lead_project("zz-p107 回滚站")
        _, sid2, code2, _ = self.lead_project("zz-p107 回滚签约站")
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/projects/{sid2}/sign", json=self.sign_body(code2)).status_code, 200)
        before = self.su.execute("SELECT id, stage, contract_no, signed_on, delivered_on, stage_since FROM station WHERE id = ANY(%s) "
                                 "ORDER BY id", ([sid, sid2],)).fetchall()
        with self.psycopg.connect(DSN) as c:
            try:
                c.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL, "
                          "applied_at timestamptz NOT NULL DEFAULT now(), run_count integer NOT NULL DEFAULT 1)")
                c.execute(rollback)
                cols = {r[0] for r in c.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'station'")}
                self.assertFalse({"stage", "contract_no", "signed_on", "delivered_on", "stage_since"} & cols)
                self.assertIsNone(c.execute("SELECT to_regprocedure('sign_project(bigint,bigint,text,date,date,date)')").fetchone()[0])
                self.assertEqual(c.execute("SELECT state FROM station_license_state WHERE station_id = %s", (sid,)).fetchone()[0], "suspended")
                self.assertEqual(c.execute("SELECT id, stage, contract_no, signed_on, delivered_on, stage_since FROM station_stage_backup_99zj "
                                           "WHERE id = ANY(%s) ORDER BY id", ([sid, sid2],)).fetchall(), before)   # 先备份再删列
                self.assertEqual(c.execute("SELECT count(*) FROM schema_migrations WHERE filename = '99zj-project-stage.sql'").fetchone()[0], 0)
                c.execute(forward)                                     # 回滚后再上：可重复执行，新列全是缺省值
                self.assertEqual(c.execute("SELECT stage FROM station WHERE id = %s", (sid,)).fetchone()[0], "delivered")
                self.assertEqual(c.execute("SELECT state FROM station_license_state WHERE station_id = %s", (sid,)).fetchone()[0], "suspended")
                c.execute(restore)                                     # 恢复：阶段和合同字段按备份写回
                self.assertEqual(c.execute("SELECT id, stage, contract_no, signed_on, delivered_on, stage_since FROM station WHERE id = ANY(%s) "
                                           "ORDER BY id", ([sid, sid2],)).fetchall(), before)
                self.assertEqual(c.execute("SELECT state FROM station_license_state WHERE station_id = %s", (sid,)).fetchone()[0],
                                 "not_activated")
                self.assertIsNone(c.execute("SELECT to_regclass('station_stage_backup_99zj')").fetchone()[0])
            finally:
                c.rollback()
        self.assertEqual(self.su.execute("SELECT stage FROM station WHERE id = %s", (sid,)).fetchone()[0], "lead")

    # ---------- 流程：审核通过 → 跟进 → 签合同 → 交付 ----------
    def test_3_flow_and_six_roles(self):
        app_id, sid, code, _ = self.lead_project("zz-p107 流程站")
        st = self.su.execute("SELECT stage, stage_since IS NOT NULL, contract_no FROM station WHERE id = %s", (sid,)).fetchone()
        self.assertEqual(st, ("lead", True, None))
        self.assertEqual(self.su.execute("SELECT count(*) FROM station_license WHERE station_id = %s", (sid,)).fetchone()[0], 0)
        a = self.audit("project.approve", app_id)
        self.assertEqual((a[2]["to_stage"], a[3]), ("lead", sid))
        self.assertIsNone(self.su.execute("SELECT 1 FROM audit_log WHERE action = 'license.create' AND station_id = %s", (sid,)).fetchone())
        d = self.req("platform-admin", "GET", f"/api/admin/projects/{sid}").json()
        self.assertEqual((d["stage"], d["lead_days"], d["lead_overdue"], d["contract_no"]), ("lead", 0, False, None))
        self.assertEqual((d["license"]["state"], d["license"]["blocked"]), ("not_activated", False))   # 未开通 ≠ 已停用
        lst = self.req("platform-admin", "GET", "/api/admin/projects", params={"stage": "lead", "page_size": 100, "facets": "stage,license_state"}).json()
        self.assertIn(sid, [p["id"] for p in lst["items"]])
        self.assertGreaterEqual(lst["facets"]["license_state"].get("not_activated", 0), 1)
        brief = self.req("platform-admin", "GET", "/api/admin/projects",
                         params={"stage": "signed,delivered", "view": "brief", "page_size": 100}).json()["items"]
        self.assertNotIn(sid, [p["id"] for p in brief])                     # 登记网关的项目下拉不列跟进阶段
        self.assertTrue(all(p["stage"] in ("signed", "delivered") for p in brief))
        self.assertEqual(self.req("platform-admin", "GET", "/api/admin/projects", params={"stage": "x"}).status_code, 400)

        sign, deliver = f"/api/admin/projects/{sid}/sign", f"/api/admin/projects/{sid}/deliver"
        for login, role in SIX[1:]:                                       # 只有平台管理员能标记
            with self.subTest(role=role):
                self.assertEqual(self.req(login, "POST", sign, json=self.sign_body(code)).status_code, 403)
                self.assertEqual(self.req(login, "POST", deliver, json={"delivered_on": "2026-12-09", "confirm": code}).status_code, 403)
        self.assertEqual(self.req("platform-admin", "POST", deliver, json={"delivered_on": "2026-12-09", "confirm": code}).status_code, 409)
        self.assertEqual(self.req("platform-admin", "POST", sign, json=self.sign_body("x")).status_code, 400)   # confirm 不对
        on = self.license.today()
        self.assertEqual(self.req("platform-admin", "POST", sign, json=self.sign_body(
            code, license_ends_on=(on - timedelta(days=1)).isoformat())).status_code, 400)
        self.assertEqual(self.req("platform-admin", "POST", sign, json=self.sign_body(code, contract_no="  ")).status_code, 400)
        self.assertEqual(self.su.execute("SELECT stage FROM station WHERE id = %s", (sid,)).fetchone()[0], "lead")   # 被拒的都没改
        self.assertEqual(self.req("platform-admin", "POST", "/api/admin/projects/999999999/sign", json=self.sign_body(code)).status_code, 404)

        r = self.req("platform-admin", "POST", sign, json=self.sign_body(code))
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        self.assertEqual((out["stage"], out["contract_no"], out["signed_on"], out["license_state"]),
                         ("signed", "zz-p107-HT", on.isoformat(), "active"))
        lic = self.su.execute("SELECT id, kind, created_by IS NOT NULL FROM station_license WHERE station_id = %s", (sid,)).fetchall()
        self.assertEqual([(x[1], x[2]) for x in lic], [("paid", True)])
        self.assertEqual(out["license_id"], lic[0][0])
        a = self.audit("project.sign", sid)
        self.assertEqual((a[0], a[1], a[2]["from_stage"], a[2]["to_stage"], a[2]["license_id"]),
                         ("platform-admin", "platform_admin", "lead", "signed", lic[0][0]))
        self.assertNotIn("contract_no", self.audit("license.create", sid)[2])
        r = self.req("platform-admin", "POST", sign, json=self.sign_body(code))   # 不能签两次：先撞上阶段判断，不是「已有 paid」
        self.assertEqual((r.status_code, r.json()["code"], r.json()["detail"]), (409, "state_changed", "项目不在跟进阶段（已签合同或已交付）"))

        self.assertEqual(self.req("platform-admin", "POST", deliver, json={
            "delivered_on": (on - timedelta(days=1)).isoformat(), "confirm": code}).status_code, 400)   # 早于签约日
        r = self.req("platform-admin", "POST", deliver, json={"delivered_on": on.isoformat(), "confirm": code})
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        self.assertEqual((out["stage"], out["delivered_on"], out["gateway_online"], out["warning_code"]),
                         ("delivered", on.isoformat(), False, "no_gateway_online"))   # 没有网关在线：不拦，只提示
        a = self.audit("project.deliver", sid)
        self.assertEqual((a[2]["from_stage"], a[2]["to_stage"], a[2]["gateway_online"]), ("signed", "delivered", False))
        self.assertEqual(self.req("platform-admin", "POST", deliver, json={"delivered_on": on.isoformat(), "confirm": code}).status_code, 409)
        d = self.req("platform-admin", "GET", f"/api/admin/projects/{sid}").json()
        self.assertEqual((d["stage"], d["contract_no"], d["lead_days"]), ("delivered", "zz-p107-HT", None))

    def test_4_customer_fields(self):
        lab_sid = self.req("lab", "GET", "/api/stations").json()["stations"][0]["id"]
        d = self.req("lab", "GET", f"/api/admin/projects/{lab_sid}").json()
        self.assertEqual(d["stage"], "delivered")
        self.assertNotIn("contract_no", d)                                 # 客户侧不出合同编号
        self.assertIn("contract_no", self.req("platform-admin", "GET", f"/api/admin/projects/{lab_sid}").json())

    # ---------- 拦截 ----------
    def test_5_gate_on_off(self):
        _, sid, code, tid = self.lead_project("zz-p107 拦截站")
        su = self.su
        su.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status, config_source) VALUES (%s, %s, %s, 'zz', 'disabled', 'yaml')",
                   (GW, tid, sid))
        su.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status, config_source) VALUES (%s, %s, %s, 'zz', 'active', 'db')",
                   (GW2, tid, sid))
        dev = su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, managed_by) VALUES (%s, %s, 'zz-p107-d', 'zz', 'other', 'db') "
                         "RETURNING id", (tid, sid)).fetchone()[0]
        gone = su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, managed_by, status) "
                          "VALUES (%s, %s, 'zz-p107-r', 'zz', 'other', 'db', 'retired') RETURNING id", (tid, sid)).fetchone()[0]
        calls = [   # (名字, 方法, 路径, 请求体)：开关关时都不是 project_lead（各自原有的校验报别的错或成功）
            ("登记网关", "POST", "/api/admin/gateways", {"station_id": sid, "asset_id": 0, "name": "zz"}),
            ("生成开通包", "POST", f"/api/admin/gateways/{GW}/credentials", {"confirm_id": GW}),
            ("加总线", "POST", f"/api/admin/gateways/{GW}/buses", {"code": "zzb", "driver": "modbus_tcp", "params": {}}),
            ("改总线", "PATCH", f"/api/admin/gateways/{GW}/buses/zzb", {"params": {}}),
            ("删总线", "DELETE", f"/api/admin/gateways/{GW}/buses/zzb", None),
            ("配入设备", "POST", f"/api/admin/projects/{sid}/config-devices", {"customer": {"model_id": 0}, "code": "zz-p107-n", "name": "zz"}),
            ("改设备配置", "PATCH", f"/api/admin/config-devices/{dev}", {"name": "zz-p107 改名"}),
            ("更换设备", "POST", f"/api/admin/config-devices/{dev}/replace", {"asset_id": 0}),
            ("提交版本", "POST", f"/api/admin/gateways/{GW}/configs", {"note": "zz"}),
            ("下发", "POST", f"/api/admin/gateways/{GW2}/config-push", {"confirm": "x"}),
            ("回滚", "POST", f"/api/admin/gateways/{GW2}/config-rollback", {"to_seq": 1, "confirm": "x"}),
            # 评审第 1 轮补的三个：移回同配入、启用网关同登记、切换配置来源同下发
            # （开关关时：移回走到自己的校验 422 config_invalid，启用 / 切换 409 state_changed；都不改数据）
            ("移回设备", "POST", f"/api/admin/config-devices/{gone}/restore", {"bus": "zz-nobus"}),
            ("启用网关", "POST", f"/api/admin/gateways/{GW2}/enable", {"confirm_id": GW2}),
            ("切换配置来源", "POST", f"/api/admin/gateways/{GW2}/config-source", {"confirm_id": GW2, "config_source": "db"}),
        ]
        env = {"PROJECT_DEVICE_CONFIG": "1", "CONFIG_PUSH": "1", "MQTT_DB_AUTH": "1", "MQTT_PUBLIC_URL": "mqtts://broker.invalid:8883"}

        def run(name, method, path, body):
            r = self.req("platform-admin", method, path, **({"json": body} if body is not None else {}))
            return r.status_code, (r.json().get("code") if r.headers.get("content-type", "").startswith("application/json") else None)
        with mock.patch.dict(os.environ, {**env, "PROJECT_STAGE_ENFORCE": "1"}):
            for name, *c in calls:
                with self.subTest(enforce=1, call=name):
                    self.assertEqual(run(name, *c), (409, "project_lead"))
            # 读接口、移出不拦
            self.assertEqual(self.req("platform-admin", "GET", f"/api/admin/projects/{sid}/config-devices").status_code, 200)
            self.assertEqual(self.req("platform-admin", "GET", f"/api/admin/gateways/{GW2}/device-config").status_code, 200)
            self.assertEqual(self.req("platform-admin", "GET", f"/api/admin/gateways/{GW}").status_code, 200)
            r = self.req("platform-admin", "POST", f"/api/admin/config-devices/{dev}/remove", json={"confirm": "x"})
            self.assertEqual((r.status_code, r.json()["code"]), (400, "confirm_required"))   # 移出走到自己的校验，没被拦
            r = self.req("platform-admin", "POST", f"/api/admin/gateways/{GW}/disable", json={"confirm_id": GW})
            self.assertEqual((r.status_code, r.json().get("code")), (409, "state_changed"))   # 停用不拦（GW 本来就是停用）
        self.assertEqual(su.execute("SELECT name FROM device WHERE id = %s", (dev,)).fetchone()[0], "zz")   # 被拦的什么都没改
        self.assertEqual(su.execute("SELECT status FROM device WHERE id = %s", (gone,)).fetchone()[0], "retired")
        self.assertEqual(su.execute("SELECT status, config_source FROM gateway WHERE id = %s", (GW2,)).fetchone(), ("active", "db"))
        with mock.patch.dict(os.environ, {**env, "PROJECT_STAGE_ENFORCE": "0"}):
            for name, *c in calls:
                with self.subTest(enforce=0, call=name):
                    self.assertNotEqual(run(name, *c)[1], "project_lead")
        with mock.patch.dict(os.environ, {**env, "PROJECT_STAGE_ENFORCE": "1"}):
            # 签合同后不再拦
            self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/projects/{sid}/sign", json=self.sign_body(code)).status_code, 200)
            self.assertNotEqual(run(*calls[2])[1], "project_lead")

    # ---------- 开关 PROJECT_STAGE_FLOW 关（默认）：审核通过照旧；没有许可行只有跟进阶段才是未开通 ----------
    def test_6_flow_off_and_not_activated_only_for_lead(self):
        for v, want in (("0", False), ("1", True)):
            with mock.patch.dict(os.environ, {"PROJECT_STAGE_FLOW": v}):   # 前端读开关：决定审核抽屉要不要许可日期
                self.assertEqual(self.req("platform-admin", "GET", "/api/admin/me").json()["features"]["project_stage_flow"], want)
        r = self.req("platform-admin", "POST", "/api/admin/applications",
                     json={**APP_BODY, "project_name": "zz-p107 原流程站", "agent_id": self.agent})
        app_id = r.json()["id"]
        url = f"/api/admin/applications/{app_id}/approve"
        with mock.patch.dict(os.environ, {"PROJECT_STAGE_FLOW": "0"}):
            self.assertEqual(self.req("platform-admin", "POST", url, json={"comment": "ok"}).status_code, 400)   # 必须带许可日期
            r = self.req("platform-admin", "POST", url, json={"comment": "ok", "license_starts_on": "2026-01-01",
                                                              "license_ends_on": "2099-12-31"})
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["station_id"]
        self.assertEqual(self.su.execute("SELECT stage FROM station WHERE id = %s", (sid,)).fetchone()[0], "delivered")
        self.assertEqual(self.su.execute("SELECT kind FROM station_license WHERE station_id = %s", (sid,)).fetchall(), [("paid",)])
        self.assertEqual(self.audit("project.approve", app_id)[2]["license_ends_on"], "2099-12-31")
        self.assertIsNotNone(self.su.execute("SELECT 1 FROM audit_log WHERE action = 'license.create' AND station_id = %s", (sid,)).fetchone())
        # 已交付但没有许可行（手工删掉）：仍是已停用，原有的闸不放松；跟进阶段没有许可行才是未开通
        self.su.execute("DELETE FROM station_license WHERE station_id = %s", (sid,))
        _, lead_sid, _, _ = self.lead_project("zz-p107 未开通站")
        view = dict(self.su.execute("SELECT station_id, state FROM station_license_state WHERE station_id = ANY(%s)",
                                    ([sid, lead_sid],)).fetchall())
        self.assertEqual(view, {sid: "suspended", lead_sid: "not_activated"})
        for s_id, want in ((sid, "suspended"), (lead_sid, "not_activated")):
            d = self.req("platform-admin", "GET", f"/api/admin/projects/{s_id}").json()
            self.assertEqual(d["license"]["state"], want)
            self.assertEqual(self.req("platform-admin", "GET", f"/api/admin/projects/{s_id}/license").json()["state"], want)
        lst = self.req("platform-admin", "GET", "/api/admin/licenses", params={"state": "suspended", "page_size": 100}).json()["items"]
        self.assertIn(sid, [x["station_id"] for x in lst])
        with mock.patch.dict(os.environ, {"LICENSE_ENFORCE": "1"}):
            with self.pool.connection() as c:
                with self.assertRaises(Exception) as e:
                    self.license.check(c, sid)
                self.assertEqual(e.exception.status_code, 402)
                self.license.check(c, lead_sid)                        # 未开通不拦
        # 运营概览每日快照：同一口径（用一个远期日子写，写完删掉）
        from newco import overview
        day = date(2099, 1, 1)
        try:
            overview.write_snapshot(self.su, day)
            snap = dict(self.su.execute("SELECT station_id, license_state FROM admin_daily_snapshot WHERE day = %s AND station_id = ANY(%s)",
                                        (day, [sid, lead_sid])).fetchall())
            self.assertEqual(snap, {sid: "suspended", lead_sid: "not_activated"})
        finally:
            self.su.execute("DELETE FROM admin_daily_snapshot WHERE day = %s", (day,))

    # ---------- 客户侧看不到合同编号：操作日志里也查不到 project.sign ----------
    def test_7_customer_audit_has_no_sign(self):
        lab_sid = self.req("lab", "GET", "/api/stations").json()["stations"][0]["id"]
        code = self.su.execute("SELECT code FROM station WHERE id = %s", (lab_sid,)).fetchone()[0]
        self.su.execute("UPDATE station SET stage = 'lead' WHERE id = %s", (lab_sid,))   # 借客户能看到的站走一遍签合同，结束复原
        lid = None
        try:
            r = self.req("platform-admin", "POST", f"/api/admin/projects/{lab_sid}/sign", json=self.sign_body(code))
            self.assertEqual(r.status_code, 200, r.text)
            lid = r.json()["license_id"]
            q = {"station_id": lab_sid, "page_size": 100}
            self.assertTrue(self.req("platform-admin", "GET", "/api/admin/audit", params={**q, "action": "project.sign"}).json()["items"])
            seen = 0
            for login, role in SIX[2:]:                                # 客户侧四个角色
                with self.subTest(role=role):
                    r = self.req(login, "GET", "/api/admin/audit", params={**q, "action": "project.sign"})
                    self.assertIn(r.status_code, (200, 403))
                    if r.status_code == 200:
                        self.assertEqual(r.json()["items"], [])
                        self.assertNotIn("zz-p107-HT", self.req(login, "GET", "/api/admin/audit", params=q).text)
                        seen += bool(self.req(login, "GET", "/api/admin/audit", params={**q, "action": "license.create"}).json()["items"])
                    d = self.req(login, "GET", f"/api/admin/projects/{lab_sid}")
                    if d.status_code == 200:
                        self.assertNotIn("contract_no", d.json())
            self.assertGreater(seen, 0)                                 # 同一站的 license.create 客户能看到：范围对，只是 project.* 不给
        finally:
            self.su.execute("UPDATE station SET stage = 'delivered', contract_no = NULL, signed_on = NULL, stage_since = NULL WHERE id = %s",
                            (lab_sid,))
            self.su.execute("DELETE FROM station_license WHERE station_id = %s AND created_by IS NOT NULL AND kind = 'paid' "
                            "AND id = %s", (lab_sid, lid))

    # ---------- 评审第 1、2 轮：跟进阶段续费 / 改期一律 409（两个开关 2×2 都一样）；签合同只建一条 paid；已有 paid / 不在跟进时签合同拒绝 ----------
    def lic_count(self, sid):
        return self.su.execute("SELECT count(*) FROM station_license WHERE station_id = %s", (sid,)).fetchone()[0]

    def lic_audits(self, sid):
        return self.su.execute("SELECT count(*) FROM audit_log WHERE action LIKE 'license.%%' AND target_id = %s", (str(sid),)).fetchone()[0]

    def assert_renew_refused(self, sid, code):
        on, lic = self.license.today(), f"/api/admin/projects/{sid}/license"
        n_lic, n_audit = self.lic_count(sid), self.lic_audits(sid)
        for flow, enforce in itertools.product("01", "01"):
            with self.subTest(sid=sid, flow=flow, enforce=enforce), \
                    mock.patch.dict(os.environ, {"PROJECT_STAGE_FLOW": flow, "PROJECT_STAGE_ENFORCE": enforce}):
                for path, body in ((f"{lic}/renew", {"starts_on": on.isoformat(), "ends_on": (on + timedelta(days=30)).isoformat()}),
                                   (f"{lic}/end-date", {"ends_on": (on + timedelta(days=60)).isoformat()})):
                    r = self.req("platform-admin", "POST", path, json={**body, "confirm": code})
                    self.assertEqual((r.status_code, r.json().get("code"), r.json().get("detail")),
                                     (409, "state_changed", "项目还在跟进阶段，请先标记已签合同"), path)
        self.assertEqual((self.lic_count(sid), self.lic_audits(sid)), (n_lic, n_audit))   # 没有新许可、没有新审计

    def test_8_lead_renew_refused_and_single_paid_license(self):
        _, sid, code, _ = self.lead_project("zz-p107 续费站")
        on = self.license.today()
        self.assert_renew_refused(sid, code)
        self.assertEqual((self.lic_count(sid), self.lic_audits(sid)), (0, 0))
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/projects/{sid}/sign", json=self.sign_body(code)).status_code, 200)
        self.assertEqual(self.su.execute("SELECT kind FROM station_license WHERE station_id = %s", (sid,)).fetchall(), [("paid",)])
        # 签合同之后续费照常
        r = self.req("platform-admin", "POST", f"/api/admin/projects/{sid}/license/end-date",
                     json={"ends_on": (on + timedelta(days=400)).isoformat(), "confirm": code})
        self.assertEqual(r.status_code, 200, r.text)

        # 跟进阶段手工插过一行 paid（旧数据 / 运维补录）：续费 / 改期仍 409（不因为已有 paid 就放行）；签合同拒绝，不再叠一条，阶段不变
        _, sid2, code2, _ = self.lead_project("zz-p107 手工许可站")
        self.su.execute("INSERT INTO station_license (station_id, kind, starts_on, ends_on) VALUES (%s, 'paid', %s, %s)",
                        (sid2, on, on + timedelta(days=30)))
        self.assert_renew_refused(sid2, code2)
        r = self.req("platform-admin", "POST", f"/api/admin/projects/{sid2}/sign", json=self.sign_body(code2))
        self.assertEqual((r.status_code, r.json().get("code")), (409, "state_changed"))
        self.assertEqual(self.lic_count(sid2), 1)
        self.assertEqual(self.su.execute("SELECT stage FROM station WHERE id = %s", (sid2,)).fetchone()[0], "lead")
        self.assertIsNone(self.audit("project.sign", sid2))

        # 已交付、只有 internal 许可（同 99g 给种子站的）：签合同 409「不在跟进阶段」，阶段不退回、不多出 paid（钉住库函数的阶段判断，
        # 这里没有 paid，「已有 paid」那道判断兜不住）
        _, sid3, code3, _ = self.lead_project("zz-p107 内部许可站")
        self.su.execute("UPDATE station SET stage = 'delivered' WHERE id = %s", (sid3,))
        self.su.execute("INSERT INTO station_license (station_id, kind, starts_on) VALUES (%s, 'internal', %s)", (sid3, on))
        r = self.req("platform-admin", "POST", f"/api/admin/projects/{sid3}/sign", json=self.sign_body(code3))
        self.assertEqual((r.status_code, r.json().get("code"), r.json().get("detail")), (409, "state_changed", "项目不在跟进阶段（已签合同或已交付）"))
        self.assertEqual(self.su.execute("SELECT stage, contract_no FROM station WHERE id = %s", (sid3,)).fetchone(), ("delivered", None))
        self.assertEqual(self.su.execute("SELECT kind FROM station_license WHERE station_id = %s", (sid3,)).fetchall(), [("internal",)])
        self.assertIsNone(self.audit("project.sign", sid3))

    # ---------- 评审第 1、2 轮：并发。两个请求都走真实接口；第三条连接先占住行锁，用 pg_stat_activity 确认两个请求都在等锁，再放锁 ----------
    def race(self, lock_sql, lock_args, path, body, env=None, while_locked=None):
        """返回两个请求的 [(状态码, 响应 JSON)]，按状态码排序。全程有界：等锁确认 10 秒；请求连接 lock_timeout 15 秒 / statement_timeout 30 秒
        （见 _configure）；持锁连接 statement_timeout 和 idle_in_transaction_session_timeout 兜底；放锁后 join 有超时，
        还没结束就按记下的 pid 终止后端，不让线程在后台留着。"""
        import threading
        import time

        from fastapi.testclient import TestClient
        holder = self.psycopg.connect(DSN)
        res, pids, ts = [], [], []
        try:
            holder.execute("SET statement_timeout = '30s'")
            holder.execute("SET idle_in_transaction_session_timeout = '60s'")
            holder.execute(lock_sql, lock_args)                          # 占住行锁，不提交
            hpid = holder.info.backend_pid

            def post():
                r = TestClient(self.api.app).post(path, json=body, cookies={self.auth.COOKIE: self.tokens["platform-admin"]})
                res.append((r.status_code, r.json()))
            with mock.patch.dict(os.environ, env or {}):
                ts = [threading.Thread(target=post, daemon=True) for _ in range(2)]
                for t in ts:
                    t.start()
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    # 只看测试连接池里的连接（两个请求用的就是这两条）：在等锁，且挡住它的只有持锁连接或另一个请求
                    # （第二个到的排在第一个后面）。别的会话（同库里并行的其他测试、autovacuum）不会被算进来
                    pool = sorted(self.pool_pids)
                    rows = self.su.execute(
                        "SELECT pid, pg_blocking_pids(pid) FROM pg_stat_activity WHERE pid = ANY(%s::int[]) AND wait_event_type = 'Lock' "
                        "AND cardinality(pg_blocking_pids(pid)) > 0 AND pg_blocking_pids(pid) <@ %s::int[]",
                        (pool, [hpid, *pool])).fetchall()
                    pids = [x[0] for x in rows]
                    if len(pids) >= 2:
                        break
                    time.sleep(0.05)
                self.assertEqual(len(pids), 2, "两个请求应该都在等锁")
                self.assertTrue(any(hpid in x[1] for x in rows), "至少一个请求直接被持锁连接挡住")
                self.assertEqual(res, [])                                 # 锁没放，谁也没返回
                if while_locked:
                    while_locked()
                holder.rollback()                                         # 放锁
                for t in ts:
                    t.join(20)
        finally:
            holder.close()                                                # 断言失败时也放锁
            for t in ts:
                t.join(20)
            if any(t.is_alive() for t in ts) and pids:
                self.su.execute("SELECT pg_terminate_backend(p) FROM unnest(%s::int[]) p", (pids,))
                for t in ts:
                    t.join(5)
        self.assertFalse(any(t.is_alive() for t in ts))
        return sorted(res, key=lambda x: x[0])

    def test_9_concurrent_approve_lead(self):
        r = self.req("platform-admin", "POST", "/api/admin/applications",
                     json={**APP_BODY, "project_name": "zz-p107 并发审核站", "agent_id": self.agent})
        app_id = r.json()["id"]
        def pending():   # 等锁期间第三个会话看到的仍是待审
            self.assertEqual(self.su.execute("SELECT status FROM project_application WHERE id = %s", (app_id,)).fetchone()[0], "pending")
        res = self.race("SELECT 1 FROM project_application WHERE id = %s FOR UPDATE", (app_id,),
                        f"/api/admin/applications/{app_id}/approve", {"comment": "ok"}, env={"PROJECT_STAGE_FLOW": "1"}, while_locked=pending)
        self.assertEqual([x[0] for x in res], [200, 409])
        self.assertEqual((res[1][1]["code"], res[1][1]["detail"]), ("state_changed", "登记单已审核或已撤回"))
        sids = [x[0] for x in self.su.execute("SELECT id FROM station WHERE name = 'zz-p107 并发审核站'").fetchall()]
        self.assertEqual(len(sids), 1)                                    # 只建了一个站
        self.assertEqual(res[0][1]["station_id"], sids[0])
        self.assertEqual(self.su.execute("SELECT stage FROM station WHERE id = %s", (sids[0],)).fetchone()[0], "lead")
        self.assertEqual(self.lic_count(sids[0]), 0)                       # 跟进阶段不建许可
        self.assertEqual(self.su.execute("SELECT count(*) FROM audit_log WHERE action = 'project.approve' AND target_id = %s",
                                         (str(app_id),)).fetchone()[0], 1)  # 输的那个没留审计
        self.assertEqual(self.lic_audits(sids[0]), 0)

    def test_10_concurrent_sign(self):
        _, sid, code, _ = self.lead_project("zz-p107 并发签约站")
        res = self.race("SELECT 1 FROM station WHERE id = %s FOR UPDATE", (sid,), f"/api/admin/projects/{sid}/sign", self.sign_body(code))
        self.assertEqual([x[0] for x in res], [200, 409])
        self.assertEqual((res[1][1]["code"], res[1][1]["detail"]), ("state_changed", "项目不在跟进阶段（已签合同或已交付）"))
        self.assertEqual(self.su.execute("SELECT kind FROM station_license WHERE station_id = %s", (sid,)).fetchall(), [("paid",)])
        for action in ("project.sign", "license.create"):               # 输的那个没留下多余的日志
            self.assertEqual(self.su.execute("SELECT count(*) FROM audit_log WHERE action = %s AND target_id = %s",
                                             (action, str(sid))).fetchone()[0], 1, action)
