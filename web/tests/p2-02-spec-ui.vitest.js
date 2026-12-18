// P2-02 系列 / 规格页面、添加设备选规格（前端）。开关 MODEL_SPEC 只认 /api/admin/me 的 features.model_spec === true。
// 关（键缺失或 false）：型号库列表、型号详情、添加设备三处的 HTML 和合并前逐字相同（快照在 P2-01b 头 d7d565d 上生成后冻结，
// 只去掉 Vue 的占位注释），也不请求规格接口。开：列表叫「系列」并显示规格数；详情多「规格」页签（加一条、粘贴一张表、编辑，写入口只给平台管理员）；
// 添加设备多一级「规格」，只有一条时自动选上并隐藏，选了非默认规格才带 spec_id。真挂载组件，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, ...Object.fromEntries(['models', 'model', 'modelBrands', 'modelCategories', 'stationTypes', 'twinTemplates', 'assets', 'assignDevice',
    'specs', 'createSpec', 'updateSpec', 'batchSpecs'].map((k) => [k, fw(k)])) } }
})
import { me } from '../src/admin/me.js'
import { ApiError } from '../src/admin/api.js'
import Models from '../src/admin/views/Models.vue'
import ModelDetail from '../src/admin/views/ModelDetail.vue'
import AddDeviceDialog from '../src/admin/components/AddDeviceDialog.vue'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (t) => document.body.querySelector(`[data-testid="${t}"]`)
const click = async (t) => { const e = $(t); expect(e, t).not.toBeNull(); e.click(); await settle() }
const set = async (t, v) => { const e = $(t); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); e.dispatchEvent(new Event('change', { bubbles: true })); await settle() }
// Vue 的 v-if 占位注释不算页面内容；对话框入场动画的行内样式（透明度、模糊、变形）随时间变，不比
const html = () => document.body.innerHTML.replace(/<!--[\s\S]*?-->/g, '').replace(/ style="[^"]*(?:opacity|transform|filter)[^"]*"/g, '')

const M = (id, model_no, x = {}) => ({ id, category_code: 'power_meter', category_name: '电表', brand_id: 1, brand_name: '正泰', model_no, name: `${model_no} 电表`, rated: {},
  status: 'active', verify: 'manual', twin_template: null, note: '', latest_version: 1, profile_count: 1, variant_count: 1, ...x })
const MODELS = [M(2, 'DTSU666'), M(3, 'DDSU666')]
const VARIANTS = [{ id: 7, model_id: 2, code: 'default', name: '全点表', note: '', status: 'active', profiles: [] }]
const PROFILE = { id: 70, model_id: 2, variant_id: 7, version: 1, transport: 'modbus', status: 'published', note: '首版', created_at: '2026-11-01T00:00:00Z', published_at: '2026-11-01T00:00:00Z',
  content: { polls: [{ fc: 3, start: 0, count: 2 }], points: [{ key: 'p_total', addr: 0, type: 'float32', unit: 'kW' }] }, errors: [] }
const S = (id, suffix, x = {}) => ({ id, model_id: 2, suffix, model_no: 'DTSU666' + suffix, rated: {}, variant_id: null, status: 'active', sort: 0, is_default: suffix === '', ...x })
const SPECS = [S(21, ''), S(22, '-H', { rated: { ct_ratio: 100 } }), S(23, '-M', { rated: { ct_ratio: 200 } })]
const page = (items) => ({ items, page: 1, page_size: 20, total: items.length, facets: {} })

