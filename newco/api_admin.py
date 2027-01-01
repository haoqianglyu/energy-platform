"""管理平台接口（第 5 段：服务商 + 操作审计）。名词：agent = 服务商（agent 表 / agent_admin），不是 AI 巡检。

GET    /api/admin/me                           当前用户在管理平台的能力：caps[功能] = {access: rw | ro | none, scope}（前端菜单只认它）
GET    /api/admin/overview                     运营概览（管理平台首页）：待办汇总 + 告警 / 网关 / 年费 / 项目状态；平台全部，服务商本服务商
GET    /api/admin/agents                       服务商列表（档案字段 + 项目数 + 账号数）；平台管理员看全部，服务商管理员只看自己
GET    /api/admin/agents/{id}                  服务商详情 + 名下项目（站）+ 服务商管理员账号
POST   /api/admin/agents                       新建（平台管理员）
PATCH  /api/admin/agents/{id}                  改档案（不能改编码）
POST   /api/admin/agents/{id}/disable|enable   停用 / 启用，body {"confirm": 服务商编码}（G15）；直营不能停用
PUT    /api/admin/agents/{id}/stations/{sid}   把站挂到该服务商
DELETE /api/admin/agents/{id}/stations/{sid}   把站移回直营（ag-direct）
POST   /api/admin/agents/{id}/users            给服务商建管理员账号（agent_admin）
GET    /api/admin/audit                        操作日志（计划 §1.3 细则 3）：平台管理员全部；服务商管理员本服务商范围；
                                               客户侧四个角色只看本项目 / 本租户站上的「客户可见类」动作，去掉 ip / 服务商字段；
                                               ?mine=1 = 本人的登录 / 退出 / 改密 / 告警确认记录（我的账号，所有角色）
GET    /api/admin/users[?station_id=]          账号列表（第 8 段）：按能力表「用户与权限」分范围；授权带 editable，账号带 manageable
POST   /api/admin/users                        建账号并授一个项目角色；登录名已在同租户 → 只追加授权（200）；别的租户 → 409
POST   /api/admin/users/{id}/grants            给已有账号追加项目授权
PATCH  /api/admin/grants/{id}                  改授权到期日
POST   /api/admin/grants/{id}/revoke           撤销（expires_at = now），body {"confirm": 登录名}
POST   /api/admin/users/{id}/disable|enable|reset-password   body {"confirm": 登录名[, "password"]}；清掉该账号全部会话
POST   /api/admin/applications                 登记（第 10 段）：服务商管理员以自己的服务商；平台管理员代任一服务商（含直营）。存跨区 / 查重标记
                                               city_code 必填且在省市字典里（P1-04），以所选为准；与地址解析的市不同记 city_mismatch
GET    /api/admin/applications/resolve-city?address=  登记表单用：从地址解析所在市（P1-04；前端不复制解析逻辑）
GET    /api/admin/applications[?status=&agent_id=]  登记单列表；/{id} 详情（服务商看不到查重命中的别家项目名称）
POST   /api/admin/applications/{id}/withdraw   撤回（在审的）
POST   /api/admin/applications/{id}/approve    通过（平台）：PROJECT_STAGE_FLOW 关（默认）= body 必须带 license_starts_on / license_ends_on，
                                               approve_project_application（5 参数）一次事务建客户 / 组织节点 / 站 / 一条 paid 许可；
                                               开 = approve_project_lead，项目阶段 = 跟进，不建许可（P1-07；许可在「标记已签合同」时建）
POST   /api/admin/applications/{id}/reject     驳回（平台）：body {"comment", "confirm": 项目名}
GET    /api/admin/projects[?agent_id=&status=] 项目（= 站）列表，按能力表「项目」分范围；客户侧按 §1.3 细则 5 裁字段；/{id} 详情
POST   /api/admin/projects/{id}/agent          换服务商（平台）：body {"agent_id", "confirm": 站码}
POST   /api/admin/projects/{id}/sign           标记已签合同（平台）：跟进 → 已签合同，同一事务建一条 paid 许可（sign_project）；
                                               products 可选（产品模块，缺省两个都开，P1-11）
POST   /api/admin/projects/{id}/deliver        标记已交付（平台）：已签合同 → 已交付；没有网关在线不拦，响应里带提示
GET    /api/admin/licenses[?state=]          年费许可（第 13 段）：每个可见项目的当前许可；按能力表「年费许可」分范围，
                                               客户侧只有状态、起止日期、剩余天数（§1.3 细则 4）
GET    /api/admin/projects/{id}/license       当前许可（带 products 产品模块，客户侧也有）；平台 / 服务商另带历史（每次续费 / 改期一行）
POST   /api/admin/projects/{id}/license/renew    续费（平台）：body {"starts_on", "ends_on", "products"?, "note"?, "confirm": 站码}，追加一行 paid
POST   /api/admin/projects/{id}/license/end-date 改到期日（平台）：body {"ends_on", "products"?, "note"?, "confirm": 站码}，追加一行（起始日沿用）
                                               不带 products 时沿用当前那一行的模块（P1-11）
POST   /api/admin/projects/{id}/license/products 改开通的产品模块（平台，加购 / 减购）：body {"products", "note"?, "confirm": 站码}，
                                               追加一行，类型和起止日期沿用当前许可（对齐到期日，产品决策）
GET    /api/admin/devices[?station_id=&kind=]   设备台账（第 15 段）：按能力表「设备台账」分范围，全部只读；字段按细则 6
GET    /api/admin/gateways[?station_id=&status=] 网关状态：在线 / 离线 / 接入中 + 最后上报时间（在线口径同 api._gateway_ages）
PATCH  /api/admin/projects/{id}/retention     改所属客户的原始数据保留天数（平台）：body {"days" ≥ 90, "confirm": 站码}；审计 tenant.retention
PATCH  /api/admin/projects/{id}/address       改项目地址 + 所在市（平台 / 本服务商；开关 ADMIN_STATION_ADDRESS_EDIT，默认关 = 404）：
                                               body {"address", "city_code"}，只改 station，不动客户地址；审计 station.address
PATCH  /api/admin/projects/{id}/name          改项目名称（谁能改、开关都和改地址相同）：body {"name"}；站码、登记单不变；审计 station.rename
GET    /api/stations/{站码或 id}/access          谁能看这个站的数据（平台合并一行「刻度云平台运维」）

权限一律走 authz 的能力表（ADMIN_CAPS / require_admin_scope）；只有平台能写的操作用 require_platform_admin；每个写操作记一条审计（newco/audit.py）。停用服务商：清掉其管理员的会话，authz 也不再认停用服务商的授权；
名下项目不动（站的 agent_id 不变，数据照常采集）。
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import unicodedata
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from .apidoc import T, perm
from .diag_task import NEVER_REPORTED_SQL
from .errors import ApiError
from fastapi.responses import JSONResponse, Response
from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from . import api as A
from . import agent_chat, api_station_types, auth, authz, codes, dedup, license, listing, stage
from . import products as product_mod   # 请求体字段也叫 products，模块换个名字
from . import audit as audit_labels
from .regions import CITIES
from .audit import audit

router = APIRouter()

AGENT_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
LOGIN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,39}$")
CITY_RE = re.compile(r"^(\d{4}00|\d{2}90\d{2})$")   # 市级区划码，或省直辖县级市本身的码（xx90xx）；省级 xx0000 不算
CREDIT_RE = re.compile(r"^[0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10}$")   # 统一社会信用代码（18 位，格式校验）
PHONE_RE = re.compile(r"^1\d{10}$")
PROFILE = ("name", "region", "region_codes", "contact_name", "contact_phone", "credit_code", "note")


class _Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")   # 带 code / status / is_direct 等未知字段 → 422（编码不能改）
    region: str | None = Field(None, max_length=50)
    region_codes: list[str] | None = Field(None, max_length=50)
    contact_name: str | None = Field(None, max_length=50)
    contact_phone: str | None = Field(None, max_length=20)
    credit_code: str | None = Field(None, max_length=18)
    note: str | None = Field(None, max_length=500)


class AgentBody(_Profile):
    code: str = Field(min_length=2, max_length=40)
    name: str = Field(min_length=1, max_length=100)


class AgentPatch(_Profile):
    name: str | None = Field(None, min_length=1, max_length=100)


class ConfirmBody(BaseModel):
    confirm: str | None = None


class AgentUserBody(BaseModel):
    login: str = Field(min_length=3, max_length=40)
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=200)


def _clean(body: _Profile) -> dict:
    """校验并整理档案字段（只返回请求里给了的）。"""
    v = {k: getattr(body, k) for k in PROFILE if k in body.model_fields_set and getattr(body, k, None) is not None}
    for k in ("name", "region", "contact_name", "contact_phone", "credit_code", "note"):
        if k in v:
            v[k] = v[k].strip()
    if v.get("name") == "":
        raise HTTPException(400, "name required")
    if "region_codes" in v:
        codes = list(dict.fromkeys(x.strip() for x in v["region_codes"]))
        bad = [x for x in codes if not CITY_RE.match(x) or x.endswith("0000")]
        if bad:
            raise HTTPException(400, f"region_codes: 要市级区划码（6 位，末两位 00，或省直辖县级 xx90xx；不能是省级）：{', '.join(bad)}")
        v["region_codes"] = codes
    if v.get("credit_code"):
        v["credit_code"] = v["credit_code"].upper()
        if not CREDIT_RE.match(v["credit_code"]):
            raise HTTPException(400, "credit_code: 统一社会信用代码应为 18 位（数字和大写字母，不含 I O Z S V）")
    if v.get("contact_phone") and not PHONE_RE.match(v["contact_phone"]):
        raise HTTPException(400, "contact_phone: 11 位手机号")
    return v


def _iso(t: datetime | None) -> str | None:
    return t.isoformat(timespec="seconds") if t else None


AGENT_SQL = """
SELECT a.id, a.code, a.name, a.region, a.region_codes, a.status, a.is_direct, a.contact_name, a.contact_phone,
       a.credit_code, a.note, a.created_at, a.updated_at,
       (SELECT count(*) FROM station s WHERE s.agent_id = a.id),
       (SELECT count(DISTINCT us.user_id) FROM user_scopes us JOIN users u ON u.id = us.user_id
        WHERE us.role = 'agent_admin' AND us.agent_id = a.id AND u.status = 'active'
          AND (us.expires_at IS NULL OR us.expires_at > now()))
