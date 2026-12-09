"""告警游标分页（列表分页规范 P2）数据库测试。没设 TEST_DB_DSN 时跳过（服务器临时库跑）。"""
import os
import unittest
from datetime import datetime, timedelta, timezone

DSN = os.environ.get("TEST_DB_DSN")
RULE = "zz_p2_page"


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class AlarmPageDbTest(unittest.TestCase):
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
                       "TO newco_api")   # 同 test_admin_db：临时库里 newco_api 没有生产库那样的表授权
        cls.pool = ConnectionPool(DSN, min_size=1, max_size=2, open=True, kwargs={"autocommit": True},
                                  configure=lambda conn: conn.execute("SET ROLE newco_api"))
        cls._orig, api.pool = api.pool, cls.pool
        cls.client = TestClient(api.app)
        cls.login, cls.sid = cls.su.execute(
            "SELECT u.login, s.station_id FROM users u JOIN user_scopes s ON s.user_id = u.id "
            "WHERE s.station_id IS NOT NULL ORDER BY u.id LIMIT 1").fetchone()
        tok = auth.new_token()
        cls.su.execute("INSERT INTO auth_session (token_hash, user_id, expires_at) SELECT %s, id, now() + interval '1 hour' "
                       "FROM users WHERE login = %s", (auth.token_hash(tok), cls.login))
        cls.tok = tok   # 和 test_admin_db.req() 一样走会话 cookie，每个请求显式带上
        cls.su.execute("DELETE FROM alarm WHERE rule = %s", (RULE,))
        t0 = datetime(2026, 10, 1, tzinfo=timezone.utc)
        for i in range(300):   # 300 条：每 3 条一条进行中；时间有重复（同一时刻两条）检验 id 兜底
            st = t0 + timedelta(minutes=37 * (i // 2))
            cls.su.execute("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at, ended_at, acked_at) "
                           "SELECT tenant_id, id, %s, %s, %s, %s, %s, %s, %s FROM station WHERE id = %s",
                           ( RULE, f"zz{i}", ("critical", "warning", "info")[i % 3], f"zz-p2 {i}", st,
                            None if i % 3 == 0 else st + timedelta(minutes=5), None if i % 2 else st + timedelta(minutes=1), cls.sid))

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM alarm WHERE rule = %s", (RULE,))
        cls.su.execute("DELETE FROM auth_session WHERE token_hash = %s", (cls.auth.token_hash(cls.tok),))
        cls.api.pool = cls._orig
        cls.pool.close()
        cls.su.close()

    def call(self, params):
        self.client.cookies.clear()
        return self.client.get("/api/alarms", params=params, cookies={self.auth.COOKIE: self.tok})

    def get(self, **p):
        r = self.call({"station_id": str(self.sid), "q": "zz-p2", **p})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def walk(self, **p):
        seen, cur, n = [], None, 0
        while True:
            d = self.get(**p, **({"cursor": cur} if cur else {"with_total": 1}))
            seen += [a["id"] for a in d["items"]]
            cur, n = d["next_cursor"], n + 1
            if not cur:
                return seen, n

    def test_walk_each_once(self):
        for status, want in (("all", 300), ("active", 100), ("history", 200), ("unacked", 150)):
            for sort in (None, "-started_at", "started_at", "-severity"):
                seen, _ = self.walk(status=status, page_size=20, **({"sort": sort} if sort else {}))
                self.assertEqual(len(seen), want, (status, sort))
                self.assertEqual(len(set(seen)), want, (status, sort))

    def test_default_pins_active(self):
        seen, _ = self.walk(status="all", page_size=50)
        act = {a["id"] for a in self.get(status="active", page_size=100)["items"]}
        self.assertEqual(set(seen[:100]), act)

    def test_insert_during_walk(self):
        d = self.get(status="all", sort="-started_at", page_size=20, with_total=1)
        self.assertEqual(d["total"], 300)
        first = [a["id"] for a in d["items"]]
        self.su.execute("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at, ended_at) "
                        "SELECT tenant_id, id, %s, 'zz-new', 'info', 'zz-p2 new', now(), now() FROM station WHERE id = %s", (RULE, self.sid))
        try:
            rest, cur = [], d["next_cursor"]
            while cur:
                x = self.get(status="all", sort="-started_at", page_size=20, cursor=cur)
                rest += [a["id"] for a in x["items"]]
                cur = x["next_cursor"]
            self.assertEqual(len(first) + len(rest), 300)
            self.assertFalse(set(first) & set(rest))
        finally:
            self.su.execute("DELETE FROM alarm WHERE subject = 'zz-new' AND rule = %s", (RULE,))

    def test_anchor_desc(self):
        d = self.get(status="all", sort="-started_at", anchor="2026-10-02", page_size=5, with_total=1)
        self.assertEqual(d["total"], 300)   # anchor 是定位，不改变 total
        self.assertTrue(all(a["started_at"] < "2026-10-03" for a in d["items"]))
        self.assertTrue(d["items"][0]["started_at"].startswith("2026-10-02"))
        r = self.call({"station_id": str(self.sid), "anchor": "2026-10-02"})
        self.assertEqual((r.status_code, r.json().get("code")), (400, "invalid_anchor"))   # 默认置顶排序下不可用

    def test_errors(self):
        for p, code in (({"sort": "title"}, "invalid_sort"), ({"severity": "fatal"}, "invalid_filter"),
                        ({"cursor": "xx"}, "invalid_cursor"), ({"since": "2026-10-05", "until": "2026-10-01"}, "invalid_time_range")):
            r = self.call({"station_id": str(self.sid), **p})
            self.assertEqual((r.status_code, r.json().get("code")), (400, code), p)

    def test_legacy(self):
        ms = int(datetime(2026, 10, 3, tzinfo=timezone.utc).timestamp() * 1000)
        d = self.get(status="all", limit=50, since=ms)
        self.assertEqual(len(d["items"]), 50)
        n = self.su.execute("SELECT count(*) FROM alarm WHERE rule = %s AND (started_at >= to_timestamp(%s / 1000.0) "
                            "OR ended_at IS NULL OR ended_at >= to_timestamp(%s / 1000.0))", (RULE, ms, ms)).fetchone()[0]
        self.assertEqual(d["total"], n)   # 旧式请求照旧返回精确 total
        big = self.get(status="all", limit=500)
        self.assertEqual(len(big["items"]), min(500, big["total"]))   # 旧式 limit 保留原条数（走 offset 分支），不截到 100
        a, b = self.get(status="all", limit=20, offset=0), self.get(status="all", limit=20, offset=20)
        self.assertFalse({x["id"] for x in a["items"]} & {x["id"] for x in b["items"]})

    def test_event_pending_until_acked(self):
        """99zi：一次性事件（gateway_new_ip，ended_at = started_at）未确认、未关闭时仍在「当前」和看板今日告警里，
        确认后进「历史」；计数 active 只数未恢复的。"""
        ins = ("INSERT INTO alarm (tenant_id, station_id, rule, subject, severity, title, started_at, ended_at, acked_at, module) "
               "SELECT tenant_id, id, 'gateway_new_ip', %s, 'warning', 'zz-evt', now() - interval '3 days', "
               "now() - interval '3 days', {}, 'platform' FROM station WHERE id = %s RETURNING id")
        from newco.alarm_kinds import pending_sql
        try:
            todo = str(self.su.execute(ins.format("NULL"), ("zz-evt-1", self.sid)).fetchone()[0])
            done = str(self.su.execute(ins.format("now()"), ("zz-evt-2", self.sid)).fetchone()[0])
            ids = lambda st: {a["id"] for a in self.call({"station_id": str(self.sid), "q": "zz-evt", "status": st}).json()["items"]}   # noqa: E731
            self.assertEqual(ids("active"), {todo})
            self.assertEqual(ids("history"), {done})
            self.assertEqual(ids("unacked"), {todo})
            r = self.call({"station_id": str(self.sid), "q": "zz-evt"}).json()
            n = lambda cond: self.su.execute(f"SELECT count(*) FROM alarm WHERE station_id = %s AND {cond}", (self.sid,)).fetchone()[0]   # noqa: E731
            self.assertEqual(r["counts"]["active"], n("ended_at IS NULL"))
            self.assertEqual(r["counts"]["pending"], n(pending_sql("")))       # 待处理 = 「当前」页签条数
            self.assertEqual(r["counts"]["pending"], r["counts"]["active"] + 1)   # 多出来的就是这条未确认事件
            self.assertEqual(r["counts"]["pending_by_severity"]["warning"], n(f"{pending_sql('')} AND severity = 'warning'"))
            self.assertEqual(sum(r["counts"]["pending_by_severity"].values()), r["counts"]["pending"])
            self.assertEqual(r["counts"]["ended_unacked"],   # 「其中已恢复」不含未确认事件
                             n("ended_at IS NOT NULL AND acked_at IS NULL AND rule <> 'gateway_new_ip'"))
            tz = datetime.now(timezone(timedelta(hours=8)))
            dash = self.api._diag_and_alarms(self.sid, tz.replace(hour=0, minute=0, second=0, microsecond=0))
            got = {a["id"]: a for a in dash["alarms"]}
            self.assertIn(todo, got)          # 三天前的事件，未确认 → 仍在看板今日告警里
            self.assertNotIn(done, got)
            self.assertFalse(got[todo]["active"])
            self.assertNotIn("已恢复", got[todo]["desc"])   # 事件不拼「（已恢复，持续 0 s）」
        finally:
            self.su.execute("DELETE FROM alarm WHERE title = 'zz-evt'")

    def test_explain_uses_index(self):
        self.su.execute("ANALYZE alarm")
        with self.su.transaction():
            self.su.execute("SET LOCAL enable_seqscan = off")   # 临时库行少，关掉顺序扫描看能否走索引
            from newco.alarm_kinds import pending_sql   # 「当前」/「历史」页签（99zi）：OR 条件和它的反面也要能走索引
            for cond in ("ended_at IS NULL", "acked_at IS NULL", "ended_at IS NOT NULL", pending_sql("a"), f"NOT {pending_sql('a')}"):
                plan = "\n".join(r[0] for r in self.su.execute(
                    f"EXPLAIN SELECT id FROM alarm a WHERE station_id = ANY(%s) AND {cond} "
                    "ORDER BY started_at DESC, id DESC LIMIT 21", ([self.sid],)).fetchall())
                self.assertIn("alarm_", plan, cond)
                self.assertIn("Index", plan, cond)


if __name__ == "__main__":
    unittest.main()
