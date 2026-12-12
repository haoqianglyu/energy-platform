// P1-08 项目阶段（前端）：阶段列与筛选、阶段条按钮权限、两个对话框提交、审核抽屉按开关显隐许可日期、登记网关的项目下拉、
// 「未开通」文案、跟进超期标记、跟进阶段的设备配置说明、模拟数据的签约 / 交付 / 开关。真组件 + 真路由，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
// 运营概览的 ECharts：happy-dom 没有 canvas，换成空壳（这里只测页面接线）
vi.mock('../src/admin/charts.js', () => ({ init: () => ({ setOption() {}, dispose() {}, resize() {}, getZr: () => ({ on() {} }) }) }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  // 没 stub 的接口一律给空结果，不发真请求（pending / support 这类旁路调用）
  return { ...m, api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.resolve({ items: [], total: 0, counts: {} })) }) }
})
import { me } from '../src/admin/me.js'
import Projects from '../src/admin/views/Projects.vue'
import Applications from '../src/admin/views/Applications.vue'
import Overview from '../src/admin/views/Overview.vue'
import ProjectDetail from '../src/admin/views/ProjectDetail.vue'
import StageBar from '../src/admin/components/StageBar.vue'
import RegisterGatewayDialog from '../src/admin/components/RegisterGatewayDialog.vue'
import LicenseBadge from '../src/admin/components/LicenseBadge.vue'
import LicenseCard from '../src/admin/components/LicenseCard.vue'
import DeviceConfigTab from '../src/admin/components/DeviceConfigTab.vue'
import { bannerFor, daysText, LIC_LABEL } from '../src/license.js'
import { mockAdmin, _mockTestDb } from '../src/api/mock.js'
import { ApiError } from '../src/admin/api.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const type = async (el, v) => { el.value = v; el.dispatchEvent(new Event('input')); await settle() }
const asRole = (role, extra = {}) => { me.value = { ...fixtureMe(role), ...extra } }
const lic = { state: 'active', starts_on: '2026-01-01', ends_on: '2027-01-01', days_left: 60, reminder: null, blocked: false, kind: 'paid' }
const P = (id, stage, o = {}) => ({ id, code: `st-${id}`, name: `项目 ${id}`, tenant: { id: 1, name: '客户' }, address: '地址', station_type: 'air_compressor', station_type_name: '空压站',
  status: 'pending', online: false, agent: { id: 1, name: '服务商', code: 'ag-1', is_direct: false }, created_at: '2026-11-01T00:00:00+08:00', license: lic,
  stage, stage_name: { lead: '跟进', signed: '已签合同', delivered: '已交付' }[stage], stage_since: '2026-08-01T00:00:00+08:00', signed_on: null, delivered_on: null,
  lead_days: null, lead_overdue: false, ...o })
const page = (items, p = {}, extra = {}) => ({ items, page: 1, page_size: Number(p.page_size || 20), total: items.length, ...(p.facets ? extra : {}) })
const mounted = []
async function route(path, comp, routes = [], pattern = path.split('?')[0]) {
  const stub = { render: () => null }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: pattern, component: comp }, ...routes, { path: '/:p(.*)*', component: stub }] })
  router.push(path); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })
  mounted.push(w); await settle(); return { w, router }
}
const mnt = async (C, props) => { const w = mount(C, { props, attachTo: document.body }); mounted.push(w); await settle(); return w }
// DeviceConfigTab 读写地址栏的 ?gw= / ?page=（P1-10），要挂一个路由
const mntR = async (C, props) => {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  router.push('/'); await router.isReady()
  const w = mount(C, { props, attachTo: document.body, global: { plugins: [router] } }); mounted.push(w); await settle(); return w
}
let anim
beforeEach(() => {
  for (const k of Object.keys(api)) delete api[k]
  Object.values(toast).forEach((f) => f.mockReset())
  asRole('platform_admin', { username: 'admin' })
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
})
afterEach(() => { while (mounted.length) { try { mounted.pop().unmount() } catch { /* 已卸载 */ } } document.body.innerHTML = ''; Element.prototype.animate = anim })

