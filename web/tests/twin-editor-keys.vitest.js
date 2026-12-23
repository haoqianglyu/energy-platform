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
async function open({ draft = null, narrow = false, issues = [{ level: 'warn', code: 'unbound_point', msg: '必绑测点没有绑', ref: 'f2' }] } = {}) {
  window.matchMedia = (q) => ({ matches: narrow && q.includes('1099.98'), media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  me.value = fixtureMe('platform_admin')
  Object.assign(api, {
    project: async () => P, twin: async () => ({ station_id: 21, source: 'db', published: { id: 7, seq: 7, mode: 'overlay' }, draft_rev: 3, draft: null, can_edit: true, issues: {}, devices: {} }),
    twinLive: async () => ({ devices: {} }), twinExport: async () => ({ schema: OVERLAY_SCHEMA }),
    twinDraft: async () => (draft ? { draft_rev: 5, mode: 'overlay', content: draft } : { draft_rev: 5, mode: null, content: null }),
    twinPreview: vi.fn(async () => ({ layout: mockTwinLayout(), issues })),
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
    expect($('twin-save-state').dataset.state).toBe('dirty'); expect(said()).toBe('')   // 连着按时不念，停下 400 ms 念最后的坐标
    await new Promise((r) => setTimeout(r, 450)); await settle(); expect(said()).toBe(`已移到 X ${x + 9} Y ${y + 1}`)
    await press(null, 'z', { metaKey: true }); expect(xy(cv, 'c2')).toEqual([x, y])   // 一串算一步
    expect($('twin-undo').disabled).toBe(true)
  })
  test('来回挪（→ ← ←）不会撤掉之前无关的一步：先拖 1#、再拖 2#，1 秒内在 1# 上按 → ← ←，2# 还在 125；撤销一次回到拖完 2# 的样子', async () => {
    const { cv } = await open()
    cv.vm.$emit('move', 'c1', [pos.c1[0] + 40, pos.c1[1]]); await settle()
    cv.vm.$emit('move', 'c2', [pos.c2[0] + 30, pos.c2[1]]); await settle()
    expect(xy(cv, 'c2')[0]).toBe(125)
    const undo0 = $('twin-undo').getAttribute('title')
    cv.vm.$emit('select', 'c1'); await settle(); node('c1').focus()
    await press(node('c1'), 'ArrowRight'); await press(node('c1'), 'ArrowLeft')
    expect($('twin-undo').getAttribute('title')).toBe(undo0)   // 挪回原处：撤销栈和这一串之前一样
    await press(node('c1'), 'ArrowLeft')
    expect(xy(cv, 'c2')).toEqual([125, pos.c2[1]]); expect(xy(cv, 'c1')).toEqual([pos.c1[0] + 30, pos.c1[1]])
    await press(null, 'z', { metaKey: true })
    expect(xy(cv, 'c1')).toEqual([pos.c1[0] + 40, pos.c1[1]]); expect(xy(cv, 'c2')).toEqual([125, pos.c2[1]]); expect($('twin-undo').getAttribute('title')).toBe(undo0)
    await press(null, 'z', { metaKey: true }); expect(xy(cv, 'c2')).toEqual(pos.c2)   // 再撤一次才撤掉「移动 2#」
    expect($('twin-redo').disabled).toBe(false)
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
    cv.vm.$emit('select', 'c3'); await settle(); $('twin-mode-2d').click(); await settle(); expect($('twin-mini')).toBeNull()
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
  test('F6 / ⇧F6：顶栏 → 左栏 → 画布（落到选中的那台）→ 右栏 → 底栏 → 顶栏，⇧F6 往回（F1 加了左栏）', async () => {
    const { cv } = await open()
    cv.vm.$emit('select', 'c3'); await settle()
    const zone = () => ['header', '[data-testid=twin-library]', '[data-testid=twin-canvas]', '[data-testid=twin-panel]', '[data-testid=twin-issue-bar]'].findIndex((q) => document.querySelector(q)?.contains(document.activeElement))
    const seen = []
    for (let i = 0; i < 6; i++) { await press(document.activeElement, 'F6'); seen.push(zone()) }
    expect(seen).toEqual([0, 1, 2, 3, 4, 0])
    await press(document.activeElement, 'F6', { shiftKey: true }); expect(zone()).toBe(4)
    await press(document.activeElement, 'F6', { shiftKey: true }); await press(document.activeElement, 'F6', { shiftKey: true }); expect(document.activeElement).toBe(node('c3'))
  })
  test('F6：图没有问题（底栏一个按钮都没有）时也走得过底栏，落到底栏本身，再按回到顶栏', async () => {
    const { cv } = await open({ issues: [], draft: moveNode(emptyOverlay(), 'c4', [pos.c3[0], pos.c3[1] + 300], CTX) })   // 4# 也摆上了：一条问题都没有
    cv.vm.$emit('select', 'c3'); await settle()
    expect($('twin-issue-bar').textContent).toContain('没有问题'); expect($('twin-issue-bar').querySelector('button')).toBeNull()
    $('twin-panel').querySelector('button').focus()
    await press(document.activeElement, 'F6'); expect(document.activeElement).toBe($('twin-issue-bar'))
    expect($('twin-issue-bar').getAttribute('aria-label')).toBe('问题条')
    await press(document.activeElement, 'F6'); expect($('twin-editor').querySelector('header').contains(document.activeElement)).toBe(true)
  })
  test('右栏输入框里 F6 也能跳出去（F6 是跳区键，不算打字）', async () => {
    const { cv } = await open()
    cv.vm.$emit('select', 'c1'); await settle(); $('twin-name').focus()
    await press($('twin-name'), 'F6'); expect($('twin-issue-bar').contains(document.activeElement)).toBe(true)
  })
  test('] 收起 / 展开右栏；窗口窄（含放大到 200%）时默认收起，展开是盖在画布上的', async () => {
    let { cv } = await open()
    expect($('twin-panel')).not.toBeNull(); await press(null, ']'); expect($('twin-panel')).toBeNull()
    expect($('twin-panel-toggle').getAttribute('aria-expanded')).toBe('false'); $('twin-panel-toggle').click(); await settle(); expect($('twin-panel')).not.toBeNull()
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    ;({ cv } = await open({ narrow: true }))
    expect($('twin-panel')).toBeNull()
    cv.vm.$emit('select', 'c1'); await settle(); await press(node('c1'), 'F2')
    expect($('twin-panel').parentElement.className).toContain('absolute'); expect(document.activeElement).toBe($('twin-name'))
  })
})

describe('打字时快捷键不管、弹窗关掉焦点回原处（自审必须修 2、3）', () => {
  const KEYS = [['?'], [']'], ['h'], ['Delete'], ['F2'], ['ArrowRight'], ['ArrowRight', { shiftKey: true }], ['z', { metaKey: true }], ['Enter']]
  for (const field of ['twin-name', 'twin-tag', 'twin-pos-x']) {
    test(`焦点在 ${field}（含输入法组字）：? ] H Del F2 方向键 ⌘Z ↵ 都不触发编辑器的快捷键`, async () => {
      const { cv } = await open()
      cv.vm.$emit('move', 'c1', [pos.c1[0] + 40, pos.c1[1]]); await settle()
      cv.vm.$emit('select', 'c1'); await settle()
      const undo0 = $('twin-undo').getAttribute('title')
      for (const composing of [true, false]) for (const [k, o] of KEYS) {
        if (!composing && k === 'Enter') continue   // 正常回车是确认输入，单独测
        $(field).focus()
        await press($(field), k, { ...o, isComposing: composing })
        expect($('twin-shortcuts')).toBeNull(); expect($('twin-panel')).not.toBeNull()
        expect(cv.props('selected')).toBe('c1'); expect(xy(cv, 'c1')).toEqual([pos.c1[0] + 40, pos.c1[1]])
        expect($('twin-undo').getAttribute('title')).toBe(undo0)
        expect(document.activeElement).toBe($(field))   // 组字时的回车不让输入框失焦
      }
    })
  }
  test('画布里也一样：可编辑区（contenteditable）里按方向键不挪设备', async () => {
    const { cv } = await open()
    cv.vm.$emit('select', 'c1'); await settle()
    const ed = document.createElement('div'); ed.contentEditable = 'true'; Object.defineProperty(ed, 'isContentEditable', { get: () => true }); $('twin-canvas').appendChild(ed); ed.focus()
    await press(ed, 'ArrowRight'); await press(ed, '?')
    expect(xy(cv, 'c1')).toEqual(pos.c1); expect($('twin-shortcuts')).toBeNull()
  })
  test('焦点在 1# 上按 ? → 关掉：焦点回到 1#，接着按方向键挪的是 1#', async () => {
    const { cv } = await open()
    cv.vm.$emit('select', 'c1'); await settle(); node('c1').focus()
    await press(node('c1'), '?'); expect($('twin-shortcuts')).not.toBeNull(); expect($('twin-shortcuts').contains(document.activeElement)).toBe(true)
    $('twin-shortcuts').querySelector('button').click(); await settle()   // 关闭按钮（happy-dom 里 reka 不响应 Esc，Esc 关在端到端里验）
    expect(document.querySelector('[data-testid="twin-shortcuts"][data-state="open"]')).toBeNull(); expect(document.activeElement).toBe(node('c1'))
    await press(document.activeElement, 'ArrowRight'); expect(xy(cv, 'c1')).toEqual([pos.c1[0] + 10, pos.c1[1]])
  })
  test('从顶栏「快捷键」按钮打开 → 关掉：焦点回到按钮', async () => {
    await open()
    $('twin-keys').focus(); $('twin-keys').click(); await settle(); expect($('twin-shortcuts')).not.toBeNull()
    $('twin-shortcuts').querySelector('button').click(); await settle()   // 关闭按钮（happy-dom 里 reka 不响应 Esc，Esc 关在端到端里验）
    expect(document.querySelector('[data-testid="twin-shortcuts"][data-state="open"]')).toBeNull(); expect(document.activeElement).toBe($('twin-keys'))
  })
})

describe('焦点不丢、播报不啰嗦（自审建议 1–4、6）', () => {
  test('按 H 隐藏：焦点落到下一台；最后一台隐藏落到上一台', async () => {
    const { cv } = await open()
    const ids = [...document.querySelectorAll('[data-testid="twin-canvas"] .tw-node')].map((n) => n.dataset.id)
    cv.vm.$emit('select', 'c1'); await settle(); node('c1').focus()
    await press(node('c1'), 'Tab'); const second = cv.props('selected'); await press(node(second), 'Tab', { shiftKey: true })   // 拿到 c1 的下一台
    await press(node('c1'), 'h'); expect(node('c1')).toBeNull(); expect(document.activeElement).toBe(node(second))
    expect(ids.length).toBeGreaterThan(2)
  })
  test('隐藏后焦点落到的那台也选中：接着按方向键挪的就是它', async () => {
    const { cv } = await open()
    cv.vm.$emit('select', 'c1'); await settle(); node('c1').focus()
    await press(node('c1'), 'h'); const id = document.activeElement?.closest?.('.tw-node')?.dataset.id
    expect(id).toBeTruthy(); expect(cv.props('selected')).toBe(id)
    const [x, y] = xy(cv, id); await press(document.activeElement, 'ArrowDown'); expect(xy(cv, id)).toEqual([x, y + 10])
  })
  test('小浮条「隐藏」：焦点也落到下一台，不掉回页面开头', async () => {
    const { cv } = await open()
    cv.vm.$emit('select', 'c1'); await settle(); $('twin-mini-hide').focus(); $('twin-mini-hide').click(); await settle()
    expect(document.activeElement?.closest?.('.tw-node')).toBeTruthy()
  })
  test('右栏点「隐藏」眼睛（焦点在右栏）：焦点留在右栏', async () => {
    await open()
    const b = document.querySelector('[data-testid="twin-dev-list"] [data-id="c1"] button[aria-label^="隐藏"]'); b.focus(); b.click(); await settle()
    expect($('twin-panel').contains(document.activeElement) || document.activeElement === document.body).toBe(true)
    expect(document.activeElement?.closest?.('.tw-node')).toBeFalsy()
  })
  test('名称框里回车 / Esc 后焦点回到图上这台', async () => {
    const { cv } = await open()
    cv.vm.$emit('select', 'c1'); await settle(); node('c1').focus(); await press(node('c1'), 'Enter')
    expect(document.activeElement).toBe($('twin-name'))
    await press($('twin-name'), 'Enter'); expect(document.activeElement).toBe(node('c1'))
    await press(node('c1'), 'F2'); await press($('twin-name'), 'Escape'); expect(document.activeElement).toBe(node('c1'))
  })
  test('焦点在右栏里按 ] 收起：焦点落到顶栏的切换按钮', async () => {
    await open()
    $('twin-panel').querySelector('button').focus(); await press(document.activeElement, ']')
    expect($('twin-panel')).toBeNull(); expect(document.activeElement).toBe($('twin-panel-toggle'))
  })
  test('窄窗口展开的右栏盖在画布上：Esc 关掉，焦点落到切换按钮', async () => {
    await open({ narrow: true })
    $('twin-panel-toggle').click(); await settle(); $('twin-panel').querySelector('button').focus()
    await press(document.activeElement, 'Escape'); expect($('twin-panel')).toBeNull(); expect(document.activeElement).toBe($('twin-panel-toggle'))
  })
  test('右栏点选了一台、焦点停在另一台上：Tab 从焦点那台往下走', async () => {
    const { cv } = await open()
    node('c1').focus(); await press(node('c1'), 'Tab'); const a = cv.props('selected'); await press(node(a), 'Tab'); const b = cv.props('selected')
    cv.vm.$emit('select', b); await settle(); node('c1').focus()   // 选中的是 b，焦点在 c1
    await press(node('c1'), 'Tab'); expect(cv.props('selected')).toBe(a)
  })
  test('连按 10 次方向键只念一次（最后的坐标）；自动保存不念「已保存」，手动保存才念', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const { cv } = await open()
    cv.vm.$emit('select', 'c1'); await settle()
    const writes = []; const ob = new MutationObserver(() => writes.push($('twin-said').textContent)); ob.observe($('twin-said'), { childList: true, characterData: true, subtree: true })
    for (let i = 0; i < 10; i++) { await press(node('c1'), 'ArrowRight'); await vi.advanceTimersByTimeAsync(50) }
    await vi.advanceTimersByTimeAsync(400); await settle(); ob.disconnect()
    expect(writes.filter(Boolean)).toEqual([`已移到 X ${pos.c1[0] + 100} Y ${pos.c1[1]}`])
    await vi.advanceTimersByTimeAsync(30000); await settle()
    expect($('twin-save-state').dataset.state).toBe('saved'); expect(said()).not.toBe('已保存')
    cv.vm.$emit('move', 'c1', pos.c1); await settle(); $('twin-save').click(); await settle(); expect(said()).toBe('已保存')
    vi.useRealTimers()
  })
})

describe('鼠标聚焦不算键盘进来、Esc 后焦点交给画布（第 2 轮评审）', () => {
  const down = (el, button) => el.dispatchEvent(new (globalThis.PointerEvent || MouseEvent)('pointerdown', { button, bubbles: true, cancelable: true }))
  for (const [button, what] of [[2, '右键'], [1, '中键'], [0, '左键（还没松开、没点成）']]) {
    test(`${what}按在没选中的设备上：焦点过去也不选中、视图不动`, async () => {
      const { cv } = await open()
      const vb = () => document.querySelector('[data-testid="twin-canvas"] svg').getAttribute('viewBox')
      for (let i = 0; i < 6; i++) { document.querySelector('[aria-label="放大"]').click(); await settle() }
      const v0 = vb(), n0 = (cv.emitted('select') || []).length
      down(node('cc'), button); node('cc').focus(); await settle()
      expect((cv.emitted('select') || []).length).toBe(n0); expect(cv.props('selected')).toBeFalsy(); expect(vb()).toBe(v0)
      window.dispatchEvent(new PointerEvent('pointerup', { bubbles: true })); await settle()
    })
  }
  test('Esc 取消选中：焦点从设备交给画布本身；之后焦点再进来（blur 再 focus 画布）不会悄悄选回', async () => {
    const { cv } = await open()
    cv.vm.$emit('select', 'c2'); await settle(); node('c2').focus()
    await press(node('c2'), 'Escape')
    expect(cv.props('selected')).toBeFalsy(); expect(document.activeElement).toBe($('twin-canvas'))
    $('twin-canvas').blur(); $('twin-canvas').focus(); await settle(); expect(cv.props('selected')).toBeFalsy()
    await press($('twin-canvas'), 'Tab'); expect(cv.props('selected')).toBeTruthy()   // 从画布本身 Tab 进设备照常
  })
})
