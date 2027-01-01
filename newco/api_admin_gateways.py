"""网关登记接口（设备与告警管理计划第 6 段，§2.4、§4.5、§6.2 网关行）。能力表 ADMIN_CAPS["gateways"]：
本段写接口只给平台管理员（登记、生成 / 重置账号、停用、启用）；服务商管理员和客户侧只读（详情里不给凭据和账号信息）。
服务商的「提交版本 / 下发 / 回滚」在第 11 段，届时 agent_admin 才升为 rw。

GET  /api/admin/gateways/{id}               网关详情（生命周期状态、配置来源、绑定的设备库资产；内部账号另带最近 10 条凭据签发记录）
POST /api/admin/gateways                    登记网关（平台）：平台生成 kd-gw-<6 位> 编号并同事务建台账记录；也可选一台在库 / 已分配的网关资产（编号 = 它的资产编码小写）
POST /api/admin/gateways/{id}/credentials   生成 / 重置 MQTT 账号（平台；MQTT_DB_AUTH=1 才可用）：直接返回开通包 zip，明文只此一次
POST /api/admin/gateways/{id}/disable       停用（平台）：从生成的 passwd / acl 里摘掉，凭据不吊销
POST /api/admin/gateways/{id}/enable        启用（平台）：有有效凭据（或是 .env 静态账号的老网关）→ active，否则 → pending
POST /api/admin/gateways/{id}/config-source 切换配置来源（平台；CONFIG_PUSH=1 才可用）：db = 平台管理，yaml = 切回本机
POST /api/admin/gateways/{id}/low-freq      登记 / 取消低频网关的上报周期（平台；UC100_SPLIT=1 才可用）

项目阶段（P1-07，newco/stage.py）：PROJECT_STAGE_ENFORCE=1 时跟进阶段的项目上登记网关、生成开通包、启用、切换配置来源 → 409 project_lead
（停用不拦）。

列表仍是 api_admin.gateways_list（页码分页，P6）。凭据历史数量小，放详情里限 10 条，不单开列表接口（暂定，按 Fable）。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import logging
import os
import re
import zipfile
from pathlib import Path as FsPath
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Path, Query, Request
from fastapi.responses import Response
from psycopg import errors as pg_errors
from pydantic import BaseModel, ConfigDict, Field

from . import api as A
from . import authz, codes, listing, model_vis, mqttauth, registry, stage
from .apidoc import T, perm
from .audit import audit
from .errors import ApiError, db_msg

log = logging.getLogger(__name__)

router = APIRouter()
FEATURE = "gateways"
RATE = "无单独限流（走全局会话鉴权）。"
GW_ALPHABET = codes.ALPHABET   # 小写 Crockford base32：不含 i l o u（编号生成和归一化在 codes.py）
# .env 静态账号的老网关（和 99r 迁移里设 active 的四个一致）：没有库里的凭据，启用时也回到 active
LEGACY_STATIC = frozenset({"gw-sim-01", "gw-sim-02", "gw-lab-01", "gw-chiller-01"})
LIFECYCLE_NAMES = {"pending": "已登记未开通", "active": "已开通", "disabled": "已停用"}
GwId = Path(..., pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$", description="网关编号（= MQTT 账号名）")
# 详情查找放宽：大写、省略 KD-GW- 前缀、o / i / l 写错都能找到（codes.gateway_lookup）；其余接口仍只认库里的小写编号
GwLookup = Path(..., pattern=r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,63}$", description="网关编号；不分大小写，可省略 KD-GW- 前缀、"
                                                                                 "o / i / l 按 0 / 1 / 1 认（老网关编号原样）")
ID_TAKEN = frozenset({"gateway_pkey", "device_asset_asset_code_key"})   # 编号撞号：网关主键或台账资产编码唯一约束
ID_TRIES = 5
GW_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")   # 同库里 gateway_id_chk


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


def _doc(write: bool = False) -> dict:
    return {**perm.admin(FEATURE, write), "x-rate-limit": RATE}


def _errs(*extra: tuple[int, str]) -> dict:
    out = {401: {"description": "未登录或会话过期"},
           403: {"description": "没有「网关」能力；登记、生成 / 重置账号、停用、启用只给平台管理员"}}
    out.update({c: {"description": d} for c, d in extra})
    return out


def _iso(t):
    return t.isoformat() if t is not None else None


def _platform(c, request) -> authz.AdminScope:
    sc = authz.principal(c, request).require_admin_scope(FEATURE, True)
    if sc.kind != "platform":
        raise ApiError(403, "只有平台管理员能登记网关、生成或重置账号、停用 / 启用", "forbidden")
    return sc


# ---------- 模型 ----------
class Ref(BaseModel):
    id: int | None = _F("id")
    code: str | None = _F("编码")
    name: str | None = _F("名称")


class AssetRef(BaseModel):
    id: int = _F("设备库资产 id")
    asset_code: str = _F("资产编码")
    sn: str | None = _F("SN")


class CredentialOut(BaseModel):
    id: int = _F("凭据 id（不含哈希和明文）")
    issued_at: str = _F("签发时间")
    issued_by: str | None = _F("签发人登录名")
    revoked_at: str | None = _F("吊销时间；空 = 当前有效")


class BrokerSync(BaseModel):
    ok: bool | None = _F("最近一次重写 passwd / acl 是否成功；null = 本进程还没写过")
    last_ok_at: str | None = _F("最近一次成功时间")
    last_error: str | None = _F("最近一次失败原因（重试 3 次后）")
    last_error_at: str | None = _F("最近一次失败时间")


class GatewayOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "id": "kd-gw-8m2q4t", "display_code": "KD-GW-8M2Q4T", "name": "1 号站房网关", "lifecycle": "active", "lifecycle_name": "已开通",
        "config_source": "yaml", "project": {"id": 3, "code": "st-demo-02", "name": "2 号站"},
        "asset": {"id": 57, "asset_code": "KD-GW-8M2Q4T", "sn": "RPI5-0042"},
        "created_at": "2026-11-16T21:30:00+08:00",
        "credentials": [{"id": 4, "issued_at": "2026-11-16T21:31:00+08:00", "issued_by": "platform-admin", "revoked_at": None}],
        "mqtt_db_auth": True, "first_seen_at": "2026-11-16T21:40:00+08:00", "first_seen_ip": "180.114.222.91",
        "last_ip": "180.114.222.91", "last_ip_at": "2026-11-17T08:02:00+08:00"}]})
    id: str = _F("网关编号（= MQTT 账号名；库里、主题、接口路径都用它，小写）")
    display_code: str = _F("显示用编号（只读）：平台编号 kd-gw-* 显示大写 KD-GW-*，老网关原样。界面、标签、开通包用它，前端不自己拼")
    name: str = _F("名称")
    lifecycle: str = _F("生命周期：pending 已登记未开通 / active 已开通 / disabled 已停用（在线与否见列表的 status）")
    lifecycle_name: str = _F("生命周期中文名")
    config_source: str = _F("采集配置来源：yaml（网关本机 YAML，现状）/ db（管理平台下发，第 11 段起）")
    project: Ref = _F("所在项目")
    asset: AssetRef | None = _F("绑定的设备库资产")
    created_at: str = _F("登记时间")
    credentials: list[CredentialOut] | None = _F("最近 10 条凭据签发记录（新在前）；只给平台 / 服务商管理员，客户侧不返回", default=None)
    mqtt_db_auth: bool | None = _F("服务端是否开启库生成账号（MQTT_DB_AUTH）；只给平台 / 服务商管理员", default=None)
    first_seen_at: str | None = _F("首次连上平台 broker 的时间（mosquitto 连接日志）；只给平台 / 服务商管理员", default=None)
    first_seen_ip: str | None = _F("首次连上时的来源 IP；只给平台 / 服务商管理员", default=None)
    last_ip: str | None = _F("最近一次连上的来源 IP（换了没见过的公网 IP 会开平台告警 gateway_new_ip，每天最多一条）；只给平台 / 服务商管理员", default=None)
    last_ip_at: str | None = _F("最近一次连上的时间；只给平台 / 服务商管理员", default=None)
    low_freq_period_s: int | None = _F("登记的低频上报周期（秒）；空 = 普通网关。只在开关 UC100_SPLIT=1 时有这个字段", default=None)
    broker_sync: BrokerSync | None = _F("broker 账号文件同步状态（本 api 进程）；只给平台 / 服务商管理员，且开启库生成账号时才有。"
                                        "停用 / 启用的响应里也带：ok=false 表示这次没同步到 broker，后台会每分钟重试", default=None)


class RegisterBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"station_id": 3, "name": "1 号站房网关", "config_source": "db"}]})
    station_id: int = _F("项目（站）id")
    asset_id: int | None = _F("可选：设备库里现成的网关资产 id（类别 edge_gateway，在库或已分配给该项目的服务商），网关编号 = 它的资产编码小写。"
                              "不填 = 平台生成编号并同事务建台账记录；和 model_id 不能同时填", default=None)
    model_id: int | None = _F("可选：网关硬件型号（类别 edge_gateway、已启用），只在不填 asset_id 时用；不填记在「未登记网关」占位型号下", default=None)
    name: str = _F("名称", min_length=1, max_length=60)
    config_source: Literal["db", "yaml"] | None = _F("采集配置来源：db = 平台管理（要 CONFIG_PUSH=1，否则 409 not_enabled）；"
                                                     "yaml = 本机 YAML；缺省 yaml", default=None)


class ConfigSourceBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"confirm_id": "gw-7k3m9q", "config_source": "db"}]})
    confirm_id: str = _F("输入网关编号确认（危险操作）", max_length=64)
    config_source: Literal["db", "yaml"] = _F("db = 平台管理（只收平台签名下发的配置）；yaml = 切回本机 YAML")


class LowFreqBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"period_s": 120}]})
    period_s: int | None = _F("这台网关实际多久来一批数据（秒，按到货后实测填）；null = 取消登记，按普通网关判", ge=31, le=600)


class ConfirmBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"confirm_id": "gw-7k3m9q"}]})
    confirm_id: str = _F("输入网关编号确认（危险操作）", max_length=64)


GW_SQL = """SELECT g.id, g.name, g.status, g.config_source, s.id, s.code, s.name, a.id, a.asset_code, a.sn, g.created_at,
       g.first_seen_at, host(g.first_seen_ip), host(g.last_ip), g.last_ip_at
