"""自动化 A 期 N2：群机器人适配器（企业微信群机器人 + 钉钉自定义机器人，共用一套）。

设计：docs/platform-plan/自动化A期-提醒类.md §6.5（内容）、§6.6（发送 / 重试的分类）、§6.8（密钥和防 SSRF）；
裁定 docs/platform-plan/自动化-8件事裁定.md 第 4 条。本模块是纯 Python：不碰库、不读写文件、不记日志（调用方记日志前过 redact）。

谁用什么（§6.8、§12.1 第 4 条）：
- api（N4）：check_url（保存时）、seal（只持公钥 NOTIFY_PUBLIC_KEY）、url_hash（NOTIFY_HASH_KEY）、url_tail。
- automation（N3）：open_sealed（只持私钥 NOTIFY_SECRET_KEY）、send（发送前再 check_url 一次）、render / render_test、classify、redact。

官方文档（2026-12-11 核实，结论见 PR 描述）：
- 企业微信群机器人 https://developer.work.weixin.qq.com/document/path/91770
  地址 https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…；text 消息 text.content（UTF-8 ≤ 2048 字节）、
  text.mentioned_mobile_list（手机号 @）；每个机器人 ≤ 20 条 / 分钟（页面未写超限错误码）。
- 企业微信全局错误码 https://developer.work.weixin.qq.com/document/path/90313
  45009「接口调用超过限制」、45033「接口并发调用超过限制」。
- 钉钉自定义机器人发消息 https://open.dingtalk.com/document/orgapp/custom-robots-send-group-messages
  （正文从镜像 https://help.dingtalk.io/zh/open/development/custom-robots-send-group-messages.md 读到）：
  POST /robot/send?access_token=…[&timestamp=…&sign=…]；text.content、at.atMobiles、at.isAtAll；
  每个机器人每分钟最多 20 条，超过限流 10 分钟；错误码表里限流是 410100「发送速度太快而限流」。
  130101（send too fast）是旧版接口常见返回，现行官方错误码表里没有：两个都按限频处理。国内地址 oapi.dingtalk.com。
- 钉钉加签 https://open.dingtalk.com/document/robots/customize-robot-security-settings
  （镜像 https://help.dingtalk.io/zh/open/dingstart/customize-robot-security-settings.md）：
  string_to_sign = timestamp + "\\n" + secret；HmacSHA256（密钥 = secret）；Base64；再 urlEncode（quote_plus）；
  timestamp 毫秒，与请求时间误差 ≤ 1 小时。

密文格式（seal）：版本 1 字节 | 收件公钥指纹 8 字节 | 临时公钥 32 字节 | nonce 12 字节 | AES-256-GCM 密文 + 标签。
临时 X25519 与收件公钥协商，HKDF-SHA256（salt = 临时公钥 + 收件公钥，info 含用途）派生 32 字节密钥；
头部和用途（url / secret）进 AAD：换列（把 secret_enc 当 url_enc 解）、改头、改密文都解不开。

命令：python -m newco.notify_wire keygen  → 打印三行 .env：NOTIFY_SECRET_KEY（只给 automation）、
NOTIFY_PUBLIC_KEY（给 api）、NOTIFY_HASH_KEY（两边都要）。
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass

KINDS = ("wecom", "dingtalk")
# 白名单（§6.8）：只认这两个 https 地址；查询参数只许一个令牌参数
_ENDPOINTS = {
    "wecom": ("qyapi.weixin.qq.com", "/cgi-bin/webhook/send", "key"),
    "dingtalk": ("oapi.dingtalk.com", "/robot/send", "access_token"),
}
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{8,128}")
_MOBILE_RE = re.compile(r"1\d{10}")
MAX_MOBILES = 5                       # §6.1 mention_mobiles ≤ 5
MAX_BYTES = 1500                      # §6.5 / 裁定第 4 条：正文 ≤ 1500 字节（企微上限 2048）
SEND_TIMEOUT_S = 5.0                  # §6.6
# 限频错误码（见文件头）：不计失败次数，顺延 60 秒（§6.6，N3 处理）
RATE_LIMIT_ERRCODES = {"wecom": frozenset({45009, 45033}), "dingtalk": frozenset({410100, 130101})}
_SEVERITY = {"critical": "严重", "warning": "重要", "info": "一般"}
_KIND_TITLE = {"alarm": "告警", "escalate": "告警未确认提醒", "recovered": "告警已恢复"}
_CN_TZ = dt.timezone(dt.timedelta(hours=8))   # 静默和显示一律北京时间（§12.1 第 8 条）
_VERSION = 1


class WireError(ValueError):
    """地址 / 密钥 / 报文不合规。消息里不含地址和密钥。"""


class ResolveError(WireError):
    """域名没解析出来（本机或上游 DNS 的问题，可重试）；解析到内网地址是下面那一类。"""


class BadAddressError(WireError):
    """域名解析到内网或非法地址（官方域名不会这样，多半是本机 DNS 被劫持）：不可重试，算本机侧。"""


# ---------------- 白名单 + 防 SSRF ----------------
def _public_ip(ip: str) -> bool:
    a = ipaddress.ip_address(ip.split("%", 1)[0])
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return a.is_global and not (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast
                                or a.is_reserved or a.is_unspecified)


def _system_resolve(host: str) -> list[str]:
    return [i[4][0] for i in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]


def _resolve_public(host: str, resolve) -> list[str]:
    """解析并要求每个地址都是公网地址，返回地址列表。"""
    try:
        ips = list(resolve(host))
    except OSError:
        raise ResolveError("域名解析失败") from None
    try:
        ok = bool(ips) and all(_public_ip(ip) for ip in ips)
    except (ValueError, TypeError, AttributeError):
        raise BadAddressError("域名解析到非法地址") from None
    if not ok:
        raise BadAddressError("域名解析到内网或保留地址")
    return ips


def check_url(kind: str, url: str, *, resolve=_system_resolve) -> str:
    """保存时、发送前各调一次（§6.8）。合规返回规范写法 https://<官方域名><路径>?<令牌参数>=<令牌>，否则抛 WireError。
    resolve=None 跳过 DNS 检查（只在单元测试的纯格式用例里用）；解析出的任一地址不是公网地址就拒。
    send 不再让 httpx 自己解析：实际连接钉在这里校验过的 IP 上（SNI 和证书校验仍按官方域名），没有重绑定窗口。"""
    if kind not in _ENDPOINTS:
        raise WireError("渠道类型只能是企业微信或钉钉")
    if not isinstance(url, str) or len(url) > 512 or any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in url):
        raise WireError("地址格式不对")
    host, path, param = _ENDPOINTS[kind]
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except ValueError:
        raise WireError("地址格式不对") from None
    if u.scheme != "https":
        raise WireError("只允许 https")
    if u.username is not None or u.password is not None or "@" in u.netloc:
        raise WireError("地址里不能带账号")
    if (u.hostname or "") != host or u.netloc.lower() not in (host, f"{host}:443"):
        raise WireError("只允许官方机器人地址")
    if port not in (None, 443):
        raise WireError("只允许 443 端口")
    if u.path != path or u.fragment:
        raise WireError("只允许官方机器人地址")
    try:
        q = urllib.parse.parse_qsl(u.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        raise WireError("地址参数不对") from None
    if len(q) != 1 or q[0][0] != param or not _TOKEN_RE.fullmatch(q[0][1]):
        raise WireError("地址参数不对")
    if resolve is not None:
        _resolve_public(host, resolve)
    return f"https://{host}{path}?{param}={q[0][1]}"


def url_tail(url: str) -> str:
    """界面只显示末 4 位（§6.8）。"""
    return url[-4:]


def _canonical(url: str) -> str:
    """规范化：协议 / 域名小写、去掉默认端口和片段、查询参数按名排序。令牌本身大小写敏感，不动。"""
    u = urllib.parse.urlsplit(url.strip())
    host = (u.hostname or "").lower()
    port = u.port
    netloc = host if port in (None, 443) else f"{host}:{port}"
    q = urllib.parse.urlencode(sorted(urllib.parse.parse_qsl(u.query, keep_blank_values=True)))
    return urllib.parse.urlunsplit((u.scheme.lower(), netloc, u.path or "/", q, ""))


def url_hash(url: str, hash_key: bytes) -> bytes:
    """地址规范化后的加盐 HMAC-SHA256（§6.1 url_hash）：同一机器人不同写法得同一值；不能还原地址。限频按它算。"""
    if len(hash_key) < 32:
        raise WireError("NOTIFY_HASH_KEY 至少 32 字节")
    return hmac.new(hash_key, _canonical(url).encode(), hashlib.sha256).digest()


# ---------------- 密钥和加解密 ----------------
def _b64key(name: str, raw: str | None, n: int | None) -> bytes:
    if not raw:
        raise WireError(f"{name} 未配置")
    try:
        b = base64.b64decode(raw.strip(), validate=True)
    except ValueError:
        raise WireError(f"{name} 不是 base64") from None
    if (n is not None and len(b) != n) or len(b) < 32:
        raise WireError(f"{name} 长度不对")
    return b


def _fp(pub: bytes) -> bytes:
    return hashlib.sha256(pub).digest()[:8]


class SecretKey:
    """X25519 私钥的唯一持有者（只在 automation 里）。repr / str 只给公钥指纹。"""
    __slots__ = ("_key", "public")

    def __init__(self, raw: bytes):
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        self._key = X25519PrivateKey.from_private_bytes(raw)
        self.public = self._key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)

    def __repr__(self):
        return f"<SecretKey fp={_fp(self.public).hex()}>"

    __str__ = __repr__


def load_secret_key(env=None) -> SecretKey:
    return SecretKey(_b64key("NOTIFY_SECRET_KEY", (os.environ if env is None else env).get("NOTIFY_SECRET_KEY"), 32))


def load_public_key(env=None) -> bytes:
    return _b64key("NOTIFY_PUBLIC_KEY", (os.environ if env is None else env).get("NOTIFY_PUBLIC_KEY"), 32)


def load_hash_key(env=None) -> bytes:
    return _b64key("NOTIFY_HASH_KEY", (os.environ if env is None else env).get("NOTIFY_HASH_KEY"), None)


def _derive(shared: bytes, eph: bytes, pub: bytes, purpose: str) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=eph + pub,
                info=b"newco-notify-v1:" + purpose.encode()).derive(shared)


def _purpose(purpose: str) -> str:
    if purpose not in ("url", "secret"):
        raise WireError("用途只能是 url 或 secret")
    return purpose


def seal(public_key: bytes, plaintext: str, *, purpose: str) -> bytes:
    """api 用公钥加密（只写不读）。purpose：url（webhook 地址）或 secret（钉钉加签密钥）。"""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    _purpose(purpose)
    eph = X25519PrivateKey.generate()
    eph_pub = eph.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    key = _derive(eph.exchange(X25519PublicKey.from_public_bytes(public_key)), eph_pub, public_key, purpose)
    head = bytes([_VERSION]) + _fp(public_key) + eph_pub
    nonce = secrets.token_bytes(12)
    return head + nonce + AESGCM(key).encrypt(nonce, plaintext.encode(), head + purpose.encode())


def open_sealed(sk: SecretKey, blob: bytes, *, purpose: str) -> str:
    """automation 用私钥解密。版本、指纹、篡改、错钥、用途不符一律抛 WireError（不带明文）。"""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    _purpose(purpose)
    blob = bytes(blob)
    if len(blob) < 1 + 8 + 32 + 12 + 16 or blob[0] != _VERSION:
        raise WireError("密文版本不对")
    if not hmac.compare_digest(blob[1:9], _fp(sk.public)):
        raise WireError("密文不是用当前公钥加密的")
    head, nonce, ct = blob[:41], blob[41:53], blob[53:]
    eph_pub = head[9:41]
    try:
        key = _derive(sk._key.exchange(X25519PublicKey.from_public_bytes(eph_pub)), eph_pub, sk.public, purpose)
        return AESGCM(key).decrypt(nonce, ct, head + purpose.encode()).decode()
    except (InvalidTag, ValueError):   # 全零等无效临时公钥 exchange 抛 ValueError；UnicodeDecodeError 是其子类
        raise WireError("密文校验失败") from None


def keygen() -> dict[str, str]:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
    k = X25519PrivateKey.generate()
    raw = k.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    sk = SecretKey(raw)
    b64 = lambda b: base64.b64encode(b).decode()   # noqa: E731
    return {"NOTIFY_SECRET_KEY": b64(raw), "NOTIFY_PUBLIC_KEY": b64(sk.public),
            "NOTIFY_HASH_KEY": b64(secrets.token_bytes(32))}


# ---------------- 报文 ----------------
def dingtalk_sign(secret: str, timestamp_ms: int) -> str:
    """钉钉加签（官方样例同算法，见文件头），返回已 urlEncode 的 sign。"""
    to_sign = f"{timestamp_ms}\n{secret}".encode()
    code = hmac.new(secret.encode(), to_sign, hashlib.sha256).digest()
    return urllib.parse.quote_plus(base64.b64encode(code))


def check_mobiles(mobiles) -> list[str]:
    ms = list(mobiles or ())
    if len(ms) > MAX_MOBILES or not all(isinstance(m, str) and _MOBILE_RE.fullmatch(m) for m in ms):
        raise WireError(f"@ 手机号最多 {MAX_MOBILES} 个，且须是 11 位手机号")
    return list(dict.fromkeys(ms))


def build_payload(kind: str, text: str, mobiles=()) -> dict:
    """纯文本消息（两家只有 text 能按手机号 @，§6.5）。mobiles 由调用方决定（严重级才传，§6.3）。"""
    if not text or len(text.encode()) > MAX_BYTES:
        raise WireError(f"正文为空或超过 {MAX_BYTES} 字节")
    ms = check_mobiles(mobiles)
    if kind == "wecom":
        t = {"content": text}
        if ms:
            t["mentioned_mobile_list"] = ms
        return {"msgtype": "text", "text": t}
    if kind == "dingtalk":
        return {"msgtype": "text", "text": {"content": text}, "at": {"atMobiles": ms, "isAtAll": False}}
    raise WireError("渠道类型只能是企业微信或钉钉")


def _cut(s, limit: int) -> str:
    """按 UTF-8 字节截断，不截半个字；截了加「…」。"""
    s = " ".join(str("" if s is None else s).split())
    b = s.encode()
    if len(b) <= limit:
        return s
    return b[:max(0, limit - 3)].decode("utf-8", "ignore") + "…"


def _fmt_time(t) -> str:
    if isinstance(t, dt.datetime):
        if t.tzinfo is None:
            raise WireError("时间要带时区")
        return t.astimezone(_CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    return _cut(t, 40)


_DOMAIN_RE = re.compile(r"(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}")


def check_domain(admin_domain: str | None) -> str:
    if not _DOMAIN_RE.fullmatch(admin_domain or ""):
        raise WireError("ADMIN_DOMAIN 不是合法域名")
    return admin_domain.lower()


def render(msg: dict, admin_domain: str) -> str:
    """一条告警通知正文（§6.5），≤ 1500 字节，链接总是完整保留。
    msg 键：kind（alarm / escalate / recovered）、alarm_id、severity、station、device、rule、value、threshold、
    at（带时区的 datetime）、description。不放账号登录名、服务商名（调用方别传进来）。"""
    domain = check_domain(admin_domain)
    aid = msg.get("alarm_id")
    if not isinstance(aid, int) or isinstance(aid, bool) or not 0 < aid < 2**63:   # bigint
        raise WireError("alarm_id 不对")
    sev = _SEVERITY.get(msg.get("severity"), "")
    title = _KIND_TITLE.get(msg.get("kind", "alarm"), "告警")
    lines = [f"【{sev}{title}】" if sev else f"【{title}】"]
    for label, key in (("站点", "station"), ("设备", "device"), ("规则", "rule")):
        if msg.get(key):
            lines.append(f"{label}：{_cut(msg[key], 120)}")
    if msg.get("value") is not None or msg.get("threshold") is not None:
        cur = _cut(msg.get("value") if msg.get("value") is not None else "—", 60)
        thr = _cut(msg.get("threshold") if msg.get("threshold") is not None else "—", 60)
        lines.append(f"当前值 / 阈值：{cur} / {thr}")
    if msg.get("at") is not None:
        lines.append(f"时间：{_fmt_time(msg['at'])}")
    link = f"详情（需登录）：https://{domain}/alarms/{aid}"
    head = "\n".join(lines)
    room = MAX_BYTES - len(head.encode()) - len(link.encode()) - 2
    desc = _cut(msg.get("description"), room) if msg.get("description") and room > 10 else ""
    return "\n".join([head] + ([desc] if desc else []) + [link])


def render_test(channel_name: str, now: dt.datetime) -> str:
    """测试消息正文固定格式（§6.5），由发送端生成。"""
    return f"刻度云通知测试：{_cut(channel_name, 200)}，{_fmt_time(now)}"


def render_system(title: str, fields, now: dt.datetime, hint: str = "") -> str:
    """发给兜底群的系统消息。fields = [(名称, 值)]；字符串是人填的显示名（渠道名、站名），逐个 redact_free 并截短。"""
    lines = [f"【系统消息】{title}", *(f"{k}：{_cut(redact_free(v) if isinstance(v, str) else v, 200)}" for k, v in fields), f"时间：{_fmt_time(now)}"]
    return "\n".join(lines + ([hint] if hint else []))


# ---------------- 发送结果分类 ----------------
@dataclass(frozen=True)
class Outcome:
    status: str                    # sent / rate_limited / failed
    retryable: bool = False        # failed 时是否值得重试（N3 按 10 s / 1 min / 5 min 共 3 次）
    http_status: int | None = None
    errcode: int | None = None
    error: str = ""                # 已脱敏、≤ 300 字
    local: bool = False            # 本机侧失败（解析失败 / 繁忙 / 到内网、总时长用完）：不计入渠道连续失败；重不重试看 retryable


def classify(kind: str, http_status: int | None, body: bytes | str | None = None, exc: BaseException | None = None,
             known=()) -> Outcome:
    """把一次 HTTP 结果分成三类。限频：HTTP 429 或官方限频错误码；跳转（3xx）一律失败不重试（不跟随）。
    known：本次已知的明文（完整地址、令牌、密钥、sign），远端回显或异常里带出来的一律按它们打码。"""
    known = tuple(known)
    if exc is not None:
        name = "超时" if _is_timeout(exc) else "网络错误"
        return Outcome("failed", True, None, None, redact(f"{name}：{type(exc).__name__}: {exc}", *known))
    if http_status == 429:
        return Outcome("rate_limited", False, 429, None, "HTTP 429")
    if http_status is None or http_status >= 500:
        return Outcome("failed", True, http_status, None, f"HTTP {http_status}")
    if 300 <= http_status < 400:
        return Outcome("failed", False, http_status, None, f"HTTP {http_status}（不跟随跳转）")
    if http_status >= 400:
        return Outcome("failed", False, http_status, None, f"HTTP {http_status}")
    try:
        data = json.loads(body or b"")
        code = data.get("errcode")
        code = int(code) if code is not None and not isinstance(code, bool) else None
    except (ValueError, TypeError, AttributeError, OverflowError):   # OverflowError：errcode 是 1e999
        return Outcome("failed", True, http_status, None, "返回不是 JSON")
    msg = str(data.get("errmsg") or "")   # 下面两处出口统一 redact（带本次凭据）
    if code == 0:
        return Outcome("sent", False, http_status, 0, "")
    if code in RATE_LIMIT_ERRCODES.get(kind, ()):
        return Outcome("rate_limited", False, http_status, code, redact(f"限频 {code} {msg}", *known))
    if code is None:
        return Outcome("failed", True, http_status, None, "返回缺 errcode")
    # -1 系统繁忙（两家都有）可重试；其余（地址失效、机器人停用、加签不对、内容不合规）重试也没用
    return Outcome("failed", code == -1, http_status, code, redact(f"{code} {msg}", *known))


def _is_timeout(exc) -> bool:
    import httpx
    return isinstance(exc, (httpx.TimeoutException, TimeoutError, socket.timeout))


# ---------------- 脱敏 ----------------
_RE_QS = re.compile(r"(?i)\b(key|access_token|sign|secret|token)=[^&\s\"'<>]+")
_RE_SEC = re.compile(r"\bSEC[0-9A-Za-z]{16,}")
_RE_UUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_RE_HEX = re.compile(r"\b[0-9a-fA-F]{32,}\b")
# 手机号：连写 11 位；带 86 / +86 / 0086 前缀；3-4-4 用一个空格或短横线隔开（前后还连着「数字-」的是更长的编号，不算）
_RE_MOBILE = re.compile(r"(?<!\d)1\d{10}(?!\d)"
                        r"|(?<!\d)(?<!\d-)(?:\+|00)?86[ \u3000-]?1[3-9]\d[ \u3000-]?\d{4}[ \u3000-]?\d{4}(?!\d)"
                        r"|(?<!\d)(?<!\d-)1[3-9]\d[ \u3000-]?\d{4}[ \u3000-]?\d{4}(?!\d)(?!-\d)")
_RE_URL = re.compile(r"(?i)https?://[^\s，。；：！？、（）《》「」【】“”]+")   # 遇中文标点停


def redact(text, *known, limit: int = 300) -> str:
    """日志 / 错误入库前脱敏（§6.8）：令牌参数、钉钉 SEC 密钥、UUID 形的企微 key、长十六进制令牌、
    调用方给的已知明文（地址、密钥）一律打码；手机号只留前 3 后 4；截到 limit 字。"""
    s = str(text).replace("\0", "")   # 库的 text 存不了 NUL；要在打码之前去，不然夹着 NUL 的令牌打不上码
    for k in sorted((k for k in known if k), key=len, reverse=True):
        s = s.replace(k, "***")
    s = _RE_QS.sub(lambda m: m.group(1) + "=***", s)
    s = _RE_SEC.sub("SEC***", s)
    s = _RE_UUID.sub("***", s)
    s = _RE_HEX.sub("***", s)
    s = _RE_MOBILE.sub(lambda m: re.sub(r"\D", "", m[0])[-11:][:3] + "****" + m[0][-4:], s)
    return s if len(s) <= limit else s[:limit - 1] + "…"


def redact_free(text) -> str:
    """人填的显示名（渠道名、站名）进系统消息和审计前：网址整段打码，其余同 redact。认不出登录名和没有特征的短密钥。"""
    return redact(_RE_URL.sub("***", str(text)))


# ---------------- 发送 ----------------
SEND_DEADLINE_S = 10.0   # 整次发送（DNS + 连接 + TLS + 写 + 响应头 + 正文）的总时长上限，远小于 N3 的 60 秒租约
MAX_RESPONSE_BYTES = 4096
_CONNECT_PORT = 443      # 只有本机 TLS 测试会改它


_DNS_SLOTS = threading.BoundedSemaphore(4)   # 在途解析线程上限：超时后线程还挂在 getaddrinfo 里，不能无限堆


class _Late(Exception):
    """总时长用完。"""


class _Busy(Exception):
    """解析线程占满或起不了线程：本次没发，稍后可重试。"""


def _resolve_in_time(host: str, resolve, limit: float) -> list[str]:
    """带超时的解析：getaddrinfo 本身不能设超时，放到守护线程里等 limit 秒；到点不等（线程自己结束，无副作用）。
    名额由解析线程自己结束时归还，所以卡住的线程最多 4 个；占满或线程起不来抛 _Busy。"""
    if limit <= 0:
        raise _Late
    if not _DNS_SLOTS.acquire(blocking=False):
        raise _Busy
    box: dict = {}

    def run():
        try:
            box["ips"] = _resolve_public(host, resolve)
        except BaseException as e:   # noqa: BLE001  原样带回调用线程
            box["err"] = e
        finally:
            _DNS_SLOTS.release()
    t = threading.Thread(target=run, name="notify-dns", daemon=True)
    try:
        t.start()
    except RuntimeError:   # can't start new thread：run 没跑，名额在这里还
        _DNS_SLOTS.release()
        raise _Busy from None
    t.join(limit)
    if t.is_alive():
        raise _Late
    if "err" in box:
        raise box["err"]
    return box["ips"]


def _ssl_context(cafile: str | None = None):
    """证书必须校验、且按官方域名（SNI）校验主机名；cafile 只给本机 TLS 测试用。
    不用 ssl.create_default_context：它会读 SSLKEYLOGFILE，把 TLS 会话密钥写进文件。这里也不读 SSL_CERT_FILE 等环境变量。"""
    import ssl
    import certifi
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)   # 默认就校验证书和主机名
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_verify_locations(cafile=cafile or certifi.where())
    if not ctx.check_hostname or ctx.verify_mode != ssl.CERT_REQUIRED:   # 防将来默认值被改
        raise RuntimeError("TLS 上下文没有校验证书")
    return ctx


def _pinned_transport(left, ssl_context):
    """httpx 传输层：网络后端里每次连接 / TLS 握手 / 读 / 写的超时都取 min(本次超时, 剩余总时长)，剩余用完直接按超时报错。
    这样慢慢吐响应头（每次读都不到 5 秒）也拖不过总时长。用的是 httpcore 的公开接口 ConnectionPool(network_backend=)；
    换到 httpx 传输层上要替换它的 _pool（httpx 0.28.1 没有公开参数），本机 TLS 测试会钉住这条路径。"""
    import httpcore
    import httpx

    def clamp(timeout, exc):
        r = left()
        if r <= 0:
            raise exc("超过总时长")
        return r if timeout is None else min(timeout, r)

    class Stream(httpcore.NetworkStream):
        def __init__(self, inner):
            self._s = inner

        def read(self, max_bytes, timeout=None):
            return self._s.read(max_bytes, clamp(timeout, httpcore.ReadTimeout))

        def write(self, buffer, timeout=None):
            return self._s.write(buffer, clamp(timeout, httpcore.WriteTimeout))

        def close(self):
            self._s.close()

        def start_tls(self, ssl_context, server_hostname=None, timeout=None):
            return Stream(self._s.start_tls(ssl_context, server_hostname, clamp(timeout, httpcore.ConnectTimeout)))

        def get_extra_info(self, info):
            return self._s.get_extra_info(info)

    class Backend(httpcore.NetworkBackend):
        def __init__(self):
            self._b = httpcore.SyncBackend()

        def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            return Stream(self._b.connect_tcp(host, port, clamp(timeout, httpcore.ConnectTimeout), local_address,
                                              socket_options))

        def connect_unix_socket(self, path, timeout=None, socket_options=None):
            raise httpcore.ConnectError("不支持")

        def sleep(self, seconds):
            self._b.sleep(seconds)

    t = httpx.HTTPTransport(verify=ssl_context, trust_env=False, retries=0)
    if not isinstance(getattr(t, "_pool", None), httpcore.ConnectionPool):
        raise RuntimeError("httpx 传输层结构变了，不能套总时长")
    t._pool = httpcore.ConnectionPool(ssl_context=ssl_context, max_connections=1, retries=0, network_backend=Backend())
    return t


def send(kind: str, url: str, payload: dict, *, secret: str | None = None, now_ms: int, transport=None,
         resolve=_system_resolve, timeout: float = SEND_TIMEOUT_S, deadline_s: float = SEND_DEADLINE_S,
         clock=time.monotonic, ssl_context=None) -> Outcome:
    """发一条（§6.6 第 ③ 步，事务外）。发前再过白名单和 DNS 检查；钉钉必须有加签密钥（§6.8 强制加签）。

    - 防重绑定：只解析一次，连接钉在校验过的那个公网 IP 上（URL 用 IP，Host 头和 TLS 的 SNI / 证书校验用官方域名）。
      只连一个 IP（优先 IPv4），不轮询其他地址；连不上就 failed / 可重试，由 N3 的重试再解析一次。
    - 时长：每次 IO 的超时是 min(5 秒, 剩余总时长)；DNS 也限在剩余时长内。总时长 deadline_s（10 秒）覆盖 DNS、连接、
      TLS、写、响应头、正文全过程，到点返回 failed / 可重试「超过总时长」。真实上限 = deadline_s + 本地计算的毫秒级开销。
    - 不跟随跳转、不读代理和证书环境变量、证书必须校验、返回体最多读 4 KB。
    now_ms 用库的 now()（§11.1）。网络和输入问题不抛异常，结果都在 Outcome 里
    （只有依赖结构不符、TLS 上下文没校验证书时抛 RuntimeError，故意大声失败）；所有错误文本按本次地址、令牌、密钥、sign、IP 打码。
    transport 只给测试注入（注入时不套 IO 级总时长，只做阶段检查）。"""
    import httpx
    start = clock()

    def left() -> float:
        return deadline_s - (clock() - start)

    def late(status=None) -> Outcome:
        return Outcome("failed", True, status, None, f"超过总时长 {deadline_s:g} 秒", local=True)

    known = [url, secret or ""]
    try:
        canon = check_url(kind, url, resolve=None)
        host = _ENDPOINTS[kind][0]
        token = canon.split("=", 1)[1]
        known += [canon, token]
        if kind == "dingtalk" and (not secret or not secret.startswith("SEC")):
            raise WireError("钉钉机器人必须开加签并填密钥")
        body = json.dumps(payload, ensure_ascii=False).encode()
        ips = _resolve_in_time(host, resolve, min(timeout, left()))
        ip = next((i for i in ips if ":" not in i), ips[0])
        netloc = f"[{ip}]" if ":" in ip else ip
        known += [ip, netloc]
        if _CONNECT_PORT != 443:
            netloc += f":{_CONNECT_PORT}"
        target = canon.replace(f"https://{host}", "https://" + netloc, 1)
        if kind == "dingtalk":
            sign = dingtalk_sign(secret, int(now_ms))
            known += [sign, urllib.parse.unquote_plus(sign)]
            target += f"&timestamp={int(now_ms)}&sign={sign}"
        known.append(target)
    except _Late:
        return late()
    except _Busy:
        return Outcome("failed", True, None, None, "域名解析繁忙，稍后重试", local=True)
    except ResolveError as e:
        return Outcome("failed", True, None, None, str(e), local=True)
    except BadAddressError as e:
        return Outcome("failed", False, None, None, str(e), local=True)
    except (WireError, TypeError, ValueError) as e:   # TypeError / ValueError：payload 不能序列化
        msg = str(e) if isinstance(e, WireError) else "报文不能序列化"
        return Outcome("failed", False, None, None, redact(msg, *known))
    try:
        if transport is None:
            transport = _pinned_transport(left, ssl_context or _ssl_context())
        with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False, transport=transport) as c:
            if left() <= 0:
                return late()
            with c.stream("POST", target, content=body, extensions={"sni_hostname": host},
                          headers={"Host": host, "Content-Type": "application/json; charset=utf-8"}) as r:
                data = b""
                for chunk in r.iter_bytes():
                    if left() <= 0:
                        return late(r.status_code)
                    data += chunk
                    if len(data) >= MAX_RESPONSE_BYTES:
                        break
            if left() <= 0:   # 响应头 / 空正文阶段超时也算
                return late(r.status_code)
            return classify(kind, r.status_code, data[:MAX_RESPONSE_BYTES], known=known)
    except (httpx.HTTPError, OSError) as e:
        if left() <= 0.01:   # IO 超时取的是剩余时长，到点抛出的超时按「超过总时长」报
            return late()
        return classify(kind, None, exc=e, known=known)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m newco.notify_wire")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("keygen", help="生成三把钥匙，打印成 .env 行（私钥只给 automation，公钥给 api，哈希钥两边都要）")
    ap.parse_args(argv)
    for k, v in keygen().items():
        print(f"{k}={v}")
    print("# NOTIFY_SECRET_KEY 只放 automation 的环境；NOTIFY_PUBLIC_KEY 放 api；NOTIFY_HASH_KEY 两边相同。"
          "别贴进聊天、PR 或日志。", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
