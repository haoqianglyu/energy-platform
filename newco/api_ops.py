"""系统状态：平台自己好不好（磁盘、内存、数据库、进数、备份、容器）。只给平台管理员，只读。

GET /api/admin/system/status

数据是服务器上的定时检查 scripts/ops-check.sh 每 5 分钟写的 status.json，compose 只读挂进来；这里不自己去查主机。
文件超过 STALE_S 没更新 = 定时检查自己停了，按 crit 算；没有这个文件 = 还没装（deploy/ops/install.sh）；有文件但读不了 = 装过但坏了，按 crit 算。
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from . import api as A
from . import authz
from .apidoc import T, perm

router = APIRouter()
STALE_S = 15 * 60
MAX_BYTES = 64 * 1024
CHECKS = ("disk", "memory", "db", "ingest", "backup", "containers")


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


class OpsCheck(BaseModel):
    id: Literal["disk", "memory", "db", "ingest", "backup", "containers"] = _F("检查项：磁盘 / 内存 / 数据库 / 进数 / 备份 / 容器")
    level: Literal["ok", "warn", "crit", "unknown"] = _F("ok 正常；warn 要看一下；crit 马上处理；unknown 没查出来")
    used_pct: int | None = _F("磁盘已用 %", default=None)
    inode_pct: int | None = _F("磁盘 inode 已用 %", default=None)
    available_pct: int | None = _F("内存可用 %", default=None)
    swap_pct: int | None = _F("交换分区已用 %", default=None)
    up: int | None = _F("数据库连得上 = 1", default=None)
    connections: int | None = _F("数据库连接数", default=None)
    max_connections: int | None = _F("数据库连接数上限", default=None)
    size_mb: int | None = _F("数据库大小（MB）", default=None)
    gateways: int | None = _F("在用网关：24 小时前到 10 分钟前之间有过入库的台数", default=None)
    silent: int | None = _F("在用网关里最近 10 分钟没有入库的台数", default=None)
    real: int | None = _F("在用网关里的真网关台数（不算模拟站的）", default=None)
    real_silent: int | None = _F("真网关里最近 10 分钟没有入库的台数", default=None)
    real_stuck: int | None = _F("真网关全断、还没恢复：0 没有；1 断的是唯一一台；2 断了两台以上", default=None)
    last_min: int | None = _F("最近一条入库是几分钟前；从来没有 = -1", default=None)
    hours: int | None = _F("距上次备份成功几小时；没有记录时不给", default=None)
    failed: int | None = _F("备份服务是失败状态 = 1", default=None)
    running: int | None = _F("在跑的容器数", default=None)
    restarts_15m: int | None = _F("15 分钟内自动重启最多的那个容器重启了几次", default=None)
    down: list[str] | None = _F("没在跑、不健康或卡在重启中的服务", default=None)
    restarted: list[str] | None = _F("15 分钟内自动重启过的服务", default=None)


_EX = {"state": "warn", "checked_at": "2026-12-23T10:00:00+00:00", "age_s": 120, "checks": [
    {"id": "disk", "level": "warn", "used_pct": 83, "inode_pct": 12}, {"id": "backup", "level": "ok", "hours": 6, "failed": 0}]}


class OpsStatus(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX]})
    state: Literal["ok", "warn", "crit", "stale", "broken", "absent"] = _F(
        "总的：ok / warn / crit 取最重的一项；stale 定时检查超过 15 分钟没更新（检查自己停了，按 crit 看）；broken 有结果文件但读不了（按 crit 看）；absent 服务器上还没装")
    checked_at: str | None = _F("什么时候查的", default=None)
    age_s: int | None = _F("距上次检查多少秒", default=None)
    checks: list[OpsCheck] = _F("逐项结果；stale 时是最后一次的")


def read(path: str | None = None, now: float | None = None) -> OpsStatus:
    p = Path(path or os.environ.get("OPS_STATUS_FILE") or "/var/lib/newco-ops/status.json")
    try:
        with p.open("rb") as f:
            d = json.loads(f.read(MAX_BYTES))
        at = float(d["at"])
        checks = [OpsCheck(**{k: v for k, v in c.items() if k in OpsCheck.model_fields}) for c in d["checks"] if c.get("id") in CHECKS]
        when = datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="seconds")
    except FileNotFoundError:
        return OpsStatus(state="absent", checks=[])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):   # ValidationError 是 ValueError
        return OpsStatus(state="broken", checks=[])
    age = max(0, int((time.time() if now is None else now) - at))
    worst = {c.level for c in checks}
    state = "stale" if age > STALE_S else "crit" if "crit" in worst else "warn" if worst & {"warn", "unknown"} or not checks else "ok"
    return OpsStatus(state=state, checked_at=when, age_s=age, checks=checks)


@router.get("/api/admin/system/status", tags=[T.SETTINGS], response_model=OpsStatus, response_model_exclude_none=True, summary="系统状态",
            responses={401: {"description": "未登录或会话过期"}, 403: {"description": "不是平台管理员"}},
            openapi_extra={**perm.platform(), "x-rate-limit": "无单独限流（走全局会话鉴权）；只读一个小文件。"})
def system_status(request: Request):
    """平台自己的磁盘、内存、数据库、进数、备份、容器。服务器上每 5 分钟查一次，这里只读结果；没装时 `state` 是 `absent`。"""
    with A.pool.connection() as c:
        authz.principal(c, request).require_platform_admin()
    return read()
