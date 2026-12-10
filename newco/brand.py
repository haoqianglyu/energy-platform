"""经销商贴牌（P1-17，规划 3.7）的纯逻辑：PNG 校验、文字校验、缺省品牌。不连库；接口在 api_brand.py。

图片只收 PNG（SVG 能带脚本）。不信扩展名和 Content-Type，按文件内容判：
  8 字节 PNG 签名 → 第一个块是 13 字节的 IHDR → 逐块核对长度和 CRC → 至少一个 IDAT → 以 IEND 结尾、后面不许再有字节。
  宽高从 IHDR 读，不解码像素（不引新依赖）。限值见 IMAGE_LIMITS，接口文档里同样写明。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
import struct
import zlib
from dataclasses import dataclass

PNG_SIG = b"\x89PNG\r\n\x1a\n"
MAX_BYTES = 256 * 1024          # 单张图上限（库里 CHECK 同值兜底）
KINDS = ("logo_light", "logo_dark", "icon")
# 种类 → (中文名, 最小宽, 最大宽, 最小高, 最大高, 是否必须正方形)
IMAGE_LIMITS = {
    "logo_light": ("浅色底 logo", 32, 1600, 16, 800, False),
    "logo_dark": ("深色底 logo", 32, 1600, 16, 800, False),
    "icon": ("方形图标", 32, 1024, 32, 1024, True),
}
LIMITS_TEXT = ("PNG，单张不超过 256 KB；logo（浅色底 / 深色底）宽 32–1600、高 16–800 像素；"
               "图标必须是正方形，边长 32–1024 像素")
_COLOR_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
# 解压后像素数据的上限：品牌图最大尺寸 × 每像素最多 8 字节，留足余量；IHDR 声明更大的直接拒，不去解压（防解压炸弹）
MAX_RAW = 16 * 1024 * 1024
_ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def _rows(width: int, height: int, depth: int, color: int, interlace: int) -> list[tuple[int, int]]:
    """IHDR 决定的扫描行：[(行数, 每行字节数含开头 1 字节滤波类型)]，隔行扫描按 Adam7 七遍。"""
    bits = depth * _CHANNELS[color]
    row = lambda w: 1 + (w * bits + 7) // 8   # noqa: E731
    if not interlace:
        return [(height, row(width))]
    out = []
    for x0, y0, dx, dy in _ADAM7:
        w, h = (width - x0 + dx - 1) // dx, (height - y0 + dy - 1) // dy
        if w > 0 and h > 0:
            out.append((h, row(w)))
    return out


def _raw_size(width: int, height: int, depth: int, color: int, interlace: int) -> int:
    """解压后应有的字节数。"""
    return sum(h * n for h, n in _rows(width, height, depth, color, interlace))


# 文字字段 → (中文名, 最大字数)。电话 / 邮箱另有格式校验。字数按字符算（同库里 char_length）。
TEXT_FIELDS = {
    "brand_name": ("品牌名称", 20), "tagline": ("副标题", 40), "support_name": ("客服联系人", 40),
    "support_phone": ("客服电话", 20), "support_email": ("客服邮箱", 100), "support_hours": ("服务时间", 40),
}
_PHONE = re.compile(r"^[0-9+\- ]+$")                       # 同平台设置的服务电话
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s.]+$")
_CTRL = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")   # 控制字符、换行类、双向覆盖

# 平台自己的牌子（同 web/src/brand.js）；客服联系方式取平台设置（api_settings 的 support.*）
DEFAULT_NAME = "刻度云"
DEFAULT_TAGLINE = "工商业能源设备运维节能平台"


class BrandInvalid(ValueError):
    """校验不通过；消息是给人看的中文，接口转成 422 brand_invalid。"""


@dataclass(frozen=True)
class PngInfo:
    width: int
    height: int
    size: int
    sha256: str


def png_info(data: bytes) -> PngInfo:
    """按内容校验 PNG 的结构、并试解压图像数据（解压量按 IHDR 封顶，不还原像素），返回宽高。不是完整、合法的 PNG → BrandInvalid。"""
    if not data.startswith(PNG_SIG):
        raise BrandInvalid("不是 PNG 文件（文件头不对）")
    pos, first, idat, end = len(PNG_SIG), True, False, False
    width = height = raw = 0
    zs, plte, ihdr = [], False, None
    while pos < len(data):
        if end:
            raise BrandInvalid("PNG 的 IEND 后面还有数据")
        if pos + 12 > len(data):
            raise BrandInvalid("PNG 文件不完整")
        n, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        body_end = pos + 8 + n
        if n > 0x7FFFFFFF or body_end + 4 > len(data):
            raise BrandInvalid("PNG 文件不完整")
        if not ctype.isalpha():
            raise BrandInvalid("PNG 块类型不对")
        body = data[pos + 8:body_end]
        if struct.unpack(">I", data[body_end:body_end + 4])[0] != zlib.crc32(ctype + body):
            raise BrandInvalid("PNG 校验和不对（文件损坏）")
        if first:
            if ctype != b"IHDR" or n != 13:
                raise BrandInvalid("PNG 第一个块不是 IHDR")
            width, height, depth, color, comp, filt, inter = struct.unpack(">IIBBBBB", body)
            if not (width and height) or depth not in _COLOR_DEPTHS.get(color, ()) or comp or filt or inter > 1:
                raise BrandInvalid("PNG 头信息不合法")
            ihdr = (width, height, depth, color, inter)
            raw = _raw_size(*ihdr)
            if raw > MAX_RAW:
                raise BrandInvalid("PNG 尺寸过大")
            first = False
        elif ctype == b"IHDR":
            raise BrandInvalid("PNG 有多个 IHDR")
        if ctype == b"PLTE":
            if ihdr[3] in (0, 4) or idat or n == 0 or n % 3 or n // 3 > (1 << ihdr[2] if ihdr[3] == 3 else 256):
                raise BrandInvalid("PNG 调色板不合法")
            plte = True
        if ctype == b"IDAT":
            if ihdr[3] == 3 and not plte:
                raise BrandInvalid("PNG 索引色图缺调色板")
            idat = True
            zs.append(body)
        end = ctype == b"IEND"
        pos = body_end + 4
    if first or not idat or not end:
        raise BrandInvalid("PNG 文件不完整（缺图像数据或 IEND）")
    # 图像数据要能解压、解出来正好是 IHDR 声明的大小（解压量以 raw + 1 封顶，不会被撑爆）
    d = zlib.decompressobj()
    try:
        out = d.decompress(b"".join(zs), raw + 1)
    except zlib.error:
        raise BrandInvalid("PNG 图像数据损坏（无法解压）") from None
    if len(out) != raw or not d.eof or d.unused_data:
        raise BrandInvalid("PNG 图像数据和尺寸对不上（文件损坏）")
    pos = 0
    for h, n in _rows(*ihdr):   # 每行开头的滤波类型只能是 0–4（Codex 第 2 轮必须修 1）
        if max(out[pos:pos + h * n:n]) > 4:
            raise BrandInvalid("PNG 图像数据损坏（滤波类型不对）")
        pos += h * n
    return PngInfo(width, height, len(data), hashlib.sha256(data).hexdigest())


def header_size(head: bytes) -> tuple[int, int] | None:
    """存进库的图都校验过；只读 IHDR 里的宽高（库里取前 24 字节就够），读不出 → None。"""
    if len(head) < 24 or not head.startswith(PNG_SIG) or head[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", head[16:24])


def check_image(kind: str, b64: str) -> tuple[bytes, PngInfo]:
    """上传的 base64 → (原始字节, 信息)。种类不认识交给路由（Literal）挡；这里判编码、格式、大小、尺寸。"""
    label, w0, w1, h0, h1, square = IMAGE_LIMITS[kind]
    if len(b64) > (MAX_BYTES + 2) // 3 * 4:
        raise BrandInvalid(f"{label}：超过 {MAX_BYTES // 1024} KB")
    try:
        data = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise BrandInvalid(f"{label}：png_base64 不是合法的 base64（不要带 data: 前缀）") from None
    if len(data) > MAX_BYTES:
        raise BrandInvalid(f"{label}：超过 {MAX_BYTES // 1024} KB")
    try:
        info = png_info(data)
    except BrandInvalid as e:
        raise BrandInvalid(f"{label}：{e}") from None
    if square and info.width != info.height:
        raise BrandInvalid(f"{label}：必须是正方形（现在是 {info.width}×{info.height}）")
    if not (w0 <= info.width <= w1 and h0 <= info.height <= h1):
        raise BrandInvalid(f"{label}：尺寸 {info.width}×{info.height} 不在允许范围（宽 {w0}–{w1}、高 {h0}–{h1} 像素）")
    return data, info


def clean_text(field: str, value: str | None) -> str | None:
    """去首尾空白；空 → None（brand_name 由调用方改成 ''）。超长、带控制字符、电话 / 邮箱格式不对 → BrandInvalid。"""
    label, n = TEXT_FIELDS[field]
    v = (value or "").strip()
    if not v:
        return None
    if _CTRL.search(v):
        raise BrandInvalid(f"{label}：不能含换行、控制字符或文字方向控制符")
    if len(v) > n:
        raise BrandInvalid(f"{label}：最多 {n} 个字")
    if field == "support_phone" and not _PHONE.match(v):
        raise BrandInvalid(f"{label}：只能填数字、+、- 和空格")
    if field == "support_email" and not _EMAIL.match(v):
        raise BrandInvalid(f"{label}：邮箱格式不对")
    return v


def version(sha256: str) -> str:
    """logo 地址里的版本号：内容哈希前 16 位（图一换，地址就变，浏览器可以长期缓存）。"""
    return sha256[:16]


def logo_url(agent_id: int, kind: str, sha256: str | None) -> str | None:
    return None if not sha256 else f"/api/brand/logo/{agent_id}/{kind}?v={version(sha256)}"
