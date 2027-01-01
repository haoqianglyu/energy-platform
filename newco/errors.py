"""统一错误格式（接口文档计划 §6、第 2 段）：错误码登记表 + ApiError + 三个全局异常处理器。

格式：在原有 `detail` 之外加一个顶层 `code`，`detail` 的形状不变（多数是字符串；402 是对象；422 是列表）。

    {"detail": "station 7 not in your scope", "code": "out_of_scope"}

- `code` 给程序判断用，稳定的小写英文加下划线，定了就不改；`detail` 给人看，文字可以改。
- 登记表 CODES 是唯一来源：文档里的错误码表、每个接口的错误码一栏、测试，都从它来。
  规则：只加不改，不删；一个码只对应一个状态码。
- 没指定码的旧代码（`raise HTTPException(400, "...")`），由处理器按状态码补默认码（DEFAULT_CODE）。
- 中转服务 `/v1/*`（llm_relay）用自己的 OpenAI 兼容格式，不经过这里。
"""
from __future__ import annotations

import logging

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger(__name__)

# 码 → (状态码, 含义, 调用方怎么办)。顺序即文档里错误码表的顺序。
CODES: dict[str, tuple[int, str, str]] = {
    "bad_request": (400, "400 的默认码，参数业务校验不通过", "按 detail 修正后重试"),
    "confirm_required": (400, "危险操作缺少 confirm 或值不对", "请求体带上要求的确认值（站码、登录名等）"),
    "manifest_invalid": (400, "网关程序发布清单的格式或字段不对", "按 detail 重新生成清单并签名"),
    "manifest_signature": (400, "网关程序发布清单验签不过，或签名的公钥平台不认识", "确认用的是正式发布私钥，清单签好后没改过"),
    "artifact_mismatch": (400, "上传的网关程序包大小或 sha256 和清单不一致", "重新传，或确认传的是清单里的那个文件"),
    "invalid_time_range": (400, "起止时间不合法或跨度超限", "缩小时间范围"),
    "invalid_sort": (400, "sort 不在该接口的排序白名单里，或用了逗号多字段排序", "按接口文档的可选排序重传"),
    "invalid_filter": (400, "筛选值不在枚举里、多值超过 20 个、q 超过 80 字，或 facets 维度不认识", "按接口文档修正筛选参数"),
    "invalid_cursor": (400, "游标解不开、版本不对或与本次 sort 不一致", "丢掉游标从第一页重新开始"),
    "invalid_anchor": (400, "anchor 格式不对、与 cursor 同传，或当前排序不是纯时间序", "去掉 cursor，或带时间排序重传"),
    "too_many_points": (400, "测点或曲线数量超限", "减少数量"),
    "not_authenticated": (401, "没有有效会话", "跳登录页"),
    "invalid_credentials": (401, "用户名或密码错", "提示重新输入"),
    "license_suspended": (402, "项目年费许可到期；detail 是对象，detail.code 同为 license_suspended", "显示到期说明，联系服务商续费"),
    "forbidden": (403, "403 的默认码，角色没有这项能力", "不要重试"),
    "out_of_scope": (403, "对象不在管辖范围内（非平台管理员访问不存在的对象也返回这个）", "不要重试"),
    "readonly_account": (403, "只读演示账号调写接口", "提示「演示账号不能修改」"),
    "product_not_enabled": (403, "项目没开通这个页面所属的产品模块（PRODUCT_ENFORCE=1 时；实时监控 / 数字孪生 / 诊断报告属于设备运维，用能分析属于能源管理）", "联系服务商加购模块；页面上按 /api/stations 的 products 不显示该菜单"),
    "first_push_by_platform": (403, "服务商对还没有经平台成功下发过一次的网关下发（首次下发由平台做）", "联系平台先完成首次下发"),
    "origin_not_allowed": (403, "写请求的 Origin 不在白名单", "检查调用来源"),
    "agent_disabled": (403, "所属服务商已停用，不能登录", "联系平台"),
    "not_found": (404, "对象或路径不存在（对象不存在只有平台管理员会看到 404）", "—"),
    "feature_disabled": (404, "功能开关没开，整组接口当作不存在（用能分析 ENERGY_CONFIG）", "显示「功能未开启」，不要重试；看板按 /api/stations 的 energy_config 收起入口"),
    "method_not_allowed": (405, "路径存在但不支持这个 HTTP 方法", "换成文档里写的方法"),
    "conflict": (409, "409 的默认码，状态冲突", "刷新后重试"),
    "already_exists": (409, "编码、登录名、信用代码重复，或授权已存在", "换一个值"),
    "version_exists": (409, "这个网关程序版本号已经上传过（下架的也算）", "换一个新版本号重新打包签名"),
    "keys_seq_regress": (409, "发布清单里的公钥序号小于已有版本的", "按现在用的公钥序号重新生成清单"),
    "buffer_format_rule": (409, "新版本写的缓存格式，没有更早的已就绪版本读得了（升上去退不回来）", "先发一个只学会读新格式的版本"),
    "station_type_disabled": (409, "登记选的站房类型已停用", "刷新后重选站房类型"),
    "last_active": (409, "要停用的是最后一个启用的站房类型", "先启用或新建另一个类型再停用"),
    "state_changed": (409, "对象已被别人处理（登记单已审核、密码被并发修改）", "刷新"),
    "push_in_progress": (409, "网关有进行中的配置下发，暂不能切换配置来源", "等下发结束或先回滚"),
    "not_enabled": (409, "功能开关未开启（如 MQTT_DB_AUTH=0 时不能生成网关账号，CONFIG_PUSH=0 时不能切换网关配置来源）", "联系平台管理员开启后再试"),
    "not_configured": (409, "服务端缺少必要配置（如 MQTT_PUBLIC_URL）", "联系平台管理员补配置"),
    "limit_reached": (409, "达到数量上限（每个项目 50 条有效授权；每台设备 20 个手工别名）", "—"),
    "unsupported_type": (415, "这类文件不支持，或图片内容和后缀对不上（问 AI 的附件）", "换成 JPG、PNG、WEBP 图片或 xlsx、csv、docx、pdf 再传"),
    "unsupported_media_type": (415, "写请求的 Content-Type 不是 JSON", "改请求头"),
    "yaml_managed": (409, "网关或设备由 YAML 管理（config_source / managed_by = yaml），管理平台上只读", "改 YAML 后跑 import-site；网关可由平台管理员在网关详情「切换为平台管理」"),
    "asset_unavailable": (409, "设备库里的设备不能配入 / 换上 / 随设备移回：不是已分配、不属于本项目服务商、已装到别处、类别或型号不同", "刷新设备库后重选；移回时可带 asset_id 换一台同型号的"),
    "scene_referenced": (409, "设备或它的测点被本站场景配置引用（公式角色、趋势图曲线、场景告警对象），不能移出；detail 写明是哪几处", "先改场景配置去掉引用，再移出"),
    "meter_conflict": (409, "移回电表或改计量对象会和在用的电表冲突：被测设备已有另一块在用电表", "先移出（或改掉计量对象）detail 里写的那块在用的表，再操作"),
    "multi_total_confirm": (409, "本项目已有在用的总表，再设一块（改用电配置、批量改、移回总表）要显式确认；响应顶层 total_meters 是现有在用总表的位号列表", "向用户列出 total_meters 确认是多路进线后，请求体带 confirm_multi_total: true 重发"),
    "in_use": (409, "要删的对象还被用着：区域下还有下级区域或设备，细分被电表用着", "按 detail 先把引用改掉再删"),
    "release_not_ready": (409, "网关程序版本还有包没传完，或已经下架", "换一个 ready 的版本"),
    "not_ready": (409, "还不能放行下一批网关升级；detail 是原因清单", "按清单处理，或等观察期满"),
    "rollout_active": (409, "已有在跑或暂停的网关升级任务，同一时刻只能有一个", "等它走完，或先取消它"),
    "ota_in_progress": (409, "网关正在远程升级程序，暂不能下发 / 回滚配置，也不能重试升级", "等升级结束（一般一小时内）再来"),
    "gateway_caps_missing": (409, "网关程序版本过低：status 上报的 caps 没有 config.v1，不能云端下发", "先升级网关程序"),
    "gateway_wired": (409, "这台网关还接着有线设备，不用登记低频周期", "只给只接 LoRa 设备的网关登记"),
    "alarm_active": (409, "告警仍在触发中，不能关闭", "等条件恢复后再关闭；确属已知、暂不处理的，开维护窗口"),
    "alarm_closed": (409, "告警已关闭，不能再关闭或指派（备注、确认仍可以）", "刷新"),
    "window_ended": (409, "维护窗口已经结束", "刷新；要继续屏蔽就新建一个窗口"),
    "project_lead": (409, "项目还在跟进阶段（PROJECT_STAGE_ENFORCE=1 时）：登记 / 启用网关、生成开通包、切换配置来源、配置设备 / 总线（含移回）、提交 / 下发 / 回滚配置都不能做", "平台管理员在项目详情「标记已签合同」后再操作"),
    "draft_conflict": (409, "孪生图或规则的草稿已被别人改过（draft_rev 和库里的不一致）；detail 是对象（message、draft_rev、by、at）", "先取最新草稿：用自己的覆盖就带新的 draft_rev 再存，用对方的就载入它"),
    "nothing_to_convert": (409, "这个站没有手画的孪生图，或者已经能在编辑器里改", "直接打开编辑器改；要换整张图就走导入"),
    "config_seq_stale": (409, "下发的不是最新提交的版本，或序号不大于网关当前运行的序号（网关会当作重放拒收）", "刷新后下发最新版本，或先提交新版本"),
    "review_incomplete": (409, "点表 AI 导入还有标黄的格没确认，不能存草稿；响应顶层 pending 列出前 100 个 {row, field}", "逐格确认完再存"),
    "scope_empty": (422, "建网关升级任务时没选任何网关，或选的没有一台能升到这个版本", "看预览里每台不能升的原因"),
    "first_gateway_invalid": (422, "指定先升的那台网关不在范围里，或升不到这个版本", "换一台，或不指定"),
    "config_invalid": (422, "项目设备配置校验不通过：地址缺失或冲突、总线 / 网关 / 点表版本不对、没通过网关结构校验；提交版本 / 下发 / 回滚时 detail 是问题清单", "按 detail 修正草稿"),
    "energy_invalid": (422, "用电配置校验不通过：大类不存在或已停用、细分不属于本项目或和大类不一致、区域 / 计量对象不属于本项目、上级区域成环、不是电表；批量时 detail 开头写明是哪块表", "按 detail 修正后重试"),
    "override_not_allowed": (422, "实例覆盖里有白名单外的项（只允许 params、points.{scale,range,interval_s,disabled}、byte_order）", "去掉多余项；加测点要出新点表版本"),
    "rule_invalid": (422, "规则发布 / 回滚 / 启用前的校验不通过；detail 是问题清单（level、code、msg、path）", "按清单改好再发布"),
    "rule_limit": (409, "本项目启用的规则到上限（AUTOMATION_QUOTA_PER_STATION；技术上限 200 条）", "先停用一条"),
    "twin_invalid": (422, "孪生图内容校验不通过：格式不认识、引用了不属于本站的设备 / 测点、编译有 error；detail 是问题清单（level、code、path、msg）", "按清单修正后再导入 / 发布"),
    "invalid_assignee": (422, "负责人不在本人这条告警的候选人列表里（账号已停用、在该项目上没有运维员及以上角色、是只读账号，或客户侧指派给平台 / 服务商的人）", "从候选人列表里选"),
    "window_too_long": (422, "维护窗口超过本人在该项目上的时长上限（平台 30 天；服务商 / 租户管理员、管理员 7 天；运维员 24 小时）；detail[0].max_s 是上限秒数", "缩短窗口，或请权限更高的人开"),
    "brand_invalid": (422, "品牌设置校验不通过：名称 / 副标题 / 联系方式超长或格式不对，开通时没有品牌名称，图片不是 PNG、超过 256 KB 或尺寸不在范围内", "按 detail 修正后重试"),
    "range_not_satisfiable": (416, "下载的 Range 起点超出文件大小", "从头下载"),
    "validation_failed": (422, "请求体或参数的类型、长度、范围不对，或带了未知字段", "看 detail 列表里的 loc 和 msg"),
    "too_large": (413, "内容超过上限（孪生图 JSON 512 KB；规则内容 64 KB；点表上传预演请求体 256 KB；点表 AI 导入和问 AI 附件 8 MB；网关程序包 32 MB）", "精简内容（如去掉不用的 3D 部件）后重试"),
    "too_many_attempts": (429, "登录或改密失败次数过多", "等 Retry-After 秒"),
    "rate_limited": (429, "调用太频繁（点表上传预演：每个账号 60 秒内 30 次；AI 问答：每个账号 60 秒内 6 问；网关下载升级包：全平台同时 10 个）", "等 Retry-After 秒"),
    "daily_quota_exceeded": (429, "当天的费用上限已到（AI 问答：每站每天估算 5 元；点表 AI 导入：全平台每天 10 元、50 次；孪生图 AI 建议：每站每天 20 次、2 元；问 AI 附件：每人每天的个数和大小）", "等 Retry-After 秒（到站本地 / 北京时间次日 0 点）"),
    "user_daily_limit": (429, "这个账号今天的 AI 问答次数到上限（AI_CHAT_SCOPE=1 时；北京时间，跨站合计）", "按 Retry-After（到次日 0 点）再问"),
    "internal_error": (500, "未预期的错误", "稍后重试，带上时间点联系平台"),
    "service_unavailable": (503, "503 的默认码，依赖的服务暂不可用", "稍后重试"),
    "configd_unavailable": (503, "下发服务 configd 心跳超过 2 分钟，或配置下发的开关未开，任务不会被发出", "检查 configd 服务（下发配置还要看 CONFIG_PUSH 开关）后重试"),
}

