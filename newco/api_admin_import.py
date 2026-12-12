"""P2-28a 点表 AI 导入：上传、任务列表、详情、取消（规划 4.11）。开关 PROFILE_AI_IMPORT，默认关（关时 404）。只收文件、建任务；
抽取（P2-28b）、AI 整理（P2-29）在 agent；逐格确认、存草稿（P2-30a）在本文件末尾。只给平台管理员（问题 26，服务端查）；依次查开关 → 平台身份
（这两步在 _GatedRoute 里，先于参数和请求体校验：关时畸形请求也是 404，和合并前没有这些路由一样）→ 参数 → 文件 → 条数和费用，
没过的不建行、不记审计。审计 model.import_upload / model.import_cancel 只给平台看（platform_only），不记文件内容。
"""
from __future__ import annotations

import hashlib
from datetime import datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.routing import APIRoute
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import api as A
from . import authz, listing, pollplan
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


async def _read_body(request: Request) -> bytes:
    cl = request.headers.get("content-length") or "0"
    size = int(cl) if cl.isdigit() else 0
    buf = bytearray()
    if size <= PI.MAX_BYTES:
        async for chunk in request.stream():
            buf += chunk
            if len(buf) > PI.MAX_BYTES:
                break
    if size > PI.MAX_BYTES or len(buf) > PI.MAX_BYTES:
        raise ApiError(413, f"文件超过 {MB} MB", "too_large")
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
        return dict(zip(DETAIL_COLS, r))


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


# ---------- 逐格确认、存草稿（P2-30a） ----------
FIELDS = ("key", "name", "addr", "fc", "type", "order", "scale", "unit", "rw", "range")   # 同 agent/profile_organize.FIELDS
Field_ = Literal[FIELDS]
Cell = str | int | float | None
_REVIEW_DOC = ("review 记录：`{\"cells\": {\"行:字段\": {\"by\": 用户 id, \"at\": 时间, \"v\"?: 改成的值}}}`，整表问题的行写 `*`。"
               "标黄 = AI 两遍不一致 / 把握低 / 只在一遍里出现的格（格上有 flag），和程序检查（profile_checks）报 warn 的格；"
               "error 级的必须改到没有；skip 的行（写寄存器、暂不支持的类型）不导入，不用确认。")


def _ck(row: int | None, field: str | None) -> str:
    return f"{'*' if row is None else row}:{field or ''}"


def review_state(result, review, category: str | None) -> dict:
    """AI 整理结果 + 人工确认记录 → 套上人改的值后跑程序检查，列出还没确认的标黄格（pending）和必须改的问题（errors）。纯函数。"""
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
    pending, errors = {}, []
    for i, r in enumerate(chk["rows"]):
        if any(x["level"] == "skip" for x in r["issues"]):
            continue
        yellow = {f for f, c in r["cells"].items() if isinstance(c, dict) and c.get("flag")}
        yellow |= {x["field"] for x in r["issues"] if x["level"] == "warn"}
        pending.update({_ck(i, f): {"row": i, "field": f} for f in sorted(yellow, key=str)})
        errors += [x for x in r["issues"] if x["level"] == "error"]
    errors += [x for x in chk["issues"] if x["level"] == "error"]
    pending.update({_ck(None, x["field"]): {"row": None, "field": x["field"]} for x in chk["issues"] if x["level"] == "warn"})
    return {"rows": chk["rows"], "issues": chk["issues"], "review": review,
            "pending": [p for k, p in pending.items() if k not in done], "errors": errors}


class ImportReviewOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "id": 31, "status": "need_review", "issues": [], "errors": [], "pending": [{"row": 0, "field": "unit"}],
        "rows": [{"cells": {"key": {"v": "p_total", "conf": 0.95, "src": [{"b": 3}]}, "addr": {"v": "0x0002", "conf": 0.95, "src": [{"b": 3}]},
                            "type": {"v": "float32", "conf": 0.9, "src": [{"b": 3}]}, "unit": {"v": "W", "conf": 0.9, "src": [{"b": 3}]}},
                  "issues": [{"code": "unit_convert", "level": "warn", "row": 0, "field": "unit", "msg": "单位 W 换成标准点的 kW，倍率乘 0.001，请确认"}],
                  "point": {"addr": 2, "fc": 3, "type": "float32", "key": "p_total", "scale": 0.001, "unit": "kW", "order": None}}],
        "review": {"cells": {"0:key": {"by": 1, "at": "2026-12-12T10:00:00+08:00"}}}}]})
    id: int = Field(description="任务 id")
    status: Status = Field(description="任务状态（只有 need_review 能确认、存草稿）")
    rows: list[dict] = Field(description="套上人改的值后的点表：每行 {cells（人改过的格带 edited: true）, issues, point}，"
                                         "issues 每条 {code, level: error / warn / info / skip, row, field, msg}，point 是换算好的测点（skip 行为空）")
    issues: list[dict] = Field(description="整表问题（row 为空）")
    pending: list[dict] = Field(description="标黄还没确认的格 {row（空 = 整表问题）, field}；不空时存草稿 409")
    errors: list[dict] = Field(description="error 级问题（必须改）；不空时存草稿 422")
    review: dict | None = Field(description=_REVIEW_DOC)


