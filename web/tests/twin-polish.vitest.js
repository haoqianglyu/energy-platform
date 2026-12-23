// 组态孪生图 PR-5b（2D 精修）验收：① 告警标签不与任何图元重叠；② 图例只列本图用到的介质；③ 状态不出英文（UNKNOWN → 状态未知）；
// ④ 告警原因能看全（悬停提示 / 读屏标签里是全文，图上按占位截断）；⑤ 五种状态靠颜色 + 形状 + 文字区分。
// 另：Q5 简单坐标图手机上竖排；手机横滑时初始滚到告警设备（含空压站图元）。
import { test, expect, afterEach, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { mount, flushPromises } from '@vue/test-utils'
import TwinProcess2D from '@/components/twin/TwinProcess2D.vue'
import TwinSchematic2D from '@/components/twin/TwinSchematic2D.vue'
import TwinLegend from '@/components/twin/TwinLegend.vue'
import { layout2D, freeze2D, tw, view } from '@/twin/state.js'
import { layoutFit } from '@/twin/fit.js'
import { wrapName } from '@/components/twin/nodes/common.js'
import { ref } from 'vue'

// 看板「工艺流程 · 实时」卡片（ProcessCard）的数据源换成测试给的 layout / live（不连后端）；侧栏的曲线接口给空
const TW = vi.hoisted(() => ({ layout: null, live: null }))
vi.mock('@/twin/useTwin.js', () => ({ webglAvailable: () => false, useTwin: () => ({ layout: TW.layout, live: TW.live, held: TW.live, outage: ref(null), error: ref(null), stale: ref(false), age: ref(0), retry: () => {} }) }))
vi.mock('@/api/client.js', async (orig) => ({ ...(await orig()), getSeries: async () => ({ series: [] }), getHistory: async () => ({ points: [] }) }))
import ProcessCard from '@/components/twin/ProcessCard.vue'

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
// 手机折行（计划 §9.3）：st-demo-01 再并联几台空压机（照 C-03 抄，接进湿罐）
const moreC = (doc, n) => {
  const c3 = doc.devices.find((d) => d.id === 'c3'), add = []
  for (let i = 4; i <= n; i++) add.push({ ...c3, id: `c${i}`, device: `c${i}`, tag: `C-0${i}`, meter_tag: `EM-0${i}`, points: { p_kw: `meter-c${i}:p_total` } })
  return { ...doc, devices: [...doc.devices.slice(0, 3), ...add, ...doc.devices.slice(3)], links: [...add.map((d) => [d.id, 'v1']), ...doc.links] }
}
const DEMO1 = read('../config/twin/st-demo-01.json')
const SITES = { 'st-demo-01': v1(DEMO1), 'demo-b': v1(read('../tests/fixtures/twin_demo_site.json')), 'st-demo-01+c4': v1(moreC(DEMO1, 4)), '6 台空压机': v1(moreC(DEMO1, 6)), '7 台空压机': v1(moreC(DEMO1, 7)) }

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
// 占位框：横图的管道轴线不一定在框的正中（up / dn）
const span = (n) => (n.up == null ? n : { ...n, y: n.y + (n.dn - n.up) / 2 })
const hit = (a, b) => a.x - a.w / 2 < b.x + b.w / 2 && b.x - b.w / 2 < a.x + a.w / 2 && a.y - a.h / 2 < b.y + b.h / 2 && b.y - b.h / 2 < a.y + a.h / 2

test.each(Object.keys(SITES).flatMap((s) => ['h', 'v'].map((o) => [s, o])))('① %s orient=%s：每台的告警行都在自己的占位框里，占位框互不重叠 → 告警标签不压别的图元（含联控柜 CP-01）', async (name, o) => {
  const layout = SITES[name]
  w = mount(TwinProcess2D, { props: { layout, live: alarmed(layout), orient: o } })
  await flushPromises()
  const g = o === 'h' ? layoutFit(layout, 1000) : layout2D(layout, o)   // 没给容器宽时按 1000 排
  const boxes = [...g.nodes.entries()]
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) expect(hit(span(boxes[i][1]), span(boxes[j][1])), `${boxes[i][0]} × ${boxes[j][0]}`).toBe(false)
  let n = 0
  for (const node of w.findAll('.tw-node')) {
    const id = node.attributes('data-id')
    const n0 = g.nodes.get(id), box = { ...n0, w: n0.lw || n0.w }   // lw：罐、过滤器、总管的字可以比图元宽一点（twin-fit 里查不压别的）
    for (const t of node.findAll('text.tw-al')) {
      const [ox, oy] = offset(t.element), x = ox + +(t.attributes('x') || 0), y = oy + +(t.attributes('y') || 0)
      // 横卡右上角的「告警」右对齐，原因在右下的 .tw-note（按卡内宽截断）；其余的告警行左对齐、行首有图标
      if (t.attributes('text-anchor') === 'end') { expect(x - tw(t.text()), `${id} 左`).toBeGreaterThanOrEqual(-box.w / 2); expect(x + 13, `${id} 右`).toBeLessThanOrEqual(box.w / 2); n++; continue }
      const txt = t.text().replace(t.find('title').exists() ? t.find('title').text() : '', '')
      expect(x - 12, `${id} 左`).toBeGreaterThanOrEqual(-box.w / 2)
      expect(x + tw(txt), `${id} 右`).toBeLessThanOrEqual(box.w / 2)
      expect(y - 11, `${id} 上`).toBeGreaterThanOrEqual(-(box.up ?? box.h / 2))
      expect(y + 3, `${id} 下`).toBeLessThanOrEqual(box.dn ?? box.h / 2)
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

test('⑤ 四种状态：颜色（st-* 类）+ 形状（实心圆 / 空心方 / 三角 / 圆 + 斜杠）+ 文字；没接数据的只写名字、虚线框', async () => {
  const S = [['LOAD', '运行加载', 'run'], ['STOP', '停机', 'stop'], ['FAULT', '故障', 'alarm'], ['OFFLINE', '离线', 'offline']]
  const layout = { devices: [...S.map(([s], i) => ({ id: `c${i}`, type: 'compressor', tag: `C-0${i}`, name: `${i}# 空压机`, has_points: true })), { id: 'f1', type: 'filter', tag: 'F-01', name: '过滤器' }],
    links: [...S.map((_, i) => [`c${i}`, 'f1'])] }
  const live = { devices: Object.fromEntries(S.map(([state, label], i) => [`c${i}`, { state, label, values: [V('p_kw', '功率', 'kW', 10)] }])) }
  w = mount(TwinProcess2D, { props: { layout, live, orient: 'h' } })
  await flushPromises()
  const node = (id) => w.find(`.tw-node[data-id=${id}]`)
  const SHAPE = { run: 'circle.f', stop: 'rect.r', alarm: 'path.f', offline: 'g.r path' }
  S.forEach(([, , st], i) => {
    const n = node(`c${i}`)
    expect(n.classes(), st).toContain(`st-${st}`)
    expect(n.find(`.tw-ic.st-${st} ${SHAPE[st]}`).exists(), st).toBe(true)
    expect(n.find('rect.tw-tile').classes('dashed'), st).toBe(false); expect(n.find('.tw-hatch').exists(), st).toBe(st === 'offline')   // 断数铺斜纹，虚线框只给没接数据的
  })
  expect(node('c0').text()).toContain('加载')
  expect(node('c3').classes()).toContain('st-offline')
  const f = node('f1')   // 没有实时数据、本来就没有测点：虚线框 + 名字，不逐个写「无测点」，也不是「状态未知」
  expect(f.find('.tw-ic').exists()).toBe(false)
  expect(f.find('rect.tw-tile').classes()).toContain('dashed')
  expect(f.text()).toBe('过滤器')
  const css = readFileSync(resolve(process.cwd(), 'src/components/twin/nodes/nodes.css'), 'utf8')
  expect(css).toMatch(/\.tw2d-held \.tsc-flow\{display:none\}/)   // 整站断数：停掉流动，整图变淡
  expect(css).toMatch(/prefers-reduced-motion:reduce\)\{\.tsc-flow,\.tw-halo,\.tw-imp\{animation:none!important\}/)   // 系统减少动态效果：管道流动、告警光晕、泵叶轮都不动
})

test('② 图例只列本图用到的介质：空压站写有气 / 没气；冷站只有冷冻 / 冷却水四种', async () => {
  const media = (wr) => wr.findAll('.twl-pipe:not(.twl-idle)').map((x) => x.element.parentElement.textContent.trim())
  w = mount(TwinLegend, { props: { compact: true, layout: SITES['st-demo-01'] } })
  expect(media(w)).toEqual([]); expect(w.text()).toContain('有气，箭头是流向')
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

// ① 坐标式图（冷站、空压站）：每台都挂长告警，告警行（按文字宽度和对齐算出的框）不压到别的设备实际画出来的图元
// （圆角卡片 rect.tw-tile、流量计 / 泵这类圆形 circle.tw-tile、泵出口 path.tw-tile 取外接框）
const pos = (n) => (/translate\(([-\d.]+),\s*([-\d.]+)\)/.exec(n.attributes('transform')) || [0, 0, 0]).slice(1).map(Number)
function alarmHits(wr) {
  const tiles = wr.findAll('.tw-node').flatMap((n) => {
    const [nx, ny] = pos(n), id = n.attributes('data-id')
    const rects = n.findAll('rect.tw-tile').map((r) => ({ id, x: nx + +r.attributes('x') + +r.attributes('width') / 2, y: ny + +r.attributes('y') + +r.attributes('height') / 2, w: +r.attributes('width'), h: +r.attributes('height') }))
    const circles = n.findAll('circle.tw-tile').map((c) => { const [ox, oy] = offset(c.element), r = +c.attributes('r'); return { id, x: nx + ox + +(c.attributes('cx') || 0), y: ny + oy + +(c.attributes('cy') || 0), w: 2 * r, h: 2 * r } })
    return [...rects, ...circles]
  })
  const out = []
  let n = 0
  for (const node of wr.findAll('.tw-node')) {
    const [nx, ny] = pos(node), id = node.attributes('data-id')
    for (const t of node.findAll('text.tw-al')) {
      if (t.attributes('text-anchor') === 'end' && t.element.closest('.tw-node').querySelector('.tw-note, .tw-accent') && !t.find('title').exists()) { n++; continue }   // 横卡里的「告警」在卡内
      const [ox, oy] = offset(t.element), tx = t.text().replace(t.find('title').exists() ? t.find('title').text() : '', ''), tw0 = tw(tx) + 12
      const box = { x: nx + ox + +(t.attributes('x') || 0) - 12 + tw0 / 2, y: ny + oy + +(t.attributes('y') || 0) - 4, w: tw0, h: 12 }
      for (const b of tiles) if (b.id !== id && hit(box, b)) out.push(`${id}→${b.id}`)
      n++
    }
  }
  return { out, n, circles: tiles.filter((t) => t.w === t.h).length }
}
test.each([['twin-chiller-01', 'tests/fixtures/twin-chiller-01.json'], ['schematic-air', 'tests/fixtures/twin-schematic-air.json']])('① 坐标式 %s：告警行不压别的图元（含圆形流量计）', async (_, f) => {
  const { layout } = read(f)
  w = mount(TwinSchematic2D, { props: { layout, live: alarmed(layout) } })
  await flushPromises()
  const r = alarmHits(w)
  expect(r.out).toEqual([])
  expect(r.n).toBeGreaterThan(3)
})
test('① 负例：把冷冻泵挪到流量计 FM 右上，泵的告警行横穿流量计圆圈，检测必须报出来', async () => {
  const { layout } = read('tests/fixtures/twin-chiller-01.json')
  const [fx, fy] = layout.view2d.nodes.fmchw
  const lay = { ...layout, view2d: { ...layout.view2d, nodes: { ...layout.view2d.nodes, chwp1: [fx + 110, fy - 22, -90] } } }
  w = mount(TwinSchematic2D, { props: { layout: lay, live: { devices: { ...alarmed(lay).devices, chwp1: { ...alarmed(lay).devices.chwp1, alarm: { severity: 'critical', title: LONG } } } } } })
  await flushPromises()
  const r = alarmHits(w)
  expect(r.circles).toBeGreaterThan(1)
  expect(r.out).toContain('chwp1→fmchw')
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

// ④ 手机端到端：看板卡片（ProcessCard）在手机宽度下，点一台带长告警的设备 → 侧栏（底部抽屉）打开，告警全文可见。
// 自动排布图（st-demo-01 联控柜）和坐标式图（冷站 1# 冷冻泵）两个入口都测
test.each([['自动排布 st-demo-01', () => SITES['st-demo-01'], 'cp1'], ['坐标式 twin-chiller-01', () => read('tests/fixtures/twin-chiller-01.json').layout, 'chwp1']])('④ 手机点选 %s：侧栏打开，长告警标题完整可见', async (_, get, pick) => {
  const layout = get()
  const id = layout.devices.find((d) => d.id === pick || d.type === (pick === 'cp1' ? 'controller' : 'pump')).id
  const RO = globalThis.ResizeObserver, MM = window.matchMedia
  globalThis.ResizeObserver = class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width: 360 } }]) } disconnect() {} }
  window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} })
  try {
    const live = { devices: { [id]: { state: 'RUN', label: '运行', running: true, values: [], alarm: { severity: 'critical', title: LONG }, alarms: [{ id: 'a1', severity: 'critical', title: LONG, since: '2026-12-10T08:00:00+08:00' }] } } }
    TW.layout = ref(layout); TW.live = ref(live)
    w = mount(ProcessCard, { attachTo: document.body, global: { stubs: { Twin3D: true } } })
    await flushPromises()
    const list = pick === 'cp1', node = w.find(`${list ? '.twg-c' : '.tw-node'}[data-id="${id}"]`)   // 空压站在手机上是清单，冷站照旧是图
    expect(node.exists()).toBe(true)
    if (list) expect(node.find('.sev-critical').exists()).toBe(true); else expect(node.find('text.tw-al').text()).toContain('…')            // 图上是截断的
    await node.trigger('click')
    await flushPromises()
    const side = w.find('.tws')
    expect(side.exists()).toBe(true)                                   // 侧栏（手机是底部抽屉）打开
    expect(side.text()).toContain(LONG)                                // 完整标题
  } finally {
    globalThis.ResizeObserver = RO; window.matchMedia = MM
  }
})

