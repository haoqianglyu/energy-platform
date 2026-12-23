// 孪生图编辑器 F4b 绑点位（编辑器设计 §4.4，视觉稿 f3-bind）：纯函数 + 真编辑器里的整条路（下拉、搜索、键盘、解除、恢复自动、去绑定、即时读数、撤销）。
import { describe, test, expect, vi, afterEach, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.reject(new Error(`没 mock：${String(k)}`))) }) }))
import { me } from '../src/admin/me.js'
import { OVERLAY_SCHEMA, applyOverlay, emptyOverlay } from '../src/admin/twin-editor/model.js'
import { setBinding, bindRows, unboundRows, bindKey, pointGroups, unitOff, previewLive, MAX_SHOWN } from '../src/admin/twin-editor/bind.js'
import { typesOf } from '../src/admin/twin-editor/library.js'
import { mockTwinLayout, mockTwinLive } from '../src/api/mock.js'
import { withTopology, twinApi } from '../src/api/mockTwin.js'
import TwinIssues from '../src/admin/components/TwinIssues.vue'
import '../src/admin/views/TwinEditor.vue'

const LIB = twinApi('GET', '/admin/projects/31/twin/library', new URLSearchParams(), null, { caps: { twin_layout: { access: 'rw', scope: 'platform' } } },
  { stationOf: (id) => ({ id, code: 's', agent_id: 1 }), layout: mockTwinLayout, live: mockTwinLive }).json
const AUTO = () => withTopology(mockTwinLayout())
const T = typesOf(LIB.templates), dev = (lay, id) => lay.devices.find((d) => d.id === id)
const OV = (bindings) => ({ schema: OVERLAY_SCHEMA, ...(bindings && { bindings }) })

