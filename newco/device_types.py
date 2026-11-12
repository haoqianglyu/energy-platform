"""设备类型与标准测点 key 字典（方案 v3 修订 §2.2 / §2.3）。key 冻结、不引入别名；新增 key 必须先在这里登记。

device.device_type 只允许下面这些值（90-generic.sql 显式回填；ingest / api 不按 kind 推断）。
"""
from __future__ import annotations

DEVICE_TYPES = {
    "compressor": "空压机", "power_meter": "电表", "ai_module": "采集模块", "pressure_sensor": "压力变送器",
    "th_sensor": "温湿度传感器", "lora_node": "LoRa 采集节点", "lora_gateway": "LoRa 网关", "smart_plug": "智能插座",
    "power_supply": "电源", "pump": "水泵", "chiller": "冷机",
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
    # 压力（挂在采集模块或变送器上，表压）
    "p_tank": ("MPa", "储气罐压力"), "p_outlet": ("MPa", "出口压力"),
    # th_sensor
    "temp_c": ("°C", "温度"), "rh_pct": ("%", "相对湿度"), "p_atm_kpa": ("kPa", "大气压"), "battery_pct": ("%", "电池电量"),
    # LoRa 链路质量（11-12 登记）
    "rssi_dbm": ("dBm", "上行 RSSI（网关侧最好的一路）"), "snr_db": ("dB", "上行 SNR"),
    # smart_plug（11-12 登记）
    "power_on": ("", "插座通电 1 / 断电 0（只读）"),
}

STALE_MIN_S = 60


def stale_s(expected_interval_s: float | None) -> float:
    """测点超时阈值 = max(60, 3 × 预期周期)（方案 v3 修订 §3.4：旧测点周期 1 s，阈值仍是 60 s，行为不变）。"""
    return max(STALE_MIN_S, 3 * float(expected_interval_s or 1))
