// 本地模拟：型号库接口（/api/admin/models*，契约见 newco/api_admin_models.py + 第 2 段更正）。
// 服务商（models = ro）只看启用的类别 / 品牌 / 型号和已发布的版本；写操作一律 403。校验规则是后端 registry 的简化版。
import { mockList, MockListError } from '../lib/listing.js'
import { KEYS } from '../admin/pointKeys.js'

export const mockFlag = (k) => { try { return localStorage.getItem(k) === '1' } catch { return false } }

const T0 = '2026-11-16T10:00:00+08:00'
const err = (status, detail) => ({ status, json: { detail } })
const ok = (json, status = 200) => ({ status, json })
const CATS = [['compressor', '空压机', '空压站', 'asset', 'compressor'], ['pressure_sensor', '压力变送器', '传感器', 'acq', 'sensor'], ['th_sensor', '温湿度传感器', '传感器', 'acq', 'sensor'],
  ['flow_meter', '流量计', '传感器', 'acq', 'sensor'], ['power_meter', '电表', '电气', 'acq', 'meter'], ['ai_module', '采集模块', '电气', 'acq', 'ai_module'], ['smart_plug', '智能插座', '电气', 'acq', 'other'],
  ['power_supply', '电源', '电气', 'asset', 'other'], ['vfd', '变频器', '电气', 'acq', 'other'], ['chiller', '冷机', '冷站', 'asset', 'other'], ['pump', '水泵', '冷站', 'asset', 'other'],
  ['cooling_tower', '冷却塔', '冷站', 'asset', 'other'], ['lora_node', 'LoRa 采集节点', '网关', 'acq', 'other'], ['lora_gateway', 'LoRa 网关', '网关', 'gateway', 'other'], ['edge_gateway', '边缘网关', '网关', 'gateway', 'other']]
// 3D 图元模板清单：与 config/twin/templates.yaml 完全一致（44 项，同顺序；tests/test_model_twin_template.py 核对，改 yaml 时同步改这里）。
// 种子里 10 号的 'vfd'、12 号的 'compressor' 故意不在清单里：演示上线前录入的清单外旧值
const TWIN = [['compressor.oilfree', 'compressor', '无油静音空压机（一体机，自带储气罐）'], ['tank.integrated', 'tank', '储气罐（机组自带）'], ['regulator.frl', 'regulator', '调压过滤器'],
  ['manifold.block', 'header', '分气块'], ['valve.vent', 'vent', '放气球阀'], ['panel.distribution', 'panel', '配电箱（含导轨电表）'], ['module.ai8', 'module', '8 路模拟量采集模块'],
  ['th_sensor.din', 'sensor', '导轨温湿度 + 大气压变送器（RS485）'], ['lora_node.rs485', 'module', 'LoRaWAN 数传终端（RS485 → LoRa）'], ['th_sensor.lora', 'sensor', 'LoRaWAN 无线温湿度'],
  ['gateway.sbc', 'gateway', '采集网关（单板计算机）'], ['lora_gw.indoor', 'lora_gw', 'LoRaWAN 网关（室内）'], ['plug.smart', 'plug', '智能插座（只读）'], ['shelf.pegboard', 'part', '洞洞板货架'],
  ['rail.din', 'part', 'DIN 导轨'], ['duct.wire', 'part', '线槽'], ['elec.rcd', 'part', '漏电保护器'], ['elec.mcb', 'part', '小型断路器'], ['elec.meter', 'part', '导轨电表'],
  ['elec.psu', 'part', '导轨开关电源'], ['elec.terminal', 'part', '接线端子排'], ['elec.socket', 'part', '明装插座'], ['elec.strip', 'part', '插线板'],
  ['comm.usb485', 'part', 'USB 转 RS485（隔离，导轨）'], ['net.switch', 'part', '交换机'], ['inst.pt', 'part', '压力变送器（4–20 mA）'], ['inst.gauge', 'part', '机械压力表'],
  ['fit.silencer', 'part', '消音器'], ['chiller.screw', 'chiller', '螺杆冷水机组（水冷）'], ['pump.vsd', 'pump', '端吸离心泵（变频）'], ['tower.crossflow', 'tower', '横流方形冷却塔（风机变频）'],
  ['header.water', 'water_header', '分 / 集水器（母管）'], ['zone.ahu', 'zone', '空调末端 / 用冷区域（示意）'], ['flowmeter.emf', 'sensor', '电磁流量计'],
  ['weather.outdoor', 'sensor', '室外温湿度（百叶箱）'], ['panel.power', 'panel', '冷站配电柜（总进线电表）'], ['compressor.screw', 'compressor', '螺杆空压机'],
  ['tank.vertical', 'tank', '立式储气罐'], ['dryer.refrigerated', 'dryer', '冷冻式干燥机'], ['dryer.adsorption', 'dryer', '吸附式干燥机'], ['pipe.split', 'joint', '分流接头'], ['pipe.merge', 'joint', '汇流接头'], ['filter.line', 'filter', '管道过滤器'], ['header.air', 'header', '压缩空气总管'],
  ['zone.workshop', 'workshop', '用气车间（示意）'], ['cabinet.control', 'controller', '联控柜 / 电控柜'], ['generic.card', 'sensor', '通用设备（读数卡片）']].map(([name, type, label]) => ({ name, label, type }))
