"""自动化 A 期 R4b：提醒类规则的接口（二）发布、版本、回滚、停用 / 启用、运行记录。开关、权限、404 口径同 api_admin_rules（R4a）。

POST /api/admin/projects/{id}/automation/rules/{rid}/publish           发布草稿 → 新版本，立即生效（停用中的规则一并启用）
GET  /api/admin/projects/{id}/automation/rules/{rid}/versions          版本列表（新的在前）
GET  /api/admin/projects/{id}/automation/rules/{rid}/versions/{seq}    一个版本的内容
POST /api/admin/projects/{id}/automation/rules/{rid}/rollback          用旧版本的内容发新版本
POST /api/admin/projects/{id}/automation/rules/{rid}/disable           停用：开着的告警一起结束
POST /api/admin/projects/{id}/automation/rules/{rid}/enable            重新启用：从头计时
GET  /api/admin/projects/{id}/automation/rules/{rid}/runs              运行记录（游标分页）

发布、回滚、停用、启用都先拿站级咨询锁 7202、再锁规则行，和评估线程、auto_rule_disable() 同一个顺序：不会和正在判的一轮交错，也不会死锁。
"""
from __future__ import annotations

import logging
import os
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, StringConstraints

from . import api as A
from . import listing, rule_core, rule_data, rule_schema
from . import api_admin_rules as R
from .apidoc import T
from .audit import audit
from .diag_task import lock_alarm_eval
from .errors import ApiError

log = logging.getLogger("automation")

router = APIRouter(dependencies=[Depends(R._gate)])
BASE = R.BASE + "/rules/{rid}"
MAX_ENABLED = 200   # 每站启用规则的技术上限（设计 §4.1，防误用，不是配额）
Seq = Annotated[int, Path(description="第几版", ge=1, le=2**31 - 1)]
Line = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")]
_F = R._F
_V = {"seq": 3, "current": True, "summary": "连续多久：5 分钟 → 10 分钟", "sentence": "出口压力低于 0.6 MPa，连续 10 分钟，就产生一条严重级告警。",
      "note": "", "rollback_of_seq": None, "created_by": "张工", "created_at": "2026-12-16T10:00:00+08:00"}
_RUN = {"id": 91, "at": "2026-12-16T10:42:00+08:00", "kind": "fired", "seq": 3, "subject": "ai8-01", "device": "出口总管压力变送器", "alarm_id": 1203,
        "detail": {"value": 0.58, "limit": 0.6, "ok": True}, "facts": [{"text": "出口压力低于 0.6 MPa", "value": "0.58 MPa", "ok": True, "any": None, "alt": None, "blocks": False}],
        "ended_at": "2026-12-16T10:55:00+08:00", "open": False}


class RuleVersion(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_V]})
    seq: int = _F("第几版")
    current: bool = _F("是不是现行版本")
    summary: str = _F("和上一版比改了什么")
    sentence: str = _F("一句人话，设备名是发布那一刻的")
    note: str = _F("发布时填的备注")
    rollback_of_seq: int | None = _F("回滚来的：用的是第几版的内容；否则为 null")
    created_by: str | None = _F("谁发布的")
    created_at: str = _F("什么时候发布的")


class RuleVersionPage(listing.Page[RuleVersion]):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [_V], "page": 1, "page_size": 20, "total": 3}]})


class RuleVersionOut(RuleVersion):
    model_config = ConfigDict(json_schema_extra={"examples": [{**_V, "content": {"schema": rule_schema.SCHEMA}, "parts": [["出口压力低于 0.6 MPa", "b"]],
        "extras": [["怎样算恢复", "出口压力回到 0.62 MPa 以上，持续 2 分钟"]], "current_seq": 3, "changes": [], "issues": []}]})
    content: dict[str, Any] = _F("这一版的内容")
    parts: list[R.Pair] | None = _F("一句人话，分段，设备名是现在的")
    extras: list[R.Pair] = _F("一句人话里没说到的设置：[哪一项, 内容]")
    current_seq: int = _F("现行是第几版。回滚时当 seen_seq 带回来")
    changes: list[R.Change] = _F("从现行版本换成这一版，会改什么：[哪一项, 现在, 换成]。就是现行版本，或内容一样 → 空")
    issues: list[R.RuleIssue] = _F("按现在的设备重新校验这一版；有 error 就回滚不了")


class RulePublishBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"draft_rev": 4, "seen_status": "enabled", "seen_seq": 2, "note": "夜里不用管"}]})
    draft_rev: int = _F("上次读到的 rev：发布的就是用户看到的那一份", ge=0, le=2**31 - 1)
    seen_status: Literal["draft", "enabled", "disabled"] = _F("上次读到的 status。停用不动 draft_rev，要另外核对，免得把别人刚停用的规则又启用")
    seen_seq: int | None = _F("上次读到的 seq（现行是第几版），从没发布过填 null。回滚也不动 draft_rev", ge=1, le=2**31 - 1)
    note: Line = _F("备注，最多 200 字", default="")


class RulePublishOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"seq": 3, "summary": "连续多久：5 分钟 → 10 分钟", "issues": [], "rule": R.RuleOut.model_config["json_schema_extra"]["examples"][0]}]})
    seq: int = _F("新版本是第几版")
    summary: str = _F("和上一版比改了什么")
    issues: list[R.RuleIssue] = _F("提醒（只有 warn；有 error 发布不了）")
    rule: R.RuleOut = _F("发布后的规则")


class RuleRollbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"seq": 2, "seen_status": "enabled", "seen_seq": 3}]})
    seq: int = _F("用第几版的内容", ge=1, le=2**31 - 1)
    seen_status: Literal["enabled", "disabled"] = _F("上次读到的 status，含义同发布")
    seen_seq: int = _F("上次读到的现行版本，含义同发布", ge=1, le=2**31 - 1)


class RuleDisableBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"reason": "空压机大修两周"}]})
    reason: Annotated[Line, StringConstraints(min_length=1)] = _F("为什么停用，1–200 字")


class RuleDisableOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"ended": 1, "rule": R.RuleOut.model_config["json_schema_extra"]["examples"][0]}]})
    ended: int = _F("一起结束了几条开着的告警")
    rule: R.RuleOut = _F("停用后的规则")


class RuleFact(BaseModel):
    text: str = _F("判的是什么，例如「出口压力低于 0.6 MPa」。告警开着时触发那条按恢复值判，话也照恢复值说")
    value: str | None = _F("当时的读数，带单位；没有读数的（时间、设备状态）或当时没有可信数据 → null")
    ok: bool | None = _F("成立 / 不成立；null = 当时没有可信的数据，判断不了")
    any: int | None = _F("在第几处「或者」里：同一个数的几条满足一条（一组）就行；null = 非满足不可")
    alt: int | None = _F("「或者」里的第几组：同一组的要一起满足；null = 每条自成一组")
    blocks: bool = _F("因为它不成立，整条规则当时不成立。「或者」里有别的满足了就不算它")


class RuleRun(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_RUN]})
    id: int = _F("记录 id")
    at: str = _F("什么时候")
    kind: Literal["fired", "cleared", "skipped_unknown", "suppressed", "action_failed", "disabled"] = _F(
        "fired 触发；cleared 恢复；skipped_unknown 数据不可信、没判；suppressed 维护窗口内触发；action_failed 动作没做成；disabled 停用")
    seq: int = _F("按第几版判的")
    subject: str = _F("触发的设备编码；整站规则为空串")
    device: str | None = _F("设备现在的名称；已移出或整站规则为 null")
    alarm_id: int | None = _F("对应的告警")
    detail: dict[str, Any] = _F("当时的读数、每个条件成不成立、停用原因等（原始记录）")
    facts: list[RuleFact] = _F("同一份判定过程，写成看得懂的话：第一条是触发，后面是各个条件。停用、设备移出没有")
    ended_at: str | None = _F("触发的这一次什么时候结束（恢复或停用）；不是触发、还没结束、不知道 → null")
    open: bool = _F("触发的这一次还没结束")


class RuleRunPage(listing.CursorPage[RuleRun]):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [_RUN], "page_size": 20, "next_cursor": None}]})


