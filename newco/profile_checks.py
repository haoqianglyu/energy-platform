"""点表 AI 导入的程序检查（P2-29b，规划 4.11 第 4 步「程序检查」那张表）：不靠模型，按确定的规则查 AI 整理结果
（newco/agent/profile_organize.py 的 result.rows）里容易错、错了不报错只出错数的地方，并把对不上标准点名的行转成 `x_` 自定义点（问题 24）。

    check_result(result, category) -> {**result, "rows": [{**行, "issues": [...], "point": {...} | None}], "issues": [整表问题]}

问题 {"code", "level", "row": 行下标 | None, "field": 字段 | None, "msg": 中文}；level：error 必须改才能存草稿 / warn 标黄要人确认 /
info 只提示 / skip 这行不导入（写寄存器、暂不支持的类型，单独列出不混进结果）。point 是这行换算好的测点（地址已减偏移、倍率已含单位换算），
skip 的行为 None。纯函数、不连库、不抛异常；开关 PROFILE_AI_IMPORT 关时没有调用方。评测集和准确率脚本在 P2-29b-2。
"""
from __future__ import annotations

import math
import re

from . import pointmap, registry
from .device_types import REQUIRED_KEYS, keys

LEVELS = ("error", "warn", "info", "skip")
CUSTOM_KEY_RE, CUSTOM_NAME_MAX = registry.CUSTOM_KEY_RE, registry.CUSTOM_NAME_MAX   # 自定义点规则同 P2-32
WIDE = ("float32", "uint32", "int32")   # 两个寄存器、要字节序
TYPE_ALIASES = {
    "float32": ("float32", "float", "real", "ieee754", "single", "f32", "浮点", "浮点数", "32位浮点"),
    "uint16": ("uint16", "u16", "word", "unsigned", "ushort", "unsignedshort", "无符号", "16位无符号", "无符号整数"),
    "int16": ("int16", "s16", "i16", "short", "signed", "int", "有符号", "16位有符号", "有符号整数"),
    "uint32": ("uint32", "u32", "dword", "ulong", "unsignedlong", "32位无符号"),
    "int32": ("int32", "s32", "i32", "long", "dint", "32位有符号"),
    "bit": ("bit", "bool", "boolean", "位", "开关量"),
}
TYPES = {a: t for t, al in TYPE_ALIASES.items() for a in al}
ORDER_ALIASES = {"ABCD": ("1234", "BIG", "BIGENDIAN", "大端", "高字在前", "高位在前"), "CDAB": ("3412", "WORDSWAP", "低字在前", "字交换"),
                 "BADC": ("2143", "BYTESWAP", "字节交换"), "DCBA": ("4321",)}
ORDER_AMBIGUOUS = ("LITTLE", "LITTLEENDIAN", "小端")   # 有的厂家指 DCBA、有的指 CDAB，不猜
ORDERS = {a: o for o, al in ORDER_ALIASES.items() for a in (o, *al)}
UNIT_ALIASES = {"℃": "°C", "摄氏度": "°C", "m3/h": "m³/h", "m3": "m³", "hz": "Hz", "%rh": "%"}
# 原文单位 → (标准单位, 乘数)：对到标准点名时单位不同要再换一次（瓦换成千瓦）
UNIT_CONV = {("W", "kW"): 1e-3, ("MW", "kW"): 1e3, ("var", "kvar"): 1e-3, ("Wh", "kWh"): 1e-3, ("MWh", "kWh"): 1e3,
             ("kV", "V"): 1e3, ("mA", "A"): 1e-3, ("kA", "A"): 1e3, ("kPa", "MPa"): 1e-3, ("Pa", "MPa"): 1e-6,
             ("bar", "MPa"): 0.1, ("min", "h"): 1 / 60, ("L/h", "m³/h"): 1e-3}
