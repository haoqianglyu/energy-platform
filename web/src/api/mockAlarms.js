// 本地模拟：告警中心（GET /api/admin/alarms、/api/admin/alarm-counts、/api/admin/alarms/{id}；契约见 newco/api_admin_alarms.py）。数据固定，截图可重复。
// 写操作（PR-J）在内存里模拟，规则同后端：确认幂等；指派只收候选人（422 invalid_assignee）、已关闭 409 alarm_closed；备注 1–1000 字、已关闭也能加；
// 关闭只收五种人工原因、「其他」要说明，触发中 409 alarm_active、已关闭 409 alarm_closed。候选人里的「临时 周工」授权刚到期：指派给他 422，之后候选人里就没有他。
// 刷新页面后内存状态丢失，回到固定数据。
// 范围由 mock.js 传入 sees(站 id)。按角色看到的（截图用）：平台全部（有严重）；服务商管理员（惠山两站）只有警告和提示；
// 租户管理员（演示站）没有未处理；本项目角色（实验台）有严重。标 mine 的两条在输出时指派给当前登录的人（「我负责的」页签；巡查员没有写能力，不会被指派）。
// 行带上 PR-G 才加的 assignee_lost。平台账号（PLAT）做过的事，客户侧看时照后端遮成「刻度云平台运维」、id 为 null（PR-G 口径）。
// 详情（PR-I）：时间线由行上的字段推出来（触发、再次触发、确认、指派、备注、恢复、关闭、进入维护窗口），冷站有一个生效中的整站窗口；1 ↔ 7 是前后链。
// 维护窗口（PR-K，GET / POST /api/admin/maintenance-windows、POST /{id}/end）：规则同后端——时长上限按角色（运维员 24 小时）、超了 422 window_too_long 带 max_s；
// ends_at 必须带偏移；带 alarm_id 时站和设备取自告警、另带 device_id 或不一致的 station_id 422；已结束的再结束 409 window_ended。
// in_maintenance 按生效中的窗口实时算（同后端 IN_MAINT）；提前结束时解除本项目仍在触发、已没有窗口覆盖的屏蔽。
import { mockList, MockListError } from '../lib/listing.js'

const err = (status, detail, code) => ({ status, json: { detail, code } })
const H = 3600e3, M = 60e3
const ST = { 11: ['st-lab-01', '实验台空压站'], 12: ['lab-chiller', '实验台冷站'], 21: ['wx-hs-01', '惠山一号空压站'], 22: ['wx-hs-02', '惠山二号空压站'], 31: ['st-demo-01', '演示空压站'] }
const AGENT = { 11: 1, 12: 1, 21: 2, 22: 2, 31: 1 }
const RULES = {
  pressure_low: ['出口压力低', 'p_outlet < 0.1 MPa 持续 60 秒触发；≥ 0.12 MPa 恢复', 'MPa'],
  dewpoint_high: ['压力露点高', 'dewpoint > 10 ℃ 持续 5 分钟触发；≤ 8 ℃ 恢复', '℃'],
  power_nodata: ['电量无数据', '电表 10 分钟没有新数据触发；有新数据恢复', ''],
  gw_offline: ['网关离线', '网关 15 秒没有上报触发；恢复上报即恢复', ''],
  temp_high: ['排气温度高', 'exhaust_temp > 105 ℃ 持续 2 分钟触发；≤ 100 ℃ 恢复', '℃'],
  chw_temp_high: ['冷冻水出水温度高', 'chw_out > 12 ℃ 持续 10 分钟触发；≤ 10 ℃ 恢复', '℃'],
}
const OPS = { id: 501, login: 'ops-li', display_name: '李运维' }, LAB = { id: 101, login: 'lab', display_name: '陈立群' }, NIGHT = { id: 104, login: 'lab-night', display_name: '孙晓峰' }   // 已停用的运维员 → assignee_lost
const WX = { id: 301, login: 'wx-op', display_name: '惠山 周工' }
const PLAT = { id: 1, login: 'admin', display_name: '平台管理员', platform: true }
const MASKED = { id: null, login: '刻度云平台运维', display_name: '刻度云平台运维' }   // PR-G：客户侧看到的平台账号
const ME = 'ME'   // 当前登录的人（输出时换成 meRef）：标 mine 的两条指派给他；写操作的操作人
const OP2 = { id: 102, login: 'lab-op2', display_name: '运维员乙' }, TEMP = { id: 103, login: 'lab-temp', display_name: '临时 周工' }
const AGT = { id: 201, login: 'agent_demo', display_name: '无锡代理 赵经理' }
// 候选人（GET .../assignees）：[账号, 该站上的角色]；客户侧调用者不列平台和服务商的人；当前登录的人（有写能力）也在里面
const CANDS = { 11: [[LAB, 'site_manager'], [OP2, 'operator'], [TEMP, 'operator']], 12: [[LAB, 'site_manager'], [OP2, 'operator']],
  21: [[WX, 'operator'], [AGT, 'agent_admin']], 22: [[WX, 'operator'], [AGT, 'agent_admin']], 31: [[OPS, 'operator']] }
