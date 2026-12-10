"""用电分类的口径参数和电量计算（P1-13a 放容差配置，P1-15 用能分析计算；规划 3.5 口径、3.6 条目 9）。

「分表之和超过总表」按时段电量判（决策 #10）：容差 = max(总表电量 × 比例, 下限 kWh)；
差值在 −容差..0 之间未分项显示 0、不提示，低于 −容差提示「分表之和超过总表，请检查」；实时功率不做此提示。
比例和下限由环境变量配置，缺省 2 % 和 1 kWh；值不合法时用缺省值。

电量口径（规划 3.6）：
- 电能表累计读数为准：小时聚合 telemetry_1h 每小时的末值 last_v，相邻两小时相减得这一小时的电量；上一小时没有数时，
  只算这一小时内的首值到末值（缺掉的那一小时不往后挪，也不摊）。按站点时区的自然日 / 月汇总（不用按 UTC 切天的 telemetry_1d）。
- 读数回退 / 跳变（换表、改变比）：差值 < 0，或超过物理上限 max(0.05, kW × 1 h × 1.5)（同原来今日电量的规则）→ 这一小时不计，
  算一次分段，计数返回。kW 依次取：计量对象的额定功率 rated_kw → 用电配置 max_kw → 电表自己的 rated_kw →
  这块表这一小时和上一小时实测功率 p_total 的最大值；都没有时不设上限（只认回退），计入 uncapped_meters。
- 只有功率、没有电能读数的表：每小时平均功率 × 时长（当前小时按已过的时长），标 estimated。
- 缺数：某表在区间里有小时没数据 → 所在项标 incomplete，覆盖率 = 有数据的小时 / 应有的小时。还没结束的当前小时
  有数据就算进去，没数据不算缺（刚过整点还没上报）。
- 只算在用的电表（已移出的不算，同看板其他地方）；计算不读 parent_meter_id（决策 #10）。
- 时区不是整点偏移的站（如 +05:30）：小时聚合是 UTC 整点，自然日边界向前取整到整点（只影响这类站，现有站都是北京时间）。
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

log = logging.getLogger("energy")
TOL_PCT_ENV, TOL_MIN_ENV = "ENERGY_OVER_TOTAL_TOL_PCT", "ENERGY_OVER_TOTAL_TOL_MIN_KWH"
TOL_PCT_DEFAULT, TOL_MIN_DEFAULT = 2.0, 1.0
HOUR = timedelta(hours=1)
CAP_FACTOR, CAP_FLOOR_KWH = 1.5, 0.05     # 物理上限 = max(0.05, kW × 时长 × 1.5)，沿用原来今日电量的规则
E_KEY, P_KEY = "energy_imp_kwh", "p_total"
OVER_TOTAL_MSG = "分表之和超过总表，请检查"
NO_TOTAL_MSG = "未配置总表"
UNCLASSIFIED, UNCATEGORIZED = "_unclassified", "_uncategorized"
NONE = "none"                      # 没有细分 / 没有区域：items 的 key 和下钻参数 subitem 同一个写法
NAMES = {UNCLASSIFIED: "未分项", UNCATEGORIZED: "未归类"}


def _env(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        v = float(raw)
    except ValueError:
        v = -1.0
    if not 0 <= v < float("inf"):
        log.warning("%s=%r 不合法，用缺省值 %s", name, raw, default)
        return default
    return v


def over_total_tolerance_kwh(total_kwh: float) -> float:
    """分表之和超过总表的容差（kWh）：max(总表电量 × 比例 / 100, 下限)。"""
    return max(abs(total_kwh) * _env(TOL_PCT_ENV, TOL_PCT_DEFAULT) / 100.0, _env(TOL_MIN_ENV, TOL_MIN_DEFAULT))


# ---------------------------------------------------------------------------
# 电表清单
# ---------------------------------------------------------------------------
@dataclass
class Meter:
    id: int
    code: str
    name: str
    is_total: bool = False
    category: str | None = None
    category_name: str | None = None
    category_sort: int = 0
    subitem_id: int | None = None
    subitem_name: str | None = None
    area_id: int | None = None
    area_name: str | None = None
    area_parent_id: int | None = None
    measures_code: str | None = None
    measures_name: str | None = None
    cap_kw: float | None = None        # 静态上限：计量对象额定 → max_kw → 电表额定；None = 用实测功率或不设
    e_pid: int | None = None
    p_pid: int | None = None

    @property
    def label(self) -> str:
        """有计量对象显示设备名，没有显示电表名（规划 3.6 页面最下一层）。"""
        return self.measures_name or self.name


def _kw(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f > 0 and f != float("inf") else None


def static_cap_kw(measured_rated, max_kw, meter_rated) -> float | None:
    """物理上限用的功率：计量对象额定功率 → 用电配置 max_kw → 电表自己的 rated_kw；都没有为 None。"""
    for v in (measured_rated, max_kw, meter_rated):
        k = _kw(v)
        if k is not None:
            return k
    return None


METERS_SQL = (
    "SELECT d.id, d.code, d.name, coalesce(em.is_total, false), em.category_code, cat.name, coalesce(cat.sort, 0), "
    "  em.subitem_id, sub.name, coalesce(m.area_id, d.area_id), ar.name, ar.parent_id, m.code, m.name, "
    "  m.rated->>'rated_kw', em.max_kw::float, d.rated->>'rated_kw', "
    f"  (SELECT p.id FROM point p WHERE p.device_id = d.id AND p.key = '{E_KEY}'), "
    f"  (SELECT p.id FROM point p WHERE p.device_id = d.id AND p.key = '{P_KEY}') "
    "FROM device d LEFT JOIN energy_meter em ON em.device_id = d.id "
    "LEFT JOIN energy_category cat ON cat.code = em.category_code LEFT JOIN energy_subitem sub ON sub.id = em.subitem_id "
    "LEFT JOIN device m ON m.id = d.measures_device_id "
    "LEFT JOIN station_area ar ON ar.id = coalesce(m.area_id, d.area_id) "
    "WHERE d.station_id = %s AND d.kind = 'meter' AND d.status <> 'retired' ORDER BY d.code, d.id")


def load_meters(c, station_id: int) -> list[Meter]:
    """项目里在用的电表和用电配置（没有配置行 = 分表、未归类）。"""
    out = []
    for r in c.execute(METERS_SQL, (station_id,)).fetchall():
        out.append(Meter(id=r[0], code=r[1], name=r[2], is_total=bool(r[3]), category=r[4], category_name=r[5], category_sort=r[6],
                         subitem_id=r[7], subitem_name=r[8], area_id=r[9], area_name=r[10], area_parent_id=r[11],
                         measures_code=r[12], measures_name=r[13], cap_kw=static_cap_kw(r[14], r[15], r[16]),
                         e_pid=r[17], p_pid=r[18]))
    return out


# ---------------------------------------------------------------------------
# 时间
# ---------------------------------------------------------------------------
def floor_hour(t: datetime) -> datetime:
    t = t.astimezone(timezone.utc)
    return t.replace(minute=0, second=0, microsecond=0)


def slots(t0: datetime, t1: datetime, now: datetime, tz) -> list[tuple[datetime, float]]:
    """区间 [t0, t1) 里的小时格（UTC 整点）和权重。t0 向前取整到整点。右边界三种：
    t1 是站点时区的自然日 0 点 → 也向前取整到整点（和 hour_set、按日趋势一致：非整点时区的边界小时只归后一天，
    相邻两天不重复、不漏）；t1 是其它已经过去的截止时刻（例如环比用的「昨天此刻」）→ 最后一格按比例；
    t1 = 现在（或更晚）→ 最后一格是当前小时，读数本来就只到现在，权重 1。"""
    out, b = [], floor_hour(t0)
    end = min(t1, now)
    if t1 <= now and is_day_edge(t1, tz):
        end = floor_hour(t1)
    while b < end:
        w = 1.0
        if end < b + HOUR and b + HOUR <= now:
            w = (end - b) / HOUR
        out.append((b, w))
        b += HOUR
    return out


def is_day_edge(t: datetime, tz) -> bool:
    """t 是不是站点时区某天的 0 点。"""
    lt = t.astimezone(tz)
    return (lt.hour, lt.minute, lt.second, lt.microsecond) == (0, 0, 0, 0)


# ---------------------------------------------------------------------------
# 单块表的逐小时电量（纯函数，单测直接喂行）
# ---------------------------------------------------------------------------
@dataclass
class Calc:
    kwh: dict[datetime, float] = field(default_factory=dict)       # 小时格 → kWh（不计的小时不在里面）
    present: set[datetime] = field(default_factory=set)            # 有数据的小时格
    expected: set[datetime] = field(default_factory=set)           # 应有数据的小时格
    jumps: int = 0                                                 # 回退 / 跳变不计的次数（分段数）
    hours: dict[datetime, float] = field(default_factory=dict)     # 有数据的小时格 → 实际时长（h；当前小时按已过时长，比例格按比例）
    estimated: bool = False                                        # 按功率估算
    uncapped: bool = False                                         # 没有任何功率依据，只认回退


def meter_calc(m: Meter, e_rows: dict, p_rows: dict, sl: list[tuple[datetime, float]], now: datetime) -> Calc:
    """e_rows：小时格 → (first_v, last_v)；p_rows：小时格 → (avg, max)。两者都要包含区间前一小时（相邻相减的基准）。"""
    out = Calc(estimated=m.e_pid is None and m.p_pid is not None)
    for b, w in sl:
        live = b <= now < b + HOUR
        if m.e_pid is not None:
            r = e_rows.get(b)
            ok = r is not None and r[1] is not None
        else:
            r = p_rows.get(b) if m.p_pid is not None else None
            ok = r is not None and r[0] is not None
        if not (live and not ok):   # 当前小时还没有数据不算缺
            out.expected.add(b)
        if not ok:
            continue
        out.present.add(b)
        dur = (min(b + HOUR, now) - b) / HOUR
        out.hours[b] = dur * w
        if m.e_pid is None:          # 功率积分（估算）：平均功率 × 这一格的时长
            out.kwh[b] = max(float(r[0]), 0.0) * dur * w
            continue
        prev = e_rows.get(b - HOUR)
        if prev is not None and prev[1] is not None:
            d = float(r[1]) - float(prev[1])
        elif r[0] is not None:
            d = float(r[1]) - float(r[0])
        else:
            d = 0.0
        kw = m.cap_kw
        if kw is None:
            seen = [float(x[1]) for x in (p_rows.get(b), p_rows.get(b - HOUR)) if x is not None and x[1] is not None]
            kw = max(seen) if seen else None
            if kw is None:
                out.uncapped = True
        if d < 0 or (kw is not None and d > max(CAP_FLOOR_KWH, kw * CAP_FACTOR)):
            out.jumps += 1
            continue
        out.kwh[b] = d * w
    return out


def fetch_rows(c, meters: list[Meter], t0: datetime, t1: datetime) -> tuple[dict, dict]:
    """读小时聚合（含区间前一小时）：返回 ({电能测点: {格: (first_v, last_v)}}, {功率测点: {格: (avg, max)}})。"""
    eids = [m.e_pid for m in meters if m.e_pid is not None]
    pids = [m.p_pid for m in meters if m.p_pid is not None]
    e: dict[int, dict] = {i: {} for i in eids}
    p: dict[int, dict] = {i: {} for i in pids}
    if not eids and not pids:
        return e, p
    rows = c.execute(
        "SELECT point_id, bucket, first_v, last_v, avg, max FROM telemetry_1h "
        "WHERE point_id = ANY(%(ids)s) AND bucket >= %(t0)s AND bucket < %(t1)s",
        {"ids": eids + pids, "t0": floor_hour(t0) - HOUR, "t1": t1}).fetchall()
    es, ps = set(eids), set(pids)
    for pid, b, fv, lv, avg, mx in rows:
        b = b.astimezone(timezone.utc)
        if pid in es:
            e[pid][b] = (fv, lv)
        if pid in ps:
            p[pid][b] = (avg, mx)
    return e, p


def compute(c, meters: list[Meter], t0: datetime, t1: datetime, now: datetime, tz) -> dict[int, Calc]:
    """每块表在 [t0, t1) 的逐小时电量：{电表 id: Calc}。tz 是站点时区（判断右边界是不是自然日 0 点，见 slots）。"""
    sl = slots(t0, t1, now, tz)
    e, p = fetch_rows(c, meters, t0, t1)
    return {m.id: meter_calc(m, e.get(m.e_pid, {}), p.get(m.p_pid, {}), sl, now) for m in meters}


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
@dataclass
class Agg:
    kwh: float = 0.0
    present: int = 0
    expected: int = 0
    meters: int = 0
    jumps: int = 0
    estimated: bool = False
    hours: float = 0.0                  # 有数据的实际时长（h），平均功率 = kwh / hours

    def add(self, cl: Calc) -> None:
        """整个区间。"""
        self.kwh += sum(cl.kwh.values())
        self.present += len(cl.present)
        self.expected += len(cl.expected)
        self.hours += sum(cl.hours.values())
        self.meters += 1
        self.jumps += cl.jumps
        self.estimated = self.estimated or cl.estimated

    @property
    def incomplete(self) -> bool:
        return self.present < self.expected

    @property
    def coverage(self) -> float | None:
        return round(self.present / self.expected, 4) if self.expected else None

    def out(self) -> dict:
        return {"kwh": round(self.kwh, 3), "meters": self.meters, "incomplete": self.incomplete, "coverage": self.coverage,
                "estimated": self.estimated, "jumps": self.jumps}


def agg(meters: list[Meter], calcs: dict[int, Calc]) -> Agg:
    a = Agg()
    for m in meters:
        a.add(calcs[m.id])
    return a


def agg_buckets(meters: list[Meter], calcs: dict[int, Calc], index: dict[datetime, int], n: int) -> list[Agg]:
    """按格汇总（trend）：index = 小时格 → 第几格。每块表的每个小时格只看一次，O(表数 × 小时数)，和格数无关。"""
    out = [Agg() for _ in range(n)]
    for m in meters:
        cl = calcs[m.id]
        for b, v in cl.kwh.items():
            i = index.get(b)
            if i is not None:
                out[i].kwh += v
        for b in cl.present:
            i = index.get(b)
            if i is not None:
                out[i].present += 1
        for b in cl.expected:
            i = index.get(b)
            if i is not None:
                out[i].expected += 1
        for a in out:
            a.meters += 1
            a.estimated = a.estimated or cl.estimated
    return out


def unclassified(total: Agg, classified: Agg) -> dict:
    """未分项 = 总表之和 − 已归类分表之和；低于 −容差不给数、over_total；−容差..0 显示 0（决策 #10）。"""
    diff = total.kwh - classified.kwh
    over = diff < -over_total_tolerance_kwh(total.kwh)
    return {"kwh": None if over else round(max(diff, 0.0), 3), "over_total": over, "message": OVER_TOTAL_MSG if over else None,
            "incomplete": total.incomplete or classified.incomplete}


