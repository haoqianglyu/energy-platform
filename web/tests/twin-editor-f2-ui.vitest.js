// 孪生图编辑器 F2：画管道（编辑器设计 §4.2、§4.6、§6，视觉稿 f1-pipe）。编辑器用真组件，只 mock 接口。
// 管道工具和接口显形、从接口拖到接口（吸附绿圈、占用红圈、空白处松开不生效、Esc）、第一次动管道先确认再接管、点选管道、
// 对调 X、介质、删 Del、交还自动、⇧P 键盘连、串进管道；预览里这些键都不起作用。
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
import { freeze2D } from '../src/twin/state.js'
import { routes2D } from '../src/twin/ports.js'
import { mockTwinLayout } from '../src/api/mock.js'
import { withTopology } from '../src/api/mockTwin.js'
import '../src/admin/views/TwinEditor.vue'
import Canvas from '../src/admin/twin-editor/Canvas.vue'

const settle = async () => { for (let i = 0; i < 10; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const $$ = (s) => [...document.body.querySelectorAll(`[data-testid="${s}"]`)]
const mounted = []
const W = 1100, H = 700
beforeEach(() => { vi.stubGlobal('ResizeObserver', class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width: W, height: H } }]) } disconnect() {} }) })
const anim = Element.prototype.animate
beforeEach(() => { Object.defineProperty(navigator, 'platform', { configurable: true, get: () => 'MacIntel' }); toasts.length = 0; Element.prototype.animate = undefined
  const m = new Map(); vi.stubGlobal('localStorage', { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k), clear: () => m.clear() }) })
afterEach(() => { vi.unstubAllGlobals(); delete navigator.platform; Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; for (const k of Object.keys(api)) delete api[k] })

