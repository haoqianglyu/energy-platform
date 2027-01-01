"""二期第 7 段：项目设备配置（计划 §2.3、§2.5、§3.3、§3.4）。整组接口由 PROJECT_DEVICE_CONFIG=1 打开，默认关（关时 404）。

GET    /api/admin/gateways/{id}/device-config           网关的配置草稿：总线、草稿校验结果、最新版本
POST   /api/admin/gateways/{id}/buses                   加总线
PATCH  /api/admin/gateways/{id}/buses/{code}            改总线参数
DELETE /api/admin/gateways/{id}/buses/{code}            删总线（还有设备挂着 → 409；已移出的设备移出时已摘下总线，挡不住）
GET    /api/admin/projects/{id}/config-devices          项目设备（页码分页）
POST   /api/admin/projects/{id}/config-devices          配入（直接选型号，一步建台账；或设备库已分配的设备；或一步登记客户设备）
PATCH  /api/admin/config-devices/{id}                   改名称 / 总线 / 地址 / 覆盖 / 点表版本
POST   /api/admin/config-devices/{id}/remove            移出项目（行保留、status = retired；被本站场景配置引用的 → 409）
POST   /api/admin/config-devices/{id}/restore           移回项目（只对已移出的；重新指定总线、接回设备库台账，原硬件不能用时按型号新建；只改草稿）
POST   /api/admin/config-devices/{id}/replace           原位更换（行不变、曲线连续）
POST   /api/admin/config-devices/{id}/sync-spec         把型号规格改过的额定参数同步到这台设备（开关 MODEL_SPEC，关时 404）
PATCH  /api/admin/config-devices/{id}/points/{key}      改测点的计量对象（量的是本项目哪台设备；开关 CATEGORY_FORMS，关时 404）
GET    /api/admin/gateways/{id}/configs                 配置版本（页码分页）
GET    /api/admin/gateways/{id}/configs/{seq}           版本详情（配置包全文，前端做两版差异）
POST   /api/admin/gateways/{id}/configs                 提交版本（只拼包、校验、落库；下发在第 11 段）

权限：P.require_admin_scope("devices", write)；平台管理员全部、服务商管理员本服务商名下项目；客户侧一律 403（看不到连接参数和配置内容）。
YAML 管理的网关（config_source = yaml）和设备（managed_by = yaml）上的写操作一律 409（Fable 第 7 段 Q7、Q8）。
项目阶段（P1-07，newco/stage.py）：PROJECT_STAGE_ENFORCE=1 时跟进阶段的项目上 配入 / 移回 / 改配置 / 原位更换 / 加改删总线 / 提交版本 → 409 project_lead；
读接口、移出不拦。
"""
from __future__ import annotations

import logging
import os
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request
from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from . import api as A
from . import api_admin_models, authz, category_forms, cfgcheck, device_spec, diag_task, listing, model_vis, registry, siteconf, stage
from .apidoc import T, perm
from .audit import audit
from .errors import ApiError, db_msg

FEATURE = "devices"
router = APIRouter()
log = logging.getLogger("devcfg")
RATE = "无单独限流（走全局会话鉴权）。"
Code = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")]


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


def _doc(write: bool = False) -> dict:
    return {**perm.admin(FEATURE, write), "x-rate-limit": RATE}


def _errs(*extra: tuple[int, str]) -> dict:
    out = {401: {"description": "未登录或会话过期"}, 403: {"description": "没有「设备台账」写能力，或项目不在管辖范围（客户侧一律 403）"},
           404: {"description": "功能未开启（PROJECT_DEVICE_CONFIG）或对象不存在"}}
    out.update({c: {"description": d} for c, d in extra})
    return out


def enabled() -> bool:
    return os.environ.get("PROJECT_DEVICE_CONFIG", "0") == "1"


def _scope(c, request, write: bool) -> authz.AdminScope:
    if not enabled():
        raise ApiError(404, "项目设备配置未开启", "not_found")
    sc = authz.principal(c, request).require_admin_scope(FEATURE, write)
    if sc.kind not in ("platform", "agent"):
        raise ApiError(403, "项目设备配置只给平台和服务商管理员", "forbidden")
    return sc


def _visible(c, sc, sid: int | None, agent_id=...) -> bool:
    """服务商管理员只看名下项目：混合角色账号（别处只是客户/查看者）合并进来的站不算（Codex P1）。"""
    if not sc.sees_station(sid):
        return False
    if sc.kind != "agent":
        return True
    if agent_id is ...:
        r = c.execute("SELECT agent_id FROM station WHERE id = %s", (sid,)).fetchone()
        agent_id = r[0] if r else None
    return agent_id in sc.agent_ids


def _station(c, sc, sid: int, lock: bool = False) -> tuple:
    r = c.execute("SELECT id, tenant_id, code, agent_id FROM station WHERE id = %s" + (" FOR SHARE" if lock else ""), (sid,)).fetchone()
    if not r or not _visible(c, sc, r[0], r[3]):
        raise ApiError(404, "项目不存在", "not_found")
    return r


def _gateway(c, sc, gid: str, lock: bool = False) -> tuple:
    r = c.execute("SELECT id, station_id, config_source, tenant_id FROM gateway WHERE id = %s" + (" FOR UPDATE" if lock else ""),
                  (gid,)).fetchone()
    if not r or not _visible(c, sc, r[1]):
        raise ApiError(404, "网关不存在", "not_found")
    return r


def _writable_gw(g: tuple):
    if g[2] != "db":
        raise ApiError(409, f"网关 {g[0]} 由 YAML 管理（config_source = yaml），只读；改 YAML 后跑 import-site", "yaml_managed")


def _device(c, sc, did: int, retired: bool = False) -> dict:
    """锁住并取一台项目设备（FOR UPDATE）。看不到的按不存在报 404；YAML 管理的 409。
    retired = False（缺省）：只要在用的，已移出 → 409；retired = True（移回接口）：只要已移出的，在用的 → 409。"""
    r = c.execute("SELECT d.id, d.station_id, d.code, d.managed_by, d.status, d.asset_id, d.gateway_id, d.bus_id, d.profile_id, "
                  "       d.overrides, d.model_id, s.agent_id, d.tenant_id, d.kind "
                  "FROM device d JOIN station s ON s.id = d.station_id WHERE d.id = %s FOR UPDATE OF d", (did,)).fetchone()
    if not r or not _visible(c, sc, r[1]):
        raise ApiError(404, "项目设备不存在", "not_found")
    d = dict(zip(("id", "station_id", "code", "managed_by", "status", "asset_id", "gateway_id", "bus_id", "profile_id",
                  "overrides", "model_id", "agent_id", "tenant_id", "kind"), r))
    if d["managed_by"] != "db":
        raise ApiError(409, f"设备 {d['code']} 由 YAML 管理，只读", "yaml_managed")
    if retired:
        if d["status"] != "retired":
            raise ApiError(409, "设备已在项目里，不用移回", "state_changed")
    elif d["status"] != "active":
        raise ApiError(409, "设备已移出项目", "state_changed")
    return d


def _guard(fn):
    try:
        return fn()
    except pg_errors.CheckViolation as e:
        raise ApiError(409, db_msg(e), "state_changed") from None
    except pg_errors.UniqueViolation as e:
        raise ApiError(409, f"和已有记录冲突（{e.diag.constraint_name}）", "already_exists") from None
    except pg_errors.DeadlockDetected:
        # 两个写操作互相等对方的行锁（比如配入是 台账 → 网关，移回 / 原位更换是 网关 → 台账），数据库挑一个回滚。
        # 被回滚的这个什么都没写进去，重试即可；不接的话是 500。
        raise ApiError(409, "和另一个同时进行的操作互相等锁，本次操作没有生效，请重试", "conflict") from None


def _bus(c, gid: str, code: str | None) -> tuple | None:
    if code is None:
        return None
    r = c.execute("SELECT id, driver FROM gateway_bus WHERE gateway_id = %s AND code = %s", (gid, code)).fetchone()
    if not r:
        raise ApiError(422, f"网关 {gid} 上没有总线 {code}", "config_invalid")
    return r


def _profile(c, model_id: int, profile_id: int | None, keep: int | None = None, variant_id: int | None = None) -> tuple | None:
    """点表版本：给了就核对属于该型号且已发布；没给取该型号最新已发布（§3.3 第 2 步）。被测设备（型号没有点表）→ None。
    variant_id（配入时所选规格指定的用法，P2-01b）：给了就只在这个用法里取 / 核对。"""
    vq, va = (" AND variant_id = %s", (variant_id,)) if variant_id is not None else ("", ())
    if profile_id is not None:
        # keep：设备已钉住的版本，停用后仍可沿用（只改名称等不应被阻断）
        r = c.execute("SELECT id, content FROM model_profile WHERE id = %s AND model_id = %s "
                      "AND (status = 'published' OR (id = %s AND status <> 'draft'))" + vq,
                      (profile_id, model_id, keep, *va)).fetchone()
        if not r:
            raise ApiError(422, "点表版本不属于该型号或未发布" + ("（或不属于所选规格的点表用法）" if vq else ""), "config_invalid")
        return r
    return c.execute("SELECT id, content FROM model_profile WHERE model_id = %s AND status = 'published'" + vq +
                     " AND (content #> '{params,uc100_split}') IS DISTINCT FROM 'true'::jsonb"   # 分表点表只能显式选，不自动配上
                     " ORDER BY published_at DESC NULLS LAST, id DESC LIMIT 1", (model_id, *va)).fetchone()


def _assign_spec(c, model_id: int, spec_id: int | None, asset_id: int | None, keep: int | None = None) -> tuple | None:
    """设备要用的规格 (id, suffix, rated, variant_id, status)，P2-01b；None = 和以前一样（不写 spec_id / rated，触发器取默认规格）。
    开关关时一律 None。显式 spec_id：须属于该型号且启用（keep = 设备现在的规格，停用了也能接着用）。没给：用 asset_id 那台硬件台账上的规格
    （停用了也沿用，硬件就是这个规格），台账没记或按型号新建 = 默认规格。
    先锁型号行（FOR KEY SHARE）再锁规格（FOR SHARE，挡住并发停用），和改型号品牌（型号行 → 级联规格）同序，不死锁。"""
    if not api_admin_models.spec_enabled():
        return None
    c.execute("SELECT 1 FROM device_model WHERE id = %s FOR KEY SHARE", (model_id,))
    cols = "SELECT s.id, s.suffix, s.rated, s.variant_id, s.status FROM model_spec s "
    if spec_id is not None:
        spec = c.execute(cols + "WHERE s.id = %s AND s.model_id = %s FOR SHARE", (spec_id, model_id)).fetchone()
        if not spec or (spec[4] != "active" and spec_id != keep):
            raise ApiError(422, "规格不属于该型号或已停用", "config_invalid")
        return spec
    return c.execute(cols + "WHERE s.model_id = %s AND s.id = coalesce((SELECT spec_id FROM device_asset WHERE id = %s), "
                     "(SELECT id FROM model_spec WHERE model_id = %s AND suffix = '')) FOR SHARE", (model_id, asset_id, model_id)).fetchone()


def _spec_usable(spec_rated: dict | None):
    if bad := device_spec.bad_numbers(spec_rated):
        raise ApiError(422, f"型号参数 {'、'.join(bad)} 不是数字，先到型号库改好", "config_invalid")


def _spec_gate(*given):
    """开关 MODEL_SPEC 关着却带了规格相关的字段 → 422。"""
    if any(x is not None for x in given) and not api_admin_models.spec_enabled():
        raise ApiError(422, "规格功能未开启（MODEL_SPEC），不能指定 spec_id", "validation_failed")


def _cur_spec(c, device_id: int) -> tuple:
    """设备现在的规格 (id, 用法 id)；老设备没记规格的按型号的默认规格算；都没有、或开关关着是 (None, None)。"""
    if not api_admin_models.spec_enabled():
        return None, None
    return c.execute("SELECT s.id, s.variant_id FROM device d JOIN model_spec s ON s.id = coalesce(d.spec_id, "
                     "(SELECT id FROM model_spec WHERE model_id = d.model_id AND suffix = '')) WHERE d.id = %s", (device_id,)).fetchone() or (None, None)


def _use_spec(c, device_id: int, asset_id: int, old_id: int | None, spec: tuple) -> dict | None:
    """设备和它的台账记成规格 spec；和原来的规格 old_id（换型号之前取的：换型号时触发器已经先把 spec_id 换了）不同才重写额定值，
    同规格换一台硬件额定值不动。返回给审计的改前 / 改后。"""
    c.execute("UPDATE device_asset SET spec_id = %s WHERE id = %s AND spec_id IS DISTINCT FROM %s", (spec[0], asset_id, spec[0]))
    rated = c.execute("SELECT rated FROM device WHERE id = %s", (device_id,)).fetchone()[0]
    if old_id == spec[0]:   # 老设备没记规格的补上（触发器一起记下参数，以后才提示得出更新），额定值不动
        c.execute("UPDATE device SET spec_id = %s WHERE id = %s AND spec_id IS NULL", (spec[0], device_id))
        return None
    _spec_usable(spec[2])
    new = device_spec.replaced(rated, spec[2])
    c.execute("UPDATE device SET spec_id = %s, rated = %s, spec_rated = %s WHERE id = %s", (spec[0], Jsonb(new), Jsonb(spec[2]), device_id))
    return {"spec_id": spec[0], "old_spec_id": old_id, "rated_before": rated, "rated_after": new}