function stub() {
  for (const k of Object.keys(api)) delete api[k]
  Object.assign(api, {
    models: vi.fn(async () => page(MODELS.map((m) => ({ ...m })))), modelBrands: async () => [{ id: 1, code: 'chint', name: '正泰', aliases: [], status: 'active', model_count: 2 }],
    modelCategories: async () => [{ code: 'power_meter', name: '电表', group_name: '电气', status: 'active', legacy_kind: 'meter', model_count: 2 }], stationTypes: async () => [],
    twinTemplates: async () => [], assets: vi.fn(async () => page([])), assignDevice: vi.fn(async (_, b) => ({ id: 1, code: b.code })),
    model: vi.fn(async () => ({ model: { ...MODELS[0] }, variants: VARIANTS.map((v) => ({ ...v, profiles: [{ ...PROFILE }] })), profiles: [{ ...PROFILE }],
      ...(me.value?.features?.model_spec === true ? { specs: SPECS.map((s) => ({ ...s })) } : {}) })),
    specs: vi.fn(async (id) => (id === 2 ? SPECS.map((s) => ({ ...s })) : [S(31, '', { model_id: 3, model_no: 'DDSU666' })])),
    createSpec: vi.fn(async (id, b) => S(99, b.suffix, b)), updateSpec: vi.fn(async (id, sid, b) => ({ ...SPECS.find((s) => s.id === sid), ...b })),
    batchSpecs: vi.fn(async (id, items) => items.map((b, i) => S(100 + i, b.suffix, b))),
  })
}
const mounted = []
async function mountAt(C, path, props) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/models/:id', name: 'model', component: { render: () => null } }, { path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push(path); await router.isReady()
  const w = mount(C, { attachTo: document.body, props, global: { plugins: [router] } }); mounted.push(w)
  await settle(); return { w, router }
}
async function dialog() {
  while (mounted.length) mounted.pop().unmount()
  document.body.innerHTML = ''
  const { w } = await mountAt(AddDeviceDialog, '/', { open: false, project: { id: 21, agent: { id: 3, is_direct: false } }, gateway: 'gw-1', buses: [{ code: 'b1', driver: 'modbus_rtu' }] })
  await w.setProps({ open: true }); await settle()
  const st = w.vm.$.setupState; st.cat = 'power_meter'; await settle(); st.brand = '1'; await settle()
  return w
}
const pickModel = async (w, id) => { w.vm.$.setupState.model = String(id); await settle(); await set('dev-code', 'meter-c9'); await set('dev-unit', '9') }
const withFlag = (role, on) => ({ ...fixtureMe(role), ...(on === undefined ? {} : { features: { model_spec: on } }) })

let anim
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  stub()
})
afterEach(() => { Element.prototype.animate = anim; while (mounted.length) mounted.pop().unmount(); me.value = null; document.body.innerHTML = '' })

describe('开关关（键缺失 / false）：三处和合并前一样', () => {
  for (const [tag, flag] of [['键缺失', undefined], ['false', false]]) {
    test(`型号库列表（${tag}）`, async () => {
      me.value = withFlag('platform_admin', flag); await mountAt(Models, '/models')
      await expect(html()).toMatchFileSnapshot('__snapshots__/p2-02-off/models.html')
      expect(api.specs).not.toHaveBeenCalled()
    })
    test(`型号详情（${tag}）`, async () => {
      me.value = withFlag('platform_admin', flag); await mountAt(ModelDetail, '/models/2?tab=specs')
      await expect(html()).toMatchFileSnapshot('__snapshots__/p2-02-off/model-detail.html')
      expect($('tab-specs')).toBe(null)
    })
    test(`添加设备（${tag}）：选了型号也没有规格一级，请求体不带 spec_id`, async () => {
      me.value = withFlag('agent_admin', flag); const w = await dialog(); await pickModel(w, 2)
      await expect(html()).toMatchFileSnapshot('__snapshots__/p2-02-off/add-device.html')
      await click('add-save')
      expect(api.assignDevice.mock.calls.at(-1)[1]).toEqual({ code: 'meter-c9', name: 'DTSU666 电表', gateway_id: 'gw-1', bus: 'b1', conn: { unit_id: 9 }, model: { model_id: 2, ownership: 'platform' } })
      expect(api.specs).not.toHaveBeenCalled()
    })
  }
})

describe('开关开：型号库列表', () => {
  test('标题改「系列」，多一列规格数（按本页逐个取规格）', async () => {
    me.value = withFlag('agent_admin', true); await mountAt(Models, '/models')
    expect($('tab-models').textContent).toContain('系列')
    expect($('col-specs').textContent).toBe('规格')
    expect($('spec-n-2').textContent.trim()).toBe('3'); expect($('spec-n-3').textContent.trim()).toBe('1')
    expect(api.specs.mock.calls.map((c) => c[0]).sort()).toEqual([2, 3])
  })
  test('取规格失败显示 —，不影响列表', async () => {
    me.value = withFlag('platform_admin', true); api.specs = vi.fn(async () => { throw new ApiError(500, 'x') })
    await mountAt(Models, '/models')
    expect($('spec-n-2').textContent.trim()).toBe('—'); expect($('model-row-3')).toBeTruthy()
  })
})

