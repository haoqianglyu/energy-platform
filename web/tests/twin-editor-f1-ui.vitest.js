// 孪生图编辑器 F1：左栏设备库、加 / 删 / 再来一个示意图元、从左栏拖上画布、点格子再点画布、多选（框选、⇧ 点、⌘A）、对齐和等距、
// 整体挪、小地图、[ / 键（编辑器设计 §4.1、§4.3、§4.5、§6，视觉稿 f2-library / f4-multi）。编辑器用真组件，只 mock 接口。
import { describe, test, expect, vi, afterEach, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const toasts = vi.hoisted(() => [])
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast: Object.assign((m) => toasts.push(m), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.reject(new Error(`没 mock：${String(k)}`))) }) }))
// 3D 预览：WebGL 够不够、three.js 都换成桩（同 twin-3d-preview），只看 F1 的键在预览里不起作用
vi.mock('../src/admin/twin3d.js', () => ({ twin3dOk: () => true, env3d: () => ({ phone: false, webgl2: true, dpr: 1 }) }))
vi.mock('../src/components/twin/Twin3D.vue', async () => { const { defineComponent, h } = await import('vue'); return { __esModule: true, default: defineComponent({ props: ['layout', 'live', 'selected', 'theme', 'quality', 'views'], setup: () => () => h('div') }) } })
import { me } from '../src/admin/me.js'
import { OVERLAY_SCHEMA } from '../src/admin/twin-editor/model.js'
import { freeze2D, boxH } from '../src/twin/state.js'
import { mockTwinLayout } from '../src/api/mock.js'
import '../src/admin/views/TwinEditor.vue'
import Canvas from '../src/admin/twin-editor/Canvas.vue'

const settle = async () => { for (let i = 0; i < 10; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const mounted = []
const anim = Element.prototype.animate
const W = 1100, H = 700
beforeEach(() => { vi.stubGlobal('ResizeObserver', class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width: W, height: H } }]) } disconnect() {} }) })
beforeEach(() => { Object.defineProperty(navigator, 'platform', { configurable: true, get: () => 'MacIntel' }); toasts.length = 0; Element.prototype.animate = undefined
  const m = new Map(); vi.stubGlobal('localStorage', { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k), clear: () => m.clear() }) })
afterEach(() => { vi.unstubAllGlobals(); delete navigator.platform; Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; for (const k of Object.keys(api)) delete api[k] })

const P = { id: 21, code: 'st-21', name: '一号空压站', tenant: { id: 1, name: '华东精密' } }
const pos = freeze2D(mockTwinLayout())
// 4# 是新录的：布局里有它，草稿（固化过的整张图）里没有 → 落在「未摆放」
const withC4 = () => { const l = mockTwinLayout(); l.devices.splice(3, 0, { ...l.devices[0], id: 'c4', name: '4# 空压机', tag: 'C-04' }); l.links.push(['c4', 'v1']); return l }
const withChiller = () => { const l = mockTwinLayout(); l.devices.push({ id: 'ch1', type: 'chiller', template: 'chiller.screw', name: '1# 冷机', points: {} }); return l }
const FROZEN = { schema: OVERLAY_SCHEMA, views: { '2d': { nodes: pos } } }
const TPL = [{ name: 'tank.vertical', label: '立式储气罐', type: 'tank' }, { name: 'filter.line', label: '管道过滤器', type: 'filter' }, { name: 'zone.workshop', label: '用气车间（示意）', type: 'workshop' }]
async function open({ draft = null, narrow = false, library = { templates: TPL, points: [] }, c4 = false, cold = false } = {}) {
  window.matchMedia = (q) => ({ matches: narrow && (q.includes('1099.98') || q.includes('1279.98')), media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  me.value = fixtureMe('platform_admin')
  Object.assign(api, {
    project: async () => P, twin: async () => ({ station_id: 21, source: 'db', published: { id: 7, seq: 7, mode: 'overlay' }, draft_rev: 3, draft: null, can_edit: true, issues: {}, devices: {} }),
    twinLive: async () => ({ devices: {} }), twinExport: async () => ({ schema: OVERLAY_SCHEMA }),
    twinDraft: async () => (draft ? { draft_rev: 5, mode: 'overlay', content: draft } : { draft_rev: 5, mode: null, content: null }),
    twinPreview: vi.fn(async () => ({ layout: cold ? withChiller() : c4 ? withC4() : mockTwinLayout(), issues: [] })),
    twinSaveDraft: vi.fn(async (sid, rev) => ({ draft_rev: rev + 1, at: '2026-12-10T06:32:00Z' })),
    twinLibrary: vi.fn(async () => { if (!library) throw new Error('老后端'); return library }),
  })
  const routes = [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }]
  const router = createRouter({ history: createMemoryHistory(), routes }); router.push('/projects/21/twin'); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle()
  const stage = $('twin-canvas'); stage.getBoundingClientRect = () => ({ left: 0, top: 0, right: W, bottom: H, width: W, height: H, x: 0, y: 0 })
  return { w, cv: w.findComponent(Canvas) }
}
const press = async (key, o = {}, el = window) => { const e = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...o }); el.dispatchEvent(e); await settle(); return e }
const ptr = (el, type, o = {}) => el.dispatchEvent(new PointerEvent(type, { bubbles: true, cancelable: true, button: 0, ...o }))
const node = (id) => document.querySelector(`[data-testid="twin-canvas"] .tw-node[data-id="${id}"]`)
const xy = (cv, id) => cv.props('layout').view2d.nodes[id]?.slice(0, 2)
const devs = (cv) => cv.props('layout').devices.map((d) => d.id)
const save = async () => { $('twin-save').click(); await settle(); return api.twinSaveDraft.mock.calls.at(-1)[2] }
const tile = (t) => document.querySelector(`[data-testid="twin-lib-tiles"] [data-template="${t}"]`)
const libRow = (id) => document.querySelector(`[data-testid="twin-library"] button[data-id="${id}"]`)
// 键盘按格子（click 的 detail = 0）：放到可见区中间
const keyTile = async (t) => { tile(t).dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 0 })); await settle() }
const newIds = (cv) => devs(cv).filter((id) => id.startsWith('m-'))