# ---------- 共用 ----------
def quota() -> int:
    """每站能启用几条：AUTOMATION_QUOTA_PER_STATION（0 = 不限），再受技术上限管。"""
    raw = os.environ.get("AUTOMATION_QUOTA_PER_STATION", "0").strip()
    if not (raw.isascii() and raw.isdigit()):
        log.warning("AUTOMATION_QUOTA_PER_STATION=%r 不是非负整数，按技术上限 %s 条算", raw, MAX_ENABLED)
        raw = "0"
    n = int(raw)
    return min(n, MAX_ENABLED) if n else MAX_ENABLED


def _lock(c, st: dict, rid: int, draft_rev: int | None = None) -> dict:
    """站锁 → 规则行。名额也靠站锁：同一个站的发布和启用一个一个来。"""
    lock_alarm_eval(c, st["id"])
    return R.lock(c, st, rid, draft_rev)


def _room(c, st: dict, rid: int) -> None:
    n = c.execute("SELECT count(*) FROM auto_rule WHERE station_id = %s AND status = 'enabled' AND id <> %s", (st["id"], rid)).fetchone()[0]
    if n >= quota():
        raise ApiError(409, f"本项目最多同时启用 {quota()} 条规则，先停用一条", "rule_limit")


def _check(c, st: dict, content: dict) -> tuple[list[dict], rule_core.Names]:
    """全量校验；有 error → 422。返回提醒。"""
    site = rule_data.load_site(c, st["id"])
    now = c.execute("SELECT now() AT TIME ZONE %s", (st["tz"],)).fetchone()[0]
    issues = rule_schema.check(content, rule_data.context(c, site, now))
    if rule_schema.has_error(issues):
        raise ApiError(422, issues, "rule_invalid")
    return issues, site.names()


def _version(c, rid: int, where: str, v) -> tuple | None:
    return c.execute(f"SELECT id, seq, content FROM auto_rule_version WHERE rule_id = %s AND {where} = %s", (rid, v)).fetchone()


def _seen(r: dict, seq: int | None, body, what: str) -> None:
    """规则的状态和现行版本要和用户看到的一样，不一样就拒绝：停用、启用、换版本都不动 draft_rev。"""
    if r["status"] != body.seen_status:
        raise ApiError(409, ("规则刚被停用了" if r["status"] == "disabled" else "规则的状态刚变了") + f"，请刷新，看过现在的情况再{what}", "state_changed")
    if seq != body.seen_seq:
        raise ApiError(409, f"现行版本刚变成第 {seq} 版，请刷新，看过现在的情况再{what}", "state_changed")


def _insert(c, request, st: dict, rid: int, old: dict | None, content: dict, names, note: str, rollback_of: int | None) -> tuple[int, int, str]:
    """写一个新版本 → (版本 id, 第几版, 摘要)。规则行已锁住，seq 不会撞。"""
    what = rule_core.summary(old, content, names)
    vid, seq = c.execute("INSERT INTO auto_rule_version (rule_id, station_id, seq, content, sentence, summary, rollback_of, note, created_by) "
                         "SELECT %s, %s, coalesce(max(seq), 0) + 1, %s, %s, %s, %s, %s, %s FROM auto_rule_version WHERE rule_id = %s RETURNING id, seq",
                         (rid, st["id"], Jsonb(content), rule_core.clip(rule_core.sentence(content, names), 4000), what, rollback_of, note, request.state.user["id"], rid)).fetchone()
    return vid, seq, what


# ---------- 发布、回滚 ----------
@router.post(BASE + "/publish", status_code=201, tags=[T.AUTOMATION], response_model=RulePublishOut, summary="发布规则",
             responses=R._errs(_409="草稿被别人改过（draft_conflict）；没有草稿，或规则刚被停用、启用、换了版本（state_changed）；启用的规则到上限（rule_limit）", _422="草稿有错（rule_invalid，detail 是问题清单）"),
             openapi_extra=R._doc(True))
