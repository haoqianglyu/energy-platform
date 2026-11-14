"""工具参数里的时间：要么 hours（往前看多少小时），要么 start / end（站本地时间 'YYYY-MM-DD HH:MM'）。"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .base import ToolError

TZ = "Asia/Shanghai"   # 所有站目前都在国内；平台返回的 tz 字段与此一致
TIME_PATTERN = r"^\d{4}-\d{2}-\d{2}( \d{2}:\d{2}(:\d{2})?)?$"

TIME_PROPS = {
    "hours": {"type": "number", "minimum": 0.1, "maximum": 720,
              "description": "往前看多少小时（到现在为止），例如 1、24、168。与 start/end 二选一；都不填默认 24"},
    "start": {"type": "string", "pattern": TIME_PATTERN,
              "description": "开始时间，站本地时间（北京时间），格式 'YYYY-MM-DD HH:MM'，例如 '2026-11-14 00:00'"},
    "end": {"type": "string", "pattern": TIME_PATTERN,
            "description": "结束时间，同上格式；不填 = 现在"},
}


def now(tz: str = TZ) -> datetime:
    return datetime.now(ZoneInfo(tz))


def parse_local(s: str, tz: str = TZ) -> datetime:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=ZoneInfo(tz))
        except ValueError:
            continue
    raise ToolError(f"时间格式不对：{s!r}（应为 'YYYY-MM-DD HH:MM'）")


def resolve(hours=None, start=None, end=None, tz: str = TZ, default_hours: float = 24,
            max_days: float = 30) -> tuple[datetime, datetime]:
    n = now(tz)
    if start is not None and hours is not None:
        raise ToolError("hours 与 start/end 只能二选一")
    if start is not None:
        t0 = parse_local(start, tz)
        t1 = parse_local(end, tz) if end else n
    else:
        if end is not None:
            raise ToolError("只给了 end 没给 start；请用 hours，或同时给 start 和 end")
        t1 = n
        t0 = n - timedelta(hours=float(hours if hours is not None else default_hours))
    t1 = min(t1, n)
    if t1 <= t0:
        raise ToolError(f"时间范围不对：结束 {fmt(t1)} 不晚于开始 {fmt(t0)}（注意开始时间不能在未来）")
    if (t1 - t0).total_seconds() > max_days * 86400:
        raise ToolError(f"时间范围太长（最多 {max_days:g} 天）")
    return t0, t1


def ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def fmt(dt: datetime, tz: str = TZ) -> str:
    return dt.astimezone(ZoneInfo(tz)).strftime("%Y-%m-%d %H:%M")


def fmt_ms(t_ms: float, tz: str = TZ, with_date: bool = True) -> str:
    d = datetime.fromtimestamp(t_ms / 1000, ZoneInfo(tz))
    return d.strftime("%m-%d %H:%M" if with_date else "%H:%M:%S")
