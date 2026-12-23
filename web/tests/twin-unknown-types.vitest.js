// 组态孪生图 PR-2：没有专门图元的类型（冷机、冷却塔、分集水器、末端、以后新加的类型）2D 按通用卡片画、3D 按机柜画，
// 不再「2D 画不出来 / 3D 退成传感器小杆」；坐标式 2D（TwinSchematic2D）没有区域框时初始视窗从 0 起。
import { test, expect, afterEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { mount, flushPromises } from '@vue/test-utils'
import { isCard, layout2D } from '@/twin/state.js'
import { createKit, buildPlant, modelMaker, DEF_SIZE } from '@/twin/models3d.js'
import TwinProcess2D from '@/components/twin/TwinProcess2D.vue'
import TwinSchematic2D from '@/components/twin/TwinSchematic2D.vue'

const meta = (k, label, unit) => ({ [k]: { label, unit } })
// 混合站：空压机 + 储气罐（气路，自动排布）+ 冷机 / 冷却塔 / 分集水器 / 末端 / 不认识的类型（工艺外，卡片）
const mixed = {
  devices: [
    { id: 'c1', type: 'compressor', tag: 'C-01', name: '空压机' },
    { id: 'v1', type: 'tank', tag: 'V-01', name: '储气罐' },
    { id: 'ch1', type: 'chiller', tag: 'CH-1', name: '1# 冷水机组', values_meta: meta('chw_supply_c', '冷冻出水', '°C') },
    { id: 'ct1', type: 'tower', tag: 'CT-1', name: '1# 冷却塔', values_meta: meta('freq_hz', '风机频率', 'Hz') },
    { id: 'wh', type: 'water_header', name: '分水器', values_meta: meta('t_c', '温度', '°C') },
    { id: 'z1', type: 'zone', name: '末端 AHU', values_meta: meta('t_c', '温度', '°C') },
    { id: 'x1', type: 'boiler', name: '没见过的设备' },
    { id: 'g1', type: 'sensor', template: 'generic.card', name: '通用卡片（没绑点）' },
  ],
  links: [['c1', 'v1']],
}
const V = (key, label, unit, value) => ({ key, label, unit, value, quality: 'GOOD', kind: 'measured' })
const live = { devices: {
  ch1: { state: 'RUN', label: '运行', values: [V('chw_supply_c', '冷冻出水', '°C', 7.1)] },
  ct1: { state: 'STOP', label: '停机', values: [V('freq_hz', '风机频率', 'Hz', 0)] },
  g1: { state: 'NO_POINT', label: '无测点', values: [] },
} }
const CARDS = ['ch1', 'ct1', 'wh', 'z1', 'x1', 'g1']

let w
afterEach(() => { w?.unmount(); w = null })

test('没有专门图元的类型都按卡片；有图元的不变', () => {
  for (const id of CARDS) expect(isCard(mixed.devices.find((d) => d.id === id)), id).toBe(true)
  expect(isCard({ type: 'compressor' })).toBe(false)
  expect(isCard({ type: 'tank' })).toBe(false)
  expect(isCard({ type: 'sensor', values_meta: meta('t', 't', 'x') })).toBe(false)   // 单读数传感器仍画成小圆
})

test.each(['h', 'v'])('混合站 2D（orient=%s）：冷机 / 冷却塔 / 分集水器 / 末端 / 未知类型都画成卡片，有名称', async (o) => {
  w = mount(TwinProcess2D, { props: { layout: mixed, live, orient: o } })
  await flushPromises()
  const g = layout2D(mixed, o)
  for (const id of CARDS) {
    const node = w.findAll('.tw-node').find((n) => n.attributes('aria-label')?.startsWith(mixed.devices.find((d) => d.id === id).name))
    expect(node, id).toBeTruthy()
    expect(node.find('.tw-card').exists(), id).toBe(true)
    expect(g.nodes.get(id).w, id).toBeGreaterThan(60)   // 按卡片占位，不是 80 × 60 的空位
  }
  const ch = w.findAll('.tw-node').find((n) => n.find('.tw-tag').exists() && n.attributes('aria-label')?.includes('CH-1'))
  const rows = ch.findAll('.tw-lbl title').map((t) => t.text())
  expect(rows).toEqual(['冷冻出水', '运行状态'])                 // 冷机同水泵：另起一行运行状态
  expect(w.findAll('.tw-node.st-nopoint rect.tw-tile.dashed').length).toBeGreaterThan(0)   // 没接数据的：虚线框，不逐个写
})

// happy-dom 没有 2D canvas：给贴图画布一个什么都不做的 context
function withCanvas(fn) {
  const fake = new Proxy({}, { get: (o, k) => (k in o ? o[k] : () => ({ addColorStop() {} })), set: (o, k, v) => ((o[k] = v), true) })
  const orig = HTMLCanvasElement.prototype.getContext
  HTMLCanvasElement.prototype.getContext = () => fake
  try { fn() } finally { HTMLCanvasElement.prototype.getContext = orig }
}

test('3D：演示工厂 B 的手写布局（旧格式）和合并前一样：调压阀 / 网关 / 模块 / 配电箱仍是传感器小杆，尺寸不变', () => withCanvas(() => {
  const site = JSON.parse(readFileSync(resolve(process.cwd(), '../tests/fixtures/twin_demo_site.json'), 'utf8'))   // vitest 在 web/ 下跑
  const kit = createKit()
  const plant = buildPlant(site, kit)
  for (const d of site.devices) {
    expect(modelMaker(kit, d), d.id).toBe(kit[d.type] || kit.sensor)                              // 合并前的取法
    expect(plant.devices.get(d.id).size, d.id).toEqual(d.size || DEF_SIZE[d.type] || [1, 1, 1])  // 合并前的尺寸
  }
  for (const id of ['r1', 'gw', 'ai8', 'pb']) expect(modelMaker(kit, site.devices.find((d) => d.id === id)), id).toBe(kit.sensor)
  // 没写 size 的旧类型：尺寸仍是合并前的 [1, 1, 1]（不是机柜尺寸）
  const bare = buildPlant({ devices: ['regulator', 'vent', 'panel', 'module', 'gateway', 'lora_gw', 'plug'].map((t) => ({ id: t, type: t })), links: [] }, kit)
  for (const [id, x] of bare.devices) expect(x.size, id).toEqual([1, 1, 1])
}))

test('3D：没有专门模型的类型按机柜画，不是传感器小杆；冷站末端 zone 不会被当成地面分区画', () => withCanvas(() => {
  {
    const kit = createKit()
    for (const t of ['chiller', 'tower', 'water_header', 'zone', 'boiler']) expect(modelMaker(kit, { type: t }), t).toBe(kit.controller)
    expect(modelMaker(kit, { type: 'sensor', template: 'generic.card' })).toBe(kit.controller)
    expect(modelMaker(kit, { type: 'pump' })).toBe(kit.pump)
    const cab = kit.controller().group.children.length, pole = kit.sensor().group.children.length
    expect(cab).not.toBe(pole)
    const plant = buildPlant(mixed, kit)
    for (const id of CARDS.filter((i) => i !== 'g1')) {   // g1 是 sensor 类型（旧格式里没有模板）；schema 2 的通用卡片走 library 的 controlCabinet
      const x = plant.devices.get(id)
      expect(x.model.group.children.length, id).toBe(cab)
      expect(x.size[2], id).toBeGreaterThan(1)                    // 机柜高度，不是 0.3 m 的小杆
    }
  }
}))

test('自动底图标签：没有位号时机组 / 泵 / 流量计写名称，不写设备编码；没配压力带的储气罐不重复写「实测」', async () => {
  const air = { devices: [{ id: 'c1', type: 'compressor', name: '1# 空压机', rated_kw: 37, template: 'compressor.screw' },
    { id: 'v1', type: 'tank', name: '储气罐', tag: 'V-01', template: 'tank.vertical', points: { p: {} } }], links: [['c1', 'v1']] }
  const lv = { devices: { v1: { state: 'MEASURED', label: '实测', values: [V('p', '压力', 'MPa(G)', 0.6)] } } }
  for (const o of ['h', 'v']) {
    w = mount(TwinProcess2D, { props: { layout: air, live: lv, orient: o } })
    await flushPromises()
    const c1 = w.findAll('.tw-node').find((n) => n.classes('tw-t-compressor'))
    expect(c1.text(), o).toContain('1# 空压机')
    expect(c1.find('.tw-tag').text(), o).not.toMatch(/^c1/)
    const tank = w.findAll('.tw-node').find((n) => n.classes('tw-t-tank'))
    expect(tank.findAll('.tw-st').length, o).toBe(0)
    w.unmount(); w = null
  }
  const lay = { devices: [{ id: 'p1', type: 'pump', name: '1# 冷冻水泵' }, { id: 'fm', type: 'sensor', template: 'flowmeter.emf', name: '冷冻水流量计' }],
    links: [], topology: { pipes: [] }, view2d: { size: [800, 400], nodes: { p1: [200, 100], fm: [200, 300] } } }
  w = mount(TwinSchematic2D, { props: { layout: lay, live: null } })
  await flushPromises()
  expect(w.text()).toContain('1# 冷冻水泵')
  expect(w.text()).toContain('冷冻水流量计')
})

test('坐标式 2D 没有区域框：初始视窗从 0 起（getBBox 量不到时也不只露出最右边 140）', async () => {
  const orig = SVGElement.prototype.getBBox
  SVGElement.prototype.getBBox = () => ({ x: 0, y: 0, width: 0, height: 0 })
  try {
    const layout = {
      devices: [{ id: 'ch1', type: 'chiller', name: '1# 冷水机组', tag: 'CH-1' }, { id: 'p1', type: 'pump', name: '1# 泵', tag: 'P-1' }],
      links: [], topology: { pipes: [] }, view2d: { size: [1400, 490], nodes: { ch1: [160, 110], p1: [160, 300] } },
    }
    w = mount(TwinSchematic2D, { props: { layout, live: null } })
    await flushPromises()
    const [x0, y0, vw, vh] = w.find('svg.tsc').attributes('viewBox').split(' ').map(Number)
    expect([x0, y0, vw, vh]).toEqual([0, 0, 1400, 490])
  } finally { SVGElement.prototype.getBBox = orig }
})
