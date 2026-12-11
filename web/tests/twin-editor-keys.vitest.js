// 孪生图编辑器 E3c：快捷键表（Windows 写 Ctrl / Alt）、键盘选设备和挪动、↵ / F2 改名、读屏播报、选中设备上方的小浮条、右栏收起（编辑器设计 §3.3、§6，视觉稿 m3）。
// 编辑器用真组件，只 mock 接口；键盘事件直接发在设备节点 / window 上（画布在 window 的捕获阶段收键）。
import { describe, test, expect, vi, afterEach, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.reject(new Error(`没 mock：${String(k)}`))) }) }))
import { me } from '../src/admin/me.js'
import { OVERLAY_SCHEMA, moveNode, emptyOverlay } from '../src/admin/twin-editor/model.js'
import { kbd, SHORTCUTS } from '../src/admin/twin-editor/keys.js'
import { freeze2D } from '../src/twin/state.js'
import { mockTwinLayout } from '../src/api/mock.js'
import '../src/admin/views/TwinEditor.vue'   // 先载入：门口按需分包，第一次 import 慢
import Canvas from '../src/admin/twin-editor/Canvas.vue'

const settle = async () => { for (let i = 0; i < 10; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const mounted = []
const anim = Element.prototype.animate
// 画布量到尺寸才画图（ResizeObserver）：happy-dom 里给一个 1100 × 700 的
beforeEach(() => { vi.stubGlobal('ResizeObserver', class { constructor(cb) { this.cb = cb } observe() { this.cb([{ contentRect: { width: 1100, height: 700 } }]) } disconnect() {} }) })
beforeEach(() => { Element.prototype.animate = undefined; const m = new Map(); vi.stubGlobal('localStorage', { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k), clear: () => m.clear() }) })
afterEach(() => { vi.unstubAllGlobals(); delete navigator.platform; Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; for (const k of Object.keys(api)) delete api[k] })

const P = { id: 21, code: 'st-21', name: '一号空压站', tenant: { id: 1, name: '华东精密' } }
const pos = freeze2D(mockTwinLayout())
const CTX = { auto: mockTwinLayout(), layout: mockTwinLayout(), freeze: freeze2D }
async function open({ draft = null, narrow = false } = {}) {
  window.matchMedia = (q) => ({ matches: narrow && q.includes('1099.98'), media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  me.value = fixtureMe('platform_admin')
  Object.assign(api, {
    project: async () => P, twin: async () => ({ station_id: 21, source: 'db', published: { id: 7, seq: 7, mode: 'overlay' }, draft_rev: 3, draft: null, can_edit: true, issues: {}, devices: {} }),
    twinLive: async () => ({ devices: {} }), twinExport: async () => ({ schema: OVERLAY_SCHEMA }),
    twinDraft: async () => (draft ? { draft_rev: 5, mode: 'overlay', content: draft } : { draft_rev: 5, mode: null, content: null }),
    twinPreview: vi.fn(async () => ({ layout: mockTwinLayout(), issues: [{ level: 'warn', code: 'unbound_point', msg: '必绑测点没有绑', ref: 'f2' }] })),
    twinSaveDraft: vi.fn(async (sid, rev) => ({ draft_rev: rev + 1, at: '2026-12-10T06:32:00Z' })),
  })
  const routes = [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }]
  const router = createRouter({ history: createMemoryHistory(), routes }); router.push('/projects/21/twin'); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle()
  return { w, cv: w.findComponent(Canvas) }
}
const node = (id) => document.querySelector(`[data-testid="twin-canvas"] .tw-node[data-id="${id}"]`)
const press = async (el, key, o = {}) => { const e = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...o }); (el || window).dispatchEvent(e); await settle(); return e }
const xy = (cv, id) => cv.props('layout').view2d.nodes[id].slice(0, 2)
const said = () => $('twin-said').textContent

