"""打网关升级包：模块清单、依赖锁定、轮子怎么解、可重复。真轮子和两种架构在 CI 的 ota-package 里测，这里不联网。"""
import ast
import gzip
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("ota_build", ROOT / "scripts/ota-build.py")
B = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(B)
LISTED = B.lines((ROOT / B.LIST).read_text())


def whl(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
    return b.getvalue()


class ListTest(unittest.TestCase):
    def test_imports_are_listed(self):
        """清单里的模块 import 的 newco 模块（含函数里才 import 的）都在清单里。"""
        for f in (x for x in LISTED if x.endswith(".py")):
            pkg = Path(f).parent
            for n in ast.walk(ast.parse((ROOT / f).read_text())):
                want = []
                if isinstance(n, ast.ImportFrom) and n.level:
                    base = pkg if n.level == 1 else pkg.parent
                    want = [base / n.module.replace(".", "/")] if n.module else [base / a.name for a in n.names]
                elif isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] == "newco":
                    want = [Path(n.module.replace(".", "/"))]
                elif isinstance(n, ast.Import):
                    want = [Path(a.name.replace(".", "/")) for a in n.names if a.name.startswith("newco.")]
                for w in want:
                    self.assertTrue({f"{w}.py", f"{w}/__init__.py"} & set(LISTED), f"{f} 用到 {w}，{B.LIST} 里没有")

    def test_runs_with_listed_files_only(self):
        with tempfile.TemporaryDirectory() as t:
            for f in LISTED:
                (Path(t) / "app" / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / f, Path(t) / "app" / f)
            shutil.copytree(ROOT / "deploy/gateway/bin", Path(t) / "bin")
            env = {**os.environ, "SIM_FAULTS_PATH": f"{t}/faults.json"}
            r = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {t + '/app'!r}); import newco.gateway, newco.sim_lab, newco.ota.watch"],
                               capture_output=True, text=True, cwd=t)
            self.assertEqual(r.returncode, 0, r.stderr)
            for cmd, rc in (["ota", "selftest"], 0), (["ota", "x"], 2), (["sim-lab", "fault"], 0), (["gateway", "status", "/nonexistent"], 1):
                r = subprocess.run([sys.executable, "-I", "-B", f"{t}/bin/{cmd[0]}", *cmd[1:]], capture_output=True, text=True, cwd=t, env=env)
                self.assertEqual(r.returncode, rc, (cmd, r.stderr))
                self.assertNotIn("ModuleNotFoundError", r.stderr)

    def test_server_code_not_listed(self):
        self.assertFalse([f for f in LISTED if re.search(r"/(api|auth|configd|ingest)", f)])
        self.assertEqual({p.relative_to(ROOT).as_posix() for p in (ROOT / "newco/ota").glob("*.py")}, {f for f in LISTED if f.startswith("newco/ota/")})


class LockTest(unittest.TestCase):
    def test_matches_requirements(self):
        want = {re.sub("[-_]", "-", n.lower()): v for n, v in (x.split("#")[0].strip().split("==") for x in B.lines((ROOT / "requirements-gateway.txt").read_text()))}
        for t in B.TARGETS:
            wheels = B.locked((ROOT / B.LOCK).read_text(), *t.split(":"))
            got = {n.lower().replace("_", "-"): v for n, v in (u.rsplit("/", 1)[1].split("-")[:2] for _, u in wheels)}
            self.assertEqual({k: v for k, v in got.items() if k not in ("cffi", "pycparser")}, want, t)
            self.assertEqual(len(got), len(wheels), t)
            self.assertTrue({"cffi", "pycparser"} <= set(got), t)
            for _, u in wheels:
                self.assertTrue(u.endswith("-any.whl") or t.split(":")[0] in u, u)
            self.assertEqual(B.glibc_of([u for _, u in wheels]), "2.34")

    def test_glibc(self):
        self.assertEqual(B.glibc_of(["x-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl", "y-none-any.whl"]), "2.17")
        self.assertEqual(B.glibc_of(["x-manylinux_2_28_x86_64.whl", "x-manylinux_2_17_x86_64.whl"]), "2.28")
        with self.assertRaises(SystemExit):
            B.glibc_of(["x-manylinux2014_x86_64.whl"])


