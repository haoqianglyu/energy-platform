// 看板「用能分析」（P1-16，规划 3.6 条目 9）的纯函数：时间范围、下钻层级、提示、表格行、跳历史曲线、两张图的配置。
import { bjDay, hhmm } from './format.js'
// 口径以后端为准（newco/api_energy.py、PR #119）：这里只决定怎么显示，不重算电量。
export const RANGES = [['today', '今日'], ['yesterday', '昨日'], ['7d', '近 7 天'], ['this_month', '本月'], ['last_month', '上月'], ['custom', '自定义']]
export const CUSTOM_MAX_DAYS = 366
const DAY = 86400e3
const DATE = /^\d{4}-\d{2}-\d{2}$/

/** 接口参数：预设范围给 range，自定义给 start / end（YYYY-MM-DD，含 end 当天） */
export const rangeQuery = (r) => (r.key === 'custom' ? { start: r.start, end: r.end } : { range: r.key })
/** 堆叠柱粒度：今日 / 昨日按小时，其余按日 */
export const trendInterval = (key) => (key === 'today' || key === 'yesterday' ? 'hour' : 'day')
/** 自定义范围的问题（空串 = 可以查） */
export function customError(start, end) {
  if (!DATE.test(start || '') || !DATE.test(end || '')) return '请选择开始和结束日期'
  const d = (Date.parse(end) - Date.parse(start)) / DAY
  if (d < 0) return '结束日期不能早于开始日期'
  if (d + 1 > CUSTOM_MAX_DAYS) return `最长 ${CUSTOM_MAX_DAYS} 天`
  return ''
}
/** 北京时间的日期 YYYY-MM-DD（往前 back 天）。只用来给自定义日期框填缺省值和上限；后端按站点时区切天，
 *  现有站都是北京时间（P1-15 口径 14），以后有非北京时区的站再改成取 breakdown 返回的 tz */
export const bjDate = (back = 0, now = Date.now()) => new Date(now + 8 * 3600e3 - back * DAY).toISOString().slice(0, 10)

export function fmtKwh(v) {
  if (v == null || Number.isNaN(v)) return '—'
  return new Intl.NumberFormat('zh-CN', { maximumFractionDigits: Math.abs(v) >= 100 ? 0 : 1 }).format(v)
}
export const fmtPct = (x, dp = 1) => (x == null ? '—' : `${(x * 100).toFixed(dp)}%`)

/** 总用电这段时间一条数都没有（覆盖率 0）：卡片不给 0 kWh，环比也不给（否则是 −100%） */
export const totalNoData = (bd) => !!bd?.total && bd.total.meters > 0 && bd.total.coverage === 0

/** 环比：本期总用电比上一个同长周期；上期没数（0）、本期总用电无数据不给 */
export function mom(bd) {
  const p = bd?.prev?.total_kwh, t = bd?.total?.kwh
  if (!p || p <= 0 || t == null || totalNoData(bd)) return null
  return { pct: (t - p) / p, prev: p, rough: !!bd.prev.incomplete || !!bd.total.incomplete }
}

/** 一项（或一个合计）旁边的标记：数据不全（覆盖率）、按功率估算 */
export function tags(x) {
  const out = []
  if (x?.incomplete) out.push({ kind: 'incomplete', text: x.coverage == null ? '数据不全' : `数据不全（覆盖率 ${fmtPct(x.coverage, 0)}）` })
  if (x?.estimated) out.push({ kind: 'estimated', text: '按功率估算' })
  return out
}

/** 未分项的状态：none 没有总表 / nodata 总表这段时间一条数都没有 / partial 总表数据不全且分表之和暂时超过总表 /
 *  over 分表之和超过总表（数据完整，多半是变比或配置错）/ ok 有数。nodata、partial 时后端也会给 over_total，但不能指向变比 */
export function uncState(bd) {
  if (!bd || bd.no_total || !bd.unclassified) return 'none'
  const t = bd.total
  if (t.source === 'total_meters' && t.meters > 0 && t.coverage === 0) return 'nodata'
  if (!bd.unclassified.over_total) return 'ok'
  return t.incomplete ? 'partial' : 'over'
}
export const UNC_TEXT = { nodata: '—（总表无数据）', partial: '总表数据不全，未分项不可用', over: '分表之和超过总表，请检查' }

/** 页面顶部的提示：error = 要人去查的，warn = 数字要打折看的，info = 口径说明 */
export function notices(bd) {
  if (!bd) return []
  const out = [], t = bd.total, un = bd.unclassified, st = uncState(bd)
  if (st === 'partial') out.push({ key: 'over_total_partial', level: 'warn', text: `总表数据不全，分表之和暂时超过总表，未分项不可用（总表覆盖率 ${fmtPct(t.coverage, 0)}）。等总表数据补齐后再看。` })
  if (st === 'over') out.push({ key: 'over_total', level: 'error', text: `${un.message || '分表之和超过总表，请检查'}：可能是互感器变比配错，或者把总表配成了分表。超出时不显示未分项。` })
  if (bd.no_total) out.push({ key: 'no_total', level: 'info', text: `${bd.no_total_message || '未配置总表'}：总用电按全部分表之和计，不显示未分项。` })
  else if (st === 'nodata') out.push({ key: 'total_no_data', level: 'error', text: '总表在这段时间没有任何数据（可能还没接入电能测点），总用电和未分项不可用。' })
  else if (t.meters > 1) out.push({ key: 'multi_total', level: 'info', text: `总表 ${t.meters} 块，相加。` })
  if (bd.no_total && bd.no_point_meters > 0) out.push({ key: 'no_point_meters', level: 'warn', text: `有 ${bd.no_point_meters} 块分表没配电能 / 功率测点，没算进总用电；它们在分项里显示 0 kWh、标「数据不全」。` })
  if (t.incomplete && st !== 'nodata' && st !== 'partial') out.push({ key: 'incomplete', level: 'warn', text: `总用电数据不全（覆盖率 ${fmtPct(t.coverage, 0)}），缺的部分没有补，数字偏小。` })
  if (t.estimated || bd.classified?.estimated) out.push({ key: 'estimated', level: 'info', text: '有电表没有电能读数，按功率估算，标「按功率估算」。' })
  if (bd.uncapped_meters > 0) out.push({ key: 'uncapped', level: 'info', text: `${bd.uncapped_meters} 块电表没有额定功率 / 最大功率，读数跳变识别不了，建议在用电分类里配最大功率。` })
  return out
}

