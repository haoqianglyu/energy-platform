// P2-05 新建型号按类别分表单、规格参数按 spec_schema 生成（前端）。开关 CATEGORY_FORMS 只认 /api/admin/me 的 features.category_forms === true。
// 关（键缺失或 false，类别接口就算带了 form_kind 也按关）：新建型号对话框的 HTML 和合并前逐字相同（快照在 main 6f4e0f4 上生成后冻结，
// 只去掉 Vue 的占位注释），请求体和以前一样不带 rated。开：按类别的 form_kind 多出各自字段，规格参数按 spec_schema 逐项生成，
// 请求体 rated 的键名和必填条件照 newco/category_forms.py 的 model_issues。真挂载组件，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, ...Object.fromEntries(['models', 'modelBrands', 'modelCategories', 'stationTypes', 'twinTemplates', 'createModel', 'specs'].map((k) => [k, fw(k)])) } }
})
import { me } from '../src/admin/me.js'
import Models from '../src/admin/views/Models.vue'
import { ratedBody, missing, specFields } from '../src/admin/modelForms.js'
import CONTRACT from './fixtures/p2-05-rated-contract.json'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (t) => document.body.querySelector(`[data-testid="${t}"]`)
const click = async (t) => { const e = $(t); expect(e, t).not.toBeNull(); e.click(); await settle() }
const set = async (t, v) => { const e = typeof t === 'string' ? $(t) : t; expect(e, String(t)).not.toBeNull(); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); e.dispatchEvent(new Event('change', { bubbles: true })); await settle() }
const html = () => document.body.innerHTML.replace(/<!--[\s\S]*?-->/g, '').replace(/ style="[^"]*(?:opacity|transform|filter)[^"]*"/g, '')

const SCHEMA = [{ key: 'i_max_a', name: '最大电流', unit: 'A', required: true }, { key: 'accuracy', name: '精度等级', unit: '', required: false }]
const CATS = [['power_meter', '电表', '电气', 'acq', 'meter', SCHEMA], ['chiller', '冷机', '冷站', 'asset', 'device', [{ key: 'cool_kw', name: '额定制冷量', unit: 'kW', required: true }]],
  ['pressure_sensor', '压力变送器', '传感器', 'acq', 'sensor', []], ['room_thermostat', '房间温控器', '暖通', 'asset', 'thermostat', []], ['edge_gateway', '边缘网关', '网关', 'gateway', 'gateway', []]]
const catRows = (withForms) => CATS.map(([code, name, group_name, role, form_kind, spec_schema], i) => ({ code, name, group_name, role, legacy_kind: 'other', sort: i * 10, status: 'active', locked: false,
  model_count: 0, ...(withForms ? { form_kind, model_scope: 'platform', spec_schema } : {}) }))
const page = (items) => ({ items, page: 1, page_size: 20, total: items.length, facets: {} })

function stub(withForms) {
  for (const k of Object.keys(api)) delete api[k]
  Object.assign(api, {
    models: vi.fn(async () => page([])), modelBrands: async () => [{ id: 1, code: 'chint', name: '正泰', aliases: [], status: 'active', model_count: 0 }],
    modelCategories: async () => catRows(withForms), stationTypes: async () => [], twinTemplates: async () => [], specs: vi.fn(async () => []),
    createModel: vi.fn(async (b) => ({ id: 9, ...b, status: 'draft' })),
  })
}
const mounted = []
async function open(role, flag, { withForms = flag === true } = {}) {
  stub(withForms)
  me.value = { ...fixtureMe(role), ...(flag === undefined ? {} : { features: { category_forms: flag } }) }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/models/:id', name: 'model', component: { render: () => null } }, { path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/models'); await router.isReady()
  const w = mount(Models, { attachTo: document.body, global: { plugins: [router] } }); mounted.push(w)
  await settle(); await click('model-new')
  return w
}
const pick = async (w, cat) => { const st = w.vm.$.setupState; st.md.f.category_code = cat; await settle(); st.md.f.brand_id = 1; await settle() }
const fillBase = async () => { await set($('model-dialog').querySelector('#md-no'), 'X-100'); await set($('model-dialog').querySelector('#md-name'), '测试型号') }
const saveBtn = () => $('md-save')
const lastBody = () => api.createModel.mock.calls.at(-1)[0]

let anim
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
})
afterEach(() => { Element.prototype.animate = anim; while (mounted.length) mounted.pop().unmount(); me.value = null; document.body.innerHTML = '' })

