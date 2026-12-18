// 孪生图编辑器 F4c（编辑器设计 §4.4、§4.7）：换模板（先说会丢什么）、压力带四个数、问题清单「去解决」。
import { describe, test, expect, vi, afterEach, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { readFileSync } from 'node:fs'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.reject(new Error(`没 mock：${String(k)}`))) }) }))
import { me } from '../src/admin/me.js'
import { OVERLAY_SCHEMA, applyOverlay, setTemplate, templateLoss, setBand, parseBand, giveBackPipes, allowedPorts, addElement, takeover, restoreNode } from '../src/admin/twin-editor/model.js'
import { fixKey, openPort, previewLive } from '../src/admin/twin-editor/bind.js'
import { typesOf, templateChoices } from '../src/admin/twin-editor/library.js'
import { mockTwinLayout, mockTwinLive } from '../src/api/mock.js'
import { withTopology, twinApi } from '../src/api/mockTwin.js'
import TwinIssues from '../src/admin/components/TwinIssues.vue'
import '../src/admin/views/TwinEditor.vue'
import { setChoice, valOf } from './choice-helper.js'

const LIB0 = twinApi('GET', '/admin/projects/31/twin/library', new URLSearchParams(), null, { caps: { twin_layout: { access: 'rw', scope: 'platform' } } },
  { stationOf: (id) => ({ id, code: 's', agent_id: 1 }), layout: mockTwinLayout, live: mockTwinLive }).json
const CARD = { name: 'generic.card', label: '通用设备（读数卡片）', type: 'sensor', ports: [], points: [{ key: 'p_kw', label: '有功功率', unit: 'kW' }], extra_points: true, band: false, model: { type: 'controlCabinet', params: { width: 600 } } }
const LIB = { ...LIB0, templates: [...LIB0.templates, CARD, { name: 'pump.vsd', label: '变频水泵', type: 'pump', ports: ['suction', 'discharge'], points: [], extra_points: false, band: false, model: { type: 'pump' } }, { name: 'tank.integrated', label: '储气罐（机组自带）', type: 'tank', ports: ['in', 'out'], points: [], extra_points: false, band: true, model: null }] }
const AUTO = () => withTopology(mockTwinLayout()), T = typesOf(LIB.templates), dev = (lay, id) => lay.devices.find((d) => d.id === id)
const OV = (o = {}) => ({ schema: OVERLAY_SCHEMA, ...o })
const swap = (ov, id, name, a = AUTO()) => setTemplate(ov, id, name, { auto: a, layout: applyOverlay(a, ov, T) }, T)
const B = { low_mpa: 0.5, load_mpa: 0.6, unload_mpa: 0.7, high_mpa: 0.8 }