// ---- 第 1 轮评审后补的 ----
const CH = () => read('tests/fixtures/twin-chiller-01.json')
test('Opus 建议 1：坐标式冷机卡片不另起「运行状态」行，4 项读数放满，功率按原来的位数（30.5，不是 30.500）', async () => {
  const { layout } = CH()
  const live = { devices: { ch1: { state: 'RUN', label: '运行', running: true, values: [V('p_kw', '功率', 'kW', 30.5), V('rla_pct', '电流负载率', '%', 21), V('chw_supply_c', '冷冻出水', '℃', 7.2), V('chw_return_c', '冷冻进水', '℃', 12.1)] } } }
  w = mount(TwinSchematic2D, { props: { layout, live } })
  await flushPromises()
  const t = w.find('.tw-node[data-id="ch1"]').text()
  expect(t).toContain('冷冻进水')
  expect(t).toContain('30.5')
  expect(t).not.toContain('30.500')
  expect(t).not.toContain('运行状态')
})
test('Opus 建议 2 / ③：UNKNOWN 有自己的形状（灰底「?」），不用无测点的虚线框 / 虚线环；坐标式图也不出英文', async () => {
  expect(view({ state: 'UNKNOWN', label: 'UNKNOWN' }).st).toBe('unknown')
  expect(view({ state: 'UNKNOWN', label: 'UNKNOWN' }).label).toBe('状态未知')
  const layout = SITES['st-demo-01']
  const live = { devices: Object.fromEntries(layout.devices.filter((d) => d.type === 'compressor').map((d) => [d.id, { state: 'UNKNOWN', label: 'UNKNOWN', values: [V('p_kw', '功率', 'kW', 30.5)] }])) }
  w = mount(TwinProcess2D, { props: { layout, live, orient: 'h' } })
  await flushPromises()
  const c = w.find('.tw-node.tw-t-compressor')
  expect(c.classes()).toContain('st-unknown')
  expect(c.find('rect.tw-tile').classes()).not.toContain('dashed')
  expect(c.find('.tw-ic.st-unknown path.q').exists()).toBe(true)
  expect(c.find('.tw-ic .r.d').exists()).toBe(false)
  w.unmount()
  const ch = CH().layout
  w = mount(TwinSchematic2D, { props: { layout: ch, live: { devices: Object.fromEntries(ch.devices.map((d) => [d.id, { state: 'UNKNOWN', label: 'UNKNOWN', values: [] }])) } } })
  await flushPromises()
  expect(w.text()).not.toMatch(/UNKNOWN/)
  expect(w.text()).toContain('状态未知')
  for (const n of w.findAll('.tw-node')) expect(n.attributes('aria-label')).not.toMatch(/UNKNOWN|：$/)
})
test('强哥 A1：st-demo-01 电脑上高度按内容（联控柜塞进主线下方空处，不另起一行）', () => {
  const g = layout2D(SITES['st-demo-01'], 'h')
  expect(g.h).toBeLessThanOrEqual(560)
  const cc = g.nodes.get('cc'), c1 = [...g.nodes.values()].find((n) => n.depth === 0)
  expect(cc.y + cc.h / 2).toBeLessThanOrEqual(g.h)
  expect(cc.x).toBeGreaterThan(c1.x + c1.w / 2)
  // 第 2 轮 5：塞进去的联控柜不压任何连线（取连线路径上的点，逐段插值）
  for (const l of g.links) {
    const pts = (l.d.match(/-?[\d.]+/g) || []).map(Number).reduce((a, v, i, arr) => (i % 2 ? a : [...a, [v, arr[i + 1]]]), [])
    for (let i = 1; i < pts.length; i++) for (let t = 0; t <= 1; t += 0.05) {
      const px = pts[i - 1][0] + (pts[i][0] - pts[i - 1][0]) * t, py = pts[i - 1][1] + (pts[i][1] - pts[i - 1][1]) * t
      expect(Math.abs(px - cc.x) < cc.w / 2 && Math.abs(py - cc.y) < cc.h / 2, `${l.a}>${l.b}`).toBe(false)
    }
  }
})
test('强哥 A2：冷站环路卡用已有测点拼出供 / 回水温度、温差、流量、运行泵数；拼不出就不显示（不再是空卡）', async () => {
  const { layout } = CH()
  const val = (k, v) => ({ values: [V(k, k, '', v)] })
  const live = { devices: { sh: val('t', 7), rh: val('t', 12), fmchw: val('flow', 120), chwp1: { state: 'RUN', running: true, values: [] }, chwp2: { state: 'STOP', running: false, values: [] } } }
  w = mount(TwinSchematic2D, { props: { layout, live } })
  await flushPromises()
  const cards = w.findAll('.tsc-info .tsc-ic').filter((c) => c.text().includes('环路'))
  expect(cards).toHaveLength(1)                       // 冷却水没测点 → 不显示
  const t = cards[0].text()
  for (const s of ['冷冻水环路', '供水温度', '7.0', '回水温度', '12.0', '温差', '5.0', '流量', '120', '运行泵', '1 / 2']) expect(t).toContain(s)
  w.unmount()
  w = mount(TwinSchematic2D, { props: { layout, live: null } })
  await flushPromises()
  expect(w.findAll('.tsc-info .tsc-ic').filter((c) => c.text().includes('环路'))).toHaveLength(0)
})
test('强哥 A3：泵是蜗壳 + 切向出口 + 六片叶轮，叶片按状态着色；运行时叶轮转、reduced-motion 不转', async () => {
  const { layout } = CH()
  w = mount(TwinSchematic2D, { props: { layout, live: { devices: { chwp1: { state: 'RUN', label: '运行', running: true, values: [] } } } } })
  await flushPromises()
  const p = w.find('.tw-node[data-id="chwp1"]')
  expect(p.classes()).toContain('st-run')
  expect(p.find('path.tw-tile').exists()).toBe(true)                  // 出口
  const blades = p.find('.tw-imp path.tw-blade')
  expect(blades.classes()).toContain('st-run')
  expect(blades.attributes('d').match(/M/g)).toHaveLength(6)
  const css = readFileSync(resolve(process.cwd(), 'src/components/twin/nodes/nodes.css'), 'utf8')
  expect(css).toMatch(/st-run \.tw-imp\{animation:tw-spin/)
})
test('长名字：横卡单行省略、悬停看全文；罐 / 过滤器也是单行省略；固化成坐标的图里过滤器照旧折两行', async () => {
  const base = SITES['st-demo-01']
  const mid = '3# 螺杆空压机（备用）', huge = '3# 螺杆空压机（备用，2019 年大修后改为变频，夜班和节假日专用）'
  const draw = async (id, name, fz) => {
    const layout = { ...base, devices: base.devices.map((d) => (d.id === id ? { ...d, name } : d)) }
    w?.unmount(); w = mount(TwinProcess2D, { props: { layout: fz ? { ...layout, view2d: { nodes: freeze2D(layout) } } : layout, live: alarmed(layout), orient: 'h' } })
    await flushPromises()
    const n = w.find(`.tw-node[data-id="${id}"]`)
    return { n, box: layout2D(layout, 'h').nodes.get(id), names: n.findAll('text.tw-tag').map((t) => t.text().replace(t.find('title').exists() ? t.find('title').text() : '', '')) }
  }
  for (const nm of [mid, huge]) {
    const { n, names } = await draw('c3', nm)
    expect(names).toHaveLength(1); expect(names[0]).toMatch(/^3# .*…$/)
    expect(n.find('text.tw-tag title').text()).toBe(nm)
  }
  expect((await draw('f1', huge)).names).toHaveLength(1)
  const { n, box, names } = await draw('f1', huge, true)
  expect(names).toHaveLength(2); expect(names[1]).toMatch(/…$/); expect(names[1][0]).not.toMatch(/[，。、）]/)
  const t = n.find('text.tw-al')
  expect(offset(t.element)[1] + 3).toBeLessThanOrEqual(box.h / 2)   // 折行后告警行仍在本设备占位里（占位加高了）
  expect(wrapName('冷冻水泵（一号，备用）', tw('冷冻水泵（一号') + 1)[1][0]).not.toMatch(/[，。、）]/)   // 折行不把标点留在行首
  expect(wrapName('精密过滤器（除油，0.01 μm）', tw('精密过滤器（除油，0.') + 1)[1]).toBe('0.01 μm）')   // 在「，」后断，不把数字拆开
  expect(wrapName('3# 螺杆空压机（备用，夜班和节假日专用）', tw('3# 螺杆空压机（备用，夜班和') + 1)).toEqual(['3# 螺杆空压机（备用，', '夜班和节假日专用）'])   // 第 3 轮 6：优先在「，、 空格」处断
})

// ---- 第 2 轮评审后补的 ----
test('Codex 第 2 轮：环路卡只数状态已知的泵——两台都离线 / 没绑定数据不出卡；一台运行一台未知写明「1 台状态不明」；故障算已知、未运行，另注「n 台故障」', async () => {
  const { layout } = CH()
  const card = async (live) => {
    w = mount(TwinSchematic2D, { props: { layout, live } })
    await flushPromises()
    const c = w.findAll('.tsc-info .tsc-ic').find((x) => x.text().includes('冷冻水环路'))
    const t = c?.text() ?? null
    w.unmount(); w = null
    return t
  }
  expect(await card({ devices: { chwp1: { state: 'OFFLINE', running: false, values: [] }, chwp2: { state: 'OFFLINE', running: false, values: [] } } })).toBe(null)
  expect(await card({ devices: { other: { state: 'RUN', running: true, values: [] } } })).toBe(null)   // 泵没绑定数据
  const t = await card({ devices: { chwp1: { state: 'RUN', running: true, values: [] }, chwp2: { state: 'UNKNOWN', running: false, values: [] } } })
  expect(t).toContain('1 / 1')
  expect(t).toContain('1 台状态不明')
  const f = await card({ devices: { chwp1: { state: 'RUN', running: true, values: [] }, chwp2: { state: 'FAULT', running: false, values: [] } } })   // Opus 第 3 轮必须修
  expect(f).toContain('1 / 2')
  expect(f).toContain('1 台故障')
  expect(f).not.toContain('状态不明')
})
test('Opus 第 2 轮 2 / 6：键盘焦点 2px 实线（和选中虚线分开）；叶轮绕自身中心转', () => {
  const css = readFileSync(resolve(process.cwd(), 'src/components/twin/nodes/nodes.css'), 'utf8')
  // 第 3 轮细节 1：实线只给最外一圈——有 .tw-ring 的（坐标式卡片）给 ring，没有的才给 .tw-hit，不出两圈
  expect(css).toMatch(/\.tw-node:focus-visible>\.tw-ring,\.tw2d \.tw-node:not\(:has\(>\.tw-ring\)\):focus-visible>\.tw-hit\{stroke-opacity:1;stroke-width:2;stroke-dasharray:none\}/)
  expect(css).toMatch(/\.tw-imp\{transform-box:fill-box;transform-origin:center\}/)
})
test('Opus 第 2 轮 1：泵出口管嘴沿出口轴线居中（和接上来的管道同一条线）', async () => {
  const { layout } = CH()
  w = mount(TwinSchematic2D, { props: { layout, live: null } })
  await flushPromises()
  const nums = w.find('.tw-node[data-id="chwp1"] path.tw-tile').attributes('d').match(/-?[\d.]+/g).map(Number)
  const ys = nums.filter((_, i) => i % 2 === 1)                     // M0,-6.5 H28 V6.5 H0：上下沿关于轴线 y = 0 对称
  expect(Math.min(...ys) + Math.max(...ys)).toBeCloseTo(0, 5)
})
test('第 2 轮追加 1：运行（加载）空压机的出口支管是流动色（后端没给 delivering 时按状态推）；卸载 / 停机不供气', async () => {
  const layout = SITES['st-demo-01']
  const live = { devices: { c1: { state: 'LOAD', running: true, values: [] }, c2: { state: 'RUN', running: true, values: [] }, c3: { state: 'UNLOAD', running: true, values: [] } } }
  w = mount(TwinProcess2D, { props: { layout, live, orient: 'h' } })
  await flushPromises()
  const pipe = (id) => w.findAll('path.tsc-pipe').find((p) => p.attributes('d') === layoutFit(layout, 1000).links.find((l) => l.a === id).d)
  for (const id of ['c1', 'c2']) expect(pipe(id).classes(), id).not.toContain('tsc-off')
  expect(pipe('c3').classes()).toContain('tsc-off')
  expect(w.findAll('path.tsc-flow').length).toBeGreaterThan(2)
})
test('第 2 轮追加 2：没有读数的末端区域（AHU）不留大空框，缩成贴着管道接入侧的名字标签；有读数照常', async () => {
  const { layout } = CH()
  w = mount(TwinSchematic2D, { props: { layout, live: null } })
  await flushPromises()
  const [x, , ] = layout.view2d.nodes.zone
  const z = w.find('.tw-node[data-id="zone"]'), r = z.find('rect.tw-tile')
  expect(+r.attributes("width")).toBeLessThanOrEqual(100)
  const left = +/translate\(([-\d.]+)/.exec(z.attributes('transform'))[1] + +r.attributes('x')
  expect(left).toBeCloseTo(x - 150 / 2, 0)                       // 左边（管道接入侧）不动
  w.unmount()
  w = mount(TwinSchematic2D, { props: { layout, live: { devices: { zone: { state: 'NONE', values: [V('t', '回风温度', '℃', 24.5)] } } } } })
  await flushPromises()
  expect(+w.find('.tw-node[data-id="zone"] rect.tw-tile').attributes('width')).toBe(150)
  expect(w.find('.tw-node[data-id="zone"]').text()).toContain('24.5')
})

// ---- 第 3 轮评审后补的 ----
test('Opus 第 3 轮 4：没有读数的 AHU 画成窄竖向接入条（包住两个接入口），上面空着时名称写在条的上面，不把图撑宽；上面有东西才写在条外侧、两个接入口中间', async () => {
  const { layout } = CH()
  w = mount(TwinSchematic2D, { props: { layout, live: null } })
  await flushPromises()
  const ys = layout.topology.pipes.flatMap((p) => [p.a[0] === 'zone' && layout.view2d.pipes[p.id][0], p.b[0] === 'zone' && layout.view2d.pipes[p.id].at(-1)]).filter(Boolean).map((e) => e[1])
  const z = w.find('.tw-node[data-id="zone"]'), [, ty] = /translate\(([-\d.]+),\s*([-\d.]+)\)/.exec(z.attributes('transform')).slice(1).map(Number)
  const r = z.find('rect.tw-tile')
  expect(+r.attributes('width')).toBe(14)
  expect(ty + +r.attributes('y')).toBeLessThanOrEqual(Math.min(...ys))                       // 条包住两个接入口
  expect(ty + +r.attributes('y') + +r.attributes('height')).toBeGreaterThanOrEqual(Math.max(...ys))
  const names = z.findAll('text.tw-tag'), top = ty + +r.attributes('y')
  for (const n of names) { expect(ty + +n.attributes('y')).toBeLessThan(top); expect(n.attributes('text-anchor')).toBe('middle') }
  expect(z.text()).toContain('空调末端'); w.unmount()
  layout.view2d.notes = [...(layout.view2d.notes || []), { at: [layout.view2d.nodes.zone[0] - 60, top - 14], text: '上面写着别的' }]
  w = mount(TwinSchematic2D, { props: { layout, live: null } }); await flushPromises()
  const name = w.find('.tw-node[data-id="zone"] text.tw-tag')
  expect(ty + +name.attributes('y')).toBeGreaterThan(Math.min(...ys)); expect(ty + +name.attributes('y')).toBeLessThan(Math.max(...ys)); expect(name.attributes('text-anchor')).toBe('start')
})
test('冷站图：最左边的泵把图撑宽、右边空着时，泵的字全写右边；右边有东西就照旧写左边', async () => {
  const { layout } = CH(), side = () => w.findAll('.tw-node').filter((n) => /wp\d$/.test(n.attributes('data-id'))).map((n) => n.find('text.tw-tag').attributes('text-anchor'))
  w = mount(TwinSchematic2D, { props: { layout, live: null } }); await flushPromises(); expect(side()).toEqual(['start', 'start', 'start', 'start']); w.unmount()
  layout.view2d.notes = [...(layout.view2d.notes || []), { at: [840, 250], text: '占着' }]
  w = mount(TwinSchematic2D, { props: { layout, live: null } }); await flushPromises(); expect(side()).toEqual(['end', 'end', 'end', 'end'])
})
test('冷站图比图框宽一点：整张缩进去、字反过来放大（屏幕上不小于 12），不横滑；最多缩到 0.9，再窄才横滑', async () => {
  const obs = [], box = vi.spyOn(SVGGraphicsElement.prototype, 'getBBox').mockImplementation(() => ({ x: 440, y: 0, width: 800, height: 600 })); vi.stubGlobal('ResizeObserver', class { constructor(cb) { obs.push(cb) } observe() {} disconnect() {} })
  try {
    const { layout } = CH(); w = mount(TwinSchematic2D, { props: { layout, live: null } }); await flushPromises()
    const at = async (width) => { obs.forEach((f) => f([{ contentRect: { width } }])); await flushPromises(); const s = w.find('svg.tsc'), st = s.attributes('style'), vb = +s.attributes('viewBox').split(' ')[2]; return { fs: +(st.match(/--fs: ([\d.]+)/)?.[1] || 1), min: parseFloat(st.match(/min-width: ([\d.]+)/)[1]), vb, scroll: w.find('.tsc-wrap').classes().includes('tsc-scroll') } }
    const a = await at(900); expect(a).toMatchObject({ fs: 1, vb: 808, scroll: false })
    for (const width of [780, 740]) { const b = await at(width); expect(b.scroll).toBe(false); expect(b.min).toBeLessThanOrEqual(width + 0.5); expect(12 * b.fs * width / b.vb).toBeGreaterThanOrEqual(11.97) }
    const c = await at(390); expect(c.scroll).toBe(true); expect(12 * c.fs * c.min / c.vb).toBeCloseTo(12, 1); expect(c.min / c.vb).toBeCloseTo(0.9, 2)
  } finally { box.mockRestore(); vi.unstubAllGlobals() }
})
test('Opus 第 3 轮 2 / 3 + Codex 建议：展示模式（fit）不横滑、不出提示和遮罩；图占满剩余高度等比缩放；矮屏（横屏手机）收起信息卡；Display 图区从 KPI 下沿开始', async () => {
  const { layout } = CH()
  const RO = globalThis.ResizeObserver
  globalThis.ResizeObserver = class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width: 300 } }]) } disconnect() {} }
  try {
    w = mount(TwinProcess2D, { props: { layout, live: null, fit: true, orient: 'h' } })
    await flushPromises()
    expect(w.find('.tsc-wrap').classes()).not.toContain('tsc-scroll')
    expect(w.find('.tsc-hint').exists()).toBe(false)
    w.unmount()
    w = mount(TwinProcess2D, { props: { layout, live: null, orient: 'h' } })                      // 对照：不是展示模式就横滑
    await flushPromises()
    expect(w.find('.tsc-wrap').classes()).toContain('tsc-scroll')
  } finally { globalThis.ResizeObserver = RO }
  // happy-dom 不做排版：几何约束落在 CSS 上（图区 flex 填满剩余高度、svg 100% 等比缩放，矮屏隐藏信息卡），像素证据见 shots-p5b-r4 的 display-route 截图
  const p2d = readFileSync(resolve(process.cwd(), 'src/components/twin/TwinProcess2D.vue'), 'utf8')
  expect(p2d).toMatch(/\.tw2d-fit>\.tsc-root\{height:100%;display:flex;flex-direction:column\}/)
  expect(p2d).toMatch(/\.tw2d-fit>\.tsc-root>\.tsc-wrap\{flex:1;min-height:0\}/)
  expect(p2d).toMatch(/\.tw2d-fit>\.tsc-root>\.tsc-wrap>\.tsc\{width:100%;height:100%;min-width:0!important\}/)
  expect(p2d).toMatch(/@media \(max-height:500px\)\{\.tw2d-fit>\.tsc-root>\.tsc-info\{display:none\}\}/)
  const dsp = readFileSync(resolve(process.cwd(), 'src/views/Display.vue'), 'utf8')
  expect(dsp).toMatch(/\.dsp-2dwrap\{position:absolute;inset:var\(--dsp-side-top,170px\) 24px 70px;/)
})
test('老问题：手机横滑、没有告警时，初始位置对齐到最左边的设备（左边不留大片空白）', async () => {
  const { layout } = CH()
  const RO = globalThis.ResizeObserver
  const props = ['scrollWidth', 'clientWidth'].map((k) => [k, Object.getOwnPropertyDescriptor(HTMLElement.prototype, k)])
  globalThis.ResizeObserver = class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width: 300 } }]) } disconnect() {} }
  Object.defineProperty(HTMLElement.prototype, 'scrollWidth', { configurable: true, get: () => 1400 })
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => 300 })
  try {
    w = mount(TwinSchematic2D, { props: { layout, live: { devices: {} } }, attachTo: document.body })
    await flushPromises()
    expect(w.find('.tsc-wrap').element.scrollLeft).toBeGreaterThan(0)
    // 泵的字写在右边：左边对齐到最左的图元，整台露出来、不留大片空白；字写在左边时（右边占着）要连字一起露出来（不只是泵的圆）
    const at = () => { const [x0, , vw] = w.find('svg.tsc').attributes('viewBox').split(' ').map(Number); return x0 + w.find('.tsc-wrap').element.scrollLeft / (1400 / vw) }   // 可见区左边在图上的 x
    const pumps = layout.devices.filter((d) => d.type === 'pump'), px = Math.min(...pumps.map((d) => layout.view2d.nodes[d.id][0]))
    expect(at()).toBeLessThanOrEqual(px - 30); expect(at()).toBeGreaterThan(px - 100)
    w.unmount(); w = mount(TwinSchematic2D, { props: { layout: { ...layout, view2d: { ...layout.view2d, notes: [...(layout.view2d.notes || []), { at: [840, 250], text: '占着' }] } }, live: { devices: {} } }, attachTo: document.body }); await flushPromises()
    expect(at()).toBeLessThanOrEqual(px - 32 - tw('50.0 Hz · 120.5 kW'))
    // 管道归人管的图：泵的字写在泵上面，照旧对齐到最左边的图元
    w.unmount(); w = mount(TwinSchematic2D, { props: { layout: { ...layout, topology: { ...layout.topology, pipes_mode: 'manual' }, view2d: { ...layout.view2d, nodes: Object.fromEntries(Object.entries(layout.view2d.nodes).map(([id, p]) => [id, pumps.some((d) => d.id === id) ? [p[0], p[1], 0] : p])) } }, live: { devices: {} } }, attachTo: document.body })
    await flushPromises()
    expect(at()).toBeGreaterThan(px - 32 - 150)
  } finally {
    globalThis.ResizeObserver = RO
    for (const [k, d] of props) if (d) Object.defineProperty(HTMLElement.prototype, k, d); else delete HTMLElement.prototype[k]
  }
})

