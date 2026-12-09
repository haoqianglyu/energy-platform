// P1-10 去 SN（前端）：添加设备直选型号 + 硬件归属默认值 + 「从闲置硬件选」次要入口、菜单里没有设备库、硬件详情路由和入口、
// 项目设备列表的资产编码列和原硬件（prev_asset）、设备台账的资产编码、移回只在 409 时才让人选硬件、假数据的登记网关和台账。
// 真挂载组件，只 mock 接口。登记网关显示编号的用例在 gateway-push.vitest.js（RegisterGatewayDialog）。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, createWebHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, ...Object.fromEntries(['gateways', 'gatewayConfig', 'configDevices', 'gatewayConfigs', 'models', 'assets', 'modelCategories', 'assignDevice',
    'restoreConfigDevice', 'devices', 'stations', 'project', 'projectLicense', 'asset', 'assetEvents'].map((k) => [k, fw(k)])) } }
})
import { me } from '../src/admin/me.js'
import { ApiError } from '../src/admin/api.js'
import AddDeviceDialog from '../src/admin/components/AddDeviceDialog.vue'
import DeviceConfigTab from '../src/admin/components/DeviceConfigTab.vue'
import DeviceRestoreDialog from '../src/admin/components/DeviceRestoreDialog.vue'
import Devices from '../src/admin/views/Devices.vue'
import ProjectDetail from '../src/admin/views/ProjectDetail.vue'
import AssetDetail from '../src/admin/views/AssetDetail.vue'
import { rowHardware, restoreError } from '../src/admin/devcfg.js'
import { NAV } from '../src/admin/nav.js'

const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const page = (items, total = items.length) => ({ items, page: 1, page_size: 20, total })
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const $$ = (s) => [...document.body.querySelectorAll(`[data-testid="${s}"]`)]
const set = async (t, v) => { const e = $(t); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); await settle() }
const mounted = []
async function mountIt(C, props, path = '/') {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/devices', component: C === Devices ? Devices : { render: () => null } }, { path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push(path); await router.isReady()
  const w = C === Devices ? mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })
    : mount(C, { props, attachTo: document.body, global: { plugins: [router] } })
  mounted.push(w); await settle(); return w
}
let anim
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined
  me.value = fixtureMe('agent_admin')   // 设备配置可写、registry 可写
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  for (const k of Object.keys(api)) delete api[k]
})
afterEach(() => { Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = '' })

// ---------- 添加设备 ----------
const MODELS = [{ id: 12, brand_id: 1, brand_name: '正泰', model_no: 'M12', name: '型号12电表' }]
function dlgApi() {
  Object.assign(api, { modelCategories: async () => [{ code: 'power_meter', name: '电表' }], models: async () => page(MODELS),
    assets: vi.fn(async (p) => page([{ id: 88, asset_code: 'KD-EM-7Q3K9D', sn: 'EM-88', model: { id: p.model_id } }])),
    assignDevice: vi.fn(async (_, b) => ({ code: b.code })) })
}
const reset = () => { mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = '' }
async function dlg(project) {
  reset()
  const w = await mountIt(AddDeviceDialog, { open: false, project, gateway: 'gw-1', buses: [{ code: 'b1', driver: 'modbus_rtu' }] })
  await w.setProps({ open: true }); await settle()
  const st = w.vm.$.setupState; st.cat = 'power_meter'; await settle(); st.brand = '1'; await settle(); st.model = '12'; await settle()
  await set('dev-code', 'meter-c2'); await set('dev-unit', '9')
  return w
}
const lastBody = () => api.assignDevice.mock.calls.at(-1)[1]

