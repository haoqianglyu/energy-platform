import { test } from 'node:test'
import assert from 'node:assert/strict'
import { fmtNum, fmtAge, groupByUnit, canAdd, toCsv, cst, filterDevices } from '../src/monitor.js'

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
