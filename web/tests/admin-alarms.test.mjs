// 告警中心纯函数（二期第 18 段 PR-H，方案 s18-design §1.2 / §1.3 / §3.1）+ 模拟数据和接口契约对齐（§3.1 第 8 条）。
// PR-I：时间线文字、处置一栏、看板曲线链接；模拟详情和 AlarmDetail 对齐；负责人 / 关闭人（UserRef）的 id 可为 null。
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { TABS, tabsFor, effectiveTab, tabParams, bellBadge, dur, rowMarks, personName, eventLine, actorName, newestFirst, disposition, dashboardAlarmQuery, noteLen, noteOk, closeReady, CLOSE_CHOICES, CLOSE_REASON } from '../src/admin/alarms.js'
import { alarmsApi, resetAlarmsMock } from '../src/api/mockAlarms.js'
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

// 按 OpenAPI schema 校验一个值：类型、enum、必填、$ref 递归（UserRef 的 id 可为 null 也在这里核对），不认识的字段报错
function checker(spec) {
  const typeOf = (v) => (v === null ? 'null' : Number.isInteger(v) ? 'integer' : typeof v === 'number' ? 'number' : Array.isArray(v) ? 'array' : typeof v)
  const check = (sch, v, at) => {
    if (sch.$ref) return check(spec[sch.$ref.split('/').pop()], v, at)
    if (sch.anyOf) {
      const errs = sch.anyOf.map((s) => { try { check(s, v, at); return null } catch (e) { return e.message } })
      if (errs.every(Boolean)) throw new Error(`${at}: ${JSON.stringify(v)} 不符合任何一种（${errs.join(' | ')}）`)
      return
    }
    const t = typeOf(v)
    if (sch.type && !(sch.type === t || (sch.type === 'number' && t === 'integer'))) throw new Error(`${at}: ${t} 不是 ${sch.type}`)
    if (sch.enum && !sch.enum.includes(v)) throw new Error(`${at}=${v} 不在 enum`)
    if (t === 'object' && sch.properties) {
      for (const k of sch.required || []) if (!(k in v)) throw new Error(`${at} 缺 ${k}`)
      for (const [k, x] of Object.entries(v)) {
        if (!(k in sch.properties)) { if (sch.additionalProperties === true) continue; throw new Error(`${at} 多出字段 ${k}`) }
        check(sch.properties[k], x, `${at}.${k}`)
      }
    }
    if (t === 'array' && sch.items) v.forEach((x, i) => check(sch.items, x, `${at}[${i}]`))
  }
  return check
}
const SPEC = () => JSON.parse(readFileSync(new URL('../../docs/api/openapi.json', import.meta.url), 'utf8')).components.schemas
const PLAT = { ...fixtureMe('platform_admin'), username: 'admin' }, CUST = fixtureMe('operator')
const SEES_OP = (sid) => sid === 11 || sid === 12   // 运维员：实验台两站