export const UNCLASSIFIED = '_unclassified'
const GREY_KEYS = [UNCLASSIFIED, '_uncategorized', 'none']
/** 表格 / 环形图的行。按大类那一层把「未分项」加在最后（一直显示，超总表时没有数值） */
export function rows(bd) {
  if (!bd) return []
  const out = bd.items.map((it) => ({ ...it }))
  if (bd.by === 'category' && bd.unclassified) {
    const u = bd.unclassified, denom = Math.max(bd.total.kwh, bd.classified.kwh), state = uncState(bd)
    const kwh = state === 'ok' ? u.kwh : null
    out.push({ key: UNCLASSIFIED, name: '未分项', kwh, share: kwh != null && denom > 0 ? kwh / denom : null, state,
      incomplete: u.incomplete, coverage: null, estimated: false, meters: null })
  }
  return out
}

/** 下钻：按大类 → 细分 → 设备；按区域只有一层。返回下一层（null = 到底了 / 不能点） */
export function drill(level, row) {
  if (!row || row.key.startsWith('_')) return null
  if (level.by === 'category') return { by: 'subitem', category: row.key, label: row.name }
  if (level.by === 'subitem') return { by: 'device', category: level.category, subitem: row.key, label: row.name }
  return null
}
export const levelQuery = (l) => ({ by: l.by, category: l.category, subitem: l.subitem })
export const rootLevel = (mode) => ({ by: mode === 'area' ? 'area' : 'category', label: mode === 'area' ? '全部区域' : '全部分类' })

// 历史曲线页的范围键（History.vue 的 RKEYS）；上月 / 自定义没有对应项，给 30 天
const HISTORY_RANGE = { today: 'today', yesterday: 'yesterday', '7d': '7d', this_month: 'month', last_month: '30d', custom: '30d' }
/** 最下一层的一行 → 这块表的历史曲线（测点 id = 位号:测点键；表上没有的测点历史页自己略过） */
export function historyLink(row, rangeKey) {
  if (!row?.meter_code) return null
  return { name: 'history', query: { points: `${row.meter_code}:p_total,${row.meter_code}:energy_imp_kwh`, range: HISTORY_RANGE[rangeKey] || '24h' } }
}

// ---------- 图表配置（颜色由调用方按 CSS 变量取好传进来：{ cat: [...], grey, text, grid, axis }）----------
export const isGrey = (key) => GREY_KEYS.includes(key)
// 大类按平台预置顺序固定配色（环形图和堆叠柱同一类同一色）；细分 / 设备 / 区域按本层顺序
const CAT_ORDER = ['hvac', 'lighting', 'production', 'power', 'office', 'other']
export const colorAt = (c, key, i) => (isGrey(key) ? c.grey : c.cat[(CAT_ORDER.includes(key) ? CAT_ORDER.indexOf(key) : i) % c.cat.length])

export function donutOption(list, c) {
  const data = []
  list.forEach((r, i) => { if (r.kwh != null && r.kwh > 0) data.push({ name: r.name, value: r.kwh, key: r.key, itemStyle: { color: colorAt(c, r.key, i) } }) })
  return {
    tooltip: { trigger: 'item', confine: true, valueFormatter: (v) => `${fmtKwh(v)} kWh` },
    series: [{ type: 'pie', radius: ['52%', '78%'], avoidLabelOverlap: true, label: { show: false }, labelLine: { show: false }, data,
      itemStyle: { borderColor: c.bg, borderWidth: 2 } }],
  }
}

const dayLabel = (s) => bjDay(s).slice(5)
export function trendOption(tr, c) {
  const hour = tr.interval === 'hour'
  const x = tr.buckets.map(hour ? hhmm : dayLabel)
  return {
    color: tr.series.map((s, i) => colorAt(c, s.key, i)),
    tooltip: { trigger: 'axis', confine: true, valueFormatter: (v) => (v == null ? '—' : `${fmtKwh(v)} kWh`) },
    legend: { bottom: 0, type: 'scroll', textStyle: { color: c.text, fontSize: 12 }, itemWidth: 12, itemHeight: 10 },
    grid: { left: 8, right: 8, top: 30, bottom: 36, containLabel: true },
    xAxis: { type: 'category', data: x, axisLine: { lineStyle: { color: c.axis } }, axisTick: { show: false }, axisLabel: { color: c.text, fontSize: 12 } },
    yAxis: { type: 'value', name: 'kWh', nameTextStyle: { color: c.text, fontSize: 12 }, axisLabel: { color: c.text, fontSize: 12 }, splitLine: { lineStyle: { color: c.grid } } },
    series: tr.series.map((s) => ({ name: s.name, type: 'bar', stack: 'kwh', barMaxWidth: 28, data: s.kwh, emphasis: { focus: 'series' } })),
  }
}
