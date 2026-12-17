"""P2-01a 型号规格（迁移 99zr）：建表、约束、回填、授权、反向 SQL。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_model_spec_db

不连库的用例直接跑；库用例要 TEST_DB_DSN（CI 的 python-tests 有临时库），没设时跳过。库用例全部在 force_rollback 的事务里跑
（跑完整体回滚，不在共用测试库里留规格、型号或改动迁移状态）：
- 回填：先执行反向 SQL 回到迁移前，按部署顺序 import-models + backfill-assets 造出现有型号 / 设备 / 台账，再正迁。
- 反向：迁移后的结构快照去掉 99zr 的对象 = 反向后的快照；再正迁 = 迁移后的快照。
"""
import contextlib
import os
import re
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "deploy" / "db" / "init" / "99zr-model-spec.sql"
ROLLBACK = ROOT / "deploy" / "db" / "rollback" / "99zr-model-spec.sql"
TABLES = ("device", "device_asset", "device_model", "model_variant", "model_spec")
NEW_CONSTRAINTS = {"device_spec_fk", "device_spec_model_chk", "device_asset_spec_fk"}
OWNER = "99zzb-model-spec-owner.sql"   # 规格带归属（P2-06b）依赖 model_spec：反向先撤它，正迁时像 migrate.sh 那样跟着重跑
RATED = "99zzl-device-spec-rated.sql"   # 给 device 加 spec_rated，触发器挂在 spec_id 上：要先撤
NEW_TRIGGERS = {"device_spec_follow", "device_asset_spec_follow", "device_model_owner_sync", "device_spec_rated"}


@contextlib.contextmanager
def pre_01b():
    """本文件里模拟「迁移前」的用例先执行反向 SQL（没有 model_spec 表），再走 import-models / backfill-assets / 接口。那时配的是
    P2-01a 之前的代码，还没有 P2-01b 加的这几步读写 model_spec 的地方，这里把它们换成空操作：
    建默认规格（registry.ensure_default_specs）、查规格型号重复（registry.spec_no_taken）、原位更换换型号时清规格抄来的 rated
    （api_admin_devcfg._drop_spec_rated）。"""
    with mock.patch("newco.registry.ensure_default_specs", return_value=0), \
         mock.patch("newco.registry.spec_no_taken", return_value=None), \
         mock.patch("newco.api_admin_devcfg._drop_spec_rated"):
        yield


def _strip_tx(sql: str) -> str:
    """去掉整文件的 BEGIN / COMMIT，放进测试自己的事务里跑。"""
    return re.sub(r"^\s*(BEGIN|COMMIT);\s*$", "", sql, flags=re.M)


def snapshot(conn) -> dict:
    """迁移涉及的几张表的结构和授权（不含 *_backup_99zr）。"""
    t = list(TABLES)
    q = lambda sql: sorted(conn.execute(sql, (t,)).fetchall())   # noqa: E731
    return {
        "columns": q("SELECT table_name, column_name, data_type, is_nullable, coalesce(column_default, '') FROM information_schema.columns "
                     "WHERE table_schema = 'public' AND table_name = ANY(%s)"),
        "constraints": q("SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint "
                         "WHERE conrelid::regclass::text = ANY(%s)"),
        "indexes": q("SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' AND tablename = ANY(%s)"),
        "triggers": q("SELECT tgrelid::regclass::text, tgname, pg_get_triggerdef(oid), tgenabled::text FROM pg_trigger "
                      "WHERE NOT tgisinternal AND tgrelid::regclass::text = ANY(%s)"),
        "table_privs": q("SELECT table_name, grantee, privilege_type FROM information_schema.table_privileges "
                         "WHERE table_name = ANY(%s) AND grantee LIKE 'newco%%'"),
        "column_privs": q("SELECT table_name, column_name, grantee, privilege_type FROM information_schema.column_privileges "
                          "WHERE table_name = ANY(%s) AND grantee LIKE 'newco%%'"),
        "objects": q("SELECT coalesce(to_regclass('model_spec_id_seq')::text, ''), coalesce(to_regprocedure('spec_follow_model()')::text, ''), "
                     "coalesce(to_regprocedure('model_spec_brand()')::text, '') WHERE cardinality(%s::text[]) > 0"),
    }


