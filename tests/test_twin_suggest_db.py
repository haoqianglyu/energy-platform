"""孪生图 AI 建议的接口和任务通道（规划 G4），数据库集成测试：开关、权限、上限、领取写回、迁移可重跑。没设 TEST_DB_DSN 时跳过。"""
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests import test_admin_twin_db as T

ROOT = Path(__file__).resolve().parents[1]
MIG = ROOT / "deploy/db/init/99zzo-twin-suggest.sql"


@unittest.skipUnless(T.DSN, "TEST_DB_DSN 未设置")
class SuggestDb(T.AdminTwinDbTest):
    """借 test_admin_twin_db 的两座测试站和六个账号；父类自己的用例不重跑。"""

    def setUp(self):
        super().setUp()
        self.su.execute("DELETE FROM twin_suggest")
        p = mock.patch.dict(os.environ, {"TWIN_AI_SUGGEST": "1"})
        p.start()
        self.addCleanup(p.stop)

    def start(self, who="platform-admin", st=T.ST_A):
        return self.req(who, "POST", self.url("/suggest", st), json={})

    def test_switch_off_is_404(self):
        with mock.patch.dict(os.environ, {"TWIN_AI_SUGGEST": "0"}):
            self.assertEqual(self.start().status_code, 404)
            self.assertEqual(self.req("platform-admin", "GET", self.url("/suggest/1")).status_code, 404)
            self.assertFalse(self.ok(self.req("platform-admin", "GET", self.url("/library")))["ai_suggest"])
        self.assertTrue(self.ok(self.req("platform-admin", "GET", self.url("/library")))["ai_suggest"])

    def test_who(self):
        for who, _ in T.SIX:
            self.assertEqual(self.start(who).status_code, 202 if who in T.WRITERS else 403, who)
        self.assertEqual(self.start("agent_demo", T.ST_B).status_code, 404)          # 别的服务商名下
        i = self.ok(self.start(), 202)["id"]
        self.assertEqual(self.req("viewer", "GET", self.url(f"/suggest/{i}")).status_code, 403)
        self.assertEqual(self.req("platform-admin", "GET", self.url(f"/suggest/{i}", T.ST_B)).status_code, 404)   # 不是这个项目的任务

    def test_queue_round_trip(self):
        import psycopg

        from newco import twin_suggest as TS
        from newco.agent import twinq
        from newco.agent.llm import ModelReply
        i = self.ok(self.start(), 202)["id"]
        box = self.su.execute("SELECT input FROM twin_suggest WHERE id = %s", (i,)).fetchone()[0]
        self.assertNotIn(T.ST_A, str(box["input"]))                                   # 编码、站码不发给模型
        self.assertIn(f"{T.ST_A}-c1", box["back"].values())
        reply = '{"templates": [{"d": "d1", "t": "filter.line", "conf": "high", "why": "x"}, {"d": "d77", "t": "filter.line"}], "answers": {"dry": false}}'
        model = SimpleNamespace(complete=lambda *a, **k: ModelReply(reply, usage={"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}))
        cfg = SimpleNamespace(insight=SimpleNamespace(price_input_cny_per_m=0.8, price_output_cny_per_m=2.0), model=None)

        def conn():
            c = psycopg.connect(T.DSN, autocommit=True)
            c.execute("SET ROLE newco_agent")
            return c
        q = twinq.SuggestQueue(twinq.SPEC, conn)
        self.addCleanup(q.close)
        q.reap()
        q.run_one(twinq.Handler(cfg, model), q.claim())
        r = self.ok(self.req("agent_demo", "GET", self.url(f"/suggest/{i}")))
        self.assertEqual((r["status"], r["message"], len(r["result"]["templates"]), r["result"]["answers"]), ("done", None, 1, {"dry": False}))
        self.assertIn(r["result"]["templates"][0]["device"], box["back"].values())
        again = self.ok(self.start("agent_demo"), 202)                                # 清单没变：直接给上次的结果，不再调模型
        self.assertEqual((again["id"], again["status"], self.su.execute("SELECT count(*) FROM twin_suggest").fetchone()[0]), (i, "done", 1))
        self.su.execute("UPDATE device SET name = '改了名' WHERE code = %s", (f"{T.ST_A}-c1",))
        self.addCleanup(self.su.execute, "UPDATE device SET name = '测试' WHERE code = %s", (f"{T.ST_A}-c1",))
        j = self.ok(self.start(), 202)["id"]                                          # 清单变了：新建一个；还在排队时再点，接着等同一个
        self.assertNotEqual(j, i)
        self.assertEqual(self.ok(self.start(), 202)["id"], j)
        self.su.execute("DELETE FROM twin_suggest WHERE id = %s", (j,))
        self.su.execute("UPDATE twin_suggest SET finished_at = now() - interval '8 days'")
        q.reap()
        self.assertIsNone(self.su.execute("SELECT input FROM twin_suggest WHERE id = %s", (i,)).fetchone()[0])
        self.assertEqual(len(self.audits("twin_layout.suggest")), 2)
        # agent 没在跑：过了总时长按失败返回
        i = self.ok(self.start(), 202)["id"]
        self.su.execute("UPDATE twin_suggest SET created_at = now() - interval '5 minutes' WHERE id = %s", (i,))
        r = self.ok(self.req("platform-admin", "GET", self.url(f"/suggest/{i}")))
        self.assertEqual((r["status"], r["message"]), ("failed", TS.FAIL_TEXTS["timeout"]))

    def test_daily_limits(self):
        from newco import twin_suggest as TS
        self.su.execute("INSERT INTO twin_suggest (station_id, user_id, cost_cny_est, status) SELECT %s, id, 0, 'done' FROM users, generate_series(1, %s) WHERE login = 'platform-admin'", (self.sid[T.ST_A], TS.DAILY_MAX))
        self.assertEqual(self.start().status_code, 429)
        self.su.execute("DELETE FROM twin_suggest")
        self.su.execute("INSERT INTO twin_suggest (station_id, user_id, cost_cny_est, status) SELECT %s, id, %s, 'done' FROM users WHERE login = 'platform-admin'", (self.sid[T.ST_A], TS.DAILY_CAP_CNY))
        self.assertEqual(self.start().status_code, 429)
        self.su.execute("UPDATE twin_suggest SET created_at = now() - interval '2 days'")
        self.assertEqual(self.start().status_code, 202)

    def test_same_station_waits_in_line(self):
        """数上限、找上次结果、插入要排队：别人占着这个站的锁时，请求等着，不会先数完再一起插。"""
        import threading

        import psycopg

        from newco.api_admin_twin import SUGGEST_LOCK
        got = []
        with psycopg.connect(T.DSN) as c:
            c.execute("SELECT pg_advisory_xact_lock(%s, %s::int)", (SUGGEST_LOCK, self.sid[T.ST_A]))
            th = threading.Thread(target=lambda: got.append(self.start().status_code))
            th.start()
            th.join(1.0)
            self.assertEqual((got, self.su.execute("SELECT count(*) FROM twin_suggest").fetchone()[0]), ([], 0))
        th.join(10)
        self.assertEqual(got, [202])

    def test_grants_and_migration_rerun(self):
        sql = MIG.read_text(encoding="utf-8")
        self.su.execute(sql)
        self.su.execute(sql)
        can = lambda role, priv: self.su.execute("SELECT has_table_privilege(%s, 'twin_suggest', %s)", (role, priv)).fetchone()[0]   # noqa: E731
        self.assertEqual([can("newco_api", p) for p in ("SELECT", "UPDATE", "DELETE")], [True, False, False])
        self.assertEqual([can("newco_agent", p) for p in ("SELECT", "INSERT", "DELETE")], [True, False, False])


for _n in [n for n in dir(T.AdminTwinDbTest) if n.startswith("test_")]:   # 只借夹具，不重跑父类的用例
    setattr(SuggestDb, _n, None)


if __name__ == "__main__":
    unittest.main()
