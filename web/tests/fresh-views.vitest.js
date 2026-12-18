// 「多久前更新」接到看板各处：用的是数据时间（不是响应时间）、颜色口径、哪些地方不出。真组件 + 真路由，只 mock 接口
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'

const api = vi.hoisted(() => ({ live: null, layout: null, rt: null, ai: null, history: 0, alarms: null, never: () => new Promise(() => {}) }))
vi.mock('../src/api/client.js', async (orig) => ({
  ...(await orig()),
  getTwinLayout: () => (api.layout ? Promise.resolve(api.layout) : api.never()),
  getTwinLive: () => (api.live ? Promise.resolve(api.live) : Promise.reject(new Error('断'))),
  getAiLatest: () => (api.ai ? Promise.resolve(api.ai) : api.never()), getAiPatrols: api.never, getRuns: api.never, getStations: api.never, getOverview: api.never,
  getRealtime: () => Promise.resolve(api.rt),
  getHistoryPoints: () => Promise.resolve({ groups: [{ device: 'm', name: '表', points: [{ id: 'm:p_total', name: '功率', unit: 'kW' }] }] }),
  getHistory: () => { api.history++; return Promise.resolve({ start_ms: Date.now() - 3600e3, end_ms: Date.now(), bucket_s: 0, series: [] }) },
  getAlarms: () => Promise.resolve(api.alarms),
}))
vi.mock('echarts/core', () => ({ use() {}, init: () => ({ setOption() {}, dispose() {}, resize() {}, on() {}, getZr: () => ({ on() {} }) }) }))
import { stations, stationId, overview } from '../src/store.js'
import { user } from '../src/auth.js'
import { mockOverview } from '../src/api/mock.js'
import { resetServerClock } from '../src/lib/fresh.js'
import Overview from '../src/views/Overview.vue'
import Realtime from '../src/views/Realtime.vue'
import History from '../src/views/History.vue'
import Alarms from '../src/views/Alarms.vue'
import ProcessCard from '../src/components/twin/ProcessCard.vue'

const T = Date.parse('2026-12-18T02:00:00Z'), iso = (ago) => new Date(T - ago * 1000).toISOString()
const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
let app = null, anim
async function at(path, comp) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }, { path: '/display', name: 'display', component: { render: () => null } }] })
  router.push(path); await router.isReady()
  app = mount(comp, { attachTo: document.body, global: { plugins: [router], stubs: { TrendPair: true, SceneTrends: true, TwinProcess2D: true, Twin3D: true, AlarmTable: true, RangePicker: true } } })
  await settle()
}
const badges = (w = app) => w.findAll('[data-testid="fresh"]').map((b) => [b.text(), b.attributes('data-state')])
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] }); vi.setSystemTime(T); resetServerClock()
  vi.stubGlobal('localStorage', { getItem: () => null, setItem() {}, removeItem() {} })
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  Object.assign(api, { live: null, layout: null, rt: null, ai: null, history: 0, alarms: { items: [], counts: { active: 0, unacked: 0, ended_unacked: 0, today: 0 } } })
  user.value = { username: 'u', roles: [], scopes: [] }
  stations.value = { default_station_id: 1, stations: [{ id: 1, code: 'st-a', name: '甲站', path: ['客户', '甲站'], products: ['energy', 'ops'] }] }; stationId.value = 1
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })
})
afterEach(() => { app?.unmount(); app = null; overview.value = null; stations.value = null; stationId.value = null; Element.prototype.animate = anim; vi.useRealTimers(); vi.unstubAllGlobals(); document.body.innerHTML = '' })

