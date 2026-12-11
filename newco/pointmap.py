"""点表加载与编解码。

模拟器用 encode() 把工程值写成寄存器，collector 用 decode() 把寄存器换算回工程值。
两边共用同一份 YAML 和同一段代码 —— 真机核验时要用真实报文回放来测 decode()，
避免两边按同一个错误理解实现（方案第 9 节「协议样本」）。
"""
from __future__ import annotations

import hashlib
import logging
import math
import os
import struct
from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

# 数值质量码（方案 3.3）
GOOD, UNCERTAIN, BAD, BAD_OPEN, BAD_OVER, BAD_COMM, STALE = (
    "GOOD", "UNCERTAIN", "BAD", "BAD_OPEN", "BAD_OVER", "BAD_COMM", "STALE")

REG_COUNT = {"float32": 2, "uint16": 1, "int16": 1, "uint32": 2, "int32": 2}
# 0.3.0 起才认的写法（P2-27a）：32 位整数，和 16 位类型上的按位取值（bit 0–15，取出 0 / 1）。老网关结构白名单不认，整包拒收
EXT_TYPES = ("uint32", "int32")
BIT_TYPES = ("uint16", "int16")
EXT_MIN_GATEWAY = "0.3.0"
# 字节序简写（方案 3.2：寄存器内字节序、跨寄存器字序分开）。float32 的 4 个字节记为 A B C D（A 最高位）
BYTE_ORDERS = {"ABCD": ("big", "big"), "CDAB": ("little", "big"), "BADC": ("big", "little"), "DCBA": ("little", "little")}
BAD_CONFIG = "BAD_CONFIG"

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Point:
    key: str
    addr: int
    type: str
    unit: str
    scale: float = 1.0
    convert: dict | None = None
    counter: bool = False
    expected_interval_s: float | None = None   # 预期上报周期（stale 判定 = max(60, 3 × 周期)，方案 v3 修订 §3.4）
    field: str | None = None                   # 推送型（LoRa）：解码后 JSON 里的字段名
    note: str = ""
    bit: int | None = None                     # 16 位类型按位取值：取第 bit 位（0 = 最低位），值 0 / 1


@dataclass(frozen=True)
class Poll:
    fc: int
    start: int
    count: int
    points: tuple[Point, ...]
    interval_s: float = 1.0                    # 轮询周期；缺省 = 网关周期


@dataclass
class Template:
    name: str
    word_order: str
    byte_order: str
    polls: list[Poll]
    points: dict[str, Point] = field(default_factory=dict)
    transport: str = "modbus"                  # modbus（轮询）/ lorawan（推送）/ miot（小米插座，轮询）
    params: dict = field(default_factory=dict) # 模板级参数（型号、手册版本、解码器等，原样带出）
    interval_s: float | None = None            # 非 Modbus 轮询型模板的轮询周期（miot）


@dataclass
class Device:
    id: str
    bus: str
    unit_id: int
    template: Template
    params: dict = field(default_factory=dict) # 实例参数：dev_eui、host 等（站点 YAML 里 devices[] 的其余字段）

    def interval(self, p: Point) -> float:
        """测点预期周期：测点显式给出 > 所在轮询的周期 > 模板周期 > 1 s。"""
        if p.expected_interval_s:
            return float(p.expected_interval_s)
        for pl in self.template.polls:
            if p in pl.points:
                return pl.interval_s
        return float(self.template.interval_s or 1)


@dataclass
class Site:
    gateway: dict
    buses: dict[str, dict]
    devices: list[Device]
    simulator: dict
    cfg_version: str
    data_source: str = "field"                 # simulated（模拟器）/ field（真机）；只影响显示，链路完全相同


# ---------- 编解码 ----------

def _swap16(v: int) -> int:
    return ((v & 0xFF) << 8) | (v >> 8)


def _regs_to_float32(regs: list[int], word: str, byte: str) -> float:
    r = list(regs)
    if byte == "little":
        r = [_swap16(x) for x in r]
    if word == "little":
        r.reverse()
    return struct.unpack(">f", struct.pack(">HH", *r))[0]


def _float32_to_regs(v: float, word: str, byte: str) -> list[int]:
    r = list(struct.unpack(">HH", struct.pack(">f", v)))
    if word == "little":
        r.reverse()
    if byte == "little":
        r = [_swap16(x) for x in r]
    return r


def _regs_to_u32(regs: list[int], word: str, byte: str) -> int:
    """两个寄存器 → 32 位无符号整数（字节序口径同 float32）。"""
    r = list(regs[:2])
    if byte == "little":
        r = [_swap16(x) for x in r]
    if word == "little":
        r.reverse()
    return (r[0] << 16) | r[1]


def _u32_to_regs(v: int, word: str, byte: str) -> list[int]:
    r = [(v >> 16) & 0xFFFF, v & 0xFFFF]
    if word == "little":
        r.reverse()
    if byte == "little":
        r = [_swap16(x) for x in r]
    return r


