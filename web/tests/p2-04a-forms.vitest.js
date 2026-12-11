// P2-04a 添加设备：公共部分抽成 DeviceBaseFields，按类别的表单族（form_kind）分电表、带协议设备两套。开关 CATEGORY_FORMS
// 只认 /api/admin/me 的 features.category_forms === true（后端关时没有这个键）。
// 关：对话框 HTML 和合并前逐字相同（快照在 P2-04a 之前的 main bd199b4 上生成后冻结，只去掉 Vue 的占位注释），请求体不带 form。
// 开：电表 = 公共字段 + 接线方式（按型号相数给选项）+ 互感器变比（型号外接互感器时必填、不外接时不出）+ 用电配置；
// 带协议设备 = 公共字段 + 区域（选填）+「有单独电表的话再加一块」提示；温控器、传感器的表单在 P2-04b，这里先拦住不让配。真挂载组件，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.resolve({ items: [], total: 0 })) }) }
})
import { me } from '../src/admin/me.js'
import AddDeviceDialog from '../src/admin/components/AddDeviceDialog.vue'
import MeterFormFields from '../src/admin/components/MeterFormFields.vue'
import { checkForm } from '../src/api/mockDevcfg.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (t) => document.body.querySelector(`[data-testid="${t}"]`)
const type = async (t, v) => { const e = $(t); expect(e, t).not.toBeNull(); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); e.dispatchEvent(new Event('change', { bubbles: true })); await settle() }
const opts = (t) => [...$(t).options].map((o) => o.value)
const html = () => document.body.innerHTML.replace(/<!--[\s\S]*?-->/g, '').replace(/ style="[^"]*(?:opacity|transform|filter)[^"]*"/g, '')

const FK = { power_meter: 'meter', pump: 'device', th_sensor: 'sensor', edge_gateway: 'gateway' }
const CATS = [['power_meter', '电表', 'meter'], ['pump', '水泵', 'other'], ['th_sensor', '温湿度传感器', 'sensor'], ['edge_gateway', '边缘网关', 'other']]
const M = (id, category_code, model_no, rated = {}) => ({ id, category_code, brand_id: 1, brand_name: '正泰', model_no, name: `${model_no} 名称`, rated, status: 'active' })
const MODELS = { power_meter: [M(2, 'power_meter', 'DTSU666', { phase: '3P', ext_ct: true }), M(3, 'power_meter', 'DDSU666', { phase: '1P', ext_ct: false }), M(4, 'power_meter', 'OLD1')],
  pump: [M(5, 'pump', 'P-1')], th_sensor: [M(6, 'th_sensor', 'TH-1')], edge_gateway: [M(7, 'edge_gateway', 'GW-1')] }
const AREAS = [{ id: 1, parent_id: null, name: '1 号楼', kind: 'building' }, { id: 2, parent_id: 1, name: '1 层', kind: 'floor' }]

let on = false
function stub() {
  for (const k of Object.keys(api)) delete api[k]
  Object.assign(api, {
    modelCategories: async () => CATS.map(([code, name, legacy_kind]) => ({ code, name, legacy_kind, status: 'active', ...(on ? { form_kind: FK[code], model_scope: 'platform', spec_schema: [] } : {}) })),
    models: async ({ category }) => ({ items: (MODELS[category] || []).map((m) => ({ ...m })), total: (MODELS[category] || []).length }),
    assignDevice: vi.fn(async (_, b) => ({ id: 120, code: b.code, name: b.name })), updateEnergyMeter: vi.fn(async () => ({})),
    energyCategories: async () => ({ items: [] }), energySubitems: async () => ({ items: [] }), energyAreas: vi.fn(async () => ({ items: AREAS })),
    configDevices: async () => ({ items: [], total: 0 }),
  })
}
const asMe = (flag, energy = true) => {
  const m = fixtureMe('agent_admin'); m.caps.devices = { access: 'rw', scope: 'agent' }
  me.value = { ...m, features: { project_device_config: true, energy_config: energy, ...(flag === undefined ? {} : { category_forms: flag }) } }
}
const mounted = []
async function dialog() {
  const w = mount(AddDeviceDialog, { attachTo: document.body, props: { open: false, project: { id: 9, agent: { id: 3, is_direct: false } }, gateway: 'gw-1', buses: [{ code: 'b1', driver: 'modbus_rtu' }] } })
  mounted.push(w); await settle(); await w.setProps({ open: true }); await settle(); return w
}
async function pick(w, cat, mid) {
  const st = w.vm.$.setupState; st.cat = cat; await settle(); st.brand = '1'; await settle(); st.model = String(mid); await settle()
  await type('dev-code', 'x-1'); await type('dev-unit', '7')
}
const lastBody = () => api.assignDevice.mock.calls.at(-1)[1]