describe('左栏设备库（§4.1，视觉稿 f2）', () => {
  test('三块：未摆放（4#）、本站设备按类别分组并打勾、示意图元按模板清单出（没有的模板不出）；右栏 316、左栏 252', async () => {
    await open({ c4: true, draft: FROZEN })
    expect($('twin-lib-unplaced').textContent).toContain('4# 空压机')
    const st = $('twin-lib-stations')
    expect([...st.querySelectorAll('h4')].map((x) => x.textContent)).toEqual(['空压机', '储气罐', '后处理', '总管和车间', '柜子和采集'])
    expect(st.querySelectorAll('[aria-label="已上图"]').length).toBe(11)
    expect([...$('twin-lib-tiles').querySelectorAll('[data-template]')].map((x) => x.textContent.trim())).toEqual(['储气罐', '过滤器', '车间'])
    expect($('twin-library').className).toContain('w-[252px]'); expect($('twin-panel').className).toContain('w-[316px]')
  })
  test('模板清单读不到：格子按内置的出（冷站 12 个，空压站不含分集水器和末端），编辑器照常', async () => {
    await open({ library: null, cold: true })
    expect($('twin-lib-tiles').querySelectorAll('[data-template]').length).toBe(12)
  })
  test('/ 跳到搜索框；搜位号只剩那一台；搜不到写「没有找到」+ 设备配置 ↗', async () => {
    await open()
    const e = await press('/'); expect(e.defaultPrevented).toBe(true)
    const s = $('twin-lib-search'); expect(document.activeElement).toBe(s)
    s.value = 'c-02'; s.dispatchEvent(new Event('input')); await settle()
    expect([...$('twin-library').querySelectorAll('button[data-id]')].map((b) => b.dataset.id)).toEqual(['c2'])
    expect($('twin-lib-tiles')).toBeNull()
    s.value = '冷却塔'; s.dispatchEvent(new Event('input')); await settle()
    expect($('twin-lib-empty').textContent).toContain('没有找到「冷却塔」。新设备要先在设备配置里录入')
    expect($('twin-lib-empty').querySelector('a').getAttribute('href')).toContain('tab=devcfg')
  })
  test('点本站设备 = 在画布上选中；点未摆放的也选中', async () => {
    const { cv } = await open({ c4: true, draft: FROZEN })
    libRow('d1').click(); await settle(); expect(cv.props('selected')).toBe('d1')
    libRow('c4').click(); await settle(); expect(cv.props('selected')).toBe('c4')
  })
  test('[ 收起 / 展开左栏；窄于 1280 默认收起，/ 会先展开再进搜索框', async () => {
    await open(); await press('['); expect($('twin-library')).toBeNull(); await press('['); expect($('twin-library')).not.toBeNull()
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    await open({ narrow: true }); expect($('twin-library')).toBeNull()
    await press('/'); expect(document.activeElement).toBe($('twin-lib-search'))
  })
  test('栏底：已隐藏 1 台 · 名字 + 恢复（直接恢复）；两台以上展开逐台恢复', async () => {
    const { cv } = await open()
    cv.vm.$emit('hide', 'c3'); await settle()
    expect($('twin-lib-hidden').textContent).toContain('已隐藏 1 台 · 3# 空压机')
    $('twin-lib-restore').click(); await settle(); expect(devs(cv)).toContain('c3'); expect($('twin-lib-hidden')).toBeNull()
    cv.vm.$emit('hide', 'c3'); await settle(); cv.vm.$emit('hide', 'c2'); await settle()
    $('twin-lib-restore').click(); await settle(); $('twin-lib-restore-c2').click(); await settle()
    expect(devs(cv)).toContain('c2'); expect(devs(cv)).not.toContain('c3')
  })
})