def _drop_spec_rated(c, device_id: int):
    """原位更换换了型号、开关 MODEL_SPEC 关着（开着时见 _use_spec）：设备 rated 是从非默认规格抄来的（P2-01b 配入时），清掉，不把旧规格的额定参数留给新型号的设备。
    规格由 99zr 的触发器换到新型号的默认规格。开关 CATEGORY_FORMS 开时保留表单写的键（接线方式 / 变比 / 接入方式是现场装法，
    不随硬件型号变；同名键配入时本就以表单为准）；关时和 P2-03b 之前一样整个清成 {}。"""
    if not category_forms.enabled():
        c.execute("UPDATE device SET rated = '{}' WHERE id = %s AND spec_id IN (SELECT id FROM model_spec WHERE suffix <> '')", (device_id,))
        return
    c.execute("UPDATE device SET rated = (SELECT coalesce(jsonb_object_agg(k, v), '{}') FROM jsonb_each(rated) e(k, v) WHERE k = ANY(%s)) "
              "WHERE id = %s AND spec_id IN (SELECT id FROM model_spec WHERE suffix <> '')", (list(category_forms.FORM_RATED_KEYS), device_id))


def _reserved(params: dict | None, keys: frozenset, what: str):
    """保留字段写时就拒（第 7 段遗留：原先只在拼包时报）。"""
    bad = sorted(set(params or {}) & keys)
    if bad:
        raise ApiError(422, f"{what} params 不能含保留字段 {', '.join(bad)}", "config_invalid")


def _compat(driver: str | None, content: dict | None):
    """点表协议和总线驱动要匹配（如 LoRaWAN 点表不能挂 Modbus 总线），写时就拒。"""
    if driver is None or content is None:
        return
    t = siteconf.transport_of(content)
    if driver not in siteconf.TRANSPORT_BUS_DRIVERS.get(t, ()):
        raise ApiError(422, f"点表协议 {t} 不能挂到 {driver} 总线", "config_invalid")


def _check_cfg(driver: str | None, conn: dict, ov: dict, content: dict | None, params: dict | None = None):
    _reserved(params, siteconf.DEVICE_RESERVED, "设备")
    _compat(driver, content)
    errs = siteconf.check_overrides(ov, content)
    if errs:
        raise ApiError(422, "；".join(errs), "override_not_allowed")
    if "uc100_split" in (ov.get("params") or {}):   # 覆盖能改掉点表的分表标志，通道就全错位了
        raise ApiError(422, "分表标志（uc100_split）由点表决定，不能在设备上改", "override_not_allowed")
    if driver is not None:
        errs = siteconf.check_conn(driver, conn)
        errs = errs or cfgcheck.uc100_device_errs(conn, content)
        if not errs and cfgcheck.uc100_split(content) and not registry.uc100_split_on():
            errs = ["一个 UC100 接多块表的功能没开（UC100_SPLIT）"]
        if errs:
            raise ApiError(422, "；".join(errs), "config_invalid")
    elif conn:
        raise ApiError(422, "没选总线不能填地址参数", "config_invalid")


def _addr_conflict(c, bus_id: int | None, driver: str | None, conn: dict, self_id: int | None):
    key = siteconf.ADDR_KEY.get(driver or "")
    if bus_id is None or key is None:
        return
    rows = c.execute("SELECT code, conn FROM device WHERE bus_id = %s AND status = 'active' AND lower(conn->>%s) = lower(%s) "
                     "AND id IS DISTINCT FROM %s ORDER BY id", (bus_id, key, str(conn.get(key)), self_id)).fetchall()
    for code, other in rows:   # UC100 分表：同一个 DevEUI 下通道不重叠就能并存
        if not (key == "dev_eui" and cfgcheck.uc100_share(conn.get("channel_start"), other.get("channel_start"))):
            raise ApiError(422, f"同一总线上 {key}={conn.get(key)} 已被设备 {code} 占用"
                           + ("（通道重叠）" if conn.get("channel_start") is not None else ""), "config_invalid")


def _precreate_points(c, tenant: str, did: int, content: dict | None):
    for p in (content or {}).get("points", []):
        if not registry.is_custom(p["key"]):
            c.execute("INSERT INTO point (tenant_id, device_id, key, unit) VALUES (%s, %s, %s, %s) ON CONFLICT (device_id, key) DO NOTHING",
                      (tenant, did, p["key"], p.get("unit", "")))
            continue
        # 自定义点（P2-32）：名称、单位不在字典里，实时页 / 历史曲线按 point.name / unit 显示，归点表管（平台没有改测点名的入口），
        # 换点表版本时跟着改。newco_api 的 UPDATE (name, unit) 权限见迁移 99zy
        c.execute("INSERT INTO point (tenant_id, device_id, key, unit, name) VALUES (%s, %s, %s, %s, %s) "
                  "ON CONFLICT (device_id, key) DO UPDATE SET name = EXCLUDED.name, unit = EXCLUDED.unit "
                  "WHERE (point.name, point.unit) IS DISTINCT FROM (EXCLUDED.name, EXCLUDED.unit)",
                  (tenant, did, p["key"], str(p.get("unit") or ""), str(p.get("name") or "").strip()))
    # 预期周期按测点所在 poll 的实际周期写（缺省 1 s 会让看板误报「未更新」）；同口径见 siteconf.point_intervals
    siteconf.sync_point_intervals(c, did)


def _asset_event(c, P, aid: int, action: str, frm: str | None, to: str, sid: int, did: int | None, agent, detail: dict):
    c.execute("INSERT INTO device_asset_event (asset_id, action, from_status, to_status, agent_id, station_id, device_id, actor_id, detail) "
              "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)", (aid, action, frm, to, agent, sid, did, P.user["id"], Jsonb(detail)))


# ---------- 模型 ----------
class BusOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"code": "rs485-a", "driver": "modbus_rtu", "params": {"link": "serial", "port": "/dev/rs485-a", "baudrate": 9600}, "devices": 3}]})
    code: str = _F("总线编码（= 配置包 buses[].id）")
    driver: str = _F("驱动：modbus_rtu / modbus_tcp / lorawan_ug65 / miot_plug")
    params: dict[str, Any] = _F("驱动参数（串口、主机、主题等；密码只写环境变量名）")
    devices: int = _F("挂在这条总线上的在用设备数")


class ConfigRef(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"id": 12, "seq": 3, "cfg_version": "a1b2c3d4e5f6", "created_at": "2026-11-16T10:00:00+08:00"}]})
    id: int = _F("版本 id")
    seq: int = _F("序号（每个网关单调递增）")
    cfg_version: str = _F("内容哈希前 12 位")
    created_at: str = _F("提交时间")


class DraftCheck(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"ok": True, "errors": [], "cfg_version": "a1b2c3d4e5f6"}]})
    ok: bool = _F("草稿能否提交成版本")
    errors: list[str] = _F("问题清单（指到设备 / 总线 / 地址）")
    cfg_version: str | None = _F("草稿拼出的配置包哈希；和最新版本相同 = 没有未提交的变更")


class GatewayConfigOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"id": "gw-7k3m9q", "config_source": "db", "project_id": 3, "buses": [{"code": "rs485-a", "driver": "modbus_rtu", "params": {"link": "serial", "port": "/dev/rs485-a", "baudrate": 9600}, "devices": 3}], "draft": {"ok": True, "errors": [], "cfg_version": "a1b2c3d4e5f6"}, "latest": {"id": 12, "seq": 3, "cfg_version": "a1b2c3d4e5f6", "created_at": "2026-11-16T10:00:00+08:00"}, "desired_config_id": None}]})
    id: str = _F("网关编号")
    config_source: str = _F("yaml = 只读（YAML 管理）；db = 管理平台编辑")
    project_id: int = _F("项目 id")
    buses: list[BusOut] = _F("总线（每个网关最多 16 条，不分页）")
    draft: DraftCheck = _F("草稿校验")
    latest: ConfigRef | None = _F("最新提交的版本")
    desired_config_id: int | None = _F("期望版本 id（下发在第 11 段）")


class BusBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"code": "rs485-b", "driver": "modbus_rtu",
                                                                                "params": {"link": "serial", "port": "/dev/rs485-b", "baudrate": 9600}}]})
    code: Code = _F("总线编码")
    driver: Literal["modbus_rtu", "modbus_tcp", "lorawan_ug65", "miot_plug"] = _F("驱动")
    params: dict[str, Any] = _F("驱动参数", default_factory=dict)


class BusPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"params": {"link": "tcp", "host": "simulator-lab", "port": 5021}}]})
    params: dict[str, Any] = _F("驱动参数（整体替换）")


class PrevAsset(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"id": 57, "asset_code": "KD-EM-7Q3K9D", "status": "repair", "state": "repair",
                                                               "state_name": "维修中"}]})
    id: int = _F("台账 id（硬件详情页用）")
    asset_code: str = _F("资产编码")
    status: str | None = _F("台账状态 in_stock / allocated / installed / repair / scrapped；服务商看已不在自己名下的硬件时为 null")
    state: str = _F("给列表看的去向：idle 闲置（在库 / 已分配）/ repair 维修中 / scrapped 已报废 / installed 已装到别的设备上 / "
                    "elsewhere 已不在本服务商名下（只对服务商，不给现状）")
    state_name: str = _F("去向中文名")


ANY_JSON = {"type": ["string", "number", "boolean", "array", "object", "null"]}   # 额定参数的值没有固定类型


class SpecChange(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"key": "rated_kw", "old": 37, "new": 45}]})
    key: str = _F("额定参数的键")
    old: Any = _F("设备现在的值（没有为 null）", json_schema_extra=ANY_JSON)
    new: Any = _F("同步后的值（去掉为 null）", json_schema_extra=ANY_JSON)


class SpecUpdate(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"rated": {"rated_kw": 45}, "changes": [{"key": "rated_kw", "old": 37, "new": 45}]}]})
    rated: dict[str, Any] = _F("规格现在的额定参数；同步时原样带回来，期间又被改过就 409")
    changes: list[SpecChange] = _F("同步会改设备的哪几项")


class DeviceCfgOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"id": 101, "code": "meter-c2", "name": "2 号机电表", "kind": "meter", "status": "active", "managed_by": "db", "asset_id": 57, "asset_code": "AS-000057", "sn": "EM-2025-0412", "model_id": 12, "gateway_id": "gw-7k3m9q", "bus": "rs485-a", "conn": {"unit_id": 4}, "params": {}, "overrides": {}, "profile_id": 31}]})
    id: int = _F("项目设备 id（device.id）")
    code: str = _F("位号")
    name: str = _F("名称")
    kind: str = _F("旧分类 kind")
    status: str = _F("active / retired")
    managed_by: str = _F("yaml（只读）/ db")
    asset_id: int | None = _F("设备库资产 id")
    asset_code: str | None = _F("资产编码（列表里代替 SN 显示，点开是硬件详情）")
    sn: str | None = _F("铭牌序列号（选填；没填的是资产编码）")
    model_id: int | None = _F("型号 id")
    gateway_id: str | None = _F("网关")
    bus: str | None = _F("总线编码")
    conn: dict[str, Any] = _F("地址参数")
    params: dict[str, Any] = _F("其余实例参数")
    overrides: dict[str, Any] = _F("实例覆盖（白名单：params、points.{scale,range,interval_s,disabled}、byte_order）")
    profile_id: int | None = _F("钉住的点表版本 id")
    prev_asset: PrevAsset | None = _F("已移出的行：移出前那台硬件（最近一次移出 / 报废履历里的台账）和它现在的状态；在用的行、找不到履历的为 null",
                                      default=None)
    spec_id: int | None = _F("型号规格 id（开关 MODEL_SPEC 开时才有，下同）", default=None)
    spec_name: str | None = _F("规格的完整型号（默认规格 = 型号号）", default=None)
    rated: dict[str, Any] | None = _F("设备现在的额定值（诊断、实时页按它算）", default=None)
    spec_update: SpecUpdate | None = _F("型号参数有更新：规格的额定参数在这台设备上次写入之后改过；不自动改设备，点同步才改。没有更新、已移出、YAML 管理的为 null",
                                        default=None)


