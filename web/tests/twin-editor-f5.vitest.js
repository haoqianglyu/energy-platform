// 孪生图编辑器 F5（编辑器设计 §4.10）：手画图的老站、整份导入的图转成可编辑的，接着改。合并规则的前后端一致在 twin-editor-model.vitest.js（样例「F5 手画图」）。
import { describe, test, expect, vi, afterEach, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.reject(new Error(`没 mock：${String(k)}`))) }) }))
import { me } from '../src/admin/me.js'
import { applyOverlay, handOf, relayout, brokenPipes, takeover, unplacedIds, OVERLAY_SCHEMA } from '../src/admin/twin-editor/model.js'
import { routes2D, barRoute } from '../src/twin/ports.js'
import { templateChoices } from '../src/admin/twin-editor/library.js'
import { local } from '../src/admin/twin-editor/autosave.js'
import '../src/admin/views/TwinEditor.vue'

const read = (p) => JSON.parse(readFileSync(resolve(__dirname, p), 'utf8'))
const CH = read('fixtures/twin-chiller-01.json'), DOC = read('../../config/twin/st-chiller-01.json'), LAB = read('../../config/twin/st-lab-01.json')
const FX = read('../../tests/fixtures/twin_editor_cases.json')
const LAY = () => structuredClone(CH.layout)
const CONV = (o = {}) => ({ schema: OVERLAY_SCHEMA, base: DOC, topology: { pipes_mode: 'manual', pipes: DOC.topology.pipes }, views: { '2d': { pipes: DOC.views['2d'].pipes } }, ...o })

