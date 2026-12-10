// 项目阶段（P1-08 前端；后端 newco/stage.py，P1-07）：跟进 lead → 已签合同 signed → 已交付 delivered。
// 接口每个项目带 stage / stage_name / stage_since / signed_on / delivered_on / lead_days / lead_overdue（contract_no 只给平台和本代理商）。
// 跟进超期只提醒、不自动处理；天数是后端配置（PROJECT_LEAD_REMIND_DAYS），前端只认 lead_overdue，不写死天数。
export const STAGE = { lead: '跟进', signed: '已签合同', delivered: '已交付' }
export const STAGE_KEYS = ['lead', 'signed', 'delivered']
// 徽标配色（类名写完整字面量，tailwind 才扫得到）：跟进 = 中性虚线，已签合同 = 主色，已交付 = 绿
export const STAGE_BADGE = {
  lead: 'border-dashed text-muted-foreground',
  signed: 'border-primary/40 bg-primary/8 text-primary',
  delivered: 'border-[var(--ui-success)]/45 bg-[var(--ui-success)]/10 text-[var(--ui-success-ink)]',
}
/** 「已跟进 N 天」；不在跟进阶段或天数未知返回 '' */
export const leadText = (p) => (p?.stage === 'lead' && p.lead_days != null ? `已跟进 ${p.lead_days} 天` : '')
/** 审核通过 = 跟进（后端开关 PROJECT_STAGE_FLOW，从 GET /api/admin/me 的 features 读）；没有这个字段按关（旧流程） */
export const stageFlow = (me) => me?.features?.project_stage_flow === true
/** 登记网关的项目下拉：只列已签合同和已交付的（后端 /api/admin/projects?view=brief&stage=signed,delivered） */
export const GATEWAY_STAGES = 'signed,delivered'
export const LEAD_DEVCFG_NOTE = '项目还在跟进阶段，签合同后才能配置网关和设备。'
