"""网关远程升级：升级任务接口（开关 GATEWAY_OTA，默认关，关时整组 404）。只给平台管理员，读也是。

GET  /api/admin/ota/rollouts                任务列表
POST /api/admin/ota/rollouts/preview        按范围算出哪些网关能升、分几批、哪些不能升和原因，不落库
POST /api/admin/ota/rollouts                建任务（草稿，不发任何指令）
GET  /api/admin/ota/rollouts/{id}           任务详情：每台网关的进度，能不能放行下一批、为什么
POST …/{id}/start | advance | pause | resume | cancel              开始（放行第一批）、放行下一批、暂停、继续、取消
POST …/{id}/targets/{gateway_id}/retry | reviewed                  重试一台、标记「数据变差已看过」
GET  /api/admin/gateways/{id}/ota           一台网关的程序版本和最近 20 次升级

这里只写库；签指令、发指令、收回执、自动暂停都在 configd（newco/otad.py）。
"""
from __future__ import annotations

import datetime as dt
import hashlib
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi import Path as PathParam
from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from . import api as A
from . import api_admin_ota as O
from . import listing
from .api_admin_configpush import HEARTBEAT_S
from .api_admin_ota import _F, NO_NUL
from .apidoc import T
from .audit import audit
from .errors import ApiError
from .ota.verify import VERSION_RE, vtuple
from .otad import BAD, LIVE, OVER, pause_at, stage_sizes

BASE = "/api/admin/ota/rollouts"
LAB_STATION = "st-lab-01"                    # 没指定第一台时，先升实验台的
SOAK_S = {1: 24 * 3600}                      # 第一批之后看满一昼夜，其余批之后两小时
SOAK_REST_S = 2 * 3600
MAX_IDS = 500
RETRYABLE = (*BAD, "inconclusive", "skipped")

router = APIRouter(route_class=O._GatedRoute)

RolloutId = Annotated[int, PathParam(ge=1, description="升级任务 id")]
GwPath = Annotated[str, PathParam(min_length=1, max_length=64, pattern=NO_NUL, description="网关编号")]
RStatus = Literal["draft", "running", "paused", "done", "cancelled"]
Ids = Annotated[list[Annotated[int, Field(ge=1, le=2**62)]], Field(max_length=MAX_IDS)]
Gw = Annotated[str, Field(min_length=1, max_length=64, pattern=NO_NUL)]
HHMM = Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]


# ---------- 模型 ----------
class RolloutScope(BaseModel):
    """几项取并集，至少给一项。"""
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"station_ids": [1, 2]}]})
    all: bool = _F("全部网关", default=False)
    agent_ids: Ids = _F("这些服务商的全部项目", default=[])
    station_ids: Ids = _F("这些项目", default=[])
    gateway_ids: list[Gw] = _F("这些网关", default=[], max_length=MAX_IDS)


_EX_PREVIEW = {"release_id": 3, "scope": {"all": True}, "first_gateway_id": "gw-lab-01", "allow_downgrade": False}


class RolloutPreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [_EX_PREVIEW]})
    release_id: int = _F("版本 id，要是 ready 的", ge=1, le=2**62)
    scope: RolloutScope = _F("升哪些网关")
    first_gateway_id: Gw | None = _F("第一批升哪一台；不给就先升实验台的", default=None)
    allow_downgrade: bool = _F("允许装比现在低的版本", default=False)


class RolloutCreateBody(RolloutPreviewBody):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{**_EX_PREVIEW, "window_start": "10:00", "window_end": "16:00", "note": ""}]})
    window_start: HHMM = _F("每天从几点开始发指令（北京时间）", default="10:00")
    window_end: HHMM = _F("到几点为止，要晚于开始", default="16:00")
    note: str = _F("备注", default="", max_length=500, pattern=NO_NUL)


_EX_PT = {"gateway_id": "gw-lab-01", "name": "实验台网关", "station_name": "实验台", "from_version": "0.4.0", "online": True, "stage": 1, "downgrade": False}
_EX_EX = {"gateway_id": "gw-x", "name": "gw-x", "station_name": "某项目", "reason_code": "same_version", "reason": "已经是 0.4.1"}


class RolloutPreviewTarget(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX_PT]})
    gateway_id: str = _F("网关编号")
    name: str = _F("网关名")
    station_name: str = _F("项目名")
    from_version: str = _F("现在的程序版本")
    online: bool = _F("现在在线；离线的也能进任务")
    stage: int = _F("在第几批")
    downgrade: bool = _F("是降级")


class RolloutExcluded(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX_EX]})
    gateway_id: str = _F("网关编号")
    name: str = _F("网关名")
    station_name: str = _F("项目名")
    reason_code: str = _F("inactive / busy / no_ota / unknown_version / same_version / no_package / below_min_from / below_floor / "
                          "buffer_format / config_needs_newer / downgrade")
    reason: str = _F("为什么不能升")


class RolloutPreviewOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"release_version": "0.4.1", "targets": [_EX_PT], "stage_sizes": [1], "excluded": [_EX_EX]}]})
    release_version: str = _F("目标版本")
    targets: list[RolloutPreviewTarget] = _F("会升的，按先后排")
    stage_sizes: list[int] = _F("每批的累计台数，如 [1, 3, 15, 30]")
    excluded: list[RolloutExcluded] = _F("范围里不能升的")


