// P1-16 看板「用能分析」：菜单显隐（模块 + /api/stations 的 energy_config）、下钻与面包屑、各种提示、时间范围切换与旧请求丢弃、自定义防抖、
// 404 = 没开的说明、最下一层跳历史曲线的参数。真组件 + 真路由，接口用 mockEnergyAnalysis.js 的假数据（图表组件打桩）。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'

const ctl = vi.hoisted(() => ({ kase: '', calls: [], bd: null, tr: null }))
vi.mock('../src/api/client.js', async (orig) => {
  const m = await import('../src/api/mockEnergyAnalysis.js')
  const env = () => ({ on: true, kase: ctl.kase })
  return {
    ...(await orig()),
    getEnergyBreakdown: (sid, q) => { ctl.calls.push(['bd', sid, q]); return ctl.bd ? ctl.bd(q) : Promise.resolve().then(() => m.mockEnergyBreakdown(q, env())) },
    getEnergyTrend: (sid, q) => { ctl.calls.push(['tr', sid, q]); return ctl.tr ? ctl.tr(q) : Promise.resolve().then(() => m.mockEnergyTrend(q, env())) },
    getStations: () => new Promise(() => {}),
    getOverview: () => new Promise(() => {}),
  }
})
import { stations, stationId, features, pageOk } from '../src/store.js'
import { user } from '../src/auth.js'
import { NAV, navGroups, tabsFor } from '../src/nav.js'
import { PRODUCT_PAGES } from '../src/products.js'
import { mockEnergyBreakdown } from '../src/api/mockEnergyAnalysis.js'
import { mockStations } from '../src/api/mock.js'
import AppHeader from '../src/components/AppHeader.vue'
import Energy from '../src/views/Energy.vue'

const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const ST = (products, energy = true) => ({ default_station_id: 1, product_enforced: false, energy_config: energy, product_pages: { ...PRODUCT_PAGES }, stations: [{ id: 1, code: 'st-a', name: '甲站', path: ['客户', '甲站'], products }] })
const names = (groups) => groups.flatMap((g) => g.items.map((n) => n.name))
const bds = () => ctl.calls.filter((c) => c[0] === 'bd').map((c) => c[2])
const deferred = () => { let res, rej; const p = new Promise((a, b) => { res = a; rej = b }); return { p, res, rej } }
const mounted = []
let router
async function mountEnergy(stubs = {}) {
  router = createRouter({ history: createMemoryHistory(), routes: NAV.map((n) => ({ path: n.path, name: n.name, component: { render: () => h('main', n.title) }, meta: { title: n.title, nav: n } })) })
  router.push('/energy'); await router.isReady()
  const w = mount(Energy, { attachTo: document.body, global: { plugins: [router], stubs: { EnergyChart: true, ...stubs } } })
  mounted.push(w); await settle(); return w
}
const T = (w, id) => w.find(`[data-testid="${id}"]`)
const row = (w, key) => w.find(`[data-row="${key}"]`)

beforeEach(() => {
  Object.assign(ctl, { kase: '', calls: [], bd: null, tr: null })
  user.value = { username: 'u', roles: [], scopes: [] }
  stations.value = ST(['energy', 'ops']); stationId.value = 1
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })
})
afterEach(() => { vi.useRealTimers(); while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = ''; stations.value = null; stationId.value = null })

