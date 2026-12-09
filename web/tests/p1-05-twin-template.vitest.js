// P1-05 型号的 3D 图元模板改下拉：新建弹窗 / 编辑弹窗显示中文名 + 模板名，可搜，有「不关联」；库里清单外的旧值单列一项，不改它就不发；
// 清单加载失败不当空清单（不判「清单外」，字段下提示 + 重试）。交互都走界面：点下拉、在搜索框输入、点选项、点保存。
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

const TPL = [{ name: 'panel.distribution', label: '配电箱（含导轨电表）', type: 'panel' }, { name: 'module.ai8', label: '8 路模拟量采集模块', type: 'module' },
  { name: 'elec.meter', label: '导轨电表', type: 'part' }]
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
const click = async (sel) => { const e = $(sel); expect(e, sel).not.toBeNull(); e.click(); await settle() }
// 下拉弹层里的搜索框 / 当前看得见的选项（被搜索筛掉的项不渲染或隐藏）
const search = async (v) => { const e = $('[data-slot="combobox-content"] input'); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); await settle() }
const shown = () => [...document.querySelectorAll('[data-slot="combobox-content"] [role=option]')].filter((e) => !e.hidden && e.style.display !== 'none')
const shownTpl = () => shown().map((e) => e.dataset.testid).filter(Boolean).map((t) => t.replace(/^opt-/, ''))
const optByText = (t) => shown().find((e) => e.textContent.trim() === t)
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

test('twinOptions：设备在前、部件分组；清单外的当前值单列；清单未知（null）时不判清单外', () => {
  expect(twinOptions(TPL).map((o) => [o.value, o.group])).toEqual([['panel.distribution', '设备'], ['module.ai8', '设备'], ['elec.meter', '部件']])
  expect(twinOptions(TPL, 'elec.meter')).toHaveLength(3)
  expect(twinOptions(TPL, 'meter')[0]).toEqual({ value: 'meter', label: 'meter（清单外，请改选）', group: '当前值' })
  expect(twinOptions(null, 'panel.distribution')).toEqual([{ value: 'panel.distribution', label: 'panel.distribution', group: '当前值' }])
  expect(twinOptions(null, '')).toEqual([])
})

describe('新建型号弹窗', () => {
  async function openNew() {
    const w = await mountAt(Models, '/models')
    const vm = w.vm.$.setupState
    vm.openModel(); await settle()
    Object.assign(vm.md.f, { category_code: 'power_meter', brand_id: 1, model_no: 'X-1' }); await settle()   // 类别 / 品牌 / 型号号不是本用例的对象
    return vm
  }
  test('按中文名 / 模板名搜索，点选项选中后提交模板名', async () => {
    await openNew()
    expect(api.twinTemplates).toHaveBeenCalledTimes(1)
    const trigger = $('[data-testid=md-twin]')
    expect(trigger.tagName).toBe('BUTTON')   // 不再是文本框
    expect(trigger.textContent).toContain('不关联')
    await click('[data-testid=md-twin]')
    expect(shownTpl()).toEqual(['panel.distribution', 'module.ai8', 'elec.meter'])
    expect($('[data-testid="opt-panel.distribution"]').textContent).toContain('配电箱（含导轨电表）')
    expect($('[data-testid="opt-panel.distribution"]').textContent).toContain('panel.distribution')
    await search('配电箱')   // 中文名
    expect(shownTpl()).toEqual(['panel.distribution'])
    await search('elec.meter')   // 模板名
    expect(shownTpl()).toEqual(['elec.meter'])
    await search('ai8')
    expect(shownTpl()).toEqual(['module.ai8'])
    await click('[data-testid="opt-module.ai8"]')
    expect($('[data-testid=md-twin]').textContent).toContain('8 路模拟量采集模块')
    await click('[data-testid=md-save]')
    expect(api.createModel).toHaveBeenCalledTimes(1)
    expect(api.createModel.mock.calls[0][0].twin_template).toBe('module.ai8')
  })
  test('选了又点「不关联」→ 提交 null', async () => {
    await openNew()
    await click('[data-testid=md-twin]')
    await click('[data-testid="opt-panel.distribution"]')
    await click('[data-testid=md-twin]')
    const clear = optByText('不关联'); expect(clear).toBeTruthy(); clear.click(); await settle()
    expect($('[data-testid=md-twin]').textContent).toContain('不关联')
    await click('[data-testid=md-save]')
    expect(api.createModel.mock.calls[0][0].twin_template).toBe(null)
  })
  test('清单加载失败：提示 + 重试（点击区 ≥ 40px），重试成功后提示消失、选项出来', async () => {
    api.twinTemplates = vi.fn().mockRejectedValueOnce(new Error('boom')).mockResolvedValue(TPL.map((t) => ({ ...t })))
    await openNew()
    expect($('[data-testid=md-twin-err]').textContent).toContain('模板清单加载失败')
    expect($('[data-testid=md-twin-retry]').className).toMatch(/\bh-10\b/)
    expect($('[data-testid=md-twin-retry]').className).toMatch(/\bmin-w-10\b/)
    await click('[data-testid=md-twin-retry]')
    expect(api.twinTemplates).toHaveBeenCalledTimes(2)
    expect($('[data-testid=md-twin-err]')).toBeNull()
    await click('[data-testid=md-twin]')
    expect(shownTpl()).toEqual(['panel.distribution', 'module.ai8', 'elec.meter'])
  })
})