FROM gateway g JOIN station s ON s.id = g.station_id LEFT JOIN device_asset a ON a.id = g.asset_id WHERE g.id = %(id)s"""


def _cred_visible(P, station_id: int) -> bool:
    """MQTT 账号信息（凭据历史 / 开关 / broker 同步）按网关所属项目逐个判：平台管理员，或在该项目上持有服务商管理员角色。
    不看 sc.kind：混合角色（甲项目服务商管理员、乙项目 viewer）读乙网关时不能看到乙的凭据（Codex 关口 F #6）。"""
    return P is not None and (P.is_platform_admin or "agent_admin" in P.stations.get(station_id, ()))


def _get(c, sc: authz.AdminScope, gid: str, lock: bool = False, P=None) -> dict:
    """读一个网关（带范围）。范围外和不存在一样 404。P = 当前 principal，决定是否带 MQTT 账号信息（不传 = 不带）。"""
    if lock:
        c.execute("SELECT 1 FROM gateway WHERE id = %s FOR UPDATE", (gid,))
    r = c.execute(GW_SQL, {"id": gid}).fetchone()
    if not r or (sc.station_ids is not None and r[4] not in sc.station_ids):
        raise ApiError(404, "gateway not found", "not_found")
    out = {"id": r[0], "display_code": codes.display_code(r[0]), "name": r[1], "lifecycle": r[2], "lifecycle_name": LIFECYCLE_NAMES[r[2]], "config_source": r[3],
           "project": {"id": r[4], "code": r[5], "name": r[6]},
           "asset": {"id": r[7], "asset_code": r[8], "sn": r[9]} if r[7] else None, "created_at": _iso(r[10])}
    if registry.uc100_split_on():
        out["low_freq_period_s"] = c.execute("SELECT low_freq_period_s FROM gateway WHERE id = %s", (gid,)).fetchone()[0]
    if _cred_visible(P, r[4]):   # 客户侧看不到 MQTT 账号信息（§6.2 细则 2）；按该网关所属项目判
        rows = c.execute("SELECT k.id, k.issued_at, u.login, k.revoked_at FROM gateway_credential k "
                         "LEFT JOIN users u ON u.id = k.issued_by WHERE k.gateway_id = %s "
                         "ORDER BY k.issued_at DESC, k.id DESC LIMIT 10", (gid,)).fetchall()
        out["credentials"] = [{"id": x[0], "issued_at": _iso(x[1]), "issued_by": x[2], "revoked_at": _iso(x[3])} for x in rows]
        out["mqtt_db_auth"] = mqttauth.enabled()
        out["first_seen_at"], out["first_seen_ip"], out["last_ip"], out["last_ip_at"] = _iso(r[11]), r[12], r[13], _iso(r[14])
        if out["mqtt_db_auth"]:
            out["broker_sync"] = mqttauth.sync_status()
    return out


