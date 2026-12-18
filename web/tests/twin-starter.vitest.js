// 孪生图编辑器「按冷站模板生成」（starter.js、StarterDialog.vue、TwinEditor.vue 的按钮）。
// 生成结果经后端 apply + compile_site 的检查在共用样例「计划 16 …」里（tests/test_twin_editor_cases.py）；
// 改了摆位或连法：UPDATE_TWIN_STARTER=1 跑本文件重写那条样例的改动层，再按 test_twin_editor_cases.py 开头的说明重写 expect。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => (api[k] || (async () => ({ items: [] })))(...a) }) }))
const toasts = vi.hoisted(() => [])
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast: Object.assign((m) => toasts.push(m), { success: (m) => toasts.push(m), error: (m) => toasts.push(m), dismiss() {} }) }))
import { me } from '../src/admin/me.js'
import { OVERLAY_SCHEMA, emptyOverlay, applyOverlay, connectPipe } from '../src/admin/twin-editor/model.js'
import { freeze2D } from '../src/twin/state.js'
import { routes2D } from '../src/twin/ports.js'
import TwinSchematic2D from '../src/components/twin/TwinSchematic2D.vue'
import { isCold } from '../src/admin/twin-editor/library.js'
import { areasOf } from '../src/twin/marks.js'
import { buildStarter, guessRoles, loopOf, starterState } from '../src/admin/twin-editor/starter.js'
import '../src/admin/views/TwinEditor.vue'
import Canvas from '../src/admin/twin-editor/Canvas.vue'

const path = (p) => resolve(__dirname, p), read = (p) => JSON.parse(readFileSync(path(p), 'utf8'))
const CASES = '../../tests/fixtures/twin_editor_cases.json', FX = read(CASES), BASE = FX.stations['st-chiller-01'], CONF = read('../../config/twin/st-chiller-01.json')
const CASE = '计划 16 冷站：按模板生成（补分集水器、末端、母管，两个环路连好，两个区域框）'
const freezeAll = (o) => { if (o && typeof o === 'object') { Object.freeze(o); Object.values(o).forEach(freezeAll) } return o }
const T = { chiller: 'chiller.screw', pump: 'pump.vsd', tower: 'tower.crossflow', meter: 'flowmeter.emf' }
const dev = (id, type, name) => ({ id, name, template: T[type], type: type === 'meter' ? 'flowmeter' : type })
const list = (n, type, id, name) => Array.from({ length: n }, (_, i) => dev(`${id}${i + 1}`, type, `${i + 1}# ${name}`))
/** 一个只有设备的冷站：ch 冷机、chw 冷冻泵、cw 冷却泵、ct 塔 */
const site = (ch, chw, cw, ct, more = []) => ({ devices: [...list(ch, 'chiller', 'ch', '冷水机组'), ...list(chw, 'pump', 'chwp', '冷冻水泵'), ...list(cw, 'pump', 'cwp', '冷却水泵'), ...list(ct, 'tower', 'ct', '冷却塔'), ...more], links: [], topology: { pipes: [] } })
const gen = (layout, opt = {}) => { let n = 0; return buildStarter(emptyOverlay(), { auto: layout, layout, freeze: () => freeze2D(layout) }, { roles: guessRoles(layout), newId: () => `m-st16${String(++n).padStart(4, '0')}`, ...opt }) }
const names = (r) => (r.overlay.assets?.add || []).map((a) => a.name)
/** 管道端点，图元用名称代替随机 id */
const ends = (r) => { const by = new Map(r.overlay.assets.add.map((a) => [a.id, a.name])); return r.overlay.topology.pipes.map((p) => [p.from, p.to].map((e) => { const [d, q] = e.split(':'); return `${by.get(d) || d}:${q}` }).join(' → ') + ` ${p.medium}`).sort() }