const twinBad = (v) => (v && !TWIN.some((t) => t.name === v) ? err(400, `3D 图元模板 ${v} 不在模板清单里，请从下拉中选择`) : null)
const db = {
  categories: CATS.map(([code, name, group_name, role, legacy_kind], i) => ({ code, name, group_name, role, legacy_kind, sort: (i + 1) * 10, status: 'active' })),
  brands: [[1, 'chint', '正泰', ['CHINT', 'CHNT']], [2, 'waveshare', '微雪', ['Waveshare']], [3, 'rika', '建大仁科', ['RIKA', '仁科']], [4, 'milesight', '星纵物联', ['Milesight', '星纵']],
    [5, 'xiaomi', '小米', ['Xiaomi', 'MI']], [6, 'generic', '通用（映射表）', []], [7, 'unregistered', '未登记', []], [8, 'atlascopco', '阿特拉斯·科普柯', ['Atlas Copco', '阿特拉斯']]]
    .map(([id, code, name, aliases]) => ({ id, code, name, aliases, status: 'active' })),
  models: [], variants: [], profiles: [], specs: [], seq: { model: 0, variant: 0, profile: 0, brand: 8, spec: 0 },
}
db.categories.find((c) => c.code === 'power_supply').status = 'disabled'
// 类别的表单族（P2-03b，开关 CATEGORY_FORMS 开时类别接口才带；回填同 99zu-category-forms.sql）
const FORM_KIND = { power_meter: 'meter', pressure_sensor: 'sensor', th_sensor: 'sensor', flow_meter: 'sensor', edge_gateway: 'gateway', lora_gateway: 'gateway' }
const kindOfCat = (c) => c.form_kind || FORM_KIND[c.code] || (c.role === 'gateway' ? 'gateway' : 'device')
const catForms = (c) => (mockFlag('newco.mockCategoryForms') ? { form_kind: kindOfCat(c), model_scope: ['power_meter', 'chiller'].includes(c.code) ? 'agent' : 'platform', spec_schema: c.spec_schema || [] } : {})
// 新建型号按表单族分表单（P2-05）：库里的规格参数来自种子 deploy/db/seed/category-spec-schema.sql，这里给几类演示用的（键名同种子，长字段名量窄屏）；
// 开关开时另有种子 deploy/db/seed/room-thermostat.sql 建的房间温控器类别
if (mockFlag('newco.mockCategoryForms')) {
  const S = (key, name, unit, required = false, type = 'number') => ({ key, name, unit, required, type })
  Object.assign(db.categories.find((c) => c.code === 'power_meter'), { spec_schema: [S('i_max_a', '最大电流', 'A'), S('accuracy', '精度等级', '', false, 'text')] })
  Object.assign(db.categories.find((c) => c.code === 'chiller'), { spec_schema: [S('cap_kw', '额定制冷量', 'kW', true), S('rated_kw', '额定输入功率', 'kW', true),
    S('refrigerant', '制冷剂（按铭牌填写，如 R134a / R410A / R513A 等）', '', false, 'text')] })
  Object.assign(db.categories.find((c) => c.code === 'compressor'), { spec_schema: [S('rated_kw', '额定功率', 'kW', true), S('fad_m3min', '额定排气量', 'm³/min', true),
    { key: 'drive', name: '驱动方式', unit: '', required: false, type: 'choice', options: [{ value: 'fixed', label: '定频' }, { value: 'vsd', label: '变频' }, { value: 'start_stop', label: '启停式' }] }] })
  db.categories.push({ code: 'room_thermostat', name: '房间温控器', group_name: '暖通', role: 'asset', legacy_kind: 'other', sort: 160, status: 'active', form_kind: 'thermostat' })
}
/** 新建型号的额定参数必填（同 newco/category_forms.py 的 model_issues，开关开时才查） */
function ratedIssues(kind, r = {}) {
  const e = []
  if (kind === 'meter' && !['1P', '3P'].includes(r.phase)) e.push('电表型号要填相数 rated.phase（1P / 3P）')
  if (kind === 'meter' && typeof r.ext_ct !== 'boolean') e.push('电表型号要填是否外接互感器 rated.ext_ct（true / false）')
  const g = r.range, isNum = (x) => typeof x === 'number' && Number.isFinite(x)
  if (kind === 'sensor' && !(Array.isArray(g) && g.length === 2 && g.every(isNum) && g[0] < g[1])) e.push('传感器型号要填量程 rated.range = [下限, 上限]（下限小于上限）')
  return e
}
/** 类别的表单族（假数据的配入校验用，同 catForms 给前端的值） */
export const formKindOf = (code) => { const c = db.categories.find((x) => x.code === code); return c ? kindOfCat(c) : null }
const ma = (out) => ({ kind: 'ma_linear', raw_div: 1000, in: [4, 20], out, bad_open_ma: 3.8, bad_over_ma: 20.5 })
const P = (key, addr, type, unit, x = {}) => ({ key, addr, type, unit, ...x })
const F = (key, field, unit, x = {}) => ({ key, field, unit, ...x })
const DTSU = { byte_order: { word: 'big', byte: 'big' }, polls: [{ fc: 3, start: 0x2000, count: 50 }, { fc: 3, start: 0x2044, count: 2 }, { fc: 3, start: 0x401E, count: 2 }],
  points: [['u_ab', 0x2000, 0.1, 'V'], ['u_bc', 0x2002, 0.1, 'V'], ['u_ca', 0x2004, 0.1, 'V'], ['u_a', 0x2006, 0.1, 'V'], ['u_b', 0x2008, 0.1, 'V'], ['u_c', 0x200A, 0.1, 'V'],
    ['i_a', 0x200C, 0.001, 'A'], ['i_b', 0x200E, 0.001, 'A'], ['i_c', 0x2010, 0.001, 'A'], ['p_total', 0x2012, 0.0001, 'kW', [0, 500]], ['p_a', 0x2014, 0.0001, 'kW'], ['p_b', 0x2016, 0.0001, 'kW'],
    ['p_c', 0x2018, 0.0001, 'kW'], ['q_total', 0x201A, 0.0001, 'kvar'], ['pf_total', 0x202A, 0.001, '', [0, 1]], ['freq', 0x2044, 0.01, 'Hz', [45, 55]], ['energy_imp_kwh', 0x401E, 1, 'kWh']]
    .map(([k, a, s, u, r]) => P(k, a, 'float32', u, { scale: s, ...(r ? { range: r } : {}) })) }
// 型号默认告警的字段名按网关白名单 newco/cfgcheck.py ALARM（hysteresis = 回差、level = 告警中心的级别、duration_s = 持续多久才触发）
const DTSU_ALARMS = [
  { code: 'pf_low', type: 'threshold', key: 'pf_total', op: '<', threshold: 0.85, hysteresis: 0.03, duration_s: 900, level: 'info', bounds: [0.7, 0.95] },
  { code: 'freq_abnormal', type: 'threshold', key: 'freq', op: '>', threshold: 50.5, hysteresis: 0.3, duration_s: 60, level: 'warning', bounds: [50.2, 51] },
  { code: 'overload', type: 'threshold', key: 'p_total', op: '>', threshold: 450, hysteresis: 30, duration_s: 300, level: 'critical', bounds: [300, 500] }]
