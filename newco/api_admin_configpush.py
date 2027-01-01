"""配置下发接口（设备与告警管理计划 §4.2、§4.3、§4.5，二期第 11 段）。api 只写库，不持有 MQTT 凭据和签名私钥：

GET  /api/admin/gateways/{id}/config-push       下发状态：运行版本 / 在线 / 配置不一致 / configd 心跳 / 最近 20 个任务
POST /api/admin/gateways/{id}/config-push       下发最新提交的版本（confirm = 网关编号）：改 desired_config_id + 插 queued 任务，同一事务顶掉进行中的旧任务
POST /api/admin/gateways/{id}/config-rollback   回滚到曾经生效过的版本：复制内容生成新序号再下发（confirm = 网关编号）

权限：P.require_admin_scope("gateways", write)。平台管理员全部；服务商管理员限本服务商项目，且该网关必须已由平台成功下发过一次
（首次下发由平台做，§8）。开关 CONFIG_PUSH（缺省 0）关时整组 404。审计 config_push.create / config_push.rollback。
项目阶段（P1-07，newco/stage.py）：PROJECT_STAGE_ENFORCE=1 时跟进阶段的项目上下发 / 回滚 → 409 project_lead。
"""
from __future__ import annotations

import os
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from . import api as A
from . import authz, cfgcheck, registry, stage
from .api_admin_devcfg import _guard, _visible
from .apidoc import T, perm
from .audit import audit
from .errors import ApiError

FEATURE = "gateways"
router = APIRouter()
RATE = "无单独限流（走全局会话鉴权）。"
ACTIVE = ("queued", "sent", "waiting", "received")
HEARTBEAT_S = 120


def enabled() -> bool:
    return os.environ.get("CONFIG_PUSH", "0") == "1"


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


def _doc(write: bool = False) -> dict:
    return {**perm.admin(FEATURE, write), "x-rate-limit": RATE}


def _errs(*extra: tuple[int, str]) -> dict:
    out = {401: {"description": "未登录或会话过期"}, 403: {"description": "没有「网关」写能力、项目不在管辖范围，或服务商对未经平台首次下发的网关下发"},
           404: {"description": "功能未开启（CONFIG_PUSH）或网关不存在"}}
    out.update({c: {"description": d} for c, d in extra})
    return out


def _iso(t):
    return t.isoformat() if t is not None else None


# ---------- 模型 ----------
_EX_PUSH = {"id": 7, "seq": 4, "kind": "push", "status": "sent", "initiator_role": "platform", "attempts": 1, "reason": "",
            "created_at": "2026-11-16T10:00:00+08:00", "sent_at": "2026-11-16T10:00:03+08:00", "received_at": None,
            "ack_applied_at": None, "finished_at": None}


class PushOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX_PUSH]})
    id: int = _F("任务 id")
    seq: int = _F("配置序号（网关据此防重放）")
    kind: Literal["push", "rollback"] = _F("下发 / 回滚")
    status: Literal["queued", "sent", "waiting", "received", "applied", "failed", "timeout", "superseded"] = _F("任务状态")
    initiator_role: Literal["platform", "agent"] = _F("发起方")
    attempts: int = _F("已发布次数")
    reason: str = _F("失败 / 超时原因")
    created_at: str = _F("创建时间")
    sent_at: str | None = _F("首次发布时间")
    received_at: str | None = _F("网关回执 received 时间")
    ack_applied_at: str | None = _F("网关回执 applied 时间（还要等新版本数据才算 applied）")
    finished_at: str | None = _F("进入终态时间")


