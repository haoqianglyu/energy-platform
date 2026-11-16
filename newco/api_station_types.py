"""站房类型字典（列表分页规范 §8.1 P7）。能力表沿用 ADMIN_CAPS["models"]（界面是型号库的「站房类型」页签）：
平台管理员写全部、看全部（带 project_count / locked）；代理商管理员只读已启用的（报备抽屉要选），不给引用数；客户侧 403
（客户在项目列表里看到的类型名称来自项目行的 station_type_name 和 facets 附带的 facet_labels）。

GET  /api/admin/station-types                 字典，不分页（规范 §3.7）
POST /api/admin/station-types                 新建
PATCH /api/admin/station-types/{code}         改名称 / 排序；未被引用时可改编码，被项目或报备单引用（locked）后改编码 → 409
POST /api/admin/station-types/{code}/enable   启用
POST /api/admin/station-types/{code}/disable  停用；至少保留一个启用的 → 409。停用后新报备选不到，已有项目照常显示
"""
from __future__ import annotations

import re
from typing import Annotated

from fastapi import APIRouter, Path, Request
from psycopg import errors as pg_errors
from pydantic import BaseModel, ConfigDict, Field

from . import api as A
from . import authz
from .apidoc import T, perm
from .audit import audit
from .errors import ApiError

router = APIRouter()
FEATURE = "models"
RATE = "无单独限流（走全局会话鉴权）。"
CODE_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_REF = ("(EXISTS (SELECT 1 FROM station s WHERE s.station_type = t.code) "
        "OR EXISTS (SELECT 1 FROM project_application p WHERE p.station_type = t.code))")
SQL = (f"SELECT t.code, t.name, t.sort, t.status, (SELECT count(*) FROM station s WHERE s.station_type = t.code), {_REF} "
       "FROM station_type t")
_COLS = ("code", "name", "sort", "status", "project_count", "locked")


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


def _doc(write: bool = False) -> dict:
    return {**perm.admin(FEATURE, write), "x-rate-limit": RATE}


def _errs(*extra: tuple[int, str]) -> dict:
    out = {401: {"description": "未登录或会话过期"},
           403: {"description": "没有「型号库」能力（客户侧四个角色）；写接口另要平台管理员"}}
    out.update({c: {"description": d} for c, d in extra})
    return out


_EX = {"code": "air_compressor", "name": "空压站", "sort": 10, "status": "active", "project_count": 12, "locked": True}


class StationTypeOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX]})
    code: str = _F("类型编码")
    name: str = _F("名称")
    sort: int = _F("排序（小的在前）")
    status: str = _F("active / disabled")
    project_count: int | None = _F("在用的项目数（只给平台管理员）", default=None)
    locked: bool | None = _F("已被项目或报备单引用：不能改编码（只给平台管理员）", default=None)


class StationTypesOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [_EX]}]})
    items: list[StationTypeOut] = _F("站房类型，按排序、编码（字典，不分页）")


class StationTypeBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"code": "boiler", "name": "锅炉房", "sort": 40}]})
    code: str = _F("编码：小写字母开头，字母 / 数字 / 下划线，2–40 位", max_length=40)
    name: str = _F("名称", min_length=1, max_length=40)
    sort: int = _F("排序", default=0, ge=0, le=100000)


class StationTypePatch(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"name": "空压机房", "sort": 5}]})
    code: str | None = _F("新编码（只有未被引用的类型能改）", default=None, max_length=40)
    name: str | None = _F("名称", default=None, min_length=1, max_length=40)
    sort: int | None = _F("排序", default=None, ge=0, le=100000)


def _scope(c, request, write=False) -> authz.AdminScope:
    return authz.principal(c, request).require_admin_scope(FEATURE, write)


def _row(r, full: bool) -> dict:
    d = dict(zip(_COLS, r))
    if not full:
        d.pop("project_count"), d.pop("locked")
    return d


