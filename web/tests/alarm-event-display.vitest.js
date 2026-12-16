// 一次性事件（99zi）在页面上的显示：按规则（rule）判断，不按 ended_at == started_at 判断。
// 三种输入：① gateway_new_ip 新事件（started_at == ended_at）② gateway_hw_serial_dup 状态告警、恰好 started_at == ended_at
// ③ gateway_new_ip 旧记录（迁移前已结束，ended_at != started_at）。①③ 显示「事件 / 发生于」、不显示恢复和持续；② 照旧显示开始和恢复。
// 看板列表 AlarmTable、看板详情 kd/AlarmDetail 直接挂载；管理平台列表 / 抽屉 / 完整页照 alarm-detail.vitest.js 走真路由，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({ alarms: null, alarm: null }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: { ...m.api, alarms: (...a) => api.alarms(...a), alarm: (...a) => api.alarm(...a), alarmCounts: async () => ({ open: 3, active: 0, unacked: 3, critical: 0, mine: 0 }),
    stations: async () => [{ id: 3, code: 'st-3', name: '三号站' }] } }
})
import { me } from '../src/admin/me.js'
import { counts } from '../src/admin/alarmCounts.js'
import Alarms from '../src/admin/views/Alarms.vue'
import AdminAlarmDetail from '../src/admin/views/AlarmDetail.vue'
import AlarmTable from '../src/components/kd/AlarmTable.vue'
import KdAlarmDetail from '../src/components/kd/AlarmDetail.vue'

const T = (h, m = 0) => new Date(Date.UTC(2026, 11, 3, h - 8, m)).toISOString()   // 北京时间 12-03 h:m
const base = (id, x) => ({ id: String(id), station_id: 3, station_name: '三号站', station_code: 'st-3', subject: 'gw-1', severity: 'warning', title: `告警 ${id}`, desc: '说明',
  value: null, threshold: null, acked: false, acked_at: null, acked_by: null, can_ack: true, rule_text: '', agent_id: null, closed: false, closed_at: null, closed_by: null,
  close_reason: null, close_note: null, assignee: null, assignee_lost: false, device_id: null, suppressed: false, in_maintenance: false, repeat_count: 0, prev_alarm_id: null,
  source: 'platform', can_write: true, active: false, ...x })
const EVENT = base(1, { rule: 'gateway_new_ip', rule_name: '网关来源 IP 变化', started_at: T(10), ended_at: T(10), time: T(10), duration_s: 0 })
const SAME = base(2, { rule: 'gateway_hw_serial_dup', rule_name: '网关硬件序列号重复', started_at: T(10), ended_at: T(10), time: T(10), duration_s: 0 })
const LEGACY = base(3, { rule: 'gateway_new_ip', rule_name: '网关来源 IP 变化', started_at: T(9), ended_at: T(12), time: T(9), duration_s: 10800 })
const ROWS = [EVENT, SAME, LEGACY]
const isEvent = (a) => a.rule === 'gateway_new_ip'

const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.querySelector(s)
const words = (el) => { const w = document.createTreeWalker(el, 4), out = []; while (w.nextNode()) out.push(w.currentNode.nodeValue); return out.join(' ').replace(/\s+/g, ' ').trim() }
const txt = (s) => ($(s) ? words($(s)) : undefined)
const mounted = []
beforeEach(() => {
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  api.alarms = vi.fn(async () => ({ items: ROWS, page_size: 20, next_cursor: null, total: 3, total_capped: false }))
  api.alarm = vi.fn(async (id) => ({ ...ROWS.find((a) => a.id === String(id)), events: [], events_truncated: false, windows: [], prev: null, next: null }))
})
afterEach(() => { while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = ''; counts.value = null })

