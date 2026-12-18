"""P2-28a 点表 AI 导入：上传、任务列表、详情、取消（规划 4.11）。开关 PROFILE_AI_IMPORT，默认关（关时 404）。只收文件、建任务；
抽取（P2-28b）、AI 整理（P2-29）在 agent；逐格确认（P2-30a-1）、存草稿（P2-30a-2）在本文件末尾。只给平台管理员（问题 26，服务端查）；依次查开关 → 平台身份
（这两步在 _GatedRoute 里，先于参数和请求体校验：关时畸形请求也是 404，和合并前没有这些路由一样）→ 参数 → 文件 → 条数和费用，
没过的不建行、不记审计。审计 model.import_upload / model.import_cancel 只给平台看（platform_only），不记文件内容。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.routing import APIRoute
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictStr
from starlette.concurrency import run_in_threadpool

from . import api as A
from . import authz, import_cards, listing, pollplan
from . import profile_checks as PC
from . import profile_import as PI
from .apidoc import T, perm
from .audit import audit
from .errors import ApiError



def _gate_only(request: Request) -> None:
    with A.pool.connection() as c:
        authz.principal(c, request).require_platform_admin("点表 AI 导入目前只给平台管理员")


class _GatedRoute(APIRoute):
    """开关和平台身份在 FastAPI 解析参数、请求体之前查：关时一律 404，非平台账号 403；上传也不会先读 8 MB 的请求体。"""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def gated(request: Request):
            if not PI.enabled():
                raise ApiError(404, "点表 AI 导入未开启", "not_found")
            await run_in_threadpool(_gate_only, request)
            if request.method == "POST" and request.scope["path"] != BASE:   # Caddy 没给 /api/* 设上限：JSON 体解析前限 256 KB（上传另限 8 MB）
                request._body = await _read_body(request, 256 * 1024, "请求体超过 256 KB")
            return await handler(request)
        return gated


router = APIRouter(route_class=_GatedRoute)
BASE = "/api/admin/profile-imports"
TZ = ZoneInfo("Asia/Shanghai")   # 全平台每天合计按北京时间的自然日
IMPORT_LOCK = 7207   # pg_advisory_xact_lock(7207, 0)：建任务排队，全平台每天的上限不会被并发冲破（命名空间同 api_ai.CHAT_LOCK 7206）
MB = PI.MAX_BYTES // 1024 // 1024
ImportId = Annotated[int, Path(description="导入任务 id")]
COLS = ("id", "model_id", "variant_id", "filename", "mime", "size", "sha256", "scope", "status", "tokens", "cost_cny",
        "duration_s", "error", "profile_id", "created_by", "created_at", "started_at", "finished_at")
DETAIL_COLS = (*COLS, "extracted", "result", "review")
Status = Literal["uploaded", "running", "need_review", "saved", "failed", "cancelled"]


def _doc(write: bool = False, rate: str = "无单独限流（走全局会话鉴权）。") -> dict:
    return {**perm.platform(write), "x-rate-limit": rate}


def _errs(*extra: tuple[int, str]) -> dict:
    return {401: {"description": "未登录或会话过期"}, 403: {"description": "不是平台管理员（AI 导入目前只给平台用），或只读账号写"},
            404: {"description": "功能未开启（PROFILE_AI_IMPORT），或任务 / 型号不存在"}, **{c: {"description": d} for c, d in extra}}


def _bad(field: str, msg: str, where: str = "query") -> ApiError:
    return ApiError(422, [{"loc": [where, field], "msg": msg, "type": "value_error"}], "validation_failed")


_EX = {"id": 31, "model_id": 7, "variant_id": 9, "filename": "XX电表通讯协议.pdf", "mime": "application/pdf", "size": 482113,
       "sha256": "9f2c" + "0" * 60, "scope": "第 12-15 页", "status": "uploaded", "tokens": 0, "cost_cny": 0.0, "duration_s": None,
       "error": None, "profile_id": None, "created_by": 1, "created_at": "2026-12-11T10:00:00+08:00", "started_at": None, "finished_at": None}


class ProfileImportOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX]})
    id: int = Field(description="任务 id")
    model_id: int = Field(description="导给哪个型号")
    variant_id: int = Field(description="导给型号的哪个点表用法")
    filename: str = Field(description="上传时的文件名（去掉了路径）")
    mime: str = Field(description="文件类型（按扩展名和文件头核对后的规范值）")
    size: int = Field(description="文件字节数")
    sha256: str = Field(description="文件 sha256（十六进制）")
    scope: str | None = Field(description="用户圈的页码范围或工作表")
    status: Status = Field(description="uploaded 已上传 / running 处理中 / need_review 等人确认 / saved 已存成草稿 / failed / cancelled 已取消")
    tokens: int = Field(description="已花 token")
    cost_cny: float = Field(description="估算费用（元）")
    duration_s: float | None = Field(description="处理用时（秒）")
    error: str | None = Field(description="failed 时的原因（固定说明）")
    profile_id: int | None = Field(description="存成的点表草稿版本")
    created_by: int | None = Field(description="上传人（users.id）")
    created_at: datetime = Field(description="上传时间")
    started_at: datetime | None = Field(description="开始处理的时间")
    finished_at: datetime | None = Field(description="结束时间（存草稿、失败、取消）")


class ProfileImportDetailOut(ProfileImportOut):
    extracted: list[dict] | dict | None = Field(description="抽出来的文字块，带位置（P2-28b 起有）")
    result: list[dict] | dict | None = Field(description="AI 整理出的点表，每格带把握程度和出处（P2-29 起有）")
    review: list[dict] | dict | None = Field(description="人确认和修改了哪些格（P2-30 起有）")


class ProfileImportsOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [_EX], "page": 1, "page_size": 20, "total": 1}]})
    items: list[ProfileImportOut] = Field(description="按上传时间倒序")
    page: int = Field(description="页码")
    page_size: int = Field(description="每页条数")
    total: int = Field(description="符合筛选条件的总数")


class ImportCancelBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"confirm": True}]})
    confirm: Literal[True] = Field(description="必须为 true")


# ---------- 上传 ----------
UPLOAD_RATE = (f"文件 ≤ {MB} MB，超了 413 too_large。每天（北京时间）全平台合计：已花的 + 没结束的任务（含处理中被取消、agent 还没记下实际费用的）"
               "按单次上限预占 + 这一次的单次上限，超过每天上限，或当天已传满条数上限，就 429 daily_quota_exceeded：等处理中的任务结束就放得下时提示稍后再试（Retry-After ≤ 60 秒，多占的额度任务结束后自动退回），否则提示明天再传（Retry-After 到北京时间次日 0 点）；"
               "上限在 config/agent.yaml 的 profile_import 段（每次 2 元、每天 10 元、每天 50 次）。")


async def _read_body(request: Request, cap: int = PI.MAX_BYTES, what: str = f"文件超过 {MB} MB") -> bytes:
    cl = request.headers.get("content-length") or "0"
    size = int(cl) if cl.isdigit() else 0
    buf = bytearray()
    if size <= cap:
        async for chunk in request.stream():
            buf += chunk
            if len(buf) > cap:
                break
    if size > cap or len(buf) > cap:
        raise ApiError(413, what, "too_large")
    return bytes(buf)


def _create(request: Request, model_id: int, variant_id: int, filename: str, scope: str | None, data: bytes) -> dict:
    with A.pool.connection() as c, c.transaction():
        m = c.execute("SELECT m.status, v.status FROM device_model m LEFT JOIN model_variant v ON v.id = %s AND v.model_id = m.id "
                      "WHERE m.id = %s", (variant_id, model_id)).fetchone()
        if not m:
            raise ApiError(404, "型号不存在", "not_found")
        if m[1] is None or "retired" in m:
            raise _bad("variant_id", "这个型号下没有这个点表用法，或型号 / 用法已停用")
        try:
            mime = PI.check_file(filename, data)
        except ValueError as e:
            raise _bad("file", str(e), "body") from None
        cap = PI.caps()
        c.execute("SELECT pg_advisory_xact_lock(%s, 0)", (IMPORT_LOCK,))
        # 按事务开始时间（= 本行 created_at 的 DEFAULT now()）定当天，和入库的日期一致；跨零点排队等锁也不会两头都不算。
        # 只算 [当天 0 点, 次日 0 点)：零点前开始、等锁时别人已插了次日的行，那些不算进这一天。
        # READ COMMITTED 下拿锁后的求和是新快照，看得到前一单已提交的行。昨晚建、跨零点还在处理的任务不算进今天（最多差一单的单次上限，接受）
        now = c.execute("SELECT now()").fetchone()[0].astimezone(TZ)
        day0 = datetime.combine(now.date(), time(0), TZ)
        # spent = 当天已记下的实际花费；held = 没结束的任务按单次上限多占的部分（任务结束、agent 记下实际费用后自动退回）
        spent, held, n = c.execute(f"SELECT coalesce(sum(cost_cny), 0), coalesce(sum(CASE WHEN {PI.HELD_SQL} "
                                   "THEN greatest(cost_cny, %s) - cost_cny ELSE 0 END), 0), count(*) "
                                   "FROM profile_import WHERE agent_id IS NULL AND created_at >= %s AND created_at < %s",
                                   (cap["run_cap_cny"], day0, day0 + timedelta(days=1))).fetchone()
        spent, held = float(spent), float(held)
        if n >= cap["daily_max_uploads"] or spent + held + cap["run_cap_cny"] > cap["daily_cap_cny"] + 1e-9:
            to_tomorrow = max(1, int((day0 + timedelta(days=1) - now).total_seconds()) + 1)
            if n >= cap["daily_max_uploads"]:
                msg, wait = f"点表 AI 导入今天已传 {n} 次（全平台每天最多 {cap['daily_max_uploads']:g} 次），明天再传", to_tomorrow
            elif held > 0 and spent + cap["run_cap_cny"] <= cap["daily_cap_cny"] + 1e-9:
                # 等处理中的任务结束、多占的退回后还放得下这一单：让人稍后再试，不是明天
                msg, wait = (f"点表 AI 导入今日额度已用 {spent:.2f} 元，另有 {held:.2f} 元在处理中，稍后再试"
                             f"（全平台每天 {cap['daily_cap_cny']:g} 元；任务结束后多占的额度自动退回）"), min(60, to_tomorrow)
            else:
                msg, wait = (f"点表 AI 导入今日额度已用 {spent:.2f} 元"
                             + (f"，另有 {held:.2f} 元在处理中" if held > 0 else "")
                             + f"（全平台每天 {cap['daily_cap_cny']:g} 元），明天再传"), to_tomorrow
            raise ApiError(429, msg, "daily_quota_exceeded", headers={"Retry-After": str(wait)}, extra={"retry_after_s": wait})
        r = c.execute("INSERT INTO profile_import (model_id, variant_id, agent_id, created_by, filename, mime, size, sha256, scope) "
                      f"VALUES (%s, %s, NULL, %s, %s, %s, %s, %s, %s) RETURNING {', '.join(COLS)}",
                      (model_id, variant_id, request.state.user["id"], filename, mime, len(data), hashlib.sha256(data).hexdigest(),
                       scope)).fetchone()
        out = dict(zip(COLS, r))
        c.execute("INSERT INTO profile_import_file (import_id, content) VALUES (%s, %s)", (out["id"], data))
        c.execute("SELECT pg_notify(%s, %s)", (PI.CHANNEL, str(out["id"])))   # 提交时才发出（P2-28b 的 agent 线程 LISTEN）
        audit(c, request, "model.import_upload", "profile_import", out["id"],
              {"model_id": model_id, "variant_id": variant_id, **{k: out[k] for k in ("filename", "mime", "size", "sha256", "scope")}},
              platform_only=True)
    return out


@router.post(BASE, status_code=201, tags=[T.MODELS], response_model=ProfileImportOut, summary="点表 AI 导入：上传文件",
             responses=_errs((413, f"文件超过 {MB} MB（too_large）"), (415, "Content-Type 不是 application/octet-stream 或 JSON"),
                             (422, "没带 confirm=true、文件名不合规、用法不属于该型号或已停用，或文件不收（类型不在白名单、带宏、"
                                   "内容和扩展名对不上、空文件）（validation_failed）"), (429, "当天全平台的费用或条数上限（daily_quota_exceeded）")),
             openapi_extra={**_doc(True, UPLOAD_RATE), "requestBody": {"required": True, "content": {
                 "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}})
async def import_upload(request: Request, model_id: Annotated[int, Query(ge=1, description="导给哪个型号")],
                        variant_id: Annotated[int, Query(ge=1, description="型号下的哪个点表用法（要属于该型号、未停用）")],
                        filename: Annotated[str, Query(max_length=300, description="原文件名，按扩展名定类型：xlsx / csv / docx / pdf")],
                        confirm: Annotated[bool, Query(description="必须为 true：用户已勾选「文件内容会发给大模型服务（百炼）整理」")] = False,
                        scope: Annotated[str | None, Query(max_length=200, description="只看哪几页或哪个工作表（原样保存），可不传")] = None):
    """请求体就是文件原始字节（Content-Type: application/octet-stream），不用 multipart。只收 xlsx、csv、docx、文字版 pdf，≤ 8 MB；
    带宏的、旧版 xls / doc、加密的 Office 文件（含 zip 里条目加密的）、zip 条目超过 5000 个的、内容和扩展名对不上的都不收。建一行任务（uploaded）并存原始文件，等 agent 处理（P2-28b 起）。
    审计 `model.import_upload`（不记文件内容）。"""
    if not confirm:
        raise _bad("confirm", "要先确认「文件内容会发给大模型服务整理」（confirm=true）")
    try:
        name = PI.clean_filename(filename)
    except ValueError as e:
        raise _bad("filename", str(e)) from None
    data = await _read_body(request)
    return await run_in_threadpool(_create, request, model_id, variant_id, name, (scope or "").strip() or None, data)


# ---------- 列表、详情、取消 ----------
@router.get(BASE, tags=[T.MODELS], response_model=ProfileImportsOut, summary="点表 AI 导入：任务列表", responses=_errs(), openapi_extra=_doc())
def import_list(request: Request, status: Annotated[Status | None, Query(description="按状态筛选")] = None,
                model_id: Annotated[int | None, Query(ge=1, description="按型号筛选")] = None,
                params: listing.PageParams = Depends(listing.page_params)):
    """全平台的导入任务（平台管理员都能看），按上传时间倒序；不带抽取 / 整理结果，要看用详情。"""
    with A.pool.connection() as c:
        where = "WHERE (%(s)s::text IS NULL OR status = %(s)s) AND (%(m)s::bigint IS NULL OR model_id = %(m)s)"
        args = {"s": status, "m": model_id, "lim": params.page_size, "off": params.offset}
        total = c.execute(f"SELECT count(*) FROM profile_import {where}", args).fetchone()[0]
        rows = c.execute(f"SELECT {', '.join(COLS)} FROM profile_import {where} ORDER BY created_at DESC, id DESC "
                         "LIMIT %(lim)s OFFSET %(off)s", args).fetchall()
        return {"items": [dict(zip(COLS, r)) for r in rows], "page": params.page, "page_size": params.page_size, "total": total}


@router.get(BASE + "/{import_id}", tags=[T.MODELS], response_model=ProfileImportDetailOut, summary="点表 AI 导入：任务详情",
            responses=_errs(), openapi_extra=_doc())
def import_detail(import_id: ImportId, request: Request):
    """一个导入任务，带抽取出的文字块、AI 整理结果和人工确认记录（不带原始文件）。"""
    with A.pool.connection() as c:
        r = c.execute(f"SELECT {', '.join(DETAIL_COLS)} FROM profile_import WHERE id = %s", (import_id,)).fetchone()
        if not r:
            raise ApiError(404, "导入任务不存在", "not_found")
        d = dict(zip(DETAIL_COLS, r))
        for x in (d["result"] or {}).get("calls") or [] if isinstance(d["result"], dict) else []:
            x.pop("out", None)   # 模型原话只留在库里排查用
        return d


@router.post(BASE + "/{import_id}/cancel", tags=[T.MODELS], response_model=ProfileImportOut, summary="点表 AI 导入：取消任务",
             responses=_errs((409, "任务已存成草稿、已失败或已取消（conflict）"), (422, "没带 confirm: true（validation_failed）")),
             openapi_extra=_doc(True))
def import_cancel(import_id: ImportId, body: ImportCancelBody, request: Request):
    """取消还没存成草稿的任务（已上传、处理中、等人确认）→ cancelled。agent 写回结果时按状态条件更新，取消后不会被覆盖；
    处理中取消的，费用照旧按单次上限预占，直到 agent 记下实际费用（约定见 newco/profile_import.py 的 HELD_SQL）。审计 `model.import_cancel`。"""
    with A.pool.connection() as c, c.transaction():
        old = c.execute("SELECT status FROM profile_import WHERE id = %s FOR UPDATE", (import_id,)).fetchone()
        if not old:
            raise ApiError(404, "导入任务不存在", "not_found")
        if old[0] not in PI.CANCELLABLE:
            raise ApiError(409, f"任务已是 {old[0]}，不能取消", "conflict")
        out = dict(zip(COLS, c.execute(f"UPDATE profile_import SET status = 'cancelled', finished_at = now() WHERE id = %s "
                                       f"RETURNING {', '.join(COLS)}", (import_id,)).fetchone()))
        audit(c, request, "model.import_cancel", "profile_import", import_id,
              {"from": old[0], "model_id": out["model_id"], "filename": out["filename"]}, platform_only=True)
    return out


# ---------- 逐格确认（P2-30a-1）、存草稿（P2-30a-2，要求 pending、errors 都为空） ----------
FIELDS = ("key", "name", "addr", "fc", "type", "order", "scale", "unit", "rw", "range")   # 同 agent/profile_organize.FIELDS
_REVIEW_DOC = ("review 记录（没有时为 {}）：`{\"cells\": {\"行:字段\": {\"by\", \"at\", \"v\"?: 改成的值, \"sig\"?: 确认时的签名}}}`，整表问题的行写 `*`。"
               "标黄 = 格上有 AI 的 flag（两遍一致、只是把握不大的量程 / 读写 / 有出处的类型和功能码除外），或程序检查（profile_checks）报 warn；签名 = flag + warn 的 (code, msg) + 参与检查的值，变了就重新标黄（宁可多标）；"
               "error 级的必须改到没有；skip 的行（写寄存器、暂不支持的类型）不导入，不用确认。")


ORDER_LEVEL = {"order_ambiguous": {"level": "error"}, "order_unknown": {"level": "error"},
               "order_missing": {"level": "warn", "msg": "字节序原文没写：存成草稿后按表里别的行的字节序，都没写就按网关默认 ABCD 读，请核对手册或改成具体字节序"}}


SIG_COLS = {"type_spacing": ("addr", "type", "fc", "rw"),   # 相邻的点
            "order_missing": ("order", "type", "rw", "fc")}   # 没写的按表里别的行的字节序（rw / fc 决定别行进不进点表）


def _ck(row: int | None, field: str | None) -> str:
    return f"{'*' if row is None else row}:{field or ''}"


def _sig(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()[:16]


def _no_confirm(f: str, c: dict) -> bool:
    """AI 的标记不用人逐格确认的（页面上照样显示值和标记）：量程、读写，两遍一致、只是把握不大；数据类型、功能码同上，
    还要指得出原文出处（没出处的是推断的，错了直接影响读数）。两遍不一样（含只有一遍写了）、只有一遍有这行、出处有问题的都照样要确认；程序检查的 warn 另算。"""
    return set(c["flag"]) == {"low_conf"} and (f in ("range", "rw") or f in ("type", "fc") and bool(c.get("src")))


_CONV = re.compile(r"[×xX*÷/]\s*\d|\d\s*倍|10\^|10[⁻⁺]?[⁰¹²³⁴-⁹]|/\s*(?:bit|digit|count|lsb)\b", re.I)


def _range_free(r: dict) -> bool:
    """量程两遍不一样也不用确认（开关 PROFILE_IMPORT_CARDS）：量程不进点表，只拿来看倍率对不对（range_off）。两种照旧要确认：换成另一遍的值
    range_off 的结果就不同；量程格里像写了换算（「×0.1V」）而倍率格空着或是 1（可能是倍率抄错了格）。"""
    c, p = r["cells"]["range"], r.get("point")
    if not p or not set(c["flag"]) <= {"disagree", "low_conf"}:
        return False
    if len({PC.range_off(x, p["key"], p["scale"]) for x in (c.get("v"), c.get("alt"))}) > 1:
        return False
    s = PC._v(r, "scale")
    return not ((s is None or PC.parse_scale(s)[0] in (None, 1)) and any(_CONV.search(str(x)) for x in (c.get("v"), c.get("alt")) if x is not None))


def review_state(result, review, category: str | None, cards: bool = False) -> dict:
    """AI 整理结果 + 人工确认记录 → 套上人改的值后跑程序检查，列出没确认或签名对不上的标黄格（pending，带 sig）和 error（errors）。
    cards（开关 PROFILE_IMPORT_CARDS）：少点几下——自定义点开关没开从每行一条合成整表一条；量程两遍不一致不用确认（_range_free）；
    字节序没有分歧时给一张整表卡（import_cards）。关时和以前逐字段相同（多一个恒为空的 cards）。
    签名的输入：行级 = 本行全部值（另按 SIG_COLS 加上那条 warn 依赖的整列）；整表 = 本列和决定行跳不跳过的几列。纯函数。"""
    done = (review or {}).get("cells") or {}
    rows = []
    for i, r in enumerate(x for x in ((result or {}).get("rows") or []) if isinstance(x, dict)):
        cells = dict(r.get("cells") or {})
        for f in FIELDS:
            if "v" in done.get(_ck(i, f), {}):
                old = cells.get(f) if isinstance(cells.get(f), dict) else {}
                cells[f] = {**{k: x for k, x in old.items() if k != "flag"}, "v": done[_ck(i, f)]["v"], "edited": True}
        rows.append({**r, "cells": cells})
    chk = PC.check_result(rows, category)
    for r in [*chk["rows"], chk]:   # 字节序：认不出 / 有歧义的不让存（草稿不带字节序，网关会按 ABCD 读）；原文没写的要人确认
        r["issues"] = [{**x, **ORDER_LEVEL[x["code"]]} if x["code"] in ORDER_LEVEL else x for x in r["issues"]]
    off = [i for i, r in enumerate(chk["rows"]) if any(x["code"] == "custom_off" for x in r["issues"])] if cards else []
    if off:   # 部署层面的一件事，和哪一行无关
        for r in chk["rows"]:
            r["issues"] = [{**x, "level": "info"} if x["code"] == "custom_off" else x for x in r["issues"]]
        chk["issues"] = [*chk["issues"], PC.issue("custom_off", "warn", None, "key", f"自定义点开关 CUSTOM_POINTS 没开：这份表有 {len(off)} 个自定义点，存得了草稿但发布不了；其中点名空着的，请顺带看一眼有没有其实是标准点的")]
    sigs, pending, errors = {}, [], []

    def col(*gs):
        return [[PC._v(x, g) for g in gs] for x in chk["rows"]]
    for i, r in [*enumerate(chk["rows"]), (None, {"cells": {}, "issues": chk["issues"]})]:
        if any(x["level"] == "skip" for x in r["issues"]):
            continue
        warns = [x for x in r["issues"] if x["level"] == "warn"]
        flags = {f: c["flag"] for f, c in r["cells"].items() if isinstance(c, dict) and c.get("flag")}
        for f in sorted({f for f in flags if not (_no_confirm(f, r["cells"][f]) or cards and f == "range" and _range_free(r))} | {x["field"] for x in warns}, key=str):   # 签名的输入宁宽勿窄（多标黄可以，漏标不行）
            ws = sorted((x["code"], x["msg"]) for x in warns if x["field"] == f)
            ctx = (off if i is None and ws and {w[0] for w in ws} == {"custom_off"} else col(f, "type", "rw", "fc") if i is None
                   else [{g: PC._v(r, g) for g in FIELDS}, [col(*SIG_COLS[w[0]]) for w in ws if w[0] in SIG_COLS]])
            s = sigs[_ck(i, f)] = _sig(flags.get(f), ws, ctx)
            if (done.get(_ck(i, f)) or {}).get("sig") != s:
                pending.append({"row": i, "field": f, "sig": s})
        errors += [x for x in r["issues"] if x["level"] == "error"]
    card = import_cards.order_card(chk["rows"], pending) if cards else None
    return {"rows": chk["rows"], "issues": chk["issues"], "review": review or {}, "pending": pending, "errors": errors, "sigs": sigs,
            "cards": [card] if card else []}


class ImportReviewOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"status": "need_review", "rows": [], "issues": [], "errors": [],
                                                              "pending": [{"row": 0, "field": "unit", "sig": "3f2a9c0d1e7b4a55"}], "review": {}}]})
    status: str = Field(description="任务状态（只有 need_review 能确认）")
    rows: list[dict] = Field(description="套上人改的值后的点表：每行 {cells（人改过的格带 edited: true）, issues, point}，"
                                         "issues 每条 {code, level: error / warn / info / skip, row, field, msg}，point 是换算好的测点（skip 行为空）")
    issues: list[dict] = Field(description="整表问题（row 为空）")
    pending: list[dict] = Field(description="标黄还没确认的格 {row（空 = 整表问题）, field, sig}；确认时带回 sig；都确认完才能存草稿（P2-30a-2）")
    errors: list[dict] = Field(description="error 级问题（必须改到没有才能存草稿）")
    review: dict = Field(description=_REVIEW_DOC)
    cards: list[dict] = Field(default=[], description="能一次确认的卡（开关 PROFILE_IMPORT_CARDS，关时恒为空）。现在只有整表字节序一张：`{id: \"order\", kind, case: A 原文没写 / B 读到一种, "
                              "read: 读到的值或 null, by_hand: 这个值全是人逐格改出来的（不是 AI 读到的）, n: 待确认的格数, rows: 管到的行下标, agreed: 其中不用确认、和 read 相同的行数, one_side: 两遍不一致的格数, "
                              "not_in_text: 原文里找不到这个写法的格数, src: 出处, choices: 能选的值, allow_blank: 能不能先空着, gsig: 提交时带回}`")


class ImportReviewCell(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row: int | None = Field(ge=0, description="行下标（从 0 起，同 rows）；null = 整表问题，只能确认")
    field: Literal[FIELDS] = Field(description="字段")
    v: Annotated[StrictStr, Field(max_length=200)] | Annotated[StrictFloat, Field(allow_inf_nan=False)] | None = Field(
        default=None, description="给了 = 改成这个值（null = 清空；改完还黄的要再确认）；不给 = 确认（之前改过的值保留）")
    sig: str = Field(default="", max_length=16, description="确认时必带：pending 里这格的 sig（用户看到的样子），锁内和现在的比，对不上 409；改值时不带")


class ImportReviewCard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Literal["order"] = Field(description="卡的 id")
    gsig: str = Field(max_length=16, description="cards 里这张卡的 gsig（用户看到的样子），锁内重算对不上 409")
    v: Literal[import_cards.CHOICES] | None = Field(description="选的字节序；和读到的一样 = 只确认（要导入的 32 位行都没写着它时写进去），不一样 = 写进全部 32 位行；null = 先空着（只有原文没写时能选）。写了值的格和逐格改值一样，之后不因这行别的格变化重问")


class ImportReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"cells": [
        {"row": 4, "field": "addr", "v": "0x0012"}]}]})
    cells: list[ImportReviewCell] | None = Field(default=None, min_length=1, max_length=500, description="要确认 / 修改的格；和 card 二选一")
    card: ImportReviewCard | None = Field(default=None, description="一次确认整表字节序（开关 PROFILE_IMPORT_CARDS）；和 cells 二选一")


class ImportDraftBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"confirm": True, "note": "按厂家协议 V2.1"}]})
    confirm: Literal[True] = Field(description="必须为 true")
    note: str = Field(default="", max_length=500, description="点表版本的备注")


def _load(c, import_id: int, lock: bool) -> tuple:
    r = c.execute("SELECT i.status, i.result, i.review, m.category_code, i.model_id, i.variant_id, i.filename FROM profile_import i "
                  "JOIN device_model m ON m.id = i.model_id "
                  "WHERE i.id = %s" + (" FOR UPDATE OF i" if lock else ""), (import_id,)).fetchone()
    if not r:
        raise ApiError(404, "导入任务不存在", "not_found")
    if lock and r[0] != "need_review":
        raise ApiError(409, f"任务是 {r[0]}，只有等人确认（need_review）的任务能确认", "conflict")
    if r[1] is None:
        raise ApiError(409, {"failed": "任务已失败，没有整理结果（原因见任务详情的 error）", "cancelled": "任务已取消，没有整理结果"}
                       .get(r[0], "AI 还没整理完"), "conflict")
    return r


@router.get(BASE + "/{import_id}/review", tags=[T.MODELS], response_model=ImportReviewOut, summary="点表 AI 导入：确认进度",
            responses=_errs((409, "没有整理结果：还没整理完、已失败或已取消（conflict）")), openapi_extra=_doc())
def import_review_get(import_id: ImportId, request: Request):
    """套上人改的值后跑程序检查的结果、还没确认的标黄格和必须改的问题。不加锁、不改库。"""
    with A.pool.connection() as c:
        st, result, review, cat, *_ = _load(c, import_id, False)
        return {"status": st, **review_state(result, review, cat, PI.cards())}


def _apply_card(result, done: dict, cat, card: ImportReviewCard, who: dict) -> tuple[dict, dict]:
    """锁内重算卡，和用户看到的一样才落；返回 (新的 review.cells, 记进 review.cards 的一条)。"""
    st = review_state(result, {"cells": done}, cat, True)
    now = next((x for x in st["cards"] if x["id"] == card.id), None)
    if not now or now["gsig"] != card.gsig:
        raise ApiError(409, "这张卡已变化或已确认过，请刷新", "conflict")
    if card.v is None and not now["allow_blank"]:
        raise _bad("card.v", "原文写了字节序，要选一个", "body")
    cells, written = import_cards.apply(now, st["rows"], st["pending"], card.v, who)
    done = {**done, **cells}
    left = {p["row"] for p in review_state(result, {"cells": done}, cat, True)["pending"] if p["field"] == "order"} & set(now["rows"])
    if left:
        raise RuntimeError(f"字节序卡确认后还有 {len(left)} 格待确认")   # 程序错：整个事务回滚
    return done, {"kind": "order", "case": now["case"], "read": now["read"], "v": card.v, "n": now["n"], "written": written, **who}


@router.post(BASE + "/{import_id}/review", tags=[T.MODELS], response_model=ImportReviewOut, summary="点表 AI 导入：逐格确认 / 修改",
             responses=_errs((409, "任务不在 need_review；要确认的格已变化或已不黄（conflict）"), (422, "行下标超出、整表问题带了值、确认没带 sig 或改值带了、同一格出现两次（validation_failed）")),
             openapi_extra=_doc(True))
def import_review(import_id: ImportId, body: ImportReviewBody, request: Request):
    """先改值，再确认：带来的 sig 和改完后现在的签名一致才存（否则 409，请刷新），写进 review，返回最新的确认进度。请求体超过 256 KB → 413 too_large。审计 `model.import_review`（只记格数）。"""
    with A.pool.connection() as c, c.transaction():
        st, result, review, cat, *_ = _load(c, import_id, True)
        n = len([x for x in result.get("rows") or [] if isinstance(x, dict)])
        done = dict((review or {}).get("cells") or {})
        seen, who = set(), {"by": request.state.user["id"], "at": c.execute("SELECT now()").fetchone()[0].isoformat(timespec="seconds")}
        if (body.card is None) == (body.cells is None) or body.card and not PI.cards():
            raise _bad("card", "没开合并确认（PROFILE_IMPORT_CARDS）" if body.card and not PI.cards() else "cells 和 card 给一个，不能都给或都不给", "body")
        logged = {}
        if body.card:
            done, entry = _apply_card(result, done, cat, body.card, who)
            review = {**(review or {}), "cards": [*((review or {}).get("cards") or []), entry]}
            logged = {"cards": 1, "card_cells": entry["n"], "edited": entry["written"]}
        for j, x in enumerate(body.cells or []):
            edit, k = "v" in x.model_fields_set, _ck(x.row, x.field)
            if why := ("整表问题只能确认、不能改值" if x.row is None and edit else f"行下标超出（共 {n} 行）" if x.row is not None and x.row >= n
                       else "确认要带 sig，改值不带" if edit == bool(x.sig) else "同一格在一个请求里只能出现一次" if k in seen else None):
                raise _bad(f"cells[{j}]", f"第 {j + 1} 格：{why}", "body")
            seen.add(k)
            if edit:
                done[_ck(x.row, x.field)] = {"v": x.v, **who}
        sigs = review_state(result, {"cells": done}, cat, PI.cards())["sigs"]
        for j, x in enumerate(body.cells or []):
            if "v" not in x.model_fields_set:
                if sigs.get(k := _ck(x.row, x.field)) != x.sig:
                    raise ApiError(409, f"第 {j + 1} 格已变化或已不再标黄，请刷新", "conflict")
                done[k] = {**{a: b for a, b in (done.get(k) or {}).items() if a == "v"}, "sig": sigs[k], **who}
        review = {**(review or {}), "cells": done}
        c.execute("UPDATE profile_import SET review = %s WHERE id = %s", (Jsonb(review), import_id))
        audit(c, request, "model.import_review", "profile_import", import_id,
              {"cells": len(body.cells or []), "edited": sum("v" in x.model_fields_set for x in body.cells or []), **logged}, platform_only=True)
        return {"status": st, **review_state(result, review, cat, PI.cards())}


@router.post(BASE + "/{import_id}/draft", tags=[T.MODELS], response_model=ProfileImportOut, summary="点表 AI 导入：存成点表草稿",
             responses=_errs((409, "任务不在 need_review（conflict）；标黄的格没确认完（review_incomplete，pending 列出）；"
                                   "型号已停产 / 用法已停用（conflict）"),
                             (422, "还有 error 级问题、字节序不止一种、没有可导入的测点、拼成的点表有行放不进或装不到网关上（validation_failed）")),
             openapi_extra=_doc(True))
def import_draft(import_id: ImportId, body: ImportDraftBody, request: Request):
    """确认完的结果按程序检查换算好的测点拼成点表（轮询块按地址自动生成，同点表上传预演），存成该用法的新**草稿**版本
    （`source = ai_import`，型号详情里带「AI 整理，未实测」；没有直接发布的入口，发布照常走点表发布），任务 → saved。
    量程（range）不进点表（原文的量程多是寄存器原始值，单位对不上）。审计 `model.profile_create` 和 `model.import_save`。"""
    from .api_admin_models import _model, insert_draft
    with A.pool.connection() as c, c.transaction():
        _, result, review, cat, model_id, variant_id, filename = _load(c, import_id, True)
        s = review_state(result, review, cat, PI.cards())
        if s["errors"]:
            raise ApiError(422, "还有必须改的问题：" + "；".join(f"第 {x['row'] + 1} 行 {x['msg']}" if x["row"] is not None else x["msg"]
                                                       for x in s["errors"][:20]), "validation_failed")
        if s["pending"]:
            raise ApiError(409, f"还有 {len(s['pending'])} 个标黄的格没确认", "review_incomplete", extra={"pending": s["pending"][:100]})
        pts = [(i, r["point"]) for i, r in enumerate(s["rows"]) if r["point"] and not any(x["level"] == "skip" for x in r["issues"])]
        orders = {p["order"] for _, p in pts if p.get("order")}
        if len(orders) > 1 or not pts:
            raise ApiError(422, f"字节序不止一种（{' / '.join(sorted(orders))}），一份点表只能有一种" if pts else "没有可导入的测点",
                           "validation_failed")
        plan = pollplan.plan([{"row": i + 1, **{k: p.get(k) for k in ("key", "name", "addr", "fc", "type", "unit", "scale", "bit")}}
                              for i, p in pts], next(iter(orders), None), f"AI 导入：{filename}")
        names = {p["key"]: p["name"] for _, p in pts if "name" in p}
        for x in plan["content"]["points"]:   # x_ 点总带名称（CUSTOM_POINTS 关时 pollplan 不写）：草稿照存，发布时由开关决定
            x.update({"name": names[x["key"]]} if x["key"] in names else {})
        bad = [f"第 {r['row']} 行 {'；'.join(r['errors'])}" for r in plan["rows"] if not r["included"]] + plan["gateway_errors"]
        if bad:
            raise ApiError(422, "拼成的点表有问题：" + "；".join(bad[:20]), "validation_failed")
        m = _model(c, model_id)
        if m["status"] == "retired":
            raise ApiError(409, "型号已停产，不能再加点表版本", "conflict")
        pid = insert_draft(c, request, m, variant_id, plan["content"], body.note, import_id)
        out = dict(zip(COLS, c.execute(f"UPDATE profile_import SET status = 'saved', profile_id = %s, finished_at = now() WHERE id = %s "
                                       f"RETURNING {', '.join(COLS)}", (pid, import_id)).fetchone()))
        audit(c, request, "model.import_save", "profile_import", import_id,
              {"profile_id": pid, "model_id": model_id, "points": len(plan["content"]["points"])}, platform_only=True)
    return out