def uses_ext(content: dict) -> bool:
    """点表内容里有没有 0.3.0 起才认的写法（uint32 / int32、bit）。"""
    return any(isinstance(p, dict) and (p.get("type") in EXT_TYPES or "bit" in p) for p in content.get("points") or [])


def decode(t: Template, p: Point, regs: list[int]) -> tuple[float | None, str]:
    """寄存器 → (工程值, 质量码)。"""
    if p.bit is not None and p.type in BIT_TYPES:
        return float((regs[0] >> p.bit) & 1), GOOD
    if p.type in EXT_TYPES:
        raw = _regs_to_u32(regs, t.word_order, t.byte_order)
        if p.type == "int32" and raw & 0x80000000:
            raw -= 0x100000000
        return raw * p.scale, GOOD
    if p.type == "float32":
        raw = _regs_to_float32(regs, t.word_order, t.byte_order)
        if math.isnan(raw) or math.isinf(raw):
            return None, BAD
        return raw * p.scale, GOOD
    if p.type == "int16":
        raw = regs[0] - 0x10000 if regs[0] & 0x8000 else regs[0]
        return raw * p.scale, GOOD
    if p.type == "uint16":
        raw = regs[0]
        c = p.convert
        if c and c["kind"] == "ma_linear":
            ma = raw / c["raw_div"]                      # µA → mA
            (i0, i1), (o0, o1) = c["in"], c["out"]
            val = (ma - i0) / (i1 - i0) * (o1 - o0) + o0  # mA → 工程值（表压）
            if ma < c.get("bad_open_ma", -1e9):
                return val, BAD_OPEN                      # 阈值暂定，按实测改
            if ma > c.get("bad_over_ma", 1e9):
                return val, BAD_OVER
            return val, GOOD
        return raw * p.scale, GOOD
    raise ValueError(f"unknown type {p.type}")


def encode(t: Template, p: Point, value: float, prev: list[int] | None = None) -> list[int]:
    """工程值 → 寄存器（模拟器用）。按位取值的测点只改自己那一位，其余位取 prev（同一寄存器上的别的位）。"""
    if p.bit is not None and p.type in BIT_TYPES:
        base = prev[0] if prev else 0
        return [(base | (1 << p.bit)) if value else (base & ~(1 << p.bit) & 0xFFFF)]
    if p.type in EXT_TYPES:
        lo, hi = (-0x80000000, 0x7FFFFFFF) if p.type == "int32" else (0, 0xFFFFFFFF)
        raw = max(lo, min(hi, round(value / p.scale)))
        return _u32_to_regs(raw & 0xFFFFFFFF, t.word_order, t.byte_order)
    if p.type == "float32":
        return _float32_to_regs(value / p.scale, t.word_order, t.byte_order)
    if p.type == "int16":
        raw = max(-0x8000, min(0x7FFF, round(value / p.scale)))
        return [raw & 0xFFFF]
    if p.type == "uint16":
        c = p.convert
        if c and c["kind"] == "ma_linear":
            (i0, i1), (o0, o1) = c["in"], c["out"]
            ma = (value - o0) / (o1 - o0) * (i1 - i0) + i0
            raw = round(ma * c["raw_div"])
        else:
            raw = round(value / p.scale)
        return [max(0, min(0xFFFF, raw))]
    raise ValueError(f"unknown type {p.type}")


def write_regs(img: list[int], t: Template, p: Point, value: float) -> None:
    """模拟器把一个测点写进寄存器镜像（按位取值的测点不动同一寄存器上的别的位）。"""
    regs = encode(t, p, value, img[p.addr:p.addr + 1] if p.bit is not None else None)
    img[p.addr:p.addr + len(regs)] = regs


# ---------- 加载 ----------

def parse_byte_order(bo) -> tuple[str, str]:
    """byte_order：字符串 ABCD / CDAB / BADC / DCBA，或 {word: big|little, byte: big|little}。返回 (word, byte)。"""
    if bo is None:
        return "big", "big"
    if isinstance(bo, str):
        if bo.upper() not in BYTE_ORDERS:
            raise ValueError(f"unknown byte_order {bo!r} (ABCD / CDAB / BADC / DCBA)")
        return BYTE_ORDERS[bo.upper()]
    return bo.get("word", "big"), bo.get("byte", "big")


def local_bit_enabled() -> bool:
    """本地 YAML 点表认不认 bit。改前解析器忽略 bit、按完整 16 位解码；为了升级后老 YAML 采集值逐值不变，
    本地 YAML 只有网关进程环境 POINT_TYPES_EXT=1 时才按位解码。云端配置包不看这个（有 min_gateway_version 和结构校验保护）。"""
    return os.environ.get("POINT_TYPES_EXT", "0") == "1"