describe('菜单（模块 + ENERGY_CONFIG）', () => {
  test('开通能源管理且开关开：「能源管理」组出现、里面是用能分析；只开设备运维不出；开关没确认 / 关也不出', () => {
    const g = navGroups(user.value, ['energy'], PRODUCT_PAGES, { energy: true })
    expect(g.find((x) => x.title === '能源管理')?.items.map((n) => n.name)).toEqual(['energy_analysis'])
    expect(names(navGroups(user.value, ['ops'], PRODUCT_PAGES, { energy: true }))).not.toContain('energy_analysis')
    expect(names(navGroups(user.value, ['energy'], PRODUCT_PAGES, {}))).not.toContain('energy_analysis')
    expect(names(navGroups(user.value, ['energy'], PRODUCT_PAGES, { energy: false }))).not.toContain('energy_analysis')
    expect(tabsFor(user.value, ['energy'], PRODUCT_PAGES, { energy: true }).more.map((n) => n.name)).toContain('energy_analysis')
  })
  test('页头菜单跟着 /api/stations 的 energy_config 变（缺字段按关）；不为判断开关发请求；mock 的站点列表带这个字段', async () => {
    const r = createRouter({ history: createMemoryHistory(), routes: NAV.map((n) => ({ path: n.path, name: n.name, component: { render: () => null } })) })
    r.push('/'); await r.isReady()
    const w = mount(AppHeader, { attachTo: document.body, global: { plugins: [r], stubs: { SiteSwitcher: true, MobileMenu: true, ThemeMenu: true, ChangePassword: true, StationAccess: true } } })
    mounted.push(w); await settle()
    expect(w.find('a[href="/energy"]').text()).toContain('用能分析')
    expect(pageOk('energy_analysis')).toBe(true)
    stations.value = ST(['energy', 'ops'], false); await settle()
    expect(w.find('a[href="/energy"]').exists()).toBe(false)
    const { energy_config: _, ...old } = ST(['energy', 'ops']); stations.value = old; await settle()   // 旧后端没有这个字段
    expect(features.value.energy).toBe(false)
    expect(w.find('a[href="/energy"]').exists()).toBe(false)
    expect(pageOk('energy_analysis')).toBe(false)
    stations.value = ST(['ops']); await settle()
    expect(w.find('a[href="/energy"]').exists()).toBe(false)
    expect(ctl.calls).toEqual([])
    expect(typeof mockStations().energy_config).toBe('boolean')
  })
})

