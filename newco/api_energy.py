"""P1-15 看板「用能分析」接口（规划 3.6 条目 9；口径见 newco/energy.py 文件头）。只读。

GET /api/stations/{station}/energy/breakdown   总用电、分项合计、未分项，以及按大类 / 细分 / 设备 / 区域切分的各项
GET /api/stations/{station}/energy/trend       按日或按小时，每个大类一条（含「未分项」），画堆叠柱

开关：和用电配置同一个 ENERGY_CONFIG（关时 404，看板菜单也不出）；总览「今日电量」的口径不受开关影响。
权限：同历史曲线——{station} = 站码或 id，按管辖范围校验（越权 403）；属于能源管理模块（PRODUCT_ENFORCE=1 且项目没开通 → 403
product_not_enabled）；年费许可同历史曲线等其他看板接口，不拦（许可停服只停 AI 和报告，newco/license.py）。
预设范围的结果按 (站, 参数) 缓存 60 秒（最多 256 条，过期清理）；自定义范围不缓存（规划：先现算加缓存，一个项目超过 100 块表再考虑每日预算表）。
"""
from __future__ import annotations

import threading
import time as _time
import zlib
from collections import OrderedDict
from datetime import date, datetime, timezone
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from . import api as A
from . import api_admin_energy
from . import energy as E
from .apidoc import T, perm
from .errors import ApiError

router = APIRouter()
PAGE = "energy_analysis"
CACHE_S = 60
CACHE_MAX = 256
STATEMENT_MS = 15_000
HOUR_TREND_MAX_DAYS = 31
RATE = "无单独限流（走全局会话鉴权）；预设范围（range）同一项目同样的参数 60 秒内返回缓存结果，自定义 start / end 每次现算。"


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


def _errs() -> dict:
    return {400: {"description": "参数不合法：range / start / end / by / category / subitem / interval（invalid_time_range、bad_request）"},
            403: {"description": "没有该站权限（out_of_scope），或项目没开通能源管理模块（product_not_enabled，PRODUCT_ENFORCE=1 时）"},
            404: {"description": "功能未开启（ENERGY_CONFIG，feature_disabled），或站 / 大类 / 细分不存在（not_found）"}}


def _doc() -> dict:
    return {**perm.station(), "x-rate-limit": RATE}


# ---------- 模型 ----------
class Figure(BaseModel):
    kwh: float = _F("电量 kWh（数据不全时是有数据部分的和，不外推）")
    meters: int = _F("参与计算的电表块数")
    incomplete: bool = _F("数据不全：有电表在区间里缺小时（界面标「数据不全」）")
    coverage: float | None = _F("覆盖率 = 有数据的小时 / 应有的小时（0–1）；没有应有的小时为 null")
    estimated: bool = _F("有电表只有功率、按功率积分估算（界面标「按功率估算」）")
    jumps: int = _F("读数回退 / 跳变不计的次数（每次算一次分段）")


class TotalFigure(Figure):
    source: str = _F("total_meters = 总表之和（多块相加）；all_meters = 没有总表，用全部分表之和")


class Unclassified(BaseModel):
    kwh: float | None = _F("未分项 = 总表之和 − 已归类分表之和；超出容差的负数不给数（null），−容差..0 给 0")
    over_total: bool = _F("分表之和超过总表（低于 −容差，容差 = max(总表 × 2 %, 1 kWh)，可配置）")
    message: str | None = _F("over_total 时的提示「分表之和超过总表，请检查」")
    incomplete: bool = _F("总表或分表有数据不全")