def _load_templates(doc: dict, local: bool = False) -> dict[str, Template]:
    """local=True：来自本地 YAML（load_site / 模拟器）。开关关时忽略 bit（同改前），打一条警告。"""
    out = {}
    keep_bit = not local or local_bit_enabled()
    for name, td in doc["templates"].items():
        word, byte = parse_byte_order(td.get("byte_order"))
        if not keep_bit:
            ignored = [str(pd.get("key")) for pd in td["points"] if pd.get("bit") is not None]
            if ignored:
                log.warning("本地点表 %s 的测点 %s 带 bit，POINT_TYPES_EXT 未开，按改前行为忽略 bit、按完整 16 位解码",
                            name, ", ".join(ignored))
        pts = {pd["key"]: Point(key=pd["key"], addr=int(pd.get("addr", -1)), type=pd.get("type", "float32"),
                                unit=pd.get("unit", ""), scale=float(pd.get("scale", 1.0)),
                                convert=pd.get("convert"), counter=bool(pd.get("counter", False)),
                                expected_interval_s=pd.get("expected_interval_s"), field=pd.get("field"),
                                note=pd.get("note", ""), bit=pd.get("bit") if keep_bit else None)
               for pd in td["points"]}
        transport = td.get("transport", "modbus")
        polls = []
        for pl in td.get("polls", []):
            start, count = int(pl["start"]), int(pl["count"])
            inside = tuple(p for p in pts.values()
                           if p.addr >= start and p.addr + REG_COUNT[p.type] <= start + count)
            polls.append(Poll(fc=int(pl["fc"]), start=start, count=count, points=inside,
                              interval_s=float(pl.get("interval_s", 1))))
        if transport == "modbus":
            covered = {p.key for pl in polls for p in pl.points}
            missing = set(pts) - covered
            if missing:
                raise ValueError(f"template {name}: points not covered by any poll: {missing}")
        params = {k: v for k, v in td.items() if k not in ("byte_order", "points", "polls", "transport", "interval_s", "variant", "variant_name", "category", "model_name", "params")}
        if isinstance(td.get("params"), dict):   # 实例参数（siteconf.apply_overrides 写在 params 下）拍平进 Template.params，读取方按顶层键读
            params.update(td["params"])
        out[name] = Template(name=name, word_order=word, byte_order=byte, polls=polls, points=pts,
                             transport=transport, params=params, interval_s=td.get("interval_s"))
    return out


_DEV_KEYS = ("id", "bus", "unit_id", "template", "byte_order")


def load_site(path: str | Path) -> Site:
    path = Path(path)
    site_bytes = path.read_bytes()
    site = yaml.safe_load(site_bytes)
    pm_path = path.parent / site["pointmap"]
    pm_bytes = pm_path.read_bytes()
    # 配置版本 = 两份文件内容的哈希，随每条采样上报（方案 3.5 cfg_version）
    cfg_version = hashlib.sha256(site_bytes + b"\0" + pm_bytes).hexdigest()[:12]
    return site_from_docs(site, yaml.safe_load(pm_bytes), cfg_version, local=True)


def site_from_docs(site: dict, pm_doc: dict, cfg_version: str, local: bool = False) -> Site:
    """从已解析的站点配置 + 点表文档构造 Site。load_site() 和云端配置包（newco.siteconf，二期第 7 段）共用这一条路径，
    默认值和类型转换两边天然一致（等价性检查的前提）。"""
    templates = _load_templates(pm_doc, local=local)
    devices = []
    for d in site["devices"]:
        t = templates[d["template"]]
        if d.get("byte_order") is not None:   # 实例覆盖字节序（同型号不同固件 / 手册版本可能不同，真机抓包核验）
            w, b = parse_byte_order(d["byte_order"])
            t = replace(t, word_order=w, byte_order=b)
        devices.append(Device(id=d["id"], bus=d["bus"], unit_id=int(d.get("unit_id", 0)), template=t,
                              params={k: v for k, v in d.items() if k not in _DEV_KEYS}))
    buses = {}
    for b in site["buses"]:
        b = dict(b)
        # 旧写法 transport: tcp → 驱动 modbus_tcp（驱动注册表见 newco/drivers.py）
        b.setdefault("driver", bus_driver(b))
        buses[b["id"]] = b
    return Site(gateway=site["gateway"], buses=buses, devices=devices, simulator=site.get("simulator", {}),
                cfg_version=cfg_version, data_source=site.get("data_source", "field"))


def site_from_pack(pack: dict, cfg_version: str) -> Site:
    """从云端配置包（字典）构造 Site（二期第 12 段网关 cloud 模式）。cfg_version 直接用配置包里的值，不再叠本机覆盖项重新哈希。"""
    return site_from_docs(pack, {"templates": pack["templates"]}, cfg_version)


def bus_driver(b: dict) -> str:
    return b.get("driver") or {"tcp": "modbus_tcp", "rtu": "modbus_rtu"}.get(b.get("transport", ""), b.get("transport"))