describe('添加设备：直选型号 + 硬件归属', () => {
  test('没有 SN 反查、没有「设备库 / 客户原有设备」页签，也没有「具体设备」一级', async () => {
    dlgApi(); await dlg({ id: 1, agent: { id: 3, is_direct: false } })
    for (const t of ['sn-input', 'sn-lookup', 'mode-library', 'mode-customer', 'pick-asset']) expect($(t)).toBe(null)
    expect($('ownership')).toBeTruthy(); expect($('dev-sn')).toBeTruthy()
  })
  test('有代理商的项目：默认平台供货；铭牌序列号选填，填了才带；可改成客户自有', async () => {
    dlgApi(); await dlg({ id: 1, agent: { id: 3, is_direct: false } })
    expect($('own-platform').checked).toBe(true); expect($('own-customer').checked).toBe(false)
    $('add-save').click(); await settle()
    expect(lastBody()).toEqual({ code: 'meter-c2', name: '型号12电表', gateway_id: 'gw-1', bus: 'b1', conn: { unit_id: 9 }, model: { model_id: 12, ownership: 'platform' } })
    const w = await dlg({ id: 1, agent: { id: 3, is_direct: false } })
    $('own-customer').click(); await settle(); await set('dev-sn', '  EM-2025-0412 ')
    expect($('own-hint').textContent).toContain('移出即报废')
    $('add-save').click(); await settle()
    expect(lastBody().model).toEqual({ model_id: 12, ownership: 'customer', sn: 'EM-2025-0412' })
    expect(w.emitted('saved')).toHaveLength(1)
  })
  // 后端真实形状：每个项目都有 agent，直营项目挂在「刻度云直营」上（is_direct = true）
  test('直营项目（agent.is_direct = true）：默认客户自有，没有「从闲置硬件选」', async () => {
    dlgApi(); await dlg({ id: 2, agent: { id: 1, name: '刻度云直营', code: 'ag-direct', is_direct: true } })
    expect($('own-customer').checked).toBe(true)
    expect($('own-hint').textContent).toContain('直营项目默认客户自有')
    expect($('toggle-idle')).toBe(null)
    $('add-save').click(); await settle()
    expect(lastBody().model).toEqual({ model_id: 12, ownership: 'customer' })
  })
  test('再打开对话框：归属回到按项目算的默认值（不沿用上次手选的）', async () => {
    dlgApi(); const w = await dlg({ id: 1, agent: { id: 3, is_direct: false } })
    $('own-customer').click(); await settle()
    await w.setProps({ open: false }); await w.setProps({ open: true }); await settle()
    expect(w.vm.$.setupState.ownership).toBe('platform')
  })
  test('次要入口「从闲置硬件选」：按型号拉本项目代理商名下已分配的硬件，选一台后提交 asset_id，不带 model；能切回按型号新建', async () => {
    dlgApi(); const w = await dlg({ id: 1, agent: { id: 3, is_direct: false } }); const st = w.vm.$.setupState
    expect(api.assets).not.toHaveBeenCalled()
    $('toggle-idle').click(); await settle()
    expect(api.assets.mock.calls.at(-1)[0]).toMatchObject({ model_id: 12, status: 'allocated', agent_id: 3 })
    expect($('ownership')).toBe(null); expect($('dev-sn')).toBe(null)
    expect($('add-save').disabled).toBe(true); expect($('add-missing').textContent).toContain('闲置硬件')
    st.asset = '88'; await settle()
    $('add-save').click(); await settle()
    expect(lastBody()).toEqual({ code: 'meter-c2', name: '型号12电表', gateway_id: 'gw-1', bus: 'b1', conn: { unit_id: 9 }, asset_id: 88 })
    const w2 = await dlg({ id: 1, agent: { id: 3, is_direct: false } })
    $('toggle-idle').click(); await settle(); w2.vm.$.setupState.asset = '88'; await settle()
    $('toggle-idle').click(); await settle()
    $('add-save').click(); await settle()
    expect(lastBody()).not.toHaveProperty('asset_id'); expect(lastBody().model.model_id).toBe(12)
  })
})

// ---------- 菜单、路由 ----------
describe('菜单和硬件详情路由', () => {
  test('菜单里没有设备库（/registry），registry 能力不对应菜单', () => {
    expect(NAV.map((n) => n.title)).not.toContain('设备库')
    expect(NAV.some((n) => n.path === '/registry' || n.cap === 'registry')).toBe(false)
  })
  test('硬件详情 /hardware/:id 叫「硬件详情」、要 registry 能力、侧栏挂在设备台账上；旧链接 /registry/:id 转过去；/registry 列表页不在了', async () => {
    const { router } = await import('../src/admin/router.js')
    const rs = router.getRoutes()
    const hw = rs.find((r) => r.name === 'asset')
    expect(hw.path).toBe('/hardware/:id(\\d+)')
    expect(hw.meta).toMatchObject({ title: '硬件详情', cap: 'registry' }); expect(hw.meta.nav.name).toBe('devices')
    const old = rs.find((r) => r.path === '/registry/:id(\\d+)')
    expect(old.redirect({ params: { id: '57' } })).toBe('/hardware/57')
    expect(rs.some((r) => r.path === '/registry')).toBe(false)
  })
})

