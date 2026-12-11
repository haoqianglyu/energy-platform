"""P2-28a 迁移 99zv-profile-import：文件形状、库账号授权（newco_api / newco_agent 各自能改哪些列）、model_profile 新三列
（现有版本 manual，已发布版本上可以直接改、content_hash 不变）、连跑两遍 / 反向 SQL / 再正迁、迁移前已有的点表逐行不变。库用例要 TEST_DB_DSN，没设时跳过。
"""
import os
import re
import unittest
import uuid
from pathlib import Path

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
FWD = ROOT / "deploy/db/init/99zv-profile-import.sql"
RB = ROOT / "deploy/db/rollback/99zv-profile-import.sql"


def strip_tx(sql: str) -> str:
    return re.sub(r"^\s*(BEGIN|COMMIT);\s*$", "", sql, flags=re.M)


class ProfileImportMigrationFileTest(unittest.TestCase):
    def test_migration_files(self):
        fwd, rb = FWD.read_text(encoding="utf-8"), RB.read_text(encoding="utf-8")
        for sql in (fwd, rb):
            self.assertRegex(sql, r"(?s)\nBEGIN;\nSET LOCAL lock_timeout = '5s';\n.*\nCOMMIT;\n$")
        self.assertGreater(FWD.name, "99zu-category-forms.sql")   # 排在合并前最后一个之后（字节序，同 migrate.sh 的 LC_ALL=C）
        self.assertLess(rb.index("CREATE TABLE profile_import_file_backup_99zv"), rb.index("DROP TABLE IF EXISTS profile_import_file"))
        self.assertTrue(rb.rstrip().endswith("DELETE FROM schema_migrations WHERE filename = '99zv-profile-import.sql';\nCOMMIT;"))
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn(f"./{FWD.relative_to(ROOT)}:/docker-entrypoint-initdb.d/{FWD.name}:ro", compose)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ProfileImportMigrationDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool
        cls.psycopg = psycopg
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls.q = staticmethod(lambda sql, *a: cls.su.execute(sql, a).fetchone())
        bid = cls.q("SELECT id FROM device_brand WHERE code = 'generic'")[0]
        cls.mid = cls.q("INSERT INTO device_model (category_code, brand_id, model_no) VALUES ('power_meter', %s, %s) RETURNING id",
                        bid, f"ZZ-IMPM-{uuid.uuid4().hex[:8]}")[0]
        cls.vid = cls.q("INSERT INTO model_variant (model_id) VALUES (%s) RETURNING id", cls.mid)[0]

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM profile_import WHERE model_id = %s", (cls.mid,))
        cls.pool.close()
        cls.su.close()

    def task(self) -> int:
        """用 newco_api 插一行任务和文件（同时验证 api 的按列插入授权够用）。"""
        with self.pool.connection() as c:
            pid = c.execute("INSERT INTO profile_import (model_id, variant_id, filename, mime, size, sha256) "
                            "VALUES (%s, %s, '点表.csv', 'text/csv', 13, repeat('a', 64)) RETURNING id", (self.mid, self.vid)).fetchone()[0]
            c.execute("INSERT INTO profile_import_file (import_id, content) VALUES (%s, %s)", (pid, b"key,addr\nu,0\n"))
        self.assertEqual(self.q("SELECT status, agent_id FROM profile_import WHERE id = %s", pid), ("uploaded", None))
        return pid

    def test_grants_and_profile_columns(self):
        pid = self.task()
        agent = self.psycopg.connect(DSN, autocommit=True)
        self.addCleanup(agent.close)
        agent.execute("SET ROLE newco_agent")
        self.assertEqual(agent.execute("SELECT length(content) FROM profile_import_file WHERE import_id = %s", (pid,)).fetchone(), (13,))
        agent.execute("UPDATE profile_import SET status = 'running', extracted = '[]', cost_cny = 0.1 WHERE id = %s", (pid,))
        with self.pool.connection() as api_c:
            for c, sql in ((api_c, "UPDATE profile_import SET extracted = '[]' WHERE id = %s"), (api_c, "DELETE FROM profile_import WHERE id = %s"),
                           (api_c, "UPDATE profile_import SET cost_cny = 0 WHERE id = %s"), (api_c, "DELETE FROM profile_import_file WHERE import_id = %s"),
                           (api_c, "UPDATE profile_import_file SET content = 'x' WHERE import_id = %s"),
                           (api_c, "SELECT content FROM profile_import_file WHERE import_id = %s"),   # 详情不带原件，api 不读文件
                           (agent, "UPDATE profile_import SET filename = 'x' WHERE id = %s"), (agent, "DELETE FROM profile_import WHERE id = %s"),
                           (agent, "UPDATE profile_import_file SET content = 'x' WHERE import_id = %s"),
                           (agent, "INSERT INTO profile_import_file SELECT id + 1000000, 'x' FROM profile_import WHERE id = %s")):
                with self.subTest(sql=sql), self.assertRaises(self.psycopg.errors.InsufficientPrivilege):
                    c.execute(sql, (pid,))
            # model_profile 新三列：现有版本都是 manual；已发布版本上可以直接改（触发器不拦），content_hash 不变
            self.assertEqual(self.q("SELECT count(*) FROM model_profile WHERE source <> 'manual'")[0], 0)
            with api_c.transaction(force_rollback=True):
                prof = api_c.execute("INSERT INTO model_profile (model_id, variant_id, version, transport, content, status, published_at) "
                                     "VALUES (%s, %s, 1, 'modbus', '{\"points\": []}', 'published', now()) RETURNING id, content_hash, source",
                                     (self.mid, self.vid)).fetchone()
                self.assertEqual(prof[2], "manual")
                api_c.execute("UPDATE model_profile SET source = 'ai_import', import_id = %s, verified_at = now() WHERE id = %s", (pid, prof[0]))
                self.assertEqual(api_c.execute("SELECT content_hash, source FROM model_profile WHERE id = %s", (prof[0],)).fetchone(),
                                 (prof[1], "ai_import"))

    def test_migration_rerun_rollback_and_reapply(self):
        pid = self.task()
        cols = ("SELECT string_agg(table_name || '.' || column_name || ':' || data_type || ':' || coalesce(column_default, ''), ',' "
                "ORDER BY table_name, column_name) FROM information_schema.columns WHERE table_name IN ('profile_import', 'profile_import_file', 'model_profile')")
        grants = ("SELECT string_agg(g, ',' ORDER BY g) FROM (SELECT grantee || ':' || privilege_type || ':' || table_name || '.' || column_name g "
                  "FROM information_schema.column_privileges WHERE table_name LIKE 'profile_import%%' AND grantee LIKE 'newco%%') s")
        fwd, rb = strip_tx(FWD.read_text(encoding="utf-8")), strip_tx(RB.read_text(encoding="utf-8"))
        with self.su.transaction(force_rollback=True):
            before = (self.q(cols), self.q(grants))
            self.su.execute(fwd)
            self.su.execute(fwd)
            self.assertEqual((self.q(cols), self.q(grants)), before)
            self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL)")
            self.su.execute("INSERT INTO schema_migrations (filename, sha256) VALUES ('99zv-profile-import.sql', 'x') ON CONFLICT DO NOTHING")
            self.su.execute(rb)
            self.assertEqual(self.q("SELECT to_regclass('profile_import'), to_regclass('profile_import_file'), "
                                    "(SELECT count(*) FROM information_schema.columns WHERE table_name = 'model_profile' "
                                    "AND column_name IN ('source', 'import_id', 'verified_at')), "
                                    "(SELECT count(*) FROM schema_migrations WHERE filename = '99zv-profile-import.sql')"), (None, None, 0, 0))
            self.assertEqual(self.q("SELECT b.filename, f.content FROM profile_import_backup_99zv b "
                                    "JOIN profile_import_file_backup_99zv f ON f.import_id = b.id WHERE b.id = %s", pid), ("点表.csv", b"key,addr\nu,0\n"))
            self.su.execute(fwd)
            self.assertEqual((self.q(cols), self.q(grants)), before)
            self.assertEqual(self.q("SELECT count(*) FROM model_profile WHERE source IS DISTINCT FROM 'manual'")[0], 0)
            with self.assertRaises(self.psycopg.errors.DuplicateTable), self.su.transaction():   # 旧备份表还在：整个中止
                self.su.execute(rb)

    def test_existing_profiles_unchanged_by_forward(self):
        """隔离事务里用反向 SQL 退回迁移前结构，按旧结构建草稿和已发布版本，再正迁：原有列和 content_hash 逐行不变、
        新三列是默认值（manual / 空 / 空），表没重写（filenode 不变）。"""
        fwd, rb = strip_tx(FWD.read_text(encoding="utf-8")), strip_tx(RB.read_text(encoding="utf-8"))
        snap = "SELECT jsonb_agg(to_jsonb(p) - 'source' - 'import_id' - 'verified_at' ORDER BY id) FROM model_profile p"
        with self.su.transaction(force_rollback=True):
            self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL)")
            self.su.execute(rb)
            self.assertIsNone(self.q("SELECT to_regclass('profile_import')")[0])
            for v, st in ((1, "published"), (2, "draft")):
                self.su.execute("INSERT INTO model_profile (model_id, variant_id, version, transport, content, status, published_at) "
                                "VALUES (%s, %s, %s, 'modbus', %s, %s, CASE WHEN %s = 'published' THEN now() END)",
                                (self.mid, self.vid, v, '{"points": [{"key": "u", "addr": %d}]}' % v, st, st))
            before, node = self.q(snap)[0], self.q("SELECT pg_relation_filenode('model_profile')")[0]
            self.assertTrue({"published", "draft"} <= {r["status"] for r in before})
            self.assertTrue(all(r["content_hash"] for r in before))
            self.su.execute(fwd)
            self.assertEqual(self.q(snap)[0], before)
            self.assertEqual(self.q("SELECT pg_relation_filenode('model_profile')")[0], node)
            self.assertEqual(self.q("SELECT count(*), count(*) FILTER (WHERE source = 'manual' AND import_id IS NULL AND verified_at IS NULL) "
                                    "FROM model_profile"), (len(before), len(before)))
