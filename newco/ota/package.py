"""把下载好的包变成一个装好的槽位目录：解包 → 落盘 → 逐个文件核对 → 编 pyc → 写完成标记。

包的 sha256 在这之前已经和签过名的清单核对过，所以这里防的是打包出错、磁盘写坏和万一的越界路径，不是恶意内容。
"""
from __future__ import annotations

import errno
import gzip
import hashlib
import json
import logging
import os
import stat
import subprocess
import sys
import tarfile
import zlib
from pathlib import Path, PurePosixPath

from .state import write_file
from .trust import write_atomic
from .verify import loads

log = logging.getLogger("ota")

MAX_BYTES, MAX_FILES = 200 * 1024 * 1024, 20000
OURS = ("META/release.json", ".complete", ".complete.tmp")       # 装完由我们写；包里自带的话，没核对完就会被当成装好了
NOT_IN_LIST = ("META/files.sha256", *OURS)
# 这些系统错误是包的内容引起的，不是机器的问题（gzip 的 BadGzipFile 是没有错误号的 OSError）
BAD_ERRNO = (None, errno.EEXIST, errno.ENOTDIR, errno.EISDIR, errno.ENAMETOOLONG, errno.EINVAL, errno.EILSEQ)


class Failed(Exception):
    """这次安装做不成：reason 是给平台看的固定代码。"""

    def __init__(self, reason: str, msg: str):
        super().__init__(msg)
        self.reason = reason


# ---------------------------------------------------------------- 解包和核对
class _Capped:
    """解压流，读出来的总量封顶（连 tar 的头和填充一起算）。"""

    def __init__(self, f, limit: int):
        self.f, self.left = f, limit

    def read(self, n: int = -1) -> bytes:
        b = self.f.read(min(n, 1 << 20) if n >= 0 else 1 << 20)
        self.left -= len(b)
        if self.left < 0:
            raise Failed("bad_package", "解开后超过大小上限")
        return b


def _member_path(name: str) -> PurePosixPath:
    p = PurePosixPath(name)
    if not name or "\0" in name or "\\" in name or p.is_absolute() or ".." in p.parts or not p.parts:
        raise Failed("bad_package", f"包里有越界的路径 {name[:80]!r}")
    return p


def unpack(pkg: Path, dest: Path) -> None:
    """解到新建的 dest。只认普通文件和目录：轮子和我们的代码都不需要链接，带链接、设备文件的一律拒绝。
    属主是运行者（root），权限只留 0644 / 0755，不用包里写的时间。"""
    dest.mkdir(mode=0o755)
    seen: set[str] = set()
    with gzip.open(pkg) as gz, tarfile.open(fileobj=_Capped(gz, MAX_BYTES), mode="r|") as tar:
        for m in tar:
            rel = _member_path(m.name)
            if any(str(p) in OURS for p in (rel, *rel.parents)):
                raise Failed("bad_package", f"包里不许有 {rel}：装的时候才写")
            if str(rel) in seen or len(seen) >= MAX_FILES:
                raise Failed("bad_package", "包里有重名文件" if str(rel) in seen else "包里文件太多")
            seen.add(str(rel))
            to = dest / rel
            if m.isdir():
                to.mkdir(mode=0o755, parents=True, exist_ok=True)
            elif m.isreg() and not m.issparse():     # 稀疏文件补出来的零不占包的大小，绕得过上限
                to.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
                src = tar.extractfile(m)
                with open(to, "xb") as f:
                    while b := src.read(1 << 20):
                        f.write(b)
                    os.fchmod(f.fileno(), 0o755 if m.mode & stat.S_IXUSR else 0o644)
            else:
                raise Failed("bad_package", f"包里有不允许的类型：{m.name[:80]!r}")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        if hasattr(os, "posix_fadvise"):   # 丢掉页缓存，读的是真写到盘上的内容
            os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        while b := f.read(1 << 20):
            h.update(b)
    return h.hexdigest()


def check_files(slot: Path) -> None:
    """槽位里的文件和 META/files.sha256 一个不多、一个不少、内容一致。"""
    want = {}
    for line in (slot / "META/files.sha256").read_text().splitlines():
        sha, _, name = line.partition("  ")
        want[name] = sha
    have = {p.relative_to(slot).as_posix() for p in slot.rglob("*") if not p.is_dir()} - set(NOT_IN_LIST)
    if have != set(want):
        raise Failed("bad_package", f"文件清单对不上：{sorted(have ^ set(want))[:3]}")
    for name, sha in want.items():
        if _sha256(slot / name) != sha:
            raise Failed("bad_package", f"文件内容不对：{name}")


def package_info(slot: Path) -> dict:
    """槽位的包自述 META/package.json；读不出来 = 空。"""
    try:
        d = loads((slot / "META/package.json").read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def compile_pyc(slot: Path) -> None:
    """槽位以后是只读的，pyc 在这里编好。失败只影响启动快慢。"""
    try:
        r = subprocess.run([sys.executable, "-I", "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash", str(slot / "app"), str(slot / "deps")],
                           capture_output=True, text=True, timeout=300)
        why = r.stdout[-300:] if r.returncode else ""
    except (OSError, subprocess.SubprocessError) as e:
        why = str(e)
    if why:
        log.warning("编译 pyc 没全成功（不影响运行）：%s", why)


def check_package(slot: Path, art: dict, rel: dict) -> None:
    """包里的自述要和签过名的清单一致，文件要和包里的清单一致，缺哪个入口都不行。"""
    for f in ("META/files.sha256", "META/package.json", "bin/gateway", "bin/ota"):
        if not (slot / f).is_file():
            raise Failed("bad_package", f"包里缺 {f}")
    info = package_info(slot)
    want = {"name": rel["name"], "version": rel["version"], "git": rel["git"], "arch": art["arch"], "python": art["python"],
            "base_layout": rel["base_layout"], "buffer_format": rel["buffer_format"]}
    if bad := [k for k, v in want.items() if info.get(k) != v]:
        raise Failed("bad_package", f"包的自述和发布清单不一致：{bad}")
    check_files(slot)


def build_slot(pkg: Path, dest: Path, art: dict, rel: dict, envelope: str, fault=lambda step: None, sync=os.sync) -> None:
    """art / rel / envelope：验过签的清单里对应的那个包、清单内容、清单信封原文。.complete 最后写：有它才算装完。"""
    try:
        unpack(pkg, dest)
        sync()
        check_package(dest, art, rel)
    except (tarfile.TarError, zlib.error, EOFError, ValueError) as e:      # ValueError 含编码错误
        raise Failed("bad_package", f"包解不开：{type(e).__name__}") from None
    except OSError as e:
        if e.errno in BAD_ERRNO:
            raise Failed("bad_package", f"包解不开：{type(e).__name__}") from None
        raise
    compile_pyc(dest)
    write_file(dest / "META/release.json", envelope)
    sync()
    fault("complete")
    write_atomic(dest / ".complete", (art["sha256"] + "\n").encode(), fault=fault)


def dump_list(slot: Path) -> str:
    """META/files.sha256 的内容（打包脚本和测试用）。"""
    files = sorted(p.relative_to(slot).as_posix() for p in slot.rglob("*") if not p.is_dir())
    return "".join(f"{_sha256(slot / f)}  {f}\n" for f in files if f not in NOT_IN_LIST)


def dump_info(**kw) -> str:
    return json.dumps(kw, ensure_ascii=False, sort_keys=True, indent=1) + "\n"
