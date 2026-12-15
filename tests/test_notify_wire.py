"""自动化 A 期 N2：群机器人适配器 newco/notify_wire.py（设计 §6.5、§6.6、§6.8；§11.2 N2 条目）。

纯逻辑，不连库、不外发：HTTP 一律走 httpx.MockTransport，DNS 用假解析。钥匙每次临时生成。
"""
import base64
import contextlib
import datetime as dt
import hashlib
import hmac
import io
import json
import os
import unittest
import urllib.parse
from unittest import mock

import httpx

from newco import notify_wire as w

# 假令牌运行时拼出来（字面量会被 gitleaks 当成密钥）
FAKE_KEY = "-".join(("693a91f6", "7aaa", "4bc4", "97a0", "0ec2b1fa5aaa"))
WECOM = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=" + FAKE_KEY
DING = "https://oapi.dingtalk.com/robot/send?access_token=" + "a1" * 32
SECRET = "SEC" + "0123456789abcdef" * 4
PUBLIC = lambda host: ["203.119.0.10"]   # noqa: E731  假 DNS：公网地址
NOW_MS = 1765420800000


class WhitelistTest(unittest.TestCase):
    def test_ok_and_normalized(self):
        self.assertEqual(w.check_url("wecom", WECOM, resolve=PUBLIC), WECOM)
        self.assertEqual(w.check_url("dingtalk", DING, resolve=PUBLIC), DING)
        self.assertEqual(w.check_url("wecom", WECOM.replace("qyapi.weixin.qq.com", "QYAPI.Weixin.qq.com:443"),
                                     resolve=PUBLIC), WECOM)

    def test_twenty_rejections(self):
        key = "key=" + FAKE_KEY
        bad = [
            ("wecom", "http://qyapi.weixin.qq.com/cgi-bin/webhook/send?" + key),             # 非 https
            ("wecom", "https://qyapi.weixin.qq.com:8443/cgi-bin/webhook/send?" + key),        # 非 443
            ("wecom", "https://qyapi.weixin.qq.com.evil.com/cgi-bin/webhook/send?" + key),    # 后缀伪装
            ("wecom", "https://evil.com/qyapi.weixin.qq.com/cgi-bin/webhook/send?" + key),    # 别的域名
            ("wecom", "https://qyapi.weixin.qq.com@evil.com/cgi-bin/webhook/send?" + key),    # userinfo 伪装
            ("wecom", "https://u:p@qyapi.weixin.qq.com/cgi-bin/webhook/send?" + key),         # 带账号
            ("wecom", "https://xqyapi.weixin.qq.com/cgi-bin/webhook/send?" + key),            # 近似域名
            ("wecom", "https://qyapi.weixin.qq.com/cgi-bin/webhook/send/../x?" + key),        # 路径不对
            ("wecom", "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?" + key + "&a=1"),    # 多余参数
            ("wecom", "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?" + key + "&" + key), # 重复参数
            ("wecom", "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key="),                # 空令牌
            ("wecom", "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=a%2F..%2Fb12345"), # 令牌字符不对
            ("wecom", "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?" + key + "#frag"),   # 片段
            ("wecom", "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?" + key + "\n"),      # 控制字符
            ("wecom", "https://127.0.0.1/cgi-bin/webhook/send?" + key),                       # IP 直连
            ("wecom", DING),                                                                  # 类型和地址对不上
            ("dingtalk", WECOM),                                                              # 同上
            ("dingtalk", "https://oapi.dingtalk.com/robot/send?key=" + "a1" * 32),            # 参数名不对
            ("dingtalk", "https://oapi.dingtalk.com:443@127.0.0.1/robot/send?access_token=" + "a1" * 32),
            ("slack", WECOM),                                                                 # 未知类型
        ]
        self.assertEqual(len(bad), 20)
        for kind, url in bad:
            with self.subTest(url=url), self.assertRaises(w.WireError):
                w.check_url(kind, url, resolve=PUBLIC)

    def test_private_dns_rejected(self):
        for ips in (["10.0.0.5"], ["127.0.0.1"], ["100.64.0.1"], ["169.254.169.254"], ["::1"], ["::ffff:192.168.1.1"],
                    ["203.119.0.10", "172.16.0.1"], ["0.0.0.0"], []):
            with self.subTest(ips=ips), self.assertRaises(w.WireError):
                w.check_url("wecom", WECOM, resolve=lambda h, ips=ips: ips)

        def boom(h):
            raise OSError("nxdomain")
        with self.assertRaises(w.WireError):
            w.check_url("wecom", WECOM, resolve=boom)
        with self.assertRaises(w.WireError):   # 解析结果不是 IP：也是 WireError，不是 ValueError
            w.check_url("wecom", WECOM, resolve=lambda h: ["not-an-ip"])

    def test_token_must_match_whole(self):
        # 前 8 位合法、后面带编码字符：令牌要整串匹配（评审 M28）
        for tail in ("%23x", "%2Fx", "%40evil.com", "%0a"):
            with self.subTest(tail=tail), self.assertRaises(w.WireError):
                w.check_url("wecom", "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abcdefgh" + tail, resolve=PUBLIC)

    def test_error_message_has_no_url(self):
        with self.assertRaises(w.WireError) as cm:
            w.check_url("wecom", WECOM + "&a=1", resolve=PUBLIC)
        self.assertNotIn("693a91f6", str(cm.exception))