// ---------- 项目设备列表：资产编码、原硬件 ----------
const ACTIVE = { id: 101, code: 'meter-c2', name: '2 号机电表', status: 'active', managed_by: 'db', asset_id: 57, asset_code: 'KD-EM-7Q3K9D', sn: 'EM-1', model_id: 12, profile_id: 31, gateway_id: 'gw-1', bus: 'rs485-a', conn: { unit_id: 4 }, overrides: {}, prev_asset: null }
const OUT = (prev, code = 'meter-c3') => ({ ...ACTIVE, id: 102 + code.length, code, name: code, status: 'retired', asset_id: null, asset_code: null, sn: null, bus: null, conn: { unit_id: 5 }, prev_asset: prev })
const PREV = (status, state, state_name, id = 60) => ({ id, asset_code: `KD-EM-PREV${id}`, status, state, state_name })
function tabApi(retired) {
  Object.assign(api, {
    gateways: async () => ({ items: [{ id: 'gw-1', name: '网关 1' }] }),
    gatewayConfig: async () => ({ config_source: 'db', buses: [{ code: 'rs485-a', driver: 'modbus_rtu', params: {}, devices: 1 }], draft: { ok: true, errors: [], cfg_version: 'v1' }, latest: { id: 2, seq: 2, cfg_version: 'v1' } }),
    configDevices: async (_, q) => page(q.status === 'retired' ? retired : [ACTIVE]), gatewayConfigs: async () => page([]) })
}
const cells = () => [...document.body.querySelectorAll('[data-testid=devcfg-devices] tbody tr')]

describe('项目设备列表：资产编码列和原硬件', () => {
  test('「SN」列改成「资产编码」；在用的行点资产编码进硬件详情', async () => {
    tabApi([]); await mountIt(DeviceConfigTab, { project: { id: 1, agent: { id: 2, is_direct: false } } })
    const heads = [...document.body.querySelectorAll('[data-testid=devcfg-devices] th')].map((x) => x.textContent.trim())
    expect(heads).toContain('资产编码'); expect(heads).not.toContain('SN')
    const link = cells()[0].querySelector('[data-testid=hw-link]')
    expect(link.textContent).toBe('KD-EM-7Q3K9D'); expect(link.getAttribute('href')).toBe('/hardware/57')
    expect(cells()[0].textContent).not.toContain('EM-1')                       // 不再显示 SN
    expect($$('devcfg-card')[0].querySelector('[data-testid=hw-link]').getAttribute('href')).toBe('/hardware/57')   // 手机卡片同样
  })
  test('没有 registry 能力：资产编码照样显示，但不给链接', async () => {
    me.value = { ...fixtureMe('agent_admin'), caps: { ...fixtureMe('agent_admin').caps, registry: { access: 'none', scope: null } } }
    tabApi([]); await mountIt(DeviceConfigTab, { project: { id: 1, agent: { id: 2, is_direct: false } } })
    expect(cells()[0].textContent).toContain('KD-EM-7Q3K9D'); expect(cells()[0].querySelector('[data-testid=hw-link]')).toBe(null)
  })
  test('已移出的行：显示移出前那台硬件和去向（闲置 / 维修中 / 已报废 / 装到别处）；代理商看不到状态的不出空标签、不给链接', async () => {
    const rows = [OUT(PREV('allocated', 'idle', '闲置', 61), 'a1'), OUT(PREV('repair', 'repair', '维修中', 62), 'a22'), OUT(PREV('scrapped', 'scrapped', '已报废', 63), 'a333'),
      OUT(PREV('installed', 'installed', '已装到别的设备上', 64), 'a4444'), OUT({ id: 65, asset_code: 'KD-EM-PREV65', status: null, state: 'elsewhere', state_name: '已不在本代理商名下' }, 'a55555'), OUT(null, 'a666666')]
    tabApi(rows); const w = await mountIt(DeviceConfigTab, { project: { id: 1, agent: { id: 2, is_direct: false } } })
    w.vm.$.setupState.devs.filters.status = 'retired'; await settle()
    const r = cells()
    expect(r.map((x) => x.querySelector('[data-testid=hw-state]')?.textContent ?? null)).toEqual(['闲置', '维修中', '已报废', '已装到别的设备上', null, null])
    expect(r[1].querySelector('[data-testid=hw-link]').getAttribute('href')).toBe('/hardware/62'); expect(r[1].textContent).toContain('原')
    expect(r[4].textContent).toContain('KD-EM-PREV65'); expect(r[4].querySelector('[data-testid=hw-link]')).toBe(null)
    expect(r[4].querySelector('.ac-badge')).toBe(null)
    expect(r[5].textContent).toContain('—')
  })
  test('rowHardware 纯函数', () => {
    expect(rowHardware(ACTIVE)).toMatchObject({ id: 57, code: 'KD-EM-7Q3K9D', prev: false, stateName: '' })
    expect(rowHardware({ ...ACTIVE, asset_id: null })).toBe(null)
    expect(rowHardware(OUT(PREV('repair', 'repair', '维修中')))).toMatchObject({ id: 60, prev: true, state: 'repair', stateName: '维修中', hidden: false })
    expect(rowHardware(OUT({ id: 9, asset_code: 'X', status: null, state: 'elsewhere', state_name: '已不在本代理商名下' }))).toMatchObject({ hidden: true, stateName: '' })
  })
})