describe('示意图元：加、删、再来一个（§4.3、§4.6）', () => {
  test('键盘按格子：放到可见区中间、自动选中、右栏写「示意图元」；存出去是 assets.add + views.2d.nodes，id 是 m- + 8 位', async () => {
    const { cv } = await open()
    await keyTile('tank.vertical')
    const [id] = newIds(cv)
    expect(id).toMatch(/^m-[a-z0-9]{8}$/); expect(cv.props('selected')).toBe(id); expect(document.activeElement).toBe(node(id))
    expect($('twin-el-kind').textContent).toContain('示意图元'); expect($('twin-name').value).toBe('储气罐')
    const o = await save()
    expect(o.assets.add).toEqual([{ id, template: 'tank.vertical', name: '储气罐' }]); expect(o.views['2d'].nodes[id]).toEqual(xy(cv, id))
    expect(Object.keys(o.views['2d'].nodes)).toEqual(expect.arrayContaining(Object.keys(pos)))   // 第一次放先固化整张图
  })
  test('冷站：分集水器、末端从格子放上图，存出去带模板；重新打开还在，类型没变', async () => {
    const { cv } = await open({ library: null, cold: true })
    await keyTile('header.water'); await keyTile('zone.ahu')
    const o = await save(), ids = newIds(cv)
    expect(o.assets.add.map((a) => [a.template, a.name])).toEqual([['header.water', '分集水器'], ['zone.ahu', '空调末端']])
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    const again = await open({ library: null, cold: true, draft: o })
    expect(newIds(again.cv).sort()).toEqual([...ids].sort()); expect(ids.map((id) => again.cv.props('layout').devices.find((d) => d.id === id).type).sort()).toEqual(['water_header', 'zone'])
  })
  test('空压站的左栏不出分集水器、末端：放上去整张图会换成冷站画法', async () => {
    await open({ library: null }); const t = [...$('twin-lib-tiles').querySelectorAll('[data-template]')].map((b) => b.dataset.template)
    expect(t).toContain('tank.vertical'); expect(t).not.toContain('header.water'); expect(t).not.toContain('zone.ahu')
  })
  test('改名改的是 assets.add 那一项；Del 真删除（存出去没有它），⌘Z 回来；本站设备 Del 还是隐藏', async () => {
    const { cv } = await open()
    await keyTile('zone.workshop'); const [id] = newIds(cv)
    const n = $('twin-name'); n.focus(); n.value = '喷涂车间'; n.dispatchEvent(new Event('input')); await settle(); n.blur(); await settle()
    expect((await save()).assets.add[0].name).toBe('喷涂车间')
    await press('Delete'); expect(devs(cv)).not.toContain(id); expect(toasts.at(-1)).toContain('已删除')
    const o = await save(); expect(o.assets).toBeUndefined(); expect(o.views['2d'].nodes[id]).toBeUndefined()
    await press('z', { metaKey: true }); expect(devs(cv)).toContain(id)
    cv.vm.$emit('select', 'c1'); await settle(); await press('Delete')
    expect((await save()).assets.hide).toEqual(['c1']); expect(devs(cv)).toContain(id)
  })
  test('H 不删示意图元（提示按 Del）；⌘D 再来一个（右下 40、名字加序号、选中新的）；本站设备 ⌘D 不复制', async () => {
    const { cv } = await open()
    await keyTile('filter.line'); const [a] = newIds(cv)
    await press('h'); expect(devs(cv)).toContain(a); expect(toasts.at(-1)).toContain('Del')
    const e = await press('d', { metaKey: true }); expect(e.defaultPrevented).toBe(true)
    const b = newIds(cv).find((x) => x !== a)
    expect(xy(cv, b)).toEqual([xy(cv, a)[0] + 40, xy(cv, a)[1] + 40]); expect(cv.props('selected')).toBe(b)
    expect(cv.props('layout').devices.find((d) => d.id === b).name).toBe('过滤器 2')
    cv.vm.$emit('select', 'c1'); await settle(); await press('d', { metaKey: true })
    expect(newIds(cv)).toHaveLength(2); expect(toasts.at(-1)).toContain('本站设备不能复制')
  })
  // 自审第 1 轮：撤销掉刚加的图元后选中还指着它，Del 落到「隐藏本站设备」写出 assets.hide: ['m-…']（服务端 overlay_orphan），⌘D 报「本站设备不能复制」
  test('⌘Z 撤掉刚加的图元：选中跟着清掉，Del / ⌘D 什么都不做；重做删除后选中、多选里也不留它', async () => {
    const { cv } = await open()
    await keyTile('tank.vertical'); const [id] = newIds(cv)
    await press('z', { metaKey: true }); expect(devs(cv)).not.toContain(id); expect(cv.props('selected')).toBeNull()
    await press('Delete'); await press('d', { metaKey: true })
    expect(toasts.join()).not.toContain('本站设备不能复制'); expect($('twin-undo').getAttribute('title')).not.toContain('隐藏')
    await press('z', { metaKey: true, shiftKey: true }); expect(devs(cv)).toContain(id)
    cv.vm.$emit('group', ['c1', 'c2', id]); await settle()
    await press('Delete'); expect(devs(cv)).not.toContain(id)
    await press('z', { metaKey: true }); await press('z', { metaKey: true, shiftKey: true })   // 重做「从图上拿掉 3 个」
    expect(cv.props('group')).toEqual([]); expect(cv.props('selected')).toBeNull()
    cv.vm.$emit('select', 'c1'); cv.vm.$emit('group', ['c1', id]); await settle()
    await press('z', { metaKey: true }); await press('z', { metaKey: true }); await press('z', { metaKey: true, shiftKey: true })
    const o = await save(); expect(o.assets?.hide || []).not.toContain(id)
  })
  test('隐藏只认本站设备：不在本站设备里的 id 不写进 assets.hide', async () => {
    const { cv } = await open()
    await keyTile('tank.vertical'); const [id] = newIds(cv)
    cv.vm.$emit('hide', id); cv.vm.$emit('hide', 'nope'); await settle()
    const o = await save(); expect(o.assets.hide).toBeUndefined(); expect(devs(cv)).toContain(id)
  })
  test('Del 删图元只出一次提示（提示条），读屏不再念一遍；⌘D 复制改过名的保留名字', async () => {
    const { cv } = await open()
    await keyTile('tank.vertical'); const [id] = newIds(cv)
    const n = $('twin-name'); n.focus(); n.value = '1 号罐'; n.dispatchEvent(new Event('input')); await settle(); n.blur(); await settle()
    await press('d', { metaKey: true })
    const b = newIds(cv).find((x) => x !== id); expect(cv.props('layout').devices.find((d) => d.id === b).name).toBe('1 号罐 2')
    await press('d', { metaKey: true })
    expect(cv.props('layout').devices.map((d) => d.name)).toContain('1 号罐 3')
    const before = $('twin-said').textContent; toasts.length = 0
    await press('Delete'); await new Promise((r) => setTimeout(r, 0)); await settle()
    expect(toasts).toHaveLength(1); expect($('twin-said').textContent).toBe(before)
  })
  test('小浮条：示意图元是改名 / 再来一个 / 删除（没有隐藏、回到自动位置）', async () => {
    const { cv } = await open()
    await keyTile('tank.vertical'); const [id] = newIds(cv)
    expect($('twin-mini-hide')).toBeNull(); expect($('twin-mini-reset')).toBeNull()
    $('twin-mini-delete').click(); await settle(); expect(devs(cv)).not.toContain(id)
  })
  test('删掉的示意图元连着的管道、绑定一起从改动层拿掉', async () => {
    const draft = { schema: OVERLAY_SCHEMA, assets: { add: [{ id: 'm-tank0001', template: 'tank.vertical', name: '干罐 2' }] }, bindings: { 'm-tank0001': { p: 'ai8-01:p_tank' } },
      topology: { pipes_mode: 'manual', pipes: [{ id: 'q1', from: 'v2:out', to: 'm-tank0001:in1' }, { id: 'q2', from: 'v1:out', to: 'f1:in' }] },
      views: { '2d': { nodes: { ...pos, 'm-tank0001': [1300, 400] }, pipes: { q1: [[0, 0], [1, 0]] } } } }
    const { cv } = await open({ draft })
    cv.vm.$emit('delete', 'm-tank0001'); await settle()
    const o = await save()
    expect(o.assets).toBeUndefined(); expect(o.bindings).toBeUndefined(); expect(o.topology.pipes.map((p) => p.id)).toEqual(['q2']); expect(o.views['2d'].pipes).toBeUndefined()
  })
  test('点格子 = 拿起来（再点一下放下 / Esc 不放了），再点画布空白处放在那里（最近的网格点），一步撤销', async () => {
    const { cv } = await open()
    tile('tank.vertical').dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 1 })); await settle()
    expect(tile('tank.vertical').getAttribute('aria-pressed')).toBe('true'); expect($('twin-hint').textContent).toContain('放下「储气罐」')
    await press('Escape'); expect(tile('tank.vertical').getAttribute('aria-pressed')).toBe('false')
    tile('tank.vertical').dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 1 })); await settle()
    const [vx, vy, vw] = $('twin-canvas').querySelector('svg').getAttribute('viewBox').split(/[ ,]+/).map(Number), z = W / vw
    ptr($('twin-canvas'), 'pointerdown', { clientX: 603, clientY: 357 }); await settle()
    const [id] = newIds(cv)
    expect(xy(cv, id)).toEqual([Math.round((vx + 603 / z) / 10) * 10, Math.round((vy + 357 / z) / 10) * 10])
    expect(tile('tank.vertical').getAttribute('aria-pressed')).toBe('false')
    await press('z', { metaKey: true }); expect(newIds(cv)).toEqual([])
  })
})

