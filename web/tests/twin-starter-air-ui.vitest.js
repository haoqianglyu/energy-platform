// 按空压站模板生成的向导（StarterAirDialog.vue）和编辑器里的按钮（规划 G2b）
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => (api[k] || (async () => ({ items: [] })))(...a) }) }))
const toasts = vi.hoisted(() => [])
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast: Object.assign((m) => toasts.push(m), { success: (m) => toasts.push(m), error: (m) => toasts.push(m), dismiss() {} }) }))
import { me } from '../src/admin/me.js'
import { OVERLAY_SCHEMA, renameNode, moveNode } from '../src/admin/twin-editor/model.js'
import { airGuess, airPrefill, airLost, airIds, buildAir, guessedMeters, mergeAi, airReview } from '../src/admin/twin-editor/starter-air.js'
import { freeze2D } from '../src/twin/state.js'
import { reviewList, confirmReview, dropReview, tidyReview, asSeen, pruneReview, withGuesses, parseKey } from '../src/admin/twin-editor/review.js'
import '../src/admin/views/TwinEditor.vue'
import Canvas from '../src/admin/twin-editor/Canvas.vue'

const B = JSON.parse(readFileSync(resolve(__dirname, '../../tests/fixtures/twin_starter_air_bases.json'), 'utf8')), FULL = B['4 台带后处理'].layout, FOUR = B['4 台'].layout
const answer = { dryers: [{ kind: 'refrigerated' }], bypass: false, dry: true }

describe('预填', () => {
  test('干燥机按名称猜种类、带把握和理由；电表、流量计不算；出口按流量计名称', () => {
    const g = airGuess(FULL)
    expect(g.dryers).toMatchObject([{ id: 'ad-1', kind: 'refrigerated', conf: 'mid' }, { id: 'ad-2', kind: 'adsorption', conf: 'mid', why: '名称里有「吸干」' }])
    expect(g.outlets.map((o) => [o.name, o.meter, o.conf])).toEqual([['A 车间', 'fm-a', 'high'], ['B 车间', 'fm-b', 'high']])
    const l = { devices: [{ id: 'x', device: 'x', type: 'sensor', template: 'generic.card', name: '干燥机' }, { id: 'y', device: 'y', type: 'sensor', template: 'generic.card', name: '干燥机露点仪' }, { id: 'z', device: 'z', type: 'sensor', template: 'flowmeter.emf', name: '总管流量计' }] }
    expect(airGuess(l)).toMatchObject({ dryers: [{ id: 'x', conf: 'low' }], outlets: [], mainMeter: 'z' })
  })
  test('第一次：旁通、干罐留空；生成过：带上次的答案', () => {
    expect(airPrefill(FULL, null)).toMatchObject({ again: false, params: { wet: true, bypass: null, dry: null, dryers: [{ id: 'ad-1' }, { id: 'ad-2' }], outlets: [{ name: 'A 车间', meter: 'fm-a' }, { name: 'B 车间' }] } })
    expect(airPrefill(FULL, { template: 'air', params: { ...answer, pre: 2 } })).toMatchObject({ again: true, params: { pre: 2, dry: true } })
  })
  test('会丢掉的手工改动：同样的答案每次生成一样，所以只列人手改的', () => {
    const gen = () => buildAir({ layout: FOUR, auto: FOUR }, answer, { newId: airIds() }).overlay, was = gen()
    const db = (x) => (Array.isArray(x) ? x.map(db) : x && typeof x === 'object' ? Object.fromEntries(Object.entries(x).reverse().map(([k, v]) => [k, db(v)])) : x)
    expect(airLost(db(gen()), was)).toEqual([])   // 存进库再读回来键的顺序变了，不算改过
    expect(airLost(gen(), was)).toEqual([]); expect(airLost({ schema: OVERLAY_SCHEMA }, null)).toEqual([])
    const ctx = { auto: FOUR, layout: FOUR, freeze: () => freeze2D(FOUR) }, now = moveNode(renameNode(gen(), 'c1', { name: '大机' }, ctx), 'c2', [500, 500], ctx)
    now.topology.pipes.pop(); now.title = '我的图'
    expect(airLost(now, was)).toEqual(['手工摆的位置', '改名称、模板、压力带 1 处', '改管道 1 根', '标题'])
  })
})

