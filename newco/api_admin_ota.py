"""网关远程升级：发布版本接口（开关 GATEWAY_OTA，默认关，关时整组 404）。只给平台管理员，读也是。

GET  /api/admin/ota/releases                              版本列表
POST /api/admin/ota/releases                              上传发布清单（发布私钥离线签好的信封原文），入库为 uploading
PUT  /api/admin/ota/releases/{id}/artifacts/{sha256}      上传一个包文件（请求体就是文件原始字节）；包到齐自动变 ready
POST /api/admin/ota/releases/{id}/yank                    下架

api 只有发布公钥（config/ota-release-keys.json），签不了清单。清单和包的内容网关会自己再验一遍，这里验是为了早点报错。
包文件放在 otadata 卷里，名字 = <sha256>.tar.gz；下载接口在 api_gateway_ota.py。
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi import Path as PathParam
from fastapi.routing import APIRoute
from psycopg import errors as pg_errors
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import api as A
from . import authz, listing
from .api_admin_import import _read_body
from .apidoc import T, perm
from .audit import audit
from .errors import ApiError
from .ota import trust
from .ota.verify import MAX_CMD, MAX_PKG, Rejected, verify_release, vtuple

BASE = "/api/admin/ota/releases"
KEYS_FILE = Path(__file__).resolve().parents[1] / "config/ota-release-keys.json"
MAX_JSON = 64 * 1024
RELEASE_LOCK = 7210       # pg_advisory_xact_lock(7210, 0)（命名空间同 api_admin_review.EVIDENCE_LOCK 7209）
STALE_PART_S = 24 * 3600
NO_NUL = r"^[^\x00]*$"       # 数据库的 text 存不了 NUL；换行可以


def enabled() -> bool:
    return os.environ.get("GATEWAY_OTA", "0") == "1"


def store() -> Path:
    return Path(os.environ.get("OTA_STORE", "/var/lib/newco/ota"))


def file_of(sha256: str) -> Path:
    return store() / f"{sha256}.tar.gz"


def _gate(request: Request) -> None:
    with A.pool.connection() as c:
        authz.principal(c, request).require_platform_admin("网关远程升级只给平台管理员")


class _GatedRoute(APIRoute):
    """开关和平台身份先于参数、请求体校验：关时一律 404，也不会替没权限的人收 32 MB。"""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def gated(request: Request):
            if not enabled():
                raise ApiError(404, "网关远程升级未开启", "not_found")
            await run_in_threadpool(_gate, request)
            if request.method == "POST":
                request._body = await _read_body(request, MAX_JSON, "请求体超过 64 KB")
            return await handler(request)
        return gated


router = APIRouter(route_class=_GatedRoute)


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


def _doc(write: bool = False) -> dict:
    return {**perm.platform(write), "x-rate-limit": "无单独限流（走全局会话鉴权）。"}


def _errs(*extra: tuple[int, str]) -> dict:
    return {401: {"description": "未登录或会话过期"}, 403: {"description": "不是平台管理员，或只读账号写"},
            404: {"description": "功能未开启（GATEWAY_OTA），或版本 / 包不存在"}, **{c: {"description": d} for c, d in extra}}


# ---------- 模型 ----------
Sha = Annotated[str, PathParam(pattern="^[0-9a-f]{64}$", description="包文件的 sha256（小写十六进制）")]
RelId = Annotated[int, PathParam(ge=1, description="版本 id")]
Status = Literal["uploading", "ready", "yanked"]
_EX_ART = {"arch": "aarch64", "python": "3.13", "size": 6012345, "sha256": "ab" * 32, "uploaded": True}


class ArtifactOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX_ART]})
    arch: str = _F("架构：aarch64 / x86_64")
    python: str = _F("Python 小版本，如 3.13")
    size: int = _F("字节数")
    sha256: str = _F("包文件的 sha256")
    uploaded: bool = _F("文件已传上来")


_EX_REL = {"id": 3, "version": "0.4.1", "status": "ready", "git_sha": "0" * 40, "kid": "3f9a1c0e5b7d2a44", "rollback_floor": "0.4.0",
           "min_from": "0.4.0", "artifacts": [_EX_ART], "notes": "", "created_at": "2026-12-20T10:00:00+08:00", "created_by_name": "管理员",
           "ready_at": "2026-12-20T10:01:00+08:00", "yanked_at": None, "yank_reason": ""}


class ReleaseOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX_REL]})
    id: int = _F("版本 id")
    version: str = _F("版本号")
    status: Status = _F("uploading = 还有包没传；ready = 可以建升级任务；yanked = 已下架")
    git_sha: str = _F("代码提交")
    kid: str = _F("签名用的发布公钥指纹")
    rollback_floor: str = _F("装了这个版本以后，网关最低还能退回到哪个版本")
    min_from: str = _F("不低于这个版本的网关才能直接升上来")
    artifacts: list[ArtifactOut] = _F("这个版本的包，每种架构 + Python 一个")
    notes: str = _F("说明")
    created_at: str = _F("上传时间")
    created_by_name: str | None = _F("上传人")
    ready_at: str | None = _F("包到齐的时间")
    yanked_at: str | None = _F("下架时间")
    yank_reason: str = _F("下架原因")


class ReleasesOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"items": [_EX_REL], "page": 1, "page_size": 20, "total": 1}]})
    items: list[ReleaseOut] = _F("版本，新的在前")
    page: int = _F("页码")
    page_size: int = _F("每页条数")
    total: int = _F("总数")


class ReleaseBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"manifest": "{\"kid\": \"…\", \"payload\": \"…\", \"sig\": \"…\"}", "notes": ""}]})
    manifest: str = _F("签好的发布清单信封原文", min_length=1, max_length=MAX_CMD)
    notes: str = _F("说明", default="", max_length=2000, pattern=NO_NUL)


class ArtifactUploaded(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"sha256": "ab" * 32, "size": 6012345, "uploaded": True, "release_status": "ready"}]})
    sha256: str = _F("包文件的 sha256")
    size: int = _F("字节数")
    uploaded: bool = _F("固定为 true")
    release_status: Status = _F("版本现在的状态：包到齐就是 ready")


class YankBody(BaseModel):
    model_config = ConfigDict(extra="forbid", json_schema_extra={"examples": [{"confirm": "0.4.1", "reason": "Modbus 重连有问题"}]})
    confirm: str = _F("二次确认：输入版本号", max_length=20)
    reason: str = _F("下架原因", min_length=1, max_length=500, pattern=NO_NUL)


# ---------- 查询 ----------
_SQL = """
SELECT r.id, r.version, r.status, r.git_sha, r.kid, r.rollback_floor, r.min_from, r.notes, r.created_at, u.display_name, r.ready_at, r.yanked_at, r.yank_reason,
       (SELECT json_agg(json_build_object('arch', a.arch, 'python', a.python, 'size', a.size, 'sha256', a.sha256, 'uploaded', a.uploaded_at IS NOT NULL)
                        ORDER BY a.arch, a.python) FROM gateway_release_artifact a WHERE a.release_id = r.id)
