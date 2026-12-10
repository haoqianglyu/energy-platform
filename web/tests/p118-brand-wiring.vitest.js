// P1-18 贴牌「各处替换」的连线（Opus 第 1 轮必须修 1）：挂真实组件 / 路由，钉住每一处读的是 brand 而不是写死的刻度云——
// 看板页头、管理平台侧栏、两处页面标题、许可卡片按项目取（带项目 id）、无授权页客服行、续费横幅联系方式、
// 管理平台换账号重取 / 退出复位、看板一个项目都没有时不带 station_id 取；另有上次品牌的缓存（按账号，退出清掉）。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const st = vi.hoisted(() => ({ getBrand: null, getStations: null, authUser: null, me: null }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast: { success() {}, error() {}, warning() {}, info() {} } }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.resolve({ items: [], total: 0 })) }) }
})
const REP = { date: '2026-12-09', status: 'ok', summary: '运行正常', kpis: [], timeline: [], findings: [], basis: [], created_at: '2026-12-09T07:00:00+08:00' }
vi.mock('../src/api/client.js', async (orig) => ({ ...(await orig()), getBrand: (...a) => st.getBrand(...a),
  getStations: (...a) => (st.getStations ? st.getStations(...a) : new Promise(() => {})), getOverview: () => new Promise(() => {}),
  // 日报（打印页眉的测试用）：有一份日报即可，曲线不回
  getAiLatest: async () => ({ enabled: true }), getAiDaily: async () => ({ date: '2026-12-09', report: REP, index: [] }),
  getAiReports: async () => ({ items: [], next_cursor: null }), getHistory: () => new Promise(() => {}), getRuns: () => new Promise(() => {}) }))
vi.mock('../src/auth.js', async (orig) => ({ ...(await orig()), ensureUser: async () => st.authUser }))
vi.mock('../src/admin/me.js', async (orig) => {
  const m = await orig()
  return { ...m, ensureMe: async (u) => (m.me.value = u ? st.me : null) }
})

import { brand, applyBrand, resetBrand, loadBrand, primeBrand, syncTitle, boardTitle } from '../src/brand.js'
import { me } from '../src/admin/me.js'
import { setSupport } from '../src/admin/support.js'
import { user } from '../src/auth.js'
import { stations, stationId, startPolling, stopPolling } from '../src/store.js'
import { NAV } from '../src/nav.js'
import { SidebarProvider } from '@/components/ui/sidebar'
import AppHeader from '../src/components/AppHeader.vue'
import LicenseBanner from '../src/components/LicenseBanner.vue'
import AdminSidebar from '../src/admin/layouts/AdminSidebar.vue'
import LicenseCard from '../src/admin/components/LicenseCard.vue'
import Forbidden from '../src/admin/views/Forbidden.vue'
import Report from '../src/views/Report.vue'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const AGENT = { source: 'agent', name: '锡能云', tagline: '空压站节能服务', logo_light_url: null, logo_dark_url: null, icon_url: null,
  support: { name: '客服中心', phone: '0510-8000 0512', email: null, hours: null }, show_powered_by: true }
const NO_CONTACT = { ...AGENT, support: { name: null, phone: null, email: null, hours: null } }
const DEF = { source: 'default', name: '刻度云', tagline: '工商业能源设备运维节能平台', support: { name: '平台客服', phone: '400-820-1234', email: null, hours: null }, show_powered_by: false }
const mounted = []
const boardRouter = async () => {
  const r = createRouter({ history: createMemoryHistory(), routes: [...NAV.map((n) => ({ path: n.path, name: n.name, component: { render: () => null }, meta: { title: n.title, nav: n } })),
    { path: '/display', name: 'display', component: { render: () => null } }] })
  r.push('/'); await r.isReady(); return r
}
const mnt = async (C, opts = {}) => { const w = mount(C, { attachTo: document.body, ...opts }); mounted.push(w); await settle(); return w }
let anim, store
beforeEach(() => {
  store = new Map()
  vi.stubGlobal('localStorage', { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) })
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  for (const k of Object.keys(api)) delete api[k]
  Object.assign(st, { getBrand: async () => DEF, getStations: null, authUser: null, me: null })
  resetBrand()
})
afterEach(() => {
  while (mounted.length) { try { mounted.pop().unmount() } catch { /* 已卸载 */ } }
  document.body.innerHTML = ''; Element.prototype.animate = anim
  stopPolling(); vi.unstubAllGlobals()
})

