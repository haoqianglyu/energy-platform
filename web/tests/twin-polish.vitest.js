// 组态孪生图 PR-5b（2D 精修）验收：① 告警标签不与任何图元重叠；② 图例只列本图用到的介质；③ 状态不出英文（UNKNOWN → 状态未知）；
// ④ 告警原因能看全（悬停提示 / 读屏标签里是全文，图上按占位截断）；⑤ 五种状态靠颜色 + 形状 + 文字区分。
// 另：Q5 简单坐标图手机上竖排；手机横滑时初始滚到告警设备（含空压站图元）。
import { test, expect, afterEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { mount, flushPromises } from '@vue/test-utils'
import TwinProcess2D from '@/components/twin/TwinProcess2D.vue'
import TwinSchematic2D from '@/components/twin/TwinSchematic2D.vue'
import TwinLegend from '@/components/twin/TwinLegend.vue'
import { layout2D, tw } from '@/twin/state.js'

const read = (p) => JSON.parse(readFileSync(resolve(process.cwd(), p), 'utf8'))
const v1 = (doc) => ({ ...doc, devices: doc.devices.map((d) => ({ ...d, has_points: !!Object.keys(d.points || {}).length })) })
const V = (key, label, unit, value, quality = 'GOOD') => ({ key, label, unit, value, quality, kind: 'measured' })
const LONG = '排气温度过高持续五分钟，已超过设定上限 105 ℃'
const SEV = ['critical', 'warning', 'info']
// 每台都挂告警（联控柜是严重 + 长标题），状态照后端：判不出来就是 UNKNOWN / 标签 UNKNOWN
const alarmed = (lay) => ({ devices: Object.fromEntries(lay.devices.map((d, i) => [d.id, {
  state: 'UNKNOWN', label: 'UNKNOWN', values: d.type === 'tank' || d.type === 'header' ? [V('p', '压力', 'MPa(G)', 0.65)] : [],
  alarm: { severity: d.type === 'controller' ? 'critical' : SEV[i % 3], title: LONG },
}])) })
const SITES = { 'st-demo-01': v1(read('../config/twin/st-demo-01.json')), 'demo-b': v1(read('../tests/fixtures/twin_demo_site.json')) }

let w
afterEach(() => { w?.unmount(); w = null })

// 元素相对所在设备中心的位置：把到 .tw-node 为止的各层 translate 加起来
function offset(el) {
  let x = 0, y = 0
  for (let e = el.parentElement; e && !e.classList.contains('tw-node'); e = e.parentElement) {
    const m = /translate\(([-\d.]+),\s*([-\d.]+)\)/.exec(e.getAttribute('transform') || '')
    if (m) { x += +m[1]; y += +m[2] }
  }
  return [x, y]
}
const hit = (a, b) => a.x - a.w / 2 < b.x + b.w / 2 && b.x - b.w / 2 < a.x + a.w / 2 && a.y - a.h / 2 < b.y + b.h / 2 && b.y - b.h / 2 < a.y + a.h / 2

test.each(Object.keys(SITES).flatMap((s) => ['h', 'v'].map((o) => [s, o])))('① %s orient=%s：每台的告警行都在自己的占位框里，占位框互不重叠 → 告警标签不压别的图元（含联控柜 CP-01）', async (name, o) => {
  const layout = SITES[name]
  w = mount(TwinProcess2D, { props: { layout, live: alarmed(layout), orient: o } })
  await flushPromises()
  const g = layout2D(layout, o)
  const boxes = [...g.nodes.entries()]
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) expect(hit(boxes[i][1], boxes[j][1]), `${boxes[i][0]} × ${boxes[j][0]}`).toBe(false)
  let n = 0
  for (const node of w.findAll('.tw-node')) {
    const id = node.attributes('data-id')
    const box = g.nodes.get(id)
    for (const t of node.findAll('text.tw-al')) {
      const [ox, oy] = offset(t.element), x = ox + +(t.attributes('x') || 0), y = oy + +(t.attributes('y') || 0)
      const txt = t.text().replace(t.find('title').text(), '')
      expect(x - 12, `${id} 左`).toBeGreaterThanOrEqual(-box.w / 2)
      expect(x + tw(txt, 11), `${id} 右`).toBeLessThanOrEqual(box.w / 2)
      expect(y - 11, `${id} 上`).toBeGreaterThanOrEqual(-box.h / 2)
      expect(y + 3, `${id} 下`).toBeLessThanOrEqual(box.h / 2)
      n++
    }
  }
  expect(n).toBeGreaterThan(3)
  // CP-01：告警行在柜体卡片下方（以前写在框上沿，和柜体、名称叠在一起）
  const cc = w.findAll('.tw-node').find((x) => x.classes('tw-t-controller'))
  if (cc) {
    const t = cc.find('text.tw-al'), tile = cc.find('rect.tw-tile')
    expect(offset(t.element)[1] - 11).toBeGreaterThan(+tile.attributes('y') + +tile.attributes('height'))
  }
})

