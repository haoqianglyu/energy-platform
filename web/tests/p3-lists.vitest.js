// P3 流水类列表（列表分页规范 §8 P3）：操作日志四处嵌入、设备履历、日报目录。真 vue-router（内存历史）+ 真 useServerList / ListPager，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick, ref } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({ audit: null, assetEvents: null, asset: null, reports: null }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: { ...m.api, audit: (...a) => api.audit(...a), assetEvents: (...a) => api.assetEvents(...a), asset: (...a) => api.asset(...a), stations: async () => [], agents: async () => [] } }
})
vi.mock('../src/api/client.js', async (orig) => {
  const m = await orig()
  return { ...m, getAiLatest: async () => ({ enabled: true }), getAiDaily: async () => ({ date: '2026-11-15', report: null, index: [] }), getAiReports: (...a) => api.reports(...a),
    getHistory: async () => ({}), getRuns: async () => ({}), getStations: async () => ({ stations: [{ id: 7, name: '一号站' }], default_station_id: 7 }) }
})
import { me } from '../src/admin/me.js'
import { stationId, stations } from '../src/store.js'
import { mockAdmin } from '../src/api/mock.js'
import AuditTable from '../src/admin/components/AuditTable.vue'
import AssetDetail from '../src/admin/views/AssetDetail.vue'
import Report from '../src/views/Report.vue'

// 游标假接口：cursor 就是偏移量
const fake = (rows) => vi.fn(async (...a) => {
  const p = a.at(-1), size = Number(p.page_size || 20), from = p.cursor ? Number(p.cursor) : 0
  return { items: rows.slice(from, from + size), page_size: size, next_cursor: from + size < rows.length ? String(from + size) : null, ...(p.with_total ? { total: rows.length } : {}) }
})
const AUD = Array.from({ length: 45 }, (_, i) => ({ id: 100 - i, at: new Date(Date.UTC(2026, 10, 15, 12) - i * 5 * 3600e3).toISOString(), actor_login: 'admin', actor_role: 'platform_admin', action: 'auth.login', action_name: `登录 ${i + 1}`, result: 'ok', detail: {} }))
const EVS = Array.from({ length: 33 }, (_, i) => ({ id: 500 - i, at: new Date(Date.UTC(2026, 10, 15) - i * 86400e3).toISOString(), actor: '平台管理员', action: 'repair', from_status: 'in_stock', to_status: 'repair', detail: { note: `第 ${i + 1} 条` } }))
const REPS = Array.from({ length: 40 }, (_, i) => ({ date: new Date(Date.UTC(2026, 10, 15) - i * 86400e3).toISOString().slice(0, 10), status: 'ok', findings: 0, attention: 0 }))

const mounted = []
async function setup(path, routes) {
  const router = createRouter({ history: createMemoryHistory(), routes })
  router.push(path); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })
  mounted.push(w)
  await settle()
  return { w, router, q: () => router.currentRoute.value.query }
}
const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const last = (fn) => fn.mock.calls.at(-1).at(-1)

beforeEach(() => {
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  api.audit = fake(AUD); api.assetEvents = fake(EVS); api.reports = fake(REPS)
  me.value = { ...fixtureMe('platform_admin'), username: 'admin' }
  api.asset = async (id) => mockAdmin('GET', `/admin/assets/${id}`, undefined, me.value).json
})
afterEach(() => { while (mounted.length) { try { mounted.pop().unmount() } catch { /* 已卸载 */ } } document.body.innerHTML = '' })

