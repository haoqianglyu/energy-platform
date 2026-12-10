"""经销商贴牌（P1-17，规划 3.7 第一步：登录后换牌）。表 agent_brand（99zp），校验在 brand.py。

GET    /api/brand                                         当前账号该看到的品牌（经销商的，或平台缺省）
GET    /api/brand/logo/{agent_id}/{kind}                  logo / 图标图片（PNG，带 ETag、缓存头）
GET    /api/admin/agents/{agent_id}/brand                 品牌设置（管理平台）
PATCH  /api/admin/agents/{agent_id}/brand                 改名称、副标题、客服联系方式；平台另可改开通、「技术支持：刻度云」
PUT    /api/admin/agents/{agent_id}/brand/images/{kind}   上传一张图（JSON 里放 base64）
DELETE /api/admin/agents/{agent_id}/brand/images/{kind}   删掉一张图

谁看到谁的牌子（规划 3.7）：平台管理员始终是平台缺省；直营项目缺省；账号所属项目的代理商开通了贴牌（且代理商没停用）就用经销商的。
一个账号跨两家代理商时按当前选中的项目（station_id，同看板各接口）；不给时按看板缺省选中的那个项目（api.current_station 同一套），
只有名下还没有项目的代理商管理员按自己的代理商（预览用）。station_id 不存在和无权返回同样的 403（固定文案）。
权限：能力表「品牌」（平台可写；代理商管理员只能读写自己的，别家 403；客户侧 403）。开通 / 关闭（enabled）和是否显示
「技术支持：刻度云」（show_powered_by）只给平台改（决策记录 2026-12-10 P1-17 第 1 条）；代理商整表提交时带了这两个字段但值没变，
从请求里去掉、照常保存，值变了才 403（整个请求不生效）。代理商停用时其客户看到缺省品牌，品牌数据不清，重新启用原样恢复（第 2 条）。
每次修改记操作日志（brand.*，内部类，不进客户可见的操作日志）；图片只记哈希、字节数和宽高，不记内容。默认都不开通，现有页面不变。
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import api as A
from . import api_settings, authz
from . import brand as B
from .apidoc import T, perm
from .audit import audit
from .errors import ApiError

router = APIRouter()
FEATURE = "brand"
RATE = "无单独限流（走全局会话鉴权）。"
Kind = Literal["logo_light", "logo_dark", "icon"]
AgentId = Annotated[int, Path(description="代理商 id")]
KindPath = Annotated[Kind, Path(description="logo_light 浅色底 logo / logo_dark 深色底 logo / icon 方形图标")]
TEXT_KEYS = tuple(B.TEXT_FIELDS)


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


def _doc(write: bool = False) -> dict:
    return {**perm.admin(FEATURE, write), "x-rate-limit": RATE}


def _errs(*extra: tuple[int, str]) -> dict:
    out = {401: {"description": "未登录或会话过期"},
           403: {"description": "客户侧账号（forbidden）；代理商管理员访问别家代理商（out_of_scope）"},
           404: {"description": "代理商不存在（只有平台管理员会看到 404）"}}
    for code, d in extra:   # 同一个状态码的说明拼在后面，不替换掉公共那句
        out[code] = {"description": f"{out[code]['description']}；{d}" if code in out else d}
    return out


# ---------- 模型 ----------
_SUPPORT = {"name": "王经理", "phone": "0510-8888 0000", "email": "service@example.com", "hours": "工作日 9:00–18:00"}
_IMG = {"sha256": "9f2c" + "0" * 60, "bytes": 18234, "width": 480, "height": 120,
        "url": "/api/brand/logo/3/logo_light?v=9f2c000000000000"}
_BRAND = {"source": "agent", "name": "无锡某节能", "tagline": "空压站节能服务", "logo_light_url": _IMG["url"],
          "logo_dark_url": None, "icon_url": None, "support": _SUPPORT, "show_powered_by": True}
_ADMIN = {"agent_id": 3, "agent_name": "无锡示范代理", "is_direct": False, "configured": True, "enabled": True,
          "brand_name": "无锡某节能", "tagline": "空压站节能服务", "support": _SUPPORT, "show_powered_by": True,
          "images": {"logo_light": _IMG, "logo_dark": None, "icon": None}, "updated_at": "2026-12-10T10:00:00+08:00",
          "updated_by": "platform-admin", "can_set_enabled": True, "can_set_powered_by": True}


class BrandSupportOut(BaseModel):
    name: str | None = _F("客服联系人")
    phone: str | None = _F("客服电话")
    email: str | None = _F("客服邮箱")
    hours: str | None = _F("服务时间")


class CurrentBrandOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_BRAND]})
    source: Literal["agent", "default"] = _F("agent = 经销商贴牌；default = 平台缺省（没开通、直营、平台管理员）")
    name: str = _F("显示的品牌名称")
    tagline: str | None = _F("副标题")
    logo_light_url: str | None = _F("浅色底 logo 地址（带 ?v= 内容版本，可长期缓存）；null = 用前端内置的平台 logo")
    logo_dark_url: str | None = _F("深色底 logo 地址；null = 没传（前端退回浅色底那张或内置 logo）")
    icon_url: str | None = _F("方形图标地址；null = 没传")
    support: BrandSupportOut = _F("客服联系方式：经销商的；缺省品牌时是平台设置里的服务联系方式")
    show_powered_by: bool = _F("是否显示「技术支持：刻度云」；缺省品牌时恒为 false（本来就是刻度云）")


class BrandImageOut(BaseModel):
    sha256: str = _F("内容 SHA-256（十六进制）")
    bytes: int = _F("字节数")
    width: int | None = _F("宽（像素）")
    height: int | None = _F("高（像素）")
    url: str = _F("图片地址（带内容版本）")


class BrandImagesOut(BaseModel):
    logo_light: BrandImageOut | None = _F("浅色底 logo；null = 没传")
    logo_dark: BrandImageOut | None = _F("深色底 logo；null = 没传")
    icon: BrandImageOut | None = _F("方形图标；null = 没传")


class AgentBrandOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_ADMIN]})
    agent_id: int = _F("代理商 id")
    agent_name: str = _F("代理商名称")
    is_direct: bool = _F("是不是直营（直营项目始终用平台品牌，不能设置贴牌）")
    configured: bool = _F("是否已经保存过品牌设置（false 时下面都是缺省值）")
    enabled: bool = _F("是否已开通贴牌（只有平台管理员能改）")
    brand_name: str = _F(f"品牌名称（最多 {B.TEXT_FIELDS['brand_name'][1]} 字；开通前必须填）")
    tagline: str | None = _F("副标题（最多 40 字）")
    support: BrandSupportOut = _F("客服联系方式（联系人 40 字、电话 20 位、邮箱 100 字、服务时间 40 字）")
    show_powered_by: bool = _F("是否显示「技术支持：刻度云」（缺省 true，只有平台管理员能改）")
    images: BrandImagesOut = _F("三张图的摘要（不含内容）")
    updated_at: datetime | None = _F("最后修改时间")
    updated_by: str | None = _F("最后修改人登录名")
    can_set_enabled: bool = _F("当前账号能否开通 / 关闭")
    can_set_powered_by: bool = _F("当前账号能否改「技术支持：刻度云」")


class AgentBrandPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [
        {"brand_name": "无锡某节能", "tagline": "空压站节能服务", "support_phone": "0510-8888 0000", "enabled": True}]})
    brand_name: str | None = _F("品牌名称，1–20 字；空串 = 清空（已开通时不能清空）", default=None, max_length=200)
    tagline: str | None = _F("副标题，最多 40 字；空串 / null = 清空", default=None, max_length=200)
    support_name: str | None = _F("客服联系人，最多 40 字", default=None, max_length=200)
    support_phone: str | None = _F("客服电话，最多 20 位，只能是数字、+、- 和空格", default=None, max_length=200)
    support_email: str | None = _F("客服邮箱，最多 100 字", default=None, max_length=200)
    support_hours: str | None = _F("服务时间，最多 40 字", default=None, max_length=200)
    enabled: StrictBool | None = _F("开通 / 关闭贴牌（只有平台管理员能改；代理商带了但值没变时忽略）", default=None)
    show_powered_by: StrictBool | None = _F("是否显示「技术支持：刻度云」（只有平台管理员能改；代理商带了但值没变时忽略）", default=None)


class BrandImageBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"png_base64": "iVBORw0KGgoAAAANSUhEUgAA…"}]})
    png_base64: str = _F(f"PNG 文件内容的标准 base64（不带 data: 前缀）。{B.LIMITS_TEXT}", min_length=1,
                         max_length=(B.MAX_BYTES + 2) // 3 * 4 + 16)


# ---------- 读库 ----------
def _img_cols(k: str) -> str:
    return f"encode(sha256(b.{k}), 'hex'), octet_length(b.{k}), substring(b.{k} from 1 for 24)"


ROW_SQL = ("SELECT b.enabled, b.brand_name, b.tagline, b.support_name, b.support_phone, b.support_email, b.support_hours, "
           "b.show_powered_by, b.updated_at, u.login, " + ", ".join(_img_cols(k) for k in B.KINDS) +
           " FROM agent_brand b JOIN agent a ON a.id = b.agent_id LEFT JOIN users u ON u.id = b.updated_by WHERE b.agent_id = %s")
DEFAULT_ROW = (False, "", None, None, None, None, None, True, None, None) + (None,) * 9


def _col(kind: str) -> str:
    """路径里的种类 → 列名。路由已按 Literal 校验过，这里再按白名单取一次（拼进 SQL 的只有这三个名字）。"""
    return {k: k for k in B.KINDS}[kind]


def _support(r) -> dict:
    return {"name": r[3], "phone": r[4], "email": r[5], "hours": r[6]}


def _images(agent_id: int, r) -> dict:
    out = {}
    for i, k in enumerate(B.KINDS):
        sha, size, head = r[10 + 3 * i: 13 + 3 * i]
        wh = B.header_size(bytes(head)) if head is not None else None
        out[k] = None if sha is None else {"sha256": sha, "bytes": size, "width": wh[0] if wh else None,
                                           "height": wh[1] if wh else None, "url": B.logo_url(agent_id, k, sha)}
    return out


def _agent(c, P: authz.Principal, agent_id: int, write: bool = False) -> tuple:
    """能力表「品牌」→ 代理商管理员只能是自己的（别家一律 403，不暴露是否存在）→ 代理商存在（平台 404）。返回 (id, name, is_direct)。"""
    sc = P.require_admin_scope(FEATURE, write)
    if sc.kind != "platform" and agent_id not in sc.agent_ids:
        raise ApiError(403, "只能看 / 改自己代理商的品牌设置", "out_of_scope")
    r = c.execute("SELECT id, name, is_direct FROM agent WHERE id = %s", (agent_id,)).fetchone()
    if r is None:
        raise ApiError(404, f"代理商 {agent_id} 不存在", "not_found")
    return r


def _detail(c, P: authz.Principal, ag: tuple) -> dict:
    r = c.execute(ROW_SQL, (ag[0],)).fetchone()
    row = r or DEFAULT_ROW
    return {"agent_id": ag[0], "agent_name": ag[1], "is_direct": ag[2], "configured": r is not None, "enabled": row[0],
            "brand_name": row[1], "tagline": row[2], "support": _support(row), "show_powered_by": row[7],
            "images": _images(ag[0], row), "updated_at": row[8], "updated_by": row[9],
            "can_set_enabled": P.is_platform_admin and not P.readonly, "can_set_powered_by": P.is_platform_admin and not P.readonly}


def _default(c) -> dict:
    sup = api_settings._load(c)
    return {"source": "default", "name": B.DEFAULT_NAME, "tagline": B.DEFAULT_TAGLINE, "logo_light_url": None,
            "logo_dark_url": None, "icon_url": None, "show_powered_by": False,
            "support": {k: (sup.get(f"support.{k}", {}).get("value") or None) for k in ("name", "phone", "email", "hours")}}


STATION_DENIED = "station_id 不在你的可见范围"
LIVE = "b.enabled AND a.status = 'active' AND NOT a.is_direct"   # 开通了、代理商没停用、不是直营


def _which_agent(request: Request, station_id: str | None) -> int | None:
    """这个账号该看哪家代理商的牌子；None = 平台缺省。站点解析和越权判断同看板（api.current_station）。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
    if P.is_platform_admin:
        return None
    if station_id is None and not P.stations:   # 看不到任何项目：名下还没项目的代理商管理员看自己的牌子（预览），其他人缺省
        return min(P.agent_ids) if P.agent_ids else None
    try:   # 给了 = 按它；没给 = 看板缺省选中的项目（同一套逻辑，决策第 4 条）
        st = A.current_station(request, station_id, None)
    except HTTPException as e:   # 不存在和无权：同一个状态码、错误码和文案（看板那边文案不同，能据此判断站是否存在）
        if e.status_code in (403, 404):
            raise ApiError(403, STATION_DENIED, "out_of_scope") from None
        raise
    with A.pool.connection() as c:
        return c.execute("SELECT agent_id FROM station WHERE id = %s", (st["id"],)).fetchone()[0]


