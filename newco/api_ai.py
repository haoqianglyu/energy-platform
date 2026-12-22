"""api：AI 巡检 / 日报的只读接口 + 反馈，以及启停机运行段（1 s 原始数据，agent 工具和平台诊断同一口径）。

GET  /api/sites/{site}/ai/latest            最新一次巡检（含失败 / 数据过期）+ 上次成功的巡检 + 今日发现计数 + 下次巡检时间
GET  /api/sites/{site}/ai/patrols?date=      某天（站本地日期，缺省今天）的全部巡检，新的在前
  带 cursor / anchor / since / until / sort / page_size / with_total 任一参数时走游标分页（列表分页规范 §3）
GET  /api/sites/{site}/ai/daily?date=        某天的日报（缺省 = 最近一份）+ 最近 30 份日报目录
GET  /api/sites/{site}/ai/reports            日报目录，游标分页（报告日期倒序 / 正序，anchor）
POST /api/sites/{site}/ai/feedback           {"insight_id", "finding_key"?, "useful"}：「有用 / 没用」，同一人同一条可改
GET  /api/runs?station_id=&start=&end=[&machine=]   启停机运行段：1 s 原始功率「停机 → 运行」跳变（≤ 7 天）
POST /api/sites/{site}/ai/chat               AI 问答建任务（P2-12a，AI_CHAT=1 才有，只给平台管理员）→ 202 {id}
GET  /api/sites/{site}/ai/chat/{id}          AI 问答取结果：状态、步骤进度、回答（只有提问人本人取得到）
POST /api/sites/{site}/ai/chat/files?filename=   AI 问答的附件：上传（AI_CHAT_FILES=1 才有）→ 201 {id}，提问时带上
GET  /api/sites/{site}/ai/chat/files/{id}    AI 问答的附件：原件（只有上传的人在同一个站上取得到）
GET  /api/admin/ai/chat-usage?range=         AI 问答用量（AI_CHAT_SCOPE=1 才有，只给平台管理员）：按账号的提问、被拦、归类、费用，没有问题原文

年费许可：上面四个 AI / 日报接口在 LICENSE_ENFORCE=1 且站已停（suspended / archive_due）时返回 402 {"detail": {"code": "license_suspended", ...}}；/api/runs 是原始数据，不拦。
权限：{site} = 站 code 或 id，按 user_scopes 校验（同 ?station_id=，越权 403）；反馈要求能看到该站（viewer 也可以反馈）。
结果由 compose 服务 agent 写 agent_insight（api 只读），反馈写 agent_feedback。
站码：巡检 / 日报里给人看的文字（summary、error、markdown、findings 的 title / cause / suggestion、timeline 的 event、basis 的
label / range / error / note）出现本站站码时，返回前换成项目名（newco/site_names.py；旧记录按站码写的，只在读时换，不回改库）；`site` 字段仍是站码。
"""
from __future__ import annotations

from contextlib import contextmanager
import re
import unicodedata
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID
from datetime import date as date_cls, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import psycopg
from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from .apidoc import T, perm
from .errors import ApiError
from pydantic import BaseModel, Field

from . import api as A
from . import agent_chat as AC
from . import chat_files as CF
from . import cfglocal, devalias, devfind, diag, license, listing, site_names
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


# =====================================================================
# 看板 AI 问答的任务通道（P2-12a，规划 phase2-model-ai.md 2.4 节、问题 N2）。由 AI_CHAT=1 打开，默认关（关时 404）。
# api 只插一行 agent_chat（queued）并 NOTIFY，agent 容器领走、写步骤进度和回答；看板每秒轮询取结果。百炼密钥不进 api。
# 现阶段只给平台账号（拍板 20①）：两个接口都先查开关、再查平台管理员（服务端查），再过 _site()（站点可见、产品模块闸、年费许可闸）。
# 时限、费用、频率的数字在 newco/agent_chat.py（和 agent 同一份）。
# =====================================================================
CHAT_LOCK = 7206   # pg_advisory_xact_lock(7206, hashtext(user_id))：同一个人的建任务排队（每分钟次数不会被并发冲破）
BJ = ZoneInfo("Asia/Shanghai")
ALIAS_LOCK = 7205  # 同 api_admin_alias.ALIAS_LOCK：同一台设备的别名写（手工的和学来的）排队，每台上限不会被并发冲破；总在 CHAT_LOCK 之后拿


