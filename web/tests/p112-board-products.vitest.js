// P1-12 看板按产品模块：菜单分组 / 显隐、切项目跟着变、空组不出、手机底栏、总览卡片（AI 巡检条、工艺图）不渲染且不发请求、
// 展示模式不调孪生、直接打开没开通的页面（开关开）给说明、client.js 单独认 403 product_not_enabled。真组件 + 真路由，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'

const calls = vi.hoisted(() => ({ twin: 0, live: 0, ai: 0 }))
vi.mock('../src/api/client.js', async (orig) => ({
  ...(await orig()),
  getTwinLayout: () => { calls.twin++; return new Promise(() => {}) },
  getTwinLive: () => { calls.live++; return new Promise(() => {}) },
  getAiLatest: () => { calls.ai++; return new Promise(() => {}) },
  getAiPatrols: () => new Promise(() => {}),
  getRuns: () => new Promise(() => {}),
  getStations: () => new Promise(() => {}),
  getOverview: () => new Promise(() => {}),
}))
import { stations, stationId } from '../src/store.js'
import { user } from '../src/auth.js'
import { NAV, navGroups, navFor, tabsFor, groupOf } from '../src/nav.js'
import { PRODUCT_PAGES, stationProducts } from '../src/products.js'
import { mockStations } from '../src/api/mock.js'
import AppHeader from '../src/components/AppHeader.vue'
import MobileTabbar from '../src/components/MobileTabbar.vue'
import ProductGate from '../src/components/ProductGate.vue'
import Overview from '../src/views/Overview.vue'
import Display from '../src/views/Display.vue'

const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const BOTH = ['energy', 'ops']
const ST = (products, enforced = false) => ({ default_station_id: 1, product_enforced: enforced, product_pages: { ...PRODUCT_PAGES },
  stations: [{ id: 1, code: 'st-a', name: '甲站', path: ['客户', '甲站'], products: BOTH }, { id: 2, code: 'st-b', name: '乙站', path: ['客户', '乙站'], products }] })
const titles = (groups) => groups.map((g) => [g.title, g.items.map((n) => n.name)])
const mounted = []
async function mountAt(path, comp, opts = {}) {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    ...NAV.map((n) => ({ path: n.path, name: n.name, component: { render: () => h('main', n.title) }, meta: { title: n.title, nav: n } })),
    { path: '/display', name: 'display', component: { render: () => null } }] })
  router.push(path); await router.isReady()
  const w = mount(comp, { attachTo: document.body, global: { plugins: [router], stubs: { SiteSwitcher: true, MobileMenu: true, ThemeMenu: true, ChangePassword: true, StationAccess: true, TrendPair: true, SceneTrends: true, TwinProcess2D: true, Twin3D: true, ...opts.stubs } }, slots: opts.slots })
  mounted.push(w); await settle(); return w
}
beforeEach(() => {
  calls.twin = calls.live = calls.ai = 0
  user.value = { username: 'u', roles: [], scopes: [] }
  stations.value = ST(['energy']); stationId.value = 1
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })
})
afterEach(() => { while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = ''; stations.value = null; stationId.value = null })

describe('菜单分组（nav.js）', () => {
  test('两个都开：公共在前不带标题，设备运维一组；能源管理没有页面 = 不出空组', () => {
    expect(titles(navGroups(user.value, BOTH))).toEqual([[null, ['overview', 'history', 'alarms', 'savings']], ['设备运维', ['realtime', 'report']]])
  })
  test('只开能源管理：设备运维组整组不出，实时监控 / 诊断报告不在菜单里；只开设备运维：同两个都开', () => {
    expect(titles(navGroups(user.value, ['energy']))).toEqual([[null, ['overview', 'history', 'alarms', 'savings']]])
    expect(navFor(user.value, ['ops']).map((n) => n.name)).toEqual(navFor(user.value, BOTH).map((n) => n.name))
  })
  test('归属以 product_pages 为准：后端把历史曲线划给能源管理、加了用能分析，菜单跟着变；平台工具排最后不带标题', () => {
    const pages = { ...PRODUCT_PAGES, history: 'energy' }
    expect(titles(navGroups({ roles: ['platform_admin'] }, BOTH, pages)).map(([t]) => t)).toEqual([null, '能源管理', '设备运维', null])
    expect(navFor(user.value, ['ops'], pages).map((n) => n.name)).not.toContain('history')
    expect(groupOf(NAV.find((n) => n.name === 'library'))).toBe('tools')
  })
  test('缺省归属表与 mock /api/stations 的 product_pages 一致（后端那份由 tests/test_products.py 核对）', () => {
    expect(mockStations().product_pages).toEqual(PRODUCT_PAGES)
    expect(stationProducts({ stations: [{ id: 1 }] }, 1)).toEqual(BOTH)   // 没给 = 两个都开（同后端 effective）
  })
})

describe('页头菜单', () => {
  test('切项目菜单跟着变：甲站（两个都开）有设备运维组，切到乙站（只开能源）组标题和两项都没了', async () => {
    const w = await mountAt('/', AppHeader)
    const items = () => w.findAll('[data-nav]').map((a) => a.attributes('data-nav'))
    expect(items()).toEqual(['overview', 'history', 'alarms', 'savings', 'realtime', 'report'])
    expect(w.find('[data-testid=nav-group-ops]').text()).toBe('设备运维')
    stationId.value = 2; await settle()
    expect(items()).toEqual(['overview', 'history', 'alarms', 'savings'])
    expect(w.find('[data-testid=nav-group-ops]').exists()).toBe(false)
    expect(w.find('[data-testid=nav-group-energy]').exists()).toBe(false)   // 能源管理组没有页面：不出空组标题
  })
})