const ROLE_RANK = ['platform_admin', 'agent_admin', 'tenant_admin', 'site_manager', 'operator']
const REASONS = ['fixed', 'threshold', 'false_alarm', 'commissioning', 'other']
let expired = new Set()   // 授权已到期的候选人 id（指派给他时发现）
// [id, 站, 规则, 级别, 对象, 开始（小时前）, 恢复（小时前，null = 触发中）, 其他]
const PLAN = [
  [1, 11, 'pressure_low', 'critical', 'pt-1', 0.4, null, { value: 0.06, threshold: 0.1, repeat_count: 2, mine: true, prev: 7 }],
  [2, 11, 'temp_high', 'warning', 'c1', 1.5, null, { value: 107.2, threshold: 105, acked: LAB }],
  [3, 11, 'power_nodata', 'warning', 'meter-c1', 5, 4.2, { assignee: LAB, acked: LAB }],
  [4, 12, 'chw_temp_high', 'warning', 'ch1', 2.2, null, { value: 12.8, threshold: 12, assignee: NIGHT, assignee_lost: true }],
  [5, 12, 'gw_offline', 'critical', '', 9, 8.6, { acked: PLAT, assignee: PLAT, notes: [[PLAT, '已远程重启网关，观察中']] }],
  [6, 11, 'dewpoint_high', 'info', 'ai-1', 26, 25, { closed: ['auto_recovered', null] }],
  [7, 11, 'pressure_low', 'critical', 'pt-1', 50, 49.5, { value: 0.04, threshold: 0.1, acked: LAB, assignee: LAB, notes: [[LAB, '现场检查调压阀，下午处理']], closed: ['fixed', LAB, '调压阀卡滞，已清洗'] }],
  [8, 12, 'chw_temp_high', 'warning', 'ch2', 3, 2.5, { value: 12.4, threshold: 12, suppressed: true }],
  [9, 21, 'dewpoint_high', 'warning', 'ai-1', 0.8, null, { value: 11.6, threshold: 10, mine: true }],
  [10, 21, 'power_nodata', 'warning', 'meter-c2', 6, null, { acked: WX, assignee: WX }],
  [11, 22, 'gw_offline', 'warning', '', 3.2, null, { repeat_count: 5 }],
  [12, 22, 'temp_high', 'info', 'c2', 12, 11.5, {}],
  [13, 21, 'pressure_low', 'critical', 'dp-1', 30, 29.8, { value: 0.05, threshold: 0.1, acked: WX, closed: ['false_alarm', WX, '传感器接头松动'] }],
  [14, 31, 'pressure_low', 'warning', 'dp-1', 40, 39.6, { closed: ['commissioning', OPS, '演示站调试'] }],
  [15, 31, 'temp_high', 'info', 'c3', 200, 199, { closed: ['expired', null] }],
  [16, 22, 'dewpoint_high', 'info', 'ai-1', 4, 3.8, { suppressed: true }],
  ...Array.from({ length: 18 }, (_, i) => [100 + i, i % 2 ? 11 : 21, ['power_nodata', 'dewpoint_high', 'temp_high'][i % 3], ['warning', 'info', 'warning'][i % 3], ['meter-c3', 'ai-1', 'c2'][i % 3],
    60 + i * 13, 59.7 + i * 13, { closed: [i % 4 ? 'threshold' : 'other', OPS, i % 4 ? '' : '现场停产检修'] }]),
]
const iso = (ms) => (ms == null ? null : new Date(ms).toISOString())
let rows = null
function init() {
  if (rows) return
  const now = Date.now()
  rows = PLAN.map(([id, sid, rule, severity, subject, startH, endH, x]) => {
    const [rname, rtext, unit] = RULES[rule], started = now - startH * H, ended = endH == null ? null : now - endH * H
    const durS = Math.round(((ended ?? now) - started) / 1000)
    const closed = x.closed ? { closed: true, closed_at: iso((ended ?? now) + 20 * M), closed_by: x.closed[1], close_reason: x.closed[0], close_note: x.closed[2] || null }
      : { closed: false, closed_at: null, closed_by: null, close_reason: null, close_note: null }
    const val = x.value != null ? `，触发值 ${x.value} ${unit}`.trimEnd() : ''
    return {
      id: String(id), station_id: sid, station_name: ST[sid][1], station_code: ST[sid][0], rule, rule_name: rname, subject, severity,
      title: subject ? `${subject} ${rname}` : rname, desc: `${rtext}${val}${ended ? `（持续 ${Math.round(durS / 60)} 分钟）` : ''}`,
      value: x.value ?? null, threshold: x.threshold ?? null, started_at: iso(started), ended_at: iso(ended), active: ended == null, duration_s: durS,
      acked: !!x.acked, acked_at: x.acked ? iso(started + 15 * M) : null, acked_by: x.acked || null, rule_text: rtext,
      ...closed, assignee: x.mine ? ME : x.assignee ?? null, assignee_lost: !!x.assignee_lost, device_id: subject ? 1000 + id : null,
      suppressed: !!x.suppressed, in_maintenance: false, repeat_count: x.repeat_count ?? 0, prev_alarm_id: x.prev ?? null, source: 'platform',
      _n: id, _ev: [],
    }
  })
  rows.forEach(seedEvents)
  // [id, 站, 设备编号, 开始（小时前）, 结束（小时前，负数 = 以后）, 原因, 创建人, 提前结束（小时前）, 来源告警]
  wins = [[5, 12, null, 3.5, -1.5, '冷站检修，停机更换滤网', PLAT], [6, 21, 'ai-1', -20, -26, '厂家上门校准露点仪', WX], [3, 11, 'pt-1', 50, 46, '调压阀清洗', LAB, 49, 7],
    [2, 31, null, 41, 38, '演示站调试', OPS], [1, 22, null, 80, 72, '更换网关', AGT]].map(([id, sid, dev, s0, e0, reason, by, early, src]) => ({
    id, station_id: sid, device_id: dev ? 2000 + id : null, device_code: dev, starts_at: iso(now - s0 * H), ends_at: iso(now - (early ?? e0) * H), planned_ends_at: iso(now - e0 * H),
    reason, source_alarm_id: src ?? null, created_by: by, created_at: iso(now - s0 * H), ended_by: early ? by : null, ended_early_at: early ? iso(now - early * H) : null }))
}
let wins = null
const winState = (w, now = Date.now()) => (w.ended_early_at || Date.parse(w.ends_at) <= now ? 'ended' : Date.parse(w.starts_at) > now ? 'upcoming' : 'active')
// 同后端 IN_MAINT：同站、整站或同设备、starts_at <= now < ends_at
// 模拟里告警的 device_id（1000 + 告警号）和台账的设备 id 不是一套，设备级窗口另按设备编号 = 告警对象认
const covers = (w, a, now = Date.now()) => w.station_id === a.station_id && (w.device_id == null || w.device_id === a.device_id || (!!w.device_code && w.device_code === a.subject)) && Date.parse(w.starts_at) <= now && now < Date.parse(w.ends_at)
/** 测试用：回到固定数据 */
export function resetAlarmsMock() { rows = null; wins = null; expired = new Set() }
// 初始时间线由固定数据推出来（触发、再次触发、确认、指派、备注、恢复、关闭、进入维护窗口）；之后的写操作往 _ev 里追加。actor / 指派对象是原始账号或 ME，输出时再遮
function seedEvents(a) {
  const x = PLAN.find((r) => r[0] === a._n)[7], t0 = Date.parse(a.started_at)
  const push = (at, kind, actor, detail = {}) => a._ev.push({ at, kind, actor, detail })
  push(t0, 'triggered', null, { severity: a.severity, value: a.value, threshold: a.threshold, prev_alarm_id: a.prev_alarm_id })
  if (a.suppressed) push(t0, 'suppressed', null)
  if (a.repeat_count > 0) push(t0 + 8 * M, 'reopened', null, { repeat_count: a.repeat_count })
  if (a.acked) push(Date.parse(a.acked_at), 'acked', a.acked_by)
  if (a.assignee) push(t0 + 18 * M, 'assigned', a.assignee === ME ? ME : a.acked_by || a.assignee, { from: null, to: a.assignee })
  ;(x.notes || []).forEach(([u, text], i) => push(t0 + (22 + i) * M, 'note', u, { text }))
  if (a.ended_at) push(Date.parse(a.ended_at), 'recovered', null)
  if (a.closed) push(Date.parse(a.closed_at), 'closed', a.closed_by, { reason: a.close_reason, note: a.close_note })
}
const LIST = { mode: 'cursor', defaultSort: 'active', search: ['title', 'subject'], timeField: 'started_at',
  filters: { station_id: 'station_id', severity: 'severity', cond: '_cond', acked: '_acked', closed: '_closed', suppressed: '_sup' },
  sorts: { active: [['active', true], ['started_at', true], ['_n', true]], '-started_at': [['started_at', true], ['_n', true]], started_at: [['started_at', false], ['_n', false]],
    '-severity': [['_sev', true], ['started_at', true], ['_n', true]] } }