class ChatAskBody(BaseModel):
    model_config = {"extra": "forbid", "json_schema_extra": {"examples": [
        {"question": "2 号空压机昨天用了多少电", "session_id": "s-20261210-1"}]}}
    question: str = Field(min_length=1, max_length=1000, description="问题，去首尾空白后 1–500 字，不能含控制字符（换行、制表符除外）")
    session_id: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{1,64}$", description="前端的会话标识（同一个对话里的连续提问），可不传")
    picked_device_id: int | None = Field(None, ge=1, description="用户在上一轮候选里点选的设备（本站在用的设备），可不传")
    pick_from: int | None = Field(None, ge=1, description="点选来自哪一轮：上一轮 need_pick 的任务 id（本人在本站问的）。和 picked_device_id 一起传时，"
                                                         "把那一轮找设备用的说法记成这台设备的学来的别名（learned），再带着选中的设备重新问")
    attachments: list[UUID] | None = Field(None, max_length=CF.MAX_FILES, description=f"附件 id（先用「AI 问答的附件：上传」），最多 {CF.MAX_FILES} 个；"
                                           "只能是本人在本站传的、还没过期的。开关 AI_CHAT_FILES 关着时不能带")


class ChatFile(BaseModel):
    id: UUID = Field(description="附件 id")
    name: str = Field(description="文件名")
    size: int = Field(description="上传时的大小（字节）")
    kind: Literal["image", "file"] = Field(description="image 图片 / file 文档")
    url: str | None = Field(description="原件地址（要登录，只有上传的人取得到）；过期后为 null")
    thumb_url: str | None = Field(description="缩略图地址：图片同 url，文档为 null")
    state: Literal["ok", "expired"] = Field(description=f"ok 能看 / expired 过了 {CF.KEEP_DAYS} 天，内容已清掉")


class ChatCreated(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"id": 1024, "status": "queued", "created_at": "2026-12-10T10:00:00+08:00"}]}}
    id: int = Field(description="任务 id，用它轮询取结果")
    status: str = Field(description="固定 queued")
    created_at: str = Field(description="建任务时刻（站本地时间）；超时从这里起算")


class ChatStep(BaseModel):
    at: str | None = Field(description="写这一步的时刻（站本地时间）")
    text: str = Field(description="简短中文状态，由程序按固定模板生成（例：正在找设备），不含模型原文、别站编码、原始错误")


class ChatOut(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{
        "id": 1024, "site": "st-lab-01", "status": "done", "question": "2 号空压机昨天用了多少电", "session_id": "s-1",
        "picked_device_id": None, "answer": "……", "candidates": None, "sources": [],
        "steps": [{"at": "2026-12-10T10:00:01+08:00", "text": "正在识别问题"}], "fail_reason": None, "refuse_reason": None, "error": None,
        "tokens": 0, "cost_cny_est": 0.0, "created_at": "2026-12-10T10:00:00+08:00", "started_at": "2026-12-10T10:00:01+08:00",
        "finished_at": "2026-12-10T10:00:04+08:00"}]}}
    id: int = Field(description="任务 id")
    site: str = Field(description="站 code")
    status: Literal["queued", "running", "done", "need_pick", "failed", "refused"] = Field(
        description="queued 排队中 / running 回答中 / done 已回答 / need_pick 要在候选里点选 / failed 失败 / refused 拒答（原因见 refuse_reason）；"
                    f"建任务起超过 {AC.TOTAL_TIMEOUT_S} 秒仍未结束、或排队超过 {AC.QUEUE_TIMEOUT_S} 秒仍没开始的，按 failed 返回")
    question: str = Field(description="问题原文")
    session_id: str | None = Field(description="会话标识")
    picked_device_id: int | None = Field(description="点选的设备")
    answer: str | None = Field(description="回答（done / refused 时有）")
    candidates: list[dict] | None = Field(description="候选设备（need_pick 时有）")
    attachments: list[ChatFile] | None = Field(None, description="这一问带的附件；没带为 null")
    sources: list[dict] | dict | None = Field(
        description="数据来源（由程序汇总，不在 answer 里）：{label, devices?, points?, items?, count?, start?, end?, at?}。items 是每个测点的名称和给模型看的数："
                    "{point, device（名称（位号），全站测点为 null）, name, unit, values: [{agg: last / avg / max / min / sum, value}]}；count 是告警条数。"
                    "带的附件是 {label: 附件, kind: attachment, attachment_id, name, quote?}；quote 是摆在回答下面的附件原文：{image（是不是图片读出来的）, cited（是回答用到的几行，否则是前几行）, "
                    "more（还有几行没摆）, rows: [{part, no, text} 或 {part, no, cells: [{head, text, on}]}]}")
    steps: list[ChatStep] = Field(description="步骤进度，按时间先后；轮询时逐行追加")
    fail_reason: Literal["queue_timeout", "timeout", "internal"] | None = Field(description="failed 的原因码")
    refuse_reason: Literal["cost_cap", "out_of_scope"] | None = Field(description="refused 的原因码：cost_cap 本站当日费用已到上限 / "
                                                                                  "out_of_scope 问题和平台无关（AI_CHAT_SCOPE 开着时才有）")
    error: str | None = Field(description="failed 时给人看的固定说明（不含原始错误文本）")
    tokens: int = Field(description="已花 token（输入 + 输出）")
    cost_cny_est: float = Field(description="估算费用（元）")
    created_at: str = Field(description="建任务时刻")
    started_at: str | None = Field(description="agent 领走的时刻")
    finished_at: str | None = Field(description="结束时刻")


