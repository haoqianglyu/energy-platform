// 孪生图编辑器 F3a：管道拐点（编辑器设计 §4.2「走线」）和右栏的示意图元清单。编辑器用真组件，只 mock 接口；几何在 twin-editor-bends.vitest.js。
import { describe, test, expect, vi, afterEach, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const toasts = vi.hoisted(() => [])
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast: Object.assign((m) => toasts.push(m), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.reject(new Error(`没 mock：${String(k)}`))) }) }))
vi.mock('../src/admin/twin3d.js', () => ({ twin3dOk: () => false, env3d: () => ({ phone: false, webgl2: true, dpr: 1 }) }))
import { me } from '../src/admin/me.js'
import { OVERLAY_SCHEMA, setRoute, routesOf, followRoutes, relayout, resetNode, moveNode, hideNode, restoreNode, applyOverlay } from '../src/admin/twin-editor/model.js'
import { isOrtho, moveBend } from '../src/admin/twin-editor/bends.js'
import { freeze2D } from '../src/twin/state.js'
import { routes2D } from '../src/twin/ports.js'
import { mockTwinLayout } from '../src/api/mock.js'
import { withTopology } from '../src/api/mockTwin.js'
import '../src/admin/views/TwinEditor.vue'
import Canvas from '../src/admin/twin-editor/Canvas.vue'

const settle = async () => { for (let i = 0; i < 10; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const $$ = (s) => [...document.body.querySelectorAll(`[data-testid="${s}"]`)]
const mounted = [], W = 1100, H = 700
const anim = Element.prototype.animate
beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width: W, height: H } }]) } disconnect() {} })
  Object.defineProperty(navigator, 'platform', { configurable: true, get: () => 'MacIntel' }); toasts.length = 0; Element.prototype.animate = undefined
  const m = new Map(); vi.stubGlobal('localStorage', { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k), clear: () => m.clear() })
})
afterEach(() => { vi.unstubAllGlobals(); delete navigator.platform; Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; for (const k of Object.keys(api)) delete api[k] })

const AIR = () => withTopology(mockTwinLayout())
const pos = freeze2D(AIR())
const SHOP = { id: 'm-shop0001', template: 'zone.workshop', name: '喷涂车间' }
// 固化过的整张图 + 喷涂车间（在用气车间下面），总管 b2 接到它：一根 Z 形的管
const DRAFT = { schema: OVERLAY_SCHEMA, assets: { add: [SHOP], patch: { hdr: { ports: ['a', 'b', 'b2'] } } }, views: { '2d': { nodes: { ...pos, [SHOP.id]: [pos.ws[0], pos.ws[1] + 220] } } },
  topology: { pipes_mode: 'manual', pipes: [...AIR().topology.pipes.map((p) => ({ id: p.id, from: p.a.join(':'), to: p.b.join(':'), medium: 'air' })), { id: 'p-shop', from: 'hdr:b2', to: `${SHOP.id}:a`, medium: 'air' }] } }
