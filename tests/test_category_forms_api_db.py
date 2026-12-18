"""P2-03b 按表单族校验、测点计量对象可写（开关 CATEGORY_FORMS）：类别接口带出新列、新建型号 / 发布点表 / 配入按表单族校验、
PATCH /api/admin/config-devices/{id}/points/{key}，以及开关关时旧接口响应不变。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_category_forms_api_db

不连库的用例直接跑；库用例要 TEST_DB_DSN，每个用例在 force_rollback 的事务里跑，接口走同一条连接（SET ROLE newco_api，
同时验证 99zu 给的授权够用），跑完整体回滚。
"""
import contextlib
import json
import os
import unittest
import uuid
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import api_admin, category_forms, monitor
from newco.errors import ApiError

DSN = os.environ.get("TEST_DB_DSN")
BASELINE = os.path.join(os.path.dirname(__file__), "fixtures", "category-forms-off.json")
OLD_CAT_KEYS = {"code", "name", "group_name", "role", "legacy_kind", "sort", "status", "locked", "model_count"}
NEW_CAT_KEYS = {"form_kind", "model_scope", "spec_schema"}
CUSTOMER_SIDE = ("demo-admin", "east", "demo-operator", "viewer", "ai-agent")
THERMO_POINTS = [{"key": k, "addr": i, "type": "uint16", "unit": u} for i, (k, u) in
                 enumerate((("temp_c", "°C"), ("room_sp_c", "°C"), ("on_off", ""), ("hvac_mode", ""), ("fan_speed", "")))]


def env(on: bool):
    return mock.patch.dict(os.environ, {"CATEGORY_FORMS": "1" if on else "0", "PROJECT_DEVICE_CONFIG": "1"})


