"""孪生图管理接口（newco/api_admin_twin.py，组态孪生图 PR-4）数据库集成测试：以 newco_api 库账号经真实中间件跑。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_admin_twin_db

没设 TEST_DB_DSN 时跳过（CI 的 python-tests 有临时库）。测试数据一律 zz-twin-p4 前缀，clean() 收拾。
两个站：A（示例服务商名下，3 台空压机 + 计量 c1 的电表）、B（别的服务商名下，1 块电表）。6 个种子账号：平台管理员、
服务商管理员 agent_demo（管 A 不管 B）、租户管理员 demo-admin（演示账号，只读名单）、lab / demo-operator / viewer（另授 A 的
管理员 / 运维员 / 巡查员）。钉住：6 角色 × 13 个接口的权限矩阵（含编辑器 F0 的模板和测点清单）；服务商碰别家项目 404；只读账号写 403；draft_rev 冲突 409；
发布 422 带逐项清单；发布 / 回滚 / 撤回后看板布局立即是新内容；rollback_of；每个写接口一行审计；512 KB 上限 413；导入坏 JSON 422。
"""
import json
import os
import threading
import time
import unittest
from unittest import mock

DSN = os.environ.get("TEST_DB_DSN")
SEED = "st-demo-01"
ST_A, ST_B = "zz-twin-p4a", "zz-twin-p4b"
OV = "newco.twin.overlay/1"
B_NAME = "乙站专用表zz"   # B 站电表的名称：只读角色在 A 站的任何响应里都不该看到它和 B 的设备编码
SIX = (("platform-admin", "platform_admin"), ("agent_demo", "agent_admin"), ("demo-admin", "tenant_admin"),
       ("lab", "site_manager"), ("demo-operator", "operator"), ("viewer", "viewer"))
WRITERS = ("platform-admin", "agent_demo")
ACTIONS = ("twin_layout.draft_save", "twin_layout.draft_discard", "twin_layout.import", "twin_layout.publish",
           "twin_layout.rollback", "twin_layout.withdraw")


def needs_write(method, path):
    """要写权限的：写接口、草稿原文、导出草稿 / 版本原文（只有导出自动底图 6 个角色都能调）、编辑器的模板和测点清单。"""
    return (method != "GET" or path.endswith("/draft") or path.endswith("/library")
            or ("/export" in path and "source=auto" not in path))


def ov(**kw):
    return {"schema": OV, **kw}