// ---- 手机竖排折行（计划 §9.3）----
// 看板 390 宽手机上工艺图的内容宽：390 − 2×12（Overview px-3）− 2×1（卡片边框）− 2×16（卡片 px-4）− 2×8（画布 .tw-canvas 内边距）
const PHONE_W = 390 - 24 - 2 - 32 - 16
// 并联的处理设备（两台冷干机，竖排各 300 宽 → 一列两行）：既有进口又有出口
const DEV = (id, type, tag) => ({ id, type, tag, name: id, has_points: true })
const PAR = { devices: [DEV('c1', 'compressor', 'C-01'), DEV('c2', 'compressor', 'C-02'), DEV('v1', 'tank', 'V-01'), DEV('d1', 'dryer', 'D-01'), DEV('d2', 'dryer', 'D-02'), DEV('hdr', 'header', 'PT-101'), { id: 'ws', type: 'workshop', name: '车间' }],
  links: [['c1', 'v1'], ['c2', 'v1'], ['v1', 'd1'], ['v1', 'd2'], ['d1', 'hdr'], ['d2', 'hdr'], ['hdr', 'ws']] }
const WRAP = { ...SITES, 'st-demo-02': v1(read('../config/twin/st-demo-02.json')), 'st-demo-03': v1(read('../config/twin/st-demo-03.json')), '并联冷干机': PAR }
// 连线路径上的点（逐段插值），和 A1 的检查同一个办法；拐角圆角（Q）按控制点算，偏保守
const pathPts = (d) => {
  const p = (d.match(/-?[\d.]+/g) || []).map(Number).reduce((a, v, i, arr) => (i % 2 ? a : [...a, [v, arr[i + 1]]]), []), out = []
  for (let i = 1; i < p.length; i++) for (let k = 0, t = 0; k <= 50; t = ++k / 50) out.push([p[i - 1][0] + (p[i][0] - p[i - 1][0]) * t, p[i - 1][1] + (p[i][1] - p[i - 1][1]) * t])
  return out
}
const inside = ([x, y], n, m = 0) => Math.abs(x - n.x) < n.w / 2 - m && Math.abs(y - n.y) < n.h / 2 - m

