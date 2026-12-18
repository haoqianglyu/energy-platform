// 看板「用能分析」的模拟数据（P1-16）：形状照 newco/api_energy.py（docs/api/openapi.json 的 BreakdownOut / TrendOut），
// 口径只做个样子：数字按「每块表一个平均功率 × 小时数」造，未分项 = 总表 − 已归类分表，占比分母同后端。
// 本地开关（localStorage，和管理平台用电分类同一个）：newco.mockEnergy = '1' 模拟 ENERGY_CONFIG 开，否则接口 404；
// newco.mock.energyCase = over_total（分表之和超过总表）/ no_total（没有总表，含一块没测点的分表）/ multi_total（两块总表）
const H = 3600e3
const CATS = { hvac: ['暖通空调', 10], lighting: ['照明', 20], power: ['动力', 40], office: ['办公', 50] }
const SUBS = { 1: '主机', 2: '水泵', 5: '空压' }
const AREAS = { 11: ['1 号楼', null], 12: ['1 层', 11], 13: ['空压站房', null] }
// [位号, 计量对象位号, 显示名, 大类, 细分, 区域, 平均 kW, 覆盖率, 按功率估算]
const METERS = [
  ['meter-ch1', 'ch-1', '1 号冷机', 'hvac', 1, 12, 180, 1, false],
  ['meter-ch2', 'ch-2', '2 号冷机', 'hvac', 1, 12, 160, 0.83, false],
  ['meter-pump', 'pump-1', '1 号冷冻泵', 'hvac', 2, 12, 45, 1, false],
  ['meter-ahu', null, 'AHU 电表', 'hvac', null, 11, 20, 1, false],
  ['meter-ac1', 'ac-1', '1 号空压机', 'power', 5, 13, 55, 1, false],
  ['meter-ac2', 'ac-2', '2 号空压机', 'power', 5, 13, 37, 1, true],
  ['meter-light', null, '照明电表', 'lighting', null, 11, 12, 1, false],
  ['meter-new', null, '新装电表', null, null, null, 8, 1, false],
].map(([code, dev, label, category, subitem, area, kw, coverage, estimated]) => ({ code, dev, label, category, subitem, area, kw, coverage, estimated }))
const NO_POINT = { code: 'meter-np', dev: null, label: '办公电表（未配测点）', category: 'office', subitem: null, area: 11, kw: 0, coverage: 0, estimated: false }

const notFound = (detail = '用能分析未开启', code = 'feature_disabled') => Object.assign(new Error('HTTP 404'), { status: 404, code, detail })
function env() {
  try { return { on: localStorage.getItem('newco.mockEnergy') === '1', kase: localStorage.getItem('newco.mock.energyCase') || '' } } catch { return { on: false, kase: '' } }
}
const r3 = (x) => Math.round(x * 1000) / 1000
const bjDay = (ms) => new Date(ms + 8 * 3600e3).toISOString().slice(0, 10)
const iso = (day, h = 0) => `${day}T${String(h).padStart(2, '0')}:00:00+08:00`
const addDays = (day, n) => bjDay(Date.parse(iso(day)) + n * 24 * H)

/** 本期 [开始日, 结束日（含）, 小时数]；今天按 15 点算（假数据固定，截图稳定） */
function span(q, now = Date.now()) {
  const today = bjDay(now), m1 = today.slice(0, 8) + '01'
  const lastM1 = addDays(m1, -1).slice(0, 8) + '01'
  const r = q.range || (q.start ? null : 'today')
  const days = (a, b) => Math.round((Date.parse(iso(b)) - Date.parse(iso(a))) / 24 / H) + 1
  if (r === 'today') return [today, today, 15]
  if (r === 'yesterday') { const y = addDays(today, -1); return [y, y, 24] }
  if (r === '7d') return [addDays(today, -6), today, 6 * 24 + 15]
  if (r === 'this_month') return [m1, today, (days(m1, today) - 1) * 24 + 15]
  if (r === 'last_month') { const e = addDays(m1, -1); return [lastM1, e, days(lastM1, e) * 24] }
  return [q.start, q.end, days(q.start, q.end) * 24]
}

