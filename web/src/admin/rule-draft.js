// 规则搭建页（自动化 A 期 R6b）的纯函数：规则内容（newco.rule/1，格式和校验见 newco/rule_schema.py）的缺省值、读进来时的整理、下拉选项。
// 校验和一句人话都不在前端算：每次存完用服务端回的。没露出来的字段（平均值 agg / window_s、指定读数 keys、通知占位）原样保留。
import { Clock, Gauge, Power, Unplug } from '@lucide/vue'

export const SCHEMA = 'newco.rule/1', TARGET = '$target'
export const TYPES = [['threshold', Gauge, '读数超限', '高于或低于某个值', '比如出口压力低于 0.6 MPa'], ['schedule', Clock, '到点或时段', '几点，或一段时间', '比如每天 20:00 以后'],
  ['state_change', Power, '设备状态', '开机、停机、故障、离线', '比如空压机故障、离线'], ['data_gap', Unplug, '数据中断', '多久没有数据', '比如电表 10 分钟没有数据']]
export const LEAVES = [['compare', '读数'], ['period', '时间段'], ['state', '设备状态'], ['fresh', '数据新鲜']]
export const OPS = [['<', '低于'], ['<=', '不高于'], ['>', '高于'], ['>=', '不低于']]
export const STATES = [['running', '正在运行'], ['stopped', '停机'], ['fault', '故障'], ['offline', '离线']]
// [键, 文字, days, calendar]：「按不按节假日调休」和「哪些天」合成一个下拉
export const DAYS = [['all', '每天', 'all'], ['workday', '工作日（按节假日调休）', 'workday'], ['offday', '休息日（按节假日调休）', 'offday'],
  ['mon-fri', '周一到周五', 'workday', false], ['sat-sun', '周六、周日', 'offday', false], ['list', '自己选星期', [1, 2, 3, 4, 5]]]
export const UNITS = [[3600, '小时'], [60, '分钟'], [1, '秒']]

const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v)
const copy = (v) => JSON.parse(JSON.stringify(v))

export const newTrigger = (type, targets = []) => ({ type, ...{ threshold: { targets, op: '<' }, schedule: { days: 'all', during: ['20:00', '08:00'] }, state_change: { targets, to: 'fault' }, data_gap: { targets, gap_s: 600 } }[type] })
export const newLeaf = (type, targeted) => ({ type, ...{ compare: { op: '<' }, period: { days: 'workday', during: ['08:00', '20:00'] }, state: { is: 'running' }, fresh: { devices: targeted ? [TARGET] : [] } }[type] })
/** 不取平均了，按当前读数判断（第一版不让新选平均值，接口写进来的能去掉） */
export function plain(o) { delete o.agg; delete o.window_s }
/** 只有读数会来回跳，要攒一会儿；别的情况一出现就算 */
const HOLD = { threshold: 180 }
export const blank = (type = 'threshold') => ({ schema: SCHEMA, trigger: newTrigger(type), hold: { for_s: HOLD[type] || 0, clear_after_s: 120 }, actions: [{ type: 'alarm', severity: 'warning' }] })

/** 换一种开始方式：设备留着，「连续多久」回到这种方式的缺省；条件、恢复要多久、动作不动 */
export function retype(content, type) {
  const old = content.trigger.targets
  content.trigger = newTrigger(type, type === 'schedule' ? undefined : old || [])
  content.hold.for_s = HOLD[type] || 0
}

/** 内容 → 搭建页能放心读写的一份（不改传进来的）。草稿可以没填完、可以是接口写进来的任意样子：缺的、形状不对的补成空，其余一个字段不丢 */
export function normalize(content) {
  const c = isObj(content) ? copy(content) : {}
  c.schema ??= SCHEMA
  if (!isObj(c.trigger)) c.trigger = {}
  if ('targets' in c.trigger && !Array.isArray(c.trigger.targets)) c.trigger.targets = []
  if (!isObj(c.hold)) c.hold = {}
  if (c.conditions !== undefined) {
    const group = (g) => { g.items = (Array.isArray(g.items) ? g.items : []).filter(isObj); return g }
    if (isObj(c.conditions)) { group(c.conditions).items.forEach((x) => 'items' in x && group(x)) } else delete c.conditions
  }
  c.actions = (Array.isArray(c.actions) ? c.actions : []).filter(isObj)
  if (!c.actions.some((a) => a.type === 'alarm')) c.actions.unshift({ type: 'alarm' })
  return c
}

