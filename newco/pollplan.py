"""点表上传预演：逐行校验测点 + 按地址连续自动合并轮询块（规划 3.9，P1-20）。只算不存。

普通上传（Excel / CSV / JSON，前端解析）和以后的 AI 导入共用：调用方给测点行，这里返回
- 每行的问题（included = false 的行没放进点表，例如地址不对、数据类型暂不支持、和前面的行地址重叠）；
- 自动生成的轮询块：按 (功能码, 读周期) 分组，组内地址首尾相接的测点合成一块，每块不超过 125 个寄存器（Modbus 单次读上限），
  不跨过空着的地址（读到设备没定义的寄存器，很多设备整帧报异常）；
- 拼好的点表内容（结构同 pointmap.yaml 的一个模板），以及对它跑一遍发布校验（registry.validate_profile）的结果。

网关按地址把测点归到轮询块（pointmap._load_templates），不看功能码，所以不同功能码的测点地址也不能重叠。
"""
from __future__ import annotations

import re

from . import cfgcheck, registry
from .pointmap import BIT_TYPES, BYTE_ORDERS, EXT_TYPES, REG_COUNT

MAX_REGS = 125          # Modbus 03 / 04 单次最多读 125 个寄存器
FCS = (3, 4)            # 测点类型都是寄存器：保持寄存器 03、输入寄存器 04
MAX_ADDR = 0xFFFF
MIN_INTERVAL_S = 0.1    # 同网关结构白名单 cfgcheck.POLL["interval_s"]
MAX_SCALE = 1e9         # 同 cfgcheck.POINT["scale"]
MAX_POLLS, MAX_POINTS = 64, 512   # 同 cfgcheck.TEMPLATE：一份点表最多 64 个轮询块、512 个测点（tests/test_pollplan.py 核对两边一致）
KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")   # 同 cfgcheck.POINT["key"]：网关只收这种键名


def _row_no(p: dict, i: int) -> int:
    r = p.get("row")
    return r if isinstance(r, int) and r > 0 else i + 1


def _point(p: dict, fc: int, typ: str) -> dict:
    """行 → 点表里的测点（只带非缺省的可选项，和手写点表同一形状）。"""
    out = {"key": p.get("key") or "", "addr": p["addr"], "type": typ, "unit": p.get("unit") or ""}
    if registry.custom_points() and registry.is_custom(out["key"]):   # 自定义点（P2-32）带名称；标准点的名称取字典，不写
        out["name"] = p.get("name") or ""
    if p.get("scale") is not None and p["scale"] != 1:
        out["scale"] = p["scale"]
    if p.get("range") is not None:
        out["range"] = list(p["range"])
    if p.get("counter"):
        out["counter"] = True
    if p.get("note"):
        out["note"] = p["note"]
    if p.get("bit") is not None:
        out["bit"] = p["bit"]
    return out


def _check_row(p: dict) -> tuple[list[str], bool, int | None, str | None]:
    """单行的问题。返回 (问题, 能否放进点表, 功能码, 数据类型)。"""
    errs: list[str] = []
    ok = True
    fc = 3 if p.get("fc") is None else p["fc"]
    if fc not in FCS:
        errs.append(f"功能码 {fc} 不支持（只支持 03 / 04，不填按 03）")
        ok = False
    typ = str(p.get("type") or "").strip().lower()
    ext = registry.point_types_ext()
    n = REG_COUNT.get(typ) if ext or typ not in EXT_TYPES else None
    if n is None:
        errs.append(f"数据类型 {p.get('type')!r} 暂不支持（现在只支持 float32 / uint16 / int16{' / uint32 / int32' if ext else ''}）")
        ok = False
    b = p.get("bit")
    if b is not None and not (ext and typ in BIT_TYPES and type(b) is int and 0 <= b <= 15 and p.get("scale") in (None, 1)):
        errs.append("按位取值（bit）暂不支持" if not ext else
                    f"按位取值（bit）只能用在 {' / '.join(BIT_TYPES)} 上、位号 0–15，且不能再带倍率")
        ok = False
    a = p.get("addr")
    if not isinstance(a, int) or isinstance(a, bool) or not 0 <= a <= MAX_ADDR:
        errs.append("地址缺失或不在 0–65535（0x0000–0xFFFF）范围内")
        ok = False
    elif n is not None and a + n - 1 > MAX_ADDR:
        errs.append(f"地址 0x{a:04X} 起 {n} 个寄存器超出 0xFFFF")
        ok = False
    if p.get("scale") == 0:   # 发布校验和网关白名单都不拦 0，这里不挡就会一路发布、永远上报 0
        errs.append("倍率不能是 0")
        ok = False
    elif p.get("scale") is not None and abs(p["scale"]) > MAX_SCALE:
        errs.append("倍率超出 ±1e9")
        ok = False
    if p.get("interval_s") is not None and p["interval_s"] < MIN_INTERVAL_S:
        errs.append(f"读周期不能小于 {MIN_INTERVAL_S} 秒")
        ok = False
    key = p.get("key") or ""
    if key and not KEY_RE.fullmatch(key):
        errs.append(f"测点键 {key!r} 只能用字母、数字、下划线、点、横线（网关只收这种键名）")
        ok = False
    errs += registry.point_issues({"key": p.get("key") or "", "unit": p.get("unit") or "", "range": p.get("range"),
                                   **({"name": p.get("name") or ""} if registry.is_custom(key) else {})})
    return errs, ok, fc, typ


