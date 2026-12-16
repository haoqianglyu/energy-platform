"""自动化 A 期 R4a：提醒类规则的接口（一）列表、新建、草稿、删草稿、搭建页下拉。整组由 AUTOMATION_RULES=1 打开，默认关（关时 404）。

设计：docs/platform-plan/自动化A期-提醒类.md §3.3、§8.1；表见 99zzd-automation-rules.sql。发布、版本、回滚、启停、运行记录在 R4b。

GET    /api/admin/projects/{id}/automation/rules               本站规则（分页、按状态筛）
POST   /api/admin/projects/{id}/automation/rules               新建（草稿）
GET    /api/admin/projects/{id}/automation/rules/{rid}         一条规则：现行内容、草稿、一句人话、问题清单
PATCH  /api/admin/projects/{id}/automation/rules/{rid}         改名
PUT    /api/admin/projects/{id}/automation/rules/{rid}/draft   存草稿：带 draft_rev，和库里不一致 → 409
DELETE /api/admin/projects/{id}/automation/rules/{rid}/draft   丢弃草稿（只用于发布过的规则）?draft_rev=
DELETE /api/admin/projects/{id}/automation/rules/{rid}         删除从没发布过的规则 ?draft_rev=；发布过的 409
GET    /api/admin/projects/{id}/automation/library             搭建页下拉：本站设备和能用来做规则的读数

权限：能力 automation。写：平台管理员、服务商管理员（本服务商名下项目）；客户侧只读，只看得到发布过的规则，看不到草稿。看不到的项目一律 404。
草稿可以没填完、可以有错：存的时候只查大小，问题清单照回，发布时才拦。
"""
from __future__ import annotations

import json
import re
from typing import Annotated, Any, Literal

from annotated_types import Len
from fastapi import APIRouter, Depends, Path, Query, Request
from psycopg import errors as pg_errors
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import api as A
from . import authz, listing, rule_core, rule_data, rule_schema
from .api_admin import PLATFORM_ACTOR_LABEL, _privileged
from .apidoc import T, perm
from .audit import audit
from .errors import ApiError

FEATURE = "automation"
MAX_BYTES = 64 * 1024
BIG = 2**63 - 1
NUL = re.compile(rb"(?<!\\)(?:\\\\)*\\u0000")   # 真的 \\0（字面写的「\\\\u0000」前面多一个反斜杠，不算）
BASE = "/api/admin/projects/{station_id}/automation"
MAX_DEPTH = 32   # 合法的规则不到 10 层
BEAT_STALE = "60 seconds"   # 判定线程约 10 秒一次心跳（设计 §6.4）
AUDIT_DRAFT_EVERY = "10 minutes"   # 自动保存很密：同一个人接着改，10 分钟记一条审计


def _gate() -> None:
    if not authz.automation_rules():
        raise ApiError(404, "功能未开启", "feature_disabled")


router = APIRouter(dependencies=[Depends(_gate)])
Sid = Annotated[int, Path(description="项目（站）id", ge=1, le=BIG)]
Rid = Annotated[int, Path(description="规则 id", ge=1, le=BIG)]
Rev = Annotated[int, Query(ge=0, le=2**31 - 1, description="上次读到的 draft_rev")]
Pair = Annotated[list[str], Len(2, 2)]   # [文字, 样式]
Change = Annotated[list[str], Len(3, 3)]   # [哪一项, 原来, 现在]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60, pattern=r"^[^\x00-\x1f\x7f]+$")]


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


def _doc(write: bool = False) -> dict:
    return {**perm.admin(FEATURE, write), "x-rate-limit": "无单独限流（走全局会话鉴权）。"}


def _errs(**extra: str) -> dict:
    out = {403: "没有自动化能力（写：只给平台 / 服务商管理员；演示账号不能写）", 404: "功能未开启（AUTOMATION_RULES），或项目 / 规则不存在、不在管辖范围"}
    return {k: {"description": v} for k, v in (out | {int(k[1:]): v for k, v in extra.items()}).items()}


