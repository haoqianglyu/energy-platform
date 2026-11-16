"""接口文档基座（接口文档计划 §3.1、§4、第 1 段）。

- 分组登记表 `T` / `TAGS`：接口的 `tags=[...]` 只能引用这里登记过的分组（`T.xxx` 写错名字直接 AttributeError）。
- 大组 `TAG_GROUPS`：OpenAPI 的 `x-tagGroups`，看板 / 管理平台 / 开放接口（预留）。
- `build_openapi(app, audience)`：生成确定的 OpenAPI 文档（标题、版本、会话 cookie 鉴权、分组、按读者筛选）。
- `perm`：接口声明自己对应的权限，由它从 `authz` 生成中文说明和 `x-permission` 扩展字段（第 3–6 段起逐个接口使用）。

只影响文档，不改任何接口行为。不要在这里 import `newco.api`（会循环导入）。
"""
from __future__ import annotations

from types import SimpleNamespace

from fastapi.openapi.utils import get_openapi

from . import auth, authz

API_TITLE = "刻度云 接口文档"
# 文档版本：接口有破坏性变更时升主版本，新增接口 / 字段升次版本（计划 §7.3）。不用提交号，保证导出结果确定。
API_VERSION = "0.1.0"

# ---------------------------------------------------------------------------
# 分组登记表（计划 §4.1）。键 = 代码里引用的名字，值 = 文档显示名。
# ---------------------------------------------------------------------------
_TAGS: dict[str, tuple[str, str]] = {
    # 键: (显示名, 一句说明)
    "AUTH":      ("认证与会话", "登录、退出、改密、当前用户"),
    "SYSTEM":    ("系统", "健康检查"),
    "STATIONS":  ("站点与测点", "可见站点、测点清单、最新值与短时曲线"),
    "OVERVIEW":  ("总览", "站点总览页数据"),
    "REALTIME":  ("实时与历史", "实时页与历史曲线"),
    "ALARMS":    ("告警", "告警列表、详情与确认"),
    "TWIN":      ("数字孪生", "孪生布局与实时数据"),
    "AI":        ("AI 巡检与运行记录", "AI 巡检结果、日报、反馈，以及设备运行记录"),
    "ADMIN_ME":  ("本人与能力", "当前账号在管理平台的角色与能力"),
    "AGENTS":    ("代理商", "代理商档案、启停、名下站点与代理商账号"),
    "USERS":     ("账号与授权", "账号、授权、启停、重置密码，以及站点访问名单"),
    "APPS":      ("项目报备", "代理商提交项目报备与平台审核"),
    "PROJECTS":  ("项目", "项目列表与详情、更换代理商、数据保留天数"),
    "LICENSES":  ("年费许可", "年费许可状态、续费与到期日"),
    "DEVICES":   ("设备与网关", "设备台账、网关状态、模型库"),
    "AUDIT":     ("操作日志", "审计记录查询"),
}

T = SimpleNamespace(**{k: v[0] for k, v in _TAGS.items()})
TAGS: tuple[str, ...] = tuple(v[0] for v in _TAGS.values())

# 读者：internal = 内部版（全部）；integrator = 接入版（只含开放接口大组，计划 §7.2）
AUDIENCES = ("internal", "integrator")

TAG_GROUPS: list[dict] = [
    {"name": "看板", "tags": [T.AUTH, T.SYSTEM, T.STATIONS, T.OVERVIEW, T.REALTIME, T.ALARMS, T.TWIN, T.AI],
     "audiences": ["internal"]},
    {"name": "管理平台", "tags": [T.ADMIN_ME, T.AGENTS, T.USERS, T.APPS, T.PROJECTS, T.LICENSES, T.DEVICES, T.AUDIT],
     "audiences": ["internal"]},
    {"name": "开放接口（预留）", "tags": [], "audiences": ["internal", "integrator"]},
]

# 阅读指引（info.description）。第 1 段只放骨架，第 2–6 段补全（计划 §3.1 手写部分）。
GUIDE = """\
刻度云平台 HTTP 接口文档，由代码自动生成。

## 鉴权

除 `POST /api/auth/login` 和 `GET /api/health` 外，所有 `/api/*` 接口都要先登录：登录成功后服务端下发会话 cookie，
后续请求带上即可。未登录返回 401。

## 写请求约定

- 非 GET 请求有请求体时，`Content-Type` 必须是 `application/json`，否则 415。
- 请求带 `Origin` 时必须同源或在白名单内，否则 403。
- 演示账号 `demo-admin` 只读，所有写接口一律 403。

## 对象不存在时的状态码

平台管理员收到 404；其他角色收到 403（不暴露别人的 id 是否存在）。
"""

