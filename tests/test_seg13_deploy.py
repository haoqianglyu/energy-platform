"""第 13 段 Codex 第 1 轮必修 2 / 3 / 4 与建议：install.sh 开通包换模式门槛、site.yaml 保留，compose 给 api 只挂公钥，公钥解析正反例。
不连库、不要 root（root 下 install.sh 会真的安装，跳过脚本执行用例）。"""
import base64
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from newco import gwinstall_cfg

ROOT = Path(__file__).resolve().parents[1]
SH = ROOT / "deploy/gateway/install.sh"
CFGPY = ROOT / "newco/gwinstall_cfg.py"
ENV = {**os.environ, "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"}   # python3 = 带 PyYAML 的测试解释器

BROKER_PATH = os.pathsep.join([ENV["PATH"], "/usr/sbin", "/opt/homebrew/sbin"])   # mosquitto 本体在 sbin


LOCAL_CFG = """# 现场本机配置
gateway_id: gw-a
site: st-1
site_config: /etc/newco-gateway/site-custom.yaml
driver: sim
rtu:
  port: /dev/rs485-b
  baudrate: 19200
bus_overrides:
  bus-1:
    port: /dev/rs485-a
mqtt:
  host: old.example
  port: 8883
  username: gw-a
buffer:
  path: /var/lib/newco-gateway/buffer.db
"""


# 合法但带引号的写法（第 3 轮必修：文本解析会把 "site_config" 并进 site、读成 'gw-a'）
LOCAL_CFG_Q = """# 手工改过的本机配置
gateway_id: 'gw-a'
"site": st-1
"site_config": /etc/newco-gateway/site-custom.yaml   # 现场站点
"driver": "sim"
rtu: {port: /dev/rs485-b, baudrate: 19200}
"bus_overrides":
  bus-1:
    port: /dev/rs485-a
mqtt:
  host: old.example
  port: 8883
"buffer":
  path: /var/lib/newco-gateway/buffer.db
"""


