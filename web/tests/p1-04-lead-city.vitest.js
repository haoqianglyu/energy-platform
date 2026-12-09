// P1-04 报备省市必填（规划条目 23 省市部分；问题 21 按建议 A）：
// 报备抽屉：省市必填；地址失焦后调后端解析，把省市预先选上；用户改过就不再覆盖，只提示不一致；提交带 city_code。
// 审核页：所选与地址不一致标红，两个市都显示；跨区文字两个市都写。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, ...Object.fromEntries(['stationTypes', 'resolveCity', 'submitApplication', 'applications', 'application', 'agents', 'gateways', 'licenses'].map((k) => [k, fw(k)])) } }
})
import { me } from '../src/admin/me.js'
import ApplicationDrawer from '../src/admin/components/ApplicationDrawer.vue'
import Applications from '../src/admin/views/Applications.vue'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
let w, anim
async function mountAt(C, path, props = {}) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push(path); await router.isReady()
  w = mount(C, { props, attachTo: document.body, global: { plugins: [router] } }); await settle(); return w
}
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined   // 抽屉动画在 happy-dom 里不跑完
  api.stationTypes = vi.fn(async () => [{ code: 'air_compressor', name: '空压站', sort: 10, status: 'active' }])
  api.resolveCity = vi.fn(async (a) => (a.includes('常州') ? '320400' : a.includes('无锡') ? '320200' : null))
  api.submitApplication = vi.fn(async (b) => ({ ...b, id: 9, flags: {} }))
  Object.assign(api, { applications: async () => ({ items: [], total: 0 }), gateways: async () => ({ counts: { offline: 0 } }), licenses: async () => ({ total: 0 }) })   // 侧栏角标刷新
})
afterEach(() => { w?.unmount(); w = null; document.body.innerHTML = ''; me.value = null; Element.prototype.animate = anim })

async function drawer() {
  me.value = fixtureMe('agent_admin')
  await mountAt(ApplicationDrawer, '/projects', { open: false })
  await w.setProps({ open: true }); await settle()
  const vm = w.vm.$.setupState
  Object.assign(vm.f, { customer_name: '客户', project_name: '一号站' })
  return vm
}
const typeAddr = async (vm, addr) => { vm.f.address = addr; await nextTick(); $('ap-address').dispatchEvent(new Event('blur')); await settle() }

describe('报备抽屉 · 所在省市', () => {
  test('省市必填：不选不提交，显示必填提示', async () => {
    const vm = await drawer()
    await typeAddr(vm, '江阴市澄江街道 1 号')            // 解析不出市
    expect(vm.f.city_code).toBe('')
    await vm.submit(); await settle()
    expect(api.submitApplication).not.toHaveBeenCalled()
    expect(vm.errors.city_code).toBe('请选择项目所在省市')
    expect($('ap-city-field').textContent).toContain('请选择项目所在省市')
  })

  test('输完地址自动选上解析出的省市，提交带 city_code', async () => {
    const vm = await drawer()
    await typeAddr(vm, '江苏省无锡市新吴区长江路 7 号')
    expect(api.resolveCity).toHaveBeenCalledWith('江苏省无锡市新吴区长江路 7 号')
    expect([vm.f.prov, vm.f.city_code]).toEqual(['320000', '320200'])
    expect($('ap-city-auto')).not.toBeNull()
    await vm.submit(); await settle()
    expect(api.submitApplication).toHaveBeenCalledWith(expect.objectContaining({ city_code: '320200' }))
  })

  test('用户改过省市后不再自动覆盖，地址不一致时提示', async () => {
    const vm = await drawer()
    await typeAddr(vm, '江苏省无锡市新吴区')
    vm.f.city_code = '320500'; vm.pickCity(); await settle()   // 手动改成苏州
    await typeAddr(vm, '江苏省常州市武进区')
    expect(vm.f.city_code).toBe('320500')
    expect($('ap-city-mismatch').textContent).toContain('常州')
    await vm.submit(); await settle()
    expect(api.submitApplication).toHaveBeenCalledWith(expect.objectContaining({ city_code: '320500' }))
  })

  test('慢的旧解析结果不覆盖新地址', async () => {
    const vm = await drawer()
    let slow; api.resolveCity = vi.fn((a) => (a.includes('常州') ? new Promise((r) => { slow = r }) : Promise.resolve('320200')))
    vm.f.address = '江苏省常州市'; vm.resolveAddr()
    await typeAddr(vm, '江苏省无锡市')
    slow('320400'); await settle()
    expect(vm.f.city_code).toBe('320200')
  })
})

const APP = { id: 7, status: 'pending', agent_id: 3, agent: { id: 3, name: '测试代理商', code: 'ag-3' }, customer_name: '客户', project_name: '一号站',
  credit_code: null, address: '江苏省常州市武进区', city_code: '320200', station_type: 'air_compressor', station_type_name: '空压站', contact_name: null, contact_phone: null, note: null,
  flags: { cross_region: true, city_source: 'manual', address_city: '320400', city_mismatch: true, duplicates: [] }, created_at: '2026-12-09T01:00:00Z', updated_at: '2026-12-09T01:00:00Z',
  reviewed_at: null, submitted_by_login: 'agent', station_code: null }

describe('审核页 · 所选与地址不一致', () => {
  test('标红并显示两个市，跨区文字两个市都写', async () => {
    me.value = { role: 'platform_admin', caps: { projects: { scope: 'platform', access: 'rw' } } }
    Object.assign(api, { applications: async () => ({ items: [APP], page: 1, page_size: 20, total: 1, facets: { status: { pending: 1 } }, summary: { pending: 1 } }),
      application: async () => APP, agents: async () => ({ items: [{ id: 3, region_codes: ['320200'] }] }), gateways: async () => ({ counts: { offline: 0 } }), licenses: async () => ({ total: 0 }) })
    await mountAt(Applications, '/projects/applications')
    expect($('app-row-7').querySelector('[data-testid="flag-city"]').textContent).toContain('省市不一致')
    $('app-row-7').click(); await settle()
    const box = $('app-city-mismatch')
    expect(box.className).toContain('destructive')
    expect(box.textContent).toContain('江苏 · 无锡')
    expect(box.textContent).toContain('江苏 · 常州')
    expect($('app-flags').textContent).toContain('所选江苏 · 无锡、地址江苏 · 常州')
  })
})
