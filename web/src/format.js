export const fmt = (v, dp = 1) => (v == null || Number.isNaN(v) ? '—' : Number(v).toFixed(dp))
export const range = (a, dp = 1) => (a ? `${fmt(a[0], dp)}–${fmt(a[1], dp)}` : '—')
const pad = (n) => String(n).padStart(2, '0')
export const hhmm = (t) => { const d = new Date(t); return `${pad(d.getHours())}:${pad(d.getMinutes())}` }
export const hms = (t) => { const d = new Date(t); return `${hhmm(d)}:${pad(d.getSeconds())}` }
export const ymdhms = (t) => { const d = new Date(t); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${hms(d)}` }
export function duration(ms) {
  const m = Math.max(0, Math.floor(ms / 60000))
  return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`
}
export const cssVar = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim()
