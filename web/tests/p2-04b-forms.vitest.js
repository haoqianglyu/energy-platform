// P2-04b 添加设备：温控器（房间；「一次加一层楼」按房号范围逐台调配入接口，最多 50 台）、传感器（接入方式四选一、测的设备或区域）两套表单。
// 开关 CATEGORY_FORMS 关时对话框不变由 p2-04a / p2-02 的快照测试守着。真挂载组件，只 mock 接口；请求体逐字段对 newco/category_forms.py 的 assign_values。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: new Proxy({}, { get: (_, k) => (...a) => (k in api ? api[k](...a) : Promise.resolve({ items: [], total: 0 })) }) }
})
import { me } from '../src/admin/me.js'
import AddDeviceDialog from '../src/admin/components/AddDeviceDialog.vue'
import { floorPlan, BATCH_MAX } from '../src/admin/categoryForms.js'
import { checkForm } from '../src/api/mockDevcfg.js'
import { isChoice, setChoice, choiceLabels, choiceValues, valOf } from './choice-helper.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (t) => document.body.querySelector(`[data-testid="${t}"]`)
const type = async (t, v) => { const e = $(t); expect(e, t).not.toBeNull(); if (isChoice(e)) setChoice(e, v); else { e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); e.dispatchEvent(new Event('change', { bubbles: true })) } await settle() }
const click = async (t) => { const e = $(t); expect(e, t).not.toBeNull(); e.click(); await settle() }
const missing = () => $('add-missing')?.textContent || ''

const CATS = [['room_thermostat', '房间温控器', 'thermostat'], ['th_sensor', '温湿度传感器', 'sensor']]
const M = (id, category_code, model_no) => ({ id, category_code, brand_id: 1, brand_name: '通用', model_no, name: `${model_no} 名称`, rated: {}, status: 'active' })
const MODELS = { room_thermostat: [M(8, 'room_thermostat', 'FCU')], th_sensor: [M(6, 'th_sensor', 'TH-1')] }
// 1 号楼 / 3 层 / 301–303（没有 304）；另有 1 层
const AREAS = [{ id: 1, parent_id: null, name: '1 号楼', kind: 'building' }, { id: 2, parent_id: 1, name: '1 层', kind: 'floor' }, { id: 3, parent_id: 1, name: '3 层', kind: 'floor' },
  ...[1, 2, 3].map((i) => ({ id: 30 + i, parent_id: 3, name: `30${i}`, kind: 'room' }))]
const DEVS = [{ id: 50, code: 'ac-1', name: '1 号空压机', kind: 'compressor', status: 'active' }, { id: 51, code: 'ac-old', name: '旧空压机', kind: 'compressor', status: 'retired' }]

function stub() {
  for (const k of Object.keys(api)) delete api[k]
  Object.values(toast).forEach((f) => f.mockClear())
  Object.assign(api, {
    modelCategories: async () => CATS.map(([code, name, fk]) => ({ code, name, legacy_kind: 'other', status: 'active', form_kind: fk, model_scope: 'platform', spec_schema: [] })),
    models: async ({ category }) => ({ items: (MODELS[category] || []).map((m) => ({ ...m })), total: (MODELS[category] || []).length }),
    assignDevice: vi.fn(async (_, b) => ({ id: 120, code: b.code, name: b.name })),
    energyCategories: async () => ({ items: [] }), energySubitems: async () => ({ items: [] }), energyAreas: vi.fn(async () => ({ items: AREAS })),
    configDevices: vi.fn(async () => ({ items: DEVS, total: DEVS.length })),
  })
}
const asMe = (energy = true) => {
  const m = fixtureMe('agent_admin'); m.caps.devices = { access: 'rw', scope: 'agent' }
  me.value = { ...m, features: { project_device_config: true, energy_config: energy, category_forms: true } }
}
const mounted = []
async function dialog(buses = [{ code: 'b1', driver: 'modbus_rtu' }]) {
  const w = mount(AddDeviceDialog, { attachTo: document.body, props: { open: false, project: { id: 9, agent: { id: 3, is_direct: false } }, gateway: 'gw-1', buses } })
  mounted.push(w); await settle(); await w.setProps({ open: true }); await settle(); return w
}
async function pick(w, cat, mid, code = 'x-1') {
  const st = w.vm.$.setupState; st.cat = cat; await settle(); st.brand = '1'; await settle(); st.model = String(mid); await settle()
  await type('dev-code', code); if ($('dev-unit')) await type('dev-unit', '7')
}
const calls = () => api.assignDevice.mock.calls.map((c) => c[1])
const BASE = { gateway_id: 'gw-1', bus: 'b1', model: { model_id: 8, ownership: 'platform' } }
// 一次加一层：3 层、房号 301–303、位号前缀 rt、地址从 7 起
async function floor(w, from = '301', to = '303') {
  await pick(w, 'room_thermostat', 8, 'rt'); await click('tf-batch'); await type('tf-floor', '3'); await type('tf-from', from); await type('tf-to', to)
}
const primary = (t) => $(t).className.includes('bg-primary')
const states = () => [...$('tf-progress').querySelectorAll('li')].map((li) => [...li.children].map((x) => x.textContent.trim()).join(' '))