class ImportReviewCell(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row: int | None = Field(ge=0, le=100000, description="行下标（从 0 起，同 rows）；null = 整表问题，只能确认")
    field: Field_ = Field(description="字段")
    v: Annotated[str, Field(max_length=200)] | Annotated[float, Field(allow_inf_nan=False)] | None = Field(
        default=None, description="给了 = 改成这个值（null = 清空），也算确认；不给 = 确认原值（之前改过的值保留）")


class ImportReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"cells": [
        {"row": 3, "field": "scale"}, {"row": 4, "field": "addr", "v": "0x0012"}, {"row": None, "field": "addr"}]}]})
    cells: list[ImportReviewCell] = Field(min_length=1, max_length=500, description="要确认 / 修改的格")


class ImportDraftBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"confirm": True, "note": "按厂家协议 V2.1"}]})
    confirm: Literal[True] = Field(description="必须为 true")
    note: str = Field(default="", max_length=500, description="点表版本的备注")


def _locked(c, import_id: int) -> tuple:
    r = c.execute("SELECT i.status, i.result, i.review, m.category_code, i.model_id, i.variant_id, i.filename FROM profile_import i "
                  "JOIN device_model m ON m.id = i.model_id WHERE i.id = %s FOR UPDATE OF i", (import_id,)).fetchone()
    if not r:
        raise ApiError(404, "导入任务不存在", "not_found")
    if r[0] != "need_review":
        raise ApiError(409, f"任务是 {r[0]}，只有等人确认（need_review）的任务能确认、存草稿", "conflict")
    return r


@router.get(BASE + "/{import_id}/review", tags=[T.MODELS], response_model=ImportReviewOut, summary="点表 AI 导入：确认进度",
            responses=_errs((409, "还没整理完（没有 result）（conflict）")), openapi_extra=_doc())
def import_review_get(import_id: ImportId, request: Request):
    """套上人改的值后跑程序检查的结果、还没确认的标黄格和必须改的问题。不加锁、不改库。"""
    with A.pool.connection() as c:
        r = c.execute("SELECT i.status, i.result, i.review, m.category_code FROM profile_import i JOIN device_model m ON m.id = i.model_id "
                      "WHERE i.id = %s", (import_id,)).fetchone()
        if not r:
            raise ApiError(404, "导入任务不存在", "not_found")
        if r[1] is None:
            raise ApiError(409, "AI 还没整理完", "conflict")
        return {"id": import_id, "status": r[0], **review_state(r[1], r[2], r[3])}


@router.post(BASE + "/{import_id}/review", tags=[T.MODELS], response_model=ImportReviewOut, summary="点表 AI 导入：逐格确认 / 修改",
             responses=_errs((409, "任务不在 need_review（conflict）"), (422, "行下标超出、整表问题带了值（validation_failed）")),
             openapi_extra=_doc(True))
def import_review(import_id: ImportId, body: ImportReviewBody, request: Request):
    """确认或修改若干格，写进 review（同一格再提交覆盖，确认不会冲掉之前改的值），返回最新的确认进度。审计 `model.import_review`（只记格数）。"""
    with A.pool.connection() as c, c.transaction():
        st, result, review, cat, *_ = _locked(c, import_id)
        n = len([x for x in (result or {}).get("rows") or [] if isinstance(x, dict)])
        done = dict((review or {}).get("cells") or {})
        at = c.execute("SELECT now()").fetchone()[0].isoformat(timespec="seconds")
        for j, x in enumerate(body.cells):
            edit = "v" in x.model_fields_set
            if (x.row is None and edit) or (x.row is not None and x.row >= n):
                raise _bad(f"cells[{j}]", f"第 {j + 1} 格：" + ("整表问题只能确认、不能改值" if edit else f"行下标超出（共 {n} 行）"), "body")
            old = done.get(_ck(x.row, x.field), {})
            done[_ck(x.row, x.field)] = {"by": request.state.user["id"], "at": at,
                                         **({"v": x.v} if edit else {"v": old["v"]} if "v" in old else {})}
        review = {**(review or {}), "cells": done}
        c.execute("UPDATE profile_import SET review = %s WHERE id = %s", (Jsonb(review), import_id))
        audit(c, request, "model.import_review", "profile_import", import_id,
              {"cells": len(body.cells), "edited": sum("v" in x.model_fields_set for x in body.cells)}, platform_only=True)
        return {"id": import_id, "status": st, **review_state(result, review, cat)}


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
        _, result, review, cat, model_id, variant_id, filename = _locked(c, import_id)
        s = review_state(result, review, cat)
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