describe('项目列表：阶段列与筛选', () => {
  const ROWS = [P(1, 'lead', { lead_days: 120, lead_overdue: true }), P(2, 'lead', { lead_days: 12 }), P(3, 'signed', { signed_on: '2026-12-01' }), P(4, 'delivered', { status: 'online' })]
  beforeEach(() => { api.projects = vi.fn(async (p) => page(ROWS, p, { facets: { stage: { lead: 2, signed: 1, delivered: 1 }, status: { pending: 3, online: 1 }, license_state: { active: 4 }, station_type: { air_compressor: 4 } } })) })
  test('表头有「阶段」和「运行状态」，不再有单独的「状态」；跟进写已跟进 N 天，超期（后端 lead_overdue）标出', async () => {
    const { w } = await route('/projects', Projects)
    const heads = w.findAll('th').map((x) => x.text())
    expect(heads).toContain('阶段'); expect(heads).toContain('运行状态'); expect(heads).not.toContain('状态')
    expect($('stage-cell-st-1').textContent).toContain('跟进'); expect($('stage-cell-st-1').textContent).toContain('已跟进 120 天')
    expect($('stage-cell-st-1').querySelector('[data-overdue="1"]')).not.toBeNull()
    expect($('stage-cell-st-2').textContent).toContain('已跟进 12 天')
    expect($('stage-cell-st-2').querySelector('[data-overdue]')).toBeNull()   // 天数不在前端比，只认 lead_overdue
    expect($('stage-cell-st-3').textContent.trim()).toBe('已签合同'); expect($('stage-cell-st-4').textContent.trim()).toBe('已交付')
  })
  test('阶段筛选：facets 带 stage，点选「跟进」发 stage=lead；地址栏 ?stage= 首次请求就带上；运行状态筛选改名', async () => {
    const { w, router } = await route('/projects', Projects)
    expect(api.projects.mock.calls[0][0].facets.split(',')).toContain('stage')
    expect($('facet-status').textContent).toContain('运行状态')
    await w.find('[data-testid="facet-stage"]').trigger('click'); await settle()
    expect($('opt-stage-lead').textContent).toContain('跟进'); expect($('opt-stage-lead').textContent).toContain('2')
    $('opt-stage-lead').click(); await settle()
    expect(api.projects.mock.calls.at(-1)[0]).toMatchObject({ stage: 'lead', page: 1 })
    expect(router.currentRoute.value.query.stage).toBe('lead')
    api.projects.mockClear()
    await route('/projects?stage=signed,delivered', Projects)
    expect(api.projects.mock.calls[0][0]).toMatchObject({ stage: 'signed,delivered' })
  })
  test('「重置」把阶段筛选也清掉', async () => {
    const { w, router } = await route('/projects?stage=lead', Projects)
    expect(api.projects.mock.calls[0][0]).toMatchObject({ stage: 'lead' })
    await w.findAll('button').find((b) => b.text().startsWith('重置')).trigger('click'); await settle()
    expect(api.projects.mock.calls.at(-1)[0].stage || '').toBe('')
    expect(router.currentRoute.value.query.stage).toBeUndefined()
  })
})