FROM agent a
"""


def _agent_json(r) -> dict:
    return {"id": r[0], "code": r[1], "name": r[2], "region": r[3], "region_codes": list(r[4] or []), "status": r[5],
            "is_direct": r[6], "contact_name": r[7], "contact_phone": r[8], "credit_code": r[9], "note": r[10],
            "created_at": _iso(r[11]), "updated_at": _iso(r[12]), "project_count": r[13], "user_count": r[14]}


def _get_agent(c, agent_id: int) -> dict:
    r = c.execute(AGENT_SQL + "WHERE a.id = %s", (agent_id,)).fetchone()
    if r is None:
        raise HTTPException(404, f"agent {agent_id} not found")
    return _agent_json(r)


def _hide_note(d: dict) -> dict:
    """备注只给平台管理员看（档案和审计 detail 里的 note / before.note / after.note 都去掉）；
    审计 detail 的 platform_only（如移回时服务商看不见的原硬件的现状，决策 8）同样只给平台管理员。"""
    if isinstance(d, dict):
        d.pop("note", None)
        d.pop("platform_only", None)
        for k in ("before", "after", "changes"):
            _hide_note(d.get(k))
    return d


def _can_see_agent(P: authz.Principal, agent_id: int) -> None:
    """能力表「服务商」一格（客户侧 403）；平台管理员：不存在 404；服务商管理员：只能看自己的，其他一律 403。"""
    sc = P.require_admin_scope("agents")
    if sc.kind != "platform" and agent_id not in sc.agent_ids:
        raise HTTPException(403, "not your agent")


@router.get("/api/admin/me", tags=[T.ADMIN_ME])
def admin_me(request: Request):
    with A.pool.connection() as c:
        from . import api_admin_devcfg, api_admin_energy, api_admin_models, api_admin_ota, api_admin_provision, category_forms, devalias, model_review, model_vis, profile_import, profile_lint, registry   # 功能开关：前端据此隐藏关着的页签（关时整组接口 404）
        return {**authz.principal(c, request).admin_me(), "features": {"project_device_config": api_admin_devcfg.enabled(),
                                                                        "energy_config": api_admin_energy.enabled(),
                                                                        "ai_chat": devalias.enabled(),   # 设备别名（P2-11a）
                                                                        "model_spec": api_admin_models.spec_enabled(),
                                                                        # 审核通过 = 跟进（P1-07）：开时审核抽屉不要许可日期
                                                                        "project_stage_flow": stage.flow(),
                                                                        # 点表新类型（P2-27a）：只在开时出现，关时响应与改动前一字不差
                                                                        **({"point_types_ext": True} if registry.point_types_ext() else {}),
                                                                        # 按表单族分表单（P2-03b）：只在开时出现，关时响应与改动前一字不差
                                                                        **({"category_forms": True} if category_forms.enabled() else {}),
                                                                        # 型号详情带 lint（P2-08a）：关时不出这个键，和合并前逐字相同
                                                                        **({"profile_lint": True} if profile_lint.enabled() else {}),
                                                                        # 自定义点 x_（P2-32）：关时不出这个键，和合并前逐字相同
                                                                        **({"custom_points": True} if registry.custom_points() else {}),
                                                                        # 点表 AI 导入（P2-28a）：关时不出这个键，和合并前逐字相同
                                                                        **({"profile_ai_import": True} if profile_import.enabled() else {}),
                                                                        # 服务商建私有型号（P2-06b）：关时不出这个键，和合并前逐字相同
                                                                        **({"agent_models": True} if model_vis.agent_models() else {}),
                                                                        # 型号提交公共库和审核（P2-09b）：关时不出这个键，和合并前逐字相同
                                                                        **({"model_review": True} if model_review.enabled() else {}),
                                                                        # 网关程序远程升级：关时不出这个键
                                                                        **({"gateway_ota": True} if api_admin_ota.enabled() else {}),
                                                                        # 开通包管理：关时不出这个键
                                                                        **({"gateway_provision": True} if api_admin_provision.enabled() else {}),
                                                                        # AI 问答用量（只给平台管理员）：关时不出这个键
                                                                        **({"ai_chat_scope": True} if agent_chat.scope_enabled() else {}),
                                                                        # 提醒类规则（自动化 A 期 R4）：关时不出这个键，和合并前逐字相同
                                                                        **({"automation": True} if authz.automation_rules() else {}),
                                                                        # 改项目地址：只在开时出现，关时响应与改动前一字不差
                                                                        **({"station_address_edit": True} if address_edit_enabled() else {})}}


_PC = "(SELECT count(*) FROM station s WHERE s.agent_id = a.id)"
_SK = listing.SortKey
AGENT_SORTS = {
    "default": (_SK("a.is_direct", True, "bool"), _SK("a.created_at", True, "time"), _SK("a.id", True)),
    "name": (_SK("a.name", kind="str"), _SK("a.id")), "-name": (_SK("a.name", True, "str"), _SK("a.id", True)),
    "created_at": (_SK("a.created_at", kind="time"), _SK("a.id")), "-created_at": (_SK("a.created_at", True, "time"), _SK("a.id", True)),
    "project_count": (_SK(_PC), _SK("a.id")), "-project_count": (_SK(_PC, True), _SK("a.id", True)),
}
AGENT_FACETS = ("status", "province")
_PROV_RE = re.compile(r"^\d{2}0000$")
_PROV_EXPR = "EXISTS (SELECT 1 FROM unnest(a.region_codes) rc WHERE left(rc, 2) || '0000' = ANY(%(f_province)s))"


def _parse_ids(raw: str | None) -> list[int] | None:
    if raw is None or raw.strip() == "":
        return None
    try:
        ids = list(dict.fromkeys(int(x) for x in raw.split(",")))
    except ValueError:
        raise ApiError(400, "ids: comma-separated integers", "invalid_filter") from None
    if len(ids) > 100:
        raise ApiError(400, "ids: at most 100", "invalid_filter")
    return ids


@router.get("/api/admin/agents", tags=[T.AGENTS])
def agents_list(request: Request,
                q: str | None = Query(None, description="搜索名称、编码、联系人、联系电话（不分大小写的包含匹配）"),
                status: str | None = Query(None, description="active / disabled，逗号分隔多值"),
                province: str | None = Query(None, description="省级区划码（如 330000），逗号分隔多值；负责区域里有该省任一城市即命中"),
                ids: str | None = Query(None, description="按 id 取指定行，逗号分隔，最多 100 个（下拉回显已选项用）"),
                view: str | None = Query(None, description="brief = 只要下拉用的精简字段（id、code、name、status、is_direct、region_codes）"),
                sort: str | None = Query(None, description="default（直营在前，再按创建时间倒序）/ name / -name / created_at / -created_at / project_count / -project_count"),
                facets: str | None = Query(None, description="逗号分隔：status,province。每个维度不应用自己的筛选"),
                summary: bool = Query(False, description="1 = 另带 summary（可见范围内的服务商数、启用 / 停用数、名下项目数、直营项目数、服务商账号数；不受筛选影响）"),
                params: listing.PageParams = Depends(listing.page_params)):
    """服务商列表，页码分页。平台管理员看全部；服务商管理员只看自己那一家（前端用 page_size=1 取到后跳详情）。"""
    status_f = listing.parse_multi(status, "status", allowed=("active", "disabled"))
    prov_f = listing.parse_multi(province, "province")
    if prov_f and any(not _PROV_RE.match(x) for x in prov_f):
        raise ApiError(400, "province: 6 位省级区划码（末四位 0000）", "invalid_filter")
    ids_f = _parse_ids(ids)
    if view not in (None, "", "brief"):
        raise ApiError(400, "view: only 'brief'", "invalid_filter")
    sname = listing.parse_sort(sort, AGENT_SORTS, "default")
    wanted = listing.parse_facets(facets, AGENT_FACETS)
    qv = listing.parse_q(q)
    with A.pool.connection() as c:
        sc = authz.principal(c, request).require_admin_scope("agents")
        base, args = [], {}
        if sc.kind != "platform":
            args["vis"] = list(sc.agent_ids)
            base.append("a.id = ANY(%(vis)s)")
        if ids_f is not None:
            args["ids"] = ids_f
            base.append("a.id = ANY(%(ids)s)")
        filt: dict[str, str | None] = {}
        if status_f:
            args["f_status"] = status_f
            filt["status"] = "a.status = ANY(%(f_status)s)"
        if prov_f:
            args["f_province"] = prov_f
            filt["province"] = _PROV_EXPR
        sq = listing.search_condition(("a.name", "a.code", "a.contact_name", "a.contact_phone"), qv, args)
        if sq:
            filt["q"] = sq
        res = listing.fetch_page(c, cols="a.id", from_sql="agent a", conds=[*base, *filt.values()], args=args,
                                 keys=AGENT_SORTS[sname], params=params, row=lambda r: r[0])
        pid = res["items"]
        if not pid:
            res["items"] = []
        elif view == "brief":
            rows = {r[0]: {"id": r[0], "code": r[1], "name": r[2], "status": r[3], "is_direct": r[4], "region_codes": list(r[5] or [])}
                    for r in c.execute("SELECT id, code, name, status, is_direct, region_codes FROM agent WHERE id = ANY(%s)", (pid,))}
            res["items"] = [rows[i] for i in pid if i in rows]
        else:
            rows = {r[0]: _agent_json(r) for r in c.execute(AGENT_SQL + "WHERE a.id = ANY(%s)", (pid,))}
            res["items"] = [rows[i] if sc.kind == "platform" else _hide_note(rows[i]) for i in pid if i in rows]
        if wanted:
            res["facets"] = {}
            if "status" in wanted:
                res["facets"].update(listing.facet_counts(c, from_sql="agent a", base=base, filters=filt,
                                                          dims={"status": "a.status"}, wanted=["status"], args=args))
            if "province" in wanted:
                others = [v for k, v in filt.items() if k != "province"]
                rows = c.execute("SELECT pv, count(*) FROM agent a, LATERAL (SELECT DISTINCT left(rc, 2) || '0000' AS pv "
                                 f"FROM unnest(a.region_codes) rc) x{listing._where([*base, *others])} GROUP BY 1", args).fetchall()
                res["facets"]["province"] = {k: n for k, n in rows}
        if summary:
            r = c.execute("SELECT count(*), count(*) FILTER (WHERE status = 'active'), count(*) FILTER (WHERE status <> 'active'), "
                          "coalesce(sum(pc), 0), coalesce(sum(pc) FILTER (WHERE is_direct), 0), coalesce(sum(uc), 0) FROM ("
                          f"SELECT a.status, a.is_direct, {_PC} AS pc, (SELECT count(DISTINCT us.user_id) FROM user_scopes us "
                          "JOIN users u ON u.id = us.user_id WHERE us.role = 'agent_admin' AND us.agent_id = a.id AND u.status = 'active' "
                          f"AND (us.expires_at IS NULL OR us.expires_at > now())) AS uc FROM agent a{listing._where(base)}) x", args).fetchone()
            res["summary"] = dict(zip(("agents", "active", "disabled", "projects", "direct_projects", "users"), (int(v) for v in r)))
    return res


@router.get("/api/admin/agents/{agent_id}", tags=[T.AGENTS])
def agent_detail(agent_id: int, request: Request):
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        _can_see_agent(P, agent_id)
        out = _get_agent(c, agent_id)
        if not P.is_platform_admin:
            _hide_note(out)
    return out


@router.post("/api/admin/agents", status_code=201, tags=[T.AGENTS])
def agent_create(body: AgentBody, request: Request):
    code = body.code.strip()
    if not AGENT_CODE_RE.match(code):
        raise HTTPException(400, "code: 小写字母、数字、连字符，2–40 位")
    v = _clean(body)
    with A.pool.connection() as c:
        authz.principal(c, request).require_platform_admin()
        cols = ["code", *v]
        try:
            with c.transaction():
                aid = c.execute(f"INSERT INTO agent ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) RETURNING id",
                                (code, *v.values())).fetchone()[0]
                audit(c, request, "agent.create", "agent", aid, {"code": code, **v}, agent_id=aid)
        except pg_errors.UniqueViolation as e:
            what = "credit_code" if "credit_code" in str(e) else "code"
            raise ApiError(409, f"agent {what} already exists", code="already_exists") from None
        return _get_agent(c, aid)


@router.patch("/api/admin/agents/{agent_id}", tags=[T.AGENTS])
def agent_update(agent_id: int, body: AgentPatch, request: Request):
    v = _clean(body)
    with A.pool.connection() as c:
        authz.principal(c, request).require_platform_admin()
        old = _get_agent(c, agent_id)
        if v:
            sets = ", ".join(f"{k} = %s" for k in v)
            try:
                with c.transaction():
                    c.execute(f"UPDATE agent SET {sets}, updated_at = now() WHERE id = %s", (*v.values(), agent_id))
                    audit(c, request, "agent.update", "agent", agent_id,
                          {"name": old["name"], "code": old["code"], "before": {k: old[k] for k in v}, "after": v},
                          agent_id=agent_id)
            except pg_errors.UniqueViolation:
                raise ApiError(409, "agent credit_code already exists", code="already_exists") from None
        return _get_agent(c, agent_id)


def _set_status(agent_id: int, body: ConfirmBody, request: Request, status: str) -> dict:
    with A.pool.connection() as c:
        authz.principal(c, request).require_platform_admin()
        a = _get_agent(c, agent_id)
        if body.confirm != a["code"]:
            raise ApiError(400, "confirm: 请求体要带 confirm，值等于服务商编码", code="confirm_required")
        if a["is_direct"] and status == "disabled":
            raise HTTPException(400, "直营不能停用")
        with c.transaction():
            c.execute("UPDATE agent SET status = %s, updated_at = now() WHERE id = %s", (status, agent_id))
            killed = 0
            if status == "disabled":   # 该服务商管理员的会话全部清掉（他们只靠这条授权进管理平台）
                killed = c.execute("DELETE FROM auth_session WHERE user_id IN (SELECT user_id FROM user_scopes "
                                   "WHERE role = 'agent_admin' AND agent_id = %s)", (agent_id,)).rowcount
            audit(c, request, f"agent.{'disable' if status == 'disabled' else 'enable'}", "agent", agent_id,
                  {"code": a["code"], "before": a["status"], "after": status, "sessions_revoked": killed}, agent_id=agent_id)
        return _get_agent(c, agent_id)


@router.post("/api/admin/agents/{agent_id}/disable", tags=[T.AGENTS])
def agent_disable(agent_id: int, body: ConfirmBody, request: Request):
    return _set_status(agent_id, body, request, "disabled")


@router.post("/api/admin/agents/{agent_id}/enable", tags=[T.AGENTS])
def agent_enable(agent_id: int, body: ConfirmBody, request: Request):
    return _set_status(agent_id, body, request, "active")


def _move_applications(c, station_id: int, agent_id: int) -> int:
    """站换了服务商：已通过的登记单跟着改归属（原服务商读不到，新服务商打开项目详情不 403）。返回改了几张。"""
    return c.execute("UPDATE project_application SET agent_id = %s, updated_at = now() WHERE station_id = %s AND status = 'approved'", (agent_id, station_id)).rowcount


def _move_assets(c, request, station_id: int, agent_id: int) -> int:
    """站换了服务商：设备库里装在这个站的设备 agent_id 同事务跟着走（设备库第 3 段，Fable 必修 1）。"""
    from .api_admin_assets import move_station_assets   # 延迟导入：api_admin_assets 依赖 api 先加载
    return move_station_assets(c, request, station_id, agent_id)


def _cancel_pushes(c, station_id: int) -> int:
    """换服务商时原服务商还没生效的配置下发一起作废。要放在 _move_assets 前面：移出、更换设备是先锁网关再锁台账，这里次序一样才不会互相锁死。"""
    from .api_admin_configpush import cancel_agent_pushes   # 延迟导入，同上
    return cancel_agent_pushes(c, station_id)


@router.put("/api/admin/agents/{agent_id}/stations/{station_id}", tags=[T.AGENTS])
def agent_attach(agent_id: int, station_id: int, request: Request, body: ConfirmBody | None = None):
    """把站挂到该服务商。原来挂在另一个非直营服务商下 = 换服务商，body 要带 {"confirm": 站码}。"""
    with A.pool.connection() as c:
        authz.principal(c, request).require_platform_admin()
        _get_agent(c, agent_id)
        with c.transaction():
            r = c.execute("SELECT s.agent_id, s.code, a.is_direct FROM station s JOIN agent a ON a.id = s.agent_id "
                          "WHERE s.id = %s FOR NO KEY UPDATE OF s", (station_id,)).fetchone()
            if r is None:
                raise HTTPException(404, f"station {station_id} not found")
            if r[0] != agent_id and not r[2] and (body is None or body.confirm != r[1]):
                raise ApiError(400, "confirm: 站已属于另一个服务商，换服务商要带 confirm，值等于站码", code="confirm_required")
            c.execute("UPDATE station SET agent_id = %s WHERE id = %s", (agent_id, station_id))
            moved = _move_applications(c, station_id, agent_id)
            pushes = _cancel_pushes(c, station_id) if r[0] != agent_id else 0
            assets = _move_assets(c, request, station_id, agent_id)
            audit(c, request, "agent.attach_station", "station", station_id,
                  {"from_agent_id": r[0], "to_agent_id": agent_id, "applications_moved": moved, "assets_moved": assets, "pushes_cancelled": pushes},
                  station_id=station_id, agent_id=agent_id)
    return {"station_id": station_id, "agent_id": agent_id}


@router.delete("/api/admin/agents/{agent_id}/stations/{station_id}", tags=[T.AGENTS])
def agent_detach(agent_id: int, station_id: int, request: Request):
    """把站移出该服务商 = 移回直营。站不在该服务商下 → 404；本来就在直营 → 400。"""
    with A.pool.connection() as c:
        authz.principal(c, request).require_platform_admin()
        a = _get_agent(c, agent_id)
        if a["is_direct"]:
            raise HTTPException(400, "已经在直营下，不能再移出")
        with c.transaction():
            r = c.execute("UPDATE station SET agent_id = (SELECT id FROM agent WHERE is_direct) "
                          "WHERE id = %s AND agent_id = %s RETURNING agent_id", (station_id, agent_id)).fetchone()
            if r is None:
                raise HTTPException(404, f"station {station_id} is not under agent {agent_id}")
            moved = _move_applications(c, station_id, r[0])
            pushes = _cancel_pushes(c, station_id)
            assets = _move_assets(c, request, station_id, r[0])
            audit(c, request, "agent.detach_station", "station", station_id,
                  {"from_agent_id": agent_id, "to_agent_id": r[0], "applications_moved": moved, "assets_moved": assets, "pushes_cancelled": pushes},
                  station_id=station_id, agent_id=agent_id)
    return {"station_id": station_id, "agent_id": r[0]}


@router.post("/api/admin/agents/{agent_id}/users", status_code=201, tags=[T.AGENTS])
def agent_user_create(agent_id: int, body: AgentUserBody, request: Request):
    """给服务商建管理员账号（agent_admin，只授权该服务商）。平台侧账号：tenant_id 为空。"""
    login, display = body.login.strip(), body.display_name.strip()
    if not LOGIN_RE.match(login):
        raise HTTPException(400, "login: 字母、数字、_ . -，3–40 位")
    if not display:
        raise HTTPException(400, "display_name required")
    with A.pool.connection() as c:   # 先鉴权再算哈希（argon2 较慢，不给非管理员白白消耗）
        P = authz.principal(c, request)
        P.require_platform_admin()
        _get_agent(c, agent_id)
        _reject_reader_login(c, login)
    pw_hash = auth.hash_password(body.password)
    with A.pool.connection() as c:
        try:
            with c.transaction():
                uid = c.execute("INSERT INTO users (login, display_name, password_hash) VALUES (%s, %s, %s) RETURNING id",
                                (login, display, pw_hash)).fetchone()[0]
                c.execute("INSERT INTO user_scopes (user_id, tenant_id, role, agent_id) VALUES (%s, NULL, 'agent_admin', %s)",
                          (uid, agent_id))
                audit(c, request, "agent.create_user", "user", uid, {"login": login, "display_name": display,
                      "role": "agent_admin"}, agent_id=agent_id, principal=P)
        except pg_errors.UniqueViolation:
            raise ApiError(409, f"login {login} already exists", code="already_exists") from None
    return {"id": uid, "login": login, "display_name": display, "role": "agent_admin", "agent_id": agent_id}


# ---------- 操作日志 ----------
# 客户可见类动作（§1.3 细则 3）：账号 / 授权（第 8 段起用 user.* / grant.* 命名）、告警确认和处置（二期第 16 段，§6.2 细则 4）、
# 维护窗口、许可（第 13 段 license.*）。按前缀 LIKE 匹配；告警和维护窗口逐个列动作全名（全名也是自己的前缀）。
# 登记审核（project.*）、换服务商档案（agent.*）不在里面。新增动作要客户可见就加进来，默认不可见。
CUSTOMER_AUDIT_PREFIXES = ("user.", "grant.", "alarm.ack", "alarm.assign", "alarm.note", "alarm.close",
                           "maintenance.create", "maintenance.end", "license.")
MINE_AUDIT_PREFIXES = ("auth.", "alarm.ack")        # 我的账号：本人的登录 / 退出 / 改密（auth.*）和告警确认
CUSTOMER_HIDDEN_FIELDS = ("ip", "actor_agent_id", "agent_id")
PLATFORM_ACTOR_LABEL = "刻度云平台运维"


def _like(prefixes) -> list[str]:
    return [p + "%" for p in prefixes]


# 操作日志页的「类别」筛选（第 17 段）：类别 → 动作前缀，服务端固定；未知类别 400。客户侧下拉只给 CUSTOMER_CATEGORIES。
AUDIT_CATEGORIES = {"user": ("user.",), "grant": ("grant.",), "auth": ("auth.",), "project": ("project.", "station."),
                    "agent": ("agent.", "brand."), "license": ("license.",), "alarm": ("alarm.",), "tenant": ("tenant.",),
                    "settings": ("settings.",), "audit": ("audit.",), "model": ("model.",),
                    "station_type": ("station_type.",), "maintenance": ("maintenance.",), "ai": ("ai.",), "automation": ("automation.",)}
CUSTOMER_CATEGORIES = ("user", "grant", "alarm", "maintenance", "license")


def _esc_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


AUDIT_FAIL_RESULTS = ("failed", "denied")   # 「失败」= 库里的 failed + denied（99d 的 CHECK）


def audit_filters(conds: list, args: dict, customer: bool, *, category: str | None, result: str | None, actor: str | None,
                  full_sql: str | None = None, system: bool = True) -> None:
    """类别 / 结果 / 操作人三个筛选（纯逻辑，单测直接测）：只往 conds 里追加 AND 条件，不会放宽范围。
    system=False：不要系统账号（audit.SYSTEM_LOGINS）登录成功的行，每小时都有、会把别的记录冲掉；它们登录失败照常列。
    full_sql：按行判定「这一行是否按平台 / 服务商侧完整展示」的 SQL（混合角色用，见 audit_full_view）。"""
    if category:
        if (category not in AUDIT_CATEGORIES or (category == "ai" and not agent_chat.enabled())   # ai（P2-12a）、automation（自动化 A 期 R4）：
                or (category == "automation" and not authz.automation_rules())):                   # 开关关时同合并前，未知类别
            raise HTTPException(400, f"category: 未知类别 {category}")
        args["cat_like"] = _like(AUDIT_CATEGORIES[category])
        conds.append("l.action LIKE ANY(%(cat_like)s)")
    if result:
        if result not in ("ok", "fail"):
            raise HTTPException(400, "result: 只能是 ok 或 fail")
        if result == "ok":
            conds.append("l.result = 'ok'")
        else:
            args["fail_results"] = list(AUDIT_FAIL_RESULTS)
            conds.append("l.result = ANY(%(fail_results)s)")
    if actor and actor.strip():
        args["actor_like"] = "%" + _esc_like(actor.strip().lower()) + "%"
        conds.append("lower(l.actor_login) LIKE %(actor_like)s")
        if customer:   # 客户侧看到的平台操作人是「刻度云平台运维」，不能靠搜登录名反推出真实账号
            conds.append("l.actor_role <> 'platform_admin'")
        elif full_sql and full_sql != "TRUE":   # 混合角色：按客户侧展示的那些行同样不许按平台操作人登录名命中
            conds.append(f"({full_sql} OR l.actor_role <> 'platform_admin')")
    if not system:
        args["system_logins"] = list(audit_labels.SYSTEM_LOGINS)
        conds.append("NOT (l.action = 'auth.login' AND l.result = 'ok' AND l.actor_login = ANY(%(system_logins)s))")


def audit_scope(P: authz.Principal, mine: bool) -> tuple[list[str], dict, bool]:
    """操作日志的范围条件（纯逻辑，单测直接测）→ (SQL 条件, 参数, 是否按客户侧裁字段)。没有权限 → 403。"""
    if mine:
        P.require_admin_scope("account")
        return (["l.actor_id = %(me)s", "l.action LIKE ANY(%(mine_like)s)"],
                {"me": P.user["id"], "mine_like": _like(MINE_AUDIT_PREFIXES)}, not P.is_platform_admin and not P.agent_ids)
    sc = P.require_admin_scope("audit")
    if sc.kind == "platform":
        return [], {}, False
    parts, args = [], {}
    if sc.agent_ids:
        args["mine"] = list(sc.agent_ids)
        # 有对象的记录按对象所属服务商放行；操作人所属服务商只用于没有对象归属的记录（登录 / 退出等），
        # 否则同时管 A、B 的账号在 B 上的操作会被只管 A 的人看到（Codex 关口 B 第 1 条）
        parts.append("(l.agent_id = ANY(%(mine)s) OR "
                     "l.station_id IN (SELECT id FROM station WHERE agent_id = ANY(%(mine)s)) OR "
                     "(l.agent_id IS NULL AND l.station_id IS NULL AND l.actor_agent_id = ANY(%(mine)s)))")
    cust = sorted(sid for sid, rs in P.stations.items() if rs & sc.roles & authz.CUSTOMER_ROLES)
    if sc.roles & authz.CUSTOMER_ROLES:
        args.update(cust_sids=cust, cust_like=_like(CUSTOMER_AUDIT_PREFIXES))
        parts.append("(l.station_id = ANY(%(cust_sids)s) AND l.action LIKE ANY(%(cust_like)s))")
    return ["(" + " OR ".join(parts) + ")"], args, not sc.agent_ids


def audit_full_view(P: authz.Principal, mine: bool) -> str:
    """按行判定是否完整展示（不裁 ip / 不脱敏平台操作人）的 SQL 表达式，配合 audit_scope 已放进 args 的参数用。
    服务商管理员同时是别家客户侧角色时，只有经服务商范围看到的行才完整展示，经客户侧范围看到的行照客户侧裁（Codex 第 17 段 1）。"""
    if mine:
        return "TRUE" if (P.is_platform_admin or P.agent_ids) else "FALSE"
    sc = P.require_admin_scope("audit")
    if sc.kind == "platform":
        return "TRUE"
    if not sc.agent_ids:
        return "FALSE"
    if not (sc.roles & authz.CUSTOMER_ROLES):
        return "TRUE"
    return ("(l.agent_id = ANY(%(mine)s) OR "
            "l.station_id IN (SELECT id FROM station WHERE agent_id = ANY(%(mine)s)) OR "
            "(l.agent_id IS NULL AND l.station_id IS NULL AND l.actor_agent_id = ANY(%(mine)s)))")


def _aware(dt: datetime | None) -> datetime | None:
    """不带时区的时间按北京时间理解（日期 / 本地时间输入），避免与带时区的时间相减时 500。"""
    return dt.replace(tzinfo=license.TZ) if dt is not None and dt.tzinfo is None else dt


def _audit_where(P: authz.Principal, *, mine: bool, agent_id, target_type, target_id, station_id, action,
                 since, until, category, result, actor, system: bool = False) -> tuple[str, dict, bool, str]:
    """列表和导出共用的 WHERE（范围 + 全部筛选）→ (where, args, 纯客户侧, 按行完整展示 SQL)。"""
    conds, args, strip = audit_scope(P, mine)
    full = audit_full_view(P, mine)
    since, until = _aware(since), _aware(until)
    if since and until and until <= since:
        raise ApiError(400, "until 必须晚于 since", code="invalid_time_range")
    audit_filters(conds, args, strip, category=category, result=result, actor=actor, full_sql=full,
                  system=system or mine)   # 我的账号：只看本人，不去掉
    if agent_id is not None:
        if strip:
            raise HTTPException(400, "agent_id filter not available")
        args["ag"] = agent_id
        conds.append("(l.agent_id = %(ag)s OR l.actor_agent_id = %(ag)s)")
    for k, v in (("target_type", target_type), ("target_id", target_id), ("station_id", station_id), ("action", action)):
        if v is not None and v != "":
            args[k] = v
            conds.append(f"l.{k} = %({k})s")
    if since:
        args["since"] = since
        conds.append("l.at >= %(since)s")
    if until:
        args["until"] = until
        conds.append("l.at < %(until)s")
    return ("WHERE " + " AND ".join(conds)) if conds else "", args, strip, full


def customer_view(it: dict) -> dict:
    """客户侧看到的行：去掉 ip / 服务商字段；操作人是平台管理员时只显示「刻度云平台运维」。"""
    for k in CUSTOMER_HIDDEN_FIELDS:
        it.pop(k, None)
    if it.get("actor_role") == "platform_admin":
        it["actor_login"], it["actor_id"] = PLATFORM_ACTOR_LABEL, None
        if (it.get("action") or "").startswith("auth."):   # 登录失败的详情里带登录名
            (it.get("detail") or {}).pop("login", None)
    return it


AUDIT_SORTS: listing.Sorts = {
    "-at": (listing.SortKey("l.at", True, "time"), listing.SortKey("l.id", True)),
    "at": (listing.SortKey("l.at", False, "time"), listing.SortKey("l.id", False)),
}
AUDIT_COLS = ("l.id, l.at, l.actor_id, l.actor_login, l.actor_role, l.actor_agent_id, l.action, "
              "l.target_type, l.target_id, l.agent_id, l.station_id, l.tenant_id, l.detail, l.ip, l.result")


@router.get("/api/admin/audit", tags=[T.AUDIT])
def audit_list(request: Request,
               agent_id: int | None = Query(None, description="关联服务商（对象所属或操作人所属）"),
               target_type: str | None = Query(None, max_length=40),
               target_id: str | None = Query(None, max_length=80),
               station_id: int | None = Query(None, description="关联项目（项目详情页用）"),
               action: str | None = Query(None, max_length=60),
               mine: bool = Query(False, description="只看本人的记录（我的账号）"),
               since: datetime | None = Query(None), until: datetime | None = Query(None),
               category: str | None = Query(None, max_length=20, description="类别（AUDIT_CATEGORIES）"),
               result: str | None = Query(None, max_length=10, description="ok / fail"),
               actor: str | None = Query(None, max_length=40, description="操作人登录名（包含，不分大小写）"),
               system: bool = Query(False, description="1 = 连系统账号（巡检、问答）登录成功的记录也列；默认不列"),
               sort: str | None = Query(None, description="-at（默认，时间倒序）/ at（时间正序）"),
               cursor: str | None = Query(None, max_length=listing.CURSOR_MAX, description="不透明游标，取上一次响应的 next_cursor 原样传回"),
               anchor: str | None = Query(None, max_length=40, description="跳到日期（ISO 8601 或 YYYY-MM-DD，北京时间），和 cursor 互斥"),
               with_total: bool = Query(False, description="1 = 返回 total（封顶 10000）和 total_capped；只在第一页带"),
               page: int | None = Query(None, ge=1, le=10_000, deprecated=True,
                                        description="已废弃：页码（offset 分页）。改用 cursor；和 cursor / anchor / with_total 同传时被忽略"),
               page_size: int = Query(listing.PAGE_SIZE_DEFAULT, ge=1, le=200, description="每页条数，默认 20，上限 100（超过按 100）")):
    """范围见 audit_scope；筛选条件叠加在范围之上（AND），不会放宽范围。
    游标分页（列表分页规范 §3）：响应 {items, page_size, next_cursor}，with_total=1 加 total / total_capped。
    兼容：不带 cursor / anchor / with_total 的请求另返回精确 total 和 page；带 page（>1，已废弃）且不带 cursor / anchor 时走 offset 分页，不给 next_cursor。"""
    page_size = min(page_size, listing.PAGE_SIZE_MAX)
    s = listing.parse_sort(sort, AUDIT_SORTS, "-at")
    keys = AUDIT_SORTS[s]
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        where, args, strip, full = _audit_where(P, mine=mine, agent_id=agent_id, target_type=target_type, target_id=target_id,
                                                station_id=station_id, action=action, since=since, until=until,
                                                category=category, result=result, actor=actor, system=system)
        cond = where[len("WHERE "):] if where else None
        cols = f"{AUDIT_COLS}, {full}"
        legacy = not cursor and not anchor and not with_total
        if legacy and page and page > 1:
            total = c.execute(f"SELECT count(*) FROM audit_log l {where}", args).fetchone()[0]
            rows = c.execute(f"SELECT {cols} FROM audit_log l {where} ORDER BY {listing.order_by(keys)} "
                             "LIMIT %(lim)s OFFSET %(off)s", {**args, "lim": page_size, "off": (page - 1) * page_size}).fetchall()
            out = {"items": rows, "page_size": page_size, "next_cursor": None, "total": total, "page": page}
        else:
            out = listing.fetch_cursor(c, cols=cols, from_sql="audit_log l", conds=[cond], args=args, sort=s, keys=keys,
                                       params=listing.CursorParams(cursor, page_size, with_total, anchor))
            if legacy:
                out["total"] = c.execute(f"SELECT count(*) FROM audit_log l {where}", args).fetchone()[0]
                out["page"] = 1
    names = ("id", "at", "actor_id", "actor_login", "actor_role", "actor_agent_id", "action", "target_type", "target_id",
             "agent_id", "station_id", "tenant_id", "detail", "ip", "result", "_full")
    items = [dict(zip(names, r)) for r in out["items"]]
    for it in items:
        it["at"] = _iso(it["at"])
        it["action_name"] = audit_labels.action_name(it["action"])
        if not P.is_platform_admin:
            _hide_note(it["detail"])
        if not it.pop("_full"):
            customer_view(it)
    out["items"] = items
    return out


EXPORT_MAX_ROWS = 5000
EXPORT_MAX_DAYS = 92


def csv_cell(v) -> str:
    """CSV 单元格：防公式注入（= + - @ 以及制表 / 回车 / 换行开头的前面加单引号，OWASP CSV Injection）。"""
    s = "" if v is None else (v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str) if isinstance(v, (dict, list)) else str(v))
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r", "\n") else s


@router.get("/api/admin/audit/export", tags=[T.AUDIT])
def audit_export(request: Request,
                 since: datetime = Query(..., description="必填；跨度不超过 92 天"), until: datetime | None = Query(None),
                 agent_id: int | None = Query(None), station_id: int | None = Query(None),
                 target_type: str | None = Query(None, max_length=40), target_id: str | None = Query(None, max_length=80),
                 action: str | None = Query(None, max_length=60),
                 category: str | None = Query(None, max_length=20), result: str | None = Query(None, max_length=10),
                 actor: str | None = Query(None, max_length=40),
                 system: bool = Query(False, description="同列表的 system")):
    """操作日志导出 CSV（第 17 段）：范围、筛选、字段裁剪和列表完全一样；最多 5000 行，超出 400 不截断；每次导出记 audit.export。"""
    since, until = _aware(since), _aware(until)
    end = until or datetime.now(license.TZ)
    if end <= since:
        raise ApiError(400, "until 必须晚于 since", code="invalid_time_range")
    if (end - since).total_seconds() > EXPORT_MAX_DAYS * 86400:
        raise ApiError(400, f"导出时间跨度不能超过 {EXPORT_MAX_DAYS} 天", code="invalid_time_range")
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        where, args, strip, full = _audit_where(P, mine=False, agent_id=agent_id, target_type=target_type, target_id=target_id,
                                                station_id=station_id, action=action, since=since, until=until,
                                                category=category, result=result, actor=actor, system=system)
        # 一次取 上限+1 行：行数和内容出自同一条查询，不会因计数与取数之间有新写入而超限（Codex 第 17 段）
        rows = c.execute(f"SELECT l.at, l.actor_id, l.actor_login, l.actor_role, l.action, l.target_type, l.target_id, "
                         f"s.name, l.result, l.ip, l.detail, {full} FROM audit_log l LEFT JOIN station s ON s.id = l.station_id "
                         f"{where} ORDER BY l.at DESC, l.id DESC LIMIT %(lim)s", {**args, "lim": EXPORT_MAX_ROWS + 1}).fetchall()
        if len(rows) > EXPORT_MAX_ROWS:
            total = c.execute(f"SELECT count(*) FROM audit_log l {where}", args).fetchone()[0]
            raise HTTPException(400, f"符合条件的记录有 {total} 条，超过单次导出上限 {EXPORT_MAX_ROWS} 条，请缩小时间范围或加筛选")
        audit(c, request, "audit.export", "audit", None,
              {"filters": {k: v for k, v in {"since": since, "until": until, "agent_id": agent_id, "station_id": station_id,
                                              "target_type": target_type, "target_id": target_id, "action": action,
                                              "category": category, "result": result, "actor": actor, "system": system or None}.items() if v is not None},
               "rows": len(rows)}, principal=P)
    head = ["时间", "操作人", "角色", "操作", "动作码", "对象类型", "对象", "项目", "结果", *([] if strip else ["IP"]), "详情"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(head)
    for at, actor_id, login, role, act, tt, tid, sname, res, ip, detail, row_full in rows:
        if not P.is_platform_admin:
            _hide_note(detail)
        if not row_full:   # 混合角色：经客户侧范围看到的行照客户侧裁
            ip = None
            if role == "platform_admin":
                login = PLATFORM_ACTOR_LABEL
                if act.startswith("auth."):
                    (detail or {}).pop("login", None)
        if act.startswith("auth."):   # 登录类的对象是账号 id，没人认得：写登录名（脱敏的上面已去掉真名）
            tid = (detail or {}).get("login") or login or tid
        line = [at.astimezone(license.TZ).strftime("%Y-%m-%d %H:%M:%S"), login, audit_labels.ROLE_LABELS.get(role, role),
                audit_labels.action_name(act), act, tt, tid, sname, "成功" if res == "ok" else "失败",
                *([] if strip else [ip]), detail or {}]
        w.writerow([csv_cell(v) for v in line])
    name = f"audit-{since.astimezone(license.TZ):%Y%m%d}-{end.astimezone(license.TZ):%Y%m%d}.csv"
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


# ---------- 账号与授权（第 8 段；§1.3 细则 2；G4–G6、G15） ----------
# 谁能授什么 = authz.GRANTABLE / Principal.can_grant；停用 / 启用 / 重置密码 = Principal.can_manage_user。
# 审计动作名：user.create / user.disable / user.enable / user.reset_password；grant.create / grant.update / grant.revoke
# （客户可见类，按 station_id 分到各项目；一个账号挂多个站时每站一行）。
PLATFORM_LABEL = PLATFORM_ACTOR_LABEL


class _Expiry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expires_at: datetime | None = None


class GrantBody(_Expiry):
    station_id: int
    role: str = Field(max_length=20)


class UserCreateBody(GrantBody):
    login: str = Field(min_length=3, max_length=40)
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=200)
    phone: str | None = Field(None, max_length=20)


class GrantPatch(_Expiry):
    pass


class ResetBody(ConfirmBody):
    password: str = Field(min_length=8, max_length=200)


def _future(t: datetime | None) -> datetime | None:
    if t is not None:
        if t.tzinfo is None:
            raise HTTPException(400, "expires_at: 要带时区（ISO 8601，例如 2027-01-01T00:00:00+08:00）")
        if t <= datetime.now(t.tzinfo):
            raise HTTPException(400, "expires_at: 必须晚于现在（撤销用 revoke）")
    return t


def _station_row(c, station_id: int):
    return c.execute("SELECT id, code, name, tenant_id, agent_id FROM station WHERE id = %s", (station_id,)).fetchone()


def _check_grant(P: authz.Principal, role: str, station_id: int | None, exists: bool = True) -> None:
    if not exists:
        raise HTTPException(*P.gone("station not found", f"cannot grant {role} here"))
    if not P.can_grant(role, station_id):
        raise HTTPException(403, f"cannot grant {role} here")


def _active_grants(c, uid: int) -> list[tuple[str, int | None]]:
    return [(r[0], r[1]) for r in c.execute(
        "SELECT role, station_id FROM user_scopes WHERE user_id = %s AND (expires_at IS NULL OR expires_at > now())",
        (uid,)).fetchall()]


GRANT_QUOTA_LOCK = 7201   # pg_advisory_xact_lock 的命名空间：(7201, station_id) = 该站授权配额锁


def _lock_quota(c, station_id: int) -> None:
    """事务内先取该站的配额锁再数有效授权，新增 / 恢复 / 并发都在这里排队；到上限 → 409。"""
    c.execute("SELECT pg_advisory_xact_lock(%s, %s::int)", (GRANT_QUOTA_LOCK, station_id))
    n = c.execute("SELECT count(*) FROM user_scopes WHERE station_id = %s AND role = ANY(%s) "
                  "AND (expires_at IS NULL OR expires_at > now())", (station_id, list(authz.PROJECT_ROLES))).fetchone()[0]
    if n >= authz.MAX_GRANTS_PER_STATION:
        raise ApiError(409, f"每个项目最多 {authz.MAX_GRANTS_PER_STATION} 条有效授权", code="limit_reached")


def _grant(c, request, P, uid: int, st, role: str, expires_at) -> dict:
    """授一条项目角色（同一行已存在：仍有效 → 409；已撤销 / 过期 → 同一行改回，G6）。每项目有效授权上限 50。
    先锁账号行（FOR SHARE，与停用 / 重置的 FOR UPDATE 排队），再取该站配额锁计数。"""
    if c.execute("SELECT 1 FROM users WHERE id = %s FOR SHARE", (uid,)).fetchone() is None:
        raise HTTPException(P.missing_status(), "user not found")
    _lock_quota(c, st[0])
    r = c.execute("SELECT id, expires_at IS NULL OR expires_at > now() FROM user_scopes WHERE user_id = %s AND role = %s "
                  "AND station_id = %s FOR UPDATE", (uid, role, st[0])).fetchone()
    if r and r[1]:
        raise ApiError(409, "already granted", code="already_exists")
    if r:
        gid = r[0]
        c.execute("UPDATE user_scopes SET expires_at = %s, granted_by = %s WHERE id = %s", (expires_at, P.user["id"], gid))
    else:
        gid = c.execute("INSERT INTO user_scopes (user_id, tenant_id, role, station_id, granted_by, expires_at) "
                        "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                        (uid, st[3], role, st[0], P.user["id"], expires_at)).fetchone()[0]
    audit(c, request, "grant.create", "grant", gid, {"user_id": uid, "role": role, "station_name": st[2],
          "expires_at": _iso(expires_at), "reactivated": bool(r)}, station_id=st[0], principal=P)
    return {"id": gid, "user_id": uid, "role": role, "station_id": st[0], "expires_at": _iso(expires_at)}


def _clean_login(login: str) -> str:
    login = login.strip()
    if not LOGIN_RE.match(login):
        raise HTTPException(400, "login: 字母、数字、_ . -，3–40 位")
    return login


def _reject_reader_login(c, login: str) -> None:
    """新登录名和全站只读账号（P2-12c，platform_reader）只差大小写 → 409：登录限流的账号键是小写，同名异写的账号会和它共用一个键。"""
    if c.execute("SELECT 1 FROM platform_reader pr JOIN users u ON u.id = pr.user_id WHERE lower(u.login) = lower(%s)",
                 (login,)).fetchone():
        raise ApiError(409, f"login {login} already exists", code="already_exists")


USER_SORTS = {
    "id": (_SK("u.id"),), "login": (_SK("u.login", kind="str"), _SK("u.id")), "-login": (_SK("u.login", True, "str"), _SK("u.id", True)),
    "last_login_at": (_SK("COALESCE(u.last_login_at, '-infinity'::timestamptz)", kind="time"), _SK("u.id")),
    "-last_login_at": (_SK("COALESCE(u.last_login_at, '-infinity'::timestamptz)", True, "time"), _SK("u.id", True)),
}


@router.get("/api/admin/users", tags=[T.USERS])
def users_list(request: Request, station_id: int | None = Query(None, description="只看在这个站上有授权的账号，grants 也只带这个站的"),
               agent_id: int | None = Query(None, description="只看挂在这个服务商上的授权（服务商管理员），grants 也只带这些"),
               role: str | None = Query(None, description="角色编码，逗号分隔多值：账号有任一可见授权是该角色即命中"),
               status: str | None = Query(None, description="active / disabled，逗号分隔多值"),
               q: str | None = Query(None, description="搜索登录名、姓名（不分大小写的包含匹配）"),
               sort: str | None = Query(None, description="id（默认）/ login / -login / last_login_at / -last_login_at（从未登录的算最早）"),
               facets: str | None = Query(None, description="role = 每个角色的账号数（不应用 role 筛选）；同时另给 total_all（不带 role 筛选的账号数）"),
               params: listing.PageParams = Depends(listing.page_params)):
    """账号列表：按账号分页（一个账号有几条授权都只占一行）。平台全部；其他人 = 授权挂在自己范围内的站上的账号（另带本租户的租户管理员、本服务商的服务商管理员，只读）。
    每条授权带 editable（能否改到期 / 撤销），每个账号带 manageable（能否停用 / 重置密码）。"""
    status_f = listing.parse_multi(status, "status", allowed=("active", "disabled"))
    sname = listing.parse_sort(sort, USER_SORTS, "id")
    wanted = listing.parse_facets(facets, ("role",))
    qv = listing.parse_q(q)
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = P.require_admin_scope("users")
        if station_id is not None and not sc.sees_station(station_id):
            raise HTTPException(403, "station not in your scope")
        role_codes = tuple(r[0] for r in c.execute("SELECT code FROM roles ORDER BY code").fetchall())
        role_f = listing.parse_multi(role, "role", allowed=role_codes)
        conds, args = ["(us.expires_at IS NULL OR us.expires_at > now())"], {}
        if sc.station_ids is not None:
            args.update(sids=list(sc.station_ids), ags=list(sc.agent_ids))
            conds.append("(us.station_id = ANY(%(sids)s) OR us.agent_id = ANY(%(ags)s) OR (us.role = 'tenant_admin' AND "
                         "us.tenant_id IN (SELECT tenant_id FROM station WHERE id = ANY(%(sids)s))))")
        if station_id is not None:
            args["sid"] = station_id
            conds.append("us.station_id = %(sid)s")
        if agent_id is not None:
            args["aid"] = agent_id
            conds.append("us.agent_id = %(aid)s")
        gx = lambda extra=(): f"EXISTS (SELECT 1 FROM user_scopes us WHERE us.user_id = u.id AND {' AND '.join([*conds, *extra])})"
        filt: dict[str, str] = {}
        if role_f:
            args["f_role"] = role_f
            filt["role"] = gx(["us.role = ANY(%(f_role)s)"])
        if status_f:
            args["f_status"] = status_f
            filt["status"] = "u.status = ANY(%(f_status)s)"
        sq = listing.search_condition(("u.login", "u.display_name"), qv, args)
        if sq:
            filt["q"] = sq
        page = listing.fetch_page(c, cols="u.id", from_sql="users u", conds=[gx(), *filt.values()], args=args,
                                  keys=USER_SORTS[sname], params=params, row=lambda r: r[0])
        pids = page["items"]
        extra = {}
        if "role" in wanted:
            others = [v for k, v in filt.items() if k != "role"]
            extra["facets"] = {"role": {r: n for r, n in c.execute(
                f"SELECT us.role, count(DISTINCT u.id) FROM users u JOIN user_scopes us ON us.user_id = u.id "
                f"WHERE {' AND '.join([*conds, *others])} GROUP BY 1", args).fetchall()}}
            extra["total_all"] = c.execute(f"SELECT count(*) FROM users u{listing._where([gx(), *others])}", args).fetchone()[0]
        args["pids"] = pids
        conds.append("u.id = ANY(%(pids)s)")
        rows = c.execute(
            "SELECT u.id, u.login, u.display_name, u.phone, u.status, u.tenant_id, u.last_login_at, u.created_at, "
            "us.id, us.role, r.name, us.station_id, st.code, st.name, us.org_unit_id, us.agent_id, us.expires_at, "
            "gb.login, EXISTS (SELECT 1 FROM user_scopes p WHERE p.user_id = us.granted_by AND p.role = 'platform_admin'), us.created_at "
            "FROM user_scopes us JOIN users u ON u.id = us.user_id JOIN roles r ON r.code = us.role "
            "LEFT JOIN station st ON st.id = us.station_id LEFT JOIN users gb ON gb.id = us.granted_by "
            f"WHERE {' AND '.join(conds)} ORDER BY u.id, us.id", args).fetchall()
        uids = sorted({r[0] for r in rows})
        allg: dict[int, list] = {}
        for uid, role, sid in c.execute("SELECT user_id, role, station_id FROM user_scopes WHERE user_id = ANY(%s) "
                                        "AND (expires_at IS NULL OR expires_at > now())", (uids,)).fetchall():
            allg.setdefault(uid, []).append((role, sid))
    users: dict[int, dict] = {}
    rows.sort(key=lambda r: pids.index(r[0]))
    for r in rows:
        u = users.setdefault(r[0], {"id": r[0], "login": r[1], "display_name": r[2], "phone": r[3], "status": r[4],
                                    "tenant_id": r[5], "last_login_at": _iso(r[6]), "created_at": _iso(r[7]),
                                    "manageable": P.can_manage_user(r[0], allg.get(r[0], [])), "grants": []})
        by_platform = r[18] and not P.is_platform_admin
        u["grants"].append({"id": r[8], "role": r[9], "role_name": r[10], "station_id": r[11], "station_code": r[12],
                            "station_name": r[13], "org_unit_id": r[14], "agent_id": r[15], "expires_at": _iso(r[16]),
                            "granted_by": PLATFORM_LABEL if by_platform else r[17], "granted_at": _iso(r[19]),
                            "editable": r[0] != P.user["id"] and (P.can_grant(r[9], r[11]) if r[9] != "agent_admin"
                                                                  else P.is_platform_admin and not P.readonly)})
    with A.pool.connection() as c:
        names = dict(c.execute("SELECT code, name FROM roles WHERE code = ANY(%s)", (list(authz.PROJECT_ROLES),)).fetchall())
    return {**page, "items": list(users.values()), **extra, "max_grants_per_station": authz.MAX_GRANTS_PER_STATION,
            "role_names": names}   # 三个项目角色的显示名（前端角色选项和筛选只认它，不另写映射）


@router.post("/api/admin/users", status_code=201, tags=[T.USERS])
def user_create(body: UserCreateBody, request: Request):
    """建账号并授权（账号 tenant_id = 该站的租户）。同一登录名已存在：同租户 → 只追加授权（200）；别的租户 / 平台侧 → 409。"""
    login, display = _clean_login(body.login), body.display_name.strip()
    phone = (body.phone or "").strip() or None
    if not display:
        raise HTTPException(400, "display_name required")
    if phone and not PHONE_RE.match(phone):
        raise HTTPException(400, "phone: 11 位手机号")
    if body.role not in authz.PROJECT_ROLES:
        raise HTTPException(400, f"role: 只能是 {' / '.join(authz.PROJECT_ROLES)}")
    expires_at = _future(body.expires_at)
    with A.pool.connection() as c:   # 先鉴权再算哈希
        P = authz.principal(c, request)
        P.require_admin_scope("users", write=True)
        st = _station_row(c, body.station_id)
        _check_grant(P, body.role, body.station_id, st is not None)
        _reject_reader_login(c, login)
        old = c.execute("SELECT id, tenant_id FROM users WHERE login = %s", (login,)).fetchone()
    pw_hash = None if old else auth.hash_password(body.password)
    with A.pool.connection() as c:
        try:
            with c.transaction():
                if old:
                    if old[1] != st[3]:
                        raise ApiError(409, f"login {login} already exists", code="already_exists")
                    uid, created = old[0], False
                else:
                    uid = c.execute("INSERT INTO users (tenant_id, login, display_name, password_hash, phone, created_by) "
                                    "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                                    (st[3], login, display, pw_hash, phone, P.user["id"])).fetchone()[0]
                    created = True
                    audit(c, request, "user.create", "user", uid, {"login": login, "display_name": display,
                          "station_name": st[2]}, station_id=st[0], principal=P)
                g = _grant(c, request, P, uid, st, body.role, expires_at)
        except pg_errors.UniqueViolation:
            raise ApiError(409, f"login {login} already exists", code="already_exists") from None
    out = {"id": uid, "login": login, "created": created, "grant": g}
    return out if created else JSONResponse(out, status_code=200)


@router.post("/api/admin/users/{user_id}/grants", status_code=201, tags=[T.USERS])
def grant_create(user_id: int, body: GrantBody, request: Request):
    """给已有账号追加项目授权（同租户的账号才行）。"""
    if body.role not in authz.PROJECT_ROLES:
        raise HTTPException(400, f"role: 只能是 {' / '.join(authz.PROJECT_ROLES)}")
    expires_at = _future(body.expires_at)
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        P.require_admin_scope("users", write=True)
        st = _station_row(c, body.station_id)
        _check_grant(P, body.role, body.station_id, st is not None)
        u = c.execute("SELECT tenant_id FROM users WHERE id = %s", (user_id,)).fetchone()
        if u is None:
            raise HTTPException(P.missing_status(), "user not found")
        if u[0] != st[3]:
            if not P.is_platform_admin:   # 和账号不存在回得一样
                raise HTTPException(403, "user not found")
            raise HTTPException(409, "account belongs to another tenant")
        with c.transaction():
            return _grant(c, request, P, user_id, st, body.role, expires_at)


def _load_grant(c, P: authz.Principal, grant_id: int):
    g = c.execute("SELECT us.id, us.user_id, us.role, us.station_id, us.expires_at, u.login, st.name, "
                  "us.expires_at IS NULL OR us.expires_at > now() FROM user_scopes us "
                  "JOIN users u ON u.id = us.user_id LEFT JOIN station st ON st.id = us.station_id WHERE us.id = %s "
                  "FOR UPDATE OF us FOR SHARE OF u", (grant_id,)).fetchone()
    if g is None:
        raise HTTPException(*P.gone("grant not found", "cannot change this grant"))
    ok = (P.is_platform_admin and not P.readonly and g[2] != "platform_admin") if g[2] == "agent_admin" or g[3] is None \
        else P.can_grant(g[2], g[3])
    if not ok or g[1] == P.user["id"]:
        raise HTTPException(403, "cannot change this grant")
    return g


@router.patch("/api/admin/grants/{grant_id}", tags=[T.USERS])
def grant_update(grant_id: int, body: GrantPatch, request: Request):
    """改到期日（null = 长期）。已撤销的授权要重新授权走 POST grants。"""
    expires_at = _future(body.expires_at)
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        P.require_admin_scope("users", write=True)
        with c.transaction():
            sid = c.execute("SELECT station_id FROM user_scopes WHERE id = %s", (grant_id,)).fetchone()
            if sid and sid[0] is not None:   # 配额锁在行锁之前取（与 _grant 同序，避免死锁）
                c.execute("SELECT pg_advisory_xact_lock(%s, %s::int)", (GRANT_QUOTA_LOCK, sid[0]))
            g = _load_grant(c, P, grant_id)
            if not g[7] and g[3] is not None and g[2] in authz.PROJECT_ROLES:   # 已撤销 / 过期 → 恢复也占配额（Codex 中6）
                _lock_quota(c, g[3])
            c.execute("UPDATE user_scopes SET expires_at = %s, granted_by = %s WHERE id = %s", (expires_at, P.user["id"], grant_id))
            audit(c, request, "grant.update", "grant", grant_id, {"user_id": g[1], "login": g[5], "role": g[2],
                  "station_name": g[6], "before": _iso(g[4]), "after": _iso(expires_at)}, station_id=g[3], principal=P)
    return {"id": grant_id, "expires_at": _iso(expires_at)}


@router.post("/api/admin/grants/{grant_id}/revoke", tags=[T.USERS])
def grant_revoke(grant_id: int, body: ConfirmBody, request: Request):
    """撤销 = expires_at 设为现在（不删行，G6），立即生效。body confirm = 该账号登录名（G15）。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        P.require_admin_scope("users", write=True)
        with c.transaction():
            g = _load_grant(c, P, grant_id)
            if body.confirm != g[5]:
                raise ApiError(400, "confirm: 请求体要带 confirm，值等于该账号登录名", code="confirm_required")
            c.execute("UPDATE user_scopes SET expires_at = now(), granted_by = %s WHERE id = %s", (P.user["id"], grant_id))
            audit(c, request, "grant.revoke", "grant", grant_id, {"user_id": g[1], "login": g[5], "role": g[2],
                  "station_name": g[6]}, station_id=g[3], principal=P)
    return {"id": grant_id, "revoked": True}


