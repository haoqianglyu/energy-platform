import test, { describe } from 'node:test'
import assert from 'node:assert/strict'
import { canSeeDevcfg, diffConfigs, buildOverrides } from '../src/admin/devcfg.js'
import { devcfgApi, devcfgAsset } from '../src/api/mockDevcfg.js'
import { assetRows } from '../src/api/mockAssets.js'
import { modelRows, profileRows } from '../src/api/mockModels.js'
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

test('P1-01 / P1-09 假数据：客户自有设备移出要填原因；移出后设备行上的台账清空、带原硬件；移回时客户设备新建台账、原硬件不可用按型号新建', () => {
  const list = (st) => call('GET', `/admin/projects/21/config-devices?status=${st}&gateway_id=gw-a`).json.items
  // 客户自有（种子里挂在 tcp-1 上的那台）：确认框靠台账详情的 ownership 判断
  const cust = list('active').find((x) => x.bus === 'tcp-1')
  assert.equal(devcfgAsset(cust.asset_id, plat).json.ownership, 'customer')
  assert.equal(devcfgAsset(cust.asset_id, fixtureMe('tenant_admin')), null)
  assert.equal('hw' in cust || 'ownership' in cust, false)                 // 接口的设备对象里没有归属（同后端 DeviceCfgOut）
  const rm = (body) => call('POST', `/admin/config-devices/${cust.id}/remove`, body)
  assert.deepEqual([rm({ confirm: 'x' }).status, rm({ confirm: 'x' }).json.code], [400, 'confirm_required'])
  assert.match(rm({ confirm: cust.code }).json.detail, /要填原因/)
  assert.match(rm({ confirm: cust.code, reason: '  ' }).json.detail, /要填原因/)
  const gone = rm({ confirm: cust.code, reason: '拆除' }).json
  assert.deepEqual([gone.status, gone.bus, gone.asset_id, gone.sn], ['retired', null, null, null])
  assert.equal(devcfgAsset(cust.asset_id, plat).json.status, 'scrapped')
  assert.equal(call('POST', `/admin/config-devices/${cust.id}/restore`, { bus: 'tcp-1', asset_id: 1 }).json.code, 'asset_unavailable')   // 客户设备不能带 asset_id
  // 型号已停用（retired）：客户设备也不能按型号新建，提示不提 asset_id；草稿型号照常（决策 8）
  const cm = modelRows().find((x) => x.id === cust.model_id), cst = cm.status
  let back
  cm.status = 'retired'
  try {
    const off = call('POST', `/admin/config-devices/${cust.id}/restore`, { bus: 'tcp-1' })
    assert.deepEqual([off.status, off.json.code], [409, 'asset_unavailable']); assert.match(off.json.detail, /型号已停用/); assert.doesNotMatch(off.json.detail, /asset_id/)
    cm.status = 'draft'
    back = call('POST', `/admin/config-devices/${cust.id}/restore`, { bus: 'tcp-1' }).json
  } finally { cm.status = cst }
  assert.equal(back.status, 'active'); assert.notEqual(back.asset_id, cust.asset_id); assert.match(back.asset_code, /^AS-C/)
  // 原硬件在维修的那台（种子里已移出、原地址 6）
  const broken = list('retired').find((x) => x.conn.unit_id === 6), url = `/admin/config-devices/${broken.id}/restore`
  assert.deepEqual([broken.asset_code, broken.prev_asset.state, broken.prev_asset.state_name], [null, 'repair', '维修中'])   // 已移出的行带原硬件
  assert.equal(list('active')[0].prev_asset, null)
  const r = call('POST', url, { bus: 'rs485-a', asset_id: broken.prev_asset.id })                  // 硬要装回原台账
  assert.deepEqual([r.status, r.json.code], [409, 'asset_unavailable']); assert.match(r.json.detail, /维修中/)
  assert.equal(call('POST', url, { bus: 'rs485-a', asset_id: 99999 }).status, 404)
  const other = assetRows(AG).find((a) => a.status === 'allocated' && a.agent?.id !== 2)
  assert.match(call('POST', url, { bus: 'rs485-a', asset_id: other.id }).json.detail, /必须是「已分配」给本项目代理商的/)
  // 代理商自己操作时，别的代理商名下的硬件不在他的范围里：和不存在一样是 404（同后端 _restore_asset 按范围判）
  const agent2 = { caps: { devices: { access: 'rw', scope: 'agent' } }, scopes: [{ kind: 'agent', agent: { id: 2 } }] }
  assert.deepEqual([call('POST', url, { bus: 'rs485-a', asset_id: other.id }, agent2).status, call('POST', url, { bus: 'rs485-a', asset_id: other.id }, agent2).json.code], [404, 'not_found'])
  assert.equal(list('retired').some((x) => x.id === broken.id), true)      // 被拒的都没生效
  const auto = call('POST', url, { bus: 'rs485-a' })                       // 不带 asset_id：按型号新建一条台账（P1-09）
  assert.deepEqual([auto.status, auto.json.status, auto.json.prev_asset], [200, 'active', null]); assert.match(auto.json.asset_code, /^AS-P/)
  // 从设备库配入的（台账在 mockAssets 里）：台账详情归 mockAssets 答；移出后硬件被别的设备用掉，旧设备就装不回去了
  const mk = (code, unit, aid) => call('POST', '/admin/projects/21/config-devices', { name: code, code, gateway_id: 'gw-a', bus: 'rs485-a', conn: { unit_id: unit }, asset_id: aid })
  // 本代理商已分配的硬件里挑一台能挂到 Modbus 总线上的（型号点表不是 modbus 的配入本身就 422）
  let mine, d1
  for (const a of assetRows(AG).filter((a) => a.status === 'allocated' && a.agent?.id === 2)) { d1 = mk('lib-1', 91, a.id); if (d1.status === 201) { mine = a; break } }
  assert.ok(mine, '假数据里应该有一台本代理商已分配、点表是 modbus 的硬件')
  assert.equal(devcfgAsset(mine.id, plat, AG), null)
  call('POST', `/admin/config-devices/${d1.json.id}/remove`, { confirm: 'lib-1' })
  assert.equal(mine.status, 'allocated'); assert.equal(devcfgAsset(mine.id, plat, AG), null)
  const pv = (id) => list('retired').find((x) => x.id === id).prev_asset
  assert.deepEqual([pv(d1.json.id).status, pv(d1.json.id).state], ['allocated', 'idle'])
  assert.equal(mk('lib-2', 92, mine.id).status, 201)
  // prev_asset 读设备库里这台硬件现在的状态，不读移出时的快照（Codex 评审建议）
  assert.deepEqual([pv(d1.json.id).status, pv(d1.json.id).state, pv(d1.json.id).state_name], ['installed', 'installed', '已装到别的设备上'])
  const back1 = call('POST', `/admin/config-devices/${d1.json.id}/restore`, { bus: 'rs485-a', asset_id: mine.id })
  assert.deepEqual([back1.status, back1.json.code], [409, 'asset_unavailable']); assert.match(back1.json.detail, /已安装/)
  // 原硬件装到了别的设备上：不自动新建台账（实物可能还在用），要带 asset_id 换一台
  const noAuto = call('POST', `/admin/config-devices/${d1.json.id}/restore`, { bus: 'rs485-a' })
  assert.deepEqual([noAuto.status, noAuto.json.code], [409, 'asset_unavailable']); assert.match(noAuto.json.detail, /已安装.*不自动新建台账.*asset_id/)
  assert.equal(pv(d1.json.id).status, 'installed')                         // 被拒没生效
  // 收回入库同样不自动新建；报修后不带 asset_id 就按型号新建（型号停用时 409）
  const d2 = list('active').find((x) => x.code === 'lib-2')
  assert.equal(call('POST', `/admin/config-devices/${d2.id}/remove`, { confirm: 'lib-2' }).status, 200)   // 硬件回到「已分配」
  const url3 = `/admin/config-devices/${d1.json.id}/restore`
  mine.status = 'in_stock'; mine.agent = null
  assert.deepEqual([pv(d1.json.id).status, pv(d1.json.id).state], ['in_stock', 'idle'])
  assert.match(call('POST', url3, { bus: 'rs485-a' }).json.detail, /在库.*不自动新建台账/)   // 平台管理员：在库 409
  mine.status = 'repair'
  assert.deepEqual([pv(d1.json.id).state, pv(d1.json.id).state_name], ['repair', '维修中'])
  const m3 = modelRows().find((x) => x.id === mine.model.id)
  m3.status = 'retired'
  try {
    const off = call('POST', url3, { bus: 'rs485-a' })
    assert.deepEqual([off.status, off.json.code], [409, 'asset_unavailable']); assert.match(off.json.detail, /型号已停用.*asset_id/)
  } finally { m3.status = 'active' }
  // 代理商看不见原硬件（不在其名下）：带原台账 id 404；不带就一律新建，在库也一样（决策 8）
  mine.status = 'in_stock'
  assert.equal(call('POST', url3, { bus: 'rs485-a', asset_id: mine.id }, agent2).status, 404)
  const auto3 = call('POST', url3, { bus: 'rs485-a' }, agent2)
  assert.equal(auto3.status, 200); assert.match(auto3.json.asset_code, /^AS-P/)
  // 原硬件还能用的那台（种子里已移出、没留地址）：带 asset_id 一律 409
  const fine = list('retired').find((x) => x.id !== broken.id && x.conn.unit_id == null)
  assert.match(call('POST', `/admin/config-devices/${fine.id}/restore`, { bus: 'rs485-a', conn: { unit_id: 44 }, asset_id: other.id }).json.detail, /仍可用/)
  assert.equal(call('POST', `/admin/config-devices/${fine.id}/restore`, { bus: 'rs485-a', conn: { unit_id: 44 } }).json.asset_code.startsWith('AS-'), true)
})