let anim
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  stub(); asMe()
})
afterEach(() => { Element.prototype.animate = anim; while (mounted.length) mounted.pop().unmount(); me.value = null; document.body.innerHTML = '' })

describe('温控器：一台', () => {
  test('房间必选；选了带 form.area_id（转数字），其余同公共部分', async () => {
    const w = await dialog(); await pick(w, 'room_thermostat', 8)
    expect($('form-pending')).toBe(null); expect(missing()).toBe('还差：房间'); expect($('add-save').disabled).toBe(true)
    expect(choiceLabels($('tf-room'))).toEqual(['1 号楼', '1 号楼 / 1 层', '1 号楼 / 3 层', '1 号楼 / 3 层 / 301', '1 号楼 / 3 层 / 302', '1 号楼 / 3 层 / 303'])
    await type('tf-room', '32'); expect($('add-missing')).toBe(null); expect($('add-save').textContent).toBe('配入草稿')
    $('add-save').click(); await settle()
    expect(calls()).toEqual([{ code: 'x-1', name: 'FCU 名称', ...BASE, conn: { unit_id: 7 }, form: { area_id: 32 } }])
  })
  test('用电分类关（区域接口在它后面）：说清楚，不让配，不请求区域', async () => {
    asMe(false); const w = await dialog(); await pick(w, 'room_thermostat', 8)
    expect($('tf-no-area').textContent).toContain('暂时不能配温控器'); expect($('tf-room')).toBe(null); expect($('tf-batch')).toBe(null)
    expect(missing()).toContain('房间'); expect($('add-save').disabled).toBe(true); expect(api.energyAreas).not.toHaveBeenCalled()
  })
})