// §3.1 第 8 条：模拟数据的告警行包含 docs/api/openapi.json 里 AlarmItem 的全部必填字段，类型对得上（PR-I：去掉 assignee_lost 的豁免，嵌套的 UserRef 也逐字段核对）
test('模拟数据的告警行和 OpenAPI 的 AlarmItem 对齐；计数字段和 AlarmCounts 一致', () => {
  const spec = SPEC(), check = checker(spec)
  for (const [me, sees] of [[PLAT, () => true], [CUST, SEES_OP]]) {
    const r = alarmsApi('GET', '/admin/alarms', new URLSearchParams({ page_size: '100' }), me, sees)
    assert.equal(r.status, 200)
    check(spec.AlarmPage, r.json, 'AlarmPage')
    for (const a of r.json.items) check(spec.AlarmItem, a, `告警 ${a.id}`)
  }
  const all = alarmsApi('GET', '/admin/alarms', new URLSearchParams({ page_size: '100' }), PLAT, () => true).json.items
  assert.ok(all.length > 20)
  // 客户侧看平台账号做负责人的那条：id 为 null、名字是「刻度云平台运维」，类型校验照样通过（UserRef.id 可空）
  const cust = alarmsApi('GET', '/admin/alarms', new URLSearchParams({ page_size: '100' }), CUST, SEES_OP).json.items
  const masked = cust.find((a) => a.id === '5')
  assert.deepEqual(masked.assignee, { id: null, login: '刻度云平台运维', display_name: '刻度云平台运维' })
  assert.equal(masked.acked_by, '刻度云平台运维')
  assert.equal(all.find((a) => a.id === '5').assignee.login, 'admin')
  assert.ok(all.some((a) => a.assignee_lost === true))
  const c = alarmsApi('GET', '/admin/alarm-counts', new URLSearchParams(), PLAT, () => true).json
  check(spec.AlarmCounts, c, 'AlarmCounts')
  assert.deepEqual(Object.keys(c).sort(), [...spec.AlarmCounts.required].sort())
  // 计数和列表口径一致：open = closed=0&suppressed=0 的 total
  const open = alarmsApi('GET', '/admin/alarms', new URLSearchParams({ closed: '0', suppressed: '0', with_total: '1' }), PLAT, () => true).json
  assert.equal(open.total, c.open)
})

test('校验器本身能抓错：负责人 id 是字符串、缺 display_name、多出字段都报错；id 为 null 通过', () => {
  const spec = SPEC(), check = checker(spec)
  const a = alarmsApi('GET', '/admin/alarms', new URLSearchParams({ page_size: '100' }), PLAT, () => true).json.items.find((x) => x.assignee)
  check(spec.AlarmItem, { ...a, assignee: { id: null, login: '刻度云平台运维', display_name: '刻度云平台运维' } }, 'x')
  assert.throws(() => check(spec.AlarmItem, { ...a, assignee: { id: '7', login: 'x', display_name: 'x' } }, 'x'))
  assert.throws(() => check(spec.AlarmItem, { ...a, assignee: { id: 7, login: 'x' } }, 'x'))
  assert.throws(() => check(spec.AlarmItem, { ...a, assignee_lost: 'no' }, 'x'))
  assert.throws(() => check(spec.AlarmItem, { ...a, extra_field: 1 }, 'x'))
})

test('模拟详情和 OpenAPI 的 AlarmDetail 对齐（事件、窗口、前后链）；越权 403、平台看不存在的 404', () => {
  const spec = SPEC(), check = checker(spec)
  const get = (id, me = PLAT, sees = () => true) => alarmsApi('GET', `/admin/alarms/${id}`, new URLSearchParams(), me, sees)
  for (const id of ['1', '4', '5', '7', '8', '15']) { const r = get(id); assert.equal(r.status, 200, id); check(spec.AlarmDetail, r.json, `详情 ${id}`) }
  const d7 = get('7').json
  assert.deepEqual(d7.events.map((e) => e.kind), ['triggered', 'acked', 'assigned', 'note', 'recovered', 'closed'])
  assert.ok(d7.events.every((e, i, l) => i === 0 || Date.parse(l[i - 1].at) <= Date.parse(e.at)), '接口按时间正序')
  assert.equal(d7.next.id, 1)
  assert.equal(get('1').json.prev.id, 7)
  assert.equal(get('4').json.windows.length, 1)
  const c5 = get('5', CUST, SEES_OP)
  check(spec.AlarmDetail, c5.json, '客户侧详情 5')
  assert.ok(c5.json.events.filter((e) => e.kind !== 'triggered' && e.kind !== 'recovered').every((e) => e.actor_login === '刻度云平台运维' && e.actor_id === null))
  assert.equal(c5.json.events.find((e) => e.kind === 'assigned').detail.to_user.id, null)
  assert.ok(!JSON.stringify(c5.json).includes('"admin"'), '客户侧详情里没有平台管理员的登录名')
  assert.equal(get('9', CUST, SEES_OP).status, 403)
  assert.equal(get('99999').status, 404)
  assert.equal(get('99999', CUST, SEES_OP).status, 403)
})