describe('合并', () => {
  test('冷站转完没动：2D 的坐标、图幅、母管、每根走线和原来一样；没有未摆放、没有断头管道', () => {
    const a = LAY(), x = applyOverlay(a, CONV())
    expect(x.view2d).toEqual(a.view2d); expect(routes2D(x).map((r) => [r.p.id, r.pts])).toEqual(routes2D(a).map((r) => [r.p.id, r.pts]))
    expect(unplacedIds(x, CONV(), { auto: a })).toEqual([]); expect(brokenPipes(CONV(), x, a)).toEqual([])
  })
  test('清掉全部手工位置：设备和走线都回到手画的样子，两头换过的管道不抄', () => {
    const a = LAY(), ov = CONV({ views: { '2d': { nodes: { ch1: [600, 386] }, pipes: { c1: DOC.views['2d'].pipes.c1 } } } })
    const o = relayout(ov, { auto: a, layout: applyOverlay(a, ov), freeze: () => ({}) })
    expect(o.views['2d']).toEqual({ pipes: DOC.views['2d'].pipes }); expect(applyOverlay(a, o).view2d).toEqual(a.view2d)
    const x = JSON.parse(JSON.stringify(CONV())); x.topology.pipes.find((p) => p.id === 'c3').to = 'ch2:condIn'
    const R = relayout(x, { auto: a, layout: a, freeze: () => ({}) }).views['2d'].pipes; expect(R).not.toHaveProperty('c3'); expect(R).toHaveProperty('c4')
  })
  test('走线全没了（都保不住、删光）：按自动走线画，不用手画图没挪过的坐标', () => {
    expect(applyOverlay(LAY(), CONV({ views: { '2d': { nodes: { ch1: [700, 480] } } } })).view2d.pipes).toBeUndefined()
  })
  test('接在母管上的管道退回自动走线：照样画得出来、横平竖直、一头落在母管上、一头贴着设备；看板上没归人管的图不变', () => {
    const doc = applyOverlay(LAY(), CONV({ views: { '2d': { nodes: { ct1: [300, 260], ch1: [1300, 100] } } } })), R = new Map(routes2D(doc).map((r) => [r.p.id, r.pts]))
    expect(R.size).toBe(22)
    for (const p of doc.topology.pipes) for (const [id, q] of [[p.a[0], R.get(p.id)[0]], [p.b[0], R.get(p.id).at(-1)]]) {
      const b = doc.view2d.bars[id]; if (b) { expect(q[1], p.id).toBe(b[0][1]); expect(q[0]).toBeGreaterThanOrEqual(b[0][0]); expect(q[0]).toBeLessThanOrEqual(b[1][0]) }
      R.get(p.id).slice(1).forEach((c, i) => expect(c[0] === R.get(p.id)[i][0] || c[1] === R.get(p.id)[i][1], p.id).toBe(true))
    }
    const bare = LAY(); delete bare.view2d.pipes; const on = (r) => bare.view2d.bars[r.p.a[0]] || bare.view2d.bars[r.p.b[0]]
    expect(routes2D(bare).some(on)).toBe(false)
  })
  test('barRoute：正对着直连，够不着折一下，母管对母管，画不了的不猜', () => {
    const H = { bar: [[0, 100], [200, 100]] }, box = (x, y) => ({ x, y, w: 40, h: 20 })
    expect(barRoute(H, box(50, 200))).toEqual([[50, 100], [50, 190]]); expect(barRoute(box(50, 20), H)).toEqual([[50, 30], [50, 100]])
    expect(barRoute(H, box(300, 200))).toEqual([[200, 100], [200, 145], [300, 145], [300, 190]])
    expect(barRoute(H, { bar: [[100, 300], [400, 300]] })).toEqual([[150, 100], [150, 300]])
    expect(barRoute({ bar: [[100, 0], [100, 200]] }, box(300, 50))).toEqual([[100, 50], [280, 50]])
    expect(barRoute(H, box(300, 110))).toEqual([[200, 100], [300, 100]]); expect(barRoute(H, box(50, 110))).toBeNull()   // 设备的边和母管齐平：够不着直直接过去，够得着没有线可画
    expect(barRoute(H, { bar: [[500, 0], [500, 90]] })).toBeNull(); expect(barRoute(H, undefined)).toBeNull()
  })
  test('管道归人管以后，3D 用的实际接口（pa / pb）和服务端编译的一样：冷站、实验台（内含件落在宿主上）、画过管的空压站', () => {
    const ends = (l) => l.topology.pipes.map((p) => [p.id, p.pa, p.pb]), lab = read('fixtures/twin-lab-01.json').layout
    expect(ends(applyOverlay(LAY(), CONV()))).toEqual(ends(LAY()))
    const lv = { schema: OVERLAY_SCHEMA, base: LAB }; expect(ends(applyOverlay(lab, takeover(lv, applyOverlay(lab, lv))))).toEqual(ends(lab))
    const air = structuredClone(FX.stations['st-demo-01']), m = takeover({ schema: OVERLAY_SCHEMA }, air)
    for (const p of applyOverlay(air, m).topology.pipes) { expect(p.pa, p.id).toEqual(p.a); expect(p.pb, p.id).toEqual(p.b) }
  })
  test('自动接通隐藏设备两头的管道也带 pa / pb（少了 3D 预览会报错）', () => {
    const air = structuredClone(FX.stations['st-demo-01']), ids = air.devices.map((d) => d.id); let n = 0
    for (const id of ids) for (const p of applyOverlay(air, { schema: OVERLAY_SCHEMA, assets: { hide: [id] } }).topology.pipes) if (p.id.includes('+')) { n++; expect([p.pa, p.pb]).toEqual([p.a, p.b]) }
    expect(n).toBeGreaterThan(0)
  })
  test('只有一部分管道存了走线的手画图：转完走线原样；挪一台，接它的退回自动；接管管道时存着的走线抄过来', () => {
    const a = LAY(); delete a.view2d.pipes.p3; const ov = { schema: OVERLAY_SCHEMA, base: DOC }, x = applyOverlay(a, ov)
    expect(x.view2d).toEqual(a.view2d)
    const mv = applyOverlay(a, { ...ov, views: { '2d': { nodes: { cwp1: [700, 700] } } } }); expect(mv.view2d.pipes.c3).toBeUndefined(); expect(mv.view2d.pipes.c4).toEqual(a.view2d.pipes.c4); expect(mv.view2d.pipes.c1).toEqual(a.view2d.pipes.c1)
    expect(routes2D(mv).some((r) => r.p.id === 'c3')).toBe(true)
    expect(takeover(ov, x).views['2d'].pipes).toEqual(a.view2d.pipes); expect(takeover(CONV(), x).views['2d'].pipes).toEqual(DOC.views['2d'].pipes)
  })
  test('隐藏中间一台、前后自动接通：走线接成一根；挪了一头，这根退回自动，不留在原地', () => {
    const a = structuredClone(FX.stations['hand:st-lab-01']), P = Object.fromEntries(a.topology.pipes.map((p) => [p.id, p])), [x, m, z] = [P.g1.a[0], P.g1.b[0], P.g2.b[0]]
    a.view2d = { nodes: { [x]: [350, 100], [m]: [550, 100], [z]: [750, 100] }, pipes: { g1: [[350, 100], [550, 100]], g2: [[550, 100], [750, 100]] } }
    const ov = { schema: OVERLAY_SCHEMA, base: LAB, assets: { hide: [m] } }; expect(applyOverlay(a, ov).view2d.pipes).toEqual({ 'g1+g2': [[350, 100], [750, 100]] })
    expect(applyOverlay(a, { ...ov, views: { '2d': { nodes: { [x]: [1200, 900] } } } }).view2d.pipes).toEqual({})
  })
  test('文件里写死了工艺连线的图：自动接通以后连线照旧，不按管道重算', () => {
    const a = LAY(), base = { ...DOC, links: [['chwp2', 'ch2']] }; a.links = [['chwp2', 'ch2']]
    expect(applyOverlay(a, { schema: OVERLAY_SCHEMA, base, assets: { hide: ['cwp1'] } }).links).toEqual([['chwp2', 'ch2']])
  })
  test('接长母管的旧线：设备挪过以后接管管道，不抄旧线，按母管重新走', () => {
    const a = LAY(), ov = { schema: OVERLAY_SCHEMA, base: DOC, views: { '2d': { nodes: { ch1: [300, 700] } } } }, x = applyOverlay(a, ov); expect(x.view2d.pipes.p5).toEqual(DOC.views['2d'].pipes.p5)
    const t = takeover(ov, x); expect(t.views['2d'].pipes).not.toHaveProperty('p5'); expect(t.views['2d'].pipes).toHaveProperty('p6')
    const r = routes2D(applyOverlay(a, t)).find((q) => q.p.id === 'p5').pts; expect(r[0]).toEqual([300, 647]); expect(r.at(-1)[1]).toBe(a.view2d.bars.sh[0][1])
  })
  test('一体机（机内有储气罐）不给换模板，别的照常', () => {
    const T = [{ name: 'compressor.screw', type: 'compressor', model: {} }, { name: 'tank.vertical', type: 'tank', model: {} }]
    expect(templateChoices(T, { type: 'compressor' }, 'compressor.oilfree', true)).toEqual([]); expect(templateChoices(T, { type: 'compressor' }, 'compressor.oilfree', false).length).toBe(2)
  })
  test('handOf：只认 schema 2 整份文档', () => { for (const b of [undefined, null, [], {}, { schema: 'newco.twin.site/2' }, { version: 1, devices: [] }]) expect(handOf({ base: b })).toBeNull(); expect(handOf(CONV())).toBe(DOC) })
  test('实验台接管管道：接在 3D 部件上的管道不算断头', () => {
    const a = structuredClone(FX.stations['hand:st-lab-01']), ov = { schema: OVERLAY_SCHEMA, base: LAB }, m = takeover(ov, applyOverlay(a, ov))
    expect(m.topology.pipes.length).toBe(LAB.topology.pipes.length); expect(brokenPipes(m, applyOverlay(a, m), a)).toEqual([])
  })
})

