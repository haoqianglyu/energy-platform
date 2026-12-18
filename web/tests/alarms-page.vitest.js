// 告警页（Alarms.vue）真实挂载：真 vue-router（内存历史）+ 真 useServerList + 真 ListPager，只 mock 接口。
// 复现 P2 两个 bug：A 翻页 / 跳日期 / 切状态不发请求、地址栏不变；B ?id=42 打开后被站点初始化改成 id=1
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'

const api = vi.hoisted(() => ({ getAlarms: null, getAlarm: null, ackAlarms: null }))
vi.mock('../src/api/client.js', async (orig) => {
  const m = await orig()
  return { ...m, getAlarms: (...a) => api.getAlarms(...a), getAlarm: (...a) => api.getAlarm(...a), ackAlarms: (...a) => api.ackAlarms(...a), getStations: async () => ({ stations: [{ id: 7, name: '一号站', path: ['x', '一号站'] }], default_station_id: 7 }) }
})
import { stationId, stations } from '../src/store.js'
import { user } from '../src/auth.js'
import { adminUrl } from '../src/admin/links.js'
import Alarms from '../src/views/Alarms.vue'
import DatePicker from '@/components/form/DatePicker.vue'
const pickDate = (w, id) => w.findAllComponents(DatePicker).find((c) => c.vm.$attrs['data-testid'] === id)   // 自研日期选择（不再是原生 type=date）

const ROWS = Array.from({ length: 50 }, (_, i) => ({ id: i + 1, title: `告警 ${i + 1}`, severity: 'warning', started_at: new Date(Date.UTC(2026, 10, 15, 12) - i * 3600e3).toISOString(), active: false, acked: false, can_ack: true, duration_s: 600, station_name: '一号站', ended_at: new Date(Date.UTC(2026, 10, 15, 13) - i * 3600e3).toISOString() }))
function fakeAlarms(p) {
  const size = Number(p.page_size || 20), from = p.cursor ? Number(p.cursor) : 0
  const items = ROWS.slice(from, from + size)
  return { items, next_cursor: from + size < ROWS.length ? String(from + size) : null, ...(p.cursor ? {} : { total: ROWS.length }), counts: { active_by_severity: { critical: 0, warning: 0, info: 0 }, ended_unacked: 0 }, stations: [] }
}

async function setup(url, { stationLater = true } = {}) {
  stationId.value = stationLater ? null : 7
  stations.value = { stations: [{ id: 7, name: '一号站', path: ['x', '一号站'] }], default_station_id: 7 }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/alarms', component: Alarms }] })
  const replace = vi.spyOn(router, 'replace')
  router.push(url)
  await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })
  mounted.push(w)
  await flushPromises()
  if (stationLater) { stationId.value = 7; await flushPromises() }   // 和 store.loadStations 一样：页面挂载后站点才就绪
  await flushPromises()
  return { w, router, replace, q: () => router.currentRoute.value.query }
}
const calls = () => api.getAlarms.mock.calls.map((c) => c[0]).filter((p) => p.page_size !== 1)   // 去掉「有新告警」基准查询
const settle = async () => { for (let i = 0; i < 5; i++) { await flushPromises(); await nextTick() } }