class InstallBundleConfigTest(unittest.TestCase):
    """用 install.sh --dry-run-config 真跑开通包门槛 + config.yaml / site.yaml 生成（临时目录当 /etc/newco-gateway，不要 root）。"""

    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.d = Path(self._d.name)
        self.etc = self.d / "etc"
        self.etc.mkdir()

    def tearDown(self):
        self._d.cleanup()

    def bundle(self, name, gw, src, host="new.example", site="st-1"):
        b = self.d / name
        b.mkdir()
        cfg = f'gateway_id: "{gw}"\nsite: "{site}"\nsite_config: /etc/newco-gateway/site.yaml\nmqtt:\n  host: {host}\n  port: 8883\n  username: {gw}\n'
        if src == "cloud":
            cfg = f'gateway_id: "{gw}"\nsite: "{site}"\nconfig_source: cloud   # 注释\ntenant: t1\nmqtt:\n  host: {host}\n  port: 8883\n  username: {gw}\n'
        (b / "config.yaml").write_text(cfg)
        (b / "site.yaml").write_text(f"gateway: {{id: {gw}}}\nbuses: []\n")
        (b / "mqtt-password").write_text("x\n")
        return b

    def run_sh(self, b, *extra):
        return subprocess.run(["sh", str(SH), "--bundle", str(b), "--dry-run-config", str(self.etc), *extra],
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30, env=ENV)

    def cfg(self):
        return yaml.safe_load((self.etc / "config.yaml").read_text())

    def install_local(self, gw="gw-a"):
        (self.etc / "config.yaml").write_text(LOCAL_CFG.replace("gw-a", gw))
        (self.etc / "site.yaml").write_text(f"gateway: {{id: {gw}}}\nbuses: [bus-1]\n")

    def test_mode_change_needs_reconfigure(self):
        self.install_local()
        for src in ("cloud",):
            r = self.run_sh(self.bundle("c", "gw-a", src))
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertIn("--reconfigure", r.stderr)
        self.assertEqual((self.etc / "config.yaml").read_text(), LOCAL_CFG)

    def test_local_cloud_local_round_trip(self):
        self.install_local()
        r = self.run_sh(self.bundle("c", "gw-a", "cloud"), "--reconfigure")
        self.assertEqual(r.returncode, 0, r.stderr)
        c = self.cfg()
        self.assertEqual((c["config_source"], c["tenant"], c["mqtt"]["host"]), ("cloud", "t1", "new.example"))
        self.assertEqual((self.etc / "config.local.yaml.bak").read_text(), LOCAL_CFG)
        self.assertIn("bus-1", (self.etc / "site.yaml").read_text())   # 同编号：site.yaml 保留
        r = self.run_sh(self.bundle("l", "gw-a", "local", host="back.example"), "--reconfigure")
        self.assertEqual(r.returncode, 0, r.stderr)
        c, orig = self.cfg(), yaml.safe_load(LOCAL_CFG)
        self.assertNotIn("config_source", c)
        self.assertNotIn("tenant", c)
        self.assertEqual(c["mqtt"], {"host": "back.example", "port": 8883, "username": "gw-a"})
        for k in ("site_config", "driver", "rtu", "bus_overrides", "buffer"):
            self.assertEqual(c[k], orig[k], k)
        self.assertEqual((c["gateway_id"], c["site"]), ("gw-a", "st-1"))
        self.assertIn("bus-1", (self.etc / "site.yaml").read_text())

    def test_cloud_to_local_without_backup_refuses(self):
        (self.etc / "config.yaml").write_text('gateway_id: gw-a\nsite: st-1\nconfig_source: cloud\ntenant: t1\n')
        before = (self.etc / "config.yaml").read_text()
        r = self.run_sh(self.bundle("l", "gw-a", "local"), "--reconfigure")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("config.local.yaml.bak", r.stderr)
        self.assertEqual((self.etc / "config.yaml").read_text(), before)
        # 备份是别的编号的：同样不能用
        (self.etc / "config.local.yaml.bak").write_text(LOCAL_CFG.replace("gw-a", "gw-x"))
        self.assertEqual(self.run_sh(self.bundle("l2", "gw-a", "local"), "--reconfigure").returncode, 2)

    def test_new_gateway_id_does_not_inherit(self):
        for src in ("local", "cloud"):
            with self.subTest(src=src):
                for f in self.etc.iterdir():
                    f.unlink()
                self.install_local("gw-old")
                b = self.bundle(f"n-{src}", "gw-new", src)
                r = self.run_sh(b)
                self.assertEqual(r.returncode, 2, r.stderr)   # 换编号要 --reconfigure
                r = self.run_sh(b, "--reconfigure")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual((self.etc / "config.yaml").read_text(), (b / "config.yaml").read_text())
                self.assertEqual((self.etc / "site.yaml").read_text(), (b / "site.yaml").read_text())
                self.assertTrue(list(self.etc.glob("site.yaml.bak.*")))
                self.assertFalse((self.etc / "config.local.yaml.bak").exists())

    def test_same_id_local_reinstall_keeps_site_config(self):
        self.install_local()
        r = self.run_sh(self.bundle("l", "gw-a", "local"), "--reconfigure")
        self.assertEqual(r.returncode, 0, r.stderr)
        c = self.cfg()
        self.assertEqual((c["driver"], c["site_config"], c["rtu"]["port"]), ("sim", "/etc/newco-gateway/site-custom.yaml", "/dev/rs485-b"))
        self.assertEqual(c["mqtt"]["host"], "new.example")

    def test_quoted_keys_round_trip_loses_nothing(self):
        """local（带引号键 / 值）→ cloud（手工改成 config_source: "cloud"）→ local：除 mqtt 外逐项还原。"""
        (self.etc / "config.yaml").write_text(LOCAL_CFG_Q)
        (self.etc / "site.yaml").write_text("gateway: {id: gw-a}\nbuses: [bus-1]\n")
        r = self.run_sh(self.bundle("c", "gw-a", "cloud"), "--reconfigure")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("bus-1", (self.etc / "site.yaml").read_text())   # 'gw-a' 认成同编号，site.yaml 不被骨架覆盖
        self.assertEqual((self.etc / "config.local.yaml.bak").read_text(), LOCAL_CFG_Q)
        p = self.etc / "config.yaml"
        p.write_text(p.read_text().replace("config_source: cloud", 'config_source: "cloud"'))
        r = self.run_sh(self.bundle("l", "gw-a", "local", host="back.example"), "--reconfigure")
        self.assertEqual(r.returncode, 0, r.stderr)
        want = {**yaml.safe_load(LOCAL_CFG_Q), "mqtt": {"host": "back.example", "port": 8883, "username": "gw-a"}}
        self.assertEqual(self.cfg(), want)
        self.assertEqual(list(self.cfg()), list(want))   # 键顺序也按现场配置
        self.assertIn("bus-1", (self.etc / "site.yaml").read_text())
        self.assertEqual([f.name for f in self.etc.iterdir() if f.name.startswith(".")], [])   # 原子写不留临时文件

    def test_quoted_same_id_local_reinstall(self):
        (self.etc / "config.yaml").write_text(LOCAL_CFG_Q)
        (self.etc / "site.yaml").write_text("gateway: {id: gw-a}\nbuses: [bus-1]\n")
        r = self.run_sh(self.bundle("l", "gw-a", "local"), "--reconfigure")
        self.assertEqual(r.returncode, 0, r.stderr)
        c = self.cfg()
        self.assertEqual((c["site_config"], c["driver"], c["bus_overrides"]), ("/etc/newco-gateway/site-custom.yaml", "sim", {"bus-1": {"port": "/dev/rs485-a"}}))
        self.assertIn("bus-1", (self.etc / "site.yaml").read_text())

    def test_quoted_cloud_to_local_without_reconfigure_blocked(self):
        cur = 'gateway_id: "gw-a"\nsite: st-1\nconfig_source: "cloud"   # 手工改过\ntenant: t1\n'
        (self.etc / "config.yaml").write_text(cur)
        (self.etc / "config.local.yaml.bak").write_text(LOCAL_CFG_Q)
        r = self.run_sh(self.bundle("l", "gw-a", "local"))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("--reconfigure", r.stderr)
        self.assertEqual((self.etc / "config.yaml").read_text(), cur)
        r = self.run_sh(self.bundle("l2", "gw-a", "local"), "--reconfigure")   # 带上就从本机备份恢复
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.cfg()["site_config"], "/etc/newco-gateway/site-custom.yaml")

    def test_broken_yaml_refuses(self):
        (self.etc / "config.yaml").write_text("gateway_id: [gw-a\n")
        r = self.run_sh(self.bundle("l", "gw-a", "local"), "--reconfigure")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("不是合法 YAML", r.stderr)
        self.assertEqual((self.etc / "config.yaml").read_text(), "gateway_id: [gw-a\n")

    def test_generated_config_loads_in_gateway(self):
        """真开通包 + 可加载的站点（config/site-lab.yaml）：每一步生成的 config.yaml 都过 load_config()，本机模式再过 build_site()。"""
        from newco.gateway import build_site, load_config
        site = ROOT / "config/site-lab.yaml"
        gw = yaml.safe_load(site.read_text())["gateway"]
        local = f"gateway_id: '{gw['id']}'\n\"site\": {gw['site']}\n\"site_config\": {site}\ndriver: sim\nrtu:\n  port: /dev/rs485-b\nmqtt:\n  host: old.example\n"
        (self.etc / "config.yaml").write_text(local)
        p = str(self.etc / "config.yaml")
        self.assertEqual(build_site(load_config(p)).gateway["id"], gw["id"])
        r = self.run_sh(self.bundle("c", gw["id"], "cloud", site=gw["site"]), "--reconfigure")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(load_config(p)["config_source"], "cloud")
        r = self.run_sh(self.bundle("l", gw["id"], "local", host="back.example", site=gw["site"]), "--reconfigure")
        self.assertEqual(r.returncode, 0, r.stderr)
        c = load_config(p)
        self.assertEqual((c["config_source"], c["mqtt"]["host"], c["rtu"]["port"]), ("local", "back.example", "/dev/rs485-b"))
        s = build_site(c)
        self.assertEqual((s.gateway["id"], s.data_source), (gw["id"], "simulated"))
        self.assertTrue(s.devices)

    def test_fresh_install_uses_bundle(self):
        b = self.bundle("c", "gw-a", "cloud")
        r = self.run_sh(b)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.etc / "config.yaml").read_text(), (b / "config.yaml").read_text())
        self.assertEqual((self.etc / "site.yaml").read_text(), (b / "site.yaml").read_text())