let anim
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  on = false; stub()
})
afterEach(() => { Element.prototype.animate = anim; while (mounted.length) mounted.pop().unmount(); me.value = null; document.body.innerHTML = '' })

describe('开关关（键缺失 / false）：和合并前一样', () => {
  for (const [tag, flag] of [['键缺失', undefined], ['false', false]]) {
    test(`电表（用电分类开，${tag}）`, async () => {
      asMe(flag); const w = await dialog(); await pick(w, 'power_meter', 2)
      await expect(html()).toMatchFileSnapshot('__snapshots__/p2-04a-off/add-meter.html')
      $('add-save').click(); await settle()
      expect(lastBody()).toEqual({ code: 'x-1', name: 'DTSU666 名称', gateway_id: 'gw-1', bus: 'b1', conn: { unit_id: 7 }, model: { model_id: 2, ownership: 'platform' } })
    })
    test(`带协议设备（${tag}）`, async () => {
      asMe(flag); const w = await dialog(); await pick(w, 'pump', 5)
      await expect(html()).toMatchFileSnapshot('__snapshots__/p2-04a-off/add-device.html')
      $('add-save').click(); await settle()
      expect(lastBody()).toEqual({ code: 'x-1', name: 'P-1 名称', gateway_id: 'gw-1', bus: 'b1', conn: { unit_id: 7 }, model: { model_id: 5, ownership: 'platform' } })
      expect(api.energyAreas).not.toHaveBeenCalled()
    })
  }
  test('只认 true：开关是 false、类别却带了 form_kind（假设后端改了出法）也按关处理', async () => {
    on = true; asMe(false); const w = await dialog(); await pick(w, 'power_meter', 2)
    expect($('meter-form')).toBe(null); expect($('add-missing')).toBe(null)
    $('add-save').click(); await settle(); expect(lastBody()).not.toHaveProperty('form')
  })
})