describe('快捷键表（§6）', () => {
  test('kbd()：Mac 照写 ⌘ ⇧ ⌥ ↵，Windows 换成 Ctrl / Shift / Alt / Enter；表里每一行都换得干净', () => {
    expect(kbd('⇧⌘Z', true)).toBe('⇧⌘Z')
    expect([kbd('⌘Z / ⇧⌘Z', false), kbd('⌥ 按住', false), kbd('⌘ + 滚轮', false), kbd('↵ / F2', false), kbd('Tab / ⇧Tab', false), kbd('⌘↵', false)]).toEqual(['Ctrl+Z / Ctrl+Shift+Z', 'Alt 按住', 'Ctrl + 滚轮', 'Enter / F2', 'Tab / Shift+Tab', 'Ctrl+Enter'])
    for (const [k] of SHORTCUTS) expect(kbd(k, false)).not.toMatch(/[⌘⌥⇧↵]/)
  })
  test('? 打开快捷键表：Windows 上写 Ctrl+Z、Alt；Mac 上写 ⌘Z；表开着时 ⌘Z 不撤销', async () => {
    Object.defineProperty(navigator, 'platform', { configurable: true, get: () => 'Win32' })
    const { cv } = await open()
    cv.vm.$emit('move', 'c1', [pos.c1[0] + 40, pos.c1[1]]); await settle()
    await press(null, '?')
    const t = $('twin-shortcuts').textContent
    expect(t).toContain('Ctrl+Z / Ctrl+Shift+Z'); expect(t).toContain('Alt 按住'); expect(t).not.toContain('⌘')
    await press(null, 'z', { ctrlKey: true }); expect(xy(cv, 'c1')).toEqual([pos.c1[0] + 40, pos.c1[1]])
  })
  test('Mac 上写 ⌘Z / ⇧⌘Z；顶栏的「快捷键」按钮也能打开', async () => {
    Object.defineProperty(navigator, 'platform', { configurable: true, get: () => 'MacIntel' })
    await open(); $('twin-keys').click(); await settle(); expect($('twin-shortcuts').textContent).toContain('⌘Z / ⇧⌘Z')
  })
})

describe('键盘选设备和挪动（§3.3、§6）', () => {
  // 2# 整个压在 1# 上（同一个位置）：鼠标点不到下面那台，键盘要能选到、能挪
  const STACKED = () => moveNode(emptyOverlay(), 'c2', pos.c1, CTX)
  test('Tab 一台一台往下选、每台只到一次（被整个压住的 2# 也选得到）；⇧Tab 往回；到头了 Tab 交还给浏览器', async () => {
    const { cv } = await open({ draft: STACKED() })
    const ids = [...document.querySelectorAll('[data-testid="twin-canvas"] .tw-node')].map((n) => n.dataset.id)
    const seen = []
    let el = node(ids[0]), e
    el.focus()
    for (;;) { e = await press(document.activeElement?.closest?.('.tw-node') || el, 'Tab'); if (!e.defaultPrevented) break; seen.push(cv.props('selected')) }
    expect(seen.length).toBe(ids.length - 1); expect(new Set(seen).size).toBe(seen.length); expect(seen).toContain('c2')
    const last = cv.props('selected'), prev = seen[seen.length - 2]
    await press(node(last), 'Tab', { shiftKey: true }); expect(cv.props('selected')).toBe(prev)
  })
  test('被压住的 2#：方向键挪 10（一格）、⇧ + 方向键挪 1；连着按算一步撤销；顶栏变「有改动没保存」、播报新坐标', async () => {
    const { cv } = await open({ draft: STACKED() })
    cv.vm.$emit('select', 'c2'); await settle()
    const [x, y] = xy(cv, 'c2')
    await press(node('c2'), 'ArrowRight'); expect(xy(cv, 'c2')).toEqual([x + 10, y])
    await press(node('c2'), 'ArrowDown', { shiftKey: true }); expect(xy(cv, 'c2')).toEqual([x + 10, y + 1])
    await press(node('c2'), 'ArrowLeft', { shiftKey: true }); expect(xy(cv, 'c2')).toEqual([x + 9, y + 1])
    expect(xy(cv, 'c1')).toEqual(pos.c1)   // 上面那台没动
    expect($('twin-save-state').dataset.state).toBe('dirty'); expect(said()).toBe(`已移到 X ${x + 9} Y ${y + 1}`)
    await press(null, 'z', { metaKey: true }); expect(xy(cv, 'c2')).toEqual([x, y])   // 一串算一步
    expect($('twin-undo').disabled).toBe(true)
  })
  test('隔了 1 秒以上、或者中间换了一台：各算一步', async () => {
    const { cv } = await open()
    cv.vm.$emit('select', 'c1'); await settle()
    const now = vi.spyOn(Date, 'now'); now.mockReturnValue(1e6)
    await press(node('c1'), 'ArrowRight'); now.mockReturnValue(1e6 + 1500); await press(node('c1'), 'ArrowRight')
    cv.vm.$emit('select', 'c3'); await settle(); await press(node('c3'), 'ArrowUp')
    now.mockRestore()
    await press(null, 'z', { metaKey: true }); expect(xy(cv, 'c3')).toEqual(pos.c3); expect(xy(cv, 'c1')).toEqual([pos.c1[0] + 20, pos.c1[1]])
    await press(null, 'z', { metaKey: true }); expect(xy(cv, 'c1')).toEqual([pos.c1[0] + 10, pos.c1[1]])
  })
  test('↵ 和 F2：打开右栏「选中设备」，光标进名称框；框里打字时方向键不挪设备', async () => {
    const { cv } = await open()
    cv.vm.$emit('select', 'c1'); await settle(); node('c1').focus()
    await press(node('c1'), 'Enter'); expect(document.activeElement).toBe($('twin-name'))
    await press($('twin-name'), 'ArrowRight'); expect(xy(cv, 'c1')).toEqual(pos.c1)
    node('c1').focus(); await press(node('c1'), 'F2'); expect(document.activeElement).toBe($('twin-name'))
  })
})