class GwinstallCfgTest(unittest.TestCase):
    def run_py(self, *a):
        return subprocess.run([sys.executable, "-I", str(CFGPY), *map(str, a)], capture_output=True, text=True, timeout=30)

    def test_get_and_merge(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "b.yaml").write_text(LOCAL_CFG_Q + 'config_source: "cloud"\ntenant: t1\n')
            (d / "n.yaml").write_text("gateway_id: gw-a\nsite: st-2\nmqtt: {host: n}\nsite_config: /x\n")
            self.assertEqual(self.run_py("get", d / "b.yaml", "gateway_id").stdout, "gw-a\n")
            self.assertEqual(self.run_py("get", d / "b.yaml", "config_source").stdout, "cloud\n")
            self.assertEqual(self.run_py("get", d / "b.yaml", "site_config").stdout, "/etc/newco-gateway/site-custom.yaml\n")
            self.assertEqual(self.run_py("get", d / "none.yaml", "gateway_id").stdout, "\n")
            self.assertEqual(self.run_py("get", d / "b.yaml", "rtu").returncode, 2)
            r = self.run_py("merge", d / "n.yaml", d / "b.yaml", d / "o.yaml")
            self.assertEqual(r.returncode, 0, r.stderr)
            o, b = yaml.safe_load((d / "o.yaml").read_text()), yaml.safe_load(LOCAL_CFG_Q)
            self.assertEqual(o, {**b, "site": "st-2", "mqtt": {"host": "n"}})
            (d / "bad.yaml").write_text(": : :\n")
            r = self.run_py("merge", d / "n.yaml", d / "bad.yaml", d / "o2.yaml")
            self.assertEqual(r.returncode, 2)
            self.assertFalse((d / "o2.yaml").exists())
            self.assertEqual(sorted(f.name for f in d.iterdir()), ["b.yaml", "bad.yaml", "n.yaml", "o.yaml"])