describe('生成（starter.js）', () => {
  test('st-chiller-01 的设备：水泵全部靠名称认出来；管道和手画那份一样，只少旁通', () => {
    const roles = guessRoles(BASE); expect(roles).toEqual({ 'chwp-1': 'chw', 'chwp-2': 'chw', 'cwp-1': 'cw', 'cwp-2': 'cw' })
    const input = freezeAll(structuredClone(BASE)), r = gen(input)   // 入参不改
    const want = new Map(CONF.assets.map((a) => [a.id, a.device || (a.template === 'zone.ahu' ? '空调末端' : a.name)]))
    const conf = CONF.topology.pipes.filter((p) => p.from !== 'sh:bp').map((p) => [p.from, p.to].map((e) => { const [d, q] = e.split(':'); return `${want.get(d)}:${q}` }).join(' → ') + ` ${p.medium}`).sort()
    expect(conf).toHaveLength(CONF.topology.pipes.length - 1); expect(ends(r)).toEqual(conf); expect([r.piped, r.skipped, r.notes]).toEqual([21, [], []])
    // 分集水器只留接了的口：不然每个空口报一条「没有连接」
    const ports = Object.fromEntries(r.overlay.assets.add.map((a) => [a.name, a.ports])); expect(ports).toMatchObject({ 分水器: ['in1', 'in2', 'out1'], 集水器: ['in1', 'out1', 'out2'], 冷却水回水母管: ['in1', 'in2', 'out1'] }); expect(ports.空调末端).toBeUndefined()
  })
  test('和共用样例里的改动层一样（后端按它算 expect）', () => {
    const got = gen(BASE).overlay
    if (process.env.UPDATE_TWIN_STARTER) { const c = FX.cases.find((x) => x.name === CASE); if (c) c.overlay = got; else FX.cases.push({ name: CASE, station: 'st-chiller-01', overlay: got }); writeFileSync(path(CASES), JSON.stringify(FX)) }
    expect(FX.cases.find((c) => c.name === CASE)?.overlay).toEqual(got)
  })
  test('各种台数的结果写进夹具，后端逐个 apply + compile_site（tests/test_twin_editor_cases.py）', () => {
    const F = path('../../tests/fixtures/twin_starter_sites.json'), now = [[1, 1, 1, 1], [2, 3, 3, 2], [4, 4, 4, 4], [1, 4, 4, 4], [5, 2, 2, 2], [1, 0, 0, 0], [2, 1, 0, 2], [3, 0, 2, 1]].map((n) => {
      const L = site(...n, [dev('fm1', 'meter', '冷冻水总管流量计'), dev('fm2', 'meter', '冷却水总管流量计')]); return { name: `${n[0]} 机 ${n[1]} 冷冻泵 ${n[2]} 冷却泵 ${n[3]} 塔`, devices: L.devices.map(({ id, name, type }) => ({ id, name, type: type === 'flowmeter' ? 'meter' : type })), overlay: gen(L).overlay } })
    if (process.env.UPDATE_TWIN_STARTER) writeFileSync(F, `[\n${now.map((x) => JSON.stringify(x)).join(',\n')}\n]\n`)
    expect(read(F)).toEqual(now)
  })
  test('1–5 台冷机、0–5 台泵和塔、有没有流量计、全选「不连」：没有悬空管、重复 id、一口两管；设备不重叠、不出图', () => {
    const bad = [], chk = (tag, L, r) => {
      const ids = new Set([...L.devices, ...(r.overlay.assets.add || [])].map((d) => d.id)), ps = r.overlay.topology.pipes, es = ps.flatMap((p) => [p.from, p.to]), O = applyOverlay(L, r.overlay), N = O.view2d.nodes, [W, H] = O.view2d.size, at = Object.entries(N)
      if (ids.size !== L.devices.length + r.added || new Set(ps.map((p) => p.id)).size !== ps.length) bad.push(`${tag} 重复 id`)
      if (es.some((e) => !ids.has(e.split(':')[0])) || O.topology.pipes.length !== ps.length) bad.push(`${tag} 悬空管`)
      if (new Set(es).size !== es.length) bad.push(`${tag} 一个口两根管`)
      if (at.length !== ids.size || at.some(([, p]) => p[0] < 100 || p[1] < 40 || p[0] > W - 60 || p[1] > H - 40)) bad.push(`${tag} 出图`)
      const key = new Map(); for (const [id, p] of at) { for (const [o, q] of key) if (Math.abs(p[0] - q[0]) < 200 && Math.abs(p[1] - q[1]) < 100) bad.push(`${tag} ${o} 压 ${id}`); key.set(id, p) }
    }
    const M = [dev('f1', 'meter', '冷冻水流量计'), dev('f2', 'meter', '冷却水流量计'), dev('f3', 'meter', '补水流量计')]
    for (let a = 1; a <= 5; a++) for (let b = 0; b <= 5; b++) for (let c = 0; c <= 5; c++) for (let d = 0; d <= 5; d++) { const L = site(a, b, c, d, (a + b + c + d) % 2 ? M : []); chk(`${a}/${b}/${c}/${d}`, L, gen(L)) }
    const L = site(2, 2, 2, 2, M); chk('全不连', L, gen(L, { roles: Object.fromEntries(L.devices.filter((x) => x.type === 'pump').map((x) => [x.id, 'none'])) }))
    expect(bad).toEqual([])
  })
  test('冷冻水和冷却水的管子不叠在一条线上（接头处 30 px 以内的短截不算）；没有流量计时回水从最上 / 最下绕回来，不穿过图中间', () => {
    const seg = (r) => r.pts.slice(1).map((q, i) => [r.pts[i], q]), cw = (m) => m.startsWith('cw'), bad = []
    for (let a = 1; a <= 4; a++) for (let b = 1; b <= 4; b++) for (let c = 1; c <= 4; c++) for (let d = 1; d <= 4; d++) {
      const L = site(a, b, c, d), O = applyOverlay(L, gen(L).overlay), RR = routes2D(O), R = RR.map((r) => [cw(r.p.medium), seg(r)]), ys = Object.values(O.view2d.nodes).map((p) => p[1]), ends = [['空调末端', 1], [a > 1 ? '冷却水回水母管' : '1# 冷水机组', 0]]
      for (const [n, low] of ends) { const id = O.devices.find((x) => x.name === n).id, y = RR.find((r) => r.p.a[0] === id && (low || r.p.medium === 'cw_r')).pts.map((p) => p[1]); if (low ? Math.max(...y) <= Math.max(...ys) : Math.min(...y) >= Math.min(...ys)) bad.push(`${a}/${b}/${c}/${d} ${n} 回水没绕开`); if (low && Math.max(...y) + 60 > O.view2d.size[1]) bad.push(`${a}/${b}/${c}/${d} 最下面那根回水贴着图边`) }
      for (const [k, s] of R.filter((x) => x[0])) for (const [, t] of R.filter((x) => !x[0])) for (const [p, q] of s) for (const [u, v] of t) for (const i of [0, 1])
        if (p[i] === q[i] && u[i] === v[i] && Math.abs(p[i] - u[i]) < 8 && Math.min(Math.max(p[1 - i], q[1 - i]), Math.max(u[1 - i], v[1 - i])) - Math.max(Math.min(p[1 - i], q[1 - i]), Math.min(u[1 - i], v[1 - i])) > 32) bad.push(`${a}/${b}/${c}/${d} ${i ? 'y' : 'x'}=${p[i]} ${JSON.stringify([p, q, u, v])}`)
    }
    expect([...new Set(bad)]).toEqual([])
  })
  test('草稿里改过名、隐藏过设备、画过文字和区域框、写过标题、挪过位置：除了位置都留着，隐藏的不回来、不接管', () => {
    const ov = freezeAll({ schema: OVERLAY_SCHEMA, title: '我的冷站', assets: { hide: ['chwp2'], patch: { ch1: { name: '大机' } } }, bindings: { ct1: { t_out: null } },
      views: { '2d': { nodes: { ch1: [900, 900], chwp1: [100, 800, 90] }, notes: [{ at: [50, 60], text: '检修中' }], areas: [{ rect: [0, 0, 300, 200], label: '机房' }] } } })
    const base = site(2, 2, 2, 2), L = applyOverlay(base, ov); expect(L.devices.some((d) => d.id === 'chwp2')).toBe(false)
    let n = 0; const r = buildStarter(ov, { auto: base, layout: L, freeze: () => freeze2D(base) }, { roles: guessRoles(L), newId: () => `m-x${++n}` }), o = r.overlay, A = applyOverlay(base, o)
    expect([o.title, o.assets.hide, o.assets.patch, o.bindings, o.views['2d'].notes]).toEqual([ov.title, ov.assets.hide, ov.assets.patch, ov.bindings, ov.views['2d'].notes])
    expect(o.views['2d'].areas.map((x) => x.label)).toEqual(['机房', '冷却塔']); expect(o.views['2d'].areas[0].rect).toEqual([0, 0, 300, 200])   // 已经有同名的区域框：用他画的，不再加一个
    expect(A.devices.some((d) => d.id === 'chwp2')).toBe(false); expect(o.topology.pipes.some((p) => /chwp2/.test(p.from + p.to))).toBe(false); expect(A.devices.find((d) => d.id === 'ch1').name).toBe('大机'); expect(o.views['2d'].nodes.ch1).not.toEqual([900, 900]); expect(o.views['2d'].nodes.chwp1).toHaveLength(2)   // 泵转过的朝向清掉：管子左进右出
    expect(names(r)).toContain('冷冻泵出口母管')   // 剩 1 台冷冻泵接 2 台冷机
  })
  test('两个区域框；设备互不重叠，框住该框的；图幅装得下', () => {
    const r = gen(BASE), L = applyOverlay(BASE, r.overlay), N = L.view2d.nodes, areas = areasOf(L.view2d).map((x) => x.m)
    expect(areas.map((a) => a.label)).toEqual(['冷却塔', '机房'])
    const inBox = (label) => { const [x, y, w, hh] = areas.find((a) => a.label === label).rect; return Object.entries(N).filter(([, p]) => p[0] >= x && p[0] <= x + w && p[1] >= y && p[1] <= y + hh).map(([id]) => L.devices.find((d) => d.id === id)?.name || id) }
    expect(inBox('冷却塔').sort()).toEqual(['CT-1 冷却塔', 'CT-2 冷却塔', '塔进水分配管'].sort())
    for (const n of ['CH-1 螺杆冷水机组', 'CHWP-2 冷冻水泵', '分水器', '集水器']) expect(inBox('机房')).toContain(n)
    expect(inBox('机房')).not.toContain('空调末端')
    const ps = Object.values(N); ps.forEach((p, i) => ps.slice(i + 1).forEach((q) => expect(Math.abs(p[0] - q[0]) >= 200 || Math.abs(p[1] - q[1]) >= 100, `${p} / ${q}`).toBe(true)))
    ps.forEach((p) => { expect(p[0]).toBeLessThan(L.view2d.size[0]); expect(p[1]).toBeLessThan(L.view2d.size[1]) })
    expect(Object.keys(N)).toHaveLength(L.devices.length)   // 温湿度、电表这些没连管的也摆了
  })
  test('1 机 1 泵 1 塔：没有任何母管，分水器、集水器、末端照出', () => {
    const r = gen(site(1, 1, 1, 1)); expect(names(r)).toEqual(['集水器', '分水器', '空调末端'])
    expect(ends(r)).toEqual(['ch1:condOut → ct1:in cw_r', 'ch1:evapOut → 分水器:in1 chw_s', 'chwp1:discharge → ch1:evapIn chw_r', 'ct1:out → cwp1:suction cw_s', 'cwp1:discharge → ch1:condIn cw_s', '分水器:out1 → 空调末端:in chw_s', '空调末端:out → 集水器:in1 chw_r', '集水器:out1 → chwp1:suction chw_r'].sort())
  })
  test('3 泵 2 冷机：冷冻泵、冷却泵出口各经过一根母管', () => {
    const r = gen(site(2, 3, 3, 2)), e = ends(r); expect(names(r)).toEqual(expect.arrayContaining(['冷冻泵出口母管', '冷却泵出口母管']))
    for (const [m, p, c] of [['冷冻泵出口母管', 'chwp', 'evapIn'], ['冷却泵出口母管', 'cwp', 'condIn']]) { for (const i of [1, 2, 3]) expect(e.some((x) => x.startsWith(`${p}${i}:discharge → ${m}:in${i} `))).toBe(true); for (const i of [1, 2]) expect(e.some((x) => x.startsWith(`${m}:out${i} → ch${i}:${c} `))).toBe(true) }
  })
  test('5 台冷机：只摆不连，说清每个环路几根没连；只有冷却泵超了时冷冻水照连', () => {
    const r = gen(site(5, 2, 2, 2)); expect(r.piped).toBe(0); expect(r.overlay.topology.pipes).toEqual([]); expect(r.skipped.map((s) => s.loop)).toEqual(['冷冻水', '冷却水']); r.skipped.forEach((s) => expect(s.n).toBeGreaterThan(5))
    expect(Object.keys(r.overlay.views['2d'].nodes)).toEqual(expect.arrayContaining(['ch5', 'chwp2', 'cwp2', 'ct2']))
    expect(r.overlay.assets.add.every((a) => !a.ports)).toBe(true)
    const q = gen(site(2, 2, 5, 2)); expect(q.skipped.map((s) => s.loop)).toEqual(['冷却水']); expect(q.overlay.topology.pipes.every((p) => p.medium.startsWith('chw'))).toBe(true)
  })
  test('每个口最多一根管；缺塔、缺泵、两台流量计：能连的连，连不了的说明', () => {
    for (const s of [[1, 1, 1, 1], [2, 3, 3, 2], [3, 2, 4, 1], [4, 4, 4, 4], [2, 1, 1, 2], [1, 2, 2, 3]]) { const u = gen(site(...s)).overlay.topology.pipes.flatMap((p) => [p.from, p.to]); expect(new Set(u).size, s.join()).toBe(u.length) }
    const a = gen(site(1, 0, 0, 0)); expect(a.notes).toEqual(['没有冷冻泵，集水器直接接到冷机', '图上没有冷却塔，冷却水没连'])
    const b = gen(site(1, 1, 0, 1)); expect(b.notes).toEqual(['没有冷却泵，冷却塔直接接到冷机']); expect(ends(b)).toContain('ct1:out → ch1:condIn cw_s')
    const c = gen(site(1, 1, 1, 1, [dev('f1', 'meter', '1# 冷冻水流量计'), dev('f2', 'meter', '2# 冷冻水流量计'), dev('f3', 'meter', '补水流量计')])); expect(c.notes).toEqual(['名称里看不出环路的流量计没连：补水流量计', '冷冻水有 2 台流量计，不知道哪台在总管上，没连']); expect(ends(c).some((x) => /f[123]:/.test(x))).toBe(false)
  })
  test('选了「不连」的泵不接管；温度只在全站恰好一个同名测点时才绑', () => {
    const L = site(1, 2, 1, 1), r = gen(L, { roles: { ...guessRoles(L), chwp2: 'none' } }); expect(ends(r).some((x) => x.includes('chwp2'))).toBe(false); expect(r.overlay.views['2d'].nodes.chwp2).toBeTruthy()
    const pt = (ref) => ({ ref, key: ref.split(':')[1] }), id = (x, n) => x.overlay.assets.add.find((a) => a.name === n).id
    const one = gen(L, { points: ['ai:chw_supply_c', 'ai:dp_kpa', 'ai:chw_return_c', 'ch1:chw_return_c'].map(pt) })
    expect(one.overlay.bindings).toEqual({ [id(one, '分水器')]: { t: 'ai:chw_supply_c', dp: 'ai:dp_kpa' } })   // 回水温度有两个：留空让人绑
  })
  test('生成以后手工接旁通：收窄掉的口自己加回来', () => {
    const r = gen(BASE), id = (n) => r.overlay.assets.add.find((a) => a.name === n).id, o = connectPipe(r.overlay, applyOverlay(BASE, r.overlay), { id: 'p-bp', from: { id: id('分水器'), port: 'bp' }, to: { id: id('集水器'), port: 'bp' }, medium: 'chw_s' }, {})
    expect(o.topology.pipes).toHaveLength(22); expect(o.assets.add.find((a) => a.name === '分水器').ports).toEqual(['in1', 'in2', 'out1', 'bp'])
  })
  test('认环路：名称、位号、编码都看；两样都像或都不像就不认', () => {
    for (const [d, w] of [[{ name: 'CHWP-1' }, 'chw'], [{ name: 'CWP-1' }, 'cw'], [{ name: '1# 冷却水泵' }, 'cw'], [{ name: '循环泵', tag: 'CHWP-03' }, 'chw'], [{ name: '循环泵', id: 'p1' }, ''], [{ name: '冷冻 / 冷却共用泵' }, '']]) expect(loopOf(d), JSON.stringify(d)).toBe(w)
  })
  test('只有水泵不算冷站（空压站也有冷却水泵）', () => { expect(isCold({ devices: [{ type: 'compressor' }, { type: 'pump' }] })).toBe(false); for (const type of ['chiller', 'tower', 'water_header', 'zone']) expect(isCold({ devices: [{ type }] })).toBe(true) })
  test('手画管道的图里，泵横着字写上面，竖着（朝向 90 / 270）照旧写左边', () => {
    const r = gen(BASE), at = (rot) => { const L = applyOverlay(BASE, r.overlay); L.view2d.nodes['cwp-1'] = [...L.view2d.nodes['cwp-1'].slice(0, 2), rot]; const w = mount(TwinSchematic2D, { props: { layout: L, live: null } }), a = w.find('.tw-node[data-id="cwp-1"] .tw-tag').attributes('text-anchor'); w.unmount(); return a }
    expect([0, 90, 180, -90].map(at)).toEqual(['middle', 'end', 'middle', 'end'])
  })
  test('按钮：有冷机才出；有管道或手加过图元就不能点', () => {
    const L = site(1, 1, 1, 1); expect(starterState(site(0, 1, 1, 1), emptyOverlay()).show).toBe(false); expect(starterState(L, emptyOverlay())).toMatchObject({ show: true, ok: true, why: '' })
    for (const [l, o] of [[{ ...L, topology: { pipes: [{ id: 'x' }] } }, emptyOverlay()], [L, gen(L).overlay], [L, { schema: OVERLAY_SCHEMA, assets: { add: [{ id: 'm-1', template: 'zone.ahu', name: '末端' }] } }], [{ ...L, devices: [...L.devices, { id: 'sh', type: 'water_header', template: 'header.water' }] }, emptyOverlay()]]) expect(starterState(l, o)).toMatchObject({ show: true, ok: false, why: '图上已经有管道或手加的图元，先撤销或清掉再生成' })
  })
})