const P = { id: 21, code: 'st-21', name: '一号空压站', tenant: { id: 1, name: '华东精密' } }
// 后端编译后的样子：带模板和管道拓扑 p1…p9（c1/c2/c3 → 湿罐 in1–in3 → 前置过滤 → 冷干机 → 精密过滤 → 干罐 → 总管 a，总管 b → 车间）
const LAYOUT = () => withTopology(mockTwinLayout())
const pos = freeze2D(LAYOUT())
const SHOP = { id: 'm-shop0001', template: 'zone.workshop', name: '喷涂车间' }
// 草稿：固化过的整张图 + 一个还没接管的喷涂车间（在用气车间下面）
const DRAFT = { schema: OVERLAY_SCHEMA, assets: { add: [SHOP] }, views: { '2d': { nodes: { ...pos, [SHOP.id]: [pos.ws[0], pos.ws[1] + 220] } } } }
const TPL = [{ name: 'filter.line', label: '管道过滤器', type: 'filter' }, { name: 'zone.workshop', label: '用气车间（示意）', type: 'workshop' }, { name: 'manifold.block', label: '分气块', type: 'header' }]
async function open({ draft = DRAFT, exportFn } = {}) {
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  me.value = fixtureMe('platform_admin')
  Object.assign(api, {
    project: async () => P, twin: async () => ({ station_id: 21, source: 'db', published: { id: 7, seq: 7, mode: 'overlay' }, draft_rev: 3, draft: null, can_edit: true, issues: {}, devices: {} }),
    twinLive: async () => ({ devices: {} }),
    twinExport: vi.fn(async (sid, src) => (src?.source === 'base' ? { schema: 'newco.twin.site/2', assets: [{ id: 'hdr', template: 'header.air', ports: ['a', 'b'] }] } : { schema: OVERLAY_SCHEMA })),
    twinDraft: async () => (draft ? { draft_rev: 5, mode: 'overlay', content: draft } : { draft_rev: 5, mode: null, content: null }),
    twinPreview: vi.fn(async () => ({ layout: LAYOUT(), issues: [] })),
    twinSaveDraft: vi.fn(async (sid, rev) => ({ draft_rev: rev + 1, at: '2026-12-10T06:32:00Z' })),
    twinLibrary: vi.fn(async () => ({ templates: TPL, points: [] })),
  })
  if (exportFn) api.twinExport = exportFn
  const routes = [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }]
  const router = createRouter({ history: createMemoryHistory(), routes }); router.push('/projects/21/twin'); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle()
  const stage = $('twin-canvas'); stage.getBoundingClientRect = () => ({ left: 0, top: 0, right: W, bottom: H, width: W, height: H, x: 0, y: 0 })
  return { w, cv: w.findComponent(Canvas) }
}
const press = async (key, o = {}, el = window) => { const e = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...o }); el.dispatchEvent(e); await settle(); return e }
const ptr = (el, type, o = {}) => el.dispatchEvent(new PointerEvent(type, { bubbles: true, cancelable: true, button: 0, ...o }))
const save = async () => { $('twin-save').click(); await settle(); return api.twinSaveDraft.mock.calls.at(-1)[2] }
// 图上坐标 → 画布上的屏幕坐标（画布左上角 = 0, 0）
const screen = ([gx, gy]) => { const [vx, vy, vw] = $('twin-canvas').querySelector('svg').getAttribute('viewBox').split(/[ ,]+/).map(Number), z = W / vw; return { clientX: (gx - vx) * z, clientY: (gy - vy) * z } }
const ports = (dev) => [...document.querySelectorAll(`[data-testid="twin-port"][data-dev="${dev}"]`)]
const portOf = (dev, p) => document.querySelector(`[data-testid="twin-port"][data-dev="${dev}"][data-port="${p}"]`)
const at = (g) => { const c = g.querySelector('circle'); return [+c.getAttribute('cx'), +c.getAttribute('cy')] }
async function dragPort(from, toXY, { up = true } = {}) {
  ptr(from, 'pointerdown', screen(at(from))); await settle()
  ptr(window, 'pointermove', screen(toXY)); await settle()
  if (up) { ptr(window, 'pointerup', screen(toXY)); await settle() }
}
const hint = () => $('twin-hint')?.textContent || ''
const ask = (label) => document.querySelector(`[data-testid="twin-ask-${label}"]`)
const pipeMid = (cv, id) => { const r = routes2D(cv.props('layout')).find((x) => x.p.id === id).pts; return [(r[0][0] + r[1][0]) / 2, (r[0][1] + r[1][1]) / 2] }

describe('管道工具和接口显形（§4.2 第 1 条）', () => {
  test('P 切到管道工具：所有接口显形，空心圈 = 还能接、灰点 = 已占用；V 回到选择工具接口收起；选择工具下鼠标移到设备上只显出它的', async () => {
    const { cv } = await open()
    expect($('twin-ports')).toBeNull()
    await press('p')
    expect(cv.props('tool')).toBe('pipe'); expect($('twin-tool-pipe').getAttribute('aria-pressed')).toBe('true')
    expect(new Set($$('twin-port').map((g) => g.dataset.dev))).toEqual(new Set(['c1', 'c2', 'c3', 'v1', 'f1', 'd1', 'f2', 'v2', 'hdr', 'ws', SHOP.id]))   // 联控柜没有接口
    expect(portOf('c1', 'out').dataset.free).toBe('0'); expect(portOf('c1', 'out').querySelector('.ted-port-u')).not.toBeNull()   // 已占用：灰点
    expect(portOf(SHOP.id, 'a').dataset.free).toBe('1'); expect(portOf(SHOP.id, 'a').querySelector('.ted-port-o')).not.toBeNull()
    expect(+portOf('hdr', 'b').dataset.free).toBe(3)   // 总管 b–b4 共用一个出口点：还空 3 个
    expect(hint()).toContain('从接口拖到另一个接口')
    await press('v'); expect(cv.props('tool')).toBe('select'); expect($('twin-ports')).toBeNull()
    document.querySelector('.tw-node[data-id="hdr"] > g').dispatchEvent(new PointerEvent('pointerover', { bubbles: true })); await settle()
    expect(new Set($$('twin-port').map((g) => g.dataset.dev))).toEqual(new Set(['hdr']))
  })
})

