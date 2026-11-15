"""权限唯一入口：一次查 user_scopes 算出当前用户的 Principal（可见站 → 角色、是否平台管理员、管辖的代理商、me 的范围列表）。

名词：这里的 agent = 代理商（agent 表 / agent_admin），不是 AI 巡检（newco/agent/）。「项目」= station。
接口里不要手写角色判断，一律用 Principal 的断言：
    P = authz.principal(c, request)
    P.require_platform_admin("...")                         # 非平台管理员 403
    roles = P.require_station(sid_or_None, "...", ACK_ROLES)  # 对象不存在：平台管理员 404、其他人 403；越权 403
授权范围：org_unit_id = 该节点及所有下级；station_id = 单站；agent_id = 该代理商名下全部站（station.agent_id，可跨租户）；
都空 = 整个租户；platform_admin = 整个平台。expires_at 非空且不晚于 now() 的授权不生效（撤销 = 把 expires_at 设为当前时间）；挂在已停用代理商上的授权也不生效。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from fastapi import HTTPException

ACK_ROLES = frozenset({"platform_admin", "tenant_admin", "agent_admin", "site_manager", "operator"})  # viewer 只看

# 每条生效授权一行：授权本身（me 要的显示字段）+ 它覆盖的站 id 数组。一次查询。
SCOPE_SQL = """
WITH RECURSIVE sc AS (
    SELECT id, role, tenant_id, org_unit_id, station_id, agent_id FROM user_scopes
    WHERE user_id = %(u)s AND (expires_at IS NULL OR expires_at > now())
      AND (agent_id IS NULL OR agent_id NOT IN (SELECT id FROM agent WHERE status = 'disabled'))),
ou AS (SELECT o.id, sc.id AS scope_id FROM org_unit o JOIN sc ON o.id = sc.org_unit_id AND o.tenant_id = sc.tenant_id
       UNION SELECT o.id, ou.scope_id FROM org_unit o JOIN ou ON o.parent_id = ou.id),
vis AS (
    SELECT sc.id AS scope_id, s.id AS sid FROM station s JOIN sc ON sc.role = 'platform_admin'
    UNION SELECT sc.id, s.id FROM station s JOIN sc ON sc.role <> 'platform_admin' AND sc.org_unit_id IS NULL
          AND sc.station_id IS NULL AND sc.agent_id IS NULL AND sc.tenant_id = s.tenant_id
    UNION SELECT ou.scope_id, s.id FROM station s JOIN ou ON s.org_unit_id = ou.id
    UNION SELECT sc.id, s.id FROM station s JOIN sc ON sc.station_id = s.id AND sc.tenant_id = s.tenant_id
    UNION SELECT sc.id, s.id FROM station s JOIN sc ON sc.agent_id IS NOT NULL AND s.agent_id = sc.agent_id)
SELECT sc.role, r.name, sc.tenant_id, t.name, o.name, st.code, st.name, ag.id, ag.name,
       coalesce((SELECT array_agg(vis.sid) FROM vis WHERE vis.scope_id = sc.id), '{}')
FROM sc JOIN roles r ON r.code = sc.role LEFT JOIN tenant t ON t.id = sc.tenant_id
LEFT JOIN org_unit o ON o.id = sc.org_unit_id LEFT JOIN station st ON st.id = sc.station_id
LEFT JOIN agent ag ON ag.id = sc.agent_id
ORDER BY sc.id
"""


@dataclass(frozen=True)
class Principal:
    user: dict
    stations: dict[int, frozenset[str]]   # 可见站 id → 授予该站的角色集合
    is_platform_admin: bool
    agent_ids: frozenset[int]             # agent_admin 管辖的代理商 id
    scopes: list[dict] = field(default_factory=list)   # /api/auth/me 的 scopes

    def roles(self, station_id: int | None) -> frozenset[str] | None:
        """该站上的角色；不可见 / None → None。"""
        return None if station_id is None else self.stations.get(station_id)

    def missing_status(self) -> int:
        """对象不存在时的状态码：平台管理员 404；其他人 403（不暴露别人的 id 是否存在）。"""
        return 404 if self.is_platform_admin else 403

    def require_platform_admin(self, detail: str = "platform admins only") -> None:
        if not self.is_platform_admin:
            raise HTTPException(403, detail)

    def require_station(self, station_id: int | None, detail: str, roles=None, role_detail: str | None = None) -> frozenset[str]:
        """station_id = 对象所在站（None = 对象不存在）。不存在 → 管理员 404 / 其他 403；不可见 → 403；
        给了 roles 时还要求该站上至少有其中一个角色，否则 403。返回该站上的角色集合。"""
        got = self.roles(station_id)
        if got is None:
            raise HTTPException(self.missing_status() if station_id is None else 403, detail)
        if roles is not None and not got & roles:
            raise HTTPException(403, role_detail or detail)
        return got

    def me(self) -> dict:
        u = self.user
        return {"username": u["login"], "display_name": u["display_name"], "tenant_id": u["tenant_id"],
                "roles": sorted({s["role"] for s in self.scopes}), "scopes": self.scopes}


def _scope_json(role, role_name, tid, tname, ou, st_code, st_name, ag_id, ag_name) -> dict:
    if role == "platform_admin":
        kind, label = "platform", "全部（整个平台）"
    elif ag_id is not None:
        kind, label = "agent", f"代理商「{ag_name}」名下全部站点"
    elif st_code:
        kind, label = "station", f"{tname} / {st_name}"
    elif ou:
        kind, label = "org_unit", f"{tname} / {ou}（含下级）"
    else:
        kind, label = "tenant", f"{tname}（整个租户）"
    return {"role": role, "role_name": role_name, "kind": kind, "tenant_id": tid,
            "org_unit": ou, "station": st_code, "label": label,
            **({"agent": {"id": ag_id, "name": ag_name}} if ag_id is not None else {})}


def from_rows(user: dict, rows) -> Principal:
    """SCOPE_SQL 的结果行 → Principal（纯逻辑，单测直接喂行）。"""
    stations: dict[int, set[str]] = {}
    scopes, agents, admin = [], set(), False
    for row in rows:
        role, ag_id, sids = row[0], row[7], row[9]
        scopes.append(_scope_json(*row[:9]))
        admin |= role == "platform_admin"
        if role == "agent_admin" and ag_id is not None:
            agents.add(ag_id)
        for sid in sids or ():
            stations.setdefault(sid, set()).add(role)
    return Principal(user=user, stations={k: frozenset(v) for k, v in stations.items()},
                     is_platform_admin=admin, agent_ids=frozenset(agents), scopes=scopes)


def load(c, user: dict) -> Principal:
    return from_rows(user, c.execute(SCOPE_SQL, {"u": user["id"]}).fetchall())


def principal(c, request) -> Principal:
    """当前请求的 Principal（同一请求内只查一次，缓存在 request.state）。"""
    p = getattr(request.state, "principal", None)
    if p is None or p.user is not request.state.user:
        p = request.state.principal = load(c, request.state.user)
    return p
