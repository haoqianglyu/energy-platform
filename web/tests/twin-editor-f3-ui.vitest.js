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
import { OVERLAY_SCHEMA } from '../src/admin/twin-editor/model.js'
import { isOrtho } from '../src/admin/twin-editor/bends.js'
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
    ptr($$('twin-bend')[0], 'pointerdown', screen(a[1])); ptr(window, 'pointerup'); await settle()
    expect($$('twin-bend')[0].classList.contains('ted-bend-on')).toBe(true)
    await press('Delete')
    const o = await save(), p = saved(o, 'p-shop')
    expect(o.topology.pipes.some((x) => x.id === 'p-shop')).toBe(true); expect(p.length).toBeLessThan(a.length); expect(isOrtho(p)).toBe(true)
  })
  test('吸附开着只横着拖：竖着那边留在原处，不跳到网格上', async () => {
    const { cv } = await open(); await pickPipe(cv, 'p-shop'); const a = ptsOf(cv, 'p-shop')
    await dragBend(0, [a[1][0] - 60, a[1][1] + 2]); ptr(window, 'pointerup'); await settle()
    const p = saved(await save(), 'p-shop'); expect(p).toHaveLength(a.length); expect(p[1]).toEqual([Math.round((a[1][0] - 60) / 10) * 10, a[1][1]])
  })
  test('双击直管：拱出一个台阶；双击设备仍是改名', async () => {
    const { cv } = await open(), a = ptsOf(cv, 'p8'); expect(a).toHaveLength(2)
    await dbl([(a[0][0] + a[1][0]) / 2, a[0][1]])
    expect(cv.props('pipe')).toBe('p8'); expect(saved(await save(), 'p8')).toHaveLength(6)
  })
  test('挪设备：靠近它的那一段跟着走，拐点留着；挪过头保不住 → 回到自动走线并说一声；一步撤销回来', async () => {
    const { cv } = await open(), a = ptsOf(cv, 'p-shop')
    cv.vm.$emit('bend', 'p-shop', [a[0], [a[0][0] + 10, a[0][1]], [a[0][0] + 10, a[0][1] + 100], [a[0][0] + 20, a[0][1] + 100], [a[0][0] + 20, a.at(-1)[1]], a.at(-1)]); await settle()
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
