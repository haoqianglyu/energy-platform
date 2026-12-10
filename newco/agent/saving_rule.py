"""节省量「可忽略」的判定（产品决策 A1，2026-12-09）：网页 / markdown / JSON 只用这一个判定。

- 按区间上限判、严格小于；有电价（有年省电费）只按金额：上限 < NEGLIGIBLE_SAVING_YUAN 元；没有电价才按电量：上限 < NEGLIGIBLE_SAVING_KWH kWh。
- 用未取整的原始值先判、再格式化（取数工具 estimate_saving / estimate_leak 在取整前调用，结果随候选带出）。
- 可忽略的条目保留，节省一栏只写 negligible_text()，不出区间数字；不计入节省合计，排在节省机会最后。
阈值是具名常量，不做配置。
"""
from __future__ import annotations

import math

NEGLIGIBLE_SAVING_YUAN = 10
NEGLIGIBLE_SAVING_KWH = 10


def _top(v) -> float | None:
    """数或 [下限, 上限] → 上限；不是有限数 → None。"""
    xs = v if isinstance(v, (list, tuple)) else [v]
    if not xs or not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in xs):
        return None
    return max(xs)


def saving_negligible(kwh_per_year, cny_per_year) -> bool:
    if (cny := _top(cny_per_year)) is not None:
        return cny < NEGLIGIBLE_SAVING_YUAN
    kwh = _top(kwh_per_year)
    return kwh is not None and kwh < NEGLIGIBLE_SAVING_KWH


def negligible_text(cny_per_year) -> str:
    """节省一栏的写法：按金额判的写「元」，没有电价按电量判的写「kWh」。"""
    if _top(cny_per_year) is not None:
        return f"可忽略（年省不足 {NEGLIGIBLE_SAVING_YUAN} 元）"
    return f"可忽略（年省不足 {NEGLIGIBLE_SAVING_KWH} kWh）"
