// 网关抽屉配置下发 / 开通包 / 登记（二期第 13 段）：真组件，只 mock 接口。
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const fake = new Proxy({}, { get: (_, k) => (...a) => api[k](...a) })
  return { ...m, api: fake }
})
import GatewayPush from '../src/admin/components/drawer/GatewayPush.vue'
import GatewayCreds from '../src/admin/components/drawer/GatewayCreds.vue'
import GatewayCredDialogs from '../src/admin/components/GatewayCredDialogs.vue'
import RegisterGatewayDialog from '../src/admin/components/RegisterGatewayDialog.vue'
import { ApiError } from '../src/admin/api.js'
import { me, canPlatformWrite } from '../src/admin/me.js'
import SuggestInput from '@/components/form/SuggestInput.vue'

const P = (o) => ({ id: 1, seq: 3, kind: 'push', status: 'applied', initiator_role: 'platform', attempts: 1, reason: '', created_at: '2026-11-16T01:00:00Z',
  sent_at: null, received_at: null, ack_applied_at: null, finished_at: null, ...o })
const ST = (o) => ({ gateway_id: 'gw-sim-03', caps_ok: true, configd_alive: true, desired_config_id: 9, desired_seq: 4, online: true, running_seq: 3,
  running_cfg_version: 'a1b2c3d4e5f6a7', drift: false, seen_at: '2026-11-16T01:00:00Z', pushes: [], ...o })
const RW = { gateways: { access: 'rw' } }, RO = { gateways: { access: 'ro' } }
const body = () => document.body
const GW0 = { id: 'gw-sim-03', config_source: 'db', lifecycle: 'active', lifecycle_name: '已开通' }
// 弹窗动画：happy-dom 的 Animation.cancel 会抛未处理的 AbortError，同 p8：让 motion 走 JS 动画
let anim
beforeEach(() => { me.value = { role: 'platform_admin', caps: RW }; anim = Element.prototype.animate; Element.prototype.animate = undefined; document.body.innerHTML = ''; for (const k of Object.keys(api)) delete api[k]; api.gateway = async () => GW0; api.gatewayConfigs = async () => ({ items: [{ seq: 4 }] }) })
afterEach(() => { Element.prototype.animate = anim })

