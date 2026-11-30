"""迁到 keduyun-prod（12 月）：scripts/deploy.sh 的目标机解析。

- 缺省目标 = prod（keduyun-prod，47.114.96.183），域名不变（iot / controliot.cosyhome.com.cn），国内镜像 + 前端预构建；
- cn（旧轻量 newco-cn）已退役：拒绝部署，非零退出，且不打印任何主机信息（不会走到 rsync / ssh）；
- hk 不变；未知目标报错。
用 DEPLOY_PRINT_TARGET=1 只跑解析（在分支检查、rsync、ssh 之前退出），不连服务器、不需要 git 状态干净。
保险：PATH 最前面放假的 ssh / rsync / npm / git（被调用就记一笔并失败），脚本回归成会往下走时也碰不到真服务器，
且 test_no_network_side_effects 会失败（迁移当天真出过：旧脚本不认 DEPLOY_PRINT_TARGET，带 ALLOW_NON_MAIN=1 直接部署了）。
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SH = ROOT / "scripts" / "deploy.sh"


STUB_DIR = tempfile.mkdtemp(prefix="deploy-stub-")
CALLS = Path(STUB_DIR) / "calls.log"
for _tool in ("ssh", "rsync", "npm", "git"):
    _p = Path(STUB_DIR) / _tool
    _p.write_text(f'#!/bin/sh\necho "{_tool} $*" >> "{CALLS}"\nexit 97\n')
    _p.chmod(0o755)


def tearDownModule():
    shutil.rmtree(STUB_DIR, ignore_errors=True)


def run(*args, **env):
    e = {k: v for k, v in os.environ.items() if k not in ("TARGET", "HOST", "SITE_DOMAIN", "SERVER_IP", "ADMIN_DOMAIN")}
    e.update({"DEPLOY_PRINT_TARGET": "1", **env, "PATH": f"{STUB_DIR}{os.pathsep}{os.environ.get('PATH', '')}"})
    return subprocess.run(["sh", str(SH), *args], cwd=ROOT, env=e, capture_output=True, text=True, timeout=30)


def parse(out):
    return dict(kv.split("=", 1) for kv in out.split())


class DeployTargetTest(unittest.TestCase):
    def test_default_is_prod(self):
        r = run()
        self.assertEqual(r.returncode, 0, r.stderr)
        t = parse(r.stdout)
        self.assertEqual(t["TARGET"], "prod")
        self.assertEqual(t["HOST"], "keduyun-prod")
        self.assertEqual(t["SERVER_IP"], "47.114.96.183")
        self.assertEqual(t["SITE_DOMAIN"], "iot.cosyhome.com.cn")
        self.assertEqual(t["ADMIN_DOMAIN"], "controliot.cosyhome.com.cn")
        self.assertEqual(t["PREBUILT_WEB"], "1")

    def test_prod_explicit_and_env(self):
        self.assertEqual(parse(run("prod").stdout)["HOST"], "keduyun-prod")
        self.assertEqual(parse(run(TARGET="prod").stdout)["HOST"], "keduyun-prod")

    def test_cn_is_retired(self):
        for r in (run("cn"), run(TARGET="cn")):
            self.assertEqual(r.returncode, 2)
            self.assertEqual(r.stdout, "")
            self.assertIn("已退役", r.stderr)

    def test_cn_refused_even_with_overrides(self):
        # 绕过 main 检查、手动指定 HOST 也不能把 cn 当目标
        r = run("cn", ALLOW_NON_MAIN="1", HOST="newco-cn")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")

    def test_old_host_refused_via_host_override(self):
        # 目标是 prod，但 HOST= 覆盖成旧机（别名 / IP / user@）也拒绝（自审建议 1）
        for h in ("newco-cn", "121.196.41.234", "root@newco-cn", "root@121.196.41.234"):
            r = run(HOST=h)
            self.assertEqual(r.returncode, 2, h)
            self.assertEqual(r.stdout, "", h)
            self.assertIn("已退役", r.stderr, h)

    def test_cn_refused_in_real_mode(self):
        # 不开打印模式（真实部署路径）也在碰任何外部命令之前拒绝（自审建议 4）
        for args, env in ((("cn",), {}), (("cn",), {"ALLOW_NON_MAIN": "1"}), ((), {"HOST": "newco-cn", "ALLOW_NON_MAIN": "1"})):
            r = run(*args, DEPLOY_PRINT_TARGET="0", **env)
            self.assertEqual(r.returncode, 2, (args, env))
            self.assertIn("已退役", r.stderr)
        self.assertFalse(CALLS.exists(), CALLS.read_text() if CALLS.exists() else "")

    def test_hk_unchanged(self):
        t = parse(run("hk").stdout)
        self.assertEqual((t["HOST"], t["SERVER_IP"], t["SITE_DOMAIN"], t["PREBUILT_WEB"]),
                         ("newco-hk", "47.82.96.199", "iot.haoqianglyu.com", "0"))

    def test_unknown_target(self):
        r = run("xx")
        self.assertEqual(r.returncode, 2)
        self.assertIn("未知目标", r.stderr)

    def test_no_network_side_effects(self):
        for args, env in (((), {}), (("prod",), {"ALLOW_NON_MAIN": "1"}), (("hk",), {}), (("cn",), {"ALLOW_NON_MAIN": "1"})):
            run(*args, **env)
        self.assertFalse(CALLS.exists(), CALLS.read_text() if CALLS.exists() else "")

    def test_prod_uses_cn_mirrors_and_prebuilt_caddy(self):
        s = SH.read_text(encoding="utf-8")
        line = next(ln for ln in s.splitlines() if ln.strip().startswith("prod)"))
        block = s[s.index(line):s.index("cn)", s.index(line))]
        self.assertIn("CADDY_DOCKERFILE=deploy/caddy/Dockerfile.prebuilt", block)
        self.assertIn("PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/", block)


if __name__ == "__main__":
    unittest.main()
