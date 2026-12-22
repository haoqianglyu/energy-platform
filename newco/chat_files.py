"""问 AI 的附件（开关 AI_CHAT_FILES，默认 0）：api（收、存、给本人看）和 agent（读内容）共用的约定。纯函数，不连库、不解析文档。
表见 deploy/db/init/99zzn-agent-chat-file.sql。

- 类型按内容判断，和后缀对不上不收；文档的规则和点表导入一样（newco/profile_import.check_file：不收带宏的、旧版的、加密的）。
- 图片只收 JPG / PNG / WEBP（手机上的 HEIC 由前端转成 JPG）。这里不解码像素，只按格式拆开重新拼：拍摄地点、时间、备注这些附带信息和
  文件末尾多出来的内容都丢掉，尺寸从文件头读，太大的不收（解码留给看图模型那边）。
- 原件和读出的文字存 KEEP_DAYS 天，之后清空，只留文件名、大小、时间；传了没用上的 UNUSED_H 小时后清空。
"""
from __future__ import annotations

import os
import struct

from . import profile_import as PI

KEEP_DAYS = 7
UNUSED_H = 1
MAX_FILES = 4                          # 一次提问
IMAGE_MAX = 5 * 1024 * 1024            # 前端缩小之后的
FILE_MAX = PI.MAX_BYTES
IMAGE_MAX_EDGE = 4096
USER_DAILY_FILES = 30                  # 每人每天（北京时间，跨站合计）
USER_DAILY_BYTES = 100 * 1024 * 1024
ALL_DAILY_BYTES = 500 * 1024 * 1024    # 全平台每天
MAX_TEXT = 30_000                      # 一次提问读进去的字数合计
MAX_PDF_PAGES = 50
IMAGE_EXT = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
ALIVE_SQL = f"(content IS NOT NULL AND created_at > now() - interval '{KEEP_DAYS} days')"
PURGE_SQL = ("UPDATE agent_chat_file SET content = NULL, content_text = NULL WHERE content IS NOT NULL AND "
             f"(created_at <= now() - interval '{KEEP_DAYS} days' OR (used_at IS NULL AND created_at <= now() - interval '{UNUSED_H} hours'))")


def enabled() -> bool:
    return os.environ.get("AI_CHAT_FILES", "0") == "1"


class Unsupported(ValueError):
    """类型不收（接口回 415）；其他 ValueError 是文件本身的问题（422）。说明都可以直接给人看。"""


def check(filename: str, data: bytes) -> tuple[str, str, bytes]:
    """→ (kind: image / file, MIME, 要存的字节)。"""
    ext = os.path.splitext(filename)[1].lower()
    if not data:
        raise ValueError("文件是空的")
    if ext in IMAGE_EXT:
        mime = IMAGE_EXT[ext]
        real = sniff_image(data)
        if real != mime:
            raise Unsupported("图片内容和后缀对不上，请另存为 JPG 或 PNG 再传")
        if len(data) > IMAGE_MAX:
            raise ValueError(f"图片超过 {IMAGE_MAX >> 20} MB")
        try:
            out, w, h = _CLEAN[mime](data)
        except (IndexError, struct.error, ValueError):
            raise ValueError("图片打不开（可能已损坏），请重新拍或另存一份再传") from None
        if not (0 < w <= IMAGE_MAX_EDGE and 0 < h <= IMAGE_MAX_EDGE):
            raise ValueError(f"图片太大，请缩小到边长 {IMAGE_MAX_EDGE} 像素以内再传")
        return "image", mime, out
    if ext not in PI.TYPES:
        raise Unsupported("只收 JPG、PNG、WEBP 图片和 xlsx、csv、docx、pdf 文件" if ext not in PI.MACRO_EXTS else
                          f"不收 {ext} 文件（带宏或旧版 Office 格式），请另存为 xlsx / docx 再传")
    return "file", PI.check_file(filename, data), data