const AI8 = (pts, iv) => ({ polls: [{ fc: 4, start: 0, count: 8, ...(iv ? { interval_s: iv } : {}) }], points: pts })
const RIKA3 = { polls: [{ fc: 3, start: 0, count: 3, interval_s: 10 }], points: [P('rh_pct', 0, 'uint16', '%', { scale: 0.1, range: [0, 100] }), P('temp_c', 1, 'int16', '°C', { scale: 0.1, range: [-40, 80] }), P('p_atm_kpa', 2, 'uint16', 'kPa', { scale: 0.1 })] }
const LORA = (pts, s) => ({ transport: 'lorawan', decoder: s, points: pts })
// [品牌, 类别, model_no, name, status, verify, twin, note, [[variant code, name, source_template, [[status, content, note, errorsExpected?]...]]]]
const SEED = [
  [2, 'ai_module', 'Modbus RTU Analog Input 8CH', '8 路模拟量采集模块（4–20 mA）', 'active', 'capture', 'module.ai8', '同一块硬件按接的变送器分三种点表用法。', [
    ['pressure_1m6', '压力 0–1.6 MPa', 'ai8ch_pressure', [['published', AI8([P('p_tank', 0, 'uint16', 'MPa', { convert: ma([0, 1.6]), range: [0, 1.6] }), P('p_outlet', 1, 'uint16', 'MPa', { convert: ma([0, 1.6]), range: [0, 1.6] })])]]],
    ['bench_pressure_2ch', '实验台压力双通道', 'waveshare_ai8ch', [['published', { ...AI8([P('p_tank', 0, 'uint16', 'MPa', { convert: ma([0, 1.6]) }), P('p_outlet', 1, 'uint16', 'MPa', { convert: ma([0, 1.6]) })], 1),
      alarms: [{ code: 'tank_low', type: 'threshold', key: 'p_tank', op: '<', threshold: 0.55, hysteresis: 0.05, duration_s: 30, level: 'warning', bounds: [0.4, 0.7] }] }]]],
    ['chw_temp_dp', '冷站温度 / 压差', 'ai8ch_chw_temps', [['published', AI8([['chw_supply_c', '分水器'], ['chw_return_c', '集水器'], ['cw_supply_c', '冷却水供水母管'], ['cw_return_c', '冷却水回水母管'], ['tower1_out_c', 'CT-1 出水'], ['tower2_out_c', 'CT-2 出水']]
      .map(([k, n], i) => P(k, i, 'uint16', '°C', { note: n, convert: ma([0, 50]) })).concat([P('dp_kpa', 6, 'uint16', 'kPa', { note: '最不利环路', convert: ma([0, 250]) })]), 5)]]]]],
  [1, 'power_meter', 'DTSU666', '三相电子式电能表', 'active', 'manual', 'panel.distribution', '地址按手册，真机到货后抓包核对。', [
    ['default', '全点表', 'dtsu666', [['retired', DTSU, '首版'], ['published', { ...DTSU, alarms: DTSU_ALARMS }, '加默认告警：功率因数低、频率异常、过载'], ['draft', { ...DTSU, polls: DTSU.polls.map((p) => ({ ...p, interval_s: p.start === 0x401E ? 60 : 1 })), alarms: DTSU_ALARMS }, '电能改 60 s 一次']]],
    ['plant_lite', '冷站精简点表', 'dtsu666_plant', [['published', { byte_order: DTSU.byte_order, polls: [{ fc: 3, start: 0x2000, count: 44, interval_s: 5 }, { fc: 3, start: 0x401E, count: 2, interval_s: 60 }], points: DTSU.points.filter((p) => ['u_ab', 'i_a', 'p_total', 'pf_total', 'energy_imp_kwh'].includes(p.key)) }],
      ['draft', { polls: [{ fc: 3, start: 0x2000, count: 44, interval_s: 5 }], points: [P('u_ab', 0x2000, 'float32', 'V', { scale: 0.1 }), P('i_a', 0x2000, 'float32', 'A', { scale: 0.001 }), P('p_totl', 0x2012, 'float32', 'kW'), P('pf_total', 0x202A, 'float32', '%')],
        alarms: [{ code: 'i_high', type: 'threshold', key: 'i_b', op: '>', threshold: 80, level: 'warning' }] }, '从 Excel 转过来的，没核对']]]]],
  [1, 'power_meter', 'DDSU666.004', 'DDSU666 单相导轨电表', 'active', 'manual', 'elec.meter', '', [
    ['default', '全点表', 'ddsu666', [['published', { byte_order: 'ABCD', polls: [{ fc: 3, start: 0x2000, count: 16, interval_s: 1 }, { fc: 3, start: 0x4000, count: 2, interval_s: 60 }],
      points: [['u', 0x2000, 'V'], ['i', 0x2002, 'A'], ['p_total', 0x2004, 'kW'], ['q_total', 0x2006, 'kvar'], ['pf_total', 0x200A, ''], ['freq', 0x200E, 'Hz'], ['energy_imp_kwh', 0x4000, 'kWh']].map(([k, a, u]) => P(k, a, 'float32', u)) }]]]]],
  [4, 'th_sensor', 'EM300-TH', 'LoRaWAN 温湿度传感器', 'active', 'capture', 'th_sensor.lora', '', [
    ['default', '默认', 'em300_th', [['published', LORA([F('temp_c', 'temperature', '°C'), F('rh_pct', 'humidity', '%'), F('battery_pct', 'battery', '%'), F('rssi_dbm', '_rssi', 'dBm'), F('snr_db', '_snr', 'dB')], 'milesight_em300')]]]]],
  [4, 'lora_node', 'UC100', 'RS485 → LoRaWAN 采集器', 'active', 'field', null, '一个用法对应一种下挂的 485 设备。', [
    ['rika_thp', '下挂仁科温湿度大气压', 'uc100_rika_thp', [['published', LORA([F('rh_pct', 'modbus_chn_1', '%', { scale: 0.1 }), F('temp_c', 'modbus_chn_2', '°C', { scale: 0.1 }), F('p_atm_kpa', 'modbus_chn_3', 'kPa', { scale: 0.1 }), F('rssi_dbm', '_rssi', 'dBm'), F('snr_db', '_snr', 'dB')], 'milesight_uc100')]]]]],
  [5, 'smart_plug', '智能插座 4', '小米智能插座 4（Wi-Fi）', 'active', 'manual', null, '一期只读开关状态，不下发控制。', [
    ['default', '默认', 'xiaomi_plug4', [['published', { transport: 'miot', points: [F('power_on', 'switch_on', '', { note: '1 = 通电，0 = 断电' })] }]]]]],
  [3, 'th_sensor', 'RS485 温湿度大气压变送器', '仁科卡轨温湿度大气压', 'active', 'manual', 'th_sensor.din', '大气压地址各型号不同，待核对说明书。', [['default', '默认', 'rika_thp', [['published', RIKA3]]]]],
  [3, 'th_sensor', 'RS485 温湿度变送器（百叶箱）', '仁科室外温湿度', 'active', 'manual', 'weather.outdoor', '', [['default', '默认', 'rika_th_outdoor', [['published', { polls: [{ fc: 3, start: 0, count: 2, interval_s: 10 }], points: RIKA3.points.slice(0, 2) }]]]]],
  [6, 'chiller', '冷水机组控制器 Modbus 映射', '螺杆机控制器（经 BMS 网关）', 'active', 'manual', 'chiller.screw', '各品牌经网关映射到这张通用表。', [
    ['default', '通用映射', 'chiller_ctrl', [['published', { polls: [{ fc: 3, start: 0, count: 14, interval_s: 5 }, { fc: 3, start: 0x20, count: 4, interval_s: 60 }],
      points: [P('run', 0, 'uint16', ''), P('fault', 1, 'uint16', ''), P('rla_pct', 2, 'uint16', '%', { scale: 0.1, range: [0, 110] }), ...['chw_supply_c', 'chw_return_c', 'cw_supply_c', 'cw_return_c', 'chw_sp_c', 'evap_sat_c', 'cond_sat_c', 'discharge_c'].map((k, i) => P(k, 3 + i, 'int16', '°C', { scale: 0.1 })),
        P('fault_code', 0x0B, 'uint16', ''), P('run_hours', 0x20, 'float32', 'h'), P('starts', 0x22, 'float32', '次')],
      alarms: [{ code: 'discharge_high', type: 'threshold', key: 'discharge_c', op: '>', threshold: 110, hysteresis: 5, duration_s: 60, level: 'critical', bounds: [90, 120] },
        { code: 'chw_supply_high', type: 'threshold', key: 'chw_supply_c', op: '>', threshold: 12, hysteresis: 2, duration_s: 600, level: 'warning', bounds: [9, 15] }] }]]]]],
  [6, 'vfd', '变频器 Modbus 映射', '通用变频器（水泵 / 风机）', 'active', 'manual', 'vfd', '', [['default', '通用映射', 'vfd_generic', [['published', { polls: [{ fc: 3, start: 0, count: 4, interval_s: 5 }, { fc: 3, start: 0x10, count: 2, interval_s: 60 }],
    points: [P('run', 0, 'uint16', ''), P('fault', 1, 'uint16', ''), P('freq_hz', 2, 'uint16', 'Hz', { scale: 0.01, range: [0, 50] }), P('p_total', 3, 'uint16', 'kW', { scale: 0.1 }), P('energy_imp_kwh', 0x10, 'float32', 'kWh')] }]]]]],
  [6, 'flow_meter', '电磁流量计 Modbus', '通用电磁流量计', 'active', 'manual', 'flowmeter.emf', '', [['default', '通用映射', 'emf_flowmeter', [['published', { byte_order: 'ABCD', polls: [{ fc: 3, start: 0, count: 4, interval_s: 5 }], points: [P('flow_m3h', 0, 'float32', 'm³/h'), P('vol_total_m3', 2, 'float32', 'm³')] }]]]]],
  [8, 'compressor', 'GA37 VSD+', '螺杆空压机 37 kW 变频', 'draft', 'manual', 'compressor', '客户原有设备，没有通信口，只当被测设备。', []],
]
// 房间温控器类别已在上面（P2-05）加过；这里只加一个演示型号（P2-04b 添加设备的温控器表单用）
if (mockFlag('newco.mockCategoryForms')) {
  SEED.push([6, 'room_thermostat', 'FCU-TH Modbus', '风机盘管温控器（通用映射）', 'active', 'manual', null, '', [['default', '通用映射', 'fcu_thermostat', [['published', { polls: [{ fc: 3, start: 0, count: 5, interval_s: 30 }],
    points: [P('temp_c', 0, 'int16', '°C', { scale: 0.1 }), P('room_sp_c', 1, 'int16', '°C', { scale: 0.1 }), P('on_off', 2, 'uint16', ''), P('hvac_mode', 3, 'uint16', ''), P('fan_speed', 4, 'uint16', '')] }]]]]])
}
// 一个 UC100 接几块表（开关 UC100_SPLIT）：DTSU666 多一个用法，点表写相对通道 1–10
if (mockFlag('newco.mockUc100')) SEED.find((m) => m[2] === 'DTSU666')[8].push(['uc100', 'UC100 分表，十个量', 'dtsu666_uc100', [['published', { ...LORA([['u_a', 'V', 0.1], ['u_b', 'V', 0.1], ['u_c', 'V', 0.1], ['i_a', 'A', 0.001], ['i_b', 'A', 0.001], ['i_c', 'A', 0.001], ['p_total', 'kW', 0.0001], ['pf_total', '', 0.001], ['freq', 'Hz', 0.01], ['energy_imp_kwh', 'kWh', 1]]
  .map(([k, u, s], i) => F(k, `modbus_chn_${i + 1}`, u, { scale: s })), 'milesight_uc100'), params: { uc100_split: true }, report_interval_s: 120 }]]])
