// 北京时间今天 + n 个月，月末不溢出（11-30 + 3 个月 = 02-28）。返回 'YYYY-MM-DD'。
export function plusMonths(n, base = Date.now()) {
  const d = new Date(base + 8 * 3600000), day = d.getUTCDate()
  const t = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + n, 1))
  const last = new Date(Date.UTC(t.getUTCFullYear(), t.getUTCMonth() + 1, 0)).getUTCDate()
  t.setUTCDate(Math.min(day, last))
  return t.toISOString().slice(0, 10)   // bj-date：t 是按北京日期用 Date.UTC 拼出来的，取 UTC 日期就是北京日期
}

// 手输的日期转成 'YYYY-MM-DD'：认 2026-12-18、2026/12/18、2026.12.18、20261218、2026年12月18日；不是真日期（2-30）返回 null。
export function parseTypedDate(s) {
  const t = String(s ?? '').trim()
  const m = t.match(/^(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*日?$/) || t.match(/^(\d{4})(\d{2})(\d{2})$/)
  if (!m) return null
  const [y, mo, d] = [+m[1], +m[2], +m[3]]
  if (y < 1) return null   // 0000 年日历里没有（会变成 0001）
  const dt = new Date(Date.UTC(2000, mo - 1, d)); dt.setUTCFullYear(y, mo - 1, d)   // Date.UTC 会把 0–99 年当成 19xx
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== mo - 1 || dt.getUTCDate() !== d) return null
  return `${m[1]}-${String(mo).padStart(2, '0')}-${String(d).padStart(2, '0')}`
}

// 手输的时间转成 'HH:mm'：认 9、930、0930、9:30、09:30、9点30、9点半、全角数字；不合法返回 null。
export function parseTypedTime(s) {
  const t = String(s ?? '').trim().replace(/[０-９]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0)).replace(/半$/, '30').replace(/[点時时：.]/g, ':').replace(/分$/, '')
  let h, mi
  if (/^\d{1,2}:\d{0,2}$/.test(t)) [h, mi] = t.split(':').map((x) => (x === '' ? 0 : +x))
  else if (/^\d{1,4}$/.test(t)) [h, mi] = t.length <= 2 ? [+t, 0] : [+t.slice(0, -2), +t.slice(-2)]
  else return null
  if (h > 23 || mi > 59) return null
  return `${String(h).padStart(2, '0')}:${String(mi).padStart(2, '0')}`
}