describe('GatewayPush', () => {
  test('配置不一致标记、状态中文、失败原因、回滚只给生效过且非当前的版本', async () => {
    api.configPush = async () => ST({ drift: true, pushes: [P({ id: 3, seq: 4, status: 'failed', reason: 'probe failed: modbus timeout' }),
      P({ id: 2, seq: 3 }), P({ id: 1, seq: 2 }), P({ id: 0, seq: 1, status: 'timeout', reason: 'no ack' })] })
    const w = mount(GatewayPush, { props: { gatewayId: 'gw-sim-03' }, attachTo: body() })
    await flushPromises()
    expect(w.find('[data-testid="gw-drift"]').text()).toBe('配置不一致')
    expect(w.findAll('[data-testid="gw-push-status"]').map((x) => x.text())).toEqual(['失败', '已生效', '已生效', '超时'])
    expect(w.findAll('[data-testid="gw-push-reason"]').map((x) => x.text())).toEqual(['原因：probe failed: modbus timeout', '原因：no ack'])
    expect(w.findComponent(SuggestInput).props('options').map(String)).toEqual(['2'])
    expect(w.find('[data-testid="gw-push-btn"]').attributes('disabled')).toBeUndefined()
    w.unmount()
  })

  test('最新版本已在运行 → 下发置灰说明，回滚不受影响', async () => {
    api.configPush = async () => ST({ running_seq: 4, desired_seq: 4, pushes: [P({ seq: 4 }), P({ id: 2, seq: 3 })] })
    const w = mount(GatewayPush, { props: { gatewayId: 'gw-sim-03' } }); await flushPromises()
    expect(w.find('[data-testid="gw-push-why"]').text()).toContain('已在运行')
    expect(w.find('[data-testid="gw-push-btn"]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-testid="gw-rollback-btn"]').attributes('disabled')).toBeUndefined(); w.unmount()
  })

  test('卸载后迟到的响应不再续轮询', async () => {
    let n = 0, release
    api.configPush = () => { n++; return new Promise((r) => { release = () => r(ST({ pushes: [P({ status: 'sent' })] })) }) }
    vi.useFakeTimers()
    const w = mount(GatewayPush, { props: { gatewayId: 'gw-sim-03' } })
    w.unmount(); release(); await Promise.resolve(); await Promise.resolve()
    vi.advanceTimersByTime(20000); vi.useRealTimers()
    expect(n).toBe(1)
  })

  test('等待网关上线显示、进行中禁止再下发', async () => {
    api.configPush = async () => ST({ online: false, pushes: [P({ seq: 4, status: 'waiting' })] })
    const w = mount(GatewayPush, { props: { gatewayId: 'gw-sim-03' } })
    await flushPromises()
    expect(w.find('[data-testid="gw-push-status"]').text()).toBe('等待网关上线')
    expect(w.find('[data-testid="gw-push-btn"]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-testid="gw-push-conn"]').text()).toContain('断开')   // 连接口径说「连接：在线 / 断开」，不说离线（s47）
    w.unmount()
  })

  test('连接行：在线 + 时间', async () => {
    api.configPush = async () => ST({})
    const w = mount(GatewayPush, { props: { gatewayId: 'gw-sim-03' } })
    await flushPromises()
    const t = w.find('[data-testid="gw-push-conn"]').text()
    expect(t).toMatch(/^在线/); expect(t).toContain('2026')
    w.unmount()
  })

  test('caps 不支持 → 网关程序版本过低；configd 没跑 → 置灰说明；CONFIG_PUSH 关 → 未开启', async () => {
    api.configPush = async () => ST({ caps_ok: false })
    let w = mount(GatewayPush, { props: { gatewayId: 'gw-sim-03' } }); await flushPromises()
    expect(w.find('[data-testid="gw-push-blocked"]').text()).toContain('网关程序版本过低')
    expect(w.find('[data-testid="gw-push-btn"]').attributes('disabled')).toBeDefined(); w.unmount()
    api.configPush = async () => ST({ configd_alive: false })
    w = mount(GatewayPush, { props: { gatewayId: 'gw-sim-03' } }); await flushPromises()
    expect(w.find('[data-testid="gw-push-blocked"]').text()).toContain('configd 未运行'); w.unmount()
    api.configPush = async () => ST(); api.gateway = async () => ({ ...GW0, config_source: 'yaml' })
    w = mount(GatewayPush, { props: { gatewayId: 'gw-sim-03' } }); await flushPromises()
    expect(w.find('[data-testid="gw-push-blocked"]').text()).toContain('YAML'); w.unmount()
    api.gateway = async () => GW0; me.value = { role: 'agent_admin', caps: RW }
    w = mount(GatewayPush, { props: { gatewayId: 'gw-sim-03' } }); await flushPromises()
    expect(w.text()).toContain('第一次下发要由平台'); expect(w.find('[data-testid="gw-push-btn"]').attributes('disabled')).toBeUndefined(); w.unmount(); me.value = { role: 'platform_admin', caps: RW }
    api.configPush = async () => { throw new ApiError(404, '配置下发未开启', 'not_found') }
    w = mount(GatewayPush, { props: { gatewayId: 'gw-sim-03' } }); await flushPromises()
    expect(w.find('[data-testid="gw-push-off"]').exists()).toBe(true)
    expect(w.find('[data-testid="gw-push-btn"]').exists()).toBe(false); w.unmount()
    api.configPush = async () => { throw new ApiError(403, 'forbidden', 'forbidden') }
    w = mount(GatewayPush, { props: { gatewayId: 'gw-sim-03' } }); await flushPromises()
    expect(w.find('[data-testid="gw-push"]').exists()).toBe(false); w.unmount()
  })

  test('只读网关能力：不出下发 / 回滚 / 切换来源（Codex 必修）', async () => {
    me.value = { role: 'platform_admin', caps: RO }
    api.configPush = async () => ST({ pushes: [P({ seq: 2 })] })
    const w = mount(GatewayPush, { props: { gatewayId: 'gw-sim-03' } }); await flushPromises()
    expect(w.find('[data-testid="gw-push-versions"]').exists()).toBe(true)
    for (const id of ['gw-push-actions', 'gw-push-btn', 'gw-rollback-btn', 'gw-src-btn']) expect(w.find(`[data-testid="${id}"]`).exists()).toBe(false)
    w.unmount()
  })

  test('服务商有写能力：能下发，但看不到切换来源', async () => {
    me.value = { role: 'agent_admin', caps: RW }
    api.configPush = async () => ST()
    const w = mount(GatewayPush, { props: { gatewayId: 'gw-sim-03' } }); await flushPromises()
    expect(w.find('[data-testid="gw-push-btn"]').exists()).toBe(true); expect(w.find('[data-testid="gw-src-btn"]').exists()).toBe(false); w.unmount()
  })

  test('平台管理员切换为平台管理：输网关编号确认，请求带 config_source=db', async () => {
    const calls = []
    api.gateway = async () => ({ ...GW0, config_source: 'yaml' })
    api.configPush = async () => ST()
    api.setConfigSource = async (...a) => { calls.push(a); return { ...GW0 } }
    const w = mount(GatewayPush, { props: { gatewayId: 'gw-sim-03' }, attachTo: body() }); await flushPromises()
    expect(w.find('[data-testid="gw-push-blocked"]').text()).toContain('切换为平台管理')
    const b = w.find('[data-testid="gw-src-btn"]'); expect(b.text()).toContain('切换为平台管理')
    await b.trigger('click'); await flushPromises()
    const inp = body().querySelector('#confirm-input'); inp.value = 'gw-sim-03'; inp.dispatchEvent(new Event('input')); await flushPromises()
    body().querySelector('[data-testid="confirm-ok"]').click(); await flushPromises()
    expect(calls).toEqual([['gw-sim-03', 'db', 'gw-sim-03']])
    w.unmount()
  })

  test('canPlatformWrite：登记 / 开通包 / 启停要平台管理员 + 网关 rw', () => {
    me.value = { role: 'platform_admin', caps: RW }; expect(canPlatformWrite('gateways')).toBe(true)
    me.value = { role: 'platform_admin', caps: RO }; expect(canPlatformWrite('gateways')).toBe(false)
    me.value = { role: 'agent_admin', caps: RW }; expect(canPlatformWrite('gateways')).toBe(false)
  })

  test('下发要输入网关编号才能确认，请求带 confirm', async () => {
    const calls = []
    api.configPush = async () => ST()
    api.pushConfig = async (...a) => { calls.push(a); return P({ status: 'queued' }) }
    const w = mount(GatewayPush, { props: { gatewayId: 'gw-sim-03' }, attachTo: body() })
    await flushPromises()
    await w.find('[data-testid="gw-push-btn"]').trigger('click'); await flushPromises()
    const ok = body().querySelector('[data-testid="confirm-ok"]')
    expect(ok.disabled).toBe(true)
    const inp = body().querySelector('#confirm-input'); inp.value = 'gw-sim-03'; inp.dispatchEvent(new Event('input')); await flushPromises()
    expect(ok.disabled).toBe(false)
    ok.click(); await flushPromises()
    expect(calls).toEqual([['gw-sim-03', 'gw-sim-03']])
    w.unmount()
  })
})

