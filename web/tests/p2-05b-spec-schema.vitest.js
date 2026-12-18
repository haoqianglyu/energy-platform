// P2-05 补：各类别规格参数种子（deploy/db/seed/category-spec-schema.sql）和 spec_schema 的 type（number / text）。
// 表单直接用种子文件里的真实内容生成（读文件解析，不另抄一份）；没有 type 的旧数据行为见 p2-05-model-forms.vitest.js（不改就过）。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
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
import { setChoice, choiceLabels } from './choice-helper.js'

const SQL = readFileSync(resolve(process.cwd(), '../deploy/db/seed/category-spec-schema.sql'), 'utf8')   // vitest 在 web/ 下跑
const SEED = Object.fromEntries([...SQL.matchAll(/\('([a-z_]+)', '(\[[^']*\])'\)/g)].map(([, code, s]) => [code, JSON.parse(s)]))
const FORM = { power_meter: 'meter', pressure_sensor: 'sensor', th_sensor: 'sensor', flow_meter: 'sensor' }
const blank = () => ({ phase: '', ext_ct: null, lo: '', hi: '', spec: {} })

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (t) => document.body.querySelector(`[data-testid="${t}"]`)
const click = async (t) => { const e = $(t); expect(e, t).not.toBeNull(); e.click(); await settle() }
const set = async (e, v) => { expect(e).not.toBeNull(); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); e.dispatchEvent(new Event('change', { bubbles: true })); await settle() }
const spec = (k) => document.getElementById(`mf-spec-${k}`)
const mounted = []
async function open(flag) {
  for (const k of Object.keys(api)) delete api[k]
  const rows = Object.keys(SEED).map((code, i) => ({ code, name: code, group_name: '', role: 'asset', legacy_kind: 'other', sort: i, status: 'active', locked: false, model_count: 0,
    ...(flag ? { form_kind: FORM[code] || 'device', model_scope: 'platform', spec_schema: SEED[code] } : {}) }))
  Object.assign(api, {
    models: vi.fn(async () => ({ items: [], page: 1, page_size: 20, total: 0, facets: {} })), modelBrands: async () => [{ id: 1, code: 'chint', name: '正泰', aliases: [], status: 'active', model_count: 0 }],
    modelCategories: async () => rows, stationTypes: async () => [], twinTemplates: async () => [], specs: vi.fn(async () => []),
    createModel: vi.fn(async (b) => ({ id: 9, ...b, status: 'draft' })),
  })
  me.value = { ...fixtureMe('platform_admin'), ...(flag ? { features: { category_forms: true } } : {}) }
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/models/:id', name: 'model', component: { render: () => null } }, { path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/models'); await router.isReady()
  const w = mount(Models, { attachTo: document.body, global: { plugins: [router] } }); mounted.push(w)
  await settle(); await click('model-new')
  return w
}
const pick = async (w, cat) => { const st = w.vm.$.setupState; st.md.f.category_code = cat; await settle(); st.md.f.brand_id = 1; await settle() }
const fillBase = async () => { await set($('model-dialog').querySelector('#md-no'), 'X-100'); await set($('model-dialog').querySelector('#md-name'), '测试型号') }
const lastBody = () => api.createModel.mock.calls.at(-1)[0]

let anim
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
})
afterEach(() => { Element.prototype.animate = anim; while (mounted.length) mounted.pop().unmount(); me.value = null; document.body.innerHTML = '' })