describe('看板', () => {
  const header = async () => mnt(AppHeader, { global: { plugins: [await boardRouter()], stubs: { SiteSwitcher: true, MobileMenu: true, ThemeMenu: true, ChangePassword: true, StationAccess: true } } })
  test('页头：经销商没有横版 logo → 首字方块 + 名称；有横版 logo → 只出 logo；平台缺省 → 刻度云', async () => {
    user.value = { username: 'u', roles: [], scopes: [] }
    applyBrand(AGENT)
    const w = await header()
    expect(w.get('[data-testid=board-brand]').text()).toContain('锡能云')
    expect(w.get('[data-testid=board-brand]').text()).not.toContain('刻度云')
    applyBrand({ ...AGENT, logo_light_url: '/l.png' }); await settle()
    expect(w.get('[data-testid=board-brand]').text()).toBe('')
    expect(w.get('[data-testid=board-brand] img').attributes('alt')).toBe('锡能云')
    resetBrand(); await settle()
    expect(w.get('[data-testid=board-brand]').text()).toBe('刻度云')
  })
  test('页面标题：跳页和换牌子都会写；没有页名时是「名称 · 副标题」', async () => {
    const r = await boardRouter()
    syncTitle(r, boardTitle)
    await r.push('/alarms'); await settle()
    expect(document.title).toBe('告警 · 刻度云')
    applyBrand(AGENT); await settle()
    expect(document.title).toBe('告警 · 锡能云')
    expect(boardTitle({ meta: {} })).toBe('锡能云 · 空压站节能服务')
  })
  test('续费横幅：当前项目是经销商的、填了联系方式 → 接在「请联系服务商续费」后面', async () => {
    st.getBrand = async () => AGENT
    stations.value = { stations: [{ id: 1, name: '甲站', roles: ['site_manager'], license: { state: 'expiring', kind: 'paid', ends_on: '2027-01-01', days_left: 10 } }] }
    stationId.value = 1; await settle()
    await mnt(LicenseBanner)
    expect($('license-banner').textContent).toContain('请联系服务商续费（客服中心 0510-8000 0512）')
    applyBrand(NO_CONTACT); await settle()
    expect($('license-banner').textContent).toContain('请联系服务商续费；')
  })
  test('一个项目都看不到：不带 station_id 取品牌；有项目时带所选项目', async () => {
    user.value = { username: 'agent-new', roles: [], scopes: [] }
    const calls = []
    st.getBrand = async (sid) => { calls.push(sid); return AGENT }
    st.getStations = async () => ({ default_station_id: null, tree: [], stations: [] })
    await startPolling(); await settle()
    expect(calls).toEqual([null])
    expect(brand.name).toBe('锡能云')
    stopPolling(); await settle()
    st.getStations = async () => ({ default_station_id: 7, tree: [], stations: [{ id: 7, name: '七号' }] })
    await startPolling(); await settle()
    expect(calls).toEqual([null, 7])
  })
})

describe('日报打印页眉（只在打印时显示，happy-dom 里查 DOM）', () => {
  test('平台缺省没有这一行；经销商没横版 logo → 首字 + 名称；有横版 logo → 只有图、alt 是品牌名', async () => {
    stationId.value = 1
    await mnt(Report, { global: { plugins: [await boardRouter()] } })
    expect(document.body.textContent).toContain('运行正常')            // 日报出来了
    expect($('print-brand')).toBeNull()                                 // 缺省：打印件和原来一样
    applyBrand({ ...AGENT, show_powered_by: false }); await settle()
    expect($('print-brand').textContent).toContain('锡能云')
    expect($('print-brand').textContent).not.toContain('刻度云')
    applyBrand(AGENT); await settle()
    expect($('print-brand').textContent).toContain('技术支持：刻度云')
    applyBrand({ ...AGENT, show_powered_by: false, logo_light_url: '/l.png' }); await settle()
    expect($('print-brand').textContent.trim()).toBe('')
    expect($('print-brand').querySelector('img').getAttribute('alt')).toBe('锡能云')
  })
})