_CHAT_ERRS = {401: {"description": "未登录或会话过期"},
              402: {"description": "年费许可已停（license_suspended，LICENSE_ENFORCE=1 时）"},
              403: {"description": "不是平台管理员（问答目前只给平台用），站不在管辖范围，或没开通诊断报告模块（product_not_enabled）"},
              404: {"description": "功能未开启（AI_CHAT），站不存在，或任务不存在 / 不是本人在本站问的"}}
CHAT_RATE_DOC = (f"每站每天（站本地日期）问答估算费用合计满 {AC.DAILY_CAP_CNY:g} 元后 429 daily_quota_exceeded（Retry-After 到站本地次日 0 点）；"
                 f"每个账号每 {AC.RATE_WINDOW_S} 秒最多 {AC.RATE_PER_MIN} 问，超了 429 rate_limited（带 Retry-After）；"
                 f"AI_CHAT_SCOPE 开着时每个账号每天（北京时间，跨站合计）最多 {AC.USER_DAILY} 问，超了 429 user_daily_limit（Retry-After 到次日 0 点）。")


def _chat_gate(request: Request, site: str) -> dict:
    """开关 → 平台管理员 → 站点（可见、产品模块闸、年费许可闸）。"""
    from . import authz
    if not AC.enabled():
        raise ApiError(404, "AI 问询未开启", "not_found")
    with A.pool.connection() as c:
        authz.principal(c, request).require_platform_admin("AI 问询目前只给平台管理员")
    return _site(request, site)


def _bj_day0(now: datetime) -> datetime:
    """北京时间当天 0 点。"""
    return datetime.combine(now.astimezone(BJ).date(), time(0), BJ)


def _clean_question(s: str) -> str:
    s = s.strip()
    if not s or len(s) > 500 or any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") and ch not in "\n\t\u200d" for ch in s):
        raise ApiError(422, [{"loc": ["body", "question"], "msg": "问题去首尾空白后要 1–500 字，不能含控制字符", "type": "value_error"}], "validation_failed")
    return s


@router.post("/api/sites/{site}/ai/chat", tags=[T.AI], status_code=202, response_model=ChatCreated, summary="AI 问答：建任务",
             responses={**_CHAT_ERRS, 422: {"description": "问题为空 / 超过 500 字 / 含控制字符，session_id 格式不对，带了未知字段，"
                                                         "picked_device_id 不是本站在用的设备，或 pick_from 不对（validation_failed）"},
                        429: {"description": "当日费用上限（daily_quota_exceeded）、每分钟次数（rate_limited）或每人每天次数（user_daily_limit）"}},
             openapi_extra={**perm.platform(write=True), "x-rate-limit": CHAT_RATE_DOC})