const GW = (o) => ({ id: 'gw-sim-03', name: '模拟网关 3', lifecycle: 'active', lifecycle_name: '已开通', config_source: 'db', project: { id: 1, code: 's', name: '站' },
  asset: null, created_at: '2026-11-16T01:00:00Z', credentials: [{ id: 2, issued_at: '2026-11-16T02:00:00Z', issued_by: 'admin', revoked_at: null },
    { id: 1, issued_at: '2026-11-16T01:00:00Z', issued_by: 'admin', revoked_at: '2026-11-16T02:00:00Z' }], mqtt_db_auth: true, ...o })

describe('GatewayCreds', () => {
  test('平台管理员：状态、签发历史、重置按钮；MQTT_DB_AUTH 关 → 置灰说明', async () => {
    me.value = { role: 'platform_admin', caps: RW }
    api.gateway = async () => GW()
    let w = mount(GatewayCreds, { props: { gatewayId: 'gw-sim-03' } }); await flushPromises()
    expect(w.find('[data-testid="gw-cred-state"]').text()).toContain('已签发')
    expect(w.findAll('[data-testid="gw-cred-history"] li').length).toBe(2)
    expect(w.find('[data-testid="gw-cred-btn"]').text()).toContain('重置')
    expect(w.find('[data-testid="gw-cred-btn"]').attributes('disabled')).toBeUndefined(); w.unmount()
    api.gateway = async () => GW({ mqtt_db_auth: false, credentials: [] })
    w = mount(GatewayCreds, { props: { gatewayId: 'gw-sim-03' } }); await flushPromises()
    expect(w.find('[data-testid="gw-cred-blocked"]').text()).toContain('MQTT_DB_AUTH=0')
    expect(w.find('[data-testid="gw-cred-btn"]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-testid="gw-disable-btn"]').attributes('disabled')).toBeDefined(); w.unmount()
  })

  test('后端没给凭据（客户侧）→ 整块不出；非平台管理员无操作按钮', async () => {
    me.value = { role: 'agent_admin', caps: RW }
    api.gateway = async () => GW({ credentials: undefined })
    let w = mount(GatewayCreds, { props: { gatewayId: 'gw-sim-03' } }); await flushPromises()
    expect(w.find('[data-testid="gw-creds"]').exists()).toBe(false); w.unmount()
    api.gateway = async () => GW()
    w = mount(GatewayCreds, { props: { gatewayId: 'gw-sim-03' } }); await flushPromises()
    expect(w.find('[data-testid="gw-creds"]').exists()).toBe(true)
    expect(w.find('[data-testid="gw-cred-btn"]').exists()).toBe(false); w.unmount()
  })

  test('平台管理员但网关只读：不出开通包 / 启停按钮（Codex 必修）', async () => {
    me.value = { role: 'platform_admin', caps: RO }
    api.gateway = async () => GW()
    const w = mount(GatewayCreds, { props: { gatewayId: 'gw-sim-03' } }); await flushPromises()
    expect(w.find('[data-testid="gw-cred-state"]').exists()).toBe(true)
    for (const id of ['gw-cred-btn', 'gw-disable-btn', 'gw-enable-btn', 'gw-cred-blocked']) expect(w.find(`[data-testid="${id}"]`).exists()).toBe(false)
    w.unmount()
  })

  test('生成开通包：下载 zip 后弹窗提醒明文只此一次', async () => {
    me.value = { role: 'platform_admin', caps: RW }
    api.gateway = async () => GW({ credentials: [] , lifecycle: 'pending', lifecycle_name: '已登记未开通' })
    const calls = []
    api.gatewayCredentials = async (...a) => { calls.push(a); return { blob: new Blob(['x']), filename: 'newco-gw-sim-03-provision.zip', action: 'issued', brokerSync: 'ok' } }
    URL.createObjectURL = () => 'blob:x'; URL.revokeObjectURL = () => {}
    const w = mount(GatewayCreds, { props: { gatewayId: 'gw-sim-03' }, attachTo: body() }); await flushPromises()
    await w.find('[data-testid="gw-cred-btn"]').trigger('click'); await flushPromises()
    const inp = body().querySelector('#confirm-input'); inp.value = 'gw-sim-03'; inp.dispatchEvent(new Event('input')); await flushPromises()
    body().querySelector('[data-testid="confirm-ok"]').click(); await flushPromises()
    expect(calls).toEqual([['gw-sim-03', 'gw-sim-03']])
    expect(body().querySelector('[data-testid="gw-cred-done"]').textContent).toContain('只出现这一次')
    w.unmount()
  })
})

