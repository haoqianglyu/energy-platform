// P1-01：设备配置页签的「移出」「移回」和设备表的手机卡片（真挂载组件，只 mock 接口）。
// 手机上的实际宽度、字号、可点区域由 tests/e2e/mobile-overflow.e2e.mjs 在真浏览器里量（清单 mobile-pages.mjs 里带 strict 的几项）。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'

const api = vi.hoisted(() => ({}))
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }))
vi.mock('vue-sonner', async (orig) => ({ ...(await orig()), toast }))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, ...Object.fromEntries(['gateways', 'gatewayConfig', 'configDevices', 'gatewayConfigs', 'gatewayConfigAt', 'model', 'models', 'assets', 'asset', 'modelCategories',
    'assignDevice', 'updateConfigDevice', 'submitGatewayConfig', 'removeConfigDevice', 'restoreConfigDevice'].map((k) => [k, fw(k)])) } }
})
import { me } from '../src/admin/me.js'
import { ApiError } from '../src/admin/api.js'
import { Select } from '../src/components/ui/select'
import DeviceConfigTab from '../src/admin/components/DeviceConfigTab.vue'
import DeviceRestoreDialog from '../src/admin/components/DeviceRestoreDialog.vue'
import MultiTotalConfirm from '../src/admin/components/MultiTotalConfirm.vue'
import { removeError, restoreError, restoreOutcome, removeOutcome } from '../src/admin/devcfg.js'

const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const page = (items) => ({ items, page: 1, page_size: 20, total: items.length })
const mounted = []
async function mountTab(project = { id: 1, agent: { id: 7, is_direct: false } }) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/'); await router.isReady()
  const w = mount(DeviceConfigTab, { props: { project }, attachTo: document.body, global: { plugins: [router] } }); mounted.push(w)
  await settle(); return w
}
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const $$ = (s) => [...document.body.querySelectorAll(`[data-testid="${s}"]`)]
const set = async (t, v) => { const e = $(t); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); await settle() }
const text = (t) => $(t)?.textContent.replace(/\s+/g, ' ').trim()
// 对话框关的时候有退场动画，节点会多留一会儿：按 data-state 判断
const shown = (t) => { const el = $(t); return !!el && el.getAttribute('data-state') !== 'closed' }
const boom = (status, code, detail) => new ApiError(status, detail, code)
// 回车：init 里的 isComposing / keyCode 模拟输入法上屏候选词的那一下（Chrome 给 isComposing，Safari 只给 keyCode 229）
const enter = async (t, { isComposing = false, keyCode = 13 } = {}) => { const e = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })
  Object.defineProperty(e, 'isComposing', { value: isComposing }); Object.defineProperty(e, 'keyCode', { value: keyCode }); $(t).dispatchEvent(e); await settle() }
const hang = (k) => { let res, rej; api[k] = vi.fn(() => new Promise((a, b) => { res = a; rej = b })); return { ok: (v) => res(v), fail: (e) => rej(e) } }

const ACTIVE = { id: 101, code: 'meter-c2', name: '2 号机电表', kind: 'meter', status: 'active', managed_by: 'db', asset_id: 57, asset_code: 'AS-000057', sn: 'EM-1', model_id: 12, profile_id: 31, gateway_id: 'gw-1', bus: 'rs485-a', conn: { unit_id: 4 }, overrides: {} }
const RETIRED = { ...ACTIVE, id: 102, code: 'meter-c3', name: '3 号机电表', status: 'retired', asset_id: null, asset_code: null, sn: null, bus: null, conn: { unit_id: 5 } }
const BUSES2 = [{ code: 'rs485-a', driver: 'modbus_rtu', params: {}, devices: 1 }, { code: 'lora-1', driver: 'lorawan_ug65', params: {}, devices: 0 }]
let cfgNow
function tabApi({ buses = BUSES2.slice(0, 1), source = 'db', active = [ACTIVE], retired = [RETIRED], own = 'platform' } = {}) {
  cfgNow = { config_source: source, buses, draft: { ok: true, errors: [], cfg_version: 'v1' }, latest: { id: 2, seq: 2, cfg_version: 'v1' } }
  Object.assign(api, {
    gateways: vi.fn(async ({ station_id }) => ({ items: [{ id: `gw-${station_id}`, name: `网关 ${station_id}`, status: 'offline' }] })),
    gatewayConfig: vi.fn(async (g) => ({ gateway: g, ...cfgNow })),
    configDevices: vi.fn(async (sid, q) => page(q.status === 'retired' ? retired : active)),
    gatewayConfigs: vi.fn(async () => page([{ id: 2, seq: 2, cfg_version: 'v1' }])),
    asset: vi.fn(async (id) => (own === 'missing' ? Promise.reject(boom(404, 'not_found', '设备不存在或不在你的范围内')) : { id, asset_code: 'AS-000057', ownership: own })),
    assets: vi.fn(async () => page([{ id: 88, sn: 'EM-88', asset_code: 'AS-000088' }])),
    removeConfigDevice: vi.fn(async () => ({ ...ACTIVE, status: 'retired', bus: null })),
    restoreConfigDevice: vi.fn(async () => ({ ...RETIRED, status: 'active', bus: 'rs485-a', asset_code: 'AS-000057', config_pending: true, draft: { ok: true, errors: [], cfg_version: 'v2' }, latest: { id: 2, seq: 2, cfg_version: 'v1' } })),
    submitGatewayConfig: vi.fn(async () => ({ created: true, seq: 3 })),
  })
}
const showRetired = async (w) => { w.findAllComponents(Select).find((s) => s.find('[data-testid="devcfg-status"]').exists()).vm.$emit('update:modelValue', 'retired'); await settle() }
const dlgSelect = (w, testid) => w.findComponent(DeviceRestoreDialog).findAllComponents(Select).find((s) => s.find(`[data-testid="${testid}"]`).exists())
const openRestore = async (w) => { await showRetired(w); $('restore-device').click(); await settle() }

let anim
beforeEach(() => { anim = Element.prototype.animate; Element.prototype.animate = undefined; me.value = { caps: { devices: { scope: 'platform', access: 'rw' } } }; Object.values(toast).forEach((f) => f.mockReset()) })
afterEach(() => { Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = '' })