describe('换模板', () => {
  test('写 template 和 ports: null，没有的测点解除；换回来什么都不留', () => {
    const a = AUTO(), x = swap(Object.freeze(OV()), 'c1', 'filter.line')
    expect(x).toEqual(OV({ assets: { patch: { c1: { template: 'filter.line', ports: null } } }, bindings: { c1: { p_kw: null } } }))
    expect(dev(applyOverlay(a, x, T), 'c1')).toMatchObject({ type: 'filter', template: 'filter.line', points: {} })
    expect(swap(x, 'c1', 'compressor.screw')).toEqual(OV())
    expect(swap(OV(), 'c1', 'compressor.screw')).toEqual(OV()); expect(swap(OV(), 'c1', '没有这个')).toEqual(OV())
  })
  test('换之前自己解除的，换回来仍是解除；自己绑的、新模板没有的去掉', () => {
    const off = OV({ bindings: { c1: { p_kw: null } } })
    expect(swap(swap(off, 'c1', 'generic.card'), 'c1', 'compressor.screw')).toEqual(off)
    expect(swap(OV({ bindings: { f2: { dp: 'ai8-01:dp_f2' } } }), 'f2', 'valve.vent').bindings).toBeUndefined()
  })
  test('换成通用卡片：标准测点照留；模板不认识的带上名称和单位', () => {
    const x = swap(OV({ bindings: { c1: { energy: 'meter-c1:energy_imp_kwh' } } }), 'c1', 'generic.card'), d = dev(applyOverlay(AUTO(), x, T), 'c1')
    expect(x.bindings.c1).toEqual({ energy: { point: 'meter-c1:energy_imp_kwh', label: '有功总电能', unit: 'kWh' } })
    expect(d.points.p_kw.point).toBe('meter-c1:p_total'); expect(d.values_meta).toMatchObject({ p_kw: { label: '有功功率', unit: 'kW' }, energy: { label: '有功总电能', unit: 'kWh' } })
    expect(d.model3d).toEqual(CARD.model)   // 3D 预览跟着换
  })
  test('通用卡片换成别的、再换回来：原来自动绑的还给自动；改过名称的留着', () => {
    const a = JSON.parse(readFileSync('../tests/fixtures/twin_editor_cases.json')).stations['st-chiller-01'], ty = { ...T, 'lora_gw.indoor': { type: 'card', label: '网关', points: [], extra: true } }
    const go = (ov, name) => setTemplate(ov, 'ai-chw', name, { auto: a, layout: applyOverlay(a, ov, ty) }, ty), x = go(OV(), 'lora_gw.indoor'); expect(Object.keys(x.bindings['ai-chw']).length).toBeGreaterThan(0)
    expect(go(x, 'generic.card')).toEqual(OV())
    const k = Object.keys(x.bindings['ai-chw'])[0], y = structuredClone(x); y.bindings['ai-chw'][k].label = '改过的'; expect(Object.keys(go(y, 'generic.card').bindings['ai-chw'])).toEqual([k])
  })
  test('手画的管道：接口没了的连走线一起删，接口名一样的留着；templateLoss 数得对', () => {
    const a = AUTO(), L0 = applyOverlay(a, OV(), T), m = takeover(OV(), L0), f = m.topology.pipes.find((p) => p.to.startsWith('f1:')), tk = m.topology.pipes.filter((p) => /^v1:/.test(p.from) || /^v1:/.test(p.to))
    m.views = { '2d': { pipes: { [tk[0].id]: [[0, 0], [9, 0]], [f.id]: [[0, 0], [9, 0]] } } }
    const x = swap(swap(m, 'f1', 'dryer.refrigerated'), 'v1', 'filter.line'), left = x.topology.pipes.map((p) => p.id)
    expect(left).toContain(f.id); expect(x.views?.['2d']?.pipes?.[f.id]).toBeUndefined()   // 冷干机比过滤器宽，接口挪了位置：管道留着，走线回到自动
    expect(templateLoss(m, swap(m, 'f1', 'dryer.refrigerated'), applyOverlay(a, m, T), applyOverlay(a, swap(m, 'f1', 'dryer.refrigerated'), T), 'f1', T)).toMatchObject({ pipes: 0, routes: 1 })
    const gone = tk.filter((p) => !left.includes(p.id)); expect(gone.length).toBeGreaterThan(0); expect(gone.every((p) => p.to.startsWith('v1:in'))).toBe(true); expect(x.views?.['2d']?.pipes?.[tk[0].id]).toBeUndefined()
    expect(templateLoss(m, swap(m, 'v1', 'filter.line'), applyOverlay(a, m, T), applyOverlay(a, swap(m, 'v1', 'filter.line'), T), 'v1', T)).toMatchObject({ pipes: gone.length, binds: ['压力'] })
  })
  test('连着隐藏设备的管道也算在「去掉」里', () => {
    const a = AUTO(), m = takeover(OV(), applyOverlay(a, OV(), T)); m.assets = { hide: ['c1'] }
    const n = swap(m, 'v1', 'filter.line'); expect(templateLoss(m, n, applyOverlay(a, m, T), applyOverlay(a, n, T), 'v1', T)).toMatchObject({ pipes: 3, hid: 1 })
  })
  test('自己绑的点：通用卡片上补的名称单位，换回来还原；改过的名称留着', () => {
    const own = OV({ bindings: { c1: { energy: 'meter-c1:energy_imp_kwh' } } }), x = swap(own, 'c1', 'generic.card')
    expect(x.bindings.c1.energy).toMatchObject({ point: 'meter-c1:energy_imp_kwh' }); expect(swap(x, 'c1', 'compressor.screw')).toEqual(own)
    const y = structuredClone(x); y.bindings.c1.energy.label = '一号机电能'
    expect(swap(y, 'c1', 'compressor.screw').bindings.c1.energy).toMatchObject({ label: '一号机电能' })
  })
  test('恢复隐藏的设备：接口按换过的模板算，不挤掉后来画的', () => {
    const a = AUTO(), m = swap(takeover(OV(), applyOverlay(a, OV(), T)), 'f2', 'pump.vsd')
    m.assets.hide = ['c1']; m.topology.pipes.push({ id: 'z', from: 'f2:discharge', to: 'v1:in1', medium: 'air' })   // c1 隐藏期间，v1 的进口接了别的
    const ids = restoreNode(m, 'c1', undefined, a, undefined, T).topology.pipes.map((x) => x.id); expect(ids).toContain('z'); expect(ids).not.toContain('p1')
  })
  test('交还自动时换过模板的 ports: null 留着、加宽过的收回；换过模板就不按底图收窄的接口算', () => {
    const o = OV({ topology: { pipes_mode: 'manual', pipes: [] }, assets: { patch: { v1: { template: 'filter.line', ports: null }, hdr: { ports: ['a', 'b', 'b2'] } } } })
    expect(giveBackPipes(o).assets.patch).toEqual({ v1: { template: 'filter.line', ports: null } })
    expect(allowedPorts({ id: 'v1', template: 'filter.line' }, o, { v1: ['in1', 'out'] })).toEqual(['in', 'out'])
  })
  test('示意图元：直接改那一项；不是储气罐就不留压力带', () => {
    const a = AUTO(), ctx = { auto: a, layout: a, freeze: () => ({ c1: [0, 0] }) }, o = setBand(addElement(OV(), { id: 'm-1', template: 'tank.vertical', name: '备用罐' }, [10, 10], ctx), 'm-1', B, a)
    expect(o.assets.add[0].band).toEqual(B); expect(dev(applyOverlay(a, o, T), 'm-1').band).toEqual(B)
    expect(swap(o, 'm-1', 'filter.line').assets.add).toEqual([{ id: 'm-1', template: 'filter.line', name: '备用罐' }])
  })
  test('下拉：同类排前面；部件、一体机内含件不列，现在就是它的除外', () => {
    const g = templateChoices(LIB.templates, { type: 'tank' }, 'tank.vertical'), all = g.flatMap((x) => x.items.map((t) => t.name))
    expect(g[0].items.map((t) => t.name)).toEqual(['tank.vertical']); expect(all).not.toContain('shelf.pegboard'); expect(all).not.toContain('tank.integrated')
    expect(templateChoices(LIB.templates, { type: 'tank' }, 'tank.integrated')[0].items.map((t) => t.name)).toContain('tank.integrated')
  })
  test('换了类型，绑定没变也按新类型出读数', () => {
    const a = AUTO(), x = swap(OV(), 'c1', 'generic.card')
    expect(previewLive({ devices: { c1: { state: 'LOAD', values: [] } } }, applyOverlay(a, x, T), a, LIB.points).live.devices.c1).toMatchObject({ state: 'MEASURED', values: [{ value: 36.2 }] })
    const f = previewLive({ devices: { c1: { state: 'LOAD', values: [{ key: 'p_kw', value: 9 }] } } }, applyOverlay(a, swap(OV(), 'c1', 'filter.line'), T), a, LIB.points).live.devices.c1
    expect(f).toEqual({ state: 'NO_POINT', label: '无测点', values: [] })   // 过滤器没有读数，不留空压机的
  })
})