# 这类测点正常运行时的典型值：量程乘倍率后应把它包住，也不该比它大上千倍（倍率差 10 倍是最常见的错）
NOMINAL = {"u": 220, "u_a": 220, "u_b": 220, "u_c": 220, "u_ab": 380, "u_bc": 380, "u_ca": 380, "freq": 50, "freq_hz": 50,
           "pf_total": 0.9, "temp_c": 25, "rh_pct": 50, "chw_supply_c": 7, "chw_return_c": 12, "cw_supply_c": 32,
           "cw_return_c": 37, "p_tank": 0.7, "p_outlet": 0.7}
NUM = r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?"


def issue(code: str, level: str, row: int | None, field: str | None, msg: str) -> dict:
    return {"code": code, "level": level, "row": row, "field": field, "msg": msg}


def _v(row: dict, f: str):
    c = (row.get("cells") or {}).get(f)
    v = c.get("v") if isinstance(c, dict) else None
    return v.strip() or None if isinstance(v, str) else v


def _squash(v) -> str:
    return re.sub(r"[\s\-_]", "", str(v)).lower()


def _typ(row: dict) -> str | None:
    return TYPES.get(_squash(_v(row, "type"))) if _v(row, "type") is not None else None


def _lost(row: dict) -> bool:
    """AI 漏掉、照原文补的占位行，人还没填类型：不拿它判断全表地址写法，也不自动跳过（跳过了人就看不到漏了这一行）。"""
    return "missed" in (row.get("flag") or []) and _v(row, "type") is None


# ---------- 地址写法 ----------

ZONE = re.compile(r"(?<![0-9a-z])([34])x(?=\d{4,5}(?![0-9a-z]))")   # 「4X0001」


def _bare(v) -> str:
    """去掉括号里的说明。"""
    return re.sub(r"[(（].*?[)）]", "", str("" if v is None else v)).strip().lower()


def parse_addr(v):
    """一格地址 → ("hex" | "dec" | "bare", 整数或数字串) / None。「40001~40002」「0x10-0x11」取第一个，两头写法不一样（10-0x11）不认；
    括号里的说明「40001(0x0000)」不看。「4X0001」「3X0001」是区号写法，认得出但整表报错让人定（address_mode）。bare = 纯数字串，十进制还是十六进制看全表。"""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return ("dec", int(v)) if isinstance(v, int) or v.is_integer() else None   # inf / nan 也走 None
    tok = r"(0x[0-9a-f]+|[0-9a-f]+h|[0-9a-f]+)"   # 整格只能是一个地址或一段范围：「12xyz」「1.5」「2x0001」不认
    s = ZONE.sub(r"\1", _bare(v))
    m = re.fullmatch(rf"{tok}(?:\s*(?:~|～|-|–|—|至|到)\s*{tok})?", s)
    one = [None if not t else ("hex", int(t.removeprefix("0x").removesuffix("h"), 16)) if t.startswith("0x") or t.endswith("h")
           else ("bare", t) if t.isdigit() else ("hex", int(t, 16)) for t in (m.groups() if m else ())]
    return None if not one or one[1] and one[1][0] != one[0][0] else one[0]


def _plc(v):
    """40001 写法（从 1 起算、带区号）→ (0 起的地址, 功能码)；不是这种写法返回 None。00001 / 10001 区是线圈 / 离散输入。"""
    s = str(v)
    if not s.isdigit():
        return None
    n = int(s)
    if len(s) == 5 and s[0] == "0" and n:
        return n - 1, 1
    for lo, hi, base, fc in ((10001, 19999, 10001, 2), (40001, 49999, 40001, 3), (30001, 39999, 30001, 4), (400001, 465536, 400001, 3), (300001, 365536, 300001, 4)):
        if lo <= n <= hi:
            return n - base, fc
    return None


