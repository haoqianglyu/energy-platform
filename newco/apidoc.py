"""接口文档基座（接口文档计划 §3.1、§4、第 1 段）。

- 分组登记表 `T` / `TAGS`：接口的 `tags=[...]` 只能引用这里登记过的分组（`T.xxx` 写错名字直接 AttributeError）。
- 大组 `TAG_GROUPS`：OpenAPI 的 `x-tagGroups`，看板 / 管理平台 / 开放接口（预留）。
- `build_openapi(app, audience)`：生成确定的 OpenAPI 文档（标题、版本、会话 cookie 鉴权、分组、按读者筛选）。
- `perm`：接口声明自己对应的权限，由它从 `authz` 生成中文说明和 `x-permission` 扩展字段（第 3–6 段起逐个接口使用）。

只影响文档，不改任何接口行为。不要在这里 import `newco.api`（会循环导入）。
"""
from __future__ import annotations

import copy
from types import SimpleNamespace

from fastapi.openapi.utils import get_openapi

from . import auth, authz, errors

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
    "ENERGY":    ("用能分析", "电量分项（大类 / 细分 / 设备 / 区域）与按日 / 按小时趋势"),
    "AI":        ("AI 巡检与运行记录", "AI 巡检结果、日报、反馈，以及设备运行记录"),
    "BRAND":     ("品牌", "登录后当前账号看到的品牌（服务商贴牌或平台缺省）和 logo 图片"),
    "ADMIN_ME":  ("本人与能力", "当前账号在管理平台的角色与能力"),
    "ADMIN_OVERVIEW": ("运营概览", "管理平台首页：待办汇总、告警 / 网关在线率趋势、年费与项目状态"),
    "AGENTS":    ("服务商", "服务商档案、启停、名下站点与服务商账号"),
    "USERS":     ("账号与授权", "账号、授权、启停、重置密码，以及站点访问名单"),
    "APPS":      ("项目登记", "服务商提交项目登记与平台审核"),
    "PROJECTS":  ("项目", "项目列表与详情、更换服务商、数据保留天数、项目地址"),
    "LICENSES":  ("年费许可", "年费许可状态、续费与到期日"),
    "DEVICES":   ("设备与网关", "设备台账、网关状态、模型库"),
    "TWIN_ADMIN": ("孪生图", "组态孪生图的状态、预览、草稿、发布 / 回滚 / 撤回、导入导出"),
    "MODELS":    ("型号库", "类别、品牌、型号与点表版本（导入、校验、发布）"),
    "ASSETS":    ("设备库", "按 SN 登记的实物设备：录入、批量导入、分配、收回、报修、报废与履历"),
    "ALARM_ADMIN": ("告警管理", "告警中心跨项目列表、详情时间线、确认 / 指派 / 备注 / 关闭，以及维护窗口"),
    "AUTOMATION": ("自动化规则", "项目里的提醒类规则：列表、草稿、发布、版本与回滚、停用与启用、运行记录"),
    "AUDIT":     ("操作日志", "审计记录查询与导出"),
    "SETTINGS":  ("平台设置", "服务联系方式与只读运行参数"),
}

T = SimpleNamespace(**{k: v[0] for k, v in _TAGS.items()})
TAGS: tuple[str, ...] = tuple(v[0] for v in _TAGS.values())

# 读者：internal = 内部版（全部）；integrator = 接入版（只含开放接口大组，计划 §7.2）
AUDIENCES = ("internal", "integrator")

