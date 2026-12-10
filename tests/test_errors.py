"""统一错误格式（接口文档计划第 2 段）：每种错误都带顶层 code，detail 的形状不变。不连数据库。"""
import os
import unittest
from collections import Counter
from datetime import date
from unittest import mock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from newco import api, authz, errors, license
from newco.api import app


class Registry(unittest.TestCase):
    def test_codes_unique_and_one_status_each(self):
        # dict 的键天然不重复；这里再查格式和默认码都已登记、状态码一致
        for code, (status, meaning, action) in errors.CODES.items():
            self.assertRegex(code, r"^[a-z][a-z0-9_]*$")
            self.assertTrue(100 <= status <= 599 and meaning and action, code)
        for status, code in errors.DEFAULT_CODE.items():
            self.assertEqual(errors.CODES[code][0], status, code)
        self.assertEqual(len(set(errors.DEFAULT_CODE.values())), len(errors.DEFAULT_CODE))

    def test_api_error_rejects_wrong_status(self):
        with self.assertRaises(ValueError):
            errors.ApiError(400, "x", "already_exists")
        with self.assertRaises(ValueError):
            errors.ApiError(400, "x", "no_such_code")
        self.assertEqual(errors.ApiError(409, "x", "already_exists").code, "already_exists")

    def test_license_code_matches(self):
        self.assertEqual(errors.CODES[license.ERROR_CODE][0], 402)

    def test_code_table_in_openapi(self):
        from newco import apidoc
        spec = apidoc.build_openapi(app, public_paths=frozenset(api.PUBLIC_PATHS))
        for code in errors.CODES:
            self.assertIn(f"`{code}`", spec["info"]["description"])
        self.assertIn("ErrorResponse", spec["components"]["schemas"])
        self.assertNotIn("HTTPValidationError", spec["components"]["schemas"])


class Handlers(unittest.TestCase):
    """真实 app 上不碰库的错误路径。"""

    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(app)

    def test_401_middleware(self):
        r = self.c.get("/api/stations")
        self.assertEqual((r.status_code, r.json()), (401, {"detail": "not authenticated", "code": "not_authenticated"}))

    def test_403_origin_and_415(self):
        r = self.c.post("/api/auth/login", json={"username": "a", "password": "b"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["code"], "origin_not_allowed")
        self.assertIsInstance(r.json()["detail"], str)
        r = self.c.post("/api/auth/login", content=b"x", headers={"Content-Type": "text/plain"})
        self.assertEqual(r.status_code, 415)
        self.assertEqual(r.json()["code"], "unsupported_media_type")

    def test_403_readonly(self):
        with mock.patch.object(api, "_session_user", return_value={"id": 1, "login": "demo-admin", "display_name": "", "tenant_id": None}), \
             mock.patch.object(authz, "READONLY_LOGINS", frozenset({"demo-admin"})):
            r = self.c.post("/api/auth/password", json={"old_password": "x", "new_password": "yyyyyyyy"})
        self.assertEqual((r.status_code, r.json()), (403, {"detail": "read-only account", "code": "readonly_account"}))

    def test_422_keeps_list(self):
        r = self.c.post("/api/auth/login", json={"username": ""})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["code"], "validation_failed")
        self.assertIsInstance(r.json()["detail"], list)
        self.assertIn("loc", r.json()["detail"][0])

    def test_429_keeps_retry_after(self):
        with mock.patch.object(api.limiter, "retry_after", return_value=42):
            r = self.c.post("/api/auth/login", json={"username": "a", "password": "b"})
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r.json(), {"detail": "too many failed attempts", "code": "too_many_attempts", "retry_after_s": 42})
        self.assertEqual(r.headers["Retry-After"], "42")

    def test_500_from_middleware(self):
        # 真实 app：中间件里（查会话时）出错也返回带 code 的 JSON，异常照常抛出记日志
        c = TestClient(app, raise_server_exceptions=False)
        with mock.patch.object(api, "_session_user", side_effect=RuntimeError("db down")):
            r = c.get("/api/stations")
        self.assertEqual((r.status_code, r.json()), (500, {"detail": "Internal Server Error", "code": "internal_error"}))
        with mock.patch.object(api, "_session_user", side_effect=RuntimeError("db down")), self.assertRaises(RuntimeError):
            TestClient(app).get("/api/stations")

    def test_404_unknown_path(self):
        r = self.c.get("/no-such-path")
        self.assertEqual((r.status_code, r.json()["code"]), (404, "not_found"))