test('④ 告警原因：图上按宽度截断（…），悬停提示（title）和读屏标签是全文；点开侧栏看全文（侧栏列 d.alarms，见 TwinSidebar）', async () => {
  const layout = SITES['st-demo-01']
  w = mount(TwinProcess2D, { props: { layout, live: alarmed(layout), orient: 'v' } })
  await flushPromises()
  const cc = w.findAll('.tw-node').find((x) => x.classes('tw-t-compressor'))
  const t = cc.find('text.tw-al')
  expect(t.find('title').text()).toBe(`严重 · ${LONG}`)
  expect(t.text().replace(t.find('title').text(), '')).toMatch(/…$/)
  expect(cc.attributes('aria-label')).toContain(LONG)
})

test('③ 状态不出英文：后端给的 UNKNOWN 显示「状态未知」（2D 图、坐标式图）', async () => {
  const layout = SITES['st-demo-01']
  const live = { devices: Object.fromEntries(layout.devices.map((d) => [d.id, { state: 'UNKNOWN', label: 'UNKNOWN', values: [] }])) }
  for (const o of ['h', 'v']) {
    w = mount(TwinProcess2D, { props: { layout, live, orient: o } })
    await flushPromises()
    expect(w.text()).not.toContain('UNKNOWN')
    expect(w.text()).toContain('状态未知')
    w.unmount(); w = null
  }
})

test('⑤ 五种状态：颜色（st-* 类）+ 形状（实心圆 / 空心环 / 三角 / 圆 + 斜杠 / 虚线环）+ 文字；离线、无测点虚线框，离线整体变淡', async () => {
  const S = [['LOAD', '运行加载', 'run'], ['STOP', '停机', 'stop'], ['FAULT', '故障', 'alarm'], ['OFFLINE', '离线', 'offline']]
  const layout = { devices: [...S.map(([s], i) => ({ id: `c${i}`, type: 'compressor', tag: `C-0${i}`, name: `${i}# 空压机`, has_points: true })), { id: 'f1', type: 'filter', tag: 'F-01', name: '过滤器' }],
    links: [...S.map((_, i) => [`c${i}`, 'f1'])] }
  const live = { devices: Object.fromEntries(S.map(([state, label], i) => [`c${i}`, { state, label, values: [V('p_kw', '功率', 'kW', 10)] }])) }
  w = mount(TwinProcess2D, { props: { layout, live, orient: 'h' } })
  await flushPromises()
  const node = (id) => w.find(`.tw-node[data-id=${id}]`)
  const SHAPE = { run: 'circle.f', stop: 'circle.r', alarm: 'path.f', offline: 'g.r path' }
  S.forEach(([, , st], i) => {
    const n = node(`c${i}`)
    expect(n.classes(), st).toContain(`st-${st}`)
    expect(n.find(`.tw-ic.st-${st} ${SHAPE[st]}`).exists(), st).toBe(true)
    expect(n.find('rect.tw-tile').classes('dashed'), st).toBe(st === 'offline')
  })
  expect(node('c0').text()).toContain('运行 · 加载')
  expect(node('c3').classes()).toContain('st-offline')   // CSS：.tw-node.st-offline{opacity:.75}
  const f = node('f1')   // 没有实时数据、本来就没有测点：无测点（虚线环 + 虚线框），不是「状态未知」
  expect(f.find('.tw-ic.st-nopoint circle.r.d').exists()).toBe(true)
  expect(f.find('rect.tw-tile').classes()).toContain('dashed')
  expect(f.text()).toContain('无测点')
  const css = readFileSync(resolve(process.cwd(), 'src/components/twin/nodes/nodes.css'), 'utf8')
  expect(css).toMatch(/\.tw-node\.st-offline\{opacity:\.75\}/)
  expect(css).toMatch(/prefers-reduced-motion:reduce\)\{\.tsc-flow,\.tw-halo\{animation:none\}/)   // 系统减少动态效果：管道流动和告警光晕都不动
})