def ai_chat_ask(site: Annotated[str, Path(description="站 code 或 id")], body: ChatAskBody, request: Request):
    """问一句：插一行任务（queued）并通知 agent 容器，立即返回任务 id；用「AI 问答：取结果」每秒轮询。
    上一轮是 need_pick 时，用户点了候选：带 picked_device_id 和 pick_from 重新问，api 先把那一轮的说法记成这台设备的学来的别名。
    审计 `ai.chat_ask`：不记问题原文；站和任务 id 只写在明细里，审计行不挂站（服务商、客户的操作日志里看不到平台在问他们的项目）。"""
    from . import audit
    st = _chat_gate(request, site)
    q = _clean_question(body.question)
    user = request.state.user
    tz = ZoneInfo(st["tz"])
    with limited() as c:
        if body.picked_device_id is not None and c.execute(
                "SELECT 1 FROM device WHERE id = %s AND station_id = %s AND status <> 'retired'",
                (body.picked_device_id, st["id"])).fetchone() is None:
            raise ApiError(422, [{"loc": ["body", "picked_device_id"], "msg": "不是本站在用的设备", "type": "value_error"}],
                           "validation_failed")
        term = _pick_term(c, body, st["id"], user["id"])
        files = _use_files(c, body.attachments, st["id"], user["id"])
        c.execute("SELECT pg_advisory_xact_lock(%s, hashtext(%s::text))", (CHAT_LOCK, user["id"]))
        now = c.execute("SELECT now()").fetchone()[0].astimezone(tz)
        day0 = datetime.combine(now.date(), time(0), tz)
        spent = float(c.execute("SELECT coalesce(sum(cost_cny_est), 0) FROM agent_chat WHERE station_id = %s AND created_at >= %s",
                                (st["id"], day0)).fetchone()[0])
        if spent >= AC.DAILY_CAP_CNY:
            wait = max(1, int((day0 + timedelta(days=1) - now).total_seconds()) + 1)
            raise ApiError(429, AC.REFUSED_TEXT, "daily_quota_exceeded",
                           headers={"Retry-After": str(wait)}, extra={"retry_after_s": wait})
        n, oldest = c.execute("SELECT count(*), min(created_at) FROM agent_chat WHERE user_id = %s "
                              "AND created_at > now() - make_interval(secs => %s)", (user["id"], AC.RATE_WINDOW_S)).fetchone()
        if n >= AC.RATE_PER_MIN:
            wait = max(1, int(AC.RATE_WINDOW_S - (now - oldest).total_seconds()) + 1)
            raise ApiError(429, f"问得太快了，{wait} 秒后再问（每分钟最多 {AC.RATE_PER_MIN} 问）", "rate_limited",
                           headers={"Retry-After": str(wait)}, extra={"retry_after_s": wait})
        if AC.scope_enabled():
            bj0 = _bj_day0(now)
            if c.execute("SELECT count(*) FROM agent_chat WHERE user_id = %s AND created_at >= %s", (user["id"], bj0)).fetchone()[0] >= AC.USER_DAILY:
                wait = max(1, int((bj0 + timedelta(days=1) - now).total_seconds()) + 1)
                raise ApiError(429, AC.USER_DAILY_TEXT, "user_daily_limit", headers={"Retry-After": str(wait)}, extra={"retry_after_s": wait})
        alias_id = None
        if term is not None:   # 用户点了候选：那一轮的说法记成学来的别名（由 api 写，agent 不写业务表）；已有同名别名就不重复写
            # 每台上限：同一事务里按设备串行（先锁再数再插），并发点选也不会超过 MAX_LEARNED；满了不学、不报错
            c.execute("SELECT pg_advisory_xact_lock(%s, %s)", (ALIAS_LOCK, body.picked_device_id))
            n = c.execute("SELECT count(*) FROM device_alias WHERE device_id = %s AND source = 'learned'",
                          (body.picked_device_id,)).fetchone()[0]
            r = None if n >= devalias.MAX_LEARNED else c.execute(
                "INSERT INTO device_alias (device_id, alias, source, created_by) VALUES (%s, %s, 'learned', %s) "
                "ON CONFLICT DO NOTHING RETURNING id", (body.picked_device_id, term, user["id"])).fetchone()
            alias_id = r and r[0]
        cid, created = c.execute(
            "INSERT INTO agent_chat (station_id, user_id, session_id, question, picked_device_id, file_ids) VALUES (%s, %s, %s, %s, %s, %s) "
            "RETURNING id, created_at", (st["id"], user["id"], body.session_id, q, body.picked_device_id, files)).fetchone()
        c.execute("SELECT pg_notify(%s, %s)", (AC.CHANNEL, str(cid)))   # 提交时才发出
        audit.audit(c, request, "ai.chat_ask", "agent_chat", cid,
                    {"station_id": st["id"], "site": st["code"], "chat_id": cid, "chars": len(q),
                     "picked_device_id": body.picked_device_id, "pick_from": body.pick_from, "learned_alias_id": alias_id,
                     **({"files": len(files)} if files else {})},
                    platform_only=True)
    return {"id": cid, "status": "queued", "created_at": created.astimezone(tz).isoformat(timespec="seconds")}


def _use_files(c, ids: list[UUID] | None, station_id: int, user_id: int) -> list[UUID] | None:
    """随问题提交的附件：都要是本人在本站传的、还没清掉的，否则 422（不说是哪一种）；第一次用时记 used_at。"""
    ids = list(dict.fromkeys(ids or []))
    if not ids:
        return None
    ok = CF.enabled() and len(c.execute(
        "UPDATE agent_chat_file SET used_at = coalesce(used_at, now()) WHERE id = ANY(%s) AND station_id = %s AND user_id = %s "
        f"AND {CF.ALIVE_SQL} RETURNING id", (ids, station_id, user_id)).fetchall()) == len(ids)
    if not ok:
        raise ApiError(422, [{"loc": ["body", "attachments"], "msg": "附件不存在或已过期，请重新上传", "type": "value_error"}], "validation_failed")
    return ids


