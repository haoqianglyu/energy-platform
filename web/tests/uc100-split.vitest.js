// 一个 UC100 接几块电表（开关 UC100_SPLIT，/api/admin/me 的 features.uc100_split）：添加设备选接法和第几块、编辑和移回沿用、低频网关登记。
// 关着时不多请求、不多出任何东西，请求体和以前一样。真挂载组件，只 mock 接口。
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
import { connFields, connErrors, buildConn, uc100Slots, addrText } from '../src/admin/devcfg.js'
import AddDeviceDialog from '../src/admin/components/AddDeviceDialog.vue'
import GatewayLowFreq from '../src/admin/components/drawer/GatewayLowFreq.vue'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const $ = (t) => document.body.querySelector(`[data-testid="${t}"]`)
const EUI = '24e124128c147502'
const SPLIT = { transport: 'lorawan', decoder: 'milesight_uc100', params: { uc100_split: true }, points: [{ key: 'p_total', field: 'modbus_chn_7', unit: 'kW' }] }
const prof = (id, transport, content, status = 'published') => ({ id, transport, content, status, version: 1 })
const detail = (...extra) => ({ model: { id: 2 }, variants: [{ id: 1, name: '全点表', profiles: [prof(11, 'modbus', { points: [] })] },
  { id: 2, name: 'UC100 分表', profiles: [prof(23, 'lorawan', SPLIT, 'draft'), prof(22, 'lorawan', SPLIT), prof(21, 'lorawan', SPLIT)] }, ...extra] })

const asMe = (on, role = 'platform_admin') => {
  const m = fixtureMe(role); m.caps.devices = { access: 'rw', scope: 'platform' }; m.caps.gateways = { access: 'rw', scope: 'platform' }
  me.value = { ...m, role, features: { project_device_config: true, energy_config: false, ...(on ? { uc100_split: true } : {}) } }
}
const anim = Element.prototype.animate   // happy-dom 的动画取消会抛 AbortError，和 p2-04a 一样先拿掉
const mounted = []
async function dialog(driver = 'lorawan_ug65') {
  const w = mount(AddDeviceDialog, { attachTo: document.body, props: { open: false, project: { id: 9, agent: { id: 3, is_direct: false } }, gateway: 'gw-1', buses: [{ code: 'b1', driver }] } })
  mounted.push(w); await settle(); await w.setProps({ open: true }); await settle()
  const st = w.vm.$.setupState; st.cat = 'power_meter'; await settle(); st.brand = '1'; await settle(); st.model = '2'; await settle()
  st.code = 'm-1'; st.name = '1 号表'; await settle(); return [w, st]
}
beforeEach(() => {
  Element.prototype.animate = undefined
  for (const k of Object.keys(api)) delete api[k]
  Object.assign(api, { modelCategories: async () => [{ code: 'power_meter', name: '电表', legacy_kind: 'meter', status: 'active' }],
    models: async () => ({ items: [{ id: 2, brand_id: 1, brand_name: '正泰', model_no: 'DTSU666', name: '三相表', rated: {}, status: 'active' }], total: 1 }),
    model: vi.fn(async () => detail()), assignDevice: vi.fn(async (_, b) => ({ id: 1, code: b.code })) })
})
afterEach(() => { Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = '' })

describe('纯函数', () => {
  test('只有分表时多一项「第几块表」', () => {
    expect(connFields('lorawan_ug65').map((f) => f.key)).toEqual(['dev_eui'])
    expect(connFields('lorawan_ug65', true).map((f) => f.key)).toEqual(['dev_eui', 'channel_start'])
    expect(connFields('modbus_rtu', true).map((f) => f.key)).toEqual(['unit_id'])
    expect(buildConn('lorawan_ug65', { dev_eui: EUI, channel_start: 11 })).toEqual({ dev_eui: EUI })
    expect(buildConn('lorawan_ug65', { dev_eui: EUI, channel_start: 11 }, true)).toEqual({ dev_eui: EUI, channel_start: 11 })
    expect(Object.keys(connErrors('lorawan_ug65', { dev_eui: EUI }, true))).toEqual(['channel_start'])
    expect(Object.keys(connErrors('lorawan_ug65', { dev_eui: EUI, channel_start: 24 }, true))).toEqual(['channel_start'])
  })
  test('别的起点照实列出来', () => {
    expect(uc100Slots('').map((o) => o.value)).toEqual([1, 11, 21])
    expect(uc100Slots(5).at(-1)).toEqual({ value: 5, label: '通道 5–14' })
    expect(addrText({ dev_eui: EUI, channel_start: 11 })).toBe(`${EUI} 通道 11–20`)
    expect(addrText({ dev_eui: EUI })).toBe(EUI)
  })
})

