// 已装设备的额定值跟着型号规格走（开关 MODEL_SPEC）：更换硬件时看到并选规格、型号参数有更新时人点了才同步。真挂载组件，走真的模拟接口规则。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  return { ...m, api: { ...m.api, ...Object.fromEntries(['model', 'models', 'modelCategories', 'specs', 'assets', 'replaceConfigDevice', 'syncDeviceSpec'].map((k) => [k, (...a) => api[k](...a)])) } }
})
import { ApiError } from '../src/admin/api.js'
import DeviceReplaceDialog from '../src/admin/components/DeviceReplaceDialog.vue'
import DeviceSpecSyncDialog from '../src/admin/components/DeviceSpecSyncDialog.vue'
import { devcfgApi } from '../src/api/mockDevcfg.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (t) => document.body.querySelector(`[data-testid="${t}"]`)
const SCHEMA = [{ key: 'rated_kw', name: '额定功率', unit: 'kW' }]
const DEV = { id: 9, code: 'ac-1', name: '1 号机', model_id: 2, spec_id: 22, spec_name: 'GA-37', rated: { rated_kw: 37 }, profile_id: 5, status: 'active', gateway_id: 'g',
  spec_update: { rated: { rated_kw: 45 }, changes: [{ key: 'rated_kw', old: 37, new: 45 }, { key: 'cooling', old: '风冷', new: null }] } }
const PROJECT = { id: 1, agent: { id: 3, is_direct: false } }
const mounted = []
const open = async (C, props) => { const w = mount(C, { attachTo: document.body, props }); mounted.push(w); await settle(); return w }
let anim
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined   // 入场动画会一直改行内样式，happy-dom 里关掉
  Object.assign(api, {
    model: async () => ({ model: { id: 2, category_code: 'compressor' } }), modelCategories: async () => [{ code: 'compressor', spec_schema: SCHEMA }],
    models: async () => ({ items: [{ id: 2, brand_name: '阿特拉斯', model_no: 'GA' }, { id: 4, brand_name: '阿特拉斯', model_no: 'GB' }] }), assets: async () => ({ items: [{ id: 70, asset_code: 'KD-1' }, { id: 71, asset_code: 'KD-2' }] }),
    specs: vi.fn(async () => [{ id: 21, model_no: 'GA', is_default: true, status: 'active', rated: {} }, { id: 22, model_no: 'GA-37', status: 'active', rated: { rated_kw: 37 } }, { id: 23, model_no: 'GA-old', status: 'retired', rated: {} }]),
    replaceConfigDevice: vi.fn(async () => ({ ...DEV, spec_id: 21 })), syncDeviceSpec: vi.fn(async () => ({})),
  })
})
afterEach(() => { Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = '' })

