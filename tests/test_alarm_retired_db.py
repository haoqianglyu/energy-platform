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
RULES = {"gateway_offline": {"severity": "critical", "max_age_s": 60}, "point_stale": {"severity": "warning", "max_age_s": 60}}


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
        for aid in (b_warn, site):     # 别的设备的告警、站级告警原样开着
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