async function open({ draft = DRAFT, layout = AIR } = {}) {
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  me.value = fixtureMe('platform_admin')
  Object.assign(api, {
    project: async () => ({ id: 21, code: 'st-21', name: '一号空压站', tenant: { id: 1, name: '华东精密' } }), twin: async () => ({ station_id: 21, source: 'db', published: { id: 7, seq: 7, mode: 'overlay' }, draft_rev: 3, draft: null, can_edit: true, issues: {}, devices: {} }),
    twinLive: async () => ({ devices: {} }), twinExport: async () => ({ schema: OVERLAY_SCHEMA, assets: [{ id: 'hdr', ports: ['a', 'b'] }] }),
    twinDraft: async () => ({ draft_rev: 5, mode: 'overlay', content: draft }), twinPreview: async () => ({ layout: layout(), issues: [] }),
    twinSaveDraft: vi.fn(async (sid, rev) => ({ draft_rev: rev + 1, at: '2026-12-10T06:32:00Z' })), twinLibrary: async () => ({ templates: [], points: [] }),
  })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }] })
  router.push('/projects/21/twin'); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle()
  $('twin-canvas').getBoundingClientRect = () => ({ left: 0, top: 0, right: W, bottom: H, width: W, height: H, x: 0, y: 0 })
  return { cv: w.findComponent(Canvas) }
}
const press = async (key, o = {}) => { window.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...o })); await settle() }
const ptr = (el, type, o = {}) => el.dispatchEvent(new PointerEvent(type, { bubbles: true, cancelable: true, button: 0, ...o }))
const save = async () => { $('twin-save').click(); await settle(); return api.twinSaveDraft.mock.calls.at(-1)[2] }
const screen = ([gx, gy]) => { const [vx, vy, vw] = $('twin-canvas').querySelector('svg').getAttribute('viewBox').split(/[ ,]+/).map(Number), z = W / vw; return { clientX: (gx - vx) * z, clientY: (gy - vy) * z } }
const ptsOf = (cv, id) => routes2D(cv.props('layout')).find((r) => r.p.id === id).pts
const pickPipe = async (cv, id) => { cv.vm.$emit('pick-pipe', id); await settle() }
const dragBend = async (n, to, o = {}) => { const g = $$('twin-bend')[n], c = g.querySelector('circle'); ptr(g, 'pointerdown', screen([+c.getAttribute('cx'), +c.getAttribute('cy')])); ptr(window, 'pointermove', { ...screen(to), ...o }); await settle() }
const dbl = async (at) => { $('twin-canvas').querySelector('svg').dispatchEvent(new MouseEvent('dblclick', { bubbles: true, cancelable: true, ...screen(at) })); await settle() }
const saved = (o, id) => o.views['2d'].pipes?.[id]
const has = (o) => o.topology.pipes.some((x) => x.id === 'p-shop')
const clickBend = async (cv, i) => { ptr($$('twin-bend')[i], 'pointerdown', screen(ptsOf(cv, 'p-shop')[i + 1])); ptr(window, 'pointerup'); await settle() }
const STEP = (a) => [a[0], [a[0][0] + 10, a[0][1]], [a[0][0] + 10, a[0][1] + 100], [a[0][0] + 20, a[0][1] + 100], [a[0][0] + 20, a.at(-1)[1]], a.at(-1)]
const ask = () => document.querySelector('[data-testid="twin-ask-继续"]')