describe('GatewayCreds 抽屉里的确认框（和开通包页共用一份）', () => {
  const q = (id) => body().querySelector(`[data-testid="${id}"]`)
  const type = async (v) => { const i = body().querySelector('#confirm-input'); i.value = v; i.dispatchEvent(new Event('input')); await flushPromises() }
  const ok = async () => { await type('gw-sim-03'); q('confirm-ok').click(); await flushPromises() }
  async function open(o = {}) {
    api.gateway = vi.fn(async () => GW(o)); URL.createObjectURL = () => 'blob:x'; URL.revokeObjectURL = () => {}
    for (const k of ['gatewayCredentials', 'revokeGatewayCredentials', 'disableGateway', 'enableGateway']) api[k] = vi.fn(async () => (k === 'gatewayCredentials' ? { blob: new Blob(['x']), filename: 'p.zip', action: 'reset', brokerSync: 'ok' } : {}))
    const w = mount(GatewayCreds, { props: { gatewayId: 'gw-sim-03' }, attachTo: body() }); await flushPromises(); return w
  }
  test.each([['重置', 'gw-cred-btn', {}, 'gatewayCredentials', '旧密码会被吊销'], ['停用', 'gw-disable-btn', {}, 'disableGateway', '停用网关'], ['启用', 'gw-enable-btn', { lifecycle: 'disabled' }, 'enableGateway', '启用网关']])(
    '%s：走自己的接口，别的不动；成功后框关掉、重读、通知抽屉', async (_, btn, o, fn, text) => {
      const w = await open(o); await w.find(`[data-testid="${btn}"]`).trigger('click'); await flushPromises()
      expect(q('confirm-danger').textContent).toContain(text); await type('gw-sim-0'); expect(q('confirm-ok').disabled).toBe(true); await ok()
      for (const k of ['gatewayCredentials', 'revokeGatewayCredentials', 'disableGateway', 'enableGateway']) expect(api[k].mock.calls, k).toEqual(k === fn ? [['gw-sim-03', 'gw-sim-03']] : [])
      expect(api.gateway).toHaveBeenCalledTimes(2); expect(w.emitted('changed')).toHaveLength(1); expect(w.findComponent(GatewayCredDialogs).props('kind')).toBe(''); w.unmount()
    })
  test('失败：原因留在框里、不重读；关掉换个动作再开，旧原因不在了', async () => {
    const w = await open(); api.disableGateway = vi.fn(async () => { throw new ApiError(409, '网关状态变了', 'state_changed') })
    await w.find('[data-testid="gw-disable-btn"]').trigger('click'); await flushPromises(); await ok()
    expect(q('confirm-danger').textContent).toContain('网关状态变了'); expect(api.gateway).toHaveBeenCalledTimes(1); expect(w.emitted('changed')).toBeUndefined()
    const d = w.findComponent(GatewayCredDialogs); d.vm.$emit('update:kind', ''); await flushPromises(); expect(d.props('kind')).toBe('')
    await w.find('[data-testid="gw-cred-btn"]').trigger('click'); await flushPromises()
    expect(q('confirm-danger').textContent).toContain('重置账号'); expect(q('confirm-danger').textContent).not.toContain('网关状态变了'); w.unmount()
  })
  test('重置成功但没写到 broker：下载提醒里说清楚', async () => {
    const w = await open(); api.gatewayCredentials = vi.fn(async () => ({ blob: new Blob(['x']), filename: 'p.zip', action: 'reset', brokerSync: 'failed' }))
    await w.find('[data-testid="gw-cred-btn"]').trigger('click'); await flushPromises(); await ok()
    expect(q('gw-cred-done').textContent).toContain('还没写到 broker'); w.unmount()
  })
})