describe('用能分析页', () => {
  test('首屏：四个数、未分项一直在列表里（灰色、不能点）；按分类 → 细分 → 设备，面包屑返回；切按区域', async () => {
    const w = await mountEnergy()
    expect(bds()[0]).toEqual({ range: 'today', by: 'category', category: undefined, subitem: undefined })
    expect(T(w, 'kpi-total').text()).toContain('总表 1 块')
    expect(row(w, '_unclassified').text()).toContain('未分项')
    expect(row(w, '_unclassified').find('button').exists()).toBe(false)
    await row(w, 'hvac').find('button').trigger('click'); await settle()
    expect(bds().at(-1)).toMatchObject({ by: 'subitem', category: 'hvac' })
    expect(T(w, 'energy-crumbs').text()).toMatch(/全部分类.*暖通空调/)
    expect(w.find('[data-row="_unclassified"]').exists()).toBe(false)
    await row(w, '1').find('button').trigger('click'); await settle()
    expect(bds().at(-1)).toMatchObject({ by: 'device', category: 'hvac', subitem: '1' })
    expect(T(w, 'energy-crumbs').text()).toMatch(/全部分类.*暖通空调.*主机/)
    expect(row(w, 'meter-ch1').text()).toMatch(/1 号冷机[\s\S]*平均 180 kW/)
    await T(w, 'crumb-0').trigger('click'); await settle()
    expect(bds().at(-1)).toMatchObject({ by: 'category' })
    expect(T(w, 'energy-crumbs').text().trim()).toBe('全部分类')
    await T(w, 'em-area').trigger('click'); await settle()
    expect(bds().at(-1)).toMatchObject({ by: 'area' })
    expect(row(w, '11').find('button').exists()).toBe(false)
  })

  test('最下一层每行跳这块表的历史曲线：points = 位号:p_total,位号:energy_imp_kwh，范围对应历史页的键', async () => {
    const w = await mountEnergy()
    await T(w, 'er-this_month').trigger('click'); await settle()
    await row(w, 'hvac').find('button').trigger('click'); await settle()
    await row(w, 'none').find('button').trigger('click'); await settle()
    const href = row(w, 'meter-ahu').find('a').attributes('href')
    const q = new URL(href, 'http://x').searchParams
    expect(new URL(href, 'http://x').pathname).toBe('/history')
    expect([q.get('points'), q.get('range')]).toEqual(['meter-ahu:p_total,meter-ahu:energy_imp_kwh', 'month'])
    expect(row(w, 'meter-ahu').text()).toContain('电表 meter-ahu')   // 没有计量对象：显示电表名，另标位号
  })

  test('提示：超总表（数值换成提示、表里「超过总表」）', async () => {
    ctl.kase = 'over_total'
    const w = await mountEnergy()
    expect(T(w, 'energy-notice-over_total').text()).toContain('分表之和超过总表，请检查')
    expect(T(w, 'kpi-unc-over').text()).toBe('分表之和超过总表，请检查')
    expect(T(w, 'kpi-unclassified').text()).not.toMatch(/\d/)
    expect(row(w, '_unclassified').text()).toContain('超过总表')
  })

  test('提示：没有总表（不显示未分项、未配置总表、没测点的分表说明）', async () => {
    ctl.kase = 'no_total'
    const w = await mountEnergy()
    expect(T(w, 'kpi-unc-none').text()).toBe('未配置总表')
    expect(T(w, 'kpi-unclassified').text()).not.toMatch(/\d/)
    expect(T(w, 'energy-notice-no_total').exists()).toBe(true)
    expect(T(w, 'energy-notice-no_point_meters').text()).toContain('1 块分表没配电能 / 功率测点')
    expect(w.find('[data-row="_unclassified"]').exists()).toBe(false)
    expect(row(w, '_uncategorized').exists()).toBe(true)
  })

  test('提示：数据不全（覆盖率）、按功率估算、两块总表相加、唯一总表没数据', async () => {
    const base = mockEnergyBreakdown({ range: 'today' }, { on: true, kase: '' })
    ctl.bd = () => Promise.resolve({ ...base, total: { ...base.total, incomplete: true, coverage: 0.875, estimated: true } })
    let w = await mountEnergy()
    expect(T(w, 'energy-notice-incomplete').text()).toContain('覆盖率 88%')
    expect(T(w, 'energy-notice-estimated').exists()).toBe(true)
    expect(T(w, 'kpi-total').text()).toContain('数据不全（覆盖率 88%）')
    expect(row(w, 'hvac').find('[data-testid=tag-incomplete]').text()).toMatch(/数据不全（覆盖率 \d+%）/)
    w.unmount(); mounted.pop()
    ctl.bd = null; ctl.kase = 'multi_total'
    w = await mountEnergy()
    expect(T(w, 'energy-notice-multi_total').text()).toBe('总表 2 块，相加。')
    w.unmount(); mounted.pop()
    ctl.bd = () => Promise.resolve({ ...base, total: { ...base.total, kwh: 0, incomplete: true, coverage: 0 } })
    w = await mountEnergy()
    expect(T(w, 'energy-notice-total_no_data').exists()).toBe(true)
    expect(T(w, 'energy-notice-incomplete').exists()).toBe(false)
    ctl.bd = null; ctl.kase = ''
    await T(w, 'er-yesterday').trigger('click'); await settle()
    await row(w, 'power').find('button').trigger('click'); await settle()
    await row(w, '5').find('button').trigger('click'); await settle()
    expect(row(w, 'meter-ac2').find('[data-testid=tag-estimated]').text()).toBe('按功率估算')
  })

  test('切时间范围：今日 / 昨日按小时，其余按日；快速切换时先发的请求后回来不覆盖', async () => {
    const w = await mountEnergy()
    expect(ctl.calls.find((c) => c[0] === 'tr')[2]).toEqual({ range: 'today', interval: 'hour' })
    const slow = deferred(), fast = deferred()
    ctl.bd = (q) => (q.range === '7d' ? slow.p : fast.p)
    await T(w, 'er-7d').trigger('click')
    await T(w, 'er-last_month').trigger('click'); await settle()
    expect(ctl.calls.filter((c) => c[0] === 'tr').slice(-2).map((c) => c[2])).toEqual([{ range: '7d', interval: 'day' }, { range: 'last_month', interval: 'day' }])
    fast.res(mockEnergyBreakdown({ range: 'last_month' }, { on: true, kase: '' })); await settle()
    const want = T(w, 'kpi-total').text()
    slow.res({ ...mockEnergyBreakdown({ range: '7d' }, { on: true, kase: '' }), total: { kwh: 1, meters: 1, incomplete: false, coverage: 1, estimated: false, jumps: 0, source: 'total_meters' } }); await settle()
    expect(T(w, 'kpi-total').text()).toBe(want)
    expect(T(w, 'er-last_month').attributes('aria-pressed')).toBe('true')
  })

  test('自定义：改日期 400 ms 内只查最后一次；日期不对不查；不带 range（后端不缓存）', async () => {
    const w = await mountEnergy()
    vi.useFakeTimers()
    const n = bds().length
    await T(w, 'er-custom').trigger('click')
    await T(w, 'ec-start').setValue('2026-11-01')
    await T(w, 'ec-end').setValue('2026-11-05')
    vi.advanceTimersByTime(200)
    await T(w, 'ec-end').setValue('2026-11-30')
    vi.advanceTimersByTime(399); await nextTick()
    expect(bds().length).toBe(n)
    vi.advanceTimersByTime(1); await nextTick()
    expect(bds().slice(n)).toEqual([{ start: '2026-11-01', end: '2026-11-30', by: 'category', category: undefined, subitem: undefined }])
    await T(w, 'ec-end').setValue('2026-10-01'); await nextTick()
    expect(T(w, 'ec-err').text()).toBe('结束日期不能早于开始日期')
    vi.advanceTimersByTime(1000); await nextTick()
    expect(bds().length).toBe(n + 1)
  })

  test('energy_config 关：整页一句说明、不发请求；开了以后自动加载', async () => {
    stations.value = ST(['energy', 'ops'], false)
    const w = await mountEnergy()
    expect(T(w, 'energy-off').text()).toContain('用能分析未开启')
    expect(T(w, 'energy-kpis').exists()).toBe(false)
    expect(ctl.calls).toEqual([])
    stations.value = ST(['energy', 'ops'], true); await settle()
    expect(T(w, 'energy-off').exists()).toBe(false)
    expect(ctl.calls.map((c) => c[0]).sort()).toEqual(['bd', 'tr'])
  })

  test('字段说开、接口却 404（列表是旧的）：同样显示没开；切到别的项目重新取', async () => {
    ctl.bd = () => Promise.reject(Object.assign(new Error('HTTP 404'), { status: 404 }))
    ctl.tr = ctl.bd
    const w = await mountEnergy()
    expect(T(w, 'energy-off').text()).toContain('用能分析未开启')
    ctl.bd = null; ctl.tr = null
    stations.value = { ...ST(['energy']), stations: [...ST(['energy']).stations, { id: 2, code: 'st-b', name: '乙站', path: ['客户', '乙站'], products: ['energy'] }] }
    stationId.value = 2; await settle()
    expect(ctl.calls.at(-1)[1]).toBe(2)
    expect(T(w, 'energy-off').exists()).toBe(false)
  })

  test('403 没开通模块：显示后端原话，不当成没开', async () => {
    ctl.bd = () => Promise.reject(Object.assign(new Error('该项目未开通能源管理模块'), { status: 403, code: 'product_not_enabled' }))
    const w = await mountEnergy()
    expect(T(w, 'energy-err').text()).toBe('该项目未开通能源管理模块')
    expect(T(w, 'energy-off').exists()).toBe(false)
  })
})
