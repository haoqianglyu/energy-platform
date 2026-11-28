// 维护窗口与告警屏蔽（二期第 18 段 PR-K，方案 s18-design §3.4 自动 1–9；第 4 条「到明早 8 点」的纯函数在 admin-maintenance.test.mjs）。
// 真 vue-router（内存历史）+ 真 useServerList + 真 ListPager / ui/dialog / dropdown-menu / Combobox，只 mock 接口。写法照 alarm-actions.vitest.js。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'
import { ApiError } from '../src/admin/api.js'

const { api, FAKE } = vi.hoisted(() => ({ api: {}, FAKE: ['alarms', 'alarm', 'alarmCounts', 'maintenanceWindows', 'createWindow', 'endWindow', 'devices'] }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: { ...m.api, ...Object.fromEntries(FAKE.map((k) => [k, (...a) => api[k](...a)])), stations: async () => [{ id: 3, code: 'st-3', name: '三号站' }, { id: 4, code: 'st-4', name: '四号站' }] } }
})
import { me } from '../src/admin/me.js'
import { counts, refreshAlarmCounts } from '../src/admin/alarmCounts.js'
import Alarms from '../src/admin/views/Alarms.vue'
import AlarmDetail from '../src/admin/views/AlarmDetail.vue'
import Maintenance from '../src/admin/views/Maintenance.vue'
// 说明文案按方案 §1.6 原文独立写在测试里，不从实现导入（评审第 1 轮 Codex 必须修 1：页面和测试共用常量时，改错文案测试照样过）
const WHOLE = '这条告警没有关联设备，屏蔽的是整个项目的所有告警。'
const STAYS = '屏蔽期间新触发的告警不计入未处理。这一条已经在触发，仍然留在未处理里，标『维护中』。'
const END_TEXT = '结束后，这个项目上仍在触发的告警重新计入未处理。'
const words = (el) => el.textContent.replace(/\s+/g, '')

const T = (h, m = 0) => new Date(Date.UTC(2026, 10, 27, h - 8, m)).toISOString()
const OFFSET = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+08:00$/
const row = (id, x = {}) => ({ id: String(id), station_id: 3, station_name: '三号站', station_code: 'st-3', rule: 'pressure_low', rule_name: '出口压力低', subject: 'pt-1', severity: 'warning',
  title: `告警 ${id}`, desc: '压力低', value: 0.06, threshold: 0.1, started_at: T(9), ended_at: null, active: true, duration_s: 3600, acked: false, acked_at: null, acked_by: null,
  rule_text: '', can_ack: true, agent_id: null, closed: false, closed_at: null, closed_by: null, close_reason: null, close_note: null,
  assignee: null, assignee_lost: false, device_id: 31, suppressed: false, in_maintenance: false, repeat_count: 0, prev_alarm_id: null, source: 'platform', can_write: true, ...x })
const win = (id, x = {}) => ({ id, station_id: 3, station_code: 'st-3', station_name: '三号站', device_id: null, device_code: null, starts_at: T(8), ends_at: T(20), planned_ends_at: T(20),
  reason: `窗口 ${id}`, source_alarm_id: null, created_by_login: 'admin', created_at: T(8), ended_by_login: null, ended_early_at: null, state: 'active', can_write: true, ...x })
