// 看板 AI 问答（P2-13a）的纯函数：给人看的固定说明、候选和数据来源的显示。接口见 docs/api/CHANGELOG.md 的 P2-12a / 12b 段。
import { bjMinute } from '../../format.js'

// 失败、拒答、建任务出错一律用这里的固定说明，不显示后端或网络的原始错误文本。
export const POLL_MS = 1000              // 轮询间隔
export const POLL_MAX_MS = 240_000       // 建任务起最长 240 秒（同后端「建任务起总时长」，起点 = POST 响应的 created_at）
const SKEW_MS = 30_000                   // created_at 和本机时间差不到 30 秒才用它；差 30 秒及以上（本机时钟不准）改用发 POST 前的本机时间

/** 轮询截止时刻（本机毫秒）：created_at + 240 秒；拿不到 created_at 或本机时钟明显不准时用发 POST 前的本机时间 */
export function deadlineOf(createdAt, before) {
  const c = Date.parse(createdAt ?? '')
  return (Number.isFinite(c) && Math.abs(c - before) < SKEW_MS ? c : before) + POLL_MAX_MS
}
export const OPEN = ['queued', 'running']

export const FAIL_TEXT = {
  queue_timeout: '排队超时，没有开始回答，请稍后再问',
  timeout: '回答超时，请换个问法或稍后再问',
  internal: '问答出错了，请稍后再问',
}
export const FAIL_DEFAULT = FAIL_TEXT.internal
export const REFUSED_TEXT = '本站今天的 AI 问答费用已到上限，明天再问'
export const SCOPE_TEXT = '我只能回答本站设备、用能、告警和平台使用相关的问题'   // 同后端 newco/agent_chat.py
export const USER_DAILY_TEXT = '你今天的提问次数已到上限（200 次），明天再问'
export const WAIT_TEXT = '等了 4 分钟还没有结果，请稍后再问'
export const LOST_TEXT = '取结果失败，请稍后再问'
export const SENT_MAYBE_TEXT = '可能已提交，请稍候查看或重试'

/** 一轮结束后给人看的说明（failed / refused / 超时）；其他状态 null */
export function endNote(r) {
  if (r?.status === 'failed') return FAIL_TEXT[r.fail_reason] || FAIL_DEFAULT
  if (r?.status === 'refused') return r.refuse_reason === 'out_of_scope' ? SCOPE_TEXT : REFUSED_TEXT
  return [...OPEN, 'done', 'need_pick'].includes(r?.status) ? null : FAIL_DEFAULT   // 约定外的状态：按出错说
}

const wait = (s) => (s >= 3600 ? `${Math.ceil(s / 3600)} 小时` : s >= 60 ? `${Math.ceil(s / 60)} 分钟` : `${s} 秒`)
/** 建任务失败 → 固定说明（429 限流 / 当日费用满给友好提示） */
export function askError(e, picking = false) {
  if (e?.timeout) return SENT_MAYBE_TEXT   // 建任务请求超时：服务端可能已经建了（接口没有幂等键，前端没法去重）
  if (e?.status === 429 && e.code === 'daily_quota_exceeded') return REFUSED_TEXT
  if (e?.status === 429 && e.code === 'user_daily_limit') return USER_DAILY_TEXT
  if (e?.status === 429) return e.retryAfter ? `问得太快了，请 ${wait(e.retryAfter)}后再问` : '问得太快了，请稍后再问'
  if (e?.status === 422) return picking ? '这组候选已失效，请重新提问' : '问题要 1–500 字，请改一下再问'
  if (e?.status === 402) return '项目年费已到期，暂停使用'
  if (e?.status === 403 || e?.status === 404) return 'AI 问答目前不可用（未开启或没有权限）'
  return '提交失败，请稍后再问'
}

/** 候选设备：名称（位号） */
// 「名称（位号）」；名称自己以括号结尾（「1# 空压机（75 kW 定频）」）时并进同一个括号，不套两层（同 newco/agent/chat.py device_label）
export const deviceLabel = (c) => {
  if (!c?.code) return c?.name || ''
  const m = /^(.+?)\s*[（(]([^（）()]+)[)）]\s*$/.exec(c.name || '')
  return m ? `${m[1]}（${m[2]}，${c.code}）` : `${c.name || ''}（${c.code}）`
}
/** 区域路径：数组用「 / 」连 */
export const areaText = (a) => (Array.isArray(a) ? a : [a]).filter(Boolean).join(' / ')

export const PICK_TEXT = '找到几台可能的设备，请点选你问的是哪一台'
export const PICK_NEAR_TEXT = '本站没有完全对得上的设备，下面是相近的，请点选你问的是哪一台'   // 同后端 newco/agent_chat.py
const sameName = (c) => String(c.name || '').replace(/[#＃]/g, '号').replace(/\s+/g, '')
/** 候选的两行字：名称一样（「1# 空压机」和「1号空压机」也算）的，把不同的地方（区域，其次类型）提到第一行；都一样就说明只有位号不同 */
export function pickRows(cands) {
  const names = cands.map(sameName)
  return cands.map((c, i) => {
    const twins = cands.filter((x, j) => j !== i && names[j] === names[i])
    const area = areaText(c.area)
    const sub = [area || '未分区域', c.type_name]
    if (!twins.length) return { title: deviceLabel(c), sub: sub.filter(Boolean).join(' · ') }
    const diff = [[area, (x) => areaText(x.area)], [c.type_name, (x) => x.type_name]].find(([v, get]) => v && twins.every((x) => get(x) !== v))?.[0]
    if (!diff) sub.push('名称相同，看位号区分')
    return { title: deviceLabel(diff ? { ...c, name: `${c.name} · ${diff}` } : c), sub: sub.filter(Boolean).join(' · ') }
  })
}
// agent 写的是站本地「YYYY-MM-DD HH:MM」，原样显示；带时区的时间戳按北京时间显示
const t16 = (s) => (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/.test(String(s)) ? String(s) : bjMinute(s, String(s)))
/** 数据来源的时间：start–end，或某个时刻 */
export function sourceTime(s) {
  if (s?.start && s?.end) return `${t16(s.start)} – ${t16(s.end)}`
  return s?.at ? t16(s.at) : ''
}