def _confirm(body: ConfirmBody, gid: str):
    if body.confirm_id != gid:
        raise ApiError(400, "confirm_id: 要输入网关编号确认", "confirm_required")


# ---------- 读 ----------
@router.get("/api/admin/gateways/{gateway_id}", tags=[T.DEVICES], response_model=GatewayOut, response_model_exclude_unset=True,
            summary="网关详情", responses=_errs((404, "网关不存在或不在可见范围")), openapi_extra=_doc())
def gateway_detail(request: Request, gateway_id: str = GwLookup):
    """生命周期状态、配置来源、所在项目、绑定的设备库资产。平台 / 服务商管理员另带最近 10 条凭据签发记录（不含哈希）。
    编号输入容错：不分大小写、可省略 KD-GW- 前缀、o / i / l 按 0 / 1 / 1 认；老网关编号原样匹配。返回里的 id 是库里的编号。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = P.require_admin_scope(FEATURE)
        cands = codes.gateway_lookup(gateway_id)
        found = {r[0] for r in c.execute("SELECT id FROM gateway WHERE id = ANY(%s)", (cands,)).fetchall()}
        return _get(c, sc, next((x for x in cands if x in found), gateway_id), P=P)


# ---------- 写 ----------
def _id_taken(c, gid: str) -> bool:
    """一个编号：网关编号和台账资产编码（= 编号大写）两边都查。"""
    return bool(c.execute("SELECT 1 FROM gateway WHERE id = %s UNION ALL SELECT 1 FROM device_asset WHERE asset_code = %s LIMIT 1",
                          (gid, gid.upper())).fetchone())


def _unique_msg(e: pg_errors.UniqueViolation, gid: str) -> str:
    """登记网关撞上的唯一冲突 → 按真实原因说（Opus 评审细节 1），尾巴带约束名便于排查。"""
    name = e.diag.constraint_name
    why = {"gateway_pkey": f"网关编号 {gid} 已被占用",
           "device_asset_asset_code_key": f"资产编码 {gid.upper()} 已被别的台账记录占用",
           "device_asset_model_id_sn_key": f"同型号已有一台铭牌序列号是 {gid.upper()} 的硬件（台账里同型号序列号不能重复）；换个型号或先改掉那台的序列号",
           "device_asset_gateway_key": "资产已绑定别的网关"}.get(name, "和已有记录冲突")
    return f"{why}（{name}）"


def _gw_model(c, model_id: int | None) -> int:
    """登记时建台账记录用的型号：给了就要是已启用的网关类别型号；没给记在「未登记」品牌的「未登记网关」占位型号下（同回填，待人工归并）。"""
    if model_id is None:
        from .registry import _draft_model
        brand = c.execute("SELECT id FROM device_brand WHERE code = 'unregistered'").fetchone()
        if not brand:
            raise ApiError(422, "库里没有「未登记」品牌，登记网关要给 model_id", "validation_failed")
        try:                     # 占位型号还没有时两个并发登记都会去建：后到的撞唯一约束，回滚到 savepoint 再查一次就有了（Opus 评审细节 2）
            with c.transaction():
                return _draft_model(c, brand[0], "edge_gateway", "未登记网关")[0]
        except pg_errors.UniqueViolation:
            return _draft_model(c, brand[0], "edge_gateway", "未登记网关")[0]
    r = c.execute("SELECT m.category_code, m.status FROM device_model m WHERE m.id = %s", (model_id,)).fetchone()
    if not r or r[1] != "active":
        raise ApiError(422, "型号不存在或未启用", "validation_failed")
    if r[0] != "edge_gateway":
        raise ApiError(422, "这个型号不是网关类别（edge_gateway）", "validation_failed")
    return model_id


def _new_gateway(c, P, st, name: str, src: str, model_id: int) -> tuple[str, int]:
    """平台生成编号（kd-gw- + 6 位），同一事务建网关和它的台账记录（资产编码 = 编号大写，不让触发器另生成），返回 (编号, 台账 id)。
    先查两边有没有这个号；并发下仍可能撞（查完到插入之间别人用了）：每次插入一个 savepoint，按约束名认出是撞号就换号重试，
    最多 ID_TRIES 次，仍撞 409。别的唯一冲突不重试，按真实原因 409（_unique_msg）。"""
    for _ in range(ID_TRIES):
        gid = codes.new_gateway_id()
        if _id_taken(c, gid):
            continue
        code = gid.upper()
        try:
            with c.transaction():
                c.execute("INSERT INTO gateway (id, tenant_id, station_id, name, status, config_source) VALUES (%s, %s, %s, %s, 'pending', %s)",
                          (gid, st[1], st[0], name, src))
                aid = c.execute("INSERT INTO device_asset (asset_code, model_id, sn, sn_source, ownership, status, agent_id, station_id, gateway_id, "
                                "created_by) VALUES (%s, %s, %s, 'platform', 'platform', 'installed', %s, %s, %s, %s) RETURNING id",
                                (code, model_id, code, st[2], st[0], gid, P.user["id"])).fetchone()[0]
        except pg_errors.UniqueViolation as e:
            if e.diag.constraint_name in ID_TAKEN:
                continue
            raise ApiError(409, _unique_msg(e, gid), "already_exists") from None
        c.execute("UPDATE gateway SET asset_id = %s WHERE id = %s", (aid, gid))
        c.execute("INSERT INTO device_asset_event (asset_id, actor_id, action, from_status, to_status, agent_id, station_id, detail) "
                  "VALUES (%s, %s, 'register', NULL, 'installed', %s, %s, %s)",
                  (aid, P.user["id"], st[2], st[0], json.dumps({"gateway_id": gid, "via": "gateway.register"})))
        return gid, aid
    raise ApiError(409, f"网关编号连续 {ID_TRIES} 次撞号，请重试", "already_exists")


@router.post("/api/admin/gateways", status_code=201, tags=[T.DEVICES], response_model=GatewayOut,
             response_model_exclude_unset=True, summary="登记网关",
             responses=_errs((404, "项目或资产不存在"), (409, "资产不是网关类别、不在库 / 已分配、服务商和项目不一致，已绑定别的网关，"
                                                             "编号已被占用或连续撞号（already_exists），或选了 db 但 CONFIG_PUSH=0（not_enabled）"),
                             (422, "asset_id 和 model_id 同时给了，或型号不存在 / 未启用 / 不是网关类别（validation_failed）")),
             openapi_extra=_doc(True))
def gateway_register(body: RegisterBody, request: Request):
    """登记一台网关。不给 asset_id（主路径）：平台生成编号 kd-gw-<6 位>（Crockford base32 随机），同一事务建好台账记录
    （资产编码 = 编号大写，平台供货、已安装、绑定到该网关，履历 register）；编号撞号（网关编号或资产编码已存在）自动换号，最多 5 次，仍撞 409。
    给 asset_id：在设备库里选一台类别 edge_gateway、在库或已分配（给该项目的服务商）的资产，编号 = 它的资产编码小写；资产同事务改为已安装、
    绑定到该网关并写履历。两种都是状态 pending（还没有 MQTT 账号）、配置来源按 `config_source`（缺省 yaml；db 要 CONFIG_PUSH=1，否则 409 not_enabled）。
    响应带只读的 display_code（大写编号）。审计 `gateway.register`。"""
    with A.pool.connection() as c:
        with c.transaction():
            P = authz.principal(c, request)
            sc = _platform(c, request)
            if body.asset_id is not None and body.model_id is not None:   # 鉴权之后再判（未登录照样 401，Opus 评审细节 3）
                raise ApiError(422, "asset_id 和 model_id 不能同时给（选了现成资产就用它的型号）", "validation_failed")
            # FOR SHARE：与「项目移回直营 / 换服务商」（先 UPDATE station 再迁资产）串行，不会读到旧服务商把资产留在那边（Codex 审 PR #33）
            st = c.execute("SELECT id, tenant_id, agent_id FROM station WHERE id = %s FOR SHARE", (body.station_id,)).fetchone()
            if not st:
                raise ApiError(404, "project not found", "not_found")
            stage.check(c, st[0])   # 跟进阶段不能登记网关（PROJECT_STAGE_ENFORCE=1 时 409 project_lead）
            if body.asset_id is None:   # 主路径：平台生成编号，同事务建台账记录
                src = body.config_source or "yaml"
                if src == "db" and os.environ.get("CONFIG_PUSH", "0") != "1":
                    raise ApiError(409, "配置下发未开启（CONFIG_PUSH=0），只能登记为本机 YAML", "not_enabled")
                mid = _gw_model(c, body.model_id)
                model_vis.require_owner(c, st[2], [mid])   # 私有型号只能登记进归属服务商的站（P2-06a）
                try:
                    gid, aid = _new_gateway(c, P, st, body.name.strip(), src, mid)
                except pg_errors.UniqueViolation as e:
                    raise ApiError(409, f"和已有记录冲突（{e.diag.constraint_name}）", "already_exists") from None   # 编号在 _new_gateway 里，这里只给约束名
                except pg_errors.CheckViolation as e:
                    raise ApiError(409, db_msg(e), "state_changed") from None
                audit(c, request, "gateway.register", "gateway", gid, {"asset_id": aid, "name": body.name.strip(), "config_source": src,
                                                                       "asset_source": "new", "model_id": mid},
                      station_id=st[0], agent_id=st[2], tenant_id=st[1], principal=P)
                return _get(c, sc, gid, P=P)
            a = c.execute("SELECT a.id, a.status, a.agent_id, m.category_code, a.asset_code, a.model_id FROM device_asset a "
                          "JOIN device_model m ON m.id = a.model_id WHERE a.id = %s FOR UPDATE OF a", (body.asset_id,)).fetchone()
            if not a:
                raise ApiError(404, "asset not found", "not_found")
            model_vis.require_owner(c, st[2], [a[5]])
            if a[3] != "edge_gateway":
                raise ApiError(409, "这台资产不是网关类别（edge_gateway）", "state_changed")
            if a[1] not in ("in_stock", "allocated"):
                raise ApiError(409, "只有在库或已分配的资产能登记成网关", "state_changed")
            if st[2] is None or (a[1] == "allocated" and a[2] != st[2]):
                raise ApiError(409, "资产已分配给别的服务商，和项目的服务商不一致", "state_changed")
            src = body.config_source or "yaml"
            if src == "db" and os.environ.get("CONFIG_PUSH", "0") != "1":
                raise ApiError(409, "配置下发未开启（CONFIG_PUSH=0），只能登记为本机 YAML", "not_enabled")
            gid = a[4].lower()   # 一个编号：网关编号 = 这台资产的资产编码小写
            if not GW_ID_RE.fullmatch(gid):
                raise ApiError(409, f"资产编码 {a[4]} 不能用作网关编号", "state_changed")
            if c.execute("SELECT 1 FROM gateway WHERE id = %s", (gid,)).fetchone():
                raise ApiError(409, f"网关编号 {gid} 已被占用", "already_exists")
            try:
                c.execute("INSERT INTO gateway (id, tenant_id, station_id, name, asset_id, status, config_source) "
                          "VALUES (%s, %s, %s, %s, %s, 'pending', %s)", (gid, st[1], st[0], body.name.strip(), a[0], src))
                if a[1] == "in_stock":   # 状态机：在库 → 已分配（项目的服务商）→ 已安装
                    c.execute("UPDATE device_asset SET status = 'allocated', agent_id = %s WHERE id = %s", (st[2], a[0]))
                    c.execute("INSERT INTO device_asset_event (asset_id, actor_id, action, from_status, to_status, agent_id, detail) "
                              "VALUES (%s, %s, 'allocate', 'in_stock', 'allocated', %s, %s)",
                              (a[0], P.user["id"], st[2], json.dumps({"via": "gateway.register"})))
                c.execute("UPDATE device_asset SET status = 'installed', station_id = %s, gateway_id = %s WHERE id = %s", (st[0], gid, a[0]))
                c.execute("INSERT INTO device_asset_event (asset_id, actor_id, action, from_status, to_status, agent_id, station_id, detail) "
                          "VALUES (%s, %s, 'install', 'allocated', 'installed', %s, %s, %s)",
                          (a[0], P.user["id"], st[2], st[0], json.dumps({"gateway_id": gid})))
            except pg_errors.UniqueViolation as e:
                if e.diag.constraint_name == "gateway_pkey":
                    raise ApiError(409, f"网关编号 {gid} 已被占用", "already_exists") from None
                raise ApiError(409, _unique_msg(e, gid), "already_exists") from None
            except pg_errors.CheckViolation as e:
                raise ApiError(409, db_msg(e), "state_changed") from None
            audit(c, request, "gateway.register", "gateway", gid, {"asset_id": a[0], "name": body.name.strip(), "config_source": src,
                                                                   "asset_source": "asset"},
                  station_id=st[0], agent_id=st[2], tenant_id=st[1], principal=P)
            out = _get(c, sc, gid, P=P)
    return out


def _public_mqtt() -> tuple[str, int, bool]:
    url = os.environ.get("MQTT_PUBLIC_URL", "").strip()
    if not url:
        raise ApiError(409, "服务端没有配置 MQTT_PUBLIC_URL（网关连接的云端地址），不能生成开通包", "not_configured")
    u = urlsplit(url)
    if u.scheme not in ("mqtt", "mqtts") or not u.hostname:
        raise ApiError(409, "MQTT_PUBLIC_URL 格式不对（要 mqtts://主机:端口）", "not_configured")
    tls = u.scheme == "mqtts"
    return u.hostname, u.port or (8883 if tls else 1883), tls


SITE_PATH = "/etc/newco-gateway/site.yaml"
POINTMAP_PATH = "/opt/newco-gateway/app/config/pointmap.yaml"   # install.sh 装的程序目录


PUBKEY_PATH = "/etc/newco-gateway/platform-pubkey"   # 网关 cloud 模式缺省的 public_key_file


def platform_pubkey() -> str | None:
    """平台配置签名公钥（只读公钥，不碰私钥）：CONFIGD_PUBLIC_KEY_FILE（文件）优先，其次 CONFIGD_PUBLIC_KEY（环境变量）。
    内容可以是 configd pubkey 的输出或纯 base64；统一成 `kid=… public=…` 一行。读不到 / 格式不对 → None（开通包照样生成）。"""
    from .cfgcheck import parse_public_key
    path = os.environ.get("CONFIGD_PUBLIC_KEY_FILE", "").strip()
    try:
        raw = FsPath(path).read_bytes() if path else os.environ.get("CONFIGD_PUBLIC_KEY", "").strip()
        if not raw:
            return None
        b64 = parse_public_key(raw)
    except (OSError, ValueError) as e:
        log.warning("平台公钥读不到或格式不对（%s），开通包不含公钥", type(e).__name__)
        return None
    import base64
    return f"kid={hashlib.sha256(base64.b64decode(b64)).hexdigest()[:16]} public={b64}\n"


def provision_zip(gw: dict, tenant: str, password: str, mqtt: tuple[str, int, bool], issued_at: dt.datetime,
                  pubkey: str | None = None) -> bytes:
    """开通包：config.yaml（gateway.py 可直接读）、site.yaml（站点骨架）、mqtt-password、README.txt，
    服务端配了平台公钥时另带 platform-pubkey（只有公钥）。不落盘，只在这一次响应里。
    config_source = db（平台管理）→ config.yaml 写 cloud 模式，不带 driver / site_config（云端模式不允许本机覆盖）；yaml → local。
    `sudo sh install.sh --package <程序包> --manifest <发布清单> --bundle <解压目录>` 装到 /etc/newco-gateway/（Codex 审 PR #33：原包缺 site_config 起不来）。"""
    host, port, tls = mqtt
    cloud = gw["config_source"] == "db"
    q = lambda v: json.dumps(v, ensure_ascii=False)   # noqa: E731  JSON 字符串是合法的 YAML 标量
    cfg = "\n".join([
        f"# 刻度云网关开通包 · {gw['id']} · {issued_at.isoformat()}",
        "# 安装：sudo sh install.sh --package <程序包> --manifest <发布清单> --bundle <本包解压目录>（config.yaml / site.yaml / mqtt-password 装到 /etc/newco-gateway/）",
        f"gateway_id: {q(gw['id'])}", f"site: {q(gw['project']['code'])}", f"tenant: {q(tenant)}",
        *(["config_source: cloud   # 平台管理（db）：只收平台签名下发的配置，用 /etc/newco-gateway/platform-pubkey 验签"] if cloud else [
            f"site_config: {SITE_PATH}   # 站点配置（总线 / 设备）；本包带空骨架，现场按实物补",
            "driver: rtu                    # rtu = 读真串口；实验台模拟改 sim",
            "config_source: local   # 本机管理（yaml）：读 site_config；平台管理员「切换为平台管理」后要重新生成开通包"]),
        "mqtt:", f"  host: {q(host)}", f"  port: {port}", f"  tls: {'true' if tls else 'false'}", '  ca_file: ""',
        f"  username: {q(gw['id'])}", "  password_file: /etc/newco-gateway/mqtt-password",
        f"  client_id: {q(gw['id'] + '-edge')}", ""])
    site = "\n".join([
        f"# 网关 {gw['id']} 站点配置骨架（开通包生成）：还没有总线和设备，网关能连云、报 status / health；采集点按实物补 buses / devices",
        f"pointmap: {POINTMAP_PATH}", "data_source: field", "",
        f"gateway: {{ id: {q(gw['id'])}, tenant: {q(tenant)}, site: {q(gw['project']['code'])}, poll_interval_s: 1 }}", "",
        "buses: []", "devices: []", ""])
    readme = (f"网关 {gw['id']}（{gw['name']}）开通包\n\n"
              "安装：sudo sh install.sh --package <程序包> --manifest <发布清单> --bundle <本包 zip 或解压目录>（给 zip 时装成功后自动删掉 zip；要保留加 --keep-bundle）\n"
              "已装过、要换模式（本机 ⇄ 平台管理）：再加 --reconfigure（只换 config.yaml / 密码 / 公钥，现场 site.yaml 保留），装完网关自动重启\n\n"
              f"- config.yaml：网关配置（gateway_id / 云端 MQTT{'；平台管理 cloud 模式' if cloud else ' / site_config；本机 local 模式'}），装到 /etc/newco-gateway/config.yaml\n"
              "- site.yaml：站点配置骨架（无总线 / 设备），装到 /etc/newco-gateway/site.yaml\n"
              "- mqtt-password：MQTT 密码明文，平台不保存明文，丢了只能在管理平台「重置账号」重新生成（旧密码随即失效）\n"
              + (f"- platform-pubkey：平台配置签名公钥（只有公钥），装到 {PUBKEY_PATH}，网关用它验平台下发的配置\n" if pubkey else
                 "- 平台配置签名公钥：服务端没配（CONFIGD_PUBLIC_KEY_FILE / CONFIGD_PUBLIC_KEY），本包不含，需要另外拷贝："
                 "把平台服务器上 python -m newco.configd pubkey --key <私钥文件> 的输出存成文件，安装时加 --platform-pubkey <文件>"
                 + ("（本网关是平台管理 cloud 模式，没有公钥装不上）" if cloud else "（本机模式暂不需要，切换为平台管理后要）") + "\n"))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text, mode in (("config.yaml", cfg, 0o644), ("site.yaml", site, 0o644), ("mqtt-password", password + "\n", 0o600), ("README.txt", readme, 0o644),
                                *([("platform-pubkey", pubkey, 0o644)] if pubkey else [])):
            zi = zipfile.ZipInfo(name, date_time=issued_at.timetuple()[:6])
            zi.external_attr = (0o100000 | mode) << 16
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, text)
    return buf.getvalue()