def without_99zr(snap: dict) -> dict:
    """迁移后的快照去掉 99zr 加的东西 = 迁移前应有的样子。"""
    return {
        "columns": [r for r in snap["columns"] if r[0] != "model_spec" and r[1] not in ("spec_id", "spec_rated")],
        "constraints": [r for r in snap["constraints"] if r[0] != "model_spec" and r[1] not in NEW_CONSTRAINTS],
        "indexes": [r for r in snap["indexes"] if r[0] != "model_spec" and r[1] != "device_model_id_brand_key"],
        "triggers": [r for r in snap["triggers"] if r[0] != "model_spec" and r[1] not in NEW_TRIGGERS],
        "table_privs": [r for r in snap["table_privs"] if r[0] != "model_spec"],
        "column_privs": [r for r in snap["column_privs"] if r[0] != "model_spec" and r[1] not in ("spec_id", "spec_rated")
                         and r[:4] != ("device", "rated", "newco_api", "UPDATE")],
        "objects": [("", "", "")],
    }


class MigrationFileTest(unittest.TestCase):
    """不连库：文件位置、锁、compose 挂载、授权范围、反向 SQL 的形状。"""
    def test_files(self):
        sql = MIGRATION.read_text(encoding="utf-8")
        body = sql[sql.index("\nBEGIN;"):]
        self.assertRegex(body, re.compile(r"^SET LOCAL lock_timeout = '5s';$", re.M))
        self.assertLess(body.index("lock_timeout"), body.index("LOCK TABLE"))
        self.assertNotIn("newco_agent", body)
        self.assertNotRegex(body, r"GRANT[^;]*DELETE")
        self.assertNotRegex(body, r"UPDATE device SET[^;]*rated")              # 不改现有 device.rated
        names = sorted(p.name for p in MIGRATION.parent.glob("[4-9]*.sql"))
        self.assertGreater(MIGRATION.name, "99zp-agent-brand.sql")
        self.assertIn(MIGRATION.name, names)
        self.assertEqual(list(MIGRATION.parent.glob("*rollback*")), [])
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn(f"./deploy/db/init/{MIGRATION.name}:/docker-entrypoint-initdb.d/{MIGRATION.name}:ro", compose)
        rb = ROLLBACK.read_text(encoding="utf-8")
        lines = [x for x in rb.splitlines() if x and not x.startswith("--")]
        self.assertEqual(lines[-2:], ["DELETE FROM schema_migrations WHERE filename = '99zr-model-spec.sql';", "COMMIT;"])
        self.assertIn("SET LOCAL lock_timeout = '5s';", lines)
        self.assertLess(rb.index("model_spec_backup_99zr AS SELECT"), rb.index("DROP TABLE IF EXISTS model_spec"))
        self.assertLess(rb.index("device_spec_backup_99zr AS SELECT"), rb.index("ALTER TABLE device DROP COLUMN"))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ModelSpecDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)

    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def all(self, sql, *a):
        return self.su.execute(sql, a).fetchall()

    def forward(self):
        for f in (MIGRATION, MIGRATION.with_name(OWNER), MIGRATION.with_name(RATED)):
            self.su.execute(_strip_tx(f.read_text(encoding="utf-8")))

    def rollback(self):
        self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL, "
                        "applied_at timestamptz NOT NULL DEFAULT now(), run_count integer NOT NULL DEFAULT 1)")
        self.su.execute("INSERT INTO schema_migrations (filename, sha256) VALUES ('99zr-model-spec.sql', 'x') ON CONFLICT DO NOTHING")
        for f in (ROLLBACK.with_name(RATED), ROLLBACK.with_name(OWNER), ROLLBACK):
            self.su.execute(_strip_tx(f.read_text(encoding="utf-8")))

    def station(self):
        tenant, ou, agent = self.q("SELECT tenant_id, org_unit_id, agent_id FROM station WHERE code = 'st-demo-01'")
        sid = self.q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, 'zz-spec-st', 'zz 规格', %s) "
                     "RETURNING id", tenant, ou, agent)[0]
        return tenant, sid

    def model(self, model_no, brand="generic", rated="{}", category="pump"):
        return self.q("INSERT INTO device_model (category_code, brand_id, model_no, rated) "
                      "SELECT %s, id, %s, %s FROM device_brand WHERE code = %s RETURNING id", category, model_no, rated, brand)[0]

    def spec(self, model_id, suffix, model_no, **kw):
        cols = {"model_id": model_id, "suffix": suffix, "model_no": model_no, **kw}
        return self.q(f"INSERT INTO model_spec ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) RETURNING id", *cols.values())[0]

    def default_spec(self, model_id):
        r = self.q("SELECT id FROM model_spec WHERE model_id = %s AND suffix = ''", model_id)
        return r and r[0]

    # ---------- 回填 ----------
    def test_backfill_from_pre_migration_state(self):
        """迁移前（反向 SQL 之后）按部署顺序 import-models + backfill-assets 造出现有数据，再正迁：每个型号恰好一条默认规格
        （后缀空、model_no / rated / 品牌同型号、用法空、启用）；有型号的设备（含已移出的）、全部台账（含已报废的）指向本型号的默认规格；
        device.rated、已报废台账的 updated_at 不变；台账守卫恢复启用。再跑一遍结果相同。"""
        from newco import registry
        with self.su.transaction(force_rollback=True):
            self.rollback()
            with pre_01b():   # 迁移前的库配的是迁移前的代码：那时 import-models / backfill-assets 还不建默认规格
                registry.import_models(self.su, registry.load_templates())
                registry.backfill_assets(self.su)
            tenant, sid = self.station()
            m = self.model("ZZ-SPEC-1", rated='{"rated_kw": 37, "fad_m3min": 6.2}')
            m_bare = self.model("ZZ-SPEC-BARE")                                   # 没有设备的型号也建默认规格
            d = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, model_id, rated, status) "
                       "VALUES (%s, %s, 'zz-p1', 'zz 泵', 'other', %s, '{\"rated_kw\": 30}', 'retired') RETURNING id", tenant, sid, m)[0]
            free = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind) VALUES (%s, %s, 'zz-free', 'zz 无型号', 'other') "
                          "RETURNING id", tenant, sid)[0]
            scr = self.q("INSERT INTO device_asset (model_id, sn) VALUES (%s, 'zz-spec-sn') RETURNING id", m)[0]
            self.su.execute("UPDATE device_asset SET status = 'scrapped' WHERE id = %s", (scr,))
            self.su.execute("ALTER TABLE device_asset DISABLE TRIGGER device_asset_guard")   # 守卫会把 updated_at 改成 now()（同一事务里不变）
            self.su.execute("UPDATE device_asset SET updated_at = '2026-01-01' WHERE id = %s", (scr,))
            self.su.execute("ALTER TABLE device_asset ENABLE TRIGGER device_asset_guard")
            rated0 = self.all("SELECT id, rated FROM device ORDER BY id")
            n_models = self.q("SELECT count(*) FROM device_model")[0]
            self.assertGreater(n_models, 5)
            self.assertGreater(self.q("SELECT count(*) FROM device_asset")[0], 10)

            self.forward()
            self.assertEqual(self.q("SELECT count(*) FROM model_spec")[0], n_models)
            self.assertEqual(self.all("SELECT m.id FROM device_model m LEFT JOIN model_spec s ON s.model_id = m.id AND s.suffix = '' "
                                      "AND s.model_no = m.model_no AND s.rated = m.rated AND s.brand_id = m.brand_id AND s.variant_id IS NULL "
                                      "AND s.status = 'active' WHERE s.id IS NULL"), [])
            self.assertEqual(self.q("SELECT rated FROM model_spec WHERE model_id = %s", m)[0], {"rated_kw": 37, "fad_m3min": 6.2})
            self.assertIsNotNone(self.default_spec(m_bare))
            self.assertEqual(self.all("SELECT d.id FROM device d LEFT JOIN model_spec s ON s.model_id = d.model_id AND s.suffix = '' "
                                      "WHERE d.spec_id IS DISTINCT FROM s.id"), [])
            self.assertEqual(self.all("SELECT a.id FROM device_asset a LEFT JOIN model_spec s ON s.model_id = a.model_id AND s.suffix = '' "
                                      "WHERE a.spec_id IS DISTINCT FROM s.id"), [])
            self.assertEqual(self.q("SELECT spec_id FROM device WHERE id = %s", d)[0], self.default_spec(m))
            self.assertIsNone(self.q("SELECT spec_id FROM device WHERE id = %s", free)[0])
            self.assertEqual(self.q("SELECT spec_id, status, updated_at::date::text FROM device_asset WHERE id = %s", scr),
                             (self.default_spec(m), "scrapped", "2026-01-01"))
            self.assertEqual(self.all("SELECT id, rated FROM device ORDER BY id"), rated0)
            self.assertEqual(self.q("SELECT tgenabled::text FROM pg_trigger WHERE tgname = 'device_asset_guard'")[0], "O")

            state = lambda: (self.all("SELECT * FROM model_spec ORDER BY id"),   # noqa: E731
                             self.all("SELECT id, spec_id, rated FROM device ORDER BY id"),
                             self.all("SELECT id, spec_id, updated_at FROM device_asset ORDER BY id"))
            before = state()
            self.forward()
            self.assertEqual(state(), before)

    def test_new_model_after_migration_gets_spec_on_rerun(self):
        """迁移之后新建的型号没有规格（P2-01b 在应用层补）；本文件重跑时补上，已有规格的型号不再加。"""
        with self.su.transaction(force_rollback=True):
            m = self.model("ZZ-SPEC-LATE")
            self.assertIsNone(self.default_spec(m))
            m2 = self.model("ZZ-SPEC-HAS")
            self.spec(m2, "100", "ZZ-SPEC-HAS100")
            self.forward()
            self.assertIsNotNone(self.default_spec(m))
            self.assertEqual(self.all("SELECT suffix FROM model_spec WHERE model_id = %s", m2), [("100",)])

    # ---------- 约束 ----------
    def test_spec_constraints(self):
        """后缀归一后同系列唯一、非空后缀归一后不能为空；非默认规格的完整型号同品牌唯一（归一）、跨品牌可重；用法要属于同一系列；
        brand_id 由触发器从型号抄（给错也纠正），型号改品牌时跟着改。"""
        E = self.psycopg.errors
        with self.su.transaction(force_rollback=True):
            a, b = self.model("ZZ-MD"), self.model("ZZ-ME")
            c = self.model("ZZ-MD", brand="chint")
            va = self.q("INSERT INTO model_variant (model_id, code) VALUES (%s, 'zz') RETURNING id", a)[0]
            vb = self.q("INSERT INTO model_variant (model_id, code) VALUES (%s, 'zz') RETURNING id", b)[0]
            gen = self.q("SELECT id FROM device_brand WHERE code = 'generic'")[0]
            chint = self.q("SELECT id FROM device_brand WHERE code = 'chint'")[0]
            s0 = self.spec(a, "", "ZZ-MD")
            s1 = self.spec(a, "a-100", "ZZ-MD-A100", variant_id=va, brand_id=chint)
            self.assertEqual(self.q("SELECT brand_id FROM model_spec WHERE id = %s", s1)[0], gen)
            self.spec(c, "a100", "ZZ-MD-A100")                                   # 别的品牌：同号可以
            bad = [
                (E.UniqueViolation, (a, "A_100", "ZZ-MD-A100X")),                 # 后缀归一后重复
                (E.UniqueViolation, (a, "", "ZZ-MD-2")),                          # 第二条默认规格
                (E.CheckViolation, (a, "-", "ZZ-MD-3")),                          # 非空后缀归一后为空
                (E.CheckViolation, (a, " 200", "ZZ-MD-4")),                       # 没去首尾空白
                (E.UniqueViolation, (b, "x", "zz md a100")),                      # 同品牌另一系列，完整型号归一后重复
                (E.ForeignKeyViolation, (a, "300", "ZZ-MD300", {"variant_id": vb})),   # 别的系列的用法
                (E.NotNullViolation, (999999999, "1", "ZZ-NOPE")),                # 型号不存在（抄不到品牌）
                (E.CheckViolation, (a, "400", "ZZ-MD400", {"status": "draft"})),
            ]
            for err, args in bad:
                with self.subTest(args=args), self.assertRaises(err), self.su.transaction():
                    self.spec(*args[:3], **(args[3] if len(args) > 3 else {}))
            self.spec(b, "1", "ZZ-ME1")
            self.su.execute("UPDATE device_model SET brand_id = %s WHERE id = %s", (chint, b))
            self.assertEqual(self.all("SELECT brand_id FROM model_spec WHERE model_id = %s", b), [(chint,)])
            self.assertEqual(self.q("SELECT count(*) FROM model_spec WHERE id IN (%s, %s)", s0, s1)[0], 2)

    def test_device_spec_follows_model(self):
        """设备 / 台账的规格必须属于自己的型号；新插入没给规格 → 本型号的默认规格；换型号没换规格 → 新型号的默认规格（没有就置空）；
        换型号同时给了规格 → 用给的；设备没有型号就不能有规格。现有接口不认识 spec_id，靠这个不报错、不留错规格。"""
        E = self.psycopg.errors
        with self.su.transaction(force_rollback=True):
            tenant, sid = self.station()
            a, b, none = self.model("ZZ-FA"), self.model("ZZ-FB"), self.model("ZZ-FN")
            sa, sb = self.spec(a, "", "ZZ-FA"), self.spec(b, "", "ZZ-FB")
            sb2 = self.spec(b, "2", "ZZ-FB2")
            dev = lambda code, **kw: self.q(   # noqa: E731
                f"INSERT INTO device (tenant_id, station_id, code, name, kind{''.join(', ' + k for k in kw)}) "
                f"VALUES (%s, %s, %s, 'zz', 'other'{', %s' * len(kw)}) RETURNING id, spec_id", tenant, sid, code, *kw.values())
            d, s = dev("zz-f1", model_id=a)
            self.assertEqual(s, sa)
            self.assertEqual(dev("zz-f2", model_id=b, spec_id=sb2)[1], sb2)
            self.assertIsNone(dev("zz-f3", model_id=none)[1])
            self.assertIsNone(dev("zz-f4")[1])
            spec_of = lambda: self.q("SELECT spec_id FROM device WHERE id = %s", d)[0]   # noqa: E731
            self.su.execute("UPDATE device SET model_id = %s WHERE id = %s", (b, d))      # 更换设备的写法（api_admin_devcfg）
            self.assertEqual(spec_of(), sb)
            self.su.execute("UPDATE device SET model_id = %s, spec_id = %s WHERE id = %s", (a, sa, d))
            self.assertEqual(spec_of(), sa)
            self.su.execute("UPDATE device SET model_id = %s WHERE id = %s", (none, d))
            self.assertIsNone(spec_of())
            self.su.execute("UPDATE device SET name = 'zz 改名' WHERE id = %s", (d,))
            for err, sql, args in [
                (E.ForeignKeyViolation, "UPDATE device SET spec_id = %s WHERE id = %s", (sa, d)),              # 别的型号的规格
                (E.ForeignKeyViolation, "UPDATE device SET model_id = %s, spec_id = %s WHERE id = %s", (a, sb, d)),
                (E.CheckViolation, "UPDATE device SET model_id = NULL, spec_id = %s WHERE id = %s", (sa, d)),
            ]:
                with self.subTest(sql=sql, args=args), self.assertRaises(err), self.su.transaction():
                    self.su.execute(sql, args)
            aid, aspec = self.q("INSERT INTO device_asset (model_id, sn) VALUES (%s, 'zz-f-sn') RETURNING id, spec_id", a)
            self.assertEqual(aspec, sa)
            self.su.execute("UPDATE device_asset SET model_id = %s WHERE id = %s", (b, aid))
            self.assertEqual(self.q("SELECT spec_id FROM device_asset WHERE id = %s", aid)[0], sb)
            with self.assertRaises(E.ForeignKeyViolation), self.su.transaction():
                self.su.execute("UPDATE device_asset SET spec_id = %s WHERE id = %s", (sa, aid))

    # ---------- 授权 ----------
    def test_grants(self):
        """newco_api：model_spec 查 / 增 / 改、不能删；device 能改 spec_id 和 rated；配入时插设备（触发器读规格）够用。
        newco_ingest、newco_agent 对 model_spec 没有任何权限。"""
        E = self.psycopg.errors
        priv = lambda role, p: self.q("SELECT has_table_privilege(%s, 'model_spec', %s)", role, p)[0]   # noqa: E731
        self.assertEqual([priv("newco_api", p) for p in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")], [True, True, False, False, False])
        cols = [r[0] for r in self.all("SELECT column_name FROM information_schema.column_privileges WHERE table_name = 'model_spec' "
                                       "AND grantee = 'newco_api' AND privilege_type = 'UPDATE' ORDER BY 1")]
        self.assertEqual(cols, ["model_no", "rated", "sort", "status", "suffix", "updated_at", "variant_id"])   # 改不了所属型号 / 品牌
        roles = [r[0] for r in self.all("SELECT rolname FROM pg_roles WHERE rolname IN ('newco_ingest', 'newco_agent')")]
        self.assertIn("newco_ingest", roles)
        for role in roles:
            self.assertFalse(any(priv(role, p) for p in ("SELECT", "INSERT", "UPDATE", "DELETE")), role)
        with self.su.transaction(force_rollback=True):
            tenant, sid = self.station()
            m = self.model("ZZ-GR")
            self.su.execute("SET LOCAL ROLE newco_api")
            s0 = self.spec(m, "", "ZZ-GR")
            s1 = self.spec(m, "9", "ZZ-GR9", rated='{"rated_kw": 9}')
            self.su.execute("UPDATE model_spec SET sort = 1, status = 'retired' WHERE id = %s", (s1,))
            d, s = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, model_id) VALUES (%s, %s, 'zz-gr', 'zz', 'other', %s) "
                          "RETURNING id, spec_id", tenant, sid, m)
            self.assertEqual(s, s0)
            self.su.execute("UPDATE device SET spec_id = %s, rated = '{\"rated_kw\": 9}' WHERE id = %s", (s1, d))
            for sql in ("DELETE FROM model_spec WHERE id = %s", "UPDATE model_spec SET model_id = model_id WHERE id = %s"):
                with self.subTest(sql=sql), self.assertRaises(E.InsufficientPrivilege), self.su.transaction():
                    self.su.execute(sql, (s1,))

    # ---------- 反向 ----------
    def test_rollback_then_forward_again(self):
        """反向 SQL：先备份规格和设备 / 台账的 spec_id 到 *_backup_99zr，再删表、列、触发器、函数、索引，撤回 UPDATE (rated)，删台账行；
        结构 = 迁移后的去掉 99zr 的对象。再正迁结构回到迁移后，再反向又回到第一次反向后的样子（正迁 + 反向不留别的改动）。device.rated 不动。"""
        with self.su.transaction(force_rollback=True):
            tenant, sid = self.station()
            m = self.model("ZZ-RB")
            s = self.spec(m, "", "ZZ-RB")
            d = self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, model_id, rated) "
                       "VALUES (%s, %s, 'zz-rb', 'zz', 'other', %s, '{\"rated_kw\": 5}') RETURNING id", tenant, sid, m)[0]
            migrated = snapshot(self.su)
            self.assertIn(("device", "rated", "newco_api", "UPDATE"), migrated["column_privs"])
            self.assertIn(("device", "spec_id", "newco_api", "UPDATE"), migrated["column_privs"])
            self.rollback()
            self.assertEqual(snapshot(self.su), without_99zr(migrated))
            self.assertNotIn(("device", "rated", "newco_api", "UPDATE"), snapshot(self.su)["column_privs"])   # 同 main：99u 没给
            self.assertIsNone(self.q("SELECT to_regclass('model_spec')")[0])
            self.assertIsNone(self.q("SELECT 1 FROM schema_migrations WHERE filename = '99zr-model-spec.sql'"))
            self.assertEqual(self.q("SELECT model_no FROM model_spec_backup_99zr WHERE id = %s", s)[0], "ZZ-RB")
            self.assertEqual(self.q("SELECT spec_id FROM device_spec_backup_99zr WHERE device_id = %s", d)[0], s)
            self.assertEqual(self.q("SELECT rated FROM device WHERE id = %s", d)[0], {"rated_kw": 5})
            pre = snapshot(self.su)
            self.su.execute("DROP TABLE model_spec_backup_99zr, device_spec_backup_99zr, device_asset_spec_backup_99zr")
            self.forward()
            self.assertEqual(snapshot(self.su), migrated)
            self.rollback()
            self.assertEqual(snapshot(self.su), pre)