def _manage_user(user_id: int, request: Request, confirm: str | None, action: str, apply) -> dict:
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        P.require_admin_scope("users", write=True)
        with c.transaction():
            u = c.execute("SELECT id, login, status FROM users WHERE id = %s FOR UPDATE", (user_id,)).fetchone()
            if u is None:
                raise HTTPException(*P.gone("user not found", "cannot manage this account"))
            # 全站只读账号（P2-12c，登记在 platform_reader）一律不能经管理平台停用 / 启用 / 重置密码：它没有授权，按现有规则
            # 任何平台管理员都能管，不拦的话谁都能给它重置出一个自己知道的密码。紧急关闭走运维 SQL（规划 P2-12c）
            reader = c.execute("SELECT 1 FROM platform_reader WHERE user_id = %s", (user_id,)).fetchone()
            grants = _active_grants(c, user_id)
            if reader or not P.can_manage_user(user_id, grants):
                raise HTTPException(403, "cannot manage this account")
            if confirm != u[1]:
                raise ApiError(400, "confirm: 请求体要带 confirm，值等于该账号登录名", code="confirm_required")
            detail = apply(c, u)
            killed = c.execute("DELETE FROM auth_session WHERE user_id = %s", (user_id,)).rowcount if action != "user.enable" else 0
            for sid in sorted({s for _, s in grants if s is not None}) or [None]:   # 每个项目一行，各自的管理员都能查到
                audit(c, request, action, "user", user_id, {"login": u[1], **detail, "sessions_revoked": killed},
                      station_id=sid, principal=P)
    return {"id": user_id, "login": u[1], **detail}