describe('行操作和权限', () => {
  test('在用：表格和卡片上都有「配置」「移出」，没有「移回」；已移出：只有「移回」', async () => {
    tabApi(); const w = await mountTab()
    expect([$$('remove-device').length, $$('card-remove').length, $$('edit-device').length, $$('card-edit').length]).toEqual([1, 1, 1, 1])
    expect($('restore-device') || $('card-restore')).toBeFalsy()
    await showRetired(w)
    expect(api.configDevices.mock.calls.at(-1)[1].status).toBe('retired')
    expect([$$('restore-device').length, $$('card-restore').length]).toEqual([1, 1])
    expect($('remove-device') || $('card-remove') || $('edit-device') || $('card-edit')).toBeFalsy()
    expect(text('devcfg-card')).toContain('已移出'); expect(text('devcfg-card')).toContain('原地址 #5')
  })
  test('只读账号（看得到但不能改）：两种筛选下都没有移出 / 移回 / 配置按钮', async () => {
    tabApi(); me.value = { caps: { devices: { scope: 'agent', access: 'ro' } } }
    const w = await mountTab()
    expect($$('devcfg-card')).toHaveLength(1)
    expect($('remove-device') || $('card-remove') || $('edit-device') || $('card-edit')).toBeFalsy()
    await showRetired(w)
    expect($$('devcfg-card')).toHaveLength(1)
    expect($('restore-device') || $('card-restore')).toBeFalsy()
  })
  test('服务商管理员（有写权限）：按钮都在', async () => {
    tabApi(); me.value = { caps: { devices: { scope: 'agent', access: 'rw' } } }
    const w = await mountTab()
    expect($('remove-device') && $('card-remove')).toBeTruthy()
    await showRetired(w); expect($('restore-device') && $('card-restore')).toBeTruthy()
  })
  test('YAML 管理的网关、YAML 管理的设备：没有按钮', async () => {
    tabApi({ source: 'yaml' }); let w = await mountTab()
    expect($('yaml-badge')).toBeTruthy(); expect($('remove-device') || $('card-remove')).toBeFalsy()
    await showRetired(w); expect($('restore-device') || $('card-restore')).toBeFalsy()
    mounted.splice(0).forEach((x) => x.unmount()); document.body.innerHTML = ''
    tabApi({ active: [{ ...ACTIVE, managed_by: 'yaml' }], retired: [{ ...RETIRED, managed_by: 'yaml' }] }); w = await mountTab()
    expect($('remove-device') || $('card-remove') || $('edit-device')).toBeFalsy()
    await showRetired(w); expect($('restore-device') || $('card-restore')).toBeFalsy()
  })
  test('开关 PROJECT_DEVICE_CONFIG 关（接口 404）：只有原来的说明，没有设备表和按钮', async () => {
    tabApi(); api.gatewayConfig = vi.fn(async () => { throw boom(404, 'not_found', 'Not Found') })
    await mountTab()
    expect($('devcfg-off')).toBeTruthy()
    expect($('devcfg-device-section') || $('remove-device') || $('card-remove') || $('devcfg-notice')).toBeFalsy()
  })
  test('手机卡片和桌面表格按断点二选一显示（卡片 md 以上隐藏，表格 md 以下隐藏）', async () => {
    tabApi(); await mountTab()
    expect($('devcfg-cards').className).toMatch(/(^| )md:hidden( |$)/)
    const wrap = $('devcfg-devices').closest('div.overflow-x-auto')
    expect(wrap.className).toMatch(/(^| )hidden( |$)/); expect(wrap.className).toMatch(/(^| )md:block( |$)/)
    expect(text('devcfg-card')).toContain('meter-c2'); expect(text('devcfg-card')).toContain('rs485-a · #4')
  })
})

