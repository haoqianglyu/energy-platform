// P1-12 看板按产品模块：菜单分组 / 显隐、切项目跟着变、空组不出、手机底栏、总览卡片（AI 巡检条、工艺图）不渲染且不发请求、
// 展示模式不调孪生、直接打开没开通的页面（开关开）给说明、client.js 单独认 403 product_not_enabled。真组件 + 真路由，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'

const calls = vi.hoisted(() => ({ twin: 0, live: 0, ai: 0, rt: 0, layout: null, aiErr: null, rtErr: null, aiData: null }))
const never = () => new Promise(() => {})
vi.mock('../src/api/client.js', async (orig) => ({
  ...(await orig()),
  getTwinLayout: () => { calls.twin++; return calls.layout ? Promise.resolve(calls.layout) : never() },
  getTwinLive: () => { calls.live++; return calls.layout ? Promise.resolve(calls.live2 || { devices: {} }) : never() },
  getAiLatest: () => { calls.ai++; return calls.aiErr ? Promise.reject(calls.aiErr) : calls.aiData ? Promise.resolve(calls.aiData) : never() },
  getRealtime: () => { calls.rt++; return calls.rtErr ? Promise.reject(calls.rtErr) : Promise.resolve({ ts: Date.now(), summary: { devices_online: 0, devices: 0, ok: 0, points: 0, pending: 0, stale: 0, offline: 0, over: 0 }, devices: [] }) },
  getAiPatrols: () => new Promise(() => {}),
  getRuns: () => new Promise(() => {}),
  getStations: () => new Promise(() => {}),
  getOverview: () => new Promise(() => {}),
}))
import { stations, stationId, overview, pageOk } from '../src/store.js'
import { SUSPENDED_TEXT } from '../src/license.js'
import { user } from '../src/auth.js'
import { NAV, navGroups, navFor, tabsFor, groupOf } from '../src/nav.js'
import { PRODUCT_PAGES, stationProducts } from '../src/products.js'
import { mockStations } from '../src/api/mock.js'
import AppHeader from '../src/components/AppHeader.vue'
import MobileTabbar from '../src/components/MobileTabbar.vue'
import ProductGate from '../src/components/ProductGate.vue'
import Overview from '../src/views/Overview.vue'
import Display from '../src/views/Display.vue'
import Planned from '../src/views/Planned.vue'
import Realtime from '../src/views/Realtime.vue'
import Report from '../src/views/Report.vue'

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
let anim
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined   // happy-dom 的动画卸载时抛 AbortError（同 p108）
  Object.assign(calls, { twin: 0, live: 0, ai: 0, rt: 0, layout: null, aiErr: null, rtErr: null, aiData: null, live2: null })
  user.value = { username: 'u', roles: [], scopes: [] }
  stations.value = ST(['energy']); stationId.value = 1
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })
})
afterEach(() => { while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = ''; Element.prototype.animate = anim; stations.value = null; stationId.value = null; overview.value = null })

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
    expect(w.find('[data-testid=nav-group-ops]').exists()).toBe(true)
    expect(w.find('[data-testid=nav-group-ops]').text()).toBe('')   // 只有竖线，不写组名（12-11）
    expect(w.find('[data-testid=nav-group-ops]').attributes('aria-hidden')).toBe('true')   // 竖线是装饰，读屏跳过
    expect(w.find('nav[aria-label=主导航]').text()).not.toMatch(/设备运维|能源管理/)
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
  // AI 巡检返回「已启用」时：页头「导出日报 / 诊断报告」和巡检条都出（对照）；没开设备运维的站上这些都不出，切站时也跟着收起
  const AI_ON = { enabled: true, latest: null, last_ok: null, next_patrol_at: null }
  const aiBits = (w) => ({ export: w.text().includes('导出日报'), report: w.findAll('button').some((b) => b.text().includes('诊断报告')), bar: w.findComponent({ name: 'AiBar' }).exists() })
  test('AI 巡检已启用：开了设备运维时出巡检条和报告入口，切到没开的站全部收起', async () => {
    calls.aiData = AI_ON
    const w = await mountAt('/', Overview)
    expect(aiBits(w)).toEqual({ export: true, report: true, bar: true })
    stationId.value = 2; await settle()
    expect(aiBits(w)).toEqual({ export: false, report: false, bar: false })
  })
  test('AI 巡检已启用：直接打开没开设备运维的站，巡检条和报告入口都不出', async () => {
    calls.aiData = AI_ON; stationId.value = 2
    const w = await mountAt('/', Overview)
    expect(aiBits(w)).toEqual({ export: false, report: false, bar: false })
    expect(calls.ai).toBe(0)
  })
  // 「每年浪费估算」卡片里的「诊断报告」链接（Codex 第 2 轮）：用「未接入」站的总览数据让卡片出来
  const cardLink = (w) => { const c = w.findAll('section').find((x) => x.text().includes('每年浪费估算')); return { card: !!c, link: !!c?.find('a[href="/report"]').exists(), planned: !!c?.text().includes('报告（规划中）') } }
  test('每年浪费估算卡片：开了设备运维时有「诊断报告」链接，切到没开的站链接和「规划中」都不出；直接打开没开的站也不出', async () => {
    calls.aiData = AI_ON; overview.value = { site: { status: 'pending' } }
    const w = await mountAt('/', Overview)
    expect(cardLink(w)).toEqual({ card: true, link: true, planned: false })
    stationId.value = 2; await settle()
    expect(cardLink(w)).toEqual({ card: true, link: false, planned: false })
    w.unmount(); mounted.pop()
    const w2 = await mountAt('/', Overview)
    expect(cardLink(w2)).toEqual({ card: true, link: false, planned: false })
  })
  test('总览开着时切到没开设备运维的站：不再拉 AI 巡检', async () => {
    await mountAt('/', Overview)
    const n = calls.ai
    stationId.value = 2; await settle()
    expect(calls.ai).toBe(n)
  })
})

