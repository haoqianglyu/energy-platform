"""管理平台接口（第 5 段：代理商 + 操作审计）。名词：agent = 代理商（agent 表 / agent_admin），不是 AI 巡检。

GET    /api/admin/me                           当前用户在管理平台的能力：caps[功能] = {access: rw | ro | none, scope}（前端菜单只认它）
GET    /api/admin/agents                       代理商列表（档案字段 + 项目数 + 账号数）；平台管理员看全部，代理商管理员只看自己
GET    /api/admin/agents/{id}                  代理商详情 + 名下项目（站）+ 代理商管理员账号
POST   /api/admin/agents                       新建（平台管理员）
PATCH  /api/admin/agents/{id}                  改档案（不能改编码）
POST   /api/admin/agents/{id}/disable|enable   停用 / 启用，body {"confirm": 代理商编码}（G15）；直营不能停用
PUT    /api/admin/agents/{id}/stations/{sid}   把站挂到该代理商
DELETE /api/admin/agents/{id}/stations/{sid}   把站移回直营（ag-direct）
POST   /api/admin/agents/{id}/users            给代理商建管理员账号（agent_admin）
GET    /api/admin/audit                        操作日志（计划 §1.3 细则 3）：平台管理员全部；代理商管理员本代理商范围；
                                               客户侧四个角色只看本项目 / 本租户站上的「客户可见类」动作，去掉 ip / 代理商字段；
                                               ?mine=1 = 本人的登录 / 退出 / 改密 / 告警确认记录（我的账号，所有角色）
GET    /api/admin/users[?station_id=]          账号列表（第 8 段）：按能力表「用户与权限」分范围；授权带 editable，账号带 manageable
POST   /api/admin/users                        建账号并授一个项目角色；登录名已在同租户 → 只追加授权（200）；别的租户 → 409
POST   /api/admin/users/{id}/grants            给已有账号追加项目授权
PATCH  /api/admin/grants/{id}                  改授权到期日
POST   /api/admin/grants/{id}/revoke           撤销（expires_at = now），body {"confirm": 登录名}
POST   /api/admin/users/{id}/disable|enable|reset-password   body {"confirm": 登录名[, "password"]}；清掉该账号全部会话
GET    /api/stations/{站码或 id}/access          谁能看这个站的数据（平台合并一行「刻度云平台运维」）

权限一律走 authz 的能力表（ADMIN_CAPS / require_admin_scope）；只有平台能写的操作用 require_platform_admin；每个写操作记一条审计（newco/audit.py）。停用代理商：清掉其管理员的会话，authz 也不再认停用代理商的授权；
名下项目不动（站的 agent_id 不变，数据照常采集）。
"""
from __future__ import annotations

import re
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from psycopg import errors as pg_errors
from pydantic import BaseModel, ConfigDict, Field

from . import api as A
from . import auth, authz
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
    """备注只给平台管理员看（档案和审计 detail 里的 note / before.note / after.note 都去掉）。"""
    if isinstance(d, dict):
        d.pop("note", None)
        for k in ("before", "after", "changes"):
            _hide_note(d.get(k))
    return d


def _can_see_agent(P: authz.Principal, agent_id: int) -> None:
    """能力表「代理商」一格（客户侧 403）；平台管理员：不存在 404；代理商管理员：只能看自己的，其他一律 403。"""
    sc = P.require_admin_scope("agents")
    if sc.kind != "platform" and agent_id not in sc.agent_ids:
        raise HTTPException(403, "not your agent")


@router.get("/api/admin/me")
def admin_me(request: Request):
    with A.pool.connection() as c:
        return authz.principal(c, request).admin_me()


@router.get("/api/admin/agents")
def agents_list(request: Request):
    with A.pool.connection() as c:
        sc = authz.principal(c, request).require_admin_scope("agents")
        where, args = ("", ()) if sc.kind == "platform" else ("WHERE a.id = ANY(%s) ", (list(sc.agent_ids),))
        rows = c.execute(AGENT_SQL + where + "ORDER BY a.is_direct DESC, a.id", args).fetchall()
    return {"agents": [_agent_json(r) if sc.kind == "platform" else _hide_note(_agent_json(r)) for r in rows]}