describe('温控器：一次加一层楼', () => {
  test('按房号逐间配入：位号 前缀-房号、名称 房号+名称、房间 = 楼层下同名区域、地址顺延；全成功关对话框、通知一次', async () => {
    const w = await dialog(); await floor(w)
    expect($('tf-preview').textContent).toBe('将配入 3 台：rt-301 … rt-303，地址 7–9'); expect($('add-missing')).toBe(null)
    expect($('add-save').textContent).toBe('配入 3 台')
    $('add-save').click(); await settle()
    expect(calls()).toEqual(['301', '302', '303'].map((r, i) => ({ code: `rt-${r}`, name: `${r} FCU 名称`, ...BASE, conn: { unit_id: 7 + i }, form: { area_id: 31 + i } })))
    expect(w.emitted('batch-saved')).toEqual([[3]]); expect(w.emitted('saved')).toBeUndefined(); expect(w.emitted('update:open')?.at(-1)).toEqual([false])
  })
  test(`上限 ${BATCH_MAX} 间：51 间不让配；楼层下缺的房间列出来、不让配`, async () => {
    const w = await dialog(); await floor(w, '301', '351')
    expect(missing()).toContain('一次最多 50 间，现在 51 间'); expect($('add-save').disabled).toBe(true)
    await type('tf-to', '350'); expect(missing()).not.toContain('一次最多'); expect(missing()).toContain('楼层下没有 304、305、306、307、308 等 47 间')
    await type('tf-to', '304'); expect(missing()).toContain('楼层下没有 304'); expect($('add-save').disabled).toBe(true)
    await type('tf-to', '300'); expect(missing()).toContain('起始不能大于结束')
    expect(api.assignDevice).not.toHaveBeenCalled()
  })
  test('一间失败：照样往下配，每间结果列出来；对话框留着、字段锁住；重试只配失败的那间', async () => {
    api.assignDevice = vi.fn(async (_, b) => { if (b.code === 'rt-302') throw Object.assign(new Error('x'), { status: 409, detail: '位号 rt-302 已存在' }); return { id: 1, code: b.code } })
    const w = await dialog(); await floor(w)
    $('add-save').click(); await settle()
    expect(calls().map((b) => b.code)).toEqual(['rt-301', 'rt-302', 'rt-303'])
    expect(states()).toEqual(['rt-301 已配入', 'rt-302 失败：位号 rt-302 已存在', 'rt-303 已配入'])
    expect($('add-error').textContent).toContain('已配入 2 台，1 台失败'); expect(w.emitted('update:open')).toBeUndefined()
    expect($('add-device-fields').disabled).toBe(true); expect($('thermo-form').disabled).toBe(true); expect(w.emitted('batch-saved')).toEqual([[2]])
    expect($('add-save').textContent).toBe('重试没配上的 1 台'); expect($('add-save').disabled).toBe(false)
    // 409 位号冲突重试不会变：重试降成次要按钮，主按钮是「关闭」，提示逐台改好再加（Opus r1 建议 1）
    expect(primary('add-save')).toBe(false); expect(primary('add-cancel')).toBe(true); expect($('add-cancel').textContent).toBe('关闭')
    expect($('add-error').textContent).toContain('重试结果不会变'); expect($('add-error').textContent).toContain('逐台改好')
    api.assignDevice = vi.fn(async (_, b) => ({ id: 2, code: b.code }))
    $('add-save').click(); await settle()
    expect(calls()).toEqual([{ code: 'rt-302', name: '302 FCU 名称', ...BASE, conn: { unit_id: 8 }, form: { area_id: 32 } }])
    expect(w.emitted('update:open')?.at(-1)).toEqual([false]); expect(w.emitted('batch-saved')).toEqual([[2], [1]])
  })
  test('停止：正在配的那间配完就停，后面的记「没配」；能接着配剩下的', async () => {
    const pending = []
    api.assignDevice = vi.fn((_, b) => new Promise((ok) => pending.push(() => ok({ id: 1, code: b.code }))))
    const w = await dialog(); await floor(w)
    $('add-save').click(); await settle()
    expect($('add-save').textContent).toBe('配入中 0/3'); expect($('add-cancel').disabled).toBe(true)
    expect(states()).toEqual(['rt-301 配入中…', 'rt-302 等待', 'rt-303 等待'])
    await click('add-stop'); expect($('add-stop').textContent).toBe('停止中…')
    pending.shift()(); await settle()
    expect(api.assignDevice).toHaveBeenCalledTimes(1)
    expect(states()).toEqual(['rt-301 已配入', 'rt-302 没配（已停止）', 'rt-303 没配（已停止）'])
    expect($('add-error').textContent).toContain('已配入 1 台，2 台停止后没配'); expect($('add-stop')).toBe(null)
    expect($('add-save').textContent).toBe('重试没配上的 2 台')
    $('add-save').click(); await settle(); pending.shift()(); await settle(); pending.shift()(); await settle()
    expect(calls().map((b) => b.code)).toEqual(['rt-301', 'rt-302', 'rt-303']); expect(w.emitted('update:open')?.at(-1)).toEqual([false])
  })
  test('并发保护：配入中再点保存不起第二轮；逐间完成，任何时刻最多 1 个请求在途，每间只调一次（Codex r1 必须修 1）', async () => {
    const pending = []; let inflight = 0, peak = 0
    api.assignDevice = vi.fn((_, b) => { inflight++; peak = Math.max(peak, inflight); return new Promise((ok) => pending.push(() => { inflight--; ok({ id: 1, code: b.code }) })) })
    const w = await dialog(); await floor(w)
    $('add-save').click(); await settle()
    for (let i = 0; i < 3; i++) {
      // 第 i 间在途：按钮灰着，点了不起作用；绕过按钮直接调 save（回车等别的入口）也不起第二轮
      expect($('add-save').disabled).toBe(true); $('add-save').click(); w.vm.$.setupState.save(); await settle()
      expect(api.assignDevice).toHaveBeenCalledTimes(i + 1); expect(inflight).toBe(1); expect(pending.length).toBe(1)
      pending.shift()(); await settle()
    }
    expect(peak).toBe(1); expect(inflight).toBe(0)
    expect(calls().map((b) => b.code)).toEqual(['rt-301', 'rt-302', 'rt-303'])
    expect(w.emitted('batch-saved')).toEqual([[3]]); expect(w.emitted('update:open')?.at(-1)).toEqual([false])
  })
  test('对话框中途被卸载（切网关、离开项目页）：正在配的那间配完就停，不再往下发（Opus r1 建议 2）', async () => {
    const pending = []
    api.assignDevice = vi.fn((_, b) => new Promise((ok) => pending.push(() => ok({ id: 1, code: b.code }))))
    const w = await dialog(); await floor(w)
    $('add-save').click(); await settle(); expect(api.assignDevice).toHaveBeenCalledTimes(1)
    w.unmount(); mounted.length = 0
    pending.shift()(); await settle(); await settle()
    expect(api.assignDevice).toHaveBeenCalledTimes(1); expect(pending.length).toBe(0)
  })
  test('临时失败（503）：重试仍是主按钮；重试时报「位号已存在」提示可能已配入；关掉时没配上的位号留在提示里', async () => {
    api.assignDevice = vi.fn(async (_, b) => { if (b.code !== 'rt-301') throw Object.assign(new Error('x'), { status: 503, detail: '服务暂时不可用' }); return { id: 1, code: b.code } })
    const w = await dialog(); await floor(w)
    $('add-save').click(); await settle()
    expect($('add-save').textContent).toBe('重试没配上的 2 台'); expect(primary('add-save')).toBe(true); expect($('add-cancel').textContent).toBe('取消')
    expect($('add-error').textContent).toContain('临时问题（如网络）可以点「重试没配上的」')
    api.assignDevice = vi.fn(async (_, b) => { throw Object.assign(new Error('x'), { status: 409, code: 'already_exists', detail: `位号 ${b.code} 已存在` }) })
    $('add-save').click(); await settle()
    expect(states()).toEqual(['rt-301 已配入', 'rt-302 失败：位号 rt-302 已存在（上次可能其实已配入，请在设备列表里核对）', 'rt-303 失败：位号 rt-303 已存在（上次可能其实已配入，请在设备列表里核对）'])
    expect(primary('add-save')).toBe(false); expect($('add-cancel').textContent).toBe('关闭')
    expect(toast.warning).not.toHaveBeenCalled()
    await click('add-cancel')
    expect(w.emitted('update:open')?.at(-1)).toEqual([false]); expect(toast.warning).toHaveBeenCalledWith('2 台温控器没配上：rt-302、rt-303，请逐台改好后单独添加')
  })
  test('每台硬件不同：填了铭牌序列号、或切到从闲置硬件选，不让配', async () => {
    const w = await dialog(); await floor(w); await type('dev-sn', 'SN1'); expect(missing()).toContain('铭牌序列号留空')
    await type('dev-sn', ''); expect($('add-missing')).toBe(null)
    w.vm.$.setupState.idle = true; await settle(); expect(missing()).toContain('一次加一层不能从闲置硬件选')
  })
  test('地址顺延超过 247、总线地址不是从站地址（LoRaWAN）：不让配', async () => {
    let w = await dialog(); await floor(w); await type('dev-unit', '246')
    expect(missing()).toContain('顺延到 248，超过 247')
    w.unmount(); mounted.length = 0; document.body.innerHTML = ''
    w = await dialog([{ code: 'b2', driver: 'lorawan_ug65' }]); await floor(w)
    expect(missing()).toContain('一次加一层只支持 Modbus 总线')
  })
})