const ov = (patch) => { const o = mockOverview(); overview.value = { ...o, ts: iso(0), ...patch, site: { ...o.site, status: 'active' } } }
describe('总览', () => {
  it('网关 20 秒没上报：黄；请求一直不回来、走到 70 秒以上：红，写明没更新', async () => {
    ov({ gateway: { online: true, last_seen: iso(20) }, diag: null })
    await at('/', Overview)
    expect(badges()[0]).toEqual(['20 秒前', 'late'])
    vi.advanceTimersByTime(50e3); await nextTick()
    expect(badges()[0]).toEqual(['1 分钟前 · 没更新', 'dead'])
  })
  it('接口没给时间（1 小时内没有）：红；等待接入的站不出角标', async () => {
    ov({ gateway: { online: false, last_seen: null }, diag: null })
    await at('/', Overview)
    expect(badges()[0]).toEqual(['超过 1 小时没更新', 'dead'])
    overview.value = { ...overview.value, site: { ...overview.value.site, status: 'pending', points: { total: 3, pending: 3 } } }; await nextTick()
    expect(badges()).toEqual([])
  })
  it('AI 巡检：2 小时前的变黄；4 小时一次的站不变', async () => {
    const latest = { id: 1, status: 'ok', created_at: iso(7200), summary: '正常。', findings: [], basis: [] }
    api.ai = { enabled: true, latest, last_ok: latest, schedule: { every_hours: 1 }, today: {} }
    ov({ gateway: { online: true, last_seen: iso(1) }, diag: null })
    await at('/', Overview)
    expect(badges(app.getComponent({ name: 'AiBar' }))[0]).toEqual(['2 小时前', 'late'])
    app.unmount()
    api.ai = { ...api.ai, schedule: { every_hours: 4 } }
    await at('/', Overview)
    expect(badges(app.getComponent({ name: 'AiBar' }))[0]).toEqual(['2 小时前', 'ok'])
  })
  it('诊断 4 分钟没重算：黄', async () => {
    const ss = { machine: 'ac-01', starts: 30, starts_per_h: 30, run_pct: 40, run_s: 1440, avg_fill_s: 20, fills: 5, fad_fill_lpm: 50, peak_kw: 1, base_kw: 0.01, leak: null }
    ov({ gateway: { online: true, last_seen: iso(1) }, diag: { computed_at: iso(240), version: 1, '1h': {}, today: {}, start_stop: ss } })
    await at('/', Overview)
    expect(badges()).toContainEqual(['4 分钟前', 'late'])
  })
})

it('工艺图卡：用网关上报的时间，不用响应时间', async () => {
  api.layout = { station_id: 1, devices: [], pipes: [] }; api.live = { status: 'active', gateway: { online: true, age_s: 18 }, devices: {} }
  await at('/', ProcessCard)
  expect(badges()).toEqual([['18 秒前', 'late']])
})

it('实时监控：页头取最近一次上报；设备卡颜色跟后端判定，只是越限不算迟', async () => {
  const pt = (q, over = null) => ({ key: 'p_total', name: '功率', unit: 'kW', value: 1, time: iso(5), q, over, limit: { high: 1, low: 0 }, primary: true, expected_interval_s: 5 })
  const dev = (code, status, p) => ({ code, name: code, type_name: '电表', status, status_text: status, last_good: iso(5), points: [p] })
  api.rt = { ts: iso(0), station: { status: 'active' }, gateways: [{ id: 'g1', online: true, age_s: 2 }, { id: 'g2', online: false, age_s: 900 }],
    summary: { devices_online: 3, devices: 4, ok: 1, points: 4, pending: 0, stale: 1, offline: 1, over: 1 }, process: { running: 0, machines: 0 },
    devices: [dev('off', 'offline', pt('offline')), dev('stale', 'warn', pt('stale')), dev('over', 'warn', pt('ok', 'high')), dev('ok', 'ok', pt('ok'))] }
  await at('/realtime', Realtime)
  expect(badges()).toEqual([['2 秒前', 'ok'], ['5 秒前', 'late'], ['5 秒前', 'ok'], ['5 秒前', 'ok']])   // 断线的卡有自己的红条，不再加角标
})

it('历史曲线：近 1 h 停 6 分钟变黄，点一下重取；近 7 天不出', async () => {
  await at('/history?range=1h&points=m:p_total', History)
  expect(badges()).toEqual([['0 秒前', 'ok']])
  vi.advanceTimersByTime(360e3); await nextTick()
  expect(badges()).toEqual([['6 分钟前', 'late']])
  const n = api.history
  await app.get('button[data-testid="fresh"]').trigger('click'); await settle()
  expect(api.history).toBe(n + 1)
  expect(badges()).toEqual([['0 秒前', 'ok']])
  app.unmount()
  await at('/history?range=7d&points=m:p_total', History)
  expect(api.history).toBeGreaterThan(n + 1)
  expect(badges()).toEqual([])
})

it('告警页计数：取到之后才出', async () => {
  await at('/alarms', Alarms)
  expect(badges()[0]).toEqual(['0 秒前', 'ok'])
})
