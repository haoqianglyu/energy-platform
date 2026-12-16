"""告警规则 id → 中文名（api 告警列表、agent 日报告警回顾共用；不依赖 FastAPI / 连接池）；一次性事件的规则集合。"""

import re

RULE_NAME = {"band_wide": "压力带偏宽", "cycles_high": "加卸载频繁", "pressure_low": "出口压力低", "point_stale": "测点无数据",
             "gateway_offline": "网关离线", "lora_offline": "LoRa 离线", "sensor_open": "传感器断线 / 超量程", "plug_off": "插座断电",
             "unregistered_device": "未登记设备上报", "config_push_failed": "配置下发失败", "ota_failed": "网关升级失败",
             # 库函数开的网关告警（deploy/db/init/99y-gateway-first-seen.sql，名称同告警标题）
             "gateway_new_ip": "网关来源 IP 变化", "gateway_hw_serial_dup": "网关硬件序列号重复",
             # 冷站模块（config/scenes/st-chiller-01.yaml）
             "chw_supply_high": "冷冻水供水温度过高", "chw_supply_low": "冷冻水供水过低（防冻）", "cw_supply_high": "冷却水进水温度过高",
             "cw_supply_very_high": "冷却水进水严重过高", "chw_flow_low": "冷冻水流量过低", "dt_low": "冷冻水温差过小",
             "approach_high": "冷却塔逼近度偏高", "tower_imbalance": "冷却塔出水不均", "heat_balance": "热平衡超限",
             "equip_fault": "设备故障停机"}

# 自动化规则（规则搭建做的）开的告警：rule = 'ur_<auto_rule.id>'，名字和说明在库里
USER_RULE = re.compile(r"ur_([1-9][0-9]{0,18})")
BUILTIN = frozenset(RULE_NAME) | frozenset(RULE_NAME.values())


def user_rules(c, alarms) -> dict[tuple[int, str], tuple[str, str]]:
    """alarms：一批（站 id, 规则编码）。返回 {（站 id, 'ur_<id>'）: (规则名, 现行版本的一句人话)}，只认本站发布过的规则。
    没有 ur_ 告警就不查库；规则表不在（迁移回退过、告警还留着）也不报错。"""
    want = {(sid, int(m[1])) for sid, r in alarms if (m := USER_RULE.fullmatch(r))}
    if not want or c.execute("SELECT to_regclass('public.auto_rule')").fetchone()[0] is None:
        return {}
    rows = c.execute("SELECT r.station_id, r.id, r.name, v.sentence FROM auto_rule r JOIN auto_rule_version v ON v.id = r.published_id "
                     "JOIN unnest(%s::bigint[], %s::numeric[]) w(sid, rid) ON w.sid = r.station_id AND w.rid = r.id",
                     ([s for s, _ in want], [r for _, r in want])).fetchall()
    return {(sid, f"ur_{i}"): (name, say) for sid, i, name, say in rows}


def rule_name(rule: str, user_name: str | None = None) -> str:
    """规则编码 → 给人看的名字。user_name = 自动化规则的名字；和内置规则的名字、编码一样时加「（自定义）」，别让人当成平台自带的。"""
    if m := USER_RULE.fullmatch(rule):
        return f"自定义规则 #{m[1]}" if not user_name else f"{user_name}（自定义）" if user_name in BUILTIN else user_name
    return RULE_NAME.get(rule, rule)


# 一次性事件的规则集合只有一份：newco/alarm_kinds.py（告警中心、日报 store.alarm_stats / insight 共用；产品决策 B1 也按它）
from .alarm_kinds import EVENT_RULES  # noqa: E402,F401
