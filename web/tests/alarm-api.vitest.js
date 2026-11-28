// 告警处置的真实请求（二期第 18 段 PR-J，评审第 1 轮 Codex 必须修 2 / Opus 建议 2）：不 mock admin/api.js，只替换 fetch。
// 从界面点确认、指派、取消指派、备注、关闭（五种原因、「其他」带说明），断言实际发出的方法、路径、JSON 请求体，
// 并按 docs/api/openapi.json 的 AlarmAssignBody / AlarmNoteBody / AlarmCloseBody 核对键（必填、不多带：后端都是 extra="forbid"）。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'
import { me } from '../src/admin/me.js'
import { counts } from '../src/admin/alarmCounts.js'
import AlarmDetail from '../src/admin/views/AlarmDetail.vue'

// happy-dom 下 import.meta.url 不是 file: 地址，按 __dirname 找
const SCHEMAS = JSON.parse(readFileSync(resolve(__dirname, '../../docs/api/openapi.json'), 'utf8')).components.schemas
const T = (h, m = 0) => new Date(Date.UTC(2026, 10, 27, h - 8, m)).toISOString()
const WANG = { id: 7, login: 'east', display_name: '王海东' }
const CANDS = [{ id: 15, login: 'li.mgr', display_name: '李经理', role: 'site_manager' }, { id: 102, login: 'lab-op2', display_name: '运维员乙', role: 'operator' }]
const item = (id, x = {}) => ({ id: String(id), station_id: 3, station_name: '三号站', station_code: 'st-3', rule: 'pressure_low', rule_name: '出口压力低', subject: 'pt-1', severity: 'warning',
  title: `告警 ${id}`, desc: '', value: null, threshold: null, started_at: T(9), ended_at: T(10), active: false, duration_s: 3600, acked: false, acked_at: null, acked_by: null,
  rule_text: '', can_ack: true, agent_id: null, closed: false, closed_at: null, closed_by: null, close_reason: null, close_note: null,
  assignee: null, assignee_lost: false, device_id: 31, suppressed: false, in_maintenance: false, repeat_count: 0, prev_alarm_id: null, source: 'platform', can_write: true, ...x })
let DB, calls
const json = (status, body) => ({ ok: status < 400, status, headers: { get: () => 'application/json' }, json: async () => body })
// 假后端：只认这几条路径，别的一律 404（路径拼错就会在界面上变成失败）
function fakeFetch(url, init = {}) {
  const method = init.method || 'GET'
  calls.push({ method, url, body: init.body, contentType: init.headers?.['Content-Type'] })
  const u = new URL(url, 'http://x'), p = u.pathname
  if (method === 'GET' && p === '/api/admin/alarm-counts') return json(200, { open: 1, active: 0, unacked: 1, critical: 0, mine: 0 })
  let m = p.match(/^\/api\/admin\/alarms\/(\d+)$/)
  if (method === 'GET' && m && DB[m[1]]) return json(200, { ...DB[m[1]], events: [], events_truncated: false, windows: [], prev: null, next: null })
  m = p.match(/^\/api\/admin\/alarms\/(\d+)\/(ack|assign|assignees|notes|close)$/)
  const a = m && DB[m[1]]
  if (!a) return json(404, { detail: 'not found', code: 'not_found' })
  const b = init.body ? JSON.parse(init.body) : undefined
  if (method === 'GET' && m[2] === 'assignees') return json(200, { items: CANDS })
  if (method !== 'POST') return json(405, { detail: 'Method Not Allowed' })
  if (m[2] === 'ack') { Object.assign(a, { acked: true, acked_at: T(12), acked_by: 'admin' }); return json(200, { id: a.id, acked: true, acked_at: T(12) }) }
  if (m[2] === 'assign') { const c = CANDS.find((x) => x.id === b.assignee_id); a.assignee = c ? { id: c.id, login: c.login, display_name: c.display_name } : null; return json(200, a) }
  if (m[2] === 'notes') return json(201, { id: 9, at: T(12), kind: 'note', actor_id: 1, actor_login: 'admin', detail: { text: b.text } })
  Object.assign(a, { closed: true, close_reason: b.reason, close_note: b.note ?? null, closed_at: T(12), closed_by: { id: 1, login: 'admin', display_name: '平台管理员' } })
  return json(200, a)
}
const writes = () => calls.filter((c) => c.method !== 'GET')
const last = () => writes().at(-1)
/** 请求体的键对照 OpenAPI：必填的都有、没有多出的（后端 extra="forbid"） */
function keysOk(schema, body) {
  const s = SCHEMAS[schema]
  for (const k of s.required || []) expect(body, `${schema} 缺 ${k}`).toHaveProperty(k)
  for (const k of Object.keys(body)) expect(Object.keys(s.properties), `${schema} 多出 ${k}`).toContain(k)
  expect(s.additionalProperties).toBe(false)
}

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.querySelector(s)
const click = async (s) => { const el = $(s); if (!el) throw new Error(`没有 ${s}`); el.click(); await settle() }
const type = async (s, v) => { const el = $(s); el.value = v; el.dispatchEvent(new Event('input', { bubbles: true })); await settle() }
const mounted = []
async function setup(id) {
  me.value = { ...fixtureMe('platform_admin'), username: 'admin' }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/alarms', component: { render: () => null } }, { path: '/alarms/:id(\\d+)', component: AlarmDetail }] })
  router.push(`/alarms/${id}`); await router.isReady()
  mounted.push(mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })); await settle()
}
const anim = Element.prototype.animate
beforeEach(() => {
  Element.prototype.animate = undefined   // 弹窗动画：同 alarm-actions.vitest.js
  globalThis.localStorage?.removeItem('newco.adminMock')   // 走真实 fetch，不走模拟数据
  DB = { 3: item(3), 5: item(5, { assignee: WANG, acked: true, acked_by: 'east', acked_at: T(9, 5) }) }
  calls = []
  vi.stubGlobal('fetch', vi.fn(async (...a) => fakeFetch(...a)))
})
afterEach(() => { while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = ''; counts.value = null; vi.unstubAllGlobals(); Element.prototype.animate = anim })