describe('移出', () => {
  test('平台硬件：写明关告警、硬件回到已分配、还要提交版本；位号不对不能点；原因选填；请求带 id / 位号 / 原因', async () => {
    tabApi(); await mountTab()
    $('remove-device').click(); await settle()
    expect(api.asset).toHaveBeenCalledWith(57)
    const notes = text('remove-notes')
    expect(notes).toContain('还没恢复的告警会自动关闭'); expect(notes).toContain('还要「提交版本」并下发，网关才会停止采集')
    expect(text('remove-platform')).toContain('回到「已分配」'); expect($('remove-customer')).toBeFalsy()
    expect(text('remove-reason-hint')).toContain('选填')
    expect($('remove-ok').disabled).toBe(true); expect(text('remove-missing')).toBe('还差：位号')
    await set('remove-confirm-input', 'meter-c'); expect($('remove-ok').disabled).toBe(true)
    await set('remove-confirm-input', 'METER-C2'); expect($('remove-ok').disabled).toBe(true)      // 位号分大小写，和后端一样
    await set('remove-confirm-input', 'meter-c2'); expect($('remove-ok').disabled).toBe(false)
    $('remove-ok').click(); await settle()
    expect(api.removeConfigDevice.mock.calls).toEqual([[101, 'meter-c2', '']])
  })
  test('客户自有：写明台账直接报废、不能撤销；原因必填，没填不能点；填了才发请求', async () => {
    tabApi({ own: 'customer' }); await mountTab()
    $('card-remove').click(); await settle()
    expect(text('remove-customer')).toMatch(/客户自有设备.*台账记录直接报废.*不能撤销.*原因必填/); expect($('remove-platform')).toBeFalsy()
    expect(text('remove-reason-hint')).toBe('必填')
    await set('remove-confirm-input', 'meter-c2')
    expect($('remove-ok').disabled).toBe(true); expect(text('remove-missing')).toBe('还差：原因')
    await set('remove-reason', '   '); expect($('remove-ok').disabled).toBe(true)
    $('remove-ok').click(); await settle(); expect(api.removeConfigDevice).not.toHaveBeenCalled()
    await set('remove-reason', ' 设备拆除 '); expect($('remove-ok').disabled).toBe(false)
    $('remove-ok').click(); await settle()
    expect(api.removeConfigDevice.mock.calls).toEqual([[101, 'meter-c2', '设备拆除']])
  })
  test('台账归属还没查到时不能点；查不到归属：两种情况都写明，后端说要填原因后原因变必填', async () => {
    tabApi({ own: 'missing' }); let res; api.asset = vi.fn(() => new Promise((_, rej) => (res = rej)))
    await mountTab()
    $('remove-device').click(); await settle()
    await set('remove-confirm-input', 'meter-c2')
    expect($('remove-own-loading')).toBeTruthy(); expect($('remove-ok').disabled).toBe(true)
    res(boom(404, 'not_found', 'x')); await settle()
    expect(text('remove-unknown')).toMatch(/没查到.*如果是客户自有设备.*台账记录直接报废、不能撤销.*必须填原因/)
    expect(text('remove-unknown')).toMatch(/如果是平台硬件，移出后回到「已分配」/)
    expect($('remove-ok').disabled).toBe(false)
    api.removeConfigDevice = vi.fn(async () => { throw boom(400, 'confirm_required', '客户设备移出即报废，要填原因') })
    $('remove-ok').click(); await settle()
    expect(text('remove-error')).toContain('客户自有设备'); expect(text('remove-reason-hint')).toBe('必填'); expect($('remove-ok').disabled).toBe(true)
  })
  test('成功：短提示 + 页面上留一条「还要提交版本并下发，网关才会停止采集」，可以直接点提交版本；列表重新拉', async () => {
    tabApi(); await mountTab()
    $('remove-device').click(); await settle(); await set('remove-confirm-input', 'meter-c2')
    const n = api.configDevices.mock.calls.length
    api.removeConfigDevice = vi.fn(async () => { cfgNow.draft.cfg_version = 'v2'; return {} })
    $('remove-ok').click(); await settle()
    expect(shown('remove-dialog')).toBe(false)
    expect(toast.success).toHaveBeenCalledWith('2 号机电表（meter-c2） 已移出')
    expect(api.configDevices.mock.calls.length).toBeGreaterThan(n)
    expect(text('notice-title')).toBe('2 号机电表（meter-c2） 已移出项目')
    expect(text('devcfg-notice')).toContain('还要「提交版本」并下发，网关才会停止采集这台设备。')
    expect(text('devcfg-notice')).toContain('下发在「网关状态」里这台网关的「配置下发」操作。')
    $('notice-submit').click(); await settle()
    expect($('submit-dialog')).toBeTruthy()
    $('notice-close').click(); await settle(); expect($('devcfg-notice')).toBeFalsy()
  })
  test('成功但草稿和最新版本一样（设备没进过已提交的版本）：不叫人去提交', async () => {
    tabApi(); await mountTab()
    $('remove-device').click(); await settle(); await set('remove-confirm-input', 'meter-c2')
    $('remove-ok').click(); await settle()
    expect(text('devcfg-notice')).toContain('不用再提交版本'); expect(text('devcfg-notice')).not.toContain('停止采集'); expect($('notice-submit')).toBeFalsy()
  })
  test('成功但草稿有问题（draft.ok = false）：把问题列出来，说明要先解决，不给「提交版本」', async () => {
    tabApi(); await mountTab()
    $('remove-device').click(); await settle(); await set('remove-confirm-input', 'meter-c2')
    const errors = ['总线 rs485-a 地址 5 重复：meter-x、meter-y', '设备 meter-y 没有钉点表版本']
    api.removeConfigDevice = vi.fn(async () => { cfgNow.draft = { ok: false, errors, cfg_version: null }; return {} })
    $('remove-ok').click(); await settle()
    expect(text('devcfg-notice')).toContain('还要「提交版本」并下发，网关才会停止采集这台设备。')
    expect(text('devcfg-notice')).toContain('草稿现在有 2 个问题，要先解决才能提交')
    expect([...$('notice-errors').querySelectorAll('li')].map((x) => x.textContent)).toEqual(errors)
    expect($('notice-submit')).toBeFalsy()
  })
  test('重试时网关列表没拉到、配置却读到了：仍然是「加载失败 · 重试」，不能变成「还没有网关」', async () => {
    tabApi(); await mountTab()
    $('remove-device').click(); await settle(); await set('remove-confirm-input', 'meter-c2')
    let down = false; const good = api.gatewayConfig
    api.gatewayConfig = vi.fn(async (g) => { if (down) throw boom(500, undefined, 'HTTP 500'); return good(g) })
    api.removeConfigDevice = vi.fn(async () => { down = true; return {} })
    $('remove-ok').click(); await settle()
    expect(text('devcfg-error')).toContain('加载失败')
    down = false; api.gateways = vi.fn(async () => { throw boom(502, undefined, 'HTTP 502') })
    $('devcfg-retry').click(); await settle()
    expect($('devcfg-error')).toBeTruthy(); expect(text('devcfg')).not.toContain('这个项目还没有网关')
  })
  test('成功但移出后配置没读出来：页面是「加载失败」；重试成功后看到提示，不替它说「不用提交」，草稿有变更就给「提交版本」', async () => {
    tabApi(); await mountTab()
    $('remove-device').click(); await settle(); await set('remove-confirm-input', 'meter-c2')
    let down = false; const good = api.gatewayConfig
    api.gatewayConfig = vi.fn(async (g) => { if (down) throw boom(500, undefined, 'HTTP 500'); return good(g) })
    api.removeConfigDevice = vi.fn(async () => { down = true; cfgNow.draft.cfg_version = 'v2'; return {} })
    $('remove-ok').click(); await settle()
    expect(toast.success).toHaveBeenCalledWith('2 号机电表（meter-c2） 已移出'); expect(shown('remove-dialog')).toBe(false)
    expect(text('devcfg-error')).toContain('加载失败'); expect($('devcfg-notice')).toBeFalsy()
    down = false; $('devcfg-retry').click(); await settle()
    expect(text('notice-title')).toBe('2 号机电表（meter-c2） 已移出项目')
    expect(text('devcfg-notice')).toMatch(/这次没读到草稿的状态.*有未提交的变更，就还要「提交版本」并下发/); expect(text('devcfg-notice')).not.toContain('不用再提交')
    expect($('draft-dirty')).toBeTruthy(); expect($('notice-submit')).toBeTruthy()          // 重试把配置重新读了一遍，不是失败前的旧状态
  })
  test('回车提交和按钮同一套条件：位号不对、原因没填、输入法上屏的回车都不发请求；条件满足才发；处理中回车、再点都不会发第二次', async () => {
    tabApi({ own: 'customer' }); await mountTab()
    $('remove-device').click(); await settle()
    const h = hang('removeConfigDevice')
    await set('remove-confirm-input', 'meter-c'); await set('remove-reason', '设备拆除'); await enter('remove-confirm-input'); await enter('remove-reason')
    await set('remove-confirm-input', 'meter-c2'); await set('remove-reason', ''); await enter('remove-confirm-input'); await enter('remove-reason')
    await set('remove-reason', '设备拆'); await enter('remove-reason', { isComposing: true }); await enter('remove-reason', { keyCode: 229 }); await enter('remove-confirm-input', { isComposing: true })
    expect(api.removeConfigDevice).not.toHaveBeenCalled()
    await set('remove-reason', '设备拆除'); await enter('remove-reason')
    expect(api.removeConfigDevice.mock.calls).toEqual([[101, 'meter-c2', '设备拆除']])
    expect($('remove-ok').disabled).toBe(true); expect(text('remove-ok')).toBe('处理中…')
    await enter('remove-reason'); await enter('remove-confirm-input'); $('remove-ok').click(); await settle()
    expect(api.removeConfigDevice).toHaveBeenCalledTimes(1)
    h.ok({}); await settle(); expect(shown('remove-dialog')).toBe(false)
  })
  test('台账归属还在查的时候按回车：不发请求', async () => {
    tabApi(); api.asset = vi.fn(() => new Promise(() => {})); await mountTab()
    $('remove-device').click(); await settle(); await set('remove-confirm-input', 'meter-c2')
    await enter('remove-confirm-input'); await enter('remove-reason')
    expect(api.removeConfigDevice).not.toHaveBeenCalled()
  })
  test('设备没有台账记录（asset_id 为空）：不查归属，不写硬件去向，输对位号就能移出', async () => {
    tabApi({ active: [{ ...ACTIVE, asset_id: null, asset_code: null, sn: null }] }); await mountTab()
    $('remove-device').click(); await settle()
    expect(api.asset).not.toHaveBeenCalled()
    expect($('remove-own-loading') || $('remove-platform') || $('remove-customer') || $('remove-unknown')).toBeFalsy()
    await set('remove-confirm-input', 'meter-c2'); expect($('remove-ok').disabled).toBe(false)
    await enter('remove-confirm-input')
    expect(api.removeConfigDevice.mock.calls).toEqual([[101, 'meter-c2', '']])
  })
  test('409 state_changed 但不是「已移出」（比如数据库的状态约束拦下的）：不说成别人已移出，把服务器的说明原样带上；仍然刷新列表', async () => {
    tabApi(); await mountTab()
    $('remove-device').click(); await settle(); await set('remove-confirm-input', 'meter-c2')
    const n = api.configDevices.mock.calls.length
    api.removeConfigDevice = vi.fn(async () => { throw boom(409, 'state_changed', '设备状态不能从 spare 改成 retired') })
    $('remove-ok').click(); await settle()
    expect(text('remove-error')).toContain('设备状态不能从 spare 改成 retired'); expect(text('remove-error')).toContain('列表已刷新'); expect(text('remove-error')).not.toContain('已经被移出了')
    expect(api.configDevices.mock.calls.length).toBeGreaterThan(n)
  })
  test('被场景配置引用（409 scene_referenced）：原话带上是哪几处，并说明要先改场景配置；对话框不关、设备还在', async () => {
    tabApi(); await mountTab()
    $('remove-device').click(); await settle(); await set('remove-confirm-input', 'meter-c2')
    const detail = '设备 meter-c2 被本站场景配置引用，不能移出：角色 p_main（测点 meter-c2:p_total）；趋势图「功率」的曲线 meter-c2:p_total。先改场景配置去掉引用'
    api.removeConfigDevice = vi.fn(async () => { throw boom(409, 'scene_referenced', detail) })
    $('remove-ok').click(); await settle()
    expect(text('remove-error')).toContain(detail); expect(text('remove-error')).toContain('所以要先改场景配置')
    expect(shown('remove-dialog')).toBe(true); expect($('devcfg-notice')).toBeFalsy(); expect(toast.success).not.toHaveBeenCalled()
    expect($('remove-ok').disabled).toBe(false)
  })
  test('别人已经移出（409 state_changed）/ 看不到了（404）：说明并刷新列表，不能再点；撞锁（409 conflict）：提示重试，可以再点', async () => {
    for (const [st, code, want] of [[409, 'state_changed', '已经被移出了'], [404, 'not_found', '设备不存在']]) {
      tabApi(); await mountTab()
      $('remove-device').click(); await settle(); await set('remove-confirm-input', 'meter-c2')
      const n = api.configDevices.mock.calls.length
      api.removeConfigDevice = vi.fn(async () => { throw boom(st, code, '设备已移出项目') })
      $('remove-ok').click(); await settle()
      expect(text('remove-error')).toContain(want); expect(text('remove-error')).toContain('列表已刷新')
      expect(api.configDevices.mock.calls.length).toBeGreaterThan(n); expect($('remove-ok').disabled).toBe(true); expect(text('remove-cancel')).toBe('关闭')
      mounted.splice(0).forEach((x) => x.unmount()); document.body.innerHTML = ''
    }
    tabApi(); await mountTab()
    $('remove-device').click(); await settle(); await set('remove-confirm-input', 'meter-c2')
    api.removeConfigDevice = vi.fn(async () => { throw boom(409, 'conflict', '和另一个同时进行的操作互相等锁，本次操作没有生效，请重试') })
    $('remove-ok').click(); await settle()
    expect(text('remove-error')).toMatch(/撞上了.*没有生效.*再点一次/); expect($('remove-ok').disabled).toBe(false)
    api.removeConfigDevice = vi.fn(async () => ({})); $('remove-ok').click(); await settle()
    expect(shown('remove-dialog')).toBe(false); expect($('devcfg-notice')).toBeTruthy()
  })
  test('重新打开确认框：上一次输的位号、原因、报错都清掉', async () => {
    tabApi(); await mountTab()
    $('remove-device').click(); await settle(); await set('remove-confirm-input', 'meter-c2'); await set('remove-reason', '旧原因')
    api.removeConfigDevice = vi.fn(async () => { throw boom(409, 'conflict', 'x') }); $('remove-ok').click(); await settle()
    $('remove-cancel').click(); await settle(); expect(shown('remove-dialog')).toBe(false)
    $('remove-device').click(); await settle()
    expect(shown('remove-dialog')).toBe(true)
    expect([$('remove-confirm-input').value, $('remove-reason').value, $('remove-error')]).toEqual(['', '', null])
  })
})

