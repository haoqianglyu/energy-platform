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
    getEnergyBreakdown: (sid, q) => { ctl.calls.push(['bd', sid, q]); return ctl.bd ? ctl.bd(q, sid) : Promise.resolve().then(() => m.mockEnergyBreakdown(q, env())) },
    getEnergyTrend: (sid, q) => { ctl.calls.push(['tr', sid, q]); return ctl.tr ? ctl.tr(q, sid) : Promise.resolve().then(() => m.mockEnergyTrend(q, env())) },
    getStations: () => new Promise(() => {}),
    getOverview: () => new Promise(() => {}),
  }
})
import { stations, stationId, features, pageOk } from '../src/store.js'
import { user } from '../src/auth.js'
import { NAV, navGroups, tabsFor } from '../src/nav.js'
import { PRODUCT_PAGES } from '../src/products.js'
import { mockEnergyBreakdown, mockEnergyTrend } from '../src/api/mockEnergyAnalysis.js'
import { mockStations } from '../src/api/mock.js'
import AppHeader from '../src/components/AppHeader.vue'
import Energy from '../src/views/Energy.vue'
import DatePicker from '@/components/form/DatePicker.vue'
const pickDate = (w, id) => w.findAllComponents(DatePicker).find((c) => c.vm.$attrs['data-testid'] === id)   // 自研日期选择（不再是原生 type=date）