const SEV_RANK = { critical: 3, warning: 2, info: 1 }
const isOpen = (a) => !a.closed && !a.suppressed

export function alarmsApi(method, p, q, me, sees, body, devs) {
  if (p === '/admin/maintenance-windows' || p.startsWith('/admin/maintenance-windows/')) return maintApi(method, p, q, me, sees, body || {}, devs)
  const actM = p.match(/^\/admin\/alarms\/([^/]+)\/(ack|assign|assignees|notes|close)$/)
  if (p !== '/admin/alarms' && p !== '/admin/alarm-counts' && !/^\/admin\/alarms\/[^/]+$/.test(p) && !actM) return null
  const acc = me?.caps?.alarms?.access
  if (!acc || acc === 'none') return err(403, 'forbidden', 'forbidden')
  if (method !== (actM && actM[2] !== 'assignees' ? 'POST' : 'GET')) return err(405, 'Method Not Allowed')
  init()
  const write = acc === 'rw', customer = !!me?.customer_side
  const meRef = { id: 9000, login: me?.username || 'dev', display_name: me?.display_name || me?.username || '我' }
  // 客户侧看平台账号：遮（PR-G）；行上的 acked_by 是登录名。ME = 当前登录的人；没有写能力的人不会被指派（标 mine 的两条对他是未指派）
  const who = (u) => (u === ME ? meRef : u && u.platform && customer ? MASKED : u ? { id: u.id, login: u.login, display_name: u.display_name } : null)
  const asgOf = (a) => (a.assignee === ME && !write ? null : a.assignee)
  const out = (a) => ({ ...a, in_maintenance: wins.some((w) => covers(w, a)), assignee: who(asgOf(a)), closed_by: who(a.closed_by), acked_by: who(a.acked_by)?.login ?? null, _mine: a.assignee === ME && write })
  const vis = rows.filter((a) => sees(a.station_id)).map(out)
  const ctx = { write, customer, who, maintWrite: me?.caps?.maintenance?.access === 'rw' }
  const detailM = actM || p.match(/^\/admin\/alarms\/([^/]+)$/)
  if (detailM) {
    const a = vis.find((x) => x.id === detailM[1])
    // 平台管理员看不存在的是 404；其他人不存在和越权一律 403（同后端）
    if (!a) return me?.caps?.alarms?.scope === 'platform' && !rows.some((x) => x.id === detailM[1]) ? err(404, 'alarm not found', 'not_found') : err(403, 'alarm not found or not in your scope', 'forbidden')
    const raw = rows.find((x) => x.id === a.id)
    if (actM) return write ? writeOp(actM[2], raw, body || {}, { ...ctx, me, out }) : err(403, 'forbidden', 'forbidden')
    return { status: 200, json: detailOf(a, raw, ctx) }
  }
  if (p === '/admin/alarm-counts') {
    const o = vis.filter(isOpen)
    return { status: 200, json: { open: o.length, active: o.filter((a) => a.active).length, unacked: o.filter((a) => !a.acked).length,
      critical: o.filter((a) => a.severity === 'critical').length, mine: o.filter((a) => a._mine).length } }
  }
  const params = Object.fromEntries(q.entries())
  let base = vis.map((a) => ({ ...a, _cond: a.active ? 'active' : 'recovered', _acked: a.acked ? '1' : '0', _closed: a.closed ? '1' : '0', _sup: a.suppressed ? '1' : '0', _sev: SEV_RANK[a.severity] }))
  const asg = params.assignee_id
  if (asg) base = base.filter((a) => (asg === 'me' ? a._mine : String(a.assignee?.id) === asg))
  try {
    const r = mockList(base, params, LIST)
    r.items = r.items.map(({ _cond, _acked, _closed, _sup, _sev, ...a }) => itemOf(a, ctx))
    return { status: 200, json: r }
  } catch (e) {
    if (e instanceof MockListError) return err(400, e.message, e.code)
    throw e
  }
}