describe('项目详情阶段条', () => {
  test.each([
    ['platform_admin', 'lead', 'stage-sign'], ['platform_admin', 'signed', 'stage-deliver'], ['platform_admin', 'delivered', null],
    ['agent_admin', 'lead', null], ['agent_admin', 'signed', null], ['tenant_admin', 'lead', null], ['viewer', 'signed', null],
  ])('%s 看 %s 阶段：按钮 %s', async (role, stage, btn) => {
    asRole(role)
    await mnt(StageBar, { project: P(9, stage) })
    expect($('stage-bar').dataset.stage).toBe(stage)
    expect(document.body.querySelector('[aria-current="step"]').dataset.testid).toBe(`stage-step-${stage}`)
    for (const b of ['stage-sign', 'stage-deliver']) expect(!!$(b), b).toBe(b === btn)
  })
  test('合同编号：有值才出整行（客户侧接口没有这个字段，不留空标签）；超期提示只在跟进阶段', async () => {
    await mnt(StageBar, { project: P(9, 'signed', { contract_no: 'HT-1', signed_on: '2026-12-01' }) })
    expect($('stage-contract').textContent).toContain('HT-1'); expect($('stage-sub-signed').textContent).toBe('2026-12-01')
    document.body.innerHTML = ''
    asRole('tenant_admin')
    await mnt(StageBar, { project: P(9, 'lead', { lead_days: 100, lead_overdue: true }) })
    expect($('stage-contract')).toBeNull(); expect(document.body.textContent).not.toContain('合同编号')
    expect($('stage-overdue')).not.toBeNull(); expect($('stage-sub-lead').textContent).toBe('已跟进 100 天')
  })
  test('标记已签合同：填合同编号、站码确认后提交，请求体带签约日期和许可起止日期，成功后通知父组件', async () => {
    api.signProject = vi.fn(async () => ({ stage: 'signed' }))
    const w = await mnt(StageBar, { project: P(9, 'lead') })
    $('stage-sign').click(); await settle()
    expect($('sign-dialog')).not.toBeNull(); expect($('stage-ok').disabled).toBe(true)
    await type($('sign-contract'), ' HT-2026-9 ')
    expect($('stage-ok').disabled).toBe(true)   // 还差站码
    await type($('stage-confirm'), 'st-9')
    $('stage-ok').click(); await settle()
    expect(api.signProject).toHaveBeenCalledOnce()
    const [id, b] = api.signProject.mock.calls[0]
    expect(id).toBe(9)
    expect(b).toMatchObject({ contract_no: 'HT-2026-9', confirm: 'st-9' })
    expect(b.signed_on).toMatch(/^\d{4}-\d{2}-\d{2}$/); expect(b.license_starts_on).toBe(b.signed_on); expect(b.license_ends_on > b.license_starts_on).toBe(true)
    expect(w.emitted('changed')).toHaveLength(1); expect($('sign-dialog')).toBeNull()
  })
  test('标记已交付：没有网关在线时原话提示后端的 warning，但照样标记', async () => {
    api.deliverProject = vi.fn(async () => ({ stage: 'delivered', warning_code: 'no_gateway_online', warning: '还没有网关在线' }))
    const w = await mnt(StageBar, { project: P(9, 'signed', { signed_on: '2026-12-01' }) })
    $('stage-deliver').click(); await settle()
    await type($('stage-confirm'), 'st-9')
    $('stage-ok').click(); await settle()
    expect(api.deliverProject.mock.calls[0][1]).toMatchObject({ confirm: 'st-9' })
    expect(api.deliverProject.mock.calls[0][1].delivered_on).toMatch(/^\d{4}-\d{2}-\d{2}$/)
    expect(toast.warning.mock.calls[0][0]).toContain('还没有网关在线'); expect(toast.success).not.toHaveBeenCalled()
    expect(w.emitted('changed')).toHaveLength(1)
  })
  test('提交失败：对话框不关，显示后端原话', async () => {
    api.signProject = vi.fn(async () => { throw new ApiError(400, '合同编号、签约日期、许可起止日期都要填，到期日不能早于起始日') })
    const w = await mnt(StageBar, { project: P(9, 'lead') })
    $('stage-sign').click(); await settle()
    await type($('sign-contract'), 'HT'); await type($('stage-confirm'), 'st-9')
    $('stage-ok').click(); await settle()
    expect($('stage-error').textContent).toContain('合同编号'); expect(w.emitted('changed')).toBeUndefined()   // 不是阶段冲突，不重取
  })
})

describe('阶段对话框的边角', () => {
  test('防重复提交：在途时再点不会发第二次', async () => {
    let done
    api.signProject = vi.fn(() => new Promise((r) => { done = r }))
    await mnt(StageBar, { project: P(9, 'lead') })
    $('stage-sign').click(); await settle()
    await type($('sign-contract'), 'HT'); await type($('stage-confirm'), 'st-9')
    $('stage-ok').click(); await settle()
    expect($('stage-ok').disabled).toBe(true)
    $('stage-ok').click(); $('stage-confirm').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' })); await settle()
    expect(api.signProject).toHaveBeenCalledOnce()
    done({ stage: 'signed' }); await settle()
  })
  test('交付日期早于签约日期：前端先拦，按钮不可点', async () => {
    api.deliverProject = vi.fn()
    await mnt(StageBar, { project: P(9, 'signed', { signed_on: '2099-01-01' }) })
    $('stage-deliver').click(); await settle()
    await type($('stage-confirm'), 'st-9')
    expect(document.body.textContent).toContain('交付日期不能早于签约日期 2099-01-01')
    expect($('stage-ok').disabled).toBe(true)
    $('stage-ok').click(); await settle()
    expect(api.deliverProject).not.toHaveBeenCalled()
  })
  test('网络失败（TypeError）：框不关、显示原因，再点能重试成功', async () => {
    api.signProject = vi.fn().mockRejectedValueOnce(new TypeError('Failed to fetch')).mockResolvedValueOnce({ stage: 'signed' })
    const w = await mnt(StageBar, { project: P(9, 'lead') })
    $('stage-sign').click(); await settle()
    await type($('sign-contract'), 'HT'); await type($('stage-confirm'), 'st-9')
    $('stage-ok').click(); await settle()
    expect($('stage-error').textContent).toContain('Failed to fetch'); expect($('sign-dialog')).not.toBeNull(); expect(w.emitted('changed')).toBeUndefined()
    $('stage-ok').click(); await settle()
    expect(api.signProject).toHaveBeenCalledTimes(2); expect($('sign-dialog')).toBeNull(); expect(w.emitted('changed')).toHaveLength(1)
  })
  test('409 state_changed（别人已标记）：框里显示原话，同时通知父组件重取', async () => {
    api.signProject = vi.fn(async () => { throw new ApiError(409, '项目不在跟进阶段（已签合同或已交付）', 'state_changed') })
    const w = await mnt(StageBar, { project: P(9, 'lead') })
    $('stage-sign').click(); await settle()
    await type($('sign-contract'), 'HT'); await type($('stage-confirm'), 'st-9')
    $('stage-ok').click(); await settle()
    expect($('stage-error').textContent).toContain('项目不在跟进阶段'); expect(w.emitted('changed')).toHaveLength(1)
    expect($('sign-dialog')).not.toBeNull()
  })
})