describe('压力带', () => {
  test('parseBand：四个数从小到大才行；空 = 不要', () => {
    const f = (...v) => parseBand(Object.fromEntries(Object.keys(B).map((k, i) => [k, v[i]])))
    expect(f('0.5', '0.6', '0.7', '0.8')).toEqual({ band: B }); expect(f('', ' ', null, undefined)).toEqual({ band: null })
    expect(f('0.5', '', '0.7', '').err).toBe('还差加载、上限，四个数都填上才画'); expect(f(5, 6, 7, 11).err).toContain('MPa')
    for (const v of [[0.5, 0.7, 0.6, 0.8], [0.5, 0.6, 0.6, 0.8], [0.65, 0.6, 0.7, 0.8], [-1, 0, 1, 2], ['x', 1, 2, 3]]) expect(f(...v).err, String(v)).toBeTruthy()
  })
  test('setBand：手写的说明留着，装不下的刻度去掉；清空后底图有就写 null、没有就不留痕', () => {
    const a = { devices: [{ id: 'v', template: 'tank.vertical', band: { ...B, scale: [0.45, 0.85], low_note: '待确认' } }, { id: 'w', template: 'tank.vertical' }] }
    expect(setBand(OV(), 'v', { ...B, high_mpa: 0.84 }, a).assets.patch.v.band).toEqual({ ...B, high_mpa: 0.84, scale: [0.45, 0.85], low_note: '待确认' })
    expect(setBand(OV(), 'v', { ...B, high_mpa: 0.9 }, a).assets.patch.v.band).toEqual({ ...B, high_mpa: 0.9, low_note: '待确认' })
    expect(setBand(OV(), 'v', null, a).assets.patch.v).toEqual({ band: null }); expect(setBand(setBand(OV(), 'w', B, a), 'w', null, a)).toEqual(OV())
  })
})

