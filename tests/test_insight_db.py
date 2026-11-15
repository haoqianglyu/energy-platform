"""agent Store 数据库集成测试：占位唯一（防重跑）、finish 记费用、遗留 running 标 failed、tenant + code 定位、告警 SQL 汇总裁剪。

    TEST_DB_DSN=postgresql://postgres:...@db/newco_test python -m unittest tests.test_insight_db

没设 TEST_DB_DSN 时跳过（scripts/test-db.sh 在服务器上建临时库跑）。只写 st-lab-01 下 2026-01-0x 的数据，用完删除。
"""
import os
import unittest
from datetime import datetime, timedelta, timezone

from newco.agent.config import InsightCfg
from newco.agent.insight import RunOutcome

DSN = os.environ.get("TEST_DB_DSN")
T0 = datetime(2026, 1, 3, 0, 0, tzinfo=timezone(timedelta(hours=8)))


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class StoreDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg

        from newco.agent.store import Store
        cls.c = psycopg.connect(DSN, autocommit=True)
        cls.sid = cls.c.execute("SELECT id FROM station WHERE tenant_id = 't-demo' AND code = 'st-lab-01'").fetchone()[0]
        cls.store = Store(InsightCfg(tenant="t-demo"), conninfo=DSN)
        cls.clean()

    @classmethod
    def clean(cls):
        cls.c.execute("DELETE FROM agent_insight WHERE station_id = %s AND period_start < '2026-02-01'", (cls.sid,))
        cls.c.execute("DELETE FROM alarm WHERE station_id = %s AND started_at < '2026-02-01'", (cls.sid,))

    @classmethod
    def tearDownClass(cls):
        cls.clean()
        cls.c.close()

    def test_claim_unique_finish_and_reap(self):
        a = self.store.claim("st-lab-01", "patrol", "schedule", T0, T0 + timedelta(hours=3))
        self.assertIsNotNone(a)
        self.assertIsNone(self.store.claim("st-lab-01", "patrol", "schedule", T0, T0 + timedelta(hours=3)))
        self.assertIsNotNone(self.store.claim("st-lab-01", "patrol", "manual", T0, T0 + timedelta(hours=3)))
        out = RunOutcome("failed", {"tokens": 1234, "cost_cny_est": 0.0011, "model": "qwen-plus", "summary": "x"},
                         error="超时", duration_s=180.0)
        self.store.finish(a, out)
        r = self.c.execute("SELECT status, tokens, cost_cny_est, error FROM agent_insight WHERE id = %s", (a,)).fetchone()
        self.assertEqual((r[0], r[1], float(r[2]), r[3]), ("failed", 1234, 0.0011, "超时"))
        b = self.store.claim("st-lab-01", "daily_report", "schedule", T0, T0 + timedelta(days=1))
        self.c.execute("UPDATE agent_insight SET created_at = now() - interval '11 minutes' WHERE id = %s", (b,))
        self.assertGreaterEqual(self.store.reap_stale(), 1)
        r = self.c.execute("SELECT status, payload->>'status' FROM agent_insight WHERE id = %s", (b,)).fetchone()
        self.assertEqual(r, ("failed", "failed"))

    def test_alarm_stats_clipped(self):
        ins = ("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at, ended_at) "
               "VALUES ('t-demo', %s, %s, %s, %s, 't', %s, %s)")
        self.c.execute(ins, (self.sid, "gateway_offline", "gw-x", "critical", T0 - timedelta(hours=1), T0 + timedelta(hours=1)))
        self.c.execute(ins, (self.sid, "gateway_offline", "gw-x", "critical", T0 + timedelta(hours=23),
                             T0 + timedelta(hours=25)))
        for i in range(60):
            self.c.execute(ins, (self.sid, "point_stale", f"p{i}", "warning", T0 + timedelta(minutes=10 + i),
                                 T0 + timedelta(minutes=11 + i)))
        s = self.store.alarm_stats("st-lab-01", T0, T0 + timedelta(days=1))
        self.assertEqual(s["total"], 62)
        self.assertEqual(s["gateway_offline_s"], 7200.0)
        by = {x["rule"]: x for x in s["by_rule"]}
        self.assertEqual((by["point_stale"]["count"], by["point_stale"]["total_duration_s"]), (60, 3600))
        self.assertEqual(s["unacked"], 62)

    def test_station_scoped_by_tenant(self):
        from newco.agent.store import Store
        st = Store(InsightCfg(tenant="t-nope"), conninfo=DSN)
        with self.assertRaises(LookupError):
            st.station("st-lab-01")


if __name__ == "__main__":
    unittest.main()
