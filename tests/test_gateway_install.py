"""install.sh 换新布局用到的 gwinstall_cfg 子命令，和脚本的参数门槛。整套安装在 CI 的 ota-package 里用带 systemd 的容器真跑（tests/gateway-install/）。"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PY, SH = ROOT / "newco/gwinstall_cfg.py", ROOT / "deploy/gateway/install.sh"
CFG = """# 说明
gateway_id: gw-a
site_config: /opt/newco-gateway/app/config/site-lab.yaml   # 站点
mqtt:
  host: h        # 主机
ota:             # 远程升级
  # 默认关
  enabled: false # 改这里
  base_url: ""
time:
  enabled: no
"""


class CfgTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)
        self.etc, self.prefix = self.d / "etc", self.d / "opt"
        (self.prefix / "app/config").mkdir(parents=True)
        self.etc.mkdir()
        self.cfg = self.etc / "config.yaml"

    def run_py(self, *a, rc=0):
        r = subprocess.run([sys.executable, "-I", str(PY), *map(str, a)], capture_output=True, text=True)
        self.assertEqual(r.returncode, rc, r.stderr)
        return r.stderr if rc else r.stdout.strip()

    def test_set_touches_one_line(self):
        self.cfg.write_text(CFG)
        self.run_py("set", self.cfg, "ota.enabled", "true")
        self.assertEqual(self.cfg.read_text(), CFG.replace("enabled: false #", "enabled: true  #"))
        self.run_py("set", self.cfg, "site_config", "/etc/x.yaml")
        c = yaml.safe_load(self.cfg.read_text())
        self.assertEqual((c["site_config"], c["ota"]["enabled"], c["time"]), ("/etc/x.yaml", True, {"enabled": False}))
        self.assertIn("# 主机", self.cfg.read_text())
        before = self.cfg.stat().st_ino
        self.run_py("set", self.cfg, "ota.enabled", "true")          # 没变就不写
        self.assertEqual(self.cfg.stat().st_ino, before)

    def test_set_odd_layouts(self):
        for text, want in (("a: 1\n", {"a": 1, "ota": {"enabled": True}}), ("a: 1", {"a": 1, "ota": {"enabled": True}}),
                           ("ota: {enabled: false, base_url: x}\n", {"ota": {"enabled": True, "base_url": "x"}}),
                           ("'ota':\n  'enabled': false\n", {"ota": {"enabled": True}}), ("ota:\nb: 2\n", {"ota": {"enabled": True}, "b": 2}),
                           ("ota:\n  base_url: x\nz:\n  enabled: false\n", {"ota": {"base_url": "x", "enabled": True}, "z": {"enabled": False}})):
            with self.subTest(text):
                self.cfg.write_text(text)
                self.run_py("set", self.cfg, "ota.enabled", "true")
                self.assertEqual(yaml.safe_load(self.cfg.read_text()), want)
        self.cfg.write_text("ota: 3\n")
        self.run_py("set", self.cfg, "ota.enabled", "true", rc=2)

    def test_same_ignores_style_and_site_own_keys(self):
        self.cfg.write_text(CFG)
        other = self.d / "new.yaml"
        for text, want in (('gateway_id: "gw-a"\nsite_config: /opt/newco-gateway/app/config/site-lab.yaml\nmqtt: {host: h}\ntime: {enabled: false}\n', "1"),
                           (CFG.replace("host: h", "host: g"), ""), (CFG + "driver: sim\n", "")):
            other.write_text(text)
            self.assertEqual((self.run_py("same", self.cfg, other), self.run_py("same", other, self.cfg)), (want, want))

    def test_site_move(self):
        app = self.prefix / "app/config"
        site, pm = "gateway: {id: gw-a}\npointmap: pointmap.yaml   # 现场改过\n", "templates: {}\n# 现场加的\n"
        (app / "site-lab.yaml").write_text(site)
        (app / "pointmap.yaml").write_text(pm)
        text = CFG.replace("/opt/newco-gateway", str(self.prefix))
        self.cfg.write_text(text)
        (self.etc / "site.yaml").write_text("另一份\n")
        self.assertIn("已经有了", self.run_py("site-move", self.cfg, self.prefix, self.etc, rc=2))      # 分不清用哪份：什么都不动
        self.assertEqual((self.cfg.read_text(), sorted(p.name for p in self.etc.iterdir())), (text, ["config.yaml", "site.yaml"]))
        (self.etc / "site.yaml").unlink()
        self.assertEqual(self.run_py("site-move", self.cfg, self.prefix, self.etc), str(self.etc / "site.yaml"))
        self.assertEqual(((self.etc / "site.yaml").read_text(), (self.etc / "pointmap.yaml").read_text()), (site, pm))          # 一个字节都不改，站点版本号才不变
        self.assertEqual(yaml.safe_load(self.cfg.read_text())["site_config"], str(self.etc / "site.yaml"))
        self.assertEqual(next(self.etc.glob("config.yaml.bak.*")).read_text(), text)
        self.assertEqual(self.run_py("site-move", self.cfg, self.prefix, self.etc), "")                  # 再来一遍：不用动

    def test_site_move_not_needed(self):
        for text in ("config_source: cloud\nsite_config: %s/app/config/x.yaml\n" % self.prefix, "site_config: /etc/newco-gateway/site.yaml\n", "a: 1\n"):
            self.cfg.write_text(text)
            self.assertEqual(self.run_py("site-move", self.cfg, self.prefix, self.etc), "")
            self.assertEqual(self.cfg.read_text(), text)
        self.assertEqual(self.run_py("site-move", self.etc / "none.yaml", self.prefix, self.etc), "")    # 全新装机

    def test_site_copy(self):
        src = self.d / "s.yaml"
        src.write_text("pointmap: pm.yaml\n")
        self.run_py("site-copy", src, self.etc, rc=2)                                                    # 点表不在旁边
        self.assertEqual(list(self.etc.iterdir()), [])
        (self.d / "pm.yaml").write_text("1\n")
        self.run_py("site-copy", src, self.etc)
        (self.d / "pm.yaml").write_text("2\n")
        self.run_py("site-copy", src, self.etc, rc=2)
        self.run_py("site-copy", src, self.etc, "replace")
        self.assertEqual(((self.etc / "pm.yaml").read_text(), next(self.etc.glob("pm.yaml.bak.*")).read_text()), ("2\n", "1\n"))
        for bad in ("pointmap: ../pm.yaml\n", "pointmap: site.yaml\n", "a: 1\n"):
            src.write_text(bad)
            self.run_py("site-copy", src, self.etc, "replace", rc=2)
        src.write_text("pointmap: /opt/x/pointmap.yaml\n")                                               # 绝对路径：只拷站点文件
        self.run_py("site-copy", src, self.etc, "replace")


class ScriptTest(unittest.TestCase):
    def test_help_and_bad_options(self):
        r = subprocess.run(["sh", str(SH), "--help"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        for opt in ("--package", "--manifest", "--ota on|off", "--restore-legacy", "--bundle", "--dry-run-mosquitto"):
            self.assertIn(opt, r.stdout)
        self.assertNotIn("set -eu", r.stdout)
        for bad in (["--ota", "yes"], ["--nope"]):
            self.assertEqual(subprocess.run(["sh", str(SH), *bad], capture_output=True).returncode, 2, bad)

    def test_kit_files_next_to_script(self):
        """随安装包一起发时几个文件放在同一个目录，不需要源码目录。"""
        with tempfile.TemporaryDirectory() as t:
            for f in (SH, PY):
                (Path(t) / f.name).write_bytes(f.read_bytes())
            (Path(t) / "etc").mkdir()
            b = Path(t) / "b"
            b.mkdir()
            (b / "config.yaml").write_text("gateway_id: g\nsite: s\n")
            (b / "site.yaml").write_text("a: 1\n")
            (b / "mqtt-password").write_text("x\n")
            r = subprocess.run(["sh", f"{t}/install.sh", "--bundle", str(b), "--dry-run-config", f"{t}/etc"], capture_output=True, text=True,
                               env={"PATH": f"{os.path.dirname(sys.executable)}:{os.environ['PATH']}", "HOME": t})
            self.assertEqual((r.returncode, (Path(t) / "etc/config.yaml").exists()), (0, True), r.stderr)


if __name__ == "__main__":
    unittest.main()
