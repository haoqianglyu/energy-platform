// 告警详情（二期第 18 段 PR-I，方案 s18-design §3.2 自动 1–7）：列表抽屉 + 完整页共用正文，只读。
// 真 vue-router（内存历史）+ 真 useServerList + 真 useListDrawer / ListDrawer，只 mock 接口。写法照 alarm-center.vitest.js。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'
import { ApiError } from '../src/admin/api.js'

const api = vi.hoisted(() => ({ alarms: null, alarm: null }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: { ...m.api, alarms: (...a) => api.alarms(...a), alarm: (...a) => api.alarm(...a), alarmCounts: async () => ({ open: 3, active: 1, unacked: 1, critical: 0, mine: 0 }),
    stations: async () => [{ id: 3, code: 'st-3', name: '三号站' }] } }
})
import { me } from '../src/admin/me.js'
import { counts } from '../src/admin/alarmCounts.js'
import Alarms from '../src/admin/views/Alarms.vue'
import AlarmDetail from '../src/admin/views/AlarmDetail.vue'

const MASKED = { id: null, login: '刻度云平台运维', display_name: '刻度云平台运维' }
const WANG = { id: 7, login: 'east', display_name: '王海东' }
const T = (h, m = 0) => new Date(Date.UTC(2026, 10, 27, h - 8, m)).toISOString()   // 北京时间 h:m
const row = (id, x = {}) => ({ id: String(id), station_id: 3, station_name: '三号站', station_code: 'st-3', rule: 'pressure_low', rule_name: '出口压力低', subject: 'pt-1', severity: 'critical',
  title: `告警 ${id}`, desc: '压力低', value: 0.06, threshold: 0.1, started_at: T(9), ended_at: T(10), active: false, duration_s: 3600, acked: true, acked_at: T(9, 5), acked_by: 'east',
  rule_text: 'p_outlet < 0.1 MPa 持续 60 秒触发', can_ack: true, agent_id: null, closed: true, closed_at: T(10, 30), closed_by: WANG, close_reason: 'fixed', close_note: '调压阀已清洗',
  assignee: WANG, assignee_lost: false, device_id: 31, suppressed: false, in_maintenance: false, repeat_count: 2, prev_alarm_id: null, source: 'platform', can_write: true, ...x })
const EV = [   // 接口按时间正序
  { id: 1, at: T(9), kind: 'triggered', actor_id: null, actor_login: '', detail: { severity: 'critical', value: 0.06, threshold: 0.1, prev_alarm_id: null } },
  { id: 2, at: T(9, 5), kind: 'acked', actor_id: 7, actor_login: 'east', detail: {} },
  { id: 3, at: T(9, 10), kind: 'assigned', actor_id: null, actor_login: '刻度云平台运维', detail: { from: null, to: 7, from_user: null, to_user: WANG } },
  { id: 4, at: T(9, 20), kind: 'note', actor_id: 7, actor_login: 'east', detail: { text: '现场检查调压阀' } },
  { id: 5, at: T(10), kind: 'recovered', actor_id: null, actor_login: '', detail: {} },
  { id: 6, at: T(10, 30), kind: 'closed', actor_id: 7, actor_login: 'east', detail: { reason: 'fixed', note: '调压阀已清洗' } },
]
const detail = (id, x = {}) => ({ ...row(id), events: EV, events_truncated: false, windows: [], prev: null, next: null, ...x })
let LIST
const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.querySelector(s)
const $$ = (s) => [...document.querySelectorAll(s)]
// 文字：各文本节点之间按一个空格拼（元素边界不粘连），空白折叠
const words = (el) => { const w = document.createTreeWalker(el, 4), out = []; while (w.nextNode()) out.push(w.currentNode.nodeValue); return out.join(' ').replace(/\s+/g, ' ').trim() }
const txt = (s) => ($(s) ? words($(s)) : undefined)
const mounted = []
async function setup(url, role = 'platform_admin') {
  me.value = { ...fixtureMe(role), username: 'admin' }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/alarms', component: Alarms }, { path: '/alarms/:id(\\d+)', component: AlarmDetail }] })
  router.push(url); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })
  mounted.push(w); await settle()
  return { w, router, q: () => router.currentRoute.value.query }
}
beforeEach(() => {
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  LIST = [row(3), row(4, { title: '告警 4', closed: false, assignee: null }), row(5)]
  api.alarms = vi.fn(async (p) => {
    const items = LIST.filter((a) => !p.closed || String(Number(a.closed)) === p.closed)
    return { items, page_size: 20, next_cursor: null, ...(p.with_total ? { total: items.length, total_capped: false } : {}) }
  })
  api.alarm = vi.fn(async (id) => detail(id))
})
afterEach(() => { while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = ''; counts.value = null })

