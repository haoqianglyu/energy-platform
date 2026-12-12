"""P2-32 自定义点（`x_` 前缀）：开关 CUSTOM_POINTS（默认关）。

- 关：`x_` 点照旧报「不在标准 key 字典」，发布校验 / 上传预演 / admin/me 与改动前一字不差；
- 开：键名、名称、单位齐全的 `x_` 点放行，缺名称 / 单位、键名不合规、型号默认告警引用 `x_` 点都拦；
- 下发：网关白名单没有 name，拼包时去掉，网关照收；
- 库用例（要 TEST_DB_DSN）：配入时 `x_` 点的名称、单位写进 point，实时页、历史曲线按它显示。
"""
import contextlib
import os
import unittest
from pathlib import Path
from unittest import mock

from newco import api  # noqa: F401  先加载 api（api_admin 由它挂载）
from newco import api_admin, cfgcheck, pointmap, pollplan, registry, siteconf, twin_auto
from tests.test_point_types import ext_conn

ROOT = Path(__file__).resolve().parent.parent
DSN = os.environ.get("TEST_DB_DSN")
NOT_IN_DICT = "测点 'x_motor_temp' 不在标准 key 字典（device_types.KEYS）里"
X = {"key": "x_motor_temp", "addr": 2, "type": "uint16", "unit": "°C", "name": "电机温度"}
STD = {"key": "p_total", "addr": 0, "type": "float32", "unit": "kW"}


def env(on: bool):
    return mock.patch.dict(os.environ, {"CUSTOM_POINTS": "1" if on else "0"})


def content(*points, alarms=None):
    c = {"polls": [{"fc": 3, "start": 0, "count": 8}], "points": list(points)}
    if alarms is not None:
        c["alarms"] = alarms
    return c


class SwitchTest(unittest.TestCase):
    def test_default_off(self):
        with mock.patch.dict(os.environ, {}):
            os.environ.pop("CUSTOM_POINTS", None)
            self.assertFalse(registry.custom_points())

    def test_off_rejected_as_before(self):
        with env(False):
            self.assertEqual(registry.validate_profile(content(STD, X)), [NOT_IN_DICT])
            # 告警引用 x_ 点：关时不多报一条（和改动前同样只有「不在字典」）
            al = [{"code": "a1", "key": "x_motor_temp", "op": ">", "threshold": 80}]
            self.assertEqual(registry.validate_profile(content(STD, X, alarms=al)), [NOT_IN_DICT])
            r = pollplan.plan([{"row": 2, "addr": 0, "key": "x_motor_temp", "type": "uint16", "unit": "°C", "name": "电机温度"}])
        self.assertIn(NOT_IN_DICT, r["rows"][0]["errors"])
        self.assertNotIn("name", r["content"]["points"][0])   # 关时上传预演拼出的点表也不带 name

    def test_on_accepts_valid(self):
        with env(True):
            self.assertEqual(registry.validate_profile(content(STD, X)), [])
            self.assertEqual(registry.validate_profile(content(dict(X, unit=""))), [])   # 无量纲：单位写空串
            self.assertEqual(registry.validate_profile(content(dict(X, range=[0, 150]))), [])

    def test_on_rejects_bad(self):
        cases = [
            (dict(X, name=""), "必须带名称"), (dict(X, name="  "), "必须带名称"), ({k: v for k, v in X.items() if k != "name"}, "必须带名称"),
            (dict(X, name="温" * 41), "必须带名称"), ({k: v for k, v in X.items() if k != "unit"}, "必须带单位"),
            (dict(X, unit=None), "必须带单位"), (dict(X, unit="u" * 33), "必须带单位"),
            (dict(X, key="x_"), "键名只能是"), (dict(X, key="x_Motor"), "键名只能是"), (dict(X, key="x_a.b"), "键名只能是"),
            (dict(X, key="x_" + "a" * 41), "键名只能是"), (dict(X, range=[5, 1]), "range 必须是"),
        ]
        with env(True):
            for p, want in cases:
                errs = registry.validate_profile(content(p))
                self.assertTrue(any(want in e for e in errs), (p, errs))
            al = [{"code": "a1", "key": "x_motor_temp", "op": ">", "threshold": 80}]
            self.assertEqual(registry.validate_profile(content(X, alarms=al)),
                             ["告警 a1 引用的是自定义测点 x_motor_temp：自定义点只显示和画曲线，不能配默认告警"])
            # 标准点照旧查字典（单位不一致）
            self.assertTrue(any("与字典不一致" in e for e in registry.validate_profile(content(dict(STD, unit="W")))))

    def test_plan_on(self):
        rows = [{"row": 2, "addr": 0, "key": "p_total", "type": "float32", "unit": "kW", "name": "忽略"},
                {"row": 3, "addr": 2, "key": "x_motor_temp", "type": "uint16", "unit": "°C", "name": "电机温度"},
                {"row": 4, "addr": 3, "key": "x_no_name", "type": "uint16", "unit": ""}]
        with env(True):
            r = pollplan.plan(rows)
        self.assertEqual([x["errors"] for x in r["rows"][:2]], [[], []])
        self.assertTrue(any("必须带名称" in e for e in r["rows"][2]["errors"]), r["rows"][2])
        self.assertEqual([p.get("name") for p in r["content"]["points"]], [None, "电机温度", ""])   # 标准点不写 name
        self.assertEqual(r["gateway_errors"], [])   # 网关白名单没有 name：预演按下发时的形状查

    def test_plan_row_name_needs_switch(self):
        """开关关：PlanRow 多带 name 同 main 按多余字段 422；开时收（评审 r1）。"""
        from pydantic import ValidationError
        from newco.api_admin_models import PlanRow
        with env(False):
            with self.assertRaises(ValidationError) as cm:
                PlanRow(addr=0, key="p_total", name="x")
            self.assertEqual(cm.exception.errors()[0]["type"], "extra_forbidden")
            with self.assertRaises(ValidationError):
                PlanRow.model_validate({"addr": 0, "key": "p_total", "name": None})   # 显式 null 也拒（Codex r2）
            self.assertIsNone(PlanRow(addr=0, key="p_total").name)
        with env(True):
            self.assertEqual(PlanRow(addr=0, key="x_a", name="甲").name, "甲")

    def test_compose_passes_switch(self):
        """api 容器的 environment 要列出 CUSTOM_POINTS，不然 .env 里设了也读不到（Codex r2）。"""
        import pathlib
        txt = pathlib.Path(__file__).resolve().parents[1].joinpath("compose.yaml").read_text(encoding="utf-8")
        self.assertIn("CUSTOM_POINTS: ${CUSTOM_POINTS:-0}", txt)

    def test_admin_me_features(self):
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
        self.assertNotIn("custom_points", off["features"])
        self.assertEqual(on["features"], {**off["features"], "custom_points": True})

    def test_repo_pointmap_unchanged_when_on(self):
        with env(True):
            for name, td in registry.load_templates().items():
                self.assertEqual(registry.validate_profile(registry.template_content(td)), [], name)