describe('从左栏拖上画布（§4.3）', () => {
  test('拖示意图元：画布外是小胶囊，进画布有选中框和坐标；松开加上、自动选中；拖到画布外松开什么都不加', async () => {
    const { cv } = await open()
    const t = tile('zone.workshop')
    ptr(t, 'pointerdown', { clientX: -100, clientY: 300 }); await settle()
    ptr(window, 'pointermove', { clientX: -60, clientY: 300 }); await settle()
    expect($('twin-lib-ghost').textContent).toBe('用气车间'); expect($('twin-sel')).toBeNull()
    ptr(window, 'pointermove', { clientX: 700, clientY: 500 }); await settle()
    expect($('twin-lib-ghost')).toBeNull(); expect($('twin-sel')).not.toBeNull(); expect($('twin-drag-tip').textContent).toMatch(/^X \d+ · Y \d+$/)
    ptr(window, 'pointerup', { clientX: 700, clientY: 500 }); await settle()
    const [id] = newIds(cv); expect(id).toBeTruthy(); expect(cv.props('selected')).toBe(id)
    ptr(t, 'pointerdown', { clientX: -100, clientY: 300 }); ptr(window, 'pointermove', { clientX: -50, clientY: 320 }); ptr(window, 'pointerup', { clientX: -50, clientY: 320 }); await settle()
    expect(newIds(cv)).toHaveLength(1)
  })
  test('拖未摆放的 4#：松开 = 摆上图（同从未摆放框拖），不再在「未摆放」里', async () => {
    const { cv } = await open({ c4: true, draft: FROZEN })
    ptr(libRow('c4'), 'pointerdown', { clientX: -100, clientY: 100 })
    ptr(window, 'pointermove', { clientX: 400, clientY: 600 }); await settle(); ptr(window, 'pointerup', { clientX: 400, clientY: 600 }); await settle()
    expect(cv.props('unplaced')).not.toContain('c4'); expect($('twin-lib-unplaced')).toBeNull()
    expect($('twin-undo').getAttribute('title')).toContain('摆上图 4# 空压机')
  })
  test('放下的点不出图幅左边、上边（看板从 0 起画）', async () => {
    const { cv } = await open()
    const [vx, vy, vw] = $('twin-canvas').querySelector('svg').getAttribute('viewBox').split(/[ ,]+/).map(Number), z = W / vw
    ptr(tile('tank.vertical'), 'pointerdown', { clientX: -100, clientY: 0 })
    const sx = (-vx - 200) * z, sy = (-vy - 200) * z   // 图上 (-200, -200)
    ptr(window, 'pointermove', { clientX: Math.max(sx, 1), clientY: Math.max(sy, 1) }); await settle(); ptr(window, 'pointerup', {}); await settle()
    const [id] = newIds(cv), b = boxH({ type: 'tank' }), p = xy(cv, id)
    expect(p[0]).toBeGreaterThanOrEqual(b.w / 2 + 20 - 10); expect(p[1]).toBeGreaterThanOrEqual(b.h / 2 + 20 - 10)
  })
})