test('② 图例只列本图用到的介质：空压站只有压缩空气；冷站只有冷冻 / 冷却水四种', async () => {
  const media = (wr) => wr.findAll('.twl-pipe:not(.twl-idle)').map((x) => x.element.parentElement.textContent.trim())
  w = mount(TwinLegend, { props: { compact: true, layout: SITES['st-demo-01'] } })
  expect(media(w)).toEqual(['压缩空气'])
  expect(w.text()).not.toContain('冷冻水')
  w.unmount()
  const { layout } = read('tests/fixtures/twin-chiller-01.json')
  w = mount(TwinLegend, { props: { compact: true, water: true, layout } })
  expect(media(w)).toEqual(['冷冻水供水', '冷冻水回水', '冷却水供水', '冷却水回水'])
  expect(w.text()).not.toContain('压缩空气')
  w.unmount()
  w = mount(TwinLegend, { props: { compact: true, layout: null } })   // 还没拿到布局：不列介质
  expect(media(w)).toEqual([])
})

// 简单的坐标式空压站（没有母管 / 环路）
const coord = {
  devices: [{ id: 'c1', type: 'compressor', tag: 'C-01', name: '空压机', has_points: true }, { id: 'v1', type: 'tank', tag: 'V-01', name: '罐' }, { id: 'ws', type: 'workshop', name: '车间' }],
  links: [['c1', 'v1'], ['v1', 'ws']],
  topology: { pipes: [{ id: 'p1', a: ['c1', 'out'], b: ['v1', 'in'], medium: 'air' }, { id: 'p2', a: ['v1', 'out'], b: ['ws', 'in'] }] },
  view2d: { size: [1400, 400], nodes: { c1: [100, 200], v1: [400, 200], ws: [1300, 200] }, pipes: { p1: [[160, 200], [372, 200]], p2: [[428, 200], [1240, 200]] } },
}
test('Q5：没有母管 / 环路的坐标式空压站，手机（竖排）忽略手工坐标按自动排布竖排；桌面照坐标；有母管的照旧坐标式（横滑）', async () => {
  for (const [lay, o, auto] of [[coord, 'v', true], [coord, 'h', false], [{ ...coord, view2d: { ...coord.view2d, bars: { ws: [[1200, 100], [1200, 300]] } } }, 'v', false]]) {
    w = mount(TwinProcess2D, { props: { layout: lay, live: null, orient: o } })
    await flushPromises()
    expect(w.find('svg.tw2d').exists(), `${o} ${auto}`).toBe(auto)
    expect(w.find('svg.tsc').exists(), `${o} ${auto}`).toBe(!auto)
    w.unmount(); w = null
  }
})

