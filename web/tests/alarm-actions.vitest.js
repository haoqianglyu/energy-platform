// 告警处置（二期第 18 段 PR-J，方案 s18-design §3.3 自动 1–6）：确认、指派、备注、关闭；can_write 为假时没有任何 data-write 元素。
// 真 vue-router（内存历史）+ 真 useServerList + 真 useListDrawer / ListDrawer / ui/dialog / Combobox，只 mock 接口。写法照 alarm-detail.vitest.js。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'
import { ApiError } from '../src/admin/api.js'

const { api, FAKE } = vi.hoisted(() => ({ api: {}, FAKE: ['alarms', 'alarm', 'alarmCounts', 'ackAlarm', 'alarmAssignees', 'assignAlarm', 'noteAlarm', 'closeAlarm'] }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: { ...m.api, ...Object.fromEntries(FAKE.map((k) => [k, (...a) => api[k](...a)])), stations: async () => [{ id: 3, code: 'st-3', name: '三号站' }] } }
})
import { me } from '../src/admin/me.js'
import { counts, refreshAlarmCounts } from '../src/admin/alarmCounts.js'
import Alarms from '../src/admin/views/Alarms.vue'
import AlarmDetail from '../src/admin/views/AlarmDetail.vue'
import { ACTIVE_HINT } from '../src/admin/alarms.js'

const WANG = { id: 7, login: 'east', display_name: '王海东' }
const CANDS = [{ id: 1, login: 'admin', display_name: '平台管理员', role: 'platform_admin' }, { id: 15, login: 'li.mgr', display_name: '李经理', role: 'site_manager' },
  { id: 102, login: 'lab-op2', display_name: '运维员乙', role: 'operator' }]
const T = (h, m = 0) => new Date(Date.UTC(2026, 10, 27, h - 8, m)).toISOString()
// 默认：已恢复、未确认、未关闭、未指派
const row = (id, x = {}) => ({ id: String(id), station_id: 3, station_name: '三号站', station_code: 'st-3', rule: 'pressure_low', rule_name: '出口压力低', subject: 'pt-1', severity: 'warning',
  title: `告警 ${id}`, desc: '压力低', value: 0.06, threshold: 0.1, started_at: T(9), ended_at: T(10), active: false, duration_s: 3600, acked: false, acked_at: null, acked_by: null,
  rule_text: '', can_ack: true, agent_id: null, closed: false, closed_at: null, closed_by: null, close_reason: null, close_note: null,
  assignee: null, assignee_lost: false, device_id: 31, suppressed: false, in_maintenance: false, repeat_count: 0, prev_alarm_id: null, source: 'platform', can_write: true, ...x })
