// 改项目名称（权限、开关同改地址）：按钮显隐、对话框、保存后标题和面包屑换新、模拟接口规则；看板的项目切换处跟着换新名。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const client = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.resolve({ items: [], total: 0, counts: {} })) }) }
})
vi.mock('../src/api/client.js', async (orig) => ({ ...(await orig()), getOverview: (...a) => client.getOverview(...a), getStations: (...a) => client.getStations(...a), getBrand: async () => null }))
import { me } from '../src/admin/me.js'
import { crumb } from '../src/admin/crumb.js'
import ProjectDetail from '../src/admin/views/ProjectDetail.vue'
import RenameDialog from '../src/admin/components/RenameDialog.vue'
import { mockAdmin } from '../src/api/mock.js'
import { ApiError } from '../src/admin/api.js'
import { startPolling, stopPolling, stations } from '../src/store.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const type = async (el, v) => { el.value = v; el.dispatchEvent(new Event('input')); await settle() }
const ON = { features: { station_address_edit: true } }
const asRole = (role, extra = {}) => { me.value = { ...fixtureMe(role), ...extra } }
const P = { id: 21, code: 'wx-hs-01', name: '惠山一号空压站', tenant: { id: 'wx', name: '无锡惠山精密机械有限公司' }, address: '江苏省无锡市惠山区堰新路 311 号', city_code: '320200',
  station_type: 'air_compressor', station_type_name: '空压站', status: 'online', online: true, agent: { id: 2, name: '示例服务商（无锡）', code: 'agt-wuxi' }, created_at: '2026-09-20T10:00:00+08:00',
  license: null, retention_days: 90 }
const APPL = { id: 105, submitted_by_login: 'agent_demo', created_at: P.created_at, reviewed_at: P.created_at, flags: {} }
const mounted = []
async function detail() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id', component: ProjectDetail }, { path: '/:p(.*)*', component: { render: () => null } }] })
  router.push('/projects/21'); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle(); return w
}
const dialog = async () => { const w = mount(RenameDialog, { props: { open: false, project: P }, attachTo: document.body }); mounted.push(w); await w.setProps({ open: true }); await settle(); return w }
let anim
beforeEach(() => {
  for (const k of Object.keys(api)) delete api[k]
  Object.values(toast).forEach((f) => f.mockReset())
  api.project = vi.fn(async () => ({ ...P, application: APPL }))
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
})
afterEach(() => { while (mounted.length) { try { mounted.pop().unmount() } catch { /* 已卸载 */ } } document.body.innerHTML = ''; Element.prototype.animate = anim })

describe('项目详情「修改名称」', () => {
  test.each([
    ['platform_admin', true, true], ['agent_admin', true, true], ['platform_admin', false, false],
    ['tenant_admin', true, false], ['site_manager', true, false], ['operator', true, false], ['viewer', true, false],
  ])('%s，开关 %s：按钮 %s，和「修改地址」一致', async (role, on, shown) => {
    asRole(role, on ? ON : {})
    await detail()
    expect([!!$('name-edit'), !!$('address-edit')]).toEqual([shown, shown])
  })
  test('保存后标题、面包屑立即是新名，登记单还在', async () => {
    asRole('platform_admin', ON)
    api.setProjectName = vi.fn(async (id, name) => ({ ...P, name }))
    await detail()
    $('name-edit').click(); await settle()
    expect($('rename-input').value).toBe(P.name)
    expect($('rename-save').disabled).toBe(true)   // 没改不能保存
    await type($('rename-input'), '  惠山示范项目  ')
    $('rename-save').click(); await settle()
    expect(api.setProjectName).toHaveBeenCalledWith(21, '惠山示范项目')
    expect(toast.success).toHaveBeenCalled()
    expect($('project-detail').querySelector('h1').textContent).toContain('惠山示范项目')
    expect(crumb.value).toBe('惠山示范项目')
    expect($('project-application')).not.toBeNull()
  })
  test('清空：提示并不能保存；后端报错留在对话框里', async () => {
    asRole('platform_admin', ON)
    api.setProjectName = vi.fn(async () => { throw new ApiError(403, 'not your project') })
    const w = await dialog()
    await type($('rename-input'), '   ')
    expect([$('rename-save').disabled, !!$('rename-empty')]).toEqual([true, true])
    await type($('rename-input'), '惠山示范项目')
    $('rename-save').click(); await settle()
    expect($('rename-error').textContent).not.toBe('')
    expect(w.emitted('update:open')).toBeUndefined()
  })
  test('保存中不能取消；关掉重开后，旧的保存回来不关新对话框', async () => {
    let done
    api.setProjectName = vi.fn(() => new Promise((r) => { done = r }))
    const w = await dialog()
    await type($('rename-input'), '惠山示范项目')
    $('rename-save').click(); await settle()
    expect($('rename-cancel').disabled).toBe(true)
    await w.setProps({ open: false }); await settle(); await w.setProps({ open: true }); await settle()
    done({ ...P }); await settle()
    expect([w.emitted('saved'), w.emitted('update:open')]).toEqual([undefined, undefined])
  })
})