def _pick_term(c, body: ChatAskBody, station_id: int, user_id: int) -> str | None:
    """pick_from 校验：要和 picked_device_id 一起传，指向本人在本站的一轮 need_pick，选中的设备在那一轮的候选里，否则 422。
    通过后返回要学的说法；下面几种照样建任务、只是不学（返回 None）：
    - 说法（agent 找设备用的词）归一后不是那一轮原问题里的连续片段（模型改写过的说法不学）；不合别名规则；
    - 泛称：等于候选的类型名、区域名，或别的候选的名称 / 位号；组合说法：同时含区域名和类型名（「3号车间的空压机」）；
    - 纯序号：只有编号、没有类型词（「二号」「2号」「1#」「2号机」，按 devfind.key 归一后只剩数字，或数字 + 「机 / 台」）；
    每台上限（devalias.MAX_LEARNED）在写入时按设备加锁再数，见 ai_chat_ask。"""
    if body.pick_from is None:
        return None
    r = None if body.picked_device_id is None else c.execute(
        "SELECT candidates, question FROM agent_chat WHERE id = %s AND station_id = %s AND user_id = %s AND status = 'need_pick'",
        (body.pick_from, station_id, user_id)).fetchone()
    cands = r[0] if r and isinstance(r[0], list) else []
    hit = next((x for x in cands if isinstance(x, dict) and x.get("device_id") == body.picked_device_id), None)
    if hit is None:
        raise ApiError(422, [{"loc": ["body", "pick_from"], "msg": "不是本人在本站的一轮候选，或选中的设备不在那一轮的候选里",
                              "type": "value_error"}], "validation_failed")
    try:
        term = devalias.clean(str(hit.get("term") or ""))
    except ValueError:
        return None
    k = lambda x: devalias.norm(str(x)).replace(" ", "")  # noqa: E731
    cs = [x for x in cands if isinstance(x, dict)]
    types = {k(x.get("type_name") or "") for x in cs} - {""}
    areas = {k(a) for x in cs for a in x.get("area") or []} - {""}
    others = {k(v) for x in cs if x is not hit for v in (x.get("name") or "", x.get("code") or "")} - {""}
    t = k(term)
    if (devalias.norm(term) not in devalias.norm(str(r[1]))   # 连续片段按原问题的字符比（只做大小写 / 全半角归一，不去内部空格）
            or t in types | areas | others or (any(a in t for a in areas) and any(y in t for y in types))
            or re.fullmatch(r"\d+[机台]?", devfind.key(term))):
        return None
    return term


CHAT_COLS = ("SELECT id, status, question, session_id, picked_device_id, answer, candidates, sources, steps, fail_reason, tokens, "
             "cost_cny_est, created_at, started_at, finished_at, file_ids, "
             "status IN ('queued', 'running') AND created_at < now() - make_interval(secs => %(total)s), "
             "status = 'queued' AND created_at < now() - make_interval(secs => %(queue)s), "
             f"{AC.BLOCKED_SQL} FROM agent_chat ")
CHAT_FILE_IDS = 15   # CHAT_COLS 里 file_ids 是第几列（从 0 数）


def _iso(v, tz) -> str | None:
    if isinstance(v, str):
        try:
            v = datetime.fromisoformat(v)
        except ValueError:
            return None
    return v.astimezone(tz).isoformat(timespec="seconds") if isinstance(v, datetime) else None


@router.get("/api/sites/{site}/ai/chat/{chat_id}", tags=[T.AI], response_model=ChatOut, summary="AI 问答：取结果",
            responses=_CHAT_ERRS, openapi_extra={**perm.platform(), "x-rate-limit": "无单独限流（走全局会话鉴权）；前端每秒一次、最长 240 秒。"})
def ai_chat_get(site: Annotated[str, Path(description="站 code 或 id")],
                chat_id: Annotated[int, Path(description="任务 id（建任务返回的 id）")], request: Request):
    """取一次提问的状态、步骤进度和回答。只有提问人本人在同一个站上取得到（别人的任务、别站的任务一律 404）。
    agent 没在跑时：建任务起超过 240 秒仍未结束、或排队超过 60 秒仍没被领走的，这里按 failed 返回（只算，不写库）。"""
    st = _chat_gate(request, site)
    tz = ZoneInfo(st["tz"])
    with limited() as c:
        r = c.execute(CHAT_COLS + "WHERE id = %(id)s AND station_id = %(sid)s AND user_id = %(uid)s",
                      {"id": chat_id, "sid": st["id"], "uid": request.state.user["id"],
                       "total": AC.TOTAL_TIMEOUT_S, "queue": AC.QUEUE_TIMEOUT_S}).fetchone()
        ids = r[CHAT_FILE_IDS] if r else None
        files = {x[0]: x for x in c.execute(f"SELECT id, name, size, kind, {CF.ALIVE_SQL} FROM agent_chat_file WHERE id = ANY(%s) AND station_id = %s "
                                            "AND user_id = %s", (ids, st["id"], request.state.user["id"])).fetchall()} if ids else {}
    if r is None:
        raise ApiError(404, "chat not found", "not_found")
    (cid, status, question, session_id, picked, answer, cands, sources, steps, reason, tokens, cost,
     created, started, finished, file_ids, overdue, queue_overdue, blocked) = r
    if overdue or queue_overdue:
        status, reason = "failed", "timeout" if overdue else "queue_timeout"
    return {"id": cid, "site": st["code"], "status": status, "question": question, "session_id": session_id,
            "picked_device_id": picked, "answer": answer, "candidates": cands, "sources": sources,
            "attachments": [_file_out(st, *files[i]) for i in file_ids if i in files] if file_ids else None,
            "steps": [{"at": _iso(s.get("at"), tz), "text": str(s.get("text") or "")} for s in steps or [] if isinstance(s, dict)],
            "fail_reason": reason if status == "failed" else None,
            "refuse_reason": ("out_of_scope" if blocked else "cost_cap") if status == "refused" else None,
            "error": AC.FAIL_TEXTS.get(reason) if status == "failed" else None,
            "tokens": int(tokens or 0), "cost_cny_est": float(cost or 0), "created_at": _iso(created, tz),
            "started_at": _iso(started, tz), "finished_at": _iso(finished, tz)}