describe('开关开：型号详情「规格」页签', () => {
  test('平台管理员：页签进地址栏，列出规格，有加一条 / 粘贴 / 编辑', async () => {
    me.value = withFlag('platform_admin', true); const { router } = await mountAt(ModelDetail, '/models/2')
    expect($('detail-tabs')).toBeTruthy(); expect($('specs-panel')).toBe(null)
    await click('tab-specs'); await settle()
    expect(router.currentRoute.value.query.tab).toBe('specs')
    expect($('specs-panel')).toBeTruthy(); expect($('variants')).toBe(null)
    expect($('spec-row-22').textContent).toContain('互感器变比 100')   // 额定参数显示中文名
    for (const t of ['spec-new', 'spec-paste', 'spec-edit-22', 'spec-card-edit-22']) expect($(t), t).toBeTruthy()
  })
  test('服务商只读：没有写按钮', async () => {
    me.value = withFlag('agent_admin', true); await mountAt(ModelDetail, '/models/2?tab=specs')
    expect($('specs-panel')).toBeTruthy()
    for (const t of ['spec-new', 'spec-paste', 'spec-edit-22', 'spec-card-edit-22']) expect($(t), t).toBe(null)
  })
  test('停产系列不能再加规格（编辑照常）', async () => {
    me.value = withFlag('platform_admin', true)
    const base = api.model; api.model = vi.fn(async () => { const d = await base(); d.model.status = 'retired'; return d })
    await mountAt(ModelDetail, '/models/2?tab=specs')
    expect($('spec-new')).toBe(null); expect($('spec-paste')).toBe(null); expect($('spec-edit-22')).toBeTruthy()
  })
  test('加一条：完整型号不填就不传，额定参数按「键 = 值」解析成数字', async () => {
    me.value = withFlag('platform_admin', true); await mountAt(ModelDetail, '/models/2?tab=specs')
    await click('spec-new'); await set('sd-suffix', '-L'); await set('sd-rated', 'ct_ratio = 50\nnote = 低量程')
    await click('sd-save')
    expect(api.createSpec).toHaveBeenCalledWith(2, { suffix: '-L', rated: { ct_ratio: 50, note: '低量程' }, variant_id: null, sort: 0 })
    expect(api.model).toHaveBeenCalledTimes(2)   // 存完重新取详情
  })
  test('额定参数写错不让存', async () => {
    me.value = withFlag('platform_admin', true); await mountAt(ModelDetail, '/models/2?tab=specs')
    await click('spec-new'); await set('sd-suffix', '-L'); await set('sd-rated', 'ct_ratio')
    expect($('sd-save').disabled).toBe(true)
  })
  test('编辑改后缀：拼出来的完整型号跟着改，并一起传 model_no（后端不重拼）', async () => {
    me.value = withFlag('platform_admin', true); await mountAt(ModelDetail, '/models/2?tab=specs')
    await click('spec-edit-22'); await set('sd-suffix', '-HX')
    expect($('sd-no').value).toBe('DTSU666-HX')
    await click('sd-save')
    expect(api.updateSpec).toHaveBeenCalledWith(2, 22, { suffix: '-HX', model_no: 'DTSU666-HX' })
  })
  test('编辑：完整型号是自定义的，改后缀不动它；没改什么不发请求', async () => {
    me.value = withFlag('platform_admin', true)
    SPECS[2] = S(23, '-M', { model_no: 'DTSU666M-200', rated: { ct_ratio: 200 } })
    try {
      await mountAt(ModelDetail, '/models/2?tab=specs')
      await click('spec-edit-23'); await set('sd-suffix', '-M2'); expect($('sd-no').value).toBe('DTSU666M-200')
      await click('sd-save'); expect(api.updateSpec).toHaveBeenCalledWith(2, 23, { suffix: '-M2' })
      await click('spec-edit-22'); await click('sd-save'); expect(api.updateSpec).toHaveBeenCalledTimes(1)
    } finally { SPECS[2] = S(23, '-M', { rated: { ct_ratio: 200 } }) }
  })
  test('默认规格只能改排序', async () => {
    me.value = withFlag('platform_admin', true); await mountAt(ModelDetail, '/models/2?tab=specs')
    await click('spec-edit-21')
    expect($('sd-suffix')).toBe(null); expect($('sd-rated')).toBe(null)
    await set('sd-sort', '5'); await click('sd-save')
    expect(api.updateSpec).toHaveBeenCalledWith(2, 21, { sort: 5 })
  })
  test('粘贴一张表：预览逐行，提交批量；后端 422 的逐行问题落到对应行', async () => {
    me.value = withFlag('platform_admin', true); await mountAt(ModelDetail, '/models/2?tab=specs')
    await click('spec-paste')
    await set('paste-text', '后缀\t完整型号\tct_ratio\t用法\n-A\t\t150\tdefault\n-B\tDTSU666-BB\t300\t')
    expect($('paste-row-1').textContent).toContain('DTSU666-A'); expect($('paste-row-2').textContent).toContain('DTSU666-BB')
    api.batchSpecs = vi.fn(async () => { const e = new ApiError(422, '1 行有问题，整批未写入：第 2 行 该品牌下已有这个规格型号：DTSU666-BB', 'validation_failed'); e.rows = [{ row: 2, errors: ['该品牌下已有这个规格型号：DTSU666-BB'] }]; throw e })
    await click('paste-save')
    expect(api.batchSpecs).toHaveBeenCalledWith(2, [{ suffix: '-A', rated: { ct_ratio: 150 }, variant_id: 7 }, { suffix: '-B', model_no: 'DTSU666-BB', rated: { ct_ratio: 300 } }])
    expect($('paste-row-2').textContent).toContain('该品牌下已有这个规格型号'); expect($('paste-row-1').textContent).not.toContain('已有')
    expect($('spec-paste-dialog')).toBeTruthy()
  })
  test('粘贴：本地能看出的问题（后缀空、用法不存在）先拦住', async () => {
    me.value = withFlag('platform_admin', true); await mountAt(ModelDetail, '/models/2?tab=specs')
    await click('spec-paste'); await set('paste-text', '后缀,用法\n,default\n-C,nope')
    expect($('paste-row-1').textContent).toContain('后缀没填'); expect($('paste-row-2').textContent).toContain('没有用法「nope」')
    expect($('paste-save').disabled).toBe(true)
  })
})