def rename(code, name):
    return ov(assets={"patch": {code: {"name": name}}})


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AdminTwinDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth, authz
        cls.psycopg, cls.api, cls.auth, cls.authz = psycopg, api, auth, authz
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.clean()
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        su = cls.su
        tenant, ou = su.execute("SELECT tenant_id, org_unit_id FROM station WHERE code = %s", (SEED,)).fetchone()
        cls.tenant = tenant
        cls.agent = su.execute("SELECT agent_id FROM user_scopes WHERE role = 'agent_admin' AND user_id = "
                               "(SELECT id FROM users WHERE login = 'agent_demo')").fetchone()[0]
        other = su.execute("SELECT id FROM agent WHERE id <> %s ORDER BY id LIMIT 1", (cls.agent,)).fetchone()[0]
        cls.sid = {}
        for code, ag in ((ST_A, cls.agent), (ST_B, other)):
            cls.sid[code] = su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, %s, %s) "
                                       "RETURNING id", (tenant, ou, code, "测试站·" + code, ag)).fetchone()[0]
        a, b = cls.sid[ST_A], cls.sid[ST_B]
        cls.dev = {}
        for d in ("c1", "c2", "c3"):
            cls.dev[d] = su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, device_type, rated) "
                                    "VALUES (%s, %s, %s, %s, 'compressor', 'compressor', '{\"rated_kw\": 11}') RETURNING id",
                                    (tenant, a, f"{ST_A}-{d}", f"{d} 号机")).fetchone()[0]
        for sid, code, meas, name in ((a, f"{ST_A}-m1", cls.dev["c1"], "电表"), (b, f"{ST_B}-m1", None, B_NAME)):
            m = su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, device_type, measures_device_id) "
                           "VALUES (%s, %s, %s, %s, 'meter', 'power_meter', %s) RETURNING id", (tenant, sid, code, name, meas)).fetchone()[0]
            su.execute("INSERT INTO point (tenant_id, device_id, key, status, expected_interval_s) VALUES (%s, %s, 'p_total', 'active', 5)",
                       (tenant, m))
        for login, role in (("lab", "site_manager"), ("demo-operator", "operator"), ("viewer", "viewer")):
            su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) SELECT id, %s, %s, %s FROM users WHERE login = %s",
                       (tenant, role, a, login))
        cls.tokens = {}
        for login, _ in SIX:
            t = auth.new_token()
            su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                       "FROM users WHERE login = %s", (auth.token_hash(t), login))
            cls.tokens[login] = t

    @classmethod
    def wipe(cls):
        st = "(SELECT id FROM station WHERE code = ANY(%s))"
        with cls.su.transaction():
            cls.su.execute("SET LOCAL session_replication_role = replica")   # 版本行不可变：只在测试里绕过触发器
            cls.su.execute(f"DELETE FROM twin_layout WHERE station_id IN {st}", ([ST_A, ST_B],))
            cls.su.execute(f"DELETE FROM twin_layout_version WHERE station_id IN {st}", ([ST_A, ST_B],))
            cls.su.execute(f"DELETE FROM audit_log WHERE station_id IN {st}", ([ST_A, ST_B],))

    @classmethod
    def clean(cls):
        codes = [ST_A, ST_B]
        st = "(SELECT id FROM station WHERE code = ANY(%s))"
        cls.wipe()
        cls.su.execute(f"DELETE FROM user_scopes WHERE station_id IN {st}", (codes,))
        cls.su.execute(f"DELETE FROM point WHERE device_id IN (SELECT id FROM device WHERE station_id IN {st})", (codes,))
        cls.su.execute(f"UPDATE device SET measures_device_id = NULL WHERE station_id IN {st}", (codes,))
        cls.su.execute(f"DELETE FROM device WHERE station_id IN {st}", (codes,))
        cls.su.execute("DELETE FROM station WHERE code = ANY(%s)", (codes,))

    @classmethod
    def tearDownClass(cls):
        try:
            cls.clean()
            cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
        finally:
            cls.api.pool = cls._orig_pool
            cls.pool.close()
            cls.su.close()

    def setUp(self):
        self.wipe()
        with self.api._cache_lock:
            self.api._cache.clear()

    # ---------- 小工具 ----------
    def req(self, who, method, path, **kw):
        self.client.cookies.clear()
        return self.client.request(method, path, cookies={self.auth.COOKIE: self.tokens[who]}, **kw)

    def url(self, tail="", st=ST_A):
        return f"/api/admin/projects/{self.sid[st]}/twin{tail}"

    def ok(self, r, code=200):
        self.assertEqual(r.status_code, code, r.text)
        return r.json()

    def rev(self, st=ST_A):
        return self.ok(self.req("platform-admin", "GET", self.url("/draft", st)))["draft_rev"]

    def save(self, content, who="platform-admin", mode="overlay", st=ST_A):
        return self.ok(self.req(who, "PUT", self.url("/draft", st), json={"draft_rev": self.rev(st), "mode": mode, "content": content}))

    def publish(self, content, who="platform-admin", note="", mode="overlay"):
        self.save(content, who, mode)
        return self.ok(self.req(who, "POST", self.url("/publish"), json={"draft_rev": self.rev(), "note": note}), 201)

    def board(self, code=f"{ST_A}-c1"):
        lay = self.ok(self.req("platform-admin", "GET", f"/api/stations/{self.sid[ST_A]}/twin/layout"))
        return lay, next((d for d in lay["devices"] if d.get("device") == code), None)

    def audits(self, action):
        return self.su.execute("SELECT actor_login, detail FROM audit_log WHERE station_id = %s AND action = %s ORDER BY id",
                               (self.sid[ST_A], action)).fetchall()

    def calls(self, st=ST_A, rev=0):
        """13 个接口（导出按三种原文 + 自动底图分开），请求体都合法（权限判断在请求体校验之后）。"""
        u = lambda t="": self.url(t, st)   # noqa: E731
        return [("GET", u(), None), ("GET", u("/preview?source=auto"), None), ("GET", u("/versions"), None),
                ("GET", u("/export?source=auto"), None), ("GET", u("/library"), None),
                ("GET", u("/draft"), None), ("GET", u("/export?source=draft"), None), ("GET", u("/export?source=published"), None),
                ("GET", u("/export?seq=1"), None),
                ("PUT", u("/draft"), {"draft_rev": rev, "mode": "overlay", "content": ov()}),
                ("DELETE", u(f"/draft?draft_rev={rev}"), None),
                ("POST", u("/import"), {"draft_rev": rev, "content": ov(), "check_only": True}),
                ("POST", u("/convert"), {"draft_rev": rev}), ("GET", u("/export?source=base"), None),
                ("GET", u("/preview?source=base"), None),
                ("POST", u("/publish"), {"draft_rev": rev}),
                ("POST", u("/rollback"), {"seq": 1, "confirm": st}),
                ("POST", u("/withdraw"), {"confirm": st})]

    def writer_only(self, calls):
        return [c for c in calls if needs_write(*c[:2])]

    # ---------- 权限 ----------
    def test_matrix_six_roles(self):
        """6 角色 × 13 个接口（A 站）：状态 / 预览 / 版本 / 导出自动底图 6 个角色都 200；草稿原文、导出草稿 / 版本原文（Codex 第 1 轮必须修 1）、
        编辑器的模板和测点清单（F0）和写接口只有平台 / 服务商过了权限（后面按业务状态 2xx / 404 / 409），其余 403。"""
        for login, role in SIX:
            for method, path, body in self.calls():
                with self.subTest(role=role, method=method, path=path):
                    r = self.req(login, method, path, json=body)
                    if not needs_write(method, path):
                        self.assertEqual(r.status_code, 200, r.text)
                    elif login in WRITERS:
                        self.assertNotIn(r.status_code, (401, 403, 422), r.text)
                    else:
                        self.assertEqual(r.status_code, 403, r.text)
                        self.assertEqual(r.json()["code"], "readonly_account" if login == "demo-admin" and method != "GET" else "forbidden")
        self.assertEqual(self.su.execute("SELECT count(*) FROM twin_layout_version WHERE station_id = %s", (self.sid[ST_A],)).fetchone()[0], 0)

    def test_tenant_admin_not_readonly_still_cannot_write(self):
        """去掉只读名单后租户管理员仍写不了（拦它的是能力表，不只是演示账号名单）；状态里 can_edit 为假。"""
        with mock.patch.object(self.authz, "READONLY_LOGINS", frozenset()):
            for method, path, body in self.writer_only(self.calls()):
                with self.subTest(path=path, method=method):
                    r = self.req("demo-admin", method, path, json=body)
                    self.assertEqual((r.status_code, r.json()["code"]), (403, "forbidden"), r.text)
            self.assertFalse(self.ok(self.req("demo-admin", "GET", self.url()))["can_edit"])

    def test_readonly_list_blocks_agent_writes(self):
        """只读名单里的账号（演示账号）：能力表里的 rw 降成 ro，写一律 403，读照常、can_edit 为假。"""
        with mock.patch.object(self.authz, "READONLY_LOGINS", frozenset({"agent_demo"})):
            for method, path, body in self.calls():
                with self.subTest(path=path, method=method):
                    r = self.req("agent_demo", method, path, json=body)
                    self.assertEqual(r.status_code, 403 if needs_write(method, path) else 200, r.text)
            self.assertFalse(self.ok(self.req("agent_demo", "GET", self.url()))["can_edit"])
        self.assertTrue(self.ok(self.req("agent_demo", "GET", self.url()))["can_edit"])

    def test_other_projects_out_of_scope(self):
        """服务商碰别家服务商的项目、管理员碰没授权的项目：读写一律 404（同 api_admin_devcfg）；平台管理员照常。不存在的项目 404。"""
        for login in ("agent_demo", "lab"):
            for method, path, body in self.calls(ST_B):
                with self.subTest(who=login, method=method, path=path):
                    r = self.req(login, method, path, json=body)
                    self.assertEqual(r.status_code, 403 if login == "lab" and needs_write(method, path) else 404, r.text)
        self.assertEqual(self.req("platform-admin", "GET", self.url(st=ST_B)).status_code, 200)
        self.assertEqual(self.req("platform-admin", "GET", "/api/admin/projects/999999999/twin").status_code, 404)
        self.assertEqual(self.su.execute("SELECT count(*) FROM twin_layout WHERE station_id = %s", (self.sid[ST_B],)).fetchone()[0], 0)

    def test_library_templates_and_own_points_only(self):
        """编辑器 F0：模板清单带接口 / 标准测点 / 必绑 / 压力带；测点只列本站在用设备的（带中文名、量的是哪台、最新值），
        已移出设备的、别的站的不出现；量的是别站设备的测点，measures 不带出别站编码。只读角色 403 由矩阵钉住。"""
        su, a, t = self.su, self.sid[ST_A], self.tenant
        b_m1 = su.execute("SELECT id FROM device WHERE code = %s", (f"{ST_B}-m1",)).fetchone()[0]
        gone = su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, status) VALUES (%s, %s, %s, '已移出的表', 'meter', 'retired') "
                          "RETURNING id", (t, a, f"{ST_A}-gone")).fetchone()[0]
        extra = [su.execute("INSERT INTO point (tenant_id, device_id, key, name, status, measures_device_id) VALUES (%s, %s, %s, %s, %s, %s) "
                            "RETURNING id", row).fetchone()[0]
                 for row in ((t, self.dev["c2"], "p_outlet", "", "pending", None), (t, self.dev["c3"], "temp_c", "排气温度", "active", b_m1),
                             (t, gone, "p_total", "", "active", None),
                             # 测点量别站设备、所在设备（m1）量本站 c1：measures 仍是 null，不退回设备级的
                             (t, su.execute("SELECT id FROM device WHERE code = %s", (f"{ST_A}-m1",)).fetchone()[0], "e_total", "", "active", b_m1))]
        m1_pt = su.execute("SELECT p.id FROM point p JOIN device d ON d.id = p.device_id WHERE d.code = %s", (f"{ST_A}-m1",)).fetchone()[0]
        su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) VALUES "
                   "(now() - interval '2 hours', %s, %s, 1.0, 'GOOD', 'GOOD'), (now() - interval '3 seconds', %s, %s, 42.5, 'GOOD', 'GOOD'), "
                   "(now() - interval '10 minutes', %s, %s, 88.0, 'GOOD', 'GOOD')",
                   (t, m1_pt, t, m1_pt, t, extra[1]))   # c3:temp_c 只有 10 分钟前的一条：超出 max(5 分钟, 3 × 1 s)，算没有

        def undo():
            su.execute("DELETE FROM telemetry WHERE point_id = ANY(%s)", ([m1_pt, *extra],))
            su.execute("DELETE FROM point WHERE id = ANY(%s)", (extra,))
            su.execute("DELETE FROM device WHERE id = %s", (gone,))
        self.addCleanup(undo)
        for who in WRITERS:
            r = self.req(who, "GET", self.url("/library"))
            body = self.ok(r)
            tpl = {x["name"]: x for x in body["templates"]}
            self.assertEqual(tpl["header.air"]["ports"], ["a", "b", "b2", "b3", "b4"])
            self.assertEqual([(p["key"], p["required"]) for p in tpl["filter.line"]["points"]], [("dp", True)])
            self.assertEqual([(p["key"], p["label"], p["required"]) for p in tpl["zone.workshop"]["points"]], [("flow", "用气流量", False)])
            self.assertEqual((tpl["tank.vertical"]["band"], tpl["header.air"]["band"]), (True, False))
            self.assertTrue(tpl["generic.card"]["extra_points"])
            pts = {p["ref"]: p for p in body["points"]}
            self.assertEqual(sorted(pts), [f"{ST_A}-c2:p_outlet", f"{ST_A}-c3:temp_c", f"{ST_A}-m1:e_total", f"{ST_A}-m1:p_total"])
            self.assertIsNone(pts[f"{ST_A}-m1:e_total"]["measures"])
            m1 = pts[f"{ST_A}-m1:p_total"]
            self.assertEqual({k: m1[k] for k in ("device", "device_name", "key", "name", "unit", "status", "measures", "value", "quality")},
                             {"device": f"{ST_A}-m1", "device_name": "电表", "key": "p_total", "name": "总有功功率", "unit": "kW", "status": "active",
                              "measures": f"{ST_A}-c1", "value": 42.5, "quality": "GOOD"})   # 名称 / 单位空 → 标准字典的；取最近的一条
            self.assertLess(m1["age_s"], 60)
            pend = pts[f"{ST_A}-c2:p_outlet"]
            self.assertEqual((pend["status"], pend["value"], pend["age_s"], pend["name"]), ("pending", None, None, "出口压力"))
            c3 = pts[f"{ST_A}-c3:temp_c"]
            self.assertEqual((c3["name"], c3["measures"], c3["value"], c3["quality"], c3["age_s"]), ("排气温度", None, None, None, None))
            for x in (f"{ST_B}-m1", B_NAME, f"{ST_A}-gone", "已移出的表"):
                self.assertNotIn(x, r.text, who)
        # B 站（别的服务商）：平台管理员拿到的只有 B 的测点
        b = self.ok(self.req("platform-admin", "GET", self.url("/library", ST_B)))
        self.assertEqual([p["ref"] for p in b["points"]], [f"{ST_B}-m1:p_total"])
        self.assertEqual(self.su.execute("SELECT count(*) FROM audit_log WHERE station_id = %s", (a,)).fetchone()[0], 0)   # 读接口不记审计

    def test_mixed_role_agent_only_writes_own_agent_projects(self):
        """混合角色（库里的授权约束现在造不出来，这里直接构造 Principal）：甲站服务商管理员、乙站只是巡查员 → 乙站能读不能写（404），
        can_edit 为假（同 api_admin_devcfg._visible，Codex P1）。"""
        uid = self.su.execute("SELECT id FROM users WHERE login = 'agent_demo'").fetchone()[0]
        user = {"id": uid, "login": "agent_demo", "display_name": "示例服务商管理员", "tenant_id": None}
        P = self.authz.from_rows(user, [("agent_admin", "服务商管理员", None, None, None, None, None, self.agent, "示例服务商", [self.sid[ST_A]]),
                                        ("viewer", "巡查员", self.tenant, "示例集团", None, ST_B, ST_B, None, None, [self.sid[ST_B]])])
        with mock.patch.object(self.authz, "principal", lambda c, request: P):
            self.assertFalse(self.ok(self.req("agent_demo", "GET", self.url(st=ST_B)))["can_edit"])
            for method, path, body in self.writer_only(self.calls(ST_B)):
                with self.subTest(method=method, path=path):
                    self.assertEqual(self.req("agent_demo", method, path, json=body).status_code, 404)
            self.assertTrue(self.ok(self.req("agent_demo", "GET", self.url()))["can_edit"])
            for st, want in ((ST_B, False), (ST_A, True)):   # 看板布局的 can_edit 同一口径（PR-9a）
                self.assertIs(self.ok(self.req("agent_demo", "GET", f"/api/stations/{self.sid[st]}/twin/layout"))["can_edit"], want, st)
            self.save(ov(), who="agent_demo")

    # ---------- 草稿 ----------
    def test_draft_rev_conflict(self):
        r = self.save(rename(f"{ST_A}-c1", "甲改的"), who="agent_demo")
        self.assertEqual(r["draft_rev"], 1)
        r = self.req("platform-admin", "PUT", self.url("/draft"), json={"draft_rev": 0, "mode": "overlay", "content": ov()})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "draft_conflict"))
        d = r.json()["detail"]
        self.assertEqual((d["draft_rev"], d["by"]), (1, "示例服务商管理员"))
        self.assertTrue(d["at"])
        self.assertEqual(self.ok(self.req("platform-admin", "GET", self.url("/draft")))["content"], rename(f"{ST_A}-c1", "甲改的"))
        for method, path, body in (("DELETE", self.url("/draft?draft_rev=0"), None), ("POST", self.url("/publish"), {"draft_rev": 0}),
                                   ("POST", self.url("/import"), {"draft_rev": 0, "content": ov()})):
            self.assertEqual(self.req("platform-admin", method, path, json=body).json()["code"], "draft_conflict", path)
        # 「用我的覆盖」：先 GET 最新 draft_rev 再存
        self.assertEqual(self.save(ov())["draft_rev"], 2)
        self.ok(self.req("platform-admin", "DELETE", self.url("/draft?draft_rev=2")))
        d = self.ok(self.req("platform-admin", "GET", self.url("/draft")))
        self.assertEqual((d["content"], d["draft_rev"]), (None, 3))

    def test_size_limit(self):
        big = ov(title="x" * (512 * 1024))
        for method, path, body in (("PUT", self.url("/draft"), {"draft_rev": 0, "mode": "overlay", "content": big}),
                                   ("POST", self.url("/import"), {"draft_rev": 0, "content": big})):
            r = self.req("platform-admin", method, path, json=body)
            self.assertEqual((r.status_code, r.json()["code"]), (413, "too_large"), path)
        ok = ov(title="x" * (512 * 1024 - 100))   # 紧凑 JSON 刚好在上限内
        self.save(ok)

    def test_mode_must_match(self):
        r = self.req("platform-admin", "PUT", self.url("/draft"), json={"draft_rev": 0, "mode": "full", "content": ov()})
        self.assertEqual((r.status_code, r.json()["code"]), (422, "twin_invalid"))
        self.assertEqual(r.json()["detail"][0]["code"], "mode_mismatch")

    # ---------- 导入 ----------
    def test_import_bad_json_itemized(self):
        r = self.req("platform-admin", "POST", self.url("/import"), content=b'{"draft_rev": 0, "content": {', headers={"Content-Type": "application/json"})
        self.assertEqual((r.status_code, r.json()["code"]), (422, "validation_failed"))
        cases = {"unknown_format": {"foo": 1},
                 "other_station": {"station": "st-demo-02", "version": 1, "devices": []},
                 "point_gone": ov(bindings={f"{ST_A}-c1": {"p_kw": f"{ST_B}-m1:p_total"}}),          # 别站测点
                 "unknown_template": {"schema": "newco.twin.site/2", "assets": [{"id": "x", "template": "no.such"}]}}
        for code, content in cases.items():
            with self.subTest(code=code):
                r = self.req("platform-admin", "POST", self.url("/import"), json={"draft_rev": 0, "content": content})
                self.assertEqual((r.status_code, r.json()["code"]), (422, "twin_invalid"), r.text)
                items = r.json()["detail"]
                self.assertTrue(all({"level", "code", "msg"} <= set(i) for i in items))
                self.assertIn("error", {i["level"] for i in items})
                if code != "unknown_template":
                    self.assertIn(code, {i["code"] for i in items}, items)
        self.assertIsNone(self.ok(self.req("platform-admin", "GET", self.url("/draft")))["content"])
        self.assertEqual(self.audits("twin_layout.import"), [])

    def test_import_check_only_then_save_and_export_roundtrip(self):
        auto = self.ok(self.req("platform-admin", "GET", self.url("/export?source=auto")))
        self.assertEqual(auto["schema"], "newco.twin.site/2")
        r = self.ok(self.req("agent_demo", "POST", self.url("/import"), json={"draft_rev": 0, "content": auto, "check_only": True}))
        self.assertEqual((r["saved"], r["mode"], r["counts"]["error"]), (False, "full", 0))
        self.assertIsNone(self.ok(self.req("platform-admin", "GET", self.url("/draft")))["content"])
        r = self.ok(self.req("agent_demo", "POST", self.url("/import"), json={"draft_rev": 0, "content": auto}))
        self.assertEqual((r["saved"], r["draft_rev"]), (True, 1))
        d = self.ok(self.req("platform-admin", "GET", self.url("/draft")))
        self.assertEqual((d["mode"], d["content"]), ("full", auto))
        e = self.req("platform-admin", "GET", self.url("/export?source=draft"))
        self.assertEqual(e.json(), auto)
        self.assertIn("attachment", e.headers["content-disposition"])
        self.assertEqual([a[0] for a in self.audits("twin_layout.import")], ["agent_demo"])

    # ---------- 发布 ----------
    def test_publish_422_itemized_and_nothing_written(self):
        self.save(ov(bindings={f"{ST_A}-c2": {"p_kw": f"{ST_B}-m1:p_total"}}))
        prev = self.ok(self.req("platform-admin", "GET", self.url("/preview?source=draft")))
        self.assertEqual(prev["counts"]["error"], 1)
        r = self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": 1})
        self.assertEqual((r.status_code, r.json()["code"]), (422, "twin_invalid"), r.text)
        self.assertEqual([(i["level"], i["code"]) for i in r.json()["detail"] if i["level"] == "error"], [("error", "point_gone")])
        self.save({"schema": "newco.twin.site/2", "assets": [{"id": "x", "template": "no.such"}]}, mode="full")
        r = self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": 2})
        self.assertEqual(r.status_code, 422)
        self.assertTrue([i for i in r.json()["detail"] if i["level"] == "error"])
        self.assertEqual(self.su.execute("SELECT count(*) FROM twin_layout_version WHERE station_id = %s", (self.sid[ST_A],)).fetchone()[0], 0)
        self.assertEqual(self.audits("twin_layout.publish"), [])
        r = self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": 2})
        self.ok(self.req("platform-admin", "DELETE", self.url("/draft?draft_rev=2")))
        r = self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": 3})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "state_changed"))

    def test_bad_band_blocks_publish(self):
        """F4c：压力带少一个数、顺序反了、不是数 → 草稿能存，发布 422（看板和 3D 画压力条要四个数都在）；改对了能发布。"""
        add = lambda band: ov(assets={"add": [{"id": "m-tank0001", "template": "tank.vertical", "name": "备用罐", "band": band}]})
        good = {"low_mpa": 0.5, "load_mpa": 0.6, "unload_mpa": 0.7, "high_mpa": 0.8}
        for bad in ({k: v for k, v in good.items() if k != "high_mpa"}, {**good, "load_mpa": 0.75}, {**good, "low_mpa": "0.5"}, {**good, "low_mpa": True}, {**good, "scale": 5}, {**good, "scale": [0.9, 0.4]}, {**good, "scale": ["0", 1]}):
            self.save(add(bad))
            r = self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": self.rev()})
            self.assertEqual((r.status_code, [(i["code"], i.get("ref")) for i in r.json()["detail"] if i["level"] == "error"]), (422, [("bad_band", "m-tank0001")]), bad)
        self.save(ov(assets={"add": [{"id": "m-filter01", "template": "filter.line", "name": "过滤器", "band": {"low_mpa": 0.5}}]}))   # 不是储气罐：不画压力带，不拦
        self.assertNotIn("bad_band", self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": self.rev()}).text)
        self.save(add({**good, "low_note": "待确认", "scale": [0.4, 0.9]}))
        self.ok(self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": self.rev()}), 201)

    def test_move_summary_counts_only_real_moves(self):
        """E3d：「移动」只数位置真变了的——状态里草稿摘要和发布摘要都是。冷站（底图自带 2D 坐标，走 base2d）；
        空压站（编辑器固化时把自动位置记在 views.2d.auto）。没挪的那些不算。"""
        sid = self.sid[ST_A]
        self.su.execute("UPDATE station SET station_type = 'chiller' WHERE id = %s", (sid,))
        ch = self.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, device_type, rated) VALUES (%s, %s, %s, '冷机', "
                             "'other', 'chiller', '{}') RETURNING id", (self.tenant, sid, f"{ST_A}-ch1")).fetchone()[0]
        try:
            with self.api._cache_lock:
                self.api._cache.clear()
            base = self.ok(self.req("platform-admin", "GET", self.url("/export?source=auto")))["views"]["2d"]["nodes"]
            self.assertGreaterEqual(len(base), 3)
            k = next(iter(base))
            self.publish(ov())
            self.save(ov(views={"2d": {"nodes": {**base, k: [base[k][0] + 30, base[k][1]]}}}))   # 整张图都写进 nodes，只挪了一台
            self.assertEqual(self.ok(self.req("platform-admin", "GET", self.url()))["draft"]["summary"], "移动 1 台")
            self.assertEqual(self.ok(self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": self.rev()}), 201)["summary"], "移动 1 台")
        finally:
            self.su.execute("DELETE FROM device WHERE id = %s", (ch,))
            self.su.execute("UPDATE station SET station_type = NULL WHERE id = %s", (sid,))
        self.wipe()
        with self.api._cache_lock:
            self.api._cache.clear()
        auto = {f"{ST_A}-{d}": [100 + 200 * i, 100] for i, d in enumerate(("c1", "c2", "c3"))}
        self.publish(ov())
        c1 = f"{ST_A}-c1"
        self.save(ov(views={"2d": {"nodes": {**auto, c1: [150, 120]}, "auto": auto}}))
        self.assertEqual(self.ok(self.req("platform-admin", "GET", self.url()))["draft"]["summary"], "移动 1 台")
        self.assertEqual(self.ok(self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": self.rev()}), 201)["summary"], "移动 1 台")

    def test_element_summary_through_api(self):
        """示意图元的改动摘要，走真接口：存草稿 → 状态里的草稿摘要 → 发布返回的摘要 → 版本列表里的备注。加、改名、删各一次，最后回到没有图元的样子。"""
        c1, el = f"{ST_A}-c1", {"id": "m-abcd1234", "template": "tank.vertical", "name": "缓冲罐"}
        at = {c1: [160, 110]}
        none = ov(views={"2d": {"nodes": at}})
        self.publish(none)
        status = lambda: self.ok(self.req("platform-admin", "GET", self.url()))
        self.assertIsNone(status()["draft"])
        add = ov(assets={"add": [el]}, views={"2d": {"nodes": {**at, el["id"]: [420, 110]}, "size": [1600, 700]}})
        ren = {**add, "assets": {"add": [{**el, "name": "干罐"}]}}
        for content, want in ((add, "加示意图元 1 个"), (ren, "改属性 1 台"), (none, "删示意图元 1 个")):
            self.save(content)
            d = status()["draft"]
            self.assertEqual((d["changes"], d["summary"]), (1, want))
            got = self.ok(self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": self.rev()}), 201)
            self.assertEqual(got["summary"], want)
            top = self.ok(self.req("platform-admin", "GET", self.url("/versions")))["items"][0]
            self.assertEqual((top["seq"], top["note"]), (got["seq"], want))
        self.assertEqual(self.ok(self.req("platform-admin", "GET", self.url("/export?source=published"))), none)   # 恢复后读：和开始时一样

    def test_publish_rollback_withdraw_board_immediate(self):
        """发布后看板布局立即是新版本（缓存已清）；回滚生成新版本、rollback_of 正确；撤回回到自动 / 默认图。"""
        c1 = f"{ST_A}-c1"
        _, d = self.board()
        self.assertEqual(d["name"], "c1 号机")                            # 先把旧布局放进缓存
        v1 = self.publish(rename(c1, "一号"), who="agent_demo")
        self.assertEqual((v1["seq"], v1["current"], v1["rollback_of_seq"], v1["note"]), (1, True, None, "改属性 1 台"))
        self.assertEqual(self.board()[1]["name"], "一号")
        v2 = self.publish(rename(c1, "二号"), note="现场改名")
        self.assertEqual((v2["seq"], v2["note"], v2["summary"]), (2, "现场改名", "改属性 1 台"))
        self.assertEqual(self.board()[1]["name"], "二号")
        st = self.ok(self.req("platform-admin", "GET", self.url()))
        self.assertEqual((st["source"], st["published"]["seq"], st["draft"]), ("db", 2, None))
        r = self.req("platform-admin", "POST", self.url("/rollback"), json={"seq": 1, "confirm": "wrong"})
        self.assertEqual((r.status_code, r.json()["code"]), (400, "confirm_required"))
        r = self.req("platform-admin", "POST", self.url("/rollback"), json={"seq": 2, "confirm": ST_A})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "state_changed"))
        self.assertEqual(self.req("platform-admin", "POST", self.url("/rollback"), json={"seq": 9, "confirm": ST_A}).status_code, 404)
        self.save(rename(c1, "草稿里的"))                                 # 回滚不动草稿
        v3 = self.ok(self.req("agent_demo", "POST", self.url("/rollback"), json={"seq": 1, "confirm": ST_A}), 201)
        self.assertEqual((v3["seq"], v3["rollback_of_seq"], v3["note"]), (3, 1, "回滚到第 1 版"))
        row = self.su.execute("SELECT v.rollback_of, v.content, t.published_id, t.draft FROM twin_layout t JOIN twin_layout_version v "
                              "ON v.id = t.published_id WHERE t.station_id = %s", (self.sid[ST_A],)).fetchone()
        self.assertEqual((row[0], row[1], row[2]), (v1["id"], rename(c1, "一号"), v3["id"]))
        self.assertEqual(row[3], rename(c1, "草稿里的"))
        self.assertEqual(self.board()[1]["name"], "一号")
        items = self.ok(self.req("platform-admin", "GET", self.url("/versions")))["items"]
        self.assertEqual([(i["seq"], i["current"]) for i in items], [(3, True), (2, False), (1, False)])
        r = self.req("platform-admin", "POST", self.url("/withdraw"), json={"confirm": "x"})
        self.assertEqual(r.status_code, 400)
        w = self.ok(self.req("platform-admin", "POST", self.url("/withdraw"), json={"confirm": ST_A}))
        self.assertIn(w["source"], ("auto", "default"))
        self.assertEqual(self.board()[1]["name"], "c1 号机")
        self.assertEqual(self.req("platform-admin", "POST", self.url("/withdraw"), json={"confirm": ST_A}).status_code, 409)
        self.assertIsNone(self.ok(self.req("platform-admin", "GET", self.url()))["published"])
        v4 = self.ok(self.req("platform-admin", "POST", self.url("/rollback"), json={"seq": 2, "confirm": ST_A}), 201)   # 撤回后重新发布
        self.assertEqual((v4["seq"], v4["rollback_of_seq"]), (4, 2))
        self.assertEqual(self.board()[1]["name"], "二号")

    def test_every_write_audited(self):
        c1 = f"{ST_A}-c1"
        self.save(ov())
        self.ok(self.req("agent_demo", "DELETE", self.url(f"/draft?draft_rev={self.rev()}")))
        self.ok(self.req("agent_demo", "POST", self.url("/import"), json={"draft_rev": self.rev(), "content": rename(c1, "导入的")}))
        self.ok(self.req("agent_demo", "POST", self.url("/publish"), json={"draft_rev": self.rev()}), 201)
        self.publish(rename(c1, "再改"))
        self.ok(self.req("platform-admin", "POST", self.url("/rollback"), json={"seq": 1, "confirm": ST_A}), 201)
        self.ok(self.req("platform-admin", "POST", self.url("/withdraw"), json={"confirm": ST_A}))
        for a in ACTIONS:
            with self.subTest(action=a):
                self.assertTrue(self.audits(a), a)
        self.assertEqual(self.audits("twin_layout.publish")[0][0], "agent_demo")
        detail = self.audits("twin_layout.rollback")[0][1]
        self.assertEqual((detail["seq"], detail["rollback_of_seq"]), (3, 1))
        n = self.su.execute("SELECT count(*) FROM audit_log WHERE station_id = %s AND action LIKE 'twin_layout.%%'", (self.sid[ST_A],)).fetchone()[0]
        self.assertEqual(n, 8)   # 存草稿 ×2、丢弃、导入、发布 ×2、回滚、撤回
        # 被拒的写操作不记
        self.req("lab", "PUT", self.url("/draft"), json={"draft_rev": 0, "mode": "overlay", "content": ov()})
        self.assertEqual(self.su.execute("SELECT count(*) FROM audit_log WHERE station_id = %s AND action LIKE 'twin_layout.%%'",
                                         (self.sid[ST_A],)).fetchone()[0], n)

    # ---------- F5：手画图转成可编辑的 ----------
    def drawn(self, **kw):
        """手画的整份文档：节点 id 和设备编码不同（c1 → zz…-c1），只画了 c1、c2，带坐标和走线。"""
        a = lambda i: {"id": f"n{i}", "template": "compressor.screw", "device": f"{ST_A}-c{i}", "name": f"手画 {i}#"}
        return {"schema": "newco.twin.site/2", "station": ST_A, "tenant": self.tenant, "title": "手画的图",
                "assets": [a(1), a(2), {"id": "tk", "template": "tank.vertical", "name": "罐", "ports": ["in1", "in2", "out"]}],
                "bindings": {"n1": {"p_kw": f"{ST_A}-m1:p_total"}},
                "topology": {"pipes": [{"id": "a", "from": "n1:out", "to": "tk:in1", "medium": "air"}, {"id": "b", "from": "n2:out", "to": "tk:in2", "medium": "air"}]},
                "views": {"2d": {"size": [900, 500], "nodes": {"n1": [100, 100], "n2": [180, 160], "tk": [500, 100]},
                                 "pipes": {"a": [[150, 100], [480, 100]], "b": [[230, 160], [480, 160]]}}}, **kw}

    def from_file(self, doc):
        import contextlib
        import tempfile
        from pathlib import Path

        from newco import twin

        @contextlib.contextmanager
        def ctx():
            real = twin.load_layout
            with tempfile.TemporaryDirectory() as tmp:
                f = Path(tmp) / self.tenant / f"{ST_A}.json"
                f.parent.mkdir()
                f.write_text(json.dumps(doc), encoding="utf-8")
                with mock.patch.object(twin, "load_layout", lambda *a, **k: real(*a, config_dir=Path(tmp), **k)):
                    yield
        return ctx()

    def convert(self, who="platform-admin", code=200):
        return self.ok(self.req(who, "POST", self.url("/convert"), json={"draft_rev": self.rev()}), code)

    LOOK = ("devices", "links", "view2d", "scene", "title", "signals")

    def test_top_pressures_follow_the_drawing(self):
        """看板顶上的罐压、总管压力和工艺图同一个来源：图上绑了、核对过的用图上的点；没核对的不给值、也不退回标准测点；
        图上没绑的退回标准测点；两边都没有 = none（前端整格不出）；接了但断数 = lost。总览、实时监控两个接口一样。"""
        su, t = self.su, self.tenant
        ai = su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind) VALUES (%s, %s, %s, '采集模块', 'ai_module') RETURNING id",
                        (t, self.sid[ST_A], f"{ST_A}-ai")).fetchone()[0]
        pid, std = {}, []

        def undo():
            su.execute("DELETE FROM telemetry WHERE point_id = ANY(%s)", (list(pid.values()),))
            su.execute("DELETE FROM point WHERE device_id = %s", (ai,))
            su.execute("DELETE FROM device WHERE id = %s", (ai,))
        self.addCleanup(undo)

        def point(key, status="active"):
            pid[key] = su.execute("INSERT INTO point (tenant_id, device_id, key, unit, status, expected_interval_s) VALUES (%s, %s, %s, 'MPa', %s, 1) RETURNING id", (t, ai, key, status)).fetchone()[0]

        def feed(ago=1, **kv):
            su.execute("DELETE FROM telemetry WHERE point_id = ANY(%s)", (list(pid.values()),))
            for k, v in kv.items():
                su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) VALUES (now() - make_interval(secs => %s), %s, %s, %s, 'GOOD', 'SYNCED')", (ago, t, pid[k], v))

        def top():
            with self.api._cache_lock:
                self.api._cache.clear()
            o = self.ok(self.req("viewer", "GET", f"/api/overview?station_id={ST_A}"))
            r = self.ok(self.req("viewer", "GET", f"/api/realtime?station_id={ST_A}"))["process"]
            self.assertEqual(o["pressure"], r["pressure"])
            std.append((o["header"]["p_mpa"], r["p_outlet"]))                              # 旧字段（AI 用）照旧是标准测点
            lay = self.req("viewer", "GET", f"/api/stations/{self.sid[ST_A]}/twin/layout")
            self.assertEqual((lay.status_code, "marks" in lay.text), (200, False))
            return [(o["pressure"][k]["state"], o["pressure"][k]["p_mpa"]) for k in ("tank", "header")]
        x = {k: f"{ST_A}-ai:{k}" for k in ("x_wet", "x_main")}
        point("x_wet")
        point("x_main")
        feed(x_wet=0.71, x_main=0.68)
        self.assertEqual(top(), [("none", None), ("none", None)])                          # 两边都没有
        g = {f"bind:{d}.p": {"src": "rule", "conf": "mid", "why": "按名称猜的", "ref": x[k]} for d, k in (("v1", "x_wet"), ("hdr", "x_main"))}
        self.publish(ov(review=g))
        self.assertEqual(top(), [("none", None), ("none", None)])                          # 猜了没核对
        point("p_outlet", "pending")
        self.assertEqual(top()[1], ("none", None))                                         # 标准测点还没接入：不算有
        su.execute("UPDATE point SET status = 'active' WHERE id = %s", (pid["p_outlet"],))
        feed(x_wet=0.71, x_main=0.68, p_outlet=0.55)
        self.assertEqual(top()[1], ("none", None))                                         # 有标准测点，但图上那处还没核对：照旧不显示
        self.publish(ov(bindings={"v1": {"p": x["x_wet"]}, "hdr": {"p": x["x_main"]}}))
        self.assertEqual(top(), [("ok", 0.71), ("ok", 0.68)])                              # 点了「对」：用图上的点，不用标准测点
        self.assertEqual(std[-1], (0.55, 0.55))
        feed(x_wet=0.71, p_outlet=0.55)
        self.assertEqual(top(), [("ok", 0.71), ("lost", None)])                            # 图上的点断了：写断数，不拿别的点顶
        self.publish(ov(bindings={"v1": {"p": x["x_wet"]}, "hdr": {"p": None}}))
        self.assertEqual(top()[1], ("ok", 0.55))                                           # 图上没绑：退回标准测点
        feed(ago=50, x_wet=0.71, p_outlet=0.55)
        self.assertEqual(top(), [("lost", None), ("lost", None)])
        su.execute("UPDATE point SET expected_interval_s = 60 WHERE id = %s", (pid["p_outlet"],))
        self.assertEqual(top()[1], ("ok", 0.55))                                           # 60 秒一报的点：50 秒前的不算断
        su.execute("UPDATE point SET expected_interval_s = 200 WHERE id = %s", (pid["p_outlet"],))
        feed(ago=400, p_outlet=0.55)
        self.assertEqual(top()[1], ("ok", 0.55))
        from unittest import mock
        with self.api._cache_lock:
            self.api._cache.clear()
        with mock.patch.object(self.api, "_twin_live", side_effect=RuntimeError("x")), self.assertLogs("twin", "WARNING"):
            self.assertEqual(self.ok(self.req("viewer", "GET", f"/api/overview?station_id={ST_A}"))["pressure"]["tank"]["state"], "none")   # 图读不出来：总览照出

    def test_unreviewed_guess_is_unbound_on_board(self):
        """没核对的读数能发布，但客户那边是没绑；存草稿、发布、版本里都留着待核对；核对完再发布才有。写坏的 review 不让存。"""
        g = {"bind:v1.p": {"src": "rule", "conf": "mid", "why": "按名称猜的", "ref": f"{ST_A}-m1:p_total"}, "asset:v1": {"src": "ai", "conf": "low"}}
        guess = ov(review=g, starter={"template": "air", "params": {"wet": True}})
        tank = lambda: next(d for d in self.board()[0]["devices"] if d["id"] == "v1")   # noqa: E731
        v = self.publish(guess)
        self.assertEqual(tank().get("points") or {}, {})
        self.assertEqual([i["msg"] for i in v["issues"] if i["code"] == "review_pending"], ["还有 2 处没核对，其中 1 个读数客户暂时看不到（按没接数据画）"])
        self.assertEqual(v["issues"][0]["code"], "review_pending")                               # 最要紧的放最前面；已经猜了测点的不再报「必绑没绑」
        self.assertNotIn("bindings.v1.p", [i.get("path") for i in v["issues"]])
        kept = self.su.execute("SELECT v.content FROM twin_layout t JOIN twin_layout_version v ON v.id = t.published_id WHERE t.station_id = %s", (self.sid[ST_A],)).fetchone()[0]
        self.assertEqual(kept, guess)
        for who, code in (("platform-admin", True), ("viewer", False)):       # 理由和测点只给能编辑的人
            body = self.req(who, "GET", self.url("/preview?source=published")).text
            self.assertNotIn("按名称猜的", body)
            self.assertEqual("还有 2 处没核对" in body, code)
        for path in ("layout", "live"):                                        # 客户拉的两个接口：没有猜的理由、没有待核对和向导答案，罐上没有读数
            r = self.req("viewer", "GET", f"/api/stations/{self.sid[ST_A]}/twin/{path}")
            self.assertEqual(r.status_code, 200, r.text[:200])
            for w in ("按名称猜的", "review", "starter", "没核对"):
                self.assertNotIn(w, r.text)
        self.assertFalse([v for v in r.json()["devices"]["v1"].get("values") or [] if v.get("value") is not None or v.get("point")])
        self.publish({**ov(bindings={"v1": {"p": f"{ST_A}-m1:p_total"}}), "review": g})   # 直接写进 bindings、只打标记的也不生效
        self.assertEqual(tank().get("points") or {}, {})
        self.publish(ov(bindings={"v1": {"p": f"{ST_A}-m1:p_total"}}))                    # 点了「对」
        self.assertIn("p", tank()["points"])
        r = self.req("platform-admin", "PUT", self.url("/draft"), json={"draft_rev": self.rev(), "mode": "overlay", "content": ov(review={"x": 1})})
        self.assertEqual((r.status_code, r.json()["code"], r.json()["detail"][0]["code"]), (422, "twin_invalid", "bad_review"))
        full = {"schema": "newco.twin.site/2", "assets": [{"id": "v1", "template": "tank.vertical"}], "bindings": {}, "topology": {"pipes": []}, "views": {"2d": {"nodes": {"v1": [1, 1]}}}}
        for mode, content in (("full", {**full, "review": g}), ("overlay", ov(base={**full, "starter": {"template": "air"}}))):   # 整份的图、自带底图里不许带
            r = self.req("platform-admin", "PUT", self.url("/draft"), json={"draft_rev": self.rev(), "mode": mode, "content": content})
            self.assertEqual((r.status_code, [x["code"] for x in r.json()["detail"]]), (422, ["bad_review"]), mode)
        v = self.publish(ov(review=g, assets={"hide": ["v1"]}))                                      # 隐藏了的：右栏不列，也不数
        self.assertNotIn("review_pending", [i["code"] for i in v["issues"]])

    def test_convert_file_then_edit_and_publish(self):
        prev = lambda s: self.ok(self.req("platform-admin", "GET", self.url(f"/preview?source={s}")))
        with self.from_file(self.drawn()):
            before = prev("current")
            self.assertEqual((before["used"], before["devices"]["unplaced"]), ("repo", 1))
            out = self.convert("agent_demo")
            self.assertEqual((out["mode"], out["counts"]["error"]), ("overlay", 0))
            board = self.board()[0]   # 还没发布：看板还是文件
            self.assertEqual(board["title"], "手画的图")
            after = prev("draft")
            for k in self.LOOK:
                self.assertEqual(after["layout"].get(k), before["layout"].get(k), k)
            self.assertEqual(after["devices"], {"total": 3, "on_map": 2, "unplaced": 0, "hidden": 1})
            base = prev("base")["layout"]   # 编辑器的底图：没画的那台也在，不给坐标
            self.assertEqual([d["id"] for d in base["devices"]], ["n1", "n2", "tk", f"{ST_A}-c3"])
            self.assertEqual((sorted(base["view2d"]["nodes"]), base["view2d"]["size"]), (["n1", "n2", "tk"], [900, 500]))
            self.assertEqual(self.ok(self.req("platform-admin", "GET", self.url("/export?source=base")))["title"], "手画的图")
            st = self.ok(self.req("platform-admin", "GET", self.url()))
            self.assertEqual((st["source"], st["draft"]["summary"], st["draft"]["changes"]), ("repo", "手画图转成可编辑的 1 份", 1))
            d = self.ok(self.req("platform-admin", "GET", self.url("/draft")))["content"]
            d["views"]["2d"]["nodes"] = {"n1": [100, 300]}
            d["assets"]["hide"] = []   # 恢复没画的那台：进「未摆放」，别的不动
            self.save(d)
            p = prev("draft")
            self.assertEqual([i["device"] for i in p["issues"] if i["code"] == "new_device"], [f"{ST_A}-c3"])
            self.assertEqual({k: v for k, v in p["layout"]["view2d"]["nodes"].items() if k != f"{ST_A}-c3"}, {"n1": [100, 300], "n2": [180, 160], "tk": [500, 100]})
            self.assertEqual(self.ok(self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": self.rev()}), 201)["summary"], "手画图转成可编辑的 1 份、移动 1 台")
            self.assertEqual(self.board()[0]["view2d"]["nodes"]["n1"], [100, 300])
            self.assertEqual(self.req("platform-admin", "POST", self.url("/convert"), json={"draft_rev": self.rev()}).json()["code"], "nothing_to_convert")
            d["views"]["2d"]["nodes"]["n2"] = [180, 400]
            self.save(d)
            self.assertEqual(self.ok(self.req("platform-admin", "GET", self.url()))["draft"]["summary"], "移动 1 台")
            self.ok(self.req("platform-admin", "POST", self.url("/withdraw"), json={"confirm": ST_A}))
            self.assertEqual(self.board()[0]["view2d"]["nodes"]["n1"], [100, 100])   # 撤回：回到文件
        self.assertEqual([(a, d["source"], d["hidden"]) for a, d in self.audits("twin_layout.convert")], [("agent_demo", "repo", 1)])

    def test_convert_imported_draft_or_published(self):
        self.save(self.drawn(title="导入的草稿"), mode="full")
        self.convert()
        d = self.ok(self.req("platform-admin", "GET", self.url("/draft")))
        self.assertEqual((d["mode"], d["content"]["base"]["title"]), ("overlay", "导入的草稿"))
        self.publish(self.drawn(title="发布过的"), mode="full")
        self.convert()
        self.assertEqual(self.ok(self.req("platform-admin", "GET", self.url("/draft")))["content"]["base"]["title"], "发布过的")
        self.assertEqual([x["source"] for _, x in self.audits("twin_layout.convert")], ["draft", "published"])

    def test_convert_published_never_publishes_and_goes_back(self):
        """转换只动草稿：已发布的版本、看板不变；丢弃草稿、改了发布以后回滚，都回到原来的图（Opus #240 第 2 轮）。"""
        self.publish(self.drawn(title="原图"), mode="full")
        state = lambda: (self.su.execute("SELECT published_id, (SELECT count(*) FROM twin_layout_version WHERE station_id = %s) FROM twin_layout WHERE station_id = %s", (self.sid[ST_A],) * 2).fetchone(),
                         {k: v for k, v in self.board()[0].items() if k in self.LOOK})
        was = state()
        self.convert()
        self.assertEqual(state(), was)
        self.ok(self.req("platform-admin", "DELETE", self.url(f"/draft?draft_rev={self.rev()}")))
        self.assertEqual(state(), was)
        self.convert()
        ov = self.ok(self.req("platform-admin", "GET", self.url("/draft")))["content"]
        self.publish({**ov, "title": "改过的"})
        self.assertNotEqual(state(), was)
        self.ok(self.req("platform-admin", "POST", self.url("/rollback"), json={"seq": 1, "confirm": ST_A}), 201)
        self.assertEqual(state()[1], was[1])

    def test_convert_file_of_another_station(self):
        """整份拷错站的文件：看板用自动图，转换也不收（旧格式、schema 2 都比）。"""
        for doc in ({"version": 1, "devices": [{"id": "v1", "type": "tank", "device": f"{ST_B}-m1"}], "links": []},
                    {"schema": "newco.twin.site/2", "station": ST_A, "tenant": self.tenant, "assets": [{"id": "x", "template": "compressor.screw", "device": f"{ST_B}-m1", "name": "x"}]}):
            with self.from_file(doc):
                r = self.req("platform-admin", "POST", self.url("/convert"), json={"draft_rev": self.rev()})
                self.assertEqual((r.status_code, r.json()["detail"][0]["code"]), (422, "device_gone"))

    def test_convert_legacy_file(self):
        """旧格式（F5b）：图、读数、连线不变，3D 有摆法；别站的先摘掉；认不出格式的不转。"""
        old = {"version": 1, "station": ST_A, "tenant": self.tenant, "title": "老图",
               "devices": [{"id": "c1", "device": f"{ST_A}-c1", "type": "compressor", "size": [1.5, 1, 1.5], "points": {"p_kw": f"{ST_A}-m1:p_total"}},
                           {"id": "v1", "type": "tank", "name": "罐"}, {"id": "xx", "type": "compressor", "device": f"{ST_B}-m1", "name": B_NAME}],
               "links": [["c1", "v1"], ["xx", "v1"]]}
        for bad in ({"id": "r1", "type": "rack"}, {"type": "tank"}):   # 看板画不出来的（现在显示自动图）：不转
            with self.from_file({**old, "devices": [*old["devices"], bad]}):
                r = self.req("platform-admin", "POST", self.url("/convert"), json={"draft_rev": self.rev()})
                self.assertEqual((r.status_code, r.json()["detail"][0]["code"]), (422, "bad_structure"))
        with self.from_file({**old, "devices": [{"id": "v1", "type": "tank", "size": [10 ** 400]}]}):   # 尺寸大到算不出来：422，不是 500
            self.assertEqual(self.req("platform-admin", "POST", self.url("/convert"), json={"draft_rev": self.rev()}).status_code, 422)
        with self.from_file(old):
            b = self.board()[0]
            r = self.convert()
            self.assertEqual((r["mode"], r["counts"]["error"]), ("overlay", 0))
            self.assertEqual([i["msg"] for i in r["issues"] if i["code"] == "convert_changed"], ["罐：3D 里进气管接在罐上的位置低一些，2D 不变"])
            a = self.ok(self.req("platform-admin", "GET", self.url("/preview?source=draft")))["layout"]
            pick = lambda l: ([(d["id"], d["type"], d["name"], d["points"], d["alarm_subjects"]) for d in l["devices"]], l["links"], l["title"])
            self.assertEqual(pick(a), pick(b))
            self.assertIn("scene", a)
            self.assertNotIn(ST_B, json.dumps(self.ok(self.req("platform-admin", "GET", self.url("/draft")))["content"]))
            self.ok(self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": self.rev()}), 201)
            self.assertEqual(pick(self.board()[0]), pick(b))
        with self.from_file({"title": "什么都没有"}):
            self.ok(self.req("platform-admin", "POST", self.url("/withdraw"), json={"confirm": ST_A}))
            self.ok(self.req("platform-admin", "DELETE", self.url(f"/draft?draft_rev={self.rev()}")))
            self.assertEqual(self.req("platform-admin", "POST", self.url("/convert"), json={"draft_rev": self.rev()}).json()["code"], "nothing_to_convert")

    def test_convert_refuses(self):
        self.assertEqual(self.req("platform-admin", "POST", self.url("/convert"), json={"draft_rev": 0}).json()["code"], "nothing_to_convert")   # 没有手画图
        with self.from_file(self.drawn()):
            self.assertEqual(self.req("platform-admin", "POST", self.url("/convert"), json={"draft_rev": 99}).json()["code"], "draft_conflict")
        bad = self.drawn()
        bad["assets"][0]["template"] = "no.such"
        with self.from_file(bad):
            r = self.req("platform-admin", "POST", self.url("/convert"), json={"draft_rev": self.rev()})
            self.assertEqual((r.status_code, r.json()["code"]), (422, "twin_invalid"))
        gone = self.drawn()   # 文件里有别站的设备和测点：摘掉，不带进草稿
        gone["assets"].append({"id": "x", "template": "compressor.screw", "device": f"{ST_B}-m1", "name": B_NAME})
        gone["bindings"]["n2"] = {"p_kw": f"{ST_B}-m1:p_total"}
        with self.from_file(gone):
            self.convert()
        self.assertNotIn(ST_B, json.dumps(self.ok(self.req("platform-admin", "GET", self.url("/draft")))["content"]))

    def test_convert_unreadable_file_is_422(self):
        for doc in ("文字", [1], self.drawn(assets={"a": 1})):
            with self.from_file(doc):
                r = self.req("platform-admin", "POST", self.url("/convert"), json={"draft_rev": self.rev()})
                self.assertEqual((r.status_code, r.json()["code"]), (422, "twin_invalid"), doc)
        with self.from_file({}), mock.patch("pathlib.Path.read_text", lambda *a, **k: "{bad"):
            r = self.req("platform-admin", "POST", self.url("/convert"), json={"draft_rev": self.rev()})
            self.assertEqual((r.status_code, r.json()["code"]), (422, "twin_invalid"))

    def test_overlay_base_checked_like_import(self):
        put = lambda base: self.req("platform-admin", "PUT", self.url("/draft"), json={"draft_rev": self.rev(), "mode": "overlay", "content": ov(base=base)})
        for base, path in ((self.drawn(station=ST_B), "base.station"), (self.drawn(tenant="别家"), "base.tenant"), ({"version": 1, "devices": []}, "base"), ("x", "base")):
            r = put(base)
            self.assertEqual((r.status_code, r.json()["detail"][0]["path"]), (422, path))
        doc = self.drawn()
        doc["assets"][0]["device"] = f"{ST_B}-m1"
        self.assertEqual(put(doc).status_code, 200)   # 草稿能存，发布时拦（同整份导入）
        r = self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": self.rev()})
        self.assertEqual((r.status_code, "device_gone" in [i["code"] for i in r.json()["detail"] if i["level"] == "error"]), (422, True))

    def test_malformed_base_or_sections_never_500(self):
        """F5a 自审建议 1、2：底图写坏的存不进去（422 说清楚哪一项）；改动层的段写坏的能存，状态、预览、发布都不报 500；坏的整份草稿转的时候 422。"""
        put = lambda content, mode="overlay": self.req("platform-admin", "PUT", self.url("/draft"), json={"draft_rev": self.rev(), "mode": mode, "content": content})
        asset = lambda **k: self.drawn(assets=[{**self.drawn()["assets"][0], **k}, *self.drawn()["assets"][1:]])
        pipe = lambda **k: self.drawn(topology={"pipes": [{**self.drawn()["topology"]["pipes"][0], **k}]})
        for base, path in ((self.drawn(views=[1]), "base.views"), (self.drawn(views={"2d": [1]}), "base.views.2d"), (self.drawn(views={"2d": {"nodes": [1]}}), "base.views.2d.nodes"),
                           (self.drawn(topology=[1]), "base.topology"), (self.drawn(topology={"pipes": {}}), "base.topology.pipes"), (self.drawn(bindings=[1]), "base.bindings"),
                           (self.drawn(topology={"power": [{"from": ["x"], "to": "n1"}]}), "base.topology.power[0].from"), (self.drawn(topology={"comm": [{"master": "n1", "members": [["x"]]}]}), "base.topology.comm"),
                           (self.drawn(links=[[["x"], "n1"]]), "base.links"), (self.drawn(views={"3d": {"place": {"n1": {"on": ["x"]}}}}), "base.views.3d.place.n1"),
                           (self.drawn(views={"3d": {"shots": [{"id": "a", "targets": [["x"]]}]}}), "base.views.3d.shots.targets"), (self.drawn(views={"3d": {"cables": [{"from": ["x"], "to": "n1"}]}}), "base.views.3d.cables[0].from"),
                           (asset(device=["x"]), "base.assets[0].device"), (asset(part_of={}), "base.assets[0].part_of"), (pipe(id=[1]), "base.topology.pipes[0].id")):
            r = put(ov(base=base))
            self.assertEqual((r.status_code, r.json()["detail"][0]["path"]), (422, path))
        for bad in ({"assets": [1]}, {"views": [1]}, {"views": {"2d": [1]}}, {"topology": [1]}, {"assets": "x", "views": "x", "bindings": "x", "topology": "x"}):
            self.assertEqual(put(ov(base=self.drawn(), **bad)).status_code, 200, bad)
            for m, u, b in (("GET", "", None), ("GET", "/preview?source=draft", None), ("POST", "/publish", {"draft_rev": self.rev()})):
                r = self.req("platform-admin", m, self.url(u), json=b)
                self.assertLess(r.status_code, 500, (bad, u, r.text[:200]))
            self.assertIsNone(self.board()[0].get("layout_warning"), bad)
        for doc, path in ((asset(template=["x"]), "assets[0].template"), (asset(part_of=["x"]), "assets[0].part_of"), (pipe(id={"a": 1}), "topology.pipes[0].id"),
                          (self.drawn(topology={"power": [{"from": ["x"], "to": "n1"}]}), "topology.power[0].from"), (self.drawn(views={"3d": {"cables": [{"via": 5}]}}), None)):
            self.assertEqual(put(doc, "full").status_code, 200)
            r = self.req("platform-admin", "POST", self.url("/convert"), json={"draft_rev": self.rev()})
            self.assertEqual((r.status_code, r.json()["code"], r.json()["detail"][0].get("path")), (422, "twin_invalid", path))

    def test_all_nodes_3d_only_publishes(self):
        """PR-3 Codex 第 2 轮建议 1：改动层把所有节点都改成 view: "3d" 不再退回自动图；冷站式底图（带坐标）上也不报错。"""
        auto = self.ok(self.req("platform-admin", "GET", self.url("/export?source=auto")))
        content = ov(assets={"patch": {a["id"]: {"view": "3d"} for a in auto["assets"]}}, views={"2d": {"nodes": {f"{ST_A}-c1": [100, 100]}}})
        self.publish(content)
        lay, _ = self.board()
        self.assertIsNone(lay["layout_warning"])
        self.assertEqual(self.ok(self.req("platform-admin", "GET", self.url()))["source"], "db")

    def test_status_preview_devices_and_new_device(self):
        """状态 / 预览的设备上图数；改动层摆过坐标后新加的设备记 new_device、算未摆放；隐藏的算隐藏。"""
        c1, c2 = f"{ST_A}-c1", f"{ST_A}-c2"
        st = self.ok(self.req("viewer", "GET", self.url()))
        self.assertEqual((st["source"], st["published"], st["draft"], st["draft_rev"], st["can_edit"]), (st["source"], None, None, 0, False))
        self.assertIn(st["source"], ("auto", "default"))
        self.publish(ov(assets={"hide": [c2]}, views={"2d": {"nodes": {c1: [200, 200]}}}))
        new = self.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, device_type, rated) VALUES (%s, %s, %s, '四号机', "
                              "'compressor', 'compressor', '{}') RETURNING id", (self.tenant, self.sid[ST_A], f"{ST_A}-c4")).fetchone()[0]
        try:
            st = self.ok(self.req("viewer", "GET", self.url()))
            self.assertEqual(st["devices"]["hidden"], 1)
            self.assertGreaterEqual(st["devices"]["unplaced"], 1)
            p = self.ok(self.req("viewer", "GET", self.url("/preview?source=published")))
            nd = [i for i in p["issues"] if i["code"] == "new_device"]
            self.assertIn((f"{ST_A}-c4", "四号机"), {(i["device"], i["name"]) for i in nd})
            self.assertEqual(p["used"], "pick")
            # 草稿：状态里问题数按草稿算，改动数和当前发布比
            self.save(ov(assets={"hide": [c2]}, views={"2d": {"nodes": {c1: [400, 200]}}}))
            st = self.ok(self.req("platform-admin", "GET", self.url()))
            self.assertEqual((st["issues"]["of"], st["draft"]["changes"], st["draft"]["summary"], st["draft"]["base_seq"]),
                             ("draft", 1, "移动 1 台", 1))
            self.assertEqual(self.ok(self.req("platform-admin", "GET", self.url("/preview?seq=1")))["source"], "version")
            self.assertEqual(self.req("platform-admin", "GET", self.url("/preview?seq=7")).status_code, 404)
        finally:
            self.su.execute("DELETE FROM device WHERE id = %s", (new,))

    def test_manual_pipes_survive_ledger_changes(self):
        """手画管道发布后设备清单变了（F3a）：少一台靠前的空压机、那台又回来而接口已接了别的管 → 看板仍是人发布的那份，好管道和拐点都在。"""
        base = self.ok(self.req("platform-admin", "GET", self.url("/export?source=auto")))
        pipes = [{k: p[k] for k in ("id", "from", "to", "medium") if k in p} for p in base["topology"]["pipes"]]
        c1, c2, c3 = (f"{ST_A}-c{i}" for i in (1, 2, 3))
        node = {a.get("device"): a["id"] for a in base["assets"]}
        of = {c: next(p for p in pipes if p["from"].split(":")[0] == node[c]) for c in (c1, c2, c3)}
        line = {of[c]["id"]: [[0, 0], [9, 0], [9, 9], [20, 9]] for c in (c1, c3)}
        new = {"id": "p-new", "from": of[c2]["from"], "to": of[c1]["to"], "medium": "air"}   # 2# 改接到 1# 原来的进口

        def look():
            with self.api._cache_lock:
                self.api._cache.clear()
            lay, _ = self.board()
            self.assertEqual(self.ok(self.req("platform-admin", "GET", self.url()))["source"], "db")
            self.assertEqual(lay["topology"].get("pipes_mode"), "manual")   # 没有整份退回自动图
            return {p["id"] for p in lay["topology"]["pipes"]}, set(lay["view2d"]["pipes"])

        def overlay(ps):
            return ov(topology={"pipes_mode": "manual", "pipes": ps}, views={"2d": {"nodes": {node[c3]: [100, 400]}, "pipes": line}})

        self.publish(overlay(pipes))
        ids = {p["id"] for p in pipes}
        self.assertEqual(look(), (ids, set(line)))
        self.su.execute("UPDATE device SET measures_device_id = NULL WHERE measures_device_id = %s", (self.dev["c1"],))
        self.su.execute("UPDATE device SET station_id = %s WHERE id = %s", (self.sid[ST_B], self.dev["c1"]))   # 1# 从这个站的清单里拿掉
        try:
            self.assertEqual(look(), (ids - {of[c1]["id"]}, {of[c3]["id"]}))
            self.publish(overlay([p for p in pipes if p is not of[c2]] + [new]))
            gone = {of[c1]["id"], of[c2]["id"]}
            self.assertEqual(look(), (ids - gone | {"p-new"}, {of[c3]["id"]}))
        finally:
            self.su.execute("UPDATE device SET station_id = %s WHERE id = %s", (self.sid[ST_A], self.dev["c1"]))
            self.su.execute("UPDATE device SET measures_device_id = %s WHERE code = %s", (self.dev["c1"], f"{ST_A}-m1"))
        self.assertEqual(look(), (ids - gone | {"p-new"}, {of[c3]["id"]}))   # 1# 回来：进口归后画的那根，图还是人发布的

    def test_customer_sees_platform_publisher_masked(self):
        self.publish(ov(), who="platform-admin")
        self.publish(rename(f"{ST_A}-c1", "x"), who="agent_demo")
        by = lambda who: [i["created_by"] for i in self.ok(self.req(who, "GET", self.url("/versions")))["items"]]   # noqa: E731
        self.assertEqual(by("viewer"), ["示例服务商管理员", "刻度云平台运维"])
        self.assertEqual(by("agent_demo")[0], "示例服务商管理员")
        self.assertNotEqual(by("platform-admin")[1], "刻度云平台运维")

    def test_customer_sees_draft_editor_masked(self):
        """自审必须修 1：草稿的「谁改的」按客户侧遮挡平台账号（状态接口；草稿接口第 1 轮起只给有写权限的人）。"""
        self.save(rename(f"{ST_A}-c1", "x"), who="platform-admin")
        pa = self.ok(self.req("platform-admin", "GET", self.url("/draft")))["by"]
        self.assertNotEqual(pa, "刻度云平台运维")
        self.assertEqual(self.ok(self.req("viewer", "GET", self.url()))["draft"]["by"], "刻度云平台运维")
        self.assertEqual(self.req("viewer", "GET", self.url("/draft")).status_code, 403)
        self.assertEqual(self.ok(self.req("agent_demo", "GET", self.url("/draft")))["by"], pa)   # 本服务商项目上的服务商看原名
        self.assertEqual(self.ok(self.req("agent_demo", "GET", self.url()))["draft"]["by"], pa)
        self.save(ov(), who="agent_demo")
        self.assertEqual(self.ok(self.req("viewer", "GET", self.url()))["draft"]["by"], "示例服务商管理员")

    def test_board_warning_unchanged_for_overlay_orphan(self):
        """自审建议 1：已发布的改动层只有孤儿项时，看板 layout_warning 仍为 None（改动层合并问题只给管理接口）；预览里有 info。"""
        self.publish(ov(assets={"hide": ["no-such-node"]}))
        self.assertIsNone(self.board()[0]["layout_warning"])
        p = self.ok(self.req("platform-admin", "GET", self.url("/preview?source=published")))
        self.assertIn(("info", "overlay_orphan"), {(i["level"], i["code"]) for i in p["issues"]})

    def test_board_can_edit_and_hints_only_for_editors(self):
        """PR-9a：看板布局 can_edit 只对能编辑这个站的人为真（平台、本服务商；演示账号、客户侧、巡查员为假）；layout_warning 只给
        can_edit 的人；编译提醒 issues 不下发。已发布的整份文档里有悬空引用（#132 Opus 老问题 1 的两处）：6 个角色的看板响应都不含。"""
        doc = {"schema": "newco.twin.site/2", "station": ST_A, "assets": [
            {"id": "c1", "template": "compressor.screw", "device": f"{ST_A}-c1", "part_of": "zz-foreign-b9"},
            {"id": "ws", "template": "zone.workshop", "name": "车间"}],
            "views": {"2d": {"nodes": {"c1": [100, 100], "ws": [300, 100], "zz-foreign-b7": [500, 100]}}}}
        v = self.publish(doc, mode="full")
        self.assertIn(("info", "ref_dangling"), {(i["level"], i["code"]) for i in v["issues"]})   # 发布时告诉一声（已自动去掉）
        for login, role in SIX:
            with self.subTest(role=role):
                r = self.req(login, "GET", f"/api/stations/{self.sid[ST_A]}/twin/layout")
                lay = self.ok(r)
                self.assertNotIn("zz-foreign", r.text)
                self.assertNotIn("issues", lay)
                self.assertEqual(lay["can_edit"], login in WRITERS)
                self.assertEqual(bool(lay["layout_warning"]), login in WRITERS)
        with mock.patch.object(self.authz, "READONLY_LOGINS", frozenset({"agent_demo"})):   # 演示账号：写权限降成只读
            self.assertFalse(self.ok(self.req("agent_demo", "GET", f"/api/stations/{self.sid[ST_A]}/twin/layout"))["can_edit"])

    def test_board_warning_only_for_editors_in_fallback_branches(self):
        """#140 Codex 第 1 轮必须修 3：已发布的版本画不出来的三条退回分支（编译错误、结构错误、设备全不在本站 → 整份退回自动图），
        看板 layout_warning 都只给 can_edit 的人，其他角色为 null；整份响应不带出错节点 id / 模板 / 类型。"""
        cases = (("编译错误", {"schema": "newco.twin.site/2", "assets": [{"id": "zzmark-a", "template": "zzmark.tpl"}]}, "处错误"),
                 ("结构错误", {"version": 1, "devices": [{"id": "zzmark-b", "type": "zzmark_type"}], "links": []}, "结构有误"),
                 ("设备全不在本站", {"version": 1, "devices": [{"id": "zzmark-c", "type": "compressor", "device": f"{ST_B}-m1"}], "links": []},
                  "设备都不在本站"))
        for i, (name, content, hint) in enumerate(cases, 1):
            with self.subTest(branch=name):
                with self.su.transaction():   # 直接插版本行：发布接口会拦（模拟模板被删 / 设备移站后旧版本画不出来）
                    vid = self.su.execute("INSERT INTO twin_layout_version (tenant_id, station_id, seq, mode, content) VALUES (%s, %s, %s, 'full', %s) "
                                          "RETURNING id", (self.tenant, self.sid[ST_A], i, json.dumps(content))).fetchone()[0]
                    self.su.execute("INSERT INTO twin_layout (station_id, tenant_id, published_id) VALUES (%s, %s, %s) "
                                    "ON CONFLICT (station_id) DO UPDATE SET published_id = EXCLUDED.published_id", (self.sid[ST_A], self.tenant, vid))
                with self.api._cache_lock:
                    self.api._cache.clear()
                for login, role in SIX:
                    r = self.req(login, "GET", f"/api/stations/{self.sid[ST_A]}/twin/layout")
                    lay = self.ok(r)
                    self.assertNotIn("zzmark", r.text, role)
                    self.assertNotIn(ST_B, r.text, role)
                    if login in WRITERS:
                        self.assertIn(hint, lay["layout_warning"], role)
                    else:
                        self.assertIsNone(lay["layout_warning"], role)

    def test_jsonb_bigger_than_text_is_413(self):
        """自审建议 2：紧凑 JSON 文本没超、库里 jsonb 存储超了 512 KB（库 CHECK）→ 413，不是 500。"""
        content = ov(views={"2d": {"notes": [{"at": [1, 1], "text": ""}] * 12000}})
        self.assertLess(len(json.dumps(content, separators=(",", ":")).encode()), 512 * 1024)
        self.assertGreater(self.su.execute("SELECT pg_column_size(%s::jsonb)", (json.dumps(content),)).fetchone()[0], 512 * 1024)
        for method, path, body in (("PUT", self.url("/draft"), {"draft_rev": 0, "mode": "overlay", "content": content}),
                                   ("POST", self.url("/import"), {"draft_rev": 0, "content": content})):
            r = self.req("platform-admin", method, path, json=body)
            self.assertEqual((r.status_code, r.json()["code"]), (413, "too_large"), path)

    def test_foreign_device_full_and_added_node_binding_422(self):
        """自审建议 4：整份 schema 2 / 旧格式里挂别站设备、改动层新加的节点绑别站测点 → 导入 / 发布 422（device_gone / point_gone error）。"""
        auto = self.ok(self.req("platform-admin", "GET", self.url("/export?source=auto")))
        auto["assets"].append({"id": "zz", "template": "generic.card", "device": f"{ST_B}-m1"})
        legacy = {"version": 1, "devices": [{"id": "c1", "type": "compressor", "device": f"{ST_A}-c1"},
                                            {"id": "x", "type": "compressor", "device": f"{ST_B}-m1"}], "links": []}
        added = ov(assets={"add": [{"id": "m-x", "template": "generic.card", "name": "x"}]}, bindings={"m-x": {"run": f"{ST_B}-m1:p_total"}})
        for name, content, code in (("schema2", auto, "device_gone"), ("legacy", legacy, "device_gone"), ("added", added, "point_gone")):
            with self.subTest(name=name):
                r = self.req("platform-admin", "POST", self.url("/import"), json={"draft_rev": self.rev(), "content": content})
                self.assertEqual(r.status_code, 422, r.text)
                self.assertIn(("error", code), {(i["level"], i["code"]) for i in r.json()["detail"]})
                self.save(content, mode="overlay" if name == "added" else "full")
                r = self.req("platform-admin", "POST", self.url("/publish"), json={"draft_rev": self.rev()})
                self.assertEqual(r.status_code, 422, r.text)
                self.assertIn(("error", code), {(i["level"], i["code"]) for i in r.json()["detail"]})
        self.assertEqual(self.su.execute("SELECT count(*) FROM twin_layout_version WHERE station_id = %s", (self.sid[ST_A],)).fetchone()[0], 0)

    # ---------- 第 1 轮评审 ----------
    def test_reader_never_sees_other_station_info(self):
        """Codex 第 1 轮必须修 1：草稿 / 版本原文可能含别站设备编码和名称（草稿暂存的、版本发布后设备移站的）。只读角色：草稿原文、
        导出草稿 / 当前版本 / 某一版 → 403；预览（草稿 / 已发布 / 当前 / 某一版）和状态里不出现别站编码和名称。能编辑的人照常拿原文和详情。"""
        foreign = {"version": 1, "devices": [{"id": "c1", "type": "compressor", "device": f"{ST_A}-c1"},
                                             {"id": "x", "type": "compressor", "device": f"{ST_B}-m1", "name": B_NAME}], "links": [["c1", "x"]]}
        broken = {"schema": "newco.twin.site/2", "assets": [{"id": f"{ST_B}-m1", "template": "no.such", "name": B_NAME}]}
        with self.su.transaction():   # 已发布的版本里有别站引用（直接插版本行：发布接口会拦，这里模拟发布后设备移了站）
            vid = self.su.execute("INSERT INTO twin_layout_version (tenant_id, station_id, seq, mode, content) VALUES (%s, %s, 1, 'full', %s) "
                                  "RETURNING id", (self.tenant, self.sid[ST_A], json.dumps(foreign))).fetchone()[0]
            self.su.execute("INSERT INTO twin_layout (station_id, tenant_id, published_id) VALUES (%s, %s, %s)", (self.sid[ST_A], self.tenant, vid))
        secret = (f"{ST_B}-m1", B_NAME)
        for draft, mode in ((foreign, "full"), (broken, "full")):
            self.save(draft, mode=mode)
            with self.subTest(draft=draft.get("schema", "legacy")):
                for who in ("demo-admin", "lab", "demo-operator", "viewer"):
                    for tail in ("/draft", "/export?source=draft", "/export?source=published", "/export?seq=1"):
                        r = self.req(who, "GET", self.url(tail))
                        self.assertEqual((r.status_code, r.json()["code"]), (403, "forbidden"), (who, tail))
                    for tail in ("", "/preview?source=draft", "/preview?source=published", "/preview", "/preview?seq=1", "/versions"):
                        text = self.ok(self.req(who, "GET", self.url(tail))) and self.req(who, "GET", self.url(tail)).text
                        for x in secret:
                            self.assertNotIn(x, text, (who, tail))
                p = self.ok(self.req("viewer", "GET", self.url("/preview?source=draft")))
                self.assertTrue(p["issues"])                                          # 只读角色仍看得到问题清单（界面设计 1.8）
                self.assertTrue(all(i.get("ref") is None for i in p["issues"]))
                from newco import api_admin_twin as T
                self.assertEqual(p["layout"]["layout_warning"], T.READER_PARTIAL if draft is foreign else T.READER_FALLBACK)
                full = self.req("platform-admin", "GET", self.url("/preview?source=draft")).text   # 能编辑的人：详情照给
                self.assertEqual(self.req("platform-admin", "GET", self.url("/draft")).json()["content"], draft)
                if draft is broken:
                    self.assertIn(f"{ST_B}-m1", full)

    def test_reader_layout_warning_never_raw(self):
        """Codex 第 2 轮必须修 1：仓库布局文件编译失败时，LayoutError 原文（含第一条编译错误，unknown_template 带节点 id）
        进了预览 layout.layout_warning。只读角色：预览和状态里的布局提示一律换成通用说明；能编辑的人照常看原文。"""
        import tempfile
        from pathlib import Path

        from newco import twin
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / self.tenant / f"{ST_A}.json"
            f.parent.mkdir()
            f.write_text(json.dumps({"schema": "newco.twin.site/2", "station": ST_A, "tenant": self.tenant,
                                     "assets": [{"id": f"{ST_B}-m1", "template": "no.such", "name": B_NAME}]}), encoding="utf-8")
            real = twin.load_layout
            with mock.patch.object(twin, "load_layout", lambda *a, **k: real(*a, config_dir=Path(tmp), **k)):
                full = self.ok(self.req("platform-admin", "GET", self.url("/preview?source=current")))
                self.assertIn(full["used"], ("auto", "default"))                     # 确实走到了仓库文件、编译失败退回
                self.assertIn(f"{ST_B}-m1", full["fallback"])                         # 能编辑的人：原文照给（fallback）
                self.assertNotIn(f"{ST_B}-m1", full["layout"]["layout_warning"])      # 布局本身同看板：只有通用说明（#132）
                board = json.dumps(self.board()[0], ensure_ascii=False)              # 看板（所有能看站的人）：不带原文（#132）
                self.assertEqual(self.board()[0]["layout_warning"], full["layout"]["layout_warning"])
                for x in (f"{ST_B}-m1", B_NAME, "no.such"):
                    self.assertNotIn(x, board)
                for who in ("demo-admin", "lab", "demo-operator", "viewer"):
                    for tail in ("/preview?source=current", "/preview", ""):
                        text = self.req(who, "GET", self.url(tail)).text
                        for x in (f"{ST_B}-m1", B_NAME, "no.such"):
                            self.assertNotIn(x, text, (who, tail))
                p = self.ok(self.req("viewer", "GET", self.url("/preview?source=current")))
                self.assertTrue(p["layout"]["layout_warning"])                        # 仍提示有问题（通用说明）
                self.assertEqual(p["layout"]["layout_warning"], p["fallback"])

    def _slow_row(self, delay=0.4):
        """写接口读到每站一行（加锁那次）后多停一会儿，让并发的另一个请求一定落在这段窗口里。"""
        from newco import api_admin_twin as T
        orig = T._row

        def slow(c, st, lock=False):
            out = orig(c, st, lock)
            if lock:
                time.sleep(delay)
            return out
        return mock.patch.object(T, "_row", slow)

    def _parallel(self, reqs):
        """几个请求各用自己的 TestClient、在屏障后同时发出。返回各自的响应（按 reqs 的顺序）。"""
        from fastapi.testclient import TestClient
        gate, out = threading.Barrier(len(reqs)), [None] * len(reqs)

        def run(i, who, method, path, body):
            cl = TestClient(self.api.app)
            gate.wait()
            out[i] = cl.request(method, path, cookies={self.auth.COOKIE: self.tokens[who]}, json=body)
        ts = [threading.Thread(target=run, args=(i, *r)) for i, r in enumerate(reqs)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(30)
        return out

    def test_concurrent_draft_save_one_wins(self):
        """Codex 第 1 轮必须修 2：同站两个请求带同一个 draft_rev 同时存草稿 → 一个 200、一个 409，草稿是赢的那一份（不被覆盖）。"""
        a, b = rename(f"{ST_A}-c1", "甲"), rename(f"{ST_A}-c1", "乙")
        with self._slow_row():
            ra, rb = self._parallel([("platform-admin", "PUT", self.url("/draft"), {"draft_rev": 0, "mode": "overlay", "content": a}),
                                     ("agent_demo", "PUT", self.url("/draft"), {"draft_rev": 0, "mode": "overlay", "content": b})])
        self.assertEqual(sorted((ra.status_code, rb.status_code)), [200, 409], (ra.text, rb.text))
        win = a if ra.status_code == 200 else b
        d = self.ok(self.req("platform-admin", "GET", self.url("/draft")))
        self.assertEqual((d["content"], d["draft_rev"]), (win, 1))
        self.assertEqual(len(self.audits("twin_layout.draft_save")), 1)

    def test_concurrent_version_writes_unique_seq(self):
        """并发生成版本（两个回滚、回滚 + 发布）：都完成（没有 500），seq 唯一且连续，当前发布的是后提交的那个。"""
        for name in ("一", "二"):
            self.publish(rename(f"{ST_A}-c1", name))
        with self._slow_row():
            rs = self._parallel([("platform-admin", "POST", self.url("/rollback"), {"seq": 1, "confirm": ST_A}),
                                 ("agent_demo", "POST", self.url("/rollback"), {"seq": 1, "confirm": ST_A})])
        self.assertEqual([r.status_code for r in rs], [201, 201], [r.text for r in rs])
        self.save(rename(f"{ST_A}-c1", "三"))
        with self._slow_row():
            rs = self._parallel([("platform-admin", "POST", self.url("/publish"), {"draft_rev": self.rev()}),
                                 ("agent_demo", "POST", self.url("/rollback"), {"seq": 2, "confirm": ST_A})])
        self.assertEqual([r.status_code for r in rs], [201, 201], [r.text for r in rs])
        seqs = [r[0] for r in self.su.execute("SELECT seq FROM twin_layout_version WHERE station_id = %s ORDER BY seq", (self.sid[ST_A],))]
        self.assertEqual(seqs, [1, 2, 3, 4, 5, 6])
        cur = self.su.execute("SELECT v.seq FROM twin_layout t JOIN twin_layout_version v ON v.id = t.published_id WHERE t.station_id = %s",
                              (self.sid[ST_A],)).fetchone()[0]
        self.assertEqual(cur, 6)

    def test_publish_while_board_computing_old_layout(self):
        """看板正在算旧布局（发布提交前读了库、提交后才写缓存）时发布：发布返回后看板读到的是新版本（_drop_cache 等那次算完再清）。"""
        orig, read, first = self.api._twin_compose, threading.Event(), [True]

        def slow(st, pick=None, conn=None):
            out = orig(st, pick, conn)
            if pick is None and conn is None and first[0]:   # 只拖慢第一次看板计算
                first[0] = False
                read.set()
                time.sleep(0.8)
            return out
        with mock.patch.object(self.api, "_twin_compose", slow):
            box = []
            t = threading.Thread(target=lambda: box.append(self._parallel([("platform-admin", "GET",
                                                                            f"/api/stations/{self.sid[ST_A]}/twin/layout", None)])[0]))
            t.start()
            self.assertTrue(read.wait(10))
            self.publish(rename(f"{ST_A}-c1", "新名字"))
            t.join(30)
            self.assertEqual(next(d for d in box[0].json()["devices"] if d.get("device") == f"{ST_A}-c1")["name"], "c1 号机")   # 旧的那次
            self.assertEqual(self.board()[1]["name"], "新名字")

    def test_malformed_overlay_draft_never_500(self):
        """Opus 第 1 轮建议 1：改动层各段类型不对（hide 是对象 / 数字、patch 是数组、add 是对象…）存成草稿后，状态 / 预览 / 发布 / 导入
        都不 500（合并时整段忽略记 overlay_bad，_evaluate 的隐藏 / 坐标统计也按空处理）。"""
        bads = (1, "x", True, [1], {"k": 1}, [[1]])
        paths = (("assets",), ("assets", "hide"), ("assets", "patch"), ("assets", "add"), ("bindings",), ("topology",),
                 ("topology", "pipes"), ("views",), ("views", "2d"), ("views", "2d", "nodes"), ("views", "3d"), ("views", "3d", "place"),
                 ("title",))
        for path in paths:
            for bad in bads:
                content = ov()
                d = content
                for k in path[:-1]:
                    d = d.setdefault(k, {})
                d[path[-1]] = bad
                with self.subTest(path=".".join(path), bad=bad):
                    self.save(content)
                    for method, tail, body in (("GET", "", None), ("GET", "/preview?source=draft", None),
                                               ("POST", "/import", {"draft_rev": self.rev(), "content": content, "check_only": True}),
                                               ("POST", "/publish", {"draft_rev": self.rev()})):
                        r = self.req("platform-admin", method, self.url(tail), json=body)
                        self.assertLess(r.status_code, 500, (tail, r.text[:300]))
                    self.wipe()

    def test_drafts_never_reach_board(self):
        """草稿 / 导入不影响看板：只有发布才变。"""
        self.save(rename(f"{ST_A}-c1", "草稿名"))
        self.assertEqual(self.board()[1]["name"], "c1 号机")
        self.assertEqual(json.dumps(self.board()[0]).count("草稿名"), 0)


if __name__ == "__main__":
    unittest.main()
