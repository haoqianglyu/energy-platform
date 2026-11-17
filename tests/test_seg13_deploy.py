"""第 13 段 Codex 第 1 轮必修 2 / 3 / 4 与建议：install.sh 开通包换模式门槛、site.yaml 保留，compose 给 api 只挂公钥，公钥解析正反例。
不连库、不要 root（root 下 install.sh 会真的安装，跳过脚本执行用例）。"""
import base64
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
SH = ROOT / "deploy/gateway/install.sh"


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


class InstallBundleConfigTest(unittest.TestCase):
    """用 install.sh --dry-run-config 真跑开通包门槛 + config.yaml / site.yaml 生成（临时目录当 /etc/newco-gateway，不要 root）。"""

    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.d = Path(self._d.name)
        self.etc = self.d / "etc"
        self.etc.mkdir()

    def tearDown(self):
        self._d.cleanup()

    def bundle(self, name, gw, src, host="new.example"):
        b = self.d / name
        b.mkdir()
        cfg = f'gateway_id: "{gw}"\nsite: "st-1"\nsite_config: /etc/newco-gateway/site.yaml\nmqtt:\n  host: {host}\n  port: 8883\n  username: {gw}\n'
        if src == "cloud":
            cfg = f'gateway_id: "{gw}"\nsite: "st-1"\nconfig_source: cloud   # 注释\ntenant: t1\nmqtt:\n  host: {host}\n  port: 8883\n  username: {gw}\n'
        (b / "config.yaml").write_text(cfg)
        (b / "site.yaml").write_text(f"gateway: {{id: {gw}}}\nbuses: []\n")
        (b / "mqtt-password").write_text("x\n")
        return b

    def run_sh(self, b, *extra):
        return subprocess.run(["sh", str(SH), "--bundle", str(b), "--dry-run-config", str(self.etc), *extra],
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30)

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

    def test_fresh_install_uses_bundle(self):
        b = self.bundle("c", "gw-a", "cloud")
        r = self.run_sh(b)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.etc / "config.yaml").read_text(), (b / "config.yaml").read_text())
        self.assertEqual((self.etc / "site.yaml").read_text(), (b / "site.yaml").read_text())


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
