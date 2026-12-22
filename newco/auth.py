"""登录 / 会话 / 失败限流（1b）。

- 密码：argon2id（argon2-cffi 默认参数）。初始管理员由 scripts/seed-admin.sh 写入（`python -m newco.auth hash` 从 stdin 读明文、输出哈希）。
- 会话：登录成功发 32 字节随机 token，放在 HttpOnly + Secure + SameSite=Lax 的 cookie 里；库里（auth_session）只存 SHA-256。
  有效期 SESSION_HOURS（默认 12 h）；登录时勾了「记住我 / 在此设备上保持登录」则 REMEMBER_DAYS（默认 30 天）。
  退出登录删行；改密码删掉其他会话，停用账号删掉全部会话（会话校验也要求账号 active）。
- 限流：同一 IP 或同一用户名 5 分钟内失败 10 次 → 之后的登录请求（包括密码正确的）返回 429，直到窗口内失败数回落。
  计数在 api 进程内存里（api 只有一个副本；重启清零）。登录成功清掉该用户名的计数（IP 计数保留）。
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import sys
import threading
import time
from collections import defaultdict, deque

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

COOKIE = "newco_session"
SESSION_HOURS = float(os.environ.get("SESSION_HOURS", "12"))
REMEMBER_DAYS = float(os.environ.get("REMEMBER_DAYS", "30"))
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "1") != "0"   # 本地 http 调试可设 0
FAIL_WINDOW_S = 300
FAIL_MAX = 10

_ph = PasswordHasher()
_DUMMY_HASH = _ph.hash(secrets.token_hex(16))  # 用户不存在时也做一次校验，响应时间不泄露用户名是否存在


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(stored: str | None, pw: str) -> bool:
    try:
        return _ph.verify(stored or _DUMMY_HASH, pw) and stored is not None
    except (VerificationError, InvalidHashError):
        return False


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def session_seconds(remember: bool) -> int:
    """会话（和 cookie）有效秒数：勾了保持登录 REMEMBER_DAYS 天，否则 SESSION_HOURS 小时。"""
    return int(REMEMBER_DAYS * 86400 if remember else SESSION_HOURS * 3600)


def new_token() -> str:
    return secrets.token_urlsafe(32)


class FailLimiter:
    """滑动窗口失败计数，键 = ('ip', x) / ('user', x)。"""

    def __init__(self, window_s: float = FAIL_WINDOW_S, max_fails: int = FAIL_MAX, clock=time.monotonic):
        self.window, self.max, self.clock = window_s, max_fails, clock
        self._fails: dict[tuple[str, str], deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key, now):
        q = self._fails.get(key)
        if q is None:
            return None
        while q and q[0] <= now - self.window:
            q.popleft()
        if not q:
            del self._fails[key]
            return None
        return q

    def retry_after(self, *keys) -> int:
        """任一键已达上限 → 返回还需等待的秒数（>0）；否则 0。"""
        now = self.clock()
        wait = 0.0
        with self._lock:
            for k in keys:
                q = self._prune(k, now)
                if q is not None and len(q) >= self.max:
                    # 窗口内最早的那次失败滑出窗口后，计数降到上限以下
                    wait = max(wait, q[len(q) - self.max] + self.window - now)
        return int(wait) + 1 if wait > 0 else 0

    def fail(self, *keys):
        now = self.clock()
        with self._lock:
            for k in keys:
                self._prune(k, now)
                self._fails[k].append(now)
            if len(self._fails) > 10000:  # 防内存膨胀：清掉过期键
                for k in list(self._fails):
                    self._prune(k, now)

    def reset(self, key):
        with self._lock:
            self._fails.pop(key, None)


def client_ip(request) -> str:
    # api 只在 compose 内网，唯一入口是 Caddy；Caddy 默认不信任外来 X-Forwarded-For，只写真实客户端 IP，取最右一个
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[-1].strip()
    return request.client.host if request.client else "?"


# ---------- 写请求来源校验（计划 §1.2 G17） ----------
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def allowed_origins(env) -> frozenset[str]:
    """ALLOWED_ORIGINS（逗号分隔的完整 origin，如 https://a.example.com）优先；缺省由 SITE_DOMAIN / ADMIN_DOMAIN 拼 https://…"""
    raw = (env.get("ALLOWED_ORIGINS") or "").strip()
    if raw:
        items = raw.split(",")
    else:
        items = [f"https://{d.strip()}" for d in (env.get("SITE_DOMAIN"), env.get("ADMIN_DOMAIN")) if d and d.strip()]
    return frozenset(o.strip().rstrip("/").lower() for o in items if o.strip())