const settle = async () => { for (let i = 0; i < 10; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const mounted = [], anim = Element.prototype.animate
beforeEach(() => { Element.prototype.animate = undefined; for (const f of [toast, toast.success, toast.error]) f.mockClear(); vi.stubGlobal('ResizeObserver', class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width: 1100, height: 700 } }]) } disconnect() {} }) })
afterEach(() => { vi.unstubAllGlobals(); Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; for (const k of Object.keys(api)) delete api[k]; globalThis.localStorage?.clear?.() })
/** 一个假后端：src 客户现在看到的来源；draft 现在的草稿 */
async function open({ source = 'repo', draft = null, published = null, unplaced = 0, role = 'platform_admin', ...o } = {}) {
  window.matchMedia = (m) => ({ matches: false, media: m, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }); me.value = fixtureMe(role)
  const s = { rev: 3, draft }
  Object.assign(api, { project: async () => ({ id: 22, code: 'st-chiller-01', name: '冷站', tenant: { id: 1, name: '实验室' } }),
    twin: async () => ({ station_id: 22, source, published, draft_rev: s.rev, draft: s.draft && { mode: s.draft.mode, by: '我', at: '2026-12-15T06:00:00Z', changes: 1 }, can_edit: role === 'platform_admin', issues: {}, devices: { unplaced } }),
    twinLive: async () => structuredClone(CH.live), twinDraft: async () => ({ draft_rev: s.rev, mode: s.draft?.mode ?? null, content: s.draft?.content ?? null, at: '2026-12-15T06:00:00Z' }),
    twinExport: async () => DOC, twinPreview: vi.fn(async () => ({ layout: LAY(), issues: [] })), twinLibrary: async () => ({ templates: [], points: [] }),
    twinConvert: vi.fn(async () => { s.rev++; s.draft = { mode: 'overlay', content: CONV() }; return { saved: true, draft_rev: s.rev } }),
    twinSaveDraft: vi.fn(async (sid, rev) => ({ draft_rev: (s.rev = rev + 1), at: '2026-12-15T06:32:00Z' })), ...o })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }] })
  router.push('/projects/22/twin'); await router.isReady()
  mounted.push(mount({ render: () => h(RouterView) }, { attachTo: document.body, global: { plugins: [router] } })); await settle()
  return s
}
const click = async (id) => { $(id).click(); await settle() }

