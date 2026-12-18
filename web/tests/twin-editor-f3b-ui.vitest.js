// 孪生图编辑器 F3b：文字和区域框（编辑器设计 §4.3）。编辑器用真组件，只 mock 接口。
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
import { ApiError } from '../src/admin/api.js'
import { OVERLAY_SCHEMA, relayout, applyOverlay } from '../src/admin/twin-editor/model.js'
import { addMark, setMark, removeMark, moveMark, inside, resize, areaAt } from '../src/admin/twin-editor/marks.js'
import { noteBox, areasOf } from '../src/twin/marks.js'
import { viewsOf, DIRS } from '../src/twin/views3d.js'
import TwinSchematic2D from '../src/components/twin/TwinSchematic2D.vue'
import { freeze2D, frame2D } from '../src/twin/state.js'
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
async function open({ draft = DRAFT, layout = AIR, tpls = [] } = {}) {
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  me.value = fixtureMe('platform_admin')
  Object.assign(api, {
    project: async () => ({ id: 21, code: 'st-21', name: '一号空压站', tenant: { id: 1, name: '华东精密' } }), twin: async () => ({ station_id: 21, source: 'db', published: { id: 7, seq: 7, mode: 'overlay' }, draft_rev: 3, draft: null, can_edit: true, issues: {}, devices: {} }),
    twinLive: async () => ({ devices: {} }), twinExport: async () => ({ schema: OVERLAY_SCHEMA, assets: [{ id: 'hdr', ports: ['a', 'b'] }] }),
    twinDraft: async () => ({ draft_rev: 5, mode: 'overlay', content: draft }), twinPreview: async () => ({ layout: layout(), issues: [] }),
    twinSaveDraft: vi.fn(async (sid, rev) => ({ draft_rev: rev + 1, at: '2026-12-10T06:32:00Z' })), twinLibrary: async () => ({ templates: tpls, points: [] }),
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
const NEW = { schema: OVERLAY_SCHEMA }
const input = () => $('twin-text')
const type = async (t, key = 'Enter', o = {}) => { const i = input(); i.value = t; i.dispatchEvent(new Event('input')); await settle(); i.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...o })); await settle() }
const svg = () => $('twin-canvas').querySelector('svg')
const down = async (p, o = {}) => { ptr(svg(), 'pointerdown', { ...screen(p), ...o }); await settle() }
const up = async () => { ptr(window, 'pointerup'); await settle() }
const dragTo = async (a, b, o = {}) => { await down(a, o); ptr(window, 'pointermove', { ...screen(b), ...o }); await settle(); await up() }
const press0 = async (key) => { $('twin-canvas').dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })); await settle() }
const dbl = async (at) => { svg().dispatchEvent(new MouseEvent('dblclick', { bubbles: true, cancelable: true, ...screen(at) })); await settle() }
const V = (o) => o.views['2d']
const addNote = async (p, t) => { await press('t'); await down(p); await up(); await type(t) }
const addArea = async (a, b, t) => { await press('r'); await dragTo(a, b); await type(t) }

