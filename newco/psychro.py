"""湿空气小工具（冷站模拟器和平台派生测点共用）。"""
from __future__ import annotations

import math


def wet_bulb_stull(t_c: float, rh_pct: float) -> float:
    """湿球温度（℃），Stull (2011, J. Appl. Meteor. Climatol.) 经验式：标准大气压附近，RH 5–99 %、T −20–50 ℃，
    平均绝对误差 < 0.3 K（个别工况误差可到约 1 K）。"""
    T, RH = float(t_c), max(1.0, min(100.0, float(rh_pct)))
    return (T * math.atan(0.151977 * math.sqrt(RH + 8.313659)) + math.atan(T + RH) - math.atan(RH - 1.676331)
            + 0.00391838 * RH ** 1.5 * math.atan(0.023101 * RH) - 4.686035)