_EX_R = {"id": 5, "release_id": 3, "release_version": "0.4.1", "status": "running", "stage": 1, "stage_sizes": [1, 2], "counts": {"confirmed": 1, "pending": 1},
         "pause_reason": "", "note": "", "window_start": "10:00", "window_end": "16:00", "allow_downgrade": False, "created_by_name": "管理员",
         "created_at": "2026-12-20T10:00:00+08:00", "started_at": "2026-12-20T10:05:00+08:00", "finished_at": None}


class RolloutOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX_R]})
    id: int = _F("任务 id")
    release_id: int = _F("版本 id")
    release_version: str = _F("目标版本")
    status: RStatus = _F("draft = 还没开始；running；paused = 暂停（没发的不发，发出去的走完）；done；cancelled")
    stage: int = _F("已经放行到第几批，0 = 还没开始")
    stage_sizes: list[int] = _F("每批的累计台数")
    counts: dict[str, int] = _F("各状态的台数，没有的状态不出现")
    pause_reason: str = _F("为什么暂停")
    note: str = _F("备注")
    window_start: str = _F("每天从几点开始发指令（北京时间）")
    window_end: str = _F("到几点为止")
    allow_downgrade: bool = _F("允许降级")
    created_by_name: str | None = _F("谁建的")
    created_at: str = _F("建立时间")
    started_at: str | None = _F("开始时间")
    finished_at: str | None = _F("结束时间")


class RolloutsOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [_EX_R], "page": 1, "page_size": 20, "total": 1}]})
    items: list[RolloutOut] = _F("任务，新的在前")
    page: int = _F("页码")
    page_size: int = _F("每页条数")
    total: int = _F("总数")


# 判了没升成，可它切换过、一直没报结果：可能还在试运行，安装指令留在 broker 上等它确认，这时重发会把好版本判成失败。
# 它上线报出别的版本就不等了：已经不在跑新版本（现场重装过、换了机器），那次的结果不会再来
_WAITING = ("(t.status IN ('timeout', 'failed') AND t.switched_at IS NOT NULL AND t.report->>'result' IS NULL "
            "AND NOT coalesce(s.online AND s.sw_version <> t.to_version, false))")

_EX_T = {"gateway_id": "gw-lab-01", "name": "实验台网关", "station_name": "实验台", "stage": 1, "status": "confirmed", "phase": "idle", "from_version": "0.4.0",
         "to_version": "0.4.1", "reason": "", "needs_review": False, "retry_wait": False, "online": True, "report": {}, "sent_at": "2026-12-20T10:05:10+08:00",
         "switched_at": "2026-12-20T10:20:00+08:00", "finished_at": "2026-12-20T10:55:00+08:00"}


class RolloutTargetOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX_T]})
    gateway_id: str = _F("网关编号")
    name: str = _F("网关名")
    station_name: str = _F("项目名")
    stage: int = _F("在第几批")
    status: str = _F("pending 没轮到 / queued 等发 / sent 等回音 / waiting 网关离线 / accepted 下载安装中 / trial 试运行 / confirmed 成功 / rolled_back 已退回旧版本 / "
                     "failed / inconclusive 退回了，但旧版本也不正常 / timeout / skipped / cancelled")
    phase: str = _F("网关自报的阶段")
    from_version: str | None = _F("升级前的版本")
    to_version: str = _F("目标版本")
    reason: str = _F("原因")
    needs_review: bool = _F("升成功了，但数据质量明显变差，要人看过才能放下一批")
    retry_wait: bool = _F("切换过、还没报结果，可能还在试运行：先不能重试")
    online: bool = _F("现在在线")
    report: dict | None = _F("网关最后一份回执：下载进度、基线和试运行的成功率等")
    sent_at: str | None = _F("指令发出时间")
    switched_at: str | None = _F("切换时间")
    finished_at: str | None = _F("出结果的时间")


class RolloutDetail(RolloutOut):
    model_config = ConfigDict(json_schema_extra={"examples": [{**_EX_R, "targets": [_EX_T], "can_advance": False, "advance_blockers": ["观察期到 12-21 10:55 才满"],
                                                               "soak_until": "2026-12-21T10:55:00+08:00"}]})
    targets: list[RolloutTargetOut] = _F("每台网关，按先后排")
    can_advance: bool = _F("现在能放行下一批")
    advance_blockers: list[str] = _F("为什么还不能放行，逐条")
    soak_until: str | None = _F("这一批的观察期到什么时候；还没全出结果、或没有下一批时为空")


class RolloutConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"confirm": "0.4.1"}]})
    confirm: str = _F("二次确认：输入版本号", max_length=20)


class RolloutAdvance(RolloutConfirm):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"confirm": "0.4.1", "stage": 2}]})
    stage: int = _F("要放行第几批，必须是当前批号加一（防止连点两次放出两批）", ge=2, le=4)


class RolloutPause(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"reason": "现场在检修"}]})
    reason: str = _F("为什么暂停", min_length=1, max_length=400, pattern=NO_NUL)


class RolloutCancel(RolloutConfirm):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"confirm": "0.4.1", "reason": "换新版本"}]})
    reason: str = _F("为什么取消", min_length=1, max_length=400, pattern=NO_NUL)


class RetryBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"confirm": "gw-lab-01"}]})
    confirm: str = _F("二次确认：输入网关编号", max_length=64)


class ReviewedBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"note": "现场在换表，正常"}]})
    note: str = _F("备注，记进操作日志", default="", max_length=400, pattern=NO_NUL)


_EX_H = {"rollout_id": 5, "from_version": "0.4.0", "to_version": "0.4.1", "status": "confirmed", "reason": "", "finished_at": "2026-12-20T10:55:00+08:00"}


class GatewayOtaHistory(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX_H]})
    rollout_id: int = _F("升级任务 id")
    from_version: str | None = _F("升级前的版本")
    to_version: str = _F("目标版本")
    status: str = _F("同任务详情里每台的 status")
    reason: str = _F("原因")
    finished_at: str | None = _F("出结果的时间")


class GatewayOtaOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"sw_version": "0.4.1", "arch": "aarch64", "python": "3.13", "caps_ok": True, "online": True,
                                                               "ota": {"slot": "b", "prev": "0.4.0", "floor": "0.4.0"}, "history": [_EX_H]}]})
    sw_version: str | None = _F("程序版本；没报过为空")
    arch: str | None = _F("架构")
    python: str | None = _F("Python 小版本")
    caps_ok: bool = _F("网关开启了远程升级")
    online: bool = _F("现在在线")
    ota: dict = _F("网关自报：slot 在用哪个槽位、prev 另一个槽位里的版本、floor 最低允许版本；没报过为空对象")
    history: list[GatewayOtaHistory] = _F("最近 20 次升级，新的在前；不含还没轮到的")


# ---------- 挑网关 ----------
def why_not(g: dict, rel: dict, allow_downgrade: bool) -> tuple[str, str] | None:
    """这台为什么不能升到这个版本；None = 能升。网关自己接指令前还会再查一遍，这里查是为了不白发。"""
    new, cur, floor = rel["version"], g["sw_version"] or "", (g["ota"] or {}).get("floor")
    if g["status"] != "active":
        return "inactive", "网关不是启用状态"
    if g["busy"]:
        return "busy", "有一次升级还没走完"
    if not (isinstance(g["caps"], dict) and g["caps"].get("ota.v1")):
        return "no_ota", "网关没有开启远程升级，或程序太旧，要先到现场手工升一次"
    if not (VERSION_RE.fullmatch(cur) and g["sw_arch"] and g["sw_python"]):
        return "unknown_version", "网关没报过程序版本或架构"
    if cur == new:
        return "same_version", f"已经是 {new}"
    if (g["sw_arch"], g["sw_python"]) not in rel["packages"]:
        return "no_package", f"这个版本没有 {g['sw_arch']} + Python {g['sw_python']} 的包"
    if vtuple(cur) < vtuple(rel["min_from"]):
        return "below_min_from", f"现在是 {cur}，要先升到 {rel['min_from']} 以上"
    if floor and vtuple(new) < vtuple(floor):
        return "below_floor", f"网关最低只能装 {floor}"
    if (g["buffer_writes"] or 1) not in rel["buffer_reads"]:        # 现在的版本平台上没有记录：只可能是手工装的首个版本，格式 1
        return "buffer_format", "读不了网关现在的缓存数据"
    if rel["buffer_writes"] not in (g["buffer_reads"] or [1]):
        return "buffer_format", f"{cur} 读不了它写的缓存，升上去就退不回来；先升到一个读得了的版本"
    need = g["config_min"] or ""
    if VERSION_RE.fullmatch(need) and vtuple(new) < vtuple(need):
        return "config_needs_newer", f"网关现在的配置要求程序不低于 {need}"
    if vtuple(new) < vtuple(cur) and not allow_downgrade:
        return "downgrade", f"现在是 {cur}，比目标版本高；要退回去得勾选允许降级"
    return None


_GW_SQL = """
SELECT g.id, coalesce(nullif(g.name, ''), g.id) AS name, st.name AS station_name, st.code AS station_code, g.status, g.caps, s.sw_version, s.sw_arch, s.sw_python, s.ota,
       coalesce(s.online, false) AS online,
       EXISTS (SELECT 1 FROM gateway_rollout_target t WHERE t.gateway_id = g.id AND t.status = ANY(%(live)s)) AS busy,
       (SELECT r.buffer_writes FROM gateway_release r WHERE r.version = s.sw_version) AS buffer_writes,
       (SELECT r.buffer_reads FROM gateway_release r WHERE r.version = s.sw_version) AS buffer_reads,
       CASE WHEN g.config_source = 'db' THEN (SELECT gc.content->>'min_gateway_version' FROM gateway_config gc WHERE gc.gateway_id = g.id AND gc.seq = s.running_seq) END AS config_min
FROM gateway g JOIN station st ON st.id = g.station_id LEFT JOIN gateway_config_state s ON s.gateway_id = g.id """


def _gateways(c, where: str, args: dict) -> list[dict]:
    from psycopg.rows import dict_row
    with c.cursor(row_factory=dict_row) as cur:
        return cur.execute(_GW_SQL + f"WHERE {where} ORDER BY g.id", {**args, "live": list(LIVE)}).fetchall()


def _release(c, rid: int) -> dict:
    r = c.execute("SELECT version, status, min_from, buffer_reads, buffer_writes FROM gateway_release WHERE id = %s FOR SHARE", (rid,)).fetchone()
    if not r:
        raise ApiError(404, "版本不存在", "not_found")
    if r[1] != "ready":
        raise ApiError(409, f"版本 {r[0]} " + ("已经下架" if r[1] == "yanked" else "还有包没传完"), "release_not_ready")
    return {"version": r[0], "min_from": r[2], "buffer_reads": r[3], "buffer_writes": r[4], "packages": set(
        c.execute("SELECT arch, python FROM gateway_release_artifact WHERE release_id = %s", (rid,)).fetchall())}


