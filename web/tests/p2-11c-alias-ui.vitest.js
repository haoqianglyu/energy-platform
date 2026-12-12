// P2-11c 设备配置页签的「别名」：开关、学习标记、加 / 删、只读、晚到响应（真挂载，只 mock 接口）
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { createRouter, createMemoryHistory } from 'vue-router'

const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => {
  const m = await orig()
  const fw = (k) => (...a) => api[k](...a)
  return { ...m, api: { ...m.api, ...Object.fromEntries(['gateways', 'gatewayConfig', 'configDevices', 'gatewayConfigs', 'deviceAliases', 'addDeviceAlias', 'deleteDeviceAlias'].map((k) => [k, fw(k)])) } }
})
import { ApiError } from '../src/admin/api.js'
import { me } from '../src/admin/me.js'
import DeviceConfigTab from '../src/admin/components/DeviceConfigTab.vue'

const settle = async () => { for (let i = 0; i < 6; i++) { await flushPromises(); await nextTick() } }
const defer = () => { let res; const p = new Promise((r) => (res = r)); return { p, res } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
const $$ = (s) => [...document.body.querySelectorAll(`[data-testid="${s}"]`)]
const mounted = []
async function mountTab() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/'); await router.isReady()
  const w = mount(DeviceConfigTab, { props: { project: { id: 7 } }, attachTo: document.body, global: { plugins: [router] } }); mounted.push(w)
  await settle(); return w
}
const DEVS = [{ id: 101, code: 'meter-c2', name: '2 号机电表', status: 'active', managed_by: 'db', conn: {} }, { id: 102, code: 'pump-01', name: '1 号泵', status: 'active', managed_by: 'yaml', conn: {} }]
const LIST = { 101: [{ id: 1, alias: '2号电表', source: 'manual' }, { id: 2, alias: '东边那块表', source: 'learned' }], 102: [{ id: 3, alias: '一号泵', source: 'manual' }] }
const meOf = (access = 'rw', features = { ai_chat: true }) => ({ caps: { devices: { scope: 'platform', access } }, features })
let anim
beforeEach(() => {
  anim = Element.prototype.animate; Element.prototype.animate = undefined; me.value = meOf()
  Object.assign(api, { gateways: async () => ({ items: [{ id: 'gw-1', name: '网关 1' }] }),
    gatewayConfig: async (g) => ({ gateway: g, config_source: 'db', buses: [], draft: { ok: true, errors: [], cfg_version: 'v1' }, latest: { id: 1, seq: 1, cfg_version: 'v1' } }),
    configDevices: async () => ({ items: DEVS, page: 1, page_size: 10, total: 2 }), gatewayConfigs: async () => ({ items: [], page: 1, page_size: 5, total: 0 }),
    deviceAliases: vi.fn(async (sid, did) => ({ device_id: did, items: LIST[did].map((x) => ({ ...x })) })),
    addDeviceAlias: vi.fn(async (sid, did, alias) => ({ id: 9, alias, source: 'manual' })), deleteDeviceAlias: vi.fn(async () => ({})) })
})
afterEach(() => { Element.prototype.animate = anim; mounted.splice(0).forEach((w) => w.unmount()); document.body.innerHTML = '' })
const typeAlias = async (v) => { const e = $('alias-input'); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); await settle() }
const submit = async () => { $('alias-input').closest('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); await settle() }

describe('设备别名', () => {
  test('AI_CHAT 没开（features.ai_chat 缺）：没有别名按钮', async () => {
    me.value = meOf('rw', { project_device_config: true }); await mountTab()
    expect($$('alias-device')).toHaveLength(0); expect($$('card-alias')).toHaveLength(0)
  })
  test('每台设备（含 YAML 管理的）都有别名按钮；学来的标「学习」', async () => {
    await mountTab()
    expect($$('alias-device')).toHaveLength(2); expect($$('card-alias')).toHaveLength(2)
    $$('alias-device')[0].click(); await settle()
    expect(api.deviceAliases).toHaveBeenCalledWith(7, 101)
    expect($('alias-dialog').textContent).toContain('别名 · meter-c2')
    const rows = $$('alias-item'); expect(rows).toHaveLength(2)
    expect(rows[1].textContent).toContain('学习'); expect(rows[0].textContent).not.toContain('学习')
  })
  test('添加（Enter 提交）、本地查重、409 重名、删除都带对的 id', async () => {
    await mountTab(); $$('alias-device')[0].click(); await settle()
    await typeAlias('  2号电表　'); await submit()   // 全角空格也去掉，本地就判重名
    expect(api.addDeviceAlias).not.toHaveBeenCalled(); expect($('alias-error').textContent).toContain('已有别名「2号电表」')
    await typeAlias('1号冷机'); await submit()
    expect(api.addDeviceAlias).toHaveBeenCalledWith(7, 101, '1号冷机'); expect($$('alias-item')).toHaveLength(3); expect($('alias-input').value).toBe('')
    api.addDeviceAlias.mockRejectedValueOnce(new ApiError(409, 'conflict', 'already_exists'))
    await typeAlias('西边那台'); await submit()
    expect($('alias-error').textContent).toContain('已有同名的别名')
    $$('alias-delete')[1].click(); await settle()
    expect(api.deleteDeviceAlias).toHaveBeenCalledWith(7, 101, 2); expect($$('alias-item').map((e) => e.textContent)).not.toContain('东边那块表学习')
    expect($$('alias-item')).toHaveLength(2)
  })
  test('只读账号：能看列表，没有添加 / 删除', async () => {
    me.value = meOf('ro'); await mountTab()
    $$('card-alias')[1].click(); await settle()
    expect($$('alias-item')).toHaveLength(1); expect($('alias-input')).toBeFalsy(); expect($('alias-add')).toBeFalsy(); expect($$('alias-delete')).toHaveLength(0)
  })
  test('换设备：上一台的晚到列表不写进下一台', async () => {
    const slow = defer()
    api.deviceAliases.mockImplementationOnce(() => slow.p)
    await mountTab()
    $$('alias-device')[0].click(); await settle(); expect($('alias-loading')).toBeTruthy()
    $$('alias-device')[1].click(); await settle()
    slow.res({ device_id: 101, items: LIST[101] }); await settle()
    expect($('alias-dialog').textContent).toContain('pump-01'); expect($$('alias-item').map((e) => e.textContent.trim())).toEqual(['一号泵'])
  })
  test('加 / 删在途时切走再回到同一台：写完后重读这台的列表（Codex r1）', async () => {
    const slow = defer(), server = LIST[101].map((x) => ({ ...x }))
    api.deviceAliases.mockImplementation(async (sid, did) => ({ device_id: did, items: (did === 101 ? server : LIST[did]).map((x) => ({ ...x })) }))
    api.addDeviceAlias.mockImplementationOnce(() => slow.p)
    await mountTab(); $$('alias-device')[0].click(); await settle()
    await typeAlias('1号冷机'); await submit()
    $$('alias-device')[1].click(); await settle(); $$('alias-device')[0].click(); await settle()   // 回到同一台：读到的是写之前的列表
    expect($$('alias-item')).toHaveLength(2)
    server.push({ id: 9, alias: '1号冷机', source: 'manual' }); slow.res({ id: 9, alias: '1号冷机', source: 'manual' }); await settle()
    expect($$('alias-item').map((e) => e.textContent.trim())).toContain('1号冷机')
    expect(api.deviceAliases).toHaveBeenLastCalledWith(7, 101)
  })
  test('删除回 404（别人已删）：从列表拿掉并说明', async () => {
    api.deleteDeviceAlias.mockRejectedValueOnce(new ApiError(404, '这台设备没有这个别名', 'not_found'))
    await mountTab(); $$('alias-device')[0].click(); await settle()
    $$('alias-delete')[0].click(); await settle()
    expect($$('alias-item')).toHaveLength(1); expect($('alias-error').textContent).toContain('已不存在')
  })
  test('删除回 404 但不是「没有这个别名」（AI 问询关了等）：不当成已删，重读（Codex r2）', async () => {
    api.deleteDeviceAlias.mockRejectedValueOnce(new ApiError(404, 'AI 问询未开启', 'not_found'))
    await mountTab(); $$('alias-device')[0].click(); await settle(); const before = api.deviceAliases.mock.calls.length
    $$('alias-delete')[0].click(); await settle()
    expect($$('alias-item')).toHaveLength(2); expect($('alias-error').textContent).toContain('没成功')
    expect(api.deviceAliases.mock.calls.length).toBe(before + 1)
  })
  test('旧的添加晚到失败：重读列表、留住正在写的草稿，并说明那次没成功（Codex r2）', async () => {
    const slow = defer()
    api.addDeviceAlias.mockImplementationOnce(() => slow.p)
    await mountTab(); $$('alias-device')[0].click(); await settle()
    await typeAlias('1号冷机'); await submit()
    $$('alias-device')[1].click(); await settle(); $$('alias-device')[0].click(); await settle()
    await typeAlias('西边那台')
    slow.res(Promise.reject(new ApiError(409, 'conflict', 'limit_reached'))); await settle()
    expect($('alias-input').value).toBe('西边那台'); expect($('alias-error').textContent).toContain('刚才添加「1号冷机」没成功')
  })
  test('输入框不按 UTF-16 截断（Codex r2）', async () => {
    await mountTab(); $$('alias-device')[0].click(); await settle()
    expect($('alias-input').getAttribute('maxlength')).toBeNull()
    await typeAlias('😀'.repeat(40)); await submit()
    expect(api.addDeviceAlias).toHaveBeenCalledWith(7, 101, '😀'.repeat(40))
  })
  test('添加途中改了输入框：成功后不清掉新写的（Codex r3）', async () => {
    const slow = defer()
    api.addDeviceAlias.mockImplementationOnce(() => slow.p)
    await mountTab(); $$('alias-device')[0].click(); await settle()
    await typeAlias('甲'); await submit(); await typeAlias('乙')
    slow.res({ id: 9, alias: '甲', source: 'manual' }); await settle()
    expect($('alias-input').value).toBe('乙'); expect($$('alias-item').map((e) => e.textContent.trim())).toContain('甲')
  })
  test('重读途中又加了一条：旧快照不盖掉新加的（Codex r3）', async () => {
    const oldAdd = defer(), oldList = defer(), server = LIST[101].map((x) => ({ ...x }))
    api.deviceAliases.mockImplementation(async (sid, did) => ({ device_id: did, items: (did === 101 ? server : LIST[did]).map((x) => ({ ...x })) }))
    api.addDeviceAlias.mockImplementationOnce(() => oldAdd.p)
    await mountTab(); $$('alias-device')[0].click(); await settle()
    await typeAlias('甲'); await submit()
    $$('alias-device')[1].click(); await settle(); $$('alias-device')[0].click(); await settle()
    api.deviceAliases.mockImplementationOnce(() => oldList.p)   // 旧写完成后触发的重读：先卡住
    server.push({ id: 9, alias: '甲', source: 'manual' }); oldAdd.res({ id: 9, alias: '甲', source: 'manual' }); await settle()
    api.addDeviceAlias.mockImplementationOnce(async (sid, did, alias) => { const a = { id: 10, alias, source: 'manual' }; server.push(a); return a })
    await typeAlias('乙'); await submit()
    oldList.res({ device_id: 101, items: LIST[101].map((x) => ({ ...x })) }); await settle()   // 旧快照（没有甲、乙）晚到
    const names = $$('alias-item').map((e) => e.textContent.trim())
    expect(names).toContain('甲'); expect(names).toContain('乙')
  })
})