describe('review.js', () => {
  const ov = { schema: OVERLAY_SCHEMA, assets: { add: [{ id: 'v1', template: 'tank.vertical', name: '湿罐' }, { id: 'd.1', template: 'dryer.adsorption', name: '吸干机' }] }, topology: { pipes_mode: 'manual', pipes: [{ id: 'p1', from: 'v1:out', to: 'd.1:in' }] },
    review: { 'pipe:p1': { src: 'rule', conf: 'chosen' }, 'bind:v1.p': { src: 'rule', conf: 'mid', ref: 'ai:x' }, 'asset:d.1': { src: 'ai', conf: 'low' }, 'bind:gone.p': { ref: 'a:b' }, junk: 1 } }
  const lay = { devices: [{ id: 'v1', name: '湿罐' }, { id: 'd.1', name: '吸干机' }], topology: { pipes: [{ id: 'p1' }] } }
  test('键的写法；清单按绑定、图元、管道排，图上没有的、认不出的不列', () => {
    expect(parseKey('bind:d.1.dew_c')).toEqual({ kind: 'bind', id: 'd.1', key: 'dew_c' }); expect(parseKey('x')).toBe(null); expect(parseKey('bind:x')).toBe(null)
    expect(reviewList(ov, lay).map((r) => [r.n, r.k])).toEqual([[1, 'bind:v1.p'], [2, 'asset:d.1'], [3, 'pipe:p1']]); expect(reviewList(null, lay)).toEqual([])
  })
  test('叠到画面上的不改原稿；人绑过的（包括解除）不盖', () => {
    expect(withGuesses(ov).bindings.v1.p).toBe('ai:x'); expect(ov.bindings).toBeUndefined()
    expect(withGuesses({ ...ov, bindings: { v1: { p: null } } }).bindings.v1.p).toBe(null); const plain = { schema: OVERLAY_SCHEMA }; expect(withGuesses(plain)).toBe(plain)
  })
  test('对 / 先不绑；最后一条过完 review 整段去掉', () => {
    expect(confirmReview(ov, 'bind:v1.p').bindings).toEqual({ v1: { p: 'ai:x' } }); expect(dropReview(ov, 'bind:v1.p').bindings).toBeUndefined(); expect(confirmReview(ov, '没有的')).toBe(ov)
    let o = ov; for (const k of Object.keys(ov.review)) o = dropReview(o, k); expect('review' in o).toBe(false)
  })
  test('人手改过的自动去掉标记：绑过别的点、改名、换模板、删图元、改管道；没动的留着', () => {
    const left = (fn) => { const n = structuredClone(ov); fn(n); return Object.keys(pruneReview(ov, n).review || {}) }
    expect(left((o) => { o.bindings = { v1: { p: 'ai:y' } } })).not.toContain('bind:v1.p'); expect(left((o) => { o.bindings = { v1: { p: null } } })).not.toContain('bind:v1.p')
    expect(left((o) => { o.assets.add[1].name = '吸附机' })).not.toContain('asset:d.1'); expect(left((o) => { o.assets.add.pop() })).not.toContain('asset:d.1')
    expect(left((o) => { o.topology.pipes[0].bypass = true })).not.toContain('pipe:p1'); expect(left((o) => { o.topology.pipes = [] })).not.toContain('pipe:p1')
    expect(left((o) => { o.title = 'x' })).toHaveLength(4)   // 只有认不出的那个 junk 被清掉
    const fresh = pruneReview({ schema: OVERLAY_SCHEMA }, ov); expect(Object.keys(fresh.review)).toHaveLength(5)   // 刚生成出来的不算人手改过
  })
})

