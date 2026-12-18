"""开通包管理（网关 MQTT 账号的总清单和作废）。只给平台管理员；开关 GATEWAY_PROVISION 默认 0，关时两个接口 404、/api/admin/me 不带 gateway_provision。

GET  /api/admin/gateway-provisions                     一台网关一行：账号状态、生成时间和生成人、首次上线、最近数据
POST /api/admin/gateways/{id}/credentials/revoke       只作废、不重发：吊销当前凭据，网关回到 pending，从 broker 账号文件里摘掉

生成 / 重置仍走 api_admin_gateways.gateway_credentials。开通包里是 MQTT 密码明文和平台公钥，没有私钥；库里只有密码哈希，这里的响应连哈希也不带。
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict

from . import api as A
from . import api_admin_gateways as G
from . import authz, codes, listing, mqttauth
from .api_admin import _or
from .apidoc import T
from .audit import audit
from .errors import ApiError

router = APIRouter()
_F, _iso, SK = G._F, G._iso, listing.SortKey
STATES = {"waiting": "已生成未上线", "none": "未生成", "in_use": "使用中", "revoked": "已作废", "disabled": "网关已停用", "static": "静态账号"}
RESET_GRACE_S = 60   # 重置后旧连接要等 broker 重载（每 5 秒看一次）才断，这段时间的连接和数据都不算新账号已上线


def enabled() -> bool:
    return os.environ.get("GATEWAY_PROVISION", "0") == "1"


def _on() -> None:
    """依赖项先于请求体校验：关着时一律 404，不先回 422。"""
    if not enabled():
        raise ApiError(404, "开通包管理未开启", "not_found")


# 一台网关一行。「上线」= 当前凭据签发满一分钟以后连上过 broker（连接日志），或还收到数据。
# 两种认不准的：broker 一直没同步上（broker_sync.ok = false）时旧账号还能连，会算成已上线；没有连接日志、只有数据的网关，批次记录清掉以后会退回「已生成未上线」
FROM = """(SELECT g.id, g.name, g.config_source, g.status AS lifecycle, s.id AS sid, s.code AS scode, s.name AS sname, t.name AS tname, g.first_seen_at,
       k.issued_at, k.revoked_at, iu.login AS issued_by, ru.login AS revoked_by,
       (SELECT max(b.ts_recv) FROM ingest_batch b WHERE b.gateway_id = g.id AND b.ts_recv > now() - interval '30 days') AS last_data_at,
       CASE WHEN g.id = ANY(%(_static)s) THEN 'static' WHEN g.status = 'disabled' THEN 'disabled' WHEN k.id IS NULL THEN 'none'
            WHEN k.revoked_at IS NOT NULL THEN 'revoked'
            WHEN g.last_ip_at > k.issued_at + make_interval(secs => %(_grace)s) OR EXISTS (SELECT 1 FROM ingest_batch b WHERE b.gateway_id = g.id
                 AND b.ts_recv > k.issued_at + make_interval(secs => %(_grace)s)) THEN 'in_use' ELSE 'waiting' END AS st
FROM gateway g JOIN station s ON s.id = g.station_id JOIN tenant t ON t.id = s.tenant_id
LEFT JOIN LATERAL (SELECT * FROM gateway_credential c WHERE c.gateway_id = g.id ORDER BY (c.revoked_at IS NULL) DESC, c.issued_at DESC, c.id DESC LIMIT 1) k ON true
LEFT JOIN users iu ON iu.id = k.issued_by LEFT JOIN users ru ON ru.id = k.revoked_by) x"""
_ISSUED = "coalesce(x.issued_at, '-infinity'::timestamptz)"
SORTS: listing.Sorts = {
    "default": (SK("CASE x.st WHEN 'waiting' THEN 0 ELSE 1 END"), SK(_ISSUED, True, "time"), SK("x.id", kind="str")),
    "issued_at": (SK(_ISSUED, False, "time"), SK("x.id", kind="str")),
    "-issued_at": (SK(_ISSUED, True, "time"), SK("x.id", True, "str")),
}


class ProvisionRow(BaseModel):
    id: str = _F("网关编号（= MQTT 账号名）")
    display_code: str = _F("显示用编号")
    name: str = _F("名称")
    project: G.Ref = _F("所在项目")
    tenant_name: str = _F("客户名称")
    config_source: str = _F("采集配置来源：db 平台管理 / yaml 本机")
    state: str = _F("账号状态：" + " / ".join(f"{k} {v}" for k, v in STATES.items()) + "。上线 = 当前账号生成满一分钟后连上过或有数据；broker 没同步上时旧账号还能连，也会算进来")
    state_name: str = _F("账号状态中文名")
    issued_at: str | None = _F("当前（或最近一次作废的）账号的生成时间；空 = 没生成过")
    issued_by: str | None = _F("生成人登录名")
    revoked_at: str | None = _F("作废时间；空 = 没作废")
    revoked_by: str | None = _F("作废人登录名")
    first_seen_at: str | None = _F("首次连上平台的时间（连接日志，从开始记录时算）")
    last_data_at: str | None = _F("30 天内最近一次收到数据的时间")


class ProvisionPage(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [{
        "id": "kd-gw-8m2q4t", "display_code": "KD-GW-8M2Q4T", "name": "1 号站房网关", "project": {"id": 3, "code": "st-demo-02", "name": "2 号站"},
        "tenant_name": "示例客户", "config_source": "db", "state": "waiting", "state_name": "已生成未上线", "issued_at": "2026-12-18T09:30:00+08:00",
        "issued_by": "platform-admin", "revoked_at": None, "revoked_by": None, "first_seen_at": None, "last_data_at": None}],
        "page": 1, "page_size": 20, "total": 1, "counts": {"waiting": 1, "none": 0, "in_use": 0, "revoked": 0, "disabled": 0, "static": 0}, "mqtt_db_auth": True, "broker_ok": True}]})
    items: list[ProvisionRow] = _F("本页")
    page: int = _F("页码")
    page_size: int = _F("每页条数")
    total: int = _F("总数")
    counts: dict[str, int] = _F("各状态台数；受项目和搜索影响，不受状态筛选影响")
    mqtt_db_auth: bool = _F("服务端是否开启库生成账号（MQTT_DB_AUTH）；false 时不能生成、也不能作废")
    broker_ok: bool | None = _F("最近一次账号改动有没有同步到 broker（本 api 进程）；false = 还没同步上，刚作废的网关暂时还能连，后台每分钟重试；null = 启动后还没同步过")


@router.get("/api/admin/gateway-provisions", tags=[T.DEVICES], response_model=ProvisionPage, dependencies=[Depends(_on)],
            summary="开通包清单", responses=G._errs((400, "sort / state 不合法"), (404, "开关 GATEWAY_PROVISION 没开")), openapi_extra=G._doc(True))
def provisions(request: Request,
               state: str | None = Query(None, description="账号状态，逗号分隔多值：" + " / ".join(STATES)),
               station_id: int | None = Query(None, description="项目（站）id"),
               q: str | None = Query(None, description="搜网关编号、名称、项目名、站码（编号写法同网关列表）"),
               sort: str | None = Query(None, description="default（已生成未上线在前，再按生成时间倒序）/ issued_at / -issued_at"),
               params: listing.PageParams = Depends(listing.page_params)):
    """全部网关的 MQTT 账号状态，只给平台管理员。不含密码，也不含密码哈希。"""
    st_f, sname, qv = listing.parse_multi(state, "state", allowed=tuple(STATES)), listing.parse_sort(sort, SORTS, "default"), listing.parse_q(q)
    with A.pool.connection() as c:
        G._platform(c, request)
        args: dict = {"_static": sorted(G.LEGACY_STATIC), "_grace": RESET_GRACE_S, "f_sid": station_id}
        base = ["x.sid = %(f_sid)s" if station_id is not None else None,
                _or(listing.search_condition(("x.id", "x.name", "x.sname", "x.scode"), qv, args), codes.code_condition("x.id", qv, args, "_qgw", prefix="gw"))]
        res = listing.fetch_page(
            c, cols="x.id, x.name, x.sid, x.scode, x.sname, x.tname, x.config_source, x.st, x.issued_at, x.issued_by, x.revoked_at, x.revoked_by, x.first_seen_at, x.last_data_at",
            from_sql=FROM, conds=[*base, listing.multi_condition("x.st", st_f, args, "f_st")], args=args, keys=SORTS[sname], params=params,
            row=lambda r: {"id": r[0], "display_code": codes.display_code(r[0]), "name": r[1] or r[0], "project": {"id": r[2], "code": r[3], "name": r[4]},
                           "tenant_name": r[5], "config_source": r[6], "state": r[7], "state_name": STATES[r[7]], "issued_at": _iso(r[8]), "issued_by": r[9],
                           "revoked_at": _iso(r[10]), "revoked_by": r[11], "first_seen_at": _iso(r[12]), "last_data_at": _iso(r[13])})
        n = listing.facet_counts(c, from_sql=FROM, base=base, filters={}, dims={"st": "x.st"}, wanted=["st"], args=args)["st"]
    return {**res, "counts": {k: n.get(k, 0) for k in STATES}, "mqtt_db_auth": mqttauth.enabled(), "broker_ok": mqttauth.sync_status()["ok"]}


@router.post("/api/admin/gateways/{gateway_id}/credentials/revoke", tags=[T.DEVICES], response_model=G.GatewayOut, response_model_exclude_unset=True,
             dependencies=[Depends(_on)], summary="作废 MQTT 账号（不重发）",
             responses=G._errs((400, "confirm_id 和网关编号不一致"), (404, "网关不存在，或开关 GATEWAY_PROVISION 没开"),
                               (409, "没有有效账号、老网关用 .env 静态账号，或 MQTT_DB_AUTH 未开启")), openapi_extra=G._doc(True))
def revoke(body: G.ConfirmBody, request: Request, gateway_id: str = G.GwId):
    """吊销当前凭据，网关回到 pending（已停用的保持停用），随即从 passwd / acl 里摘掉：网关掉线、数据中断。恢复要重新生成开通包并到现场重装。
    跟进阶段的项目也能作废（要能收回）。审计 `gateway.credential.revoke`，不含密码。broker_sync.ok = false 表示这次没同步到 broker，后台每分钟重试。"""
    G._confirm(body, gateway_id)
    with A.pool.connection() as c:   # clock_timestamp：等锁时别人刚重置完，新凭据的签发时间会晚于本事务的 now()，撞 gateway_credential_revoke_chk
        with c.transaction():
            P = authz.principal(c, request)
            sc = G._platform(c, request)
            gw = G._get(c, sc, gateway_id, lock=True)
            if gateway_id in G.LEGACY_STATIC:
                raise ApiError(409, "老网关仍用 .env 静态账号，这里作废不了", "conflict")
            if not mqttauth.enabled():   # broker 没在用库里的账号，吊销了也撤不了权，不能假装成功（同停用）
                raise ApiError(409, "库生成账号未开启（MQTT_DB_AUTH=0），作废无法从 broker 撤权", "not_enabled")
            old = c.execute("UPDATE gateway_credential SET revoked_at = clock_timestamp(), revoked_by = %s WHERE gateway_id = %s AND revoked_at IS NULL RETURNING id",
                            (P.user["id"], gateway_id)).fetchall()
            if not old:
                raise ApiError(409, "这台网关没有有效账号，可能已经作废，请刷新", "state_changed")
            to = "disabled" if gw["lifecycle"] == "disabled" else "pending"
            c.execute("UPDATE gateway SET status = %s WHERE id = %s", (to, gateway_id))
            audit(c, request, "gateway.credential.revoke", "gateway", gateway_id, {"revoked": [r[0] for r in old], "from": gw["lifecycle"], "to": to},
                  station_id=gw["project"]["id"], principal=P)
            out = G._get(c, sc, gateway_id, P=P)
    sync = mqttauth.refresh(A.pool)
    if sync:
        out["broker_sync"] = sync["broker_sync"]
    return out
