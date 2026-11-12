"""登录 / 会话 / 失败限流（1b）。

- 密码：argon2id（argon2-cffi 默认参数）。初始管理员由 scripts/seed-admin.sh 写入（`python -m newco.auth hash` 从 stdin 读明文、输出哈希）。
- 会话：登录成功发 32 字节随机 token，放在 HttpOnly + Secure + SameSite=Lax 的 cookie 里；库里（auth_session）只存 SHA-256。
  有效期 SESSION_HOURS（默认 12 h），退出登录删行。
- 限流：同一 IP 或同一用户名 5 分钟内失败 10 次 → 之后的登录请求（包括密码正确的）返回 429，直到窗口内失败数回落。
  计数在 api 进程内存里（api 只有一个副本；重启清零）。登录成功清掉该用户名的计数（IP 计数保留）。
"""
from __future__ import annotations

import hashlib
import os
import secrets
import sys
import threading
import time
from collections import defaultdict, deque

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

COOKIE = "newco_session"
SESSION_HOURS = float(os.environ.get("SESSION_HOURS", "12"))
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


if __name__ == "__main__":
    if sys.argv[1:] == ["hash"]:
        pw = sys.stdin.read()
        if not pw:
            sys.exit("empty password")
        print(hash_password(pw))
    else:
        sys.exit("usage: python -m newco.auth hash < password")