describe('多选、对齐、等距（§4.5，视觉稿 f4）', () => {
  test('空白处拖出选框：框住的都选上（未摆放的不算），右栏换成「已选 N 个」，顶栏对齐按钮亮', async () => {
    const { cv } = await open()
    expect($('twin-align-left').disabled).toBe(true)
    ptr($('twin-canvas'), 'pointerdown', { clientX: 2, clientY: 2 }); ptr(window, 'pointermove', { clientX: W - 2, clientY: H - 2 }); await settle()
    expect($('twin-marquee')).not.toBeNull()
    ptr(window, 'pointerup', { clientX: W - 2, clientY: H - 2 }); await settle()
    const g = cv.props('group')
    expect(g.length).toBeGreaterThan(5); expect(g).not.toContain('c4'); expect(cv.props('selected')).toBeNull()
    expect($('twin-multi').textContent).toContain(`已选 ${g.length} 个`); expect($('twin-align-left').disabled).toBe(false)
    expect($('twin-group').dataset.n).toBe(String(g.length))
  })
  test('⇧ 点：加选、再点一下减选；减到 1 个回到单选', async () => {
    const { cv } = await open()
    cv.vm.$emit('select', 'c1'); await settle()
    ptr(node('c2'), 'pointerdown', { shiftKey: true }); node('c2').dispatchEvent(new MouseEvent('click', { bubbles: true, shiftKey: true })); await settle()
    expect(cv.props('group')).toEqual(['c1', 'c2'])   // 按下之后浏览器还有一次 click：不能把多选拆回单选
    ptr(node('c3'), 'pointerdown', { shiftKey: true }); await settle(); expect(cv.props('group')).toEqual(['c1', 'c2', 'c3'])
    ptr(node('c2'), 'pointerdown', { shiftKey: true }); await settle(); expect(cv.props('group')).toEqual(['c1', 'c3'])
    ptr(node('c1'), 'pointerdown', { shiftKey: true }); await settle(); expect(cv.props('group')).toEqual([]); expect(cv.props('selected')).toBe('c3')
  })
  test('⌘A 全选图上的（不含未摆放）；Esc 取消', async () => {
    const { cv } = await open()
    const e = await press('a', { metaKey: true }); expect(e.defaultPrevented).toBe(true)
    expect(cv.props('group').sort()).toEqual(Object.keys(pos).sort())
    await press('Escape'); expect(cv.props('group')).toEqual([])
  })
  test('左对齐：以最左边那台为准，一次一步撤销；悬停先在画布上画虚框、提示条写预告', async () => {
    const { cv } = await open()
    cv.vm.$emit('move', 'c2', [pos.c2[0] + 30, pos.c2[1]]); await settle()
    cv.vm.$emit('group', ['c1', 'c2', 'c3']); await settle()
    $('twin-palign-left').dispatchEvent(new PointerEvent('pointerenter')); await settle()
    expect(document.querySelectorAll('[data-testid="twin-align-ghost"]').length).toBe(1)
    expect($('twin-hint').textContent).toContain('点「左对齐」后 2# 空压机 会左移 30')
    $('twin-palign-left').click(); await settle()
    expect(xy(cv, 'c2')).toEqual(pos.c2); expect($('twin-undo').getAttribute('title')).toContain('左对齐 3 个')
    await press('z', { metaKey: true }); expect(xy(cv, 'c2')).toEqual([pos.c2[0] + 30, pos.c2[1]])
    await press('z', { metaKey: true }); expect(xy(cv, 'c2')).toEqual(pos.c2)   // 再撤才撤掉挪 2#：对齐只占一步
  })
  test('纵向等距（顶栏按钮）：中间那台挪到上下空隙相等；少于 3 个时等距按钮灰着', async () => {
    const { cv } = await open()
    cv.vm.$emit('move', 'c2', [pos.c2[0], pos.c2[1] - 40]); await settle()
    cv.vm.$emit('group', ['c1', 'c2']); await settle(); expect($('twin-align-y').disabled).toBe(true)
    cv.vm.$emit('group', ['c1', 'c2', 'c3']); await settle()
    $('twin-align-y').click(); await settle()
    expect(xy(cv, 'c2')).toEqual(pos.c2)   // 三台同样大，等距 = 中间那台回到正中
  })
  // 真实的图元框：本体（卡片）比吸附占位小、偏上（下面是名称行）。占位 170 高、三台正好隔 170，用占位算间距全是 0
  test('间距、等距按图上画出来的本体算（同选中框），不按占位：三台空压机上下隔 170，本体 70 高 → 间距 100、100', async () => {
    const BODY = { x: -50, y: -55, width: 120, height: 70 }
    const spy = vi.spyOn(SVGGraphicsElement.prototype, 'getBBox').mockImplementation(() => ({ ...BODY }))
    try {
      const { cv } = await open()
      cv.vm.$emit('group', ['c1', 'c2', 'c3']); await settle()
      expect($('twin-gaps').textContent).toBe('现在上下间距是 100、100，已经相等。')
      // 多选的框就是本体（和单选框同一个来源），不是罩着名称行的大框
      const r = document.querySelector('[data-testid="twin-group"] .ted-sel[data-id="c3"]')
      expect([+r.getAttribute('x'), +r.getAttribute('y'), +r.getAttribute('width'), +r.getAttribute('height')]).toEqual([pos.c3[0] - 50 - 4, pos.c3[1] - 55 - 4, 128, 78])
      cv.vm.$emit('move', 'c2', [pos.c2[0] + 7, pos.c2[1] + 30]); await settle()
      cv.vm.$emit('group', ['c1', 'c2', 'c3']); await settle()
      expect($('twin-gaps').textContent).toBe('现在上下间距是 130、70。')
      $('twin-palign-y').click(); await settle()
      expect(xy(cv, 'c2')).toEqual([pos.c2[0] + 7, pos.c2[1]])   // 换回节点坐标：本体偏上 20，节点照样回到正中
      $('twin-palign-left').click(); await settle()
      expect(xy(cv, 'c2')).toEqual(pos.c2)
      expect($('twin-gaps').textContent).toBe('现在上下间距是 100、100，已经相等。')
    } finally { spy.mockRestore() }
  })
  test('焦点框：编辑器不画渲染器罩整台的焦点圈，焦点那台的选中框加粗（单选、多选同一个框）', async () => {
    const { cv } = await open()
    cv.vm.$emit('group', ['c1', 'c2']); await settle()
    node('c2').focus(); await settle()
    expect(document.querySelector('[data-testid="twin-group"] .ted-sel[data-id="c2"]').classList.contains('ted-focus')).toBe(true)
    expect(document.querySelector('[data-testid="twin-group"] .ted-sel[data-id="c1"]').classList.contains('ted-focus')).toBe(false)
    expect(cv.props('group')).toEqual(['c1', 'c2'])
  })
  test('多选后方向键一起挪（相对位置不变，连着按算一步）；整体拖动松开抛 moveMany 一步', async () => {
    const { cv } = await open()
    cv.vm.$emit('group', ['c1', 'v1']); await settle()
    node('c1').focus()
    await press('ArrowRight', {}, node('c1')); await press('ArrowRight', {}, node('c1')); await press('ArrowDown', { shiftKey: true }, node('c1'))
    expect(xy(cv, 'c1')).toEqual([pos.c1[0] + 20, pos.c1[1] + 1]); expect(xy(cv, 'v1')).toEqual([pos.v1[0] + 20, pos.v1[1] + 1])
    await press('z', { metaKey: true }); expect(xy(cv, 'c1')).toEqual(pos.c1); expect(xy(cv, 'v1')).toEqual(pos.v1)
    ptr(node('c1'), 'pointerdown', { clientX: 300, clientY: 300 }); ptr(window, 'pointermove', { clientX: 400, clientY: 300 }); await settle()
    expect($('twin-hint').textContent).toContain('整体挪 2 台')
    ptr(window, 'pointerup', { clientX: 400, clientY: 300 }); node('c1').dispatchEvent(new MouseEvent('click', { bubbles: true })); await settle()
    expect(cv.props('group')).toEqual(['c1', 'v1'])   // 拖完的那次 click 不拆多选
    const d = xy(cv, 'c1')[0] - pos.c1[0]
    expect(d).toBeGreaterThan(0); expect(xy(cv, 'v1')[0] - pos.v1[0]).toBe(d); expect(xy(cv, 'v1')[1] - xy(cv, 'c1')[1]).toBe(pos.v1[1] - pos.c1[1])
    expect($('twin-undo').getAttribute('title')).toContain('移动 2 台')
  })
  test('多选方向键挪出图幅：图幅跟着长（同拖动）', async () => {
    const { cv } = await open()
    cv.vm.$emit('group', ['c1', 'c2']); await settle()
    cv.vm.$emit('nudgeMany', 3000, 0); await settle()
    expect(xy(cv, 'c1')[0]).toBe(pos.c1[0] + 3000)
    const o = await save(); expect(o.views['2d'].size?.[0]).toBeGreaterThanOrEqual(pos.c1[0] + 3000 + 160)   // 右边留 160
  })
  test('多选 Del：本站设备隐藏、示意图元删除，一步', async () => {
    const { cv } = await open()
    await keyTile('tank.vertical'); const [id] = newIds(cv)
    cv.vm.$emit('group', ['c1', id]); await settle()
    await press('Delete')
    expect(devs(cv)).not.toContain('c1'); expect(devs(cv)).not.toContain(id)
    await press('z', { metaKey: true }); expect(devs(cv)).toEqual(expect.arrayContaining(['c1', id]))
  })
})