describe('开关关：新建型号对话框和合并前一样', () => {
  for (const [tag, flag, withForms] of [['键缺失', undefined, false], ['false', false, false], ['false 但类别带了 form_kind', false, true]]) {
    test(`电表类别（${tag}）：HTML 快照、请求体不带 rated`, async () => {
      const w = await open('platform_admin', flag, { withForms }); await pick(w, 'power_meter'); await fillBase()
      await expect(html()).toMatchFileSnapshot('__snapshots__/p2-05-off/model-dialog-meter.html')
      expect($('model-dialog').className).not.toContain('overflow-y-auto')
      expect(saveBtn().disabled).toBe(false)
      await click('md-save')
      expect(lastBody()).toEqual({ category_code: 'power_meter', brand_id: 1, model_no: 'X-100', name: '测试型号', verify: 'manual', twin_template: null, note: '' })
    })
    test(`传感器类别（${tag}）：没有量程也能提交`, async () => {
      const w = await open('platform_admin', flag, { withForms }); await pick(w, 'pressure_sensor'); await fillBase()
      await expect(html()).toMatchFileSnapshot('__snapshots__/p2-05-off/model-dialog-sensor.html')
      await click('md-save')
      expect(lastBody()).toEqual({ category_code: 'pressure_sensor', brand_id: 1, model_no: 'X-100', name: '测试型号', verify: 'manual', twin_template: null, note: '' })
    })
  }
})

describe('契约：前端 rated 和后端 model_issues 对得上（同一份 fixture，后端侧见 tests/test_p2_05_rated_contract.py）', () => {
  for (const c of CONTRACT.cases) {
    test(c.name, () => {
      const f = structuredClone(c.form)
      expect(ratedBody(c.kind, f, c.schema)).toEqual(c.rated)
      expect(missing(c.kind, f, c.schema).length === 0).toBe(c.front_ok)
    })
  }
})

describe('开关开：按 form_kind 分表单', () => {
  test('电表：相数、接入方式必选，规格参数按 spec_schema 生成（必填挡提交、可空不挡），请求体带 rated', async () => {
    const w = await open('platform_admin', true); await pick(w, 'power_meter'); await fillBase()
    expect($('mf-meter')).toBeTruthy(); expect($('model-dialog').className).toContain('overflow-y-auto')   // 表单变长，横屏要能在对话框里滚
    expect($('mf-spec-i_max_a').textContent).toContain('最大电流（A）'); expect($('mf-spec-accuracy').textContent).toContain('（可空）')
    expect($('md-missing').textContent).toBe('还差：相数、是否外接互感器、最大电流'); expect(saveBtn().disabled).toBe(true)
    await click('mf-phase-3P'); await click('mf-ct-true')
    expect($('md-missing').textContent).toBe('还差：最大电流'); expect(saveBtn().disabled).toBe(true)
    await set(document.getElementById('mf-spec-i_max_a'), '60')
    expect($('md-missing')).toBe(null); expect(saveBtn().disabled).toBe(false)
    await click('md-save')
    expect(lastBody()).toEqual({ category_code: 'power_meter', brand_id: 1, model_no: 'X-100', name: '测试型号', verify: 'manual', twin_template: null, note: '',
      rated: { i_max_a: 60, phase: '3P', ext_ct: true } })
  })
  test('电表选「直接接入」：ext_ct 是 false（不是缺）', async () => {
    const w = await open('platform_admin', true); await pick(w, 'power_meter'); await fillBase()
    await click('mf-phase-1P'); await click('mf-ct-false'); await set(document.getElementById('mf-spec-i_max_a'), '5'); await set(document.getElementById('mf-spec-accuracy'), '0.5S')
    expect($('mf-ct-false').getAttribute('aria-checked')).toBe('true')
    await click('md-save')
    expect(lastBody().rated).toEqual({ i_max_a: 5, accuracy: '0.5S', phase: '1P', ext_ct: false })
  })
  test('传感器：量程必填，下限要小于上限', async () => {
    const w = await open('platform_admin', true); await pick(w, 'pressure_sensor'); await fillBase()
    expect($('mf-sensor')).toBeTruthy(); expect($('md-missing').textContent).toBe('还差：量程'); expect(saveBtn().disabled).toBe(true)
    await set('mf-lo', '2'); await set('mf-hi', '1')
    expect($('mf-range-err').textContent).toBe('下限要小于上限'); expect(saveBtn().disabled).toBe(true)
    await set('mf-lo', '-0.1'); await set('mf-hi', '1.6')
    expect($('mf-range-err')).toBe(null); expect(saveBtn().disabled).toBe(false)
    await click('md-save')
    expect(lastBody().rated).toEqual({ range: [-0.1, 1.6] })
  })
  test('带协议设备：提示默认规格，必填规格参数没填不能提交', async () => {
    const w = await open('platform_admin', true); await pick(w, 'chiller'); await fillBase()
    expect($('mf-device-hint').textContent).toContain('默认规格')
    expect(saveBtn().disabled).toBe(true); expect($('md-missing').textContent).toBe('还差：额定制冷量')
    await set(document.getElementById('mf-spec-cool_kw'), '1200')
    await click('md-save')
    expect(lastBody().rated).toEqual({ cool_kw: 1200 })
  })
  test('温控器：只提示 5 个标准点，请求体不带 rated', async () => {
    const w = await open('platform_admin', true); await pick(w, 'room_thermostat'); await fillBase()
    for (const k of ['temp_c', 'room_sp_c', 'on_off', 'hvac_mode', 'fan_speed']) expect($('mf-thermostat-hint').textContent).toContain(k)
    expect(saveBtn().disabled).toBe(false)
    await click('md-save')
    expect(lastBody()).not.toHaveProperty('rated')
  })
  test('网关：不多填，请求体和关时一样', async () => {
    const w = await open('platform_admin', true); await pick(w, 'edge_gateway'); await fillBase()
    expect($('mf-gateway')).toBeTruthy(); expect($('mf-gateway').textContent.trim()).toBe(''); expect($('md-missing')).toBe(null)
    await click('md-save')
    expect(lastBody()).toEqual({ category_code: 'edge_gateway', brand_id: 1, model_no: 'X-100', name: '测试型号', verify: 'manual', twin_template: null, note: '' })
  })
  test('换类别清空上一类别多填的字段（电表 → 传感器 → 电表）', async () => {
    const w = await open('platform_admin', true); await pick(w, 'power_meter'); await fillBase()
    await click('mf-phase-3P'); await click('mf-ct-true')
    await pick(w, 'pressure_sensor'); await set('mf-lo', '0'); await set('mf-hi', '1')
    await pick(w, 'power_meter')
    expect($('md-missing').textContent).toBe('还差：相数、是否外接互感器、最大电流')
    expect($('mf-phase-3P').getAttribute('aria-checked')).toBe('false')
  })
  test('后端 422 照常显示在对话框里，对话框不关', async () => {
    const w = await open('platform_admin', true); await pick(w, 'pressure_sensor'); await fillBase()
    const { ApiError } = await import('../src/admin/api.js')
    api.createModel = vi.fn(async () => { throw new ApiError(422, '传感器型号要填量程 rated.range = [下限, 上限]（下限小于上限）') })
    await set('mf-lo', '0'); await set('mf-hi', '1'); await click('md-save')
    expect($('model-dialog').textContent).toContain('传感器型号要填量程'); expect($('model-dialog')).toBeTruthy()
  })
})