@router.post("/api/admin/users/{user_id}/disable", tags=[T.USERS])
def user_disable(user_id: int, body: ConfirmBody, request: Request):
    def go(c, u):
        c.execute("UPDATE users SET status = 'disabled' WHERE id = %s", (u[0],))
        return {"before": u[2], "after": "disabled"}
    return _manage_user(user_id, request, body.confirm, "user.disable", go)


@router.post("/api/admin/users/{user_id}/enable", tags=[T.USERS])
def user_enable(user_id: int, body: ConfirmBody, request: Request):
    def go(c, u):
        c.execute("UPDATE users SET status = 'active' WHERE id = %s", (u[0],))
        return {"before": u[2], "after": "active"}
    return _manage_user(user_id, request, body.confirm, "user.enable", go)


@router.post("/api/admin/users/{user_id}/reset-password", tags=[T.USERS])
def user_reset_password(user_id: int, body: ResetBody, request: Request):
    pw_hash = auth.hash_password(body.password)

    def go(c, u):
        c.execute("UPDATE users SET password_hash = %s WHERE id = %s", (pw_hash, u[0]))
        return {}
    return _manage_user(user_id, request, body.confirm, "user.reset_password", go)


ACCESS_ROLES = frozenset({"platform_admin", "agent_admin", "tenant_admin", "site_manager"})


@router.get("/api/stations/{station}/access", tags=[T.USERS])
def station_access(station: str, request: Request):
    """谁能看我的数据：该站当前有效的全部授权（含租户 / 组织节点 / 服务商级），平台管理员合并成一行「刻度云平台运维」，
    服务商管理员只列名字。站的管理员、租户管理员、服务商管理员、平台管理员可调。station = 站码或 id。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        by_id = station.isdigit() and len(station) <= 18
        r = c.execute(f"SELECT id FROM station WHERE {'id' if by_id else 'code'} = %s",
                      (int(station) if by_id else station,)).fetchone()
        sid = r[0] if r else None
        P.require_station(sid, "station not found", ACCESS_ROLES, "no access to the access list")
        rows = c.execute("""
            WITH RECURSIVE s AS (SELECT id, tenant_id, org_unit_id, agent_id FROM station WHERE id = %(sid)s),
            anc AS (SELECT o.id, o.parent_id FROM org_unit o JOIN s ON o.id = s.org_unit_id
                    UNION SELECT o.id, o.parent_id FROM org_unit o JOIN anc ON o.id = anc.parent_id)
            SELECT us.id, u.id, u.login, u.display_name, us.role, r.name, us.station_id, us.org_unit_id, us.agent_id,
                   ag.name, us.expires_at, gb.login,
                   EXISTS (SELECT 1 FROM user_scopes p WHERE p.user_id = us.granted_by AND p.role = 'platform_admin'),
                   (SELECT a2.name FROM user_scopes p JOIN agent a2 ON a2.id = p.agent_id
                    WHERE p.user_id = us.granted_by AND p.role = 'agent_admin' ORDER BY p.agent_id = s.agent_id DESC, p.id LIMIT 1)
            FROM user_scopes us JOIN users u ON u.id = us.user_id AND u.status = 'active' JOIN roles r ON r.code = us.role
            LEFT JOIN agent ag ON ag.id = us.agent_id LEFT JOIN users gb ON gb.id = us.granted_by, s
            WHERE (us.expires_at IS NULL OR us.expires_at > now()) AND (ag.id IS NULL OR ag.status <> 'disabled')
              AND (us.role = 'platform_admin' OR us.station_id = s.id OR us.agent_id = s.agent_id
                   OR us.org_unit_id IN (SELECT id FROM anc)
                   OR (us.tenant_id = s.tenant_id AND us.station_id IS NULL AND us.org_unit_id IS NULL AND us.agent_id IS NULL))
            ORDER BY array_position(%(order)s, us.role), u.id""", {"sid": sid, "order": list(authz.ROLE_ORDER)}).fetchall()
    out, platform = [], False
    customer = not P.is_platform_admin and not P.agent_ids   # 客户侧：服务商管理员授的只显示服务商名称（Codex 低7）
    for g in rows:
        if g[4] == "platform_admin":
            if not platform:
                out.append({"role": "platform_admin", "role_name": PLATFORM_LABEL, "display_name": PLATFORM_LABEL,
                            "scope": "platform", "expires_at": None, "granted_by": None})
            platform = True
            continue
        scope = "station" if g[6] else "org_unit" if g[7] else "agent" if g[8] else "tenant"
        item = {"grant_id": g[0], "user_id": g[1], "login": g[2], "display_name": g[3], "role": g[4], "role_name": g[5],
                "scope": scope, "expires_at": _iso(g[10]),
                "granted_by": PLATFORM_LABEL if g[12] and not P.is_platform_admin
                else g[13] if g[13] and customer else g[11]}
        if g[4] == "agent_admin":   # 服务商管理员只列名字
            item = {"role": g[4], "role_name": g[5], "display_name": g[3], "agent": g[9], "scope": scope,
                    "expires_at": _iso(g[10]), "granted_by": None}
        out.append(item)
    return {"station_id": sid, "access": out}


# ---------- 项目登记与审核（第 10 段，计划 §1.2 G1 / G7–G9，§1.3 细则 5）。项目 = station ----------
# 登记单只给平台管理员和服务商管理员（客户侧四个角色：登记 / 审核 / 换服务商一律 403）。
# 服务商管理员看自己服务商的单子：状态、审核意见、跨区标记都能看；查重命中只显示「与已有项目疑似重复」，不给别家项目名称。
DUP_HIDDEN_LABEL = "与已有项目疑似重复"


class ApplicationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: int | None = None                       # 平台管理员必填（可代直营）；服务商管理员只管一个服务商时可省
    customer_name: str = Field(min_length=1, max_length=100)
    credit_code: str | None = Field(None, max_length=18)
    address: str = Field(min_length=4, max_length=200)
    # 必填（P1-04）：市级区划码，要在省市字典里；以所选为准，与地址解析不一致时记 city_mismatch。
    # 不设长度限制：带了但不在字典里（含超长）统一由提交接口返回 400，缺失 / null 才是 422
    city_code: str
    project_name: str = Field(min_length=1, max_length=100)
    station_type: str
    contact_name: str | None = Field(None, max_length=50)
    contact_phone: str | None = Field(None, max_length=20)
    note: str | None = Field(None, max_length=500)


class ReviewBody(BaseModel):
    comment: str | None = Field(None, max_length=500)
    confirm: str | None = None


class ApproveBody(ReviewBody):
    # PROJECT_STAGE_FLOW 关（默认）：两项必填；开：通过 = 跟进、不建许可，这两项传了也忽略
    license_starts_on: date | None = None
    license_ends_on: date | None = None


Product = Literal["energy", "ops"]
_PRODUCTS_KEEP = "产品模块（energy 能源管理 / ops 设备运维，至少一个；重复的去掉）。不带 = 沿用当前那一行许可的模块（没有许可行时两个都开）"


class RenewBody(BaseModel):
    starts_on: date
    ends_on: date
    products: list[Product] | None = Field(None, min_length=1, description=_PRODUCTS_KEEP)
    note: str | None = Field(None, max_length=500)
    confirm: str | None = None


class EndDateBody(BaseModel):
    ends_on: date
    products: list[Product] | None = Field(None, min_length=1, description=_PRODUCTS_KEEP)
    note: str | None = Field(None, max_length=500)
    confirm: str | None = None


class ProductsBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"products": ["energy", "ops"], "confirm": "st-3f9a1c2e"}]})
    products: list[Product] = Field(min_length=1, description="改成开通这些产品模块（energy 能源管理 / ops 设备运维，至少一个）")
    note: str | None = Field(None, max_length=500, description="备注（只给平台和服务商看）")
    confirm: str | None = Field(None, description="二次确认：站码")


class LicenseRowOut(BaseModel):
    id: int = Field(description="许可行 id")
    kind: str = Field(description="internal 内部 / paid 付费")
    starts_on: str = Field(description="起始日")
    ends_on: str | None = Field(description="到期日；内部许可为空")
    note: str | None = Field(description="备注")
    created_by: str | None = Field(description="操作人显示名")
    created_at: str | None = Field(description="追加时间")
    products: list[str] = Field(description="这一行的产品模块")


class LicenseOut(BaseModel):
    """GET /api/admin/projects/{id}/license 的平台 / 服务商口径（客户侧没有 kind / note / license_id / history）。"""
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "station_id": 12, "code": "st-3f9a1c2e", "name": "一号空压站", "enforced": False, "state": "active",
        "starts_on": "2026-12-09", "ends_on": "2027-12-08", "days_left": 364, "reminder": None, "blocked": False,
        "products": ["energy", "ops"], "kind": "paid", "note": None, "license_id": 33,
        "history": [{"id": 33, "kind": "paid", "starts_on": "2026-12-09", "ends_on": "2027-12-08", "note": None,
                     "created_by": "平台运维", "created_at": "2027-03-01T10:00:00+08:00", "products": ["energy", "ops"]}]}]})
    station_id: int = Field(description="项目（站）id")
    code: str = Field(description="站码")
    name: str = Field(description="项目名称")
    enforced: bool = Field(description="LICENSE_ENFORCE 是否开着")
    state: str = Field(description="许可状态 active / expiring / grace / suspended / archive_due / not_activated")
    starts_on: str | None = Field(description="当前许可起始日")
    ends_on: str | None = Field(description="当前许可到期日；内部许可为空")
    days_left: int | None = Field(description="剩余天数")
    reminder: str | None = Field(description="到期提醒档位 d30 / d7")
    blocked: bool = Field(description="是否已停 AI / 报告接口")
    products: list[str] | None = Field(description="当前许可开通的产品模块；没有许可行时为 null")
    kind: str | None = Field(description="当前许可类型 internal / paid")
    note: str | None = Field(description="当前许可备注")
    license_id: int | None = Field(description="当前许可行 id")
    history: list[LicenseRowOut] = Field(description="全部许可行，新的在前")


class ChangeAgentBody(BaseModel):
    agent_id: int
    confirm: str | None = None


def _app_scope(P: authz.Principal, write: bool = False) -> authz.AdminScope:
    sc = P.require_admin_scope("projects", write=write)
    if sc.kind not in ("platform", "agent"):
        raise HTTPException(403, "project applications: platform / agent admins only")
    return sc


APP_COLS = ("id", "agent_id", "submitted_by", "customer_name", "credit_code", "address", "city_code", "project_name",
            "station_type", "contact_name", "contact_phone", "note", "status", "flags", "reviewed_by", "reviewed_at",
            "review_comment", "tenant_id", "station_id", "created_at", "updated_at")
APP_SQL = (f"SELECT {', '.join('p.' + k for k in APP_COLS)}, stt.name, a.name, a.code, su.login, ru.login, s.code "
           "FROM project_application p JOIN agent a ON a.id = p.agent_id LEFT JOIN users su ON su.id = p.submitted_by "
           "LEFT JOIN users ru ON ru.id = p.reviewed_by LEFT JOIN station s ON s.id = p.station_id "
           "LEFT JOIN station_type stt ON stt.code = p.station_type ")


def _app_json(r, platform: bool) -> dict:
    d = dict(zip(APP_COLS, r))
    for k in ("reviewed_at", "created_at", "updated_at"):
        d[k] = _iso(d[k])
    d.update(agent={"id": d["agent_id"], "name": r[-5], "code": r[-4]}, submitted_by_login=r[-3],
             reviewed_by_login=r[-2], station_code=r[-1], station_type_name=r[len(APP_COLS)])
    flags = dict(d["flags"] or {})
    if not platform:   # 服务商：查重只给强弱和条数，不给命中对象
        dups = flags.pop("duplicates", [])
        flags["duplicate_hint"] = DUP_HIDDEN_LABEL if dups else None
        d.pop("reviewed_by_login")
    d["flags"] = flags
    return d


def _load_app(c, P: authz.Principal, sc: authz.AdminScope, app_id: int, lock: bool = False) -> dict:
    r = c.execute(APP_SQL + "WHERE p.id = %s" + (" FOR UPDATE OF p" if lock else ""), (app_id,)).fetchone()
    if r is None:
        raise HTTPException(*P.gone(f"application {app_id} not found", "not your application"))
    d = _app_json(r, sc.kind == "platform")
    if sc.kind != "platform" and d["agent_id"] not in sc.agent_ids:
        raise HTTPException(403, "not your application")
    return d


def _dup_candidates(c, exclude_app: int | None = None) -> list[dict]:
    rows = c.execute("SELECT s.id, s.name, t.name, t.credit_code, coalesce(s.address, t.address), s.agent_id "
                     "FROM station s JOIN tenant t ON t.id = s.tenant_id").fetchall()
    out = [{"kind": "station", "id": r[0], "name": f"{r[2]} / {r[1]}", "credit_code": r[3], "address": r[4],
            "agent_id": r[5]} for r in rows]
    rows = c.execute("SELECT id, customer_name, project_name, credit_code, address, agent_id FROM project_application "
                     "WHERE status = 'pending' AND id IS DISTINCT FROM %s", (exclude_app,)).fetchall()
    out += [{"kind": "application", "id": r[0], "name": f"{r[1]} / {r[2]}", "credit_code": r[3], "address": r[4],
             "agent_id": r[5]} for r in rows]
    return out


@router.post("/api/admin/applications", status_code=201, tags=[T.APPS])
def application_submit(body: ApplicationBody, request: Request):
    v = {k: (getattr(body, k).strip() if isinstance(getattr(body, k), str) else getattr(body, k))
         for k in ApplicationBody.model_fields}
    v = {k: (x or None) if isinstance(x, str) else x for k, x in v.items()}
    for k in ("customer_name", "address", "project_name"):
        if not v[k]:
            raise HTTPException(400, f"{k} required")
    if v["credit_code"]:
        v["credit_code"] = v["credit_code"].upper()
        if not CREDIT_RE.match(v["credit_code"]):
            raise HTTPException(400, "credit_code: 统一社会信用代码应为 18 位（数字和大写字母，不含 I O Z S V）")
    if v["contact_phone"] and not PHONE_RE.match(v["contact_phone"]):
        raise HTTPException(400, "contact_phone: 11 位手机号")
    city = v["city_code"]
    if city not in CITIES:   # 旧客户端不带 city_code → 422（请求体校验）；带了但不在字典里 → 400
        raise HTTPException(400, "city_code: 请选择项目所在市（市级区划码，要在省市字典里）")
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = _app_scope(P, write=True)
        api_station_types.require_active(c, v["station_type"])
        aid = v["agent_id"]
        if sc.kind != "platform":
            if aid is None and len(sc.agent_ids) == 1:
                aid = next(iter(sc.agent_ids))
            if aid not in sc.agent_ids:
                raise HTTPException(403, "只能以自己的服务商提交")
        if aid is None:
            raise HTTPException(400, "agent_id required")
        ag = c.execute("SELECT region_codes, is_direct, status FROM agent WHERE id = %s", (aid,)).fetchone()
        if ag is None:
            raise HTTPException(P.missing_status(), f"agent {aid} not found")
        if ag[2] != "active":
            raise HTTPException(400, "服务商已停用，不能登记")
        dups = dedup.find_duplicates(v["credit_code"], v["address"], _dup_candidates(c))
        flags = {**dedup.city_flags(city, v["address"], ag[0], ag[1]),
                 "dup_level": dups[0]["level"] if dups else None, "duplicates": dups}
        cols = ("agent_id", "submitted_by", "customer_name", "credit_code", "address", "city_code", "project_name",
                "station_type", "contact_name", "contact_phone", "note", "flags")
        vals = (aid, P.user["id"], v["customer_name"], v["credit_code"], v["address"], city, v["project_name"],
                v["station_type"], v["contact_name"], v["contact_phone"], v["note"], Jsonb(flags))
        with c.transaction():
            api_station_types.require_active(c, v["station_type"], lock=True)   # 事务内再查一次并锁到提交（防并发停用 / 改编码）
            app_id = c.execute(f"INSERT INTO project_application ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
                               "RETURNING id", vals).fetchone()[0]
            audit(c, request, "project.submit", "application", app_id,
                  {"project_name": v["project_name"], "customer_name": v["customer_name"], "city_code": city,
                   "cross_region": flags["cross_region"], "dup_level": flags["dup_level"],
                   "address_city": flags["address_city"], "city_mismatch": flags["city_mismatch"]}, agent_id=aid, principal=P)
        return _load_app(c, P, sc, app_id)


class ResolvedCityOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"city_code": "320200"}]})
    city_code: str | None = Field(description="解析出的市级区划码（省市字典里的码）；地址里看不出市时为 null")


# 写在 /applications/{app_id} 之前：否则 resolve-city 会被当成 app_id 匹配走
@router.get("/api/admin/applications/resolve-city", tags=[T.APPS], response_model=ResolvedCityOut, summary="从地址解析所在市",
            responses={401: {"description": "未登录或会话过期"}, 403: {"description": "不是平台管理员或服务商管理员"}},
            openapi_extra={"x-permission": {"kind": "admin", "roles": ["platform_admin", "agent_admin"], "feature": "projects",
                                            "write": False, "text": "可调用：平台管理员（全平台）、服务商管理员（本服务商）。"},
                           "x-rate-limit": "无单独限流（走全局会话鉴权）。"})
def application_resolve_city(request: Request, address: str = Query(max_length=200, description="项目地址（登记表单里填的原文）")):
    """登记表单输完地址后调用，把解析出的省市预先选上（用户可以改）。与提交登记时判「所选与地址不一致」用的是同一套规则。
    只读、不写库、不记审计。"""
    with A.pool.connection() as c:
        _app_scope(authz.principal(c, request))
    return {"city_code": dedup.resolve_city(address)}


APP_SORTS = {"-id": (_SK("p.id", True),), "created_at": (_SK("p.created_at", kind="time"), _SK("p.id")),
             "-created_at": (_SK("p.created_at", True, "time"), _SK("p.id", True))}
APP_STATUSES = ("pending", "approved", "rejected", "withdrawn")
PENDING = "p.status = 'pending'"
_APP_DUP = "(jsonb_typeof(p.flags->'duplicates') = 'array' AND jsonb_array_length(p.flags->'duplicates') > 0)"


@router.get("/api/admin/applications", tags=[T.APPS])
def applications_list(request: Request, status: str | None = Query(None, description="pending / approved / rejected / withdrawn，逗号分隔多值"),
                      agent_id: str | None = Query(None, description="服务商 id，逗号分隔多值"),
                      q: str | None = Query(None, description="搜索项目名、客户名（不分大小写的包含匹配）"),
                      sort: str | None = Query(None, description="-id（默认，新提交在前）/ created_at / -created_at"),
                      facets: str | None = Query(None, description="status = 各状态的单数（不应用 status 筛选）"),
                      summary: bool = Query(False, description="1 = 另带 summary：待审核数、其中跨区、其中疑似重复（只看可见范围，不受筛选影响）"),
                      params: listing.PageParams = Depends(listing.page_params)):
    """登记单列表，页码分页。平台管理员看全部；服务商管理员只看本服务商的。侧栏待审核角标用 status=pending&page_size=1 读 total。"""
    status_f = listing.parse_multi(status, "status", allowed=APP_STATUSES)
    agent_f = listing.parse_multi(agent_id, "agent_id", cast=int)
    sname = listing.parse_sort(sort, APP_SORTS, "-id")
    wanted = listing.parse_facets(facets, ("status",))
    qv = listing.parse_q(q)
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = _app_scope(P)
        base, args = [], {}
        if sc.kind != "platform":
            args["vis"] = list(sc.agent_ids)
            base.append("p.agent_id = ANY(%(vis)s)")
        filt: dict[str, str] = {}
        if status_f:
            args["f_status"] = status_f
            filt["status"] = "p.status = ANY(%(f_status)s)"
        if agent_f:
            args["f_agent"] = agent_f
            filt["agent"] = "p.agent_id = ANY(%(f_agent)s)"
        sq = listing.search_condition(("p.project_name", "p.customer_name"), qv, args)
        if sq:
            filt["q"] = sq
        res = listing.fetch_page(c, cols="p.id", from_sql="project_application p", conds=[*base, *filt.values()], args=args,
                                 keys=APP_SORTS[sname], params=params, row=lambda r: r[0])
        pid = res["items"]
        # 补全行时重新套上可见范围（同 P4 设备库）：两次查询之间项目换了服务商，登记单跟着转走，不能再给原服务商看
        rows = {r[0]: _app_json(r, sc.kind == "platform")
                for r in c.execute(APP_SQL + listing._where(["p.id = ANY(%(ids)s)", *base]), {**args, "ids": pid})} if pid else {}
        res["items"] = [rows[i] for i in pid if i in rows]
        if wanted:
            res["facets"] = listing.facet_counts(c, from_sql="project_application p", base=base, filters=filt,
                                                 dims={"status": "p.status"}, wanted=wanted, args=args)
        if summary:
            r = c.execute("SELECT count(*), count(*) FILTER (WHERE p.flags->>'cross_region' = 'true'), "
                          f"count(*) FILTER (WHERE {_APP_DUP}) FROM project_application p"
                          f"{listing._where([*base, PENDING])}", args).fetchone()
            res["summary"] = {"pending": r[0], "pending_cross_region": r[1], "pending_duplicate": r[2]}
    return res


@router.get("/api/admin/applications/{app_id}", tags=[T.APPS])
def application_detail(app_id: int, request: Request):
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        return _load_app(c, P, _app_scope(P), app_id)


@router.post("/api/admin/applications/{app_id}/withdraw", tags=[T.APPS])
def application_withdraw(app_id: int, request: Request):
    """撤回：提交方（本服务商管理员或平台管理员）把在审的单子收回。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = _app_scope(P, write=True)
        with c.transaction():
            d = _load_app(c, P, sc, app_id, lock=True)
            if d["status"] != "pending":
                raise ApiError(409, f"application is {d['status']}", code="state_changed")
            c.execute("UPDATE project_application SET status = 'withdrawn', updated_at = now() WHERE id = %s", (app_id,))
            audit(c, request, "project.withdraw", "application", app_id, {"project_name": d["project_name"]},
                  agent_id=d["agent_id"], principal=P)
        return _load_app(c, P, sc, app_id)


