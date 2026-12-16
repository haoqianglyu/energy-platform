"""下载程序包：断点续传、限速、看着磁盘余量，下完核对大小和 sha256。

包里没有秘密，来源靠签过名的清单里的 sha256 保证；TLS 和令牌只是不让外人随便拉。
临时的问题（断网、平台忙、证书因为本机钟不对验不过）抛 Retry，等一会儿再来，已下的部分留着；没法继续的抛 Failed。
"""
from __future__ import annotations

import errno
import http.client
import os
import re
import shutil
import ssl
import time
import urllib.error
import urllib.request
from pathlib import Path

from .package import Failed, _sha256
from .state import fsync_dir, remove_tree

CHUNK = 64 * 1024
CHECK_EVERY = 8 * 1024 * 1024      # 每写这么多：落一次盘、查一次磁盘余量
MIN_FREE = 700 * 1024 * 1024       # 离缓存库「剩余不足 500 MB 就丢最旧数据」留 200 MB
TIMEOUT_S = 60
BACKOFF_S = (30, 60, 120, 300, 600)
MAX_DENIED = 5                     # 连着这么多次 404 / 403：令牌已经失效，再试没用
RANGE_RE = re.compile(r"bytes (\d+)-(\d+)/(\d+)")


class Retry(Exception):
    """这次没下完，过 after 秒再来；None = 按退避。denied：平台说没有这个包 / 令牌不对。clock：证书没过，可能是本机钟不对。"""

    def __init__(self, msg: str, after: float | None = None, denied: bool = False, clock: bool = False):
        super().__init__(msg)
        self.after, self.denied, self.clock = after, denied, clock


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None                # 不跟跳转：令牌不能带到别的主机去


def opener(ca_file: str = "") -> urllib.request.OpenerDirector:
    ctx = ssl.create_default_context(cafile=ca_file or None)
    return urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))


def request(op, url: str, token: str, first: int, last: int | None = None):
    """从第 first 字节起要数据；临时问题转成 Retry。返回的响应要自己关。"""
    h = {"Authorization": f"Bearer {token}", "User-Agent": "newco-ota"}
    if first or last is not None:
        h["Range"] = f"bytes={first}-{'' if last is None else last}"
    try:
        return op.open(urllib.request.Request(url, headers=h), timeout=TIMEOUT_S)
    except urllib.error.HTTPError as e:
        with e:
            after = e.headers.get("Retry-After", "")
            raise Retry(f"HTTP {e.code}", after=min(max(int(after), 1), 600) if after.isdecimal() else None, denied=e.code in (401, 403, 404)) from None
    except urllib.error.URLError as e:
        raise Retry(f"连不上：{e.reason}", clock=isinstance(e.reason, ssl.SSLCertVerificationError)) from None
    except (OSError, http.client.HTTPException) as e:
        raise Retry(f"连不上：{type(e).__name__}") from None


def free_bytes(path: Path) -> int:
    return shutil.disk_usage(path).free


def fetch(op, url: str, token: str, art: dict, staging: Path, rate_kbps: int, progress=lambda n: None, stop=lambda: False,
          free=free_bytes, clock=time.monotonic, sleep=time.sleep) -> Path:
    """下一次。成了返回 staging/<sha256>.pkg；没下完抛 Retry（.part 留着续传）。stop() 为真时尽快以 Retry 退出。"""
    try:
        return _fetch(op, url, token, art, staging, rate_kbps, progress, stop, free, clock, sleep)
    except OSError as e:           # 网络的错都已经转成 Retry，剩下的是本机读写
        if e.errno in (errno.ENOSPC, errno.EDQUOT):
            raise Failed("disk_full", "下载时磁盘写满") from None
        raise Failed("io_error", f"下载时读写磁盘出错：{e}") from None


def _fetch(op, url, token, art, staging, rate_kbps, progress, stop, free, clock, sleep) -> Path:
    size, sha = art["size"], art["sha256"]
    part, pkg = staging / f"{sha}.part", staging / f"{sha}.pkg"
    if pkg.exists():
        if _sha256(pkg) == sha:
            return pkg
        remove_tree(pkg)            # 上次下好之后坏在盘上了
    staging.mkdir(mode=0o700, exist_ok=True)
    have = part.stat().st_size if part.exists() else 0
    if have > size:
        remove_tree(part)
        have = 0
    if have < size:
        _pull(op, url, token, size, part, have, rate_kbps, progress, stop, free, clock, sleep)
    if _sha256(part) != sha:
        remove_tree(part)
        raise Failed("bad_package", "下完了但内容和清单对不上")
    os.replace(part, pkg)
    fsync_dir(staging)
    return pkg


def _pull(op, url, token, size, part, have, rate_kbps, progress, stop, free, clock, sleep) -> None:
    with request(op, url, token, have) as r:
        if r.status == 206:
            m = RANGE_RE.fullmatch(r.headers.get("Content-Range", ""))
            if not m or tuple(map(int, m.groups())) != (have, size - 1, size):
                remove_tree(part)
                raise Retry("平台给的区间不对，从头下")
        elif r.status == 200:
            have = 0                # 平台不支持续传
        else:
            raise Retry(f"HTTP {r.status}")
        got, t0, unchecked = 0, clock(), CHECK_EVERY
        with open(part, "ab" if have else "wb") as f:
            try:
                while have < size:
                    if unchecked >= CHECK_EVERY:
                        f.flush()
                        os.fsync(f.fileno())
                        unchecked = 0
                        if free(part.parent) < MIN_FREE:
                            raise Failed("disk_low", "磁盘剩余不足 700 MB，停止下载")
                    try:
                        b = r.read1(min(CHUNK, size - have))       # 收到多少写多少：信号差时一次连接可能撑不到 64 KB
                    except (OSError, http.client.HTTPException) as e:
                        raise Retry(f"下到一半断了：{type(e).__name__}") from None
                    if not b:
                        raise Retry("下到一半断了")
                    f.write(b)
                    have, got, unchecked = have + len(b), got + len(b), unchecked + len(b)
                    progress(have)
                    if stop():
                        raise Retry("先停下", after=0)
                    ahead = got * 8 / (rate_kbps * 1000) - (clock() - t0)
                    if ahead > 0:
                        sleep(ahead)
            finally:
                f.flush()
                os.fsync(f.fileno())


class Backoff:
    """连续失败越等越久；平台指定了多久就听平台的。成功下到新数据就从头算。"""

    def __init__(self):
        self.n = self.denied = 0

    def progressed(self) -> None:
        self.n = self.denied = 0

    def next(self, e: Retry) -> float:
        self.denied = self.denied + 1 if e.denied else 0
        if self.denied >= MAX_DENIED:
            raise Failed("download_denied", "平台一直说没有这个包或令牌失效")
        wait = BACKOFF_S[min(self.n, len(BACKOFF_S) - 1)] if e.after is None else e.after
        self.n += 1
        return wait