function world(kase) {
  const subs = kase === 'no_total' ? [...METERS, NO_POINT] : METERS
  const totals = kase === 'no_total' ? [] : kase === 'multi_total' ? [['meter-main', 360], ['meter-main2', 200]] : [['meter-main', 600]]
  return { subs, totals, over: kase === 'over_total' }
}
const fig = (ms, hours, f = 1) => {
  const kwh = ms.reduce((a, m) => a + m.kw * hours * m.coverage * f, 0)
  const cov = ms.length ? ms.reduce((a, m) => a + m.coverage, 0) / ms.length : null
  return { kwh: r3(kwh), meters: ms.length, incomplete: ms.some((m) => m.coverage < 1), coverage: cov == null ? null : r3(cov), estimated: ms.some((m) => m.estimated), jumps: 0 }
}
const group = (ms, key) => ms.reduce((o, m) => ((o[key(m)] ||= []).push(m), o), {})

/** 一段时间的总用电 / 分项合计 / 未分项（f = 这段时间的强度系数） */
function summary(w, hours, f) {
  const classified = fig(w.subs.filter((m) => m.category), hours, f)
  let total
  if (w.totals.length) {
    const kw = w.over ? classified.kwh / hours / f * 0.9 : w.totals.reduce((a, [, k]) => a + k, 0)
    total = { kwh: r3(kw * hours * f), meters: w.totals.length, incomplete: false, coverage: 1, estimated: false, jumps: 0, source: 'total_meters' }
  } else {
    total = { ...fig(w.subs.filter((m) => m.coverage > 0), hours, f), source: 'all_meters' }
  }
  let unclassified = null
  if (w.totals.length) {
    const d = total.kwh - classified.kwh, tol = Math.max(total.kwh * 0.02, 1)
    const over = d < -tol
    unclassified = { kwh: over ? null : r3(Math.max(0, d)), over_total: over, message: over ? '分表之和超过总表，请检查' : null, incomplete: total.incomplete || classified.incomplete }
  }
  return { total, classified, unclassified }
}

export function mockEnergyBreakdown(q = {}, opt = env()) {
  if (!opt.on) throw notFound()
  const w = world(opt.kase), [d0, d1, hours] = span(q)
  const s = summary(w, hours, 1)
  const by = q.by || 'category', { category = null, subitem = null } = q
  const item = (key, name, ms, denom, more = {}) => {
    const a = fig(ms, hours)
    return { key: String(key), name, ...a, share: denom > 0 ? r3(a.kwh / denom) : null, meter_code: null, device_code: null, avg_kw: null, parent_id: null, ...more }
  }
  let items = []
  if (by === 'category') {
    const denom = Math.max(s.total.kwh, s.classified.kwh)
    for (const [c, ms] of Object.entries(group(w.subs.filter((m) => m.category), (m) => m.category))) items.push(item(c, CATS[c][0], ms, denom))
    const unc = w.subs.filter((m) => !m.category)
    if (!w.totals.length && unc.length) items.push(item('_uncategorized', '未归类', unc, denom))
  } else if (by === 'area') {
    const denom = Math.max(s.total.kwh, fig(w.subs, hours).kwh)
    for (const [a, ms] of Object.entries(group(w.subs, (m) => m.area ?? 'none'))) items.push(item(a, AREAS[a]?.[0] || '未划区域', ms, denom, { parent_id: AREAS[a]?.[1] ?? null }))
  } else {
    if (!CATS[category]) throw notFound(`大类 ${category} 不存在`, 'not_found')
    let scope = w.subs.filter((m) => m.category === category)
    if (subitem != null) scope = scope.filter((m) => (subitem === 'none' ? m.subitem == null : String(m.subitem) === subitem))
    const denom = fig(scope, hours).kwh
    if (by === 'subitem') for (const [k, ms] of Object.entries(group(scope, (m) => m.subitem ?? 'none'))) items.push(item(k, SUBS[k] || '未细分', ms, denom))
    else for (const m of scope) items.push(item(m.code, m.label, [m], denom, { meter_code: m.code, device_code: m.dev, avg_kw: m.coverage > 0 ? m.kw : null }))
  }
  items.sort((a, b) => b.kwh - a.kwh || (a.key < b.key ? -1 : 1))
  const prevF = 0.94
  return {
    station_id: 2, tz: 'Asia/Shanghai', computed_at: new Date().toISOString(), start: iso(d0), end: q.range === 'today' || !q.range && !q.start ? iso(d1, 15) : iso(addDays(d1, 1)),
    by, category: by === 'subitem' || by === 'device' ? category : null, subitem: by === 'device' ? subitem : null,
    total: s.total, classified: s.classified, unclassified: s.unclassified,
    no_total: !w.totals.length, no_total_message: w.totals.length ? null : '未配置总表',
    no_point_meters: w.totals.length ? 0 : w.subs.filter((m) => m.coverage === 0).length, uncapped_meters: 0, items,
    prev: { start: iso(addDays(d0, -(Date.parse(iso(d1)) - Date.parse(iso(d0))) / 24 / H - 1)), end: iso(d0), total_kwh: r3(summary(w, hours, prevF).total.kwh), incomplete: false },
  }
}

