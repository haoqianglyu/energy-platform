"""探测平台通不通：用本机的 MQTT 账号另连一次云端，拿到「账号认可」就断开。

走的是「网络 + TLS + 账号」整条路，所以平台挂了、现场断网都会失败，升级器就知道采集程序连不上不是新版本的问题。
自己拼 MQTT 3.1.1 的报文，不用采集程序依赖的客户端库。
"""
from __future__ import annotations

import logging
import socket
import ssl
from pathlib import Path

log = logging.getLogger("ota")

TIMEOUT_S = 15


def _str(b: bytes) -> bytes:
    return len(b).to_bytes(2, "big") + b


def connect_packet(client_id: str, user: str, password: str) -> bytes:
    body = _str(b"MQTT") + bytes([4, 0xC2]) + (30).to_bytes(2, "big")        # 3.1.1；账号 + 密码 + 干净会话；保活 30 秒
    body += _str(client_id.encode()) + _str(user.encode()) + _str(password.encode())
    n, size = len(body), b""
    while True:
        n, d = n // 128, n % 128
        size += bytes([d | (128 if n else 0)])
        if not n:
            return b"\x10" + size + body


def _read(s, n: int) -> bytes:
    out = b""
    while len(out) < n:
        b = s.recv(n - len(out))
        if not b:
            raise OSError("对方断开")
        out += b
    return out


def reachable(m: dict, gateway: str, timeout: float = TIMEOUT_S) -> bool:
    """m = config.yaml 的 mqtt 段。"""
    try:
        pw = Path(m.get("password_file") or "/etc/newco-gateway/mqtt-password").read_text().strip()
        with socket.create_connection((m["host"], int(m.get("port", 8883))), timeout) as raw:
            s = raw
            if m.get("tls", True):
                s = ssl.create_default_context(cafile=m.get("ca_file") or None).wrap_socket(raw, server_hostname=m["host"])
            with s:
                s.settimeout(timeout)
                s.sendall(connect_packet(f"{gateway}-otaprobe", m.get("username") or gateway, pw))
                ack = _read(s, 4)
                if ack[:2] != b"\x20\x02" or ack[3]:
                    log.warning("探测：平台不认账号（%s）", ack.hex())
                    return False
                s.sendall(b"\xe0\x00")
                return True
    except (OSError, ValueError, KeyError) as e:
        log.info("探测：平台不通：%s", e)
        return False
