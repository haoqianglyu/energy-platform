// P1-13a：用电分类只读接口的 mock 与后端返回形状一致（字段集合对照 docs/api/openapi.json），权限同项目设备配置的读
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { energyApi } from '../src/api/mockEnergy.js'
import { fixtureMe } from './admin-me-fixtures.mjs'

const spec = JSON.parse(readFileSync(new URL('../../docs/api/openapi.json', import.meta.url), 'utf8'))
const props = (name) => Object.keys(spec.components.schemas[name].properties).sort()
const keys = (o) => Object.keys(o).sort()
const plat = fixtureMe('platform_admin'); plat.caps.devices = { access: 'rw', scope: 'platform' }
const agent = { ...fixtureMe('platform_admin'), caps: { devices: { access: 'rw', scope: 'agent' } } }
const ctx = { visible: () => [21] }
const call = (p, who = plat, m = 'GET') => energyApi(m, p, who, ctx)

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

test('权限：客户侧 403；看不到的项目 404；只读', () => {
  assert.equal(call('/admin/energy-categories', fixtureMe('tenant_admin')).status, 403)
  assert.equal(call('/admin/projects/22/energy-meters', agent).status, 404)
  assert.equal(call('/admin/projects/21/areas', agent).status, 200)
  assert.equal(call('/admin/energy-categories', plat, 'POST').status, 405)
  assert.equal(call('/admin/projects/21/config-devices'), null)
})
