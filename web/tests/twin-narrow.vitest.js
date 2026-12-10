// 孪生图手机竖排在 360 / 375 宽手机上不横滑（组态孪生图计划 §9.3 第 2 条，Fable 定的做法）：
// layout2D(layout, 'v', vspan)：vspan = clamp(容器内容宽 − 16, 270, 300)。vspan = 300 时和以前逐字节相同（快照另由 twin-nodes 钉住）；
// < 300 时空压机一格收窄（三台一排不变、折行台数不变），罐 / 过滤器 / 冷干机 / 总管 / 通用卡片的占位收到 vspan，字号不变，去掉次要信息。
// 浏览器里的实测（不横滑、字号、字不出占位框、字不重叠）在 tests/e2e/mobile-overflow.e2e.mjs 的「工艺图不横滑」几页。
import { test, expect, afterEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { mount, flushPromises } from '@vue/test-utils'
import TwinProcess2D from '@/components/twin/TwinProcess2D.vue'
import { layout2D, vspanOf, tw } from '@/twin/state.js'

const read = (p) => JSON.parse(readFileSync(resolve(process.cwd(), p), 'utf8'))
const v1 = (doc) => ({ ...doc, devices: doc.devices.map((d) => ({ ...d, has_points: !!Object.keys(d.points || {}).length })) })
const DEMO1 = read('../config/twin/st-demo-01.json')
// st-demo-01 的空压机改成 n 台（少于 3 台去掉后面的，多于 3 台照 C-03 抄、接进湿罐）
const comps = (n) => {
  const doc = DEMO1, c3 = doc.devices.find((d) => d.id === 'c3'), add = []
  for (let i = 4; i <= n; i++) add.push({ ...c3, id: `c${i}`, device: `c${i}`, tag: `C-0${i}`, meter_tag: `EM-0${i}`, points: { p_kw: `meter-c${i}:p_total` } })
  const gone = new Set(['c1', 'c2', 'c3'].slice(Math.min(n, 3)))
  // 空压机起名「n# 空压机」（看板模拟数据和真实站都这样；st-demo-01 文件里没起名，手机上就只写位号）
  const named = (d) => (/^c\d$/.test(d.id) ? { ...d, name: `${d.id.slice(1)}# 空压机` } : d)
  return v1({ ...doc, devices: [...doc.devices.slice(0, 3).filter((d) => !gone.has(d.id)), ...add, ...doc.devices.slice(3)].map(named),
    links: [...add.map((d) => [d.id, 'v1']), ...doc.links.filter(([a]) => !gone.has(a))] })
}
const DEV = (id, type, tag, name = id) => ({ id, type, tag, name, has_points: true })
const PAR = { devices: [DEV('c1', 'compressor', 'C-01', '1# 空压机'), DEV('c2', 'compressor', 'C-02', '2# 空压机'), DEV('v1', 'tank', 'V-01', '湿罐'), DEV('d1', 'dryer', 'D-01', '1# 冷干机'), DEV('d2', 'dryer', 'D-02', '2# 冷干机'),
  DEV('hdr', 'header', 'PT-101', '总管'), { id: 'ws', type: 'workshop', name: '车间' }],
  links: [['c1', 'v1'], ['c2', 'v1'], ['v1', 'd1'], ['v1', 'd2'], ['d1', 'hdr'], ['d2', 'hdr'], ['hdr', 'ws']] }
const SITES = { '1 台': comps(1), '3 台（st-demo-01）': comps(3), '4 台': comps(4), '6 台': comps(6), '7 台': comps(7), 'demo-b': v1(read('../tests/fixtures/twin_demo_site.json')),
  'st-demo-02': v1(read('../config/twin/st-demo-02.json')), 'st-demo-03': v1(read('../config/twin/st-demo-03.json')), '并联冷干机': PAR }
// 360 / 375 / 390 宽手机的看板工艺图内容宽 286 / 301 / 316（390 − 2×12 − 2×1 − 2×16 − 2×8，见 state.js V_SPAN 的注释）
const PHONES = [[360, 286], [375, 301], [390, 316]]
const pathPts = (d) => {
  const p = (d.match(/-?[\d.]+/g) || []).map(Number).reduce((a, v, i, arr) => (i % 2 ? a : [...a, [v, arr[i + 1]]]), []), out = []
  for (let i = 1; i < p.length; i++) for (let k = 0, t = 0; k <= 50; t = ++k / 50) out.push([p[i - 1][0] + (p[i][0] - p[i - 1][0]) * t, p[i - 1][1] + (p[i][1] - p[i - 1][1]) * t])
  return out
}
const inside = ([x, y], n) => Math.abs(x - n.x) < n.w / 2 && Math.abs(y - n.y) < n.h / 2
const rowsOf = (g) => { const cs = [...g.nodes].filter(([id]) => /^c\d$/.test(id)).map(([, q]) => q); return [...new Set(cs.map((q) => q.y))].sort((a, b) => a - b).map((y) => cs.filter((q) => q.y === y)) }

let w
afterEach(() => { w?.unmount(); w = null })

test('可用宽度 vspan = clamp(容器内容宽 − 16, 270, 300)：≥ 316 就是 300；360 / 375 宽手机 270 / 285；更窄（320 宽手机）停在 270，照旧横滑', () => {
  expect([1000, 340, 316.5, 316, 315, 301, 286, 250].map(vspanOf)).toEqual([300, 300, 300, 300, 299, 285, 270, 270])
})

test('vspan = 300 时和不传一样（逐字节）；横排不认 vspan', () => {
  for (const [name, lay] of Object.entries(SITES)) {
    const a = layout2D(lay, 'v'), b = layout2D(lay, 'v', 300)
    expect(JSON.stringify({ ...b, nodes: [...b.nodes] }), name).toBe(JSON.stringify({ ...a, nodes: [...a.nodes] }))
    const h = layout2D(lay, 'h'), h2 = layout2D(lay, 'h', 270)
    expect(JSON.stringify({ ...h2, nodes: [...h2.nodes] }), name).toBe(JSON.stringify({ ...h, nodes: [...h.nodes] }))
    expect([...a.nodes.values()].some((n) => n.narrow), name).toBe(false)
  }
})

test.each(PHONES.flatMap(([phone, cw]) => Object.keys(SITES).map((s) => [phone, s, cw])))('%i 宽 %s：图宽 = 内容宽（不横滑）；设备都在图里、占位框不重叠；连线不穿别的设备', (phone, name, cw) => {
  const g = layout2D(SITES[name], 'v', vspanOf(cw))
  expect(g.w).toBeLessThanOrEqual(cw)
  const all = [...g.nodes]
  for (const [id, n] of all) expect(n.x - n.w / 2 >= -0.01 && n.x + n.w / 2 <= g.w + 0.01 && n.y - n.h / 2 >= 0 && n.y + n.h / 2 <= g.h, id).toBe(true)
  for (let i = 0; i < all.length; i++) for (let j = i + 1; j < all.length; j++) {
    const [a, A] = all[i], [b, B] = all[j]
    expect(Math.abs(A.x - B.x) >= (A.w + B.w) / 2 - 0.01 || Math.abs(A.y - B.y) >= (A.h + B.h) / 2 - 0.01, `${a} 和 ${b} 重叠`).toBe(true)
  }
  for (const l of g.links) for (const q of pathPts(l.d)) for (const [id, n] of g.nodes) if (id !== l.a && id !== l.b) expect(inside(q, n), `${l.a}>${l.b} 穿过 ${id}`).toBe(false)
})

test.each([[270, [90, 90], 82], [285, [95, 95], 87], [300, [100, 100], 92]])('vspan %i：空压机 1 / 3 台一排（一格 %j），4 台 2 × 2，6 台 3 × 2、7 台 3 + 3 + 1（一格 (vspan − 24) / 3 = %i），每台支管从出口出、到湿罐进口', (vspan, [one], tile) => {
  const R = (n) => rowsOf(layout2D(SITES[n], 'v', vspan))
  expect(R('1 台').map((r) => r.length)).toEqual([1])
  expect(R('3 台（st-demo-01）').map((r) => r.length)).toEqual([3])
  expect(R('3 台（st-demo-01）')[0].map((q) => q.w)).toEqual([one, one, one])
  expect(R('4 台').map((r) => r.length)).toEqual([2, 2])
  expect(R('6 台').map((r) => r.length)).toEqual([3, 3])
  expect(R('6 台').flat().map((q) => q.w)).toEqual(Array(6).fill(tile))
  const r7 = R('7 台')
  expect(r7.map((r) => r.length)).toEqual([3, 3, 1])
  const g = layout2D(SITES['7 台'], 'v', vspan), v = g.nodes.get('v1')
  expect(r7[2][0].x).toBeCloseTo(v.x, 5)
  for (const l of g.links.filter((x) => /^c\d$/.test(x.a))) {
    const p = pathPts(l.d), A = g.nodes.get(l.a)
    expect(p[0], l.a).toEqual([A.x, A.y + 50])
    expect(p.at(-1)[0], l.a).toBeCloseTo(v.x, 5)
    expect(p.at(-1)[1], l.a).toBeCloseTo(v.y - 70, 5)
  }
})

test('vspan < 300：罐 / 冷干机 / 总管 / 联控柜的占位宽收到 vspan，节点标 narrow；= 300 时不标', () => {
  const g = layout2D(SITES['3 台（st-demo-01）'], 'v', 270)
  for (const id of ['v1', 'hdr', 'cc']) { expect(g.nodes.get(id).w, id).toBe(270); expect(g.nodes.get(id).narrow, id).toBe(true) }
  const p = layout2D(PAR, 'v', 270)
  expect(p.nodes.get('d1').w).toBe(270 - 24)   // 并联一列：两侧各留一条 12 宽的竖缝
})

// 组件：按容器内容宽量（ResizeObserver），画出来的卡片、名称行
const mountAt = async (layout, width, live = { devices: {} }) => {
  const RO = globalThis.ResizeObserver
  globalThis.ResizeObserver = class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width } }]) } disconnect() {} }
  try { w = mount(TwinProcess2D, { props: { layout, live } }); await flushPromises() } finally { globalThis.ResizeObserver = RO }
  return w
}
const comp = (id) => w.find(`.tw-node[data-id=${id}]`)
const cardW = (id) => +comp(id).find('rect.tw-tile').attributes('width')

