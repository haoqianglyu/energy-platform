// 告警中心（二期第 18 段，方案 s18-design §1.2 / §1.3）：页签 → 请求参数、文字表、顶栏角标文字。纯函数，tests/admin-alarms.test.mjs 覆盖。
// 接口见 newco/api_admin_alarms.py（GET /api/admin/alarms、GET /api/admin/alarm-counts）。

const OPEN = { closed: '0', suppressed: '0' }
/** 页签：params = 请求参数；count = 页签上的数取 alarm-counts 的哪一个（没有 = 不显示）；write = 只给有告警中心写能力的人 */
export const TABS = [
  { key: 'open', label: '未处理', params: OPEN, count: 'open' },
  { key: 'active', label: '触发中', params: { ...OPEN, cond: 'active' }, count: 'active' },
  { key: 'unacked', label: '未确认', params: { ...OPEN, acked: '0' }, count: 'unacked' },
  { key: 'mine', label: '我负责的', params: { ...OPEN, assignee_id: 'me' }, count: 'mine', write: true },   // 巡查员不会被指派
  { key: 'suppressed', label: '窗口内触发', params: { closed: '0', suppressed: '1' } },
  { key: 'all', label: '全部', params: {} },   // 不带状态条件（含已关闭）
]
export const DEFAULT_TAB = 'open'
export const tabsFor = (canWrite) => TABS.filter((t) => !t.write || canWrite)
/** 地址栏里的页签不认识或无权（巡查员带 ?tab=mine）→ 按默认页签 */
export const effectiveTab = (tab, canWrite) => (tabsFor(canWrite).some((t) => t.key === tab) ? tab : DEFAULT_TAB)
export const tabParams = (tab, canWrite) => ({ ...TABS.find((t) => t.key === effectiveTab(tab, canWrite)).params })

export const SEVERITY = { critical: '严重', warning: '警告', info: '提示' }
export const SEV_TONE = { critical: 'destructive', warning: 'warning', info: 'info' }
export const CLOSE_REASON = {
  fixed: '真实故障已处理', threshold: '工况正常（阈值不合适）', false_alarm: '误报（传感器、通信）', commissioning: '调试', other: '其他',
  auto_recovered: '提示级恢复后自动关闭', expired: '超期未处理，自动归档', legacy: '历史数据',
}

/** 持续时长（秒）→ 中文 */
export function dur(s) {
  const m = Math.floor(Math.max(0, Number(s) || 0) / 60)
  if (m < 1) return '不到 1 分钟'
  if (m < 60) return `${m} 分钟`
  const h = Math.floor(m / 60)
  if (h < 24) return m % 60 ? `${h} 小时 ${m % 60} 分` : `${h} 小时`
  return h % 24 ? `${Math.floor(h / 24)} 天 ${h % 24} 小时` : `${Math.floor(h / 24)} 天`
}

/** 行上的标记（灰标），顺序固定：维护中、窗口内触发、重复、关闭原因 */
export function rowMarks(a) {
  const out = []
  if (a.in_maintenance) out.push({ key: 'maint', text: '维护中' })
  if (a.suppressed) out.push({ key: 'suppressed', text: '窗口内触发' })
  if (a.repeat_count > 0) out.push({ key: 'repeat', text: `重复 ${a.repeat_count} 次` })
  if (a.closed) out.push({ key: 'closed', text: `已关闭 · ${CLOSE_REASON[a.close_reason] || a.close_reason || '未注明原因'}` })
  return out
}

/** 人名：后端遮过的平台账号（「刻度云平台运维」、id 为 null）原样显示；登录名 / 显示名都空时返回 '' */
export const personName = (u) => (u ? u.display_name || u.login || '' : '')

/** 顶栏角标：counts = alarm-counts 的响应，null = 没取到（不显示角标）。text = 角标文字（null 不显示）；tone = 严重色 / 中性 */
export function bellBadge(counts) {
  const n = counts?.open
  if (!Number.isFinite(n) || n <= 0) return { text: null, tone: 'none', label: Number.isFinite(n) ? '未处理告警 0 条' : '告警中心' }
  const crit = counts.critical > 0
  return { text: n > 99 ? '99+' : String(n), tone: crit ? 'destructive' : 'none', label: `未处理告警 ${n} 条${crit ? `，其中严重 ${counts.critical} 条` : ''}` }
}

