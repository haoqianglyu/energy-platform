// P1-13a / 13b：用电分类接口的 mock 与后端返回形状一致（字段集合对照 docs/api/openapi.json），权限同项目设备配置；写接口的常见校验
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { energyApi, energyTotalsOf } from '../src/api/mockEnergy.js'
import { fixtureMe } from './admin-me-fixtures.mjs'

const spec = JSON.parse(readFileSync(new URL('../../docs/api/openapi.json', import.meta.url), 'utf8'))
const props = (name) => Object.keys(spec.components.schemas[name].properties).sort()
const keys = (o) => Object.keys(o).sort()
const plat = fixtureMe('platform_admin'); plat.caps.devices = { access: 'rw', scope: 'platform' }
const agent = { ...fixtureMe('agent_admin'), caps: { devices: { access: 'rw', scope: 'agent' } } }
// 平台侧但不是平台管理员（后端字典写看角色 require_platform_admin，不看 scope）
const platOther = { ...fixtureMe('platform_admin'), role: 'platform_viewer', caps: { devices: { access: 'rw', scope: 'platform' } } }
const ctx = { visible: () => [21] }
const call = (p, who = plat, m = 'GET', body) => energyApi(m, p, who, ctx, body)

test('字典：形状同 EnergyCategoriesOut，6 个大类按顺序，暖通和动力带预置细分', () => {
  const r = call('/admin/energy-categories')
  assert.equal(r.status, 200)
  assert.deepEqual(keys(r.json), props('EnergyCategoriesOut'))
  assert.deepEqual(r.json.items.map((c) => c.code), ['hvac', 'lighting', 'production', 'power', 'office', 'other'])
  for (const c of r.json.items) { assert.deepEqual(keys(c), props('EnergyCategoryOut')); c.subitems.forEach((s) => assert.deepEqual(keys(s), props('EnergySubitemOut'))) }
  assert.deepEqual(r.json.items[3].subitems.map((s) => s.name), ['空压', '电梯', '给排水', '通风'])
})

test('项目用电配置和区域：形状同 EnergyMetersOut / EnergyAreasOut；总表没有大类', () => {
  const r = call('/admin/projects/21/energy-meters')
  assert.deepEqual(keys(r.json), props('EnergyMetersOut'))
  r.json.items.forEach((i) => assert.deepEqual(keys(i), props('EnergyMeterOut')))
  assert.ok(r.json.items.filter((i) => i.is_total).every((i) => i.category_code === null && i.subitem_id === null))
  const a = call('/admin/projects/21/areas')
  assert.deepEqual(keys(a.json), props('EnergyAreasOut'))
  a.json.items.forEach((i) => assert.deepEqual(keys(i), props('EnergyAreaOut')))
})

test('权限：客户侧 403；看不到的项目 404；字典只给平台管理员改', () => {
  assert.equal(call('/admin/energy-categories', fixtureMe('tenant_admin')).status, 403)
  assert.equal(call('/admin/projects/22/energy-meters', agent).status, 404)
  assert.equal(call('/admin/projects/21/areas', agent).status, 200)
  assert.equal(call('/admin/energy-categories', plat, 'POST').status, 405)
  assert.equal(call('/admin/energy-categories/hvac', agent, 'PATCH', { name: 'x' }).status, 403)
  assert.equal(call('/admin/energy-subitems/1', agent, 'PATCH', { name: 'x' }).status, 403)
  assert.equal(call('/admin/energy-categories/hvac', platOther, 'PATCH', { name: 'x' }).status, 403)
  assert.equal(call('/admin/projects/21/config-devices'), null)
})