describe('移回', () => {
  test('对话框写清五件事（B.10）：测点无数据、告警不重开、还要提交版本、换过新模块、总线 / 地址 / 硬件；显示网关状态和原地址', async () => {
    tabApi(); const w = await mountTab(); await openRestore(w)
    const notes = text('restore-notes')
    expect(notes).toMatch(/下一轮告警评估（约 10 秒）就会报「测点无数据」并发通知，数据恢复后自己恢复/)
    expect(notes).toContain('移出时关闭的告警不会重新打开')
    expect(notes).toMatch(/要不要「提交版本」并下发.*下发前会一直报「测点无数据」/)
    expect(notes).toMatch(/换过新模块.*同名测点.*指回这台旧设备.*没有新数据/)
    expect(notes).toMatch(/原硬件闲置就自动装回；原硬件报修、报废或项目换过服务商，会按型号自动新建一条台账记录。只有原硬件被收回入库或装到了别的设备上，才会让你选一台同型号的。客户自有设备原台账已报废，会新建一条台账记录/)
    expect(text('restore-dialog')).toContain('移出时已清空，要重新选'); expect(text('restore-dialog')).toContain('被占用时改一个')
    expect(text('restore-info')).toContain('gw-1'); expect(text('restore-gw-status')).toContain('离线'); expect(text('restore-info')).toContain('#5')
    expect($('restore-asset')).toBeFalsy()
  })
  test('只有一条总线：预选，地址预填原地址；地址没改不带 conn，原因没填不带 reason', async () => {
    tabApi(); const w = await mountTab(); await openRestore(w)
    expect($('restore-conn-unit_id').value).toBe('5'); expect($('restore-ok').disabled).toBe(false)
    $('restore-ok').click(); await settle()
    expect(api.restoreConfigDevice.mock.calls).toEqual([[102, { bus: 'rs485-a' }]])
  })
  test('多条总线：不预选，没选不能点；选了才按这条总线的驱动给地址字段；改了地址、填了原因才带上', async () => {
    tabApi({ buses: BUSES2 }); const w = await mountTab(); await openRestore(w)
    expect($('restore-ok').disabled).toBe(true); expect(text('restore-missing')).toBe('还差：总线'); expect($('restore-conn-unit_id')).toBeFalsy()
    dlgSelect(w, 'restore-bus').vm.$emit('update:modelValue', 'lora-1'); await settle()
    expect($('restore-conn-unit_id')).toBeFalsy(); expect($('restore-conn-dev_eui').value).toBe(''); expect($('restore-ok').disabled).toBe(true)
    dlgSelect(w, 'restore-bus').vm.$emit('update:modelValue', 'rs485-a'); await settle()
    expect($('restore-conn-unit_id').value).toBe('5')
    await set('restore-conn-unit_id', '300'); expect($('restore-ok').disabled).toBe(true); expect(text('restore-conn-error-unit_id')).toContain('1–247')
    await set('restore-conn-unit_id', '9'); await set('restore-reason', ' 误移出 ')
    $('restore-ok').click(); await settle()
    expect(api.restoreConfigDevice.mock.calls).toEqual([[102, { bus: 'rs485-a', conn: { unit_id: 9 }, reason: '误移出' }]])
  })
  test('地址被占（422）：原话 + 「换一个地址再试」，地址框标红，改了就能再提交', async () => {
    tabApi(); const w = await mountTab(); await openRestore(w)
    api.restoreConfigDevice = vi.fn(async () => { throw boom(422, 'config_invalid', '同一总线上 unit_id=5 已被设备 meter-new 占用') })
    $('restore-ok').click(); await settle()
    expect(text('restore-error')).toBe('同一总线上 unit_id=5 已被设备 meter-new 占用。换一个地址再试。')
    expect($('restore-conn-unit_id').getAttribute('aria-invalid')).toBe('true'); expect($('restore-asset')).toBeFalsy()
    await set('restore-conn-unit_id', '6'); expect($('restore-conn-unit_id').getAttribute('aria-invalid')).toBe('false')
    api.restoreConfigDevice = vi.fn(async () => ({ config_pending: false, latest: { seq: 2 } })); $('restore-ok').click(); await settle()
    expect(api.restoreConfigDevice.mock.calls[0][1]).toEqual({ bus: 'rs485-a', conn: { unit_id: 6 } })
  })
  test('原硬件不可用（409 asset_unavailable）：露出「换一台硬件」，只列本项目服务商已分配的同型号；选了带 asset_id，不选不带', async () => {
    tabApi(); const w = await mountTab(); await openRestore(w)
    api.restoreConfigDevice = vi.fn(async () => { throw boom(409, 'asset_unavailable', '原硬件 AS-000057 现在是「维修中」，不能装回；可带 asset_id 换一台已分配给本项目服务商的同型号硬件') })
    $('restore-ok').click(); await settle()
    expect(text('restore-error')).toBe('原硬件 AS-000057 现在是「维修中」，不能装回。要换硬件就在「换一台硬件」里选一台再点「移回」；不换就不选。')     // 后端原话里「可带 asset_id…」那半句不露给用户
    expect($('restore-asset')).toBeTruthy()
    expect(api.assets).toHaveBeenCalledWith({ model_id: 12, status: 'allocated', agent_id: 7, page_size: 50 })
    expect(text('restore-asset')).toContain('客户自有设备不用选硬件')
    $('restore-ok').click(); await settle()
    expect(api.restoreConfigDevice.mock.calls.at(-1)[1]).toEqual({ bus: 'rs485-a' })          // 没选硬件：不带 asset_id
    dlgSelect(w, 'restore-pick-asset').vm.$emit('update:modelValue', '88'); await settle()
    api.restoreConfigDevice = vi.fn(async () => ({ config_pending: false, latest: { seq: 2 }, asset_code: 'AS-000088' }))
    $('restore-ok').click(); await settle()
    expect(api.restoreConfigDevice.mock.calls).toEqual([[102, { bus: 'rs485-a', asset_id: 88 }]])
    expect(text('notice-title')).toContain('台账 AS-000088')
  })
  test('请求进行中：按钮禁用、显示「处理中」，再点不会发第二次', async () => {
    tabApi(); const w = await mountTab(); await openRestore(w)
    const h = hang('restoreConfigDevice'); $('restore-ok').click(); await settle()
    expect($('restore-ok').disabled).toBe(true); expect(text('restore-ok')).toBe('处理中…')
    $('restore-ok').click(); await settle()
    expect(api.restoreConfigDevice).toHaveBeenCalledTimes(1)
    h.ok({ config_pending: false, latest: { seq: 2 } }); await settle(); expect(shown('restore-dialog')).toBe(false)
  })
  test('换硬件时搜索：新的结果里没有已选的那台，选择清掉，提交不带 asset_id', async () => {
    tabApi(); const w = await mountTab(); await openRestore(w)
    api.assets = vi.fn(async (q) => (q.q ? page([{ id: 90, sn: 'EM-90', asset_code: 'AS-000090' }]) : { ...page([{ id: 88, sn: 'EM-88', asset_code: 'AS-000088' }]), total: 60 }))
    api.restoreConfigDevice = vi.fn(async () => { throw boom(409, 'asset_unavailable', '原硬件已不可用') }); $('restore-ok').click(); await settle()
    dlgSelect(w, 'restore-pick-asset').vm.$emit('update:modelValue', '88'); await settle()
    await set('restore-asset-q', 'EM-9'); await new Promise((r) => setTimeout(r, 350)); await settle()
    expect(api.assets.mock.calls.at(-1)[0]).toMatchObject({ q: 'EM-9', model_id: 12, status: 'allocated', agent_id: 7 })
    expect(dlgSelect(w, 'restore-pick-asset').props('modelValue')).toBe('')
    api.restoreConfigDevice = vi.fn(async () => ({ config_pending: false })); $('restore-ok').click(); await settle()
    expect(api.restoreConfigDevice.mock.calls).toEqual([[102, { bus: 'rs485-a' }]])
  })
  test('没接网关的设备（对话框单独挂）：不选总线、不带 bus 和 conn，直接能点', async () => {
    tabApi(); const done = vi.fn()
    const w = mount(DeviceRestoreDialog, { props: { device: { ...RETIRED, gateway_id: null }, project: { id: 1, agent: { id: 7, is_direct: false } }, gateway: null, buses: BUSES2, onDone: done }, attachTo: document.body }); mounted.push(w)
    await settle()
    expect($('restore-bus') || $('restore-info') || $('restore-conn-unit_id')).toBeFalsy(); expect(text('restore-notes')).not.toContain('网关不会马上采')
    expect($('restore-ok').disabled).toBe(false)
    api.restoreConfigDevice = vi.fn(async () => ({ config_pending: null, draft: null, latest: null })); $('restore-ok').click(); await settle()
    expect(api.restoreConfigDevice.mock.calls).toEqual([[102, {}]]); expect(done).toHaveBeenCalledTimes(1)
  })
  test('没有可换的同型号硬件：请联系平台处理（设备库页面已删，不再引导去设备库）', async () => {
    tabApi(); api.assets = vi.fn(async () => page([])); const w = await mountTab(); await openRestore(w)
    api.restoreConfigDevice = vi.fn(async () => { throw boom(409, 'asset_unavailable', '找不到这台设备移出前的硬件记录') })
    $('restore-ok').click(); await settle()
    expect(text('restore-asset-empty')).toContain('没有已分配的同型号硬件'); expect(text('restore-asset-empty')).toContain('联系平台'); expect(text('restore-asset-empty')).not.toContain('设备库')
  })
  test('成功 · 还要提交版本（config_pending = true）：页面上留提示，带「提交版本」', async () => {
    tabApi(); const w = await mountTab(); await openRestore(w)
    api.restoreConfigDevice = vi.fn(async () => { cfgNow.draft.cfg_version = 'v2'; return { asset_code: 'AS-000057', config_pending: true, draft: { ok: true, errors: [], cfg_version: 'v2' }, latest: { id: 2, seq: 2, cfg_version: 'v1' } } })
    $('restore-ok').click(); await settle()
    expect(shown('restore-dialog')).toBe(false); expect(toast.success).toHaveBeenCalledWith('3 号机电表（meter-c3） 已移回')
    expect(text('notice-title')).toBe('3 号机电表（meter-c3） 已移回项目，台账 AS-000057')
    expect(text('devcfg-notice')).toContain('还要「提交版本」并下发，网关才会重新采集这台设备；在此之前会一直报「测点无数据」。')
    expect($('notice-submit')).toBeTruthy(); expect($('notice-errors')).toBeFalsy()
  })
  test('成功 · 不用提交（config_pending = false）：说明和第几版一致，没有「提交版本」', async () => {
    tabApi(); const w = await mountTab(); await openRestore(w)
    api.restoreConfigDevice = vi.fn(async () => ({ config_pending: false, draft: { ok: true, errors: [], cfg_version: 'v1' }, latest: { id: 2, seq: 2, cfg_version: 'v1' } }))
    $('restore-ok').click(); await settle()
    expect(text('devcfg-notice')).toContain('草稿和最新已提交的第 2 版一致，不用再提交版本'); expect(text('devcfg-notice')).not.toContain('重新采集'); expect($('notice-submit')).toBeFalsy()
  })
  test('成功 · 草稿有问题（draft.ok = false）：把问题列出来，不给「提交版本」', async () => {
    tabApi(); const w = await mountTab(); await openRestore(w)
    const errors = ['总线 rs485-a 地址 5 重复：meter-c3、meter-x', '设备 meter-y 没有钉点表版本']
    api.restoreConfigDevice = vi.fn(async () => { cfgNow.draft = { ok: false, errors, cfg_version: null }; return { config_pending: true, draft: { ok: false, errors, cfg_version: null }, latest: { id: 2, seq: 2, cfg_version: 'v1' } } })
    $('restore-ok').click(); await settle()
    expect(text('devcfg-notice')).toContain('草稿现在有 2 个问题，要先解决才能提交')
    expect([...$('notice-errors').querySelectorAll('li')].map((x) => x.textContent)).toEqual(errors)
    expect($('notice-submit')).toBeFalsy()
  })
  test('各种拒绝：电表冲突、别人已移回（刷新）、撞锁（重试）、看不到（404）', async () => {
    tabApi(); const w = await mountTab(); await openRestore(w)
    const hit = async (st, code, detail) => { api.restoreConfigDevice = vi.fn(async () => { throw boom(st, code, detail) }); $('restore-ok').click(); await settle(); return text('restore-error') }
    expect(await hit(409, 'meter_conflict', '被测设备 ch-1 已有在用的电表 meter-x，不能再移回 meter-c3；要用回这块表，先移出 meter-x')).toContain('先移出 meter-x')
    expect(await hit(409, 'conflict', 'x')).toMatch(/撞上了.*没有生效.*再点一次/)
    expect($('restore-ok').disabled).toBe(false); expect($('restore-asset')).toBeFalsy()
    const n = api.configDevices.mock.calls.length
    expect(await hit(409, 'state_changed', '设备已在项目里，不用移回')).toMatch(/已经在项目里了.*列表已刷新/)
    expect(api.configDevices.mock.calls.length).toBeGreaterThan(n); expect($('restore-ok').disabled).toBe(true); expect(text('restore-cancel')).toBe('关闭')
  })
  test('移回总表 409 multi_total_confirm：弹确认框列出现有总表，取消不移回；确认后带 confirm_multi_total 重发', async () => {
    tabApi(); const cw = mount(MultiTotalConfirm, { attachTo: document.body }); mounted.push(cw); const w = await mountTab(); await openRestore(w)
    const MT = '本项目已有总表 meter-main，多路进线请确认后再设'
    api.restoreConfigDevice = vi.fn(async (id, b) => { if (!b.confirm_multi_total) throw new ApiError(409, MT, 'multi_total_confirm', undefined, ['meter-main']); return { config_pending: false } })
    $('restore-ok').click(); await settle()
    expect(shown('multi-total-confirm')).toBe(true); expect(shown('restore-dialog')).toBe(true)
    expect([...$('multi-total-list').querySelectorAll('li')].map((x) => x.textContent)).toEqual(['meter-main'])
    $('multi-total-cancel').click(); await settle()
    expect(shown('restore-dialog')).toBe(true); expect(text('restore-error')).toBe(`${MT}。没有确认，这次没有移回。`)
    $('restore-ok').click(); await settle(); $('multi-total-ok').click(); await settle()
    expect(api.restoreConfigDevice.mock.calls.map((c) => c[1])).toEqual([{ bus: 'rs485-a' }, { bus: 'rs485-a' }, { bus: 'rs485-a', confirm_multi_total: true }])
    expect(shown('restore-dialog')).toBe(false)
  })
  test('重新打开对话框：改过的地址回到原地址，「换一台硬件」、原因、报错都清掉', async () => {
    tabApi(); const w = await mountTab(); await openRestore(w)
    await set('restore-conn-unit_id', '9'); await set('restore-reason', '旧原因')
    api.restoreConfigDevice = vi.fn(async () => { throw boom(409, 'asset_unavailable', '原硬件已不可用') }); $('restore-ok').click(); await settle()
    dlgSelect(w, 'restore-pick-asset').vm.$emit('update:modelValue', '88'); await settle()
    $('restore-cancel').click(); await settle(); expect(shown('restore-dialog')).toBe(false)
    $('restore-device').click(); await settle(); expect(shown('restore-dialog')).toBe(true)
    expect([$('restore-conn-unit_id').value, $('restore-reason').value, $('restore-error'), $('restore-asset')]).toEqual(['5', '', null, null])
    api.restoreConfigDevice = vi.fn(async () => ({ config_pending: false })); $('restore-ok').click(); await settle()
    expect(api.restoreConfigDevice.mock.calls[0][1]).toEqual({ bus: 'rs485-a' })
  })
  test('切网关：打开着的对话框和上一台网关的提示都清掉', async () => {
    tabApi(); const w = await mountTab()
    $('remove-device').click(); await settle(); await set('remove-confirm-input', 'meter-c2'); $('remove-ok').click(); await settle()
    expect($('devcfg-notice')).toBeTruthy()
    await showRetired(w); $('restore-device').click(); await settle(); expect(shown('restore-dialog')).toBe(true)
    await w.setProps({ project: { id: 2, agent: { id: 7, is_direct: false } } }); await settle()
    expect(shown('restore-dialog') || !!$('devcfg-notice')).toBe(false)
  })
})

