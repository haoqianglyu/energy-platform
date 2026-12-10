"""P1-13b 用电分类：写接口（规划 3.5 条目 8；读接口在 api_admin_energy.py）。和读接口同一个开关 ENERGY_CONFIG（关时整组 404）。

PATCH  /api/admin/projects/{id}/energy-meters/{device_id}    改一块电表的用电配置（总表、大类、细分、区域、计量对象、max_kw）；
                                                             已有在用总表时再设一块要带 confirm_multi_total（多路进线，决策记录 2026-12-10）
PATCH  /api/admin/projects/{id}/energy-meters                批量改（一个事务，任何一块不通过整批不生效，报错写明是哪块表）
POST   /api/admin/projects/{id}/areas                        新建区域
PATCH  /api/admin/projects/{id}/areas/{area_id}              改区域（名称、类型、上级）
DELETE /api/admin/projects/{id}/areas/{area_id}              删区域（有下级区域或有设备挂着 → 409，先移走）
GET    /api/admin/projects/{id}/energy-subitems              项目自建细分
POST   /api/admin/projects/{id}/energy-subitems              新建项目自建细分
PATCH  /api/admin/projects/{id}/energy-subitems/{id}         改项目自建细分（名称、分项编码）
DELETE /api/admin/projects/{id}/energy-subitems/{id}         删项目自建细分（被电表用着 → 409）
PATCH  /api/admin/energy-categories/{code}                   改大类（名称、分项编码、排序、启用 / 停用）——只给平台管理员
POST   /api/admin/energy-categories/{code}/subitems          新建平台预置细分——只给平台管理员
PATCH  /api/admin/energy-subitems/{id}                       改平台预置细分（名称、分项编码）——只给平台管理员

权限（决策记录 2026-12-09）：项目里的写同项目设备配置（P.require_admin_scope("devices", True)，平台管理员 + 本代理商管理员，
代理商看不到的项目 404，客户侧 403）；大类字典和平台预置细分只给平台管理员。
不删大类、平台预置细分和 energy_meter 行：停用大类用 status，取消配置用 UPDATE（is_total = false、清空大类细分）。
99zl 级联重跑时种子 / 回填是 ON CONFLICT DO NOTHING，只要行还在就不会被补回或覆盖。
审计：energy_meter.update（改前改后）、energy_area.*、energy_subitem.*、energy_category.update，都是内部类（不进客户可见的操作日志，
同 device_config.*）。
"""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Path, Request
from psycopg import errors as pg_errors
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import api as A
from . import authz, diag_task
from .api_admin_devcfg import _station, multi_total_guard
from .api_admin_energy import RATE, EnergyAreaOut, EnergyCategoryOut, EnergyMeterOut, EnergyMetersOut, _F, _scope, enabled, meters
from .apidoc import T, perm
from .audit import audit
from .errors import ApiError

router = APIRouter()
AREA_LOCK = 7203   # pg_advisory_xact_lock(7203, station_id)：同一项目的区域写排队（改上级前查成环，并发时不会互相看不到）；
#                    命名空间同 api_admin.GRANT_QUOTA_LOCK（7201）、diag_task.ALARM_STATION_LOCK（7202）
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
StdCode = Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)]
AreaKind = Literal["building", "floor", "workshop", "room", "other"]
CONFIRM_DOC = "本项目已有在用的总表时再设一块总表要带 true（多路进线确认，总量按全部总表相加）；不带 → 409 multi_total_confirm"


def _doc(write: bool = True) -> dict:
    return {**perm.admin("devices", write), "x-rate-limit": RATE}


def _pdoc() -> dict:
    return {**perm.platform(True), "x-rate-limit": RATE}


def _errs(*extra: tuple[int, str], platform: bool = False) -> dict:
    out = {401: {"description": "未登录或会话过期"},
           403: {"description": "不是平台管理员" if platform else "没有「设备台账」写能力（客户侧一律 403）"},
           404: {"description": "功能未开启（ENERGY_CONFIG）或对象不存在 / 不在管辖范围"}}
    out.update({c: {"description": d} for c, d in extra})
    return out


def _platform(c, request) -> None:
    if not enabled():
        raise ApiError(404, "用电分类未开启", "not_found")
    authz.principal(c, request).require_platform_admin("用电大类字典和平台预置细分只有平台管理员能改")


def _std(v: str | None) -> str | None:
    return v or None