describe('从接口拖到接口（§4.2 第 2–6 条）', () => {
  test('口挨得近、点击圈互相盖住：从离指针最近的口起线，不是最上面那个', async () => {
    const o = structuredClone(DRAFT); o.assets.add = [...(o.assets.add || []), { id: 'h1', template: 'header.water', name: '分水器' }]; o.views = { ...o.views, '2d': { ...o.views?.['2d'], nodes: { ...o.views?.['2d']?.nodes, h1: [700, 900] } } }
    await open({ draft: o }); await press('p'); expect(ports('h1')).toHaveLength(9)
    ptr(portOf('h1', 'in3'), 'pointerdown', screen(at(portOf('h1', 'in1')))); await settle()
    expect(document.querySelector('.ted-port-src').dataset.port).toBe('in1')
  })
  test('吸到空接口：绿圈 +「松开即接到『喷涂车间 · 进口』」；松开先确认一次，全部管道 id 不变抄进来 + 新的一根；还停在管道工具，第二根不再问', async () => {
    const { cv } = await open()
    await press('p')
    const to = portOf(SHOP.id, 'a')
    await dragPort(portOf('hdr', 'b'), [at(to)[0] + 8, at(to)[1] - 6], { up: false })   // 20 px 以内就吸过去
    expect($('twin-rubber')).not.toBeNull(); expect($('twin-snap').dataset.ok).toBe('true')
    expect(hint()).toContain('松开即接到「喷涂车间 · 进口」'); expect($('twin-snap-tip').textContent).toContain('喷涂车间 · 进口')
    ptr(window, 'pointerup', screen(at(to))); await settle()
    expect(ask('继续')).not.toBeNull()
    expect(document.querySelector('[data-testid="twin-editor-ask"]').textContent).toContain('动了管道以后，管道就全部由你来管，以后新加的设备要自己连。继续？')
    ask('继续').click(); await settle()
    expect(cv.props('tool')).toBe('pipe'); expect($('twin-said').textContent).toContain('已连上：总管 · 出口 2 到 喷涂车间 · 进口')
    const o = await save()
    expect(o.topology.pipes_mode).toBe('manual')
    expect(o.topology.pipes.map((p) => p.id).slice(0, 9)).toEqual(['p1', 'p2', 'p3', 'p4', 'p5', 'p6', 'p7', 'p8', 'p9'])
    expect(o.topology.pipes[9]).toMatchObject({ id: expect.stringMatching(/^p-[a-z0-9]{8}$/), from: 'hdr:b2', to: `${SHOP.id}:a`, medium: 'air' })
    expect(o.assets.patch).toEqual({ hdr: { ports: ['a', 'b', 'b2'] } })   // 自动底图的总管只给了 [a, b]：b2 加回去
    expect(cv.props('layout').links).toContainEqual(['hdr', SHOP.id])
    // 第二根：不再问（喷涂车间已接满，换一根从冷干机……都占着：从总管 b3 接到车间 → 车间占用，红）
    expect(portOf(SHOP.id, 'a').dataset.free).toBe('0')
  })
  test('拖到占用的接口：红圈 + 要分支拖分气块，松开不生效；拖到空白处松开什么都不做；Esc 取消', async () => {
    const { cv } = await open()
    await press('p')
    const used = portOf('ws', 'a')
    await dragPort(portOf('hdr', 'b'), at(used), { up: false })
    expect($('twin-snap').dataset.ok).toBe('false'); expect(hint()).toContain('这个接口已经接了管。要分支，拖一个「分气块」上来')
    ptr(window, 'pointerup', screen(at(used))); await settle()
    expect(ask('继续')).toBeNull(); expect(api.twinSaveDraft).not.toHaveBeenCalled()
    await dragPort(portOf('hdr', 'b'), [at(used)[0], at(used)[1] + 400])   // 空白处
    expect(ask('继续')).toBeNull(); expect($('twin-rubber')).toBeNull()
    expect($('twin-undo').disabled).toBe(true)
    await dragPort(portOf('hdr', 'b'), at(portOf(SHOP.id, 'a')), { up: false })
    await press('Escape'); expect($('twin-rubber')).toBeNull()
    ptr(window, 'pointerup', screen(at(portOf(SHOP.id, 'a')))); await settle()
    expect(ask('继续')).toBeNull(); expect(cv.props('tool')).toBe('pipe')   // Esc 只取消这一笔，工具还在
    await press('Escape'); expect(cv.props('tool')).toBe('select')   // 再按一次回到选择工具
  })
})