describe('回包晚到', () => {
  const pickGw = async (w, id) => { w.findAllComponents(Select).find((s) => s.find('[data-testid="pick-gateway"]').exists()).vm.$emit('update:modelValue', id); await settle() }
  const twoGws = () => { api.gateways = vi.fn(async () => ({ items: [{ id: 'gw-1', name: '网关 1' }, { id: 'gw-2', name: '网关 2' }] })) }
  test('移出还在路上就切到别的网关：只弹短提示，不在别的网关页面上留「不用提交 / 提交版本」', async () => {
    tabApi(); twoGws(); const w = await mountTab()
    $('remove-device').click(); await settle(); await set('remove-confirm-input', 'meter-c2')
    const h = hang('removeConfigDevice'); $('remove-ok').click(); await settle()
    await pickGw(w, 'gw-2'); h.ok({}); await settle()
    expect(toast.success).toHaveBeenCalledWith('2 号机电表（meter-c2） 已移出'); expect($('devcfg-notice')).toBeFalsy()
  })
  test('移回还在路上就切到别的网关：不在别的网关页面上留提示和「提交版本」', async () => {
    tabApi(); twoGws(); const w = await mountTab(); await openRestore(w)
    const h = hang('restoreConfigDevice'); $('restore-ok').click(); await settle()
    cfgNow.draft.cfg_version = 'v9'; await pickGw(w, 'gw-2')
    h.ok({ config_pending: true, draft: { ok: true, errors: [], cfg_version: 'v2' }, latest: { id: 2, seq: 2, cfg_version: 'v1' } }); await settle()
    expect(toast.success).toHaveBeenCalledWith('3 号机电表（meter-c3） 已移回'); expect($('devcfg-notice') || $('notice-submit')).toBeFalsy()
  })
  test('A 的移出还在路上时关掉、打开 B 的确认框：A 成功的回包不关 B 的框，A 失败的回包不写进 B 的框', async () => {
    const B = { ...ACTIVE, id: 103, code: 'meter-c9', name: '9 号机电表', asset_id: 58 }
    for (const fail of [false, true]) {
      tabApi({ active: [ACTIVE, B] }); await mountTab()
      $$('remove-device')[0].click(); await settle(); await set('remove-confirm-input', 'meter-c2')
      const h = hang('removeConfigDevice'); $('remove-ok').click(); await settle(); $('remove-cancel').click(); await settle()
      $$('remove-device')[1].click(); await settle(); expect(text('remove-expect')).toBe('meter-c9')
      if (fail) h.fail(boom(409, 'scene_referenced', '设备 meter-c2 被本站场景配置引用')); else h.ok({})
      await settle()
      expect(shown('remove-dialog')).toBe(true); expect(text('remove-expect')).toBe('meter-c9'); expect($('remove-error')).toBeFalsy()
      expect(!!$('devcfg-notice')).toBe(!fail)
      mounted.splice(0).forEach((x) => x.unmount()); document.body.innerHTML = ''
    }
  })
  test('A 的台账归属晚到，不盖掉 B 的；B 上次被后端要求填原因，换一台后不沿用', async () => {
    const B = { ...ACTIVE, id: 103, code: 'meter-c9', name: '9 号机电表', asset_id: 58 }
    tabApi({ active: [ACTIVE, B] }); const slow = {}
    api.asset = vi.fn((id) => (id === 57 ? new Promise((res) => (slow.res = res)) : Promise.resolve({ id, asset_code: 'AS-000058', ownership: 'platform' })))
    await mountTab()
    $$('remove-device')[0].click(); await settle(); $('remove-cancel').click(); await settle()
    $$('remove-device')[1].click(); await settle(); expect($('remove-platform')).toBeTruthy()
    slow.res({ id: 57, ownership: 'customer' }); await settle()
    expect($('remove-platform')).toBeTruthy(); expect($('remove-customer')).toBeFalsy(); expect(text('remove-reason-hint')).toContain('选填')
    await set('remove-confirm-input', 'meter-c9')
    api.removeConfigDevice = vi.fn(async () => { throw boom(400, 'confirm_required', '客户设备移出即报废，要填原因') }); $('remove-ok').click(); await settle()
    expect(text('remove-reason-hint')).toBe('必填')
    $('remove-cancel').click(); await settle(); api.asset = vi.fn(async (id) => ({ id, ownership: 'platform' }))
    $$('remove-device')[0].click(); await settle()
    expect(text('remove-reason-hint')).toContain('选填')
  })
  test('A 网关的提交还在路上就切到 B：A 的回包不改 B 的提示、不关 B 的提交框；A 失败也不写进 B 的提交框', async () => {
    for (const fail of [false, true]) {
      tabApi(); twoGws()
      api.configDevices = vi.fn(async (sid, q) => page(q.status === 'retired' ? [] : [{ ...ACTIVE, gateway_id: q.gateway_id }]))
      const w = await mountTab()
      const removeHere = async () => { $('remove-device').click(); await settle(); await set('remove-confirm-input', 'meter-c2'); cfgNow.draft.cfg_version += 'x'; $('remove-ok').click(); await settle() }
      await removeHere(); $('notice-submit').click(); await settle()
      const h = hang('submitGatewayConfig'); $('submit-confirm').click(); await settle()
      expect(api.submitGatewayConfig.mock.calls[0][0]).toBe('gw-1')
      await pickGw(w, 'gw-2'); expect($('devcfg-notice')).toBeFalsy()
      await removeHere(); expect(text('devcfg-notice')).toContain('还要「提交版本」并下发'); $('notice-submit').click(); await settle()
      if (fail) h.fail(boom(422, 'config_invalid', 'gw-1 的草稿有问题')); else h.ok({ created: true, seq: 3 })
      await settle()
      expect(text('devcfg-notice')).toContain('还要「提交版本」并下发'); expect(text('devcfg-notice')).not.toContain('版本已提交'); expect($('notice-submit')).toBeTruthy()
      expect(shown('submit-dialog')).toBe(true); expect(text('submit-dialog')).not.toContain('gw-1 的草稿有问题')
      if (fail) expect(toast.error).toHaveBeenCalledWith(expect.stringContaining('gw-1 提交版本失败')); else expect(toast.success).toHaveBeenCalledWith('gw-1：已提交第 3 版')
      mounted.splice(0).forEach((x) => x.unmount()); document.body.innerHTML = ''
    }
  })
  test('提交还在路上时页面上换了一条新的提示（同一台网关）：回包不把新提示改成「版本已提交」', async () => {
    const B = { ...ACTIVE, id: 103, code: 'meter-c9', name: '9 号机电表', asset_id: 58 }
    tabApi({ active: [ACTIVE, B] }); await mountTab()
    $$('remove-device')[0].click(); await settle(); await set('remove-confirm-input', 'meter-c2'); cfgNow.draft.cfg_version = 'v2'; $('remove-ok').click(); await settle()
    $('notice-submit').click(); await settle(); const h = hang('submitGatewayConfig'); $('submit-confirm').click(); await settle()
    $$('remove-device')[1].click(); await settle(); await set('remove-confirm-input', 'meter-c9'); cfgNow.draft.cfg_version = 'v3'; $('remove-ok').click(); await settle()
    expect(text('notice-title')).toContain('meter-c9')
    h.ok({ created: true, seq: 3 }); await settle()
    expect(text('notice-title')).toContain('meter-c9'); expect(text('devcfg-notice')).toContain('还要「提交版本」并下发'); expect(text('devcfg-notice')).not.toContain('版本已提交')
  })
  test('移回：A 的报错和硬件列表晚到，不写进 B 的对话框', async () => {
    const B = { ...RETIRED, id: 104, code: 'meter-c8', name: '8 号机电表', conn: { unit_id: 8 } }
    tabApi({ retired: [RETIRED, B] }); const w = await mountTab(); await showRetired(w)
    $$('restore-device')[0].click(); await settle()
    const h = hang('restoreConfigDevice'), slow = {}; api.assets = vi.fn(() => new Promise((res) => (slow.res = res)))
    $('restore-ok').click(); await settle(); $('restore-cancel').click(); await settle()
    $$('restore-device')[1].click(); await settle(); expect($('restore-conn-unit_id').value).toBe('8')
    h.fail(boom(409, 'asset_unavailable', '原硬件已不可用')); await settle()
    expect(shown('restore-dialog')).toBe(true); expect($('restore-error') || $('restore-asset')).toBeFalsy()
    // B 自己被拒后拉硬件列表；这时 A 那次（没发出去）不存在，直接验证「换了设备后旧列表不写进来」：先让 B 拉，再换回 A，再放行
    api.restoreConfigDevice = vi.fn(async () => { throw boom(409, 'asset_unavailable', '原硬件已不可用') }); $('restore-ok').click(); await settle()
    expect($('restore-asset')).toBeTruthy()
    $('restore-cancel').click(); await settle(); $$('restore-device')[0].click(); await settle()
    slow.res(page([{ id: 88, sn: 'EM-88', asset_code: 'AS-000088' }])); await settle()
    expect($('restore-asset')).toBeFalsy()
    // A 自己被拒、自己的硬件列表还没回来时，候选里不能是 B 那次晚到的列表
    api.assets = vi.fn(() => new Promise(() => {}))
    api.restoreConfigDevice = vi.fn(async () => { throw boom(409, 'asset_unavailable', '原硬件已不可用') }); $('restore-ok').click(); await settle()
    expect($('restore-asset')).toBeTruthy(); expect(dlgSelect(w, 'restore-pick-asset').props('disabled')).toBe(true)
    expect(api.restoreConfigDevice.mock.calls[0]).toEqual([102, { bus: 'rs485-a' }])
  })
})