describe('假数据（mockModels.js）：开关开时新建型号同后端 model_issues', () => {
  test('电表缺相数 422；传感器量程倒了 422；带齐了 201；开关关不查', async () => {
    const { modelsApi } = await import('../src/api/mockModels.js')
    const pm = fixtureMe('platform_admin'), base = { brand_id: 1, verify: 'manual', twin_template: null, note: '' }
    const store = new Map([['newco.mockCategoryForms', '1']])
    vi.stubGlobal('localStorage', { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) })
    try {
      expect(modelsApi('POST', '/admin/models', [], { ...base, category_code: 'power_meter', model_no: 'P5-A', rated: { ext_ct: true } }, pm).status).toBe(422)
      expect(modelsApi('POST', '/admin/models', [], { ...base, category_code: 'pressure_sensor', model_no: 'P5-B', rated: { range: [2, 1] } }, pm).status).toBe(422)
      expect(modelsApi('POST', '/admin/models', [], { ...base, category_code: 'power_meter', model_no: 'P5-C', rated: { phase: '3P', ext_ct: false } }, pm).status).toBe(201)
      expect(modelsApi('POST', '/admin/models', [], { ...base, category_code: 'pressure_sensor', model_no: 'P5-D', rated: { range: [0, 1.6] } }, pm).status).toBe(201)
    } finally { store.clear() }
    expect(modelsApi('POST', '/admin/models', [], { ...base, category_code: 'power_meter', model_no: 'P5-E' }, pm).status).toBe(201)
    vi.unstubAllGlobals()
  })
})

describe('P2-05 规格参数边界（评审第 1 轮）', () => {
  const blank = () => ({ phase: '', ext_ct: null, lo: '', hi: '', spec: {} })
  test('键名是原型上的名字（constructor）：没填就算没填，不把 Object 函数发出去', () => {
    const schema = [{ key: 'constructor', name: '构造', unit: '', required: true }]
    expect(missing('device', blank(), schema)).toEqual(['构造'])
    expect(ratedBody('device', blank(), schema)).toBe(null)
  })
  test('重复键只出第一个', () => {
    const schema = [{ key: 'a', name: '甲', unit: '' }, { key: 'a', name: '乙', unit: '' }, { key: 'b', name: '丙', unit: '' }]
    expect(specFields('device', schema).map((s) => s.name)).toEqual(['甲', '丙'])
  })
  test('数字转换：前导零留字符串，负数、小数、0 转数', () => {
    const schema = ['p', 'q', 'r', 's', 't'].map((key) => ({ key, name: key, unit: '' }))
    const f = { ...blank(), spec: { p: '0402', q: '-5', r: '1.5', s: '0', t: 'R134a' } }
    expect(ratedBody('device', f, schema)).toEqual({ p: '0402', q: -5, r: 1.5, s: 0, t: 'R134a' })
  })
})