FROM gateway_release r LEFT JOIN users u ON u.id = r.created_by """
_COLS = ("id", "version", "status", "git_sha", "kid", "rollback_floor", "min_from", "notes", "created_at", "created_by_name", "ready_at", "yanked_at",
         "yank_reason", "artifacts")


def _row(r) -> dict:
    d = dict(zip(_COLS, r))
    return {**d, "artifacts": d["artifacts"] or [], **{k: d[k].isoformat() if d[k] else None for k in ("created_at", "ready_at", "yanked_at")}}


def _one(c, rid: int) -> dict:
    return _row(c.execute(_SQL + "WHERE r.id = %s", (rid,)).fetchone())


# ---------- 接口 ----------
@router.get(BASE, tags=[T.DEVICES], response_model=ReleasesOut, summary="网关程序版本列表", responses=_errs(), openapi_extra=_doc())
def ota_releases(request: Request, params: listing.PageParams = Depends(listing.page_params)):
    """全部网关程序版本，后传的在前。不带清单原文。"""
    with A.pool.connection() as c:
        total = c.execute("SELECT count(*) FROM gateway_release").fetchone()[0]
        rows = c.execute(_SQL + "ORDER BY r.id DESC LIMIT %s OFFSET %s", (params.page_size, params.offset)).fetchall()
        return {"items": [_row(r) for r in rows], "page": params.page, "page_size": params.page_size, "total": total}


def _check_manifest(text: str) -> dict:
    try:
        keys, _ = trust._initial(KEYS_FILE)
        if not keys:
            raise ApiError(409, "平台还没有配置发布公钥（config/ota-release-keys.json）", "not_configured")
        return verify_release(text, keys)
    except Rejected as e:
        if e.reason == "trust_broken":
            raise ApiError(409, f"发布公钥文件不对：{e}", "not_configured") from None
        raise ApiError(400, str(e), "manifest_signature" if e.reason == "bad_release_signature" else "manifest_invalid") from None


def _check_order(c, rel: dict) -> None:
    """和已有版本比：公钥序号不能倒退；写新缓存格式之前，要先有一个更早的、已就绪的版本读得了它（格式 1 是起点，都读得了）。"""
    seq = c.execute("SELECT max(keys_seq) FROM gateway_release").fetchone()[0]
    if seq is not None and rel["keys"]["seq"] < seq:
        raise ApiError(409, f"清单里的公钥序号 {rel['keys']['seq']} 小于已有版本的 {seq}", "keys_seq_regress")
    w = rel["buffer_format"]["writes"]
    if w != 1:
        rows = c.execute("SELECT version FROM gateway_release WHERE status = 'ready' AND %s = ANY(buffer_reads)", (w,)).fetchall()
        if not any(vtuple(v) < vtuple(rel["version"]) for v, in rows):
            raise ApiError(409, f"这个版本写缓存格式 {w}，但没有更早的已就绪版本读得了它：升上去就退不回来。先发一个只学会读的版本", "buffer_format_rule")


@router.post(BASE, status_code=201, tags=[T.DEVICES], response_model=ReleaseOut, summary="上传网关程序发布清单",
             responses=_errs((400, "清单字段不对（manifest_invalid），或验签不过、公钥不认识（manifest_signature）"),
                             (409, "版本号用过了（version_exists）、包的哈希在别的版本里出现过（already_exists）、公钥序号倒退（keys_seq_regress）、"
                                   "缓存格式不符合先读后写（buffer_format_rule），或平台没配发布公钥（not_configured）"),
                             (413, "请求体超过 64 KB（too_large）")), openapi_extra=_doc(True))
def ota_release_create(body: ReleaseBody, request: Request):
    """上传离线签好的发布清单。平台用发布公钥验签并检查字段，入库为 uploading，等每个包文件传上来。审计 `ota.release_upload`。"""
    rel = _check_manifest(body.manifest)
    kid = json.loads(body.manifest)["kid"]
    try:
        with A.pool.connection() as c, c.transaction():
            c.execute("SELECT pg_advisory_xact_lock(%s, 0)", (RELEASE_LOCK,))        # 和已有版本比较 + 插入不能交错
            if c.execute("SELECT 1 FROM gateway_release WHERE version = %s", (rel["version"],)).fetchone():
                raise ApiError(409, f"版本 {rel['version']} 已经上传过，版本号不能重复用", "version_exists")
            _check_order(c, rel)
            b = rel["buffer_format"]
            rid = c.execute(
                "INSERT INTO gateway_release (version, manifest, kid, git_sha, rollback_floor, min_from, base_layout, buffer_writes, buffer_reads, keys_seq, "
                "notes, created_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (rel["version"], body.manifest, kid, rel["git"], rel["rollback_floor"], rel["min_from"], rel["base_layout"], b["writes"], b["reads"],
                 rel["keys"]["seq"], body.notes, request.state.user["id"])).fetchone()[0]
            for a in rel["artifacts"]:
                c.execute("INSERT INTO gateway_release_artifact (sha256, release_id, arch, python, glibc, size, tar_sha256, file_name) "
                          "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                          (a["sha256"], rid, a["arch"], a["python"], a["glibc"], a["size"], a["tar_sha256"], a["file"]))
            audit(c, request, "ota.release_upload", "gateway_release", rid, {"version": rel["version"], "git": rel["git"], "kid": kid}, platform_only=True)
            return _one(c, rid)
    except pg_errors.CheckViolation as e:
        raise ApiError(400, f"清单里有平台不支持的取值（{e.diag.constraint_name}）", "manifest_invalid") from None
    except pg_errors.UniqueViolation:
        raise ApiError(409, "清单里有包的哈希重复，或已经属于别的版本", "already_exists") from None


def _find(c, rid: int, sha256: str, lock: bool = False) -> tuple:
    """(版本号, 状态, 架构, 大小)。"""
    r = c.execute("SELECT r.version, r.status, a.arch, a.size FROM gateway_release r JOIN gateway_release_artifact a ON a.release_id = r.id "
                  "WHERE r.id = %s AND a.sha256 = %s" + (" FOR UPDATE OF r" if lock else ""), (rid, sha256)).fetchone()
    if not r:
        raise ApiError(404, "这个版本没有这个哈希的包", "not_found")
    if r[1] == "yanked":
        raise ApiError(409, f"版本 {r[0]} 已经下架", "state_changed")
    return r


def _prepare(rid: int, sha256: str) -> tuple[int, int, str]:
    """查大小、清掉断在半路的旧临时文件、开一个新的。返回 (应有的大小, 文件描述符, 临时文件)。"""
    with A.pool.connection() as c:
        size = _find(c, rid, sha256)[3]
    d = store()
    d.mkdir(parents=True, exist_ok=True)
    for p in d.glob("*.part"):
        try:
            if time.time() - p.stat().st_mtime > STALE_PART_S:
                p.unlink()
        except FileNotFoundError:
            pass
    fd, tmp = tempfile.mkstemp(suffix=".part", dir=d)
    return size, fd, tmp


def _store(request: Request, rid: int, sha256: str, f, tmp: str) -> dict:
    f.flush()
    os.fsync(f.fileno())
    with A.pool.connection() as c, c.transaction():
        version, status, arch, size = _find(c, rid, sha256, lock=True)
        os.replace(tmp, file_of(sha256))          # 内容由文件名决定，库没提交成也不碍事：重传一次就是
        fd = os.open(store(), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        c.execute("UPDATE gateway_release_artifact SET uploaded_at = now() WHERE sha256 = %s", (sha256,))
        if status == "uploading" and not c.execute("SELECT 1 FROM gateway_release_artifact WHERE release_id = %s AND uploaded_at IS NULL", (rid,)).fetchone():
            c.execute("UPDATE gateway_release SET status = 'ready', ready_at = now() WHERE id = %s", (rid,))
            status = "ready"
        audit(c, request, "ota.artifact_upload", "gateway_release", rid, {"version": version, "arch": arch, "sha256": sha256}, platform_only=True)
    return {"sha256": sha256, "size": size, "uploaded": True, "release_status": status}


@router.put(BASE + "/{release_id}/artifacts/{sha256}", tags=[T.DEVICES], response_model=ArtifactUploaded, summary="上传网关程序包",
            responses=_errs((400, "大小或哈希和清单不一致（artifact_mismatch）"), (409, "版本已下架（state_changed）"),
                            (413, "比清单里写的大（too_large）"), (415, "Content-Type 不是 application/octet-stream 或 application/gzip")),
            openapi_extra={**_doc(True), "requestBody": {"required": True, "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}})
async def ota_artifact_upload(release_id: RelId, sha256: Sha, request: Request):
    """请求体就是包文件的原始字节（Content-Type: application/octet-stream 或 application/gzip），≤ 32 MB。大小和 sha256 都和清单一致才收；
    全部包到齐，版本自动变 ready。重复传同一个包结果不变（服务器上的文件丢了就这样补）。审计 `ota.artifact_upload`。"""
    size, fd, tmp = await run_in_threadpool(_prepare, release_id, sha256)
    try:
        with os.fdopen(fd, "wb") as f:
            h, n = hashlib.sha256(), 0
            async for chunk in request.stream():
                n += len(chunk)
                if n > min(size, MAX_PKG):
                    raise ApiError(413, f"文件比清单里写的 {size} 字节大", "too_large")
                h.update(chunk)
                f.write(chunk)
            if n != size or h.hexdigest() != sha256:
                raise ApiError(400, f"文件和清单不一致：收到 {n} 字节，应为 {size} 字节" if n != size else "文件的 sha256 和清单不一致", "artifact_mismatch")
            return await run_in_threadpool(_store, request, release_id, sha256, f, tmp)
    finally:
        Path(tmp).unlink(missing_ok=True)


@router.post(BASE + "/{release_id}/yank", tags=[T.DEVICES], response_model=ReleaseOut, summary="下架网关程序版本",
             responses=_errs((400, "confirm 不是版本号（confirm_required）"), (409, "已经下架（state_changed）")), openapi_extra=_doc(True))
def ota_release_yank(release_id: RelId, body: YankBody, request: Request):
    """下架后不能再建升级任务，没传齐的包也不再收；已经装了它的网关不受影响。不能恢复，版本号也不能再用。审计 `ota.release_yank`。"""
    with A.pool.connection() as c, c.transaction():
        r = c.execute("SELECT version, status FROM gateway_release WHERE id = %s FOR UPDATE", (release_id,)).fetchone()
        if not r:
            raise ApiError(404, "版本不存在", "not_found")
        if body.confirm != r[0]:
            raise ApiError(400, "请输入版本号确认", "confirm_required")
        if r[1] == "yanked":
            raise ApiError(409, f"版本 {r[0]} 已经下架", "state_changed")
        c.execute("UPDATE gateway_release SET status = 'yanked', yanked_at = now(), yank_reason = %s WHERE id = %s", (body.reason, release_id))
        audit(c, request, "ota.release_yank", "gateway_release", release_id, {"version": r[0], "reason": body.reason}, platform_only=True)
        return _one(c, release_id)
