"""权限唯一入口：一次查 user_scopes 算出当前用户的 Principal（可见站 → 角色、是否平台管理员、管辖的服务商、me 的范围列表）。

名词：这里的 agent = 服务商（agent 表 / agent_admin），不是 AI 巡检（newco/agent/）。「项目」= station。
接口里不要手写角色判断，一律用 Principal 的断言：
    P = authz.principal(c, request)
    P.require_platform_admin("...")                         # 非平台管理员 403
    roles = P.require_station(sid_or_None, "...", ACK_ROLES)  # 对象不存在：平台管理员 404、其他人 403；越权 403
授权范围：org_unit_id = 该节点及所有下级；station_id = 单站；agent_id = 该服务商名下全部站（station.agent_id，可跨租户）；
都空 = 整个租户；platform_admin = 整个平台。expires_at 非空且不晚于 now() 的授权不生效（撤销 = 把 expires_at 设为当前时间）；挂在已停用服务商上的授权也不生效。
全站只读账号（P2-12c，登记在 platform_reader 表，例如问答专用的 ai-chat）是 user_scopes 之外唯一的权限来源，只在 load 里处理，见 PLATFORM_READER。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from . import model_vis
from .errors import ApiError

ACK_ROLES = frozenset({"platform_admin", "tenant_admin", "agent_admin", "site_manager", "operator"})  # viewer 只看
ROLE_ORDER = ("platform_admin", "agent_admin", "tenant_admin", "site_manager", "operator", "viewer")   # 高 → 低
CUSTOMER_ROLES = frozenset({"tenant_admin", "site_manager", "operator", "viewer"})
# 全站只读账号在每个站上的角色记号（P2-12c）。故意不进 roles 表、ROLE_ORDER、ADMIN_CAPS、ACK_ROLES、GRANTABLE：
# 管理平台按能力表判的接口、确认 / 指派 / 处置告警这些按角色判的接口一律拒绝；看板读接口按「站点可见」放行。
# 写请求另由 api.require_login 中间件整体 403（有些写接口只看站点可见不看角色，不能靠角色表兜）。
PLATFORM_READER = "platform_reader"

# 管理平台能力表 = 计划 §1.3 角色 × 菜单矩阵（11-15 二改：租户管理员用户与权限可写；运维员 / 巡查员可看操作日志）：{功能: {角色: "rw" | "ro"}}。表里没有的格 = 403（默认拒绝）。
# 范围（kind）不在表里，由角色决定：platform_admin = 全部；agent_admin = 本服务商；tenant_admin = 本租户；其余 = 本项目。
_ALL_RO = {r: "ro" for r in ROLE_ORDER}
ADMIN_CAPS: dict[str, dict[str, str]] = {
    "overview": {"platform_admin": "ro", "agent_admin": "ro"},                    # 运营概览：两种管理角色的落地页；客户侧无
    "agents":   {"platform_admin": "rw", "agent_admin": "ro"},                     # 服务商：agent_admin 只有自己的档案页
    "projects": {**_ALL_RO, "platform_admin": "rw", "agent_admin": "rw"},          # 项目（审核 / 换服务商仍只给平台）
    "users":    {"platform_admin": "rw", "agent_admin": "rw", "tenant_admin": "rw", "site_manager": "rw"},  # 客户侧受限，见细则 2
    "devices":  {**_ALL_RO, "platform_admin": "rw", "agent_admin": "rw"},           # 设备台账：二期第 7 段起平台 / 服务商写项目设备配置（服务商限本服务商，接口里判）
    "gateways": {**_ALL_RO, "platform_admin": "rw", "agent_admin": "rw"},         # 网关：平台登记 / 生成账号 / 停用（第 6 段，接口里判只给平台）；服务商下发 / 回滚限本服务商项目（第 11 段）
    "audit":    dict(_ALL_RO),                                                     # 操作日志；客户侧只看本范围的客户可见类（细则 3）
    "licenses": {**_ALL_RO, "platform_admin": "rw"},                               # 年费许可（项目列表 / 详情里）
    "models":   {"platform_admin": "rw", "agent_admin": "ro"},                     # 型号库（二期第 1 段）+ 站房类型字典（P7）：服务商只读已启用的
    "models_own": {"platform_admin": "rw", "agent_admin": "rw"},                # 自己的私有型号（P2-06b，开关 AGENT_MODELS）：服务商只能写自己名下的（接口里判），关时 admin_me 不出这一格
    "registry": {"platform_admin": "rw", "agent_admin": "rw"},                     # 设备库（二期第 3 段）：服务商写受限（本服务商名下，接口里判）
    "twin_models": {"platform_admin": "ro"},                                       # 旧「模型库」页（3D 图元模板清单）：仍只给平台管理员
    "twin_layout": {**_ALL_RO, "platform_admin": "rw", "agent_admin": "rw"},     # 孪生图（组态孪生图计划 §2.2）：平台 / 服务商可编辑发布（服务商限本服务商，接口里判），客户侧只读
    "alarms":   {**_ALL_RO, "platform_admin": "rw", "agent_admin": "rw", "tenant_admin": "rw", "site_manager": "rw", "operator": "rw"},  # 告警中心（二期第 16 段，§6.2）：巡查员 / AI 巡检账号只读
    "maintenance": {**_ALL_RO, "platform_admin": "rw", "agent_admin": "rw", "tenant_admin": "rw", "site_manager": "rw", "operator": "rw"},  # 维护窗口：时长上限按角色在接口里判（alarm_lifecycle.MAINT_MAX_S）
    "automation": {**_ALL_RO, "platform_admin": "rw", "agent_admin": "rw"},       # 提醒类规则（自动化 A 期 R4，开关 AUTOMATION_RULES）：服务商限本服务商的项目，客户侧只读已发布的（接口里判）；关时 admin_me 不出这一格
    "settings": {"platform_admin": "rw"},                                          # 平台设置（占位）
    "brand":    {"platform_admin": "rw", "agent_admin": "rw"},                     # 品牌（贴牌，P1-17）：服务商只能读写自己的（接口里判）；开通 / 关闭只给平台
    "account":  {r: "rw" for r in ROLE_ORDER},                                     # 我的账号（本人）
}
# 只读账号：能力表里的 rw 一律降成 ro（含本人改密）。演示账号 demo-admin 的密码是公开的（§1.3 细则 2 末句），
# 开放账号写接口后不能让它建账号 / 改密。逗号分隔，可用 ADMIN_READONLY_LOGINS 覆盖（设为空 = 不限制）。
READONLY_LOGINS = frozenset(x.strip() for x in os.environ.get("ADMIN_READONLY_LOGINS", "demo-admin").split(",") if x.strip())

# 谁能授什么（第 8 段 + §1.3 细则 2，11-15 二改）：{授权人持有的角色: 可授的角色}。表里没有 = 不能授（默认拒绝）。
# 范围：platform_admin 任意站；其余角色只能在「自己持有该角色」的站上授（agent_admin = station.agent_id 属于自己的站，
# tenant_admin = 本租户的站，site_manager = 自己是管理员的站）。agent_admin 授权不挂站，只有平台能授。
PROJECT_ROLES = ("site_manager", "operator", "viewer")
GRANTABLE: dict[str, frozenset[str]] = {
    "platform_admin": frozenset({"agent_admin", *PROJECT_ROLES}),
    "agent_admin":    frozenset(PROJECT_ROLES),
    "tenant_admin":   frozenset(PROJECT_ROLES),
    "site_manager":   frozenset({"operator", "viewer"}),
}
MAX_GRANTS_PER_STATION = 50   # 每个项目的有效项目角色授权上限（防滥建，§1.3 细则 2）

_KIND_OF = {"platform_admin": "platform", "agent_admin": "agent", "tenant_admin": "tenant"}   # 其余角色 → station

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


def automation_rules() -> bool:
    """提醒类规则的开关（自动化 A 期 R4，newco/api_admin_rules.py）：缺省关，整组 404。"""
    return os.environ.get("AUTOMATION_RULES", "0") == "1"


@dataclass(frozen=True)
class AdminScope:
    """require_admin_scope 的结果。station_ids = None 表示不过滤（平台）；否则 = 持有「对该功能有所需权限的角色」的站（细则 9）。
    kind 取所需权限角色里最宽的一种：platform > agent > tenant > station。"""
    feature: str
    access: str                         # "rw" | "ro"（该功能上的最高权限）
    kind: str                           # platform | agent | tenant | station
    station_ids: frozenset[int] | None
    agent_ids: frozenset[int]
    tenant_ids: frozenset[str]
    roles: frozenset[str]               # 用户持有的、满足所需权限的角色

    def sees_station(self, station_id: int | None) -> bool:
        return station_id is not None and (self.station_ids is None or station_id in self.station_ids)


@dataclass(frozen=True)
class Principal:
    user: dict
    stations: dict[int, frozenset[str]]   # 可见站 id → 授予该站的角色集合
    is_platform_admin: bool
    agent_ids: frozenset[int]             # agent_admin 管辖的服务商 id
    scopes: list[dict] = field(default_factory=list)   # /api/auth/me 的 scopes

    def roles(self, station_id: int | None) -> frozenset[str] | None:
        """该站上的角色；不可见 / None → None。"""
        return None if station_id is None else self.stations.get(station_id)

    def missing_status(self) -> int:
        """对象不存在时的状态码：平台管理员 404；其他人 403（不暴露别人的 id 是否存在）。"""
        return 404 if self.is_platform_admin else 403

    def gone(self, missing: str, denied: str) -> tuple[int, str]:
        """对象不存在时回什么：平台管理员 404 + 说明不存在；其他人和没权限时一字不差（403 + denied），看不出编号在不在。"""
        return (404, missing) if self.is_platform_admin else (403, denied)

    def require_platform_admin(self, detail: str = "platform admins only") -> None:
        if not self.is_platform_admin:
            raise ApiError(403, detail, "forbidden")

    def require_station(self, station_id: int | None, detail: str, roles=None, role_detail: str | None = None) -> frozenset[str]:
        """station_id = 对象所在站（None = 对象不存在）。不存在 → 管理员 404 / 其他 403；不可见 → 403；
        给了 roles 时还要求该站上至少有其中一个角色，否则 403。返回该站上的角色集合。"""
        got = self.roles(station_id)
        if got is None:
            s = self.missing_status() if station_id is None else 403
            raise ApiError(s, detail, "not_found" if s == 404 else "out_of_scope")
        if roles is not None and not got & roles:
            raise ApiError(403, role_detail or detail, "forbidden")
        return got

    @property
    def readonly(self) -> bool:
        return self.user.get("login") in READONLY_LOGINS

    def can_grant(self, role: str, station_id: int | None) -> bool:
        """能否在该站上授 / 撤 / 改该角色（station_id = None 只对 agent_admin 这类不挂站的授权有意义）。"""
        if self.readonly:
            return False
        for held in self.held_roles():
            if role not in GRANTABLE.get(held, ()):
                continue
            if held == "platform_admin" or (station_id is not None and held in self.stations.get(station_id, ())):
                return True
        return False

    def can_manage_user(self, target_id: int, grants: list[tuple[str, int | None]]) -> bool:
        """停用 / 启用 / 重置密码：不能对自己；对方有 platform_admin 一律不行；平台管理员其余都行；
        其他人要求对方 **全部有效授权** 都挂在站上、且每一条自己都能授（细则 2 第 4 条：账号在别的项目还有用，不能替别人停掉）。
        grants = 对方的有效授权 [(role, station_id)]；没有有效授权的账号只有平台能管。"""
        if self.readonly or target_id == self.user.get("id") or any(r == "platform_admin" for r, _ in grants):
            return False
        if self.is_platform_admin:
            return True
        return bool(grants) and all(sid is not None and self.can_grant(r, sid) for r, sid in grants)

    def held_roles(self) -> frozenset[str]:
        return frozenset(s["role"] for s in self.scopes)

    def top_role(self) -> str:
        held = self.held_roles()
        return next((r for r in ROLE_ORDER if r in held), "")

    def admin_access(self, feature: str) -> str | None:
        """该功能上的最高权限 "rw" / "ro"；没有任何一格 → None。未知功能也是 None（默认拒绝）。"""
        caps = ADMIN_CAPS.get(feature, {})
        got = {caps[r] for r in self.held_roles() if r in caps}
        if self.readonly:
            got = {"ro"} if got else got
        return "rw" if "rw" in got else "ro" if got else None

    def admin_scope(self, feature: str, write: bool = False) -> AdminScope | None:
        caps = ADMIN_CAPS.get(feature, {})
        need = {"rw"} if write else {"rw", "ro"}
        if write and self.readonly:
            return None
        roles = frozenset(r for r in self.held_roles() if caps.get(r) in need)
        if not roles:
            return None
        kind = next(_KIND_OF.get(r, "station") for r in ROLE_ORDER if r in roles)
        sids = None if "platform_admin" in roles else frozenset(
            sid for sid, rs in self.stations.items() if rs & roles)
        return AdminScope(feature=feature, access=self.admin_access(feature), kind=kind, station_ids=sids,
                          agent_ids=self.agent_ids if "agent_admin" in roles else frozenset(),
                          tenant_ids=frozenset(s["tenant_id"] for s in self.scopes
                                               if s["role"] == "tenant_admin" and "tenant_admin" in roles and s["tenant_id"]),
                          roles=roles)

    def require_admin_scope(self, feature: str, write: bool = False, detail: str | None = None) -> AdminScope:
        """管理平台接口的唯一断言：能力表里没有这一格 → 403；有则返回范围（列表查询拿它过滤）。"""
        sc = self.admin_scope(feature, write)
        if sc is None:
            raise ApiError(403, detail or f"no {'write' if write else 'read'} access to {feature}", "forbidden")
        return sc

    def admin_me(self) -> dict:
        """GET /api/admin/me：前端菜单 / 按钮只认这个。caps[功能] = {access: rw | ro | none, scope: kind | None}。"""
        top = self.top_role()
        caps = {}
        for f in ADMIN_CAPS:
            if f == "models_own" and not model_vis.agent_models() or f == "automation" and not automation_rules():
                continue
            sc = self.admin_scope(f)
            caps[f] = {"access": sc.access if sc else "none", "scope": sc.kind if sc else None}
        if self.scopes:   # 我的账号：只看本人
            caps["account"]["scope"] = "self"
        return {**self.me(), "role": top or None,
                "role_name": next((s["role_name"] for s in self.scopes if s["role"] == top), None),
                "customer_side": bool(top) and top in CUSTOMER_ROLES, "caps": caps}

    def me(self) -> dict:
        u = self.user
        return {"username": u["login"], "display_name": u["display_name"], "tenant_id": u["tenant_id"],
                "roles": sorted({s["role"] for s in self.scopes}), "scopes": self.scopes}


def _scope_json(role, role_name, tid, tname, ou, st_code, st_name, ag_id, ag_name) -> dict:
    if role == "platform_admin":
        kind, label = "platform", "全部（整个平台）"
    elif ag_id is not None:
        kind, label = "agent", f"服务商「{ag_name}」名下全部站点"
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


def platform_reader(user: dict, station_ids) -> Principal:
    """全站只读账号的 Principal（纯逻辑）：可见站 = 传入的全部站，每站角色只有 PLATFORM_READER；不是平台管理员、没有服务商、
    scopes 为空（/api/admin/me 的 role 为空、caps 全 none）。它在 user_scopes 里即使有行也不看——登记表优先，权限只有这一种。"""
    return Principal(user=user, stations={sid: frozenset({PLATFORM_READER}) for sid in station_ids},
                     is_platform_admin=False, agent_ids=frozenset(), scopes=[])


def load(c, user: dict) -> Principal:
    """user["platform_reader"] 由会话校验（api._session_user）那条 SQL 顺带查出；没有这个键 = 普通账号。
    全站只读账号的站每次请求现查（以后新建的站自动覆盖、跨租户），代替 SCOPE_SQL，不多一次查询。"""
    if user.get("platform_reader"):
        return platform_reader(user, [r[0] for r in c.execute("SELECT id FROM station ORDER BY id").fetchall()])
    return from_rows(user, c.execute(SCOPE_SQL, {"u": user["id"]}).fetchall())


# SCOPE_SQL 的反查：某站上有哪些人、各持什么角色（指派候选人用，GET /api/admin/alarms/{id}/assignees）。条件逐条对应 SCOPE_SQL 的
# sc / ou / vis：过期授权、挂在停用服务商上的授权不算；组织节点授权 = 站所在节点及其所有上级；另外只要启用中的账号（停用账号登录不了，
# 指派接口也不收）。和正查的等价由 tests/test_alarm_assignees_db.py 逐账号 × 逐站钉住：改 SCOPE_SQL 时两处一起改。
# 全站只读账号（platform_reader）不在这里：它不是站上的人（不进用户列表、人数统计、指派候选人），等价测试把它排除在外。
STATION_USERS_SQL = """
WITH RECURSIVE anc AS (
    SELECT o.id, o.parent_id FROM org_unit o JOIN station s ON s.org_unit_id = o.id WHERE s.id = %(s)s
    UNION SELECT o.id, o.parent_id FROM org_unit o JOIN anc ON o.id = anc.parent_id)
