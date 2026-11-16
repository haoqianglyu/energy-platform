"""二期第 3 段：设备库（99q-device-registry.sql + registry.backfill_assets + newco/api_admin_assets.py）。

纯逻辑用例直接跑；库用例要 TEST_DB_DSN（scripts/test-db.sh / CI 建临时库）。
"""
import os
import time
import unittest
import uuid
from pathlib import Path

from newco import api  # noqa: F401  先加载 api（api_admin_assets 由它挂载）
from newco import api_admin_assets as AA
from newco import authz, registry

ROOT = Path(__file__).resolve().parent.parent
SQL = ROOT / "deploy" / "db" / "init" / "99q-device-registry.sql"
DSN = os.environ.get("TEST_DB_DSN")
ROLES6 = {"platform-admin": "platform_admin", "agent_demo": "agent_admin", "demo-admin": "tenant_admin",
          "lab": "site_manager", "demo-operator": "operator", "viewer": "viewer"}


class AssetsPureTest(unittest.TestCase):
    def test_caps_and_compose(self):
        self.assertEqual(authz.ADMIN_CAPS["registry"], {"platform_admin": "rw", "agent_admin": "rw"})
        self.assertIn("99q-device-registry.sql", (ROOT / "compose.yaml").read_text(encoding="utf-8"))
        self.assertIn("backfill-assets", (ROOT / "scripts" / "deploy.sh").read_text(encoding="utf-8"))

    def test_sql_has_no_delete_grant_and_guards(self):
        s = SQL.read_text(encoding="utf-8")
        self.assertFalse([ln for ln in s.splitlines() if ln.startswith("GRANT") and "DELETE" in ln])
        for t in ("device_asset_guard", "device_asset_event_guard", "device_asset_customer_chk"):
            self.assertIn(t, s)

    def test_date_check(self):
        self.assertIsNone(AA._date("", "x"))
        self.assertEqual(str(AA._date("2026-02-28", "x")), "2026-02-28")
        for bad in ("2026-2-1", "2026-02-30", "x"):
            with self.assertRaises(ValueError):
                AA._date(bad, "x")


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AssetsDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import auth
        cls.auth = auth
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
        with cls.pool.connection() as c:   # 用 api 账号：同时验证 GRANT 够用
            registry.import_models(c, registry.load_templates())
            cls.bf = registry.backfill_assets(c)
        q = lambda sql, *a: cls.su.execute(sql, a).fetchone()[0]   # noqa: E731
        cls.agent_a = q("SELECT agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id "
                        "WHERE u.login = 'agent_demo' AND s.role = 'agent_admin' LIMIT 1")
        tag = uuid.uuid4().hex[:6]
        cls.agent_b = q("INSERT INTO agent (code, name) VALUES (%s, %s) RETURNING id", f"zz-ag-{tag}", f"测试代理乙 {tag}")
        cls.mid = q("SELECT m.id FROM device_model m JOIN model_variant v ON v.model_id = m.id "
                    "WHERE v.source_template = 'dtsu666' AND m.status = 'active'")
        cls.tag = tag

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

    def new(self, sn=None):
        r = self.req("platform-admin", "POST", "/api/admin/assets", json={"model_id": self.mid, "sn": sn or f"zz-{uuid.uuid4().hex[:10]}"})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def test_backfill_all_and_idempotent(self):
        q = lambda sql: self.su.execute(sql).fetchone()[0]   # noqa: E731
        self.assertEqual(q("SELECT count(*) FROM device WHERE asset_id IS NULL"), 0)
        self.assertEqual(q("SELECT count(*) FROM gateway WHERE asset_id IS NULL"), 0)
        n_dev, n_gw = q("SELECT count(*) FROM device"), q("SELECT count(*) FROM gateway")
        print(f"\n[backfill] device={n_dev} gateway={n_gw} first_run={self.bf}")
        before = q("SELECT count(*) FROM device_asset WHERE sn_source = 'legacy'")
        self.assertEqual(before, n_dev + n_gw)
        self.su.execute(SQL.read_text(encoding="utf-8"))
        self.su.execute(SQL.read_text(encoding="utf-8"))
        with self.pool.connection() as c:
            again = registry.backfill_assets(c)
        self.assertEqual(again["created"], 0)
        self.assertEqual(q("SELECT count(*) FROM device_asset WHERE sn_source = 'legacy'"), before)
        self.assertEqual(q("SELECT count(*) FROM device_asset a JOIN device d ON d.asset_id = a.id "
                           "WHERE a.device_id <> d.id OR a.status <> 'installed' OR a.station_id <> d.station_id"), 0)
        self.assertEqual(q("SELECT count(*) FROM device_asset WHERE asset_code !~ '^KD-[A-Z]{2}-[0-9A-HJKMNP-TV-Z]{6}$'"), 0)
        self.assertEqual(q("SELECT count(*) FROM device_asset a JOIN device_model m ON m.id = a.model_id "
                           "WHERE a.gateway_id IS NOT NULL AND m.category_code <> 'edge_gateway'"), 0)

    def test_flow_and_illegal_transitions(self):
        a = self.new()
        self.assertEqual((a["status"], a["online"]), ("in_stock", None))
        aid = a["id"]
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/assets/{aid}/return", json={}).status_code, 409)
        self.assertEqual(self.req("platform-admin", "POST", "/api/admin/assets/recall",
                                  json={"asset_ids": [aid], "confirm": True}).status_code, 409)
        r = self.req("platform-admin", "POST", "/api/admin/assets/allocate", json={"asset_ids": [aid], "agent_id": self.agent_a, "confirm": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.req("agent_demo", "POST", f"/api/admin/assets/{aid}/repair", json={"note": "坏了"}).json()["status"], "repair")
        back = self.req("agent_demo", "POST", f"/api/admin/assets/{aid}/return", json={}).json()
        self.assertEqual((back["status"], back["agent"]["id"]), ("allocated", self.agent_a))
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/assets/{aid}/scrap",
                                  json={"reason": "测试", "confirm_sn": "wrong"}).status_code, 422)
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/assets/{aid}/scrap",
                                  json={"reason": "测试", "confirm_sn": a["sn"]}).json()["status"], "scrapped")
        self.assertEqual(self.req("platform-admin", "POST", f"/api/admin/assets/{aid}/repair", json={}).status_code, 409)
        d = self.req("platform-admin", "GET", f"/api/admin/assets/{aid}").json()
        self.assertEqual([e["action"] for e in d["events"]], ["scrap", "return", "repair", "allocate", "create"])
        # 已报废的 SN 不能再录 / 导入
        self.assertEqual(self.req("platform-admin", "POST", "/api/admin/assets", json={"model_id": self.mid, "sn": a["sn"]}).status_code, 409)
        # 直接改库：触发器兜底
        b = self.new()
        for sql in ("UPDATE device_asset SET status = 'installed', station_id = (SELECT min(id) FROM station) WHERE id = %s",
                    "UPDATE device_asset SET asset_code = 'KD-XX-000000' WHERE id = %s",
                    "UPDATE device_asset SET station_id = (SELECT min(id) FROM station) WHERE id = %s"):
            with self.subTest(sql=sql), self.assertRaises(Exception):
                self.su.execute(sql, (b["id"],))
        with self.assertRaises(Exception):
            self.su.execute("UPDATE device_asset SET status = 'allocated' WHERE id = %s", (aid,))
        with self.assertRaises(Exception):
            self.su.execute("UPDATE device_asset_event SET action = 'scrap' WHERE asset_id = %s", (aid,))
        with self.assertRaises(Exception):
            self.su.execute("INSERT INTO device_asset (model_id, sn, status, agent_id) VALUES (%s, %s, 'allocated', %s)",
                            (self.mid, f"zz-{uuid.uuid4().hex[:8]}", self.agent_a))

    def test_import_2000_fast_and_atomic(self):
        rows = [{"category": "power_meter", "brand": "CHINT", "model": "dtsu 666", "sn": f"zz-{self.tag}-{i:05d}", "mfg_date": "2026-09-01"}
                for i in range(2000)]
        bad = list(rows)
        bad[7] = {**bad[7], "mfg_date": "2026-13-01"}
        before = self.su.execute("SELECT count(*) FROM device_asset").fetchone()[0]
        r = self.req("platform-admin", "POST", "/api/admin/assets/import", json={"dry_run": True, "rows": bad})
        self.assertEqual((r.status_code, r.json()["valid"], r.json()["errors"][0]["row"]), (200, 1999, 8))
        self.assertEqual(self.req("platform-admin", "POST", "/api/admin/assets/import", json={"dry_run": False, "rows": bad}).status_code, 422)
        self.assertEqual(self.su.execute("SELECT count(*) FROM device_asset").fetchone()[0], before)
        t = time.monotonic()
        r = self.req("platform-admin", "POST", "/api/admin/assets/import", json={"dry_run": False, "filename": "zz.csv", "rows": rows})
        took = time.monotonic() - t
        print(f"\n[import] 2000 rows in {took:.2f}s")
        self.assertEqual((r.status_code, r.json()["created"]), (200, 2000), r.text[:300])
        self.assertLess(took, 5)
        # 再导一遍：全是「库里已存在」；文件内重复、草稿型号、未知品牌都报出来
        dup = [rows[0], rows[0], {**rows[1], "brand": "nope"}, {**rows[2], "category": "unknown"}]
        e = self.req("platform-admin", "POST", "/api/admin/assets/import", json={"dry_run": True, "rows": dup}).json()["errors"]
        msgs = " ".join(x["message"] for x in e)
        for m in ("已存在", "和第 1 行重复", "品牌 nope", "unknown"):
            self.assertIn(m, msgs)
        self.assertEqual(self.req("platform-admin", "POST", "/api/admin/assets/import",
                                  json={"dry_run": True, "rows": rows + rows[:1]}).status_code, 422)

    def test_agent_visibility_and_403(self):
        mine, other, stock = self.new(), self.new(), self.new()
        self.req("platform-admin", "POST", "/api/admin/assets/allocate", json={"asset_ids": [mine["id"]], "agent_id": self.agent_a, "confirm": True})
        self.req("platform-admin", "POST", "/api/admin/assets/allocate", json={"asset_ids": [other["id"]], "agent_id": self.agent_b, "confirm": True})
        seen = {a["id"] for a in self.req("agent_demo", "GET", "/api/admin/assets", params={"limit": 500, "q": "zz-"}).json()["assets"]}
        self.assertIn(mine["id"], seen)
        self.assertFalse({other["id"], stock["id"]} & seen)
        allv = self.req("agent_demo", "GET", "/api/admin/assets", params={"limit": 500}).json()["assets"]
        self.assertTrue(all(a["agent"] and a["agent"]["id"] == self.agent_a for a in allv))
        for path in (f"/api/admin/assets/{other['id']}", f"/api/admin/assets/{stock['id']}"):
            self.assertEqual(self.req("agent_demo", "GET", path).status_code, 404)
        self.assertEqual(self.req("agent_demo", "POST", f"/api/admin/assets/{other['id']}/repair", json={}).status_code, 404)
        for method, path, body in (
                ("POST", "/api/admin/assets/allocate", {"asset_ids": [stock["id"]], "agent_id": self.agent_a, "confirm": True}),
                ("POST", "/api/admin/assets/recall", {"asset_ids": [mine["id"]], "confirm": True}),
                ("POST", "/api/admin/assets", {"model_id": self.mid, "sn": "zz-agent"}),
                ("POST", "/api/admin/assets/import", {"dry_run": True, "rows": [{"category": "power_meter", "brand": "chint", "model": "DTSU666", "sn": "x"}]}),
                ("POST", f"/api/admin/assets/{mine['id']}/scrap", {"reason": "x", "confirm_sn": mine["sn"]})):
            with self.subTest(path=path):
                self.assertEqual(self.req("agent_demo", method, path, json=body).status_code, 403)
        for who, role in ROLES6.items():
            with self.subTest(role=role):
                want = 200 if role in ("platform_admin", "agent_admin") else 403
                self.assertEqual(self.req(who, "GET", "/api/admin/assets").status_code, want)
                if want == 403:
                    self.assertEqual(self.req(who, "POST", f"/api/admin/assets/{mine['id']}/repair", json={}).status_code, 403)

    def test_online_filter_and_draft_model(self):
        on = self.req("platform-admin", "GET", "/api/admin/assets", params={"status": "online", "limit": 500}).json()["assets"]
        off = self.req("platform-admin", "GET", "/api/admin/assets", params={"status": "offline", "limit": 500}).json()["assets"]
        self.assertTrue(all(a["online"] is True for a in on) and all(a["online"] is False for a in off))
        self.assertTrue(all(a["status"] == "installed" for a in on + off))
        stock = self.req("platform-admin", "GET", "/api/admin/assets", params={"status": "in_stock", "limit": 5}).json()["assets"]
        self.assertTrue(all(a["online"] is None for a in stock))
        draft = self.su.execute("SELECT id FROM device_model WHERE status = 'draft' LIMIT 1").fetchone()
        if draft:
            self.assertEqual(self.req("platform-admin", "POST", "/api/admin/assets", json={"model_id": draft[0], "sn": "zz-d"}).status_code, 409)

    def test_publish_draft_under_retired_variant_409(self):
        mid = self.req("platform-admin", "POST", "/api/admin/models", json={
            "category_code": "power_meter", "brand_id": self.su.execute("SELECT id FROM device_brand WHERE code = 'generic'").fetchone()[0],
            "model_no": f"ZZ-RET-{self.tag}"})
        self.assertEqual(mid.status_code, 201, mid.text)
        m = mid.json()["id"]
        content = registry.template_content(registry.load_templates()["ddsu666"])
        vid = self.su.execute("SELECT id FROM model_variant WHERE model_id = %s", (m,)).fetchone()
        vid = vid[0] if vid else self.req("platform-admin", "POST", f"/api/admin/models/{m}/variants",
                                          json={"code": "default", "name": "默认"}).json()["id"]
        body = {"content": content, "variant_id": vid}
        p = self.req("platform-admin", "POST", f"/api/admin/models/{m}/profiles", json=body)
        self.assertIn(p.status_code, (200, 201), p.text[:300])
        pid = p.json()["id"]
        self.su.execute("UPDATE device_model SET status = 'retired' WHERE id = %s", (m,))
        r = self.req("platform-admin", "POST", f"/api/admin/models/profiles/{pid}/publish", json={"confirm": True})
        self.assertEqual(r.status_code, 409, r.text)


if __name__ == "__main__":
    unittest.main()