class Mini(unittest.TestCase):
    """小 app 装同一套处理器，覆盖 402 / 403 / 404 / 409 / 500 和默认码。"""

    @classmethod
    def setUpClass(cls):
        a = FastAPI()
        errors.install(a)

        class B(BaseModel):
            n: int

        @a.get("/plain/{status}")
        def plain(status: int):
            raise HTTPException(status, "old style")

        @a.get("/conflict")
        def conflict():
            raise errors.ApiError(409, "login x already exists", "already_exists")

        @a.get("/station/{admin}")
        def station(admin: int):
            P = authz.Principal(user={"id": 1}, stations={}, is_platform_admin=bool(admin), agent_ids=frozenset())
            P.require_station(None, "not found")

        @a.get("/lic")
        def lic():
            old = {7: {"kind": "paid", "starts_on": date(2020, 1, 1), "ends_on": date(2020, 12, 31)}}   # 早已过期 = 已停用
            with mock.patch.dict(os.environ, {"LICENSE_ENFORCE": "1"}), mock.patch.object(license, "load", return_value=old):
                license.check(None, 7)

        @a.get("/boom")
        def boom():
            raise RuntimeError("x")

        @a.post("/v")
        def v(b: B):
            return b

        cls.c = TestClient(a, raise_server_exceptions=False)

    def test_default_codes(self):
        for status, code in ((400, "bad_request"), (403, "forbidden"), (404, "not_found"), (409, "conflict"), (418, "http_418")):
            r = self.c.get(f"/plain/{status}")
            self.assertEqual((r.status_code, r.json()), (status, {"detail": "old style", "code": code}))

    def test_explicit_code(self):
        r = self.c.get("/conflict")
        self.assertEqual((r.status_code, r.json()["code"]), (409, "already_exists"))

    def test_missing_object_404_vs_403(self):
        self.assertEqual(self.c.get("/station/1").json(), {"detail": "not found", "code": "not_found"})
        r = self.c.get("/station/0")
        self.assertEqual((r.status_code, r.json()["code"]), (403, "out_of_scope"))

    def test_402_detail_object_unchanged(self):
        r = self.c.get("/lic")
        self.assertEqual(r.status_code, 402)
        self.assertEqual(r.json()["code"], "license_suspended")
        self.assertEqual(r.json()["detail"]["code"], "license_suspended")
        self.assertEqual(set(r.json()["detail"]), {"code", "state", "ends_on", "message"})

    def test_500(self):
        r = self.c.get("/boom")
        self.assertEqual((r.status_code, r.json()), (500, {"detail": "Internal Server Error", "code": "internal_error"}))

    def test_405(self):
        r = self.c.post("/conflict")
        self.assertEqual((r.status_code, r.json()["code"]), (405, "method_not_allowed"))
        self.assertEqual(r.headers.get("allow"), "GET")


class Coverage(unittest.TestCase):
    def test_all_statuses_in_code_have_default(self):
        # 源码里 HTTPException / ApiError 用到的状态码都要有默认码，避免出现 http_xxx
        import pathlib
        import re
        used = Counter()
        for f in pathlib.Path(api.__file__).parent.glob("*.py"):
            for m in re.finditer(r"(?:HTTPException|ApiError)\((\d{3})", f.read_text(encoding="utf-8")):
                used[int(m.group(1))] += 1
        self.assertTrue(used)
        self.assertEqual(set(used) - set(errors.DEFAULT_CODE), set())

    def test_literal_codes_match_status(self):
        # 多数 ApiError 分支要连库才走到：静态核对字面量的「状态码 + 码」，写错不会等到线上变 500
        import ast
        import pathlib
        n = 0
        for f in pathlib.Path(api.__file__).parent.glob("*.py"):
            for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call):
                    continue
                fn = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                if fn not in ("ApiError", "response") or not node.args or not isinstance(node.args[0], ast.Constant):
                    continue
                code = next((k.value for k in node.keywords if k.arg == "code"), None)
                if code is None and len(node.args) >= 3:
                    code = node.args[2]
                if isinstance(code, ast.Constant):
                    n += 1
                    self.assertEqual(errors.CODES.get(code.value, (None,))[0], node.args[0].value,
                                     f"{f.name}:{node.lineno} {code.value}")
        self.assertGreater(n, 30)


if __name__ == "__main__":
    unittest.main()