describe('添加设备', () => {
  test('关：不取点表、没有接法，请求体不带 profile_id', async () => {
    asMe(false); const [, st] = await dialog()
    expect(api.model).not.toHaveBeenCalled(); expect($('uc100-pick')).toBeNull(); expect($('uc100-slot')).toBeNull()
    st.conn = { dev_eui: EUI }; await settle(); $('add-save').click(); await settle()
    expect(api.assignDevice.mock.calls[0][1]).toEqual({ code: 'm-1', name: '1 号表', gateway_id: 'gw-1', bus: 'b1', conn: { dev_eui: EUI }, model: { model_id: 2, ownership: 'platform' } })
  })
  test('开：只有分表点表时自动选上已发布的最新一版，要选第几块才能存', async () => {
    asMe(true); const [, st] = await dialog()
    expect($('uc100-pick')).not.toBeNull(); expect(st.prof).toBe('22')
    st.conn = { dev_eui: EUI }; await settle(); expect($('add-save').disabled).toBe(true); expect($('add-missing').textContent).toContain('第几块表')
    st.conn = { dev_eui: EUI, channel_start: 11 }; await settle(); $('add-save').click(); await settle()
    expect(api.assignDevice.mock.calls[0][1]).toMatchObject({ profile_id: 22, conn: { dev_eui: EUI, channel_start: 11 } })
  })
  test('开：还有普通 LoRa 点表时要自己选；选普通的和以前一样', async () => {
    api.model = vi.fn(async () => detail({ id: 3, name: '普通', profiles: [prof(31, 'lorawan', { points: [] })] }))
    asMe(true); const [, st] = await dialog()
    expect(st.prof).toBe(''); st.conn = { dev_eui: EUI }; await settle(); expect($('add-missing').textContent).toContain('接法')
    st.prof = 'plain'; await settle(); expect($('uc100-slot')).toBeNull(); $('add-save').click(); await settle()
    expect(api.assignDevice.mock.calls[0][1]).not.toHaveProperty('profile_id'); expect(api.assignDevice.mock.calls[0][1].conn).toEqual({ dev_eui: EUI })
  })
  test('开：Modbus 总线不取点表', async () => { asMe(true); await dialog('modbus_rtu'); expect(api.model).not.toHaveBeenCalled(); expect($('uc100-pick')).toBeNull() })
  test('开：点表没取到时说明白，不让存', async () => {
    api.model = vi.fn(async () => { throw Object.assign(new Error('x'), { status: 500 }) })
    asMe(true); const [, st] = await dialog(); st.conn = { dev_eui: EUI }; await settle()
    expect($('uc100-pick').textContent).toContain('点表没取到'); expect($('add-save').disabled).toBe(true)
  })
})

describe('低频网关', () => {
  const panel = async () => { const w = mount(GatewayLowFreq, { attachTo: document.body, props: { gatewayId: 'gw-1' } }); mounted.push(w); await settle(); return w }
  test('关着、或不是平台管理员：不出、不请求', async () => {
    api.gateway = vi.fn(async () => ({})); asMe(false); await panel(); asMe(true, 'agent_admin'); await panel()
    expect($('drawer-low-freq')).toBeNull(); expect(api.gateway).not.toHaveBeenCalled()
  })
  test('登记、取消', async () => {
    api.gateway = vi.fn(async () => ({ low_freq_period_s: null })); api.setLowFreq = vi.fn(async (_, n) => ({ low_freq_period_s: n })); asMe(true)
    const w = await panel(), st = w.vm.$.setupState
    for (const v of ['', '30', '601', '60.5']) { st.val = v; await settle(); expect($('low-freq-save').disabled, v).toBe(true) }
    st.val = '120'; await settle(); $('low-freq-save').click(); await settle()
    expect(api.setLowFreq).toHaveBeenLastCalledWith('gw-1', 120); expect($('drawer-low-freq').textContent).toContain('360 秒'); expect(w.emitted('changed')).toHaveLength(1)
    $('low-freq-clear').click(); await settle(); expect(api.setLowFreq).toHaveBeenLastCalledWith('gw-1', null)
  })
})
