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
// 后端时间戳（ISO，管理接口多为 +00:00）→ 北京时间。不能直接截字符串，否则显示的是 UTC（12-04 彩排：配置版本时间差 8 小时）
const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/
const valid = (t) => t != null && t !== '' && Number.isFinite(new Date(t).getTime())
/** 'YYYY-MM-DD'（北京时间）；纯日期字符串原样返回；空值返回 dash */
export const bjDay = (t, dash = '—') => (!valid(t) ? dash : DATE_ONLY.test(t) ? t : (({ year, month, day }) => `${year}-${month}-${day}`)(parts(t)))
/** 'YYYY-MM-DD HH:mm'（北京时间） */
export const bjMinute = (t, dash = '—') => (!valid(t) ? dash : (({ year, month, day, hour, minute }) => `${year}-${month}-${day} ${hour}:${minute}`)(parts(t)))
export function duration(ms) {
  const m = Math.max(0, Math.floor(ms / 60000))
  return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`
}
export const cssVar = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim()