class PushState(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "gateway_id": "gw-7k3m9q", "caps_ok": True, "configd_alive": True, "desired_config_id": 12,
        "desired_seq": 4, "online": True, "running_seq": 3, "running_cfg_version": "a1b2c3d4e5f6", "drift": False,
        "seen_at": "2026-11-16T09:59:00+08:00", "pushes": [_EX_PUSH]}]})
    gateway_id: str = _F("网关编号")
    caps_ok: bool = _F("网关程序支持 config.v1（否则页面显示「网关程序版本过低」）")
    configd_alive: bool = _F("下发服务心跳在 2 分钟内且下发开关开着")
    desired_config_id: int | None = _F("期望版本 id")
    desired_seq: int | None = _F("期望版本序号")
    online: bool | None = _F("网关在线（status 保留消息）；未知 = null")
    running_seq: int | None = _F("网关当前运行的序号（网关上报，第 12 段起）")
    running_cfg_version: str | None = _F("网关当前运行的 cfg_version")
    drift: bool = _F("配置不一致：期望 ≠ 运行且无进行中任务（每分钟对账，不自动重推）")
    seen_at: str | None = _F("最近一次收到 status 的时间")
    pushes: list[PushOut] = _F("最近 20 个下发任务，新在前")


class PushBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"seq": 4, "confirm": "gw-7k3m9q"}]})
    seq: int | None = _F("要下发的版本序号；必须是最新提交的版本，缺省 = 最新", default=None, ge=1)
    confirm: str = _F("二次确认：输入网关编号", max_length=64)


class RollbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"to_seq": 2, "confirm": "gw-7k3m9q"}]})
    to_seq: int = _F("回滚到的版本序号（必须曾经生效过）", ge=1)
    confirm: str = _F("二次确认：输入网关编号", max_length=64)


PUSH_COLS = ("id, seq, kind, status, initiator_role, attempts, reason, created_at, sent_at, received_at, ack_applied_at, finished_at")


def _push_row(r) -> dict:
    return {"id": r[0], "seq": r[1], "kind": r[2], "status": r[3], "initiator_role": r[4], "attempts": r[5], "reason": r[6],
            "created_at": r[7].isoformat(), "sent_at": _iso(r[8]), "received_at": _iso(r[9]), "ack_applied_at": _iso(r[10]),
            "finished_at": _iso(r[11])}


# ---------- 公共 ----------
def _scope(c, request, write: bool) -> authz.AdminScope:
    if not enabled():
        raise ApiError(404, "配置下发未开启", "not_found")
    sc = authz.principal(c, request).require_admin_scope(FEATURE, write)
    if sc.kind not in ("platform", "agent"):
        raise ApiError(403, "配置下发只给平台和服务商管理员", "forbidden")
    return sc


def _gateway(c, sc, gid: str, lock: bool = False) -> tuple:
    r = c.execute("SELECT id, station_id, config_source, status, caps, desired_config_id FROM gateway WHERE id = %s"
                  + (" FOR UPDATE" if lock else ""), (gid,)).fetchone()
    if not r or not _visible(c, sc, r[1]):
        raise ApiError(404, "网关不存在", "not_found")
    return r


def cancel_agent_pushes(c, station_id: int) -> int:
    """项目换服务商：原服务商发起、网关还没回执的下发作废，返回几个。在换服务商的事务里、改完 station 之后调用。
    和 configd 一样先锁网关再动任务，所以不会有「这边作废、那边正好发出去」。可能已经发到 broker 的保留消息登记清掉（configd 清），
    不然离线的网关上线后还会收到。网关已回执 received 的不动：配置已经在网关上执行，让它走完、状态照实记。平台发起的不动。
    网关收到后要先试跑（最长 5 分钟）才回执，这段时间作废拦不住它：它照样会换上，页面显示「配置不一致」，由现在的服务商重新下发。"""
    n = 0
    for gw, in c.execute("SELECT id FROM gateway WHERE station_id = %s ORDER BY id FOR UPDATE", (station_id,)).fetchall():
        r = c.execute("UPDATE gateway_config_push SET status = 'superseded', finished_at = now(), updated_at = now(), "
                      "reason = '项目换了服务商，原服务商的下发作废；网关可能已经收到，以它实际运行的版本为准' WHERE gateway_id = %s AND initiator_role = 'agent' "
                      "AND status IN ('queued', 'sent', 'waiting') RETURNING config_id", (gw,)).fetchone()
        if r:
            n += 1
            c.execute("UPDATE gateway SET desired_config_id = (SELECT config_id FROM gateway_config_push WHERE gateway_id = %s "
                      "AND status = 'applied' ORDER BY id DESC LIMIT 1) WHERE id = %s AND desired_config_id = %s", (gw, gw, r[0]))
        # 保留消息是最后一个签过信封的任务留下的：不一定是刚作废的这个（它可能还没签，broker 上是更早被它顶掉的那个，那个也可能是平台发的）
        c.execute("UPDATE gateway_config_push SET clear_pending = true WHERE status = 'superseded' AND id = "
                  "(SELECT id FROM gateway_config_push WHERE gateway_id = %s AND message IS NOT NULL ORDER BY id DESC LIMIT 1)", (gw,))
    return n


