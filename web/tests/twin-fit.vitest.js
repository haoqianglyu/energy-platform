// T2：没有手工坐标的横图按容器宽度排（twin/fit.js）。验收：880 / 1100 / 1400 宽（另加看板 1350、1440、1920 屏的实际内容宽）× 1、4、7 台、
// 并联两台冷干机、六级长链：图宽不超容器、图元不重叠、管道不穿设备、不缩放；放不下折行（S 形）
import { describe, test, expect, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import TwinProcess2D from '@/components/twin/TwinProcess2D.vue'
import { layoutFit, layoutBest } from '@/twin/fit.js'
import { linkFlows, dropNote, freeze2D } from '@/twin/state.js'

const D = (id, type, name, pts) => ({ id, type, name, has_points: !!pts, points: pts ? { p: { point: 'x' } } : {} })
const comps = (n) => Array.from({ length: n }, (_, i) => D(`c${i + 1}`, 'compressor', `${i + 1}# 空压机`, 1))
const chain = (ids) => ids.slice(1).map((b, i) => [ids[i], b])
const par = (n, outs = 2) => ({ devices: [...comps(n), D('v1', 'tank', '湿罐', 1), D('f1', 'filter', '前置过滤'), D('d1', 'dryer', '冷干机'), D('d2', 'dryer', '吸干机'), D('f2', 'filter', '后置过滤'), D('v2', 'tank', '干罐'), D('h', 'header', '供气总管', 1),
  ...Array.from({ length: outs }, (_, i) => D(`w${i + 1}`, 'workshop', `${'ABCD'[i]} 车间`, 1))],
links: [...comps(n).map((c) => [c.id, 'v1']), ['v1', 'f1'], ['f1', 'd1'], ['f1', 'd2'], ['d1', 'f2'], ['d2', 'f2'], ['f2', 'v2'], ['v2', 'h'], ...Array.from({ length: outs }, (_, i) => ['h', `w${i + 1}`])] })
const long = (n) => ({ devices: [...comps(n), D('v1', 'tank', '湿罐', 1), D('f1', 'filter', '前置过滤器'), D('d1', 'dryer', '冷干机'), D('f2', 'filter', '精密过滤器'), D('d2', 'dryer', '吸干机'), D('f3', 'filter', '除油过滤器'), D('v2', 'tank', '干罐'), D('h', 'header', '总管', 1), D('w', 'workshop', '用气车间')],
  links: [...comps(n).map((c) => [c.id, 'v1']), ...chain(['v1', 'f1', 'd1', 'f2', 'd2', 'f3', 'v2', 'h', 'w'])] })
const SITES = { '1 台并联': par(1, 1), '4 台并联两路出口': par(4), '7 台并联四路出口': par(7, 4), '1 台长链': long(1), '4 台长链': long(4), '7 台长链': long(7),
  '工艺外设备': { ...long(3), devices: [...long(3).devices, D('cc', 'controller', '联控柜'), D('em', 'panel', '总进线电表', 1), D('gw', 'gateway', '采集网关', 1)] },
  '长名字': (() => { const l = par(4); return { ...l, devices: l.devices.map((d) => (d.id === 'v1' ? { ...d, name: '1# 缓冲储气罐' } : d.id === 'c2' ? { ...d, name: '2# 永磁变频螺杆空压机（备用）' } : d)) } })(),
  '没有空压机': { devices: long(1).devices.slice(1), links: long(1).links.slice(1) }, '三个并联湿罐': { devices: [...comps(2), D('t1', 'tank', '1# 湿罐', 1), D('t2', 'tank', '2# 湿罐', 1), D('t3', 'tank', '3# 湿罐', 1), D('h', 'header', '总管', 1)], links: [['c1', 't1'], ['c1', 't2'], ['c2', 't3'], ['t1', 'h'], ['t2', 'h'], ['t3', 'h']] },
  ...Object.fromEntries([[2, 2], [2, 3], [3, 3]].map(([n, t]) => [`${n} 台空压机 ${t} 个并联湿罐`, (() => { const ts = Array.from({ length: t }, (_, i) => D(`t${i + 1}`, 'tank', `${i + 1}# 湿罐`, 1)); return { devices: [...comps(n), ...ts, D('f1', 'filter', '过滤'), D('d1', 'dryer', '冷干机'), D('v1', 'tank', '湿罐', 1), D('v2', 'tank', '干罐', 1), D('h', 'header', '总管', 1), D('w', 'workshop', '车间', 1), D('w2', 'workshop', '车间', 1)],
    links: [...comps(n).flatMap((c) => ts.map((x) => [c.id, x.id])), ...ts.map((x) => [x.id, 'f1']), ...chain(['f1', 'd1', 'v1', 'v2', 'h', 'w']), ['h', 'w2']] } })()])),
  '2 台空压机 4 台并联干燥机': (() => { const ds = [1, 2, 3, 4].map((i) => D(`d${i}`, 'dryer', `${i}# 冷干机`)); return { devices: [...comps(2), D('v1', 'tank', '湿罐', 1), ...ds, D('f1', 'filter', '过滤'), D('d9', 'dryer', '吸干机'), D('v2', 'tank', '干罐'), D('h', 'header', '总管', 1), D('w', 'workshop', '车间', 1), D('w2', 'workshop', '车间', 1)],
    links: [['c1', 'v1'], ['c2', 'v1'], ...ds.flatMap((d) => [['v1', d.id], [d.id, 'f1']]), ...chain(['f1', 'd9', 'v2', 'h', 'w']), ['h', 'w2']] } })(),
  '跳过一段的连线': { ...long(2), links: [...long(2).links, ['v1', 'v2']] } }
const WIDTHS = [360, 624, 640, 682, 720, 733, 776, 866, 880, 1100, 1346, 1400]
const box = (n) => ({ l: n.x - n.w / 2, r: n.x + n.w / 2, t: n.y - n.up, b: n.y + n.dn })
// 图元实际画出来的那一截（管道轴线两侧各 20）：管道只许从自己两端的设备上过
const body = (n) => ({ l: n.x - Math.abs(n.o) + 2, r: n.x + Math.abs(n.o) - 2, t: n.y - 18, b: n.y + 18 })
const crosses = ([p, q], b) => Math.max(p[0], q[0]) > b.l && Math.min(p[0], q[0]) < b.r && Math.max(p[1], q[1]) > b.t && Math.min(p[1], q[1]) < b.b

describe.each(Object.keys(SITES))('按宽度排：%s', (name) => {
  test.each(WIDTHS)('%i 宽', (W) => {
    const lay = SITES[name], g = layoutFit(lay, W), ns = [...g.nodes]
    expect(g.w).toBe(W)
    expect(g.nodes.size).toBe(lay.devices.length); expect(g.links.length).toBe(lay.links.length)
    for (const [id, n] of ns) { const b = box(n); expect(b.l, id).toBeGreaterThanOrEqual(0); expect(b.r, id).toBeLessThanOrEqual(W); expect(b.t, id).toBeGreaterThanOrEqual(0); expect(b.b, id).toBeLessThanOrEqual(g.h) }
    for (let i = 0; i < ns.length; i++) for (let j = i + 1; j < ns.length; j++) { const a = box(ns[i][1]), b = box(ns[j][1]); expect(a.l < b.r && b.l < a.r && a.t < b.b && b.t < a.b, `${ns[i][0]} × ${ns[j][0]}`).toBe(false) }
    for (const l of g.links) {
      for (let i = 1; i < l.pts.length; i++) {
        const [p, q] = [l.pts[i - 1], l.pts[i]]
        expect(p[0] === q[0] || p[1] === q[1], `${l.a}>${l.b} 只有横竖`).toBe(true)
        for (const x of [p[0], q[0]]) { expect(x).toBeGreaterThanOrEqual(0); expect(x).toBeLessThanOrEqual(W) }
        for (const [id, n] of ns) if (n.i != null && id !== l.a && id !== l.b) expect(crosses([p, q], body(n)), `${l.a}>${l.b} 穿过 ${id}`).toBe(false)
        // 竖管不进任何一台的占位框（框包着名字、读数）
        if (p[0] === q[0]) for (const [id, n] of ns) if (!n.extra) expect(crosses([p, q], { l: n.x - n.w / 2 + 1, r: n.x + n.w / 2 - 1, t: n.y - n.up, b: n.y + n.dn }), `${l.a}>${l.b} 的竖管压到 ${id} 的字`).toBe(false)
      }
    }
  })
})
// 字可以伸出占位框（罐、过滤器、总管）：伸出来的那截不压别的图元、竖管和别人的字
const label = (d, n) => (d.type === 'tank' ? { t: n.y + 72, b: n.y + 126 } : d.type === 'filter' ? { t: n.y + 20, b: n.y + 58 } : d.type === 'header' ? { t: n.y - 62, b: n.y - 8 } : null)
test.each(Object.keys(SITES))('字不压别的：%s', (name) => {
  for (const W of [682, 822, 912, 1100, 1392]) {
    const lay = SITES[name], g = layoutFit(lay, W), L = lay.devices.flatMap((d) => { const n = g.nodes.get(d.id), b = n.c && label(d, n); return b ? [{ id: d.id, l: n.x - n.lw / 2, r: n.x + n.lw / 2, ...b }] : [] })
    for (const a of L) {
      for (const [id, n] of g.nodes) if (id !== a.id) { const b = box(n); expect(a.l < b.r && b.l < a.r && a.t < b.b && b.t < a.b, `${W} ${a.id} 的字 × ${id}`).toBe(false) }
      for (const b of L) if (b.id !== a.id) expect(a.l < b.r && b.l < a.r && a.t < b.b && b.t < a.b, `${W} ${a.id} × ${b.id} 的字`).toBe(false)
      for (const l of g.links) l.pts.slice(1).forEach((q, i) => { const p = l.pts[i]; if (p[0] === q[0]) expect(crosses([p, q], a), `${W} ${l.a}>${l.b} 的竖管 × ${a.id} 的字`).toBe(false) })
    }
  }
})
const row = (g, id) => g.nodes.get(id).row, X = (g, id) => g.nodes.get(id).x
test('一行放得下（设计图 01）：4 台 + 并联两台 + 两路出口，1440 屏用大一档、1350 屏用小一档；宽屏管段到 72 为止、再加宽横卡、剩下居中', () => {
  const at = (W) => layoutFit(par(4), W)
  expect([912, 894, 822, 812].map((W) => [at(W).lines, at(W).tier])).toEqual([[1, 'A'], [1, 'A'], [1, 'B'], [1, 'B']]); expect(at(811).lines).toBe(2)
  const g = at(1392), l = [...g.nodes.values()]
  for (const k of g.links) if (k.pts.length === 2) expect(k.pts[1][0] - k.pts[0][0]).toBeLessThanOrEqual(80)
  expect(g.nodes.get('c1').w).toBe(184); expect(Math.min(...l.map((n) => n.x - n.w / 2))).toBeCloseTo(1392 - Math.max(...l.map((n) => n.x + n.w / 2)), -1)
})
test('放不下折行走 S 形：第二行从右往左，行末一根短竖管接下去，没有横穿整张图的长管；不断在并联组里，车间不自己占一行', () => {
  for (const l of [long(3), long(7), par(7, 4), par(4)]) for (const W of [682, 720, 776, 822]) {
    const g = layoutFit(l, W); if (g.lines < 2) continue
    const rows = Array.from({ length: g.lines }, (_, r) => [...g.nodes].filter(([, n]) => n.row === r && !n.extra))
    rows.forEach((ns, r) => { const by = [...ns].sort((a, b) => a[1].depth - b[1].depth).map(([, n]) => n.x); for (let i = 1; i < by.length; i++) expect(r % 2 ? by[i - 1] >= by[i] : by[i - 1] <= by[i], `${W} 第 ${r + 1} 行的方向`).toBe(true); expect(ns.length, `${W}`).toBeGreaterThan(1) })
    for (const k of g.links) if (row(g, k.a) !== row(g, k.b)) for (let i = 1; i < k.pts.length; i++) if (k.pts[i][1] === k.pts[i - 1][1]) expect(Math.abs(k.pts[i][0] - k.pts[i - 1][0]), `${W} ${k.a}>${k.b}`).toBeLessThanOrEqual(80)
    if (g.nodes.has('d2') && !l.links.some(([a, b]) => a === 'f2' && b === 'd2')) expect(row(g, 'd1')).toBe(row(g, 'd2'))
    expect(new Set(g.titles.map((t) => t.zone)).size).toBe(g.titles.length)   // 每个分区的标题只写一次
  }
  const g = layoutFit(long(7), 912); expect(g.lines).toBe(2); expect(g.h).toBeLessThan(600)   // 空压机多：第二行塞在空压机右边，不另占一大片
  expect(X(g, 'w')).toBeGreaterThan(X(g, 'c1') + 84 + 36); expect(g.nodes.get('w').flip).toBe(true)
})
test('旁通：从分叉口下去，在被绕过的那几台下面走，不掉到空压机那么低；一行时不多占宽', () => {
  const l = { ...par(4), topology: { pipes: [{ id: 'bp', a: ['f1', 'out'], b: ['f2', 'in'], bypass: true }] } }, g = layoutFit(l, 912), b = g.links.find((x) => x.bypass)
  const y = Math.max(...b.pts.map((p) => p[1])), low = g.nodes.get('d2').y + 38; expect(g.lines).toBe(1); expect(y - low).toBe(16); expect(y).toBeLessThan(g.nodes.get('c4').y + 38)
  const fork = g.links.find((x) => x.a === 'f1' && x.b === 'd2').pts[1][0]; expect(b.pts[1][0]).toBe(fork)
})
test('超过 8 台只摆不连的站：过滤器排成一排，名字不挨着', () => {
  const g = layoutFit({ devices: [D('f1', 'filter', '前置过滤'), D('f2', 'filter', '后置过滤')], links: [] }, 822), a = g.nodes.get('f1'), b = g.nodes.get('f2')
  expect(b.x - a.x).toBeGreaterThanOrEqual(a.lw / 2 + b.lw / 2 + 8)
})
test('空布局、只有工艺外设备：不报错', () => {
  expect(layoutFit({ devices: [], links: [] }, 800).nodes.size).toBe(0)
  expect(layoutFit({ devices: [D('gw', 'gateway', '网关', 1)], links: [] }, 800).nodes.get('gw').extra).toBe(true)
})
test('展示模式：挑放大倍数最大的排法，不比单行小', () => {
  for (const [cw, ch] of [[1286, 472], [1872, 830], [800, 260]]) { const g = layoutBest(par(4), cw, ch), k = (x) => Math.min(cw / x.w, ch / x.h); expect(k(g)).toBeGreaterThanOrEqual(k(layoutFit(par(4), 1400)) - 0.01) }
})
test('压降写在总管下面：正常一行，超过阈值两行；差太小、一端没数不写', () => {
  const lay = par(1), t = (value, warn) => ({ from: 'v1', to: 'h', value, warn, threshold: 0.05 })
  expect(dropNote(lay, t(0.031, false))).toEqual({ text: '比湿罐低 0.03', warnText: '' })
  expect(dropNote(lay, t(0.061, true))).toEqual({ text: '比湿罐低 0.06', warnText: '滤芯可能堵' })
  for (const v of [null, 0.004, -0.02]) expect(dropNote(lay, t(v, false))).toBe(null)
  expect(dropNote({ devices: [] }, t(0.03))).toBe(null)
})

test('回头的连线：不死循环，不出图，不贴着图边被裁', () => {
  const lay = { ...long(2), links: [...long(2).links, ['h', 'c1'], ['w', 'f1']] }
  for (const W of [360, 684, 866, 1346]) { const g = layoutFit(lay, W); for (const l of g.links) for (const [x] of l.pts) { expect(x).toBeGreaterThanOrEqual(6); expect(x).toBeLessThanOrEqual(W - 6) }
    // 往下一行走的管不受影响：照旧不穿设备
    for (const l of g.links) for (let i = 1; i < l.pts.length; i++) for (const [id, n] of g.nodes) if (l.b !== 'c1' && l.b !== 'f1' && l.a !== id && l.b !== id && n.i != null) expect(crosses([l.pts[i - 1], l.pts[i]], body(n)), `${W} ${l.a}>${l.b} ${id}`).toBe(false) }
})

let w
afterEach(() => { w?.unmount(); w = null })
test('组件：分区小标题写台数和功率；停机支管是灰的', async () => {
  const lay = par(4), st = ['LOAD', 'UNLOAD', 'LOAD', 'STOP']
  const live = { summary: { total_kw: { value: 132.2 } }, devices: Object.fromEntries(st.map((s, i) => [`c${i + 1}`, { state: s, running: s !== 'STOP', delivering: s === 'LOAD', values: [] }])) }
  w = mount(TwinProcess2D, { props: { layout: lay, live, orient: 'h' } }); await flushPromises()
  const z = w.findAll('text.tw-zone').map((t) => t.text())
  expect(z[0]).toBe('空压机 · 3 / 4 台 · 132 kW'); expect(z).toContain('后处理'); expect(z).toContain('供气')
  const g = layoutFit(lay, 912), src = g.titles.find((t) => t.zone === 'src'); expect(src.room).toBeLessThanOrEqual(g.nodes.get('c1').w)   // 这句不伸出空压机那一列，和「后处理」不会连成一句
  expect([...linkFlows(lay, live)].filter(([k]) => /^c/.test(k)).map(([, v]) => v)).toEqual([true, false, true, false])
  w.unmount(); w = mount(TwinProcess2D, { props: { layout: lay, live: null, orient: 'h' } }); await flushPromises()
  expect(w.find('text.tw-zone').text()).toBe('空压机')   // 还没有实时数据：不写「运行 0 / 4 台」
})
test('组件：压降写在总管下面，自动排布图和固化成坐标的图一样；总管有告警时让给告警', async () => {
  const lay = par(1, 1), at = async (l, alarm) => { w?.unmount(); w = mount(TwinProcess2D, { props: { layout: l, orient: 'h', live: { summary: { treatment_drop: { from: 'v1', to: 'h', value: 0.061, warn: true, threshold: 0.05 } }, devices: { h: { state: 'MEASURED', label: '实测', values: [{ key: 'p', value: 0.62, unit: 'MPa(G)', kind: 'measured', quality: 'GOOD' }], alarm } } } } }); await flushPromises(); return w.find('[data-id="h"]') }
  for (const l of [lay, { ...lay, view2d: { nodes: freeze2D(lay) } }]) {
    const n = await at(l); expect(n.text()).toContain('比湿罐低 0.06'); expect(n.text()).toContain('滤芯可能堵')
    expect((await at(l, { severity: 'critical', title: '压力低' })).text()).not.toContain('比湿罐低')
  }
})
test('总管转成竖着的（手工图）：「滤芯可能堵」照样写', async () => {
  const lay = par(1, 1), nodes = freeze2D(lay)
  for (const rot of [0, 90, 180, 270]) {
    w?.unmount(); w = mount(TwinProcess2D, { props: { layout: { ...lay, view2d: { nodes: { ...nodes, h: [...nodes.h, rot] } } }, orient: 'h', live: { summary: { treatment_drop: { from: 'v1', to: 'h', value: 0.061, warn: true, threshold: 0.05 } }, devices: {} } } }); await flushPromises()
    expect(w.find('[data-id="h"]').text(), String(rot)).toContain('滤芯可能堵')
  }
})
test('没有坐标的图：768 宽的平板用横图（不缩小、不横滑）；手机宽度还是竖图', async () => {
  const RO = globalThis.ResizeObserver
  try { for (const [cw, vb] of [[678, 678], [332, null]]) {
    globalThis.ResizeObserver = class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width: cw } }]) } disconnect() {} }
    w?.unmount(); w = mount(TwinProcess2D, { props: { layout: par(4), live: null } }); await flushPromises()
    expect(w.find('svg.tw2d-h').exists()).toBe(!!vb); if (vb) expect(+w.find('svg').attributes('viewBox').split(' ')[2]).toBe(vb)
  } } finally { globalThis.ResizeObserver = RO }
})
test('总管有提示级告警：横着的照写压降；竖着的下移一行，两个小标记不叠在一起', async () => {
  const lay = par(1, 1), nodes = freeze2D(lay)
  for (const [rot, tf] of [[0, null], [90, 'translate(18,20)']]) {
    w?.unmount(); w = mount(TwinProcess2D, { props: { layout: { ...lay, view2d: { nodes: { ...nodes, h: [...nodes.h, rot] } } }, orient: 'h', live: { summary: { treatment_drop: { from: 'v1', to: 'h', value: 0.061, warn: true, threshold: 0.05 } }, devices: { h: { state: 'MEASURED', label: '实测', values: [{ key: 'p', value: 0.62, unit: 'MPa(G)', kind: 'measured', quality: 'GOOD' }], alarm: { severity: 'info', title: '提示' } } } } } }); await flushPromises()
    const n = w.find('[data-id="h"]')
    expect(n.text(), String(rot)).toContain('滤芯可能堵'); expect(n.find('.tw-drop').attributes('transform') ?? null).toBe(tf); expect(n.find('.tw-sev-info').exists(), String(rot)).toBe(true)
  }
})
test('跨几行的回头连线：从出发那行上面的走管带出、到达那行下面的进，横段不穿设备', () => {
  let n = 0
  for (const extra of [['h', 'c1'], ['w', 'c2'], ['v2', 'c1'], ['w', 'f1']]) for (const W of [330, 360, 420, 480, 560, 640]) {   // 环里谁算「回头」由深度定，把排出来的都查一遍
    const g = layoutFit({ ...long(2), links: [...long(2).links, extra] }, W)
    for (const l of g.links) {
      const A = g.nodes.get(l.a), B = g.nodes.get(l.b); if (A.row - B.row < 2) continue
      const ys = l.pts.slice(1).flatMap((q, i) => (q[1] === l.pts[i][1] ? [q[1]] : [])).filter((y) => y !== A.y && y !== B.y)
      expect(Math.max(...ys), `${extra} ${W}`).toBeLessThan(A.y); expect(Math.min(...ys), `${extra} ${W}`).toBeGreaterThan(B.y)
      for (let i = 1; i < l.pts.length; i++) if (l.pts[i - 1][1] === l.pts[i][1]) for (const [id, x] of g.nodes) if (id !== l.a && id !== l.b) expect(crosses([l.pts[i - 1], l.pts[i]], body(x)), `${extra} ${W} ${id}`).toBe(false)
      n++
    }
  }
  expect(n).toBeGreaterThan(3)
})