# ---------- 看板：当前品牌 ----------
@router.get("/api/brand", tags=[T.BRAND], response_model=CurrentBrandOut, summary="当前账号看到的品牌",
            responses={401: {"description": "未登录或会话过期"},
                       403: {"description": "station_id 不在你的可见范围（out_of_scope；不存在的项目也是这一句，不暴露是否存在）"}},
            openapi_extra={**perm.login(), "x-rate-limit": RATE})
def brand_get(request: Request,
              station_id: str | None = Query(None, max_length=64, description="当前选中的项目（站 id 或站码），同看板各接口；"
                                             "不给时：代理商管理员按自己的代理商，其他账号按看板缺省选中的项目")):
    """登录后取当前账号该看到的品牌。平台管理员始终是平台缺省；直营项目缺省；项目所属代理商开通了贴牌（且代理商没停用）时返回经销商的
    名称、副标题、logo 地址、客服联系方式和是否显示「技术支持：刻度云」，否则返回缺省（客服是平台设置里的服务联系方式）。
    一个账号跨两家代理商时按 station_id。logo 地址带内容版本，换图后地址就变。"""
    aid = _which_agent(request, station_id)
    with A.pool.connection() as c:
        r = None if aid is None else c.execute(f"{ROW_SQL} AND {LIVE}", (aid,)).fetchone()
        if r is None:
            return _default(c)
    imgs = _images(aid, r)
    return {"source": "agent", "name": r[1], "tagline": r[2], "support": _support(r), "show_powered_by": r[7],
            **{f"{k}_url": (imgs[k] or {}).get("url") for k in B.KINDS}}


