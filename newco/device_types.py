"""设备类型与标准测点 key 字典（方案 v3 修订 §2.2 / §2.3）。key 冻结、不引入别名；新增 key 必须先在这里登记。

device.device_type 只允许下面这些值（90-generic.sql 显式回填；ingest / api 不按 kind 推断）。
开关后面的新类型 / 新 key 不进 DEVICE_TYPES / KEYS，放 GATED_TYPES / GATED_KEYS，按开关取 types() / keys()（P2-03a）。
"""
from __future__ import annotations

import os

DEVICE_TYPES = {
    "compressor": "空压机", "power_meter": "电表", "ai_module": "采集模块", "pressure_sensor": "压力变送器",
    "th_sensor": "温湿度传感器", "lora_node": "LoRa 采集节点", "lora_gateway": "LoRa 网关", "smart_plug": "智能插座",
    "power_supply": "电源", "pump": "水泵", "chiller": "冷机",
    "cooling_tower": "冷却塔", "flow_meter": "流量计",
}

# key → (单位, 说明)
KEYS = {
    # power_meter
    "p_total": ("kW", "总有功功率"), "p_a": ("kW", ""), "p_b": ("kW", ""), "p_c": ("kW", ""),
    "q_total": ("kvar", "总无功功率"), "pf_total": ("", "总功率因数"),
    "u": ("V", "电压（单相表）"), "i": ("A", "电流（单相表）"),
    "u_ab": ("V", ""), "u_bc": ("V", ""), "u_ca": ("V", ""), "u_a": ("V", ""), "u_b": ("V", ""), "u_c": ("V", ""),
    "i_a": ("A", ""), "i_b": ("A", ""), "i_c": ("A", ""),
    "freq": ("Hz", "频率"), "energy_imp_kwh": ("kWh", "正向有功总电能（计数器）"),
    # 反向有功（12-15 登记）：用能分析仍只按正向算；「总 / 组合有功」各厂有正加反、正减反两种算法，没定口径前不登记
    "energy_exp_kwh": ("kWh", "反向有功总电能（计数器）"),
    # 压力（挂在采集模块或变送器上，表压）
    "p_tank": ("MPa", "储气罐压力"), "p_outlet": ("MPa", "出口压力"),
    # 水泵进 / 出口压力（12-04 登记）：不用 p_outlet，那是空压站出口压力（pressure_low 告警、实时页下限都按它）
    "p_suction": ("MPa", "进口压力"), "p_discharge": ("MPa", "出口压力（水泵）"),
    # th_sensor
    "temp_c": ("°C", "温度"), "rh_pct": ("%", "相对湿度"), "p_atm_kpa": ("kPa", "大气压"), "battery_pct": ("%", "电池电量"),
    # LoRa 链路质量（11-12 登记）
    "rssi_dbm": ("dBm", "上行 RSSI（网关侧最好的一路）"), "snr_db": ("dB", "上行 SNR"),
    # smart_plug（11-12 登记）
    "power_on": ("", "插座通电 1 / 断电 0（只读）"),
    # 冷站（11-12 登记；方案 v3 修订 §2.3 预留的 chiller / pump key + 控制器常见量）
    "run": ("", "运行 1 / 停 0"), "fault": ("", "故障 1 / 正常 0"), "fault_code": ("", "故障代码"),
    "rla_pct": ("%", "电流负载率 %RLA"), "chw_supply_c": ("°C", "冷冻水供水温度"), "chw_return_c": ("°C", "冷冻水回水温度"),
    "cw_supply_c": ("°C", "冷却水供水温度（塔 → 主机）"), "cw_return_c": ("°C", "冷却水回水温度（主机 → 塔）"),
    "chw_sp_c": ("°C", "冷冻水出水设定"), "evap_sat_c": ("°C", "蒸发饱和温度"), "cond_sat_c": ("°C", "冷凝饱和温度"),
    "discharge_c": ("°C", "排气温度"), "run_hours": ("h", "累计运行小时（计数器）"), "starts": ("次", "累计启动次数（计数器）"),
    "freq_hz": ("Hz", "变频器输出频率"), "flow_m3h": ("m³/h", "瞬时流量"), "vol_total_m3": ("m³", "累计流量（计数器）"),
    "tower1_out_c": ("°C", "1# 冷却塔出水温度"), "tower2_out_c": ("°C", "2# 冷却塔出水温度"), "dp_kpa": ("kPa", "供回水压差"),
}