describe('指向实时监控 / 诊断报告的入口跟着模块（建议 1、2）', () => {
  test('pageOk：公共页总是能去；没开设备运维时实时监控 / 诊断报告不能', () => {
    stationId.value = 2
    expect([pageOk('history'), pageOk('realtime'), pageOk('report'), pageOk('nope')]).toEqual([true, false, false, true])
    stationId.value = 1
    expect(pageOk('realtime')).toBe(true)
  })
  test('总览：没开设备运维不出「报告（规划中）」和接入清单的「实时监控」；开了照常', async () => {
    overview.value = { site: { name: '乙站', status: 'pending', points: { pending: 3, total: 3 } }, devices: [], machines: [], kpis: {} }
    stationId.value = 2
    const w = await mountAt('/', Overview)
    expect(w.text()).not.toContain('报告（规划中）'); expect(w.find('[data-testid=ov-to-realtime]').exists()).toBe(false)
    stationId.value = 1; overview.value = { ...overview.value }; await settle()
    expect(w.text()).toContain('报告（规划中）'); expect(w.find('[data-testid=ov-to-realtime]').exists()).toBe(true)
  })
  test('节能对比（规划页）：没开设备运维不出「实时监控」按钮', async () => {
    stationId.value = 2
    const w = await mountAt('/savings', Planned)
    expect(w.find('[data-testid=planned-to-realtime]').exists()).toBe(false)
    stationId.value = 1; await settle()
    expect(w.find('[data-testid=planned-to-realtime]').exists()).toBe(true)
  })
})

describe('页面拿到 403 product_not_enabled（建议 5）', () => {
  const E = () => Object.assign(new Error('该项目未开通设备运维模块'), { status: 403, code: 'product_not_enabled' })
  test('实时监控：显示原话、不再自动重试（2 s 轮询不再发）', async () => {
    calls.rtErr = E()
    const w = await mountAt('/realtime', Realtime, { stubs: { TwinSidebar: true } })
    expect(w.text()).toContain('该项目未开通设备运维模块。可以切换到其他项目'); expect(w.text()).not.toContain('自动重试中')
    const n = calls.rt
    await new Promise((r) => setTimeout(r, 2300)); await settle()
    expect(calls.rt).toBe(n)
  }, 8000)
  test('实时监控停轮询后切到开通的站：恢复请求、不再显示未开通，之后继续轮询', async () => {
    // 两个站在列表里都开着设备运维（甲站的列表是旧的、接口 403）：只靠切站这条路恢复，不靠「加回 ops」那条
    stations.value = ST(['energy']); stations.value.stations.push({ id: 3, code: 'st-c', name: '丙站', path: ['客户', '丙站'], products: BOTH })
    stationId.value = 1; calls.rtErr = E()
    const w = await mountAt('/realtime', Realtime, { stubs: { TwinSidebar: true } })
    expect(w.text()).toContain('该项目未开通设备运维模块')
    const n = calls.rt
    calls.rtErr = null; stationId.value = 3; await settle()
    expect(calls.rt).toBeGreaterThan(n); expect(w.text()).not.toContain('未开通'); expect(w.text()).toContain('设备在线')   // 恢复后真的渲染出汇总区块
    const m = calls.rt
    await new Promise((r) => setTimeout(r, 2300)); await settle()
    expect(calls.rt).toBeGreaterThan(m)
  }, 8000)
  test('同一个站被加回设备运维（重拉的站点列表里又有 ops）：不切站也恢复；停着时不拉孪生', async () => {
    stationId.value = 1; calls.rtErr = E(); calls.layout = { version: 1, station_id: 1, devices: [] }   // 列表说开着、接口 403（列表是旧的）
    stations.value = ST(['energy']); stations.value.stations[0].products = ['energy']   // 重拉后：甲站只开能源
    const w = await mountAt('/realtime', Realtime, { stubs: { TwinSidebar: true } })
    expect(w.text()).toContain('该项目未开通设备运维模块')
    const t = calls.twin + calls.live
    await new Promise((r) => setTimeout(r, 2300)); await settle()
    expect(calls.twin + calls.live).toBe(t)   // 停着时孪生也不拉（useTwin 认 notOn）
    calls.rtErr = null
    const s0 = calls.rt
    stations.value = ST(['energy']); await settle()   // 管理平台加回：甲站两个都开
    expect(calls.rt).toBeGreaterThan(s0); expect(w.text()).not.toContain('未开通')
  }, 8000)
  test('诊断报告：显示原话，不写「稍后自动重试」', async () => {
    calls.aiErr = E()
    const w = await mountAt('/report', Report)
    expect(w.find('[data-testid=report-not-enabled]').text()).toContain('该项目未开通设备运维模块')
    expect(w.text()).not.toContain('稍后自动重试')
  })
})

