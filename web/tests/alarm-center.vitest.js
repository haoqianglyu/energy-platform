// 告警中心列表 + 顶栏未处理数（二期第 18 段 PR-H，方案 s18-design §3.1 自动 1–6）：
// 真 vue-router（内存历史）+ 真 useServerList + 真 ListPager，只 mock 接口。写法照 alarms-page.vitest.js。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({ alarms: null, alarmCounts: null }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: { ...m.api, alarms: (...a) => api.alarms(...a), alarmCounts: (...a) => api.alarmCounts(...a), stations: async () => [{ id: 3, code: 'st-3', name: '三号站' }] } }
})
import { me } from '../src/admin/me.js'
import { counts, loadAlarmCounts, refreshAlarmCounts } from '../src/admin/alarmCounts.js'
import Alarms from '../src/admin/views/Alarms.vue'
import AlarmBell from '../src/admin/components/AlarmBell.vue'

const row = (id, x = {}) => ({ id: String(id), station_id: 3, station_name: '三号站', station_code: 'st-3', rule: 'pressure_low', rule_name: '压力低', subject: 'pt-1', severity: 'warning',
  title: `告警 ${id}`, desc: '压力低于 0.1 MPa', value: null, threshold: null, started_at: new Date(Date.UTC(2026, 10, 27, 4) - id * 3600e3).toISOString(), ended_at: null, active: true,
  duration_s: 900, acked: false, acked_at: null, acked_by: null, rule_text: '', can_ack: true, agent_id: null, closed: false, closed_at: null, closed_by: null, close_reason: null,
  close_note: null, assignee: null, device_id: null, suppressed: false, in_maintenance: false, repeat_count: 0, prev_alarm_id: null, source: 'platform', can_write: true, ...x })
const ROWS = [
  row(1, { in_maintenance: true }),
  row(2, { suppressed: true }),
  row(3, { assignee: { id: null, login: '刻度云平台运维', display_name: '刻度云平台运维' }, acked: true, acked_by: '刻度云平台运维' }),
  row(4, { assignee: { id: 7, login: 'east', display_name: '王海东' }, assignee_lost: true }),
  ...Array.from({ length: 30 }, (_, i) => row(10 + i)),
]
const COUNTS = { open: 31, active: 12, unacked: 9, critical: 2, mine: 3 }
function fakeAlarms(p) {
  const size = Number(p.page_size || 20), from = p.cursor ? Number(p.cursor) : 0
  return { items: ROWS.slice(from, from + size), page_size: size, next_cursor: from + size < ROWS.length ? String(from + size) : null, ...(p.with_total ? { total: ROWS.length, total_capped: false } : {}) }
}
const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const calls = () => api.alarms.mock.calls.map((c) => c[0])
const mounted = []
async function setup(url, role = 'platform_admin') {
  me.value = { ...fixtureMe(role), username: 'admin' }
  await refreshAlarmCounts()
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/alarms', component: Alarms }, { path: '/other', component: { render: () => h(AlarmBell) } }] })
  router.push(url); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })
  mounted.push(w); await settle()
  return { w, router, q: () => router.currentRoute.value.query }
}
beforeEach(() => {
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  api.alarms = vi.fn(async (p) => fakeAlarms(p))
  api.alarmCounts = vi.fn(async () => ({ ...COUNTS }))
})
afterEach(() => { while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = ''; counts.value = null })

