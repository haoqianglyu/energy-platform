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
# ssh -G（只读本地配置、不连网）照常回答，模拟 ~/.ssh/config 里有一个指向旧 IP 的别名 old-alias；其他 ssh 调用照样记一笔并失败
(Path(STUB_DIR) / "ssh").write_text(f"""#!/bin/sh
if [ "$1" = -G ]; then
  h=${{2#*@}}; [ "$h" = old-alias ] && h=121.196.41.234
  echo "hostname $h"; exit 0
fi
echo "ssh $*" >> "{CALLS}"
exit 97
""")


def tearDownModule():
    shutil.rmtree(STUB_DIR, ignore_errors=True)


def run(*args, **env):
    e = {k: v for k, v in os.environ.items() if k not in ("TARGET", "HOST", "SITE_DOMAIN", "SERVER_IP", "ADMIN_DOMAIN",
                                                        "SITE_DOMAIN_ALT", "ADMIN_DOMAIN_ALT", "SITE_DOMAIN_ALT2", "ADMIN_DOMAIN_ALT2")}
    e.update({"DEPLOY_PRINT_TARGET": "1", **env, "PATH": f"{STUB_DIR}{os.pathsep}{os.environ.get('PATH', '')}"})
    return subprocess.run(["sh", str(SH), *args], cwd=ROOT, env=e, capture_output=True, text=True, timeout=30)


def parse(out):
    first, _, rest = out.partition("\n")
    d = dict(kv.split("=", 1) for kv in first.split())
    if rest.startswith("MIRRORS="):
        d["MIRRORS"] = rest.strip()[len("MIRRORS="):]
    return d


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
        # 第二套域名（keduyun.cn，12-04 起和老域名并行）
        self.assertEqual(t["SITE_DOMAIN_ALT"], "data.keduyun.cn")
        self.assertEqual(t["ADMIN_DOMAIN_ALT"], "control.keduyun.cn")
        # 第三套域名（keducloud.com.cn，12-08 起三套并行）
        self.assertEqual(t["SITE_DOMAIN_ALT2"], "data.keducloud.com.cn")
        self.assertEqual(t["ADMIN_DOMAIN_ALT2"], "control.keducloud.com.cn")
        self.assertEqual(t["PREBUILT_WEB"], "1")

    def test_alt_domains_written_to_env(self):
        # 远端 .env 的 ENV_SET 带上 ALT 两个变量（否则 compose 用 *.localhost 占位，新域名不生效）
        src = SH.read_text()
        self.assertIn("SITE_DOMAIN_ALT=$SITE_DOMAIN_ALT ADMIN_DOMAIN_ALT=$ADMIN_DOMAIN_ALT "
                      "SITE_DOMAIN_ALT2=$SITE_DOMAIN_ALT2 ADMIN_DOMAIN_ALT2=$ADMIN_DOMAIN_ALT2 $D_MIRRORS", src)

        # 拼进远端命令前和其他域名一样过字符白名单
        self.assertIn('for v in "$SITE_DOMAIN" "$SERVER_IP" "$ADMIN_DOMAIN" "$SITE_DOMAIN_ALT" "$ADMIN_DOMAIN_ALT" '
                      '"$SITE_DOMAIN_ALT2" "$ADMIN_DOMAIN_ALT2"; do', src)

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
        for h in ("newco-cn", "121.196.41.234", "root@newco-cn", "root@121.196.41.234",
                  "121.196.041.234", "root@121.196.041.234", "old-alias", "root@old-alias"):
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
        self.assertEqual((t["SITE_DOMAIN_ALT"], t["ADMIN_DOMAIN_ALT"]), ("data.localhost", "control.localhost"))
        self.assertEqual((t["SITE_DOMAIN_ALT2"], t["ADMIN_DOMAIN_ALT2"]), ("data2.localhost", "control2.localhost"))

    def test_unknown_target(self):
        r = run("xx")
        self.assertEqual(r.returncode, 2)
        self.assertIn("未知目标", r.stderr)

    def test_no_network_side_effects(self):
        for args, env in (((), {}), (("prod",), {"ALLOW_NON_MAIN": "1"}), (("hk",), {}), (("cn",), {"ALLOW_NON_MAIN": "1"})):
            run(*args, **env)
        self.assertFalse(CALLS.exists(), CALLS.read_text() if CALLS.exists() else "")

    def test_prod_uses_cn_mirrors_and_prebuilt_caddy(self):
        m = parse(run("prod").stdout)["MIRRORS"].split()
        self.assertIn("CADDY_DOCKERFILE=deploy/caddy/Dockerfile.prebuilt", m)
        self.assertIn("PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/", m)
        self.assertIn("NPM_REGISTRY=https://registry.npmmirror.com/", m)

    def test_no_old_server_defaults_left(self):
        # scripts/ 和 deploy/ 里旧机的别名 / IP 只许出现在「已退役」的拒绝分支和注释里（Opus 第 1 轮建议 3）
        bad = []
        for f in list((ROOT / "scripts").rglob("*")) + list((ROOT / "deploy").rglob("*")):
            if not f.is_file() or f.suffix in (".pyc",):
                continue
            for n, ln in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if ("newco-cn" in ln or "121.196.41.234" in ln) and "退役" not in ln and not ln.strip().startswith("newco-cn|"):
                    bad.append(f"{f.relative_to(ROOT)}:{n}: {ln.strip()}")
        self.assertEqual(bad, [])