beforeEach(() => {
  window.matchMedia = (q) => ({ matches: /min-width: 1101px/.test(q), media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  api.getAlarms = vi.fn(async (p) => fakeAlarms(p))
  api.getAlarm = vi.fn(async (id) => ({ ...(ROWS[Number(id) - 1] || ROWS[0]), id: Number(id) }))
  api.ackAlarms = vi.fn(async () => ({}))
})
const mounted = []
afterEach(() => { while (mounted.length) { try { mounted.pop().unmount() } catch { /* 已卸载 */ } } document.body.innerHTML = '' })

describe('告警页 · 地址栏与请求', () => {
  test('B：?id=42 打开，站点初始化后仍是 id=42，不被改成第一条', async () => {
    const { q, w } = await setup('/alarms?id=42')
    await settle()
    expect(q().id).toBe('42')
    expect(api.getAlarm).toHaveBeenLastCalledWith('42')
    w.unmount()
  })

  test('A：点下一页发带 cursor 的请求；上一页 / 首页回到第一页', async () => {
    const { w } = await setup('/alarms?status=history')
    const n0 = calls().length
    await w.get('[data-testid="pager-next"]').trigger('click')
    await settle()
    expect(calls().length).toBe(n0 + 1)
    expect(calls().at(-1).cursor).toBe('20')
    expect(w.text()).toContain('告警 21')
    await w.get('[data-testid="pager-next"]').trigger('click')
    await settle()
    expect(calls().at(-1).cursor).toBe('40')
    await w.get('[data-testid="pager-prev"]').trigger('click')
    await settle()
    expect(calls().at(-1).cursor).toBe('20')
    w.unmount()
  })

  test('A：跳到日期 → 请求带 anchor、地址栏写 anchor + sort', async () => {
    const { w, q } = await setup('/alarms?status=history')
    pickDate(w, 'pager-date').vm.$emit('update:modelValue', '2026-11-14')
    await settle()
    expect(calls().at(-1)).toMatchObject({ anchor: '2026-11-14', sort: '-started_at' })
    expect(q()).toMatchObject({ anchor: '2026-11-14', sort: '-started_at', status: 'history' })
    w.unmount()
  })

  test('A：切「全部」→ 请求 status=all、地址栏 status=all；选中行写 ?id= 不覆盖列表参数', async () => {
    const { w, q } = await setup('/alarms')
    const btn = w.findAll('button[aria-pressed]').find((b) => b.text() === '全部')
    await btn.trigger('click')
    await settle()
    expect(calls().at(-1).status).toBe('all')
    expect(q().status).toBe('all')
    expect(q().id).toBeUndefined()   // 宽屏自动选第一条，但不写 ?id=（只在用户选择时写）
    // 再翻一页、再切回「历史」：每一步都要发请求
    await w.get('[data-testid="pager-next"]').trigger('click'); await settle()
    expect(calls().at(-1).cursor).toBe('20')
    await w.findAll('button[aria-pressed]').find((b) => b.text() === '历史').trigger('click'); await settle()
    expect(calls().at(-1)).toMatchObject({ status: 'history' })
    expect(calls().at(-1).cursor).toBeUndefined()
    expect(q().status).toBe('history')
    w.unmount()
  })
})

describe('告警页 · 详情缺时间字段', () => {
  test('A 根因：详情没有 ended_at / acked_at 时不抛渲染错误，翻页照常发请求', async () => {
    api.getAlarm = vi.fn(async (id) => ({ ...ROWS[0], id: Number(id), ended_at: null, acked: true, acked_at: null }))
    const errs = []
    const { w } = await setup('/alarms?status=history')
    w.vm.$.appContext.config.errorHandler = (e) => errs.push(e)
    await w.get('[data-testid="pager-next"]').trigger('click')
    await settle()
    expect(calls().at(-1).cursor).toBe('20')
    expect(w.text()).toContain('告警 21')
    expect(errs).toEqual([])
  })

  test('自动选中第一条不写 ?id=；点击那一行（selId 不变）和点别的行都写 ?id=', async () => {
    const { w, q } = await setup('/alarms')
    await settle()
    expect(api.getAlarm).toHaveBeenCalledWith(1)
    expect(q().id).toBeUndefined()
    await w.get('[data-alarm-rows] [data-row-id="1"]').trigger('click'); await settle()
    expect(q().id).toBe('1')
    await w.get('[data-alarm-rows] [data-row-id="3"]').trigger('click'); await settle()
    expect(q().id).toBe('3')
    w.unmount()
  })
})

// 二期第 18 段 PR-I（方案 §1.7 / §3.2 第 8 条）：看板告警详情里去管理平台的外链
describe('告警页 · 去管理平台', () => {
  const SC = (role) => [{ role, role_name: role, label: '刻度云实验室 / 实验台空压站' }]
  afterEach(() => { user.value = null; vi.unstubAllEnvs() })
  const link = () => document.querySelector('[data-testid="alarm-admin-link"]')

  test('能确认的人看到「去管理平台处理」，链接是 adminUrl(\'/alarms/<id>\')', async () => {
    user.value = { username: 'east', scopes: SC('operator') }
    const { w } = await setup('/alarms?id=12', { stationLater: false }); await settle()
    expect(link().textContent.trim()).toBe('去管理平台处理')
    expect(link().getAttribute('href')).toBe(adminUrl('/alarms/12'))
    expect(link().getAttribute('href')).toBe('/admin.html#/alarms/12')   // vitest 是开发模式
    expect(link().getAttribute('target')).toBe('_blank')
    w.unmount()
  })

  test('巡查员（can_ack = false）看到「在管理平台查看」', async () => {
    user.value = { username: 'viewer', scopes: SC('viewer') }
    api.getAlarm = vi.fn(async (id) => ({ ...ROWS[0], id: Number(id), can_ack: false }))
    const { w } = await setup('/alarms?id=5', { stationLater: false }); await settle()
    expect(link().textContent.trim()).toBe('在管理平台查看')
    expect(link().getAttribute('href')).toBe('/admin.html#/alarms/5')
    w.unmount()
  })

  test('没有任何有效授权（scopes 为空）的人不出', async () => {
    user.value = { username: 'nobody', scopes: [] }
    const { w } = await setup('/alarms?id=12', { stationLater: false }); await settle()
    expect(w.text()).toContain('确认告警')   // 详情已经渲染出来了
    expect(link()).toBeNull()
    w.unmount()
  })

  test('adminUrl：本地是 /admin.html#<path>，线上是 /go/admin<path>（由 Caddy 带到管理子域）', () => {
    vi.stubEnv('DEV', true)
    expect(adminUrl('/alarms/12')).toBe('/admin.html#/alarms/12')
    expect(adminUrl('alarms/12?x=1')).toBe('/admin.html#/alarms/12?x=1')
    vi.stubEnv('DEV', false)
    expect(adminUrl('/alarms/12')).toBe('/go/admin/alarms/12')
    expect(adminUrl('alarms/12?x=1')).toBe('/go/admin/alarms/12?x=1')
  })
})

describe('告警页 · 顶部计数（99zi：一次性事件未确认算待处理，不算进行中）', () => {
  const withCounts = (c) => { api.getAlarms = vi.fn(async (p) => { const r = fakeAlarms(p); return { ...r, counts: { ...r.counts, unacked: 3, today: 1, ...c } } }) }
  test('待处理 ≠ 进行中：「进行中 1 · 待处理 2」', async () => {
    withCounts({ active: 1, pending: 2 })
    const { w } = await setup('/alarms')
    await settle()
    expect(w.text()).toContain('进行中 1 · 待处理 2 · 未确认 3')
  })
  test('待处理 = 进行中：只显示「进行中 N」', async () => {
    withCounts({ active: 2, pending: 2 })
    const { w } = await setup('/alarms')
    await settle()
    expect(w.text()).toContain('进行中 2 · 未确认 3')
    expect(w.find('[data-testid="head-pending"]').exists()).toBe(false)
  })
  test('「当前」页签级别旁的数字 = 当前列表按级别的条数（含未确认事件，用 pending_by_severity）', async () => {
    withCounts({ active: 0, pending: 1, active_by_severity: { critical: 0, warning: 0, info: 0 }, pending_by_severity: { critical: 0, warning: 1, info: 0 } })
    const { w } = await setup('/alarms')
    await settle()
    expect(w.get('[data-testid="sev-count-warning"]').text()).toBe('1')
    expect(w.get('[data-testid="sev-count-critical"]').text()).toBe('0')
  })
})
