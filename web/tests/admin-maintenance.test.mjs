// 维护窗口纯函数（二期第 18 段 PR-K，方案 s18-design §1.6 / §3.4 第 4、6 条）：到明早 8 点（北京时间）、带偏移的时间、页签参数、时长上限文字。
import test from 'node:test'
import assert from 'node:assert/strict'
import { nextMorning8, quickEnd, bjIso, fieldToMs, msToField, maintParams, maintTab, MAINT_TABS, limitText, tooLongMax, maintErr, reasonOk } from '../src/admin/maintenance.js'

const BJ = (s) => Date.parse(`${s}+08:00`)

test('§3.4 第 4 条：到明早 8 点按北京时间：23:30 → 次日 08:00；07:00 → 当天 08:00', () => {
  assert.equal(nextMorning8(BJ('2026-11-27T23:30:00')), BJ('2026-11-28T08:00:00'))
  assert.equal(nextMorning8(BJ('2026-11-27T07:00:00')), BJ('2026-11-27T08:00:00'))
  // 边界：正好 8 点算明天；北京时间凌晨（UTC 还是前一天）算当天；跨月
  assert.equal(nextMorning8(BJ('2026-11-27T08:00:00')), BJ('2026-11-28T08:00:00'))
  assert.equal(nextMorning8(BJ('2026-11-27T07:59:59')), BJ('2026-11-27T08:00:00'))
  assert.equal(nextMorning8(BJ('2026-11-28T00:10:00')), BJ('2026-11-28T08:00:00'))
  assert.equal(nextMorning8(BJ('2026-11-30T12:00:00')), BJ('2026-12-01T08:00:00'))
  assert.equal(quickEnd('morning', BJ('2026-11-27T23:30:00')), BJ('2026-11-28T08:00:00'))
})

test('快捷 2 小时 / 8 小时；提交的时间带 +08:00（北京时间的钟点）', () => {
  const now = BJ('2026-11-27T09:15:30')
  assert.equal(quickEnd('2h', now), now + 2 * 3600e3)
  assert.equal(quickEnd('8h', now), now + 8 * 3600e3)
  assert.equal(bjIso(quickEnd('2h', now)), '2026-11-27T11:15:30+08:00')
  assert.equal(bjIso(BJ('2026-11-27T23:30:00')), '2026-11-27T23:30:00+08:00')
  assert.equal(msToField(BJ('2026-11-28T08:00:00')), '2026-11-28T08:00')
  assert.equal(fieldToMs('2026-11-28T08:00'), BJ('2026-11-28T08:00:00'))
  assert.equal(fieldToMs(''), null)
  assert.equal(fieldToMs('2026-11-28'), null)
})

test('页签 → state 参数；不认识的按「生效中」', () => {
  assert.deepEqual(MAINT_TABS.map((t) => [t.key, t.label]), [['active', '生效中'], ['upcoming', '未开始'], ['ended', '已结束'], ['all', '全部']])
  assert.deepEqual(MAINT_TABS.map((t) => maintParams(t.key)), [{ state: 'active' }, { state: 'upcoming' }, { state: 'ended' }, {}])
  assert.equal(maintTab('nope'), 'active')
  assert.deepEqual(maintParams(undefined), { state: 'active' })
})

test('§3.4 第 6 条：window_too_long 按 max_s 写上限；别的错误交给 errText', () => {
  assert.equal(limitText(86400), '你在这个项目上最长可以开 24 小时')
  assert.equal(limitText(7 * 86400), '你在这个项目上最长可以开 7 天')
  assert.equal(limitText(30 * 86400), '你在这个项目上最长可以开 30 天')
  assert.equal(limitText(2 * 3600), '你在这个项目上最长可以开 2 小时')
  const e = { status: 422, code: 'window_too_long', items: [{ loc: ['body', 'ends_at'], msg: 'x', type: 'window_too_long', max_s: 86400 }] }
  assert.equal(tooLongMax(e), 86400)
  assert.equal(maintErr(e, () => '不该用'), '你在这个项目上最长可以开 24 小时')
  assert.equal(tooLongMax({ status: 422, code: 'validation_failed' }), undefined)
  assert.equal(maintErr({ status: 409, code: 'window_ended' }, () => '原话'), '原话')
  assert.equal(reasonOk('  '), false)
  assert.equal(reasonOk('x'.repeat(500)), true)
  assert.equal(reasonOk('x'.repeat(501)), false)
})