describe('开关开：电表那套', () => {
  beforeEach(() => { on = true; asMe(true) })
  test('三相、外接互感器：接线方式只给三相两种，变比必填；配入带 form；用电配置并在电表表单里', async () => {
    const w = await dialog(); await pick(w, 'power_meter', 2)
    expect(opts('mf-wiring')).toEqual(['', '3P3W', '3P4W'])
    expect($('add-missing').textContent).toBe('还差：接线方式、互感器变比'); expect($('add-save').disabled).toBe(true)
    expect(document.body.querySelectorAll('[data-testid=add-energy]').length).toBe(1); expect($('meter-form').nextElementSibling.dataset.testid).toBe('add-energy')
    await type('mf-wiring', '3P4W'); await type('mf-ct', '0'); expect($('mf-ct-err').textContent).toContain('大于 0'); expect($('add-save').disabled).toBe(true)
    await type('mf-ct', '100001'); expect($('mf-ct-err').textContent).toContain('不超过 100000'); expect($('add-save').disabled).toBe(true)   // 后端 le=100000
    await type('mf-ct', '100000'); expect($('mf-ct-err')).toBe(null); expect($('add-save').disabled).toBe(false)
    await type('mf-ct', '40'); expect($('add-missing')).toBe(null)
    $('add-save').click(); await settle()
    expect(lastBody()).toEqual({ code: 'x-1', name: 'DTSU666 名称', gateway_id: 'gw-1', bus: 'b1', conn: { unit_id: 7 }, model: { model_id: 2, ownership: 'platform' }, form: { wiring: '3P4W', ct_ratio: 40 } })
  })
  test('单相、不外接：接线方式直接选上，不出变比；换成三相型号清掉接线方式', async () => {
    const w = await dialog(); await pick(w, 'power_meter', 3)
    expect($('mf-wiring').value).toBe('1P2W'); expect($('mf-ct')).toBe(null); expect($('mf-no-ct')).not.toBe(null)
    w.vm.$.setupState.model = '2'; await settle(); expect($('mf-wiring').value).toBe(''); expect($('add-missing').textContent).toContain('接线方式')
    w.vm.$.setupState.model = '3'; await settle(); expect($('add-missing')).toBe(null)
    $('add-save').click(); await settle()
    expect(lastBody().form).toEqual({ wiring: '1P2W' })
  })
  test('外接型号填了变比再换成不外接的单相表：变比框藏了、值还在，请求体不能带 ct_ratio（后端会 422「不收 ct_ratio」）', async () => {
    const w = await dialog(); await pick(w, 'power_meter', 2)
    await type('mf-wiring', '3P4W'); await type('mf-ct', '40')
    w.vm.$.setupState.model = '3'; await settle()
    expect($('mf-ct')).toBe(null); expect(String(w.vm.$.setupState.fm.ct_ratio)).toBe('40')   // 前提：藏起来的值真的还在
    expect($('mf-wiring').value).toBe('1P2W'); expect($('add-missing')).toBe(null); expect($('add-save').disabled).toBe(false)
    $('add-save').click(); await settle()
    expect(lastBody().form).toEqual({ wiring: '1P2W' })
  })
  test('老型号（没填相数、是否外接）：三种接线方式都给，变比选填', async () => {
    const w = await dialog(); await pick(w, 'power_meter', 4)
    expect(opts('mf-wiring')).toEqual(['', '1P2W', '3P3W', '3P4W']); await type('mf-wiring', '3P3W')
    expect($('add-missing')).toBe(null); $('add-save').click(); await settle()
    expect(lastBody().form).toEqual({ wiring: '3P3W' })
  })
  test('配入中接线方式、变比只读（和公共字段一起）', async () => {
    const w = await dialog(); await pick(w, 'power_meter', 3); api.assignDevice = vi.fn(() => new Promise(() => {}))
    $('add-save').click(); await settle()
    expect($('meter-form').disabled).toBe(true); expect($('add-device-fields').disabled).toBe(true)
    w.unmount(); mounted.length = 0
  })
  test('设备已配入、只差用电配置（created）：接线方式、变比跟着设备部分置灰，用电配置能改', async () => {
    const w = await dialog(); await pick(w, 'power_meter', 2)
    w.vm.$.setupState.created = { id: 120, code: 'x-1' }; await settle()
    expect($('meter-form').disabled).toBe(true); expect($('add-device-fields').disabled).toBe(true)
    expect($('add-energy').querySelector('fieldset:disabled, input:disabled')).toBe(null)
  })
  test('相数提示只认 1P / 3P：别的串不提示（选项三种都给，提示「三相表」会对不上）', () => {
    const at = (phase) => { const w = mount(MeterFormFields, { props: { form: { wiring: '', ct_ratio: '' }, energy: {}, rated: { phase }, refs: {} } }); mounted.push(w); return w }
    expect(at('1P').find('[data-testid=mf-phase]').text()).toBe('型号是单相表')
    expect(at('3P').find('[data-testid=mf-phase]').text()).toBe('型号是三相表')
    const odd = at('3相'); expect(odd.find('[data-testid=mf-phase]').exists()).toBe(false); expect(odd.findAll('option').length).toBe(4)
  })
})