TAG_GROUPS: list[dict] = [
    {"name": "看板", "tags": [T.AUTH, T.SYSTEM, T.STATIONS, T.OVERVIEW, T.REALTIME, T.ALARMS, T.TWIN, T.ENERGY, T.AI, T.BRAND],
     "audiences": ["internal"]},
    {"name": "管理平台", "tags": [T.ADMIN_ME, T.ADMIN_OVERVIEW, T.AGENTS, T.USERS, T.APPS, T.PROJECTS, T.LICENSES, T.DEVICES, T.TWIN_ADMIN, T.MODELS, T.ASSETS, T.ALARM_ADMIN, T.AUTOMATION, T.AUDIT, T.SETTINGS],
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
- 只读账号（默认只有演示账号 `demo-admin`，部署时可由 `ADMIN_READONLY_LOGINS` 改）的写请求一律 403，唯一例外是 `POST /api/auth/logout`。

## 对象不存在时的状态码

平台管理员收到 404；其他角色收到 403（不暴露别人的 id 是否存在）。

## 分页约定

列表接口分两种分页，参数名统一（列表分页规范 §3）：

- **页码分页**：`page`（从 1 开始）+ `page_size`（1–100，默认 20），返回 `{items, page, page_size, total}`，`total` 是精确总数；
  超过最后一页返回空 `items` 和正确的 `total`。
- **游标分页**（只增不改的流水，如告警、操作日志）：`cursor` + `page_size`，返回 `{items, page_size, next_cursor}`；
  把 `next_cursor` 原样传回取下一页，`null` 表示没有下一页。`with_total=1` 时加 `total`（封顶 10000）和 `total_capped`。
  `anchor=YYYY-MM-DD`（或带偏移的完整时间）跳到某一天：倒序时该日最晚一条排最前，正序时从该日 00:00 起；只在时间排序下可用，和 `cursor` 互斥。
- `sort=字段` / `sort=-字段`（倒序），只能取接口文档列出的值；`q` 是不分大小写的包含搜索；多值筛选用逗号分隔（同一参数内「或」）。
- `since` / `until` 是半开区间 `[since, until)`，ISO 8601 带偏移，或只写日期（北京时间当天 00:00）。
- 参数不合法返回 400，错误码 `invalid_sort` / `invalid_filter` / `invalid_cursor` / `invalid_anchor` / `invalid_time_range`；
  `page` / `page_size` 越界是 422。

## 错误格式

所有错误响应都是 JSON，带两个字段：`detail` 给人看（多数是字符串；402 是对象；422 是列表，每项含 `loc`、`msg`），
`code` 给程序判断（稳定的小写英文加下划线，定了就不改）。程序请按 `code` 或状态码判断，不要按 `detail` 的文字。
429 另带 `retry_after_s` 和 `Retry-After` 响应头。中转接口 `/v1/*` 沿用 OpenAI 的错误格式，不在此列。

```json
{"detail": "read-only account", "code": "readonly_account"}
```

## 错误码表

错误码只加不改、不删；一个码只对应一个状态码。没有列在接口里的具体码，按状态码对应的默认码
（`bad_request`、`forbidden`、`conflict` 等）处理。

""" + errors.code_table() + "\n"

SESSION_SCHEME = {
    "session": {
        "type": "apiKey", "in": "cookie", "name": auth.COOKIE,
        "description": "登录接口下发的会话 cookie。",
    },
}


def operation_id(route) -> str:
    """operationId = 处理函数名（62 个函数名无重复，由 tests/test_openapi.py 守着）。"""
    return route.name


def _refs(node, out: set[str]) -> None:
    if isinstance(node, dict):
        r = node.get("$ref")
        if isinstance(r, str) and r.startswith("#/components/schemas/"):
            out.add(r.rsplit("/", 1)[1])
        for v in node.values():
            _refs(v, out)
    elif isinstance(node, list):
        for v in node:
            _refs(v, out)


def build_openapi(app, audience: str = "internal", public_paths=frozenset()) -> dict:
    """从 app 的路由生成 OpenAPI 文档。结果只取决于代码，不连数据库、不读环境，连续两次生成逐字节相同。

    public_paths：不需要登录的路径（传 api.PUBLIC_PATHS），这些接口标 security: []。
    """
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
            for op in ops.values():
                rs = op.setdefault("responses", {})
                if path in public_paths:
                    op["security"] = []
                else:   # 公共错误响应（第 2 段）：登录校验和只读 / 来源校验对所有非公开接口生效
                    rs.setdefault("401", {"$ref": "#/components/responses/NotAuthenticated"})
                    rs.setdefault("403", {"$ref": "#/components/responses/Forbidden"})
                if "422" in rs:
                    rs["422"] = {"$ref": "#/components/responses/ValidationFailed"}
            paths[path] = ops
    spec["paths"] = paths
    # 只保留筛选后仍被引用到的模型（接入版不带内部模型）
    schemas = spec.get("components", {}).get("schemas", {})
    keep_s: set[str] = set()
    _refs(paths, keep_s)
    while True:
        more: set[str] = set()
        for name in keep_s:
            _refs(schemas.get(name, {}), more)
        if more <= keep_s:
            break
        keep_s |= more
    comps = spec.setdefault("components", {})
    comps["schemas"] = {k: v for k, v in schemas.items() if k in keep_s}
    if not comps["schemas"]:
        del comps["schemas"]
    if paths:   # 公共错误响应只在有接口引用时带上
        comps.setdefault("schemas", {})["ErrorResponse"] = copy.deepcopy(errors.ERROR_SCHEMA)
        comps["responses"] = copy.deepcopy(errors.COMMON_RESPONSES)
    comps["securitySchemes"] = SESSION_SCHEME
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
    "platform_admin": "平台管理员", "agent_admin": "服务商管理员", "tenant_admin": "租户管理员",
    "site_manager": "站点管理员", "operator": "运维员", "viewer": "巡查员",
}
SCOPE_NAMES = {
    "platform_admin": "全平台", "agent_admin": "本服务商", "tenant_admin": "本租户",
    "site_manager": "本站", "operator": "本站", "viewer": "本站",
}


def _ordered(roles) -> list[str]:
    roles = set(roles)
    unknown = set(roles) - set(authz.ROLE_ORDER)
    if unknown:
        raise ValueError(f"unknown roles: {sorted(unknown)}")
    return [r for r in authz.ROLE_ORDER if r in roles]


_RO_NOTE = "只读账号（演示账号）不可调用"


def _extra(kind: str, roles: list[str], text: str, **more) -> dict:
    return {"x-permission": {"kind": kind, "roles": roles, "text": text, **more}}


class _Perm:
    def admin(self, feature: str, write: bool = False) -> dict:
        """管理平台接口：能力表 authz.ADMIN_CAPS[feature]，读要 ro 及以上，写要 rw。"""
        if feature not in authz.ADMIN_CAPS:
            raise ValueError(f"unknown admin feature {feature!r}")
        caps = authz.ADMIN_CAPS[feature]
        roles = _ordered(r for r, c in caps.items() if c == "rw" or not write)
        # 范围与 authz.admin_scope 一致：account = 本人；其余按角色，且只在实际持有该角色的授权范围内
        scope = (lambda r: "仅本人") if feature == "account" else (lambda r: SCOPE_NAMES[r])
        parts = [f"{ROLE_NAMES[r]}（{scope(r)}）" for r in roles]
        text = ("可调用：" + "、".join(parts) + "；范围以该角色的实际有效授权为准") if parts else "可调用：无"
        if write:
            text += "。" + _RO_NOTE
        return _extra("admin", roles, text + "。", feature=feature, write=write)

    def station(self, roles=None, write: bool = False) -> dict:
        """看板站点接口：持有该站授权的角色；roles 缺省 = 所有角色。write = 非 GET（中间件对只读账号一律 403）。"""
        roles = _ordered(roles if roles is not None else authz.ROLE_ORDER)
        parts = [f"{ROLE_NAMES[r]}（{SCOPE_NAMES[r]}）" for r in roles]
        text = "可调用：" + "、".join(parts) + "；只能访问自己有权限的站（以实际授权为准）"
        return _extra("station", roles, text + ("。" + _RO_NOTE if write else "") + "。", write=write)

    def platform(self, write: bool = False) -> dict:
        """只限平台管理员（处理函数调 require_platform_admin 的接口，不按能力表）。"""
        text = "可调用：平台管理员（全平台）" + ("。" + _RO_NOTE if write else "") + "。"
        return _extra("platform", ["platform_admin"], text, write=write)

    def login(self, write: bool = False) -> dict:
        """任何已登录账号。"""
        text = "任何已登录账号" + ("。" + _RO_NOTE if write else "") + "。"
        return _extra("login", list(authz.ROLE_ORDER), text, write=write)

    def public(self) -> dict:
        """不需要登录。"""
        return _extra("public", [], "不需要登录。")


perm = _Perm()