describe('编辑型号弹窗', () => {
  async function openEdit(model = MODEL) {
    api.model = vi.fn(async () => ({ model: { ...model }, variants: [], profiles: [] }))
    const w = await mountAt(ModelDetail, '/models/3')
    const vm = w.vm.$.setupState
    await click('[data-testid=model-edit]')
    return vm
  }
  test('库里清单外的旧值显示「清单外，请改选」，不改它就不发 twin_template', async () => {
    const vm = await openEdit()
    expect($('[data-testid=me-twin]').textContent).toContain('meter（清单外，请改选）')
    vm.me_.f.name = '新名'
    await click('[data-testid=me-save]')
    expect(api.updateModel).toHaveBeenCalledWith(3, { name: '新名' })
  })
  test('搜索后点选清单里的模板 → 发新值', async () => {
    await openEdit()
    await click('[data-testid=me-twin]')
    await search('导轨电表')   // 中文名：配电箱的中文名里也有「导轨电表」
    expect(shownTpl()).toEqual(['panel.distribution', 'elec.meter'])
    await search('elec')
    expect(shownTpl()).toEqual(['elec.meter'])
    await click('[data-testid="opt-elec.meter"]')
    expect($('[data-testid=me-twin]').textContent).toContain('导轨电表')
    await click('[data-testid=me-save]')
    expect(api.updateModel).toHaveBeenLastCalledWith(3, { twin_template: 'elec.meter' })
  })
  test('已有清单内的值，点「不关联」→ 发 null', async () => {
    await openEdit({ ...MODEL, twin_template: 'panel.distribution' })
    expect($('[data-testid=me-twin]').textContent).toContain('配电箱（含导轨电表）')
    await click('[data-testid=me-twin]')
    const clear = optByText('不关联'); expect(clear).toBeTruthy(); clear.click(); await settle()
    expect($('[data-testid=me-twin]').textContent).toContain('不关联')
    await click('[data-testid=me-save]')
    expect(api.updateModel).toHaveBeenLastCalledWith(3, { twin_template: null })
  })
  test('清单请求未返回 / 失败：当前值原样列出、不判「清单外」；字段下提示，重试后恢复', async () => {
    let fail
    api.twinTemplates = vi.fn(() => new Promise((_, rej) => { fail = rej }))
    await openEdit({ ...MODEL, twin_template: 'panel.distribution' })
    expect($('[data-testid=me-twin]').textContent).toContain('panel.distribution')   // 请求还没返回
    expect($('[data-testid=me-twin]').textContent).not.toContain('清单外')
    expect($('[data-testid=me-twin-err]')).toBeNull()
    fail(new Error('boom')); await settle()
    expect($('[data-testid=me-twin]').textContent).not.toContain('清单外')
    expect($('[data-testid=me-twin-err]').textContent).toContain('模板清单加载失败')
    expect($('[data-testid=me-twin-retry]').className).toMatch(/\bh-10\b.*\bmin-w-10\b/)   // 点击区 ≥ 40px
    await click('[data-testid=me-twin]')
    expect(shown().map((e) => e.textContent)).toEqual(expect.arrayContaining([expect.stringContaining('panel.distribution')]))
    expect(shown().some((e) => e.textContent.includes('清单外'))).toBe(false)
    api.twinTemplates = vi.fn(async () => TPL.map((t) => ({ ...t })))
    await click('[data-testid=me-twin]')   // 收起下拉再点重试
    await click('[data-testid=me-twin-retry]')
    expect($('[data-testid=me-twin-err]')).toBeNull()
    expect($('[data-testid=me-twin]').textContent).toContain('配电箱（含导轨电表）')
  })
})