describe('文字', () => {
  test('T → 点画布 → 打字回车：落在网格上、中号、自动选中；没固化的空压站先整张固化；一步撤销', async () => {
    const { cv } = await open({ draft: NEW })
    await press('t'); expect($('twin-canvas').dataset.tool).toBe('note'); await down([203, 418]); await up()
    expect(document.activeElement).toBe(input())
    await type('一期', 'Enter', { isComposing: true }); expect(input()).not.toBeNull()   // 输入法选词的回车不算完成
    await type('一期设备')
    const o = await save(); expect(V(o).notes).toEqual([{ at: [200, 420], text: '一期设备', size: 'm' }]); expect(Object.keys(V(o).nodes).length).toBeGreaterThan(5)
    expect(cv.props('mark')).toMatchObject({ kind: 'note', i: 0 }); expect($('twin-canvas').dataset.tool).toBe('select'); expect($('twin-mark').dataset.kind).toBe('note')
    await press('z', { metaKey: true }); expect(await save()).toEqual(NEW); expect($('twin-mark')).toBeNull()
  })
  test('Esc、什么都没打：不加；点别处 = 完成；点在设备上也能放', async () => {
    const { cv } = await open()
    await press('t'); await down([300, 600]); await up(); await type('不要', 'Escape'); expect($('twin-undo').disabled).toBe(true); expect($('twin-canvas').dataset.tool).toBe('select')
    await press('t'); await down([300, 600]); await up(); await type('  '); expect($('twin-undo').disabled).toBe(true)
    await press('t'); ptr(document.querySelector('.tw-node[data-id="ws"]'), 'pointerdown', screen(pos.ws)); await settle(); await up()
    const i = input(); i.value = '南门'; i.dispatchEvent(new Event('input')); await settle(); await down([300, 620]); await up()
    expect(V(await save()).notes.map((n) => n.text)).toEqual(['南门']); expect(cv.props('selected')).toBeFalsy()
  })
  test('拖动、方向键（连着按算一步）、双击改字、右栏改字号、Del 删', async () => {
    const { cv } = await open(); await addNote([300, 600], '南门')
    await dragTo([310, 595], [360, 645]); expect(V(await save()).notes[0].at).toEqual([350, 650])
    for (let k = 0; k < 3; k++) await press0('ArrowRight'); expect(V(await save()).notes[0].at).toEqual([380, 650])
    await press('z', { metaKey: true }); expect(V(await save()).notes[0].at).toEqual([350, 650])
    await dbl([360, 645]); expect(input().value).toBe('南门'); await type('北门')
    $('twin-mark-size').querySelector('[data-size="l"]').click(); await settle()
    expect(V(await save()).notes).toEqual([{ at: [350, 650], text: '北门', size: 'l' }])
    await press('Delete'); expect(V(await save()).notes).toBeUndefined(); expect(cv.props('mark')).toBeNull()
  })
  test('右栏改内容：边打边改，算一步；清空不生效；清单里能点选、删除', async () => {
    await open(); await addNote([300, 600], '南门')
    const f = $('twin-mark-text'); for (const t of ['南门口', '南门口 2', '']) { f.value = t; f.dispatchEvent(new Event('input')); await settle() }
    expect(V(await save()).notes[0].text).toBe('南门口 2'); await press('z', { metaKey: true }); expect(V(await save()).notes[0].text).toBe('南门')
    await press('Escape'); expect($('twin-mark')).toBeNull(); $('twin-marks').querySelector('li button').click(); await settle(); expect($('twin-mark')).not.toBeNull()
    await press('Escape'); $('twin-mark-del-note-0').click(); await settle(); expect($('twin-marks')).toBeNull()
  })
})

