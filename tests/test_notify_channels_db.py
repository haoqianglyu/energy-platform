"""自动化 A 期 N1：群机器人通知库表（迁移 99zz-notify-channels，docs/platform-plan/自动化A期-提醒类.md §6.1、§11.2 N1）。

① 文件形状：整文件一个事务、lock_timeout、先锁 alarm、排在现有迁移最后、compose 挂载、反向 SQL 恢复 99ze 的 GRANT 并删台账行。
② 迁移连跑两遍结构 / 授权不变；正迁 → 反向 → 再正迁。
③ 积压：截止时刻前的 pending 标 skipped / backlog，截止之后的 pending、已完成的不动。
④ escalate_min：种子值才改成 {30,120}；别的值、接口改过的不动并提示。
⑤ 授权：newco_api 直接写 notify_delivery / notify_task / notification → 权限错；notify_request_test 只插 test、body 为空；
   newco_auto 改不了渠道地址；其他库账号碰不到新表。
⑥ 约束：未测通不能启用、钉钉无密钥不能存、@ 手机号上限、归属、兜底群唯一、订阅门槛。
⑦ 级联：真 migrate.sh 让 99ze 重跑 → 99zz 跟着重跑，newco_api 的写权限最终仍是收回状态。
库用例要 TEST_DB_DSN（CI 的 python-tests 有临时库），没设时跳过；②–⑥ 在 force_rollback 的事务里跑，⑦ 要提交，结束时清台账行。
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
INIT = ROOT / "deploy/db/init"
FWD = INIT / "99zz-notify-channels.sql"
RB = ROOT / "deploy/db/rollback/99zz-notify-channels.sql"
MIG_ZE = INIT / "99ze-notify.sql"
# 后面的迁移给 99zz 建的 newco_auto 加了授权：本文件的用例都先撤掉它们（后跑的先撤），站在 99zz 刚跑完的库上
LATER_RB = [ROOT / f"deploy/db/rollback/{n}.sql" for n in ("99zzr-low-freq-gateway", "99zze-automation-eval", "99zzd-automation-rules")]
CUTOFF = "2026-12-12 07:00:00+00"
TABLES = ("notify_channel", "notify_subscription", "notify_delivery")


def strip_tx(sql: str) -> str:
    return re.sub(r"^\s*(BEGIN|COMMIT);\s*$", "", sql, flags=re.M)


class NotifyChannelsFileTest(unittest.TestCase):
    def test_shape(self):
        fwd, rb = FWD.read_text(encoding="utf-8"), RB.read_text(encoding="utf-8")
        for sql in (fwd, rb):
            self.assertRegex(sql, r"(?s)\nBEGIN;\nSET LOCAL lock_timeout = '5s'.*?\nLOCK TABLE alarm IN SHARE ROW EXCLUSIVE MODE;.*\nCOMMIT;\n$")
        # 排在合并前最后一个之后、在 99ze 之后（字节序，同 migrate.sh）
        self.assertGreater(FWD.name.encode(), b"99zx-rename-service-provider.sql")
        self.assertGreater(FWD.name.encode(), MIG_ZE.name.encode())
        self.assertIn(f"created_at < '{CUTOFF}'::timestamptz", fwd)
        self.assertIn("REVOKE INSERT, UPDATE ON notify_task, notification FROM newco_api;", fwd)
        self.assertIn("GRANT SELECT, INSERT, UPDATE ON notify_task, notification TO newco_api;", rb)
        self.assertTrue(rb.rstrip().endswith("DELETE FROM schema_migrations WHERE filename = '99zz-notify-channels.sql';\nCOMMIT;"))
        self.assertIn(f"./{FWD.relative_to(ROOT)}:/docker-entrypoint-initdb.d/{FWD.name}:ro", (ROOT / "compose.yaml").read_text(encoding="utf-8"))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class NotifyChannelsDbTest(unittest.TestCase):
    SHAPE = ("SELECT (SELECT string_agg(table_name || '.' || column_name || ':' || data_type || ':' || is_nullable || ':' || "
             "coalesce(column_default, ''), ',' ORDER BY table_name, column_name) FROM information_schema.columns "
             "WHERE table_name IN ('notify_channel', 'notify_subscription', 'notify_delivery')), "
             "(SELECT string_agg(indexdef, ',' ORDER BY indexname) FROM pg_indexes "
             " WHERE tablename IN ('notify_channel', 'notify_subscription', 'notify_delivery')), "
             "(SELECT string_agg(conname || ':' || pg_get_constraintdef(oid), ',' ORDER BY conname) FROM pg_constraint "
             " WHERE conrelid IN ('notify_channel'::regclass, 'notify_subscription'::regclass, 'notify_delivery'::regclass)), "
             "(SELECT string_agg(grantee || ':' || table_name || ':' || privilege_type, ',' ORDER BY grantee, table_name, privilege_type) "
             " FROM information_schema.role_table_grants WHERE grantee IN ('newco_api', 'newco_auto')), "
             "(SELECT string_agg(grantee || ':' || table_name || '.' || column_name || ':' || privilege_type, ',' "
             "   ORDER BY grantee, table_name, column_name, privilege_type) "
             " FROM information_schema.column_privileges WHERE grantee IN ('newco_api', 'newco_auto') AND table_name = 'notify_channel'), "
             "(SELECT string_agg(tgname, ',' ORDER BY tgname) FROM pg_trigger WHERE tgrelid = 'notify_channel'::regclass AND NOT tgisinternal), "
             "(SELECT string_agg(c.relname || ':' || c.relacl::text, ',' ORDER BY c.relname) FROM pg_class c WHERE c.relkind = 'S' "
             " AND c.relname IN ('notify_task_id_seq', 'notification_id_seq', 'notify_channel_id_seq', 'notify_subscription_id_seq', "
             " 'notify_delivery_id_seq', 'alarm_event_id_seq', 'audit_log_id_seq')), "
             "(SELECT proacl::text FROM pg_proc WHERE proname = 'notify_request_test'), "
             "(SELECT rolcanlogin FROM pg_roles WHERE rolname = 'newco_auto')")

    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        cls.E = psycopg.errors
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)

    def setUp(self):
        self.enterContext(self.su.transaction(force_rollback=True))
        self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL)")
        for f in LATER_RB:
            self.su.execute(strip_tx(f.read_text(encoding="utf-8")))
        self.fwd, self.rb = strip_tx(FWD.read_text(encoding="utf-8")), strip_tx(RB.read_text(encoding="utf-8"))
        self.sid, self.tenant = self.q("SELECT id, tenant_id FROM station WHERE code = 'st-demo-01'")
        self.admin = self.q("SELECT id FROM users WHERE login = 'platform-admin'")[0]

    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def can(self, role, table, priv):
        return self.q("SELECT has_table_privilege(%s, %s, %s)", role, table, priv)[0]

    def denied(self, role, sql, *a, err=None):
        """以 role（None = 当前超级用户）执行 sql，断言报错（缺省权限错）。用保存点，不影响外层事务。"""
        with self.assertRaises(err or self.E.InsufficientPrivilege, msg=sql), self.su.transaction():
            if role:
                self.su.execute(f"SET LOCAL ROLE {role}")
            self.su.execute(sql, a)

    def as_role(self, role, sql, *a):
        with self.su.transaction():
            self.su.execute(f"SET LOCAL ROLE {role}")
            return self.su.execute(sql, a).fetchone()

    def channel(self, **kw):
        row = {"name": "zz 测试群", "kind": "wecom", "owner_kind": "platform", "url_enc": b"enc", "url_tail": "abcd",
               "url_hash": b"h-" + os.urandom(6)}
        row.update(kw)
        cols = ", ".join(row)
        return self.q(f"INSERT INTO notify_channel ({cols}) VALUES ({', '.join(['%s'] * len(row))}) RETURNING id", *row.values())[0]

    # ---------- ② 连跑两遍、正迁 → 反向 → 再正迁 ----------
    def skip_if_role_shared(self):
        if self.q("SELECT count(*) FROM pg_shdepend d JOIN pg_roles r ON r.oid = d.refobjid WHERE r.rolname = 'newco_auto' "
                  "AND d.dbid NOT IN (0, (SELECT oid FROM pg_database WHERE datname = current_database()))")[0]:
            self.skipTest("newco_auto 在同集群的别的库里有授权（例如服务器 test-db.sh 和生产库同集群），反向 SQL 的 DROP ROLE 删不掉")

    def test_rerun_rollback_and_reapply(self):
        self.skip_if_role_shared()
        self.su.execute(self.fwd)   # 基准取在正迁之后：别的用例单独重跑过 99ze 时，库里的授权不是部署后的样子
        after = self.q(self.SHAPE)
        self.assertFalse(after[-1])   # newco_auto 不能登录、没有密码
        self.su.execute(self.fwd)
        self.su.execute(self.fwd)
        self.assertEqual(self.q(self.SHAPE), after)
        self.channel()
        self.su.execute("INSERT INTO schema_migrations VALUES ('99zz-notify-channels.sql', 'x') ON CONFLICT DO NOTHING")
        self.su.execute(self.rb)
        for t in TABLES:
            self.assertIsNone(self.q("SELECT to_regclass(%s)", t)[0], t)
        self.assertEqual(self.q("SELECT count(*) FROM notify_channel_backup_99zz")[0], 1)
        self.assertEqual(self.q("SELECT count(*) FROM pg_roles WHERE rolname = 'newco_auto'")[0], 0)
        self.assertEqual(self.q("SELECT count(*) FROM pg_proc WHERE proname IN ('notify_request_test', 'notify_channel_reverify')")[0], 0)
        self.assertIsNone(self.q("SELECT to_regclass('notify_escalate_99zz')")[0])
        for t in ("notify_task", "notification"):   # 恢复 99ze 的 GRANT
            for p in ("SELECT", "INSERT", "UPDATE"):
                self.assertTrue(self.can("newco_api", t, p), (t, p))
            self.assertTrue(self.q("SELECT has_sequence_privilege('newco_api', %s, 'USAGE')", f"{t}_id_seq")[0], t)
        self.assertEqual(self.q("SELECT escalate_min FROM alarm_level WHERE severity = 'critical'")[0], [10, 30])
        self.assertEqual(self.q("SELECT count(*) FROM schema_migrations WHERE filename = '99zz-notify-channels.sql'")[0], 0)
        self.su.execute(self.fwd)
        self.assertEqual(self.q(self.SHAPE), after)
        for t in ("notify_task", "notification"):
            self.assertFalse(self.q("SELECT has_sequence_privilege('newco_api', %s, 'USAGE')", f"{t}_id_seq")[0], t)
        with self.assertRaises(self.E.DuplicateTable), self.su.transaction():   # 旧备份表还在：整个中止
            self.su.execute(self.rb)

    def test_rollback_keeps_escalate_not_changed_by_us(self):
        """迁移前就是 {30,120}（本迁移没改、没记原值）：反向 SQL 不能把它改成 {10,30}。本迁移改过的才恢复（见上一个用例）。"""
        self.skip_if_role_shared()
        self.su.execute("DELETE FROM notify_escalate_99zz")
        self.su.execute("UPDATE alarm_level SET escalate_min = '{30,120}', updated_by = NULL WHERE severity = 'critical'")
        self.su.execute(self.fwd)
        self.assertEqual(self.q("SELECT count(*) FROM notify_escalate_99zz")[0], 0)
        self.su.execute(self.rb)
        self.assertEqual(self.q("SELECT escalate_min FROM alarm_level WHERE severity = 'critical'")[0], [30, 120])

    def test_rollback_keeps_escalate_edited_after_migration(self):
        """本迁移改过、之后又有人经接口改过（updated_by 有值）：反向 SQL 不覆盖，哪怕改后的值恰好还是 {30,120}。"""
        self.skip_if_role_shared()
        for val in ([20, 60], [30, 120]):
            with self.subTest(val=val), self.su.transaction(force_rollback=True):
                self.su.execute("DELETE FROM notify_escalate_99zz")
                self.su.execute("UPDATE alarm_level SET escalate_min = '{10,30}', updated_by = NULL WHERE severity = 'critical'")
                self.su.execute(self.fwd)
                self.assertEqual(self.q("SELECT old_value FROM notify_escalate_99zz WHERE severity = 'critical'")[0], [10, 30])
                self.su.execute("UPDATE alarm_level SET escalate_min = %s, updated_by = %s WHERE severity = 'critical'", (val, self.admin))
                self.su.execute(self.rb)
                self.assertEqual(self.q("SELECT escalate_min FROM alarm_level WHERE severity = 'critical'")[0], val)

    # ---------- ⑤ 授权白名单：新表 / 新函数的全部授权、newco_auto 在全库的全部授权，逐项等于期望 ----------
    GRANTS_SQL = """
        SELECT c.relname, coalesce(r.rolname, 'PUBLIC'), a.privilege_type FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
          CROSS JOIN aclexplode(c.relacl) a LEFT JOIN pg_roles r ON r.oid = a.grantee
         WHERE a.grantee <> c.relowner AND (c.relname = ANY(%(new)s) OR r.rolname = 'newco_auto')
        UNION ALL
        SELECT c.relname || '.' || at.attname, coalesce(r.rolname, 'PUBLIC'), a.privilege_type FROM pg_attribute at JOIN pg_class c ON c.oid = at.attrelid
          JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
          CROSS JOIN aclexplode(at.attacl) a LEFT JOIN pg_roles r ON r.oid = a.grantee
         WHERE c.relname = ANY(%(new)s) OR r.rolname = 'newco_auto'
        UNION ALL
        SELECT p.proname || '()', coalesce(r.rolname, 'PUBLIC'), a.privilege_type FROM pg_proc p CROSS JOIN aclexplode(p.proacl) a
          LEFT JOIN pg_roles r ON r.oid = a.grantee
         WHERE a.grantee <> p.proowner AND (p.proname IN ('notify_request_test', 'notify_channel_reverify') OR r.rolname = 'newco_auto')"""
    NEW_RELS = ["notify_channel", "notify_subscription", "notify_delivery", "notify_escalate_99zz",
                "notify_channel_id_seq", "notify_subscription_id_seq", "notify_delivery_id_seq"]

    @staticmethod
    def expected_grants():
        e = set()

        def add(role, rel, *privs):
            e.update((rel, role, p) for p in privs)
        api, auto = "newco_api", "newco_auto"
        add(api, "notify_channel", "SELECT")
        for col in ("name", "kind", "owner_kind", "agent_id", "tenant_id", "station_id", "url_enc", "url_tail", "url_hash", "secret_enc",
                    "mention_mobiles", "is_fallback", "created_by", "updated_by"):
            add(api, f"notify_channel.{col}", "INSERT")
        for col in ("name", "url_enc", "url_tail", "url_hash", "secret_enc", "mention_mobiles", "is_fallback", "enabled", "fail_streak",
                    "disabled_reason", "rev", "updated_by", "updated_at"):   # 没有 verified_at
            add(api, f"notify_channel.{col}", "UPDATE")
        add(api, "notify_subscription", "SELECT", "INSERT", "UPDATE", "DELETE")
        add(api, "notify_delivery", "SELECT")
        add(api, "notify_channel_id_seq", "USAGE")
        add(api, "notify_subscription_id_seq", "USAGE")
        add(api, "notify_request_test()", "EXECUTE")
        add(auto, "notify_task", "SELECT", "INSERT", "UPDATE")
        add(auto, "notify_delivery", "SELECT", "INSERT", "UPDATE", "DELETE")
        add(auto, "notify_channel", "SELECT")
        for col in ("enabled", "verified_at", "fail_streak", "disabled_reason", "rev", "updated_at"):
            add(auto, f"notify_channel.{col}", "UPDATE")
        add(auto, "notify_subscription", "SELECT")
        for t in ("alarm", "alarm_level", "station", "device"):
            add(auto, t, "SELECT")
        add(auto, "alarm_event", "SELECT", "INSERT")
        add(auto, "audit_log", "INSERT")
        add(auto, "audit_log.id", "SELECT")
        for seq in ("notify_task_id_seq", "notify_delivery_id_seq", "alarm_event_id_seq", "audit_log_id_seq"):
            add(auto, seq, "USAGE")
        return e

    def test_grants_whitelist(self):
        self.su.execute(self.fwd)
        got = set(self.su.execute(self.GRANTS_SQL, {"new": self.NEW_RELS}).fetchall())
        want = self.expected_grants()
        self.assertEqual((sorted(got - want), sorted(want - got)), ([], []), "（多出来的, 缺的）")
        # 给 PUBLIC 的授权（表、列）也查得出来，不会因为 PUBLIC 不在 pg_roles 里而漏掉
        self.su.execute("GRANT SELECT ON notify_delivery TO PUBLIC; GRANT SELECT (url_enc) ON notify_channel TO PUBLIC")
        got = set(self.su.execute(self.GRANTS_SQL, {"new": self.NEW_RELS}).fetchall())
        self.assertEqual(got - want, {("notify_delivery", "PUBLIC", "SELECT"), ("notify_channel.url_enc", "PUBLIC", "SELECT")})

    # ---------- ③ 积压 ----------
    def test_backlog_cutoff(self):
        aid = self.q("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at) "
                     "VALUES (%s, %s, 'zz_n1_backlog', 'zz', 'info', 'zz', now()) RETURNING id", self.tenant, self.sid)[0]
        ins = ("INSERT INTO notify_task (alarm_id, station_id, kind, level, status, created_at) "
               "VALUES (%s, %s, 'escalate', %s, %s, %s::timestamptz + %s::interval) RETURNING id")
        before = self.q(ins, aid, self.sid, 1, "pending", CUTOFF, "-1 second")[0]
        after = self.q(ins, aid, self.sid, 2, "pending", CUTOFF, "0")[0]     # 截止时刻本身不算积压
        done = self.q(ins, aid, self.sid, 3, "done", CUTOFF, "-1 day")[0]
        self.su.execute(self.fwd)
        rows = dict((r[0], r[1:]) for r in self.su.execute(
            "SELECT id, status, reason, done_at IS NOT NULL FROM notify_task WHERE id = ANY(%s)", ([before, after, done],)))
        self.assertEqual(rows, {before: ("skipped", "backlog", True), after: ("pending", None, False), done: ("done", None, False)})

    # ---------- ④ escalate_min ----------
    def test_escalate_min(self):
        self.assertEqual(self.q("SELECT escalate_min FROM alarm_level WHERE severity = 'critical'")[0], [30, 120])   # 初始化后
        notes = []
        self.su.add_notice_handler(lambda d: notes.append(d.message_primary))
        for val, by, want in (([10, 30], None, [30, 120]), ([15, 45], None, [15, 45]), ([10, 30], self.admin, [10, 30])):
            notes.clear()
            self.su.execute("UPDATE alarm_level SET escalate_min = %s, updated_by = %s WHERE severity = 'critical'", (val, by))
            self.su.execute(self.fwd)
            self.assertEqual(self.q("SELECT escalate_min FROM alarm_level WHERE severity = 'critical'")[0], want, (val, by))
            self.assertEqual(any("不是种子值" in n for n in notes), want != [30, 120], notes)
        self.assertEqual(self.q("SELECT escalate_min FROM alarm_level WHERE severity = 'warning'")[0], [])

    # ---------- ⑤ 授权 ----------
    def test_api_cannot_write_queue_or_delivery(self):
        self.su.execute(self.fwd)   # 先正迁：不依赖别的测试文件有没有重跑过 99ze
        cid = self.channel()
        aid = self.q("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at) "
                     "VALUES (%s, %s, 'zz_n1_grant', 'zz', 'info', 'zz', now()) RETURNING id", self.tenant, self.sid)[0]
        tid = self.q("INSERT INTO notify_task (alarm_id, station_id, kind, level) VALUES (%s, %s, 'escalate', 1) RETURNING id",
                     aid, self.sid)[0]
        api = "newco_api"
        self.denied(api, "INSERT INTO notify_delivery (channel_id, url_hash, kind) VALUES (%s, 'x', 'test')", cid)
        self.denied(api, "UPDATE notify_delivery SET status = 'sent'")
        self.denied(api, "INSERT INTO notify_task (alarm_id, station_id, kind, level) VALUES (%s, %s, 'escalate', 2)", aid, self.sid)
        self.denied(api, "UPDATE notify_task SET status = 'skipped' WHERE id = %s", tid)
        self.denied(api, "INSERT INTO notification (user_id, alarm_id, station_id, kind, title) VALUES (%s, %s, %s, 'triggered', 'zz')",
                    self.admin, aid, self.sid)
        self.denied(api, "UPDATE notification SET read_at = now()")
        self.assertEqual(self.as_role(api, "SELECT count(*) FROM notify_task WHERE id = %s", tid), (1,))   # 读还在
        # 发送测试：只能经函数，只插 test、body 为空、哈希取自渠道
        did = self.as_role(api, "SELECT notify_request_test(%s, %s)", cid, self.admin)[0]
        self.assertEqual(self.q("SELECT d.kind, d.status, d.body, d.task_id, d.alarm_id, d.requested_by, d.url_hash = c.url_hash "
                                "FROM notify_delivery d JOIN notify_channel c ON c.id = d.channel_id WHERE d.id = %s", did),
                         ("test", "queued", None, None, None, self.admin, True))
        self.denied(api, "SELECT notify_request_test(%s, %s)", -1, self.admin, err=self.E.NoDataFound)
        void = self.channel(url_enc=None, url_tail=None, url_hash=None)   # 已作废的渠道
        self.denied(api, "SELECT notify_request_test(%s, %s)", void, self.admin, err=self.E.NoDataFound)
        for role in ("newco_auto", "newco_configd", "newco_agent", "newco_ingest"):
            self.assertFalse(self.q("SELECT has_function_privilege(%s, 'notify_request_test(bigint, bigint)', 'EXECUTE')", role)[0], role)
        # api 能建、改渠道（N4），但写不了 verified_at：测通只能由发送端记
        own = self.as_role(api, "INSERT INTO notify_channel (name, kind, owner_kind) VALUES ('zz api', 'wecom', 'platform') RETURNING id")[0]
        self.denied(api, "INSERT INTO notify_channel (name, kind, owner_kind, verified_at) VALUES ('zz', 'wecom', 'platform', now())")
        self.denied(api, "UPDATE notify_channel SET verified_at = now() WHERE id = %s", own)
        self.as_role(api, "UPDATE notify_channel SET name = 'zz 改名', fail_streak = 0 WHERE id = %s RETURNING id", own)
        self.as_role("newco_auto", "INSERT INTO audit_log (action) VALUES ('zz.n1') RETURNING id")   # newco/audit.py 的写法
        self.as_role("newco_auto", "DELETE FROM notify_delivery WHERE id = -1 RETURNING id")         # 90 天清理
        # newco_auto 只能改测通 / 停用相关列，改不了地址
        self.as_role("newco_auto", "UPDATE notify_channel SET verified_at = now(), fail_streak = 0 WHERE id = %s RETURNING id", cid)
        self.denied("newco_auto", "UPDATE notify_channel SET url_enc = 'x' WHERE id = %s", cid)
        self.denied("newco_auto", "INSERT INTO notify_channel (name, kind, owner_kind) VALUES ('zz', 'wecom', 'platform')")
        self.as_role("newco_auto", "UPDATE notify_task SET status = 'skipped', reason = 'disabled' WHERE id = %s RETURNING id", tid)
        self.as_role("newco_auto", "UPDATE notify_delivery SET status = 'sent', sent_at = now() WHERE id = %s RETURNING id", did)
        for role in ("newco_configd", "newco_agent", "newco_ingest"):
            for t in TABLES:
                for p in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                    self.assertFalse(self.can(role, t, p), (role, t, p))
        for t in ("notify_channel", "notify_subscription", "notify_task", "notification"):
            self.assertFalse(self.can("newco_auto", t, "DELETE"), t)
        self.assertFalse(self.can("newco_api", "notify_channel", "DELETE"))

    # ---------- ⑥ 约束 ----------
    def test_constraints(self):
        CV = self.E.CheckViolation
        self.denied(None, "INSERT INTO notify_channel (name, kind, owner_kind, url_enc, url_tail, url_hash, enabled) "
                    "VALUES ('zz', 'wecom', 'platform', 'e', 'abcd', 'h', true)", err=CV)                       # 没测通不能启用
        cid = self.channel()
        self.denied(None, "UPDATE notify_channel SET enabled = true WHERE id = %s", cid, err=CV)
        self.su.execute("UPDATE notify_channel SET verified_at = now(), enabled = true WHERE id = %s", (cid,))  # 测通后可以
        self.denied(None, "UPDATE notify_channel SET verified_at = NULL WHERE id = %s", cid, err=CV)       # 启用着不能丢测通
        void = self.channel()   # 一键作废：清空地址，触发器同时转停用
        self.su.execute("UPDATE notify_channel SET verified_at = now(), enabled = true WHERE id = %s", (void,))
        self.su.execute("UPDATE notify_channel SET url_enc = NULL, url_tail = NULL, url_hash = NULL WHERE id = %s", (void,))
        self.assertEqual(self.q("SELECT enabled, verified_at FROM notify_channel WHERE id = %s", void), (False, None))
        self.denied(None, "UPDATE notify_channel SET enabled = true, verified_at = now() WHERE id = %s", void, err=CV)   # 没地址不能启用
        bad = (
            dict(kind="dingtalk"),                                    # 钉钉没有加签密钥
            dict(url_tail=None),                                      # 地址三列要么都有要么都空
            dict(mention_mobiles=["13800000000"] * 6),
            dict(mention_mobiles=["12345"]),
            dict(mention_mobiles=[""]),
            dict(mention_mobiles=[None]),
            dict(mention_mobiles=["13800000000,13800000001"]),                  # 元素里带逗号绕不过个数上限
            dict(owner_kind="agent"),                                 # 服务商渠道缺 agent_id
            dict(owner_kind="station", station_id=self.sid),          # 站点渠道缺 tenant_id
            dict(tenant_id=self.tenant),                              # 平台渠道不能带归属
            dict(owner_kind="station", station_id=self.sid, tenant_id=self.tenant, is_fallback=True),
            dict(name=""),
        )
        for kw in bad:
            with self.assertRaises(CV, msg=kw), self.su.transaction():
                self.channel(**kw)
        self.channel(kind="dingtalk", secret_enc=b"s")
        self.channel(kind="dingtalk", url_enc=None, url_tail=None, url_hash=None)   # 作废后的钉钉渠道（密钥也清了）
        self.channel(owner_kind="station", station_id=self.sid, tenant_id=self.tenant, mention_mobiles=["13800000000"] * 5)
        self.channel(is_fallback=True)
        with self.assertRaises(self.E.UniqueViolation), self.su.transaction():
            self.channel(is_fallback=True)
        for sql in ("INSERT INTO notify_subscription (channel_id, min_severity) VALUES (%s, 'info')",
                    "INSERT INTO notify_subscription (channel_id, scope) VALUES (%s, 'stations')",
                    "INSERT INTO notify_subscription (channel_id, station_ids) VALUES (%s, '{1}')"):
            self.denied(None, sql, cid, err=CV)
        self.assertEqual(self.q("INSERT INTO notify_subscription (channel_id) VALUES (%s) RETURNING scope, min_severity, digest_info, "
                                "quiet_start::text, quiet_end::text, include_simulated, enabled", cid),
                         ("all", "warning", True, "22:00:00", "07:00:00", False, True))
        self.denied(None, "INSERT INTO notify_delivery (channel_id, url_hash, kind) VALUES (%s, 'h', 'alarm')", cid, err=CV)
        self.denied(None, "INSERT INTO notify_delivery (channel_id, url_hash, kind) VALUES (%s, 'h', 'recovered')", cid, err=CV)
        aid = self.q("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at) "
                     "VALUES (%s, %s, 'zz_n1_rec', 'zz', 'info', 'zz', now()) RETURNING id", self.tenant, self.sid)[0]
        self.q("INSERT INTO notify_delivery (channel_id, url_hash, kind, alarm_id) VALUES (%s, 'h', 'recovered', %s) RETURNING id",
               cid, aid)   # 扫描产生的恢复通知没有任务
        tid = self.q("INSERT INTO notify_task (alarm_id, station_id, kind, level) VALUES (%s, %s, 'escalate', 1) RETURNING id",
                     aid, self.sid)[0]
        self.denied(None, "INSERT INTO notify_delivery (channel_id, url_hash, kind, alarm_id) VALUES (%s, 'h', 'alarm', %s)",
                    cid, aid, err=CV)                                           # 告警类：有告警没任务也不行
        self.denied(None, "INSERT INTO notify_delivery (channel_id, url_hash, kind, task_id) VALUES (%s, 'h', 'escalate', %s)",
                    cid, tid, err=CV)                                           # 有任务没告警也不行
        self.denied(None, "INSERT INTO notify_delivery (channel_id, url_hash, kind, alarm_id) VALUES (%s, 'h', 'test', %s)",
                    cid, aid, err=CV)                                           # 测试类不能挂告警
        self.denied(None, "INSERT INTO notify_delivery (channel_id, url_hash, kind, task_id) VALUES (%s, 'h', 'test', %s)",
                    cid, tid, err=CV)                                           # 也不能挂任务
        ins = "INSERT INTO notify_delivery (channel_id, url_hash, kind, task_id, alarm_id) VALUES (%s, 'h', 'alarm', %s, %s) RETURNING id"
        self.q(ins, cid, tid, aid)
        self.denied(None, ins, cid, tid, aid, err=self.E.UniqueViolation)      # 同一任务同一渠道只展开一行（幂等键）
        self.q(ins, self.channel(), tid, aid)                                   # 换个渠道可以
        same = self.q("SELECT url_hash FROM notify_channel WHERE id = %s", cid)[0]
        self.channel(url_hash=same)                                             # 同一个机器人可以登记成多个渠道（哈希索引不唯一）

    def test_reverify_on_address_change(self):
        """地址密文 / 哈希 / 加签密钥任一变了 → 测通作废、转停用；只改名字不影响。同一地址重新加密（密文变、哈希不变）
        现在也要重测：库核对不了密文和哈希是否对得上（Codex #206 必须修 2）。"""
        cid = self.channel(kind="dingtalk", secret_enc=b"s1")
        self.su.execute("UPDATE notify_channel SET verified_at = now(), enabled = true WHERE id = %s", (cid,))
        state = "SELECT enabled, verified_at IS NOT NULL FROM notify_channel WHERE id = %s"
        self.su.execute("UPDATE notify_channel SET name = 'zz 新名', mention_mobiles = '{13800000000}' WHERE id = %s", (cid,))
        self.assertEqual(self.q(state, cid), (True, True))
        self.su.execute("UPDATE notify_channel SET url_enc = 'enc2' WHERE id = %s", (cid,))   # 哈希不变、只换密文
        self.assertEqual(self.q(state, cid), (False, False))
        self.su.execute("UPDATE notify_channel SET verified_at = now(), enabled = true WHERE id = %s", (cid,))
        self.su.execute("UPDATE notify_channel SET url_hash = 'h-new' WHERE id = %s", (cid,))
        self.assertEqual(self.q(state, cid), (False, False))
        self.su.execute("UPDATE notify_channel SET verified_at = now(), enabled = true WHERE id = %s", (cid,))
        self.su.execute("UPDATE notify_channel SET secret_enc = 's2' WHERE id = %s", (cid,))
        self.assertEqual(self.q(state, cid), (False, False))

    def test_api_cannot_keep_verified_after_swapping_ciphertext(self):
        """角色级：newco_auto 记了测通、渠道已启用；newco_api 只把 url_enc 换成另一个地址的密文（哈希照旧）→ 测通作废、停用，
        api 自己也启用不回来（写不了 verified_at，启用要求已测通）。"""
        cid = self.channel()
        self.as_role("newco_auto", "UPDATE notify_channel SET verified_at = now(), enabled = true WHERE id = %s RETURNING id", cid)
        self.as_role("newco_api", "UPDATE notify_channel SET url_enc = 'another-robot' WHERE id = %s RETURNING id", cid)
        self.assertEqual(self.q("SELECT enabled, verified_at FROM notify_channel WHERE id = %s", cid), (False, None))
        self.denied("newco_api", "UPDATE notify_channel SET enabled = true WHERE id = %s", cid, err=self.E.CheckViolation)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class NotifyChannelsCascadeTest(unittest.TestCase):
    """⑦ 用真 scripts/migrate.sh（临时目录里只放 99ze 和 99zz 两个真文件）：99ze 内容变了 → 重跑 → 99zz 按序跟着重跑，
    newco_api 的写权限最终仍是收回状态。要提交（migrate.sh 每个文件一个会话）；结束时删掉本测试写的台账行。"""

    def test_99ze_rerun_cascades(self):
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        if not shutil.which("psql"):
            if os.environ.get("CI"):
                raise RuntimeError("CI 里有 TEST_DB_DSN 但找不到 psql")
            self.skipTest("没有 psql")
        su = psycopg.connect(DSN, autocommit=True)
        self.addCleanup(su.close)
        info = conninfo_to_dict(DSN)
        env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
        for key, var in (("host", "PGHOST"), ("port", "PGPORT"), ("user", "PGUSER"), ("password", "PGPASSWORD"), ("dbname", "PGDATABASE")):
            if info.get(key):
                env[var] = str(info[key])
        env.update(MIGRATE_PSQL="psql -X", MIGRATE_RETRY_DELAYS="1 1 1", PGCLIENTENCODING="UTF8")
        tmp = Path(tempfile.mkdtemp(prefix="n1-cascade-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "scripts").mkdir()
        shutil.copy(ROOT / "scripts/migrate.sh", tmp / "scripts/migrate.sh")
        init = tmp / "deploy/db/init"
        init.mkdir(parents=True)
        for f in (MIG_ZE, FWD):
            shutil.copy(f, init / f.name)
        (tmp / ".env").write_text("COMPOSE_PROFILES=\n")
        had = su.execute("SELECT to_regclass('schema_migrations')").fetchone()[0] is not None
        names = (MIG_ZE.name, FWD.name)
        saved = su.execute("SELECT filename, sha256 FROM schema_migrations WHERE filename = ANY(%s)", (list(names),)).fetchall() if had else []

        def restore():
            if had:
                su.execute("DELETE FROM schema_migrations WHERE filename = ANY(%s)", (list(names),))
                for row in saved:
                    su.execute("INSERT INTO schema_migrations (filename, sha256) VALUES (%s, %s)", row)
            else:
                su.execute("DROP TABLE IF EXISTS schema_migrations")
        self.addCleanup(restore)
        if had:
            su.execute("DELETE FROM schema_migrations WHERE filename = ANY(%s)", (list(names),))

        def migrate():
            r = subprocess.run(["sh", str(tmp / "scripts/migrate.sh")], env=env, capture_output=True, text=True, errors="replace",
                               timeout=120, stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            return r.stdout

        def api_writes():
            return [su.execute("SELECT has_table_privilege('newco_api', %s, %s)", (t, p)).fetchone()[0]
                    for t in ("notify_task", "notification") for p in ("INSERT", "UPDATE")]

        def psql(path):
            r = subprocess.run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-f", str(path)], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

        # 前提：99ze 单独重跑确实会把写权限 GRANT 回来（否则下面的断言证明不了什么）
        psql(MIG_ZE)
        self.assertEqual(api_writes(), [True] * 4)
        out = migrate()   # 第一次部署：两个都执行
        self.assertIn(f"migrate: deploy/db/init/{FWD.name}\n", out)
        self.assertEqual(api_writes(), [False] * 4)
        out = migrate()   # 再跑：都跳过
        self.assertIn(f"跳过 deploy/db/init/{FWD.name}（已执行，内容未变）", out)
        su.execute("UPDATE schema_migrations SET sha256 = %s WHERE filename = %s", ("0" * 64, MIG_ZE.name))   # 99ze 原地改过
        out = migrate()
        self.assertIn(f"migrate: deploy/db/init/{MIG_ZE.name} 内容有变", out)
        self.assertIn(f"migrate: deploy/db/init/{FWD.name} 内容未变，但前面的 {MIG_ZE.name} 重跑了，按序重跑", out)
        self.assertEqual(api_writes(), [False] * 4)
        self.assertEqual(su.execute("SELECT run_count FROM schema_migrations WHERE filename = %s", (FWD.name,)).fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()