describe('审核抽屉：按 features.project_stage_flow 显隐许可日期', () => {
  const APP = { id: 7, status: 'pending', agent_id: 3, agent: { id: 3, name: '服务商甲', code: 'ag-3' }, customer_name: '客户甲', project_name: '甲 1 号站', credit_code: null, address: '地址',
    city_code: '330110', station_type: 'air_compressor', station_type_name: '空压站', contact_name: null, contact_phone: null, note: null, flags: {}, created_at: '2026-12-04T07:00:00Z',
    updated_at: '2026-12-04T07:00:00Z', reviewed_at: null, submitted_by_login: 'x', station_code: null }
  beforeEach(() => {
    Object.assign(api, { applications: async () => ({ ...page([APP]), facets: { status: { pending: 1 } }, summary: { pending: 1 } }), application: async () => APP, agents: async () => ({ items: [] }),
      approveApplication: vi.fn(async () => ({ ...APP, status: 'approved', station_code: 'st-x' })) })
  })
  async function approve(flow) {
    asRole('platform_admin', flow == null ? {} : { features: { project_stage_flow: flow } })
    await route('/projects/applications', Applications)
    $('app-row-7').click(); await settle()
    $('app-approve').click(); await settle()
  }
  test('开：没有许可日期，说明写「跟进」，通过时不带日期', async () => {
    await approve(true)
    expect($('approve-license')).toBeNull()
    expect($('approve-desc').textContent).toContain('跟进')
    $('act-ok').click(); await settle()
    expect(api.approveApplication.mock.calls[0]).toEqual([7, null])
  })
  test.each([[false], [null]])('关（%s，含 me 里没有 features）：照旧要许可起止日期', async (flow) => {
    await approve(flow)
    expect($('approve-license')).not.toBeNull()
    expect($('approve-desc').textContent).not.toContain('跟进')
    $('act-ok').click(); await settle()
    const c = api.approveApplication.mock.calls[0]
    expect(c.length).toBe(4); expect(c[2]).toMatch(/^\d{4}-\d{2}-\d{2}$/); expect(c[3] > c[2]).toBe(true)
  })
})

describe('登记网关：项目下拉只列已签合同和已交付', () => {
  test('按 view=brief&stage=signed,delivered 取，选项来自接口', async () => {
    api.assets = async () => ({ items: [] })
    api.projects = vi.fn(async () => ({ items: [{ id: 3, code: 'st-3', name: '已签站', stage: 'signed' }, { id: 4, code: 'st-4', name: '已交付站', stage: 'delivered' }], total: 2 }))
    const w = await mnt(RegisterGatewayDialog, { open: false })
    await w.setProps({ open: true }); await settle()
    expect(api.projects).toHaveBeenCalledWith(expect.objectContaining({ view: 'brief', stage: 'signed,delivered' }))
    expect(w.vm.$.setupState.projOpts.map((o) => o.value)).toEqual(['3', '4'])
  })
})

describe('许可「未开通」', () => {
  const NA = { state: 'not_activated', starts_on: null, ends_on: null, days_left: null, reminder: null, blocked: false, kind: null }
  test('徽标文字、剩余天数一栏、看板不出横幅', async () => {
    const w = await mnt(LicenseBadge, { lic: NA, days: true })
    expect(w.find('[data-lic=not_activated]').text()).toBe('未开通')
    expect(w.text()).toContain('签合同后开通'); expect(w.text()).not.toContain('没有许可')
    expect(w.find('[data-lic=not_activated]').classes().join(' ')).not.toContain('text-destructive')
    expect(LIC_LABEL.not_activated).toBe('未开通'); expect(daysText(NA)).toBe('签合同后开通')
    for (const roles of [[], ['site_manager'], ['tenant_admin']]) expect(bannerFor(NA, roles)).toBeNull()
    expect(bannerFor({ ...NA, state: 'suspended' }, [])).not.toBeNull()   // 已停服的照旧出
  })
  test('许可卡片：一句话说明，不出起止日期，平台管理员也没有续费按钮', async () => {
    api.projectLicense = async () => ({ ...NA, station_id: 9, code: 'st-9', name: 'x', history: [] })
    await mnt(LicenseCard, { project: P(9, 'lead') })
    expect($('lic-not-activated').textContent).toContain('标记已签合同')
    expect($('lic-renew')).toBeNull(); expect($('lic-起始日')).toBeNull()
  })
})

