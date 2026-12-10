// P1-14 用电分类字典页（型号库「用电大类」页签）：平台管理员能改大类和预置细分，代理商只读；页签按开关显隐。真组件，只 mock 接口。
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
import Models from '../src/admin/views/Models.vue'
import EnergyDictTab from '../src/admin/components/EnergyDictTab.vue'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const type = async (s, v) => { const e = $(s); e.value = v; e.dispatchEvent(new Event('input')); await settle() }
const as = (role, { flag = true } = {}) => {
  const m = fixtureMe(role)
  if (role === 'platform_admin' || role === 'agent_admin') m.caps.devices = { access: 'rw', scope: role === 'platform_admin' ? 'platform' : 'agent' }
  me.value = { ...m, features: { energy_config: flag } }
}
const S = (id, category_code, name) => ({ id, category_code, name, station_id: null, std_code: null })
const CATS = () => [
  { code: 'hvac', name: '暖通空调', std_code: null, sort: 10, status: 'active', subitems: [S(1, 'hvac', '主机'), S(2, 'hvac', '水泵')] },
  { code: 'office', name: '办公', std_code: null, sort: 50, status: 'disabled', subitems: [] }]
const mounted = []
const mnt = async (C, props) => { const w = mount(C, { props, attachTo: document.body }); mounted.push(w); await settle(); return w }
async function route(path, comp, at = path) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: at, component: comp }, { path: '/:p(.*)*', component: { render: () => null } }] })
  router.push(path); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); mounted.push(w); await settle(); return w
}
let anim
beforeEach(() => { for (const k of Object.keys(api)) delete api[k]; anim = Element.prototype.animate; Element.prototype.animate = undefined
  api.energyCategories = vi.fn(async () => ({ items: CATS() })); as('platform_admin') })
afterEach(() => { while (mounted.length) { try { mounted.pop().unmount() } catch { /* 已卸载 */ } } document.body.innerHTML = ''; Element.prototype.animate = anim })

describe('字典页（型号库「用电大类」）', () => {
  test('平台管理员：能编辑、停用；改大类和新增预置细分走字典接口', async () => {
    api.updateEnergyCategory = vi.fn(async (code, b) => ({ ...CATS().find((c) => c.code === code), ...b }))
    api.createPresetSubitem = vi.fn(async (code, b) => ({ id: 77, category_code: code, station_id: null, std_code: null, ...b }))
    await mnt(EnergyDictTab)
    expect($('ecat-row-office').textContent).toContain('停用')
    $('ecat-toggle-office').click(); await settle()
    expect(api.updateEnergyCategory).toHaveBeenCalledWith('office', { status: 'active' })
    $('ecat-edit-hvac').click(); await settle()
    await type('ecat-std', ' 01B00 '); $('ecat-save').click(); await settle()
    expect(api.updateEnergyCategory).toHaveBeenLastCalledWith('hvac', { name: '暖通空调', std_code: '01B00', sort: 10 })
    await type('ecat-new-sub', '冷却塔'); $('ecat-add-sub').click(); await settle()
    expect(api.createPresetSubitem).toHaveBeenCalledWith('hvac', { name: '冷却塔', std_code: null })
  })
  test('停用大类先确认，确认中不能连点（评审 r1 建议 6）', async () => {
    let done; api.updateEnergyCategory = vi.fn((code, b) => new Promise((r) => { done = () => r({ ...CATS()[0], ...b }) }))
    await mnt(EnergyDictTab)
    $('ecat-toggle-hvac').click(); await settle()
    expect(api.updateEnergyCategory).not.toHaveBeenCalled(); expect($('ecat-off-dialog').textContent).toContain('全平台生效')
    $('ecat-off-ok').click(); await settle()
    expect(api.updateEnergyCategory).toHaveBeenCalledWith('hvac', { status: 'disabled' })
    expect($('ecat-off-ok').disabled).toBe(true); expect($('ecat-toggle-office').disabled).toBe(true)
    done(); await settle()
    expect($('ecat-row-hvac').textContent).toContain('停用'); expect(api.updateEnergyCategory).toHaveBeenCalledTimes(1)
  })
  test('代理商：只读，没有编辑按钮', async () => {
    as('agent_admin')
    await mnt(EnergyDictTab)
    expect($('ecat-row-hvac')).not.toBeNull(); expect($('ecat-edit-hvac')).toBeNull(); expect($('ecat-toggle-hvac')).toBeNull()
    expect($('energy-dict').textContent).toContain('由平台维护')
  })
  test.each([[true, true], [false, false]])('型号库页签：开关 %s → 「用电大类」页签 %s', async (flag, shown) => {
    as('platform_admin', { flag }); me.value.caps.models = { access: 'rw', scope: 'platform' }
    Object.assign(api, { modelBrands: async () => [], modelCategories: async () => [], stationTypes: async () => [] })
    await route('/models', Models)
    expect(!!$('tab-energy-dict')).toBe(shown)
  })
  test('型号库页签随 me 更新：进页后开关打开，「用电大类」页签出现、地址里要的页签切过去（评审 r1 建议 8）', async () => {
    as('platform_admin', { flag: false }); me.value.caps.models = { access: 'rw', scope: 'platform' }
    Object.assign(api, { modelBrands: async () => [], modelCategories: async () => [], stationTypes: async () => [] })
    await route('/models?tab=energy', Models, '/models')
    expect($('tab-energy-dict')).toBeNull()
    me.value = { ...me.value, features: { energy_config: true } }; await settle()
    expect($('tab-energy-dict')).not.toBeNull(); expect($('energy-dict')).not.toBeNull()
  })
})