describe('模拟数据：PATCH /admin/projects/{id}/name', () => {
  const plat = (o = ON) => ({ ...fixtureMe('platform_admin'), username: 'admin', ...o })
  const ag = { ...fixtureMe('agent_admin'), username: 'agent_demo', ...ON }
  test('开关关 404；客户侧、别家服务商 403；空名、超长 400', () => {
    const go = (id, name, who) => mockAdmin('PATCH', `/admin/projects/${id}/name`, { name }, who).status
    expect([go(21, 'x', plat({})), go(11, 'x', { ...fixtureMe('site_manager'), username: 'lab', ...ON }), go(11, 'x', ag), go(21, ' ', plat()), go(21, '长'.repeat(101), plat())]).toEqual([404, 403, 403, 400, 400])
  })
  test('改完列表是新名；同值不再记日志；日志写「修改项目名称」', () => {
    const logs = () => mockAdmin('GET', '/admin/audit?category=project', undefined, plat()).json.items.filter((it) => it.action === 'station.rename')
    expect(mockAdmin('PATCH', '/admin/projects/22/name', { name: ' 惠山示范项目 ' }, ag).json.name).toBe('惠山示范项目')
    expect(mockAdmin('PATCH', '/admin/projects/22/name', { name: '惠山示范项目' }, ag).status).toBe(200)
    expect(logs().map((it) => [it.action_name, it.detail.from_name, it.detail.to_name])).toEqual([['修改项目名称', '惠山二号空压站', '惠山示范项目']])
    expect(mockAdmin('GET', '/admin/projects', undefined, plat()).json.items.find((x) => x.id === 22).name).toBe('惠山示范项目')
  })
})

describe('看板：已经打开的页面', () => {
  afterEach(() => { stopPolling(); vi.useRealTimers(); vi.unstubAllGlobals() })
  test('总览里的项目名变了 → 项目切换处的列表重拉一次；名字一直对不上也不会每轮都拉', async () => {
    vi.useFakeTimers()
    const ls = new Map(); vi.stubGlobal('localStorage', { getItem: (k) => ls.get(k) ?? null, setItem: (k, v) => ls.set(k, String(v)), removeItem: (k) => ls.delete(k) })
    let name = '惠山一号空压站'
    const list = () => ({ default_station_id: 21, tree: [], stations: [{ id: 21, code: 'wx-hs-01', name, path: [] }] })
    client.getStations = vi.fn(async () => list())
    client.getOverview = vi.fn(async () => ({ site: { name } }))
    await startPolling(); await vi.advanceTimersByTimeAsync(6000)
    expect(client.getStations).toHaveBeenCalledTimes(1)
    name = '惠山示范项目'
    await vi.advanceTimersByTimeAsync(6000)
    expect(stations.value.stations[0].name).toBe('惠山示范项目')
    expect(client.getStations).toHaveBeenCalledTimes(2)
    client.getOverview = vi.fn(async () => ({ site: { name: '对不上' } }))
    await vi.advanceTimersByTimeAsync(30000)
    expect(client.getStations).toHaveBeenCalledTimes(2)
  })
})