def split(meters: list[Meter]) -> tuple[list[Meter], list[Meter]]:
    return [m for m in meters if m.is_total], [m for m in meters if not m.is_total]


def pick_total(meters: list[Meter]) -> tuple[list[Meter], str | None, int]:
    """总用电取哪些表（总览今日电量和用能分析共用这一个函数）→ (表, source, 跳过的块数)。
    有在用的总表：全部总表（多块相加）；总表没有测点也保留，按「有表没数」处理（数据不全 / 今日电量不给全站数），
    不悄悄换成别的表。没有总表：全部分表之和，电能、功率测点都没有的分表跳过（建了还没配点表），块数另报。"""
    totals, subs = split(meters)
    if totals:
        return totals, "total_meters", 0
    ok = [m for m in subs if m.e_pid is not None or m.p_pid is not None]
    return ok, ("all_meters" if ok else None), len(subs) - len(ok)


def station_summary(meters: list[Meter], calcs: dict[int, Calc]) -> dict:
    """项目层的三个数：总用电（pick_total：有总表 = 总表之和，多块相加；没有 = 全部有测点的分表之和）、分项合计、未分项。"""
    totals, subs = split(meters)
    classified = agg([m for m in subs if m.category], calcs)
    has_total = bool(totals)
    use, source, skipped = pick_total(meters)
    total = agg(use, calcs)
    return {
        "total": {**total.out(), "source": source or "all_meters"},
        "no_point_meters": skipped,
        "classified": classified.out(),
        "unclassified": unclassified(total, classified) if has_total else None,
        "no_total": not has_total, "no_total_message": None if has_total else NO_TOTAL_MSG,
        "uncapped_meters": sum(1 for m in meters if calcs[m.id].uncapped),
        "_total": total, "_classified": classified,
    }


