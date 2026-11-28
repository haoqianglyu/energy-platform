// 本地模拟：告警中心只读接口（GET /api/admin/alarms、/api/admin/alarm-counts；契约见 newco/api_admin_alarms.py）。数据固定，截图可重复。
// 范围由 mock.js 传入 sees(站 id)。按角色看到的（截图用）：平台全部（有严重）；代理商管理员（惠山两站）只有警告和提示；
// 租户管理员（演示站）没有未处理；本项目角色（实验台）有严重。标 mine 的两条在输出时指派给当前登录的人（「我负责的」页签；巡查员没有写能力，不会被指派）。
// 行带上 PR-G 才加的 assignee_lost；有一条负责人是后端遮过的平台账号（id 为 null，「刻度云平台运维」）。
import { mockList, MockListError } from '../lib/listing.js'

const err = (status, detail, code) => ({ status, json: { detail, code } })
const H = 3600e3, M = 60e3
const ST = { 11: ['lab-air', '实验台空压站'], 12: ['lab-chiller', '实验台冷站'], 21: ['wx-hs-01', '惠山一号空压站'], 22: ['wx-hs-02', '惠山二号空压站'], 31: ['st-demo-01', '演示空压站'] }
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
const MASKED = { id: null, login: '刻度云平台运维', display_name: '刻度云平台运维' }   // PR-G：客户侧看到的平台账号
// [id, 站, 规则, 级别, 对象, 开始（小时前）, 恢复（小时前，null = 触发中）, 其他]
const PLAN = [
  [1, 11, 'pressure_low', 'critical', 'pt-1', 0.4, null, { value: 0.06, threshold: 0.1, repeat_count: 2, mine: true }],
  [2, 11, 'temp_high', 'warning', 'c1', 1.5, null, { value: 107.2, threshold: 105, acked: LAB }],
  [3, 11, 'power_nodata', 'warning', 'meter-c1', 5, 4.2, { assignee: LAB, acked: LAB }],
  [4, 12, 'chw_temp_high', 'warning', 'ch1', 2.2, null, { value: 12.8, threshold: 12, in_maintenance: true, assignee: NIGHT, assignee_lost: true }],
  [5, 12, 'gw_offline', 'critical', '', 9, 8.6, { acked: MASKED, assignee: MASKED }],
  [6, 11, 'dewpoint_high', 'info', 'ai-1', 26, 25, { closed: ['auto_recovered', null] }],
  [7, 11, 'pressure_low', 'critical', 'pt-1', 50, 49.5, { value: 0.04, threshold: 0.1, acked: LAB, assignee: LAB, closed: ['fixed', LAB, '调压阀卡滞，已清洗'] }],
  [8, 12, 'chw_temp_high', 'warning', 'ch2', 3, 2.5, { value: 12.4, threshold: 12, suppressed: true, in_maintenance: true }],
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
      acked: !!x.acked, acked_at: x.acked ? iso(started + 15 * M) : null, acked_by: x.acked ? x.acked.login : null, rule_text: rtext,
      ...closed, assignee: x.assignee ?? null, assignee_lost: !!x.assignee_lost, device_id: subject ? 1000 + id : null,
      suppressed: !!x.suppressed, in_maintenance: !!x.in_maintenance, repeat_count: x.repeat_count ?? 0, prev_alarm_id: null, source: 'platform',
      _mine: !!x.mine, _n: id,
    }
  })
}
const LIST = { mode: 'cursor', defaultSort: 'active', search: ['title', 'subject'], timeField: 'started_at',
  filters: { station_id: 'station_id', severity: 'severity', cond: '_cond', acked: '_acked', closed: '_closed', suppressed: '_sup' },
  sorts: { active: [['active', true], ['started_at', true], ['_n', true]], '-started_at': [['started_at', true], ['_n', true]], started_at: [['started_at', false], ['_n', false]],
    '-severity': [['_sev', true], ['started_at', true], ['_n', true]] } }
const SEV_RANK = { critical: 3, warning: 2, info: 1 }
const isOpen = (a) => !a.closed && !a.suppressed

export function alarmsApi(method, p, q, me, sees) {
  if (p !== '/admin/alarms' && p !== '/admin/alarm-counts') return null
  const acc = me?.caps?.alarms?.access
  if (!acc || acc === 'none') return err(403, 'forbidden', 'forbidden')
  if (method !== 'GET') return err(405, 'Method Not Allowed')
  init()
  const write = acc === 'rw', customer = !!me?.customer_side
  const meRef = { id: 9000, login: me?.username || 'dev', display_name: me?.display_name || me?.username || '我' }
  const vis = rows.filter((a) => sees(a.station_id)).map((a) => ({ ...a, assignee: a._mine && write ? meRef : a.assignee }))
  if (p === '/admin/alarm-counts') {
    const o = vis.filter(isOpen)
    return { status: 200, json: { open: o.length, active: o.filter((a) => a.active).length, unacked: o.filter((a) => !a.acked).length,
      critical: o.filter((a) => a.severity === 'critical').length, mine: write ? o.filter((a) => a._mine).length : 0 } }
  }
  const params = Object.fromEntries(q.entries())
  let base = vis.map((a) => ({ ...a, _cond: a.active ? 'active' : 'recovered', _acked: a.acked ? '1' : '0', _closed: a.closed ? '1' : '0', _sup: a.suppressed ? '1' : '0', _sev: SEV_RANK[a.severity] }))
  const asg = params.assignee_id
  if (asg) base = base.filter((a) => (asg === 'me' ? a._mine && write : String(a.assignee?.id) === asg))
  try {
    const r = mockList(base, params, LIST)
    r.items = r.items.map(({ _cond, _acked, _closed, _sup, _sev, _mine, _n, ...a }) => ({ ...a, agent_id: customer ? null : AGENT[a.station_id], can_ack: write, can_write: write }))
    return { status: 200, json: r }
  } catch (e) {
    if (e instanceof MockListError) return err(400, e.message, e.code)
    throw e
  }
}