describe('告警中心 · 页签和请求', () => {
  test('1：六个页签各自发出的请求参数照 §1.3 的表；请求里不带 tab', async () => {
    const { w } = await setup('/alarms')
    const STATUS = ['closed', 'suppressed', 'cond', 'acked', 'assignee_id']
    const pick = (p) => Object.fromEntries(Object.entries(p).filter(([k]) => STATUS.includes(k)))
    expect(pick(calls()[0])).toEqual({ closed: '0', suppressed: '0' })
    const want = { active: { closed: '0', suppressed: '0', cond: 'active' }, unacked: { closed: '0', suppressed: '0', acked: '0' }, mine: { closed: '0', suppressed: '0', assignee_id: 'me' },
      suppressed: { closed: '0', suppressed: '1' }, all: {}, open: { closed: '0', suppressed: '0' } }
    for (const [k, v] of Object.entries(want)) {
      await w.get(`[data-testid="alarm-tab-${k}"]`).trigger('click'); await settle()
      expect(pick(calls().at(-1)), k).toEqual(v)
      expect(calls().at(-1)).not.toHaveProperty('tab')
      expect(calls().at(-1)).toMatchObject({ page_size: 20, with_total: 1 })
    }
  })

  test('2：页签上的数 = 计数接口的五个数；选了项目或级别后隐藏', async () => {
    const { w, router } = await setup('/alarms')
    for (const k of ['open', 'active', 'unacked', 'mine']) expect(w.get(`[data-testid="alarm-tab-n-${k}"]`).text()).toBe(String(COUNTS[k]))
    expect(w.find('[data-testid="alarm-tab-n-suppressed"]').exists()).toBe(false)
    expect(w.find('[data-testid="alarm-tab-n-all"]').exists()).toBe(false)
    await router.replace('/alarms?station_id=3'); await settle()
    expect(calls().at(-1)).toMatchObject({ station_id: '3' })
    expect(w.findAll('[data-testid^="alarm-tab-n-"]').length).toBe(0)
    await router.replace('/alarms?severity=critical'); await settle()
    expect(w.findAll('[data-testid^="alarm-tab-n-"]').length).toBe(0)
    await router.replace('/alarms?q=pt'); await settle()
    expect(calls().at(-1)).toMatchObject({ q: 'pt' })
    expect(w.findAll('[data-testid^="alarm-tab-n-"]').length).toBe(0)
    await router.replace('/alarms?severity=critical'); await settle()
    expect(w.text()).toContain('共 34 条')
    await w.get('[data-testid="alarm-reset"]').trigger('click'); await settle()
    expect(w.findAll('[data-testid^="alarm-tab-n-"]').length).toBe(4)
  })

  test('2：筛选后只有一页（分页条不出）时，总数写在列表下面；没有筛选时不写', async () => {
    api.alarms = vi.fn(async (p) => ({ items: ROWS.slice(0, 3), page_size: 20, next_cursor: null, ...(p.with_total ? { total: 3, total_capped: false } : {}) }))
    const { w, router } = await setup('/alarms')
    expect(w.find('[data-testid="list-pager"]').exists()).toBe(false)
    expect(w.find('[data-testid="alarm-total"]').exists()).toBe(false)
    await router.replace('/alarms?station_id=3&severity=warning'); await settle()
    expect(w.get('[data-testid="alarm-total"]').text()).toBe('共 3 条')
    expect(w.findAll('[data-testid^="alarm-tab-n-"]').length).toBe(0)
  })

  test('3：从 ?tab=mine&station_id=3&severity=critical 进来，第一次请求就带对应参数；回到默认页签不写进地址栏', async () => {
    const { w, q } = await setup('/alarms?tab=mine&station_id=3&severity=critical')
    expect(calls()[0]).toMatchObject({ closed: '0', suppressed: '0', assignee_id: 'me', station_id: '3', severity: 'critical' })
    expect(w.get('[data-testid="alarm-tab-mine"]').attributes('aria-selected')).toBe('true')
    await w.get('[data-testid="alarm-tab-open"]').trigger('click'); await settle()
    expect(q()).toEqual({ station_id: '3', severity: 'critical' })
    expect(calls().at(-1)).not.toHaveProperty('assignee_id')
  })

  test('游标翻页：下一页带 cursor；默认排序不带 sort（后端 active）', async () => {
    const { w } = await setup('/alarms')
    expect(calls()[0]).not.toHaveProperty('sort')
    await w.get('[data-testid="pager-next"]').trigger('click'); await settle()
    expect(calls().at(-1).cursor).toBe('20')
  })
})

describe('告警中心 · 行和角色', () => {
  test('5：巡查员没有「我负责的」页签，页面里没有带 data-write 的元素；带 ?tab=mine 进来按「未处理」请求', async () => {
    const { w } = await setup('/alarms?tab=mine', 'viewer')
    expect(w.find('[data-testid="alarm-tab-mine"]').exists()).toBe(false)
    expect(w.findAll('[data-testid^="alarm-tab-"]').filter((x) => !x.attributes('data-testid').startsWith('alarm-tab-n-')).length).toBe(5)
    expect(document.querySelectorAll('[data-write]').length).toBe(0)
    expect(calls()[0]).not.toHaveProperty('assignee_id')
    expect(w.get('[data-testid="alarm-tab-open"]').attributes('aria-selected')).toBe('true')
  })

  test('有写能力的角色列表里也没有写控件（处置在详情里）', async () => {
    await setup('/alarms')
    expect(document.querySelectorAll('[data-write]').length).toBe(0)
    expect([...document.querySelectorAll('[data-testid="alarm-row-1"] button')].length).toBe(0)
  })

  test('6：in_maintenance 的行有「维护中」并变灰；suppressed 的行有「窗口内触发」', async () => {
    const { w } = await setup('/alarms')
    const r1 = w.get('[data-testid="alarm-row-1"]'), r2 = w.get('[data-testid="alarm-row-2"]')
    expect(r1.get('[data-testid="mark-maint"]').text()).toBe('维护中')
    expect(r1.classes()).toContain('opacity-60')
    expect(r2.get('[data-testid="mark-suppressed"]').text()).toBe('窗口内触发')
    expect(r2.classes()).not.toContain('opacity-60')
    expect(w.get('[data-testid="alarm-card-1"]').classes()).toContain('opacity-60')
  })

  test('后端遮过的负责人（id 为 null）照常显示；assignee_lost 标「已不在本项目」', async () => {
    const { w } = await setup('/alarms')
    const r3 = w.get('[data-testid="alarm-row-3"]'), r4 = w.get('[data-testid="alarm-row-4"]')
    expect(r3.text()).toContain('刻度云平台运维')
    expect(r3.text()).not.toContain('null')
    expect(r4.get('[data-testid="assignee-lost"]').text()).toBe('已不在本项目')
    expect(w.get('[data-testid="alarm-row-10"]').find('[data-testid="assignee-lost"]').exists()).toBe(false)
  })
})