def _get(c, code: str) -> dict:
    r = c.execute(SQL + " WHERE t.code = %s", (code,)).fetchone()
    if not r:
        raise ApiError(404, "station type not found", "not_found")
    return _row(r, True)


def _check_code(code: str):
    if not CODE_RE.fullmatch(code):
        raise ApiError(400, "code: 小写字母开头，字母、数字、下划线，2–40 位", "bad_request")


# ---------- 给报备 / 项目列表用 ----------
def require_active(c, code: str, lock: bool = False) -> None:
    """报备提交：类型须在字典里（否则 400）且启用（否则 409 station_type_disabled）。
    lock=True 在写入事务里用：FOR SHARE 锁住这一行到提交，与并发的停用 / 改编码串行（停用提交后这里读到 disabled → 409）。"""
    r = c.execute("SELECT status FROM station_type WHERE code = %s" + (" FOR SHARE" if lock else ""), (code,)).fetchone()
    if r is None:
        codes = [x[0] for x in c.execute("SELECT code FROM station_type WHERE status = 'active' ORDER BY sort, code")]
        raise ApiError(400, f"station_type: {' / '.join(codes)}", "bad_request")
    if r[0] != "active":
        raise ApiError(409, f"站房类型 {code} 已停用，请刷新后重选", "station_type_disabled")


def check_codes(c, codes: list[str]) -> None:
    """项目筛选：未知编码 400 invalid_filter（同改造前的白名单行为；停用的仍可筛）。"""
    known = {r[0] for r in c.execute("SELECT code FROM station_type WHERE code = ANY(%s)", (codes,))}
    bad = [x for x in codes if x not in known]
    if bad:
        raise ApiError(400, f"station_type: unknown value {bad[0]}", "invalid_filter")


def labels(c, counts: dict, selected: list[str] | None) -> dict:
    """facets 里出现的（及已选中的）类型 → {name, status, sort}。"""
    codes = list({*counts, *(selected or [])})
    if not codes:
        return {}
    return {r[0]: {"name": r[1], "status": r[2], "sort": r[3]}
            for r in c.execute("SELECT code, name, status, sort FROM station_type WHERE code = ANY(%s)", (codes,))}


# ---------- 接口 ----------
@router.get("/api/admin/station-types", tags=[T.MODELS], response_model=StationTypesOut, response_model_exclude_none=True,
            summary="站房类型列表", responses=_errs(), openapi_extra=_doc())
def station_types_list(request: Request):
    """站房类型字典，按排序。平台管理员看全部（带在用项目数和锁定标记）；代理商管理员只看已启用的、不带引用数。"""
    with A.pool.connection() as c:
        full = _scope(c, request).kind == "platform"
        rows = c.execute(SQL + ("" if full else " WHERE t.status = 'active'") + " ORDER BY t.sort, t.code").fetchall()
    return {"items": [_row(r, full) for r in rows]}


@router.post("/api/admin/station-types", status_code=201, tags=[T.MODELS], response_model=StationTypeOut,
             summary="新建站房类型", responses=_errs((400, "编码格式不对"), (409, "编码已存在")), openapi_extra=_doc(True))
def station_type_create(body: StationTypeBody, request: Request):
    """新建一个站房类型（启用状态）。新类型只是显示用的分类，不带来新的工艺图或场景。记审计 station_type.create。"""
    _check_code(body.code)
    v = {**body.model_dump(), "name": body.name.strip()}
    if not v["name"]:
        raise ApiError(400, "name required", "bad_request")
    with A.pool.connection() as c:
        _scope(c, request, True)
        try:
            with c.transaction():
                c.execute("INSERT INTO station_type (code, name, sort) VALUES (%(code)s, %(name)s, %(sort)s)", v)
                audit(c, request, "station_type.create", "station_type", None, v)
        except pg_errors.UniqueViolation:
            raise ApiError(409, "station type code already exists", "already_exists") from None
        return _get(c, body.code)


