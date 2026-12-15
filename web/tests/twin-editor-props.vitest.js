// 孪生图编辑器 E3a：右栏、改名 / 位号 / 标题、隐藏 / 恢复、回到自动位置、底栏问题条、「去摆放」（编辑器设计 §3.2、§3.3，视觉稿 m3-props）。
// 编辑器用真组件，只 mock 接口；画布抛事件用 $emit 模拟。
import { describe, test, expect, vi, afterEach, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const calls = vi.hoisted(() => [])
const toasts = vi.hoisted(() => [])
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast: Object.assign((m) => toasts.push(m), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => (calls.push(k), k in api ? api[k](...a) : Promise.reject(new Error(`没 mock：${String(k)}`))) }) }))
import { me } from '../src/admin/me.js'
import { OVERLAY_SCHEMA } from '../src/admin/twin-editor/model.js'
import { freeze2D } from '../src/twin/state.js'
import { mockTwinLayout } from '../src/api/mock.js'
import '../src/admin/views/TwinEditor.vue'   // 先载入：门口按需分包，第一次 import 慢，settle 等不到
import Canvas from '../src/admin/twin-editor/Canvas.vue'
import TwinIssues from '../src/admin/components/TwinIssues.vue'
// 快捷键按 Mac 的写法断言（⌘Z）；happy-dom 的 platform 随跑测试的机器变，钉成 Mac
beforeEach(() => Object.defineProperty(navigator, 'platform', { configurable: true, get: () => 'MacIntel' }))
afterEach(() => { delete navigator.platform })