class Item(BaseModel):
    key: str = _F("切分键：大类编码 / 细分 id / 电表位号（按设备、按电表）/ 区域 id；_uncategorized = 未归类分表（只在没有总表时按大类出现）；"
                  "none = 没有细分 / 没有区域（按细分时可原样作为 subitem=none 下钻）")
    name: str = _F("显示名；按设备时有计量对象显示设备名，没有显示电表名")
    kwh: float = _F("电量 kWh")
    share: float | None = _F("占比（0–1）：按大类 / 区域 / 电表时分母 = 总用电和分表之和（按大类是分项合计）中较大的一个；按细分 / 设备时分母 = 本层各项之和")
    meters: int = _F("电表块数")
    incomplete: bool = _F("数据不全")
    coverage: float | None = _F("覆盖率（0–1）")
    estimated: bool = _F("按功率估算")
    jumps: int = _F("读数回退 / 跳变不计的次数")
    meter_code: str | None = _F("按设备、按电表时：电表位号（点进去看这块表的历史曲线）；其他切分为 null")
    device_code: str | None = _F("按设备、按电表时：计量对象的设备位号；没有计量对象为 null")
    avg_kw: float | None = _F("按设备、按电表时：平均功率 kW = 电量 / 有数据的实际时长（当前小时按已过时长）")
    parent_id: int | None = _F("按区域时：上级区域 id（前端可按它汇总到上级）")


class Prev(BaseModel):
    start: datetime = _F("上一个同长周期的开始（站点时区）")
    end: datetime = _F("上一个同长周期的结束（不含）")
    total_kwh: float = _F("上一周期的总用电（同本期口径：有总表用总表）")
    incomplete: bool = _F("上一周期数据不全（这时环比仅供参考）")


_ITEM = {"key": "hvac", "name": "暖通空调", "kwh": 812.4, "share": 0.62, "meters": 2, "incomplete": False, "coverage": 1.0,
         "estimated": False, "jumps": 0, "meter_code": None, "device_code": None, "avg_kw": None, "parent_id": None}
_FIG = {"kwh": 1310.2, "meters": 1, "incomplete": False, "coverage": 1.0, "estimated": False, "jumps": 0}
_BREAKDOWN = {
    "station_id": 7, "tz": "Asia/Shanghai", "computed_at": "2026-12-09T15:20:08+08:00", "start": "2026-12-09T00:00:00+08:00", "end": "2026-12-09T15:20:00+08:00",
    "by": "category", "category": None, "subitem": None,
    "total": {**_FIG, "source": "total_meters"}, "classified": {**_FIG, "kwh": 812.4, "meters": 2},
    "unclassified": {"kwh": 497.8, "over_total": False, "message": None, "incomplete": False},
    "no_total": False, "no_total_message": None, "no_point_meters": 0, "uncapped_meters": 0, "items": [_ITEM],
    "prev": {"start": "2026-12-08T00:00:00+08:00", "end": "2026-12-08T15:20:00+08:00", "total_kwh": 1288.0, "incomplete": False}}


class BreakdownOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_BREAKDOWN]})
    station_id: int = _F("项目（站）id")
    tz: str = _F("站点时区（自然日按它切）")
    computed_at: datetime = _F("什么时候算的（站点时区；预设范围 60 秒内的请求返回同一次结果，时间不变）")
    start: datetime = _F("统计开始（含）")
    end: datetime = _F("统计结束（不含；不晚于现在）")
    by: str = _F("切分方式 category / subitem / device / area / meter")
    category: str | None = _F("下钻用的大类编码")
    subitem: str | None = _F("下钻用的细分（id 或 none）")
    total: TotalFigure = _F("总用电：有总表 = 总表之和（多块相加）；没有总表 = 全部分表之和")
    classified: Figure = _F("分项合计：已归类（填了大类）的分表之和")
    unclassified: Unclassified | None = _F("未分项；没有总表时为 null（不显示未分项）")
    no_total: bool = _F("项目没有配置在用的总表")
    no_total_message: str | None = _F("no_total 时的提示「未配置总表」")
    no_point_meters: int = _F("没有总表时，电能、功率测点都没有、不计入总用电的分表块数（总览今日电量同一取表规则）")
    uncapped_meters: int = _F("没有任何功率依据（额定功率、max_kw、实测功率都没有）、只能识别回退不能识别跳变的电表块数")
    items: list[Item] = _F("各项，按电量从大到小（一个项目一次取全，不分页）")
    prev: Prev = _F("上一个同长周期（环比用）")


