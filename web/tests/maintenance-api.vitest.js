// 维护窗口的真实请求（二期第 18 段 PR-K，照 alarm-api.vitest.js）：不 mock admin/api.js，只替换 fetch。
// 从界面新建窗口、屏蔽、提前结束，断言实际发出的方法、路径、JSON 请求体（ends_at 带 +08:00；屏蔽不带 station_id / device_id），
// 并按 docs/api/openapi.json 的 MaintWindowBody 核对键（必填都有、不多带：后端 extra="forbid"）；422 window_too_long 的 max_s 从真实响应里取。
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
import Maintenance from '../src/admin/views/Maintenance.vue'

const SCHEMAS = JSON.parse(readFileSync(resolve(__dirname, '../../docs/api/openapi.json'), 'utf8')).components.schemas
const T = (h, m = 0) => new Date(Date.UTC(2026, 10, 27, h - 8, m)).toISOString()
const OFFSET = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+08:00$/
const item = (id, x = {}) => ({ id: String(id), station_id: 3, station_name: '三号站', station_code: 'st-3', rule: 'pressure_low', rule_name: '出口压力低', subject: 'pt-1', severity: 'warning',
  title: `告警 ${id}`, desc: '', value: null, threshold: null, started_at: T(9), ended_at: null, active: true, duration_s: 3600, acked: false, acked_at: null, acked_by: null,
  rule_text: '', can_ack: true, agent_id: null, closed: false, closed_at: null, closed_by: null, close_reason: null, close_note: null,
  assignee: null, assignee_lost: false, device_id: 31, suppressed: false, in_maintenance: false, repeat_count: 0, prev_alarm_id: null, source: 'platform', can_write: true, ...x })
const win = (id, x = {}) => ({ id, station_id: 3, station_code: 'st-3', station_name: '三号站', device_id: null, device_code: null, starts_at: T(8), ends_at: T(20), planned_ends_at: T(20),
  reason: '检修', source_alarm_id: null, created_by_login: 'admin', created_at: T(8), ended_by_login: null, ended_early_at: null, state: 'active', can_write: true, ...x })
let calls, tooLong
const json = (status, body) => ({ ok: status < 400, status, headers: { get: () => 'application/json' }, json: async () => body })
// 假后端：只认这几条路径，别的一律 404（路径拼错就会在界面上变成失败）
function fakeFetch(url, init = {}) {
  const method = init.method || 'GET'
  calls.push({ method, url, body: init.body, contentType: init.headers?.['Content-Type'] })
  const u = new URL(url, 'http://x'), p = u.pathname
  if (method === 'GET' && p === '/api/admin/alarm-counts') return json(200, { open: 1, active: 1, unacked: 1, critical: 0, mine: 0 })
  if (method === 'GET' && p === '/api/stations') return json(200, { stations: [{ id: 3, code: 'st-3', name: '三号站' }] })
  if (method === 'GET' && p === '/api/admin/devices') return json(200, { items: [{ id: 32, code: 'c1', name: '1# 空压机' }], page: 1, page_size: 100, total: 1 })
  if (method === 'GET' && p === '/api/admin/alarms/4') return json(200, { ...item(4), events: [], events_truncated: false, windows: [], prev: null, next: null })
  if (method === 'GET' && p === '/api/admin/maintenance-windows') return json(200, { items: [win(1)], page: 1, page_size: 20, total: 1 })
  if (method === 'POST' && p === '/api/admin/maintenance-windows') {
    if (tooLong) return json(422, { detail: [{ loc: ['body', 'ends_at'], msg: 'window longer than your limit on this project (86400 s)', type: 'window_too_long', max_s: 86400 }], code: 'window_too_long' })
    return json(201, win(9))
  }
  if (method === 'POST' && p === '/api/admin/maintenance-windows/1/end') return json(200, win(1, { state: 'ended', ended_early_at: T(12) }))
  return json(404, { detail: 'not found', code: 'not_found' })
}
const writes = () => calls.filter((c) => c.method !== 'GET')
const last = () => writes().at(-1)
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
async function setup(url, role = 'platform_admin') {
  me.value = { ...fixtureMe(role), username: 'admin' }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/alarms', component: { render: () => null } }, { path: '/alarms/:id(\\d+)', component: AlarmDetail }, { path: '/maintenance', component: Maintenance }] })
  router.push(url); await router.isReady()
  mounted.push(mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })); await settle()
}
const anim = Element.prototype.animate
beforeEach(() => {
  Element.prototype.animate = undefined
  globalThis.localStorage?.removeItem('newco.adminMock')   // 走真实 fetch，不走模拟数据
  calls = []; tooLong = false
  vi.stubGlobal('fetch', vi.fn(async (...a) => fakeFetch(...a)))
})
afterEach(() => { while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = ''; counts.value = null; vi.unstubAllGlobals(); Element.prototype.animate = anim })