test.each(Object.keys(WRAP))('折行 %s：手机竖排图宽 ≤ 390 宽看板的内容宽（不横滑）；连线不穿别的设备；图上每台都在图里', async (name) => {
  const layout = WRAP[name], g = layout2D(layout, 'v')
  expect(g.w).toBeLessThanOrEqual(PHONE_W)
  for (const [id, n] of g.nodes) expect(n.x - n.w / 2 >= 0 && n.x + n.w / 2 <= g.w && n.y - n.h / 2 >= 0 && n.y + n.h / 2 <= g.h, id).toBe(true)
  for (const l of g.links) for (const q of pathPts(l.d)) for (const [id, n] of g.nodes) {
    if (id !== l.a && id !== l.b) expect(inside(q, n), `${l.a}>${l.b} 穿过 ${id}`).toBe(false)
  }
  // 组件里：按 390 宽手机的内容宽量，不进横滑（minScale 1）
  const RO = globalThis.ResizeObserver
  globalThis.ResizeObserver = class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width: PHONE_W } }]) } disconnect() {} }
  try {
    w = mount(TwinProcess2D, { props: { layout, live: alarmed(layout), minScale: 0, orient: 'v' } })
    await flushPromises()
    expect(w.find('svg.tw2d').classes()).toContain('tw2d-v')
    expect(w.find('.tw2d-wrap').classes()).not.toContain('tw2d-scroll')
  } finally { globalThis.ResizeObserver = RO }
})

