"""告警按类型分两类（产品决策，99zi）：
- 状态类（默认）：条件成立时开、恢复时写 ended_at；「进行中」= ended_at IS NULL。
- 一次性事件（EVENT_RULES）：开出即结束（ended_at = started_at），没有「进行中 / 恢复」；
  「待处理」= 未确认且未关闭。前端同名常量在 web/src/lib/alarmKinds.js（tests/test_alarm_kinds.py 核对两边一致）。"""
import re

EVENT_RULES = frozenset({"gateway_new_ip"})
_EVENT_SQL = ", ".join(f"'{r}'" for r in sorted(EVENT_RULES))
assert all(re.fullmatch(r"[a-z][a-z0-9_]*", r) for r in EVENT_RULES)   # 直接拼进 SQL：只许安全字符


def is_event(rule: str | None) -> bool:
    return rule in EVENT_RULES


def unacked_event_sql(alias: str = "a") -> str:
    """事件类且未确认：不参与自动归档（没人看过的换 IP 告警不能被 7 天归档悄悄关掉）。"""
    p = f"{alias}." if alias else ""
    return f"({p}rule IN ({_EVENT_SQL}) AND {p}acked_at IS NULL)"


def pending_sql(alias: str = "a") -> str:
    """「需要处理」的条件：状态类 = 未恢复；事件类 = 未确认且未关闭（否则未确认的事件会从「当前」列表里消失）。"""
    p = f"{alias}." if alias else ""
    return f"({p}ended_at IS NULL OR ({p}rule IN ({_EVENT_SQL}) AND {p}acked_at IS NULL AND {p}closed_at IS NULL))"