class DeviceCfgPage(listing.Page[DeviceCfgOut]):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [{"id": 101, "code": "meter-c2", "name": "2 号机电表", "kind": "meter", "status": "active", "managed_by": "db", "asset_id": 57, "asset_code": "AS-000057", "sn": "EM-2025-0412", "model_id": 12, "gateway_id": "gw-7k3m9q", "bus": "rs485-a", "conn": {"unit_id": 4}, "params": {}, "overrides": {}, "profile_id": 31}], "page": 1, "page_size": 20, "total": 1}]})


class CustomerAsset(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"model_id": 12, "sn": "AC-2023-0081"}]})
    model_id: int = _F("型号 id")
    sn: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] | None = _F("SN（选填）", default=None)


class ModelAsset(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"model_id": 12, "ownership": "platform"}]})
    model_id: int = _F("型号 id（已启用）")
    ownership: Literal["platform", "customer"] = _F("硬件归属：platform 平台供货（缺省）/ customer 客户自有（移出即报废）", default="platform")
    sn: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] | None = _F("铭牌序列号（选填；不填用资产编码）", default=None)
    spec_id: int | None = _F("规格 id（选填，P2-01b，开关 MODEL_SPEC 关时传了 422）：须属于该型号且启用；额定参数抄到设备的 rated，"
                             "规格指定了点表用法时按它取点表。不填 = 默认规格", default=None)


class FormFields(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"wiring": "3P4W", "ct_ratio": 40}]})
    wiring: Literal["1P2W", "3P3W", "3P4W"] | None = _F("电表接线方式（电表必填，和型号相数对得上）", default=None)
    ct_ratio: float | None = _F("互感器变比（型号外接互感器时必填，例如 200/5 填 40）", default=None, gt=0, le=100000)
    area_id: int | None = _F("所在区域 / 房间（本项目的；温控器必填）", default=None)
    measures_device_id: int | None = _F("传感器测的是哪台设备（本项目在用的）", default=None)
    access: Literal["rs485", "ai_channel", "lora_direct", "lora_node"] | None = _F(
        "传感器接入方式（传感器必填）：rs485 直连 485、lora_direct LoRa 直连（都要选网关和总线）/ "
        "ai_channel 接在采集模块通道上、lora_node 挂在 LoRa 节点下（都不接网关）", default=None)


class AssignBodyV0(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"model": {"model_id": 12, "ownership": "platform"}, "code": "meter-c2",
                                                                                "name": "2 号机电表", "gateway_id": "gw-7k3m9q", "bus": "rs485-a",
                                                                                "conn": {"unit_id": 4}}]})
    model: ModelAsset | None = _F("直接选型号（主路径）：一步建台账记录（自动生成资产编码）并配入本项目；model / asset_id / customer 三选一", default=None)
    asset_id: int | None = _F("设备库里已分配给本项目服务商的设备（把移出后闲置的硬件再装回去）", default=None)
    customer: CustomerAsset | None = _F("登记客户原有设备（同 model 且 ownership = customer，保留兼容）", default=None)
    code: Code = _F("位号（站内唯一）")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)] = _F("名称")
    gateway_id: str | None = _F("采集网关（被测设备不填）", default=None)
    bus: Code | None = _F("总线编码", default=None)
    conn: dict[str, Any] = _F("地址参数（按驱动）", default_factory=dict)
    params: dict[str, Any] = _F("其余实例参数", default_factory=dict)
    overrides: dict[str, Any] = _F("实例覆盖", default_factory=dict)
    profile_id: int | None = _F("点表版本；不填取型号最新已发布", default=None)


class AssignBody(AssignBodyV0):
    form: FormFields | None = _F("按型号类别的表单族多填的字段（开关 CATEGORY_FORMS 开时才收，开时按表单族校验必填；"
                                 "关时带了（null 也算）按 P2-03b 之前的模型报「未知字段」422）", default=None)

    @model_validator(mode="wrap")
    @classmethod
    def _off_gate(cls, data, handler):
        return category_forms.off_gate(AssignBodyV0, data, handler)


class DevicePatch(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"conn": {"unit_id": 4}, "overrides": {"byte_order": "CDAB", "points": {"p_kw": {"scale": 0.001}}}}]})
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)] | None = _F("名称", default=None)
    bus: Code | None = _F("总线编码", default=None)
    conn: dict[str, Any] | None = _F("地址参数（整体替换）", default=None)
    params: dict[str, Any] | None = _F("其余实例参数（整体替换）", default=None)
    overrides: dict[str, Any] | None = _F("实例覆盖（整体替换）", default=None)
    profile_id: int | None = _F("点表版本（同型号已发布）", default=None)


class RemoveBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"confirm": "meter-c2", "reason": ""}]})
    confirm: str = _F("输入位号确认")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = _F("原因（客户设备移出即报废，必填）", default="")


class RestoreBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"bus": "rs485-a", "reason": "误移出"}]})
    bus: Code | None = _F("总线编码。接网关的设备必填（移出时总线已清空，要重新指定）；没接网关的被测设备不能填", default=None)
    conn: dict[str, Any] | None = _F("地址参数（整体替换）。不填用移出前留着的；地址被别的设备占用时用它换地址", default=None)
    asset_id: int | None = _F("选填，一般不用：原硬件已不可用时不填 = 按型号自动新建台账记录；填了 = 换一台已分配给本项目服务商的同型号硬件。"
                              "原硬件还能用时带了就 409（带原台账 id 也一样）；客户自有设备不能填（自动新建台账记录）", default=None)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = _F("原因（选填，记进操作日志和设备库履历）", default="")
    spec_id: int | None = _F("带 asset_id 换硬件时，换上的是哪个规格（选填，开关 MODEL_SPEC 关时传了 422）；不填 = 台账上记的", default=None)
    confirm_multi_total: bool = _F("移回的是总表、本项目已有在用的总表时要带 true（多路进线确认）；不带 → 409 multi_total_confirm", default=False)


class ReplaceBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"asset_id": 58, "old_to": "repair", "reason": "通讯故障"}]})
    asset_id: int | None = _F("换上的设备（已分配给本项目服务商、同类别）；和 model 二选一", default=None)
    model: ModelAsset | None = _F("直接选型号和规格，自动建台账（同配入；开关 MODEL_SPEC 关时传了 422）；和 asset_id 二选一", default=None)
    spec_id: int | None = _F("带 asset_id 时换上的是哪个规格（选填，开关 MODEL_SPEC 关时传了 422）；不填 = 台账上记的。按型号换时填在 model 里", default=None)
    old_to: Literal["repair", "scrapped"] = _F("换下的设备去向：repair 维修中（默认）/ scrapped 报废", default="repair")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = _F("原因（报废必填）", default="")


class SyncSpecBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"rated": {"rated_kw": 45}}]})
    rated: dict[str, Any] = _F("页面上看到的规格参数（设备的 spec_update.rated）")


class SubmitBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"note": "加 2 号机电表"}]})
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = _F("说明", default="")


class ConfigOut(ConfigRef):
    model_config = ConfigDict(json_schema_extra={"examples": [{"id": 12, "seq": 3, "cfg_version": "a1b2c3d4e5f6", "created_at": "2026-11-16T10:00:00+08:00", "note": "加 2 号机电表", "rollback_of": None, "created_by": "张工", "created": True}]})
    note: str = _F("说明")
    rollback_of: int | None = _F("回滚来源版本 id")
    created_by: str | None = _F("提交人")
    created: bool = _F("true = 新建；false = 内容和最新版本相同，没有新建", default=True)


class ConfigDetail(ConfigOut):
    model_config = ConfigDict(json_schema_extra={"examples": [{"id": 12, "seq": 3, "cfg_version": "a1b2c3d4e5f6", "created_at": "2026-11-16T10:00:00+08:00", "note": "加 2 号机电表", "rollback_of": None, "created_by": "张工", "created": True, "content": {"schema": 1, "buses": [], "templates": {}, "profiles": {}, "devices": []}}]})
    content: dict[str, Any] = _F("配置包全文（不可变；前端拿两版做差异）")


class DeviceRestoreOut(DeviceCfgOut):
    model_config = ConfigDict(json_schema_extra={"examples": [{"id": 101, "code": "meter-c2", "name": "2 号机电表", "kind": "meter", "status": "active", "managed_by": "db", "asset_id": 57, "asset_code": "AS-000057", "sn": "EM-2025-0412", "model_id": 12, "gateway_id": "gw-7k3m9q", "bus": "rs485-a", "conn": {"unit_id": 4}, "params": {}, "overrides": {}, "profile_id": 31, "config_pending": False, "draft": {"ok": True, "errors": [], "cfg_version": "a1b2c3d4e5f6"}, "latest": {"id": 12, "seq": 3, "cfg_version": "a1b2c3d4e5f6", "created_at": "2026-11-16T10:00:00+08:00"}}]})
    config_pending: bool | None = _F("移回后还要不要「提交版本」并下发：true = 要，网关才会采这台设备（在此之前会报测点无数据）；"
                                     "false = 草稿和最新已提交的版本相同（移出后没再提交过新版本），不用再提交；null = 设备没接网关。"
                                     "网关从没提交过版本（latest 为 null）、草稿拼不出配置包（draft.cfg_version 为 null，原因见 draft.errors）、"
                                     "或移回已成功但读草稿出错（draft 为 null）时都是 true", default=None)
    draft: DraftCheck | None = _F("移回后该网关的草稿校验（同「网关配置草稿」接口的 draft）；设备没接网关、或移回成功后读草稿出错为 null", default=None)
    latest: ConfigRef | None = _F("该网关最新提交的版本；没提交过或设备没接网关为 null", default=None)


class ConfigPage(listing.Page[ConfigOut]):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [{"id": 12, "seq": 3, "cfg_version": "a1b2c3d4e5f6", "created_at": "2026-11-16T10:00:00+08:00", "note": "加 2 号机电表", "rollback_of": None, "created_by": "张工", "created": True}], "page": 1, "page_size": 20, "total": 1}]})


class OkOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"ok": True}]})
    ok: bool = _F("成功")


# ---------- 总线 ----------
def _draft_latest(c, gid: str) -> tuple[dict, dict | None]:
    """网关的草稿校验结果（从库现拼配置包）和最新提交的版本。两者 cfg_version 相同 = 没有未提交的变更。"""
    pack, errs = siteconf.build_pack(c, gid)
    lt = c.execute("SELECT id, seq, cfg_version, created_at FROM gateway_config WHERE gateway_id = %s ORDER BY seq DESC LIMIT 1",
                   (gid,)).fetchone()
    return ({"ok": not errs, "errors": errs, "cfg_version": siteconf.pack_version(pack) if pack else None},
            {"id": lt[0], "seq": lt[1], "cfg_version": lt[2], "created_at": lt[3].isoformat()} if lt else None)


def _gw_out(c, g) -> dict:
    buses = [{"code": r[0], "driver": r[1], "params": r[2], "devices": r[3]} for r in c.execute(
        "SELECT b.code, b.driver, b.params, (SELECT count(*) FROM device d WHERE d.bus_id = b.id AND d.status = 'active') "
        "FROM gateway_bus b WHERE b.gateway_id = %s ORDER BY b.code", (g[0],))]
    draft, latest = _draft_latest(c, g[0])
    des = c.execute("SELECT desired_config_id FROM gateway WHERE id = %s", (g[0],)).fetchone()[0]
    return {"id": g[0], "config_source": g[2], "project_id": g[1], "buses": buses, "draft": draft, "latest": latest,
            "desired_config_id": des}


@router.get("/api/admin/gateways/{gateway_id}/device-config", tags=[T.DEVICES], response_model=GatewayConfigOut,
            summary="网关配置草稿", responses=_errs(), openapi_extra=_doc())
def gateway_device_config(gateway_id: Annotated[str, Path(description="网关编号")], request: Request):
    """总线、草稿校验（拼包 + 白名单 + 地址冲突）、最新版本。YAML 管理的网关也能看（只读）。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, False)
        return _gw_out(c, _gateway(c, sc, gateway_id))


@router.post("/api/admin/gateways/{gateway_id}/buses", status_code=201, tags=[T.DEVICES], response_model=OkOut, summary="加总线",
             responses=_errs((409, "YAML 管理的网关，或编码已存在"), (422, "参数不对")), openapi_extra=_doc(True))
def bus_create(gateway_id: Annotated[str, Path(description="网关编号")], body: BusBody, request: Request):
    """审计 device_config.bus_create。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)

        def go():
            with c.transaction():
                g = _gateway(c, sc, gateway_id, lock=True)
                stage.check(c, g[1])   # 跟进阶段不能配置网关和设备（PROJECT_STAGE_ENFORCE=1 时 409 project_lead）
                _writable_gw(g)
                _reserved(body.params, siteconf.BUS_RESERVED, "总线")
                if c.execute("SELECT count(*) FROM gateway_bus WHERE gateway_id = %s", (g[0],)).fetchone()[0] >= siteconf.MAX_BUSES:
                    raise ApiError(422, f"每个网关最多 {siteconf.MAX_BUSES} 条总线", "config_invalid")
                c.execute("INSERT INTO gateway_bus (gateway_id, code, driver, params) VALUES (%s, %s, %s, %s)",
                          (g[0], body.code, body.driver, Jsonb(body.params)))
                audit(c, request, "device_config.bus_create", "gateway", g[0], body.model_dump())
        _guard(go)
    return {"ok": True}


