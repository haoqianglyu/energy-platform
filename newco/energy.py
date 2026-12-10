"""用电分类的口径参数（P1-13a 先放配置，P1-15 用能分析计算时用）。

「分表之和超过总表」按时段电量判（决策 #10）：容差 = max(总表电量 × 比例, 下限 kWh)；
差值在 −容差..0 之间未分项显示 0、不提示，低于 −容差提示「分表之和超过总表，请检查」；实时功率不做此提示。
比例和下限由环境变量配置，缺省 2 % 和 1 kWh；值不合法时用缺省值。
"""
from __future__ import annotations

import logging
import os

log = logging.getLogger("energy")
TOL_PCT_ENV, TOL_MIN_ENV = "ENERGY_OVER_TOTAL_TOL_PCT", "ENERGY_OVER_TOTAL_TOL_MIN_KWH"
TOL_PCT_DEFAULT, TOL_MIN_DEFAULT = 2.0, 1.0


def _env(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        v = float(raw)
    except ValueError:
        v = -1.0
    if not 0 <= v < float("inf"):
        log.warning("%s=%r 不合法，用缺省值 %s", name, raw, default)
        return default
    return v


def over_total_tolerance_kwh(total_kwh: float) -> float:
    """分表之和超过总表的容差（kWh）：max(总表电量 × 比例 / 100, 下限)。"""
    return max(abs(total_kwh) * _env(TOL_PCT_ENV, TOL_PCT_DEFAULT) / 100.0, _env(TOL_MIN_ENV, TOL_MIN_DEFAULT))
