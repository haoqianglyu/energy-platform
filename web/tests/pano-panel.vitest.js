// 能源全景：右侧统计面板的开合（Pano.vue）。舞台换成记账的桩。
// ① 把手和快捷键 S 都能开合，并告诉 3D 让出多宽；② 状态记在本机，刷新和全屏演示都照着来；③ 收起后搜索图标能展开并把光标放进搜索框
// ④ 打字、组合键、离开页面后快捷键不管；⑤ 窄版是抽屉：默认收起、不写本机状态，把手也能收；⑥ 自己收起后不会自己弹出来
import { test, expect, vi, beforeEach, afterEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { h, nextTick } from 'vue'
import { mount, flushPromises } from '@vue/test-utils'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'

const S = vi.hoisted(() => ({ inset: [], full: false }))
const mem = new Map(), store = { getItem: (k) => mem.get(k) ?? null, setItem: (k, v) => { if (S.full) throw new Error('QuotaExceeded'); mem.set(k, String(v)) }, removeItem: (k) => mem.delete(k) }
vi.stubGlobal('localStorage', store); Object.defineProperty(window, 'localStorage', { configurable: true, value: store })
vi.mock('../src/pano/stage.js', () => ({ createStage: () => ({ setShot() {}, setInset: (px, o) => S.inset.push([px, !!o?.instant]), resize() {}, onFrame() {}, fly() {}, fps: () => 60, info: () => ({}), dispose() {} }) }))
vi.mock('../src/twin/quality.js', () => ({ qualityOf: () => ({ tier: 'high' }), envNow: () => ({ phone: false }) }))
globalThis.ResizeObserver ||= class { observe() {} disconnect() {} }
const Pano = (await import('../src/views/Pano.vue')).default
const { stations, stationId } = await import('../src/store.js')
const KEY = 'newco.pano.panel', raf = () => new Promise((r) => requestAnimationFrame(() => r()))
let width = 1400, wrap = null
Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => width })

async function open(path = '/pano') {
  stations.value = { stations: [{ id: 291, code: 'st-49ed6416', name: '洋马农机（无锡）' }] }; stationId.value = 291
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/pano', name: 'pano', component: Pano }, { path: '/pano/show', name: 'pano-show', component: Pano }, { path: '/', component: { render: () => null } }] })
  router.push(path); await router.isReady()
  wrap = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })
  for (let i = 0; i < 3; i++) { await flushPromises(); await raf() } await flushPromises(); return wrap
}
const shown = () => wrap.find('.side').exists(), grip = () => wrap.find('[data-testid=pano-grip]')
const key = async (o = {}, el = document.body) => { el.dispatchEvent(new KeyboardEvent('keydown', { code: 'KeyS', key: 's', bubbles: true, cancelable: true, ...o })); await nextTick() }
beforeEach(() => { width = 1400; S.inset.length = 0; localStorage.removeItem(KEY) })
afterEach(() => { wrap?.unmount(); wrap = null; document.body.innerHTML = '' })

test('把手收起、展开：面板跟着、3D 平滑让位、状态记在本机', async () => {
  await open(); expect(shown()).toBe(true); expect(S.inset).toEqual([[380, true]]); expect(grip().attributes('aria-expanded')).toBe('true')
  await grip().trigger('click'); expect(shown()).toBe(false); expect(S.inset.at(-1)).toEqual([0, false]); expect(localStorage.getItem(KEY)).toBe('0'); expect(grip().attributes('aria-label')).toBe('展开统计')
  await grip().trigger('click'); expect(shown()).toBe(true); expect(S.inset.at(-1)).toEqual([380, false]); expect(localStorage.getItem(KEY)).toBe('1')
})

test('刷新、进全屏演示：上次收起的还是收起，3D 一开始就铺满', async () => {
  localStorage.setItem(KEY, '0')
  for (const p of ['/pano', '/pano/show']) { S.inset.length = 0; await open(p); expect(shown(), p).toBe(false); expect(S.inset).toEqual([[0, true]]); wrap.unmount() }
  wrap = null
})

test('本机存不了（隐私模式）：照样能开合', async () => {
  await open(); S.full = true
  try { await grip().trigger('click'); expect(shown()).toBe(false); expect(S.inset.at(-1)).toEqual([0, false]) } finally { S.full = false }
})

test('收起后点搜索图标：展开，光标在搜索框；展开时没有这个图标', async () => {
  await open(); expect(wrap.find('[data-testid=pano-find]').exists()).toBe(false); await grip().trigger('click')
  await wrap.find('[data-testid=pano-find]').trigger('click'); await flushPromises(); expect(shown()).toBe(true); expect(document.activeElement.className).toContain('search')
})