describe('手机底栏', () => {
  test('两个都开 = 总览 / 监控 / 历史 / 告警 + 更多（诊断报告、节能对比（规划））', async () => {
    const w = await mountAt('/', MobileTabbar)
    expect(w.findAll('.tabbar > a').map((a) => a.text())).toEqual(['总览', '监控', '历史', '告警', '更多'])
    await w.find('[data-testid=tab-more]').trigger('click')
    expect(w.findAll('.tabbar div a').map((a) => a.text())).toEqual(['诊断报告', '节能对比（规划）'])
  })
  test('没开设备运维：没有监控，更多里没有诊断报告；切回两个都开的站又出来', async () => {
    stationId.value = 2
    const w = await mountAt('/', MobileTabbar)
    expect(w.findAll('.tabbar > a').map((a) => a.text())).toEqual(['总览', '历史', '告警', '更多'])
    await w.find('[data-testid=tab-more]').trigger('click')
    expect(w.findAll('.tabbar div a').map((a) => a.text())).toEqual(['节能对比（规划）'])
    stationId.value = 1; await settle()
    expect(w.findAll('.tabbar > a').map((a) => a.text())).toContain('监控')
  })
  test('tabsFor：底栏最多 4 个主项，平台工具不进底栏', () => {
    const t = tabsFor({ roles: ['platform_admin'] }, BOTH)
    expect(t.main).toHaveLength(4); expect([...t.main, ...t.more].map((n) => n.name)).not.toContain('library')
  })
})

describe('总览卡片跟着模块显示', () => {
  test('没开设备运维：不渲染工艺图卡片、AI 巡检条，也不发 /twin/*、/ai/latest', async () => {
    stationId.value = 2
    const w = await mountAt('/', Overview)
    expect(calls).toMatchObject({ twin: 0, ai: 0 })
    expect(w.text()).not.toContain('工艺流程')
  })
  test('开了设备运维：照常拉孪生和 AI 巡检（对照）', async () => {
    await mountAt('/', Overview)
    expect(calls.twin).toBeGreaterThan(0); expect(calls.ai).toBeGreaterThan(0)
  })
  test('总览开着时切到没开设备运维的站：不再拉 AI 巡检', async () => {
    await mountAt('/', Overview)
    const n = calls.ai
    stationId.value = 2; await settle()
    expect(calls.ai).toBe(n)
  })
})

describe('展示模式', () => {
  test('没开设备运维：不调孪生，舞台上给一句说明', async () => {
    stationId.value = 2
    const w = await mountAt('/display?station=2', Display)
    expect(calls.twin).toBe(0)
    expect(w.find('[data-testid=display-no-ops]').text()).toContain('未开通设备运维模块')
  })
  test('开了设备运维：照常拉孪生', async () => {
    const w = await mountAt('/display?station=1', Display)
    expect(calls.twin).toBeGreaterThan(0); expect(w.find('[data-testid=display-no-ops]').exists()).toBe(false)
  })
})

describe('直接打开没开通模块的页面', () => {
  const gate = (path) => mountAt(path, ProductGate, { slots: { default: () => h(RouterView) } })
  test('开关开：实时监控换成「该项目未开通设备运维模块」，不渲染页面本身', async () => {
    stations.value = ST(['energy'], true); stationId.value = 2
    const w = await gate('/realtime')
    expect(w.find('[data-testid=product-gate]').text()).toContain('该项目未开通设备运维模块')
    expect(w.findAll('main')).toHaveLength(1)   // 页面本身（路由里那个 <main>）没渲染
  })
  test('开关关：照常打开（同后端）；公共页任何时候都照常', async () => {
    stations.value = ST(['energy'], false); stationId.value = 2
    expect((await gate('/realtime')).find('[data-testid=product-gate]').exists()).toBe(false)
    stations.value = ST(['energy'], true)
    expect((await gate('/history')).find('[data-testid=product-gate]').exists()).toBe(false)
  })
})

describe('client.js 认 403 product_not_enabled', () => {
  afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); vi.resetModules() })
  const load = async (status, body) => {
    vi.stubEnv('DEV', false); vi.resetModules()
    vi.stubGlobal('fetch', async () => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } }))
    return await vi.importActual('../src/api/client.js')
  }
  test('线上：403 product_not_enabled 原话抛给页面，全局数据源不置成 error；对照：500 照旧置 error', async () => {
    const c = await load(403, { detail: '该项目未开通设备运维模块', code: 'product_not_enabled' })
    await expect(c.getTwinLayout(2)).rejects.toMatchObject({ status: 403, code: 'product_not_enabled', message: '该项目未开通设备运维模块' })
    expect(c.dataSource.value).toBe('probing')
    await expect(c.getAiLatest('2')).rejects.toMatchObject({ code: 'product_not_enabled' })
    const c2 = await load(500, { detail: 'boom' })
    await expect(c2.getTwinLayout(2)).rejects.toThrow()
    expect(c2.dataSource.value).toBe('error')
  })
  test('开发模式：403 product_not_enabled 也不回退模拟数据', async () => {
    const c = await load(403, { detail: '该项目未开通设备运维模块', code: 'product_not_enabled' })
    vi.stubEnv('DEV', true); vi.resetModules()
    const d = await vi.importActual('../src/api/client.js')
    await expect(d.getTwinLive(2)).rejects.toMatchObject({ code: 'product_not_enabled' })
    expect(d.dataSource.value).not.toBe('mock')
    expect(c).toBeTruthy()
  })
})
