import test from 'node:test'
import assert from 'node:assert/strict'
import { contentProblems, profileStatus } from '../src/admin/models.js'
import { modelsApi } from '../src/api/mockModels.js'
import { fixtureMe } from './admin-me-fixtures.mjs'

test('二期第 2 段：草稿内容形状不对时列出问题，不抛异常', () => {
  assert.deepEqual(contentProblems({ polls: [], points: [{ key: 'p', range: [0, 1] }] }), [])
  assert.deepEqual(contentProblems({ polls: {}, points: [] }), ['polls 要是数组'])
  assert.deepEqual(contentProblems({ points: [{ key: 'p_tank', range: '0-1' }, 3] }), ['points[0]（p_tank）的 range 要是 [下限, 上限]', 'points[1] 要是对象'])
  assert.deepEqual(contentProblems({ points: {}, alarms: [{ code: 'x', bounds: 5 }] }), ['points 要是数组', 'alarms[0]（x）的 bounds 要是 [下限, 上限]'])
  assert.deepEqual(contentProblems([]), ['点表内容要是一个 JSON 对象'])
  assert.ok(contentProblems({ points: [{ key: 'k', convert: { kind: 'ma_linear', in: 4 } }] })[0].includes('convert'))
  // Codex 复审：{"toString": null} 这种对象不能让检查本身抛异常；range 里不是数字也算错
  const evil = JSON.parse('{"points":[{"key":{"toString":null},"range":"0-1","addr":{"toString":null}},{"key":"p","range":[{"toString":null},1]}],"alarms":[{"code":{"toString":null}}]}')
  const errs = contentProblems(evil)
  assert.ok(errs.some((e) => e.includes('的 key 要是文字或数字')) && errs.some((e) => e.includes('的 addr')), errs.join('|'))
  assert.ok(errs.some((e) => e.startsWith('points[1]（p）的 range')) && errs.some((e) => e.startsWith('alarms[0]')), errs.join('|'))
  assert.deepEqual([profileStatus({ status: 'retired', published_at: null }), profileStatus({ status: 'retired', published_at: 'x' })], ['已作废', '已停用'])
})

test('二期第 2 段（模拟后端）：发布第一版点表时草稿型号一起启用；transport 非法 → 422；草稿可作废', () => {
  const me = fixtureMe('platform_admin')
  const body = (r) => r.json
  const status = (r) => r.status
  const m = body(modelsApi('POST', '/admin/models', new URLSearchParams(), { category_code: 'flow_meter', brand_id: body(modelsApi('GET', '/admin/models/brands', new URLSearchParams(), null, me)).brands[0].id, model_no: 'ZZ-MOCK-1' }, me))
  assert.equal(m.status, 'draft')
  const v = body(modelsApi('POST', `/admin/models/${m.id}/variants`, new URLSearchParams(), { code: 'default', name: '默认' }, me))
  const content = { polls: [{ fc: 3, start: 0, count: 2 }], points: [{ key: 'flow_m3h', addr: 0, type: 'float32', unit: 'm³/h' }] }
  assert.equal(status(modelsApi('POST', `/admin/models/${m.id}/profiles`, new URLSearchParams(), { variant_id: v.id, content: { ...content, transport: 'rtu' } }, me)), 422)
  const d1 = body(modelsApi('POST', `/admin/models/${m.id}/profiles`, new URLSearchParams(), { variant_id: v.id, content }, me))
  const d2 = body(modelsApi('POST', `/admin/models/${m.id}/profiles`, new URLSearchParams(), { variant_id: v.id, content }, me))
  assert.equal(body(modelsApi('POST', `/admin/models/profiles/${d1.id}/publish`, new URLSearchParams(), { confirm: true }, me)).status, 'published')
  assert.equal(body(modelsApi('GET', `/admin/models/${m.id}`, new URLSearchParams(), null, me)).model.status, 'active')
  assert.equal(body(modelsApi('POST', `/admin/models/profiles/${d2.id}/retire`, new URLSearchParams(), { confirm: true }, me)).status, 'retired')
})