const itemOf = ({ _mine, _n, _ev, ...a }, { customer, write }) => ({ ...a, agent_id: customer ? null : AGENT[a.station_id], can_ack: write, can_write: write })
const v422 = (loc, msg, code = 'validation_failed') => err(422, [{ loc: ['body', loc], msg, type: code }], code)

// ---- 写操作（PR-J，POST /api/admin/alarms/{id}/ack | assign | notes | close，GET .../assignees）----
function candidates(raw, { customer, me }) {
  const list = (CANDS[raw.station_id] || []).filter(([u]) => !expired.has(u.id)).map(([u, role]) => ({ u, role }))
  if (!customer) list.push({ u: PLAT, role: 'platform_admin' })
  const mine = ROLE_RANK.includes(me?.role) ? [{ u: ME, role: me.role }] : []
  // 当前登录的人只出一次（模拟账号的登录名可能和上面某个固定账号相同）；客户侧不列平台和服务商的人
  return [...mine, ...list.filter((c) => c.u.login !== me?.username && (!customer || !['platform_admin', 'agent_admin'].includes(c.role)))]
}
function writeOp(op, raw, body, ctx) {
  const { who, out } = ctx, now = Date.now()
  const ev = (kind, detail = {}) => raw._ev.push({ at: now, kind, actor: ME, detail })
  const item = () => ({ status: 200, json: itemOf(out(raw), ctx) })
  if (op === 'ack') {
    if (!raw.acked) { Object.assign(raw, { acked: true, acked_at: iso(now), acked_by: ME }); ev('acked') }
    return { status: 200, json: { id: raw.id, acked: true, acked_at: raw.acked_at } }
  }
  if (op === 'assignees') {
    const items = candidates(raw, ctx).map(({ u, role }) => ({ ...who(u), role }))
    items.sort((p, q) => ROLE_RANK.indexOf(p.role) - ROLE_RANK.indexOf(q.role) || p.login.localeCompare(q.login))
    return { status: 200, json: { items } }
  }
  if (op === 'assign') {
    if (!('assignee_id' in body)) return v422('assignee_id', 'Field required')   // 后端 assignee_id 必填（可为 null），缺了是校验错，不当取消指派
    if (raw.closed) return err(409, 'alarm is closed; it can no longer be assigned', 'alarm_closed')
    const to = body.assignee_id
    let target = null
    if (to != null) {
      if (to === TEMP.id && !expired.has(TEMP.id) && CANDS[raw.station_id]?.some(([u]) => u === TEMP)) expired.add(TEMP.id)   // 他的授权刚到期：候选人列表是旧的
      target = candidates(raw, ctx).find((c) => who(c.u).id === to)?.u
      if (!target) return v422('assignee_id', 'assignee must be one of your candidates for this alarm (GET .../assignees)', 'invalid_assignee')
    }
    const from = raw.assignee
    Object.assign(raw, { assignee: target, assignee_lost: false })
    ev('assigned', { from, to: target })
    return item()
  }
  if (op === 'notes') {
    const text = String(body.text ?? '').trim()
    if (!text || [...text].length > 1000) return v422('text', 'note must be 1–1000 characters')
    ev('note', { text })
    const d = detailOf(out(raw), raw, ctx)
    return { status: 201, json: d.events[d.events.length - 1] }
  }
  // close
  const note = String(body.note ?? '').trim() || null
  if (!REASONS.includes(body.reason)) return v422('reason', 'reason must be one of the five manual reasons')
  if (note && [...note].length > 1000) return v422('note', 'note must be at most 1000 characters')
  if (body.reason === 'other' && !note) return v422('note', 'note is required when reason is other')
  if (raw.closed) return err(409, 'alarm is already closed', 'alarm_closed')
  if (raw.active) return err(409, 'alarm is still active and cannot be closed; open a maintenance window to silence it instead', 'alarm_active')
  Object.assign(raw, { closed: true, closed_at: iso(now), closed_by: ME, close_reason: body.reason, close_note: note })
  ev('closed', { reason: body.reason, note })
  return item()
}

