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
            (lay.slot(s) / ".complete").touch()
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

    def test_old_slot_broken_no_rollback(self):
        self.trial(ticks=30)
        (self.lay.slot("a") / ".complete").unlink()
        self.assertNotIn("restart --no-block newco-gateway", self.guard("tick"))
        self.starts(5)
        self.assertEqual((self.lay.cur(), self.lay.trial.exists()), ("b", True))

    def test_emergency_once(self):
        self.point("b")
        self.lay.fallback_ok.touch()
        self.starts(20)
        self.assertEqual(self.lay.cur(), "b")
        self.starts(1)
        self.assertEqual((self.lay.cur(), self.lay.fallback_ok.exists(), self.lay.crashes.read_text()), ("a", False, ""))
        self.assertIn("20 次", read_text(self.lay.emergency))
        self.starts(25)
        self.assertEqual(self.lay.cur(), "a")

    def test_no_emergency_without_mark_or_slot(self):
        self.point("b")
        self.starts(25)
        self.assertEqual(self.lay.cur(), "b")
        self.lay.fallback_ok.touch()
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
