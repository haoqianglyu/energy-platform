"""平台 HTTP API 客户端（只读）：POST /api/auth/login 拿会话 cookie，之后 GET /api/*；401 自动重登一次。

账号密码从环境变量读（config: platform.user_env / password_env），不落盘、不进日志。
不直连数据库：权限 / 管辖范围完全由平台按账号判（越权 403 原样回给模型）。
"""
from __future__ import annotations

import os
import threading

import httpx

from .base import ToolError, redact


class PlatformAPI:
    def __init__(self, cfg, transport: httpx.BaseTransport | None = None):
        self.cfg = cfg
        self.user = os.environ.get(cfg.user_env)
        self.password = os.environ.get(cfg.password_env)
        base = cfg.url() if hasattr(cfg, "url") else cfg.base_url
        self.client = httpx.Client(base_url=base.rstrip("/"), timeout=cfg.timeout_s, transport=transport,
                                   headers={"User-Agent": "newco-agent/0.1"})
        self._lock = threading.Lock()
        self._logged_in = False

    def _login(self):
        if not self.user or not self.password:
            raise ToolError(f"平台账号未配置（环境变量 {self.cfg.user_env} / {self.cfg.password_env}）")
        r = self.client.post("/api/auth/login", json={"username": self.user, "password": self.password})
        if r.status_code != 200:
            raise ToolError(f"平台登录失败：HTTP {r.status_code}")
        # 会话 cookie 带 Secure；内网直连 http://api:8000 时 cookie jar 不会回传 Secure cookie → 自己放进请求头
        jar = dict(r.cookies.items()) or dict(self.client.cookies.items())
        self.client.cookies.clear()
        if jar:
            self.client.headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in jar.items())
        self._logged_in = True

    def get(self, path: str, params: dict | None = None, headers: dict | None = None):
        params = {k: v for k, v in (params or {}).items() if v is not None}
        for attempt in (1, 2):
            with self._lock:
                if not self._logged_in:
                    self._login()
            try:
                r = self.client.get(path, params=params, headers=headers)
            except httpx.TimeoutException:
                raise ToolError(f"平台接口超时（{path}，>{self.cfg.timeout_s:.0f} s）") from None
            except httpx.HTTPError as e:
                raise ToolError(f"平台接口连接失败（{path}）：{type(e).__name__}") from None
            if r.status_code == 401 and attempt == 1:
                with self._lock:
                    self._logged_in = False
                continue
            if r.status_code >= 400:
                try:
                    detail = r.json().get("detail")
                except ValueError:
                    detail = r.text[:200]
                raise ToolError(redact(f"平台接口 {path} 返回 HTTP {r.status_code}：{detail}"))
            return r.json()
        raise ToolError("平台会话失效，重登后仍 401")
