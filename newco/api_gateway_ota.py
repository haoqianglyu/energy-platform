"""网关下载升级包：GET /api/gateway/ota/a/{sha256}（开关 GATEWAY_OTA，默认关，关时 404）。

不走登录会话。令牌是 configd 签升级指令时给这一台、这一次生成的随机串，库里只存它的 sha256；任务到终态自动失效。
包里没有秘密，鉴权只为不让外人拉流量；网关会自己核对哈希，这里发错了它也不会装。查不到一律 404，不说原因。
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import threading
from typing import Annotated

from fastapi import APIRouter, Request
from fastapi import Path as PathParam
from starlette.requests import ClientDisconnect
from starlette.responses import StreamingResponse

from . import api as A
from .api_admin_ota import enabled, file_of
from .apidoc import T, perm
from .errors import ApiError
from .ota.verify import SHA_RE, TOKEN_RE

log = logging.getLogger(__name__)
router = APIRouter()
PREFIX = "/api/gateway/ota/a/"
PATH = PREFIX + "{sha256}"
MAX_DOWNLOADS = 10        # 同时服务多少个下载
STALL_S = 120             # 对端这么久收不进数据就断开，别占着名额
CHUNK = 64 * 1024
_slots = threading.BoundedSemaphore(MAX_DOWNLOADS)
_AUTH = re.compile(r"Bearer +(\S+)", re.I)
_RANGE = re.compile(r"bytes=([0-9]{1,12})-([0-9]{1,12})?")


class _File(StreamingResponse):
    """发完、对端断开、发不动，都要关文件、还名额。"""

    def __init__(self, f, left: int, **kw):
        self.f, self.left = f, left
        super().__init__(self._chunks(), media_type="application/gzip", **kw)

    def _chunks(self):
        while self.left > 0 and (b := self.f.read(min(CHUNK, self.left))):
            self.left -= len(b)
            yield b

    async def __call__(self, scope, receive, send):
        async def slow_send(m):
            await asyncio.wait_for(send(m), STALL_S)
        try:
            await super().__call__(scope, receive, slow_send)
        except (OSError, ClientDisconnect) as e:      # 含超时。网关信号差，断在半路是常事；发的比 Content-Length 少，服务器会断开连接
            log.warning("下载升级包断在半路（对端断开，或 %d 秒没收数据）：%s", STALL_S, type(e).__name__)
        finally:
            self.f.close()
            _slots.release()


def _allowed(token: str, sha256: str) -> int | None:
    """令牌能下这个包就返回包的大小。网关报过架构和 Python 版本的，只给对得上的那个包（网关自己也是按这两项挑，见 ota/verify.py:check_release）；
    没报过的不拦，包装不装得上由网关自己判。"""
    with A.pool.connection() as c:
        r = c.execute(
            "SELECT a.size FROM gateway_rollout_target t JOIN gateway_rollout r ON r.id = t.rollout_id "
            "JOIN gateway_release_artifact a ON a.release_id = r.release_id "
            "LEFT JOIN gateway_config_state s ON s.gateway_id = t.gateway_id "
            "WHERE t.token_hash = %s AND t.status IN ('sent', 'waiting', 'accepted', 'trial') AND a.sha256 = %s AND a.uploaded_at IS NOT NULL "
            "AND a.arch = coalesce(s.sw_arch, a.arch) AND a.python = coalesce(s.sw_python, a.python)",
            (hashlib.sha256(token.encode()).hexdigest(), sha256)).fetchone()
        return r[0] if r else None


@router.get(PATH, tags=[T.DEVICES], summary="网关下载升级包", response_class=StreamingResponse,
            responses={200: {"description": "整个文件", "content": {"application/gzip": {"schema": {"type": "string", "format": "binary"}, "example": "（包文件的字节）"}}},
                       206: {"description": "Range 指定的那一段"}, 404: {"description": "功能未开启、令牌无效或已过期、没有这个包（不区分）"},
                       416: {"description": "Range 超出文件大小"}, 429: {"description": "同时下载的太多（rate_limited），按 Retry-After 再来"}},
            openapi_extra={**perm.public(), "x-rate-limit": "全平台同时 10 个下载，超过 429。"})
def ota_download(sha256: Annotated[str, PathParam(description="包文件的 sha256")], request: Request):
    """给网关的升级器用：`Authorization: Bearer <升级指令里的令牌>`，不用登录会话。支持 `Range: bytes=N-`（续传）和 `bytes=N-M`（只取一段），别的写法当没带。"""
    m = _AUTH.fullmatch(request.headers.get("authorization", ""))
    if not (enabled() and SHA_RE.fullmatch(sha256) and m and TOKEN_RE.fullmatch(m[1]) and (size := _allowed(m[1], sha256))):
        raise ApiError(404, "not found", "not_found")
    if not _slots.acquire(blocking=False):
        raise ApiError(429, "同时下载的太多，稍后再来", "rate_limited", headers={"Retry-After": "30"})
    f = None
    try:
        try:
            f = open(file_of(sha256), "rb")
            if os.fstat(f.fileno()).st_size != size:
                raise FileNotFoundError("大小不对")
        except FileNotFoundError as e:
            log.error("升级包 %s 在库里有记录，文件不在了或大小不对，要重新上传一次：%s", sha256, e)
            raise ApiError(503, "包文件暂时拿不到", "service_unavailable", headers={"Retry-After": "600"}) from None
        h, status, start = {"ETag": f'"{sha256}"', "Accept-Ranges": "bytes", "Cache-Control": "no-store"}, 200, 0
        end, r = size - 1, _RANGE.fullmatch(request.headers.get("range", ""))
        if r and not (r[2] and int(r[2]) < int(r[1])):          # 起点比终点大的，按规范当没带
            start, status, end = int(r[1]), 206, min(int(r[2] or end), end)
            if start >= size:
                raise ApiError(416, "Range 超出文件大小", "range_not_satisfiable", headers={"Content-Range": f"bytes */{size}"})
            f.seek(start)
            h["Content-Range"] = f"bytes {start}-{end}/{size}"
        return _File(f, end - start + 1, status_code=status, headers={**h, "Content-Length": str(end - start + 1)})
    except BaseException:
        if f:
            f.close()
        _slots.release()
        raise