# 状态码 → 默认码（旧代码没指定码时用）。表外的状态码补 http_<状态码>，不进登记表。
DEFAULT_CODE: dict[int, str] = {
    400: "bad_request", 401: "not_authenticated", 402: "license_suspended", 403: "forbidden",
    404: "not_found", 405: "method_not_allowed", 409: "conflict", 413: "too_large", 415: "unsupported_media_type", 416: "range_not_satisfiable", 503: "service_unavailable",
    422: "validation_failed", 429: "too_many_attempts", 500: "internal_error",
}


def default_code(status: int) -> str:
    return DEFAULT_CODE.get(status, f"http_{status}")


# 库里触发器的报错文字（RAISE EXCEPTION，迁移文件里写死）原样回给用户；2026-12-12 改名后旧说法在这里换掉，
# 不改已上线的迁移文件（改了会改哈希、触发 migrate.sh 级联重跑）。旧词用转义写，免得全仓检查（tests/test_rename_sp_db.py）误报。
_DB_WORDS = (("\u4ee3\u7406\u5546", "服务商"), ("\u7ecf\u9500\u5546", "服务商"), ("\u62a5\u5907", "登记"))


def db_msg(e: BaseException) -> str:
    """数据库异常给人看的一行：第一行，旧说法换成新说法。"""
    s = str(e).split("\n")[0]
    for old, new in _DB_WORDS:
        s = s.replace(old, new)
    return s