class ComposePubkeyTest(unittest.TestCase):
    def test_api_mounts_public_key_only(self):
        svc = yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]
        api, cd = svc["api"], svc["configd"]
        self.assertEqual(api["environment"]["CONFIGD_PUBLIC_KEY_FILE"], "/run/secrets/configd-signing.pub")
        vols = [v for v in api["volumes"] if isinstance(v, str)]
        pub = [v for v in vols if v.endswith(":/run/secrets/configd-signing.pub:ro")]
        self.assertEqual(len(pub), 1, vols)
        self.assertIn("./secrets/", pub[0])   # 和 configd 私钥同目录
        self.assertFalse(any("signing.key" in v for v in vols), vols)   # 私钥不进 api
        self.assertFalse(any("SIGNING_KEY" in k for k in api["environment"]))
        self.assertTrue(any("./secrets/configd-signing.key" in v for v in cd["volumes"] if isinstance(v, str)))


class PubkeyParseTest(unittest.TestCase):
    def test_pem_and_invalid(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

        from newco import api_admin_gateways as AG
        from newco.cfgcheck import parse_public_key
        pk = Ed25519PrivateKey.generate().public_key()
        b64 = base64.b64encode(pk.public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()
        pem = pk.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
        self.assertEqual(parse_public_key(pem), b64)
        self.assertEqual(parse_public_key(pem.decode() + "\n"), b64)
        for bad in (b"", b"not a key", base64.b64encode(b"x" * 16), b"kid=zz public=" + b64.encode(),
                    b"-----BEGIN PUBLIC KEY-----\nAAAA\n-----END PUBLIC KEY-----\n", "公钥".encode()):
            with self.assertRaises(ValueError, msg=bad):
                parse_public_key(bad)
        with tempfile.TemporaryDirectory() as d:
            Path(d, "pub").write_bytes(pem)
            with mock.patch.dict(os.environ, {"CONFIGD_PUBLIC_KEY_FILE": f"{d}/pub"}):
                self.assertTrue(AG.platform_pubkey().endswith(f"public={b64}\n"))
            Path(d, "bad").write_text("garbage\n")
            with mock.patch.dict(os.environ, {"CONFIGD_PUBLIC_KEY_FILE": f"{d}/bad"}):
                self.assertIsNone(AG.platform_pubkey())
            with mock.patch.dict(os.environ, {"CONFIGD_PUBLIC_KEY_FILE": d}):   # 公钥文件没生成、docker 建了空目录
                self.assertIsNone(AG.platform_pubkey())


if __name__ == "__main__":
    unittest.main()


class BundleZipCleanupTest(InstallBundleConfigTest):
    """开通包 zip：解到临时目录（结束必清），装成功删 zip；--keep-bundle / 符号链接保留；失败不删 zip；解压目录不删。"""

    def setUp(self):
        super().setUp()
        self.tmp = self.d / "tmp"
        self.tmp.mkdir()

    def run_sh(self, b, *extra):
        env = {**ENV, "TMPDIR": str(self.tmp), "HOME": str(self.d)}   # zip 在 HOME 下 = 默认可写位置
        env.pop("SUDO_USER", None)
        return subprocess.run(["sh", str(SH), "--bundle", str(b), "--dry-run-config", str(self.etc), *extra],
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30, env=env)

    def zip(self, gw="gw-a", broken=False):
        import zipfile
        b = self.bundle("z", gw, "cloud")
        if broken:
            (b / "config.yaml").write_text("gateway_id: [\n")
        z = self.d / "bundle.zip"
        with zipfile.ZipFile(z, "w") as f:
            for n in ("config.yaml", "site.yaml", "mqtt-password"):
                f.write(b / n, f"{gw}/{n}")
            f.writestr("../evil", "x")
        return z

    def test_success_deletes_zip_and_tmp(self):
        z = self.zip()
        r = self.run_sh(z)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("删除开通包", r.stdout)
        self.assertFalse(z.exists())
        self.assertEqual(self.cfg()["gateway_id"], "gw-a")
        self.assertEqual(list(self.tmp.iterdir()), [])
        self.assertFalse((self.d / "evil").exists())

    def test_keep_bundle(self):
        z = self.zip()
        r = self.run_sh(z, "--keep-bundle")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(z.exists())
        self.assertIn("--keep-bundle", r.stderr)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_symlink_kept(self):
        z = self.zip()
        ln = self.d / "link.zip"
        ln.symlink_to(z)
        r = self.run_sh(ln)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(z.exists() and ln.exists())
        self.assertIn("保留不删", r.stderr)

    def test_failure_keeps_zip_cleans_tmp(self):
        z = self.zip(broken=True)
        r = self.run_sh(z)
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(z.exists())
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_dir_bundle_not_deleted(self):
        b = self.bundle("c", "gw-a", "cloud")
        r = self.run_sh(b)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(b.exists())
        self.assertIn("手动删除", r.stderr)


GW_BASE_ACL = "user gw-local\ntopic read lora/+/uplink\nuser ug65-lab-01\ntopic write lora/ug65-lab-01/uplink\n"
# 实验台网关的样子：老版 install.sh 写的两段里手工加了真 UG65 的规则
GW_SITE_ACL = ("user gw-local\ntopic read lora/+/uplink\n# 真 UG65\ntopic read lab/lora/#\n"
               "user ug65-lab-01\ntopic write lora/ug65-lab-01/uplink\n\nuser ug65\ntopic readwrite lab/lora/#\n")
# CI 没有 mosquitto_passwd 时的替身：只认 -b 文件 账号 密码，文件不存在报错；和真的一样，读到不是「账号:哈希」的行就不往下读了
FAKE_PASSWD = """#!/bin/sh
[ "$1" = -b ] && [ -f "$2" ] || { echo "Error: Unable to open file" >&2; exit 1; }
awk '!/^[^#:]+:/ {exit} {print}' "$2" | grep -v "^$3:" > "$2.t"; echo "$3:hash-of-$4" >> "$2.t"; cat "$2.t" > "$2"; rm "$2.t"
"""


@unittest.skipIf(os.geteuid() == 0, "root 下不跑安装脚本")
class LocalMosquittoTest(unittest.TestCase):
    """重跑 install.sh 不丢现场加的 mosquitto 规则和账号（--dry-run-mosquitto：临时目录当 /etc/mosquitto）。"""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name) / "mosq"
        self.d.mkdir()
        self.acl, self.local, self.pw = (self.d / n for n in ("newco.acl", "newco-local.acl", "newco.passwd"))
        self.env = dict(ENV)
        if not shutil.which("mosquitto_passwd"):
            b = Path(d.name) / "bin"
            b.mkdir()
            (b / "mosquitto_passwd").write_text(FAKE_PASSWD)
            (b / "mosquitto_passwd").chmod(0o755)
            self.env["PATH"] = f"{self.env['PATH']}{os.pathsep}{b}"

    def run_sh(self, local_pw="pw1", ok=True):
        r = subprocess.run(["sh", str(SH), "--dry-run-mosquitto", str(self.d)], capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL, env={**self.env, "TEST_LOCAL_PW": local_pw, "TEST_UG65_PW": "pw2"})
        self.assertEqual(r.returncode == 0, ok, r.stdout + r.stderr)
        return r

    def rules(self, p=None):
        return {(u, *x) for u, x, _, _ in gwinstall_cfg.acl_rules((p or self.acl).read_text())[0]}

    BASE = {("gw-local", "topic", "read", "lora/+/uplink"), ("ug65-lab-01", "topic", "write", "lora/ug65-lab-01/uplink")}
    SITE = {("gw-local", "topic", "read", "lab/lora/#"), ("ug65", "topic", "readwrite", "lab/lora/#")}

    def users(self):
        return {x.split(":")[0]: x for x in self.pw.read_text().splitlines()}

    def baks(self):
        return sorted(self.d.glob("*.bak.*"))

    def test_fresh_then_rerun_is_noop(self):
        self.assertIn("mchanged=1", self.run_sh().stdout)
        self.assertEqual(self.rules(), self.BASE)
        self.assertEqual(set(self.users()), {"gw-local", "ug65-lab-01"})
        before = {p.name: p.read_bytes() for p in self.d.iterdir() if p.is_file()}
        r = self.run_sh()
        self.assertIn("mchanged=0", r.stdout)
        self.assertEqual(r.stderr, "")
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.d.iterdir() if p.is_file()})
        for p in (self.acl, self.local, self.pw):
            self.assertEqual(p.stat().st_mode & 0o777, 0o600, p)

    def test_old_layout_without_site_rules(self):
        self.acl.write_text(GW_BASE_ACL)
        self.assertEqual(self.run_sh().stderr, "")
        self.assertEqual((self.rules(), self.rules(self.local), self.baks()), (self.BASE, set(), []))

    def test_site_rules_and_accounts_survive(self):
        self.acl.write_text(GW_SITE_ACL)
        self.pw.write_text("gw-local:old\nug65:site-hash")      # 末行没换行，也不能和新账号连成一行
        r = self.run_sh()
        self.assertIn("2 条现场加的规则", r.stderr)
        self.assertEqual(self.rules(), self.BASE | self.SITE)
        self.assertEqual(self.rules(self.local), self.SITE)
        self.assertIn("# 真 UG65\ntopic read lab/lora/#", self.local.read_text())
        self.assertEqual([p.read_text() for p in self.baks()], [GW_SITE_ACL])
        u = self.users()
        self.assertEqual(set(u), {"gw-local", "ug65", "ug65-lab-01"})
        self.assertEqual(u["ug65"], "ug65:site-hash")
        self.assertNotEqual(u["gw-local"], "gw-local:old")
        for pw, changed in (("pw1", 0), ("pw9", 1)):             # 再跑、换密码：现场的都还在
            self.assertIn(f"mchanged={changed}", self.run_sh(pw).stdout)
            self.assertEqual(self.rules(), self.BASE | self.SITE)
            self.assertEqual(self.users()["ug65"], "ug65:site-hash")

    def test_edit_generated_file_then_rerun(self):
        self.run_sh()
        self.acl.write_text(self.acl.read_text() + "user ug65\ntopic readwrite lab/lora/#\n")
        self.run_sh()
        self.assertEqual(self.rules(self.local), {("ug65", "topic", "readwrite", "lab/lora/#")})
        self.local.write_text("")                                # 在现场文件里删掉的规则不会自己回来
        self.assertIn("mchanged=1", self.run_sh().stdout)
        self.assertEqual(self.rules(), self.BASE)

    def test_local_file_deleted_by_mistake(self):
        self.acl.write_text(GW_SITE_ACL)
        self.run_sh()
        self.local.unlink()
        self.run_sh()
        self.assertEqual(self.rules(), self.BASE | self.SITE)

    def test_anonymous_and_pattern_stay_global(self):
        self.acl.write_text("topic read pub/#\n" + GW_BASE_ACL + "pattern write dev/%u/up\ntopic lab/x\ntopic lab/x y\nnonsense\ntopic read lost/#\npattern read all/%c\n")
        r = self.run_sh()
        for x in ("第 8 行 topic lab/x y", "nonsense", "topic read lost/#"):
            self.assertIn(x, r.stderr)
        self.assertEqual(self.rules(), self.BASE | {(None, "topic", "read", "pub/#"), (None, "pattern", "write", "dev/%u/up"), (None, "pattern", "read", "all/%c"),
                                                    ("ug65-lab-01", "topic", "readwrite", "lab/x")})

    def test_bad_user_line_does_not_widen_other_account(self):
        """Opus 第 1 轮必须修 2：user 写错，下面的规则不能算到上一个账号头上。"""
        for bad in ("User ug65", "username ug65", "user"):
            self.local.unlink(missing_ok=True)
            self.acl.write_text(GW_BASE_ACL + bad + "\ntopic readwrite #\nuser ok\ntopic read a\n")
            self.assertIn("topic readwrite #", self.run_sh().stderr)
            self.assertEqual(self.rules(), self.BASE | {("ok", "topic", "read", "a")}, bad)

    def test_revoked_rule_stays_revoked(self):
        """Codex 第 1 轮必须修 1：在现场文件里撤掉一条，同时有人直接改了生成的文件，撤掉的不能回来。"""
        self.acl.write_text(GW_SITE_ACL)
        self.run_sh()
        self.local.write_text("user ug65\ntopic readwrite lab/lora/#\n")      # 撤掉 gw-local 的那条
        self.acl.write_text(self.acl.read_text() + "user ug65\ntopic write new/#\n")
        self.run_sh()
        self.assertEqual(self.rules(), self.BASE | {("ug65", "topic", "readwrite", "lab/lora/#"), ("ug65", "topic", "write", "new/#")})

    def test_bad_local_file_refused_before_any_change(self):
        """Codex 第 1 轮必须修 2：现场文件写错，报错停下，正在用的文件不动。"""
        self.acl.write_text(GW_SITE_ACL)
        self.run_sh()
        before = self.acl.read_bytes(), self.pw.read_bytes()
        for bad in ("nonsense", "topic red lab/#", "topic Read a", "topic read a/#/b", "topic read a+", "topic", "user"):
            self.local.write_text(f"user ug65\n{bad}\n")
            self.assertIn("第 2 行", self.run_sh("pw9", ok=False).stderr)
            self.assertEqual((self.acl.read_bytes(), self.pw.read_bytes()), before, bad)

    def test_passwd_with_comment_keeps_site_account(self):
        """Opus 第 1 轮必须修 1：mosquitto_passwd 读到注释 / 空行就停，现场的行不能经过它。"""
        for order in ("site_first", "site_last"):
            with self.subTest(order):
                self.run_sh("pw1")
                own = "".join(x + "\n" for x in self.pw.read_text().splitlines() if x.startswith(("gw-local:", "ug65-lab-01:")))
                site = "# 现场账号\n\nug65:site-hash\n"
                self.pw.write_text(site + own if order == "site_first" else own + site)
                old = self.users()["gw-local"]
                self.run_sh("pw9")
                self.assertEqual(self.users().get("ug65"), "ug65:site-hash")
                self.assertNotEqual(self.users()["gw-local"], old)
                self.assertIn("# 现场账号", self.pw.read_text())

    @unittest.skipUnless(shutil.which("mosquitto", path=BROKER_PATH), "没有 mosquitto")
    def test_parser_agrees_with_broker(self):
        """解析器说看不懂的，真 mosquitto 也不认；说看得懂的，它也认。"""
        import time
        for line in ("topic a", "topic read a b", "topic  read   a/+/#", "topic deny a", "pattern read x/%c", "user a b", "# x", "topic a b", "topic Read a",
                     "topic read a/#/b", "topic a+", "topic", "user", "User x", "nonsense", "topic\tread a",
                     "  topic a", "\ttopic a", "  # x", "\t# x", "\u3000topic a", "topic a\u3000", "topic a \t", "topic a\r", "topic a\x0btopic b", "topic a\rnonsense",
                     "\t", "  ", "\u3000", "topic a\u2028nonsense"):
            (self.d / "t.acl").write_text(f"user u\n{line}\n")
            (self.d / "t.acl").chmod(0o600)
            (self.d / "t.conf").write_text(f"listener 0 {self.d}/s\nallow_anonymous true\nacl_file {self.d}/t.acl\n")
            p = subprocess.Popen([shutil.which("mosquitto", path=BROKER_PATH), "-c", str(self.d / "t.conf")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(0.4)
            ok = p.poll() is None
            p.terminate()
            p.wait(10)
            self.assertEqual(gwinstall_cfg.acl_rules(f"user u\n{line}\n")[1] == [], ok, line)

    def test_indented_lines_refused(self):
        self.run_sh()
        before = self.acl.read_bytes()
        for bad in ("  # 真 UG65", "\t# 真 UG65", "\ttopic readwrite lab/#", "\u3000topic readwrite lab/#"):
            with self.subTest(bad):
                self.local.write_text(f"user ug65\n{bad}\n")
                self.assertIn("第 2 行", self.run_sh(ok=False).stderr)
                self.assertEqual(self.acl.read_bytes(), before)

    def test_missing_passwd_warns(self):
        self.run_sh()
        self.pw.unlink()
        self.assertIn("要重新添加", self.run_sh().stderr)
        self.assertEqual(set(self.users()), {"gw-local", "ug65-lab-01"})

    @unittest.skipUnless(shutil.which("mosquitto", path=BROKER_PATH) and shutil.which("mosquitto_passwd"), "没有 mosquitto")
    def test_real_broker_accumulates_sections(self):
        """真 mosquitto：同一个 user 分两段写，两段的规则都生效；没授权的主题收不到。"""
        import socket
        import time

        import paho.mqtt.client as mqtt
        self.acl.write_text(GW_SITE_ACL)
        self.run_sh()
        subprocess.run(["mosquitto_passwd", "-b", str(self.pw), "ug65", "site"], check=True, capture_output=True)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        conf = self.d / "t.conf"
        conf.write_text(f"listener {port} 127.0.0.1\nallow_anonymous false\npassword_file {self.pw}\nacl_file {self.acl}\n")
        p = subprocess.Popen([shutil.which("mosquitto", path=BROKER_PATH), "-c", str(conf)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(p.wait, 10)
        self.addCleanup(p.terminate)

        def client(user, pw):
            c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
            c.username_pw_set(user, pw)
            for _ in range(50):
                try:
                    c.connect("127.0.0.1", port)
                    break
                except OSError:
                    time.sleep(0.1)
            c.loop_start()
            self.addCleanup(c.loop_stop)
            self.addCleanup(c.disconnect)
            return c
        got = []
        sub = client("gw-local", "pw1")
        sub.on_message = lambda c, u, m: got.append(m.topic)
        time.sleep(0.5)
        sub.subscribe("#", 1)
        time.sleep(0.5)
        site, sim = client("ug65", "site"), client("ug65-lab-01", "pw2")
        time.sleep(0.5)
        site.publish("lab/lora/up", b"1", 1)
        site.publish("lora/ug65-lab-01/uplink", b"no", 1)   # ug65 没有这个主题
        sim.publish("lora/ug65-lab-01/uplink", b"1", 1)
        sim.publish("lab/lora/up2", b"no", 1)               # 模拟账号没有这个主题
        for _ in range(50):
            if len(set(got)) >= 2:
                break
            time.sleep(0.1)
        time.sleep(0.5)
        self.assertEqual(set(got), {"lab/lora/up", "lora/ug65-lab-01/uplink"})


class NtpServersTest(unittest.TestCase):
    def run_cfg(self, body):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.yaml"
            p.write_text(body)
            return subprocess.run([sys.executable, "-I", str(CFGPY), "ntp", str(p)], capture_output=True, text=True, timeout=30)

    def test_keep_preserves_local_ntp(self):
        # cloud 重装：开通包没写 ntp_servers → 保留本机原值；包里写了 → 用包的
        import yaml
        with tempfile.TemporaryDirectory() as d:
            new, cur, out = Path(d) / "new.yaml", Path(d) / "cur.yaml", Path(d) / "out.yaml"
            cur.write_text("gateway_id: gw-a\nntp_servers: [192.168.1.1]\ndriver: modbus\n")
            for body, want in (("gateway_id: gw-a\nconfig_source: cloud\n", ["192.168.1.1"]),
                               ("gateway_id: gw-a\nntp_servers: [ntp.aliyun.com]\n", ["ntp.aliyun.com"])):
                new.write_text(body)
                r = subprocess.run([sys.executable, "-I", str(CFGPY), "keep", str(new), str(cur), str(out), "driver", "site_config"],
                                   capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 0, r.stderr)
                got = yaml.safe_load(out.read_text())
                self.assertEqual(got["ntp_servers"], want)
                self.assertNotIn("driver", got)   # 包里没写 driver → 仍不带（原规则不变）

    def test_ntp_servers(self):
        r = self.run_cfg("gateway_id: gw-a\nntp_servers: [ntp.aliyun.com, 192.168.1.1]\n")
        self.assertEqual((r.returncode, r.stdout.split()), (0, ["ntp.aliyun.com", "192.168.1.1"]))
        r = self.run_cfg("gateway_id: gw-a\n")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, ""))
        for bad in ("ntp_servers: ntp.aliyun.com\n", "ntp_servers: ['a b']\n", "ntp_servers: []\n", "ntp_servers: ['x;rm']\n"):
            self.assertEqual(self.run_cfg(bad).returncode, 2, bad)