_TREND = {"station_id": 7, "tz": "Asia/Shanghai", "computed_at": "2026-12-09T15:20:08+08:00", "interval": "day", "start": "2026-12-03T00:00:00+08:00",
          "end": "2026-12-09T15:20:00+08:00", "buckets": ["2026-12-03T00:00:00+08:00"],
          "series": [{"key": "hvac", "name": "暖通空调", "kwh": [812.4], "incomplete": [False], "over_total": [False]}],
          "total": {"key": "_total", "name": "总用电", "kwh": [1310.2], "incomplete": [False], "over_total": [False]},
          "no_total": False}


class Series(BaseModel):
    key: str = _F("大类编码；_unclassified = 未分项（有总表时）；_uncategorized = 未归类分表（没有总表时）；_total = 总用电")
    name: str = _F("显示名")
    kwh: list[float | None] = _F("每格电量 kWh，和 buckets 一一对应；未分项超出容差时为 null")
    incomplete: list[bool] = _F("每格是否数据不全")
    over_total: list[bool] = _F("每格分表之和是否超过总表（只有未分项这条会是 true）")


class TrendOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_TREND]})
    station_id: int = _F("项目（站）id")
    tz: str = _F("站点时区")
    computed_at: datetime = _F("什么时候算的（站点时区；预设范围 60 秒内的请求返回同一次结果，时间不变）")
    interval: str = _F("day / hour")
    start: datetime = _F("统计开始（含）")
    end: datetime = _F("统计结束（不含；不晚于现在）")
    buckets: list[datetime] = _F("每格的开始时刻（站点时区）")
    series: list[Series] = _F("每个大类一条（按大类排序），最后是未分项（或未归类），用来画堆叠柱")
    total: Series = _F("总用电（同 breakdown 的 total 口径）")
    no_total: bool = _F("项目没有配置在用的总表（这时没有未分项这条）")


# ---------- 公共 ----------
def _station(request: Request, station: str) -> dict:
    if not api_admin_energy.enabled():
        raise ApiError(404, "用能分析未开启", "feature_disabled")
    st = A.current_station(request, station_id=station, station=None)
    A.require_product(st, PAGE)
    return st


def _window(st: dict, range_, start, end, now=None):
    tz = ZoneInfo(st["tz"])
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    try:
        t0, t1, p0, p1 = E.resolve(range_, start, end, tz, now)
    except ValueError as e:
        raise ApiError(400, str(e), "invalid_time_range") from e
    return tz, now, t0, t1, p0, p1


def _limited(fn):
    with A.pool.connection() as c, c.transaction():
        c.execute(f"SET LOCAL statement_timeout = {int(STATEMENT_MS)}")
        return fn(c)


_cache: OrderedDict[str, tuple[float, object]] = OrderedDict()
_cache_lock = threading.Lock()
KEY_LOCKS = 64
_key_locks = tuple(threading.Lock() for _ in range(KEY_LOCKS))   # 固定条数的分段锁：键怎么变，锁都不会增多


def _key_lock(key: str) -> threading.Lock:
    return _key_locks[zlib.crc32(key.encode()) % KEY_LOCKS]


def cached(key: str, fn, cacheable: bool):
    """只缓存预设范围（键里没有用户随意填的日期；category / subitem 在调用前已校验过存在）：
    最多 CACHE_MAX 条、CACHE_S 秒过期，写入时清掉过期的，超出按最久未用淘汰。自定义范围每次现算。鉴权在调用之前做完。"""
    if not cacheable:
        return fn()
    now = _time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_S:
            _cache.move_to_end(key)
            return hit[1]
        lock = _key_lock(key)   # 同键并发合并：同一时刻只有一个请求在算（同一把分段锁；锁的条数固定）
    with lock:
        with _cache_lock:
            hit = _cache.get(key)
            if hit and _time.monotonic() - hit[0] < CACHE_S:
                _cache.move_to_end(key)
                return hit[1]
        val = fn()
        _store(key, val)
    return val


def _store(key: str, val) -> None:
    with _cache_lock:
        now = _time.monotonic()
        for k in [k for k, (t, _) in _cache.items() if now - t >= CACHE_S]:
            del _cache[k]
        _cache[key] = (now, val)
        _cache.move_to_end(key)
        while len(_cache) > CACHE_MAX:
            _cache.popitem(last=False)


