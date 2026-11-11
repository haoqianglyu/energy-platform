"""点表加载与编解码。

模拟器用 encode() 把工程值写成寄存器，collector 用 decode() 把寄存器换算回工程值。
两边共用同一份 YAML 和同一段代码 —— 真机核验时要用真实报文回放来测 decode()，
避免两边按同一个错误理解实现（方案第 9 节「协议样本」）。
"""
from __future__ import annotations

import hashlib
import math
import struct
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# 数值质量码（方案 3.3）
GOOD, UNCERTAIN, BAD, BAD_OPEN, BAD_OVER, BAD_COMM, STALE = (
    "GOOD", "UNCERTAIN", "BAD", "BAD_OPEN", "BAD_OVER", "BAD_COMM", "STALE")

REG_COUNT = {"float32": 2, "uint16": 1}


@dataclass(frozen=True)
class Point:
    key: str
    addr: int
    type: str
    unit: str
    scale: float = 1.0
    convert: dict | None = None
    counter: bool = False


@dataclass(frozen=True)
class Poll:
    fc: int
    start: int
    count: int
    points: tuple[Point, ...]


@dataclass
class Template:
    name: str
    word_order: str
    byte_order: str
    polls: list[Poll]
    points: dict[str, Point] = field(default_factory=dict)


@dataclass
class Device:
    id: str
    bus: str
    unit_id: int
    template: Template


@dataclass
class Site:
    gateway: dict
    buses: dict[str, dict]
    devices: list[Device]
    simulator: dict
    cfg_version: str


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


def decode(t: Template, p: Point, regs: list[int]) -> tuple[float | None, str]:
    """寄存器 → (工程值, 质量码)。"""
    if p.type == "float32":
        raw = _regs_to_float32(regs, t.word_order, t.byte_order)
        if math.isnan(raw) or math.isinf(raw):
            return None, BAD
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


def encode(t: Template, p: Point, value: float) -> list[int]:
    """工程值 → 寄存器（模拟器用）。"""
    if p.type == "float32":
        return _float32_to_regs(value / p.scale, t.word_order, t.byte_order)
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


# ---------- 加载 ----------

def _load_templates(doc: dict) -> dict[str, Template]:
    out = {}
    for name, td in doc["templates"].items():
        bo = td.get("byte_order", {})
        pts = {pd["key"]: Point(key=pd["key"], addr=int(pd["addr"]), type=pd["type"],
                                unit=pd.get("unit", ""), scale=float(pd.get("scale", 1.0)),
                                convert=pd.get("convert"), counter=bool(pd.get("counter", False)))
               for pd in td["points"]}
        polls = []
        for pl in td["polls"]:
            start, count = int(pl["start"]), int(pl["count"])
            inside = tuple(p for p in pts.values()
                           if p.addr >= start and p.addr + REG_COUNT[p.type] <= start + count)
            polls.append(Poll(fc=int(pl["fc"]), start=start, count=count, points=inside))
        covered = {p.key for pl in polls for p in pl.points}
        missing = set(pts) - covered
        if missing:
            raise ValueError(f"template {name}: points not covered by any poll: {missing}")
        out[name] = Template(name=name, word_order=bo.get("word", "big"),
                             byte_order=bo.get("byte", "big"), polls=polls, points=pts)
    return out


def load_site(path: str | Path) -> Site:
    path = Path(path)
    site_bytes = path.read_bytes()
    site = yaml.safe_load(site_bytes)
    pm_path = path.parent / site["pointmap"]
    pm_bytes = pm_path.read_bytes()
    templates = _load_templates(yaml.safe_load(pm_bytes))
    devices = [Device(id=d["id"], bus=d["bus"], unit_id=int(d["unit_id"]),
                      template=templates[d["template"]]) for d in site["devices"]]
    # 配置版本 = 两份文件内容的哈希，随每条采样上报（方案 3.5 cfg_version）
    cfg_version = hashlib.sha256(site_bytes + b"\0" + pm_bytes).hexdigest()[:12]
    return Site(gateway=site["gateway"], buses={b["id"]: b for b in site["buses"]},
                devices=devices, simulator=site.get("simulator", {}), cfg_version=cfg_version)
