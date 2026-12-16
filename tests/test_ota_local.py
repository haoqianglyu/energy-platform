"""现场手工装包：install.sh 调的那几个命令。"""
import contextlib
import fcntl
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from newco import configd
from newco.ota import __main__ as cli
from newco.ota import env, local, package, state
from newco.ota.slots import Slots
from newco.ota.state import Layout, read_text
from ota_fixtures import info, make_pkg, tree, with_list

KEY, OTHER = configd.Signer.generate(), configd.Signer.generate()


def seal(payload, signer=KEY):
    text = configd.canonical(payload)
    return configd.canonical({"kid": signer.kid, "payload": text, "sig": signer.sign(text.encode())})


class LocalTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = Path(d.name)
        self.lay = lay = Layout(self.tmp / "opt", self.tmp / "var")
        lay.slots.mkdir(parents=True)
        lay.var.mkdir()
        (lay.var / "base").write_text("1\n")
        self.keys = self.tmp / "ota-keys.json"
        self.keys.write_text(json.dumps({"seq": 1, "release": [KEY.public_b64]}))
        self.selftests, self.why = [], ""

        def selftest(slot):
            self.selftests.append(slot.name)
            return self.why
        for p in (mock.patch.object(package, "compile_pyc"), mock.patch.object(local.platform, "machine", lambda: "aarch64"),
                  mock.patch.object(local.platform, "libc_ver", lambda: ("glibc", "2.41")), mock.patch.object(local.sys, "version_info", (3, 13, 5)),
                  mock.patch.object(state, "Layout", lambda: lay), mock.patch.object(cli, "INITIAL_KEYS", str(self.keys)),
                  mock.patch.object(env, "slot_selftest", lambda conf: selftest)):
            p.start()
            self.addCleanup(p.stop)

    def pkg(self, version, **kw):
        files = {**tree(version), "META/package.json": json.dumps({**info(version), "glibc": "2.34", **kw}).encode()}
        return make_pkg(self.tmp / f"{version}.tar.gz", with_list(files))

    def manifest(self, pkg, version, signer=KEY, **kw):
        art = {"arch": "aarch64", "python": "3.13", "glibc": "2.34", "file": f"newco-gateway-{version}-aarch64-py313.tar.gz", "size": pkg.stat().st_size,
               "sha256": package._sha256(pkg), "tar_sha256": "e" * 64}
        rel = {"type": "ota.release.v1", "created_at": "", "rollback_floor": "0.4.0", "min_from": "0.4.0", "keys": {"seq": 1, "release": [KEY.public_b64]},
               "artifacts": [art], **{k: v for k, v in info(version).items() if k not in ("arch", "python")}, **kw}
        f = self.tmp / f"{version}.json"
        f.write_text(seal(rel, signer))
        return f

    def ota(self, *args, rc=0):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main([str(a) for a in args]), rc, err.getvalue())
        return out.getvalue().strip() if rc == 0 else err.getvalue()

    def install(self, version, **kw):
        """一次完整的手工安装，返回装到的槽位。"""
        p = self.pkg(version, **kw)
        slot, v = self.ota("install", "--package", p, "--manifest", self.manifest(p, version)).split()
        self.assertEqual(v, version)
        self.ota("switch", slot)
        return slot

    def test_fresh_then_upgrade(self):
        p = self.pkg("0.4.0")
        m = self.manifest(p, "0.4.0")
        self.assertEqual(self.ota("install", "--package", p, "--manifest", m), "a 0.4.0")
        self.assertEqual(self.lay.cur(), "")                                        # 装和切换分开
        self.ota("switch", "a")
        self.assertEqual((self.lay.cur(), read_text(self.lay.good), self.lay.fallback_ok.exists()), ("a", "a", False))
        self.assertEqual(json.loads(self.lay.trust.read_text())["floor"], "0.4.0")
        self.assertEqual(self.ota("install", "--package", p, "--manifest", m), "a 0.4.0")      # 同一个包：什么都不做
        self.assertEqual(self.selftests, ["a"])
        self.lay.crashes.write_text("xxx")
        self.assertEqual(self.install("0.4.1"), "b")
        self.assertEqual([read_text(x) for x in (self.lay.good, self.lay.fallback_ok, self.lay.crashes)], ["b", "a", ""])
        self.assertEqual(self.install("0.4.2"), "a")
        self.assertEqual([read_text(x) for x in (self.lay.good, self.lay.fallback_ok)], ["a", "b"])
        self.ota("switch", "a")                                                     # 断在半路再来一遍，结果一样
        self.assertEqual([self.lay.cur(), *(read_text(x) for x in (self.lay.good, self.lay.fallback_ok))], ["a", "a", "b"])
        out = self.ota("status")
        for s in ("当前槽位 a", "槽位 a：0.4.2", "槽位 b：0.4.1", "最低允许版本 0.4.0", KEY.kid, "升级器还没跑过"):
            self.assertIn(s, out)
        self.assertNotIn("开发包", out)

    def test_dev_package(self):
        self.assertEqual(self.ota("install", "--package", self.pkg("0.4.0")), "a 0.4.0")
        self.ota("switch", "a")
        self.assertFalse(self.lay.trust.exists())
        self.assertIn("开发包", self.ota("status"))

    def test_refuses(self):
        self.install("0.4.1")
        p = self.pkg("0.4.2")
        for want, args in (("bad_release_signature", (p, self.manifest(p, "0.4.2", OTHER))),
                           ("bad_package", (p, self.manifest(self.pkg("0.4.3"), "0.4.3")))):
            self.assertIn(want, self.ota("install", "--package", args[0], "--manifest", args[1], rc=1))
        for want, kw in (("no_artifact", {"arch": "x86_64"}), ("no_artifact", {"python": "3.12"}), ("no_artifact", {"glibc": "2.42"}),
                         ("base_layout", {"base_layout": 2})):
            self.assertIn(want, self.ota("install", "--package", self.pkg("0.4.4", **kw), rc=1))
        (self.tmp / "junk").write_bytes(b"junk")
        self.assertIn("bad_package", self.ota("install", "--package", self.tmp / "junk", rc=1))
        self.why = "不认现在的配置"
        self.assertIn("不认现在的配置", self.ota("install", "--package", self.pkg("0.4.5"), rc=1))
        self.lay.fallback_ok.write_text("b\n")
        self.assertIn("slot_incomplete", self.ota("switch", "b", rc=1))
        self.assertTrue(self.lay.fallback_ok.exists())                                # 没切成，什么标记都没动
        self.assertEqual((self.lay.cur(), self.lay.complete("a")), ("a", True))       # 一直没动过在用的
        with open(self.lay.var / "updater.lock", "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            self.assertIn("升级器正在跑", self.ota("switch", "a", rc=1))

    def test_floor_and_reset(self):
        self.install("0.4.1")
        s = Slots(self.lay, self.keys)
        s.save(watermark=2**31 - 1, seen={"5": "x"})
        low = self.pkg("0.3.9")
        m = self.manifest(low, "0.3.9", rollback_floor="0.3.0", min_from="0.3.0")
        self.assertIn("reset-ota-trust", self.ota("install", "--package", low, "--manifest", m, rc=1))
        self.ota("reset-trust")
        st = state.load_state(self.lay.state)
        self.assertEqual((self.lay.trust.exists(), st["watermark"], st["seen"]), (False, 0, {}))
        self.assertEqual(self.ota("install", "--package", low, "--manifest", m), "b 0.3.9")

    def test_abandon(self):
        self.install("0.4.0")
        self.assertEqual(self.ota("in-flight"), "")
        lay = self.lay
        lay.busy.touch()
        lay.trial.mkdir()
        (lay.trial / "job").write_text("9\n")
        lay.emergency.write_text("b\n原因\n")
        Slots(lay, self.keys).save(phase="trial", task={"seq": 9, "rollout": 3}, watermark=8)
        self.assertEqual(self.ota("in-flight"), "busy trial emergency")
        self.assertIn("busy", self.ota("install", "--package", self.pkg("0.4.1"), rc=1))
        self.ota("abandon")
        st = state.load_state(lay.state)
        self.assertEqual((self.ota("in-flight"), st["phase"], st["watermark"], st["last"]["reason"]), ("", "idle", 9, "manual_install"))
        self.ota("install", "--package", self.pkg("0.4.1"))

    def test_abandon_trial_goes_back(self):
        """试运行到一半作废：当前换回上一个好版本，接着装的包不行也还有它。"""
        self.install("0.4.0")
        self.ota("install", "--package", self.pkg("0.4.1"))
        s = Slots(self.lay, self.keys)
        s.save(phase="baseline", task={"seq": 9, "rollout": 3, "slot_from": "a", "slot_to": "b", "sha256": read_text(self.lay.slot("b") / ".complete")})
        self.assertTrue(s.switch())
        self.assertEqual((self.lay.cur(), self.ota("abandon"), self.lay.cur(), self.ota("in-flight")), ("b", "a", "a", ""))
        self.why = "不行"
        self.ota("install", "--package", self.pkg("0.4.2"), rc=1)
        self.assertEqual((self.lay.cur(), self.lay.complete("a"), self.ota("abandon")), ("a", True, ""))

    def test_manifest_after_dev_install(self):
        p = self.pkg("0.4.0")
        self.ota("install", "--package", p)
        self.ota("switch", "a")
        self.assertEqual(self.ota("install", "--package", p, "--manifest", self.manifest(p, "0.4.0")), "a 0.4.0")
        self.assertNotIn("开发包", self.ota("status"))
        self.assertEqual(json.loads(self.lay.trust.read_text())["floor"], "0.4.0")
        self.lay.trust.unlink()                                     # 断在「清单写了、信任没更新」：重跑补上
        self.ota("install", "--package", p, "--manifest", self.manifest(p, "0.4.0"))
        self.assertEqual(json.loads(self.lay.trust.read_text())["floor"], "0.4.0")

    def test_state_read_under_lock(self):
        self.install("0.4.0")
        real = fcntl.flock

        def flock(f, how):
            if f.name.endswith("updater.lock"):
                Slots(self.lay, self.keys).save(watermark=77)         # 别人刚放锁之前写的
            return real(f, how)
        with mock.patch.object(cli.fcntl, "flock", flock):
            self.ota("switch", "a")
        self.assertEqual(state.load_state(self.lay.state)["watermark"], 77)

    def test_broken_current_can_be_replaced(self):
        self.install("0.4.0")
        (self.lay.slot("a") / ".complete").unlink()
        self.assertEqual(self.install("0.4.1"), "b")
        self.assertEqual((self.lay.cur(), self.lay.fallback_ok.exists()), ("b", False))


if __name__ == "__main__":
    unittest.main()
