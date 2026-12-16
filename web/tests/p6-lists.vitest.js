// P6 项目 / 网关 / 设备台账 / 服务商详情项目页签 / 换服务商下拉（列表分页规范 §8 P6）：真 vue-router（内存历史）+ 真 useServerList / ListPager，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, projects: fw('projects'), gateways: fw('gateways'), devices: fw('devices'), agents: fw('agents'), agent: fw('agent'), users: fw('users'), audit: fw('audit'), project: fw('project'),
    stations: async () => [{ id: 1, code: 'st-1', name: '一号站' }, { id: 2, code: 'st-2', name: '二号站' }], applications: async () => ({ items: [], total: 0 }) } }
})
import { me } from '../src/admin/me.js'
import Projects from '../src/admin/views/Projects.vue'
import Gateways from '../src/admin/views/Gateways.vue'
import Devices from '../src/admin/views/Devices.vue'
import AgentDetail from '../src/admin/views/AgentDetail.vue'
import ChangeAgentDialog from '../src/admin/components/ChangeAgentDialog.vue'

const lic = { state: 'active', starts_on: '2026-01-01', ends_on: '2027-01-01', days_left: 60, reminder: null, blocked: false, kind: 'paid' }
const PJ = Array.from({ length: 45 }, (_, i) => ({ id: i + 1, code: `st-${i}`, name: `项目 ${i}`, tenant: { id: 1, name: '客户' }, address: '地址', station_type: 'air_compressor', station_type_name: '空压站',
  status: 'online', online: true, agent: { id: 1, name: '服务商', code: 'ag-1', is_direct: false }, created_at: '2026-11-01T00:00:00+08:00', license: lic }))
const GW = Array.from({ length: 30 }, (_, i) => ({ id: `gw-${i}`, name: `网关 ${i}`, project: { id: 1, code: 'st-1', name: '一号站' }, tenant_name: '客户', status: i < 5 ? 'offline' : 'online', last_seen_at: null, devices: 2 }))
const AG = Array.from({ length: 10 }, (_, i) => ({ id: i + 1, code: `code-${i}`, name: `服务商 ${i}`, status: 'active', is_direct: false, region_codes: [] }))
const pageOf = (rows, p, extra = {}) => { const size = Number(p.page_size || 20), page = Number(p.page || 1); return { items: rows.slice((page - 1) * size, page * size), page, page_size: size, total: rows.length, ...(p.facets ? extra : {}) } }
const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const last = (fn) => fn.mock.calls.at(-1)[0]
const mounted = []
async function setup(path) {
  const stub = { render: () => null }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects', component: Projects }, { path: '/projects/:id', component: stub }, { path: '/gateways', component: Gateways },
    { path: '/devices', component: Devices }, { path: '/agents/:id', component: AgentDetail }, { path: '/agents', component: stub }] })
  router.push(path); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })
  mounted.push(w); await settle()
  return { w, router, q: () => router.currentRoute.value.query }
}
beforeEach(() => {
  me.value = { ...fixtureMe('platform_admin'), username: 'admin' }
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  api.projects = vi.fn(async (p) => pageOf(PJ, p, { facets: { status: { online: 40, offline: 3, pending: 2 }, license_state: { active: 43, expiring: 2 }, station_type: { air_compressor: 45 } } }))
  api.gateways = vi.fn(async (p) => { const l = p.status ? GW.filter((g) => p.status.split(',').includes(g.status)) : GW; return { ...pageOf(l, p), counts: { online: 25, offline: 5, pending: 0 }, stale_s: 15 } })
  api.devices = vi.fn(async (p) => pageOf([], p, { facets: { kind: {}, station_id: {} } }))
  api.agents = vi.fn(async (p) => pageOf(p.q ? AG.filter((a) => [a.code, a.name, `联系人${a.id}`].some((v) => v.includes(p.q))) : AG, p))   // 后端也按联系人搜（不在选项文字里）
  api.agent = vi.fn(async (id) => ({ id: +id, code: 'ag-9', name: '服务商九', status: 'active', region_codes: [], project_count: 12, user_count: 0, created_at: '2026-11-01T00:00:00+08:00' }))
  api.users = vi.fn(async (p) => ({ ...pageOf([], p), role_names: {} }))
  api.audit = vi.fn(async () => ({ items: [], next_cursor: null }))
  api.project = vi.fn(async () => ({}))
})
afterEach(() => { while (mounted.length) mounted.pop().unmount(); document.body.innerHTML = '' })

describe('项目列表', () => {
  test('首屏带 facets；统计卡和提醒来自 facets；翻页发请求、地址栏写 page', async () => {
    const { w, q } = await setup('/projects')
    expect(api.projects.mock.calls[0][0]).toMatchObject({ page: 1, page_size: 20, facets: 'stage,status,license_state,station_type' })   // P1-08 加了阶段
    expect(w.findAll('[data-testid^="project-row-"]').length).toBe(20)
    expect(w.find('[data-testid="license-remind"]').text()).toContain('2')
    await w.findAll('button').find((b) => b.attributes('aria-label') === '下一页').trigger('click'); await settle()
    expect(last(api.projects)).toMatchObject({ page: 2 })
    expect(q().page).toBe('2')
  })
  test('地址栏筛选（运营概览跳过来）→ 第一次请求就带 status / license_state / agent_id / q', async () => {
    await setup('/projects?status=offline&license_state=expiring,grace&agent_id=3&q=杭州')
    expect(api.projects.mock.calls[0][0]).toMatchObject({ status: 'offline', license_state: 'expiring,grace', agent_id: '3', q: '杭州' })
  })
  test('点表头按名称排序发请求', async () => {
    const { w, q } = await setup('/projects')
    await w.find('[data-testid="sort-name"]').trigger('click'); await settle()
    expect(last(api.projects)).toMatchObject({ sort: 'name', page: 1 })
    expect(q().sort).toBe('name')
  })
})