describe('floorPlan（规则）', () => {
  const areas = [{ id: 9, parent_id: 4, name: '0801' }, { id: 10, parent_id: 4, name: ' 0802 ' }, { id: 11, parent_id: 5, name: '0803' }]
  test('房号按起始位数补零；区域只认所选楼层的下级；没有从站地址时不顺延', () => {
    const p = floorPlan({ from: '0801', to: '0803', floor: '4', areas, code: 'rt', name: '温控器' })
    expect(p.rows.map((r) => [r.room, r.code, r.name, r.area_id, r.unit_id])).toEqual([['0801', 'rt-0801', '0801 温控器', 9, null], ['0802', 'rt-0802', '0802 温控器', 10, null], ['0803', 'rt-0803', '0803 温控器', null, null]])
    expect(p.errs).toEqual(['房间区域（楼层下没有 0803）'])
  })
  test('位号前缀不合后端规则（大写 / 太长）报出来；50 间正好可以', () => {
    expect(floorPlan({ from: '1', to: '1', floor: '4', areas: [{ id: 1, parent_id: 4, name: '1' }], code: 'RT', name: 'x' }).errs).toEqual(['位号前缀（小写字母数字，加房号后不超过 32 位）'])
    expect(floorPlan({ from: '1', to: '50', floor: '4', areas: [], code: 'rt', name: 'x' }).rows.length).toBe(50)
    expect(floorPlan({ from: '1', to: '2', floor: '', areas: [], code: 'rt', name: 'x' }).errs).toEqual(['楼层'])
  })
})

