"""项目阶段（P1-07）：跟进 lead → 已签合同 signed → 已交付 delivered（station.stage，99zj-project-stage.sql）。

- 审核通过走哪条路由开关 PROJECT_STAGE_FLOW 决定（默认 0 = 原流程：5 参数库函数，必须带许可日期、通过时建许可、站为 delivered；
  1 = approve_project_lead，跟进、不建许可）。和拦截开关分开（产品决策）。前端从 GET /api/admin/me 的 features.project_stage_flow 读。
- 流转只走库函数：approve_project_lead（审核通过 = 跟进，不建许可）、sign_project（建付费许可）、mark_project_delivered；
  接口在同一事务里写操作日志（project.approve / project.sign / project.deliver，detail 带 from_stage / to_stage）。
- 拦截：跟进阶段的项目不能配置网关和设备。check() 放在这些写接口里权限 / 可见范围检查之后、业务校验之前：
  登记网关、生成开通包、启用网关、切换配置来源；配入设备、移回设备（同配入）、改设备配置、更换设备、增删改总线；
  提交配置版本、下发、回滚。读接口、停用网关、移出设备、报废不拦（要能清理）。
  另外跟进阶段续费 / 改到期日一律 409（许可只能经签合同建），不受开关影响。总开关 PROJECT_STAGE_ENFORCE（默认 0 = 不拦，读法同 LICENSE_ENFORCE），每次请求读环境变量。
- 跟进超期只提醒、不自动处理：天数 PROJECT_LEAD_REMIND_DAYS（默认 90），项目接口给 lead_days / lead_overdue，展示放 P1-08。
"""
from __future__ import annotations

import logging
import os
from datetime import date, datetime

from .errors import ApiError

log = logging.getLogger(__name__)
STAGES = ("lead", "signed", "delivered")
STAGE_NAMES = {"lead": "跟进", "signed": "已签合同", "delivered": "已交付"}
ERROR_CODE = "project_lead"
MESSAGE = "项目还在跟进阶段，签合同后才能配置网关和设备"
DEFAULT_REMIND_DAYS = 90
_warned: set[str] = set()


def _on(name: str) -> bool:
    return os.environ.get(name, "0").strip().lower() in ("1", "true", "yes", "on")


def enforce() -> bool:
    return _on("PROJECT_STAGE_ENFORCE")


def flow() -> bool:
    """审核通过 = 跟进（不建许可）。关时审核通过照旧（必须带许可日期）。"""
    return _on("PROJECT_STAGE_FLOW")


def remind_days() -> int:
    raw = os.environ.get("PROJECT_LEAD_REMIND_DAYS", "").strip()
    if not raw:
        return DEFAULT_REMIND_DAYS
    try:
        n = int(raw)
        if n > 0:
            return n
    except ValueError:
        pass
    if raw not in _warned:   # 同一个坏值只记一次日志，不每个请求刷屏
        _warned.add(raw)
        log.warning("PROJECT_LEAD_REMIND_DAYS=%r 不是正整数，按 %s 天", raw, DEFAULT_REMIND_DAYS)
    return DEFAULT_REMIND_DAYS


def _raise_if_lead(row) -> None:
    if row and row[0] == "lead":
        raise ApiError(409, MESSAGE, ERROR_CODE)


def check(c, station_id: int | None) -> None:
    """闸：PROJECT_STAGE_ENFORCE=1 且项目在跟进阶段 → 409 project_lead。开关关着时不查库；站不存在不管（由接口自己报 404）。"""
    if not enforce() or station_id is None:
        return
    _raise_if_lead(c.execute("SELECT stage FROM station WHERE id = %s", (station_id,)).fetchone())


def info(stage: str, since: datetime | None, contract_no: str | None, signed_on: date | None, delivered_on: date | None,
         today: date, internal: bool) -> dict:
    """项目接口里的阶段字段。lead_days = 进入跟进阶段到今天（北京时间）的天数，只在跟进阶段给；合同编号只给平台 / 本服务商。"""
    lead_days = None
    if stage == "lead" and since is not None:
        from .license import TZ
        lead_days = max(0, (today - since.astimezone(TZ).date()).days)
    d = {"stage": stage, "stage_name": STAGE_NAMES.get(stage, stage), "stage_since": since.isoformat() if since else None,
         "signed_on": signed_on.isoformat() if signed_on else None,
         "delivered_on": delivered_on.isoformat() if delivered_on else None,
         "lead_days": lead_days, "lead_overdue": lead_days is not None and lead_days > remind_days()}
    if internal:
        d["contract_no"] = contract_no
    return d