def make_polls(points: list[dict], fcs: list[int], intervals: list[float | None]) -> list[dict]:
    """测点（已去掉有问题的行，地址互不重叠）→ 轮询块。points[i] 的功能码是 fcs[i]、读周期是 intervals[i]。"""
    groups: dict[tuple, list[tuple[int, int]]] = {}   # 同一寄存器上的几个按位取值测点只占一份
    for p, fc, iv in zip(points, fcs, intervals):
        groups.setdefault((fc, iv), []).append((p["addr"], REG_COUNT[p["type"]]))
    polls = []
    for (fc, iv), spans in groups.items():
        cur = None
        for a, n in sorted(spans):
            if cur and a + n <= cur["start"] + cur["count"]:   # 已在块里（同一寄存器的另一位）
                continue
            if cur and a == cur["start"] + cur["count"] and a + n - cur["start"] <= MAX_REGS:
                cur["count"] = a + n - cur["start"]
                continue
            cur = {"fc": fc, "start": a, "count": n}
            if iv is not None:
                cur["interval_s"] = iv
            polls.append(cur)
    polls.sort(key=lambda x: (x["fc"], x["start"], x.get("interval_s") or 0))
    return polls


def gateway_problems(content: dict) -> list[str]:
    """拼好的点表过一遍网关收配置时的结构白名单（cfgcheck.TEMPLATE / POLL / POINT）。发布校验（registry.validate_profile）不查
    块数、测点数这些上限，不提前报的话草稿能存能发布，要到项目提交配置时才被拒。"""
    errs: list[str] = []
    if len(content.get("polls") or []) > MAX_POLLS:
        errs.append(f"轮询块 {len(content['polls'])} 个，超过网关上限 {MAX_POLLS}：地址太分散，拆成几份点表或把地址排连续")
    if len(content.get("points") or []) > MAX_POINTS:
        errs.append(f"测点 {len(content['points'])} 个，超过网关上限 {MAX_POINTS}：拆成几份点表")
    wl: list[str] = []
    if cfgcheck._obj(wl, "点表", content, cfgcheck.TEMPLATE, required=("points",)):
        for j, pl in enumerate(content.get("polls") or []):
            cfgcheck._obj(wl, f"polls[{j}]", pl, cfgcheck.POLL, required=("fc", "start", "count"))
        for j, pt in enumerate(content.get("points") or []):
            cfgcheck._obj(wl, f"points[{j}]（{pt.get('key')}）", registry.gateway_point(pt), cfgcheck.POINT, required=("key",))
    return errs + [f"网关结构校验：{e}" for e in wl if not e.startswith(("点表.polls ", "点表.points "))]


def plan(rows: list[dict], byte_order: str | None = None, manual: str | None = None) -> dict:
    """rows：测点行（key、addr、fc、type、unit、scale、interval_s、range、counter、note、row）。返回
    {rows: [{row, included, errors}], polls, content, errors, stats}。"""
    out_rows, keep, fcs, ivs = [], [], [], []
    spans: list[tuple[int, int, int, int]] = []        # (起, 文件里的顺序, 止, 行在 out_rows 的下标)
    for i, p in enumerate(rows):
        errs, ok, fc, typ = _check_row(p)
        no = _row_no(p, i)
        out_rows.append({"row": no, "included": ok, "errors": errs, "_p": p, "_fc": fc, "_typ": typ})
        if ok:
            spans.append((p["addr"], i, p["addr"] + REG_COUNT[typ], i))
    # 地址重叠（不分功能码，见模块说明）：按起始地址扫一遍，和前面已收下的、结束最晚的那行比；同一起始地址时文件里先出现的留下。
    # 例外：同一个 16 位寄存器上取不同位的几行（bit 各不相同，功能码和读周期也相同，否则会分到两个块、各读一遍）不算重叠
    spans.sort()
    end, owner, bit_reg, bits = -1, None, None, set()
    for a, _, b, idx in spans:
        r = out_rows[idx]
        bit = r["_p"].get("bit")
        if a < end and not (bit is not None and (a, r["_fc"], r["_p"].get("interval_s")) == bit_reg and bit not in bits):
            out_rows[idx]["errors"].append(f"地址 0x{a:04X} 和第 {owner} 行重叠（网关按地址归块，不区分功能码）")
            out_rows[idx]["included"] = False
            continue
        if a < end:
            bits.add(bit)
            continue
        end, owner = b, out_rows[idx]["row"]
        bit_reg, bits = ((a, r["_fc"], r["_p"].get("interval_s")), {bit}) if bit is not None else (None, set())
    # 测点键重复：在重叠之后、按文件顺序查；没放进点表的行不占测点键（「不导入」不会把后面同键的好行一起丢）
    seen: dict[str, int] = {}
    for r in out_rows:
        key = r["_p"].get("key") or ""
        if not (r["included"] and key):
            continue
        if key in seen:
            r["errors"].append(f"测点 {key} 和第 {seen[key]} 行重复")
            r["included"] = False
        else:
            seen[key] = r["row"]
    for r in out_rows:
        p = r.pop("_p")
        fc, typ = r.pop("_fc"), r.pop("_typ")
        if r["included"]:
            keep.append(_point(p, fc, typ))
            fcs.append(fc)
            ivs.append(p.get("interval_s"))
    polls = make_polls(keep, fcs, ivs)
    content: dict = {}
    errors: list[str] = []
    if byte_order:
        if byte_order.upper() in BYTE_ORDERS:
            content["byte_order"] = byte_order.upper()
        else:
            errors.append(f"字节序 {byte_order!r} 不认识（ABCD / CDAB / BADC / DCBA）")
    if manual:
        content["manual"] = manual
    content["polls"] = polls
    content["points"] = keep
    errors += registry.validate_profile(content)
    gw = gateway_problems(content) if keep else []
    return {"rows": out_rows, "polls": polls, "content": content, "errors": errors, "gateway_errors": gw,
            "stats": {"rows": len(rows), "points": len(keep), "polls": len(polls),
                      "registers": sum(x["count"] for x in polls)}}
