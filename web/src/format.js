export const fmt = (v, dp = 1) => (v == null || Number.isNaN(v) ? '—' : Number(v).toFixed(dp))
export const range = (a, dp = 1) => (a ? `${fmt(a[0], dp)}–${fmt(a[1], dp)}` : '—')
// 所有时间按站点时区显示（不随浏览器所在时区变化）
export const STATION_TZ = 'Asia/Shanghai'
const parts = (t) => {
  const f = new Intl.DateTimeFormat('en-CA', { timeZone: STATION_TZ, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' })
  const o = {}
  for (const p of f.formatToParts(new Date(t))) o[p.type] = p.value
  return o
}
export const hhmm = (t) => { const o = parts(t); return `${o.hour}:${o.minute}` }
export const hms = (t) => { const o = parts(t); return `${o.hour}:${o.minute}:${o.second}` }
export const ymdhms = (t) => { const o = parts(t); return `${o.year}-${o.month}-${o.day} ${o.hour}:${o.minute}:${o.second}` }
export function duration(ms) {
  const m = Math.max(0, Math.floor(ms / 60000))
  return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`
}
export const cssVar = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim()