test('时间线文字：每种事件一句中文；指派用 to_user 的显示名；操作人为空写「系统」；最新的在上', () => {
  const ev = (kind, detail = {}, x = {}) => ({ id: 1, at: '2026-11-27T09:00:00+08:00', kind, actor_id: null, actor_login: '', detail, ...x })
  const t = (e) => eventLine(e).text
  assert.equal(t(ev('triggered', { value: 0.06, threshold: 0.1 })), '触发')
  assert.equal(eventLine(ev('triggered', { value: 0.06, threshold: 0.1 })).extra, '触发值 0.06，阈值 0.1')
  assert.equal(eventLine(ev('triggered', { value: null, threshold: null })).extra, '')
  assert.equal(t(ev('recovered')), '恢复')
  assert.equal(t(ev('reopened', { repeat_count: 2 })), '再次触发')
  assert.equal(t(ev('acked')), '确认')
  assert.equal(t(ev('assigned', { from: null, to: 7, from_user: null, to_user: { id: 7, login: 'east', display_name: '王海东' } })), '指派给 王海东')
  assert.equal(t(ev('assigned', { from: null, to: null, from_user: null, to_user: { id: null, login: '刻度云平台运维', display_name: '刻度云平台运维' } })), '指派给 刻度云平台运维')
  assert.equal(t(ev('assigned', { from: 7, to: null, from_user: { id: 7, login: 'east', display_name: '王海东' }, to_user: null })), '取消指派')
  assert.deepEqual(eventLine(ev('note', { text: '已通知厂家' })), { text: '备注', extra: '已通知厂家' })
  assert.deepEqual(eventLine(ev('closed', { reason: 'fixed', note: '换滤芯' })), { text: '关闭 · 真实故障已处理', extra: '换滤芯' })
  assert.equal(t(ev('closed', { reason: 'expired', note: null })), '关闭 · 超期未处理，自动归档')
  assert.equal(t(ev('suppressed')), '进入维护窗口')
  assert.equal(t(ev('unsuppressed')), '维护窗口结束')
  assert.equal(t(ev('escalated')), 'escalated')
  assert.equal(actorName(ev('recovered')), '系统')
  assert.equal(actorName(ev('acked', {}, { actor_login: '刻度云平台运维' })), '刻度云平台运维')
  const l = [{ id: 1, at: '2026-11-27T09:00:00+08:00' }, { id: 3, at: '2026-11-27T10:00:00+08:00' }, { id: 2, at: '2026-11-27T10:00:00+08:00' }]
  assert.deepEqual(newestFirst(l).map((e) => e.id), [3, 2, 1])
  assert.deepEqual(l.map((e) => e.id), [1, 3, 2], '不改原数组')
})

test('处置一栏和看板曲线链接', () => {
  assert.deepEqual(disposition({ closed: false }), { text: '未关闭', by: '', note: '' })
  assert.deepEqual(disposition({ closed: true, close_reason: 'auto_recovered', closed_by: null, close_note: null }), { text: '提示级恢复后自动关闭', by: '系统', note: '' })
  assert.deepEqual(disposition({ closed: true, close_reason: 'other', closed_by: { id: null, login: '刻度云平台运维', display_name: '刻度云平台运维' }, close_note: '停产' }), { text: '其他', by: '刻度云平台运维', note: '停产' })
  assert.equal(dashboardAlarmQuery({ id: '12', station_id: 3 }), '/alarms?station=3&status=all&since=30&id=12')
})

// ---- 处置（PR-J）----
test('备注字数按字符数（去首尾空白）；关闭能不能提交：五种之一、「其他」要说明、说明不超过 1000 字', () => {
  assert.equal(noteLen('  ab  '), 2)
  assert.equal(noteLen('😀'.repeat(1000)), 1000)   // 按字符，不按 UTF-16 码元
  assert.equal(noteOk('😀'.repeat(1000)), true)
  assert.equal(noteOk('   '), false)
  assert.equal(noteOk('x'.repeat(1001)), false)
  assert.deepEqual(CLOSE_CHOICES.map((k) => CLOSE_REASON[k]), ['真实故障已处理', '工况正常（阈值不合适）', '误报（传感器、通信）', '调试', '其他'])
  assert.equal(closeReady('', ''), false)
  assert.equal(closeReady('fixed', ''), true)
  assert.equal(closeReady('other', '  '), false)
  assert.equal(closeReady('other', '客户临时停产'), true)
  assert.equal(closeReady('fixed', 'x'.repeat(1001)), false)
  assert.equal(closeReady('auto_recovered', ''), false)
})

