// 标准测点 key 的中文名和单位（照 newco/device_types.py KEYS 抄，那边留空的这里补了说明）。
// 只用来在型号详情的点表里显示名称；发布校验以后端为准，字典改动要两边一起改。
export const KEYS = {
  p_total: ['kW', '总有功功率'], p_a: ['kW', 'A 相有功功率'], p_b: ['kW', 'B 相有功功率'], p_c: ['kW', 'C 相有功功率'],
  q_total: ['kvar', '总无功功率'], pf_total: ['', '总功率因数'], u: ['V', '电压（单相表）'], i: ['A', '电流（单相表）'],
  u_ab: ['V', 'AB 线电压'], u_bc: ['V', 'BC 线电压'], u_ca: ['V', 'CA 线电压'], u_a: ['V', 'A 相电压'], u_b: ['V', 'B 相电压'], u_c: ['V', 'C 相电压'],
  i_a: ['A', 'A 相电流'], i_b: ['A', 'B 相电流'], i_c: ['A', 'C 相电流'], freq: ['Hz', '频率'], energy_imp_kwh: ['kWh', '正向有功总电能（计数器）'], energy_exp_kwh: ['kWh', '反向有功总电能（计数器）'],
  p_tank: ['MPa', '储气罐压力'], p_outlet: ['MPa', '出口压力'],
  temp_c: ['°C', '温度'], rh_pct: ['%', '相对湿度'], p_atm_kpa: ['kPa', '大气压'], battery_pct: ['%', '电池电量'],
  rssi_dbm: ['dBm', '上行 RSSI'], snr_db: ['dB', '上行 SNR'], power_on: ['', '插座通电 1 / 断电 0'],
  run: ['', '运行 1 / 停 0'], fault: ['', '故障 1 / 正常 0'], fault_code: ['', '故障代码'], rla_pct: ['%', '电流负载率 %RLA'],
  chw_supply_c: ['°C', '冷冻水供水温度'], chw_return_c: ['°C', '冷冻水回水温度'], cw_supply_c: ['°C', '冷却水供水温度'], cw_return_c: ['°C', '冷却水回水温度'],
  chw_sp_c: ['°C', '冷冻水出水设定'], evap_sat_c: ['°C', '蒸发饱和温度'], cond_sat_c: ['°C', '冷凝饱和温度'], discharge_c: ['°C', '排气温度'],
  run_hours: ['h', '累计运行小时'], starts: ['次', '累计启动次数'], freq_hz: ['Hz', '变频器输出频率'], flow_m3h: ['m³/h', '瞬时流量'],
  vol_total_m3: ['m³', '累计流量'], tower1_out_c: ['°C', '1# 冷却塔出水温度'], tower2_out_c: ['°C', '2# 冷却塔出水温度'], dp_kpa: ['kPa', '供回水压差'],
  p_suction: ['MPa', '进口压力'], p_discharge: ['MPa', '出口压力（水泵）'],
}
export const keyLabel = (k) => KEYS[k]?.[1] || ''
