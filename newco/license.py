"""年费许可（计划第 13 段、G10–G13）：状态纯函数 + 读库 + 三个闸（AI 接口 / 日报报告接口 / AI 巡检选站）。

状态（日期按北京时间；ends_on 当天仍有效）：
  active       internal（永远）；或距到期 > 30 天
  expiring     到期前 0–30 天（reminder：30 天内 = "d30"，7 天内 = "d7"；提醒一期只在站内显示，G10）
  grace        过期 1–15 天（宽限，照常服务）
  suspended    过期 > 15 天
  archive_due  过期 > 6 个月：只标「待归档」，不删数据（G13）
  not_activated 未开通：项目在跟进阶段（station.stage = lead）且没有任何许可行（P1-07，签合同时才建许可）。不是欠费停用，不算 BLOCKED。
               已签合同 / 已交付（含上线前的站）没有许可行仍算 suspended（产品决策：不放松原有的闸）
停服务（BLOCKED）：suspended、archive_due —— 只停 AI 接口、日报 / 报告接口、AI 巡检；实时 / 历史 / 告警 / 入库不拦。
总开关 LICENSE_ENFORCE（默认 0 = 只在接口里带出状态，不拦）。每次请求都读库，续费（追加一行）后下一次请求立即恢复。
产品模块（P1-11）：当前许可行的 products（视图 station_license_products）随许可一起读出、带进接口；没有许可行时为 None。见 newco/products.py。
"""
from __future__ import annotations

import calendar
import logging
import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

from . import products as product_mod
from .errors import ApiError

log = logging.getLogger(__name__)
TZ = ZoneInfo("Asia/Shanghai")
STATES = ("active", "expiring", "grace", "suspended", "archive_due", "not_activated")
BLOCKED = frozenset({"suspended", "archive_due"})
REMIND_DAYS, URGENT_DAYS, GRACE_DAYS, ARCHIVE_MONTHS = 30, 7, 15, 6
ERROR_CODE = "license_suspended"
VIEW_COLS = "v.station_id, v.license_id, v.kind, v.starts_on, v.ends_on, v.note, v.created_by, v.created_at, p.products"


def today() -> date:
    return datetime.now(TZ).date()


def enforce() -> bool:
    return os.environ.get("LICENSE_ENFORCE", "0").strip().lower() in ("1", "true", "yes", "on")


def add_months(d: date, n: int) -> date:
    """月份加法，月末截到目标月最后一天（同 PostgreSQL date + interval 'n months'）。"""
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def state(on: date, lic: dict | None, lead: bool = False) -> str:
    """纯函数：on = 今天，lic = 最新一条许可（至少有 kind / ends_on），None = 没有许可行；lead = 项目在跟进阶段。"""
    if not lic:
        return "not_activated" if lead else "suspended"
    if lic["kind"] == "internal":
        return "active"
    end = lic["ends_on"]
    left = (end - on).days
    if left > REMIND_DAYS:
        return "active"
    if left >= 0:
        return "expiring"
    if -left <= GRACE_DAYS:
        return "grace"
    if add_months(end, ARCHIVE_MONTHS) < on:
        return "archive_due"
    return "suspended"


def reminder(on: date, lic: dict | None) -> str | None:
    """到期提醒档位：到期前 ≤ 7 天 "d7"，≤ 30 天 "d30"；已过期 / 无止期 → None。"""
    if not lic or lic["kind"] != "paid":
        return None
    left = (lic["ends_on"] - on).days
    return "d7" if 0 <= left <= URGENT_DAYS else ("d30" if 0 <= left <= REMIND_DAYS else None)


def info(on: date, lic: dict | None, customer: bool, lead: bool = False) -> dict:
    """接口里带出的许可：客户侧只有状态、起止日期、剩余天数、开通的产品模块（§1.3 细则 4，不出类型 / 备注）。lead 同 state()。
    products = 这条许可包含的模块（P1-11）；没有许可行时为 None（拦截按不拦，见 newco/products.py）。"""
    st = state(on, lic, lead)
    end = lic.get("ends_on") if lic else None
    d = {"state": st, "starts_on": lic["starts_on"].isoformat() if lic else None,
         "ends_on": end.isoformat() if end else None, "days_left": (end - on).days if end else None,
         "reminder": reminder(on, lic), "blocked": st in BLOCKED and enforce(),
         "products": product_mod.effective(lic["products"]) if lic and lic.get("products") is not None else None}   # 去重、按 energy、ops 排，同 /api/stations
    if not customer:
        d.update(kind=lic["kind"] if lic else None, note=lic.get("note") if lic else None,
                 license_id=lic.get("license_id") if lic else None)
    return d


def _row(r) -> dict:
    return {"license_id": r[1], "kind": r[2], "starts_on": r[3], "ends_on": r[4], "note": r[5], "created_by": r[6],
            "created_at": r[7], "products": r[8]}


def load(c, station_ids) -> dict[int, dict | None]:
    """站 id → 最新许可（无许可行 = None），带这一行的 products。"""
    rows = c.execute(f"SELECT {VIEW_COLS} FROM station_license_state v "
                     "LEFT JOIN station_license_products p ON p.station_id = v.station_id WHERE v.station_id = ANY(%s)",
                     (list(station_ids),)).fetchall()
    out: dict[int, dict | None] = {sid: None for sid in station_ids}
    for r in rows:
        out[r[0]] = _row(r) if r[1] is not None else None
    return out


def lead_ids(c, station_ids) -> set[int]:
    """其中在跟进阶段（stage = lead）的站：没有许可行时它们是 not_activated，其余是 suspended。"""
    return {r[0] for r in c.execute("SELECT id FROM station WHERE id = ANY(%s) AND stage = 'lead'", (list(station_ids),)).fetchall()}


def check(c, station_id: int) -> None:
    """闸：LICENSE_ENFORCE=1 且该站已停 → 402 + 错误码 license_suspended。开关关着时不查库。"""
    if not enforce():
        return
    lic = load(c, [station_id]).get(station_id)
    st = state(today(), lic, lic is None and station_id in lead_ids(c, [station_id]))
    if st in BLOCKED:
        raise ApiError(402, {"code": ERROR_CODE, "state": st,
                                  "ends_on": lic["ends_on"].isoformat() if lic and lic.get("ends_on") else None,
                                  "message": "项目年费许可已到期，AI 巡检和报告已暂停；实时数据、历史曲线和告警照常。请联系代理商续费。"}, ERROR_CODE)
