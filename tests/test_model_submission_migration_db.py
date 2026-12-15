"""P2-09a 型号提交单（迁移 99zzc）：迁移正反向、状态流转、库账号权限、待审核时服务商改不了、门槛怎么读。接口的用例在 test_model_review_db。
库测试要 TEST_DB_DSN；每个用例在 force_rollback 的事务里跑。"""
import os
import unittest
from pathlib import Path
from unittest import mock

from newco import api  # noqa: F401  先加载 api（路由由它挂载）
from newco import model_review as R
from tests import test_agent_models_db as T
from tests.test_profile_import_migration_db import strip_tx

ROOT = Path(__file__).resolve().parents[1]
NAME = "99zzc-model-submission.sql"
FWD, RB = ROOT / "deploy/db/init" / NAME, ROOT / "deploy/db/rollback" / NAME


class ReviewUnitTest(unittest.TestCase):
    def test_files(self):
        fwd, rb = FWD.read_text(encoding="utf-8"), RB.read_text(encoding="utf-8")
        for sql in (fwd, rb):
            self.assertRegex(sql, r"(?s)\nBEGIN;\nSET LOCAL lock_timeout = '5s';\n.*\nCOMMIT;\n$")
        self.assertGreater(NAME, "99zzb-model-spec-owner.sql")
        self.assertTrue(rb.rstrip().endswith(f"DELETE FROM schema_migrations WHERE filename = '{NAME}';\nCOMMIT;"))
        self.assertIn(f"./deploy/db/init/{NAME}:/docker-entrypoint-initdb.d/{NAME}:ro", (ROOT / "compose.yaml").read_text(encoding="utf-8"))

    def test_bad_threshold_falls_back(self):
        for bad in ("0", "x", "nan", "2", ""):
            with mock.patch.dict(os.environ, {"MODEL_REVIEW_MIN_RATIO": bad, "MODEL_REVIEW_HOURS": "-1"}):
                self.assertEqual(R.thresholds(), {"min_devices": 1, "hours": 24, "min_ratio": 0.95})

    def test_switch_needs_both(self):
        for a, b, want in (("1", "1", True), ("1", "0", False), ("0", "1", False)):
            with mock.patch.dict(os.environ, {"MODEL_REVIEW": a, "AGENT_MODELS": b}):
                self.assertEqual(R.enabled(), want)

    def test_required_keys_first_else_all_points(self):
        c = {"points": [{"key": "run"}, {"key": "freq_hz", "convert": {"out": [0, 50]}}, {"key": "p_total", "range": [0, 9]}]}
        self.assertEqual(R._judged(c, "vfd"), {"run": None, "freq_hz": [0, 50]})
        self.assertEqual(set(R._judged(c, "zz")), {"run", "freq_hz", "p_total"})


@unittest.skipUnless(T.DSN, "TEST_DB_DSN 未设置")
class SubmissionDbTest(T.AgentModelsDbTest):
    """沿用服务商写型号那套夹具。"""

    def pending(self):
        m = self.models["A"]["m"]
        return self.q("INSERT INTO model_submission (model_id, agent_id, status, snapshot, lint_report) VALUES (%s, %s, 'pending', '{}', '[]') RETURNING id", m, self.A)[0]

    def test_frozen_while_pending(self):
        sid, patch = self.pending(), lambda who="A": self.req(who, "PATCH", f"/{self.models['A']['m']}", json={"note": "zz"})
        self.assertEqual(patch().status_code, 200)   # 开关关着：不看提交单
        with mock.patch.dict(os.environ, {"MODEL_REVIEW": "1"}):
            self.assertEqual((patch().status_code, patch().json()["code"]), (409, "state_changed"))
            self.assertEqual(patch("platform").status_code, 200)   # 平台能改
            self.su.execute("UPDATE model_submission SET status = 'withdrawn' WHERE id = %s", (sid,))
            self.assertEqual(patch().status_code, 200)

    def test_migration_and_guard(self):
        import psycopg
        sid = self.pending()
        for sql in ("UPDATE model_submission SET status = 'approved' WHERE id = %s", "UPDATE model_submission SET status = 'need_fix' WHERE id = %s"):
            with self.assertRaises(psycopg.errors.CheckViolation), self.su.transaction():
                self.su.execute(sql, (sid,))
        with self.su.transaction(force_rollback=True):
            self.su.execute("SET LOCAL ROLE newco_api")
            self.su.execute("UPDATE model_submission SET status = 'rejected', reviewed_at = now() WHERE id = %s", (sid,))
            for sql in ("DELETE FROM model_submission", "UPDATE model_submission SET snapshot = '{}'"):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege), self.su.transaction():
                    self.su.execute(sql)
        for t in ("telemetry_1m", "gateway_config", "ingest_batch", "gateway", "device_brand", "device", "station", "point", "model_profile", "model_spec"):   # 取证和快照要读的
            self.assertTrue(self.q("SELECT has_table_privilege('newco_api', %s, 'SELECT')", "public." + t)[0], t)
        self.su.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename text PRIMARY KEY, sha256 text NOT NULL)")
        fwd, rb = (strip_tx(p.read_text(encoding="utf-8")) for p in (FWD, RB))
        self.su.execute(fwd)
        self.su.execute(rb)
        self.assertEqual(self.q("SELECT to_regclass('model_submission'), (SELECT count(*) FROM model_submission_backup_99zzc)"), (None, 1))
        self.su.execute(fwd)
        self.assertEqual(self.q("SELECT count(*) FROM model_submission")[0], 0)


# 只借夹具，不重跑父类的用例
for _n in [n for n in dir(T.AgentModelsDbTest) if n.startswith("test_")]:
    setattr(SubmissionDbTest, _n, None)
del _n


def load_tests(loader, tests, pattern):   # 「from tests import ...」带进来的父类不在这里跑
    return unittest.TestSuite(loader.loadTestsFromTestCase(x) for x in (ReviewUnitTest, SubmissionDbTest))


if __name__ == "__main__":
    unittest.main()
