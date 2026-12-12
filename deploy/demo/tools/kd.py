"""刻度云管理平台 API 小客户端（演示准备 / 自测 / 重置共用）。密码只从 macOS 钥匙串读，不打印。

本地自测（不碰生产）：KD_BASE=http://127.0.0.1:5310 指到本地栈；这时密码可以用环境变量 KD_PASSWORD_<登录名>
（登录名里的 - 换成 _）或一个 KD_PASSWORD 给全部账号。没设 KD_BASE 时一律走生产地址 + 钥匙串，环境变量里的密码不用。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

PROD = "https://control.keducloud.com.cn"
BASE = os.environ.get("KD_BASE", "").rstrip("/") or PROD


def keychain(service: str) -> str:
    return subprocess.run(["security", "find-generic-password", "-s", service, "-w"], check=True,
                          capture_output=True, text=True).stdout.rstrip("\n")


def password(login: str, service: str) -> str:
    """本地栈（KD_BASE 指到别处）才认环境变量里的密码；生产照旧只读钥匙串，免得把本地密码发到生产。"""
    if BASE != PROD:
        for k in (f"KD_PASSWORD_{login.replace('-', '_')}", "KD_PASSWORD"):
            if os.environ.get(k):
                return os.environ[k]
    return keychain(service)


class ApiError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {body[:500]}")
        self.status, self.body = status, body


class Client:
    def __init__(self, login: str, service: str, base: str = BASE):
        self.base = base
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        self.call("POST", "/api/auth/login", {"username": login, "password": password(login, service)})

    def call(self, method: str, path: str, body=None, raw: bool = False, ok=(200, 201, 204)):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", "Origin": self.base,
                                              "Accept": "application/json, application/zip"})
        try:
            with self.op.open(req, timeout=150) as r:
                b = r.read()
                if raw:
                    return r.status, dict(r.headers), b
                return json.loads(b) if b else None
        except urllib.error.HTTPError as e:
            b = e.read().decode(errors="replace")
            if path == "/api/auth/login":   # 422 会回显请求体（含密码），登录出错一律不带响应体
                b = "<login failed>"
            if e.code in ok:
                return json.loads(b) if b else None
            raise ApiError(e.code, b) from None

    get = lambda self, p: self.call("GET", p)  # noqa: E731
    post = lambda self, p, b=None: self.call("POST", p, b if b is not None else {})  # noqa: E731


if __name__ == "__main__":   # python kd.py <login> <钥匙串条目> GET /api/admin/me
    c = Client(sys.argv[1], sys.argv[2])
    print(json.dumps(c.call(sys.argv[3], sys.argv[4], json.loads(sys.argv[5]) if len(sys.argv) > 5 else None), ensure_ascii=False, indent=1)[:4000])
