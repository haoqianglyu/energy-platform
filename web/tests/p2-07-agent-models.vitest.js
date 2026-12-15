// P2-07 服务商的型号库（前端）。开关 AGENT_MODELS 只认 /api/admin/me 的 features.agent_models === true。
// 开：服务商分「公共型号」「我的型号」，能建自己的型号和品牌、改自己的；平台看得到私有的归哪家。关：服务商还是只读。真挂载组件，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({})), NAMES = ['models', 'model', 'modelBrands', 'modelCategories', 'stationTypes', 'twinTemplates', 'createModel', 'createBrand', 'updateBrand', 'specs']
vi.mock('../src/admin/api.js', async (orig) => { const m = await orig(); return { ...m, api: { ...m.api, ...Object.fromEntries(NAMES.map((k) => [k, (...a) => api[k](...a)])) } } })
import { me } from '../src/admin/me.js'
import Models from '../src/admin/views/Models.vue'
import ModelDetail from '../src/admin/views/ModelDetail.vue'
import { brandFits, dupScope, ownModels } from '../src/admin/models.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (t) => document.body.querySelector(`[data-testid="${t}"]`)
const click = async (t) => { const e = $(t); expect(e, t).not.toBeNull(); e.click(); await settle() }
const set = async (e, v) => { expect(e).not.toBeNull(); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); await settle() }
const PUB = { visibility: 'public', mine: false, owner_name: null, owner_id: null }, MINE = { visibility: 'private', mine: true, owner_name: null, owner_id: 2 }
const M = (id, model_no, x) => ({ id, category_code: 'power_meter', category_name: '电表', brand_id: 1, brand_name: '正泰', model_no, name: '', status: 'active', verify: 'manual', twin_template: null, note: '', variant_count: 0, latest_version: null, ...x })
const B = (id, code, name, x) => ({ id, code, name, aliases: [], status: 'active', locked: false, model_count: 0, ...x })
const CAT = (code, name, x) => ({ code, name, group_name: '电气', role: 'asset', legacy_kind: 'other', sort: 1, status: 'active', locked: false, model_count: 0, ...x })
const mounted = []
let router
async function open(C, role, on, path = '/models') {
  const full = fixtureMe(role); me.value = { ...full, ...(on ? { features: { agent_models: true } } : {}) }
  router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/models/:id', name: 'model', component: { render: () => null } }, { path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push(path); await router.isReady()
  const w = mount(C, { attachTo: document.body, global: { plugins: [router] } }); mounted.push(w); await settle(); return w
}
let anim
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  Object.assign(api, {
    models: vi.fn(async (p) => { const it = p.visibility === 'private' ? [M(7, 'XN-1', { ...MINE, status: 'draft' })] : [M(1, 'DTSU666', PUB)]; return { items: it, page: 1, page_size: 20, total: 1, facets: {} } }),
    modelBrands: vi.fn(async () => [B(1, 'chint', '正泰', PUB), B(5, 'a2-00000000', '锡能', MINE)]), stationTypes: async () => [], twinTemplates: async () => [], specs: async () => [],
    modelCategories: async () => [CAT('power_meter', '电表', { model_scope: 'agent' }), CAT('air_compressor', '空压机', { model_scope: 'platform' })],
    createModel: vi.fn(async (b) => ({ id: 9, ...b, status: 'draft', hint: null })), createBrand: vi.fn(async (b) => B(6, 'a2-11111111', b.name, MINE)), updateBrand: vi.fn(async () => ({})),
  })
})
afterEach(() => { Element.prototype.animate = anim; while (mounted.length) mounted.pop().unmount(); me.value = null; document.body.innerHTML = '' })

