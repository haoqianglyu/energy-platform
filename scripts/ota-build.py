#!/usr/bin/env python3
"""打网关升级包：scripts/ota-build.py --out DIR [--commit SHA] [--wheels 缓存目录] [--target aarch64:3.13 ...]

一个「架构 + Python 小版本」一个包，内容就是网关上一个槽位目录。程序从 git 提交里取（不看工作区），依赖按 requirements-gateway.lock
下载轮子、核对 sha256 后直接解开，不编译、不运行 pip，所以在哪台机器上都能打两种架构的包。
同一个提交打出来的 tar 字节完全一样（tar_sha256）；gzip 的结果随 zlib 实现可能不同，核对可重复性用 tar_sha256。
DIR 里另写 artifacts.json：发布清单里由打包决定的那部分字段，签名在别处做。
"""
from __future__ import annotations

import argparse
import ast
import gzip
import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from newco.ota.package import _member_path, check_package, dump_info, dump_list, unpack  # noqa: E402
from newco.ota.state import FORMAT  # noqa: E402
from newco.ota.verify import MAX_PKG, VERSION_RE  # noqa: E402

NAME, BASE_LAYOUT = "newco-gateway", 1
TARGETS = ("aarch64:3.13", "x86_64:3.13")
LIST, LOCK = "deploy/gateway/ota-modules.txt", "requirements-gateway.lock"
BINS = ("gateway", "ota", "sim-lab")


def lines(text: str) -> list[str]:
    return [s for s in (x.strip() for x in text.splitlines()) if s and not s.startswith("#")]


class Commit:
    def __init__(self, rev: str, repo: Path = ROOT):
        self.repo = repo
        self.sha = self._git("rev-parse", "--verify", f"{rev}^{{commit}}").decode().strip()
        self.time = int(self._git("log", "-1", "--format=%ct", self.sha))

    def _git(self, *args: str) -> bytes:
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, stdout=subprocess.PIPE).stdout

    def read(self, path: str) -> bytes:
        return self._git("cat-file", "blob", f"{self.sha}:{path}")


def constants(source: bytes, *names: str) -> dict:
    """源码里模块级的常量赋值（a = 1 或 a, b = 1, 2），不执行代码。"""
    got = {}
    for n in ast.parse(source).body:
        if isinstance(n, ast.Assign) and len(n.targets) == 1:
            t = n.targets[0]
            keys = [getattr(e, "id", "") for e in (t.elts if isinstance(t, ast.Tuple) else [t])]
            if set(keys) & set(names):
                v = ast.literal_eval(n.value)
                got.update(zip(keys, v if isinstance(t, ast.Tuple) else [v]))
    if miss := set(names) - set(got):
        raise SystemExit(f"源码里没找到 {sorted(miss)}")
    return {k: got[k] for k in names}


# ---------------------------------------------------------------- 依赖
def locked(text: str, arch: str, python: str) -> list[tuple[str, str]]:
    """这个架构和 Python 要的轮子：[(sha256, 地址)]。"""
    rows = [x.split() for x in lines(text)]
    return [(sha, url) for a, p, sha, url in rows if a in (arch, "any") and p in (python, "any")]


def wheel(sha: str, url: str, cache: Path) -> bytes:
    f = cache / url.rsplit("/", 1)[1]
    if not f.is_file():
        if not url.startswith("https://"):
            raise SystemExit(f"只从 https 下载：{url}")
        with urllib.request.urlopen(url, timeout=60) as r:
            f.write_bytes(r.read(MAX_PKG + 1))
    data = f.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        f.unlink()
        raise SystemExit(f"{f.name} 的 sha256 和 {LOCK} 不一致，已删掉")
    return data


def wheel_files(data: bytes) -> dict[str, bytes]:
    """轮子解到 deps/ 的文件。*.data/ 里只要 purelib / platlib，命令行小工具、头文件不要。"""
    out = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for i in z.infolist():
            if i.is_dir():
                continue
            parts = _member_path(i.filename).parts
            if parts[0].endswith(".data"):
                if parts[1] not in ("purelib", "platlib"):
                    continue
                parts = parts[2:]
            out["deps/" + "/".join(parts)] = z.read(i)
    return out


def glibc_of(urls: list[str]) -> str:
    """依赖里要求最高的 glibc。轮子名字里列了几个标签的，满足最低那个就能用。"""
    need = [(2, 17)]
    for u in urls:
        tags = [(int(a), int(b)) for a, b in re.findall(r"manylinux_(\d+)_(\d+)_", u)]
        if "manylinux" in u and not tags:
            raise SystemExit(f"看不出要哪个 glibc：{u}")
        need += [min(tags)] if tags else []
    return "{}.{}".format(*max(need))