// ---------- 设备台账 ----------
describe('设备台账：资产编码搜索和入口', () => {
  const DEV = (asset) => ({ id: 1, code: 'meter-1', name: '1 号电表', kind: 'meter', kind_name: '电表', model: 'M12', gateway: { id: 'gw-1', name: '网关' }, project: { id: 1, code: 'st-1', name: '一号站' }, tenant_name: '客户', points: 3, last_data_at: null, asset })
  const ledger = (asset) => Object.assign(api, { stations: async () => [], devices: vi.fn(async () => ({ ...page([DEV(asset)]), facets: { kind: { meter: 1 }, station_id: { 1: 1 } } })) })
  test('搜索框提示可按资产编码、铭牌序列号搜；搜索词原样进 q（归一化在后端）', async () => {
    ledger(null); await mountIt(Devices, null, '/devices')
    expect($('device-search').getAttribute('placeholder')).toMatch(/资产编码.*铭牌序列号/)
    await set('device-search', 'kd-em 7q3k'); await new Promise((r) => setTimeout(r, 350)); await settle()
    expect(api.devices.mock.calls.at(-1)[0].q).toBe('kd-em 7q3k')
  })
  test('行上的资产编码点进硬件详情；客户侧（后端不给 asset）不出', async () => {
    ledger({ id: 57, asset_code: 'KD-EM-7Q3K9D' }); await mountIt(Devices, null, '/devices')
    const links = $$('device-asset-link')
    expect(links.length).toBeGreaterThan(0); expect(links.every((a) => a.getAttribute('href') === '/hardware/57')).toBe(true)
    mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = ''
    me.value = fixtureMe('tenant_admin'); ledger(null); await mountIt(Devices, null, '/devices')
    expect($$('device-asset-link')).toHaveLength(0); expect(document.body.textContent).not.toContain('KD-EM')
  })
})