# ---------- 模型 ----------
_DRAFT_EX = {"rev": 4, "content": {"schema": rule_schema.SCHEMA}, "sentence": None, "issues": [{"level": "error", "code": "missing", "msg": "选一种开始方式", "path": "trigger.type"}],
             "by": "张工", "at": "2026-12-16T10:00:00+08:00", "base_seq": 2, "changes": [["连续多久", "3 分钟", "5 分钟"]]}
_RULE_EX = {"id": 7, "name": "出口压力偏低", "status": "enabled", "severity": "critical", "sentence": "出口压力低于 0.6 MPa，连续 5 分钟", "seq": 2,
            "has_draft": True, "fired_7d": 2, "last_fired_at": "2026-12-16T10:42:00+08:00", "disabled_reason": None, "disabled_by": None, "disabled_at": None}


class RuleRow(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_RULE_EX]})
    id: int = _F("规则 id；它产生的告警 rule = ur_<id>")
    name: str = _F("规则名，同一项目里唯一")
    status: Literal["draft", "enabled", "disabled"] = _F("draft = 从没发布过；enabled 启用中；disabled 已停用")
    severity: Literal["critical", "warning", "info"] | None = _F("告警级别：发布过取现行版本的，否则取草稿的；草稿还没选为 null")
    sentence: str | None = _F("一句人话（不含「就产生一条…」）：口径同 severity；草稿没填完为 null")
    seq: int | None = _F("现行是第几版；从没发布过为 null")
    has_draft: bool = _F("有没有未发布的改动；只读角色恒为 false")
    fired_7d: int = _F("近 7 天触发次数")
    last_fired_at: str | None = _F("最近一次触发")
    disabled_reason: str | None = _F("停用原因")
    disabled_by: str | None = _F("谁停用的")
    disabled_at: str | None = _F("什么时候停用的")


class RulePage(listing.Page[RuleRow]):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [_RULE_EX], "page": 1, "page_size": 20, "total": 1, "counts": {"draft": 1, "enabled": 3, "disabled": 1},
                                                              "can_edit": True, "judging": True, "judged_at": "2026-12-16T10:45:03+08:00"}]})
    counts: dict[str, int] = _F("每种状态各几条（不受状态筛选影响）")
    can_edit: bool = _F("这个人能不能改本站规则")
    judging: bool = _F("平台现在有没有在判规则：判定线程一分钟内有心跳。false 时启用中的规则也不会产生告警")
    judged_at: str | None = _F("判定线程最近一次心跳；从来没判过为 null")


class RuleIssue(BaseModel):
    level: Literal["error", "warn"] = _F("error 拦发布；warn 只提醒")
    code: str = _F("问题码")
    msg: str = _F("给人看的说明")
    path: str = _F("问题在内容里的位置，如 trigger.value、conditions.items.0.device")


class RuleDraft(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_DRAFT_EX]})
    rev: int = _F("存草稿时带上，不是最新 → 409")
    content: dict[str, Any] | None = _F("草稿全文；没有草稿为 null")
    sentence: list[Pair] | None = _F("一句人话，分段：[文字, 样式]，样式 '' 普通 / b 重点 / critical、warning、info 级别色；没填完为 null")
    issues: list[RuleIssue] = _F("问题清单；有 error 就不能发布")
    by: str | None = _F("最后保存人")
    at: str | None = _F("最后保存时间")
    base_seq: int | None = _F("从第几版改出来的；从没发布过为 null")
    changes: list[Change] | None = _F("和现行版本比改了什么：[哪一项, 原来, 现在]，没有的一边是空串；[] = 没有变化；从没发布过、没有草稿、没填完为 null")


class RuleOut(RuleRow):
    model_config = ConfigDict(json_schema_extra={"examples": [{**_RULE_EX, "content": {"schema": rule_schema.SCHEMA}, "parts": [["出口压力低于 0.6 MPa", "b"]],
                                                               "draft": _DRAFT_EX, "open_alarms": 1, "can_edit": True}]})
    content: dict[str, Any] | None = _F("现行版本的内容；从没发布过为 null")
    parts: list[Pair] | None = _F("现行版本的一句人话，分段，格式同 draft.sentence")
    draft: RuleDraft | None = _F("草稿；只读角色为 null。可写角色总有（没有草稿时 content 为 null，rev 照给）")
    open_alarms: int = _F("它现在开着几条告警（停用时会一起结束）")
    can_edit: bool = _F("这个人能不能改这条规则")


class RuleCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"name": "出口压力偏低", "content": {"schema": rule_schema.SCHEMA}}]})
    name: Name = _F("规则名，1–60 字")
    content: dict[str, Any] | None = _F("草稿内容；不给 = 空草稿", default=None)


class RuleRenameBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"name": "出口压力偏低"}]})
    name: Name = _F("新名字；立即生效，不用重新发布")


class RuleDraftBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"draft_rev": 3, "content": {"schema": rule_schema.SCHEMA}}]})
    draft_rev: int = _F("上次读到的 rev", ge=0, le=2**31 - 1)
    content: dict[str, Any] = _F("整份草稿（≤ 64 KB）")


class RuleOk(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"ok": True}]})
    ok: bool = _F("成功")


class RuleLibPoint(BaseModel):
    key: str = _F("读数的 key")
    name: str = _F("中文名")
    unit: str = _F("单位")
    range: Annotated[list[float], Len(2, 2)] | None = _F("量程 [下限, 上限]；点表没写为 null")
    interval_s: float = _F("大约几秒上报一次")


class RuleLibDevice(BaseModel):
    id: int = _F("设备 id（规则内容里用它）")
    code: str = _F("设备编码")
    name: str = _F("设备名称")
    states: list[Literal["running", "stopped", "fault", "offline"]] = _F("判断得出哪几种状态")
    points: list[RuleLibPoint] = _F("能用来做规则的读数；可能为空（例如只靠电表判断运行的空压机）")


class RuleLibraryOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"devices": [{"id": 3, "code": "ai8-01", "name": "出口总管压力变送器", "states": ["offline"], "points": [
        {"key": "p_outlet", "name": "出口压力", "unit": "MPa", "range": [0, 1.6], "interval_s": 1}]}]}]})
    devices: list[RuleLibDevice] = _F("本站在用、至少能做一种规则的设备")


# ---------- 共用 ----------
def station(c, request, write: bool) -> tuple[dict, authz.AdminScope]:
    """能力 + 站可见范围（同 api_admin_twin._station）：写的范围只含持有可写角色的站。"""
    sc = authz.principal(c, request).require_admin_scope(FEATURE, write)
    r = c.execute("SELECT id, tenant_id, agent_id, timezone FROM station WHERE id = %s", (request.path_params["station_id"],)).fetchone()
    if not r or not sc.sees_station(r[0]):
        raise ApiError(404, "项目不存在", "not_found")
    return dict(zip(("id", "tenant_id", "agent_id", "tz"), r)), sc


def can_edit(c, request, st: dict) -> bool:
    sc = authz.principal(c, request).admin_scope(FEATURE, True)
    return bool(sc and sc.sees_station(st["id"]))


def who(name: str, by: str) -> str:
    """操作人显示名的 SQL 表达式：客户侧看平台账号统一显示「刻度云平台运维」（%(priv)s = 是不是平台 / 本服务商）。"""
    return f"CASE WHEN NOT %(priv)s AND {authz.platform_account_sql(by)} THEN %(plat)s ELSE coalesce({name}.display_name, {name}.login) END"


COLS = (f"""r.id, r.name, r.status, v.seq, r.draft IS NOT NULL AS has_draft, r.disabled_reason, {who('du', 'r.disabled_by')} AS disabled_by, r.disabled_at,
  v.content, r.draft, r.draft_rev, {who('wu', 'r.draft_by')} AS draft_by, r.draft_at, b.seq AS base_seq,
  (SELECT count(*) FROM auto_rule_run x WHERE x.rule_id = r.id AND x.kind = 'fired' AND x.at > now() - interval '7 days') AS fired_7d,
  (SELECT x.at FROM auto_rule_run x WHERE x.rule_id = r.id AND x.kind = 'fired' ORDER BY x.at DESC LIMIT 1) AS last_fired_at""")
