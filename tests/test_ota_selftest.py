"""网关升级器：探测平台、确认之前的自检。"""
import io
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from email.message import Message
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from newco import configd
from newco.ota import env, package, probe, selftest, state
from newco.ota.download import Retry
from newco.ota.slots import Slots
from ota_fixtures import info, make_pkg, tree, with_list

KEY = configd.Signer.generate()
MOSQUITTO = shutil.which("mosquitto", path=os.environ.get("PATH", "") + ":/usr/sbin:/opt/homebrew/sbin")


class ProbeTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)
        (self.d / "pw").write_text("secret\n")

    def cfg(self, port, **kw):
        return {"host": "127.0.0.1", "port": port, "tls": False, "username": "gw", "password_file": str(self.d / "pw"), **kw}

    def broker(self, reply):
        """收一个 CONNECT，回 reply；返回 (端口, 收到的)。"""
        srv, got = socket.create_server(("127.0.0.1", 0)), []

        def serve():
            c, _ = srv.accept()
            with c:
                got.append(c.recv(4096))
                c.sendall(reply)
                got.append(c.recv(4096))
        t = threading.Thread(target=serve)
        t.start()
        self.addCleanup(srv.close)
        self.addCleanup(t.join, 5)
        return srv.getsockname()[1], got, t

    def test_replies(self):
        for reply, ok in ((b"\x20\x02\x00\x00", True), (b"\x20\x02\x00\x05", False), (b"\x20", False), (b"HTTP", False), (b"", False)):
            port, got, t = self.broker(reply)
            self.assertIs(probe.reachable(self.cfg(port), "gw-x", timeout=0.5), ok, reply)
            t.join(5)
            self.assertEqual(got[1], b"\xe0\x00" if ok else b"")
            self.assertIn(b"gw-x-otaprobe", got[0])

    def test_not_reachable(self):
        with socket.create_server(("127.0.0.1", 0)) as s:
            port = s.getsockname()[1]
            self.assertFalse(probe.reachable(self.cfg(port), "g", timeout=0.2))             # 连上了但不说话
            self.assertFalse(probe.reachable(self.cfg(port, tls=True), "g", timeout=0.2))
        self.assertFalse(probe.reachable(self.cfg(port), "g"))
        self.assertFalse(probe.reachable(self.cfg(port, password_file="/none"), "g"))
        self.assertFalse(probe.reachable({}, "g"))

    def test_long_packet(self):
        p = probe.connect_packet("c" * 100, "u", "p" * 100)
        self.assertEqual((p[0], p[1] & 127 | p[2] << 7), (0x10, len(p) - 3))

    @unittest.skipUnless(MOSQUITTO and shutil.which("mosquitto_passwd"), "没有 mosquitto")
    def test_real_broker(self):
        with socket.create_server(("127.0.0.1", 0)) as s:
            port = s.getsockname()[1]
        subprocess.run(["mosquitto_passwd", "-b", "-c", str(self.d / "users"), "gw", "secret"], check=True, capture_output=True)
        (self.d / "m.conf").write_text(f"listener {port} 127.0.0.1\nallow_anonymous false\npassword_file {self.d}/users\n")
        p = subprocess.Popen([MOSQUITTO, "-c", str(self.d / "m.conf")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(p.wait, 10)
        self.addCleanup(p.terminate)
        for _ in range(50):
            if probe.reachable(self.cfg(port), "gw"):
                break
            threading.Event().wait(0.1)
        else:
            self.fail("连不上")
        self.assertFalse(probe.reachable(self.cfg(port, username="nobody"), "gw"))


class EnvTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)
        self.enterContext(self.assertLogs("ota"))
        env.log.info("-")

    def test_load_conf(self):
        p, pub = self.d / "c.yaml", self.d / "pub"
        b64 = "C6rpc0TyqNrckqwkW/aA7d6cIK8/PjIjgZxFiMimoXU="
        pub.write_text(b64 + "\n")
        text = f"gateway_id: g\nmqtt: {{host: h.example}}\ncloud: {{public_key_file: {pub}}}\n"
        p.write_text(text)
        self.assertEqual(env.load_conf(str(p)), env.Conf(False, "g", "https://h.example", b64, "", {"host": "h.example"}))
        p.write_text(text + "ota: {enabled: true, base_url: 'https://o.example/'}\n")
        self.assertEqual(env.load_conf(str(p)), env.Conf(True, "g", "https://o.example", b64, "", {"host": "h.example"}))
        pub.write_text(f"kid=b34cb5054cf55121 public={b64}\n")         # 开通包和 configd pubkey 的写法
        self.assertEqual(env.load_conf(str(p)).platform_pub, b64)
        pub.unlink()                                                    # 没有公钥：开着，但指令验不过
        self.assertEqual(env.load_conf(str(p)), env.Conf(True, "g", "https://o.example", "", "", {"host": "h.example"}))
        pub.write_text("abc\n")                                        # 写坏了：按没开处理，不是每条指令都崩
        self.assertFalse(env.load_conf(str(p)).enabled)
        for bad in (text + "ota: {enabled: 'yes'}", text + "ota: {enabled: true, base_url: 'http://o'}", "gateway_id: [", "{}", "ota: {enabled: true}"):
            p.write_text(bad)
            self.assertFalse(env.load_conf(str(p)).enabled, bad)
        self.assertFalse(env.load_conf(str(self.d / "none")).enabled)

    def test_slot_selftest(self):
        slot = self.d / "s"
        (slot / "bin").mkdir(parents=True)
        conf = str(self.d / "c.yaml")
        Path(conf).touch()
        (slot / "bin/gateway").write_text(f"import sys\nassert sys.argv[1:] == ['--selftest', {conf!r}]\n")
        (slot / "bin/ota").write_text("import sys\nassert sys.argv[1:] == ['selftest']\n")
        run = env.slot_selftest(conf, None)
        self.assertEqual(run(slot), "")
        (slot / "bin/gateway").write_text("raise SystemExit('不该跑')\n")              # 现场手工装：只查升级器
        self.assertEqual(env.slot_selftest(None, None)(slot), "")
        (slot / "bin/gateway").write_text("")
        (slot / "bin/ota").write_text("raise SystemExit('缺依赖')\n")
        self.assertEqual(run(slot), "ota 自检不过：缺依赖")
        (slot / "bin/gateway").write_text("import time\ntime.sleep(30)\n")
        with mock.patch.object(env, "SELFTEST_S", 0.3):
            self.assertIn("没跑完", run(slot))


class CheckSelfTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name)
        self.lay = lay = state.Layout(root / "opt", root / "var")
        lay.staging.mkdir(parents=True)
        files = with_list(tree("0.4.1"))
        for k, v in files.items():
            p = lay.slot("b") / k
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(v)
        os.symlink("slots/b", lay.current)
        (root / "keys").write_text(json.dumps({"seq": 1, "release": [KEY.public_b64]}))
        self.slots = Slots(lay, root / "keys")
        tmp = make_pkg(lay.staging / "x", files)
        sha = package._sha256(tmp)
        self.pkg = tmp.rename(lay.staging / f"{sha}.pkg")
        self.body = self.pkg.read_bytes()
        art = {"arch": "aarch64", "python": "3.13", "glibc": "2.34", "file": "newco-gateway-0.4.1-aarch64-py313.tar.gz", "size": len(self.body),
               "sha256": sha, "tar_sha256": "e" * 64}
        rel = {"type": "ota.release.v1", "created_at": "", "rollback_floor": "0.4.0", "min_from": "0.4.0", "keys": {"seq": 1, "release": [KEY.public_b64]},
               "artifacts": [art], **{k: v for k, v in info("0.4.1").items() if k not in ("arch", "python")}}
        text = configd.canonical(rel)
        self.task = {"sha256": sha, "art": art, "path": "/p/", "token": "t", "release": configd.canonical(
            {"kid": KEY.kid, "payload": text, "sig": KEY.sign(text.encode())})}
        self.reply = lambda first, last: (206, self.body[first:last + 1], f"bytes {first}-{last}/{len(self.body)}")

    def open(self, req, timeout=None):
        self.assertEqual(req.full_url, f"https://x/p/{self.task['sha256']}")
        first, last = map(int, req.get_header("Range")[6:].split("-"))
        r, h = io.BytesIO(), Message()
        r.status, data, h["Content-Range"] = self.reply(first, last)
        r.write(data)
        r.seek(0)
        r.headers = h
        return r

    def check(self):
        try:
            return selftest.check_self(self.slots, self.task, "https://x", mock.Mock(open=self.open))
        finally:
            self.assertEqual([p.name for p in self.lay.staging.iterdir()], [p.name for p in (self.pkg,) if p.exists()])     # 试解的清掉了

    def test_ok(self):
        self.assertEqual(self.check(), "")

    def test_package_and_release(self):
        self.task["release"] = self.task["release"].replace("0.4.1", "0.4.2")
        self.assertIn("Rejected", self.check())
        self.setUp()
        self.pkg.write_bytes(self.body + b"x")
        self.assertIn("哈希", self.check())
        self.pkg.unlink()
        self.assertIn("FileNotFoundError", self.check())
        self.setUp()
        (self.lay.slot("b") / "META/files.sha256").write_text("")
        self.assertIn("不是同一份", self.check())
        self.setUp()
        with mock.patch.object(selftest, "unpack", side_effect=package.Failed("bad_package", "解不开")):
            self.assertIn("解不开", self.check())
        with mock.patch.object(selftest.dl, "free_bytes", return_value=0):
            self.assertIn("磁盘", self.check())

    def test_lost_state(self):
        """状态文件丢过，任务里只剩磁盘上认得出来的几样：清单用槽位里的，没有令牌就不试下载。"""
        rel = self.task["release"]
        self.task = {"sha256": self.task["sha256"]}
        self.assertIn("Rejected", self.check())
        (self.lay.slot("b") / "META/release.json").write_text(rel)
        self.assertEqual(self.check(), "")

    def test_download(self):
        ok = self.reply
        self.reply = lambda a, b: (200, self.body, "")
        self.assertIn("断点续传", self.check())
        self.reply = lambda a, b: (206, b"?" * (b - a + 1), ok(a, b)[2])
        self.assertIn("不一致", self.check())
        for short in (0, 300):                                        # 断在半路：平台的事，等会儿再来
            self.reply = lambda a, b, n=short: (206, self.body[a:a + n], ok(a, b)[2])
            with self.assertRaises(Retry):
                self.check()
        for e in (Retry("断网"), Retry("HTTP 404", denied=True)):
            with mock.patch.object(selftest.dl, "request", side_effect=e), self.assertRaises(Retry) as cm:
                self.check()
            self.assertIs(cm.exception, e)
        self.assertIn("地址", selftest.check_self(self.slots, self.task, "", None))

    def test_static(self):
        self.assertEqual(selftest.static(), "")
        with mock.patch.object(Ed25519PrivateKey, "generate", return_value=mock.Mock()):        # 什么签名都说对
            self.assertIn("也通过了", selftest.static())


if __name__ == "__main__":
    unittest.main()
