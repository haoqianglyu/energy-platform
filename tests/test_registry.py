"""二期第 1 段：型号库（99p-model-library.sql + newco/registry.py + newco/api_admin_models.py）。

纯逻辑用例直接跑；库用例要 TEST_DB_DSN（scripts/test-db.sh / CI 建临时库）。
"""
import copy
import json
import os
import re
import unittest
from pathlib import Path
from unittest import mock

from newco import api  # noqa: F401  先加载 api（api_admin_models 由它挂载）
from newco import cfgcheck, registry, twin_site
from newco.device_types import DEVICE_TYPES

ROOT = Path(__file__).resolve().parent.parent
SQL = ROOT / "deploy" / "db" / "init" / "99p-model-library.sql"
DSN = os.environ.get("TEST_DB_DSN")


def seed_categories() -> set[str]:
    s = SQL.read_text(encoding="utf-8")
    block = s.split("INSERT INTO device_category", 1)[1].split("ON CONFLICT", 1)[0]
    return set(re.findall(r"\('([a-z_]+)',", block))


class RegistryPureTest(unittest.TestCase):
    def test_device_types_in_seed(self):
        self.assertLessEqual(set(DEVICE_TYPES), seed_categories())
        self.assertIn("edge_gateway", seed_categories())

    def test_all_templates_valid_and_mapped(self):
        tpl = registry.load_templates()
        self.assertGreaterEqual(len(tpl), 14)
        cats = seed_categories()
        pairs = set()
        for name, td in tpl.items():
            with self.subTest(template=name):
                self.assertEqual(registry.validate_profile(registry.template_content(td)), [])
                self.assertIn(td["type"], cats)
                self.assertIn(td.get("category") or td["type"], cats)
                self.assertTrue(td.get("brand") and td.get("model"))
                self.assertNotIn("·", td["model"], "型号号写真实厂家型号，用法放 variant")
                pairs.add((td["brand"], td["model"], td.get("variant") or "default"))
                for h in registry.HEADER:
                    self.assertNotIn(h, registry.template_content(td))
        self.assertEqual(len(pairs), len(tpl), "同品牌 + 型号 + 用法必须唯一")
        registry.check_headers(tpl)

    def test_variants_grouping(self):
        tpl = registry.load_templates()
        by = {}
        for name, td in tpl.items():
            by.setdefault((td["brand"], td["model"]), []).append(td.get("variant") or "default")
        self.assertEqual(len(by[("waveshare", "Modbus RTU Analog Input 8CH")]), 3)
        self.assertEqual(sorted(by[("chint", "DTSU666")]), ["default", "plant_lite"])
        self.assertEqual(len(by), 11)
        dup = {"a": dict(tpl["dtsu666"]), "b": dict(tpl["dtsu666"], model=" dtsu666 ")}
        with self.assertRaises(ValueError):
            registry.check_headers(dup)
        bad_cat = {"a": dict(tpl["dtsu666"]), "b": dict(tpl["dtsu666_plant"], category="ai_module")}
        with self.assertRaises(ValueError):
            registry.check_headers(bad_cat)
        self.assertEqual(registry.norm_model_no("  DTSU666   H "), "DTSU666 H")

    def _base(self):
        return copy.deepcopy(registry.template_content(registry.load_templates()["ddsu666"]))

    def test_unknown_key_named(self):
        c = self._base()
        c["points"][0]["key"] = "volt_x"
        errs = registry.validate_profile(c)
        self.assertTrue(any("volt_x" in e and "KEYS" in e for e in errs), errs)

    def test_unit_overlap_alarm_range(self):
        c = self._base()
        c["points"][0]["unit"] = "kV"
        c["points"][1]["addr"] = c["points"][0]["addr"] + 1
        c["points"][2]["range"] = [5, 1]
        c["alarms"] = [{"code": "x_high", "key": "nope", "op": ">", "threshold": 1}]
        errs = "\n".join(registry.validate_profile(c))
        for want in ("单位", "重叠", "range", "x_high"):
            self.assertIn(want, errs)

    def test_bad_shapes(self):
        self.assertTrue(registry.validate_profile([]))
        self.assertTrue(registry.validate_profile({"points": []}))
        c = self._base()
        c["points"][0]["addr"] = 0x9999
        self.assertTrue(any("polls" in e for e in registry.validate_profile(c)))
        c = self._base()
        c["transport"] = "bacnet"
        self.assertTrue(any("transport" in e for e in registry.validate_profile(c)))
        # 形状不对不抛异常（型号详情对每个版本都调校验，抛了就 500）
        for mut in (lambda c: c["points"][0].update(addr="0"), lambda c: c["points"][0].update(key=[]),
                    lambda c: c["points"][0].update(type=[]), lambda c: c.update(polls=[None]),
                    lambda c: c.update(alarms=[{"key": [], "op": ">"}])):
            c = self._base()
            mut(c)
            self.assertTrue(registry.validate_profile(c))

    # 网关结构上限（产品决策 P1-20 第 4 条）：上限取自 cfgcheck，发布校验和网关收配置同一个数
    @staticmethod
    def _limit_errs(c) -> list[str]:
        return [e for e in registry.validate_profile(c) if "网关上限" in e]

    def _with_polls(self, n: int) -> dict:
        c = self._base()
        c["polls"] = c["polls"] + [{"fc": 4, "start": 0x8000 + 2 * j, "count": 1} for j in range(n - len(c["polls"]))]
        return c

    def _with_points(self, n: int) -> dict:
        c = self._base()
        c["points"] = [dict(c["points"][j % len(c["points"])]) for j in range(n)]
        return c

    def test_poll_limit_boundary(self):
        mx = cfgcheck.MAX_POLLS
        self.assertEqual(self._limit_errs(self._with_polls(mx)), [])
        errs = self._limit_errs(self._with_polls(mx + 1))
        self.assertEqual(len(errs), 1, errs)
        self.assertIn(f"轮询块（polls）{mx + 1} 个", errs[0])
        self.assertIn(f"上限 {mx} 个", errs[0])

    def test_point_limit_boundary(self):
        mx = cfgcheck.MAX_POINTS
        self.assertEqual(self._limit_errs(self._with_points(mx)), [])
        errs = self._limit_errs(self._with_points(mx + 1))
        self.assertEqual(len(errs), 1, errs)
        self.assertIn(f"测点 {mx + 1} 个", errs[0])
        self.assertIn(f"上限 {mx} 个", errs[0])

    def test_limits_follow_cfgcheck(self):
        # 改 cfgcheck 的常量，发布校验和网关白名单一起变（不在 registry 里另写字面量）
        self.assertEqual((cfgcheck.MAX_POLLS, cfgcheck.MAX_POINTS), (64, 512))
        with mock.patch.object(cfgcheck, "MAX_POLLS", 3), mock.patch.object(cfgcheck, "MAX_POINTS", 8):
            self.assertEqual(self._limit_errs(self._with_polls(3)), [])
            self.assertEqual(len(self._limit_errs(self._with_polls(4))), 1)
            self.assertEqual(self._limit_errs(self._with_points(8)), [])
            self.assertEqual(len(self._limit_errs(self._with_points(9))), 1)
            self.assertTrue(cfgcheck.TEMPLATE["polls"]([{}] * 3) and not cfgcheck.TEMPLATE["polls"]([{}] * 4))
            self.assertTrue(cfgcheck.TEMPLATE["points"]([{}] * 8) and not cfgcheck.TEMPLATE["points"]([{}] * 9))
        for n in (cfgcheck.MAX_POLLS, cfgcheck.MAX_POLLS + 1):   # 两边判定一致
            self.assertEqual(cfgcheck.TEMPLATE["polls"]([{}] * n), not self._limit_errs(self._with_polls(n)))
        for n in (cfgcheck.MAX_POINTS, cfgcheck.MAX_POINTS + 1):
            self.assertEqual(cfgcheck.TEMPLATE["points"]([{}] * n), not self._limit_errs(self._with_points(n)))

    def test_scale_zero_rejected(self):
        for z in (0, 0.0, -0.0):
            c = self._base()
            c["points"][1]["scale"] = z
            key = c["points"][1]["key"]
            errs = registry.validate_profile(c)
            self.assertIn(f"测点 {key} 的倍率（scale）不能是 0", errs, (z, errs))
        for ok in (1, 0.1, -1, 1e-6):
            c = self._base()
            c["points"][1]["scale"] = ok
            self.assertEqual(registry.validate_profile(c), [], ok)
        c = self._base()
        c["points"][1].pop("scale", None)
        self.assertEqual(registry.validate_profile(c), [])
        lora = copy.deepcopy(registry.template_content(next(td for td in registry.load_templates().values()
                                                           if td.get("transport") == "lorawan")))
        lora["points"][0]["scale"] = 0   # 不分协议
        self.assertTrue(any("倍率" in e for e in registry.validate_profile(lora)))

    def test_existing_profiles_within_limits(self):
        # 仓库里现有点表（型号库种子 pointmap.yaml、演示点表）都不超限、没有倍率 0
        contents = [registry.template_content(td) for td in registry.load_templates().values()]
        contents += [json.loads(f.read_text(encoding="utf-8")) for f in sorted((ROOT / "config" / "demo").glob("*.json"))]
        self.assertGreaterEqual(len(contents), 15)
        for c in contents:
            self.assertLessEqual(len(c.get("polls") or []), cfgcheck.MAX_POLLS)
            self.assertLessEqual(len(c["points"]), cfgcheck.MAX_POINTS)
            self.assertFalse([e for e in registry.validate_profile(c) if "网关上限" in e or "倍率" in e])