@router.post("/api/admin/gateways/{gateway_id}/credentials", tags=[T.DEVICES], summary="生成 / 重置 MQTT 账号（下载开通包）",
             response_class=Response,
             responses={**_errs((400, "confirm_id 和网关编号不一致"), (404, "网关不存在"),
                                (409, "MQTT_DB_AUTH 未开启、MQTT_PUBLIC_URL 未配置、网关已停用、老网关仍用 .env 静态账号，或并发重置冲突")),
                        200: {"description": "开通包 zip（config.yaml、site.yaml、mqtt-password、README.txt，配了平台公钥时另带 platform-pubkey）。明文密码只在这一次响应里，"
                                             "平台只存哈希；响应头 X-Credential-Action = issued | reset；X-Broker-Sync = ok | failed（failed = 账号已入库但没写到 broker，后台每分钟重试）",
                              "content": {"application/zip": {"schema": {"type": "string", "format": "binary",
                                                                         "description": "zip 压缩包：config.yaml、site.yaml、mqtt-password、README.txt，配了平台公钥时另带 platform-pubkey"},
                                                              "example": "<zip 二进制>"}}}},
             openapi_extra=_doc(True))
def gateway_credentials(body: ConfirmBody, request: Request, gateway_id: str = GwId):
    """服务端随机生成 32 字节密码，库里只存 mosquitto `$7$` 哈希，明文只出现在这次返回的开通包里（不落盘、不能重下，丢了就再重置）。
    已有有效凭据时先吊销再签发（= 重置，旧密码在 broker 重载后失效）。pending 的网关首次生成后转 active。
    提交后立即重写共享卷上的 passwd / acl，mosquitto 5 秒内合并并重载。审计 `gateway.credential.issue` / `.reset`，不含密码。"""
    _confirm(body, gateway_id)
    if not mqttauth.enabled():
        raise ApiError(409, "库生成账号未开启（MQTT_DB_AUTH=0），网关仍用 .env 静态账号", "not_enabled")
    mqtt = _public_mqtt()
    password = mqttauth.new_password()
    with A.pool.connection() as c:
        with c.transaction():
            P = authz.principal(c, request)
            sc = _platform(c, request)
            gw = _get(c, sc, gateway_id, lock=True)
            stage.check(c, gw["project"]["id"])   # 跟进阶段不能生成开通包
            if gateway_id in LEGACY_STATIC:
                # broker 合并时同名静态账号优先、库段跳过：这里签发的密码永远不会生效，旧 .env 密码也不会失效
                raise ApiError(409, "老网关仍用 .env 静态账号，先从 .env / entrypoint 摘掉静态账号再生成", "conflict")
            if gw["lifecycle"] == "disabled":
                raise ApiError(409, "网关已停用，先启用再生成账号", "state_changed")
            tenant = c.execute("SELECT tenant_id FROM gateway WHERE id = %s", (gateway_id,)).fetchone()[0]
            old = c.execute("UPDATE gateway_credential SET revoked_at = clock_timestamp(), revoked_by = %s "
                            "WHERE gateway_id = %s AND revoked_at IS NULL RETURNING id", (P.user["id"], gateway_id)).fetchall()
            try:
                cid, issued_at = c.execute(
                    "INSERT INTO gateway_credential (gateway_id, secret_hash, issued_by, issued_at) VALUES (%s, %s, %s, clock_timestamp()) RETURNING id, issued_at",
                    (gateway_id, mqttauth.hash_password(password), P.user["id"])).fetchone()
            except pg_errors.UniqueViolation:
                raise ApiError(409, "同时有另一次重置，请刷新后再试", "state_changed") from None
            if gw["lifecycle"] == "pending":
                c.execute("UPDATE gateway SET status = 'active' WHERE id = %s", (gateway_id,))
            action = "reset" if old else "issued"
            audit(c, request, "gateway.credential." + ("reset" if old else "issue"), "gateway", gateway_id,
                  {"credential_id": cid, "revoked": [r[0] for r in old]},
                  station_id=gw["project"]["id"], tenant_id=tenant, principal=P)
            data = provision_zip(gw, tenant, password, mqtt, issued_at, platform_pubkey())
    sync = mqttauth.refresh(A.pool)   # 失败也 200 + zip（明文只此一次，不能丢），用响应头告诉前端没同步上
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="newco-{gateway_id}-provision.zip"',
        "Cache-Control": "no-store", "X-Credential-Action": action,
        "X-Broker-Sync": "failed" if sync and sync.get("error") else "ok"})


