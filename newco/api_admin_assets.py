"""设备库接口（设备与告警管理计划第 3 段，§2.2、§3.1–3.4、§6.2 第二行）。能力表 ADMIN_CAPS["registry"]：
平台管理员写全部（录入、导入、分配、收回、报修、修好、报废）；服务商管理员只看分配给本服务商的设备，
写只限本服务商名下、未安装的设备报修 / 修好（受限在接口里判）；客户侧四个角色 403。
配入 / 移出 / 更换 / 登记客户设备在第 7 段（项目设备配置）。

GET  /api/admin/assets                   设备列表（筛选：状态含计算出的 online / offline、类别、品牌、型号、服务商、批次、SN）
GET  /api/admin/assets/{id}              设备详情 + 履历
POST /api/admin/assets                   单台录入（平台）→ 在库
POST /api/admin/assets/import            批量导入（平台；dry_run 先出报告；单事务，全成或全不写；≤ 2000 行）
POST /api/admin/assets/allocate          分配给服务商（平台；只限在库）
POST /api/admin/assets/recall            收回（平台；只限已分配、未安装）
POST /api/admin/assets/{id}/repair       报修（平台；服务商限本服务商名下未安装的）
POST /api/admin/assets/{id}/return       修好（有服务商 → 已分配，没有 → 在库）
POST /api/admin/assets/{id}/scrap        报废（平台；终态；要填原因并输入 SN 确认；已安装的要先移出）
"""
from __future__ import annotations

import datetime as dt
import os
import re
import uuid
from typing import Annotated

from fastapi import APIRouter, Path, Query, Request
from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints

from . import api as A
from . import authz, codes, listing, model_vis
from .api_admin_models import spec_enabled
from .apidoc import T, perm
from .audit import audit
from .errors import ApiError, db_msg

router = APIRouter()
FEATURE = "registry"
RATE = "无单独限流（走全局会话鉴权）。"
MAX_IMPORT = 2000
# 「在线」口径（§2.2，暂定按 Fable）：已安装且最近数据距今 < max(窗口, 3 × 该设备测点最大采集周期)；网关看最近一批的接收时间。
ONLINE_WINDOW_S = int(os.environ.get("REGISTRY_ONLINE_WINDOW_S", "300"))
STATUSES = ("in_stock", "allocated", "installed", "repair", "scrapped")
STATUS_NAMES = {"in_stock": "在库", "allocated": "已分配", "installed": "已安装", "repair": "维修中", "scrapped": "已报废"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HW_KEYS = ("mac", "dev_eui", "rpi_serial")
HwValue = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


def _doc(write: bool = False) -> dict:
    return {**perm.admin(FEATURE, write), "x-rate-limit": RATE}


def _errs(*extra: tuple[int, str]) -> dict:
    out = {401: {"description": "未登录或会话过期"},
           403: {"description": "没有「设备库」能力（客户侧四个角色）；录入 / 导入 / 分配 / 收回 / 报废只给平台管理员；"
                                "服务商只能动本服务商名下的设备"}}
    out.update({c: {"description": d} for c, d in extra})
    return out


# ---------- 模型 ----------
_ASSET_EX = {"id": 12, "asset_code": "KD-EM-7Q3K9D", "sn": "2311050123", "sn_source": "vendor", "ownership": "platform",
             "status": "allocated", "status_name": "已分配", "online": None, "last_data_at": None,
             "model": {"id": 3, "model_no": "DTSU666", "name": "三相导轨电表"}, "category": {"code": "power_meter", "name": "电表"},
             "brand": {"id": 1, "name": "正泰"}, "agent": {"id": 2, "name": "无锡示例代理"}, "project": None,
             "device_id": None, "gateway_id": None, "hw": {}, "mfg_date": "2026-09-01", "warranty_until": "2028-09-01",
             "batch_id": 4, "note": "", "created_at": "2026-11-16T10:00:00+08:00", "updated_at": "2026-11-16T10:05:00+08:00"}


class AssetOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_ASSET_EX]})
    id: int = _F("资产 id")
    asset_code: str = _F("平台资产编码 KD-<类别前缀>-<6 位>，终身不变")
    sn: str = _F("序列号（同一型号内唯一）")
    sn_source: str = _F("vendor 铭牌 / platform 铭牌看不清用资产编码代替 / legacy 回填生成")
    ownership: str = _F("platform 我们卖的硬件 / customer 客户原有设备")
    status: str = _F("in_stock / allocated / installed / repair / scrapped")
    status_name: str = _F("状态中文名")
    online: bool | None = _F("运行状态：已安装且有测点（或是网关）才有值（true 在线 / false 离线），其余为 null")
    last_data_at: str | None = _F("最近数据时间（已安装才有）")
    model: dict = _F("型号 {id, model_no, name}")
    spec: dict | None = _F("规格 {id, model_no}（开关 MODEL_SPEC 开时才有；台账没记规格为 null）", default=None)
    category: dict = _F("类别 {code, name}")
    brand: dict = _F("品牌 {id, name}")
    agent: dict | None = _F("归属服务商 {id, name}；在库为 null")
    project: dict | None = _F("已安装时所在项目 {id, code, name}")
    device_id: int | None = _F("已安装时项目里的设备行 id")
    gateway_id: str | None = _F("网关类资产对应的网关 id")
    hw: dict = _F("硬件身份：mac / dev_eui / rpi_serial")
    mfg_date: str | None = _F("出厂日期")
    warranty_until: str | None = _F("质保到期")
    batch_id: int | None = _F("导入批次 id")
    note: str = _F("备注")
    created_at: str = _F("登记时间")
    updated_at: str = _F("最后修改时间")


class AssetsOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [_ASSET_EX], "page": 1, "page_size": 20, "total": 1,
                                                              "facets": {"status": {"installed": 1}}}]})
    items: list[AssetOut] = _F("设备（本页）")
    page: int = _F("当前页码，从 1 开始")
    page_size: int = _F("每页条数")
    total: int = _F("筛选后的总数（精确；翻到超出末尾时照样是真实总数）")
    facets: dict[str, dict[str, int]] | None = Field(None, description="只在请求带 facets 时出现：维度 → 取值 → 条数")


class EventOut(BaseModel):
    id: int = _F("履历 id")
    at: str = _F("时间")
    actor: str | None = _F("操作人显示名；回填为 null")
    action: str = _F("create / import / backfill / allocate / recall / transfer（随项目换服务商）/ install / remove / replace / repair / return / scrap / register")
    from_status: str | None = _F("前状态")
    to_status: str = _F("后状态")
    agent_id: int | None = _F("当时的服务商（服务商管理员看时，别家的显示为 null）")
    station_id: int | None = _F("当时的项目")
    detail: dict = _F("详情")