class PureTest(unittest.TestCase):
    def test_model_issues(self):
        mi = category_forms.model_issues
        self.assertEqual(len(mi("meter", {})), 2)
        self.assertEqual(mi("meter", {"phase": "3P", "ext_ct": False}), [])
        self.assertEqual(len(mi("meter", {"phase": "2P", "ext_ct": 1})), 2)
        for bad in (None, [1], [5, 1], [0, True], "0-10"):
            self.assertEqual(len(mi("sensor", {"range": bad})), 1, bad)
        self.assertEqual(mi("sensor", {"range": [0, 1.6]}), [])
        self.assertEqual(mi("device", {}) + mi("thermostat", None) + mi("gateway", {}), [])

    def test_assign_rules_without_db(self):
        """不碰区域、计量对象的规则不查库（c = None）。"""
        av = lambda fk, form, rated=None, gw=None: category_forms.assign_values(None, fk, form, rated, 1, gw)   # noqa: E731
        cases = [("meter", {}, None, "接线方式"), ("meter", {"wiring": "3P4W"}, {"phase": "1P"}, "1P2W"),
                 ("meter", {"wiring": "3P4W"}, {"ext_ct": True}, "变比"), ("meter", {"wiring": "1P2W", "ct_ratio": 40}, {"ext_ct": False}, "不收 ct_ratio"),
                 ("meter", {"wiring": "1P2W", "access": "rs485"}, {}, "不收 access"), ("gateway", {"area_id": 1}, None, "不收 area_id"),
                 ("thermostat", {}, None, "房间"), ("sensor", {}, None, "接入方式"), ("sensor", {"access": "lora_node"}, None, "哪台设备"),
                 ("sensor", {"access": "lora_direct"}, None, "LoRa 直连的传感器要选网关"),
                 ("sensor", {"access": "rs485"}, None, "网关"), ("sensor", {"access": "ai_channel"}, None, "哪台设备"),
                 ("device", {"measures_device_id": 3}, None, "不收 measures_device_id")]
        for fk, form, rated, msg in cases:
            with self.subTest(fk=fk, form=form), self.assertRaises(ApiError) as e:
                av(fk, form, rated)
            self.assertEqual((e.exception.status_code, e.exception.code), (422, "config_invalid"))
            self.assertIn(msg, e.exception.detail)
        self.assertEqual(av("meter", {"wiring": "3P4W", "ct_ratio": 40}, {"phase": "3P", "ext_ct": True}),
                         {"rated": {"wiring": "3P4W", "ct_ratio": 40}})
        self.assertEqual(av("device", {}), {})
        # LoRa 两种接入 12/18 放开：直连要网关（有了网关再往下查测的设备），挂节点下的不接网关
        for form, gw, msg in (({"access": "lora_direct"}, "gw-1", "哪台设备"), ({"access": "lora_node"}, "gw-1", "挂在 LoRa 节点下的传感器不直接接网关")):
            with self.subTest(form=form), self.assertRaises(ApiError) as e:
                av("sensor", form, None, gw)
            self.assertIn(msg, e.exception.detail)
        self.assertEqual(av("meter", {"wiring": "1P2W", "ct_ratio": 40}, {}), {"rated": {"wiring": "1P2W", "ct_ratio": 40}})   # 没填 ext_ct
        # 接入方式和总线驱动要对得上：LoRa 直连只能选 LoRaWAN 总线，直连 485 不能选 LoRaWAN 总线
        bd = lambda form, drv: category_forms.assign_values(None, "sensor", form, None, 1, "gw-1", drv)   # noqa: E731
        for form, drv, msg in (({"access": "lora_direct", "measures_device_id": None}, "modbus_rtu", "LoRa 直连要选 LoRaWAN 总线"),
                               ({"access": "rs485"}, "lorawan_ug65", "直连 485 不能选 LoRaWAN 总线")):
            with self.subTest(drv=drv), self.assertRaises(ApiError) as e:
                bd(form, drv)
            self.assertIn(msg, e.exception.detail)
        for form, drv in (({"access": "lora_direct"}, "lorawan_ug65"), ({"access": "rs485"}, "modbus_rtu")):
            with self.subTest(ok=drv), self.assertRaises(ApiError) as e:
                bd(form, drv)
            self.assertIn("哪台设备", e.exception.detail)                           # 驱动对得上：往下走到「测哪台」

    def test_admin_me_features(self):
        """关时 features 没有 category_forms 这个键（一字不差），开时是 true。"""
        class P:
            def admin_me(self):
                return {"caps": {}}

        @contextlib.contextmanager
        def conn():
            yield None
        with mock.patch.object(api_admin.A.pool, "connection", conn), mock.patch.object(api_admin.authz, "principal", lambda c, r: P()):
            with env(False):
                off = api_admin.admin_me(None)
            with env(True):
                on = api_admin.admin_me(None)
        self.assertEqual(set(off["features"]), {"project_device_config", "energy_config", "ai_chat", "model_spec", "project_stage_flow"})   # ai_chat 来自 #151、model_spec 来自 #159，关时也有键
        self.assertIs(on["features"].pop("category_forms"), True)
        self.assertEqual(on, off)

    def test_point_name_follows_flag(self):
        with env(False):
            self.assertEqual(monitor.point_name("room_sp_c", None), "room_sp_c")
        with env(True):
            self.assertEqual(monitor.point_name("room_sp_c", None), "房间设定温度")
            self.assertEqual(monitor.point_name("room_sp_c", "设定"), "设定")

    def test_new_endpoint_documented(self):
        op = api.app.openapi()["paths"]["/api/admin/config-devices/{device_id}/points/{key}"]["patch"]
        perm = op["x-permission"]
        self.assertEqual((perm["feature"], perm["write"], perm["roles"]), ("devices", True, ["platform_admin", "agent_admin"]))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class FlagOffBaselineDbTest(unittest.TestCase):
    def test_matches_pre_03b_baseline(self):
        """开关关：类别新建 / 修改（含显式 null 的新字段 422、跨网关改角色）、型号新建 / 修改 / 发布、成功配入、配入带 form（含 null）422、
        /api/admin/me 的响应，以及类别 / 型号 / 点表 / 设备 / 测点 / 台账 / 审计的库写入，和 P2-03b 之前的代码（新基底 b85a018）
        跑出来的基线逐条相同（基线怎么生成见 tests/category_forms_off_scenario.py）。"""
        import psycopg

        from tests.category_forms_off_scenario import run
        with open(BASELINE, encoding="utf-8") as f:
            base = json.load(f)
        with psycopg.connect(DSN, autocommit=True) as su:
            got = run(su)
        self.assertEqual(len(got), len(base))
        for b, g in zip(base, got):
            with self.subTest(call=b[:2]):
                self.assertEqual(g, b)


    def test_thermostat_code_locked_when_off(self):
        """开关关、执行过温控器种子：改 room_thermostat 的编码 → 409（裁定：保护种子行能被回滚 / 撤种子认出来），库里不变。
        不进基线对照：基线代码没有这条保护，而这一行只有种子会建。"""
        import psycopg
        from fastapi.testclient import TestClient

        from newco import auth
        from tests.test_category_forms import _strip_tx
        from tests.test_model_spec_db import _OnePool
        seed = os.path.join(os.path.dirname(__file__), "..", "deploy", "db", "seed", "room-thermostat.sql")
        with psycopg.connect(DSN, autocommit=True) as su, su.transaction(force_rollback=True), \
                mock.patch.object(api, "pool", _OnePool(su)), env(False):
            with open(seed, encoding="utf-8") as f:
                su.execute(_strip_tx(f.read()))                                  # 执行种子（去掉自带的 BEGIN / COMMIT，随外层回滚）
            tok = auth.new_token()
            su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                       "FROM users WHERE login = 'platform-admin'", (auth.token_hash(tok),))
            cl = TestClient(api.app)
            cl.cookies.set(auth.COOKIE, tok)
            r = cl.patch("/api/admin/models/categories/room_thermostat", json={"code": "room_thermostat_new"})
            self.assertEqual((r.status_code, r.json()["code"]), (409, "conflict"), r.text)
            self.assertEqual(cl.patch("/api/admin/models/categories/room_thermostat", json={"name": "温控器"}).status_code, 200)
            self.assertEqual(su.execute("SELECT form_kind FROM device_category WHERE code = 'room_thermostat'").fetchone(), ("thermostat",))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class CategoryFormsApiDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg

        from newco import auth
        cls.auth = auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)

    def setUp(self):
        from tests.test_model_spec_db import _OnePool
        tx = self.su.transaction(force_rollback=True)
        tx.__enter__()
        self.addCleanup(tx.__exit__, None, None, None)
        p = mock.patch.object(api, "pool", _OnePool(self.su))
        p.start()
        self.addCleanup(p.stop)
        self.tokens = {}
        for login in ("platform-admin", "agent_demo", *CUSTOMER_SIDE):
            tok = self.auth.new_token()
            self.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                            "FROM users WHERE login = %s", (self.auth.token_hash(tok), login))
            self.tokens[login] = tok
        self.agent_a = self.q("SELECT agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id "
                              "WHERE u.login = 'agent_demo' AND s.role = 'agent_admin' LIMIT 1")[0]
        self.agent_b = self.q("INSERT INTO agent (code, name) VALUES (%s, '测试代理乙') RETURNING id", f"zz-cf-{uuid.uuid4().hex[:6]}")[0]
        self.tenant, self.ou = self.q("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'")
        self.brand = self.q("SELECT id FROM device_brand WHERE status = 'active' ORDER BY id LIMIT 1")[0]

    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def req(self, who, method, path, **kw):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        if who:
            cl.cookies.set(self.auth.COOKIE, self.tokens[who])
        return cl.request(method, path, **kw)

    def ok(self, r, status=200):
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def bad(self, r, status, text=None):
        self.assertEqual(r.status_code, status, r.text)
        if text:
            self.assertIn(text, str(r.json()["detail"]))

    def station(self, agent=None):
        return self.q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, '测试站·表单族', %s) RETURNING id",
                      self.tenant, self.ou, f"zz-cf-{uuid.uuid4().hex[:8]}", agent or self.agent_a)[0]

    def dev(self, sid, code, kind="other", status="active"):
        return self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, status, managed_by) VALUES (%s, %s, %s, %s, %s, %s, 'db') "
                      "RETURNING id", self.tenant, sid, code, "测试 " + code, kind, status)[0]

    def model(self, cat, rated="{}", status="active"):
        return self.q("INSERT INTO device_model (category_code, brand_id, model_no, rated, status) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                      cat, self.brand, f"ZZ-{uuid.uuid4().hex[:8]}", rated, status)[0]

    def thermo_cat(self):
        self.su.execute("INSERT INTO device_category (code, name, role, legacy_kind, form_kind) "
                        "VALUES ('zz_thermo', 'zz 温控器', 'asset', 'other', 'thermostat')")
        return "zz_thermo"

    # ---------- 开关关：旧接口不变 ----------
    def test_flag_off_unchanged(self):
        """开关关：类别列表 / 新建 / 修改的响应只有原来的 9 个字段，值和开关开时去掉新字段后相同；带新字段 → 422；
        新校验不做（电表型号不填相数照样建）；配入带 form → 422；测点接口 404；/api/admin/me 没有 category_forms。"""
        with env(False):
            made = self.ok(self.req("platform-admin", "POST", "/api/admin/models/categories",
                                    json={"code": "zz_gw", "name": "zz 网关", "role": "gateway"}), 201)
            patched = self.ok(self.req("platform-admin", "PATCH", "/api/admin/models/categories/zz_gw", json={"name": "zz 网关 2"}))
            lst = self.ok(self.req("platform-admin", "GET", "/api/admin/models/categories"))
            with env(True):
                lst_on = self.ok(self.req("platform-admin", "GET", "/api/admin/models/categories"))
            for body in ({"form_kind": "sensor"}, {"model_scope": "agent"}, {"spec_schema": []}):
                self.bad(self.req("platform-admin", "PATCH", "/api/admin/models/categories/zz_gw", json=body), 422, "Extra inputs are not permitted")
            self.ok(self.req("platform-admin", "POST", "/api/admin/models",
                             json={"category_code": "power_meter", "brand_id": self.brand, "model_no": f"ZZ-{uuid.uuid4().hex[:6]}"}), 201)
            sid = self.station()
            self.bad(self.req("platform-admin", "POST", f"/api/admin/projects/{sid}/config-devices",
                              json={"model": {"model_id": self.model("power_meter")}, "code": "zz-m", "name": "m", "form": {"wiring": "1P2W"}}),
                     422, "Extra inputs are not permitted")
            self.bad(self.req("platform-admin", "PATCH", "/api/admin/config-devices/1/points/p_total", json={"measures_device_id": None}), 404)
            me = self.ok(self.req("platform-admin", "GET", "/api/admin/me"))
        self.assertNotIn("category_forms", me["features"])
        self.assertEqual(made, {"code": "zz_gw", "name": "zz 网关", "group_name": "", "role": "gateway", "legacy_kind": "other", "sort": 0,
                                "status": "active", "locked": False, "model_count": 0})   # 新建的响应和 P2-03b 之前逐字段相同
        for item in lst["items"] + [made, patched]:
            self.assertEqual(set(item), OLD_CAT_KEYS)
        self.assertEqual(self.q("SELECT form_kind FROM device_category WHERE code = 'zz_gw'"), ("gateway",))   # 关着也按角色写
        self.assertEqual([{k: v for k, v in i.items() if k not in NEW_CAT_KEYS} for i in lst_on["items"]], lst["items"])
        self.assertEqual({i["code"]: i["form_kind"] for i in lst_on["items"]}["power_meter"], "meter")
        self.assertEqual(set(lst_on["items"][0]), OLD_CAT_KEYS | NEW_CAT_KEYS)

    # ---------- 类别 ----------
    def test_category_form_kind_rules(self):
        with env(True):
            r = self.ok(self.req("platform-admin", "POST", "/api/admin/models/categories",
                                 json={"code": "zz_s", "name": "zz 传感", "role": "acq", "form_kind": "sensor", "model_scope": "agent",
                                       "spec_schema": [{"key": "range_bar", "name": "量程", "unit": "bar", "required": True}]}), 201)
            self.assertEqual((r["form_kind"], r["model_scope"], r["spec_schema"][0]["unit"]), ("sensor", "agent", "bar"))
            self.assertEqual(self.ok(self.req("platform-admin", "POST", "/api/admin/models/categories",
                                              json={"code": "zz_d", "name": "zz", "role": "asset"}), 201)["form_kind"], "device")
            self.bad(self.req("platform-admin", "POST", "/api/admin/models/categories",
                              json={"code": "zz_t", "name": "zz", "role": "asset", "form_kind": "thermostat"}), 422)
            self.bad(self.req("platform-admin", "POST", "/api/admin/models/categories",
                              json={"code": "zz_g", "name": "zz", "role": "gateway", "form_kind": "device"}), 400, "网关")
            self.bad(self.req("platform-admin", "PATCH", "/api/admin/models/categories/zz_s", json={"form_kind": "thermostat"}), 422)
            self.bad(self.req("agent_demo", "PATCH", "/api/admin/models/categories/zz_s", json={"form_kind": "meter"}), 403)
            self.assertEqual(self.ok(self.req("platform-admin", "PATCH", "/api/admin/models/categories/zz_s",
                                              json={"form_kind": "meter"}))["form_kind"], "meter")
            code = self.thermo_cat()
            for body in ({"form_kind": "device"}, {"role": "gateway"}, {"code": "zz_thermo2"}):
                self.bad(self.req("platform-admin", "PATCH", f"/api/admin/models/categories/{code}", json=body), 409, "温控器")
            self.assertEqual(self.ok(self.req("platform-admin", "PATCH", f"/api/admin/models/categories/{code}", json={"name": "温控"}))
                             ["form_kind"], "thermostat")
            self.model("power_meter")                                              # 有型号引用 → locked
            self.bad(self.req("platform-admin", "PATCH", "/api/admin/models/categories/power_meter", json={"form_kind": "device"}),
                     409, "已被型号引用")                                     # 锁定的类别不能改表单族
        with env(False):   # 开关关时改角色跨网关：表单族跟着换（不进响应）
            self.ok(self.req("platform-admin", "PATCH", "/api/admin/models/categories/zz_d", json={"role": "gateway"}))
        self.assertEqual(self.q("SELECT form_kind FROM device_category WHERE code = 'zz_d'"), ("gateway",))
        acts = self.su.execute("SELECT detail FROM audit_log WHERE action LIKE 'model.category_%%' AND detail::text LIKE '%%zz_s%%' "
                               "ORDER BY id").fetchall()
        self.assertEqual([a[0].get("form_kind") or a[0]["after"].get("form_kind") for a in acts], ["sensor", "meter"])

    # ---------- 型号、发布 ----------
    def test_model_create_and_publish_checks(self):
        def create(cat, rated):
            return self.req("platform-admin", "POST", "/api/admin/models",
                            json={"category_code": cat, "brand_id": self.brand, "model_no": f"ZZ-{uuid.uuid4().hex[:6]}", "rated": rated})

        def publish(mid, points):
            vid = self.ok(self.req("platform-admin", "POST", f"/api/admin/models/{mid}/variants", json={"code": f"zz{uuid.uuid4().hex[:4]}", "name": "zz"}), 201)["id"]
            pid = self.ok(self.req("platform-admin", "POST", f"/api/admin/models/{mid}/profiles", json={"variant_id": vid, "content": {
                "polls": [{"fc": 3, "start": 0, "count": 5, "interval_s": 5}], "points": points}}), 201)["id"]
            return self.req("platform-admin", "POST", f"/api/admin/models/profiles/{pid}/publish", json={"confirm": True})
        with env(True):
            self.bad(create("power_meter", {}), 422, "相数")
            self.bad(create("pressure_sensor", {"range": [1, 1]}), 422, "量程")
            meter = self.ok(create("power_meter", {"phase": "3P", "ext_ct": True}), 201)["id"]
            self.ok(create("pressure_sensor", {"range": [0, 1.6]}), 201)
            self.bad(self.req("platform-admin", "PATCH", f"/api/admin/models/{meter}", json={"rated": {"phase": "3P"}}), 422, "互感器")
            self.ok(self.req("platform-admin", "PATCH", f"/api/admin/models/{meter}", json={"name": "改名不查"}))
            thermo = self.ok(create(self.thermo_cat(), {}), 201)["id"]
            self.bad(publish(thermo, THERMO_POINTS[:3]), 422, "hvac_mode, fan_speed")
            self.ok(publish(thermo, THERMO_POINTS))
            run_pt = [{"key": "run", "addr": 0, "type": "uint16", "unit": ""}]
            pump = self.ok(create("pump", {}), 201)["id"]   # #159 之后新建型号自动带一条默认规格：直接能发布
            self.assertEqual(self.q("SELECT count(*) FROM model_spec WHERE model_id = %s AND suffix = '' AND status = 'active'", pump), (1,))
            self.ok(publish(pump, run_pt))
            pump = self.ok(create("pump", {}), 201)["id"]   # 没有规格的型号（接口走不到，只有库里数据缺规格时）：第一次发布 422
            self.su.execute("DELETE FROM model_spec WHERE model_id = %s", (pump,))
            self.bad(publish(pump, run_pt), 422, "规格")
            self.su.execute("INSERT INTO model_spec (model_id, brand_id, model_no) VALUES (%s, %s, 'ZZ-SPEC')", (pump, self.brand))
            self.ok(publish(pump, run_pt))
        self.assertEqual(self.q("SELECT status FROM device_model WHERE id = %s", thermo), ("active",))

    # ---------- 配入 ----------
    def test_assign_by_form_kind(self):
        st, other = self.station(), self.station(self.agent_b)
        comp, comp_o = self.dev(st, "zz-comp", "compressor"), self.dev(other, "zz-co", "compressor")
        area = self.q("INSERT INTO station_area (station_id, name) VALUES (%s, '101 房') RETURNING id", st)[0]
        area_o = self.q("INSERT INTO station_area (station_id, name) VALUES (%s, '别家') RETURNING id", other)[0]
        meter = self.model("power_meter", '{"phase": "3P", "ext_ct": true}')
        sensor, thermo = self.model("pressure_sensor", '{"range": [0, 1.6]}'), self.model(self.thermo_cat())

        def assign(mid, form, **kw):
            return self.req("platform-admin", "POST", f"/api/admin/projects/{st}/config-devices",
                            json={"model": {"model_id": mid}, "code": f"zz-{uuid.uuid4().hex[:5]}", "name": "zz", **kw,
                                  **({"form": form} if form is not None else {})})
        with env(True):
            self.bad(assign(meter, None), 422, "接线方式")
            self.bad(assign(meter, {"wiring": "3P4W"}), 422, "变比")
            self.bad(assign(sensor, {"access": "ai_channel", "measures_device_id": comp_o}), 422, "不属于本项目")
            self.bad(assign(thermo, {"area_id": area_o}), 422, "不属于本项目")
            self.bad(assign(thermo, {}), 422, "房间")
            m = self.ok(assign(meter, {"wiring": "3P4W", "ct_ratio": 40}), 201)["id"]
            s = self.ok(assign(sensor, {"access": "ai_channel", "measures_device_id": comp}), 201)["id"]
            t = self.ok(assign(thermo, {"area_id": area}), 201)["id"]
        self.assertEqual(self.q("SELECT rated FROM device WHERE id = %s", m), ({"wiring": "3P4W", "ct_ratio": 40},))
        self.assertEqual(self.q("SELECT measures_device_id, area_id, rated FROM device WHERE id = %s", s), (comp, None, {"access": "ai_channel"}))
        self.assertEqual(self.q("SELECT area_id FROM device WHERE id = %s", t), (area,))
        self.assertEqual(self.q("SELECT detail->'form' FROM audit_log WHERE action = 'device_config.assign' AND target_id = %s", str(s)),
                         ({"measures_device_id": comp, "rated": {"access": "ai_channel"}},))

    def test_patch_bus_checks_access(self):
        """改总线也查接入方式：登记成 LoRa 直连的传感器不能换到 Modbus 总线，直连 485 的不能换到 LoRaWAN 总线；开关关时不查。"""
        st = self.station()
        gid = f"gw-zz{uuid.uuid4().hex[:6]}"
        self.q("INSERT INTO gateway (id, tenant_id, station_id, name, status, config_source) VALUES (%s, %s, %s, 'zz', 'active', 'db') RETURNING id",
               gid, self.tenant, st)
        for code, drv in (("zz-mb", "modbus_rtu"), ("zz-lw", "lorawan_ug65")):
            self.q("INSERT INTO gateway_bus (gateway_id, code, driver, params) VALUES (%s, %s, %s, '{}') RETURNING id", gid, code, drv)
        for acc, bus in (("lora_direct", "zz-mb"), ("rs485", "zz-lw")):
            d = self.dev(st, f"zz-{uuid.uuid4().hex[:5]}", "sensor")
            self.q("UPDATE device SET gateway_id = %s, rated = %s WHERE id = %s RETURNING id", gid, json.dumps({"access": acc}), d)
            with env(True):
                self.bad(self.req("platform-admin", "PATCH", f"/api/admin/config-devices/{d}", json={"bus": bus}), 422, "LoRaWAN 总线")
            with env(False):
                r = self.req("platform-admin", "PATCH", f"/api/admin/config-devices/{d}", json={"bus": bus})
                self.assertNotIn("LoRaWAN", r.text)                                   # 关时不查（别的检查报什么不管）

    # ---------- 规格 × 表单族（MODEL_SPEC × CATEGORY_FORMS 四种组合） ----------
    def test_spec_and_forms_cross(self):
        """配入时规格（#159）和表单族（P2-03b）两套逻辑并在一起：显式非默认规格配入、移出后 asset_id 装回、原位更换成另一型号，
        四种开关组合下 spec_id、rated（规格的 rated 先写，表单的同名键覆盖）、审计（spec_id 和 form 各自按开关带）都钉住。
        原位更换换型号：开关 CATEGORY_FORMS 开时只清规格抄来的键、留表单写的现场装法（接线方式 / 变比），关时和以前一样清成 {}。"""
        st = self.station()
        m1, m2 = self.model("power_meter", '{"phase": "3P", "ext_ct": true}'), self.model("power_meter", '{"phase": "3P", "ext_ct": true}')
        from newco import registry
        for m in (m1, m2):
            registry.ensure_default_specs(self.su, m)
        dflt = {m: self.q("SELECT id FROM model_spec WHERE model_id = %s AND suffix = ''", m)[0] for m in (m1, m2)}
        sp = self.q("INSERT INTO model_spec (model_id, suffix, model_no, rated) VALUES (%s, '-H', 'ZZ-H', %s) RETURNING id",
                    m1, json.dumps({"phase": "3P", "ext_ct": True, "rated_a": 100, "ct_ratio": 5}))[0]
        url = f"/api/admin/projects/{st}/config-devices"
        audit = lambda did: self.q("SELECT detail FROM audit_log WHERE action = 'device_config.assign' AND target_id = %s",   # noqa: E731
                                   str(did))[0]
        row = lambda did: self.q("SELECT spec_id, rated FROM device WHERE id = %s", did)   # noqa: E731
        for spec_on in (True, False):
            for forms_on in (True, False):
                with self.subTest(spec=spec_on, forms=forms_on), env(forms_on), mock.patch.dict(os.environ, {"MODEL_SPEC": "1" if spec_on else "0"}):
                    tag = uuid.uuid4().hex[:5]
                    spare = self.q("INSERT INTO device_asset (model_id, sn) VALUES (%s, %s) RETURNING id", m2, f"ZZ-SP-{tag}")[0]
                    self.su.execute("UPDATE device_asset SET status = 'allocated', agent_id = %s WHERE id = %s", (self.agent_a, spare))
                    form = {"form": {"wiring": "3P4W", "ct_ratio": 40}} if forms_on else {}
                    body = {"code": f"zz-a{tag}", "name": "zz", "model": {"model_id": m1, "spec_id": sp}, **form}
                    if not spec_on:   # 规格关：指定 spec_id → 422，不带规格照常配
                        self.bad(self.req("platform-admin", "POST", url, json=body), 422, "MODEL_SPEC")
                        body["model"].pop("spec_id")
                    d = self.ok(self.req("platform-admin", "POST", url, json=body), 201)
                    spec_rated = {"phase": "3P", "ext_ct": True, "rated_a": 100, "ct_ratio": 5} if spec_on else {}
                    form_rated = {"wiring": "3P4W", "ct_ratio": 40} if forms_on else {}
                    self.assertEqual(row(d["id"]), (sp if spec_on else dflt[m1], {**spec_rated, **form_rated}))   # 同名 ct_ratio 以表单为准
                    self.assertEqual(self.q("SELECT spec_id FROM device_asset WHERE id = %s", d["asset_id"])[0], sp if spec_on else dflt[m1])
                    a = audit(d["id"])
                    self.assertEqual((a.get("spec_id"), a.get("form")), (sp if spec_on else None, {"rated": form_rated} if forms_on else None))
                    # 移出后用 asset_id 装回：规格开时沿用台账上的非默认规格（再叠这次表单填的）
                    self.ok(self.req("platform-admin", "POST", f"/api/admin/config-devices/{d['id']}/remove", json={"confirm": f"zz-a{tag}"}))
                    form = {"form": {"wiring": "3P3W", "ct_ratio": 50}} if forms_on else {}
                    form_rated = {"wiring": "3P3W", "ct_ratio": 50} if forms_on else {}
                    d2 = self.ok(self.req("platform-admin", "POST", url, json={"code": f"zz-b{tag}", "name": "zz", "asset_id": d["asset_id"],
                                                                                 **form}), 201)["id"]
                    self.assertEqual(row(d2), (sp if spec_on else dflt[m1], {**spec_rated, **form_rated}))
                    a = audit(d2)
                    self.assertEqual((a.get("spec_id"), a.get("form")), (sp if spec_on else None, {"rated": form_rated} if forms_on else None))
                    # 原位更换成另一型号的备件：规格跟到新型号默认规格；规格抄来的键清掉，表单写的现场装法留下（表单关时整个清）；规格开时换成新规格的
                    self.ok(self.req("platform-admin", "POST", f"/api/admin/config-devices/{d2}/replace", json={"asset_id": spare, "reason": "zz"}))
                    self.assertEqual(row(d2), (dflt[m2], {**({"phase": "3P", "ext_ct": True, **({} if forms_on else {"ct_ratio": 5})} if spec_on else {}), **form_rated}))   # 变比算现场的，不随型号变

    # ---------- 测点计量对象 ----------
    def test_point_measures(self):
        st, other = self.station(), self.station(self.agent_b)
        ai = self.dev(st, "zz-ai", "ai_module")
        pt, gone, pt_o = self.dev(st, "zz-pt", "sensor"), self.dev(st, "zz-gone", "sensor", "retired"), self.dev(other, "zz-pto", "sensor")
        ai_o = self.dev(other, "zz-aio", "ai_module")
        for d in (ai, ai_o):
            self.su.execute("INSERT INTO point (tenant_id, device_id, key, unit) VALUES (%s, %s, 'p_tank', 'MPa')", (self.tenant, d))
        path, path_o = f"/api/admin/config-devices/{ai}/points/p_tank", f"/api/admin/config-devices/{ai_o}/points/p_tank"
        cur = lambda d=ai: self.q("SELECT measures_device_id FROM point WHERE device_id = %s AND key = 'p_tank'", d)[0]   # noqa: E731
        with env(True):
            for who in CUSTOMER_SIDE:
                with self.subTest(who=who):
                    self.bad(self.req(who, "PATCH", path, json={"measures_device_id": pt}), 403)
            self.bad(self.req(None, "PATCH", path, json={"measures_device_id": pt}), 401)
            self.bad(self.req("agent_demo", "PATCH", path_o, json={"measures_device_id": pt_o}), 404)   # 别家服务商的项目
            for target, text in ((pt_o, "不属于本项目"), (gone, "已移出"), (ai, "自己"), (10 ** 12, "不存在")):
                self.bad(self.req("platform-admin", "PATCH", path, json={"measures_device_id": target}), 422, text)
            self.bad(self.req("platform-admin", "PATCH", f"/api/admin/config-devices/{ai}/points/nope", json={"measures_device_id": pt}),
                     404, "nope")
            self.bad(self.req("platform-admin", "PATCH", path, json={}), 422)                       # 必须显式给（null = 清空）
            self.assertIsNone(cur())
            got = self.ok(self.req("agent_demo", "PATCH", path, json={"measures_device_id": pt}))
            self.assertEqual(got, {"device_id": ai, "key": "p_tank", "measures_device_id": pt, "measures_code": "zz-pt"})
            self.ok(self.req("agent_demo", "PATCH", path, json={"measures_device_id": pt}))            # 没变化不记审计
            self.ok(self.req("platform-admin", "PATCH", path_o, json={"measures_device_id": pt_o}))
            self.assertIsNone(self.ok(self.req("platform-admin", "PATCH", path, json={"measures_device_id": None}))["measures_device_id"])
        with env(False):
            self.bad(self.req("platform-admin", "PATCH", path, json={"measures_device_id": pt}), 404)
        with env(True), mock.patch.dict(os.environ, {"PROJECT_DEVICE_CONFIG": "0"}):
            self.bad(self.req("platform-admin", "PATCH", path, json={"measures_device_id": pt}), 404)
        with env(True):   # 走现成的 _device / stage.check：YAML 管理 409、本设备已移出 409、跟进阶段 409
            self.su.execute("UPDATE device SET managed_by = 'yaml' WHERE id = %s", (ai,))
            self.bad(self.req("platform-admin", "PATCH", path, json={"measures_device_id": pt}), 409, "YAML")
            self.su.execute("UPDATE device SET managed_by = 'db', status = 'retired' WHERE id = %s", (ai,))
            self.bad(self.req("platform-admin", "PATCH", path, json={"measures_device_id": pt}), 409, "移出")
            self.su.execute("UPDATE device SET status = 'active' WHERE id = %s", (ai,))
            self.su.execute("UPDATE station SET stage = 'lead' WHERE id = %s", (st,))
            with mock.patch.dict(os.environ, {"PROJECT_STAGE_ENFORCE": "1"}):
                self.bad(self.req("platform-admin", "PATCH", path, json={"measures_device_id": pt}), 409)
        self.assertEqual((cur(), cur(ai_o)), (None, pt_o))
        rows = self.su.execute("SELECT detail->'before', detail->'after', actor_login, station_id FROM audit_log "
                               "WHERE action = 'device_config.point_measures' AND detail->>'device_id' = %s ORDER BY id", (str(ai),)).fetchall()
        self.assertEqual(rows, [(None, pt, "agent_demo", st), (pt, None, "platform-admin", st)])


if __name__ == "__main__":
    unittest.main()
