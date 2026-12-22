"""GET /api/admin/system/status：读自检结果文件的各种情况，只给平台管理员。文件由 scripts/ops-check.sh 写（tests/test_ops_check.py）。"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from newco import api, api_ops, authz

NOW = 1_800_000_000


class ReadTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.f = Path(d.name) / "status.json"

    def read(self, text=None, **kw):
        if text is not None or kw:
            self.f.write_text(text if text is not None else json.dumps({"version": 1, "at": NOW - 60, "checks": [{"id": "disk", "level": "ok", "used_pct": 40}], **kw}))
        return api_ops.read(str(self.f), NOW)

    def test_state(self):
        self.assertEqual(self.read().state, "absent")
        r = self.read(at=NOW - 60)
        self.assertEqual((r.state, r.age_s, r.checks[0].used_pct), ("ok", 60, 40))
        self.assertEqual([self.read(at=NOW - s).state for s in (900, 901)], ["ok", "stale"])
        for levels, want in ((("ok", "unknown"), "warn"), (("warn", "ok"), "warn"), (("warn", "crit"), "crit"), ((), "warn")):
            self.assertEqual(self.read(checks=[{"id": "db", "level": x} for x in levels]).state, want, levels)

    def test_bad_files(self):
        for text in ("", "{", "[]", '{"at": "x", "checks": []}', '{"at": 1e30, "checks": []}', '{"at": 1, "checks": [1]}', '{"at": 1, "checks": [{"id": "db", "level": "zz"}]}'):
            self.assertEqual(self.read(text).state, "broken", text)
        self.f.unlink()
        self.f.mkdir()
        self.assertEqual(self.read().state, "broken")

    def test_unknown_items_and_fields_are_dropped(self):
        r = self.read(checks=[{"id": "disk", "level": "ok", "used_pct": 1, "host": "x"}, {"id": "new", "level": "ok"}])
        self.assertEqual([c.model_dump(exclude_none=True) for c in r.checks], [{"id": "disk", "level": "ok", "used_pct": 1}])

    def test_script_output_is_readable(self):
        """自检脚本写出来的文件，字段都认得。"""
        from tests.test_ops_check import OpsCheckTest
        t = OpsCheckTest("test_all_ok")
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.check(DISK="85")
        raw = json.loads((t.state / "status.json").read_text())
        r = api_ops.read(str(t.state / "status.json"))
        self.assertEqual((r.state, [c.model_dump(exclude_none=True) for c in r.checks]), ("warn", raw["checks"]))


class AccessTest(unittest.TestCase):
    def test_platform_admin_only(self):
        pool = mock.MagicMock()
        for admin, want in ((True, 200), (False, 403)):
            P = authz.Principal(user={"id": 1, "login": "x"}, stations={}, is_platform_admin=admin, agent_ids=frozenset(), scopes=[])
            with mock.patch.object(api, "pool", pool), mock.patch.object(api, "_session_user", return_value={"id": 1, "login": "x"}), \
                    mock.patch.object(authz, "principal", return_value=P), mock.patch.dict(os.environ, {"OPS_STATUS_FILE": "/nonexistent"}):
                r = TestClient(api.app).get("/api/admin/system/status")
            self.assertEqual(r.status_code, want)
        with mock.patch.object(api, "_session_user", return_value=None):
            self.assertEqual(TestClient(api.app).get("/api/admin/system/status").status_code, 401)


if __name__ == "__main__":
    unittest.main()