@router.patch("/api/admin/gateways/{gateway_id}/buses/{code}", tags=[T.DEVICES], response_model=OkOut, summary="改总线参数",
              responses=_errs((409, "YAML 管理的网关")), openapi_extra=_doc(True))
def bus_patch(gateway_id: Annotated[str, Path(description="网关编号")], code: Annotated[str, Path(description="总线编码")],
              body: BusPatch, request: Request):
    """审计 device_config.bus_update。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)

        def go():
            with c.transaction():
                g = _gateway(c, sc, gateway_id, lock=True)
                stage.check(c, g[1])   # 跟进阶段不能配置网关和设备（PROJECT_STAGE_ENFORCE=1 时 409 project_lead）
                _writable_gw(g)
                _reserved(body.params, siteconf.BUS_RESERVED, "总线")
                r = c.execute("UPDATE gateway_bus SET params = %s, updated_at = now() WHERE gateway_id = %s AND code = %s RETURNING id",
                              (Jsonb(body.params), g[0], code)).fetchone()
                if not r:
                    raise ApiError(404, "总线不存在", "not_found")
                audit(c, request, "device_config.bus_update", "gateway", g[0], {"code": code, "params": body.params})
        _guard(go)
    return {"ok": True}


@router.delete("/api/admin/gateways/{gateway_id}/buses/{code}", tags=[T.DEVICES], response_model=OkOut, summary="删总线",
               responses=_errs((409, "YAML 管理的网关，或还有设备挂着")), openapi_extra=_doc(True))
def bus_delete(gateway_id: Annotated[str, Path(description="网关编号")], code: Annotated[str, Path(description="总线编码")],
               request: Request):
    """还有设备行引用这条总线（device.bus_id，不分状态）→ 409。经「移出项目」移出的设备挡不住：移出时 bus_id 已清空，
    所以不再用的总线可以清理。审计 device_config.bus_delete。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)

        def go():
            with c.transaction():
                g = _gateway(c, sc, gateway_id, lock=True)
                stage.check(c, g[1])
                _writable_gw(g)
                b = _bus(c, g[0], code)
                if c.execute("SELECT 1 FROM device WHERE bus_id = %s LIMIT 1", (b[0],)).fetchone():
                    raise ApiError(409, "这条总线上还有设备，先改到别的总线或移出", "state_changed")
                c.execute("DELETE FROM gateway_bus WHERE id = %s", (b[0],))
                audit(c, request, "device_config.bus_delete", "gateway", g[0], {"code": code})
        _guard(go)
    return {"ok": True}


# ---------- 项目设备 ----------
DEV_COLS = ("d.id, d.code, d.name, d.kind, d.status, d.managed_by, d.asset_id, a.asset_code, a.sn, d.model_id, d.gateway_id, b.code, "
            "d.conn, d.params, d.overrides, d.profile_id, pa.id, pa.asset_code, pa.status, pa.agent_id")
# 已移出的行带上移出前那台硬件：同 _restore_asset，认最近一条 remove / scrap 履历（移出时写的，只追加）
DEV_FROM = ("device d LEFT JOIN device_asset a ON a.id = d.asset_id LEFT JOIN gateway_bus b ON b.id = d.bus_id "
            "LEFT JOIN LATERAL (SELECT e.asset_id FROM device_asset_event e WHERE d.status = 'retired' AND e.device_id = d.id "
            "AND e.action IN ('remove', 'scrap') ORDER BY e.id DESC LIMIT 1) pe ON true LEFT JOIN device_asset pa ON pa.id = pe.asset_id")
DEV_SORTS: listing.Sorts = {
    "code": (listing.SortKey("d.code", False, "str"), listing.SortKey("d.id", False)),
    "-code": (listing.SortKey("d.code", True, "str"), listing.SortKey("d.id", True)),
    "-created_at": (listing.SortKey("d.created_at", True, "time"), listing.SortKey("d.id", True)),
    "created_at": (listing.SortKey("d.created_at", False, "time"), listing.SortKey("d.id", False)),
}
DEV_KEYS = ("id", "code", "name", "kind", "status", "managed_by", "asset_id", "asset_code", "sn", "model_id", "gateway_id", "bus",
            "conn", "params", "overrides", "profile_id")


PREV_STATES = {"in_stock": ("idle", "闲置"), "allocated": ("idle", "闲置"), "repair": ("repair", "维修中"), "scrapped": ("scrapped", "已报废"),
               "installed": ("installed", "已装到别的设备上")}


def _dev_sql() -> tuple[str, str]:
    """(列, FROM)；开关 MODEL_SPEC 开时多带规格和额定值。"""
    if not api_admin_models.spec_enabled():
        return DEV_COLS, DEV_FROM
    return DEV_COLS + ", d.spec_id, ds.model_no, d.rated, d.spec_rated, ds.rated", DEV_FROM + " LEFT JOIN model_spec ds ON ds.id = d.spec_id"


def _dev_row(r, sc: authz.AdminScope | None = None) -> dict:
    out = dict(zip(DEV_KEYS, r))
    pid, pcode, pstatus, pagent, *sp = r[len(DEV_KEYS):]
    if sp:   # 开关关时不带这几个键，响应和以前一样（接口用 response_model_exclude_unset）
        spec_id, spec_name, rated, seen, spec_rated = sp
        ch = device_spec.pending(rated, seen, spec_rated) if out["status"] == "active" and out["managed_by"] == "db" else []
        out.update(spec_id=spec_id, spec_name=spec_name, rated=rated, spec_update={"rated": spec_rated, "changes": ch} if ch else None)
    if pid is None:
        out["prev_asset"] = None
    elif sc is not None and sc.kind != "platform" and pagent not in sc.agent_ids:
        # 服务商看不到已不在自己名下的硬件现在是什么状态（同 _restore_asset：设备库接口对范围外的硬件一律 404）
        out["prev_asset"] = {"id": pid, "asset_code": pcode, "status": None, "state": "elsewhere", "state_name": "已不在本服务商名下"}
    else:
        state, name = PREV_STATES.get(pstatus, (pstatus, pstatus))
        out["prev_asset"] = {"id": pid, "asset_code": pcode, "status": pstatus, "state": state, "state_name": name}
    return out


def _dev_out(c, did: int, sc: authz.AdminScope | None = None) -> dict:
    cols, frm = _dev_sql()
    return _dev_row(c.execute(f"SELECT {cols} FROM {frm} WHERE d.id = %s", (did,)).fetchone(), sc)


@router.get("/api/admin/projects/{station_id}/config-devices", tags=[T.DEVICES], response_model=DeviceCfgPage, response_model_exclude_unset=True,
            summary="项目设备（配置视图）", responses=_errs((400, "筛选或排序不对")), openapi_extra=_doc())