class HashTest(unittest.TestCase):
    K = b"k" * 32

    def test_same_robot_different_spelling(self):
        h = w.url_hash(WECOM, self.K)
        for v in (WECOM.replace("https://qyapi.weixin.qq.com", "HTTPS://QYAPI.WEIXIN.QQ.COM"),
                  WECOM.replace("qq.com/", "qq.com:443/"), WECOM + "#x", " " + WECOM + " "):
            self.assertEqual(w.url_hash(v, self.K), h, v)
        a = "https://oapi.dingtalk.com/robot/send?access_token=abc&timestamp=1"
        b = "https://oapi.dingtalk.com/robot/send?timestamp=1&access_token=abc"
        self.assertEqual(w.url_hash(a, self.K), w.url_hash(b, self.K))

    def test_different_robot_or_key(self):
        h = w.url_hash(WECOM, self.K)
        self.assertNotEqual(w.url_hash(WECOM.replace("5aaa", "5aab"), self.K), h)
        self.assertNotEqual(w.url_hash(WECOM.replace("5aaa", "5AAA"), self.K), h)   # 令牌大小写敏感
        self.assertNotEqual(w.url_hash(WECOM, b"j" * 32), h)
        self.assertEqual(len(h), 32)
        self.assertNotEqual(h, hashlib.sha256(WECOM.encode()).digest())   # 加盐，不是裸哈希
        with self.assertRaises(w.WireError):
            w.url_hash(WECOM, b"short")

    def test_tail(self):
        self.assertEqual(w.url_tail(WECOM), "5aaa")