@router.get("/api/admin/agents/{agent_id}")
def agent_detail(agent_id: int, request: Request):
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        _can_see_agent(P, agent_id)
        out = _get_agent(c, agent_id)
        if not P.is_platform_admin:
            _hide_note(out)
        sts = c.execute("SELECT s.id, s.code, s.name, t.id, t.name, o.name, s.created_at FROM station s "
                        "JOIN tenant t ON t.id = s.tenant_id JOIN org_unit o ON o.id = s.org_unit_id "
                        "WHERE s.agent_id = %s", (agent_id,)).fetchall()
        users = c.execute("SELECT u.id, u.login, u.display_name, u.status, u.last_login_at FROM user_scopes us "
                          "JOIN users u ON u.id = us.user_id WHERE us.role = 'agent_admin' AND us.agent_id = %s "
                          "AND (us.expires_at IS NULL OR us.expires_at > now()) ORDER BY u.id", (agent_id,)).fetchall()
    sts.sort(key=lambda r: A.station_sort_key(r[1], r[0]))
    out["stations"] = [{"id": r[0], "code": r[1], "name": r[2], "tenant_id": r[3], "tenant": r[4], "org_unit": r[5],
                        "created_at": _iso(r[6])} for r in sts]
    out["users"] = [{"id": u[0], "login": u[1], "display_name": u[2], "status": u[3], "last_login_at": _iso(u[4])}
                    for u in users]
    return out


@router.post("/api/admin/agents", status_code=201)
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
            raise HTTPException(409, f"agent {what} already exists") from None
        return _get_agent(c, aid)


@router.patch("/api/admin/agents/{agent_id}")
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
                          {"before": {k: old[k] for k in v}, "after": v}, agent_id=agent_id)
            except pg_errors.UniqueViolation:
                raise HTTPException(409, "agent credit_code already exists") from None
        return _get_agent(c, agent_id)


def _set_status(agent_id: int, body: ConfirmBody, request: Request, status: str) -> dict:
    with A.pool.connection() as c:
        authz.principal(c, request).require_platform_admin()
        a = _get_agent(c, agent_id)
        if body.confirm != a["code"]:
            raise HTTPException(400, "confirm: 请求体要带 confirm，值等于代理商编码")
        if a["is_direct"] and status == "disabled":
            raise HTTPException(400, "直营不能停用")
        with c.transaction():
            c.execute("UPDATE agent SET status = %s, updated_at = now() WHERE id = %s", (status, agent_id))
            killed = 0
            if status == "disabled":   # 该代理商管理员的会话全部清掉（他们只靠这条授权进管理平台）
                killed = c.execute("DELETE FROM auth_session WHERE user_id IN (SELECT user_id FROM user_scopes "
                                   "WHERE role = 'agent_admin' AND agent_id = %s)", (agent_id,)).rowcount
            audit(c, request, f"agent.{'disable' if status == 'disabled' else 'enable'}", "agent", agent_id,
                  {"code": a["code"], "before": a["status"], "after": status, "sessions_revoked": killed}, agent_id=agent_id)
        return _get_agent(c, agent_id)


@router.post("/api/admin/agents/{agent_id}/disable")
def agent_disable(agent_id: int, body: ConfirmBody, request: Request):
    return _set_status(agent_id, body, request, "disabled")


@router.post("/api/admin/agents/{agent_id}/enable")
def agent_enable(agent_id: int, body: ConfirmBody, request: Request):
    return _set_status(agent_id, body, request, "active")


@router.put("/api/admin/agents/{agent_id}/stations/{station_id}")
def agent_attach(agent_id: int, station_id: int, request: Request):
    """把站挂到该代理商（原来挂在别的代理商下则改挂）。"""
    with A.pool.connection() as c:
        authz.principal(c, request).require_platform_admin()
        _get_agent(c, agent_id)
        with c.transaction():
            r = c.execute("SELECT s.agent_id FROM station s WHERE s.id = %s FOR UPDATE", (station_id,)).fetchone()
            if r is None:
                raise HTTPException(404, f"station {station_id} not found")
            c.execute("UPDATE station SET agent_id = %s WHERE id = %s", (agent_id, station_id))
            audit(c, request, "agent.attach_station", "station", station_id,
                  {"from_agent_id": r[0], "to_agent_id": agent_id}, station_id=station_id, agent_id=agent_id)
    return {"station_id": station_id, "agent_id": agent_id}