def sniff_image(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    return "image/webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None


def _jpeg(d: bytes) -> tuple[bytes, int, int]:
    """留 APP0、APP14（颜色）和解码要用的段；EXIF、XMP、备注等和 EOI 之后的内容丢掉。"""
    out, i, size, scans = bytearray(b"\xff\xd8"), 2, (0, 0), 0
    while True:
        if d[i] != 0xFF:
            raise ValueError("marker")
        while d[i + 1] == 0xFF:   # 段之间允许补 FF
            i += 1
        m = d[i + 1]
        if m == 0xD9:
            if not scans or not size[0]:
                raise ValueError("no scan")
            return bytes(out + b"\xff\xd9"), *size
        n = struct.unpack(">H", d[i + 2:i + 4])[0]
        end = i + 2 + n
        if n < 2 or end > len(d):
            raise ValueError("length")
        if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack(">HH", d[i + 5:i + 9])
            size = (w, h)
        if m == 0xDA:   # 扫描数据：到下一个真正的标记为止（FF00 是数据，FFD0–D7 是重启标记）
            scans += 1
            j = end
            while True:
                j = d.index(b"\xff", j)
                if d[j + 1] == 0 or 0xD0 <= d[j + 1] <= 0xD7:
                    j += 2
                elif d[j + 1] == 0xFF:
                    j += 1
                else:
                    break
            end = j
        if not (0xE1 <= m <= 0xED or m in (0xEF, 0xFE)):
            out += d[i:end]
        i = end


_PNG_KEEP = {b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND", b"gAMA", b"sRGB", b"cHRM", b"sBIT", b"bKGD", b"pHYs"}


def _png(d: bytes) -> tuple[bytes, int, int]:
    out, i, size, seen = bytearray(d[:8]), 8, (0, 0), set()
    while True:
        n = struct.unpack(">I", d[i:i + 4])[0]
        t, end = d[i + 4:i + 8], i + 12 + n
        if end > len(d) or (i == 8) != (t == b"IHDR"):
            raise ValueError("chunk")
        if t == b"IHDR":
            size = struct.unpack(">II", d[i + 8:i + 16])
        if t in _PNG_KEEP:
            out += d[i:end]
            seen.add(t)
        if t == b"IEND":
            if b"IDAT" not in seen:
                raise ValueError("no data")
            return bytes(out), *size
        i = end


def _webp(d: bytes) -> tuple[bytes, int, int]:
    stop, i, out, size = 8 + struct.unpack("<I", d[4:8])[0], 12, bytearray(), (0, 0)
    if stop > len(d):
        raise ValueError("length")
    while i + 8 <= stop:
        t, n = d[i:i + 4], struct.unpack("<I", d[i + 4:i + 8])[0]
        end = i + 8 + n + (n & 1)
        body = d[i + 8:i + 8 + n]
        if len(body) < n:
            raise ValueError("chunk")
        if t == b"VP8X":
            size = (int.from_bytes(body[4:7], "little") + 1, int.from_bytes(body[7:10], "little") + 1)
            out += d[i:i + 8] + bytes([body[0] & 0x10]) + body[1:]   # 只留「有透明度」那一位
        elif t == b"VP8 ":
            w, h = struct.unpack("<HH", body[6:10])
            size = (w & 0x3FFF, h & 0x3FFF)
        elif t == b"VP8L":
            v = int.from_bytes(body[1:5], "little")
            size = ((v & 0x3FFF) + 1, (v >> 14 & 0x3FFF) + 1)
        elif t in (b"ANIM", b"ANMF"):
            raise ValueError("animated")
        if t in (b"VP8 ", b"VP8L", b"ALPH"):
            out += d[i:i + 8 + n] + b"\0" * (n & 1)
        i = end
    if not any(t in out for t in (b"VP8 ", b"VP8L")):
        raise ValueError("no data")
    return b"RIFF" + struct.pack("<I", 4 + len(out)) + b"WEBP" + bytes(out), *size


_CLEAN = {"image/jpeg": _jpeg, "image/png": _png, "image/webp": _webp}