@router.post("/api/admin/applications/{app_id}/approve", tags=[T.APPS])
def application_approve(app_id: int, body: ApproveBody, request: Request):
    """通过：只有平台管理员。数据库函数一次事务建 / 复用客户、建组织节点和站（站码系统生成）。
    PROJECT_STAGE_FLOW 关（默认）：必须带许可起止日期，同一事务建一条 paid 许可，站为已交付（delivered，同上线前）。
    开（P1-07）：approve_project_lead，项目阶段 = 跟进（lead），不建许可（签合同时才建），请求体里的许可日期传了也忽略。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        P.require_platform_admin()
        sc = _app_scope(P)
        d = _load_app(c, P, sc, app_id)
        comment = (body.comment or "").strip() or None
        lead = stage.flow()
        ls, le = body.license_starts_on, body.license_ends_on
        if not lead:
            if ls is None or le is None:
                raise HTTPException(400, "license_starts_on / license_ends_on: 通过时要给年费许可起止日期")
            if le < ls:
                raise HTTPException(400, "license_ends_on: 到期日不能早于起始日")
        try:
            with c.transaction():
                if lead:
                    tid, sid, scode, reused = c.execute("SELECT * FROM approve_project_lead(%s, %s, %s)",
                                                        (app_id, P.user["id"], comment)).fetchone()
                    extra = {"from_stage": None, "to_stage": "lead"}
                else:
                    tid, sid, scode, reused = c.execute("SELECT * FROM approve_project_application(%s, %s, %s, %s, %s)",
                                                        (app_id, P.user["id"], comment, ls, le)).fetchone()
                    audit(c, request, "license.create", "station", sid,
                          {"station_code": scode, "kind": "paid", "starts_on": ls.isoformat(), "ends_on": le.isoformat()},
                          station_id=sid, tenant_id=tid, agent_id=d["agent_id"], principal=P)
                    extra = {"license_starts_on": ls.isoformat(), "license_ends_on": le.isoformat()}
                audit(c, request, "project.approve", "application", app_id,
                      {"project_name": d["project_name"], "customer_name": d["customer_name"], "station_code": scode,
                       "tenant_reused": reused, "comment": comment, **extra},
                      station_id=sid, tenant_id=tid, agent_id=d["agent_id"], principal=P)
        except pg_errors.ObjectNotInPrerequisiteState:
            raise ApiError(409, "登记单已审核或已撤回", code="state_changed") from None
        except pg_errors.UniqueViolation:
            raise HTTPException(409, "同信用代码的客户正在被另一张单子创建，请重试") from None
        return _load_app(c, P, sc, app_id)


@router.post("/api/admin/applications/{app_id}/reject", tags=[T.APPS])
def application_reject(app_id: int, body: ReviewBody, request: Request):
    """驳回：只有平台管理员；必须填意见，body {"comment", "confirm": 项目名}。"""
    comment = (body.comment or "").strip()
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        P.require_platform_admin()
        sc = _app_scope(P)
        d = _load_app(c, P, sc, app_id)
        if not comment:
            raise HTTPException(400, "comment: 驳回要填意见")
        if body.confirm != d["project_name"]:
            raise ApiError(400, "confirm: 请求体要带 confirm，值等于项目名", code="confirm_required")
        with c.transaction():
            r = c.execute("UPDATE project_application SET status = 'rejected', reviewed_by = %s, reviewed_at = now(), "
                          "review_comment = %s, updated_at = now() WHERE id = %s AND status = 'pending' RETURNING id",
                          (P.user["id"], comment, app_id)).fetchone()
            if r is None:
                raise ApiError(409, "登记单已审核或已撤回", code="state_changed")
            audit(c, request, "project.reject", "application", app_id,
                  {"project_name": d["project_name"], "comment": comment}, agent_id=d["agent_id"], principal=P)
        return _load_app(c, P, sc, app_id)


PROJECT_SQL = f"""
SELECT s.id, s.code, s.name, s.tenant_id, t.name, coalesce(s.address, t.address), s.station_type, s.city_code,
       s.created_at, a.id, a.name, a.code, a.contact_name, a.contact_phone, a.is_direct, {A.PENDING_SQL},
       (SELECT max(b.ts_recv) > now() - interval '30 seconds' FROM ingest_batch b JOIN gateway g ON g.id = b.gateway_id
        WHERE g.station_id = s.id AND b.ts_recv > now() - interval '10 minutes'),
       (SELECT max(p.id) FROM project_application p WHERE p.station_id = s.id),
       l.license_id, l.kind, l.starts_on, l.ends_on, l.note, t.raw_retention_days, stt.name,
       s.stage, s.stage_since, s.contract_no, s.signed_on, s.delivered_on, lp.products
FROM station s JOIN tenant t ON t.id = s.tenant_id JOIN agent a ON a.id = s.agent_id
LEFT JOIN station_license_state l ON l.station_id = s.id LEFT JOIN station_type stt ON stt.code = s.station_type
LEFT JOIN station_license lp ON lp.id = l.license_id
"""


def _project_json(r, sc: authz.AdminScope) -> dict:
    status = "pending" if r[15] else ("online" if r[16] else "offline")   # 接入中 / 运行 / 离线
    d = {"id": r[0], "code": r[1], "name": r[2], "tenant": {"id": r[3], "name": r[4]}, "address": r[5],
         "station_type": r[6], "station_type_name": r[24], "status": status, "online": bool(r[16]),
         "agent": {"name": r[10], "contact_name": r[12], "contact_phone": r[13]}}
    priv = _privileged(sc, r[9])   # 按站判，混合角色时乙站仍按客户口径
    if priv:   # 客户侧（细则 5）：没有服务商 id / 编码、区划码、登记单
        d["agent"].update(id=r[9], code=r[11], is_direct=r[14])
        d.update(city_code=r[7], created_at=_iso(r[8]), application_id=r[17])
    on = license.today()
    d["license"] = license.info(on, _lic(r), customer=not priv, lead=r[25] == "lead")
    d.update(stage.info(r[25], r[26], r[27], r[28], r[29], on, internal=priv))   # 项目阶段（P1-07）：合同编号只给平台 / 本服务商
    d["retention_days"] = r[23]   # 所属客户的原始数据保留天数（细则 5：客户侧也能看，只读）
    return d


def _lic(r) -> dict | None:
    return None if r[18] is None else {"license_id": r[18], "kind": r[19], "starts_on": r[20], "ends_on": r[21], "note": r[22],
                                       "products": r[30]}


_ONLINE_SQL = ("(SELECT max(b.ts_recv) > now() - interval '30 seconds' FROM ingest_batch b JOIN gateway g ON g.id = b.gateway_id "
               "WHERE g.station_id = s.id AND b.ts_recv > now() - interval '10 minutes')")
# 许可状态的 SQL 版（同 license.state，逐状态比对见 tests/test_list_p6_db.py）；%(_today)s = license.today()；要有别名 s 的 station
LIC_STATE_SQL = (
    "CASE WHEN l.license_id IS NULL THEN (CASE WHEN s.stage = 'lead' THEN 'not_activated' ELSE 'suspended' END) WHEN l.kind = 'internal' THEN 'active' "
    f"WHEN l.ends_on - %(_today)s::date > {license.REMIND_DAYS} THEN 'active' "
    "WHEN l.ends_on >= %(_today)s::date THEN 'expiring' "
    f"WHEN %(_today)s::date - l.ends_on <= {license.GRACE_DAYS} THEN 'grace' "
    f"WHEN (l.ends_on + interval '{license.ARCHIVE_MONTHS} months')::date < %(_today)s::date THEN 'archive_due' "
    "ELSE 'suspended' END")
# 项目 / 许可列表共用的外层：状态、许可状态都是计算列，外层再筛（规范 §6 第 8、9 项）
PROJECT_FROM = f"""(SELECT s.id, s.code, s.name, s.agent_id, s.station_type, s.stage, s.created_at, t.name AS tname,
       coalesce(s.address, t.address) AS addr,
       CASE WHEN {A.PENDING_SQL} THEN 'pending' WHEN coalesce({_ONLINE_SQL}, false) THEN 'online' ELSE 'offline' END AS st,
       {LIC_STATE_SQL} AS lic_state, l.ends_on AS lic_end
FROM station s JOIN tenant t ON t.id = s.tenant_id LEFT JOIN station_license_state l ON l.station_id = s.id) x"""
# 配置里的站序（config/stations.yaml order），不在表里的排最后，再按 id
_ORD = "coalesce(array_position(%(_order)s::text[], x.code), 2147483647)"
_LIC_END = "coalesce(x.lic_end, 'infinity'::date)"
PROJECT_SORTS = {
    "default": (_SK(_ORD), _SK("x.id")),
    "name": (_SK("x.name", kind="str"), _SK("x.id")), "-name": (_SK("x.name", True, "str"), _SK("x.id", True)),
    "created_at": (_SK("x.created_at", kind="time"), _SK("x.id")), "-created_at": (_SK("x.created_at", True, "time"), _SK("x.id", True)),
    "license_end": (_SK(_LIC_END, kind="time"), _SK("x.id")), "-license_end": (_SK(_LIC_END, True, "time"), _SK("x.id", True)),
}
PROJECT_FACETS = ("status", "license_state", "station_type", "stage")
LICENSE_SORTS = {"default": PROJECT_SORTS["default"], "ends_on": PROJECT_SORTS["license_end"], "-ends_on": PROJECT_SORTS["-license_end"]}


_STAGES = stage.STAGES   # 查询参数名 stage 会遮住模块名，列表接口里用这个


def _station_order() -> list[str]:
    o = A.STATION_CFG["order"]
    return sorted(o, key=o.get)


def _int_multi(raw: str | None, name: str) -> list[int] | None:
    if raw is None or raw.strip() == "":
        return None
    try:
        v = list(dict.fromkeys(int(x) for x in raw.split(",")))
    except ValueError:
        raise ApiError(400, f"{name}: comma-separated integers", "invalid_filter") from None
    if len(v) > 20:
        raise ApiError(400, f"{name}: at most 20 values", "invalid_filter")
    return v


@router.get("/api/admin/projects", tags=[T.PROJECTS])
def projects_list(request: Request,
                  q: str | None = Query(None, description="搜索项目名、站码、客户名、地址（不分大小写的包含匹配）"),
                  agent_id: str | None = Query(None, description="服务商 id，逗号分隔多值（客户侧忽略）"),
                  status: str | None = Query(None, description="pending / online / offline，逗号分隔多值"),
                  license_state: str | None = Query(None, description="active / expiring / grace / suspended / archive_due / not_activated（未开通），逗号分隔多值"),
                  station_type: str | None = Query(None, description="站房类型编码，逗号分隔多值"),
                  stage: str | None = Query(None, description="项目阶段 lead（跟进）/ signed（已签合同）/ delivered（已交付），逗号分隔多值；"
                                                              "登记网关的项目下拉用 signed,delivered"),
                  view: str | None = Query(None, description="brief = 只要下拉用的精简字段（id、code、name，内部口径另带 agent_id）"),
                  sort: str | None = Query(None, description="default（配置里的站序，再按 id）/ name / -name / created_at / -created_at / license_end / -license_end"),
                  facets: str | None = Query(None, description="逗号分隔：status,license_state,station_type,stage。每个维度不应用自己的筛选"),
                  params: listing.PageParams = Depends(listing.page_params)):
    """项目列表，页码分页。状态（接入中 / 运行 / 离线）和许可状态在 SQL 里算，外层筛选。每项带项目阶段（stage 等，见 newco/stage.py info）。"""
    st_f = listing.parse_multi(status, "status", allowed=("pending", "online", "offline"))
    ls_f = listing.parse_multi(license_state, "license_state", allowed=license.STATES)
    ty_f = listing.parse_multi(station_type, "station_type")   # 编码对照字典在连接里校验
    sg_f = listing.parse_multi(stage, "stage", allowed=_STAGES)
    ag_f = _int_multi(agent_id, "agent_id")
    if view not in (None, "", "brief"):
        raise ApiError(400, "view: only 'brief'", "invalid_filter")
    sname = listing.parse_sort(sort, PROJECT_SORTS, "default")
    wanted = listing.parse_facets(facets, PROJECT_FACETS)
    qv = listing.parse_q(q)
    with A.pool.connection() as c:
        sc = authz.principal(c, request).require_admin_scope("projects")
        if ty_f:
            api_station_types.check_codes(c, ty_f)
        args: dict = {"_today": license.today(), "_order": _station_order()}
        base = []
        if sc.station_ids is not None:
            args["vis"] = list(sc.station_ids)
            base.append("x.id = ANY(%(vis)s)")
        if ag_f and sc.kind in ("platform", "agent"):   # 客户侧没有服务商筛选
            args["f_agent"] = ag_f
            base.append("x.agent_id = ANY(%(f_agent)s)")
        filt = {"status": listing.multi_condition("x.st", st_f, args, "f_st"),
                "license_state": listing.multi_condition("x.lic_state", ls_f, args, "f_ls"),
                "station_type": listing.multi_condition("x.station_type", ty_f, args, "f_ty"),
                "stage": listing.multi_condition("x.stage", sg_f, args, "f_sg"),
                "q": listing.search_condition(("x.name", "x.code", "x.tname", "x.addr"), qv, args)}
        res = listing.fetch_page(c, cols="x.id", from_sql=PROJECT_FROM, conds=[*base, *filt.values()], args=args,
                                 keys=PROJECT_SORTS[sname], params=params, row=lambda r: r[0])
        pid = res["items"]
        if not pid:
            res["items"] = []
        elif view == "brief":
            rows = {r[0]: r for r in c.execute("SELECT id, code, name, agent_id, stage FROM station WHERE id = ANY(%s)", (pid,))}
            res["items"] = [{"id": r[0], "code": r[1], "name": r[2], "stage": r[4], **({"agent_id": r[3]} if _privileged(sc, r[3]) else {})}
                            for r in (rows.get(i) for i in pid) if r]
        else:
            vis = "" if sc.station_ids is None else " AND s.id = ANY(%s)"   # 第二次查询重套可见范围（同 P4 _vis）
            rows = {r[0]: r for r in c.execute(PROJECT_SQL + "WHERE s.id = ANY(%s)" + vis,
                                               (pid, *([list(sc.station_ids)] if vis else [])))}
            res["items"] = [_project_json(rows[i], sc) for i in pid if i in rows]
        if wanted:
            res["facets"] = listing.facet_counts(c, from_sql=PROJECT_FROM, base=base, filters=filt, wanted=wanted, args=args,
                                                 dims={"status": "x.st", "license_state": "x.lic_state", "station_type": "x.station_type",
                                                       "stage": "x.stage"})
            if "station_type" in res["facets"]:   # 客户侧不能调字典接口：筛选项的名称 / 停用标记随 facets 给（P7 Fable 决定）
                res["facet_labels"] = {"station_type": api_station_types.labels(c, res["facets"]["station_type"], ty_f)}
    return res


def _load_project(c, P: authz.Principal, sc: authz.AdminScope, station_id: int) -> dict:
    r = c.execute(PROJECT_SQL + "WHERE s.id = %s", (station_id,)).fetchone()
    if r is None:
        raise HTTPException(*P.gone(f"project {station_id} not found", "not your project"))
    if not sc.sees_station(station_id):
        raise HTTPException(403, "not your project")
    return _project_json(r, sc)


@router.get("/api/admin/projects/{station_id}", tags=[T.PROJECTS])
def project_detail(station_id: int, request: Request):
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = P.require_admin_scope("projects")
        d = _load_project(c, P, sc, station_id)
        if d.get("application_id"):
            try:
                d["application"] = _load_app(c, P, _app_scope(P), d["application_id"])
            except HTTPException:   # 兜底：登记单不归自己时只是不带，不让整页 403
                d["application"] = None
        return d


@router.post("/api/admin/projects/{station_id}/agent", tags=[T.PROJECTS])
def project_change_agent(station_id: int, body: ChangeAgentBody, request: Request):
    """换服务商：只有平台管理员，body {"agent_id", "confirm": 站码}。只改 station.agent_id；原服务商管理员立即看不到。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        P.require_platform_admin()
        new = c.execute("SELECT id, name, status FROM agent WHERE id = %s", (body.agent_id,)).fetchone()
        if new is None:
            raise HTTPException(404, f"agent {body.agent_id} not found")
        if new[2] != "active":
            raise HTTPException(400, "不能换到已停用的服务商")
        with c.transaction():
            r = c.execute("SELECT s.code, s.agent_id, a.name, s.tenant_id FROM station s JOIN agent a ON a.id = s.agent_id "
                          "WHERE s.id = %s FOR NO KEY UPDATE OF s", (station_id,)).fetchone()
            if r is None:
                raise HTTPException(404, f"project {station_id} not found")
            if body.confirm != r[0]:
                raise ApiError(400, "confirm: 请求体要带 confirm，值等于站码", code="confirm_required")
            if r[1] == new[0]:
                raise HTTPException(400, "已经属于该服务商")
            c.execute("UPDATE station SET agent_id = %s WHERE id = %s", (new[0], station_id))
            moved = _move_applications(c, station_id, new[0])
            pushes = _cancel_pushes(c, station_id)
            assets = _move_assets(c, request, station_id, new[0])
            audit(c, request, "project.change_agent", "station", station_id,
                  {"station_code": r[0], "from_agent_id": r[1], "from_agent_name": r[2], "to_agent_id": new[0],
                   "to_agent_name": new[1], "applications_moved": moved, "assets_moved": assets, "pushes_cancelled": pushes}, station_id=station_id, tenant_id=r[3], agent_id=new[0], principal=P)
        return _load_project(c, P, P.require_admin_scope("projects"), station_id)