FROM = """auto_rule r LEFT JOIN auto_rule_version v ON v.id = r.published_id AND v.rule_id = r.id
  LEFT JOIN auto_rule_version b ON b.id = r.draft_base_id AND b.rule_id = r.id
  LEFT JOIN users du ON du.id = r.disabled_by LEFT JOIN users wu ON wu.id = r.draft_by"""


def iso(t):
    return t.isoformat() if t else None


def say(content: dict | None, names: rule_core.Names) -> list[tuple[str, str]] | None:
    """一句人话；形状还不对（没填完）→ None。"""
    if content is None or rule_schema.has_error(rule_schema.check_shape(content)):
        return None
    return rule_core.sentence_parts(content, names)


def _row_out(r: dict, names: rule_core.Names, edit: bool) -> dict:
    content = r["content"] or r["draft"]
    ok = content is not None and not rule_schema.has_error(rule_schema.check_shape(content))
    return {**{k: r[k] for k in ("id", "name", "status", "seq", "fired_7d", "disabled_reason", "disabled_by")},
            "severity": next(a["severity"] for a in content["actions"] if a["type"] == "alarm") if ok else None,
            "sentence": rule_core.sentence(content, names, action=False) if ok else None,
            "has_draft": bool(edit and r["has_draft"]), "last_fired_at": iso(r["last_fired_at"]), "disabled_at": iso(r["disabled_at"])}


def fetch(c, st: dict, rid: int, sc: authz.AdminScope, edit: bool) -> dict:
    """一条规则；不在本站、或只读角色看从没发布过的 → 404。"""
    r = c.cursor(row_factory=dict_row).execute(f"SELECT {COLS} FROM {FROM} WHERE r.id = %(rid)s AND r.station_id = %(sid)s AND (%(edit)s OR r.published_id IS NOT NULL)",
                                               {"rid": rid, "sid": st["id"], "edit": edit, **_view(st, sc)}).fetchone()
    if r is None:
        raise ApiError(404, "规则不存在", "not_found")
    return r


def _view(st: dict, sc: authz.AdminScope) -> dict:
    return {"priv": _privileged(sc, st["agent_id"]), "plat": PLATFORM_ACTOR_LABEL}


def rule_out(c, st: dict, rid: int, sc: authz.AdminScope, edit: bool) -> dict:
    r, site = fetch(c, st, rid, sc, edit), rule_data.load_site(c, st["id"])
    names, draft = site.names(), None
    if edit:
        now = c.execute("SELECT now() AT TIME ZONE %s", (st["tz"],)).fetchone()[0]
        said = say(r["draft"], names)
        draft = {"changes": rule_core.changes(r["content"], r["draft"], names) if said and r["content"] else None, "rev": r["draft_rev"], "content": r["draft"], "sentence": said, "by": r["draft_by"], "at": iso(r["draft_at"]), "base_seq": r["base_seq"],
                 "issues": rule_schema.check(r["draft"], rule_data.context(c, site, now)) if r["draft"] is not None else []}
    n = c.execute("SELECT count(*) FROM alarm WHERE station_id = %s AND rule = %s AND ended_at IS NULL", (st["id"], f"ur_{rid}")).fetchone()[0]
    return {**_row_out(r, names, edit), "content": r["content"], "parts": say(r["content"], names), "draft": draft, "open_alarms": n, "can_edit": edit}


def lock(c, st: dict, rid: int, draft_rev: int | None = None) -> dict:
    """锁住这条规则；带了 draft_rev 就核对。FOR NO KEY UPDATE：不挡评估线程写运行记录时的外键检查。"""
    r = c.cursor(row_factory=dict_row).execute(
        "SELECT r.id, r.name, r.status, r.published_id, r.draft, r.draft_rev, r.draft_by, r.draft_at, "
        "coalesce(u.display_name, u.login) AS draft_by_name FROM auto_rule r LEFT JOIN users u ON u.id = r.draft_by "
        "WHERE r.id = %s AND r.station_id = %s FOR NO KEY UPDATE OF r", (rid, st["id"])).fetchone()
    if r is None:
        raise ApiError(404, "规则不存在", "not_found")
    if draft_rev is not None and r["draft_rev"] != draft_rev:
        raise ApiError(409, {"message": "草稿已被别人改过", "draft_rev": r["draft_rev"], "by": r["draft_by_name"], "at": iso(r["draft_at"])}, "draft_conflict")
    return r