test.each([[286, 76, 10, false], [301, 81, 10, false], [316, 86, 12, true]])('6 台空压机、内容宽 %i：卡片宽 %i、圆 r%i，功率字号不变；名称行只在一格 ≥ 92 时带位号；不横滑', async (cw, card, r, tag) => {
  await mountAt(SITES['6 台'], cw)
  expect(w.find('.tw2d-wrap').classes()).not.toContain('tw2d-scroll')
  expect(+w.find('svg.tw2d').attributes('viewBox').split(' ')[2]).toBe(cw)
  expect(cardW('c1')).toBe(card)
  expect(+comp('c1').find('circle').attributes('r')).toBe(r)
  expect(comp('c1').find('text.tw-val').classes()).not.toContain('big')
  expect(comp('c1').find('text.tw-tag').text()).toBe('1#')
  expect(comp('c1').find('.tw-chip-t').exists()).toBe(tag)
  expect(comp('c1').findAll('text.tw-st').length).toBe(1)   // 状态行还在
})

test('st-demo-01 文件里空压机没起名（手机上本来只写位号）：窄手机名称行照旧写位号「C-01」，不会空着', async () => {
  await mountAt(v1(DEMO1), 286)
  expect(comp('c1').find('text.tw-tag').text()).toBe('C-01')
  expect(comp('c1').find('.tw-chip-t').exists()).toBe(false)
})

