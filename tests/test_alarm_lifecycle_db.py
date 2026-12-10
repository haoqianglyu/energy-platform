"""第 16 段告警生命周期（99zc / 99zd + diag_task.apply_alarms + newco/alarm_lifecycle.py + 看板确认）的数据库测试。
没设 TEST_DB_DSN 时跳过（CI python-tests 有临时库）。

大部分用例在一个不提交的事务里做（结束时回滚，不污染临时库；同一事务里 now() 不变，合并窗口按 now() 判）；
迁移重跑、回填、后台任务锁、看板接口需要提交，用 zz_s16 前缀的规则名，结束时删掉（alarm_event 随 alarm 级联删）。"""
import os
import shutil
import subprocess
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

DSN = os.environ.get("TEST_DB_DSN")
INIT = Path(__file__).resolve().parent.parent / "deploy" / "db" / "init"
MIG, MIG_IDX = INIT / "99zc-alarm-lifecycle.sql", INIT / "99zd-alarm-lifecycle-idx.sql"
CUTOFF = "2026-11-28 00:00:00+08"
LAUNCH = "2026-11-27 20:27:00+00"   # 第 16 段上线时刻 = 99zc ② 自动关闭一支的上限（第 17 段 PR-0）
P = "zz_s16"   # 本文件写的告警规则名前缀
ITEM_KEYS = {"id", "station_id", "station_name", "rule", "rule_name", "subject", "severity", "title", "desc", "value", "threshold",
             "started_at", "ended_at", "active", "duration_s", "acked", "acked_at", "acked_by", "rule_text", "can_ack"}


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AlarmLifecycleDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.sid, cls.tenant = cls.su.execute("SELECT id, tenant_id FROM station WHERE code = 'st-demo-01'").fetchone()
        cls.did, cls.dcode = cls.su.execute("SELECT id, code FROM device WHERE station_id = %s ORDER BY id LIMIT 1",
                                            (cls.sid,)).fetchone()
        cls.admin_id = cls.su.execute("SELECT id FROM users WHERE login = 'platform-admin'").fetchone()[0]
        cls.clean()

    @classmethod
    def tearDownClass(cls):
        cls.clean()
        cls.su.close()

    @classmethod
    def clean(cls):
        cls.su.execute("DELETE FROM alarm WHERE rule LIKE %s", (P + "%",))

    # ---------- 工具 ----------
    @contextmanager
    def tx(self):
        """不提交的事务（结束回滚）。默认超级用户；要验证账号权限时在里面 SET ROLE。"""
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

    def ins(self, c, rule, subj="zz", sev="warning", started="now()", ended=None, **cols):
        """直接 INSERT 一行（触发器照常跑）。started / ended 是 SQL 表达式。"""
        names = ", ".join(["tenant_id", "station_id", "rule", "subject", "severity", "title", "started_at", "ended_at", *cols])
        vals = ", ".join(["%s"] * 6 + [started, ended or "NULL"] + ["%s"] * len(cols))
        return c.execute(f"INSERT INTO alarm ({names}) VALUES ({vals}) RETURNING id",
                         (self.tenant, self.sid, rule, subj, sev, "zz-s16", *cols.values())).fetchone()[0]

    def fire(self, c, rule, subj="zz", sev="warning", merge=600):
        from newco.diag_task import apply_alarms
        k = (rule, subj)
        return apply_alarms(c, {"id": self.sid, "tenant": self.tenant},
                            {k: {"severity": sev, "title": "zz-s16", "desc": "d", "value": 1.0, "threshold": 0.5}},
                            {}, {}, 10_000.0, rules={rule: {"min_duration_s": 0, "_module": "aircomp"}}, first_true={k: 0.0},
                            merge_window_s=merge)

    def clear(self, c, rule, subj="zz"):
        from newco.diag_task import apply_alarms
        aid = self.open_id(c, rule, subj)
        self.assertEqual(apply_alarms(c, {"id": self.sid, "tenant": self.tenant}, {}, {(rule, subj): aid}, {}, 10_000.0,
                                      rules={}, first_true={}), [f"clear {rule}/{subj}"])
        return aid

    def open_id(self, c, rule, subj="zz"):
        return c.execute("SELECT id FROM alarm WHERE rule = %s AND subject = %s AND ended_at IS NULL", (rule, subj)).fetchone()[0]

    def row(self, c, aid, cols="closed_at, close_reason, closed_by, close_note, repeat_count, suppressed, prev_alarm_id"):
        return c.execute(f"SELECT {cols} FROM alarm WHERE id = %s", (aid,)).fetchone()

    def kinds(self, c, aid):
        return [r[0] for r in c.execute("SELECT kind FROM alarm_event WHERE alarm_id = %s ORDER BY at, id", (aid,)).fetchall()]

    def state(self):
        a = self.su.execute("SELECT count(*), md5(coalesce(string_agg(concat_ws('|', id, acked_by_id, closed_at, close_reason, "
                            "device_id, suppressed, repeat_count, prev_alarm_id, updated_at), ',' ORDER BY id), '')) FROM alarm").fetchone()
        e = self.su.execute("SELECT count(*), coalesce(max(id), 0) FROM alarm_event").fetchone()
        return a, e

    # ---------- 1. 迁移幂等 ----------
    def test_01_migrations_twice(self):
        self.psql(MIG)
        self.psql(MIG_IDX)
        s1 = self.state()
        self.psql(MIG)
        self.psql(MIG_IDX)
        self.assertEqual(self.state(), s1)   # 第二遍回填 0 行、不补种事件
        trg = {r[0] for r in self.su.execute("SELECT tgname FROM pg_trigger WHERE tgrelid = 'alarm'::regclass AND NOT tgisinternal")}
        self.assertTrue({"alarm_lifecycle_bi", "alarm_lifecycle_bu", "alarm_event_ai", "alarm_event_au"} <= trg)
        idx = dict(self.su.execute("SELECT c.relname, i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                                   "WHERE c.relname IN ('alarm_unclosed_start_idx', 'alarm_device_start_idx', 'alarm_archive_idx')"))
        self.assertEqual(idx, {"alarm_unclosed_start_idx": True, "alarm_device_start_idx": True, "alarm_archive_idx": True})

    # ---------- 2. 回填口径 ----------
    def test_02_backfill(self):
        rule = P + "_bf"
        c = self.su
        c.execute("SET session_replication_role = replica")   # 模拟上线前的旧行：不跑触发器、没有事件
        try:
            old = f"'{CUTOFF}'::timestamptz - interval '10 days'"
            ids = {
                "acked": self.ins(c, rule, "a", "warning", old, f"{old} + interval '1 hour'",
                                  acked_at=None, acked_by="platform-admin"),
                "warn": self.ins(c, rule, "b", "warning", old, f"{old} + interval '1 hour'"),
                "info": self.ins(c, rule, "c", "info", old, f"{old} + interval '1 hour'"),
                "active": self.ins(c, rule, self.dcode, "critical", old),
                "late": self.ins(c, rule, "e", "warning", old, f"'{CUTOFF}'::timestamptz + interval '1 hour'",
                                 acked_at=None, acked_by="platform-admin"),
                "ack_late": self.ins(c, rule, "f", "warning", old, f"{old} + interval '1 hour'",
                                     acked_at=None, acked_by="platform-admin"),
                # 截止后、部署前由旧代码开的（没有触发器）：提示级恢复的也关；device_id、时间线也补（Opus #54 建议 1）
                "post_info": self.ins(c, rule, self.dcode, "info", f"'{CUTOFF}'::timestamptz + interval '1 hour'",
                                      f"'{CUTOFF}'::timestamptz + interval '2 hours'"),
            }
            c.execute(f"UPDATE alarm SET acked_at = {old} + interval '2 hours' WHERE id IN (%s, %s)", (ids["acked"], ids["late"]))
            # 截止前恢复、截止后才确认（上线后有人确认、等着选原因关闭）：重跑 99zc 也不能当历史关掉（自审建议 1）
            c.execute(f"UPDATE alarm SET acked_at = '{CUTOFF}'::timestamptz + interval '1 hour' WHERE id = %s", (ids["ack_late"],))
        finally:
            c.execute("SET session_replication_role = DEFAULT")
        self.psql(MIG)
        got = {k: self.row(c, v, "close_reason, closed_at = greatest(ended_at, acked_at, ended_at), acked_by_id, device_id")
               for k, v in ids.items()}
        self.assertEqual(got["acked"], ("legacy", True, self.admin_id, None))
        self.assertEqual(got["warn"][0], None)
        self.assertEqual(got["info"][:2], ("legacy", True))
        self.assertEqual(got["active"], (None, None, None, self.did))   # 未恢复：不关；subject = 设备 code → device_id
        self.assertEqual(got["late"][0], None)                          # 恢复晚于截止时间：不关
        self.assertEqual(got["late"][2], self.admin_id)                 # 确认人 id 不受截止时间限制
        self.assertEqual(got["ack_late"][0], None)                      # 截止后才确认：不关
        self.assertEqual(got["post_info"][0], "legacy")
        self.assertEqual(got["post_info"][3], self.did)
        self.assertEqual(self.kinds(c, ids["post_info"]), ["triggered", "recovered"])
        self.assertEqual(self.kinds(c, ids["acked"]), ["triggered", "recovered", "acked"])
        self.assertEqual(self.kinds(c, ids["active"]), ["triggered"])
        self.assertEqual(c.execute("SELECT count(*) FROM alarm_event WHERE alarm_id = ANY(%s) AND NOT (detail ? 'backfill')",
                                   (list(ids.values()),)).fetchone()[0], 0)   # 回填不刷出 closed 事件
        actor = c.execute("SELECT actor_id, actor_login FROM alarm_event WHERE alarm_id = %s AND kind = 'acked'",
                          (ids["acked"],)).fetchone()
        self.assertEqual(actor, (self.admin_id, "platform-admin"))
        n = c.execute("SELECT count(*) FROM alarm_event WHERE alarm_id = ANY(%s)", (list(ids.values()),)).fetchone()[0]
        self.psql(MIG)
        self.assertEqual(c.execute("SELECT count(*) FROM alarm_event WHERE alarm_id = ANY(%s)", (list(ids.values()),)).fetchone()[0], n)
        self.clean()

    # ---------- 3. 提示级自动关闭 ----------
    def test_03_info_auto_close(self):
        with self.tx() as c:
            c.execute("SET ROLE newco_api")   # 评估线程用的账号
            self.assertEqual(self.fire(c, P + "_i", sev="info"), [f"open {P}_i/zz"])
            aid = self.clear(c, P + "_i")
            closed_at, reason, by = self.row(c, aid)[:3]
            self.assertEqual((reason, by), ("auto_recovered", None))
            self.assertEqual(closed_at, self.row(c, aid, "ended_at")[0])
            self.assertEqual(self.kinds(c, aid), ["triggered", "recovered", "closed"])
            self.fire(c, P + "_w")
            wid = self.clear(c, P + "_w")
            self.assertEqual(self.row(c, wid)[:2], (None, None))   # 警告级恢复：未关闭
            self.assertEqual(self.kinds(c, wid), ["triggered", "recovered"])

    # ---------- 4. 未关闭的在窗口内重开 ----------
    def test_04_reopen_unclosed(self):
        with self.tx() as c:
            c.execute("SET ROLE newco_api")
            rule = P + "_r"
            self.fire(c, rule)
            aid = self.open_id(c, rule)
            c.execute("UPDATE alarm SET acked_at = now() - interval '1 minute', acked_by = 'platform-admin', acked_by_id = %s "
                      "WHERE id = %s", (self.admin_id, aid))
            acked = self.row(c, aid, "acked_at, acked_by, acked_by_id")
            self.clear(c, rule)
            self.assertEqual(self.fire(c, rule), [f"reopen {rule}/zz"])
            self.assertEqual(self.open_id(c, rule), aid)
            self.assertEqual(self.row(c, aid, "repeat_count, closed_at")[0:2], (1, None))
            self.assertEqual(self.row(c, aid, "acked_at, acked_by, acked_by_id"), acked)   # 确认信息原样保留
            self.assertEqual(self.kinds(c, aid), ["triggered", "acked", "recovered", "reopened"])
            self.assertEqual(c.execute("SELECT detail->>'repeat_count' FROM alarm_event WHERE alarm_id = %s AND kind = 'reopened'",
                                       (aid,)).fetchone()[0], "1")
            self.assertEqual(c.execute("SELECT count(*) FROM alarm WHERE rule = %s", (rule,)).fetchone()[0], 1)

    # ---------- 5. 提示级自动关闭后重开 ----------
    def test_05_reopen_auto_closed(self):
        with self.tx() as c:
            c.execute("SET ROLE newco_api")
            rule = P + "_ri"
            self.fire(c, rule, sev="info")
            aid = self.clear(c, rule)
            self.assertEqual(self.row(c, aid)[1], "auto_recovered")
            self.assertEqual(self.fire(c, rule), [f"reopen {rule}/zz"])
            self.assertEqual(self.row(c, aid)[:5], (None, None, None, None, 1))
            self.assertEqual(c.execute("SELECT count(*) FROM alarm WHERE rule = %s", (rule,)).fetchone()[0], 1)

    # ---------- 6. 人工关闭后再触发 → 新建 ----------
    def test_06_manual_closed_new_row(self):
        with self.tx() as c:
            c.execute("SET ROLE newco_api")
            rule = P + "_m"
            self.fire(c, rule)
            old = self.clear(c, rule)
            c.execute("UPDATE alarm SET closed_at = now(), close_reason = 'fixed', closed_by = %s WHERE id = %s", (self.admin_id, old))
            before = self.row(c, old, "ended_at, closed_at, close_reason, closed_by, repeat_count")
            self.assertEqual(self.fire(c, rule), [f"open {rule}/zz"])
            new = self.open_id(c, rule)
            self.assertNotEqual(new, old)
            self.assertEqual(self.row(c, new)[6], old)                     # prev_alarm_id
            self.assertEqual(self.row(c, old, "ended_at, closed_at, close_reason, closed_by, repeat_count"), before)
            self.assertEqual(c.execute("SELECT detail->>'prev_alarm_id' FROM alarm_event WHERE alarm_id = %s AND kind = 'triggered'",
                                       (new,)).fetchone()[0], str(old))
            ev = c.execute("SELECT actor_id, actor_login, detail->>'reason' FROM alarm_event WHERE alarm_id = %s AND kind = 'closed'",
                           (old,)).fetchone()
            self.assertEqual(ev, (self.admin_id, "platform-admin", "fixed"))

    # ---------- 7. 只看最近恢复的那一条 ----------
    def test_07_only_latest_counts(self):
        with self.tx() as c:
            rule = P + "_l"
            a = self.ins(c, rule, started="now() - interval '20 minutes'", ended="now() - interval '5 minutes'")
            b = self.ins(c, rule, started="now() - interval '4 minutes'", ended="now() - interval '1 minute'",
                         closed_at=None, close_reason=None)
            c.execute("UPDATE alarm SET closed_at = now(), close_reason = 'false_alarm' WHERE id = %s", (b,))
            c.execute("SET ROLE newco_api")
            self.assertEqual(self.fire(c, rule), [f"open {rule}/zz"])
            new = self.open_id(c, rule)
            self.assertNotIn(new, (a, b))
            self.assertEqual(self.row(c, new)[6], b)
            self.assertEqual(self.row(c, a, "ended_at IS NOT NULL, repeat_count")[0:2], (True, 0))

    # ---------- 8. 维护窗口内触发 → suppressed ----------
    def win(self, c, starts="now() - interval '1 hour'", ends="now() + interval '1 hour'", device_id=None):
        return c.execute(f"INSERT INTO maintenance_window (tenant_id, station_id, device_id, starts_at, ends_at, planned_ends_at, "
                         f"reason, created_by, created_by_login) VALUES (%s, %s, %s, {starts}, {ends}, {ends}, 'zz-s16', %s, "
                         f"'platform-admin') RETURNING id", (self.tenant, self.sid, device_id, self.admin_id)).fetchone()[0]

    def test_08_suppressed_in_window(self):
        with self.tx() as c:
            w = self.win(c)
            c.execute("SET ROLE newco_api")
            self.fire(c, P + "_s")
            aid = self.open_id(c, P + "_s")
            self.assertTrue(self.row(c, aid)[5])
            self.assertEqual(self.kinds(c, aid), ["triggered", "suppressed"])
            c.execute("RESET ROLE")
            c.execute("UPDATE maintenance_window SET ends_at = now() WHERE id = %s", (w,))   # 项目级窗口结束
            self.win(c, device_id=self.did)                                                 # 设备级窗口
            self.win(c, starts="now() + interval '1 hour'", ends="now() + interval '2 hours'")   # 还没开始的项目级窗口
            for subj, want in ((self.dcode, True), (f"{self.dcode}:p_total", True), ("zz-other", False), ("", False)):
                aid = self.ins(c, P + "_sd", subj)
                self.assertEqual(self.row(c, aid)[5], want, subj)
                self.assertEqual("suppressed" in self.kinds(c, aid), want, subj)
                if subj.startswith(self.dcode):
                    self.assertEqual(self.row(c, aid, "device_id")[0], self.did)

    # ---------- 9. 窗口到期解除屏蔽 ----------
    def test_09_unsuppress_expired(self):
        from newco.alarm_lifecycle import unsuppress_expired
        with self.tx() as c:
            w = self.win(c)
            live = self.ins(c, P + "_u", "a")
            done = self.ins(c, P + "_u", "b")
            c.execute("UPDATE alarm SET ended_at = now() WHERE id = %s", (done,))
            c.execute("SET ROLE newco_api")
            self.assertEqual(unsuppress_expired(c), 0)   # 窗口还生效：不动
            c.execute("RESET ROLE")
            c.execute("UPDATE maintenance_window SET ends_at = now() WHERE id = %s", (w,))
            c.execute("UPDATE alarm SET updated_at = '2026-01-01 00:00:00+00' WHERE id = %s", (live,))
            c.execute("SET ROLE newco_api")
            self.assertEqual(unsuppress_expired(c, station_id=10 ** 12), 0)   # 只处理指定站（提前结束窗口用）：别的站不动
            self.assertTrue(self.row(c, live)[5])
            self.assertGreaterEqual(unsuppress_expired(c, station_id=self.sid), 1)
            self.assertEqual(unsuppress_expired(c), 0)   # 全部（60 秒任务）：已无可解除
            self.assertFalse(self.row(c, live)[5])
            self.assertEqual(str(c.execute("SELECT updated_at AT TIME ZONE 'UTC' FROM alarm WHERE id = %s", (live,)).fetchone()[0]),
                             "2026-01-01 00:00:00")   # 解除屏蔽不动 updated_at
            self.assertEqual(self.kinds(c, live), ["triggered", "suppressed", "unsuppressed"])
            self.assertTrue(self.row(c, done)[5])         # 窗口内已恢复的保持 suppressed
            self.assertNotIn("unsuppressed", self.kinds(c, done))

    # ---------- 10. 归档 ----------
    def test_10_archive_expired(self):
        from newco.alarm_lifecycle import archive_days, archive_expired
        with self.tx() as c:
            r8 = self.ins(c, P + "_a", "a", started="now() - interval '9 days'", ended="now() - interval '8 days'")
            r6 = self.ins(c, P + "_a", "b", started="now() - interval '9 days'", ended="now() - interval '6 days'")
            act = self.ins(c, P + "_a", "c", started="now() - interval '30 days'")
            c.execute("UPDATE alarm SET updated_at = '2026-01-01 00:00:00+00' WHERE id = %s", (r8,))
            c.execute("SET ROLE newco_api")
            with mock.patch.dict(os.environ, {"ALARM_ARCHIVE_DAYS": "0"}):
                self.assertEqual(archive_expired(c, archive_days()), 0)
            self.assertIsNone(self.row(c, r8)[0])
            total = 0
            while n := archive_expired(c, 7):   # 临时库里可能还有别的旧行：每轮最多 500，跑到没有为止
                total += n
            self.assertGreaterEqual(total, 1)
            self.assertEqual(self.row(c, r8)[1:3], ("expired", None))
            self.assertEqual(self.kinds(c, r8), ["triggered", "closed"])   # 直接 INSERT 带 ended_at：没有 recovered 事件
            self.assertEqual(str(c.execute("SELECT updated_at AT TIME ZONE 'UTC' FROM alarm WHERE id = %s", (r8,)).fetchone()[0]),
                             "2026-01-01 00:00:00")   # 归档不动 updated_at（口径 = 最近一次评估，Codex #54 第 2 轮）
            self.assertIsNone(self.row(c, r6)[0])
            self.assertIsNone(self.row(c, act)[0])

    def test_10b_lifecycle_job_lock(self):
        from psycopg_pool import ConnectionPool

        from newco import diag_task as DT
        holder = self.psycopg.connect(DSN, autocommit=True)
        pool = ConnectionPool(DSN, min_size=1, max_size=1, open=True, kwargs={"autocommit": True},
                              configure=lambda conn: conn.execute("SET ROLE newco_api"))
        try:
            aid = self.ins(self.su, P + "_job", started="now() - interval '9 days'", ended="now() - interval '8 days'")
            w = DT.Worker(pool)
            holder.execute("SELECT pg_advisory_lock(%s)", (DT.LOCK_LIFECYCLE,))
            w.run_lifecycle()                              # 另一个进程在跑：本轮跳过
            self.assertIsNone(self.row(self.su, aid)[0])
            holder.execute("SELECT pg_advisory_unlock(%s)", (DT.LOCK_LIFECYCLE,))
            with mock.patch.dict(os.environ, {"ALARM_ARCHIVE_DAYS": "0"}):
                w.run_lifecycle()                          # 回滚开关
            self.assertIsNone(self.row(self.su, aid)[0])
            for _ in range(50):                            # 临时库里别的旧行先被关掉（每轮 500）
                w.run_lifecycle()
                if self.row(self.su, aid)[0]:
                    break
            self.assertEqual(self.row(self.su, aid)[1], "expired")
        finally:
            pool.close()
            holder.close()
            self.clean()

    # ---------- 11. 99w / 99y 的 SECURITY DEFINER 函数 ----------
    def test_11_configd_functions(self):
        with self.tx() as c:
            gid = "zz-s16-gw"
            c.execute("INSERT INTO gateway (id, tenant_id, station_id) VALUES (%s, %s, %s)", (gid, self.tenant, self.sid))
            cid = c.execute("INSERT INTO gateway_config (gateway_id, seq, cfg_version, content) VALUES (%s, 1, 'abcdefabcdef', '{}') "
                            "RETURNING id", (gid,)).fetchone()[0]
            pid = c.execute("INSERT INTO gateway_config_push (gateway_id, config_id, seq, status, initiator_role) "
                            "VALUES (%s, %s, 1, 'failed', 'platform') RETURNING id", (gid, cid)).fetchone()[0]
            c.execute("SET ROLE newco_configd")
            c.execute("SELECT raise_config_push_alarm(%s, 'x')", (pid,))
            c.execute("SELECT raise_config_push_alarm(%s, 'y')", (pid,))   # ON CONFLICT：不新建、不多写事件
            c.execute("RESET ROLE")
            rows = c.execute("SELECT id, descr, device_id FROM alarm WHERE rule = 'config_push_failed' AND subject = %s",
                             (gid,)).fetchall()
            self.assertEqual([r[1:] for r in rows], [("y", None)])
            aid = rows[0][0]
            self.assertEqual(self.kinds(c, aid), ["triggered"])
            c.execute("SET ROLE newco_configd")
            c.execute("SELECT clear_config_push_alarm(%s)", (gid,))
            self.assertEqual(c.execute("SELECT record_gateway_ip(%s, '203.0.113.5', now())", (gid,)).fetchone()[0], "first")
            self.assertEqual(c.execute("SELECT record_gateway_ip(%s, '198.51.100.7', now())", (gid,)).fetchone()[0], "new_ip")
            c.execute("RESET ROLE")
            self.assertEqual(self.kinds(c, aid), ["triggered", "recovered"])
            self.assertEqual(self.row(c, aid)[0], None)   # 警告级：不自动关闭
            nid = c.execute("SELECT id FROM alarm WHERE rule = 'gateway_new_ip' AND subject = %s AND ended_at = started_at",   # 99zi：事件
                            (gid,)).fetchone()[0]
            self.assertEqual(self.kinds(c, nid), ["triggered"])

    # ---------- 12. 时间线只追加；删 alarm 级联 ----------
    def test_12_event_append_only_and_cascade(self):
        E = self.psycopg.errors
        with self.tx() as c:
            a = self.ins(c, P + "_d", started="now() - interval '1 hour'", ended="now()")
            b = self.ins(c, P + "_d", prev_alarm_id=a)
            eid = c.execute("SELECT id FROM alarm_event WHERE alarm_id = %s", (a,)).fetchone()[0]
            with self.assertRaises(E.InsufficientPrivilege), c.transaction():
                c.execute("UPDATE alarm_event SET kind = 'note' WHERE id = %s", (eid,))   # 超级用户也被触发器拒
            with self.assertRaises(E.InsufficientPrivilege), c.transaction():
                c.execute("SET LOCAL ROLE newco_api")
                c.execute("DELETE FROM alarm_event WHERE id = %s", (eid,))
            with c.transaction():
                c.execute("SET LOCAL ROLE newco_api")
                c.execute("INSERT INTO alarm_event (alarm_id, station_id, kind, actor_id, actor_login, detail) "
                          "VALUES (%s, %s, 'note', %s, 'platform-admin', '{\"text\": \"zz\"}')", (a, self.sid, self.admin_id))
                c.execute("RESET ROLE")   # SET LOCAL 在释放的保存点之后仍生效到事务结束
            c.execute("DELETE FROM alarm WHERE id = %s", (a,))   # 模拟 backfill purge
            self.assertEqual(c.execute("SELECT count(*) FROM alarm_event WHERE alarm_id = %s", (a,)).fetchone()[0], 0)
            self.assertIsNone(self.row(c, b)[6])

    # ---------- 13. 旧代码把人工关闭的行重开 ----------
    def test_13_old_code_reopen_closed(self):
        with self.tx() as c:
            aid = self.ins(c, P + "_o", started="now() - interval '1 hour'", ended="now() - interval '1 minute'")
            c.execute("UPDATE alarm SET closed_at = now(), close_reason = 'other', close_note = 'zz', closed_by = %s WHERE id = %s",
                      (self.admin_id, aid))
            c.execute("SET ROLE newco_api")
            c.execute("UPDATE alarm SET ended_at = NULL, updated_at = now() WHERE id = %s", (aid,))   # 上线前的重开语句
            self.assertEqual(self.row(c, aid)[:5], (None, None, None, None, 1))
            self.assertEqual(self.kinds(c, aid)[-1], "reopened")

    # ---------- 14 / 15. 看板接口 ----------
    def _client(self):
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth
        self.su.execute("GRANT USAGE ON SCHEMA public TO newco_api")
        self.su.execute("GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, ingest_batch, roles "
                        "TO newco_api")   # 同 test_admin_db：临时库里 newco_api 没有生产库那样的表授权
        pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                              configure=lambda conn: conn.execute("SET ROLE newco_api"))
        orig, api.pool = api.pool, pool
        tok = auth.new_token()
        self.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) VALUES (%s, %s, now() + interval '1 hour')",
                        (auth.token_hash(tok), self.admin_id))
        client = TestClient(api.app)

        def call(method, path, **kw):
            client.cookies.clear()
            return client.request(method, path, cookies={auth.COOKIE: tok}, **kw)

        def done():
            api.pool = orig
            pool.close()
            self.su.execute("DELETE FROM auth_session WHERE token_hash = %s", (auth.token_hash(tok),))
        return call, done

    def test_14_dashboard_ack(self):
        call, done = self._client()
        try:
            rule = P + "_ack"
            a1, a2, a3 = (self.ins(self.su, rule, s) for s in ("a", "b", "c"))
            self.su.execute("UPDATE alarm SET acked_at = now() - interval '1 hour', acked_by = 'zz-someone' WHERE id = %s", (a3,))
            r = call("POST", f"/api/alarms/{a1}/ack")
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            self.assertEqual(set(body), {"id", "acked", "acked_at"})
            self.assertEqual((body["id"], body["acked"]), (str(a1), True))
            first = self.row(self.su, a1, "acked_at, acked_by, acked_by_id")
            self.assertEqual(first[1:], ("platform-admin", self.admin_id))
            r2 = call("POST", f"/api/alarms/{a1}/ack")   # 幂等：原确认时间、确认人
            self.assertEqual(r2.json(), body)
            self.assertEqual(self.row(self.su, a1, "acked_at, acked_by, acked_by_id"), first)
            self.assertEqual(self.kinds(self.su, a1), ["triggered", "acked"])
            ev = self.su.execute("SELECT actor_id, actor_login FROM alarm_event WHERE alarm_id = %s AND kind = 'acked'",
                                 (a1,)).fetchone()
            self.assertEqual(ev, (self.admin_id, "platform-admin"))
            r = call("POST", "/api/alarms/ack", json={"ids": [a2, a3]})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json(), {"acked": [str(a2), str(a3)], "skipped": []})
            self.assertEqual(self.row(self.su, a2, "acked_by, acked_by_id"), ("platform-admin", self.admin_id))
            self.assertEqual(self.row(self.su, a3, "acked_by, acked_by_id"), ("zz-someone", None))   # 已确认的不改
            self.assertEqual(self.kinds(self.su, a2), ["triggered", "acked"])
            self.assertEqual(self.kinds(self.su, a3), ["triggered", "acked"])
        finally:
            done()
            self.clean()

    def test_15_dashboard_keys_unchanged(self):
        call, done = self._client()
        try:
            rule = P + "_keys"
            aid = self.ins(self.su, rule, "a", "info", "now() - interval '1 hour'", "now() - interval '30 minutes'")
            self.assertEqual(self.row(self.su, aid)[0], None)   # 直接 INSERT 带 ended_at：触发器不拦、不自动关闭
            r = call("GET", "/api/alarms", params={"station_id": str(self.sid), "q": "zz-s16", "status": "all"})
            self.assertEqual(r.status_code, 200, r.text)
            items = [x for x in r.json()["items"] if x["id"] == str(aid)]
            self.assertEqual(len(items), 1)
            self.assertEqual(set(items[0]), ITEM_KEYS)
            r = call("GET", f"/api/alarms/{aid}")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(set(r.json()), ITEM_KEYS | {"window", "series", "points"})
        finally:
            done()
            self.clean()

    # ---------- 16. 第 17 段 PR-0：99zc ② 自动关闭一支读 alarm_level.auto_close，上限 = 上线时刻（方案 s17 §1 验收 1、2） ----------
    def test_16_backfill_auto_close_capped(self):
        rule = P + "_cap"
        c = self.su
        c.execute("SET session_replication_role = replica")   # 不跑触发器：模拟旧代码 / 没被触发器关的行
        try:
            pre = self.ins(c, rule, "a", "info", f"'{LAUNCH}'::timestamptz - interval '2 hours'",
                           f"'{LAUNCH}'::timestamptz - interval '1 hour'")   # 上线前恢复（晚于截止时间）
            post = self.ins(c, rule, "b", "info", f"'{LAUNCH}'::timestamptz + interval '10 minutes'",
                            f"'{LAUNCH}'::timestamptz + interval '20 minutes'")   # 上线后恢复、没被关（例如其间 auto_close 关着）
        finally:
            c.execute("SET session_replication_role = DEFAULT")
        try:
            c.execute("UPDATE alarm_level SET auto_close = false WHERE severity = 'info'")
            self.psql(MIG)
            self.assertEqual(self.row(c, post)[:2], (None, None))   # auto_close 关着：不关
            self.assertEqual(self.row(c, pre)[:2], (None, None))
            c.execute("UPDATE alarm_level SET auto_close = true WHERE severity = 'info'")
            self.psql(MIG)
            self.assertEqual(self.row(c, post)[:2], (None, None))   # 改回 true 再重跑：上限挡住
            self.assertEqual(self.row(c, pre)[1], "legacy")          # 上线前恢复的：原行为保留
            s1 = self.state()
            self.psql(MIG)
            self.psql(MIG_IDX)
            self.assertEqual(self.state(), s1)
        finally:
            c.execute("UPDATE alarm_level SET auto_close = true WHERE severity = 'info'")
            self.clean()

    def test_16b_backfill_auto_close_info_only(self):
        """以后别的级别打开 auto_close（PR-D）再重跑 99zc：上线前已恢复未确认的警告级历史不被关成 legacy。"""
        rule = P + "_capw"
        c = self.su
        c.execute("SET session_replication_role = replica")
        try:
            wid = self.ins(c, rule, "a", "warning", f"'{LAUNCH}'::timestamptz - interval '2 hours'",
                           f"'{LAUNCH}'::timestamptz - interval '1 hour'")
        finally:
            c.execute("SET session_replication_role = DEFAULT")
        orig = c.execute("SELECT auto_close FROM alarm_level WHERE severity = 'warning'").fetchone()[0]
        try:
            c.execute("UPDATE alarm_level SET auto_close = true WHERE severity = 'warning'")
            self.psql(MIG)
            self.assertEqual(self.row(c, wid)[:2], (None, None))
        finally:
            c.execute("UPDATE alarm_level SET auto_close = %s WHERE severity = 'warning'", (orig,))
            self.clean()

    # ---------- 17. 重开时按生效窗口重算 suppressed（方案 s17 §1 验收 3–5） ----------
    def test_17_reopen_into_window_suppresses(self):
        with self.tx() as c:
            rule = P + "_rs"
            c.execute("SET ROLE newco_api")
            self.fire(c, rule)
            aid = self.clear(c, rule)
            self.assertFalse(self.row(c, aid)[5])
            c.execute("RESET ROLE")
            self.win(c)
            c.execute("SET ROLE newco_api")
            self.assertEqual(self.fire(c, rule), [f"reopen {rule}/zz"])
            self.assertTrue(self.row(c, aid)[5])
            self.assertEqual(self.kinds(c, aid), ["triggered", "recovered", "reopened", "suppressed"])

    def test_18_reopen_after_window_unsuppresses(self):
        with self.tx() as c:
            rule = P + "_ru"
            w = self.win(c)
            c.execute("SET ROLE newco_api")
            self.fire(c, rule)
            aid = self.clear(c, rule)
            self.assertTrue(self.row(c, aid)[5])
            c.execute("RESET ROLE")
            c.execute("UPDATE maintenance_window SET ends_at = now(), ended_early_at = now() WHERE id = %s", (w,))   # 提前结束
            c.execute("SET ROLE newco_api")
            self.assertEqual(self.fire(c, rule), [f"reopen {rule}/zz"])
            self.assertFalse(self.row(c, aid)[5])
            self.assertEqual(self.kinds(c, aid), ["triggered", "suppressed", "recovered", "reopened", "unsuppressed"])

    def test_19_reopen_window_unchanged(self):
        with self.tx() as c:
            rule = P + "_rk"
            self.win(c)
            c.execute("SET ROLE newco_api")
            self.fire(c, rule)
            aid = self.clear(c, rule)
            self.assertEqual(self.fire(c, rule), [f"reopen {rule}/zz"])
            self.assertTrue(self.row(c, aid)[5])                     # 窗口一直生效：保持 suppressed，不多写事件
            self.assertEqual(self.kinds(c, aid), ["triggered", "suppressed", "recovered", "reopened"])
            rule2 = P + "_rk2"
            c.execute("RESET ROLE")
            c.execute("UPDATE maintenance_window SET ends_at = now() WHERE station_id = %s AND reason = 'zz-s16'", (self.sid,))
            c.execute("SET ROLE newco_api")
            self.fire(c, rule2)
            bid = self.clear(c, rule2)
            self.fire(c, rule2)
            self.assertFalse(self.row(c, bid)[5])                    # 一直没有窗口：保持 false
            self.assertEqual(self.kinds(c, bid), ["triggered", "recovered", "reopened"])

    def test_19b_refresh_keeps_suppressed(self):
        """窗口已结束、仍在触发的屏蔽告警：10 秒刷新（不带 ended_at，同 apply_alarms）不动 suppressed、不写事件。"""
        with self.tx() as c:
            rule = P + "_rf"
            w = self.win(c)
            c.execute("SET ROLE newco_api")
            self.fire(c, rule)
            aid = self.open_id(c, rule)
            self.assertTrue(self.row(c, aid)[5])
            c.execute("RESET ROLE")
            c.execute("UPDATE maintenance_window SET ends_at = now(), ended_early_at = now() WHERE id = %s", (w,))
            c.execute("SET ROLE newco_api")
            before = self.kinds(c, aid)
            c.execute("UPDATE alarm SET severity = 'warning', title = 'zz-s16', descr = 'd', value = 2.0, threshold = 0.5, "
                      "updated_at = now() WHERE id = %s", (aid,))
            self.assertTrue(self.row(c, aid)[5])
            self.assertEqual(self.kinds(c, aid), before)

    # ---------- 20. run_lifecycle：归档、解除屏蔽各一个保存点，一个出错不挡另一个（方案 s17 §1 验收 6） ----------
    def test_20_lifecycle_steps_isolated(self):
        from psycopg_pool import ConnectionPool

        from newco import alarm_lifecycle as AL
        from newco import diag_task as DT
        pool = ConnectionPool(DSN, min_size=1, max_size=1, open=True, kwargs={"autocommit": True},
                              configure=lambda conn: conn.execute("SET ROLE newco_api"))
        try:
            w = DT.Worker(pool)
            wid = self.win(self.su)
            live = self.ins(self.su, P + "_iso", "a")
            self.assertTrue(self.row(self.su, live)[5])
            self.su.execute("UPDATE maintenance_window SET ends_at = now() WHERE id = %s", (wid,))
            # 真 SQL 错误（不是 Python 异常）：没有保存点时整个事务进入 aborted，解除屏蔽也会失败（PR #56 评审建议）
            with mock.patch.object(AL, "ARCHIVE_SQL", "SELECT 1 / 0 WHERE %s::int >= 0 AND %s::int >= 0"), \
                    self.assertLogs("diag", "ERROR") as logs:
                w.run_lifecycle()
            self.assertIn("archive_expired failed", "\n".join(logs.output))
            self.assertIsInstance(logs.records[0].exc_info[1], self.psycopg.errors.DivisionByZero)   # 库报的错，事务已 aborted
            self.assertFalse(self.row(self.su, live)[5])            # 解除屏蔽照常执行并提交
            self.assertIn("unsuppressed", self.kinds(self.su, live))
            old = self.ins(self.su, P + "_iso", "b", started="now() - interval '9 days'", ended="now() - interval '8 days'")
            with mock.patch.object(AL, "UNSUPPRESS_SQL", "SELECT 1 / 0 WHERE %(sid)s::bigint IS NULL"), \
                    self.assertLogs("diag", "ERROR") as logs:
                for _ in range(50):                                  # 临时库里别的旧行先被关掉（每轮 500）
                    w.run_lifecycle()
                    if self.row(self.su, old)[0]:
                        break
            self.assertIn("unsuppress_expired failed", "\n".join(logs.output))
            self.assertIsInstance(logs.records[0].exc_info[1], self.psycopg.errors.DivisionByZero)   # 库报的错，事务已 aborted
            self.assertEqual(self.row(self.su, old)[1], "expired")  # 归档照常执行并提交
        finally:
            pool.close()
            self.su.execute("DELETE FROM maintenance_window WHERE station_id = %s AND reason = 'zz-s16'", (self.sid,))
            self.clean()


if __name__ == "__main__":
    unittest.main()
