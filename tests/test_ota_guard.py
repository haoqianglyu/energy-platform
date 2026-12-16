"""守卫脚本：直接跑真脚本，临时目录当根，假的 systemctl / logger / 开机时间。"""
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from newco.ota.slots import Slots
from newco.ota.state import Layout, read_text

GUARD = Path(__file__).resolve().parents[1] / "deploy/gateway/guard.sh"
SHIMS = {   # 开发机（macOS）没有 flock 和 mv -T 时的替身；CI 的 Linux 用真的
    "flock": "import fcntl, sys, time\nend = time.time() + float(sys.argv[2])\nwhile True:\n    try:\n        fcntl.flock(int(sys.argv[3]), fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
             "        sys.exit(0)\n    except BlockingIOError:\n        if time.time() > end:\n            sys.exit(1)\n        time.sleep(0.05)\n",
    "mv": "import os, sys\nassert sys.argv[1] == '-T'\nos.rename(sys.argv[2], sys.argv[3])\n"}


class GuardTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)
        self.lay = lay = Layout(self.d / "opt", self.d / "var")
        self.run_dir, self.calls, bin_ = self.d / "run", self.d / "calls", self.d / "bin"
        for p in (lay.slots, lay.var, self.run_dir, bin_):
            p.mkdir(parents=True)
        for s in "ab":
            (lay.slot(s) / "bin").mkdir(parents=True)
            (lay.slot(s) / "bin/gateway").touch()
            (lay.slot(s) / ".complete").write_text("c" * 64 + "\n")
        self.point("a")
        lay.good.write_text("a\n")
        sh = {"systemctl": f'echo "$*" >> {self.calls}; case "$1" in is-active) [ -e {self.d}/active ];; esac', "logger": f'echo "log $3" >> {self.d}/log'}
        for n, body in sh.items():
            (bin_ / n).write_text(f"#!/bin/sh\n{body}\n")
        for n, body in SHIMS.items():
            if sys.platform != "linux":
                (bin_ / n).write_text(f"#!{sys.executable}\n{body}")
        for p in bin_.iterdir():
            p.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}", "NEWCO_PREFIX": str(lay.prefix), "NEWCO_OTA_VAR": str(lay.var),
                    "NEWCO_OTA_RUN": str(self.d / "ota-run"), "NEWCO_RUN_DIR": str(self.run_dir), "NEWCO_UPTIME": str(self.d / "uptime"), "NEWCO_LOCK_WAIT": "1"}
        self.t = 1000

    def point(self, s):
        self.lay.current.unlink(missing_ok=True)
        os.symlink(f"slots/{s}", self.lay.current)

    def guard(self, what):
        self.calls.write_text("")
        (self.d / "uptime").write_text(f"{self.t}.52 99.0\n")
        r = subprocess.run(["sh", str(GUARD), what], env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return self.calls.read_text().splitlines()

    def test_compat_link_is_restored(self):
        """install.sh 挪开旧程序、还没建兼容链接就断电：启动前补上。已经有的（目录或链接）不碰。"""
        app = self.lay.prefix / "app"
        self.guard("pre")
        self.assertFalse(app.is_symlink())                     # 槽位里没有 app/，没什么可指的
        (self.lay.slot("a") / "app").mkdir()
        self.guard("pre")
        self.assertEqual(os.readlink(app), "current/app")
        app.unlink()
        app.mkdir()
        self.guard("pre")
        self.assertFalse(app.is_symlink())

    def starts(self, n, ran=7):
        """采集服务连着启动 n 次，每次只跑 ran 秒。"""
        out = []
        for _ in range(n):
            self.t += ran
            out += self.guard("pre")
        return out

    def trial(self, ticks=0):
        self.lay.trial.mkdir()
        for k, v in (("slot", "b\n"), ("prev", "a\n"), ("job", "7\n"), ("pkg", "c" * 64), ("ticks", "x" * ticks)):
            (self.lay.trial / k).write_text(v)
        self.point("b")

    def test_trial_crash_loop(self):
        self.trial()
        self.starts(1)                                   # 开机后第一次：不算
        self.assertEqual(self.starts(2), [])
        self.assertEqual(self.lay.cur(), "b")
        self.assertEqual(self.starts(1), ["restart --no-block newco-ota"])
        self.assertEqual((self.lay.cur(), self.lay.trial.exists(), self.lay.crashes.read_text()), ("a", False, ""))
        self.assertIn("连续 3 次", read_text(self.lay.trial_rb / "reason"))
        self.assertEqual(self.starts(5), [])             # 回滚之后旧版本自己再崩，也不会再换
        self.assertEqual(self.lay.cur(), "a")

    def test_long_run_resets(self):
        self.trial()
        self.starts(3)
        self.starts(1, ran=120)
        self.assertEqual(self.lay.crashes.read_text(), "")
        self.starts(2)
        self.assertEqual(self.lay.cur(), "b")

    def test_reboot_neither_adds_nor_clears(self):
        self.trial()
        self.starts(3)
        for junk in (None, "", "坏了"):
            if junk is None:
                shutil.rmtree(self.d / "ota-run")        # tmpfs 没了 = 重新开机
            else:
                (self.d / "ota-run/last-start").write_text(junk)
            self.t = 20
            self.starts(1)
            self.assertEqual(self.lay.crashes.read_text(), "xx")

    def test_updater_silent(self):
        self.trial(ticks=9)
        self.assertEqual(self.guard("tick"), ["is-active --quiet newco-ota", "start --no-block newco-ota"])
        self.assertEqual(self.lay.cur(), "b")
        (self.d / "active").touch()
        calls = self.guard("tick")
        self.assertEqual(calls[:2], ["restart --no-block newco-ota", "restart --no-block newco-gateway"])
        self.assertEqual((self.lay.cur(), read_text(self.lay.trial_rb / "job")), ("a", "7"))

    def test_updater_keeps_clearing(self):
        self.trial()
        (self.d / "active").touch()
        for _ in range(4):
            for _ in range(8):
                self.guard("tick")
            (self.lay.trial / "ticks").write_text("")    # 升级器每 30 秒清一次
        self.assertEqual(self.lay.cur(), "b")

    def test_restart_failure_does_not_stop_rollback(self):
        self.trial(ticks=10)
        sh = self.d / "bin/systemctl"
        sh.write_text(sh.read_text() + '\ncase "$*" in *newco-ota) exit 1;; esac\n')
        self.assertIn("restart --no-block newco-gateway", self.guard("tick"))

    def test_power_loss_at_every_command(self):
        """脚本每跑一个改磁盘的命令之前断一次电，再开机：有得启动，该回滚的回滚完，该应急的应急完。"""
        real = {n: shutil.which(n, path=self.env["PATH"]) for n in ("rm", "ln", "mv", "sync")}
        kill = self.d / "kill"
        kill.mkdir()
        for n, p in real.items():
            (kill / n).write_text(f'#!/bin/sh\nn=$(($(cat {self.d}/n) - 1)); echo $n > {self.d}/n\nif [ $n -eq 0 ]; then kill -9 $PPID; exit 1; fi\nexec {p} "$@"\n')
            (kill / n).chmod(0o755)
        keys = self.d / "keys"
        keys.write_text(json.dumps({"seq": 0, "release": []}))

        def prepare(what):
            for p in (self.lay.trial, self.lay.trial_rb, self.d / "ota-run"):
                shutil.rmtree(p, ignore_errors=True)
            for p in (self.lay.emergency, self.lay.fallback_ok, self.lay.state):
                p.unlink(missing_ok=True)
            for s in "ab":
                (self.lay.slot(s) / ".complete").write_text("c" * 64 + "\n")
            s = Slots(self.lay, keys, sync=lambda: None)
            if what == "emergency":
                self.point("b")
                self.lay.fallback_ok.write_text("a\n")
                self.lay.crashes.write_text("x" * 20)
            else:
                self.point("a")
                s.save(phase="baseline", task={"seq": 7, "sha256": "c" * 64, "slot_from": "a", "slot_to": "b"})
                s.switch()
                s.save(phase="switching")                        # 升级器停在「链接换了、状态没写」
                self.lay.crashes.write_text("xxx")
                (self.lay.trial / "ticks").write_text("x" * 10)
        for what, cmd, want in (("trial", "pre", "control"), ("trial", "tick", "control"), ("emergency", "pre", "idle")):
            for upgrader_first in (False, True):
                for i in range(1, 30):
                    prepare(what)
                    (self.d / "n").write_text(str(i))
                    env = {**self.env, "PATH": f"{kill}{os.pathsep}{self.env['PATH']}"}
                    r = subprocess.run(["sh", str(GUARD), cmd], env=env, capture_output=True, text=True, timeout=30)
                    if r.returncode == 0:
                        break
                    with self.subTest(what, cmd=cmd, i=i, upgrader_first=upgrader_first):
                        self.assertTrue(self.lay.complete(self.lay.cur()))
                        shutil.rmtree(self.d / "ota-run", ignore_errors=True)    # 重新开机
                        s = Slots(self.lay, keys, sync=lambda: None)
                        if cmd == "tick" and upgrader_first and self.lay.cur() == "b":
                            self.assertEqual((s.recover(), self.lay.complete("b")), ("trial", True))    # 升级器活过来了，接着试运行也对
                            continue
                        if cmd == "tick" and not upgrader_first:
                            self.guard("tick")
                        elif not upgrader_first or (self.lay.cur() == "b" and not self.lay.emergency.exists()):
                            self.starts(1)                       # 开机那次不算短命；还没换的接着数
                            self.starts(1)
                        got = s.recover()
                        if got == "restart":
                            got = s.recover()
                        self.assertEqual((self.lay.cur(), got), ("a", want))
                else:
                    self.fail("没跑完")
                self.assertGreater(i, 4)

    def test_old_slot_broken_no_rollback(self):
        self.trial(ticks=30)
        (self.lay.slot("a") / ".complete").unlink()
        self.assertNotIn("restart --no-block newco-gateway", self.guard("tick"))
        self.starts(5)
        self.assertEqual((self.lay.cur(), self.lay.trial.exists()), ("b", True))

    def test_emergency_once(self):
        self.point("b")
        self.lay.fallback_ok.write_text("a\n")
        self.starts(20)
        self.assertEqual(self.lay.cur(), "b")
        self.starts(1)
        self.assertEqual((self.lay.cur(), self.lay.fallback_ok.exists(), self.lay.crashes.read_text()), ("a", False, ""))
        self.assertEqual(read_text(self.lay.emergency).split("\n")[0], "a")
        self.assertIn("20 次", read_text(self.lay.emergency))
        self.starts(25)
        self.assertEqual(self.lay.cur(), "a")

    def test_files_not_writable(self):
        """几个状态文件都写不了（拿目录顶在那个位置上）：该换的照样换，脚本不半路退出。"""
        def block(*ps):
            for p in ps:
                p.unlink(missing_ok=True)
                p.mkdir()

        def pre():
            self.t += 7
            (self.d / "uptime").write_text(f"{self.t}.5 1\n")
            return subprocess.run(["sh", str(GUARD), "pre"], env=self.env, capture_output=True, text=True, timeout=30).returncode
        self.trial()
        block(self.lay.trial / "reason")
        self.starts(3)
        self.assertEqual((pre(), self.lay.cur(), self.lay.trial.exists()), (0, "a", False))
        shutil.rmtree(self.lay.trial_rb)
        block(self.lay.crashes)
        self.point("a")
        (self.lay.slot("a") / ".complete").unlink()
        self.assertEqual((pre(), self.lay.cur()), (0, "b"))      # 数不了崩溃次数，坏链接照样修
        (self.lay.var / "lock").unlink()
        block(self.lay.var / "lock")
        self.assertEqual(pre(), 0)

    def test_emergency_when_mark_cannot_be_written(self):
        """磁盘满：原因写不进去，照样换过去，只换一次。"""
        self.point("b")
        self.lay.fallback_ok.write_text("a\n")
        self.lay.fallback_ok.chmod(0o444)
        self.starts(20)
        self.t += 7
        (self.d / "uptime").write_text(f"{self.t}.5 1\n")
        if os.geteuid() == 0:
            self.skipTest("root 不受文件权限限制")
        self.assertEqual(subprocess.run(["sh", str(GUARD), "pre"], env=self.env, capture_output=True, timeout=30).returncode, 0)
        self.assertEqual((self.lay.cur(), self.lay.emergency.read_text()), ("a", "a\n"))
        self.starts(25)
        self.assertEqual(self.lay.cur(), "a")
        s = Slots(self.lay, self.d / "keys", sync=lambda: None)
        self.assertEqual((s.recover(), s.st["last"]["result"]), ("idle", "emergency_fallback"))

    def test_no_emergency_without_mark_or_slot(self):
        self.point("b")
        self.starts(25)
        self.assertEqual(self.lay.cur(), "b")
        self.lay.fallback_ok.write_text("a\n")
        (self.lay.slot("a") / "bin/gateway").unlink()
        self.starts(2)
        self.assertEqual((self.lay.cur(), self.lay.fallback_ok.exists()), ("b", True))

    def test_current_unusable(self):
        self.lay.good.write_text("b\n")
        self.lay.current.unlink()
        self.starts(1)
        self.assertEqual(self.lay.cur(), "b")
        (self.lay.slot("b") / ".complete").unlink()      # 指着的坏了，good 也是它 → 另一个完整的
        self.starts(1)
        self.assertEqual(self.lay.cur(), "a")
        (self.lay.slot("a") / ".complete").unlink()
        self.starts(1)
        self.assertEqual(self.lay.cur(), "a")            # 都不完整：不动，照样放行

    def test_lock_timeout_changes_nothing(self):
        self.trial(ticks=30)
        with open(self.lay.var / "lock", "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            self.assertEqual(self.guard("tick") + self.starts(1), [])
        self.assertEqual((self.lay.cur(), (self.lay.trial / "ticks").read_text()), ("b", "x" * 30))

    def test_wakes_updater_only_with_work(self):
        self.assertEqual(self.guard("tick"), [])
        self.assertEqual(self.lay.since_switch.read_text(), "x")
        self.lay.since_switch.write_text("x" * 1440)
        self.guard("tick")
        self.assertEqual(len(self.lay.since_switch.read_text()), 1440)
        self.lay.trial_done.mkdir()
        self.assertEqual(len(self.guard("tick")), 2)
        self.lay.trial_done.rmdir()
        for p in (self.run_dir / "ota-cmd.json", self.lay.busy, self.lay.emergency):
            p.touch()
            self.assertEqual(self.guard("tick"), ["is-active --quiet newco-ota", "start --no-block newco-ota"])
            p.unlink()

    def test_updater_takes_over_after_guard(self):
        """守卫留下的现场，升级器认得：两边对文件格式的约定一致。"""
        (self.d / "keys").write_text(json.dumps({"seq": 0, "release": []}))
        s = Slots(self.lay, self.d / "keys", sync=lambda: None)
        s.save(phase="baseline", task={"seq": 7, "sha256": "c" * 64, "slot_from": "a", "slot_to": "b", "from": "0.4.0", "to": "0.4.1"})
        s.switch()
        self.starts(4)
        self.assertEqual(self.lay.cur(), "a")
        s = Slots(self.lay, self.d / "keys", sync=lambda: None)
        self.assertEqual((s.recover(), s.st["fails"]), ("control", {"c" * 64: 1}))
        s.finish_rollback("n/a")
        self.assertIn("守卫：新版本连续 3 次", s.st["last"]["reason"])


if __name__ == "__main__":
    unittest.main()