# ---------------------------------------------------------------- 打包
def make_tar(files: dict[str, bytes], mtime: int) -> bytes:
    """按路径排序，时间取提交时间，属主 0，权限只有 0644 / 0755。只放文件，不放目录项。"""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as t:
        for name in sorted(files):
            i = tarfile.TarInfo(name)
            i.size, i.mtime, i.mode = len(files[name]), mtime, 0o755 if name.startswith("bin/") else 0o644
            t.addfile(i, io.BytesIO(files[name]))
    return buf.getvalue()


def make_gz(tar: bytes, mtime: int) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, compresslevel=9, mtime=mtime) as g:
        g.write(tar)
    return buf.getvalue()


def describe(c: Commit) -> dict:
    """发布清单里每个包都一样的那几项。"""
    ver = constants(c.read("newco/gateway.py"), "VERSION")["VERSION"]
    if not VERSION_RE.fullmatch(ver):
        raise SystemExit(f"newco/gateway.py 的 VERSION 要三段数字：{ver!r}")
    b = constants(c.read("newco/buffer.py"), "FORMAT", "READS")
    return {"name": NAME, "version": ver, "git": c.sha, "base_layout": BASE_LAYOUT,
            "buffer_format": {"writes": b["FORMAT"], "reads": list(b["READS"])}}


def build(c: Commit, arch: str, python: str, out: Path, cache: Path) -> dict:
    rel = describe(c)
    wheels = locked(c.read(LOCK).decode(), arch, python)
    glibc = glibc_of([u for _, u in wheels])
    files = {f"bin/{b}": c.read(f"deploy/gateway/bin/{b}") for b in BINS}
    files |= {f"app/{p}": c.read(p) for p in lines(c.read(LIST).decode())}
    for sha, url in wheels:
        got = wheel_files(wheel(sha, url, cache))
        if clash := files.keys() & got.keys():
            raise SystemExit(f"两个轮子有同名文件：{sorted(clash)[:3]}")
        files |= got
    files["META/package.json"] = dump_info(**rel, arch=arch, python=python, glibc=glibc, state_format=FORMAT).encode()
    files["META/files.sha256"] = "".join(f"{hashlib.sha256(files[f]).hexdigest()}  {f}\n" for f in sorted(files)).encode()
    tar = make_tar(files, c.time)
    gz = make_gz(tar, c.time)
    if len(gz) > MAX_PKG:
        raise SystemExit(f"包 {len(gz)} 字节，超过网关接受的上限 {MAX_PKG}")
    art = {"arch": arch, "python": python, "glibc": glibc, "file": f"{NAME}-{rel['version']}-{arch}-py{python.replace('.', '')}.tar.gz",
           "size": len(gz), "sha256": hashlib.sha256(gz).hexdigest(), "tar_sha256": hashlib.sha256(tar).hexdigest()}
    pkg = out / art["file"]
    pkg.write_bytes(gz)
    with tempfile.TemporaryDirectory() as t:         # 用网关上的代码解一遍、核对一遍，打出来就装不了的不交付
        slot = Path(t) / "slot"
        unpack(pkg, slot)
        check_package(slot, art, rel)
        assert dump_list(slot) == (slot / "META/files.sha256").read_text()
    return art


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--commit", default="HEAD")
    ap.add_argument("--wheels", type=Path, help="轮子缓存目录，缺省用临时目录")
    ap.add_argument("--target", action="append", help=f"架构:Python，可重复；缺省 {' '.join(TARGETS)}")
    ap.add_argument("--version", help="要求 VERSION 等于它（打标签发布时用），不等就失败")
    a = ap.parse_args(argv)
    c = Commit(a.commit)
    rel = describe(c)
    if a.version and a.version != rel["version"]:
        raise SystemExit(f"标签是 {a.version}，程序里的 VERSION 是 {rel['version']}")
    a.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        cache = a.wheels or Path(tmp)
        cache.mkdir(parents=True, exist_ok=True)
        arts = [build(c, *t.split(":"), a.out, cache) for t in a.target or TARGETS]
    (a.out / "artifacts.json").write_text(json.dumps({**rel, "artifacts": arts}, indent=1) + "\n")
    for x in arts:
        print(f"{x['file']}  {x['size'] / 1e6:.1f} MB  glibc {x['glibc']}  tar {x['tar_sha256'][:16]}")


if __name__ == "__main__":
    main()