def config_devices(station_id: Annotated[int, Path(description="项目（站）id")], request: Request,
                   gateway_id: str | None = Query(None, max_length=40, description="网关编号"),
                   status: Literal["active", "retired"] | None = Query(None, description="active 在用 / retired 已移出；不传 = 全部"),
                   q: str | None = Query(None, max_length=80, description="位号或名称（包含匹配，不分大小写）"),
                   sort: str | None = Query(None, description="排序：code（默认）、created_at，前加 - 为倒序"),
                   params: listing.PageParams = Depends(listing.page_params)):
    """项目下的设备配置视图（含 YAML 管理的只读行和已移出的设备），页码分页，按网关 / 状态 / 关键字筛选。
    每行给资产编码（asset_code，列表用它代替 SN）；已移出的行另给 prev_asset：移出前那台硬件和它现在的去向（闲置 / 维修中 / 已报废 / 装到别处）。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, False)
        _station(c, sc, station_id)
        args: dict = {"sid": station_id, "gid": gateway_id, "st": status}
        conds = ["d.station_id = %(sid)s", "d.gateway_id = %(gid)s" if gateway_id else None, "d.status = %(st)s" if status else None,
                 listing.search_condition(("d.code", "d.name"), listing.parse_q(q), args)]
        sname = listing.parse_sort(sort, DEV_SORTS, "code")
        cols, frm = _dev_sql()
        return listing.fetch_page(c, cols=cols, from_sql=frm, conds=conds, args=args, keys=DEV_SORTS[sname], params=params,
                                  row=lambda r: _dev_row(r, sc))


@router.post("/api/admin/projects/{station_id}/config-devices", status_code=201, tags=[T.DEVICES], response_model=DeviceCfgOut, response_model_exclude_unset=True,
             summary="配入设备", responses=_errs((409, "设备不是已分配给本项目服务商、已装到别处、网关由 YAML 管理、位号重复"),
                                                  (422, "覆盖有白名单外的项、地址缺失或冲突、点表版本不对")), openapi_extra=_doc(True))
def config_device_assign(station_id: Annotated[int, Path(description="项目（站）id")], body: AssignBody, request: Request):
    """建 device 行（managed_by = db），按点表预建测点。三种给法：
    model（主路径）= 直接选型号，一步建台账记录（自动生成资产编码，硬件归属按 ownership，缺省平台供货）并直接算已安装，不经过入库和分配；
    asset_id = 设备库里已分配给本项目服务商的硬件（已分配 → 已安装），用来把闲置的硬件再装回去；customer = 客户原有设备（同 model + customer）。
    每台设备都有台账记录，REGISTRY_ENFORCE 照旧按它判断收不收数。记两条：设备库履历 install / register、审计 device_config.assign。"""
    if sum(x is not None for x in (body.model, body.asset_id, body.customer)) != 1:
        raise ApiError(422, "model、asset_id、customer 必须三选一", "validation_failed")
    forms = category_forms.enabled()
    new = body.model or body.customer
    own = body.model.ownership if body.model else "customer"
    spec_id = body.model.spec_id if body.model else None
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        P = authz.principal(c, request)
        _spec_gate(spec_id)

        def go():
            with c.transaction():
                s = _station(c, sc, station_id, lock=True)
                stage.check(c, s[0])
                if body.asset_id is not None:
                    a = c.execute("SELECT id, model_id, status, agent_id FROM device_asset WHERE id = %s FOR UPDATE", (body.asset_id,)).fetchone()
                    if not a or (sc.kind != "platform" and a[3] not in sc.agent_ids):
                        raise ApiError(404, "设备库里没有这台设备", "not_found")
                    if a[2] != "allocated":
                        raise ApiError(409, f"这台设备当前状态是 {a[2]}，只有「已分配」的能配入（已装到别的项目的要先移出）", "asset_unavailable")
                    if a[3] != s[3]:
                        raise ApiError(409, "这台设备没有分配给本项目的服务商", "asset_unavailable")
                    model_id = a[1]
                else:
                    model_vis.require_model(c, sc, new.model_id)   # 服务商：看不见、不存在的型号 403（P2-06a）
                    if not c.execute("SELECT 1 FROM device_model WHERE id = %s AND status = 'active'", (new.model_id,)).fetchone():
                        raise ApiError(422, "型号不存在或未启用", "config_invalid")
                    model_id = new.model_id
                model_vis.require_owner(c, s[3], [model_id])   # 私有型号只能配进归属服务商的站，平台也一样（P2-06a）
                kind, model_no = c.execute("SELECT c.legacy_kind, m.model_no FROM device_model m JOIN device_category c ON c.code = m.category_code "
                                           "WHERE m.id = %s", (model_id,)).fetchone()
                spec = _assign_spec(c, model_id, spec_id, body.asset_id)
                prof = _profile(c, model_id, body.profile_id, variant_id=spec[3] if spec else None)
                if prof is None and spec and spec[3] is not None:   # 规格指定的用法还没发布点表：别静默配成没有测点的设备
                    raise ApiError(422, "所选规格的点表用法还没有已发布的点表", "config_invalid")
                fk, mrated = c.execute("SELECT c.form_kind, m.rated FROM device_model m JOIN device_category c ON c.code = m.category_code "
                                       "WHERE m.id = %s", (model_id,)).fetchone() if forms else (None, None)
                bus = None
                if body.gateway_id is not None:
                    g = _gateway(c, sc, body.gateway_id, lock=True)
                    if g[1] != station_id:
                        raise ApiError(422, "网关不在本项目", "config_invalid")
                    _writable_gw(g)
                    if body.bus is None:
                        raise ApiError(422, "选了网关就要选总线", "config_invalid")
                    if prof is None:
                        raise ApiError(422, "这个型号没有已发布的点表，不能接到网关上采集", "config_invalid")
                    bus = _bus(c, g[0], body.bus)
                elif body.bus is not None:
                    raise ApiError(422, "选总线要先选网关", "config_invalid")
                _check_cfg(bus[1] if bus else None, body.conn, body.overrides, prof[1] if prof else None, body.params)
                _addr_conflict(c, bus[0] if bus else None, bus[1] if bus else None, body.conn, None)
                # 开关关时 SQL 和以前一字不差（spec_id 由 99zr 的触发器取默认规格，rated 留 {}）。开时写 spec_id、抄规格的 rated，
                # 默认规格也抄：不抄的话诊断会按缺省的 37 kW 算
                if spec:
                    _spec_usable(spec[2])
                sx = (", spec_id, rated", ", %s, %s", (spec[0], Jsonb(spec[2]))) if spec else ("", "", ())
                fv = category_forms.assign_values(c, fk, body.form.model_dump() if body.form else {}, mrated, station_id,
                                                  body.gateway_id, bus[1] if bus else None) if forms else {}
                did = c.execute(
                    "INSERT INTO device (tenant_id, station_id, code, name, kind, model, model_id, gateway_id, bus_id, conn, params, overrides, "
                    f"profile_id, managed_by{sx[0]}) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'db'{sx[1]}) RETURNING id",
                    (s[1], station_id, body.code, body.name, kind, model_no, model_id, body.gateway_id, bus[0] if bus else None, Jsonb(body.conn),
                     Jsonb(body.params), Jsonb(body.overrides), prof[0] if prof else None, *sx[2])).fetchone()[0]
                if body.asset_id is not None:
                    aid = body.asset_id
                    c.execute("UPDATE device_asset SET status = 'installed', station_id = %s, device_id = %s WHERE id = %s",
                              (station_id, did, aid))
                    _asset_event(c, P, aid, "install", "allocated", "installed", station_id, did, s[3], {"device_code": body.code})
                else:
                    sn = new.sn or None
                    aid = c.execute("INSERT INTO device_asset (model_id, sn, sn_source, ownership, status, agent_id, station_id, device_id, created_by"
                                    f"{', spec_id' if spec else ''}) VALUES (%s, coalesce(%s, 'PENDING-' || gen_random_uuid()), %s, %s, 'installed', "
                                    f"%s, %s, %s, %s{', %s' if spec else ''}) RETURNING id",
                                    (model_id, sn, "vendor" if sn else "platform", own, s[3], station_id, did, P.user["id"],
                                     *((spec[0],) if spec else ()))).fetchone()[0]
                    if not sn:
                        c.execute("UPDATE device_asset SET sn = asset_code WHERE id = %s", (aid,))
                    _asset_event(c, P, aid, "register", None, "installed", station_id, did, s[3],
                                 {"device_code": body.code, **({"customer": True} if own == "customer" else {}),
                                  **({"via": "model", "ownership": own} if body.model else {})})
                c.execute("UPDATE device SET asset_id = %s WHERE id = %s", (aid, did))
                if fv:   # 表单族多出来的字段（P2-03b）：区域、传感器测的设备、电表接线方式 / 变比（进 device.rated，不进配置包）
                    c.execute("UPDATE device SET area_id = coalesce(%s, area_id), measures_device_id = coalesce(%s, measures_device_id), "
                              "rated = rated || %s WHERE id = %s",
                              (fv.get("area_id"), fv.get("measures_device_id"), Jsonb(fv.get("rated") or {}), did))
                _precreate_points(c, s[1], did, prof[1] if prof else None)
                audit(c, request, "device_config.assign", "device", did, {"station_id": station_id, "asset_id": aid, "code": body.code,
                                                                          **({"ownership": own, "via": "model"} if body.model else {}),
                                                                          **({"spec_id": spec[0]} if spec else {}),
                                                                          **({"form": fv} if fv else {})})
                return did
        did = _guard(go)
        return _dev_out(c, did, sc)


@router.patch("/api/admin/config-devices/{device_id}", tags=[T.DEVICES], response_model=DeviceCfgOut, response_model_exclude_unset=True, summary="改项目设备配置",
              responses=_errs((409, "YAML 管理的设备 / 网关，或已移出"), (422, "覆盖白名单外、地址缺失或冲突、点表版本不对")), openapi_extra=_doc(True))
def config_device_patch(device_id: Annotated[int, Path(description="项目设备 id")], body: DevicePatch, request: Request):
    """只改草稿（device 行）；要生效得「提交版本」再下发。审计 device_config.update。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)

        def go():
            with c.transaction():
                d = _device(c, sc, device_id)
                stage.check(c, d["station_id"])
                cur = c.execute("SELECT d.name, b.code, d.conn, d.params, d.overrides FROM device d LEFT JOIN gateway_bus b ON b.id = d.bus_id "
                                "WHERE d.id = %s", (device_id,)).fetchone()
                name = body.name if body.name is not None else cur[0]
                conn = body.conn if body.conn is not None else cur[2]
                dparams = body.params if body.params is not None else cur[3]
                ov = body.overrides if body.overrides is not None else cur[4]
                bus_code = body.bus if body.bus is not None else cur[1]
                bus = None
                if d["gateway_id"]:
                    g = _gateway(c, sc, d["gateway_id"], lock=True)
                    _writable_gw(g)
                    bus = _bus(c, g[0], bus_code)
                    if body.bus is not None and category_forms.enabled():   # 换总线：传感器登记的接入方式要和新总线对得上
                        acc = c.execute("SELECT rated->>'access' FROM device WHERE id = %s", (device_id,)).fetchone()[0]
                        category_forms.check_access_bus(acc, bus[1])
                elif body.bus is not None:
                    raise ApiError(422, "设备没接网关，不能选总线", "config_invalid")
                prof = _profile(c, d["model_id"], body.profile_id if body.profile_id is not None else d["profile_id"], keep=d["profile_id"]) \
                    if d["model_id"] else None
                _check_cfg(bus[1] if bus else None, conn, ov, prof[1] if prof else None, dparams)
                _addr_conflict(c, bus[0] if bus else None, bus[1] if bus else None, conn, device_id)
                c.execute("UPDATE device SET name = %s, bus_id = %s, conn = %s, params = %s, overrides = %s, profile_id = %s WHERE id = %s",
                          (name, bus[0] if bus else None, Jsonb(conn), Jsonb(dparams), Jsonb(ov), prof[0] if prof else None, device_id))
                _precreate_points(c, d["tenant_id"], device_id, prof[1] if prof else None)
                audit(c, request, "device_config.update", "device", device_id, body.model_dump(exclude_none=True))
        _guard(go)
        return _dev_out(c, device_id, sc)


class PointMeasuresBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"measures_device_id": 205}]})
    measures_device_id: int | None = _F("这个测点量的是本项目哪台在用设备（例如采集模块的通道 → 压力变送器）；null = 清空")


class PointMeasuresOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"device_id": 101, "key": "p_tank", "measures_device_id": 205,
                                                               "measures_code": "pt-1"}]})
    device_id: int = _F("项目设备 id")
    key: str = _F("测点 key")
    measures_device_id: int | None = _F("计量对象设备 id")
    measures_code: str | None = _F("计量对象位号")


@router.patch("/api/admin/config-devices/{device_id}/points/{key}", tags=[T.DEVICES], response_model=PointMeasuresOut,
              summary="改测点的计量对象",
              responses=_errs((404, "功能未开启（CATEGORY_FORMS / PROJECT_DEVICE_CONFIG）、设备或测点不存在"),
                              (409, "YAML 管理的设备，或设备已移出；跟进阶段的项目（PROJECT_STAGE_ENFORCE）"),
                              (422, "计量对象不存在、不属于本项目、已移出或是这台设备自己")), openapi_extra=_doc(True))
def config_point_measures(device_id: Annotated[int, Path(description="项目设备 id")],
                          key: Annotated[str, Path(description="测点 key", max_length=64)], body: PointMeasuresBody, request: Request):
    """写 point.measures_device_id（P2-03b）：传感器接在采集模块某个通道上时，把这个通道的测点指到传感器。只能指本项目在用的设备，
    不能指自己；改动前后记审计 device_config.point_measures（内部类）。只改库里的测点，不进配置包，不用重新下发。"""
    if not category_forms.enabled():
        raise ApiError(404, "按表单族分表单未开启（CATEGORY_FORMS）", "feature_disabled")
    with A.pool.connection() as c:
        sc = _scope(c, request, True)

        def go():
            with c.transaction():
                d = _device(c, sc, device_id)
                stage.check(c, d["station_id"])
                p = c.execute("SELECT id, measures_device_id FROM point WHERE device_id = %s AND key = %s FOR UPDATE",
                              (device_id, key)).fetchone()
                if not p:
                    raise ApiError(404, f"设备 {d['code']} 没有测点 {key}", "not_found")
                mid = body.measures_device_id
                if mid is not None:
                    category_forms.same_station_device(c, mid, d["station_id"], self_id=device_id)
                if mid != p[1]:
                    c.execute("UPDATE point SET measures_device_id = %s WHERE id = %s", (mid, p[0]))
                    audit(c, request, "device_config.point_measures", "point", p[0],
                          {"device_id": device_id, "code": d["code"], "key": key, "before": p[1], "after": mid}, station_id=d["station_id"])
        _guard(go)
        r = c.execute("SELECT p.measures_device_id, m.code FROM point p LEFT JOIN device m ON m.id = p.measures_device_id "
                      "WHERE p.device_id = %s AND p.key = %s", (device_id, key)).fetchone()
        return {"device_id": device_id, "key": key, "measures_device_id": r[0], "measures_code": r[1]}


# 设备移出项目时，它名下还没恢复的告警一起关掉（决策记录 2026-12-08）：告警评估从此不再看这台设备（diag_task.IN_USE），
# 不关的话这些告警要等评估线程按「条件不成立」恢复，时间线上看不出原因；冷站场景规则那类缺数时保持打开的还会一直挂着。
# 关闭原因用现成的 other（不加迁移），原因写在备注里。
REMOVED_NOTE = "设备已移出"


def _close_alarms_on_remove(c, station_id: int, device_id: int) -> list[int]:
    """把这台设备名下未恢复的告警置为「已恢复 + 已关闭」，返回告警 id。和 device.status = retired 在同一个事务里。
    ended_at 和 closed_at 一条语句写：分两步的话提示级告警会先被触发器自动关成 auto_recovered，备注就写不上了。
    recovered / closed 两条时间线事件由触发器记（closed 事件带原因和备注）。关闭人留空 = 系统关闭（页面显示「系统」），
    是谁移出的设备记在操作日志 device_config.remove 里（closed_alarms = 关掉的告警 id）。
    不走 alarm_lifecycle.close()：它要求告警已恢复。
    只按 alarm.device_id 认（触发器按 subject 的设备位号填）；站级告警、网关告警（device_id 为空）不动，由评估线程照常处理。
    「未登记设备」不关：它只看入库拒收记录、不看设备表，网关还在报这台设备的话关了下一轮又会新开一条（多发一次通知）；
    网关停报后它自己恢复。"""
    rows = c.execute(
        "UPDATE alarm SET ended_at = now(), closed_at = now(), closed_by = NULL, close_reason = 'other', close_note = %s, updated_at = now() "
        "WHERE station_id = %s AND device_id = %s AND ended_at IS NULL AND rule <> 'unregistered_device' RETURNING id",
        (REMOVED_NOTE, station_id, device_id)).fetchall()
    return sorted(r[0] for r in rows)


def _drop_alarm_cache() -> None:
    with A._cache_lock:   # 总览 / 场景页的告警块缓存 5 s（同 api_admin_alarms._drop_diag_cache）
        for k in [k for k in A._cache if k.startswith("diag:")]:
            del A._cache[k]


def _scene_refs(c, station_id: int, dev_code: str) -> list[str]:
    """本站场景配置（config/scenes/{站码}.yaml）里引用这台设备或它的测点的地方；没有场景配置的站 → []。
    场景公式、场景告警按「位号:测点键」取数，不看设备状态：被引用的设备移出后，派生量会一直用它的旧数 / 缺数，
    场景告警还会给这台已移出的设备新开告警（移出时关不到）。所以被引用的不许移出，先改场景配置。
    算不算场景站：看板按 station.module（库里有值用库，没有按 stations.yaml），评估线程只按 stations.yaml；两边任一边会用场景配置就查。"""
    scene = A.scene_mod
    code, db_module = c.execute("SELECT code, module FROM station WHERE id = %s", (station_id,)).fetchone()
    if {db_module or scene.module_of(code), scene.module_of(code)} == {scene.DEFAULT_MODULE}:
        return []
    sc = scene.load_scene(code)
    if not sc:
        return []
    of_dev = lambda ref: str(ref).split(":", 1)[0] == dev_code   # noqa: E731
    # 趋势图里的 calc:xxx 是派生量不是设备：真有一台位号叫 calc 的设备也不该被它拦住
    of_series = lambda x: not str(x).startswith("calc:") and of_dev(x)   # noqa: E731
    out = [f"角色 {role}（测点 {ref}）" for role, ref in sc["refs"].items() if of_dev(ref)]
    out += [f"趋势图「{t.get('title', '')}」的曲线 {x}" for t in sc.get("trends") or [] for x in t.get("series") or [] if of_series(x)]
    out += sorted({f"告警规则 {r['rule']} 的告警对象" for r in sc.get("alarms") or [] if r.get("subject") and of_dev(r["subject"])})
    return out