class AssetDetailOut(AssetOut):
    model_config = ConfigDict(json_schema_extra={"examples": [{**_ASSET_EX, "events": [
        {"id": 31, "at": "2026-11-16T10:05:00+08:00", "actor": "平台管理员", "action": "allocate", "from_status": "in_stock",
         "to_status": "allocated", "agent_id": 2, "station_id": None, "detail": {}}]}]})
    events: list[EventOut] = _F("最近 20 条履历，新的在前")
    events_next_cursor: str | None = _F("更早的履历：把它作为 cursor 传给 GET /api/admin/assets/{id}/events；null = 没有更多")


class EventPageOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [
        {"id": 31, "at": "2026-11-16T10:05:00+08:00", "actor": "平台管理员", "action": "allocate", "from_status": "in_stock",
         "to_status": "allocated", "agent_id": 2, "station_id": None, "detail": {}}], "page_size": 20, "next_cursor": None}]})
    items: list[EventOut] = _F("本页履历")
    page_size: int = _F("每页条数")
    next_cursor: str | None = _F("下一页游标，原样传回；null = 没有下一页")


class AssetBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [
        {"model_id": 3, "sn": "2311050123", "mfg_date": "2026-09-01", "warranty_until": "2028-09-01", "hw": {}, "note": ""}]})
    model_id: int = _F("型号 id（必须是已启用型号）")
    sn: str | None = _F("序列号；铭牌看不清就留空，用资产编码代替（sn_source = platform）", default=None, max_length=80)
    mfg_date: str | None = _F("出厂日期 YYYY-MM-DD", default=None)
    warranty_until: str | None = _F("质保到期 YYYY-MM-DD", default=None)
    hw: dict[str, HwValue] = _F("硬件身份：mac / dev_eui / rpi_serial（每项 ≤ 64 字）", default_factory=dict, max_length=len(HW_KEYS))
    note: str = _F("备注", default="", max_length=200)


class ImportRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str = _F("类别编码", max_length=40)
    brand: str = _F("品牌（编码、名称或别名都认）", max_length=80)
    model: str = _F("型号号", max_length=80)
    sn: str = _F("序列号", max_length=80)
    mfg_date: str | None = _F("出厂日期 YYYY-MM-DD", default=None)
    warranty_until: str | None = _F("质保到期 YYYY-MM-DD", default=None)
    mac: str | None = _F("MAC", default=None, max_length=40)
    dev_eui: str | None = _F("LoRa DevEUI", default=None, max_length=40)
    note: str = _F("备注", default="", max_length=200)


class ImportBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{
        "dry_run": True, "filename": "11月到货.xlsx",
        "rows": [{"category": "power_meter", "brand": "正泰", "model": "DTSU666", "sn": "2311050123", "mfg_date": "2026-09-01"}]}]})
    dry_run: StrictBool = _F("true = 只校验出报告；false = 真导入（有任一行错误就整批不写，422）")
    filename: str = _F("原文件名（记入批次）", default="", max_length=200)
    rows: list[ImportRow] = _F("前端解析好的行（Excel / CSV 不上传）", min_length=1, max_length=MAX_IMPORT)


class ImportError_(BaseModel):
    row: int = _F("行号（从 1 开始，不含表头）")
    field: str = _F("出错的列")
    message: str = _F("原因")


class ImportOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [
        {"dry_run": True, "total": 3, "valid": 2, "errors": [{"row": 2, "field": "sn", "message": "SN 在库里已存在"}],
         "batch_id": None, "created": 0}]})
    dry_run: bool = _F("是否只校验")
    total: int = _F("总行数")
    valid: int = _F("没有错误的行数")
    errors: list[ImportError_] = _F("逐行错误")
    batch_id: int | None = _F("真导入成功时的批次 id")
    created: int = _F("新建的设备数")


class AllocateBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"asset_ids": [12, 13], "agent_id": 2, "confirm": True}]})
    asset_ids: list[int] = _F("要分配的设备（都必须是在库的平台硬件）", min_length=1, max_length=500)
    agent_id: int = _F("目标服务商 id")
    confirm: StrictBool = _F("必须为 true")


class RecallBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"asset_ids": [12], "confirm": True}]})
    asset_ids: list[int] = _F("要收回的设备（都必须是已分配、未安装的）", min_length=1, max_length=500)
    confirm: StrictBool = _F("必须为 true")


class NoteBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"note": "485 口不通，返厂"}]})
    note: str = _F("说明（写进履历）", default="", max_length=200)


class ScrapBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"reason": "雷击烧毁", "confirm_sn": "2311050123"}]})
    reason: str = _F("报废原因（必填）", min_length=1, max_length=200)
    confirm_sn: str = _F("输入这台设备的 SN（或资产编码）确认", max_length=80)


class BatchOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"changed": 2, "asset_ids": [12, 13]}]})
    changed: int = _F("改了几台")
    asset_ids: list[int] = _F("改动的设备")


# ---------- 公共 ----------
def _iso(t):
    return t.isoformat() if t is not None else None


def _scope(c, request, write=False) -> authz.AdminScope:
    return authz.principal(c, request).require_admin_scope(FEATURE, write)


def _platform(c, request) -> authz.AdminScope:
    sc = _scope(c, request, True)
    if sc.kind != "platform":
        raise ApiError(403, "只有平台管理员能做这一步（录入 / 导入 / 分配 / 收回 / 报废）", "forbidden")
    return sc


def _vis(sc, cond: list, args: dict):
    if sc.kind != "platform":
        cond.append("a.agent_id = ANY(%(agents)s)")
        args["agents"] = list(sc.agent_ids)