// ---- 详情（GET /api/admin/alarms/{id}）----
function detailOf(a, raw, ctx) {
  const { who, write } = ctx
  const ev = []
  for (const e of raw._ev) {
    let detail = e.detail
    if (e.kind === 'assigned') {
      if ((e.detail.to === ME || e.detail.from === ME) && !write) continue   // 没有写能力的人不会被指派（同列表）
      const f = who(e.detail.from), t = who(e.detail.to)
      detail = { from: f?.id ?? null, to: t?.id ?? null, from_user: f, to_user: t }
    }
    ev.push({ id: 0, at: iso(e.at), kind: e.kind, actor_id: who(e.actor)?.id ?? null, actor_login: who(e.actor)?.login ?? '', detail })
  }
  ev.forEach((e, i) => { e._i = i })
  ev.sort((p, q) => Date.parse(p.at) - Date.parse(q.at) || p._i - q._i).forEach((e, i) => { e.id = Number(a.id) * 100 + i; delete e._i })
  const windows = wins.filter((w) => covers(w, a)).sort((p, q) => Date.parse(q.ends_at) - Date.parse(p.ends_at) || q.id - p.id).map((w) => winOut(w, ctx))
  const link = (r) => (r ? { id: Number(r.id), started_at: r.started_at, ended_at: r.ended_at, close_reason: r.close_reason } : null)
  const prev = a.prev_alarm_id == null ? null : rows.find((r) => r.id === String(a.prev_alarm_id))
  const next = rows.filter((r) => r.prev_alarm_id === Number(a.id)).sort((p, q) => Date.parse(q.started_at) - Date.parse(p.started_at))[0]
  return { ...itemOf(a, ctx), events: ev, events_truncated: false, windows, prev: link(prev), next: link(next) }
}