const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const ST = (products, energy = true) => ({ default_station_id: 1, product_enforced: false, energy_config: energy, product_pages: { ...PRODUCT_PAGES }, stations: [{ id: 1, code: 'st-a', name: '甲站', path: ['客户', '甲站'], products }] })
const names = (groups) => groups.flatMap((g) => g.items.map((n) => n.name))
const bds = () => ctl.calls.filter((c) => c[0] === 'bd').map((c) => c[2])
const deferred = () => { let res, rej; const p = new Promise((a, b) => { res = a; rej = b }); return { p, res, rej } }
const mounted = []
let router
async function mountEnergy(stubs = {}, path = '/energy') {
  router = createRouter({ history: createMemoryHistory(), routes: NAV.map((n) => ({ path: n.path, name: n.name, component: { render: () => h('main', n.title) }, meta: { title: n.title, nav: n } })) })
  router.push(path); await router.isReady()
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

test('地址带 start / end：打开就是那几天；留在这页再点一条照新的来；日期不对当没带', async () => {
  const w = await mountEnergy({}, '/energy?start=2026-12-10&end=2026-12-10')
  expect(bds()).toEqual([expect.objectContaining({ start: '2026-12-10', end: '2026-12-10' })])
  await w.vm.$router.push('/energy?start=2026-12-08&end=2026-12-09'); await settle()
  expect(bds().at(-1)).toMatchObject({ start: '2026-12-08', end: '2026-12-09' })
  await new Promise((r) => setTimeout(r, 450)); await settle()
  expect(bds()).toHaveLength(2)   // 日期框跟着变，不再多取一次
  await T(w, 'er-today').trigger('click'); await settle()
  expect(router.currentRoute.value.query).toEqual({})
  await w.vm.$router.push('/energy?start=2026-12-08&end=2026-12-09'); await settle()   // 看过别的，再点同一条来源
  expect(bds().at(-1)).toMatchObject({ start: '2026-12-08', end: '2026-12-09' })
  ctl.calls = []
  await mountEnergy({}, '/energy?start=2026-12-10&end=x')
  expect(bds()[0].start).toBeUndefined()
})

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

  test('提示：数据不全（覆盖率）、按功率估算、两块总表相加', async () => {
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
    w.unmount(); mounted.pop()
    ctl.bd = null; ctl.kase = ''
    w = await mountEnergy()
    await T(w, 'er-yesterday').trigger('click'); await settle()
    await row(w, 'power').find('button').trigger('click'); await settle()
    await row(w, '5').find('button').trigger('click'); await settle()
    expect(row(w, 'meter-ac2').find('[data-testid=tag-estimated]').text()).toBe('按功率估算')
  })

  // 后端真实形状（#120 Opus 第 1 轮必须修 1）：总表没数 / 数据不全时未分项 = 总表 − 分项合计 < −容差，后端照样给 over_total
  const overShape = (coverage) => {
    const b = mockEnergyBreakdown({ range: 'today' }, { on: true, kase: '' })
    const kwh = Math.round(b.classified.kwh * coverage * 0.5)
    return { ...b, total: { ...b.total, kwh, incomplete: true, coverage },
      unclassified: { kwh: null, over_total: true, message: '分表之和超过总表，请检查', incomplete: true } }
  }
  test('总表这段时间没有数据（coverage = 0，后端给 over_total）：不提示超总表 / 变比，未分项显示「—（总表无数据）」', async () => {
    ctl.bd = () => Promise.resolve(overShape(0))
    const w = await mountEnergy()
    expect(T(w, 'energy-notice-total_no_data').exists()).toBe(true)
    expect(T(w, 'energy-notice-over_total').exists()).toBe(false)
    expect(T(w, 'energy-notice-incomplete').exists()).toBe(false)
    expect(w.text()).not.toContain('变比')
    expect(T(w, 'kpi-unc-nodata').text()).toBe('—（总表无数据）')
    expect(row(w, '_unclassified').text()).toContain('—（总表无数据）')
    expect(row(w, '_unclassified').text()).not.toContain('超过总表')
  })
  test('总表无数据时总用电卡片不给 0 kWh、环比不给 −100%（Codex 第 1 轮建议 1）', async () => {
    ctl.bd = () => Promise.resolve({ ...overShape(0), prev: { total_kwh: 500, incomplete: false } })
    const w = await mountEnergy()
    expect(T(w, 'kpi-total').text()).toMatch(/^总用电\s*—\s*kWh/)
    expect(T(w, 'kpi-mom').text()).not.toContain('%')
    expect(T(w, 'kpi-mom').text()).toContain('—')
  })
  test('总表数据不全（coverage = 0.5）且超总表：降级成「总表数据不全，未分项不可用」，不指向变比', async () => {
    ctl.bd = () => Promise.resolve(overShape(0.5))
    const w = await mountEnergy()
    expect(T(w, 'energy-notice-over_total_partial').text()).toContain('总表数据不全，分表之和暂时超过总表，未分项不可用')
    expect(T(w, 'energy-notice-over_total').exists()).toBe(false)
    expect(w.text()).not.toContain('变比')
    expect(T(w, 'kpi-unc-partial').text()).toBe('总表数据不全，未分项不可用')
    expect(T(w, 'energy-notice-incomplete').exists()).toBe(false)   // 第 2 轮新问题 2：只留一条黄色提示
    expect(w.findAll('[data-testid^=energy-notice-]').filter((x) => x.classes().some((c) => c.includes('warning'))).length).toBe(1)
    expect(row(w, '_unclassified').text()).toContain('暂不可用')
  })
  test('400 显示后端原话；不是「未开启」的 404 显示加载失败；日期框上限今天；开关没加载完显示加载中', async () => {
    ctl.bd = () => Promise.reject(Object.assign(new Error('HTTP 400'), { status: 400, code: 'invalid_time_range', detail: 'start 不能晚于今天' }))
    let w = await mountEnergy()
    expect(T(w, 'energy-err').text()).toBe('start 不能晚于今天')
    w.unmount(); mounted.pop()
    expect(T(w, 'kpi-unclassified').text()).toMatch(/^未分项\s*—\s*kWh$/)   // 第 2 轮新问题 1：没有数据时显示「—」，不出 kpi-unc-none
    expect(T(w, 'kpi-unc-none').exists()).toBe(false)
    w.unmount(); mounted.pop()
    ctl.bd = () => Promise.reject(Object.assign(new Error('HTTP 404'), { status: 404, code: 'not_found', detail: '用能分析未开启' }))   // 原话一样、code 不同：不算没开
    w = await mountEnergy()
    expect(T(w, 'energy-off').exists()).toBe(false)
    expect(T(w, 'energy-err').text()).toBe('加载失败，请稍后重试')
    await T(w, 'er-custom').trigger('click')
    expect(pickDate(w, 'ec-end').props('max')).toMatch(/^\d{4}-\d{2}-\d{2}$/)
    w.unmount(); mounted.pop()
    stations.value = null
    w = await mountEnergy()
    expect(T(w, 'energy-wait').text()).toBe('加载中…')
    expect(T(w, 'energy-off').exists()).toBe(false)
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

  test('下钻还没回来时旧层列表不能再点（Codex 第 1 轮建议 2）', async () => {
    const w = await mountEnergy()
    const pend = deferred()
    ctl.bd = () => pend.p
    const n = bds().length
    await row(w, 'hvac').find('button').trigger('click'); await settle()
    expect(T(w, 'energy-rows').attributes('aria-busy')).toBe('true')
    await row(w, 'hvac').find('button').trigger('click'); await settle()
    expect(bds().length).toBe(n + 1)
    ctl.bd = null
    pend.res(mockEnergyBreakdown(bds().at(-1), { on: true, kase: '' })); await settle()
    expect(T(w, 'energy-rows').attributes('aria-busy')).toBe('false')
  })

  test('快速切范围：趋势也是先发的后回来不覆盖（Codex 第 1 轮必须修）', async () => {
    const w = await mountEnergy()
    const slow = deferred(), fast = deferred()
    ctl.tr = (q) => (q.range === '7d' ? slow.p : fast.p)
    await T(w, 'er-7d').trigger('click')
    await T(w, 'er-last_month').trigger('click'); await settle()
    const want = mockEnergyTrend({ range: 'last_month', interval: 'day' }, { on: true, kase: '' }), old = mockEnergyTrend({ range: '7d', interval: 'day' }, { on: true, kase: '' })
    expect(want.start).not.toBe(old.start)
    fast.res(want); await settle()
    expect(T(w, 'energy-trend').attributes('data-start')).toBe(want.start)
    slow.res(old); await settle()
    expect(T(w, 'energy-trend').attributes('data-start')).toBe(want.start)
  })

  test('切项目：旧项目的 breakdown / 趋势后回来不覆盖新项目（Codex 第 1 轮必须修）', async () => {
    stations.value = { ...ST(['energy']), stations: [...ST(['energy']).stations, { id: 2, code: 'st-b', name: '乙站', path: ['客户', '乙站'], products: ['energy'] }] }
    const w = await mountEnergy()
    const oldBd = deferred(), oldTr = deferred()
    ctl.bd = (q, sid) => (sid === 1 ? oldBd.p : Promise.resolve(mockEnergyBreakdown(q, { on: true, kase: '' })))
    ctl.tr = (q, sid) => (sid === 1 ? oldTr.p : Promise.resolve({ ...mockEnergyTrend(q, { on: true, kase: '' }), start: 'NEW' }))
    await T(w, 'er-7d').trigger('click'); await settle()
    stationId.value = 2; await settle()
    expect(ctl.calls.slice(-2).map((c) => c[1])).toEqual([2, 2])
    const want = T(w, 'kpi-total').text()
    expect(T(w, 'energy-trend').attributes('data-start')).toBe('NEW')
    oldBd.res({ ...mockEnergyBreakdown({ range: '7d' }, { on: true, kase: '' }), total: { kwh: 1, meters: 1, incomplete: false, coverage: 1, estimated: false, jumps: 0, source: 'total_meters' } })
    oldTr.res({ ...mockEnergyTrend({ range: '7d' }, { on: true, kase: '' }), start: 'OLD' }); await settle()
    expect(T(w, 'kpi-total').text()).toBe(want)
    expect(T(w, 'energy-trend').attributes('data-start')).toBe('NEW')
  })

  test('自定义：改日期 400 ms 内只查最后一次；日期不对不查；不带 range（后端不缓存）', async () => {
    const w = await mountEnergy()
    vi.useFakeTimers()
    const n = bds().length
    await T(w, 'er-custom').trigger('click')
    pickDate(w, 'ec-start').vm.$emit('update:modelValue', '2026-11-01'); await nextTick()
    pickDate(w, 'ec-end').vm.$emit('update:modelValue', '2026-11-05'); await nextTick()
    vi.advanceTimersByTime(200)
    pickDate(w, 'ec-end').vm.$emit('update:modelValue', '2026-11-30'); await nextTick()
    vi.advanceTimersByTime(399); await nextTick()
    expect(bds().length).toBe(n)
    vi.advanceTimersByTime(1); await nextTick()
    expect(bds().slice(n)).toEqual([{ start: '2026-11-01', end: '2026-11-30', by: 'category', category: undefined, subitem: undefined }])
    pickDate(w, 'ec-end').vm.$emit('update:modelValue', '2026-10-01'); await nextTick(); await nextTick()
    expect(T(w, 'ec-err').text()).toBe('结束日期不能早于开始日期')
    vi.advanceTimersByTime(1000); await nextTick()
    expect(bds().length).toBe(n + 1)
  })

  test('数据多久前：停 6 分钟变黄，点一下两个接口都重取；按早的那个标', async () => {
    const T0 = Date.parse('2026-12-18T02:00:00Z'), iso = (ago) => new Date(T0 - ago * 1000).toISOString()
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] }); vi.setSystemTime(T0)
    try {
      let bdAt = iso(50), trAt = iso(0)
      ctl.bd = async (q) => ({ ...mockEnergyBreakdown(q, { on: true, kase: '' }), computed_at: bdAt })
      ctl.tr = async (q) => ({ ...mockEnergyTrend(q, { on: true, kase: '' }), computed_at: trAt })
      const w = await mountEnergy(), b = () => [T(w, 'fresh').text().replace(/^更新于 /, ''), T(w, 'fresh').attributes('data-state')]
      expect(b()).toEqual(['50 秒前', 'ok'])
      vi.advanceTimersByTime(360e3); await nextTick()
      expect(b()).toEqual(['6 分钟前', 'late'])
      const n = ctl.calls.length
      bdAt = trAt = iso(-360); await T(w, 'fresh').trigger('click'); await settle()
      expect(ctl.calls.slice(n).map((c) => c[0]).sort()).toEqual(['bd', 'tr'])
      expect(b()).toEqual(['0 秒前', 'ok'])
    } finally { vi.useRealTimers() }
  })

  test('重取时两个接口都失败：角标留着当重试入口，点了恢复', async () => {
    const w = await mountEnergy(), bd = ctl.bd, tr = ctl.tr
    ctl.bd = ctl.tr = async () => { throw new Error('断网') }
    await T(w, 'er-7d').trigger('click'); await settle()
    expect(T(w, 'fresh').text()).toBe('重新加载')
    ctl.bd = ctl.tr = () => new Promise(() => {}); T(w, 'fresh').element.focus(); await T(w, 'fresh').trigger('click'); await settle()   // 请求还没回来：按钮还在，焦点不丢
    expect(T(w, 'fresh').exists()).toBe(true); expect(document.activeElement).toBe(T(w, 'fresh').element); expect(T(w, 'fresh').element.disabled).toBe(false)   // 禁用的按钮在真浏览器里会丢焦点，jsdom 不会
    ctl.bd = ctl.tr = async () => { throw new Error('断网') }; await T(w, 'er-today').trigger('click'); await settle()
    ctl.bd = async (q) => ({ ...mockEnergyBreakdown(q, { on: true, kase: '' }), computed_at: new Date().toISOString() }); ctl.tr = async (q) => mockEnergyTrend(q, { on: true, kase: '' })
    await T(w, 'fresh').trigger('click'); await settle()
    expect(T(w, 'fresh').text()).toMatch(/^更新于 /); ctl.bd = bd; ctl.tr = tr
  })

  test('首次加载、两个接口都没回来：角标不提前冒出来', async () => {
    ctl.bd = ctl.tr = () => new Promise(() => {}); const w = await mountEnergy(); expect(T(w, 'fresh').exists()).toBe(false)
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
    ctl.bd = () => Promise.reject(Object.assign(new Error('HTTP 404'), { status: 404, code: 'feature_disabled', detail: '用能分析未开启' }))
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
