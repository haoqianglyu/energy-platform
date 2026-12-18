"""P2-06a 型号和品牌归属、可见范围（迁移 99zw-model-owner、newco/model_vis.py）：迁移文件形状、连跑两遍 / 反向 / 再正迁、
迁移前已有的型号和品牌逐行不变、唯一索引带归属（两条同号的平台型号仍报重复）、各入口「公共 + 自己私有」隔离、
开关关时各入口响应和合并前的基线相同。库用例要 TEST_DB_DSN，没设时跳过；每个用例在 force_rollback 的事务里跑。
"""
import importlib.util
import json
import os
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import model_vis, registry
from tests.test_profile_import_migration_db import strip_tx

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
FWD = ROOT / "deploy/db/init/99zw-model-owner.sql"
RB = ROOT / "deploy/db/rollback/99zw-model-owner.sql"
FIX = ROOT / "tests/fixtures"
OLD_INDEX = ("CREATE UNIQUE INDEX device_model_brand_no_key ON public.device_model USING btree "
             "(brand_id, lower(regexp_replace(model_no, '[[:space:]_-]+'::text, ''::text, 'g'::text)))")
ENV = {"AGENT_MODELS": "0", "PROJECT_DEVICE_CONFIG": "1", "MODEL_SPEC": "1"}