PUSH = ROOT / "deploy" / "gateway" / "push.sh"


class GatewayPushServerTest(unittest.TestCase):
    """deploy/gateway/push.sh：网关 MQTT 密码缺省从 keduyun-prod 的 .env 取（Codex 第 1 轮必修 1）。假 ssh / rsync，不连任何机器。"""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="push-stub-"))
        self.log = self.dir / "calls.log"
        self.pkg = self.dir / "newco-gateway-0.4.0-aarch64-py313.tar.gz"
        self.pkg.write_bytes(b"pkg")
        for tool in ("ssh", "rsync"):
            p = self.dir / tool
            # 取密码那一次（命令里带 sed … .env）回一个假密码；其他调用把收到的 stdin 记下来
            p.write_text(f"""#!/bin/sh
echo "{tool} $*" >> "{self.log}"
[ {tool} != rsync ] || echo $(ls "$3") >> "{self.log}"
case "$*" in *"/opt/newco/.env"*) echo fake-pw ;; *--mqtt-password-stdin*) echo "stdin=$(cat)" >> "{self.log}" ;; esac
exit 0
""")
            p.chmod(0o755)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def push(self, *args, **env):
        e = {k: v for k, v in os.environ.items() if k not in ("SERVER", "GW_ID", "NO_PASSWORD", "PACKAGE", "MANIFEST")}
        e.update({"PACKAGE": str(self.pkg), **env, "PATH": f"{self.dir}{os.pathsep}{os.environ.get('PATH', '')}"})
        r = subprocess.run(["sh", str(PUSH), *args], cwd=ROOT, env=e, capture_output=True, text=True, timeout=30)
        return r, self.log.read_text() if self.log.exists() else ""

    def test_default_server_is_keduyun_prod(self):
        r, log = self.push()
        self.assertEqual(r.returncode, 0, r.stderr)
        pw = [ln for ln in log.splitlines() if "/opt/newco/.env" in ln]
        self.assertEqual(len(pw), 1, log)
        self.assertTrue(pw[0].startswith("ssh keduyun-prod "), pw[0])
        self.assertIn("MQTT_GW_LAB_01_PASSWORD", pw[0])
        self.assertIn("stdin=fake-pw", log)   # 密码经管道交给树莓派上的 install.sh
        self.assertNotIn("newco-cn", log)

    def test_server_and_gateway_override(self):
        _, log = self.push("pi-x", SERVER="other-host", GW_ID="gw-sim-03")
        pw = [ln for ln in log.splitlines() if "/opt/newco/.env" in ln]
        self.assertTrue(pw[0].startswith("ssh other-host "), pw[0])
        self.assertIn("MQTT_GW_SIM_03_PASSWORD", pw[0])

    def test_kit_and_options(self):
        r, log = self.push("pi-x", "--driver", "rtu", NO_PASSWORD="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"guard.sh gwinstall_cfg.py install.sh {self.pkg.name} ota-release-keys.json", log)
        self.assertIn(f"sudo sh install.sh --gateway-id gw-lab-01 --dev --package {self.pkg.name} --driver rtu", log)
        self.assertNotIn(".env", log)
        (self.dir / "r.json").write_text("{}")
        _, log = self.push("pi-x", NO_PASSWORD="1", MANIFEST=str(self.dir / "r.json"))
        self.assertIn(f"--manifest release.json --package {self.pkg.name}", log)
        self.assertNotIn("--dev", log.splitlines()[-1])


if __name__ == "__main__":
    unittest.main()