// ---- 详情（PR-I，方案 §1.4）----

/** 操作人：系统事件（actor_login 为空）写「系统」；后端遮过的平台账号原样（「刻度云平台运维」） */
export const actorName = (e) => e?.actor_login || '系统'

/** 时间线一行：text = 这件事（一句中文）；extra = 附带的正文（备注、关闭说明），没有为 '' */
export function eventLine(e) {
  const d = e.detail || {}
  switch (e.kind) {
    case 'triggered': return { text: '触发', extra: d.value != null ? `触发值 ${d.value}${d.threshold != null ? `，阈值 ${d.threshold}` : ''}` : '' }
    case 'recovered': return { text: '恢复', extra: '' }
    case 'reopened': return { text: '再次触发', extra: d.repeat_count > 0 ? `第 ${d.repeat_count} 次重复` : '' }
    case 'acked': return { text: '确认', extra: '' }
    case 'assigned': {
      if (d.to == null && d.to_user == null) return { text: '取消指派', extra: '' }
      return { text: `指派给 ${personName(d.to_user) || '（未知账号）'}`, extra: '' }
    }
    case 'note': return { text: '备注', extra: d.text || '' }
    case 'closed': return { text: `关闭 · ${CLOSE_REASON[d.reason] || d.reason || '未注明原因'}`, extra: d.note || '' }
    case 'suppressed': return { text: '进入维护窗口', extra: '' }
    case 'unsuppressed': return { text: '维护窗口结束', extra: '' }
    default: return { text: String(e.kind || ''), extra: '' }   // escalated / notified 本期不会出现，出现了按类型原文
  }
}

/** 时间线：最新的在上（接口按时间正序给）；同一时刻按 id 倒序 */
export const newestFirst = (events) => [...(events || [])].sort((a, b) => (Date.parse(b.at) - Date.parse(a.at)) || (Number(b.id) - Number(a.id)))

/** 处置一栏：未关闭；或 关闭原因 + 关闭人（系统关闭写「系统」） */
export function disposition(a) {
  if (!a.closed) return { text: '未关闭', by: '', note: '' }
  return { text: CLOSE_REASON[a.close_reason] || a.close_reason || '未注明原因', by: personName(a.closed_by) || '系统', note: a.close_note || '' }
}

/** 在看板查看曲线：看板告警页，带站、「全部」状态、近 30 天和这一条（参数照运营概览的写法，站由看板 store.js 处理） */
export const dashboardAlarmQuery = (a) => '/alarms?' + new URLSearchParams({ station: String(a.station_id), status: 'all', since: '30', id: String(a.id) })

// ---- 处置（PR-J，方案 §1.5）----

/** 人能选的五种关闭原因（顺序和文字照计划 §5.3）；系统原因 auto_recovered / expired / legacy 不能由人选 */
export const CLOSE_CHOICES = ['fixed', 'threshold', 'false_alarm', 'commissioning', 'other']
/** 候选人的角色中文名（GET .../assignees 的 role） */
export const ROLE_NAME = { platform_admin: '平台管理员', agent_admin: '服务商管理员', tenant_admin: '租户管理员', site_manager: '管理员', operator: '运维员' }
export const NOTE_MAX = 1000
/** 字数：按字符（不按 UTF-16 码元）数，去掉首尾空白（后端 strip 后按字符数限 1000） */
export const noteLen = (s) => [...String(s ?? '').trim()].length
export const noteOk = (s) => { const n = noteLen(s); return n >= 1 && n <= NOTE_MAX }
/** 关闭弹窗能不能提交：选了五种之一；「其他」必须写说明；说明不超过 1000 字 */
export const closeReady = (reason, note) => CLOSE_CHOICES.includes(reason) && noteLen(note) <= NOTE_MAX && (reason !== 'other' || noteLen(note) > 0)
export const ACTIVE_HINT = '这条告警还在触发，不能关闭。确属已知、暂不处理的，用『屏蔽』。'