SESSION_SCHEME = {
    "session": {
        "type": "apiKey", "in": "cookie", "name": auth.COOKIE,
        "description": "登录接口下发的会话 cookie。",
    },
}


def operation_id(route) -> str:
    """operationId = 处理函数名（62 个函数名无重复，由 tests/test_openapi.py 守着）。"""
    return route.name


def build_openapi(app, audience: str = "internal") -> dict:
    """从 app 的路由生成 OpenAPI 文档。结果只取决于代码，不连数据库、不读环境，连续两次生成逐字节相同。"""
    if audience not in AUDIENCES:
        raise ValueError(f"unknown audience {audience!r}, expected one of {AUDIENCES}")
    groups = [g for g in TAG_GROUPS if audience in g["audiences"]]
    keep = {t for g in groups for t in g["tags"]}
    spec = get_openapi(
        title=API_TITLE if audience == "internal" else f"{API_TITLE}（接入版）",
        version=API_VERSION,
        openapi_version="3.1.0",
        description=GUIDE,
        routes=app.routes,
        tags=[{"name": name, "description": desc} for name, desc in _TAGS.values() if name in keep],
    )
    # 按读者筛选：只保留分组在本读者大组内的接口
    paths = {}
    for path, item in spec.get("paths", {}).items():
        ops = {m: op for m, op in item.items() if set(op.get("tags", [])) & keep}
        if ops:
            paths[path] = ops
    spec["paths"] = paths
    spec.setdefault("components", {})["securitySchemes"] = SESSION_SCHEME
    spec["security"] = [{"session": []}]
    spec["x-tagGroups"] = [{"name": g["name"], "tags": list(g["tags"])} for g in groups]
    return spec


# ---------------------------------------------------------------------------
# 权限声明（计划 §3.1「权限：不手写」）。用法：
#     @router.get(..., openapi_extra=perm.admin("agents", write=True))
#     @app.post(..., openapi_extra=perm.station(roles=authz.ACK_ROLES))
# 只生成文档，不做校验；接口里实际的断言仍由处理函数调用 authz 完成，写之前先读处理函数确认一致。
# ---------------------------------------------------------------------------
ROLE_NAMES = {
    "platform_admin": "平台管理员", "agent_admin": "代理商管理员", "tenant_admin": "租户管理员",
    "site_manager": "站点管理员", "operator": "运维员", "viewer": "巡查员",
}
SCOPE_NAMES = {
    "platform_admin": "全平台", "agent_admin": "本代理商", "tenant_admin": "本租户",
    "site_manager": "本站", "operator": "本站", "viewer": "本站",
}


def _ordered(roles) -> list[str]:
    roles = set(roles)
    unknown = set(roles) - set(authz.ROLE_ORDER)
    if unknown:
        raise ValueError(f"unknown roles: {sorted(unknown)}")
    return [r for r in authz.ROLE_ORDER if r in roles]


def _extra(kind: str, roles: list[str], text: str, **more) -> dict:
    return {"x-permission": {"kind": kind, "roles": roles, "text": text, **more}}


class _Perm:
    def admin(self, feature: str, write: bool = False) -> dict:
        """管理平台接口：能力表 authz.ADMIN_CAPS[feature]，读要 ro 及以上，写要 rw。"""
        if feature not in authz.ADMIN_CAPS:
            raise ValueError(f"unknown admin feature {feature!r}")
        caps = authz.ADMIN_CAPS[feature]
        roles = _ordered(r for r, c in caps.items() if c == "rw" or not write)
        parts = [f"{ROLE_NAMES[r]}（{SCOPE_NAMES[r]}）" for r in roles]
        text = ("可调用：" + "、".join(parts)) if parts else "可调用：无"
        if write:
            text += "。只读账号（演示账号）不可调用"
        return _extra("admin", roles, text + "。", feature=feature, write=write)

    def station(self, roles=None) -> dict:
        """看板站点接口：持有该站授权的角色；roles 缺省 = 所有角色。"""
        roles = _ordered(roles if roles is not None else authz.ROLE_ORDER)
        parts = [f"{ROLE_NAMES[r]}（{SCOPE_NAMES[r]}）" for r in roles]
        return _extra("station", roles, "可调用：" + "、".join(parts) + "；只能访问自己有权限的站。")

    def login(self) -> dict:
        """任何已登录账号。"""
        return _extra("login", list(authz.ROLE_ORDER), "任何已登录账号。")

    def public(self) -> dict:
        """不需要登录。"""
        return _extra("public", [], "不需要登录。")


perm = _Perm()