class _OnePool:
    """把接口的连接池换成测试事务里的同一条连接（SET ROLE newco_api），接口的写在 savepoint 里，测完随外层事务一起回滚。"""
    def __init__(self, conn):
        self.conn, self.depth = conn, 0

    @contextmanager
    def connection(self, timeout=None):
        if not self.depth:
            self.conn.execute("SET ROLE newco_api")
        self.depth += 1
        try:
            yield self.conn
        finally:
            self.depth -= 1
            if not self.depth:
                self.conn.execute("RESET ROLE")


ID_KEY = re.compile(r"(^id$|_id$)")
GEN_CODE = re.compile(r"^(kd-[a-z]{2,3}-[0-9a-z]{6}|gw-[0-9a-z]{6})$", re.I)   # 平台生成的资产编码 / 网关编号
TS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d")


def normalize(obj, ids: dict):
    """只把两次运行一定不同的值换成占位符（按首次出现的顺序、按字段名分开编号）：
    - 键名是 id / *_id 的整数（库里的自增 id）；
    - 平台生成的资产编码、网关编号（KD-XX-xxxxxx、gw-xxxxxx，不论在哪个键下）；
    - 时间戳。
    其余一律原值比较：夹具写死的设备编码、序列号、类别 / 品牌编码、名称等都不归一。"""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if (ID_KEY.search(k) and isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, str) and GEN_CODE.match(v)):
                out[k] = ids.setdefault((k, str(v).lower()), f"<{len(ids)}>")
            else:
                out[k] = normalize(v, ids)
        return out
    if isinstance(obj, list):
        return [normalize(x, ids) for x in obj]
    if isinstance(obj, str) and TS.match(obj):
        return "<ts>"
    return obj


