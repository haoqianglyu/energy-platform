"""告警规则 id → 中文名（api 告警列表、agent 日报告警回顾共用；不依赖 FastAPI / 连接池）；一次性事件的规则集合。"""

RULE_NAME = {"band_wide": "压力带偏宽", "cycles_high": "加卸载频繁", "pressure_low": "出口压力低", "point_stale": "测点无数据",
             "gateway_offline": "网关离线", "lora_offline": "LoRa 离线", "sensor_open": "传感器断线 / 超量程", "plug_off": "插座断电",
             "unregistered_device": "未登记设备上报", "config_push_failed": "配置下发失败",
             # 库函数开的网关告警（deploy/db/init/99y-gateway-first-seen.sql，名称同告警标题）
             "gateway_new_ip": "网关来源 IP 变化", "gateway_hw_serial_dup": "网关硬件序列号重复",
             # 冷站模块（config/scenes/st-chiller-01.yaml）
             "chw_supply_high": "冷冻水供水温度过高", "chw_supply_low": "冷冻水供水过低（防冻）", "cw_supply_high": "冷却水进水温度过高",
             "cw_supply_very_high": "冷却水进水严重过高", "chw_flow_low": "冷冻水流量过低", "dt_low": "冷冻水温差过小",
             "approach_high": "冷却塔逼近度偏高", "tower_imbalance": "冷却塔出水不均", "heat_balance": "热平衡超限",
             "equip_fault": "设备故障停机"}

# 一次性事件：某一刻发生的事，不是会恢复的状态（产品决策 B1）。只在发生当天的日报里计数、进回顾、喂给 AI；
# 不算「进行中」；时间线不写「仍在持续」。gateway_hw_serial_dup 描述的是持续状态，不在这里。
EVENT_RULES = frozenset({"gateway_new_ip"})