describe('区域框', () => {
  const A = [pos.ws[0] - 120, pos.ws[1] - 80], Z = [pos.ws[0] + 120, pos.ws[1] + 320], S = (p) => p.map((n) => Math.round(n / 10) * 10)
  test('R → 拖出矩形 → 打标题；可以不写；太小当没画、工具留着；拖到一半 Esc 不加', async () => {
    const { cv } = await open()
    await press('r'); await dragTo([300, 560], [310, 570]); expect(input()).toBeNull(); expect($('twin-canvas').dataset.tool).toBe('area')
    await down([300, 560]); ptr(window, 'pointermove', screen([500, 700])); await settle(); expect($('twin-area-new')).not.toBeNull(); await press('Escape'); await up(); expect(input()).toBeNull()
    await press('r'); await dragTo([500, 700], [300, 560]); await type('一期')
    await addArea([600, 560], [700, 640], '')
    expect(V(await save()).areas).toEqual([{ rect: [300, 560, 200, 140], label: '一期' }, { rect: [600, 560, 100, 80] }]); expect(cv.props('mark')).toMatchObject({ kind: 'area', i: 1 })
  })
  test('拖边线：框里的设备、文字、连着两头的走线一起走，框外的不动；一步撤销。框里面按下还是框选', async () => {
    const { cv } = await open(); await addArea(A, Z, '车间'); await addNote([pos.ws[0] - 60, pos.ws[1] + 120], '说明')
    const before = await save(), a = V(before).areas[0].rect
    await down([a[0] + 40, a[1] + 200]); expect(cv.props('mark')).toBeNull(); await up()
    await dragTo([a[0] + 100, a[1]], [a[0] + 130, a[1] + 40])
    const o = await save(), d = (id) => [0, 1].map((k) => V(o).nodes[id][k] - V(before).nodes[id][k])
    expect(V(o).areas[0].rect).toEqual([a[0] + 30, a[1] + 40, a[2], a[3]]); expect(d('ws')).toEqual([30, 40]); expect(d(SHOP.id)).toEqual([30, 40]); expect(d('hdr')).toEqual([0, 0])
    expect(V(o).notes[0].at).toEqual([V(before).notes[0].at[0] + 30, V(before).notes[0].at[1] + 40])
    await press('z', { metaKey: true }); expect(await save()).toEqual(before)
  })
  test('拖角改大小：对角不动、最小 40；双击边线改标题；Del 只删框，设备还在', async () => {
    await open(); await addArea([300, 560], [500, 700], '一期')
    const c = $$('twin-area-corner')[3]; ptr(c, 'pointerdown', screen([500, 700])); ptr(window, 'pointermove', screen([540, 760])); await settle(); await up()
    expect(V(await save()).areas[0].rect).toEqual([300, 560, 240, 200])
    await dbl([400, 560]); expect(input().value).toBe('一期'); await type('二期'); expect(V(await save()).areas[0].label).toBe('二期')
    await press('Delete'); const o = await save(); expect(V(o).areas).toBeUndefined(); expect(o.assets?.hide).toBeUndefined()
  })
  test('作为视角按钮、看的方向：没标题灰着；默认不写，改了才写；一步撤销；3D 视角条照着出', async () => {
    const { cv } = await open(); await addArea(A, Z, '')
    const sw = () => $('twin-mark-view'), dir = (k) => $('twin-mark-dir').querySelector(`[data-dir="${k}"]`)
    const bar = () => { const L = cv.props('layout'); return viewsOf({ devices: L.devices, view2d: L.view2d }).filter((v) => v.zone && v.id.startsWith('area-')) }
    expect(sw().disabled).toBe(true); expect(sw().getAttribute('aria-checked')).toBe('false'); expect($('twin-mark-dir')).toBeNull(); expect(bar()).toEqual([])
    const f = $('twin-mark-text'); f.value = '车间'; f.dispatchEvent(new Event('input')); await settle()
    expect(sw().disabled).toBe(false); expect(sw().getAttribute('aria-checked')).toBe('true'); expect(dir('iso').getAttribute('aria-pressed')).toBe('true')
    const plain = V(await save()).areas[0]; expect(Object.keys(plain).sort()).toEqual(['label', 'rect'])
    expect(bar()).toMatchObject([{ label: '车间', dir: DIRS.iso }])
    dir('top').click(); await settle(); expect(V(await save()).areas[0]).toEqual({ ...plain, dir: 'top' }); expect(bar()).toMatchObject([{ dir: DIRS.top }])
    dir('iso').click(); await settle(); expect(V(await save()).areas[0]).toEqual(plain)
    sw().click(); await settle(); expect(V(await save()).areas[0]).toEqual({ ...plain, view: false }); expect(bar()).toEqual([]); expect($('twin-mark-dir')).toBeNull()
    await press('z', { metaKey: true }); expect(V(await save()).areas[0]).toEqual(plain); expect(bar()).toHaveLength(1)
    $('twin-marks').querySelector('li button').click(); await settle()   // 撤销会取消选中，再点回来
    sw().click(); await settle(); sw().click(); await settle(); expect(V(await save()).areas[0]).toEqual(plain)
  })
  test('右栏说清楚为什么没有按钮：框里没设备', async () => {
    const hint = () => $('twin-mark-view-hint').textContent
    await open(); await addArea(A, Z, '车间'); expect(hint()).toContain('出一个同名按钮')
    await addArea([0, 1400], [200, 1500], '空地'); expect(hint()).toContain('框里还没有设备')
  })
  test.each([[false], [true]])('右栏：超过 6 个的写明排第几（配了分镜 = %s 时一个都不出，开关灰着）', async (shots) => {
    const hint = () => $('twin-mark-view-hint').textContent
    const many = { ...DRAFT, views: { '2d': { ...DRAFT.views['2d'], areas: Array.from({ length: 7 }, (_, i) => ({ rect: [A[0], A[1], 240, 400 + i], label: `区 ${i}` })) } } }
    await open({ draft: many, layout: shots ? () => ({ ...AIR(), scene: { ...AIR().scene, shots: [{ id: 'a', title: '机组', targets: ['c1'] }] } }) : AIR }); const pick = async (i) => { $('twin-marks').querySelectorAll('li button:first-child')[i].click(); await settle() }
    if (!shots) { await pick(5); expect(hint()).toContain('出一个同名按钮'); await press('Escape'); await pick(6); expect(hint()).toContain('排在第 7'); return }
    await pick(0); expect(hint()).toContain('已经配好了视角'); expect($('twin-mark-view').disabled).toBe(true); expect($('twin-mark-view').getAttribute('aria-checked')).toBe('false')
  })
  test('手写导入的 view、dir 写坏了：只去掉坏的字段，当默认', () => {
    const r = [0, 0, 9, 9]
    expect(areasOf({ areas: [{ rect: r, view: 'no', dir: 'up' }, { rect: r, view: false, dir: 'front' }] }).map(({ m }) => m)).toEqual([{ rect: r }, { rect: r, view: false, dir: 'front' }])
  })
  test('预览里不能选、不能改；选了设备，标注的选中就没了（Del 不会删错）', async () => {
    const { cv } = await open(); await addArea([300, 560], [500, 700], '一期'); expect(cv.props('mark')).not.toBeNull()
    cv.vm.$emit('select', 'ws'); await settle(); expect(cv.props('mark')).toBeNull()
    $('twin-mode-2d').click(); await settle(); await down([400, 560]); await up(); expect(cv.props('mark')).toBeNull(); await dbl([400, 560]); expect(input()).toBeNull()
    await press('t'); expect($('twin-canvas').dataset.tool).toBe('preview')
  })
})

