"""P2-11b 找设备的只读接口（第二期 AI 问询，规划 phase2-model-ai.md 2.4 节）。由 AI_CHAT=1 打开，默认关（关时 404）。

GET /api/sites/{site}/devices/find?q=   按用户说的词在本站设备里找，返回带分数的候选和「是否歧义」（打分见 newco/devfind.py）

依次查：开关（关 → 404）→ 平台管理员，或 platform_reader 登记的全站只读账号（问答 agent 用的 ai-chat，P2-12b 放宽；服务端查，
都不是 → 403；服务商、客户侧四个角色、AI 巡检账号对自己看得见的站也 403）→ 站点（api_ai._site：看不见 / 不存在、产品模块闸、年费许可闸）。
只读本站、在用的设备（已移出的不返回）；别名含手工的和学来的。q 在鉴权之后才校验（关着 / 越权时不管 q 对不对都先 404 / 403）。
"""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from . import api as A
from . import authz, devalias, devfind
from .api_ai import _site
from .apidoc import T, perm
from .device_types import DEVICE_TYPES
from .errors import ApiError

router = APIRouter()
# device_type 为空的老设备按 kind 给个类型名（10-schema 的 kind 取值）
KIND_NAMES = {"compressor": "空压机", "meter": "电表", "ai_module": "采集模块", "sensor": "传感器"}

DEVICES_SQL = """
SELECT d.id, d.code, d.name, d.device_type, d.kind, d.model, m.model_no, m.name, b.name, d.area_id,
       coalesce((SELECT array_agg(a.alias ORDER BY a.id) FROM device_alias a WHERE a.device_id = d.id), '{}'),
       d.measures_device_id
FROM device d LEFT JOIN device_model m ON m.id = d.model_id LEFT JOIN device_brand b ON b.id = m.brand_id
WHERE d.station_id = %s AND d.status <> 'retired'
ORDER BY d.id
"""


def _area_paths(c, station_id: int) -> dict[int, tuple[str, ...]]:
    """本站每个区域 id → 从上到下的名称路径（库里有防成环的触发器，这里再限 10 级兜底）。"""
    rows = {r[0]: (r[1], r[2]) for r in c.execute("SELECT id, parent_id, name FROM station_area WHERE station_id = %s",
                                                    (station_id,)).fetchall()}
    out = {}
    for aid in rows:
        path, cur = [], aid
        while cur in rows and len(path) < 10:
            path.append(rows[cur][1])
            cur = rows[cur][0]
        out[aid] = tuple(reversed(path))
    return out


def load_devices(c, station_id: int) -> list[devfind.Device]:
    """一个站在用的设备 → devfind 的输入。"""
    areas = _area_paths(c, station_id)
    out = []
    for did, code, name, dtype, kind, model, model_no, model_name, brand, area_id, aliases, measures in c.execute(
            DEVICES_SQL, (station_id,)).fetchall():
        models = tuple(dict.fromkeys(x for x in (model, model_no, model_name, brand) if x))
        out.append(devfind.Device(id=did, code=code, name=name, aliases=tuple(aliases), model=models,
                                  type_name=DEVICE_TYPES.get(dtype or "") or KIND_NAMES.get(kind, ""),
                                  area_path=areas.get(area_id, ()), measures=measures))
    return out


# ---------- 模型 ----------
def _F(desc: str, **kw):
    return Field(description=desc, **kw)


class FindReason(BaseModel):
    field: Literal["name", "alias", "code", "type", "model", "area"] = _F("命中的是哪类信息：名称 / 别名 / 位号 / 类型 / 型号 / 区域")
    match: Literal["exact", "pinyin", "initials", "pinyin_fuzzy", "homophone", "contains", "fuzzy", "part"] = _F(
        "怎么命中的：exact 完全一致；pinyin / initials 拼音全拼 / 首字母；pinyin_fuzzy 拼音有错字；homophone 同音字；"
        "contains 说的是它的一部分；fuzzy 错别字；part 是整句话里的一段（例：区域 + 类型）")
    text: str = _F("命中的那条信息原文")