ASSET_SQL = """
SELECT a.id, a.asset_code, a.sn, a.sn_source, a.ownership, a.status, m.id, m.model_no, m.name, c.code, c.name, b.id, b.name,
       ag.id, ag.name, s.id, s.code, s.name, a.device_id, a.gateway_id, a.hw, a.mfg_date, a.warranty_until, a.batch_id, a.note,
       a.created_at, a.updated_at, coalesce(dl.t, gl.t) AS last_t,
       CASE WHEN a.status <> 'installed' THEN NULL
            WHEN a.gateway_id IS NULL AND coalesce(dl.n, 0) = 0 THEN NULL   -- 没有测点的设备（如电源）：无从判断
            ELSE coalesce(now() - coalesce(dl.t, gl.t) < make_interval(secs => greatest(%(win)s, 3 * coalesce(dl.iv, 0))), false)
       END AS online, b.code
FROM device_asset a
JOIN device_model m ON m.id = a.model_id JOIN device_category c ON c.code = m.category_code JOIN device_brand b ON b.id = m.brand_id
LEFT JOIN agent ag ON ag.id = a.agent_id LEFT JOIN station s ON s.id = a.station_id
LEFT JOIN LATERAL (SELECT max(lt.time) AS t, max(p.expected_interval_s) AS iv, count(p.id) AS n FROM point p
    LEFT JOIN LATERAL (SELECT x.time FROM telemetry x WHERE x.point_id = p.id AND x.time > now() - interval '7 days'
                       ORDER BY x.time DESC LIMIT 1) lt ON true
    WHERE a.status = 'installed' AND p.device_id = a.device_id) dl ON true
LEFT JOIN LATERAL (SELECT max(ib.ts_recv) AS t FROM ingest_batch ib
    WHERE a.status = 'installed' AND ib.gateway_id = a.gateway_id AND ib.ts_recv > now() - interval '30 days') gl ON true
"""



def _asset_sql() -> str:
    """开关 MODEL_SPEC 开时多带台账记的规格（r[30]、r[31]）；关时和以前一样（老库可能还没有 model_spec 表）。"""
    if not spec_enabled():
        return ASSET_SQL
    return (ASSET_SQL.replace("b.code\nFROM device_asset a", "b.code, ms.id, ms.model_no\nFROM device_asset a", 1)
            .replace("LEFT JOIN station s ON s.id = a.station_id\n", "LEFT JOIN station s ON s.id = a.station_id\n"
                     "LEFT JOIN model_spec ms ON ms.id = a.spec_id\n", 1))


def _row(r) -> dict:
    return {"id": r[0], "asset_code": r[1], "sn": r[2], "sn_source": r[3], "ownership": r[4], "status": r[5],
            "status_name": STATUS_NAMES[r[5]], "model": {"id": r[6], "model_no": r[7], "name": r[8]},
            "category": {"code": r[9], "name": r[10]}, "brand": {"id": r[11], "name": r[12], "code": r[29]},
            "agent": {"id": r[13], "name": r[14]} if r[13] else None,
            "project": {"id": r[15], "code": r[16], "name": r[17]} if r[15] else None,
            "device_id": r[18], "gateway_id": r[19], "hw": r[20] or {}, "mfg_date": _iso(r[21]), "warranty_until": _iso(r[22]),
            "batch_id": r[23], "note": r[24], "created_at": _iso(r[25]), "updated_at": _iso(r[26]),
            "last_data_at": _iso(r[27]), "online": r[28],
            # 这台硬件是哪个规格（开关 MODEL_SPEC 开时才有这个键；没记规格的老台账为 null）
            **({"spec": {"id": r[30], "model_no": r[31]} if r[30] else None} if len(r) > 31 else {})}


def _get(c, sc, aid: int, lock: bool = False) -> dict:
    """读一台（带范围）。lock = 先锁行再读。范围外和不存在一样 404（不泄露别家设备是否存在）。"""
    cond, args = ["a.id = %(id)s"], {"id": aid, "win": ONLINE_WINDOW_S}
    _vis(sc, cond, args)
    if lock:   # 先按范围锁（Codex 建议）：别家的行不参与锁等待
        c.execute("SELECT 1 FROM device_asset a WHERE " + " AND ".join(cond) + " FOR UPDATE", args)
    r = c.execute(_asset_sql() + " WHERE " + " AND ".join(cond), args).fetchone()
    if not r:
        raise ApiError(404, "asset not found", "not_found")
    return _row(r)


def _event(c, P, a: dict, action: str, to: str, detail: dict | None = None):
    """写一条履历。a 是动作前的设备（_get 的结果；新建时只有 id）。"""
    c.execute("INSERT INTO device_asset_event (asset_id, actor_id, action, from_status, to_status, agent_id, station_id, device_id, detail) "
              "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
              (a["id"], P.user["id"], action, a.get("status"), to, (a.get("agent") or {}).get("id"),
               (a.get("project") or {}).get("id"), a.get("device_id"), Jsonb(detail or {})))


def _date(v: str | None, field: str):
    if v in (None, ""):
        return None
    if not DATE_RE.match(v):
        raise ValueError(f"{field}: 日期格式要 YYYY-MM-DD")
    try:
        return dt.date.fromisoformat(v)
    except ValueError:
        raise ValueError(f"{field}: 不是有效日期") from None


def _guard_db(fn):
    try:
        return fn()
    except pg_errors.CheckViolation as e:
        raise ApiError(409, db_msg(e), "state_changed") from None
    except pg_errors.UniqueViolation as e:
        raise ApiError(409, UNIQUE_MSG.get(e.diag.constraint_name or "", f"和已有记录冲突（{e.diag.constraint_name}）"),
                       "already_exists") from None


UNIQUE_MSG = {"device_asset_model_id_sn_key": "同一型号下这个 SN 已登记过",
              "device_asset_asset_code_key": "资产编码撞号，请重试",
              "device_asset_device_key": "这个项目设备已绑定了另一台资产", "device_asset_gateway_key": "这个网关已绑定了另一台资产",
              "device_asset_id_key": "这台资产已绑定到另一个项目设备", "gateway_asset_id_key": "这台资产已绑定到另一个网关"}


# ---------- 读 ----------
ASSET_FROM = ("device_asset a JOIN device_model m ON m.id = a.model_id JOIN device_category c ON c.code = m.category_code "
              "JOIN device_brand b ON b.id = m.brand_id")
# 在线 / 离线筛选：在线是算出来的，只能把整段 ASSET_SQL 包一层再筛；前面补几列不重名的排序列。
_ONLINE_SQL = ASSET_SQL.replace("SELECT ", "SELECT a.id AS _aid, a.created_at AS _created_at, a.asset_code AS _asset_code, "
                                "a.sn AS _sn, a.warranty_until AS _warranty_until, ", 1)
_SORT_COLS = (("asset_code", "str"), ("sn", "str"), ("warranty_until", "str"))
ASSET_SORT_DEFAULT = "-created_at"
ASSET_FACETS = ("status", "category")


