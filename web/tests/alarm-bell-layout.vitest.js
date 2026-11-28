// 顶栏未处理数的真实接线（PR #61 第 1 轮 Codex 必须修 1 / Opus 建议 1）：挂真实 AdminLayout（含侧栏），只 mock 接口。
// 钉住：AdminLayout 用 usePolling 每 60 秒取 alarm-counts；页面隐藏时停、回前台立即取；失败时没有角标、不弹提示、不打警告。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({ alarmCounts: null }))
const toasts = vi.hoisted(() => [])
vi.mock('vue-sonner', async (orig) => {
  const m = await orig()
  const spy = (kind) => (...a) => { toasts.push([kind, ...a]); return m.toast[kind]?.(...a) }
  const toast = Object.assign((...a) => { toasts.push(['toast', ...a]); return m.toast(...a) }, Object.fromEntries(['error', 'success', 'warning', 'info', 'message', 'promise'].map((k) => [k, spy(k)])))
  return { ...m, toast }
})
// 主区淡入动画（motion-v）在 happy-dom 里会抛 AbortError，换成原样渲染的标签
vi.mock('motion-v', () => ({ motion: new Proxy({}, { get: (_, tag) => ({ inheritAttrs: true, setup: (_p, { slots }) => () => h(String(tag), slots.default?.()) }) }) }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const empty = async () => ({ items: [], total: 0, page: 1, page_size: 1, counts: { online: 0, offline: 0, pending: 0 } })
  return { ...m, api: { ...m.api, alarmCounts: (...a) => api.alarmCounts(...a), gateways: empty, licenses: empty, applications: empty, stations: async () => [] } }
})
import { me } from '../src/admin/me.js'
import { counts } from '../src/admin/alarmCounts.js'
import AdminLayout from '../src/admin/layouts/AdminLayout.vue'

let hidden = false
const setHidden = (v) => { hidden = v; document.dispatchEvent(new Event('visibilitychange')) }
const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const mounted = []
async function setup() {
  me.value = { ...fixtureMe('platform_admin'), username: 'admin' }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: AdminLayout, children: [{ path: ':p(.*)*', component: { render: () => h('div', 'page') } }] }] })
  router.push('/x'); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router], stubs: { AdminSidebar: true } }, attachTo: document.body })   // 侧栏不在本测试范围
  mounted.push(w); await settle()
  return w
}
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  hidden = false
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden })
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  toasts.length = 0
  counts.value = null
})
afterEach(() => { while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = ''; vi.useRealTimers(); counts.value = null })

describe('AdminLayout 顶栏未处理数', () => {
  test('挂载立即取一次，之后每 60 秒一次；顶栏里有角标', async () => {
    api.alarmCounts = vi.fn(async () => ({ open: 7, active: 1, unacked: 1, critical: 1, mine: 0 }))
    const w = await setup()
    expect(api.alarmCounts).toHaveBeenCalledTimes(1)
    expect(w.get('header [data-testid="alarm-bell-badge"]').text()).toBe('7')
    await vi.advanceTimersByTimeAsync(59000); await settle()
    expect(api.alarmCounts).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1000); await settle()
    expect(api.alarmCounts).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(60000); await settle()
    expect(api.alarmCounts).toHaveBeenCalledTimes(3)
  })

  test('页面隐藏时不再请求；回到前台立即请求一次，再按 60 秒继续', async () => {
    api.alarmCounts = vi.fn(async () => ({ open: 3, active: 0, unacked: 0, critical: 0, mine: 0 }))
    await setup()
    expect(api.alarmCounts).toHaveBeenCalledTimes(1)
    setHidden(true)
    await vi.advanceTimersByTimeAsync(5 * 60000); await settle()
    expect(api.alarmCounts).toHaveBeenCalledTimes(1)
    setHidden(false); await settle()
    expect(api.alarmCounts).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(60000); await settle()
    expect(api.alarmCounts).toHaveBeenCalledTimes(3)
  })

  test('计数接口失败：没有角标、没有提示（toast）、不打警告；铃铛还在', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    api.alarmCounts = vi.fn(async () => { throw new Error('HTTP 500') })
    const w = await setup()
    await vi.advanceTimersByTimeAsync(3 * 60000); await settle()
    expect(api.alarmCounts.mock.calls.length).toBeGreaterThanOrEqual(2)   // 失败后仍在轮询（退避不短于 60 秒）
    expect(w.find('header [data-testid="alarm-bell"]').exists()).toBe(true)
    expect(w.find('[data-testid="alarm-bell-badge"]').exists()).toBe(false)
    expect(toasts).toEqual([])
    expect(document.querySelector('[data-sonner-toast]')).toBe(null)
    expect(warn.mock.calls.filter((c) => String(c[0]).startsWith('[poll]'))).toEqual([])   // usePolling 默认 onError 会 console.warn('[poll]')
    expect(error).not.toHaveBeenCalled()
    warn.mockRestore(); error.mockRestore()
  })
})