describe('编辑器里生成', () => {
  const settle = async () => { for (let i = 0; i < 10; i++) { await flushPromises(); await nextTick() } }
  const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`), click = async (e) => { (typeof e === 'string' ? $(e) : e).click(); await settle() }
  const mounted = [], anim = Element.prototype.animate
  beforeEach(() => { toasts.length = 0; Element.prototype.animate = undefined; vi.stubGlobal('ResizeObserver', class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width: 1100, height: 700 } }]) } disconnect() {} })
    const m = new Map(); vi.stubGlobal('localStorage', { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k), clear: () => m.clear() }) })
  afterEach(() => { vi.unstubAllGlobals(); Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; for (const k of Object.keys(api)) delete api[k] })
  async function open(layout, { draft = null, phone = false } = {}) {
    window.matchMedia = (q) => ({ matches: phone && q.includes('max-width'), media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
    me.value = fixtureMe('platform_admin')
    Object.assign(api, { project: async () => ({ id: 21, code: 'st-21', name: '一号冷站', tenant: { id: 1, name: '华东精密' } }), twin: async () => ({ station_id: 21, source: 'auto', published: null, draft_rev: 0, draft: null, can_edit: true, issues: {}, devices: {} }),
      twinLive: async () => ({ devices: {} }), twinExport: async () => ({ schema: OVERLAY_SCHEMA }), twinDraft: async () => (draft ? { draft_rev: 3, mode: 'overlay', content: draft } : { draft_rev: 0, mode: null, content: null }), twinPreview: async () => ({ layout: structuredClone(layout), issues: [] }),
      twinSaveDraft: vi.fn(async (sid, rev) => ({ draft_rev: rev + 1, at: '2026-12-10T06:32:00Z' })), twinLibrary: async () => ({ templates: null, points: [] }) })
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }] })
    router.push('/projects/21/twin'); await router.isReady(); const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle(); return w.findComponent(Canvas)
  }
  test('认不出的泵没选不能生成；生成一步到位，再点不了；撤销一步回到生成前', async () => {
    const L = site(1, 1, 1, 1); L.devices.find((d) => d.id === 'cwp1').name = '循环泵'; L.devices.find((d) => d.id === 'cwp1').id = 'p9'
    const cv = await open(L), before = cv.props('layout').devices.length; await click('twin-starter-btn')
    expect($('twin-starter-ok').disabled).toBe(true); expect($('twin-starter-left').textContent).toBe('还有 1 台没选'); expect($('twin-starter-p9').textContent).toContain('名称里看不出，请选')
    expect($('twin-starter-chwp1').querySelector('[data-role=chw]').getAttribute('aria-checked')).toBe('true')
    await click($('twin-starter-p9').querySelector('[data-role=cw]')); expect($('twin-starter-ok').disabled).toBe(false); await click('twin-starter-ok')
    expect($('twin-starter')?.dataset.state).not.toBe('open'); expect(cv.props('layout').topology.pipes).toHaveLength(8); expect(cv.props('layout').devices).toHaveLength(before + 3); expect(toasts.at(-1)).toContain('补了 3 个图元，连了 8 根管道')
    expect($('twin-starter-btn').disabled).toBe(true); expect(document.getElementById('twin-starter-why').textContent).toContain('先撤销或清掉再生成')
    const tag = [...document.querySelectorAll('.tw-node[data-id=p9] .tw-tag')].at(-1); expect(tag.getAttribute('text-anchor')).toBe('middle')   // 管道横着穿过泵：位号写在上面，不压在管道上
    await click('twin-undo'); expect(document.querySelector('.tw-node[data-id=p9] .tw-tag').getAttribute('text-anchor')).toBe('end'); expect(cv.props('layout').topology.pipes).toEqual([]); expect(cv.props('layout').devices).toHaveLength(before); expect($('twin-undo').disabled).toBe(true); expect($('twin-starter-btn').disabled).toBe(false)
  })
  test('有草稿时生成再撤销一步：和生成前那份草稿一模一样', async () => {
    const draft = { schema: OVERLAY_SCHEMA, title: '我的冷站', assets: { hide: ['chwp2'], patch: { ch1: { name: '大机' } } }, views: { '2d': { notes: [{ at: [50, 60], text: '检修中' }], areas: [{ rect: [0, 0, 300, 200], label: '办公室' }] } } }
    const cv = await open(site(2, 2, 2, 2), { draft: structuredClone(draft) }), was = JSON.stringify(cv.props('layout')); await click('twin-starter-btn'); expect($('twin-starter-chwp2')).toBe(null); await click('twin-starter-ok')
    await click('twin-save'); const saved = api.twinSaveDraft.mock.calls.at(-1)[2]; expect(saved).toMatchObject({ title: '我的冷站', assets: { hide: ['chwp2'] } }); expect(saved.topology.pipes.length).toBeGreaterThan(10)
    await click('twin-undo'); expect(JSON.stringify(cv.props('layout'))).toBe(was); await click('twin-save'); expect(api.twinSaveDraft.mock.calls.at(-1)[2]).toEqual(draft)
  })
  test('1 机 1 塔：生成后冷却水回水从最上面绕，不弹「拐点保不住」；撤销后手工画第一根管照常先问', async () => {
    const cv = await open(site(1, 1, 1, 1)); await click('twin-starter-btn'); await click('twin-starter-ok')
    const l = cv.props('layout'), p = l.topology.pipes.find((x) => x.medium === 'cw_r'), ys = Object.values(l.view2d.nodes).map((q) => q[1]); expect(toasts.some((t) => t.includes('拐点保不住'))).toBe(false)
    expect(p && l.view2d.pipes?.[p.id]).toBeTruthy(); expect(Math.min(...l.view2d.pipes[p.id].map((q) => q[1]))).toBeLessThan(Math.min(...ys))
    await click('twin-undo'); cv.vm.$emit('connect', { from: { id: 'chwp1', port: 'discharge' }, to: { id: 'ch1', port: 'evapIn' } }); await settle()
    expect(document.body.textContent).toContain('管道改成你来管？'); expect(cv.props('layout').topology.pipes).toEqual([])
  })
  test('手机只能看：有冷机也没有生成按钮', async () => {
    await open(site(1, 1, 1, 1), { phone: true }); expect($('twin-editor-gate').textContent).toContain('请在电脑上编辑'); expect($('twin-starter-btn')).toBe(null); expect(document.body.textContent).not.toContain('按冷站模板生成')
  })
  test('5 台冷机：确认框先说只摆不连，生成后报没连几根；没有冷机的图不出按钮', async () => {
    await open(site(5, 2, 2, 2)); await click('twin-starter-btn'); expect($('twin-starter-over').textContent).toContain('冷水机组 5 台'); await click('twin-starter-ok'); expect(toasts.at(-1)).toMatch(/冷冻水 \d+ 根没连，超过 4 台请手工连/)
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; await open(site(0, 1, 1, 1)); expect($('twin-starter-btn')).toBe(null)
  })
})