describe('运营概览：跟进超期', () => {
  const OV = { generated_at: '2026-12-09T08:00:00+08:00', summary: { applications_pending: 0, gateways_offline: 0, licenses_expiring_30d: 0, alarms_critical_active: 0 },
    alarms: { from: '2026-11-10', to: '2026-12-09', days: [], top: [] }, gateways: { days: [], offline: 0, total: 0 }, licenses: { expiring: 0, grace: 0, suspended: 0, soonest: [] }, projects: { by_status: [] } }
  test('只列 lead_overdue 的项目，待办一行带超期数，未开通数来自 facets', async () => {
    api.overview = async () => OV
    api.projects = vi.fn(async (p) => page([P(1, 'lead', { lead_days: 130, lead_overdue: true }), P(2, 'lead', { lead_days: 95 }), P(3, 'lead', { lead_days: 200, lead_overdue: true })], p, { facets: { license_state: { not_activated: 3 } } }))
    await route('/overview', Overview)
    expect(api.projects.mock.calls[0][0]).toMatchObject({ stage: 'lead', facets: 'license_state' })
    expect($('ov-leads-link').textContent).toContain('共 3 个'); expect($('ov-leads-link').textContent).toContain('2 个超过提醒天数')
    expect([...$('ov-leads-overdue').querySelectorAll('a')].map((a) => a.dataset.testid)).toEqual(['ov-lead-st-3', 'ov-lead-st-1'])   // 按天数从多到少
    // 待办链到全部跟进项目（列表筛不出只超期的），所以数字是跟进总数，超期数写在后半句
    expect($('ov-sum-lead').textContent).toContain('3 个项目跟进中'); expect($('ov-sum-lead').textContent).toContain('2 个超过提醒天数')
    expect($('ov-sum-lead').getAttribute('href') || '').toContain('stage=lead')
    expect($('ov-leads-truncated')).toBeNull()
    expect($('ov-lic-not-activated').textContent).toContain('3')
  })
  test('没有跟进中的项目：整块不出，待办里也没有这一项', async () => {
    api.overview = async () => OV
    api.projects = async (p) => page([], p, { facets: { license_state: {} } })
    await route('/overview', Overview)
    expect($('ov-leads')).toBeNull(); expect($('ov-sum-lead')).toBeNull()
  })
  test('跟进项目一直没回：概览主体照出，刷新按钮不卡在忙碌，跟进块不出', async () => {
    api.overview = async () => OV
    api.projects = () => new Promise(() => {})
    await route('/overview', Overview)
    expect($('ov-summary').textContent).toContain('个项目登记待审')
    expect($('ov-projects')).not.toBeNull(); expect($('ov-refresh').disabled).toBe(false)
    expect($('ov-leads')).toBeNull(); expect($('ov-leads-err')).toBeNull(); expect(document.body.textContent).not.toContain('加载失败（')
  })
  test('跟进项目取失败：只在这一块写「跟进项目加载失败」并可重试，概览不报加载失败', async () => {
    api.overview = async () => OV
    let fail = true
    api.projects = vi.fn(async (p) => { if (fail) throw new ApiError(500, 'boom'); return page([P(1, 'lead', { lead_days: 130, lead_overdue: true })], p) })
    await route('/overview', Overview)
    expect($('ov-summary').textContent).toContain('个项目登记待审'); expect(document.body.textContent).not.toContain('加载失败（')
    expect($('ov-leads-err').textContent).toContain('跟进项目加载失败'); expect($('ov-leads')).toBeNull()
    fail = false
    $('ov-leads-retry').click(); await settle()
    expect($('ov-leads-err')).toBeNull(); expect($('ov-leads-overdue').textContent).toContain('已跟进 130 天')
  })
  test('超过 50 页：标出只统计了一部分', async () => {
    api.overview = async () => OV
    api.projects = vi.fn(async (p) => ({ items: Array.from({ length: 100 }, (_, i) => P(p.page * 1000 + i, 'lead', { lead_days: 10 })), page: p.page, page_size: 100, total: 6000 }))
    await route('/overview', Overview)
    expect(api.projects).toHaveBeenCalledTimes(50)
    expect($('ov-leads-truncated').textContent).toContain('只统计了前 5000 个')
    expect($('ov-leads-link').textContent).toContain('共 6000 个')
    // 前 5000 个里没有超期的：不能说「没有超过提醒天数的项目」
    expect($('ov-leads-none').textContent).toContain('已取的前 5000 个里没有超过提醒天数的'); expect(document.body.textContent).not.toContain('没有超过提醒天数的项目')
  })
  test('超过 50 页且有超期：待办和计数都写「前 N 个里」', async () => {
    api.overview = async () => OV
    api.projects = vi.fn(async (p) => ({ items: Array.from({ length: 100 }, (_, i) => P(p.page * 1000 + i, 'lead', { lead_days: 100, lead_overdue: p.page === 1 && i < 2 })), page: p.page, page_size: 100, total: 6000 }))
    await route('/overview', Overview)
    expect($('ov-sum-lead').textContent).toContain('已取的前 5000 个里 2 个超过提醒天数')
    expect($('ov-leads-link').textContent).toContain('前 5000 个里 2 个超过提醒天数')
  })
  // 可控的 api.projects：每次调用挂起，手动放行
  const pending = () => { const calls = []; const fn = vi.fn((p) => new Promise((r) => calls.push({ p, r }))); return { fn, calls } }
  test('旧一轮晚回来不盖新结果：刷新后先回的新结果留着', async () => {
    api.overview = async () => OV
    const c = pending(); api.projects = c.fn
    const { w } = await route('/overview', Overview)
    $('ov-refresh').click(); await settle()
    expect(c.calls).toHaveLength(2)
    c.calls[1].r(page([P(2, 'lead', { lead_days: 200, lead_overdue: true })], { facets: 1 })); await settle()
    c.calls[0].r(page([P(1, 'lead', { lead_days: 150, lead_overdue: true }), P(3, 'lead', { lead_days: 120, lead_overdue: true })], { facets: 1 })); await settle()
    expect($('ov-leads-link').textContent).toContain('共 1 个')
    expect([...$('ov-leads-overdue').querySelectorAll('a')].map((a) => a.dataset.testid)).toEqual(['ov-lead-st-2'])
    w.unmount(); mounted.pop()
  })
  test('刷新或离开页面后，旧一轮不再取后面的页', async () => {
    api.overview = async () => OV
    const full = (n) => ({ items: Array.from({ length: 100 }, (_, i) => P(n * 1000 + i, 'lead')), page: 1, page_size: 100, total: 300 })
    let c = pending(); api.projects = c.fn
    await route('/overview', Overview)
    $('ov-refresh').click(); await settle()
    c.calls[1].r(page([], { facets: 1 })); await settle()
    c.calls[0].r(full(1)); await settle()                         // 旧一轮第 1 页回来：序号已变，不取第 2 页
    expect(c.fn.mock.calls.filter(([p]) => p.page === 2)).toHaveLength(0)
    for (const x of mounted.splice(0)) x.unmount(); document.body.innerHTML = ''
    c = pending(); api.projects = c.fn
    const { w } = await route('/overview', Overview)
    w.unmount(); mounted.pop()
    c.calls[0].r(full(2)); await settle()                         // 卸载后第 1 页才回：也不取第 2 页
    expect(c.fn).toHaveBeenCalledTimes(1)
  })
})