const settle = async () => { for (let i = 0; i < 10; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const mounted = []
const anim = Element.prototype.animate
beforeEach(() => { Element.prototype.animate = undefined; toasts.length = 0; calls.length = 0 })
afterEach(() => { Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; for (const k of Object.keys(api)) delete api[k]; globalThis.localStorage?.clear?.() })

const P = { id: 21, code: 'st-21', name: '一号空压站', tenant: { id: 1, name: '华东精密' } }
const ISSUES = [{ level: 'warn', code: 'unbound_point', msg: '必绑测点 dp（压差）未绑', ref: 'f2' }, { level: 'error', code: 'dangling_pipe', msg: '悬空管道', ref: 'd1' }]
function stub(o = {}) {
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  me.value = fixtureMe('platform_admin')
  Object.assign(api, {
    project: async () => P, twin: async () => ({ station_id: 21, source: 'db', published: { id: 7, seq: 7, mode: 'overlay' }, draft_rev: 3, draft: null, can_edit: true, issues: {}, devices: {} }),
    twinLive: async () => ({ devices: { c1: { state: 'LOAD', values: [{ key: 'p', name: '排气压力', value: 0.72, unit: 'MPa' }] } } }),
    twinDraft: async () => (o.draft ? { draft_rev: 5, mode: 'overlay', content: o.draft } : { draft_rev: 5, mode: null, content: null }), twinExport: async () => ({ schema: OVERLAY_SCHEMA }),
    twinPreview: vi.fn(async () => ({ layout: mockTwinLayout(), issues: o.issues || [] })),
    twinSaveDraft: vi.fn(async (sid, rev) => ({ draft_rev: rev + 1, at: '2026-12-10T06:32:00Z' })),
  })
}
async function open(path = '/projects/21/twin', o) {
  stub(o)
  const routes = [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }]
  const router = createRouter({ history: createMemoryHistory(), routes }); router.push(path); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle()
  return { w, cv: w.findComponent(Canvas) }
}
const input = async (s, v, end = 'blur') => { const el = $(s); el.focus(); el.value = v; el.dispatchEvent(new Event('input')); await settle(); if (end) { end === 'blur' ? el.blur() : el.dispatchEvent(new KeyboardEvent('keydown', { key: end })); await settle() } }
const key = async (k) => { const e = new KeyboardEvent('keydown', { key: k, cancelable: true }); window.dispatchEvent(e); await settle(); return e }
const row = (id) => document.querySelector(`[data-testid="twin-dev-list"] [data-id="${id}"]`)
const devOf = (cv, id) => cv.props('layout').devices.find((d) => d.id === id)
const pos = freeze2D(mockTwinLayout())

describe('右栏（§3.2）', () => {
  test('这张图：三个数、设备清单；点名字选中并切到「选中设备」，写着读数、台账名、设备配置链接', async () => {
    const { cv } = await open()
    const n = mockTwinLayout().devices.filter((d) => d.view !== '3d').length
    expect($('twin-counts').textContent.replace(/\s/g, '')).toBe(`${n}已上图0未摆放0已隐藏`)
    row('c1').querySelector('button').click(); await settle()
    expect(cv.props('selected')).toBe('c1'); expect($('twin-dev-props').textContent).toContain('1# 空压机')
    expect($('twin-name-note').textContent).toContain('设备台账里仍叫「1# 空压机」'); expect($('twin-name-reset')).toBeNull()
    expect($('twin-vals').textContent).toContain('排气压力'); expect($('twin-dev-props').querySelector('a').getAttribute('href')).toBe('/projects/21?tab=devcfg')
    expect([$('twin-pos-x').value, $('twin-pos-y').value]).toEqual(pos.c1.map(String))
  })
  test('改名：打字时图上即时变、不进撤销栈；回车 / 失焦才算一步「改名」；Esc 取消；恢复原名', async () => {
    const { cv } = await open('/projects/21/twin?select=c1')
    expect(cv.props('selected')).toBe('c1')
    await input('twin-name', '主机 A', null)
    expect(devOf(cv, 'c1').name).toBe('主机 A'); expect($('twin-undo').disabled).toBe(true)
    $('twin-name').blur(); await settle()
    expect($('twin-undo').title).toBe('撤销：改名 1# 空压机（⌘Z）'); expect(devOf(cv, 'c1').name).toBe('主机 A')
    expect($('twin-name-reset')).not.toBeNull()
    await input('twin-name', '乱打', 'Escape')
    expect(devOf(cv, 'c1').name).toBe('主机 A'); expect($('twin-name').value).toBe('主机 A')
    await input('twin-tag', 'GA-01')
    expect(devOf(cv, 'c1').tag).toBe('GA-01')
    $('twin-name-reset').click(); await settle()
    expect(devOf(cv, 'c1')).toMatchObject({ name: '1# 空压机', tag: 'C-01' })   // 台账的位号
    $('twin-save').click(); await settle()
    expect(api.twinSaveDraft).not.toHaveBeenCalled()   // 恢复原名后和台账一样：改动层里不留，和打开时一样，不发请求
    $('twin-undo').click(); await settle(); expect(devOf(cv, 'c1')).toMatchObject({ name: '主机 A', tag: 'GA-01' })
  })
  test('边打名字边点图上另一台：选中先换、失焦后到，名字仍改在原来那台上，框里换成新那台的', async () => {
    const { cv } = await open('/projects/21/twin?select=c1')
    await input('twin-name', '主机 A', null)
    cv.vm.$emit('select', 'c2'); await settle(); $('twin-name').blur(); await settle()
    expect(devOf(cv, 'c1').name).toBe('主机 A'); expect(devOf(cv, 'c2').name).toBe('2# 空压机'); expect($('twin-name').value).toBe('2# 空压机')
  })
  test('双击图上的设备：选中、焦点进名称框；改标题是一步「改标题」', async () => {
    const { cv } = await open()
    cv.vm.$emit('rename', 'c2'); await settle()
    expect(cv.props('selected')).toBe('c2'); expect(document.activeElement).toBe($('twin-name'))
    cv.vm.$emit('select', null); await settle()
    await input('twin-title', '一号站 · 压缩空气')
    expect(cv.props('layout').title).toBe('一号站 · 压缩空气'); expect($('twin-undo').title).toBe('撤销：改标题（⌘Z）')
  })
  test('X / Y 输入：回车算一步移动；不是数就退回原值', async () => {
    const { cv } = await open('/projects/21/twin?select=c1')
    await input('twin-pos-x', String(pos.c1[0] + 50), 'Enter'); $('twin-pos-x').blur(); await settle()
    expect(cv.props('layout').view2d.nodes.c1).toEqual([pos.c1[0] + 50, pos.c1[1]]); expect($('twin-undo').title).toBe('撤销：移动 1# 空压机（⌘Z）')
    await input('twin-pos-y', 'abc')
    expect($('twin-pos-y').value).toBe(String(pos.c1[1])); expect($('twin-issue-bar').textContent).toContain(`X ${pos.c1[0] + 50} Y ${pos.c1[1]} · 已选 1 个`)
  })
  test('回到自动位置：挪过的设备回到自动位置', async () => {
    const { cv } = await open('/projects/21/twin?select=c1')
    cv.vm.$emit('move', 'c1', [pos.c1[0] + 40, pos.c1[1] + 20]); await settle()
    $('twin-reset').click(); await settle()
    expect(cv.props('layout').view2d.nodes.c1).toEqual(pos.c1); expect($('twin-undo').title).toBe('撤销：回到自动位置 1# 空压机（⌘Z）')
  })
})

describe('隐藏 / 恢复（§3.3）', () => {
  test('H 隐藏选中的设备（连着的管道一起收起），进「已隐藏」；眼睛按钮恢复回原位；撤销 / 重做', async () => {
    const { cv } = await open('/projects/21/twin?select=c2')
    cv.vm.$emit('move', 'c2', [pos.c2[0] + 30, pos.c2[1]]); await settle()
    await key('h')
    expect(devOf(cv, 'c2')).toBeUndefined(); expect(cv.props('selected')).toBeNull()
    expect(cv.props('layout').links.some((l) => l.includes('c2'))).toBe(false)
    expect(row('c2').dataset.state).toBe('hidden'); expect($('twin-undo').title).toBe('撤销：隐藏 2# 空压机（⌘Z）')
    expect($('twin-eye-c2').getAttribute('aria-label')).toBe('恢复 2# 空压机')
    $('twin-eye-c2').click(); await settle()
    expect(row('c2').dataset.state).toBe('placed'); expect(cv.props('layout').view2d.nodes.c2).toEqual([pos.c2[0] + 30, pos.c2[1]])   // 隐藏前挪过的位置放回去
    $('twin-undo').click(); await settle(); expect(devOf(cv, 'c2')).toBeUndefined()
    $('twin-redo').click(); await settle(); expect(devOf(cv, 'c2')).toBeDefined()
  })
  test('Del / Backspace 也是隐藏（这一档不删设备），提示「已隐藏，可在右栏恢复」；输入框里打字不触发', async () => {
    const { cv } = await open('/projects/21/twin?select=c3')
    $('twin-name').focus(); const e = new KeyboardEvent('keydown', { key: 'Delete', bubbles: true, cancelable: true }); $('twin-name').dispatchEvent(e); await settle()
    expect(devOf(cv, 'c3')).toBeDefined()
    $('twin-name').blur(); await key('Delete')
    expect(devOf(cv, 'c3')).toBeUndefined(); expect(toasts).toEqual(['已隐藏，可在右栏恢复'])
  })
  test('第一次固化前就隐藏、之后又恢复的设备：固化时它不在图上，恢复后落到「未摆放」，等人摆（不自己挑个位置）', async () => {
    const { cv } = await open('/projects/21/twin?select=c2')
    $('twin-hide').click(); await settle()
    cv.vm.$emit('move', 'c1', [pos.c1[0] + 40, pos.c1[1]]); await settle()   // 第一次拖动：固化整张图（c2 不在图上，没写坐标）
    $('twin-panel-map').click(); await settle(); $('twin-eye-c2').click(); await settle()
    expect(row('c2').dataset.state).toBe('unplaced'); expect(cv.props('unplaced')).toEqual(['c2'])
    expect($('twin-issue-cur').textContent).toContain('2# 空压机')
    cv.vm.$emit('move', 'c2', [pos.c2[0], pos.c2[1]]); await settle(); $('twin-panel-map').click(); await settle()
    expect(row('c2').dataset.state).toBe('placed'); expect($('twin-undo').title).toBe('撤销：摆上图 2# 空压机（⌘Z）')
  })
})

describe('底栏问题条和「去摆放」', () => {
  test('错误在前；定位 = 选中（居中在 e2e 里看）；‹ › 翻条；隐藏的设备的问题不再列', async () => {
    const { cv } = await open('/projects/21/twin', { issues: ISSUES })
    const bar = $('twin-issue-bar')
    expect(bar.textContent).toContain('1 错误'); expect(bar.textContent).toContain('1 提醒'); expect(bar.textContent).toContain('1 / 2')
    $('twin-issue-locate').click(); await settle(); expect(cv.props('selected')).toBe('d1')
    bar.querySelector('[aria-label="下一条"]').click(); await settle(); expect($('twin-issue-cur').textContent).toContain('2 / 2')
    await key('h'); expect(bar.textContent).toContain('0 错误')
  })
  test('没问题时写「没有问题，图是完整的」；预览时右栏和底栏都收起', async () => {
    await open()
    expect($('twin-issue-bar').textContent).toContain('没有问题'); expect($('twin-panel')).not.toBeNull()
    $('twin-mode-2d').click(); await settle()
    expect($('twin-panel')).toBeNull(); expect($('twin-issue-bar')).toBeNull()
  })
  test('问题清单：「新设备没摆到图上」且给了编辑器地址才有「去摆放」，链到 ?select=', async () => {
    const { createRouter: cr } = await import('vue-router')
    const router = cr({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
    const rows = [{ level: 'warn', code: 'new_device', title: '4# 空压机', dev: 'c4' }, { level: 'warn', code: 'unbound_point', title: 'F-02', dev: 'f2' }]
    const w = mount(TwinIssues, { props: { rows, locate: true, place: '/projects/21/twin' }, global: { plugins: [router] } })
    expect(w.findAll('[data-testid="twin-issue-place"]').map((a) => a.attributes('href'))).toEqual(['/projects/21/twin?select=c4'])
    await w.setProps({ place: undefined }); expect(w.find('[data-testid="twin-issue-place"]').exists()).toBe(false); w.unmount()
  })
})

// ---------- 自审（#160）补的 ----------
const saved = (k = -1) => api.twinSaveDraft.mock.calls.at(k)[2]
const writes = () => calls.filter((k) => !['project', 'twin', 'twinDraft', 'twinPreview', 'twinExport', 'twinLive', 'twinLibrary'].includes(k))   // 打开时的读之外
const nodes = Object.fromEntries(Object.entries(pos).map(([k, p]) => [k, [p[0], p[1]]]))
const DRAFT = { schema: OVERLAY_SCHEMA, views: { '2d': { nodes } }, assets: { patch: { c2: { name: '备用机', tag: 'B-2' } } }, bindings: { c2: { p_kw: 'meter-c2:p_total' } } }

describe('保存出去的内容（问题 C：只改图上的显示，不碰台账）', () => {
  test('改名 / 改位号后保存：只发一次存草稿，内容里只多了 assets.patch.c1.{name, tag}，别的接口一个没调', async () => {
    await open('/projects/21/twin?select=c1')
    calls.length = 0
    await input('twin-name', '主机 A'); await input('twin-tag', 'GA-01')
    $('twin-save').click(); await settle()
    expect(writes()).toEqual(['twinSaveDraft'])
    expect(saved()).toEqual({ schema: OVERLAY_SCHEMA, assets: { patch: { c1: { name: '主机 A', tag: 'GA-01' } } } })
  })
  test('隐藏后保存：这台的位置、改名、绑定都从改动层拿掉，只在 assets.hide 里；恢复后再保存，三样原样回来', async () => {
    await open('/projects/21/twin?select=c2', { draft: DRAFT })
    await key('h'); $('twin-save').click(); await settle()
    const a = saved()
    expect(a.assets.hide).toEqual(['c2']); expect(a.views['2d'].nodes.c2).toBeUndefined(); expect(a.assets.patch?.c2).toBeUndefined(); expect(a.bindings?.c2).toBeUndefined()
    expect(a.views['2d'].nodes.c1).toEqual(nodes.c1)   // 别的设备不动
    $('twin-eye-c2').click(); await settle(); $('twin-save').click(); await settle()
    expect(saved()).toEqual(DRAFT)
    expect(writes().every((k) => k === 'twinSaveDraft')).toBe(true)
  })
  test('隐藏行显示隐藏前图上的名字（改过名的），恢复后图上也是这个名字', async () => {
    const { cv } = await open('/projects/21/twin?select=c2', { draft: DRAFT })
    await key('h')
    expect(row('c2').textContent).toContain('备用机'); expect(row('c2').textContent).toContain('B-2')
    $('twin-eye-c2').click(); await settle(); expect(devOf(cv, 'c2').name).toBe('备用机')
  })
})

describe('输入法和无障碍', () => {
  test('中文输入法选词的回车（isComposing）不提交改名；取消候选的 Esc 不取消编辑；正常回车才提交', async () => {
    const { cv } = await open('/projects/21/twin?select=c1')
    await input('twin-name', '主机', null)
    const ime = (k) => { $('twin-name').dispatchEvent(new KeyboardEvent('keydown', { key: k, isComposing: true, bubbles: true })) }
    ime('Enter'); ime('Escape'); await settle()
    expect(document.activeElement).toBe($('twin-name')); expect($('twin-undo').disabled).toBe(true); expect(devOf(cv, 'c1').name).toBe('主机')
    $('twin-name').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); await settle()
    expect($('twin-undo').title).toBe('撤销：改名 1# 空压机（⌘Z）')
  })
  test('页签：tablist / tabpanel 对上，左右方向键切换；清单里选中的那台 aria-current；显示开关的 aria-checked 是实际状态', async () => {
    await open('/projects/21/twin?select=c1')
    const tabs = $('twin-panel-map').parentElement, panel = () => document.getElementById('twin-tabpanel')
    expect(panel().getAttribute('role')).toBe('tabpanel'); expect(panel().getAttribute('aria-labelledby')).toBe('twin-tab-dev'); expect($('twin-panel-dev').getAttribute('aria-controls')).toBe('twin-tabpanel')
    expect($('twin-show').getAttribute('aria-checked')).toBe('true')
    tabs.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true })); await settle()
    expect($('twin-panel-map').getAttribute('aria-selected')).toBe('true'); expect(document.activeElement).toBe($('twin-panel-map'))
    expect(row('c1').querySelector('[aria-current]').getAttribute('aria-current')).toBe('true'); expect(row('c2').querySelector('[aria-current]')).toBeNull()
    tabs.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true })); await settle()
    expect($('twin-panel-dev').getAttribute('aria-selected')).toBe('true')
  })
})

