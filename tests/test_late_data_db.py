"""断网几天后补传：分钟 / 小时 / 日聚合、电量、诊断小时聚合都要和「没断过网」一样（99zzp-late-data.sql、ingest.mark_late、diag_task.run_late）。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test [TEST_INGEST_DSN=postgresql://newco_ingest:...] python -m unittest tests.test_late_data_db

没设 TEST_DB_DSN 时跳过。自己建站、网关、设备，走真的 Store.write_batch，用完删掉。样本 5 分钟一条、功率恒定 60 kW，
所以每个满小时都该是 60 kWh、有效 3600 秒。
"""
import os
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

from newco import diag_task as DT
from newco import energy as E
from tests.test_ingest_db import iso

DSN = os.environ.get("TEST_DB_DSN")
INGEST_DSN = os.environ.get("TEST_INGEST_DSN") or DSN
SH = ZoneInfo("Asia/Shanghai")
H, D, STEP = timedelta(hours=1), timedelta(days=1), timedelta(minutes=5)
KW = 60.0
TABLES = (("telemetry_1m", "1 minute"), ("telemetry_1h", "1 hour"), ("telemetry_1d", "1 day"))


def floor_h(t):
    return t.replace(minute=0, second=0, microsecond=0)


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class LateDataDbTest(unittest.TestCase):
    def setUp(self):
        import psycopg

        from newco.ingest import Store
        self.c = psycopg.connect(DSN, autocommit=True)
        self.addCleanup(self.c.close)
        self.api = psycopg.connect(DSN, autocommit=True)      # 诊断任务用的库账号：顺带验授权
        self.api.execute("SET ROLE newco_api")
        self.addCleanup(self.api.close)
        self.pause_jobs()
        self.now = datetime.now(timezone.utc)
        self.tenant, ou = self.q("SELECT tenant_id, org_unit_id FROM station WHERE code = 'st-demo-01'")
        self.code = f"zz-late-{uuid.uuid4().hex[:8]}"
        self.gw = self.code + "-gw"
        self.sid, = self.q("INSERT INTO station (tenant_id, org_unit_id, code, name, timezone) VALUES (%s, %s, %s, '测试站·补传', "
                           "'Asia/Shanghai') RETURNING id", self.tenant, ou, self.code)
        self.addCleanup(self.drop_station)
        self.c.execute("INSERT INTO gateway (id, tenant_id, station_id) VALUES (%s, %s, %s)", (self.gw, self.tenant, self.sid))
        comp = self.dev("c1", "compressor", '{"rated_kw": 75, "drive": "fixed", "fad_m3min": 13}')
        self.meter = self.dev("m1", "meter", measures=comp)
        self.p, self.e = self.point(self.meter, "p_total"), self.point(self.meter, "energy_imp_kwh")
        self.tank = self.point(self.dev("ai8-01", "ai_module"), "p_tank")
        self.pids = [self.p, self.e, self.tank]
        self.c.execute("INSERT INTO energy_meter (device_id, is_total) VALUES (%s, true)", (self.meter,))
        self.store = Store(INGEST_DSN, enforce=False)
        self.addCleanup(lambda: self.store.conn and self.store.conn.close())
        self.session, self.seq = str(uuid.uuid4()), 1
        self.cfg, self.cache = DT.load_yaml("diag.yaml"), DT.SlotCache()
        p = mock.patch.object(DT, "LATE_SETTLE_S", 0)
        p.start()
        self.addCleanup(p.stop)

    # ---------- 造数据 ----------
    def q(self, sql, *a):
        return self.c.execute(sql, a).fetchone()

    def pause_jobs(self):
        """停掉后台刷新，免得和测试里手动跑的撞上；跑完恢复。"""
        self.jobs = self.c.execute(
            "SELECT job_id, hypertable_name, config, scheduled FROM timescaledb_information.jobs "
            "WHERE proc_name = 'policy_refresh_continuous_aggregate' ORDER BY job_id").fetchall()
        for j, _, _, on in self.jobs:
            self.c.execute("SELECT alter_job(%s, scheduled => false)", (j,))
            self.addCleanup(lambda j=j, on=on: self.c.execute("SELECT alter_job(%s, scheduled => %s)", (j, on)))
        for _ in range(100):
            if not self.q("SELECT count(*) FROM timescaledb_information.job_stats WHERE job_status = 'Running' AND job_id = ANY(%s)",
                          [j[0] for j in self.jobs])[0]:
                return
            time.sleep(0.2)
        self.fail("后台刷新一直没停下来")

    def dev(self, code, kind, rated="{}", measures=None):
        return self.q("INSERT INTO device (tenant_id, station_id, code, name, kind, rated, measures_device_id, gateway_id) "
                      "VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s) RETURNING id",
                      self.tenant, self.sid, code, code, kind, rated, measures, self.gw)[0]

    def point(self, did, key):
        return self.q("INSERT INTO point (tenant_id, device_id, key, status, expected_interval_s) VALUES (%s, %s, %s, 'active', 300) "
                      "RETURNING id", self.tenant, did, key)[0]

    def drop_station(self):
        c, s = self.c, (self.sid,)
        c.execute("DELETE FROM telemetry WHERE point_id = ANY(%s)", (self.pids,))
        c.execute("DELETE FROM ingest_batch WHERE gateway_id = %s", (self.gw,))
        c.execute("DELETE FROM point WHERE id = ANY(%s)", (self.pids,))
        c.execute("DELETE FROM diag_hourly WHERE station_id = %s", s)
        c.execute("DELETE FROM diag_result WHERE station_id = %s", s)
        c.execute("DELETE FROM energy_meter WHERE device_id = %s", (self.meter,))
        c.execute("UPDATE device SET measures_device_id = NULL WHERE station_id = %s", s)
        c.execute("DELETE FROM device WHERE station_id = %s", s)
        c.execute("DELETE FROM gateway WHERE id = %s", (self.gw,))
        c.execute("DELETE FROM station WHERE id = %s", s)

    def send(self, t0, t1, backfill, kw=KW):
        """[t0, t1) 每 5 分钟一条，60 条一批，和网关一样发。返回每批的结果。"""
        ts, t = [], t0
        while t < t1:
            ts.append(t)
            t += STEP
        out = []
        for i in range(0, len(ts), 60):
            part = ts[i:i + 60]
            msg = {"v": 1, "gateway": self.gw, "session": self.session, "seq_from": self.seq, "seq_to": self.seq + len(part) - 1,
                   "cfg_version": "test", "samples": [
                       {"seq": self.seq + k, "ts": iso(t), "time_quality": "SYNCED", "time_source": "gateway", "points": [
                           {"d": "m1", "k": "p_total", "v": kw, "q": "GOOD", "u": "kW"},
                           {"d": "m1", "k": "energy_imp_kwh", "v": 1000 + KW * ((t - self.zero) / H), "q": "GOOD", "u": "kWh"},
                           {"d": "ai8-01", "k": "p_tank", "v": 0.7, "q": "GOOD", "u": "MPa"}]} for k, t in enumerate(part)]}
            self.seq += len(part)
            self.last_msg = msg
            out.append(self.store.write_batch(self.tenant, self.code, self.gw, msg, backfill=backfill))
        return out

    # ---------- 后台任务 ----------
    def run_policies(self, now):
        """把库里登记的刷新策略各跑一遍。now 是过去的日子时按策略的窗口换算（策略自己只认数据库的当前时间）。"""
        for j, view, cfg, _ in self.jobs:
            if now == self.now:
                self.c.execute("CALL run_job(%s)", (j,))
                if cfg["end_offset"] != "3 days":
                    # 最近几小时策略还没算到，平时由实时聚合补上；测试库里别的测试把聚合算到了更后面时补不上，这里补算一次
                    lo = floor_h(now) - 3 * H
                    self.c.execute("CALL refresh_continuous_aggregate(%s, %s::timestamptz, %s::timestamptz)",
                                   (view, lo.replace(hour=0) if view == "telemetry_1d" else lo, floor_h(now) + 2 * D))
            else:
                # 两条首尾相接，卡在交界上的那一格策略自己会往后多算一格（test_four / six_days_offline_to_now 真跑作业验到），这里照做。
                # 近的那条算到 now 之后：真跑时最近一小时由实时聚合补上，日子在过去就补不上了
                hi = now - 3 * D + D if cfg["end_offset"] == "3 days" else floor_h(now) + 2 * D
                self.c.execute("CALL refresh_continuous_aggregate(%s, %s::timestamptz - %s::interval, %s::timestamptz)",
                               (view, now, cfg["start_offset"], hi))

    def run_late(self, now):
        ctx = DT.station_ctx(self.api, self.tenant, self.code)
        total = 0
        for _ in range(40):
            n = DT.run_late(self.api, ctx, self.cfg, self.cache, now)
            total += n
            if not n:
                return total
        self.fail("迟到的小时一直算不完")

    def diag_rows(self, t0, t1):
        return self.c.execute("SELECT subject, hour, good_s, load_s, kwh, cycles, p50 FROM diag_hourly WHERE station_id = %s "
                              "AND hour >= %s AND hour < %s ORDER BY 1, 2", (self.sid, t0, t1)).fetchall()

    def diff(self, t0, t1):
        """三层聚合和原始数据逐格比，返回对不上的。"""
        bad = []
        for tbl, width in TABLES:
            bad += [(tbl, *r) for r in self.c.execute(
                f"WITH r AS (SELECT point_id, time_bucket(%(w)s::interval, time) AS bucket, count(*) AS n, avg(value) AS v FROM telemetry "
                "  WHERE point_id = ANY(%(p)s) AND time >= %(a)s AND time < %(b)s GROUP BY 1, 2), "
                f"a AS (SELECT point_id, bucket, n, avg AS v FROM {tbl} WHERE point_id = ANY(%(p)s) AND bucket >= %(a)s AND bucket < %(b)s) "
                "SELECT point_id, bucket, r.n, a.n FROM r FULL JOIN a USING (point_id, bucket) "
                "WHERE r.n IS DISTINCT FROM a.n OR abs(r.v - a.v) > 1e-6", {"w": width, "p": self.pids, "a": t0, "b": t1}).fetchall()]
        return bad

    def kwh(self, t0, t1, now):
        got = E.compute(self.c, E.load_meters(self.c, self.sid), t0, t1, now, SH)[self.meter]
        return sum(got.kwh.values())

    def outage(self, now, days):
        """断网 days 天：之前正常，恢复后实时数据先到、缓存再补传。返回 (开头, 断网起, 断网止)。"""
        up = floor_h(now) - 2 * H               # 恢复的时刻
        down = up - days * D                    # 断网的时刻
        start = (down - 30 * H).replace(hour=0)
        self.zero = start
        self.send(start, down, backfill=True)
        self.c.execute("DELETE FROM diag_late_hour WHERE station_id = %s", (self.sid,))   # 断网前那段当作正常数据
        for v, _ in TABLES:
            self.c.execute("CALL refresh_continuous_aggregate(%s, %s::timestamptz, %s::timestamptz)", (v, start, floor_h(now) + 2 * D))
        ctx = DT.station_ctx(self.api, self.tenant, self.code)
        DT.refresh_hourly(self.api, ctx, self.cfg, now, since=start)    # 断网期间诊断照跑，写下一串 0
        self.assertEqual({r[2] for r in self.diag_rows(down + H, up)}, {0})
        self.send(up, floor_h(now), backfill=False)
        self.run_policies(now)
        self.assertEqual(set(self.send(down, up, backfill=True)), {"ok"})
        return start, down, up

    def check(self, now, days):
        start, down, up = self.outage(now, days)
        day1 = (floor_h(now) + D).replace(hour=0)
        self.run_policies(now)
        self.assertEqual(self.diff(start, day1), [])
        end = floor_h(now)
        hours = int((end - start) / H)
        # 第一个小时前面没有读数，只算小时内的 55 分钟
        self.assertAlmostEqual(self.kwh(start, end, now), KW * (hours - 1) + KW * 55 / 60, places=3)
        self.assertGreaterEqual(self.run_late(now), days * 24)
        rows = self.diag_rows(start, end - H)
        self.assertEqual({(r[0], r[2], r[3], round(r[4], 3)) for r in rows if r[0] == "c1"}, {("c1", 3600, 3600, KW)})
        self.assertEqual({(r[2], round(r[6], 3)) for r in rows if r[0] == "_pressure"}, {(3600, 0.7)})
        self.assertEqual(self.q("SELECT count(*) FROM diag_late_hour WHERE station_id = %s", self.sid), (0,))
        # 再来一遍：整批重发判重、不再登记；作业重跑，三层和诊断都不变
        before = [self.c.execute(f"SELECT * FROM {t} WHERE point_id = ANY(%s) ORDER BY 1, 2", (self.pids,)).fetchall() for t, _ in TABLES]
        self.assertEqual(self.store.write_batch(self.tenant, self.code, self.gw, self.last_msg, backfill=True), "dup")
        self.run_policies(now)
        self.assertEqual(self.run_late(now), 0)
        self.assertEqual([self.c.execute(f"SELECT * FROM {t} WHERE point_id = ANY(%s) ORDER BY 1, 2", (self.pids,)).fetchall()
                          for t, _ in TABLES], before)
        self.assertEqual(self.diag_rows(start, end - H), rows)

    # ---------- 用例 ----------
    def test_three_days_offline(self):
        self.check(self.now, 3)

    def test_seven_days_offline(self):
        self.check(self.now, 7)

    def test_four_days_offline_across_days(self):
        self.check(self.now, 4)

    def test_six_days_offline_to_now(self):
        self.check(self.now, 6)

    def test_six_days_offline_across_month(self):
        first = self.now.astimezone(SH).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if self.now - first < 4 * D:            # 本月才开始几天：用上个月的月初
            first = (first - D).replace(day=1)
        now = (first + 3 * D + 10 * H).astimezone(timezone.utc)
        self.check(now, 6)
        days = E.compute(self.c, E.load_meters(self.c, self.sid), (first - D).astimezone(timezone.utc),
                         (first + D).astimezone(timezone.utc), now, SH)[self.meter].kwh
        by_month = {}
        for h, v in days.items():
            by_month[h.astimezone(SH).month] = by_month.get(h.astimezone(SH).month, 0) + v
        self.assertEqual({m: round(v, 3) for m, v in by_month.items()}, {(first - D).month: 24 * KW, first.month: 24 * KW})

    def test_compressed_chunks(self):
        """原始数据 3 天后压缩、分钟聚合 7 天后压缩：补传写进、刷新到已压缩的块，照样算得对。"""
        start, down, up = self.outage(self.now, 6)
        mat, = self.q("SELECT materialization_hypertable_name FROM timescaledb_information.continuous_aggregates WHERE view_name = 'telemetry_1m'")
        for tbl in ("telemetry", mat):
            chunks = self.c.execute(
                "SELECT format('%%I.%%I', chunk_schema, chunk_name) FROM timescaledb_information.chunks WHERE hypertable_name = %s "
                "AND range_start < %s AND range_end > %s", (tbl, down + 2 * D, down)).fetchall()
            self.assertTrue(chunks, tbl)
            for ch, in chunks:
                self.c.execute("SELECT compress_chunk(%s::regclass, if_not_compressed => true)", (ch,))
        t = down + D
        self.assertEqual(self.send(t + timedelta(minutes=1), t + H, backfill=True), ["ok"])   # 错开 1 分钟：都是新样本
        self.run_policies(self.now)
        self.assertEqual(self.diff(start, (floor_h(self.now) + D).replace(hour=0)), [])

    def test_aggregates_survive_raw_retention(self):
        """原始数据过了保留期被删：窗口（10 天）够不着，聚合和诊断都不会被冲成 0。"""
        old = floor_h(self.now) - 40 * D
        self.zero = old
        self.send(old, old + 5 * H, backfill=True)
        for v, _ in TABLES:
            self.c.execute("CALL refresh_continuous_aggregate(%s, %s::timestamptz, %s::timestamptz)", (v, old - 2 * D, old + 2 * D))
        ctx = DT.station_ctx(self.api, self.tenant, self.code)
        DT.refresh_hourly(self.api, ctx, self.cfg, self.now, since=old, until=old + 5 * H)
        diag = self.diag_rows(old, old + 5 * H)
        agg = [self.c.execute(f"SELECT * FROM {t} WHERE point_id = ANY(%s) ORDER BY 1, 2", (self.pids,)).fetchall() for t, _ in TABLES]
        self.assertTrue(all(agg) and diag)
        self.c.execute("DELETE FROM telemetry WHERE point_id = ANY(%s)", (self.pids,))
        self.run_policies(self.now)
        self.assertEqual(self.run_late(self.now), 0)          # 14 天以前的小时不重算，登记直接清掉
        self.assertEqual(self.q("SELECT count(*) FROM diag_late_hour WHERE station_id = %s", self.sid), (0,))
        self.assertEqual([self.c.execute(f"SELECT * FROM {t} WHERE point_id = ANY(%s) ORDER BY 1, 2", (self.pids,)).fetchall()
                          for t, _ in TABLES], agg)
        self.assertEqual(self.diag_rows(old, old + 5 * H), diag)

    def test_late_recompute_keeps_better_rows(self):
        """这台机后来换了电表（新表那几天没有数据，或只试采了 10 分钟）：补传触发重算时，原来算好的小时不被覆盖；重跑也一样。"""
        h = floor_h(self.now) - 5 * D
        self.zero = h
        self.send(h, h + 2 * H, backfill=True)
        self.run_late(self.now)
        rows = self.diag_rows(h, h + 2 * H)
        self.assertEqual({r[2] for r in rows}, {3600})
        self.c.execute("UPDATE device SET measures_device_id = NULL WHERE id = %s", (self.meter,))
        new = self.dev("m2", "meter", measures=self.q("SELECT id FROM device WHERE station_id = %s AND code = 'c1'", self.sid)[0])
        self.pids.append(self.point(new, "p_total"))
        self.send(h + timedelta(minutes=1), h + H, backfill=True)
        self.assertGreater(self.run_late(self.now), 0)
        c1 = [r for r in rows if r[0] == "c1"]
        self.assertEqual([r for r in self.diag_rows(h, h + 2 * H) if r[0] == "c1"], c1)
        self.c.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) SELECT %s::timestamptz + n * interval '5 minutes', %s, %s, 50, 'GOOD', 'SYNCED' "
                       "FROM generate_series(0, 2) n", (h, self.tenant, self.pids[-1]))
        for _ in range(2):
            self.c.execute("INSERT INTO diag_late_hour (station_id, hour, marked_at) VALUES (%s, %s, now() - interval '5 minutes')", (self.sid, h))
            self.assertEqual(self.run_late(self.now), 1)
            self.assertEqual([r for r in self.diag_rows(h, h + 2 * H) if r[0] == "c1"], c1)

    def test_late_bad_samples_shrink_hour(self):
        """补来的是坏质量样本：前一个好样本管的时间变短，诊断跟着变小，不留旧值。"""
        h = floor_h(self.now) - 5 * D
        self.zero = h
        self.send(h, h + H, backfill=True)
        self.run_late(self.now)
        self.assertEqual({r[2] for r in self.diag_rows(h, h + H)}, {3600})
        t = h + timedelta(minutes=31)            # 好样本之后 1 分钟坏了，到下一个好样本之前的 4 分钟不算
        self.c.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) SELECT %s, %s, unnest(%s::int[]), NULL, 'BAD_COMM', 'SYNCED'",
                       (t, self.tenant, [self.p, self.tank]))
        self.c.execute("INSERT INTO diag_late_hour (station_id, hour, marked_at) VALUES (%s, %s, now() - interval '5 minutes')", (self.sid, h))
        self.assertEqual(self.run_late(self.now), 1)
        rows = {r[0]: (r[2], r[4]) for r in self.diag_rows(h, h + H)}
        self.assertEqual((rows["c1"], rows["_pressure"][0]), ((3360, 56), 3360))

    def worker(self):
        from psycopg_pool import ConnectionPool
        pool = ConnectionPool(DSN, min_size=1, max_size=1, open=True, kwargs={"autocommit": True},      # 同 api 进程的连接池
                              configure=lambda c: c.execute("SET ROLE newco_api"))
        self.addCleanup(pool.close)
        return DT.Worker(pool, [(self.tenant, self.code)])

    def left(self):
        return self.q("SELECT count(*) FROM diag_late_hour WHERE station_id = %s", self.sid)[0]

    def test_worker_recomputes_late_hours(self):
        """后台任务的真入口：跑一轮诊断就把迟到的小时算掉。"""
        h = floor_h(self.now) - 5 * D
        self.zero = h
        self.send(h, h + 2 * H, backfill=True)
        self.worker().run_diag()
        self.assertEqual(self.left(), 0)
        self.assertEqual({r[2] for r in self.diag_rows(h, h + 2 * H)}, {3600})

    def test_worker_survives_bad_hour(self):
        """某个小时一直算出错：这一轮诊断结果照写，后面的小时照算，出错的那个隔一会儿再试。"""
        h = floor_h(self.now) - 5 * D
        self.zero = h
        self.send(h, h + 3 * H, backfill=True)
        real, tries = DT.refresh_hourly, []

        def boom(c, ctx, cfg, now, **k):
            if k.get("since") == h:
                tries.append(1)
                c.execute("SELECT 1 / 0")
            return real(c, ctx, cfg, now, **k)
        w = self.worker()
        with mock.patch.object(DT, "refresh_hourly", boom), self.assertLogs(DT.log, "ERROR"):
            w.run_diag()
            w.run_diag()
            self.assertEqual((len(tries), self.left()), (1, 1))
            self.assertEqual({r[2] for r in self.diag_rows(h + H, h + 3 * H)}, {3600})
            self.assertGreater(self.q("SELECT count(*) FROM diag_result WHERE station_id = %s", self.sid)[0], 0)
            w.late_bad.clear()                      # 到了再试的时候
            w.run_diag()
            self.assertEqual(len(tries), 2)
        w.late_bad.clear()
        w.run_diag()
        self.assertEqual(self.left(), 0)

    def test_worker_backs_off_when_all_slow(self):
        """时间花完一个小时都没算成（查询普遍超时）：整个站歇一会儿，不每轮都换一个小时再等；登记都留着，恢复后算完。"""
        h = floor_h(self.now) - 5 * D
        self.zero = h
        self.send(h, h + 3 * H, backfill=True)
        left, tries, w = self.left(), [], self.worker()

        def slow(c, ctx, cfg, now, **k):
            if k.get("grow_only"):
                tries.append(1)
                raise TimeoutError("zz")
        with mock.patch.object(DT, "refresh_hourly", slow), mock.patch.object(DT, "LATE_BUDGET_S", -1), self.assertLogs(DT.log, "ERROR"):
            w.run_diag()
            w.run_diag()
        self.assertEqual((len(tries), self.left()), (1, left))
        w.late_bad.clear()
        w.late_retry.clear()
        w.run_diag()
        self.assertEqual(self.left(), 0)

    def test_worker_one_slow_hour_does_not_block(self):
        """只有最早那个小时一直超时：整个站歇过一次以后，后面的照样算完。"""
        h = floor_h(self.now) - 5 * D
        self.zero = h
        self.send(h, h + 3 * H, backfill=True)
        real, w, clock = DT.refresh_hourly, self.worker(), [0.0]
        mono = time.monotonic

        def slow(c, ctx, cfg, now, **k):
            if k.get("grow_only") and k.get("since") == h:
                clock[0] += 16
                raise TimeoutError("zz")
            return real(c, ctx, cfg, now, **k)
        with mock.patch.object(DT, "refresh_hourly", slow), mock.patch.object(DT, "_time", mock.Mock(monotonic=lambda: mono() + clock[0])), \
                self.assertLogs(DT.log, "ERROR"):
            w.run_diag()
            self.assertGreater(self.left(), 1)
            clock[0] += DT.LATE_BACKOFF_S + 1
            w.run_diag()
        self.assertEqual(self.left(), 1)

    def test_worker_scene_station_only_clears(self):
        """场景模块站不用诊断小时聚合：登记清掉，不重算。"""
        h = floor_h(self.now) - 5 * D
        self.zero = h
        self.send(h, h + H, backfill=True)
        w, ctx = self.worker(), DT.station_ctx(self.api, self.tenant, self.code)
        w.run_late(self.api, (self.tenant, self.code), ctx, "chiller")
        self.assertEqual((self.left(), self.diag_rows(h, h + H)), (0, []))

    def test_mark_only_late_hours(self):
        """实时数据不登记；刚过整点到的上一小时尾巴也不登记；迟到的登记那个小时和后一个小时。"""
        marks = lambda: [r[0] for r in self.c.execute(  # noqa: E731
            "SELECT hour FROM diag_late_hour WHERE station_id = %s ORDER BY 1", (self.sid,)).fetchall()]
        self.zero = self.now - 10 * D
        t = self.now - timedelta(minutes=2)
        self.send(t, t + STEP, backfill=False)
        self.assertEqual(marks(), [])
        h = floor_h(self.now) - 30 * H
        self.send(h + timedelta(minutes=5), h + timedelta(minutes=10), backfill=True)
        self.assertEqual(marks(), [h, h + H])

    def test_new_data_during_recompute_is_not_lost(self):
        """正在算某个小时，又来了一批：登记不能被删掉，下一轮再算。"""
        h = floor_h(self.now) - 5 * D
        self.zero = h
        self.send(h, h + timedelta(minutes=30), backfill=True)
        real, sent = DT.refresh_hourly, []

        def slow(*a, **k):
            n = real(*a, **k)
            if not sent:
                sent.append(self.send(h + timedelta(minutes=30), h + H, backfill=True))
            return n
        ctx = DT.station_ctx(self.api, self.tenant, self.code)
        with mock.patch.object(DT, "refresh_hourly", slow):
            DT.run_late(self.api, ctx, self.cfg, self.cache, self.now)
        self.assertGreater(self.q("SELECT count(*) FROM diag_late_hour WHERE station_id = %s AND hour = %s", self.sid, h)[0], 0)
        self.run_late(self.now)
        self.assertEqual({r[2] for r in self.diag_rows(h, h + H)}, {3600})

    def test_leak_slots_forgotten(self):
        cache = DT.SlotCache()
        h = datetime(2026, 12, 1, 17, tzinfo=timezone.utc)
        keys = [(1, h - timedelta(minutes=m)) for m in (60, 30, 0)] + [(1, h + timedelta(minutes=30)), (1, h + H), (2, h)]
        cache.d = dict.fromkeys(keys)
        cache.forget(1, h)
        self.assertEqual(list(cache.d), [keys[0], keys[4], keys[5]])

    def test_ingest_goes_on_without_the_table(self):
        """代码先上、迁移还没跑：迟到样本照常入库。"""
        h = floor_h(self.now) - 5 * D
        self.zero = h
        self.c.execute("ALTER TABLE diag_late_hour RENAME TO diag_late_hour_x")
        try:
            self.assertEqual(self.send(h, h + H, backfill=True), ["ok"])
        finally:
            self.c.execute("ALTER TABLE diag_late_hour_x RENAME TO diag_late_hour")
        self.assertEqual(self.q("SELECT count(*) FROM telemetry WHERE point_id = %s", self.p), (12,))

    def test_old_migrations_rerun(self):
        """新环境第一次部署会把 95、99i 再跑一遍：三条新策略在，不能报窗口重叠，也不能多出一条。"""
        for view, end in (("telemetry_1m", "1 minute"), ("telemetry_1h", "1 hour"), ("telemetry_1d", "1 hour")):
            self.c.execute("SELECT add_continuous_aggregate_policy(%s, start_offset => INTERVAL '3 days', end_offset => %s::interval, "
                           "schedule_interval => INTERVAL '30 minutes', if_not_exists => true)", (view, end))
        got = self.c.execute("SELECT hypertable_name, config->>'start_offset' FROM timescaledb_information.jobs "
                             "WHERE proc_name = 'policy_refresh_continuous_aggregate' ORDER BY 1, 2").fetchall()
        self.assertEqual(got, [(v, d) for v in ("telemetry_1d", "telemetry_1h", "telemetry_1m") for d in ("10 days", "3 days")])


if __name__ == "__main__":
    unittest.main()
