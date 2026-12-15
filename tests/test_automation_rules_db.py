"""自动化 A 期 R2：提醒类规则的库表（迁移 99zzd-automation-rules，docs/platform-plan/自动化A期-提醒类.md §3.1、§11.2 R2）。

① 文件形状、compose 挂载；② 连跑两遍不变、正迁 → 反向（数据进备份、开着的 ur_ 告警恢复）→ 再正迁；
③ 授权白名单：新表 / 新函数的全部授权逐项等于期望；④ 版本不可变、别的规则 / 别的站的版本挂不上；
⑤ 没发布过的规则 newco_api 能真删（名字能再用、回放任务跟着删），发布过的删不掉；
⑥ auto_rule_disable：恢复本规则开着的告警、写运行记录、清状态、转停用；不动别的规则；站不对 / 没启用 / 没原因不改任何东西；
⑦ 停用和规则线程按站互斥。
库用例要 TEST_DB_DSN；除 ⑦ 外都在 force_rollback 的事务里跑。
"""
import os
import unittest
from pathlib import Path

from tests.test_profile_import_migration_db import strip_tx

DSN = os.environ.get("TEST_DB_DSN")
ROOT = Path(__file__).resolve().parents[1]
NAME = "99zzd-automation-rules.sql"
FWD, RB = ROOT / "deploy/db/init" / NAME, ROOT / "deploy/db/rollback" / NAME
TABLES = ["auto_rule", "auto_rule_version", "auto_rule_state", "auto_rule_run", "auto_heartbeat", "auto_job", "cn_calendar", "auto_calendar_day"]
FUNCS = ["auto_rule_disable", "auto_rule_version_guard"]