# ---------------------------------------------------------------------------
# 时间范围
# ---------------------------------------------------------------------------
RANGES = ("today", "yesterday", "7d", "this_month", "last_month")
MAX_DAYS = 366


def _midnight(d: date, tz) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=tz)


def _month_start(d: date) -> date:
    return d.replace(day=1)


def _prev_month(d: date) -> date:
    return (d.replace(day=1) - timedelta(days=1)).replace(day=1)


def resolve(range_: str | None, start: date | None, end: date | None, tz: ZoneInfo, now: datetime):
    """→ (t0, t1, p0, p1)：本期 [t0, t1)（t1 不超过现在）和上一个同长周期 [p0, p1)。end 是含当天的日期。
    预设：today 今天 0 点到现在，环比昨天 0 点到昨天此刻；yesterday 昨天，环比前天；7d 近 7 天（含今天，到现在），环比往前 7 天的同样长度；
    this_month 本月 1 日到现在，环比上月 1 日起同样长的一段（不超过上月月底）；last_month 上月，环比上上月整月。
    自定义 start..end：环比往前同样天数、同样长度（本期截到现在时上期也截到对应时刻）。返回 ValueError 由调用方转 400。"""
    now = now.astimezone(tz)
    today = now.date()
    if range_ is not None:
        if start is not None or end is not None:
            raise ValueError("range 和 start / end 只能给一种")
        if range_ == "today":
            t0 = _midnight(today, tz)
            return t0, now, t0 - timedelta(days=1), now - timedelta(days=1)
        if range_ == "yesterday":
            t0 = _midnight(today - timedelta(days=1), tz)
            return t0, _midnight(today, tz), _midnight(today - timedelta(days=2), tz), t0
        if range_ == "7d":
            t0 = _midnight(today - timedelta(days=6), tz)
            p0 = t0 - timedelta(days=7)
            return t0, now, p0, p0 + (now - t0)
        if range_ == "this_month":
            t0 = _midnight(_month_start(today), tz)
            p0 = _midnight(_prev_month(today), tz)
            return t0, now, p0, min(p0 + (now - t0), t0)
        if range_ == "last_month":
            pm = _prev_month(today)
            return (_midnight(pm, tz), _midnight(_month_start(today), tz), _midnight(_prev_month(pm), tz), _midnight(pm, tz))
        raise ValueError(f"range 只能是 {' / '.join(RANGES)}")
    if start is None or end is None:
        raise ValueError("要给 range，或同时给 start 和 end（YYYY-MM-DD，含 end 当天）")
    if end < start:
        raise ValueError("end 不能早于 start")
    if start > today:
        raise ValueError("start 不能晚于今天")
    days = (end - start).days + 1
    if days > MAX_DAYS:
        raise ValueError(f"跨度不能超过 {MAX_DAYS} 天")
    t0, t1 = _midnight(start, tz), _midnight(end + timedelta(days=1), tz)
    t1 = min(t1, now)
    p0 = _midnight(start - timedelta(days=days), tz)
    return t0, t1, p0, p0 + (t1 - t0)   # 上期和本期等长：自定义到今天时，上期也只取到同样的时刻