describe('告警详情 · 抽屉和完整页', () => {
  test('1：?open=<id> 打开抽屉，各栏内容和接口一致；底部去 /alarms/:id；完整页是同一份正文', async () => {
    const { router } = await setup('/alarms?tab=all&open=3')
    expect($('[data-testid=list-drawer]')).not.toBeNull()
    expect(api.alarm).toHaveBeenLastCalledWith('3')
    expect(txt('[data-testid=drawer-title]')).toBe('告警 3')
    expect(txt('[data-testid=drawer-code]')).toBe('3')
    expect(txt('[data-testid=f-severity]')).toBe('严重')
    expect(txt('[data-testid=f-rule]')).toBe('出口压力低 p_outlet < 0.1 MPa 持续 60 秒触发')
    expect(txt('[data-testid=f-station]')).toBe('三号站 st-3')
    expect(txt('[data-testid=f-subject]')).toBe('pt-1')
    expect(txt('[data-testid=f-value]')).toBe('0.06 （阈值 0.1）')
    expect(txt('[data-testid=f-started]')).toBe('2026-11-27 09:00:00')
    expect(txt('[data-testid=f-ended]')).toBe('2026-11-27 10:00:00')
    expect(txt('[data-testid=f-duration]')).toBe('1 小时')
    expect(txt('[data-testid=f-repeat]')).toBe('2 次')
    expect(txt('[data-testid=f-cond]')).toBe('已恢复')
    expect(txt('[data-testid=f-ack]')).toBe('east 2026-11-27 09:05:00')
    expect(txt('[data-testid=f-disp]')).toBe('真实故障已处理 王海东 · 2026-11-27 10:30:00 调压阀已清洗')
    expect(txt('[data-testid=f-assignee]')).toBe('王海东')
    expect($('[data-testid=alarm-dashboard]').getAttribute('href')).toBe('/alarms?station=3&status=all&since=30&id=3')
    expect($('[data-testid=drawer-detail]').getAttribute('href')).toBe('/alarms/3')
    const drawerBody = txt('[data-testid=alarm-body]')

    $('[data-testid=drawer-detail]').click(); await settle()
    expect(router.currentRoute.value.path).toBe('/alarms/3')
    expect($('[data-testid=list-drawer]')).toBeNull()
    expect(txt('[data-testid=alarm-detail-title]')).toBe('告警 3')
    expect(txt('[data-testid=alarm-body]')).toBe(drawerBody)
  })

  test('点一行打开抽屉（地址栏 ?open=），关掉后地址栏去掉 open', async () => {
    const { w, q } = await setup('/alarms?tab=all')
    await w.get('[data-testid=alarm-row-4]').trigger('click'); await settle()
    expect(q().open).toBe('4')
    expect(api.alarm).toHaveBeenLastCalledWith('4')
    $('[data-testid=drawer-close]').click(); await settle()
    expect(q().open).toBeUndefined()
    expect($('[data-testid=list-drawer]')).toBeNull()
  })

  test('2：时间线最新的在上；每种事件的中文；指派用 to_user 的显示名；操作人为空写「系统」', async () => {
    await setup('/alarms/3')
    const items = $$('[data-testid=alarm-event]')
    expect(items.map((e) => e.dataset.kind)).toEqual(['closed', 'recovered', 'note', 'assigned', 'acked', 'triggered'])
    expect(items.map((e) => e.querySelector('[data-testid=alarm-event-text]').textContent)).toEqual(['关闭 · 真实故障已处理', '恢复', '备注', '指派给 王海东', '确认', '触发'])
    expect(items.map((e) => e.querySelector('[data-testid=alarm-event-actor]').textContent)).toEqual(['east', '系统', 'east', '刻度云平台运维', 'east', '系统'])
    expect(items[2].querySelector('[data-testid=alarm-event-extra]').textContent).toBe('现场检查调压阀')
    expect(items[0].querySelector('[data-testid=alarm-event-extra]').textContent).toBe('调压阀已清洗')
    expect($('[data-testid=alarm-events-truncated]')).toBeNull()
  })

  test('2：events_truncated 为真时底部一行「只显示最近 500 条」', async () => {
    api.alarm = vi.fn(async (id) => detail(id, { events_truncated: true }))
    await setup('/alarms/3')
    expect(txt('[data-testid=alarm-events-truncated]')).toBe('只显示最近 500 条')
  })

  test('3：后端遮过的人（「刻度云平台运维」、id 为 null）原样显示，页面不出现「null」「undefined」', async () => {
    api.alarm = vi.fn(async (id) => detail(id, { acked_by: '刻度云平台运维', closed_by: MASKED, assignee: MASKED, value: null, threshold: null, close_note: null, subject: '',
      events: [EV[0], { ...EV[1], actor_login: '刻度云平台运维' }, { ...EV[2], detail: { from: null, to: null, from_user: null, to_user: MASKED } }] }))
    await setup('/alarms/3', 'operator')
    expect(txt('[data-testid=f-ack]')).toContain('刻度云平台运维')
    expect(txt('[data-testid=f-disp]')).toContain('刻度云平台运维')
    expect(txt('[data-testid=f-assignee]')).toBe('刻度云平台运维')
    expect(txt('[data-testid=f-subject]')).toBe('整个项目')
    expect($('[data-testid=f-value]')).toBeNull()
    expect($$('[data-testid=alarm-event-text]').map((e) => e.textContent)).toContain('指派给 刻度云平台运维')
    expect(txt('[data-testid=alarm-detail]')).not.toMatch(/null|undefined|NaN/)
  })

  test('4：assignee_lost 为真时负责人标灰并提示可重新指派', async () => {
    api.alarm = vi.fn(async (id) => detail(id, { closed: false, assignee_lost: true }))
    await setup('/alarms/3')
    const name = $('[data-testid=f-assignee-name]')
    expect(name.className).toContain('text-muted-foreground')
    expect(name.dataset.lost).toBe('true')
    expect(txt('[data-testid=assignee-lost]')).toBe('已不在本项目，可重新指派')
  })

  test('4：assignee_lost 为假时负责人不标灰', async () => {
    await setup('/alarms/3')
    expect($('[data-testid=f-assignee-name]').className).not.toContain('text-muted-foreground')
    expect($('[data-testid=assignee-lost]')).toBeNull()
  })

  test('覆盖它的生效窗口：原因、范围、到几点', async () => {
    api.alarm = vi.fn(async (id) => detail(id, { windows: [{ id: 5, station_id: 3, station_code: 'st-3', station_name: '三号站', device_id: null, device_code: null, starts_at: T(8), ends_at: T(12),
      planned_ends_at: T(12), reason: '冷站检修', source_alarm_id: null, created_by_login: '刻度云平台运维', created_at: T(8), ended_by_login: null, ended_early_at: null, state: 'active', can_write: false }] }))
    await setup('/alarms/3')
    expect(txt('[data-testid=alarm-window]')).toBe('冷站检修 整个项目 · 到 2026-11-27 12:00:00 · 刻度云平台运维')
  })

  test('5：抽屉里点上一条 / 下一条换成那条告警（不在当前列表里也不关）', async () => {
    api.alarm = vi.fn(async (id) => detail(id, { title: `告警 ${id}`, prev: id === '3' ? { id: 77, started_at: T(6), ended_at: T(7), close_reason: 'fixed' } : null,
      next: id === '77' ? { id: 3, started_at: T(9), ended_at: T(10), close_reason: 'fixed' } : null }))
    const { q } = await setup('/alarms?tab=all&open=3')
    expect($('[data-testid=alarm-next]')).toBeNull()
    $('[data-testid=alarm-prev]').click(); await settle()
    expect(q().open).toBe('77')
    expect(api.alarm).toHaveBeenLastCalledWith('77')
    expect($('[data-testid=list-drawer]')).not.toBeNull()
    expect(txt('[data-testid=drawer-title]')).toBe('告警 77')
    $('[data-testid=alarm-next]').click(); await settle()
    expect(q().open).toBe('3')
    expect(txt('[data-testid=drawer-title]')).toBe('告警 3')
  })

  test('5：连着点两次上一条（两条都不在列表里），抽屉一直开着，不先关再开', async () => {
    const PREV = { 3: 77, 77: 66 }
    api.alarm = vi.fn(async (id) => detail(id, { title: `告警 ${id}`, prev: PREV[id] ? { id: PREV[id], started_at: T(6), ended_at: T(7), close_reason: 'fixed' } : null }))
    const { q } = await setup('/alarms?tab=all&open=3')
    let gone = 0
    const mo = new MutationObserver(() => { if (!$('[data-testid=list-drawer]')) gone++ })
    mo.observe(document.body, { childList: true, subtree: true })
    $('[data-testid=alarm-prev]').click(); await settle()
    expect(q().open).toBe('77')
    $('[data-testid=alarm-prev]').click(); await settle()
    mo.disconnect()
    expect(q().open).toBe('66')
    expect(txt('[data-testid=drawer-title]')).toBe('告警 66')
    expect(gone).toBe(0)
  })

  test('6：抽屉里 403 / 404 只写「不存在或不在范围内」，不出跳走的「回告警中心」（抽屉有自己的关闭）', async () => {
    api.alarm = vi.fn(async () => { throw new ApiError(403, 'alarm not found or not in your scope', 'forbidden') })
    const { q } = await setup('/alarms?tab=all&open=3')
    expect(txt('[data-testid=alarm-gone]')).toContain('告警不存在，或不在你的范围内')
    expect($('[data-testid=alarm-back-list]')).toBeNull()
    expect(q().open).toBe('3')
  })

  test('5：完整页点上一条换地址', async () => {
    api.alarm = vi.fn(async (id) => detail(id, { title: `告警 ${id}`, prev: id === '3' ? { id: 77, started_at: T(6), ended_at: T(7), close_reason: 'fixed' } : null }))
    const { router } = await setup('/alarms/3')
    $('[data-testid=alarm-prev]').click(); await settle()
    expect(router.currentRoute.value.path).toBe('/alarms/77')
    expect(api.alarm).toHaveBeenLastCalledWith('77')
    expect(txt('[data-testid=alarm-detail-title]')).toBe('告警 77')
  })

  test('#63 评审建议：连点前后链，晚到的旧响应不覆盖新详情（只认最后一次请求）', async () => {
    const PREV = { 3: 77, 77: 66 }
    const body = (id) => detail(id, { title: `告警 ${id}`, rule_name: `规则 ${id}`, prev: PREV[id] ? { id: PREV[id], started_at: T(6), ended_at: T(7), close_reason: 'fixed' } : null })
    const wait = {}   // id → 让这次请求返回
    api.alarm = vi.fn((id) => (id === '3' ? Promise.resolve(body(id)) : new Promise((ok) => { wait[id] = () => ok(body(id)) })))
    const { router } = await setup('/alarms/3')
    $('[data-testid=alarm-prev]').click(); await settle()        // 去 77：请求挂着
    expect(router.currentRoute.value.path).toBe('/alarms/77')
    router.back(); await settle()                                  // 马上回到 3：这次先回来
    expect(router.currentRoute.value.path).toBe('/alarms/3')
    expect(txt('[data-testid=f-rule]')).toContain('规则 3')
    wait['77'](); await settle()                                   // 77 的旧响应晚到
    expect(txt('[data-testid=f-rule]')).toContain('规则 3')
    expect(txt('[data-testid=alarm-detail-title]')).toBe('告警 3')
    expect($('[data-testid=alarm-prev]')).not.toBeNull()
  })

  test('#63 评审建议：抽屉里点了上一条、没等它回来又点了列表里另一行，先发的那条晚到也不覆盖', async () => {
    const body = (id) => detail(id, { title: `告警 ${id}`, rule_name: `规则 ${id}`, prev: id === '3' ? { id: 77, started_at: T(6), ended_at: T(7), close_reason: 'fixed' } : null })
    const wait = {}
    api.alarm = vi.fn((id) => (id === '3' ? Promise.resolve(body(id)) : new Promise((ok) => { wait[id] = () => ok(body(id)) })))
    const { w, q } = await setup('/alarms?tab=all&open=3')
    $('[data-testid=alarm-prev]').click(); await settle()          // 77 挂着
    expect(q().open).toBe('77')
    await w.get('[data-testid=alarm-row-5]').trigger('click'); await settle()   // 换到 5（也挂着）
    wait['5'](); await settle()
    expect(txt('[data-testid=f-rule]')).toContain('规则 5')
    wait['77'](); await settle()                                   // 77 晚到
    expect(q().open).toBe('5')
    expect(txt('[data-testid=f-rule]')).toContain('规则 5')
    expect(txt('[data-testid=drawer-title]')).toBe('告警 5')
  })

  test.each([403, 404])('6：完整页 %i 显示「告警不存在，或不在你的范围内」和回列表的链接', async (status) => {
    api.alarm = vi.fn(async () => { throw new ApiError(status, 'alarm not found or not in your scope', 'forbidden') })
    await setup('/alarms/999', 'viewer')
    expect(txt('[data-testid=alarm-gone]')).toContain('告警不存在，或不在你的范围内')
    expect($('[data-testid=alarm-back-list]').getAttribute('href')).toBe('/alarms')
    expect($('[data-testid=alarm-body]')).toBeNull()
  })

  test('6：其他错误照常显示「加载失败」，不当成不存在', async () => {
    api.alarm = vi.fn(async () => { throw new ApiError(500, 'boom') })
    await setup('/alarms/3')
    expect($('[data-testid=alarm-gone]')).toBeNull()
    expect(txt('[role=alert]')).toContain('加载失败')
  })
})