def address_mode(rows: list[dict]) -> tuple[str | None, list[dict]]:
    """全表统一判断地址写法：hex / dec / plc（40001 写法，要减偏移）；混在一起判断不了返回 None，问人。"""
    rs = [(parse_addr(a), _typ(r), _bare(a)) for i, r in enumerate(rows) if not _lost(r) and not _skip(i, r) for a in [_v(r, "addr")]]   # 不导入的行不参与判断
    parsed = [p for p, _, _ in rs]
    kinds = {p[0] for p in parsed if p}
    if not kinds:
        return None, []
    if any(ZONE.search(a) for p, _, a in rs if p):   # 「4X8003」：有的手册就是协议地址 8003，有的要减 1，文字里看不出来，不猜
        return None, [issue("addr_zone", "error", None, "addr", "地址写成 4X8003 / 3X0001 这种带区号的：有的手册直接就是协议地址（8003），有的要减 1。"
                                                          "请按手册的报文示例确认，把地址改成协议地址（8003），或要减 1 的改成 40001 写法（48003）")]
    if "hex" in kinds:
        if "dec" in kinds:
            return None, [issue("addr_notation", "error", None, "addr", "地址的写法混在一起（有十六进制也有十进制数字），判断不了，请逐个核对地址")]
        return "hex", ([issue("addr_hex", "warn", None, "addr", "地址按十六进制读（表里有 0x / H 或 A–F 写法），没带 0x / H 的（D100、1A、纯数字）"
                                                     "也按十六进制；若是 PLC 的 D 寄存器号或十进制地址会读错，请核对")]
                       if any(p and not re.search(r"0x|[0-9a-f]h", a) for p, _, a in rs) else [])
    # 1xxxx 区只有位 / 没写类型的行才算 40001 写法的证据（寄存器类型的 10100 多半是原始十进制地址）
    plc = sum(bool(z) and (z[1] != 2 or t in (None, "bit")) for p, t, _ in rs if p for z in [_plc(p[1])])
    nums = [int(p[1]) for p in parsed if p]
    if plc == len(nums):
        return "plc", [issue("addr_plc", "warn", None, "addr", "地址按 40001 / 30001 这种从 1 起算的写法减了偏移；"
                                                 "有的设备（如 30775 配 04）直接写协议地址，请核对")]
    if plc:
        return None, [issue("addr_notation", "error", None, "addr", "有的地址像 40001 写法、有的不像，判断不了要不要减偏移，请逐个核对地址")]
    if min(nums) == 1 and len(nums) > 1:
        return "dec", [issue("addr_one_based", "warn", None, "addr", "地址最小是 1、没有 0，可能是从 1 起算的写法（差 1 会读到隔壁的数），请核对")]
    return "dec", []


def resolve_addr(v, mode: str | None) -> tuple[int | None, int | None]:
    """按全表写法换成 (0 起的协议地址, 写法隐含的功能码)。"""
    p = parse_addr(v)
    if not p or mode is None:
        return None, None
    n = p[1] if p[0] != "bare" else int(p[1], 16 if mode == "hex" else 10)
    if mode == "plc":
        return _plc(p[1]) or (None, None)
    return n, None


# ---------- 单格归一 ----------

def parse_fc(v) -> int | None:
    """数字优先（「06 Write Single Holding Register」= 06）；文字和数字对不上（「输入寄存器 03」）返回 None，当认不出。"""
    s = re.sub(r"(?<![a-z])fc\s*", " ", str(v if v is not None else "").lower().strip())   # FC04 / FC 4
    m = re.search(r"(?<![0-9a-z])(?:0x([0-9a-f]{1,2})|([0-9a-f]{1,2})h|(\d{1,2}))(?![0-9a-z])", s)
    n = None if not m else int(m[3]) if m[3] else int(m[1] or m[2], 16)
    for words, ok in ((("保持", "holding"), (3, 6, 16)), (("线圈", "coil"), (1, 5, 15)), (("离散", "discrete", "input status", "输入状态"), (2,)),
                      (("输入", "input"), (4,))):
        if any(w in s for w in words):
            return ok[0] if n is None else n if n in ok else None
    return n


