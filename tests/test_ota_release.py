"""发布脚本：钥匙不落明文、CI 的包和本机重打的不一样就不签、签出来的清单网关和平台认。不联网，用假仓库和假轮子。"""
import argparse
import base64
import datetime as dt
import gzip
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import test_ota_build as TB  # noqa: E402
from newco.ota.verify import Rejected, verify_release  # noqa: E402

_spec = importlib.util.spec_from_file_location("ota_release", ROOT / "scripts/ota-release.py")
R = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(R)


class Pipe(io.StringIO):
    def isatty(self):
        return False


class KeyTest(unittest.TestCase):
    def test_keygen(self):
        with tempfile.TemporaryDirectory() as t:
            out, seen = Path(t) / "k.age", {}

            def age(cmd, input):
                seen.update(cmd=cmd, raw=input)
                out.write_text("密文")
                return mock.Mock(returncode=0)
            pub = R.keygen(out, run=age)
            self.assertEqual(seen["cmd"], ["age", "-p", "-a", "-o", str(out)])
            self.assertEqual(R.public(R.read_key(Pipe(seen["raw"].decode()))), pub)
            self.assertEqual([p.name for p in Path(t).iterdir()], ["k.age"])          # 没有别的文件，私钥没落明文
            with self.assertRaisesRegex(SystemExit, "已经有了"):
                R.keygen(out, run=age)
            with self.assertRaisesRegex(SystemExit, "没有加密成功"):
                R.keygen(Path(t) / "x.age", run=lambda *a, **k: mock.Mock(returncode=1))

    def test_bad_input(self):
        for bad in ("", "x", "不是", base64.b64encode(b"short").decode()):
            with self.assertRaisesRegex(SystemExit, "不是发布私钥"):
                R.read_key(Pipe(bad))


class SignTest(TB.FakeRepo):
    def setUp(self):
        super().setUp()
        self.key, self.spare = R.Ed25519PrivateKey.generate(), R.Ed25519PrivateKey.generate()
        self.keys({"seq": 1, "release": [R.public(self.key), R.public(self.spare)]})
        self.ci = self.tmp / "ci"
        self.ci.mkdir()
        self.kit()
        # 假轮子里有一个 aarch64 的，只打这一种
        p = mock.patch.object(R.B, "TARGETS", ("aarch64:3.13",))
        p.start()
        self.addCleanup(p.stop)
        self.art = R.B.build(R.B.Commit("HEAD", self.repo), "aarch64", "3.13", self.ci, self.cache)

    def kit(self):
        for p in R.KIT:
            (self.ci / Path(p).name).write_bytes(self.c.read(p))

    def keys(self, k, tag="gateway-v0.4.1"):
        for p in R.KIT:
            (self.repo / p).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / p).write_text(f"{p}\n")
        (self.repo / "config/ota-release-keys.json").write_text(json.dumps(k))
        self.commit()
        self.git("tag", "-f", tag)
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def sign(self, key=None, **kw):
        a = argparse.Namespace(**{"dir": self.ci, "tag": "gateway-v0.4.1", "rollback_floor": "0.4.0", "min_from": "0.4.0", "wheels": self.cache, **kw})
        with mock.patch("sys.stdout", io.StringIO()):
            return R.sign(a, key or self.key, self.repo).read_text()

    def refuse(self, why, **kw):
        with self.assertRaisesRegex(SystemExit, why):
            self.sign(**kw)
        self.assertFalse(list(self.ci.glob("release-*.json")))

    def test_sign(self):
        text = self.sign()
        rel = verify_release(text, [R.public(self.spare), R.public(self.key)])
        self.assertEqual((rel["version"], rel["git"], rel["artifacts"], rel["keys"]["seq"]), ("0.4.1", self.c.sha, [self.art], 1))
        dt.datetime.strptime(rel["created_at"], "%Y-%m-%dT%H:%M:%SZ")
        with self.assertRaises(Rejected):
            verify_release(text, [R.public(self.spare)])

    def test_gzip_may_differ_content_may_not(self):
        """gzip 随 zlib 版本会不同：清单写 CI 那个文件的哈希。内容差一个字节就不签。"""
        f = self.ci / self.art["file"]
        tar = gzip.decompress(f.read_bytes())
        f.write_bytes(gzip.compress(tar, 1))
        a = verify_release(self.sign(), [R.public(self.key)])["artifacts"][0]
        self.assertEqual((a["sha256"], a["size"]), (R.hashlib.sha256(f.read_bytes()).hexdigest(), f.stat().st_size))
        self.assertNotEqual(a["sha256"], self.art["sha256"])
        (self.ci / "release-0.4.1.json").unlink()
        for bad in (gzip.compress(tar[:-1] + b"x"), gzip.compress(tar) + gzip.compress(b"more"), b"junk"):
            f.write_bytes(bad)
            self.refuse("不一样|解不开")
        f.unlink()
        self.refuse("里没有")

    def test_kit_is_checked(self):
        """装机文件被换掉一个、少一个都不签。"""
        for p in R.KIT:
            f = self.ci / Path(p).name
            with self.subTest(f.name):
                f.write_text("#!/bin/sh\necho changed\n")
                self.refuse(f"{f.name} 和标签提交里的不一样")
                f.unlink()
                self.refuse(f"里没有 {f.name}")
                self.kit()
        self.sign()

    def test_kit_matches_workflow(self):
        """工作流往草稿里挂的装机文件，签名前都要核对。"""
        line = next(x for x in (ROOT / ".github/workflows/ota-release.yml").read_text().splitlines() if x.strip().startswith("cp "))
        self.assertEqual(tuple(line.split()[1:-1]), R.KIT)

    def test_tag_must_be_on_main(self):
        """有人把标签推到没合的提交上，连 CI 的检查也一起改掉：签名前在本机拦。"""
        (self.repo / "newco/buffer.py").write_text("FORMAT, READS = 1, (1,)\n")
        self.commit()
        self.git("tag", "-f", "gateway-v0.4.1")
        R.B.build(R.B.Commit("HEAD", self.repo), "aarch64", "3.13", self.ci, self.cache)
        self.refuse("不在 origin/main 上")
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.refuse("不在 origin/main 上")

    def test_refuse_inputs(self):
        self.refuse("不在清单要带的公钥里", key=R.Ed25519PrivateKey.generate())
        self.refuse("不合规", rollback_floor="0.5.0")
        self.refuse("不合规", min_from="0.4")
        self.refuse("标签要写成", tag="main")
        self.git("tag", "gateway-v0.4.2")
        self.refuse("VERSION 是 0.4.1", tag="gateway-v0.4.2")
        self.keys({"seq": 0, "release": []})
        self.kit()
        (self.ci / self.art["file"]).unlink()
        R.B.build(R.B.Commit("HEAD", self.repo), "aarch64", "3.13", self.ci, self.cache)
        self.refuse("还没有填正式的公钥")


if __name__ == "__main__":
    unittest.main()