class FakeRepo(unittest.TestCase):
    """一个小仓库加两个假轮子，test_ota_release 也用。"""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = Path(d.name)
        self.repo, self.cache = self.tmp / "repo", self.tmp / "wheels"
        self.cache.mkdir()
        self.wheels = {"a-1-py3-none-any.whl": whl({"a/__init__.py": "A = 1\n"}), "b-1-cp313-cp313-manylinux_2_28_aarch64.whl": whl({"b.so": "x"})}
        lock = ""
        for n, data in self.wheels.items():
            (self.cache / n).write_bytes(data)
            lock += f"any any {hashlib.sha256(data).hexdigest()} https://example.com/{n}\n"
        for f, text in {B.LIST: "# 说明\nnewco/gateway.py\nnewco/buffer.py\n", B.LOCK: lock, "newco/gateway.py": 'VERSION = "0.4.1"   # x\n',
                        "newco/buffer.py": "FORMAT, READS = 1, (1, 2)\n", "newco/api.py": "x\n", **{f"deploy/gateway/bin/{b}": "x\n" for b in B.BINS}}.items():
            (self.repo / f).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / f).write_text(text)
        self.git("init", "-q")
        self.commit()

    def git(self, *a):
        env = {**os.environ, "GIT_AUTHOR_DATE": "@1700000000 +0800", "GIT_COMMITTER_DATE": "@1700000000 +0800"}
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *a], check=True, env=env, stdout=subprocess.DEVNULL)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "--no-verify", "-m", "x")
        self.c = B.Commit("HEAD", self.repo)

    def build(self, out="out"):
        (self.tmp / out).mkdir(exist_ok=True)
        return B.build(self.c, "aarch64", "3.13", self.tmp / out, self.cache)


class BuildTest(FakeRepo):
    def test_package(self):
        a = self.build()
        (self.repo / "newco/gateway.py").write_text("没提交的改动不进包")
        self.assertEqual(self.build("again"), a)
        raw = (self.tmp / "out" / a["file"]).read_bytes()
        self.assertEqual((a["file"], a["glibc"], a["size"], a["sha256"]), ("newco-gateway-0.4.1-aarch64-py313.tar.gz", "2.28", len(raw), hashlib.sha256(raw).hexdigest()))
        self.assertEqual(hashlib.sha256(gzip.decompress(raw)).hexdigest(), a["tar_sha256"])
        with tarfile.open(fileobj=io.BytesIO(raw)) as t:
            ms = t.getmembers()
            info = json.load(t.extractfile("META/package.json"))
        self.assertEqual([m.name for m in ms], ["META/files.sha256", "META/package.json", "app/newco/buffer.py", "app/newco/gateway.py", "bin/gateway", "bin/ota",
                                                "bin/sim-lab", "deps/a/__init__.py", "deps/b.so"])
        self.assertEqual({(m.uid, m.gid, m.uname, m.mtime, m.isreg()) for m in ms}, {(0, 0, "", 1700000000, True)})
        self.assertEqual({m.name for m in ms if m.mode == 0o755}, {f"bin/{b}" for b in B.BINS})
        self.assertEqual({m.mode for m in ms}, {0o644, 0o755})
        self.assertEqual(info, {"name": "newco-gateway", "version": "0.4.1", "git": self.c.sha, "arch": "aarch64", "python": "3.13", "glibc": "2.28", "base_layout": 1,
                                "buffer_format": {"writes": 1, "reads": [1, 2]}, "state_format": 1})

    def test_tar_bytes_pinned(self):
        """tar 的字节不随 Python 版本变。"""
        got = hashlib.sha256(B.make_tar({"b/" + "长" * 20: b"1", "a": b"2" * 700}, 1700000000)).hexdigest()
        self.assertEqual(got, "44b3144375381b72874ecd1cfcd7c623f17b1cfdab87ac5b69d2c2c6b58402c0")

    def test_wheel(self):
        self.assertEqual(B.wheel_files(whl({"p/m": "1", "p-1.data/scripts/tool": "2", "p-1.data/purelib/q/r": "3", "p-1.data/headers/h": "4"})),
                         {"deps/p/m": b"1", "deps/q/r": b"3"})
        with self.assertRaises(B._member_path.__globals__["Failed"]):
            B.wheel_files(whl({"../x": "1"}))
        n = next(iter(self.wheels))
        (self.cache / n).write_bytes(b"bad")
        with self.assertRaisesRegex(SystemExit, "sha256"):
            self.build()
        self.assertFalse((self.cache / n).exists())

    def test_refuse(self):
        with self.assertRaisesRegex(SystemExit, "VERSION"):
            (self.repo / "newco/gateway.py").write_text('VERSION = "0.4"\n')
            self.commit()
            self.build()
        with self.assertRaisesRegex(SystemExit, "没找到"):
            B.constants(b"X = 1\n", "VERSION")


if __name__ == "__main__":
    unittest.main()