test('13b 写：形状同快照；总表清空大类细分；第二块总表不带确认 409；parent_meter_id 400；批量整批回滚', () => {
  const one = call('/admin/projects/21/energy-meters/2103', agent, 'PATCH', { is_total: false, category_code: 'power', subitem_id: 5 })
  assert.equal(one.status, 200)
  assert.deepEqual(keys(one.json), props('EnergyMeterOut'))
  assert.equal(one.json.subitem_name, '空压')
  assert.equal(call('/admin/projects/21/energy-meters/2103', agent, 'PATCH', { is_total: true }).json.code, 'multi_total_confirm')
  assert.equal(call('/admin/projects/21/energy-meters/2103', agent, 'PATCH', { parent_meter_id: 2102 }).status, 400)
  assert.equal(call('/admin/projects/21/energy-meters/2103', agent, 'PATCH', { category_code: 'hvac', subitem_id: 5 }).json.code, 'energy_invalid')
  const r = call('/admin/projects/21/energy-meters', agent, 'PATCH', { items: [{ device_id: 2102, is_total: false }, { device_id: 2103, category_code: 'nope' }] })
  assert.equal(r.status, 422)
  assert.match(r.json.detail, /^电表 meter-new：/)
  const all = call('/admin/projects/21/energy-meters', agent).json.items
  assert.equal(all.find((i) => i.code === 'meter-main').is_total, true)
  const t = call('/admin/projects/21/energy-meters', agent, 'PATCH', { items: [{ device_id: 2102, is_total: false }, { device_id: 2103, is_total: true, category_code: 'hvac' }] })
  assert.deepEqual(keys(t.json), props('EnergyMetersOut'))
  const nw = t.json.items.find((i) => i.code === 'meter-new')
  assert.deepEqual([nw.is_total, nw.category_code, nw.subitem_id], [true, null, null])
})

test('多块总表：已有在用总表时不带确认 409 multi_total_confirm（detail、total_meters 同后端），带确认放行；批量确认在整批上；移回查询', () => {
  const c22 = (p, m = 'GET', body) => energyApi(m, p, plat, { visible: () => [22] }, body)
  c22('/admin/projects/22/energy-meters')
  const r = c22('/admin/projects/22/energy-meters/2203', 'PATCH', { is_total: true })
  assert.deepEqual([r.status, r.json], [409, { detail: '本项目已有总表 meter-main，多路进线请确认后再设', code: 'multi_total_confirm', total_meters: ['meter-main'] }])
  assert.equal(c22('/admin/projects/22/energy-meters/2203', 'PATCH', { is_total: true, confirm_multi_total: true }).json.is_total, true)
  const b = c22('/admin/projects/22/energy-meters', 'PATCH', { items: [{ device_id: 2201, is_total: true }] })
  assert.deepEqual([b.status, b.json.total_meters], [409, ['meter-main', 'meter-new']])
  assert.match(b.json.detail, /^电表 meter-ch1：本项目已有总表 meter-main、meter-new，多路进线请确认后再设；整批没有生效$/)
  assert.equal(c22('/admin/projects/22/energy-meters', 'PATCH', { items: [{ device_id: 2201, is_total: true }], confirm_multi_total: true }).status, 200)
  assert.deepEqual(energyTotalsOf(22, 2201, (id) => (id === 2202 ? 'retired' : null)), { self: true, others: ['meter-new'] })
  assert.equal(energyTotalsOf(23, 2301), null)
})

