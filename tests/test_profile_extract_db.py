"""P2-28b / P2-29a 导入领取线程（连库，newco_agent 账号）：领任务时 running 和 started_at 一起写、并发不重复领；抽取、整理（假模型）
成功写 extracted 和 result、状态 need_review、记 tokens / cost_cny；整理中被取消的不再调模型；坏文件 → failed 带原因；处理中被取消的不改状态和结果，但 tokens / cost_cny / duration_s 照写（释放预占）；
处理函数抛异常 → failed（固定说明）；开关开时起线程，LISTEN 端到端。
全程用 newco_agent 连接（授权够用；不多给的反向用例在 test_profile_import_migration_db.py）。库用例要 TEST_DB_DSN，没设时跳过。"""
import importlib.util
import os
import threading
import time
import unittest
import uuid
from decimal import Decimal
from pathlib import Path
from unittest import mock

from newco import profile_extract as PE
from newco import profile_import as PI
from newco.agent import importq as IQ
from newco.agent.llm import ModelError, ModelReply

ROWS = '{"rows": [{"name": ["A 相电压", 0.95, []], "addr": ["40001", 0.95, []], "scale": [0.1, 0.9, []]}]}'


class FakeModel:
    name = "fake"
    calls = 0

    def complete(self, messages, tools, *, timeout_s, tool_choice=None):
        self.calls += 1
        return ModelReply(content=ROWS, finish_reason="stop", usage={"prompt_tokens": 1000, "completion_tokens": 200})


def handler(**kw):
    return IQ.Handler(model=kw.pop("model", None) or FakeModel(), **kw)

DSN = os.environ.get("TEST_DB_DSN")
FIX = Path(__file__).resolve().parent / "fixtures/profile-import"