@router.get("/api/brand/logo/{agent_id}/{kind}", tags=[T.BRAND], summary="品牌图片（PNG）", response_class=Response,
            responses={200: {"description": "PNG 图片。响应头 ETag = 内容哈希；带 ?v= 且等于当前版本时 Cache-Control: private, max-age=31536000, "
                                            "immutable（有意：地址里带内容版本，换图就换地址；只进浏览器私有缓存），否则 private, no-cache（每次用 If-None-Match 协商）；X-Content-Type-Options: nosniff",
                             "content": {"image/png": {"schema": {"type": "string", "format": "binary", "description": "PNG 文件"},
                                                       "example": "<PNG 二进制>"}}},
                       304: {"description": "If-None-Match 和当前 ETag 一致，图没变"},
                       401: {"description": "未登录或会话过期"},
                       403: {"description": "看不到这家代理商的牌子（out_of_scope；不暴露代理商是否存在）"},
                       404: {"description": "这张图没传（平台管理员另有：代理商不存在）"}},
            openapi_extra={"x-permission": {"kind": "login", "roles": list(authz.ROLE_ORDER),
                                            "text": "已登录，且是：平台管理员；该代理商的代理商管理员（没开通也能看，预览用）；"
                                                    "或能看到该代理商名下项目、且贴牌已开通的账号。"},
                           "x-rate-limit": RATE})