test('13b 区域和细分：形状同快照；成环 422；有设备 / 被引用 409', () => {
  const a = call('/admin/projects/21/areas', agent, 'POST', { name: ' 2 号楼 ', kind: 'building' })
  assert.equal(a.status, 201)
  assert.deepEqual(keys(a.json), props('EnergyAreaOut'))
  assert.equal(call('/admin/projects/21/areas/211', agent, 'PATCH', { parent_id: 212 }).json.code, 'energy_invalid')
  assert.equal(call('/admin/projects/21/areas/212', agent, 'DELETE').json.code, 'in_use')
  assert.equal(call(`/admin/projects/21/areas/${a.json.id}`, agent, 'DELETE').status, 200)
  const s = call('/admin/projects/21/energy-subitems', agent, 'POST', { category_code: 'production', name: '注塑' })
  assert.equal(s.status, 201)
  assert.deepEqual(keys(s.json), props('EnergySubitemDetail'))
  assert.deepEqual(keys(call('/admin/projects/21/energy-subitems', agent).json), props('EnergySubitemsOut'))
  assert.equal(call('/admin/projects/21/energy-subitems', agent, 'POST', { category_code: 'hvac', name: '主机' }).json.code, 'already_exists')
  call('/admin/projects/21/energy-meters/2101', agent, 'PATCH', { category_code: 'production', subitem_id: s.json.id })
  assert.equal(call(`/admin/projects/21/energy-subitems/${s.json.id}`, agent, 'DELETE').json.code, 'in_use')
  const c = call('/admin/energy-categories/office', plat, 'PATCH', { status: 'disabled' })
  assert.deepEqual(keys(c.json), props('EnergyCategoryOut'))
  assert.ok(!call('/admin/energy-categories', agent).json.items.some((x) => x.code === 'office'))
  assert.equal(call('/admin/projects/21/energy-meters/2101', agent, 'PATCH', { category_code: 'office' }).json.code, 'energy_invalid')
  call('/admin/energy-categories/office', plat, 'PATCH', { status: 'active' })
})

test('13b 计量对象校验同后端；只改区域不算配置，明确设成分表未归类算配置', () => {
  const pm = (id, b) => energyApi('PATCH', `/admin/projects/41/energy-meters/${id}`, agent, { visible: () => [41] }, b)
  assert.equal(pm(4103, { measures_device_id: 2150 }).json.code, 'energy_invalid')   // 别的项目
  assert.equal(pm(4103, { measures_device_id: 4102 }).json.code, 'energy_invalid')   // 是电表
  assert.equal(pm(4103, { measures_device_id: 4103 }).json.code, 'energy_invalid')   // 自己
  assert.equal(pm(4103, { measures_device_id: 4150 }).json.code, 'meter_conflict')   // meter-ch1 已经在量它
  assert.equal(pm(4103, { measures_device_id: 4160 }).json.code, 'energy_invalid')   // 本项目号段里但设备不存在（#108 遗留，P1-14 补）
  const a = pm(4103, { measures_device_id: 4151, area_id: 411 })
  assert.deepEqual([a.status, a.json.configured], [200, false])
  assert.equal(pm(4103, { is_total: false }).json.configured, true)
})

test('P1-14 接上设备配置模拟：设备里的电表并进用电分类（未配置），被计量设备要真实存在', () => {
  const devs = [{ id: 7001, code: 'meter-x', name: 'X 电表', kind: 'meter', status: 'active' }, { id: 7002, code: 'pump-1', name: '1 号泵', kind: 'other', status: 'retired' }]
  const ctx2 = { visible: () => [51], devices: () => devs }
  const pm = (id, b) => energyApi('PATCH', `/admin/projects/51/energy-meters/${id}`, agent, ctx2, b)
  const all = energyApi('GET', '/admin/projects/51/energy-meters', agent, ctx2).json.items
  assert.deepEqual(all.find((m) => m.code === 'meter-x'), { device_id: 7001, code: 'meter-x', name: 'X 电表', status: 'active', configured: false, is_total: false, category_code: null, subitem_id: null,
    area_id: null, measures_device_id: null, max_kw: null, updated_at: null, category_name: null, category_status: null, subitem_name: null })
  assert.equal(all.find((m) => m.code === 'meter-ch1').measures_device_id, 7002)   // 种子里的计量对象用设备配置里第一台非电表设备
  assert.equal(pm(7001, { measures_device_id: 7003 }).json.code, 'energy_invalid')
  assert.equal(pm(5103, { measures_device_id: 7001 }).json.code, 'energy_invalid')   // 设备配置里的电表也不能当计量对象
  assert.equal(pm(7001, { measures_device_id: 5151 }).status, 200)
})
