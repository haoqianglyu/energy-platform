// 数据监控三页的纯函数（node --test 覆盖：tests/monitor.test.mjs）。口径和后端 newco/monitor.py 一致。
export const Q = {
  ok: { name: '正常', cls: 'q-ok' },
  stale: { name: '超时', cls: 'q-stale' },
  offline: { name: '断线', cls: 'q-off' },
  pending: { name: '未接入', cls: 'q-pend' },
}
export const SEV = { critical: '严重', warning: '警告', info: '提示' }

/** 数值显示：按单位 / 量级定小数位 */
const DP = { MPa: 3, kWh: 2, V: 1, '%': 1, '°C': 1, kPa: 1, dBm: 0, dB: 1, Hz: 2, kvar: 2 }
export function fmtNum(v, unit) {
  if (v == null || Number.isNaN(v)) return '—'
  const a = Math.abs(v)
  let dp = DP[unit]
  if (dp == null) dp = unit === '' && a <= 1.5 ? 2 : (unit === 'kW' || unit === 'A') ? (a < 10 ? 2 : 1) : a >= 1000 ? 0 : a >= 100 ? 1 : 2
  const s = Number(v).toFixed(dp)
  return a >= 10000 ? Number(s).toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp }).replace(/,/g, ' ') : s
}

/** 测点值显示（插座通电状态等开关量显示文字） */
export function fmtPoint(p) {
  if (p.key === 'power_on') return p.value == null ? '—' : p.value >= 0.5 ? '通电' : '断电'
  return fmtNum(p.value, p.unit)
}

export function fmtAge(s) {
  if (s == null) return '—'
  s = Math.round(s)
  return s < 120 ? `${s} s` : s < 7200 ? `${Math.floor(s / 60)} min` : `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`
}

export function fmtDur(sec) {
  if (sec == null) return '—'
  return sec < 60 ? `${sec} s` : fmtAge(sec)
}

/** 历史曲线：按单位分组（≤ 2 种单位；同单位共轴）。返回 [{unit, series:[...]}]，第一个单位在前 */
export function groupByUnit(series) {
  const out = []
  for (const s of series) {
    const u = s.unit || ''
    let g = out.find((x) => x.unit === u)
    if (!g) out.push((g = { unit: u, series: [] }))
    g.series.push(s)
  }
  return out
}

/** 能不能再加这个测点：最多 maxN 条、最多 2 种单位 */
export function canAdd(selected, pt, maxN = 6) {
  if (selected.some((s) => s.id === pt.id)) return { ok: true }
  if (selected.length >= maxN) return { ok: false, why: `最多 ${maxN} 条` }
  const units = new Set(selected.map((s) => s.unit || ''))
  if (units.size >= 2 && !units.has(pt.unit || '')) return { ok: false, why: '最多 2 种单位' }
  return { ok: true }
}

/** 历史曲线没带 ?points= 时默认选哪些测点：储气罐压力 + 全站总功率（没有「全站」虚拟点就用第一块已接通电表的功率）。
 *  已移出项目的设备（retired）的测点不当默认：它们停了数，默认打开会是一张空图；想看可以自己勾。
 *  points = 测点选择器摊平后的列表 [{id, key, status, retired, ...}]，按页面顺序。 */
export function defaultPicks(points) {
  const kw = points.find((p) => p.id === 'site:p_total') || points.find((p) => p.key === 'p_total' && p.status === 'active' && !p.retired)
  const tank = points.find((p) => p.key === 'p_tank' && !p.retired)
  return [tank, kw].filter(Boolean)
}

/** 实时页「全站功率」卡片数值下面的小字，一句一行：缺表提示（有几块电表没数，这时总功率显示 —）和口径说明
 *  （后端给的 total_note，例：总表已移出，按分表合计）。两句互不替代，同时有就都显示；都没有返回空数组。
 *  process = /api/realtime 的 process。 */
export function totalPowerHints(process) {
  const part = process?.total_partial
  return [part ? `缺表：${part.covered}/${part.of} 块有数` : '', process?.total_note || ''].filter(Boolean)
}

/** 时间（ms）→ 北京时间 'YYYY-MM-DD HH:mm:ss'，CSV 里再带 +08:00 */
const F = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' })
export function cst(ms) {
  if (ms == null || ms === '' || !Number.isFinite(new Date(ms).getTime())) return '—'   // 缺字段（如未恢复 / 未确认没有时间）不让整块渲染抛错
  const o = {}
  for (const p of F.formatToParts(new Date(ms))) o[p.type] = p.value
  return `${o.year}-${o.month}-${o.day} ${o.hour}:${o.minute}:${o.second}`
}

/** CSV：时间（+08:00）+ 每条曲线一列（聚合时多 最小 / 最大 列）；缺数留空；断点行不输出。带 BOM 方便 Excel */
export function toCsv(series, bucketS) {
  const times = new Set()
  const maps = series.map((s) => {
    const m = new Map()
    for (const r of s.data) if (r[1] != null) { m.set(r[0], r); times.add(r[0]) }
    return m
  })
  const agg = bucketS > 0
  const head = ['时间（北京时间 +08:00）']
  for (const s of series) {
    const nm = `${s.device_name ? s.device_name + ' ' : ''}${s.name}${s.unit ? `（${s.unit}）` : ''}`
    head.push(agg ? `${nm} 均值` : nm)   // 聚合粒度写在文件名里
    if (agg && !s.virtual) head.push(`${nm} 最小`, `${nm} 最大`)
  }
  const esc = (x) => (/[",\n]/.test(x) ? `"${x.replace(/"/g, '""')}"` : x)
  const lines = [head.map(esc).join(',')]
  for (const t of [...times].sort((a, b) => a - b)) {
    const row = [`${cst(t)}+08:00`]
    series.forEach((s, i) => {
      const r = maps[i].get(t)
      row.push(r?.[1] ?? '')
      if (agg && !s.virtual) row.push(r?.[2] ?? '', r?.[3] ?? '')
    })
    lines.push(row.join(','))
  }
  return '﻿' + lines.join('\r\n') + '\r\n'
}

/** 设备卡片：只看异常 / 类型筛选 */
export function filterDevices(devs, { type = 'all', abnormal = false } = {}) {
  return devs.filter((d) => (type === 'all' || d.type_name === type) &&
    (!abnormal || d.status === 'offline' || d.status === 'warn'))
}