def _too_deep(v, left: int = MAX_DEPTH) -> bool:
    return isinstance(v, (dict, list)) and (left == 0 or any(_too_deep(x, left - 1) for x in (v.values() if isinstance(v, dict) else v)))


def _jsonb(content: dict) -> Jsonb:
    """大小 + 库存得下（不能有 \\u0000、孤立的代理字符、NaN / Infinity）+ 回得出去（太深的响应编不出来，而那时已经提交了）。"""
    if _too_deep(content):
        raise _bad("content", f"内容嵌套超过 {MAX_DEPTH} 层")
    try:
        raw = json.dumps(content, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    except (ValueError, RecursionError):   # UnicodeEncodeError 也是 ValueError
        raise _bad("content", "内容里有存不了的字符或数字") from None
    if len(raw) > MAX_BYTES:
        raise ApiError(413, f"规则内容超过 {MAX_BYTES // 1024} KB", "too_large")
    if NUL.search(raw):
        raise _bad("content", "内容里有存不了的字符或数字")
    return Jsonb(content)


def _bad(field: str, msg: str) -> ApiError:
    return ApiError(422, [{"loc": ["body", field], "msg": msg, "type": "value_error"}], "validation_failed")


def _taken() -> ApiError:
    return ApiError(409, "本项目已经有同名的规则", "already_exists")


# ---------- 读 ----------
@router.get(BASE + "/rules", tags=[T.AUTOMATION], response_model=RulePage, summary="本站规则列表", responses=_errs(), openapi_extra=_doc())
def rules_list(station_id: Sid, request: Request,
               status: Literal["draft", "enabled", "disabled"] | None = Query(None, description="只看某种状态"),
               params: listing.PageParams = Depends(listing.page_params)):
    """新建的在前。只读角色看不到从没发布过的规则。"""
    with A.pool.connection() as c:
        st, sc = station(c, request, False)
        edit = can_edit(c, request, st)
        args = {"sid": st["id"], "edit": edit, "status": status, **_view(st, sc)}
        base = ["r.station_id = %(sid)s", "(%(edit)s OR r.published_id IS NOT NULL)"]
        names = rule_data.load_site(c, st["id"]).names()
        cols = [d.strip() for d in ("id", "name", "status", "seq", "has_draft", "disabled_reason", "disabled_by", "disabled_at", "content", "draft", "draft_rev",
                                    "draft_by", "draft_at", "base_seq", "fired_7d", "last_fired_at")]
        out = listing.fetch_page(c, cols=COLS, from_sql=FROM, conds=[*base, "r.status = %(status)s" if status else None], args=args,
                                 keys=(listing.SortKey("r.id", True),), params=params, row=lambda r: _row_out(dict(zip(cols, r)), names, edit))
        n = dict(c.execute(f"SELECT r.status, count(*) FROM auto_rule r WHERE {' AND '.join(base)} GROUP BY 1", args).fetchall())
        beat = c.execute("SELECT at, at > now() - %s::interval FROM auto_heartbeat WHERE thread = 'rules'", (BEAT_STALE,)).fetchone() or (None, False)
        return {**out, "counts": {k: n.get(k, 0) for k in ("draft", "enabled", "disabled")}, "can_edit": edit, "judging": beat[1], "judged_at": iso(beat[0])}


@router.get(BASE + "/rules/{rid}", tags=[T.AUTOMATION], response_model=RuleOut, summary="一条规则", responses=_errs(), openapi_extra=_doc())
def rule_get(station_id: Sid, rid: Rid, request: Request):
    """现行内容和草稿。409 后「载入对方的」也用它。只读角色看不到草稿。"""
    with A.pool.connection() as c:
        st, sc = station(c, request, False)
        return rule_out(c, st, rid, sc, can_edit(c, request, st))


@router.get(BASE + "/library", tags=[T.AUTOMATION], response_model=RuleLibraryOut, summary="搭建页下拉：设备和读数", responses=_errs(), openapi_extra=_doc(True))
def rule_library(station_id: Sid, request: Request):
    """本站在用设备、能判断的状态、能用来做规则的读数（不含自定义点）。只给能改规则的人。"""
    with A.pool.connection() as c:
        st, _ = station(c, request, True)
        site = rule_data.load_site(c, st["id"])
    out = []
    for i, d in site.devices.items():
        states = (["running", "stopped"] if d.runs else []) + (["fault"] if "fault" in d.points else []) + (["offline"] if d.points else [])
        if states:
            out.append({"id": i, "code": d.code, "name": d.name, "states": states,
                        "points": [{"key": k, "name": p.name, "unit": p.unit, "range": p.range, "interval_s": p.iv} for k, p in d.points.items()]})
    return {"devices": out}


# ---------- 写 ----------
@router.post(BASE + "/rules", tags=[T.AUTOMATION], response_model=RuleOut, status_code=201, summary="新建规则",
             responses=_errs(_409="同一项目已有同名规则（already_exists）", _413="内容超过 64 KB"), openapi_extra=_doc(True))
def rule_create(station_id: Sid, body: RuleCreateBody, request: Request):
    """建成草稿，不生效。审计 automation.rule_create。"""
    content = _jsonb(body.content if body.content is not None else {"schema": rule_schema.SCHEMA})
    with A.pool.connection() as c, c.transaction():
        st, sc = station(c, request, True)
        uid = request.state.user["id"]
        try:
            with c.transaction():
                rid = c.execute("INSERT INTO auto_rule (tenant_id, station_id, name, draft, draft_rev, draft_by, draft_at, created_by) "
                                "VALUES (%s, %s, %s, %s, 1, %s, now(), %s) RETURNING id", (st["tenant_id"], st["id"], body.name, content, uid, uid)).fetchone()[0]
        except pg_errors.UniqueViolation:
            raise _taken() from None
        except pg_errors.CheckViolation:   # jsonb 存下来比文本大
            raise ApiError(413, f"规则内容超过 {MAX_BYTES // 1024} KB", "too_large") from None
        audit(c, request, "automation.rule_create", "auto_rule", rid, {"name": body.name}, station_id=st["id"])
        return rule_out(c, st, rid, sc, True)


@router.patch(BASE + "/rules/{rid}", tags=[T.AUTOMATION], response_model=RuleOut, summary="规则改名",
              responses=_errs(_409="同一项目已有同名规则（already_exists）"), openapi_extra=_doc(True))
def rule_rename(station_id: Sid, rid: Rid, body: RuleRenameBody, request: Request):
    """名字不分版本，改了立即生效，历史告警也显示新名字。审计 automation.rule_rename。"""
    with A.pool.connection() as c, c.transaction():
        st, sc = station(c, request, True)
        old = lock(c, st, rid)["name"]
        if old != body.name:
            try:
                with c.transaction():
                    c.execute("UPDATE auto_rule SET name = %s WHERE id = %s", (body.name, rid))
            except pg_errors.UniqueViolation:
                raise _taken() from None
            audit(c, request, "automation.rule_rename", "auto_rule", rid, {"name": body.name, "from": old}, station_id=st["id"])
        return rule_out(c, st, rid, sc, True)


@router.put(BASE + "/rules/{rid}/draft", tags=[T.AUTOMATION], response_model=RuleDraft, summary="存规则草稿",
            responses=_errs(_409="draft_rev 不是最新（draft_conflict，detail 带对方和时间）", _413="内容超过 64 KB"), openapi_extra=_doc(True))
def rule_draft_save(station_id: Sid, rid: Rid, body: RuleDraftBody, request: Request):
    """整份替换（搭建页自动保存）。没填完、有错也存，问题在返回的清单里。现行版本不受影响。
    审计 automation.rule_draft_save：同一个人接着改，10 分钟内只记一条。"""
    content = _jsonb(body.content)
    with A.pool.connection() as c, c.transaction():
        st, sc = station(c, request, True)
        r, uid = lock(c, st, rid, body.draft_rev), request.state.user["id"]
        try:
            with c.transaction():
                c.execute("UPDATE auto_rule SET draft = %s, draft_rev = draft_rev + 1, draft_by = %s, draft_at = now(), "
                          "draft_base_id = CASE WHEN draft IS NULL THEN published_id ELSE draft_base_id END WHERE id = %s", (content, uid, rid))
        except pg_errors.CheckViolation:
            raise ApiError(413, f"规则内容超过 {MAX_BYTES // 1024} KB", "too_large") from None
        # 按上次记审计的时间算，不按上次保存：一直在改的也每 10 分钟有一条
        logged = c.execute("SELECT EXISTS (SELECT 1 FROM audit_log WHERE target_type = 'auto_rule' AND target_id = %s AND action = 'automation.rule_draft_save' "
                           "AND actor_id = %s AND at > now() - %s::interval)", (str(rid), uid, AUDIT_DRAFT_EVERY)).fetchone()[0]
        if r["draft"] is None or r["draft_by"] != uid or not logged:
            audit(c, request, "automation.rule_draft_save", "auto_rule", rid, {"name": r["name"]}, station_id=st["id"])
        return rule_out(c, st, rid, sc, True)["draft"]


@router.delete(BASE + "/rules/{rid}/draft", tags=[T.AUTOMATION], response_model=RuleOut, summary="丢弃规则草稿",
               responses=_errs(_409="draft_rev 不是最新（draft_conflict）；规则从没发布过，要用删除（conflict）"), openapi_extra=_doc(True))
def rule_draft_discard(station_id: Sid, rid: Rid, request: Request, draft_rev: Rev):
    """回到现行版本。没有草稿时什么都不做。审计 automation.rule_draft_discard。"""
    with A.pool.connection() as c, c.transaction():
        st, sc = station(c, request, True)
        r = lock(c, st, rid, draft_rev)
        if r["published_id"] is None:
            raise ApiError(409, "这条规则还没发布过，没有可以退回的版本；不要了就删除草稿", "conflict")
        if r["draft"] is not None:
            c.execute("UPDATE auto_rule SET draft = NULL, draft_base_id = NULL, draft_rev = draft_rev + 1, draft_by = NULL, draft_at = NULL WHERE id = %s", (rid,))
            audit(c, request, "automation.rule_draft_discard", "auto_rule", rid, {"name": r["name"]}, station_id=st["id"])
        return rule_out(c, st, rid, sc, True)


@router.delete(BASE + "/rules/{rid}", tags=[T.AUTOMATION], response_model=RuleOk, summary="删除没发布过的规则",
               responses=_errs(_409="draft_rev 不是最新（draft_conflict）；规则发布过，只能停用（conflict）"), openapi_extra=_doc(True))
def rule_delete(station_id: Sid, rid: Rid, request: Request, draft_rev: Rev):
    """真删，不能恢复，名字可以再用。发布过的规则删不掉：历史告警靠它的编号显示规则名。审计 automation.rule_delete（带删除时的一句人话）。"""
    with A.pool.connection() as c, c.transaction():
        st, _ = station(c, request, True)
        r = lock(c, st, rid, draft_rev)
        if r["published_id"] is not None:
            raise ApiError(409, "发布过的规则不能删除，不要了就停用", "conflict")
        parts = say(r["draft"], rule_data.load_site(c, st["id"]).names())
        c.execute("DELETE FROM auto_rule WHERE id = %s", (rid,))
        audit(c, request, "automation.rule_delete", "auto_rule", rid, {"name": r["name"], "sentence": "".join(p[0] for p in parts) if parts else None}, station_id=st["id"])
        return {"ok": True}