/** 输入框里的字 → 存进内容的值：空 = null（还没填）；不是数字就原样存，让校验说「要填数字」，刷新后字还在 */
export function parseNum(text) {
  const s = String(text ?? '').trim()
  return s === '' ? null : /^-?(\d+\.?\d*|\.\d+)$/.test(s) ? Number(s) : s
}
/** 8:00、8：00、800 → 08:00；认不出的原样 */
export function parseTime(text) {
  const s = String(text ?? '').trim(), m = /^(\d{1,2})[:：]?(\d{2})$/.exec(s)
  return m ? `${m[1].padStart(2, '0')}:${m[2]}` : s
}
/** 秒 → [数, 单位秒数]：用能整除的最大单位；0、没填按分钟 */
export const splitSecs = (s) => { const u = Number.isInteger(s) && s > 0 ? UNITS.find(([n]) => s % n === 0)[0] : 60; return [Number.isInteger(s) ? s / u : s, u] }
export const joinSecs = (n, unit) => (typeof n === 'number' ? Math.round(n * unit) : n)

export const dayKey = (o) => { const d = o.days ?? 'all'; return Array.isArray(d) ? 'list' : DAYS.find(([, , x, cal]) => x === d && (d === 'all' || (cal === false) === (o.calendar === false)))?.[0] || '' }
export function setDays(o, key) {
  const [, , d, cal] = DAYS.find(([k]) => k === key)
  o.days = copy(d)
  if (cal === false) o.calendar = false; else delete o.calendar
}

// ---------- 下拉：选项 [值, 文字]；存着的值已经不在选项里（设备移出、读数撤掉）时补一项，不让下拉变空 ----------
const keep = (opts, v, text) => (v == null || v === '' || opts.some(([x]) => x === v) ? opts : [...opts, [v, text]])
const gone = (id) => (id === TARGET ? '触发的那台设备' : `设备 #${id}（不在本项目）`)
export const devName = (lib, id) => lib.find((d) => d.id === id)?.name || gone(id)
/** ids：涉及的设备（$target 展开成触发设备）；它们共有的读数 */
export function points(lib, ids) {
  const ds = ids.map((i) => lib.find((d) => d.id === i)).filter(Boolean)
  return ds.length ? ds[0].points.filter((p) => ds.every((d) => d.points.some((x) => x.key === p.key))) : []
}
export const keyOpts = (lib, ids, key) => keep(points(lib, ids).map((p) => [p.key, p.name]), key, `${key}（选的设备没有）`)
export const unitOf = (lib, ids, key) => lib.filter((d) => ids.includes(d.id)).flatMap((d) => d.points).find((p) => p.key === key)?.unit || ''
/** 做得了这件事的设备：读数类要有读数；状态类要判断得出这种状态 */
export const devOpts = (lib, can) => lib.filter(can).map((d) => [d.id, d.name])
export const hasPoints = (d) => d.points.length > 0
export const withCurrent = (opts, v) => (Array.isArray(v) ? v : [v]).reduce((o, x) => keep(o, x, gone(x)), opts)
export const stateOpts = (lib, ids, v) => { const ds = ids.map((i) => lib.find((d) => d.id === i)).filter(Boolean)
  return STATES.filter(([s]) => s === v || !ds.length || ds.every((d) => d.states.includes(s))) }

/** 问题在哪一栏（发布前检查里用）：path 同 rule_schema.py */
export function pathLabel(path) {
  const c = /^conditions\.items\.(\d+)(?:\.items\.(\d+))?/.exec(path)
  if (c) return c[2] === undefined ? `第 ${+c[1] + 1} 条条件` : `第 ${+c[1] + 1} 条条件（组）里的第 ${+c[2] + 1} 条`
  return { 'trigger.type': '出现什么情况', 'trigger.targets': '哪台设备', 'trigger.key': '哪个读数', 'trigger.op': '到什么程度', 'trigger.value': '到什么程度', 'trigger.clear': '恢复值', 'trigger.to': '变成什么状态',
    'trigger.gap_s': '多久没有数据', 'trigger.keys': '指定的读数', 'trigger.window_s': '取平均的时间', 'trigger.at': '几点', 'trigger.during': '时间', 'trigger.days': '哪些天', 'hold.for_s': '连续多久', 'hold.clear_after_s': '恢复要持续' }[path]
    || (/^actions\.\d+\.severity$/.test(path) ? '告警级别' : /^actions\.\d+\.title$/.test(path) ? '告警标题' : path.startsWith('conditions') ? '条件' : '')
}
