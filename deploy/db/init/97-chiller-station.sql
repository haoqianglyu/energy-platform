-- 1 号冷站（模拟）st-chiller-01：华东一厂下，与 1 号空压站并列（方案 docs/platform-plan/冷站模拟方案.md）。
-- 幂等：新数据卷由 initdb 执行（排在 90-generic 之后，用到 device_type / template / expected_interval_s 列），已有数据卷由 scripts/migrate.sh 补跑。
-- 不加列、不改 device.kind 的 CHECK：主机 / 水泵 / 冷却塔 kind = 'other'，类型写 device_type（newco/device_types.py）。
-- 权限：按组织授权 → east（华东一厂 + 二厂）、viewer（华东一厂）都能看到本站，admin 全部。
BEGIN;

INSERT INTO station (tenant_id, org_unit_id, code, name)
SELECT 't-demo', id, 'st-chiller-01', '1 号冷站' FROM org_unit WHERE tenant_id = 't-demo' AND parent_id IS NULL AND name = '华东一厂'
ON CONFLICT (tenant_id, code) DO NOTHING;

INSERT INTO gateway (id, tenant_id, station_id, name)
SELECT 'gw-chiller-01', 't-demo', id, '冷站 BMS 网关（模拟）' FROM station WHERE tenant_id = 't-demo' AND code = 'st-chiller-01'
ON CONFLICT (id) DO NOTHING;

-- 设备（参数与 config/site-chiller.yaml 一致）
INSERT INTO device (tenant_id, station_id, code, name, kind, model, gateway_id, rated, device_type, template)
SELECT 't-demo', s.id, d.code, d.name, d.kind, d.model, 'gw-chiller-01', d.rated::jsonb, d.dtype, d.tmpl
FROM station s, (VALUES
  ('ch-1', 'CH-1 螺杆冷水机组', 'other', 'SIM-SCREW-1000kW', '{"cap_kw":1000,"rated_kw":180,"cop":5.56,"chw_m3h":172,"cw_m3h":205}', 'chiller', 'chiller_ctrl'),
  ('ch-2', 'CH-2 螺杆冷水机组', 'other', 'SIM-SCREW-1000kW', '{"cap_kw":1000,"rated_kw":180,"cop":5.56,"chw_m3h":172,"cw_m3h":205}', 'chiller', 'chiller_ctrl'),
  ('chwp-1', 'CHWP-1 冷冻水泵', 'other', 'SIM-ES-180m3h-32m', '{"rated_kw":30,"flow_m3h":180,"head_m":32,"drive":"vsd"}', 'pump', 'vfd_generic'),
  ('chwp-2', 'CHWP-2 冷冻水泵', 'other', 'SIM-ES-180m3h-32m', '{"rated_kw":30,"flow_m3h":180,"head_m":32,"drive":"vsd"}', 'pump', 'vfd_generic'),
  ('cwp-1', 'CWP-1 冷却水泵', 'other', 'SIM-ES-220m3h-26m', '{"rated_kw":30,"flow_m3h":220,"head_m":26,"drive":"vsd"}', 'pump', 'vfd_generic'),
  ('cwp-2', 'CWP-2 冷却水泵', 'other', 'SIM-ES-220m3h-26m', '{"rated_kw":30,"flow_m3h":220,"head_m":26,"drive":"vsd"}', 'pump', 'vfd_generic'),
  ('ct-1', 'CT-1 冷却塔', 'other', 'SIM-XF-250m3h', '{"rated_kw":7.5,"flow_m3h":250,"design_approach_k":4}', 'cooling_tower', 'vfd_generic'),
  ('ct-2', 'CT-2 冷却塔', 'other', 'SIM-XF-250m3h', '{"rated_kw":7.5,"flow_m3h":250,"design_approach_k":4}', 'cooling_tower', 'vfd_generic'),
  ('fm-chw', '冷冻水总管流量计', 'sensor', 'SIM-EMF-DN250', '{}', 'flow_meter', 'emf_flowmeter'),
  ('fm-cw', '冷却水总管流量计', 'sensor', 'SIM-EMF-DN250', '{}', 'flow_meter', 'emf_flowmeter'),
  ('ai-chw', '温度 / 压差采集模块', 'ai_module', 'WAVESHARE-AI8CH', '{}', 'ai_module', 'ai8ch_chw_temps'),
  ('env-out', '室外温湿度', 'sensor', 'RIKA-TH-OUTDOOR', '{}', 'th_sensor', 'rika_th_outdoor'),
  ('meter-main', '冷站总进线电表', 'meter', 'DTSU666', '{"role":"main"}', 'power_meter', 'dtsu666_plant')
) AS d(code, name, kind, model, rated, dtype, tmpl)
WHERE s.tenant_id = 't-demo' AND s.code = 'st-chiller-01'
ON CONFLICT (station_id, code) DO NOTHING;