def _db(fn):
    """库里的兜底约束（13a 的 CHECK / 外键 / 触发器）转成可读的 409；正常情况下接口校验先拦住，走不到这里。"""
    try:
        return fn()
    except pg_errors.UniqueViolation as e:
        raise ApiError(409, f"和已有记录重名（{e.diag.constraint_name}）", "already_exists") from None
    except (pg_errors.ForeignKeyViolation, pg_errors.CheckViolation) as e:
        raise ApiError(409, str(e).split("\n")[0], "in_use" if isinstance(e, pg_errors.ForeignKeyViolation) else "conflict") from None
    except pg_errors.DeadlockDetected:
        raise ApiError(409, "和另一个同时进行的操作互相等锁，本次操作没有生效，请重试", "conflict") from None


# ---------- 电表用电配置 ----------
class EnergyMeterFields(BaseModel):
    """只改给了的字段；没给的不动。给 null = 清空（is_total 不能给 null）。"""
    model_config = ConfigDict(extra="forbid")
    is_total: bool | None = _F("是不是总表；true 时大类、细分强制清空（传了也不要）", default=None)
    category_code: str | None = _F("用电大类（只能选启用的；改大类没给细分时细分清空）", default=None)
    subitem_id: int | None = _F("细分：平台预置或本项目自建，必须属于所填大类", default=None)
    area_id: int | None = _F("所在区域（本项目的）", default=None)
    measures_device_id: int | None = _F("计量对象：本项目的、不是电表的设备；同一台设备只能有一块在用的电表", default=None)
    max_kw: float | None = _F("这一路的最大功率 kW（> 0）", default=None, gt=0, le=1_000_000)
    parent_meter_id: int | None = _F("不支持（决策 #10，两级电表先不做）：传非空值 400", default=None)


class EnergyMeterSet(EnergyMeterFields):
    """只改给了的字段；没给的不动。给 null = 清空（is_total 不能给 null）。"""
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"category_code": "hvac", "subitem_id": 1, "area_id": 3}]})
    confirm_multi_total: bool = _F(CONFIRM_DOC, default=False)


class EnergyMeterBatchItem(EnergyMeterFields):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"device_id": 101, "is_total": True}]})
    device_id: int = _F("电表（device.id）")


class EnergyMeterBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"items": [{"device_id": 101, "is_total": True},
                                                                                       {"device_id": 102, "category_code": "power"}]}]})
    items: list[EnergyMeterBatchItem] = _F("要改的电表，1–500 块，device_id 不重复", min_length=1, max_length=500)
    confirm_multi_total: bool = _F(CONFIRM_DOC + "（对整批；同一批里设第二块总表也算）", default=False)


EM_COLS = ("is_total", "category_code", "subitem_id", "max_kw")
DEV_COLS = ("area_id", "measures_device_id")


def _no_parent(items) -> None:
    for it in items:
        if it.parent_meter_id is not None:
            raise ApiError(400, "不支持设置上级电表（parent_meter_id）：车间总表下还有分表的，只录其中一级", "bad_request")


def _bad(msg: str):
    raise ApiError(422, msg, "energy_invalid")