def brand_logo(agent_id: AgentId, kind: KindPath, request: Request,
               v: str | None = Query(None, max_length=64, description="内容版本（/api/brand 给的地址里带着）；等于当前版本时长期缓存")):
    """取一张品牌图片。Content-Type 固定 image/png（上传时已按文件内容校验过）。"""
    col = _col(kind)
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        r = c.execute(f"SELECT encode(sha256(b.{col}), 'hex'), {LIVE} FROM agent_brand b JOIN agent a ON a.id = b.agent_id "
                      "WHERE b.agent_id = %s", (agent_id,)).fetchone()
        ok = P.is_platform_admin or agent_id in P.agent_ids or bool(
            r and r[1] and P.stations and c.execute("SELECT 1 FROM station WHERE agent_id = %s AND id = ANY(%s) LIMIT 1",
                                                    (agent_id, list(P.stations))).fetchone())
        if not ok:
            raise ApiError(403, "看不到这家代理商的牌子", "out_of_scope")
        if r is None or r[0] is None:
            raise ApiError(404, "这张图没传", "not_found")
        sha = r[0]
        etag = f'"{sha[:32]}"'
        headers = {"ETag": etag, "X-Content-Type-Options": "nosniff",
                   "Cache-Control": "private, max-age=31536000, immutable" if v == B.version(sha) else "private, no-cache"}
        inm = {x.strip().removeprefix("W/") for x in (request.headers.get("if-none-match") or "").split(",")}
        if etag in inm:
            return Response(status_code=304, headers=headers)
        data = c.execute(f"SELECT {col} FROM agent_brand WHERE agent_id = %s", (agent_id,)).fetchone()
    if data is None or data[0] is None:   # 两次查询之间刚被删掉
        raise ApiError(404, "这张图没传", "not_found")
    return Response(bytes(data[0]), media_type="image/png", headers=headers)