describe('开关开：规格自审补的几条', () => {
  test('编辑只改状态：额定参数框没动就不发 rated（嵌套值、前导零不被改写）', async () => {
    me.value = withFlag('platform_admin', true)
    SPECS[1] = S(22, '-H', { rated: { range: { min: 0 }, on: true, code: '0402' } })
    try {
      await mountAt(ModelDetail, '/models/2?tab=specs')
      await click('spec-edit-22'); await click('sd-st-retired'); await click('sd-save')
      expect(api.updateSpec).toHaveBeenCalledWith(2, 22, { status: 'retired' })
    } finally { SPECS[1] = S(22, '-H', { rated: { ct_ratio: 100 } }) }
  })
  test('编辑只改一行额定参数：没改的行保留原值和类型（true / 字符串 "123" / null）', async () => {
    me.value = withFlag('platform_admin', true)
    SPECS[1] = S(22, '-H', { rated: { enabled: true, code: '123', kw: 10, n: null } })
    try {
      await mountAt(ModelDetail, '/models/2?tab=specs')
      await click('spec-edit-22'); await set('sd-rated', $('sd-rated').value.replace('kw = 10', 'kw = 11')); await click('sd-save')
      expect(api.updateSpec).toHaveBeenCalledWith(2, 22, { rated: { enabled: true, code: '123', kw: 11, n: null } })
    } finally { SPECS[1] = S(22, '-H', { rated: { ct_ratio: 100 } }) }
  })
  test('取规格数失败不缓存：再取时重试', async () => {
    me.value = withFlag('platform_admin', true); let fail = true
    api.specs = vi.fn(async () => { if (fail) throw new ApiError(500, 'x'); return [S(1, '')] })
    const { w } = await mountAt(Models, '/models')
    expect($('spec-n-2').textContent.trim()).toBe('—')
    fail = false; w.vm.$.setupState.list.items = MODELS.map((m) => ({ ...m })); await settle()
    expect($('spec-n-2').textContent.trim()).toBe('1')
  })
  test('编辑时清空完整型号：按系列号 + 后缀重拼并一起传', async () => {
    me.value = withFlag('platform_admin', true)
    SPECS[2] = S(23, '-M', { model_no: 'DTSU666M-200' })
    try {
      await mountAt(ModelDetail, '/models/2?tab=specs')
      await click('spec-edit-23'); await set('sd-no', ''); await click('sd-save')
      expect(api.updateSpec).toHaveBeenCalledWith(2, 23, { model_no: 'DTSU666-M' })
    } finally { SPECS[2] = S(23, '-M', { rated: { ct_ratio: 200 } }) }
  })
  test('后缀和本系列已有的重复：就地提示、不让存', async () => {
    me.value = withFlag('platform_admin', true); await mountAt(ModelDetail, '/models/2?tab=specs')
    await click('spec-new'); await set('sd-suffix', '_h')
    expect($('sd-suffix-dup').textContent).toContain('-H'); expect($('sd-save').disabled).toBe(true)
  })
  test('后端 409 原话显示（型号里带 50 / code 不被翻成别的意思）', async () => {
    me.value = withFlag('platform_admin', true); await mountAt(ModelDetail, '/models/2?tab=specs')
    api.createSpec = vi.fn(async () => { throw new ApiError(409, '该品牌下已有这个规格型号：GA50-code', 'already_exists') })
    await click('spec-new'); await set('sd-suffix', '-Q'); await click('sd-save')
    expect($('sd-err').textContent).toBe('该品牌下已有这个规格型号：GA50-code')
  })
  test('粘贴：和已有规格、本批别的行重复，长度 / 排序超限，本地逐行拦', async () => {
    me.value = withFlag('platform_admin', true); await mountAt(ModelDetail, '/models/2?tab=specs')
    await click('spec-paste')
    await set('paste-text', `后缀,完整型号,排序\n-h,,\n-Z,,\n-z,,\n-Y,DTSU666-M,\n${'x'.repeat(41)},,\n-W,,200000`)
    const t = (n) => $(`paste-row-${n}`).textContent
    expect(t(1)).toContain('本系列已有后缀 -H'); expect(t(2)).not.toContain('重复'); expect(t(3)).toContain('后缀和第 2 行重复')
    expect(t(4)).toContain('完整型号和已有的 DTSU666-M 重复'); expect(t(5)).toContain('最多 40'); expect(t(6)).toContain('0–100000')
    expect($('paste-save').disabled).toBe(true)
  })
})