def _apply_meter(c, request, station_id: int, did: int, body: EnergyMeterFields, batch: bool, confirmed: bool = False) -> None:
    """在调用方的事务里改一块电表（调用方已拿站锁）。校验不过抛 ApiError；没变化不写不记审计。
    confirmed = 请求带了 confirm_multi_total：已有在用总表时也能再设一块，审计里记下当时已有的总表（multi_total）。"""
    r = c.execute("SELECT d.code, d.kind, d.status, d.area_id, d.measures_device_id, em.device_id IS NOT NULL, coalesce(em.is_total, false), "
                  "  em.category_code, em.subitem_id, em.max_kw::float "
                  "FROM device d LEFT JOIN energy_meter em ON em.device_id = d.id WHERE d.id = %s AND d.station_id = %s FOR UPDATE OF d",
                  (did, station_id)).fetchone()
    if not r:
        raise ApiError(404, f"本项目没有设备 #{did}", "not_found")
    code, kind, status, has_row = r[0], r[1], r[2], r[5]
    if kind != "meter":
        _bad(f"设备 {code} 不是电表，不能配用电分类")
    old = dict(zip(DEV_COLS + EM_COLS, r[3:5] + r[6:]))
    given = body.model_fields_set & set(DEV_COLS + EM_COLS)   # 批量模型多出的 device_id、不支持的 parent_meter_id 不算配置字段
    if "is_total" in given and body.is_total is None:
        _bad("is_total 只能是 true / false")
    new = {**old, **{k: getattr(body, k) for k in given}}
    if "category_code" in given and "subitem_id" not in given and new["category_code"] != old["category_code"]:
        new["subitem_id"] = None                      # 换了大类没给细分：原细分属于旧大类，清空
    if new["is_total"]:
        new["category_code"] = new["subitem_id"] = None   # 总表没有大类细分（决策：后端强制清空）
    if new["category_code"] is not None and new["category_code"] != old["category_code"]:
        cat = c.execute("SELECT status FROM energy_category WHERE code = %s", (new["category_code"],)).fetchone()
        if not cat:
            _bad(f"大类 {new['category_code']} 不存在")
        if cat[0] != "active":
            _bad(f"大类 {new['category_code']} 已停用，不能再选")
    if new["subitem_id"] is not None:
        if new["category_code"] is None:
            _bad("填细分要先填大类")
        sub = c.execute("SELECT category_code, station_id, name FROM energy_subitem WHERE id = %s", (new["subitem_id"],)).fetchone()
        if not sub or (sub[1] is not None and sub[1] != station_id):
            _bad(f"细分 #{new['subitem_id']} 不存在或不属于本项目")
        if sub[0] != new["category_code"]:
            _bad(f"细分「{sub[2]}」属于大类 {sub[0]}，和所填大类 {new['category_code']} 不一致")
    if new["area_id"] is not None and new["area_id"] != old["area_id"]:
        c.execute("SELECT pg_advisory_xact_lock(%s, %s::int)", (AREA_LOCK, station_id))   # 和删区域排队
        if not c.execute("SELECT 1 FROM station_area WHERE id = %s AND station_id = %s", (new["area_id"], station_id)).fetchone():
            _bad(f"区域 #{new['area_id']} 不存在或不属于本项目")
    mid = new["measures_device_id"]
    if mid is not None and mid != old["measures_device_id"]:
        t = c.execute("SELECT code, kind FROM device WHERE id = %s AND station_id = %s", (mid, station_id)).fetchone()
        if not t or mid == did:
            _bad(f"计量对象 #{mid} 不存在、不属于本项目或是这块表自己")
        if t[1] == "meter":
            _bad(f"计量对象 {t[0]} 是电表；计量对象要选被计量的设备")
        o = c.execute("SELECT code FROM device WHERE measures_device_id = %s AND kind = 'meter' AND status = 'active' AND id <> %s "
                      "ORDER BY id LIMIT 1", (mid, did)).fetchone()
        if o and status == "active":
            raise ApiError(409, f"设备 {t[0]} 已有在用的电表 {o[0]}（同一台设备两块在用电表会重复计电量）", "meter_conflict")
    others = multi_total_guard(c, station_id, did, confirmed) if new["is_total"] and not old["is_total"] and status == "active" else []
    insert = not has_row and bool(given & set(EM_COLS))   # 没有配置行时明确给了总表 / 大类 / 细分 / max_kw（哪怕都是缺省值）：建配置行，configured = true
    if new == old and not insert:
        return
    if any(new[k] != old[k] for k in DEV_COLS):
        c.execute("UPDATE device SET area_id = %s, measures_device_id = %s WHERE id = %s", (new["area_id"], mid, did))
    if insert or any(new[k] != old[k] for k in EM_COLS):
        c.execute("INSERT INTO energy_meter (device_id, station_id, is_total, category_code, subitem_id, max_kw, updated_by) "
                  "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (device_id) DO UPDATE SET is_total = EXCLUDED.is_total, "
                  "category_code = EXCLUDED.category_code, subitem_id = EXCLUDED.subitem_id, max_kw = EXCLUDED.max_kw, "
                  "updated_by = EXCLUDED.updated_by, updated_at = now()",
                  (did, station_id, new["is_total"], new["category_code"], new["subitem_id"], new["max_kw"],
                   (getattr(request.state, "user", None) or {}).get("id")))
    audit(c, request, "energy_meter.update", "device", did,
          {"code": code, "before": old, "after": new, **({"configured": True} if insert else {}), **({"batch": True} if batch else {}),
           **({"multi_total": others} if others else {})},
          station_id=station_id)


def _meter_tx(c, request, sc, station_id: int, items: list[tuple[int, EnergyMeterFields]], batch: bool, confirmed: bool) -> None:
    def go():
        with c.transaction():
            # 站锁同「移出 / 移回」（diag_task.lock_alarm_eval）：总表、计量对象的检查是先查别的行再改自己，同站的写排成一队才不会一起通过
            diag_task.lock_alarm_eval(c, station_id)
            _station(c, sc, station_id)
            # 请求体的整体校验放在开关、权限、项目可见之后（同其他接口：看不到的项目先 404）
            if len({did for did, _ in items}) != len(items):
                raise ApiError(422, "device_id 有重复", "energy_invalid")
            _no_parent(b for _, b in items)
            for did, body in items:
                try:
                    _apply_meter(c, request, station_id, did, body, batch, confirmed)
                except ApiError as e:
                    if not batch:
                        raise
                    code = c.execute("SELECT code FROM device WHERE id = %s AND station_id = %s", (did, station_id)).fetchone() \
                        if e.status_code != 404 else None
                    raise ApiError(e.status_code, f"电表 {code[0] if code else '#' + str(did)}：{e.detail}；整批没有生效", e.code,
                                   extra=e.extra) from None
    _db(go)


