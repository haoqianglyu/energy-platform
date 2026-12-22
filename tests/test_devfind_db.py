"""P2-11b 找设备接口 GET /api/sites/{site}/devices/find：越权（6 个角色 + AI 巡检账号）、跨站不泄漏、已移出的不返回、
开关关 404、产品模块闸 / 年费许可闸、q 校验，以及从库里取清单（别名、区域路径、类型名）后的排序和歧义判断。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_devfind_db

库用例要 TEST_DB_DSN（CI 的 python-tests 有临时库），没设时跳过。自己建两个站（借演示站的租户和组织节点），用完删掉；
接口走 newco_api 账号的连接池（同时验证现有授权够用：找设备只读 device / device_alias / station_area / device_model / device_brand）。
"""
import os
import unittest
import uuid
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import authz

DSN = os.environ.get("TEST_DB_DSN")
NOT_PLATFORM = ("agent_demo", "demo-admin", "east", "demo-operator", "viewer", "ai-agent")   # 服务商、租户管理员、管理员、运维员、巡查员、AI 巡检
URL = "/api/sites/{site}/devices/find"


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class DevFindDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool

        from newco import auth
        cls.auth = auth
        cls._flag = os.environ.get("AI_CHAT")
        os.environ["AI_CHAT"] = "1"
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=4, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.stations, cls.tokens = [], {}
        cls.addClassCleanup(cls._finish)
        cls.q = staticmethod(lambda sql, *a: cls.su.execute(sql, a).fetchone())
        for login in ("platform-admin", "ai-chat", *NOT_PLATFORM):
            tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                           "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (auth.token_hash(tok), login))
            cls.tokens[login] = tok
        cls.tenant, cls.ou = cls.q("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'")
        cls.agent_a = cls.q("SELECT agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id "
                            "WHERE u.login = 'agent_demo' AND s.role = 'agent_admin' LIMIT 1")[0]
        # 本站：1 号楼 / 3 号车间里两台空压机（一台有别名「老二」）和一台水泵；一台已移出的 3 号空压机（别名「老三」）
        cls.a = cls.station()
        top = cls.area(cls.a, "1号楼")
        ws = cls.area(cls.a, "3号车间", top)
        cls.ac1 = cls.dev(cls.a, "ac-1", "1号空压机", "compressor", area=ws, model="GA37")
        cls.ac2 = cls.dev(cls.a, "ac-2", "2号空压机", "compressor", area=ws, model="GA37")
        cls.pump = cls.dev(cls.a, "pump-1", "冷却水泵", "pump", area=ws)
        cls.gone = cls.dev(cls.a, "ac-3", "3号空压机", "compressor", status="retired")
        cls.alias(cls.ac2, "老二")
        cls.alias(cls.gone, "老三")
        # 别站：同名的 2 号空压机、别名「老五」
        cls.b = cls.station()
        cls.other = cls.dev(cls.b, "ac-2", "2号空压机", "compressor")
        cls.alias(cls.other, "老五")

    @classmethod
    def _finish(cls):
        try:
            if cls.stations:
                cls.su.execute("DELETE FROM point WHERE device_id IN (SELECT id FROM device WHERE station_id = ANY(%s))", (cls.stations,))
                cls.su.execute("DELETE FROM device WHERE station_id = ANY(%s)", (cls.stations,))
                cls.su.execute("DELETE FROM station_area WHERE station_id = ANY(%s)", (cls.stations,))
                cls.su.execute("DELETE FROM station_license WHERE station_id = ANY(%s)", (cls.stations,))
                cls.su.execute("DELETE FROM station WHERE id = ANY(%s)", (cls.stations,))
        finally:
            cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
            if cls._flag is None:
                os.environ.pop("AI_CHAT", None)
            else:
                os.environ["AI_CHAT"] = cls._flag
            api.pool = cls._orig
            cls.pool.close()
            cls.su.close()

    # ---------- 造数据 ----------
    @classmethod
    def station(cls):
        code = f"zz-df-{uuid.uuid4().hex[:8]}"
        sid = cls.q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, '测试站·找设备', %s) "
                    "RETURNING id", cls.tenant, cls.ou, code, cls.agent_a)[0]
        cls.stations.append(sid)
        return {"id": sid, "code": code}

    @classmethod
    def area(cls, st, name, parent=None):
        return cls.q("INSERT INTO station_area (station_id, parent_id, name) VALUES (%s, %s, %s) RETURNING id", st["id"], parent, name)[0]

    @classmethod
    def dev(cls, st, code, name, dtype, area=None, status="active", model=None):
        kind = "compressor" if dtype == "compressor" else "other"
        return cls.q("INSERT INTO device (tenant_id, station_id, code, name, kind, device_type, managed_by, status, area_id, model) "
                     "VALUES (%s, %s, %s, %s, %s, %s, 'db', %s, %s, %s) RETURNING id",
                     cls.tenant, st["id"], code, name, kind, dtype, status, area, model)[0]

    @classmethod
    def alias(cls, did, alias, source="manual"):
        cls.su.execute("INSERT INTO device_alias (device_id, alias, source) VALUES (%s, %s, %s)", (did, alias, source))

    def req(self, who, site, q="老二", headers=None):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        if who:
            cl.cookies.set(self.auth.COOKIE, self.tokens[who])
        return cl.get(URL.format(site=site), params={} if q is None else {"q": q}, headers=headers)

    def find(self, q, st=None):
        r = self.req("platform-admin", (st or self.a)["code"], q)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def visible(self, login):
        with self.pool.connection() as c:
            uid = c.execute("SELECT id FROM users WHERE login = %s", (login,)).fetchone()[0]
            return set(authz.load(c, {"id": uid, "login": login}).stations)

    # ---------- 权限 ----------
    def test_only_platform_admin(self):
        """问答只给平台用（规划 P2-12a 拍板），找设备同一条边界：服务商、客户侧四个角色、AI 巡检账号对自己看得见的站也 403，
        对看不见的站同样 403（不先暴露站在不在）；未登录 401；平台管理员 200。"""
        lab = {"code": "st-lab-01", "id": self.q("SELECT id FROM station WHERE code = 'st-lab-01'")[0]}
        demo = {"code": "st-demo-01", "id": self.q("SELECT id FROM station WHERE code = 'st-demo-01'")[0]}
        for who in NOT_PLATFORM:
            vis = self.visible(who)
            seen = [st for st in (self.a, demo, lab) if st["id"] in vis]
            self.assertTrue(seen, f"{who} 至少要看得见一个被测的站，才能说明「看得见也 403」")
            for st in (self.a, demo, lab):
                for site in (st["code"], str(st["id"])):
                    with self.subTest(who=who, site=site):
                        r = self.req(who, site)
                        self.assertEqual((r.status_code, r.json()["code"]), (403, "forbidden"))
            for q in (None, "冷" * 41, "冷" * 201):                        # q 不对也是先 403
                self.assertEqual(self.req(who, self.a["code"], q=q).status_code, 403)
        self.assertEqual(self.req(None, self.a["code"]).status_code, 401)
        for site in (self.a["code"], str(self.a["id"])):
            r = self.req("platform-admin", site)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual([c["device_id"] for c in r.json()["candidates"]], [self.ac2])
        r = self.req("platform-admin", "zz-df-no-such-site")
        self.assertEqual(r.status_code, 404)

    def test_platform_reader_allowed(self):
        """P2-12b 放宽：platform_reader 登记的全站只读账号（ai-chat）能调，任何站（不用 user_scopes 授权）；
        产品模块闸、年费许可闸照旧；普通只读账号（巡查员、只读演示账号）仍 403；开关关 404。"""
        hdr = {"X-Chat-Task": "1"}
        for site in (self.a["code"], str(self.a["id"])):
            r = self.req("ai-chat", site, headers=hdr)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual([c["device_id"] for c in r.json()["candidates"]], [self.ac2])
        self.assertEqual([c["device_id"] for c in self.req("ai-chat", self.b["code"], "老五", headers=hdr).json()["candidates"]],
                         [self.other])
        for who in ("viewer", "demo-admin"):
            r = self.req(who, self.a["code"])
            self.assertEqual((r.status_code, r.json()["code"]), (403, "forbidden"))
        lid = self.q("INSERT INTO station_license (station_id, kind, starts_on, products) VALUES (%s, 'internal', current_date, '{energy}') "
                     "RETURNING id", self.b["id"])[0]
        try:
            with mock.patch.dict(os.environ, {"PRODUCT_ENFORCE": "1"}):
                r = self.req("ai-chat", self.b["code"], headers=hdr)
                self.assertEqual((r.status_code, r.json()["code"]), (403, "product_not_enabled"))
        finally:
            self.su.execute("DELETE FROM station_license WHERE id = %s", (lid,))
        with mock.patch.dict(os.environ, {"LICENSE_ENFORCE": "1"}):
            self.assertEqual(self.req("ai-chat", self.b["code"], headers=hdr).status_code, 402)
        with mock.patch.dict(os.environ, {"AI_CHAT": "0"}):
            self.assertEqual(self.req("ai-chat", self.a["code"], headers=hdr).status_code, 404)

    def test_flag_off_404(self):
        """AI_CHAT=0：所有人（含平台管理员）一律 404，q 缺失 / 不合格、站不存在也是 404；未登录仍 401（全局会话鉴权在前）。"""
        with mock.patch.dict(os.environ, {"AI_CHAT": "0"}):
            for who in ("platform-admin", *NOT_PLATFORM):
                for site, q in ((self.a["code"], "老二"), (self.b["code"], None), ("zz-df-no-such-site", " "), (self.a["code"], "冷" * 41),
                                (self.a["code"], "冷" * 201)):
                    with self.subTest(who=who, site=site, q=q):
                        r = self.req(who, site, q)
                        self.assertEqual((r.status_code, r.json()["code"]), (404, "not_found"))
            self.assertEqual(self.req(None, self.a["code"]).status_code, 401)

    def test_q_validation(self):
        for q in (None, "", "   ", "冷" * 41, "冷" * 201, "的"):
            with self.subTest(q=q):
                r = self.req("platform-admin", self.a["code"], q)
                self.assertEqual((r.status_code, r.json()["code"]), (422, "validation_failed"))
        self.assertEqual(self.req("platform-admin", self.a["code"], "冷" * 40).status_code, 200)

    def test_gates(self):
        """同问答：过产品模块闸（诊断报告 = 设备运维）和年费许可闸。"""
        lid = self.q("INSERT INTO station_license (station_id, kind, starts_on, products) VALUES (%s, 'internal', current_date, '{energy}') "
                     "RETURNING id", self.b["id"])[0]
        with mock.patch.dict(os.environ, {"PRODUCT_ENFORCE": "1"}):
            r = self.req("platform-admin", self.b["code"])
            self.assertEqual((r.status_code, r.json()["code"]), (403, "product_not_enabled"))
        self.su.execute("DELETE FROM station_license WHERE id = %s", (lid,))
        with mock.patch.dict(os.environ, {"LICENSE_ENFORCE": "1"}):     # 没有许可行的站 = 已停
            r = self.req("platform-admin", self.b["code"])
            self.assertEqual(r.status_code, 402)

    # ---------- 结果 ----------
    def test_alias_area_type_from_db(self):
        out = self.find("老二")
        self.assertEqual(out, {"status": "unique", "candidates": [{
            "device_id": self.ac2, "code": "ac-2", "name": "2号空压机", "type_name": "空压机", "area": ["1号楼", "3号车间"],
            "aliases": ["老二"], "score": 1.0, "reasons": [{"field": "alias", "match": "exact", "text": "老二"}]}]})
        out = self.find("3号车间的空压机")
        self.assertEqual(out["status"], "ambiguous")
        self.assertEqual([c["device_id"] for c in out["candidates"]][:2], [self.ac1, self.ac2])
        self.assertEqual(self.find("二号空压机")["candidates"][0]["device_id"], self.ac2)
        self.assertEqual(self.find("lqsb")["candidates"][0]["device_id"], self.pump)       # 冷却水泵的首字母
        self.assertEqual(self.find("lengqueshuibeng")["candidates"][0]["device_id"], self.pump)
        self.assertEqual(self.find("GA37")["status"], "ambiguous")                         # 两台同型号

    def test_type_only_and_its_meter(self):
        """只有一台水泵、另有计量它的电表：说「水泵」直接认水泵，不列电表；实时接口的电表卡片带 measures（不只空压机），问答据此取数。
        计量对象指到别站的不带出来。"""
        st = self.station()
        pump = self.dev(st, "p-1", "冷却水泵", "pump")
        meter = self.dev(st, "m-1", "冷却水泵电表", "power_meter")
        stray = self.dev(st, "m-2", "照明电表", "power_meter")
        for did, target in ((meter, pump), (stray, self.other)):
            self.su.execute("UPDATE device SET measures_device_id = %s WHERE id = %s", (target, did))
            self.su.execute("INSERT INTO point (tenant_id, device_id, key, unit) VALUES (%s, %s, 'p_total', 'kW')", (self.tenant, did))
        for q, want in (("水泵", pump), ("那台水泵", pump), ("水泵电表", meter)):
            with self.subTest(q=q):
                out = self.find(q, st)
                self.assertEqual((out["status"], out["candidates"][0]["device_id"]), ("unique", want))
        self.assertEqual([c["device_id"] for c in self.find("水泵", st)["candidates"]], [pump])
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        cl.cookies.set(self.auth.COOKIE, self.tokens["platform-admin"])
        r = cl.get("/api/realtime", params={"station_id": st["id"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual({d["code"]: (d["machine"], d["measures"]) for d in r.json()["devices"]},
                         {"m-1": (None, {"code": "p-1", "name": "冷却水泵"}), "m-2": (None, None)})

    def test_learned_alias_counts(self):
        self.assertEqual(self.find("东边那台")["status"], "none")
        self.alias(self.ac1, "东边那台", "learned")
        try:
            out = self.find("东边那台")
            self.assertEqual((out["status"], out["candidates"][0]["device_id"]), ("unique", self.ac1))
        finally:
            self.su.execute("DELETE FROM device_alias WHERE device_id = %s AND alias = '东边那台'", (self.ac1,))

    def test_retired_and_other_station_never_returned(self):
        """已移出的设备（连同它的别名）不返回；别站的设备、别名不出现在本站结果里，反过来也一样。"""
        for q in ("老三", "3号空压机", "ac-3", "老五", "空压机", "2号空压机", "kyj"):
            with self.subTest(q=q):
                ids = {c["device_id"] for c in self.find(q)["candidates"]}
                self.assertFalse(ids & {self.gone, self.other}, ids)
        self.assertEqual(self.find("老三")["status"], "none")
        self.assertEqual(self.find("老五")["status"], "none")
        out = self.find("2号空压机", self.b)
        self.assertEqual([c["device_id"] for c in out["candidates"]], [self.other])
        self.assertEqual(self.find("老二", self.b)["status"], "none")