@router.post("/api/admin/config-devices/{device_id}/remove", tags=[T.DEVICES], response_model=DeviceCfgOut, response_model_exclude_unset=True, summary="移出项目",
             responses=_errs((400, "confirm 不对，或客户设备没填原因"), (409, "YAML 管理，或设备 / 它的测点被本站场景配置引用")),
             openapi_extra=_doc(True))
def config_device_remove(device_id: Annotated[int, Path(description="项目设备 id")], body: RemoveBody, request: Request):
    """device.status = retired（行、测点、历史保留）；平台硬件回到「已分配」，客户设备移出即报废（§3.3，不能挪到别的项目）。
    设备（或它的测点）被本站场景配置引用（公式角色、趋势图曲线、场景告警对象）→ 409 scene_referenced，detail 写明是哪几处；
    没有场景配置的站不受影响。移错了用「移回项目」恢复。设备库履历 remove / scrap，审计 device_config.remove。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        P = authz.principal(c, request)
        done: dict = {}

        def go():
            with c.transaction():
                # 先拿这个站的「告警评估 / 设备移出」互斥锁，再锁设备行（_device 里的 FOR UPDATE）。顺序不能反：
                # 评估线程是先拿站锁、之后新开告警时外键检查要这台设备行的共享锁；这里要是先锁设备行再等站锁，两边会互相等（死锁）。
                # 拿到锁 = 正在跑的那一轮评估已经写完；本事务提交前这个站的评估不会开始下一轮，
                # 所以评估不会按改状态之前取的数，给这台设备新开一条关不到的告警。
                # 这一步还没判权限：只读出站 id 拿锁，不存在或看不到的设备由下面的 _device 照常报 404。
                if (row := c.execute("SELECT station_id FROM device WHERE id = %s", (device_id,)).fetchone()):
                    diag_task.lock_alarm_eval(c, row[0])
                d = _device(c, sc, device_id)
                if body.confirm != d["code"]:
                    raise ApiError(400, "confirm 要填这台设备的位号", "confirm_required")
                if (refs := _scene_refs(c, d["station_id"], d["code"])):
                    more = f" 等 {len(refs)} 处" if len(refs) > 5 else ""
                    raise ApiError(409, f"设备 {d['code']} 被本站场景配置引用，不能移出：{'；'.join(refs[:5])}{more}。先改场景配置去掉引用",
                                   "scene_referenced")
                if d["gateway_id"]:
                    _writable_gw(_gateway(c, sc, d["gateway_id"], lock=True))
                # 移出前挂在哪条总线：下面要清掉 bus_id，记进操作日志，移回时好知道原来挂哪条
                bus_code = c.execute("SELECT code FROM gateway_bus WHERE id = %s", (d["bus_id"],)).fetchone()[0] if d["bus_id"] else None
                if d["asset_id"]:
                    own = c.execute("SELECT ownership FROM device_asset WHERE id = %s FOR UPDATE", (d["asset_id"],)).fetchone()[0]
                    to = "scrapped" if own == "customer" else "allocated"
                    if to == "scrapped" and not body.reason:
                        raise ApiError(400, "客户设备移出即报废，要填原因", "confirm_required")
                    c.execute("UPDATE device_asset SET status = %s, station_id = NULL, device_id = NULL WHERE id = %s", (to, d["asset_id"]))
                    _asset_event(c, P, d["asset_id"], "remove" if to == "allocated" else "scrap", "installed", to, d["station_id"], device_id,
                                 d["agent_id"], {"device_code": d["code"], "reason": body.reason})
                c.execute("UPDATE device SET status = 'retired', bus_id = NULL, asset_id = NULL WHERE id = %s", (device_id,))
                closed = done["closed"] = _close_alarms_on_remove(c, d["station_id"], device_id)
                audit(c, request, "device_config.remove", "device", device_id,
                      {"asset_id": d["asset_id"], "reason": body.reason, "closed_alarms": closed, "bus": bus_code})
        _guard(go)
        if done.get("closed"):
            _drop_alarm_cache()
        return _dev_out(c, device_id, sc)


# ---------- 移回项目 ----------
ASSET_STATUS_NAMES = {"in_stock": "在库", "allocated": "已分配", "installed": "已安装", "repair": "维修中", "scrapped": "已报废"}


def multi_total_guard(c, station_id: int, device_id: int, confirmed: bool) -> list[str]:
    """把一块表设成 / 移回成在用总表前调（调用方已拿站锁，同站的写排成一队，并发时不会互相看不到）：
    本项目已有别的在用总表（energy_meter.is_total）时，没带确认 → 409 multi_total_confirm，响应顶层 total_meters 列出现有总表位号；
    带了确认放行（多路进线：总电量、总功率都按全部总表相加，决策记录 2026-12-10）。返回现有总表位号（没有时为空），调用方记进审计。"""
    codes = [r[0] for r in c.execute(
        f"SELECT code FROM device d WHERE station_id = %s AND kind = 'meter' AND status = 'active' AND id <> %s "
        f"AND {A.IS_TOTAL.format(d='d')} ORDER BY code", (station_id, device_id)).fetchall()]
    if codes and not confirmed:
        raise ApiError(409, f"本项目已有总表 {'、'.join(codes)}，多路进线请确认后再设", "multi_total_confirm",
                       extra={"total_meters": codes})
    return codes


def _meter_conflict(c, d: dict, measures_id: int | None, is_total: bool, confirmed: bool = False) -> list[str]:
    """移回电表前的两个跨行检查（都靠站锁和同站的移出 / 移回排队，两个并发的移回不会互相看不到）：
    同一台被测设备只能有一块在用的电表（两块的话机器清单的联结会把这台机出两行，电量算两遍）；
    移回总表时本站已有在用的总表 → 要带 confirm_multi_total（multi_total_guard，同改用电配置）。返回确认时现有的总表位号。"""
    if d["kind"] != "meter":
        return []
    if measures_id is not None:
        r = c.execute("SELECT m.code, t.code FROM device m JOIN device t ON t.id = m.measures_device_id "
                      "WHERE m.measures_device_id = %s AND m.kind = 'meter' AND m.status = 'active' AND m.id <> %s ORDER BY m.id LIMIT 1",
                      (measures_id, d["id"])).fetchone()
        if r:
            raise ApiError(409, f"被测设备 {r[1]} 已有在用的电表 {r[0]}，不能再移回 {d['code']}（同一台设备两块在用电表会重复计电量）；"
                                f"要用回这块表，先移出 {r[0]}", "meter_conflict")
    return multi_total_guard(c, d["station_id"], d["id"], confirmed) if is_total else []


def _restore_asset(c, sc, P, d: dict, agent, asset_id: int | None, reason: str) -> tuple[int, str, int | None, dict | None]:
    """把移回的设备接回设备库，返回 (台账 id, 来源, 原台账 id, 只给平台看的审计标记或 None)。来源：original 原硬件装回 / replaced 换了一台 / customer_new 客户设备新建台账 /
    platform_new 平台硬件已不可用、按型号新建台账。
    原台账 = 这台设备最近一条 remove / scrap 履历（移出时写的；履历只追加）。台账行按 id 顺序一次锁住。
    - 原硬件仍「已分配」给项目当前的服务商 → 装回（已分配 → 已安装），履历 install。
    - 平台硬件报修、报废，或项目换了服务商（原硬件已分配给别的服务商）、又没带 asset_id → 按设备的型号自动新建一条平台供货的台账记录
      （P1-09：不再要人去设备库挑一台），履历 register（detail.restore = true、restored_from = 原台账 id）。
      型号已停用（status = retired）→ 409；草稿型号照常（存量老设备挂草稿型号，移回沿用设备已绑的型号）。
      原硬件被收回入库或装到了别的设备上 → 不自动新建（实物可能还在现场，新建会让同一台实物有两条台账）→ 409，要带 asset_id 指定一台。
      以上按状态分只对看得见原硬件的人（平台管理员、原硬件在自己名下的服务商）。服务商看不见原硬件（不在其名下）且不是客户自有时
      → 一律自动新建，不看状态（决策 8：409 / 200 的差别不能泄露范围外硬件的状态，不变式优先于防重复）；带原台账 id → 404（同设备库）。
      这时响应和服务商看得见的履历都不带原硬件的状态，只在审计 detail 的 platform_only 里记「原硬件不可见、自动新建、原台账 id、当时状态」
      （列表和导出对非平台管理员去掉 platform_only）。重复台账靠平台侧对账发现。
      仍可带 asset_id 换一台已分配给本项目服务商的同型号硬件（兼容）；带的是原台账 id 而原硬件已不可用 → 409（不悄悄换成新记录）。
      不同型号不行（要重钉点表，那是「原位更换」的事）；原硬件还能用时带了 asset_id 一律 409（带的是原台账 id 也一样；
      要换硬件先移回再走「原位更换」）。
      409 的提示写明原硬件的现状（能走到这里的调用方都看得见原硬件）。
    - 客户自有设备：原台账移出时已报废（终态，触发器不许再改）→ 新建一条客户台账，SN 用新的资产编码（原 SN 留在报废那条上）；
      带了 asset_id 一律 409（哪怕恰好是原台账 id），判断在读 asset_id 那台硬件的任何属性之前。"""
    sid, did, code = d["station_id"], d["id"], d["code"]
    ev = c.execute("SELECT asset_id FROM device_asset_event WHERE device_id = %s AND action IN ('remove', 'scrap') ORDER BY id DESC LIMIT 1",
                   (did,)).fetchone()
    orig_id = ev[0] if ev else None
    rows = {r[0]: r for r in c.execute(
        "SELECT id, model_id, status, agent_id, ownership, asset_code FROM device_asset WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
        (sorted({x for x in (orig_id, asset_id) if x is not None}),)).fetchall()}
    o = rows.get(orig_id)
    o_usable = bool(o) and o[4] != "customer" and o[2] == "allocated" and o[3] == agent
    # 调用方看不看得见原硬件（决策 8）：服务商、原硬件不在其名下
    hidden = bool(o) and sc.kind != "platform" and o[3] not in sc.agent_ids
    # 不带 asset_id 时能自动新建：看得见的只有规划列的三种（报修、报废、项目换了服务商）；看不见的平台硬件一律新建
    o_auto = bool(o) and not o_usable and (o[2] in ("repair", "scrapped") or (o[2] == "allocated" and o[3] != agent)
                                           or (hidden and o[4] != "customer"))
    detail = {"device_code": code, "restore": True, "reason": reason}

    def install(aid: int, extra: dict) -> None:
        c.execute("UPDATE device_asset SET status = 'installed', station_id = %s, device_id = %s WHERE id = %s", (sid, did, aid))
        _asset_event(c, P, aid, "install", "allocated", "installed", sid, did, agent, {**detail, **extra})

    def register(own: str, extra: dict) -> int:
        """按设备的型号新建一条已安装的台账记录（资产编码由触发器生成，SN 先占位再改成资产编码）。"""
        if d["model_id"] is None:
            raise ApiError(409, "设备没有型号，不能新建台账记录", "asset_unavailable")
        if c.execute("SELECT 1 FROM device_model WHERE id = %s AND status = 'retired'", (d["model_id"],)).fetchone():
            raise ApiError(409, "设备的型号已停用，不能按型号新建台账记录" + (
                "（要接着用这台设备，请平台重新启用这个型号）" if own == "customer"
                else "；可带 asset_id 换一台已分配给本项目服务商的同型号硬件，或请平台重新启用这个型号"), "asset_unavailable")
        aid = c.execute("INSERT INTO device_asset (model_id, sn, sn_source, ownership, status, agent_id, station_id, device_id, created_by) "
                        "VALUES (%s, 'PENDING-' || gen_random_uuid(), 'platform', %s, 'installed', %s, %s, %s, %s) RETURNING id",
                        (d["model_id"], own, agent, sid, did, P.user["id"])).fetchone()[0]
        if api_admin_models.spec_enabled():   # 沿用设备的规格：插入时触发器记的是默认规格
            c.execute("UPDATE device_asset SET spec_id = d.spec_id FROM device d WHERE device_asset.id = %s AND d.id = %s AND d.spec_id IS NOT NULL",
                      (aid, did))
        c.execute("UPDATE device_asset SET sn = asset_code WHERE id = %s", (aid,))
        _asset_event(c, P, aid, "register", None, "installed", sid, did, agent, {**detail, **extra, "restored_from": orig_id})
        return aid

    if asset_id is not None and o and o[4] == "customer":
        raise ApiError(409, "客户自有设备移回时自动新建台账记录，不能带 asset_id", "asset_unavailable")
    still_usable = f"原硬件 {o[5]} 仍可用，移回不换硬件（不带 asset_id 即装回原硬件；要换走「原位更换」）" if o_usable else ""
    if asset_id is not None and asset_id == orig_id and o_usable:      # 带的就是原台账 id：同样算「原硬件还能用却带了 asset_id」
        raise ApiError(409, still_usable, "asset_unavailable")
    if asset_id is not None and asset_id != orig_id:
        a = rows.get(asset_id)
        if not a or (sc.kind != "platform" and a[3] not in sc.agent_ids):
            raise ApiError(404, "设备库里没有这台设备", "not_found")
        if o_usable:
            raise ApiError(409, still_usable, "asset_unavailable")
        if a[2] != "allocated" or a[3] != agent:
            raise ApiError(409, "换上的设备必须是「已分配」给本项目服务商的", "asset_unavailable")
        if a[1] != d["model_id"]:
            raise ApiError(409, "换上的设备型号和原来不同：移回只能换同型号（不同型号要重钉点表，走「原位更换」）", "asset_unavailable")
        install(a[0], {"replaces": orig_id})
        return a[0], "replaced", orig_id, None
    if not o:
        raise ApiError(409, "找不到这台设备移出前的硬件记录；带 asset_id 指定一台已分配给本项目服务商的同型号硬件", "asset_unavailable")
    if o[4] == "customer":
        return register("customer", {"customer": True}), "customer_new", orig_id, None
    if hidden and asset_id is not None:          # 带的是看不见的原台账 id：和设备库一样 404，不说它的状态
        raise ApiError(404, "设备库里没有这台设备", "not_found")
    if o_auto and asset_id is None:
        mark = {"original_hidden": True, "auto": True, "original_asset_id": orig_id, "original_status": o[2]} if hidden else None
        return register("platform", {"auto": True}), "platform_new", orig_id, mark
    if not o_usable:
        why = f"现在是「{ASSET_STATUS_NAMES.get(o[2], o[2])}」" if o[2] != "allocated" else "已不属于本项目当前的服务商"
        if not o_auto:
            why += "（实物可能还在用，不自动新建台账）"
        raise ApiError(409, f"原硬件 {o[5]} {why}，不能装回；可带 asset_id 换一台已分配给本项目服务商的同型号硬件", "asset_unavailable")
    install(o[0], {})
    return o[0], "original", orig_id, None


@router.post("/api/admin/config-devices/{device_id}/restore", tags=[T.DEVICES], response_model=DeviceRestoreOut, response_model_exclude_unset=True, summary="移回项目",
             responses=_errs((409, "设备本来就在用、YAML 管理、带的 asset_id 不能用 / 找不到移出前的硬件记录 / 原硬件被收回入库或装到别处 / 设备没有型号或型号已停用（retired，asset_unavailable）、"
                                   "被测设备已有在用电表（meter_conflict）、移回总表时本站已有在用总表又没带 confirm_multi_total（multi_total_confirm）、"
                                   "换上的硬件在台账里还绑着别的设备（already_exists，只可能是手工改过库）、"
                                   "和另一个同时进行的写操作互相等锁（conflict，没有生效，重试即可）"),
                             (422, "接网关的设备没给总线、总线不存在、地址缺失或被占用、点表版本不对")), openapi_extra=_doc(True))
def config_device_restore(device_id: Annotated[int, Path(description="项目设备 id")], body: RestoreBody, request: Request):
    """把已移出（status = retired）的设备移回项目：status 改回 active，重新挂总线（移出时清掉了），接回设备库台账。
    权限和可见范围同「移出项目」。总线 / 地址 / 点表的校验同「配入设备」；地址被占用时带 conn 换地址。
    台账：原硬件仍是「已分配」就装回；平台硬件报修、报废或项目换过服务商 → 按型号自动新建一条台账记录（型号已停用则 409）；
    原硬件被收回入库或装到了别的设备上 → 409，要带 asset_id 换一台同型号（任何不可用的情形都可以这样换）；客户自有设备新建一条台账记录。
    服务商看不见原硬件（不在其名下）时不按状态分，一律按型号新建（不泄露范围外硬件的状态），带原台账 id 404；型号只拦已停用（retired），草稿照常。
    移出时关掉的告警不重开、不补报：下一轮告警评估按现状重新判，设备没在上数会新开一条「测点无数据」。
    只改草稿，不提交配置版本、不下发：响应的 config_pending 说明还要不要「提交版本」并下发
    （草稿和最新版本相同才是 false；网关从没提交过版本、草稿拼不出来、或移回成功后读草稿出错，都是 true）。
    设备库履历 install / register（detail.restore = true），审计 device_config.restore。
    已知限制：移出后本站又配入了一台有同名测点的设备（比如换了新模块）时，旧设备移回后，站级按测点名取数的地方（告警 / 诊断的站级量）
    会指回设备 id 更小的那台，也就是旧的；接口不拦也不提示（误移出再移回时指回原来那台正是想要的，接口分不出这两种情况），由界面的确认框提示。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        P = authz.principal(c, request)
        _spec_gate(body.spec_id)
        if body.spec_id is not None and body.asset_id is None:
            raise ApiError(422, "没有换硬件（asset_id），不能指定规格", "validation_failed")

        def go():
            with c.transaction():
                # 拿锁顺序：站锁 → 设备行 → station 行（共享锁）→ 网关行 → 台账行（按 id）。
                # 移出是 站锁 → 设备行 → 网关行 → 台账行（见 config_device_remove），不拿 station 行；两边共有的四把先后相同，不能反。
                # 配入是 station 行（共享锁）→ 台账行 → 网关行：台账和网关的先后和这里相反，两个请求可能互相等，
                # 数据库会回滚其中一个，_guard 把它转成 409「请重试」（原位更换对配入本来就有同样的反序）。
                # 单看告警，移回不拿站锁也不会留下关不掉的告警；拿它是为了让同一个站的移出 / 移回排成一队：
                # 下面电表 / 总表的检查是「先查别的行、再改自己」，两个并发的移回不排队的话各自都看不到对方，会一起通过。
                # 这一步还没判权限：只读出站 id 拿锁，不存在或看不到的设备由下面的 _device 照常报 404。
                if (row := c.execute("SELECT station_id FROM device WHERE id = %s", (device_id,)).fetchone()):
                    diag_task.lock_alarm_eval(c, row[0])
                d = _device(c, sc, device_id, retired=True)
                stage.check(c, d["station_id"])   # 移回同配入：跟进阶段不能（PROJECT_STAGE_ENFORCE=1 时 409 project_lead）
                old_conn, dparams, measures_id, is_total = c.execute(
                    f"SELECT conn, params, measures_device_id, {A.IS_TOTAL.format(d='d')} FROM device d WHERE id = %s", (device_id,)).fetchone()
                # 项目当前的服务商：锁住 station 行再读（同配入），和「换服务商」排队，免得台账装回时服务商刚好在变
                agent = c.execute("SELECT agent_id FROM station WHERE id = %s FOR SHARE", (d["station_id"],)).fetchone()[0]
                conn = body.conn if body.conn is not None else old_conn
                bus = None
                if d["gateway_id"]:
                    g = _gateway(c, sc, d["gateway_id"], lock=True)
                    _writable_gw(g)
                    if body.bus is None:
                        raise ApiError(422, "接网关的设备移回要选总线（移出时已清空）", "config_invalid")
                    bus = _bus(c, g[0], body.bus)
                elif body.bus is not None:
                    raise ApiError(422, "设备没接网关，不能选总线", "config_invalid")
                # 点表版本沿用移出前钉的那个（停用的可沿用，草稿 → 422）；本来没钉的（被测设备）不新钉
                prof = _profile(c, d["model_id"], d["profile_id"], keep=d["profile_id"]) \
                    if d["model_id"] and d["profile_id"] is not None else None
                if bus and prof is None:
                    raise ApiError(422, "设备没有钉点表版本，不能接到网关上采集", "config_invalid")
                _check_cfg(bus[1] if bus else None, conn, d["overrides"], prof[1] if prof else None, dparams)
                _addr_conflict(c, bus[0] if bus else None, bus[1] if bus else None, conn, device_id)
                others = _meter_conflict(c, d, measures_id, is_total, body.confirm_multi_total)
                aid, source, orig, mark = _restore_asset(c, sc, P, d, agent, body.asset_id, body.reason)
                c.execute("UPDATE device SET status = 'active', bus_id = %s, conn = %s, asset_id = %s WHERE id = %s",
                          (bus[0] if bus else None, Jsonb(conn), aid, device_id))
                # 换上的硬件是别的规格：额定值跟着换。规格指定了另一种点表用法的要重钉点表，移回不做（同「不同型号」）
                cur_spec = _cur_spec(c, device_id)
                spec = _assign_spec(c, d["model_id"], body.spec_id, aid, cur_spec[0]) if d["model_id"] else None
                if spec and spec[3] != cur_spec[1]:
                    raise ApiError(409, "换上的规格用的点表用法和原来不同：移回不重钉点表，换一台同规格的硬件，或移回后走「原位更换」", "asset_unavailable")
                respec = _use_spec(c, device_id, aid, cur_spec[0], spec) if spec else None
                # 点表里的测点补齐、预期周期重算（同配入）。正常情况下是空操作：移出期间设备不能改、钉的点表版本内容不可变；
                # 只有测点行被手工删过时会补回来（test_pinned_profile_version 钉了这一点）。
                _precreate_points(c, d["tenant_id"], device_id, prof[1] if prof else None)
                audit(c, request, "device_config.restore", "device", device_id,
                      {"code": d["code"], "bus": body.bus, "conn": conn, "asset_id": aid, "asset_source": source,
                       "restored_from": orig, "reason": body.reason, **({"multi_total": others} if others else {}),
                       **({"platform_only": mark} if mark else {}), **({"spec": respec} if respec else {})}, station_id=d["station_id"])
                return d["gateway_id"], _dev_out(c, device_id, sc)      # 响应里的设备对象在事务里读：读不出来就整个回滚
        gid, out = _guard(go)
        out.update(config_pending=None, draft=None, latest=None)
        if gid:
            # 事务已经提交。这里再出错不能让请求报失败：设备其实已经移回了，用户重试只会得到 409「已在项目里」，
            # 还拿不到「要不要提交版本」的提示。所以记日志，按「还要提交版本并下发」返回（draft / latest 为 null）。
            try:
                draft, latest = _draft_latest(c, gid)
            except Exception:
                log.exception("移回成功，但读网关 %s 的配置草稿失败（设备 %s）", gid, device_id)
                out.update(config_pending=True)
            else:
                out.update(draft=draft, latest=latest,
                           config_pending=draft["cfg_version"] is None or latest is None or draft["cfg_version"] != latest["cfg_version"])
        return out