def _set_status(gateway_id: str, body: ConfirmBody, request: Request, action: str):
    _confirm(body, gateway_id)
    with A.pool.connection() as c:
        with c.transaction():
            P = authz.principal(c, request)
            sc = _platform(c, request)
            gw = _get(c, sc, gateway_id, lock=True)
            if action == "enable":
                stage.check(c, gw["project"]["id"])   # 启用跟进阶段的网关 = 让它上线，同登记一起拦；停用不拦（要能清理）
            if action == "disable":
                if not mqttauth.enabled():   # 开关关时 broker 用 .env 静态账号，改状态撤不了权，不能假装成功（Codex 关口 F #2；enable 不拦，便于回退后恢复）
                    raise ApiError(409, "库生成账号未开启（MQTT_DB_AUTH=0），停用无法从 broker 撤权", "not_enabled")
                if gw["lifecycle"] == "disabled":
                    raise ApiError(409, "网关已经是停用状态", "state_changed")
                to = "disabled"
            else:
                if gw["lifecycle"] != "disabled":
                    raise ApiError(409, "网关不是停用状态", "state_changed")
                has = c.execute("SELECT 1 FROM gateway_credential WHERE gateway_id = %s AND revoked_at IS NULL",
                                (gateway_id,)).fetchone()
                to = "active" if has or gateway_id in LEGACY_STATIC else "pending"
            c.execute("UPDATE gateway SET status = %s WHERE id = %s", (to, gateway_id))
            audit(c, request, "gateway." + action, "gateway", gateway_id, {"from": gw["lifecycle"], "to": to},
                  station_id=gw["project"]["id"], principal=P)
            out = _get(c, sc, gateway_id, P=P)
    sync = mqttauth.refresh(A.pool)
    if sync and "broker_sync" in sync and "broker_sync" in out:
        out["broker_sync"] = sync["broker_sync"]   # 始终 200，前端看 broker_sync.ok（按 Fable：不用 202 传信号）
    return out