describe('编辑器里', () => {
  const settle = async () => { for (let i = 0; i < 10; i++) { await flushPromises(); await nextTick() } }
  const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`); let clicks = 0
  const click = async (e) => { clicks++; (typeof e === 'string' ? $(e) : e).click(); await settle() }
  let tplList = null
  const mounted = [], anim = Element.prototype.animate
  beforeEach(() => { clicks = 0; toasts.length = 0; Element.prototype.animate = undefined; vi.stubGlobal('ResizeObserver', class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width: 1100, height: 700 } }]) } disconnect() {} })
    const m = new Map(); vi.stubGlobal('localStorage', { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k), clear: () => m.clear() }) })
  afterEach(() => { tplList = null; vi.unstubAllGlobals(); Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; for (const k of Object.keys(api)) delete api[k] })
  async function open(layout, draft = null, points = [], ai = false) {
    window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
    me.value = fixtureMe('platform_admin')
    Object.assign(api, { project: async () => ({ id: 21, code: 'st-21', name: '一号空压站', tenant: { id: 1, name: '示例' } }), twin: async () => ({ station_id: 21, source: 'auto', published: null, draft_rev: 0, draft: null, can_edit: true, issues: {}, devices: {} }),
      twinLive: async () => ({ devices: {} }), twinExport: async () => ({ schema: OVERLAY_SCHEMA }), twinDraft: async () => (draft ? { draft_rev: 3, mode: 'overlay', content: draft } : { draft_rev: 0, mode: null, content: null }), twinPreview: async () => ({ layout: structuredClone(layout), issues: [] }),
      twinSaveDraft: vi.fn(async (sid, rev) => ({ draft_rev: rev + 1, at: '2026-12-23T06:32:00Z' })), twinLibrary: async () => ({ templates: tplList, points, ai_suggest: ai }) })
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }] })
    router.push('/projects/21/twin'); await router.isReady(); const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle(); return w.findComponent(Canvas)
  }
  test('只有设备的站：不超过 10 次点击出完整草稿；撤销一步回到生成前', async () => {
    const cv = await open(FULL), before = JSON.stringify(cv.props('layout')); await click('twin-air-btn')
    expect($('twin-air-ok').disabled).toBe(true); expect($('twin-air-left').textContent).toBe('还没选：旁通、干罐'); expect($('air-dryer-1').textContent).toContain('建议 · 把握中')
    await click('air-bypass-true'); await click('air-dry-true'); expect($('twin-air-ok').disabled).toBe(false); await click('twin-air-ok')
    expect(clicks).toBeLessThanOrEqual(10)
    const l = cv.props('layout'), names = l.devices.map((d) => d.name); expect(names).toEqual(expect.arrayContaining(['湿罐', '前置过滤', '1# 冷干机', '吸干机', '后置过滤', '干罐', '供气总管', 'A 车间', 'B 车间']))
    expect(l.topology.pipes.length).toBeGreaterThan(14); expect(toasts.at(-1)).toMatch(/^已生成：连了 \d+ 根管道，补了 \d+ 个图元/); expect($('twin-air-btn').textContent).toContain('重新生成')
    await click('twin-save'); expect(api.twinSaveDraft.mock.calls.at(-1)[2]).toMatchObject({ starter: { template: 'air', params: { bypass: true, dry: true } }, topology: { pipes_mode: 'manual' } })
    await click('twin-undo'); expect(JSON.stringify(cv.props('layout'))).toBe(before); expect($('twin-undo').disabled).toBe(true)
  })
  test('重新生成：带着上次的答案，先说会丢掉哪些手工改动', async () => {
    const draft = buildAir({ layout: FOUR, auto: FOUR }, answer, { newId: airIds() }).overlay; draft.assets.patch = { ...draft.assets.patch, c1: { name: '大机' } }
    const cv = await open(FOUR, draft); await click('twin-air-btn')
    expect($('twin-air').textContent).toContain('重新生成'); expect($('twin-air-lost').textContent).toContain('改名称、模板、压力带 1 处'); expect($('air-dry-true').getAttribute('aria-checked')).toBe('true')
    await click('air-post-2'); await click('twin-air-ok'); expect(cv.props('layout').devices.filter((d) => /后置过滤/.test(d.name))).toHaveLength(2); expect(cv.props('layout').devices.find((d) => d.id === 'c1').name).toBe('1# 空压机')
  })
  test('加、减干燥机和出口；名称清空不能生成；9 台空压机先说只摆不连', async () => {
    await open(FOUR); await click('twin-air-btn'); expect($('air-bypass-true')).toBe(null)   // 没有干燥机就不问旁通
    await click('air-dryer-add'); await click('air-dryer-add'); expect($('air-mode-series')).toBeTruthy(); await click('air-dryer-del-1'); expect($('air-mode-series')).toBe(null)
    await click('air-out-3'); expect(document.querySelectorAll('[data-testid^="air-outlet-"]').length).toBe(3)
    const i = $('air-outlet-1').querySelector('input'); i.value = ''; i.dispatchEvent(new Event('input')); await settle(); expect($('twin-air-left').textContent).toContain('出口名称')
    mounted.splice(0).forEach((x) => x.unmount()); document.body.innerHTML = ''; await open(B['9 台'].layout); await click('twin-air-btn'); expect($('twin-air-over').textContent).toContain('空压机 9 台'); await click('air-dry-false'); await click('twin-air-ok'); expect(toasts.at(-1)).toContain('要手工连')
  })
  test('待核对：猜的读数只叠在画面上，草稿的 bindings 里没有；点「对」才写进去；先不绑就去掉；紫圈编号跟着少', async () => {
    const pt = (ref, name, unit, value, x = {}) => ({ ref, device: ref.split(':')[0], device_name: ref.split(':')[0], key: ref.split(':')[1], name, unit, status: 'active', value, quality: 'GOOD', age_s: 1, measures: null, ...x })
    const cv = await open(FULL, null, [pt('fm-a:flow_m3h', '流量', 'm³/h', 12.4), pt('fm-b:flow_m3h', '流量', 'm³/h', 8.1), pt('dw:x1', '出口露点', '℃', -40)])
    await click('twin-air-btn'); await click('air-bypass-true'); await click('air-dry-true'); await click('twin-air-ok')
    const rows = () => [...document.querySelectorAll('[data-testid=twin-review] li')], ring = () => document.querySelectorAll('[data-testid=twin-ring]').length
    expect($('twin-review').textContent).toContain('待核对 6'); expect(rows().map((r) => r.dataset.k.split(':')[0])).toEqual(['bind', 'bind', 'bind', 'asset', 'asset', 'pipe']); expect(ring()).toBe(5)   // 吸干机的露点和图元叠在一个圈上
    const layA = () => cv.props('layout').devices.find((d) => d.name === 'A 车间'), k = `bind:${layA().id}.flow`
    expect(layA().points.flow).toBeTruthy()                                    // 画面上看得到读数
    await click(rows().find((r) => r.dataset.k === k)); expect($('twin-review-value').textContent).toContain('12.4 m³/h')
    await click('twin-save'); let o = api.twinSaveDraft.mock.calls.at(-1)[2]; expect(o.bindings?.[layA().id]).toBeUndefined(); expect(o.review[k]).toMatchObject({ ref: 'fm-a:flow_m3h', conf: 'high' })
    await click('twin-review-ok'); expect($('twin-review').textContent).toContain('待核对 5'); await click('twin-save'); o = api.twinSaveDraft.mock.calls.at(-1)[2]; expect(o.bindings[layA().id].flow).toBe('fm-a:flow_m3h'); expect(o.review[k]).toBeUndefined()
    const k2 = rows().find((r) => /B 车间/.test(r.textContent)).dataset.k; await click(rows().find((r) => r.dataset.k === k2)); await click('twin-review-drop'); expect(cv.props('layout').devices.find((d) => d.name === 'B 车间').points?.flow).toBeFalsy()
    // 键盘：回车 = 对，一直按到没有
    for (let i = 0; i < 4; i++) { $('twin-review').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })); await settle() }
    expect($('twin-review')).toBe(null); expect(ring()).toBe(0)
    await click('twin-undo'); expect($('twin-review').textContent).toContain('待核对 1')
  })
  const FPT = [['fm-a:flow_m3h', 12.4], ['fm-b:flow_m3h', 8.1]].map(([ref, value]) => ({ ref, device: ref.split(':')[0], device_name: ref.split(':')[0], key: 'flow_m3h', name: '流量', unit: 'm³/h', status: 'active', value, quality: 'GOOD', age_s: 1, measures: null }))
  test('预览（2D）和客户看到的一样：没核对的不叠；回到编辑又看得到', async () => {
    const cv = await open(FULL, null, FPT); await click('twin-air-btn'); await click('air-bypass-true'); await click('air-dry-true'); await click('twin-air-ok')
    const flow = () => !!document.querySelector('[data-testid=twin-mode]') && cv.props('layout').devices.find((d) => d.name === 'A 车间').points?.flow, mode = async (i) => { document.querySelectorAll('[data-testid=twin-mode] button')[i].click(); await settle() }
    expect(flow()).toBeTruthy(); await mode(1); expect(flow()).toBeFalsy(); expect(cv.props('live')?.devices?.[cv.props('layout').devices.find((d) => d.name === 'A 车间').id]?.values || []).toEqual([]); await mode(0); expect(flow()).toBeTruthy()
  })
  test('只改出口名称不算核对过；在下拉里自己选的才算', async () => {
    await open(FULL, null, FPT); await click('twin-air-btn'); await click('air-bypass-true'); await click('air-dry-true')
    const i = $('air-outlet-0').querySelector('input'); i.value = 'A 车间一层'; i.dispatchEvent(new Event('input')); await settle(); await click('twin-air-ok'); await click('twin-save')
    const o = api.twinSaveDraft.mock.calls.at(-1)[2]; expect(Object.values(o.review).filter((x) => x.ref === 'fm-a:flow_m3h')).toHaveLength(1); expect(JSON.stringify(o.bindings || {})).not.toContain('fm-a')
    expect([...guessedMeters({ outlets: [{ name: 'x', meter: 'fm-a', picked: true }, { name: 'B 车间', meter: 'fm-b' }] })]).toEqual(['fm-b'])
  })
  test('流量计后来改了名、认不出是哪一路：重新生成照样要核对，不直接绑', async () => {
    await open(FULL, null, FPT); await click('twin-air-btn'); await click('air-bypass-true'); await click('air-dry-true'); await click('twin-air-ok'); await click('twin-save'); const d = api.twinSaveDraft.mock.calls.at(-1)[2]
    mounted.splice(0).forEach((x) => x.unmount()); document.body.innerHTML = ''; const L = structuredClone(FULL); L.devices.find((x) => x.id === 'fm-a').name = '总管流量计'
    await open(L, d, FPT); await click('twin-air-btn'); await click('twin-air-ok'); await click('twin-save'); const o = api.twinSaveDraft.mock.calls.at(-1)?.[2] || d
    expect(JSON.stringify(o.bindings || {})).not.toContain('fm-a'); expect(Object.values(o.review).find((x) => x.ref === 'fm-a:flow_m3h')).toMatchObject({ conf: 'low' })
  })
  test('核对时右栏整栏给清单；换一个点就收成一条、露出绑点位，绑完再展开；点到不用核对的设备也让出属性栏', async () => {
    const cv = await open(FULL, null, FPT); await click('twin-air-btn'); await click('air-bypass-true'); await click('air-dry-true'); await click('twin-air-ok')
    const panel = () => $('twin-panel').style.display !== 'none', n = () => document.querySelectorAll('[data-testid=twin-review] li').length
    expect(panel()).toBe(false); expect(n()).toBeGreaterThan(3); await click('twin-review-change'); expect(panel()).toBe(true); expect(n()).toBe(0); expect($('twin-review').textContent).toContain('接着核对')
    await click('twin-review-toggle'); expect(panel()).toBe(false); cv.vm.$emit('select', 'c1'); await settle(); expect(panel()).toBe(true)
  })
  test('清单收着时按回车不确认看不见的那条；解除了猜的点就回到清单；改名、多选、选管道都露出属性栏', async () => {
    tplList = [{ name: 'zone.workshop', type: 'workshop', label: '车间', ports: [], points: [{ key: 'flow', label: '流量', unit: 'm³/h', required: false }] }]
    const cv = await open(FULL, null, FPT); await click('twin-air-btn'); await click('air-bypass-true'); await click('air-dry-true'); await click('twin-air-ok')
    const panel = () => $('twin-panel').style.display !== 'none', li = () => document.querySelectorAll('[data-testid=twin-review] li').length, say = () => $('twin-review').textContent.match(/待核对 (\d+)/)[1]
    const enter = async () => { $('twin-review').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })); await settle() }
    const n = say(); await click('twin-review-toggle'); expect(li()).toBe(0); await enter(); expect(say()).toBe(n)
    await click('twin-review-toggle'); await click('twin-review-change'); const P = mounted.at(-1).findComponent({ name: 'Panel' }), a = cv.props('layout').devices.find((d) => d.name === 'A 车间')
    P.vm.$emit('bind', a.id, 'flow', null); await settle(); expect(say()).toBe(String(n - 1)); expect(li()).toBe(n - 1); expect(panel()).toBe(false)
    const l = cv.props('layout'), pipe = l.topology.pipes.find((p) => !p.bypass).id
    for (const [ev, arg] of [['rename', 'ad-1'], ['group', ['c1', 'c2']], ['pick-pipe', pipe]]) { cv.vm.$emit(ev, arg); await settle(); expect([ev, panel()]).toEqual([ev, true]); await click('twin-review-toggle'); expect(panel()).toBe(false) }
  })
  test('标记打在自动绑好的、或大小写写岔的上：预览和「先不绑」都真的不绑', () => {
    const auto = { devices: [{ id: 'c1', points: { p_kw: { point: 'm:p' } } }] }, g = { src: 'rule', conf: 'mid', ref: 'x:y' }, a = { review: { 'bind:c1.p_kw': g } }, b = { bindings: { v1: { p: 'ai:x1' } }, review: { 'bind:v1.P': g } }
    expect(asSeen(a, auto).bindings).toEqual({ c1: { p_kw: null } }); expect(dropReview(a, 'bind:c1.p_kw', auto)).toEqual({ bindings: { c1: { p_kw: null } } })
    expect(asSeen(b, auto).bindings).toBeUndefined(); expect(dropReview(b, 'bind:v1.P', auto)).toEqual({}); expect(b.bindings.v1.p).toBe('ai:x1')
  })
  test('按住回车不会一口气全确认掉；换条时读屏能听到', async () => {
    await open(FULL, null, FPT); await click('twin-air-btn'); await click('air-bypass-true'); await click('air-dry-true'); await click('twin-air-ok')
    const n = document.querySelectorAll('[data-testid=twin-review] li').length, key = async (k, repeat) => { $('twin-review').dispatchEvent(new KeyboardEvent('keydown', { key: k, repeat, bubbles: true, cancelable: true })); await settle() }
    for (let i = 0; i < 5; i++) await key('Enter', true); expect(document.querySelectorAll('[data-testid=twin-review] li').length).toBe(n)
    const s = $('twin-review-say').textContent; await key('ArrowDown'); expect($('twin-review-say').textContent).not.toBe(s); expect($('twin-review-say').textContent).toContain('第 2 条')
  })
  test('草稿里标着待核对、又写进了绑定（导入来的）：打开后绑定挪回标记里，改别的不会把标记弄丢', async () => {
    const bad = { schema: OVERLAY_SCHEMA, bindings: { v1: { p: 'ai:x1' }, c1: { p_kw: 'm:p' } }, review: { 'bind:v1.p': { src: 'rule', conf: 'mid', ref: 'ai:x9' } } }, t = tidyReview(bad)
    expect(t.bindings).toEqual({ c1: { p_kw: 'm:p' } }); expect(t.review['bind:v1.p'].ref).toBe('ai:x1'); expect(pruneReview(bad, { ...bad, title: 'x' }).review).toBeTruthy(); expect(tidyReview({ schema: 'x' })).toEqual({ schema: 'x' })
  })
  test('AI 建议：没开开关不问；开了打开就问一次，只填规则没认出来、人没动过的；测点进待核对并标 AI；失败不影响生成', async () => {
    const L = structuredClone(FULL); L.devices.find((d) => d.id === 'ad-2').name = '后处理设备 B'
    const pt = (ref, name, unit) => ({ ref, device: 'dw', device_name: '采集模块 2', key: ref.split(':')[1], name, unit, status: 'active', value: 0.7, quality: 'GOOD', age_s: 1, measures: null }), pts = [pt('dw:x1', 'AI1', '℃')]
    api.twinSuggest = vi.fn(async () => ({ id: 7, status: 'done', result: null })); await open(L, null, pts); await click('twin-air-btn'); expect(api.twinSuggest).not.toHaveBeenCalled(); expect($('twin-air-ai')).toBe(null)
    mounted.splice(0).forEach((x) => x.unmount()); document.body.innerHTML = ''
    api.twinSuggest = vi.fn(async () => ({ id: 7, status: 'done', result: { templates: [{ device: 'ad-2', template: 'dryer.adsorption', conf: 'mid', why: '型号像吸附式' }, { device: 'ad-1', template: 'dryer.adsorption', conf: 'mid', why: 'x' }, { device: 'c1', template: 'dryer.adsorption', conf: 'mid', why: 'x' }],
      points: [{ ref: 'dw:x1', role: 'dew', conf: 'low', why: '只有这一个温度' }], answers: { dry: true, bypass: false, post: 2 } } }))
    const cv = await open(L, null, pts, true); await click('twin-air-btn'); expect(api.twinSuggest).toHaveBeenCalledTimes(1)
    expect($('air-dryer-0').querySelector('[data-kind=refrigerated]').getAttribute('aria-checked')).toBe('true')   // 名称里有「冷干」：听规则的
    expect($('air-dryer-1').textContent).toContain('后处理设备 B'); expect($('air-dryer-1').textContent).toContain('AI 建议 · 把握中')
    expect($('air-hint-dry').textContent).toBe('AI 看是：有'); expect($('air-hint-bypass').textContent).toBe('AI 看是：没有'); expect($('air-dry-true').getAttribute('aria-checked')).toBe('false'); expect($('air-post-1').getAttribute('aria-checked')).toBe('true'); expect($('twin-air-ok').disabled).toBe(true)   // 只写它的看法，不替人选
    await click('air-dry-true'); await click('air-bypass-false'); expect($('air-hint-dry')).toBe(null); expect($('twin-air-ok').disabled).toBe(false)
    await click('twin-air-ok'); const row = [...document.querySelectorAll('[data-testid=twin-review] li')].find((r) => /dew_c$/.test(r.dataset.k)); await click(row); expect(row.textContent).toContain('只有这一个温度（AI 建议）')
    await click('twin-save'); expect(Object.values(api.twinSaveDraft.mock.calls.at(-1)[2].review).filter((r) => r.src === 'ai')).toHaveLength(2); expect(cv.props('layout').devices.find((d) => d.id === 'ad-2').template).toBe('dryer.adsorption')
    mounted.splice(0).forEach((x) => x.unmount()); document.body.innerHTML = ''
    api.twinSuggest = async () => { throw new Error('404') }; await open(L, null, pts, true); await click('twin-air-btn'); expect($('twin-air-ai').textContent).toContain('不影响生成'); await click('air-bypass-true'); await click('air-dry-true'); await click('twin-air-ok'); expect(toasts.at(-1)).toContain('已生成')
  })
  test('人动过的 AI 不盖', () => {
    const g = airGuess(FULL), q = { ...airPrefill(FULL, null).params, dry: false }, r = mergeAi(FULL, g, q, { answers: { dry: true, bypass: true, pre: 2, wet: false }, templates: [] }, new Set(['pre', 'wet']))
    expect(r.params).toMatchObject({ dry: false, bypass: null, pre: 1, wet: true }); expect(r.by).toEqual([]); expect(r.hint).toEqual({ dry: true, bypass: true }); expect(q.bypass).toBe(null)
  })
  test('AI 不能把规则已经用掉的流量计再给另一路；还没接入的点不提', () => {
    const lay = { devices: [{ id: 'a', type: 'workshop', name: 'A 车间' }, { id: 'b', type: 'workshop', name: 'B 车间' }, { id: 'h', type: 'header', name: '总管' }] }, params = { dryers: [], outlets: [{ name: 'A 车间', meter: 'fm-a' }, { name: 'B 车间', meter: null }] }
    const pts = [{ ref: 'fm-a:flow', key: 'flow', name: '流量', unit: 'm³/h', status: 'active' }, { ref: 'x:p', key: 'p', name: '口 3', unit: 'MPa', status: 'pending' }]
    const out = airReview(lay, params, { outlets: ['a', 'b'], flows: { a: 'fm-a:flow' } }, { outlets: [], dryers: [] }, pts, { points: [{ ref: 'fm-a:flow', role: 'flow', outlet: 'B 车间', conf: 'mid', why: 'x' }, { ref: 'x:p', role: 'main_p', conf: 'mid', why: 'x' }] })
    expect(Object.keys(out)).toEqual(['bind:a.flow'])
  })
  test('等 AI 时偶尔一次没取到结果，接着等', async () => {
    let n = 0; const pt = { ref: 'dw:x1', device: 'dw', device_name: '采集模块 2', key: 'x1', name: 'AI1', unit: '℃', status: 'active', value: 0.7, quality: 'GOOD', age_s: 1, measures: null }
    vi.useFakeTimers({ toFake: ['setTimeout'], shouldAdvanceTime: true, advanceTimeDelta: 200 })
    try {
      api.twinSuggest = async () => ({ id: 7, status: 'queued' }); api.twinSuggestGet = async () => { if (++n < 3) throw new Error('502'); return { id: 7, status: 'done', result: { templates: [], points: [], answers: { dry: true } } } }
      await open(FULL, null, [pt], true); await click('twin-air-btn'); await vi.waitFor(() => expect($('air-hint-dry')).toBeTruthy(), { timeout: 4000 }); expect(n).toBe(3)
    } finally { vi.useRealTimers() }
  })
  test('手画过管道的图：按钮点不了，说明原因', async () => {
    await open(FOUR, { schema: OVERLAY_SCHEMA, topology: { pipes_mode: 'manual', pipes: [] } }); expect($('twin-air-btn').disabled).toBe(true); expect(document.getElementById('twin-air-why').textContent).toContain('先撤销或清掉再生成')
  })
})
