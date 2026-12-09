// P1-05 型号的 3D 图元模板改下拉：新建弹窗 / 编辑弹窗显示中文名 + 模板名，有「不关联」；库里清单外的旧值单列一项，不改它就不发。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, twinTemplates: fw('twinTemplates'), createModel: fw('createModel'), updateModel: fw('updateModel'), model: fw('model'),
    models: async () => ({ items: [], page: 1, page_size: 20, total: 0, facets: {} }), stationTypes: async () => [],
    modelBrands: async () => [{ id: 1, code: 'chint', name: '正泰', aliases: [], status: 'active' }],
    modelCategories: async () => [{ code: 'power_meter', name: '电表', group_name: '电气', status: 'active' }] } }
})
import { me } from '../src/admin/me.js'
import Models from '../src/admin/views/Models.vue'
import ModelDetail from '../src/admin/views/ModelDetail.vue'
import { twinOptions } from '../src/admin/models.js'

const TPL = [{ name: 'panel.distribution', label: '配电箱（含导轨电表）', type: 'panel' }, { name: 'elec.meter', label: '导轨电表', type: 'part' }]
const MODEL = { id: 3, category_code: 'power_meter', category_name: '电表', brand_id: 1, brand_name: '正泰', model_no: 'M-1', name: '旧名', rated: {},
  status: 'draft', verify: 'manual', twin_template: 'meter', note: '', latest_version: null, profile_count: 0, variant_count: 0 }
const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const mounted = []
async function mountAt(C, path) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/models/:id', name: 'model', component: { render: () => null } }, { path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push(path); await router.isReady()
  const w = mount(C, { attachTo: document.body, global: { plugins: [router] } }); mounted.push(w)
  await settle(); return w
}
const $ = (sel) => document.body.querySelector(sel)
let anim
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined   // 同 p1-01：jsdom 里弹层动画会抛 AbortError
  me.value = fixtureMe('platform_admin')
  api.twinTemplates = vi.fn(async () => TPL.map((t) => ({ ...t })))
  api.createModel = vi.fn(async (b) => ({ id: 9, ...b }))
  api.updateModel = vi.fn(async (id, b) => ({ ...MODEL, ...b }))
  api.model = vi.fn(async () => ({ model: { ...MODEL }, variants: [], profiles: [] }))
})
afterEach(() => { Element.prototype.animate = anim; while (mounted.length) mounted.pop().unmount(); me.value = null; document.body.innerHTML = '' })

test('twinOptions：设备在前、部件分组；清单外的当前值单列', () => {
  expect(twinOptions(TPL).map((o) => [o.value, o.group])).toEqual([['panel.distribution', '设备'], ['elec.meter', '部件']])
  expect(twinOptions(TPL, 'elec.meter')).toHaveLength(2)
  expect(twinOptions(TPL, 'meter')[0]).toEqual({ value: 'meter', label: 'meter（清单外，请改选）', group: '当前值' })
})

describe('新建型号弹窗', () => {
  test('下拉显示中文名和模板名，默认不关联；选中后提交模板名', async () => {
    const w = await mountAt(Models, '/models')
    const vm = w.vm.$.setupState
    vm.openModel(); await settle()
    expect(api.twinTemplates).toHaveBeenCalledTimes(1)
    const trigger = $('[data-testid=md-twin]')
    expect(trigger.tagName).toBe('BUTTON')   // 不再是文本框
    expect(trigger.textContent).toContain('不关联')
    trigger.click(); await settle()
    const opt = $('[data-testid="opt-panel.distribution"]')
    expect(opt.textContent).toContain('配电箱（含导轨电表）')
    expect(opt.textContent).toContain('panel.distribution')
    expect($('[data-testid="opt-elec.meter"]').textContent).toContain('导轨电表')
    Object.assign(vm.md.f, { category_code: 'power_meter', brand_id: 1, model_no: 'X-1', twin_template: 'panel.distribution' })
    await vm.saveModel()
    expect(api.createModel.mock.calls[0][0].twin_template).toBe('panel.distribution')
    vm.openModel(); Object.assign(vm.md.f, { category_code: 'power_meter', brand_id: 1, model_no: 'X-2' })
    await vm.saveModel()
    expect(api.createModel.mock.calls[1][0].twin_template).toBe(null)
  })
})

describe('编辑型号弹窗', () => {
  test('库里清单外的旧值显示「清单外，请改选」，不改它就不发 twin_template', async () => {
    const w = await mountAt(ModelDetail, '/models/3')
    const vm = w.vm.$.setupState
    await vm.openEdit(); await settle()
    expect($('[data-testid=me-twin]').textContent).toContain('meter（清单外，请改选）')
    vm.me_.f.name = '新名'
    await vm.saveEdit()
    expect(api.updateModel).toHaveBeenCalledWith(3, { name: '新名' })
  })
  test('改选清单里的模板 / 选「不关联」时发新值', async () => {
    const w = await mountAt(ModelDetail, '/models/3')
    const vm = w.vm.$.setupState
    await vm.openEdit(); await settle()
    $('[data-testid=me-twin]').click(); await settle()
    $('[data-testid="opt-elec.meter"]').click(); await settle()
    expect($('[data-testid=me-twin]').textContent).toContain('导轨电表')
    await vm.saveEdit()
    expect(api.updateModel).toHaveBeenLastCalledWith(3, { twin_template: 'elec.meter' })
    await vm.openEdit(); vm.me_.f.twin_template = ''
    await vm.saveEdit()
    expect(api.updateModel).toHaveBeenLastCalledWith(3, { twin_template: null })
  })
})