class FileTest(unittest.TestCase):
    def test_shape(self):
        fwd, rb = FWD.read_text(encoding="utf-8"), RB.read_text(encoding="utf-8")
        for sql in (fwd, rb):
            self.assertRegex(sql, r"(?s)\nBEGIN;\nSET LOCAL lock_timeout = '5s';.*?\nLOCK TABLE alarm, station, users IN .*\nCOMMIT;\n$")
        self.assertGreater(NAME.encode(), b"99zzc-model-submission.sql")
        self.assertTrue(rb.rstrip().endswith(f"DELETE FROM schema_migrations WHERE filename = '{NAME}';\nCOMMIT;"))
        self.assertIn(f"./deploy/db/init/{NAME}:/docker-entrypoint-initdb.d/{NAME}:ro", (ROOT / "compose.yaml").read_text(encoding="utf-8"))

    def test_station_lock_same_as_diag(self):
        from newco.diag_task import ALARM_STATION_LOCK
        self.assertIn(f"pg_advisory_xact_lock({ALARM_STATION_LOCK}, p_station::int)", FWD.read_text(encoding="utf-8"))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class RulesDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg, cls.E = psycopg, psycopg.errors
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)

    def setUp(self):
        self.enterContext(self.su.transaction(force_rollback=True))
        self.sid, self.tenant = self.q("SELECT id, tenant_id FROM station WHERE code = 'st-demo-01'")
        self.other, self.other_tenant = self.q("SELECT id, tenant_id FROM station WHERE id <> %s ORDER BY id LIMIT 1", self.sid)
        self.admin = self.q("SELECT id FROM users WHERE login = 'platform-admin'")[0]

    def q(self, sql, *a):
        return self.su.execute(sql, a).fetchone()

    def denied(self, role, sql, *a, err=None):
        """以 role（None = 超级用户）执行，断言报错。用保存点，不影响外层事务。"""
        with self.assertRaises(err or self.E.InsufficientPrivilege, msg=sql), self.su.transaction():
            if role:
                self.su.execute(f"SET LOCAL ROLE {role}")
            self.su.execute(sql, a)

    def api(self, sql, *a):
        """以 newco_api 执行，返回影响的行数或第一列。"""
        with self.su.transaction():
            self.su.execute("SET LOCAL ROLE newco_api")
            cur = self.su.execute(sql, a)
            out = cur.fetchone()[0] if cur.description else cur.rowcount
            self.su.execute("RESET ROLE")   # SET LOCAL 在保存点释放后仍有效
            return out

    def rule(self, name="zz 规则", sid=None, tenant=None):
        return self.api("INSERT INTO auto_rule (tenant_id, station_id, name, draft, created_by) VALUES (%s, %s, %s, '{}', %s) RETURNING id",
                        tenant or self.tenant, sid or self.sid, name, self.admin)

    def version(self, rid, seq=1, sid=None, **kw):
        row = {"rule_id": rid, "station_id": sid or self.sid, "seq": seq, "content": "{}", "sentence": "zz", **kw}
        return self.api(f"INSERT INTO auto_rule_version ({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))}) RETURNING id", *row.values())

    def published(self, name="zz 规则", **kw):
        rid = self.rule(name, **kw)
        vid = self.version(rid, sid=kw.get("sid"))
        self.assertEqual(self.api("UPDATE auto_rule SET status = 'enabled', published_id = %s, draft = NULL WHERE id = %s", vid, rid), 1)
        return rid, vid

    def alarm(self, rid, subject="zz-1"):
        return self.q("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at) "
                      "VALUES (%s, %s, %s, %s, 'warning', 'zz', now()) RETURNING id", self.tenant, self.sid, f"ur_{rid}", subject)[0]

    # ---------- ② ----------
    SHAPE = """SELECT (SELECT string_agg(table_name || '.' || column_name || ':' || data_type || ':' || is_nullable || ':' || coalesce(column_default, ''), ','
                              ORDER BY table_name, column_name) FROM information_schema.columns WHERE table_name = ANY(%(t)s)),
                      (SELECT string_agg(indexdef, ',' ORDER BY indexname) FROM pg_indexes WHERE tablename = ANY(%(t)s)),
                      (SELECT string_agg(conrelid::regclass || ':' || conname || ':' || pg_get_constraintdef(oid), ',' ORDER BY conrelid::regclass::text, conname)
                         FROM pg_constraint WHERE conrelid::regclass::text = ANY(%(t)s)),
                      (SELECT string_agg(tgname, ',' ORDER BY tgname) FROM pg_trigger WHERE NOT tgisinternal AND tgrelid::regclass::text = ANY(%(t)s))"""

    def shape(self):
        return self.su.execute(self.SHAPE, {"t": TABLES}).fetchone(), self.grants()

    def test_rerun_rollback_and_reapply(self):
        self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL)")
        fwd, rb = (strip_tx(p.read_text(encoding="utf-8")) for p in (FWD, RB))
        after = self.shape()
        rid, _ = self.published()
        aid = self.alarm(rid)
        self.su.execute(fwd)
        self.su.execute(fwd)
        self.assertEqual(self.shape(), after)
        self.assertEqual(self.q("SELECT status FROM auto_rule WHERE id = %s", rid)[0], "enabled")   # 重跑不动数据
        self.su.execute("INSERT INTO schema_migrations VALUES (%s, 'x') ON CONFLICT DO NOTHING", (NAME,))
        self.su.execute(rb)
        for t in TABLES:
            self.assertIsNone(self.q("SELECT to_regclass(%s)", t)[0], t)
        self.assertEqual(self.q("SELECT count(*) FROM pg_proc WHERE proname = ANY(%s)", FUNCS)[0], 0)
        self.assertEqual(self.q("SELECT (SELECT count(*) FROM auto_rule_backup_99zzd), (SELECT count(*) FROM auto_rule_version_backup_99zzd)"), (1, 1))
        self.assertTrue(self.q("SELECT ended_at IS NOT NULL FROM alarm WHERE id = %s", aid)[0])
        self.assertEqual(self.q("SELECT count(*) FROM schema_migrations WHERE filename = %s", NAME)[0], 0)
        self.su.execute(fwd)
        self.assertEqual(self.shape(), after)
        with self.assertRaises(self.E.DuplicateTable), self.su.transaction():   # 旧备份表还在：整个中止
            self.su.execute(rb)

    # ---------- ③ ----------
    def grants(self):
        return set(self.su.execute("""
            SELECT c.relname, coalesce(r.rolname, 'PUBLIC'), a.privilege_type FROM pg_class c CROSS JOIN aclexplode(c.relacl) a
              LEFT JOIN pg_roles r ON r.oid = a.grantee WHERE a.grantee <> c.relowner AND c.relname = ANY(%(rels)s)
            UNION ALL
            SELECT c.relname || '.' || t.attname, coalesce(r.rolname, 'PUBLIC'), a.privilege_type FROM pg_attribute t JOIN pg_class c ON c.oid = t.attrelid
              CROSS JOIN aclexplode(t.attacl) a LEFT JOIN pg_roles r ON r.oid = a.grantee WHERE c.relname = ANY(%(rels)s)
            UNION ALL
            SELECT p.proname || '()', coalesce(r.rolname, 'PUBLIC'), a.privilege_type FROM pg_proc p CROSS JOIN aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
              LEFT JOIN pg_roles r ON r.oid = a.grantee WHERE a.grantee <> p.proowner AND p.proname = ANY(%(f)s)""",
            {"rels": TABLES + [f"{t}_id_seq" for t in TABLES], "f": FUNCS}).fetchall())

    def test_grants_whitelist(self):
        want = set()

        def add(role, rel, privs, cols=""):
            want.update((f"{rel}.{c}" if c else rel, role, p) for c in (cols.split() or [""]) for p in privs.split())
        api, auto = "newco_api", "newco_auto"
        add(api, "auto_rule", "SELECT INSERT DELETE")
        add(api, "auto_rule", "UPDATE", "name status published_id draft draft_rev draft_base_id draft_by draft_at disabled_reason disabled_by disabled_at")
        add(api, "auto_rule_version", "SELECT INSERT")
        for t in ("auto_rule_state", "auto_rule_run", "auto_heartbeat", "cn_calendar"):
            add(api, t, "SELECT")
        add(api, "auto_job", "SELECT")
        add(api, "auto_job", "INSERT", "rule_id station_id source version_id content t0 t1 requested_by")
        add(api, "auto_job", "UPDATE", "status")
        add(api, "auto_calendar_day", "SELECT INSERT DELETE")
        add(api, "auto_calendar_day", "UPDATE", "kind note")
        for t in ("auto_rule", "auto_rule_version", "auto_job"):
            add(api, f"{t}_id_seq", "USAGE")
        add(api, "auto_rule_disable()", "EXECUTE")
        for t in ("auto_rule", "auto_rule_version", "cn_calendar", "auto_calendar_day"):
            add(auto, t, "SELECT")
        add(auto, "auto_rule_state", "SELECT INSERT UPDATE DELETE")
        add(auto, "auto_rule_run", "SELECT INSERT DELETE")
        add(auto, "auto_heartbeat", "SELECT INSERT UPDATE")
        add(auto, "auto_job", "SELECT DELETE")
        add(auto, "auto_job", "UPDATE", "status progress result error started_at finished_at lease_until")
        add(auto, "auto_rule_run_id_seq", "USAGE")
        got = self.grants()
        self.assertEqual((sorted(got - want), sorted(want - got)), ([], []), "（多出来的, 缺的）")

    def test_api_cannot_write_state_or_run(self):
        rid, vid = self.published()
        self.denied("newco_api", "INSERT INTO auto_rule_state (rule_id, subject, version_id, phase, last_eval_at) VALUES (%s, '', %s, 'idle', now())", rid, vid)
        self.denied("newco_api", "INSERT INTO auto_rule_run (rule_id, version_id, station_id, kind) VALUES (%s, %s, %s, 'fired')", rid, vid, self.sid)
        self.denied("newco_api", "DELETE FROM auto_rule_state")
        self.denied("newco_api", "UPDATE auto_rule SET station_id = %s WHERE id = %s", self.other, rid)
        self.denied("newco_auto", "UPDATE auto_rule SET status = 'disabled' WHERE id = %s", rid)

    # ---------- ④ ----------
    def test_versions_immutable_and_bound(self):
        rid, vid = self.published()
        for sql in ("UPDATE auto_rule_version SET note = 'x' WHERE id = %s", "DELETE FROM auto_rule_version WHERE id = %s"):
            self.denied(None, sql, vid, err=self.E.CheckViolation)
        r2, v2 = self.published("zz 另一条")
        r3, v3 = self.published("zz 规则", sid=self.other, tenant=self.other_tenant)   # 别的站可以重名
        FK = self.E.ForeignKeyViolation
        for v in (v2, v3):
            self.denied("newco_api", "UPDATE auto_rule SET published_id = %s WHERE id = %s", v, rid, err=FK)
            self.denied("newco_api", "UPDATE auto_rule SET draft_base_id = %s WHERE id = %s", v, rid, err=FK)
        with self.assertRaises(FK), self.su.transaction():
            self.version(rid, seq=2, rollback_of=v2)
        with self.assertRaises(FK), self.su.transaction():   # 版本的站必须是规则的站
            self.version(rid, seq=2, sid=self.other)
        self.denied(None, "INSERT INTO auto_rule_run (rule_id, version_id, station_id, kind) VALUES (%s, %s, %s, 'fired')", rid, vid, self.other, err=FK)

    def test_rule_checks(self):
        rid, _ = self.published()
        self.denied("newco_api", "INSERT INTO auto_rule (tenant_id, station_id, name, draft) VALUES (%s, %s, 'zz 规则', '{}')",
                    self.tenant, self.sid, err=self.E.UniqueViolation)
        for sql in ("UPDATE auto_rule SET status = 'draft' WHERE id = %s", "UPDATE auto_rule SET status = 'disabled' WHERE id = %s",
                    "UPDATE auto_rule SET disabled_reason = 'x' WHERE id = %s", "UPDATE auto_rule SET name = ' ' WHERE id = %s"):
            self.denied("newco_api", sql, rid, err=self.E.CheckViolation)
        new = self.rule("zz 草稿")
        for sql in ("UPDATE auto_rule SET status = 'enabled' WHERE id = %s", "UPDATE auto_rule SET draft = NULL WHERE id = %s"):
            self.denied("newco_api", sql, new, err=self.E.CheckViolation)
        self.denied("newco_api", "INSERT INTO auto_rule (tenant_id, station_id, name, draft, kind) VALUES (%s, %s, 'zz 控制', '{}', 'control')",
                    self.tenant, self.sid, err=self.E.CheckViolation)

    # ---------- ⑤ ----------
    def test_delete_only_never_published(self):
        rid = self.rule()
        self.api("INSERT INTO auto_job (rule_id, station_id, source, content, t0, t1) VALUES (%s, %s, 'draft', '{}', now() - interval '1 day', now())", rid, self.sid)
        self.assertEqual(self.api("DELETE FROM auto_rule WHERE id = %s", rid), 1)
        self.assertEqual(self.q("SELECT count(*) FROM auto_job WHERE rule_id = %s", rid)[0], 0)
        rid, _ = self.published()   # 名字能再用
        self.denied("newco_api", "DELETE FROM auto_rule WHERE id = %s", rid, err=self.E.ForeignKeyViolation)
        self.api("SELECT auto_rule_disable(%s, %s, %s, 'zz')", self.sid, rid, self.admin)
        self.denied("newco_api", "DELETE FROM auto_rule WHERE id = %s", rid, err=self.E.ForeignKeyViolation)   # 停用了也不行

    # ---------- ⑥ ----------
    def test_disable(self):
        rid, vid = self.published()
        other, _ = self.published("zz 另一条")
        a1, a2, b = self.alarm(rid, "zz-1"), self.alarm(rid, "zz-2"), self.alarm(other)
        with self.su.transaction():
            self.su.execute("SET LOCAL ROLE newco_auto")
            for r, v in ((rid, vid), (other, self.q("SELECT published_id FROM auto_rule WHERE id = %s", other)[0])):
                self.su.execute("INSERT INTO auto_rule_state (rule_id, subject, version_id, phase, last_eval_at) VALUES (%s, 'zz-1', %s, 'active', now())", (r, v))
            self.su.execute("RESET ROLE")
        disable = "SELECT auto_rule_disable(%s, %s, %s, %s)"
        # 站不对 / 没原因 / 原因过长：报错，什么都没改
        self.denied("newco_api", disable, self.other, rid, self.admin, "检修", err=self.E.ObjectNotInPrerequisiteState)
        for reason in ("", None, "长" * 201):
            self.denied("newco_api", disable, self.sid, rid, self.admin, reason, err=self.E.CheckViolation)
        self.assertEqual(self.q("SELECT count(*) FROM alarm WHERE id IN (%s, %s) AND ended_at IS NULL", a1, a2)[0], 2)
        self.assertEqual(self.api(disable, self.sid, rid, self.admin, "检修"), 2)
        self.assertEqual(self.su.execute("SELECT id, ended_at IS NULL FROM alarm WHERE id = ANY(%s) ORDER BY id", ([a1, a2, b],)).fetchall(),
                         [(a1, False), (a2, False), (b, True)])
        self.assertEqual(self.su.execute("SELECT alarm_id, subject, kind, version_id, detail FROM auto_rule_run WHERE rule_id = %s ORDER BY alarm_id", (rid,)).fetchall(),
                         [(a1, "zz-1", "disabled", vid, {"reason": "检修"}), (a2, "zz-2", "disabled", vid, {"reason": "检修"})])
        self.assertEqual([r[0] for r in self.su.execute("SELECT rule_id FROM auto_rule_state WHERE rule_id IN (%s, %s)", (rid, other))], [other])
        self.assertEqual(self.q("SELECT status, disabled_reason, disabled_by, disabled_at IS NOT NULL, published_id FROM auto_rule WHERE id = %s", rid),
                         ("disabled", "检修", self.admin, True, vid))
        self.denied("newco_api", disable, self.sid, rid, self.admin, "再停一次", err=self.E.ObjectNotInPrerequisiteState)
        # 启用：清掉停用信息；没有开着的告警时停用也留一行记录
        self.api("UPDATE auto_rule SET status = 'enabled', disabled_reason = NULL, disabled_by = NULL, disabled_at = NULL WHERE id = %s", rid)
        self.assertEqual(self.api(disable, self.sid, rid, self.admin, "又停"), 0)
        self.assertEqual(self.q("SELECT alarm_id, subject FROM auto_rule_run WHERE rule_id = %s AND detail->>'reason' = '又停'", rid), (None, ""))

    # ---------- ⑦ ----------
    def test_disable_waits_for_station_lock(self):
        rid, _ = self.published()
        with self.psycopg.connect(DSN) as peer:   # 规则线程正在判这个站
            peer.execute("SELECT pg_advisory_xact_lock(7202, %s::int)", (self.sid,))
            with self.assertRaises(self.E.LockNotAvailable), self.su.transaction():
                self.su.execute("SET LOCAL lock_timeout = '200ms'")
                self.su.execute("SELECT auto_rule_disable(%s, %s, %s, 'zz')", (self.sid, rid, self.admin))
        self.assertEqual(self.api("SELECT auto_rule_disable(%s, %s, %s, 'zz')", self.sid, rid, self.admin), 0)


if __name__ == "__main__":
    unittest.main()