@unittest.skipUnless(DSN, "TEST_DB_DSN 未设置")
class ImportQueueDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.psycopg = psycopg
        cls.su = psycopg.connect(DSN, autocommit=True)
        cls.q = staticmethod(lambda sql, *a: cls.su.execute(sql, a).fetchone())
        bid = cls.q("SELECT id FROM device_brand WHERE code = 'generic'")[0]
        cls.mid = cls.q("INSERT INTO device_model (category_code, brand_id, model_no) VALUES ('power_meter', %s, %s) RETURNING id",
                        bid, f"ZZ-EXT-{uuid.uuid4().hex[:8]}")[0]
        cls.vid = cls.q("INSERT INTO model_variant (model_id) VALUES (%s) RETURNING id", cls.mid)[0]

    @classmethod
    def tearDownClass(cls):
        cls.su.execute("DELETE FROM profile_import WHERE model_id = %s", (cls.mid,))
        cls.su.execute("DELETE FROM model_variant WHERE model_id = %s", (cls.mid,))
        cls.su.execute("DELETE FROM device_model WHERE id = %s", (cls.mid,))
        cls.su.close()

    def setUp(self):
        self.su.execute("DELETE FROM profile_import")

    def agent_conn(self):
        c = self.psycopg.connect(DSN, autocommit=True)
        c.execute("SET ROLE newco_agent")
        return c

    def queue(self):
        q = IQ.ImportQueue(IQ.SPEC, self.agent_conn)
        self.addCleanup(q.close)
        return q

    def upload(self, name: str, data: bytes | None = None) -> int:
        data = data if data is not None else (FIX / name).read_bytes()
        tid = self.q("INSERT INTO profile_import (model_id, variant_id, filename, mime, size, sha256) "
                     "VALUES (%s, %s, %s, %s, %s, repeat('a', 64)) RETURNING id", self.mid, self.vid, name, PI.check_file(name, data),
                     len(data))[0]
        self.su.execute("INSERT INTO profile_import_file (import_id, content) VALUES (%s, %s)", (tid, data))
        return tid

    def row(self, tid):
        return self.q("SELECT status, started_at IS NOT NULL, finished_at IS NOT NULL, extracted, error, tokens, cost_cny, duration_s "
                      "FROM profile_import WHERE id = %s", tid)

    def test_claim_writes_running_and_started_at_once_each(self):
        a, b = self.upload("points.csv"), self.upload("points.pdf")
        q1, q2 = self.queue(), self.queue()
        t1, t2 = q1.claim(), q2.claim()
        self.assertEqual({t1.id, t2.id}, {a, b})
        self.assertIsNone(q1.claim())
        for t in (a, b):
            self.assertEqual(self.row(t)[:3], ("running", True, False))

    def test_success_goes_to_need_review_with_result(self):
        tid = self.upload("points.xlsx")
        q = self.queue()
        q.run_one(handler(), q.claim())
        st, started, finished, ext, err, tokens, cost, dur = self.row(tid)
        self.assertEqual((st, started, finished, err, tokens, float(cost)), ("need_review", True, True, None, 2400, 0.0024))
        self.assertIsNotNone(dur)
        self.assertEqual(ext["format"], "xlsx")
        self.assertIn({"sheet": "点表", "row": 2, "col": 2, "text": "40001"}, ext["blocks"])
        res = self.q("SELECT result FROM profile_import WHERE id = %s", tid)[0]
        self.assertEqual((res["passes"], len(res["rows"]), res["rows"][0]["cells"]["addr"]["v"]), (2, 1, "40001"))
        self.assertEqual(len(res["calls"]), 2)

    def test_cancelled_while_organizing_stops_calling_model(self):
        tid = self.upload("points.csv")
        q, m = self.queue(), FakeModel()
        task = q.claim()
        m.complete = lambda *a, **k: (self.su.execute("UPDATE profile_import SET status = 'cancelled' WHERE id = %s", (tid,)),
                                      FakeModel.complete(m, *a, **k))[1]   # 第一次调用时被取消
        with self.assertLogs("agent.importq", "INFO"):
            q.run_one(handler(model=m), task)
        st, _, _, ext, err, tokens, cost, dur = self.row(tid)
        self.assertEqual((st, ext, err, tokens, float(cost), m.calls), ("cancelled", None, None, 1200, 0.0012, 1))   # 不再调第二遍

    def test_nul_in_pdf_text_is_stored(self):   # 评审第 1 轮：jsonb 不收 \u0000，以前整份落成「内部错误」
        spec = importlib.util.spec_from_file_location("make_fixtures", FIX / "make_fixtures.py")
        mf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mf)
        tid = self.upload("nul.pdf", mf.text_pdf([["40001\0Ua"]]))
        q = self.queue()
        q.run_one(handler(), q.claim())
        st, _, _, ext, err, *_ = self.row(tid)
        self.assertEqual((st, err, ext["blocks"]), ("need_review", None, [{"page": 1, "line": 1, "text": "40001Ua"}]))

    def test_bad_files_fail_with_reason(self):
        q = self.queue()
        for name, want in (("bad.xlsx", "打不开"), ("too-many-pages.pdf", "超过 200 页上限"), ("encrypted.pdf", "加密")):
            with self.subTest(name):
                tid = self.upload(name)
                q.run_one(handler(), q.claim())
                st, _, finished, ext, err, _, _, dur = self.row(tid)
                self.assertEqual((st, finished, ext), ("failed", True, None))
                self.assertIn(want, err)
                self.assertIsNotNone(dur)

    def test_usage_write_failure_still_charges_the_call(self):   # 评审 r2：记账更新失败，异常收尾也要记上这次调用的费用
        tid = self.upload("points.csv")
        q = self.queue()
        real, n = q.fetchone, []

        def flaky(sql, args=()):
            if sql == IQ.USAGE_SQL and args[0] and not n:   # 第一次调用模型之后的那次记账
                n.append(1)
                raise self.psycopg.OperationalError("连接闪断")
            return real(sql, args)
        q.fetchone = flaky
        with self.assertLogs("agent.importq", "ERROR"):
            q.run_one(handler(), q.claim())
        st, _, _, _, err, tokens, cost, _ = self.row(tid)
        self.assertEqual((st, err, tokens, float(cost)), ("failed", IQ.INTERNAL, 1200, 0.0012))
        tid, q, m = self.upload("points.csv"), self.queue(), FakeModel()   # 评审 r3：模型调用失败（按最坏记），收尾写库又失败一次
        m.complete = mock.Mock(side_effect=ModelError("超时"))
        with mock.patch.object(q, "stop_task", wraps=q.stop_task, side_effect=[self.psycopg.OperationalError("闪断"), mock.DEFAULT]):
            with self.assertLogs("agent.importq", "ERROR"):
                q.run_one(handler(model=m), q.claim())
        self.assertEqual((self.row(tid)[4], self.row(tid)[6] > 0), (IQ.INTERNAL, True))

    def test_cancelled_midway_keeps_status_but_writes_usage(self):
        tid = self.upload("points.csv")
        q = self.queue()
        task = q.claim()
        api = self.psycopg.connect(DSN, autocommit=True)
        self.addCleanup(api.close)
        api.execute("SET ROLE newco_api")

        def slow(data, mime):   # 解析中途被取消（api 的取消接口写的就是这一句）
            api.execute("UPDATE profile_import SET status = 'cancelled', finished_at = now() WHERE id = %s", (tid,))
            return PE.extract(data, mime)

        held = f"SELECT count(*) FROM profile_import WHERE id = %s AND {PI.HELD_SQL}"
        self.assertEqual(self.q(held, tid)[0], 1)
        with self.assertLogs("agent.importq", "INFO"):
            q.run_one(handler(extract=slow), task)
        st, _, _, ext, err, tokens, cost, dur = self.row(tid)
        self.assertEqual((st, ext, err), ("cancelled", None, None))
        self.assertIsNotNone(dur)
        self.assertEqual(self.q(held, tid)[0], 0)   # 预占释放
        # 用量按 id 无条件写（只增不减）：以后有了模型费用，取消的任务也记得上
        self.assertFalse(q.stop_task(task, "failed", tokens=900, cost=0.3, error="x"))
        self.assertEqual(self.row(tid)[:1] + self.row(tid)[4:7], ("cancelled", None, 900, Decimal("0.3")))

    def test_handler_exception_fails_with_fixed_text(self):
        tid = self.upload("points.csv")
        q = self.queue()

        def boom(qq, t):
            raise RuntimeError("secret /path traceback")
        with self.assertLogs("agent.importq", "ERROR"):
            q.run_one(boom, q.claim())
        st, _, finished, _, err, _, _, dur = self.row(tid)
        self.assertEqual((st, finished, err), ("failed", True, IQ.INTERNAL))
        self.assertIsNotNone(dur)

    def test_flag_on_thread_listens_end_to_end(self):
        stop = threading.Event()
        q = self.queue()   # start() 连的是 conninfo，没法 SET ROLE：这里用 newco_agent 连接直接起 serve，start() 另外断言
        th = threading.Thread(target=q.serve, args=(handler(), stop, 30), daemon=True)   # 轮询 30 秒：只能靠 NOTIFY 叫醒
        th.start()
        self.addCleanup(lambda: (stop.set(), self.su.execute("SELECT pg_notify(%s, '')", (PI.CHANNEL,)), th.join(5)))
        time.sleep(0.5)
        tid = self.upload("points.docx")
        self.su.execute("SELECT pg_notify(%s, %s)", (PI.CHANNEL, str(tid)))
        for _ in range(100):
            time.sleep(0.1) if self.row(tid)[3] is None else None
        self.assertEqual((self.row(tid)[0], self.row(tid)[3]["format"]), ("need_review", "docx"))
        with mock.patch.dict(os.environ, {"PROFILE_AI_IMPORT": "1"}), mock.patch.object(IQ.ImportQueue, "serve") as serve:
            t = IQ.start(DSN, stop)
            t.join(1)
        self.assertEqual(t.name, "agent-import")
        serve.assert_called_once()


if __name__ == "__main__":
    unittest.main()
