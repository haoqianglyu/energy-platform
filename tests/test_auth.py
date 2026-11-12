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


if __name__ == "__main__":
    unittest.main()