describe('网关状态', () => {
  test('页签数量来自 counts；切状态页签发请求但 counts 不变', async () => {
    const { w, q } = await setup('/gateways')
    expect(w.find('[data-testid="gw-seg-offline"]').text()).toContain('5')
    expect(w.find('[data-testid="gw-seg-all"]').text()).toContain('全部')
    await w.find('[data-testid="gw-seg-offline"]').trigger('click'); await settle()
    expect(last(api.gateways)).toMatchObject({ status: 'offline', page: 1 })
    expect(q().status).toBe('offline')
    expect(w.find('[data-testid="gw-seg-online"]').text()).toContain('25')
    expect(w.findAll('[data-testid^="gw-row-"]').length).toBe(5)
  })
  test('程序版本：有就显示，没报过显示 —；手机卡片没报过不出这一行；抽屉里两种都写明', async () => {
    api.gateways = vi.fn(async (p) => ({ ...pageOf([{ ...GW[0], sw_version: '0.3.0' }, { ...GW[1], sw_version: null }], p), counts: { online: 0, offline: 2, pending: 0 }, stale_s: 15 }))
    const { w, router } = await setup('/gateways')
    expect(w.find('[data-testid="gw-sw-gw-0"]').text()).toBe('0.3.0')
    expect(w.find('[data-testid="gw-sw-gw-1"]').text()).toBe('—')
    expect(w.find('[data-testid="gw-card-gw-0"]').text()).toContain('程序版本 0.3.0')
    expect(w.find('[data-testid="gw-card-gw-1"]').text()).not.toContain('程序版本')
    await router.replace('/gateways?open=gw-0'); await settle()
    expect(document.querySelector('[data-testid="drawer-sw-version"]').textContent).toBe('0.3.0')
    await router.replace('/gateways?open=gw-1'); await settle()
    expect(document.querySelector('[data-testid="drawer-sw-version"]').textContent).toBe('网关还没报过')
  })
})

describe('设备台账', () => {
  test('?gateway_id= 进第一次请求；旧链接 ?gateway= 换成 gateway_id', async () => {
    await setup('/devices?gateway_id=gw-1')
    expect(api.devices.mock.calls[0][0]).toMatchObject({ gateway_id: 'gw-1', facets: 'kind,station_id' })
    api.devices.mockClear()
    const { q } = await setup('/devices?gateway=gw-2')
    expect(q().gateway_id).toBe('gw-2')
    expect(last(api.devices)).toMatchObject({ gateway_id: 'gw-2' })
  })
})

describe('服务商详情 · 项目页签', () => {
  test('按 agent_id 服务端分页（每页 10），徽标用 project_count（搜索时不变），搜索发请求', async () => {
    const { w } = await setup('/agents/9')
    expect(api.projects.mock.calls[0][0]).toMatchObject({ agent_id: '9', page: 1, page_size: 10 })
    expect(w.find('[data-testid="tab-projects"]').text()).toContain('12')
    expect(w.findAll('[data-testid^="agent-project-st-"]').length).toBe(10)
    await w.find('[data-testid="agent-project-search"]').setValue('二号'); await new Promise((r) => setTimeout(r, 350)); await settle()
    expect(last(api.projects)).toMatchObject({ agent_id: '9', q: '二号', page: 1 })
  })
})

describe('换服务商下拉', () => {
  test('输入后发 q 远程请求；按联系人命中的项（选项文字里没有搜索词）照样显示', async () => {
    // 弹窗动画：happy-dom 的 Animation.cancel 会抛 AbortError（未处理），同 p3：让 motion 走 JS 动画
    const anim = Element.prototype.animate; Element.prototype.animate = undefined
    try {
    const w = mount(ChangeAgentDialog, { props: { open: false, project: { id: 1, code: 'st-1', name: '一号站', agent: { id: 1, name: '服务商 0' } } }, attachTo: document.body })
    mounted.push(w)
    await w.setProps({ open: true }); await settle()
    document.querySelector('[data-testid="change-agent-to"]').click(); await settle()
    const input = document.querySelector('[data-slot="combobox-content"] input')
    input.value = '联系人8'; input.dispatchEvent(new Event('input', { bubbles: true }))
    await new Promise((r) => setTimeout(r, 320)); await settle()
    expect(last(api.agents)).toMatchObject({ view: 'brief', q: '联系人8', status: 'active' })
    const opt = document.querySelector('[data-testid="opt-8"]')
    expect(opt).not.toBeNull()
    expect(opt.hidden || opt.style.display === 'none').toBe(false)
    expect(opt.textContent).toContain('服务商 7')
    } finally { Element.prototype.animate = anim }
  })
})