describe('底栏和 ?select= 的边界', () => {
  test('错误 / 提醒 / 提示三个数加起来 = 翻页总数；标题用图上的名字（改过名就是新名字）', async () => {
    await open('/projects/21/twin?select=f2', { issues: [...ISSUES, { level: 'info', code: 'point_gone', msg: '测点已不在本站' }] })
    const b = $('twin-issue-bar').textContent
    expect(b).toContain('1 错误'); expect(b).toContain('1 提醒'); expect($('twin-issue-info').textContent).toContain('1 提示'); expect(b).toContain('1 / 3')
    await input('twin-name', '末端精滤')
    $('twin-issue-bar').querySelector('[aria-label="下一条"]').click(); await settle()
    expect($('twin-issue-cur').textContent).toContain('末端精滤')
  })
  test('?select= 重复给（数组）取第一个；指向不存在 / 已隐藏的设备：不选', async () => {
    let { cv } = await open('/projects/21/twin?select=c1&select=c2'); expect(cv.props('selected')).toBe('c1')
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = '';
    ({ cv } = await open('/projects/21/twin?select=nope')); expect(cv.props('selected')).toBeNull()
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = '';
    ({ cv } = await open('/projects/21/twin?select=c2', { draft: { schema: OVERLAY_SCHEMA, assets: { hide: ['c2'] } } })); expect(cv.props('selected')).toBeNull()
    expect(row('c2').dataset.state).toBe('hidden')
  })
})