describe('传感器', () => {
  test('接入方式四选一（两种 LoRa 12/18 放开）；接入方式、测的设备或区域都要；LoRa 直连接网关、挂节点下的不接', async () => {
    const w = await dialog(); await pick(w, 'th_sensor', 6)
    expect(['rs485', 'ai_channel', 'lora_direct', 'lora_node'].map((k) => $(`sf-access-${k}`).disabled)).toEqual([false, false, false, false])
    expect($('sf-access-lora_node').closest('label').textContent).not.toContain('待接入线')
    expect(missing()).toBe('还差：接入方式、测的是哪台设备或区域'); expect($('add-save').disabled).toBe(true)
    w.vm.$.setupState.fm.access = 'lora_direct'; await settle(); expect(missing()).not.toContain('接入方式'); expect($('sf-lora-hint').textContent).toContain('DevEUI')
    w.vm.$.setupState.fm.access = 'lora_node'; await settle(); expect(missing()).not.toContain('接入方式'); expect($('sf-lora-node-hint')).not.toBe(null)
    expect(choiceValues($('sf-device'))).toEqual(['', '50'])   // 已移出的不列（后端只收在用的）
  })
  test('直连 485：带网关、总线、地址，form = access + measures_device_id', async () => {
    const w = await dialog(); await pick(w, 'th_sensor', 6)
    await click('sf-access-rs485'); await type('sf-device', '50'); expect($('add-missing')).toBe(null)
    $('add-save').click(); await settle()
    expect(calls()).toEqual([{ code: 'x-1', name: 'TH-1 名称', gateway_id: 'gw-1', bus: 'b1', conn: { unit_id: 7 }, model: { model_id: 6, ownership: 'platform' }, form: { access: 'rs485', measures_device_id: 50 } }])
  })
  test('接在采集模块通道上：藏掉总线和地址，请求体不带网关；只选区域也行', async () => {
    const w = await dialog(); await pick(w, 'th_sensor', 6)
    await click('sf-access-ai_channel'); expect($('pick-bus')).toBe(null); expect($('dev-unit')).toBe(null); expect($('sf-ai-hint')).not.toBe(null)
    await type('sf-area', '2'); expect($('add-missing')).toBe(null)
    $('add-save').click(); await settle()
    expect(calls()).toEqual([{ code: 'x-1', name: 'TH-1 名称', model: { model_id: 6, ownership: 'platform' }, form: { access: 'ai_channel', area_id: 2 } }])
  })
  test('用电分类关：没有区域下拉，测的设备单独拉在用设备', async () => {
    asMe(false); const w = await dialog(); await pick(w, 'th_sensor', 6)
    expect($('sf-area')).toBe(null); expect(api.energyAreas).not.toHaveBeenCalled()
    expect(api.configDevices).toHaveBeenCalledWith(9, { status: 'active', page: 1, page_size: 100 }); expect(choiceValues($('sf-device'))).toEqual(['', '50'])
    expect($('sf-device-cap')).toBe(null)   // 列全了不提示
  })
  test('在用设备多于 100 台：提示只列出前 100 台，按位号搜到的加进下拉（Codex r1 建议）', async () => {
    asMe(false)
    api.configDevices = vi.fn(async (_, q) => (q.q ? { items: [{ id: 77, code: 'ch-77', name: '77 号冷机', kind: 'other', status: 'active' }], total: 1 } : { items: DEVS.slice(0, 1), total: 150 }))
    const w = await dialog(); await pick(w, 'th_sensor', 6)
    expect($('sf-device-cap').textContent).toContain('只列出前 100 台，找不到请按位号或名称搜一下')
    await type('sf-device-q', 'ch-77'); await click('sf-device-find')
    expect(api.configDevices).toHaveBeenLastCalledWith(9, { q: 'ch-77', page: 1, page_size: 100 })
    expect(choiceValues($('sf-device'))).toEqual(['', '50', '77']); expect($('sf-device-note').textContent).toBe('找到 1 台，已加进下拉')
  })
})