@router.post("/api/admin/gateways/{gateway_id}/disable", tags=[T.DEVICES], response_model=GatewayOut,
             response_model_exclude_unset=True, summary="停用网关",
             responses=_errs((400, "confirm_id 和网关编号不一致"), (404, "网关不存在"), (409, "已经停用，或 MQTT_DB_AUTH 未开启（not_enabled）")), openapi_extra=_doc(True))
def gateway_disable(body: ConfirmBody, request: Request, gateway_id: str = GwId):
    """停用：从生成的 passwd 和 acl 里摘掉（broker 重载后连不上；.env 静态账号的老网关只摘 ACL，能连但不能发布）。
    凭据不吊销，重新启用后原密码可用；要换密码走重置。审计 `gateway.disable`。"""
    return _set_status(gateway_id, body, request, "disable")


@router.post("/api/admin/gateways/{gateway_id}/enable", tags=[T.DEVICES], response_model=GatewayOut,
             response_model_exclude_unset=True, summary="启用网关",
             responses=_errs((400, "confirm_id 和网关编号不一致"), (404, "网关不存在"), (409, "不是停用状态")), openapi_extra=_doc(True))
def gateway_enable(body: ConfirmBody, request: Request, gateway_id: str = GwId):
    """启用：有有效凭据（或是 .env 静态账号的老网关）→ active，否则回到 pending（等生成账号）。审计 `gateway.enable`。"""
    return _set_status(gateway_id, body, request, "enable")


