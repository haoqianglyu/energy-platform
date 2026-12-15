"""型号 / 品牌的可见范围「公共 + 自己私有」（P2-06a，规划 phase2-model-ai.md 2.2、问题 N5）。所有读型号库的入口只用这里的条件。

库（99zw）：device_model.owner_agent_id（空 = 平台）+ visibility（public / private）；device_brand.owner_agent_id（空 = 公共品牌）。
谁看得见：平台管理员看全部；其他人看公共的，加上归属在自己管辖的服务商（agent_admin 的 agent_ids）名下的私有型号 / 品牌；
客户侧角色没有服务商，只看公共的。按 id 直接用看不见的型号 / 品牌 → 403；不存在的也 403（同 authz.Principal.missing_status：
非平台账号看不出 id 存不存在），平台管理员照旧由各接口按原样处理。
按站显示的地方（孪生底图）「自己」= 该站的服务商：model_sql 的 own 换成站的 agent_id。
不受开关 AGENT_MODELS 管：它是隔离边界，关开关不能让私有型号漏出来；库里还没有私有行（P2-06b 才建），过滤不改变现有结果。
"""
from __future__ import annotations

import os

from .errors import ApiError


def agent_models() -> bool:
    """开关 AGENT_MODELS（默认关）：服务商能不能建、改自己的私有型号（P2-06b）。只管写，不管可见范围。"""
    return os.environ.get("AGENT_MODELS", "0") == "1"


def owners(who) -> list[int] | None:
    """who = authz.Principal 或 AdminScope。None = 不过滤（平台管理员）；否则 = 算「自己的」服务商 id（可能为空）。"""
    platform = who.is_platform_admin if hasattr(who, "is_platform_admin") else who.kind == "platform"
    return None if platform else sorted(who.agent_ids)


def args(who) -> dict:
    """配合 model_sql / brand_sql / mine_sql 默认参数名的查询参数。"""
    own = owners(who) or []
    return {"vis_own": own, "vis_mine": own if agent_models() else []}


def model_sql(m: str = "m", own: str = "%(vis_own)s") -> str:
    """型号 m 可见：公共，或归属在 own（bigint 数组的 SQL 表达式）里。"""
    return f"({m}.visibility = 'public' OR {m}.owner_agent_id = ANY(CAST({own} AS bigint[])))"


def mine_sql(m: str = "m", own: str = "%(vis_mine)s") -> str:
    """型号 m 是自己的私有型号：看得到草稿、停用的，也能改。转成公共的不算（owner_agent_id 只剩署名）。
    开关 AGENT_MODELS 关着时 vis_mine 是空的、恒为假：开过再关，读写都和没做这个功能时一样（启用的私有型号仍按 model_sql 看得到）。"""
    return f"({m}.visibility = 'private' AND {m}.owner_agent_id = ANY(CAST({own} AS bigint[])))"


def brand_sql(b: str = "b", own: str = "%(vis_own)s") -> str:
    return f"({b}.owner_agent_id IS NULL OR {b}.owner_agent_id = ANY(CAST({own} AS bigint[])))"


def _require(c, who, table: str, cond: str, oid: int | None, what: str) -> None:
    own = owners(who)
    if own is None or oid is None:
        return
    r = c.execute(f"SELECT {cond} FROM {table} WHERE id = %(id)s", {"id": oid, "vis_own": own}).fetchone()
    if not r or not r[0]:
        raise ApiError(403, f"没有权限使用这个{what}", "out_of_scope")


def require_model(c, who, model_id: int | None) -> None:
    """who 看不见或不存在 → 403；看得见、平台管理员 → 什么都不做。"""
    _require(c, who, "device_model m", model_sql(), model_id, "型号")


def require_brand(c, who, brand_id: int | None) -> None:
    """开关 AGENT_MODELS 开时，停用的公共品牌当作不存在（403），除非这家已经有它的型号或设备（本来就看得到名字）。"""
    cond = brand_sql()
    if agent_models():
        cond += (" AND (b.status = 'active' OR b.owner_agent_id IS NOT NULL OR EXISTS (SELECT 1 FROM device_model m WHERE m.brand_id = b.id AND "
                 "(m.visibility = 'private' AND m.owner_agent_id = ANY(CAST(%(vis_own)s AS bigint[])) "
                 "OR EXISTS (SELECT 1 FROM device_asset a WHERE a.model_id = m.id AND a.agent_id = ANY(CAST(%(vis_own)s AS bigint[]))))))")
    _require(c, who, "device_brand b", cond, brand_id, "品牌")


def mine_brand_sql(b: str = "b", own: str = "%(vis_mine)s") -> str:
    return f"({b}.owner_agent_id = ANY(CAST({own} AS bigint[])))"


def is_mine(c, who, model_id: int) -> bool:
    return bool(c.execute(f"SELECT 1 FROM device_model m WHERE m.id = %(id)s AND {mine_sql()}", {"id": model_id, **args(who)}).fetchone())


def require_owner(c, agent_id: int | None, model_ids) -> None:
    """写侧：型号要配进 agent_id（目标站的服务商 / 分配给的服务商）名下时，私有型号的归属必须就是它，平台管理员也一样 → 否则 403。
    这样「别家的私有型号落进某服务商名下」的状态造不出来，已经配在看得见的站里的设备、台账（device.model 等）读的时候就不用再过滤。"""
    ids = sorted({i for i in model_ids if i is not None})
    if ids and c.execute("SELECT 1 FROM device_model WHERE id = ANY(%s) AND visibility = 'private' "
                         "AND owner_agent_id IS DISTINCT FROM %s LIMIT 1", (ids, agent_id)).fetchone():
        raise ApiError(403, "私有型号只能配进所属服务商的项目", "out_of_scope")