describe('RegisterGatewayDialog', () => {
  // 项目下拉自己取（P1-08：只列已签合同 / 已交付，见 p108-project-stage.vitest.js）
  beforeEach(() => { api.projects = async () => ({ items: [{ id: 3, name: '2 号站', code: 'st-2', stage: 'signed' }], total: 1 }) })
  // P1-10：主路径不选网关资产，平台生成编号；成功后对话框不关，显示 display_code（大写）供贴标，点「完成」才通知列表
  test('主路径：不拉网关资产、不带 asset_id；成功后显示接口给的大写编号，点「完成」才 emit created', async () => {
    api.assets = vi.fn(async () => ({ items: [] }))
    const calls = []
    api.registerGateway = async (b) => { calls.push(b); return { id: 'kd-gw-7k3m9q', display_code: 'KD-GW-7K3M9Q', name: '1 号网关' } }
    const w = mount(RegisterGatewayDialog, { props: { open: false }, attachTo: body() })
    await w.setProps({ open: true }); await flushPromises()
    expect(api.assets).not.toHaveBeenCalled()
    expect(body().querySelector('[data-testid="gw-reg-asset"]')).toBe(null)
    const st = w.vm.$.setupState
    st.f.station_id = '3'; st.f.name = ' 1 号网关 '; await flushPromises()
    body().querySelector('[data-testid="gw-reg-ok"]').click(); await flushPromises()
    expect(calls).toEqual([{ station_id: 3, name: '1 号网关', config_source: 'yaml' }])
    expect(body().querySelector('[data-testid="gw-reg-src-db"]')).toBe(null)          // 表单已换成成功面板
    expect(body().querySelector('[data-testid="gw-reg-code"]').textContent).toBe('KD-GW-7K3M9Q')
    expect(w.emitted('created')).toBeUndefined()
    body().querySelector('[data-testid="gw-reg-finish"]').click(); await flushPromises()
    expect(w.emitted('created')[0][0].id).toBe('kd-gw-7k3m9q'); expect(w.emitted('update:open').at(-1)).toEqual([false])
    w.unmount()
  })
  test('登记请求在路上时关不掉（右上角 / 取消 / Esc 都不行）；晚到的成功照样显示编号，点「完成」才 emit created', async () => {
    let ok
    api.registerGateway = () => new Promise((r) => { ok = r })
    const w = mount(RegisterGatewayDialog, { props: { open: false }, attachTo: body() })
    await w.setProps({ open: true }); await flushPromises()
    Object.assign(w.vm.$.setupState.f, { station_id: '3', name: 'A' }); await flushPromises()
    body().querySelector('[data-testid="gw-reg-ok"]').click(); await flushPromises()
    expect(body().querySelector('[data-testid="gw-reg-cancel"]').disabled).toBe(true)
    body().querySelector('[data-slot="dialog-close"]').click(); await flushPromises()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })); await flushPromises()
    w.vm.$.setupState.close(); await flushPromises()
    expect(w.emitted('update:open')).toBeUndefined()
    ok({ id: 'kd-gw-late01', display_code: 'KD-GW-LATE01', name: 'A' }); await flushPromises()
    expect(body().querySelector('[data-testid="gw-reg-code"]').textContent).toBe('KD-GW-LATE01')
    expect(w.emitted('created')).toBeUndefined()
    body().querySelector('[data-testid="gw-reg-finish"]').click(); await flushPromises()
    expect(w.emitted('created')[0][0].id).toBe('kd-gw-late01'); expect(w.emitted('update:open').at(-1)).toEqual([false])
    w.unmount()
  })
  test('编号前端不自己拼：接口没给 display_code（老接口）就原样显示 id', async () => {
    api.registerGateway = async () => ({ id: 'gw-abc123', name: 'A' })
    const w = mount(RegisterGatewayDialog, { props: { open: false }, attachTo: body() })
    await w.setProps({ open: true }); await flushPromises()
    Object.assign(w.vm.$.setupState.f, { station_id: '3', name: 'A' }); await flushPromises()
    body().querySelector('[data-testid="gw-reg-ok"]').click(); await flushPromises()
    expect(body().querySelector('[data-testid="gw-reg-code"]').textContent).toBe('gw-abc123')
    w.unmount()
  })
  test('次要入口「从已有网关资产登记」：才拉在库 / 已分配的网关资产，要选一台，提交带 asset_id', async () => {
    api.assets = vi.fn(async (p) => { expect(p.category).toBe('edge_gateway'); return { items: p.status === 'in_stock' ? [{ id: 5, asset_code: 'KD-GW-1', sn: 'RPI-1', status: 'in_stock' }] : [] } })
    const calls = []
    api.registerGateway = async (b) => { calls.push(b); return { id: 'kd-gw-1', display_code: 'KD-GW-1' } }
    const w = mount(RegisterGatewayDialog, { props: { open: false }, attachTo: body() })
    await w.setProps({ open: true }); await flushPromises()
    const st = w.vm.$.setupState
    st.f.station_id = '3'; st.f.name = 'A'
    body().querySelector('[data-testid="gw-reg-toggle-asset"]').click(); await flushPromises()
    expect(api.assets.mock.calls.map((c) => c[0].status).sort()).toEqual(['allocated', 'in_stock'])
    expect(st.assetOpts.map((o) => o.label)).toEqual(['KD-GW-1'])
    expect(body().querySelector('[data-testid="gw-reg-ok"]').disabled).toBe(true)      // 走这条路就要选资产
    st.f.asset_id = '5'; await flushPromises()
    body().querySelector('[data-testid="gw-reg-ok"]').click(); await flushPromises()
    expect(calls).toEqual([{ station_id: 3, asset_id: 5, name: 'A', config_source: 'yaml' }])
    w.unmount()
  })
  test('项目 / 网关资产加载失败分别提示；切次要入口不把「项目加载失败」清掉', async () => {
    api.projects = async () => { throw new Error('boom') }
    api.assets = async () => { throw new Error('nope') }
    const w = mount(RegisterGatewayDialog, { props: { open: false }, attachTo: body() })
    await w.setProps({ open: true }); await flushPromises()
    expect(body().querySelector('[data-testid="gw-reg-err"]').textContent).toContain('项目加载失败')
    body().querySelector('[data-testid="gw-reg-toggle-asset"]').click(); await flushPromises()
    const t = body().querySelector('[data-testid="gw-reg-err"]').textContent
    expect(t).toContain('项目加载失败'); expect(t).toContain('网关资产加载失败')
    body().querySelector('[data-testid="gw-reg-toggle-asset"]').click(); await flushPromises()
    expect(body().querySelector('[data-testid="gw-reg-err"]').textContent).not.toContain('网关资产加载失败')
    w.unmount()
  })
  test('CONFIG_PUSH 开：默认平台管理（db），可改选本机 YAML', async () => {
    const calls = []
    api.registerGateway = async (b) => { calls.push(b); return { id: 'kd-gw-abc123', display_code: 'KD-GW-ABC123' } }
    const w = mount(RegisterGatewayDialog, { props: { open: false, configPush: true }, attachTo: body() })
    await w.setProps({ open: true }); await flushPromises()
    let st = w.vm.$.setupState
    expect(st.f.config_source).toBe('db')
    st.f.station_id = '3'; st.f.name = 'A'; await flushPromises()
    body().querySelector('[data-testid="gw-reg-ok"]').click(); await flushPromises()
    await w.setProps({ open: false }); await w.setProps({ open: true }); await flushPromises(); st = w.vm.$.setupState
    Object.assign(st.f, { station_id: '3', name: 'A', config_source: 'yaml' }); await flushPromises()
    body().querySelector('[data-testid="gw-reg-ok"]').click(); await flushPromises()
    expect(calls.map((c) => c.config_source)).toEqual(['db', 'yaml'])
    w.unmount()
  })
})