def rule_publish(station_id: R.Sid, rid: R.Rid, body: RulePublishBody, request: Request):
    """规则的状态和现行版本要和用户看到的一样，不一样就拒绝，让他刷新了再决定。
    全量校验 → 新版本 → 现行；草稿清空；停用中的规则一并启用。攒到一半的计时从头来，已经开着的告警按新版本接着判。
    审计 automation.rule_publish。"""
    with A.pool.connection() as c, c.transaction():
        st, sc = R.station(c, request, True)
        r = _lock(c, st, rid, body.draft_rev)
        if r["draft"] is None:
            raise ApiError(409, "没有改动可以发布", "state_changed")
        old = _version(c, rid, "id", r["published_id"]) if r["published_id"] else None
        seq = old and old[1]
        _seen(r, seq, body, "发布")
        _room(c, st, rid)
        issues, names = _check(c, st, r["draft"])
        vid, seq, what = _insert(c, request, st, rid, old and old[2], r["draft"], names, body.note, None)
        c.execute("UPDATE auto_rule SET status = 'enabled', published_id = %s, draft = NULL, draft_base_id = NULL, draft_rev = draft_rev + 1, draft_by = NULL, draft_at = NULL "
                  "WHERE id = %s", (vid, rid))
        audit(c, request, "automation.rule_publish", "auto_rule", rid,
              {"name": r["name"], "seq": seq, "summary": what, "note": body.note, "from_status": r["status"]}, station_id=st["id"])
        return {"seq": seq, "summary": what, "issues": issues, "rule": R.rule_out(c, st, rid, sc, True)}


@router.post(BASE + "/rollback", status_code=201, tags=[T.AUTOMATION], response_model=RulePublishOut, summary="回滚规则",
             responses=R._errs(_409="就是现行版本；规则刚被停用、启用、换了版本；或从没发布过（state_changed）",
                               _422="旧内容现在有错，例如设备已移出（rule_invalid，detail 是问题清单）"), openapi_extra=R._doc(True))
def rule_rollback(station_id: R.Sid, rid: R.Rid, body: RuleRollbackBody, request: Request):
    """用第 seq 版的内容发一个新版本，先按现在的设备重新校验。启用 / 停用不变，草稿不动。看到的状态和现行版本要对得上，同发布。审计 automation.rule_rollback。"""
    with A.pool.connection() as c, c.transaction():
        st, sc = R.station(c, request, True)
        r = _lock(c, st, rid)
        old = _version(c, rid, "id", r["published_id"]) if r["published_id"] else None
        _seen(r, old and old[1], body, "退回")
        src = _version(c, rid, "seq", body.seq)
        if src is None:
            raise ApiError(404, "版本不存在", "not_found")
        if src[0] == r["published_id"]:
            raise ApiError(409, f"第 {body.seq} 版就是现行版本", "state_changed")
        issues, names = _check(c, st, src[2])
        vid, seq, what = _insert(c, request, st, rid, old[2], src[2], names, f"退回到第 {body.seq} 版", src[0])
        c.execute("UPDATE auto_rule SET published_id = %s WHERE id = %s", (vid, rid))
        audit(c, request, "automation.rule_rollback", "auto_rule", rid,
              {"name": r["name"], "seq": seq, "rollback_of_seq": body.seq, "from_seq": old[1], "summary": what}, station_id=st["id"])
        return {"seq": seq, "summary": what, "issues": issues, "rule": R.rule_out(c, st, rid, sc, True)}


# ---------- 停用、启用 ----------
@router.post(BASE + "/disable", tags=[T.AUTOMATION], response_model=RuleDisableOut, summary="停用规则",
             responses=R._errs(_409="没有在启用（state_changed）"), openapi_extra=R._doc(True))
def rule_disable(station_id: R.Sid, rid: R.Rid, body: RuleDisableBody, request: Request):
    """不再判；它开着的告警一起结束、计时清掉、记一条运行记录，同一个事务。草稿不动。审计 automation.rule_disable。"""
    with A.pool.connection() as c, c.transaction():
        st, sc = R.station(c, request, True)
        name = R.fetch(c, st, rid, sc, True)["name"]   # 只为 404 和审计；不加锁，锁的顺序由函数管
        try:
            with c.transaction():
                ended = c.execute("SELECT auto_rule_disable(%s, %s, %s, %s)", (st["id"], rid, request.state.user["id"], body.reason)).fetchone()[0]
        except pg_errors.ObjectNotInPrerequisiteState:
            raise ApiError(409, "这条规则没有在启用", "state_changed") from None
        audit(c, request, "automation.rule_disable", "auto_rule", rid, {"name": name, "reason": body.reason, "ended": ended}, station_id=st["id"])
        return {"ended": ended, "rule": R.rule_out(c, st, rid, sc, True)}


