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
            # 网关一路的重复 raise（_raise_gateway_alarm 只给 SECURITY DEFINER 函数用，configd 不能直接调）：冲突更新，不多出任务
            c.execute("SELECT _raise_gateway_alarm(%s, 'gateway_new_ip', 't', 'again')", (gid,))
            for rule in ("config_push_failed", "gateway_new_ip"):
                aid = c.execute("SELECT id FROM alarm WHERE rule = %s AND subject = %s AND ended_at IS NULL", (rule, gid)).fetchone()[0]
                self.assertEqual(self.tasks(c, aid), [("triggered", "triggered")], rule)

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
        for t in ("notify_task", "notification"):
            for p, want in (("SELECT", True), ("INSERT", True), ("UPDATE", True), ("DELETE", False), ("TRUNCATE", False)):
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



# =====================================================================
# 二期第 17 段 PR-B1：发送循环（newco/notify.py）和 authz.station_users。编号对应方案 §3.5 的验收 1–12（13 = 其他文件不改断言）。
# 发送循环用自己的连接，所以这里的告警、账号都要提交：规则名 zz_s17b*、账号 zz-s17b-*、组织 / 站 / 代理商 / 租户 zz-s17b*，
# 每个用例结束删告警（任务、通知、事件级联删），整类结束删其余的。循环的连接池 max_size = 1，顺带钉住「最多占 1 个连接」。
# =====================================================================
Q = "zz_s17b"
QL = "zz-s17b"


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class NotifyLoopDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg_pool import ConnectionPool
        cls.psycopg = psycopg
        su = cls.su = psycopg.connect(DSN, autocommit=True)
        su.execute("GRANT USAGE ON SCHEMA public TO newco_api")
        su.execute("GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, ingest_batch, roles TO newco_api")
        cls.clean_all()
        sid = dict(su.execute("SELECT code, id FROM station").fetchall())
        cls.SA, cls.SB = sid["st-lab-01"], sid["st-demo-01"]
        cls.tenant = su.execute("SELECT tenant_id FROM station WHERE id = %s", (cls.SA,)).fetchone()[0]
        # 让甲站不是「接入中」：一个启用中的测点（种子里的站都还没有测点）
        dev = su.execute("SELECT id FROM device WHERE station_id = %s ORDER BY id LIMIT 1", (cls.SA,)).fetchone()[0]
        su.execute("INSERT INTO point (tenant_id, device_id, key) VALUES (%s, %s, %s)", (cls.tenant, dev, Q))
        # 组织树多级（甲 → 乙 → 丙，站挂在丙）、停用代理商、另一个租户
        direct = su.execute("SELECT id FROM agent WHERE code = 'ag-direct'").fetchone()[0]
        dis_ag = su.execute("INSERT INTO agent (code, name, status) VALUES (%s, %s, 'disabled') RETURNING id",
                            (QL + "-ag", QL + " 停用代理商")).fetchone()[0]
        ou = []
        for i in range(3):
            ou.append(su.execute("INSERT INTO org_unit (tenant_id, name, kind, parent_id) VALUES (%s, %s, 'site', %s) RETURNING id",
                                 (cls.tenant, f"{QL} 节点{i}", ou[-1] if ou else None)).fetchone()[0])
        cls.SX = su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                            (cls.tenant, ou[2], QL + "-sx", QL + " 深层站", dis_ag)).fetchone()[0]
        su.execute("INSERT INTO tenant (id, name) VALUES (%s, %s)", (QL + "-t2", QL + " 乙租户"))
        ou2 = su.execute("INSERT INTO org_unit (tenant_id, name, kind) VALUES (%s, %s, 'site') RETURNING id",
                         (QL + "-t2", QL + " 乙厂")).fetchone()[0]
        cls.ST2 = su.execute("INSERT INTO station (tenant_id, org_unit_id, code, name, agent_id) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                             (QL + "-t2", ou2, QL + "-st2", QL + " 乙租户站", direct)).fetchone()[0]
        cls.uid = {k: su.execute("SELECT id FROM users WHERE login = %s", (v,)).fetchone()[0] for k, v in
                   {"pa": "platform-admin", "ag": "agent_demo", "ro": "demo-admin", "ai": "ai-agent", "lab": "lab"}.items()}

        def user(key, grants, tenant=None, status="active"):
            tenant = None if tenant == "platform" else tenant or cls.tenant
            u = cls.uid[key] = su.execute("INSERT INTO users (tenant_id, login, display_name, status) VALUES (%s, %s, %s, %s) "
                                          "RETURNING id", (tenant, f"{QL}-{key}", f"{QL}-{key}", status)).fetchone()[0]
            for role, col, val, exp in grants:
                su.execute(f"INSERT INTO user_scopes (user_id, tenant_id, role, {col}, expires_at) VALUES (%s, %s, %s, %s, {exp})",
                           (u, tenant, role, val))
        G = "NULL"
        user("ta", [("tenant_admin", "station_id", None, G)])
        user("ta2", [("tenant_admin", "station_id", None, G)], tenant=QL + "-t2")
        user("sm", [("site_manager", "station_id", cls.SA, G)])
        user("op", [("operator", "station_id", cls.SA, G)])
        user("op2", [("operator", "station_id", cls.SB, G)])
        user("vw", [("viewer", "station_id", cls.SA, G)])
        user("dis", [("operator", "station_id", cls.SA, G)], status="disabled")
        user("exp", [("operator", "station_id", cls.SA, "now() - interval '1 minute'"),
                     ("viewer", "station_id", cls.SB, "now() + interval '1 day'")])
        user("ou", [("operator", "org_unit_id", ou[0], G), ("viewer", "org_unit_id", ou[1], G)])
        user("agd", [("agent_admin", "agent_id", dis_ag, G)], tenant="platform")   # 代理商管理员是平台侧账号
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=1, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))

    @classmethod
    def clean_all(cls):
        su = cls.su
        su.execute("DELETE FROM alarm WHERE rule LIKE %s", (Q + "%",))
        su.execute("DELETE FROM maintenance_window WHERE reason = %s", (QL,))
        su.execute("DELETE FROM point WHERE key = %s", (Q,))
        su.execute("DELETE FROM users WHERE login LIKE %s", (QL + "-%",))   # user_scopes 级联
        su.execute("DELETE FROM station WHERE code LIKE %s", (QL + "-%",))
        su.execute("DELETE FROM org_unit WHERE name LIKE %s AND parent_id IS NOT NULL", (QL + "%",))
        su.execute("DELETE FROM org_unit WHERE name LIKE %s AND parent_id IS NOT NULL", (QL + "%",))
        su.execute("DELETE FROM org_unit WHERE name LIKE %s", (QL + "%",))
        su.execute("DELETE FROM tenant WHERE id = %s", (QL + "-t2",))
        su.execute("DELETE FROM agent WHERE code = %s", (QL + "-ag",))

    @classmethod
    def tearDownClass(cls):
        cls.pool.close()
        cls.clean_all()
        cls.su.close()

    def tearDown(self):
        self.su.execute("DELETE FROM alarm WHERE rule LIKE %s", (Q + "%",))
        self.su.execute("DELETE FROM maintenance_window WHERE reason = %s", (QL,))

    # ---------- 工具 ----------
    def notifier(self, enabled=True):
        from newco import notify
        return notify.Notifier(self.pool, enabled=enabled)

    def fire(self, rule, sev="warning", module="aircomp", station=None, c=None):
        """提交地真调 apply_alarms 开 / 重开一条（同评估线程）；返回告警 id。"""
        from newco.diag_task import apply_alarms
        c, sid = c or self.su, station or self.SA
        k = (Q + rule, "zz")
        with c.transaction():
            apply_alarms(c, {"id": sid, "tenant": self.tenant}, {k: {"severity": sev, "title": "zz-s17b 告警", "desc": "描述",
                                                                      "value": 1.0, "threshold": 0.5}},
                         {}, {}, 10_000.0, rules={k[0]: {"min_duration_s": 0, "_module": module}}, first_true={k: 0.0},
                         merge_window_s=600)
        return c.execute("SELECT id FROM alarm WHERE rule = %s AND ended_at IS NULL", (k[0],)).fetchone()[0]

    def clear(self, aid, c=None):
        from newco.diag_task import apply_alarms
        c = c or self.su
        rule, sid = c.execute("SELECT rule, station_id FROM alarm WHERE id = %s", (aid,)).fetchone()
        with c.transaction():
            apply_alarms(c, {"id": sid, "tenant": self.tenant}, {}, {(rule, "zz"): aid}, {}, 10_000.0, rules={}, first_true={})

    def assign(self, aid, to, actor):
        from newco import alarm_lifecycle as L
        prev = self.su.execute("SELECT assignee_id FROM alarm WHERE id = %s", (aid,)).fetchone()[0]
        with self.su.transaction():
            L.assign(self.su, aid, self.SA, self.uid[to], prev, {"id": self.uid[actor], "login": "x"})

    def tasks(self, aid):
        """[(kind, status, reason, recipients)]，按 id。"""
        return self.su.execute("SELECT kind, status, reason, recipients FROM notify_task WHERE alarm_id = %s ORDER BY id",
                               (aid,)).fetchall()

    def got(self, aid, kind=None):
        """收到通知的人（账号键；本类没登记的账号记成 #id，例如别的测试文件留下的同站账号）。"""
        inv = {v: k for k, v in self.uid.items()}
        rows = self.su.execute("SELECT user_id FROM notification WHERE alarm_id = %s AND (%s::text IS NULL OR kind = %s)",
                               (aid, kind, kind)).fetchall()
        return sorted(inv.get(r[0], f"#{r[0]}") for r in rows)

    def notified(self, aid):
        return [r[0] for r in self.su.execute("SELECT detail FROM alarm_event WHERE alarm_id = %s AND kind = 'notified' ORDER BY id",
                                              (aid,)).fetchall()]

    @contextmanager
    def level(self, sev, **cols):
        """临时改 alarm_level 一行（结束改回）。"""
        names = ", ".join(cols)
        orig = self.su.execute(f"SELECT {names} FROM alarm_level WHERE severity = %s", (sev,)).fetchone()
        sets = ", ".join(f"{k} = %s" for k in cols)
        self.su.execute(f"UPDATE alarm_level SET {sets} WHERE severity = %s", (*cols.values(), sev))
        try:
            yield
        finally:
            self.su.execute(f"UPDATE alarm_level SET {sets} WHERE severity = %s", (*orig, sev))

    # ---------- 1. 反查和正查等价 ----------
    def test_b01_station_users_equals_load(self):
        from newco import authz
        su = self.su
        users = su.execute("SELECT id, login, status FROM users").fetchall()
        stations = [r[0] for r in su.execute("SELECT id FROM station")]
        rev = {s: authz.station_users(su, s) for s in stations}
        for uid, login, status in users:
            p = authz.load(su, {"id": uid})
            for s in stations:
                want = p.roles(s) if status == "active" else None   # 停用账号一律不收
                self.assertEqual(rev[s].get(uid), want, f"{login} @ 站 {s}")
        # 钉几个关键格，防止两边一起错
        u = self.uid
        self.assertEqual(rev[self.SX].get(u["ou"]), frozenset({"operator", "viewer"}))   # 组织树多级：两个上级节点的授权
        self.assertNotIn(u["agd"], rev[self.SX])                                         # 停用代理商
        self.assertNotIn(u["exp"], rev[self.SA])                                         # 过期授权
        self.assertEqual(rev[self.SB].get(u["exp"]), frozenset({"viewer"}))              # 未过期的照常
        self.assertNotIn(u["dis"], rev[self.SA])                                         # 停用账号
        self.assertEqual(rev[self.SA].get(u["ta"]), frozenset({"tenant_admin"}))          # 整租户
        self.assertNotIn(u["ta2"], rev[self.SA])                                         # 别的租户
        self.assertEqual(rev[self.ST2].get(u["ta2"]), frozenset({"tenant_admin"}))
        self.assertEqual(rev[self.SA].get(u["ag"]), frozenset({"agent_admin"}))           # 代理商（甲站属 agent_demo）
        self.assertNotIn(u["ag"], rev[self.SB])
        self.assertEqual(rev[self.ST2].get(u["pa"]), frozenset({"platform_admin"}))

    # ---------- 2. 开关关（缺省）：启动后积压全部标成 skipped / disabled（PR #57 部署注意给 PR-B1 的必修） ----------
    def test_b02_disabled_marks_backlog_on_start(self):
        import time
        from unittest import mock
        from newco import notify
        aids = [self.fire("_bl1"), self.fire("_bl2", sev="critical")]
        self.clear(aids[1])   # 严重级恢复也入队
        self.assertEqual([r[1] for a in aids for r in self.tasks(a)], ["pending"] * 3)   # = PR-A 上线后攒下的
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ALARM_NOTIFY", None)
            n = notify.Notifier(self.pool)   # 不传 enabled：读环境变量，缺省关
        self.assertFalse(n.enabled)
        n.start()
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and any(r[1] == "pending" for a in aids for r in self.tasks(a)):
                time.sleep(0.05)
        finally:
            n.shutdown()
        self.assertEqual([r[1:] for a in aids for r in self.tasks(a)], [("skipped", "disabled", None)] * 3)
        for a in aids:
            self.assertEqual(self.got(a), [])
            self.assertEqual(self.notified(a), [])
        # 之后打开开关：没有积压可补
        self.notifier().run_once()
        self.assertEqual([r[1:3] for a in aids for r in self.tasks(a)], [("skipped", "disabled")] * 3)
        self.assertEqual(sum(len(self.got(a)) for a in aids), 0)

    # ---------- 3. 开关开：接收人越权矩阵（6 个角色 + ai-agent + demo-admin） ----------
    def test_b03_trigger_recipients_matrix(self):
        aid = self.fire("_tr")
        self.assertGreaterEqual(self.notifier().run_once(), 1)
        # 该站的管理员（sm 单站、种子账号 lab 经组织节点）+ 运维员；巡查员、ai-agent、demo-admin、别站运维员、平台管理员（模块规则）、
        # 代理商管理员、租户管理员、停用账号、过期授权、别的组织树上的授权都没有
        self.assertEqual(self.got(aid), ["lab", "op", "sm"])
        self.assertEqual(self.tasks(aid), [("triggered", "done", None, 3)])
        self.assertEqual(self.notified(aid), [{"kind": "triggered", "channel": "inapp", "recipients": 3}])
        # 级别里加上租户管理员和代理商管理员：租户管理员、代理商管理员收到；demo-admin（租户管理员，只读账号）照样不收
        with self.level("warning", notify_roles=["site_manager", "operator", "tenant_admin", "agent_admin"]):
            aid2 = self.fire("_tr2")
            self.notifier().run_once()
        self.assertEqual(self.got(aid2), ["ag", "lab", "op", "sm", "ta"])
        # 快照里没有登录名和代理商信息
        rows = self.su.execute("SELECT title, body, kind, severity, station_id FROM notification WHERE alarm_id IN (%s, %s)",
                               (aid, aid2)).fetchall()
        logins = [r[0] for r in self.su.execute("SELECT login FROM users")]
        agents = [x for r in self.su.execute("SELECT code, name FROM agent") for x in r]
        for title, body, kind, sev, st in rows:
            self.assertEqual((title, body, kind, sev, st), ("zz-s17b 告警", "描述", "triggered", "warning", self.SA))
            for s in logins + agents:
                self.assertNotIn(s, title + body)

    # ---------- 4. 平台管理员只收平台规则 ----------
    def test_b04_platform_admin_only_platform_rules(self):
        mod, plat = self.fire("_mod", module="aircomp"), self.fire("_plat", module="platform")
        self.notifier().run_once()
        self.assertEqual(self.got(mod), ["lab", "op", "sm"])
        self.assertEqual(self.got(plat), ["lab", "op", "pa", "sm"])

    # ---------- 5. 同一任务处理两次不重复；6. 新建 Notifier 接着发 ----------
    def test_b05_idempotent_and_restart(self):
        aid = self.fire("_idem")
        self.notifier().run_once()   # 「重启」：每次都是新实例，任务状态只在库里
        self.assertEqual(self.got(aid), ["lab", "op", "sm"])
        self.su.execute("UPDATE notify_task SET status = 'pending', done_at = NULL WHERE alarm_id = %s", (aid,))
        self.notifier().run_once()
        self.assertEqual(self.got(aid), ["lab", "op", "sm"])
        self.assertEqual(self.tasks(aid), [("triggered", "done", None, 3)])
        # 手工改回 pending 重跑：通知不重复，但 notified 事件会多一条（事件只追加，记的是「又判了一次并送达」）
        self.assertEqual(len(self.notified(aid)), 2)

    # ---------- 7. 入队后、轮到之前状态变了 ----------
    def test_b07_skip_when_state_changed(self):
        acked, maint, onb = self.fire("_ack"), self.fire("_maint"), self.fire("_onb", station=self.SX)
        self.su.execute("UPDATE alarm SET acked_at = now(), acked_by = 'x' WHERE id = %s", (acked,))
        self.su.execute("INSERT INTO maintenance_window (tenant_id, station_id, starts_at, ends_at, planned_ends_at, reason, "
                        "created_by_login) VALUES (%s, %s, now() - interval '1 minute', now() + interval '1 hour', "
                        "now() + interval '1 hour', %s, 'x')", (self.tenant, self.SA, QL))
        self.notifier().run_once()
        self.assertEqual(self.tasks(acked), [("triggered", "skipped", "acked", None)])
        self.assertEqual(self.tasks(maint), [("triggered", "skipped", "maintenance", None)])
        self.assertEqual(self.tasks(onb), [("triggered", "skipped", "onboarding", None)])   # 深层站没有测点 = 接入中
        for a in (acked, maint, onb):
            self.assertEqual((self.got(a), self.notified(a)), ([], []))

    # ---------- 8. 严重级恢复 ----------
    def test_b08_recovery(self):
        aid = self.fire("_rc", sev="critical")
        self.notifier().run_once()
        self.assertEqual(self.got(aid, "triggered"), ["lab", "op", "sm"])
        self.su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) VALUES (%s, %s, 'operator', %s)",
                        (self.uid["op2"], self.tenant, self.SA))   # 触发之后才加的人不收恢复
        self.su.execute("UPDATE user_scopes SET expires_at = now() WHERE user_id = %s", (self.uid["op"],))   # 收过但现在看不到了：不收
        try:
            self.clear(aid)
            self.notifier().run_once()
        finally:
            self.su.execute("DELETE FROM user_scopes WHERE user_id = %s AND station_id = %s", (self.uid["op2"], self.SA))
            self.su.execute("UPDATE user_scopes SET expires_at = NULL WHERE user_id = %s", (self.uid["op"],))
        self.assertEqual(self.got(aid, "recovered"), ["lab", "sm"])
        self.assertEqual([t[:2] for t in self.tasks(aid)], [("triggered", "done"), ("recovered", "done")])
        # 没人收到过触发通知 → 不发恢复
        b = self.fire("_rc2", sev="critical")
        self.su.execute("UPDATE notify_task SET status = 'skipped', reason = 'zz' WHERE alarm_id = %s", (b,))
        self.clear(b)
        self.notifier().run_once()
        self.assertEqual(self.tasks(b)[-1], ("recovered", "skipped", "no_recipient", None))
        # 恢复后、轮到之前又重开 → 恢复作废，重开照发
        self.clear(aid := self.fire("_rc3", sev="critical"))
        self.su.execute("UPDATE notify_task SET status = 'done' WHERE alarm_id = %s AND kind = 'triggered'", (aid,))
        self.fire("_rc3", sev="critical")   # 合并窗口内重开同一行
        self.notifier().run_once()
        self.assertEqual([t[:3] for t in self.tasks(aid)],
                         [("triggered", "done", None), ("recovered", "skipped", "reopened"), ("reopened", "done", None)])

    # ---------- 9. 指派 ----------
    def test_b09_assign(self):
        a = self.fire("_as")
        self.su.execute("UPDATE notify_task SET status = 'done' WHERE alarm_id = %s", (a,))
        self.assign(a, "op", "pa")
        self.notifier().run_once()
        self.assertEqual(self.got(a, "assigned"), ["op"])
        b = self.fire("_as2")
        self.assign(b, "op", "op")   # 指派给自己
        c = self.fire("_as3")
        self.assign(c, "op", "pa")
        self.assign(c, "sm", "pa")   # 轮到之前改派
        self.notifier().run_once()
        self.assertEqual(self.got(b, "assigned"), [])
        self.assertEqual(self.tasks(b)[-1], ("assigned", "skipped", "no_recipient", None))
        self.assertEqual(self.got(c, "assigned"), ["sm"])
        self.assertEqual([t[1:3] for t in self.tasks(c)[1:]], [("skipped", "no_recipient"), ("done", None)])
        self.assertNotIn("pa", self.got(c))   # 指派人不收

    # ---------- 10. 授权变了跟着走 ----------
    def test_b10_recipients_follow_grants(self):
        su, u = self.su, self.uid
        aid = self.fire("_gr")
        su.execute("UPDATE user_scopes SET expires_at = now() WHERE user_id = %s", (u["op"],))
        su.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id) VALUES (%s, %s, 'operator', %s)",
                   (u["op2"], self.tenant, self.SA))
        try:
            self.notifier().run_once()
        finally:
            su.execute("UPDATE user_scopes SET expires_at = NULL WHERE user_id = %s", (u["op"],))
            su.execute("DELETE FROM user_scopes WHERE user_id = %s AND station_id = %s", (u["op2"], self.SA))
        self.assertEqual(self.got(aid), ["lab", "op2", "sm"])

    # ---------- 11. 不拖评估 ----------
    def test_b11a_failure_retries_and_isolated(self):
        from unittest import mock
        from newco import notify
        bad, good = self.fire("_bad"), self.fire("_good")
        real = notify.Notifier.handle

        def handle(self_, c, t):
            if t.alarm_id == bad:
                raise RuntimeError("zz boom")
            return real(self_, c, t)
        with mock.patch.object(notify.Notifier, "handle", handle), self.assertLogs("notify", "ERROR"):
            self.notifier().run_once()
            r = self.su.execute("SELECT status, attempts, last_error, due_at > now() + interval '25 seconds' FROM notify_task "
                                "WHERE alarm_id = %s", (bad,)).fetchone()
            self.assertEqual(r, ("pending", 1, "RuntimeError: zz boom", True))
            self.assertEqual(self.got(good), ["lab", "op", "sm"])   # 同一轮后面的任务照常发
            self.su.execute("UPDATE notify_task SET attempts = 4, due_at = now() WHERE alarm_id = %s", (bad,))
            self.notifier().run_once()
        self.assertEqual(self.su.execute("SELECT status, attempts, done_at IS NOT NULL FROM notify_task WHERE alarm_id = %s",
                                         (bad,)).fetchone(), ("failed", 5, True))
        self.assertEqual(self.got(bad), [])

    def test_b11b_lock_held_skips_round(self):
        from newco import notify
        aid = self.fire("_lk")
        other = self.psycopg.connect(DSN, autocommit=True)
        try:
            other.execute("SELECT pg_advisory_lock(%s)", (notify.LOCK_NOTIFY,))
            self.assertEqual(self.notifier().run_once(), 0)
            self.assertEqual(self.notifier(enabled=False).run_once(), 0)
            self.assertEqual(self.tasks(aid)[0][1], "pending")
        finally:
            other.close()
        self.notifier().run_once()
        self.assertEqual(self.tasks(aid)[0][1], "done")

    def test_b11c_slow_statement_times_out(self):
        from unittest import mock
        from newco import notify
        aid = self.fire("_slow")

        def slow(self_, c, task, alarm, users, msg):
            c.execute("SELECT pg_sleep(3)")
        with mock.patch.object(notify, "STATEMENT_TIMEOUT", "300ms"), mock.patch.object(notify.InAppChannel, "deliver", slow), \
                self.assertLogs("notify", "ERROR"):
            import time
            t0 = time.monotonic()
            self.notifier().run_once()
            self.assertLess(time.monotonic() - t0, 2)
        r = self.su.execute("SELECT status, attempts, last_error FROM notify_task WHERE alarm_id = %s", (aid,)).fetchone()
        self.assertEqual(r[:2], ("pending", 1))
        self.assertIn("QueryCanceled", r[2])

    def test_b11d_evaluation_not_blocked(self):
        """发送循环停在一个任务的事务中间（已写通知和 notified 事件、还没提交）时，评估照常：同一条告警恢复、另开一条告警都很快提交，
        评估的 LOCK_ALARM 也拿得到。"""
        import threading
        import time
        from unittest import mock
        from newco import notify
        from newco.diag_task import LOCK_ALARM
        aid = self.fire("_blk")
        inside, release, res = threading.Event(), threading.Event(), {}
        real = notify.InAppChannel.deliver

        def deliver(self_, c, task, alarm, users, msg):
            n = real(self_, c, task, alarm, users, msg)
            inside.set()
            release.wait(10)
            return n

        def loop():
            with mock.patch.object(notify.InAppChannel, "deliver", deliver):
                res["n"] = self.notifier().run_once()
        t = threading.Thread(target=loop, daemon=True)
        ev = self.psycopg.connect(DSN, autocommit=True)
        try:
            ev.execute("SET ROLE newco_api")
            t.start()
            self.assertTrue(inside.wait(10))
            t0 = time.monotonic()
            with ev.transaction():
                self.assertTrue(ev.execute("SELECT pg_try_advisory_xact_lock(%s)", (LOCK_ALARM,)).fetchone()[0])
            ev.execute("SET lock_timeout = '3s'")
            self.clear(aid, c=ev)
            other = self.fire("_blk2", c=ev)
            self.assertLess(time.monotonic() - t0, 2)
        finally:
            release.set()
            t.join(15)
            ev.close()
        self.assertFalse(t.is_alive())
        self.assertIsNotNone(self.su.execute("SELECT ended_at FROM alarm WHERE id = %s", (aid,)).fetchone()[0])
        self.assertEqual(self.tasks(aid)[0][:2], ("triggered", "done"))
        self.assertEqual(self.tasks(other)[0][1], "done")   # 被挡在后面的新任务同一轮里也发了

    # ---------- 3b. AI 巡检账号不收（即使级别里配了 viewer） ----------
    def test_b03b_ai_agent_never_notified(self):
        """在不提交的事务里临时去掉 notify_roles 的 CHECK、给警告级加上 viewer，在同一事务里开告警、让发送循环判一次：
        普通巡查员收到，ai-agent（也是该站 viewer）不收。结束回滚，级别和约束原样。"""
        from newco import notify
        c = self.psycopg.connect(DSN)
        try:
            c.execute("ALTER TABLE alarm_level DROP CONSTRAINT alarm_level_roles_chk")
            c.execute("UPDATE alarm_level SET notify_roles = notify_roles || '{viewer}' WHERE severity = 'warning'")
            aid = self.fire("_ai", c=c)
            n = notify.Notifier(None, enabled=True)
            while n._one(c):
                pass
            inv = {v: k for k, v in self.uid.items()}
            got = sorted(inv.get(r[0], f"#{r[0]}") for r in c.execute("SELECT user_id FROM notification WHERE alarm_id = %s", (aid,)))
            self.assertIn("vw", got)
            self.assertNotIn("ai", got)
            self.assertNotIn("ro", got)
        finally:
            c.rollback()
            c.close()
        self.assertEqual(self.su.execute("SELECT notify_roles FROM alarm_level WHERE severity = 'warning'").fetchone()[0],
                         ["site_manager", "operator"])
        self.assertEqual(self.su.execute("SELECT count(*) FROM pg_constraint WHERE conname = 'alarm_level_roles_chk'").fetchone()[0], 1)

    # ---------- 12. 超过 1 小时才轮到 ----------
    def test_b12_stale(self):
        live, gone = self.fire("_st1"), self.fire("_st2")
        self.clear(gone)
        self.su.execute("UPDATE notify_task SET due_at = now() - interval '2 hours' WHERE alarm_id IN (%s, %s)", (live, gone))
        self.notifier().run_once()
        self.assertEqual(self.tasks(live), [("triggered", "done", None, 3)])
        self.assertEqual(self.tasks(gone), [("triggered", "skipped", "stale", None)])


if __name__ == "__main__":
    unittest.main()
