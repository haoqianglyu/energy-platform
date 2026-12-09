// 告警类型（99zi）：一次性事件按规则判断，不按 ended_at == started_at；gateway_hw_serial_dup 仍是状态类。
import test from 'node:test'
import assert from 'node:assert/strict'
import { EVENT_RULES, isEventAlarm, conditionText, headCounts } from '../src/lib/alarmKinds.js'

test('只有 gateway_new_ip 是一次性事件', () => {
  assert.deepEqual([...EVENT_RULES], ['gateway_new_ip'])
  assert.equal(isEventAlarm({ rule: 'gateway_new_ip' }), true)
  assert.equal(isEventAlarm({ rule: 'gateway_hw_serial_dup' }), false)
  assert.equal(isEventAlarm(null), false)
  // 按规则判断：状态类告警即使 ended_at == started_at 也不是事件
  const t = '2026-12-03T10:00:00+08:00'
  assert.equal(isEventAlarm({ rule: 'pressure_low', started_at: t, ended_at: t }), false)
})

test('状态文字：事件写「事件」，其余按 active', () => {
  assert.equal(conditionText({ rule: 'gateway_new_ip', active: false }), '事件')
  assert.equal(conditionText({ rule: 'gateway_hw_serial_dup', active: true }), '触发中')
  assert.equal(conditionText({ rule: 'gateway_hw_serial_dup', active: true }, '进行中'), '进行中')
  assert.equal(conditionText({ rule: 'pressure_low', active: false }), '已恢复')
})

test('告警页顶部：待处理 ≠ 进行中时两项都显示，相等时只显示进行中', () => {
  assert.deepEqual(headCounts({ active: 2, pending: 3 }), [['进行中', 2], ['待处理', 3]])
  assert.deepEqual(headCounts({ active: 2, pending: 2 }), [['进行中', 2]])
  assert.deepEqual(headCounts({ active: 0 }), [['进行中', 0]])   // 旧后端没有 pending
  assert.deepEqual(headCounts(null), [['进行中', 0]])
})
