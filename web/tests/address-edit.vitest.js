// 改项目地址（开关 ADMIN_STATION_ADDRESS_EDIT）：项目详情「修改地址」按钮的显隐、对话框按地址预选省市 / 提交 / 报错、模拟数据的接口规则。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.resolve({ items: [], total: 0, counts: {} })) }) }
})
import { me } from '../src/admin/me.js'
import ProjectDetail from '../src/admin/views/ProjectDetail.vue'
import AddressDialog from '../src/admin/components/AddressDialog.vue'
import { mockAdmin } from '../src/api/mock.js'
import { ApiError } from '../src/admin/api.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const type = async (el, v) => { el.value = v; el.dispatchEvent(new Event('input')); await settle() }
const ON = { features: { station_address_edit: true } }
const asRole = (role, extra = {}) => { me.value = { ...fixtureMe(role), ...extra } }
const P = { id: 21, code: 'wx-hs-01', name: '惠山一号空压站', tenant: { id: 'wx', name: '无锡惠山精密机械有限公司' }, address: '江苏省无锡市惠山区堰新路 311 号', city_code: '320200',
  station_type: 'air_compressor', station_type_name: '空压站', status: 'online', online: true, agent: { id: 2, name: '示例服务商（无锡）', code: 'agt-wuxi' }, created_at: '2026-09-20T10:00:00+08:00',
  license: null, retention_days: 90 }
const mounted = []
async function detail() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id', component: ProjectDetail }, { path: '/:p(.*)*', component: { render: () => null } }] })
  router.push('/projects/21'); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle(); return w
}
const dialog = async (project = P) => { const w = mount(AddressDialog, { props: { open: false, project }, attachTo: document.body }); mounted.push(w); await w.setProps({ open: true }); await settle(); return w }
let anim
beforeEach(() => {
  for (const k of Object.keys(api)) delete api[k]
  Object.values(toast).forEach((f) => f.mockReset())
  api.project = vi.fn(async () => ({ ...P }))
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
})
afterEach(() => { while (mounted.length) { try { mounted.pop().unmount() } catch { /* 已卸载 */ } } document.body.innerHTML = ''; Element.prototype.animate = anim })

describe('项目详情「修改地址」按钮', () => {
  test.each([
    ['platform_admin', true, true], ['agent_admin', true, true], ['platform_admin', false, false],
    ['tenant_admin', true, false], ['site_manager', true, false], ['viewer', true, false],
  ])('%s，开关 %s：按钮 %s', async (role, on, shown) => {
    asRole(role, on ? ON : {})
    await detail()
    expect(!!$('address-edit')).toBe(shown)
  })
  test('点开对话框，带出现在的地址和省市；保存后详情里换成新地址', async () => {
    asRole('platform_admin', ON)
    api.resolveCity = vi.fn(async () => '320200')
    api.setAddress = vi.fn(async (id, address, city) => ({ ...P, address, city_code: city }))
    await detail()
    $('address-edit').click(); await settle()
    expect($('address-dialog')).not.toBeNull()
    expect($('addr-input').value).toBe(P.address)
    expect($('addr-save').disabled).toBe(true)   // 没改不能保存
    await type($('addr-input'), '  江苏省无锡市新吴区长江路 9 号  ')
    $('addr-save').click(); await settle()
    expect(api.setAddress).toHaveBeenCalledWith(21, '江苏省无锡市新吴区长江路 9 号', '320200')
    expect(toast.success).toHaveBeenCalled()
    expect(document.body.textContent).toContain('江苏省无锡市新吴区长江路 9 号')
  })
})