describe('小浮条、播报、右栏收起', () => {
  test('选中后设备上方出小浮条：改名进名称框、隐藏、回到自动位置；拖动中、预览时不出', async () => {
    const { cv } = await open()
    expect($('twin-mini')).toBeNull()
    cv.vm.$emit('select', 'c1'); await settle(); expect($('twin-mini')).not.toBeNull()
    $('twin-mini-rename').click(); await settle(); expect(document.activeElement).toBe($('twin-name'))
    cv.vm.$emit('move', 'c1', [pos.c1[0] + 40, pos.c1[1]]); await settle()
    $('twin-mini-reset').click(); await settle(); expect(xy(cv, 'c1')).toEqual(pos.c1); expect(said()).toContain('回到了自动位置')
    $('twin-mini-hide').click(); await settle()
    expect(cv.props('layout').devices.some((d) => d.id === 'c1')).toBe(false); expect(said()).toContain('已隐藏'); expect($('twin-mini')).toBeNull()
    cv.vm.$emit('select', 'c3'); await settle(); $('twin-preview-toggle').click(); await settle(); expect($('twin-mini')).toBeNull()
  })
  test('小浮条上的按钮按 ↵ 是点这个按钮，不是改名', async () => {
    const { cv } = await open()
    cv.vm.$emit('select', 'c1'); await settle()
    const e = await press($('twin-mini-hide'), 'Enter'); expect(e.defaultPrevented).toBe(false); expect(document.activeElement).not.toBe($('twin-name'))
  })
  test('读屏：底栏的问题数单独放在 aria-live 里；保存、撤销后都念一句', async () => {
    const { cv } = await open()
    expect($('twin-issue-live').getAttribute('aria-live')).toBe('polite')
    cv.vm.$emit('move', 'c1', [pos.c1[0] + 40, pos.c1[1]]); await settle(); expect(said()).toBe(`已移到 X ${pos.c1[0] + 40} Y ${pos.c1[1]}`)
    $('twin-save').click(); await settle(); expect(said()).toBe('已保存')
    expect($('twin-issue-live').textContent).toBe('0 个错误，1 个提醒')   // 存完换成服务端预览的问题
  })
  test('F6 / ⇧F6：顶栏 → 画布（落到选中的那台）→ 右栏 → 底栏 → 顶栏，⇧F6 往回', async () => {
    const { cv } = await open()
    cv.vm.$emit('select', 'c3'); await settle()
    const zone = () => ['header', '[data-testid=twin-canvas]', '[data-testid=twin-panel]', '[data-testid=twin-issue-bar]'].findIndex((q) => document.querySelector(q)?.contains(document.activeElement))
    const seen = []
    for (let i = 0; i < 5; i++) { await press(document.activeElement, 'F6'); seen.push(zone()) }
    expect(seen).toEqual([0, 1, 2, 3, 0])
    await press(document.activeElement, 'F6', { shiftKey: true }); expect(zone()).toBe(3)
    await press(document.activeElement, 'F6', { shiftKey: true }); await press(document.activeElement, 'F6', { shiftKey: true }); expect(document.activeElement).toBe(node('c3'))
  })
  test('] 收起 / 展开右栏；窗口窄（含放大到 200%）时默认收起，展开是盖在画布上的', async () => {
    let { cv } = await open()
    expect($('twin-panel')).not.toBeNull(); await press(null, ']'); expect($('twin-panel')).toBeNull()
    expect($('twin-panel-toggle').getAttribute('aria-expanded')).toBe('false'); $('twin-panel-toggle').click(); await settle(); expect($('twin-panel')).not.toBeNull()
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    ;({ cv } = await open({ narrow: true }))
    expect($('twin-panel')).toBeNull()
    cv.vm.$emit('select', 'c1'); await settle(); await press(node('c1'), 'F2')
    expect($('twin-panel').className).toContain('absolute'); expect(document.activeElement).toBe($('twin-name'))
  })
})
