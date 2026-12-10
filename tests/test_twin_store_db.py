"""孪生图版本表（迁移 99zn）+ 读路径（组态孪生图 PR-3）的库测试。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_twin_store_db

没设 TEST_DB_DSN 时跳过（CI 的 python-tests 有临时库，CI 里跳过会报错）。
- TwinStoreDbTest：在共用测试库上（initdb 顺序已跑过 99zn）。自己建两个站（借演示站 st-demo-01 的租户和组织节点）：
  本站 3 台空压机 + 计量 c1 的电表；别站 1 台空压机。接口函数走 newco_api 账号的连接池（同时验证授权够用）。
  版本行不可变，清理时用 session_replication_role = replica 绕过触发器（只在测试里）。
- TwinMigrationFlowDbTest：REVIEW.md 12.3 第 2 条的「migrate.sh 正迁 → psql 反向 SQL → 核对 → 再正迁」，在测试自建自删的
  临时库里跑（station / users 用最小桩表，库里只放 99zn 一个迁移文件）。要 psql（CI 有）。
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "deploy" / "db" / "init" / "99zn-twin-layout.sql"
ROLLBACK = ROOT / "deploy" / "db" / "rollback" / "99zn-twin-layout.sql"
SEED = "st-demo-01"
FIVE = ("st-demo-01", "st-demo-02", "st-demo-03", "st-lab-01", "st-chiller-01")
ST_A, ST_B = "tst-twin-p3a", "tst-twin-p3b"
OV = "newco.twin.overlay/1"

SNAPSHOT = (
    "SELECT c.relname, c.relkind, coalesce(c.relacl::text, '') FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = 'public' AND c.relname LIKE 'twin_layout%%' AND c.relname NOT LIKE '%%backup%%' ORDER BY 1",
    "SELECT table_name, column_name, data_type, is_nullable, coalesce(column_default, '') FROM information_schema.columns "
    "WHERE table_schema = 'public' AND table_name IN ('twin_layout', 'twin_layout_version') ORDER BY 1, 2",
    "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint "
    "WHERE conrelid::regclass::text IN ('twin_layout', 'twin_layout_version') ORDER BY 1, 2",
    "SELECT tgrelid::regclass::text, tgname, pg_get_triggerdef(oid) FROM pg_trigger WHERE NOT tgisinternal AND tgname LIKE 'twin_layout%%'",
    "SELECT proname, prosrc FROM pg_proc WHERE proname LIKE 'twin_layout%%'",
    "SELECT attrelid::regclass::text, attname, attacl::text FROM pg_attribute "
    "WHERE attrelid::regclass::text IN ('twin_layout', 'twin_layout_version') AND attacl IS NOT NULL ORDER BY 1, 2",
)
DRAFT_COLS = ("published_id", "draft", "draft_mode", "draft_base_id", "draft_rev", "draft_by", "draft_at")


def snapshot(conn):
    return [conn.execute(q).fetchall() for q in SNAPSHOT]


def _missing_table(conn, *a):
    """表不存在（回滚后 / 还没迁移）：在 api 给的同一条连接上真执行一句会失败的 SQL，之后设备、测点查询照常走这条连接。"""
    conn.execute("SELECT v.id FROM twin_layout_zz_missing v")


def _no_privilege(conn, *a):
    """权限不足：连接池是 SET ROLE newco_api，它读不了 pg_authid。"""
    conn.execute("SELECT rolpassword FROM pg_authid LIMIT 1")


FAILING_READS = (_missing_table, _no_privilege)


class MigrationFileTest(unittest.TestCase):
    """不连库：迁移文件排在最后、有 lock_timeout、compose 挂载、不给 newco_agent；反向 SQL 在 init 之外、先备份、末尾删台账行。"""
    def test_rollback_file_shape(self):
        sql = ROLLBACK.read_text(encoding="utf-8")
        body = [x for x in sql.splitlines() if x and not x.startswith("--")]
        self.assertEqual(body[-2:], ["DELETE FROM schema_migrations WHERE filename = '99zn-twin-layout.sql';", "COMMIT;"])
        self.assertLess(sql.index("backup_99zn AS SELECT * FROM twin_layout_version"), sql.index("DROP TABLE IF EXISTS twin_layout_version"))
        self.assertEqual(list(MIGRATION.parent.glob("*rollback*")), [])
        # 合并时排在最后（在 99zm 之后）；之后合入的迁移（如 99zp）排在它后面是正常的，所以不再断言「永远是最后一个」
        names = sorted(p.name for p in MIGRATION.parent.glob("[4-9]*.sql"))
        self.assertEqual(names[names.index(MIGRATION.name) - 1], "99zm-energy-config-write.sql")
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn(f"./deploy/db/init/{MIGRATION.name}:/docker-entrypoint-initdb.d/{MIGRATION.name}:ro", compose)
        self.assertRegex(MIGRATION.read_text(encoding="utf-8"), re.compile(r"^SET LOCAL lock_timeout = '5s';$", re.M))
        self.assertNotIn("newco_agent", re.sub(r"--.*", "", MIGRATION.read_text(encoding="utf-8")))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class TwinStoreDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool

        from newco import api
        from psycopg.types.json import Jsonb
        cls.psycopg, cls.api, cls.Jsonb = psycopg, api, Jsonb
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.addClassCleanup(cls._finish)
        cls.clean()
        cls.tenant, ou = cls.su.execute("SELECT tenant_id, org_unit_id FROM station WHERE code = %s", (SEED,)).fetchone()
        cls.st = {}
        for code, devs in ((ST_A, ("c1", "c2", "c3")), (ST_B, ("b1",))):
            sid = cls.su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name) VALUES (%s, %s, %s, %s) RETURNING id",
                                 (cls.tenant, ou, code, "测试站·" + code)).fetchone()[0]
            cls.st[code] = {"id": sid, "code": code, "name": "测试站·" + code, "tenant_id": cls.tenant}
            for d in devs:
                cls.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, device_type, rated) "
                               "VALUES (%s, %s, %s, %s, 'compressor', 'compressor', '{\"rated_kw\": 11}')",
                               (cls.tenant, sid, f"{code}-{d}", f"{d} 号机"))
        a = cls.st[ST_A]["id"]
        c1 = cls.su.execute("SELECT id FROM device WHERE code = %s", (f"{ST_A}-c1",)).fetchone()[0]
        m1 = cls.su.execute("INSERT INTO device (tenant_id, station_id, code, name, kind, device_type, measures_device_id) "
                            "VALUES (%s, %s, %s, '电表', 'meter', 'power_meter', %s) RETURNING id", (cls.tenant, a, f"{ST_A}-m1", c1)).fetchone()[0]
        cls.su.execute("INSERT INTO point (tenant_id, device_id, key, status, expected_interval_s) VALUES (%s, %s, 'p_total', 'active', 5)",
                       (cls.tenant, m1))

    @classmethod
    def clean(cls):
        codes = [ST_A, ST_B]
        st = "(SELECT id FROM station WHERE code = ANY(%s))"
        cls.wipe()
        cls.su.execute(f"DELETE FROM point WHERE device_id IN (SELECT id FROM device WHERE station_id IN {st})", (codes,))
        cls.su.execute(f"UPDATE device SET measures_device_id = NULL WHERE station_id IN {st}", (codes,))
        cls.su.execute(f"DELETE FROM device WHERE station_id IN {st}", (codes,))
        cls.su.execute("DELETE FROM station WHERE code = ANY(%s)", (codes,))

    @classmethod
    def wipe(cls):
        """两个测试站的版本和发布行（每个用例前后都清）。版本行不可变：只在测试里用 session_replication_role 绕过触发器。"""
        st = "(SELECT id FROM station WHERE code = ANY(%s))"
        with cls.su.transaction():
            cls.su.execute("SET LOCAL session_replication_role = replica")
            cls.su.execute(f"DELETE FROM twin_layout WHERE station_id IN {st}", ([ST_A, ST_B],))
            cls.su.execute(f"DELETE FROM twin_layout_version WHERE station_id IN {st}", ([ST_A, ST_B],))

    @classmethod
    def _finish(cls):
        try:
            cls.clean()
        finally:
            cls.api.pool = cls._orig_pool
            cls.pool.close()
            cls.su.close()

    def setUp(self):
        self.wipe()
        self.fresh()
        self.addCleanup(self.fresh)
        self.addCleanup(self.wipe)

    def fresh(self):
        with self.api._cache_lock:
            self.api._cache.clear()

    def layout(self, code, auto=None):
        env = {k: v for k, v in os.environ.items() if k != "TWIN_AUTO"} | ({"TWIN_AUTO": auto} if auto else {})
        self.fresh()
        with mock.patch.dict(os.environ, env, clear=True):
            return self.api._twin_layout(self.st[code] if code in self.st else self.station(code))

    def station(self, code):
        sid, name, tenant = self.su.execute("SELECT id, name, tenant_id FROM station WHERE code = %s", (code,)).fetchone()
        return {"id": sid, "code": code, "name": name, "tenant_id": tenant}

    def publish(self, code, mode, content, seq=1):
        """按 PR-4 发布的写法，用 newco_api 账号写一个版本并置为发布（同时验证 INSERT / UPDATE 授权够用）。"""
        st = self.st[code]
        with self.pool.connection() as c:
            vid = c.execute("INSERT INTO twin_layout_version (tenant_id, station_id, seq, mode, content) VALUES (%s, %s, %s, %s, %s) "
                            "RETURNING id", (st["tenant_id"], st["id"], seq, mode, self.Jsonb(content))).fetchone()[0]
            c.execute("INSERT INTO twin_layout (station_id, tenant_id, published_id) VALUES (%s, %s, %s) "
                      "ON CONFLICT (station_id) DO UPDATE SET published_id = excluded.published_id", (st["id"], st["tenant_id"], vid))
        return vid

    def unpublish(self, code):
        with self.pool.connection() as c:
            c.execute("UPDATE twin_layout SET published_id = NULL WHERE station_id = %s", (self.st[code]["id"],))

    # ---- 迁移 ----
    def test_migration_twice_same(self):
        sql = MIGRATION.read_text(encoding="utf-8")
        self.su.execute(sql)
        before = snapshot(self.su)
        self.su.execute(sql)
        self.assertEqual(snapshot(self.su), before)
        self.assertEqual([r[0] for r in before[0]], ["twin_layout", "twin_layout_pkey", "twin_layout_version", "twin_layout_version_id_seq",
                                                     "twin_layout_version_pkey", "twin_layout_version_station_id_id_key",
                                                     "twin_layout_version_station_id_seq_key"])

    def test_grants_only_api(self):
        priv = lambda role, tbl, p: self.su.execute("SELECT has_table_privilege(%s, %s, %s)", (role, tbl, p)).fetchone()[0]   # noqa: E731
        want = {"twin_layout_version": {"SELECT": True, "INSERT": True, "UPDATE": False, "DELETE": False, "TRUNCATE": False},
                "twin_layout": {"SELECT": True, "INSERT": True, "UPDATE": False, "DELETE": False, "TRUNCATE": False}}   # UPDATE 只按列
        for tbl, ps in want.items():
            self.assertEqual({p: priv("newco_api", tbl, p) for p in ps}, ps, tbl)
        cols = [r[0] for r in self.su.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'twin_layout'")]
        upd = {c: self.su.execute("SELECT has_column_privilege('newco_api', 'twin_layout', %s, 'UPDATE')", (c,)).fetchone()[0] for c in cols}
        self.assertEqual({c for c, ok in upd.items() if ok}, set(DRAFT_COLS))   # 改不了 station_id / tenant_id
        roles = [r[0] for r in self.su.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('newco_agent', 'newco_ingest', 'newco_configd')")]
        self.assertIn("newco_ingest", roles)
        for role in roles:   # AI 巡检账号、ingest、下发账号都读不到
            for tbl in want:
                self.assertFalse(priv(role, tbl, "SELECT"), (role, tbl))

    def test_versions_immutable(self):
        vid = self.publish(ST_B, "full", {"version": 1, "devices": [], "links": []})
        for sql in ("UPDATE twin_layout_version SET note = 'x' WHERE id = %s", "DELETE FROM twin_layout_version WHERE id = %s"):
            with self.assertRaises(self.psycopg.errors.CheckViolation):   # 超级用户也被触发器拒
                self.su.execute(sql, (vid,))
            with self.pool.connection() as c, self.assertRaises(self.psycopg.errors.InsufficientPrivilege):   # api 账号压根没有权限
                c.execute(sql, (vid,))
        self.assertEqual(self.su.execute("SELECT note FROM twin_layout_version WHERE id = %s", (vid,)).fetchone()[0], "")

    def test_constraints(self):
        st = self.st[ST_A]
        ins = "INSERT INTO twin_layout_version (tenant_id, station_id, seq, mode, content) VALUES (%s, %s, %s, %s, %s::jsonb)"
        bad = (((st["tenant_id"], st["id"], 0, "full", "{}"), "CheckViolation"),          # seq ≥ 1
               ((st["tenant_id"], st["id"], 1, "draft", "{}"), "CheckViolation"),         # mode
               ((st["tenant_id"], st["id"], 1, "full", "[]"), "CheckViolation"),          # 不是对象
               (("zz-other-tenant", st["id"], 1, "full", "{}"), "ForeignKeyViolation"),   # 租户和站不是一对
               ((st["tenant_id"], st["id"], 1, "full", '{"x": "' + "y" * 600000 + '"}'), "CheckViolation"))   # 512 KB
        for args, err in bad:
            with self.assertRaises(getattr(self.psycopg.errors, err)):
                self.su.execute(ins, args)
        self.publish(ST_A, "full", {"version": 1, "devices": [], "links": []})
        with self.assertRaises(self.psycopg.errors.UniqueViolation):   # 同站 seq 唯一
            self.publish(ST_A, "full", {"version": 1, "devices": [], "links": []})
        with self.assertRaises(self.psycopg.errors.CheckViolation):    # 有草稿就要有 draft_mode
            self.su.execute("UPDATE twin_layout SET draft = '{}' WHERE station_id = %s", (st["id"],))

    # ---- 读路径 ----
    def test_empty_tables_five_stations_unchanged(self):
        """读版本表失败（表不存在 / 权限不足，后续设备、测点查询在同一连接上照常）时同样逐字段相同。
        表里没有这 5 个站的行：布局和「没有数据库这一步」（合并前的读取顺序：文件 → 逐项核对 → 编译 → resolve）逐字段相同，
        来源仍是仓库文件、节点和文件里一样，没有命中「整份拷错 → 退回自动图」。测试库的种子只补了部分测点，个别站会有
        point_gone 提示（合并前也一样），这里不断言提示为空。合并前代码上算出的冻结基线见 test_twin_reconcile。"""
        import json
        from newco import twin
        n = self.su.execute("SELECT count(*) FROM twin_layout t JOIN station s ON s.id = t.station_id WHERE s.code = ANY(%s)",
                            (list(FIVE),)).fetchone()[0]
        self.assertEqual(n, 0)
        cfg = ROOT / "config" / "twin"
        for code in FIVE:
            raw = json.loads((cfg / f"{code}.json").read_text(encoding="utf-8"))
            ids = [n["id"] for n in raw.get("assets") or raw.get("devices")]
            for auto in (None, "1"):
                got = self.layout(code, auto)
                with mock.patch.object(self.api.twin_store, "published", return_value=None):
                    want = self.layout(code, auto)
                self.assertEqual(got, want, (code, auto))
                self.assertNotIn("generated", got, code)                         # 仍是文件来源
                self.assertNotIn("已改用自动布局", got["layout_warning"] or "", code)
                self.assertEqual([d["id"] for d in got["devices"]], ids, code)   # 没有节点被摘（设备都在本站）
                self.assertEqual(got, self.pre_pr3(code, auto, twin), (code, auto))
                for bad in FAILING_READS:   # Codex 第 1 轮必须修 1：读版本表失败（在同一个真连接上真失败）→ 逐字段同不读
                    with mock.patch.object(self.api.twin_store, "published", side_effect=bad), self.assertLogs("twin", "WARNING") as logs:
                        self.assertEqual(self.layout(code, auto), want, (code, auto, bad.__name__))
                    self.assertTrue(any("读已发布版本失败" in x for x in logs.output), logs.output)


    def pre_pr3(self, code, auto, twin):
        """3af4205（PR-3 之前）_twin_layout 的读取顺序，按同样的库数据重算（不含数据库版本、不含整份退回）。"""
        st = self.station(code)
        with self.pool.connection() as c:
            every = [{"code": r[0], "name": r[1], "kind": r[2], "model": r[3], "rated": r[4] or {}, "measures": r[5], "retired": r[6]}
                     for r in c.execute("SELECT d.code, d.name, d.kind, d.model, d.rated, m.code, d.status = 'retired' FROM device d "
                                        "LEFT JOIN device m ON m.id = d.measures_device_id WHERE d.station_id = %s ORDER BY d.id",
                                        (st["id"],)).fetchall()]
            eps = {f"{r[0]}:{r[1]}": (r[2], r[3]) for r in c.execute(
                "SELECT d.code, p.key, p.status, d.status = 'retired' FROM point p JOIN device d ON d.id = p.device_id WHERE d.station_id = %s",
                (st["id"],)).fetchall()}
        devs = [d for d in every if not d["retired"]]
        pstat = {k: v[0] for k, v in eps.items() if not v[1]}
        found = []

        def fix(doc):
            doc, iss = twin.reconcile(doc, every, eps)
            found.extend(iss)
            return doc
        lay = twin.resolve_layout(twin.load_layout(code, st["tenant_id"], fix=fix), devs, pstat)
        warning = (f"手写布局有 {len(found)} 项与本站对不上（设备 / 测点不在本站、管道缺一端或引用了图上没有的设备），已逐项摘除，其余照常显示"
                   if found else None)
        sim = self.api.station_simulated(code)
        lay.update(station_id=st["id"], station_code=code, station_name=st["name"], layout_warning=warning, simulated=sim,
                   data_source="simulated" if sim else "field",
                   legend={"measured": "实测：有测点的读数", "estimated": "估算：由实测推算（无流量计）",
                           "illustrative": "示意：由状态推断的动画 / 通断，不是测量"})
        return lay

    def test_overlay_published(self):
        """overlay 版本发布 → 布局反映隐藏 / 改名 / 坐标 / 解除绑定；撤回（published_id 置空）→ 回到原来的布局。"""
        before = self.layout(ST_A)
        c1, c2, c3 = (f"{ST_A}-{x}" for x in ("c1", "c2", "c3"))
        self.publish(ST_A, "overlay", {"schema": OV, "assets": {"hide": [c3], "patch": {c1: {"name": "1# 螺杆机", "tag": "C-01"}}},
                                       "bindings": {c1: {"energy": None}},
                                       "views": {"2d": {"nodes": {c1: [500, 300]}}}})
        for auto in (None, "1"):
            lay = self.layout(ST_A, auto)
            dv = {d["id"]: d for d in lay["devices"]}
            self.assertNotIn(c3, dv)
            self.assertEqual((dv[c1]["name"], dv[c1]["tag"]), ("1# 螺杆机", "C-01"))
            self.assertEqual(dv[c1]["points"]["p_kw"]["point"], f"{ST_A}-m1:p_total")
            self.assertEqual(lay["view2d"]["nodes"][c1], [500, 300])
            self.assertIn(c2, lay["view2d"]["nodes"])
            self.assertIsNone(lay["layout_warning"])
        self.unpublish(ST_A)
        self.assertEqual(self.layout(ST_A), before)

    def test_full_published(self):
        doc = {"version": 1, "devices": [{"id": "only", "type": "compressor", "device": f"{ST_A}-c2", "name": "整份文档"}], "links": []}
        self.publish(ST_A, "full", doc)
        try:
            lay = self.layout(ST_A)
            self.assertEqual([(d["id"], d["name"], d["device"]) for d in lay["devices"]], [("only", "整份文档", f"{ST_A}-c2")])
            self.assertIsNone(lay["layout_warning"])
        finally:
            self.unpublish(ST_A)

    def test_other_station_version_never_applies(self):
        """别站发布的版本不会套到本站：本站布局不变；库里也挂不上别站的版本（复合外键）。"""
        before = self.layout(ST_A)
        vid = self.publish(ST_B, "full", {"version": 1, "devices": [{"id": "secret", "type": "compressor", "name": "别站的图"}], "links": []})
        self.assertEqual(self.layout(ST_A), before)
        self.assertEqual([d["id"] for d in self.layout(ST_B)["devices"]], ["secret"])
        with self.pool.connection() as c, self.assertRaises(self.psycopg.errors.ForeignKeyViolation):
            c.execute("INSERT INTO twin_layout (station_id, tenant_id, published_id) VALUES (%s, %s, %s) "
                      "ON CONFLICT (station_id) DO UPDATE SET published_id = excluded.published_id",
                      (self.st[ST_A]["id"], self.tenant, vid))
        self.assertEqual(self.layout(ST_A), before)

    def test_published_foreign_refs_removed(self):
        """整份文档里引用别站设备的节点同样逐项摘掉，名称不出现在布局里。"""
        doc = {"version": 1, "devices": [{"id": "mine", "type": "compressor", "device": f"{ST_A}-c1"},
                                         {"id": "theirs", "type": "compressor", "device": f"{ST_B}-b1", "name": "别站·整份里的名称"}],
               "links": [["mine", "theirs"]]}
        self.publish(ST_A, "full", doc)
        try:
            with self.assertLogs("twin", "WARNING"):
                lay = self.layout(ST_A)
            self.assertEqual([d["id"] for d in lay["devices"]], ["mine"])
            self.assertNotIn("别站", repr(lay))
        finally:
            self.unpublish(ST_A)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class TwinMigrationFlowDbTest(unittest.TestCase):
    """REVIEW.md 12.3 第 2 条：migrate.sh 正迁 → psql 执行反向 SQL → 核对库结构和台账行回到迁移前 → migrate.sh 再正迁。"""
    STUBS = ("CREATE TABLE station (id bigserial PRIMARY KEY, tenant_id text NOT NULL, UNIQUE (tenant_id, id));"
             "CREATE TABLE users (id bigserial PRIMARY KEY);")

    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg.conninfo import conninfo_to_dict, make_conninfo
        if not shutil.which("psql"):
            if os.environ.get("CI"):
                raise RuntimeError("CI 里有 TEST_DB_DSN 但找不到 psql，迁移流程测试跑不了")
            raise unittest.SkipTest("psql 不可用（应用镜像内），跳过迁移流程测试")
        cls.psycopg = psycopg
        cls.name = f"newco_twinmig_{os.getpid()}"
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.su.execute(f"DROP DATABASE IF EXISTS {cls.name}")
        cls.su.execute(f"CREATE DATABASE {cls.name}")
        cls.db = psycopg.connect(make_conninfo(DSN, dbname=cls.name), autocommit=True)
        cls.db.execute(cls.STUBS)
        info = conninfo_to_dict(make_conninfo(DSN, dbname=cls.name))
        env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
        for key, var in (("host", "PGHOST"), ("port", "PGPORT"), ("user", "PGUSER"), ("password", "PGPASSWORD"), ("dbname", "PGDATABASE")):
            if info.get(key):
                env[var] = str(info[key])
        cls.env = {**env, "MIGRATE_PSQL": "psql -X", "MIGRATE_RETRY_DELAYS": "1"}
        cls.tmp = Path(tempfile.mkdtemp(prefix="twinmig-"))
        (cls.tmp / "scripts").mkdir()
        shutil.copy(ROOT / "scripts" / "migrate.sh", cls.tmp / "scripts" / "migrate.sh")
        (cls.tmp / "deploy" / "db" / "init").mkdir(parents=True)
        shutil.copy(MIGRATION, cls.tmp / "deploy" / "db" / "init" / MIGRATION.name)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        cls.su.execute(f"DROP DATABASE IF EXISTS {cls.name} WITH (FORCE)")
        cls.su.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_sh(self, *args, stdin=None):
        r = subprocess.run(list(args), env=self.env, capture_output=True, text=True, errors="replace", timeout=120,
                           stdin=stdin if stdin is not None else subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def ledger(self):
        return self.db.execute("SELECT filename, run_count FROM schema_migrations ORDER BY 1").fetchall()

    def test_forward_rollback_forward(self):
        empty = snapshot(self.db)
        self.assertEqual(empty, [[]] * len(SNAPSHOT))
        out1 = self.run_sh("sh", str(self.tmp / "scripts" / "migrate.sh"))
        self.assertIn("migrate: deploy/db/init/99zn-twin-layout.sql", out1)
        first = snapshot(self.db)
        self.assertEqual(self.ledger(), [("99zn-twin-layout.sql", 1)])
        self.assertEqual(len(first[2]), 19, first[2])   # 约束：2 主键 + 2 唯一 + 7 外键 + 8 CHECK
        acl = {r[0]: sorted(x.split("/")[0] for x in r[2].strip("{}").split(",") if x.startswith("newco_")) for r in first[0]}
        self.assertEqual({k: v for k, v in acl.items() if v}, {"twin_layout": ["newco_api=ar"], "twin_layout_version": ["newco_api=ar"],
                                                              "twin_layout_version_id_seq": ["newco_api=U"]})   # 只给 api，不给 DELETE
        self.assertEqual([(r[1], r[2].strip("{}").split("/")[0]) for r in first[5]], sorted((c, "newco_api=w") for c in DRAFT_COLS))   # UPDATE 按列
        # 有已发布的版本时回滚：先备份再删，回退后的旧代码读不到表、按没有处理
        self.db.execute("INSERT INTO station (tenant_id) VALUES ('t')")
        self.db.execute("INSERT INTO twin_layout_version (tenant_id, station_id, seq, mode, content) VALUES ('t', 1, 1, 'full', '{}')")
        self.db.execute("INSERT INTO twin_layout (station_id, tenant_id, published_id) VALUES (1, 't', 1)")
        with open(ROLLBACK, encoding="utf-8") as f:
            self.run_sh("psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", stdin=f)
        self.assertEqual(snapshot(self.db), empty)                     # 两张表、序列、触发器、函数都没了
        self.assertEqual(self.ledger(), [])                            # 台账行删了
        self.assertEqual(self.db.execute("SELECT count(*) FROM twin_layout_version_backup_99zn").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT published_id FROM twin_layout_backup_99zn").fetchone()[0], 1)
        from newco import twin_store
        with self.assertRaises(self.psycopg.errors.UndefinedTable):    # api 那边按 psycopg.Error 捕获、当没有（test_twin_store）
            twin_store.published(self.db, 1, "t")
        out2 = self.run_sh("sh", str(self.tmp / "scripts" / "migrate.sh"))
        self.assertIn("migrate: deploy/db/init/99zn-twin-layout.sql", out2)
        self.assertEqual(snapshot(self.db), first)                     # 再正迁：结构和第一次一样
        self.assertEqual(self.ledger(), [("99zn-twin-layout.sql", 1)])
        out3 = self.run_sh("sh", str(self.tmp / "scripts" / "migrate.sh"))
        self.assertIn("跳过", out3)
        # 正向文件直接连跑两遍（migrate.sh 级联重跑时就是这样）：结构不变、不报错
        for _ in range(2):
            with open(MIGRATION, encoding="utf-8") as f:
                self.run_sh("psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", stdin=f)
        self.assertEqual(snapshot(self.db), first)
        # 上次回滚的备份表还在时再回滚：整个事务中止，不覆盖备份、不删表、不删台账行
        with open(ROLLBACK, encoding="utf-8") as f:
            r = subprocess.run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1"], env=self.env, stdin=f, capture_output=True, text=True,
                               errors="replace", timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("already exists", r.stderr)
        self.assertEqual(snapshot(self.db), first)
        self.assertEqual(self.ledger(), [("99zn-twin-layout.sql", 1)])


if __name__ == "__main__":
    unittest.main()
