"""P1-11 产品模块：拦截函数、开关读法、模块归一化、页面归属表（不连库）；以及「哪些接口接了拦截」的静态清单。库集成见 tests/test_license_products_db.py。"""
import ast
import os
import pathlib
import re
import unittest
from unittest import mock

from newco import products
from newco.errors import CODES, ApiError

ROOT = pathlib.Path(__file__).resolve().parents[1]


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
            os.environ.pop("PRODUCT_ENFORCE", None)
            self.assertFalse(products.enforce())
            c = FakeConn((["energy"],))
            products.check(c, 1, "realtime")
            self.assertEqual(c.calls, 0)                                   # 开关关着不查库、不拦
        for v in ("0", "", "no", "off"):
            with mock.patch.dict(os.environ, {"PRODUCT_ENFORCE": v}):
                self.assertFalse(products.enforce(), v)

    def test_on_blocks_missing_product(self):
        for v in ("1", "true", "YES", " on "):
            with mock.patch.dict(os.environ, {"PRODUCT_ENFORCE": v}):
                self.assertTrue(products.enforce(), v)
        with mock.patch.dict(os.environ, {"PRODUCT_ENFORCE": "1"}):
            for page in ("realtime", "report"):
                with self.assertRaises(ApiError) as e:
                    products.check(FakeConn((["energy"],)), 1, page)
                self.assertEqual((e.exception.status_code, e.exception.code, e.exception.detail),
                                 (403, "product_not_enabled", "该项目未开通设备运维模块"))
            with self.assertRaises(ApiError) as e:
                products.check(FakeConn((["ops"],)), 1, "energy_analysis")
            self.assertEqual(e.exception.detail, "该项目未开通能源管理模块")
            products.check(FakeConn((["ops"],)), 1, "realtime")
            products.check(FakeConn((["energy", "ops"],)), 1, "report")
            products.check(FakeConn((None,)), 1, "realtime")               # 没有许可行（跟进阶段未开通）：不拦
            products.check(FakeConn(None), 1, "realtime")                  # 站不存在：不管，由接口自己报
            with self.assertRaises(KeyError):
                products.check(FakeConn((["ops"],)), 1, "no_such_page")   # 页面名写错开发期就报

    def test_error_code_registered(self):
        self.assertEqual(CODES[products.ERROR_CODE][0], 403)
        self.assertNotEqual(CODES[products.ERROR_CODE][0], CODES["license_suspended"][0])   # 和年费停服 402 分开


class ValuesTest(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(products.normalize(["ops", "energy", "ops"]), ["energy", "ops"])
        self.assertEqual(products.normalize(("ops",)), ["ops"])
        for bad in ([], None, ["x"], ["ops", "x"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                products.normalize(bad)

    def test_effective_and_allowed(self):
        self.assertEqual(products.effective(None), ["energy", "ops"])      # 没有许可行 = 两个都开（同拦截口径）
        self.assertEqual(products.effective(["ops", "energy"]), ["energy", "ops"])
        self.assertTrue(products.allowed(["energy"], "overview"))          # 不在归属表里 = 公共页
        self.assertFalse(products.allowed(["energy"], "realtime"))
        self.assertTrue(products.allowed(None, "report"))

    def test_page_table(self):
        """归属按规划 3.4 的表（产品决策）：设备运维 = 实时监控、诊断报告；能源管理 = 用能分析；公共页不在表里。"""
        self.assertEqual(products.PAGE_PRODUCT, {"energy_analysis": "energy", "realtime": "ops", "report": "ops"})
        self.assertTrue(set(products.PAGE_PRODUCT.values()) <= set(products.PRODUCTS))
        for public in ("overview", "history", "alarms"):
            self.assertNotIn(public, products.PAGE_PRODUCT)

    def test_mock_page_table_same(self):
        """前端模拟数据里的 product_pages 和后端同一份（改归属时两边一起改）。"""
        js = (ROOT / "web" / "src" / "api" / "mock.js").read_text(encoding="utf-8")
        m = re.search(r"product_pages: \{([^}]*)\}", js)
        self.assertIsNotNone(m)
        self.assertEqual(dict(re.findall(r"(\w+): '(\w+)'", m.group(1))), products.PAGE_PRODUCT)


def _gate_pages(fn: ast.FunctionDef) -> set[str]:
    """函数里 require_product(…, "页面") / A.require_product(…, "页面") 的页面名。"""
    out = set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Call):
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
            if name == "require_product" and len(n.args) == 2 and isinstance(n.args[1], ast.Constant):
                out.add(n.args[1].value)
    return out


def _calls(fn: ast.FunctionDef, name: str) -> bool:
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == name for n in ast.walk(fn))


class WiringTest(unittest.TestCase):
    """静态清单：设备运维的接口（实时监控、数字孪生、诊断报告）接了 require_product，公共页和底座没接。删掉任何一处接入这里就红。"""
    GATED = {"api.py": {"realtime": "realtime", "twin_layout": "realtime", "twin_live": "realtime"},
             "api_ai.py": {"_site": "report"}}
    AI_VIA_SITE = {"ai_latest", "ai_patrols", "ai_reports", "ai_daily", "ai_feedback"}   # 诊断报告的接口都经 _site
    NOT_GATED = {"api.py": {"stations", "points", "series", "latest", "overview", "history", "history_points", "alarms"},
                 "api_ai.py": {"runs"}}   # /api/runs 总览「今日启停」也用，算公共

    def funcs(self, name):
        tree = ast.parse((ROOT / "newco" / name).read_text(encoding="utf-8"))
        return {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}

    def test_gated(self):
        for f, names in self.GATED.items():
            fs = self.funcs(f)
            for n, page in names.items():
                with self.subTest(f=f, fn=n):
                    self.assertEqual(_gate_pages(fs[n]), {page})
                    self.assertIn(page, products.PAGE_PRODUCT)
        fs = self.funcs("api_ai.py")
        for n in self.AI_VIA_SITE:
            with self.subTest(fn=n):
                self.assertTrue(_calls(fs[n], "_site"))

    def test_not_gated(self):
        for f, names in self.NOT_GATED.items():
            fs = self.funcs(f)
            for n in names:
                with self.subTest(f=f, fn=n):
                    self.assertEqual(_gate_pages(fs[n]), set())
                    self.assertFalse(_calls(fs[n], "_site"))


class MigrationTextTest(unittest.TestCase):
    MIG = ROOT / "deploy" / "db" / "init" / "99zk-license-products.sql"

    def test_mounted_switch_and_rollback_documented(self):
        compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("99zk-license-products.sql", compose)
        self.assertIn("PRODUCT_ENFORCE: ${PRODUCT_ENFORCE:-0}", compose)
        import yaml
        svcs = yaml.safe_load(compose)["services"]
        for name in ("api", "agent"):   # api 拦接口；agent 按模块跳过巡检和日报（同一个开关，漏注入 agent 时开关开了巡检照跑）
            self.assertEqual(svcs[name]["environment"].get("PRODUCT_ENFORCE"), "${PRODUCT_ENFORCE:-0}", name)
        text = self.MIG.read_text(encoding="utf-8")
        self.assertIn("SET LOCAL lock_timeout = '5s';", text)
        self.assertIn("-- CREATE TABLE license_products_backup_99zk AS", text)
        self.assertIn("-- DELETE FROM schema_migrations WHERE filename = '99zk-license-products.sql';", text)
        self.assertLess(text.index("-- CREATE TABLE license_products_backup_99zk"), text.index("-- ALTER TABLE station_license DROP COLUMN"))   # 先备份再删


if __name__ == "__main__":
    unittest.main()
