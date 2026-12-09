"""P1-07 项目阶段：拦截函数、阶段字段、开关读法（不连库）；以及「哪些写接口接了拦截」的静态清单。库集成见 tests/test_project_stage_db.py。"""
import ast
import os
import pathlib
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from newco import stage
from newco.errors import CODES, ApiError

ROOT = pathlib.Path(__file__).resolve().parents[1]
BJ = timezone(timedelta(hours=8))


class FakeConn:
    def __init__(self, row):
        self.row, self.calls = row, 0

    def execute(self, sql, args=None):
        self.calls += 1
        return self

    def fetchone(self):
        return self.row


class GateTest(unittest.TestCase):
    def test_off_by_default_and_no_query(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PROJECT_STAGE_ENFORCE", None)
            self.assertFalse(stage.enforce())
            c = FakeConn(("lead",))
            stage.check(c, 1)
            self.assertEqual(c.calls, 0)                       # 开关关着不查库、不拦
        for v in ("0", "", "no", "off"):
            with mock.patch.dict(os.environ, {"PROJECT_STAGE_ENFORCE": v}):
                self.assertFalse(stage.enforce(), v)

    def test_on_blocks_only_lead(self):
        for v in ("1", "true", "YES", " on "):
            with mock.patch.dict(os.environ, {"PROJECT_STAGE_ENFORCE": v}):
                self.assertTrue(stage.enforce(), v)
        with mock.patch.dict(os.environ, {"PROJECT_STAGE_ENFORCE": "1"}):
            with self.assertRaises(ApiError) as e:
                stage.check(FakeConn(("lead",)), 1)
            self.assertEqual((e.exception.status_code, e.exception.code), (409, "project_lead"))
            self.assertEqual(e.exception.detail, "项目还在跟进阶段，签合同后才能配置网关和设备")
            for row in (("signed",), ("delivered",), None):     # 站不存在不管，由接口自己报 404
                stage.check(FakeConn(row), 1)
            c = FakeConn(("lead",))
            stage.check(c, None)
            self.assertEqual(c.calls, 0)

    def test_error_code_registered(self):
        self.assertEqual(CODES["project_lead"][0], 409)


class InfoTest(unittest.TestCase):
    def test_lead_days_and_overdue(self):
        today = date(2026, 12, 9)
        since = datetime(2026, 9, 9, 23, 30, tzinfo=timezone.utc)   # 北京时间 9-10 07:30
        d = stage.info("lead", since, None, None, None, today, internal=False)
        self.assertEqual((d["stage"], d["stage_name"], d["lead_days"]), ("lead", "跟进", 90))
        self.assertFalse(d["lead_overdue"])                          # 正好 90 天：不超
        d = stage.info("lead", since, None, None, None, today + timedelta(days=1), internal=False)
        self.assertTrue(d["lead_overdue"])
        with mock.patch.dict(os.environ, {"PROJECT_LEAD_REMIND_DAYS": "30"}):   # 天数是配置，不写死
            self.assertTrue(stage.info("lead", since, None, None, None, today, internal=False)["lead_overdue"])
        stage._warned.discard("abc")
        with mock.patch.dict(os.environ, {"PROJECT_LEAD_REMIND_DAYS": "abc"}):
            with self.assertLogs(level="WARNING") as cm:
                self.assertEqual(stage.remind_days(), 90)
                self.assertEqual(stage.remind_days(), 90)   # 同一个坏值只记一次
            self.assertEqual(sum("PROJECT_LEAD_REMIND_DAYS" in m for m in cm.output), 1)

    def test_signed_and_customer_fields(self):
        since = datetime(2026, 12, 1, 10, 0, tzinfo=BJ)
        full = stage.info("signed", since, "HT-1", date(2026, 12, 1), None, date(2026, 12, 9), internal=True)
        self.assertEqual((full["contract_no"], full["signed_on"], full["lead_days"], full["lead_overdue"]),
                         ("HT-1", "2026-12-01", None, False))
        self.assertEqual(full["stage_since"], since.isoformat())
        cust = stage.info("signed", since, "HT-1", date(2026, 12, 1), None, date(2026, 12, 9), internal=False)
        self.assertNotIn("contract_no", cust)                       # 合同编号只给平台 / 本代理商
        old = stage.info("delivered", None, None, None, None, date(2026, 12, 9), internal=True)
        self.assertEqual((old["stage"], old["stage_since"], old["delivered_on"]), ("delivered", None, None))


def _calls_stage_check(fn: ast.FunctionDef) -> bool:
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "check"
               and isinstance(n.func.value, ast.Name) and n.func.value.id == "stage" for n in ast.walk(fn))


class WiringTest(unittest.TestCase):
    """静态清单：规划列出的写接口（含移回、启用网关、切换配置来源）都接了 stage.check；读接口、移出、报废没接（停用网关和启用共用 _set_status，只拦 enable）。删掉任何一处接入这里就红（库里的行为见 _db 测试）。"""
    # _set_status 里只在 action == "enable" 时拦（停用不拦），DB 测试分别验
    GATED = {"api_admin_gateways.py": {"gateway_register", "gateway_credentials", "_set_status", "gateway_config_source"},
             "api_admin_devcfg.py": {"bus_create", "bus_patch", "bus_delete", "config_device_assign", "config_device_patch",
                                     "config_device_replace", "config_device_restore", "gateway_config_submit"},
             "api_admin_configpush.py": {"config_push", "config_rollback"}}
    NOT_GATED = {"api_admin_devcfg.py": {"config_device_remove", "config_devices", "gateway_device_config",
                                         "gateway_configs", "gateway_config_get"},
                 "api_admin_configpush.py": {"config_push_state"},
                 "api_admin_gateways.py": {"gateway_detail"},
                 "api_admin_assets.py": {"asset_scrap"}}

    def funcs(self, name):
        tree = ast.parse((ROOT / "newco" / name).read_text(encoding="utf-8"))
        return {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}

    def test_gated(self):
        for f, names in self.GATED.items():
            fs = self.funcs(f)
            for n in names:
                with self.subTest(f=f, fn=n):
                    self.assertTrue(_calls_stage_check(fs[n]))

    def test_not_gated(self):
        for f, names in self.NOT_GATED.items():
            fs = self.funcs(f)
            for n in names:
                with self.subTest(f=f, fn=n):
                    self.assertFalse(_calls_stage_check(fs[n]))


class MigrationTextTest(unittest.TestCase):
    MIG = ROOT / "deploy" / "db" / "init" / "99zj-project-stage.sql"

    def test_mounted_and_rollback_documented(self):
        self.assertIn("99zj-project-stage.sql", (ROOT / "compose.yaml").read_text(encoding="utf-8"))
        text = self.MIG.read_text(encoding="utf-8")
        self.assertIn("SET LOCAL lock_timeout = '5s';", text)
        self.assertIn("-- DELETE FROM schema_migrations WHERE filename = '99zj-project-stage.sql';", text)


if __name__ == "__main__":
    unittest.main()