@router.post("/api/admin/config-devices/{device_id}/replace", tags=[T.DEVICES], response_model=DeviceCfgOut, response_model_exclude_unset=True, summary="原位更换",
             responses=_errs((409, "新设备不可用、不同类别、YAML 管理"), (422, "新型号点表不兼容（覆盖 / 地址）")), openapi_extra=_doc(True))
def config_device_replace(device_id: Annotated[int, Path(description="项目设备 id")], body: ReplaceBody, request: Request):
    """§3.4：device 行不变（曲线连续），换 asset_id；同类别（同 kind）才算更换，跨类别走移出 + 配入（Fable Q6）。
    换上的硬件：asset_id = 设备库里闲置的；model = 直接选型号和规格，自动建台账（开关 MODEL_SPEC）。
    型号变了、或新规格用的是另一种点表用法 → 重钉新的最新已发布点表，新点表里没有的测点覆盖清掉；要重新提交版本。
    规格变了 → 设备额定值换成新规格的（诊断、实时页随之按新值算），接线方式、变比等现场参数留着；规格没变，额定值不动。两条设备库履历 + 审计 device_config.replace。"""
    if body.old_to == "scrapped" and not body.reason:
        raise ApiError(400, "报废要填原因", "confirm_required")
    if (body.asset_id is None) == (body.model is None):
        raise ApiError(422, "asset_id、model 必须二选一", "validation_failed")
    _spec_gate(body.model, body.spec_id)
    if body.model and body.spec_id is not None:
        raise ApiError(422, "按型号更换时规格填在 model.spec_id 里", "validation_failed")
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        P = authz.principal(c, request)

        def go():
            with c.transaction():
                d = _device(c, sc, device_id)
                stage.check(c, d["station_id"])
                if d["gateway_id"]:
                    _writable_gw(_gateway(c, sc, d["gateway_id"], lock=True))
                old = c.execute("SELECT id, ownership FROM device_asset WHERE id = %s FOR UPDATE", (d["asset_id"],)).fetchone() if d["asset_id"] else None
                if body.model:
                    model_vis.require_model(c, sc, body.model.model_id)   # 同配入：看不见的型号 403
                    a = c.execute("SELECT NULL, m.id, 'new', %s::bigint, c.legacy_kind, m.category_code FROM device_model m "
                                  "JOIN device_category c ON c.code = m.category_code WHERE m.id = %s AND m.status = 'active'",
                                  (d["agent_id"], body.model.model_id)).fetchone()
                    if not a:
                        raise ApiError(422, "型号不存在或未启用", "config_invalid")
                else:
                    a = c.execute("SELECT a.id, a.model_id, a.status, a.agent_id, c.legacy_kind, m.category_code FROM device_asset a JOIN device_model m ON m.id = a.model_id "
                                  "JOIN device_category c ON c.code = m.category_code WHERE a.id = %s FOR UPDATE OF a", (body.asset_id,)).fetchone()
                    if not a or (sc.kind != "platform" and a[3] not in sc.agent_ids):
                        raise ApiError(404, "设备库里没有这台设备", "not_found")
                    if a[2] != "allocated" or a[3] != d["agent_id"]:
                        raise ApiError(409, "新设备必须是「已分配」给本项目服务商的", "asset_unavailable")
                model_vis.require_owner(c, d["agent_id"], [a[1]])   # 私有型号只能换进归属服务商的站（P2-06a）
                # 比实际类别（型号的 category_code），不比 legacy_kind：不同类别可能同落 other（关口 F Codex #5）
                cur = c.execute("SELECT category_code FROM device_model WHERE id = %s", (d["model_id"],)).fetchone() if d["model_id"] else None
                if (a[5] != cur[0]) if cur else (a[4] != d["kind"]):
                    raise ApiError(409, "不同类别不算更换：先移出再配入", "asset_unavailable")
                dropped: list[str] = []
                prof_id = d["profile_id"]
                cur_spec = _cur_spec(c, device_id)
                spec = _assign_spec(c, a[1], body.model.spec_id if body.model else body.spec_id, a[0], cur_spec[0])
                vid = spec[3] if spec else None
                if a[1] != d["model_id"] or (spec and vid != cur_spec[1]):
                    prof = _profile(c, a[1], None, variant_id=vid)
                    if prof is None and vid is not None:   # 同配入：别静默换成没有测点的设备
                        raise ApiError(422, "所选规格的点表用法还没有已发布的点表", "config_invalid")
                    if d["bus_id"] is not None and prof is None:
                        raise ApiError(422, "新型号没有已发布的点表，不能接在网关上", "config_invalid")
                    if d["bus_id"] is not None:
                        _compat(c.execute("SELECT driver FROM gateway_bus WHERE id = %s", (d["bus_id"],)).fetchone()[0], prof[1])
                        conn = c.execute("SELECT conn FROM device WHERE id = %s", (device_id,)).fetchone()[0] or {}
                        if e := cfgcheck.uc100_device_errs(conn, prof[1]):   # 不然换得上、但整台网关从此提交不了版本
                            raise ApiError(422, f"新型号的接法和现在不一样，不能直接更换：先移出再配入（{'；'.join(e)}）", "config_invalid")
                    prof_id = prof[0] if prof else None
                    ov = dict(d["overrides"])
                    keys = {p["key"] for p in (prof[1] if prof else {}).get("points", [])}
                    pts = {k: v for k, v in (ov.get("points") or {}).items() if k in keys}
                    dropped = sorted(set(ov.get("points") or {}) - set(pts))
                    if "points" in ov:
                        ov["points"] = pts
                    if spec is None:
                        _drop_spec_rated(c, device_id)
                    c.execute("UPDATE device SET model_id = %s, model = (SELECT model_no FROM device_model WHERE id = %s), profile_id = %s, overrides = %s "
                              "WHERE id = %s", (a[1], a[1], prof_id, Jsonb(ov), device_id))   # 型号文字跟着换（台账优先显示它）
                    _precreate_points(c, d["tenant_id"], device_id, prof[1] if prof else None)
                if old:
                    to = "scrapped" if old[1] == "customer" and body.old_to == "scrapped" else "repair"
                    c.execute("UPDATE device_asset SET status = 'repair', station_id = NULL, device_id = NULL WHERE id = %s", (old[0],))
                    if body.old_to == "scrapped":
                        c.execute("UPDATE device_asset SET status = 'scrapped' WHERE id = %s", (old[0],))
                        to = "scrapped"
                if body.model:
                    sn = body.model.sn or None
                    aid = c.execute("INSERT INTO device_asset (model_id, sn, sn_source, ownership, status, agent_id, station_id, device_id, created_by, spec_id) "
                                    "VALUES (%s, coalesce(%s, 'PENDING-' || gen_random_uuid()), %s, %s, 'installed', %s, %s, %s, %s, %s) RETURNING id",
                                    (a[1], sn, "vendor" if sn else "platform", body.model.ownership, d["agent_id"], d["station_id"], device_id,
                                     P.user["id"], spec[0] if spec else None)).fetchone()[0]
                    if not sn:
                        c.execute("UPDATE device_asset SET sn = asset_code WHERE id = %s", (aid,))
                else:
                    aid = a[0]
                    c.execute("UPDATE device_asset SET status = 'installed', station_id = %s, device_id = %s WHERE id = %s",
                              (d["station_id"], device_id, aid))
                if old:
                    _asset_event(c, P, old[0], "replace", "installed", to, d["station_id"], device_id, d["agent_id"],
                                 {"device_code": d["code"], "replaced_by": aid, "reason": body.reason})
                _asset_event(c, P, aid, "replace" if a[0] else "register", "allocated" if a[0] else None, "installed", d["station_id"], device_id, d["agent_id"],
                             {"device_code": d["code"], "replaces": old[0] if old else None, "dropped_overrides": dropped})
                c.execute("UPDATE device SET asset_id = %s WHERE id = %s", (aid, device_id))
                respec = _use_spec(c, device_id, aid, cur_spec[0], spec) if spec else None
                audit(c, request, "device_config.replace", "device", device_id,
                      {"old_asset_id": old[0] if old else None, "new_asset_id": aid, "old_to": body.old_to, "dropped_overrides": dropped,
                       **({"spec": respec} if respec else {})})
        _guard(go)
        return _dev_out(c, device_id, sc)