# ---------------- 项目阶段（P1-07）：跟进 → 已签合同 → 已交付；只有平台管理员能标记（产品决策：签约会触发许可和计费） ----------------

class SignBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{
        "contract_no": "HT-2026-0012", "signed_on": "2026-12-09", "license_starts_on": "2026-12-09",
        "license_ends_on": "2027-12-08", "products": ["ops"], "confirm": "st-3f9a1c2e"}]})
    contract_no: str = Field(min_length=1, max_length=100, description="合同编号")
    signed_on: date = Field(description="签约日期")
    license_starts_on: date = Field(description="年费许可起始日（同一事务建一条付费许可）")
    license_ends_on: date = Field(description="年费许可到期日，不早于起始日")
    products: list[Product] | None = Field(None, min_length=1, description="这条许可开通的产品模块（energy 能源管理 / ops 设备运维，"
                                                                         "至少一个）。不带 = 两个都开（P1-11）")
    confirm: str | None = Field(None, description="二次确认：站码")


class DeliverBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"delivered_on": "2026-12-20", "confirm": "st-3f9a1c2e"}]})
    delivered_on: date = Field(description="交付日期，不早于签约日期")
    confirm: str | None = Field(None, description="二次确认：站码")


class StageOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "id": 12, "code": "st-3f9a1c2e", "name": "一号空压站", "stage": "delivered", "stage_name": "已交付",
        "stage_since": "2026-12-20T10:02:00+08:00", "contract_no": "HT-2026-0012", "signed_on": "2026-12-09",
        "delivered_on": "2026-12-20", "lead_days": None, "lead_overdue": False, "license_state": "active", "license_id": 31,
        "products": ["ops"], "gateway_online": False, "warning_code": "no_gateway_online", "warning": "还没有网关在线"}]})
    id: int = Field(description="项目（站）id")
    code: str = Field(description="站码")
    name: str = Field(description="项目名称")
    stage: str = Field(description="项目阶段：lead 跟进 / signed 已签合同 / delivered 已交付")
    stage_name: str = Field(description="阶段中文名")
    stage_since: str | None = Field(description="进入当前阶段的时间；上线前已有的站为空")
    contract_no: str | None = Field(description="合同编号")
    signed_on: str | None = Field(description="签约日期")
    delivered_on: str | None = Field(description="交付日期")
    lead_days: int | None = Field(description="已跟进天数（只在跟进阶段有值）")
    lead_overdue: bool = Field(description="跟进天数超过 PROJECT_LEAD_REMIND_DAYS（默认 90）：只提醒，不自动处理")
    license_state: str = Field(description="当前年费许可状态（同 /api/admin/licenses 的 state；签合同后一般是 active）")
    license_id: int | None = Field(description="当前（最新一条）许可 id")
    products: list[str] | None = Field(None, description="当前许可开通的产品模块（energy / ops）；没有许可行时为 null（P1-11）")
    gateway_online: bool = Field(description="项目下是否有网关在线（30 秒内有上报，口径同项目列表）")
    warning_code: str | None = Field(None, description="提示码：no_gateway_online = 标记已交付时还没有网关在线（不拦，只提示）")
    warning: str | None = Field(None, description="提示文字")


_STAGE_DOC = {**perm.platform(True), "x-rate-limit": "无单独限流（走全局会话鉴权）。"}
_STAGE_ERRS = {401: {"description": "未登录或会话过期"}, 403: {"description": "不是平台管理员"},
               404: {"description": "项目不存在"}, 400: {"description": "confirm 不是站码（confirm_required），或日期先后不对"},
               409: {"description": "阶段不对（state_changed）：标记已签合同要在跟进阶段，标记已交付要在已签合同阶段"}}
_GW_ONLINE_SQL = ("coalesce((SELECT max(b.ts_recv) > now() - interval '30 seconds' FROM ingest_batch b JOIN gateway g ON g.id = b.gateway_id "
                  "WHERE g.station_id = s.id AND b.ts_recv > now() - interval '10 minutes'), false)")


def _stage_out(c, station_id: int) -> dict:
    r = c.execute(f"SELECT s.id, s.code, s.name, s.stage, s.stage_since, s.contract_no, s.signed_on, s.delivered_on, {_GW_ONLINE_SQL} "
                  "FROM station s WHERE s.id = %s", (station_id,)).fetchone()
    on = license.today()
    lic = license.load(c, [station_id])[station_id]
    return {"id": r[0], "code": r[1], "name": r[2], **stage.info(r[3], r[4], r[5], r[6], r[7], on, internal=True),
            "license_state": license.state(on, lic, r[3] == "lead"), "license_id": lic["license_id"] if lic else None,
            "products": product_mod.effective(lic["products"]) if lic and lic.get("products") is not None else None, "gateway_online": bool(r[8])}


def _stage_lock(c, station_id: int, confirm: str | None) -> tuple:
    r = c.execute("SELECT code, tenant_id, agent_id, stage FROM station WHERE id = %s FOR UPDATE", (station_id,)).fetchone()
    if r is None:
        raise HTTPException(404, f"project {station_id} not found")
    if confirm != r[0]:
        raise ApiError(400, "confirm: 请求体要带 confirm，值等于站码", code="confirm_required")
    return r


@router.post("/api/admin/projects/{station_id}/sign", tags=[T.PROJECTS], response_model=StageOut, summary="标记已签合同",
             responses=_STAGE_ERRS, openapi_extra=_STAGE_DOC)
def project_sign(body: SignBody, request: Request, station_id: int = Path(description="项目（站）id")):
    """跟进 → 已签合同：记合同编号、签约日期，同一事务建一条付费（paid）年费许可（库函数 sign_project）。只有平台管理员。
    请求体 confirm = 站码。不在跟进阶段 → 409 state_changed。操作日志 project.sign（from_stage / to_stage、合同编号、许可 id）
    和 license.create 各一条。签合同前跟进阶段的项目许可状态是 not_activated（未开通）。
    products = 这条许可开通的产品模块，不带 = 两个都开（库函数 sign_project 7 参数版，P1-11）。"""
    if body.license_ends_on < body.license_starts_on:
        raise HTTPException(400, "license_ends_on: 到期日不能早于起始日")
    contract = body.contract_no.strip()
    if not contract:
        raise HTTPException(400, "contract_no: 合同编号不能为空")
    prods = product_mod.normalize(body.products or product_mod.PRODUCTS)
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        P.require_platform_admin()
        try:
            with c.transaction():
                r = _stage_lock(c, station_id, body.confirm)
                lid = c.execute("SELECT sign_project(%s, %s, %s, %s, %s, %s, %s)",
                                (station_id, P.user["id"], contract, body.signed_on, body.license_starts_on, body.license_ends_on,
                                 prods)).fetchone()[0]
                audit(c, request, "project.sign", "station", station_id,
                      {"station_code": r[0], "from_stage": r[3], "to_stage": "signed", "contract_no": contract,
                       "signed_on": body.signed_on.isoformat(), "license_id": lid, "products": prods},
                      station_id=station_id, tenant_id=r[1], agent_id=r[2], principal=P)
                audit(c, request, "license.create", "station", station_id,   # 客户可见类（license.*）：不写合同编号
                      {"station_code": r[0], "license_id": lid, "kind": "paid", "starts_on": body.license_starts_on.isoformat(),
                       "ends_on": body.license_ends_on.isoformat(), "products": prods}, station_id=station_id, tenant_id=r[1], agent_id=r[2], principal=P)
        except pg_errors.ObjectNotInPrerequisiteState:
            raise ApiError(409, "项目不在跟进阶段（已签合同或已交付）", code="state_changed") from None
        except pg_errors.DuplicateObject:
            raise ApiError(409, "项目已有付费许可（不是经签合同建的），请先核对许可记录再签合同", code="state_changed") from None
        except pg_errors.InvalidParameterValue:
            raise HTTPException(400, "合同编号、签约日期、许可起止日期都要填，到期日不能早于起始日") from None
        return _stage_out(c, station_id)


@router.post("/api/admin/projects/{station_id}/deliver", tags=[T.PROJECTS], response_model=StageOut, summary="标记已交付",
             responses=_STAGE_ERRS, openapi_extra=_STAGE_DOC)