INSERT INTO device (tenant_id, station_id, code, name, kind, model, gateway_id, measures_device_id, device_type, template)
SELECT 't-demo', s.id, m.code, m.name, 'meter', 'DTSU666', 'gw-chiller-01', c.id, 'power_meter', 'dtsu666_plant'
FROM station s
JOIN (VALUES ('meter-ch1', 'CH-1 电表', 'ch-1'), ('meter-ch2', 'CH-2 电表', 'ch-2')) AS m(code, name, ch) ON true
JOIN device c ON c.station_id = s.id AND c.code = m.ch
WHERE s.tenant_id = 't-demo' AND s.code = 'st-chiller-01'
ON CONFLICT (station_id, code) DO NOTHING;

-- 测点：先建好（未接入），ingest 收到第一条数据改 active；名称 / 周期与 config/pointmap.yaml 一致
INSERT INTO point (tenant_id, device_id, key, unit, name, status, expected_interval_s)
SELECT 't-demo', d.id, p.key, p.unit, p.name, 'pending', p.iv
FROM station s JOIN device d ON d.station_id = s.id
JOIN (VALUES
  ('ch-1', 'run', '', '运行状态', 5),
  ('ch-1', 'fault', '', '故障', 5),
  ('ch-1', 'rla_pct', '%', '电流负载率（%RLA）', 5),
  ('ch-1', 'chw_supply_c', '°C', '冷冻水供水温度', 5),
  ('ch-1', 'chw_return_c', '°C', '冷冻水回水温度', 5),
  ('ch-1', 'cw_supply_c', '°C', '冷却水供水温度（进主机）', 5),
  ('ch-1', 'cw_return_c', '°C', '冷却水回水温度（出主机）', 5),
  ('ch-1', 'chw_sp_c', '°C', '冷冻水出水设定', 5),
  ('ch-1', 'evap_sat_c', '°C', '蒸发饱和温度', 5),
  ('ch-1', 'cond_sat_c', '°C', '冷凝饱和温度', 5),
  ('ch-1', 'discharge_c', '°C', '排气温度', 5),
  ('ch-1', 'fault_code', '', '故障代码', 5),
  ('ch-1', 'run_hours', 'h', '累计运行小时', 60),
  ('ch-1', 'starts', '次', '累计启动次数', 60),
  ('ch-2', 'run', '', '运行状态', 5),
  ('ch-2', 'fault', '', '故障', 5),
  ('ch-2', 'rla_pct', '%', '电流负载率（%RLA）', 5),
  ('ch-2', 'chw_supply_c', '°C', '冷冻水供水温度', 5),
  ('ch-2', 'chw_return_c', '°C', '冷冻水回水温度', 5),
  ('ch-2', 'cw_supply_c', '°C', '冷却水供水温度（进主机）', 5),
  ('ch-2', 'cw_return_c', '°C', '冷却水回水温度（出主机）', 5),
  ('ch-2', 'chw_sp_c', '°C', '冷冻水出水设定', 5),
  ('ch-2', 'evap_sat_c', '°C', '蒸发饱和温度', 5),
  ('ch-2', 'cond_sat_c', '°C', '冷凝饱和温度', 5),
  ('ch-2', 'discharge_c', '°C', '排气温度', 5),
  ('ch-2', 'fault_code', '', '故障代码', 5),
  ('ch-2', 'run_hours', 'h', '累计运行小时', 60),
  ('ch-2', 'starts', '次', '累计启动次数', 60),
  ('chwp-1', 'run', '', '运行状态', 5),
  ('chwp-1', 'fault', '', '故障', 5),
  ('chwp-1', 'freq_hz', 'Hz', '频率', 5),
  ('chwp-1', 'p_total', 'kW', '有功功率', 5),
  ('chwp-1', 'energy_imp_kwh', 'kWh', '有功总电能', 60),
  ('chwp-2', 'run', '', '运行状态', 5),
  ('chwp-2', 'fault', '', '故障', 5),
  ('chwp-2', 'freq_hz', 'Hz', '频率', 5),
  ('chwp-2', 'p_total', 'kW', '有功功率', 5),
  ('chwp-2', 'energy_imp_kwh', 'kWh', '有功总电能', 60),
  ('cwp-1', 'run', '', '运行状态', 5),
  ('cwp-1', 'fault', '', '故障', 5),
  ('cwp-1', 'freq_hz', 'Hz', '频率', 5),
  ('cwp-1', 'p_total', 'kW', '有功功率', 5),
  ('cwp-1', 'energy_imp_kwh', 'kWh', '有功总电能', 60),
  ('cwp-2', 'run', '', '运行状态', 5),
  ('cwp-2', 'fault', '', '故障', 5),
  ('cwp-2', 'freq_hz', 'Hz', '频率', 5),
  ('cwp-2', 'p_total', 'kW', '有功功率', 5),
  ('cwp-2', 'energy_imp_kwh', 'kWh', '有功总电能', 60),
  ('ct-1', 'run', '', '运行状态', 5),
  ('ct-1', 'fault', '', '故障', 5),
  ('ct-1', 'freq_hz', 'Hz', '风机频率', 5),
  ('ct-1', 'p_total', 'kW', '风机有功功率', 5),
  ('ct-1', 'energy_imp_kwh', 'kWh', '有功总电能', 60),
  ('ct-2', 'run', '', '运行状态', 5),
  ('ct-2', 'fault', '', '故障', 5),
  ('ct-2', 'freq_hz', 'Hz', '风机频率', 5),
  ('ct-2', 'p_total', 'kW', '风机有功功率', 5),
  ('ct-2', 'energy_imp_kwh', 'kWh', '有功总电能', 60),
  ('fm-chw', 'flow_m3h', 'm³/h', '瞬时流量', 5),
  ('fm-chw', 'vol_total_m3', 'm³', '累计流量', 5),
  ('fm-cw', 'flow_m3h', 'm³/h', '瞬时流量', 5),
  ('fm-cw', 'vol_total_m3', 'm³', '累计流量', 5),
  ('ai-chw', 'chw_supply_c', '°C', '分水器供水温度', 5),
  ('ai-chw', 'chw_return_c', '°C', '集水器回水温度', 5),
  ('ai-chw', 'cw_supply_c', '°C', '冷却水供水母管温度', 5),
  ('ai-chw', 'cw_return_c', '°C', '冷却水回水母管温度', 5),
  ('ai-chw', 'tower1_out_c', '°C', 'CT-1 出水温度', 5),
  ('ai-chw', 'tower2_out_c', '°C', 'CT-2 出水温度', 5),
  ('ai-chw', 'dp_kpa', 'kPa', '供回水压差', 5),
  ('env-out', 'rh_pct', '%', '室外相对湿度', 10),
  ('env-out', 'temp_c', '°C', '室外干球温度', 10),
  ('meter-ch1', 'u_ab', 'V', '线电压 Uab', 5),
  ('meter-ch1', 'i_a', 'A', 'A 相电流', 5),
  ('meter-ch1', 'p_total', 'kW', '有功功率', 5),
  ('meter-ch1', 'pf_total', '', '功率因数', 5),
  ('meter-ch1', 'energy_imp_kwh', 'kWh', '有功总电能', 60),
  ('meter-ch2', 'u_ab', 'V', '线电压 Uab', 5),
  ('meter-ch2', 'i_a', 'A', 'A 相电流', 5),
  ('meter-ch2', 'p_total', 'kW', '有功功率', 5),
  ('meter-ch2', 'pf_total', '', '功率因数', 5),
  ('meter-ch2', 'energy_imp_kwh', 'kWh', '有功总电能', 60),
  ('meter-main', 'u_ab', 'V', '线电压 Uab', 5),
  ('meter-main', 'i_a', 'A', 'A 相电流', 5),
  ('meter-main', 'p_total', 'kW', '有功功率', 5),
  ('meter-main', 'pf_total', '', '功率因数', 5),
  ('meter-main', 'energy_imp_kwh', 'kWh', '有功总电能', 60)
) AS p(dev, key, unit, name, iv) ON p.dev = d.code
WHERE s.tenant_id = 't-demo' AND s.code = 'st-chiller-01'
ON CONFLICT (device_id, key) DO NOTHING;

-- 通道设备：塔出水温度量的是冷却塔
UPDATE point p SET measures_device_id = t.id
FROM device d, station s, device t, (VALUES ('tower1_out_c', 'ct-1'), ('tower2_out_c', 'ct-2')) AS m(key, target)
WHERE p.device_id = d.id AND d.station_id = s.id AND s.code = 'st-chiller-01' AND d.code = 'ai-chw' AND p.key = m.key
  AND t.station_id = s.id AND t.code = m.target AND p.measures_device_id IS DISTINCT FROM t.id;

COMMIT;