describe('提交版本和下发的提示', () => {
  test('移回后要提交时带一句去哪里下发；点「提交版本」提交成功后，提示改成「还要下发」，不再叫人提交', async () => {
    tabApi(); const w = await mountTab(); await openRestore(w)
    api.restoreConfigDevice = vi.fn(async () => { cfgNow.draft.cfg_version = 'v2'; return { config_pending: true, draft: { ok: true, errors: [], cfg_version: 'v2' }, latest: { id: 2, seq: 2, cfg_version: 'v1' } } })
    $('restore-ok').click(); await settle()
    expect(text('devcfg-notice')).toContain('下发在「网关状态」里这台网关的「配置下发」操作。')
    $('notice-submit').click(); await settle()
    expect(text('submit-dialog')).toContain('提交后还要到「网关状态」里下发'); expect(text('submit-dialog')).not.toContain('本期')
    api.submitGatewayConfig = vi.fn(async () => { cfgNow.latest = { id: 3, seq: 3, cfg_version: 'v2' }; return { created: true, seq: 3 } })
    $('submit-confirm').click(); await settle()
    expect(text('devcfg-notice')).toContain('版本已提交，还要下发到网关才生效'); expect(text('devcfg-notice')).not.toContain('还要「提交版本」'); expect($('notice-submit')).toBeFalsy()
    expect(text('versions')).not.toContain('后续版本上线')
  })
  test('移出后不用提交时，也提醒最新版本没下发的话仍要下发', async () => {
    tabApi(); await mountTab()
    $('remove-device').click(); await settle(); await set('remove-confirm-input', 'meter-c2'); $('remove-ok').click(); await settle()
    expect(text('devcfg-notice')).toContain('这一版如果还没下发到网关，仍要下发')
  })
  test('带了硬件的 404：多半是所选硬件不在范围，让人换一台，不锁对话框', async () => {
    tabApi(); const w = await mountTab(); await openRestore(w)
    api.restoreConfigDevice = vi.fn(async () => { throw boom(409, 'asset_unavailable', '原硬件已不可用') }); $('restore-ok').click(); await settle()
    dlgSelect(w, 'restore-pick-asset').vm.$emit('update:modelValue', '88'); await settle()
    api.restoreConfigDevice = vi.fn(async () => { throw boom(404, 'not_found', '设备库里没有这台设备') }); $('restore-ok').click(); await settle()
    expect(text('restore-error')).toContain('所选硬件不存在'); expect($('restore-ok').disabled).toBe(false); expect(text('restore-cancel')).toBe('取消')
    expect(api.assets.mock.calls.length).toBe(2)                              // 重新拉了一次硬件列表
    api.restoreConfigDevice = vi.fn(async () => { throw boom(404, 'not_found', '项目设备不存在') }); $('restore-ok').click(); await settle()   // 这次没选硬件
    expect(text('restore-error')).toContain('设备不存在'); expect($('restore-ok').disabled).toBe(true)
  })
})