def project_deliver(body: DeliverBody, request: Request, station_id: int = Path(description="项目（站）id")):
    """已签合同 → 已交付：记交付日期（库函数 mark_project_delivered）。只有平台管理员；请求体 confirm = 站码。
    不强拦：项目下还没有网关在线也照样标记，响应里 warning_code = no_gateway_online。不在已签合同阶段 → 409 state_changed；
    交付日期早于签约日期 → 400。操作日志 project.deliver（from_stage / to_stage、交付日期、当时是否有网关在线）。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        P.require_platform_admin()
        try:
            with c.transaction():
                r = _stage_lock(c, station_id, body.confirm)
                online = c.execute(f"SELECT {_GW_ONLINE_SQL} FROM station s WHERE s.id = %s", (station_id,)).fetchone()[0]
                c.execute("SELECT mark_project_delivered(%s, %s)", (station_id, body.delivered_on))
                audit(c, request, "project.deliver", "station", station_id,
                      {"station_code": r[0], "from_stage": r[3], "to_stage": "delivered", "delivered_on": body.delivered_on.isoformat(),
                       "gateway_online": bool(online)}, station_id=station_id, tenant_id=r[1], agent_id=r[2], principal=P)
        except pg_errors.ObjectNotInPrerequisiteState:
            raise ApiError(409, "项目不在已签合同阶段", code="state_changed") from None
        except pg_errors.InvalidParameterValue:
            raise HTTPException(400, "delivered_on: 交付日期不能早于签约日期") from None
        out = _stage_out(c, station_id)
    if not out["gateway_online"]:
        out.update(warning_code="no_gateway_online", warning="还没有网关在线")
    return out


# ---------------- 年费许可（第 13 段）：能力表「年费许可」——平台写、服务商本服务商只读、客户侧只读且裁字段 ----------------

def _privileged(sc: authz.AdminScope, agent_id: int | None) -> bool:
    """备注 / 历史 / 服务商内部字段按站判（Codex 关口 D）：平台，或该站属于自己管辖的服务商。
    一个账号在甲站是服务商管理员、在乙站只是巡查员时，sc.kind 是 agent，但乙站仍按客户口径裁字段。"""
    return sc.kind == "platform" or (sc.kind == "agent" and agent_id is not None and agent_id in (sc.agent_ids or ()))


@router.get("/api/admin/licenses", tags=[T.LICENSES])
def licenses_list(request: Request,
                  state: str | None = Query(None, description="active / expiring / grace / suspended / archive_due / not_activated（未开通），逗号分隔多值"),
                  q: str | None = Query(None, description="搜索项目名、站码、客户名"),
                  sort: str | None = Query(None, description="default（同项目列表的站序）/ ends_on / -ends_on"),
                  facets: str | None = Query(None, description="state = 各许可状态的数量（不应用 state 筛选）"),
                  params: listing.PageParams = Depends(listing.page_params)):
    """许可列表，页码分页；许可状态复用项目列表的 SQL 计算列。另带 enforced（总开关）和 today。"""
    st_f = listing.parse_multi(state, "state", allowed=license.STATES)
    sname = listing.parse_sort(sort, LICENSE_SORTS, "default")
    wanted = listing.parse_facets(facets, ("state",))
    qv = listing.parse_q(q)
    on = license.today()
    with A.pool.connection() as c:
        sc = authz.principal(c, request).require_admin_scope("licenses")
        args: dict = {"_today": on, "_order": _station_order()}
        base = []
        if sc.station_ids is not None:
            args["vis"] = list(sc.station_ids)
            base.append("x.id = ANY(%(vis)s)")
        filt = {"state": listing.multi_condition("x.lic_state", st_f, args, "f_ls"),
                "q": listing.search_condition(("x.name", "x.code", "x.tname"), qv, args)}
        res = listing.fetch_page(c, cols="x.id", from_sql=PROJECT_FROM, conds=[*base, *filt.values()], args=args,
                                 keys=LICENSE_SORTS[sname], params=params, row=lambda r: r[0])
        pid = res["items"]
        vis = "" if sc.station_ids is None else " AND s.id = ANY(%s)"
        rows = {r[0]: r for r in c.execute("SELECT s.id, s.code, s.name, s.tenant_id, t.name, s.agent_id, s.stage FROM station s "
                                           "JOIN tenant t ON t.id = s.tenant_id WHERE s.id = ANY(%s)" + vis,
                                           (pid, *([list(sc.station_ids)] if vis else [])))} if pid else {}
        lics = license.load(c, list(rows)) if rows else {}
        res["items"] = [{"station_id": r[0], "code": r[1], "name": r[2], "tenant": {"id": r[3], "name": r[4]},
                         **license.info(on, lics[r[0]], customer=not _privileged(sc, r[5]), lead=r[6] == "lead")}
                        for r in (rows.get(i) for i in pid) if r]
        if wanted:
            res["facets"] = listing.facet_counts(c, from_sql=PROJECT_FROM, base=base, filters=filt, wanted=wanted, args=args,
                                                 dims={"state": "x.lic_state"})
    res.update(enforced=license.enforce(), today=on.isoformat())
    return res


def _license_detail(c, P: authz.Principal, sc: authz.AdminScope, station_id: int) -> dict:
    r = c.execute("SELECT id, code, name, tenant_id, agent_id, stage FROM station WHERE id = %s", (station_id,)).fetchone()
    if r is None:
        raise HTTPException(*P.gone(f"project {station_id} not found", "not your project"))
    if not sc.sees_station(station_id):
        raise HTTPException(403, "not your project")
    on = license.today()
    d = {"station_id": r[0], "code": r[1], "name": r[2], "enforced": license.enforce(),
         **license.info(on, license.load(c, [station_id])[station_id], customer=not _privileged(sc, r[4]), lead=r[5] == "lead")}
    if _privileged(sc, r[4]):
        d["history"] = [{"id": h[0], "kind": h[1], "starts_on": h[2].isoformat(), "ends_on": h[3].isoformat() if h[3] else None,
                         "note": h[4], "created_by": h[5], "created_at": _iso(h[6]), "products": product_mod.effective(h[7])} for h in c.execute(
            "SELECT l.id, l.kind, l.starts_on, l.ends_on, l.note, u.display_name, l.created_at, l.products FROM station_license l "
            "LEFT JOIN users u ON u.id = l.created_by WHERE l.station_id = %s ORDER BY l.id DESC", (station_id,)).fetchall()]
    return d


@router.get("/api/admin/projects/{station_id}/license", tags=[T.LICENSES])
def license_detail(station_id: int, request: Request):
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        return _license_detail(c, P, P.require_admin_scope("licenses"), station_id)


def _license_append(request: Request, station_id: int, action: str, starts_on: date | None, ends_on: date | None,
                    note: str | None, confirm: str | None, products: list[str] | None = None) -> dict:
    """续费 / 改到期日 / 改模块：只追加一行，不改旧行；状态视图取最新一行，所以下一次请求立即生效。
    products 不带 = 沿用当前那一行的模块（没有许可行时两个都开）。改模块（license.set_products）= 类型、起止日期都沿用当前许可
    （加购对齐到期日，产品决策），内部许可改完仍是内部。"""
    prods = product_mod.normalize(products) if products is not None else None
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = P.require_admin_scope("licenses", write=True)
        with c.transaction():
            r = c.execute("SELECT code, tenant_id, agent_id, stage FROM station WHERE id = %s FOR UPDATE", (station_id,)).fetchone()
            if r is None:
                raise HTTPException(*P.gone(f"project {station_id} not found", "not your project"))
            if not sc.sees_station(station_id):
                raise HTTPException(403, "not your project")
            if r[3] == "lead":   # 不看开关：跟进阶段的许可只能由「标记已签合同」建（sign_project），续费 / 改期不能绕过
                raise ApiError(409, "项目还在跟进阶段，请先标记已签合同", code="state_changed")
            if confirm != r[0]:
                raise ApiError(400, "confirm: 请求体要带 confirm，值等于站码", code="confirm_required")
            cur = license.load(c, [station_id])[station_id]
            cur_prods = product_mod.effective(cur["products"] if cur else None)
            kind = "paid"
            if action == "license.set_products":   # 加购 / 减购：只换模块，类型和起止日期对齐当前许可
                if not cur:
                    raise HTTPException(400, "当前没有许可，请先续费")
                if prods == cur_prods:
                    raise HTTPException(400, "products: 和当前开通的模块相同")
                kind, starts_on, ends_on = cur["kind"], cur["starts_on"], cur["ends_on"]
            else:
                if starts_on is None:   # 改到期日：沿用当前 paid 许可的起始日
                    if not cur or cur["kind"] != "paid":
                        raise HTTPException(400, "当前没有付费许可，请用续费")
                    starts_on = cur["starts_on"]
                if ends_on < starts_on:
                    raise HTTPException(400, "ends_on: 到期日不能早于起始日")
            new_prods = prods if prods is not None else cur_prods
            note = (note or "").strip() or None
            lid = c.execute("INSERT INTO station_license (station_id, kind, starts_on, ends_on, note, created_by, products) "
                            "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                            (station_id, kind, starts_on, ends_on, note, P.user["id"], new_prods)).fetchone()[0]
            on = license.today()
            audit(c, request, action, "station", station_id,   # 客户可见类（license.*）：不写备注
                  {"station_code": r[0], "license_id": lid, "starts_on": starts_on.isoformat(), "ends_on": ends_on.isoformat() if ends_on else None,
                   "from_state": license.state(on, cur, r[3] == "lead"), "from_ends_on": cur["ends_on"].isoformat() if cur and cur["ends_on"] else None,
                   "to_state": license.state(on, {"kind": kind, "ends_on": ends_on}),
                   "products": new_prods, "from_products": cur_prods if cur else None},
                  station_id=station_id, tenant_id=r[1], agent_id=r[2], principal=P)
        return _license_detail(c, P, sc, station_id)


@router.post("/api/admin/projects/{station_id}/license/renew", tags=[T.LICENSES])
def license_renew(station_id: int, body: RenewBody, request: Request):
    return _license_append(request, station_id, "license.renew", body.starts_on, body.ends_on, body.note, body.confirm, body.products)


@router.post("/api/admin/projects/{station_id}/license/end-date", tags=[T.LICENSES])
def license_end_date(station_id: int, body: EndDateBody, request: Request):
    return _license_append(request, station_id, "license.set_end", None, body.ends_on, body.note, body.confirm, body.products)


@router.post("/api/admin/projects/{station_id}/license/products", tags=[T.LICENSES], summary="改开通的产品模块（加购 / 减购）",
             response_model=LicenseOut, openapi_extra={**perm.admin("licenses", True), "x-rate-limit": "无单独限流（走全局会话鉴权）。"},
             responses={401: {"description": "未登录或会话过期"}, 403: {"description": "不是平台管理员"}, 404: {"description": "项目不存在"},
                        400: {"description": "confirm 不是站码（confirm_required）、没有许可行，或模块和当前相同"},
                        409: {"description": "项目还在跟进阶段（state_changed），先标记已签合同"}})
def license_products(body: ProductsBody, request: Request, station_id: int = Path(description="项目（站）id")):
    """追加一行许可，只换产品模块：类型、起止日期沿用当前许可（加购对齐到期日，产品决策；按比例收费不在系统里算）。只有平台管理员。
    请求体 confirm = 站码。跟进阶段 409 state_changed（先标记已签合同）；没有许可行、模块和当前相同 → 400。
    操作日志 license.set_products（products / from_products，客户可见类，不写备注）。返回同 GET /license。"""
    return _license_append(request, station_id, "license.set_products", None, None, body.note, body.confirm, body.products)


# ---------------- 设备台账 / 网关状态（第 15 段）：所有角色只读（细则 1），客户侧字段同看板（细则 6），不出连接参数 / 配置 ----------------

DEVICE_KINDS = {"compressor": "空压机", "meter": "电表", "ai_module": "模拟量模块", "sensor": "传感器", "other": "其他"}


def _scoped(sc: authz.AdminScope, cond: list, args: list, station_id: int | None) -> None:
    if sc.station_ids is not None:
        cond.append("s.id = ANY(%s)")
        args.append(list(sc.station_ids))
    if station_id is not None:
        cond.append("s.id = %s")
        args.append(station_id)


DEVICE_FROM = """(SELECT d.id, d.code, d.name, d.kind, coalesce(nullif(d.model, ''), dm.model_no) AS model, d.gateway_id AS gid, g.name AS gname, s.id AS sid,
       s.code AS scode, s.name AS sname, t.name AS tname,
       concat_ws(' ', g.name, d.gateway_id) AS gtext, da.asset_code AS acode, da.sn AS asn, d.asset_id AS aid,
       s.agent_id AS sagent, da.agent_id AS aagent, d.area_id
FROM device d JOIN station s ON s.id = d.station_id JOIN tenant t ON t.id = s.tenant_id LEFT JOIN gateway g ON g.id = d.gateway_id
LEFT JOIN device_model dm ON dm.id = d.model_id LEFT JOIN device_asset da ON da.id = d.asset_id
WHERE d.status <> 'retired') x"""   # 台账 = 当前在用的设备；已移出的在项目详情「设备配置」里按状态筛（决策记录 2026-12-08）
# 最近数据时间只看 7 天内（走 point_time 索引，不碰 8 天后压缩的块）；更早 = 空。按它排序时要给所有行算一遍（行数 = 设备数，可接受）
_DEV_LAST = ("(SELECT max(lt.time) FROM point p CROSS JOIN LATERAL (SELECT y.time FROM telemetry y WHERE y.point_id = p.id "
             "AND y.time > now() - interval '7 days' ORDER BY y.time DESC LIMIT 1) lt WHERE p.device_id = x.id)")
_DEV_LAST_K = f"coalesce({_DEV_LAST}, '-infinity'::timestamptz)"
_DORD = "coalesce(array_position(%(_order)s::text[], x.scode), 2147483647)"
DEVICE_SORTS = {
    "default": (_SK(_DORD), _SK("x.sid"), _SK("coalesce(x.code, '')", kind="str"), _SK("x.id")),
    "name": (_SK("coalesce(x.name, '')", kind="str"), _SK("x.id")), "-name": (_SK("coalesce(x.name, '')", True, "str"), _SK("x.id", True)),
    "last_seen_at": (_SK(_DEV_LAST_K, kind="time"), _SK("x.id")), "-last_seen_at": (_SK(_DEV_LAST_K, True, "time"), _SK("x.id", True)),
}


def _or(*conds: str | None) -> str | None:
    c = [x for x in conds if x]
    return "(" + " OR ".join(c) + ")" if c else None


def _area_condition(raw: str | None, args: dict) -> str | None:
    """按所在区域筛：区域 id（连下级区域一起）或 none（没划区域），逗号分隔多值。只收窄，可见范围另有条件管。"""
    v = [x.strip() for x in (raw or "").split(",") if x.strip()]
    ids = _int_multi(",".join(x for x in v if x != "none"), "area_id")
    if any(abs(i) > 2**63 - 1 for i in ids or []):   # 超出 bigint：库里会抛错，先拦成 400
        raise ApiError(400, "area_id: out of range", "invalid_filter")
    if ids:
        args["f_area"] = ids
    return _or("x.area_id IN (WITH RECURSIVE t(id) AS (SELECT id FROM station_area WHERE id = ANY(%(f_area)s::bigint[]) "
               "UNION SELECT a.id FROM station_area a JOIN t ON a.parent_id = t.id) SELECT id FROM t)" if ids else None,
               "x.area_id IS NULL" if "none" in v else None)


def _scope_x(sc: authz.AdminScope, args: dict, col: str = "x.sid") -> list[str]:
    if sc.station_ids is None:
        return []
    args["vis"] = list(sc.station_ids)
    return [f"{col} = ANY(%(vis)s)"]


@router.get("/api/admin/devices", tags=[T.DEVICES])
def devices_list(request: Request,
                 q: str | None = Query(None, description="搜索名称、编码、型号、网关名 / 网关编号、资产编码、铭牌序列号"
                                                         "（资产编码不分大小写、o / i / l 按 0 / 1 / 1 认，后 4 位以上就能搜到）"),
                 station_id: str | None = Query(None, description="项目（站）id，逗号分隔多值"),
                 kind: str | None = Query(None, description="设备类型，逗号分隔多值"),
                 gateway_id: str | None = Query(None, description="网关编号，逗号分隔多值"),
                 area_id: str | None = Query(None, description="所在区域 id（含下级区域），none = 没划区域；逗号分隔多值"),
                 sort: str | None = Query(None, description="default（项目站序、设备编码）/ name / -name / last_seen_at / -last_seen_at"),
                 facets: str | None = Query(None, description="逗号分隔：kind,station_id,area_id。每个维度不应用自己的筛选。area_id 只在筛了恰好一个项目时能要，"
                                                              "按设备直接所在的区域数（不含下级），没划区域的记在 none"),
                 params: listing.PageParams = Depends(listing.page_params)):
    """设备台账，页码分页。最近数据时间只对当前页的行算（按它排序时例外）。"""
    st_f = _int_multi(station_id, "station_id")
    kd_f = listing.parse_multi(kind, "kind", allowed=tuple(DEVICE_KINDS))
    gw_f = listing.parse_multi(gateway_id, "gateway_id")
    sname = listing.parse_sort(sort, DEVICE_SORTS, "default")
    wanted = listing.parse_facets(facets, ("kind", "station_id", "area_id"))
    if "area_id" in wanted and len(st_f or []) != 1:
        raise ApiError(400, "facets=area_id needs exactly one station_id", "invalid_filter")
    qv = listing.parse_q(q)
    with A.pool.connection() as c:
        sc = authz.principal(c, request).require_admin_scope("devices")
        # 台账（硬件详情入口）按行判，同 _privileged：平台，或这台设备的站归自己管辖的服务商（混合角色时别的站按客户口径给 null）；
        # 台账本身也要在自己名下，不然硬件详情是 404（项目换过服务商、原硬件还在原服务商名下）
        # 按行判（同 _privileged）。「台账也归这个服务商」这半句按 99q 的 device_asset_check_binding 是多余的（已安装台账的服务商必须等于站的服务商），
        # 留着只是兜底：万一哪天不一致，宁可不给链接也不给指向 404 的死链
        hw = lambda sagent, aagent: _privileged(sc, sagent) and (sc.kind == "platform" or aagent in (sc.agent_ids or ()))   # noqa: E731
        args: dict = {"_order": _station_order()}
        base = _scope_x(sc, args)
        filt = {"station_id": listing.multi_condition("x.sid", st_f, args, "f_sid"),
                "kind": listing.multi_condition("x.kind", kd_f, args, "f_kind"),
                "gateway_id": listing.multi_condition("x.gid", gw_f, args, "f_gw"),
                "area_id": _area_condition(area_id, args),
                "q": _or(listing.search_condition(("x.name", "x.code", "x.model", "x.gtext"), qv, args),
                         codes.hardware_condition("x.acode", "x.asn", qv, args))}
        res = listing.fetch_page(
            c, cols=f"x.id, x.code, x.name, x.kind, x.model, x.gid, x.gname, x.sid, x.scode, x.sname, x.tname, "
                    f"(SELECT count(*) FROM point p WHERE p.device_id = x.id), {_DEV_LAST}, x.aid, x.acode, x.sagent, x.aagent",
            from_sql=DEVICE_FROM, conds=[*base, *filt.values()], args=args, keys=DEVICE_SORTS[sname], params=params,
            row=lambda r: {"id": r[0], "code": r[1], "name": r[2], "kind": r[3], "kind_name": DEVICE_KINDS.get(r[3], r[3]),
                           "model": r[4], "gateway": {"id": r[5], "name": r[6] or r[5]} if r[5] else None,
                           "project": {"id": r[7], "code": r[8], "name": r[9]}, "tenant_name": r[10],
                           "points": r[11], "last_data_at": _iso(r[12]),
                           # 台账（硬件详情页的入口，P1-10）：按行判，见上面的 hw
                           "asset": {"id": r[13], "asset_code": r[14]} if r[13] and hw(r[15], r[16]) else None})
        if wanted:
            res["facets"] = listing.facet_counts(c, from_sql=DEVICE_FROM, base=base, filters=filt, wanted=wanted, args=args,
                                                 dims={"kind": "x.kind", "station_id": "x.sid", "area_id": "coalesce(x.area_id::text, 'none')"})
        from . import api_admin_models   # 晚导入：api_admin_models 导入了 api_admin
        if api_admin_models.spec_enabled() and res["items"]:   # 开关 MODEL_SPEC 开时每行多 spec：设备的规格完整型号（没记规格为 null）
            sp = dict(c.execute("SELECT d.id, ms.model_no FROM device d JOIN model_spec ms ON ms.id = d.spec_id WHERE d.id = ANY(%s)",
                                ([i["id"] for i in res["items"]],)).fetchall())
            for i in res["items"]:
                i["spec"] = sp.get(i["id"])
    return res


# 网关登记后从未上报过数据 = 接入中，不算离线：NEVER_REPORTED_SQL 和告警（diag_task.alarm_snapshot）共用


def _gateway_rows(c, cond: list, args: list) -> list[dict]:
    """网关状态（列表与运营概览共用）。在线口径同 api._gateway_ages / _realtime：最近一批的接收时间距今 < monitor.STALE_MIN_S；
    站还没有已接通的测点，或这台网关从未上报过数据 = 接入中。"""
    rows = c.execute(
        f"SELECT g.id, g.name, s.id, s.code, s.name, t.name, ({A.PENDING_SQL} OR {NEVER_REPORTED_SQL}), lb.t, extract(epoch FROM now() - lb.t), "
        "(SELECT count(*) FROM device d WHERE d.gateway_id = g.id AND d.status <> 'retired') "
        "FROM gateway g JOIN station s ON s.id = g.station_id JOIN tenant t ON t.id = s.tenant_id "
        "LEFT JOIN LATERAL (SELECT max(b.ts_recv) AS t FROM ingest_batch b WHERE b.gateway_id = g.id "
        "  AND b.ts_recv > now() - interval '30 days') lb ON true " + ("WHERE " + " AND ".join(cond) if cond else ""), args).fetchall()
    rows.sort(key=lambda r: (A.station_sort_key(r[3], r[2]), r[0]))
    return [{"id": r[0], "name": r[1] or r[0], "project": {"id": r[2], "code": r[3], "name": r[4]}, "tenant_name": r[5],
             "status": "pending" if r[6] else ("online" if r[8] is not None and r[8] < A.monitor.STALE_MIN_S else "offline"),
             "last_seen_at": _iso(r[7]), "devices": r[9]} for r in rows]


# 网关状态的 SQL 版（同 _gateway_rows 的口径，比对见 tests/test_list_p6_db.py）；%(_stale)s = monitor.STALE_MIN_S
GATEWAY_FROM = f"""(SELECT g.id, g.name, s.id AS sid, s.code AS scode, s.name AS sname, t.name AS tname, lb.t,
       CASE WHEN {A.PENDING_SQL} OR {NEVER_REPORTED_SQL} THEN 'pending'
            WHEN lb.t IS NOT NULL AND extract(epoch FROM now() - lb.t) < %(_stale)s THEN 'online' ELSE 'offline' END AS st
FROM gateway g JOIN station s ON s.id = g.station_id JOIN tenant t ON t.id = s.tenant_id
LEFT JOIN LATERAL (SELECT max(b.ts_recv) AS t FROM ingest_batch b WHERE b.gateway_id = g.id
  AND b.ts_recv > now() - interval '30 days') lb ON true) x"""
_GW_ST = "CASE x.st WHEN 'offline' THEN 0 WHEN 'pending' THEN 1 ELSE 2 END"
_GW_LAST = "coalesce(x.t, '-infinity'::timestamptz)"
GATEWAY_SORTS = {
    "default": (_SK(_GW_ST), _SK(_DORD), _SK("x.sid"), _SK("x.id", kind="str")),
    "last_seen_at": (_SK(_GW_LAST, kind="time"), _SK("x.id", kind="str")),
    "-last_seen_at": (_SK(_GW_LAST, True, "time"), _SK("x.id", True, "str")),
}


@router.get("/api/admin/gateways", tags=[T.DEVICES])
def gateways_list(request: Request, station_id: int | None = Query(None),
                  status: str | None = Query(None, description="online / offline / pending，逗号分隔多值"),
                  q: str | None = Query(None, description="搜索网关编号、名称、项目名、站码（网关编号不分大小写、可省略 KD-GW- 前缀、"
                                                          "o / i / l 按 0 / 1 / 1 认，后 4 位以上就能搜到；老网关编号原样匹配）"),
                  sort: str | None = Query(None, description="default（离线在前、接入中、在线，再按项目站序）/ last_seen_at / -last_seen_at"),
                  params: listing.PageParams = Depends(listing.page_params)):
    """网关状态，页码分页。counts 只受可见范围和 station_id 影响，不受 status / q 影响（侧栏角标、项目抽屉读它）。"""
    st_f = listing.parse_multi(status, "status", allowed=("online", "offline", "pending"))
    sname = listing.parse_sort(sort, GATEWAY_SORTS, "default")
    qv = listing.parse_q(q)
    with A.pool.connection() as c:
        sc = authz.principal(c, request).require_admin_scope("gateways")
        args: dict = {"_order": _station_order(), "_stale": A.monitor.STALE_MIN_S}
        base = _scope_x(sc, args)
        if station_id is not None:
            args["f_sid"] = station_id
            base.append("x.sid = %(f_sid)s")
        filt = [listing.multi_condition("x.st", st_f, args, "f_st"),
                _or(listing.search_condition(("x.id", "x.name", "x.sname", "x.scode"), qv, args),
                    codes.code_condition("x.id", qv, args, "_qgw", prefix="gw"))]
        res = listing.fetch_page(
            c, cols="x.id, x.name, x.sid, x.scode, x.sname, x.tname, x.st, x.t, (SELECT count(*) FROM device d WHERE d.gateway_id = x.id AND d.status <> 'retired'), "
                    "(SELECT cs.sw_version FROM gateway_config_state cs WHERE cs.gateway_id = x.id)",
            from_sql=GATEWAY_FROM, conds=[*base, *filt], args=args, keys=GATEWAY_SORTS[sname], params=params,
            row=lambda r: {"id": r[0], "display_code": codes.display_code(r[0]), "name": r[1] or r[0], "project": {"id": r[2], "code": r[3], "name": r[4]},
                           "tenant_name": r[5], "status": r[6], "last_seen_at": _iso(r[7]), "devices": r[8],
                           "sw_version": r[9]})   # 网关自报的程序版本；没报过为 null
        n = dict(listing.facet_counts(c, from_sql=GATEWAY_FROM, base=base, filters={}, dims={"status": "x.st"},
                                      wanted=["status"], args=args)["status"])
    res.update(counts={k: n.get(k, 0) for k in ("online", "offline", "pending")}, stale_s=A.monitor.STALE_MIN_S,
               config_push=os.environ.get("CONFIG_PUSH", "0") == "1")   # 登记表单据此决定能否选「平台管理（db）」
    return res


class RetentionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: int = Field(ge=90, le=3650)
    confirm: str | None = None


@router.patch("/api/admin/projects/{station_id}/retention", tags=[T.PROJECTS])
def project_retention(station_id: int, body: RetentionBody, request: Request):
    """改项目所属客户（租户）的原始数据保留天数：只有平台管理员，≥ 90，body {"days", "confirm": 站码}。同客户的其他项目一起生效。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        P.require_platform_admin()
        with c.transaction():
            r = c.execute("SELECT s.code, s.tenant_id, t.raw_retention_days, s.agent_id FROM station s JOIN tenant t ON t.id = s.tenant_id "
                          "WHERE s.id = %s FOR UPDATE OF t", (station_id,)).fetchone()
            if r is None:
                raise HTTPException(404, f"project {station_id} not found")
            if body.confirm != r[0]:
                raise ApiError(400, "confirm: 请求体要带 confirm，值等于站码", code="confirm_required")
            if body.days != r[2]:
                c.execute("UPDATE tenant SET raw_retention_days = %s WHERE id = %s", (body.days, r[1]))
                audit(c, request, "tenant.retention", "tenant", None,
                      {"station_code": r[0], "tenant_id": r[1], "from_days": r[2], "to_days": body.days},
                      station_id=station_id, tenant_id=r[1], agent_id=r[3], principal=P)
        return _load_project(c, P, P.require_admin_scope("projects"), station_id)