@router.post("/api/admin/config-devices/{device_id}/sync-spec", tags=[T.DEVICES], response_model=DeviceCfgOut, response_model_exclude_unset=True,
             summary="同步型号参数", responses=_errs((409, "已移出、YAML 管理；没有要同步的，或规格又被改过（state_changed，刷新后再看）")),
             openapi_extra=_doc(True))
def config_device_sync_spec(device_id: Annotated[int, Path(description="项目设备 id")], body: SyncSpecBody, request: Request):
    """型号规格的额定参数改过以后，把它写到这台已装设备上（开关 MODEL_SPEC，关时 404）。规格改了不会自动动设备，只在设备上提示 spec_update，
    人看过差别再点。现场的参数（接线方式、变比、接入方式、主机 / 备用）留着。立即生效，不用提交版本；历史数据不重算。审计 device_config.sync_spec。"""
    if not api_admin_models.spec_enabled():
        raise ApiError(404, "规格功能未开启（MODEL_SPEC）", "feature_disabled")
    with A.pool.connection() as c:
        sc = _scope(c, request, True)

        def go():
            with c.transaction():
                d = _device(c, sc, device_id)
                stage.check(c, d["station_id"])
                r = c.execute("SELECT d.rated, d.spec_rated, s.rated, s.id FROM device d JOIN model_spec s ON s.id = d.spec_id WHERE d.id = %s FOR SHARE OF s",
                              (device_id,)).fetchone()
                if not r or not device_spec.pending(*r[:3]):
                    raise ApiError(409, "这台设备的参数已经和型号一致，不用同步", "state_changed")
                if r[2] != body.rated:
                    raise ApiError(409, "型号参数刚刚又改过，请刷新后重新核对", "state_changed")
                _spec_usable(r[2])
                new = device_spec.synced(*r[:3])
                c.execute("UPDATE device SET rated = %s, spec_rated = %s WHERE id = %s", (Jsonb(new), Jsonb(r[2]), device_id))
                audit(c, request, "device_config.sync_spec", "device", device_id,
                      {"code": d["code"], "spec_id": r[3], "rated_before": r[0], "rated_after": new}, station_id=d["station_id"])
        _guard(go)
        return _dev_out(c, device_id, sc)


# ---------- 配置版本 ----------
CFG_COLS = "g.id, g.seq, g.cfg_version, g.created_at, g.note, g.rollback_of, u.login"
CFG_FROM = "gateway_config g LEFT JOIN users u ON u.id = g.created_by"
CFG_SORTS: listing.Sorts = {"-seq": (listing.SortKey("g.seq", True),), "seq": (listing.SortKey("g.seq", False),)}


def _cfg_row(r, created: bool = True) -> dict:
    return {"id": r[0], "seq": r[1], "cfg_version": r[2], "created_at": r[3].isoformat(), "note": r[4], "rollback_of": r[5],
            "created_by": r[6], "created": created}


@router.get("/api/admin/gateways/{gateway_id}/configs", tags=[T.DEVICES], response_model=ConfigPage, summary="配置版本列表",
            responses=_errs((400, "排序不对")), openapi_extra=_doc())
def gateway_configs(gateway_id: Annotated[str, Path(description="网关编号")], request: Request,
                    sort: str | None = Query(None, description="-seq（默认，新在前）/ seq"),
                    params: listing.PageParams = Depends(listing.page_params)):
    """网关已提交的配置版本（不可变），页码分页，默认新在前。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, False)
        g = _gateway(c, sc, gateway_id)
        sname = listing.parse_sort(sort, CFG_SORTS, "-seq")
        return listing.fetch_page(c, cols=CFG_COLS, from_sql=CFG_FROM, conds=["g.gateway_id = %(gid)s"], args={"gid": g[0]},
                                  keys=CFG_SORTS[sname], params=params, row=_cfg_row)


@router.get("/api/admin/gateways/{gateway_id}/configs/{seq}", tags=[T.DEVICES], response_model=ConfigDetail, summary="配置版本详情",
            responses=_errs((404, "版本不存在")), openapi_extra=_doc())
def gateway_config_get(gateway_id: Annotated[str, Path(description="网关编号")], seq: Annotated[int, Path(description="版本序号")], request: Request):
    """一个已提交版本的配置包全文（含说明、提交人）。两版差异由前端对两份 content 做。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, False)
        g = _gateway(c, sc, gateway_id)
        r = c.execute(f"SELECT {CFG_COLS}, g.content FROM {CFG_FROM} WHERE g.gateway_id = %s AND g.seq = %s", (g[0], seq)).fetchone()
        if not r:
            raise ApiError(404, "版本不存在", "not_found")
        return {**_cfg_row(r), "content": r[7]}


@router.post("/api/admin/gateways/{gateway_id}/configs", status_code=201, tags=[T.DEVICES], response_model=ConfigOut, summary="提交版本",
             responses=_errs((409, "YAML 管理的网关"), (422, "草稿校验不通过（detail 列出问题）")), openapi_extra=_doc(True))
def gateway_config_submit(gateway_id: Annotated[str, Path(description="网关编号")], body: SubmitBody, request: Request):
    """把该网关下的总线 + 设备 + 点表版本展开成配置包，校验通过后落成一条不可变的 gateway_config（seq + 1）。
    内容和最新版本相同 → 不新建，返回最新版本（created = false）。不下发（第 11 段）。审计 device_config.submit。"""
    with A.pool.connection() as c:
        sc = _scope(c, request, True)
        P = authz.principal(c, request)

        def go():
            with c.transaction():
                g = _gateway(c, sc, gateway_id, lock=True)
                stage.check(c, g[1])
                _writable_gw(g)
                pack, errs = siteconf.build_pack(c, g[0])
                if errs:
                    raise ApiError(422, errs, "config_invalid")
                ver = siteconf.pack_version(pack)
                lt = c.execute(f"SELECT {CFG_COLS} FROM {CFG_FROM} WHERE g.gateway_id = %s ORDER BY g.seq DESC LIMIT 1", (g[0],)).fetchone()
                if lt and lt[2] == ver:
                    return _cfg_row(lt, created=False)
                r = c.execute("INSERT INTO gateway_config (gateway_id, seq, cfg_version, content, note, created_by) "
                              "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id", (g[0], (lt[1] if lt else 0) + 1, ver, Jsonb(pack), body.note,
                                                                              P.user["id"])).fetchone()
                audit(c, request, "device_config.submit", "gateway", g[0], {"config_id": r[0], "cfg_version": ver})
                return _cfg_row(c.execute(f"SELECT {CFG_COLS} FROM {CFG_FROM} WHERE g.id = %s", (r[0],)).fetchone())
        return _guard(go)