test('3 台、内容宽 286（360 宽手机）：一格 90 < 92 → 窄版卡片 min(86, 90 − 6) = 84；内容宽 301：一格 95，照旧 86 宽、带位号', async () => {
  await mountAt(SITES['3 台（st-demo-01）'], 286)
  expect(cardW('c1')).toBe(84)
  expect(comp('c1').find('.tw-chip-t').exists()).toBe(false)
  w.unmount(); await mountAt(SITES['3 台（st-demo-01）'], 301)
  expect(cardW('c1')).toBe(86)
  expect(comp('c1').find('.tw-chip-t').text()).toBe('C-01')
})

const tankLive = { devices: { v1: { state: 'NORMAL', label: '压力正常', values: [{ key: 'p', label: '压力', unit: 'MPa(G)', value: 0.653, quality: 'GOOD', kind: 'measured' }] } } }
test('储气罐：窄手机名称去掉「· 2 m³」，读数旁的「实测」放不下就去掉；390 宽照旧', async () => {
  await mountAt(SITES['3 台（st-demo-01）'], 316, tankLive)
  expect(comp('v1').find('text.tw-tag').text()).toBe('湿罐 · 2 m³')
  expect(comp('v1').find('.tw-kb-t').exists()).toBe(true)
  w.unmount(); await mountAt(SITES['3 台（st-demo-01）'], 286, tankLive)
  expect(comp('v1').find('text.tw-tag').text()).toBe('湿罐')
  expect(comp('v1').find('.tw-kb-t').exists()).toBe(false)
  expect(comp('v1').find('text.tw-val').text()).toContain('0.653')
})