def _plan(c, b: RolloutPreviewBody) -> dict:
    """范围 → 能升的（排好先后、分好批）和不能升的。同样的输入排出来一样，预览和建任务对得上。"""
    rel, sc = _release(c, b.release_id), b.scope
    if not (sc.all or sc.agent_ids or sc.station_ids or sc.gateway_ids):
        raise ApiError(422, "没有选任何网关", "scope_empty")
    rows = _gateways(c, "(%(all)s OR st.agent_id = ANY(%(ag)s::bigint[]) OR st.id = ANY(%(st)s::bigint[]) OR g.id = ANY(%(gw)s::text[]))",
                     {"all": sc.all, "ag": sc.agent_ids, "st": sc.station_ids, "gw": sc.gateway_ids})
    if lost := set(sc.gateway_ids) - {g["id"] for g in rows}:
        raise ApiError(404, f"没有这些网关：{'、'.join(sorted(lost)[:10])}", "not_found")
    good, out = [], []
    for g in rows:
        if why := why_not(g, rel, b.allow_downgrade):
            out.append({"gateway_id": g["id"], "name": g["name"], "station_name": g["station_name"], "reason_code": why[0], "reason": why[1]})
        else:
            good.append(g)
    first = b.first_gateway_id
    if first and first not in {g["id"] for g in good}:
        why = next((x["reason"] for x in out if x["gateway_id"] == first), "不在选的范围里")
        raise ApiError(422, f"指定先升的 {first} 不行：{why}", "first_gateway_invalid")
    # 其余的按哈希排：固定、可复查，又不会每个版本都是同一批网关打头
    good.sort(key=lambda g: (g["id"] != first if first else g["station_code"] != LAB_STATION, hashlib.sha256(f"{b.release_id}:{g['id']}".encode()).digest()))
    sizes = stage_sizes(len(good))
    targets = [{"gateway_id": g["id"], "name": g["name"], "station_name": g["station_name"], "from_version": g["sw_version"], "online": g["online"],
                "stage": next(k for k, n in enumerate(sizes, 1) if i < n), "downgrade": vtuple(rel["version"]) < vtuple(g["sw_version"])}
               for i, g in enumerate(good)]
    return {"release_version": rel["version"], "targets": targets, "stage_sizes": sizes, "excluded": out}


# ---------- 查询 ----------
_SQL = """
SELECT o.id, o.release_id, r.version, o.status, o.stage, o.stage_sizes, o.pause_reason, o.note, to_char(o.window_start, 'HH24:MI'), to_char(o.window_end, 'HH24:MI'),
       o.allow_downgrade, u.display_name, o.created_at, o.started_at, o.finished_at,
       (SELECT coalesce(json_object_agg(x.status, x.n), '{}') FROM (SELECT t.status, count(*) AS n FROM gateway_rollout_target t WHERE t.rollout_id = o.id GROUP BY 1) x),
       o.stage_done_at, r.status
FROM gateway_rollout o JOIN gateway_release r ON r.id = o.release_id LEFT JOIN users u ON u.id = o.created_by """
_COLS = ("id", "release_id", "release_version", "status", "stage", "stage_sizes", "pause_reason", "note", "window_start", "window_end", "allow_downgrade",
         "created_by_name", "created_at", "started_at", "finished_at", "counts")


def _iso(t) -> str | None:
    return t.isoformat() if t else None


def _row(r) -> dict:
    d = dict(zip(_COLS, r))
    return {**d, **{k: _iso(d[k]) for k in ("created_at", "started_at", "finished_at")}}


def blockers(status: str, stage: int, sizes: list[int], done_at, targets: list[dict], now, release: str = "ready") -> tuple[list[str], dt.datetime | None]:
    """为什么还不能放行下一批（空 = 能放），和观察期到什么时候。"""
    out: list[str] = []
    if status != "running":
        out.append({"draft": "任务还没开始", "paused": "任务暂停着，先点继续"}.get(status, "任务已经结束"))
    if not stage or stage >= len(sizes):
        return out + (["没有下一批了"] if stage else []), None
    if release != "ready":
        out.append("版本已经下架")
    mine = [t for t in targets if t["stage"] == stage]
    if n := sum(t["status"] not in OVER for t in mine):
        out.append(f"这一批还有 {n} 台没出结果")
    if (n := sum(t["status"] in BAD for t in mine)) >= pause_at(len(mine)):
        out.append(f"这一批有 {n} 台没升成，先重试或处理")
    if n := sum(t["needs_review"] for t in targets):
        out.append(f"有 {n} 台升完数据变差，要先看过")
    until = done_at + dt.timedelta(seconds=SOAK_S.get(stage, SOAK_REST_S)) if done_at else None
    if until and now < until:
        out.append(f"观察期到 {until.astimezone(listing.BJ):%m-%d %H:%M} 才满")
    if not until and not out:
        out.append("刚出结果，稍等几秒再看")                     # 观察期从 configd 记下「这一批全出结果了」算起
    return out, until