test('快捷键 S：开合；打字、组合键、长按不管；离开页面后不再响应', async () => {
  await open(); await key(); expect(shown()).toBe(false); await key(); expect(shown()).toBe(true)
  for (const o of [{ metaKey: true }, { ctrlKey: true }, { altKey: true }, { shiftKey: true }, { repeat: true }, { code: 'KeyD' }]) { await key(o); expect(shown(), JSON.stringify(o)).toBe(true) }
  const i = document.createElement('input'); document.body.append(i); await key({}, i); expect(shown(), '正在打字').toBe(true)
  wrap.unmount(); wrap = null; await key(); expect(localStorage.getItem(KEY)).toBe('1')
})

test('菜单、弹窗里按 S 不管；输入法组字时不管', async () => {
  await open()
  for (const role of ['dialog', 'alertdialog', 'menu', 'listbox']) { const d = document.createElement('div'); d.setAttribute('role', role); d.innerHTML = '<button></button>'; document.body.append(d); await key({}, d.firstChild); expect(shown(), role).toBe(true) }
  await key({ isComposing: true }); expect(shown(), '组字').toBe(true)
})

test('?hud=0：3D 不让位，按 S 没反应', async () => {
  await open('/pano/show?hud=0'); expect(S.inset).toEqual([[0, true]]); await key(); expect(localStorage.getItem(KEY)).toBe(null)
})

test('系统开了「减少动态效果」：3D 直接到位，样式里滑动时长归零，窄版把手不再延迟淡入', async () => {
  window.matchMedia = (q) => ({ matches: q.includes('reduced-motion: reduce') }); try { await open(); await grip().trigger('click'); expect(S.inset.at(-1)).toEqual([0, true]) } finally { delete window.matchMedia }
  const css = readFileSync('src/views/Pano.vue', 'utf8'); expect(css).toMatch(/@media \(prefers-reduced-motion: reduce\) \{ \.pano \{ --slide: 0s; \} \.compact \.edge \{ animation: none; \} \}\s*<\/style>/)
  for (const sel of ['.side-enter-active, .side-leave-active', '.edge', '.chips', '.bottom']) expect(css, sel).toMatch(new RegExp(`\\n${sel.replace(/[.]/g, '\\.')} \\{[^}]*var\\(--slide\\)`))
})

test('自己收起后：换机位、过几秒、量高度都不会弹出来', async () => {
  await open(); await grip().trigger('click')
  await wrap.findAll('.shots button')[3].trigger('click'); window.dispatchEvent(new Event('resize')); await new Promise((r) => setTimeout(r, 1200)); expect(shown()).toBe(false)
})

test('窄版：抽屉默认收起、没有把手；「统计」拉出后把手能收；不改宽版记住的状态；拉宽回来照旧', async () => {
  width = 800; await open(); expect(shown()).toBe(false); expect(grip().exists()).toBe(false); expect(S.inset).toEqual([[0, true]])
  const btn = wrap.findAll('button').find((b) => b.text() === '统计'); await btn.trigger('click'); expect(shown()).toBe(true); expect(btn.attributes('aria-expanded')).toBe('true'); expect(S.inset.at(-1)[0]).toBe(0)
  await grip().trigger('click'); expect(shown()).toBe(false); expect(document.activeElement, '焦点交给「统计」').toBe(btn.element); await key(); expect(shown()).toBe(true); expect(localStorage.getItem(KEY)).toBe(null)
  width = 1400; window.dispatchEvent(new Event('resize')); await nextTick(); await nextTick(); expect(shown()).toBe(true); expect(S.inset.at(-1)).toEqual([380, true])
  width = 800; window.dispatchEvent(new Event('resize')); await nextTick(); await nextTick(); expect(shown(), '拉窄后抽屉收着').toBe(false)
})

test('车间布局标了「示意布局」：内嵌、全屏演示、窄版都看得到；说明里也写明不是实际布置', async () => {
  for (const [path, w, sel] of [['/pano', 1400, '.pn-brand .sub'], ['/pano/show', 1400, '.lg .sim'], ['/pano', 800, '.cap .sim'], ['/pano/show', 800, '.cap .sim']]) {
    width = w; await open(path); expect(wrap.find(sel).text(), `${path} ${w}`).toBe('模拟数据 · 示意布局'); wrap.unmount()
  }
  width = 1400; await open(); expect(wrap.find('.pn-note').text()).toContain('车间内部是示意布局，不是工厂的实际布置')
})