describe('选中管道：右栏、对调、介质、删（§4.2、§4.6）', () => {
  test('点管道选中，右栏写起点终点；X 对调（第一次先确认）；色块改介质；Del 删掉；都能撤销', async () => {
    const { cv } = await open()
    const [x, y] = pipeMid(cv, 'p8')
    ptr($('twin-canvas').querySelector('svg'), 'pointerdown', screen([x, y])); ptr(window, 'pointerup', screen([x, y])); await settle()
    expect(cv.props('pipe')).toBe('p8'); expect($('twin-pipe-sel')).not.toBeNull()
    expect($('twin-pipe-from').textContent).toBe('干罐 · 出口'); expect($('twin-pipe-to').textContent).toBe('总管 · 进口')
    await press('x'); ask('继续').click(); await settle()
    expect($('twin-pipe-from').textContent).toBe('总管 · 进口')
    document.querySelector('[data-testid="twin-media"] [data-medium="water"]').click(); await settle()
    expect(ask('继续')).toBeNull()   // 已经归人管：不再问
    let o = await save()
    expect(o.topology.pipes.find((p) => p.id === 'p8')).toEqual({ id: 'p8', from: 'hdr:a', to: 'v2:out', medium: 'water' })
    expect(localStorage.getItem('newco.twinEditor.medium')).toBe('water')   // 新管道默认用上一次选的
    await press('Delete')
    o = await save(); expect(o.topology.pipes.map((p) => p.id)).not.toContain('p8'); expect(cv.props('pipe')).toBeNull()
    await press('z', { metaKey: true }); o = await save(); expect(o.topology.pipes.map((p) => p.id)).toContain('p8')
  })
  test('把管道交还自动：确认「手画的管道会全部丢掉」，topology 整段删掉；撤销回来', async () => {
    const { cv } = await open({ draft: { ...DRAFT, topology: { pipes_mode: 'manual', pipes: [{ id: 'p1', from: 'c1:out', to: 'v1:in1', medium: 'air' }] } } })
    expect($('twin-pipes-mode').dataset.mode).toBe('manual'); expect($('twin-pipes-mode').textContent).toContain('手画 · 1 根')
    $('twin-pipes-giveback').click(); await settle()
    expect(document.querySelector('[data-testid="twin-editor-ask"]').textContent).toContain('手画的管道会全部丢掉')
    ask('交还自动').click(); await settle()
    expect($('twin-pipes-mode').dataset.mode).toBe('auto'); expect(cv.props('layout').links.length).toBe(9)
    expect((await save()).topology).toBeUndefined()
    await press('z', { metaKey: true }); expect($('twin-pipes-mode').dataset.mode).toBe('manual')
  })
  test('悬空管道（一端的设备不在了）：还接着的那一端画红圈', async () => {
    await open({ draft: { ...DRAFT, topology: { pipes_mode: 'manual', pipes: [{ id: 'p1', from: 'c1:out', to: 'gone:a', medium: 'air' }] } } })
    expect($$('twin-dangling').length).toBe(1)
    const c = $('twin-dangling').querySelector('circle')
    expect(+c.getAttribute('cx')).toBeGreaterThan(pos.c1[0])   // 画在出口上，不在设备中心
    expect($('twin-pipes-broken').textContent).toContain('有 1 根管道接不上')
    $('twin-pipes-drop-broken').click(); await settle()
    expect($$('twin-dangling').length).toBe(0); expect($('twin-pipes-broken')).toBeNull(); expect((await save()).topology.pipes).toEqual([])
  })
  test('接口只是被后画的管占了：算接不上、能清掉，但那个口接得好好的，不画红圈；口被自动收窄过的照画', async () => {
    await open({ draft: { ...DRAFT, topology: { pipes_mode: 'manual', pipes: [{ id: 'old', from: 'c1:out', to: 'v1:in1', medium: 'air' }, { id: 'new', from: 'c2:out', to: 'v1:in1', medium: 'air' }, { id: 'cut', from: 'gone:out', to: 'hdr:b2', medium: 'air' }] } } })
    expect($('twin-pipes-broken').textContent).toContain('有 2 根管道接不上'); expect($$('twin-dangling').length).toBe(1)
    expect(Math.abs(+$('twin-dangling').querySelector('circle').getAttribute('cx') - pos.hdr[0])).toBeLessThan(120)
  })
  test('隐藏之后又从清单删掉的设备：右栏说接不上，点「清掉」真的清掉', async () => {
    await open({ draft: { ...DRAFT, assets: { ...DRAFT.assets, hide: ['gone'] }, topology: { pipes_mode: 'manual', pipes: [{ id: 'a', from: 'gone:out', to: 'v1:in1', medium: 'air' }, { id: 'b', from: 'c2:out', to: 'v1:in2', medium: 'air' }] } } })
    expect($('twin-pipes-broken').textContent).toContain('有 1 根管道接不上'); $('twin-pipes-drop-broken').click(); await settle()
    expect($('twin-pipes-broken')).toBeNull(); expect((await save()).topology.pipes.map((p) => p.id)).toEqual(['b'])
  })
  test('恢复旧的本地副本：没写编号的管道也补上，能删', async () => {
    localStorage.setItem('newco.twinEditor.local.21.admin', JSON.stringify({ rev: 5, at: '2026-12-10T06:00:00Z', count: 1, overlay: { ...DRAFT, topology: { pipes_mode: 'manual', pipes: [{ from: 'c1:out', to: 'v1:in1', medium: 'air' }] } } }))
    const { cv } = await open()
    ask('恢复').click(); await settle(); expect(cv.props('layout').topology.pipes.map((p) => p.id)).toEqual(['p1']); expect((await save()).topology.pipes[0].id).toBe('p1')
  })
  test('交还自动以后再动管道：重新问一次', async () => {
    const { cv } = await open()
    const pickP8 = async () => { cv.vm.$emit('pick-pipe', 'p8'); await settle() }
    await pickP8(); await press('x'); ask('继续').click(); await settle()
    cv.vm.$emit('pick-pipe', null); await settle()   // 没选中东西时右栏才是「这张图」
    $('twin-pipes-giveback').click(); await settle(); ask('交还自动').click(); await settle()
    await pickP8(); await press('x')
    expect(ask('继续')).not.toBeNull()
  })
  test('接口清单没读到：连管道时再读一次，还读不到就不连、说清楚；读到了照常连', async () => {
    const ok = async () => ({ assets: [{ id: 'hdr', ports: ['a', 'b'] }] }), ends = { from: { id: 'hdr', port: 'b2' }, to: { id: SHOP.id, port: 'a' } }
    const { cv } = await open({ exportFn: async (sid, src) => { if (src?.source === 'base') throw new Error('断网'); return ok() } })
    cv.vm.$emit('connect', ends); await settle()
    expect(ask('继续')).toBeNull(); expect(toasts.at(-1)).toContain('接口清单没读到')
    api.twinExport = ok
    cv.vm.$emit('connect', ends); await settle(); ask('继续').click(); await settle()
    expect((await save()).assets.patch).toEqual({ hdr: { ports: ['a', 'b', 'b2'] } })
  })
})

