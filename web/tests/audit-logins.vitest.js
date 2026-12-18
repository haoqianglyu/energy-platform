// 操作日志：登录行写登录名、系统账号登录默认不列；项目列表手机版把阶段并进项目格。真组件 + 模拟数据。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const calls = vi.hoisted(() => [])
const rows = vi.hoisted(() => ({ list: null, projects: null }))
const asked = vi.hoisted(() => [])
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig(), { mockAdmin } = await import('../src/api/mock.js')
  return { ...m, api: new Proxy({}, { get: (_, k) => async (p) => {
    if (k === 'audit') { calls.push(p); if (rows.list) return { items: rows.list, total: rows.list.length, next_cursor: null, page_size: 20 }
      const { me } = await import('../src/admin/me.js'); return mockAdmin('GET', `/admin/audit?${m.qs ? m.qs(p) : new URLSearchParams(Object.entries(p).filter(([, v]) => v != null))}`, undefined, me.value).json }
    if (k === 'projects') { asked.push(p); const items = rows.projects || [P]; return { items, total: items.length, page: 1, page_size: 20, facets: {} } }
    return k === 'stations' ? [] : { items: [], total: 0 } } }) }
})
import { me } from '../src/admin/me.js'
import Logs from '../src/admin/views/Logs.vue'
import Projects from '../src/admin/views/Projects.vue'

const P = { id: 1, code: 'st-1', name: '一号项目', tenant: { id: 1, name: '客户甲' }, address: '地址', station_type: 'air_compressor', station_type_name: '空压站', status: 'online', online: true,
  agent: { id: 1, name: '服务商', code: 'a', is_direct: false }, created_at: '2026-11-01T00:00:00+08:00', stage: 'lead', stage_name: '跟进', lead_days: 120, lead_overdue: true,
  license: { state: 'active', starts_on: '2026-01-01', ends_on: '2027-01-01', days_left: 60, reminder: null, blocked: false, kind: 'paid', products: ['ops'] } }