describe('报错和成功提示的纯函数', () => {
  test('removeError：按错误码，不被 errText 的关键词翻译误伤', () => {
    expect(removeError(boom(409, 'yaml_managed', '设备 a 由 YAML 管理，只读')).text).toBe('设备 a 由 YAML 管理，只读')
    expect(removeError(boom(400, 'confirm_required', 'confirm 要填这台设备的位号')).text).toContain('位号和这台设备不一致')
    expect(removeError(boom(403, 'forbidden', 'forbidden')).text).toContain('没有权限')
    expect(removeError(new TypeError('Failed to fetch')).text).toContain('网络不通')
    expect(removeError(boom(500, undefined, 'HTTP 500')).text).toBe('HTTP 500')
    expect(removeError(boom(409, 'state_changed', '设备已移出项目'))).toEqual({ text: '这台设备已经被移出了（可能别人刚操作过），列表已刷新。', refresh: true })
    expect(removeError(boom(409, 'state_changed', '设备状态不能从 spare 改成 retired'))).toEqual({ text: '这次没有生效，设备现在的状态和页面上的可能不一样，列表已刷新。服务器的说明：设备状态不能从 spare 改成 retired', refresh: true })
  })
  test('restoreError：各错误码', () => {
    expect(restoreError(boom(409, 'already_exists', '和已有记录冲突（device_asset_device_id_key）'))).toMatchObject({ pickAsset: true, text: expect.stringContaining('还绑着别的设备') })
    expect(restoreError(boom(422, 'override_not_allowed', '覆盖里有白名单外的项：points.x')).text).toMatch(/points\.x.*联系平台处理/)
    expect(restoreError(boom(422, 'config_invalid', '网关 gw-1 上没有总线 rs485-b'))).toEqual({ text: '网关 gw-1 上没有总线 rs485-b' })
    expect(restoreError(boom(422, 'validation_failed', 'reason: 太长')).text).toBe('reason: 太长')
    expect(restoreError(boom(404, 'not_found', '项目设备不存在'))).toMatchObject({ refresh: true })
    expect(restoreError(boom(404, 'not_found', '设备库里没有这台设备'), true)).toMatchObject({ pickAsset: true })
    expect(restoreError(boom(409, 'yaml_managed', '')).text).toContain('YAML')
    expect(restoreError(boom(409, 'state_changed', '设备已在项目里，不用移回')).text).toContain('已经在项目里了')
    expect(restoreError(boom(409, 'state_changed', '设备状态不能从 spare 改成 active'))).toEqual({ text: '这次没有生效，设备现在的状态和页面上的可能不一样，列表已刷新。服务器的说明：设备状态不能从 spare 改成 active', refresh: true })
  })
  test('restoreError：asset_unavailable 用界面的说法，后端原话里的「asset_id」不露给用户（后端现有的每一句都过一遍）', () => {
    const SELECT = '要换硬件就在「换一台硬件」里选一台再点「移回」；不换就不选。', LEAVE = '「换一台硬件」不要选，直接点「移回」。'
    const say = (d) => { const x = restoreError(boom(409, 'asset_unavailable', d)); expect(x.pickAsset).toBe(true); expect(x.text).not.toMatch(/asset_id/); return x.text }
    expect(say('客户自有设备移回时自动新建台账记录，不能带 asset_id')).toBe(`这是客户自有设备，移回时会自动新建台账记录，不用选硬件。${LEAVE}`)
    expect(say('原硬件 AS-000057 仍可用，移回不换硬件（不带 asset_id 即装回原硬件；要换走「原位更换」）')).toBe(`原硬件 AS-000057 仍可用，移回时不能换硬件（要换，移回后走「原位更换」）。${LEAVE}`)
    expect(say('原硬件 AS-000057 现在是「维修中」，不能装回；可带 asset_id 换一台已分配给本项目服务商的同型号硬件')).toBe(`原硬件 AS-000057 现在是「维修中」，不能装回。${SELECT}`)
    expect(say('找不到这台设备移出前的硬件记录；带 asset_id 指定一台已分配给本项目服务商的同型号硬件')).toBe(`找不到这台设备移出前的硬件记录。${SELECT}`)
    expect(say('换上的设备必须是「已分配」给本项目服务商的')).toBe(`换上的设备必须是「已分配」给本项目服务商的。${SELECT}`)
    expect(say('换上的设备型号和原来不同：移回只能换同型号（不同型号要重钉点表，走「原位更换」）')).toContain('型号和原来不同')
    expect(say('以后新加的一句 asset_id 怎样怎样')).toBe(`原硬件已不可用。${SELECT}`)
    expect(say('')).toBe(`原硬件已不可用。${SELECT}`)
    // 客户自有设备没有型号：选硬件也没用，不引导去选，也不露出「换一台硬件」
    expect(restoreError(boom(409, 'asset_unavailable', '设备没有型号，不能新建客户设备台账'))).toEqual({ text: '这台设备没有型号，移回时没法给它新建台账记录，选硬件也不行，请联系平台处理。' })
  })
  test('removeOutcome：没读到配置 / 草稿有问题 / 和最新版本一致 / 有未提交的变更', () => {
    expect(removeOutcome(null)).toMatchObject({ submit: true, errors: [] }); expect(removeOutcome(null).lines[0]).toContain('这次没读到草稿的状态')
    expect(removeOutcome({ draft: { ok: false, errors: ['a', 'b'], cfg_version: null }, latest: { cfg_version: 'v1' } })).toEqual({ submit: false, errors: ['a', 'b'], lines: ['还要「提交版本」并下发，网关才会停止采集这台设备。', '草稿现在有 2 个问题，要先解决才能提交：'] })
    expect(removeOutcome({ draft: { ok: true, errors: [], cfg_version: 'v1' }, latest: { cfg_version: 'v1' } })).toMatchObject({ submit: false, lines: [expect.stringContaining('不用再提交版本')] })
    expect(removeOutcome({ draft: { ok: true, errors: [], cfg_version: 'v2' }, latest: { cfg_version: 'v1' } })).toEqual({ submit: true, errors: [], lines: ['还要「提交版本」并下发，网关才会停止采集这台设备。'] })
    expect(removeOutcome({ draft: { ok: true, errors: [], cfg_version: 'v2' }, latest: null }).submit).toBe(true)
  })
  test('restoreOutcome：没接网关 / 不用提交 / 要提交 / 草稿有问题 / 没读到草稿 / 从没提交过', () => {
    expect(restoreOutcome({ config_pending: null, draft: null, latest: null })).toEqual({ submit: false, errors: [], lines: ['这台设备没接网关，不用提交版本。'] })
    expect(restoreOutcome({ config_pending: false, latest: { seq: 4 } }).lines[0]).toContain('第 4 版一致')
    expect(restoreOutcome({ config_pending: true, draft: { ok: true, errors: [] }, latest: { seq: 4 } })).toMatchObject({ submit: true, errors: [] })
    expect(restoreOutcome({ config_pending: true, draft: { ok: false, errors: ['a'] }, latest: null })).toMatchObject({ submit: false, errors: ['a'] })
    const blind = restoreOutcome({ config_pending: true, draft: null, latest: null })
    expect(blind.submit).toBe(false); expect(blind.lines.join('')).toContain('没读到草稿的校验结果')
    expect(restoreOutcome({ config_pending: true, draft: { ok: true, errors: [] }, latest: null }).lines.join('')).toContain('还没有提交过版本')
  })
})