describe('拐点', () => {
  test('选中管道才显出圆点；拖圆点：前后两段跟着、两头不动，存进 views.2d.pipes；右栏写「手工」，回到自动 = 删掉；撤销', async () => {
    const { cv } = await open()
    expect($('twin-bends')).toBeNull()
    await pickPipe(cv, 'p-shop')
    const a = ptsOf(cv, 'p-shop'); expect($$('twin-bend')).toHaveLength(a.length - 2)
    expect($('twin-pipe-route').dataset.route).toBe('auto')
    await dragBend(0, [a[1][0] + 10, a[1][1]], { altKey: true }); ptr(window, 'pointerup'); await settle()
    let p = saved(await save(), 'p-shop')
    expect(isOrtho(p)).toBe(true); expect(p[0]).toEqual(a[0]); expect(p.at(-1)).toEqual(a.at(-1)); expect(p[1][0]).toBe(a[1][0] + 10); expect(p[2][0]).toBe(a[1][0] + 10)
    expect($('twin-pipe-route').dataset.route).toBe('hand')
    $('twin-pipe-auto').click(); await settle()
    expect((await save()).views['2d'].pipes).toBeUndefined(); expect(ptsOf(cv, 'p-shop')).toEqual(a)
    await press('z', { metaKey: true }); expect(saved(await save(), 'p-shop')).toEqual(p)
  })
  test('拖到一半按 Esc 回原样；点一下圆点再按 Del 删拐点，不会把管道删了', async () => {
    const { cv } = await open(); await pickPipe(cv, 'p-shop')
    const a = ptsOf(cv, 'p-shop')
    await dragBend(0, [a[1][0], a[1][1] + 60]); await press('Escape'); ptr(window, 'pointerup'); await settle()
    expect($('twin-undo').disabled).toBe(true); expect($$('twin-bend')).toHaveLength(a.length - 2)
    await clickBend(cv, 0); expect($$('twin-bend')[0].classList.contains('ted-bend-on')).toBe(true)
    await press('Delete'); expect(toasts.at(-1)).toContain('删不掉'); expect($('twin-undo').disabled).toBe(true)   // 自动 Z 形管的两个弯少不了
    cv.vm.$emit('bend', 'p-shop', STEP(a)); await settle()
    await clickBend(cv, 1); await press('Delete')
    for (const key of ['Delete', 'Backspace']) await press(key, { repeat: true })   // 按住不放：连发的不能接着删管道
    const o = await save(), p = saved(o, 'p-shop')
    expect(has(o)).toBe(true); expect(p).toHaveLength(4); expect(isOrtho(p)).toBe(true)
  })
  test('拖着拐点按 Del：不删管道；快捷键表开着按 Del：不在背后删拐点', async () => {
    const { cv } = await open(); await pickPipe(cv, 'p-shop'); const a = ptsOf(cv, 'p-shop')
    await dragBend(0, [a[1][0] + 6, a[1][1]], { altKey: true }); await press('Delete'); ptr(window, 'pointerup'); await settle()
    const o = await save(); expect(has(o)).toBe(true); expect(saved(o, 'p-shop')[1][0]).toBe(a[1][0] + 6)
    cv.vm.$emit('bend', 'p-shop', STEP(a)); await settle(); await clickBend(cv, 1); await press('?')
    const b = document.querySelector('[role=dialog]'); expect(b).not.toBeNull()
    b.dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', bubbles: true, cancelable: true })); await settle()
    expect(ptsOf(cv, 'p-shop')).toEqual(STEP(a))
  })
  test('双击小地图、缩放条：底下正好有管道也不加拐点', async () => {
    const { cv } = await open(), a = ptsOf(cv, 'p8')
    for (const s of ['.ted-minimap', '.ted-float']) { document.querySelector(s).dispatchEvent(new MouseEvent('dblclick', { bubbles: true, cancelable: true, ...screen([(a[0][0] + a[1][0]) / 2, a[0][1]]) })); await settle() }
    expect($('twin-undo').disabled).toBe(true)
  })
  test('吸附开着只横着拖：竖着那边留在原处，不跳到网格上', async () => {
    const { cv } = await open(); await pickPipe(cv, 'p-shop'); const a = ptsOf(cv, 'p-shop')
    await dragBend(0, [a[1][0] + 9, a[1][1] + 2]); ptr(window, 'pointerup'); await settle()
    const p = saved(await save(), 'p-shop'); expect(p).toHaveLength(a.length); expect(p[1]).toEqual([1060, a[1][1]])
  })
  test('双击直管：拱出一个台阶；双击设备仍是改名', async () => {
    const { cv } = await open(), a = ptsOf(cv, 'p8'); expect(a).toHaveLength(2)
    await dbl([(a[0][0] + a[1][0]) / 2, a[0][1]])
    expect(cv.props('pipe')).toBe('p8'); expect(saved(await save(), 'p8')).toHaveLength(6)
  })
  test('挪设备：靠近它的那一段跟着走，拐点留着；挪过头保不住 → 回到自动走线并说一声；一步撤销回来', async () => {
    const { cv } = await open(), a = ptsOf(cv, 'p-shop')
    cv.vm.$emit('bend', 'p-shop', STEP(a)); await settle()
    const at = DRAFT.views['2d'].nodes[SHOP.id]
    cv.vm.$emit('move', SHOP.id, [at[0] + 30, at[1] + 40]); await settle()
    const p = saved(await save(), 'p-shop')
    expect(p.at(-1)).toEqual([a.at(-1)[0] + 30, a.at(-1)[1] + 40]); expect(p[2]).toEqual([a[0][0] + 10, a[0][1] + 100]); expect(isOrtho(p)).toBe(true)
    cv.vm.$emit('move', SHOP.id, [at[0] - 600, at[1]]); await settle()
    expect((await save()).views['2d'].pipes).toBeUndefined(); expect(toasts.at(-1)).toContain('拐点保不住，已回到自动走线')
    await press('z', { metaKey: true }); expect(saved(await save(), 'p-shop')).toEqual(p)
  })
  test('管道还是自动的：第一次拖拐点先问；冷站接管后从接口位置出来，折线的头跟到接口上；两头的坐标一起记下', async () => {
    const CH = () => ({ devices: [{ id: 'ch', type: 'chiller', template: 'chiller.screw', name: '冷机' }, { id: 'pu', type: 'pump', template: 'pump.vsd', name: '泵' }], links: [['ch', 'pu']],
      view2d: { nodes: { ch: [300, 200], pu: [700, 400] }, size: [1400, 640] }, topology: { pipes: [{ id: 'p1', a: ['ch', 'evapOut'], b: ['pu', 'suction'], medium: 'chw_s', kind: 'pipe' }] } })
    const { cv } = await open({ draft: { schema: OVERLAY_SCHEMA }, layout: CH }), a = ptsOf(cv, 'p1')
    await pickPipe(cv, 'p1')
    await dragBend(0, [a[1][0] + 40, a[1][1]], { altKey: true }); ptr(window, 'pointerup'); await settle()
    expect(ask()).not.toBeNull(); ask().click(); await settle()
    const o = await save(), p = saved(o, 'p1')
    expect(o.topology.pipes_mode).toBe('manual'); expect(p[0]).toEqual([300 + 98, 200 + 24]); expect(p[1]).toEqual([a[1][0] + 40, 224])
    expect(o.views['2d'].nodes).toEqual({ ch: [300, 200], pu: [700, 400] })
  })
  test('预览里不出圆点，双击管道不加拐点', async () => {
    const { cv } = await open(), a = ptsOf(cv, 'p8')
    await pickPipe(cv, 'p-shop'); $('twin-mode-2d').click(); await settle()
    expect($('twin-bends')).toBeNull(); await dbl([(a[0][0] + a[1][0]) / 2, a[0][1]]); expect($('twin-undo').disabled).toBe(true)
  })
})

