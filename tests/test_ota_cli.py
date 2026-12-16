"""网关升级器：命令行，和「升级器不依赖采集程序」。"""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from newco.ota import __main__ as cli
from newco.ota import state

ROOT = Path(__file__).resolve().parent.parent


class CliTest(unittest.TestCase):
    def test_selftest_and_usage(self):
        for args, rc in ((["selftest"], 0), ([], 2), (["x"], 2)):
            r = subprocess.run([sys.executable, "-m", "newco.ota", *args], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(r.returncode, rc, r.stderr)

    def test_updater_does_not_import_collector(self):
        """采集程序的依赖坏了，升级器也要能把它退回去。"""
        code = ("import sys\nimport newco.ota.__main__, newco.ota.watch, newco.ota.selftest, newco.ota.probe\n"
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