describe('小地图（§4.1）', () => {
  test('右下角，画了图上每台和视窗框；点一下把视窗挪过去', async () => {
    const { cv } = await open()
    const mm = $('twin-minimap')
    expect(mm.querySelectorAll('rect').length).toBe(Object.keys(pos).length + 1)
    mm.getBoundingClientRect = () => ({ left: 0, top: 0, right: 184, bottom: 116, width: 184, height: 116 })
    const vb0 = $('twin-canvas').querySelector('svg').getAttribute('viewBox')
    ptr(mm, 'pointerdown', { clientX: 170, clientY: 100 }); ptr(window, 'pointerup', {}); await settle()
    expect($('twin-canvas').querySelector('svg').getAttribute('viewBox')).not.toBe(vb0)
    const vb1 = $('twin-canvas').querySelector('svg').getAttribute('viewBox')
    await press('ArrowLeft', {}, mm); expect($('twin-canvas').querySelector('svg').getAttribute('viewBox')).not.toBe(vb1)
    expect(cv.props('selected')).toBeNull()   // 方向键在小地图上是平移，不挪设备
  })
  test('按住拖动：视窗跟着平移；松开后再移动鼠标视窗不动', async () => {
    await open()
    const mm = $('twin-minimap'), vb = () => $('twin-canvas').querySelector('svg').getAttribute('viewBox')
    mm.getBoundingClientRect = () => ({ left: 0, top: 0, right: 184, bottom: 116, width: 184, height: 116 })
    ptr(mm, 'pointerdown', { clientX: 40, clientY: 40 }); await settle()
    const seen = [vb()]
    for (const x of [70, 100, 130]) { ptr(window, 'pointermove', { clientX: x, clientY: 60 }); await settle(); seen.push(vb()) }
    expect(new Set(seen).size).toBe(4)   // 每次移动都挪了
    const x0 = (s) => +s.split(' ')[0]
    expect(x0(seen[3])).toBeGreaterThan(x0(seen[1]))
    ptr(window, 'pointerup', { clientX: 130, clientY: 60 }); await settle()
    const end = vb()
    ptr(window, 'pointermove', { clientX: 10, clientY: 10 }); ptr(window, 'pointermove', { clientX: 180, clientY: 110 }); await settle()
    expect(vb()).toBe(end)
  })
})