# ---------- 开关后面的类型和 key（P2-03a）----------
# 按开关名分组；开关读法同 ENERGY_CONFIG（环境变量 == "1" 才算开，默认关）。关着时 types() / keys() 与 DEVICE_TYPES / KEYS 完全相同。
# 不直接进 DEVICE_TYPES：tests/test_registry.py 的 test_device_types_in_seed 要求 DEVICE_TYPES 的每个类型都在 99p 的类别种子里，
# 而 room_thermostat 的类别在 deploy/db/seed/room-thermostat.sql（打开 CATEGORY_FORMS 前手工执行），不在迁移里。
GATED_TYPES: dict[str, dict[str, str]] = {
    "CATEGORY_FORMS": {"room_thermostat": "房间温控器"},
}
# 房间温控器 5 个标准点：室温沿用已有的 temp_c，另外 4 个是新 key。值的约定（模式 / 风速各档的取值）写进《型号与点表规范》（P2-08a）。
GATED_KEYS: dict[str, dict[str, tuple[str, str]]] = {
    "CATEGORY_FORMS": {
        "room_sp_c": ("°C", "房间设定温度"),
        "on_off": ("", "开机 1 / 关机 0（温控器开关）"),
        "hvac_mode": ("", "运行模式（制冷 / 制热 / 通风等，取值按规范）"),
        "fan_speed": ("", "风速档位（取值按规范）"),
    },
}
# 温控器点表必须带的 5 个点（室温、设定温度、开关、模式、风速）：CATEGORY_FORMS 开时发布 thermostat 表单族的点表要齐（P2-03b）。
# 只此一份：REQUIRED_KEYS["room_thermostat"] 引用它（P2-08a 补）。
THERMOSTAT_KEYS = ("temp_c", "room_sp_c", "on_off", "hvac_mode", "fan_speed")


def enabled(flag: str) -> bool:
    return os.environ.get(flag, "0") == "1"


def types() -> dict[str, str]:
    """DEVICE_TYPES 加上开关已打开的 GATED_TYPES。按类型取中文名用它（api.py 设备列表 / 测点分组）。"""
    on = [v for f, v in GATED_TYPES.items() if enabled(f)]
    return DEVICE_TYPES if not on else {**DEVICE_TYPES, **{k: n for v in on for k, n in v.items()}}


def keys() -> dict[str, tuple[str, str]]:
    """KEYS 加上开关已打开的 GATED_KEYS。点表的标准 key 校验用它（registry.point_issues：发布校验和上传预演）。"""
    on = [v for f, v in GATED_KEYS.items() if enabled(f)]
    return KEYS if not on else {**KEYS, **{k: u for v in on for k, u in v.items()}}


STALE_MIN_S = 60


def stale_s(expected_interval_s: float | None) -> float:
    """测点超时阈值 = max(60, 3 × 预期周期)（方案 v3 修订 §3.4：旧测点周期 1 s，阈值仍是 60 s，行为不变）。"""
    return max(STALE_MIN_S, 3 * float(expected_interval_s or 1))


# 每个型号类别必须有的标准测点（《型号与点表规范》docs/model-profile-spec.md 第 3 项；规划问题 N8：放代码、不加库列）。
# 不在表里的类别（采集模块、LoRa 节点等通用采集件、网关、暂无点表的资产类）不查。改这里要同一个 PR 改规范文档和 lint 快照。
REQUIRED_KEYS = {
    "power_meter": ("p_total", "energy_imp_kwh"),   # 有功功率、正向有功电能
    "th_sensor": ("temp_c", "rh_pct"),               # 温度、湿度
    "flow_meter": ("flow_m3h",),
    "smart_plug": ("power_on",),
    "vfd": ("run", "freq_hz"),
    "chiller": ("run", "chw_supply_c", "chw_return_c"),
    # 开关后面的类别：只查当前字典 keys() 里有的点（CATEGORY_FORMS 关时 4 个新 key 本来就过不了发布校验，lint 不再要求，只剩 temp_c）
    "room_thermostat": THERMOSTAT_KEYS,
}

# 不要求写量程的标准测点（规范第 5 项「模拟量」之外）：开关量、状态 / 故障码、累计计数器、档位 / 模式
NO_RANGE_KEYS = frozenset({"run", "fault", "fault_code", "power_on", "on_off", "hvac_mode", "fan_speed",
                           "energy_imp_kwh", "energy_exp_kwh", "run_hours", "starts", "vol_total_m3"})