@router.delete("/api/admin/agents/{agent_id}/stations/{station_id}")
def agent_detach(agent_id: int, station_id: int, request: Request):
    """把站移出该代理商 = 移回直营。站不在该代理商下 → 404；本来就在直营 → 400。"""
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
            audit(c, request, "agent.detach_station", "station", station_id,
                  {"from_agent_id": agent_id, "to_agent_id": r[0]}, station_id=station_id, agent_id=agent_id)
    return {"station_id": station_id, "agent_id": r[0]}


@router.post("/api/admin/agents/{agent_id}/users", status_code=201)
def agent_user_create(agent_id: int, body: AgentUserBody, request: Request):
    """给代理商建管理员账号（agent_admin，只授权该代理商）。平台侧账号：tenant_id 为空。"""
    login, display = body.login.strip(), body.display_name.strip()
    if not LOGIN_RE.match(login):
        raise HTTPException(400, "login: 字母、数字、_ . -，3–40 位")
    if not display:
        raise HTTPException(400, "display_name required")
    with A.pool.connection() as c:   # 先鉴权再算哈希（argon2 较慢，不给非管理员白白消耗）
        P = authz.principal(c, request)
        P.require_platform_admin()
        _get_agent(c, agent_id)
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
            raise HTTPException(409, f"login {login} already exists") from None
    return {"id": uid, "login": login, "display_name": display, "role": "agent_admin", "agent_id": agent_id}


# ---------- 操作日志 ----------
# 客户可见类动作（§1.3 细则 3）：账号 / 授权（第 8 段起用 user.* / grant.* 命名）、告警确认、许可（第 13 段 license.*）。
# 报备审核（project.*）、换代理商 / 代理商档案（agent.*）不在里面。新增动作要客户可见就加前缀，默认不可见。
CUSTOMER_AUDIT_PREFIXES = ("user.", "grant.", "alarm.ack", "license.")
MINE_AUDIT_PREFIXES = ("auth.", "alarm.ack")        # 我的账号：本人的登录 / 退出 / 改密（auth.*）和告警确认
CUSTOMER_HIDDEN_FIELDS = ("ip", "actor_agent_id", "agent_id")
PLATFORM_ACTOR_LABEL = "刻度云平台运维"


def _like(prefixes) -> list[str]:
    return [p + "%" for p in prefixes]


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
        # 有对象的记录按对象所属代理商放行；操作人所属代理商只用于没有对象归属的记录（登录 / 退出等），
        # 否则同时管 A、B 的账号在 B 上的操作会被只管 A 的人看到（Codex 关口 B 第 1 条）
        parts.append("(l.agent_id = ANY(%(mine)s) OR "
                     "l.station_id IN (SELECT id FROM station WHERE agent_id = ANY(%(mine)s)) OR "
                     "(l.agent_id IS NULL AND l.station_id IS NULL AND l.actor_agent_id = ANY(%(mine)s)))")
    cust = sorted(sid for sid, rs in P.stations.items() if rs & sc.roles & authz.CUSTOMER_ROLES)
    if sc.roles & authz.CUSTOMER_ROLES:
        args.update(cust_sids=cust, cust_like=_like(CUSTOMER_AUDIT_PREFIXES))
        parts.append("(l.station_id = ANY(%(cust_sids)s) AND l.action LIKE ANY(%(cust_like)s))")
    return ["(" + " OR ".join(parts) + ")"], args, not sc.agent_ids


def customer_view(it: dict) -> dict:
    """客户侧看到的行：去掉 ip / 代理商字段；操作人是平台管理员时只显示「刻度云平台运维」。"""
    for k in CUSTOMER_HIDDEN_FIELDS:
        it.pop(k, None)
    if it.get("actor_role") == "platform_admin":
        it["actor_login"], it["actor_id"] = PLATFORM_ACTOR_LABEL, None
    return it


