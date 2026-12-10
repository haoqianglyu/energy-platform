"""api：AI 巡检 / 日报的只读接口 + 反馈，以及启停机运行段（1 s 原始数据，agent 工具和平台诊断同一口径）。

GET  /api/sites/{site}/ai/latest            最新一次巡检（含失败 / 数据过期）+ 上次成功的巡检 + 今日发现计数 + 下次巡检时间
GET  /api/sites/{site}/ai/patrols?date=      某天（站本地日期，缺省今天）的全部巡检，新的在前
  带 cursor / anchor / since / until / sort / page_size / with_total 任一参数时走游标分页（列表分页规范 §3）
GET  /api/sites/{site}/ai/daily?date=        某天的日报（缺省 = 最近一份）+ 最近 30 份日报目录
GET  /api/sites/{site}/ai/reports            日报目录，游标分页（报告日期倒序 / 正序，anchor）
POST /api/sites/{site}/ai/feedback           {"insight_id", "finding_key"?, "useful"}：「有用 / 没用」，同一人同一条可改
GET  /api/runs?station_id=&start=&end=[&machine=]   启停机运行段：1 s 原始功率「停机 → 运行」跳变（≤ 7 天）

年费许可：上面四个 AI / 日报接口在 LICENSE_ENFORCE=1 且站已停（suspended / archive_due）时返回 402 {"detail": {"code": "license_suspended", ...}}；/api/runs 是原始数据，不拦。
权限：{site} = 站 code 或 id，按 user_scopes 校验（同 ?station_id=，越权 403）；反馈要求能看到该站（viewer 也可以反馈）。
结果由 compose 服务 agent 写 agent_insight（api 只读），反馈写 agent_feedback。
站码：巡检 / 日报里给人看的文字（summary、error、markdown、findings 的 title / cause / suggestion、timeline 的 event、basis 的
label / range / error / note）出现本站站码时，返回前换成项目名（newco/site_names.py；旧记录按站码写的，只在读时换，不回改库）；`site` 字段仍是站码。
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Annotated
from datetime import date as date_cls, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import psycopg
from fastapi import APIRouter, HTTPException, Path, Query, Request
from .apidoc import T, perm
from .errors import ApiError
from pydantic import BaseModel, Field

from . import api as A
from . import cfglocal, diag, license, listing, site_names
from .diag_task import load_yaml, machine_window

router = APIRouter()

INSIGHT_COLS = ("SELECT id, kind, trigger, created_at, period_start, period_end, status, payload, tokens, cost_cny_est, "
                "model, duration_s, error FROM agent_insight ")


@contextmanager
def limited(statement_ms: int = 10_000, lock_ms: int = 2_000, raw_scan: bool = False):
    """借一条连接，事务内 SET LOCAL statement_timeout / lock_timeout（只影响本次请求，不污染连接池里的连接）。"""
    with A.pool.connection() as c, c.transaction():
        c.execute(f"SET LOCAL statement_timeout = {int(statement_ms)}")
        c.execute(f"SET LOCAL lock_timeout = {int(lock_ms)}")
        if raw_scan:
            _raw_scan_tuning(c)
        yield c


def _raw_scan_tuning(c) -> None:
    """按测点扫一大段 1 秒原始数据（/api/runs）时的兜底，只对本事务生效。

    正常情况走 99zh 的带值索引、不回表，用不上这两项；规划器退回位图扫描时（块刚建、还没被自动清理过）：
    work_mem 默认 4 MB 时位图会退化成「有损」（线上 24 小时窗口多复查 351 万行），排序也落盘；
    effective_io_concurrency 默认 1 = 读盘不预取（线上冷数据 25 秒 → 15 秒）。
    后一项在没有 posix_fadvise 的平台上只能是 0，设不上就算了——放在保存点里，失败不连累外层事务。"""
    c.execute("SET LOCAL work_mem = '32MB'")
    try:
        with c.transaction():
            c.execute("SET LOCAL effective_io_concurrency = 32")
    except psycopg.Error:
        pass


def _site(request: Request, site: str) -> dict:
    """AI / 日报接口共用：先按权限取站，再过产品模块闸（诊断报告属于设备运维；PRODUCT_ENFORCE=1 且没开通 → 403 product_not_enabled），
    再过年费许可闸（LICENSE_ENFORCE=1 且已停 → 402 license_suspended）。没开通模块先报：加购之前续费也看不了。"""
    st = A.current_station(request, station_id=site, station=None)
    A.require_product(st, "report")
    with A.pool.connection() as c:
        license.check(c, st["id"])
    return st


def _insight_cfg() -> dict:
    try:
        return (load_yaml("agent.yaml") or {}).get("insight") or {}
    except OSError:
        return {}


def ai_enabled(cfg: dict, tenant: str, code: str) -> tuple[bool, bool]:
    """(「诊断报告」界面开关, 是否排定时巡检)：config/agent.yaml insight.sites，加上主机 config-local/ai-sites.yaml
    额外开启的站，按 (租户, 站码) 判：cfglocal.ai_plan 与 agent 巡检选站同一处算，缺省界面开 = 巡检实际跑；
    标了 patrol: false 的只开界面。仓库站的租户 / 站列表没写时用 agent 的缺省（InsightCfg），两边才一致。"""
    from .agent.config import InsightCfg

    base = InsightCfg()
    sites = cfg["sites"] if "sites" in cfg else base.sites
    hit = cfglocal.ai_plan(cfg.get("tenant") or base.tenant, sites or []).get((tenant, code))
    return hit is not None, bool(hit)


def ai_switch(cfg: dict, tenant: str, code: str, now: datetime) -> tuple[bool, str | None]:
    """(界面开关, 下次巡检时间 ISO)：只开页面、不排定时巡检的站（patrol: false）不给下次时间。"""
    enabled, scheduled = ai_enabled(cfg, tenant, code)
    every_h = max(1, int(cfg.get("patrol_every_hours", 1) or 1))
    nxt = next_patrol_at(now, int(cfg.get("patrol_minute", 5)), every_h).isoformat(timespec="seconds") if scheduled else None
    return enabled, nxt


def next_patrol_at(now: datetime, minute: int, every_h: int = 1) -> datetime:
    """下一个巡检时刻（站本地时间）：从 0 点起每 every_h 小时的 HH:minute（同 newco/agent/service.py next_patrol）。"""
    every_h = max(1, int(every_h))
    t = now.replace(hour=now.hour - now.hour % every_h, minute=minute, second=0, microsecond=0)
    if t <= now:
        t += timedelta(hours=every_h)
    return t


def _row(r, tz, st: dict | None = None) -> dict:
    """一行 agent_insight → 接口返回。给了 st（本站）就把文字里的站码换成项目名：旧记录是按站码写的，只在读的时候换，不回改库。"""
    iso = lambda t: t.astimezone(tz).isoformat(timespec="seconds") if t else None  # noqa: E731
    d = {"id": r[0], "kind": r[1], "trigger": r[2], "created_at": iso(r[3]), "period_start": iso(r[4]),
         "period_end": iso(r[5]), "status": r[6], **(r[7] or {}), "tokens": r[8],
         "cost_cny_est": float(r[9]) if r[9] is not None else None, "model": r[10], "duration_s": r[11],
         "error": r[12]}
    return site_names.localize_payload(d, {st["code"]: st.get("name")}) if st else d


def _attach_feedback(c, items: list[dict], user: dict) -> None:
    ids = [i["id"] for i in items]
    if not ids:
        return
    rows = c.execute("SELECT insight_id, finding_key, useful, user_id = %s FROM agent_feedback WHERE insight_id = ANY(%s)",
                     (user["id"], ids)).fetchall()
    by: dict[int, dict] = {i: {"mine": {}, "counts": {}} for i in ids}
    for iid, key, useful, mine in rows:
        fb = by[iid]
        cnt = fb["counts"].setdefault(key, {"useful": 0, "not_useful": 0})
        cnt["useful" if useful else "not_useful"] += 1
        if mine:
            fb["mine"][key] = useful
    for i in items:
        i["feedback"] = by[i["id"]]


def _local_day(st: dict, d: str | None, default_offset_days: int = 0) -> tuple[date_cls, datetime, datetime]:
    tz = ZoneInfo(st["tz"])
    if d:
        try:
            day = date_cls.fromisoformat(d)
        except ValueError:
            raise HTTPException(400, "date 格式应为 YYYY-MM-DD") from None
    else:
        day = datetime.now(tz).date() + timedelta(days=default_offset_days)
    t0 = datetime.combine(day, time(0), tz)
    return day, t0, t0 + timedelta(days=1)


def _today_counts(patrols: list[dict]) -> dict:
    """今日发现：今天所有成功巡检里出现过的发现，按 key 去重、取最新一次的级别。待关注 = 待改进 + 提示。"""
    latest_by_key: dict[str, dict] = {}
    for p in sorted(patrols, key=lambda x: x["created_at"]):
        if p["status"] != "ok":
            continue
        for f in p.get("findings") or []:
            latest_by_key[f["key"]] = {"key": f["key"], "title": f.get("title"), "level": f.get("level"),
                                       "last_seen": p["created_at"], "insight_id": p["id"]}
    fs = list(latest_by_key.values())
    return {"patrols": len(patrols), "ok": sum(1 for p in patrols if p["status"] == "ok"),
            "failed": sum(1 for p in patrols if p["status"] == "failed"),
            "stale_data": sum(1 for p in patrols if p["status"] == "stale_data"),
            "attention": sum(1 for f in fs if f["level"] in ("待改进", "提示")),
            "improve": sum(1 for f in fs if f["level"] == "待改进"),
            "normal": sum(1 for f in fs if f["level"] == "正常"), "findings": fs}


@router.get("/api/sites/{site}/ai/latest", tags=[T.AI])
def ai_latest(site: str, request: Request):
    """最新一次巡检 + 上次成功的巡检 + 今日发现计数 + 下次巡检时间。巡检文字（summary、发现的 title / cause / suggestion、error）里
    出现本站站码时换成项目名再返回；`site` 仍是站码。"""
    st = _site(request, site)
    tz = ZoneInfo(st["tz"])
    cfg = _insight_cfg()
    now = datetime.now(tz)
    _, t0, t1 = _local_day(st, None)
    with limited() as c:
        latest = c.execute(INSIGHT_COLS + "WHERE station_id = %s AND kind = 'patrol' AND status <> 'running' "
                           "ORDER BY created_at DESC LIMIT 1", (st["id"],)).fetchone()
        running = c.execute("SELECT id, created_at, trigger FROM agent_insight WHERE station_id = %s AND kind = 'patrol' "
                            "AND status = 'running' ORDER BY created_at DESC LIMIT 1", (st["id"],)).fetchone()
        last_ok = c.execute(INSIGHT_COLS + "WHERE station_id = %s AND kind = 'patrol' AND status = 'ok' "
                            "ORDER BY created_at DESC LIMIT 1", (st["id"],)).fetchone()
        today = [_row(r, tz, st) for r in c.execute(
            INSIGHT_COLS + "WHERE station_id = %s AND kind = 'patrol' AND status <> 'running' AND created_at >= %s "
            "AND created_at < %s ORDER BY created_at DESC", (st["id"], t0, t1)).fetchall()]
        items = [x for x in (_row(latest, tz, st) if latest else None, _row(last_ok, tz, st) if last_ok else None) if x]
        _attach_feedback(c, items, request.state.user)
    lt = items[0] if latest else None
    lo = items[-1] if last_ok else None
    enabled, next_at = ai_switch(cfg, st["tenant_id"], st["code"], now)
    every_h = max(1, int(cfg.get("patrol_every_hours", 1) or 1))
    minute = int(cfg.get("patrol_minute", 5))
    return {"site": st["code"], "station_id": st["id"], "enabled": enabled, "now": now.isoformat(timespec="seconds"),
            "latest": lt,
            # 正在跑的一次（先占位再跑）：前端可显示「巡检中…」；结果出来前 latest 仍是上一次
            "running": {"id": running[0], "started_at": running[1].astimezone(tz).isoformat(timespec="seconds"),
                        "trigger": running[2]} if running else None,
            # 最新一次不是成功（失败 / 数据过期 / 跳过）时前端显示「结果截至 上次成功时间」
            "last_ok": lo if lt and lo and lo["id"] != lt["id"] else None,
            "today": _today_counts(today),
            "schedule": {"every": f"{every_h}h", "every_hours": every_h, "minute": minute,
                         "daily_at": cfg.get("daily_at", "07:00")},
            "next_patrol_at": next_at}


PATROL_SORTS: listing.Sorts = {
    "-created_at": (listing.SortKey("created_at", True, "time"), listing.SortKey("id", True)),
    "created_at": (listing.SortKey("created_at", False, "time"), listing.SortKey("id", False)),
}
_PATROL_CURSOR_ARGS = ("cursor", "anchor", "since", "until", "sort", "page_size", "with_total")


@router.get("/api/sites/{site}/ai/patrols", tags=[T.AI])
def ai_patrols(site: str, request: Request, date: str | None = Query(None, description="YYYY-MM-DD，站本地日期，缺省今天"),
               sort: str | None = Query(None, description="游标模式：-created_at（默认，新的在前）/ created_at（最早在前）"),
               since: str | None = Query(None, max_length=40, description="游标模式：[since, until) 时间范围，ISO 8601 或 YYYY-MM-DD"),
               until: str | None = Query(None, max_length=40),
               cursor: str | None = Query(None, max_length=listing.CURSOR_MAX, description="不透明游标，原样传回 next_cursor"),
               page_size: int = Query(listing.PAGE_SIZE_DEFAULT, ge=1, le=listing.PAGE_SIZE_MAX, description="每页条数，1–100，默认 20"),
               with_total: bool = Query(False, description="1 = 返回 total（封顶 10000）"),
               anchor: str | None = Query(None, max_length=40, description="跳到日期，和 cursor 互斥；只写日期按北京时间当天 00:00")):
    """只带 date（或什么都不带）：某天全部巡检，形状 {site, date, count, items} 不变。
    带游标参数之一：游标分页 {site, items, page_size, next_cursor}；同时带 date 时等于当天的起止。
    每条巡检的文字里出现本站站码时换成项目名再返回（同 /ai/latest）。"""
    st = _site(request, site)
    tz = ZoneInfo(st["tz"])
    if not any(k in request.query_params for k in _PATROL_CURSOR_ARGS):
        day, t0, t1 = _local_day(st, date)
        with limited() as c:
            items = [_row(r, tz, st) for r in c.execute(
                INSIGHT_COLS + "WHERE station_id = %s AND kind = 'patrol' AND created_at >= %s AND created_at < %s "
                "ORDER BY created_at DESC", (st["id"], t0, t1)).fetchall()]
            _attach_feedback(c, items, request.state.user)
        return {"site": st["code"], "date": day.isoformat(), "count": len(items), "items": items}
    s = listing.parse_sort(sort, PATROL_SORTS, "-created_at")
    a, b = listing.time_range(since, until)
    if date:
        _, t0, t1 = _local_day(st, date)
        a, b = max(a, t0) if a else t0, min(b, t1) if b else t1
    args = {"sid": st["id"], "since": a, "until": b}
    conds = ["station_id = %(sid)s", "kind = 'patrol'", "created_at >= %(since)s" if a else None,
             "created_at < %(until)s" if b else None]
    with limited() as c:
        out = listing.fetch_cursor(c, cols=INSIGHT_COLS[len("SELECT "):-len(" FROM agent_insight ")], from_sql="agent_insight",
                                   conds=conds, args=args, sort=s, keys=PATROL_SORTS[s],
                                   params=listing.CursorParams(cursor or None, page_size, with_total, anchor or None))
        out["items"] = [_row(r, tz, st) for r in out["items"]]
        _attach_feedback(c, out["items"], request.state.user)
    return {"site": st["code"], **out}


REPORT_SORTS: listing.Sorts = {
    "-date": (listing.SortKey("r.period_start", True, "time"), listing.SortKey("r.kid", True)),
    "date": (listing.SortKey("r.period_start", False, "time"), listing.SortKey("r.kid", False)),
}
# 同一天重跑过的只取最新一份（同 /ai/daily 的 index）。游标末键用当天最早一份的 id（kid）：重跑会换掉 r.id，kid 不变，翻页途中重跑不重复、不漏
REPORT_FROM = ("(SELECT DISTINCT ON (period_start) id, min(id) OVER (PARTITION BY period_start) AS kid, period_start, status, payload FROM agent_insight "
               "WHERE station_id = %(sid)s AND kind = 'daily_report' AND status <> 'running' "
               "ORDER BY period_start DESC, created_at DESC) r")
REPORT_COLS = ("r.period_start, r.status, jsonb_array_length(coalesce(r.payload->'findings', '[]')), "
               "(SELECT count(*) FROM jsonb_array_elements(coalesce(r.payload->'findings', '[]')) f "
               " WHERE f->>'level' IN ('待改进', '提示')), r.id")


class ReportIndexItem(BaseModel):
    id: int = Field(description="日报 id（agent_insight.id）")
    date: str = Field(description="报告日期 YYYY-MM-DD（站本地）")
    status: str = Field(description="ok / failed / stale_data / skipped")
    findings: int = Field(description="发现条数")
    attention: int = Field(description="待关注条数（待改进 + 提示）")


class ReportPageOut(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"site": "st-lab-01", "items": [
        {"id": 812, "date": "2026-11-15", "status": "ok", "findings": 4, "attention": 1}], "page_size": 20,
        "next_cursor": "eyJ2IjoxLC4uLn0"}]}}
    site: str = Field(description="站 code")
    items: list[ReportIndexItem] = Field(description="本页日报目录，同一天重跑过的只取最新一份")
    page_size: int = Field(description="每页条数")
    next_cursor: str | None = Field(description="下一页游标，原样传回；null = 没有下一页")
    total: int | None = Field(None, description="只在 with_total=1 时出现；封顶 10000")
    total_capped: bool | None = Field(None, description="只在 with_total=1 时出现；true = 实际超过 10000 份")


@router.get("/api/sites/{site}/ai/reports", tags=[T.AI], response_model=ReportPageOut, response_model_exclude_unset=True,
            summary="日报目录（游标分页）",
            responses={400: {"description": "sort / cursor / anchor 不合法"}, 402: {"description": "年费许可已停（license_suspended）"},
                       403: {"description": "没有该站权限"}, 404: {"description": "站不存在"}},
            openapi_extra={**perm.station(), "x-rate-limit": "无单独限流（走全局会话鉴权）。"})
def ai_reports(site: Annotated[str, Path(description="站 code 或 id")], request: Request,
               sort: str | None = Query(None, description="-date（默认，新的在前）/ date（最早在前）"),
               cursor: str | None = Query(None, max_length=listing.CURSOR_MAX, description="不透明游标，原样传回 next_cursor"),
               page_size: int = Query(listing.PAGE_SIZE_DEFAULT, ge=1, le=listing.PAGE_SIZE_MAX, description="每页条数，1–100，默认 20"),
               with_total: bool = Query(False, description="1 = 返回 total（封顶 10000）"),
               anchor: str | None = Query(None, max_length=40, description="跳到日期（报告日期），和 cursor 互斥；只写日期按北京时间当天 00:00")):
    """日报目录，游标分页（列表分页规范 §3）。每行 {id, date, status, findings, attention}，同 /ai/daily 的 index；
    取某一份的正文用 /ai/daily?date=。"""
    st = _site(request, site)
    tz = ZoneInfo(st["tz"])
    s = listing.parse_sort(sort, REPORT_SORTS, "-date")
    with limited() as c:
        out = listing.fetch_cursor(c, cols=REPORT_COLS, from_sql=REPORT_FROM, conds=[], args={"sid": st["id"]}, sort=s,
                                   keys=REPORT_SORTS[s], params=listing.CursorParams(cursor or None, page_size, with_total, anchor or None))
    out["items"] = [{"id": i, "date": p.astimezone(tz).date().isoformat(), "status": st_, "findings": n, "attention": at}
                    for p, st_, n, at, i in out["items"]]
    return {"site": st["code"], **out}


@router.get("/api/sites/{site}/ai/daily", tags=[T.AI])
def ai_daily(site: str, request: Request, date: str | None = Query(None, description="YYYY-MM-DD；缺省 = 最近一份")):
    """某天的日报（缺省 = 最近一份）+ 最近 30 份日报目录。日报文字（summary、markdown 含标题、发现的 title / cause / suggestion、
    timeline 的 event、basis 的 label / range / error / note）里出现本站站码时换成项目名再返回：新日报生成时就用项目名，
    旧日报只在读的时候换，库里不改；`site` 仍是站码，链接、路径、参数、被 ASCII 引号或反引号包住的站码不换。"""
    st = _site(request, site)
    tz = ZoneInfo(st["tz"])
    with limited() as c:
        if date:
            _, t0, _ = _local_day(st, date)
            r = c.execute(INSIGHT_COLS + "WHERE station_id = %s AND kind = 'daily_report' AND period_start = %s "
                          "AND status <> 'running' ORDER BY created_at DESC LIMIT 1", (st["id"], t0)).fetchone()
        else:
            r = c.execute(INSIGHT_COLS + "WHERE station_id = %s AND kind = 'daily_report' AND status <> 'running' "
                          "ORDER BY period_start DESC, created_at DESC LIMIT 1", (st["id"],)).fetchone()
        report = _row(r, tz, st) if r else None
        if report:
            _attach_feedback(c, [report], request.state.user)
        idx = c.execute(
            "SELECT DISTINCT ON (period_start) period_start, status, jsonb_array_length(coalesce(payload->'findings', '[]')), "
            "  (SELECT count(*) FROM jsonb_array_elements(coalesce(payload->'findings', '[]')) f "
            "   WHERE f->>'level' IN ('待改进', '提示')) "
            "FROM agent_insight WHERE station_id = %s AND kind = 'daily_report' AND status <> 'running' "
            "ORDER BY period_start DESC, created_at DESC LIMIT 30", (st["id"],)).fetchall()
    return {"site": st["code"], "date": date or (report or {}).get("date"), "report": report,
            "index": [{"date": p.astimezone(tz).date().isoformat(), "status": s, "findings": n, "attention": a}
                      for p, s, n, a in idx]}


class FeedbackBody(BaseModel):
    insight_id: int
    finding_key: str = Field("", max_length=80, description="空串 = 对整条巡检 / 整份日报")
    useful: bool


@router.post("/api/sites/{site}/ai/feedback", tags=[T.AI])
def ai_feedback(site: str, body: FeedbackBody, request: Request):
    st = _site(request, site)
    user = request.state.user
    with limited() as c:
        r = c.execute("SELECT payload FROM agent_insight WHERE id = %s AND station_id = %s", (body.insight_id, st["id"])).fetchone()
        if r is None:   # 不暴露别的站的 insight id 是否存在
            raise HTTPException(404, "insight not found in this site")
        keys = {f.get("key") for f in (r[0] or {}).get("findings") or []}
        if body.finding_key and body.finding_key not in keys:
            raise HTTPException(400, f"finding_key {body.finding_key!r} 不在这条结果里")
        row = c.execute(
            "INSERT INTO agent_feedback (insight_id, finding_key, user_id, user_login, useful) VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (insight_id, finding_key, user_id) DO UPDATE SET useful = EXCLUDED.useful, updated_at = now() "
            "RETURNING id, updated_at", (body.insight_id, body.finding_key, user["id"], user["login"], body.useful)).fetchone()
    return {"ok": True, "id": row[0], "insight_id": body.insight_id, "finding_key": body.finding_key, "useful": body.useful,
            "updated_at": row[1].isoformat(timespec="seconds")}


# =====================================================================
# 启停机运行段（1 s 原始数据）。口径与诊断 machine_window 的 starts 完全一致：GOOD 样本按时间排序，
# 运行 = 功率 ≥ stop_ratio × 额定（实验台 0.6 kW × 5% = 30 W；24 V 电源常驻约 14 W 低于阈值），启动 = 相邻样本 停机 → 运行。
# =====================================================================
def runs_from_transitions(rows: list[tuple], t0_ms: int) -> list[dict]:
    """rows = [(时间 ms, 本样本运行?, 上一样本运行? | None[, 与上一样本间隔超过 cap?, 上一样本时间 ms])]：
    窗口内第一条样本 + 之后每个跳变 + 每个断数后的第一条样本。
    - 窗口前（cap 秒内）已在运行 → 从窗口起点开一段 in_progress（不算本窗口的启动）；窗口内首条就在运行而前面没数据 → 同样 in_progress。
    - 断数（相邻样本间隔 > cap）不跨缺数拼接：运行段在断数前最后一个样本处结束（gap_after）；断数后仍在运行的另起一段 after_gap
      （和诊断 machine_window 一致：停机 → 运行才算启动，断数前后都在运行不算）。
    - 最后一段没停 → open_end。"""
    out, cur = [], None
    for i, row in enumerate(rows):
        t, on, prev = row[0], row[1], row[2]
        gap, prev_t = (row[3], row[4]) if len(row) > 3 else (False, None)
        if gap:
            if cur is not None:
                cur.update(end_ms=prev_t, gap_after=True)
                out.append(cur)
                cur = None
            if on and prev is False:
                cur = {"start_ms": t, "end_ms": None}
            elif on:
                cur = {"start_ms": t, "end_ms": None, "after_gap": True}
            continue
        if i == 0 and prev is True:        # 窗口起点正在运行（窗口前已开始）
            if on:
                cur = {"start_ms": t0_ms, "end_ms": None, "in_progress": True}
            else:
                out.append({"start_ms": t0_ms, "end_ms": t, "in_progress": True})
            continue
        if i == 0 and prev is False and not on:
            continue
        if on and prev is False:
            cur = {"start_ms": t, "end_ms": None}
        elif on and prev is None:
            cur = {"start_ms": t, "end_ms": None, "in_progress": True}
        elif not on and cur is not None:
            cur["end_ms"] = t
            out.append(cur)
            cur = None
    if cur is not None:
        cur["open_end"] = True
        out.append(cur)
    return out


@router.get("/api/runs", tags=[T.AI])
def runs(st: A.StationDep, start: int = Query(..., description="ms"), end: int | None = Query(None, description="ms"),
         machine: str | None = Query(None, description="空压机 code，缺省 = 本站第一台")):
    t0, t1 = A._parse_range(None, start, end)
    if (t1 - t0).total_seconds() > 7 * 86400 + 60:
        raise ApiError(400, "range too long (max 7 days)", code="invalid_time_range")
    with limited(statement_ms=20_000, raw_scan=True) as c:
        meta = A._station_meta(c, st["id"])
        ms = [m for m in meta["machines"] if m["p_pid"] and (machine is None or m["code"] == machine)]
        if not ms:
            raise HTTPException(404, f"no metered compressor {machine or ''} in this station")
        m = ms[0]
        rated = float(m["rated"].get("rated_kw", 37))
        thr = A.STOP_RATIO * rated
        cap = diag.gap_cap_s(m.get("iv"))
        cfg = {"state": {"load_ratio": A.LOAD_RATIO, "stop_ratio": A.STOP_RATIO}}
        agg = machine_window(c, m, t0, t1, cfg)
        # 向前多取 cap 秒判断窗口起点的状态；窗口内第一条样本无论是否跳变都取出来（窗口前已在运行、窗口内继续运行的段不能丢）
        rows = c.execute(
            "WITH s AS (SELECT time, value >= %(thr)s AS on_ FROM telemetry WHERE point_id = %(pid)s AND quality = 'GOOD' "
            "  AND time >= %(t0)s - make_interval(secs => %(cap)s) AND time < %(t1)s), "
            "z AS (SELECT time, on_, lag(on_) OVER (ORDER BY time) AS prev, lag(time) OVER (ORDER BY time) AS prev_t FROM s) "
            "SELECT time, on_, prev, coalesce(time - prev_t > make_interval(secs => %(cap)s), false), prev_t FROM z "
            "WHERE time >= %(t0)s AND (prev IS DISTINCT FROM on_ OR time - prev_t > make_interval(secs => %(cap)s) "
            "  OR time = (SELECT min(time) FROM s WHERE time >= %(t0)s)) ORDER BY time",
            {"thr": thr, "pid": m["p_pid"], "t0": t0, "t1": t1, "cap": cap}).fetchall()
    tz = ZoneInfo(st["tz"])
    ms_ = lambda t: int(t.timestamp() * 1000)  # noqa: E731
    out_runs = runs_from_transitions([(ms_(t), on, prev, gap, ms_(pt) if pt else None) for t, on, prev, gap, pt in rows],
                                     ms_(t0))
    starts = [r for r in out_runs if not r.get("in_progress") and not r.get("after_gap")]
    by_hour: dict[str, int] = {}
    for r in starts:
        h = datetime.fromtimestamp(r["start_ms"] / 1000, tz).strftime("%m-%d %H:00")
        by_hour[h] = by_hour.get(h, 0) + 1
    return {"station_id": st["id"], "machine": m["code"], "drive": m["rated"].get("drive", "fixed"),
            "start": t0.astimezone(tz).isoformat(timespec="seconds"), "end": t1.astimezone(tz).isoformat(timespec="seconds"),
            "threshold_kw": round(thr, 4), "starts": agg.starts, "starts_by_hour": by_hour,
            "run_s": round(agg.load_s + agg.unload_s, 1), "good_s": round(agg.good_s, 1), "kwh": round(agg.kwh, 4),
            "runs": out_runs[:500], **({"runs_truncated": True} if len(out_runs) > 500 else {}),
            "method": (f"1 s 原始功率（GOOD 样本，相邻样本时间差有界积分）；功率 ≥ {A.STOP_RATIO:.0%} 额定（{thr * 1000:.0f} W）为运行，"
                       "启动 = 停机 → 运行的跳变；与平台诊断（diag_hourly / 总览今日启停）同一口径")}
