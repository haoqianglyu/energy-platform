// 年费许可：状态中文名、配色、剩余天数文字、看板横幅规则。管理平台和看板两个入口共用（计划第 14 段）。
// 后端口径见 newco/license.py：active / expiring（30–0 天）/ grace（过期 1–15 天）/ suspended（> 15 天）/ archive_due（> 6 个月）；
// not_activated（未开通，P1-07）：只在项目处于跟进阶段、还没有任何许可行时出现——还没签合同，不是欠费停用：
// 中性虚线徽标（不用红 / 橙），不算停服，看板不出欠费横幅，剩余天数一栏写「签合同后开通」（P1-08 正式文案）。
// kind = internal 的永远 active，界面显示「内部」。客户侧接口不带 kind / note，只有状态、起止日期、剩余天数。
import { todayBJ } from './lib/listing.js'

export const LIC_LABEL = { active: '正常', expiring: '30 天内到期', grace: '宽限期', suspended: '已停服', archive_due: '待归档', not_activated: '未开通', internal: '内部' }
export const LIC_KEYS = ['active', 'expiring', 'grace', 'suspended', 'archive_due', 'not_activated', 'internal']
export const licKey = (l) => (!l ? null : l.kind === 'internal' ? 'internal' : l.state)
// 正常 = 绿（--ui-success，12-04 强哥：灰色看着像停用），到期 = 暖色，宽限 = 橙（--ui-orange，深浅色各一值，与停服红拉开），停服 = 红，内部 = 灰
// 类名必须写成完整字面量（不能用模板插值），tailwind.css 用 @source 扫描本文件
export const LIC_BADGE = {
  active: 'border-[var(--ui-success)]/45 bg-[var(--ui-success)]/10 text-[var(--ui-success-ink)]',
  expiring: 'border-[var(--ui-warning)]/50 bg-[var(--ui-warning)]/10 text-[var(--ui-warning-ink)]',
  grace: 'border-[var(--ui-orange)]/50 bg-[var(--ui-orange)]/12 text-[var(--ui-orange-ink)]',
  suspended: 'border-destructive/50 bg-destructive/10 text-destructive',
  archive_due: 'border-destructive/40 text-destructive',
  not_activated: 'border-dashed border-primary/40 bg-primary/5 text-primary',
  internal: 'border-dashed text-muted-foreground',
}
export const LIC_DOT = { active: 'bg-[var(--ui-success)]', expiring: 'bg-[var(--ui-warning)]', grace: 'bg-[var(--ui-orange)]', suspended: 'bg-destructive', archive_due: 'bg-destructive', not_activated: 'bg-transparent ring-1 ring-primary/70', internal: 'bg-muted-foreground/40' }

export const BANNER_TONE = {
  notice: 'border-[var(--ui-warning)]/35 bg-[var(--ui-warning)]/6 text-foreground [&_svg]:text-[var(--ui-warning-ink)]',
  urgent: 'border-[var(--ui-warning)]/70 bg-[var(--ui-warning)]/16 text-[var(--ui-warning-ink)]',
  grace: 'border-[var(--ui-orange)]/55 bg-[var(--ui-orange)]/12 text-[var(--ui-orange-ink)]',
  suspended: 'border-destructive/50 bg-destructive/10 text-destructive',
}
export const NOT_ACTIVATED_TEXT = '签合同后开通'
export const NOT_ACTIVATED_TIP = '项目还在跟进阶段，标记已签合同时开通年费许可'
export const SUSPENDED_TEXT = '服务已到期，数据仍在采集，续费后立即恢复'
export const GRACE_DAYS = 15
const pad = (n) => String(n).padStart(2, '0')
export const ymd = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
export const addDays = (s, n) => { const d = new Date(`${s}T00:00:00`); d.setDate(d.getDate() + n); return ymd(d) }
/** 加 n 年再减一天：2026-11-16 起一年 → 2027-11-15 */
export const plusYear = (s, n = 1) => { const d = new Date(`${s}T00:00:00`); d.setFullYear(d.getFullYear() + n); d.setDate(d.getDate() - 1); return ymd(d) }
/** 北京时间的今天（报备通过、续费的许可起始日默认值；原来取浏览器本地日期，非北京时区在北京 0–8 点会早一天） */
export const todayYmd = () => todayBJ()

/** 剩余天数的一句话 */
export function daysText(l) {
  if (!l) return '—'
  if (l.state === 'not_activated') return NOT_ACTIVATED_TEXT
  if (l.kind === 'internal' || l.days_left == null) return l.state === 'suspended' && !l.ends_on ? '没有许可' : '长期'
  const d = l.days_left
  return d > 0 ? `剩 ${d} 天` : d === 0 ? '今天到期' : `已过期 ${-d} 天`
}

const ADMIN_ROLES = ['site_manager', 'tenant_admin', 'agent_admin', 'platform_admin']
/**
 * 看板顶部横幅：expiring 且 ≤ 30 天 → 只给管理类角色（≤ 7 天变醒目）；grace / suspended / archive_due → 所有人。
 * 返回 { tone: 'notice' | 'urgent' | 'grace' | 'suspended', title, text } 或 null。只在站内显示，不发短信 / 邮件。
 * contact = 经销商的客服联系方式（brand.js renewContact，P1-18）；有就接在「请联系服务商续费」后面，空 = 原文案
 */
export function bannerFor(l, roles = [], contact = '') {
  if (!l || l.kind === 'internal') return null
  if (l.state === 'not_activated') return null   // 未开通 = 跟进阶段还没签合同，不是欠费：不出任何横幅（P1-08）
  const admin = roles.some((r) => ADMIN_ROLES.includes(r)), end = l.ends_on
  if (l.state === 'expiring' && admin && l.days_left != null && l.days_left <= 30) {
    const urgent = l.days_left <= 7
    return { tone: urgent ? 'urgent' : 'notice', title: l.days_left === 0 ? '年费许可今天到期' : `年费许可还剩 ${l.days_left} 天`,
      text: `本项目的许可 ${end} 到期。请联系服务商续费${contact ? `（${contact}）` : ''}；到期后有 ${GRACE_DAYS} 天宽限期，期间一切照常。` }
  }
  if (l.state === 'grace') return { tone: 'grace', title: '年费许可已到期，处于宽限期',
    text: `许可已于 ${end} 到期，宽限期到 ${addDays(end, GRACE_DAYS)}。之后报告和 AI 分析会暂停，实时数据和告警照常。${contact ? `续费请联系服务商：${contact}。` : ''}` }
  if (l.state === 'suspended' || l.state === 'archive_due') return { tone: 'suspended', title: '服务已到期',
    text: '数据仍在采集，续费后立即恢复。报告和 AI 分析已暂停，实时数据、历史和告警照常。' + (contact ? `续费请联系服务商：${contact}。` : '') }
  return null
}
export const isLicenseSuspended = (e) => e?.code === 'license_suspended'