def _targets(c, rid: int) -> list[dict]:
    from psycopg.rows import dict_row
    with c.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            "SELECT t.gateway_id, coalesce(nullif(g.name, ''), g.id) AS name, st.name AS station_name, t.stage, t.status, t.phase, t.from_version, t.to_version, "
            f"t.reason, t.needs_review, {_WAITING} AS retry_wait, coalesce(s.online, false) AS online, t.report, t.sent_at, t.switched_at, t.finished_at "
            "FROM gateway_rollout_target t JOIN gateway g ON g.id = t.gateway_id JOIN station st ON st.id = g.station_id "
            "LEFT JOIN gateway_config_state s ON s.gateway_id = g.id WHERE t.rollout_id = %s ORDER BY t.stage, t.ord", (rid,)).fetchall()
    return [{**r, **{k: _iso(r[k]) for k in ("sent_at", "switched_at", "finished_at")}} for r in rows]


def _detail(c, rid: int) -> dict:
    r = c.execute(_SQL + "WHERE o.id = %s", (rid,)).fetchone()
    if not r:
        raise ApiError(404, "升级任务不存在", "not_found")
    d, targets = _row(r), _targets(c, rid)
    why, until = blockers(d["status"], d["stage"], d["stage_sizes"], r[-2], targets, dt.datetime.now(dt.timezone.utc), r[-1])
    return {**d, "targets": targets, "can_advance": not why, "advance_blockers": why, "soak_until": _iso(until)}


# ---------- 接口 ----------
_PLAN_ERRS = ((409, "版本没传完或已下架（release_not_ready）"), (422, "没选任何网关（scope_empty），或指定先升的那台不能升（first_gateway_invalid）"))


@router.get(BASE, tags=[T.DEVICES], response_model=RolloutsOut, summary="网关升级任务列表", responses=O._errs(), openapi_extra=O._doc())
def ota_rollouts(request: Request, params: listing.PageParams = Depends(listing.page_params)):
    """全部升级任务，新的在前。"""
    with A.pool.connection() as c:
        total = c.execute("SELECT count(*) FROM gateway_rollout").fetchone()[0]
        rows = c.execute(_SQL + "ORDER BY o.id DESC LIMIT %s OFFSET %s", (params.page_size, params.offset)).fetchall()
        return {"items": [_row(r) for r in rows], "page": params.page, "page_size": params.page_size, "total": total}


@router.post(BASE + "/preview", tags=[T.DEVICES], response_model=RolloutPreviewOut, summary="预览网关升级任务", responses=O._errs(*_PLAN_ERRS), openapi_extra=O._doc(True))
def ota_rollout_preview(body: RolloutPreviewBody, request: Request):
    """按范围算出哪些网关能升、先后和分批，哪些不能升和原因。不落库，不发指令。"""
    with A.pool.connection() as c, c.transaction():
        return _plan(c, body)


@router.post(BASE, status_code=201, tags=[T.DEVICES], response_model=RolloutDetail, summary="新建网关升级任务",
             responses=O._errs((409, "版本没传完或已下架（release_not_ready）；已有在跑或暂停的任务（rollout_active）"),
                               (422, "没选任何网关、选的都不能升（scope_empty）；指定先升的那台不能升（first_gateway_invalid）；时段不对")), openapi_extra=O._doc(True))
def ota_rollout_create(body: RolloutCreateBody, request: Request):
    """按和预览一样的规则建一个草稿任务，开始以前不发任何指令。审计 `ota.rollout_create`。"""
    if body.window_start >= body.window_end:
        raise ApiError(422, "时段的结束要晚于开始", "validation_failed")
    with A.pool.connection() as c, c.transaction():
        if r := c.execute("SELECT id FROM gateway_rollout WHERE status IN ('running', 'paused')").fetchone():
            raise ApiError(409, f"升级任务 {r[0]} 还没结束，先等它走完或取消", "rollout_active")
        p = _plan(c, body)
        if not p["targets"]:
            raise ApiError(422, "选的网关没有一台能升到这个版本，原因见预览", "scope_empty")
        rid = c.execute(
            "INSERT INTO gateway_rollout (release_id, stage_sizes, scope, allow_downgrade, window_start, window_end, note, created_by) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (body.release_id, p["stage_sizes"], Jsonb(_scope_kept(body.scope)), body.allow_downgrade, body.window_start, body.window_end, body.note,
             request.state.user["id"])).fetchone()[0]
        with c.cursor() as cur:
            cur.executemany("INSERT INTO gateway_rollout_target (rollout_id, gateway_id, stage, ord, from_version, to_version) VALUES (%s, %s, %s, %s, %s, %s)",
                            [(rid, t["gateway_id"], t["stage"], i, t["from_version"], p["release_version"]) for i, t in enumerate(p["targets"], 1)])
        audit(c, request, "ota.rollout_create", "gateway_rollout", rid,
              {"version": p["release_version"], "scope": _scope_kept(body.scope), "count": len(p["targets"]), "stages": p["stage_sizes"],
               "first": p["targets"][0]["gateway_id"], "downgrade": any(t["downgrade"] for t in p["targets"])}, platform_only=True)
        return _detail(c, rid)


def _scope_kept(s: RolloutScope) -> dict:
    """留个底：选的什么。网关太多就只记台数（库里限 8 KB），具体哪些看任务里的网关。"""
    d = s.model_dump(exclude_defaults=True)
    return {k: v if v is True or len(v) <= 50 else {"count": len(v)} for k, v in d.items()}