@router.post(BASE + "/enable", tags=[T.AUTOMATION], response_model=R.RuleOut, summary="启用规则",
             responses=R._errs(_409="不是停用状态（state_changed）；启用的规则到上限（rule_limit）", _422="现行版本现在有错，例如设备已移出（rule_invalid）"),
             openapi_extra=R._doc(True))
def rule_enable(station_id: R.Sid, rid: R.Rid, request: Request):
    """按现行版本重新开始判，从头计时；有没发布的草稿也不会用上。停用期间设备变了、现行版本有错就不让启用。审计 automation.rule_enable。"""
    with A.pool.connection() as c, c.transaction():
        st, sc = R.station(c, request, True)
        r = _lock(c, st, rid)
        if r["status"] != "disabled":
            raise ApiError(409, "这条规则不是停用状态", "state_changed")
        _room(c, st, rid)
        _check(c, st, _version(c, rid, "id", r["published_id"])[2])
        c.execute("UPDATE auto_rule SET status = 'enabled' WHERE id = %s", (rid,))   # 停用信息由触发器清掉
        audit(c, request, "automation.rule_enable", "auto_rule", rid, {"name": r["name"]}, station_id=st["id"])
        return R.rule_out(c, st, rid, sc, True)


# ---------- 版本、运行记录（只读角色也能看：都是发布过的内容）----------
V_COLS = ("seq", "current", "summary", "sentence", "note", "rollback_of_seq", "created_by", "created_at")
V_FROM = """auto_rule_version v JOIN auto_rule r ON r.id = v.rule_id LEFT JOIN auto_rule_version b ON b.id = v.rollback_of AND b.rule_id = v.rule_id
  LEFT JOIN users vu ON vu.id = v.created_by"""
V_SQL = f"v.seq, v.id = r.published_id, v.summary, v.sentence, v.note, b.seq, {R.who('vu', 'v.created_by')}, v.created_at"


def _vout(row: tuple) -> dict:
    v = dict(zip(V_COLS, row))
    return {**v, "created_at": R.iso(v["created_at"])}


def _open(c, request, rid: int):
    st, sc = R.station(c, request, False)
    R.fetch(c, st, rid, sc, R.can_edit(c, request, st))
    return st, {"rid": rid, "sid": st["id"], **R._view(st, sc)}


@router.get(BASE + "/versions", tags=[T.AUTOMATION], response_model=RuleVersionPage, summary="规则的版本列表", responses=R._errs(), openapi_extra=R._doc())
def rule_versions(station_id: R.Sid, rid: R.Rid, request: Request, params: listing.PageParams = Depends(listing.page_params)):
    """新的在前。从没发布过的规则是空的。"""
    with A.pool.connection() as c:
        _, args = _open(c, request, rid)
        return listing.fetch_page(c, cols=V_SQL, from_sql=V_FROM, conds=["v.rule_id = %(rid)s", "v.station_id = %(sid)s"], args=args,
                                  keys=(listing.SortKey("v.seq", True),), params=params, row=_vout)


@router.get(BASE + "/versions/{seq}", tags=[T.AUTOMATION], response_model=RuleVersionOut, summary="规则的一个版本", responses=R._errs(), openapi_extra=R._doc())
def rule_version(station_id: R.Sid, rid: R.Rid, seq: Seq, request: Request):
    """内容和一句人话，看旧版本、回滚前核对用：换成这一版会改什么、现在还能不能用。"""
    with A.pool.connection() as c:
        st, args = _open(c, request, rid)
        row = c.execute(f"SELECT {V_SQL}, v.content, p.seq, p.content FROM {V_FROM} JOIN auto_rule_version p ON p.id = r.published_id AND p.rule_id = r.id WHERE v.rule_id = %(rid)s AND v.seq = %(seq)s", {**args, "seq": seq}).fetchone()
        if row is None:
            raise ApiError(404, "版本不存在", "not_found")
        site, (*v, content, cur_seq, cur) = rule_data.load_site(c, st["id"]), row
        names, now = site.names(), c.execute("SELECT now() AT TIME ZONE %s", (st["tz"],)).fetchone()[0]
        return {**_vout(v), "content": content, "parts": R.say(content, names), "extras": rule_core.extras(content, names), "current_seq": cur_seq,
                "changes": rule_core.changes(cur, content, names), "issues": rule_schema.check(content, rule_data.context(c, site, now))}