describe('改动层运算和看板', () => {
  const BASE = { devices: [{ id: 'ch', type: 'chiller', name: '冷机' }], links: [], view2d: { nodes: { ch: [300, 200] }, areas: [{ rect: [0, 0, 600, 400], label: '机房', labelAt: [8, 20] }] } }
  const ctx = { auto: BASE, layout: BASE, freeze: freeze2D }, OV = Object.freeze({ schema: OVERLAY_SCHEMA })
  test('底图自己带的框：第一次改时先抄进来，不会把它弄丢；删光写空数组，不然底图的又冒出来', () => {
    const o = addMark(OV, 'area', { rect: [1, 1, 50, 50] }, ctx); expect(o.views['2d'].areas).toHaveLength(2); expect(BASE.view2d.areas).toHaveLength(1)
    const e = removeMark(OV, { kind: 'area', i: 0 }, ctx); expect(applyOverlay(BASE, e).view2d.areas).toEqual([])
    expect(moveMark(OV, { kind: 'area', i: 0 }, [10, 20], ctx).views['2d'].areas[0]).toEqual({ rect: [10, 20, 600, 400], label: '机房', labelAt: [18, 40] })
    expect(setMark(OV, { kind: 'area', i: 9 }, { label: 'x' }, ctx)).toBe(OV)
  })
  test('框里有什么、改大小、命中（只认边线和标题）', () => {
    expect(inside({ nodes: { a: [10, 10], b: [99, 10] }, notes: [null, { at: [5, 5], text: 'x' }] }, [0, 0, 50, 50])).toEqual({ ids: ['a'], notes: [1] })
    expect(resize([100, 100, 200, 100], 0, [290, 190])).toEqual([260, 160, 40, 40]); expect(resize([100, 100, 200, 100], 1, [350, 80])).toEqual([100, 80, 250, 120])
    const v = { areas: [{ rect: [0, 0, 200, 200], label: '一期' }] }; expect(areaAt(v, 100, 100, 6)).toBeNull(); expect(areaAt(v, 3, 100, 6)).toEqual({ kind: 'area', i: 0 }); expect(areaAt(v, 15, 188, 6)).not.toBeNull()
  })
  test('重新自动排布：有标注时把自动位置写成固定坐标（不然看板画不出来），没有就和以前一样', () => {
    const L = AIR(), c = { auto: L, layout: L, freeze: freeze2D }, o = addMark(OV, 'note', { at: [10, 10], text: 'x' }, c)
    const r = relayout(o, c, true); expect(r.views['2d'].nodes).toEqual(freeze2D(L)); expect(r.views['2d'].notes).toHaveLength(1)
    expect(relayout(o, c).views['2d'].nodes).toBeUndefined()
  })
  test('看板：同名的框、一样的文字都画；没写字号照旧；坏的项跳过不报错；整幅图包住标注', () => {
    const view2d = { nodes: pos, notes: [{ at: [10, 900], text: '同' }, { at: [60, 900], text: '同', size: 'l' }, null, { text: '没坐标' }], areas: [{ rect: [0, 0, 90, 90], label: '框' }, { rect: [0, 100, 90, 90], label: '框' }, { rect: 'x' }] }, L = { ...AIR(), view2d }
    const w = mount(TwinSchematic2D, { props: { layout: L } }); mounted.push(w)
    expect(w.findAll('.tsc-note').map((n) => n.element.style.fontSize)).toEqual(['', '22px']); expect(w.findAll('.tsc-area')).toHaveLength(2)
    const f = frame2D(L), b = noteBox(view2d.notes[1]); expect(f.y + f.h).toBeGreaterThanOrEqual(b.y + b.h)
  })
})

