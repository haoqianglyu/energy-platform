"""二期第 7 段：项目设备配置（99u + newco/siteconf.py + newco/api_admin_devcfg.py）。

纯逻辑用例直接跑；库用例要 TEST_DB_DSN（scripts/test-db.sh / CI 建临时库）。
"""
import os
import unittest
import uuid
from pathlib import Path

from psycopg.types.json import Jsonb

from newco import api  # noqa: F401  先加载 api（api_admin_devcfg 由它挂载）
from newco import pointmap, registry, siteconf

ROOT = Path(__file__).resolve().parent.parent
SITES = sorted((ROOT / "config").glob("site-*.yaml"))
DSN = os.environ.get("TEST_DB_DSN")


class StationFlagsTest(unittest.TestCase):
    """api 读 station.module / simulated：库里有值用库，NULL 回落 YAML（第 7 段遗留 ④）。"""

    def setUp(self):
        self._v = dict(api._flags)
        self.addCleanup(api._flags.update, self._v)

    def _with(self, v: dict):
        import time
        api._flags.update(at=time.monotonic(), v=v)

    def test_yaml_fallback(self):
        self._with({})
        for code in ("st-lab-01", "st-chiller-01"):
            self.assertEqual(api.station_simulated(code), code in api.STATION_CFG["simulated"])
            self.assertEqual(api.station_module(code), api.scene_mod.module_of(code))

    def test_db_wins(self):
        yaml_sim = api.STATION_CFG["simulated"]
        code = next(iter(yaml_sim)) if yaml_sim else "st-lab-01"
        self._with({code: ("chiller", code not in yaml_sim)})
        self.assertEqual(api.station_simulated(code), code not in yaml_sim)
        self.assertEqual(api.station_module(code), "chiller")
        self._with({code: (None, None)})   # 两列都 NULL → YAML
        self.assertEqual(api.station_simulated(code), code in yaml_sim)
        self.assertEqual(api.station_module(code), api.scene_mod.module_of(code))
        self._with({code: (None, False)})  # 只有一列有值：simulated 用库，module 回落 YAML
        self.assertFalse(api.station_simulated(code))
        self.assertEqual(api.station_module(code), api.scene_mod.module_of(code))

    def test_db_unavailable_falls_back(self):
        api.station_flags_reset()
        api._flags["v"] = {}
        with self.assertLogs("api", "WARNING"):
            self.assertEqual(api.station_simulated("st-lab-01"), "st-lab-01" in api.STATION_CFG["simulated"])


