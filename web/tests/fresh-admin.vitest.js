// 管理平台的「多久前」：运营概览按后端生成时间、设备台账 / 网关状态按取回时间（5 分钟后变黄、点一下重取）、账号最后登录按服务器时间算
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'

const T = Date.parse('2026-12-18T02:00:00Z'), iso = (ago) => new Date(T - ago * 1000).toISOString()
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: {
  overview: vi.fn(), systemStatus: vi.fn(async () => ({ state: 'ok', age_s: 60, checks: [{ id: 'disk', level: 'ok', used_pct: 40 }] })), stations: vi.fn(async () => []), projects: vi.fn(async () => ({ items: [], total: 0 })),
  devices: vi.fn(async () => ({ items: [], total: 0, facets: { kind: {}, station_id: {} } })),
  gateways: vi.fn(async () => ({ items: [], total: 0, counts: { online: 1, offline: 0, pending: 0 }, stale_s: 15 })) } }))
vi.mock('echarts/core', () => ({ use() {}, init: () => ({ setOption() {}, dispose() {}, resize() {}, on() {}, getZr: () => ({ on() {} }) }) }))
import { api } from '../src/admin/api.js'
import { noteServerDate, resetServerClock } from '../src/lib/fresh.js'
import { me } from '../src/admin/me.js'
import { fixtureMe } from './admin-me-fixtures.mjs'
import Overview from '../src/admin/views/Overview.vue'
import Devices from '../src/admin/views/Devices.vue'
import Gateways from '../src/admin/views/Gateways.vue'
import UsersTable from '../src/admin/components/UsersTable.vue'

const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
let w = null
async function at(comp, props) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  router.push('/'); await router.isReady()
  w = mount(comp, { attachTo: document.body, props, global: { plugins: [router] } }); await settle()
}
const badge = () => { const b = w.find('[data-testid="fresh"]'); expect(b.text()).toMatch(/^更新于 /); return [b.text().slice(4), b.attributes('data-state')] }
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] }); vi.setSystemTime(T); resetServerClock()
  vi.stubGlobal('localStorage', { getItem: () => null, setItem() {}, removeItem() {} })
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })
})
afterEach(() => { w?.unmount(); w = null; vi.useRealTimers(); vi.unstubAllGlobals(); document.body.innerHTML = '' })

describe('运营概览的系统状态卡', () => {
  const OV = { summary: {}, alarms: { days: [], top: [] }, gateways: { days: [] }, licenses: { soonest: [] }, projects: { by_status: [] } }
  afterEach(() => { me.value = null })
  it('平台管理员看得到，点刷新一起重取；服务商看不到、也不去取', async () => {
    api.overview.mockResolvedValue({ generated_at: iso(1), ...OV }); api.systemStatus.mockClear()
    me.value = fixtureMe('platform_admin'); await at(Overview)
    expect(w.find('[data-testid="ops"]').exists()).toBe(true); expect(api.systemStatus).toHaveBeenCalledTimes(1)
    await w.find('[data-testid="ov-refresh"]').trigger('click'); await settle(); expect(api.systemStatus).toHaveBeenCalledTimes(2)
    w.unmount(); api.systemStatus.mockClear()
    me.value = fixtureMe('agent_admin'); await at(Overview)
    expect(w.find('[data-testid="ov-summary"]').exists()).toBe(true); expect(w.find('[data-testid="ops"]').exists()).toBe(false); expect(api.systemStatus).not.toHaveBeenCalled()
  })
})

describe('管理平台的多久前', () => {
  it('运营概览：按后端生成时间', async () => {
    api.overview.mockResolvedValue({ generated_at: iso(40), summary: {}, alarms: { days: [], top: [] }, gateways: { days: [] }, licenses: { soonest: [] }, projects: { by_status: [] } })
    await at(Overview)
    expect(badge()).toEqual(['40 秒前', 'ok'])
    vi.advanceTimersByTime(300e3); await nextTick()
    expect(badge()).toEqual(['5 分钟前', 'late'])
  })
  it('设备台账：5 分钟后变黄，点一下重取', async () => {
    await at(Devices)
    vi.advanceTimersByTime(301e3); await nextTick()
    expect(badge()).toEqual(['5 分钟前', 'late'])
    const n = api.devices.mock.calls.length
    await w.find('[data-testid="fresh"]').trigger('click'); await settle()
    expect(api.devices.mock.calls.length).toBe(n + 1)
    expect(badge()).toEqual(['0 秒前', 'ok'])
  })
  it('设备台账：先发后回的请求不改「更新于」；不自动刷新的页面悬停不说「卡住了」', async () => {
    await at(Devices)
    let late; api.devices.mockImplementationOnce(() => new Promise((r) => { late = r }))
    const s = w.vm.$.setupState; s.list.reload(); await settle(); s.list.reload(); await settle()
    vi.advanceTimersByTime(120e3); late({ items: [], total: 0, facets: { kind: {}, station_id: {} } }); await settle()
    expect(badge()).toEqual(['2 分钟前', 'ok'])
    w.unmount(); await at(Gateways); vi.advanceTimersByTime(301e3); await nextTick()
    expect(w.find('[data-testid="fresh"]').attributes('title')).toMatch(/不自动刷新$/)
  })
  it('网关状态：本机时钟慢 5 分钟，刚取回的仍是 0 秒前', async () => {
    noteServerDate(new Headers({ date: new Date(T + 300e3).toUTCString() }), T, T)
    await at(Gateways)
    expect(badge()).toEqual(['0 秒前', 'ok'])
  })
  it('账号最后登录：按服务器时间；没登录过、超过 30 天各有说法', async () => {
    noteServerDate(new Headers({ date: new Date(T + 600e3).toUTCString() }), T, T)
    const u = (id, t) => ({ id, username: `u${id}`, display_name: `甲${id}`, grants: [], active: true, last_login_at: t })
    await at(UsersTable, { users: [u(1, iso(0)), u(2, null), u(3, iso(40 * 86400))], stations: [], actions: false })
    expect(w.text()).toContain('10 分钟前'); expect(w.text()).toContain('从未登录'); expect(w.text()).toContain('11-08')
  })
})
