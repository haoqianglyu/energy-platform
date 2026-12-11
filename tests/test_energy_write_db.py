"""P1-13b 用电分类写接口：电表用电配置逐块 / 批量写、区域、项目自建细分、大类字典和平台预置细分；迁移 99zm 的授权。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_energy_write_db

库用例要 TEST_DB_DSN（CI 的 python-tests 有临时库），没设时跳过。自己建站（借演示站的租户和组织节点），用完删掉；
接口走 newco_api 账号的连接池（同时验证 99zm 的授权够用、不多给）。改了全平台字典的用例在 finally 里改回来。
"""
import os
import re
import threading
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import api_admin, diag_task
from newco import api_admin_energy_write as W
from newco.errors import ApiError

DSN = os.environ.get("TEST_DB_DSN")
INIT = Path(__file__).resolve().parent.parent / "deploy" / "db" / "init"
MIGRATION = INIT / "99zm-energy-config-write.sql"
CUSTOMER_SIDE = ("demo-admin", "east", "demo-operator", "viewer", "ai-agent")
PROJECT_WRITES = (("patch", "/api/admin/projects/{station_id}/energy-meters/{device_id}"),
                  ("patch", "/api/admin/projects/{station_id}/energy-meters"),
                  ("post", "/api/admin/projects/{station_id}/areas"), ("patch", "/api/admin/projects/{station_id}/areas/{area_id}"),
                  ("delete", "/api/admin/projects/{station_id}/areas/{area_id}"),
                  ("post", "/api/admin/projects/{station_id}/energy-subitems"),
                  ("patch", "/api/admin/projects/{station_id}/energy-subitems/{subitem_id}"),
                  ("delete", "/api/admin/projects/{station_id}/energy-subitems/{subitem_id}"))
PLATFORM_WRITES = (("patch", "/api/admin/energy-categories/{code}"), ("post", "/api/admin/energy-categories/{code}/subitems"),
                   ("patch", "/api/admin/energy-subitems/{subitem_id}"))


FAKE_REQ = SimpleNamespace(state=SimpleNamespace(user=None), headers={}, client=None)   # 不走接口直接调函数时给审计用


def _strip_tx(sql: str) -> str:
    return re.sub(r"^\s*(BEGIN|COMMIT);\s*$", "", sql, flags=re.M)


def rollback_sql() -> str:
    lines = MIGRATION.read_text(encoding="utf-8").splitlines()
    start = next(i for i, x in enumerate(lines) if x.startswith("-- 回滚"))
    body = []
    for x in lines[start + 1:]:
        if not x.startswith("--   "):
            break
        body.append(x[5:])
    return "\n".join(body)