describe('告警详情 · 抽屉留住当前这一条（§1.4）', () => {
  test('7：筛选变了、这一条不在新列表里，抽屉不自动关；用户自己关才放掉', async () => {
    const { w, q, router } = await setup('/alarms?tab=all&open=4')
    expect($('[data-testid=list-drawer]')).not.toBeNull()
    await w.get('[data-testid=alarm-tab-open]').trigger('click'); await settle()   // 未处理：只剩未关闭的
    LIST = [row(3, { closed: false }), row(5, { closed: false })]                      // 告警 4 被别人关了，未处理列表里没有它
    await w.get('[data-testid=alarms-refresh]').trigger('click'); await settle()
    expect(w.find('[data-testid=alarm-row-4]').exists()).toBe(false)
    expect(q().open).toBe('4')
    expect($('[data-testid=list-drawer]')).not.toBeNull()
    expect(txt('[data-testid=drawer-title]')).toBe('告警 4')
    $('[data-testid=drawer-close]').click(); await settle()
    expect(q().open).toBeUndefined()
    // 放掉之后再给一个不在列表里的 ?open=，照旧自动去掉
    await router.replace({ query: { ...q(), open: '4' } }); await settle()
    expect(q().open).toBeUndefined()
  })

  test('7：列表轮询刷新后这一条消失（被别人关闭），抽屉不关', async () => {
    const { w, q } = await setup('/alarms?open=4')
    expect($('[data-testid=list-drawer]')).not.toBeNull()
    LIST = LIST.map((a) => (a.id === '4' ? { ...a, closed: true } : a))
    await w.get('[data-testid=alarms-refresh]').trigger('click'); await settle()
    expect(w.find('[data-testid=alarm-row-4]').exists()).toBe(false)
    expect(q().open).toBe('4')
    expect($('[data-testid=list-drawer]')).not.toBeNull()
  })
})