// 规格（P2-01b，开关 MODEL_SPEC）：每个型号一条默认规格（后缀空，跟随系列），用到时补；DTSU666（2 号）另带两条规格做演示
const SPEC_SEED = { 2: [['-H', { ct_ratio: 100, i_max_a: 6 }], ['-M', { ct_ratio: 200, i_max_a: 6 }]] }
const hash = (o) => { const s = JSON.stringify(o); let h = [0x811c9dc5, 0x1234567, 0x9e3779b9, 0x85ebca6b]; for (let i = 0; i < s.length; i++) h = h.map((x, j) => Math.imul(x ^ s.charCodeAt(i), 16777619 + j * 2)); return h.map((x) => (x >>> 0).toString(16).padStart(8, '0')).join('').repeat(2) }
const day = (n) => new Date(Date.parse(T0) - n * 86400e3).toISOString()
for (const [bid, cat, model_no, name, status, verify, twin, note, vars] of SEED) {
  const mid = ++db.seq.model
  db.models.push({ id: mid, category_code: cat, brand_id: bid, model_no, name, rated: {}, status, verify, twin_template: twin, note })
  for (const [code, vname, src, profs] of vars) {
    const vid = ++db.seq.variant
    db.variants.push({ id: vid, model_id: mid, code, name: vname, note: '', source_template: src, status: 'active' })
    profs.forEach(([st, content, pnote = ''], i) => {
      const at = day(40 - mid * 2 - i * 7)
      db.profiles.push({ id: ++db.seq.profile, model_id: mid, variant_id: vid, version: i + 1, transport: content.transport || 'modbus', content, content_hash: hash(content), status: st, note: pnote,
        created_at: at, published_at: st === 'draft' ? null : at })
    })
  }
}
// 电表型号的相数、是否外接互感器（CATEGORY_FORMS 开时型号要填，P2-03b）：DTSU666 三相外接互感器，DDSU666 单相直接接入
if (mockFlag('newco.mockCategoryForms')) { db.models[1].rated = { phase: '3P', ext_ct: true }; db.models[2].rated = { phase: '1P', ext_ct: false } }

const hex = (n) => '0x' + Number(n).toString(16).toUpperCase().padStart(4, '0')
const WIDTH = { float32: 2, uint32: 2, int32: 2 }
/** 后端 registry.validate_profile 的简化版：key 在 KEYS、单位一致、地址不重叠、告警引用的 key 在本点表 */
export function validate(c) {
  const out = []
  if (!c || typeof c !== 'object' || !Array.isArray(c.points) || !c.points.length) return ['points: 至少一个测点']
  const used = new Map(), keys = new Set()
  c.points.forEach((p, i) => {
    const at = `points[${i}]`
    if (!KEYS[p.key]) { out.push(`${at}.key: ${p.key} 不在标准测点字典里`); return }
    if (keys.has(p.key)) out.push(`${at}.key: ${p.key} 重复`)
    keys.add(p.key)
    if ((p.unit ?? '') !== KEYS[p.key][0]) out.push(`${at}.unit: ${p.key} 的单位应为「${KEYS[p.key][0] || '无'}」，填的是「${p.unit ?? ''}」`)
    if (p.addr != null) for (let a = p.addr; a < p.addr + (WIDTH[p.type] || 1); a++) {
      const u = used.get(a), bit = Number.isInteger(p.bit) ? p.bit : null   // 同一寄存器的不同位不算重叠（P2-27a）
      if (u && !(bit != null && u.bits && !u.bits.has(bit))) out.push(`${at}.addr: ${hex(a)} 和 ${u.key} 重叠`)
      else if (u) u.bits.add(bit)
      else used.set(a, { key: p.key, bits: bit != null ? new Set([bit]) : null })
    }
  })
  ;(c.alarms || []).forEach((a, i) => { if (!keys.has(a.key)) out.push(`alarms[${i}].key: ${a.key} 不在本点表里`) })
  return [...new Set(out)]
}

