"""升级指令和发布清单的验签与检查（纯函数，不碰磁盘、不看墙钟）。

两个签名都对才动手：
  - 升级指令：平台配置签名私钥签，只对指令里写的那一台有效，序号只增（防重放）。
  - 发布清单：离线的发布私钥签，对所有网关有效；能不能装由 check_release 按本机情况判。
两种消息和配置下发共用信封格式 {kid, payload, sig}，靠 payload 的 type 和严格字段集合区分，谁也冒充不了谁。
不通过抛 Rejected，reason 是给平台看的固定代码，文字给人看。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from dataclasses import dataclass

CMD_TYPE, RELEASE_TYPE = "ota.cmd.v1", "ota.release.v1"
MAX_CMD = 16 * 1024
MAX_PKG = 32 * 1024 * 1024
MAX_FAILS = 2        # 同一个包失败满这么多次就不再接受
INT_MAX = 2**31 - 1

CMD_KEYS = frozenset({"type", "gateway", "seq", "action", "rollout", "issued_at"})
INSTALL_KEYS = CMD_KEYS | {"release", "artifact_path", "token", "rate_kbps"}
RELEASE_KEYS = frozenset({"type", "name", "version", "git", "created_at", "rollback_floor", "min_from", "base_layout",
                          "buffer_format", "keys", "artifacts"})
ARTIFACT_KEYS = frozenset({"arch", "python", "glibc", "file", "size", "sha256", "tar_sha256"})

_N = r"(0|[1-9][0-9]{0,3})"
VERSION_RE = re.compile(rf"{_N}\.{_N}\.{_N}")     # 恰好三段、没有前导零：同一个版本只有一种写法
MINOR_RE = re.compile(rf"{_N}\.{_N}")             # Python、glibc：3.13、2.41
ARCH_RE = re.compile(r"[a-z0-9_]{1,16}")
GIT_RE = re.compile(r"[0-9a-f]{40}")
SHA_RE = re.compile(r"[0-9a-f]{64}")
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}")
PATH_RE = re.compile(r"/(?:[A-Za-z0-9_-]{1,40}/){0,8}")


class Rejected(ValueError):
    def __init__(self, reason: str, msg: str):
        super().__init__(msg)
        self.reason = reason


def _no_dup(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError("重复键")
        d[k] = v
    return d


def _bad_const(c):
    raise ValueError("非法常量")


def loads(s):
    """严格 JSON：不许重复键、NaN / Infinity。不合法一律 ValueError。"""
    try:
        return json.loads(s, object_pairs_hook=_no_dup, parse_constant=_bad_const)
    except RecursionError:
        raise ValueError("嵌套太深") from None


def _match(rx: re.Pattern, v) -> bool:
    return isinstance(v, str) and rx.fullmatch(v) is not None


def _int(v, lo: int, hi: int = INT_MAX) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


def _text(v, n: int) -> bool:
    return isinstance(v, str) and len(v) <= n


def vtuple(s: str) -> tuple[int, ...]:
    """版本号 / 小版本号 → 可比较的元组。只接受上面两种写法，别的抛 ValueError。"""
    if not (_match(VERSION_RE, s) or _match(MINOR_RE, s)):
        raise ValueError(f"版本号格式不对：{str(s)[:40]!r}")
    return tuple(int(x) for x in s.split("."))


def raw_key(b64) -> bytes:
    """公钥 base64 → 32 字节。不合法（含不规范的写法）抛 ValueError。"""
    try:
        raw = base64.b64decode(b64, validate=True) if isinstance(b64, str) else b""
    except binascii.Error:
        raw = b""
    if len(raw) != 32 or base64.b64encode(raw).decode() != b64:
        raise ValueError("公钥要 32 字节 Ed25519 的 base64")
    return raw


def kid(b64: str) -> str:
    return hashlib.sha256(raw_key(b64)).hexdigest()[:16]


def open_envelope(message: str | bytes, keys, max_bytes: int) -> tuple[dict, str]:
    """验信封：大小 → 字段 → kid 在 keys 里 → 签名 → payload 是 JSON 对象。返回 (payload 对象, payload 原文)。"""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        data = message.encode() if isinstance(message, str) else bytes(message)
        if len(data) > max_bytes:
            raise Rejected("too_large", f"消息超过 {max_bytes} 字节")
        env = loads(data.decode())
    except Rejected:
        raise
    except ValueError:   # 含 UnicodeError
        raise Rejected("bad_envelope", "不是合法 JSON") from None
    if not isinstance(env, dict) or set(env) != {"kid", "payload", "sig"} or not all(isinstance(v, str) for v in env.values()):
        raise Rejected("bad_envelope", "信封字段不对")
    pub = {kid(k): k for k in keys}.get(env["kid"])
    if pub is None:
        raise Rejected("bad_kid", "签名用的钥匙不在本机信任的公钥里")
    try:
        Ed25519PublicKey.from_public_bytes(raw_key(pub)).verify(base64.b64decode(env["sig"], validate=True), env["payload"].encode())
    except (InvalidSignature, ValueError):
        raise Rejected("bad_signature", "签名不对") from None
    try:
        p = loads(env["payload"])
    except ValueError:
        raise Rejected("bad_payload", "payload 不是合法 JSON") from None
    if not isinstance(p, dict):
        raise Rejected("bad_payload", "payload 不是对象")
    return p, env["payload"]


# ---------------------------------------------------------------- 升级指令
def verify_command(message: str | bytes, platform_pub: str, gateway: str) -> dict:
    """返回指令内容，另加 digest（payload 原文的 sha256，判断「同序号是不是同一条」）。序号由 seq_state 判，这里不看。"""
    p, text = open_envelope(message, [platform_pub], MAX_CMD)
    if p.get("type") != CMD_TYPE:
        raise Rejected("wrong_type", "不是升级指令")
    if p.get("gateway") != gateway:
        raise Rejected("wrong_gateway", "目标网关不是本机")
    act = p.get("action")
    if act not in ("install", "abort") or set(p) != (INSTALL_KEYS if act == "install" else CMD_KEYS):
        raise Rejected("bad_payload", "指令字段不对")
    ok = _int(p["seq"], 1) and _int(p["rollout"], 0) and _text(p["issued_at"], 40)
    if act == "install":
        ok = ok and isinstance(p["release"], str) and _match(PATH_RE, p["artifact_path"]) and _match(TOKEN_RE, p["token"]) \
            and _int(p["rate_kbps"], 64, 1_000_000)
    if not ok:
        raise Rejected("bad_payload", "指令字段类型或取值不对")
    return {**p, "digest": hashlib.sha256(text.encode()).hexdigest()}


def seq_state(seq: int, digest: str, watermark: int, seen: dict[int, str]) -> str:
    """seen = {处理过或正在处理的序号: digest}。new：新指令；same：就是那一条（重发的保留消息）→ 回当时的结果，不重做。
    序号旧、或同序号换了内容 → Rejected("stale")：平台按回执里的水位换一个更大的序号重发。"""
    if seq > watermark:
        return "new"
    if seen.get(seq) == digest:
        return "same"
    raise Rejected("stale", f"序号 {seq} 不大于本机已处理过的 {watermark}")


# ---------------------------------------------------------------- 发布清单
def check_keys(k) -> bool:
    """清单 / 初始信任里的公钥段 {"seq": 正整数, "release": [1–4 把不重复的公钥]}。"""
    if not isinstance(k, dict) or set(k) != {"seq", "release"} or not _int(k["seq"], 1):
        return False
    r = k["release"]
    if not isinstance(r, list) or not 1 <= len(r) <= 4:
        return False
    try:
        return len({raw_key(x) for x in r}) == len(r)
    except ValueError:
        return False


def _check_buffer_format(b) -> bool:
    return (isinstance(b, dict) and set(b) == {"writes", "reads"} and _int(b["writes"], 1, 999) and isinstance(b["reads"], list)
            and 1 <= len(b["reads"]) <= 16 and all(_int(x, 1, 999) for x in b["reads"]) and b["writes"] in b["reads"])


def _check_artifact(a, version: str) -> bool:
    return (isinstance(a, dict) and set(a) == ARTIFACT_KEYS and _match(ARCH_RE, a["arch"]) and _match(MINOR_RE, a["python"])
            and _match(MINOR_RE, a["glibc"]) and _match(SHA_RE, a["sha256"]) and _match(SHA_RE, a["tar_sha256"]) and _int(a["size"], 1, MAX_PKG)
            and a["file"] == f"newco-gateway-{version}-{a['arch']}-py{a['python'].replace('.', '')}.tar.gz")


def verify_release(message: str | bytes, trusted) -> dict:
    """发布清单：trusted 里任一把公钥签的都认。签名不过 → bad_release_signature，内容不合规 → bad_release。"""
    try:
        p, _ = open_envelope(message, trusted, MAX_CMD)
    except Rejected as e:
        raise Rejected("bad_release" if e.reason == "bad_payload" else "bad_release_signature", f"发布清单：{e}") from None
    if p.get("type") != RELEASE_TYPE or set(p) != RELEASE_KEYS:
        raise Rejected("bad_release", "发布清单的类型或字段不对")
    ver = p["version"]
    if not all(_match(VERSION_RE, p[k]) for k in ("version", "rollback_floor", "min_from")):
        raise Rejected("bad_release", "发布清单的版本号格式不对")
    if max(vtuple(p["rollback_floor"]), vtuple(p["min_from"])) > vtuple(ver):
        raise Rejected("bad_release", "rollback_floor / min_from 不能高于清单自己的版本")
    arts = p["artifacts"]
    if not (p["name"] == "newco-gateway" and _match(GIT_RE, p["git"]) and _text(p["created_at"], 40) and _int(p["base_layout"], 1, 999)
            and _check_buffer_format(p["buffer_format"]) and check_keys(p["keys"])
            and isinstance(arts, list) and 1 <= len(arts) <= 16 and all(_check_artifact(a, ver) for a in arts)
            and len({(a["arch"], a["python"]) for a in arts}) == len(arts)):
        raise Rejected("bad_release", "发布清单的字段类型或取值不对")
    return p


@dataclass(frozen=True)
class Machine:
    """本机情况：升级器从 uname、Python、当前槽位的 META/package.json 和 /var/lib/newco-ota/base 取。"""
    version: str                  # 当前槽位的程序版本
    arch: str
    python: str
    glibc: str
    base_layout: int
    buf_writes: int
    buf_reads: tuple[int, ...]


def check_release(rel: dict, m: Machine, floor: str, fails: dict[str, int]) -> dict:
    """验过签的清单能不能装到本机；能就返回对应的那个包。floor = 最低允许版本；fails = {包 sha256: 失败次数}。
    降级不特殊对待：不低于 floor 就是合法的。"""
    if rel["base_layout"] != m.base_layout:
        raise Rejected("base_layout", f"要基础布局 {rel['base_layout']}，本机是 {m.base_layout}，要到现场重装")
    art = next((a for a in rel["artifacts"] if (a["arch"], a["python"]) == (m.arch, m.python)), None)
    if art is None:
        raise Rejected("no_artifact", f"没有 {m.arch} + Python {m.python} 的包")
    if vtuple(m.glibc) < vtuple(art["glibc"]):
        raise Rejected("no_artifact", f"包要 glibc {art['glibc']}，本机是 {m.glibc}")
    cur, new = vtuple(m.version), vtuple(rel["version"])
    if new == cur:
        raise Rejected("same_version", f"已经是 {m.version}")
    if new < vtuple(floor):
        raise Rejected("below_floor", f"{rel['version']} 低于本机最低允许版本 {floor}")
    if new > cur and cur < vtuple(rel["min_from"]):
        raise Rejected("min_from", f"要先升到 {rel['min_from']}，本机是 {m.version}")
    # 两个方向都要读得了：升上去能读现在的缓存，退回来能读新版本写的缓存
    b = rel["buffer_format"]
    if b["writes"] not in m.buf_reads or m.buf_writes not in b["reads"]:
        raise Rejected("buffer_format", f"缓存库格式不兼容：新版本写 {b['writes']} 读 {b['reads']}，本机写 {m.buf_writes} 读 {list(m.buf_reads)}")
    if fails.get(art["sha256"], 0) >= MAX_FAILS:
        raise Rejected("blocked", f"这个包在本机已经失败过 {MAX_FAILS} 次")
    return art