@router.get(BASE + "/{rollout_id}", tags=[T.DEVICES], response_model=RolloutDetail, summary="网关升级任务详情", responses=O._errs(), openapi_extra=O._doc())
def ota_rollout(rollout_id: RolloutId, request: Request):
    """任务、每台网关的进度，以及现在能不能放行下一批。"""
    with A.pool.connection() as c:
        return _detail(c, rollout_id)


# ---------- 推进 ----------
_ACT_ERRS = ((400, "confirm 不对（confirm_required）"), (409, "任务状态对不上（state_changed）"))


def _confirm(got: str, want: str, what: str) -> None:
    if got != want:
        raise ApiError(400, f"请输入{what}确认", "confirm_required")


def _locked(c, rid: int) -> dict:
    """锁住任务行。不用 FOR UPDATE：configd 改任务里的一行时会因为外键对任务行加 KEY SHARE，次序和这里相反，会死锁；NO KEY UPDATE 和它不冲突。"""
    r = c.execute("SELECT o.status, o.stage, o.stage_sizes, o.release_id, o.allow_downgrade, r.version FROM gateway_rollout o JOIN gateway_release r ON r.id = o.release_id "
                  "WHERE o.id = %s FOR NO KEY UPDATE OF o", (rid,)).fetchone()
    if not r:
        raise ApiError(404, "升级任务不存在", "not_found")
    return dict(zip(("status", "stage", "sizes", "release_id", "allow_downgrade", "version"), r))


def _must(o: dict, *status: str) -> None:
    if o["status"] not in status:
        now = {"draft": "还没开始", "running": "正在进行", "paused": "暂停着", "done": "已经做完", "cancelled": "已经取消"}[o["status"]]
        raise ApiError(409, f"任务{now}，刷新后再看", "state_changed")


def _alive(c) -> None:
    r = c.execute("SELECT beat_at > now() - make_interval(secs => %s) FROM configd_heartbeat WHERE id = 1", (HEARTBEAT_S,)).fetchone()
    if not (r and r[0]):
        raise ApiError(503, "下发服务 configd 没在运行，指令不会发出", "configd_unavailable")


def _queue(c, rid: int, o: dict, stage: int) -> list[str]:
    """放行一批：逐台再查一遍（建任务到现在可能过了好几天），能升的排队，不能升的记 skipped。返回排上队的。"""
    rel = _release(c, o["release_id"])
    ids = [r[0] for r in c.execute("SELECT gateway_id FROM gateway_rollout_target WHERE rollout_id = %s AND stage = %s AND status = 'pending' ORDER BY ord",
                                   (rid, stage)).fetchall()]
    why = {g["id"]: why_not(g, rel, o["allow_downgrade"]) for g in _gateways(c, "g.id = ANY(%(gw)s::text[])", {"gw": ids})}
    if stage == 1 and (w := next(filter(None, why.values()), None)):
        raise ApiError(409, [f"第一台 {ids[0]} 现在不能升：{w[1]}。重新建一个任务"], "not_ready")
    for gw in ids:
        st, reason = ("skipped", f"放行时不能升：{why[gw][1]}"[:500]) if why[gw] else ("queued", "")
        c.execute("UPDATE gateway_rollout_target SET status = %s, reason = %s, finished_at = CASE WHEN %s = 'skipped' THEN now() END, updated_at = now() "
                  "WHERE rollout_id = %s AND gateway_id = %s", (st, reason, st, rid, gw))
    return [gw for gw in ids if not why[gw]]


@router.post(BASE + "/{rollout_id}/start", tags=[T.DEVICES], response_model=RolloutDetail, summary="开始网关升级",
             responses=O._errs((400, "confirm 不对（confirm_required）"),
                               (409, "不是草稿（state_changed）；已有在跑或暂停的任务（rollout_active）；版本下架了（release_not_ready）；第一台现在不能升（not_ready）"),
                               (503, "configd 没在运行（configd_unavailable）")), openapi_extra=O._doc(True))
def ota_rollout_start(rollout_id: RolloutId, body: RolloutConfirm, request: Request):
    """放行第一批（一台）。指令由 configd 在任务的时段里发。审计 `ota.rollout_start`。"""
    try:
        with A.pool.connection() as c, c.transaction():
            o = _locked(c, rollout_id)
            _confirm(body.confirm, o["version"], "版本号")
            _must(o, "draft")
            _alive(c)
            c.execute("UPDATE gateway_rollout SET status = 'running', stage = 1, started_at = now(), stage_started_at = now(), updated_at = now() WHERE id = %s", (rollout_id,))
            gws = _queue(c, rollout_id, o, 1)
            audit(c, request, "ota.rollout_start", "gateway_rollout", rollout_id, {"version": o["version"], "first": gws[0]}, platform_only=True)
            return _detail(c, rollout_id)
    except pg_errors.UniqueViolation:
        raise ApiError(409, "已有在跑或暂停的升级任务，先等它走完或取消", "rollout_active") from None


@router.post(BASE + "/{rollout_id}/advance", tags=[T.DEVICES], response_model=RolloutDetail, summary="放行下一批网关升级",
             responses=O._errs((400, "confirm 不对（confirm_required）"),
                               (409, "批号对不上（state_changed）；还不能放行，detail 是原因清单（not_ready）；版本下架了（release_not_ready）"),
                               (503, "configd 没在运行（configd_unavailable）")), openapi_extra=O._doc(True))
