"""看板「对不上的数」接口（逻辑见 newco/mismatch.py）。只读。

GET /api/stations/{station}/mismatches

开关 DATA_MISMATCH，默认 0：接口 404，/api/stations 不带 mismatch 字段，看板不出卡。
权限：能看这个项目的人都能看（同总览）；网关拒收记录这批人在管理平台已经看得到，这里不多给。
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Path, Request
from pydantic import BaseModel, ConfigDict, Field

from . import api as A
from . import api_energy, mismatch
from .apidoc import T, perm
from .errors import ApiError

router = APIRouter()


def enabled() -> bool:
    return os.environ.get("DATA_MISMATCH", "0") == "1"


def _F(desc: str, **kw):
    return Field(description=desc, **kw)


class Target(BaseModel):
    type: Literal["energy", "device", "gateway"] = _F("点过去看什么：energy 用能分析（没开通看总功率曲线）；device 这台设备；gateway 这台网关")
    code: str | None = _F("设备位号；网关多报的是上报里写的编号（不可信，当普通文字显示）")
    gateway_id: str | None = _F("网关编号")


class Mismatch(BaseModel):
    id: str = _F("条目标识，同一个问题每次相同")
    kind: Literal["energy_over", "energy_gap", "reject", "silent", "points"] = _F(
        "energy_over 分表之和超过总表；energy_gap 总表比分表多一大块；reject 网关报了平台没配；silent 设备（或整台网关）没数据；points 个别测点没数据")
    level: Literal["act", "note"] = _F("act 要处理；note 提醒")
    title: str = _F("一句话说是什么")
    reason: str = _F("具体数字")
    hint: str = _F("常见原因或怎么处理")
    target: Target = _F("点过去的对象")


class Checks(BaseModel):
    energy: Literal["ok", "no_total", "no_sub", "incomplete", "jumps", "small", "pending"] = _F(
        "总表和分表比过没有：ok 比过了；no_total 没有总表；no_sub 没有分表；incomplete 昨天有表缺数；jumps 昨天有表读数跳变；small 昨天用电不到 10 kWh；pending 项目还在接入")


_EX = {"station_id": 7, "computed_at": "2026-12-18T10:00:00+08:00", "pending": False, "checks": {"energy": "ok"}, "total": 1, "truncated": False,
       "items": [{"id": "silent:em-03", "kind": "silent", "level": "act", "title": "3# 电表 没有数据", "reason": "最后一次有效数据在 12-16 08 点多",
                  "hint": "网关这 24 小时有上报，常见原因：设备断电、通信线松了、设备地址或串口参数不对，或者配置还没下发",
                  "target": {"type": "device", "code": "em-03", "gateway_id": "kd-gw-demo01"}}]}


class MismatchOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX]})
    station_id: int = _F("项目（站）id")
    computed_at: datetime = _F("什么时候算的（站点时区；60 秒内的请求返回同一次结果）")
    pending: bool = _F("项目还没有任何数据接进来：不列条目")
    checks: Checks = _F("哪些核对没做、为什么")
    items: list[Mismatch] = _F("要处理的在前；最多 200 条")
    total: int = _F("一共多少条")
    truncated: bool = _F("超过 200 条、没有全给")


@router.get("/api/stations/{station}/mismatches", tags=[T.OVERVIEW], response_model=MismatchOut, summary="对不上的数",
            responses={403: {"description": "没有该站权限"}, 404: {"description": "功能未开启（DATA_MISMATCH，feature_disabled）"}},
            openapi_extra={**perm.station(), "x-rate-limit": "无单独限流（走全局会话鉴权）；同一项目 60 秒内返回缓存结果。"})
def mismatches(station: Annotated[str, Path(description="站码或站 id")], request: Request):
    """总表和分表、设备和数据、点表和上报、网关上报和平台配置之间对不上的地方，逐条给原因。
    电量比的是昨天整天；设备和测点看最近 24 小时；刚配不到 1 小时的不算。"""
    if not enabled():
        raise ApiError(404, "「对不上的数」未开启", "feature_disabled")
    st = A.current_station(request, station_id=station, station=None)

    def run():
        now = datetime.now(timezone.utc)
        tz = ZoneInfo(st["tz"])
        return {"station_id": st["id"], "computed_at": now.astimezone(tz).isoformat(timespec="seconds"),
                **api_energy._limited(lambda c: mismatch.collect(c, st["id"], tz, now))}
    return api_energy.cached(f"mismatch:{st['id']}", run, True)