let DB, EVENTS
const detail = (id) => ({ ...DB[id], events: EVENTS[id] || [{ id: 1, at: T(9), kind: 'triggered', actor_id: null, actor_login: '', detail: {} }], events_truncated: false, windows: [], prev: null, next: null })
const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.querySelector(s)
const $$ = (s) => [...document.querySelectorAll(s)]
// 弹窗关的时候有退场动画，节点会多留一会儿：按 data-state 判断
const shown = (s) => { const el = $(s); return !!el && el.getAttribute('data-state') !== 'closed' }
const n = (k) => api[k].mock.calls.length
const mounted = []
async function setup(url, { role = 'platform_admin', username = 'admin' } = {}) {
  me.value = { ...fixtureMe(role), username }
  await refreshAlarmCounts()
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/alarms', component: Alarms }, { path: '/alarms/:id(\\d+)', component: AlarmDetail }] })
  router.push(url); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })
  mounted.push(w); await settle()
  return { w, router, q: () => router.currentRoute.value.query }
}
const click = async (s) => { const el = $(s); if (!el) throw new Error(`没有 ${s}`); el.click(); await settle() }
const type = async (s, v) => { const el = $(s); el.value = v; el.dispatchEvent(new Event('input', { bubbles: true })); await settle() }
async function pick(value) { await click('[data-testid=assign-to]'); await click(`[data-testid=opt-${value}]`) }
const anim = Element.prototype.animate
beforeEach(() => {
  Element.prototype.animate = undefined   // 弹窗动画：happy-dom 的 Animation.cancel 会抛 AbortError，同 p6：让 motion 走 JS 动画
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  DB = Object.fromEntries([row(3), row(4, { active: true, ended_at: null }), row(5, { assignee: WANG, acked: true, acked_by: 'east', acked_at: T(9, 5) }),
    row(6, { closed: true, closed_at: T(11), closed_by: WANG, close_reason: 'fixed', acked: true, acked_by: 'east', acked_at: T(9, 5) }),
    row(8, { closed: true, closed_at: T(11), closed_by: WANG, close_reason: 'fixed' }),
    ...Array.from({ length: 24 }, (_, i) => row(100 + i, { started_at: T(8, 59 - i) }))].map((a) => [a.id, a]))
  EVENTS = {}
  api.alarms = vi.fn(async (p) => {
    const all = Object.values(DB).filter((a) => !p.closed || String(Number(a.closed)) === p.closed).filter((a) => !p.acked || String(Number(a.acked)) === p.acked)
    const size = Number(p.page_size || 20), from = p.cursor ? Number(p.cursor) : 0
    return { items: all.slice(from, from + size), page_size: size, next_cursor: from + size < all.length ? String(from + size) : null }
  })
  api.alarm = vi.fn(async (id) => detail(id))
  api.alarmCounts = vi.fn(async () => ({ open: 5, active: 1, unacked: 3, critical: 0, mine: 0 }))
  api.ackAlarm = vi.fn(async (id) => { Object.assign(DB[id], { acked: true, acked_by: 'admin', acked_at: T(12) }); return { id, acked: true, acked_at: T(12) } })
  api.alarmAssignees = vi.fn(async () => CANDS.map((c) => ({ ...c })))
  api.assignAlarm = vi.fn(async (id, to) => { DB[id].assignee = to == null ? null : (({ id, login, display_name }) => ({ id, login, display_name }))(CANDS.find((c) => c.id === to)); return DB[id] })
  api.noteAlarm = vi.fn(async (id, text) => { const ev = { id: 99, at: T(12), kind: 'note', actor_id: 1, actor_login: 'admin', detail: { text } }; EVENTS[id] = [...(detail(id).events), ev]; return ev })
  api.closeAlarm = vi.fn(async (id, reason, note) => { Object.assign(DB[id], { closed: true, close_reason: reason, close_note: note ?? null, closed_at: T(12), closed_by: { id: 1, login: 'admin', display_name: '平台管理员' } }); return DB[id] })
})
afterEach(() => { while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = ''; counts.value = null; Element.prototype.animate = anim })

