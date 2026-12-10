"""P1-13a 用电分类：只读接口（规划 3.5 条目 8；写接口在 api_admin_energy_write.py，P1-13b）。整组接口由 ENERGY_CONFIG=1 打开，默认关（关时 404）。

GET /api/admin/energy-categories                 用电大类字典，带平台预置细分（字典，不分页）
GET /api/admin/projects/{id}/energy-meters       项目用电配置：项目所有电表（含已移出的）和各自的总表 / 大类 / 细分 / 区域 / 计量对象
GET /api/admin/projects/{id}/areas               项目区域（不分页，前端按 parent_id 拼树）

权限同项目设备配置的读：P.require_admin_scope("devices", False)，只给平台管理员和代理商管理员（代理商限本代理商名下项目，
看不到的项目按不存在 404）；客户侧一律 403。字典给平台管理员全部、代理商管理员只看启用的。
看板的总表口径（energy_meter.is_total，newco/api.py 的 IS_TOTAL）不受这个开关影响。
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Path, Request
from pydantic import BaseModel, ConfigDict, Field

from . import api as A
from . import authz
from .api_admin_devcfg import _station
from .apidoc import T, perm
from .errors import ApiError

FEATURE = "devices"
router = APIRouter()
RATE = "无单独限流（走全局会话鉴权）。"


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


def _doc() -> dict:
    return {**perm.admin(FEATURE, False), "x-rate-limit": RATE}


def _errs(*extra: tuple[int, str]) -> dict:
    out = {401: {"description": "未登录或会话过期"}, 403: {"description": "客户侧账号（只给平台和代理商管理员）"},
           404: {"description": "功能未开启（ENERGY_CONFIG）或项目不存在 / 不在管辖范围"}}
    out.update({c: {"description": d} for c, d in extra})
    return out


def enabled() -> bool:
    return os.environ.get("ENERGY_CONFIG", "0") == "1"


def _scope(c, request, write: bool = False) -> authz.AdminScope:
    if not enabled():
        raise ApiError(404, "用电分类未开启", "not_found")
    sc = authz.principal(c, request).require_admin_scope(FEATURE, write)
    if sc.kind not in ("platform", "agent"):
        raise ApiError(403, "用电分类只给平台和代理商管理员", "forbidden")
    return sc


# ---------- 模型 ----------
_SUB = {"id": 1, "name": "主机", "std_code": None}
_CAT = {"code": "hvac", "name": "暖通空调", "std_code": None, "sort": 10, "status": "active", "subitems": [_SUB]}
_METER = {"device_id": 101, "code": "meter-ch1", "name": "CH-1 电表", "status": "active", "configured": True, "is_total": False,
          "category_code": "hvac", "category_name": "暖通空调", "category_status": "active", "subitem_id": 1, "subitem_name": "主机",
          "area_id": None, "measures_device_id": 88, "max_kw": None, "updated_at": "2026-12-09T10:00:00+08:00"}
_AREA = {"id": 3, "parent_id": None, "name": "一车间", "kind": "workshop"}


class EnergySubitemOut(BaseModel):
    id: int = _F("细分 id")
    name: str = _F("名称")
    std_code: str | None = _F("细分的分项编码（可空）")


class EnergyCategoryOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_CAT]})
    code: str = _F("大类编码")
    name: str = _F("显示名")
    std_code: str | None = _F("分项编码（对接能耗平台用，可空，不参与计算）")
    sort: int = _F("排序（小的在前）")
    status: str = _F("active / disabled")
    subitems: list[EnergySubitemOut] = _F("平台预置细分（项目自建的细分不在这里）")


class EnergyCategoriesOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [_CAT]}]})
    items: list[EnergyCategoryOut] = _F("用电大类，按排序、编码（字典，不分页）")


class EnergyMeterOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_METER]})
    device_id: int = _F("电表（device.id）")
    code: str = _F("位号")
    name: str = _F("名称")
    status: str = _F("active / retired（已移出的电表也列出，配置保留）")
    configured: bool = _F("有没有用电配置行；false 时下面各项都是缺省值（分表、未归类）")
    is_total: bool = _F("是不是总表（总表没有大类和细分）")
    category_code: str | None = _F("用电大类；分表为空 = 未归类")
    category_name: str | None = _F("大类显示名（大类停用后照样给出，代理商的字典里看不到停用的大类）")
    category_status: str | None = _F("大类状态 active / disabled：大类停用后已配置的电表保留原大类，界面标「已停用」；新配置不能再选它")
    subitem_id: int | None = _F("细分 id（平台预置或本项目自建）")
    subitem_name: str | None = _F("细分名称")
    area_id: int | None = _F("所在区域（device.area_id）")
    measures_device_id: int | None = _F("计量对象：这块表量的是哪台设备")
    max_kw: float | None = _F("这一路的最大功率（kW），识别读数跳变用")
    updated_at: datetime | None = _F("用电配置最后修改时间")


class EnergyMetersOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"station_id": 7, "items": [_METER]}]})
    station_id: int = _F("项目（站）id")
    items: list[EnergyMeterOut] = _F("项目的全部电表，按位号（一个项目一次取全，不分页）")


class EnergyAreaOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_AREA]})
    id: int = _F("区域 id")
    parent_id: int | None = _F("上级区域（同项目）")
    name: str = _F("名称")
    kind: str = _F("building / floor / workshop / room / other")


class EnergyAreasOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"station_id": 7, "items": [_AREA]}]})
    station_id: int = _F("项目（站）id")
    items: list[EnergyAreaOut] = _F("项目的全部区域，按上级、名称（不分页）")


# ---------- 接口 ----------
@router.get("/api/admin/energy-categories", tags=[T.DEVICES], response_model=EnergyCategoriesOut, summary="用电大类字典",
            responses=_errs(), openapi_extra=_doc())
def energy_categories_list(request: Request):
    """用电大类和平台预置细分。平台管理员看全部（含停用）；代理商管理员只看启用的。"""
    with A.pool.connection() as c:
        sc = _scope(c, request)
        cats = c.execute("SELECT code, name, std_code, sort, status FROM energy_category "
                         + ("" if sc.kind == "platform" else "WHERE status = 'active' ") + "ORDER BY sort, code").fetchall()
        subs: dict[str, list] = {}
        for cat, sid, name, std in c.execute("SELECT category_code, id, name, std_code FROM energy_subitem "
                                             "WHERE station_id IS NULL ORDER BY id").fetchall():
            subs.setdefault(cat, []).append({"id": sid, "name": name, "std_code": std})
    return {"items": [{"code": r[0], "name": r[1], "std_code": r[2], "sort": r[3], "status": r[4], "subitems": subs.get(r[0], [])}
                      for r in cats]}


@router.get("/api/admin/projects/{station_id}/energy-meters", tags=[T.DEVICES], response_model=EnergyMetersOut,
            summary="项目用电配置", responses=_errs(), openapi_extra=_doc())
def project_energy_meters(station_id: Annotated[int, Path(description="项目（站）id")], request: Request):
    """项目的全部电表（device.kind = meter，含 YAML 管理的和已移出的）和各自的用电配置；没有配置行的按分表、未归类给出。"""
    with A.pool.connection() as c:
        sc = _scope(c, request)
        _station(c, sc, station_id)
        return {"station_id": station_id, "items": meters(c, station_id)}


METER_KEYS = ("device_id", "code", "name", "status", "configured", "is_total", "category_code", "category_name", "category_status",
              "subitem_id", "subitem_name", "area_id", "measures_device_id", "max_kw", "updated_at")


def meters(c, station_id: int, device_id: int | None = None) -> list[dict]:
    """项目的电表和用电配置（写接口返回同样的形状）；给了 device_id 只取这一块。"""
    rows = c.execute(
        "SELECT d.id, d.code, d.name, d.status, em.device_id IS NOT NULL, coalesce(em.is_total, false), em.category_code, cat.name, "
        "  cat.status, em.subitem_id, sub.name, d.area_id, d.measures_device_id, em.max_kw::float, em.updated_at "
        "FROM device d LEFT JOIN energy_meter em ON em.device_id = d.id LEFT JOIN energy_category cat ON cat.code = em.category_code "
        "LEFT JOIN energy_subitem sub ON sub.id = em.subitem_id "
        "WHERE d.station_id = %s AND d.kind = 'meter' AND (%s::bigint IS NULL OR d.id = %s) ORDER BY d.code",
        (station_id, device_id, device_id)).fetchall()
    return [dict(zip(METER_KEYS, r)) for r in rows]


@router.get("/api/admin/projects/{station_id}/areas", tags=[T.DEVICES], response_model=EnergyAreasOut,
            summary="项目区域", responses=_errs(), openapi_extra=_doc())
def project_areas(station_id: Annotated[int, Path(description="项目（站）id")], request: Request):
    """项目里的区域（楼栋 / 楼层 / 车间 / 房间），平铺返回，前端按 parent_id 拼树。"""
    with A.pool.connection() as c:
        sc = _scope(c, request)
        _station(c, sc, station_id)
        rows = c.execute("SELECT id, parent_id, name, kind FROM station_area WHERE station_id = %s "
                         "ORDER BY parent_id NULLS FIRST, name, id", (station_id,)).fetchall()
    return {"station_id": station_id, "items": [dict(zip(("id", "parent_id", "name", "kind"), r)) for r in rows]}