// 抽屉顶部徽标和「数据」行按上报口径说：从未上报 = 接入中（还没有数据），不出现「离线」（s47）
describe('GatewayPanel 数据口径', async () => {
  const GatewayPanel = (await import('../src/admin/components/drawer/GatewayPanel.vue')).default
  const G = (status) => ({ id: 'gw-2r3twq', name: '1号网关', status, last_seen_at: null, devices: 3, project: { id: 9, name: '演示' }, tenant_name: 't' })
  const stubs = { GatewayPush: true, GatewayCreds: true, GatewayRejects: true, RouterLink: { template: '<a><slot /></a>' } }
  for (const [st, badge, row] of [['pending', '接入中', '接入中（还没有数据）'], ['online', '数据正常', '正常'], ['offline', '数据中断', '中断']]) {
    test(st, async () => {
      const w = mount(GatewayPanel, { props: { gateway: G(st), now: Date.now() }, global: { stubs }, attachTo: body() })
      await flushPromises()
      expect(body().querySelector('[data-testid="drawer-data"]').textContent).toBe(row)
      expect(body().textContent).toContain(badge)
      expect(body().textContent).not.toContain('在线状态')
      if (st === 'pending') expect(body().textContent).not.toContain('离线')
      if (st === 'offline') expect(body().textContent).toContain('30 天内无上报')   // 批次只留 30 天：离线的不说「从未上报」
      w.unmount()
    })
  }
})