let DB, WINS
const detail = (id) => ({ ...DB[id], events: [], events_truncated: false, windows: WINS.filter((w) => w.state === 'active' && w._alarm === id).map(({ _alarm, ...w }) => w), prev: null, next: null })
const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.querySelector(s)
const $$ = (s) => [...document.querySelectorAll(s)]
const shown = (s) => { const el = $(s); return !!el && el.getAttribute('data-state') !== 'closed' }
const n = (k) => api[k].mock.calls.length
const mounted = []
const ROUTES = [{ path: '/alarms', component: Alarms }, { path: '/alarms/:id(\\d+)', component: AlarmDetail }, { path: '/maintenance', component: Maintenance }]
async function setup(url, { role = 'platform_admin', username = 'admin', caps } = {}) {
  while (mounted.length) mounted.pop().unmount()   // 同一条用例里换角色 / 换页：先卸掉上一个
  document.body.innerHTML = ''
  const f = fixtureMe(role)
  me.value = { ...f, username, caps: { ...f.caps, ...caps } }
  await refreshAlarmCounts()
  const router = createRouter({ history: createMemoryHistory(), routes: ROUTES })
  router.push(url); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })
  mounted.push(w); await settle()
  return { w, router, q: () => router.currentRoute.value.query }
}
const click = async (s) => { const el = $(s); if (!el) throw new Error(`没有 ${s}`); el.click(); await settle() }
const type = async (s, v) => { const el = $(s); el.value = v; el.dispatchEvent(new Event('input', { bubbles: true })); await settle() }
// reka 的下拉：点触发按钮打开，点菜单项选中
async function menu(tid, key) {
  await click(`[data-testid=${tid}-btn]`)
  await click(`[data-testid=${tid}-${key}]`)
}
const anim = Element.prototype.animate
beforeEach(() => {
  Element.prototype.animate = undefined   // 弹窗动画：同 alarm-actions.vitest.js
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  DB = Object.fromEntries([row(4), row(5, { device_id: null, subject: '' }), row(6, { active: false, ended_at: T(10), closed: true, close_reason: 'fixed', closed_at: T(11) })].map((a) => [a.id, a]))
  WINS = [win(1), win(2, { device_id: 31, device_code: 'pt-1', source_alarm_id: 4, can_write: false }), win(3, { state: 'upcoming', starts_at: T(21), ends_at: T(23) }),
    win(9, { state: 'ended', ended_early_at: T(9), ended_by_login: 'admin' })]
  api.alarms = vi.fn(async (p) => { const items = Object.values(DB).filter((a) => !p.closed || String(Number(a.closed)) === p.closed); return { items, page_size: 20, next_cursor: null } })
  api.alarm = vi.fn(async (id) => detail(id))
  api.alarmCounts = vi.fn(async () => ({ open: 2, active: 2, unacked: 2, critical: 0, mine: 0 }))
  api.maintenanceWindows = vi.fn(async (p) => {
    const items = WINS.filter((w) => (!p.state || w.state === p.state) && (!p.station_id || String(w.station_id) === p.station_id)).map(({ _alarm, ...w }) => w)
    return { items, page: Number(p.page || 1), page_size: Number(p.page_size || 20), total: items.length }
  })
  api.devices = vi.fn(async () => ({ items: [{ id: 31, code: 'pt-1', name: '出口压力' }, { id: 32, code: 'c1', name: '1# 空压机' }], page: 1, page_size: 100, total: 2 }))
  api.createWindow = vi.fn(async (b) => {
    const w = win(50, { reason: b.reason, ends_at: b.ends_at, source_alarm_id: b.alarm_id ?? null, _alarm: b.alarm_id != null ? String(b.alarm_id) : null })
    WINS.push(w); if (b.alarm_id != null) DB[b.alarm_id].in_maintenance = true
    return w
  })
  api.endWindow = vi.fn(async (id) => { const w = WINS.find((x) => x.id === id); Object.assign(w, { state: 'ended', ended_early_at: T(12) }); return w })
})
afterEach(() => { while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = ''; counts.value = null; Element.prototype.animate = anim; vi.useRealTimers() })