@router.patch("/api/admin/projects/{station_id}/energy-meters/{device_id}", tags=[T.DEVICES], response_model=EnergyMeterOut,
              summary="改电表用电配置", openapi_extra=_doc(), responses=_errs(
                  (400, "parent_meter_id 传了非空值"),
                  (409, "已有在用的总表又没带 confirm_multi_total（multi_total_confirm，total_meters 列出现有总表）/ 计量对象已有在用的电表（meter_conflict）"),
                  (422, "大类不存在或已停用、细分不属于本项目或和大类不一致、区域 / 计量对象不属于本项目、不是电表（energy_invalid）")))
def energy_meter_patch(station_id: Annotated[int, Path(description="项目（站）id")],
                       device_id: Annotated[int, Path(description="电表（device.id）")], body: EnergyMeterSet, request: Request):
    """只改给了的字段。总表强制清空大类细分；取消配置 = is_total 置 false、大类细分置 null（配置行保留，不删）。
    本项目已有在用的总表时把这块设成总表（多路进线）要带 confirm_multi_total: true，否则 409 multi_total_confirm（同站的写排队，
    两个不带确认的并发请求只成一个）；审计里记下当时已有的总表（detail.multi_total）。
    YAML 管理的电表、已移出的电表也能配（用电配置不进网关配置包，不用提交版本）。审计 energy_meter.update（改前改后）。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        _meter_tx(c, request, sc, station_id, [(device_id, body)], False, body.confirm_multi_total)
        return meters(c, station_id, device_id)[0]


@router.patch("/api/admin/projects/{station_id}/energy-meters", tags=[T.DEVICES], response_model=EnergyMetersOut,
              summary="批量改电表用电配置", openapi_extra=_doc(), responses=_errs(
                  (400, "parent_meter_id 传了非空值"),
                  (409, "要再设总表没带 confirm_multi_total（multi_total_confirm）/ 计量对象冲突（meter_conflict），detail 开头写明是哪块表"),
                  (422, "某块表校验不通过（energy_invalid），detail 开头写明是哪块表；device_id 重复")))
def energy_meters_batch(station_id: Annotated[int, Path(description="项目（站）id")], body: EnergyMeterBatch, request: Request):
    """逐块同单块接口，整批一个事务：任何一块不通过，整批都不生效。返回项目的全部电表（同读接口）。每块改了的表各记一条审计（detail.batch = true）。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        _meter_tx(c, request, sc, station_id, [(it.device_id, it) for it in body.items], True, body.confirm_multi_total)
        return {"station_id": station_id, "items": meters(c, station_id)}


# ---------- 区域 ----------
class EnergyAreaCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"name": "1 层", "kind": "floor", "parent_id": 3}]})
    name: Name = _F("名称，1–40 字")
    kind: AreaKind = _F("类型，只用于显示和筛选", default="other")
    parent_id: int | None = _F("上级区域（本项目的）", default=None)


class EnergyAreaPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"parent_id": None}]})
    name: Name | None = _F("名称", default=None)
    kind: AreaKind | None = _F("类型", default=None)
    parent_id: int | None = _F("上级区域；给 null = 改成顶层", default=None)


def _area_row(c, station_id: int, area_id: int) -> dict:
    r = c.execute("SELECT id, parent_id, name, kind FROM station_area WHERE id = %s AND station_id = %s", (area_id, station_id)).fetchone()
    if not r:
        raise ApiError(404, "区域不存在", "not_found")
    return dict(zip(("id", "parent_id", "name", "kind"), r))


def lock_areas(c, station_id: int) -> None:
    c.execute("SELECT pg_advisory_xact_lock(%s, %s::int)", (AREA_LOCK, station_id))