test('窄手机：放不下的状态字按宽度截断（…），不缩字号；名称 + 位号一行放不下时不写位号（不挪去挤状态行）', async () => {
  const live = { devices: { d1: { state: 'NO_POINT', label: '无测点', values: [] }, d2: { state: 'NO_POINT', label: '无测点', values: [] } } }
  await mountAt(PAR, 286, live)
  for (const id of ['d1', 'd2']) {
    expect(comp(id).find('.tw-chip-t').exists(), id).toBe(false)
    expect(comp(id).find('text.tw-st').text(), id).toBe('无测点')
  }
  // 截断：只在窄手机上，按 11px 量；截完的字不超过给的宽度
  const lay = PAR
  const long = { devices: { d1: { state: 'UNKNOWN', label: '现场就地手动控制中请勿远程操作', values: [] } } }
  w.unmount(); await mountAt(lay, 286, long)
  const st = comp('d1').find('text.tw-st').text()
  expect(st.endsWith('…')).toBe(true)
  const n = layout2D(lay, 'v', 270).nodes.get('d1')
  expect(tw(st, 11) + 12).toBeLessThanOrEqual(n.w / 2 - 32 - 16)
})

test('处理段压降（竖排小图标行）：整行放不下时先去掉「（两端实测差）」，警示还在，不出图（390 宽带警示时以前就超出图宽）；放得下照旧', async () => {
  const drop = (warn) => ({ devices: {}, summary: { treatment_drop: { from: 'v1', to: 'hdr', value: 0.061, warn, threshold: 0.05 } } })
  for (const cw of [316, 301, 286]) {
    await mountAt(SITES['3 台（st-demo-01）'], cw, drop(true))
    expect(w.find('text.tw-drop-t').text(), cw).toBe('压降 0.061 MPa · ⚠ 滤芯可能堵塞')
    const t = w.find('text.tw-drop-t'), x = +t.attributes('x')
    expect(x + tw('压降 0.061 MPa · ⚠ 滤芯可能堵塞'), cw).toBeLessThanOrEqual(cw - 8)
    w.unmount(); await mountAt(SITES['3 台（st-demo-01）'], cw, drop(false))
    expect(w.find('text.tw-drop-t').text(), cw).toBe('压降 0.061 MPa（两端实测差）')
    w.unmount(); w = null
  }
})

// #142 遗留（Opus 第 2 轮细节 1）：竖排快照里原来没有处理段压降行（带压降的 live 走的是 all 站形，不出小图标行）。
// st-demo-01 竖排 + treatment_drop（v1 → 总管，带警示），360 / 375 / 390 三档各钉一张整段 SVG：压降行在哪一行、基线（r.y + 32）、
// 截断后的文字都在里面。带警示时这三档都放不下整行，都是去掉「（两端实测差）」、留着警示的那种；放得下整行的情况见上一条测试
const svgOf = (wr) => wr.find('svg.tw2d').element.outerHTML.replace(/<!--[\s\S]*?-->/g, '').replace(/></g, '>\n<')
test.each(PHONES)('st-demo-01 竖排带压降警示（%i 宽）：整段 SVG 和快照相同，压降行在处理段小图标行、带警示', async (phone, cw) => {
  await mountAt(v1(DEMO1), cw, { devices: {}, summary: { treatment_drop: { from: 'v1', to: 'hdr', value: 0.061, warn: true, threshold: 0.05 } } })
  const t = w.find('text.tw-drop-t')
  expect(t.exists()).toBe(true)
  expect(t.classes()).toContain('tw-drop-warn')
  expect(t.text()).toContain('⚠')
  await expect(svgOf(w)).toMatchFileSnapshot(`__snapshots__/twin-narrow/st-demo-01-v-drop-${phone}.html`)
})