// 点表上传预演（后端 newco/pollplan.py 的简化版）：逐行查功能码 / 地址 / 类型 / 倍率 / 读周期 / 键名格式 / 字典 / 重叠 / 重复，按 (功能码, 读周期) 把首尾相接的地址合成块，每块 ≤ 125
// ext = 后端开关 POINT_TYPES_EXT 开（P2-27a）：另收 uint32 / int32、bit；本地开发用 localStorage['newco.mockPointTypes'] = '1' 模拟
const REG = { float32: 2, uint16: 1, int16: 1 }, REG_EXT = { ...REG, uint32: 2, int32: 2 }
export function mockPlan({ points, byte_order, manual }, { ext = false } = {}) {
  const rows = [], keep = [], seen = new Map()
  points.forEach((x, i) => {
    const typ = String(x.type || '').toLowerCase(), errors = [], fc = x.fc ?? 3, n = (ext ? REG_EXT : REG)[typ], no = x.row || i + 1
    let ok = true
    if (![3, 4].includes(fc)) { errors.push(`功能码 ${fc} 不支持（只支持 03 / 04，不填按 03）`); ok = false }
    if (!n) { errors.push(`数据类型 '${x.type}' 暂不支持（现在只支持 float32 / uint16 / int16${ext ? ' / uint32 / int32' : ''}）`); ok = false }
    if (x.bit != null && !(ext && ['uint16', 'int16'].includes(typ) && Number.isInteger(x.bit) && x.bit >= 0 && x.bit <= 15 && (x.scale == null || x.scale === 1))) {
      errors.push(ext ? '按位取值（bit）只能用在 uint16 / int16 上、位号 0–15，且不能再带倍率' : '按位取值（bit）暂不支持'); ok = false
    }
    if (!Number.isInteger(x.addr) || x.addr < 0 || x.addr > 0xFFFF) { errors.push('地址缺失或不在 0–65535（0x0000–0xFFFF）范围内'); ok = false }
    else if (n && x.addr + n - 1 > 0xFFFF) { errors.push(`地址 ${hex(x.addr)} 起 ${n} 个寄存器超出 0xFFFF`); ok = false }
    if (x.scale === 0) { errors.push('倍率不能是 0'); ok = false }
    else if (x.scale != null && Math.abs(x.scale) > 1e9) { errors.push('倍率超出 ±1e9'); ok = false }
    if (x.interval_s != null && x.interval_s < 0.1) { errors.push('读周期不能小于 0.1 秒'); ok = false }
    if (x.key && !/^[A-Za-z0-9_.-]{1,64}$/.test(x.key)) { errors.push(`测点键 '${x.key}' 只能用字母、数字、下划线、点、横线（网关只收这种键名）`); ok = false }
    if (!KEYS[x.key]) errors.push(`测点 '${x.key}' 不在标准 key 字典（device_types.KEYS）里`)
    else if ((x.unit || '') !== KEYS[x.key][0]) errors.push(`测点 ${x.key} 的单位 '${x.unit || ''}' 与字典不一致（应为 '${KEYS[x.key][0]}'）`)
    if (x.range && !(x.range[0] < x.range[1])) errors.push(`测点 ${x.key} 的 range 必须是 [下限, 上限] 且下限 < 上限`)
    rows.push({ row: no, included: ok, errors, x, fc, n })
  })
  // 同一寄存器上取不同位（功能码、读周期也相同）的几行不算重叠（同后端 pollplan）
  let end = -1, owner = null, bitReg = null, bits = new Set()
  for (const r of rows.filter((y) => y.included).sort((a, b) => a.x.addr - b.x.addr)) {
    const reg = `${r.x.addr}|${r.fc}|${r.x.interval_s ?? ''}`
    if (r.x.addr < end && !(r.x.bit != null && reg === bitReg && !bits.has(r.x.bit))) { r.errors.push(`地址 ${hex(r.x.addr)} 和第 ${owner.row} 行重叠（网关按地址归块，不区分功能码）`); r.included = false; continue }
    if (r.x.addr < end) { bits.add(r.x.bit); continue }
    end = r.x.addr + r.n; owner = r
    bitReg = r.x.bit != null ? reg : null; bits = new Set(r.x.bit != null ? [r.x.bit] : [])
  }
  // 测点键重复在重叠之后按文件顺序查，没放进点表的行不占键（同后端）
  for (const r of rows) {
    if (!r.included || !r.x.key) continue
    if (seen.has(r.x.key)) { r.errors.push(`测点 ${r.x.key} 和第 ${seen.get(r.x.key)} 行重复`); r.included = false } else seen.set(r.x.key, r.row)
  }
  const groups = new Map()
  for (const r of rows.filter((y) => y.included)) {
    const { x } = r, pt = { key: x.key, addr: x.addr, type: x.type.toLowerCase(), unit: x.unit || '' }
    if (x.scale != null && x.scale !== 1) pt.scale = x.scale
    if (x.range) pt.range = x.range
    if (x.counter) pt.counter = true
    if (x.note) pt.note = x.note
    if (x.bit != null) pt.bit = x.bit
    keep.push(pt)
    const g = `${r.fc}|${x.interval_s ?? ''}`; if (!groups.has(g)) groups.set(g, { fc: r.fc, iv: x.interval_s, spans: [] }); groups.get(g).spans.push([x.addr, r.n])
  }
  const polls = []
  for (const { fc, iv, spans } of groups.values()) {
    let cur = null
    for (const [a, n] of spans.sort((u, v) => u[0] - v[0])) {
      if (cur && a + n <= cur.start + cur.count) continue   // 同一寄存器的另一位，已在块里
      if (cur && a === cur.start + cur.count && a + n - cur.start <= 125) { cur.count = a + n - cur.start; continue }
      cur = { fc, start: a, count: n, ...(iv != null ? { interval_s: iv } : {}) }; polls.push(cur)
    }
  }
  polls.sort((a, b) => a.fc - b.fc || a.start - b.start)
  const content = {}, errors = []
  if (byte_order) { if (['ABCD', 'CDAB', 'BADC', 'DCBA'].includes(byte_order.toUpperCase())) content.byte_order = byte_order.toUpperCase(); else errors.push(`字节序 '${byte_order}' 不认识（ABCD / CDAB / BADC / DCBA）`) }
  if (manual) content.manual = manual
  Object.assign(content, { polls, points: keep })
  errors.push(...validate(content))
  const gateway_errors = [...(polls.length > 64 ? [`轮询块 ${polls.length} 个，超过网关上限 64：地址太分散，拆成几份点表或把地址排连续`] : []), ...(keep.length > 512 ? [`测点 ${keep.length} 个，超过网关上限 512：拆成几份点表`] : [])]
  return { rows: rows.map(({ row, included, errors: e }) => ({ row, included, errors: e })), polls: polls.map((x) => ({ interval_s: null, ...x })), content, errors, gateway_errors,
    stats: { rows: points.length, points: keep.length, polls: polls.length, registers: polls.reduce((s, x) => s + x.count, 0) } }
}

const cat = (code) => db.categories.find((c) => c.code === code)
const brand = (id) => db.brands.find((b) => b.id === id)
const catOut = (c) => { const n = db.models.filter((m) => m.category_code === c.code).length; return { ...c, locked: n > 0, model_count: n } }
const brandOut = (b) => { const n = db.models.filter((m) => m.brand_id === b.id).length; return { ...b, aliases: [...b.aliases], locked: n > 0, model_count: n } }
const profOut = (p) => ({ ...p, content: JSON.parse(JSON.stringify(p.content)), variant_code: db.variants.find((v) => v.id === p.variant_id)?.code, errors: p.status === 'draft' ? validate(p.content) : [] })
const modelOut = (m, full) => {
  const ps = db.profiles.filter((p) => p.model_id === m.id && (full || p.status === 'published'))
  const pub = ps.filter((p) => p.status === 'published')
  const vs = db.variants.filter((v) => v.model_id === m.id && (full || ps.some((p) => p.variant_id === v.id)))
  const b = brand(m.brand_id)
  return { ...m, category_name: cat(m.category_code)?.name, brand_code: b?.code, brand_name: b?.name, latest_version: pub.length ? Math.max(...pub.map((p) => p.version)) : null,
    profile_count: ps.length, variant_count: vs.length, locked: db.profiles.some((p) => p.model_id === m.id && p.published_at) }
}
const norm = (s) => (s || '').normalize('NFKC').toLowerCase().replace(/[\s\-_.·()（）]+/g, '')
function brandDup(names, exceptId) {
  const want = new Set(names.filter(Boolean).map(norm))
  for (const b of db.brands) {
    if (b.id === exceptId) continue
    const hit = [b.code, b.name, ...b.aliases].filter((x) => want.has(norm(x)))
    if (hit.length) return `和已有品牌「${b.name}」（${b.code}）重名：${hit.join('、')}`
  }
  return null
}