class SealTest(unittest.TestCase):
    def setUp(self):
        k = w.keygen()
        self.env = k
        self.sk = w.load_secret_key(k)
        self.pub = w.load_public_key(k)

    def test_roundtrip(self):
        for purpose, text in (("url", WECOM), ("secret", SECRET), ("url", "中文 地址")):
            blob = w.seal(self.pub, text, purpose=purpose)
            self.assertEqual(w.open_sealed(self.sk, blob, purpose=purpose), text)
            self.assertNotIn(text.encode(), blob)
        self.assertNotEqual(w.seal(self.pub, WECOM, purpose="url"), w.seal(self.pub, WECOM, purpose="url"))

    def test_tamper(self):
        blob = w.seal(self.pub, WECOM, purpose="url")
        for i in (0, 3, 20, 45, len(blob) - 1):   # 版本、指纹、临时公钥、nonce、标签
            bad = bytearray(blob)
            bad[i] ^= 1
            with self.subTest(i=i), self.assertRaises(w.WireError):
                w.open_sealed(self.sk, bytes(bad), purpose="url")
        zero_eph = blob[:9] + bytes(32) + blob[41:]   # 全零临时公钥：exchange 本身报错，也要是 WireError
        for bad in (blob[:-1], blob[:40], b"", blob + b"x", zero_eph):
            with self.assertRaises(w.WireError):
                w.open_sealed(self.sk, bad, purpose="url")

    def test_wrong_key_and_purpose(self):
        blob = w.seal(self.pub, WECOM, purpose="url")
        other = w.load_secret_key(w.keygen())
        with self.assertRaises(w.WireError):
            w.open_sealed(other, blob, purpose="url")
        with self.assertRaises(w.WireError):   # 把地址密文当密钥列解
            w.open_sealed(self.sk, blob, purpose="secret")
        with self.assertRaises(w.WireError):
            w.seal(self.pub, WECOM, purpose="other")

    def test_key_loading_and_repr(self):
        self.assertNotIn(self.env["NOTIFY_SECRET_KEY"], repr(self.sk) + str(self.sk))
        with mock.patch.dict(os.environ, {"NOTIFY_SECRET_KEY": self.env["NOTIFY_SECRET_KEY"]}):
            with self.assertRaises(w.WireError):   # 显式传空配置不回落到进程环境
                w.load_secret_key({})
            self.assertEqual(w.load_secret_key().public, self.sk.public)   # 不传才读环境
        for env in ({}, {"NOTIFY_SECRET_KEY": "not base64!"}, {"NOTIFY_SECRET_KEY": base64.b64encode(b"x" * 31).decode()}):
            with self.assertRaises(w.WireError):
                w.load_secret_key(env)
        with self.assertRaises(w.WireError):
            w.load_hash_key({"NOTIFY_HASH_KEY": base64.b64encode(b"x" * 16).decode()})
        self.assertEqual(len(w.load_hash_key(self.env)), 32)

    def test_keygen_cli(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(w.main(["keygen"]), 0)
        env = dict(line.split("=", 1) for line in out.getvalue().splitlines())
        self.assertEqual(set(env), {"NOTIFY_SECRET_KEY", "NOTIFY_PUBLIC_KEY", "NOTIFY_HASH_KEY"})
        sk, pub = w.load_secret_key(env), w.load_public_key(env)
        self.assertEqual(sk.public, pub)
        self.assertEqual(w.open_sealed(sk, w.seal(pub, "x", purpose="url"), purpose="url"), "x")


class SignTest(unittest.TestCase):
    def test_official_sample(self):
        # 照官方 Python 样例逐行写（customize-robot-security-settings）
        timestamp = str(NOW_MS)
        secret = "this is secret"
        secret_enc = secret.encode("utf-8")
        string_to_sign = "{}\n{}".format(timestamp, secret)
        hmac_code = hmac.new(secret_enc, string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
        self.assertEqual(w.dingtalk_sign(secret, NOW_MS), sign)

    def test_fixed_vector(self):
        # 独立算出：printf '%s\n%s' 1700000000000 <secret> | openssl dgst -sha256 -hmac <secret> -binary | base64
        s = "SEC0123456789abcdef0123456789abcdef"
        self.assertEqual(w.dingtalk_sign(s, 1700000000000), "hJ95%2FXWePTzrSwXDHEJJY1Ta0B6qiG%2FYMxNzB4v4U2w%3D")


class PayloadTest(unittest.TestCase):
    def test_wecom(self):
        p = w.build_payload("wecom", "正文", ["13800001111"])
        self.assertEqual(p, {"msgtype": "text", "text": {"content": "正文", "mentioned_mobile_list": ["13800001111"]}})
        self.assertNotIn("mentioned_mobile_list", w.build_payload("wecom", "正文")["text"])

    def test_dingtalk(self):
        p = w.build_payload("dingtalk", "正文", ["13800001111", "13800001111"])
        self.assertEqual(p, {"msgtype": "text", "text": {"content": "正文"},
                             "at": {"atMobiles": ["13800001111"], "isAtAll": False}})

    def test_reject(self):
        for args in (("wecom", "", ()), ("wecom", "字" * 501, ()), ("wecom", "x", ["@all"]),
                     ("wecom", "x", ["1380000111"]), ("wecom", "x", ["13800001111"] * 6 + ["13900001111"]),
                     ("slack", "x", ())):
            with self.subTest(args=args[0:1] + (len(args[1]),) + (args[2],)), self.assertRaises(w.WireError):
                w.build_payload(*args)


class RenderTest(unittest.TestCase):
    AT = dt.datetime(2026, 12, 11, 2, 3, 4, tzinfo=dt.timezone.utc)

    def msg(self, **kw):
        m = {"kind": "alarm", "alarm_id": 42, "severity": "critical", "station": "一号空压站", "device": "1# 空压机",
             "rule": "排气压力过高", "value": "0.92 MPa", "threshold": "0.85 MPa", "at": self.AT, "description": "持续 5 分钟"}
        m.update(kw)
        return m

    def test_content(self):
        t = w.render(self.msg(), "admin.example.com")
        self.assertTrue(t.startswith("【严重告警】"))
        for s in ("站点：一号空压站", "设备：1# 空压机", "规则：排气压力过高", "当前值 / 阈值：0.92 MPa / 0.85 MPa",
                  "时间：2026-12-11 10:03:04", "持续 5 分钟"):
            self.assertIn(s, t)
        self.assertTrue(t.endswith("https://admin.example.com/alarms/42"))
        self.assertIn("【告警已恢复】", w.render(self.msg(kind="recovered", severity=None), "a.example.com"))
        self.assertIn("当前值 / 阈值：0 / 0.0", w.render(self.msg(value=0, threshold=0.0), "a.example.com"))

    def test_byte_limit_keeps_link(self):
        huge = self.msg(description="很长" * 2000, station="站" * 500, device="设" * 500, rule="规" * 500,
                        value="9" * 500, threshold="8" * 500)
        t = w.render(huge, "a" * 60 + ".example.com")
        self.assertLessEqual(len(t.encode()), w.MAX_BYTES)
        self.assertTrue(t.endswith("/alarms/42"))
        self.assertIn("…", t)
        self.assertNotIn("\ufffd", t)   # 没截出半个字
        self.assertEqual(w._cut("字字字", 7), "字…")   # 7 字节：留 4 字节给正文只装得下 1 个字，加 3 字节的「…」
        w.build_payload("wecom", t)   # 能直接组报文

    def test_reject(self):
        with self.assertRaises(w.WireError):
            w.render(self.msg(), "https://evil.com/")
        with self.assertRaises(w.WireError):
            w.render(self.msg(alarm_id="1"), "a.example.com")
        with self.assertRaises(w.WireError):
            w.render(self.msg(at=dt.datetime(2026, 1, 1)), "a.example.com")
        with self.assertRaises(w.WireError):   # 超出 bigint
            w.render(self.msg(alarm_id=2**63), "a.example.com")
        self.assertLessEqual(len(w.render(self.msg(alarm_id=2**63 - 1, description="长" * 2000), "a" * 60 + ".example.com")
                                 .encode()), w.MAX_BYTES)

    def test_render_test(self):
        self.assertEqual(w.render_test("运维群", self.AT), "刻度云通知测试：运维群，2026-12-11 10:03:04")


class SendTest(unittest.TestCase):
    def run_send(self, kind, handler, **kw):
        seen = []

        def h(req):
            seen.append(req)
            return handler(req)
        url, secret = (WECOM, None) if kind == "wecom" else (DING, SECRET)
        url = kw.pop("url", url)
        o = w.send(kind, url, w.build_payload(kind, "测试"), secret=kw.pop("secret", secret), now_ms=NOW_MS,
                   transport=httpx.MockTransport(h), resolve=PUBLIC, **kw)
        return o, seen

    def test_success(self):
        for kind in w.KINDS:
            o, seen = self.run_send(kind, lambda r: httpx.Response(200, json={"errcode": 0, "errmsg": "ok"}))
            self.assertEqual((o.status, o.errcode, o.http_status), ("sent", 0, 200))
            self.assertEqual(len(seen), 1)
            req = seen[0]
            self.assertEqual(req.method, "POST")
            self.assertEqual(json.loads(req.content)["msgtype"], "text")
            q = urllib.parse.parse_qs(req.url.query.decode())
            if kind == "dingtalk":
                self.assertEqual(q["timestamp"], [str(NOW_MS)])
                self.assertEqual(urllib.parse.quote_plus(q["sign"][0]), w.dingtalk_sign(SECRET, NOW_MS))
            else:
                self.assertEqual(set(q), {"key"})

    def test_rate_limited(self):
        for kind, code in (("wecom", 45009), ("wecom", 45033), ("dingtalk", 410100), ("dingtalk", 130101)):
            o, _ = self.run_send(kind, lambda r, c=code: httpx.Response(200, json={"errcode": c, "errmsg": "too fast"}))
            self.assertEqual((o.status, o.errcode), ("rate_limited", code), kind)
            o, _ = self.run_send(kind, lambda r: httpx.Response(429))
            self.assertEqual(o.status, "rate_limited")
        # 别家的限频码不算限频
        o, _ = self.run_send("dingtalk", lambda r: httpx.Response(200, json={"errcode": 45009}))
        self.assertEqual(o.status, "failed")

    def test_4xx_5xx_and_errcodes(self):
        for kind in w.KINDS:
            o, _ = self.run_send(kind, lambda r: httpx.Response(404))
            self.assertEqual((o.status, o.retryable, o.http_status), ("failed", False, 404))
            o, _ = self.run_send(kind, lambda r: httpx.Response(502))
            self.assertEqual((o.status, o.retryable, o.http_status), ("failed", True, 502))
            o, _ = self.run_send(kind, lambda r: httpx.Response(200, json={"errcode": 93000, "errmsg": "invalid webhook url"}))
            self.assertEqual((o.status, o.retryable, o.errcode), ("failed", False, 93000))
            o, _ = self.run_send(kind, lambda r: httpx.Response(200, json={"errcode": -1, "errmsg": "busy"}))
            self.assertEqual((o.status, o.retryable), ("failed", True))
            o, _ = self.run_send(kind, lambda r: httpx.Response(200, text="<html>"))
            self.assertEqual((o.status, o.retryable), ("failed", True))

    def test_timeout_and_network(self):
        for kind in w.KINDS:
            def t(req):
                raise httpx.ReadTimeout("timed out " + str(req.url), request=req)
            o, _ = self.run_send(kind, t)
            self.assertEqual((o.status, o.retryable), ("failed", True))
            self.assertTrue(o.error.startswith("超时"))
            for leak in ("693a91f6", "a1a1a1a1", SECRET, w.dingtalk_sign(SECRET, NOW_MS)):
                self.assertNotIn(leak, o.error)

            def n(req):
                raise httpx.ConnectError("refused " + str(req.url), request=req)
            o, _ = self.run_send(kind, n)
            self.assertEqual((o.status, o.retryable), ("failed", True))
            self.assertNotIn("693a91f6", o.error)
            self.assertNotIn("a1a1a1a1", o.error)

    def test_redirect_not_followed(self):
        for kind in w.KINDS:
            o, seen = self.run_send(kind, lambda r: httpx.Response(302, headers={"Location": "http://169.254.169.254/"}))
            self.assertEqual((o.status, o.retryable, o.http_status), ("failed", False, 302))
            self.assertEqual(len(seen), 1)

    def test_bare_oserror_redacted(self):
        def h(req):
            raise OSError("boom " + str(req.url))
        o, _ = self.run_send("wecom", h)
        self.assertEqual((o.status, o.retryable), ("failed", True))
        self.assertNotIn("693a91f6", o.error)

    def test_big_body_capped(self):
        o, _ = self.run_send("wecom", lambda r: httpx.Response(200, content=b'{"errcode":0,' + b" " * 100000 + b"}"))
        self.assertEqual((o.status, o.retryable), ("failed", True))   # 超 4 KB 只读前 4 KB，不是完整 JSON
        # 前 4 KB 是合法 JSON、全文不是：只有真的截在 4 KB 才判 sent（评审 M25）
        pulled = []

        def chunks():   # 第一块就超 4 KB；读到上限后不能再往下读（无限的慢返回体不会被读完）
            for i in range(1000):
                pulled.append(i)
                yield b'{"errcode":0}' + b" " * 5000 if i == 0 else b"x" * 5000
        o, _ = self.run_send("wecom", lambda r: httpx.Response(200, content=chunks()))
        self.assertEqual(o.status, "sent")   # 前 4 KB 是合法 JSON、全文不是
        self.assertEqual(len(pulled), 1)

    # ---- 必须修 1（第 1 轮）：远端回显 / 异常里的本次凭据一律打码；令牌和密钥故意用通用正则盖不住的短格式 ----
    SHORT_TOK = "Abcdefgh_ijkl"
    SHORT_URLS = {"wecom": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=" + SHORT_TOK,
                  "dingtalk": "https://oapi.dingtalk.com/robot/send?access_token=" + SHORT_TOK}

    def echoes(self, kind):
        sign = w.dingtalk_sign("SECshort", NOW_MS)
        out = [self.SHORT_TOK, self.SHORT_URLS[kind]]
        if kind == "dingtalk":
            out += ["SECshort", sign, urllib.parse.unquote_plus(sign)]
        return out

    def test_errmsg_echo_redacted(self):
        for kind in w.KINDS:
            for code in (93000, 310000, -1, 45009, 410100):   # 失败和限频两个出口
                for echo in self.echoes(kind):
                    with self.subTest(kind=kind, code=code, echo=echo):
                        o, _ = self.run_send(kind, lambda r, c=code, e=echo: httpx.Response(
                            200, json={"errcode": c, "errmsg": "bad " + e}), url=self.SHORT_URLS[kind], secret="SECshort")
                        self.assertIn(o.status, ("failed", "rate_limited"))
                        self.assertNotIn(echo, o.error)
                        self.assertIn("***", o.error)

    def test_exception_echo_redacted(self):
        for kind in w.KINDS:
            for exc in (httpx.ConnectError, httpx.ReadTimeout):
                def h(req, exc=exc, kind=kind):
                    raise exc("refused " + " ".join(self.echoes(kind)) + " " + str(req.url), request=req)
                o, _ = self.run_send(kind, h, url=self.SHORT_URLS[kind], secret="SECshort")
                self.assertEqual((o.status, o.retryable), ("failed", True))
                for echo in self.echoes(kind):
                    self.assertNotIn(echo, o.error, (kind, exc))

    def test_classify_known_direct(self):
        o = w.classify("wecom", 200, json.dumps({"errcode": 93000, "errmsg": "x " + self.SHORT_TOK}), known=[self.SHORT_TOK])
        self.assertNotIn(self.SHORT_TOK, o.error)
        o = w.classify("wecom", None, exc=httpx.ConnectError("x " + self.SHORT_TOK), known=[self.SHORT_TOK])
        self.assertNotIn(self.SHORT_TOK, o.error)
        o = w.classify("wecom", 200, '{"errcode":93000,"errmsg":"key=abcdefgh123 13800001111"}')   # 通用正则
        self.assertNotIn("abcdefgh123", o.error)
        self.assertNotIn("13800001111", o.error)

    # ---- 建议 ①：连接钉在校验过的 IP 上，Host / SNI 仍是官方域名 ----
    def test_connection_pinned_to_checked_ip(self):
        for kind, host in (("wecom", "qyapi.weixin.qq.com"), ("dingtalk", "oapi.dingtalk.com")):
            for ips, want in ((["203.119.0.10"], "203.119.0.10"), (["2400:da00::1", "203.119.0.11"], "203.119.0.11"),
                              (["2400:da00::1"], "2400:da00::1")):
                seen = []
                url, secret = (WECOM, None) if kind == "wecom" else (DING, SECRET)
                o = w.send(kind, url, w.build_payload(kind, "x"), secret=secret, now_ms=NOW_MS, resolve=lambda h, i=ips: i,
                           transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, json={"errcode": 0})))
                self.assertEqual(o.status, "sent")
                req = seen[0]
                self.assertEqual(req.url.host, want)
                self.assertEqual(req.headers["host"], host)
                self.assertEqual(req.extensions["sni_hostname"], host)

    def test_resolution_checked_once_and_used(self):
        # 解析只做一次：第二次解析变成内网也不会被用到（旧实现由 httpx 再解析，这里钉住不再解析）
        calls = []

        def flip(h):
            calls.append(h)
            return ["203.119.0.10"] if len(calls) == 1 else ["10.0.0.1"]
        seen = []
        o = w.send("wecom", WECOM, w.build_payload("wecom", "x"), now_ms=NOW_MS, resolve=flip,
                   transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, json={"errcode": 0})))
        self.assertEqual((o.status, len(calls), seen[0].url.host), ("sent", 1, "203.119.0.10"))
        o = w.send("wecom", WECOM, {"msgtype": "text"}, now_ms=NOW_MS, resolve=lambda h: ["not-an-ip"],
                   transport=httpx.MockTransport(lambda r: httpx.Response(200)))
        self.assertEqual((o.status, o.retryable, o.error), ("failed", False, "域名解析到非法地址"))

    def test_errcode_infinite(self):
        o = w.classify("wecom", 200, b'{"errcode": 1e999}')
        self.assertEqual((o.status, o.retryable), ("failed", True))

    def test_redact_mobile_forms(self):
        for raw in ("13800001111", "138-0000-1111", "138 0000 1111", "138 00001111", "+8613800001111", "8613800001111", "+86 138-0000-1111",
                    "+86-138 0000 1111", "008613800001111"):
            self.assertEqual(w.redact(f"值班{raw}，张"), "值班138****1111，张", raw)
        self.assertEqual(w.redact("2 138 0000 1111 / 139-0000-2222"), "2 138****1111 / 139****2222")
        for keep in ("1765756800", "1765756800123", "20261215138000011112", "138-0000-1111-2222", "2026-138-0000-1111", "138.0.0.1:1883",
                     "2026-12-15 13:00:01", "6222 0213 8000 0111", "128 0000 1111", "告警 1380000", "9913800001111",
                     "2026-8613800001111", "2026-86-138-0000-1111"):
            self.assertEqual(w.redact(keep), keep)

    def test_system_message_free_text(self):
        """人填的字段：网址整段打码；数字编号不动。"""
        now = dt.datetime(2026, 12, 15, tzinfo=dt.timezone.utc)
        body = w.render_system("t", [("渠道", "一号群 HTTPS://example.com/private?a=b 备用"), ("告警编号", 13800001111)], now)
        self.assertIn("渠道：一号群 *** 备用\n告警编号：13800001111\n", body)
        self.assertEqual(w.redact_free("地址 https://example.com/路径，备用群（http://a.cn/x?k=1）"), "地址 ***，备用群（***）")

    def test_local_failures(self):
        """本机侧失败标 local（不计入渠道连续失败）、可重试；对方连不上算远端；解析到内网或非法地址也是本机侧（DNS 被劫持），但不可重试。"""
        def boom(exc):
            def f(*a):
                raise exc
            return f
        ok = httpx.MockTransport(lambda r: httpx.Response(200, json={"errcode": 0}))
        for kw, want in (({"resolve": boom(OSError("x"))}, ("failed", True, True)), ({"deadline_s": 0}, ("failed", True, True)),
                         ({"resolve": lambda h: ["10.0.0.1"]}, ("failed", False, True)),
                         ({"resolve": lambda h: ["not-an-ip"]}, ("failed", False, True)), ({"resolve": lambda h: []}, ("failed", False, True)),
                         ({"transport": httpx.MockTransport(boom(httpx.ConnectError("refused")))}, ("failed", True, False)),
                         ({"transport": httpx.MockTransport(boom(httpx.ConnectTimeout("t")))}, ("failed", True, False)), ({}, ("sent", False, False))):
            o = w.send("wecom", WECOM, w.build_payload("wecom", "x"), now_ms=NOW_MS, **{"resolve": PUBLIC, "transport": ok, **kw})
            self.assertEqual((o.status, o.retryable, o.local), want, kw)

    # ---- 建议 ②：整次发送总时长上限 ----
    def test_total_deadline(self):
        t = [100.0]

        def slow():   # 每块之间过 3 秒（每次读都没触发 5 秒读超时）
            for _ in range(100):
                t[0] += 3.0
                yield b" "
        o, _ = self.run_send("wecom", lambda r: httpx.Response(200, content=slow()), clock=lambda: t[0])
        self.assertEqual((o.status, o.retryable), ("failed", True))
        self.assertIn("总时长", o.error)
        self.assertLessEqual(t[0] - 100.0, w.SEND_DEADLINE_S + 3.0)
        self.assertLess(w.SEND_DEADLINE_S, 60)

    def test_client_options(self):
        got = {}
        real = httpx.Client

        def spy(**kw):
            got.update(kw)
            return real(**kw)
        with mock.patch.object(httpx, "Client", spy):
            self.run_send("wecom", lambda r: httpx.Response(200, json={"errcode": 0}))
        self.assertEqual((got["timeout"], got["follow_redirects"], got["trust_env"]), (5.0, False, False))

    def test_tls_context_verifies(self):
        import ssl
        ctx = w._ssl_context()
        self.assertTrue(ctx.check_hostname)
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        # 不注入 transport 时，send 用的就是校验证书的上下文
        got = {}

        def spy(left, ctx):
            got["ctx"] = ctx
            return httpx.MockTransport(lambda r: httpx.Response(200, json={"errcode": 0}))
        with mock.patch.object(w, "_pinned_transport", spy):
            o = w.send("wecom", WECOM, w.build_payload("wecom", "x"), now_ms=NOW_MS, resolve=PUBLIC)
        self.assertEqual(o.status, "sent")
        self.assertTrue(got["ctx"].check_hostname)
        self.assertEqual(got["ctx"].verify_mode, ssl.CERT_REQUIRED)

    # ---- 第 2 轮必须修 1：总时长覆盖 DNS、响应头、空正文 ----
    def test_deadline_includes_response_headers_and_empty_body(self):
        for status in (429, 200):
            t = [0.0]

            def handler(req, status=status):
                t[0] = 61.0   # 等响应头期间超过总时长
                return httpx.Response(status, content=b"")
            o, _ = self.run_send("wecom", handler, clock=lambda: t[0])
            self.assertEqual((o.status, o.retryable), ("failed", True))
            self.assertIn("总时长", o.error)

    def test_slow_dns(self):
        import time

        def slow(h):
            time.sleep(1.5)
            return ["203.119.0.10"]
        seen = []
        t0 = time.monotonic()
        o = w.send("wecom", WECOM, w.build_payload("wecom", "x"), now_ms=NOW_MS, resolve=slow, deadline_s=0.3,
                   transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, json={"errcode": 0})))
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertEqual((o.status, o.retryable, seen), ("failed", True, []))
        self.assertIn("总时长", o.error)

    # ---- 第 3 轮必须修 1：解析线程有上限，起不了线程也给可重试结果 ----
    def test_dns_threads_bounded(self):
        import threading
        gate, calls = threading.Event(), []

        def stuck(h):
            calls.append(h)
            gate.wait(10)
            return ["203.119.0.10"]

        def alive():
            return [t for t in threading.enumerate() if t.name == "notify-dns"]
        payload = w.build_payload("wecom", "x")
        self.assertEqual(w._DNS_SLOTS._initial_value, 4)   # 生产上限；下面换一个同样大小、没被别的用例占用的
        with mock.patch.object(w, "_DNS_SLOTS", threading.BoundedSemaphore(4)):
            before = set(alive())
            try:
                for _ in range(10):
                    o = w.send("wecom", WECOM, payload, now_ms=NOW_MS, resolve=stuck, deadline_s=0.05)
                    self.assertEqual((o.status, o.retryable), ("failed", True))
                mine = [t for t in alive() if t not in before]
                self.assertEqual((len(mine), len(calls)), (4, 4))
                self.assertIn("解析繁忙", o.error)
            finally:
                gate.set()
            for t in mine:
                t.join(5)
            o, _ = self.run_send("wecom", lambda r: httpx.Response(200, json={"errcode": 0}))
            self.assertEqual(o.status, "sent")   # 线程结束后名额归还

    def test_dns_thread_cannot_start(self):
        import threading
        with mock.patch.object(w, "_DNS_SLOTS", threading.BoundedSemaphore(4)):
            with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("can't start new thread")):
                for _ in range(6):   # 多于名额数：每次失败都要还名额
                    o, _ = self.run_send("wecom", lambda r: httpx.Response(200, json={"errcode": 0}))
                    self.assertEqual((o.status, o.retryable), ("failed", True))
            o, _ = self.run_send("wecom", lambda r: httpx.Response(200, json={"errcode": 0}))
            self.assertEqual(o.status, "sent")

    # ---- 第 3 轮必须修 2：不把 TLS 会话密钥写进 SSLKEYLOGFILE ----
    def test_no_tls_keylog(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "keys.log")
            with mock.patch.dict(os.environ, {"SSLKEYLOGFILE": path}):
                self.assertIsNone(w._ssl_context().keylog_filename)
            self.assertFalse(os.path.exists(path))
            with mock.patch.dict(os.environ, {"SSLKEYLOGFILE": os.path.join(d, "no", "keys.log")}):
                w._ssl_context()   # 不可写的路径也不影响发送

    def test_ip_redacted(self):
        for ips, echo in ((["203.119.0.10"], "203.119.0.10"), (["2400:da00::1"], "2400:da00::1"),
                          (["2400:da00::1"], "[2400:da00::1]")):
            o = w.send("wecom", WECOM, w.build_payload("wecom", "x"), now_ms=NOW_MS, resolve=lambda h, i=ips: i,
                       transport=httpx.MockTransport(lambda r, e=echo: httpx.Response(
                           200, json={"errcode": 93000, "errmsg": "from " + e})))
            self.assertEqual(o.status, "failed")
            self.assertNotIn(echo, o.error)

    def test_checks_before_sending(self):
        for kind, url, secret in (("dingtalk", DING, None), ("dingtalk", DING, "nosec"),
                                  ("wecom", WECOM.replace("https", "http"), None)):
            seen = []
            o = w.send(kind, url, {"msgtype": "text"}, secret=secret, now_ms=NOW_MS,
                       transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200)), resolve=PUBLIC)
            self.assertEqual((o.status, o.retryable, seen), ("failed", False, []))
        o = w.send("wecom", WECOM, {"bad": object()}, now_ms=NOW_MS, resolve=PUBLIC,
                   transport=httpx.MockTransport(lambda r: httpx.Response(200)))
        self.assertEqual((o.status, o.retryable), ("failed", False))
        seen = []
        o = w.send("wecom", WECOM, {"msgtype": "text"}, now_ms=NOW_MS, resolve=lambda h: ["10.1.2.3"],
                   transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200)))
        self.assertEqual((o.status, seen), ("failed", []))