test('右栏「这张图」列出示意图元：点名字选中，垃圾桶删除；本站设备数不变', async () => {
  const { cv } = await open(), n = $$('twin-counts')[0].textContent
  const li = $('twin-els').querySelector(`[data-id="${SHOP.id}"]`); expect(li.textContent).toContain('喷涂车间')
  li.querySelector('button').click(); await settle(); expect(cv.props('selected')).toBe(SHOP.id)
  await press('Escape'); $(`twin-el-del-${SHOP.id}`).click(); await settle()
  expect($('twin-els')).toBeNull(); expect($$('twin-counts')[0].textContent).toBe(n)
  expect((await save()).topology.pipes.some((p) => p.id === 'p-shop')).toBe(false)
})

describe('走线不和设备脱开、不留没主的（F3a 自审）', () => {
  const ctx = (L) => ({ layout: L, auto: L, freeze: freeze2D })
  const CH = { devices: [{ id: 'ch', type: 'chiller', template: 'chiller.screw', name: '冷机' }, { id: 'pu', type: 'pump', template: 'pump.vsd', name: '泵' }], links: [], view2d: { nodes: { ch: [300, 200], pu: [700, 400] } } }
  const N = CH.view2d.nodes, P = [[398, 224], [500.5, 224], [500.5, 400], [670, 400]]
  const OV = { schema: OVERLAY_SCHEMA, topology: { pipes_mode: 'manual', pipes: [{ id: 'p1', from: 'ch:evapOut', to: 'pu:suction', medium: 'chw_s' }] } }
  test('重新排布：手工走线一起删；管道不在了就不写；半像素取整、和接口对齐的不动', () => {
    const o = setRoute(OV, 'p1', P, ctx(CH))
    expect(routesOf(o).p1).toEqual([[398, 224], [501, 224], [501, 400], [670, 400]])
    expect(relayout(o).views).toBeUndefined(); expect(setRoute(OV, 'gone', P, ctx(CH))).toEqual(OV)
  })
  test('存走线时接到接口上：接口在出线反方向的不接（线不横穿设备），隐藏再恢复也不丢；画成长母管的那头不动', () => {
    const L0 = { ...CH, devices: [CH.devices[1], { ...CH.devices[1], id: 'p2' }], view2d: { nodes: { pu: [700, 400], p2: [300, 400] } } }
    const ov = { schema: OVERLAY_SCHEMA, topology: { pipes_mode: 'manual', pipes: [{ id: 'p1', from: 'pu:suction', to: 'p2:suction', medium: 'chw_s' }] } }
    const L = applyOverlay(L0, ov), free = routes2D(L).find((r) => r.p.id === 'p1').pts; expect(free[0][0]).toBeGreaterThan(700)   // 从泵的右边绕出去，接口在左边
    const o = setRoute(ov, 'p1', moveBend(free, 1, [free[1][0] + 30, free[1][1]]), ctx(L)), p = routesOf(o).p1; expect(p[0]).toEqual(free[0])
    const h = hideNode(o, 'pu'), b = restoreNode(h.overlay, 'pu', h.stash, L0), XY = (x) => applyOverlay(L0, x).view2d.nodes
    expect(followRoutes(b, XY(h.overlay), XY(b), applyOverlay(L0, b)).lost).toEqual([])
    const bar = { ...OV, views: { '2d': { bars: { pu: [[640, 300], [640, 500]] } } } }, Q = [[398, 224], [500, 224], [500, 400], [640, 400]]
    expect(routesOf(setRoute(bar, 'p1', Q, ctx(CH))).p1).toEqual(Q)
  })
  test('「回到自动位置」和挪回原位：有走线的那台仍写着固定坐标', () => {
    const o = setRoute(OV, 'p1', P, ctx(CH))
    for (const x of [resetNode(o, 'ch', ctx(CH)), moveNode(o, 'ch', [300, 200], ctx(CH))]) expect(followRoutes(x, N, N).overlay.views['2d'].nodes).toEqual(N)
  })
  test('管道没了的走线清掉；连着隐藏设备的管道，走线在图上先不带、改动层里留着', () => {
    const o = setRoute(OV, 'p1', P, ctx(CH))
    o.views['2d'].pipes['p1+p2'] = P; expect(Object.keys(routesOf(followRoutes(o, N, N).overlay))).toEqual(['p1'])
    const h = hideNode(setRoute(OV, 'p1', P, ctx(CH)), 'pu').overlay
    expect(applyOverlay(CH, h).view2d.pipes).toEqual({}); expect(routesOf(h).p1).toBeTruthy()
  })
  test('隐藏 → 恢复 → 挪动 → 再隐藏 → 撤销三次 → 恢复：线头还在接口上，或者回到自动', async () => {
    const { cv } = await open(), id = DRAFT.topology.pipes.find((p) => p.to === 'ws:a').id, n = DRAFT.views['2d'].nodes.ws
    const w = ptsOf(cv, id); await dbl([(w[0][0] + w[1][0]) / 2, w[0][1]]); expect(saved(await save(), id)).toBeTruthy()
    const rest = async () => { await press('Escape'); await press('Escape'); $('twin-eye-ws').click(); await settle() }
    cv.vm.$emit('hide', 'ws'); await settle(); await rest(); cv.vm.$emit('move', 'ws', [n[0] + 100, n[1] + 60]); await settle(); cv.vm.$emit('hide', 'ws'); await settle()
    for (let i = 0; i < 3; i++) await press('z', { metaKey: true })
    await rest()
    const at = (await save()).views['2d'].nodes.ws, end = ptsOf(cv, id).at(-1)
    expect([end[0] - at[0], end[1] - at[1]]).toEqual([w.at(-1)[0] - n[0], w.at(-1)[1] - n[1]])
  })
})