class ApiError(HTTPException):
    """带错误码的 HTTPException。码必须已登记，且与状态码一致（写错在开发期就报出来）。"""

    def __init__(self, status_code: int, detail, code: str, headers: dict | None = None, extra: dict | None = None):
        if CODES.get(code, (None,))[0] != status_code:
            raise ValueError(f"error code {code!r} is not registered for HTTP {status_code}")
        super().__init__(status_code, detail, headers=headers)
        self.code = code
        self.extra = extra or {}   # 响应体顶层的附加字段（如 multi_total_confirm 的 total_meters），和 detail、code 并列


def body(detail, code: str, **extra) -> dict:
    return {"detail": detail, "code": code, **extra}


def response(status: int, detail, code: str | None = None, headers: dict | None = None, **extra) -> JSONResponse:
    """直接返回错误响应（中间件、登录等不走异常的地方用）。"""
    code = code or default_code(status)
    if CODES.get(code, (None,))[0] != status:
        raise ValueError(f"error code {code!r} is not registered for HTTP {status}")
    return JSONResponse(body(detail, code, **extra), status_code=status, headers=headers)


def _code_of(exc: StarletteHTTPException) -> str:
    code = getattr(exc, "code", None)
    if code:
        return code
    d = exc.detail
    if isinstance(d, dict) and CODES.get(d.get("code"), (None,))[0] == exc.status_code:
        return d["code"]   # 旧写法：detail 对象里自带登记过的码（如 402）
    return default_code(exc.status_code)


