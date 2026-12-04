// 12-04 强哥：成功提示显示名称而不是编号。真挂载组件、只 mock 接口，走到真实的 toast 调用（Codex 第 1 轮必须修 2）
import { test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'

const api = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, ...Object.fromEntries(['applications', 'application', 'approveApplication', 'agents', 'gateways', 'licenses', 'gatewayConfig', 'configDevices', 'gatewayConfigs', 'model', 'updateConfigDevice'].map((k) => [k, fw(k)])) } }
})
import { me } from '../src/admin/me.js'
import Applications from '../src/admin/views/Applications.vue'
import DeviceConfigTab from '../src/admin/components/DeviceConfigTab.vue'
import AddDeviceDialog from '../src/admin/components/AddDeviceDialog.vue'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const page = (items) => ({ items, page: 1, page_size: 20, total: items.length, facets: { status: { pending: items.length } } })
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
let w, anim
beforeEach(() => { anim = Element.prototype.animate; Element.prototype.animate = undefined; Object.values(toast).forEach((f) => f.mockReset()) })
afterEach(() => { w?.unmount(); w = null; document.body.innerHTML = ''; Element.prototype.animate = anim })
async function mountAt(C, path, props) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push(path); await router.isReady()
  w = mount(C, { props, attachTo: document.body, global: { plugins: [router] } }); await settle(); return w
}

const APP = { id: 7, status: 'pending', agent_id: 3, agent: { id: 3, name: '杭州智能节能科技', code: 'ag-3' }, customer_name: '杭州恒拓精密机械有限公司', project_name: '恒拓精密 1 号空压站',
  credit_code: null, address: '浙江省杭州市余杭区', city_code: '330110', station_type: 'air_compressor', station_type_name: '空压站', contact_name: null, contact_phone: null, note: null,
  flags: {}, created_at: '2026-12-04T07:00:00Z', updated_at: '2026-12-04T07:00:00Z', reviewed_at: null, submitted_by_login: 'demo-agent', station_code: null }

test.each([
  ['有项目名称：显示项目名称', { project_name: '恒拓精密 1 号空压站', station_code: 'st-543724ea' }, '已通过，已创建项目：恒拓精密 1 号空压站'],
  ['没有名称：退回站码', { project_name: '', station_code: 'st-543724ea' }, '已通过，已创建项目：st-543724ea'],
])('报备审核点「通过并建项目」，%s', async (_, ret, text) => {
  me.value = { role: 'platform_admin', caps: { projects: { scope: 'platform', access: 'rw' } } }
  Object.assign(api, { applications: async () => ({ ...page([APP]), summary: { pending: 1 } }), application: async () => APP, agents: async () => ({ items: [] }), gateways: async () => ({ counts: { offline: 0 } }), licenses: async () => ({ total: 0 }),
    approveApplication: vi.fn(async () => ({ ...APP, status: 'approved', ...ret })) })
  await mountAt(Applications, '/projects/applications')
  $('app-row-7').click(); await settle()
  $('app-approve').click(); await settle()
  $('act-ok').click(); await settle()
  expect(api.approveApplication).toHaveBeenCalledOnce()
  expect(toast.success).toHaveBeenCalledWith(text)
})

const CFG = (g) => ({ gateway: g, config_source: 'db', buses: [{ code: 'rs485-a', driver: 'modbus_rtu', params: { port: '/dev/ttyS1' }, devices: 1 }], draft: { ok: true, errors: [], cfg_version: 'v2' }, latest: { id: 2, seq: 2, cfg_version: 'v1' } })
function tabApi(name) {
  const dev = { id: 101, code: 'meter-c2', name, kind: 'power_meter', status: 'active', managed_by: 'db', model_id: 12, profile_id: 31, bus: 'rs485-a', conn: { unit_id: 4 }, overrides: {} }
  Object.assign(api, { gateways: async ({ station_id } = {}) => ({ items: [{ id: `gw-${station_id}`, name: '网关' }], counts: { offline: 0 } }), gatewayConfig: async (g) => CFG(g),
    configDevices: async () => page([dev]), gatewayConfigs: async () => page([]), model: async () => ({ profiles: [{ id: 31, content: { points: [] } }] }), updateConfigDevice: vi.fn(async () => ({})) })
}
test.each([['2 号机电表', '2 号机电表（meter-c2） 已改，记得提交版本'], ['', 'meter-c2 已改，记得提交版本']])('设备配置保存（名称「%s」）的提示', async (name, text) => {
  me.value = { caps: { devices: { scope: 'platform', access: 'rw' } } }
  tabApi(name)
  await mountAt(DeviceConfigTab, '/', { project: { id: 1 } })
  $('edit-device').click(); await settle()
  $('override-save').click(); await settle()
  expect(api.updateConfigDevice).toHaveBeenCalledOnce()
  expect(toast.success).toHaveBeenCalledWith(text)
})
test.each([[{ code: 'pump-1', name: '1 号水泵' }, '1 号水泵（pump-1） 已配入草稿'], [{ code: 'pump-1', name: null }, 'pump-1 已配入草稿']])('添加设备配入草稿的提示 %#', async (d, text) => {
  me.value = { caps: { devices: { scope: 'platform', access: 'rw' } } }
  tabApi('2 号机电表')
  await mountAt(DeviceConfigTab, '/', { project: { id: 1 } })
  w.findComponent(AddDeviceDialog).vm.$emit('saved', d); await settle()
  expect(toast.success).toHaveBeenCalledWith(text)
})
