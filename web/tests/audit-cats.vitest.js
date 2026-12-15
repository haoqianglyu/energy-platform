// 操作日志类别下拉：开关 NOTIFY_CHANNELS 关时和以前一样；开时客户侧只有能管渠道的角色多「通知渠道」
import { describe, expect, test } from 'vitest'
import { auditCats } from '../src/admin/auditCats.js'

const keys = (me, inner) => auditCats(me, inner).map(([k]) => k)
const on = (access) => ({ features: { notify_channels: true }, caps: { notify_channels: { access } } })
const INNER = ['user', 'grant', 'auth', 'project', 'agent', 'license', 'alarm', 'tenant', 'settings', 'audit', 'model', 'station_type']
const CUSTOMER = ['user', 'grant', 'license', 'alarm']

describe('auditCats', () => {
  test('开关关：和以前一样', () => {
    for (const me of [null, {}, { features: {} }, { features: { notify_channels: false }, caps: { notify_channels: { access: 'rw' } } }]) {
      expect(keys(me, true)).toEqual(INNER)
      expect(keys(me, false)).toEqual(CUSTOMER)
    }
  })
  test('开关开：平台 / 服务商侧都有；客户侧只有可写的角色有', () => {
    expect(keys(on('ro'), true)).toEqual([...INNER, 'notify'])
    expect(keys(on('rw'), false)).toEqual([...CUSTOMER, 'notify'])
    for (const a of ['ro', 'none']) expect(keys(on(a), false)).toEqual(CUSTOMER)
  })
})