@router.get("/api/admin/audit")
def audit_list(request: Request,
               agent_id: int | None = Query(None, description="关联代理商（对象所属或操作人所属）"),
               target_type: str | None = Query(None, max_length=40),
               target_id: str | None = Query(None, max_length=80),
               action: str | None = Query(None, max_length=60),
               mine: bool = Query(False, description="只看本人的记录（我的账号）"),
               since: datetime | None = Query(None), until: datetime | None = Query(None),
               page: int = Query(1, ge=1, le=10_000), page_size: int = Query(50, ge=1, le=200)):
    """范围见 audit_scope；筛选条件叠加在范围之上（AND），不会放宽范围。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        conds, args, strip = audit_scope(P, mine)
        if agent_id is not None:
            if strip:
                raise HTTPException(400, "agent_id filter not available")
            args["ag"] = agent_id
            conds.append("(l.agent_id = %(ag)s OR l.actor_agent_id = %(ag)s)")
        for k, v in (("target_type", target_type), ("target_id", target_id), ("action", action)):
            if v:
                args[k] = v
                conds.append(f"l.{k} = %({k})s")
        if since:
            args["since"] = since
            conds.append("l.at >= %(since)s")
        if until:
            args["until"] = until
            conds.append("l.at < %(until)s")
        where = ("WHERE " + " AND ".join(conds)) if conds else ""
        total = c.execute(f"SELECT count(*) FROM audit_log l {where}", args).fetchone()[0]
        rows = c.execute(f"SELECT l.id, l.at, l.actor_id, l.actor_login, l.actor_role, l.actor_agent_id, l.action, "
                         f"l.target_type, l.target_id, l.agent_id, l.station_id, l.tenant_id, l.detail, l.ip, l.result "
                         f"FROM audit_log l {where} ORDER BY l.at DESC, l.id DESC LIMIT %(lim)s OFFSET %(off)s",
                         {**args, "lim": page_size, "off": (page - 1) * page_size}).fetchall()
    keys = ("id", "at", "actor_id", "actor_login", "actor_role", "actor_agent_id", "action", "target_type", "target_id",
            "agent_id", "station_id", "tenant_id", "detail", "ip", "result")
    items = [dict(zip(keys, r)) for r in rows]
    for it in items:
        it["at"] = _iso(it["at"])
        if not P.is_platform_admin:
            _hide_note(it["detail"])
        if strip:
            customer_view(it)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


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
        raise HTTPException(P.missing_status(), "station not found")
    if not P.can_grant(role, station_id):
        raise HTTPException(403, f"cannot grant {role} here")


def _active_grants(c, uid: int) -> list[tuple[str, int | None]]:
    return [(r[0], r[1]) for r in c.execute(
        "SELECT role, station_id FROM user_scopes WHERE user_id = %s AND (expires_at IS NULL OR expires_at > now())",
        (uid,)).fetchall()]


def _grant(c, request, P, uid: int, st, role: str, expires_at) -> dict:
    """授一条项目角色（同一行已存在：仍有效 → 409；已撤销 / 过期 → 同一行改回，G6）。每项目有效授权上限 50。"""
    r = c.execute("SELECT id, expires_at IS NULL OR expires_at > now() FROM user_scopes WHERE user_id = %s AND role = %s "
                  "AND station_id = %s FOR UPDATE", (uid, role, st[0])).fetchone()
    if r and r[1]:
        raise HTTPException(409, "already granted")
    n = c.execute("SELECT count(*) FROM user_scopes WHERE station_id = %s AND role = ANY(%s) "
                  "AND (expires_at IS NULL OR expires_at > now())", (st[0], list(authz.PROJECT_ROLES))).fetchone()[0]
    if n >= authz.MAX_GRANTS_PER_STATION:
        raise HTTPException(409, f"每个项目最多 {authz.MAX_GRANTS_PER_STATION} 条有效授权")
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


@router.get("/api/admin/users")
def users_list(request: Request, station_id: int | None = Query(None)):
    """账号列表：平台全部；其他人 = 授权挂在自己范围内的站上的账号（另带本租户的租户管理员、本代理商的代理商管理员，只读）。
    每条授权带 editable（能否改到期 / 撤销），每个账号带 manageable（能否停用 / 重置密码）。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        sc = P.require_admin_scope("users")
        if station_id is not None and not sc.sees_station(station_id):
            raise HTTPException(403, "station not in your scope")
        conds, args = ["(us.expires_at IS NULL OR us.expires_at > now())"], {}
        if sc.station_ids is not None:
            args.update(sids=list(sc.station_ids), ags=list(sc.agent_ids))
            conds.append("(us.station_id = ANY(%(sids)s) OR us.agent_id = ANY(%(ags)s) OR (us.role = 'tenant_admin' AND "
                         "us.tenant_id IN (SELECT tenant_id FROM station WHERE id = ANY(%(sids)s))))")
        if station_id is not None:
            args["sid"] = station_id
            conds.append("us.station_id = %(sid)s")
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
    return {"users": list(users.values()), "max_grants_per_station": authz.MAX_GRANTS_PER_STATION,
            "role_names": names}   # 三个项目角色的显示名（前端角色选项和筛选只认它，不另写映射）