class LocalTLSTest(unittest.TestCase):
    """本机 TLS 端到端（不外发）：测试 CA + 两张证书现生成；send 经注入的解析器连 127.0.0.1，走真实 httpx / httpcore / ssl。"""

    @classmethod
    def setUpClass(cls):
        import tempfile
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
        cls.tmp = tempfile.TemporaryDirectory()
        d = cls.tmp.name
        now = dt.datetime.now(dt.timezone.utc)

        def name(cn):
            return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])

        def pem_key(k):
            return k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                   serialization.NoEncryption())
        ca_key = ec.generate_private_key(ec.SECP256R1())
        ca = (x509.CertificateBuilder().subject_name(name("n2 test ca")).issuer_name(name("n2 test ca"))
              .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
              .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=1))
              .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
              .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
              .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
              .sign(ca_key, hashes.SHA256()))
        cls.ca_path = os.path.join(d, "ca.pem")
        with open(cls.ca_path, "wb") as f:
            f.write(ca.public_bytes(serialization.Encoding.PEM))
        cls.leaf = {}
        for tag, sans in (("good", ["qyapi.weixin.qq.com", "oapi.dingtalk.com"]), ("bad", ["evil.example.com"])):
            k = ec.generate_private_key(ec.SECP256R1())
            c = (x509.CertificateBuilder().subject_name(name(sans[0])).issuer_name(ca.subject)
                 .public_key(k.public_key()).serial_number(x509.random_serial_number())
                 .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=1))
                 .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in sans]), critical=False)
                 .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                 .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                 .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
                 .sign(ca_key, hashes.SHA256()))
            cp, kp = os.path.join(d, tag + ".pem"), os.path.join(d, tag + ".key")
            with open(cp, "wb") as f:
                f.write(c.public_bytes(serialization.Encoding.PEM))
            with open(kp, "wb") as f:
                f.write(pem_key(k))
            cls.leaf[tag] = (cp, kp)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def serve(self, tag, mode):
        """起一个只接一次连接的 https 服务。mode：ok = 正常回 errcode 0；slow = 每 50 ms 吐一个响应头字节；
        stall = 收完请求一个字节都不回。"""
        import re
        import socket
        import ssl
        import threading
        import time
        info = {}
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(*self.leaf[tag])
        ctx.sni_callback = lambda sock, sni, c: info.__setitem__("sni", sni)
        ls = socket.socket()
        ls.bind(("127.0.0.1", 0))
        ls.listen(1)
        ls.settimeout(5)

        def run():
            try:
                conn, _ = ls.accept()
                with ctx.wrap_socket(conn, server_side=True) as tls:
                    tls.settimeout(5)
                    buf = b""
                    while b"\r\n\r\n" not in buf:
                        buf += tls.recv(4096)
                    head, rest = buf.split(b"\r\n\r\n", 1)
                    n = int(re.search(rb"(?i)content-length: *(\d+)", head).group(1))
                    while len(rest) < n:
                        rest += tls.recv(4096)
                    info["head"] = head.decode()
                    if mode == "ok":
                        body = b'{"errcode":0,"errmsg":"ok"}'
                        tls.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n"
                                    b"Content-Length: %d\r\n\r\n" % len(body) + body)
                    elif mode == "stall":
                        tls.recv(1)   # 等到客户端断开
                    else:
                        for b in b"HTTP/1.1 200 OK\r\nX-Slow: " + b"a" * 400:
                            tls.sendall(bytes([b]))
                            time.sleep(0.05)
            except (OSError, ssl.SSLError, AttributeError):
                pass
            finally:
                ls.close()
        th = threading.Thread(target=run, daemon=True)
        th.start()
        self.addCleanup(th.join, 10)
        return ls.getsockname()[1], info

    def send_local(self, kind, port, **kw):
        url, secret = (WECOM, None) if kind == "wecom" else (DING, SECRET)
        with mock.patch.object(w, "_CONNECT_PORT", port), mock.patch.object(w, "_public_ip", lambda ip: True):
            return w.send(kind, url, w.build_payload(kind, "x"), secret=secret, now_ms=NOW_MS,
                          resolve=lambda h: ["127.0.0.1"], ssl_context=w._ssl_context(cafile=self.ca_path), **kw)

    def test_right_certificate_ok(self):
        for kind, host in (("wecom", "qyapi.weixin.qq.com"), ("dingtalk", "oapi.dingtalk.com")):
            port, info = self.serve("good", "ok")
            o = self.send_local(kind, port)
            self.assertEqual(o.status, "sent", o.error)
            self.assertEqual(info["sni"], host)   # 连的是 IP，SNI 是官方域名
            self.assertIn(f"host: {host}", info["head"].lower())

    def test_wrong_certificate_rejected(self):
        for kind in w.KINDS:
            port, info = self.serve("bad", "ok")
            o = self.send_local(kind, port)
            self.assertEqual((o.status, o.retryable), ("failed", True))
            self.assertIn("CERTIFICATE_VERIFY_FAILED", o.error)
            self.assertNotIn("head", info)   # 握手就断了，请求没发出去

    def test_untrusted_ca_rejected(self):
        # 第 2 遍：环境变量指向测试 CA 也不信（_ssl_context 只认 certifi）
        for env in ({}, {"SSL_CERT_FILE": self.ca_path, "SSL_CERT_DIR": os.path.dirname(self.ca_path)}):
            port, info = self.serve("good", "ok")
            with mock.patch.object(w, "_CONNECT_PORT", port), mock.patch.object(w, "_public_ip", lambda ip: True), \
                    mock.patch.dict(os.environ, env):
                o = w.send("wecom", WECOM, w.build_payload("wecom", "x"), now_ms=NOW_MS, resolve=lambda h: ["127.0.0.1"])
            self.assertEqual(o.status, "failed")
            self.assertIn("CERTIFICATE_VERIFY_FAILED", o.error)
            self.assertNotIn("head", info)

    def test_slow_or_stalled_response_bounded(self):
        import time
        # slow：每次读都远不到 5 秒，靠总时长截住；stall：一次读就卡死，靠「单次超时取剩余时长」截住
        for mode in ("slow", "stall"):
            port, _ = self.serve("good", mode)
            t0 = time.monotonic()
            o = self.send_local("wecom", port, deadline_s=0.8)
            took = time.monotonic() - t0
            self.assertEqual((o.status, o.retryable), ("failed", True), mode)
            self.assertIn("总时长", o.error)
            self.assertLess(took, 1.5, mode)


class RedactTest(unittest.TestCase):
    def test_redact(self):
        s = (f"POST {WECOM} failed; {DING}&timestamp=1&sign=abc%2B== secret {SECRET} "
             f"phone 13800001111 tok {'f' * 40} id {FAKE_KEY.upper()}")
        r = w.redact(s, limit=1000)
        for leak in ("693a91f6", "693A91F6", "a1a1a1a1", "abc%2B", SECRET, SECRET[3:19], "13800001111", "f" * 40):
            self.assertNotIn(leak, r)
        self.assertIn("qyapi.weixin.qq.com", r)
        self.assertIn("138****1111", r)

    def test_known_and_limit(self):
        self.assertEqual(w.redact("x my-plain-secret y", "my-plain-secret"), "x *** y")
        r = w.redact("字" * 1000)
        self.assertEqual(len(r), 300)
        self.assertTrue(r.endswith("…"))


if __name__ == "__main__":
    unittest.main()
