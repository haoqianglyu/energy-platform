// 组态孪生图 PR-5（图元统一，纯重构）：空压站图元抽成 components/twin/nodes/*.vue 以后，现有站的 2D 图一个元素都不变。
// PR-5b（2D 精修，有意的外观变化）：快照按定稿设计稿重新生成（-u），以后照样钉住整段 SVG，防止无意的变化。
// 钉法：自动排布图（TwinProcess2D）横 / 竖两个方向、普通 / 告警 + 选中两种状态的整段 SVG（去掉 HTML 注释）和抽取前逐字相同
// （快照都在抽取前的代码上生成：先在 3af4205 上提交，solo-* 和冷站的是后补的，把组件换回 3af4205 的版本生成，tests/__snapshots__/twin-nodes/）。站点：st-demo-01、演示工厂 B，再加一张凑齐全部空压站图元的图。
// 另：坐标式图（TwinSchematic2D）能按坐标画空压站各类。
import { describe, test, expect, afterEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { mount, flushPromises } from '@vue/test-utils'
import TwinProcess2D from '@/components/twin/TwinProcess2D.vue'
import TwinSchematic2D from '@/components/twin/TwinSchematic2D.vue'
import { simStation } from '@/twin/sim.js'
import { freeze2D, maskStale, tw } from '@/twin/state.js'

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

// 单台的过滤器 / 有测点的冷干机：手机上不压成一行，画完整图元
const solo = {
  devices: [
    { id: 'c1', type: 'compressor', tag: 'C-01', name: '空压机', has_points: true },
    { id: 'f1', type: 'filter', tag: 'F-01', name: '过滤器' },
    { id: 'd1', type: 'dryer', tag: 'D-01', name: '冷干机', has_points: true },
    { id: 'v1', type: 'tank', tag: 'V-01', name: '罐（无压力带）', template: 'tank.vertical', has_points: true },
    { id: 'ws', type: 'workshop', name: '车间' },
  ],
  links: [['c1', 'f1'], ['f1', 'd1'], ['d1', 'v1'], ['v1', 'ws']],
}
const SITES = {
  'st-demo-01': v1(read('../config/twin/st-demo-01.json')),
  'demo-b': v1(read('../tests/fixtures/twin_demo_site.json')),
  all,
  solo,
}
const CASES = Object.entries(SITES).flatMap(([name, lay]) => ['h', 'v'].flatMap((o) => [false, true].map((al) => [name, o, al, lay])))

// 比的是渲染出来的元素和属性：去掉 HTML 注释（模板注释、v-if 占位，开发构建才有、不上屏），每个标签一行便于看差异
const svgOf = (wr) => wr.find('svg.tw2d').element.outerHTML.replace(/<!--[\s\S]*?-->/g, '').replace(/></g, '>\n<')

let w
afterEach(() => { w?.unmount(); w = null; simStation.value = false })

test.each(CASES)('%s orient=%s 告警=%s：2D 图整段 SVG 和快照相同', async (name, o, al, layout) => {
  simStation.value = name === 'demo-b'   // 模拟站：「实测」写成「模拟」、徽标虚线
  const base = name === 'all' ? liveAll : name === 'solo' ? { devices: { v1: { state: 'MEASURED', label: '实测', values: [V('p', '压力', 'MPa(G)', 0.6)] } } } : demoLive(layout)
  const { live, selected } = al ? withAlarms(layout, base) : { live: base, selected: null }
  w = mount(TwinProcess2D, { props: { layout, live, selected, orient: o } })
  await flushPromises()
  await expect(svgOf(w)).toMatchFileSnapshot(`__snapshots__/twin-nodes/${name}-${o}${al ? '-alarm' : ''}.html`)
})

// 几台空压机共用进储气罐的那段管：停着的排在后面也不能把它盖成灰的。横排、竖排、固化成坐标的图都一样
test.each(['h', 'v', '固化'])('共用管段：有气流的画在上面（%s）', async (o) => {
  const layout = { devices: [['c1', 'compressor'], ['c2', 'compressor'], ['c3', 'compressor'], ['v1', 'tank']].map(([id, type]) => ({ id, type, tag: id, name: id, has_points: true })), links: [['c1', 'v1'], ['c2', 'v1'], ['c3', 'v1']],
    topology: { pipes: ['c1', 'c2', 'c3'].map((c, i) => ({ id: `p${i}`, a: [c, 'out'], b: ['v1', 'in'], medium: 'air' })) } }
  const live = { devices: { c1: { state: 'LOAD', running: true, values: [] }, c2: { state: 'STOP', running: false, values: [] }, c3: { state: 'STOP', running: false, values: [] }, v1: { state: 'MEASURED', values: [] } } }
  const lay = o === '固化' ? { ...layout, view2d: { nodes: freeze2D(layout) } } : layout
  w = mount(TwinProcess2D, { props: { layout: lay, live, orient: o === '固化' ? 'h' : o } }); await flushPromises()
  const off = w.findAll('.tsc-pipe').map((p) => p.classes('tsc-off'))
  expect(off).toEqual([true, true, false])   // c1 在供气：最后画，压在共用的那段上面
})

// 空压站图里手画的两根管交叉：供气的画在上面，拱也在它身上（先排先后再算拱，不会被压断）
test('交叉的管：有气流的在上面，拱在上面那根', async () => {
  const D = (id, type) => ({ id, type, tag: id, name: id, has_points: true })
  const layout = { devices: [D('c1', 'compressor'), D('c2', 'compressor'), D('v1', 'tank'), D('v2', 'tank')], links: [['c1', 'v1'], ['c2', 'v2']],
    topology: { pipes: [{ id: 'p1', a: ['c1', 'out'], b: ['v1', 'in'], medium: 'air' }, { id: 'p2', a: ['c2', 'out'], b: ['v2', 'in'], medium: 'air' }] },
    view2d: { nodes: { c1: [100, 100], c2: [100, 400], v1: [900, 400], v2: [900, 100] }, pipes: { p1: [[200, 100], [500, 100], [500, 400], [800, 400]], p2: [[200, 400], [400, 400], [400, 250], [700, 250], [700, 100], [800, 100]] } } }
  const live = { devices: { c1: { state: 'LOAD', running: true, values: [] }, c2: { state: 'STOP', running: false, values: [] } } }
  w = mount(TwinSchematic2D, { props: { layout, live } }); await flushPromises()
  const ps = w.findAll('.tsc-pipe'), curves = (p) => (p.attributes('d').match(/[AQC]/g) || []).length
  expect(ps.map((p) => p.classes('tsc-off'))).toEqual([true, false])
  const plain = mount(TwinSchematic2D, { props: { layout: { ...layout, topology: { pipes: [layout.topology.pipes[0]] } }, live } })
  expect(curves(ps[1])).toBeGreaterThan(curves(plain.find('.tsc-pipe')))   // 上面这根比单独画时多一个拱
  plain.unmount()
})

// 坐标式图（TwinSchematic2D，编辑器 PR-7 在它上面做）：空压站各类按坐标画，用的是同一套图元（横向画法）
const air = {
  station_name: '坐标式空压站',
  devices: [
    { id: 'c1', type: 'compressor', tag: 'C-01', name: '1# 空压机', rated_kw: 37, has_points: true },
    { id: 'v1', type: 'tank', tag: 'V-01', name: '湿罐', has_points: true, band: { low_mpa: 0.52, high_mpa: 0.78, load_mpa: 0.57, unload_mpa: 0.75 } },
    { id: 'f1', type: 'filter', tag: 'F-01', name: '前置过滤器' },
    { id: 'd1', type: 'dryer', tag: 'D-01', name: '冷干机' },
    { id: 'hdr', type: 'header', tag: 'PT-101', name: '总管', has_points: true },
    { id: 'ws', type: 'workshop', name: '用气车间' },
    { id: 'ch1', type: 'chiller', tag: 'CH-1', name: '1# 冷水机组' },   // 冷站类型照旧画坐标式卡片
    { id: 'mb', type: 'header', name: '供气母管' },                       // 画成母管（bars）
  ],
  links: [['c1', 'v1'], ['v1', 'f1'], ['f1', 'd1'], ['d1', 'hdr'], ['hdr', 'ws']],
  topology: { pipes: [
    { id: 'p1', a: ['c1', 'out'], b: ['v1', 'in'], medium: 'air' },
    { id: 'p2', a: ['v1', 'out'], b: ['f1', 'in'], medium: 'air' },
    { id: 'p3', a: ['f1', 'out'], b: ['d1', 'in'] },   // 没写介质：同压缩空气画灰管
    { id: 'p4', a: ['d1', 'out'], b: ['mb', 'in'] },
    { id: 'p5', a: ['hdr', 'out'], b: ['ws', 'in'], medium: 'water' },   // 普通水：灰管，提示写「水」
  ] },
  view2d: { size: [1400, 600], nodes: { c1: [100, 200], v1: [300, 200], f1: [480, 200], d1: [600, 200], hdr: [780, 200], ws: [940, 200], ch1: [300, 480] },
    pipes: { p1: [[130, 200], [278, 200]], p2: [[322, 200], [460, 200]], p3: [[500, 200], [565, 200]], p5: [[842, 200], [900, 200]] }, bars: { mb: [[600, 300], [900, 300]] } },
}
const liveAir = { devices: {
  c1: { state: 'LOAD', label: '运行加载', delivering: true, running: true, values: [V('p_kw', '功率', 'kW', 30.5)] },
  v1: { state: 'NORMAL', label: '压力正常', values: [V('p', '压力', 'MPa(G)', 0.652)], alarm: { severity: 'warning', title: '压力波动' } },
  hdr: { state: 'MEASURED', label: '实测', values: [V('p', '压力', 'MPa(G)', 0.621)] },
} }

test('坐标式图能画 compressor / tank / filter / dryer / header / workshop：按坐标摆、用共用图元、可点选', async () => {
  w = mount(TwinSchematic2D, { props: { layout: air, live: liveAir, selected: 'f1' } })
  await flushPromises()
  const node = (t) => w.find(`.tsc .tw2d .tw-node.tw-t-${t}`)
  for (const [id, t] of [['c1', 'compressor'], ['v1', 'tank'], ['f1', 'filter'], ['d1', 'dryer'], ['hdr', 'header'], ['ws', 'workshop']]) {
    expect(node(t).exists(), t).toBe(true)
    expect(node(t).attributes('transform'), t).toBe(`translate(${air.view2d.nodes[id].join(',')})`)
    expect(node(t).find('.tsc-card').exists(), t).toBe(false)   // 不是退回坐标式卡片
  }
  // 各自的图元：空压机机身 + 功率、储气罐压力条 + 罐压 + 告警框、过滤器菱形、冷干机方框、总管 + 压力、车间箭头
  // PR-5b：外观按设计稿（3.3 图元规格）——空压机 132 × 64、冷干机 124 × 64、车间 132 × 56 的横卡，过滤器滤头 44 宽
  expect(node('compressor').find('rect.tw-tile').attributes('width')).toBe('132')
  expect(node('compressor').text()).toContain('30.5')
  expect(node('tank').find('.tw-bar .tw-bar-fill').exists()).toBe(true)
  expect(seen(node('tank'))).toContain('0.65MPa')
  expect(node('tank').find('.tw-halo.tw-sev-warning').exists()).toBe(true)
  expect(node('filter').findAll('rect.tw-tile').at(-1).attributes('width')).toBe('44')
  expect(node('dryer').find('rect.tw-tile').attributes('width')).toBe('124')
  expect(node('header').find('.tw-pipe-hdr').exists()).toBe(true)
  expect(node('header').text()).toContain('0.62')
  expect(node('workshop').text()).toContain('用气车间')
  // 选中 / 点选和自动排布图一样
  expect(node('filter').classes()).toContain('tw-sel')
  await node('dryer').trigger('click')
  expect(w.emitted('select')).toEqual([['d1']])
  // 冷站类型：冷机按通用卡片；压缩空气管道，空压机加载时有流向动画
  expect(w.find('.tw-node.tw-t-chiller .tw-card').exists()).toBe(true)   // PR-5b：两套通用卡片合成 nodes/Card.vue
  // PR-5b：普通水按设计稿 3.5 用自己的灰蓝（tsc-water），压缩空气 / 没写介质仍是压缩空气色
  expect(w.findAll('path.tsc-pipe.tsc-air').length).toBe(3)
  expect(w.findAll('path.tsc-pipe.tsc-water').length).toBe(1)
  expect(w.findAll('path.tsc-flow').length).toBe(4)
  // 悬停提示按原始介质：压缩空气 / 没写介质（空）/ 水
  expect(w.findAll('path.tsc-pipe').map((p) => p.find('title').text())).toEqual(['压缩空气', '压缩空气', '', '水'])
  expect(w.find('marker#tsc-a-air').exists()).toBe(true)
  expect(w.find('line.tsc-bar').classes()).toContain('tsc-air')   // 母管的介质同样归成灰管（没写介质时不再是看不见的 tsc-undefined）
})

test('坐标式图的冷站类型也用 nodes/ 里的图元：冷机按通用卡片（和自动排布图同一个 Card），泵 / 流量计各有图元', async () => {
  const lay = { devices: [{ id: 'ch1', type: 'chiller', name: '1# 冷水机组' }, { id: 'p1', type: 'pump', name: '1# 泵' }, { id: 'fm', type: 'sensor', template: 'flowmeter.emf', name: '流量计' }],
    links: [], topology: { pipes: [] }, view2d: { size: [800, 400], nodes: { ch1: [200, 100], p1: [400, 100], fm: [600, 100] } } }
  w = mount(TwinSchematic2D, { props: { layout: lay, live: null } })
  await flushPromises()
  expect(w.find('.tw-node.tw-t-chiller .tw-card').exists()).toBe(true)
  expect(w.find('.tsc-card').exists()).toBe(false)
  expect(w.find('.tw-node.tw-t-pump .tw-sym').exists()).toBe(true)
  expect(w.find('.tw-node.tw-t-sensor .tw-inst').text()).toBe('FM')
})

// 冷站坐标式图（st-chiller-01 手写 + 自动冷站网格图）：加了空压站图元以后，整段 SVG 和改动前逐字相同
// （快照在改动前的 TwinSchematic2D 上生成；数据是后端 resolve_layout + build_live 的输出，读数假值）
test.each([['twin-chiller-01', false], ['twin-chiller-01', true], ['twin-auto-chiller', false], ['twin-auto-chiller', true]])('冷站坐标式图 %s 告警=%s：整段 SVG 和快照相同', async (name, al) => {
  const { layout, live: base } = read(`tests/fixtures/${name}.json`)
  const { live, selected } = al ? withAlarms(layout, base) : { live: base, selected: null }
  w = mount(TwinSchematic2D, { props: { layout, live, selected } })
  await flushPromises()
  await expect(w.find('svg.tsc').element.outerHTML.replace(/<!--[\s\S]*?-->/g, '').replace(/></g, '>\n<'))
    .toMatchFileSnapshot(`__snapshots__/twin-nodes/${name}${al ? '-alarm' : ''}.html`)
})

// 点选 / 键盘（Enter、空格）：自动排布图经 TwinNode → TwinProcess2D 向上发出设备 id；坐标式图同样。
// 用父组件真正收到的 onSelect 断言（test-utils 的 emitted() 会把子组件发出的同名事件也记上，拦不住父组件漏转发）
const keys = async (n) => { await n.trigger('keydown', { key: 'Enter' }); await n.trigger('keydown', { key: ' ' }); await n.trigger('keydown', { key: 'a' }) }
test.each(['h', 'v'])('自动排布图（orient=%s）：点空压机、对储气罐按 Enter / 空格都发出 select，别的键不发', async (o) => {
  const got = []
  w = mount(TwinProcess2D, { props: { layout: all, live: liveAll, orient: o, onSelect: (id) => got.push(id) } })
  await flushPromises()
  await w.find('.tw-node.tw-t-compressor').trigger('click')
  expect(got).toEqual(['c1'])
  await keys(w.find('.tw-node.tw-t-tank'))
  expect(got).toEqual(['c1', 'v1', 'v1'])
})

test('坐标式图（经 TwinProcess2D 转给 TwinSchematic2D，看板就是这条路）：对空压站图元按 Enter / 空格发出 select，别的键不发', async () => {
  const got = []
  w = mount(TwinProcess2D, { props: { layout: air, live: liveAir, onSelect: (id) => got.push(id) } })
  await flushPromises()
  await keys(w.find('.tw2d .tw-node.tw-t-tank'))
  expect(got).toEqual(['v1', 'v1'])
})

// 图上看得见的字：不算悬停提示 <title>
const seen = (n) => { const e = n.element.cloneNode(true); e.querySelectorAll('title').forEach((t) => t.remove()); return e.textContent }
// F4：过滤器绑了压差，状态行换成读数；没读到写离线；没绑的只写名字（虚线框）。横、竖两个方向都有，手机上不再压成小图标
test.each(['h', 'v'])('过滤器压差、车间流量绑上以后图上出读数（%s）', async (orient) => {
  const layout = { devices: solo.devices.map((d) => (['f1', 'ws'].includes(d.id) ? { ...d, has_points: true, points: {} } : d)), links: solo.links }
  const text = async (f1, ws = { state: 'MEASURED', label: '实测', values: [V('flow', '用气流量', 'm³/h', 120)] }) => {
    const live = { devices: { f1, ws } }
    w?.unmount(); w = mount(TwinProcess2D, { props: { layout, live, orient } }); await flushPromises()
    return ['f1', 'ws'].map((id) => seen(w.find(`.tw-node[data-id="${id}"]`)))
  }
  const [f, ws] = await text({ state: 'MEASURED', label: '实测', values: [V('dp', '压差', 'kPa', 6)] })
  expect(f).toContain('6.0 kPa'); expect(f).not.toContain('无测点'); expect(ws).toContain('120.0')
  expect((await text({ state: 'OFFLINE', label: '离线', values: [V('dp', '压差', 'kPa', null, 'STALE')] }))[0]).toContain('离线')
  const none = { state: 'NO_POINT', label: '无测点', values: [] }
  expect((await text(none))[0]).toBe('过滤器')
  // 车间：没读到写状态，不写「— m³/h」；上千的不带小数
  const off = (await text(none, { state: 'FAULT', label: '用气流量 断线', values: [V('flow', '用气流量', 'm³/h', null, 'BAD_OPEN')] }))[1]
  expect(off).toContain('断线'); expect(off).not.toContain('m³/h')
  expect((await text(none, { state: 'MEASURED', label: '实测', values: [V('flow', '用气流量', 'm³/h', 12000)] }))[1]).toMatch(/12000\s*m³/)
  // 断连后的长状态字截断，不出占位框
  const cut = maskStale({ devices: { f1: { state: 'MEASURED', label: '实测', values: [V('dp', '压差', 'kPa', 6)] } } }, 125000).devices.f1
  const long = (await text(cut))[0]; expect(long).toContain('离线'); expect(long).toContain('…')
})

// #232 Opus 第 1 轮：读数一个字都不能少；有告警时这一行写告警、读数看侧栏（同单读数传感器）
test.each(['h', 'v'])('过滤器读数不截断；有告警写告警（%s）', async (orient) => {
  const node = async (name, tag, value, alarm, off) => {
    const layout = { devices: solo.devices.map((d) => (d.id === 'f1' ? { ...d, name, tag, has_points: true, points: {} } : d)), links: solo.links }
    w?.unmount(); w = mount(TwinProcess2D, { props: { layout, live: { devices: { f1: { state: off ? 'OFFLINE' : 'MEASURED', label: off || '实测', values: [V('dp', '压差', 'kPa', value)], alarm } } }, orient } }); await flushPromises()
    return w.find('.tw-node[data-id="f1"]')
  }
  for (const [name, tag, value, want] of [['1# 精密过滤器', 'FL-101', 6, '6.0 kPa'], ['空压站后置精密过滤器', 'FLT-1001', 1200, '1200.0 kPa'], ['过滤器', 'F-1', 6, '6.0 kPa']]) {
    const n = await node(name, tag, value)
    expect(n.find('.tw-st').text(), name).toBe(want)
  }
  expect((await node('过滤器', 'F-1', 6)).text()).not.toContain('F-1')   // 位号不上图
  // 没读到：原因要看得见，放不下先去掉测点名
  for (const [name, tag] of [['1# 精密过滤器', 'FL-101'], ['空压站后置精密过滤器', 'FLT-1001']]) {
    expect(seen(await node(name, tag, null, undefined, '压差 断线')), name).toContain('断线')
    expect(seen(await node(name, tag, null, undefined, '离线')), name).toContain('离线')
  }
  const cut = await node('空压站后置精密过滤器', 'FLT-1001', null, undefined, '离线（数据中断 125 s）')
  expect(seen(cut)).toContain('离线（'); expect(cut.find('.tw-st title').text()).toBe('离线（数据中断 125 s）')
  const a = await node('过滤器', 'F-1', 6, { severity: 'critical', title: '压差高' })
  expect(a.find('.tw-st.tw-al').text()).toContain('严重'); expect(a.text()).not.toContain('kPa')
})

// F4c：手写的草稿、旧版本里压力带可能缺一个数 → 只是不画压力条，整张图照画
test('压力带缺一个数：罐照画、不画压力条，别的图元不受影响', async () => {
  const at = async (band) => { w?.unmount(); w = mount(TwinProcess2D, { props: { layout: { devices: solo.devices.map((d) => (d.id === 'v1' ? { ...d, band } : d)), links: solo.links }, live: { devices: {} }, orient: 'h' } }); await flushPromises(); return w }
  const full = { low_mpa: 0.52, high_mpa: 0.78, load_mpa: 0.57, unload_mpa: 0.75 }
  expect((await at(full)).find('.tw-node[data-id="v1"] .tw-bar').exists()).toBe(true)
  const { load_mpa, ...half } = full
  for (const b of [half, { ...full, high_mpa: 'x' }]) { await at(b); expect(w.find('.tw-bar').exists()).toBe(false); expect(w.findAll('.tw-node').length).toBe(solo.devices.length) }
})

// T1：横卡（空压机、干燥机、车间）只留名字、状态、一个数；位号、电表编号、额定参数、数据性质都不上图
describe('横卡：名字、状态、一个数', () => {
  const dev = { id: 'c1', type: 'compressor', tag: 'C-01', meter_tag: 'EM-01', name: '1# 空压机', rated_kw: 37, drive: 'vsd', drive_name: '变频', has_points: true }
  const draw = async (d, live, orient = 'h') => { w?.unmount(); w = mount(TwinProcess2D, { props: { layout: { devices: [{ ...dev, ...d }, { id: 'v1', type: 'tank', name: '罐' }], links: [['c1', 'v1']] }, live: { devices: { c1: live } }, orient } }); await flushPromises(); return w.find('[data-id="c1"]') }
  const kw = (value, kind = 'measured', quality = 'GOOD') => [{ ...V('p_kw', '功率', 'kW', value, quality), kind }]
  test('不写位号、电表、额定、实测；卸载写「不出气」；停机的数变淡', async () => {
    const n = await draw({}, { state: 'UNLOAD', label: '运行卸载', values: kw(12.4) })
    expect(seen(n)).toBe('1# 空压机卸载12.4kW不出气')
    expect((await draw({}, { state: 'STOP', label: '停机', values: kw(0) })).find('.tw-val').classes()).toContain('dim')
  })
  test('变频机：负载百分数跟在状态后面，名字放不下时挪到右下，名字不截断', async () => {
    const n = await draw({}, { state: 'RUN', label: '运行', load_pct: 81.6, values: kw(30.2) })
    expect(seen(n)).toContain('82%'); expect(seen(n)).toContain('1# 空压机')
  })
  test('估算的数前面有「≈」；没读到不写「— kW」', async () => {
    expect(seen(await draw({}, { state: 'LOAD', label: '运行加载', values: kw(30.2, 'estimated') }))).toContain('≈30.2')
    const off = seen(await draw({}, { state: 'OFFLINE', label: '离线', values: kw(null, 'measured', 'STALE') }))
    expect(off).toContain('离线'); expect(off).not.toMatch(/kW|—/)
  })
  test('告警三级：严重写「告警」+ 原因，警告写「警告」+ 原因；提示级状态照旧、不写原因', async () => {
    const at = (severity) => draw({}, { state: 'LOAD', label: '运行加载', values: kw(30.2), alarm: { severity, title: '超温' } })
    let n = await at('critical'); expect(seen(n)).toContain('告警'); expect(seen(n)).toContain('超温'); expect(n.find('rect.al-critical').exists()).toBe(true)
    n = await at('warning'); expect(seen(n)).toContain('警告'); expect(n.find('.tw-ic.tw-sev-warning path.r').exists()).toBe(true)
    n = await at('info'); expect(n.find('.tw-ic.tw-sev-info').exists()).toBe(true); expect(seen(n)).toContain('加载'); expect(seen(n)).not.toContain('超温'); expect(n.find('.tw-halo').exists()).toBe(false)
  })
})

// 断数、离线、断线：状态字短写，原因放第二行；不出卡片、不压名字（#354 Opus 第 1 轮）
test.each([['数据中断', null, 125000], ['离线（未接入）', '离线（未接入）'], ['状态未知', '状态未知'], ['用气流量 断线', '用气流量 断线'], ['长告警', '停机', 0, 'critical'], ['提示', '离线（未接入）', 0, 'info']])('横卡的状态字不出卡片、不压名字：%s', async (_, label, cut, sev) => {
  const layout = { devices: [['c1', 'compressor', '1# 空压机'], ['d1', 'dryer', '冷干机'], ['ws', 'workshop', '用气车间']].map(([id, type, name]) => ({ id, type, name, has_points: true, points: { p: 'x' } })), links: [['c1', 'd1'], ['d1', 'ws']] }
  const live = { devices: Object.fromEntries(layout.devices.map((d) => [d.id, { state: label ? 'OFFLINE' : 'RUN', label: label || '运行', values: [V('p', '功率', 'kW', label ? null : 30)], alarm: sev && { severity: sev, title: `${d.name}排气温度过高` } }])) }
  w = mount(TwinProcess2D, { props: { layout, live: cut ? maskStale(live, cut) : live, orient: 'h' } }); await flushPromises()
  for (const d of layout.devices) {
    const n = w.find(`[data-id="${d.id}"]`), W = +n.find('rect.tw-tile').attributes('width'), nm = n.find('text.tw-tag'), st = n.find('text.tw-st')
    const left = W / 2 - 23 - tw(seen(st))
    expect(left, d.id).toBeGreaterThanOrEqual(+nm.attributes('x') + tw(seen(nm), 13))
    expect(seen(nm), d.id).toBe(d.name)   // 名字一个字不少
    const note = n.find('.tw-note'); if (note.exists()) expect(tw(seen(note)), d.id).toBeLessThanOrEqual(W - 24)
    if (sev === 'critical') { expect(seen(note)).toMatch(/^(离线|停机) · 排气|^排气/); expect(seen(note)).not.toContain(d.name) }
  }
})

// 提示级告警只加标记，不顶掉状态和读数（#354 Opus 第 2 轮）
test.each([
  ['h', 'v1', '低于下限', { state: 'LOW', label: '低于下限', values: [V('p', '压力', 'MPa(G)', 0.498)] }],
  ['h', 'v1', '离线', { state: 'OFFLINE', label: '离线', values: [V('p', '压力', 'MPa(G)', null)] }],
  ['h', 'f1', '6.0 kPa', { state: 'MEASURED', label: '实测', values: [V('p', '压差', 'kPa', 6)] }],
  ['v', 'c1', '停机', { state: 'STOP', label: '停机', values: [V('p_kw', '功率', 'kW', 0)] }],
])('提示级告警不顶掉状态和读数：%s %s %s', async (orient, id, want, d) => {
  const D = (i, type, name) => ({ id: i, type, name, has_points: true, points: { p: 'x' } })
  const layout = { devices: [D('c1', 'compressor', '1# 空压机'), D('v1', 'tank', '储气罐'), D('f1', 'filter', '过滤器')], links: [['c1', 'v1'], ['v1', 'f1']] }
  const draw = async (severity) => { w?.unmount(); w = mount(TwinProcess2D, { props: { layout, orient, live: { devices: { [id]: { ...d, alarm: { severity, title: '压力带偏宽' } } } } } }); await flushPromises(); return w.find(`[data-id="${id}"]`) }
  let n = await draw('info')
  expect(n.find('.tw-sev-info').exists()).toBe(true); expect(seen(n)).toContain(want)
  if (want === '低于下限') expect(seen(n)).toContain('0.498')   // 不写成 0.50（正好等于下限，看着矛盾）
  if (want === '离线') { n = await draw('critical'); expect(seen(n)).toContain('离线 · 压'); expect(n.find('.tw-ic.tw-sev-critical').exists()).toBe(true) }
})