describe('维护窗口页', () => {
  test('1：页签对应 state 参数（默认生效中，不写进地址栏）；项目筛选进请求', async () => {
    const { w, q } = await setup('/maintenance')
    expect(api.maintenanceWindows.mock.calls.at(-1)[0]).toMatchObject({ state: 'active', page: 1 })
    expect(q().tab).toBeUndefined()
    for (const [k, state] of [['upcoming', 'upcoming'], ['ended', 'ended'], ['all', undefined], ['active', 'active']]) {
      await w.get(`[data-testid=maint-tab-${k}]`).trigger('click'); await settle()
      expect(api.maintenanceWindows.mock.calls.at(-1)[0].state, k).toBe(state)
    }
    await click('[data-testid=facet-project]'); await click('[data-testid=opt-3]')
    expect(api.maintenanceWindows.mock.calls.at(-1)[0]).toMatchObject({ state: 'active', station_id: '3' })
    expect(q().station_id).toBe('3')
    const { w: w2 } = await setup('/maintenance?tab=ended&station_id=4')
    expect(api.maintenanceWindows.mock.calls.at(-1)[0]).toMatchObject({ state: 'ended', station_id: '4' })
    expect(w2.get('[data-testid=maint-tab-ended]').attributes('aria-selected')).toBe('true')
  })

  test('列：项目、范围（设备编号或「整个项目」）、原因、状态、来源告警链接', async () => {
    const { w } = await setup('/maintenance?tab=all')
    expect(w.get('[data-testid=maint-row-1]').text()).toContain('整个项目')
    expect(w.get('[data-testid=maint-row-2]').text()).toContain('pt-1')
    expect(w.get('[data-testid=maint-src-2]').attributes('href')).toBe('/alarms/4')
    expect(w.get('[data-testid=maint-row-3]').text()).toContain('未开始')
    expect(w.get('[data-testid=maint-row-9]').text()).toContain('已结束')
  })

  test('2：新建：ends_at 带 +08:00；原因为空不能提交；不选设备不带 device_id；写成功刷新列表当前页和顶栏', async () => {
    await setup('/maintenance')
    await click('[data-testid=maint-new]')
    expect(shown('[data-testid=maint-dialog]')).toBe(true)
    await click('[data-testid=maint-station]'); await click('[data-testid=opt-3]')
    await click('[data-testid=maint-quick-8h]')
    expect($('[data-testid=maint-save]').disabled).toBe(true)   // 原因为空
    await type('[data-testid=maint-reason]', '   ')
    expect($('[data-testid=maint-save]').disabled).toBe(true)
    await type('[data-testid=maint-reason]', ' 冷站检修 ')
    const [l0, c0] = [n('maintenanceWindows'), n('alarmCounts')]
    await click('[data-testid=maint-save]')
    const b = api.createWindow.mock.calls[0][0]
    expect(Object.keys(b).sort()).toEqual(['ends_at', 'reason', 'station_id'])
    expect(b).toMatchObject({ station_id: 3, reason: '冷站检修' })
    expect(b.ends_at).toMatch(OFFSET)
    expect(Math.abs(Date.parse(b.ends_at) - (Date.now() + 8 * 3600e3))).toBeLessThan(61e3)
    expect(n('maintenanceWindows')).toBe(l0 + 1)
    expect(n('alarmCounts')).toBe(c0 + 1)
    expect(shown('[data-testid=maint-dialog]')).toBe(false)
  })

  test('2：选了设备带 device_id（设备取自该项目的设备台账）', async () => {
    await setup('/maintenance')
    await click('[data-testid=maint-new]')
    expect($('[data-testid=maint-device]').disabled).toBe(true)   // 先选项目
    await click('[data-testid=maint-station]'); await click('[data-testid=opt-3]')
    expect(api.devices).toHaveBeenCalledWith({ station_id: '3', page_size: 100 })
    await click('[data-testid=maint-device]'); await click('[data-testid=opt-32]')
    await type('[data-testid=maint-reason]', '换滤芯')
    await click('[data-testid=maint-save]')
    expect(api.createWindow.mock.calls[0][0]).toMatchObject({ station_id: 3, device_id: 32 })
  })

  test('评审第 1 轮 Opus 建议 2：结束时间不晚于现在时提交按钮不可用，并有中文提示；弹窗开着时过了结束时间，点提交也不发', async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: Date.parse('2026-11-27T09:00:00+08:00') })
    await setup('/maintenance')
    await click('[data-testid=maint-new]')
    await click('[data-testid=maint-station]'); await click('[data-testid=opt-3]')
    await type('[data-testid=maint-reason]', '检修')
    expect($('[data-testid=maint-save]').disabled).toBe(false)   // 默认 2 小时后（11:00）
    expect($('[data-testid=maint-ends-past]')).toBeNull()
    const time = $('[data-testid=maint-ends] input[inputmode=numeric]')
    const setTime = async (v) => { time.value = v; time.dispatchEvent(new Event('input', { bubbles: true })); time.dispatchEvent(new Event('change', { bubbles: true })); await settle() }
    await setTime('08:30')
    expect($('[data-testid=maint-save]').disabled).toBe(true)
    expect($('[data-testid=maint-ends-past]').textContent).toBe('结束时间要晚于现在')
    await setTime('11:00')
    expect($('[data-testid=maint-save]').disabled).toBe(false)
    vi.setSystemTime(Date.parse('2026-11-27T11:05:00+08:00'))   // 弹窗开着过了 11:00
    await click('[data-testid=maint-save]')
    expect(api.createWindow).not.toHaveBeenCalled()
    expect($('[data-testid=maint-ends-past]')).not.toBeNull()
    await setTime('12:00')
    await click('[data-testid=maint-save]')
    expect(api.createWindow.mock.calls[0][0].ends_at).toBe('2026-11-27T12:00:00+08:00')
  })

  test('6：422 window_too_long 按 max_s 显示上限（运维员 24 小时），弹窗不关', async () => {
    api.createWindow = vi.fn(async () => { throw new ApiError(422, 'ends_at: window longer than your limit on this project (86400 s)', 'window_too_long', [{ loc: ['body', 'ends_at'], msg: 'x', type: 'window_too_long', max_s: 86400 }]) })
    await setup('/maintenance', { role: 'operator', username: 'east' })
    await click('[data-testid=maint-new]')
    await click('[data-testid=maint-station]'); await click('[data-testid=opt-3]')
    await type('[data-testid=maint-reason]', '长检修')
    await click('[data-testid=maint-save]')
    expect($('[data-testid=maint-error]').textContent).toBe('你在这个项目上最长可以开 24 小时')
    expect(shown('[data-testid=maint-dialog]')).toBe(true)
    // max_s 是多少就写多少（不是写死 24 小时）
    api.createWindow = vi.fn(async () => { throw new ApiError(422, 'x', 'window_too_long', [{ type: 'window_too_long', max_s: 7 * 86400 }]) })
    await click('[data-testid=maint-save]')
    expect($('[data-testid=maint-error]').textContent).toBe('你在这个项目上最长可以开 7 天')
  })

  test('7：提前结束：先确认（说明仍在触发的重新计入未处理），确认后才提交；成功刷新列表和顶栏', async () => {
    await setup('/maintenance')
    expect($('[data-testid=maint-end-2]')).toBeNull()   // 行的 can_write 为假
    // 手机卡片和桌面表格各有一个按钮，两个都要先确认
    const btns = $$('[data-testid=maint-end-1]')
    expect(btns.length).toBe(2)
    for (const el of btns) {
      el.click(); await settle()
      expect(api.endWindow).not.toHaveBeenCalled()
      expect(shown('[data-testid=end-dialog]')).toBe(true)
      expect($('[data-testid=end-dialog]').textContent).toContain(END_TEXT)
      await click('[data-testid=end-cancel]')
      expect(api.endWindow).not.toHaveBeenCalled()
    }
    await click('[data-testid=maint-end-1]')
    const [l0, c0] = [n('maintenanceWindows'), n('alarmCounts')]
    await click('[data-testid=end-ok]')
    expect(api.endWindow).toHaveBeenCalledWith(1)
    expect(n('maintenanceWindows')).toBe(l0 + 1)
    expect(n('alarmCounts')).toBe(c0 + 1)
    expect($('[data-testid=maint-row-1]')).toBeNull()   // 生效中页签里没了
  })

  test('7：409 window_ended → 关确认框、重取列表', async () => {
    api.endWindow = vi.fn(async (id) => { WINS.find((x) => x.id === id).state = 'ended'; throw new ApiError(409, 'maintenance window has already ended', 'window_ended') })
    await setup('/maintenance')
    await click('[data-testid=maint-end-1]')
    const l0 = n('maintenanceWindows')
    await click('[data-testid=end-ok]')
    expect(n('maintenanceWindows')).toBe(l0 + 1)
    expect(shown('[data-testid=end-dialog]')).toBe(false)
    expect($('[data-testid=maint-row-1]')).toBeNull()
  })

  test('8：没有 maintenance 写能力（巡查员）：没有「新建窗口」，行上没有「提前结束」，页面里没有 data-write', async () => {
    WINS.forEach((w) => { w.can_write = false })
    await setup('/maintenance?tab=all', { role: 'viewer', username: 'viewer' })
    expect($$('[data-testid^=maint-row-]').length).toBe(4)
    expect($('[data-testid=maint-new]')).toBeNull()
    expect($('[data-testid^=maint-end-]')).toBeNull()
    expect($$('[data-write]')).toEqual([])
  })

  test('已结束的行即使 can_write 为真也没有「提前结束」', async () => {
    await setup('/maintenance?tab=ended')
    expect($('[data-testid=maint-row-9]')).not.toBeNull()
    expect($('[data-testid=maint-end-9]')).toBeNull()
  })
})