describe('项目详情：标记后重取项目，阶段条和许可卡片跟着变', () => {
  test('跟进 → 已签合同 → 已交付', async () => {
    const st = { stage: 'lead' }
    api.project = vi.fn(async () => P(9, st.stage, st.stage === 'lead' ? { lead_days: 3 } : { signed_on: '2026-12-01', contract_no: 'HT-9', ...(st.stage === 'delivered' ? { delivered_on: '2026-12-09' } : {}) }))
    api.projectLicense = vi.fn(async () => (st.stage === 'lead' ? { state: 'not_activated', starts_on: null, ends_on: null, days_left: null, kind: null, history: [] }
      : { state: 'active', starts_on: '2026-12-01', ends_on: '2027-11-30', days_left: 356, kind: 'paid', history: [] }))
    api.signProject = vi.fn(async () => { st.stage = 'signed'; return { stage: 'signed' } })
    api.deliverProject = vi.fn(async () => { st.stage = 'delivered'; return { stage: 'delivered' } })
    await route('/projects/9', ProjectDetail, [], '/projects/:id')
    expect($('stage-bar').dataset.stage).toBe('lead'); expect($('lic-not-activated')).not.toBeNull()
    $('stage-sign').click(); await settle()
    await type($('sign-contract'), 'HT-9'); await type($('stage-confirm'), 'st-9')
    $('stage-ok').click(); await settle()
    expect($('stage-bar').dataset.stage).toBe('signed')
    expect($('stage-sign')).toBeNull(); expect($('stage-deliver')).not.toBeNull()
    expect($('stage-contract').textContent).toContain('HT-9')
    expect($('lic-not-activated')).toBeNull()   // 许可卡片按新阶段重挂、重取
    expect(document.body.querySelector('[data-testid=license-card] [data-lic=active]')).not.toBeNull()
    $('stage-deliver').click(); await settle()
    await type($('stage-confirm'), 'st-9')
    $('stage-ok').click(); await settle()
    expect($('stage-bar').dataset.stage).toBe('delivered'); expect($('stage-deliver')).toBeNull()
    expect($('stage-sub-delivered').textContent).toBe('2026-12-09')
  })
  test('409 后重取项目失败：详情和对话框都留着，冲突原话还在，另提示「刷新失败」', async () => {
    let n = 0
    api.project = vi.fn(async () => { if (n++) throw new TypeError('Failed to fetch'); return P(9, 'lead', { lead_days: 3 }) })
    api.signProject = vi.fn(async () => { throw new ApiError(409, '项目不在跟进阶段（已签合同或已交付）', 'state_changed') })
    await route('/projects/9', ProjectDetail, [], '/projects/:id')
    $('stage-sign').click(); await settle()
    await type($('sign-contract'), 'HT'); await type($('stage-confirm'), 'st-9')
    $('stage-ok').click(); await settle()
    expect(api.project).toHaveBeenCalledTimes(2)
    expect($('stage-refresh-err').textContent).toContain('刷新失败')
    expect($('stage-bar')).not.toBeNull(); expect($('sign-dialog')).not.toBeNull()
    expect($('stage-error').textContent).toContain('项目不在跟进阶段'); expect(document.body.textContent).not.toContain('加载失败：')
  })
})

