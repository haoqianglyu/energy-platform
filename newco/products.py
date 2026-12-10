"""产品模块（P1-11，规划 3.4 条目 1 最小版）：energy 能源管理 / ops 设备运维。记在许可上（station_license.products，99zk）。

- 当前生效那一行许可的 products = 项目开通的模块；续费 / 改到期日不带模块时沿用当前那一行，加购 = 追加一行、起止日期对齐。
- 没有许可行的项目（跟进阶段「未开通」，或已交付却没有许可）：许可里的 products 为 null；按模块拦截时不拦
  （阶段、许可另有各自的闸），站点列表给它的「开通模块」也按两个都开，菜单和拦截同一口径。
- 页面归属（产品决策：按规划 3.4 的表；「先」= 以后可能调整，所以只在 PAGE_PRODUCT 一处定义，接口和前端都从这里来）：
    能源管理：用能分析（尚未实现，P1-15/16 接入时用 page = "energy_analysis"）
    设备运维：实时监控（含工艺图、2D / 3D 孪生，page = "realtime"）、诊断报告（AI 巡检和日报，page = "report"）
    公共页（总览、告警、历史曲线）和底座（项目、网关、设备、点表、账号、实时数据、历史数据）不在表里 = 不拦。
- 拦截：check(c, 站, page)，放在接口的鉴权 / 可见范围检查之后。总开关 PRODUCT_ENFORCE（默认 0 = 不拦，读法同 PROJECT_STAGE_ENFORCE），
  每次请求读环境变量；开时项目没开通该页所属模块 → 403 product_not_enabled「该项目未开通设备运维模块」。
  用 403 不用 402：402 已专指年费许可停服（前端遇 402 显示续费说明），没开通模块不是欠费，是这个项目不含这部分功能。
"""
from __future__ import annotations

import os

from .errors import ApiError

PRODUCTS = ("energy", "ops")
NAMES = {"energy": "能源管理", "ops": "设备运维"}
PAGE_PRODUCT: dict[str, str] = {
    "energy_analysis": "energy",   # 用能分析（P1-15/16）
    "realtime": "ops",             # 实时监控：/api/realtime、数字孪生 /api/stations/{id}/twin/*
    "report": "ops",               # 诊断报告：/api/sites/{site}/ai/*（AI 巡检和日报）
}
ERROR_CODE = "product_not_enabled"


def enforce() -> bool:
    return os.environ.get("PRODUCT_ENFORCE", "0").strip().lower() in ("1", "true", "yes", "on")


def normalize(values) -> list[str]:
    """去重、按 PRODUCTS 的顺序排；空、或有不认识的值 → ValueError。"""
    vals = list(values or [])
    bad = [v for v in vals if v not in PRODUCTS]
    if bad or not vals:
        raise ValueError(f"products: 只能是 {'、'.join(PRODUCTS)} 中的一个或多个" + (f"，不认识 {bad}" if bad else ""))
    return [p for p in PRODUCTS if p in vals]


def effective(products) -> list[str]:
    """项目开通的模块：有许可行 = 那一行的 products；没有许可行（None）= 不拦，按两个都开。"""
    return list(PRODUCTS) if products is None else [p for p in PRODUCTS if p in products]


def allowed(products, page: str) -> bool:
    """products = 当前许可行的模块（None = 没有许可行）。page 不在归属表里 = 公共页，总是可以。"""
    need = PAGE_PRODUCT.get(page)
    return need is None or need in effective(products)


def check(c, station_id: int, page: str) -> None:
    """闸：PRODUCT_ENFORCE=1 且项目没开通 page 所属模块 → 403 product_not_enabled。开关关着时不查库；站不存在不管（接口自己报）。"""
    if page not in PAGE_PRODUCT:
        raise KeyError(f"page {page!r} 不在 products.PAGE_PRODUCT 里")   # 写错页面名在开发期就报出来，不默默放行
    if not enforce():
        return
    row = c.execute("SELECT products FROM station_license_products WHERE station_id = %s", (station_id,)).fetchone()
    if row is None or allowed(row[0], page):
        return
    need = PAGE_PRODUCT[page]
    raise ApiError(403, f"该项目未开通{NAMES[need]}模块", ERROR_CODE)