def _asset_sorts(pre: str, idcol: str) -> listing.Sorts:
    """pre = 列前缀（"a." 直接查；"x._" 在线筛选的外层）。warranty_until 可空，空值排在最后，再按 id 定序。"""
    out: listing.Sorts = {"-created_at": (listing.SortKey(f"{pre}created_at", True, "time"), listing.SortKey(idcol, True))}
    for name, kind in _SORT_COLS:
        expr = f"{pre}{name}"
        for desc in (False, True):
            e = f"({expr} IS NULL), {expr}" if name == "warranty_until" else expr
            out[("-" if desc else "") + name] = (listing.SortKey(e, desc, kind), listing.SortKey(idcol, desc))
    return out


ASSET_SORTS = _asset_sorts("a.", "a.id")
ASSET_SORTS_ONLINE = _asset_sorts("x._", "x._aid")


@router.get("/api/admin/assets", tags=[T.ASSETS], response_model=AssetsOut, response_model_exclude_unset=True,   # spec 只在开关开时出现
            summary="设备库列表", responses=_errs((400, "筛选、排序或 facets 取值不对")), openapi_extra=_doc())
def assets_list(request: Request,
                status: str | None = Query(None, description="in_stock / allocated / installed / repair / scrapped，"
                                                              "或运行状态 online / offline（只在已安装里算）"),
                category: str | None = Query(None, description="类别编码"),
                brand_id: int | None = Query(None, description="品牌 id"),
                model_id: int | None = Query(None, description="型号 id"),
                agent_id: int | None = Query(None, description="服务商 id（平台管理员用；服务商只看得到自己的）"),
                batch_id: int | None = Query(None, description="导入批次 id"),
                q: str | None = Query(None, max_length=80, description="SN 或资产编码（包含匹配，不分大小写）"),
                sort: str | None = Query(None, description="排序：-created_at（默认，录入时间倒序）、asset_code、sn、warranty_until，"
                                                            "前加 - 为倒序"),
                facets: str | None = Query(None, description="要计数的维度，逗号分隔：status（5 个生命周期状态）、category。"
                                                              "每个维度不应用自己的筛选"),
                page: int | None = Query(None, ge=1, le=listing.PAGE_MAX, description="页码，从 1 开始。超过最后一页返回空 items 和真实 total"),
                page_size: int | None = Query(None, ge=1, le=listing.PAGE_SIZE_MAX, description="每页条数，1–100，默认 20"),
                limit: int | None = Query(None, ge=1, le=500, deprecated=True, description="已废弃，page_size 的别名；超过 100 按 100"),
                offset: int | None = Query(None, ge=0, deprecated=True, description="已废弃；没传 page 时按 offset ÷ 每页条数 换算页码")):
    """设备库：一行一台实物，页码分页。平台管理员看全部；服务商管理员只看分配给本服务商的（看不到在库的和别家的）。
    「在线」不是存的状态：已安装且最近数据在窗口内（默认 300 秒，测点采集周期更长时取 3 倍周期），网关看最近一批的接收时间。
    在线状态只对当前页的行计算；按 online / offline 筛选时要先给符合其他条件的所有已安装设备算一遍，成本随已安装数增长。"""
    if status is not None and status not in (*STATUSES, "online", "offline"):
        raise ApiError(400, "status: in_stock / allocated / installed / repair / scrapped / online / offline", "invalid_filter")
    online = status in ("online", "offline")
    sname = listing.parse_sort(sort, ASSET_SORTS, ASSET_SORT_DEFAULT)
    wanted = listing.parse_facets(facets, ASSET_FACETS)
    ps = page_size or min(limit or listing.PAGE_SIZE_DEFAULT, listing.PAGE_SIZE_MAX)
    params = listing.PageParams(page or ((offset or 0) // ps + 1), ps)
    q = listing.parse_q(q)
    with A.pool.connection() as c:
        sc = _scope(c, request)
        model_vis.require_model(c, sc, model_id)   # 按别家的私有型号 / 品牌筛 → 403（P2-06a）
        model_vis.require_brand(c, sc, brand_id)
        base, args = [], {"win": ONLINE_WINDOW_S}
        _vis(sc, base, args)
        filt: dict[str, str | None] = {}
        for dim, col, v in (("status", "a.status", status if status in STATUSES else None), ("category", "c.code", category),
                            ("brand", "b.id", brand_id), ("model", "m.id", model_id), ("agent", "a.agent_id", agent_id),
                            ("batch", "a.batch_id", batch_id)):
            if v is not None:
                args[f"f_{dim}"] = v
                filt[dim] = f"{col} = %(f_{dim})s"
        if online:
            # 在线条件也放进 status 维度的筛选：category facet 才会只数在线（或离线）的；status facet 不应用自己的筛选，不受影响
            pred = "x.online" if status == "online" else "NOT x.online"
            inst = listing._where([*base, "a.status = 'installed'"])
            filt["status"] = f"a.status = 'installed' AND a.id IN (SELECT x._aid FROM ({_ONLINE_SQL}{inst}) x WHERE {pred})"
        sq = codes.hardware_condition("a.asset_code", "a.sn", q, args)   # 资产编码按归一化、序列号去空格横杠也能搜（P1-09）
        if sq:
            filt["q"] = sq
        conds = [*base, *filt.values()]
        if online:
            inner = _ONLINE_SQL + listing._where([*base, *(v for k, v in filt.items() if k != "status"), "a.status = 'installed'"])
            res = listing.fetch_page(c, cols="x._aid", from_sql=f"({inner}) x", conds=["x.online" if status == "online" else "NOT x.online"],
                                     args=args, keys=ASSET_SORTS_ONLINE[sname], params=params, row=lambda r: r[0])
        else:
            res = listing.fetch_page(c, cols="a.id", from_sql=ASSET_FROM, conds=conds, args=args, keys=ASSET_SORTS[sname],
                                     params=params, row=lambda r: r[0])
        ids = res["items"]
        rows = {}
        if ids:
            # 补全行时重新套上可见范围：两次查询之间设备被转给别的服务商，不能把新归属的详情给原服务商看
            rows = {r[0]: _row(r) for r in c.execute(_asset_sql() + listing._where(["a.id = ANY(%(ids)s)", *base]), {**args, "ids": ids})}
        res["items"] = [rows[i] for i in ids if i in rows]
        if wanted:
            res["facets"] = listing.facet_counts(c, from_sql=ASSET_FROM, base=base, filters=filt,
                                                 dims={"status": "a.status", "category": "c.code"}, wanted=wanted, args=args)
    res.setdefault("facets", None)   # 响应排除没设的键（为了 spec 只在开关开时出现），facets 照旧给 null
    return res


EVENT_SORTS: listing.Sorts = {
    "-at": (listing.SortKey("e.at", True, "time"), listing.SortKey("e.id", True)),
    "at": (listing.SortKey("e.at", False, "time"), listing.SortKey("e.id", False)),
}
EVENT_COLS = "e.id, e.at, u.display_name, e.action, e.from_status, e.to_status, e.agent_id, e.station_id, e.detail"
EVENT_FROM = "device_asset_event e LEFT JOIN users u ON u.id = e.actor_id"


def _events(c, sc, asset_id: int, sort: str, params: listing.CursorParams) -> dict:
    """一台设备的履历（游标分页）。服务商只看本服务商名下期间的条目（进来的那条 + 名下期间 + 转走 / 收回的那条）。"""
    args: dict = {"aid": asset_id}
    conds = ["e.asset_id = %(aid)s"]
    if sc.kind != "platform":
        args["ags"] = list(sc.agent_ids)
        conds.append("(e.agent_id = ANY(%(ags)s) OR (e.detail->>'prev_agent_id')::bigint = ANY(%(ags)s))")
    out = listing.fetch_cursor(c, cols=EVENT_COLS, from_sql=EVENT_FROM, conds=conds, args=args, sort=sort,
                               keys=EVENT_SORTS[sort], params=params)
    mine = None if sc.kind == "platform" else set(sc.agent_ids)
    out["items"] = [_ev_row(r, mine) for r in out["items"]]
    return out


@router.get("/api/admin/assets/{asset_id}", tags=[T.ASSETS], response_model=AssetDetailOut, response_model_exclude_unset=True, summary="设备详情与履历",
            responses=_errs((404, "设备不存在或不在你的范围内")), openapi_extra=_doc())
def asset_detail(asset_id: Annotated[int, Path(description="资产 id")], request: Request):
    """一台设备的档案和最近 20 条履历（只追加，新的在前）；更早的用 events_next_cursor 翻 /events。范围同列表；范围外的按不存在处理。"""
    with A.pool.connection() as c:
        sc = _scope(c, request)
        a = _get(c, sc, asset_id)
        ev = _events(c, sc, asset_id, "-at", listing.CursorParams(page_size=20))
    a["events"], a["events_next_cursor"] = ev["items"], ev["next_cursor"]
    return a


@router.get("/api/admin/assets/{asset_id}/events", tags=[T.ASSETS], response_model=EventPageOut, summary="设备履历（游标分页）",
            responses=_errs((400, "sort / cursor / anchor 不合法"), (404, "设备不存在或不在你的范围内")), openapi_extra=_doc())
def asset_events(asset_id: Annotated[int, Path(description="资产 id")], request: Request,
                 sort: str | None = Query(None, description="-at（默认，新的在前）/ at（最早在前）"),
                 cursor: str | None = Query(None, max_length=listing.CURSOR_MAX, description="不透明游标，取上一次响应（或设备详情 events_next_cursor）原样传回"),
                 page_size: int = Query(listing.PAGE_SIZE_DEFAULT, ge=1, le=listing.PAGE_SIZE_MAX, description="每页条数，1–100，默认 20"),
                 anchor: str | None = Query(None, max_length=40, description="跳到日期（ISO 8601 或 YYYY-MM-DD，北京时间），和 cursor 互斥")):
    """一台设备的履历，游标分页（列表分页规范 §3），不给 total。范围和字段裁剪同设备详情。"""
    s = listing.parse_sort(sort, EVENT_SORTS, "-at")
    with A.pool.connection() as c:
        sc = _scope(c, request)
        _get(c, sc, asset_id)
        out = _events(c, sc, asset_id, s, listing.CursorParams(cursor or None, page_size, False, anchor or None))
    return out


def _ev_row(r, mine: set | None) -> dict:
    """mine = 服务商自己的 id 集合（平台为 None）：别家的 agent_id / prev_agent_id 抹掉。"""
    detail = dict(r[8] or {})
    agent = r[6]
    if mine is not None:
        if agent not in mine:
            agent = None
        if detail.get("prev_agent_id") not in mine:
            detail.pop("prev_agent_id", None)
    return {"id": r[0], "at": _iso(r[1]), "actor": r[2], "action": r[3], "from_status": r[4], "to_status": r[5],
            "agent_id": agent, "station_id": r[7], "detail": detail}


# ---------- 录入 / 导入 ----------
def _active_model(c, sc, mid: int):
    model_vis.require_model(c, sc, mid)
    r = c.execute("SELECT m.status, c.status, b.status, c.code FROM device_model m JOIN device_category c ON c.code = m.category_code "
                  "JOIN device_brand b ON b.id = m.brand_id WHERE m.id = %s", (mid,)).fetchone()
    if not r:
        raise ApiError(404, "model not found", "not_found")
    if r[0] != "active" or r[1] != "active" or r[2] != "active" or r[3] == "unknown":
        raise ApiError(409, "型号不是启用状态（草稿 / 停产，或类别 / 品牌已停用），不能录入设备", "state_changed")


@router.post("/api/admin/assets", status_code=201, tags=[T.ASSETS], response_model=AssetOut, response_model_exclude_unset=True, summary="单台录入",
             responses=_errs((404, "型号不存在"), (409, "型号未启用，或同型号下 SN 已存在"), (422, "日期 / 硬件字段格式不对")),
             openapi_extra=_doc(True))
def asset_create(body: AssetBody, request: Request):
    """平台管理员录入一台平台硬件，状态「在库」。SN 留空时用资产编码代替（sn_source = platform）。记履历 create 和审计 asset.create。"""
    try:
        mfg, wty = _date(body.mfg_date, "mfg_date"), _date(body.warranty_until, "warranty_until")
    except ValueError as e:
        raise ApiError(422, str(e), "validation_failed") from None
    bad = set(body.hw) - set(HW_KEYS)
    if bad:
        raise ApiError(422, f"hw 只认 {' / '.join(HW_KEYS)}，多了 {sorted(bad)}", "validation_failed")
    sn = (body.sn or "").strip()
    with A.pool.connection() as c:
        sc = _platform(c, request)
        P = authz.principal(c, request)
        _active_model(c, sc, body.model_id)

        def go():
            with c.transaction():
                r = c.execute("INSERT INTO device_asset (model_id, sn, sn_source, hw, mfg_date, warranty_until, note, created_by) "
                              "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id, asset_code",
                              (body.model_id, sn or f"PENDING-{uuid.uuid4().hex}", "vendor" if sn else "platform", Jsonb(body.hw), mfg, wty,
                               body.note, P.user["id"])).fetchone()
                if not sn:
                    c.execute("UPDATE device_asset SET sn = asset_code WHERE id = %s", (r[0],))
                _event(c, P, {"id": r[0]}, "create", "in_stock", {"asset_code": r[1]})
                audit(c, request, "asset.create", "device_asset", r[0], {"asset_code": r[1], "model_id": body.model_id, "sn": sn or r[1]})
                return r[0]
        aid = _guard_db(go)
        return _get(c, sc, aid)


def _norm(s: str) -> str:
    return re.sub(r"[\s_-]+", "", s).lower()


MANY = "many"


def _check_rows(c, rows: list[ImportRow]) -> tuple[list[dict], list[tuple]]:
    """逐行校验，一次性查库（2000 行 5 秒内）。返回 (错误, 可写的行)。"""
    cats = {r[0]: r[1] for r in c.execute("SELECT code, status FROM device_category").fetchall()}
    named, codes = {}, {}   # codes：品牌编码全库唯一，填的就是编码时直接认，不和别人的名称 / 别名比
    # 名称对不上唯一一条时（私有品牌 / 型号可能和公共的同名，P2-06a）先认公共的：按「公共在前、id 小的在前」先到先得
    # 公共的没有、几家服务商各有一个私有的（P2-06b）：按名称分不清是谁的，MANY，报错让人处理，不落到 id 小的那家
    def put(d, k, owner, val):
        old = d.get(k)
        if old is None:
            d[k] = (*val, owner)
        elif None not in (old[-1], owner) and old[-1] != owner:
            d[k] = (*val[:-1], MANY, owner)
    for bid, code, name, aliases, st, own in c.execute("SELECT id, code, name, aliases, status, owner_agent_id FROM device_brand "
                                                       "ORDER BY owner_agent_id IS NOT NULL, id").fetchall():
        codes[code] = (bid, st, own)
        for k in {_norm(x) for x in (code, name, *aliases)}:
            named.setdefault(k, []).append((bid, st, own))
    models: dict = {}
    for r in c.execute("SELECT id, category_code, brand_id, model_no, status, CASE WHEN visibility = 'private' THEN owner_agent_id END FROM device_model "
                       "ORDER BY visibility = 'private', id"):
        put(models, (r[1], r[2], _norm(r[3])), r[5], (r[0], r[4]))
    def pick(r):
        """(品牌, 型号)。公共品牌和服务商的私有品牌可以同名（P2-06b），依次看：启用的公共、启用的私有、停用的；先认有这个型号的。
        填的正好是某个品牌的编码就只认它，没有这个型号就报错，不悄悄换到同名的私有品牌。同一级里有几家的 = MANY。"""
        find = lambda b: models.get((r.category, b[0], _norm(r.model)))   # noqa: E731
        if coded := codes.get(r.brand.strip()):
            return coded, find(coded)
        bs = named.get(_norm(r.brand), [])
        pub, priv = [b for b in bs if b[2] is None][:1], [b for b in bs if b[2] is not None]
        groups = [[b for b in g if b[1] == "active"] for g in (pub, priv)] + [pub, priv]
        hit = next((x for g in groups if (x := [b for b in g if find(b)])), None) or next((g for g in groups if g), [])
        return (hit[0], find(hit[0])) if len(hit) == 1 else ((None, MANY, None) if hit else None, None)
    errs, ok, seen = [], [], {}
    for i, r in enumerate(rows, 1):
        e = lambda f, m: errs.append({"row": i, "field": f, "message": m})   # noqa: E731
        n0 = len(errs)
        if r.category not in cats or r.category == "unknown":
            e("category", f"类别 {r.category} 不存在")
        elif cats[r.category] != "active":
            e("category", f"类别 {r.category} 已停用")
        b, m = pick(r)
        if not b:
            e("brand", f"品牌 {r.brand} 不存在（编码 / 名称 / 别名都没对上）")
        elif b[1] == MANY:
            e("brand", f"品牌 {r.brand} 有几家服务商各自的私有品牌重名，请改填品牌编码")
        elif b[1] != "active":
            e("brand", f"品牌 {r.brand} 已停用")
        if b and b[1] != MANY and r.category in cats and not m:
            e("model", f"型号 {r.model} 不在该类别 + 品牌下")
        elif m and m[1] == MANY:
            e("model", f"型号 {r.model} 公共库没有，几家服务商各有一个私有的，按型号分不清是哪家的，请在页面上逐台登记")
        elif m and m[1] != "active":
            e("model", f"型号 {r.model} 是{'草稿' if m[1] == 'draft' else '停产'}状态，不能录入")
        sn = r.sn.strip()
        if not sn:
            e("sn", "SN 不能为空")
        elif m:
            if (m[0], sn) in seen:
                e("sn", f"SN 和第 {seen[(m[0], sn)]} 行重复")
            seen.setdefault((m[0], sn), i)
        dates = []
        for f in ("mfg_date", "warranty_until"):
            try:
                dates.append(_date(getattr(r, f), f))
            except ValueError as x:
                e(f, str(x))
        if len(errs) == n0:
            hw = {k: getattr(r, k).strip() for k in ("mac", "dev_eui") if getattr(r, k) and getattr(r, k).strip()}
            ok.append((i, m[0], sn, Jsonb(hw), dates[0], dates[1], r.note))
    if seen:   # 库里已存在的 SN 是错误，不是更新（含已报废的：不能再导入成新设备）
        mids, sns = zip(*seen)
        dup = c.execute("SELECT model_id, sn FROM device_asset WHERE (model_id, sn) IN (SELECT * FROM unnest(%s::bigint[], %s::text[]))",
                        (list(mids), list(sns))).fetchall()
        for k in dup:
            errs.append({"row": seen[k], "field": "sn", "message": "SN 在库里已存在"})
        bad = {seen[k] for k in dup}
        ok = [x for x in ok if x[0] not in bad]
    errs.sort(key=lambda x: x["row"])
    return errs, ok


@router.post("/api/admin/assets/import", tags=[T.ASSETS], response_model=ImportOut, summary="批量导入",
             responses=_errs((422, "行数超过 2000，或真导入时仍有错误行（整批不写）")), openapi_extra=_doc(True))
def assets_import(body: ImportBody, request: Request):
    """平台管理员批量录入。前端把 Excel / CSV 解析成 JSON 行提交。dry_run = true 只出逐行报告（型号不存在或未启用、
    SN 在文件内重复、SN 在库里已存在、日期格式不对）；没有错误行时再用 dry_run = false 提交：单事务，全部成功或全部不写，
    状态都是「在库」，记批次、逐台履历 import 和一条审计 asset.import。"""
    with A.pool.connection() as c:
        _platform(c, request)
        P = authz.principal(c, request)
        errs, ok = _check_rows(c, body.rows)
        out = {"dry_run": body.dry_run, "total": len(body.rows), "valid": len(body.rows) - len({x["row"] for x in errs}),
               "errors": errs, "batch_id": None, "created": 0}
        if body.dry_run:
            return out
        if errs:
            raise ApiError(422, f"有 {len({x['row'] for x in errs})} 行错误，整批没有写入；先用 dry_run 看报告", "validation_failed")

        def go():
            with c.transaction():
                mids = sorted({x[1] for x in ok})   # 校验后型号可能被停产（Codex 建议）：事务内锁住复核
                live = c.execute("SELECT count(*) FROM (SELECT 1 FROM device_model WHERE id = ANY(%s) AND status = 'active' FOR SHARE) t",
                                 (mids,)).fetchone()[0]
                if live != len(mids):
                    raise ApiError(409, "导入期间有型号被停用，请重新 dry_run", "state_changed")
                bid = c.execute("INSERT INTO asset_import_batch (filename, rows, created_by) VALUES (%s, %s, %s) RETURNING id",
                                (body.filename, len(ok), P.user["id"])).fetchone()[0]
                cols = list(zip(*[x[1:] for x in ok]))
                ids = [r[0] for r in c.execute(
                    "INSERT INTO device_asset (model_id, sn, hw, mfg_date, warranty_until, note, batch_id, created_by) "
                    "SELECT m, s, h, d1, d2, n, %s, %s FROM unnest(%s::bigint[], %s::text[], %s::jsonb[], %s::date[], %s::date[], %s::text[]) "
                    "AS t(m, s, h, d1, d2, n) RETURNING id",
                    (bid, P.user["id"], list(cols[0]), list(cols[1]), list(cols[2]), list(cols[3]), list(cols[4]), list(cols[5]))).fetchall()]
                c.execute("INSERT INTO device_asset_event (asset_id, actor_id, action, to_status, detail) "
                          "SELECT id, %s, 'import', 'in_stock', jsonb_build_object('batch_id', %s::bigint) FROM unnest(%s::bigint[]) AS t(id)",
                          (P.user["id"], bid, ids))
                audit(c, request, "asset.import", "asset_import_batch", bid, {"filename": body.filename, "rows": len(ids)})
                return bid, len(ids)
        out["batch_id"], out["created"] = _guard_db(go)
        return out


# ---------- 分配 / 收回 ----------
def _batch_move(c, request, sc, ids: list[int], frm: str, to: str, action: str, agent_id: int | None) -> dict:
    P = authz.principal(c, request)
    ids = sorted(set(ids))

    def go():
        with c.transaction():
            rows = c.execute("SELECT id, status, ownership, agent_id, model_id FROM device_asset WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
                             (ids,)).fetchall()
            if len(rows) != len(ids):
                raise ApiError(404, f"设备不存在：{sorted(set(ids) - {r[0] for r in rows})}", "not_found")
            wrong = [r[0] for r in rows if r[1] != frm or r[2] != "platform"]
            if wrong:
                raise ApiError(409, f"这些设备不是「{STATUS_NAMES[frm]}」的平台硬件：{wrong}", "state_changed")
            if agent_id is not None:   # 分配：私有型号的硬件只能分给归属服务商（P2-06a）
                model_vis.require_owner(c, agent_id, [r[4] for r in rows])
            c.execute("UPDATE device_asset SET status = %s, agent_id = %s WHERE id = ANY(%s)", (to, agent_id, ids))
            c.execute("INSERT INTO device_asset_event (asset_id, actor_id, action, from_status, to_status, agent_id, detail) "
                      "SELECT t.id, %s, %s, %s, %s, %s, jsonb_build_object('prev_agent_id', t.ag) "
                      "FROM unnest(%s::bigint[], %s::bigint[]) AS t(id, ag)",
                      (P.user["id"], action, frm, to, agent_id, ids, [r[3] for r in rows]))
            groups: dict[int, list[int]] = {}   # 收回可能跨多个服务商：每家一条审计，只放行给那一家（Fable 必修 2）
            for r in rows:
                groups.setdefault(agent_id or r[3], []).append(r[0])
            for ag, gids in groups.items():
                audit(c, request, f"asset.{action}", "device_asset", None, {"asset_ids": gids, "agent_id": ag}, agent_id=ag)
    _guard_db(go)
    return {"changed": len(ids), "asset_ids": ids}


@router.post("/api/admin/assets/allocate", tags=[T.ASSETS], response_model=BatchOut, summary="分配给服务商",
             responses=_errs((400, "缺 confirm"), (403, "不是平台管理员（forbidden）；或有设备的型号是别的服务商的私有型号（out_of_scope）"),
                             (404, "设备或服务商不存在"), (409, "有设备不在库，或服务商已停用")),
             openapi_extra=_doc(True))
def assets_allocate(body: AllocateBody, request: Request):
    """平台管理员把「在库」的平台硬件分配给一个服务商：单事务，逐台写履历 allocate，一条审计 asset.allocate。有一台不在库就整批不动。"""
    if body.confirm is not True:
        raise ApiError(400, "confirm: 必须为 true", "confirm_required")
    with A.pool.connection() as c:
        sc = _platform(c, request)
        ag = c.execute("SELECT status FROM agent WHERE id = %s", (body.agent_id,)).fetchone()
        if not ag:
            raise ApiError(404, "agent not found", "not_found")
        if ag[0] == "disabled":
            raise ApiError(409, "服务商已停用，不能分配", "state_changed")
        return _batch_move(c, request, sc, body.asset_ids, "in_stock", "allocated", "allocate", body.agent_id)


@router.post("/api/admin/assets/recall", tags=[T.ASSETS], response_model=BatchOut, summary="从服务商收回",
             responses=_errs((400, "缺 confirm"), (404, "设备不存在"), (409, "有设备不是已分配（已安装的要先移出项目）")),
             openapi_extra=_doc(True))
def assets_recall(body: RecallBody, request: Request):
    """平台管理员把「已分配」且没装进项目的设备收回在库：单事务，逐台履历 recall；审计 asset.recall 按原服务商各一条（各家只看到自己的）。"""
    if body.confirm is not True:
        raise ApiError(400, "confirm: 必须为 true", "confirm_required")
    with A.pool.connection() as c:
        sc = _platform(c, request)
        return _batch_move(c, request, sc, body.asset_ids, "allocated", "in_stock", "recall", None)


# ---------- 报修 / 修好 / 报废 ----------
def _single(asset_id: int, request: Request, action: str, platform_only: bool, check, detail: dict):
    with A.pool.connection() as c:
        sc = _platform(c, request) if platform_only else _scope(c, request, True)
        P = authz.principal(c, request)

        def go():
            with c.transaction():
                a = _get(c, sc, asset_id, lock=True)
                to = check(a, sc)
                c.execute("UPDATE device_asset SET status = %s WHERE id = %s", (to, asset_id))
                _event(c, P, a, action, to, detail)
                audit(c, request, f"asset.{action}", "device_asset", asset_id,
                      {"asset_code": a["asset_code"], "sn": a["sn"], "from": a["status"], "to": to, **detail},
                      agent_id=(a.get("agent") or {}).get("id"))
        _guard_db(go)
        return _get(c, sc, asset_id)


@router.post("/api/admin/assets/{asset_id}/repair", tags=[T.ASSETS], response_model=AssetOut, response_model_exclude_unset=True, summary="报修",
             responses=_errs((404, "设备不存在或不在你的范围内"), (409, "已安装（先移出或走更换）、已在维修或已报废")),
             openapi_extra=_doc(True))
def asset_repair(asset_id: Annotated[int, Path(description="资产 id")], body: NoteBody, request: Request):
    """在库 / 已分配的设备转「维修中」。服务商管理员只能报修本服务商名下、已分配（未安装）的设备。已安装的先移出项目或走「更换」（第 7 段）。"""
    def check(a, sc):
        allowed = ("in_stock", "allocated") if sc.kind == "platform" else ("allocated",)
        if a["status"] not in allowed:
            raise ApiError(409, f"设备当前「{a['status_name']}」，不能报修" +
                           ("（已安装的先移出项目或走更换）" if a["status"] == "installed" else ""), "state_changed")
        return "repair"
    return _single(asset_id, request, "repair", False, check, {"note": body.note})


@router.post("/api/admin/assets/{asset_id}/return", tags=[T.ASSETS], response_model=AssetOut, response_model_exclude_unset=True, summary="修好",
             responses=_errs((404, "设备不存在或不在你的范围内"), (409, "不在维修中")), openapi_extra=_doc(True))
def asset_return(asset_id: Annotated[int, Path(description="资产 id")], body: NoteBody, request: Request):
    """「维修中」的设备修好：有归属服务商的回「已分配」（原服务商），没有的回「在库」。服务商管理员限本服务商名下的。"""
    def check(a, sc):
        if a["status"] != "repair":
            raise ApiError(409, f"设备当前「{a['status_name']}」，不在维修中", "state_changed")
        if a["ownership"] == "customer":
            raise ApiError(409, "客户设备修好后要在项目里重新配入（第 7 段）", "state_changed")
        return "allocated" if a["agent"] else "in_stock"
    return _single(asset_id, request, "return", False, check, {"note": body.note})


@router.post("/api/admin/assets/{asset_id}/scrap", tags=[T.ASSETS], response_model=AssetOut, response_model_exclude_unset=True, summary="报废",
             responses=_errs((404, "设备不存在"), (409, "已安装（先移出项目）或已报废"), (422, "确认 SN 不对")),
             openapi_extra=_doc(True))
def asset_scrap(asset_id: Annotated[int, Path(description="资产 id")], body: ScrapBody, request: Request):
    """平台管理员报废一台设备：终态，不可撤销。要填原因并输入这台设备的 SN（或资产编码）确认。
    已安装的平台硬件必须先移出项目。已报废的 SN 不能再导入成新设备。"""
    def check(a, sc):
        if body.confirm_sn.strip() not in (a["sn"], a["asset_code"]):
            raise ApiError(422, "确认 SN 和这台设备不符", "validation_failed")
        if a["status"] in ("scrapped", "installed"):   # 客户设备的「移出即报废」在第 7 段的项目接口里做
            raise ApiError(409, f"设备当前「{a['status_name']}」，不能报废" +
                           ("（先移出项目）" if a["status"] == "installed" else ""), "state_changed")
        return "scrapped"
    return _single(asset_id, request, "scrap", True, check, {"reason": body.reason})



# ---------- 项目换服务商：设备跟着走（Fable 必修 1）----------
def move_station_assets(c, request, station_id: int, to_agent: int) -> int:
    """项目换服务商（换服务商 / 挂到服务商 / 移回直营三处共用，调用方已在事务里且锁了 station 行）：
    该项目里已安装的设备 agent_id 同事务改成新服务商，逐台履历 transfer（prev_agent_id = 原服务商），
    审计 asset.transfer 按原服务商各一条、放行给新服务商。返回改了几台。
    站上的设备 / 台账（含已移出的设备，移回时会按型号新建台账）有别家的私有型号 → 403（P2-06a；转给谁、怎么转在 P2-06b 定）。"""
    model_vis.require_owner(c, to_agent, [r[0] for r in c.execute(
        "SELECT model_id FROM device WHERE station_id = %(s)s UNION SELECT model_id FROM device_asset WHERE station_id = %(s)s", {"s": station_id})])
    rows = c.execute("UPDATE device_asset a SET agent_id = %s FROM device_asset o WHERE o.id = a.id AND a.station_id = %s "
                     "AND a.agent_id IS DISTINCT FROM %s RETURNING a.id, o.agent_id, a.device_id",
                     (to_agent, station_id, to_agent)).fetchall()
    if not rows:
        return 0
    uid = (getattr(request.state, "user", None) or {}).get("id")
    c.execute("INSERT INTO device_asset_event (asset_id, actor_id, action, from_status, to_status, agent_id, station_id, device_id, detail) "
              "SELECT t.id, %s, 'transfer', 'installed', 'installed', %s, %s, t.d, jsonb_build_object('prev_agent_id', t.ag) "
              "FROM unnest(%s::bigint[], %s::bigint[], %s::bigint[]) AS t(id, ag, d)",
              (uid, to_agent, station_id, [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows]))
    groups: dict = {}
    for r in rows:
        groups.setdefault(r[1], []).append(r[0])
    for prev, gids in groups.items():
        audit(c, request, "asset.transfer", "station", station_id,
              {"asset_ids": gids, "from_agent_id": prev, "to_agent_id": to_agent}, station_id=station_id, agent_id=to_agent)
    return len(rows)