def _caps_ok(caps) -> bool:
    return isinstance(caps, dict) and bool(caps.get("config.v1"))


def _configd_alive(c) -> bool:
    r = c.execute("SELECT beat_at > now() - make_interval(secs => %s) AND pushing FROM configd_heartbeat WHERE id = 1",
                  (HEARTBEAT_S,)).fetchone()
    return bool(r and r[0])


def _preflight(c, sc, g, confirm: str):
    if confirm != g[0]:
        raise ApiError(400, "请输入网关编号确认", "confirm_required")
    if g[2] != "db":
        raise ApiError(409, f"网关 {g[0]} 由 YAML 管理（config_source = yaml），不能下发", "yaml_managed")
    if g[3] != "active":
        raise ApiError(409, f"网关 {g[0]} 不是启用状态（{g[3]}）", "state_changed")
    if not _caps_ok(g[4]):
        raise ApiError(409, "网关程序版本过低（caps 没有 config.v1），不能下发", "gateway_caps_missing")
    # 升级和配置下发都会重启采集程序、都开观察窗，不能叠在一起。48 小时没动静的不算：升级开关关着时没人推进它，不能一直挡着下发
    if c.execute("SELECT 1 FROM gateway_rollout_target WHERE gateway_id = %s AND status IN ('sent', 'waiting', 'accepted', 'trial') "
                 "AND updated_at > now() - interval '48 hours' LIMIT 1", (g[0],)).fetchone():
        raise ApiError(409, "这台网关正在升级程序，等它结束再下发", "ota_in_progress")
    if sc.kind == "agent" and not c.execute(
            "SELECT 1 FROM gateway_config_push WHERE gateway_id = %s AND status = 'applied' AND initiator_role = 'platform' LIMIT 1",
            (g[0],)).fetchone():
        raise ApiError(403, "这台网关的第一次下发要由平台来做", "first_push_by_platform")
    if not _configd_alive(c):
        raise ApiError(503, "下发服务 configd 未运行或下发开关未开，任务不会被发出", "configd_unavailable")


def _precheck(g, content) -> None:
    """下发 / 回滚前用网关同一套结构校验（newco.cfgcheck）再查一遍：旧版本可能是校验收紧前提交的，网关必拒收的不发。"""
    try:
        errs = cfgcheck.check_config(content, content.get("gateway") or {}) if isinstance(content, dict) else ["config 必须是对象"]
    except Exception as e:   # noqa: BLE001  怪形状（不可哈希 id 等）也归成问题清单，和网关 build 的兜底一致
        errs = [f"结构错误：{type(e).__name__}"]
    if errs:
        raise ApiError(422, [f"网关校验：{e}" for e in errs], "config_invalid")
    split = any("channel_start" in d for d in content["devices"])
    if split and not registry.uc100_split_on():   # 开关开着时提交的旧版本，关了以后也不能再下发、回滚过去
        raise ApiError(422, "一个 UC100 接多块表的功能没开（UC100_SPLIT），这个版本不能下发", "config_invalid")
    if split and not g[4].get(cfgcheck.UC100_CAP):   # 发出去也会被旧程序整包拒收，先拦下说清楚
        raise ApiError(409, f"网关程序版本过低，不支持一个 UC100 接多块表（要 {cfgcheck.UC100_MIN_GATEWAY} 起），先升级网关", "gateway_caps_missing")