def parse_scale(v) -> tuple[float | None, str | None]:
    """倍率格 → (倍率, 顺带写着的单位)。「0.1」「×0.1」「1/10」「÷100」「0.1A」「0.1倍」「10⁻¹」「2×10^-2」；认不出返回 (None, None)。"""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v), None
    s = re.sub(r"[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+", lambda m: "^" + m[0].translate(str.maketrans("⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹", "-+0123456789")),
               str(v).strip().replace(" ", "").removesuffix("倍"))   # 上标指数 → ^-1
    if m := re.fullmatch(rf"(?:1)?[/÷]({NUM})", s):
        d = float(m[1])
        return (1 / d if d else None), None
    if m := re.fullmatch(rf"[×xX*]?(?:({NUM})[×xX*])?10(?:\^|\*\*)([-+]?\d+)", s):
        return float(m[1] or 1) * float(f"1e{m[2]}"), None
    m = re.fullmatch(rf"[×xX*]?({NUM})([^\d].*)?", s)
    return (float(m[1]), m[2]) if m and not (m[2] or " ")[0] in "^-+×xX*" else (None, None)   # 「10^-2」这类没认出的不拆成单位


def _units() -> set[str]:
    return {x[0] for x in keys().values() if x[0]} | {u for pair in UNIT_CONV for u in pair}


def norm_unit(u) -> str:
    """大小写不同才归一（kwh → kWh）；m / M 是毫和兆，只有全小写 / 全大写才互换（mpa、MPA → MPa；mW、mPa 不动）。"""
    s = str(u or "").strip()
    s = UNIT_ALIASES.get(s.lower(), s)
    hit = [x for x in _units() if x.lower() == s.lower() and ({x[:1], s[:1]} != {"m", "M"} or s.islower() or s.isupper())]
    return s if s in _units() or len(hit) != 1 else hit[0]


def parse_range(v) -> tuple[float, float] | None:
    m = re.search(rf"({NUM})\s*(?:~|～|–|—|至|到|-|,|，)\s*({NUM})", str(v or ""))
    return (float(m[1]), float(m[2])) if m else None


def range_off(text, key: str, scale: float) -> tuple[float, float] | None:
    """量程乘倍率后离这类测点的常见值太远 → (低, 高)，否则 None（没写、认不出、没有常见值的也是 None）。"""
    rng, nom = parse_range(text), NOMINAL.get(key)
    if rng and nom:
        lo, hi = sorted((rng[0] * scale, rng[1] * scale))
        if not lo <= nom <= hi or hi > nom * 1000:
            return lo, hi
    return None


def _custom_key(name, addr, i: int, used: set) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", str(name or "").lower()).strip("_")
    base = slug if len(slug) >= 2 else (re.sub(r"[^a-z0-9]", "_", f"r{addr}") if addr is not None else f"row{i + 1}")   # r-1 → r_1
    key, n = "x_" + base[:40], 1
    while key in used or not CUSTOM_KEY_RE.fullmatch(key):
        n += 1
        key = f"x_{base[:39 - len(str(n))]}_{n}"
    used.add(key)
    return key


# ---------- 逐行检查 ----------

def _skip(i: int, row: dict, fc_zone: int | None = None) -> list[dict]:
    """不导入的行（写寄存器、线圈、暂不支持的类型）→ [skip 问题]；要导入返回 []。fc_zone：地址区号隐含的功能码（00001 区 = 01）。"""
    rw, typ_raw, typ, fc_cell = _squash(_v(row, "rw") or ""), _v(row, "type"), _typ(row), parse_fc(_v(row, "fc"))
    fc_cell = fc_zone if fc_cell is None else fc_cell
    if rw in ("w", "wo", "write", "写", "只写", "writeonly") or fc_cell in (5, 6, 15, 16):
        return [issue("write_only", "skip", i, "rw", "写寄存器，不导入（平台只读，网关只发 03 / 04）")]
    if fc_cell in (1, 2):
        return [issue("coil", "skip", i, "fc", "线圈 / 离散输入（功能码 01 / 02）暂不支持，网关只读 03 / 04")]
    if typ is None and re.search(r"(?i)str|ascii|char|字符|64|double|bcd", str(typ_raw or "")):
        return [issue("type_unsupported", "skip", i, "type", f"数据类型「{typ_raw}」暂不支持（字符串、64 位等），这行不导入")]
    ext = registry.point_types_ext()
    if typ in pointmap.EXT_TYPES and not ext:
        return [issue("type_unsupported", "skip", i, "type", f"数据类型 {typ}（32 位整数）暂不支持，这行不导入")]
    if typ == "bit" and not ext:
        return [issue("type_unsupported", "skip", i, "type", "按位取值的点暂不支持，这行不导入")]
    return []


