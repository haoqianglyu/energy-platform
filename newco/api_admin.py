"""管理平台接口（第 5 段：代理商 + 操作审计）。名词：agent = 代理商（agent 表 / agent_admin），不是 AI 巡检。

GET    /api/admin/agents                       代理商列表（档案字段 + 项目数 + 账号数）；平台管理员看全部，代理商管理员只看自己
GET    /api/admin/agents/{id}                  代理商详情 + 名下项目（站）+ 代理商管理员账号
POST   /api/admin/agents                       新建（平台管理员）
PATCH  /api/admin/agents/{id}                  改档案（不能改编码）
POST   /api/admin/agents/{id}/disable|enable   停用 / 启用，body {"confirm": 代理商编码}（G15）；直营不能停用
PUT    /api/admin/agents/{id}/stations/{sid}   把站挂到该代理商
DELETE /api/admin/agents/{id}/stations/{sid}   把站移回直营（ag-direct）
POST   /api/admin/agents/{id}/users            给代理商建管理员账号（agent_admin）
GET    /api/admin/audit                        操作日志：平台管理员看全部；代理商管理员只看自己代理商范围内的

权限一律走 authz；每个写操作记一条审计（newco/audit.py）。停用代理商：清掉其管理员的会话，authz 也不再认停用代理商的授权；
名下项目不动（站的 agent_id 不变，数据照常采集）。
"""
from __future__ import annotations

import re
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, Request
from psycopg import errors as pg_errors
from pydantic import BaseModel, ConfigDict, Field

from . import api as A
from . import auth, authz
from .audit import audit

router = APIRouter()

AGENT_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
LOGIN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,39}$")
CITY_RE = re.compile(r"^\d{4}00$")                                  # 市级区划码（省级 xx0000 不算）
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
            raise HTTPException(400, f"region_codes: 要市级区划码（6 位，末两位 00，不能是省级）：{', '.join(bad)}")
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


def _can_see_agent(P: authz.Principal, agent_id: int) -> None:
    """平台管理员：不存在 404；代理商管理员：只能看自己的，其他一律 403（不暴露别的 id 是否存在）。"""
    if not P.is_platform_admin and agent_id not in P.agent_ids:
        raise HTTPException(403, "not your agent")


@router.get("/api/admin/agents")
def agents_list(request: Request):
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        if not P.is_platform_admin and not P.agent_ids:
            raise HTTPException(403, "admins only")
        where, args = ("", ()) if P.is_platform_admin else ("WHERE a.id = ANY(%s) ", (list(P.agent_ids),))
        rows = c.execute(AGENT_SQL + where + "ORDER BY a.is_direct DESC, a.id", args).fetchall()
    return {"agents": [_agent_json(r) for r in rows]}


@router.get("/api/admin/agents/{agent_id}")
def agent_detail(agent_id: int, request: Request):
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        _can_see_agent(P, agent_id)
        out = _get_agent(c, agent_id)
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
@router.get("/api/admin/audit")
def audit_list(request: Request,
               agent_id: int | None = Query(None, description="关联代理商（对象所属或操作人所属）"),
               target_type: str | None = Query(None, max_length=40),
               target_id: str | None = Query(None, max_length=80),
               action: str | None = Query(None, max_length=60),
               since: datetime | None = Query(None), until: datetime | None = Query(None),
               page: int = Query(1, ge=1, le=10_000), page_size: int = Query(50, ge=1, le=200)):
    """平台管理员看全部；代理商管理员只看本代理商范围：操作人属于本代理商、或对象关联本代理商、或关联站当前在本代理商名下。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        if not P.is_platform_admin and not P.agent_ids:
            raise HTTPException(403, "admins only")
        conds, args = [], {}
        if not P.is_platform_admin:
            args["mine"] = list(P.agent_ids)
            conds.append("(l.actor_agent_id = ANY(%(mine)s) OR l.agent_id = ANY(%(mine)s) OR "
                         "l.station_id IN (SELECT id FROM station WHERE agent_id = ANY(%(mine)s)))")
        if agent_id is not None:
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
    return {"items": items, "total": total, "page": page, "page_size": page_size}