test('手机横滑时，初始位置滚到告警设备（空压站图元也算，以前只认卡片）', async () => {
  const RO = globalThis.ResizeObserver
  const props = ['scrollWidth', 'clientWidth'].map((k) => [k, Object.getOwnPropertyDescriptor(HTMLElement.prototype, k)])
  globalThis.ResizeObserver = class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width: 300 } }]) } disconnect() {} }
  Object.defineProperty(HTMLElement.prototype, 'scrollWidth', { configurable: true, get: () => 1400 })
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => 300 })
  try {
    const live = { devices: { ws: { state: 'NONE', values: [], alarm: { severity: 'warning', title: '车间压力低' } } } }
    w = mount(TwinSchematic2D, { props: { layout: coord, live }, attachTo: document.body })
    await flushPromises()
    expect(w.find('.tsc-wrap').element.scrollLeft).toBeGreaterThan(900)   // 车间在 x = 1300（右缘 1370）
  } finally {
    globalThis.ResizeObserver = RO
    for (const [k, d] of props) if (d) Object.defineProperty(HTMLElement.prototype, k, d); else delete HTMLElement.prototype[k]
  }
})

// ① 坐标式图（冷站、空压站）：每台都挂长告警，告警行（按文字宽度和对齐算出的框）不压到别的设备图元
test.each([['twin-chiller-01', () => read('tests/fixtures/twin-chiller-01.json').layout], ['schematic-air', () => read('tests/fixtures/twin-schematic-air.json').layout]])('① 坐标式 %s：告警行不压别的图元', async (_, get) => {
  const layout = get()
  w = mount(TwinSchematic2D, { props: { layout, live: alarmed(layout) } })
  await flushPromises()
  const pos = (n) => (/translate\(([-\d.]+),\s*([-\d.]+)\)/.exec(n.attributes('transform')) || [0, 0, 0]).slice(1).map(Number)
  const tiles = w.findAll('.tw-node').flatMap((n) => {
    const [nx, ny] = pos(n)
    return n.findAll('rect.tw-tile').map((r) => ({ id: n.attributes('data-id'), x: nx + +r.attributes('x') + +r.attributes('width') / 2, y: ny + +r.attributes('y') + +r.attributes('height') / 2, w: +r.attributes('width'), h: +r.attributes('height') }))
  })
  let n = 0
  for (const node of w.findAll('.tw-node')) {
    const [nx, ny] = pos(node), id = node.attributes('data-id')
    for (const t of node.findAll('text.tw-al')) {
      const [ox, oy] = offset(t.element), tx = t.text().replace(t.find('title').text(), ''), tw0 = tw(tx, 11) + 12
      const box = { x: nx + ox + +(t.attributes('x') || 0) - 12 + tw0 / 2, y: ny + oy + +(t.attributes('y') || 0) - 4, w: tw0, h: 12 }
      for (const b of tiles) if (b.id !== id) expect(hit(box, b), `${id} 的告警压到 ${b.id}`).toBe(false)
      n++
    }
  }
  expect(n).toBeGreaterThan(3)
})

test('坐标式卡片（和占位框一样大）选中 / 聚焦框画在卡片之上，不会被卡片盖住', async () => {
  const { layout } = read('tests/fixtures/twin-chiller-01.json')
  w = mount(TwinSchematic2D, { props: { layout, live: null, selected: layout.devices.find((d) => d.type === 'chiller').id } })
  await flushPromises()
  const node = w.find('.tw-node.tw-sel')
  const kids = [...node.element.children], ring = node.find('rect.tw-ring').element
  expect(kids.indexOf(ring)).toBe(kids.length - 1)
  expect(+ring.getAttribute('width')).toBeGreaterThan(+node.find('rect.tw-tile').attributes('width'))
  const css = readFileSync(resolve(process.cwd(), 'src/components/twin/nodes/nodes.css'), 'utf8')
  expect(css).toMatch(/focus-visible>\.tw-ring[^{]*\{[^}]*stroke:var\(--tw-sel\)/)
})