describe('更换硬件', () => {
  test('默认选现在的型号和规格，写出规格的额定值；提交带型号 + 规格；报废要填原因', async () => {
    const w = await open(DeviceReplaceDialog, { device: DEV, project: PROJECT })
    expect($('replace-now').textContent).toContain('额定功率 37 kW')
    expect($('spec-select').textContent).toContain('GA-37')
    expect($('spec-rated').textContent).toBe('额定功率 37 kW')
    expect($('replace-ok').disabled).toBe(false)
    $('replace-ok').click(); await settle()
    expect(api.replaceConfigDevice).toHaveBeenCalledWith(9, { model: { model_id: 2, spec_id: 22, ownership: 'platform' }, old_to: 'repair' })
    expect(w.emitted('done')[0][0].result.spec_id).toBe(21)
  })
  test('用闲置硬件：不替人预选设备原来的规格，选了才能提交', async () => {
    const w = await open(DeviceReplaceDialog, { device: DEV, project: PROJECT })
    const sel = w.findAllComponents({ name: 'SelectRoot' }).find((x) => x.props('modelValue') === 'new')
    sel.vm.$emit('update:modelValue', '70'); await settle()
    expect($('spec-hint').textContent).toContain('铭牌')
    expect($('replace-missing').textContent).toContain('规格')
    expect($('replace-ok').disabled).toBe(true)
    w.findAllComponents({ name: 'SelectRoot' }).find((x) => x.props('modelValue') === '').vm.$emit('update:modelValue', 'asset'); await settle()
    expect($('spec-ledger').textContent).toContain('没填的会清掉')
    $('replace-ok').click(); await settle()
    expect(api.replaceConfigDevice).toHaveBeenCalledWith(9, { asset_id: 70, old_to: 'repair' })   // 按台账记录的：不带 spec_id
    // 又换选另一台闲置的：刚才选的规格不沿用
    w.findAllComponents({ name: 'SelectRoot' }).find((x) => x.props('modelValue') === '70').vm.$emit('update:modelValue', '71'); await settle()
    expect($('replace-missing').textContent).toContain('规格')
  })
  test('新规格没填的参数列出来', async () => {
    const w = await open(DeviceReplaceDialog, { device: { ...DEV, rated: { rated_kw: 37, drive: 'vsd', ct_ratio: 40 } }, project: PROJECT })
    expect($('spec-lost')).toBeNull()
    w.findAllComponents({ name: 'SelectRoot' }).find((x) => x.props('modelValue') === '22').vm.$emit('update:modelValue', '21'); await settle()
    expect($('spec-lost').textContent).toContain('新规格没填额定功率、驱动方式，')
  })
  test('规格没加载出来不能提交；型号停用了要重选', async () => {
    api.specs = async () => { throw new ApiError(503, '服务忙') }
    await open(DeviceReplaceDialog, { device: DEV, project: PROJECT })
    expect($('spec-error').textContent).toContain('服务忙')
    expect($('replace-ok').disabled).toBe(true)
    mounted.splice(0).forEach((w) => w.unmount())
    await open(DeviceReplaceDialog, { device: { ...DEV, model_id: 99 }, project: PROJECT })
    expect($('replace-missing').textContent).toContain('新硬件的型号')
  })
})

describe('型号参数有更新', () => {
  test('逐项列出现在和同步后的值，点了才同步，带回看到的参数；期间又改过就不能再点', async () => {
    await open(DeviceSpecSyncDialog, { device: DEV, editable: true })
    expect($('sync-changes').textContent).toContain('额定功率37 kW45 kW')
    expect($('sync-changes').textContent).toContain('cooling风冷—')
    expect(api.syncDeviceSpec).not.toHaveBeenCalled()
    api.syncDeviceSpec = vi.fn(async () => { throw new ApiError(409, '型号参数刚刚又改过，请刷新后重新核对', 'state_changed') })
    $('sync-ok').click(); await settle()
    expect(api.syncDeviceSpec).toHaveBeenCalledWith(9, { rated_kw: 45 })
    expect($('sync-error').textContent).toContain('又改过')
    expect($('sync-ok').disabled).toBe(true)
  })
  test('只读账号只看不能同步', async () => {
    await open(DeviceSpecSyncDialog, { device: DEV, editable: false })
    expect($('sync-ok')).toBeNull()
  })
})

test('模拟接口：提示 → 同步 → 换规格；开关关时没有这些', () => {
  const me = (on) => ({ caps: { devices: { scope: 'platform', access: 'rw' } }, features: { model_spec: on } })
  const ctx = { visible: () => [1], gwsOf: () => [{ id: 'gw-a' }], agentOf: () => 3, agents: [] }
  const call = (m, p, b = {}, on = true) => devcfgApi(m, p, new URLSearchParams(), b, me(on), ctx)
  expect(call('GET', '/admin/projects/1/config-devices', {}, false).json.items[0]).not.toHaveProperty('spec_update')
  const d = call('GET', '/admin/projects/1/config-devices').json.items.find((x) => x.spec_update)
  expect(d.spec_update.changes).toEqual([{ key: 'i_max_a', old: 5, new: 6 }])
  const r = call('POST', `/admin/config-devices/${d.id}/sync-spec`, { rated: d.spec_update.rated }).json
  expect([r.rated.i_max_a, r.spec_update]).toEqual([6, null])
  const x = call('POST', `/admin/config-devices/${d.id}/replace`, { model: { model_id: d.model_id }, old_to: 'repair' }).json
  expect(x.spec_id).not.toBe(d.spec_id)
  expect(x.asset_id).not.toBe(d.asset_id)
})
