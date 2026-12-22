import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fmtKwh } from '../src/energy.js'
import { fmtNum, fmtAge, groupByUnit, canAdd, toCsv, cst, filterDevices, defaultPicks, totalPowerHints } from '../src/monitor.js'

test('fmtNum / fmtKwh 和问答取位数用同一份用例（newco/agent/units.py）', () => {
  const { cases } = JSON.parse(readFileSync(new URL('../../tests/fixtures/num-format.json', import.meta.url), 'utf8'))
  for (const [v, unit, shown] of cases) assert.equal(unit === 'period_kwh' ? fmtKwh(v) : fmtNum(v, unit), shown, `${v} ${unit}`)
})

test('fmtNum by unit', () => {
  assert.equal(fmtNum(0.63912, 'MPa'), '0.639')
  assert.equal(fmtNum(18342.6123, 'kWh'), '18 342.61')
  assert.equal(fmtNum(0.866, ''), '0.87')
  assert.equal(fmtNum(null, 'kW'), '—')
})

test('fmtAge', () => {
  assert.equal(fmtAge(42), '42 s')
  assert.equal(fmtAge(360), '6 min')
  assert.equal(fmtAge(7300), '2 h 1 min')
})

test('unit groups and limits', () => {
  const sel = [{ id: 'a', unit: 'MPa' }, { id: 'b', unit: 'kW' }]
  assert.deepEqual(groupByUnit(sel).map((g) => g.unit), ['MPa', 'kW'])
  assert.equal(canAdd(sel, { id: 'c', unit: 'A' }).ok, false)
  assert.equal(canAdd(sel, { id: 'c', unit: 'kW' }).ok, true)
  assert.equal(canAdd(Array.from({ length: 6 }, (_, i) => ({ id: i, unit: 'kW' })), { id: 9, unit: 'kW' }).ok, false)
})

test('历史曲线默认选中的测点跳过已移出设备的', () => {
  const pt = (id, key, extra = {}) => ({ id, key, status: 'active', retired: false, ...extra })
  // 旧模块、旧电表排在前面也不选它们：选在用的那块
  const pts = [pt('ai-old:p_tank', 'p_tank', { retired: true }), pt('m-old:p_total', 'p_total', { retired: true }),
    pt('ai-1:p_tank', 'p_tank'), pt('m-pending:p_total', 'p_total', { status: 'pending' }), pt('m-1:p_total', 'p_total')]
  assert.deepEqual(defaultPicks(pts).map((p) => p.id), ['ai-1:p_tank', 'm-1:p_total'])
  // 有「全站总功率」虚拟点时功率用它
  assert.deepEqual(defaultPicks([pt('site:p_total', 'p_total'), ...pts]).map((p) => p.id), ['ai-1:p_tank', 'site:p_total'])
  // 只剩已移出的：不默认选任何测点（不给一张空图），要看得自己勾
  assert.deepEqual(defaultPicks(pts.filter((p) => p.retired)), [])
})

test('实时页全站功率下面的小字：缺表提示和口径说明同时有就都显示', () => {
  const note = '总表已移出，按分表合计'   // 文案来自后端（MAIN_REMOVED_NOTE），前端只照原样显示
  const partial = { covered: 1, of: 2 }
  // 同时存在：两句都在，缺表在前；缺表提示不能把口径说明吃掉
  assert.deepEqual(totalPowerHints({ total_partial: partial, total_note: note }), ['缺表：1/2 块有数', note])
  // 只有其一
  assert.deepEqual(totalPowerHints({ total_partial: partial, total_note: null }), ['缺表：1/2 块有数'])
  assert.deepEqual(totalPowerHints({ total_partial: null, total_note: note }), [note])
  // 都没有（含老后端不带这两个字段、数据还没到）
  assert.deepEqual(totalPowerHints({ total_partial: null, total_note: null }), [])
  assert.deepEqual(totalPowerHints({}), [])
  assert.deepEqual(totalPowerHints(undefined), [])
})

test('csv in Asia/Shanghai with gaps blank', () => {
  const t = Date.UTC(2026, 10, 12, 0, 0, 0)   // 08:00 北京
  assert.equal(cst(t), '2026-11-12 08:00:00')
  const csv = toCsv([
    { name: '储气罐压力', unit: 'MPa', device_name: '模块', data: [[t, 0.65, 0.6, 0.7], [t + 1, null], [t + 60000, 0.66, 0.6, 0.7]] },
    { name: '全站总功率', unit: 'kW', virtual: true, data: [[t, 70.5, null, null]] },
  ], 60)
  const lines = csv.replace('﻿', '').trim().split('\r\n')
  assert.equal(lines.length, 3)
  assert.match(lines[0], /时间（北京时间 \+08:00）,模块 储气罐压力（MPa） 均值,模块 储气罐压力（MPa） 最小/)
  assert.equal(lines[1], '2026-11-12 08:00:00+08:00,0.65,0.6,0.7,70.5')
  assert.equal(lines[2], '2026-11-12 08:01:00+08:00,0.66,0.6,0.7,')
})

test('filter devices', () => {
  const d = [{ type_name: '电表', status: 'ok' }, { type_name: '电表', status: 'offline' }, { type_name: '采集模块', status: 'warn' }]
  assert.equal(filterDevices(d, { type: '电表' }).length, 2)
  assert.equal(filterDevices(d, { abnormal: true }).length, 2)
})

test('quick ranges in Beijing time', async () => {
  const { quickRange, bucketText, axisLabel } = await import('../src/ranges.js')
  const now = Date.parse('2026-11-12T10:30:00+08:00')   // 周四
  assert.equal(quickRange('today', now).start, Date.parse('2026-11-12T00:00:00+08:00'))
  assert.deepEqual(quickRange('yesterday', now), { start: Date.parse('2026-11-11T00:00:00+08:00'), end: Date.parse('2026-11-12T00:00:00+08:00') })
  assert.equal(quickRange('week', now).start, Date.parse('2026-11-09T00:00:00+08:00'))
  assert.equal(quickRange('month', now).start, Date.parse('2026-11-01T00:00:00+08:00'))
  assert.equal(bucketText(900), '每 15 分钟平均')
  assert.equal(bucketText(2), '每 2 秒平均')
  assert.equal(axisLabel(Date.parse('2026-11-05T00:00:00+08:00'), 7 * 86400e3), '11-05')
})