describe('看板入口 main.js', () => {
  test('main.js 把页面标题挂上了：登录页是刻度云，牌子一换标题跟着换', async () => {
    const el = document.createElement('div'); el.id = 'app'; document.body.appendChild(el)
    await import('../src/main.js'); await settle()
    await new Promise((r) => setTimeout(r, 50)); await settle()
    expect(document.title).toBe('登录 · 刻度云')
    applyBrand(AGENT); await settle()
    expect(document.title).toBe('登录 · 锡能云')
  })
})

describe('上次品牌的缓存', () => {
  test('同一账号下次先用缓存；换账号不用、并清掉；退出清掉', async () => {
    primeBrand('a1'); await loadBrand(async () => AGENT)
    applyBrand(null, false)                       // 模拟刷新页面：内存里是缺省
    primeBrand('a1'); expect([brand.name, brand.ready]).toEqual(['锡能云', true])
    applyBrand(null, false); primeBrand('b2'); expect(brand.name).toBe('刻度云')
    primeBrand('a1'); expect(brand.name).toBe('刻度云')   // 换过账号，缓存已清
    primeBrand('a1'); await loadBrand(async () => AGENT); resetBrand()
    expect(store.size).toBe(0)
    primeBrand('a1'); expect(brand.name).toBe('刻度云')
  })
  test('看板启动时先用这个账号的缓存：品牌和站点请求都还没回来，页头已是经销商的牌子（Codex 第 1 轮必须修）', async () => {
    primeBrand('a1'); await loadBrand(async () => AGENT)
    applyBrand(null, false)                       // 模拟刷新页面
    user.value = { username: 'a1', roles: [], scopes: [] }
    st.getBrand = () => new Promise(() => {}); st.getStations = () => new Promise(() => {})
    startPolling(); await settle()
    expect([brand.name, brand.ready]).toEqual(['锡能云', true])
  })
  test('取失败不写缓存（不把缺省记成这个账号的牌子）', async () => {
    primeBrand('a1'); await loadBrand(async () => AGENT)
    await loadBrand(async () => { throw new Error('x') })
    expect(brand.name).toBe('刻度云')
    applyBrand(null, false); primeBrand('a1'); expect(brand.name).toBe('锡能云')
  })
})