describe('操作日志（顶层，写地址栏）', () => {
  const params = ref({ category: null })
  const Page = { render: () => h(AuditTable, { full: true, url: true, pageSize: 20, params: params.value }) }
  const routes = [{ path: '/logs', component: Page }]

  test('下一页带 cursor、上一页回到上一页的 cursor；首屏带 with_total，没有「第 x / y 页」', async () => {
    params.value = { category: null }
    const { w } = await setup('/logs', routes)
    expect(last(api.audit)).toMatchObject({ sort: '-at', page_size: 20, with_total: 1 })
    expect(last(api.audit).cursor).toBeUndefined()
    expect(w.text()).toContain('共 45 条')
    expect(w.text()).not.toMatch(/第 \d+ \/ \d+ 页/)
    await w.get('[data-testid="pager-next"]').trigger('click'); await settle()
    expect(last(api.audit).cursor).toBe('20')
    expect(w.text()).toContain('登录 21')
    await w.get('[data-testid="pager-next"]').trigger('click'); await settle()
    expect(last(api.audit).cursor).toBe('40')
    await w.get('[data-testid="pager-prev"]').trigger('click'); await settle()
    expect(last(api.audit).cursor).toBe('20')
  })

  test('跳到日期：请求带 anchor + 时间正序，地址栏写 anchor / sort；正序插日期分隔行', async () => {
    params.value = { category: null }
    const { w, q } = await setup('/logs?category=user', routes)
    const el = w.get('[data-testid="pager-date"]')
    el.element.value = '2026-11-10'; await el.trigger('change'); await settle()
    expect(last(api.audit)).toMatchObject({ anchor: '2026-11-10', sort: 'at' })
    expect(q()).toMatchObject({ anchor: '2026-11-10', sort: 'at', category: 'user' })   // 页面自己的筛选参数保留
    expect(w.findAll('[data-testid="audit-day"]').length).toBeGreaterThan(0)
    expect(w.text()).toContain('从 11-10 起 · 最早在前')
  })

  test('改筛选（params）回到第一页：丢游标、筛选进请求', async () => {
    params.value = { category: null }
    const { w } = await setup('/logs', routes)
    await w.get('[data-testid="pager-next"]').trigger('click'); await settle()
    expect(last(api.audit).cursor).toBe('20')
    params.value = { category: 'user', result: 'fail' }
    w.vm.$forceUpdate(); await settle()
    expect(last(api.audit)).toMatchObject({ category: 'user', result: 'fail', with_total: 1 })
    expect(last(api.audit).cursor).toBeUndefined()
  })
})

describe('嵌入表（详情页 / 我的账号）', () => {
  test('compact：每页 10，翻页不写地址栏，不显示每页条数', async () => {
    const Page = { render: () => h(AuditTable, { params: { mine: 1 }, hideActor: true }) }
    const { w, q } = await setup('/account?x=1', [{ path: '/account', component: Page }])
    expect(last(api.audit)).toMatchObject({ mine: 1, page_size: 10 })
    expect(w.find('[data-testid="pager-size"]').exists()).toBe(false)
    await w.get('[data-testid="pager-next"]').trigger('click'); await settle()
    expect(last(api.audit).cursor).toBe('10')
    expect(q()).toEqual({ x: '1' })
  })
})

describe('设备履历（AssetDetail）', () => {
  test('超过 20 条能翻到最早一条', async () => {
    const a0 = mockAdmin('GET', '/admin/assets?limit=1', undefined, me.value).json.assets[0]
    const { w } = await setup(`/assets/${a0.id}`, [{ path: '/assets/:id', name: 'asset', component: AssetDetail }])
    expect(last(api.assetEvents)).toMatchObject({ sort: '-at', page_size: 20 })
    expect(api.assetEvents.mock.calls.at(-1)[0]).toBe(String(a0.id))
    expect(w.text()).toContain('第 1 条')
    await w.get('[data-testid="pager-next"]').trigger('click'); await settle()
    expect(last(api.assetEvents).cursor).toBe('20')
    expect(w.text()).toContain('第 33 条')
    expect(w.get('[data-testid="pager-next"]').attributes('disabled')).toBeDefined()
  })
})

describe('日报目录（Report）', () => {
  test('能翻到 30 份以前', async () => {
    stations.value = { stations: [{ id: 7, name: '一号站' }], default_station_id: 7 }
    stationId.value = 7
    const { w } = await setup('/report', [{ path: '/report', component: Report }])
    expect(api.reports.mock.calls.at(-1)[0]).toBe(7)
    expect(last(api.reports)).toMatchObject({ sort: '-date', page_size: 30 })
    expect(w.text()).not.toContain(REPS[30].date.slice(5))
    await w.get('[data-testid="pager-next"]').trigger('click'); await settle()
    expect(last(api.reports).cursor).toBe('30')
    expect(w.text()).toContain(REPS[35].date.slice(5))
  })
})
