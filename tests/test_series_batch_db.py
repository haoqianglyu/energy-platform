"""批量曲线 GET /api/series：since 增量、site:* 站级虚拟点（看板趋势图一次请求拿两条）。以 newco_api 库账号经真实中间件跑。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_series_batch_db

没设 TEST_DB_DSN 时跳过（scripts/test-db.sh 在服务器上建临时库跑）。
"""
import os
import time
import unittest

DSN = os.environ.get("TEST_DB_DSN")
STATION = "st-demo-01"
METERS = ("meter-c1", "meter-c2", "meter-c3")


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class SeriesBatchDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth
        cls.api, cls.auth = api, auth
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.su.execute("GRANT USAGE ON SCHEMA public TO newco_api")
        cls.su.execute("GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, roles TO newco_api")
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig_pool, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.tok = auth.new_token()
        cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) "
                       "SELECT %s, id, now() + interval '1 hour' FROM users WHERE login = 'platform-admin'",
                       (auth.token_hash(cls.tok),))
        # 三块表的 p_total + 压力模块的 p_tank（库里没有就建）
        cls.pids = {}
        for dev, key, unit in [*((m, "p_total", "kW") for m in METERS), ("ai8-01", "p_tank", "MPa")]:
            cls.su.execute("INSERT INTO point (tenant_id, device_id, key, unit) SELECT d.tenant_id, d.id, %s, %s "
                           "FROM device d JOIN station s ON s.id = d.station_id WHERE s.code = %s AND d.code = %s "
                           "ON CONFLICT (device_id, key) DO NOTHING", (key, unit, STATION, dev))
            cls.pids[f"{dev}:{key}"] = cls.su.execute(
                "SELECT p.id FROM point p JOIN device d ON d.id = p.device_id JOIN station s ON s.id = d.station_id "
                "WHERE s.code = %s AND d.code = %s AND p.key = %s", (STATION, dev, key)).fetchone()[0]
        # 站里所有电表的 p_total（迁移 / 别的测试可能加了表）都写样本，否则虚拟点「全 GOOD 才给值」不成立
        cls.meter_pids = [r[0] for r in cls.su.execute(
            "SELECT p.id FROM point p JOIN device d ON d.id = p.device_id JOIN station s ON s.id = d.station_id "
            "WHERE s.code = %s AND d.kind = 'meter' AND p.key = 'p_total'", (STATION,)).fetchall()]
        tank = cls.pids["ai8-01:p_tank"]
        cls.write_pids = sorted(set(cls.meter_pids) | {tank})
        # 30 / 20 / 10 s 前各一个样本（整秒，避开 time_bucket 合并）
        now_s = int(time.time())
        cls.ts = [(now_s - d) * 1000 for d in (30, 20, 10)]
        for i, t in enumerate(cls.ts):
            for pid in cls.write_pids:
                v = 0.6 + i / 100 if pid == tank else 10.0 + i
                cls.su.execute("INSERT INTO telemetry (time, tenant_id, point_id, value, quality, time_quality) "
                               "VALUES (to_timestamp(%s / 1000.0), 't-demo', %s, %s, 'GOOD', 'GOOD')", (t, pid, v))

    @classmethod
    def tearDownClass(cls):
        for pid in cls.write_pids:
            cls.su.execute("DELETE FROM telemetry WHERE point_id = %s AND time = ANY(SELECT to_timestamp(x / 1000.0) "
                           "FROM unnest(%s::bigint[]) x)", (pid, cls.ts))
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = %s", (cls.auth.token_hash(cls.tok),))
        cls.api.pool = cls._orig_pool
        cls.pool.close()
        cls.su.close()

    def get(self, path, **params):
        r = self.client.get(path, params={"station_id": STATION, **params}, cookies={self.auth.COOKIE: self.tok})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def ours(self, data):
        return [d for d in data if d[0] in self.ts]

    def test_legacy_shape_unchanged(self):
        """不带 since、普通测点：响应结构和以前一样（minutes / station_id / series{unit,data}，原始样本不降采样）"""
        j = self.get("/api/series", points="meter-c1:p_total,nope:x", minutes=5)
        self.assertEqual(set(j), {"minutes", "station_id", "series"})
        self.assertEqual(j["minutes"], 5)
        s = j["series"]["meter-c1:p_total"]
        self.assertEqual(set(s), {"unit", "data"})
        self.assertEqual(s["unit"], "kW")
        self.assertEqual([d[0] for d in self.ours(s["data"])], self.ts)
        self.assertEqual(self.ours(s["data"])[0], [self.ts[0], 10.0, "GOOD"])
        self.assertEqual(j["series"]["nope:x"], {"unit": None, "data": []})

    def test_since_filters_plain_point(self):
        j = self.get("/api/series", points="meter-c1:p_total", minutes=5, since=self.ts[0])
        data = j["series"]["meter-c1:p_total"]["data"]
        self.assertTrue(all(d[0] > self.ts[0] for d in data))
        self.assertEqual([d[0] for d in self.ours(data)], self.ts[1:])

    def test_site_points_match_single_endpoint(self):
        """site:p_tank / site:p_total 与单点接口同口径（同 minutes、同 since）"""
        for since in (None, self.ts[0]):
            kw = {"minutes": 2} if since is None else {"minutes": 2, "since": since}
            j = self.get("/api/series", points="site:p_tank,site:p_total", **kw)
            for p in ("site:p_tank", "site:p_total"):
                single = self.get(f"/api/points/{p}/series", **kw)
                self.assertEqual(j["series"][p], {"unit": single["unit"], "data": single["data"]}, p)
            tot = self.ours(j["series"]["site:p_total"]["data"])
            want = self.ts if since is None else self.ts[1:]
            self.assertEqual([d[0] for d in tot], want)
            self.assertEqual(tot[-1], [self.ts[2], 12.0 * len(self.meter_pids), "GOOD"])   # 每块表 12 kW 之和
            self.assertEqual(j["series"]["site:p_total"]["unit"], "kW")
            self.assertEqual(j["series"]["site:p_tank"]["unit"], "MPa")

    def test_unknown_site_alias_empty(self):
        j = self.get("/api/series", points="site:p_outlet", minutes=2)
        self.assertEqual(j["series"]["site:p_outlet"]["data"], [])


if __name__ == "__main__":
    unittest.main()