describe('假数据的配入校验（mockDevcfg.checkForm）：温控器、传感器同后端', () => {
  const ctx = (gateway) => ({ gateway, areas: new Set([2]), devs: new Set([50]) })
  const code = (r) => r && r.status === 422 ? r.json.detail : null
  test('温控器要房间，区域要是本项目的', () => {
    expect(code(checkForm('thermostat', {}, {}, ctx('gw-1')))).toContain('温控器要选房间')
    expect(code(checkForm('thermostat', { area_id: 9 }, {}, ctx('gw-1')))).toContain('区域 #9 不存在')
    expect(checkForm('thermostat', { area_id: 2 }, {}, ctx('gw-1'))).toBe(null)
    expect(code(checkForm('thermostat', { area_id: 2, access: 'rs485' }, {}, ctx('gw-1')))).toContain('不收 access')
  })
  test('传感器：接入方式必填、485 / LoRa 直连要网关、通道 / LoRa 节点不接网关、设备或区域至少一个、设备要本项目在用的', () => {
    expect(code(checkForm('sensor', { area_id: 2 }, {}, ctx('gw-1')))).toContain('要选接入方式')
    expect(checkForm('sensor', { access: 'lora_node', area_id: 2 }, {}, ctx(null))).toBe(null)
    expect(code(checkForm('sensor', { access: 'lora_node', area_id: 2 }, {}, ctx('gw-1')))).toContain('挂在 LoRa 节点下的传感器不直接接网关')
    expect(code(checkForm('sensor', { access: 'lora_direct', area_id: 2 }, {}, ctx(null)))).toContain('LoRa 直连的传感器要选网关')
    expect(checkForm('sensor', { access: 'lora_direct', area_id: 2 }, {}, ctx('gw-1'))).toBe(null)
    expect(code(checkForm('sensor', { access: 'wifi', area_id: 2 }, {}, ctx(null)))).toContain('form.access')
    expect(code(checkForm('sensor', { access: 'rs485', area_id: 2 }, {}, ctx(null)))).toContain('要选网关和总线')
    expect(code(checkForm('sensor', { access: 'ai_channel', area_id: 2 }, {}, ctx('gw-1')))).toContain('不直接接网关')
    expect(code(checkForm('sensor', { access: 'rs485' }, {}, ctx('gw-1')))).toContain('哪台设备')
    expect(code(checkForm('sensor', { access: 'rs485', measures_device_id: 51 }, {}, ctx('gw-1')))).toContain('计量对象 #51')
    expect(checkForm('sensor', { access: 'rs485', measures_device_id: 50 }, {}, ctx('gw-1'))).toBe(null)
    expect(checkForm('sensor', { access: 'ai_channel', area_id: 2, measures_device_id: 50 }, {}, ctx(null))).toBe(null)
  })
})
