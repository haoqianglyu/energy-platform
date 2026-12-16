"""网关升级器：解包、逐个文件核对、写完成标记；状态文件的读写。"""
import errno
import json
import os
import subprocess
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from newco.ota import package, state
from newco.ota.package import Failed, build_slot
from ota_fixtures import info, make_pkg, tree, with_list

REL = {k: v for k, v in info("0.4.1").items() if k not in ("arch", "python")}


class PackageTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = Path(d.name)
        self.dest = self.tmp / "b.new"
        self.n = 0

    def build(self, pkg):
        build_slot(pkg, self.dest, {"arch": "aarch64", "python": "3.13", "sha256": "a" * 64}, REL, "信封", sync=lambda: None)

    def bad(self, files=None, extra=(), pkg=None):
        pkg = pkg or make_pkg(self.tmp / "bad.pkg", with_list(tree("0.4.1")) if files is None else files, extra)
        self.n += 1
        self.dest = self.tmp / f"b{self.n}"
        with self.assertRaises(Failed) as cm:
            self.build(pkg)
        self.assertEqual(cm.exception.reason, "bad_package", cm.exception)
        self.assertFalse((self.dest / ".complete").exists())

    def test_bad_members(self):
        def m(name, type_=tarfile.REGTYPE, link=""):
            t = tarfile.TarInfo(name)
            t.type, t.linkname = type_, link
            return t
        for x in (m("/etc/x"), m("../x"), m("app/../../x"), m("app\\x"), m("."), m("app/l", tarfile.SYMTYPE, "/etc/passwd"), m("app/l", tarfile.SYMTYPE, "newco"),
                  m("app/h", tarfile.LNKTYPE, "bin/ota"), m("app/d", tarfile.CHRTYPE), m("app/f", tarfile.FIFOTYPE), m("bin/ota"), m("bin/ota/x"),
                  m("app/extra.py")):
            with self.subTest(x.name, type=x.type):
                self.bad(extra=[x])

    def test_our_marks_not_from_package(self):
        """包里自带完成标记：没核对完就会被当成装好了。"""
        for f in (".complete", "./.complete", ".complete.tmp", "META/release.json", ".complete/x"):
            with self.subTest(f):
                self.bad({f: b"x", **with_list(tree("0.4.1"))})
                self.bad(with_list({f: b"x", **tree("0.4.1")}))
        d = tarfile.TarInfo(".complete")
        d.type = tarfile.DIRTYPE
        self.bad(extra=[d])

    def test_broken_package_is_failed(self):
        """包坏在哪个字节都要算 bad_package：漏出别的异常，升级器会反复重装。"""
        good = with_list({**tree("0.4.1"), "deps/big.py": b"".join(b"x%d = %d\n" % (i, i * i) for i in range(3000))})
        raw = make_pkg(self.tmp / "ok.pkg", good).read_bytes()
        with mock.patch.object(package, "compile_pyc"):
            for i in range(0, len(raw), 7):
                (self.tmp / "x.pkg").write_bytes(raw[:i] + bytes([raw[i] ^ 0x55]) + raw[i + 1:])
                self.dest = self.tmp / f"x{i}"
                try:
                    self.build(self.tmp / "x.pkg")
                except Failed as e:
                    self.assertEqual(e.reason, "bad_package")
        self.bad({**good, "META/files.sha256": b"\xff\xfe"})
        self.bad(extra=[tarfile.TarInfo("app/" + "a" * 300)])

    def test_sparse_refused(self):
        t = tarfile.TarInfo("app/s")
        t.type = tarfile.GNUTYPE_SPARSE
        self.bad(extra=[t])

    def test_machine_errors_are_not_bad_package(self):
        with mock.patch.object(package, "check_package", side_effect=OSError(errno.ENOSPC, "满了")), self.assertRaises(OSError):
            self.build(make_pkg(self.tmp / "ok.pkg", with_list(tree("0.4.1"))))

    def test_compile_trouble_is_ignored(self):
        for e in (subprocess.TimeoutExpired("x", 300), OSError(errno.ENOMEM, "x")):
            with mock.patch.object(subprocess, "run", side_effect=e), self.assertLogs("ota", "WARNING"):
                package.compile_pyc(self.tmp)

    def test_limits(self):
        with mock.patch.object(package, "MAX_FILES", 3):
            self.bad()
        with mock.patch.object(package, "MAX_BYTES", 4000):
            self.bad()

    def test_content(self):
        good = with_list(tree("0.4.1"))
        self.bad({**good, "deps/x.py": b"x = 2\n"})                     # 内容被改
        self.bad({k: v for k, v in good.items() if k != "deps/x.py"})   # 少一个
        self.bad({k: v for k, v in good.items() if k != "META/files.sha256"})
        self.bad(with_list({k: v for k, v in tree("0.4.1").items() if k != "bin/ota"}))
        self.bad(with_list(tree("0.4.2")))                              # 自述的版本和清单不同
        (self.tmp / "junk").write_bytes(b"not gzip")
        self.bad(pkg=self.tmp / "junk")
        (self.tmp / "cut").write_bytes(make_pkg(self.tmp / "ok.pkg", good).read_bytes()[:-40])
        self.bad(pkg=self.tmp / "cut")

    def test_good(self):
        self.build(make_pkg(self.tmp / "ok.pkg", with_list(tree("0.4.1"))))
        b = self.dest
        self.assertEqual([(b / f).stat().st_mode & 0o777 for f in ("bin/gateway", "app/newco/gateway.py", "app")], [0o755, 0o644, 0o755])
        self.assertEqual(((b / ".complete").read_text(), (b / "META/release.json").read_text()), ("a" * 64 + "\n", "信封"))
        self.assertTrue(list(b.rglob("gateway.*.pyc")))
        self.assertEqual(package.package_info(b)["version"], "0.4.1")
        self.assertEqual(package.package_info(b / "none"), {})


class StateTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.lay = state.Layout(Path(d.name) / "opt", d.name)

    def test_round_trip_and_unreadable(self):
        p = self.lay.state
        self.assertIsNone(state.load_state(p))
        st = {**state.new_state(), "phase": "trial", "watermark": 7, "task": {"seq": 7, "reason": "中文"}}
        state.save_state(p, st)
        self.assertEqual(state.load_state(p), st)
        for bad in (b"", b"{", b"\xff", b"[]", *(json.dumps({**st, **x}).encode() for x in ({"format": 2}, {"phase": "x"}, {"watermark": "7"}, {"fails": []}, {"task": None}, {"last": "x"}, {"phase": "idle", "task": []}))):
            p.write_bytes(bad)
            self.assertIsNone(state.load_state(p), bad)

    def test_layout(self):
        lay = self.lay
        self.assertEqual((lay.cur(), lay.complete("a"), lay.complete("")), ("", False, False))
        (lay.slot("a") / "bin").mkdir(parents=True)
        (lay.slot("a") / "bin/gateway").touch()
        self.assertFalse(lay.complete("a"))
        (lay.slot("a") / ".complete").touch()
        self.assertTrue(lay.complete("a"))
        for to, want in (("slots/a", "a"), ("slots/c", ""), ("/etc", "")):
            os.symlink(to, lay.current)
            self.assertEqual(lay.cur(), want)
            os.unlink(lay.current)

    def test_lock_excludes(self):
        order = []
        with self.lay.lock():
            def other():
                with self.lay.lock():
                    order.append("other")
            t = threading.Thread(target=other)
            t.start()
            t.join(0.2)
            order.append("me")
        t.join(5)
        self.assertEqual(order, ["me", "other"])


if __name__ == "__main__":
    unittest.main()
