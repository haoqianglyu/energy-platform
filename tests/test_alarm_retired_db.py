"""已移出项目的设备（device.status = retired）不参与告警评估和诊断取数；移出时它名下未恢复的告警自动关闭（P1-06b）。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_alarm_retired_db

没设 TEST_DB_DSN 时跳过（CI 的 python-tests 有临时库）。

自己建一个站（只借演示站的租户和组织节点）：一个刚上报过的网关，两台断数的普通设备 A / B，一台空压机 C 和计量它的电表 M。
对照的是「改设备状态前后，告警评估算出来的应告警集合」：移出 A 只少 A 的那一条，B 的告警一条不少；移回 A 又回来。
"""
import os
import unittest
import uuid

DSN = os.environ.get("TEST_DB_DSN")
SEED_STATION = "st-demo-01"
STATION, GW = "tst-al-retired", "gw-tst-al-retired"
A, B, C, M = "tst-al-a", "tst-al-b", "tst-al-c", "tst-al-m"
# 网关离线阈值放到 1 小时：建站时写的那一条上报在整个类跑完之前都算在线（网关离线会压住测点无数据）
RULES = {"gateway_offline": {"severity": "critical", "max_age_s": 3600}, "point_stale": {"severity": "warning", "max_age_s": 60}}


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AlarmRetiredDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.c = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls._finish)
        cls.clean()
        cls.tenant, ou = cls.c.execute("SELECT tenant_id, org_unit_id FROM station WHERE code = %s", (SEED_STATION,)).fetchone()
        cls.sid = cls.c.execute("INSERT INTO station (tenant_id, org_unit_id, code, name) VALUES (%s, %s, %s, '测试站·移出告警') RETURNING id",
                                (cls.tenant, ou, STATION)).fetchone()[0]
        cls.c.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status) VALUES (%s, %s, %s, '移出告警测试', 'active')",
                      (GW, cls.tenant, cls.sid))
        cls.c.execute("INSERT INTO ingest_batch (tenant_id, gateway_id, session_uuid, seq_from, seq_to, n_rows, ts_recv) "
                      "VALUES (%s, %s, %s, 1, 1, 1, now())", (cls.tenant, GW, uuid.uuid4()))   # 网关在线：测点无数据才会判
        cls.dev = {}
        for code, kind in ((A, "other"), (B, "other"), (C, "compressor"), (M, "meter")):
            cls.dev[code] = cls.c.execute(
                "INSERT INTO device (tenant_id, station_id, code, name, kind, gateway_id) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                (cls.tenant, cls.sid, code, "测试 " + code, kind, GW)).fetchone()[0]
        cls.c.execute("UPDATE device SET measures_device_id = %s WHERE id = %s", (cls.dev[C], cls.dev[M]))
        cls.pt = {}
        for code, key in ((A, "p_x"), (B, "p_x"), (M, "p_total")):   # 都没有数据 = 断数
            cls.pt[code] = cls.c.execute("INSERT INTO point (tenant_id, device_id, key, status) VALUES (%s, %s, %s, 'active') RETURNING id",
                                         (cls.tenant, cls.dev[code], key)).fetchone()[0]

    @classmethod
    def clean(cls):
        st = "(SELECT id FROM station WHERE code = %s)"
        cls.c.execute(f"DELETE FROM alarm WHERE station_id IN {st}", (STATION,))
        cls.c.execute("DELETE FROM ingest_batch WHERE gateway_id = %s", (GW,))
        cls.c.execute(f"DELETE FROM point WHERE device_id IN (SELECT id FROM device WHERE station_id IN {st})", (STATION,))
        cls.c.execute(f"UPDATE device SET measures_device_id = NULL WHERE station_id IN {st}", (STATION,))
        cls.c.execute(f"DELETE FROM device WHERE station_id IN {st}", (STATION,))
        cls.c.execute("DELETE FROM gateway WHERE id = %s", (GW,))
        cls.c.execute("DELETE FROM station WHERE code = %s", (STATION,))

    @classmethod
    def _finish(cls):
        try:
            cls.clean()
        finally:
            cls.c.close()

    def setUp(self):
        self.c.execute("UPDATE device SET status = 'active' WHERE station_id = %s", (self.sid,))
        self.c.execute("DELETE FROM alarm WHERE station_id = %s", (self.sid,))

    def status(self, code, status):
        self.c.execute("UPDATE device SET status = %s WHERE id = %s", (status, self.dev[code]))

    def evaluate(self):
        """告警评估的取数 + 判定（同 Worker.run_alarms 里的两步），返回应告警的 (规则, 对象) 集合。"""
        from newco import diag, diag_task
        ctx = diag_task.station_ctx(self.c, self.tenant, STATION)
        return set(diag.eval_alarms(diag_task.alarm_snapshot(self.c, ctx, RULES, None), RULES))

    def run_round(self, state, t):
        """完整的一轮评估（同 Worker.run_alarms：取未恢复告警 → 取数 → 判定 → 写库）。state 是跨轮的防抖记录，t 是这一轮的时刻（秒）。"""
        from newco import diag, diag_task
        with self.c.transaction():
            ctx = diag_task.station_ctx(self.c, self.tenant, STATION)
            opened = diag_task.open_alarms(self.c, ctx)
            active = diag.eval_alarms(diag_task.alarm_snapshot(self.c, ctx, RULES, None), RULES)
            diag_task.apply_alarms(self.c, ctx, active, opened, state["last"], t, RULES, state["first"], merge_window_s=600)  # 同线上配置

    def alarms_of(self, code):
        return self.c.execute("SELECT id, ended_at IS NULL, close_note FROM alarm WHERE station_id = %s AND subject = %s ORDER BY id",
                              (self.sid, code)).fetchall()

    def test_full_rounds_remove_then_restore(self):
        """走完整的评估轮次：开告警 → 移出 A（关告警）→ 之后的轮次不给 A 重开也不新开，B、M 的告警还是原来那条 → 移回 A 后重新报。"""
        from newco import api_admin_devcfg as devcfg
        state = {"last": {}, "first": {}}
        self.run_round(state, 1000.0)
        a0, b0, m0 = self.alarms_of(A), self.alarms_of(B), self.alarms_of(M)
        self.assertEqual([(x[1], x[2]) for x in a0 + b0 + m0], [(True, None)] * 3)      # 三台各开一条

        with self.c.transaction():      # 移出 A：同一事务里改状态、关告警（同移出接口）
            self.status(A, "retired")
            self.assertEqual(devcfg._close_alarms_on_remove(self.c, self.sid, self.dev[A]), [a0[0][0]])
        for t in (1010.0, 1100.0, 2000.0):
            self.run_round(state, t)
        self.assertEqual(self.alarms_of(A), [(a0[0][0], False, devcfg.REMOVED_NOTE)])   # 还是那一条，已关，没有新开
        self.assertEqual((self.alarms_of(B), self.alarms_of(M)), (b0, m0))              # 在用设备的告警原样开着

        self.status(A, "active")        # 移回：下一轮重新报（新的一条；被关掉的那条不重开）
        self.run_round(state, 3000.0)
        a1 = self.alarms_of(A)
        self.assertEqual([(x[1], x[2]) for x in a1], [(False, devcfg.REMOVED_NOTE), (True, None)])
        # 在合并窗口（10 分钟）内：被系统关掉的那条不重开，新的一条指向它
        self.assertEqual(self.c.execute("SELECT prev_alarm_id FROM alarm WHERE id = %s", (a1[1][0],)).fetchone()[0], a0[0][0])
        self.assertEqual((self.alarms_of(B), self.alarms_of(M)), (b0, m0))

    def test_remove_waits_for_running_evaluation(self):
        """评估一轮和移出用的是同一把锁（键一致）：评估拿着这个站的锁时，移出那边拿不到（等着）；评估这一轮结束后才拿得到。
        没有这把锁的话，移出可以插在评估取数和写告警之间，评估会按旧清单给刚移出的设备新开一条告警。
        真实移出接口确实拿了这把锁、并且先于锁设备行，在 tests/test_devcfg.py 的移出用例里验证。"""
        import psycopg

        from newco import diag_task
        other = psycopg.connect(DSN, autocommit=True)     # 扮演移出接口的那个连接
        try:
            other.execute("SET lock_timeout = '300ms'")
            with self.c.transaction():                    # 评估一轮：事务开头拿锁（同 Worker.run_alarms 里的那条语句）
                self.c.execute("SELECT pg_advisory_xact_lock(%s, id::int) FROM station WHERE tenant_id = %s AND code = %s",
                               (diag_task.ALARM_STATION_LOCK, self.tenant, STATION))
                with self.assertRaises(psycopg.errors.LockNotAvailable), other.transaction():
                    diag_task.lock_alarm_eval(other, self.sid)
            with other.transaction():                     # 评估那一轮结束了：拿得到
                diag_task.lock_alarm_eval(other, self.sid)
        finally:
            other.close()

    def test_cycles_alarm_input_drops_removed_machine(self):
        """「加卸载频繁」用的是上一次诊断结果里的机器（最多旧一分钟）：已不在机器清单里的要筛掉，否则移出时刚关的告警下一轮又开。"""
        from newco import diag_task
        last = {"1h": {"window_s": 3600, "pressure": {"band_mpa": 0.05, "coverage_pct": 100},
                       "machines": [{"id": C, "cycles": 99, "coverage_pct": 100}]}}

        def machines():
            ctx = diag_task.station_ctx(self.c, self.tenant, STATION)
            return [m["id"] for m in diag_task.alarm_snapshot(self.c, ctx, RULES, last)["machines"]]

        self.assertEqual(machines(), [C])
        self.status(C, "retired")
        self.assertEqual(machines(), [])
        self.status(C, "active")
        self.assertEqual(machines(), [C])

    def test_retired_device_leaves_alarm_evaluation(self):
        before = self.evaluate()
        self.assertEqual(before, {("point_stale", A), ("point_stale", B), ("point_stale", M)})

        self.status(A, "retired")
        # 只少 A 的那一条：在用设备 B、M 的告警一条不少
        self.assertEqual(self.evaluate(), before - {("point_stale", A)})

        self.status(A, "active")   # 移回：下一轮评估自动恢复判定
        self.assertEqual(self.evaluate(), before)

    def test_point_measuring_retired_device_not_evaluated(self):
        """B 上有一路测点量的是空压机 C（通道型模块接着 C 的传感器）。C 移出后这一路不再判，B 自己的测点照判。"""
        from newco import diag_task
        self.c.execute("INSERT INTO point (tenant_id, device_id, key, status, measures_device_id) VALUES (%s, %s, 'p_c', 'active', %s)",
                       (self.tenant, self.dev[B], self.dev[C]))
        try:
            def stale_keys():
                ctx = diag_task.station_ctx(self.c, self.tenant, STATION)
                return sorted(diag_task.alarm_snapshot(self.c, ctx, RULES, None)["stale"].get(B, []))

            self.assertEqual(stale_keys(), ["p_c", "p_x"])
            self.status(C, "retired")
            self.assertEqual(stale_keys(), ["p_x"])
            self.status(C, "active")
            self.assertEqual(stale_keys(), ["p_c", "p_x"])
        finally:
            self.c.execute("DELETE FROM point WHERE device_id = %s AND key = 'p_c'", (self.dev[B],))

    def test_station_ctx_excludes_retired(self):
        from newco import diag_task

        def ctx():
            x = diag_task.station_ctx(self.c, self.tenant, STATION)
            return {m["code"]: m["p_pid"] for m in x["machines"]}, set(x["points"])

        every = {f"{A}:p_x", f"{B}:p_x", f"{M}:p_total"}
        self.assertEqual(ctx(), ({C: self.pt[M]}, every))
        self.status(M, "retired")     # 电表移出：机器还在，但没有功率测点了（不再拿已移出的表给它算加卸载）
        self.assertEqual(ctx(), ({C: None}, every - {f"{M}:p_total"}))
        self.status(M, "active")
        self.status(C, "retired")     # 机器移出：不再是这个站的机器，电表自己的测点照旧
        self.assertEqual(ctx(), ({}, every))
        self.status(C, "active")
        self.assertEqual(ctx(), ({C: self.pt[M]}, every))

    def open_alarm(self, code, severity="warning", rule="point_stale"):
        return self.c.execute(
            "INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at) "
            "VALUES (%s, %s, %s, %s, %s, '测试告警', now() - interval '1 hour') RETURNING id, device_id",
            (self.tenant, self.sid, rule, code, severity)).fetchone()

    def test_remove_closes_open_alarms_of_that_device(self):
        from newco import api_admin_devcfg as devcfg
        a_warn, a_dev = self.open_alarm(A)
        a_info, _ = self.open_alarm(A, "info", "plug_off")          # 提示级：恢复时触发器会自动关成 auto_recovered
        b_warn, _ = self.open_alarm(B)
        a_unreg, _ = self.open_alarm(A, "warning", "unregistered_device")   # 只看拒收记录的规则：不关，网关停报后自己恢复
        site, site_dev = self.open_alarm("", "warning", "pressure_low")   # 站级告警，不属于任何设备
        self.assertEqual((a_dev, site_dev), (self.dev[A], None))

        with self.c.transaction():
            closed = devcfg._close_alarms_on_remove(self.c, self.sid, self.dev[A])
        self.assertEqual(closed, sorted([a_warn, a_info]))

        rows = {r[0]: r[1:] for r in self.c.execute(
            "SELECT id, ended_at IS NOT NULL, closed_at IS NOT NULL, close_reason, close_note, closed_by FROM alarm WHERE station_id = %s",
            (self.sid,)).fetchall()}
        for aid in (a_warn, a_info):   # 已恢复 + 已关闭，原因 other、备注「设备已移出」、关闭人为空（系统）；提示级也不是 auto_recovered
            self.assertEqual(rows[aid], (True, True, "other", devcfg.REMOVED_NOTE, None))
        for aid in (b_warn, site, a_unreg):     # 别的设备的告警、站级告警、A 的「未登记设备」原样开着
            self.assertEqual(rows[aid], (False, False, None, None, None))
        events = self.c.execute("SELECT kind, detail FROM alarm_event WHERE alarm_id = %s AND kind IN ('recovered', 'closed') ORDER BY id",
                                (a_warn,)).fetchall()
        self.assertEqual([e[0] for e in events], ["recovered", "closed"])
        self.assertEqual(events[1][1], {"reason": "other", "note": devcfg.REMOVED_NOTE})
        # 再调一次没有可关的
        with self.c.transaction():
            self.assertEqual(devcfg._close_alarms_on_remove(self.c, self.sid, self.dev[A]), [])


if __name__ == "__main__":
    unittest.main()