describe('开关开：带协议设备那套和其余表单族', () => {
  beforeEach(() => { on = true })
  test('区域选填：选了带 form.area_id，没选不带 form；有电表提示', async () => {
    asMe(true); const w = await dialog(); await pick(w, 'pump', 5)
    expect(opts('df-area')).toEqual(['', '1', '2']); expect($('df-area').options[2].textContent).toBe('1 号楼 / 1 层'); expect($('df-meter-hint')).not.toBe(null)
    expect($('meter-form')).toBe(null); expect($('add-missing')).toBe(null)
    await type('df-area', '2'); expect(w.vm.$.setupState.fm.area_id).toBe('2')
    $('add-save').click(); await settle(); expect(lastBody().form).toEqual({ area_id: 2 })
    w.unmount(); mounted.length = 0; document.body.innerHTML = ''
    await pick(await dialog(), 'pump', 5); $('add-save').click(); await settle(); expect(lastBody()).not.toHaveProperty('form')
  })
  test('用电分类关：不出区域（区域接口在那个开关后面），只有提示', async () => {
    asMe(true, false); const w = await dialog(); await pick(w, 'pump', 5)
    expect($('df-area')).toBe(null); expect($('df-meter-hint')).not.toBe(null); expect(api.energyAreas).not.toHaveBeenCalled()
  })
  test('传感器（P2-04b 才做）：说明下一版提供，不让配；网关类不多填', async () => {
    asMe(true); let w = await dialog(); await pick(w, 'th_sensor', 6)
    expect($('form-pending').textContent).toContain('传感器的专用表单'); expect($('add-save').disabled).toBe(true)
    expect($('add-missing').textContent).toContain('传感器专用表单（下一版提供）')
    w.vm.$.setupState.cat = 'edge_gateway'; await settle(); w.vm.$.setupState.brand = '1'; await settle(); w.vm.$.setupState.model = '7'; await settle()
    expect($('form-pending')).toBe(null); expect($('device-form')).toBe(null); expect($('meter-form')).toBe(null)
    $('add-save').click(); await settle(); expect(lastBody()).not.toHaveProperty('form')
  })
})

describe('假数据的配入校验（mockDevcfg.checkForm）和后端 assign_values / FormFields 一致', () => {
  const ext = { phase: '3P', ext_ct: true }, direct = { phase: '1P', ext_ct: false }
  const code = (r) => r && r.status === 422 ? r.json.detail : null
  test('电表：接线方式必填、和相数对得上；外接要变比、不外接不收变比；变比 0 < x ≤ 100000', () => {
    expect(checkForm('meter', { wiring: '3P4W', ct_ratio: 40 }, ext)).toBe(null)
    expect(checkForm('meter', { wiring: '1P2W' }, direct)).toBe(null)
    expect(checkForm('meter', { wiring: '3P3W' }, {})).toBe(null)   // 老型号：变比选填
    expect(code(checkForm('meter', {}, ext))).toContain('接线方式')
    expect(code(checkForm('meter', { wiring: '1P2W', ct_ratio: 40 }, ext))).toContain('接线方式只能是 3P3W / 3P4W')
    expect(code(checkForm('meter', { wiring: '3P4W' }, ext))).toContain('外接互感器的电表要填互感器变比')
    expect(code(checkForm('meter', { wiring: '1P2W', ct_ratio: 40 }, direct))).toContain('不收 ct_ratio')
    expect(code(checkForm('meter', { wiring: '3P4W', ct_ratio: 100001 }, ext))).toContain('100000')
    expect(code(checkForm('meter', { wiring: '3P4W', ct_ratio: 0 }, ext))).toContain('大于 0')
    expect(checkForm('meter', { wiring: '3P4W', ct_ratio: 100000 }, ext)).toBe(null)
  })
  test('表单族不收的字段、未知字段 422；网关不带 form', () => {
    expect(code(checkForm('gateway', { area_id: 1 }, {}))).toContain('不收 area_id')
    expect(code(checkForm('device', { wiring: '3P4W' }, {}))).toContain('不收 wiring')
    expect(code(checkForm('device', { foo: 1 }, {}))).toContain('Extra inputs')
    expect(checkForm('device', { area_id: 2 }, {})).toBe(null); expect(checkForm('gateway', {}, {})).toBe(null)
  })
})