def _enqueue(c, request, P, sc, g, config_id: int, seq: int, kind: str) -> dict:
    run = c.execute("SELECT running_seq FROM gateway_config_state WHERE gateway_id = %s", (g[0],)).fetchone()
    if run and run[0] is not None and seq <= run[0]:
        raise ApiError(409, f"序号 {seq} 不大于网关当前运行的序号 {run[0]}（网关会当作重放拒收）", "config_seq_stale")
    c.execute("UPDATE gateway_config_push SET status = 'superseded', finished_at = now(), updated_at = now(), reason = %s "
              "WHERE gateway_id = %s AND status = ANY(%s)", (f"被序号 {seq} 的新任务顶掉", g[0], list(ACTIVE)))
    r = c.execute("INSERT INTO gateway_config_push (gateway_id, config_id, seq, kind, initiator, initiator_role) "
                  f"VALUES (%s, %s, %s, %s, %s, %s) RETURNING {PUSH_COLS}",
                  (g[0], config_id, seq, kind, P.user["id"], "platform" if sc.kind == "platform" else "agent")).fetchone()
    c.execute("UPDATE gateway SET desired_config_id = %s WHERE id = %s", (config_id, g[0]))
    return _push_row(r)


def _copy_config(c, gid: str, src: tuple, rollback_of: int | None, note: str, uid: int) -> tuple[int, int]:
    """复制版本内容出新序号（重推 / 回滚都不复用旧序号：网关可能已记住它，迟到回执也会错记，暂定，按 Fable）。"""
    mx = c.execute("SELECT max(seq) FROM gateway_config WHERE gateway_id = %s", (gid,)).fetchone()[0] or 0
    r = c.execute("INSERT INTO gateway_config (gateway_id, seq, cfg_version, content, rollback_of, note, created_by) "
                  "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id, seq", (gid, mx + 1, src[2], Jsonb(src[3]), rollback_of, note[:200], uid)).fetchone()
    return r[0], r[1]


# ---------- 接口 ----------
@router.get("/api/admin/gateways/{gateway_id}/config-push", tags=[T.DEVICES], response_model=PushState, summary="下发状态",
            responses=_errs(), openapi_extra=_doc())
def config_push_state(gateway_id: Annotated[str, Path(description="网关编号")], request: Request):
    """网关的下发状态：期望 / 运行版本、在线、配置不一致、caps 是否支持、configd 心跳，以及最近 20 个任务（不含签名信封）。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, False)
        g = _gateway(c, sc, gateway_id)
        st = c.execute("SELECT online, running_seq, running_cfg_version, drift, seen_at FROM gateway_config_state WHERE gateway_id = %s",
                       (g[0],)).fetchone()
        dseq = c.execute("SELECT seq FROM gateway_config WHERE id = %s", (g[5],)).fetchone() if g[5] else None
        rows = c.execute(f"SELECT {PUSH_COLS} FROM gateway_config_push WHERE gateway_id = %s ORDER BY id DESC LIMIT 20", (g[0],)).fetchall()
        return {"gateway_id": g[0], "caps_ok": _caps_ok(g[4]), "configd_alive": _configd_alive(c), "desired_config_id": g[5],
                "desired_seq": dseq[0] if dseq else None, "online": st[0] if st and st[4] else None,
                "running_seq": st[1] if st else None, "running_cfg_version": st[2] if st else None, "drift": bool(st and st[3]),
                "seen_at": _iso(st[4]) if st else None, "pushes": [_push_row(r) for r in rows]}


@router.post("/api/admin/gateways/{gateway_id}/config-push", status_code=202, tags=[T.DEVICES], response_model=PushOut, summary="下发配置",
             responses=_errs((422, "配置包没通过网关结构校验（config_invalid，detail 是问题清单）"), (400, "confirm 不对"), (409, "YAML 管理 / 未启用 / 程序版本过低（gateway_caps_missing）/ 不是最新版本或序号过旧（config_seq_stale）/ 已下发 / 正在升级程序（ota_in_progress）"),
                             (503, "configd 未运行（configd_unavailable）")), openapi_extra=_doc(True))
def config_push(gateway_id: Annotated[str, Path(description="网关编号")], body: PushBody, request: Request):
    """下发该网关最新提交的配置版本：同一事务里改期望版本、把进行中的旧任务置 superseded、插一条 queued 任务，由 configd 签名发布。
    最新版本以前下发失败 / 超时 / 被顶掉过 → 复制内容出新序号再下发；已生效或正在下发 → 409。审计 config_push.create。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        P = authz.principal(c, request)

        def go():
            with c.transaction():
                g = _gateway(c, sc, gateway_id, lock=True)
                stage.check(c, g[1])   # 跟进阶段不能下发 / 回滚（PROJECT_STAGE_ENFORCE=1 时 409 project_lead）
                _preflight(c, sc, g, body.confirm)
                lt = c.execute("SELECT id, seq, cfg_version, content FROM gateway_config WHERE gateway_id = %s ORDER BY seq DESC LIMIT 1",
                               (g[0],)).fetchone()
                if not lt:
                    raise ApiError(409, "还没有提交过配置版本", "state_changed")
                if body.seq is not None and body.seq != lt[1]:
                    raise ApiError(409, f"只能下发最新版本（seq {lt[1]}）", "config_seq_stale")
                prev = c.execute("SELECT status FROM gateway_config_push WHERE config_id = %s", (lt[0],)).fetchone()
                cid, seq = lt[0], lt[1]
                if prev and prev[0] in ("applied", *ACTIVE):
                    raise ApiError(409, f"版本 seq {lt[1]} 已下发（{prev[0]}）", "state_changed")
                _precheck(g, lt[3])
                if prev:
                    cid, seq = _copy_config(c, g[0], lt, None, f"重推 seq {lt[1]}", P.user["id"])
                out = _enqueue(c, request, P, sc, g, cid, seq, "push")
                audit(c, request, "config_push.create", "gateway", g[0], {"push_id": out["id"], "seq": seq, "config_id": cid})
                return out
        return _guard(go)