def _iso(t: datetime, tz) -> str:
    return t.astimezone(tz).isoformat(timespec="seconds")


def _item(key, name, a: E.Agg, denom: float, **more) -> dict:
    return {"key": str(key), "name": name, **{k: v for k, v in a.out().items() if k != "meters"}, "meters": a.meters,
            "share": round(a.kwh / denom, 4) if denom > 0 else None,
            "meter_code": None, "device_code": None, "avg_kw": None, "parent_id": None, **more}


def _group(meters, key_fn) -> dict:
    out: dict = {}
    for m in meters:
        out.setdefault(key_fn(m), []).append(m)
    return out


def breakdown_data(c, st: dict, tz, now, t0, t1, p0, p1, by: str, category: str | None, subitem: str | None) -> dict:
    meters = E.load_meters(c, st["id"])
    calcs = E.compute(c, meters, t0, t1, now, tz)
    s = E.station_summary(meters, calcs)
    total, classified = s.pop("_total"), s.pop("_classified")
    totals, subs = E.split(meters)
    items: list[dict] = []
    if by == "category":
        denom = max(total.kwh, classified.kwh)
        for code, ms in _group([m for m in subs if m.category], lambda m: m.category).items():
            items.append(_item(code, ms[0].category_name or code, E.agg(ms, calcs), denom))
        if s["no_total"]:   # 没有总表：合计 = 全部分表之和，未归类的分表单列一项，各项加起来等于合计
            unc = [m for m in subs if not m.category]
            if unc:
                items.append(_item(E.UNCATEGORIZED, E.NAMES[E.UNCATEGORIZED], E.agg(unc, calcs), denom))
    elif by == "meter":   # 每块在用电表一项：总表、已归类和未归类的分表都在（AI 问询查某块表的按天电量用）；分母同按区域
        denom = max(total.kwh, E.agg(subs, calcs).kwh)
        for m in meters:
            a = E.agg([m], calcs)
            items.append(_item(m.code, m.label, a, denom, meter_code=m.code, device_code=m.measures_code,
                               avg_kw=round(a.kwh / a.hours, 3) if a.hours > 0 else None))
    elif by == "area":   # 全部分表（归类与否都算），分母不小于它们的和
        denom = max(total.kwh, E.agg(subs, calcs).kwh)
        for aid, ms in _group(subs, lambda m: m.area_id).items():
            items.append(_item(E.NONE if aid is None else aid, ms[0].area_name or "未划区域", E.agg(ms, calcs), denom,
                               parent_id=ms[0].area_parent_id))
    else:
        scope = [m for m in subs if m.category == category]
        if subitem is not None:
            scope = [m for m in scope if (m.subitem_id is None if subitem == E.NONE else str(m.subitem_id) == subitem)]
        if by == "subitem":
            groups = _group(scope, lambda m: m.subitem_id)
            aggs = {k: E.agg(ms, calcs) for k, ms in groups.items()}
            denom = sum(a.kwh for a in aggs.values())
            for k, ms in groups.items():
                items.append(_item(E.NONE if k is None else k, ms[0].subitem_name or "未细分", aggs[k], denom))
        else:   # device
            aggs = {m.id: E.agg([m], calcs) for m in scope}
            denom = sum(a.kwh for a in aggs.values())
            for m in scope:
                a = aggs[m.id]
                items.append(_item(m.code, m.label, a, denom, meter_code=m.code, device_code=m.measures_code,
                                   avg_kw=round(a.kwh / a.hours, 3) if a.hours > 0 else None))
    items.sort(key=lambda x: (-x["kwh"], x["key"]))
    use = E.pick_total(meters)[0]
    prev = E.agg(use, E.compute(c, use, p0, p1, now, tz))
    return {"station_id": st["id"], "tz": st["tz"], "computed_at": _iso(now, tz), "start": _iso(t0, tz), "end": _iso(t1, tz), "by": by, "category": category,
            "subitem": subitem, **s, "items": items,
            "prev": {"start": _iso(p0, tz), "end": _iso(p1, tz), "total_kwh": round(prev.kwh, 3), "incomplete": prev.incomplete}}