@router.post("/api/admin/gateways/{gateway_id}/low-freq", tags=[T.DEVICES], response_model=GatewayOut, response_model_exclude_unset=True,
             summary="登记低频网关的上报周期", responses=_errs((404, "功能未开启（UC100_SPLIT，feature_disabled），或网关不存在"), (409, "名下有有线设备")), openapi_extra=_doc(True))
def gateway_low_freq(body: LowFreqBody, request: Request, gateway_id: str = GwId):
    """只接 LoRa 设备的网关 60–120 秒才来一批数据，按 15 / 30 秒判会在线、离线来回跳。登记周期后，这一台按它名下测点最近的采样时刻判，
    超过 3 倍周期没有新采样才算离线（网关离线告警同）；补传的旧数据不会把离线的判回在线。别的网关不受影响。名下有有线设备的网关不收（409）。开关关着时只能取消登记。只给平台管理员。审计 `gateway.low_freq`。"""
    if body.period_s is not None and not registry.uc100_split_on():
        raise ApiError(404, "低频网关登记未开启（UC100_SPLIT）", "feature_disabled")
    with A.pool.connection() as c:
        with c.transaction():
            P = authz.principal(c, request)
            sc = _platform(c, request)
            gw = _get(c, sc, gateway_id, lock=True)
            was = c.execute("SELECT low_freq_period_s FROM gateway WHERE id = %s", (gateway_id,)).fetchone()[0]
            if body.period_s is not None and c.execute(
                    "SELECT 1 FROM device d JOIN gateway_bus b ON b.id = d.bus_id WHERE d.gateway_id = %s AND d.status = 'active' "
                    "AND b.driver <> 'lorawan_ug65' LIMIT 1", (gateway_id,)).fetchone():
                raise ApiError(409, "这台网关还接着有线设备，几秒就来一批数据，不用登记低频周期", "gateway_wired")
            if was != body.period_s:
                c.execute("UPDATE gateway SET low_freq_period_s = %s WHERE id = %s", (body.period_s, gateway_id))
                audit(c, request, "gateway.low_freq", "gateway", gateway_id, {"from": was, "to": body.period_s},
                      station_id=gw["project"]["id"], principal=P)
        return _get(c, sc, gateway_id, P=P)


# ---------- 拒收记录（二期第 9 段） ----------
REJECT_REASON_NAMES = {"device_unknown": "设备未建档", "device_wrong_gateway": "设备不归本网关采",
                       "device_unregistered": "设备未在设备库登记", "point_unknown": "点表里没有这个测点"}
REJECT_SORTS: listing.Sorts = {
    "-last_at": (listing.SortKey("r.last_at", True, "time"), listing.SortKey("r.id", True)),
    "last_at": (listing.SortKey("r.last_at", False, "time"), listing.SortKey("r.id", False)),
}