describe('1：确认', () => {
  test('调确认接口，之后重取详情、刷新列表当前页（第 2 页的游标）和顶栏的数；这一条从「未确认」消失，抽屉不关', async () => {
    const { w, q } = await setup('/alarms?tab=unacked')
    await w.get('[data-testid=pager-next]').trigger('click'); await settle()   // 第 2 页
    const page2 = api.alarms.mock.calls.at(-1)[0]
    expect(page2.cursor).toBeTruthy()
    const row = w.findAll('[data-testid^=alarm-row-]')[0]
    const id = row.attributes('data-testid').replace('alarm-row-', '')
    await row.trigger('click'); await settle()
    const [d0, l0, c0] = [n('alarm'), n('alarms'), n('alarmCounts')]
    await click('[data-testid=act-ack]')
    expect(api.ackAlarm).toHaveBeenCalledWith(id)
    expect(n('alarm')).toBe(d0 + 1)
    expect(n('alarms')).toBe(l0 + 1)
    expect(api.alarms.mock.calls.at(-1)[0]).toEqual(page2)   // 当前页，不是回第一页
    expect(n('alarmCounts')).toBe(c0 + 1)
    expect($('[data-testid=act-ack]')).toBeNull()
    expect($('[data-testid=f-ack]').textContent).toContain('admin')
    expect(w.find(`[data-testid=alarm-row-${id}]`).exists()).toBe(false)
    expect(q().open).toBe(id)
    expect($('[data-testid=list-drawer]')).not.toBeNull()
  })

  test('完整页上确认：重取详情和顶栏的数（没有列表）', async () => {
    await setup('/alarms/3')
    const [d0, c0] = [n('alarm'), n('alarmCounts')]
    await click('[data-testid=act-ack]')
    expect(api.ackAlarm).toHaveBeenCalledWith('3')
    expect(n('alarm')).toBe(d0 + 1)
    expect(n('alarmCounts')).toBe(c0 + 1)
    expect(n('alarms')).toBe(0)
  })

  test('自审建议 1：确认请求还没回来就关了抽屉（操作区已卸载），回来后照样刷新列表当前页和顶栏', async () => {
    let done
    api.ackAlarm = vi.fn((id) => new Promise((ok) => { done = () => { Object.assign(DB[id], { acked: true }); ok({ id, acked: true, acked_at: T(12) }) } }))
    const { q } = await setup('/alarms?tab=unacked&open=3')
    $('[data-testid=act-ack]').click(); await settle()
    $('[data-testid=drawer-close]').click(); await settle()
    expect(q().open).toBeUndefined()
    expect($('[data-testid=alarm-actions]')).toBeNull()
    const [d0, l0, c0] = [n('alarm'), n('alarms'), n('alarmCounts')]
    done(); await settle()
    expect(n('alarms')).toBe(l0 + 1)
    expect(n('alarmCounts')).toBe(c0 + 1)
    expect(n('alarm')).toBe(d0)   // 抽屉关了，不再重取详情
  })

  test('自审建议 1：备注请求还没回来就换到列表里另一条，回来后照样刷新；正文是新的那条', async () => {
    let done
    api.noteAlarm = vi.fn(() => new Promise((ok) => { done = () => ok({ id: 99, at: T(12), kind: 'note', actor_id: 1, actor_login: 'admin', detail: { text: 'x' } }) }))
    const { w, q } = await setup('/alarms?tab=all&open=3')
    await type('[data-testid=note-text]', '已通知厂家')
    await click('[data-testid=note-save]')
    await w.get('[data-testid=alarm-row-5]').trigger('click'); await settle()
    expect(q().open).toBe('5')
    const [l0, c0] = [n('alarms'), n('alarmCounts')]
    done(); await settle()
    expect(n('alarms')).toBe(l0 + 1)
    expect(n('alarmCounts')).toBe(c0 + 1)
    expect($('[data-testid=drawer-title]').textContent).toBe('告警 5')
  })

  test('确认失败：不重取、不刷新，按钮还在', async () => {
    api.ackAlarm = vi.fn(async () => { throw new ApiError(500, 'boom') })
    await setup('/alarms/3')
    const [d0, c0] = [n('alarm'), n('alarmCounts')]
    await click('[data-testid=act-ack]')
    expect(n('alarm')).toBe(d0); expect(n('alarmCounts')).toBe(c0)
    expect($('[data-testid=act-ack]')).not.toBeNull()
  })
})