export function mockEnergyTrend(q = {}, opt = env()) {
  if (!opt.on) throw notFound()
  const w = world(opt.kase), [d0, d1, hours] = span({ range: '7d', ...q })
  const interval = q.interval || 'day'
  const buckets = []
  if (interval === 'hour') { for (let i = 0; i < hours; i++) buckets.push(iso(addDays(d0, Math.floor(i / 24)), i % 24)) }
  else for (let d = d0; d <= d1; d = addDays(d, 1)) buckets.push(iso(d))
  const per = interval === 'hour' ? buckets.map(() => 1) : buckets.map((_, i) => (i === buckets.length - 1 ? hours - (buckets.length - 1) * 24 : 24))
  const f = buckets.map((b, i) => (interval === 'hour' ? 0.55 + 0.45 * Math.sin(((i % 24) - 6) / 24 * Math.PI) ** 2 : 0.9 + 0.1 * Math.cos(i)))
  const line = (key, name, kwh, extra = {}) => ({ key, name, kwh, incomplete: kwh.map(() => false), over_total: kwh.map(() => false), ...extra })
  const cell = (ms) => per.map((hrs, i) => fig(ms, hrs, f[i]).kwh)
  const cats = Object.keys(CATS).filter((c) => w.subs.some((m) => m.category === c)).sort((a, b) => CATS[a][1] - CATS[b][1])
  const series = cats.map((c) => line(c, CATS[c][0], cell(w.subs.filter((m) => m.category === c)), { incomplete: per.map(() => w.subs.some((m) => m.category === c && m.coverage < 1)) }))
  const sums = per.map((hrs, i) => summary(w, hrs, f[i]))
  if (w.totals.length) {
    series.push(line('_unclassified', '未分项', sums.map((s) => s.unclassified.kwh), { over_total: sums.map((s) => s.unclassified.over_total) }))
  } else {
    const unc = w.subs.filter((m) => !m.category)
    if (unc.length) series.push(line('_uncategorized', '未归类', cell(unc)))
  }
  return { station_id: 2, tz: 'Asia/Shanghai', computed_at: new Date().toISOString(), interval, start: iso(d0), end: iso(d1, 15), buckets, series,
    total: line('_total', '总用电', sums.map((s) => s.total.kwh)), no_total: !w.totals.length }
}
