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


@unittest.skipIf(os.geteuid() == 0, "root 下 install.sh 会真的安装")
class InstallBundleModeTest(unittest.TestCase):
    def run_sh(self, old, new, *extra):
        """old = 本机已有 config.yaml 的 config_source（None = 没装过；"" = 没有这一行 = local）。
        能过门槛的会停在 root 检查（exit 1），被门槛拦下的 exit 2。"""
        with tempfile.TemporaryDirectory() as d:
            b = Path(d, "bundle")
            b.mkdir()
            (b / "config.yaml").write_text(f'gateway_id: "gw-abc123"\nsite: "st-1"\nconfig_source: {new}   # 注释\n')
            (b / "site.yaml").write_text("buses: []\n")
            (b / "mqtt-password").write_text("x\n")
            old_cfg = Path(d, "old.yaml")
            if old is not None:
                old_cfg.write_text('gateway_id: "gw-abc123"\ndriver: sim\n' + (f"config_source: {old}\n" if old else ""))
            env = {**os.environ, "NEWCO_GW_OLD_CONFIG": str(old_cfg)}
            return subprocess.run(["sh", str(SH), "--bundle", str(b), *extra], env=env, capture_output=True, text=True,
                                  stdin=subprocess.DEVNULL, timeout=30)

    def test_mode_change_needs_reconfigure(self):
        for old, new in (("", "cloud"), ("local", "cloud"), ("cloud", "local")):
            r = self.run_sh(old, new)
            self.assertEqual(r.returncode, 2, (old, new, r.stderr))
            self.assertIn("--reconfigure", r.stderr)
            self.assertIn("site.yaml 保留", r.stderr)
            r = self.run_sh(old, new, "--reconfigure")
            self.assertEqual(r.returncode, 1, (old, new, r.stderr))   # 过了门槛，停在 root 检查
            self.assertIn("root", r.stderr)

    def test_same_mode_or_fresh_install_passes(self):
        for old, new in (("", "local"), ("cloud", "cloud"), (None, "cloud"), (None, "local")):
            r = self.run_sh(old, new)
            self.assertEqual(r.returncode, 1, (old, new, r.stderr))
            self.assertIn("root", r.stderr)

    def test_site_yaml_never_replaced(self):
        """开通包的 site.yaml 只在本机没有时才装（--reconfigure 也不换）；driver / site_config 沿用现场值。"""
        text = SH.read_text()
        seg = text[text.index('cp "$BUNDLE/config.yaml" "$CFG.new"'):text.index('if [ ! -f "$CFG" ]; then')]
        self.assertIn('if [ ! -f "$ETC/site.yaml" ]; then', seg)
        self.assertNotIn("RECONFIGURE", seg)
        self.assertIn("for k in driver site_config", seg)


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