def _check_drill(c, st: dict, by: str, category: str | None, subitem: str | None) -> str | None:
    """校验下钻参数，返回规范的 subitem（none 或不带前导零的十进制 id）：过滤和缓存键都用它，
    「01」这类别名和「1」是同一个键；只认 ASCII 数字，全角 / 其它文字的数字报 400。category 按库里编码原样精确匹配，没有别名。"""
    if by in ("category", "area", "meter"):
        if category is not None or subitem is not None:
            raise ApiError(400, f"by={by} 不带 category / subitem", "bad_request")
        return None
    if category is None:
        raise ApiError(400, f"by={by} 要给 category", "bad_request")
    if by == "subitem" and subitem is not None:
        raise ApiError(400, "by=subitem 不带 subitem", "bad_request")
    if c.execute("SELECT 1 FROM energy_category WHERE code = %s", (category,)).fetchone() is None:
        raise ApiError(404, f"大类 {category} 不存在", "not_found")
    if subitem is None or subitem == E.NONE:
        return subitem
    if not (subitem.isascii() and subitem.isdigit()):
        raise ApiError(400, "subitem 要是细分 id（数字）或 none", "bad_request")
    sid = int(subitem)
    if c.execute("SELECT 1 FROM energy_subitem WHERE id = %s AND category_code = %s AND (station_id IS NULL OR station_id = %s)",
                 (sid, category, st["id"])).fetchone() is None:
        raise ApiError(404, f"细分 {sid} 不存在或不属于大类 {category}", "not_found")
    return str(sid)


RangeQ = Query(None, description="预设范围：today / yesterday / 7d（近 7 天含今天）/ this_month / last_month；和 start / end 二选一，都不给 = today")
StartQ = Query(None, description="自定义开始日期 YYYY-MM-DD（站点时区，含当天）")
EndQ = Query(None, description="自定义结束日期 YYYY-MM-DD（含当天；晚于现在的部分截到现在），跨度不超过 366 天")


@router.get("/api/stations/{station}/energy/breakdown", tags=[T.ENERGY], response_model=BreakdownOut, summary="用能分项",
            responses=_errs(), openapi_extra=_doc())
def energy_breakdown(station: Annotated[str, Path(description="站码或站 id")], request: Request,
                     range: Literal["today", "yesterday", "7d", "this_month", "last_month"] | None = RangeQ,  # noqa: A002
                     start: date | None = StartQ, end: date | None = EndQ,
                     by: Literal["category", "subitem", "device", "area", "meter"] = Query("category", description="切分：category 按大类；subitem 按某大类下的细分（要 category）；device 按设备（要 category，可再给 subitem）；area 按区域（全部分表）；meter 每块在用电表一项（总表、未归类分表也在，不分大类；总表和分表会重复计量，各项 share 不可相加）"),
                     category: str | None = Query(None, max_length=40, description="下钻的大类编码（by = subitem / device）"),
                     subitem: str | None = Query(None, max_length=20, description="下钻的细分 id，none = 这个大类里没填细分的表（by = device）")):
    """总用电、分项合计、未分项和各项电量 / 占比 / 数据不全标记，以及上一个同长周期的总用电（环比）。

    口径：电能表小时末值相邻相减、按站点时区自然日汇总；回退 / 跳变不计（jumps）；缺小时标 incomplete 并给覆盖率；
    只有功率的表按功率积分估算（estimated）。未分项 = 总表之和 − 已归类分表之和，超出容差的负数不给数、over_total = true；
    没有总表时合计 = 全部分表之和、不给未分项、no_total = true。只算在用的电表。"""
    st = _station(request, station)
    if range is None and start is None and end is None:
        range = "today"  # noqa: A001
    tz, now, t0, t1, p0, p1 = _window(st, range, start, end)

    with A.pool.connection() as c:   # 先校验下钻参数（不存在的大类 / 细分报错），缓存键和键锁因此只有有限多个
        subitem = _check_drill(c, st, by, category, subitem)

    def run():
        return _limited(lambda c: breakdown_data(c, st, tz, now, t0, t1, p0, p1, by, category, subitem))
    return cached(f"energy-bd:{st['id']}:{range}:{by}:{category}:{subitem}", run, range is not None)


