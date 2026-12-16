import unittest

from newco import auth


class TestPassword(unittest.TestCase):
    def test_hash_verify(self):
        h = auth.hash_password("s3cret-pw")
        self.assertTrue(h.startswith("$argon2id$"))
        self.assertTrue(auth.verify_password(h, "s3cret-pw"))
        self.assertFalse(auth.verify_password(h, "s3cret-px"))
        self.assertFalse(auth.verify_password(None, "s3cret-pw"))
        self.assertFalse(auth.verify_password("not-a-hash", "s3cret-pw"))


class TestLimiter(unittest.TestCase):
    def setUp(self):
        self.t = 1000.0
        self.lim = auth.FailLimiter(window_s=300, max_fails=10, clock=lambda: self.t)

    def test_blocks_after_10_in_window(self):
        k = ("ip", "1.2.3.4")
        for _ in range(9):
            self.lim.fail(k)
        self.assertEqual(self.lim.retry_after(k), 0)
        self.lim.fail(k)
        self.assertGreater(self.lim.retry_after(k), 0)
        self.t += 301
        self.assertEqual(self.lim.retry_after(k), 0)

    def test_sliding_window(self):
        k = ("user", "admin")
        for i in range(10):
            self.lim.fail(k)
            self.t += 20          # 失败分布在 180 s 内
        self.assertGreater(self.lim.retry_after(k), 0)
        self.t = 1000 + 301       # 第一次失败滑出窗口 → 9 次
        self.assertEqual(self.lim.retry_after(k), 0)

    def test_either_key_blocks_and_reset(self):
        ip, user = ("ip", "1.2.3.4"), ("user", "admin")
        for _ in range(10):
            self.lim.fail(("ip", "9.9.9.9"), user)
        self.assertGreater(self.lim.retry_after(ip, user), 0)   # 换 IP，同一用户名仍被拒
        self.lim.reset(user)
        self.assertEqual(self.lim.retry_after(ip, user), 0)


class TestRequestPath(unittest.TestCase):
    def test_path_not_from_host_header(self):
        """登录校验看的路径和路由用的是同一个，不受 Host 头的写法影响。"""
        from fastapi.testclient import TestClient
        from newco import api
        cl = TestClient(api.app)
        for host in ("testserver", "x/api/health?", "x/api/health#", "x/api/auth/login?a="):
            self.assertEqual(cl.get("/api/admin/users", headers={"host": host}).status_code, 401, host)
        r = cl.post("/api/alarms/1/ack", json={}, headers={"host": "x/health?", "origin": "https://evil.example.com"})
        self.assertEqual(r.status_code, 403)          # 来源校验也是


if __name__ == "__main__":
    unittest.main()


class TestWriteOrigin(unittest.TestCase):
    """写请求来源校验（计划 §1.2 G17）：纯函数 + 经 api 中间件（被拒的请求在登录校验之前返回，不碰数据库）。"""
    ALLOWED = auth.allowed_origins({"SITE_DOMAIN": "iot.example.com", "ADMIN_DOMAIN": "controliot.example.com"})
    JSON = {"content-type": "application/json", "content-length": "2", "host": "iot.example.com"}

    def check(self, method, headers, path="/api/alarms/ack"):
        return auth.write_request_problem(method, path, headers, self.ALLOWED)

    def test_allowed_origins_env(self):
        self.assertEqual(self.ALLOWED, {"https://iot.example.com", "https://controliot.example.com"})
        self.assertEqual(auth.allowed_origins({"ALLOWED_ORIGINS": " https://A.example.com/ ,http://localhost:5173",
                                               "SITE_DOMAIN": "ignored.example.com"}),
                         {"https://a.example.com", "http://localhost:5173"})
        self.assertEqual(auth.allowed_origins({}), frozenset())

    def test_second_domain_same_origin_without_env(self):
        # 第二套域名（data / control.keduyun.cn，PR #75）：api 的 SITE_DOMAIN / ADMIN_DOMAIN 仍是老域名，
        # 新域名下的写请求是同源（Caddy 透传 Host），不改 api 环境变量也放行；跨套（新 → 老）仍拒
        allowed = auth.allowed_origins({"SITE_DOMAIN": "iot.cosyhome.com.cn", "ADMIN_DOMAIN": "controliot.cosyhome.com.cn"})
        for host in ("data.keduyun.cn", "control.keduyun.cn", "data.keducloud.com.cn", "control.keducloud.com.cn"):
            h = {"content-type": "application/json", "content-length": "2", "host": host, "origin": f"https://{host}"}
            self.assertIsNone(auth.write_request_problem("POST", "/api/auth/login", h, allowed), host)
        cross = {"content-type": "application/json", "content-length": "2", "host": "controliot.cosyhome.com.cn",
                 "origin": "https://data.keduyun.cn"}
        self.assertEqual(auth.write_request_problem("POST", "/api/alarms/ack", cross, allowed), (403, "origin not allowed"))

    def test_get_and_non_api_pass(self):
        self.assertIsNone(self.check("GET", {"origin": "https://evil.example.com"}))
        self.assertIsNone(self.check("POST", {"content-type": "text/plain", "content-length": "3"}, path="/health"))

    def test_content_type(self):
        self.assertIsNone(self.check("POST", self.JSON))
        self.assertIsNone(self.check("POST", {**self.JSON, "content-type": "application/json; charset=utf-8"}))
        for ct in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x",
                   "application/jsonp"):
            self.assertEqual(self.check("POST", {**self.JSON, "content-type": ct})[0], 415, ct)
        for m in ("PUT", "PATCH", "DELETE"):
            self.assertEqual(self.check(m, {**self.JSON, "content-type": "text/plain"})[0], 415, m)
        # 有体但没 Content-Type → 415；完全空体（单条确认告警、退出）→ 放行，只靠 Origin
        self.assertEqual(self.check("POST", {"content-length": "5"})[0], 415)
        self.assertEqual(self.check("POST", {"transfer-encoding": "chunked"})[0], 415)
        self.assertIsNone(self.check("POST", {}))
        self.assertIsNone(self.check("POST", {"content-length": "0"}))

    def test_origin(self):
        for o in ("https://iot.example.com", "https://controliot.example.com", "https://IOT.example.com/"):
            self.assertIsNone(self.check("POST", {**self.JSON, "origin": o}), o)
        self.assertIsNone(self.check("POST", {"content-length": "0", "host": "10.0.0.1:8080", "origin": "http://10.0.0.1:8080"}))
        for o in ("https://evil.example.com", "https://iot.example.com.evil.cn", "null", "http://controliot.example.com"):
            self.assertEqual(self.check("POST", {**self.JSON, "origin": o}), (403, "origin not allowed"), o)
        self.assertEqual(self.check("POST", {"origin": "https://evil.example.com"})[0], 403)   # 空体也要过 Origin

    def test_middleware(self):
        from fastapi.testclient import TestClient

        from newco import api
        c = TestClient(api.app, base_url="https://iot.example.com")
        r = c.post("/api/auth/login", content="username=a&password=b",
                   headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(r.status_code, 415)
        r = c.post("/api/alarms/1/ack", json={}, headers={"Origin": "https://evil.example.com"})
        self.assertEqual(r.status_code, 403)
        r = c.post("/api/alarms/1/ack")   # 空体、同源（无 Origin）：过来源校验，未登录 → 401
        self.assertEqual(r.status_code, 401)
        self.assertEqual(c.get("/api/stations", headers={"Origin": "https://evil.example.com"}).status_code, 401)