def check_parent(c, station_id: int, area_id: int | None, parent_id: int | None) -> None:
    """上级必须是本项目的区域，不能是自己或自己的下级（调用方已拿区域锁，看到的是排在前面的写提交之后的树）。"""
    if parent_id is None:
        return
    if not c.execute("SELECT 1 FROM station_area WHERE id = %s AND station_id = %s", (parent_id, station_id)).fetchone():
        _bad(f"上级区域 #{parent_id} 不存在或不属于本项目")
    if area_id is not None and c.execute(
            "WITH RECURSIVE up(id, parent_id, n) AS (SELECT id, parent_id, 0 FROM station_area WHERE id = %s "
            "UNION ALL SELECT a.id, a.parent_id, up.n + 1 FROM station_area a JOIN up ON a.id = up.parent_id WHERE up.n < 32) "
            "SELECT 1 FROM up WHERE id = %s LIMIT 1", (parent_id, area_id)).fetchone():
        _bad("上级区域不能是它自己或它的下级（会成环）")


@router.post("/api/admin/projects/{station_id}/areas", status_code=201, tags=[T.DEVICES], response_model=EnergyAreaOut,
             summary="新建区域", openapi_extra=_doc(), responses=_errs((422, "上级区域不属于本项目（energy_invalid）")))
def area_create(station_id: Annotated[int, Path(description="项目（站）id")], body: EnergyAreaCreate, request: Request):
    """审计 energy_area.create。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        out: dict = {}

        def go():
            with c.transaction():
                _station(c, sc, station_id)
                lock_areas(c, station_id)
                check_parent(c, station_id, None, body.parent_id)
                aid = c.execute("INSERT INTO station_area (station_id, parent_id, name, kind) VALUES (%s, %s, %s, %s) RETURNING id",
                                (station_id, body.parent_id, body.name, body.kind)).fetchone()[0]
                out.update(_area_row(c, station_id, aid))
                audit(c, request, "energy_area.create", "station_area", aid, out, station_id=station_id)
        _db(go)
        return out


def area_update(c, request, station_id: int, area_id: int, body: EnergyAreaPatch) -> dict:
    """在调用方的事务里改区域（先拿区域锁再查成环）。"""
    lock_areas(c, station_id)
    old = _area_row(c, station_id, area_id)
    given = body.model_fields_set
    if ("name" in given and body.name is None) or ("kind" in given and body.kind is None):
        _bad("name / kind 不能为 null")
    new = {**old, **{k: getattr(body, k) for k in given}}
    if new["parent_id"] != old["parent_id"]:
        check_parent(c, station_id, area_id, new["parent_id"])
    if new != old:
        c.execute("UPDATE station_area SET parent_id = %s, name = %s, kind = %s WHERE id = %s",
                  (new["parent_id"], new["name"], new["kind"], area_id))
        audit(c, request, "energy_area.update", "station_area", area_id, {"before": old, "after": new}, station_id=station_id)
    return new


@router.patch("/api/admin/projects/{station_id}/areas/{area_id}", tags=[T.DEVICES], response_model=EnergyAreaOut,
              summary="改区域", openapi_extra=_doc(), responses=_errs((422, "上级区域不属于本项目或会成环（energy_invalid）")))
def area_patch(station_id: Annotated[int, Path(description="项目（站）id")], area_id: Annotated[int, Path(description="区域 id")],
               body: EnergyAreaPatch, request: Request):
    """同一项目的区域写按项目排队（advisory 锁），两个请求同时互设上级只会成一个。审计 energy_area.update（改前改后）。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        out: dict = {}

        def go():
            with c.transaction():
                _station(c, sc, station_id)
                out.update(area_update(c, request, station_id, area_id, body))
        _db(go)
        return out


@router.delete("/api/admin/projects/{station_id}/areas/{area_id}", tags=[T.DEVICES], response_model=EnergyAreaOut,
               summary="删区域", openapi_extra=_doc(), responses=_errs((409, "还有下级区域或设备挂着（in_use）")))