def check_row(i: int, row: dict, mode: str | None, ks: dict, used: set) -> tuple[list[dict], dict | None]:
    """一行的检查（不含相邻行地址间隔、必填点、整表字节序）。返回 (问题, 测点 | None)。"""
    out: list[dict] = []
    name, typ_raw, fc_raw = _v(row, "name"), _v(row, "type"), _v(row, "fc")
    fc_cell, (addr, fc_addr) = parse_fc(fc_raw), resolve_addr(_v(row, "addr"), mode)
    typ = _typ(row)
    if skip := _skip(i, row, fc_addr if typ in (None, "bit") and not _lost(row) else None):   # 寄存器类型落在 0x / 1x 区不跳过，下面报冲突
        return skip, None
    if typ == "bit":
        out.append(issue("bit_index", "error", i, "type", "按位取值：请补上取寄存器的第几位（0–15）"))
    if typ is None:
        out.append(issue("type_missing", "error", i, "type", f"数据类型「{typ_raw}」认不出，请改成 {' / '.join(pointmap.REG_COUNT)}"
                         if typ_raw is not None else "没写数据类型，请补上"))
    if addr is None:
        if mode is not None or parse_addr(_v(row, "addr")) is None:
            out.append(issue("addr_bad", "error", i, "addr", "地址认不出，请补上"))
    elif not 0 <= addr <= 65535:
        out.append(issue("addr_bad", "error", i, "addr", f"地址 {addr} 超出 0–65535"))
    elif addr + pointmap.REG_COUNT.get(typ, 1) > 65536:
        out.append(issue("addr_bad", "error", i, "addr", f"地址 {addr} 起的 {typ} 占两个寄存器，超出 65535"))
    if fc_addr is not None and fc_cell != fc_addr and (fc_cell is not None or fc_addr in (1, 2)):
        out.append(issue("fc_conflict", "error", i, "fc", f"功能码{'没写' if fc_cell is None else f'写的是 {fc_cell:02d}'}，"
                         f"地址写法却是 {'0143'[fc_addr - 1]}x 区（数据类型 {typ}），请核对"))
    if fc_raw is not None and fc_cell is None:
        out.append(issue("fc_bad", "error", i, "fc", f"功能码「{fc_raw}」认不出或文字和数字对不上，请改成 03 / 04"))
    elif fc_cell is None and fc_addr is None:
        out.append(issue("fc_assumed", "info", i, "fc", "没写功能码，按 03（保持寄存器）读"))
    fc = fc_cell if fc_cell is not None else fc_addr if fc_addr in (3, 4) else 3
    if fc not in (3, 4):
        out.append(issue("fc_bad", "error", i, "fc", f"功能码 {fc} 不是读寄存器（03 / 04）"))

    # 倍率和单位
    sc_cell, unit_cell = _v(row, "scale"), _v(row, "unit")
    unit_cell = None if unit_cell is None else str(unit_cell)   # 29a 原样保留的数字单位格（0.1）也要拆倍率
    scale, unit_in_scale = (1.0, None) if sc_cell is None else parse_scale(sc_cell)
    if scale is None or unit_in_scale and norm_unit(unit_in_scale) not in _units():   # 「1/10 A」「1:10」「1,000」「1位小数」
        out.append(issue("scale_bad", "error", i, "scale", f"倍率「{sc_cell}」认不出，请改成数字"))
        scale, unit_in_scale = 1.0, None
    us, ur = parse_scale(unit_cell) if isinstance(unit_cell, str) and re.match(r"[\d.]", unit_cell) else (None, None)
    # 「1/min」「1/s」是单位本身，不拆；系数为 1 时剩下的得是认得的单位才拆；只写「0.1」也算倍率
    split = us is not None and not (ur or "").startswith("/") and (us != 1 or bool(ur) and norm_unit(ur) in _units())
    u_scale, unit = (us, ur) if split else (None, unit_cell)
    if u_scale is not None:   # 单位里带倍率：「0.01kWh」
        if sc_cell is not None and abs(scale - u_scale) > 1e-12 and scale != 1:
            out.append(issue("scale_conflict", "error", i, "scale", f"倍率 {scale:g} 和单位里写的 {u_scale:g} 不一致，请核对"))
        else:
            out.append(issue("scale_from_unit", "warn", i, "scale", f"单位「{unit_cell}」里带倍率，已拆成倍率 {u_scale:g}，请确认"))
            scale = u_scale
    if unit_in_scale and unit is not None and norm_unit(unit) != norm_unit(unit_in_scale):
        out.append(issue("unit_conflict", "error", i, "unit", f"倍率格写的单位「{unit_in_scale}」和单位「{unit}」不一致，请核对"))
    unit = norm_unit(unit if unit is not None else unit_in_scale)

    # 标准点名（问题 24：对不上的转 x_ 自定义点）
    key = _v(row, "key")
    point = {"addr": addr, "fc": fc, "type": typ} if typ != "bit" else {"addr": addr, "fc": fc, "type": "uint16", "bit": None}
    if isinstance(key, str) and key in ks:
        want = ks[key][0]
        if unit != want and (unit or want):
            k = UNIT_CONV.get((unit, want))
            if not unit:
                out.append(issue("unit_assumed", "warn", i, "unit", f"没写单位，按标准点 {key} 的「{want}」，请确认"))
            elif k is None:
                out.append(issue("unit_mismatch", "error", i, "unit", f"标准点 {key} 的单位是「{want}」，这里是「{unit}」，换算不了，请核对对到的点名"))
            else:
                out.append(issue("unit_convert", "warn", i, "unit", f"单位 {unit} 换成标准点的 {want}，倍率乘 {k:g}，请确认"))
                scale *= k
            unit = want
        point["key"] = key
    else:
        point["key"] = _custom_key(name, addr, i, used)
        point["name"] = str(name or f"寄存器 {addr if addr is not None else i + 1}")[:CUSTOM_NAME_MAX]
        why = f"建议的点名「{key}」不在标准字典里" if key else "对不上标准点名"
        out.append(issue("custom", "info", i, "key", f"{why}，按自定义点 {point['key']} 导入（只显示和画曲线）"))
        if not registry.custom_points():
            out.append(issue("custom_off", "warn", i, "key", "自定义点开关 CUSTOM_POINTS 没开，这个点存得了草稿但发布不了"))
    if sc_cell is None and u_scale is None and typ not in (None, "bit", "float32") and (unit or point["key"].startswith("pf")):
        # 倍率常写在表外的注里，漏了会差 10 倍还看不出来；功率因数没单位，整数寄存器里一定带倍率
        out.append(issue("scale_assumed", "warn", i, "scale", f"没写倍率，按 1 读（读数直接当{unit or '功率因数'}），请核对手册"))
    if not math.isfinite(scale) or scale == 0:
        out.append(issue("scale_bad", "error", i, "scale", f"倍率算下来是 {scale:g}，不能是 0 或无穷大，请核对"))
        scale = 1.0
    point.update(scale=scale, unit=(unit or "")[:32])

    # 数值范围
    if off := range_off(_v(row, "range"), point["key"], scale):
        out.append(issue("range_off", "warn", i, "scale", f"量程乘倍率后是 {off[0]:g}–{off[1]:g} {unit}，这类测点通常在 {NOMINAL[point['key']]:g} 附近，倍率可能不对"))

    # 字节序：原文没写的不猜
    order_raw = _v(row, "order")
    if typ in WIDE:
        point["order"] = ORDERS.get(_squash(order_raw).upper()) if order_raw is not None else None
        if order_raw is not None and _squash(order_raw).upper() in ORDER_AMBIGUOUS:
            out.append(issue("order_ambiguous", "warn", i, "order", f"「{order_raw}」各厂家含义不同（DCBA 或 CDAB），请写明 ABCD / CDAB / BADC / DCBA"))
        elif order_raw is None:
            out.append(issue("order_missing", "info", i, "order", "字节序未说明，留给真机试读时确定"))
        elif point["order"] is None:
            out.append(issue("order_unknown", "warn", i, "order", f"字节序「{order_raw}」认不出，请改成 ABCD / CDAB / BADC / DCBA"))
    return out, point


