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
  const m = body(modelsApi('POST', '/admin/models', new URLSearchParams(), { category_code: 'flow_meter', brand_id: body(modelsApi('GET', '/admin/models/brands', new URLSearchParams(), null, me)).items[0].id, model_no: 'ZZ-MOCK-1' }, me))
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

test('P2-02：规格表粘贴解析、额定参数「键 = 值」解析', async () => {
  const { parseSpecTable, parseRated, specModelNo, specOn } = await import('../src/admin/models.js')
  assert.deepEqual([specOn({}), specOn({ features: {} }), specOn({ features: { model_spec: false } }), specOn({ features: { model_spec: 1 } }), specOn({ features: { model_spec: true } })], [false, false, false, false, true])
  assert.deepEqual(parseRated('rated_kw = 37\nnote：低\n\n'), { o: { rated_kw: 37, note: '低' } })
  assert.deepEqual(parseRated('code = 0402\nr = {"min":0}\nbad = {x\nz = 0.5'), { o: { code: '0402', r: { min: 0 }, bad: '{x', z: 0.5 } })   // 前导零当文字、JSON 按 JSON
  assert.deepEqual(parseRated('on = true\nn = null'), { o: { on: true, n: null } })
  assert.deepEqual(parseRated('enabled = true\ncode = 123\nkw = 11\nn = null', { enabled: true, code: '123', kw: 10, n: null }), { o: { enabled: true, code: '123', kw: 11, n: null } })   // 没改的行用原值
  assert.ok(parseRated('rated_kw').e.includes('第 1 行')); assert.ok(parseRated('a=1\na=2').e.includes('重复')); assert.ok(parseRated('a=').e.includes('没有值'))
  assert.equal(specModelNo('GA37', '  VSD  plus '), 'GA37VSD plus')
  const t = parseSpecTable('后缀\t完整型号\t排序\t用法\trated_kw\n-A\t\t2\tdef\t37\n-B\tX-B\t\t\tfoo\n', [{ id: 7, code: 'def', name: '默认' }])
  assert.deepEqual(t.items, [{ suffix: '-A', rated: { rated_kw: 37 }, sort: 2, variant_id: 7 }, { suffix: '-B', model_no: 'X-B', rated: { rated_kw: 'foo' } }])
  assert.deepEqual(t.keys, ['rated_kw']); assert.equal(t.error, '')
  const bad = parseSpecTable('suffix,sort,用法\n,x,nope\n-C,1,,extra')
  assert.deepEqual(bad.rows.map((r) => r.errors), [['排序「x」要是 0–100000 的整数', '没有用法「nope」（或已停用）', '后缀没填'], ['比表头多 1 列']])
  assert.ok(parseSpecTable('完整型号\nX').error.includes('后缀'))
  assert.ok(parseSpecTable('后缀\n' + '-x\n'.repeat(201)).error.includes('200'))
  assert.ok(parseSpecTable('后缀\t后缀\n-a\t-b').error.includes('重复'))
})

test('P2-02（模拟后端）：规格接口开关关 404；代理商只读只看启用的；批量 422 带 rows；配入 spec_id 开关关 422', async () => {
  const { modelsApi } = await import('../src/api/mockModels.js')
  const q = new URLSearchParams()
  const pa = fixtureMe('platform_admin'), on = { ...pa, features: { model_spec: true } }, ag = { ...fixtureMe('agent_admin'), features: { model_spec: true } }
  assert.equal(modelsApi('GET', '/admin/models/2/specs', q, null, pa).status, 404)
  assert.equal(modelsApi('GET', '/admin/models/2', q, null, pa).json.specs, undefined)
  const items = modelsApi('GET', '/admin/models/2/specs', q, null, on).json.items
  assert.deepEqual(items.map((s) => [s.suffix, s.model_no, s.is_default]), [['', 'DTSU666', true], ['-H', 'DTSU666-H', false], ['-M', 'DTSU666-M', false]])
  assert.equal(modelsApi('GET', '/admin/models/2', q, null, on).json.specs.length, 3)
  assert.equal(modelsApi('POST', '/admin/models/2/specs', q, { suffix: '-X' }, ag).status, 403)
  assert.equal(modelsApi('PATCH', `/admin/models/2/specs/${items[1].id}`, q, { status: 'retired' }, on).status, 200)
  assert.deepEqual(modelsApi('GET', '/admin/models/2/specs', q, null, ag).json.items.map((s) => s.suffix), ['', '-M'])
  assert.equal(modelsApi('PATCH', `/admin/models/2/specs/${items[0].id}`, q, { rated: { a: 1 } }, on).status, 422)
  const r = modelsApi('POST', '/admin/models/2/specs/batch', q, { items: [{ suffix: '-Z' }, { suffix: '-m' }, { suffix: '-Z' }] }, on)
  assert.equal(r.status, 422); assert.deepEqual(r.json.rows.map((x) => x.row), [2, 3])
  assert.equal(modelsApi('PATCH', `/admin/models/2/specs/${items[1].id}`, q, { suffix: '-HH' }, on).json.model_no, 'DTSU666-H')   // 同后端：改后缀不重拼
})