describe('顶栏未处理数', () => {
  async function bell(c, role = 'platform_admin') {
    api.alarmCounts = typeof c === 'function' ? vi.fn(c) : vi.fn(async () => c)
    const r = await setup('/other', role)
    return { ...r, b: r.w.find('[data-testid="alarm-bell"]'), badge: r.w.find('[data-testid="alarm-bell-badge"]') }
  }
  test('4：open = 0 没有角标；7 显示 7（中性色）；120 显示 99+；critical > 0 是严重色；aria-label 写全', async () => {
    let x = await bell({ open: 0, active: 0, unacked: 0, critical: 0, mine: 0 })
    expect(x.b.exists()).toBe(true)
    expect(x.badge.exists()).toBe(false)
    expect(x.b.attributes('aria-label')).toBe('未处理告警 0 条')
    x.w.unmount(); mounted.pop()
    x = await bell({ open: 7, active: 1, unacked: 1, critical: 0, mine: 0 })
    expect(x.badge.text()).toBe('7')
    expect(x.badge.attributes('data-ac')).toBe('none')
    x.w.unmount(); mounted.pop()
    x = await bell({ open: 120, active: 1, unacked: 1, critical: 1, mine: 0 })
    expect(x.badge.text()).toBe('99+')
    expect(x.badge.attributes('data-ac')).toBe('destructive')
    expect(x.b.attributes('aria-label')).toBe('未处理告警 120 条，其中严重 1 条')
  })
  test('4：点了去 /alarms', async () => {
    const { b, router } = await bell(COUNTS)
    expect(b.attributes('href')).toBe('/alarms')
    await b.trigger('click'); await settle()
    expect(router.currentRoute.value.path).toBe('/alarms')
  })
  test('4：没有 alarms 能力不渲染，也不发计数请求', async () => {
    me.value = { ...fixtureMe('viewer'), caps: { ...fixtureMe('viewer').caps, alarms: { access: 'none', scope: null } } }
    await loadAlarmCounts()
    expect(api.alarmCounts).not.toHaveBeenCalled()
    expect(counts.value).toBe(null)
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: { render: () => h(AlarmBell) } }] })
    router.push('/'); await router.isReady()
    const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] } })
    mounted.push(w); await settle()
    expect(w.find('[data-testid="alarm-bell"]').exists()).toBe(false)
  })
  test('4：计数接口失败不出角标、不抛到页面（轮询用的 loadAlarmCounts 抛错以便退避）', async () => {
    counts.value = { ...COUNTS }
    const { b, badge } = await bell(async () => { throw new Error('HTTP 500') })
    expect(counts.value).toBe(null)
    expect(b.exists()).toBe(true)
    expect(badge.exists()).toBe(false)
    await expect(loadAlarmCounts()).rejects.toThrow('HTTP 500')
  })
  test('只认最后一次请求：先发的慢请求后回来不覆盖', async () => {
    me.value = { ...fixtureMe('platform_admin'), username: 'admin' }
    let slow
    api.alarmCounts = vi.fn().mockImplementationOnce(() => new Promise((r) => { slow = r })).mockImplementationOnce(async () => ({ ...COUNTS, open: 5 }))
    const a = refreshAlarmCounts(), b = refreshAlarmCounts()
    await b
    slow({ ...COUNTS, open: 99 }); await a
    expect(counts.value.open).toBe(5)
  })
})