# 请求体是文件原始字节的接口（P2-28a 点表 AI 导入上传，开关 PROFILE_AI_IMPORT 开时）另收 application/octet-stream：
# 它不在 CORS 免预检的三种类型里，浏览器跨源发照样先预检，和只收 JSON 一样挡得住跨站伪造。
RAW_BODY_PATHS = frozenset({"/api/admin/profile-imports"})
# 上传网关升级包（开关 GATEWAY_OTA 开时）：理由同上，另收 application/gzip（同样不在免预检的三种里）
# 问 AI 的附件上传（开关 AI_CHAT_FILES 开时）：理由同上，站在路径里
CHAT_FILE_RE = re.compile(r"/api/sites/[^/]{1,100}/ai/chat/files")
OTA_UPLOAD_RE = re.compile(r"/api/admin/ota/releases/[0-9]{1,18}/artifacts/[0-9a-f]{64}")


def write_request_problem(method: str, path: str, headers, allowed: frozenset[str]) -> tuple[int, str] | None:
    """非 GET 的 /api/*：Content-Type 必须是 JSON（415；RAW_BODY_PATHS 在开关开时另收 application/octet-stream）；Origin 存在时必须在白名单或与 Host 同源（403）。
    没有请求体（无 Content-Length 或为 0、无 Transfer-Encoding）且没带 Content-Type 的请求不要求 JSON 头
    （现有前端「单条确认告警」就是空体 POST）；这类请求只靠 Origin 校验——浏览器跨源发 POST 一律带 Origin。
    返回 None = 放行。"""
    if method.upper() in SAFE_METHODS or not path.startswith("/api/"):
        return None
    origin = headers.get("origin")
    if origin is not None:
        o = origin.strip().rstrip("/").lower()
        host = (headers.get("host") or "").strip().lower()
        same = bool(host) and o.split("://", 1)[-1] == host and o.startswith(("http://", "https://"))
        if not same and o not in allowed:
            return 403, "origin not allowed"
    ctype = headers.get("content-type")
    if ctype is None:
        bodiless = headers.get("transfer-encoding") is None and (headers.get("content-length") or "0").strip() == "0"
        if bodiless:
            return None
        return 415, "Content-Type must be application/json"
    mt = ctype.split(";", 1)[0].strip().lower()
    if mt == "application/octet-stream" and path in RAW_BODY_PATHS:
        from . import profile_import   # 开关关时照旧 415（同合并前）
        if profile_import.enabled():
            return None
    if mt == "application/octet-stream" and method.upper() == "POST" and CHAT_FILE_RE.fullmatch(path):
        from . import chat_files
        if chat_files.enabled():
            return None
    if mt in ("application/octet-stream", "application/gzip") and method.upper() == "PUT" and OTA_UPLOAD_RE.fullmatch(path):
        from . import api_admin_ota
        if api_admin_ota.enabled():
            return None
    if mt != "application/json":
        return 415, "Content-Type must be application/json"
    return None


if __name__ == "__main__":
    if sys.argv[1:] == ["hash"]:
        pw = sys.stdin.read()
        if not pw:
            sys.exit("empty password")
        print(hash_password(pw))
    else:
        sys.exit("usage: python -m newco.auth hash < password")