test.each([['st-demo-01+c4', 4, [2, 2]], ['6 台空压机', 6, [3, 3]]])('折行 %s：空压机按网格排（%i 台 → 每行 %j），每台支管都接到湿罐进口；后面的处理段 / 总管 / 车间和 3 台时一样，只整体下移', (name, n, rows) => {
  const g = layout2D(SITES[name], 'v'), g3 = layout2D(SITES['st-demo-01'], 'v')
  const cs = [...g.nodes].filter(([id]) => /^c\d$/.test(id)).map(([, q]) => q)
  expect(cs).toHaveLength(n)
  expect([...new Set(cs.map((q) => q.y))].sort((a, b) => a - b).map((y) => cs.filter((q) => q.y === y).length)).toEqual(rows)
  const v = g.nodes.get('v1'), top = Math.min(...cs.map((q) => q.y))
  for (const l of g.links.filter((x) => /^c\d$/.test(x.a))) {
    const p = pathPts(l.d), A = g.nodes.get(l.a)
    expect(p[0], l.a).toEqual([A.x, A.y + 50])                               // 从出口出
    expect(p.at(-1)[0], l.a).toBeCloseTo(v.x, 5)                            // 到湿罐进口
    expect(p.at(-1)[1], l.a).toBeCloseTo(v.y - 70, 5)
    if (A.y === top) expect(A.exit, l.a).toBeTruthy(); else expect(A.exit, l.a).toBeUndefined()   // 上面几行走竖缝
  }
  // 湿罐之后：每条连线和 3 台时逐点相同（只差 y 方向整体下移），母管 / 处理段 / 总管不变
  const dy = v.y - g3.nodes.get('v1').y
  expect(dy).toBeGreaterThan(0)
  expect(v.x).toBe(g3.nodes.get('v1').x)
  for (const l of g3.links.filter((x) => !/^c\d$/.test(x.a))) {
    const a = pathPts(l.d), b = pathPts(g.links.find((x) => x.a === l.a && x.b === l.b).d)
    expect(b.map(([x, y]) => [x, +(y - dy).toFixed(2)]), `${l.a}>${l.b}`).toEqual(a.map(([x, y]) => [x, +y.toFixed(2)]))
  }
  expect(g.w).toBe(g3.w)
})