test('模拟写操作规则同后端；响应和 OpenAPI 对齐（AckOut / AssigneeList / AlarmItem / AlarmEventOut）', () => {
  resetAlarmsMock()
  const spec = SPEC(), check = checker(spec)
  const all = () => true
  const call = (method, path, body, me = PLAT, sees = all) => alarmsApi(method, path, new URLSearchParams(), me, sees, body)
  const detail = (id, me = PLAT, sees = all) => call('GET', `/admin/alarms/${id}`, undefined, me, sees).json
  const open = () => call('GET', '/admin/alarm-counts').json.open
  // 确认：幂等，时间线多一条 acked
  const a1 = call('POST', '/admin/alarms/1/ack')
  assert.equal(a1.status, 200); check(spec.AckOut, a1.json, 'AckOut')
  const t1 = detail('1').events.filter((e) => e.kind === 'acked')
  assert.equal(t1.length, 1); assert.equal(t1[0].actor_login, 'admin')
  assert.equal(call('POST', '/admin/alarms/1/ack').json.acked_at, a1.json.acked_at)
  assert.equal(detail('1').events.filter((e) => e.kind === 'acked').length, 1)
  // 候选人：平台看得到平台管理员；客户侧（运维员）不列平台 / 代理商的人；当前登录的人在里面且只出一次
  const cp = call('GET', '/admin/alarms/3/assignees')
  check(spec.AssigneeList, cp.json, 'AssigneeList')
  assert.ok(cp.json.items.some((c) => c.role === 'platform_admin'))
  assert.equal(cp.json.items.filter((c) => c.login === 'admin').length, 1)
  const cc = call('GET', '/admin/alarms/3/assignees', undefined, CUST, SEES_OP).json.items
  assert.ok(cc.every((c) => !['platform_admin', 'agent_admin'].includes(c.role)))
  assert.ok(cc.some((c) => c.login === CUST.username))
  // 指派：不在候选人里 422；授权刚到期的那位 422，之后候选人里没有他；指派给运维员乙；取消指派 null
  assert.equal(call('POST', '/admin/alarms/3/assign', { assignee_id: 424242 }).json.code, 'invalid_assignee')
  const noField = call('POST', '/admin/alarms/3/assign', {})   // 后端 assignee_id 必填（可为 null）：缺了是 422，不当取消指派
  assert.equal(noField.status, 422); assert.equal(noField.json.code, 'validation_failed')
  assert.equal(detail('3').assignee.login, 'lab')
  const temp = cp.json.items.find((c) => c.login === 'lab-temp')
  const r422 = call('POST', '/admin/alarms/3/assign', { assignee_id: temp.id })
  assert.equal(r422.status, 422); assert.equal(r422.json.code, 'invalid_assignee')
  assert.ok(!call('GET', '/admin/alarms/3/assignees').json.items.some((c) => c.login === 'lab-temp'))
  const op2 = cp.json.items.find((c) => c.login === 'lab-op2')
  const as = call('POST', '/admin/alarms/3/assign', { assignee_id: op2.id })
  assert.equal(as.status, 200); check(spec.AlarmItem, as.json, 'assign → AlarmItem')
  assert.equal(as.json.assignee.display_name, '运维员乙')
  const lastAsg = detail('3').events.filter((e) => e.kind === 'assigned').pop()
  assert.equal(lastAsg.detail.to, op2.id); assert.equal(lastAsg.detail.from_user.login, 'lab')
  // 指派给自己：「我负责的」加 1
  const mine0 = call('GET', '/admin/alarm-counts').json.mine
  const self = cp.json.items.find((c) => c.login === 'admin')
  call('POST', '/admin/alarms/3/assign', { assignee_id: self.id })
  assert.equal(call('GET', '/admin/alarm-counts').json.mine, mine0 + 1)
  assert.equal(call('POST', '/admin/alarms/3/assign', { assignee_id: null }).json.assignee, null)
  // 备注：空的、超过 1000 字 422；已关闭的也能加；响应是事件
  assert.equal(call('POST', '/admin/alarms/7/notes', { text: '  ' }).status, 422)
  assert.equal(call('POST', '/admin/alarms/7/notes', { text: 'x'.repeat(1001) }).status, 422)
  const n = call('POST', '/admin/alarms/7/notes', { text: '  复查过了  ' })
  assert.equal(n.status, 201); check(spec.AlarmEventOut, n.json, 'AlarmEventOut')
  assert.deepEqual(n.json.detail, { text: '复查过了' })
  assert.equal(detail('7').events.filter((e) => e.kind === 'note').length, 2)
  // 关闭：触发中 409 alarm_active；已关闭 409 alarm_closed；「其他」不带说明 422；系统原因 422；已恢复的关闭后未处理数减 1
  assert.equal(call('POST', '/admin/alarms/1/close', { reason: 'fixed' }).json.code, 'alarm_active')
  assert.equal(call('POST', '/admin/alarms/7/close', { reason: 'fixed' }).json.code, 'alarm_closed')
  assert.equal(call('POST', '/admin/alarms/3/close', { reason: 'other' }).status, 422)
  assert.equal(call('POST', '/admin/alarms/3/close', { reason: 'expired' }).status, 422)
  const o0 = open()
  const cl = call('POST', '/admin/alarms/3/close', { reason: 'other', note: '客户临时停产' })
  assert.equal(cl.status, 200); check(spec.AlarmItem, cl.json, 'close → AlarmItem')
  assert.equal(cl.json.close_reason, 'other'); assert.equal(cl.json.close_note, '客户临时停产')
  assert.equal(open(), o0 - 1)
  assert.equal(call('POST', '/admin/alarms/3/assign', { assignee_id: op2.id }).json.code, 'alarm_closed')
  check(spec.AlarmDetail, detail('3'), '写过之后的详情')
  // 没有写能力：403；越权：403
  const VIEW = fixtureMe('viewer')
  assert.equal(call('POST', '/admin/alarms/2/ack', undefined, VIEW, SEES_OP).status, 403)
  assert.equal(call('GET', '/admin/alarms/2/assignees', undefined, VIEW, SEES_OP).status, 403)
  assert.equal(call('POST', '/admin/alarms/9/ack', undefined, CUST, SEES_OP).status, 403)
  resetAlarmsMock()
})