# ---------- 管理平台：品牌设置 ----------
@router.get("/api/admin/agents/{agent_id}/brand", tags=[T.AGENTS], response_model=AgentBrandOut, summary="品牌设置",
            responses=_errs(), openapi_extra=_doc())
def agent_brand_get(agent_id: AgentId, request: Request):
    """一家代理商的贴牌设置（没保存过时给缺省值，configured = false）。图片只给摘要和地址，不给内容。"""
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        return _detail(c, P, _agent(c, P, agent_id))


def _invalid(e: B.BrandInvalid) -> ApiError:
    return ApiError(422, str(e), "brand_invalid")


def _clean(body: AgentBrandPatch, given: set) -> dict:
    try:
        clean = {k: B.clean_text(k, getattr(body, k)) for k in TEXT_KEYS if k in given}
    except B.BrandInvalid as e:
        raise _invalid(e) from None
    if "brand_name" in clean:
        clean["brand_name"] = clean["brand_name"] or ""
    for k in ("enabled", "show_powered_by"):
        if k in given:
            if getattr(body, k) is None:
                raise ApiError(422, f"{k}: 不能为 null", "brand_invalid")
            clean[k] = getattr(body, k)
    return clean


BRAND_LOCK = 7204   # pg_advisory_xact_lock(7204, agent_id)：同一家代理商的品牌写排队（先拿锁再读旧值，审计的 before 不会错；
#                     第一次保存时还没有行，行锁锁不住）。命名空间同 api_admin_energy_write.AREA_LOCK（7203）