@router.post("/api/admin/gateways/{gateway_id}/config-rollback", status_code=202, tags=[T.DEVICES], response_model=PushOut,
             summary="回滚配置", responses=_errs((422, "配置包没通过网关结构校验（config_invalid，detail 是问题清单）"), (400, "confirm 不对"), (409, "目标版本没生效过 / 同下发")),
             openapi_extra=_doc(True))
def config_rollback(gateway_id: Annotated[str, Path(description="网关编号")], body: RollbackBody, request: Request):
    """回滚到一个曾经生效过的版本：复制其内容生成新序号（rollback_of 指向原始版本，不成链），再按下发流程排队。审计 config_push.rollback。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        P = authz.principal(c, request)

        def go():
            with c.transaction():
                g = _gateway(c, sc, gateway_id, lock=True)
                stage.check(c, g[1])   # 跟进阶段不能下发 / 回滚（PROJECT_STAGE_ENFORCE=1 时 409 project_lead）
                _preflight(c, sc, g, body.confirm)
                t = c.execute("SELECT id, seq, cfg_version, content, rollback_of FROM gateway_config WHERE gateway_id = %s AND seq = %s",
                              (g[0], body.to_seq)).fetchone()
                if not t:
                    raise ApiError(404, "版本不存在", "not_found")
                orig = t[4] or t[0]
                if not c.execute("SELECT 1 FROM gateway_config_push p JOIN gateway_config k ON k.id = p.config_id "
                                 "WHERE p.gateway_id = %s AND p.status = 'applied' AND coalesce(k.rollback_of, k.id) = %s LIMIT 1",
                                 (g[0], orig)).fetchone():
                    raise ApiError(409, f"版本 seq {body.to_seq} 没有生效过，不能作为回滚目标", "state_changed")
                _precheck(g, t[3])
                cid, seq = _copy_config(c, g[0], t, orig, f"回滚到 seq {body.to_seq}", P.user["id"])
                out = _enqueue(c, request, P, sc, g, cid, seq, "rollback")
                audit(c, request, "config_push.rollback", "gateway", g[0], {"push_id": out["id"], "seq": seq, "to_seq": body.to_seq})
                return out
        return _guard(go)