class EnergyWritePureTest(unittest.TestCase):
    def test_endpoint_permissions_documented(self):
        """项目里的写 = devices 写（平台 + 代理商管理员）；字典和平台预置细分只给平台管理员；全是「设备与网关」分组。"""
        spec = api.app.openapi()
        for m, p in PROJECT_WRITES:
            perm = spec["paths"][p][m]["x-permission"]
            self.assertEqual((perm["kind"], perm["feature"], perm["write"], perm["roles"]),
                             ("admin", "devices", True, ["platform_admin", "agent_admin"]), (m, p))
        for m, p in PLATFORM_WRITES:
            self.assertEqual(spec["paths"][p][m]["x-permission"]["roles"], ["platform_admin"], (m, p))
        self.assertNotIn("delete", spec["paths"]["/api/admin/energy-categories/{code}"])      # 大类不删，停用用 status
        self.assertNotIn("delete", spec["paths"]["/api/admin/energy-subitems/{subitem_id}"])  # 平台预置细分不删
        self.assertNotIn("delete", spec["paths"]["/api/admin/projects/{station_id}/energy-meters/{device_id}"])   # 取消配置用 PATCH

    def test_migration_grants_and_rollback_shape(self):
        """99zm：energy_meter 的写权限不含 parent_meter_id、不给 DELETE；device 只开 area_id / measures_device_id；
        反向 SQL 收回这些、删台账行；compose 挂载了；不在 init 目录放回滚文件。"""
        sql = MIGRATION.read_text(encoding="utf-8")
        body = sql[sql.index("\nBEGIN;"):]
        self.assertNotIn("parent_meter_id", body)
        self.assertRegex(body, r"UPDATE \(area_id, measures_device_id\) ON device TO newco_api")
        self.assertNotRegex(body, r"DELETE[^;]*ON energy_meter")
        self.assertIn("SET LOCAL lock_timeout", body)
        rb = rollback_sql()
        self.assertIn("REVOKE UPDATE (area_id, measures_device_id) ON device FROM newco_api;", rb)
        self.assertTrue(rb.rstrip().endswith("DELETE FROM schema_migrations WHERE filename = '99zm-energy-config-write.sql';\nCOMMIT;"))
        compose = (INIT.parent.parent.parent / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("./deploy/db/init/99zm-energy-config-write.sql:/docker-entrypoint-initdb.d/99zm-energy-config-write.sql:ro", compose)
        self.assertEqual(list(INIT.glob("*rollback*")), [])

    def test_audit_actions_are_internal(self):
        """用电配置的审计是内部类（同 device_config.*）：不进客户可见的操作日志。"""
        for a in ("energy_meter.update", "energy_area.create", "energy_subitem.delete", "energy_category.update"):
            self.assertFalse(any(a.startswith(p) for p in api_admin.CUSTOMER_AUDIT_PREFIXES), a)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class EnergyWriteDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool

        from newco import auth
        cls.psycopg, cls.auth = psycopg, auth
        cls._flag = os.environ.get("ENERGY_CONFIG")
        os.environ["ENERGY_CONFIG"] = "1"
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
        cls.tag = uuid.uuid4().hex[:6]
        cls.agent_b = q("INSERT INTO agent (code, name) VALUES (%s, %s) RETURNING id", f"zz-ew-{cls.tag}", f"测试代理乙 {cls.tag}")[0]
        cls.tenant, cls.ou = q("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'")

    @classmethod
    def _finish(cls):
        try:
            sids = cls.stations
            if sids:
                cls.su.execute("DELETE FROM device WHERE station_id = ANY(%s)", (sids,))
                cls.su.execute("DELETE FROM station WHERE id = ANY(%s)", (sids,))
            cls.su.execute("DELETE FROM energy_meter WHERE subitem_id IN (SELECT id FROM energy_subitem WHERE name LIKE 'zz%%')")
            cls.su.execute("DELETE FROM energy_subitem WHERE station_id IS NULL AND name LIKE 'zz%%'")
            cls.su.execute("DELETE FROM agent WHERE id = %s", (cls.agent_b,))
        finally:
            cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
            if cls._flag is None:
                os.environ.pop("ENERGY_CONFIG", None)
            else:
                os.environ["ENERGY_CONFIG"] = cls._flag
            api.pool = cls._orig
            cls.pool.close()
            cls.su.close()

    # ---------- 造数据 ----------
    def station(self, agent=None):
        sid = self.q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, '测试站·用电写', %s) RETURNING id",
                     self.tenant, self.ou, f"zz-ew-{uuid.uuid4().hex[:8]}", agent or self.agent_a)[0]
        self.stations.append(sid)
        return sid

    def dev(self, sid, code, kind="meter", status="active"):
        return self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, status) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                      self.tenant, sid, code, "测试 " + code, kind, status)[0]

    def area(self, sid, name, parent=None):
        return self.q("INSERT INTO station_area (station_id, parent_id, name) VALUES (%s, %s, %s) RETURNING id", sid, parent, name)[0]

    def own_sub(self, sid, cat="production", name="zz 注塑"):
        return self.q("INSERT INTO energy_subitem (category_code, station_id, name) VALUES (%s, %s, %s) RETURNING id", cat, sid, name)[0]

    def preset(self, cat, name):
        return self.q("SELECT id FROM energy_subitem WHERE station_id IS NULL AND category_code = %s AND name = %s", cat, name)[0]

    def cfg(self, did):
        return self.q("SELECT em.is_total, em.category_code, em.subitem_id, em.max_kw::float, d.area_id, d.measures_device_id "
                      "FROM device d LEFT JOIN energy_meter em ON em.device_id = d.id WHERE d.id = %s", did)

    def audits(self, sid, action):
        return self.su.execute("SELECT target_id, detail, actor_login FROM audit_log WHERE station_id = %s AND action = %s ORDER BY id",
                               (sid, action)).fetchall()

    def req(self, who, method, path, **kw):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        if who:
            cl.cookies.set(self.auth.COOKIE, self.tokens[who])
        return cl.request(method, path, **kw)

    def ok(self, r, status=200):
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def mpatch(self, sid, did, who="platform-admin", **body):
        return self.req(who, "PATCH", f"/api/admin/projects/{sid}/energy-meters/{did}", json=body)

    # ---------- 权限 ----------
    def writes(self, sid):
        """一个项目上全部 8 个写接口（各造一份自己的对象），外加两条「请求体本身就不对」的：权限 / 开关 / 项目可见要先于请求体校验。"""
        m, a, sub = self.dev(sid, f"zz-m{uuid.uuid4().hex[:4]}"), self.area(sid, "zz 区甲"), self.own_sub(sid, "office", f"zz 细分{uuid.uuid4().hex[:4]}")
        base = f"/api/admin/projects/{sid}"
        return [("PATCH", f"{base}/energy-meters/{m}", {"max_kw": 10}),
                ("PATCH", f"{base}/energy-meters", {"items": [{"device_id": m, "max_kw": 11}]}),
                ("POST", f"{base}/areas", {"name": "zz 区乙"}),
                ("PATCH", f"{base}/areas/{a}", {"name": "zz 区丙"}),
                ("POST", f"{base}/energy-subitems", {"category_code": "office", "name": "zz 打印"}),
                ("PATCH", f"{base}/energy-subitems/{sub}", {"name": "zz 改名"}),
                ("DELETE", f"{base}/areas/{a}", None),
                ("DELETE", f"{base}/energy-subitems/{sub}", None)], \
            [("PATCH", f"{base}/energy-meters", {"items": [{"device_id": m, "max_kw": 1}, {"device_id": m, "max_kw": 2}]}),
             ("PATCH", f"{base}/energy-meters/{m}", {"parent_meter_id": m})]

    def state(self, sid):
        """一个项目的用电配置全貌：被拒的请求前后要一样。"""
        return [self.su.execute(sql, (sid,)).fetchall() for sql in (
            "SELECT device_id, is_total, category_code, subitem_id, max_kw, updated_at FROM energy_meter WHERE station_id = %s ORDER BY 1",
            "SELECT id, parent_id, name, kind FROM station_area WHERE station_id = %s ORDER BY 1",
            "SELECT id, category_code, name, std_code FROM energy_subitem WHERE station_id = %s ORDER BY 1",
            "SELECT id, area_id, measures_device_id FROM device WHERE station_id = %s ORDER BY 1")]

    def test_roles_and_scope(self):
        """表驱动，覆盖全部 8 个项目写接口：客户侧和 AI 账号 403、未登录 401、开关关 404、代理商对别家项目 404，被拒的都不改库；
        请求体本身不对（重复 device_id、parent_meter_id）时也先按权限 / 开关 / 可见范围拒。字典和平台预置细分只给平台管理员。
        平台管理员任意项目、代理商本代理商项目全部能写。"""
        st, other = self.station(self.agent_a), self.station(self.agent_b)
        mine, mine_bad = self.writes(st)
        theirs, theirs_bad = self.writes(other)
        host = self.preset("hvac", "主机")
        plat = [("PATCH", "/api/admin/energy-categories/other", {"sort": 60}),
                ("POST", "/api/admin/energy-categories/other/subitems", {"name": "zz 预置"}),
                ("PATCH", f"/api/admin/energy-subitems/{host}", {"name": "主机"})]
        before, before_o = self.state(st), self.state(other)
        presets = self.su.execute("SELECT id, name FROM energy_subitem WHERE station_id IS NULL ORDER BY id").fetchall()
        cats = self.su.execute("SELECT code, name, sort, status FROM energy_category ORDER BY code").fetchall()
        for who in CUSTOMER_SIDE:
            for m_, p, b in mine + mine_bad + plat:
                with self.subTest(who=who, m=m_, p=p):
                    self.assertEqual(self.req(who, m_, p, json=b).status_code, 403)
        for m_, p, b in mine + mine_bad + plat:
            with self.subTest(who=None, m=m_, p=p):
                self.assertEqual(self.req(None, m_, p, json=b).status_code, 401)
        with mock.patch.dict(os.environ, {"ENERGY_CONFIG": "0"}):
            for m_, p, b in mine + mine_bad + plat:
                with self.subTest(flag=0, m=m_, p=p):
                    self.assertEqual(self.req("platform-admin", m_, p, json=b).status_code, 404)
        for m_, p, b in theirs + theirs_bad + [("GET", f"/api/admin/projects/{other}/energy-subitems", None)]:
            with self.subTest(agent="other", m=m_, p=p):
                self.assertEqual(self.req("agent_demo", m_, p, json=b).status_code, 404)
        for m_, p, b in plat:
            with self.subTest(agent="plat", m=m_, p=p):
                self.assertEqual(self.req("agent_demo", m_, p, json=b).status_code, 403)
        self.assertEqual(self.req("agent_demo", "PATCH", f"/api/admin/projects/{st}/energy-subitems/{host}", json={"name": "x"}).status_code,
                         404)                                                    # 代理商也不能从项目路径改平台预置细分
        self.assertEqual((self.state(st), self.state(other)), (before, before_o))  # 上面被拒的请求都没改库
        self.assertEqual(self.su.execute("SELECT id, name FROM energy_subitem WHERE station_id IS NULL ORDER BY id").fetchall(), presets)
        self.assertEqual(self.su.execute("SELECT code, name, sort, status FROM energy_category ORDER BY code").fetchall(), cats)
        for who, cases in (("agent_demo", mine), ("platform-admin", theirs + plat)):
            for m_, p, b in cases:
                with self.subTest(ok=who, m=m_, p=p):
                    self.assertIn(self.req(who, m_, p, json=b).status_code, (200, 201))
        self.assertEqual(self.q("SELECT count(*) FROM energy_meter WHERE station_id = %s AND max_kw = 11", st), (1,))
        self.assertEqual([r[2] for r in self.state(st)[1]], ["zz 区乙"])              # 区甲改名后被删、区乙新建
        self.assertEqual([r[2] for r in self.state(other)[2]], ["zz 打印"])

    # ---------- 电表 ----------
    def test_meter_validation(self):
        """同项目校验、细分大类一致、停用大类、只给电表、总表清空大类细分、parent_meter_id 非空 400、第二块总表不带确认 409、计量对象冲突 409。"""
        st, other = self.station(), self.station()
        m, m2, total, comp = self.dev(st, "zz-m"), self.dev(st, "zz-m2"), self.dev(st, "zz-t"), self.dev(st, "zz-comp", "compressor")
        comp_o, area_o = self.dev(other, "zz-co", "compressor"), self.area(other, "别家区")
        host, air, own_o = self.preset("hvac", "主机"), self.preset("power", "空压"), self.own_sub(other)
        own = self.own_sub(st, "production", "zz 注塑")
        bad = [({"category_code": "hvac", "subitem_id": air}, 422, "不一致"),
               ({"category_code": "production", "subitem_id": own_o}, 422, "不属于本项目"),
               ({"subitem_id": host}, 422, "先填大类"),
               ({"category_code": "nope"}, 422, "不存在"),
               ({"area_id": area_o}, 422, "不属于本项目"),
               ({"measures_device_id": comp_o}, 422, "不属于本项目"),
               ({"measures_device_id": m2}, 422, "是电表"),
               ({"measures_device_id": m}, 422, "自己"),
               ({"parent_meter_id": m2}, 400, "上级电表"),
               ({"is_total": None}, 422, "true / false"),
               ({"max_kw": 0}, 422, None)]
        for body, status, text in bad:
            with self.subTest(body=body):
                r = self.mpatch(st, m, **body)
                self.assertEqual(r.status_code, status, r.text)
                if text:
                    self.assertIn(text, r.json()["detail"])
        self.assertEqual(self.mpatch(st, comp, category_code="hvac").status_code, 422)          # 只给电表
        self.assertEqual(self.mpatch(other, m, max_kw=1).status_code, 404)                     # 别的项目的路径下改不到
        self.assertEqual(self.cfg(m), (None, None, None, None, None, None))
        got = self.ok(self.mpatch(st, m, category_code="production", subitem_id=own, measures_device_id=comp, max_kw=45,
                                  parent_meter_id=None))
        self.assertEqual({k: got[k] for k in ("configured", "category_code", "subitem_id", "subitem_name", "measures_device_id", "max_kw")},
                         {"configured": True, "category_code": "production", "subitem_id": own, "subitem_name": "zz 注塑",
                          "measures_device_id": comp, "max_kw": 45.0})
        self.ok(self.mpatch(st, m, category_code="hvac"))                                      # 换大类没给细分 → 细分清空
        self.assertEqual(self.cfg(m)[1:3], ("hvac", None))
        self.ok(self.mpatch(st, m, subitem_id=host))
        # 总表：传了大类细分也清空
        got = self.ok(self.mpatch(st, total, is_total=True, category_code="hvac", subitem_id=host))
        self.assertEqual((got["is_total"], got["category_code"], got["subitem_id"]), (True, None, None))
        for extra in ({}, {"confirm_multi_total": False}):
            r = self.mpatch(st, m, is_total=True, **extra)
            self.assertEqual((r.status_code, r.json()["code"]), (409, "multi_total_confirm"), r.text)
            self.assertEqual(r.json()["detail"], "本项目已有总表 zz-t，多路进线请确认后再设")
            self.assertEqual(r.json()["total_meters"], ["zz-t"])
        self.assertEqual(self.cfg(m)[:3], (False, "hvac", host))
        r = self.mpatch(st, m2, measures_device_id=comp)
        self.assertEqual((r.status_code, r.json()["code"]), (409, "meter_conflict"), r.text)
        # 取消配置：UPDATE，不删配置行
        self.ok(self.mpatch(st, total, is_total=False))
        self.ok(self.mpatch(st, m, category_code=None))
        self.assertEqual(self.q("SELECT is_total, category_code, subitem_id FROM energy_meter WHERE device_id = %s", m), (False, None, None))
        self.assertEqual(self.q("SELECT is_total FROM energy_meter WHERE device_id = %s", total), (False,))
        self.ok(self.mpatch(st, m, is_total=True))                                             # 原总表取消后可以换，不用确认
        # 停用的大类不能新选；已经配了的保留并标停用
        self.ok(self.mpatch(st, m2, category_code="other"))
        self.su.execute("UPDATE energy_category SET status = 'disabled' WHERE code = 'other'")
        try:
            r = self.mpatch(st, total, category_code="other")
            self.assertEqual((r.status_code, r.json()["code"]), (422, "energy_invalid"))
            got = self.ok(self.mpatch(st, m2, max_kw=5))                                       # 改别的字段不受影响
            self.assertEqual((got["category_code"], got["category_name"], got["category_status"]), ("other", "其他", "disabled"))
        finally:
            self.su.execute("UPDATE energy_category SET status = 'active' WHERE code = 'other'")

    def test_meter_audit_before_after(self):
        """energy_meter.update 记改前改后、操作人、项目；没有变化不写也不记；YAML 管理的和已移出的电表也能配。"""
        st = self.station()
        m, r = self.dev(st, "zz-m"), self.dev(st, "zz-r", status="retired")
        self.su.execute("UPDATE device SET managed_by = 'yaml' WHERE id = %s", (m,))
        self.ok(self.mpatch(st, m, is_total=True, max_kw=100))
        self.ok(self.mpatch(st, m, is_total=True, max_kw=100))                                 # 没变化
        self.ok(self.mpatch(st, r, category_code="lighting", who="agent_demo"))
        rows = self.audits(st, "energy_meter.update")
        self.assertEqual(len(rows), 2)
        (t1, d1, who1), (t2, d2, who2) = rows
        self.assertEqual((t1, who1, d1["code"]), (str(m), "platform-admin", "zz-m"))
        self.assertEqual(d1["before"], {"area_id": None, "measures_device_id": None, "is_total": False, "category_code": None,
                                        "subitem_id": None, "max_kw": None})
        self.assertEqual((d1["after"]["is_total"], d1["after"]["max_kw"]), (True, 100.0))
        self.assertEqual((t2, who2, d2["after"]["category_code"]), (str(r), "agent_demo", "lighting"))
        self.assertEqual(self.q("SELECT updated_by FROM energy_meter WHERE device_id = %s", r)[0],
                         self.q("SELECT id FROM users WHERE login = 'agent_demo'")[0])

    def test_batch_audit_only_changed(self):
        """批量：没变化的表不写也不记审计（批量模型多出的 device_id 不算配置字段）；一批里有变有不变时只记变了的，前后字段集合相同。"""
        st = self.station()
        a, b = self.dev(st, "zz-a"), self.dev(st, "zz-b")
        path = f"/api/admin/projects/{st}/energy-meters"
        self.ok(self.req("platform-admin", "PATCH", path, json={"items": [{"device_id": a, "max_kw": 5}, {"device_id": b, "max_kw": 6}]}))
        self.assertEqual(len(self.audits(st, "energy_meter.update")), 2)
        self.ok(self.req("platform-admin", "PATCH", path, json={"items": [{"device_id": a, "max_kw": 5}, {"device_id": b, "max_kw": 6}]}))
        self.assertEqual(len(self.audits(st, "energy_meter.update")), 2)                 # 全没变：不记
        self.ok(self.req("platform-admin", "PATCH", path, json={"items": [{"device_id": a, "max_kw": 5}, {"device_id": b, "max_kw": 7}]}))
        rows = self.audits(st, "energy_meter.update")
        self.assertEqual(len(rows), 3)                                                   # 只记 b
        t, d, _ = rows[-1]
        self.assertEqual((t, d["before"]["max_kw"], d["after"]["max_kw"], d["batch"]), (str(b), 6.0, 7.0, True))
        self.assertEqual(set(d["before"]), set(d["after"]))
        self.assertNotIn("device_id", d["after"])

    def test_configured_when_set_plain(self):
        """没有配置行的表，明确设成「分表、未归类」（is_total: false 或 category_code: null）→ 建配置行，configured = true，记审计；
        只改区域 / 计量对象不建配置行（configured 仍 false）。"""
        st = self.station()
        m, m2, m3, comp = self.dev(st, "zz-m"), self.dev(st, "zz-m2"), self.dev(st, "zz-m3"), self.dev(st, "zz-c", "compressor")
        got = self.ok(self.mpatch(st, m, is_total=False))
        self.assertEqual((got["configured"], got["is_total"], got["category_code"]), (True, False, None))
        self.assertTrue(self.ok(self.mpatch(st, m2, category_code=None))["configured"])
        self.assertFalse(self.ok(self.mpatch(st, m3, measures_device_id=comp))["configured"])
        logs = {t: d for t, d, _ in self.audits(st, "energy_meter.update")}
        self.assertTrue(logs[str(m)]["configured"])
        self.assertNotIn("configured", logs[str(m3)])
        n = len(logs)
        self.ok(self.mpatch(st, m, is_total=False))                                      # 已有配置行、没变化：不记
        self.assertEqual(len(self.audits(st, "energy_meter.update")), n)

    def test_meter_total_concurrent(self):
        """同站两块表同时设总表：第二个在站锁上等，第一个提交后才看。都不带确认 → 第二个 409 multi_total_confirm，同站只有一块总表；
        都带确认 → 两块都成（多路进线）。"""
        for confirm, want, n in ((False, (409, "multi_total_confirm"), 1), (True, (200, None), 2)):
            with self.subTest(confirm=confirm):
                st = self.station()
                m1, m2 = self.dev(st, "zz-t1"), self.dev(st, "zz-t2")
                c1 = self.pool.getconn()
                out = {}

                def second():
                    r = self.mpatch(st, m2, is_total=True, confirm_multi_total=confirm)
                    out["r"] = (r.status_code, r.json().get("code") if r.status_code >= 400 else None)
                try:
                    with c1.transaction():
                        diag_task.lock_alarm_eval(c1, st)
                        W._apply_meter(c1, FAKE_REQ, st, m1, W.EnergyMeterSet(is_total=True), False, confirm)
                        t = threading.Thread(target=second)
                        t.start()
                        t.join(1.0)
                        self.assertTrue(t.is_alive())                                    # 在站锁上等着
                    t.join(10)
                finally:
                    self.pool.putconn(c1)
                self.assertEqual(out, {"r": want})
                self.assertEqual(self.q("SELECT count(*) FROM energy_meter WHERE station_id = %s AND is_total", st), (n,))

    def test_multi_total_confirm(self):
        """已有在用总表时：detail 列出全部现有总表（位号排序，顿号连）、total_meters 同；带确认放行，审计记改前改后和当时已有的总表；
        已移出的总表不算；本来就是总表的再写一次不用确认；批量同规则（整批带确认），报错写明是哪块表、带 total_meters。"""
        st = self.station()
        t2, t1, m, n = self.dev(st, "zz-t2"), self.dev(st, "zz-t1"), self.dev(st, "zz-m"), self.dev(st, "zz-n")
        old = self.dev(st, "zz-old", status="retired")
        self.ok(self.mpatch(st, old, is_total=True))                                     # 已移出的表：不算在用总表，也不用确认
        self.ok(self.mpatch(st, t2, is_total=True))                                      # 第一块不用确认
        self.ok(self.mpatch(st, t1, is_total=True, confirm_multi_total=True))
        self.ok(self.mpatch(st, t1, is_total=True, max_kw=9))                            # 已经是总表：不再确认
        r = self.mpatch(st, m, is_total=True)
        self.assertEqual((r.status_code, r.json()), (409, {"detail": "本项目已有总表 zz-t1、zz-t2，多路进线请确认后再设",
                                                           "code": "multi_total_confirm", "total_meters": ["zz-t1", "zz-t2"]}))
        got = self.ok(self.mpatch(st, m, is_total=True, confirm_multi_total=True))
        self.assertTrue(got["is_total"])
        _, d, _ = self.audits(st, "energy_meter.update")[-1]
        self.assertEqual((d["code"], d["before"]["is_total"], d["after"]["is_total"], d["multi_total"]), ("zz-m", False, True, ["zz-t1", "zz-t2"]))
        _, d, _ = self.audits(st, "energy_meter.update")[0]
        self.assertNotIn("multi_total", d)                                                # 没有现有总表时不记
        path = f"/api/admin/projects/{st}/energy-meters"
        r = self.req("platform-admin", "PATCH", path, json={"items": [{"device_id": n, "is_total": True}]})
        self.assertEqual((r.status_code, r.json()["code"], r.json()["total_meters"]), (409, "multi_total_confirm", ["zz-m", "zz-t1", "zz-t2"]))
        self.assertTrue(r.json()["detail"].startswith("电表 zz-n：本项目已有总表 zz-m、zz-t1、zz-t2，多路进线请确认后再设"), r.text)
        r = self.req("platform-admin", "PATCH", path, json={"items": [{"device_id": n, "is_total": True, "confirm_multi_total": True}]})
        self.assertEqual(r.status_code, 422, r.text)                                     # 确认放在整批上，不放在每块表上
        self.ok(self.req("platform-admin", "PATCH", path, json={"items": [{"device_id": n, "is_total": True}], "confirm_multi_total": True}))
        _, d, _ = self.audits(st, "energy_meter.update")[-1]
        self.assertEqual((d["code"], d["batch"], d["multi_total"]), ("zz-n", True, ["zz-m", "zz-t1", "zz-t2"]))
        self.assertEqual(self.q("SELECT count(*) FROM energy_meter WHERE station_id = %s AND is_total", st), (5,))

    def test_meter_area_vs_area_delete(self):
        """电表改到区域 A（未提交）时删 A：删区域在区域锁上排队，提交后按「挂着设备」409，设备的区域不被悄悄清空。"""
        st = self.station()
        m, a = self.dev(st, "zz-m"), self.area(st, "A")
        c1 = self.pool.getconn()
        out = {}
        try:
            with c1.transaction():
                W._apply_meter(c1, FAKE_REQ, st, m, W.EnergyMeterSet(area_id=a), False)
                t = threading.Thread(target=lambda: out.update(r=self.req("platform-admin", "DELETE",
                                                                          f"/api/admin/projects/{st}/areas/{a}").status_code))
                t.start()
                t.join(1.0)
            t.join(10)
        finally:
            self.pool.putconn(c1)
        self.assertEqual(out, {"r": 409})
        self.assertEqual(self.cfg(m)[4], a)

    def test_subitem_name_clash_across_scopes(self):
        """唯一索引只管同一范围，跨范围的重名靠接口拦：项目细分改成平台预置的名字、新建 / 改名平台预置细分撞上某个项目自建的 → 409。"""
        st = self.station()
        own = self.own_sub(st, "hvac", "zz 自建冷机")
        r = self.req("platform-admin", "PATCH", f"/api/admin/projects/{st}/energy-subitems/{own}", json={"name": "主机"})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "already_exists"))
        r = self.req("platform-admin", "POST", "/api/admin/energy-categories/hvac/subitems", json={"name": "zz 自建冷机"})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "already_exists"))
        p = self.ok(self.req("platform-admin", "POST", "/api/admin/energy-categories/hvac/subitems", json={"name": "zz 预置甲"}), 201)
        r = self.req("platform-admin", "PATCH", f"/api/admin/energy-subitems/{p['id']}", json={"name": "zz 自建冷机"})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "already_exists"))
        self.assertEqual(self.q("SELECT name FROM energy_subitem WHERE id = %s", own), ("zz 自建冷机",))
        self.assertEqual(self.q("SELECT name FROM energy_subitem WHERE id = %s", p["id"]), ("zz 预置甲",))

    def test_preset_rename_vs_meter_pick_no_deadlock(self):
        """平台预置细分改名（先锁细分行、再锁大类行）和电表写选这个细分（外键检查先大类、后细分拿 KEY SHARE）同时进行：
        不死锁，两边都成功。大类行用 FOR UPDATE 会和 KEY SHARE 成环（第 2 轮评审复现过）。"""
        st = self.station()
        m = self.dev(st, "zz-m")
        s = self.q("INSERT INTO energy_subitem (category_code, name) VALUES ('hvac', 'zz 预置死锁') RETURNING id")[0]
        c1 = self.pool.getconn()
        out = {}
        try:
            with c1.transaction():
                old = W._sub(c1, s, None)
                t = threading.Thread(target=lambda: out.update(r=self.mpatch(st, m, category_code="hvac", subitem_id=s).status_code))
                t.start()
                t.join(1.0)
                self.assertTrue(t.is_alive(), "电表写应在细分行锁上等")
                W._sub_update(c1, FAKE_REQ, old, W.EnergySubitemPatch(name="zz 预置死锁改"))
            t.join(10)
        finally:
            self.pool.putconn(c1)
        self.assertEqual(out, {"r": 200})
        self.assertEqual(self.q("SELECT name FROM energy_subitem WHERE id = %s", s), ("zz 预置死锁改",))
        self.assertEqual(self.cfg(m)[1:3], ("hvac", s))

    def test_preset_rename_waits_for_project_create(self):
        """平台预置改名查重名前锁大类行：项目里正在新建同名细分（未提交，持大类行 FOR SHARE）时，改名在锁上等，
        对方提交后看到它，按重名 409。不锁大类行的话两边都成功，同一项目的下拉里出现两个同名细分。"""
        st = self.station()
        p = self.q("INSERT INTO energy_subitem (category_code, name) VALUES ('hvac', 'zz 预置乙') RETURNING id")[0]
        c1 = self.pool.getconn()
        out = {}
        try:
            with c1.transaction():
                W._sub_create(c1, FAKE_REQ, "hvac", st, "zz 撞名", None)
                t = threading.Thread(target=lambda: out.update(r=self.req("platform-admin", "PATCH", f"/api/admin/energy-subitems/{p}",
                                                                          json={"name": "zz 撞名"}).status_code))
                t.start()
                t.join(1.0)
            t.join(10)
        finally:
            self.pool.putconn(c1)
        self.assertEqual(out, {"r": 409})
        self.assertEqual(self.q("SELECT name FROM energy_subitem WHERE id = %s", p), ("zz 预置乙",))

    def test_preset_create_waits_for_project_create(self):
        """#108 遗留（P1-14 补）：新建平台预置细分查重名前锁大类行（FOR NO KEY UPDATE）。项目里正在新建同名细分（未提交，
        持大类行 FOR SHARE）时，新建平台预置在锁上等，对方提交后看到它，按重名 409；不锁的话两边都成功，那个项目的下拉里出现两个同名细分。"""
        st = self.station()
        c1 = self.pool.getconn()
        out = {}
        try:
            with c1.transaction():
                W._sub_create(c1, FAKE_REQ, "hvac", st, "zz 并发预置", None)
                t = threading.Thread(target=lambda: out.update(r=self.req("platform-admin", "POST", "/api/admin/energy-categories/hvac/subitems",
                                                                          json={"name": "zz 并发预置"}).status_code))
                t.start()
                t.join(1.0)
                self.assertTrue(t.is_alive(), "新建平台预置细分应在大类行锁上等")
            t.join(10)
        finally:
            self.pool.putconn(c1)
        self.assertEqual(out, {"r": 409})
        self.assertEqual(self.q("SELECT count(*) FROM energy_subitem WHERE category_code = 'hvac' AND name = 'zz 并发预置'"), (1,))
        self.assertEqual(self.q("SELECT station_id FROM energy_subitem WHERE category_code = 'hvac' AND name = 'zz 并发预置'"), (st,))

    def test_batch_is_atomic(self):
        """批量一个事务：中间一块不通过，前面改过的也回滚，报错写明是哪块表；一批里设两块总表不带确认也 409。全部通过时返回整个项目。"""
        st = self.station()
        a, b, c = self.dev(st, "zz-a"), self.dev(st, "zz-b"), self.dev(st, "zz-c")
        path = f"/api/admin/projects/{st}/energy-meters"
        cases = [([{"device_id": a, "category_code": "hvac"}, {"device_id": b, "category_code": "nope"}], 422, "zz-b"),
                 ([{"device_id": a, "is_total": True}, {"device_id": b, "is_total": True}], 409, "zz-b"),
                 ([{"device_id": a, "max_kw": 3}, {"device_id": c, "parent_meter_id": a}], 400, None),
                 ([{"device_id": a, "max_kw": 3}, {"device_id": a, "max_kw": 4}], 422, "重复")]
        for items, status, text in cases:
            with self.subTest(items=items):
                r = self.req("platform-admin", "PATCH", path, json={"items": items})
                self.assertEqual(r.status_code, status, r.text)
                if text:
                    self.assertIn(text, r.json()["detail"])
        self.assertEqual([self.cfg(x)[:4] for x in (a, b, c)], [(None,) * 4] * 3)
        self.assertEqual(self.audits(st, "energy_meter.update"), [])
        got = self.ok(self.req("platform-admin", "PATCH", path, json={"items": [{"device_id": a, "is_total": True},
                                                                               {"device_id": b, "category_code": "power",
                                                                                "subitem_id": self.preset("power", "空压")}]}))
        self.assertEqual([(i["code"], i["is_total"], i["category_code"]) for i in got["items"]],
                         [("zz-a", True, None), ("zz-b", False, "power"), ("zz-c", False, None)])
        self.assertTrue(all(d["batch"] for _, d, _ in self.audits(st, "energy_meter.update")))

    # ---------- 区域 ----------
    def test_area_crud(self):
        """新建 / 改 / 删；上级同项目、不成环；有下级或有设备挂着删不了（409）；审计。"""
        st, other = self.station(), self.station()
        base = f"/api/admin/projects/{st}/areas"
        b1 = self.ok(self.req("platform-admin", "POST", base, json={"name": " 1 号楼 ", "kind": "building"}), 201)
        f1 = self.ok(self.req("platform-admin", "POST", base, json={"name": "1 层", "kind": "floor", "parent_id": b1["id"]}), 201)
        self.assertEqual((b1["name"], f1["parent_id"]), ("1 号楼", b1["id"]))
        bo = self.area(other, "别家楼")
        for body in ({"name": "x", "parent_id": bo}, {"name": "x", "kind": "castle"}, {"name": ""}):
            self.assertEqual(self.req("platform-admin", "POST", base, json=body).status_code, 422, body)
        for body in ({"parent_id": f1["id"]}, {"parent_id": b1["id"]}, {"parent_id": bo}, {"name": None}):
            r = self.req("platform-admin", "PATCH", f"{base}/{b1['id']}", json=body)
            self.assertEqual(r.status_code, 422, (body, r.text))
        self.assertEqual(self.req("platform-admin", "PATCH", f"/api/admin/projects/{other}/areas/{b1['id']}", json={"name": "y"}).status_code, 404)
        got = self.ok(self.req("platform-admin", "PATCH", f"{base}/{f1['id']}", json={"parent_id": None, "name": "一层"}))
        self.assertEqual((got["parent_id"], got["name"]), (None, "一层"))
        self.ok(self.req("platform-admin", "PATCH", f"{base}/{f1['id']}", json={"parent_id": b1["id"]}))
        m = self.dev(st, "zz-m", status="retired")
        self.ok(self.mpatch(st, m, area_id=f1["id"]))
        r = self.req("platform-admin", "DELETE", f"{base}/{b1['id']}")
        self.assertEqual((r.status_code, r.json()["code"]), (409, "in_use"))
        self.assertIn("下级", r.json()["detail"])
        r = self.req("platform-admin", "DELETE", f"{base}/{f1['id']}")
        self.assertEqual((r.status_code, r.json()["code"]), (409, "in_use"))
        self.assertIn("zz-m", r.json()["detail"])                                               # 已移出的设备也算
        self.ok(self.mpatch(st, m, area_id=None))
        self.ok(self.req("platform-admin", "DELETE", f"{base}/{f1['id']}"))
        self.ok(self.req("platform-admin", "DELETE", f"{base}/{b1['id']}"))
        self.assertIsNone(self.q("SELECT 1 FROM station_area WHERE station_id = %s", st))
        acts = [r[0] for r in self.su.execute("SELECT action FROM audit_log WHERE station_id = %s AND action LIKE 'energy_area.%%' ORDER BY id",
                                              (st,)).fetchall()]
        self.assertEqual(acts, ["energy_area.create"] * 2 + ["energy_area.update"] * 2 + ["energy_area.delete"] * 2)
        upd = self.audits(st, "energy_area.update")[0][1]
        self.assertEqual((upd["before"]["parent_id"], upd["after"]["parent_id"]), (b1["id"], None))

    def test_area_concurrent_mutual_parent(self):
        """两个事务同时互设上级（A 的上级 = B、B 的上级 = A）只成一个：第一个没提交时第二个在区域锁上等，
        等到后看到的是新树，按成环拒绝。不加锁时两个都通过（触发器看不到对方没提交的行）。"""
        st = self.station()
        a, b = self.area(st, "A"), self.area(st, "B")
        c1, c2 = self.pool.getconn(), self.pool.getconn()
        res = {}
        try:
            with c1.transaction():
                W.area_update(c1, FAKE_REQ, st, a, W.EnergyAreaPatch(parent_id=b))

                def second():
                    try:
                        with c2.transaction():
                            W.area_update(c2, FAKE_REQ, st, b, W.EnergyAreaPatch(parent_id=a))
                        res["second"] = "ok"
                    except ApiError as e:
                        res["second"] = e.status_code
                t = threading.Thread(target=second)
                t.start()
                t.join(1.0)
                self.assertTrue(t.is_alive(), "第二个事务应该在区域锁上等")
            t.join(10)
        finally:
            self.pool.putconn(c1)
            self.pool.putconn(c2)
        self.assertEqual(res, {"second": 422})
        self.assertEqual(self.su.execute("SELECT id, parent_id FROM station_area WHERE station_id = %s ORDER BY id", (st,)).fetchall(),
                         [(a, b), (b, None)])

    def test_area_concurrent_requests(self):
        """走接口：两个请求同时互设上级，只有一个 200，另一个 422；库里没有环。"""
        st = self.station()
        a, b = self.area(st, "A"), self.area(st, "B")
        out = []
        gate = self.psycopg.connect(DSN, autocommit=True)
        try:
            with gate.transaction():
                gate.execute("SELECT pg_advisory_xact_lock(%s, %s::int)", (W.AREA_LOCK, st))   # 先挡住两个请求，放开后同时争锁
                ts = [threading.Thread(target=lambda x=x, y=y: out.append(self.req(
                    "platform-admin", "PATCH", f"/api/admin/projects/{st}/areas/{x}", json={"parent_id": y}).status_code)) for x, y in ((a, b), (b, a))]
                for t in ts:
                    t.start()
                for t in ts:
                    t.join(0.5)
            for t in ts:
                t.join(10)
        finally:
            gate.close()
        self.assertEqual(sorted(out), [200, 422])
        parents = dict(self.su.execute("SELECT id, parent_id FROM station_area WHERE station_id = %s", (st,)).fetchall())
        self.assertIn(None, parents.values())

    # ---------- 细分和大类 ----------
    def test_subitems_and_categories(self):
        """项目自建细分增删改（重名 409、被电表用着删不了 409）；平台预置细分只给平台管理员增改；大类改名 / 停用（字典里代理商看不到停用的）。"""
        st = self.station()
        base = f"/api/admin/projects/{st}/energy-subitems"
        s = self.ok(self.req("agent_demo", "POST", base, json={"category_code": "production", "name": "zz 注塑", "std_code": ""}), 201)
        self.assertEqual((s["station_id"], s["std_code"]), (st, None))
        for body, status in (({"category_code": "production", "name": "zz 注塑"}, 409), ({"category_code": "hvac", "name": "主机"}, 409),
                             ({"category_code": "nope", "name": "x"}, 422)):
            r = self.req("agent_demo", "POST", base, json=body)
            self.assertEqual(r.status_code, status, (body, r.text))
        got = self.ok(self.req("agent_demo", "PATCH", f"{base}/{s['id']}", json={"name": "zz 注塑机", "std_code": "P1"}))
        self.assertEqual((got["name"], got["std_code"]), ("zz 注塑机", "P1"))
        self.assertEqual(self.ok(self.req("agent_demo", "GET", base))["items"], [got])
        m = self.dev(st, "zz-m")
        self.ok(self.mpatch(st, m, category_code="production", subitem_id=s["id"]))
        r = self.req("agent_demo", "DELETE", f"{base}/{s['id']}")
        self.assertEqual((r.status_code, r.json()["code"]), (409, "in_use"))
        self.assertIn("zz-m", r.json()["detail"])
        self.ok(self.mpatch(st, m, subitem_id=None))
        self.ok(self.req("agent_demo", "DELETE", f"{base}/{s['id']}"))
        self.assertEqual([a for a, in self.su.execute("SELECT action FROM audit_log WHERE station_id = %s AND action LIKE 'energy_subitem.%%' "
                                                       "ORDER BY id", (st,)).fetchall()],
                         ["energy_subitem.create", "energy_subitem.update", "energy_subitem.delete"])
        # 平台预置细分
        p = self.ok(self.req("platform-admin", "POST", "/api/admin/energy-categories/lighting/subitems", json={"name": "zz 应急照明"}), 201)
        self.assertIsNone(p["station_id"])
        self.assertEqual(self.req("platform-admin", "POST", "/api/admin/energy-categories/lighting/subitems",
                                  json={"name": "zz 应急照明"}).status_code, 409)
        self.assertEqual(self.req("platform-admin", "POST", "/api/admin/energy-categories/nope/subitems", json={"name": "x"}).status_code, 404)
        self.assertEqual(self.ok(self.req("platform-admin", "PATCH", f"/api/admin/energy-subitems/{p['id']}", json={"name": "zz 应急"}))["name"],
                         "zz 应急")
        own = self.own_sub(st)
        self.assertEqual(self.req("platform-admin", "PATCH", f"/api/admin/energy-subitems/{own}", json={"name": "y"}).status_code, 404)
        self.ok(self.mpatch(st, m, category_code="lighting", subitem_id=p["id"]))               # 项目里能选平台预置的
        # 大类：改名、停用
        try:
            got = self.ok(self.req("platform-admin", "PATCH", "/api/admin/energy-categories/lighting",
                                   json={"name": "照明插座", "std_code": "01A00", "status": "disabled"}))
            self.assertEqual((got["name"], got["std_code"], got["status"], [x["name"] for x in got["subitems"]]),
                             ("照明插座", "01A00", "disabled", ["zz 应急"]))
            self.assertNotIn("lighting", [c["code"] for c in self.ok(self.req("agent_demo", "GET", "/api/admin/energy-categories"))["items"]])
            row = self.ok(self.req("agent_demo", "GET", f"/api/admin/projects/{st}/energy-meters"))["items"][0]
            self.assertEqual((row["category_code"], row["category_name"], row["category_status"], row["subitem_name"]),
                             ("lighting", "照明插座", "disabled", "zz 应急"))
            r = self.req("agent_demo", "POST", base, json={"category_code": "lighting", "name": "zz 灯"})
            self.assertEqual((r.status_code, r.json()["code"]), (422, "energy_invalid"))
            self.assertEqual(self.req("platform-admin", "PATCH", "/api/admin/energy-categories/lighting", json={"status": None}).status_code, 422)
            self.assertEqual(self.req("platform-admin", "PATCH", "/api/admin/energy-categories/nope", json={"sort": 1}).status_code, 404)
            log = self.su.execute("SELECT detail FROM audit_log WHERE action = 'energy_category.update' AND target_id = 'lighting' "
                                  "ORDER BY id DESC LIMIT 1").fetchone()[0]
            self.assertEqual((log["before"]["status"], log["after"]["status"], log["before"]["name"]), ("active", "disabled", "照明"))
        finally:
            self.su.execute("UPDATE energy_category SET name = '照明', std_code = NULL, status = 'active' WHERE code = 'lighting'")

    # ---------- 级联重跑 ----------
    def test_rerun_99zl_after_disable_and_cancel(self):
        """停用大类、取消总表、取消归类都是 UPDATE；之后 99zl 级联重跑，种子和回填不把它们改回去，四张表逐行不变。"""
        st = self.station()
        m = self.dev(st, "zz-m")
        self.su.execute("UPDATE device SET rated = '{\"role\": \"main\"}' WHERE id = %s", (m,))   # 99zl 回填会把它当总表
        self.ok(self.mpatch(st, m, is_total=True))
        chiller = self.q("SELECT d.id, d.station_id FROM device d JOIN station s ON s.id = d.station_id "
                         "WHERE s.code = 'st-chiller-01' AND d.code = 'meter-ch1'")
        before_ch = self.cfg(chiller[0])
        snap = lambda: [self.su.execute(sql).fetchall() for sql in (   # noqa: E731
            "SELECT code, name, std_code, sort, status FROM energy_category ORDER BY code",
            "SELECT id, category_code, station_id, name, std_code FROM energy_subitem ORDER BY id",
            "SELECT device_id, station_id, is_total, category_code, subitem_id, max_kw FROM energy_meter ORDER BY device_id",
            "SELECT id, station_id, parent_id, name, kind FROM station_area ORDER BY id")]
        try:
            self.ok(self.req("platform-admin", "PATCH", "/api/admin/energy-categories/hvac", json={"status": "disabled"}))
            self.ok(self.mpatch(st, m, is_total=False))
            self.ok(self.mpatch(chiller[1], chiller[0], category_code=None))
            before = snap()
            self.su.execute(INIT.joinpath("99zl-energy-category.sql").read_text(encoding="utf-8"))
            self.assertEqual(snap(), before)
            self.assertEqual(self.q("SELECT status FROM energy_category WHERE code = 'hvac'")[0], "disabled")
            self.assertEqual(self.q("SELECT is_total FROM energy_meter WHERE device_id = %s", m)[0], False)
            self.assertEqual(self.cfg(chiller[0])[1:3], (None, None))
        finally:
            self.su.execute("UPDATE energy_category SET status = 'active' WHERE code = 'hvac'")
            self.su.execute("UPDATE energy_meter SET category_code = %s, subitem_id = %s WHERE device_id = %s",
                            (before_ch[1], before_ch[2], chiller[0]))

    # ---------- 授权 ----------
    def test_db_grants(self):
        """newco_api：不能写 parent_meter_id、不能删 energy_meter、不能建 / 删大类、device 只多了 area_id 和 measures_device_id
        （99zm 这一步；之后 99zr（P2-01a）又给了 spec_id、rated）。
        反向 SQL 收回后写接口拿不到权限（在事务里做，最后回滚）。"""
        st = self.station()
        m, m2 = self.dev(st, "zz-m"), self.dev(st, "zz-m2")
        self.su.execute("INSERT INTO energy_meter (device_id, station_id) VALUES (%s, %s), (%s, %s)", (m, st, m2, st))
        E = self.psycopg.errors
        denied = [("UPDATE energy_meter SET parent_meter_id = %s WHERE device_id = %s", (m2, m)),
                  ("INSERT INTO energy_meter (device_id, station_id, parent_meter_id) VALUES (%s, %s, NULL)", (m, st)),
                  ("DELETE FROM energy_meter WHERE device_id = %s", (m,)),
                  ("DELETE FROM energy_category WHERE code = %s", ("zz",)),
                  ("INSERT INTO energy_category (code, name) VALUES ('zz', 'zz')", ()),
                  ("UPDATE device SET code = code WHERE id = %s", (m,)),   # 原来测 rated：99zr（P2-01a）按规划给了 UPDATE (rated)
                  ("UPDATE device SET station_id = station_id WHERE id = %s", (m,))]
        with self.pool.connection() as c:
            for sql, args in denied:
                with self.subTest(sql=sql), self.assertRaises(E.InsufficientPrivilege):
                    c.execute(sql, args)
            c.execute("UPDATE device SET area_id = NULL, measures_device_id = NULL WHERE id = %s", (m,))
        with self.su.transaction(force_rollback=True):
            self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL, "
                            "applied_at timestamptz NOT NULL DEFAULT now(), run_count integer NOT NULL DEFAULT 1)")
            self.su.execute("INSERT INTO schema_migrations (filename, sha256) VALUES ('99zm-energy-config-write.sql', 'x') ON CONFLICT DO NOTHING")
            self.su.execute(_strip_tx(rollback_sql()))
            self.assertIsNone(self.q("SELECT 1 FROM schema_migrations WHERE filename = '99zm-energy-config-write.sql'"))
            self.su.execute("SET LOCAL ROLE newco_api")
            for sql in ("UPDATE energy_meter SET max_kw = 1 WHERE device_id = %s", "UPDATE device SET area_id = NULL WHERE id = %s"):
                with self.assertRaises(E.InsufficientPrivilege), self.su.transaction():
                    self.su.execute(sql, (m,))
            self.su.execute("SELECT 1 FROM energy_meter LIMIT 1")              # 13a 的读权限还在
            self.su.execute("RESET ROLE")
            self.su.execute(_strip_tx(MIGRATION.read_text(encoding="utf-8")))   # 再正迁回来（幂等）
            self.su.execute(_strip_tx(MIGRATION.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