class DevcfgPureTest(unittest.TestCase):
    def test_migration_mounted_and_guarded(self):
        s = (ROOT / "deploy" / "db" / "init" / "99u-project-device-config.sql").read_text(encoding="utf-8")
        for t in ("BEGIN;", "lock_timeout", "gateway_config_guard", "IF NOT EXISTS", "COMMIT;"):
            self.assertIn(t, s)
        self.assertIn("99u-project-device-config.sql", (ROOT / "compose.yaml").read_text(encoding="utf-8"))

    def test_four_sites_covered(self):
        self.assertEqual({pointmap.load_site(f).gateway["site"] for f in SITES} >= {"st-lab-01", "st-chiller-01", "st-demo-01", "st-demo-02"}, True)

    def test_split_device(self):
        conn, params, ov = siteconf.split_device({"id": "plug-c1", "bus": "miot", "template": "x", "host": "1.2.3.4",
                                                  "token_env": "T", "name": "插座"}, "miot_plug")
        self.assertEqual((conn, params, ov), ({"host": "1.2.3.4", "token_env": "T"}, {"name": "插座"}, {}))
        conn, params, ov = siteconf.split_device({"id": "m", "bus": "a", "template": "x", "unit_id": 3, "byte_order": "ABCD"}, "modbus_rtu")
        self.assertEqual((conn, params, ov), ({"unit_id": 3}, {}, {"byte_order": "ABCD"}))

    def test_override_whitelist(self):
        content = {"points": [{"key": "p", "addr": 0}]}
        self.assertEqual(siteconf.check_overrides({"byte_order": "CDAB", "points": {"p": {"scale": 2, "disabled": False}},
                                                   "params": {"ct": 50}}, content), [])
        for bad in ({"addr": 1}, {"points": {"q": {}}}, {"points": {"p": {"addr": 3}}}, {"params": {"points": []}}, {"byte_order": "XYZW"}):
            self.assertTrue(siteconf.check_overrides(bad, content), bad)

    def test_conn_and_conflicts(self):
        self.assertEqual(siteconf.check_conn("modbus_rtu", {"unit_id": 3}), [])
        self.assertTrue(siteconf.check_conn("modbus_rtu", {}))
        self.assertTrue(siteconf.check_conn("modbus_rtu", {"unit_id": 300}))
        self.assertTrue(siteconf.check_conn("modbus_rtu", {"unit_id": 1, "host": "x"}))
        self.assertTrue(siteconf.check_conn("lorawan_ug65", {"dev_eui": "xyz"}))
        devs = [{"id": "a", "bus": "b1", "unit_id": 1}, {"id": "b", "bus": "b1", "unit_id": 1}, {"id": "c", "bus": "b2", "unit_id": 1}]
        errs = siteconf.address_conflicts(devs, {"b1": "modbus_rtu", "b2": "modbus_rtu"})
        self.assertEqual(len(errs), 1)
        self.assertIn("a、b", errs[0])

    def test_point_intervals(self):
        """测点预期周期 = 所在 poll 的周期（不小于网关周期），测点显式 / 实例覆盖优先；与 pointmap.Device.interval 同口径。"""
        c = {"polls": [{"fc": 3, "start": 0, "count": 4, "interval_s": 5}, {"fc": 3, "start": 100, "count": 2, "interval_s": 60},
                       {"fc": 3, "start": 200, "count": 2}],
             "points": [{"key": "p", "addr": 0, "type": "float32"}, {"key": "i", "addr": 2, "type": "float32"},
                        {"key": "e", "addr": 100, "type": "float32"}, {"key": "x", "addr": 200, "type": "float32"}]}
        self.assertEqual(siteconf.point_intervals(c), {"p": 5, "i": 5, "e": 60, "x": 1})
        self.assertEqual(siteconf.point_intervals(c, 10), {"p": 10, "i": 10, "e": 60, "x": 10})   # 网关周期 10 s：不会更快
        c90 = {**c, "polls": [*c["polls"][:1], {"fc": 3, "start": 100, "count": 2, "interval_s": 90}, c["polls"][2]]}
        self.assertEqual(siteconf.point_intervals(c90, 60)["e"], 120)   # 与 collector 同：round(90 / 60) = 2 拍
        ov = siteconf.apply_overrides(c, {"points": {"p": {"interval_s": 30}}})
        self.assertEqual(siteconf.point_intervals(ov)["p"], 30)
        # 覆盖填得比实际读取快：采集还是按 poll 读，预期跟着实际的走（以前写成 1，60 秒一读的测点会一直报断数）
        ov = siteconf.apply_overrides(c, {"points": {"e": {"interval_s": 1}, "p": {"interval_s": 0.5}}})
        self.assertEqual(siteconf.point_intervals(ov), {"p": 5, "i": 5, "e": 60, "x": 1})
        self.assertEqual(siteconf.point_intervals(siteconf.apply_overrides(c90, {"points": {"e": {"interval_s": 100}}}), 60)["e"], 120)
        two = {**c, "polls": [{"fc": 3, "start": 0, "count": 202, "interval_s": 60}, *c["polls"]]}
        self.assertEqual(siteconf.point_intervals(two), {"p": 5, "i": 5, "e": 60, "x": 1})   # 落在两个轮询块里，按快的
        self.assertEqual(siteconf.point_intervals({"points": [{"key": "a", "field": "a"}], "transport": "lorawan", "report_interval_s": "2min"}), {})   # 解析不了 → 不改
        miot = {"points": [{"key": "a", "expected_interval_s": 1}], "transport": "miot", "interval_s": 10}
        self.assertEqual(siteconf.point_intervals(miot), {"a": 10})
        lora = {"points": [{"key": "t", "field": "t", "expected_interval_s": 120}, {"key": "b", "field": "b", "expected_interval_s": 86400}], "transport": "lorawan", "report_interval_s": 600}
        self.assertEqual(siteconf.point_intervals(lora), {"t": 600, "b": 86400})   # 推送型没有轮询，不比上报周期小
        lora = siteconf.apply_overrides({**lora, "report_interval_s": 120}, {"points": {"t": {"interval_s": 1}, "b": {"interval_s": 3600}}})
        self.assertEqual(siteconf.point_intervals(lora), {"t": 120, "b": 3600})
        self.assertEqual(siteconf.point_intervals({**lora, "report_interval_s": None}), {"t": 1, "b": 3600})
        self.assertEqual(siteconf.point_intervals({"points": [{"key": "a"}], "transport": "miot", "interval_s": 2.5}), {"a": 2})   # 同 collector：round(2.5) = 2 拍
        self.assertEqual(siteconf.point_intervals(None), {})
        self.assertEqual(siteconf.point_intervals({"points": [{"key": "a", "addr": 0}], "polls": []}), {})   # 解析不了 → 不改

    def test_apply_overrides(self):
        c = {"points": [{"key": "p", "scale": 1}, {"key": "q"}]}
        out = siteconf.apply_overrides(c, {"points": {"p": {"scale": 2, "interval_s": 5}, "q": {"disabled": True}}, "params": {"ct": 50}})
        self.assertEqual(out["points"], [{"key": "p", "scale": 2, "expected_interval_s": 5}])
        self.assertEqual(out["params"], {"ct": 50})
        self.assertNotIn("ct", out)
        self.assertEqual(c["points"][0]["scale"], 1)

    def test_pack_from_yaml_equivalent(self):
        """不碰库：把 YAML 按 import-site 的拆法拼成配置包，再走 site_from_pack，必须和 load_site 差异为零（拼包口径自检）。"""
        import yaml
        for f in SITES:
            doc = yaml.safe_load(f.read_text(encoding="utf-8"))
            tds = registry.load_templates(f.parent / doc["pointmap"])
            drivers = {b["id"]: pointmap.bus_driver(b) for b in doc["buses"]}
            devices = []
            for d in doc["devices"]:
                conn, params, ov = siteconf.split_device(d, drivers[d["bus"]])
                dd = {"id": d["id"], "bus": d["bus"], "template": d["template"], **params, **conn}
                if ov:
                    dd["byte_order"] = ov["byte_order"]
                devices.append(dd)
            pack = {"gateway": doc["gateway"], "data_source": doc.get("data_source", "field"), "simulator": doc.get("simulator") or {},
                    "buses": [{"id": b["id"], "driver": drivers[b["id"]], **{k: v for k, v in b.items() if k not in ("id", "driver")}}
                              for b in doc["buses"]],
                    "templates": {d["template"]: registry.template_content(tds[d["template"]]) for d in doc["devices"]}, "devices": devices}
            self.assertEqual(siteconf.diff(siteconf.normalize(pointmap.load_site(f)), siteconf.normalize(siteconf.site_from_pack(pack))), [], f.name)
            self.assertEqual(siteconf.pack_version(pack), siteconf.pack_version(dict(reversed(list(pack.items())))))
            self.assertEqual(siteconf.address_conflicts(devices, drivers), [], f.name)

    def test_disabled_by_default(self):
        from fastapi.testclient import TestClient
        os.environ.pop("PROJECT_DEVICE_CONFIG", None)
        r = TestClient(api.app).get("/api/admin/gateways/gw-lab-01/configs")
        self.assertIn(r.status_code, (401, 404))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class DevcfgDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import auth
        cls.auth = auth
        cls._flag = os.environ.get("PROJECT_DEVICE_CONFIG")
        os.environ["PROJECT_DEVICE_CONFIG"] = "1"
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.tokens = {}
        for login in ("platform-admin", "agent_demo", "demo-admin"):
            tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                           "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (auth.token_hash(tok), login))
            cls.tokens[login] = tok
        with cls.pool.connection() as c:   # 用 api 账号：同时验证 GRANT 够用
            registry.import_models(c, registry.load_templates())
            registry.backfill_assets(c)
        with cls.pool.connection() as c:
            cls.imported = [siteconf.import_site(c, f, publish_missing=True) for f in SITES]
        q = lambda sql, *a: cls.su.execute(sql, a).fetchone()   # noqa: E731
        cls.q = staticmethod(q)
        cls.agent_a = q("SELECT agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id "
                        "WHERE u.login = 'agent_demo' AND s.role = 'agent_admin' LIMIT 1")[0]
        tag = uuid.uuid4().hex[:6]
        cls.tag = tag
        cls.agent_b = q("INSERT INTO agent (code, name) VALUES (%s, %s) RETURNING id", f"zz-ag-{tag}", f"测试代理乙 {tag}")[0]
        cls.sid, cls.tenant = q("SELECT id, tenant_id FROM station WHERE agent_id = %s ORDER BY id LIMIT 1", cls.agent_a)
        cls.gid = f"gw-zz{tag[:4]}"
        cls.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status, config_source) VALUES (%s, %s, %s, '测试网关', 'pending', 'db')",
                       (cls.gid, cls.tenant, cls.sid))
        cls.mid = q("SELECT m.id FROM device_model m JOIN model_variant v ON v.model_id = m.id WHERE v.source_template = 'dtsu666'")[0]
        cls.su.execute("UPDATE model_profile SET status = 'published', published_at = now() WHERE model_id = %s AND status = 'draft'", (cls.mid,))

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)", ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
        if cls._flag is None:
            os.environ.pop("PROJECT_DEVICE_CONFIG", None)
        else:
            os.environ["PROJECT_DEVICE_CONFIG"] = cls._flag
        api.pool = cls._orig
        cls.pool.close()
        cls.su.close()

    def req(self, who, method, path, **kw):
        self.client.cookies.clear()
        return self.client.request(method, path, cookies={self.auth.COOKIE: self.tokens[who]}, **kw)

    def asset(self, agent):
        aid = self.q("INSERT INTO device_asset (model_id, sn) VALUES (%s, %s) RETURNING id", self.mid, f"zz-{uuid.uuid4().hex[:10]}")[0]
        self.su.execute("UPDATE device_asset SET status = 'allocated', agent_id = %s WHERE id = %s", (agent, aid))
        return aid

    def test_equivalence_zero_diff(self):
        with self.pool.connection() as c:
            for f in SITES:
                self.assertEqual(siteconf.check_site(c, f), [], f.name)

    def test_import_keeps_simulated_flag(self):
        """import-site 写入的 station.simulated 与 api._station_cfg() 同口径（实验台按 site YAML 的 data_source）。"""
        for f in SITES:
            code = pointmap.load_site(f).gateway["site"]
            got = self.q("SELECT simulated FROM station WHERE code = %s", code)[0]
            self.assertEqual(got, code in api.STATION_CFG["simulated"], code)

    def test_reserved_params_rejected(self):
        """总线 params 不能覆盖 id / driver（Codex P2）。"""
        bid = self.q("INSERT INTO gateway_bus (gateway_id, code, driver, params) VALUES (%s, 'zz-bad', 'modbus_tcp', %s) RETURNING id",
                     self.gid, Jsonb({"driver": "lorawan_ug65", "host": "x", "port": 1}))[0]
        try:
            with self.pool.connection() as c:
                _, errs = siteconf.build_pack(c, self.gid)
            self.assertTrue(any("保留字段" in e for e in errs), errs)
        finally:
            self.su.execute("DELETE FROM gateway_bus WHERE id = %s", (bid,))

    def test_import_idempotent(self):
        with self.pool.connection() as c:
            before = {f.name: siteconf.pack_version(siteconf.build_pack(c, pointmap.load_site(f).gateway["id"])[0]) for f in SITES}
            n = c.execute("SELECT count(*) FROM gateway_bus").fetchone()[0]
            again = [siteconf.import_site(c, f) for f in SITES]
            after = {f.name: siteconf.pack_version(siteconf.build_pack(c, pointmap.load_site(f).gateway["id"])[0]) for f in SITES}
            self.assertEqual(before, after)
            self.assertEqual(n, c.execute("SELECT count(*) FROM gateway_bus").fetchone()[0])
            self.assertEqual([x["created"] for x in again], [0] * len(SITES))
        self.assertEqual(self.q("SELECT count(*) FROM device WHERE managed_by <> 'yaml' AND bus_id IS NOT NULL AND gateway_id LIKE 'gw-%%' "
                                "AND gateway_id NOT LIKE 'gw-zz%%'")[0], 0)

    def test_yaml_gateway_read_only(self):
        r = self.req("platform-admin", "POST", "/api/admin/gateways/gw-lab-01/configs", json={})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "yaml_managed"))
        r = self.req("platform-admin", "POST", "/api/admin/gateways/gw-lab-01/buses", json={"code": "x1", "driver": "modbus_tcp"})
        self.assertEqual(r.status_code, 409)
        r = self.req("platform-admin", "GET", "/api/admin/gateways/gw-lab-01/device-config")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["draft"]["ok"], r.json()["draft"])

    def test_customer_side_forbidden(self):
        r = self.req("demo-admin", "GET", f"/api/admin/projects/{self.sid}/config-devices")
        self.assertEqual(r.status_code, 403)

    def test_assign_flow(self):
        bus = f"b{self.tag}"
        # 总线：本项目服务商有 devices 写、网关在自己项目下 → 可以加
        r = self.req("agent_demo", "POST", f"/api/admin/gateways/{self.gid}/buses",
                     json={"code": bus, "driver": "modbus_rtu", "params": {"link": "tcp", "host": "sim", "port": 5021}})
        self.assertEqual(r.status_code, 201, r.text)
        a1, a2, a3 = self.asset(self.agent_a), self.asset(self.agent_a), self.asset(self.agent_b)
        base = {"name": "测试电表", "gateway_id": self.gid, "bus": bus}
        r = self.req("platform-admin", "POST", f"/api/admin/projects/{self.sid}/config-devices",
                     json={**base, "asset_id": a1, "code": f"m1-{self.tag}", "conn": {"unit_id": 1}})
        self.assertEqual(r.status_code, 201, r.text)
        did = r.json()["id"]
        # 预建测点的预期周期按点表 poll 周期写（不是缺省 1 s），型号文字按 model_id 写
        content = self.su.execute("SELECT p.content FROM model_profile p JOIN device d ON d.profile_id = p.id WHERE d.id = %s", (did,)).fetchone()[0]
        want = siteconf.point_intervals(content)
        got = dict(self.su.execute("SELECT key, expected_interval_s FROM point WHERE device_id = %s", (did,)).fetchall())
        self.assertEqual(got, {k: want[k] for k in got})
        self.assertGreater(max(got.values()), 1)
        model, model_no = self.su.execute("SELECT d.model, m.model_no FROM device d JOIN device_model m ON m.id = d.model_id "
                                          "WHERE d.id = %s", (did,)).fetchone()
        self.assertEqual((model, bool(model_no)), (model_no, True))
        self.su.execute("UPDATE point SET expected_interval_s = 1 WHERE device_id = %s", (did,))
        with self.pool.connection() as c:   # 回填幂等：第二次 0 行
            self.assertEqual(siteconf.sync_point_intervals(c, did), len(got))
            self.assertEqual(siteconf.sync_point_intervals(c, did), 0)
        # 同一台设备配进两个项目 / 两个位号 → 409
        r = self.req("platform-admin", "POST", f"/api/admin/projects/{self.sid}/config-devices",
                     json={**base, "asset_id": a1, "code": f"m9-{self.tag}", "conn": {"unit_id": 9}})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "asset_unavailable"))
        # 不属于本项目服务商 → 409
        r = self.req("platform-admin", "POST", f"/api/admin/projects/{self.sid}/config-devices",
                     json={**base, "asset_id": a3, "code": f"m3-{self.tag}", "conn": {"unit_id": 3}})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "asset_unavailable"))
        # 覆盖白名单外 → 422
        r = self.req("platform-admin", "POST", f"/api/admin/projects/{self.sid}/config-devices",
                     json={**base, "asset_id": a2, "code": f"m2-{self.tag}", "conn": {"unit_id": 2}, "overrides": {"addr": 5}})
        self.assertEqual((r.status_code, r.json()["code"]), (422, "override_not_allowed"))
        # 同一总线地址冲突 → 422
        r = self.req("platform-admin", "POST", f"/api/admin/projects/{self.sid}/config-devices",
                     json={**base, "asset_id": a2, "code": f"m2-{self.tag}", "conn": {"unit_id": 1}})
        self.assertEqual((r.status_code, r.json()["code"]), (422, "config_invalid"))
        r = self.req("agent_demo", "POST", f"/api/admin/projects/{self.sid}/config-devices",
                     json={**base, "asset_id": a2, "code": f"m2-{self.tag}", "conn": {"unit_id": 2}})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.q("SELECT status FROM device_asset WHERE id = %s", a2)[0], "installed")
        # 提交版本；内容不变再提交不新建
        r = self.req("platform-admin", "POST", f"/api/admin/gateways/{self.gid}/configs", json={"note": "首版"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual((r.json()["seq"], r.json()["created"]), (1, True))
        r = self.req("platform-admin", "POST", f"/api/admin/gateways/{self.gid}/configs", json={})
        self.assertEqual(r.json()["created"], False)
        r = self.req("agent_demo", "GET", f"/api/admin/gateways/{self.gid}/configs")
        self.assertEqual((r.status_code, r.json()["total"]), (200, 1))
        with self.assertRaises(Exception):
            self.su.execute("UPDATE gateway_config SET note = 'x' WHERE gateway_id = %s", (self.gid,))
        # 改覆盖 → 版本变；移出 → 资产回到已分配
        r = self.req("platform-admin", "PATCH", f"/api/admin/config-devices/{did}", json={"overrides": {"byte_order": "CDAB"}})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.req("platform-admin", "POST", f"/api/admin/gateways/{self.gid}/configs", json={})
        self.assertEqual(r.json()["seq"], 2)
        r = self.req("platform-admin", "POST", f"/api/admin/config-devices/{did}/remove", json={"confirm": "x"})
        self.assertEqual(r.status_code, 400)
        # 移出时这台设备名下未恢复的告警自动关闭（P1-06b）；同站另一台设备的告警不动。接口用的是 newco_api 账号，同时验证权限够用
        open_alarm = lambda code: self.q(   # noqa: E731
            "INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at) "
            "VALUES (%s, %s, 'point_stale', %s, 'warning', '测试告警', now() - interval '1 hour') RETURNING id", self.tenant, self.sid, code)[0]
        al1, al2 = open_alarm(f"m1-{self.tag}"), open_alarm(f"m2-{self.tag}")
        self.assertEqual(self.q("SELECT device_id FROM alarm WHERE id = %s", al1)[0], did)
        # 移出和这个站的告警评估互斥：另一个连接（扮演评估线程的一轮）拿着站锁时，真实的移出请求要等着——
        # 等的时候它还没有锁设备行（先站锁、后设备行；反过来会和评估新开告警时的外键检查互相等，死锁），设备状态也还没改。
        import threading
        import time

        from newco import diag_task
        got = {}
        t = threading.Thread(target=lambda: got.update(r=self.req(
            "platform-admin", "POST", f"/api/admin/config-devices/{did}/remove", json={"confirm": f"m1-{self.tag}"})))
        waiting = ("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = %s AND objid = %s "
                   "AND objsubid = 2 AND NOT granted")
        try:
            with self.su.transaction():
                diag_task.lock_alarm_eval(self.su, self.sid)
                t.start()
                # 等到库里确实有一个会话在排这把站锁（请求已经走到拿锁那一步），再看它这时手里有没有设备行
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    if self.su.execute(waiting, (diag_task.ALARM_STATION_LOCK, self.sid)).fetchone()[0]:
                        break
                    time.sleep(0.05)
                else:
                    self.fail("移出请求没有去等这个站的告警评估锁")
                self.assertTrue(t.is_alive(), "评估拿着站锁时移出应该等着")
                self.assertEqual(self.su.execute("SELECT status FROM device WHERE id = %s FOR UPDATE NOWAIT", (did,)).fetchone()[0], "active")
                self.assertEqual(self.su.execute("SELECT ended_at FROM alarm WHERE id = %s", (al1,)).fetchone()[0], None)
        finally:
            if t.ident is not None:
                t.join(20)
        self.assertFalse(t.is_alive(), "评估那一轮结束后移出应该完成")
        r = got["r"]
        self.assertEqual((r.status_code, r.json()["status"]), (200, "retired"), r.text)
        self.assertEqual(self.q("SELECT ended_at IS NOT NULL, closed_at IS NOT NULL, close_reason, close_note, closed_by FROM alarm WHERE id = %s", al1),
                         (True, True, "other", "设备已移出", None))
        self.assertEqual(self.q("SELECT ended_at, closed_at FROM alarm WHERE id = %s", al2), (None, None))
        self.assertEqual(self.q("SELECT detail->'closed_alarms' FROM audit_log WHERE action = 'device_config.remove' AND target_id = %s "
                                "ORDER BY id DESC LIMIT 1", str(did))[0], [al1])
        self.su.execute("DELETE FROM alarm WHERE id = ANY(%s)", ([al1, al2],))
        self.assertEqual(self.q("SELECT status FROM device_asset WHERE id = %s", a1)[0], "allocated")
        r = self.req("platform-admin", "GET", f"/api/admin/projects/{self.sid}/config-devices?status=active&gateway_id={self.gid}")
        self.assertEqual(r.json()["total"], 1)
        # 部署时的资产回填不给已移出的设备重新建资产（关口 F Codex #3）
        with self.pool.connection() as c:
            registry.backfill_assets(c)
        self.assertEqual(self.q("SELECT asset_id, status FROM device WHERE id = %s", did), (None, "retired"))

    def test_replace_compares_real_category(self):
        """原位更换比实际类别，不比 legacy_kind：同落同一 legacy_kind 的另一类别 → 409（关口 F Codex #5）"""
        gid = self.gw()
        bus = self.bus(gid)
        r = self.assign(gid, bus, 7)
        self.assertEqual(r.status_code, 201, r.text)
        did = r.json()["id"]
        lk = self.q("SELECT c.legacy_kind FROM device_model m JOIN device_category c ON c.code = m.category_code WHERE m.id = %s", self.mid)[0]
        cat = f"zz_cat_{uuid.uuid4().hex[:6]}"
        self.su.execute("INSERT INTO device_category (code, name, group_name, role, legacy_kind, sort) VALUES (%s, %s, '其他', 'acq', %s, 9999)",
                        (cat, f"测试类别 {cat}", lk))
        brand = self.q("SELECT id FROM device_brand WHERE code = 'unregistered'")[0]
        mid2 = registry._draft_model(self.su, brand, cat, f"测试型号-{cat}")[0]
        aid = self.q("INSERT INTO device_asset (model_id, sn) VALUES (%s, %s) RETURNING id", mid2, f"zz-{uuid.uuid4().hex[:10]}")[0]
        self.su.execute("UPDATE device_asset SET status = 'allocated', agent_id = %s WHERE id = %s", (self.agent_a, aid))
        r = self.req("platform-admin", "POST", f"/api/admin/config-devices/{did}/replace", json={"asset_id": aid, "old_to": "repair"})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "asset_unavailable"), r.text)
        # 同类别仍可更换
        r = self.req("platform-admin", "POST", f"/api/admin/config-devices/{did}/replace", json={"asset_id": self.asset(self.agent_a), "old_to": "repair"})
        self.assertEqual(r.status_code, 200, r.text)

    # ---- 第 8 段顺手修：保留字段、协议兼容在写接口当场 422；版本内容 A→B→A、按版本区分 ----

    def gw(self):
        gid = f"gw-y{uuid.uuid4().hex[:6]}"
        self.su.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status, config_source) VALUES (%s, %s, %s, '测试网关', 'pending', 'db')",
                        (gid, self.tenant, self.sid))
        self.addCleanup(lambda: self.su.execute("UPDATE device SET status = 'retired', bus_id = NULL WHERE gateway_id = %s", (gid,)))
        return gid

    def bus(self, gid, driver="modbus_rtu", params=None):
        code = f"b{uuid.uuid4().hex[:5]}"
        r = self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/buses",
                     json={"code": code, "driver": driver, "params": params or {"link": "tcp", "host": "sim", "port": 5021}})
        self.assertEqual(r.status_code, 201, r.text)
        return code

    def assign(self, gid, bus, unit, **kw):
        return self.req("platform-admin", "POST", f"/api/admin/projects/{self.sid}/config-devices",
                        json={"asset_id": self.asset(self.agent_a), "code": f"w{uuid.uuid4().hex[:6]}", "name": "测试电表", "gateway_id": gid,
                              "bus": bus, "conn": {"unit_id": unit}, **kw})

    def test_reserved_rejected_at_write(self):
        gid = self.gw()
        r = self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/buses",
                     json={"code": "zz-r", "driver": "modbus_tcp", "params": {"driver": "lorawan_ug65", "host": "x", "port": 1}})
        self.assertEqual((r.status_code, r.json()["code"]), (422, "config_invalid"), r.text)
        self.assertIn("保留字段", r.json()["detail"])
        bus = self.bus(gid)
        r = self.req("platform-admin", "PATCH", f"/api/admin/gateways/{gid}/buses/{bus}", json={"params": {"id": "x"}})
        self.assertEqual(r.status_code, 422, r.text)
        for k in ("id", "bus", "template", "driver"):
            r = self.assign(gid, bus, 1, params={k: "x"})
            self.assertEqual((r.status_code, r.json()["code"]), (422, "config_invalid"), r.text)
        r = self.assign(gid, bus, 1)
        self.assertEqual(r.status_code, 201, r.text)
        r = self.req("platform-admin", "PATCH", f"/api/admin/config-devices/{r.json()['id']}", json={"params": {"template": "x"}})
        self.assertEqual(r.status_code, 422, r.text)

    def test_protocol_incompatible(self):
        gid = self.gw()
        bus = self.bus(gid, "lorawan_ug65", {"host": "ug65", "port": 1883})
        r = self.assign(gid, bus, 1)
        self.assertEqual((r.status_code, r.json()["code"]), (422, "config_invalid"), r.text)
        self.assertIn("协议", r.json()["detail"])

    def test_a_b_a_and_detail(self):
        gid = self.gw()
        bus = self.bus(gid)
        r = self.assign(gid, bus, 1)
        did = r.json()["id"]
        sub = lambda: self.req("platform-admin", "POST", f"/api/admin/gateways/{gid}/configs", json={}).json()   # noqa: E731
        a = sub()
        self.req("platform-admin", "PATCH", f"/api/admin/config-devices/{did}", json={"overrides": {"params": {"ct_ratio": 40}}})
        b = sub()
        self.req("platform-admin", "PATCH", f"/api/admin/config-devices/{did}", json={"overrides": {}})
        a2 = sub()
        self.assertEqual([x["seq"] for x in (a, b, a2)], [1, 2, 3])
        self.assertNotEqual(a["cfg_version"], b["cfg_version"])
        self.assertEqual(a["cfg_version"], a2["cfg_version"])
        d1 = self.req("agent_demo", "GET", f"/api/admin/gateways/{gid}/configs/1").json()
        d3 = self.req("agent_demo", "GET", f"/api/admin/gateways/{gid}/configs/3").json()
        self.assertEqual(d1["content"], d3["content"])
        self.assertEqual(self.req("agent_demo", "GET", f"/api/admin/gateways/{gid}/configs/9").status_code, 404)
        self.assertEqual(self.req("demo-admin", "GET", f"/api/admin/gateways/{gid}/configs/1").status_code, 403)

    def test_split_by_profile_version(self):
        """同一型号两台设备钉不同点表版本 → 配置包里两份模板，带版本区分。"""
        gid = self.gw()
        bus = self.bus(gid)
        p1 = self.q("SELECT id FROM model_profile WHERE model_id = %s AND status = 'published' ORDER BY id LIMIT 1", self.mid)[0]
        p2 = self.q("INSERT INTO model_profile (model_id, variant_id, version, transport, content, status, published_at) "
                    "SELECT model_id, variant_id, (SELECT max(version) + 1 FROM model_profile WHERE model_id = %s), transport, content, 'published', now() "
                    "FROM model_profile WHERE id = %s RETURNING id", self.mid, p1)[0]
        try:
            self.assertEqual(self.assign(gid, bus, 1, profile_id=p1).status_code, 201)
            self.assertEqual(self.assign(gid, bus, 2, profile_id=p2).status_code, 201)
            with self.pool.connection() as c:
                pack, errs = siteconf.build_pack(c, gid)
            self.assertEqual(errs, [])
            self.assertEqual(sorted(v["profile_id"] for v in pack["profiles"].values()), sorted([p1, p2]))
            self.assertEqual(len({d["template"] for d in pack["devices"]}), 2)
        finally:
            pass
