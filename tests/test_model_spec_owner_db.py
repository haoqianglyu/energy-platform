"""P2-06b-1 规格唯一性带归属（迁移 99zzb-model-spec-owner）：连跑两遍 / 反向 / 再正迁、归属由触发器维护（newco_api 也行）、
不同归属的同号规格互不相撞（库、registry.spec_no_taken、接口的 _clash），平台规格之间照旧查重，平台 pointmap 导入不受私有规格影响。
库用例要 TEST_DB_DSN，没设时跳过；每个用例在 force_rollback 的事务里跑。"""
import os
import unittest
import uuid
from pathlib import Path

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import api_admin_models as M
from newco import registry
from newco.errors import ApiError
from tests.test_profile_import_migration_db import strip_tx

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
FWD = ROOT / "deploy/db/init/99zzb-model-spec-owner.sql"
RB = ROOT / "deploy/db/rollback/99zzb-model-spec-owner.sql"
OLD_INDEX = ("CREATE UNIQUE INDEX model_spec_brand_no_key ON public.model_spec USING btree "
             "(brand_id, lower(regexp_replace(model_no, '[[:space:]_-]+'::text, ''::text, 'g'::text))) WHERE (suffix <> ''::text)")


class SpecOwnerFilesTest(unittest.TestCase):
    def test_files(self):
        fwd, rb = FWD.read_text(encoding="utf-8"), RB.read_text(encoding="utf-8")
        head = r"(?s)\nBEGIN;\nSET LOCAL lock_timeout = '500ms';\nLOCK TABLE device_model IN SHARE ROW EXCLUSIVE MODE;\nLOCK TABLE model_spec IN ACCESS EXCLUSIVE MODE;\n.*\nCOMMIT;\n$"
        for sql in (fwd, rb):
            self.assertRegex(sql, head)
        self.assertGreater(FWD.name, "99zza-station-address.sql")   # 字节序，同 migrate.sh
        self.assertTrue(rb.rstrip().endswith("DELETE FROM schema_migrations WHERE filename = '99zzb-model-spec-owner.sql';\nCOMMIT;"))
        self.assertIn(f"./{FWD.relative_to(ROOT)}:/docker-entrypoint-initdb.d/{FWD.name}:ro", (ROOT / "compose.yaml").read_text(encoding="utf-8"))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class SpecOwnerDbTest(unittest.TestCase):
    SHAPE = ("SELECT (SELECT string_agg(column_name || ':' || data_type || ':' || is_nullable, ',' ORDER BY column_name) "
             "FROM information_schema.columns WHERE table_name = 'model_spec'), "
             "(SELECT string_agg(indexdef, ',' ORDER BY indexname) FROM pg_indexes WHERE tablename = 'model_spec'), "
             "(SELECT string_agg(pg_get_triggerdef(oid), ',' ORDER BY tgname) FROM pg_trigger WHERE NOT tgisinternal "
             "AND tgrelid IN ('model_spec'::regclass, 'device_model'::regclass))")

    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.err = psycopg.errors
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)

    def setUp(self):
        self.enterContext(self.su.transaction(force_rollback=True))
        self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL)")
        self.fwd, self.rb = strip_tx(FWD.read_text(encoding="utf-8")), strip_tx(RB.read_text(encoding="utf-8"))
        self.brand = self.q("SELECT id FROM device_brand WHERE code = 'generic'")[0]
        self.a, self.b = (self.q("INSERT INTO agent (code, name) VALUES (%s, 'zz 规格归属') RETURNING id", f"zz-so-{uuid.uuid4().hex[:6]}")[0] for _ in "ab")

    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def model(self, owner=None, no=None):
        return self.q("INSERT INTO device_model (category_code, brand_id, model_no, owner_agent_id, visibility) VALUES ('power_meter', %s, %s, %s, %s) RETURNING id",
                      self.brand, no or f"ZZ-SO-{uuid.uuid4().hex[:8]}", owner, "private" if owner else "public")[0]

    def spec(self, model, no, suffix="X"):
        return self.q("INSERT INTO model_spec (model_id, suffix, model_no) VALUES (%s, %s, %s) RETURNING id", model, suffix, no)[0]

    def owner(self, sid):
        return self.q("SELECT owner_agent_id FROM model_spec WHERE id = %s", sid)[0]

    def test_forward_twice_and_rollback(self):
        shape = self.q(self.SHAPE)
        self.su.execute(self.fwd)
        self.assertEqual(self.q(self.SHAPE), shape)
        self.su.execute("INSERT INTO schema_migrations VALUES ('99zzb-model-spec-owner.sql', 'x') ON CONFLICT DO NOTHING")
        self.su.execute(self.rb)
        self.assertEqual(self.q("SELECT indexdef FROM pg_indexes WHERE indexname = 'model_spec_brand_no_key'")[0], OLD_INDEX)
        self.assertEqual(self.q("SELECT count(*) FROM schema_migrations WHERE filename = '99zzb-model-spec-owner.sql'")[0], 0)
        s = self.spec(self.model(self.a), "ZZ-SO-PRE")   # 迁移前就有的私有型号的规格：正迁时回填
        before = self.q("SELECT jsonb_agg(to_jsonb(x) - 'owner_agent_id' ORDER BY id) FROM model_spec x")
        self.su.execute(self.fwd)
        self.assertEqual((self.q(self.SHAPE), self.owner(s)), (shape, self.a))
        self.assertEqual(self.q("SELECT jsonb_agg(to_jsonb(x) - 'owner_agent_id' ORDER BY id) FROM model_spec x"), before)   # 原有列逐行不变

    def test_rollback_aborts_when_owners_share_a_number(self):
        self.spec(self.model(), "ZZ-SO-SAME")
        self.spec(self.model(self.a), "ZZ-SO-SAME")
        with self.assertRaises(self.err.UniqueViolation), self.su.transaction():
            self.su.execute(self.rb)

    def test_owner_follows_model_even_for_api_role(self):
        self.assertFalse(self.q("SELECT has_column_privilege('newco_api', 'model_spec', 'owner_agent_id', 'UPDATE')")[0])
        self.assertFalse(self.q("SELECT has_function_privilege('newco_api', 'device_model_owner_sync()', 'EXECUTE')")[0])
        m = self.model(self.a)
        with self.su.transaction():
            self.su.execute("SET LOCAL ROLE newco_api")
            s = self.q("INSERT INTO model_spec (model_id, suffix, model_no, owner_agent_id) VALUES (%s, 'X', 'ZZ-SO-F', %s) RETURNING id", m, self.b)[0]
            self.assertEqual(self.owner(s), self.a)   # 接口写错也没用：以型号为准
            self.su.execute("UPDATE device_model SET owner_agent_id = %s WHERE id = %s", (self.b, m))
            self.su.execute("RESET ROLE")
        self.assertEqual(self.owner(s), self.b)

    def test_unique_per_owner(self):
        no = f"ZZ-SO-{uuid.uuid4().hex[:6]}"
        p, pa, pb = self.model(), self.model(self.a), self.model(self.b)
        self.spec(p, no)
        with self.assertRaises(self.err.UniqueViolation), self.su.transaction():
            self.spec(self.model(), no.lower().replace("-", " "))   # 平台规格之间照旧
        self.spec(pa, no)
        self.spec(pb, no)                                           # 别家、公共同号都不撞
        with self.assertRaises(self.err.UniqueViolation), self.su.transaction():
            self.spec(self.model(self.a), no)                       # 同一家自己重复

    def test_lookups_do_not_leak_other_owners(self):
        no = f"ZZ-SO-{uuid.uuid4().hex[:6]}"
        pa = self.model(self.a)
        self.spec(pa, no)
        self.assertEqual([registry.spec_no_taken(self.su, self.brand, no, o) for o in (None, self.a, self.b)], [None, no, None])
        self.assertEqual([M._clash(self.su, self.brand, no, o, specs=True) for o in (None, self.a, self.b)], [None, no, None])
        series = self.q("SELECT model_no FROM device_model WHERE id = %s", pa)[0]
        self.assertEqual([M._clash(self.su, self.brand, series, o, specs=False) for o in (None, self.a, self.b)], [None, series, None])
        v = lambda: {"suffix": "Y", "model_no": no}   # noqa: E731
        for owner, clash in ((None, False), (self.b, False), (self.a, True)):
            m = {"id": self.model(owner), "brand_id": self.brand}
            self.assertEqual(bool(M._check_spec(self.su, m, v())), clash, owner)
            if clash:
                with self.assertRaises(ApiError):
                    M._ident_clash(self.su, m["id"], self.brand, no, False)
            else:
                M._ident_clash(self.su, m["id"], self.brand, no, False)

    def test_brand_change_checks_own_numbers_only(self):
        other = self.q("INSERT INTO device_brand (code, name) VALUES (%s, %s) RETURNING id", *[f"zzso{uuid.uuid4().hex[:8]}"] * 2)[0]
        mine = self.model(self.a)
        no, series = f"ZZ-SO-{uuid.uuid4().hex[:6]}", f"ZZ-SO-{uuid.uuid4().hex[:6]}"
        self.spec(mine, no, "X")
        self.spec(mine, series, "Y")

        def rival(owner):   # 新品牌下：一条规格和 no 同号，一个系列和 series 同号
            ids = [self.q("INSERT INTO device_model (category_code, brand_id, model_no, owner_agent_id, visibility) VALUES ('power_meter', %s, %s, %s, %s) RETURNING id",
                          other, n, owner, "private" if owner else "public")[0] for n in (f"ZZ-SO-{uuid.uuid4().hex[:8]}", series)]
            self.spec(ids[0], no)
            return ids
        rival(self.b)
        rival(None)
        M._ident_clash(self.su, mine, other, "ZZ-SO-FREE", True)   # 别家、平台的同号不拦
        ids = rival(self.a)
        for drop in (None, ids[0]):                                # 规格同号、系列同号各拦一次
            if drop:
                self.q("DELETE FROM model_spec WHERE model_id = %s RETURNING id", drop)
            with self.assertRaises(ApiError):
                M._ident_clash(self.su, mine, other, "ZZ-SO-FREE", True)
        self.assertEqual([M._same_no(self.su, other, series.lower(), o) for o in (None, self.a, self.b)], [series] * 3)
        self.q("DELETE FROM device_model WHERE id = %s RETURNING id", ids[1])
        self.assertEqual(M._same_no(self.su, other, series.lower(), self.a), series.lower())   # 只有别家有：不报别家的写法
        M._ident_clash(self.su, mine, other, "ZZ-SO-FREE", True)

    def test_placeholder_model_ignores_private_spec(self):
        no = f"ZZ-SO-{uuid.uuid4().hex[:6]}"
        self.spec(self.model(self.a), no)
        mid, _ = registry._draft_model(self.su, self.brand, "power_meter", no)   # 平台建占位型号：不因为别家的私有规格改名
        self.assertEqual(self.q("SELECT model_no, owner_agent_id FROM device_model WHERE id = %s", mid), (no, None))
