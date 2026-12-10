"""P1-13a 用电分类：迁移 99zl（约束、种子、回填、回滚）、总表口径从 rated.role 切到 energy_meter.is_total、三个只读接口的权限。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_energy_category_db

纯逻辑用例直接跑；库用例要 TEST_DB_DSN（CI 的 python-tests 有临时库），没设时跳过。库用例自己建站（借演示站的租户和组织节点），
用完删掉；接口和看板函数走 newco_api 账号的连接池（同时验证库授权够用）。
"""
import os
import re
import unittest
import uuid
from pathlib import Path
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import api_admin_devcfg as devcfg
from newco import energy
from newco.errors import ApiError

DSN = os.environ.get("TEST_DB_DSN")
MIGRATION = Path(__file__).resolve().parent.parent / "deploy" / "db" / "init" / "99zl-energy-category.sql"
PATHS = ("/api/admin/energy-categories", "/api/admin/projects/{station_id}/energy-meters", "/api/admin/projects/{station_id}/areas")
CUSTOMER_SIDE = ("demo-admin", "east", "demo-operator", "viewer", "ai-agent")


def _strip_tx(sql: str) -> str:
    """去掉整文件的 BEGIN / COMMIT，放进测试自己的事务里跑（跑完整体回滚，不改共用的测试库）。"""
    return re.sub(r"^\s*(BEGIN|COMMIT);\s*$", "", sql, flags=re.M)


def rollback_sql() -> str:
    """迁移文件头注释里的反向 SQL（PR 描述里是同一段）：测的就是写在那里的这一段。"""
    lines = MIGRATION.read_text(encoding="utf-8").splitlines()
    start = next(i for i, x in enumerate(lines) if x.startswith("-- 回滚"))
    body = []
    for x in lines[start + 1:]:
        if not x.startswith("--   "):
            break
        body.append(x[5:])
    return "\n".join(body)