describe('处置的真实请求（只替换 fetch）', () => {
  test('确认：POST /api/admin/alarms/3/ack，不带请求体', async () => {
    await setup(3)
    await click('[data-testid=act-ack]')
    expect(writes()).toEqual([{ method: 'POST', url: '/api/admin/alarms/3/ack', body: undefined, contentType: undefined }])
    expect($('[data-testid=f-ack]').textContent).toContain('admin')
  })

  test('候选人：打开弹窗时 GET /api/admin/alarms/3/assignees；指派：POST …/assign，{"assignee_id":102}', async () => {
    await setup(3)
    expect(calls.some((c) => c.url.endsWith('/assignees'))).toBe(false)
    await click('[data-testid=act-assign]')
    expect(calls.filter((c) => c.url.endsWith('/assignees'))).toEqual([{ method: 'GET', url: '/api/admin/alarms/3/assignees', body: undefined, contentType: undefined }])
    await click('[data-testid=assign-to]'); await click('[data-testid=opt-102]')
    await click('[data-testid=assign-save]')
    expect(last()).toEqual({ method: 'POST', url: '/api/admin/alarms/3/assign', body: '{"assignee_id":102}', contentType: 'application/json' })
    keysOk('AlarmAssignBody', JSON.parse(last().body))
    expect($('[data-testid=f-assignee]').textContent).toContain('运维员乙')
  })

  test('取消指派：POST …/assign，{"assignee_id":null}（键在、值是 null，不是省略）', async () => {
    await setup(5)
    await click('[data-testid=act-assign]')
    await click('[data-testid=assign-to]'); await click('[data-testid=opt-none]')
    await click('[data-testid=assign-save]')
    expect(last()).toEqual({ method: 'POST', url: '/api/admin/alarms/5/assign', body: '{"assignee_id":null}', contentType: 'application/json' })
    keysOk('AlarmAssignBody', JSON.parse(last().body))
  })

  test('备注：POST …/notes，{"text":"…"}（去掉首尾空白）', async () => {
    await setup(3)
    await type('[data-testid=note-text]', '  已通知厂家  ')
    await click('[data-testid=note-save]')
    expect(last()).toEqual({ method: 'POST', url: '/api/admin/alarms/3/notes', body: '{"text":"已通知厂家"}', contentType: 'application/json' })
    keysOk('AlarmNoteBody', JSON.parse(last().body))
  })

  test.each(['fixed', 'threshold', 'false_alarm', 'commissioning'])('关闭（%s，不填说明）：POST …/close，只带 reason', async (reason) => {
    await setup(3)
    await click('[data-testid=act-close]'); await click(`[data-testid=close-reason-${reason}] input`)
    await click('[data-testid=close-save]')
    expect(last()).toEqual({ method: 'POST', url: '/api/admin/alarms/3/close', body: JSON.stringify({ reason }), contentType: 'application/json' })
    keysOk('AlarmCloseBody', JSON.parse(last().body))
    expect(SCHEMAS.AlarmCloseBody.properties.reason.enum).toContain(reason)
  })

  test('关闭（其他）：带说明 {"reason":"other","note":"…"}', async () => {
    await setup(3)
    await click('[data-testid=act-close]'); await click('[data-testid=close-reason-other] input')
    await type('[data-testid=close-note]', '  客户临时停产 ')
    await click('[data-testid=close-save]')
    expect(last()).toEqual({ method: 'POST', url: '/api/admin/alarms/3/close', body: '{"reason":"other","note":"客户临时停产"}', contentType: 'application/json' })
    keysOk('AlarmCloseBody', JSON.parse(last().body))
  })

  test('关闭（真实故障已处理 + 说明）：说明也带上', async () => {
    await setup(3)
    await click('[data-testid=act-close]'); await click('[data-testid=close-reason-fixed] input')
    await type('[data-testid=close-note]', '更换进气滤芯')
    await click('[data-testid=close-save]')
    expect(JSON.parse(last().body)).toEqual({ reason: 'fixed', note: '更换进气滤芯' })
  })

  test('五种原因和 OpenAPI 的 enum 一致（系统原因不在弹窗里）', async () => {
    await setup(3)
    await click('[data-testid=act-close]')
    const shown = [...document.querySelectorAll('[data-testid^=close-reason-] input')].map((e) => e.value)
    expect(shown).toEqual(['fixed', 'threshold', 'false_alarm', 'commissioning', 'other'])
    expect([...SCHEMAS.AlarmCloseBody.properties.reason.enum].sort()).toEqual([...shown].sort())
  })
})