def area_delete(station_id: Annotated[int, Path(description="项目（站）id")], area_id: Annotated[int, Path(description="区域 id")],
                request: Request):
    """有下级区域或有设备挂着（不分在用 / 已移出）→ 409，先把下级和设备移走再删；不级联、不悄悄把设备的区域清空。
    返回删掉的区域。审计 energy_area.delete。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        out: dict = {}

        def go():
            with c.transaction():
                _station(c, sc, station_id)
                lock_areas(c, station_id)
                old = _area_row(c, station_id, area_id)
                if (n := c.execute("SELECT count(*) FROM station_area WHERE parent_id = %s", (area_id,)).fetchone()[0]):
                    raise ApiError(409, f"区域「{old['name']}」下还有 {n} 个下级区域，先移走或删掉", "in_use")
                devs = [x[0] for x in c.execute("SELECT code FROM device WHERE area_id = %s ORDER BY code LIMIT 6", (area_id,)).fetchall()]
                if devs:
                    more = " 等" if len(devs) > 5 else ""
                    raise ApiError(409, f"区域「{old['name']}」还挂着设备 {'、'.join(devs[:5])}{more}，先改到别的区域", "in_use")
                c.execute("DELETE FROM station_area WHERE id = %s", (area_id,))
                audit(c, request, "energy_area.delete", "station_area", area_id, old, station_id=station_id)
                out.update(old)
        _db(go)
        return out


# ---------- 细分 ----------
_PSUB = {"id": 21, "category_code": "production", "station_id": 7, "name": "注塑", "std_code": None}


class EnergySubitemDetail(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_PSUB]})
    id: int = _F("细分 id")
    category_code: str = _F("所属大类")
    station_id: int | None = _F("所属项目；null = 平台预置")
    name: str = _F("名称")
    std_code: str | None = _F("细分的分项编码（可空）")


class EnergySubitemsOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"station_id": 7, "items": [_PSUB]}]})
    station_id: int = _F("项目（站）id")
    items: list[EnergySubitemDetail] = _F("项目自建细分，按大类、名称（不分页；平台预置的在大类字典里）")


class EnergySubitemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"category_code": "production", "name": "注塑"}]})
    category_code: str = _F("所属大类（启用的）")
    name: Name = _F("名称，1–40 字；同一大类下不能和平台预置或本项目已有的重名")
    std_code: StdCode | None = _F("分项编码（可空）", default=None)


class EnergyPresetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"name": "照明插座"}]})
    name: Name = _F("名称，1–40 字；同一大类下不能重名")
    std_code: StdCode | None = _F("分项编码（可空）", default=None)


class EnergySubitemPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"name": "注塑机"}]})
    name: Name | None = _F("名称", default=None)
    std_code: StdCode | None = _F("分项编码；给 null 或空串 = 清空", default=None)


SUB_COLS = "id, category_code, station_id, name, std_code"


def _sub(c, sid: int, station_id: int | None) -> dict:
    r = c.execute(f"SELECT {SUB_COLS} FROM energy_subitem WHERE id = %s AND station_id IS NOT DISTINCT FROM %s FOR UPDATE",
                  (sid, station_id)).fetchone()
    if not r:
        raise ApiError(404, "细分不存在", "not_found")
    return dict(zip(SUB_COLS.split(", "), r))


def _sub_create(c, request, cat: str, station_id: int | None, name: str, std: str | None) -> dict:
    st = c.execute("SELECT status FROM energy_category WHERE code = %s FOR SHARE", (cat,)).fetchone()   # 和新建平台预置细分排队查重名
    if not st:
        raise ApiError(404 if station_id is None else 422, f"大类 {cat} 不存在", "not_found" if station_id is None else "energy_invalid")
    if st[0] != "active":
        _bad(f"大类 {cat} 已停用，不能再加细分")
    if c.execute("SELECT 1 FROM energy_subitem WHERE category_code = %s AND name = %s AND (station_id IS NULL OR station_id = %s)",
                 (cat, name, station_id)).fetchone():
        raise ApiError(409, f"大类 {cat} 下已有细分「{name}」", "already_exists")
    r = c.execute(f"INSERT INTO energy_subitem (category_code, station_id, name, std_code) VALUES (%s, %s, %s, %s) RETURNING {SUB_COLS}",
                  (cat, station_id, name, _std(std))).fetchone()
    out = dict(zip(SUB_COLS.split(", "), r))
    audit(c, request, "energy_subitem.create", "energy_subitem", out["id"], out, station_id=station_id)
    return out


def _sub_update(c, request, old: dict, body: EnergySubitemPatch) -> dict:
    given = body.model_fields_set
    # 锁大类行再查重名：项目细分 FOR SHARE（同 _sub_create），平台预置 FOR NO KEY UPDATE（同新建平台预置细分，它要查所有项目）。
    # 不用 FOR UPDATE：电表写选这个细分时，外键检查先对大类行、再对细分行拿 KEY SHARE；这里已持有细分行锁（_sub），
    # 再要和 KEY SHARE 互斥的 FOR UPDATE 会成环死锁。NO KEY UPDATE 不挡 KEY SHARE，仍和 FOR SHARE 互斥（查重名照样排队）。
    c.execute("SELECT 1 FROM energy_category WHERE code = %s " + ("FOR NO KEY UPDATE" if old["station_id"] is None else "FOR SHARE"),
              (old["category_code"],))
    if "name" in given and body.name is None:
        _bad("name 不能为 null")
    new = {**old, **{k: (_std(getattr(body, k)) if k == "std_code" else getattr(body, k)) for k in given}}
    if new["name"] != old["name"] and c.execute(
            "SELECT 1 FROM energy_subitem WHERE category_code = %s AND name = %s AND id <> %s AND (station_id IS NULL OR station_id = %s "
            "OR %s::bigint IS NULL)", (old["category_code"], new["name"], old["id"], old["station_id"], old["station_id"])).fetchone():
        raise ApiError(409, f"大类 {old['category_code']} 下已有细分「{new['name']}」", "already_exists")
    if new != old:
        c.execute("UPDATE energy_subitem SET name = %s, std_code = %s WHERE id = %s", (new["name"], new["std_code"], old["id"]))
        audit(c, request, "energy_subitem.update", "energy_subitem", old["id"], {"before": old, "after": new}, station_id=old["station_id"])
    return new


@router.get("/api/admin/projects/{station_id}/energy-subitems", tags=[T.DEVICES], response_model=EnergySubitemsOut, summary="项目自建细分",
            openapi_extra=_doc(False), responses=_errs())
def project_subitems(station_id: Annotated[int, Path(description="项目（站）id")], request: Request):
    """权限同项目用电配置的读。平台预置细分在大类字典里。"""
    with A.pool.connection() as c:
        sc = _scope(c, request)
        _station(c, sc, station_id)
        rows = c.execute(f"SELECT {SUB_COLS} FROM energy_subitem WHERE station_id = %s ORDER BY category_code, name, id",
                         (station_id,)).fetchall()
    return {"station_id": station_id, "items": [dict(zip(SUB_COLS.split(", "), r)) for r in rows]}


@router.post("/api/admin/projects/{station_id}/energy-subitems", status_code=201, tags=[T.DEVICES], response_model=EnergySubitemDetail,
             summary="新建项目自建细分", openapi_extra=_doc(), responses=_errs((409, "同一大类下重名（already_exists）"),
                                                                       (422, "大类不存在或已停用（energy_invalid）")))
def project_subitem_create(station_id: Annotated[int, Path(description="项目（站）id")], body: EnergySubitemCreate, request: Request):
    """审计 energy_subitem.create。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        out: dict = {}

        def go():
            with c.transaction():
                _station(c, sc, station_id, lock=True)
                out.update(_sub_create(c, request, body.category_code, station_id, body.name, body.std_code))
        _db(go)
        return out