class EnergyPureTest(unittest.TestCase):
    def test_over_total_tolerance(self):
        """容差 = max(总表电量 × 2 %, 1 kWh)，比例和下限可由环境变量改；不合法的值用缺省。"""
        with mock.patch.dict(os.environ, {energy.TOL_PCT_ENV: "", energy.TOL_MIN_ENV: ""}):
            self.assertEqual((energy.over_total_tolerance_kwh(1000), energy.over_total_tolerance_kwh(10)), (20.0, 1.0))
        with mock.patch.dict(os.environ, {energy.TOL_PCT_ENV: "5", energy.TOL_MIN_ENV: "0.5"}):
            self.assertEqual((energy.over_total_tolerance_kwh(100), energy.over_total_tolerance_kwh(4)), (5.0, 0.5))
        with mock.patch.dict(os.environ, {energy.TOL_PCT_ENV: "abc", energy.TOL_MIN_ENV: "-3"}):
            self.assertEqual(energy.over_total_tolerance_kwh(1000), 20.0)

    def test_endpoints_documented_as_devices_read(self):
        spec = api.app.openapi()
        for p in PATHS:
            op = spec["paths"][p]["get"]
            self.assertEqual((op["x-permission"]["feature"], op["x-permission"]["write"]), ("devices", False), p)
        # 写接口（P1-13b）的权限文档见 tests/test_energy_write_db.py

    def test_rollback_sql_shape(self):
        """反向 SQL 先备份再删，最后删台账行；不在 deploy/db/init/ 下单独成文件（会被当正向迁移执行）。"""
        sql = rollback_sql()
        self.assertLess(sql.index("energy_meter_backup_99zl"), sql.index("DROP TABLE"))
        self.assertLess(sql.index("device_area_backup_99zl"), sql.index("DROP COLUMN IF EXISTS area_id"))
        self.assertTrue(sql.rstrip().endswith("DELETE FROM schema_migrations WHERE filename = '99zl-energy-category.sql';\nCOMMIT;"))
        self.assertEqual(list(MIGRATION.parent.glob("*rollback*")), [])


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class EnergyDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool

        from newco import auth
        cls.psycopg, cls.auth = psycopg, auth
        cls._flag = os.environ.get("ENERGY_CONFIG")
        os.environ["ENERGY_CONFIG"] = "1"
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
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
        cls.agent_b = q("INSERT INTO agent (code, name) VALUES (%s, %s) RETURNING id", f"zz-en-{cls.tag}", f"测试代理乙 {cls.tag}")[0]
        cls.tenant, cls.ou = q("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'")

    @classmethod
    def _finish(cls):
        try:
            sids = cls.stations
            if sids:
                cls.su.execute("DELETE FROM telemetry WHERE point_id IN (SELECT p.id FROM point p JOIN device d ON d.id = p.device_id "
                               "WHERE d.station_id = ANY(%s))", (sids,))
                cls.su.execute("DELETE FROM point WHERE device_id IN (SELECT id FROM device WHERE station_id = ANY(%s))", (sids,))
                cls.su.execute("DELETE FROM device WHERE station_id = ANY(%s)", (sids,))         # energy_meter 跟着级联删
                cls.su.execute("DELETE FROM station WHERE id = ANY(%s)", (sids,))                # 区域、项目细分跟着级联删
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
        code = f"zz-en-{uuid.uuid4().hex[:8]}"
        sid, tz = self.q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, '测试站·用电分类', %s) "
                         "RETURNING id, timezone", self.tenant, self.ou, code, agent or self.agent_a)
        self.stations.append(sid)
        return {"id": sid, "code": code, "name": "测试站·用电分类", "tz": tz, "tenant_id": self.tenant}

    def dev(self, st, code, kind="meter", rated="{}"):
        return self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, rated) VALUES (%s, %s, %s, %s, %s, %s::jsonb) RETURNING id",
                      self.tenant, st["id"], code, "测试 " + code, kind, rated)[0]

    def point(self, did, key="p_total"):
        return self.q("INSERT INTO point (tenant_id, device_id, key, status, expected_interval_s) VALUES (%s, %s, %s, 'active', 5) RETURNING id",
                      self.tenant, did, key)[0]

    def feed(self, pid, v):
        self.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) "
                        "VALUES (clock_timestamp(), %s, %s, %s, 'GOOD', 'GOOD')", (self.tenant, pid, v))

    def meter_cfg(self, did, **cols):
        cols = {"is_total": False, **cols}
        names = ", ".join(cols)
        self.su.execute(f"INSERT INTO energy_meter (device_id, {names}) VALUES (%s, {', '.join(['%s'] * len(cols))})", (did, *cols.values()))

    def preset(self, cat, name):
        return self.q("SELECT id FROM energy_subitem WHERE station_id IS NULL AND category_code = %s AND name = %s", cat, name)[0]

    def fresh(self):
        with api._cache_lock:
            api._cache.clear()

    # ---------- 迁移 ----------
    def test_migration_twice_keeps_admin_edits(self):
        """连跑两遍不报错、结果相同；平台管理员改过的大类名称、改过名的预置细分，重跑不覆盖、不按旧名补回来。"""
        sql = MIGRATION.read_text(encoding="utf-8")
        snap = lambda: (self.su.execute("SELECT code, name, std_code, sort, status FROM energy_category ORDER BY sort").fetchall(),   # noqa: E731
                        self.su.execute("SELECT category_code, name, std_code FROM energy_subitem WHERE station_id IS NULL ORDER BY id").fetchall(),
                        self.su.execute("SELECT device_id, is_total, category_code, subitem_id FROM energy_meter ORDER BY device_id").fetchall())
        self.su.execute(sql)
        before = snap()
        self.su.execute(sql)
        self.assertEqual(snap(), before)
        cats, subs, _ = before
        self.assertEqual([(c[0], c[1], c[2], c[4]) for c in cats],
                         [("hvac", "暖通空调", None, "active"), ("lighting", "照明", None, "active"), ("production", "生产加工", None, "active"),
                          ("power", "动力", None, "active"), ("office", "办公", None, "active"), ("other", "其他", None, "active")])
        self.assertEqual(subs, [("hvac", "主机", None), ("hvac", "水泵", None), ("hvac", "冷却塔", None), ("hvac", "末端", None),
                                ("power", "空压", None), ("power", "电梯", None), ("power", "给排水", None), ("power", "通风", None)])
        host = self.preset("hvac", "主机")
        self.su.execute("UPDATE energy_category SET name = 'zz 空调' WHERE code = 'hvac'")
        self.su.execute("UPDATE energy_subitem SET name = 'zz 冷机' WHERE id = %s", (host,))
        try:
            self.su.execute(sql)
            self.assertEqual(self.q("SELECT name FROM energy_category WHERE code = 'hvac'")[0], "zz 空调")
            self.assertEqual(self.q("SELECT count(*) FROM energy_subitem WHERE station_id IS NULL AND name = '主机'")[0], 0)
        finally:
            self.su.execute("UPDATE energy_category SET name = '暖通空调' WHERE code = 'hvac'")
            self.su.execute("UPDATE energy_subitem SET name = '主机' WHERE id = %s", (host,))

    def test_backfill_seed_stations(self):
        """显式对照表：冷站总进线表 → 总表，两块主机电表 → 暖通空调 / 主机；空压演示站和实验台的电表 → 动力 / 空压。"""
        rows = dict(((r[0], r[1]), r[2:]) for r in self.su.execute(
            "SELECT s.code, d.code, em.is_total, em.category_code, sub.name FROM energy_meter em JOIN device d ON d.id = em.device_id "
            "JOIN station s ON s.id = d.station_id LEFT JOIN energy_subitem sub ON sub.id = em.subitem_id "
            "WHERE s.code IN ('st-chiller-01', 'st-demo-01', 'st-lab-01')").fetchall())
        self.assertEqual(rows[("st-chiller-01", "meter-main")], (True, None, None))
        self.assertEqual(rows[("st-chiller-01", "meter-ch1")], (False, "hvac", "主机"))
        self.assertEqual(rows[("st-chiller-01", "meter-ch2")], (False, "hvac", "主机"))
        for k in (("st-demo-01", "meter-c1"), ("st-demo-01", "meter-c3"), ("st-lab-01", "meter-c1")):
            self.assertEqual(rows[k], (False, "power", "空压"), k)
        # 种子建的电表（位号 meter-*；别的库测试会往演示站里加自己的表，不算）都有配置行；非电表一行都没有
        self.assertEqual(self.q("SELECT count(*) FROM device d JOIN station s ON s.id = d.station_id WHERE s.code IN "
                                "('st-chiller-01', 'st-demo-01', 'st-demo-02', 'st-demo-03', 'st-lab-01') AND d.kind = 'meter' "
                                "AND d.code LIKE 'meter-%%' AND NOT EXISTS (SELECT 1 FROM energy_meter em WHERE em.device_id = d.id)")[0], 0)
        self.assertEqual(self.q("SELECT count(*) FROM energy_meter em JOIN device d ON d.id = em.device_id WHERE d.kind <> 'meter'")[0], 0)

    def test_backfill_rated_role_without_overwrite(self):
        """rated.role = main 的电表（含已移出的）回填成总表；已有配置行的不覆盖；不是电表的不回填。"""
        st = self.station()
        a = self.dev(st, "zz-ma", rated='{"role": "main"}')
        r = self.dev(st, "zz-mr", rated='{"role": "main"}')
        self.su.execute("UPDATE device SET status = 'retired' WHERE id = %s", (r,))
        b = self.dev(st, "zz-mb", rated='{"role": "main"}')
        self.meter_cfg(b, category_code="other")
        c = self.dev(st, "zz-c", kind="compressor", rated='{"role": "main"}')
        self.su.execute(MIGRATION.read_text(encoding="utf-8"))
        got = dict((x[0], x[1:]) for x in self.su.execute(
            "SELECT device_id, is_total, category_code FROM energy_meter WHERE station_id = %s", (st["id"],)).fetchall())
        self.assertEqual(got, {a: (True, None), r: (True, None), b: (False, "other")})
        self.assertNotIn(c, got)

    def test_constraints(self):
        """各 CHECK / 外键 / 触发器：违反的一律报错，不落库。"""
        E = self.psycopg.errors
        st, other = self.station(), self.station()
        m, m2, comp = self.dev(st, "zz-m"), self.dev(st, "zz-m2"), self.dev(st, "zz-c", kind="compressor")
        mo = self.dev(other, "zz-mo")
        host, pump, air = self.preset("hvac", "主机"), self.preset("hvac", "水泵"), self.preset("power", "空压")
        own = self.q("INSERT INTO energy_subitem (category_code, station_id, name) VALUES ('hvac', %s, 'zz 自建') RETURNING id", other["id"])[0]
        bad = [
            (E.CheckViolation, {"is_total": True, "category_code": "hvac"}),                      # 总表不填大类
            (E.CheckViolation, {"is_total": True, "category_code": "hvac", "subitem_id": host}),
            (E.CheckViolation, {"subitem_id": host}),                                             # 有细分必须有大类
            (E.ForeignKeyViolation, {"category_code": "power", "subitem_id": host}),             # 细分不属于这个大类
            (E.ForeignKeyViolation, {"category_code": "nope"}),
            (E.CheckViolation, {"category_code": "hvac", "subitem_id": own}),                     # 别的项目自建的细分
            (E.CheckViolation, {"station_id": other["id"]}),                                      # station_id 与设备不一致
            (E.CheckViolation, {"parent_meter_id": m}),                                           # 上级不能是自己
        ]
        for err, cols in bad:
            with self.subTest(cols=cols), self.assertRaises(err):
                self.meter_cfg(m, **cols)
        with self.assertRaises(E.CheckViolation):
            self.meter_cfg(comp)                                                                  # 只给电表
        self.meter_cfg(m, category_code="hvac", subitem_id=pump)                                  # 合法：平台预置
        self.meter_cfg(mo, category_code="hvac", subitem_id=own)                                  # 合法：本项目自建
        self.meter_cfg(m2, category_code="power", subitem_id=air, parent_meter_id=m)
        self.assertEqual(self.q("SELECT station_id FROM energy_meter WHERE device_id = %s", m)[0], st["id"])   # 不填 station_id 时跟设备走
        with self.assertRaises(E.CheckViolation):
            self.su.execute("UPDATE energy_meter SET is_total = true WHERE device_id = %s", (m,))
        with self.assertRaises(E.CheckViolation):
            self.su.execute("UPDATE device SET station_id = %s WHERE id = %s", (other["id"], m))   # 有用电配置的设备不能换项目
        with self.assertRaises(E.CheckViolation):
            self.su.execute("UPDATE energy_subitem SET station_id = %s WHERE id = %s", (st["id"], own))
        with self.assertRaises(E.ForeignKeyViolation):
            self.su.execute("UPDATE energy_subitem SET category_code = 'power' WHERE id = %s", (pump,))   # 被引用的细分不能换大类
        # 区域：同项目、不等于自己、不成环；删区域只把设备的 area_id 置空
        ar = lambda sid, name, parent=None: self.q(   # noqa: E731
            "INSERT INTO station_area (station_id, parent_id, name, kind) VALUES (%s, %s, %s, 'building') RETURNING id", sid, parent, name)[0]
        b1 = ar(st["id"], "1 号楼")
        f1 = ar(st["id"], "1 层", b1)
        r1 = ar(st["id"], "101", f1)
        bo = ar(other["id"], "别的楼")
        with self.assertRaises(E.ForeignKeyViolation):
            ar(st["id"], "跨项目", bo)
        with self.assertRaises(E.CheckViolation):
            self.su.execute("UPDATE station_area SET parent_id = id WHERE id = %s", (b1,))
        with self.assertRaises(E.CheckViolation):
            self.su.execute("UPDATE station_area SET parent_id = %s WHERE id = %s", (r1, b1))     # 成环
        with self.assertRaises(E.ForeignKeyViolation):
            self.su.execute("UPDATE device SET area_id = %s WHERE id = %s", (bo, m))               # 别的项目的区域
        self.su.execute("UPDATE device SET area_id = %s WHERE id = %s", (r1, comp))
        self.su.execute("DELETE FROM station_area WHERE id = %s", (r1,))
        self.assertEqual(self.q("SELECT area_id, station_id FROM device WHERE id = %s", comp), (None, st["id"]))
        # 上级电表被删 → 置空；设备删掉 → 配置行跟着删
        self.su.execute("DELETE FROM device WHERE id = %s", (m,))
        self.assertEqual(self.q("SELECT parent_meter_id FROM energy_meter WHERE device_id = %s", m2)[0], None)
        self.assertIsNone(self.q("SELECT 1 FROM energy_meter WHERE device_id = %s", m))

    def test_rollback_sql_then_forward_again(self):
        """文件头里的反向 SQL：先备份用电配置和 device.area_id 到 *_backup_99zl，再删 4 张表和 area_id、删台账行；之后正迁再跑一遍能回来。
        整个过程在一个事务里，最后回滚（不改共用的测试库）。"""
        st = self.station()
        m = self.dev(st, "zz-rb")
        self.meter_cfg(m, is_total=True)
        area = self.q("INSERT INTO station_area (station_id, name) VALUES (%s, 'zz 区') RETURNING id", st["id"])[0]
        self.su.execute("UPDATE device SET area_id = %s WHERE id = %s", (area, m))
        with self.su.transaction(force_rollback=True):
            self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL, "
                            "applied_at timestamptz NOT NULL DEFAULT now(), run_count integer NOT NULL DEFAULT 1)")
            self.su.execute("INSERT INTO schema_migrations (filename, sha256) VALUES ('99zl-energy-category.sql', 'x') ON CONFLICT DO NOTHING")
            self.su.execute(_strip_tx(rollback_sql()))
            left = self.su.execute("SELECT relname FROM pg_class WHERE relname IN ('energy_category', 'energy_subitem', 'station_area', "
                                   "'energy_meter') AND relkind = 'r'").fetchall()
            self.assertEqual(left, [])
            self.assertIsNone(self.q("SELECT 1 FROM information_schema.columns WHERE table_name = 'device' AND column_name = 'area_id'"))
            self.assertIsNone(self.q("SELECT 1 FROM schema_migrations WHERE filename = '99zl-energy-category.sql'"))
            self.assertEqual(self.q("SELECT is_total FROM energy_meter_backup_99zl WHERE device_id = %s", m)[0], True)
            self.assertEqual(self.q("SELECT area_id FROM device_area_backup_99zl WHERE device_id = %s", m)[0], area)
            self.assertEqual(self.q("SELECT name FROM station_area_backup_99zl WHERE id = %s", area)[0], "zz 区")
            # 回退后的旧代码按 rated.role 判总表：迁移没动 rated，冷站的总表还在
            self.assertEqual(self.q("SELECT rated->>'role' FROM device d JOIN station s ON s.id = d.station_id "
                                    "WHERE s.code = 'st-chiller-01' AND d.code = 'meter-main'")[0], "main")
            self.su.execute(_strip_tx(MIGRATION.read_text(encoding="utf-8")))
            self.assertEqual(self.q("SELECT count(*) FROM energy_category")[0], 6)
            self.assertEqual(self.q("SELECT em.is_total FROM energy_meter em JOIN device d ON d.id = em.device_id JOIN station s "
                                    "ON s.id = d.station_id WHERE s.code = 'st-chiller-01' AND d.code = 'meter-main'")[0], True)

    # ---------- 总表口径 ----------
    def test_total_meter_comes_from_energy_meter_only(self):
        """A 只有 rated.role = main、没有配置行；B 有 is_total 行、没有 rated.role：实时总功率、历史「全站总功率」、
        冷站今日电量、「总表已移出」判断、移回时的总表冲突，全都只认 B。"""
        st = self.station()
        a, b, c = self.dev(st, "zz-a", rated='{"role": "main"}'), self.dev(st, "zz-b"), self.dev(st, "zz-c")
        self.meter_cfg(b, is_total=True)
        self.meter_cfg(c, category_code="other")      # 有配置行但不是总表：实时总功率不能把它算成总表（钉 _realtime 的 total_ids）
        pa, pb, pc = self.point(a), self.point(b), self.point(c)
        ea, eb = self.point(a, "energy_imp_kwh"), self.point(b, "energy_imp_kwh")
        for p, v in ((pa, 100.0), (pb, 30.0), (pc, 10.0)):
            self.feed(p, v)
        with self.pool.connection() as conn:
            self.assertEqual(api._site_power_rows(conn, st["id"]), [(pb, 5, True)])
            self.assertFalse(api._main_meter_removed(conn, st["id"]))
            self.assertEqual(api._resolve_point(conn, st, "site:p_total")["device_name"], "总进线电表")
        self.assertEqual(api._realtime(st)["process"]["total_kw"], 30.0)
        used = []

        def fake_compute(conn, meters, t0, t1, now, tz):   # 不真的算电量（要小时聚合），只记下今天那段用了哪些表
            if not used:
                used.append(sorted(m.code for m in meters))
            return {m.id: energy.Calc(kwh={t0: 12.3}, present={t0}, expected={t0}) for m in meters}
        scene = {"refs": {"p1": "zz-c:p_total"}, "derived": {}, "_compiled": {}, "_order": []}
        with mock.patch.object(api, "_scene", return_value=scene), mock.patch.object(energy, "compute", side_effect=fake_compute):
            self.fresh()
            self.assertEqual(api._scene_env(st)["env"]["energy_today"], 12.3)
            self.assertEqual(used, [["zz-b"]])
        d = {"kind": "meter", "id": a, "code": "zz-a", "station_id": st["id"]}
        with self.pool.connection() as conn:
            devcfg._meter_conflict(conn, d, None, False)                 # A 不是总表：不查总表冲突
            with self.assertRaises(ApiError) as cm:
                devcfg._meter_conflict(conn, d, None, True)              # A 若是总表：本站已有在用的总表 B，要确认
            self.assertEqual((cm.exception.code, cm.exception.extra), ("multi_total_confirm", {"total_meters": ["zz-b"]}))
            self.assertEqual(devcfg._meter_conflict(conn, d, None, True, True), ["zz-b"])   # 带确认放行，返回现有总表
        # B 移出：A 仍不算总表 → 按在用的 A + C 合计，带「总表已移出」说明；今日电量取不到总表
        self.su.execute("UPDATE device SET status = 'retired' WHERE id = %s", (b,))
        with self.pool.connection() as conn:
            self.assertEqual(sorted(api._site_power_rows(conn, st["id"])), sorted([(pa, 5, False), (pc, 5, False)]))
            self.assertTrue(api._main_meter_removed(conn, st["id"]))
        proc = api._realtime(st)["process"]
        self.assertEqual((proc["total_kw"], proc["total_note"]), (110.0, api.MAIN_REMOVED_NOTE))
        # P1-15：没有在用的总表 → 今日电量 = 全部在用分表之和（A + C，各 12.3）；A 的 rated.role 不让它变成总表
        with mock.patch.object(api, "_scene", return_value=scene), mock.patch.object(energy, "compute", side_effect=fake_compute):
            self.fresh()
            used.clear()
            self.assertAlmostEqual(api._scene_env(st)["env"]["energy_today"], 24.6)
            self.assertEqual(used, [["zz-a", "zz-c"]])

    def test_multi_total_power_sums_all_totals(self):
        """多块在用总表（多路进线）：全站总功率 = 全部在用总表之和（同用能分析电量口径），不只取一块、不加分表；
        历史「全站总功率」用全部总表、名字写明块数，测点选择器出这个站级点；实时总功率同口径；移出一块后剩一块就只用它。"""
        st = self.station()
        t1, t2, sub = self.dev(st, "zz-t1"), self.dev(st, "zz-t2"), self.dev(st, "zz-s")
        self.meter_cfg(t1, is_total=True)
        self.meter_cfg(t2, is_total=True)
        self.meter_cfg(sub, category_code="other")
        p1, p2, ps = self.point(t1), self.point(t2), self.point(sub)
        for p, v in ((p1, 60.0), (p2, 40.0), (ps, 30.0)):
            self.feed(p, v)
        with self.pool.connection() as conn:
            self.assertEqual(sorted(api._site_power_rows(conn, st["id"])), sorted([(p1, 5, True), (p2, 5, True)]))
            got = api._resolve_point(conn, st, "site:p_total")
            self.assertEqual((sorted(got["ids"]), got["device_name"]), (sorted([p1, p2]), "全站（2 块总表之和）"))
        self.assertEqual(api._realtime(st)["process"]["total_kw"], 100.0)
        site = [g for g in api.history_points(st)["groups"] if g["device"] == "site"]
        self.assertEqual([(p["id"], p["note"]) for g in site for p in g["points"]], [("site:p_total", "2 块总表之和")])
        self.su.execute("UPDATE device SET status = 'retired' WHERE id = %s", (t2,))
        with self.pool.connection() as conn:
            self.assertEqual(api._site_power_rows(conn, st["id"]), [(p1, 5, True)])
            self.assertEqual(api._resolve_point(conn, st, "site:p_total")["device_name"], "总进线电表")
        self.assertEqual([g for g in api.history_points(st)["groups"] if g["device"] == "site"], [])   # 一块总表：不出站级点

    def test_rated_role_alone_is_not_total(self):
        """只有 rated.role = main、整站没有 is_total 行：没有总表，总功率 = 各电表之和，不带「总表已移出」说明。"""
        st = self.station()
        a, c = self.dev(st, "zz-a", rated='{"role": "main"}'), self.dev(st, "zz-c")
        pa, pc = self.point(a), self.point(c)
        self.feed(pa, 100.0)
        self.feed(pc, 10.0)
        with self.pool.connection() as conn:
            self.assertEqual(sorted(api._site_power_rows(conn, st["id"])), sorted([(pa, 5, False), (pc, 5, False)]))
            self.assertFalse(api._main_meter_removed(conn, st["id"]))
            self.assertEqual(api._resolve_point(conn, st, "site:p_total")["device_name"], "全站（各电表之和）")
        proc = api._realtime(st)["process"]
        self.assertEqual((proc["total_kw"], proc["total_note"]), (110.0, None))

    # ---------- 接口 ----------
    def req(self, who, path):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        if who:
            cl.cookies.set(self.auth.COOKIE, self.tokens[who])
        return cl.get(path)

    def test_read_api_roles(self):
        """平台管理员看全部；代理商管理员只看本代理商项目（别家的 404）、字典只看启用的；客户侧四个角色和 AI 巡检账号 403；
        未登录 401；开关关着 404。"""
        st, other = self.station(self.agent_a), self.station(self.agent_b)
        m, comp = self.dev(st, "zz-m"), self.dev(st, "zz-comp", kind="compressor")
        self.dev(st, "zz-m0")
        self.su.execute("UPDATE device SET measures_device_id = %s WHERE id = %s", (comp, m))
        area = self.q("INSERT INTO station_area (station_id, name, kind) VALUES (%s, '一车间', 'workshop') RETURNING id", st["id"])[0]
        self.su.execute("UPDATE device SET area_id = %s WHERE id = %s", (area, m))
        self.meter_cfg(m, category_code="hvac", subitem_id=self.preset("hvac", "水泵"), max_kw=45)
        mine, theirs = [p.format(station_id=st["id"]) for p in PATHS[1:]], [p.format(station_id=other["id"]) for p in PATHS[1:]]
        r = self.req("platform-admin", PATHS[0])
        self.assertEqual(r.status_code, 200, r.text)
        cats = r.json()["items"]
        self.assertEqual([c["code"] for c in cats], ["hvac", "lighting", "production", "power", "office", "other"])
        self.assertEqual([s["name"] for s in cats[0]["subitems"]], ["主机", "水泵", "冷却塔", "末端"])
        self.assertEqual(cats[1]["subitems"], [])
        r = self.req("platform-admin", mine[0])
        self.assertEqual(r.status_code, 200, r.text)
        items = r.json()["items"]
        self.assertEqual([i["code"] for i in items], ["zz-m", "zz-m0"])                   # 只列电表
        self.assertEqual({k: items[0][k] for k in ("configured", "is_total", "category_code", "area_id", "measures_device_id", "max_kw")},
                         {"configured": True, "is_total": False, "category_code": "hvac", "area_id": area, "measures_device_id": comp,
                          "max_kw": 45.0})
        self.assertEqual((items[1]["configured"], items[1]["is_total"], items[1]["category_code"]), (False, False, None))
        r = self.req("platform-admin", mine[1])
        self.assertEqual(r.json(), {"station_id": st["id"], "items": [{"id": area, "parent_id": None, "name": "一车间", "kind": "workshop"}]})
        for p in mine + theirs:
            self.assertEqual(self.req("platform-admin", p).status_code, 200, p)
        self.su.execute("UPDATE energy_category SET status = 'disabled' WHERE code = 'other'")
        try:
            self.assertNotIn("other", [c["code"] for c in self.req("agent_demo", PATHS[0]).json()["items"]])
            self.assertIn("other", [c["code"] for c in self.req("platform-admin", PATHS[0]).json()["items"]])
        finally:
            self.su.execute("UPDATE energy_category SET status = 'active' WHERE code = 'other'")
        for p in mine:
            self.assertEqual(self.req("agent_demo", p).status_code, 200, p)
        for p in theirs:
            self.assertEqual(self.req("agent_demo", p).status_code, 404, p)
        for who in CUSTOMER_SIDE:
            for p in (PATHS[0], *mine):
                self.assertEqual(self.req(who, p).status_code, 403, (who, p))
        for p in (PATHS[0], *mine):
            self.assertEqual(self.req(None, p).status_code, 401, p)
        with mock.patch.dict(os.environ, {"ENERGY_CONFIG": "0"}):
            for p in (PATHS[0], *mine):
                self.assertEqual(self.req("platform-admin", p).status_code, 404, p)
        self.assertIs(self.req("platform-admin", "/api/admin/me").json()["features"]["energy_config"], True)


if __name__ == "__main__":
    unittest.main()