def address_edit_enabled() -> bool:
    """改项目地址和名称（ADMIN_STATION_ADDRESS_EDIT，默认关；读法同 ENERGY_CONFIG）。关时接口 404，/api/admin/me 不带 station_address_edit。"""
    return os.environ.get("ADMIN_STATION_ADDRESS_EDIT", "0") == "1"


def _address_edit_on() -> None:
    """依赖项在请求体 / 路径校验之前跑：开关关时一律 404（不会因为请求体不对先回 422，Codex 审 #215）。"""
    if not address_edit_enabled():
        raise ApiError(404, "修改项目地址 / 名称未开启", "not_found")


def _station_edit_scope(P: authz.Principal, what: str) -> authz.AdminScope:
    """改地址、改名称共用：平台管理员、服务商管理员。"""
    sc = P.require_admin_scope("projects", write=True)
    if sc.kind not in ("platform", "agent"):
        raise ApiError(403, f"只有平台管理员和服务商管理员能改{what}", "forbidden")
    return sc


def _has_ctrl(s: str) -> bool:
    return any(unicodedata.category(ch) in ("Cc", "Zl", "Zp") for ch in s)   # 控制字符、换行、U+2028/2029


def _station_edit_visible(sc: authz.AdminScope, station_id: int) -> None:
    if sc.kind != "platform" and not sc.sees_station(station_id):   # 先判范围再锁行：不归自己的站不去锁（Opus 审 #215）
        raise ApiError(403, "not your project", "out_of_scope")


def _station_edit_lock(c, P: authz.Principal, sc: authz.AdminScope, station_id: int) -> dict:
    """事务内锁住站这一行并按当前行再判一次范围：等锁期间项目被换了服务商，原服务商不能再改（Codex 审 #215）。"""
    keys = ("code", "tenant_id", "agent_id", "address", "city_code", "name", "org_unit_id")
    r = c.execute(f"SELECT {', '.join(keys)} FROM station WHERE id = %s FOR UPDATE", (station_id,)).fetchone()
    if r is None:
        raise HTTPException(*P.gone(f"project {station_id} not found", "not your project"))
    st = dict(zip(keys, r))
    if not sc.sees_station(station_id) or (sc.kind != "platform" and st["agent_id"] not in sc.agent_ids):
        raise ApiError(403, "not your project", "out_of_scope")
    return st


class AddressBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"address": "江苏省无锡市惠山区堰新路 311 号", "city_code": "320200"}]})
    address: str = Field(max_length=400, description="项目详细地址（区 / 县 + 街道门牌），去掉首尾空白后 4–200 字，不能换行")
    city_code: str = Field(description="所在市的市级区划码，要在省市字典里（同登记表单）")


class AddressOut(BaseModel):
    model_config = ConfigDict(extra="allow", json_schema_extra={"examples": [{
        "id": 22, "code": "st-3f9a1c2e", "name": "惠山二号空压站", "tenant": {"id": "t-wx", "name": "无锡惠山精密机械有限公司"},
        "address": "江苏省无锡市惠山区堰新路 311 号", "city_code": "320200", "retention_days": 90}]})
    id: int = Field(description="项目（站）id")
    code: str = Field(description="站码")
    name: str = Field(description="项目名称")
    tenant: dict = Field(description="所属客户 {id, name}")
    address: str | None = Field(description="项目地址（改后的值）")
    city_code: str | None = Field(description="所在市区划码（改后的值）")
    retention_days: int = Field(description="其余字段同 GET /api/admin/projects/{id}（不带 application）")


@router.patch("/api/admin/projects/{station_id}/address", tags=[T.PROJECTS], summary="修改项目地址",
              responses={200: {"model": AddressOut, "description": "改后的项目详情（同 GET 项目详情，不带登记单）"},
                         401: {"description": "未登录或会话过期"},
                         403: {"description": "不是平台管理员或服务商管理员、只读账号，或项目不归本服务商（out_of_scope）"},
                         404: {"description": "功能未开启（ADMIN_STATION_ADDRESS_EDIT，not_found），或项目不存在（平台管理员）"},
                         400: {"description": "地址为空、少于 4 字、超过 200 字或含换行，或 city_code 不在省市字典里"}},
              openapi_extra={**perm.admin("projects", True), "x-rate-limit": "无单独限流（走全局会话鉴权）。"},
              dependencies=[Depends(_address_edit_on)])
def project_address(body: AddressBody, request: Request, station_id: int = Path(description="项目（站）id")):
    """改项目（站）的地址和所在市：只改 station.address / city_code，不动客户（租户）的地址（一个客户可以有多个站）。
    平台管理员改任意项目，服务商管理员只改本服务商名下的项目；不用输站码确认。校验同登记：地址去空白后必填、4–200 字，
    city_code 要在省市字典里。和现值完全相同 → 不写库、不记审计；否则记操作日志 station.address（改前 / 改后的地址和市）。
    开关 ADMIN_STATION_ADDRESS_EDIT 关（默认）时 404。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = _station_edit_scope(P, "项目地址")
        addr, city = body.address.strip(), body.city_code
        if len(addr) < 4:
            raise HTTPException(400, "address: 请填写项目地址（至少 4 个字）" if addr else "address required")
        if len(addr) > 200 or _has_ctrl(addr):
            raise HTTPException(400, "address: 地址最多 200 字，不能换行")
        if city not in CITIES:
            raise HTTPException(400, "city_code: 请选择项目所在市（市级区划码，要在省市字典里）")
        _station_edit_visible(sc, station_id)
        with c.transaction():
            st = _station_edit_lock(c, P, sc, station_id)
            if (st["address"], st["city_code"]) != (addr, city):
                c.execute("UPDATE station SET address = %s, city_code = %s WHERE id = %s", (addr, city, station_id))
                audit(c, request, "station.address", "station", station_id,
                      {"station_code": st["code"], "from_address": st["address"], "to_address": addr, "from_city_code": st["city_code"], "to_city_code": city},
                      station_id=station_id, tenant_id=st["tenant_id"], agent_id=st["agent_id"], principal=P)
        return _load_project(c, P, sc, station_id)


PROJECT_NAME_MAX = 100   # 同登记表单 ApplicationBody.project_name


class NameBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"name": "惠山二号空压站"}]})
    name: str = Field(max_length=400, description="项目名称，去掉首尾空白后 1–100 字，不能换行；可以和别的项目重名（同登记）")


class NameOut(AddressOut):
    name: str = Field(description="项目名称（改后的值）")
    address: str | None = Field(description="项目地址")
    city_code: str | None = Field(description="所在市区划码")


@router.patch("/api/admin/projects/{station_id}/name", tags=[T.PROJECTS], summary="修改项目名称",
              responses={200: {"model": NameOut, "description": "改后的项目详情（同 GET 项目详情，不带登记单）"},
                         401: {"description": "未登录或会话过期"},
                         403: {"description": "不是平台管理员或服务商管理员、只读账号，或项目不归本服务商（out_of_scope）"},
                         404: {"description": "功能未开启（ADMIN_STATION_ADDRESS_EDIT，not_found），或项目不存在（平台管理员）"},
                         400: {"description": "名称为空、超过 100 字或含换行"}},
              openapi_extra={**perm.admin("projects", True), "x-rate-limit": "无单独限流（走全局会话鉴权）。"},
              dependencies=[Depends(_address_edit_on)])
def project_name(body: NameBody, request: Request, station_id: int = Path(description="项目（站）id")):
    """改项目（站）的名称，只影响显示：站码不变，登记单上的名称保留原样。谁能改、开关都和改项目地址相同。
    校验同登记：去掉首尾空白后必填、最多 100 字；允许重名。登记通过时会按项目名建一个同名的组织节点（看板切换项目时的分组名），
    它还叫旧名、而且下面只有这一个项目时一起改。和现值相同 → 不写库、不记审计；否则记操作日志 station.rename（旧名、新名）。
    开关 ADMIN_STATION_ADDRESS_EDIT 关（默认）时 404。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = _station_edit_scope(P, "项目名称")
        name = body.name.strip()
        if not name:
            raise HTTPException(400, "name: 请填写项目名称")
        if len(name) > PROJECT_NAME_MAX or _has_ctrl(name):
            raise HTTPException(400, f"name: 项目名称最多 {PROJECT_NAME_MAX} 字，不能换行")
        _station_edit_visible(sc, station_id)
        with c.transaction():
            st = _station_edit_lock(c, P, sc, station_id)
            changed = st["name"] != name
            if changed:
                c.execute("UPDATE station SET name = %s WHERE id = %s", (name, station_id))
                c.execute("UPDATE org_unit o SET name = %s WHERE o.id = %s AND o.name = %s "
                          "AND NOT EXISTS (SELECT 1 FROM station s WHERE s.org_unit_id = o.id AND s.id <> %s) "
                          "AND NOT EXISTS (SELECT 1 FROM org_unit k WHERE k.parent_id = o.id)",
                          (name, st["org_unit_id"], st["name"], station_id))
                audit(c, request, "station.rename", "station", station_id,
                      {"station_code": st["code"], "from_name": st["name"], "to_name": name},
                      station_id=station_id, tenant_id=st["tenant_id"], agent_id=st["agent_id"], principal=P)
        out = _load_project(c, P, sc, station_id)
    if changed:   # 看板总览、孪生图的短缓存里带着项目名
        A.drop_cached(f"slow:{station_id}", f"scene-meta:{station_id}", f"twin-layout:{station_id}")
    return out


# =====================================================================
# 运营概览（管理平台首页；能力表 overview：平台管理员全平台、服务商管理员本服务商名下项目；客户侧无）
# =====================================================================
def _F(desc: str, **kw):
    return Field(description=desc, **kw)


class OvSummary(BaseModel):
    applications_pending: int = _F("待审登记数（平台 = 全部在审；服务商 = 本服务商提交的在审登记）")
    gateways_offline: int = _F("离线网关数，口径同 GET /api/admin/gateways?status=offline")
    licenses_expiring_30d: int = _F("年费 30 天内到期的项目数（许可状态 expiring）")
    alarms_critical_active: int = _F("严重级别且未恢复（ended_at 为空）的告警数")


class OvAlarmDay(BaseModel):
    date: str = _F("日期（北京时间，YYYY-MM-DD）")
    critical: int = _F("当天开始的严重告警数")
    warning: int = _F("当天开始的警告数")
    info: int = _F("当天开始的提示数")


class OvStationCount(BaseModel):
    station_id: int = _F("项目（站）id")
    code: str = _F("站码")
    name: str = _F("项目名称")
    count: int = _F("30 天内告警条数")


class OvAlarms(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    from_: str = Field(alias="from", description="统计起始日（含，北京时间）")
    to: str = _F("统计截止日（含，今天）")
    days: list[OvAlarmDay] = _F("逐日按级别计数，30 天，没有告警的日子补 0")
    top: list[OvStationCount] = _F("30 天内告警最多的项目，最多 5 个，按条数降序")


class OvGatewayDay(BaseModel):
    date: str = _F("日期（北京时间，YYYY-MM-DD）")
    online_rate: float | None = _F("在线率 0–1：北京时间整点小时 × 当时已建档的网关，有 ingest_batch 上报的格数 / 总格数（一小时内有一条即算在线）；没有网关为 null")


class OvGateways(BaseModel):
    days: list[OvGatewayDay] = _F("最近 7 天逐日在线率（不含接入中的网关）")
    offline: int = _F("当前离线网关数")
    total: int = _F("范围内网关总数（含接入中）")


class OvLicenseItem(BaseModel):
    station_id: int = _F("项目（站）id")
    code: str = _F("站码")
    name: str = _F("项目名称")
    expires_at: str = _F("到期日（YYYY-MM-DD）")
    days_left: int = _F("剩余天数（0 = 今天到期）")


class OvLicenses(BaseModel):
    expiring: int = _F("30 天内到期（expiring）的项目数")
    grace: int = _F("宽限期（过期 1–15 天，grace）的项目数")
    suspended: int = _F("已停用（suspended）的项目数")
    soonest: list[OvLicenseItem] = _F("尚未过期、最快到期的项目，最多 5 个，按剩余天数升序")


class OvStatusCount(BaseModel):
    status: str = _F("项目状态：pending（接入中）| online（运行）| offline（离线），同 GET /api/admin/projects?status=")
    count: int = _F("项目数")


class OvProjects(BaseModel):
    by_status: list[OvStatusCount] = _F("按状态计数，固定三行（pending / online / offline），没有为 0")


_OV_EXAMPLE = {
    "generated_at": "2026-11-15T10:00:00+08:00",
    "summary": {"applications_pending": 2, "gateways_offline": 1, "licenses_expiring_30d": 3, "alarms_critical_active": 1},
    "alarms": {"from": "2026-10-17", "to": "2026-11-15",
               "days": [{"date": "2026-11-15", "critical": 1, "warning": 4, "info": 2}],
               "top": [{"station_id": 1, "code": "st-demo-1", "name": "演示空压站", "count": 12}]},
    "gateways": {"days": [{"date": "2026-11-15", "online_rate": 0.9831}], "offline": 1, "total": 6},
    "licenses": {"expiring": 3, "grace": 1, "suspended": 0,
                 "soonest": [{"station_id": 1, "code": "st-demo-1", "name": "演示空压站", "expires_at": "2026-11-30", "days_left": 15}]},
    "projects": {"by_status": [{"status": "pending", "count": 1}, {"status": "online", "count": 4}, {"status": "offline", "count": 1}]},
}


class OverviewOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_OV_EXAMPLE]})
    generated_at: str = _F("生成时间（ISO 8601，北京时间）")
    summary: OvSummary = _F("顶部一行待办汇总")
    alarms: OvAlarms = _F("告警 30 天趋势与 Top 5 项目")
    gateways: OvGateways = _F("网关 7 天在线率与当前离线数")
    licenses: OvLicenses = _F("年费许可：三类计数 + 最快到期 5 个")
    projects: OvProjects = _F("项目状态分布")


_OV_ERRORS = {401: {"description": "未登录或会话过期"},
              403: {"description": "当前账号没有「运营概览」能力（客户侧四个角色）"}}


@router.get("/api/admin/overview", tags=[T.ADMIN_OVERVIEW], response_model=OverviewOut, response_model_by_alias=True,
            summary="运营概览", responses=_OV_ERRORS,
            openapi_extra={**perm.admin("overview"), "x-rate-limit": "无单独限流（走全局会话鉴权）。"})
def admin_overview(request: Request):
    """管理平台首页数据，一次返回五块：顶部待办汇总；告警 30 天逐日按级别计数（直接聚合 alarm 表，按北京时间切天）
    与告警最多的 5 个项目；网关最近 7 天在线率（由 ingest_batch 按「网关 × 小时」重建）与当前离线数；
    年费许可三类计数与最快到期 5 个；项目状态分布。平台管理员看全平台，服务商管理员只看本服务商名下项目。
    口径与各列表页的筛选一致：项目状态同 `/api/admin/projects?status=`，许可状态同 `?license_state=`，离线同 `/api/admin/gateways?status=offline`。"""
    from . import overview as ov
    now = datetime.now(ov.TZ)
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = P.require_admin_scope("overview")
        sids = None if sc.station_ids is None else list(sc.station_ids)
        st_cond, st_args = (["s.id = ANY(%s)"], [sids]) if sids is not None else ([], [])
        al_where = "" if sids is None else " AND a.station_id = ANY(%(sids)s)"

        days30 = ov.day_range(now.date(), ov.ALARM_DAYS)
        q = {"d0": days30[0], "sids": sids}
        t0 = "(%(d0)s::date)::timestamp AT TIME ZONE 'Asia/Shanghai'"
        daily = c.execute(f"SELECT (a.started_at AT TIME ZONE 'Asia/Shanghai')::date, a.severity, count(*) FROM alarm a "
                          f"WHERE a.started_at >= {t0}{al_where} GROUP BY 1, 2", q).fetchall()
        top = c.execute(f"SELECT s.id, s.code, s.name, count(*) FROM alarm a JOIN station s ON s.id = a.station_id "
                        f"WHERE a.started_at >= {t0}{al_where} GROUP BY s.id, s.code, s.name "
                        f"ORDER BY count(*) DESC, s.id LIMIT {ov.TOP_N}", q).fetchall()
        crit = c.execute(f"SELECT count(*) FROM alarm a WHERE a.severity = 'critical' AND a.ended_at IS NULL{al_where}",
                         q).fetchone()[0]

        if sc.kind == "platform":
            pend = c.execute("SELECT count(*) FROM project_application WHERE status = 'pending'").fetchone()[0]
        else:
            pend = c.execute("SELECT count(*) FROM project_application WHERE status = 'pending' AND agent_id = ANY(%s)",
                             (list(sc.agent_ids),)).fetchone()[0]

        gws = _gateway_rows(c, list(st_cond), list(st_args))
        live = [g["id"] for g in gws if g["status"] != "pending"]
        days7 = ov.day_range(now.date(), ov.GATEWAY_DAYS)
        # 在线率：北京时间整点小时 × 网关（该小时结束前已建档）逐格 EXISTS 探 ingest_batch_gateway_recv_idx；
        # 分母只数当时已存在的网关，新接入网关不会拉低它上线前的日子。一小时内有一条上报 = 该小时在线。
        hours = {d: (seen, exp) for d, seen, exp in c.execute(
            "SELECT h::date, count(*) FILTER (WHERE EXISTS (SELECT 1 FROM ingest_batch b WHERE b.gateway_id = g.id "
            "AND b.ts_recv >= (h AT TIME ZONE 'Asia/Shanghai') AND b.ts_recv < ((h + interval '1 hour') AT TIME ZONE 'Asia/Shanghai'))), "
            "count(*) FROM generate_series((%(d0)s::date)::timestamp, date_trunc('hour', now() AT TIME ZONE 'Asia/Shanghai'), "
            "interval '1 hour') h JOIN gateway g ON g.id = ANY(%(g)s) "
            "AND g.created_at < ((h + interval '1 hour') AT TIME ZONE 'Asia/Shanghai') GROUP BY 1",
            {"g": live, "d0": days7[0]}).fetchall()} if live else {}

        rows = c.execute(PROJECT_SQL + ("WHERE " + " AND ".join(st_cond) if st_cond else ""), st_args).fetchall()
    projects = [(r, _project_json(r, sc)) for r in rows]
    lic_count = {k: sum(1 for _, p in projects if p["license"]["state"] == k) for k in ("expiring", "grace", "suspended")}
    upcoming = sorted(((p["license"]["days_left"], r[0], r[1], r[2], p["license"]["ends_on"]) for r, p in projects
                       if r[19] != "internal" and r[21] is not None   # 内部许可恒为 active、不进「最近到期」
                       and p["license"]["days_left"] is not None and p["license"]["days_left"] >= 0), key=lambda x: (x[0], x[1]))
    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "summary": {"applications_pending": pend, "gateways_offline": sum(1 for g in gws if g["status"] == "offline"),
                    "licenses_expiring_30d": lic_count["expiring"], "alarms_critical_active": crit},
        "alarms": {"from": days30[0].isoformat(), "to": days30[-1].isoformat(), "days": ov.zero_fill_alarms(days30, daily),
                   "top": [{"station_id": r[0], "code": r[1], "name": r[2], "count": r[3]} for r in top]},
        "gateways": {"days": ov.online_rates(days7, hours),
                     "offline": sum(1 for g in gws if g["status"] == "offline"), "total": len(gws)},
        "licenses": {**lic_count, "soonest": [{"station_id": sid, "code": code, "name": name, "expires_at": end, "days_left": dl}
                                              for dl, sid, code, name, end in upcoming[:ov.TOP_N]]},
        "projects": {"by_status": [{"status": k, "count": sum(1 for _, p in projects if p["status"] == k)}
                                   for k in ("pending", "online", "offline")]},
    }