describe('绑点位纯函数', () => {
  test('setBinding：绑、解除、恢复自动、选回自动的那个 = 删掉这一项；入参不改', () => {
    const a = AUTO(), ov = Object.freeze(OV())
    expect(setBinding(ov, a, 'f2', 'dp', 'ai8-01:dp_f2')).toEqual(OV({ f2: { dp: 'ai8-01:dp_f2' } }))
    expect(setBinding(OV({ f2: { dp: 'ai8-01:dp_f2' } }), a, 'f2', 'dp', null)).toEqual(OV())        // 本来就没有自动绑定：解除 = 不留痕
    const off = setBinding(ov, a, 'c1', 'p_kw', null)
    expect(off).toEqual(OV({ c1: { p_kw: null } }))                                                   // 解除自动绑定要写 null
    expect(setBinding(off, a, 'c1', 'p_kw', undefined)).toEqual(OV())
    expect(setBinding(off, a, 'c1', 'p_kw', 'meter-c1:p_total')).toEqual(OV())
    const obj = OV({ f2: { dp: { point: 'ai8-01:dp_f2', label: '滤芯' } } })
    const same = OV({ c1: { p_kw: { point: 'meter-c1:p_total', label: '主机功率' } } })               // 和自动的是同一个测点也一样
    expect(setBinding(same, a, 'c1', 'p_kw', 'meter-c1:p_total')).toEqual(same); expect(setBinding(same, a, 'c1', 'p_kw', undefined)).toEqual(OV())
    expect(setBinding(obj, a, 'f2', 'dp', 'ai8-01:dp_f2')).toEqual(obj)                               // 手写的标签不丢
  })
  test('bindRows：自动 / 手工 / 没绑；模板没读到 → null；不在本站的测点标出来', () => {
    const a = AUTO(), ov = OV({ c2: { p_kw: 'meter-c3:p_total' }, f1: { dp: 'gone:x' } }), L = applyOverlay(a, ov, T), r = (id) => bindRows(dev(L, id), LIB.templates, a, ov, LIB.points)
    expect(r('c1')[0]).toMatchObject({ key: 'p_kw', ref: 'meter-c1:p_total', auto: true, changed: false, gone: false })
    expect(r('c2')[0]).toMatchObject({ ref: 'meter-c3:p_total', auto: false, changed: true, base: 'meter-c2:p_total' })
    expect(r('f1')[0]).toMatchObject({ gone: true }); expect(r('f2')[0]).toMatchObject({ ref: null, required: true })
    expect(r('cc')).toEqual([]); expect(bindRows(dev(L, 'c1'), null, a, ov, [])).toBeNull()
  })
  test('unboundRows / bindKey：只报必绑，路径里带得出测点名；id 里有点也行', () => {
    const rows = unboundRows(applyOverlay(AUTO(), OV({ f1: { dp: 'ai8-01:dp_f1' } }), T), LIB.templates)
    expect(rows.map((r) => r.path)).toEqual(['bindings.f2.dp', 'bindings.v2.p'])
    expect(rows.map(bindKey)).toEqual(['dp', 'p']); expect(unboundRows(AUTO(), null)).toBeNull()
    expect(bindKey({ code: 'unbound_point', ref: 'a.b', path: 'bindings.a.b.dp' })).toBe('dp')
    expect(bindKey({ code: 'open_port', ref: 'a', path: 'bindings.a.dp' })).toBeNull(); expect(bindKey({ code: 'unbound_point', ref: 'f2' })).toBeNull()
  })
  test('pointGroups：量这台的排最前，其余按设备；空格分开的词都要命中；太多只列前 100 个', () => {
    const g = pointGroups(LIB.points, { id: 'f2' })
    expect(g.groups[0]).toMatchObject({ mine: true, label: '量这台设备的' }); expect(g.groups[0].items.map((p) => p.key)).toEqual(['dp_f2'])
    expect(pointGroups(LIB.points, { id: 'x' }, '压差 ai-01').groups.map((x) => x.items.map((p) => p.key))).toEqual([['dp_f1', 'dp_f2']])
    const many = Array.from({ length: 150 }, (_, i) => ({ ref: `m:${i}`, device: `m${i % 3}`, key: String(i) }))
    expect(pointGroups(many, {})).toMatchObject({ total: 150, shown: MAX_SHOWN })
  })
  test('通用卡片：换测点连名称、单位一起存；解除后这一行还在、原来的位置，能恢复自动', () => {
    const k = { id: 'g1', type: 'sensor', template: 'generic.card', points: { temp_c: { point: 'g:temp_c' }, rh: { point: 'g:rh' } }, values_meta: { temp_c: { label: '温度', unit: '℃' }, rh: { label: '湿度', unit: '%' } } }
    const a = { devices: [k] }, tp = [{ name: 'generic.card', type: 'sensor', points: [], extra_points: true }], ty = typesOf(tp)
    const see = (ov) => bindRows(applyOverlay(a, ov, ty).devices[0], tp, a, ov, [])
    const ov = setBinding(OV(), a, 'g1', 'temp_c', 'x:t2', { label: '排气温度', unit: undefined })
    expect(ov).toEqual(OV({ g1: { temp_c: { point: 'x:t2', label: '排气温度' } } })); expect(applyOverlay(a, ov, ty).devices[0].values_meta.temp_c).toEqual({ label: '排气温度' })
    const off = setBinding(ov, a, 'g1', 'temp_c', null)
    expect(see(off).map((r) => [r.key, r.label, r.ref, r.base, r.changed])).toEqual([['temp_c', '温度', null, 'g:temp_c', true], ['rh', '湿度', 'g:rh', 'g:rh', false]])
    expect(setBinding(off, a, 'g1', 'temp_c', undefined)).toEqual(OV())
  })
  test('unitOff：MPa 和 MPa(G) 算一样；有一边没写不提醒', () => {
    expect(unitOff('MPa(G)', { unit: 'MPa' })).toBe(false); expect(unitOff('MPa(G)', { unit: 'kPa' })).toBe(true); expect(unitOff('kPa', { unit: '' })).toBe(false)
    expect(unitOff('m³/h', { unit: 'm³/min' })).toBe(false); expect(unitOff('m³/h', { unit: 'kW' })).toBe(true)   // 流量按测点自己的单位写
  })
  const pv = (ov, pts = LIB.points, live = { devices: { c1: { state: 'LOAD', values: [{ key: 'p_kw', value: 30, kind: 'measured', point: 'meter-c1:p_total' }, { key: 'load_pct', value: 80, kind: 'estimated' }], alarm: { severity: 'info', title: 'x' } }, f2: { state: 'NO_POINT', values: [] } } }) =>
    previewLive(live, applyOverlay(AUTO(), ov, T), AUTO(), pts)
  test('previewLive：绑定没变的用看板的实时数据；新绑的用清单最新值；过期、断线、未接入各写各的', () => {
    expect(pv(OV()).ids).toEqual([])
    const a = pv(OV({ f2: { dp: 'ai8-01:dp_f2' } }))
    expect(a.ids).toEqual(['f2']); expect(a.live.devices.f2).toMatchObject({ state: 'MEASURED', values: [{ key: 'dp', label: '压差', unit: 'kPa', value: 6.2 }] })
    const w = (o) => pv(OV({ f2: { dp: 'ai8-01:dp_f2' } }), LIB.points.map((p) => (p.key === 'dp_f2' ? { ...p, ...o } : p))).live.devices.f2
    expect(w({ age_s: 200 })).toMatchObject({ state: 'OFFLINE', values: [{ value: null }] })
    expect(w({ quality: 'BAD_OPEN' })).toMatchObject({ state: 'FAULT', label: '压差 断线' })
    expect(w({ quality: 'UNCERTAIN' })).toMatchObject({ state: 'UNKNOWN' })
    expect(w({ status: 'pending', value: null, quality: null })).toMatchObject({ state: 'OFFLINE', label: '离线（未接入）' })
  })
  test('previewLive：解除后写「无测点」、告警留着；空压机另绑的电能不算变（不然会丢掉加载 / 卸载）', () => {
    const a = pv(OV({ c1: { p_kw: null } })).live.devices.c1
    expect(a).toMatchObject({ state: 'NO_POINT', values: [], alarm: { title: 'x' } })
    expect(pv(OV({ c1: { energy: 'meter-c1:energy_imp_kwh' } })).ids).toEqual([])
    expect(pv(OV({ ws: { flow: 'fm-01:flow_m3h' } })).live.devices.ws).toMatchObject({ state: 'MEASURED', values: [{ value: 1260.4 }] })
    const u = (unit) => pv(OV({ ws: { flow: 'fm-01:flow_m3h' } }), LIB.points.map((p) => (p.key === 'flow_m3h' ? { ...p, unit } : p))).live.devices.ws.values[0].unit
    expect([u('m³/min'), u('m³/h'), u('')]).toEqual(['m³/min', 'm³/h', 'm³/h'])   // 预览也按测点自己的单位写
  })
})