class ModelOwnerPureTest(unittest.TestCase):
    def test_owners(self):
        P = lambda admin, agents: SimpleNamespace(is_platform_admin=admin, agent_ids=frozenset(agents))   # noqa: E731
        S = lambda kind, agents: SimpleNamespace(kind=kind, agent_ids=frozenset(agents))   # noqa: E731
        self.assertIsNone(model_vis.owners(P(True, ())))
        self.assertEqual(model_vis.owners(P(False, (5, 2))), [2, 5])
        self.assertIsNone(model_vis.owners(S("platform", ())))
        self.assertEqual(model_vis.owners(S("agent", (3,))), [3])
        self.assertEqual(model_vis.args(S("tenant", ())), {"vis_own": [], "vis_mine": []})   # 客户侧只看公共的
        model_vis.require_model(None, P(True, ()), 1)   # 平台管理员、id 为空：不查库
        model_vis.require_brand(None, S("agent", (3,)), None)

    def test_migration_files(self):
        fwd, rb = FWD.read_text(encoding="utf-8"), RB.read_text(encoding="utf-8")
        for sql in (fwd, rb):
            self.assertRegex(sql, r"(?s)\nBEGIN;\nSET LOCAL lock_timeout = '5s';\nLOCK TABLE device_brand, device_model IN ACCESS EXCLUSIVE MODE;\n.*\nCOMMIT;\n$")
        self.assertGreater(FWD.name, "99zv-profile-import.sql")   # 排在合并前最后一个之后（字节序，同 migrate.sh）
        self.assertLess(rb.index("CREATE TABLE device_model_backup_99zw"), rb.index("DROP COLUMN IF EXISTS owner_agent_id"))
        self.assertTrue(rb.rstrip().endswith("DELETE FROM schema_migrations WHERE filename = '99zw-model-owner.sql';\nCOMMIT;"))
        self.assertIn(f"./{FWD.relative_to(ROOT)}:/docker-entrypoint-initdb.d/{FWD.name}:ro", (ROOT / "compose.yaml").read_text(encoding="utf-8"))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ModelOwnerMigrationDbTest(unittest.TestCase):
    SHAPE = ("SELECT (SELECT string_agg(table_name || '.' || column_name || ':' || data_type || ':' || is_nullable || ':' || "
             "coalesce(column_default, ''), ',' ORDER BY table_name, column_name) FROM information_schema.columns "
             "WHERE table_name IN ('device_model', 'device_brand')), "
             "(SELECT string_agg(indexdef, ',' ORDER BY indexname) FROM pg_indexes WHERE tablename IN ('device_model', 'device_brand')), "
             "(SELECT string_agg(conname || ':' || pg_get_constraintdef(oid), ',' ORDER BY conname) FROM pg_constraint "
             "WHERE conrelid IN ('device_model'::regclass, 'device_brand'::regclass))")

    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)

    def setUp(self):
        self.enterContext(self.su.transaction(force_rollback=True))
        self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL)")
        # 99zzb（规格带归属）依赖 99zw 的列：反向先撤它，正迁时像 migrate.sh 那样跟着重跑
        self.fwd = "".join(strip_tx(p.read_text(encoding="utf-8")) for p in (FWD, ROOT / "deploy/db/init/99zzb-model-spec-owner.sql"))
        self.rb = "".join(strip_tx(p.read_text(encoding="utf-8")) for p in (ROOT / "deploy/db/rollback/99zzb-model-spec-owner.sql", RB))
        self.brand = self.q("SELECT id FROM device_brand WHERE code = 'generic'")[0]

    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def model(self, no, owner=None, vis="public"):
        return self.q("INSERT INTO device_model (category_code, brand_id, model_no, owner_agent_id, visibility) "
                      "VALUES ('power_meter', %s, %s, %s, %s) RETURNING id", self.brand, no, owner, vis)[0]

    def agent(self):
        return self.q("INSERT INTO agent (code, name) VALUES (%s, 'zz 归属') RETURNING id", f"zz-own-{uuid.uuid4().hex[:6]}")[0]

    def test_rerun_rollback_and_reapply(self):
        after = self.q(self.SHAPE)
        self.assertIn("NULLS NOT DISTINCT", after[1])
        self.su.execute(self.fwd)
        self.su.execute(self.fwd)
        self.assertEqual(self.q(self.SHAPE), after)
        self.su.execute("INSERT INTO schema_migrations VALUES ('99zw-model-owner.sql', 'x') ON CONFLICT DO NOTHING")
        self.su.execute(self.rb)
        self.assertEqual(self.q("SELECT indexdef FROM pg_indexes WHERE indexname = 'device_model_brand_no_key'")[0], OLD_INDEX)
        self.assertEqual(self.q("SELECT count(*) FROM information_schema.columns WHERE table_name IN ('device_model', 'device_brand') "
                                "AND column_name IN ('owner_agent_id', 'visibility')")[0], 0)
        self.assertEqual(self.q("SELECT count(*) FROM schema_migrations WHERE filename = '99zw-model-owner.sql'")[0], 0)
        self.assertEqual(self.q("SELECT count(*) FROM device_model_backup_99zw")[0], self.q("SELECT count(*) FROM device_model")[0])
        self.su.execute(self.fwd)
        self.assertEqual(self.q(self.SHAPE), after)
        with self.assertRaises(self.psycopg.errors.DuplicateTable), self.su.transaction():   # 旧备份表还在：整个中止
            self.su.execute(self.rb)

    def test_rollback_aborts_with_private_rows(self):
        self.model(f"ZZ-OWN-{uuid.uuid4().hex[:6]}", self.agent(), "private")
        with self.assertRaises(self.psycopg.errors.RaiseException), self.su.transaction():
            self.su.execute(self.rb)
        self.assertIsNone(self.q("SELECT to_regclass('device_model_backup_99zw')")[0])

    def test_existing_rows_unchanged_by_forward(self):
        """反向 SQL 退回迁移前结构，按旧结构建品牌和型号，再正迁：原有列逐行不变、新列是默认值（平台 / public）、两张表没重写。"""
        self.su.execute(self.rb)
        b = self.q("INSERT INTO device_brand (code, name, aliases) VALUES (%s, 'zz 迁移前', '{zz-m}') RETURNING id", f"zz-own-{uuid.uuid4().hex[:6]}")[0]
        for no, st in (("ZZ-PRE-1", "active"), ("ZZ PRE 2", "draft")):
            self.su.execute("INSERT INTO device_model (category_code, brand_id, model_no, rated, status, twin_template) VALUES ('power_meter', %s, %s, '{\"a\": 1}', %s, 'meter')",
                            (b, no, st))
        snap = ("SELECT (SELECT jsonb_agg(to_jsonb(m) - 'owner_agent_id' - 'visibility' ORDER BY id) FROM device_model m), "
                "(SELECT jsonb_agg(to_jsonb(b) - 'owner_agent_id' ORDER BY id) FROM device_brand b), "
                "pg_relation_filenode('device_model'), pg_relation_filenode('device_brand')")
        before = self.q(snap)
        self.assertGreaterEqual(len(before[0]), 2)
        self.su.execute(self.fwd)
        self.assertEqual(self.q(snap), before)
        self.assertEqual(self.q("SELECT count(*) FROM device_model WHERE owner_agent_id IS NOT NULL OR visibility <> 'public'")[0], 0)
        self.assertEqual(self.q("SELECT count(*) FROM device_brand WHERE owner_agent_id IS NOT NULL")[0], 0)

    def test_unique_index_with_owner(self):
        a, b = self.agent(), self.agent()
        no = f"ZZ-UQ-{uuid.uuid4().hex[:6]}"
        self.model(no)
        with self.assertRaises(self.psycopg.errors.UniqueViolation), self.su.transaction():   # 两条同号的平台型号仍报重复
            self.model(no.lower().replace("-", " "))
        self.model(no, a, "private")                       # 私有和公共同号：库里放行（提示「公共库已有」是 P2-06b 接口的事）
        self.model(no, b, "private")                       # 两家服务商各自私有：不互相撞号
        with self.assertRaises(self.psycopg.errors.UniqueViolation), self.su.transaction():
            self.model(no + "_", a, "private")             # 同一家自己重复
        with self.assertRaises(self.psycopg.errors.CheckViolation), self.su.transaction():
            self.model(f"ZZ-UQ-{uuid.uuid4().hex[:6]}", None, "private")   # 私有必须有归属


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ModelOwnerIsolationDbTest(unittest.TestCase):
    """服务商 A = agent_demo 的服务商；B = 新建的服务商。A 看得见公共 + A 私有，B 的私有在每个入口都 403；平台全看得见。"""
    @classmethod
    def setUpClass(cls):
        import psycopg

        from newco import auth
        cls.auth = auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)

    def setUp(self):
        from tests.test_model_spec_db import _OnePool
        self.enterContext(self.su.transaction(force_rollback=True))
        for p in (mock.patch.object(api, "pool", _OnePool(self.su)), mock.patch.dict(os.environ, ENV)):
            p.start()
            self.addCleanup(p.stop)
        self.tokens = {}
        for login in ("platform-admin", "agent_demo"):
            self.tokens[login] = tok = self.auth.new_token()
            self.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                            "FROM users WHERE login = %s", (self.auth.token_hash(tok), login))
        A = self.q("SELECT s.agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id WHERE u.login = 'agent_demo' AND s.role = 'agent_admin'")[0]
        B = self.q("INSERT INTO agent (code, name) VALUES (%s, 'zz 代理乙') RETURNING id", f"zz-own-{uuid.uuid4().hex[:6]}")[0]
        self.A, self.B = A, B
        self.su.execute("INSERT INTO device_category (code, name, role, legacy_kind) VALUES ('zz_own', 'zz 归属', 'acq', 'meter')")
        self.pub = pub = self.q("SELECT id FROM device_brand WHERE code = 'generic'")[0]
        self.bA, self.bB = (self.q("INSERT INTO device_brand (code, name, owner_agent_id) VALUES (%s, %s, %s) RETURNING id",
                                   f"zz-own-{x}-{uuid.uuid4().hex[:6]}", f"zz 私有品牌 {x}", o)[0] for x, o in (("a", A), ("b", B)))
        self.m = {}
        # bg = B 挂在公共品牌下的私有型号：A 的公共品牌计数不能数它（Opus 必修 1）
        for k, brand, owner, cat in (("pub", pub, None, "zz_own"), ("a", self.bA, A, "zz_own"), ("b", self.bB, B, "zz_own"),
                                     ("bg", pub, B, "zz_own"), ("gw", self.bB, B, "edge_gateway")):
            self.m[k] = mid = self.q("INSERT INTO device_model (category_code, brand_id, model_no, status, twin_template, owner_agent_id, visibility) "
                                     "VALUES (%s, %s, %s, 'active', 'meter', %s, %s) RETURNING id",
                                     cat, brand, f"ZZ-OWN-{k}-{uuid.uuid4().hex[:6]}", owner, "public" if owner is None else "private")[0]
            vid = self.q("INSERT INTO model_variant (model_id) VALUES (%s) RETURNING id", mid)[0]
            self.su.execute("INSERT INTO model_profile (model_id, variant_id, version, transport, content, status, published_at) VALUES "
                            "(%s, %s, 1, 'modbus', '{\"points\": [{\"key\": \"p_total\", \"addr\": 0, \"type\": \"float32\", \"unit\": \"kW\"}], "
                            "\"polls\": [{\"fc\": 3, \"start\": 0, \"count\": 2}]}', 'published', now())", (mid, vid))
            registry.ensure_default_specs(self.su, mid)
        t, ou = self.q("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'")
        self.sid, self.sidB = (self.q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, 'zz 归属站', %s) RETURNING id",
                                      t, ou, f"zz-own-{uuid.uuid4().hex[:6]}", ag)[0] for ag in (A, B))
        self.scode = self.q("SELECT code FROM station WHERE id = %s", self.sid)[0]
        self.tenant = t
        self.asset = {}
        for k in ("a", "b"):   # 库里直接写成都分配给 A（接口造不出来，见 test_write_allocate）：配入 / 更换照样拦 B 的私有型号
            self.asset[k] = self.q("INSERT INTO device_asset (model_id, sn) VALUES (%s, %s) RETURNING id", self.m[k], f"ZZ-OWN-SN-{k}")[0]
        self.su.execute("UPDATE device_asset SET status = 'allocated', agent_id = %s WHERE id = ANY(%s)", (A, list(self.asset.values())))

    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def req(self, who, method, path, **kw):
        from fastapi.testclient import TestClient
        cl = TestClient(api.app)
        cl.cookies.set(self.auth.COOKIE, self.tokens[who])
        return cl.request(method, path, **kw)

    def st(self, r, status):
        self.assertEqual(r.status_code, status, r.text)
        if status == 403:
            self.assertEqual(r.json()["code"], "out_of_scope")
        return r.json()

    def test_library_reads(self):
        m = self.m
        for who, want in (("agent_demo", {m["pub"], m["a"]}), ("platform-admin", {m[k] for k in ("pub", "a", "b", "bg")})):
            with self.subTest(who=who):
                plat = who == "platform-admin"
                r = self.st(self.req(who, "GET", "/api/admin/models", params={"q": "ZZ-OWN-", "category": "zz_own", "facets": "brand", "page_size": 100}), 200)
                self.assertEqual({i["id"] for i in r["items"]}, want)
                self.assertEqual(str(self.bB) in r["facets"]["brand"], plat)
                self.assertEqual(r["facets"]["brand"][str(self.pub)] >= 2, plat)   # q 只命中本场景：公共品牌下 pub + bg
                cats = self.st(self.req(who, "GET", "/api/admin/models/categories"), 200)["items"]
                self.assertEqual(next(c["model_count"] for c in cats if c["code"] == "zz_own"), len(want))
                brands = {b["id"]: b["model_count"] for b in self.st(self.req(who, "GET", "/api/admin/models/brands"), 200)["items"]}
                self.assertEqual(brands.get(self.bA), 1)
                self.assertEqual(self.bB in brands, plat)
                self.assertEqual(brands[self.pub], self.q(   # 公共品牌的计数：服务商不含 bg（B 挂在公共品牌下的私有型号）
                    "SELECT count(*) FROM device_model m JOIN device_category c ON c.code = m.category_code WHERE m.brand_id = %s "
                    "AND (%s OR (m.status = 'active' AND c.status = 'active' AND m.id <> %s))", self.pub, plat, m["bg"])[0])
                for k in ("pub", "a", "b", "bg"):
                    ok = m[k] in want
                    self.st(self.req(who, "GET", f"/api/admin/models/{m[k]}"), 200 if ok else 403)
                    self.st(self.req(who, "GET", f"/api/admin/models/{m[k]}/specs"), 200 if ok else 403)
                    self.st(self.req(who, "GET", "/api/admin/assets", params={"model_id": m[k]}), 200 if ok else 403)
                for b in (str(self.bB), f"{self.bA},{self.bB}"):   # 型号列表按别家私有品牌筛（多值里有一个就算）→ 403（Codex 必修 2）
                    self.st(self.req(who, "GET", "/api/admin/models", params={"brand_id": b}), 200 if plat else 403)
                self.st(self.req(who, "GET", "/api/admin/models", params={"brand_id": self.bA}), 200)
                self.st(self.req(who, "GET", "/api/admin/assets", params={"brand_id": self.bB}), 200 if plat else 403)
                self.st(self.req(who, "GET", "/api/admin/assets", params={"brand_id": self.bA}), 200)
                # 不存在的 id：服务商和看不见的一样 403（missing_status），平台照旧 404 / 空列表
                for path, params in (("/api/admin/models/999999999", {}), ("/api/admin/models/999999999/specs", {}),
                                     ("/api/admin/models", {"brand_id": 999999999}), ("/api/admin/assets", {"model_id": 999999999}),
                                     ("/api/admin/assets", {"brand_id": 999999999})):
                    self.st(self.req(who, "GET", path, params=params), 403 if not plat else (404 if "999999999" in path else 200))

    def test_write_assign_replace(self):
        """配入（三种给法）、原位更换：私有型号只能进归属服务商的站，服务商和平台一样（Codex 必修 1，写侧）。"""
        dev = f"/api/admin/projects/{self.sid}/config-devices"
        for i, body in enumerate(({"model": {"model_id": self.m["b"]}}, {"customer": {"model_id": self.m["b"]}}, {"asset_id": self.asset["b"]})):
            with self.subTest(body=body):
                self.st(self.req("agent_demo", "POST", dev, json={**body, "code": f"zz-own-x{i}", "name": "x"}), 403)
        self.st(self.req("agent_demo", "POST", dev, json={"model": {"model_id": 999999999}, "code": "zz-own-n", "name": "n"}), 403)
        d = self.st(self.req("agent_demo", "POST", dev, json={"model": {"model_id": self.m["a"]}, "code": "zz-own-a", "name": "a"}), 201)
        self.st(self.req("agent_demo", "POST", f"/api/admin/config-devices/{d['id']}/replace", json={"asset_id": self.asset["b"]}), 403)
        self.st(self.req("agent_demo", "POST", f"/api/admin/config-devices/{d['id']}/replace", json={"asset_id": self.asset["a"]}), 200)
        self.st(self.req("platform-admin", "POST", dev, json={"model": {"model_id": self.m["b"]}, "code": "zz-own-p", "name": "p"}), 403)
        self.st(self.req("platform-admin", "POST", f"/api/admin/projects/{self.sidB}/config-devices",
                         json={"model": {"model_id": self.m["b"]}, "code": "zz-own-p", "name": "p"}), 201)
        self.assertEqual(self.q("SELECT count(*) FROM device WHERE model_id = %s", self.m["b"])[0], 1)

    def test_write_allocate_gateway_station(self):
        """平台分配台账、登记网关（新建 / 现成资产）、项目换服务商：同样按目标服务商判。"""
        P = "platform-admin"
        fresh = [self.q("INSERT INTO device_asset (model_id, sn) VALUES (%s, %s) RETURNING id", self.m[k], f"ZZ-OWN-NEW-{k}")[0] for k in ("b", "gw")]
        alloc = lambda ids, ag: self.req(P, "POST", "/api/admin/assets/allocate", json={"asset_ids": ids, "agent_id": ag, "confirm": True})   # noqa: E731
        self.st(alloc(fresh[:1], self.A), 403)
        self.st(alloc(fresh[:1], self.B), 200)
        gw = lambda sid, **kw: self.req(P, "POST", "/api/admin/gateways", json={"station_id": sid, "name": "zz", **kw})   # noqa: E731
        self.st(gw(self.sid, model_id=self.m["gw"]), 403)
        self.st(gw(self.sid, asset_id=fresh[1]), 403)
        self.st(gw(self.sidB, model_id=self.m["gw"]), 201)
        self.st(gw(self.sidB, asset_id=fresh[1]), 201)
        move = lambda sid, ag: self.req(P, "POST", f"/api/admin/projects/{sid}/agent",   # noqa: E731
                                        json={"agent_id": ag, "confirm": self.q("SELECT code FROM station WHERE id = %s", sid)[0]})
        self.st(move(self.sidB, self.A), 403)   # 站上有 B 的私有型号（网关台账）
        self.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, model_id, managed_by) VALUES (%s, %s, 'zz-own-mv', 'mv', 'meter', %s, 'db')",
                        (self.tenant, self.sid, self.m["b"]))   # 库里直接造出 A 的站上有 B 的私有型号：换给 B 放行，换给别家不行
        self.st(move(self.sid, self.B), 200)
        self.st(move(self.sid, self.A), 403)

    def test_twin_uses_station_agent_models_only(self):
        for k in ("pub", "a", "b"):
            self.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, model_id, managed_by) VALUES (%s, %s, %s, %s, 'meter', %s, 'db')",
                            (self.tenant, self.sid, f"zz-own-{k}", k, self.m[k]))
        st = {"id": self.sid, "code": self.scode, "name": "zz 归属站", "tenant_id": self.tenant}
        every = {d["code"]: d for d in api._twin_compose(st, pick="auto", conn=self.su)[1]["ctx"]["every"]}
        self.assertEqual({k: (every[f"zz-own-{k}"]["device_type"], every[f"zz-own-{k}"]["twin_template"]) for k in ("pub", "a", "b")},
                         {"pub": ("zz_own", "meter"), "a": ("zz_own", "meter"), "b": (None, None)})

    def priv(self, brand, no, cat="power_meter"):
        return self.q("INSERT INTO device_model (category_code, brand_id, model_no, owner_agent_id, visibility) "
                      "VALUES (%s, %s, %s, %s, 'private') RETURNING id", cat, brand, no, self.B)[0]

    def test_registry_ignores_private_same_no(self):
        """pointmap 导入、占位型号按（品牌, 型号号）只认平台的：库里只有同号私有型号时新建平台型号，私有的不被挂用法、不被认领（Codex 必修 3）。"""
        brand = self.q("INSERT INTO device_brand (code, name) VALUES (%s, 'zz 导入') RETURNING id", f"zz-own-r-{uuid.uuid4().hex[:6]}")
        no = f"ZZ-REG-{uuid.uuid4().hex[:6]}"
        priv = self.priv(brand[0], no)
        name, td = next(iter(registry.load_templates().items()))
        tpl = f"zz_own_{uuid.uuid4().hex[:6]}"
        got = registry.import_models(self.su, {tpl: {**td, "brand": self.q("SELECT code FROM device_brand WHERE id = %s", brand[0])[0],
                                                     "model": no, "category": "power_meter"}})
        self.assertEqual(got["models"], 1)
        self.assertEqual(self.q("SELECT m.owner_agent_id, m.id <> %s FROM model_variant v JOIN device_model m ON m.id = v.model_id "
                                "WHERE v.source_template = %s", priv, tpl), (None, True))
        self.assertEqual(self.q("SELECT count(*) FROM model_variant WHERE model_id = %s", priv)[0], 0)
        no2 = f"ZZ-DRAFT-{uuid.uuid4().hex[:6]}"
        priv2 = self.priv(brand[0], no2)
        mid, _ = registry._draft_model(self.su, brand[0], "power_meter", no2)
        self.assertNotEqual(mid, priv2)
        self.assertEqual(self.q("SELECT owner_agent_id, status FROM device_model WHERE id = %s", mid), (None, "draft"))

    def test_import_rows_prefer_public(self):
        """台账批量导入按名称对型号：同号的私有型号排在公共的前后都先认公共的（Opus 细节 1）。"""
        from newco import api_admin_assets as AA
        no = f"ZZ-IMP-{uuid.uuid4().hex[:6]}"
        self.priv(self.pub, no, "zz_own")
        pub = self.q("INSERT INTO device_model (category_code, brand_id, model_no, status) VALUES ('zz_own', %s, %s, 'active') RETURNING id", self.pub, no)[0]
        self.q("INSERT INTO device_model (category_code, brand_id, model_no, owner_agent_id, visibility) VALUES ('zz_own', %s, %s, %s, 'private') RETURNING id",
               self.pub, no, self.A)
        errs, ok = AA._check_rows(self.su, [AA.ImportRow(category="zz_own", brand="generic", model=no, sn=f"ZZ-IMP-SN-{no}")])
        self.assertEqual((errs, [r[1] for r in ok]), ([], [pub]))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ModelOwnerFlagOffBaselineDbTest(unittest.TestCase):
    def test_matches_pre_merge_baseline(self):
        """AGENT_MODELS 关（库里只有公共型号）：可见范围过滤用到的每个入口，平台管理员和服务商管理员的状态码和完整响应、孪生底图取到的
        型号字段，和合并前 main（29cb0c1）跑出来的基线逐条相同（下面改写的 3 条是有意的 404 → 403，基线文件本身不动）。基线怎么生成见 fixtures/model_owner_off_baseline_gen.py。"""
        import psycopg
        spec = importlib.util.spec_from_file_location("model_owner_off_baseline_gen", FIX / "model_owner_off_baseline_gen.py")
        gen = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gen)
        want = json.loads((FIX / "model_owner_off_baseline.json").read_text(encoding="utf-8"))
        with psycopg.connect(DSN, autocommit=True) as su:
            got = gen.run(su)
        for w in want:   # 有意的变化（评审第 1 轮）：服务商按 id 请求不存在 / 看不见（草稿）的型号 404 → 403，同 missing_status
            if w[0] == "agent_demo" and w[2].startswith("/api/admin/models/<n>") and w[3] == 404:
                w[3:] = [403, {"detail": "没有权限使用这个型号", "code": "out_of_scope"}]
        for g in got:    # MODEL_SPEC 开时配置接口多带的几项、台账多带的 spec 不在基线里
            if "/api/admin/assets" in g[2] and isinstance(g[4], dict):
                for x in [g[4], *g[4].get("items", [])]:
                    if isinstance(x, dict):
                        x.pop("spec", None)
            if "config-devices" in g[2] and isinstance(g[4], dict):
                for x in [g[4], *g[4].get("items", [])]:
                    for k in ("spec_id", "spec_name", "rated", "spec_update"):
                        x.pop(k, None)
        self.assertEqual(len(got), len(want))
        for w, g in zip(want, got):
            with self.subTest(call=w[:3]):
                self.assertEqual(g, w)