// P2-07（newco.mockAgentModels，模拟 AGENT_MODELS 开）：owner_agent_id 有值 = 这家服务商私有的。示例服务商（id 2）自带一个私有品牌和一个草稿型号
const agentOn = (me) => me?.features?.agent_models === true
const AGENTS = { 2: '示例服务商（无锡）' }
const isMine = (me, x) => agentOn(me) && me.caps?.models?.scope === 'agent' && x?.owner_agent_id === 2
const tagged = (me, o) => {
  const { owner_agent_id: own, ...x } = o
  return agentOn(me) ? { ...x, visibility: own ? 'private' : 'public', mine: isMine(me, o), owner_name: own && me.caps.models.scope === 'platform' ? AGENTS[own] : null, owner_id: own || null } : x
}
let ownSeeded = false
export function seedOwn() {
  if (ownSeeded) return
  ownSeeded = true
  const b = { id: ++db.seq.brand, code: 'a2-5c1e90b7', name: '锡能仪表', aliases: ['XINENG'], status: 'active', owner_agent_id: 2 }; db.brands.push(b)
  if (mockFlag('newco.mockNoOwnModels')) return   // 看「我的型号」的空状态：品牌照留，审核的假数据要用
  db.models.push({ id: ++db.seq.model, category_code: 'power_meter', brand_id: b.id, model_no: 'XN-3300', name: '三相多功能电表', rated: {}, status: 'draft', verify: 'manual', twin_template: null, note: '', owner_agent_id: 2 })
}

const MODEL_LIST = { mode: 'page', defaultSort: 'default', search: ['model_no', 'name', 'brand_name'], filters: { category: 'category_code', brand: 'brand_id', status: 'status', visibility: 'visibility' }, facets: ['category', 'brand', 'status'],
  sorts: { default: [['category_code', false], ['brand_name', false], ['model_no', false], ['id', false]], model_no: [['model_no', false], ['id', false]], '-id': [['id', true]] } }
