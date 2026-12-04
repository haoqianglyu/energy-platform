// 北京时间今天 + n 个月，月末不溢出（11-30 + 3 个月 = 02-28）。返回 'YYYY-MM-DD'。
export function plusMonths(n, base = Date.now()) {
  const d = new Date(base + 8 * 3600000), day = d.getUTCDate()
  const t = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + n, 1))
  const last = new Date(Date.UTC(t.getUTCFullYear(), t.getUTCMonth() + 1, 0)).getUTCDate()
  t.setUTCDate(Math.min(day, last))
  return t.toISOString().slice(0, 10)   // bj-date：t 是按北京日期用 Date.UTC 拼出来的，取 UTC 日期就是北京日期
}
