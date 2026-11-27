"""scripts/migrate.sh 迁移台账（schema_migrations）的数据库测试。没设 TEST_DB_DSN 时跳过。
在临时目录里放一份 migrate.sh + 假迁移文件，连一个临时库（测试自建自删）真跑脚本：
空表全量跑并登记；再跑全部跳过；改一个文件只重跑那一个；拿锁超时自动重试（另一个连接持锁）；
重试用完 / 其他错误失败且不登记；98-llm 未启用时跳过且不登记。"""
import hashlib
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
DB = f"newco_migtest_{os.getpid()}"

FILES = {
    "40-a.sql": "CREATE TABLE IF NOT EXISTS mt_log (f text);\nCREATE TABLE IF NOT EXISTS mt_a (id int);\n"
                "INSERT INTO mt_log VALUES ('40');\n",
    "50-b.sql": "INSERT INTO mt_log VALUES ('50');\n",
    "98-llm.sql": "INSERT INTO mt_log VALUES ('98');\n",
    "99q-lock.sql": "BEGIN;\nSET LOCAL lock_timeout = '1s';\nALTER TABLE mt_a ADD COLUMN IF NOT EXISTS c int;\n"
                    "INSERT INTO mt_log VALUES ('99q');\nCOMMIT;\n",
}


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class MigrateLedgerDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg.conninfo import conninfo_to_dict, make_conninfo
        if not shutil.which("psql"):
            # CI（GitHub runner 有 psql）必须跑；服务器 scripts/test-db.sh 的应用镜像没装 psql，跳过
            if os.environ.get("CI"):
                raise RuntimeError("CI 里有 TEST_DB_DSN 但找不到 psql，migrate.sh 测试跑不了")
            raise unittest.SkipTest("psql 不可用（应用镜像内），跳过 migrate.sh 测试")
        cls.psycopg = psycopg
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.su.execute(f"DROP DATABASE IF EXISTS {DB}")
        cls.su.execute(f"CREATE DATABASE {DB}")
        cls.dsn = make_conninfo(DSN, dbname=DB)
        cls.db = psycopg.connect(cls.dsn, autocommit=True)
        # 连接参数经环境变量传给 psql，不出现在命令行
        info = conninfo_to_dict(cls.dsn)
        env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
        for key, var in (("host", "PGHOST"), ("port", "PGPORT"), ("user", "PGUSER"), ("password", "PGPASSWORD"),
                         ("dbname", "PGDATABASE")):
            if info.get(key):
                env[var] = str(info[key])
        env["MIGRATE_PSQL"] = "psql -X"
        env["MIGRATE_RETRY_DELAYS"] = "1 1 1 1"
        cls.env = env
        cls.tmp = Path(tempfile.mkdtemp(prefix="migtest-"))
        (cls.tmp / "scripts").mkdir()
        shutil.copy(ROOT / "scripts" / "migrate.sh", cls.tmp / "scripts" / "migrate.sh")
        cls.init = cls.tmp / "deploy" / "db" / "init"
        cls.init.mkdir(parents=True)
        for name, body in FILES.items():
            (cls.init / name).write_text(body)
        (cls.tmp / ".env").write_text("COMPOSE_PROFILES=sim,lab-sim\n")   # 不含 llm-relay：98-llm 跳过

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        cls.su.execute(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)")
        cls.su.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_migrate(self, env=None):
        return subprocess.run(["sh", str(self.tmp / "scripts" / "migrate.sh")], env={**self.env, **(env or {})},
                              capture_output=True, text=True, errors="replace", timeout=120, stdin=subprocess.DEVNULL)

    def ledger(self):
        return {r[0]: (r[1], r[2]) for r in self.db.execute("SELECT filename, sha256, run_count FROM schema_migrations")}

    def log(self):
        return sorted(r[0] for r in self.db.execute("SELECT f FROM mt_log"))

    def sha(self, name):
        return hashlib.sha256((self.init / name).read_bytes()).hexdigest()

    def append(self, name, text):
        with open(self.init / name, "a") as fh:
            fh.write(text)

    def hold_lock(self, seconds):
        """另一个连接拿 mt_a 的 ACCESS EXCLUSIVE 锁，seconds 秒后回滚释放（None = 调 release() 才放）。"""
        conn = self.psycopg.connect(self.dsn)
        conn.execute("LOCK TABLE mt_a IN ACCESS EXCLUSIVE MODE")
        done = threading.Event()

        def release():
            if not done.is_set():
                done.set()
                conn.rollback()
                conn.close()
        if seconds is not None:
            threading.Timer(seconds, release).start()
        return release

    def test_1_empty_ledger_runs_all_and_registers(self):
        r = self.run_migrate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.log(), ["40", "50", "99q"])
        led = self.ledger()
        self.assertEqual(set(led), {"40-a.sql", "50-b.sql", "99q-lock.sql"})   # 98-llm 跳过且不登记
        for name, (sha, cnt) in led.items():
            self.assertEqual(sha, self.sha(name))
            self.assertEqual(cnt, 1)
        self.assertIn("skip deploy/db/init/98-llm.sql", r.stdout)

    def test_2_rerun_skips_everything(self):
        r = self.run_migrate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.log(), ["40", "50", "99q"])
        self.assertEqual(r.stdout.count("已执行，内容未变"), 3)
        self.assertTrue(all(cnt == 1 for _, cnt in self.ledger().values()))
        self.assertNotIn("98-llm.sql", self.ledger())

    def test_3_changed_last_file_reruns_only_that_one(self):
        self.append("99q-lock.sql", "-- 原地改\n")
        r = self.run_migrate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("99q-lock.sql 内容有变", r.stdout)
        self.assertEqual(self.log(), ["40", "50", "99q", "99q"])
        led = self.ledger()
        self.assertEqual(led["99q-lock.sql"], (self.sha("99q-lock.sql"), 2))
        self.assertEqual((led["40-a.sql"][1], led["50-b.sql"][1]), (1, 1))

    def test_3b_changed_file_cascades_to_later_files(self):
        # 跨文件顺序依赖（99f 授权、99g 撤回）：改了 50，后面的 99q 也要按序重跑；前面的 40 不跑，98-llm 照样跳过
        self.append("50-b.sql", "-- 原地改\n")
        r = self.run_migrate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("50-b.sql 内容有变", r.stdout)
        self.assertIn("99q-lock.sql 内容未变，但前面的 50-b.sql 重跑了", r.stdout)
        self.assertEqual(self.log(), ["40", "50", "50", "99q", "99q", "99q"])
        led = self.ledger()
        self.assertEqual(led["50-b.sql"], (self.sha("50-b.sql"), 2))
        self.assertEqual(led["99q-lock.sql"][1], 3)
        self.assertEqual(led["40-a.sql"][1], 1)
        self.assertNotIn("98-llm.sql", led)

    def test_3c_cascade_failure_resumes_next_run(self):
        # 级联中途失败（99q 拿不到锁、重试用完）：50 已登记新哈希，99q 标 pending-rerun；下次部署仍续跑 99q
        self.append("50-b.sql", "-- 再改\n")
        n99 = self.log().count("99q")
        release = self.hold_lock(None)
        try:
            r = self.run_migrate({"MIGRATE_RETRY_DELAYS": "1"})
        finally:
            release()
        self.assertNotEqual(r.returncode, 0)
        led = self.ledger()
        self.assertEqual(led["50-b.sql"][0], self.sha("50-b.sql"))
        self.assertEqual(led["99q-lock.sql"][0], "pending-rerun")
        r = self.run_migrate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("99q-lock.sql 上次级联重跑没完成", r.stdout)
        self.assertIn("跳过 deploy/db/init/50-b.sql", r.stdout)
        self.assertEqual(self.log().count("99q"), n99 + 1)
        self.assertEqual(self.ledger()["99q-lock.sql"][0], self.sha("99q-lock.sql"))

    def test_4_lock_timeout_retries_then_succeeds(self):
        before = self.ledger()["99q-lock.sql"][1], self.log().count("99q")
        self.append("99q-lock.sql", "-- v2\n")
        release = self.hold_lock(None)
        p = subprocess.Popen(["sh", str(self.tmp / "scripts" / "migrate.sh")], env=self.env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")
        err = []

        def read_err():   # 看到第一次拿锁超时再放锁，不靠计时
            for line in p.stderr:
                err.append(line)
                if "拿锁超时" in line:
                    release()
        outbuf = []
        reader = threading.Thread(target=read_err)
        out_reader = threading.Thread(target=lambda: outbuf.append(p.stdout.read()))
        reader.start()
        out_reader.start()
        try:
            p.wait(timeout=60)
            out_reader.join(timeout=10)
            out = "".join(outbuf)
        finally:
            release()
            p.kill()
            reader.join(timeout=10)
            p.stdout.close()
            p.stderr.close()
        stderr = "".join(err)
        self.assertEqual(p.returncode, 0, out + stderr)
        self.assertIn("99q-lock.sql 拿锁超时", stderr)
        self.assertEqual(self.log().count("99q"), before[1] + 1)
        self.assertEqual(self.ledger()["99q-lock.sql"], (self.sha("99q-lock.sql"), before[0] + 1))

    def test_5_lock_retries_exhausted_fails_without_registering(self):
        before = self.ledger()["99q-lock.sql"]
        self.append("99q-lock.sql", "-- v3\n")
        release = self.hold_lock(None)
        try:
            r = self.run_migrate({"MIGRATE_RETRY_DELAYS": "1 1"})
        finally:
            release()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stderr.count("拿锁超时"), 2)
        self.assertIn("55P03", r.stderr)
        self.assertEqual(self.ledger()["99q-lock.sql"], before)

    def test_6_other_error_fails_immediately(self):
        # SQL 原文里带 55P03 / lock timeout 字样，实际错误是 42P01：不能当成拿锁超时重试
        (self.init / "60-bad.sql").write_text("SELECT '55P03 lock timeout' FROM mt_no_such_table;\n")
        try:
            r = self.run_migrate()
        finally:
            (self.init / "60-bad.sql").unlink()
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("拿锁超时", r.stderr)
        self.assertIn("60-bad.sql 失败", r.stderr)
        self.assertNotIn("60-bad.sql", self.ledger())
        # 失败前的文件照常跳过，之后的没跑到
        self.assertNotIn("99q-lock.sql 内容有变", r.stdout)

    def test_7_llm_enabled_runs_and_registers_98(self):
        (self.tmp / ".env").write_text("COMPOSE_PROFILES=sim,llm-relay\n")
        try:
            r = self.run_migrate()
        finally:
            (self.tmp / ".env").write_text("COMPOSE_PROFILES=sim,lab-sim\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("98", self.log())
        self.assertEqual(self.ledger()["98-llm.sql"], (self.sha("98-llm.sql"), 1))

    def test_8_byte_order_regardless_of_locale(self):
        """文件顺序按字节序（脚本里 LC_ALL=C）：99z- 在 99za 前；之后新加 99zb 不会把 99z- 当成「排在后面」级联重跑。
        en_US.UTF-8 会忽略标点（99za < 99z-x）；该 locale 排序与字节序相同时（没装 / macOS）CI 上报错、本地跳过。"""
        (self.init / "99z-x.sql").write_text("CREATE TABLE IF NOT EXISTS mt_ord (n serial, f text);\n"
                                            "INSERT INTO mt_ord (f) VALUES ('99z-');\n")
        (self.init / "99za-y.sql").write_text("CREATE TABLE IF NOT EXISTS mt_ord (n serial, f text);\n"
                                             "INSERT INTO mt_ord (f) VALUES ('99za');\n")
        loc = {"LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8", "LC_COLLATE": "en_US.UTF-8"}
        # 前提：这台机器的 en_US 排序确实忽略标点（与字节序不同），否则本用例测不到东西（Opus #52 建议 1）
        probe = subprocess.run(["sh", "-c", "expr 99z-x.sql \\> 99zb-z.sql"], env={**self.env, **loc},
                               capture_output=True, text=True).stdout.strip()
        if probe != "1":
            if os.environ.get("CI"):
                self.fail(f"CI 上 en_US.UTF-8 排序与字节序相同（expr 结果 {probe!r}），本用例测不到 locale 回归")
            self.skipTest("本机 en_US.UTF-8 排序与字节序相同（如 macOS），测不到 locale 回归")
        try:
            r = self.run_migrate(loc)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual([x[0] for x in self.db.execute("SELECT f FROM mt_ord ORDER BY n")], ["99z-", "99za"])
            (self.init / "99zb-z.sql").write_text("INSERT INTO mt_ord (f) VALUES ('99zb');\n")
            r = self.run_migrate(loc)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual([x[0] for x in self.db.execute("SELECT f FROM mt_ord ORDER BY n")], ["99z-", "99za", "99zb"])
            led = self.ledger()
            self.assertEqual((led["99z-x.sql"][1], led["99za-y.sql"][1], led["99zb-z.sql"][1]), (1, 1, 1))
            # 台账必须是真哈希：en_US 下 expr 会把 99z-x 误置 pending-rerun（当次不跑，下次部署才重跑，Opus #52 必修 1）
            for n in ("99z-x.sql", "99za-y.sql", "99zb-z.sql"):
                self.assertEqual(led[n][0], self.sha(n), n)
            r = self.run_migrate(loc)   # 什么都没改：全部跳过
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn("重跑", r.stdout)
        finally:
            for n in ("99z-x.sql", "99za-y.sql", "99zb-z.sql"):
                (self.init / n).unlink(missing_ok=True)
                self.db.execute("DELETE FROM schema_migrations WHERE filename = %s", (n,))
            self.db.execute("DROP TABLE IF EXISTS mt_ord")

    def test_9_client_encoding_utf8_under_c_locale(self):
        """库上设了非 UTF8 的 client_encoding 时，脚本的 PGCLIENTENCODING 缺省 UTF8 仍让迁移按 UTF-8 发，中文原样入库；
        调用方显式设的编码保留（Codex #52 第 1 轮；Opus 第 3 轮：非终端的 psql 不按 locale 判断编码，
        所以要用库级 client_encoding = LATIN1 才测得出缺省值是否生效）。"""
        env = dict(self.env)
        self.su.execute(f"ALTER DATABASE {DB} SET client_encoding = 'LATIN1'")
        (self.init / "99zz-enc.sql").write_text("CREATE TABLE IF NOT EXISTS mt_enc (f text);\n"
                                              "INSERT INTO mt_enc VALUES (current_setting('client_encoding') || ':中文测点');\n",
                                              encoding="utf-8")
        try:
            r = subprocess.run(["sh", str(self.tmp / "scripts" / "migrate.sh")], env={**env, "LANG": "C", "LC_ALL": "C"},
                               capture_output=True, text=True, errors="replace", timeout=120, stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual([x[0] for x in self.db.execute("SELECT f FROM mt_enc")], ["UTF8:中文测点"])
            self.db.execute("DELETE FROM mt_enc")
            self.db.execute("DELETE FROM schema_migrations WHERE filename = '99zz-enc.sql'")
            (self.init / "99zz-enc.sql").write_text("INSERT INTO mt_enc VALUES (current_setting('client_encoding'));\n")
            r = subprocess.run(["sh", str(self.tmp / "scripts" / "migrate.sh")], env={**env, "PGCLIENTENCODING": "LATIN1"},
                               capture_output=True, text=True, errors="replace", timeout=120, stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual([x[0] for x in self.db.execute("SELECT f FROM mt_enc")], ["LATIN1"])
        finally:
            (self.init / "99zz-enc.sql").unlink(missing_ok=True)
            self.db.execute("DELETE FROM schema_migrations WHERE filename = '99zz-enc.sql'")
            self.db.execute("DROP TABLE IF EXISTS mt_enc")
            self.su.execute(f"ALTER DATABASE {DB} RESET client_encoding")


if __name__ == "__main__":
    unittest.main()
