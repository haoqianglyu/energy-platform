import test from 'node:test'
import assert from 'node:assert/strict'
import { canSeeDevcfg, diffConfigs, buildOverrides } from '../src/admin/devcfg.js'
import { devcfgApi } from '../src/api/mockDevcfg.js'
import { assetRows } from '../src/api/mockAssets.js'
import { fixtureMe } from './admin-me-fixtures.mjs'

const plat = fixtureMe('platform_admin'); plat.caps.devices = { access: 'rw', scope: 'platform' }
const AG = [{ id: 2, name: '甲' }, { id: 6, name: '乙' }]
const ctx = { agents: AG, visible: () => [11, 21], agentOf: (sid) => (sid === 21 ? 2 : 1), gwsOf: (sid) => (sid === 21 ? [{ id: 'gw-a' }] : [{ id: 'gw-yaml' }]) }
const call = (m, p, body, who = plat) => { const u = new URL(p, 'http://x'); return devcfgApi(m, u.pathname, u.searchParams, body, who, ctx) }

test('客户侧看不到设备配置', () => {
  assert.equal(canSeeDevcfg(fixtureMe('tenant_admin')), false)
  assert.equal(canSeeDevcfg(plat), true)
  assert.equal(canSeeDevcfg({ ...plat, features: { project_device_config: false } }), false)   // 开关关时隐藏页签
  assert.equal(canSeeDevcfg({ ...plat, features: { project_device_config: true } }), true)
  assert.equal(call('GET', '/admin/projects/21/config-devices', null, fixtureMe('tenant_admin')).status, 403)
})

test('两版差异按 id 定位，换顺序不算变化', () => {
  const a = { devices: [{ id: 'm1', unit_id: 1 }, { id: 'm2', unit_id: 2 }] }, b = { devices: [{ id: 'm2', unit_id: 2 }, { id: 'm1', unit_id: 4 }, { id: 'm3', unit_id: 3 }] }
  assert.deepEqual(diffConfigs(a, b).map((r) => [r.path, r.kind]), [['devices[m1].unit_id', 'changed'], ['devices[m3].id', 'added'], ['devices[m3].unit_id', 'added']])
  assert.deepEqual(diffConfigs(a, a), [])
})

test('覆盖只存差异', () => {
  assert.deepEqual(buildOverrides({ ct_ratio: '60', byte_order: '', points: { p: { scale: '1', interval_s: '', disabled: false }, q: { scale: '0.1', interval_s: '', disabled: true } } }, [{ key: 'p', scale: 1 }, { key: 'q' }]),
    { params: { ct_ratio: 60 }, points: { q: { scale: 0.1, disabled: true } } })
})

test('改 CT → 提交 → 新版本；A→B→A 哈希一致；保留字段当场 422；YAML 只读', () => {
  const d = call('GET', '/admin/projects/21/config-devices?status=active').json.items[0]
  assert.equal(call('POST', '/admin/gateways/gw-a/configs', {}).json.created, false)
  assert.equal(call('PATCH', `/admin/config-devices/${d.id}`, { overrides: { params: { ct_ratio: 60 } } }).status, 200)
  const v2 = call('POST', '/admin/gateways/gw-a/configs', { note: 'CT' }).json
  assert.equal(v2.seq, 2)
  call('PATCH', `/admin/config-devices/${d.id}`, { overrides: d.overrides })
  const v3 = call('POST', '/admin/gateways/gw-a/configs', {}).json
  assert.equal(v3.cfg_version, call('GET', '/admin/gateways/gw-a/configs/1').json.cfg_version)
  assert.equal(call('GET', '/admin/gateways/gw-a/configs').json.items[0].seq, 3)
  const r = call('PATCH', `/admin/config-devices/${d.id}`, { params: { template: 'x' } })
  assert.equal(r.status, 422); assert.match(r.json.detail, /保留字段/)
  assert.equal(call('POST', '/admin/gateways/gw-a/buses', { code: 'x', driver: 'modbus_tcp', params: { driver: 'y' } }).status, 422)
  call('GET', '/admin/projects/11/config-devices')
  assert.equal(call('POST', '/admin/gateways/gw-yaml/configs', {}).json.code, 'yaml_managed')
})

test('配入只认本代理商已分配的', () => {
  const mine = assetRows(AG).find((a) => a.status === 'allocated' && a.agent?.id === 2), other = assetRows(AG).find((a) => a.status === 'allocated' && a.agent?.id !== 2)
  const base = { name: 'x', gateway_id: 'gw-a', bus: 'rs485-a', conn: { unit_id: 77 } }
  assert.equal(call('POST', '/admin/projects/21/config-devices', { ...base, code: 'o1', asset_id: other.id }).json.code, 'asset_unavailable')
  const r = call('POST', '/admin/projects/21/config-devices', { ...base, code: 'n1', asset_id: mine.id })
  assert.ok([201, 422].includes(r.status), JSON.stringify(r.json))   // 型号点表协议不合 modbus 时当场 422
})

test('移出 → 移回：要重新选总线；没提交过版本就移回不用再下发，提交过才提示；地址被占 422', () => {
  const d = call('GET', '/admin/projects/21/config-devices?status=active&gateway_id=gw-a').json.items[0]
  const url = `/admin/config-devices/${d.id}/restore`
  call('POST', '/admin/gateways/gw-a/configs', {})                       // 先把前面用例留下的草稿提交掉
  assert.equal(call('POST', url, { bus: d.bus }).json.code, 'state_changed')   // 在用的不能移回
  assert.equal(call('POST', `/admin/config-devices/${d.id}/remove`, { confirm: d.code }).json.bus, null)
  assert.equal(call('POST', url, {}).status, 422)                        // 移出时总线清掉了，必须重新给
  assert.equal(call('POST', url, { bus: 'no-such' }).status, 422)
  assert.equal(call('POST', url, { bus: d.bus }, fixtureMe('tenant_admin')).status, 403)
  const r = call('POST', url, { bus: d.bus }).json
  assert.deepEqual([r.status, r.bus, r.conn, r.config_pending], ['active', d.bus, d.conn, false])
  assert.equal(r.draft.cfg_version, r.latest.cfg_version)
  // 移出后提交过新版本（网关已经不采它了）再移回 → 还要提交版本并下发
  call('POST', `/admin/config-devices/${d.id}/remove`, { confirm: d.code })
  assert.equal(call('POST', '/admin/gateways/gw-a/configs', {}).json.created, true)
  const taker = call('GET', '/admin/projects/21/config-devices?status=active&gateway_id=gw-a').json.items.find((x) => x.bus === d.bus)
  if (taker) assert.match(call('POST', url, { bus: d.bus, conn: taker.conn }).json.detail, new RegExp(taker.code))
  assert.equal(call('POST', url, { bus: d.bus }).json.config_pending, true)
  assert.equal(call('GET', '/admin/gateways/gw-yaml/device-config').status, 200)
  const y = call('GET', '/admin/projects/11/config-devices?status=retired').json.items[0]
  assert.equal(call('POST', `/admin/config-devices/${y.id}/restore`, { bus: 'rs485-a' }).json.code, 'yaml_managed')
})