describe('2：指派', () => {
  test('打开弹窗才取候选人；列出显示名和角色中文名；选人后提交的是他的 id；之后重取详情、刷新列表和顶栏', async () => {
    await setup('/alarms?tab=all&open=3')
    expect(n('alarmAssignees')).toBe(0)
    await click('[data-testid=act-assign]')
    expect(api.alarmAssignees).toHaveBeenCalledTimes(1)
    expect(api.alarmAssignees).toHaveBeenCalledWith('3')
    await click('[data-testid=assign-to]')
    expect($('[data-testid=opt-none]')).toBeNull()   // 没有负责人：没有「取消指派」
    expect($$('[data-testid^=opt-]').map((e) => e.textContent.trim())).toEqual(['平台管理员平台管理员', '李经理管理员', '运维员乙运维员'])
    await click('[data-testid=opt-102]')
    expect($('[data-testid=assign-save]').disabled).toBe(false)
    const [d0, l0, c0] = [n('alarm'), n('alarms'), n('alarmCounts')]
    await click('[data-testid=assign-save]')
    expect(api.assignAlarm).toHaveBeenCalledWith('3', 102)
    expect(n('alarm')).toBe(d0 + 1); expect(n('alarms')).toBe(l0 + 1); expect(n('alarmCounts')).toBe(c0 + 1)
    expect(shown('[data-testid=assign-dialog]')).toBe(false)
    expect($('[data-testid=f-assignee]').textContent).toContain('运维员乙')
  })

  test('没选人时提交按钮不可用', async () => {
    await setup('/alarms/3')
    await click('[data-testid=act-assign]')
    expect($('[data-testid=assign-save]').disabled).toBe(true)
  })

  test('已有负责人时多一项「取消指派」，提交 null', async () => {
    await setup('/alarms/5')
    expect($('[data-testid=act-assign]').textContent).toContain('重新指派')
    await click('[data-testid=act-assign]')
    await pick('none')
    await click('[data-testid=assign-save]')
    expect(api.assignAlarm).toHaveBeenCalledWith('5', null)
    expect($('[data-testid=f-assignee]').textContent).toContain('未指派')
  })

  test('422 invalid_assignee：显示「对方已不能处置…请重新选」，重取候选人，弹窗不关、不刷新', async () => {
    api.assignAlarm = vi.fn(async () => { throw new ApiError(422, 'assignee_id: assignee must be one of your candidates', 'invalid_assignee') })
    await setup('/alarms/3')
    await click('[data-testid=act-assign]')
    await pick('102')
    const [d0, c0] = [n('alarm'), n('alarmCounts')]
    await click('[data-testid=assign-save]')
    expect($('[data-testid=assign-error]').textContent).toBe('对方已不能处置这个项目的告警，请重新选')
    expect(api.alarmAssignees).toHaveBeenCalledTimes(2)
    expect(shown('[data-testid=assign-dialog]')).toBe(true)
    expect($('[data-testid=assign-save]').disabled).toBe(true)   // 选择清空，要重新选
    expect(n('alarm')).toBe(d0); expect(n('alarmCounts')).toBe(c0)
  })

  test('评审第 1 轮（Codex 必须修 1 / Opus 建议 1）：指派请求挂着时关掉弹窗、点了列表里另一行，回来后照样刷新列表当前页和顶栏', async () => {
    let done
    api.assignAlarm = vi.fn((id, to) => new Promise((ok) => { done = () => { DB[id].assignee = { id: to, login: 'lab-op2', display_name: '运维员乙' }; ok(DB[id]) } }))
    const { w, q } = await setup('/alarms?tab=all&open=3')
    await click('[data-testid=act-assign]'); await pick('102')
    await click('[data-testid=assign-save]')
    await click('[data-testid=assign-cancel]')
    await w.get('[data-testid=alarm-row-5]').trigger('click'); await settle()
    expect(q().open).toBe('5')
    expect($('[data-testid=assign-dialog]')).toBeNull()   // 弹窗已卸载
    const [l0, c0] = [n('alarms'), n('alarmCounts')]
    done(); await settle()
    expect(n('alarms')).toBe(l0 + 1)
    expect(n('alarmCounts')).toBe(c0 + 1)
    expect($('[data-testid=drawer-title]').textContent).toBe('告警 5')
  })

  test('自审建议 2：候选人取失败时，已有负责人的仍能「取消指派」；没有负责人的下拉不可用', async () => {
    api.alarmAssignees = vi.fn(async () => { throw new ApiError(500, 'boom') })
    await setup('/alarms/5')
    await click('[data-testid=act-assign]')
    expect($('[data-testid=assign-load-error]')).not.toBeNull()
    await pick('none')
    await click('[data-testid=assign-save]')
    expect(api.assignAlarm).toHaveBeenCalledWith('5', null)
  })

  test('自审建议 2：候选人取失败、没有负责人时下拉不可用', async () => {
    api.alarmAssignees = vi.fn(async () => { throw new ApiError(500, 'boom') })
    await setup('/alarms/3')
    await click('[data-testid=act-assign]')
    expect($('[data-testid=assign-to]').disabled).toBe(true)
  })

  test('409 alarm_closed（别人先关了）：关弹窗、重取详情', async () => {
    api.assignAlarm = vi.fn(async (id) => { DB[id].closed = true; throw new ApiError(409, 'alarm is closed', 'alarm_closed') })
    await setup('/alarms?tab=all&open=3')
    await click('[data-testid=act-assign]'); await pick('102')
    const [d0, l0, c0] = [n('alarm'), n('alarms'), n('alarmCounts')]
    await click('[data-testid=assign-save]')
    expect(n('alarm')).toBe(d0 + 1)
    expect(n('alarms')).toBe(l0 + 1); expect(n('alarmCounts')).toBe(c0 + 1)
    expect(shown('[data-testid=assign-dialog]')).toBe(false)
    expect($('[data-testid=act-assign]')).toBeNull()
  })

  test('已关闭的告警没有指派按钮，也不会去取候选人', async () => {
    await setup('/alarms/6')
    expect($('[data-testid=act-assign]')).toBeNull()
    expect(n('alarmAssignees')).toBe(0)
  })
})

