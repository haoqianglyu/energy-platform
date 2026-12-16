"""二期第 17 段 PR-A：通知库表和入队触发器（99ze / 99zf）的数据库测试。编号对应方案 s17-design.md §2.7 的验收 1–10
（11 = test_alarm_lifecycle_db / test_admin_alarms_db / test_alarms_page_db 不改就过）。没设 TEST_DB_DSN 时跳过（CI python-tests 有临时库）。

大部分用例在一个不提交的事务里做（结束回滚；同一事务里 now() 不变，合并窗口按 now() 判）；迁移重跑、接口指派要提交，
用 zz_s17a 前缀的规则名，结束时删掉（alarm_event / notify_task / notification 随 alarm 级联删）。"""
import os
import shutil
import subprocess
import unittest
from contextlib import contextmanager
from pathlib import Path

DSN = os.environ.get("TEST_DB_DSN")
INIT = Path(__file__).resolve().parent.parent / "deploy" / "db" / "init"
MIG, MIG_IDX, MIG_LEVEL = INIT / "99ze-notify.sql", INIT / "99zf-notify-idx.sql", INIT / "99zb-alarm-rules.sql"
MIG_ZZ = INIT / "99zz-notify-channels.sql"   # 自动化 A 期 N1：收回 newco_api 的写权限
P = "zz_s17a"   # 本文件写的告警规则名前缀


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class NotifyDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.sid, cls.tenant = cls.su.execute("SELECT id, tenant_id FROM station WHERE code = 'st-demo-01'").fetchone()
        cls.admin_id = cls.su.execute("SELECT id FROM users WHERE login = 'platform-admin'").fetchone()[0]
        cls.clean()

    @classmethod
    def tearDownClass(cls):
        cls.clean()
        cls.su.close()

    @classmethod
    def clean(cls):
        cls.su.execute("DELETE FROM alarm WHERE rule LIKE %s", (P + "%",))
        cls.su.execute("DELETE FROM maintenance_window WHERE reason = 'zz-s17a'")

    # ---------- 工具 ----------
    @contextmanager
    def tx(self):
        """不提交的事务（结束回滚）。默认超级用户；评估路径在里面 SET ROLE newco_api。"""
        c = self.psycopg.connect(DSN)
        try:
            yield c
        finally:
            c.rollback()
            c.close()

    def psql(self, path):
        exe = shutil.which("psql")
        if not exe:
            if os.environ.get("CI"):
                raise RuntimeError("CI 里有 TEST_DB_DSN 但找不到 psql")
            self.skipTest("没有 psql")
        r = subprocess.run([exe, DSN, "-X", "-q", "-v", "ON_ERROR_STOP=1", "-f", str(path)], capture_output=True, text=True,
                           env={**os.environ, "PGCLIENTENCODING": "UTF8"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def fire(self, c, rule, sev="warning", subj="zz"):
        """真调 apply_alarms 开 / 重开一条（同评估线程）。"""
        from newco.diag_task import apply_alarms
        k = (rule, subj)
        return apply_alarms(c, {"id": self.sid, "tenant": self.tenant},
                            {k: {"severity": sev, "title": "zz-s17a", "desc": "d", "value": 1.0, "threshold": 0.5}},
                            {}, {}, 10_000.0, rules={rule: {"min_duration_s": 0, "_module": "aircomp"}}, first_true={k: 0.0},
                            merge_window_s=600)

    def clear(self, c, rule, subj="zz"):
        from newco.diag_task import apply_alarms
        aid = self.open_id(c, rule, subj)
        self.assertEqual(apply_alarms(c, {"id": self.sid, "tenant": self.tenant}, {}, {(rule, subj): aid}, {}, 10_000.0,
                                      rules={}, first_true={}), [f"clear {rule}/{subj}"])
        return aid

    def open_id(self, c, rule, subj="zz"):
        return c.execute("SELECT id FROM alarm WHERE rule = %s AND subject = %s AND ended_at IS NULL", (rule, subj)).fetchone()[0]

    def ins(self, c, rule, sev="warning", subj="zz"):
        return c.execute("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at) "
                         "VALUES (%s, %s, %s, %s, %s, 'zz-s17a', now()) RETURNING id",
                         (self.tenant, self.sid, rule, subj, sev)).fetchone()[0]

    def win(self, c):
        return c.execute("INSERT INTO maintenance_window (tenant_id, station_id, starts_at, ends_at, planned_ends_at, reason, "
                         "created_by, created_by_login) VALUES (%s, %s, now() - interval '1 hour', now() + interval '1 hour', "
                         "now() + interval '1 hour', 'zz-s17a', %s, 'platform-admin') RETURNING id",
                         (self.tenant, self.sid, self.admin_id)).fetchone()[0]

    def end_win(self, c, wid):
        c.execute("UPDATE maintenance_window SET ends_at = now(), ended_early_at = now() WHERE id = %s", (wid,))

    def tasks(self, c, aid):
        """该告警的任务：[(kind, 对应事件的 kind)]，按 id。"""
        return c.execute("SELECT t.kind, e.kind FROM notify_task t LEFT JOIN alarm_event e ON e.id = t.event_id "
                         "WHERE t.alarm_id = %s ORDER BY t.id", (aid,)).fetchall()

    def kinds(self, c, aid):
        return [r[0] for r in c.execute("SELECT kind FROM alarm_event WHERE alarm_id = %s ORDER BY at, id", (aid,)).fetchall()]

    def schema_state(self):
        su = self.su
        return (su.execute("SELECT severity, notify, escalate_min, notify_roles, auto_close, notify_recovery FROM alarm_level "
                           "ORDER BY severity").fetchall(),
                su.execute("SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid IN "
                           "('alarm_level'::regclass, 'notify_task'::regclass, 'notification'::regclass) ORDER BY 1").fetchall(),
                su.execute("SELECT tgrelid::regclass::text, tgname, tgenabled FROM pg_trigger WHERE NOT tgisinternal AND tgrelid IN "
                           "('alarm_level'::regclass, 'alarm_event'::regclass) ORDER BY 2").fetchall(),
                su.execute("SELECT c.relname, i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE i.indrelid IN "
                           "('alarm'::regclass, 'notify_task'::regclass, 'notification'::regclass) ORDER BY 1").fetchall(),
                su.execute("SELECT (SELECT count(*) FROM notify_task), (SELECT count(*) FROM notification)").fetchone())

    # ---------- 1. 迁移幂等、notify_roles 修正、notify_recovery 不被覆盖 ----------
    def test_01_migrations_twice(self):
        su, E = self.su, self.psycopg.errors
        orig = su.execute("SELECT notify_roles, notify_recovery, severity FROM alarm_level").fetchall()
        try:
            self.psql(MIG)
            self.psql(MIG_IDX)
            s1 = self.schema_state()
            self.psql(MIG)
            self.psql(MIG_IDX)
            self.assertEqual(self.schema_state(), s1)
            levels = {r[0]: r[1:] for r in su.execute("SELECT severity, notify_roles, notify_recovery FROM alarm_level")}
            self.assertEqual(levels, {"critical": (["site_manager", "operator"], True), "warning": (["site_manager", "operator"], False),
                                      "info": ([], False)})
            idx = dict(su.execute("SELECT c.relname, i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                                  "WHERE c.relname IN ('alarm_prev_idx', 'alarm_assignee_idx')"))
            self.assertEqual(idx, {"alarm_prev_idx": True, "alarm_assignee_idx": True})
            # 旧值（99zb 的种子 admin）被换掉；约束随后建回
            su.execute("ALTER TABLE alarm_level DROP CONSTRAINT alarm_level_roles_chk")
            su.execute("UPDATE alarm_level SET notify_roles = '{admin,operator}', notify_recovery = NOT notify_recovery "
                       "WHERE severity IN ('warning', 'critical')")
            self.psql(MIG)
            self.assertEqual(su.execute("SELECT severity, notify_roles, notify_recovery FROM alarm_level WHERE severity <> 'info' "
                                        "ORDER BY 1").fetchall(),   # notify_recovery 改过的值重跑不覆盖
                             [("critical", ["site_manager", "operator"], False), ("warning", ["site_manager", "operator"], True)])
            # 99zb 被级联重跑：种子 INSERT 仍带 admin，CHECK 不能让它报错；已有行不变
            self.psql(MIG_LEVEL)
            self.assertEqual(su.execute("SELECT notify_roles FROM alarm_level WHERE severity = 'critical'").fetchone()[0],
                             ["site_manager", "operator"])
            for sql in ("UPDATE alarm_level SET notify_roles = '{admin}' WHERE severity = 'warning'",
                        "UPDATE alarm_level SET notify_roles = '{viewer}' WHERE severity = 'warning'",
                        "UPDATE alarm_level SET escalate_min = '{0}' WHERE severity = 'critical'",
                        "UPDATE alarm_level SET escalate_min = '{1441}' WHERE severity = 'critical'",
                        "UPDATE alarm_level SET escalate_min = '{1,2,3,4}' WHERE severity = 'critical'"):
                with self.assertRaises(E.CheckViolation, msg=sql):
                    su.execute(sql)
        finally:
            for r in orig:
                su.execute("UPDATE alarm_level SET notify_roles = %s, notify_recovery = %s WHERE severity = %s", r)

    # ---------- 2. 和告警写入同一事务 ----------
    def test_02_same_transaction(self):
        rule = P + "_tx"
        with self.tx() as c:
            c.execute("SET ROLE newco_api")
            self.assertEqual(self.fire(c, rule), [f"open {rule}/zz"])
            aid = self.open_id(c, rule)
            self.assertEqual(self.tasks(c, aid), [("triggered", "triggered")])
            self.assertEqual(c.execute("SELECT station_id, level, status, due_at <= now(), attempts FROM notify_task "
                                       "WHERE alarm_id = %s", (aid,)).fetchone(), (self.sid, 0, "pending", True, 0))
        for t in ("alarm", "alarm_event", "notify_task"):   # 回滚后三张表都没有
            col = "id" if t == "alarm" else "alarm_id"
            self.assertEqual(self.su.execute(f"SELECT count(*) FROM {t} WHERE {col} = %s", (aid,)).fetchone()[0], 0, t)

    # ---------- 3. 提示级、屏蔽、补种事件不入队 ----------
    def test_03_not_enqueued(self):
        with self.tx() as c:
            c.execute("SET ROLE newco_api")
            self.fire(c, P + "_info", "info")
            self.assertEqual(self.tasks(c, self.open_id(c, P + "_info")), [])
            c.execute("RESET ROLE")
            self.win(c)
            c.execute("SET ROLE newco_api")
            self.fire(c, P + "_sup", "critical")
            aid = self.clear(c, P + "_sup")
            self.assertEqual(self.kinds(c, aid), ["triggered", "suppressed", "recovered"])
            self.assertEqual(self.tasks(c, aid), [])   # 窗口内触发、恢复（严重级）都不入队
            c.execute("RESET ROLE")
            c.execute("DELETE FROM maintenance_window WHERE reason = 'zz-s17a'")
            aid = self.ins(c, P + "_bf", "critical")
            self.assertEqual(self.tasks(c, aid), [("triggered", "triggered")])
            eid = c.execute("INSERT INTO alarm_event (alarm_id, station_id, kind, detail) VALUES (%s, %s, 'reopened', "
                            "'{\"backfill\": true}') RETURNING id", (aid, self.sid)).fetchone()[0]   # 99zc ④ 补种的历史事件
            self.assertEqual(c.execute("SELECT count(*) FROM notify_task WHERE event_id = %s", (eid,)).fetchone()[0], 0)
            for kind in ("acked", "note", "closed", "notified", "escalated", "suppressed"):   # WHEN 之外的事件
                c.execute("INSERT INTO alarm_event (alarm_id, station_id, kind) VALUES (%s, %s, %s)", (aid, self.sid, kind))
            self.assertEqual(self.tasks(c, aid), [("triggered", "triggered")])

    # ---------- 4. 恢复、重开、解除屏蔽 ----------
    def test_04_recover_reopen_unsuppress(self):
        from newco.alarm_lifecycle import unsuppress_expired
        with self.tx() as c:
            c.execute("SET ROLE newco_api")
            self.fire(c, P + "_w")
            aid = self.clear(c, P + "_w")
            self.assertEqual(self.tasks(c, aid), [("triggered", "triggered")])   # 警告级恢复不入队
            self.fire(c, P + "_c", "critical")
            aid = self.clear(c, P + "_c")
            self.assertEqual(self.fire(c, P + "_c", "critical"), [f"reopen {P}_c/zz"])
            self.assertEqual([t[0] for t in self.tasks(c, aid)], ["triggered", "recovered", "reopened"])
            c.execute("RESET ROLE")
            wid = self.win(c)
            live = self.ins(c, P + "_u", "warning")
            c.execute("SET ROLE newco_api")
            self.assertEqual(self.tasks(c, live), [])
            c.execute("RESET ROLE")
            self.end_win(c, wid)
            c.execute("SET ROLE newco_api")
            self.assertGreaterEqual(unsuppress_expired(c, station_id=self.sid), 1)
            self.assertEqual(self.tasks(c, live), [("unsuppressed", "unsuppressed")])

    # ---------- 4b. 合并窗口内重开且屏蔽变化：只入队 reopened 一条 ----------
    def test_04b_reopen_with_suppression_change(self):
        with self.tx() as c:   # 出窗口：99zc 写 reopened + unsuppressed，只入队 reopened
            wid = self.win(c)
            c.execute("SET ROLE newco_api")
            self.fire(c, P + "_ro")
            aid = self.clear(c, P + "_ro")
            c.execute("RESET ROLE")
            self.end_win(c, wid)
            c.execute("SET ROLE newco_api")
            self.assertEqual(self.fire(c, P + "_ro"), [f"reopen {P}_ro/zz"])
            self.assertEqual(self.kinds(c, aid)[-2:], ["reopened", "unsuppressed"])
            self.assertEqual(self.tasks(c, aid), [("reopened", "reopened")])
        with self.tx() as c:   # 进窗口：reopened + suppressed，都不入队（只有最初的 triggered）
            c.execute("SET ROLE newco_api")
            self.fire(c, P + "_ri")
            aid = self.clear(c, P + "_ri")
            c.execute("RESET ROLE")
            self.win(c)
            c.execute("SET ROLE newco_api")
            self.fire(c, P + "_ri")
            self.assertEqual(self.kinds(c, aid)[-2:], ["reopened", "suppressed"])
            self.assertEqual(self.tasks(c, aid), [("triggered", "triggered")])

    # ---------- 5. 指派（走接口）入队；取消指派不入队 ----------
    def test_05_assign_via_api(self):
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth
        su = self.su
        op = su.execute("SELECT id FROM users WHERE login = 'demo-operator'").fetchone()[0]
        aid = self.ins(su, P + "_as")
        tok = auth.new_token()
        su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')",
                   (auth.token_hash(tok), self.admin_id))
        pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                              configure=lambda conn: conn.execute("SET ROLE newco_api"))
        orig, api.pool = api.pool, pool
        try:
            client = TestClient(api.app)
            for to in (op, None):
                r = client.post(f"/api/admin/alarms/{aid}/assign", json={"assignee_id": to}, cookies={auth.COOKIE: tok})
                self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(self.kinds(su, aid), ["triggered", "assigned", "assigned"])
            self.assertEqual(self.tasks(su, aid), [("triggered", "triggered"), ("assigned", "assigned")])
            self.assertEqual(su.execute("SELECT e.detail->>'to' FROM notify_task t JOIN alarm_event e ON e.id = t.event_id "
                                        "WHERE t.alarm_id = %s AND t.kind = 'assigned'", (aid,)).fetchone()[0], str(op))
        finally:
            api.pool = orig
            pool.close()
            su.execute("DELETE FROM auth_session WHERE token_hash = %s", (auth.token_hash(tok),))
            self.clean()

    # ---------- 6. 幂等 ----------
    def test_06_unique(self):
        E = self.psycopg.errors
        with self.tx() as c:
            aid = self.ins(c, P + "_uq")
            eid = c.execute("SELECT event_id FROM notify_task WHERE alarm_id = %s", (aid,)).fetchone()[0]
            with self.assertRaises(E.UniqueViolation), c.transaction():
                c.execute("INSERT INTO notify_task (alarm_id, station_id, event_id, kind) VALUES (%s, %s, %s, 'reopened')",
                          (aid, self.sid, eid))
            esc = "INSERT INTO notify_task (alarm_id, station_id, kind, level, due_at) VALUES (%s, %s, 'escalate', 1, now())"
            c.execute(esc + " ON CONFLICT DO NOTHING", (aid, self.sid))
            c.execute(esc + " ON CONFLICT DO NOTHING", (aid, self.sid))
            with self.assertRaises(E.UniqueViolation), c.transaction():
                c.execute(esc, (aid, self.sid))
            c.execute("INSERT INTO notify_task (alarm_id, station_id, kind, level) VALUES (%s, %s, 'escalate', 2)", (aid, self.sid))
            self.assertEqual([t[0] for t in self.tasks(c, aid)], ["triggered", "escalate", "escalate"])
            for bad in ("(%s, %s, NULL, 'triggered', 0)", "(%s, %s, NULL, 'escalate', 0)", "(%s, %s, 1, 'escalate', 3)"):
                with self.assertRaises(E.CheckViolation, msg=bad), c.transaction():
                    c.execute(f"INSERT INTO notify_task (alarm_id, station_id, event_id, kind, level) VALUES {bad}", (aid, self.sid))
            tid = c.execute("SELECT id FROM notify_task WHERE alarm_id = %s AND kind = 'triggered'", (aid,)).fetchone()[0]
            ins_n = ("INSERT INTO notification (user_id, task_id, alarm_id, station_id, kind, title) "
                     "VALUES (%s, %s, %s, %s, 'triggered', 'zz') ON CONFLICT DO NOTHING")
            c.execute(ins_n, (self.admin_id, tid, aid, self.sid))
            c.execute(ins_n, (self.admin_id, tid, aid, self.sid))   # 同一任务同一人只一条
            self.assertEqual(c.execute("SELECT count(*) FROM notification WHERE task_id = %s", (tid,)).fetchone()[0], 1)

    # ---------- 7. 99w / 99y 的函数（newco_configd 身份）----------
    def test_07_configd_functions(self):
        with self.tx() as c:
            gid = "zz-s17a-gw"
            c.execute("INSERT INTO gateway (id, tenant_id, station_id) VALUES (%s, %s, %s)", (gid, self.tenant, self.sid))
            cid = c.execute("INSERT INTO gateway_config (gateway_id, seq, cfg_version, content) VALUES (%s, 1, 'abcdefabcdef', '{}') "
                            "RETURNING id", (gid,)).fetchone()[0]
            pid = c.execute("INSERT INTO gateway_config_push (gateway_id, config_id, seq, status, initiator_role) "
                            "VALUES (%s, %s, 1, 'failed', 'platform') RETURNING id", (gid, cid)).fetchone()[0]
            c.execute("SET ROLE newco_configd")
            c.execute("SELECT raise_config_push_alarm(%s, 'x')", (pid,))
            c.execute("SELECT raise_config_push_alarm(%s, 'y')", (pid,))   # 重复 raise：不新建、不多出任务
            self.assertEqual(c.execute("SELECT record_gateway_ip(%s, '203.0.113.5', now())", (gid,)).fetchone()[0], "first")
            self.assertEqual(c.execute("SELECT record_gateway_ip(%s, '198.51.100.7', now())", (gid,)).fetchone()[0], "new_ip")
            self.assertEqual(c.execute("SELECT record_gateway_ip(%s, '198.51.100.7', now())", (gid,)).fetchone()[0], "seen")   # 同 IP 再报
            c.execute("RESET ROLE")
            # 网关一路的重复 raise（_raise_gateway_alarm 只给 SECURITY DEFINER 函数用，configd 不能直接调）：状态类冲突更新，不多出任务
            c.execute("SELECT _raise_gateway_alarm(%s, 'gateway_hw_serial_dup', 't', 'once')", (gid,))
            c.execute("SELECT _raise_gateway_alarm(%s, 'gateway_hw_serial_dup', 't', 'again')", (gid,))
            for rule in ("config_push_failed", "gateway_hw_serial_dup"):
                aid = c.execute("SELECT id FROM alarm WHERE rule = %s AND subject = %s AND ended_at IS NULL", (rule, gid)).fetchone()[0]
                self.assertEqual(self.tasks(c, aid), [("triggered", "triggered")], rule)
            # gateway_new_ip 是一次性事件（99zi）：插入即结束，只有触发任务，没有恢复任务
            aid = c.execute("SELECT id FROM alarm WHERE rule = 'gateway_new_ip' AND subject = %s AND ended_at = started_at",
                            (gid,)).fetchone()[0]
            self.assertEqual(self.tasks(c, aid), [("triggered", "triggered")])

    # ---------- 8. 触发器出错不挡告警（评估照常） ----------
    def test_08_enqueue_failure_isolated(self):
        for i, breaker in enumerate(("ALTER TABLE notify_task ADD CONSTRAINT zz_fail CHECK (false) NOT VALID",
                                     "ALTER TABLE notify_task RENAME TO zz_notify_task_off")):
            rule = f"{P}_f{i}"
            with self.tx() as c:
                notes = []
                c.add_notice_handler(lambda d: notes.append(d.message_primary))
                c.execute(breaker)
                c.execute("SET ROLE newco_api")
                self.assertEqual(self.fire(c, rule, "critical"), [f"open {rule}/zz"])   # 没有异常抛到 apply_alarms
                aid = self.clear(c, rule)
                self.assertEqual(self.kinds(c, aid), ["triggered", "recovered"])
                c.execute("RESET ROLE")
                if i == 0:   # 改名那种：表名 notify_task 已不存在，查不了；没有任务由下面 2 条 WARNING（每个事件一条）说明
                    self.assertEqual(self.tasks(c, aid), [])
                self.assertEqual(sum("notify_enqueue 失败" in n for n in notes), 2, notes)

    # ---------- 9. 删告警级联 ----------
    def test_09_cascade(self):
        with self.tx() as c:
            aid = self.ins(c, P + "_d")
            tid = c.execute("SELECT id FROM notify_task WHERE alarm_id = %s", (aid,)).fetchone()[0]
            c.execute("INSERT INTO notification (user_id, task_id, alarm_id, station_id, kind, title) VALUES (%s, %s, %s, %s, "
                      "'triggered', 'zz')", (self.admin_id, tid, aid, self.sid))
            c.execute("DELETE FROM alarm WHERE id = %s", (aid,))   # 模拟 backfill purge
            self.assertEqual(c.execute("SELECT (SELECT count(*) FROM notify_task WHERE alarm_id = %(a)s), "
                                       "(SELECT count(*) FROM notification WHERE alarm_id = %(a)s)", {"a": aid}).fetchone(), (0, 0))

    # ---------- 10. 授权 ----------
    def test_10_grants(self):
        E = self.psycopg.errors
        priv = "SELECT has_table_privilege(%s, %s, %s)"
        # 前面的用例单独重跑过 99ze（会重新 GRANT）；部署时 migrate.sh 一定接着重跑排在后面的 99zz，这里照做
        self.psql(MIG_ZZ)
        for t in ("notify_task", "notification"):
            # 99zz（自动化 A 期 N1）收回了 99ze 给 newco_api 的 INSERT / UPDATE，只留 SELECT
            for p, want in (("SELECT", True), ("INSERT", False), ("UPDATE", False), ("DELETE", False), ("TRUNCATE", False)):
                self.assertEqual(self.su.execute(priv, ("newco_api", t, p)).fetchone()[0], want, (t, p))
            for role in ("newco_configd", "newco_agent", "newco_ingest"):
                for p in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                    self.assertFalse(self.su.execute(priv, (role, t, p)).fetchone()[0], (role, t, p))
        self.assertFalse(self.su.execute("SELECT has_function_privilege('newco_api', 'notify_enqueue()', 'EXECUTE')").fetchone()[0])
        with self.tx() as c:
            aid = self.ins(c, P + "_g")
            c.execute("SET ROLE newco_api")
            with self.assertRaises(E.InsufficientPrivilege), c.transaction():
                c.execute("DELETE FROM notify_task WHERE alarm_id = %s", (aid,))
            c.execute("RESET ROLE")
            c.execute("SET ROLE newco_auto")   # 99zz：发送循环改用 newco_auto
            c.execute("UPDATE notify_task SET status = 'skipped', reason = 'disabled' WHERE alarm_id = %s", (aid,))
            c.execute("RESET ROLE")
            c.execute("SET ROLE newco_configd")
            with self.assertRaises(E.InsufficientPrivilege), c.transaction():
                c.execute("SELECT count(*) FROM notify_task")

    # ---------- 11. 首次部署时评估线程正在恢复告警：99ze 等锁后成功，不死锁（自审必须修 1） ----------
    def test_11_first_deploy_no_deadlock(self):
        """只覆盖首次部署（重跑见 test_11b）。连接 A 先持有 alarm 的行锁（不提交）；迁移按首次部署跑（先删掉 99ze 建的东西），
        等在 alarm 的锁上；A 再恢复这条告警（alarm_lifecycle_bu 读 alarm_level）并提交 → 迁移随后成功。
        alarm_level 的改动若在文件前面，这里会 40P01。"""
        import time
        su = self.su
        aid = self.ins(su, P + "_lk", "critical")
        su.execute("DROP TRIGGER notify_enqueue ON alarm_event; DROP TABLE notification, notify_task; "
                   "DROP TRIGGER alarm_level_seed_fix ON alarm_level; ALTER TABLE alarm_level DROP CONSTRAINT alarm_level_roles_chk, "
                   "DROP CONSTRAINT alarm_level_escalate_chk, DROP COLUMN notify_recovery")
        a = self.psycopg.connect(DSN)
        proc = None
        try:
            a.execute("UPDATE alarm SET updated_at = now() WHERE id = %s", (aid,))   # 同 apply_alarms 的 10 秒刷新
            proc = subprocess.Popen([shutil.which("psql") or "psql", DSN, "-X", "-q", "-v", "ON_ERROR_STOP=1", "-f", str(MIG)],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    env={**os.environ, "PGCLIENTENCODING": "UTF8", "PGAPPNAME": "zz-s17a-mig"})
            for _ in range(100):   # 等迁移进入锁等待
                if su.execute("SELECT count(*) FROM pg_stat_activity WHERE application_name = 'zz-s17a-mig' "
                              "AND wait_event_type = 'Lock'").fetchone()[0]:
                    break
                time.sleep(0.05)
            else:
                self.fail("迁移没有进入锁等待")
            a.execute("UPDATE alarm SET ended_at = now() WHERE id = %s", (aid,))   # 恢复：读 alarm_level
            a.commit()
            _, err = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 0, err)
        finally:
            a.close()
            if proc and proc.poll() is None:
                proc.kill()
            self.psql(MIG)   # 无论如何把 99ze 的东西建回来
            self.psql(MIG_ZZ)   # 表是重建的，99zz 给 newco_auto 的授权跟着没了：同部署，接着重跑
            self.clean()
        self.assertEqual(su.execute("SELECT severity, notify_recovery FROM alarm_level ORDER BY sort").fetchall(),
                         [("critical", True), ("warning", False), ("info", False)])

    # ---------- 工具：后台跑迁移 / 等锁 ----------
    def start_mig(self):
        return subprocess.Popen([shutil.which("psql") or "psql", DSN, "-X", "-q", "-v", "ON_ERROR_STOP=1", "-f", str(MIG)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env={**os.environ, "PGCLIENTENCODING": "UTF8", "PGAPPNAME": "zz-s17a-mig"})

    def wait_lock(self, app):
        import time
        for _ in range(200):
            if self.su.execute("SELECT count(*) FROM pg_stat_activity WHERE application_name = %s AND wait_event_type = 'Lock'",
                               (app,)).fetchone()[0]:
                return
            time.sleep(0.05)
        self.fail(f"{app} 没有进入锁等待")

    # ---------- 11b. 级联重跑 99ze 时评估线程恢复告警：不死锁（Opus #57 必须修 1） ----------
    def test_11b_rerun_no_deadlock(self):
        """表已存在的重跑：R 持有 alarm_event 的读锁不提交 → 重跑 99ze（换触发器要等 R）→ 评估 E 恢复一条告警（读 alarm_level、
        写 alarm_event）→ R 提交。99ze 开头先锁 alarm 时 E 等在 alarm 上、迁移先做完；不锁时迁移持 alarm_event 等 alarm_level，
        E 持 alarm_level 等 alarm_event → 40P01。"""
        import threading
        su = self.su
        aid = self.ins(su, P + "_lk2", "critical")
        r = self.psycopg.connect(DSN)
        proc, res = None, {}

        def evaluate():
            try:
                with self.psycopg.connect(DSN, application_name="zz-s17a-eval") as e:
                    e.execute("UPDATE alarm SET ended_at = now() WHERE id = %s", (aid,))
                res["ok"] = True
            except Exception as ex:  # noqa: BLE001
                res["err"] = ex
        t = threading.Thread(target=evaluate)
        try:
            r.execute("SELECT count(*) FROM alarm_event")
            proc = self.start_mig()
            self.wait_lock("zz-s17a-mig")
            t.start()
            self.wait_lock("zz-s17a-eval")
            r.commit()
            _, err = proc.communicate(timeout=30)
            t.join(30)
            self.assertEqual(proc.returncode, 0, err)
            self.assertEqual(res, {"ok": True})
            self.assertIsNotNone(su.execute("SELECT ended_at FROM alarm WHERE id = %s", (aid,)).fetchone()[0])
        finally:
            r.close()
            if proc and proc.poll() is None:
                proc.kill()
            t.join(30)
            self.clean()

    # ---------- 12. 入队等锁不卡评估（Codex #57 必须修 1） ----------
    def test_12_enqueue_lock_wait_bounded(self):
        """A 持有 notify_task 的排他锁不提交；B 开一条告警：入队触发器的锁等待有上限（函数级 lock_timeout），
        超时 55P03 被 EXCEPTION 接住记 WARNING、丢这条任务，告警照常写入，B 很快结束。"""
        import threading
        import time
        a = self.psycopg.connect(DSN)
        res, notes = {}, []

        def evaluate():
            with self.tx() as c:
                c.add_notice_handler(lambda d: notes.append(d.message_primary))
                c.execute("SET ROLE newco_api")
                t0 = time.monotonic()
                res["fire"] = self.fire(c, P + "_lw")
                res["s"] = time.monotonic() - t0
                res["kinds"] = self.kinds(c, self.open_id(c, P + "_lw"))
        t = threading.Thread(target=evaluate, daemon=True)
        try:
            a.execute("LOCK TABLE notify_task IN ACCESS EXCLUSIVE MODE")
            t.start()
            t.join(5)
            self.assertFalse(t.is_alive(), "告警写入被入队触发器的锁等待卡住")
        finally:
            a.rollback()   # 放开锁，卡住的 B 也能结束
            a.close()
            t.join(30)
        self.assertEqual(res["fire"], [f"open {P}_lw/zz"])
        self.assertLess(res["s"], 2)
        self.assertEqual(res["kinds"], ["triggered"])
        self.assertTrue(any("notify_enqueue 失败" in n and "55P03" in n for n in notes), notes)


if __name__ == "__main__":
    unittest.main()