def _no_direct(agent: tuple) -> None:
    if agent[2]:
        raise ApiError(409, "直营项目始终用平台品牌，不能设置贴牌", "conflict")


def _lock(c, agent_id: int) -> None:
    c.execute("SELECT pg_advisory_xact_lock(%s, %s)", (BRAND_LOCK, agent_id))


def _write(c, agent_id: int, values: dict, user_id: int, exists: bool) -> None:
    """有行 UPDATE、没有行 INSERT（只在真有改动时建行，什么都没改的请求不留空行）。列名只来自 TEXT_KEYS / 开关 / 三个图片列。"""
    if exists:
        c.execute(f"UPDATE agent_brand SET {', '.join(f'{k} = %s' for k in values)}, updated_at = now(), updated_by = %s "
                  "WHERE agent_id = %s", (*values.values(), user_id, agent_id))
    else:
        c.execute(f"INSERT INTO agent_brand (agent_id, {', '.join(values)}, updated_by) VALUES (%s, {', '.join(['%s'] * len(values))}, %s)",
                  (agent_id, *values.values(), user_id))


@router.patch("/api/admin/agents/{agent_id}/brand", tags=[T.AGENTS], response_model=AgentBrandOut, summary="修改品牌设置",
              responses=_errs((403, "代理商管理员要改 enabled / show_powered_by 的值（forbidden；带了但值没变不算）"),
                              (409, "直营代理商不能设置贴牌（conflict）"),
                              (422, "文字超长、电话 / 邮箱格式不对、带控制字符，或开通时没有品牌名称（brand_invalid）")),
              openapi_extra=_doc(True))
def agent_brand_patch(agent_id: AgentId, body: AgentBrandPatch, request: Request):
    """只改给了的字段；文字字段空串 / null = 清空。enabled、show_powered_by 只有平台管理员能改：代理商带了但值和现在一样时忽略这两项、
    其余照常保存（设置页整表提交不被误拦）；值不一样 → 整个请求 403，什么都不改。
    开通时必须已有品牌名称。审计：开通 / 关闭单独记 brand.enable / brand.disable，其余改动记 brand.update（before / after，只记变了的）。"""
    given = body.model_fields_set
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        ag = _agent(c, P, agent_id, write=True)   # 权限、可见范围先于请求体内容校验
        _no_direct(ag)
        clean = _clean(body, given)
        if clean:
            with c.transaction():
                _lock(c, agent_id)
                cur = c.execute("SELECT enabled, brand_name, tagline, support_name, support_phone, support_email, support_hours, "
                                "show_powered_by FROM agent_brand WHERE agent_id = %s", (agent_id,)).fetchone()
                old = dict(zip(("enabled", *TEXT_KEYS, "show_powered_by"), cur or DEFAULT_ROW[:8]))
                changed = {k: v for k, v in clean.items() if old[k] != v}
                if not P.is_platform_admin and changed.keys() & PLATFORM_ONLY:   # 值没变的已在上一行去掉（整表提交不误拦）
                    raise ApiError(403, "开通 / 关闭贴牌和「技术支持：刻度云」只有平台管理员能改", "forbidden")
                if changed.get("enabled", old["enabled"]) and not changed.get("brand_name", old["brand_name"]):
                    raise ApiError(422, "开通贴牌要先填品牌名称（已开通时不能清空名称）", "brand_invalid")
                if changed:
                    _write(c, agent_id, changed, P.user["id"], cur is not None)
                    if "enabled" in changed:
                        audit(c, request, "brand." + ("enable" if changed["enabled"] else "disable"), "agent", agent_id,
                              {"agent": ag[1], "brand_name": changed.get("brand_name", old["brand_name"])}, agent_id=agent_id, principal=P)
                    rest = [k for k in changed if k != "enabled"]
                    if rest:
                        audit(c, request, "brand.update", "agent", agent_id,
                              {"agent": ag[1], "before": {k: old[k] for k in rest}, "after": {k: changed[k] for k in rest}},
                              agent_id=agent_id, principal=P)
        return _detail(c, P, ag)