describe('维护窗口的真实请求（只替换 fetch）', () => {
  test('列表：GET /api/admin/maintenance-windows?state=active&page_size=20&page=1', async () => {
    await setup('/maintenance')
    const g = calls.filter((c) => c.url.startsWith('/api/admin/maintenance-windows'))
    expect(g.map((c) => c.method)).toEqual(['GET'])
    expect(Object.fromEntries(new URL(g[0].url, 'http://x').searchParams)).toEqual({ state: 'active', page_size: '20', page: '1' })
  })

  test('新建窗口：POST /api/admin/maintenance-windows，{station_id, device_id, ends_at(+08:00), reason}；设备从 GET /api/admin/devices 取', async () => {
    await setup('/maintenance')
    await click('[data-testid=maint-new]')
    await click('[data-testid=maint-station]'); await click('[data-testid=opt-3]')
    expect(calls.some((c) => c.method === 'GET' && c.url === '/api/admin/devices?station_id=3&page_size=100')).toBe(true)
    await click('[data-testid=maint-device]'); await click('[data-testid=opt-32]')
    await click('[data-testid=maint-quick-2h]')
    await type('[data-testid=maint-reason]', '冷站检修')
    await click('[data-testid=maint-save]')
    expect([last().method, last().url, last().contentType]).toEqual(['POST', '/api/admin/maintenance-windows', 'application/json'])
    const b = JSON.parse(last().body)
    expect(b).toMatchObject({ station_id: 3, device_id: 32, reason: '冷站检修' })
    expect(b.ends_at).toMatch(OFFSET)
    keysOk('MaintWindowBody', b)
  })

  test('新建窗口：422 window_too_long 的 max_s 从真实响应里取（detail 数组），显示上限', async () => {
    tooLong = true
    await setup('/maintenance', 'operator')
    await click('[data-testid=maint-new]')
    await click('[data-testid=maint-station]'); await click('[data-testid=opt-3]')
    await type('[data-testid=maint-reason]', 'x')
    await click('[data-testid=maint-save]')
    expect($('[data-testid=maint-error]').textContent).toBe('你在这个项目上最长可以开 24 小时')
  })

  test('屏蔽 2 小时：POST /api/admin/maintenance-windows，只有 {alarm_id, ends_at(+08:00), reason}', async () => {
    await setup('/alarms/4')
    await click('[data-testid=shield-btn]'); await click('[data-testid=shield-2h]')
    await type('[data-testid=shield-reason]', '等厂家上门')
    await click('[data-testid=shield-save]')
    expect([last().method, last().url, last().contentType]).toEqual(['POST', '/api/admin/maintenance-windows', 'application/json'])
    const b = JSON.parse(last().body)
    expect(Object.keys(b)).toEqual(['alarm_id', 'ends_at', 'reason'])
    expect(b).toMatchObject({ alarm_id: 4, reason: '等厂家上门' })
    expect(b.ends_at).toMatch(OFFSET)
    keysOk('MaintWindowBody', b)
    expect(SCHEMAS.MaintWindowBody.properties.alarm_id.anyOf.some((t) => t.type === 'integer')).toBe(true)
  })

  test('提前结束：确认后 POST /api/admin/maintenance-windows/1/end，不带请求体', async () => {
    await setup('/maintenance')
    await click('[data-testid=maint-end-1]')
    expect(writes()).toEqual([])
    await click('[data-testid=end-ok]')
    expect(writes()).toEqual([{ method: 'POST', url: '/api/admin/maintenance-windows/1/end', body: undefined, contentType: undefined }])
  })
})