SELECT sc.user_id, array_agg(DISTINCT sc.role)
FROM user_scopes sc JOIN users u ON u.id = sc.user_id AND u.status = 'active' JOIN station s ON s.id = %(s)s
WHERE (sc.expires_at IS NULL OR sc.expires_at > now())
  AND (sc.agent_id IS NULL OR sc.agent_id NOT IN (SELECT id FROM agent WHERE status = 'disabled'))
  AND (sc.role = 'platform_admin'
       OR (sc.org_unit_id IS NULL AND sc.station_id IS NULL AND sc.agent_id IS NULL AND sc.tenant_id = s.tenant_id)
       OR (sc.org_unit_id IN (SELECT id FROM anc)
           AND EXISTS (SELECT 1 FROM org_unit o WHERE o.id = sc.org_unit_id AND o.tenant_id = sc.tenant_id))
       OR (sc.station_id = s.id AND sc.tenant_id = s.tenant_id)
       OR (sc.agent_id IS NOT NULL AND sc.agent_id = s.agent_id))
GROUP BY sc.user_id
"""


def station_users(c, station_id: int) -> dict[int, frozenset[str]]:
    """某站上能看到它的启用中账号 → 该站上的角色集合（= 对每个启用账号 load(c, u).roles(station_id)，不可见的不出现）。"""
    return {uid: frozenset(roles) for uid, roles in c.execute(STATION_USERS_SQL, {"s": station_id}).fetchall()}


def platform_account_sql(u: str) -> str:
    """「是不是平台账号」的 SQL 布尔表达式（告警中心对客户侧把平台账号显示成「刻度云平台运维」，二期第 18 段 PR-G）。u = 账号 id 的 SQL 表达式。
    平台账号 = 持有 platform_admin 授权，或平台侧账号（tenant_id 为空）且没有 agent_admin 授权。不看授权是否过期：授权被撤掉的前平台管理员
    仍算（宁可多遮）。u 为 NULL 时为 false（对不上账号的历史登录名由调用方另判）。"""
    return (f"(EXISTS (SELECT 1 FROM user_scopes px WHERE px.user_id = {u} AND px.role = 'platform_admin') "
            f"OR EXISTS (SELECT 1 FROM users pu WHERE pu.id = {u} AND pu.tenant_id IS NULL AND NOT EXISTS "
            f"(SELECT 1 FROM user_scopes py WHERE py.user_id = {u} AND py.role = 'agent_admin')))")


def principal(c, request) -> Principal:
    """当前请求的 Principal（同一请求内只查一次，缓存在 request.state）。"""
    p = getattr(request.state, "principal", None)
    if p is None or p.user is not request.state.user:
        p = request.state.principal = load(c, request.state.user)
    return p
