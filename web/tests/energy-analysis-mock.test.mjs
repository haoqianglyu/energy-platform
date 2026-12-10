// P1-16：看板用能分析的 mock 与后端返回形状一致（字段集合对照 docs/api/openapi.json 的 BreakdownOut / TrendOut），口径的几条约束
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { mockEnergyBreakdown as bd, mockEnergyTrend as tr } from '../src/api/mockEnergyAnalysis.js'

const spec = JSON.parse(readFileSync(new URL('../../docs/api/openapi.json', import.meta.url), 'utf8'))
const props = (name) => Object.keys(spec.components.schemas[name].properties).sort()
const keys = (o) => Object.keys(o).sort()
const ON = { on: true, kase: '' }
const sum = (a) => a.reduce((x, y) => x + y, 0)

function checkBreakdown(r) {
  assert.deepEqual(keys(r), props('BreakdownOut'))
  assert.deepEqual(keys(r.total), props('TotalFigure'))
  assert.deepEqual(keys(r.classified), props('Figure'))
  if (r.unclassified) assert.deepEqual(keys(r.unclassified), props('Unclassified'))
  assert.deepEqual(keys(r.prev), props('Prev'))
  for (const i of r.items) assert.deepEqual(keys(i), props('Item'))
}

test('breakdown 四种切分、三种场景：形状同 BreakdownOut（含 TotalFigure / Figure / Unclassified / Item / Prev）', () => {
  for (const kase of ['', 'over_total', 'no_total', 'multi_total']) {
    const o = { on: true, kase }
    for (const q of [{ range: 'today' }, { range: '7d', by: 'area' }, { range: 'yesterday', by: 'subitem', category: 'hvac' },
      { range: 'this_month', by: 'device', category: 'hvac', subitem: '1' }, { start: '2026-11-01', end: '2026-11-30', by: 'device', category: 'hvac', subitem: 'none' }]) checkBreakdown(bd(q, o))
  }
})

test('trend 按日 / 按小时：形状同 TrendOut / Series，每条和 buckets 等长', () => {
  for (const kase of ['', 'over_total', 'no_total']) {
    for (const q of [{ range: '7d' }, { range: 'today', interval: 'hour' }, { range: 'last_month' }]) {
      const r = tr(q, { on: true, kase })
      assert.deepEqual(keys(r), props('TrendOut'))
      for (const s of [...r.series, r.total]) {
        assert.deepEqual(keys(s), props('Series'))
        for (const k of ['kwh', 'incomplete', 'over_total']) assert.equal(s[k].length, r.buckets.length)
      }
      assert.equal(r.series.at(-1).key, kase === 'no_total' ? '_uncategorized' : '_unclassified')
    }
  }
})

test('口径：未分项 = 总表 − 分项合计；超总表不给数；没总表时未分项为 null、给没测点块数；下钻各项之和 = 上一层那一项', () => {
  const r = bd({ range: 'today' }, ON)
  assert.ok(Math.abs(r.unclassified.kwh - (r.total.kwh - r.classified.kwh)) < 0.01)
  assert.ok(r.items.some((i) => i.incomplete) && bd({ range: 'today', by: 'device', category: 'power', subitem: '5' }, ON).items.some((i) => i.estimated))
  const o = bd({ range: 'today' }, { on: true, kase: 'over_total' }).unclassified
  assert.deepEqual([o.kwh, o.over_total, o.message], [null, true, '分表之和超过总表，请检查'])
  const n = bd({ range: 'today' }, { on: true, kase: 'no_total' })
  assert.deepEqual([n.unclassified, n.no_total, n.total.source, n.no_point_meters], [null, true, 'all_meters', 1])
  const hvac = r.items.find((i) => i.key === 'hvac').kwh
  assert.ok(Math.abs(sum(bd({ range: 'today', by: 'subitem', category: 'hvac' }, ON).items.map((i) => i.kwh)) - hvac) < 0.01)
  const dev = bd({ range: 'today', by: 'device', category: 'hvac', subitem: 'none' }, ON).items
  assert.deepEqual(dev.map((i) => [i.meter_code, i.device_code]), [['meter-ahu', null]])
})

test('开关关 = 404；不存在的大类 404', () => {
  assert.throws(() => bd({ range: 'today' }, { on: false }), (e) => e.status === 404)
  assert.throws(() => tr({ range: '7d' }, { on: false }), (e) => e.status === 404)
  assert.throws(() => bd({ range: 'today', by: 'subitem', category: 'nope' }, ON), (e) => e.status === 404)
})