// ---------- 移回：只有 409 才让人选硬件 ----------
describe('移回：后端自动建台账，只有 409 才弹「换一台硬件」', () => {
  const RET = OUT(PREV('repair', 'repair', '维修中'))
  const open = async (done = vi.fn()) => {
    const w = mount(DeviceRestoreDialog, { props: { device: RET, project: { id: 1, agent: { id: 2, is_direct: false } }, gateway: { id: 'gw-1', name: '网关' }, buses: [{ code: 'rs485-a', driver: 'modbus_rtu' }], onDone: done }, attachTo: document.body })
    mounted.push(w); await settle(); return { w, done }
  }
  test('原硬件维修中：直接移回成功（后端按型号新建台账），不拉硬件列表、不出选择', async () => {
    Object.assign(api, { assets: vi.fn(async () => page([])), restoreConfigDevice: vi.fn(async () => ({ ...RET, status: 'active', asset_code: 'KD-EM-NEW001', config_pending: null })) })
    const { done } = await open()
    $('restore-ok').click(); await settle()
    expect(api.restoreConfigDevice.mock.calls[0][1]).toEqual({ bus: 'rs485-a' })
    expect(done).toHaveBeenCalledTimes(1); expect($('restore-asset')).toBe(null); expect(api.assets).not.toHaveBeenCalled()
  })
  test('409 asset_unavailable（原硬件在库 / 装到别处）：才露出「换一台硬件」并拉同型号的已分配硬件', async () => {
    Object.assign(api, { assets: vi.fn(async () => page([{ id: 88, sn: 'EM-88', asset_code: 'KD-EM-88' }])),
      restoreConfigDevice: vi.fn(async () => { throw new ApiError(409, '原硬件 KD-EM-PREV60 现在是「在库」（实物可能还在用，不自动新建台账），不能装回；可带 asset_id 换一台已分配给本项目代理商的同型号硬件', 'asset_unavailable') }) })
    const { done } = await open()
    expect($('restore-asset')).toBe(null)
    $('restore-ok').click(); await settle()
    expect($('restore-asset')).toBeTruthy(); expect(api.assets).toHaveBeenCalled(); expect(done).not.toHaveBeenCalled()
    expect($('restore-error').textContent).toContain('实物可能还在用'); expect($('restore-error').textContent).not.toContain('asset_id')
  })
  test('文案对齐后端：型号已停用的客户自有设备换不了硬件（不露选择）；平台硬件可以换', () => {
    const cust = restoreError(new ApiError(409, '设备的型号已停用，不能按型号新建台账记录（要接着用这台设备，请平台重新启用这个型号）', 'asset_unavailable'))
    expect(cust.pickAsset).toBeFalsy(); expect(cust.text).toContain('请平台重新启用这个型号')
    const plat = restoreError(new ApiError(409, '设备的型号已停用，不能按型号新建台账记录；可带 asset_id 换一台已分配给本项目代理商的同型号硬件，或请平台重新启用这个型号', 'asset_unavailable'))
    expect(plat.pickAsset).toBe(true); expect(plat.text).not.toContain('asset_id')
  })
})

// ---------- 假数据 ----------
describe('假数据：登记网关、设备台账带台账', () => {
  test('登记网关不带 asset_id：平台生成 kd-gw- + 6 位，display_code 大写；代理商不能登记', async () => {
    const { mockAdmin } = await import('../src/api/mock.js')
    const r = mockAdmin('POST', '/api/admin/gateways', { station_id: 21, name: '新网关', config_source: 'yaml' }, fixtureMe('platform_admin'))
    expect(r.status).toBe(201); expect(r.json.id).toMatch(/^kd-gw-[0-9a-hjkmnp-tv-z]{6}$/); expect(r.json.display_code).toBe(r.json.id.toUpperCase())
    expect(mockAdmin('POST', '/api/admin/gateways', { station_id: 21, name: 'x' }, fixtureMe('agent_admin')).status).toBe(403)
  })
  test('设备台账：平台 / 代理商的行带 asset，客户侧为 null；按资产编码能搜到', async () => {
    const { mockAdmin } = await import('../src/api/mock.js')
    const rows = mockAdmin('GET', '/api/admin/devices?page_size=100', null, fixtureMe('platform_admin')).json.items
    const one = rows.find((d) => d.asset); expect(one.asset).toEqual({ id: expect.any(Number), asset_code: expect.stringMatching(/^KD-/) })
    const hit = mockAdmin('GET', `/api/admin/devices?page_size=100&q=${one.asset.asset_code}`, null, fixtureMe('platform_admin')).json.items
    expect(hit.map((d) => d.id)).toContain(one.id)
    const cust = mockAdmin('GET', '/api/admin/devices?page_size=100', null, fixtureMe('tenant_admin')).json.items
    expect(cust.every((d) => d.asset === null)).toBe(true)
  })
})