describe('展示模式', () => {
  test('没开设备运维：不调孪生，舞台上给一句说明', async () => {
    stationId.value = 2
    const w = await mountAt('/display?station=2', Display)
    expect(calls.twin).toBe(0)
    expect(w.find('[data-testid=display-no-ops]').text()).toContain('未开通设备运维模块')
  })
  test('挂着时从开了设备运维的站切到只开能源的站：清掉孪生、live 不再拉、出说明，图例也不出', async () => {
    calls.layout = { version: 1, station_id: 1, devices: [] }
    const w = await mountAt('/display?station=1', Display)
    expect(calls.live).toBeGreaterThan(0); expect(w.find('.dsp-legend').exists()).toBe(true)
    stationId.value = 2; await settle()
    const n = calls.live
    await new Promise((r) => setTimeout(r, 2300)); await settle()   // 超过一个 live 轮询间隔（2 s）
    expect(calls.live).toBe(n)
    expect(w.find('[data-testid=display-no-ops]').exists()).toBe(true); expect(w.find('.dsp-legend').exists()).toBe(false)
  }, 8000)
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
  test('对照：别的 403（out_of_scope）线上照旧置 error、信息是 HTTP 403，开发模式落回模拟数据', async () => {
    const c = await load(403, { detail: 'station 7 not in your scope', code: 'out_of_scope' })
    await expect(c.getTwinLayout(7)).rejects.toMatchObject({ status: 403, code: 'out_of_scope', message: 'HTTP 403' })
    expect(c.dataSource.value).toBe('error')
    vi.stubEnv('DEV', true); vi.resetModules()
    const d = await vi.importActual('../src/api/client.js')
    expect(await d.getTwinLayout(7)).toBeTruthy()
    expect(d.dataSource.value).toBe('mock')
  })
  test('对照：402 license_suspended 照旧是停服说明，全局数据源不变', async () => {
    const c = await load(402, { detail: { code: 'license_suspended', message: '年费许可已到期' }, code: 'license_suspended' })
    await expect(c.getTwinLayout(7)).rejects.toMatchObject({ status: 402, code: 'license_suspended', message: SUSPENDED_TEXT })
    expect(c.dataSource.value).toBe('probing')
  })
  test('403 product_not_enabled 通知 store 重拉站点列表，30 s 内只一次（不会循环）；别的错误不通知', async () => {
    const c = await load(403, { detail: '该项目未开通设备运维模块', code: 'product_not_enabled' })
    const fn = vi.fn(); c.setNotEnabledHandler(fn)
    await expect(c.getAiLatest('2')).rejects.toThrow(); await expect(c.getTwinLayout(2)).rejects.toThrow()
    expect(fn).toHaveBeenCalledTimes(1)
    const c2 = await load(500, { detail: 'boom' }); const fn2 = vi.fn(); c2.setNotEnabledHandler(fn2)
    await expect(c2.getAiLatest('2')).rejects.toThrow(); expect(fn2).not.toHaveBeenCalled()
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

describe('全景菜单（有 3D 厂区的项目才有，pano/sites.js）', () => {
  const PANO = () => ({ ...ST(BOTH), stations: [{ id: 1, code: 'st-a', name: '甲站', path: ['客户', '甲站'], products: BOTH }, { id: 291, code: 'st-49ed6416', name: '洋马农机（无锡）', path: ['洋马', '洋马农机（无锡）'], products: BOTH }] })
  test('页头：切到洋马项目出「全景」，切回别的项目没了', async () => {
    stations.value = PANO(); stationId.value = 1
    const w = await mountAt('/', AppHeader)
    const items = () => w.findAll('[data-nav]').map((a) => a.attributes('data-nav'))
    expect(items()).not.toContain('pano')
    stationId.value = 291; await settle()
    expect(items()).toContain('pano')
    stationId.value = 1; await settle()
    expect(items()).not.toContain('pano')
  })
  test('手机：全景不占底栏前 4 格，在「更多」里；切走就没了', async () => {
    stations.value = PANO(); stationId.value = 291
    const w = await mountAt('/', MobileTabbar)
    expect(w.findAll('.tabbar > a').map((a) => a.text())).toEqual(['总览', '监控', '历史', '告警', '更多'])
    await w.find('[data-testid=tab-more]').trigger('click')
    expect(w.findAll('.tabbar div a').map((a) => a.text())).toContain('全景')
    stationId.value = 1; await settle()
    expect(w.findAll('.tabbar div a').map((a) => a.text())).not.toContain('全景')
  })
})

describe('顶上的罐压、总管压力（和工艺图同一个来源，后端给 pressure）', () => {
  const OV = (tank, header, state) => ({ ts: new Date().toISOString(), site: { id: 'st-a', name: '甲站', path: ['甲站'], status: 'active', points: { total: 3, pending: 0 } }, gateway: { online: true, last_seen: new Date().toISOString() },
    kpis: { energy_today_kwh: 10, sp: null, load_rate_pct: 50, devices: { online: 1, total: 1, running: 1, stopped: 0 }, alarms: { unacked: 0, today: 0, critical: 0, active: 0 } }, tank: { p_mpa: tank }, header: { p_mpa: header }, ...(state && { pressure: { tank: { state: state.tank, p_mpa: tank }, header: { state: state.header, p_mpa: header } }, tank: { p_mpa: 9 }, header: { p_mpa: 9 } }), total_kw: 30, machines: [], alarms: [], devices: [] })
  const bar = async (o) => { overview.value = o; const w = await mountAt('/overview', Overview), t = (s) => w.find(s).text().replace(/\s+/g, ''); return { top: t('[aria-label=实时摘要]'), cards: t('[aria-label=关键指标]') } }
  test('有读数的写数；没接（或没核对）的整格不出；断数写「断数」；都不留横杠', async () => {
    let r = await bar(OV(0.712, 0.692, { tank: 'ok', header: 'ok' })); expect(r.top).toContain('罐压0.712MPa'); expect(r.top).toContain('总管压力0.692MPa'); expect(r.cards).toContain('储气罐压力'); expect(r.cards).toContain('总管0.692MPa')
    r = await bar(OV(0.712, null, { tank: 'ok', header: 'none' })); expect(r.top).toContain('罐压0.712MPa'); expect(r.top).not.toMatch(/总管压力|—/)
    r = await bar(OV(null, null, { tank: 'none', header: 'none' })); expect(r.top).toBe('总功率30.0kW'); expect(r.cards).not.toContain('压力')
    r = await bar(OV(null, 0.692, { tank: 'none', header: 'ok' })); expect(r.cards).toContain('总管压力'); expect(r.cards).not.toContain('储气罐压力')
    r = await bar(OV(0.7, null, { tank: 'ok', header: 'lost' })); expect(r.top).toContain('总管压力断数'); expect(r.top).not.toContain('断数MPa')
    r = await bar(OV(0.7, null)); expect(r.top).toContain('罐压0.700MPa'); expect(r.top).not.toContain('总管压力')   // 后端还没更新：没值就不出
  })
  test('展示模式：图上没绑总管压力就不出「管网压力」这一格；断数写「断数」', async () => {
    const K = async (points, values) => { stations.value = ST(BOTH); calls.layout = { station_id: 1, station_code: 'st-a', station_name: '甲站', devices: [{ id: 'hdr', type: 'header', name: '总管', has_points: !!points.p, points }], links: [], topology: {} }
      calls.live2 = { summary: { total_kw: { value: 30, unit: 'kW' }, running: 1, compressors: 1, alarms_active: 0 }, gateway: { online: true, age_s: 1 }, devices: { hdr: { state: 'MEASURED', values } } }; const w = await mountAt('/display?view=2d', Display); return w.find('[aria-label=关键指标]').text().replace(/\s+/g, '') }
    const P = { p: { point: 'a:b', status: 'active' } }, V = (value, quality) => [{ key: 'p', value, unit: 'MPa(G)', kind: 'measured', quality }]
    expect(await K(P, V(0.692, 'GOOD'))).toMatch(/管网压力.*0\.692MPa/); expect(await K({}, [])).not.toMatch(/管网压力|—/); expect(await K(P, V(null, 'STALE'))).toMatch(/管网压力(实测)?断数/); expect(await K(P, V(null, 'PENDING'))).not.toContain('管网压力'); expect(await K({ p: { point: 'a:b', status: 'missing' } }, V(null, 'STALE'))).not.toContain('管网压力')   // 默认图写着本站没有的标准测点
  })
})
