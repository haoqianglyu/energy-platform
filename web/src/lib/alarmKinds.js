// 告警类型（99zi，产品决策）：一次性事件开出即结束（ended_at = started_at），没有「进行中 / 持续 / 恢复」，页面显示「发生于 <时间>」。
// 按规则（rule）判断，不按 ended_at == started_at 判断。和 newco/alarm_kinds.py 的 EVENT_RULES 保持一致（tests/test_alarm_kinds.py 核对）。
export const EVENT_RULES = Object.freeze(['gateway_new_ip'])

export const isEventAlarm = (a) => !!a && EVENT_RULES.includes(a.rule)

/** 状态徽标文字：事件 → 「事件」；其余按 active（看板叫「进行中」，管理平台叫「触发中」） */
/** 看板告警页顶部：「进行中 N · 待处理 M」，M = 「当前」页签条数（含未确认的事件）；M 等于 N 时只显示「进行中 N」 */
export const headCounts = (c) => (c && c.pending != null && c.pending !== c.active
  ? [['进行中', c.active], ['待处理', c.pending]] : [['进行中', c?.active ?? 0]])

export const conditionText = (a, activeText = '触发中') => (isEventAlarm(a) ? '事件' : a?.active ? activeText : '已恢复')