export function modelsApi(method, p, q, body, me) {
  if (!p.startsWith('/admin/models')) return null
  const acc = me?.caps?.models?.access
  if (!acc || acc === 'none') return err(403, 'forbidden')
  const full = acc === 'rw' && me?.caps?.models?.scope === 'platform'
  { const r = specsApi(method, p, body, me, full); if (r) return r }   // 规格：开关关时 404（在 403 之前，同后端）
  if (agentOn(me)) seedOwn()
  const own = agentOn(me) && !full && me.caps.models.scope === 'agent', mine = (x) => isMine(me, x), sees = (x) => full || mine(x) || !x.owner_agent_id
  if (method !== 'GET' && !full) {   // 同后端：服务商只能写自己的，类别和公共的都不行
    const pid = +(p.match(/^\/admin\/models\/profiles\/(\d+)\//)?.[1] || 0), mid = pid ? db.profiles.find((y) => y.id === pid)?.model_id : +(p.match(/^\/admin\/models\/(\d+)/)?.[1] || 0)
    const bid = +(p.match(/^\/admin\/models\/brands\/(\d+)$/)?.[1] || 0)
    if (!own || !(['/admin/models', '/admin/models/brands', '/admin/models/profile-plan'].includes(p) || mine(db.models.find((y) => y.id === mid)) || mine(brand(bid)))) return err(403, 'forbidden')
  }
  let m
  if (p === '/admin/models/categories') {
    if (method === 'GET') return ok({ items: db.categories.filter((c) => full || c.status === 'active').sort((a, b) => a.sort - b.sort).map((c) => ({ ...catOut(c), ...catForms(c) })) })
    if (!/^[a-z][a-z0-9_]{1,39}$/.test(body.code || '')) return err(400, 'code: 小写字母开头，字母 / 数字 / 下划线，2–40 位')
    if (cat(body.code)) return err(409, `类别编码 ${body.code} 已存在`)
    const c = { group_name: '', legacy_kind: 'other', sort: 0, ...body, status: 'active' }; db.categories.push(c); return ok(catOut(c), 201)
  }
  if ((m = p.match(/^\/admin\/models\/categories\/([a-z0-9_]+)$/))) {
    const c = cat(m[1]); if (!c) return err(404, 'category not found')
    const o = catOut(c)
    if (method === 'DELETE') { if (o.locked) return err(409, '类别已被型号引用，不能删'); db.categories.splice(db.categories.indexOf(c), 1); return ok({ deleted: c.code }) }
    if (o.locked && ['code', 'role', 'legacy_kind'].some((k) => body[k] != null && body[k] !== c[k])) return err(409, '类别已被型号引用：只能改名称、分组、排序和启用状态')
    Object.assign(c, Object.fromEntries(Object.entries(body).filter(([, v]) => v != null))); return ok(catOut(c))
  }
  if (p === '/admin/models/brands') {
    if (method === 'GET') return ok({ items: db.brands.filter((b) => full || mine(b) || (!b.owner_agent_id && b.status === 'active')).sort((a, b) => a.code.localeCompare(b.code)).map((b) => tagged(me, brandOut(b))) })
    if (own) body = { ...body, code: `a2-${Math.random().toString(16).slice(2, 10)}` }
    if (!/^[a-z][a-z0-9_-]{1,39}$/.test(body.code || '')) return err(400, 'code: 小写字母开头，字母 / 数字 / 连字符 / 下划线，2–40 位')
    const d = brandDup([body.code, body.name, ...(body.aliases || [])]); if (d) return err(409, d)
    const b = { id: ++db.seq.brand, code: body.code, name: body.name, aliases: body.aliases || [], status: 'active', ...(own ? { owner_agent_id: 2 } : {}) }; db.brands.push(b); return ok(tagged(me, brandOut(b)), 201)
  }
  if ((m = p.match(/^\/admin\/models\/brands\/(\d+)$/))) {
    const b = brand(+m[1]); if (!b) return err(404, 'brand not found')
    if (method === 'DELETE') { if (brandOut(b).locked) return err(409, '品牌已被型号引用，不能删'); db.brands.splice(db.brands.indexOf(b), 1); return ok({ deleted: b.code }) }
    if (brandOut(b).locked && body.code && body.code !== b.code) return err(409, '品牌已被型号引用，不能改编码')
    const d = brandDup([body.code, body.name, ...(body.aliases || [])], b.id); if (d) return err(409, d)
    Object.assign(b, Object.fromEntries(Object.entries(body).filter(([, v]) => v != null))); return ok(tagged(me, brandOut(b)))
  }
  if (p === '/admin/models/twin-templates' && method === 'GET') return full || own ? ok({ items: TWIN.map((t) => ({ ...t })) }) : err(403, 'forbidden')   // 同后端：要型号库写
  if (p === '/admin/models') {
    if (method === 'GET') {   // 同后端：页码分页 + facets（brand 维度对应 brand_id 参数）
      const prm = Object.fromEntries(q || [])
      if (prm.brand_id != null) { prm.brand = prm.brand_id; delete prm.brand_id }
      const rows = db.models.filter((x) => full || mine(x) || (!x.owner_agent_id && x.status === 'active' && cat(x.category_code)?.status === 'active' && brand(x.brand_id)?.status === 'active')).map((x) => tagged(me, modelOut(x, full || mine(x))))
      try { return ok(mockList(rows, prm, MODEL_LIST)) } catch (e) { if (e instanceof MockListError) return err(400, e.message); throw e }
    }
    if (!cat(body.category_code) || cat(body.category_code).status !== 'active') return err(400, 'category_code: 类别不存在或已停用')
    if (!brand(body.brand_id) || brand(body.brand_id).status !== 'active') return err(400, 'brand_id: 品牌不存在或已停用')
    if (!(body.model_no || '').trim()) return err(400, 'model_no: 必填')
    if (db.models.some((x) => x.brand_id === body.brand_id && x.model_no.toLowerCase() === body.model_no.trim().toLowerCase())) return err(409, `该品牌下已有型号 ${body.model_no}`)
    const bad = twinBad(body.twin_template); if (bad) return bad
    const ri = mockFlag('newco.mockCategoryForms') ? ratedIssues(kindOfCat(cat(body.category_code)), body.rated) : []
    if (ri.length) return err(422, ri.join('；'))
    const x = { id: ++db.seq.model, rated: {}, verify: 'manual', note: '', name: '', ...body, twin_template: body.twin_template || null, model_no: body.model_no.trim(), status: 'draft', ...(own ? { owner_agent_id: 2 } : {}) }   // 同后端：空串 = 不关联，存 null
    db.models.push(x); return ok(tagged(me, modelOut(x, true)), 201)
  }
  if ((m = p.match(/^\/admin\/models\/(\d+)$/))) {
    const x = db.models.find((y) => y.id === +m[1])
    if (!x || !sees(x) || (!full && !mine(x) && modelOut(x, false) && !(x.status === 'active' && cat(x.category_code)?.status === 'active' && brand(x.brand_id)?.status === 'active'))) return err(404, 'model not found')
    if (method === 'GET') {
      const all = full || mine(x)
      const ps = db.profiles.filter((y) => y.model_id === x.id && (all || y.status === 'published')).sort((a, b) => b.id - a.id).map(profOut)
      const vs = db.variants.filter((v) => v.model_id === x.id && (all || ps.some((y) => y.variant_id === v.id))).map((v) => ({ ...v, profiles: ps.filter((y) => y.variant_id === v.id) }))
      return ok({ model: tagged(me, modelOut(x, all)), variants: vs, profiles: ps, ...(me?.features?.model_spec === true ? { specs: specsOf(x, all) } : {}) })
    }
    const ident = ['category_code', 'brand_id', 'model_no'].filter((k) => body[k] != null && body[k] !== x[k])
    if (ident.length && modelOut(x, true).locked) return err(409, '已有发布过的点表：类别、品牌、型号号不能改')
    if (body.twin_template !== undefined) body = { ...body, twin_template: body.twin_template || null }   // 同后端：空串 = 不关联，存 null
    if (body.twin_template !== undefined && body.twin_template !== x.twin_template) { const bad = twinBad(body.twin_template); if (bad) return bad }   // 只校验改动的值
    Object.assign(x, Object.fromEntries(Object.entries(body).filter(([, v]) => v !== undefined))); return ok(tagged(me, modelOut(x, true)))
  }
  if ((m = p.match(/^\/admin\/models\/(\d+)\/variants$/)) && method === 'POST') {
    const x = db.models.find((y) => y.id === +m[1]); if (!x) return err(404, 'model not found')
    if (!/^[a-z][a-z0-9_]{0,39}$/.test(body.code || '')) return err(400, 'code: 小写字母开头，字母 / 数字 / 下划线，1–40 位')
    if (db.variants.some((v) => v.model_id === x.id && v.code === body.code)) return err(409, `本型号已有用法 ${body.code}`)
    const v = { id: ++db.seq.variant, model_id: x.id, code: body.code, name: body.name || body.code, note: body.note || '', source_template: null, status: 'active' }
    db.variants.push(v); return ok({ ...v }, 201)
  }
  if ((m = p.match(/^\/admin\/models\/(\d+)\/variants\/(\d+)$/)) && method === 'PATCH') {
    const v = db.variants.find((y) => y.id === +m[2] && y.model_id === +m[1]); if (!v) return err(404, 'variant not found')
    Object.assign(v, Object.fromEntries(Object.entries(body).filter(([, x]) => x != null))); return ok({ ...v })
  }
  if (p === '/admin/models/profile-plan' && method === 'POST') return Array.isArray(body?.points) && body.points.length && body.points.length <= 1000 ? ok(mockPlan(body, { ext: mockFlag('newco.mockPointTypes') })) : err(422, 'points: 1–1000 行')
  if ((m = p.match(/^\/admin\/models\/(\d+)\/profiles$/)) && method === 'POST') {
    const x = db.models.find((y) => y.id === +m[1]); if (!x) return err(404, 'model not found')
    if (x.status === 'retired') return err(409, '型号已停产，不能再加点表')
    const v = db.variants.find((y) => y.id === body.variant_id && y.model_id === x.id); if (!v) return err(400, 'variant_id: 不是本型号的用法')
    if (!body.content || typeof body.content !== 'object' || Array.isArray(body.content)) return err(422, 'content: 要是一个 JSON 对象')
    if (body.content.transport != null && !['modbus', 'lorawan', 'miot'].includes(body.content.transport)) return err(422, `transport ${JSON.stringify(body.content.transport)} 不支持（modbus / lorawan / miot）`)
    const version = Math.max(0, ...db.profiles.filter((y) => y.variant_id === v.id).map((y) => y.version)) + 1
    const pr = { id: ++db.seq.profile, model_id: x.id, variant_id: v.id, version, transport: body.content.transport || 'modbus', content: body.content, content_hash: hash(body.content), status: 'draft', note: body.note || '', created_at: new Date().toISOString(), published_at: null }
    db.profiles.push(pr); return ok(profOut(pr), 201)
  }
  if ((m = p.match(/^\/admin\/models\/profiles\/(\d+)\/(publish|retire)$/)) && method === 'POST') {
    const pr = db.profiles.find((y) => y.id === +m[1]); if (!pr) return err(404, 'profile not found')
    if (body?.confirm !== true) return err(400, 'confirm: 请求体要带 confirm: true')
    if (m[2] === 'publish') {
      if (pr.status !== 'draft') return err(409, `点表版本当前是 ${pr.status}，不能改成 published`)
      const e = validate(pr.content); if (e.length) return err(422, '点表校验不通过：' + e.join('；'))
      Object.assign(pr, { status: 'published', published_at: new Date().toISOString() })
      const mo = db.models.find((y) => y.id === pr.model_id); if (mo.status === 'draft') mo.status = 'active'
    } else {
      if (pr.status === 'retired') return err(409, '点表版本当前是 retired，不能改成 retired')
      pr.status = 'retired'
    }
    return ok(profOut(pr))
  }
  return err(404, 'not found')
}

// ---------- 规格（同后端 api_admin_models.py 规格一节的简化版） ----------
const specNorm = (s) => String(s || '').toLowerCase().replace(/[\s_-]+/g, '')
const seeded = new Set()
const specOut = (x) => ({ ...x, rated: { ...x.rated }, is_default: x.suffix === '' })
function ensureSpecs(m) {
  if (!db.specs.some((x) => x.model_id === m.id && x.suffix === '')) db.specs.push({ id: ++db.seq.spec, model_id: m.id, suffix: '', model_no: m.model_no, rated: { ...(m.rated || {}) }, variant_id: null, status: 'active', sort: 0 })
  if (seeded.has(m.id)) return
  seeded.add(m.id)
  for (const [suffix, rated] of (SPEC_SEED[m.id] || [])) db.specs.push({ id: ++db.seq.spec, model_id: m.id, suffix, model_no: m.model_no + suffix, rated, variant_id: null, status: 'active', sort: 0 })
}
const specsOf = (m, full) => { ensureSpecs(m); return db.specs.filter((x) => x.model_id === m.id && (full || x.status === 'active')).sort((a, b) => (a.suffix !== '') - (b.suffix !== '') || a.sort - b.sort || a.id - b.id).map(specOut) }
function specErrs(m, v, exceptId) {
  const e = []
  if ('suffix' in v && !specNorm(v.suffix)) e.push(`后缀 '${v.suffix}' 不能只有空白和 -、_`)
  if ('suffix' in v && db.specs.some((x) => x.model_id === m.id && x.id !== exceptId && x.suffix && specNorm(x.suffix) === specNorm(v.suffix))) e.push(`本系列已有后缀 ${v.suffix}`)
  if ('model_no' in v) {
    const hit = db.models.find((y) => y.brand_id === m.brand_id && specNorm(y.model_no) === specNorm(v.model_no))
    if (hit) e.push(`完整型号 ${v.model_no} 和该品牌的系列型号 ${hit.model_no} 重复`)
    const sh = db.specs.find((x) => x.id !== exceptId && x.suffix && db.models.find((y) => y.id === x.model_id)?.brand_id === m.brand_id && specNorm(x.model_no) === specNorm(v.model_no))
    if (sh) e.push(`该品牌下已有这个规格型号：${sh.model_no}`)
  }
  if (v.variant_id != null && !db.variants.some((y) => y.id === v.variant_id && y.model_id === m.id && y.status === 'active')) e.push(`点表用法 ${v.variant_id} 不属于该系列或已停用`)
  return e
}
const specVals = (m, b) => ({ suffix: String(b.suffix || '').trim().split(/\s+/).filter(Boolean).join(' '), model_no: (b.model_no || '').trim() || m.model_no + String(b.suffix || '').trim().split(/\s+/).filter(Boolean).join(' '),
  rated: b.rated || {}, variant_id: b.variant_id ?? null, sort: b.sort ?? 0 })
export function specsApi(method, p, body, me, full) {
  const m0 = p.match(/^\/admin\/models\/(\d+)\/specs(?:\/(batch|\d+))?$/)
  if (!m0) return null
  if (me?.features?.model_spec !== true) return { status: 404, json: { detail: '规格功能未开启（MODEL_SPEC）', code: 'feature_disabled' } }
  const m = db.models.find((y) => y.id === +m0[1])
  if (isMine(me, m)) full = true
  if (!m || (!full && m.status !== 'active')) return err(404, 'model not found')
  if (method === 'GET' && !m0[2]) return ok({ items: specsOf(m, full) })
  if (!full) return err(403, 'forbidden')
  ensureSpecs(m)
  if (method === 'POST' && (!m0[2] || m0[2] === 'batch') && m.status === 'retired') return err(409, '型号已停产，不能再加规格')
  if (method === 'POST' && !m0[2]) {
    const v = specVals(m, body || {}); const e = specErrs(m, v)
    if (e.length) return err(e[0].includes('重复') || e[0].includes('已有') ? 409 : 422, e[0])
    const x = { id: ++db.seq.spec, model_id: m.id, status: 'active', ...v }; db.specs.push(x); return ok(specOut(x), 201)
  }
  if (method === 'POST' && m0[2] === 'batch') {
    const items = body?.items || []
    if (!items.length || items.length > 200) return err(422, 'items: 1–200 行')
    const vs = items.map((b) => specVals(m, b)), bad = [], seenS = {}, seenN = {}
    vs.forEach((v, i) => {
      const e = specErrs(m, v)
      for (const [k, seen, what] of [[specNorm(v.suffix), seenS, '后缀'], [specNorm(v.model_no), seenN, '完整型号']]) { if (k in seen) e.push(`${what}和第 ${seen[k]} 行重复`); else seen[k] = i + 1 }
      if (e.length) bad.push({ row: i + 1, errors: e })
    })
    if (bad.length) return { status: 422, json: { detail: `${bad.length} 行有问题，整批未写入：` + bad.slice(0, 5).map((b) => `第 ${b.row} 行 ${b.errors[0]}`).join('；'), code: 'validation_failed', rows: bad } }
    return ok({ items: vs.map((v) => { const x = { id: ++db.seq.spec, model_id: m.id, status: 'active', ...v }; db.specs.push(x); return specOut(x) }) }, 201)
  }
  if (method === 'PATCH') {
    const x = db.specs.find((y) => y.id === +m0[2] && y.model_id === m.id); if (!x) return err(404, 'spec not found')
    const v = Object.fromEntries(Object.entries(body || {}).filter(([k, y]) => JSON.stringify(y) !== JSON.stringify(x[k])))
    if (x.suffix === '' && Object.keys(v).some((k) => k !== 'sort')) return err(422, '默认规格跟随系列，只能改排序；型号号、额定参数请改系列')
    const e = specErrs(m, v, x.id); if (e.length) return err(e[0].includes('重复') || e[0].includes('已有') ? 409 : 422, e[0])
    Object.assign(x, v); return ok(specOut(x))   // 同后端：只改后缀时完整型号不重拼
  }
  return err(404, 'not found')
}

// 第 8 段：项目设备配置模拟要读点表
export const modelRows = () => db.models
export const modelDb = () => db   // mockReview.js 用
export const categoryRows = () => db.categories
/** 带类别名、品牌名的型号（硬件详情的假档案用） */
export const modelInfo = (id) => { const m = db.models.find((x) => x.id === id); return m ? modelOut(m) : null }
export const profileRows = () => db.profiles
/** 配入时校验 spec_id 用（mockDevcfg.js） */
export const specRow = (id) => db.specs.find((x) => x.id === id) || null
export const modelSpecs = (id) => { const m = db.models.find((x) => x.id === id); return m ? specsOf(m, true) : [] }
export const modelVariants = (id) => db.variants.filter((v) => v.model_id === id)
// AI 导入存草稿（mockImport.js）：带「AI 整理，未实测」标记
export function addAiDraft(model_id, variant_id, content, note) {
  const version = Math.max(0, ...db.profiles.filter((y) => y.variant_id === variant_id).map((y) => y.version)) + 1, id = ++db.seq.profile
  db.profiles.push({ id, model_id, variant_id, version, transport: 'modbus', content, content_hash: hash(content), status: 'draft', note, created_at: new Date().toISOString(), published_at: null, source: 'ai_import', verified_at: null, ai_mark: 'AI 整理，未实测' })
  return id
}