class RejectOut(BaseModel):
    id: int = _F("记录 id")
    device_code: str = _F("网关上报的设备 code（来自载荷，可能不存在于设备表）")
    point_key: str = _F("测点 key；设备类原因为空串（按设备合并）")
    reason: str = _F("原因：device_unknown 设备未建档 / device_wrong_gateway 设备不归本网关采 / "
                     "device_unregistered 未在设备库登记（REGISTRY_ENFORCE 开时）/ point_unknown 点表外的 key（db 网关，开关开时）")
    reason_name: str = _F("原因中文名")
    count: int = _F("累计被拒的点数（近似值：批次失败重投可能多计）")
    first_at: str = _F("首次拒收时间")
    last_at: str = _F("最近一次拒收时间")


class RejectPageOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [
        {"id": 12, "device_code": "meter-x9", "point_key": "", "reason": "device_unregistered", "reason_name": "设备未在设备库登记",
         "count": 3600, "first_at": "2026-11-16T09:00:00+08:00", "last_at": "2026-11-16T10:00:00+08:00"}],
        "page_size": 20, "next_cursor": None, "enforce": False}]})
    items: list[RejectOut] = _F("本页拒收记录（同一 设备 + key + 原因 只有一行）")
    page_size: int = _F("每页条数")
    next_cursor: str | None = _F("下一页游标，原样传回；null = 没有下一页")
    enforce: bool = _F("本 api 进程看到的 REGISTRY_ENFORCE（ingest 与 api 读同一份 .env）")


@router.get("/api/admin/gateways/{gateway_id}/rejects", tags=[T.DEVICES], response_model=RejectPageOut,
            summary="网关拒收记录（游标分页）",
            responses=_errs((400, "sort / cursor / anchor 不合法"), (404, "网关不存在或不在你的范围内")), openapi_extra=_doc())
def gateway_rejects(request: Request, gateway_id: str = GwId,
                    sort: str | None = Query(None, description="-last_at（默认，最近在前）/ last_at"),
                    cursor: str | None = Query(None, max_length=listing.CURSOR_MAX, description="不透明游标，取上一次响应原样传回"),
                    page_size: int = Query(listing.PAGE_SIZE_DEFAULT, ge=1, le=listing.PAGE_SIZE_MAX, description="每页条数，1–100，默认 20"),
                    anchor: str | None = Query(None, max_length=40, description="跳到日期（ISO 8601 或 YYYY-MM-DD，北京时间），和 cursor 互斥")):
    """ingest 准入控制丢弃的点，按 (设备 code, 测点 key, 原因) 去重计数，游标分页（列表分页规范 §3），不给 total。
    范围同网关详情；范围外和不存在一样 404。只读，不记审计。"""
    s = listing.parse_sort(sort, REJECT_SORTS, "-last_at")
    with A.pool.connection() as c:
        sc = authz.principal(c, request).require_admin_scope(FEATURE)
        _get(c, sc, gateway_id)
        out = listing.fetch_cursor(
            c, cols="r.id, r.device_code, r.point_key, r.reason, r.count, r.first_at, r.last_at", from_sql="ingest_reject r",
            conds=["r.gateway_id = %(gid)s"], args={"gid": gateway_id}, sort=s, keys=REJECT_SORTS[s],
            params=listing.CursorParams(cursor or None, page_size, False, anchor or None))
    out["items"] = [{"id": r[0], "device_code": r[1], "point_key": r[2], "reason": r[3],
                     "reason_name": REJECT_REASON_NAMES.get(r[3], r[3]), "count": r[4], "first_at": _iso(r[5]),
                     "last_at": _iso(r[6])} for r in out["items"]]
    out["enforce"] = os.environ.get("REGISTRY_ENFORCE", "").strip().lower() in ("1", "true", "yes", "on")
    return out


@router.post("/api/admin/gateways/{gateway_id}/config-source", tags=[T.DEVICES], response_model=GatewayOut,
             response_model_exclude_unset=True, summary="切换配置来源（平台管理 / 本机）",
             responses=_errs((400, "confirm_id 和网关编号不一致"), (404, "网关不存在"),
                             (409, "配置下发未开启（CONFIG_PUSH=0，not_enabled），已经是该来源（state_changed），或有进行中的下发（push_in_progress）")), openapi_extra=_doc(True))
def gateway_config_source(body: ConfigSourceBody, request: Request, gateway_id: str = GwId):
    """切换为平台管理（db：之后由平台提交版本、签名下发）或切回本机（yaml：平台不再下发，网关读本机 site.yaml）。
    只给平台管理员，`confirm_id` = 网关编号；`CONFIG_PUSH=0` 时 409。有进行中的下发任务时 409 push_in_progress（等它结束或先回滚）。切换后网关要用对应模式的开通包加 --reconfigure 重装。审计 `gateway.config_source`。"""
    _confirm(body, gateway_id)
    with A.pool.connection() as c:
        with c.transaction():
            P = authz.principal(c, request)
            sc = _platform(c, request)
            if os.environ.get("CONFIG_PUSH", "0") != "1":
                raise ApiError(409, "配置下发未开启（CONFIG_PUSH=0），不能切换配置来源", "not_enabled")
            gw = _get(c, sc, gateway_id, lock=True)
            stage.check(c, gw["project"]["id"])
            if gw["config_source"] == body.config_source:
                raise ApiError(409, f"网关已经是 {body.config_source} 来源", "state_changed")
            # 网关锁内查（下发接口建任务也取同一把锁）：切走时还有在途任务，configd 会把它发出去（Codex 第 13 段必修 1）
            if c.execute("SELECT 1 FROM gateway_config_push WHERE gateway_id = %s AND status IN ('queued', 'sent', 'waiting', 'received') LIMIT 1",
                         (gateway_id,)).fetchone():
                raise ApiError(409, "这台网关有进行中的配置下发，等它结束（或先回滚）再切换配置来源", "push_in_progress")
            c.execute("UPDATE gateway SET config_source = %s WHERE id = %s", (body.config_source, gateway_id))
            audit(c, request, "gateway.config_source", "gateway", gateway_id, {"from": gw["config_source"], "to": body.config_source},
                  station_id=gw["project"]["id"], principal=P)
            return _get(c, sc, gateway_id, P=P)