// ---- 维护窗口（PR-K）----
test('模拟维护窗口规则同后端；响应和 OpenAPI 对齐（MaintWindowPage / MaintWindowOut）', () => {
  resetAlarmsMock()
  const spec = SPEC(), check = checker(spec), all = () => true
  const OP = { ...fixtureMe('operator'), username: 'east' }
  const call = (method, path, body, me = PLAT, sees = all, q = {}) => alarmsApi(method, path, new URLSearchParams(q), me, sees, body)
  const page = call('GET', '/admin/maintenance-windows', undefined, PLAT, all, { state: 'active' })
  check(spec.MaintWindowPage, page.json, 'MaintWindowPage')
  assert.ok(page.json.items.length && page.json.items.every((w) => w.state === 'active'))
  for (const s of ['upcoming', 'ended']) assert.ok(call('GET', '/admin/maintenance-windows', undefined, PLAT, all, { state: s }).json.items.every((w) => w.state === s), s)
  assert.deepEqual(call('GET', '/admin/maintenance-windows', undefined, PLAT, all, { station_id: '12' }).json.items.map((w) => w.station_id), [12])
  // 客户侧看平台建的窗口：创建人遮成「刻度云平台运维」
  assert.equal(call('GET', '/admin/maintenance-windows', undefined, CUST, SEES_OP, { station_id: '12' }).json.items[0].created_by_login, '刻度云平台运维')
  const vw = call('GET', '/admin/maintenance-windows', undefined, fixtureMe('viewer'), SEES_OP).json.items
  assert.ok(vw.length && vw.every((w) => w.can_write === false))
  assert.equal(call('POST', '/admin/maintenance-windows', { station_id: 11, ends_at: '2099-01-01T00:00:00+08:00', reason: 'x' }, fixtureMe('viewer'), SEES_OP).status, 403)
  // ends_at 不带偏移 422；多带字段 422；运维员超过 24 小时 422 window_too_long 带 max_s
  const soon = (h) => new Date(Date.now() + h * 3600e3).toISOString().replace('Z', '+00:00')
  assert.equal(call('POST', '/admin/maintenance-windows', { station_id: 11, ends_at: soon(2).slice(0, 19), reason: 'x' }).status, 422)
  assert.equal(call('POST', '/admin/maintenance-windows', { station_id: 11, ends_at: soon(2), reason: 'x', note: 'y' }).status, 422)
  assert.equal(call('POST', '/admin/maintenance-windows', { station_id: 11, ends_at: soon(2), reason: '  ' }).status, 422)
  const tl = call('POST', '/admin/maintenance-windows', { station_id: 11, ends_at: soon(25), reason: 'x' }, OP, SEES_OP)
  assert.deepEqual([tl.status, tl.json.code, tl.json.detail[0].max_s], [422, 'window_too_long', 86400])
  assert.equal(call('POST', '/admin/maintenance-windows', { station_id: 31, ends_at: soon(25), reason: 'x' }).status, 201)   // 平台 30 天
  // 快捷屏蔽：站和设备取自告警；另带 device_id 422；建出后这一条 in_maintenance、详情窗口栏有它
  assert.equal(call('POST', '/admin/maintenance-windows', { alarm_id: 2, device_id: 5, ends_at: soon(2), reason: 'x' }).status, 422)
  assert.equal(call('GET', '/admin/alarms/2').json.in_maintenance, false)
  const sh = call('POST', '/admin/maintenance-windows', { alarm_id: 2, ends_at: soon(2), reason: '等厂家' }, OP, SEES_OP)
  assert.equal(sh.status, 201); check(spec.MaintWindowOut, sh.json, 'MaintWindowOut')
  assert.deepEqual([sh.json.station_id, sh.json.device_code, sh.json.source_alarm_id, sh.json.created_by_login], [11, 'c1', 2, 'east'])
  const d2 = call('GET', '/admin/alarms/2').json
  assert.equal(d2.in_maintenance, true)
  assert.ok(d2.windows.some((w) => w.id === sh.json.id))
  check(spec.AlarmDetail, d2, '详情 2')
  // 提前结束：结束后 in_maintenance 回 false；再结束 409 window_ended
  const e1 = call('POST', `/admin/maintenance-windows/${sh.json.id}/end`, undefined, OP, SEES_OP)
  assert.equal(e1.status, 200); assert.equal(e1.json.state, 'ended'); assert.equal(e1.json.ended_by_login, 'east')
  assert.equal(call('GET', '/admin/alarms/2').json.in_maintenance, false)
  assert.equal(call('POST', `/admin/maintenance-windows/${sh.json.id}/end`, undefined, OP, SEES_OP).json.code, 'window_ended')
  // 自审建议 2：从维护窗口页按台账设备开的设备级窗口，覆盖对象是这台设备的告警
  const devs = () => [{ id: 2101, code: 'c1', project: { id: 11 } }]
  const dw = alarmsApi('POST', '/admin/maintenance-windows', new URLSearchParams(), PLAT, all, { station_id: 11, device_id: 2101, ends_at: soon(2), reason: '换油' }, devs)
  assert.deepEqual([dw.status, dw.json.device_code], [201, 'c1'])
  assert.equal(call('GET', '/admin/alarms/2').json.in_maintenance, true)
  assert.equal(call('GET', '/admin/alarms/1').json.in_maintenance, false)   // pt-1 不在这个设备窗口里
  resetAlarmsMock()
})