test('fixKey / openPort：哪些问题有「去解决」；路径指着管道的才算断头管道', () => {
  const op = { code: 'open_port', ref: 'v1', msg: 'v1：接口 in2 没有连接（管路敞口或漏配拓扑）' }
  expect([op, { code: 'bad_band' }, { code: 'overlay_orphan', path: 'topology.pipes[2]' }, { code: 'overlay_orphan', path: 'bindings' }, { code: 'new_device' }].map(fixKey)).toEqual(['pipe', 'band', 'broken', null, null])
  expect(openPort(op)).toBe('in2'); expect(openPort({ code: 'x', msg: op.msg })).toBeNull()
})

// ---------- 真编辑器 ----------
const settle = async () => { for (let i = 0; i < 10; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const mounted = [], anim = Element.prototype.animate
beforeEach(() => { Element.prototype.animate = undefined; toast.mockClear(); vi.stubGlobal('ResizeObserver', class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width: 1100, height: 700 } }]) } disconnect() {} }) })
afterEach(() => { vi.unstubAllGlobals(); Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; for (const k of Object.keys(api)) delete api[k]; globalThis.localStorage?.clear?.() })
async function open(q, issues = [], o = {}) {
  window.matchMedia = (m) => ({ matches: false, media: m, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }); me.value = fixtureMe('platform_admin')
  Object.assign(api, { project: async () => ({ id: 21, code: 'st-21', name: '一号空压站', tenant: { id: 1, name: '华东精密' } }),
    twin: async () => ({ station_id: 21, source: 'auto', published: null, draft_rev: 0, draft: null, can_edit: true, issues: {}, devices: {} }), twinLive: async () => mockTwinLive(),
    twinDraft: async () => ({ draft_rev: 0, mode: null, content: null }), twinExport: async () => ({ assets: [] }), twinPreview: async () => ({ layout: AUTO(), issues }),
    twinSaveDraft: vi.fn(async (sid, rev) => ({ draft_rev: rev + 1, at: '2026-12-10T06:32:00Z' })), twinLibrary: async () => LIB, ...o })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }] })
  router.push(`/projects/21/twin${q}`); await router.isReady()
  mounted.push(mount({ render: () => h(RouterView) }, { attachTo: document.body, global: { plugins: [router] } })); await settle()
}
const choose = async (v) => { setChoice($('twin-template'), v); await settle() }
const put = async (k, v) => { const e = $(`twin-band-${k}`); e.value = v; e.dispatchEvent(new Event('input')); await settle(); return e }
const saved = async () => { $('twin-save').click(); await settle(); return api.twinSaveDraft.mock.calls.at(-1)[2] }