def ota_rollout_advance(rollout_id: RolloutId, body: RolloutAdvance, request: Request):
    """这一批全出结果、失败不到门槛、没有要看的、观察期满了才放。现在已经不能升的记 skipped。审计 `ota.rollout_advance`。"""
    try:
        with A.pool.connection() as c, c.transaction():
            o = _locked(c, rollout_id)
            _confirm(body.confirm, o["version"], "版本号")
            if body.stage != o["stage"] + 1:
                raise ApiError(409, f"现在是第 {o['stage']} 批，刷新后再看", "state_changed")
            if why := _detail(c, rollout_id)["advance_blockers"]:
                raise ApiError(409, why, "not_ready")
            _alive(c)
            c.execute("UPDATE gateway_rollout SET stage = %s, stage_started_at = now(), stage_done_at = NULL, updated_at = now() WHERE id = %s", (body.stage, rollout_id))
            gws = _queue(c, rollout_id, o, body.stage)
            audit(c, request, "ota.rollout_advance", "gateway_rollout", rollout_id, {"version": o["version"], "stage": body.stage, "count": len(gws)}, platform_only=True)
            return _detail(c, rollout_id)
    except pg_errors.UniqueViolation:
        raise ApiError(409, "有网关刚进了另一次升级，刷新后再看", "state_changed") from None


@router.post(BASE + "/{rollout_id}/pause", tags=[T.DEVICES], response_model=RolloutDetail, summary="暂停网关升级",
             responses=O._errs((409, "没在跑（state_changed）")), openapi_extra=O._doc(True))
def ota_rollout_pause(rollout_id: RolloutId, body: RolloutPause, request: Request):
    """没发的不再发，已经发出去的让它们走完。审计 `ota.rollout_pause`。"""
    with A.pool.connection() as c, c.transaction():
        o = _locked(c, rollout_id)
        _must(o, "running")
        c.execute("UPDATE gateway_rollout SET status = 'paused', pause_reason = %s, updated_at = now() WHERE id = %s", (f"管理员暂停：{body.reason}", rollout_id))
        audit(c, request, "ota.rollout_pause", "gateway_rollout", rollout_id, {"version": o["version"], "reason": body.reason}, platform_only=True)
        return _detail(c, rollout_id)


@router.post(BASE + "/{rollout_id}/resume", tags=[T.DEVICES], response_model=RolloutDetail, summary="继续网关升级",
             responses=O._errs((400, "confirm 不对（confirm_required）"), (409, "没暂停着（state_changed）；版本下架了（release_not_ready）"),
                               (503, "configd 没在运行（configd_unavailable）")), openapi_extra=O._doc(True))
def ota_rollout_resume(rollout_id: RolloutId, body: RolloutConfirm, request: Request):
    """接着发。到现在为止的失败（包括暂停期间新出的）算管理员看过了，不会因为它们再自动暂停。审计 `ota.rollout_resume`。"""
    with A.pool.connection() as c, c.transaction():
        o = _locked(c, rollout_id)
        _confirm(body.confirm, o["version"], "版本号")
        _must(o, "paused")
        _release(c, o["release_id"])
        _alive(c)
        was, failed = c.execute("SELECT pause_reason, (SELECT count(*) FROM gateway_rollout_target t WHERE t.rollout_id = o.id AND t.status = ANY(%s)) "
                                "FROM gateway_rollout o WHERE o.id = %s", (list(BAD), rollout_id)).fetchone()
        c.execute("UPDATE gateway_rollout SET status = 'running', pause_reason = '', resumed_at = now(), updated_at = now() WHERE id = %s", (rollout_id,))
        audit(c, request, "ota.rollout_resume", "gateway_rollout", rollout_id, {"version": o["version"], "was": was, "failed": failed}, platform_only=True)
        return _detail(c, rollout_id)


@router.post(BASE + "/{rollout_id}/cancel", tags=[T.DEVICES], response_model=RolloutDetail, summary="取消网关升级", responses=O._errs(*_ACT_ERRS), openapi_extra=O._doc(True))
def ota_rollout_cancel(rollout_id: RolloutId, body: RolloutCancel, request: Request):
    """不能恢复。没发的不发，正在下载安装的由 configd 叫停，试运行中的让它自己走完。已经升好的不退回。审计 `ota.rollout_cancel`。"""
    with A.pool.connection() as c, c.transaction():
        o = _locked(c, rollout_id)
        _confirm(body.confirm, o["version"], "版本号")
        _must(o, "draft", "running", "paused")
        c.execute("UPDATE gateway_rollout SET status = 'cancelled', finished_at = now(), updated_at = now() WHERE id = %s", (rollout_id,))
        audit(c, request, "ota.rollout_cancel", "gateway_rollout", rollout_id, {"version": o["version"], "reason": body.reason}, platform_only=True)
        return _detail(c, rollout_id)


def _target(c, rid: int, gw: str) -> tuple:
    """锁住任务里的这一台：(id, 批号, 状态, 要不要看, 网关所在项目, 是不是还要等它报结果)。"""
    r = c.execute(f"SELECT t.id, t.stage, t.status, t.needs_review, g.station_id, {_WAITING} FROM gateway_rollout_target t JOIN gateway g ON g.id = t.gateway_id "
                  "LEFT JOIN gateway_config_state s ON s.gateway_id = g.id WHERE t.rollout_id = %s AND t.gateway_id = %s FOR UPDATE OF t", (rid, gw)).fetchone()
    if not r:
        raise ApiError(404, "任务里没有这台网关", "not_found")
    return r