// ---------- 第 1 轮评审（Codex / Opus）补的 ----------
describe('隐藏存过、重新打开再恢复（§3.3：之前隐藏的恢复后先落到未摆放）', () => {
  test('落到「未摆放」、名字回到台账里的叫法、画布按未摆放画；再保存时旧的位置 / 改名 / 绑定不会被带回来', async () => {
    await open('/projects/21/twin?select=c2', { draft: DRAFT })
    await key('h'); $('twin-save').click(); await settle()
    const hiddenSaved = saved()
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    const { cv } = await open('/projects/21/twin', { draft: hiddenSaved })   // 刷新：本次打开期间的 stash 没了
    expect(row('c2').dataset.state).toBe('hidden'); expect(row('c2').textContent).toContain('2# 空压机')
    $('twin-eye-c2').click(); await settle()
    expect(row('c2').dataset.state).toBe('unplaced'); expect(row('c2').textContent).toContain('2# 空压机'); expect(row('c2').textContent).not.toContain('备用机')
    expect(cv.props('unplaced')).toEqual(['c2']); expect(devOf(cv, 'c2').name).toBe('2# 空压机')
    $('twin-save').click(); await settle()
    const a = saved()
    expect(a.assets?.hide).toBeUndefined(); expect(a.views['2d'].nodes.c2).toBeUndefined(); expect(a.assets?.patch?.c2).toBeUndefined(); expect(a.bindings?.c2).toBeUndefined()
  })
})