class FindCandidate(BaseModel):
    device_id: int = _F("设备（device.id）")
    code: str = _F("位号")
    name: str = _F("设备名称")
    type_name: str = _F("类型中文名（未知为空）")
    area: list[str] = _F("所在区域，从上到下（没有为空）")
    aliases: list[str] = _F("别名（手工的和学来的）")
    score: float = _F("0–1，越高越像")
    reasons: list[FindReason] = _F("命中原因")


_EX = {"status": "unique", "candidates": [{
    "device_id": 101, "code": "ac-2", "name": "2号空压机", "type_name": "空压机", "area": ["1号楼", "3号车间"], "aliases": ["老二"],
    "score": 1.0, "reasons": [{"field": "alias", "match": "exact", "text": "老二"}]}]}


class FindOut(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [_EX]})
    status: Literal["unique", "ambiguous", "none"] = _F(
        "unique = 可以直接用第一名；ambiguous = 不止一台对得上，或唯一那台还拿不准，要让用户在候选里点；none = 没找到")
    candidates: list[FindCandidate] = _F(f"候选，分数从高到低，最多 {devfind.LIMIT} 个")


_ERRS = {401: {"description": "未登录或会话过期"},
         402: {"description": "年费许可已停（license_suspended，LICENSE_ENFORCE=1 时）"},
         403: {"description": "不是平台管理员、也不是全站只读账号（问答目前只给平台用），站不在管辖范围，或没开通诊断报告模块（product_not_enabled）"},
         404: {"description": "功能未开启（AI_CHAT），或站不存在"},
         422: {"description": f"q 去首尾空白后为空或超过 {devfind.MAX_Q} 个字（validation_failed）"}}


@router.get("/api/sites/{site}/devices/find", tags=[T.AI], response_model=FindOut, summary="找设备（AI 问询）", responses=_ERRS,
            openapi_extra={"x-permission": {**perm.platform()["x-permission"],
                                            "text": "可调用：平台管理员（全平台）、全站只读账号（platform_reader 登记的问答账号 ai-chat）。"},
                           "x-rate-limit": "无单独限流（走全局会话鉴权）。"})
def device_find(site: Annotated[str, Path(description="站 code 或 id")], request: Request,
                q: str | None = Query(None, description=f"用户说的设备，例：「老二」「2 号空压机」「3 号车间的空压机」"
                                                                       f"「kyj」；去首尾空白后 1–{devfind.MAX_Q} 个字")):
    """按用户说的词在本站在用的设备里找（名称、位号、别名、类型、型号、区域；支持拼音全拼 / 首字母、中文数字、错别字），
    给出带分数的候选和是否歧义。说了设备类型（空压机、冷机、水泵……）时只给这类设备，不给计量它的电表；全站该类型只有一台时直接认定。只读，不写别名、不记审计。"""
    if not devalias.enabled():
        raise ApiError(404, "AI 问询未开启", "not_found")
    if not request.state.user.get("platform_reader"):   # 全站只读账号（P2-12c 会话校验时查出）放行，其余只给平台管理员
        with A.pool.connection() as c:
            authz.principal(c, request).require_platform_admin("找设备和 AI 问询目前只给平台管理员")
    st = _site(request, site)
    q = (q or "").strip()
    if not q or len(q) > devfind.MAX_Q or not devfind.key(q):
        raise ApiError(422, [{"loc": ["query", "q"], "msg": f"q 要 1–{devfind.MAX_Q} 个字", "type": "value_error"}], "validation_failed")
    with A.pool.connection() as c:
        devices = load_devices(c, st["id"])
    status, cands = devfind.pick(q, devices)
    return {"status": status, "candidates": [{
        "device_id": x.device.id, "code": x.device.code, "name": x.device.name, "type_name": x.device.type_name,
        "area": list(x.device.area_path), "aliases": list(x.device.aliases), "score": x.score, "reasons": list(x.reasons)}
        for x in cands]}