test('P1-09 假数据：配入直接选型号，一步建台账；三种给法只能选一种', () => {
  const mid = call('GET', '/admin/projects/21/config-devices?status=active&gateway_id=gw-a').json.items.find((x) => x.bus === 'rs485-a').model_id
  const add = (body) => call('POST', '/admin/projects/21/config-devices', { name: 'x', gateway_id: 'gw-a', bus: 'rs485-a', ...body })
  const p = add({ code: 'm-p1', conn: { unit_id: 71 }, model: { model_id: mid } })
  assert.equal(p.status, 201); assert.match(p.json.asset_code, /^AS-P/); assert.equal(p.json.sn, p.json.asset_code); assert.equal(p.json.prev_asset, null)
  const c = add({ code: 'm-c1', conn: { unit_id: 72 }, model: { model_id: mid, ownership: 'customer', sn: 'NP-1' } })
  assert.equal(c.status, 201); assert.match(c.json.asset_code, /^AS-C/); assert.equal(c.json.sn, 'NP-1')
  assert.equal(devcfgAsset(c.json.asset_id, plat).json.ownership, 'customer')
  for (const body of [{ model: { model_id: mid }, asset_id: 1 }, { model: { model_id: mid }, customer: { model_id: mid } }, {}]) {
    const r = add({ code: 'm-x', conn: { unit_id: 73 }, ...body })
    assert.deepEqual([r.status, r.json.code], [422, 'validation_failed'])
  }
  assert.equal(add({ code: 'm-x', conn: { unit_id: 73 }, model: { model_id: 999999 } }).status, 422)
})