describe('画布', () => {
  test('读数卡里的温湿度、配电柜不参与选框和小地图；流量计、冷机照常；文案不说「自动图」', async () => {
    await open({ draft: { mode: 'overlay', content: CONV() } })
    const ids = mounted.at(-1).findComponent({ name: 'Canvas' }).vm.$.setupState.boxes.map((b) => b.id)
    for (const k of ['env', 'pm']) expect(ids).not.toContain(k)
    for (const k of ['fmcw', 'fmchw', 'ch1', 'cwp1']) expect(ids).toContain(k)
    expect($('twin-base').textContent).toBe('基于手画图'); expect($('twin-relayout').textContent).toContain('回到手画的位置')
    const cv = mounted.at(-1).findComponent({ name: 'Canvas' }); cv.vm.$emit('move', 'ch1', [600, 386]); await settle(); expect(cv.props('layout').view2d.pipes.c3.length).toBe(4)
    await click('twin-relayout'); await click('twin-ask-回到原来的位置')   // 设备和线一起回去，线不再跟一次
    expect(cv.props('layout').view2d.nodes).toEqual(DOC.views['2d'].nodes); expect(cv.props('layout').view2d.pipes).toEqual(DOC.views['2d'].pipes); expect($('twin-relayout').disabled).toBe(true)
  })
})