describe('2D / 3D 预览里 F1 的键都不起作用', () => {
  for (const m of ['2d', '3d']) test(`${m}：⌘A、⌘D、Del、[、/ 不改图、不动选中`, async () => {
    const { w } = await open()
    await keyTile('tank.vertical'); const id = newIds(w.findComponent(Canvas))[0]
    $(`twin-mode-${m}`).click(); await settle()
    const undo = $('twin-undo').getAttribute('title')
    // 预览里没有左栏、小地图；2D 预览的画布上空白处拖框不选东西
    expect($('twin-library')).toBeNull(); expect($('twin-minimap')).toBeNull()
    if (m === '2d') {
      const st = $('twin-canvas'); st.getBoundingClientRect = () => ({ left: 0, top: 0, right: W, bottom: H, width: W, height: H, x: 0, y: 0 })
      ptr(st, 'pointerdown', { clientX: 2, clientY: 2 }); ptr(window, 'pointermove', { clientX: W - 2, clientY: H - 2 }); await settle()
      expect($('twin-marquee')).toBeNull()
      ptr(window, 'pointerup', { clientX: W - 2, clientY: H - 2 }); await settle()
      expect(w.findComponent(Canvas).props('group')).toEqual([])
    }
    for (const [k, o] of [['a', { metaKey: true }], ['d', { metaKey: true }], ['Delete', {}], ['[', {}], ['/', {}]]) {
      const e = await press(k, o); expect(e.defaultPrevented, k).toBe(false)
    }
    expect($('twin-undo').getAttribute('title')).toBe(undo); expect(toasts.join()).not.toContain('已删除')
    $('twin-mode-edit').click(); await settle()
    const cv = w.findComponent(Canvas); expect(devs(cv)).toContain(id); expect(newIds(cv)).toHaveLength(1); expect(cv.props('group')).toEqual([])
  })
})
describe('快捷键表（F1 的键）', () => {
  test('? 里有 Del、⌘D、⇧ 点、⌘A、/、[', async () => {
    await open(); await press('?')
    const t = $('twin-shortcuts').textContent
    for (const k of ['删除示意图元', '⌘D', '⇧ + 点 / 拖框', '⌘A', '跳到左栏的搜索框', '收起 / 展开左栏']) expect(t).toContain(k)
  })
})
