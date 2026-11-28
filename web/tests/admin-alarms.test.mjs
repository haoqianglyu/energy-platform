// 告警中心纯函数（二期第 18 段 PR-H，方案 s18-design §1.2 / §1.3 / §3.1）+ 模拟数据和接口契约对齐（§3.1 第 8 条）。
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { TABS, tabsFor, effectiveTab, tabParams, bellBadge, dur, rowMarks, personName } from '../src/admin/alarms.js'
import { alarmsApi } from '../src/api/mockAlarms.js'
import { fixtureMe } from './admin-me-fixtures.mjs'

test('六个页签的请求参数照 §1.3 的表', () => {
  const open = { closed: '0', suppressed: '0' }
  assert.deepEqual(Object.fromEntries(TABS.map((t) => [t.key, tabParams(t.key, true)])), {
    open, active: { ...open, cond: 'active' }, unacked: { ...open, acked: '0' }, mine: { ...open, assignee_id: 'me' },
    suppressed: { closed: '0', suppressed: '1' }, all: {},
  })
  assert.deepEqual(TABS.map((t) => t.count ?? null), ['open', 'active', 'unacked', 'mine', null, null])
  assert.deepEqual(TABS.map((t) => t.label), ['未处理', '触发中', '未确认', '我负责的', '窗口内触发', '全部'])
})

test('「我负责的」只给有写能力的人；不认识或无权的页签按「未处理」', () => {
  assert.ok(!tabsFor(false).some((t) => t.key === 'mine'))
  assert.equal(tabsFor(true).length, 6)
  assert.equal(effectiveTab('mine', false), 'open')
  assert.deepEqual(tabParams('mine', false), { closed: '0', suppressed: '0' })
  assert.equal(effectiveTab('nope', true), 'open')
  assert.equal(effectiveTab(undefined, true), 'open')
})

test('顶栏角标：0 不显示；7；120 → 99+；有严重用严重色；aria-label 写全', () => {
  assert.equal(bellBadge({ open: 0, critical: 0 }).text, null)
  assert.equal(bellBadge({ open: 0, critical: 0 }).label, '未处理告警 0 条')
  assert.deepEqual(bellBadge({ open: 7, critical: 0 }), { text: '7', tone: 'none', label: '未处理告警 7 条' })
  assert.deepEqual(bellBadge({ open: 7, critical: 1 }), { text: '7', tone: 'destructive', label: '未处理告警 7 条，其中严重 1 条' })
  assert.equal(bellBadge({ open: 120, critical: 0 }).text, '99+')
  assert.equal(bellBadge({ open: 99, critical: 0 }).text, '99')
  assert.deepEqual(bellBadge(null), { text: null, tone: 'none', label: '告警中心' })
})

test('持续时长、标记、人名', () => {
  assert.deepEqual([dur(30), dur(600), dur(3600), dur(5400), dur(86400), dur(90000)], ['不到 1 分钟', '10 分钟', '1 小时', '1 小时 30 分', '1 天', '1 天 1 小时'])
  assert.deepEqual(rowMarks({ in_maintenance: true, suppressed: true, repeat_count: 3, closed: true, close_reason: 'false_alarm' }).map((m) => m.text),
    ['维护中', '窗口内触发', '重复 3 次', '已关闭 · 误报（传感器、通信）'])
  assert.deepEqual(rowMarks({ repeat_count: 0, closed: false }), [])
  assert.equal(personName({ id: null, login: '刻度云平台运维', display_name: '刻度云平台运维' }), '刻度云平台运维')
  assert.equal(personName(null), '')
})

// §3.1 第 8 条：模拟数据的告警行包含 docs/api/openapi.json 里 AlarmItem 的全部必填字段，类型对得上
test('模拟数据的告警行和 OpenAPI 的 AlarmItem 对齐；计数字段和 AlarmCounts 一致', () => {
  const spec = JSON.parse(readFileSync(new URL('../../docs/api/openapi.json', import.meta.url), 'utf8')).components.schemas
  const item = spec.AlarmItem, me = { ...fixtureMe('platform_admin'), username: 'admin' }
  const r = alarmsApi('GET', '/admin/alarms', new URLSearchParams({ page_size: '100' }), me, () => true)
  assert.equal(r.status, 200)
  assert.ok(r.json.items.length > 20)
  for (const k of spec.AlarmPage.required) assert.ok(k in r.json, `AlarmPage.${k}`)
  const types = (s) => (s.anyOf ? s.anyOf.flatMap(types) : s.$ref ? ['object'] : s.enum && !s.type ? [typeof s.enum[0]] : [s.type])
  const typeOf = (v) => (v === null ? 'null' : Number.isInteger(v) ? 'integer' : typeof v === 'number' ? 'number' : typeof v)
  for (const a of r.json.items) {
    for (const k of item.required) {
      assert.ok(k in a, `告警 ${a.id} 缺 ${k}`)
      const t = typeOf(a[k]), ok = types(item.properties[k])
      assert.ok(ok.includes(t) || (t === 'integer' && ok.includes('number')), `告警 ${a.id}.${k}: ${t} 不在 ${ok}`)
      if (item.properties[k].enum && a[k] != null) assert.ok(item.properties[k].enum.includes(a[k]), `${k}=${a[k]}`)
    }
    for (const k of Object.keys(a)) assert.ok(k in item.properties || k === 'assignee_lost', `多出字段 ${k}`)   // assignee_lost 是 PR-G 加的
  }
  const c = alarmsApi('GET', '/admin/alarm-counts', new URLSearchParams(), me, () => true).json
  assert.deepEqual(Object.keys(c).sort(), [...spec.AlarmCounts.required].sort())
  // 计数和列表口径一致：open = closed=0&suppressed=0 的 total
  const open = alarmsApi('GET', '/admin/alarms', new URLSearchParams({ closed: '0', suppressed: '0', with_total: '1' }), me, () => true).json
  assert.equal(open.total, c.open)
})
