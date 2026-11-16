"""列表分页 P4（设备库、型号库）数据库测试。没设 TEST_DB_DSN 时跳过（服务器临时库跑）。
越界页 total、facets（不应用本维度筛选）、型号 > 100 个时按类别 + 品牌带参数仍能取到任意一个、设备履历超 20 条翻到最早（P3 遗留）。"""
import os
import unittest
from datetime import datetime, timedelta, timezone

DSN = os.environ.get("TEST_DB_DSN")
BJ = timezone(timedelta(hours=8))
N_MODELS, N_ASSETS, N_EVENTS = 130, 45, 45


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ListP4DbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth
        cls.api, cls.auth = api, auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.su.execute("GRANT USAGE ON SCHEMA public TO newco_api")
        cls.su.execute("GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, ingest_batch, roles "
                       "TO newco_api")
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.tok = auth.new_token()
        n = cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                           "FROM users WHERE login = 'platform-admin'", (auth.token_hash(cls.tok),)).rowcount
        assert n == 1, "临时库里没有 platform-admin"
        cls.cat = cls.su.execute("SELECT code FROM device_category WHERE status = 'active' ORDER BY sort, code LIMIT 1").fetchone()[0]
        cls.brand = cls.su.execute("INSERT INTO device_brand (code, name) VALUES ('zzp4', 'ZZ 四段') RETURNING id").fetchone()[0]
        cls.models = [cls.su.execute("INSERT INTO device_model (category_code, brand_id, model_no, status) VALUES (%s, %s, %s, 'draft') "
                                     "RETURNING id", (cls.cat, cls.brand, f"ZZP4-{i:03d}")).fetchone()[0] for i in range(N_MODELS)]
        m0 = cls.su.execute("SELECT m.id, m.category_code FROM device_model m WHERE m.brand_id <> %s ORDER BY m.id LIMIT 1",
                            (cls.brand,)).fetchone() or (cls.models[0], cls.cat)
        cls.asset_cat = m0[1]
        b2 = cls.su.execute("INSERT INTO device_brand (code, name) VALUES ('zzp4b', 'ZZ 四段乙') RETURNING id").fetchone()[0]
        cls.su.execute("INSERT INTO device_model (category_code, brand_id, model_no, status) VALUES (%s, %s, 'ZZP4B-000', 'draft')",
                       (cls.cat, b2))   # 第二个品牌，品牌维度至少 2 个品牌才成立
        cls.assets = [cls.su.execute("INSERT INTO device_asset (model_id, sn) VALUES (%s, %s) RETURNING id",
                                     (m0[0], f"ZZP4-SN-{i:03d}")).fetchone()[0] for i in range(N_ASSETS)]
        cls.ev_at = [datetime(2020, 1, 1, tzinfo=BJ) + timedelta(hours=i) for i in range(N_EVENTS)]
        for at in cls.ev_at:
            cls.su.execute("INSERT INTO device_asset_event (asset_id, at, action, from_status, to_status, detail) "
                           "VALUES (%s, %s, 'repair', 'in_stock', 'in_stock', '{\"zz\": \"p4\"}')", (cls.assets[0], at))

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = %s", (cls.auth.token_hash(cls.tok),))
        cls.api.pool = cls._orig
        cls.pool.close()
        cls.su.close()   # 造的数据随临时库一起删

    def get(self, path, _code=200, **p):
        self.client.cookies.clear()
        r = self.client.get(path, params=p, cookies={self.auth.COOKIE: self.tok})
        self.assertEqual(r.status_code, _code, r.text)
        return r.json()

    def test_assets_pages_and_out_of_range_total(self):
        seen = []
        for page in (1, 2, 3):
            r = self.get("/api/admin/assets", q="ZZP4-SN-", page=page, page_size=20, sort="sn")
            self.assertEqual((r["page"], r["page_size"], r["total"]), (page, 20, N_ASSETS))
            seen += [a["sn"] for a in r["items"]]
        self.assertEqual(seen, [f"ZZP4-SN-{i:03d}" for i in range(N_ASSETS)])   # 每条恰好一次
        r = self.get("/api/admin/assets", q="ZZP4-SN-", page=9, page_size=20)
        self.assertEqual((r["items"], r["total"]), ([], N_ASSETS))
        self.assertEqual(self.get("/api/admin/assets", q="ZZP4-SN-", limit=500)["page_size"], 100)   # 废弃别名，超过 100 按 100

    def test_assets_facets_ignore_own_dimension(self):
        r = self.get("/api/admin/assets", q="ZZP4-SN-", status="allocated", facets="status,category", page_size=1)
        self.assertEqual(r["total"], 0)
        self.assertEqual(r["facets"]["status"], {"in_stock": N_ASSETS})   # 状态维度不应用 status 筛选
        self.assertEqual(r["facets"]["category"], {})                     # 类别维度应用了 status 筛选
        r = self.get("/api/admin/assets", q="ZZP4-SN-", facets="category", page_size=1)
        self.assertEqual(r["facets"]["category"], {self.asset_cat: N_ASSETS})
        self.get("/api/admin/assets", 400, facets="nope")
        self.get("/api/admin/assets", 400, sort="nope")

    def test_models_over_100_reachable_by_cascade_params(self):
        base = {"category": self.cat, "brand_id": self.brand, "status": "draft"}
        r1 = self.get("/api/admin/models", **base, sort="model_no", page_size=100)
        r2 = self.get("/api/admin/models", **base, sort="model_no", page_size=100, page=2)
        self.assertEqual((r1["total"], len(r1["items"]), len(r2["items"])), (N_MODELS, 100, N_MODELS - 100))
        self.assertEqual({m["id"] for m in r1["items"] + r2["items"]}, set(self.models))
        hit = self.get("/api/admin/models", **base, q="zzp4-129")["items"]   # 远程搜索，不分大小写
        self.assertEqual([m["id"] for m in hit], [self.models[129]])
        r = self.get("/api/admin/models", **base, page=99)
        self.assertEqual((r["items"], r["total"]), ([], N_MODELS))
        r = self.get("/api/admin/models", brand_id=f"{self.brand}", facets="category,brand,status", page_size=1)
        self.assertEqual(r["facets"]["category"], {self.cat: N_MODELS})
        self.assertGreaterEqual(len(r["facets"]["brand"]), 2)                # 品牌维度不应用 brand 筛选
        self.assertEqual(r["facets"]["brand"][str(self.brand)], N_MODELS)
        self.assertEqual(r["facets"]["status"], {"draft": N_MODELS})
        self.get("/api/admin/models", 400, status="nope")
        self.get("/api/admin/models", 400, brand_id="x")

    def test_models_agent_sees_no_draft(self):
        tok = self.auth.new_token()
        self.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                        "FROM users WHERE login = 'agent_demo'", (self.auth.token_hash(tok),))
        self.client.cookies.clear()
        r = self.client.get("/api/admin/models", params={"brand_id": self.brand, "facets": "status"}, cookies={self.auth.COOKIE: tok})
        if r.status_code == 401:
            self.skipTest("临时库里没有 agent_demo")
        self.assertEqual((r.status_code, r.json()["total"], r.json()["facets"]["status"]), (200, 0, {}))

    def test_asset_history_over_20_pages_back_to_earliest(self):
        d = self.get(f"/api/admin/assets/{self.assets[0]}")
        evs, cur = [e for e in d["events"] if (e.get("detail") or {}).get("zz") == "p4"], d.get("events_next_cursor")
        self.assertEqual(len(d["events"]), 20)
        self.assertIsNotNone(cur)
        for _ in range(10):
            if not cur:
                break
            r = self.get(f"/api/admin/assets/{self.assets[0]}/events", cursor=cur)
            evs += [e for e in r["items"] if (e.get("detail") or {}).get("zz") == "p4"]
            cur = r["next_cursor"]
        self.assertIsNone(cur)
        self.assertEqual(len({e["id"] for e in evs}), N_EVENTS)
        self.assertEqual(datetime.fromisoformat(evs[-1]["at"]), self.ev_at[0])   # 最后一条是最早的