// 自审 1–3：和客户现在看到的那份比，不从实时数据里猜
describe('previewLive 和客户现在看到的那份比', () => {
  const P = (o) => Object.fromEntries(Object.entries(o).map(([k, r]) => [k, { point: r }]))
  const pts = [['a:run', 1], ['b:run', 0], ['s1:on', 1], ['s2:on', 0]].map(([ref, value]) => ({ ref, key: ref.split(':')[1], name: ref, status: 'active', value, quality: 'GOOD', age_s: 1 }))
  const run = (type, now, was, live = {}) => previewLive({ devices: { x: live } }, { devices: [{ id: 'x', type, points: P(now) }] }, { devices: [{ id: 'x', type, points: P(was) }] }, pts)
  test('水泵手工绑过运行信号、这次没改：真实状态原样留着；改了（含恢复自动）才换', () => {
    const off = { state: 'OFFLINE', values: [] }
    expect(run('pump', { run: 'a:run' }, { run: 'a:run' }, off)).toMatchObject({ ids: [], live: { devices: { x: off } } })
    expect(run('pump', { run: 'b:run' }, { run: 'a:run' }, { state: 'RUN', values: [] }).live.devices.x).toMatchObject({ state: 'STOP' })
  })
  test('客户看到的那份解除过、现在恢复自动：读数跟着回来；那份没读到就不换', () => {
    const now = AUTO(), was = applyOverlay(AUTO(), OV({ c1: { p_kw: null } }), T), live = { devices: { c1: { state: 'NO_POINT', values: [] } } }
    expect(previewLive(live, now, was, LIB.points).live.devices.c1).toMatchObject({ state: 'MEASURED', values: [{ value: 36.2 }] })
    expect(previewLive(live, now, null, LIB.points).ids).toEqual([])
  })
  test('智能插座换测点：通电 / 断电跟着换；解除写无测点', () => {
    expect(run('plug', { on: 's2:on' }, { on: 's1:on' }).live.devices.x).toMatchObject({ state: 'STOP', label: '断电', values: [{ value: '断电' }] })
    expect(run('plug', {}, { on: 's1:on' }).live.devices.x).toMatchObject({ state: 'NO_POINT' })
  })
})

