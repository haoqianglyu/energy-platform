"""升级器自检。

static()       刚装好、还没切换时跑：本槽位的升级器能不能 import、能不能验签。
check_self()   试运行通过之后、确认之前跑：把这次升级里由旧升级器代劳的几样（验清单、解包、下载）用新代码各做一遍。
               新升级器要是干不了这些，确认之后这台网关就再也升不了级了。
"""
from __future__ import annotations

import http.client
import logging
import random
import shutil
from pathlib import Path

from . import download as dl
from .package import Failed, _sha256, check_files, unpack
from .slots import Slots
from .state import read_text, remove_tree
from .verify import Rejected, verify_release

log = logging.getLogger("ota")
SAMPLE = 1024


def static() -> str:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from . import judge, probe, watch  # noqa: F401  能 import 就行
    k = Ed25519PrivateKey.generate()
    sig = k.sign(b"newco")
    k.public_key().verify(sig, b"newco")
    try:
        k.public_key().verify(sig, b"other")
    except InvalidSignature:
        return ""
    return "验签对错误的内容也通过了"


def check_self(slots: Slots, task: dict, base_url: str, opener) -> str:
    """空串 = 都过，否则是哪里不对。平台不通、现在验不了下载的抛 Retry，调用方等一会儿再来。"""
    if not base_url:
        return "本机配置读不了，不知道平台的地址"
    lay, sha = slots.lay, task["sha256"]
    slot = lay.slot(lay.cur())
    pkg, trial = lay.staging / f"{sha}.pkg", lay.staging / "selftest"
    try:
        rel = verify_release(task.get("release") or read_text(slot / "META/release.json"), slots.trust().keys)     # 状态文件丢过的，任务里没有清单
        if sha not in [a["sha256"] for a in rel["artifacts"]]:
            return "发布清单里没有这个包"
        if _sha256(pkg) != sha:
            return "包的哈希不对"
        if dl.free_bytes(lay.staging) < dl.MIN_FREE:
            return "磁盘剩余不足，没法试解包"
        remove_tree(trial)
        unpack(pkg, trial)
        check_files(trial)
        if (trial / "META/files.sha256").read_bytes() != (slot / "META/files.sha256").read_bytes():
            return "试解出来的和正在跑的不是同一份"
    except (Rejected, Failed, OSError) as e:
        return f"{type(e).__name__}：{e}"
    finally:
        shutil.rmtree(trial, ignore_errors=True)
    if "token" not in task:
        log.warning("状态文件丢过，没有下载令牌：跳过下载这一项，别的都过了")
        return ""
    return check_download(pkg, task["art"]["size"], f"{base_url}{task['path']}{sha}", task["token"], opener)


def check_download(pkg: Path, size: int, url: str, token: str, opener) -> str:
    """开头一段、中间随便一段：带区间取回来，和手上这份包比。平台一时的问题（含断在半路、说没有这个包）都抛 Retry：
    一次 404 分不清是令牌不对还是平台刚把开关关了，连着几次才算数（Backoff）。"""
    for first in (0, random.randrange(max(1, size - SAMPLE))):
        n = min(SAMPLE, size - first)
        with dl.request(opener, url, token, first, first + n - 1) as r:
            if r.status != 206 or r.headers.get("Content-Range") != f"bytes {first}-{first + n - 1}/{size}":
                return "平台不支持断点续传，或区间不对"
            try:
                got = r.read(n + 1)
            except (OSError, http.client.HTTPException) as e:
                raise dl.Retry(f"断在半路：{type(e).__name__}") from None
        if len(got) < n:
            raise dl.Retry("断在半路")
        with open(pkg, "rb") as f:
            f.seek(first)
            if got != f.read(n):
                return "下载到的内容和包不一致"
    return ""