describe('看板', () => {
  test('列表 AlarmTable：自动化规则写规则名、不写 ur_ 编码，能按规则名搜；内置规则照旧写编码', async () => {
    const at = { started_at: T(9), ended_at: null, time: T(9), active: true, duration_s: 60 }
    const rows = [base(7, { ...at, rule: 'ur_7', rule_name: '夜里压力偏低' }), base(8, { ...at, rule: 'ur_8', rule_name: undefined }), base(9, { ...at, rule: 'pressure_low', rule_name: '出口压力低' })]
    const w = mount(AlarmTable, { props: { alarms: rows, pageSize: 20, filters: false, clickable: true, defaultSort: [] }, attachTo: document.body })
    mounted.push(w); await settle()
    const t = words(document.querySelector('tbody'))
    expect(t).toContain('夜里压力偏低')
    expect(t).toContain('自定义规则')
    expect(t).toContain('pressure_low')
    expect(t).not.toMatch(/ur_/)
  })

  test('列表 AlarmTable：事件写「未确认」、持续「—」、不带结束时间；同一时刻恢复的状态告警照旧', async () => {
    const w = mount(AlarmTable, { props: { alarms: ROWS, pageSize: 20, filters: false, clickable: true, defaultSort: [] }, attachTo: document.body })
    mounted.push(w); await settle()
    const rows = [...document.querySelectorAll('tbody tr')]
    const rowOf = (a) => words(rows.find((r) => r.textContent.includes(a.title)))
    for (const a of ROWS) {
      const t = rowOf(a)
      if (isEvent(a)) {
        expect(t, a.title).toContain('未确认')
        expect(t, a.title).not.toContain('已恢复')
        expect(t, a.title).not.toMatch(/–\s*\d/)        // 时间列没有「– 结束时间」
        expect(t, a.title).toMatch(/\s—\s/)             // 持续一栏
      } else {
        expect(t).toContain('已恢复 · 未确认')
        expect(t).toMatch(/– 10:00/)
        expect(t).toContain('0 s')
      }
    }
  })

  test('详情 kd/AlarmDetail：事件「事件 · 发生于」，没有恢复 / 持续；状态告警「已恢复 · 开始 · 恢复」', async () => {
    for (const a of ROWS) {
      const w = mount(KdAlarmDetail, { props: { detail: { ...a, series: [], points: [] } }, global: { stubs: { RouterLink: true } }, attachTo: document.body })
      const t = words(w.element)
      if (isEvent(a)) {
        expect(t, a.title).toContain('事件')
        expect(t, a.title).toContain('发生于')
        for (const no of ['开始', '恢复', '持续']) expect(t, a.title).not.toContain(no)
      } else {
        expect(t).toContain('已恢复')
        expect(t).toContain('开始')
        expect(t).toMatch(/恢复 .*（持续/)
      }
      w.unmount()
    }
  })
})

describe('管理平台', () => {
  async function setup(url) {
    me.value = { ...fixtureMe('platform_admin'), username: 'admin' }
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/alarms', component: Alarms }, { path: '/alarms/:id(\\d+)', component: AdminAlarmDetail }] })
    router.push(url); await router.isReady()
    const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })
    mounted.push(w); await settle()
    return w
  }

  test('列表（桌面行 + 手机卡片）：事件「事件 · 发生于」，状态告警「已恢复 + 时长」', async () => {
    await setup('/alarms?tab=all')
    for (const a of ROWS) {
      for (const sel of [`[data-testid=alarm-row-${a.id}]`, `[data-testid=alarm-card-${a.id}]`]) {
        const t = txt(sel)
        if (isEvent(a)) {
          expect(t, sel).toContain('事件')
          expect(t, sel).toContain('发生于')
          expect(t, sel).not.toContain('已恢复')
          expect(t, sel).not.toMatch(/小时|分钟/)
        } else {
          expect(t, sel).toContain('已恢复')
          expect(t, sel).toContain('不到 1 分钟')
          expect(t, sel).not.toContain('发生于')
        }
      }
    }
  })

  test('抽屉 AlarmPanel + 正文 AlarmBody、完整页 AlarmDetail', async () => {
    for (const a of ROWS) {
      await setup(`/alarms?tab=all&open=${a.id}`)
      const summary = txt('[data-testid=alarm-summary]')
      if (isEvent(a)) {
        expect(txt('[data-testid=drawer-cond]'), a.title).toBe('事件')
        expect(summary, a.title).toContain('发生于')
        expect(summary, a.title).not.toContain('开始')
        expect($('[data-testid=f-ended]'), a.title).toBeNull()
        expect($('[data-testid=f-duration]'), a.title).toBeNull()
        expect(txt('[data-testid=f-cond]'), a.title).toBe('一次性事件')
      } else {
        expect(txt('[data-testid=drawer-cond]')).toBe('已恢复')
        expect(summary).toContain('开始')
        expect(txt('[data-testid=f-ended]')).toMatch(/ 10:00:00$/)
        expect(txt('[data-testid=f-duration]')).toBe('不到 1 分钟')
        expect(txt('[data-testid=f-cond]')).toBe('已恢复')
      }
      while (mounted.length) mounted.pop().unmount()
      document.body.innerHTML = ''
      await setup(`/alarms/${a.id}`)
      expect(txt('[data-testid=alarm-detail-cond]'), a.title).toBe(isEvent(a) ? '事件' : '已恢复')
      expect($('[data-testid=f-ended]') === null, a.title).toBe(isEvent(a))
      while (mounted.length) mounted.pop().unmount()
      document.body.innerHTML = ''
    }
  })
})