describe('开关开：添加设备选规格', () => {
  test('停用的规格不列；剩一条就自动选上', async () => {
    me.value = withFlag('platform_admin', true)
    api.specs = vi.fn(async () => [S(21, ''), S(22, '-H', { status: 'retired' })])
    const w = await dialog(); await pickModel(w, 2)
    expect($('spec-pick')).toBe(null); expect(w.vm.$.setupState.spec).toBe('21')
  })
  test('只有一条规格：自动选上、不显示，请求体不带 spec_id', async () => {
    me.value = withFlag('agent_admin', true); const w = await dialog(); await pickModel(w, 3)
    expect(api.specs).toHaveBeenCalledWith(3); expect($('spec-pick')).toBe(null)
    await click('add-save')
    expect(api.assignDevice.mock.calls.at(-1)[1].model).toEqual({ model_id: 3, ownership: 'platform' })
  })
  test('多条规格：要选；选非默认带 spec_id 并提示会抄额定参数，选默认不带', async () => {
    me.value = withFlag('agent_admin', true); const w = await dialog(); await pickModel(w, 2)
    expect($('spec-pick')).toBeTruthy(); expect($('add-missing').textContent).toContain('规格'); expect($('add-save').disabled).toBe(true)
    w.vm.$.setupState.spec = '22'; await settle()
    expect($('spec-hint').textContent).toContain('ct_ratio 100')
    await click('add-save')
    expect(api.assignDevice.mock.calls.at(-1)[1].model).toEqual({ model_id: 2, ownership: 'platform', spec_id: 22 })
    const w2 = await dialog(); await pickModel(w2, 2); w2.vm.$.setupState.spec = '21'; await settle(); await click('add-save')
    expect(api.assignDevice.mock.calls.at(-1)[1].model).toEqual({ model_id: 2, ownership: 'platform' })
  })
  test('换型号清掉已选规格；取规格失败就地提示、可重试、不让配入', async () => {
    me.value = withFlag('agent_admin', true); const w = await dialog(); await pickModel(w, 2)
    w.vm.$.setupState.spec = '22'; await settle()
    w.vm.$.setupState.model = '3'; await settle(); expect(w.vm.$.setupState.spec).toBe('31')
    api.specs = vi.fn(async () => { throw new ApiError(500, '服务器出错') })
    w.vm.$.setupState.model = '2'; await settle()
    expect($('spec-err').textContent).toContain('服务器出错'); expect($('add-save').disabled).toBe(true)
    api.specs = vi.fn(async () => SPECS.map((s) => ({ ...s }))); await click('spec-retry')
    expect($('spec-err')).toBe(null); expect($('pick-spec')).toBeTruthy()
  })
  test('从闲置硬件装回：不取规格、不显示规格一级', async () => {
    me.value = withFlag('agent_admin', true); const w = await dialog(); await pickModel(w, 2)
    api.specs.mockClear(); await click('toggle-idle')
    expect($('spec-pick')).toBe(null); expect(api.specs).not.toHaveBeenCalled()
  })
})