describe('告警详情里的「屏蔽」', () => {
  test('3：屏蔽 2 小时：提交 { alarm_id, ends_at ≈ 现在 + 2 小时（带 +08:00）, reason }，不带 station_id / device_id', async () => {
    await setup('/alarms/4')
    await menu('shield', '2h')
    expect(shown('[data-testid=shield-dialog]')).toBe(true)
    expect($('[data-testid=shield-save]').disabled).toBe(true)
    await type('[data-testid=shield-reason]', ' 等厂家上门 ')
    await click('[data-testid=shield-save]')
    const b = api.createWindow.mock.calls[0][0]
    expect(Object.keys(b).sort()).toEqual(['alarm_id', 'ends_at', 'reason'])
    expect(b).toMatchObject({ alarm_id: 4, reason: '等厂家上门' })
    expect(b.ends_at).toMatch(OFFSET)
    expect(Math.abs(Date.parse(b.ends_at) - (Date.now() + 2 * 3600e3))).toBeLessThan(5e3)
  })

  test('3：8 小时 / 到明早 8 点（按北京时间）', async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: Date.parse('2026-11-27T23:30:00+08:00') })
    await setup('/alarms/4')
    await menu('shield', 'morning')
    await type('[data-testid=shield-reason]', '夜里不处理')
    await click('[data-testid=shield-save]')
    expect(api.createWindow.mock.calls[0][0].ends_at).toBe('2026-11-28T08:00:00+08:00')
    await menu('shield', '8h')
    await type('[data-testid=shield-reason]', '8 小时')
    await click('[data-testid=shield-save]')
    expect(api.createWindow.mock.calls[1][0].ends_at).toBe('2026-11-28T07:30:00+08:00')
  })

  test('评审第 1 轮 Opus 建议 1：结束时间在点提交那一刻再算（小窗开着时过了 8 点，不会提交已经过去的当天 08:00）', async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: Date.parse('2026-11-27T07:59:00+08:00') })
    await setup('/alarms/4')
    await menu('shield', 'morning')
    await type('[data-testid=shield-reason]', '等早班')
    vi.setSystemTime(Date.parse('2026-11-27T08:01:00+08:00'))
    await click('[data-testid=shield-save]')
    expect(api.createWindow.mock.calls[0][0].ends_at).toBe('2026-11-28T08:00:00+08:00')
    await menu('shield', '2h')
    await type('[data-testid=shield-reason]', '两小时')
    vi.setSystemTime(Date.parse('2026-11-27T08:31:00+08:00'))   // 小窗开了半小时
    await click('[data-testid=shield-save]')
    expect(api.createWindow.mock.calls[1][0].ends_at).toBe('2026-11-27T10:31:00+08:00')
  })

  test('5：没有设备的告警，小窗里有「整个项目」那句；始终有「仍留在未处理」那句', async () => {
    await setup('/alarms/5')
    await menu('shield', '2h')
    const d5 = words($('[data-testid=shield-dialog]'))
    expect(d5).toContain(WHOLE)
    expect(d5).toContain(STAYS)
    await click('[data-testid=shield-cancel]')
    await setup('/alarms/4')
    await menu('shield', '2h')
    const d4 = words($('[data-testid=shield-dialog]'))
    expect(d4).not.toContain('整个项目')   // 有设备：只屏蔽这台设备，不出「整个项目」那句
    expect(d4).toContain(STAYS)
  })

  test('6：屏蔽时 422 window_too_long 也按 max_s 显示', async () => {
    api.createWindow = vi.fn(async () => { throw new ApiError(422, 'x', 'window_too_long', [{ type: 'window_too_long', max_s: 86400 }]) })
    await setup('/alarms/4', { role: 'operator', username: 'east' })
    await menu('shield', '8h')
    await type('[data-testid=shield-reason]', 'x')
    await click('[data-testid=shield-save]')
    expect($('[data-testid=shield-error]').textContent).toBe('你在这个项目上最长可以开 24 小时')
  })

  test('9：屏蔽成功后详情的窗口栏有这条窗口，列表行有「维护中」并变灰，顶栏的数重取了一次', async () => {
    await setup('/alarms?open=4')
    expect($('[data-testid=alarm-window]')).toBeNull()
    expect($('[data-testid=alarm-row-4]').hasAttribute('data-maint')).toBe(false)
    await menu('shield', '2h')
    await type('[data-testid=shield-reason]', '等厂家')
    const c0 = n('alarmCounts'), l0 = n('alarms'), d0 = n('alarm')
    await click('[data-testid=shield-save]')
    expect(n('alarmCounts')).toBe(c0 + 1)
    expect(n('alarms')).toBe(l0 + 1)
    expect(n('alarm')).toBe(d0 + 1)
    expect($('[data-testid=alarm-window]').textContent).toContain('等厂家')
    const r = $('[data-testid=alarm-row-4]')
    expect(r.hasAttribute('data-maint')).toBe(true)
    expect(r.className).toContain('opacity-60')
    expect(r.querySelector('[data-testid=mark-maint]').textContent).toBe('维护中')
    expect(shown('[data-testid=shield-dialog]')).toBe(false)
  })

  test('触发中点「关闭」后的提示里带「屏蔽」按钮，选了一样走屏蔽小窗', async () => {
    await setup('/alarms/4')
    await click('[data-testid=act-close]')
    expect($('[data-testid=close-active-box] [data-testid=hint-shield-btn]')).not.toBeNull()
    await menu('hint-shield', '2h')
    await type('[data-testid=shield-reason]', '已知问题')
    await click('[data-testid=shield-save]')
    expect(api.createWindow.mock.calls[0][0]).toMatchObject({ alarm_id: 4, reason: '已知问题' })
  })

  test('自审建议 1：跨月的日期补零（12-01，不是 12-1）：屏蔽小窗的「到几点」、维护窗口页的起止时间', async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: Date.parse('2026-11-30T23:30:00+08:00') })
    WINS.push(win(11, { starts_at: '2026-12-01T00:00:00Z', ends_at: '2026-12-02T01:05:00Z' }))
    await setup('/maintenance')
    expect($('[data-testid=maint-row-11]').textContent).toContain('2026-12-01 08:00 – 2026-12-02 09:05')
    await setup('/alarms/4')
    await menu('shield', 'morning')
    expect($('[data-testid=shield-dialog]').textContent).toContain('到 12-01 08:00 自动恢复')
  })

  test('自审建议 4：窗口栏「提前结束」遇到 409 window_ended：关确认框、重取详情和顶栏', async () => {
    WINS.push(win(7, { _alarm: '4' }))
    api.endWindow = vi.fn(async (id) => { WINS.find((x) => x.id === id).state = 'ended'; throw new ApiError(409, 'maintenance window has already ended', 'window_ended') })
    await setup('/alarms/4')
    await click('[data-testid=window-end-7]')
    const [d0, c0] = [n('alarm'), n('alarmCounts')]
    await click('[data-testid=end-ok]')
    expect(n('alarm')).toBe(d0 + 1)
    expect(n('alarmCounts')).toBe(c0 + 1)
    expect(shown('[data-testid=end-dialog]')).toBe(false)
    expect($('[data-testid=alarm-window]')).toBeNull()
  })

  test('窗口栏的「提前结束」：can_write 才出；先确认再提交，成功后重取详情和顶栏', async () => {
    WINS.push(win(7, { _alarm: '4' }), win(8, { _alarm: '4', can_write: false }))
    await setup('/alarms/4')
    expect($('[data-testid=window-end-8]')).toBeNull()
    await click('[data-testid=window-end-7]')
    expect(api.endWindow).not.toHaveBeenCalled()
    expect($('[data-testid=end-dialog]').textContent).toContain(END_TEXT)
    const [d0, c0] = [n('alarm'), n('alarmCounts')]
    await click('[data-testid=end-ok]')
    expect(api.endWindow).toHaveBeenCalledWith(7)
    expect(n('alarm')).toBe(d0 + 1)
    expect(n('alarmCounts')).toBe(c0 + 1)
    expect($('[data-testid=window-end-7]')).toBeNull()
  })

  test('8：没有 maintenance 写能力：详情里没有「屏蔽」（告警中心可写也不出），提示里也没有；已关闭的告警不出', async () => {
    await setup('/alarms/4', { role: 'operator', username: 'east', caps: { maintenance: { access: 'ro', scope: 'station' } } })
    expect($('[data-testid=act-ack]')).not.toBeNull()   // 告警中心照样能写
    expect($('[data-testid=shield-btn]')).toBeNull()
    await click('[data-testid=act-close]')
    expect($('[data-testid=close-active-hint]')).not.toBeNull()
    expect($('[data-testid=hint-shield-btn]')).toBeNull()
    await setup('/alarms/4', { role: 'viewer', username: 'viewer' })
    expect($('[data-testid=shield-btn]')).toBeNull()
    await setup('/alarms/6')
    expect($('[data-testid=shield-btn]')).toBeNull()
  })
})