def _target_out(c, rid: int, gw: str) -> dict:
    return next(t for t in _targets(c, rid) if t["gateway_id"] == gw)


@router.post(BASE + "/{rollout_id}/targets/{gateway_id}/retry", tags=[T.DEVICES], response_model=RolloutTargetOut, summary="重试一台网关的升级",
             responses=O._errs((400, "confirm 不对（confirm_required）"),
                               (409, "任务结束了、这台不在可重试的状态或现在不能升（state_changed）；有另一次升级没走完（ota_in_progress）；版本下架了（release_not_ready）"),
                               (503, "configd 没在运行（configd_unavailable）")), openapi_extra=O._doc(True))
def ota_target_retry(rollout_id: RolloutId, gateway_id: GwPath, body: RetryBody, request: Request):
    """失败、退回、超时、跳过的可以重试：重新排队，由 configd 签一条新指令顶掉旧的。任务暂停着也能点，继续以后才发。审计 `ota.target_retry`。"""
    try:
        with A.pool.connection() as c, c.transaction():
            o = _locked(c, rollout_id)
            _must(o, "running", "paused")
            tid, stage, status, _, sid, wait = _target(c, rollout_id, gateway_id)
            _confirm(body.confirm, gateway_id, "网关编号")
            if status not in RETRYABLE or stage > o["stage"]:
                raise ApiError(409, "这台现在不能重试，刷新后再看", "state_changed")
            if wait:
                raise ApiError(409, "它切换过，可能还在试运行，等它上线报出结果再重试", "state_changed")
            rel = _release(c, o["release_id"])
            _alive(c)
            if why := why_not(_gateways(c, "g.id = %(gw)s", {"gw": gateway_id})[0], rel, o["allow_downgrade"]):
                raise ApiError(409, f"这台现在不能升：{why[1]}", "ota_in_progress" if why[0] == "busy" else "state_changed")
            c.execute("UPDATE gateway_rollout_target SET status = 'queued', reason = '', needs_review = false, finished_at = NULL, cmd_seq = NULL, "
                      "token_hash = NULL, updated_at = now() WHERE id = %s", (tid,))
            audit(c, request, "ota.target_retry", "gateway", gateway_id, {"rollout": rollout_id, "version": o["version"], "was": status}, station_id=sid)
            return _target_out(c, rollout_id, gateway_id)
    except pg_errors.UniqueViolation:
        raise ApiError(409, "这台网关有另一次升级没走完", "ota_in_progress") from None


@router.post(BASE + "/{rollout_id}/targets/{gateway_id}/reviewed", tags=[T.DEVICES], response_model=RolloutTargetOut, summary="标记升级后的数据已看过",
             responses=O._errs((409, "这台没有要看的（state_changed）")), openapi_extra=O._doc(True))
def ota_target_reviewed(rollout_id: RolloutId, gateway_id: GwPath, body: ReviewedBody, request: Request):
    """升级成功但数据质量明显变差的，看过才能放下一批。审计 `ota.target_reviewed`。"""
    with A.pool.connection() as c, c.transaction():
        o = _locked(c, rollout_id)
        tid, _, _, review, sid, _ = _target(c, rollout_id, gateway_id)
        if not review:
            raise ApiError(409, "这台没有要看的，或别人已经看过", "state_changed")
        c.execute("UPDATE gateway_rollout_target SET needs_review = false, reviewed_by = %s, reviewed_at = now(), updated_at = now() WHERE id = %s",
                  (request.state.user["id"], tid))
        audit(c, request, "ota.target_reviewed", "gateway", gateway_id, {"rollout": rollout_id, "version": o["version"], "note": body.note}, station_id=sid)
        return _target_out(c, rollout_id, gateway_id)


@router.get("/api/admin/gateways/{gateway_id}/ota", tags=[T.DEVICES], response_model=GatewayOtaOut, summary="一台网关的升级情况", responses=O._errs(), openapi_extra=O._doc())
def gateway_ota(gateway_id: GwPath, request: Request):
    """程序版本、架构、两个槽位的情况，和最近 20 次升级。"""
    with A.pool.connection() as c:
        r = c.execute("SELECT s.sw_version, s.sw_arch, s.sw_python, g.caps, coalesce(s.online, false), s.ota FROM gateway g "
                      "LEFT JOIN gateway_config_state s ON s.gateway_id = g.id WHERE g.id = %s", (gateway_id,)).fetchone()
        if not r:
            raise ApiError(404, "网关不存在", "not_found")
        rows = c.execute("SELECT rollout_id, from_version, to_version, status, reason, finished_at FROM gateway_rollout_target "
                         "WHERE gateway_id = %s AND status <> 'pending' ORDER BY id DESC LIMIT 20", (gateway_id,)).fetchall()
    return {"sw_version": r[0], "arch": r[1], "python": r[2], "caps_ok": bool(isinstance(r[3], dict) and r[3].get("ota.v1")), "online": r[4], "ota": r[5] or {},
            "history": [dict(zip(("rollout_id", "from_version", "to_version", "status", "reason", "finished_at"), (*x[:5], _iso(x[5])))) for x in rows]}