ROLES6 = {"platform-admin": "platform_admin", "agent_demo": "agent_admin", "demo-admin": "tenant_admin",
          "lab": "site_manager", "demo-operator": "operator", "viewer": "viewer"}


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class RegistryDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import auth
        cls.psycopg, cls.auth = psycopg, auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.tokens = {}
        for login in ROLES6:
            tok = auth.new_token()
            cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                           "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = %s", (auth.token_hash(tok), login))
            cls.tokens[login] = tok
        with cls.pool.connection() as c:   # 用 api 账号导入：同时验证 GRANT 够用
            cls.first = registry.import_models(c, registry.load_templates())

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = ANY(%s)",
                       ([cls.auth.token_hash(t) for t in cls.tokens.values()],))
        api.pool = cls._orig
        cls.pool.close()
        cls.su.close()

    def req(self, who, method, path, **kw):
        self.client.cookies.clear()
        return self.client.request(method, path, cookies={self.auth.COOKIE: self.tokens[who]}, **kw)

    def snapshot(self):
        q = lambda sql: self.su.execute(sql).fetchall()   # noqa: E731
        return (q("SELECT code, name, locked FROM device_category ORDER BY code"),
                q("SELECT code, name, aliases FROM device_brand ORDER BY code"),
                q("SELECT id, model_no, status FROM device_model ORDER BY id"),
                q("SELECT id, model_id, code, source_template FROM model_variant ORDER BY id"),
                q("SELECT id, model_id, variant_id, version, content_hash, status FROM model_profile ORDER BY id"))

    def test_migration_twice_and_import_idempotent(self):
        before = self.snapshot()
        self.su.execute(SQL.read_text(encoding="utf-8"))
        self.su.execute(SQL.read_text(encoding="utf-8"))
        self.assertEqual(self.snapshot(), before)
        with self.pool.connection() as c:
            again = registry.import_models(c, registry.load_templates())
        self.assertEqual((again["models"], again["profiles"]), (0, 0))
        self.assertEqual(self.snapshot(), before)
        n = self.su.execute("SELECT count(*) FROM model_variant WHERE source_template IS NOT NULL "
                            "AND source_template NOT LIKE 'zz%'").fetchone()[0]   # 其他用例导入的 zz_* 不算
        self.assertEqual(n, len(registry.load_templates()))

    def test_variants_one_model_many_profiles(self):
        q = lambda sql: self.su.execute(sql).fetchone()[0]   # noqa: E731
        self.assertEqual(q("SELECT count(DISTINCT m.id) FROM device_model m JOIN model_variant v ON v.model_id = m.id "
                           "WHERE v.source_template IS NOT NULL AND v.source_template NOT LIKE 'zz%'"), 11)
        mid = q("SELECT m.id FROM device_model m JOIN device_brand b ON b.id = m.brand_id "
                "WHERE b.code = 'waveshare' AND m.model_no = 'Modbus RTU Analog Input 8CH'")
        d = self.req("platform-admin", "GET", f"/api/admin/models/{mid}").json()
        self.assertEqual(sorted(v["code"] for v in d["variants"]), ["bench_pressure_2ch", "chw_temp_dp", "pressure_1m6"])
        self.assertTrue(all(v["profiles"] and v["profiles"][0]["version"] == 1 for v in d["variants"]))
        self.assertEqual(d["model"]["variant_count"], 3)
        self.assertEqual(q("SELECT count(*) FROM model_variant v JOIN device_model m ON m.id = v.model_id "
                           "WHERE m.model_no = 'DTSU666' AND v.code NOT LIKE 'zz%'"), 2)
        self.assertEqual(self.req("agent_demo", "GET", f"/api/admin/models/{mid}").json()["model"]["variant_count"], 3)

    def test_import_compares_any_published_version(self):
        base = registry.load_templates()["dtsu666"]
        a = dict(base, brand="generic", model="ZZ-IMPORT", variant="zz_abc")   # 单独的型号，不污染 DTSU666 的用法数
        b = dict(a, interval_s=17)
        tpl = lambda td: {"zz_abc_tpl": td}   # noqa: E731
        vers = lambda: [r[0] for r in self.su.execute(   # noqa: E731
            "SELECT p.version FROM model_profile p JOIN model_variant v ON v.id = p.variant_id "
            "WHERE v.source_template = 'zz_abc_tpl' ORDER BY 1").fetchall()]
        for td in (a, b, a):
            with self.pool.connection() as c:
                registry.import_models(c, tpl(td))
        self.assertEqual(vers(), [1, 2], "A→B→A：A 和 v1 相同，不再出 v3")
        self.su.execute("UPDATE model_profile p SET status = 'retired' FROM model_variant v "
                        "WHERE v.id = p.variant_id AND v.source_template = 'zz_abc_tpl' AND p.version = 1")
        with self.pool.connection() as c:   # 停用的版本重新部署也不复活
            self.assertEqual(registry.import_models(c, tpl(a))["profiles"], 0)
            self.assertEqual(registry.import_models(c, tpl(b))["profiles"], 0)
        self.assertEqual(vers(), [1, 2])

    def test_locked_can_disable_and_no_delete_grant(self):
        bid = self.su.execute("SELECT id FROM device_brand WHERE code = 'chint'").fetchone()[0]
        for path in ("/api/admin/models/categories/power_meter", f"/api/admin/models/brands/{bid}"):
            r = self.req("platform-admin", "PATCH", path, json={"status": "disabled"})
            self.assertEqual((r.status_code, r.json().get("status")), (200, "disabled"), r.text)
            r = self.req("platform-admin", "PATCH", path, json={"status": "active"})
            self.assertEqual((r.status_code, r.json().get("status")), (200, "active"), r.text)
        for tbl in ("device_model", "model_variant", "model_profile"):
            self.assertFalse(self.su.execute("SELECT has_table_privilege('newco_api', %s, 'DELETE')", (tbl,)).fetchone()[0], tbl)

    def test_variant_write_roles(self):
        mid = self.su.execute("SELECT id FROM device_model WHERE model_no = 'DDSU666'").fetchone()[0]
        for who in ROLES6:
            if who == "platform-admin":
                continue
            with self.subTest(who=who):
                for code in ("zz_x", "BAD CODE"):   # 坏编码也先鉴权 → 403
                    r = self.req(who, "POST", f"/api/admin/models/{mid}/variants", json={"code": code})
                    self.assertEqual(r.status_code, 403, r.text)

    def test_locked_category_brand_409_and_db_guard(self):
        r = self.req("platform-admin", "PATCH", "/api/admin/models/categories/power_meter", json={"code": "meter_x"})
        self.assertEqual(r.status_code, 409, r.text)
        r = self.req("platform-admin", "DELETE", "/api/admin/models/categories/power_meter")
        self.assertEqual(r.status_code, 409, r.text)
        bid = self.su.execute("SELECT id FROM device_brand WHERE code = 'chint'").fetchone()[0]
        r = self.req("platform-admin", "PATCH", f"/api/admin/models/brands/{bid}", json={"code": "chint-x"})
        self.assertEqual(r.status_code, 409, r.text)
        r = self.req("platform-admin", "PATCH", "/api/admin/models/categories/power_meter", json={"name": "电能表"})
        self.assertEqual((r.status_code, r.json()["name"]), (200, "电能表"), r.text)
        self.req("platform-admin", "PATCH", "/api/admin/models/categories/power_meter", json={"name": "电表"})
        with self.assertRaises(self.psycopg.errors.RestrictViolation):
            self.su.execute("UPDATE device_category SET code = 'meter_x' WHERE code = 'power_meter'")
        with self.assertRaises(self.psycopg.errors.RestrictViolation):
            self.su.execute("DELETE FROM device_brand WHERE code = 'chint'")

    def test_published_profile_immutable_in_db(self):
        pid = self.su.execute("SELECT id FROM model_profile WHERE status = 'published' LIMIT 1").fetchone()[0]
        with self.assertRaises(self.psycopg.errors.CheckViolation):
            self.su.execute("UPDATE model_profile SET content = '{}'::jsonb WHERE id = %s", (pid,))
        with self.assertRaises(self.psycopg.errors.CheckViolation):
            self.su.execute("UPDATE model_profile SET status = 'draft' WHERE id = %s", (pid,))

    def test_twin_template_select(self):
        # P1-05：模板清单接口要型号库写（只有平台管理员，代理商管理员 403）；保存只收清单里的名字；库里已有的清单外旧值不改就不报错
        for who, role in ROLES6.items():
            with self.subTest(role=role):
                r = self.req(who, "GET", "/api/admin/models/twin-templates")
                self.assertEqual(r.status_code, 200 if role == "platform_admin" else 403)
        names = [t["name"] for t in self.req("platform-admin", "GET", "/api/admin/models/twin-templates").json()["items"]]
        self.assertEqual(names, list(twin_site.load_templates()))
        bid = self.su.execute("SELECT id FROM device_brand WHERE code = 'generic'").fetchone()[0]
        self.su.execute("DELETE FROM model_spec WHERE model_id IN (SELECT id FROM device_model WHERE brand_id = %s AND model_no = 'ZZ-TWIN-1')",
                        (bid,))   # 新建型号会顺带建默认规格（P2-01b），先删规格
        self.su.execute("DELETE FROM device_model WHERE brand_id = %s AND model_no = 'ZZ-TWIN-1'", (bid,))   # 重跑时「清单内新建 201」照样走到
        body = {"category_code": "flow_meter", "brand_id": bid, "model_no": "ZZ-TWIN-1"}
        r = self.req("platform-admin", "POST", "/api/admin/models", json={**body, "twin_template": "zz.no_such"})
        self.assertEqual(r.status_code, 400, r.text)
        r = self.req("platform-admin", "POST", "/api/admin/models", json={**body, "twin_template": names[0]})
        self.assertEqual((r.status_code, r.json().get("twin_template")), (201, names[0]), r.text)
        mid = r.json()["id"]
        self.su.execute("UPDATE device_model SET twin_template = 'zz.legacy' WHERE id = %s", (mid,))   # 上线前录入的清单外旧值
        r = self.req("platform-admin", "PATCH", f"/api/admin/models/{mid}", json={"twin_template": "zz.legacy", "note": "zz"})
        self.assertEqual((r.status_code, r.json().get("twin_template")), (200, "zz.legacy"), r.text)
        r = self.req("platform-admin", "PATCH", f"/api/admin/models/{mid}", json={"twin_template": "zz.other"})
        self.assertEqual(r.status_code, 400, r.text)
        for value, want in ((names[1], names[1]), ("", None)):
            r = self.req("platform-admin", "PATCH", f"/api/admin/models/{mid}", json={"twin_template": value})
            self.assertEqual((r.status_code, r.json().get("twin_template")), (200, want), r.text)

    def test_brand_alias_dup_and_flow(self):
        self.su.execute("DELETE FROM model_spec WHERE brand_id IN (SELECT id FROM device_brand WHERE code LIKE 'zz-%')")   # P2-01b 默认规格
        self.su.execute("DELETE FROM device_brand WHERE code LIKE 'zz-%'")
        r = self.req("platform-admin", "POST", "/api/admin/models/brands", json={"code": "zz-chnt", "name": "c h n t"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertIn("正泰", r.json()["detail"])
        r = self.req("platform-admin", "POST", "/api/admin/models/brands", json={"code": "zz-delixi", "name": "德力西zz", "aliases": ["ZZDLX"]})
        self.assertEqual(r.status_code, 201, r.text)
        bid = r.json()["id"]
        r = self.req("platform-admin", "POST", "/api/admin/models", json={"category_code": "flow_meter", "brand_id": bid, "model_no": "ZZ-1"})
        self.assertEqual(r.status_code, 201, r.text)
        mid = r.json()["id"]
        r = self.req("platform-admin", "POST", "/api/admin/models", json={"category_code": "flow_meter", "brand_id": bid, "model_no": " zz_1 "})
        self.assertEqual(r.status_code, 409, r.text)   # 归一后撞 ZZ-1
        self.assertIn("ZZ-1", r.json()["detail"])
        r = self.req("platform-admin", "POST", f"/api/admin/models/{mid}/variants", json={"code": "default", "name": "全点表"})
        self.assertEqual(r.status_code, 201, r.text)
        vid = r.json()["id"]
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/models/{mid}/variants", json={"code": "default"}).status_code, 409)
        bad = {"polls": [{"fc": 3, "start": 0, "count": 4}],
               "points": [{"key": "flow_m3h", "addr": 0, "type": "float32", "unit": "m³/h"},
                          {"key": "flow_zz", "addr": 2, "type": "float32", "unit": "m³"}]}
        r = self.req("platform-admin", "POST", f"/api/admin/models/{mid}/profiles", json={"variant_id": vid, "content": bad})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertTrue(any("flow_zz" in e for e in r.json()["errors"]))
        r = self.req("platform-admin", "POST", f"/api/admin/models/profiles/{r.json()['id']}/publish", json={"confirm": True})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("flow_zz", r.text)
        r = self.req("platform-admin", "POST", f"/api/admin/models/{mid}/profiles",
                     json={"variant_id": vid, "content": dict(bad, transport="rtu")})
        self.assertEqual(r.status_code, 422, r.text)   # 不撞 CHECK 变 500
        self.assertIn("rtu", r.text)
        bad["points"][1]["key"] = "vol_total_m3"
        r = self.req("platform-admin", "POST", f"/api/admin/models/{mid}/profiles", json={"variant_id": vid, "content": bad})
        self.assertEqual((r.status_code, r.json()["version"], r.json()["errors"]), (201, 2, []), r.text)
        pid = r.json()["id"]
        self.assertEqual(self.req("agent_demo", "GET", f"/api/admin/models/{mid}").status_code, 403)   # 草稿型号代理商看不到（和不存在一样 403，P2-06a）
        r = self.req("platform-admin", "POST", f"/api/admin/models/profiles/{pid}/publish", json={"confirm": True})
        self.assertEqual(r.json()["status"], "published", r.text)
        # 发布即启用型号，同一事务记两条审计
        self.assertEqual(self.su.execute("SELECT status FROM device_model WHERE id = %s", (mid,)).fetchone()[0], "active")
        acts = self.su.execute("SELECT action, target_id FROM audit_log WHERE action LIKE 'model.%%' ORDER BY id DESC LIMIT 2").fetchall()
        self.assertEqual(sorted(a for a, _ in acts), ["model.profile_publish", "model.update"])
        r = self.req("platform-admin", "PATCH", f"/api/admin/models/{mid}", json={"model_no": "ZZ-2"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(self.su.execute("SELECT locked FROM device_brand WHERE id = %s", (bid,)).fetchone()[0], True)
        # 代理商：型号已随发布启用，只看到已发布版本
        d = self.req("agent_demo", "GET", f"/api/admin/models/{mid}").json()
        self.assertEqual([p["status"] for p in d["profiles"]], ["published"])
        # 草稿能作废；全部已发布版本停用后型号身份仍锁定
        draft = self.su.execute("SELECT id FROM model_profile WHERE model_id = %s AND status = 'draft'", (mid,)).fetchone()[0]
        r = self.req("platform-admin", "POST", f"/api/admin/models/profiles/{draft}/retire", json={"confirm": True})
        self.assertEqual(r.json()["status"], "retired", r.text)
        r = self.req("platform-admin", "POST", f"/api/admin/models/profiles/{pid}/retire", json={"confirm": True})
        self.assertEqual(r.json()["status"], "retired", r.text)
        r = self.req("platform-admin", "PATCH", f"/api/admin/models/{mid}", json={"model_no": "ZZ-2"})
        self.assertEqual(r.status_code, 409, r.text)
        # 代理商看详情和列表同一可见条件：品牌停用 → 403（同不存在，P2-06a）
        self.su.execute("UPDATE device_brand SET status = 'disabled' WHERE id = %s", (bid,))
        try:
            self.assertEqual(self.req("agent_demo", "GET", f"/api/admin/models/{mid}").status_code, 403)
            self.assertEqual(self.req("platform-admin", "GET", f"/api/admin/models/{mid}").status_code, 200)
        finally:
            self.su.execute("UPDATE device_brand SET status = 'active' WHERE id = %s", (bid,))

    def test_six_roles(self):
        bid = self.su.execute("SELECT id FROM device_brand WHERE code = 'generic'").fetchone()[0]
        for who, role in ROLES6.items():
            with self.subTest(role=role):
                read = self.req(who, "GET", "/api/admin/models").status_code
                cats = self.req(who, "GET", "/api/admin/models/categories").status_code
                write = self.req(who, "PATCH", f"/api/admin/models/brands/{bid}", json={"name": "通用（映射表）"}).status_code
                want_r = 200 if role in ("platform_admin", "agent_admin") else 403
                self.assertEqual((read, cats), (want_r, want_r))
                self.assertEqual(write, 200 if role == "platform_admin" else 403)
        ms = self.req("agent_demo", "GET", "/api/admin/models", params={"page_size": 100}).json()["items"]
        self.assertTrue(ms and all(m["status"] == "active" for m in ms))
        r = self.req("agent_demo", "GET", "/api/admin/models", params={"status": "draft"}).json()["items"]
        self.assertEqual(r, [])
        # 计数和详情同一可见条件（关口 E Codex 建议）：类别 / 品牌 model_count = 代理商列表里看得见的型号数；用法 / 版本数 = 详情里的
        ms = self.req("agent_demo", "GET", "/api/admin/models", params={"page_size": 100}).json()["items"]
        for path, key, field in (("/api/admin/models/categories", "items", "category_code"),
                                 ("/api/admin/models/brands", "items", "brand_id")):
            for x in self.req("agent_demo", "GET", path).json()[key]:
                with self.subTest(path=path, x=x.get("code")):
                    ident = x["code"] if field == "category_code" else x["id"]
                    self.assertEqual(x["model_count"], sum(1 for m in ms if m[field] == ident))
        for m in ms:
            d = self.req("agent_demo", "GET", f"/api/admin/models/{m['id']}").json()
            with self.subTest(model=m["id"]):
                self.assertEqual((m["variant_count"], m["profile_count"]), (len(d["variants"]), len(d["profiles"])))
                self.assertEqual(m["latest_version"], max((p["version"] for p in d["profiles"]), default=None))


@unittest.skipUnless(DSN, "需要 TEST_DB_DSN")
class RegistryUpgradeDbTest(unittest.TestCase):
    """关口 E Codex 必修 1：旧结构（model_profile 没有 variant_id）升级。在独立 schema 里造旧表，跑 99p：
    中途失败整体回滚、旧表原样；有外部依赖或有数据就中止；正常时重建成新结构。"""

    def setUp(self):
        import uuid

        import psycopg
        self.schema = f"zz_up_{uuid.uuid4().hex[:8]}"
        self.c = psycopg.connect(DSN, autocommit=True)
        self.c.execute(f"CREATE SCHEMA {self.schema}")
        self.c.execute(f"SET search_path = {self.schema}, public")
        self.c.execute("CREATE TABLE device_model (id bigserial PRIMARY KEY, model_no text NOT NULL)")
        self.c.execute("CREATE TABLE model_profile (id bigserial PRIMARY KEY, model_id bigint REFERENCES device_model(id), driver text)")

    def tearDown(self):
        if self.c.info.transaction_status != 0:   # 0 = IDLE
            self.c.execute("ROLLBACK")
        self.c.execute(f"DROP SCHEMA {self.schema} CASCADE")
        self.c.close()

    def cols(self, table):
        return {r[0] for r in self.c.execute("SELECT column_name FROM information_schema.columns "
                                             "WHERE table_schema = %s AND table_name = %s", (self.schema, table)).fetchall()}

    def run_sql(self, sql):
        try:
            self.c.execute(sql)
        except Exception as e:   # noqa: BLE001
            self.c.execute("ROLLBACK")
            return str(e)
        return None

    def assert_old_intact(self):
        self.assertEqual(self.cols("model_profile"), {"id", "model_id", "driver"})
        self.assertEqual(self.cols("device_model"), {"id", "model_no"})
        self.assertEqual(self.cols("device_category"), set())   # 新建的类别表也随事务回滚

    def test_midway_failure_rolls_back(self):
        sql = SQL.read_text(encoding="utf-8")
        self.assertEqual(sql.rstrip().rsplit("\n", 1)[-1], "COMMIT;")
        stmts = [ln for ln in sql.splitlines() if ln.strip() and not ln.lstrip().startswith("--")]
        self.assertEqual(stmts[0], "BEGIN;")   # 第一条语句就开事务（psql 逐句执行时 DROP 也在事务里）
        err = self.run_sql(sql.rstrip()[:-len("COMMIT;")] + "SELECT 1 / 0;\nCOMMIT;\n")   # 授权之后、提交之前失败
        self.assertIn("division by zero", err or "")
        self.assert_old_intact()

    def test_foreign_dependency_aborts(self):
        self.c.execute("CREATE TABLE other_ref (model_id bigint REFERENCES device_model(id))")
        self.assertIn("中止", self.run_sql(SQL.read_text(encoding="utf-8")) or "")
        self.assert_old_intact()
        self.c.execute("DROP TABLE other_ref")
        self.c.execute("CREATE VIEW other_view AS SELECT model_no FROM device_model")
        self.assertIn("中止", self.run_sql(SQL.read_text(encoding="utf-8")) or "")
        self.assert_old_intact()

    def test_old_data_aborts(self):
        self.c.execute("INSERT INTO device_model (model_no) VALUES ('手工建的')")
        self.assertIn("中止", self.run_sql(SQL.read_text(encoding="utf-8")) or "")
        self.assert_old_intact()

    def test_empty_old_tables_rebuilt(self):
        self.assertIsNone(self.run_sql(SQL.read_text(encoding="utf-8")))
        self.assertIn("variant_id", self.cols("model_profile"))
        self.assertIn("transport", self.cols("model_profile"))
        self.assertIn("model_no", self.cols("device_model"))
        self.assertIsNone(self.run_sql(SQL.read_text(encoding="utf-8")))   # 新结构上重跑不动

    def test_concurrent_insert_before_drop_aborts(self):
        """Codex 复审必修：别的连接先插了一行没提交，迁移拿锁要等它；它提交后迁移看到数据就中止，不删掉刚写的行。"""
        import threading
        import time

        import psycopg
        w = psycopg.connect(DSN)
        w.execute(f"SET search_path = {self.schema}, public")
        w.execute("INSERT INTO device_model (model_no) VALUES ('并发写入')")   # 未提交，持 ROW EXCLUSIVE
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("err", self.run_sql(SQL.read_text(encoding="utf-8"))))
        t.start()
        time.sleep(1)
        w.commit()
        w.close()
        t.join(15)
        self.assertIn("中止", out.get("err") or "")
        self.assertEqual(self.c.execute("SELECT model_no FROM device_model").fetchall(), [("并发写入",)])
        self.assert_old_intact()