describe('种子内容生成表单', () => {
  test('解析出 9 个类别，每项都带 type；choice 带选项', () => {
    expect(Object.keys(SEED).sort()).toEqual(['chiller', 'compressor', 'cooling_tower', 'flow_meter', 'power_meter', 'pressure_sensor', 'pump', 'th_sensor', 'vfd'])
    for (const s of Object.values(SEED).flat()) { expect(['number', 'text', 'choice']).toContain(s.type); expect(s.type === 'choice').toBe(Array.isArray(s.options)) }
  })
  test('空压机：6 项（驱动方式是下拉，可空），额定功率、额定排气量没填时在「还差」里；数值型输入框是数字型', async () => {
    const w = await open(true); await pick(w, 'compressor'); await fillBase()
    expect([...document.querySelectorAll('[data-testid^="mf-spec-"]')].map((e) => e.dataset.testid))
      .toEqual(['rated_kw', 'fad_m3min', 'rated_mpa', 'sp_kw_per_m3min', 'cooling', 'drive'].map((k) => `mf-spec-${k}`))
    expect(choiceLabels($('mf-choice-drive'))).toEqual(['不填', '定频', '变频', '启停式'])
    expect($('md-missing').textContent).toBe('还差：额定功率、额定排气量'); expect($('md-save').disabled).toBe(true)
    expect(spec('rated_kw').getAttribute('type')).toBe('number'); expect(spec('cooling').getAttribute('type')).not.toBe('number')
    await set(spec('rated_kw'), '37'); await set(spec('fad_m3min'), '6.5'); await set(spec('cooling'), '风冷')
    expect($('md-missing')).toBe(null)
    setChoice($('mf-choice-drive'), 'vsd'); await settle()
    await click('md-save')
    expect(lastBody().rated).toEqual({ rated_kw: 37, fad_m3min: 6.5, cooling: '风冷', drive: 'vsd' })
  })
  test('电表：只出最大电流、精度等级（不出相数重复项），text 型填 1 存 "1"', async () => {
    const w = await open(true); await pick(w, 'power_meter'); await fillBase()
    expect([...document.querySelectorAll('[data-testid^="mf-spec-"]')].map((e) => e.dataset.testid)).toEqual(['mf-spec-i_max_a', 'mf-spec-accuracy'])
    expect($('md-missing').textContent).toBe('还差：相数、是否外接互感器')
    await click('mf-phase-3P'); await click('mf-ct-false'); await set(spec('accuracy'), '1')
    await click('md-save')
    expect(lastBody().rated).toEqual({ accuracy: '1', phase: '3P', ext_ct: false })
  })
  test('开关关：类别不带 spec_schema，对话框没有规格参数，请求体不带 rated', async () => {
    const w = await open(false); await pick(w, 'compressor'); await fillBase()
    expect(document.querySelector('[data-testid^="mf-"]')).toBe(null); expect($('md-save').disabled).toBe(false)
    await click('md-save')
    expect(lastBody()).toEqual({ category_code: 'compressor', brand_id: 1, model_no: 'X-100', name: '测试型号', verify: 'manual', twin_template: null, note: '' })
  })
})

describe('type：number / text / 没有', () => {
  const schema = [{ key: 'n', name: '数', unit: 'kW', required: true, type: 'number' }, { key: 'm', name: '可空数', unit: '', type: 'number' },
    { key: 't', name: '文', unit: '', type: 'text' }, { key: 'u', name: '旧', unit: '' }]
  test('number 填非数字不存、必填时算还差；text 一律字符串；没有 type 照旧', () => {
    const f = { ...blank(), spec: { n: '30kW', m: 'abc', t: '1', u: '1' } }
    expect(missing('device', f, schema)).toEqual(['数'])
    expect(ratedBody('device', f, schema)).toEqual({ t: '1', u: 1 })
    f.spec = { n: ' 30 ', m: '0402', t: '0.5S', u: '0402' }
    expect(missing('device', f, schema)).toEqual([])
    expect(ratedBody('device', f, schema)).toEqual({ n: 30, m: 402, t: '0.5S', u: '0402' })
    f.spec = { n: 7.5, m: 'Infinity', t: '', u: '' }   // 数字型输入框 v-model 可能给数
    expect(ratedBody('device', f, schema)).toEqual({ n: 7.5 })
  })
  test('种子的每个类别：specFields 不丢项（除电表 / 传感器固定字段外没有重名）', () => {
    for (const [code, s] of Object.entries(SEED)) expect(specFields(FORM[code] || 'device', s)).toHaveLength(s.length)
  })
})