def spacing_issues(points: list[tuple[int, dict]]) -> list[dict]:
    """数据类型和地址间隔：按功能码分组、地址排序后看相邻两个点。重叠 = error；16 位却和下一个差 2 = warn（可能是 32 位）。"""
    out, cov = [], None   # cov：目前伸得最远的点 (功能码, 起始, 结束, 行, 点)，跟它比才不漏（10 float32 盖住 11）
    ok = sorted((p["fc"], p["addr"], i, p) for i, p in points if p["addr"] is not None and p["type"])
    for k, (f, a, i, p) in enumerate(ok):
        n = pointmap.REG_COUNT.get(p["type"], 1)
        if cov and cov[0] == f and a < cov[2] and not (a == cov[1] and "bit" in p and "bit" in cov[4]):   # 同一寄存器的不同位不算重叠
            c = cov[4]
            out.append(issue("addr_overlap", "error", i, "addr",
                             f"地址和第 {cov[3] + 1} 行重叠（{c['type']} 占 {pointmap.REG_COUNT.get(c['type'], 1)} 个寄存器）"))
        if not cov or cov[0] != f or a + n > cov[2]:
            cov = (f, a, a + n, i, p)
        nxt = ok[k + 1] if k + 1 < len(ok) else None
        if n == 1 and "bit" not in p and nxt and nxt[0] == f and nxt[1] - a == 2:
            out.append(issue("type_spacing", "warn", i, "type", f"和下一个点地址差 2，却标成 16 位（{p['type']}），可能是 32 位类型"))
    return out


