// P7 站房类型字典（列表分页规范 §8.1）：型号库「站房类型」页签（平台可写、服务商只读）、登记抽屉读字典、项目筛选名称来自 facet_labels。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, stationTypes: fw('stationTypes'), createStationType: fw('createStationType'), updateStationType: fw('updateStationType'), setStationTypeStatus: fw('setStationTypeStatus'),
    models: async () => ({ items: [], page: 1, page_size: 20, total: 0, facets: {} }), modelBrands: async () => [], modelCategories: async () => [],
    projects: fw('projects'), agents: async () => ({ items: [], total: 0 }), applications: async () => ({ items: [], total: 0 }) } }
})
import { me } from '../src/admin/me.js'
import Models from '../src/admin/views/Models.vue'
import Projects from '../src/admin/views/Projects.vue'
import ApplicationDrawer from '../src/admin/components/ApplicationDrawer.vue'
import { errText, ApiError } from '../src/admin/api.js'

const ST = [{ code: 'air_compressor', name: '空压站', sort: 10, status: 'active', project_count: 3, locked: true },
  { code: 'boiler', name: '锅炉房', sort: 40, status: 'disabled', project_count: 0, locked: false }]
const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const mounted = []
async function mountAt(C, path, props = {}) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push(path); await router.isReady()
  const w = mount(C, { props, attachTo: document.body, global: { plugins: [router], stubs: { teleport: true } } }); mounted.push(w)
  await settle(); return w
}
beforeEach(() => {
  api.stationTypes = vi.fn(async () => ST.map((t) => ({ ...t })))
  api.setStationTypeStatus = vi.fn(async (c, on) => ({ ...ST.find((t) => t.code === c), status: on ? 'active' : 'disabled' }))
  api.updateStationType = vi.fn(async (c, b) => ({ ...ST.find((t) => t.code === c), ...b }))
  api.createStationType = vi.fn(async (b) => ({ ...b, status: 'active' }))
})
afterEach(() => { while (mounted.length) mounted.pop().unmount(); me.value = null })

describe('型号库 · 站房类型页签', () => {
  test('平台管理员：列出类型、项目数、锁定标记，可停用 / 启用，锁定的编辑不发 code', async () => {
    me.value = fixtureMe('platform_admin')
    const w = await mountAt(Models, '/models?tab=station_types')
    expect(w.find('[data-testid="stype-row-air_compressor"]').text()).toContain('3')
    expect(w.find('[data-testid="stype-new"]').exists()).toBe(true)
    expect(w.find('[data-testid="stype-menu-boiler"]').exists()).toBe(true)
    const vm = w.vm.$.setupState
    await vm.toggleType(ST[1]); expect(api.setStationTypeStatus).toHaveBeenCalledWith('boiler', true)
    vm.openType(ST[0]); vm.td.f.code = 'changed'; vm.td.f.name = '空压机房'; await vm.saveType()
    expect(api.updateStationType).toHaveBeenCalledWith('air_compressor', { name: '空压机房', sort: 10 })
  })
  test('服务商管理员：只读，没有新建和操作菜单、没有项目数列', async () => {
    me.value = fixtureMe('agent_admin')
    api.stationTypes = vi.fn(async () => [{ code: 'air_compressor', name: '空压站', sort: 10, status: 'active' }])
    const w = await mountAt(Models, '/models?tab=station_types')
    expect(w.find('[data-testid="stype-row-air_compressor"]').exists()).toBe(true)
    expect(w.find('[data-testid="stype-new"]').exists()).toBe(false)
    expect(w.find('[data-testid="stype-menu-air_compressor"]').exists()).toBe(false)
  })
})

describe('登记抽屉读字典', () => {
  test('类型按钮来自接口，新增的类型能选到，默认选第一个', async () => {
    me.value = fixtureMe('agent_admin')
    api.stationTypes = vi.fn(async () => [{ code: 'air_compressor', name: '空压站', sort: 10, status: 'active' }, { code: 'boiler', name: '锅炉房', sort: 40, status: 'active' }])
    const w = await mountAt(ApplicationDrawer, '/projects', { open: false })
    await w.setProps({ open: true }); await settle()
    expect(api.stationTypes).toHaveBeenCalled()
    const vm = w.vm.$.setupState
    expect(vm.TYPES).toEqual([['air_compressor', '空压站'], ['boiler', '锅炉房']])
    expect(vm.f.station_type).toBe('air_compressor')
  })
})

describe('项目筛选', () => {
  test('站房类型的名称和停用标记来自 facet_labels（客户侧不调字典接口）', async () => {
    me.value = fixtureMe('tenant_admin')
    api.projects = vi.fn(async () => ({ items: [], page: 1, page_size: 20, total: 0, facets: { status: {}, license_state: {}, station_type: { boiler: 2, air_compressor: 1 } },
      facet_labels: { station_type: { boiler: { name: '锅炉房', status: 'disabled', sort: 40 }, air_compressor: { name: '空压站', status: 'active', sort: 10 } } } }))
    const w = await mountAt(Projects, '/projects')
    const def = w.vm.$.setupState.facetDefs.find((d) => d.key === 'station_type')
    expect(def.opts.map((o) => [o.v, o.t, o.n])).toEqual([['air_compressor', '空压站', 1], ['boiler', '锅炉房（已停用）', 2]])
    expect(api.stationTypes).not.toHaveBeenCalled()
  })
})

describe('站房类型报错文案', () => {
  test('重复编码、锁定、最后一个启用不被服务商 / 登记单的关键词翻译误伤', () => {
    expect(errText(new ApiError(409, 'station type code already exists', 'already_exists'))).toBe('站房类型编码已存在')
    expect(errText(new ApiError(409, '站房类型 a50 已被项目或登记单引用，编码不能改，只能改名称、排序和停用', 'conflict'))).toMatch(/^站房类型 a50 已被/)
    expect(errText(new ApiError(409, '至少保留一个启用的站房类型', 'last_active'))).toBe('至少保留一个启用的站房类型')
    expect(errText(new ApiError(409, 'agent code already exists', 'already_exists'))).toBe('服务商编码已存在')
  })
})