@router.patch("/api/admin/projects/{station_id}/energy-subitems/{subitem_id}", tags=[T.DEVICES], response_model=EnergySubitemDetail,
              summary="改项目自建细分", openapi_extra=_doc(), responses=_errs((409, "同一大类下重名（already_exists）")))
def project_subitem_patch(station_id: Annotated[int, Path(description="项目（站）id")],
                          subitem_id: Annotated[int, Path(description="细分 id")], body: EnergySubitemPatch, request: Request):
    """只能改本项目自建的（平台预置的 404，平台管理员走 /api/admin/energy-subitems/{id}）。不能换大类（删了重建）。审计 energy_subitem.update。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        out: dict = {}

        def go():
            with c.transaction():
                _station(c, sc, station_id, lock=True)
                out.update(_sub_update(c, request, _sub(c, subitem_id, station_id), body))
        _db(go)
        return out


@router.delete("/api/admin/projects/{station_id}/energy-subitems/{subitem_id}", tags=[T.DEVICES], response_model=EnergySubitemDetail,
               summary="删项目自建细分", openapi_extra=_doc(), responses=_errs((409, "有电表用着（in_use）")))
def project_subitem_delete(station_id: Annotated[int, Path(description="项目（站）id")],
                           subitem_id: Annotated[int, Path(description="细分 id")], request: Request):
    """有电表（不分在用 / 已移出）用着 → 409，先把这些表改掉。返回删掉的细分。审计 energy_subitem.delete。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        out: dict = {}

        def go():
            with c.transaction():
                _station(c, sc, station_id, lock=True)
                old = _sub(c, subitem_id, station_id)
                used = [x[0] for x in c.execute("SELECT d.code FROM energy_meter em JOIN device d ON d.id = em.device_id "
                                                "WHERE em.subitem_id = %s ORDER BY d.code LIMIT 6", (subitem_id,)).fetchall()]
                if used:
                    more = " 等" if len(used) > 5 else ""
                    raise ApiError(409, f"细分「{old['name']}」被电表 {'、'.join(used[:5])}{more} 用着，先改掉这些表", "in_use")
                c.execute("DELETE FROM energy_subitem WHERE id = %s", (subitem_id,))
                audit(c, request, "energy_subitem.delete", "energy_subitem", subitem_id, old, station_id=station_id)
                out.update(old)
        _db(go)
        return out


