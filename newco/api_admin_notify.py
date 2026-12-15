"""自动化 A 期 N4a：通知渠道（群机器人）接口 + 发送测试。整组由 NOTIFY_CHANNELS=1 打开，默认关（关时 404）。

设计：docs/platform-plan/自动化A期-提醒类.md §6.1、§6.7、§6.8、§8.1；库约束和触发器见 99zz-notify-channels.sql。订阅和发送记录在 N4b。

GET   /api/admin/notify/channels                        渠道列表（分页）
GET   /api/admin/notify/summary                         自动停用的渠道数（只数自己看得到的）
GET   /api/admin/notify/channels/{id}                   一个渠道
POST  /api/admin/notify/channels                        新建（停用状态，要测通才能启用）
PATCH /api/admin/notify/channels/{id}                   改名称、@ 手机号、是否兜底群
POST  /api/admin/notify/channels/{id}/address           换地址 / 加签密钥（同一地址重新提交也算换）：要重测、转停用
POST  /api/admin/notify/channels/{id}/enable|disable    启用 / 停用
POST  /api/admin/notify/channels/{id}/void              一键作废：停用并清空地址和密钥
POST  /api/admin/notify/channels/{id}/test              发送测试（排一条，由 automation 发；api 自己不发任何群消息）
GET   /api/admin/notify/channels/{id}/test/{test_id}    测试结果（前端轮询）

谁能看、能改哪些渠道（_vis 是唯一口径）：平台管理员全部；服务商管理员 = 本服务商的渠道和名下项目的站点渠道；租户管理员、站点管理员 = 自己项目的
站点渠道；运维员只读；巡查员、AI 账号没有这一格（403）。看不到的渠道、项目、服务商一律 404，不透露是否存在。
密钥：api 只有公钥和哈希钥，地址和加签密钥进库前加密，之后读不回来；响应只给末 4 位和「有没有密钥」，参数校验的报错不带回输入，审计不记地址、密钥、手机号全号。
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from psycopg import errors as pg_errors
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field
from starlette.routing import Match

from . import api as A
from . import authz, listing
from . import notify_wire as wire
from .apidoc import T, perm
from .audit import audit
from .errors import ApiError

FEATURE = "notify_channels"
TESTS_PER_MIN = 3
BIG = 2**63 - 1   # 库里的 id 是 bigint，超了在这里就拒
BASE = "/api/admin/notify/channels"


class _Route(APIRoute):
    """开关关着时这组路由当作不存在（404，别的方法也不会变成 405）；校验报错只说哪里不对，不带回输入（缺省会把地址、密钥原样带回）。"""
    def matches(self, scope):
        return super().matches(scope) if authz.notify_channels() else (Match.NONE, {})

    def get_route_handler(self):
        inner = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await inner(request)
            except RequestValidationError as e:
                raise ApiError(422, [{"type": x["type"], "loc": [p if isinstance(p, int) or p in _LOC else "未知字段" for p in x["loc"]],
                                      "msg": x["msg"]} for x in e.errors()], "validation_failed") from None
        return handle


router = APIRouter(route_class=_Route)


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


def _bad(field: str, msg: str) -> ApiError:
    return ApiError(422, [{"loc": ["body", field], "msg": msg, "type": "value_error"}], "validation_failed")


def _doc(write: bool = False, rate: str = "无单独限流（走全局会话鉴权）。") -> dict:
    return {**perm.admin(FEATURE, write), "x-rate-limit": rate}


def _errs(write: bool = False, **extra: str) -> dict:
    out = {403: "没有「通知渠道」这一格或只读（forbidden / readonly_account）", 404: "功能未开启（NOTIFY_CHANNELS），或渠道 / 项目 / 服务商不存在、不在管辖范围"}
    if write:
        out |= {400: "兜底群和一键作废要带 confirm = 渠道名（confirm_required）",
                409: "rev 不是最新或状态已变（state_changed）、通知密钥未配置（not_configured）、前提不满足（conflict）"}
    out |= {int(k[1:]): v for k, v in extra.items()}
    return {k: {"description": v} for k, v in out.items()}


# ---------- 模型 ----------
_EX = {"id": 3, "name": "一厂值班群", "kind": "wecom", "owner_kind": "station", "agent_id": None, "agent_name": None, "station_id": 12,
       "station_name": "一厂空压站", "url_tail": "9f3c", "has_secret": False, "mention_mobiles": ["138****1111"], "is_fallback": False,
       "enabled": True, "verified_at": "2026-12-15T10:00:00+08:00", "fail_streak": 0, "disabled_reason": None,
       "last_sent_at": None, "writable": False, "rev": 2, "updated_at": "2026-12-15T10:01:00+08:00"}
_NEW = {"name": "一厂值班群", "kind": "wecom", "owner_kind": "station", "station_id": 12, "url": "（群机器人的完整地址）", "mention_mobiles": []}
_TEST = {"test_id": 88, "status": "sent", "done": True, "reason": None, "error": None, "verified": True}
Id = Annotated[int, Field(ge=1, le=BIG)]
Mobiles = Annotated[list[Annotated[str, Field(pattern=r"^1[0-9]{10}$")]], Field(max_length=wire.MAX_MOBILES)]
ChannelId = Annotated[int, Path(ge=1, le=BIG, description="渠道 id")]
_REV = "读到的 rev；和库里不一致 409 state_changed"
_CONFIRM = "改兜底群（含停用、换地址）时必填：渠道当前的名称"


class ChannelOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX]})
    id: int = _F("渠道 id")
    name: str = _F("名称")
    kind: Literal["wecom", "dingtalk"] = _F("wecom = 企业微信群机器人；dingtalk = 钉钉自定义机器人")
    owner_kind: Literal["platform", "agent", "station"] = _F("归属：平台 / 服务商 / 项目（站）")
    agent_id: int | None = _F("归属服务商 id（owner_kind = agent）")
    agent_name: str | None = _F("归属服务商名称")
    station_id: int | None = _F("归属项目 id（owner_kind = station）")
    station_name: str | None = _F("归属项目名称")
    url_tail: str | None = _F("机器人地址末 4 位；null = 已作废、没有地址")
    has_secret: bool = _F("有没有加签密钥（钉钉）")
    mention_mobiles: list[str] = _F("严重告警 @ 的手机号；对这个渠道只读的账号只显示前 3 后 4")
    is_fallback: bool = _F("是不是平台兜底群")
    enabled: bool = _F("是否启用")
    verified_at: datetime | None = _F("当前地址最近一次测通的时间；null = 没测通，不能启用")
    fail_streak: int = _F("连续发送失败次数")
    disabled_reason: str | None = _F("自动停用的原因；手工停用为 null")
    last_sent_at: datetime | None = _F("最近一次发出消息的时间（不含测试；发送记录保留 90 天）")
    writable: bool = _F("当前账号能不能改这个渠道")
    rev: int = _F("版本号，写操作要带上")
    updated_at: datetime = _F("最近修改时间")


class ChannelSavedOut(ChannelOut):
    model_config = ConfigDict(json_schema_extra={"examples": [{**_EX, "duplicate_hint": None}]})
    duplicate_hint: str | None = _F("同一个机器人已登记过时的提示（不拒绝）；没有为 null")


class ChannelsOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [_EX], "page": 1, "page_size": 20, "total": 1}]})
    items: list[ChannelOut] = _F("看得到的渠道，新建的在前")
    page: int = _F("页码")
    page_size: int = _F("每页条数")
    total: int = _F("总数")


class SummaryOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"auto_disabled": 1}]})
    auto_disabled: int = _F("看得到的渠道里，因连续发送失败被自动停用、还没处理的个数")


class TestOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_TEST]})
    test_id: int = _F("这次测试的编号")
    status: str = _F("queued 排队 / sending 发送中 / sent 已发出 / failed 失败 / skipped 没发")
    done: bool = _F("有没有最终结果；30 秒还是 false，多半是通知服务没在运行")
    reason: str | None = _F("没发或失败的原因编码，如 url_changed、disabled、send_failed")
    error: str | None = _F("失败说明（已脱敏）")
    verified: bool = _F("渠道当前的地址是否已测通（true 才能启用）")


class ChannelCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [_NEW]})
    name: str = _F("名称，1–60 个字；不能含网址、手机号、密钥", max_length=200)
    kind: Literal["wecom", "dingtalk"] = _F("机器人类型，建好后不能改")
    owner_kind: Literal["platform", "agent", "station"] = _F("归属，建好后不能改")
    agent_id: Id | None = _F("owner_kind = agent 时必填", default=None)
    station_id: Id | None = _F("owner_kind = station 时必填", default=None)
    url: str = _F("机器人完整地址；只写不读", max_length=600)
    secret: str | None = _F("钉钉加签密钥（SEC 开头），钉钉必填，企业微信不填；只写不读", default=None, max_length=200)
    mention_mobiles: Mobiles = _F("严重告警 @ 的手机号，最多 5 个", default=[])
    is_fallback: bool = _F("设为平台兜底群（只有平台渠道能设，全平台一个）", default=False)
    confirm: str | None = _F("设为兜底群时必填：渠道名称", default=None, max_length=200)


class RevBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"rev": 2}]})
    rev: int = _F(_REV)
    confirm: str | None = _F(_CONFIRM, default=None, max_length=200)


class ChannelPatch(RevBody):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"rev": 2, "name": "一厂夜班群"}]})
    name: str | None = _F("新名称；不传 = 不改", default=None, max_length=200)
    mention_mobiles: Mobiles | None = _F("严重告警 @ 的手机号（整个替换）；不传 = 不改", default=None)
    is_fallback: bool | None = _F("设为 / 取消平台兜底群；不传 = 不改", default=None)


class ChannelAddress(RevBody):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"rev": 2, "url": "（群机器人的完整地址）"}]})
    url: str | None = _F("新的机器人地址；只换钉钉加签密钥时可以不传", default=None, max_length=600)
    secret: str | None = _F("钉钉加签密钥；换钉钉地址时必填", default=None, max_length=200)


# 422 的 loc 里能原样出现的片段；其余是请求里带来的键名，可能就是令牌，不回显
_LOC = {"body", "path", "query", "channel_id", "test_id", "page", "page_size", *ChannelCreate.model_fields, *ChannelPatch.model_fields, *ChannelAddress.model_fields}


# ---------- 权限和取数 ----------
def _scopes(c, request, write: bool) -> tuple[authz.AdminScope, authz.AdminScope | None]:
    """→ (能看的范围, 能写的范围)。没有这一格、或要写而只读 → 403。"""
    P = authz.principal(c, request)
    if write:
        P.require_admin_scope(FEATURE, True)
    return P.require_admin_scope(FEATURE), P.admin_scope(FEATURE, True)


def _vis(sc: authz.AdminScope | None, p: str, args: dict) -> str:
    """渠道 c（连着它的站 s）在不在范围内的 SQL 条件。站换了客户，原客户留下的站点渠道不给新客户看。"""
    if sc is None:
        return "FALSE"
    if sc.kind == "platform":
        return "TRUE"
    args[p + "ags"], args[p + "sids"] = list(sc.agent_ids), list(sc.station_ids)
    return (f"(c.owner_kind = 'agent' AND c.agent_id = ANY(%({p}ags)s) OR "
            f"c.owner_kind = 'station' AND c.station_id = ANY(%({p}sids)s) AND s.tenant_id = c.tenant_id)")


FROM = "notify_channel c LEFT JOIN agent a ON a.id = c.agent_id LEFT JOIN station s ON s.id = c.station_id"
COLS = ("c.id, c.name, c.kind, c.owner_kind, c.agent_id, a.name AS agent_name, c.station_id, s.name AS station_name, c.url_tail, "
        "c.secret_enc IS NOT NULL AS has_secret, c.mention_mobiles, c.is_fallback, c.enabled, c.verified_at, c.fail_streak, "
        "c.disabled_reason, c.rev, c.updated_at, (SELECT max(d.sent_at) FROM notify_delivery d "
        "WHERE d.url_hash = c.url_hash AND d.channel_id = c.id AND d.kind <> 'test') AS last_sent_at")
AUTO_DISABLED = "NOT c.enabled AND c.disabled_reason IS NOT NULL"


def _mask(mobiles) -> list[str]:
    return [m[:3] + "****" + m[-4:] for m in mobiles]


def _json(r: dict) -> dict:
    return {**r, "mention_mobiles": r["mention_mobiles"] if r["writable"] else _mask(r["mention_mobiles"])}


def _get(c, scopes, cid: int, *, write: bool = False, rev: int | None = None) -> dict:
    """看不到 → 404；write：看得到但不能改 → 403，并锁住这一行；给了 rev 还要对得上。"""
    args: dict = {"id": cid}
    cond, wr = _vis(scopes[0], "r", args), _vis(scopes[1], "w", args)
    r = c.cursor(row_factory=dict_row).execute(
        f"SELECT {COLS}, {wr} AS writable FROM {FROM} WHERE c.id = %(id)s AND {cond}" + (" FOR UPDATE OF c" if write else ""), args).fetchone()
    if r is None:
        raise ApiError(404, "渠道不存在", "not_found")
    if write and not r["writable"]:
        raise ApiError(403, "对这个渠道只有查看权限", "forbidden")
    if rev is not None and rev != r["rev"]:
        raise ApiError(409, "渠道已被别人改过，请刷新后重试", "state_changed")
    return r


def _confirm(given: str | None, name: str, what: str) -> None:
    if given != name:
        raise ApiError(400, f"{what}，请在 confirm 里填渠道名称确认", "confirm_required")


def _change(c, request, scopes, cid: int, body: RevBody) -> dict:
    """每个写接口的开头：锁行、对 rev、兜底群要确认。"""
    ch = _get(c, scopes, cid, write=True, rev=body.rev)
    if ch["is_fallback"]:
        _confirm(body.confirm, ch["name"], "这是平台兜底群")
    return ch


def _log(c, request, action: str, ch: dict, detail: dict) -> None:
    """审计：渠道名过 redact_free；平台渠道的记录只给平台看。"""
    audit(c, request, f"notify.{action}", "notify_channel", ch["id"], {"name": wire.redact_free(ch["name"]), **detail},
          station_id=ch["station_id"], agent_id=ch["agent_id"], platform_only=ch["owner_kind"] == "platform")


def _save(c, request, scopes, ch: dict, sets: dict, action: str, detail: dict) -> dict:
    """写库（rev + 1）+ 审计，返回最新的渠道。sets 的键都是代码里写死的列名。"""
    try:
        with c.transaction():
            c.execute(f"UPDATE notify_channel SET {', '.join(f'{k} = %({k})s' for k in sets)}, rev = rev + 1, updated_by = %(_u)s, "
                      "updated_at = now() WHERE id = %(_id)s", {**sets, "_u": request.state.user["id"], "_id": ch["id"]})
    except pg_errors.UniqueViolation:
        raise ApiError(409, "已经有平台兜底群了，先取消原来那个", "conflict") from None
    _log(c, request, action, ch, detail)
    return _get(c, scopes, ch["id"])


# ---------- 输入检查 ----------
# redact_free 认不全的写法：不带 https 的域名、用别的符号隔开的手机号
_RE_DOMAIN = re.compile(r"(?i)://|\bwww\.|[a-z0-9-]\.(com|cn|net|org|io|top|cc)(?![a-z0-9])")
_RE_PHONE = re.compile(r"(?<!\d)(?:(?:00)?86[\W_]*)?1[\W_]*[3-9](?:[\W_]*\d){9}(?!\d)")


def _name(raw: str) -> str:
    s = raw.strip()
    if not 1 <= len(s) <= 60 or any(unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp") for ch in s):
        raise _bad("name", "名称要 1–60 个字，不能有换行和不可见字符")
    n = unicodedata.normalize("NFKC", s)
    if wire.redact_free(n) != n or _RE_DOMAIN.search(n) or _RE_PHONE.search(n):
        raise _bad("name", "名称里不能有网址、手机号或机器人密钥（名称会出现在群消息和操作日志里）。请用「一厂值班群」这样的名字，手机号填在「@ 手机号」一栏")
    return s


def _keys() -> tuple[bytes, bytes]:
    """公钥、哈希钥；缺失或不能用 → 409，不说是哪一把、哪里不对。"""
    try:
        pub, hk = wire.load_public_key(), wire.load_hash_key()
        wire.seal(pub, "x", purpose="url")   # 长度对但不是有效公钥的（如全零）在这里报出来
        return pub, hk
    except ValueError:
        raise ApiError(409, "通知密钥未配置，请联系平台管理员", "not_configured") from None


def _resolve(host: str) -> list[str]:
    try:
        return wire._resolve_in_time(host, wire._system_resolve, 3.0)
    except (wire._Late, wire._Busy):
        raise OSError from None


def _sealed(kind: str, url: str | None, secret: str | None, keys) -> dict:
    """检查并加密 → 要写的列。会查 DNS，别在事务里调。"""
    url, secret, out = (url or "").strip(), (secret or "").strip(), {}
    if secret and kind != "dingtalk":
        raise _bad("secret", "企业微信机器人没有加签密钥，请留空")
    if url:
        try:
            canon = wire.check_url(kind, url, resolve=_resolve)
        except (wire.ResolveError, wire.BadAddressError) as e:
            raise ApiError(503, f"{e}，请稍后重试", "service_unavailable") from None
        except wire.WireError as e:
            raise _bad("url", str(e)) from None
        out = {"url_enc": wire.seal(keys[0], canon, purpose="url"), "url_tail": wire.url_tail(canon), "url_hash": wire.url_hash(canon, keys[1])}
    if kind == "dingtalk" and (url or secret):
        if not re.fullmatch(r"SEC[0-9A-Za-z]{16,128}", secret):
            raise _bad("secret", "钉钉机器人要开「加签」，并填 SEC 开头的密钥")
        out["secret_enc"] = wire.seal(keys[0], secret, purpose="secret")
    if not out:
        raise _bad("url", "请填机器人地址")
    return out


def _duplicate_hint(c, scopes, cid: int, url_hash: bytes | None) -> str | None:
    """同一个机器人登记过：看得到的说名字，看不到的只说已在别处登记。"""
    args: dict = {"id": cid, "h": url_hash}
    rows = c.execute(f"SELECT c.name, {_vis(scopes[0], 'r', args)} FROM {FROM} WHERE c.url_hash = %(h)s AND c.id <> %(id)s ORDER BY c.id", args).fetchall()
    if not rows:
        return None
    seen = "、".join(f"「{n}」" for n, ok in rows if ok)
    return (f"这个机器人已登记为渠道{seen}" if seen else "这个机器人已在别处登记") + "；可以继续用，发送频率合并计算"


# ---------- 读 ----------
@router.get(BASE, tags=[T.NOTIFY], response_model=ChannelsOut, summary="通知渠道列表", responses=_errs(), openapi_extra=_doc())
def notify_channels_list(request: Request, params: listing.PageParams = Depends(listing.page_params)):
    """看得到的渠道，新建的在前，页码分页。不返回地址和密钥。"""
    with A.pool.connection() as c:
        scopes, args = _scopes(c, request, False), {}
        cond, wr = _vis(scopes[0], "r", args), _vis(scopes[1], "w", args)
        out = listing.fetch_page(c, cols="c.id", from_sql=FROM, conds=[cond], args=args, keys=(listing.SortKey("c.id", True),), params=params,
                                 row=lambda r: r[0])
        rows = c.cursor(row_factory=dict_row).execute(f"SELECT {COLS}, {wr} AS writable FROM {FROM} WHERE c.id = ANY(%(ids)s) AND {cond} "
                                                      "ORDER BY c.id DESC", {**args, "ids": out["items"]}).fetchall()
        return {**out, "items": [_json(r) for r in rows]}


@router.get("/api/admin/notify/summary", tags=[T.NOTIFY], response_model=SummaryOut, summary="自动停用的渠道数", responses=_errs(), openapi_extra=_doc())
def notify_summary(request: Request):
    """顶栏提示用。只数当前账号看得到的渠道。"""
    with A.pool.connection() as c:
        args: dict = {}
        cond = _vis(_scopes(c, request, False)[0], "r", args)
        return {"auto_disabled": c.execute(f"SELECT count(*) FROM {FROM} WHERE {AUTO_DISABLED} AND {cond}", args).fetchone()[0]}


@router.get(BASE + "/{channel_id}", tags=[T.NOTIFY], response_model=ChannelOut, summary="通知渠道详情", responses=_errs(), openapi_extra=_doc())
def notify_channel_detail(channel_id: ChannelId, request: Request):
    """一个渠道。不返回地址和密钥。"""
    with A.pool.connection() as c:
        return _json(_get(c, _scopes(c, request, False), channel_id))


# ---------- 写 ----------
def _owner(c, sc: authz.AdminScope, b: ChannelCreate) -> dict:
    """新渠道的归属列；自己管不到的服务商、项目按不存在 404。"""
    if (b.agent_id is not None) != (b.owner_kind == "agent") or (b.station_id is not None) != (b.owner_kind == "station"):
        raise _bad("owner_kind", "归属服务商时只填 agent_id，归属项目时只填 station_id，归属平台时都不填")
    if b.owner_kind != "station" and not (sc.kind == "platform" or (b.owner_kind == "agent" and sc.agent_ids)):
        raise ApiError(403, "不能建这种归属的渠道", "forbidden")
    if b.owner_kind == "agent":
        if not (sc.kind == "platform" or b.agent_id in sc.agent_ids) or not c.execute("SELECT 1 FROM agent WHERE id = %s", (b.agent_id,)).fetchone():
            raise ApiError(404, "服务商不存在", "not_found")
        return {"agent_id": b.agent_id}
    if b.owner_kind == "station":
        st = c.execute("SELECT tenant_id FROM station WHERE id = %s", (b.station_id,)).fetchone() if sc.sees_station(b.station_id) else None
        if not st:
            raise ApiError(404, "项目不存在", "not_found")
        return {"station_id": b.station_id, "tenant_id": st[0]}
    return {}


@router.post(BASE, status_code=201, tags=[T.NOTIFY], response_model=ChannelSavedOut, summary="新建通知渠道", openapi_extra=_doc(True),
             responses=_errs(True, _503="机器人官方域名解析失败（service_unavailable）"))
def notify_channel_create(body: ChannelCreate, request: Request):
    """建好是停用状态：先发送测试，测通后再启用。同一个机器人可以登记多次，duplicate_hint 给提示。审计 notify.channel_create。"""
    with A.pool.connection() as c:
        sc = _scopes(c, request, True)[1]
        _owner(c, sc, body)
    keys, name = _keys(), _name(body.name)
    if body.is_fallback:
        if body.owner_kind != "platform":
            raise _bad("is_fallback", "只有平台渠道能设为兜底群")
        _confirm(body.confirm, name, "要设为平台兜底群")
    vals = {"name": name, "kind": body.kind, "owner_kind": body.owner_kind, "mention_mobiles": wire.check_mobiles(body.mention_mobiles),
            "is_fallback": body.is_fallback, **_sealed(body.kind, body.url, body.secret, keys)}
    with A.pool.connection() as c, c.transaction():
        scopes = _scopes(c, request, True)
        vals |= {**_owner(c, scopes[1], body), "created_by": request.state.user["id"], "updated_by": request.state.user["id"]}
        try:
            with c.transaction():
                cid = c.execute(f"INSERT INTO notify_channel ({', '.join(vals)}) VALUES ({', '.join(f'%({k})s' for k in vals)}) RETURNING id", vals).fetchone()[0]
        except pg_errors.UniqueViolation:
            raise ApiError(409, "已经有平台兜底群了，先取消原来那个", "conflict") from None
        ch = _get(c, scopes, cid)
        _log(c, request, "channel_create", ch, {"kind": ch["kind"], "owner_kind": ch["owner_kind"], "url_tail": ch["url_tail"],
                                                "mention_mobiles": _mask(ch["mention_mobiles"]), "is_fallback": ch["is_fallback"]})
        return {**_json(ch), "duplicate_hint": _duplicate_hint(c, scopes, cid, vals["url_hash"])}


@router.patch(BASE + "/{channel_id}", tags=[T.NOTIFY], response_model=ChannelOut, summary="修改通知渠道", responses=_errs(True), openapi_extra=_doc(True))
def notify_channel_update(channel_id: ChannelId, body: ChannelPatch, request: Request):
    """改名称、@ 手机号、是否兜底群；不影响测通和启用状态。兜底群全平台一个，换之前先取消原来的。审计 notify.channel_update。"""
    with A.pool.connection() as c, c.transaction():
        scopes = _scopes(c, request, True)
        ch = _change(c, request, scopes, channel_id, body)
        _keys()
        new = {"name": None if body.name is None else _name(body.name), "is_fallback": body.is_fallback,
               "mention_mobiles": None if body.mention_mobiles is None else wire.check_mobiles(body.mention_mobiles)}
        new = {k: v for k, v in new.items() if v is not None and v != ch[k]}
        if not new:
            return _json(ch)
        if new.get("is_fallback"):
            if ch["owner_kind"] != "platform":
                raise _bad("is_fallback", "只有平台渠道能设为兜底群")
            _confirm(body.confirm, ch["name"], "要设为平台兜底群")
        safe = {k: _mask(v) if k == "mention_mobiles" else v for k, v in new.items()}
        return _json(_save(c, request, scopes, ch, new, "channel_update", {"after": safe}))


@router.post(BASE + "/{channel_id}/address", tags=[T.NOTIFY], response_model=ChannelSavedOut, summary="更换机器人地址或密钥", openapi_extra=_doc(True),
             responses=_errs(True, _503="机器人官方域名解析失败（service_unavailable）"))
def notify_channel_address(channel_id: ChannelId, body: ChannelAddress, request: Request):
    """换地址、只换钉钉加签密钥，或把同一地址重新提交：测通作废、渠道转停用（库触发器保证），要重新测试再启用。作废过的渠道也从这里填新地址。
    连续失败次数和自动停用原因一并清零（那是旧机器人的）。
    审计 notify.channel_address，只记末 4 位。"""
    with A.pool.connection() as c, c.transaction():
        kind = _change(c, request, _scopes(c, request, True), channel_id, body)["kind"]
    sets = _sealed(kind, body.url, body.secret, _keys())
    with A.pool.connection() as c, c.transaction():
        scopes = _scopes(c, request, True)
        ch = _change(c, request, scopes, channel_id, body)
        if "url_enc" not in sets and ch["url_tail"] is None:
            raise ApiError(409, "渠道已作废，请先填新地址", "conflict")
        out = _save(c, request, scopes, ch, {**sets, "fail_streak": 0, "disabled_reason": None}, "channel_address",
                    {"url_changed": "url_enc" in sets, "url_tail": sets.get("url_tail", ch["url_tail"]), "secret_changed": "secret_enc" in sets})
        hint = _duplicate_hint(c, scopes, channel_id, sets["url_hash"]) if "url_hash" in sets else None
        return {**_json(out), "duplicate_hint": hint}


@router.post(BASE + "/{channel_id}/enable", tags=[T.NOTIFY], response_model=ChannelOut, summary="启用通知渠道", responses=_errs(True), openapi_extra=_doc(True))
def notify_channel_enable(channel_id: ChannelId, body: RevBody, request: Request):
    """当前地址测通过才能启用，否则 409。连续失败次数和自动停用原因在这里清零。审计 notify.channel_enable。"""
    with A.pool.connection() as c, c.transaction():
        scopes = _scopes(c, request, True)
        ch = _change(c, request, scopes, channel_id, body)
        _keys()
        if ch["url_tail"] is None:
            raise ApiError(409, "渠道已作废，请先填新地址", "conflict")
        if ch["verified_at"] is None:
            raise ApiError(409, "还没测通，请先发送测试", "conflict")
        if ch["enabled"]:
            raise ApiError(409, "渠道已经是启用状态", "state_changed")
        return _json(_save(c, request, scopes, ch, {"enabled": True, "fail_streak": 0, "disabled_reason": None}, "channel_enable",
                           {"was_auto_disabled": ch["disabled_reason"] is not None}))


@router.post(BASE + "/{channel_id}/disable", tags=[T.NOTIFY], response_model=ChannelOut, summary="停用通知渠道", responses=_errs(True), openapi_extra=_doc(True))
def notify_channel_disable(channel_id: ChannelId, body: RevBody, request: Request):
    """停用后不再往这个群发告警；地址和测通状态保留，可以直接再启用。通知密钥没配好也能停用。审计 notify.channel_disable。"""
    with A.pool.connection() as c, c.transaction():
        scopes = _scopes(c, request, True)
        ch = _change(c, request, scopes, channel_id, body)
        if not ch["enabled"]:
            raise ApiError(409, "渠道已经是停用状态", "state_changed")
        return _json(_save(c, request, scopes, ch, {"enabled": False, "disabled_reason": None}, "channel_disable", {}))


@router.post(BASE + "/{channel_id}/void", tags=[T.NOTIFY], response_model=ChannelOut, summary="一键作废机器人地址", responses=_errs(True), openapi_extra=_doc(True))
def notify_channel_void(channel_id: ChannelId, body: RevBody, request: Request):
    """地址泄漏时用：停用并清空地址和密钥，confirm 填渠道名称。之后要先填新地址、重新测通才能启用。群里的旧机器人要自己到群里删除。通知密钥没配好也能作废。审计 notify.channel_void。"""
    with A.pool.connection() as c, c.transaction():
        scopes = _scopes(c, request, True)
        ch = _change(c, request, scopes, channel_id, body)
        _confirm(body.confirm, ch["name"], "作废会清空机器人地址和密钥")
        if ch["url_tail"] is None:
            raise ApiError(409, "渠道已经作废", "state_changed")
        return _json(_save(c, request, scopes, ch, {"enabled": False, "url_enc": None, "url_tail": None, "url_hash": None, "secret_enc": None,
                                                    "disabled_reason": None}, "channel_void", {"old_url_tail": ch["url_tail"]}))


def _test_json(c, cid: int, test_id: int) -> dict:
    r = c.execute("SELECT d.status, d.reason, d.error, c.verified_at IS NOT NULL FROM notify_delivery d JOIN notify_channel c ON c.id = d.channel_id "
                  "WHERE d.id = %s AND d.channel_id = %s AND d.kind = 'test'", (test_id, cid)).fetchone()
    if r is None:
        raise ApiError(404, "没有这次测试", "not_found")
    return {"test_id": test_id, "status": r[0], "done": r[0] in ("sent", "failed", "skipped"), "reason": r[1],
            "error": None if r[2] is None else wire.redact(r[2]), "verified": r[3]}


@router.post(BASE + "/{channel_id}/test", status_code=202, tags=[T.NOTIFY], response_model=TestOut, summary="发送测试消息",
             openapi_extra=_doc(True, f"每个渠道 60 秒内最多 {TESTS_PER_MIN} 次，超了 429。"),
             responses=_errs(True, _429="这个渠道测试太频繁（rate_limited），等 Retry-After 秒"))
def notify_channel_test(channel_id: ChannelId, request: Request):
    """排一条测试消息，由通知服务发到群里（正文固定，接口不能指定内容）；再用返回的 test_id 查结果。审计 notify.channel_test。"""
    with A.pool.connection() as c, c.transaction():
        ch = _get(c, _scopes(c, request, True), channel_id, write=True)   # 锁住渠道行：并发的测试排队数次数
        _keys()
        if ch["url_tail"] is None:
            raise ApiError(409, "渠道已作废，请先填新地址", "conflict")
        n, wait = c.execute("SELECT count(*), ceil(extract(epoch FROM min(created_at) + interval '60 seconds' - now()))::int FROM notify_delivery "
                            "WHERE channel_id = %s AND kind = 'test' AND created_at > now() - interval '60 seconds'", (channel_id,)).fetchone()
        if n >= TESTS_PER_MIN:
            wait = max(1, wait)
            raise ApiError(429, f"每个渠道每分钟最多测试 {TESTS_PER_MIN} 次，请稍后再试", "rate_limited",
                           headers={"Retry-After": str(wait)}, extra={"retry_after_s": wait})
        test_id = c.execute("SELECT notify_request_test(%s, %s)", (channel_id, request.state.user["id"])).fetchone()[0]
        _log(c, request, "channel_test", ch, {"test_id": test_id})
        return _test_json(c, channel_id, test_id)


@router.get(BASE + "/{channel_id}/test/{test_id}", tags=[T.NOTIFY], response_model=TestOut, summary="查测试结果", responses=_errs(), openapi_extra=_doc())
def notify_channel_test_result(channel_id: ChannelId, test_id: Annotated[int, Path(ge=1, le=BIG, description="发送测试返回的 test_id")], request: Request):
    """每秒轮询一次即可；30 秒还没有结果，提示「通知服务没在运行」。"""
    with A.pool.connection() as c:
        _get(c, _scopes(c, request, False), channel_id)
        return _test_json(c, channel_id, test_id)