class NormalizeTest(unittest.TestCase):
    def test_fixed_values_compared_raw(self):
        """固定业务值原值比：值变了要能比出来；生成的 id / 编号仍按出现顺序归一。"""
        for before, after in [({"code": "zz-p1", "sn": "ZZAPI-SPARE"}, {"code": "wrong", "sn": "WRONG"}),
                              ({"code": "zz-p1"}, {"code": "zz-p2"}),
                              ({"category": {"code": "pump"}}, {"category": {"code": "wrong"}}),
                              ({"brand": {"code": "generic", "id": 3}}, {"brand": {"code": "chint", "id": 3}}),
                              ({"category_code": "pump"}, {"category_code": "meter"}),
                              ({"name": "zz 泵"}, {"name": "zz 阀"})]:
            with self.subTest(before=before):
                self.assertNotEqual(normalize(before, {}), normalize(after, {}))
        self.assertEqual(normalize({"id": 7, "code": "gw-abc123", "asset_code": "KD-GW-ABC123", "sn": "KD-PU-7Q3K9D",
                                    "updated_at": "2026-12-11T01:02:03+00:00"}, {}),
                         normalize({"id": 9, "code": "gw-xyz789", "asset_code": "KD-GW-XYZ789", "sn": "KD-PU-8M2Q4T",
                                    "updated_at": "2026-12-11T05:06:07+00:00"}, {}))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class OldApiUnchangedDbTest(unittest.TestCase):
    """迁移前后旧接口的状态码和响应逐字段相同（本 PR 没有开关，对应规划 2.1「关时响应与合并前相同」）。
    同一组夹具（导入型号、两个同类型号、一个站、一台已分配的备件）分别在「反向 SQL 之后」（= 迁移前）和「正迁之后」各跑一遍：
    型号列表 / 详情、登记网关、配入一台设备、项目设备配置列表、原位更换（换成另一型号）、设备台账列表、设备列表。
    动态值（id、资产编码、网关编号、时间戳）由 normalize 按出现顺序换成占位符；新触发器 / 外键改了状态码、报错或响应字段就会红。
    迁移后那一遍还核对库里设备 / 台账的 spec_id 跟着型号走。整个过程在 force_rollback 事务里，接口走同一条连接（newco_api）。"""

    @classmethod
    def setUpClass(cls):
        import psycopg

        from newco import api, auth
        cls.api, cls.auth = api, auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)
        env = mock.patch.dict(os.environ, {"PROJECT_DEVICE_CONFIG": "1", "CONFIG_PUSH": "1"})
        env.start()
        cls.addClassCleanup(env.stop)

    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def scenario(self, migrated: bool):
        from fastapi.testclient import TestClient

        from newco import registry
        out, su, q = [], self.su, self.q
        with su.transaction(force_rollback=True):
            if not migrated:
                ModelSpecDbTest.rollback(self)
            registry.import_models(su, registry.load_templates())
            tok = self.auth.new_token()
            su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                       "FROM users WHERE login = 'platform-admin'", (self.auth.token_hash(tok),))
            tenant, ou = q("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'")
            agent = q("SELECT s.agent_id FROM user_scopes s JOIN users u ON u.id = s.user_id "
                      "WHERE u.login = 'agent_demo' AND s.role = 'agent_admin' LIMIT 1")[0]
            sid = q("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, 'zz-api-st', 'zz 旧接口', %s) "
                    "RETURNING id", tenant, ou, agent)[0]
            mk = lambda no: q("INSERT INTO device_model (category_code, brand_id, model_no, name, rated, status) "   # noqa: E731
                              "SELECT 'pump', id, %s, %s, '{\"rated_kw\": 11}', 'active' FROM device_brand WHERE code = 'generic' "
                              "RETURNING id", no, f"zz {no}")[0]
            m1, m2 = mk("ZZAPI-P1"), mk("ZZAPI-P2")
            spare = q("INSERT INTO device_asset (model_id, sn) VALUES (%s, 'ZZAPI-SPARE') RETURNING id", m2)[0]
            su.execute("UPDATE device_asset SET status = 'allocated', agent_id = %s WHERE id = %s", (agent, spare))
            if migrated:
                self.forward_backfill()
            pool = _OnePool(su)
            cl = TestClient(self.api.app)
            cl.cookies.set(self.auth.COOKIE, tok)
            with mock.patch.object(self.api, "pool", pool):
                def call(method, path, **kw):
                    r = cl.request(method, path, **kw)
                    tpl = re.sub(r"/\d+(?=/|$)", "/<id>", path)   # 路径里的 id 每次不同
                    out.append((method, tpl, r.status_code, r.json()))
                    return r.json()
                call("GET", "/api/admin/models", params={"q": "ZZAPI", "page_size": 100})
                call("GET", f"/api/admin/models/{m1}")
                call("POST", "/api/admin/gateways", json={"station_id": sid, "name": "zz 网关"})
                d = call("POST", f"/api/admin/projects/{sid}/config-devices", json={"code": "zz-p1", "name": "zz 泵", "model": {"model_id": m1}})
                call("GET", f"/api/admin/projects/{sid}/config-devices", params={"page_size": 100})
                call("POST", f"/api/admin/config-devices/{d['id']}/replace", json={"asset_id": spare, "reason": "zz"})
                call("GET", f"/api/admin/projects/{sid}/config-devices", params={"page_size": 100})
                for m in (m1, m2):
                    call("GET", "/api/admin/assets", params={"model_id": m, "page_size": 100})
                call("GET", "/api/admin/devices", params={"q": "zz-p1", "page_size": 100})
            if migrated:   # 库里：换型号后设备跟到新型号的默认规格；换下 / 换上的台账各是自己型号的默认规格
                spec = lambda m: q("SELECT id FROM model_spec WHERE model_id = %s AND suffix = ''", m)[0]   # noqa: E731
                self.assertEqual(q("SELECT model_id, spec_id FROM device WHERE id = %s", d["id"]), (m2, spec(m2)))
                self.assertEqual(q("SELECT spec_id FROM device_asset WHERE id = %s", spare)[0], spec(m2))
                self.assertEqual(q("SELECT count(*) FROM device_asset WHERE model_id IN (%s, %s) AND spec_id IS NULL", m1, m2)[0], 0)
        return out

    def forward_backfill(self):
        """正迁（共用库已在迁移后状态，这里重跑一遍给夹具型号补默认规格、台账指过去，相当于这些夹具在迁移前就有）。"""
        ModelSpecDbTest.forward(self)

    def spread_ids(self):
        """normalize 按（键名, 值）编号：两张表的自增 id 在某一遍里恰好相等，就会和另一遍编得不一样（前面的用例多建几行就会碰上）。
        各表的序列先挪到互不重叠的段。"""
        for i, t in enumerate(("device_model", "device", "device_asset", "gateway", "model_variant", "model_profile", "device_brand"), 1):
            self.su.execute("SELECT setval(s, greatest(nextval(s), %s)) FROM pg_get_serial_sequence(%s, 'id') s WHERE s IS NOT NULL", (i * 10**7, t))

    def test_old_api_responses_unchanged(self):
        self.spread_ids()
        with pre_01b():   # 迁移前那一遍整段（导入、登记网关、配入、更换……）都按 P2-01b 之前的代码走
            before = self.scenario(migrated=False)
        after = self.scenario(migrated=True)
        self.assertEqual([r[:3] for r in after], [r[:3] for r in before])
        self.assertEqual([r[2] for r in before], [200, 200, 201, 201, 200, 200, 200, 200, 200, 200])
        ib, ia = {}, {}
        for b, a in zip(before, after):
            with self.subTest(call=b[:2]):
                self.assertEqual(normalize(a[3], ia), normalize(b[3], ib))
        self.assertNotIn("spec", repr(after))


if __name__ == "__main__":
    unittest.main()