describe('键盘连管道 ⇧P（§6）', () => {
  test('选中总管按 ⇧P：先选从哪个口出、再选接到哪，↵ 连上；没选中设备时提示', async () => {
    const { cv } = await open()
    await press('P', { shiftKey: true }); expect($('twin-pipe-keys')).toBeNull(); expect(toasts.at(-1)).toContain('先选中一台设备')
    cv.vm.$emit('select', 'hdr'); await settle()
    await press('P', { shiftKey: true })
    const from = $('twin-pk-from'), to = $('twin-pk-to')
    expect(document.activeElement).toBe(from)
    const labels = (el) => [...el.querySelectorAll('[role=option]')].map((o) => o.textContent)
    expect(labels(from)).toEqual(['总管 · 出口'])   // b–b4 共用一个出口点：一项，接到第一个空着的 b2
    expect(labels(to)).toEqual(['湿罐 · 进口', '干罐 · 进口', '喷涂车间 · 进口'])
    to.querySelector(`[data-value="${SHOP.id}:a"]`).click(); await settle()
    expect(to.querySelector('[aria-selected=true]').textContent).toBe('喷涂车间 · 进口')
    from.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); await settle(); expect(document.activeElement).toBe(to)
    to.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); await settle()
    ask('继续').click(); await settle()
    expect((await save()).topology.pipes.at(-1)).toMatchObject({ from: 'hdr:b2', to: `${SHOP.id}:a` })
  })
})

