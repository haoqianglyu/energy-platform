"""99zi：一次性事件规则（newco/alarm_kinds.py）——不连库的部分：前后端常量一致、「待处理」SQL 条件、迁移文件的基本约束。"""
import re
import unittest
from pathlib import Path

from newco import alarm_kinds

ROOT = Path(__file__).resolve().parent.parent
MIG = ROOT / "deploy" / "db" / "init" / "99zi-gateway-new-ip-event.sql"


class AlarmKindsTest(unittest.TestCase):
    def test_event_rules(self):
        self.assertEqual(alarm_kinds.EVENT_RULES, {"gateway_new_ip"})
        self.assertTrue(alarm_kinds.is_event("gateway_new_ip"))
        for rule in ("gateway_hw_serial_dup", "config_push_failed", "pressure_low", None):   # hw_serial_dup 仍是状态类
            self.assertFalse(alarm_kinds.is_event(rule), rule)

    def test_same_as_frontend(self):
        js = (ROOT / "web" / "src" / "lib" / "alarmKinds.js").read_text(encoding="utf-8")
        m = re.search(r"EVENT_RULES = Object\.freeze\(\[([^\]]*)\]\)", js)
        self.assertIsNotNone(m)
        self.assertEqual(set(re.findall(r"'([a-z0-9_]+)'", m.group(1))), set(alarm_kinds.EVENT_RULES))

    def test_pending_sql(self):
        self.assertEqual(alarm_kinds.pending_sql("a"), "(a.ended_at IS NULL OR (a.rule IN ('gateway_new_ip') "
                                                       "AND a.acked_at IS NULL AND a.closed_at IS NULL))")
        self.assertEqual(alarm_kinds.pending_sql(""), "(ended_at IS NULL OR (rule IN ('gateway_new_ip') "
                                                      "AND acked_at IS NULL AND closed_at IS NULL))")

    def test_archive_skips_unacked_events(self):
        from newco.alarm_lifecycle import ARCHIVE_SQL
        self.assertEqual(alarm_kinds.unacked_event_sql(""), "(rule IN ('gateway_new_ip') AND acked_at IS NULL)")
        self.assertIn(f"AND NOT {alarm_kinds.unacked_event_sql('')} ", ARCHIVE_SQL)
        self.assertEqual(ARCHIVE_SQL.count("%s"), 2)   # archive_expired 只传 days、batch 两个参数

    def test_migration_file(self):
        sql = MIG.read_text(encoding="utf-8")
        body = "\n".join(ln for ln in sql.splitlines() if not ln.startswith("--"))
        self.assertTrue(body.lstrip().startswith("BEGIN;\nSET LOCAL lock_timeout = '5s';"))
        self.assertTrue(body.rstrip().endswith("COMMIT;"))
        # 触发器只在本事务里关，关几个开几个
        off = re.findall(r"DISABLE TRIGGER (\w+)", body)
        self.assertEqual(sorted(off), sorted(re.findall(r"ENABLE TRIGGER (\w+)", body)))
        self.assertEqual(sorted(off), ["alarm_event_au", "alarm_lifecycle_bu"])
        self.assertIn("WHERE rule = 'gateway_new_ip' AND ended_at IS NULL", body)
        self.assertNotIn("DELETE", body.upper())
        # 回滚说明里要清迁移台账（否则回滚后再部署同一份文件会被 migrate.sh 跳过）
        self.assertIn(f"--   DELETE FROM schema_migrations WHERE filename = '{MIG.name}';", sql)
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn(f"./deploy/db/init/{MIG.name}:/docker-entrypoint-initdb.d/{MIG.name}:ro", compose)


if __name__ == "__main__":
    unittest.main()
