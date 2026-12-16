"""网关升级器：探测平台、确认之前的自检、命令行。"""
import contextlib
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from email.message import Message
from pathlib import Path
from unittest import mock

from newco import configd
from newco.ota import __main__ as cli
from newco.ota import package, probe, selftest, state
from newco.ota.download import Retry
from newco.ota.slots import Slots
from ota_fixtures import info, make_pkg, tree, with_list

KEY = configd.Signer.generate()
ROOT = Path(__file__).resolve().parent.parent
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
        why = selftest.check_self(self.slots, self.task, "https://x", mock.Mock(open=self.open))
        self.assertEqual([p.name for p in self.lay.staging.iterdir()], [p.name for p in (self.pkg,) if p.exists()])     # 试解的清掉了
        return why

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

    def test_download(self):
        ok = self.reply
        self.reply = lambda a, b: (200, self.body, "")
        self.assertIn("断点续传", self.check())
        self.reply = lambda a, b: (206, b"?" * (b - a + 1), ok(a, b)[2])
        self.assertIn("不一致", self.check())
        with mock.patch.object(selftest.dl, "request", side_effect=Retry("断网")):
            self.assertIsNone(self.check())
        with mock.patch.object(selftest.dl, "request", side_effect=Retry("HTTP 404", denied=True)):
            self.assertIn("令牌", self.check())


class CliTest(unittest.TestCase):
    def test_selftest_and_usage(self):
        for args, rc in ((["selftest"], 0), ([], 2), (["x"], 2)):
            r = subprocess.run([sys.executable, "-m", "newco.ota", *args], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(r.returncode, rc, r.stderr)

    def test_updater_does_not_import_collector(self):
        """采集程序的依赖坏了，升级器也要能把它退回去。"""
        code = ("import sys\nimport newco.ota.__main__, newco.ota.updater, newco.ota.selftest, newco.ota.probe\n"
                "print([m for m in sys.modules if m.startswith('newco.') and not m.startswith('newco.ota') or m.split('.')[0] in ('paho', 'yaml', 'pymodbus', 'numpy')])")
        self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True).stdout.strip(), "[]")

    def test_run(self):
        """没装过任何东西的目录：跑一次就退出，写出状态；同时只许一个。"""
        with tempfile.TemporaryDirectory() as d:
            lay = state.Layout(Path(d) / "opt", Path(d) / "var")
            lay.slots.mkdir(parents=True)
            lay.var.mkdir()
            with (mock.patch.object(state, "Layout", lambda: lay), mock.patch.multiple(cli, CONFIG=f"{d}/none", INITIAL_KEYS=f"{d}/none", RUN_DIR=d),
                  self.assertLogs("ota"), contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO())):
                self.assertEqual(cli.main(["run"]), 0)
                self.assertEqual(cli.main(["status"]), 0)
                self.assertEqual(json.loads(out.getvalue())["phase"], "idle")
                with open(lay.var / "updater.lock", "a") as f:
                    cli.fcntl.flock(f, cli.fcntl.LOCK_EX)
                    self.assertEqual(cli.main(["run"]), 1)


if __name__ == "__main__":
    unittest.main()