// 配入时同一总线上的地址冲突（Codex r1 必须修 2、Opus r1 建议 3）：照后端 api_admin_devcfg._addr_conflict —— 地址键按总线驱动取
// （siteconf.ADDR_KEY：modbus_rtu / modbus_tcp → unit_id，lorawan_ug65 → dev_eui，miot_plug → host），只看同网关同总线的在用设备，不分大小写。
// 用单独的项目 31（两台网关），不受上面用例改过的种子影响
describe('配入的同总线地址冲突（假数据，同后端 _addr_conflict）', () => {
  const ctx2 = { ...ctx, visible: () => [11, 21, 31], gwsOf: (sid) => (sid === 31 ? [{ id: 'gw-p1' }, { id: 'gw-p2' }] : ctx.gwsOf(sid)) }
  const flagOff = { ...plat, features: { project_device_config: true } }   // 没有 category_forms：开关关时的既有添加设备流程
  const post = (body, who = flagOff) => { const u = new URL('/admin/projects/31/config-devices', 'http://x'); return devcfgApi('POST', u.pathname, u.searchParams, body, who, ctx2) }
  const midOf = (t) => profileRows().find((p) => p.status === 'published' && (p.content.transport || 'modbus') === t && modelRows().some((m) => m.id === p.model_id && m.status === 'active')).model_id
  let n = 0
  const add = (gateway_id, bus, conn, t = 'modbus') => post({ code: `ac-${++n}`, name: `冲突 ${n}`, gateway_id, bus, conn, model: { model_id: midOf(t) } })
  const st = (r) => [r.status, r.status >= 400 ? r.json.code : 'ok']

  test('Modbus（unit_id）：同网关同总线已有在用设备 → 422 并说出被谁占；不同地址、不同总线、不同网关都能配', () => {
    // 种子：gw-p1 的 rs485-a 上在用 unit_id 1、2；gw-p2 的 rs485-a 上 unit_id 5
    const r = add('gw-p1', 'rs485-a', { unit_id: 1 })
    assert.deepEqual(st(r), [422, 'config_invalid']); assert.match(r.json.detail, /同一总线上 unit_id=1 已被设备 \S+ 占用/)
    assert.deepEqual(st(add('gw-p1', 'rs485-a', { unit_id: 9 })), [201, 'ok'])          // 不同地址
    assert.deepEqual(st(add('gw-p1', 'tcp-1', { unit_id: 1 })), [201, 'ok'])            // 同网关不同总线（modbus_tcp 也按 unit_id）
    assert.deepEqual(st(add('gw-p2', 'rs485-a', { unit_id: 1 })), [201, 'ok'])          // 不同网关同名总线
    assert.deepEqual(st(add('gw-p1', 'tcp-1', { unit_id: 1 })), [422, 'config_invalid']) // 刚配的也算
    assert.deepEqual(st(add('gw-p1', 'rs485-a', { unit_id: 9 })), [422, 'config_invalid'])
  })
  test('已移出的设备不占地址：移出后同地址能再配', () => {
    const a = add('gw-p1', 'rs485-a', { unit_id: 30 }); assert.equal(a.status, 201)
    assert.deepEqual(st(add('gw-p1', 'rs485-a', { unit_id: 30 })), [422, 'config_invalid'])
    const u = new URL(`/admin/config-devices/${a.json.id}/remove`, 'http://x')
    assert.equal(devcfgApi('POST', u.pathname, u.searchParams, { confirm: a.json.code }, flagOff, ctx2).status, 200)
    assert.deepEqual(st(add('gw-p1', 'rs485-a', { unit_id: 30 })), [201, 'ok'])
  })
  test('LoRaWAN（dev_eui）和米家插座（host）：字符串不分大小写', () => {
    assert.deepEqual(st(add('gw-p1', 'lora-1', { dev_eui: '24E124128C147502' }, 'lorawan')), [201, 'ok'])
    const r = add('gw-p1', 'lora-1', { dev_eui: '24e124128c147502' }, 'lorawan')
    assert.deepEqual(st(r), [422, 'config_invalid']); assert.match(r.json.detail, /dev_eui=24e124128c147502/)
    assert.deepEqual(st(add('gw-p1', 'lora-1', { dev_eui: '24e124128c147503' }, 'lorawan')), [201, 'ok'])
    assert.deepEqual(st(add('gw-p2', 'lora-1', { dev_eui: '24e124128c147502' }, 'lorawan')), [201, 'ok'])
    assert.deepEqual(st(add('gw-p1', 'miot-1', { host: 'Plug-1.Local' }, 'miot')), [201, 'ok'])
    assert.match(add('gw-p1', 'miot-1', { host: 'plug-1.local', port: 54321 }, 'miot').json.detail, /host=plug-1\.local/)   // 只比 host，端口不同也算冲突
    assert.deepEqual(st(add('gw-p1', 'miot-1', { host: 'plug-2.local' }, 'miot')), [201, 'ok'])
  })
  test('开关关时的既有添加设备流程照常：不冲突就配入、进列表；冲突的不落库', () => {
    const r = add('gw-p1', 'rs485-a', { unit_id: 40 })
    assert.equal(r.status, 201); assert.equal('form' in r.json, false)
    const u = new URL('/admin/projects/31/config-devices?status=active&page_size=100', 'http://x')
    const codes = () => devcfgApi('GET', u.pathname, u.searchParams, null, flagOff, ctx2).json.items.map((x) => x.code)
    assert.ok(codes().includes(r.json.code))
    const before = codes().length
    assert.deepEqual(st(add('gw-p1', 'rs485-a', { unit_id: 40 })), [422, 'config_invalid']); assert.equal(codes().length, before)
  })
})
