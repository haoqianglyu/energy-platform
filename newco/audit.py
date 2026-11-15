"""操作审计（99d-audit-agent.sql 的 audit_log，只追加）。

    audit.audit(c, request, "agent.create", "agent", aid, {"code": code}, agent_id=aid)

记什么见计划 §1.2 G14：管理平台全部写操作、登录成功 / 失败、退出、告警确认。普通查询不记。
操作人取 request.state.user（登录失败等没有会话的场合用 actor= 传 {"login": ...}）；角色 / 所属代理商从 authz.Principal 算。
关联站给了而租户 / 代理商没给时，按站当前的归属补上（SQL 里一并取，不多一次往返）。
"""
from __future__ import annotations

import json

from . import auth, authz

ROLE_ORDER = ("platform_admin", "agent_admin", "tenant_admin", "site_manager", "operator", "viewer")

INSERT_SQL = """
INSERT INTO audit_log (actor_id, actor_login, actor_role, actor_agent_id, action, target_type, target_id,
                       agent_id, station_id, tenant_id, detail, ip, result)
SELECT %(actor_id)s::bigint, %(actor_login)s, %(actor_role)s, %(actor_agent_id)s::bigint, %(action)s, %(target_type)s, %(target_id)s,
       coalesce(%(agent_id)s::bigint, s.agent_id), %(station_id)s::bigint, coalesce(%(tenant_id)s::text, s.tenant_id), %(detail)s::jsonb, %(ip)s, %(result)s
FROM (SELECT 1) one LEFT JOIN station s ON s.id = %(station_id)s::bigint
RETURNING id
"""


def actor_fields(P: authz.Principal | None, user: dict | None) -> dict:
    """操作人快照：id / 登录名 / 最高角色 / 所属代理商（多个时取最小 id）。"""
    roles = {s["role"] for s in P.scopes} if P else set()
    role = next((r for r in ROLE_ORDER if r in roles), "")
    return {"actor_id": (user or {}).get("id"), "actor_login": (user or {}).get("login", ""), "actor_role": role,
            "actor_agent_id": min(P.agent_ids) if P and P.agent_ids else None}


def audit(c, request, action: str, target_type: str = "", target_id=None, detail: dict | None = None,
          station_id: int | None = None, *, agent_id: int | None = None, tenant_id: str | None = None,
          result: str = "ok", actor: dict | None = None, principal: authz.Principal | None = None) -> int:
    user = actor if actor is not None else getattr(request.state, "user", None)
    if principal is None and user and user.get("id") is not None:
        principal = authz.principal(c, request) if actor is None else authz.load(c, user)
    row = c.execute(INSERT_SQL, {
        **actor_fields(principal, user), "action": action, "target_type": target_type,
        "target_id": "" if target_id is None else str(target_id), "agent_id": agent_id, "station_id": station_id,
        "tenant_id": tenant_id, "detail": json.dumps(detail or {}, ensure_ascii=False, default=str),
        "ip": auth.client_ip(request), "result": result}).fetchone()
    return row[0]