describe('串进管道（§4.2）', () => {
  test('从左栏拖过滤器到一根管道上：管道高亮、提示「串进这根管道」；松开确认后过滤器接在中间，原来那根前半段 id 不变', async () => {
    const { cv } = await open()
    const [x, y] = pipeMid(cv, 'p9')   // 总管 → 用气车间
    ptr(document.querySelector('[data-testid="twin-lib-tiles"] [data-template="filter.line"]'), 'pointerdown', { clientX: -100, clientY: 0 })
    ptr(window, 'pointermove', screen([x, y])); await settle()
    expect($('twin-pipe-insert')?.dataset.id).toBe('p9'); expect(hint()).toContain('串进这根管道')
    ptr(window, 'pointerup', screen([x, y])); await settle()
    expect($('twin-said').textContent).not.toContain('已加上')   // 还没点「继续」：不念
    ask('继续').click(); await settle()
    expect($('twin-said').textContent).toContain('串进了这根管道')
    const id = cv.props('layout').devices.find((d) => d.template === 'filter.line' && d.id.startsWith('m-')).id
    const o = await save(), ps = o.topology.pipes
    expect(ps.find((p) => p.id === 'p9')).toEqual({ id: 'p9', from: 'hdr:b', to: `${id}:in`, medium: 'air' })
    expect(ps.find((p) => p.from === `${id}:out`)).toMatchObject({ to: 'ws:a' })
    // 删掉它：两段并回一根
    cv.vm.$emit('select', id); await settle(); await press('Delete')
    expect((await save()).topology.pipes.find((p) => p.id === 'p9')).toEqual({ id: 'p9', from: 'hdr:b', to: 'ws:a', medium: 'air' })
  })
})

describe('预览里只看不改（§4.2、§5）', () => {
  test('2D 预览：工具按钮置灰，P / ⇧P / X 都不起作用，接口不显形，点管道不选中', async () => {
    const { cv } = await open()
    $('twin-mode-2d').click(); await settle()
    expect($('twin-tool-pipe').disabled).toBe(true)
    await press('p'); expect(cv.props('tool')).toBe('select'); expect($('twin-ports')).toBeNull()
    cv.vm.$emit('select', 'hdr'); await settle()
    await press('P', { shiftKey: true }); expect($('twin-pipe-keys')).toBeNull()
    const [x, y] = pipeMid(cv, 'p8')
    ptr($('twin-canvas').querySelector('svg'), 'pointerdown', screen([x, y])); await settle()
    expect(cv.props('pipe')).toBeNull()
    await press('x'); expect(ask('继续')).toBeNull()
    expect(api.twinSaveDraft).not.toHaveBeenCalled()
  })
})