test('折行不碰横向（桌面）图，也不碰没超宽的竖排：st-demo-01 竖排没有网格、桌面横排 6 台照旧一列', () => {
  expect([...layout2D(SITES['st-demo-01'], 'v').nodes.values()].some((q) => q.exit || q.entry)).toBe(false)
  const h = layout2D(SITES['6 台空压机'], 'h')
  expect([...h.nodes.values()].some((q) => q.exit || q.entry || q.top != null)).toBe(false)
  expect(new Set([...h.nodes].filter(([id]) => /^c\d$/.test(id)).map(([, q]) => q.x)).size).toBe(1)
})

// 路径的折点（pipePath 的 M / L 端点和圆角的终点；圆角按 Q 的终点算），用来找横线、竖线段
const corners = (d) => (d.match(/[MLQ][^MLQ]*/g) || []).map((c) => c.slice(1).trim().split(/[ ,]+/).map(Number).slice(-2))
test('折行 并联冷干机（一列两行）：设备仍在中轴上；上一台的出口管和下一台的进口管不相碰，进口不回中轴、从卡片左角进，两根横线上下分开、左右不重叠，不画成串联', () => {
  const g = layout2D(PAR, 'v'), d1 = g.nodes.get('d1'), d2 = g.nodes.get('d2')
  expect(d1.x).toBe(g.nodes.get('v1').x)
  expect(d2.x).toBe(d1.x)
  expect(d2.y).toBeGreaterThan(d1.y)
  const outD = g.links.find((l) => l.a === 'd1').d, inD = g.links.find((l) => l.b === 'd2').d
  const out = pathPts(outD), inn = pathPts(inD)
  let near = Infinity
  for (const [x, y] of out) for (const [u, v] of inn) near = Math.min(near, Math.hypot(x - u, y - v))
  expect(near).toBeGreaterThanOrEqual(7)
  // 进口不回中轴：2# 进口路径（从湿罐下来，在母线处拐去左边竖缝）过了 1# 之后没有一点落在中轴上（Opus 第 1 轮建议 4：中轴是 1# 出口往下落的地方）；最后一段竖着进卡片顶边（冷干机竖排进口 −30），落在卡片左半边、顶边平直段里（最窄卡片 64 宽、圆角 10）
  expect(inn.filter(([x, y]) => y > d1.y && Math.abs(x - d2.x) < 1), '2# 进口回到了中轴').toEqual([])
  const end = inn.at(-1)
  expect(end[1]).toBeCloseTo(d2.y - 30, 5)
  expect(d2.x - end[0]).toBeGreaterThanOrEqual(14)
  expect(d2.x - end[0]).toBeLessThanOrEqual(22)
  // 行间横缝里的两根横线：1# 出口横线（从中轴往右）在上、2# 进口横线（从左边竖缝往右到卡片左角）在下，中心相距 ≥ 18；左右不重叠
  const between = (y) => y > d1.y + d1.h / 2 && y < d2.y - d2.h / 2
  const hseg = (pts) => pts.slice(1).map((q, i) => [pts[i], q]).filter(([a, b]) => a[1] === b[1] && a[0] !== b[0] && between(a[1]))
  const [ho] = hseg(corners(outD)), [hi] = hseg(corners(inD))
  expect(ho, '1# 出口在行间横缝里的横线').toBeTruthy()
  expect(hi, '2# 进口在行间横缝里的横线').toBeTruthy()
  expect(hi[0][1] - ho[0][1]).toBeGreaterThanOrEqual(18)
  expect(Math.max(hi[0][0], hi[1][0])).toBeLessThan(Math.min(ho[0][0], ho[1][0]))
})