describe('旋转（F6）', () => {
  const press = async (key, o = {}) => { window.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...o })); await settle() }
  const canvas = () => mounted.at(-1).findComponent({ name: 'Canvas' }), at = (k) => canvas().props('layout').view2d.nodes[k]
  test('选中一台泵：右栏、浮条、⇧R 各转一次，接着的走线回到自动；⌘Z 撤销；存进草稿', async () => {
    await open({ draft: { mode: 'overlay', content: CONV() } }); expect(at('chwp1')).toEqual([520, 505, -90])
    await press('R', { shiftKey: true }); expect(toast.mock.calls.at(-1)[0]).toContain('先选中'); expect(canvas().props('tool')).toBe('select')
    canvas().vm.$emit('select', 'chwp1'); await settle(); expect($('twin-rotate').textContent).toContain('现在 270°')
    await click('twin-rotate'); expect(at('chwp1').slice(0, 2)).toEqual([520, 505]); expect(at('chwp1')[2] || 0).toBe(0); expect($('twin-rotate').textContent).not.toContain('现在')
    expect(canvas().props('layout').view2d.pipes).not.toHaveProperty('p3'); expect(toast.mock.calls.at(-1)[0]).toContain('手工走线回到自动')
    await click('twin-mini-rotate'); expect(at('chwp1')[2]).toBe(90); await press('R', { shiftKey: true, repeat: true }); expect(at('chwp1')[2]).toBe(90); expect(canvas().props('tool')).toBe('select')
    await click('twin-save'); expect(api.twinSaveDraft.mock.calls.at(-1)[2].views['2d'].nodes.chwp1).toEqual([520, 505, 90])
    await press('z', { metaKey: true }); await press('z', { metaKey: true }); expect(at('chwp1')).toEqual([520, 505, -90]); expect(canvas().props('layout').view2d.pipes).toEqual(DOC.views['2d'].pipes)
  })
  test('断头的管道：红圈跟着转', async () => {
    const pipes = DOC.topology.pipes.map((p) => (p.id === 'p3' ? { ...p, to: 'ch1:nope' } : p)); await open({ draft: { mode: 'overlay', content: CONV({ topology: { pipes_mode: 'manual', pipes } }) } })
    const c = () => canvas().props('dangling').map((q) => [q.x, q.y]), before = c(); expect(before).toEqual([[520, 475]])
    canvas().vm.$emit('rotate', ['chwp1']); await settle(); expect(c()).toEqual([[550, 505]])
  })
  test('预览里按 ⇧R 不转', async () => {
    await open({ draft: { mode: 'overlay', content: CONV() } }); canvas().vm.$emit('select', 'chwp1'); await settle(); await click('twin-mode-2d'); await press('R', { shiftKey: true })
    await click('twin-mode-edit'); expect(at('chwp1')).toEqual([520, 505, -90])
  })
  test('冷机不能转：没有按钮，⇧R 说明原因；几台一起转时跳过', async () => {
    await open({ draft: { mode: 'overlay', content: CONV() } }); canvas().vm.$emit('select', 'ch1'); await settle(); expect($('twin-rotate')).toBeNull(); expect($('twin-mini-rotate')).toBeNull()
    await press('R', { shiftKey: true }); expect(toast.mock.calls.at(-1)[0]).toContain('不能转'); expect(at('ch1')).toEqual(DOC.views['2d'].nodes.ch1)
    canvas().vm.$emit('group', ['ch1', 'cwp1', 'cwp2']); await settle(); await press('R', { shiftKey: true })
    expect([at('cwp1')[2], at('cwp2')[2]]).toEqual([180, 180]); expect(at('ch1')).toEqual(DOC.views['2d'].nodes.ch1); expect(toast.mock.calls.at(-1)[0]).toContain('1 个不能转')
  })
})