def check_rows(rows: list[dict], category: str | None) -> tuple[list[dict], list[dict]]:
    """逐行检查 + 整表检查。返回 (带 issues / point 的行, 整表问题)。"""
    mode, table = address_mode(rows)
    ks, used, per, pts = keys(), set(), [], []
    for i, r in enumerate(rows):
        iss, p = check_row(i, r, mode, ks, used)
        per.append(iss)
        if p:
            pts.append((i, p))
    for x in spacing_issues(pts):
        per[x["row"]].append(x)
    seen: dict[str, int] = {}
    for i, p in pts:
        if p["key"] in seen:
            per[i].append(issue("key_dup", "error", i, "key", f"标准点 {p['key']} 已对给第 {seen[p['key']] + 1} 行"))
        seen.setdefault(p["key"], i)
    orders = {p["order"] for _, p in pts if p.get("order")}
    if len(orders) > 1:
        table.append(issue("order_mixed", "warn", None, "order", f"表里出现几种字节序（{' / '.join(sorted(orders))}），一份点表只能有一种，请核对"))
    for k in REQUIRED_KEYS.get(category or "", ()):
        if k in ks and k not in seen:
            table.append(issue("required_missing", "error", None, "key", f"这类设备必须有标准测点 {k}（{ks[k][1] or k}），没有对上"))
    pmap = dict(pts)
    return [{**r, "issues": per[i], "point": pmap.get(i)} for i, r in enumerate(rows)], table


def check_result(result, category: str | None) -> dict:
    """AI 整理的 result（或只给 rows 列表）→ 加上检查结果。不改原对象。"""
    res = {"rows": result} if isinstance(result, list) else dict(result or {})
    rows = [r for r in res.get("rows") or [] if isinstance(r, dict)]
    res["rows"], res["issues"] = check_rows(rows, category)
    return res