test('折行 7 台空压机：3 + 3 + 1，最后一行那台居中（在湿罐正上方）；中间两行走竖缝，最后一行直下；不超宽、不重叠、连线不穿设备', () => {
  const g = layout2D(SITES['7 台空压机'], 'v'), v = g.nodes.get('v1')
  const cs = [...g.nodes].filter(([id]) => /^c\d$/.test(id)).map(([id, q]) => ({ id, ...q }))
  const ys = [...new Set(cs.map((q) => q.y))].sort((a, b) => a - b)
  expect(ys.map((y) => cs.filter((q) => q.y === y).length)).toEqual([3, 3, 1])
  const last = cs.find((q) => q.y === ys[2])
  expect(last.x).toBeCloseTo(v.x, 5)
  expect(last.x).toBeCloseTo(g.w / 2, 5)
  for (const q of cs) if (q.y === ys[2]) expect(q.exit, q.id).toBeUndefined(); else expect(q.exit, q.id).toBeTruthy()
  // 不超宽：图宽 ≤ 390 宽看板的内容宽，每台都在图里
  expect(g.w).toBeLessThanOrEqual(PHONE_W)
  for (const q of cs) expect(q.x - q.w / 2 >= 0 && q.x + q.w / 2 <= g.w, q.id).toBe(true)
  // 不重叠：所有设备的占位框两两不相交
  const all = [...g.nodes]
  for (let i = 0; i < all.length; i++) for (let j = i + 1; j < all.length; j++) {
    const [a, A] = all[i], [b, B] = all[j]
    expect(Math.abs(A.x - B.x) >= (A.w + B.w) / 2 - 0.01 || Math.abs(A.y - B.y) >= (A.h + B.h) / 2 - 0.01, `${a} 和 ${b} 重叠`).toBe(true)
  }
  // 连线不穿设备：每条连线只碰自己两端的设备
  for (const l of g.links) for (const q of pathPts(l.d)) for (const [id, n] of g.nodes) if (id !== l.a && id !== l.b) expect(inside(q, n), `${l.a}>${l.b} 穿过 ${id}`).toBe(false)
  // 每台的支管从出口出、到湿罐进口
  for (const l of g.links.filter((x) => /^c\d$/.test(x.a))) {
    const p = pathPts(l.d), A = g.nodes.get(l.a)
    expect(p[0], l.a).toEqual([A.x, A.y + 50])
    expect(p.at(-1)[0], l.a).toBeCloseTo(v.x, 5)
    expect(p.at(-1)[1], l.a).toBeCloseTo(v.y - 70, 5)
  }
})