describe('自审查出的几处', () => {
  const A = [pos.ws[0] - 120, pos.ws[1] - 80], Z = [pos.ws[0] + 120, pos.ws[1] + 320]
  // p-shop 两头（总管、喷涂车间）都放进框里，存一条折线
  const bent = () => { const y = pos.hdr[1], x2 = pos.ws[0], y2 = pos.ws[1] + 220; return { ...DRAFT, views: { '2d': { ...DRAFT.views['2d'], pipes: { 'p-shop': ptsOf({ props: () => applyOverlay(AIR(), DRAFT) }, 'p-shop') } } }, y, x2, y2 } }
  test('方向键连挪框：走线和设备走得一样多，来回挪回到原样', async () => {
    const { y, x2, y2, ...draft } = bent(); const { cv } = await open({ draft })
    await addArea([pos.hdr[0] - 200, y - 200], [x2 + 200, y2 + 150], '全'); const before = await save(), P = V(before).pipes['p-shop']; expect(P.length).toBeGreaterThan(2)
    expect(inside(cv.props('layout').view2d, V(before).areas[0].rect).ids).toEqual(expect.arrayContaining(['hdr', SHOP.id]))
    for (let k = 0; k < 3; k++) await press0('ArrowRight')
    const o = await save(); expect(V(o).nodes.hdr[0] - V(before).nodes.hdr[0]).toBe(30); expect(V(o).pipes['p-shop']).toEqual(P.map(([a, b]) => [a + 30, b]))
    for (let k = 0; k < 3; k++) await press0('ArrowLeft'); expect(await save()).toEqual(before)
  })
  test('方向键连挪框：只带开始时在框里的，路过的设备不动', async () => {
    const { cv } = await open(), x = pos.ws[0] - 120; await addArea(A, Z, '车间'); const before = await save(), r = V(before).areas[0].rect
    expect(inside(cv.props('layout').view2d, r).ids).not.toContain('hdr'); const n = Math.ceil((r[0] - pos.hdr[0]) / 10) + 2; expect(n).toBeGreaterThan(2); expect(x).toBeGreaterThan(pos.hdr[0])
    for (let k = 0; k < n; k++) await press0('ArrowLeft')
    const o = await save(); expect(V(o).areas[0].rect[0]).toBe(r[0] - 10 * n); expect(V(o).nodes.hdr).toEqual(V(before).nodes.hdr); expect(V(o).nodes.ws[0]).toBe(V(before).nodes.ws[0] - 10 * n)
  })
  test('撤销后不留着标注的选中：Del 不会删到另一条', async () => {
    const { cv } = await open(); await addNote([300, 600], '甲'); await addNote([300, 700], '乙')
    $('twin-canvas').focus(); await down([305, 595]); await up(); expect(cv.props('mark')).toMatchObject({ i: 0 }); await press('Delete')
    await down([305, 695]); await up(); expect(cv.props('mark')).toMatchObject({ i: 0, text: '乙' })
    await press('z', { metaKey: true }); expect(cv.props('mark')).toBeNull(); await press('Delete'); expect(V(await save()).notes.map((n) => n.text)).toEqual(['甲', '乙'])
  })
  test('拖着文字按 ⌘Z：不撤销，接着拖完；图在手里换掉了：不报错，也不挪别的', async () => {
    const { cv } = await open(); await addNote([300, 600], '甲')
    await down([305, 595]); ptr(window, 'pointermove', screen([355, 595])); await settle(); await press('z', { metaKey: true }); await up(); expect(V(await save()).notes).toEqual([{ at: [350, 600], text: '甲', size: 'm' }])
    const L = applyOverlay(AIR(), DRAFT), w = mount(Canvas, { props: { layout: { ...L, view2d: { ...L.view2d, notes: [{ at: [300, 600], text: '甲' }] } } }, attachTo: document.body }); mounted.push(w); await settle()
    const s = w.find('svg').element, at = (p) => { const [x, y, vw] = s.getAttribute('viewBox').split(/[ ,]+/).map(Number); return { clientX: (p[0] - x) * W / vw, clientY: (p[1] - y) * W / vw } }
    w.element.getBoundingClientRect = $('twin-canvas').getBoundingClientRect; ptr(s, 'pointerdown', at([305, 597])); ptr(window, 'pointermove', at([355, 597])); await settle()
    await w.setProps({ layout: L }); await settle(); await up(); expect(w.emitted('markPick')).toBeTruthy(); expect(w.emitted('markMove')).toBeFalsy(); expect(cv.exists()).toBe(true)
  })
  test('输入法还没上屏时点画布：字不丢', async () => {
    await open(); await press('t'); await down([300, 600]); await up()
    const i = input(); i.dispatchEvent(new CompositionEvent('compositionstart')); i.value = '南门'; i.dispatchEvent(new InputEvent('input', { isComposing: true })); await settle()
    await down([300, 700]); await up(); i.dispatchEvent(new CompositionEvent('compositionend')); i.dispatchEvent(new Event('input')); await settle(); expect(V(await save()).notes.map((n) => n.text)).toEqual(['南门'])
  })
  test('右栏逐字打：空格打得进；选词时先不写进图', async () => {
    await open(); await addNote([300, 600], 'South'); const f = $('twin-mark-text'), put = async (o) => { f.dispatchEvent(new InputEvent('input', o)); await settle() }
    f.focus(); for (const c of ' no 2') { f.value += c; await put() } expect(f.value).toBe('South no 2'); expect(V(await save()).notes[0].text).toBe('South no 2')
    f.value += 'men'; await put({ isComposing: true }); expect(V(await save()).notes[0].text).toBe('South no 2'); f.value = 'South no 2门 '; f.dispatchEvent(new CompositionEvent('compositionend')); await settle(); f.blur(); await settle()
    expect(f.value).toBe('South no 2门'); expect(V(await save()).notes[0].text).toBe('South no 2门')
  })
  test('切到管道工具：标注不再选中；重新排布前说明标注留在原处', async () => {
    const { cv } = await open(); await addNote([300, 600], '甲'); await press('p'); expect(cv.props('mark')).toBeNull(); await press('Delete'); expect(V(await save()).notes).toHaveLength(1)
    document.querySelector('[aria-label^="重新自动排布"]').click(); await settle(); expect($('twin-editor-ask').textContent).toContain('文字和区域框留在原处')
  })
  test('重做、载入对方的版本之后也不留着标注的选中', async () => {
    const { cv } = await open(); await addNote([300, 600], '甲'); await addNote([300, 700], '乙'); const pick = async (y) => { await down([305, y]); await up() }
    await pick(595); await press('Delete'); await press('z', { metaKey: true }); await pick(595); expect(cv.props('mark')).toMatchObject({ i: 0, text: '甲' })
    await press('z', { metaKey: true, shiftKey: true }); expect(cv.props('mark')).toBeNull(); await press('Delete'); expect(V(await save()).notes.map((n) => n.text)).toEqual(['乙'])
    await pick(695); expect(cv.props('mark')).toMatchObject({ i: 0 })
    const theirs = { ...DRAFT, views: { '2d': { ...DRAFT.views['2d'], notes: [{ at: [300, 800], text: '别人的' }] } } }
    api.twinDraft = async () => ({ draft_rev: 9, mode: 'overlay', content: theirs })
    api.twinSaveDraft = vi.fn().mockRejectedValue(new ApiError(409, 'HTTP 409', 'draft_conflict', undefined, undefined, { message: '别人刚改过', draft_rev: 9, by: '李工', at: '2026-12-10T06:00:00Z' }))
    $('twin-mark-size').querySelector('[data-size="l"]').click(); await settle(); $('twin-save').click(); await settle(); $('twin-conflict-load').click(); await settle()
    expect($('twin-marks').textContent).toContain('别人的'); expect($('twin-mark')).toBeNull()
  })
  test('文字工具开着时点左栏的示意图元：回到选择工具，点画布放下的是图元', async () => {
    const { cv } = await open({ tpls: [{ name: 'manifold.block', label: '分气块', type: 'header' }] }); await press('t'); $('twin-lib-tiles').querySelector('[data-template]').dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 1 })); await settle(); expect($('twin-canvas').dataset.tool).toBe('select'); expect(cv.props('placing')).toBeTruthy()
  })
  test('字段写坏的文字、区域框：看板和编辑器都不报错，好的照画（#224 Codex 第 1 轮必须修）', async () => {
    const BAD = [{ toString: 0, valueOf: 0 }, Object.create(null), {}, [], [[]], true, () => 1, Symbol('x'), NaN, 1e999, null, 'x'], J = BAD.filter((v) => typeof v !== 'function' && typeof v !== 'symbol')
    const notes = [{ at: [10, 900], text: '好的' }, ...BAD.flatMap((v) => [{ at: [10, 10], text: 'n', size: v }, { at: [10, 10], text: 'n', anchor: v }, { at: v, text: 'n' }, { at: [v, 1], text: 'n' }, { at: [1, 1], text: v }, v])]
    const areas = [{ rect: [0, 0, 90, 90], label: '好框' }, ...BAD.flatMap((v) => [{ rect: [0, 0, 100, 100], label: v }, { rect: [0, 0, 100, 100], label: 'a', labelAt: v }, { rect: [0, 0, 100, 100], label: 'a', labelAt: [1, 2, v] }, { rect: [0, 0, 100, 100], label: 'a', labelAt: [v, v] }, { rect: v }, { rect: [0, 0, v, 1] }, v])]
    const view2d = { nodes: pos, notes, areas }, w = mount(TwinSchematic2D, { props: { layout: { ...AIR(), view2d } } }); mounted.push(w)
    expect(w.text()).toContain('好的'); expect(w.text()).toContain('好框'); expect(Object.values(frame2D({ ...AIR(), view2d })).every(Number.isFinite)).toBe(true)
    const { cv } = await open({ draft: { ...DRAFT, views: { '2d': { ...DRAFT.views['2d'], notes: [notes[0], ...J.map((v) => ({ at: [10, 10], text: 'n', size: v, anchor: v }))], areas: [areas[0], ...J.map((v) => ({ rect: [0, 100, 90, 90], label: v, labelAt: [1, 2, v] }))] } } } })
    expect($('twin-marks').textContent).toContain('好框'); await dbl([45, 100]); expect(cv.props('mark')?.kind).toBe('area'); expect(input()).not.toBeNull()
  })
  test('手写导入、内容是数字的文字照样显示（#224 Opus 第 1 轮建议）', () => {
    const w = mount(TwinSchematic2D, { props: { layout: { ...AIR(), view2d: { nodes: pos, notes: [{ at: [10, 900], text: 2 }, { at: [10, 900], text: 0 }] } } } }); mounted.push(w)
    expect(w.findAll('.tsc-note').map((n) => n.text())).toEqual(['2', '0'])
  })
  test('整幅图包住长标题；字号写错的按小号', () => {
    const L = { ...AIR(), view2d: { nodes: pos, areas: [{ rect: [3000, 0, 60, 60], label: 'WIDE WORKSHOP TITLE NUMBER 2' }], notes: [{ at: [0, 0], text: 'x', size: 'toString' }] } }, f = frame2D(L)
    expect(f.x + f.w).toBeGreaterThan(3010 + 28 * 12 * 0.6); expect(Object.values(f).every(Number.isFinite)).toBe(true); expect(noteBox(L.view2d.notes[0]).h).toBeCloseTo(15.6)
  })
})
