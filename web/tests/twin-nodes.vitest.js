// 组态孪生图 PR-5（图元统一，纯重构）：空压站图元抽成 components/twin/nodes/*.vue 以后，现有站的 2D 图一个元素都不变。
// 钉法：自动排布图（TwinProcess2D）横 / 竖两个方向、普通 / 告警 + 选中两种状态的整段 SVG（去掉 HTML 注释）和抽取前逐字相同
// （快照在抽取前的 3af4205 上生成，tests/__snapshots__/twin-nodes/）。站点：st-demo-01、演示工厂 B，再加一张凑齐全部空压站图元的图。
import { test, expect, afterEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { mount, flushPromises } from '@vue/test-utils'
import TwinProcess2D from '@/components/twin/TwinProcess2D.vue'
import { simStation } from '@/twin/sim.js'

const read = (p) => JSON.parse(readFileSync(resolve(process.cwd(), p), 'utf8'))   // vitest 在 web/ 下跑
// 旧格式文件直接当布局用（resolve_layout 只补名称 / 型号 / has_points，这里按 points 补 has_points）
const v1 = (doc) => ({ ...doc, devices: doc.devices.map((d) => ({ ...d, has_points: !!Object.keys(d.points || {}).length })) })
const V = (key, label, unit, value, quality = 'GOOD', kind = 'measured') => ({ key, label, unit, value, quality, kind })

// 凑齐全部空压站图元：并联 3 机（加载 / 卸载 / 故障）、带压力带的罐（低于下限）、无测点罐、过滤器 / 冷干机（手机压成一行）、
// 调压过滤器、放气阀、总管、车间、联控柜、单读数传感器、多读数传感器（卡片）、水泵卡片、没有位号的机组（自动底图写名称）
const all = {
  station_name: '全图元',
  devices: [
    { id: 'c1', type: 'compressor', tag: 'C-01', name: '1# 空压机', rated_kw: 37, drive: 'vsd', drive_name: '变频', meter_tag: 'EM-01', has_points: true },
    { id: 'c2', type: 'compressor', tag: 'C-02', name: '2# 空压机', rated_kw: 55, drive_name: '定频', has_points: true },
    { id: 'c3', type: 'compressor', name: '3# 空压机（没有位号）', template: 'compressor.screw', has_points: true },
    { id: 'v1', type: 'tank', tag: 'V-01', name: '湿罐', volume_m3: 2, has_points: true, band: { low_mpa: 0.52, high_mpa: 0.78, load_mpa: 0.57, unload_mpa: 0.75, scale: [0.45, 0.85] } },
    { id: 'f1', type: 'filter', tag: 'F-01', name: '前置过滤器' },
    { id: 'd1', type: 'dryer', tag: 'D-01', name: '冷干机' },
    { id: 'f2', type: 'filter', tag: 'F-02', name: '精密过滤器' },
    { id: 'v2', type: 'tank', tag: 'V-02', name: '干罐', volume_m3: 3 },
    { id: 'r1', type: 'regulator', tag: 'PRV-01', name: '调压过滤器' },
    { id: 'hdr', type: 'header', tag: 'PT-101', name: '总管', has_points: true },
    { id: 'vt', type: 'vent', tag: 'BV-01', name: '放气阀' },
    { id: 'ws', type: 'workshop', name: '用气车间' },
    { id: 'cc', type: 'controller', tag: 'CP-01', name: '联控柜' },
    { id: 'te', type: 'sensor', tag: 'TE-01', name: '室温', has_points: true, values_meta: { t: { label: '温度', unit: '℃' } } },
    { id: 'th', type: 'sensor', tag: 'TH-01', name: '温湿度', has_points: true, values_meta: { t: { label: '温度', unit: '℃' }, rh: { label: '湿度', unit: '%' } } },
    { id: 'p1', type: 'pump', tag: 'CWP-01', name: '1# 冷却水泵（变频）', has_points: true, values_meta: { freq_hz: { label: '频率', unit: 'Hz' } } },
  ],
  links: [['c1', 'v1'], ['c2', 'v1'], ['c3', 'v1'], ['v1', 'f1'], ['f1', 'd1'], ['d1', 'f2'], ['f2', 'v2'], ['v2', 'r1'], ['r1', 'hdr'], ['hdr', 'vt'], ['hdr', 'ws']],
}
const liveAll = {
  summary: { treatment_drop: { from: 'v1', to: 'v2', value: 0.061, warn: true, threshold: 0.05 } },
  devices: {
    c1: { state: 'LOAD', label: '运行加载', delivering: true, running: true, values: [V('p_kw', '功率', 'kW', 31.25)] },
    c2: { state: 'UNLOAD', label: '运行卸载', running: true, values: [V('p_kw', '功率', 'kW', 9.8)] },
    c3: { state: 'FAULT', label: '故障', values: [V('p_kw', '功率', 'kW', null, 'BAD_OPEN')] },
    v1: { state: 'LOW', label: '低于下限', values: [V('p', '压力', 'MPa(G)', 0.498)] },
    hdr: { state: 'MEASURED', label: '实测', values: [V('p', '压力', 'MPa(G)', 0.471)] },
    te: { state: 'MEASURED', label: '实测', values: [V('t', '温度', '℃', 24.5)] },
    th: { state: 'OFFLINE', label: '离线', values: [V('t', '温度', '℃', null, 'STALE'), V('rh', '湿度', '%', 61)] },
    p1: { state: 'RUN', label: '运行', running: true, values: [V('freq_hz', '频率', 'Hz', 42.5)] },
  },
}
// 告警 + 选中：每隔两台挂一条告警（严重 / 警告 / 提示轮着来），选中第 2 台
const SEV = ['critical', 'warning', 'info']
function withAlarms(layout, live) {
  const devices = { ...(live?.devices || {}) }
  layout.devices.forEach((d, i) => {
    if (i % 3 === 0) devices[d.id] = { state: 'UNKNOWN', values: [], ...devices[d.id], alarm: { severity: SEV[(i / 3) % 3], title: '排气温度过高持续五分钟' } }
  })
  return { live: { ...live, devices }, selected: layout.devices[1].id }
}
const demoLive = (lay) => ({ devices: Object.fromEntries(lay.devices.map((d) => [d.id, {
  state: d.type === 'compressor' ? 'LOAD' : d.type === 'tank' && d.band ? 'NORMAL' : d.has_points ? 'MEASURED' : 'NO_POINT',
  delivering: d.type === 'compressor',
  values: Object.keys(d.points || {}).map((k) => V(k, k, k === 'p_kw' ? 'kW' : k === 'p' ? 'MPa(G)' : '', k === 'p' ? 0.652 : 30.5)),
}])) })

const SITES = {
  'st-demo-01': v1(read('../config/twin/st-demo-01.json')),
  'demo-b': v1(read('../tests/fixtures/twin_demo_site.json')),
  all,
}
const CASES = Object.entries(SITES).flatMap(([name, lay]) => ['h', 'v'].flatMap((o) => [false, true].map((al) => [name, o, al, lay])))

// 比的是渲染出来的元素和属性：去掉 HTML 注释（模板注释、v-if 占位，开发构建才有、不上屏），每个标签一行便于看差异
const svgOf = (wr) => wr.find('svg.tw2d').element.outerHTML.replace(/<!--[\s\S]*?-->/g, '').replace(/></g, '>\n<')

let w
afterEach(() => { w?.unmount(); w = null; simStation.value = false })

test.each(CASES)('%s orient=%s 告警=%s：2D 图和抽取图元前逐字相同', async (name, o, al, layout) => {
  simStation.value = name === 'demo-b'   // 模拟站：「实测」写成「模拟」、徽标虚线
  const base = name === 'all' ? liveAll : demoLive(layout)
  const { live, selected } = al ? withAlarms(layout, base) : { live: base, selected: null }
  w = mount(TwinProcess2D, { props: { layout, live, selected, orient: o } })
  await flushPromises()
  await expect(svgOf(w)).toMatchFileSnapshot(`__snapshots__/twin-nodes/${name}-${o}${al ? '-alarm' : ''}.html`)
})
