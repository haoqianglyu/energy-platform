// P5 代理商 / 账号 / 报备单（列表分页规范 §8 P5）：真 vue-router（内存历史）+ 真 useServerList / ListPager，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({ agents: null, users: null, applications: null }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: { ...m.api, agents: (...a) => api.agents(...a), users: (...a) => api.users(...a), applications: (...a) => api.applications(...a), stations: async () => [] } }
})
import { me } from '../src/admin/me.js'
import Agents from '../src/admin/views/Agents.vue'
import Users from '../src/admin/views/Users.vue'
import { pending, refreshPending } from '../src/admin/pending.js'

const AG = Array.from({ length: 45 }, (_, i) => ({ id: i + 1, code: `ag-${i}`, name: `代理商 ${i}`, region_codes: ['330100'], status: 'active', is_direct: false, project_count: 1, user_count: 1, created_at: '2026-11-01T00:00:00+08:00' }))
const US = Array.from({ length: 30 }, (_, i) => ({ id: i + 1, login: `u${i}`, display_name: `用户 ${i}`, status: 'active', grants: Array.from({ length: 5 }, (_, j) => ({ id: i * 10 + j, role: 'viewer', role_name: '巡查员', station_id: j + 1, station_name: `站 ${j}` })) }))
const pageOf = (rows, p, extra = {}) => { const size = Number(p.page_size || 20), page = Number(p.page || 1); return { items: rows.slice((page - 1) * size, page * size), page, page_size: size, total: rows.length, ...(p.facets ? extra : {}) } }
const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const mounted = []
async function setup(path) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/agents', component: Agents }, { path: '/agents/:id', component: { render: () => null } }, { path: '/users', component: Users }] })
  router.push(path); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })
  mounted.push(w); await settle()
  return { w, router, q: () => router.currentRoute.value.query }
}
beforeEach(() => {
  me.value = { ...fixtureMe('platform_admin'), username: 'admin' }
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  api.agents = vi.fn(async (p) => pageOf(AG, p, { facets: { status: { active: 45 }, province: { 330000: 45 } }, summary: { agents: 45, active: 45, disabled: 0, projects: 45, direct_projects: 0, users: 45 } }))
  api.users = vi.fn(async (p) => ({ ...pageOf(US, p, { facets: { role: { viewer: 30 } }, total_all: 30 }), role_names: { viewer: '巡查员' } }))
  api.applications = vi.fn(async (p) => ({ items: [], page: 1, page_size: Number(p.page_size || 20), total: 7 }))
})
afterEach(() => { while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = '' })

describe('代理商列表', () => {
  test('首屏带 facets + summary；翻页发请求、地址栏写 page；统计卡来自 summary', async () => {
    const { w, q } = await setup('/agents')
    const first = api.agents.mock.calls.map((c) => c[0]).find((p) => p.facets)
    expect(first).toMatchObject({ page: 1, page_size: 20, facets: 'status,province', summary: 1 })
    expect(w.findAll('[data-testid^="agent-row-"]').length).toBe(20)
    expect(w.text()).toContain('45')
    const next = w.findAll('button').find((b) => b.attributes('aria-label') === '下一页')
    await next.trigger('click'); await settle()
    expect(api.agents.mock.calls.at(-1)[0]).toMatchObject({ page: 2 })
    expect(q().page).toBe('2')
  })
  test('地址栏带筛选进来 → 第一次请求就带 status / province / q', async () => {
    await setup('/agents?status=active&province=330000&q=杭州')
    expect(api.agents.mock.calls[0][0]).toMatchObject({ status: 'active', province: '330000', q: '杭州' })
  })
})

describe('账号列表', () => {
  test('按账号分页：一个有 5 条授权的账号只占一行；角色页签数量来自 facets', async () => {
    const { w } = await setup('/users')
    expect(api.users.mock.calls[0][0]).toMatchObject({ page: 1, facets: 'role' })
    expect(w.findAll('tbody tr').length).toBe(20)
    expect(w.find('[data-testid="role-all"]').text()).toContain('30')
    await w.find('[data-testid="role-viewer"]').trigger('click'); await settle()
    expect(api.users.mock.calls.at(-1)[0]).toMatchObject({ role: 'viewer', page: 1 })
  })
})

test('侧栏待审核角标读 total（page_size=1）', async () => {
  await refreshPending()
  expect(api.applications).toHaveBeenCalledWith({ status: 'pending', page_size: 1 })
  expect(pending.value).toBe(7)
})

test('账号列表：旧搜索的响应晚到，不覆盖新搜索的「全部」计数（只认最后一次请求）', async () => {
  const { w } = await setup('/users')
  const late = []
  api.users = vi.fn((p) => new Promise((res) => {
    const r = { ...pageOf(US, p, { facets: { role: { viewer: 1 } }, total_all: p.q === 'old' ? 99 : 3 }), role_names: { viewer: '巡查员' } }
    if (p.q === 'old') late.push(() => res(r)); else res(r)
  }))
  const input = w.find('input[aria-label="搜索账号"]')
  await input.setValue('old'); await new Promise((r) => setTimeout(r, 350)); await settle()
  await input.setValue('new'); await new Promise((r) => setTimeout(r, 350)); await settle()
  expect(api.users.mock.calls.map(([p]) => p.q)).toEqual(['old', 'new'])
  late.forEach((f) => f()); await settle()
  expect(w.text()).toMatch(/全部\s*3/)
  expect(w.text()).not.toMatch(/全部\s*99/)
})