@router.post("/api/admin/users", status_code=201)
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
        old = c.execute("SELECT id, tenant_id FROM users WHERE login = %s", (login,)).fetchone()
    pw_hash = None if old else auth.hash_password(body.password)
    with A.pool.connection() as c:
        try:
            with c.transaction():
                if old:
                    if old[1] != st[3]:
                        raise HTTPException(409, f"login {login} already exists")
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
            raise HTTPException(409, f"login {login} already exists") from None
    out = {"id": uid, "login": login, "created": created, "grant": g}
    return out if created else JSONResponse(out, status_code=200)


@router.post("/api/admin/users/{user_id}/grants", status_code=201)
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
            raise HTTPException(409, "account belongs to another tenant")
        with c.transaction():
            return _grant(c, request, P, user_id, st, body.role, expires_at)


def _load_grant(c, P: authz.Principal, grant_id: int):
    g = c.execute("SELECT us.id, us.user_id, us.role, us.station_id, us.expires_at, u.login, st.name FROM user_scopes us "
                  "JOIN users u ON u.id = us.user_id LEFT JOIN station st ON st.id = us.station_id WHERE us.id = %s "
                  "FOR UPDATE OF us", (grant_id,)).fetchone()
    if g is None:
        raise HTTPException(P.missing_status(), "grant not found")
    ok = (P.is_platform_admin and not P.readonly and g[2] != "platform_admin") if g[2] == "agent_admin" or g[3] is None \
        else P.can_grant(g[2], g[3])
    if not ok or g[1] == P.user["id"]:
        raise HTTPException(403, "cannot change this grant")
    return g


@router.patch("/api/admin/grants/{grant_id}")
def grant_update(grant_id: int, body: GrantPatch, request: Request):
    """改到期日（null = 长期）。已撤销的授权要重新授权走 POST grants。"""
    expires_at = _future(body.expires_at)
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        P.require_admin_scope("users", write=True)
        with c.transaction():
            g = _load_grant(c, P, grant_id)
            c.execute("UPDATE user_scopes SET expires_at = %s, granted_by = %s WHERE id = %s", (expires_at, P.user["id"], grant_id))
            audit(c, request, "grant.update", "grant", grant_id, {"user_id": g[1], "login": g[5], "role": g[2],
                  "station_name": g[6], "before": _iso(g[4]), "after": _iso(expires_at)}, station_id=g[3], principal=P)
    return {"id": grant_id, "expires_at": _iso(expires_at)}