describe('3：备注', () => {
  test('空的、只有空白、超过 1000 字都不能提交；1000 字可以；字数按字符数', async () => {
    await setup('/alarms/3')
    const save = () => $('[data-testid=note-save]').disabled
    expect(save()).toBe(true)
    await type('[data-testid=note-text]', '   '); expect(save()).toBe(true)
    await type('[data-testid=note-text]', '字'.repeat(1001)); expect(save()).toBe(true)
    expect($('[data-testid=note-count]').textContent).toBe('1001 / 1000')
    await type('[data-testid=note-text]', '😀'.repeat(1000)); expect(save()).toBe(false)
    expect($('[data-testid=note-count]').textContent).toBe('1000 / 1000')
    $('[data-testid=alarm-note]').dispatchEvent(new Event('submit')); await settle()
    expect(api.noteAlarm).toHaveBeenCalledTimes(1)
  })

  test('提交去掉首尾空白；之后时间线多一条、输入框清空、刷新列表和顶栏', async () => {
    await setup('/alarms?tab=all&open=3')
    const before = $$('[data-testid=alarm-event]').length
    const [l0, c0] = [n('alarms'), n('alarmCounts')]
    await type('[data-testid=note-text]', '  已通知厂家  ')
    await click('[data-testid=note-save]')
    expect(api.noteAlarm).toHaveBeenCalledWith('3', '已通知厂家')
    expect($$('[data-testid=alarm-event]').length).toBe(before + 1)
    expect($('[data-testid=alarm-event] [data-testid=alarm-event-extra]').textContent).toBe('已通知厂家')
    expect($('[data-testid=note-text]').value).toBe('')
    expect(n('alarms')).toBe(l0 + 1); expect(n('alarmCounts')).toBe(c0 + 1)
  })
})