def trend_data(c, st: dict, tz, now, t0, t1, interval: str) -> dict:
    meters = E.load_meters(c, st["id"])
    calcs = E.compute(c, meters, t0, t1, now, tz)
    totals, subs = E.split(meters)
    has_total = bool(totals)
    if interval == "day":
        spans = E.day_buckets(t0, t1, tz)
    else:
        spans = [(b, b + E.HOUR) for b, _ in E.slots(t0, t1, now, tz)]
    index = {h: i for i, (a, b) in enumerate(spans) for h in E.hour_set(a, b)}   # 小时格 → 第几格
    n = len(spans)
    cats = sorted({(m.category_sort, m.category, m.category_name) for m in subs if m.category})

    def line(key, name, ms):
        aggs = E.agg_buckets(ms, calcs, index, n)
        return {"key": key, "name": name, "kwh": [round(a.kwh, 3) for a in aggs], "incomplete": [a.incomplete for a in aggs],
                "over_total": [False] * len(aggs)}, aggs
    series = []
    cls_aggs = [E.Agg() for _ in range(n)]
    for _, code, cname in cats:
        ln, aggs = line(code, cname or code, [m for m in subs if m.category == code])
        series.append(ln)
        for x, a in zip(cls_aggs, aggs):
            x.kwh += a.kwh
            x.present += a.present
            x.expected += a.expected
    total_ln, total_aggs = line("_total", "总用电", E.pick_total(meters)[0])
    if has_total:
        un = [E.unclassified(t, c_) for t, c_ in zip(total_aggs, cls_aggs)]
        series.append({"key": E.UNCLASSIFIED, "name": E.NAMES[E.UNCLASSIFIED], "kwh": [u["kwh"] for u in un],
                       "incomplete": [u["incomplete"] for u in un], "over_total": [u["over_total"] for u in un]})
    else:
        unc = [m for m in subs if not m.category]
        if unc:
            series.append(line(E.UNCATEGORIZED, E.NAMES[E.UNCATEGORIZED], unc)[0])
    return {"station_id": st["id"], "tz": st["tz"], "computed_at": _iso(now, tz), "interval": interval, "start": _iso(t0, tz), "end": _iso(t1, tz),
            "buckets": [_iso(a, tz) for a, _ in spans], "series": series, "total": total_ln, "no_total": not has_total}


@router.get("/api/stations/{station}/energy/trend", tags=[T.ENERGY], response_model=TrendOut, summary="用能趋势（堆叠柱）",
            responses=_errs(), openapi_extra=_doc())
def energy_trend(station: Annotated[str, Path(description="站码或站 id")], request: Request,
                 range: Literal["today", "yesterday", "7d", "this_month", "last_month"] | None = RangeQ,  # noqa: A002
                 start: date | None = StartQ, end: date | None = EndQ,
                 interval: Literal["day", "hour"] = Query("day", description="day 按站点时区自然日；hour 按小时（跨度不超过 31 天）")):
    """按日或按小时，每个大类一条电量序列，外加未分项（有总表时，= 该格总表 − 该格已归类分表，超出容差的格为 null、over_total）
    或未归类分表（没有总表时），以及总用电一条。口径同 breakdown，每格单独标数据不全。"""
    st = _station(request, station)
    if range is None and start is None and end is None:
        range = "7d"  # noqa: A001
    tz, now, t0, t1, _, _ = _window(st, range, start, end)
    if interval == "hour" and (t1 - t0).total_seconds() > HOUR_TREND_MAX_DAYS * 86400:
        raise ApiError(400, f"按小时最多 {HOUR_TREND_MAX_DAYS} 天", "invalid_time_range")
    return cached(f"energy-tr:{st['id']}:{range}:{interval}", lambda: _limited(lambda c: trend_data(c, st, tz, now, t0, t1, interval)),
                  range is not None)
