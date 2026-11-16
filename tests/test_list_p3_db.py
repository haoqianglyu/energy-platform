"""列表分页 P3（流水类：操作日志、设备履历、AI 巡检、日报目录）数据库测试。没设 TEST_DB_DSN 时跳过（服务器临时库跑）。"""
import os
import unittest
from datetime import datetime, timedelta, timezone

DSN = os.environ.get("TEST_DB_DSN")
BJ = timezone(timedelta(hours=8))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ListP3DbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth
        cls.api, cls.auth = api, auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.su.execute("GRANT USAGE ON SCHEMA public TO newco_api")
        cls.su.execute("GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, ingest_batch, roles "
                       "TO newco_api")
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.tok = auth.new_token()
        n = cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                           "FROM users WHERE login = 'platform-admin'", (auth.token_hash(cls.tok),)).rowcount
        assert n == 1, "临时库里没有 platform-admin"
        cls.sid, cls.site = cls.su.execute("SELECT id, code FROM station ORDER BY id LIMIT 1").fetchone()
        # 操作日志 130 条：两两同一时刻（检验 id 兜底），跨 2026-10-01 … 10-03（北京时间）
        t0 = datetime(2026, 10, 1, 0, 30, tzinfo=BJ)
        cls.audit_at = []
        for i in range(130):
            at = t0 + timedelta(minutes=41 * (i // 2))
            cls.audit_at.append(at)
            cls.su.execute("INSERT INTO audit_log (at, actor_login, actor_role, action, target_type, target_id, result) "
                           "VALUES (%s, 'zz-p3', 'platform_admin', 'zz.p3', 'zzp3', %s, 'ok')", (at, str(i)))
        # 日报 45 份（每天一份，第 3 天重跑过一次），巡检 3 条在 2026-09-10
        tz_t = cls.su.execute("SELECT tenant_id FROM station WHERE id = %s", (cls.sid,)).fetchone()[0]
        d0 = datetime(2026, 8, 1, tzinfo=BJ)
        for i in range(45):
            for rerun in ((0, 1) if i == 2 else (0,)):
                cls.su.execute("INSERT INTO agent_insight (tenant_id, station_id, site, kind, trigger, created_at, period_start, "
                               "period_end, status, payload) VALUES (%s, %s, %s, 'daily_report', 'manual', %s, %s, %s, 'ok', "
                               "'{\"findings\": [{\"level\": \"提示\"}]}')",
                               (tz_t, cls.sid, cls.site, d0 + timedelta(days=i + 1, minutes=rerun), d0 + timedelta(days=i),
                                d0 + timedelta(days=i + 1)))
        for h in (1, 2, 3):
            t = datetime(2026, 9, 10, h, tzinfo=BJ)
            cls.su.execute("INSERT INTO agent_insight (tenant_id, station_id, site, kind, trigger, created_at, period_start, "
                           "period_end, status, payload) VALUES (%s, %s, %s, 'patrol', 'manual', %s, %s, %s, 'ok', '{}')",
                           (tz_t, cls.sid, cls.site, t, t - timedelta(hours=1), t))
        a = cls.su.execute("SELECT id, status FROM device_asset ORDER BY id LIMIT 1").fetchone()
        m = cls.su.execute("SELECT id FROM device_model ORDER BY id LIMIT 1").fetchone()
        if not a and m:   # 种子里没有设备：造一台在库的
            a = cls.su.execute("INSERT INTO device_asset (model_id, sn) VALUES (%s, 'ZZ-P3-SN') RETURNING id, status",
                               (m[0],)).fetchone()
        cls.asset = a[0] if a else None
        if cls.asset:
            for i in range(45):
                cls.su.execute("INSERT INTO device_asset_event (asset_id, at, action, from_status, to_status, detail) "
                               "VALUES (%s, %s, 'repair', %s, %s, '{\"zz\": \"p3\"}')",
                               (cls.asset, datetime(2020, 1, 1, tzinfo=BJ) + timedelta(hours=i), a[1], a[1]))

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM agent_insight WHERE station_id = %s AND trigger = 'manual' AND period_start < '2026-10-01'", (cls.sid,))
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = %s", (cls.auth.token_hash(cls.tok),))
        cls.api.pool = cls._orig
        cls.pool.close()
        cls.su.close()

    def get(self, path, status=200, **p):
        self.client.cookies.clear()
        r = self.client.get(path, params=p, cookies={self.auth.COOKIE: self.tok})
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def walk(self, path, **p):
        seen, cur = [], None
        while True:
            d = self.get(path, **p, **({"cursor": cur} if cur else {}))
            seen += d["items"]
            cur = d["next_cursor"]
            if not cur:
                return seen

    # ---------- 操作日志 ----------
    def test_audit_walk_each_once(self):
        for sort in (None, "-at", "at"):
            seen = self.walk("/api/admin/audit", target_type="zzp3", page_size=20, **({"sort": sort} if sort else {}))
            ids = [i["id"] for i in seen]
            self.assertEqual((len(ids), len(set(ids))), (130, 130), sort)
            ats = [i["at"] for i in seen]
            self.assertEqual(ats, sorted(ats, reverse=sort != "at"), sort)

    def test_audit_legacy_and_clamp(self):
        d = self.get("/api/admin/audit", target_type="zzp3", page=2, page_size=20)
        self.assertEqual((len(d["items"]), d["page"], d["total"], d["next_cursor"]), (20, 2, 130, None))
        first = self.get("/api/admin/audit", target_type="zzp3", page_size=20)
        self.assertEqual((first["total"], first["page"]), (130, 1))
        self.assertTrue(first["next_cursor"])
        self.assertNotEqual({i["id"] for i in first["items"]} & {i["id"] for i in d["items"]}, {i["id"] for i in d["items"]})
        self.assertEqual(len(self.get("/api/admin/audit", target_type="zzp3", page_size=150)["items"]), 100)
        t = self.get("/api/admin/audit", target_type="zzp3", with_total=1, page_size=5)
        self.assertEqual((t["total"], t["total_capped"]), (130, False))
        self.assertNotIn("page", t)

    def test_audit_anchor(self):
        asc = self.get("/api/admin/audit", target_type="zzp3", anchor="2026-10-02", sort="at", page_size=5)
        first = min(a for a in self.audit_at if a >= datetime(2026, 10, 2, tzinfo=BJ))
        self.assertEqual(datetime.fromisoformat(asc["items"][0]["at"]), first)
        desc = self.get("/api/admin/audit", target_type="zzp3", anchor="2026-10-01", page_size=5)
        last = max(a for a in self.audit_at if a < datetime(2026, 10, 2, tzinfo=BJ))
        self.assertEqual(datetime.fromisoformat(desc["items"][0]["at"]), last)
        self.get("/api/admin/audit", 400, target_type="zzp3", anchor="2026-10-01", cursor=asc["next_cursor"], sort="at")
        self.get("/api/admin/audit", 400, sort="-severity")

    # ---------- 设备履历 ----------
    def test_asset_events_reach_oldest(self):
        if not self.asset:
            self.skipTest("临时库里没有设备")
        det = self.get(f"/api/admin/assets/{self.asset}")
        self.assertEqual(len(det["events"]), 20)
        self.assertTrue(det["events_next_cursor"])
        rest = self.walk(f"/api/admin/assets/{self.asset}/events", page_size=20)
        total = self.su.execute("SELECT count(*) FROM device_asset_event WHERE asset_id = %s", (self.asset,)).fetchone()[0]
        self.assertEqual(len({e["id"] for e in rest}), total)
        oldest = self.su.execute("SELECT id FROM device_asset_event WHERE asset_id = %s ORDER BY at, id LIMIT 1",
                                 (self.asset,)).fetchone()[0]
        self.assertEqual(rest[-1]["id"], oldest)
        more = self.get(f"/api/admin/assets/{self.asset}/events", cursor=det["events_next_cursor"], page_size=100)
        self.assertEqual(det["events"][-1]["id"] > more["items"][0]["id"] or det["events"][-1]["at"] >= more["items"][0]["at"], True)
        self.assertEqual(self.get(f"/api/admin/assets/{self.asset}/events", sort="at", page_size=1)["items"][0]["id"], oldest)
        self.get("/api/admin/assets/999999999/events", 404)

    # ---------- AI 巡检 / 日报 ----------
    def test_reports_beyond_30(self):
        seen = self.walk(f"/api/sites/{self.site}/ai/reports", page_size=20)
        mine = [r for r in seen if "2026-08-01" <= r["date"] <= "2026-09-14"]
        self.assertEqual(len(mine), 45)
        self.assertEqual(len({r["date"] for r in seen}), len(seen))   # 重跑的那天只出现一次
        self.assertIn("2026-08-01", {r["date"] for r in seen})
        self.assertEqual(len(self.get(f"/api/sites/{self.site}/ai/daily")["index"]) <= 30, True)
        asc = self.get(f"/api/sites/{self.site}/ai/reports", sort="date", anchor="2026-08-10", page_size=3)
        self.assertEqual([r["date"] for r in asc["items"]], ["2026-08-10", "2026-08-11", "2026-08-12"])

    def test_reports_rerun_mid_walk(self):
        # 翻页途中某天重跑（换了最新一份的 id），下一页不重复、不漏；没带 with_total 时没有 total 键
        url = f"/api/sites/{self.site}/ai/reports"
        p1 = self.get(url, sort="date", anchor="2026-08-05", page_size=2)
        self.assertEqual([r["date"] for r in p1["items"]], ["2026-08-05", "2026-08-06"])
        self.assertNotIn("total", p1)
        self.assertNotIn("total_capped", p1)
        tz_t = self.su.execute("SELECT tenant_id FROM station WHERE id = %s", (self.sid,)).fetchone()[0]
        d = datetime(2026, 8, 6, tzinfo=BJ)
        self.su.execute("INSERT INTO agent_insight (tenant_id, station_id, site, kind, trigger, created_at, period_start, "
                        "period_end, status, payload) VALUES (%s, %s, %s, 'daily_report', 'manual', %s, %s, %s, 'ok', '{}')",
                        (tz_t, self.sid, self.site, d + timedelta(days=1, minutes=30), d, d + timedelta(days=1)))
        p2 = self.get(url, sort="date", cursor=p1["next_cursor"], page_size=2)
        self.assertEqual([r["date"] for r in p2["items"]], ["2026-08-07", "2026-08-08"])

    def test_patrols_date_compat_and_cursor(self):
        d = self.get(f"/api/sites/{self.site}/ai/patrols", date="2026-09-10")
        self.assertEqual((set(d), d["count"]), ({"site", "date", "count", "items"}, 3))
        p = self.get(f"/api/sites/{self.site}/ai/patrols", date="2026-09-10", page_size=2)
        self.assertEqual((len(p["items"]), bool(p["next_cursor"])), (2, True))
        p2 = self.get(f"/api/sites/{self.site}/ai/patrols", date="2026-09-10", page_size=2, cursor=p["next_cursor"])
        self.assertEqual((len(p2["items"]), p2["next_cursor"]), (1, None))
        a = self.get(f"/api/sites/{self.site}/ai/patrols", since="2026-09-10", until="2026-09-11", sort="created_at", with_total=1)
        self.assertEqual(a["total"], 3)
        self.assertEqual([i["id"] for i in a["items"]], sorted(i["id"] for i in a["items"]))


if __name__ == "__main__":
    unittest.main()