def day_buckets(t0: datetime, t1: datetime, tz) -> list[tuple[datetime, datetime]]:
    """站点时区的自然日：[(当天 0 点, 次日 0 点)]，覆盖 [t0, t1)。"""
    out, d = [], t0.astimezone(tz).date()
    while _midnight(d, tz) < t1:
        out.append((_midnight(d, tz), _midnight(d + timedelta(days=1), tz)))
        d += timedelta(days=1)
    return out


def hour_set(a: datetime, b: datetime) -> set[datetime]:
    """[a, b) 里的小时格（UTC 整点；a、b 都向前取整，非整点时区的边界小时只归一天）。"""
    out, h, end = set(), floor_hour(a), floor_hour(b)
    while h < end:
        out.add(h)
        h += HOUR
    return out


# ---------------------------------------------------------------------------
# 总览「今日电量」（有总表用总表、多块相加；没有总表用全部分表之和）
# ---------------------------------------------------------------------------
def today(c, station_id: int, tz: ZoneInfo, now: datetime | None = None) -> dict:
    """→ {kwh, partial, vs_pct, source, estimated, since, no_point_meters}。取表同用能分析（pick_total）：没有总表时跳过电能、
    功率测点都没有的分表（个数在 no_point_meters）；总表没有测点照样参与（算「有表没数」）。某块表今天一个小时的数都没有 → kwh = None，partial 给小计（不把其余表的和当成全站，
    同原来的口径；0 点刚过、当前小时还没有一条数时也会这样，几分钟后恢复）；较昨日同时段只在昨天那段每块表每小时都有数时给。"""
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    t0 = _midnight(now.date(), tz)
    meters = load_meters(c, station_id)
    use, source, skipped = pick_total(meters)
    res = {"kwh": None, "partial": None, "vs_pct": None, "since": t0, "estimated": False, "no_point_meters": skipped,
           "source": source}
    if not use:
        return res
    cur = compute(c, use, t0, now, now, tz)
    a = agg(use, cur)
    missing = [m for m in use if not cur[m.id].present]
    res["estimated"] = a.estimated
    if missing:
        if len(missing) < len(use):
            res["partial"] = {"subtotal": round(a.kwh, 2), "covered": len(use) - len(missing), "of": len(use)}
        return res
    res["kwh"] = a.kwh
    prev = compute(c, use, t0 - timedelta(days=1), now - timedelta(days=1), now, tz)
    pa = agg(use, prev)
    if not pa.incomplete and pa.kwh > 0 and a.kwh:
        res["vs_pct"] = (a.kwh - pa.kwh) / pa.kwh * 100
    return res