describe('管理平台', () => {
  const sidebar = async () => {
    const r = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
    r.push('/'); await r.isReady()
    return mnt({ render: () => h(SidebarProvider, null, () => h(AdminSidebar)) }, { global: { plugins: [r] } })
  }
  test('侧栏：名称读 brand；「技术支持：刻度云」跟 show_powered_by', async () => {
    me.value = { ...fixtureMe('agent_admin') }; user.value = { username: 'agent_demo' }
    applyBrand(AGENT)
    await sidebar()
    expect($('admin-brand-name').textContent).toBe('锡能云')
    expect($('powered-by').textContent).toBe('技术支持：刻度云')
    applyBrand({ ...AGENT, show_powered_by: false }); await settle()
    expect($('powered-by')).toBeNull()
    resetBrand(); await settle()
    expect($('admin-brand-name').textContent).toBe('刻度云')
  })
  test('路由：登录后取一次、标题跟牌子；同一账号不重取；换账号重取；退出复位到刻度云', async () => {
    const { router } = await import('../src/admin/router.js')
    const noGrant = (u) => ({ ...fixtureMe('viewer'), username: u, scopes: [] })   // 没有授权 → /forbidden（不触发各页预取）
    api.currentBrand = vi.fn(async () => AGENT)
    Object.assign(st, { authUser: { username: 'a1', mock: true }, me: noGrant('a1') })
    await router.push('/'); await settle()
    expect(api.currentBrand).toHaveBeenCalledTimes(1)
    expect(api.currentBrand.mock.calls[0]).toEqual([])            // 不带 station_id = 看板缺省项目那家
    expect(router.currentRoute.value.name).toBe('forbidden')
    expect(document.title).toBe('没有有效授权 · 锡能云管理平台')
    await router.push('/forbidden?again=1'); await settle()
    expect(api.currentBrand).toHaveBeenCalledTimes(1)
    api.currentBrand = vi.fn(async () => DEF)
    Object.assign(st, { authUser: { username: 'b2', mock: true }, me: noGrant('b2') })
    await router.push('/forbidden?b=1'); await settle()
    expect(api.currentBrand).toHaveBeenCalledTimes(1)
    expect(document.title).toBe('没有有效授权 · 刻度云管理平台')
    api.currentBrand = vi.fn(async () => AGENT)
    Object.assign(st, { authUser: { username: 'c3', mock: true }, me: noGrant('c3') })
    await router.push('/forbidden?c=1'); await settle()
    expect(brand.name).toBe('锡能云')
    Object.assign(st, { authUser: null, me: null })
    await router.push('/login'); await settle()
    expect([brand.name, brand.ready]).toEqual(['刻度云', false])
    expect(document.title).toBe('登录 · 刻度云管理平台')
  })
  test('管理平台登录后先用这个账号的缓存：品牌请求还没回来已是经销商的牌子（Codex 第 1 轮必须修）', async () => {
    const { router } = await import('../src/admin/router.js')
    primeBrand('d4'); await loadBrand(async () => AGENT)
    applyBrand(null, false)
    api.currentBrand = vi.fn(() => new Promise(() => {}))
    Object.assign(st, { authUser: { username: 'd4', mock: true }, me: { ...fixtureMe('viewer'), username: 'd4', scopes: [] } })
    await router.push('/forbidden?d=1'); await settle()
    expect(api.currentBrand).toHaveBeenCalledTimes(1)
    expect(brand.name).toBe('锡能云')
    Object.assign(st, { authUser: null, me: null })
    await router.push('/login'); await settle()
  })
  test('无授权页客服行：经销商 → 经销商客服；经销商没填 → 不显示；品牌没定下来前 / 取失败不显示（不给贴牌客户看平台客服）；平台缺省 → 平台客服', async () => {
    const r = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
    r.push('/'); await r.isReady()
    setSupport({ name: '平台客服', phone: '400-820-1234', email: '', hours: '' })
    await mnt(Forbidden, { global: { plugins: [r] } })
    expect($('forbidden-support')).toBeNull()                     // 复位后 ready = false
    applyBrand(AGENT); await settle()
    expect($('forbidden-support').textContent).toBe('锡能云客服：客服中心 0510-8000 0512')
    applyBrand(NO_CONTACT); await settle()
    expect($('forbidden-support')).toBeNull()
    applyBrand(null); await settle()
    expect($('forbidden-support').textContent).toBe('平台客服：平台客服 400-820-1234')
    applyBrand(AGENT); await loadBrand(async () => { throw new Error('HTTP 502') }); await settle()
    expect([brand.name, brand.ready]).toEqual(['刻度云', false])
    expect($('forbidden-support')).toBeNull()                     // /api/brand 取失败：不给（可能是贴牌的）客户看平台客服
    await loadBrand(async () => DEF); await settle()
    expect($('forbidden-support').textContent).toBe('平台客服：平台客服 400-820-1234')
  })
  describe('许可卡片（客户侧）按这个项目取品牌', () => {
    const P = { id: 21, code: 'wx-hs-01', name: '惠山一号', stage: 'delivered' }
    const LIC = { station_id: 21, state: 'active', starts_on: '2026-01-01', ends_on: '2027-01-01', days_left: 200, products: ['ops'] }
    beforeEach(() => { me.value = { ...fixtureMe('site_manager') }; api.projectLicense = async () => LIC; setSupport({ name: '平台客服', phone: '400-820-1234', email: '', hours: '' }) })
    test('带项目 id 取；经销商填了联系方式 → 经销商客服', async () => {
      api.currentBrand = vi.fn(async () => AGENT)
      await mnt(LicenseCard, { props: { project: P } })
      expect(api.currentBrand.mock.calls).toEqual([[21]])
      expect($('lic-support').textContent).toBe('锡能云客服：客服中心 0510-8000 0512')
    })
    test('经销商没填 / 取失败 → 不显示客服、只留原文案（不给经销商的客户看平台客服）', async () => {
      for (const f of [async () => NO_CONTACT, async () => { throw new Error('HTTP 403') }]) {
        api.currentBrand = vi.fn(f)
        const w = await mnt(LicenseCard, { props: { project: P } })
        expect($('lic-support')).toBeNull()
        expect(w.text()).toContain('续费请联系服务商。')
        w.unmount(); mounted.pop()
      }
    })
    test('平台 / 代理商（inner）不取品牌', async () => {
      me.value = { ...fixtureMe('platform_admin'), username: 'admin' }
      api.currentBrand = vi.fn(async () => AGENT)
      await mnt(LicenseCard, { props: { project: P } })
      expect(api.currentBrand).not.toHaveBeenCalled()
    })
  })
})