describe('设备配置页签：跟进阶段', () => {
  test('没有网关：只有说明，没有「还没有网关」和空表', async () => {
    api.gateways = async () => ({ items: [] })
    await mntR(DeviceConfigTab, { project: P(9, 'lead') })
    expect($('devcfg-lead').textContent).toContain('签合同后才能配置网关和设备')
    expect(document.body.textContent).not.toContain('还没有网关'); expect(document.body.querySelector('table')).toBeNull()
  })
  test('已有网关（拦截开关关着时登记的）：说明照出，页面照常可用', async () => {
    api.gateways = async () => ({ items: [{ id: 'gw-1', name: '网关' }] })
    api.gatewayConfig = async (g) => ({ gateway: g, config_source: 'db', buses: [], draft: { ok: true, errors: [], cfg_version: 'v1' }, latest: { id: 1, seq: 1, cfg_version: 'v1' } })
    api.configDevices = async (_, p) => page([], p); api.gatewayConfigs = async (_, p) => page([], p)
    await mntR(DeviceConfigTab, { project: P(9, 'lead') })
    expect($('devcfg-lead')).not.toBeNull(); expect($('draft-clean')).not.toBeNull()   // 网关和配置照常读出来
  })
  test('已签合同：没有说明，没网关时照旧提示去登记', async () => {
    api.gateways = async () => ({ items: [] })
    await mntR(DeviceConfigTab, { project: P(9, 'signed') })
    expect($('devcfg-lead')).toBeNull(); expect(document.body.textContent).toContain('还没有网关')
  })
})

