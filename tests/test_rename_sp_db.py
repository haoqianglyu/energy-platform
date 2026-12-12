"""改名（2026-12-12）：界面上「代理商 / 经销商」→「服务商」、「报备」→「登记」。
一、newco/ 和 web/src/ 里不再出现旧说法（含注释，防以后又写回去）；二、迁移 99zx 改库里存的显示名：连跑两遍 / 反向 / 再正迁，
已被人改成别的名字的行不动。库用例要 TEST_DB_DSN，没设时跳过；每个用例在 force_rollback 的事务里跑。
"""
import os
import re
import unittest
from pathlib import Path

from tests.test_profile_import_migration_db import strip_tx

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
FWD = ROOT / "deploy/db/init/99zx-rename-service-provider.sql"
RB = ROOT / "deploy/db/rollback/99zx-rename-service-provider.sql"
OLD = re.compile("代理商|经销商|报备")


class RenameTextTest(unittest.TestCase):
    def test_no_old_words(self):
        hits = []
        for base, globs in (("newco", ("*.py",)), ("web/src", ("*.vue", "*.js", "*.ts", "*.html", "*.css", "*.json"))):
            for g in globs:
                for p in (ROOT / base).rglob(g):
                    for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                        if OLD.search(line):
                            hits.append(f"{p.relative_to(ROOT)}:{i}")
        self.assertEqual(hits, [])

    def test_db_msg(self):
        """库里触发器的报错（99q：已安装设备的…必须等于项目当前的…）回给用户前换成新说法，只取第一行。"""
        from newco.errors import db_msg
        old = "\u4ee3\u7406\u5546"
        self.assertEqual(db_msg(Exception(f"已安装设备的{old}必须等于项目当前的{old}\nCONTEXT: x")), "已安装设备的服务商必须等于项目当前的服务商")
        self.assertEqual(db_msg(Exception("\u62a5\u5907单已审核")), "登记单已审核")

    def test_migration_files(self):
        fwd, rb = FWD.read_text(encoding="utf-8"), RB.read_text(encoding="utf-8")
        self.assertIn("lock_timeout", fwd)
        self.assertNotIn("schema_migrations", fwd)
        self.assertTrue(rb.rstrip().endswith("DELETE FROM schema_migrations WHERE filename = '99zx-rename-service-provider.sql';\nCOMMIT;"))
        self.assertIn("99zx-rename-service-provider.sql:/docker-entrypoint-initdb.d/", (ROOT / "compose.yaml").read_text(encoding="utf-8"))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class RenameMigrationDbTest(unittest.TestCase):
    SHAPE = ("SELECT (SELECT name || '|' || description FROM roles WHERE code = 'agent_admin'), "
             "(SELECT name FROM agent WHERE code = 'ag-wuxi-demo'), (SELECT display_name FROM users WHERE login = 'agent_demo')")

    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)

    def setUp(self):
        self.enterContext(self.su.transaction(force_rollback=True))
        self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL)")
        self.fwd, self.rb = strip_tx(FWD.read_text(encoding="utf-8")), strip_tx(RB.read_text(encoding="utf-8"))

    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def test_rerun_rollback_and_reapply(self):
        new = ("服务商管理员|服务商名下全部站点：看数据、确认告警", "示例服务商（无锡）", "示例服务商管理员")
        self.assertEqual(self.q(self.SHAPE), new)   # 建库时 99b 种旧名、99zx 改成新名
        self.su.execute(self.fwd)
        self.assertEqual(self.q(self.SHAPE), new)
        self.su.execute("INSERT INTO schema_migrations VALUES ('99zx-rename-service-provider.sql', 'x') ON CONFLICT DO NOTHING")
        self.su.execute(self.rb)
        self.assertEqual(self.q(self.SHAPE), ("代理商管理员|代理商名下全部站点：看数据、确认告警", "示例代理商（无锡）", "示例代理商管理员"))
        self.assertEqual(self.q("SELECT count(*) FROM schema_migrations WHERE filename = '99zx-rename-service-provider.sql'")[0], 0)
        self.su.execute(self.fwd)
        self.assertEqual(self.q(self.SHAPE), new)

    def test_custom_names_untouched(self):
        """名称和说明分开判：只改了说明的，名称照改、说明不动；正反都一样。"""
        self.su.execute(self.rb)
        self.su.execute("UPDATE roles SET description = '自定义说明' WHERE code = 'agent_admin'")
        self.su.execute("UPDATE agent SET name = '无锡某公司' WHERE code = 'ag-wuxi-demo'")
        self.su.execute(self.fwd)
        self.assertEqual(self.q(self.SHAPE)[:2], ("服务商管理员|自定义说明", "无锡某公司"))
        self.su.execute("UPDATE roles SET name = '区域伙伴' WHERE code = 'agent_admin'")
        self.su.execute(self.rb)
        self.assertEqual(self.q(self.SHAPE)[:2], ("区域伙伴|自定义说明", "无锡某公司"))

    def test_demo_accounts(self):
        """演示服务商（prep_accounts.py 建的，按 code 认）也只在旧名时改。"""
        old, new = "\u676d\u5dde\u667a\u80fd\u8282\u80fd\u79d1\u6280\uff08\u6f14\u793a\u4ee3\u7406\u5546\uff09", "杭州智能节能科技（演示服务商）"
        self.su.execute("INSERT INTO agent (code, name) VALUES ('demo-hz', %s) ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name", (old,))
        self.su.execute("INSERT INTO agent (code, name) VALUES ('demo-hz2', '蓝湾节能（演示）') ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name")
        self.su.execute(self.fwd)
        self.assertEqual(self.q("SELECT name FROM agent WHERE code = 'demo-hz'")[0], new)
        self.assertEqual(self.q("SELECT name FROM agent WHERE code = 'demo-hz2'")[0], "蓝湾节能（演示）")
        self.su.execute(self.rb)
        self.assertEqual(self.q("SELECT name FROM agent WHERE code = 'demo-hz'")[0], old)

if __name__ == "__main__":
    unittest.main()
