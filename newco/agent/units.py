"""问答里数字的位数（只在问答里用）：工具结果交给模型之前就取好，模型照抄，回答里看到的和模型看到的是同一个数。

规则照搬看板，不另立一套（两边用同一份 tests/fixtures/num-format.json 对）：
- 瞬时值、读数：web/src/monitor.js 的 fmtNum（kW 10 以上 1 位、以下 2 位；MPa 3 位；°C、% 1 位；电表读数 2 位……）；
- 按天、今日的电量：web/src/energy.js 的 fmtKwh（100 以上取整，以下 1 位）；历史曲线里任意时段的电量同 fmtNum（2 位）。
取位之前先用原值算好相邻两天的差（daily_changes），免得取整后「多 0.9」变成「一样」。
只有两处和看板不同：千分位不加（回答里和标点混）；不是 0 的数取整后成了 0，就多留几位到第一位有效数字（0.004 kW 不写成 0.00）。
"""
from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal

DP = {"MPa": 3, "MPa(G)": 3, "kWh": 2, "V": 1, "%": 1, "°C": 1, "kPa": 1, "dBm": 0, "dB": 1, "Hz": 2, "kvar": 2}


def _round(v: float, dp: int):
    if v and abs(v) < 0.5 * 10 ** -dp:
        dp = -math.floor(math.log10(abs(v)))
    r = float(Decimal(v).quantize(Decimal(1).scaleb(-dp), ROUND_HALF_UP))   # 四舍五入同 JS 的 toFixed；round() 是逢五取偶
    return int(r) if dp == 0 else r


def _is_num(v) -> bool:
    return isinstance(v, float) and math.isfinite(v)   # 整数本来就不用取


def tidy(v, unit: str | None):
    """瞬时值、读数（同 fmtNum）。不是小数的原样返回。"""
    if not _is_num(v):
        return v
    a, unit = abs(v), unit or ""
    dp = DP.get(unit)
    if dp is None:
        if unit == "" and a <= 1.5:
            dp = 2
        elif unit in ("kW", "A"):
            dp = 2 if a < 10 else 1
        else:
            dp = 0 if a >= 1000 else 1 if a >= 100 else 2
    return _round(v, dp)


def tidy_kwh(v):
    """一段时间的电量（同 fmtKwh）。"""
    return _round(v, 0 if abs(v) >= 100 else 1) if _is_num(v) else v


def _stats(st, unit, daily):
    return {k: (tidy_kwh(v) if daily else tidy(v, "kWh")) if k == "kwh" else v if k == "n" else tidy(v, unit) for k, v in st.items()} if isinstance(st, dict) else st


def _series(x, daily=False):
    """历史曲线 / 按日统计里的一条测点。"""
    if not isinstance(x, dict):
        return x
    unit, out = x.get("unit"), dict(x)
    if "stats" in out:
        out["stats"] = _stats(out["stats"], unit, daily)
    if "kwh" in out:
        out["kwh"] = tidy_kwh(out["kwh"]) if daily else tidy(out["kwh"], "kWh")
    if out.get("rows"):
        out["rows"] = [[r[0], *(tidy(v, unit) for v in r[1:])] for r in out["rows"]]
    return out


def daily_changes(days: list[dict]) -> list[dict]:
    """按天结果里每条测点相邻两个有数的日子的差和百分比（有电量比电量，没有比平均值），用取位之前的值算。"""
    seen: dict[str, tuple] = {}
    out = []
    for d in days:
        for x in d.get("series") or []:
            st = x.get("stats") or {}
            src = x if "kwh" in x else st
            v, unit, what = (src["kwh"], "kWh", "电量") if "kwh" in src else (st.get("avg"), x.get("unit"), "平均值")
            if v is None:
                continue
            if (p := seen.get(x["id"])) and p[2:4] == (unit, what):
                diff = float(v) - float(p[1])
                part = [n for n, whole in ((d.get("date"), d.get("whole_day")), (p[0], p[4])) if whole is False]
                out.append({"id": x["id"], "what": what, "date": d.get("date"), "than": p[0], "unit": unit,
                            "diff": tidy_kwh(diff) if what == "电量" else tidy(diff, unit),
                            **({"pct": _round(diff / float(p[1]) * 100, 1)} if p[1] > 0 else {}),
                            **({"partial": f"{part[0]} 还没过完，不是整天对整天，回答里要说明"} if part else {})})
            seen[x["id"]] = (d.get("date"), v, unit, what, d.get("whole_day"))
    return out


def _close(series: list[dict]) -> bool:
    """同一天几块表的电量原值不同、取整后却一样（804.49 和 803.51）：这一天留 2 位，免得答成一样多。"""
    vals = [(str(x.get("id")).split(":", 1)[0], x.get("kwh") if "kwh" in x else (x.get("stats") or {}).get("kwh")) for x in series]
    return any(a != b and v is not None and w is not None and v != w and tidy_kwh(v) == tidy_kwh(w) for a, v in vals for b, w in vals)


def _by_name(v, key=""):
    """总览里不带 unit 的字段：按字段名认单位，认不出的不动。"""
    if isinstance(v, dict):
        if key == "pressure_mpa":
            return {k: tidy(x, "MPa") for k, x in v.items()}
        return {k: _by_name(x, k) for k, x in v.items()}
    if isinstance(v, list):
        return [_by_name(x, key) for x in v]
    if key == "kwh" or key.endswith("_kwh"):
        return tidy_kwh(v)
    if key.endswith("_kw"):
        return tidy(v, "kW")
    return tidy(v, "MPa") if key.endswith("_mpa") or key in ("p_tank", "p_outlet") else v


def tidy_result(name: str, v):
    """一个数据工具的结果。计算类、告警的数是平台算好、写好的，不动。"""
    if not isinstance(v, dict):
        return v
    if name == "get_realtime":
        return {**v, "points": [{**p, "value": tidy(p.get("value"), p.get("unit"))} for p in v.get("points") or []]}
    if name == "get_history":
        return {**v, "series": [_series(x) for x in v.get("series") or []]}
    if name == "get_daily":
        days = v.get("days") or []
        ch = daily_changes(days)
        return {**v, "days": [{**d, "series": [_series(x, not _close(d["series"])) for x in d["series"]]} if d.get("series") else d for d in days],
                **({"changes": ch} if ch else {})}
    return _by_name(v) if name == "get_site_overview" else v