@router.post("/api/admin/grants/{grant_id}/revoke")
def grant_revoke(grant_id: int, body: ConfirmBody, request: Request):
    """撤销 = expires_at 设为现在（不删行，G6），立即生效。body confirm = 该账号登录名（G15）。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        P.require_admin_scope("users", write=True)
        with c.transaction():
            g = _load_grant(c, P, grant_id)
            if body.confirm != g[5]:
                raise HTTPException(400, "confirm: 请求体要带 confirm，值等于该账号登录名")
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
                raise HTTPException(P.missing_status(), "user not found")
            grants = _active_grants(c, user_id)
            if not P.can_manage_user(user_id, grants):
                raise HTTPException(403, "cannot manage this account")
            if confirm != u[1]:
                raise HTTPException(400, "confirm: 请求体要带 confirm，值等于该账号登录名")
            detail = apply(c, u)
            killed = c.execute("DELETE FROM auth_session WHERE user_id = %s", (user_id,)).rowcount if action != "user.enable" else 0
            for sid in sorted({s for _, s in grants if s is not None}) or [None]:   # 每个项目一行，各自的管理员都能查到
                audit(c, request, action, "user", user_id, {"login": u[1], **detail, "sessions_revoked": killed},
                      station_id=sid, principal=P)
    return {"id": user_id, "login": u[1], **detail}


@router.post("/api/admin/users/{user_id}/disable")
def user_disable(user_id: int, body: ConfirmBody, request: Request):
    def go(c, u):
        c.execute("UPDATE users SET status = 'disabled' WHERE id = %s", (u[0],))
        return {"before": u[2], "after": "disabled"}
    return _manage_user(user_id, request, body.confirm, "user.disable", go)


@router.post("/api/admin/users/{user_id}/enable")
def user_enable(user_id: int, body: ConfirmBody, request: Request):
    def go(c, u):
        c.execute("UPDATE users SET status = 'active' WHERE id = %s", (u[0],))
        return {"before": u[2], "after": "active"}
    return _manage_user(user_id, request, body.confirm, "user.enable", go)


@router.post("/api/admin/users/{user_id}/reset-password")
def user_reset_password(user_id: int, body: ResetBody, request: Request):
    pw_hash = auth.hash_password(body.password)

    def go(c, u):
        c.execute("UPDATE users SET password_hash = %s WHERE id = %s", (pw_hash, u[0]))
        return {}
    return _manage_user(user_id, request, body.confirm, "user.reset_password", go)


ACCESS_ROLES = frozenset({"platform_admin", "agent_admin", "tenant_admin", "site_manager"})


@router.get("/api/stations/{station}/access")
def station_access(station: str, request: Request):
    """谁能看我的数据：该站当前有效的全部授权（含租户 / 组织节点 / 代理商级），平台管理员合并成一行「刻度云平台运维」，
    代理商管理员只列名字。站的管理员、租户管理员、代理商管理员、平台管理员可调。station = 站码或 id。"""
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
                   EXISTS (SELECT 1 FROM user_scopes p WHERE p.user_id = us.granted_by AND p.role = 'platform_admin')
            FROM user_scopes us JOIN users u ON u.id = us.user_id AND u.status = 'active' JOIN roles r ON r.code = us.role
            LEFT JOIN agent ag ON ag.id = us.agent_id LEFT JOIN users gb ON gb.id = us.granted_by, s
            WHERE (us.expires_at IS NULL OR us.expires_at > now()) AND (ag.id IS NULL OR ag.status <> 'disabled')
              AND (us.role = 'platform_admin' OR us.station_id = s.id OR us.agent_id = s.agent_id
                   OR us.org_unit_id IN (SELECT id FROM anc)
                   OR (us.tenant_id = s.tenant_id AND us.station_id IS NULL AND us.org_unit_id IS NULL AND us.agent_id IS NULL))
            ORDER BY array_position(%(order)s, us.role), u.id""", {"sid": sid, "order": list(authz.ROLE_ORDER)}).fetchall()
    out, platform = [], False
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
                "granted_by": PLATFORM_LABEL if g[12] and not P.is_platform_admin else g[11]}
        if g[4] == "agent_admin":   # 代理商管理员只列名字
            item = {"role": g[4], "role_name": g[5], "display_name": g[3], "agent": g[9], "scope": scope,
                    "expires_at": _iso(g[10]), "granted_by": None}
        out.append(item)
    return {"station_id": sid, "access": out}