@router.patch("/api/admin/station-types/{code}", tags=[T.MODELS], response_model=StationTypeOut, summary="修改站房类型",
              responses=_errs((400, "编码格式不对"), (404, "类型不存在"), (409, "已被项目或报备单引用，不能改编码；或新编码已存在")),
              openapi_extra=_doc(True))
def station_type_update(code: Annotated[str, Path(description="类型编码")], body: StationTypePatch, request: Request):
    """改名称、排序；未被引用时可改编码。被项目或报备单引用后（locked）改编码 → 409（外键 ON UPDATE RESTRICT 兜底）。记审计 station_type.update。"""
    v = body.model_dump(exclude_unset=True, exclude_none=True)
    if "name" in v:
        v["name"] = v["name"].strip()
        if not v["name"]:
            raise ApiError(400, "name required", "bad_request")
    with A.pool.connection() as c:
        _scope(c, request, True)
        old = _get(c, code)
        if "code" in v:
            _check_code(v["code"])
            if v["code"] == code:
                v.pop("code")
            elif old["locked"]:
                raise ApiError(409, f"站房类型 {code} 已被项目或报备单引用，编码不能改，只能改名称、排序和停用", "conflict")
        v = {k: x for k, x in v.items() if x != old[k]}
        if not v:
            return old
        sets = ", ".join(f"{k} = %({k})s" for k in v)
        try:
            with c.transaction():
                c.execute(f"UPDATE station_type SET {sets}, updated_at = now() WHERE code = %(_old)s", {**v, "_old": code})
                audit(c, request, "station_type.update", "station_type", None,
                      {"code": code, "before": {k: old[k] for k in v}, "after": v})
        except pg_errors.UniqueViolation:
            raise ApiError(409, "station type code already exists", "already_exists") from None
        except (pg_errors.RestrictViolation, pg_errors.ForeignKeyViolation):
            raise ApiError(409, f"站房类型 {code} 已被引用，编码不能改", "conflict") from None
        return _get(c, v.get("code", code))


def _set_status(request: Request, code: str, status: str) -> dict:
    with A.pool.connection() as c:
        _scope(c, request, True)
        with c.transaction():
            c.execute("SELECT pg_advisory_xact_lock(hashtext('station_type.status'))")   # 启用 / 停用整体串行，避免两人同时停用不同类型时互锁
            r = c.execute("SELECT status FROM station_type WHERE code = %s FOR UPDATE", (code,)).fetchone()
            if r is None:
                raise ApiError(404, "station type not found", "not_found")
            if r[0] != status:
                if status == "disabled":
                    n = c.execute("SELECT count(*) FROM station_type WHERE status = 'active' AND code <> %s", (code,)).fetchone()[0]
                    if n == 0:
                        raise ApiError(409, "至少保留一个启用的站房类型", "last_active")
                c.execute("UPDATE station_type SET status = %s, updated_at = now() WHERE code = %s", (status, code))
                audit(c, request, f"station_type.{'enable' if status == 'active' else 'disable'}", "station_type", None, {"code": code})
        return _get(c, code)


@router.post("/api/admin/station-types/{code}/enable", tags=[T.MODELS], response_model=StationTypeOut, summary="启用站房类型",
             responses=_errs((404, "类型不存在")), openapi_extra=_doc(True))
def station_type_enable(code: Annotated[str, Path(description="类型编码")], request: Request):
    """启用；已启用时原样返回。记审计 station_type.enable。"""
    return _set_status(request, code, "active")


@router.post("/api/admin/station-types/{code}/disable", tags=[T.MODELS], response_model=StationTypeOut, summary="停用站房类型",
             responses=_errs((404, "类型不存在"), (409, "这是最后一个启用的类型")), openapi_extra=_doc(True))
def station_type_disable(code: Annotated[str, Path(description="类型编码")], request: Request):
    """停用：新报备选不到，已有项目和报备单的名称照常显示，项目筛选里仍能筛。至少保留一个启用的。记审计 station_type.disable。"""
    return _set_status(request, code, "disabled")