describe('编辑器入口', () => {
  test('文件管的站：说明里有按钮，先确认再转；转完直接能改，底图读 base，管道不给「交还自动」', async () => {
    await open({ unplaced: 2 }); expect($('twin-canvas')).toBeNull(); await click('twin-convert')
    const t = $('twin-editor-ask').textContent; expect(t).toContain('发布之前客户看到的不变'); expect(t).toContain('没画的 2 台'); expect(t).not.toContain('被替换'); expect(api.twinConvert).not.toHaveBeenCalled()
    await click('twin-ask-转'); expect(api.twinConvert).toHaveBeenCalledWith(22, { draft_rev: 3 }); expect($('twin-save')).not.toBeNull(); expect($('twin-convert')).toBeNull()
    expect(api.twinPreview.mock.calls.some(([, q]) => q.source === 'base')).toBe(true); expect(document.body.textContent).toContain('手画 · 22 根'); expect($('twin-pipes-giveback')).toBeNull()
    const cv = mounted.at(-1).findComponent({ name: 'Canvas' }); expect(cv.props('layout').view2d.nodes).toEqual(DOC.views['2d'].nodes)
    cv.vm.$emit('move', 'ct1', [700, 80]); await settle(); await click('twin-save')
    const c = api.twinSaveDraft.mock.calls.at(-1)[2]; expect(c.base).toEqual(DOC); expect(c.views['2d'].nodes.ct1.slice(0, 2)).toEqual([700, 80])
  })
  test('旧格式转完有和原来不一样的：说清楚哪几处；都一样就只说转好了', async () => {
    await open({ twinConvert: async () => ({ saved: true, issues: [{ level: 'warn', code: 'convert_changed', msg: '货架、插座：没有对应的图元，改用读数卡片画' }, { level: 'warn', code: 'unbound_point', msg: 'x' }] }) })
    await click('twin-convert'); await click('twin-ask-转')
    expect(toast).toHaveBeenCalledWith('转好了。有 1 处和原来不一样', expect.objectContaining({ description: '货架、插座：没有对应的图元，改用读数卡片画' })); expect(toast.success).not.toHaveBeenCalled()
  })
  test('选中一体机：没有模板下拉，说明原因；别的设备有下拉', async () => {
    const inside = () => { const l = LAY(); Object.assign(l.devices.find((d) => d.id === 'env'), { part_of: 'ch1', model3d: null }); return l }
    await open({ draft: { mode: 'overlay', content: CONV() }, twinPreview: async () => ({ layout: inside(), issues: [] }), twinLibrary: async () => ({ points: [], templates: [{ name: 'chiller.screw', label: '螺杆机', type: 'chiller', ports: [], points: [], model: {} }, { name: 'pump.vsd', label: '水泵', type: 'pump', ports: [], points: [], model: {} }] }) })
    const cv = mounted.at(-1).findComponent({ name: 'Canvas' }); cv.vm.$emit('select', 'ch1'); await settle(); expect($('twin-template')).toBeNull(); expect($('twin-template-host').textContent).toContain('不能换模板')
    cv.vm.$emit('select', 'ch2'); await settle(); expect($('twin-template')).not.toBeNull(); expect($('twin-template-host')).toBeNull()
    cv.vm.$emit('hide', 'env'); await settle(); cv.vm.$emit('select', 'ch1'); await settle(); expect($('twin-template')).toBeNull(); expect($('twin-template-host')).not.toBeNull()   // 先隐藏机内的罐也绕不过
  })
  test('转过、还没发布：再打开直接是编辑器（客户看到的还是文件）', async () => { await open({ draft: { mode: 'overlay', content: CONV() } }); expect($('twin-save')).not.toBeNull() })
  test('文件管的站有一份老的改动层草稿：不能直接改，确认里说会被替换', async () => {
    await open({ draft: { mode: 'overlay', content: { schema: OVERLAY_SCHEMA } } }); await click('twin-convert'); expect($('twin-editor-ask').textContent).toContain('现在的草稿会被替换')
  })
  test('整份导入的草稿：顶部的说明里转，说的是这份草稿', async () => {
    await open({ source: 'auto', draft: { mode: 'full', content: DOC } }); expect($('twin-full-banner')).not.toBeNull(); await click('twin-convert')
    expect($('twin-editor-ask').textContent).toContain('这份导入的草稿'); await click('twin-ask-转'); expect($('twin-full-banner')).toBeNull(); expect($('twin-save')).not.toBeNull()
  })
  test('转不了：说清楚原因，还停在原来的地方', async () => {
    await open({ twinConvert: async () => { throw Object.assign(new Error('422'), { code: 'twin_invalid', items: [{ level: 'error', msg: '悬空管道 P-7' }] }) } }); await click('twin-convert'); await click('twin-ask-转')
    expect(toast.error.mock.calls.at(-1)[0]).toContain('悬空管道 P-7'); expect($('twin-convert')).not.toBeNull()
  })
  test('本机有没保存上的改动、但底图换过了：说一声、能下载，不悄悄丢掉', async () => {
    const r = vi.spyOn(local, 'read').mockReturnValue({ overlay: { schema: OVERLAY_SCHEMA, assets: { hide: ['ch1'] } }, at: '2026-12-15T05:00:00Z', count: 4 }), c = vi.spyOn(local, 'clear')
    const u = vi.fn(() => 'blob:x'), o = [URL.createObjectURL, URL.revokeObjectURL]; URL.createObjectURL = u; URL.revokeObjectURL = () => {}
    try {
      await open({ draft: { mode: 'overlay', content: CONV() } }); expect($('twin-editor-ask').textContent).toContain('4 处改动'); expect($('twin-editor-ask').textContent).toContain('恢复不了'); expect($('twin-ask-恢复')).toBeNull(); expect(c).not.toHaveBeenCalled()
      await click('twin-ask-下载后清掉'); expect(u).toHaveBeenCalledTimes(1); expect(c).toHaveBeenCalled(); expect($('twin-editor-ask')?.dataset.state ?? 'closed').toBe('closed')
    } finally { r.mockRestore(); c.mockRestore(); [URL.createObjectURL, URL.revokeObjectURL] = o }
  })
  test('只读账号没有这个按钮', async () => { await open({ role: 'viewer' }); expect($('twin-convert')).toBeNull() })
})