# ---------- AI 问答的附件（AI_CHAT_FILES）----------
CHAT_FILE_LOCK = 7213   # pg_advisory_xact_lock(7213, 0)：附件上传排队，每人、全平台每天的额度不会被并发冲破（命名空间同 CHAT_LOCK 7206）
FILES = "/api/sites/{site}/ai/chat/files"
_FILE_ERRS = {**_CHAT_ERRS, 404: {"description": "功能未开启（AI_CHAT、AI_CHAT_FILES），站不存在，或附件不存在 / 已过期 / 不是本人在本站传的"}}
FILE_RATE = (f"每人每天（北京时间，跨站合计）最多 {CF.USER_DAILY_FILES} 个、{CF.USER_DAILY_BYTES >> 20} MB，全平台每天 {CF.ALL_DAILY_BYTES >> 20} MB，"
             "超了 429 daily_quota_exceeded（Retry-After 到次日 0 点）。")


class ChatFileCreated(ChatFile):
    model_config = {"json_schema_extra": {"examples": [{
        "id": "0b8f6a52-7c1e-4a55-9d7e-3f0f6a1c2b3d", "name": "铭牌.jpg", "size": 412345, "kind": "image", "mime": "image/jpeg", "state": "ok",
        "url": "/api/sites/st-lab-01/ai/chat/files/0b8f6a52-7c1e-4a55-9d7e-3f0f6a1c2b3d",
        "thumb_url": "/api/sites/st-lab-01/ai/chat/files/0b8f6a52-7c1e-4a55-9d7e-3f0f6a1c2b3d", "expires_at": "2026-12-29T10:00:00+08:00"}]}}
    mime: str = Field(description="按内容判断的类型")
    expires_at: str = Field(description=f"内容清掉的时刻（上传后 {CF.KEEP_DAYS} 天；没随问题提交的 {CF.UNUSED_H} 小时后就清掉）")


def _file_out(st: dict, fid, name, size, kind, alive=True) -> dict:
    url = f"/api/sites/{st['id']}/ai/chat/files/{fid}" if alive else None   # 用站 id：站码可能要转义
    return {"id": fid, "name": name, "size": size, "kind": kind, "url": url, "thumb_url": url if kind == "image" else None,
            "state": "ok" if alive else "expired"}


def _file_gate(request: Request, site: str) -> dict:
    if not CF.enabled():
        raise ApiError(404, "AI 问询的附件未开启", "not_found")
    return _chat_gate(request, site)