describe('模拟数据（src/api/mock.js）', () => {
  const plat = (features) => ({ ...fixtureMe('platform_admin'), username: 'admin', display_name: '平台', ...(features ? { features } : {}) })
  const get = (path, m = plat()) => mockAdmin('GET', path, undefined, m)
  test('项目带阶段字段，跟进超期按缺省 90 天算；客户侧没有合同编号；按阶段筛选、brief 带 stage', () => {
    const ps = get('/admin/projects?page_size=100').json.items, by = (c) => ps.find((x) => x.code === c)
    expect(by('st-6a1l9d2q')).toMatchObject({ stage: 'lead', lead_overdue: true }); expect(by('st-6a1l9d2q').lead_days).toBeGreaterThan(90)
    expect(by('st-6b4m2x7r')).toMatchObject({ stage: 'lead', lead_overdue: false, license: { state: 'not_activated' } })
    expect(by('st-6c8n5y3s')).toMatchObject({ stage: 'signed', contract_no: 'HT-2026-0063', lead_days: null })
    expect(by('st-lab-01')).toMatchObject({ stage: 'delivered' })
    expect(get('/admin/projects?stage=signed,delivered&view=brief&page_size=100').json.items.every((x) => x.stage !== 'lead')).toBe(true)
    expect(get('/admin/projects?stage=lead&facets=stage&page_size=100').json.facets.stage.lead).toBeGreaterThanOrEqual(2)
    const cust = mockAdmin('GET', '/admin/projects/11', undefined, { ...fixtureMe('site_manager'), username: 'lab' }).json
    expect(cust.stage).toBe('delivered'); expect('contract_no' in cust).toBe(false)
    expect(get('/admin/gateways?page_size=100').json.items.some((g) => g.project.code === 'st-6a1l9d2q')).toBe(false)   // 跟进阶段没有网关
  })
  test('签合同建许可、交付无网关在线带提示；阶段不对 409；非平台 403', () => {
    const before = _mockTestDb.licenses.length
    const s = _mockTestDb.stations.find((x) => x.code === 'st-6b4m2x7r'), snap = { ...s }
    try {
      const body = { contract_no: 'HT-9', signed_on: '2026-12-09', license_starts_on: '2026-12-09', license_ends_on: '2027-12-08', confirm: s.code }
      expect(mockAdmin('POST', `/admin/projects/${s.id}/sign`, body, { ...fixtureMe('agent_admin'), username: 'agent_demo' }).status).toBe(403)
      expect(mockAdmin('POST', `/admin/projects/${s.id}/sign`, { ...body, confirm: 'x' }, plat()).json.code).toBe('confirm_required')
      const r = mockAdmin('POST', `/admin/projects/${s.id}/sign`, body, plat())
      expect(r.json).toMatchObject({ stage: 'signed', contract_no: 'HT-9', license_state: 'active' })
      expect(mockAdmin('POST', `/admin/projects/${s.id}/sign`, body, plat()).json.code).toBe('state_changed')
      const d = mockAdmin('POST', `/admin/projects/${s.id}/deliver`, { delivered_on: '2026-12-10', confirm: s.code }, plat())
      expect(d.json).toMatchObject({ stage: 'delivered', delivered_on: '2026-12-10', warning_code: 'no_gateway_online', warning: '还没有网关在线' })
    } finally { Object.assign(s, snap); _mockTestDb.licenses.splice(before) }
  })
  test('签合同缺签约日期或许可日期：422，不建许可、不改阶段（同后端必填）', () => {
    const s = _mockTestDb.stations.find((x) => x.code === 'st-6b4m2x7r'), n = _mockTestDb.licenses.length
    const full = { contract_no: 'HT-1', signed_on: '2026-12-09', license_starts_on: '2026-12-09', license_ends_on: '2027-12-08', confirm: s.code }
    for (const k of ['signed_on', 'license_starts_on', 'license_ends_on', 'contract_no']) {
      const { [k]: _, ...b } = full
      expect(mockAdmin('POST', `/admin/projects/${s.id}/sign`, b, plat()).status, k).toBe(422)
    }
    expect(mockAdmin('POST', `/admin/projects/${s.id}/sign`, { ...full, signed_on: '2026/12/09' }, plat()).status).toBe(422)
    expect(mockAdmin('POST', `/admin/projects/${s.id}/sign`, { ...full, license_ends_on: '2027-02-30' }, plat()).status).toBe(422)   // 不是真实日期
    expect(mockAdmin('POST', `/admin/projects/${s.id}/sign`, { ...full, signed_on: undefined, confirm: 'x' }, plat()).status).toBe(422)   // 422 先于 confirm（同后端）
    const sg = _mockTestDb.stations.find((x) => x.code === 'st-6c8n5y3s')   // 已签合同：阶段对，只差交付日期
    expect(mockAdmin('POST', `/admin/projects/${sg.id}/deliver`, { confirm: sg.code }, plat()).status).toBe(422)
    expect(mockAdmin('POST', `/admin/projects/${sg.id}/deliver`, { delivered_on: '2026-02-30', confirm: sg.code }, plat()).status).toBe(422)
    expect(mockAdmin('POST', `/admin/projects/${sg.id}/deliver`, { confirm: 'x' }, plat()).status).toBe(422)
    expect(sg.stage).toBe('signed')
    expect(_mockTestDb.licenses.length).toBe(n); expect(s.stage).toBe('lead')
  })
  test('审核通过：开关开 = 跟进、不建许可（日期可不带）；关 = 不带日期 400', () => {
    const body = { customer_name: 'zz-p108 客户', address: '江苏省无锡市新吴区长江路 9 号', project_name: 'zz-p108 站', station_type: 'air_compressor', agent_id: 2, city_code: '320200' }
    const id1 = mockAdmin('POST', '/admin/applications', body, plat()).json.id
    expect(mockAdmin('POST', `/admin/applications/${id1}/approve`, { comment: null }, plat({ project_stage_flow: false })).status).toBe(400)
    const r = mockAdmin('POST', `/admin/applications/${id1}/approve`, { comment: null }, plat({ project_stage_flow: true }))
    expect(r.status).toBe(200)
    const p = get(`/admin/projects/${r.json.station_id}`).json
    expect(p).toMatchObject({ stage: 'lead', lead_days: 0, license: { state: 'not_activated' } })
    expect(_mockTestDb.licenses.some((l) => l.station_id === r.json.station_id)).toBe(false)
  })
})