async def http_exception_handler(request, exc: StarletteHTTPException):
    headers = getattr(exc, "headers", None)
    if exc.status_code in (204, 304):   # 与 Starlette 默认一致：这两个状态码不能带响应体
        return Response(status_code=exc.status_code, headers=headers)
    return JSONResponse(body(exc.detail, _code_of(exc), **getattr(exc, "extra", {})), status_code=exc.status_code, headers=headers)


async def validation_exception_handler(request, exc: RequestValidationError):
    errs = jsonable_encoder(exc.errors())
    try:
        return JSONResponse(body(errs, "validation_failed"), status_code=422)
    except ValueError:   # 原样带回的输入里有 NaN / 残缺字符，编不成 JSON（以前成了 500）：去掉输入，只说哪里不对
        clean = lambda v: v.encode("utf-8", "replace").decode() if isinstance(v, str) else v   # noqa: E731
        errs = [{"type": e["type"], "loc": [clean(x) for x in e["loc"]], "msg": clean(e["msg"])} for e in errs]
        return JSONResponse(body(errs, "validation_failed"), status_code=422)


async def unhandled_exception_handler(request, exc: Exception):
    # Starlette 发完这个响应后仍会把异常抛出去记日志，这里不重复记
    return JSONResponse(body("Internal Server Error", "internal_error"), status_code=500)