// ---- 维护窗口（PR-K）----
const MAX_S = { platform_admin: 30 * 24 * 3600, agent_admin: 7 * 24 * 3600, tenant_admin: 7 * 24 * 3600, site_manager: 7 * 24 * 3600, operator: 24 * 3600 }   // alarm_lifecycle.MAINT_MAX_S
const WIN_BODY = ['station_id', 'device_id', 'starts_at', 'ends_at', 'reason', 'alarm_id']
const WLIST = { mode: 'page', defaultSort: 'default', filters: { station_id: 'station_id', state: 'state' }, sorts: { default: [['starts_at', true], ['id', true]] } }
const winOut = (w, { who, maintWrite }) => {
  const { created_by, ended_by, ...x } = w, s = ST[w.station_id]
  return { ...x, station_code: s[0], station_name: s[1], created_by_login: who(created_by).login, ended_by_login: who(ended_by)?.login ?? null, state: winState(w), can_write: maintWrite }
}
function maintApi(method, p, q, me, sees, body, devs) {
  const acc = me?.caps?.maintenance?.access
  if (!acc || acc === 'none') return err(403, 'forbidden', 'forbidden')
  const endM = p.match(/^\/admin\/maintenance-windows\/(\d+)\/end$/)
  if (p !== '/admin/maintenance-windows' && !endM) return err(404, 'Not Found')
  if (endM ? method !== 'POST' : method !== 'GET' && method !== 'POST') return err(405, 'Method Not Allowed')
  init()
  const customer = !!me?.customer_side, write = acc === 'rw', now = Date.now()
  const meRef = { id: 9000, login: me?.username || 'dev', display_name: me?.display_name || me?.username || '我' }
  const who = (u) => (u === ME ? meRef : u && u.platform && customer ? MASKED : u ? { id: u.id, login: u.login, display_name: u.display_name } : null)
  const ctx = { who, maintWrite: write }
  const plat = me?.caps?.maintenance?.scope === 'platform'
  const gone = (what) => err(plat ? 404 : 403, `${what} not found or not in your scope`, plat ? 'not_found' : 'out_of_scope')
  if (method === 'GET') {
    const base = wins.filter((w) => sees(w.station_id)).map((w) => ({ ...w, state: winState(w, now) }))
    const r = mockList(base, Object.fromEntries(q.entries()), WLIST)
    r.items = r.items.map((w) => winOut(w, ctx))
    return { status: 200, json: r }
  }
  if (!write) return err(403, 'forbidden', 'forbidden')
  if (endM) {
    const w = wins.find((x) => x.id === Number(endM[1]))
    if (!w || !sees(w.station_id)) return gone(`window ${endM[1]}`)
    if (winState(w, now) === 'ended') return err(409, 'maintenance window has already ended', 'window_ended')
    const upcoming = Date.parse(w.starts_at) > now
    Object.assign(w, { ends_at: upcoming ? w.starts_at : iso(now), ended_by: ME, ended_early_at: iso(now) })
    // 同后端 unsuppress_expired（本站）：仍在触发、已没有窗口覆盖的解除屏蔽
    for (const a of rows) if (a.station_id === w.station_id && a.suppressed && !a.closed && a.active && !wins.some((x) => covers(x, a, now))) { a.suppressed = false; a._ev.push({ at: now, kind: 'unsuppressed', actor: null, detail: {} }) }
    return { status: 200, json: winOut(w, ctx) }
  }
  const extra = Object.keys(body).find((k) => !WIN_BODY.includes(k))
  if (extra) return v422(extra, 'Extra inputs are not permitted', 'validation_failed')
  let sid = body.station_id ?? null, dev = body.device_id ?? null, devCode = null
  if (body.alarm_id != null) {
    const a = rows.find((x) => x.id === String(body.alarm_id))
    if (!a || !sees(a.station_id)) return gone(`alarm ${body.alarm_id}`)
    if (sid != null && sid !== a.station_id) return v422('station_id', "station_id does not match the alarm's project")
    if (dev != null && dev !== a.device_id) return v422('device_id', 'device_id comes from the alarm; leave it empty')
    sid = a.station_id; dev = a.device_id; devCode = a.subject || null
  }
  if (sid == null) return v422('station_id', 'station_id or alarm_id is required')
  if (!ST[sid] || !sees(sid)) return gone(`station ${sid}`)
  if (dev != null && body.alarm_id == null) {
    const d = (devs?.() || []).find((x) => x.id === dev && x.project.id === sid)
    if (!d) return v422('device_id', 'device does not belong to this project')
    devCode = d.code
  }
  const off = /(Z|[+-]\d{2}:\d{2})$/
  if (typeof body.ends_at !== 'string' || !off.test(body.ends_at)) return v422('ends_at', 'time needs a UTC offset')
  if (body.starts_at != null && !off.test(body.starts_at)) return v422('starts_at', 'time needs a UTC offset')
  const starts = body.starts_at ? Date.parse(body.starts_at) : now, ends = Date.parse(body.ends_at)
  if (starts < now - 5 * M) return v422('starts_at', 'starts_at cannot be more than 5 minutes in the past')
  if (ends <= starts) return v422('ends_at', 'ends_at must be later than starts_at')
  if (ends <= now) return v422('ends_at', 'ends_at is already in the past')
  const reason = String(body.reason ?? '').trim()
  if (!reason || [...reason].length > 500) return v422('reason', 'reason must be 1–500 characters')
  const cap = MAX_S[me?.role]
  if (!cap) return err(403, 'no write access to maintenance on this project', 'forbidden')
  if ((ends - starts) / 1000 > cap) return { status: 422, json: { detail: [{ loc: ['body', 'ends_at'], msg: `window longer than your limit on this project (${cap} s)`, type: 'window_too_long', max_s: cap }], code: 'window_too_long' } }
  const w = { id: Math.max(0, ...wins.map((x) => x.id)) + 1, station_id: sid, device_id: dev, device_code: devCode, starts_at: iso(starts), ends_at: iso(ends), planned_ends_at: iso(ends),
    reason, source_alarm_id: body.alarm_id != null ? Number(body.alarm_id) : null, created_by: ME, created_at: iso(now), ended_by: null, ended_early_at: null }
  wins.push(w)
  return { status: 201, json: winOut(w, ctx) }
}