# 触发的那条什么时候结束：看它后面同一台设备的下一条。是这条告警的恢复 / 停用 → 那时候；后面没有了、或说的是别的告警 → 看告警本身；
# 又是同一条告警触发（合并窗口里重开）= 中间结束的那次没记，不知道。
# 停用时没有开着的告警也会记一行，subject 是空串，和整站规则的一样：那一行没有结束任何告警，不看。
# 告警清理掉以后编号变空：用 IS DISTINCT FROM 比，空的也比得出真假。
# 只查这一页的，不放进列表的 FROM：那里还要拿去数总数
ENDS_SQL = """SELECT x.id, CASE WHEN n.kind IS NULL OR n.alarm_id IS DISTINCT FROM x.alarm_id THEN a.ended_at WHEN n.kind IN ('cleared', 'disabled') THEN n.at END, (n.kind IS NULL OR n.alarm_id IS DISTINCT FROM x.alarm_id) AND a.id IS NOT NULL AND a.ended_at IS NULL
  FROM auto_rule_run x LEFT JOIN alarm a ON a.id = x.alarm_id AND a.station_id = x.station_id
  LEFT JOIN LATERAL (SELECT y.kind, y.at, y.alarm_id FROM auto_rule_run y WHERE y.rule_id = x.rule_id AND y.subject = x.subject AND (y.at, y.id) > (x.at, x.id)
    AND (y.kind IN ('fired', 'suppressed', 'cleared') OR y.kind = 'disabled' AND (y.subject <> '' OR y.alarm_id = x.alarm_id)) ORDER BY y.at, y.id LIMIT 1) n ON true
  WHERE x.id = ANY(%s) AND x.kind IN ('fired', 'suppressed')"""


@router.get(BASE + "/runs", tags=[T.AUTOMATION], response_model=RuleRunPage, summary="规则的运行记录", responses=R._errs(_400="游标不对（invalid_cursor）"), openapi_extra=R._doc())
def rule_runs(station_id: R.Sid, rid: R.Rid, request: Request,
              kind: Literal["fired", "cleared", "skipped_unknown", "suppressed", "action_failed", "disabled"] | None = Query(None, description="只看某一种"),
              params: listing.CursorParams = Depends(listing.cursor_params)):
    """新的在前，保留 180 天。触发的那条带上什么时候结束。"""
    with A.pool.connection() as c:
        st, args = _open(c, request, rid)
        site = rule_data.load_site(c, st["id"])
        names, ids = site.names(), {d.code: i for i, d in site.devices.items()}

        def row(x: tuple) -> dict:
            return {"id": x[0], "at": R.iso(x[1]), "kind": x[2], "seq": x[3], "subject": x[4], "device": x[5], "alarm_id": x[6], "detail": x[7],
                    "facts": rule_core.facts(x[8], ids.get(x[4]), x[7], names), "ended_at": None, "open": False}
        page = listing.fetch_cursor(
            c, cols="x.id, x.at, x.kind, v.seq, x.subject, d.name, x.alarm_id, x.detail, v.content",
            from_sql="auto_rule_run x JOIN auto_rule_version v ON v.id = x.version_id AND v.rule_id = x.rule_id LEFT JOIN device d ON d.station_id = x.station_id AND d.code = x.subject",
            conds=["x.rule_id = %(rid)s", "x.station_id = %(sid)s", "x.kind = %(kind)s" if kind else None], args={**args, "kind": kind},
            sort="-at", keys=(listing.SortKey("x.at", True, "time"), listing.SortKey("x.id", True)), params=params, row=row)
        ends = {i: (R.iso(at), is_open) for i, at, is_open in c.execute(ENDS_SQL, ([x["id"] for x in page["items"]],)).fetchall()}
        for x in page["items"]:
            x["ended_at"], x["open"] = ends.get(x["id"], (None, False))
        return page