describe('修改地址对话框', () => {
  test('改完地址失焦：按后端解析预选省市（可改）；地址太短不提交', async () => {
    asRole('platform_admin', ON)
    api.resolveCity = vi.fn(async () => '320500')
    api.setAddress = vi.fn()
    await dialog()
    await type($('addr-input'), '江苏省苏州市吴中区木渎镇金枫南路 88 号')
    $('addr-input').dispatchEvent(new Event('blur')); await settle()
    expect(api.resolveCity).toHaveBeenCalledWith('江苏省苏州市吴中区木渎镇金枫南路 88 号')
    expect($('addr-city').textContent).toContain('苏州')
    expect($('addr-city-auto')).not.toBeNull()
    await type($('addr-input'), '木渎')
    $('addr-save').click(); await settle()
    expect(api.setAddress).not.toHaveBeenCalled()
    expect(document.body.textContent).toContain('地址至少 4 个字')
  })
  test('没失焦直接保存、地址解析出别的市：先改选并提示，不提交；再点才提交', async () => {
    asRole('platform_admin', ON)
    api.resolveCity = vi.fn(async () => '320500')
    api.setAddress = vi.fn(async (id, address, city) => ({ ...P, address, city_code: city }))
    await dialog()
    await type($('addr-input'), '江苏省苏州市吴中区木渎镇 1 号')
    $('addr-save').click(); await settle()
    expect(api.setAddress).not.toHaveBeenCalled()
    expect($('addr-city').textContent).toContain('苏州')
    expect($('addr-city-auto').textContent).toContain('确认后再点')
    $('addr-save').click(); await settle()
    expect(api.setAddress).toHaveBeenCalledWith(21, '江苏省苏州市吴中区木渎镇 1 号', '320500')
  })
  test('保存中不能取消；关掉重开后，旧的保存回来不关新对话框', async () => {
    asRole('platform_admin', ON)
    api.resolveCity = vi.fn(async () => '320200')
    let done
    api.setAddress = vi.fn(() => new Promise((r) => { done = r }))
    const w = await dialog()
    await type($('addr-input'), '江苏省无锡市惠山区堰新路 312 号')
    $('addr-save').click(); await settle()
    expect(api.setAddress).toHaveBeenCalled()
    expect($('addr-cancel').disabled).toBe(true)
    await w.setProps({ open: false }); await settle(); await w.setProps({ open: true }); await settle()
    done({ ...P }); await settle()
    expect(w.emitted('saved')).toBeUndefined()
    expect(w.emitted('update:open')).toBeUndefined()
    expect($('addr-save').textContent).toContain('保存地址')
  })
  test('后端 400 city_code：提示重新选市，不关对话框', async () => {
    asRole('agent_admin', ON)
    api.resolveCity = vi.fn(async () => null)
    api.setAddress = vi.fn(async () => { throw new ApiError(400, 'city_code: 请选择项目所在市（市级区划码，要在省市字典里）') })
    const w = await dialog()
    await type($('addr-input'), '惠山区堰新路 312 号')
    $('addr-save').click(); await settle()
    expect($('addr-error').textContent).toContain('重新选择项目所在市')
    expect(w.emitted('update:open')).toBeUndefined()
  })
})

describe('模拟数据：PATCH /admin/projects/{id}/address', () => {
  const plat = (o = ON) => ({ ...fixtureMe('platform_admin'), username: 'admin', ...o })
  const ag = { ...fixtureMe('agent_admin'), username: 'agent_demo', ...ON }
  const body = { address: '江苏省无锡市惠山区堰新路 311 号 A 栋', city_code: '320200' }
  test('开关关 404；客户侧 403；别的服务商的项目 403；坏市码 / 空地址 400', () => {
    expect(mockAdmin('PATCH', '/admin/projects/21/address', body, plat({})).status).toBe(404)
    expect(mockAdmin('PATCH', '/admin/projects/11/address', body, { ...fixtureMe('site_manager'), username: 'lab', ...ON }).status).toBe(403)
    expect(mockAdmin('PATCH', '/admin/projects/11/address', body, ag).status).toBe(403)
    expect(mockAdmin('PATCH', '/admin/projects/21/address', { ...body, city_code: '320000' }, plat()).status).toBe(400)
    expect(mockAdmin('PATCH', '/admin/projects/21/address', { ...body, address: '  ' }, plat()).status).toBe(400)
  })
  test('操作日志「项目」类别筛得到 station.address', () => {
    mockAdmin('PATCH', '/admin/projects/21/address', { ...body, address: body.address + ' 2' }, plat())
    const r = mockAdmin('GET', '/admin/audit?category=project', undefined, plat())
    expect(r.status).toBe(200)
    expect(r.json.items.some((it) => it.action === 'station.address')).toBe(true)
  })
  test('本服务商可改，返回项目详情；客户地址不变', () => {
    const r = mockAdmin('PATCH', '/admin/projects/22/address', body, ag)
    expect(r.status).toBe(200)
    expect([r.json.address, r.json.city_code]).toEqual([body.address, '320200'])
    expect(mockAdmin('GET', '/admin/projects/21', undefined, plat()).json.address).not.toBe(body.address)   // 同客户另一个项目不受影响
  })
})
