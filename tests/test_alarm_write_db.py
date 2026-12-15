"""自动化 A 期 R1：open_alarms 排除 ur_ 告警 + 开 / 重开 / 恢复告警的公用 SQL（newco/alarm_write.py）的数据库测试。
没设 TEST_DB_DSN 时跳过（CI python-tests 有临时库）。

全部用例在一个不提交的事务里做（结束时回滚，不污染临时库）：Worker.run_alarms 用一个假连接池，交给它的是测试自己的连接，
它的 c.transaction() 落在外层未提交事务里成了保存点，最后整体回滚。"""
import os
import unittest
from contextlib import contextmanager
from unittest import mock

DSN = os.environ.get("TEST_DB_DSN")
STATION = "st-demo-01"
P = "zz_r1"   # 本文件写的内置规则名前缀；自动化规则用 ur_ 前缀


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AlarmWriteDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        with psycopg.connect(DSN, autocommit=True) as su:
            cls.sid, cls.tenant = su.execute("SELECT id, tenant_id FROM station WHERE code = %s", (STATION,)).fetchone()
            cls.admin_id = su.execute("SELECT id FROM users WHERE login = 'platform-admin'").fetchone()[0]
        cls.ctx = {"id": cls.sid, "tenant": cls.tenant}

    @contextmanager
    def tx(self):
        """不提交的事务（结束回滚），以 newco_api 身份（同 api 进程里的评估线程）。"""
        c = self.psycopg.connect(DSN)
        try:
            c.execute("SET ROLE newco_api")
            yield c
        finally:
            c.rollback()
            c.close()

    def ins(self, c, rule, subj="zz", ended=None):
        return c.execute("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at, ended_at, module) "
                         f"VALUES (%s, %s, %s, %s, 'warning', 'zz-r1', now() - interval '5 minutes', {ended or 'NULL'}, %s) "
                         "RETURNING id",
                         (self.tenant, self.sid, rule, subj, "automation" if rule.startswith("ur_") else "aircomp")).fetchone()[0]

    def ended(self, c, aid):
        return c.execute("SELECT ended_at FROM alarm WHERE id = %s", (aid,)).fetchone()[0]

    def a(self, sev="warning", title="zz-r1"):
        return {"severity": sev, "title": title, "desc": "d", "value": 1.0, "threshold": 0.5}

    # ---------- open_alarms ----------
    def test_open_alarms_excludes_ur(self):
        from newco.diag_task import open_alarms
        with self.tx() as c:
            ur = self.ins(c, "ur_1")
            ur2 = self.ins(c, "ur_25", subj="")
            mine = self.ins(c, P + "_mine")
            urx = self.ins(c, "urx1")          # 只排除字面的「ur_」：LIKE 里 _ 不转义的话这条也会被排掉
            ext = self.ins(c, "config_push_failed", subj="gw")
            got = set(open_alarms(c, self.ctx).values())
            self.assertIn(mine, got)
            self.assertIn(urx, got)
            self.assertNotIn(ur, got)
            self.assertNotIn(ur2, got)
            self.assertNotIn(ext, got)         # EXTERNAL_RULES 照旧排除

    def test_run_alarms_keeps_ur_open_past_clear_after(self):
        """完整的两轮 Worker.run_alarms，第二轮时钟比第一轮晚 120 秒（> clear_after_s 30 秒）：
        对照告警（本线程不判的内置规则名）被恢复，ur_1 仍未恢复、updated_at 也没被碰。"""
        from newco import diag_task as DT
        with self.tx() as c:
            c.execute("SELECT 1")   # 先开事务：run_alarms 里的 c.transaction() 成为保存点，最后整体回滚
            ur = self.ins(c, "ur_1", subj="")
            ctl = self.ins(c, P + "_ctl")
            c.execute("UPDATE alarm SET updated_at = now() - interval '5 minutes' WHERE id = %s", (ur,))   # 事务内 now() 不变：往前拨才测得出「没被碰」
            before = c.execute("SELECT updated_at, ended_at FROM alarm WHERE id = %s", (ur,)).fetchone()
            pool = mock.MagicMock()
            pool.connection.return_value.__enter__.return_value = c
            pool.connection.return_value.__exit__.return_value = False
            w = DT.Worker(pool, stations=[(self.tenant, STATION)])
            w.rule_source = mock.MagicMock()
            w.rule_source.snapshot.return_value = (DT.load_yaml("alarm-rules.yaml"), True)
            clock = [1000.0]
            with mock.patch.object(DT._time, "monotonic", side_effect=lambda: clock[0]):
                w.run_alarms()
                self.assertIsNone(self.ended(c, ctl))      # 第一轮：还没满 30 秒
                clock[0] += 120
                w.run_alarms()
            self.assertIsNotNone(self.ended(c, ctl))       # 对照：这一轮确实跑到了恢复那一步
            self.assertEqual(c.execute("SELECT updated_at, ended_at FROM alarm WHERE id = %s", (ur,)).fetchone(), before)
            self.assertNotIn(("ur_1", ""), w.last_true[(self.tenant, STATION)])

    # ---------- open_or_reopen / clear ----------
    def test_open_then_clear(self):
        from newco import alarm_write as AW
        with self.tx() as c:
            self.assertEqual(AW.open_or_reopen(c, self.ctx, "ur_3", "", self.a(), 600, "automation"), "open")
            row = c.execute("SELECT id, module, severity, title, descr, value, threshold, prev_alarm_id, ended_at "
                            "FROM alarm WHERE rule = 'ur_3' AND station_id = %s", (self.sid,)).fetchone()
            self.assertEqual(row[1:], ("automation", "warning", "zz-r1", "d", 1.0, 0.5, None, None))
            AW.clear(c, row[0])
            self.assertIsNotNone(self.ended(c, row[0]))
            self.assertEqual(c.execute("SELECT kind FROM alarm_event WHERE alarm_id = %s ORDER BY at, id", (row[0],)).fetchall(),
                             [("triggered",), ("recovered",)])

    def test_reopen_within_merge_window(self):
        from newco import alarm_write as AW
        with self.tx() as c:
            AW.open_or_reopen(c, self.ctx, "ur_4", "m1", self.a(), 600, "automation")
            aid = c.execute("SELECT id FROM alarm WHERE rule = 'ur_4'").fetchone()[0]
            AW.clear(c, aid)
            self.assertEqual(AW.open_or_reopen(c, self.ctx, "ur_4", "m1", self.a("critical", "t2"), 600, "automation"), "reopen")
            self.assertEqual(c.execute("SELECT count(*) FROM alarm WHERE rule = 'ur_4'").fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT ended_at, severity, title, repeat_count FROM alarm WHERE id = %s", (aid,)).fetchone(),
                             (None, "critical", "t2", 1))

    def test_no_reopen_outside_window_or_window_zero(self):
        from newco import alarm_write as AW
        with self.tx() as c:
            old = self.ins(c, "ur_5", ended="now() - interval '11 minutes'")
            self.assertEqual(AW.open_or_reopen(c, self.ctx, "ur_5", "zz", self.a(), 600, "automation"), "open")
            new = c.execute("SELECT id, prev_alarm_id FROM alarm WHERE rule = 'ur_5' AND ended_at IS NULL").fetchone()
            self.assertNotEqual(new[0], old)
            self.assertIsNone(new[1])
            AW.clear(c, new[0])
            self.assertEqual(AW.open_or_reopen(c, self.ctx, "ur_5", "zz", self.a(), 0, "automation"), "open")   # 0 = 不合并
            self.assertEqual(c.execute("SELECT count(*) FROM alarm WHERE rule = 'ur_5'").fetchone()[0], 3)

    def test_manual_closed_new_row_with_prev(self):
        from newco import alarm_write as AW
        with self.tx() as c:
            AW.open_or_reopen(c, self.ctx, "ur_6", "zz", self.a(), 600, "automation")
            old = c.execute("SELECT id FROM alarm WHERE rule = 'ur_6'").fetchone()[0]
            AW.clear(c, old)
            c.execute("UPDATE alarm SET closed_at = now(), close_reason = 'fixed', closed_by = %s WHERE id = %s",
                      (self.admin_id, old))
            self.assertEqual(AW.open_or_reopen(c, self.ctx, "ur_6", "zz", self.a(), 600, "automation"), "open")
            new = c.execute("SELECT id, prev_alarm_id, module FROM alarm WHERE rule = 'ur_6' AND ended_at IS NULL").fetchone()
            self.assertNotEqual(new[0], old)
            self.assertEqual(new[1:], (old, "automation"))
            self.assertEqual(c.execute("SELECT closed_at IS NOT NULL, close_reason, ended_at IS NOT NULL FROM alarm WHERE id = %s",
                                       (old,)).fetchone(), (True, "fixed", True))

    def test_apply_alarms_same_rows_as_before(self):
        """apply_alarms 改调公用函数后：开（module 取规则的 _module）、重开、恢复与搬家前同样的行和动作日志。"""
        from newco.diag_task import apply_alarms
        rule, k = P + "_ap", (P + "_ap", "zz")
        with self.tx() as c:
            def fire():
                return apply_alarms(c, self.ctx, {k: self.a()}, {}, {}, 10_000.0, rules={rule: {"min_duration_s": 0,
                                    "_module": "chiller"}}, first_true={k: 0.0}, merge_window_s=600)
            self.assertEqual(fire(), [f"open {rule}/zz"])
            aid = c.execute("SELECT id FROM alarm WHERE rule = %s", (rule,)).fetchone()[0]
            self.assertEqual(c.execute("SELECT module FROM alarm WHERE id = %s", (aid,)).fetchone()[0], "chiller")
            self.assertEqual(apply_alarms(c, self.ctx, {}, {k: aid}, {}, 10_000.0, rules={}, first_true={}), [f"clear {rule}/zz"])
            self.assertEqual(fire(), [f"reopen {rule}/zz"])
            self.assertEqual(c.execute("SELECT count(*) FROM alarm WHERE rule = %s", (rule,)).fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