describe('4：关闭', () => {
  test('触发中的点了不弹窗、不发请求，操作区下面出提示', async () => {
    await setup('/alarms/4')
    await click('[data-testid=act-close]')
    expect(api.closeAlarm).not.toHaveBeenCalled()
    expect(shown('[data-testid=close-dialog]')).toBe(false)
    expect($('[data-testid=close-active-hint]').textContent).toBe(ACTIVE_HINT)
    expect(ACTIVE_HINT).toBe('这条告警还在触发，不能关闭。确属已知、暂不处理的，用『屏蔽』。')
  })

  test('已恢复的：没选原因不可提交；选「其他」不填说明不可提交，填了可以', async () => {
    await setup('/alarms/3')
    await click('[data-testid=act-close]')
    expect(shown('[data-testid=close-dialog]')).toBe(true)
    const save = () => $('[data-testid=close-save]').disabled
    expect(save()).toBe(true)
    await click('[data-testid=close-reason-other] input'); expect(save()).toBe(true)
    await type('[data-testid=close-note]', '   '); expect(save()).toBe(true)
    await type('[data-testid=close-note]', '客户临时停产'); expect(save()).toBe(false)
    await click('[data-testid=close-save]')
    expect(api.closeAlarm).toHaveBeenCalledWith('3', 'other', '客户临时停产')
  })

  test.each([['fixed', '真实故障已处理'], ['threshold', '工况正常（阈值不合适）'], ['false_alarm', '误报（传感器、通信）'], ['commissioning', '调试'], ['other', '其他']])(
    '原因「%s」提交的 reason 值正确；之后重取详情、刷新列表和顶栏', async (reason, label) => {
      await setup('/alarms?tab=all&open=3')
      await click('[data-testid=act-close]')
      expect($(`[data-testid=close-reason-${reason}]`).textContent.trim()).toBe(label)
      await click(`[data-testid=close-reason-${reason}] input`)
      if (reason === 'other') await type('[data-testid=close-note]', '说明')
      const [d0, l0, c0] = [n('alarm'), n('alarms'), n('alarmCounts')]
      await click('[data-testid=close-save]')
      expect(api.closeAlarm).toHaveBeenCalledWith('3', reason, reason === 'other' ? '说明' : undefined)
      expect(n('alarm')).toBe(d0 + 1); expect(n('alarms')).toBe(l0 + 1); expect(n('alarmCounts')).toBe(c0 + 1)
      expect(shown('[data-testid=close-dialog]')).toBe(false)
      expect($('[data-testid=act-close]')).toBeNull()
    })

  test('评审第 1 轮（Codex 必须修 1 / Opus 建议 1）：关闭请求挂着时关掉弹窗、关了抽屉，回来后照样刷新列表当前页和顶栏', async () => {
    let done
    api.closeAlarm = vi.fn((id, reason) => new Promise((ok) => { done = () => { Object.assign(DB[id], { closed: true, close_reason: reason }); ok(DB[id]) } }))
    const { q } = await setup('/alarms?open=3')
    await click('[data-testid=act-close]'); await click('[data-testid=close-reason-fixed] input')
    await click('[data-testid=close-save]')
    await click('[data-testid=close-cancel]')
    await click('[data-testid=drawer-close]')
    expect(q().open).toBeUndefined()
    expect($('[data-testid=close-dialog]')).toBeNull()
    const [d0, l0, c0] = [n('alarm'), n('alarms'), n('alarmCounts')]
    done(); await settle()
    expect(n('alarms')).toBe(l0 + 1)
    expect(n('alarmCounts')).toBe(c0 + 1)
    expect(n('alarm')).toBe(d0)   // 抽屉关了，不再重取详情
  })

  test('409 alarm_active（提交时刚好又触发）：关弹窗，出同一条提示，重取详情', async () => {
    api.closeAlarm = vi.fn(async (id) => { Object.assign(DB[id], { active: true, ended_at: null }); throw new ApiError(409, 'alarm is still active', 'alarm_active') })
    await setup('/alarms?tab=all&open=3')
    await click('[data-testid=act-close]'); await click('[data-testid=close-reason-fixed] input')
    const [d0, l0, c0] = [n('alarm'), n('alarms'), n('alarmCounts')]
    await click('[data-testid=close-save]')
    expect(shown('[data-testid=close-dialog]')).toBe(false)
    expect($('[data-testid=close-active-hint]').textContent).toBe(ACTIVE_HINT)
    expect(n('alarm')).toBe(d0 + 1)
    expect(n('alarms')).toBe(l0 + 1); expect(n('alarmCounts')).toBe(c0 + 1)   // Opus 建议 3：409 也刷新列表当前页和顶栏
    expect($('[data-testid=f-cond]').textContent).toBe('触发中')
  })

  test('409 alarm_closed（别人先关了）：关弹窗、重取详情', async () => {
    api.closeAlarm = vi.fn(async (id) => { Object.assign(DB[id], { closed: true, close_reason: 'fixed', closed_by: WANG, closed_at: T(11) }); throw new ApiError(409, 'alarm is already closed', 'alarm_closed') })
    await setup('/alarms?tab=all&open=3')
    await click('[data-testid=act-close]'); await click('[data-testid=close-reason-fixed] input')
    const [d0, l0, c0] = [n('alarm'), n('alarms'), n('alarmCounts')]
    await click('[data-testid=close-save]')
    expect(n('alarm')).toBe(d0 + 1)
    expect(n('alarms')).toBe(l0 + 1); expect(n('alarmCounts')).toBe(c0 + 1)
    expect(shown('[data-testid=close-dialog]')).toBe(false)
    expect($('[data-testid=f-disp]').textContent).toContain('王海东')
  })
})

describe('5 / 6：谁能看到哪些写控件', () => {
  test.each([['巡查员', 'viewer', 'viewer'], ['只读账号', 'tenant_admin', 'demo-admin']])('can_write 为假（%s）：详情里没有任何 data-write 元素', async (_, role, username) => {
    api.alarm = vi.fn(async (id) => ({ ...detail(id), can_write: false, can_ack: false }))
    await setup('/alarms?tab=all&open=3', { role, username })
    expect($('[data-testid=alarm-body]')).not.toBeNull()
    expect($$('[data-write]').length).toBe(0)
    expect($('[data-testid=alarm-actions]')).toBeNull()
    expect($('[data-testid=alarm-note]')).toBeNull()
  })

  test('对照：can_write 为真、未确认未关闭时，确认 / 指派 / 关闭 / 备注都在', async () => {
    await setup('/alarms/3')
    expect(['act-ack', 'act-assign', 'act-close', 'note-text', 'note-save'].every((k) => $(`[data-testid=${k}][data-write]`))).toBe(true)
  })

  test('已关闭、已确认：只有备注', async () => {
    await setup('/alarms/6')
    expect($$('[data-write]').map((e) => e.dataset.testid).sort()).toEqual(['note-save', 'note-text'])
  })

  test('已关闭、未确认：备注 + 确认', async () => {
    await setup('/alarms/8')
    expect($$('[data-write]').map((e) => e.dataset.testid).sort()).toEqual(['act-ack', 'note-save', 'note-text'])
  })
})