@router.post(FILES, tags=[T.AI], status_code=201, response_model=ChatFileCreated, summary="AI 问答的附件：上传",
             responses={**_FILE_ERRS, 413: {"description": "太大（too_large）"}, 415: {"description": "类型不收，或图片内容和后缀对不上（unsupported_type）"},
                        422: {"description": "文件名不合规，或文件是空的、损坏、加密、内容和后缀对不上；detail[0].msg 是给人看的说明（validation_failed）"}, 429: {"description": "当天的额度用完（daily_quota_exceeded）"}},
             openapi_extra={**perm.platform(write=True), "x-rate-limit": FILE_RATE, "requestBody": {"required": True, "content": {
                 "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}})
async def ai_chat_upload(site: Annotated[str, Path(description="站 code 或 id")], request: Request,
                         filename: Annotated[str, Query(max_length=300, description="原文件名")]):
    """请求体就是文件的原始字节（Content-Type: application/octet-stream）。图片 JPG / PNG / WEBP（≤ 5 MB，边长 ≤ 4096），文档 xlsx / csv / docx / 文字版 pdf
    （≤ 8 MB）；带宏的、旧版 Office、加密的不收。类型按内容判断。图片存之前去掉拍摄地点等附带信息。内容提问时才发给大模型服务。
    审计 `ai.chat_upload`：不记文件名和内容，不挂站。"""
    from .api_admin_import import _read_body
    st = await run_in_threadpool(_file_gate, request, site)
    try:
        name = CF.PI.clean_filename(unicodedata.normalize("NFC", filename))
        if any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in name):
            raise ValueError("文件名不能含控制字符")
    except ValueError as e:
        raise ApiError(422, [{"loc": ["query", "filename"], "msg": str(e), "type": "value_error"}], "validation_failed") from None
    data = await _read_body(request, CF.FILE_MAX, f"文件超过 {CF.FILE_MAX >> 20} MB")
    return await run_in_threadpool(_store_file, request, st, name, data)


def _store_file(request: Request, st: dict, name: str, data: bytes) -> dict:
    from . import audit
    try:
        kind, mime, content = CF.check(name, data)
    except CF.Unsupported as e:
        raise ApiError(415, str(e), "unsupported_type") from None
    except ValueError as e:
        raise ApiError(422, [{"loc": ["body", "file"], "msg": str(e), "type": "value_error"}], "validation_failed") from None
    uid = request.state.user["id"]
    with limited() as c:
        c.execute("SELECT pg_advisory_xact_lock(%s, 0)", (CHAT_FILE_LOCK,))
        now = c.execute("SELECT now()").fetchone()[0]
        n, mine, total = c.execute("SELECT count(*) FILTER (WHERE user_id = %(u)s), coalesce(sum(size) FILTER (WHERE user_id = %(u)s), 0), "
                                   "coalesce(sum(size), 0) FROM agent_chat_file WHERE created_at >= %(d)s", {"u": uid, "d": _bj_day0(now)}).fetchone()
        why = (f"你今天传的附件已到上限（{CF.USER_DAILY_FILES} 个）" if n >= CF.USER_DAILY_FILES else
               f"你今天传的附件合计已到上限（{CF.USER_DAILY_BYTES >> 20} MB）" if mine + len(content) > CF.USER_DAILY_BYTES else
               "平台今天的附件容量已用完" if total + len(content) > CF.ALL_DAILY_BYTES else None)
        if why:
            wait = max(1, int((_bj_day0(now) + timedelta(days=1) - now).total_seconds()) + 1)
            raise ApiError(429, f"{why}，明天再传", "daily_quota_exceeded", headers={"Retry-After": str(wait)}, extra={"retry_after_s": wait})
        fid, created = c.execute("INSERT INTO agent_chat_file (station_id, user_id, name, kind, mime, size, content) VALUES (%s, %s, %s, %s, %s, %s, %s) "
                                 "RETURNING id, created_at", (st["id"], uid, name, kind, mime, len(content), content)).fetchone()
        audit.audit(c, request, "ai.chat_upload", "agent_chat_file", str(fid), {"station_id": st["id"], "site": st["code"], "kind": kind, "mime": mime,
                                                                                "size": len(content)}, platform_only=True)
    return {**_file_out(st, fid, name, len(content), kind), "mime": mime,
            "expires_at": (created + timedelta(days=CF.KEEP_DAYS)).astimezone(ZoneInfo(st["tz"])).isoformat(timespec="seconds")}


@router.get(FILES + "/{file_id}", tags=[T.AI], summary="AI 问答的附件：原件", response_class=Response,
            responses={**_FILE_ERRS, 200: {"description": "文件的原始字节", "content": {"application/octet-stream": {
                "schema": {"type": "string", "format": "binary"}, "example": "（二进制内容）"}}}},
            openapi_extra={**perm.platform(), "x-rate-limit": "无单独限流（走全局会话鉴权）。"})
def ai_chat_file(site: Annotated[str, Path(description="站 code 或 id")], file_id: Annotated[UUID, Path(description="附件 id")], request: Request):
    """图片直接显示，文档按下载给。每次都查登录、平台管理员、站点权限和是不是本人传的；别人的、别站的、过期的一律 404。不缓存。"""
    st = _file_gate(request, site)
    with limited() as c:
        r = c.execute(f"SELECT name, kind, mime, content FROM agent_chat_file WHERE id = %s AND station_id = %s AND user_id = %s AND {CF.ALIVE_SQL}",
                      (file_id, st["id"], request.state.user["id"])).fetchone()
    if r is None:
        raise ApiError(404, "附件不存在或已过期", "not_found")
    return Response(bytes(r[3]), media_type=r[2] if r[1] == "image" else "application/octet-stream", headers={
        "Content-Disposition": f"{'inline' if r[1] == 'image' else 'attachment'}; filename*=UTF-8''{quote(r[0], safe='')}",
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox"})


# ---------- AI 问答用量（AI_CHAT_SCOPE）：谁问得多、谁老问无关的。只有数，没有问题原文 ----------
USAGE_DAYS = {"today": 1, "7d": 7, "30d": 30}
USAGE_MAX_ROWS = 50


class ChatUsageRow(BaseModel):
    login: str = Field(description="账号登录名")
    asked: int = Field(description="提问数（点选重问也算）")
    blocked: int = Field(description="被拦数（和平台无关）")
    mixed: int = Field(description="夹带数（相关的答了，无关的没答）")
    by_category: dict[str, int] = Field(description="被拦的归类：" + " / ".join(f"{k} {v}" for k, v in AC.OUT_CATS.items()))
    cost_cny_est: float = Field(description="估算费用（元）")
    last_blocked_at: str | None = Field(description="最近一次被拦的时间（北京时间）")


class ChatUsageOut(BaseModel):
    model_config = {"json_schema_extra": {"examples": [{"range": "7d", "since": "2026-12-12T00:00:00+08:00", "users": 1, "accounts": [
        {"login": "platform-admin", "asked": 40, "blocked": 3, "mixed": 1, "by_category": {"write": 2, "code": 1, "chat": 0, "general": 0, "inject": 0},
         "cost_cny_est": 0.21, "last_blocked_at": "2026-12-18T10:00:00+08:00"}],
        "total": {"login": "", "asked": 40, "blocked": 3, "mixed": 1, "by_category": {"write": 2, "code": 1, "chat": 0, "general": 0, "inject": 0},
                  "cost_cny_est": 0.21, "last_blocked_at": "2026-12-18T10:00:00+08:00"}}]}}
    range: str = Field(description="时间范围")
    since: str = Field(description="从什么时候算起（北京时间自然日 0 点）")
    users: int = Field(description="这段时间问过的人数")
    accounts: list[ChatUsageRow] = Field(description=f"每人一行，被拦多的在前，最多 {USAGE_MAX_ROWS} 人")
    total: ChatUsageRow = Field(description="全部人合计（login 为空串）")


@router.get("/api/admin/ai/chat-usage", tags=[T.AI], response_model=ChatUsageOut, summary="AI 问答用量（按账号）",
            responses={401: {"description": "未登录或会话过期"}, 403: {"description": "不是平台管理员"}, 404: {"description": "开关 AI_CHAT_SCOPE 没开"}},
            openapi_extra={**perm.platform(), "x-rate-limit": "无单独限流（走全局会话鉴权）；单条查询最长 10 秒。"})
def ai_chat_usage(request: Request, range_: Annotated[Literal["today", "7d", "30d"], Query(alias="range", description="today 今天 / 7d 近 7 天（含今天）/ 30d 近 30 天")] = "7d"):
    """谁问了多少、被拦多少、拦的是哪几类、花了多少。不含问题原文；开关打开之前的提问没有归类，只计入提问数。"""
    from . import authz
    if not AC.scope_enabled():
        raise ApiError(404, "AI 问答用量未开启", "not_found")
    cats = ", ".join(f"count(*) FILTER (WHERE {AC.BLOCKED_SQL} AND tools->0->'args'->>'c' = '{k}')" for k in AC.OUT_CATS)
    with limited() as c:
        authz.principal(c, request).require_platform_admin("AI 问答用量只给平台管理员")
        since = _bj_day0(c.execute("SELECT now()").fetchone()[0]) - timedelta(days=USAGE_DAYS[range_] - 1)
        rows = c.execute(
            f"SELECT u.login, count(*), count(*) FILTER (WHERE {AC.BLOCKED_SQL}) AS blocked, count(*) FILTER (WHERE {AC.MIXED_SQL}), "
            f"sum(cost_cny_est), max(agent_chat.created_at) FILTER (WHERE {AC.BLOCKED_SQL}), count(*) OVER (), {cats} "
            "FROM agent_chat JOIN users u ON u.id = agent_chat.user_id WHERE agent_chat.created_at >= %s "
            "GROUP BY GROUPING SETS ((u.id, u.login), ()) ORDER BY grouping(u.id) DESC, blocked DESC, count(*) DESC, u.login LIMIT %s",
            (since, USAGE_MAX_ROWS + 1)).fetchall()

    def out(r) -> dict:
        return {"login": r[0] or "", "asked": r[1], "blocked": r[2], "mixed": r[3], "cost_cny_est": round(float(r[4] or 0), 5),
                "last_blocked_at": _iso(r[5], BJ), "by_category": dict(zip(AC.OUT_CATS, r[7:]))}
    return {"range": range_, "since": since.isoformat(timespec="seconds"), "users": rows[0][6] - 1, "total": out(rows[0]), "accounts": [out(r) for r in rows[1:]]}