class DownstreamTest(unittest.TestCase):
    def test_pack_strips_name(self):
        """拼包：x_ 点的 name 不下发（网关结构白名单没有它），其余照旧；网关能加载。"""
        c = ext_conn(ROOT / "config" / "site-sim.yaml", dict(X, addr=0x7000))
        c.devs[0][7]["polls"].append({"fc": 3, "start": 0x7000, "count": 1})
        pack, errs = siteconf.build_pack(c, c.gw[0])
        self.assertEqual(errs, [])
        pts = [p for t in pack["templates"].values() for p in t["points"] if p["key"] == "x_motor_temp"]
        self.assertEqual(pts, [{k: v for k, v in X.items() if k != "name"} | {"addr": 0x7000}])
        self.assertEqual(cfgcheck.check_config(pack, pack["gateway"]), [])
        self.assertNotIn("min_gateway_version", pack)
        self.assertEqual(registry.gateway_point(STD), STD)

    def test_twin_auto_dictionary_only(self):
        self.assertNotIn("x_motor_temp", twin_auto.KEYS)   # 孪生图自动取点只认字典里的（twin_auto.py 的 key not in KEYS）

    def test_parser_tolerates(self):
        t = pointmap._load_templates({"templates": {"t": content(STD, X)}})["t"]
        self.assertIn("x_motor_temp", t.points)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class RealtimeDbTest(unittest.TestCase):
    """配入（_precreate_points）写 point 的名称、单位；实时页、历史曲线测点表、历史曲线都按它显示。"""
    STATION, DEV = "tst-xpt", "tst-xpt-m1"

    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True})
        cls._orig, api.pool = api.pool, cls.pool
        cls.addClassCleanup(cls._restore)
        cls.cleanup()
        cls.tenant, ou = cls.su.execute("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'").fetchone()
        sid, tz = cls.su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name) VALUES (%s, %s, %s, '测试站·自定义点') "
                                 "RETURNING id, timezone", (cls.tenant, ou, cls.STATION)).fetchone()
        cls.st = {"id": sid, "code": cls.STATION, "name": "测试站·自定义点", "tz": tz}
        cls.did = cls.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind) VALUES (%s, %s, %s, '变频器', 'meter') "
                                 "RETURNING id", (cls.tenant, sid, cls.DEV)).fetchone()[0]

    @classmethod
    def cleanup(cls):
        sub = "(SELECT d.id FROM device d JOIN station s ON s.id = d.station_id WHERE s.code = %s)"
        cls.su.execute(f"DELETE FROM telemetry WHERE point_id IN (SELECT id FROM point WHERE device_id IN {sub})", (cls.STATION,))
        cls.su.execute(f"DELETE FROM point WHERE device_id IN {sub}", (cls.STATION,))
        cls.su.execute("DELETE FROM device WHERE station_id IN (SELECT id FROM station WHERE code = %s)", (cls.STATION,))
        cls.su.execute("DELETE FROM station WHERE code = %s", (cls.STATION,))

    @classmethod
    def _restore(cls):
        try:
            cls.cleanup()
        finally:
            api.pool = cls._orig
            cls.pool.close()
            cls.su.close()

    def test_names_from_profile(self):
        from newco import api_admin_devcfg as devcfg
        devcfg._precreate_points(self.su, self.tenant, self.did, content(STD, X))
        for key, v in (("p_total", 12.5), ("x_motor_temp", 61.0)):
            self.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) SELECT clock_timestamp(), %s, id, %s, "
                            "'GOOD', 'GOOD' FROM point WHERE device_id = %s AND key = %s", (self.tenant, v, self.did, key))

        def shown():
            rt = {p["key"]: (p["name"], p["unit"]) for d in api._realtime(self.st)["devices"] for p in d["points"]}
            hp = {p["key"]: (p["name"], p["unit"]) for g in api.history_points(self.st)["groups"] for p in g["points"]}
            with self.pool.connection() as c:
                r = api._resolve_point(c, self.st, f"{self.DEV}:x_motor_temp")
            return rt, hp, (r["name"], r["unit"])
        rt, hp, res = shown()
        self.assertEqual(rt["x_motor_temp"], ("电机温度", "°C"))
        self.assertEqual(hp["x_motor_temp"], ("电机温度", "°C"))
        self.assertEqual(res, ("电机温度", "°C"))
        self.assertEqual(rt["p_total"][1], "kW")   # 标准点照旧按字典
        self.assertEqual(self.su.execute("SELECT name FROM point WHERE device_id = %s AND key = 'p_total'", (self.did,)).fetchone()[0], "")
        # 换点表版本改了名称：跟着改；标准点不受影响
        devcfg._precreate_points(self.su, self.tenant, self.did, content(STD, dict(X, name=" 电机绕组温度 ", unit="K")))
        self.assertEqual(shown()[0]["x_motor_temp"], ("电机绕组温度", "K"))   # 名称去空白存；单位跟着点表改（评审 r1）

    def test_api_role_can_upsert(self):
        """生产 api 账号 newco_api 只有 point 的 INSERT 和几列 UPDATE：ON CONFLICT DO UPDATE SET name, unit 要迁移 99zy 的权限（Codex r1）。"""
        from newco import api_admin_devcfg as devcfg
        with self.su.transaction():
            self.su.execute("SET LOCAL ROLE newco_api")
            devcfg._precreate_points(self.su, self.tenant, self.did, content(STD, dict(X, name="角色测试")))
            devcfg._precreate_points(self.su, self.tenant, self.did, content(STD, dict(X, name="角色测试 2")))
        self.assertEqual(self.su.execute("SELECT name FROM point WHERE device_id = %s AND key = 'x_motor_temp'", (self.did,)).fetchone()[0], "角色测试 2")

    def test_stale_skips_custom(self):
        """自定义点不参与诊断和告警：超时快照（diag_task）里没有 x_ 点（Codex r1）。"""
        from newco import api_admin_devcfg as devcfg
        from newco import diag_task
        devcfg._precreate_points(self.su, self.tenant, self.did, content(STD, X))
        self.su.execute("DELETE FROM telemetry WHERE point_id IN (SELECT id FROM point WHERE device_id = %s)", (self.did,))   # 别的用例写过新数
        self.su.execute("UPDATE point SET status = 'active', expected_interval_s = 1 WHERE device_id = %s", (self.did,))
        self.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) SELECT now() - interval '2 hours', %s, id, 1, "
                        "'GOOD', 'GOOD' FROM point WHERE device_id = %s", (self.tenant, self.did))
        out = {"stale": {}}
        diag_task.stale_snapshot(self.su, {"id": self.st["id"]}, {"point_stale": {"max_age_s": 60}, "lora_offline": {}}, out)
        self.assertEqual(out["stale"].get(self.DEV), ["p_total"])   # 标准点照旧判超时，x_ 点不判


if __name__ == "__main__":
    unittest.main()
