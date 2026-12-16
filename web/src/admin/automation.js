// 自动化 A 期 R6：「自动化」页签和搭建页共用的纯函数。接口见 newco/api_admin_rules.py、api_admin_rule_versions.py。
// 显隐只认 /api/admin/me：开关 AUTOMATION_RULES 关时没有 features.automation，页签不出；能不能改以接口回的 can_edit 为准（按站判）。
import { bjDay, hhmm } from '@/format.js'

export const canSeeAutomation = (me) => me?.features?.automation === true && (me?.caps?.automation?.access || 'none') !== 'none'

export const SEV = { critical: ['严重', 'destructive'], warning: ['警告', 'warning'], info: ['提示', 'info'] }   // [名字, 徽标颜色]
export const INK = { b: 'font-semibold', critical: 'font-semibold text-destructive', warning: 'font-semibold text-warning-ink', info: 'font-semibold' }   // 一句人话里各段的样式
export const STATUS = { enabled: ['启用中', 'success'], draft: ['草稿', 'warning'], disabled: ['已停用', 'none'] }

/** 北京时间：今天 10:42 / 昨天 20:30 / 12-12 08:05 / 往年带年份 */
export function when(t, now = Date.now()) {
  const d = bjDay(t, ''), today = bjDay(new Date(now).toISOString())
  if (!d) return ''
  const [year, month, date] = d.split('-'), clock = hhmm(t)
  return d === today ? `今天 ${clock}` : d === bjDay(new Date(now - 864e5).toISOString()) ? `昨天 ${clock}` : today.startsWith(`${year}-`) ? `${month}-${date} ${clock}` : `${d} ${clock}`
}

/** 状态下面那行小字：{ text, warn }；没有要说的 → null */
export function rowNote(r) {
  if (r.status === 'draft') return { text: '还没发布过' }
  if (r.status === 'disabled') {
    const day = when(r.disabled_at).replace(/ \d\d:\d\d$/, '')
    return { text: `${[r.disabled_by, day].filter(Boolean).join(' ')} 停用${r.disabled_reason ? `：${r.disabled_reason}` : ''}`.trim(), draft: r.has_draft }
  }
  return r.has_draft ? { text: '有未发布的改动', warn: true } : null
}

/** 粘进来的制表符之类换成空格：接口不收控制字符 */
export const oneLine = (s) => String(s ?? '').replace(/[\x00-\x1f\x7f]+/g, ' ').trim()

/** 报错 → 一句话。409 不走 errText（那边按关键词翻译的是别的接口） */
export function ruleErr(e, what = '操作') {
  if (!e?.status) return '请求没有发出去（网络不通或服务没响应），请重试。'
  if (e.status === 403) return '没有权限改这个项目的规则。'
  if (e.status === 404) return e.code === 'feature_disabled' ? '自动化功能没有开启。' : '这条规则不存在，或已不在你的可见范围。'
  if (e.code === 'rule_invalid') return `设备或读数变了，这条规则现在用不了：${[...new Set((e.items || []).filter((i) => i.level === 'error').map((i) => i.msg))].slice(0, 3).join('；')}。`
  if (e.code === 'validation_failed') return '填的内容不合要求，改一下再试。'   // detail 是给开发看的英文
  const d = e.info?.message || (typeof e.detail === 'string' ? e.detail : '')
  return d && !/^HTTP \d+$/.test(d) ? `${d.replace(/。$/, '')}。` : `${what}没有成功（HTTP ${e.status}），请重试。`
}