const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const mounted = []
async function open(path, comp, role = 'platform_admin') {
  me.value = fixtureMe(role); window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/logs', component: comp }, { path: '/projects', component: comp }, { path: '/:p(.*)*', component: { render: () => null } }] })
  router.push(path); await router.isReady()
  mounted.push(mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })); await settle()
  return router
}
beforeEach(() => { calls.length = asked.length = 0; rows.list = rows.projects = null; vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-11-15T12:00:00+08:00') }) })
afterEach(() => { mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; vi.useRealTimers() })

describe('操作日志', () => {
  const row = (id, o) => ({ id, at: '2026-11-15T10:00:00+08:00', actor_login: 'zhang', actor_role: 'viewer', action: 'auth.login', action_name: '登录', target_type: 'user', target_id: '12', result: 'ok', detail: { remember: false }, ...o })
  test('登录行的对象写登录名，不写「账号 12」；脱敏的平台操作人不漏真名', async () => {
    rows.list = [row(1), row(2, { action: 'auth.login_failed', result: 'failed', actor_login: '', detail: { login: 'li-si' } }),
      row(3, { actor_login: '刻度云平台运维', actor_role: 'platform_admin', detail: { login: 'real-admin' } }), row(4, { action: 'user.disable', detail: {} })]
    await open('/logs', Logs)
    const cell = (id) => $(`audit-row-${id}`).querySelectorAll('td')[5].textContent
    expect([1, 2, 3, 4].map(cell)).toEqual(['zhang', 'li-si', '刻度云平台运维', '账号 12'])
  })
  test('系统账号登录默认不列，勾上才列并写进地址栏；重置后去掉', async () => {
    const router = await open('/logs', Logs)
    expect(calls.at(-1).system == null).toBe(true)
    const n = () => [...document.body.querySelectorAll('[data-testid^="audit-row-"]')].filter((r) => r.textContent.includes('AI 巡检')).length
    expect(n()).toBe(1)   // 登录失败的照常在
    $('logs-system').click(); await settle()
    expect(calls.at(-1).system).toBe(1); expect(router.currentRoute.value.query.system).toBe('1'); expect(n()).toBe(6)
    $('logs-reset').click(); await settle()
    expect(calls.at(-1).system == null).toBe(true); expect(router.currentRoute.value.query.system).toBeUndefined()
  })
  test('搜系统账号又没勾：提醒登录成功的没列', async () => {
    await open('/logs?actor=ai-agent', Logs); expect($('logs-system-hint').textContent).toContain('勾上才看得到'); $('logs-system').click(); await settle(); expect($('logs-system-hint')).toBeNull()
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; await open('/logs?actor=zhang', Logs); expect($('logs-system-hint')).toBeNull()
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''; await open('/logs?actor=ai', Logs); expect($('logs-system-hint')).toBeNull()
  })
  test('从地址栏进来带着勾；不是平台的没有这个勾，参数也不带', async () => {
    await open('/logs?system=1', Logs); expect(calls.at(-1).system).toBe(1); expect($('logs-system').getAttribute('data-state')).toBe('checked')
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    await open('/logs?system=1', Logs, 'agent_admin'); expect($('logs-system')).toBeNull(); expect(calls.at(-1).system == null).toBe(true)
  })
})

test('项目列表手机版：客户、阶段、跟进天数、运行状态、许可都在项目格里，其余列手机上收起', async () => {
  await open('/projects', Projects)
  const sub = $('project-sub-st-1'); expect(sub.className).toContain('sm:hidden')
  for (const t of ['客户甲', '跟进', '已跟进 120 天', '超期', '运行', '正常', $('lic-cell-products').textContent]) expect(sub.textContent).toContain(t)
  expect([...sub.querySelectorAll('[data-slot=badge], .ac-badge')].map((x) => x.textContent.trim())).toEqual(['跟进', '运行', '正常'])
  expect([...$('projects-sort-m').querySelectorAll('button')].map((x) => x.textContent.trim())).toEqual(['年费许可', '创建时间'])
  const tds = [...$('project-row-st-1').children]; expect(tds.filter((t) => !t.className.includes('max-sm:hidden'))).toHaveLength(2)
  const ths = [...document.body.querySelectorAll('thead th')]; expect(ths).toHaveLength(tds.length); expect(ths.filter((t) => !t.className.includes('max-sm:hidden'))).toHaveLength(2)
})
test('项目格里的超期、仅某产品只在该写时写，和电脑上的列一致', async () => {
  rows.projects = [P, { ...P, id: 2, code: 'st-2', lead_overdue: false, lead_days: 3, license: { ...P.license, products: ['ops', 'ai'] } }, { ...P, id: 3, code: 'st-3', stage: 'live', lead_days: null, lead_overdue: false, license: { ...P.license, products: [] } }]
  await open('/projects', Projects)
  const has = (code) => { const sub = $(`project-sub-${code}`), desk = [...$(`project-row-${code}`).children].slice(1).map((t) => t.textContent).join(' ')
    return [sub.textContent, desk].map((t) => [/超期/.test(t), /已跟进/.test(t), /仅/.test(t)]) }
  expect(has('st-1')).toEqual([[true, true, true], [true, true, true]])
  expect(has('st-2')).toEqual([[false, true, false], [false, true, false]])
  expect(has('st-3')).toEqual([[false, false, false], [false, false, false]])
})
test('手机上的两个排序按钮真的排序；客户侧没有创建时间', async () => {
  await open('/projects', Projects)
  const m = (f) => $('projects-sort-m').querySelector(`[data-testid="sort-${f}"]`)
  m('license_end').click(); await settle(); expect(asked.at(-1).sort).toBe('license_end')
  m('created_at').click(); await settle(); expect(asked.at(-1).sort).toBe('-created_at')
  mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
  await open('/projects', Projects, 'viewer'); expect(m('license_end')).not.toBeNull(); expect(m('created_at')).toBeNull()
})