# ---------- 大类字典（平台管理员） ----------
class EnergyCategoryPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"status": "disabled"}]})
    name: Name | None = _F("显示名", default=None)
    std_code: StdCode | None = _F("分项编码；给 null 或空串 = 清空", default=None)
    sort: int | None = _F("排序（小的在前）", default=None, ge=-10000, le=10000)
    status: Literal["active", "disabled"] | None = _F("启用 / 停用。停用后已配置的电表保留原大类（读接口标 category_status = disabled），"
                                                      "新配置、新建细分不能再选它；代理商的字典里看不到", default=None)


CAT_COLS = ("name", "std_code", "sort", "status")


@router.patch("/api/admin/energy-categories/{code}", tags=[T.DEVICES], response_model=EnergyCategoryOut, summary="改用电大类",
              openapi_extra=_pdoc(), responses=_errs(platform=True))
def energy_category_patch(code: Annotated[str, Path(description="大类编码")], body: EnergyCategoryPatch, request: Request):
    """只给平台管理员。没有新建 / 删除：大类清单全平台统一，不用的停用。审计 energy_category.update（改前改后）。"""
    with A.pool.connection() as c:
        _platform(c, request)

        def go():
            with c.transaction():
                r = c.execute("SELECT name, std_code, sort, status FROM energy_category WHERE code = %s FOR UPDATE", (code,)).fetchone()
                if not r:
                    raise ApiError(404, "大类不存在", "not_found")
                old = dict(zip(CAT_COLS, r))
                given = body.model_fields_set
                if any(k in given and getattr(body, k) is None for k in ("name", "sort", "status")):
                    _bad("name / sort / status 不能为 null")
                new = {**old, **{k: (_std(getattr(body, k)) if k == "std_code" else getattr(body, k)) for k in given}}
                if new != old:
                    c.execute("UPDATE energy_category SET name = %s, std_code = %s, sort = %s, status = %s, updated_at = now() WHERE code = %s",
                              (*(new[k] for k in CAT_COLS), code))
                    audit(c, request, "energy_category.update", "energy_category", code, {"before": old, "after": new})
        _db(go)
        r = c.execute("SELECT name, std_code, sort, status FROM energy_category WHERE code = %s", (code,)).fetchone()
        subs = c.execute("SELECT id, name, std_code FROM energy_subitem WHERE station_id IS NULL AND category_code = %s ORDER BY id",
                         (code,)).fetchall()
    return {"code": code, **dict(zip(CAT_COLS, r)), "subitems": [dict(zip(("id", "name", "std_code"), s)) for s in subs]}


@router.post("/api/admin/energy-categories/{code}/subitems", status_code=201, tags=[T.DEVICES], response_model=EnergySubitemDetail,
             summary="新建平台预置细分", openapi_extra=_pdoc(), responses=_errs((409, "同一大类下重名（already_exists）"),
                                                                          (422, "大类已停用（energy_invalid）"), platform=True))
def preset_subitem_create(code: Annotated[str, Path(description="大类编码")], body: EnergyPresetCreate, request: Request):
    """只给平台管理员；所有项目都能选。和某个项目自建的重名也不行（那个项目里会出现两个同名细分）。审计 energy_subitem.create。"""
    with A.pool.connection() as c:
        _platform(c, request)
        out: dict = {}

        def go():
            with c.transaction():
                c.execute("SELECT 1 FROM energy_category WHERE code = %s FOR NO KEY UPDATE", (code,))   # 同 _sub_update：不挡外键的 KEY SHARE
                if c.execute("SELECT 1 FROM energy_subitem WHERE category_code = %s AND name = %s", (code, body.name)).fetchone():
                    raise ApiError(409, f"大类 {code} 下已有细分「{body.name}」（平台预置或某个项目自建）", "already_exists")
                out.update(_sub_create(c, request, code, None, body.name, body.std_code))
        _db(go)
        return out


@router.patch("/api/admin/energy-subitems/{subitem_id}", tags=[T.DEVICES], response_model=EnergySubitemDetail, summary="改平台预置细分",
              openapi_extra=_pdoc(), responses=_errs((409, "同一大类下重名（already_exists）"), platform=True))
def preset_subitem_patch(subitem_id: Annotated[int, Path(description="细分 id")], body: EnergySubitemPatch, request: Request):
    """只给平台管理员，只改平台预置的（项目自建的 404）。没有删除：已配置的电表引用着，99zl 级联重跑也不会补回改过名的。
    审计 energy_subitem.update。"""
    with A.pool.connection() as c:
        _platform(c, request)
        out: dict = {}

        def go():
            with c.transaction():
                out.update(_sub_update(c, request, _sub(c, subitem_id, None), body))
        _db(go)
        return out