describe('服务商的型号库', () => {
  test('关：只读，没有公共 / 我的，请求不带 visibility', async () => {
    await open(Models, 'agent_admin', false)
    expect([$('models-vis'), $('model-new')]).toEqual([null, null]); expect($('readonly-badge')).not.toBeNull()
    expect(api.models.mock.calls[0][0]).not.toHaveProperty('visibility')
  })
  test('开：默认公共；切到「我的型号」列自己的，进地址栏、清掉筛选', async () => {
    const w = await open(Models, 'agent_admin', true)
    expect(api.models.mock.calls.at(-1)[0].visibility).toBe('public'); expect($('model-row-1')).not.toBeNull()
    w.vm.$.setupState.list.filters.category = ['power_meter']; await settle()
    await click('vis-mine')
    const p = api.models.mock.calls.at(-1)[0]
    expect([p.visibility, p.category, p.vis]).toEqual(['private', undefined, undefined]); expect($('model-row-7')).not.toBeNull()
    expect(router.currentRoute.value.query).toEqual({ vis: 'mine' })
  })
  test('新建型号：只列服务商能建的类别；现场建品牌不用填编码，建好直接选上', async () => {
    const w = await open(Models, 'agent_admin', true), st = w.vm.$.setupState
    await click('model-new'); expect(st.catOpts.map((c) => c.value)).toEqual(['power_meter'])
    st.md.f.category_code = 'power_meter'; await settle()
    await click('md-brand-new'); expect(document.querySelector('#bd-code')).toBe(null)
    await set($('bd-name'), '新牌子'); await click('bd-save')
    expect(api.createBrand.mock.calls[0][0]).toEqual({ name: '新牌子', aliases: [] }); expect(st.md.open).toBe(true); expect(st.md.f.brand_id).toBe(6)
    await set(document.querySelector('#md-no'), 'X-1'); await click('md-save')
    expect(api.createModel.mock.calls[0][0]).toMatchObject({ brand_id: 6, model_no: 'X-1' }); expect(router.currentRoute.value.path).toBe('/models/9')
  })
  test('品牌：只有自己的能改；类别、站房类型没有新建', async () => {
    await open(Models, 'agent_admin', true, '/models?tab=brands')
    expect($('brand-owner-5').textContent).toBe('我的'); expect($('brand-menu-a2-00000000')).not.toBeNull(); expect($('brand-menu-chint')).toBe(null); expect($('brand-new')).not.toBeNull()
    while (mounted.length) mounted.pop().unmount()
    await open(Models, 'agent_admin', true, '/models?tab=categories'); expect($('readonly-badge')).not.toBeNull(); expect($('cat-menu-power_meter')).toBe(null)
  })
  test('平台：列表看得到私有型号归哪家，没有公共 / 我的；新建品牌不和服务商私有的比重名', async () => {
    api.models = async () => ({ items: [M(7, 'XN-1', { visibility: 'private', mine: false, owner_name: '甲方' })], page: 1, page_size: 20, total: 1, facets: {} })
    await open(Models, 'platform_admin', true)
    expect($('model-owner-7').textContent).toContain('甲方'); expect($('models-vis')).toBe(null); expect(ownModels(me.value)).toBe(false)
    const bs = [{ id: 1, visibility: 'public', status: 'active' }, { id: 2, visibility: 'private', status: 'active', owner_id: 2 }, { id: 3, visibility: 'public', status: 'disabled' }, { id: 4, visibility: 'private', status: 'active', owner_id: 3 }]
    expect([[undefined, true], [bs[1], true], [bs[1], false], [undefined, false]].map(([b, p]) => dupScope(bs, b, p).map((x) => x.id))).toEqual([[1, 3], [1, 2], [1, 2], [1, 2, 4]])
  })
  test('详情：自己的能改，公共的只读；开关关时自己的也只读', async () => {
    for (const [on, x, edit] of [[true, MINE, true], [true, PUB, false], [false, {}, false]]) {
      api.model = async () => ({ model: M(7, 'XN-1', x), variants: [], profiles: [] })
      await open(ModelDetail, 'agent_admin', on, '/models/7')
      expect([!!$('model-edit'), !!$('variant-new'), !$('readonly-badge')]).toEqual([edit, edit, edit])
      while (mounted.length) mounted.pop().unmount()
    }
  })
  test('自己的型号停产后：不能新增用法、不能发布，草稿还能作废；返回落到「我的型号」', async () => {
    const draft = { id: 3, variant_id: 2, version: 1, status: 'draft', transport: 'modbus', content: { polls: [], points: [], alarms: [] }, errors: [] }
    for (const [status, can] of [['active', true], ['retired', false]]) {
      api.model = async () => ({ model: M(7, 'XN-1', { ...MINE, status }), variants: [{ id: 2, code: 'default', name: '默认', profiles: [draft] }], profiles: [draft] })
      const w = await open(ModelDetail, 'agent_admin', true, '/models/7')
      expect([!!$('variant-new'), !!$('publish'), !!$('void')]).toEqual([can, can, true])
      w.element.querySelector('button').click(); await settle(); expect(router.currentRoute.value.fullPath).toBe('/models?vis=mine')
      while (mounted.length) mounted.pop().unmount()
    }
  })
  test('平台给公共型号选品牌：不列服务商私有的；私有型号只列公共的和同一家的', async () => {
    const pub = { visibility: 'public', owner_id: null }, a = { visibility: 'private', owner_name: '同名', owner_id: 2 }, b = { visibility: 'private', owner_name: '同名', owner_id: 3 }
    expect([null, pub, a].map((m) => [pub, a, b].map((x) => brandFits(x, m, true)))).toEqual([[true, false, false], [true, false, false], [true, true, false]])
    expect([brandFits(a, a, false), brandFits(b, a, false), brandFits(a, null, false)]).toEqual([true, false, true]); expect(brandFits({}, null, true)).toBe(true)   // 开关关时没有 visibility
    api.modelBrands = async () => [B(1, 'chint', '正泰', PUB), B(5, 'a2-00000000', '锡能', { ...MINE, mine: false, owner_name: '甲' })]
    const w = await open(Models, 'platform_admin', true); w.vm.$.setupState.md.f.category_code = 'power_meter'; await settle()
    expect(w.vm.$.setupState.brandOpts.map((o) => o.value)).toEqual([1])
  })
  test('改自己的品牌：名称没动就不查重，新加的别名照查', async () => {
    api.modelBrands = async () => [B(1, 'chint', '正泰', { ...PUB, aliases: ['CHINT'] }), B(5, 'a2-00000000', '正泰', MINE)]
    const w = await open(Models, 'agent_admin', true, '/models?tab=brands'), st = w.vm.$.setupState
    st.openBrand(st.brands[1]); await settle(); await set($('bd-alias'), 'ZT'); expect([$('bd-dup'), $('bd-alias-dup')]).toEqual([null, null])
    await set($('bd-alias'), 'CHINT'); expect($('bd-alias-dup')).not.toBeNull()
  })
})