PLATFORM_ONLY = {"enabled", "show_powered_by"}
_IMG_ERRS = _errs((409, "直营代理商不能设置贴牌（conflict）"))


@router.put("/api/admin/agents/{agent_id}/brand/images/{kind}", tags=[T.AGENTS], response_model=AgentBrandOut,
            summary="上传品牌图片", openapi_extra=_doc(True),
            responses={**_IMG_ERRS, 422: {"description": "不是合法的 base64 / PNG，超过 256 KB，或尺寸不在范围（brand_invalid）"}})
def agent_brand_image_put(agent_id: AgentId, kind: KindPath, body: BrandImageBody, request: Request):
    """上传（替换）一张图。请求体是 JSON（全站写接口只收 JSON），图放在 png_base64 里。限值：PNG，单张不超过 256 KB；
    logo（浅色底 / 深色底）宽 32–1600、高 16–800 像素；图标必须是正方形，边长 32–1024 像素（同 newco/brand.py 的 LIMITS_TEXT）。
    按文件内容判断格式（PNG 签名、IHDR、逐块 CRC、IEND 后不许有多余字节），不看文件名和类型。审计 brand.image_set：
    种类、新图的 sha256 / 字节数 / 宽高、旧图的 sha256 / 字节数，不记图片内容。和现在这张一样时不改、不记日志。"""
    col = _col(kind)
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        ag = _agent(c, P, agent_id, write=True)   # 权限、可见范围先于图片校验
        _no_direct(ag)
        try:
            data, info = B.check_image(col, body.png_base64)
        except B.BrandInvalid as e:
            raise _invalid(e) from None
        with c.transaction():
            _lock(c, agent_id)
            old = c.execute(f"SELECT encode(sha256({col}), 'hex'), octet_length({col}) FROM agent_brand WHERE agent_id = %s",
                            (agent_id,)).fetchone()
            if old is None or old[0] != info.sha256:
                _write(c, agent_id, {col: data}, P.user["id"], old is not None)
                old = old or (None, None)
                audit(c, request, "brand.image_set", "agent", agent_id,
                      {"agent": ag[1], "kind": col, "sha256": info.sha256, "bytes": info.size, "width": info.width,
                       "height": info.height, "before": {"sha256": old[0], "bytes": old[1]} if old[0] else None},
                      agent_id=agent_id, principal=P)
        return _detail(c, P, ag)


@router.delete("/api/admin/agents/{agent_id}/brand/images/{kind}", tags=[T.AGENTS], response_model=AgentBrandOut,
               summary="删除品牌图片", responses=_IMG_ERRS, openapi_extra=_doc(True))
def agent_brand_image_delete(agent_id: AgentId, kind: KindPath, request: Request):
    """删掉一张图（列置空）。本来就没有时照常返回、不记日志。审计 brand.image_delete：种类、被删图的 sha256 / 字节数。"""
    col = _col(kind)
    with A.pool.connection() as c:
        P = authz.principal(c, request)
        ag = _agent(c, P, agent_id, write=True)
        _no_direct(ag)
        with c.transaction():
            _lock(c, agent_id)
            old = c.execute(f"SELECT encode(sha256({col}), 'hex'), octet_length({col}) FROM agent_brand WHERE agent_id = %s",
                            (agent_id,)).fetchone()
            if old and old[0]:
                _write(c, agent_id, {col: None}, P.user["id"], True)
                audit(c, request, "brand.image_delete", "agent", agent_id,
                      {"agent": ag[1], "kind": col, "before": {"sha256": old[0], "bytes": old[1]}}, agent_id=agent_id, principal=P)
        return _detail(c, P, ag)