test('边打名字边换选中：换的那一刻（还没失焦）就记一步「改名」在原来那台上，框里已经是新那台的名字', async () => {
  const { cv } = await open('/projects/21/twin?select=c1')
  await input('twin-name', '主机 A', null)
  cv.vm.$emit('select', 'c2'); await settle()
  expect(document.activeElement).toBe($('twin-name'))   // 还没失焦
  expect($('twin-name').value).toBe('2# 空压机'); expect($('twin-undo').title).toBe('撤销：改名 1# 空压机（⌘Z）'); expect(devOf(cv, 'c1').name).toBe('主机 A')
})

test('「显示这台设备」几个字点了不触发隐藏；开关的名字来自这几个字（aria-labelledby）', async () => {
  const { cv } = await open('/projects/21/twin?select=c1')
  const sw = $('twin-show'), label = document.getElementById(sw.getAttribute('aria-labelledby'))
  expect(label.textContent).toBe('显示这台设备'); expect(sw.closest('label')).toBeNull()
  label.click(); await settle(); expect(devOf(cv, 'c1')).toBeDefined()
  sw.click(); await settle(); expect(devOf(cv, 'c1')).toBeUndefined()
})

test('问题清单：焦点在「去摆放」上按回车不被整行拦下（链接照常跳转、不定位）；整行自己的回车 / 空格照样定位', async () => {
  const { createRouter: cr } = await import('vue-router')
  const router = cr({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  const rows = [{ level: 'warn', code: 'new_device', title: '4# 空压机', dev: 'c4' }]
  const w = mount(TwinIssues, { props: { rows, locate: true, place: '/projects/21/twin' }, global: { plugins: [router] }, attachTo: document.body })
  const link = w.find('[data-testid="twin-issue-place"]').element
  const e = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }); link.dispatchEvent(e)
  expect(e.defaultPrevented).toBe(false); expect(w.emitted('locate')).toBeUndefined()
  link.click(); await settle(); expect(router.currentRoute.value.fullPath).toBe('/projects/21/twin?select=c4')   // 回车在浏览器里就是这次点击（e2e 里用真键盘按）
  const li = w.find('[data-testid="twin-issue"]')
  await li.trigger('keydown', { key: 'Enter' }); await li.trigger('keydown', { key: ' ' })
  expect(w.emitted('locate')).toEqual([['c4'], ['c4']]); w.unmount()
})