describe('右栏：模板、压力带、去解决', () => {
  test('会丢东西先问：取消什么都不变，确认才换，撤销回来', async () => {
    await open('?select=v1'); await choose('filter.line')
    const ask = $('twin-editor-ask'); expect(ask.textContent).toMatch(/去掉 \d+ 根管道、解除 1 条绑定（压力）/); expect(valOf($('twin-template'))).toBe('tank.vertical')
    ;[...ask.querySelectorAll('button')].find((b) => b.textContent === '取消').click(); await settle(); expect($('twin-undo').disabled).toBe(true)
    await choose('filter.line'); $('twin-ask-换').click(); await settle()
    expect(valOf($('twin-template'))).toBe('filter.line'); expect($('twin-band')).toBeNull(); expect((await saved()).assets.patch.v1).toEqual({ template: 'filter.line', ports: null })
    $('twin-undo').click(); await settle(); expect(valOf($('twin-template'))).toBe('tank.vertical')
  })
  test('不丢东西直接换；清单没读到时没有模板下拉和压力带', async () => {
    await open('?select=f1'); await choose('dryer.refrigerated'); expect($('twin-editor-ask')).toBeNull(); expect(valOf($('twin-template'))).toBe('dryer.refrigerated')
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    await open('?select=v1', [], { twinLibrary: async () => { throw new Error('404') } }); expect($('twin-template')).toBeNull(); expect($('twin-band')).toBeNull()
  })
  test('压力带：填到一半只提示不改图；四个都对了存成一步；Esc 退回', async () => {
    await open('?select=v2'); for (const [k, v] of [['low_mpa', '0.5'], ['load_mpa', '0.6']]) (await put(k, v)).dispatchEvent(new Event('blur'))
    await settle(); expect($('twin-band-note').textContent).toContain('还差卸载、上限'); expect($('twin-undo').disabled).toBe(true)
    await put('unload_mpa', '0.7'); (await put('high_mpa', '0.8')).dispatchEvent(new Event('blur')); await settle()
    expect($('twin-band-bar')).not.toBeNull(); expect((await saved()).assets.patch.v2.band).toMatchObject(B)
    const e = await put('high_mpa', '9'); e.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); await settle(); expect(e.value).toBe('0.8'); expect($('twin-band')).not.toBeNull()
  })
  test('压力带填好没失焦就换了选中：记在原来那台上，不串到另一台', async () => {
    await open('?select=v2'); for (const [k, v] of Object.entries(B)) await put(k, v)
    const hit = document.querySelector('[data-node=v1], [data-id=v1]'); expect(hit).not.toBeNull()
    hit.dispatchEvent(new MouseEvent('click', { bubbles: true })); hit.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); await settle()
    const p = (await saved()).assets.patch; expect(p.v2.band).toMatchObject(B); expect(p.v1?.band).toBeUndefined()
  })
  test('清单没读到、又换过模板：不说断头，也不给「清掉」', async () => {
    const a = AUTO(), m = swap(takeover(OV(), applyOverlay(a, OV(), T)), 'f1', 'pump.vsd'); m.topology.pipes.push({ id: 'z', from: 'f1:discharge', to: 'hdr:b2', medium: 'air' })
    const o = { twinDraft: async () => ({ draft_rev: 1, mode: 'overlay', at: '2026-12-10T06:00:00Z', content: m }) }
    await open('', [], { ...o, twinLibrary: async () => { throw new Error('404') } }); expect($('twin-pipes-giveback')).not.toBeNull(); expect($('twin-pipes-drop-broken')).toBeNull()
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    m.topology.pipes.push({ id: 'y', from: 'gone:out', to: 'hdr:b3', medium: 'air' }); await open('', [], o); expect($('twin-pipes-broken').textContent).toContain('有 1 根管道')   // 清单读到了：照常数
  })
  test('底栏「去解决」：没接的接口 → 选中那台、换到管道工具；已经接上的不再列', async () => {
    const op = (id, p) => ({ level: 'warn', code: 'open_port', ref: id, msg: `${id}：接口 ${p} 没有连接（管路敞口或漏配拓扑）` })
    await open('', [op('hdr', 'b3'), op('c1', 'out')], { twinLibrary: async () => ({ ...LIB, templates: LIB.templates.map((t) => ({ ...t, points: t.points.map((p) => ({ ...p, required: false })) })) }) })
    expect($('twin-issue-live').textContent).toContain('1 个提醒'); $('twin-issue-fix').click(); await settle()
    expect($('twin-dev-props')).not.toBeNull(); expect(toast.mock.calls.at(-1)[0]).toContain('空着的接口'); expect($('twin-tool-pipe').getAttribute('aria-pressed')).toBe('true')
  })
  test('?fix= 进来：band 聚焦压力带；broken 到「这张图」的「清掉」，清掉后问题就没了', async () => {
    const bad = [{ level: 'error', code: 'bad_band', ref: 'v2', msg: 'x', path: 'assets.patch.v2.band' }], half = { draft_rev: 1, mode: 'overlay', content: OV({ assets: { patch: { v2: { band: null } } } }), at: '2026-12-10T06:00:00Z' }
    await open('?select=v2&fix=band', bad, { twinDraft: async () => half }); expect(document.activeElement).toBe($('twin-band-low_mpa'))
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    const pipes = [{ id: 'x1', from: 'gone:out', to: 'v1:in1', medium: 'air' }]
    await open('?fix=broken', [{ level: 'warn', code: 'overlay_orphan', msg: 'topology.pipes[0]：一端的节点或接口图上没有，已忽略', path: 'topology.pipes[0]' }], { twinDraft: async () => ({ draft_rev: 1, mode: 'overlay', at: '2026-12-10T06:00:00Z', content: OV({ topology: { pipes_mode: 'manual', pipes } }) }) })
    const n = () => +$('twin-issue-live').textContent.match(/(\d+) 个提醒/)[1], k = n()
    expect(document.activeElement).toBe($('twin-pipes-drop-broken')); $('twin-pipes-drop-broken').click(); await settle(); expect(n()).toBe(k - 1)
  })
  test('选中着设备、管道时点底栏「去解决」断头管道：也到「这张图」', async () => {
    const pipes = [...takeover(OV(), applyOverlay(AUTO(), OV(), T)).topology.pipes, { id: 'x1', from: 'gone:out', to: 'hdr:b2', medium: 'air' }]
    const iss = [{ level: 'error', code: 'overlay_orphan', msg: 'topology.pipes[9]：一端的节点或接口图上没有，已忽略', path: 'topology.pipes[9]' }]
    await open('', iss, { twinDraft: async () => ({ draft_rev: 1, mode: 'overlay', at: '2026-12-10T06:00:00Z', content: OV({ topology: { pipes_mode: 'manual', pipes } }) }) })
    const cv = mounted.at(-1).findComponent({ name: 'Canvas' }); cv.vm.$emit('pick-pipe', 'p8'); await settle(); expect($('twin-pipe-from')).not.toBeNull()
    $('twin-issue-fix').click(); await settle(); expect(document.activeElement).toBe($('twin-pipes-drop-broken'))
  })
  test('压力带不对的罐换成别的图元：这条问题就没了', async () => {
    await open('?select=v2', [{ level: 'error', code: 'bad_band', ref: 'v2', msg: 'x', path: 'assets.patch.v2.band' }], { twinPreview: async () => ({ layout: { ...AUTO(), devices: AUTO().devices.map((d) => (d.id === 'v2' ? { ...d, band: { low_mpa: 0.5 } } : d)) }, issues: [{ level: 'error', code: 'bad_band', ref: 'v2', msg: 'x', path: 'assets.patch.v2.band' }] }) })
    expect($('twin-issue-live').textContent).toContain('1 个错误'); await choose('filter.line'); $('twin-ask-换')?.click(); await settle()
    expect(valOf($('twin-template'))).toBe('filter.line'); expect($('twin-issue-live').textContent).toContain('0 个错误')
  })
  test('页签、弹窗的清单：能编辑有入口，只读没有', async () => {
    const rows = [{ level: 'warn', code: 'open_port', dev: 'v1', msg: 'x', title: '罐' }, { level: 'warn', code: 'overlay_orphan', dev: null, path: 'topology.pipes[0]', msg: 'x', title: 'y' }]
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
    const l = mount(TwinIssues, { props: { rows, place: '/projects/21/twin' }, global: { plugins: [router] } }); mounted.push(l)
    expect(l.findAll('[data-testid=twin-issue-fix]').map((a) => a.attributes('href'))).toEqual(['/projects/21/twin?select=v1&fix=pipe', '/projects/21/twin?fix=broken'])
    const w = mount(TwinIssues, { props: { rows, locate: true, bind: true } }); mounted.push(w); await w.find('[data-testid=twin-issue-fix]').trigger('click'); expect(w.emitted('fix')).toEqual([['v1', 'pipe']]); expect(w.emitted('locate')).toBeUndefined()
    const ro = mount(TwinIssues, { props: { rows, locate: true } }); mounted.push(ro); expect(ro.find('[data-testid=twin-issue-fix]').exists()).toBe(false)
  })
})
