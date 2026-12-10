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

    def fresh_alarms(self):
        """告警库用例互不影响：开始前清掉测试日期的告警，结束时（断言失败也会）再清一次。"""
        def wipe():
            self.c.execute("DELETE FROM alarm WHERE station_id = %s AND started_at < '2026-02-01'", (self.sid,))
        wipe()
        self.addCleanup(wipe)

    def test_alarm_stats_clipped(self):
        self.fresh_alarms()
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

    def test_alarm_stats_event_rules_by_start(self):
        """产品决策 B1：一次性事件（gateway_new_ip）只算发生在时段内的，累计时长 0、不算进行中；持续型仍按重叠。
        用另一天（T0 + 10 天），再加 fresh_alarms：不吃别的用例留下的数据。"""
        self.fresh_alarms()
        D0 = T0 + timedelta(days=10)
        ins = ("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at, ended_at) "
               "VALUES ('t-demo', %s, %s, %s, 'warning', 't', %s, %s)")
        self.c.execute(ins, (self.sid, "gateway_new_ip", "gw-old", D0 - timedelta(days=6), None))        # 往日的，库里还没结束
        self.c.execute(ins, (self.sid, "gateway_new_ip", "gw-new", D0 + timedelta(hours=6), None))       # 当天的
        self.c.execute(ins, (self.sid, "point_stale", "p-x", D0 - timedelta(hours=1), None))             # 跨日持续型
        s = self.store.alarm_stats("st-lab-01", D0, D0 + timedelta(days=1))
        by = {x["rule"]: x for x in s["by_rule"]}
        self.assertEqual((s["total"], s["active"]), (2, 1))
        self.assertEqual((by["gateway_new_ip"]["count"], by["gateway_new_ip"]["total_duration_s"], by["gateway_new_ip"]["active"]),
                         (1, 0, 0))
        self.assertEqual((by["point_stale"]["count"], by["point_stale"]["active"]), (1, 1))

    def test_station_scoped_by_tenant(self):
        from newco.agent.store import Store
        st = Store(InsightCfg(tenant="t-nope"), conninfo=DSN)
        with self.assertRaises(LookupError):
            st.station("st-lab-01")

    def test_station_name_from_db(self):
        """钉：Store.station_name 读的是 station.name（本租户内），巡检用它当项目名；别的租户查不到。列名写错 → 红。
        （这里连库用的是测试账号，不是 newco_agent，授权缺了这条不会红；授权在 99-agent.sql 里，本次没动。）"""
        from newco.agent.store import Store
        want = self.c.execute("SELECT name FROM station WHERE id = %s", (self.sid,)).fetchone()[0]
        self.assertTrue(want)
        self.assertEqual(self.store.station_name("st-lab-01"), want)
        with self.assertRaises(LookupError):
            Store(InsightCfg(tenant="t-nope"), conninfo=DSN).station_name("st-lab-01")


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AiReadSiteNameDbTest(unittest.TestCase):
    """读接口对旧记录做站码 → 项目名替换（规划条目 22）：造一份按站码写的旧日报和一条旧巡检，读出来是项目名，库里不变。"""
    DAY = datetime(2026, 1, 5, 0, 0, tzinfo=timezone(timedelta(hours=8)))

    @classmethod
    def setUpClass(cls):
        import psycopg
        from fastapi.testclient import TestClient
        from psycopg_pool import ConnectionPool

        from newco import api, auth
        cls.api, cls.auth = api, auth
        # 收尾全部用 addClassCleanup 登记：setUpClass 在哪一行出错，已经登记的都会跑（后登记的先跑），
        # 不会把换掉的连接池、没关的连接留给后面的测试类。每拿到一样东西就紧跟着登记它的收尾
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.addClassCleanup(cls.su.close)
        cls.su.execute("GRANT USAGE ON SCHEMA public TO newco_api")
        cls.su.execute("GRANT SELECT ON tenant, org_unit, station, gateway, device, point, telemetry, ingest_batch, roles "
                       "TO newco_api")
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls.addClassCleanup(cls.pool.close)
        cls.addClassCleanup(setattr, api, "pool", api.pool)   # 先登记「换回原来的连接池」，再换
        api.pool = cls.pool
        cls.sid = None
        cls.tok = auth.new_token()
        cls.addClassCleanup(cls._unseed)
        cls.client = TestClient(api.app)
        cls._seed()

    @classmethod
    def _seed(cls):
        auth = cls.auth
        n = cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                           "FROM users WHERE login = 'platform-admin'", (auth.token_hash(cls.tok),)).rowcount
        assert n == 1, "临时库里没有 platform-admin"
        cls.sid, cls.tenant, cls.code, cls.name = cls.su.execute(
            "SELECT id, tenant_id, code, name FROM station WHERE tenant_id = 't-demo' AND code = 'st-lab-01'").fetchone()
        assert cls.name and cls.code not in cls.name
        cls.clean()
        from psycopg.types.json import Jsonb
        ins = ("INSERT INTO agent_insight (tenant_id, station_id, site, kind, trigger, created_at, period_start, period_end, "
               "status, payload, error) VALUES (%s, %s, %s, %s, 'manual', %s, %s, %s, %s, %s, %s)")
        cls.old = {"site": cls.code, "kind": "daily_report", "date": "2026-01-05", "summary": f"{cls.code} 当日运行正常。",
                   "markdown": f"# {cls.code} 日报 2026-01-05\n\n## 结论\n\n{cls.code} 当日运行正常。\n",
                   "findings": [{"key": "leak", "title": f"{cls.code} 夜间漏气", "level": "提示", "cause": "c", "suggestion": "s",
                                 "evidence": []}],
                   "timeline": [{"time": "10:05", "event": f"AI 巡检首次发现：{cls.code} 夜间漏气（提示）", "kind": "patrol"}]}
        cls.su.execute(ins, (cls.tenant, cls.sid, cls.code, "daily_report", cls.DAY + timedelta(days=1, hours=7), cls.DAY,
                             cls.DAY + timedelta(days=1), "ok", Jsonb(cls.old), None))
        t = cls.DAY + timedelta(hours=10, minutes=5)
        cls.su.execute(ins, (cls.tenant, cls.sid, cls.code, "patrol", t, t - timedelta(hours=1), t, "failed",
                             Jsonb({"site": cls.code, "kind": "patrol", "summary": f"巡检未完成（{cls.code} 模型超时）", "findings": []}),
                             f"{cls.code} 模型超时"))
        # /ai/latest 用：两条「刚生成」的旧式巡检（created_at 比现在晚一点，保证是本站最新的；时段仍落在自己的清理范围里）。
        # 先成功后失败 → latest = 失败那条，last_ok = 成功那条，today 里有成功那条的发现
        now = datetime.now(timezone.utc)
        for dt, hour, status, payload, error in (
                (30, 11, "ok", {"site": cls.code, "kind": "patrol", "summary": f"{cls.code} 整体正常。", "findings": [
                    {"key": "leak", "title": f"{cls.code} 夜间漏气", "level": "提示", "cause": f"{cls.code} 掉压", "suggestion": "s",
                     "evidence": []}]}, None),
                (60, 12, "failed", {"site": cls.code, "kind": "patrol", "summary": f"巡检未完成（{cls.code} 模型超时）",
                                    "findings": []}, f"{cls.code} 模型超时")):
            p0 = cls.DAY + timedelta(hours=hour)
            cls.su.execute(ins, (cls.tenant, cls.sid, cls.code, "patrol", now + timedelta(seconds=dt), p0, p0 + timedelta(hours=1),
                                 status, Jsonb(payload), error))

    @classmethod
    def clean(cls):
        if cls.sid is None:
            return
        cls.su.execute("DELETE FROM agent_insight WHERE station_id = %s AND trigger = 'manual' AND period_start >= '2026-01-04' "
                       "AND period_start < '2026-01-07'", (cls.sid,))

    @classmethod
    def _unseed(cls):
        cls.clean()
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = %s", (cls.auth.token_hash(cls.tok),))

    def get(self, path, **p):
        self.client.cookies.clear()
        r = self.client.get(path, params=p, cookies={self.auth.COOKIE: self.tok})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_old_daily_report_shows_project_name(self):
        """钉：GET /ai/daily 读旧日报时 summary / markdown 标题和正文 / 发现标题 / 时间线里的站码换成项目名，site 仍是站码，
        库里那一行原样不动。去掉 ai_daily 里传给 _row 的 st → 红。"""
        d = self.get(f"/api/sites/{self.code}/ai/daily", date="2026-01-05")
        rep = d["report"]
        self.assertEqual((d["site"], rep["site"]), (self.code, self.code))
        self.assertEqual(rep["summary"], f"{self.name} 当日运行正常。")
        self.assertTrue(rep["markdown"].startswith(f"# {self.name} 日报 2026-01-05\n"), rep["markdown"][:60])
        self.assertNotIn(self.code, rep["markdown"])
        self.assertEqual(rep["findings"][0]["title"], f"{self.name} 夜间漏气")
        self.assertEqual(rep["timeline"][0]["event"], f"AI 巡检首次发现：{self.name} 夜间漏气（提示）")
        stored = self.su.execute("SELECT payload FROM agent_insight WHERE id = %s", (rep["id"],)).fetchone()[0]
        self.assertEqual(stored, self.old)

    def test_latest_shows_project_name(self):
        """钉：GET /ai/latest（总览页 AI 条读的接口）三处都替换——latest、last_ok、today 里的发现标题。
        去掉 ai_latest 里 latest / last_ok 那行或 today 那行传给 _row 的 st → 红。"""
        d = self.get(f"/api/sites/{self.code}/ai/latest")
        self.assertEqual(d["site"], self.code)
        lt, lo = d["latest"], d["last_ok"]
        self.assertEqual((lt["status"], lt["summary"], lt["error"], lt["site"]),
                         ("failed", f"巡检未完成（{self.name} 模型超时）", f"{self.name} 模型超时", self.code))
        self.assertEqual((lo["status"], lo["summary"], lo["findings"][0]["title"], lo["findings"][0]["cause"]),
                         ("ok", f"{self.name} 整体正常。", f"{self.name} 夜间漏气", f"{self.name} 掉压"))
        if lo["created_at"][:10] == d["now"][:10]:   # 只有半夜最后一分钟跑才会不成立（那两条的生成时间比现在晚 30 / 60 秒）
            mine = [f for f in d["today"]["findings"] if f["insight_id"] == lo["id"]]
            self.assertEqual([f["title"] for f in mine], [f"{self.name} 夜间漏气"])

    def test_old_patrol_shows_project_name(self):
        """钉：GET /ai/patrols（按天和游标两种形状）读旧巡检时 summary / error 里的站码换成项目名。
        去掉 ai_patrols 任一分支传给 _row 的 st → 对应分支红。"""
        for extra in ({}, {"page_size": 5}):
            items = self.get(f"/api/sites/{self.code}/ai/patrols", date="2026-01-05", **extra)["items"]
            self.assertEqual(len(items), 1, extra)
            self.assertEqual((items[0]["summary"], items[0]["error"], items[0]["site"]),
                             (f"巡检未完成（{self.name} 模型超时）", f"{self.name} 模型超时", self.code), extra)


if __name__ == "__main__":
    unittest.main()