// ---------- 真编辑器 ----------
const settle = async () => { for (let i = 0; i < 10; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`), $$ = (s) => [...document.body.querySelectorAll(`[data-testid="${s}"]`)]
const row = (k) => document.body.querySelector(`[data-testid=twin-binds] [data-key="${k}"]`)
const seen = (id) => { const e = document.body.querySelector(`.tw-node[data-id="${id}"]`).cloneNode(true); e.querySelectorAll('title').forEach((t) => t.remove()); return e.textContent }
const mounted = [], anim = Element.prototype.animate
beforeEach(() => { Element.prototype.animate = undefined; vi.stubGlobal('ResizeObserver', class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width: 1100, height: 700 } }]) } disconnect() {} }) })
afterEach(() => { vi.unstubAllGlobals(); Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; for (const k of Object.keys(api)) delete api[k]; globalThis.localStorage?.clear?.() })
async function open(url = '/projects/21/twin?select=f2', o = {}) {
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  me.value = fixtureMe('platform_admin')
  Object.assign(api, { project: async () => ({ id: 21, code: 'st-21', name: '一号空压站', tenant: { id: 1, name: '华东精密' } }),
    twin: async () => ({ station_id: 21, source: 'auto', published: null, draft_rev: 0, draft: null, can_edit: true, issues: {}, devices: {} }), twinLive: async () => mockTwinLive(),
    twinDraft: async () => ({ draft_rev: 0, mode: null, content: null }), twinExport: async () => ({ assets: [] }), twinPreview: async () => ({ layout: AUTO(), issues: [] }),
    twinSaveDraft: vi.fn(async (sid, rev) => ({ draft_rev: rev + 1, at: '2026-12-10T06:32:00Z' })), twinLibrary: vi.fn(async () => LIB), ...o })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }] })
  router.push(url); await router.isReady()
  mounted.push(mount({ render: () => h(RouterView) }, { attachTo: document.body, global: { plugins: [router] } })); await settle()
}
const press = async (el, key) => { el.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })); await settle() }
const type = async (v) => { const i = $('twin-bind-q'); i.value = v; i.dispatchEvent(new Event('input')); await settle() }
const count = () => $('twin-issue-live').textContent

describe('右栏绑点位', () => {
  test('必绑没绑：琥珀框、栏头写明；搜索 + 键盘选一个 → 图上马上出读数、底栏少一条、存进草稿；撤销回来', async () => {
    await open()
    expect($('twin-bind-count').textContent).toBe('0 / 1 已绑 · 必绑没绑'); expect(row('dp').dataset.state).toBe('missing')
    expect(count()).toContain('3 个提醒')   // f1、f2 的压差，v2 的压力
    $('twin-bind-btn').click(); await settle()
    expect(document.activeElement).toBe($('twin-bind-q')); expect($('twin-bind-off').textContent).toContain('现在没有绑')
    expect($('twin-bind-pop').querySelector(`#${$('twin-bind-q').getAttribute('aria-activedescendant')}`).dataset.ref).toBe('ai8-01:dp_f2')   // 没绑的先停在「量这台设备的」
    await type('压差'); expect($$('twin-bind-opt').map((e) => e.dataset.ref)).toEqual(['ai8-01:dp_f2', 'ai8-01:dp_f1', 'd1:dp'])
    await press($('twin-bind-q'), 'ArrowDown'); await press($('twin-bind-q'), 'ArrowUp'); await press($('twin-bind-q'), 'Enter')
    expect($('twin-bind-pop')).toBeNull(); expect(document.activeElement).toBe($('twin-bind-btn'))
    expect(row('dp').dataset.state).toBe('hand'); expect(row('dp').textContent).toContain('6.2 kPa')
    expect(seen('f2')).toContain('6.2 kPa'); expect(count()).toContain('2 个提醒'); expect($('twin-said').textContent).toContain('已绑到')
    $('twin-save').click(); await settle()
    expect(api.twinSaveDraft.mock.calls[0][2].bindings).toEqual({ f2: { dp: 'ai8-01:dp_f2' } })
    $('twin-undo').click(); await settle()
    expect(row('dp').dataset.state).toBe('missing'); expect(seen('f2')).not.toMatch(/\d/)
  })
  test('自动绑上的带「自动」；解除后写无测点，再恢复自动；Esc 关下拉、不取消选中', async () => {
    await open('/projects/21/twin?select=c1')
    expect(row('p_kw').dataset.state).toBe('auto'); expect(row('energy').dataset.state).toBe('empty')
    row('p_kw').querySelector('button').click(); await settle(); await press($('twin-bind-q'), 'Escape')
    expect($('twin-bind-pop')).toBeNull(); expect(row('p_kw')).not.toBeNull()
    row('p_kw').querySelector('button').click(); await settle(); expect($('twin-bind-auto')).toBeNull(); $('twin-bind-off').click(); await settle()
    expect(row('p_kw').dataset.state).toBe('missing'); expect(seen('c1')).not.toContain('36.2')
    row('p_kw').querySelector('button').click(); await settle(); $('twin-bind-auto').click(); await settle()
    expect(row('p_kw').dataset.state).toBe('auto'); expect(seen('c1')).toContain('36.2')
  })
  test('搜过一次再打开：高亮回到该停的地方，直接回车不会解除；清空搜索词也一样', async () => {
    const on = () => $('twin-bind-pop').querySelector(`#${$('twin-bind-q').getAttribute('aria-activedescendant')}`).dataset.ref
    await open('/projects/21/twin?select=c1'); const b = row('p_kw').querySelector('[data-testid=twin-bind-btn]')
    b.click(); await settle(); await type('功率'); await press($('twin-bind-q'), 'ArrowDown'); await press($('twin-bind-q'), 'Escape')
    b.click(); await settle(); expect(on()).toBe('meter-c1:p_total')
    await type('压差'); expect(on()).not.toBe('meter-c1:p_total'); await type(''); expect(on()).toBe('meter-c1:p_total')
    await press($('twin-bind-q'), 'Enter'); expect(row('p_kw').dataset.state).toBe('auto')
  })
  test('绑着的测点没列在下拉里（排在前 100 个以外、已不在本站）：哪都不高亮，直接回车不解除；上下键照常', async () => {
    const other = Array.from({ length: 130 }, (_, i) => ({ ref: `m${i}:p`, device: `m${i}`, device_name: `表 ${i}`, key: 'p', name: '功率', status: 'active', value: 1, quality: 'GOOD', age_s: 1 })), me_ = { ...LIB.points.find((p) => p.ref === 'meter-c1:p_total'), measures: null }
    for (const points of [[...other, me_], other]) {
      await open('/projects/21/twin?select=c1', { twinLibrary: async () => ({ ...LIB, points }) }); const b = row('p_kw').querySelector('[data-testid=twin-bind-btn]'), on = () => $('twin-bind-q').getAttribute('aria-activedescendant')
      b.click(); await settle(); expect(on()).toBeNull(); await press($('twin-bind-q'), 'Enter'); expect(row('p_kw').dataset.state).toBe('auto')
      await press($('twin-bind-q'), 'ArrowUp'); expect($(`twin-bind-pop`).querySelector(`#${on()}`).dataset.ref).toBe('m99:p')
      await press($('twin-bind-q'), 'ArrowDown'); expect($('twin-bind-pop').querySelector(`#${on()}`).dataset.testid).toBe('twin-bind-off')
      mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    }
  })
  test('客户看到的那份读得慢、期间线上换了版本：晚到的旧结果不盖新的', async () => {
    const S = (seq) => ({ station_id: 21, source: 'db', published: { seq, mode: 'overlay' }, draft_rev: 0, draft: null, can_edit: true, issues: {}, devices: {} }), wait = []
    let s = S(1); const bound = applyOverlay(AUTO(), OV({ f2: { dp: 'ai8-01:dp_f2' } }), T)
    await open(undefined, { twin: async () => s, twinExport: async () => OV(), twinPreview: (_, { source }) => (source === 'current' ? new Promise((r) => wait.push(r)) : Promise.resolve({ layout: AUTO(), issues: [] })) })
    s = S(2); document.dispatchEvent(new Event('visibilitychange')); await settle(); expect(wait.length).toBe(2)
    wait[1]({ layout: AUTO() }); await settle(); wait[0]({ layout: bound }); await settle()   // 旧的那份里 f2 已经绑着：盖了新的就会当「没改过」
    $('twin-bind-btn').click(); await settle(); await press($('twin-bind-q'), 'Enter'); expect(seen('f2')).toContain('6.2 kPa')
  })
  test('自动没绑的行改过也有「恢复自动绑定」，选了就把改动删掉', async () => {
    await open(); $('twin-bind-btn').click(); await settle(); expect($('twin-bind-auto')).toBeNull()
    await press($('twin-bind-q'), 'Enter'); expect(row('dp').dataset.state).toBe('hand')
    $('twin-bind-btn').click(); await settle(); expect($('twin-bind-auto').textContent).toContain('自动没有绑'); $('twin-bind-auto').click(); await settle()
    expect(row('dp').dataset.state).toBe('missing'); $('twin-bind-btn').click(); await settle(); expect($('twin-bind-auto')).toBeNull()
  })
  test('通用卡片在编辑器里换测点：存进草稿的带新测点的名称和单位', async () => {
    const card = () => { const a = AUTO(), d = dev(a, 'f2'); Object.assign(d, { type: 'sensor', template: 'generic.card', points: { temp_c: { point: 'g:temp_c' } }, values_meta: { temp_c: { label: '温度', unit: '℃' } } }); return a }
    await open('/projects/21/twin?select=f2', { twinPreview: async () => ({ layout: card(), issues: [] }),
      twinLibrary: async () => ({ ...LIB, templates: [...LIB.templates.filter((t) => t.name !== 'generic.card'), { name: 'generic.card', type: 'sensor', points: [], extra_points: true }] }) })
    row('temp_c').querySelector('[data-testid=twin-bind-btn]').click(); await settle(); await type('dp_f2'); await press($('twin-bind-q'), 'Enter')
    $('twin-save').click(); await settle(); const p = LIB.points.find((x) => x.ref === 'ai8-01:dp_f2')
    expect(api.twinSaveDraft.mock.calls[0][2].bindings).toEqual({ f2: { temp_c: { point: p.ref, label: p.name, unit: p.unit } } })
  })
  test('客户看到的那份第一次没读到：下一次刷新实时数据时再读，读到以后绑上的照样出读数', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    try {
      let n = 0
      await open(undefined, { twin: async () => ({ station_id: 21, source: 'db', published: { seq: 1, mode: 'overlay' }, draft_rev: 0, draft: null, can_edit: true, issues: {}, devices: {} }), twinExport: async () => OV(),
        twinPreview: async (_, { source }) => { if (source === 'current' && !n++) throw new Error('断网'); return { layout: AUTO(), issues: [] } } })
      $('twin-bind-btn').click(); await settle(); await press($('twin-bind-q'), 'Enter')
      expect(n).toBe(1); expect(seen('f2')).not.toContain('6.2 kPa')
      vi.advanceTimersByTime(5000); await settle(); expect(n).toBe(2); expect(seen('f2')).toContain('6.2 kPa')
      vi.advanceTimersByTime(5000); await settle(); expect(n).toBe(2)   // 读到了就不再读
    } finally { vi.useRealTimers() }
  })
  test('发布弹窗里点「去绑定」：弹窗关掉、选中那台、那一行的下拉打开、焦点在搜索框', async () => {
    const i = { level: 'warn', code: 'unbound_point', ref: 'f2', msg: 'bindings.f2.dp：f2（F-02）：必绑测点 dp（压差）未绑', path: 'bindings.f2.dp' }, d = { mode: 'overlay', by: '周工', at: '2026-12-10T06:00:00+08:00', changes: 1, summary: '绑点位 1 处' }
    await open('/projects/21/twin?select=c1', { twinVersions: async () => ({ items: [] }), twinDraft: async () => ({ draft_rev: 3, mode: 'overlay', content: OV({ c1: { energy: 'meter-c1:energy_imp_kwh' } }), at: d.at }),
      twin: async () => ({ station_id: 21, source: 'auto', published: null, draft_rev: 3, draft: d, can_edit: true, issues: {}, devices: {} }), twinPreview: async () => ({ layout: AUTO(), issues: [i] }) })
    $('twin-editor-publish').click(); await settle(); const dlg = $('twin-publish-dialog'); expect(dlg).not.toBeNull()
    dlg.querySelector('[data-testid=twin-issue-bind]').click(); await settle(); await vi.waitFor(() => expect($('twin-publish-dialog')).toBeNull(), 3000); await new Promise((r) => setTimeout(r, 20)); await settle()   // 关闭动画走完，弹窗会把焦点还回去
    expect(row('p_kw')).toBeNull()
    expect($('twin-bind-pop').closest('[data-key]').dataset.key).toBe('dp'); expect(document.activeElement).toBe($('twin-bind-q'))
  })
  test('搜不到写明；单位对不上提醒；下拉开着时换选中就关掉', async () => {
    await open('/projects/21/twin?select=v2')
    $('twin-bind-btn').click(); await settle(); await type('没有这个'); expect($('twin-bind-none').textContent).toContain('没有含「没有这个」的测点')
    await press($('twin-bind-q'), 'Enter'); expect(row('p').dataset.state).toBe('missing')   // 没有选项时回车不做事
    await type('前置压差'); $$('twin-bind-opt')[0].click(); await settle()
    expect($('twin-bind-unit').textContent).toContain('kPa')
    $('twin-bind-btn').click(); await settle(); $('twin-panel-map').click(); await settle()
    document.querySelector('[data-testid=twin-dev-list] [data-id=f1] button').click(); await settle(); expect($('twin-bind-pop')).toBeNull()
  })
  test('「去绑定」：?bind= 进来直接打开那一行；底栏按钮也是；发布弹窗、页签清单有入口', async () => {
    await open('/projects/21/twin?select=f2&bind=dp')
    expect($('twin-bind-pop').closest('[data-key]').dataset.key).toBe('dp'); expect(document.activeElement).toBe($('twin-bind-q'))
    await press($('twin-bind-q'), 'Escape'); $('twin-mode-2d').click(); await settle(); expect($('twin-panel')).toBeNull()
    $('twin-mode-edit').click(); await settle(); $('twin-issue-bind').click(); await settle()
    expect($('twin-bind-pop')).not.toBeNull()
    const i = { level: 'warn', code: 'unbound_point', ref: 'f2', dev: 'f2', title: '精密过滤器', msg: 'x', path: 'bindings.f2.dp' }
    const w = mount(TwinIssues, { props: { rows: [i], locate: true, bind: true } }); mounted.push(w)
    await w.find('[data-testid=twin-issue-bind]').trigger('click'); expect(w.emitted('bind')).toEqual([['f2', 'dp']]); expect(w.emitted('locate')).toBeUndefined()
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
    const l = mount(TwinIssues, { props: { rows: [i], place: '/projects/21/twin' }, global: { plugins: [router] } }); mounted.push(l)
    expect(l.find('[data-testid=twin-issue-bind]').attributes('href')).toBe('/projects/21/twin?select=f2&bind=dp')
    const ro = mount(TwinIssues, { props: { rows: [i], locate: true } }); mounted.push(ro); expect(ro.find('[data-testid=twin-issue-bind]').exists()).toBe(false)   // 手机、只读：没有入口
  })
  test('?bind= 等清单时已经选了别的设备：不抢；一行开着时焦点移到另一行，先不关，点了直接换过去', async () => {
    let give; await open('/projects/21/twin?select=f2&bind=dp', { twinLibrary: () => new Promise((r) => { give = r }) })
    $('twin-panel-map').click(); await settle(); document.querySelector('[data-testid=twin-dev-list] [data-id=c1] button').click(); await settle()
    give(LIB); await settle(); expect($('twin-bind-pop')).toBeNull()
    const [a, b] = ['p_kw', 'energy'].map((k) => row(k).querySelector('[data-testid=twin-bind-btn]'))
    a.click(); await settle(); b.focus(); await settle(); expect(row('p_kw').querySelector('[data-testid=twin-bind-pop]')).not.toBeNull()
    b.click(); await settle(); expect(row('energy').querySelector('[data-testid=twin-bind-pop]')).not.toBeNull(); expect($$('twin-bind-pop').length).toBe(1)
  })
  test('老后端没有清单：不出绑点位，照旧列读数；底栏用服务端的问题清单', async () => {
    await open('/projects/21/twin?select=c1', { twinLibrary: async () => { throw new Error('404') } })
    expect($('twin-binds')).toBeNull(); expect($('twin-vals').textContent).toContain('有功功率'); expect(count()).toBe('没有问题')
  })
})
test('空改动层不动布局', () => { const a = AUTO(); expect(applyOverlay(a, emptyOverlay(), T).devices).toEqual(a.devices) })
