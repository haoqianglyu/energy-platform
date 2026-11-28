// 维护窗口（二期第 18 段 PR-K，方案 s18-design §1.6）：页签 → 请求参数、北京时间、快捷结束时间、时长上限文字。纯函数，tests/admin-maintenance.test.mjs 覆盖。
// 接口见 newco/api_admin_alarms.py（GET / POST /api/admin/maintenance-windows、POST /{id}/end）。时间一律按北京时间（无夏令时），提交时带 +08:00。
import { cst } from '../monitor.js'

const H = 3600e3, BJ = 8 * H
/** 页签 → state 参数（「全部」不带） */
export const MAINT_TABS = [
  { key: 'active', label: '生效中' }, { key: 'upcoming', label: '未开始' }, { key: 'ended', label: '已结束' }, { key: 'all', label: '全部' },
]
export const DEFAULT_MAINT_TAB = 'active'
export const maintTab = (t) => (MAINT_TABS.some((x) => x.key === t) ? t : DEFAULT_MAINT_TAB)
export const maintParams = (t) => { const k = maintTab(t); return k === 'all' ? {} : { state: k } }
export const WIN_STATE = { active: '生效中', upcoming: '未开始', ended: '已结束' }
export const WIN_TONE = { active: 'warning', upcoming: 'info', ended: 'none' }

/** ms → 'YYYY-MM-DDTHH:mm:ss+08:00'（北京时间，带偏移；后端没有偏移的一律 422） */
export const bjIso = (ms) => `${cst(ms).replace(' ', 'T')}+08:00`
/** DateTimeField 的值（'YYYY-MM-DDTHH:mm'，北京时间）↔ ms */
export const fieldToMs = (v) => (v && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(v) ? Date.parse(`${v}:00+08:00`) : null)
export const msToField = (ms) => cst(ms).slice(0, 16).replace(' ', 'T')
/** 到明早 8 点（北京时间）：现在早于当天 08:00 → 当天 08:00；否则次日 08:00 */
export function nextMorning8(now = Date.now()) {
  const day0 = Math.floor((now + BJ) / 86400e3) * 86400e3 - BJ   // 北京时间当天 00:00
  const t = day0 + 8 * H
  return now < t ? t : t + 86400e3
}
/** 快捷结束时间：2 小时 / 8 小时 / 到明早 8 点 */
export const QUICK = [{ key: '2h', label: '2 小时' }, { key: '8h', label: '8 小时' }, { key: 'morning', label: '到明早 8 点' }]
export const quickEnd = (key, now = Date.now()) => (key === '2h' ? now + 2 * H : key === '8h' ? now + 8 * H : nextMorning8(now))

/** 422 window_too_long 的 detail[0].max_s（秒）→ 「你在这个项目上最长可以开 24 小时」；整天且超过 1 天的写天 */
export function limitText(maxS) {
  const s = Number(maxS)
  if (!(s > 0)) return '超过了你在这个项目上的时长上限'
  const h = s / 3600
  const t = h > 24 && Number.isInteger(h / 24) ? `${h / 24} 天` : Number.isInteger(h) ? `${h} 小时` : `${Math.round(s / 60)} 分钟`
  return `你在这个项目上最长可以开 ${t}`
}
/** 从接口错误里取 window_too_long 的上限：ApiError.items = 原始 detail 数组 */
export const tooLongMax = (e) => (e?.status === 422 && e.code === 'window_too_long' ? (e.items || []).find((x) => x?.max_s != null)?.max_s ?? null : undefined)
/** 写失败的提示：window_too_long 按 max_s 写上限，其余交给 errText */
export const maintErr = (e, errText) => { const m = tooLongMax(e); return m !== undefined ? limitText(m) : errText(e) }

export const scopeText = (w) => w.device_code || '整个项目'
export const END_ASK = '结束后，这个项目上仍在触发的告警重新计入未处理。'
export const SHIELD_NO_DEVICE = '这条告警没有关联设备，屏蔽的是整个项目的所有告警。'
export const SHIELD_STAYS = '屏蔽期间新触发的告警不计入未处理。这一条已经在触发，仍然留在未处理里，标『维护中』。'
export const REASON_MAX = 500
export const reasonOk = (s) => { const n = [...String(s ?? '').trim()].length; return n >= 1 && n <= REASON_MAX }