// ---------- 硬件详情「返回」：真路由（浏览器历史），点进去再点返回 ----------
describe('硬件详情的返回：回到来的那一页，带着页签 / 网关 / 筛选', () => {
  const ASSET = { id: 57, asset_code: 'KD-EM-7Q3K9D', sn: 'EM-1', sn_source: 'vendor', ownership: 'platform', status: 'installed', online: null, model: { id: 12, model_no: 'M12', name: '电表' },
    category: { code: 'power_meter', name: '电表' }, brand: { id: 1, name: '正泰' }, agent: { id: 2, name: '代理商' }, project: { id: 1, name: '一号站' }, hw: {}, created_at: '2026-11-01T00:00:00+08:00', events: [] }
  const PROJECT = { id: 1, code: 'st-1', name: '一号站', status: 'online', tenant: { id: 't', name: '客户' }, agent: { id: 2, name: '代理商', is_direct: false }, created_at: '2026-11-01T00:00:00+08:00' }
  let router
  async function app(path) {
    Object.assign(api, { project: async () => PROJECT, projectLicense: async () => null, asset: async () => ASSET, assetEvents: async () => ({ items: [], next_cursor: null }),
      stations: async () => [], devices: async () => ({ ...page([{ id: 1, code: 'meter-1', name: '1 号电表', kind: 'meter', kind_name: '电表', model: 'M12', gateway: null,
        project: { id: 1, code: 'st-1', name: '一号站' }, points: 0, last_data_at: null, asset: { id: 57, asset_code: 'KD-EM-7Q3K9D' } }]), facets: { kind: {}, station_id: {} } }) })
    tabApi([OUT(PREV('repair', 'repair', '维修中', 57), 'out-1')])
    api.gateways = async () => ({ items: [{ id: 'gw-1', name: '网关 1' }, { id: 'gw-2', name: '网关 2' }] })
    window.history.replaceState(null, '', '/')
    router = createRouter({ history: createWebHistory(), routes: [{ path: '/projects/:id', name: 'project', component: ProjectDetail }, { path: '/hardware/:id', name: 'asset', component: AssetDetail },
      { path: '/devices', component: Devices }, { path: '/:p(.*)*', component: { render: () => null } }] })
    await router.push(path); await router.isReady()
    mounted.push(mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })); await settle()
  }
  const back = async () => { $('asset-back').click(); await new Promise((r) => setTimeout(r, 30)); await settle() }
  const where = () => router.currentRoute.value
  test('项目设备列表 → 硬件详情 → 返回：回到设备配置页签、同一台网关、已移出筛选', async () => {
    await app('/projects/1')
    $('tab-devcfg').dispatchEvent(new MouseEvent('mousedown', { bubbles: true, button: 0 })); await settle()
    expect(where().query.tab).toBe('devcfg')
    const st = mounted[0].findComponent(DeviceConfigTab).vm.$.setupState
    st.gid = 'gw-2'; await settle(); st.devs.filters.status = 'retired'; await settle()
    expect(where().query).toMatchObject({ tab: 'devcfg', gw: 'gw-2', dst: 'retired' })
    cells()[0].querySelector('[data-testid=hw-link]').click(); await settle()
    expect(where().path).toBe('/hardware/57'); expect($('asset-detail')).toBeTruthy()
    await back()
    expect(where().path).toBe('/projects/1'); expect(where().query).toMatchObject({ tab: 'devcfg', gw: 'gw-2', dst: 'retired' })
    expect($('devcfg')).toBeTruthy()
    const st2 = mounted[0].findComponent(DeviceConfigTab).vm.$.setupState
    expect([st2.gid, st2.devs.filters.status]).toEqual(['gw-2', 'retired'])
    expect(cells()[0].textContent).toContain('KD-EM-PREV57')
  })
  test('设备台账 → 硬件详情 → 返回：回到设备台账（带搜索词）', async () => {
    await app('/devices?q=7q3k')
    $$('device-asset-link')[0].click(); await settle()
    expect(where().path).toBe('/hardware/57')
    await back()
    expect(where().fullPath).toBe('/devices?q=7q3k'); expect($('devices-page')).toBeTruthy()
  })
  test('直接打开硬件详情（没有站内上一页）→ 返回：去设备台账', async () => {
    await app('/hardware/57')
    await back()
    expect(where().path).toBe('/devices')
  })
})
