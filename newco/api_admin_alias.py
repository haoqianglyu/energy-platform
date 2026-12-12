"""P2-11a 设备别名（第二期 AI 问询，规划 phase2-model-ai.md 2.4 节）。整组接口由 AI_CHAT=1 打开，默认关（关时 404）。

GET    /api/admin/projects/{id}/devices/{device_id}/aliases              一台设备的别名（手工 + 学来的，不分页）
POST   /api/admin/projects/{id}/devices/{device_id}/aliases              加一个手工别名
DELETE /api/admin/projects/{id}/devices/{device_id}/aliases/{alias_id}   删一个别名（学来的也能删）

权限同项目设备配置（api_admin_devcfg.py）：P.require_admin_scope("devices", write)，平台管理员全部项目、代理商管理员本代理商名下项目
（看不到的项目和不属于该项目的设备按不存在 404）；客户侧四个角色和 AI 巡检账号一律 403，演示账号写 403。
别名只给 AI 找设备用，不进网关配置：YAML 管理的设备、已移出的设备也能加（不像设备配置那样 409）。
同一台设备下按归一后的值唯一（规则见 newco/devalias.py），重名 409 already_exists；每台设备最多 MAX_MANUAL 个手工别名，超了 409 limit_reached。
审计 device_alias.create / device_alias.delete，内部类（不进客户可见的操作日志，同 device_config.*）。
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Request
from psycopg import errors as pg_errors
from pydantic import BaseModel, ConfigDict, Field

from . import api as A
from . import authz, devalias
from .api_admin_devcfg import _station
from .apidoc import T, perm
from .audit import audit
from .errors import ApiError

FEATURE = "devices"
router = APIRouter()
RATE = "无单独限流（走全局会话鉴权）。"
ALIAS_LOCK = 7205   # pg_advisory_xact_lock(7205, device_id)：同一台设备的别名写排队（数上限不会并发超）；
#                     命名空间同 api_brand.BRAND_LOCK（7204）
BASE = "/api/admin/projects/{station_id}/devices/{device_id}/aliases"
StationId = Annotated[int, Path(description="项目（站）id")]
DeviceId = Annotated[int, Path(description="设备（device.id），必须属于该项目")]


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


def _doc(write: bool = False) -> dict:
    return {**perm.admin(FEATURE, write), "x-rate-limit": RATE}


def _errs(*extra: tuple[int, str]) -> dict:
    out = {401: {"description": "未登录或会话过期"},
           403: {"description": "客户侧账号（只给平台和代理商管理员），或没有「设备台账」写能力（演示账号）"},
           404: {"description": "功能未开启（AI_CHAT）、项目不存在 / 不在管辖范围，或设备不属于该项目"}}
    out.update({c: {"description": d} for c, d in extra})
    return out


def _scope(c, request, write: bool = False) -> authz.AdminScope:
    if not devalias.enabled():
        raise ApiError(404, "AI 问询未开启", "not_found")
    sc = authz.principal(c, request).require_admin_scope(FEATURE, write)
    if sc.kind not in ("platform", "agent"):
        raise ApiError(403, "设备别名只给平台和代理商管理员", "forbidden")
    return sc


def _device(c, sc, station_id: int, device_id: int) -> tuple:
    _station(c, sc, station_id)
    r = c.execute("SELECT id, code FROM device WHERE id = %s AND station_id = %s", (device_id, station_id)).fetchone()
    if not r:
        raise ApiError(404, "本项目没有这台设备", "not_found")
    return r


# ---------- 模型 ----------
_ALIAS = {"id": 12, "alias": "1号冷机", "source": "manual", "created_at": "2026-12-10T10:00:00+08:00"}
COLS = ("id", "alias", "source", "created_at")


class DeviceAliasOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_ALIAS]})
    id: int = _F("别名 id")
    alias: str = _F("别名原文（去了首尾空白）")
    source: Literal["manual", "learned"] = _F("manual = 管理平台手工加；learned = 问答里用户点选候选后学来的（界面标「学习」，可删）")
    created_at: datetime = _F("添加时间")


class DeviceAliasesOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"device_id": 101, "items": [_ALIAS]}]})
    device_id: int = _F("设备（device.id）")
    items: list[DeviceAliasOut] = _F("这台设备的全部别名，按添加时间（不分页）")


class DeviceAliasCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"alias": "1号冷机"}]})
    alias: str = _F(f"别名：去首尾空白后 1–{devalias.MAX_LEN} 个字，不能含控制字符；同一台设备下全角 / 半角、ASCII 大小写、首尾空格不同的算重名",
                    max_length=200)


def _clean(alias: str) -> str:
    """在鉴权之后再校验内容（客户侧、开关关着时不管请求体对不对都先按 403 / 404 拒）。"""
    try:
        return devalias.clean(alias)
    except ValueError as e:
        raise ApiError(422, [{"loc": ["body", "alias"], "msg": str(e), "type": "value_error"}], "validation_failed") from None


def _list(c, device_id: int) -> list[dict]:
    return [dict(zip(COLS, r)) for r in c.execute(
        "SELECT id, alias, source, created_at FROM device_alias WHERE device_id = %s ORDER BY created_at, id", (device_id,)).fetchall()]


# ---------- 接口 ----------
@router.get(BASE, tags=[T.DEVICES], response_model=DeviceAliasesOut, summary="设备别名", responses=_errs(), openapi_extra=_doc())
def alias_list(station_id: StationId, device_id: DeviceId, request: Request):
    """一台设备的别名（手工加的和问答里学来的），AI 问询找设备时和名称、位号一起比对。"""
    with A.pool.connection() as c:
        sc = _scope(c, request)
        _device(c, sc, station_id, device_id)
        return {"device_id": device_id, "items": _list(c, device_id)}


@router.post(BASE, status_code=201, tags=[T.DEVICES], response_model=DeviceAliasOut, summary="加设备别名", openapi_extra=_doc(True),
             responses=_errs((409, "同一台设备下归一后重名（already_exists），或手工别名已达上限（limit_reached）"),
                             (422, "别名去首尾空白后为空、超过 40 个字或含控制字符（validation_failed）")))
def alias_create(station_id: StationId, device_id: DeviceId, body: DeviceAliasCreate, request: Request):
    """加一个手工别名（source = manual）。审计 device_alias.create。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        with c.transaction():
            _, code = _device(c, sc, station_id, device_id)
            alias = _clean(body.alias)
            c.execute("SELECT pg_advisory_xact_lock(%s, %s)", (ALIAS_LOCK, device_id))
            key = devalias.norm(alias)
            dup = c.execute("SELECT alias FROM device_alias WHERE device_id = %s AND alias_norm = %s", (device_id, key)).fetchone()
            if dup:
                raise ApiError(409, f"这台设备已有别名「{dup[0]}」，和「{alias}」算同一个", "already_exists")
            n = c.execute("SELECT count(*) FROM device_alias WHERE device_id = %s AND source = 'manual'", (device_id,)).fetchone()[0]
            if n >= devalias.MAX_MANUAL:
                raise ApiError(409, f"每台设备最多 {devalias.MAX_MANUAL} 个手工别名，先删掉不用的", "limit_reached")
            try:
                with c.transaction():
                    r = c.execute("INSERT INTO device_alias (device_id, alias, source, created_by) VALUES (%s, %s, 'manual', %s) "
                                  "RETURNING id, alias, source, created_at",
                                  (device_id, alias, (getattr(request.state, "user", None) or {}).get("id"))).fetchone()
            except pg_errors.UniqueViolation:   # 学来的别名不拿这把锁（P2-12b 由问答写），撞上时按重名报
                raise ApiError(409, f"这台设备已有和「{alias}」同名的别名", "already_exists") from None
            out = dict(zip(COLS, r))
            audit(c, request, "device_alias.create", "device", device_id,
                  {"alias_id": out["id"], "code": code, "alias": out["alias"], "source": "manual"}, station_id=station_id)
        return out


@router.delete(BASE + "/{alias_id}", tags=[T.DEVICES], response_model=DeviceAliasOut, summary="删设备别名", openapi_extra=_doc(True),
               responses=_errs())
def alias_delete(station_id: StationId, device_id: DeviceId, alias_id: Annotated[int, Path(description="别名 id")], request: Request):
    """删一个别名（手工的、学来的都能删）；返回删掉的那条。不属于这台设备的别名 404。审计 device_alias.delete。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        with c.transaction():
            _, code = _device(c, sc, station_id, device_id)
            r = c.execute("DELETE FROM device_alias WHERE id = %s AND device_id = %s RETURNING id, alias, source, created_at",
                          (alias_id, device_id)).fetchone()
            if not r:
                raise ApiError(404, "这台设备没有这个别名", "not_found")
            out = dict(zip(COLS, r))
            audit(c, request, "device_alias.delete", "device", device_id,
                  {"alias_id": alias_id, "code": code, "alias": out["alias"], "source": out["source"]}, station_id=station_id)
        return out
