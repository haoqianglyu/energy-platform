"""网关升级器：下载。本机起一个小 HTTP 服务，按脚本出各种状况。"""
import errno
import hashlib
import os
import ssl
import tempfile
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from newco.ota import download as D
from newco.ota.download import Backoff, Retry, fetch
from newco.ota.package import Failed

BODY = os.urandom(300_000)
SHA = hashlib.sha256(BODY).hexdigest()
ART = {"sha256": SHA, "size": len(BODY)}


class Server(ThreadingHTTPServer):
    """plan：每个请求用掉一条 —— ok / norange / cut:N（只给 N 字节就断）/ stall:N（给 N 字节就卡住）/ 状态码 / 429:秒数 / badrange / badend。"""
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.plan, self.body, self.seen, self.go = [], BODY, [], threading.Event()
        self.url = f"http://127.0.0.1:{self.server_port}/a/{SHA}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        s = self.server
        rng = self.headers.get("Range")
        s.seen.append((rng, self.headers.get("Authorization"), self.path))
        do, _, arg = (s.plan.pop(0) if s.plan else "ok").partition(":")
        if do.isdecimal():
            self.send_response(int(do))
            if arg:
                self.send_header("Retry-After" if do == "429" else "Location", arg)
            self.send_header("Content-Length", "0")
            return self.end_headers()
        first = int(rng[6:].split("-")[0]) if rng and do != "norange" else 0
        data = s.body[first:]
        self.send_response(206 if rng and do != "norange" else 200)
        if rng and do != "norange":
            self.send_header("Content-Range", f"bytes {first + (do == 'badrange')}-{len(s.body) - 1 - (do == 'badend')}/{len(s.body)}")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data[:int(arg)] if do in ("cut", "stall") else data)
        if do == "stall":
            s.go.wait(10)
        self.close_connection = True


class DownloadTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.staging = Path(d.name) / "staging"
        self.srv = Server()
        t = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.01})
        t.start()
        self.addCleanup(t.join)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.op = D.opener()

    def get(self, *plan, art=ART, rate=1_000_000, **kw):
        self.srv.plan = list(plan)
        return fetch(self.op, self.srv.url, "tok", art, self.staging, rate, **{"free": lambda p: 1 << 40, **kw})

    def part(self):
        p = self.staging / f"{SHA}.part"
        return p.stat().st_size if p.exists() else None

    def retry(self, *plan, **kw):
        with self.assertRaises(Retry) as cm:
            self.get(*plan, **kw)
        return cm.exception

    def failed(self, reason, *plan, **kw):
        with self.assertRaises(Failed) as cm:
            self.get(*plan, **kw)
        self.assertEqual(cm.exception.reason, reason)

    def test_ok(self):
        seen = []
        p = self.get(progress=seen.append)
        self.assertEqual((p.name, p.read_bytes(), seen[-1], self.part()), (f"{SHA}.pkg", BODY, len(BODY), None))
        self.assertEqual(self.srv.seen, [(None, "Bearer tok", f"/a/{SHA}")])
        self.get()                                         # 已经有了：不再请求
        self.assertEqual(len(self.srv.seen), 1)

    def test_resume(self):
        self.retry("cut:100000")
        self.assertEqual(self.part(), 100000)
        self.retry("cut:50000")
        self.assertEqual(self.get().read_bytes(), BODY)
        self.assertEqual([s[0] for s in self.srv.seen], [None, "bytes=100000-", "bytes=150000-"])

    def test_stalled_connection_keeps_what_arrived(self):
        """信号差，每次连上只来一点就卡住：来了多少留多少，下次接着。"""
        self.addCleanup(self.srv.go.set)
        with mock.patch.object(D, "TIMEOUT_S", 0.3):
            self.retry("stall:20000")
            self.assertEqual(self.part(), 20000)
            self.retry("stall:5000")
        self.assertEqual(self.part(), 25000)

    def test_damaged_package_downloaded_again(self):
        p = self.get()
        p.write_bytes(BODY[:-1] + b"?")
        self.assertEqual(self.get().read_bytes(), BODY)
        self.assertEqual(len(self.srv.seen), 2)

    def test_disk_errors(self):
        for no, reason in ((errno.ENOSPC, "disk_full"), (errno.EIO, "io_error")):
            with mock.patch.object(D.os, "fsync", side_effect=OSError(no, "x")):
                self.failed(reason)

    def test_server_without_range(self):
        self.retry("cut:100000")
        self.assertEqual(self.get("norange").read_bytes(), BODY)

    def test_wrong_range_starts_over(self):
        for wrong in ("badrange", "badend"):                # 起点、终点哪头对不上都不拼
            self.retry("cut:100000")
            self.retry(wrong)
            self.assertIsNone(self.part(), wrong)
        self.assertEqual(self.get().read_bytes(), BODY)

    def test_complete_part_only_needs_check(self):
        self.staging.mkdir()
        (self.staging / f"{SHA}.part").write_bytes(BODY)    # 断在「下完、还没改名」
        self.get()
        self.assertEqual(self.srv.seen, [])

    def test_bad_content_and_size(self):
        self.srv.body = BODY[:-1] + bytes([BODY[-1] ^ 1])
        self.failed("bad_package")
        self.assertIsNone(self.part())
        self.srv.body = BODY[:-10]                          # 短了：当作没下完，不会当成功
        self.retry()
        self.staging.joinpath(f"{SHA}.part").write_bytes(BODY + b"more")
        self.srv.body = BODY + b"more"                      # 长了：只取该有的，内容对就行
        self.assertEqual(self.get().read_bytes(), BODY)

    def test_http_errors(self):
        e = self.retry("429:7")
        self.assertEqual((e.after, e.denied), (7, False))
        self.assertEqual(self.retry("429:99999").after, 600)
        self.assertEqual(self.retry("503").after, None)
        self.assertTrue(self.retry("404").denied)
        self.srv.shutdown()
        self.srv.server_close()
        self.retry()

    def test_redirect_not_followed(self):
        self.retry(f"302:http://127.0.0.1:{self.srv.server_port}/evil")
        self.assertEqual(len(self.srv.seen), 1)

    def test_certificate_problem_flagged(self):
        op = mock.Mock()
        op.open.side_effect = urllib.error.URLError(ssl.SSLCertVerificationError("not yet valid"))
        with self.assertRaises(Retry) as cm:
            D.request(op, "https://x/", "t", 0)
        self.assertTrue(cm.exception.clock)

    def test_disk_low(self):
        self.failed("disk_low", free=lambda p: D.MIN_FREE - 1)

    def test_stop(self):
        self.assertEqual(self.retry(stop=lambda: True).after, 0)
        self.assertGreater(self.part(), 0)

    def test_rate_limit(self):
        t = [0.0]
        self.get(rate=800, clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s))     # 100 KB/s
        self.assertAlmostEqual(t[0], len(BODY) / 100_000, delta=0.2 * len(BODY) / 100_000)

    def test_backoff(self):
        b = Backoff()
        self.assertEqual([b.next(Retry("x")) for _ in range(6)], [30, 60, 120, 300, 600, 600])
        self.assertEqual(b.next(Retry("x", after=7)), 7)
        b.progressed()
        self.assertEqual(b.next(Retry("x")), 30)
        for _ in range(D.MAX_DENIED - 1):
            b.next(Retry("x", denied=True))
        with self.assertRaises(Failed):
            b.next(Retry("x", denied=True))


if __name__ == "__main__":
    unittest.main()