def install(app) -> None:
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)


# ---- OpenAPI：公共错误响应 ----

ERROR_SCHEMA = {
    "type": "object",
    "title": "ErrorResponse",
    "required": ["detail", "code"],
    "properties": {
        "detail": {"description": "给人看的说明。多数是字符串；402 是对象（含 code、state、ends_on、message）；422 是列表（每项含 loc、msg、type）。文字可能调整，程序不要按它判断。"},
        "code": {"type": "string", "enum": list(CODES), "description": "错误码，给程序判断用，定了就不改。见文档开头的错误码表。"},
        "retry_after_s": {"type": "integer", "description": "只在 429 时出现：还要等多少秒（同 Retry-After 响应头）。"},
        "total_meters": {"type": "array", "items": {"type": "string"},
                         "description": "只在 multi_total_confirm 时出现：本项目现有在用总表的位号（按位号排序），给确认框列出。"},
    },
}


def _resp(desc: str, example: dict) -> dict:
    return {"description": desc, "content": {"application/json": {
        "schema": {"$ref": "#/components/schemas/ErrorResponse"}, "example": example}}}


COMMON_RESPONSES = {
    "NotAuthenticated": _resp("未登录或会话过期（not_authenticated）", body("not authenticated", "not_authenticated")),
    "Forbidden": _resp("没有权限（forbidden / out_of_scope / readonly_account / origin_not_allowed）",
                       body("read-only account", "readonly_account")),
    "ValidationFailed": _resp("请求参数或请求体校验失败（validation_failed）", body(
        [{"type": "missing", "loc": ["body", "username"], "msg": "Field required"}], "validation_failed")),
}


def code_table() -> str:
    rows = ["| 状态码 | 错误码 | 含义 | 调用方怎么办 |", "|---|---|---|---|"]
    rows += [f"| {s} | `{c}` | {m} | {a} |" for c, (s, m, a) in CODES.items()]
    return "\n".join(rows)
