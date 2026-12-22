// AI 巡检 / 日报的纯函数（不依赖 vue / 接口，node --test 可直接跑）。取数在 api/client.js（getAiLatest 等）。
// 设计稿 A（docs/design/ai-insight/A-*.html）：AI 正文里的数字 = 平台计算的值，用等宽带底的 .v 显示；
// 后端核对不上的数字（checks.unverified_numbers）标「未核实」。

// ---------- 正文数字切分 ----------
// 单位：长的在前（kWh/年 先于 kWh 先于 kW），与 newco/agent/insight.py UNITS 一致
const UNITS = ['kWh/年', 'kWh/m³', 'kWh/m3', 'kWh', '度', 'kW', 'W', 'MPa/min', 'kPa/min', 'MPa', 'kPa', 'L/min', 'm³/min',
  '次/h', '次/小时', '次', '条', '个', '台', '段', '小时', '分钟', '秒', 'min', 'h', 's', '元/年', '元/kWh', '元', '%', 'V', 'L', '天', '倍']
const esc = (s) => s.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&')
// 时间 / 日期 / 设备编码里的数字不切（00:34–02:25、11-14、meter-c1、ai8-lab、F12）
const SKIP = String.raw`\d{4}-\d{1,2}-\d{1,2}|\d{1,2}-\d{1,2}\s+\d{1,2}:\d{2}|\d{1,2}:\d{2}(?::\d{2})?(?:\s*[–~-]\s*\d{1,2}:\d{2}(?::\d{2})?)?|\d{1,2}\s*[–~-]\s*\d{1,2}\s*点|\d{1,2}\s*点|[A-Za-z][A-Za-z0-9_]*-[A-Za-z0-9_-]+|[A-Za-z]+\d+[A-Za-z0-9]*`
const NUM = String.raw`\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?`
// 数字（可带区间 3–4）+ 可选单位；前面不能紧跟字母数字（F12 里的 12 不抓）
const token = (units) => new RegExp(String.raw`(${SKIP})|(?<![A-Za-z0-9_.,])([-−]?(?:${NUM})(?:\s*[–~-]\s*(?:${NUM}))?)(?![0-9])(\s*(?:万|千)?\s*(?:${units.map(esc).join('|')}))?(?![A-Za-z])`, 'g')
const TOKEN = token(UNITS)
export const TOKEN_CHAT = token(['℃', '°C', 'Hz', ...UNITS, 'A'])   // 问答里多认温度、频率、电流；巡检和日报的单位表要和后端一致，不加

/** 后端 unverified_numbers 的原文（如 "18.2%"、"34 kWh"）统一去空白后比较 */
const norm = (s) => String(s).replace(/\s+/g, '').replace('−', '-')

/**
 * 把 AI 正文切成 [{t:'text', s}] / [{t:'num', n, u, bad}]。
 * unverified：后端 checks 给出的、核对不上的数字原文列表（可空）。
 */
export function splitNumbers(text, unverified = [], re = TOKEN) {
  const s = String(text ?? '')
  const bad = new Set((unverified || []).map(norm))
  const out = []
  let last = 0
  const push = (x) => { if (x) { const p = out[out.length - 1]; if (p?.t === 'text') p.s += x; else out.push({ t: 'text', s: x }) } }
  for (const m of s.matchAll(re)) {
    if (m[1]) continue          // 时间 / 编码：按普通文字
    push(s.slice(last, m.index))
    const n = m[2], u = (m[3] || '').trim()
    const raw = m[0]
    const ends = n.split(/\s*[–~-]\s*/).filter(Boolean)
    const isBad = bad.has(norm(raw)) || bad.has(norm(n)) || bad.has(norm(n + u)) ||
      (ends.length > 1 && ends.some((e) => bad.has(norm(e)) || bad.has(norm(e + u))))
    out.push({ t: 'num', n, u, bad: isBad })
    last = m.index + raw.length
  }
  push(s.slice(last))
  // 后端标出、但上面没切出来的（「四千元」这类中文数字等）：按原文在文字段里找，找到就标未核实
  const seen = new Set(out.filter((x) => x.t === 'num' && x.bad).flatMap((x) => [norm(x.n), norm(x.n + x.u)]))
  for (const b of unverified || []) {
    if (seen.has(norm(b)) || /^[\d.,]+$/.test(String(b).trim())) continue
    for (let i = 0; i < out.length; i++) {
      const x = out[i]
      const j = x.t === 'text' ? x.s.indexOf(b) : -1
      if (j < 0) continue
      out.splice(i, 1, ...[{ t: 'text', s: x.s.slice(0, j) }, { t: 'num', n: b, u: '', bad: true }, { t: 'text', s: x.s.slice(j + b.length) }].filter((y) => y.t === 'num' || y.s))
      break
    }
  }
  return out
}

/** 一条巡检里某个字段（summary / 某发现的 cause、suggestion、title）的未核实数字 */
export function unverifiedFor(insight, key, field) {
  const u = insight?.checks?.unverified_numbers || {}
  if (key === 'summary') return Array.isArray(u.summary) ? u.summary : []
  const f = u[key]
  if (!f) return []
  if (Array.isArray(f)) return f
  return Array.isArray(f[field]) ? f[field] : []
}

// ---------- 巡检状态 ----------
const ms = (t) => (t ? Date.parse(t) : NaN)
const hm = (t) => {
  if (!t) return ''
  const d = new Date(ms(t) + 8 * 3600e3)   // 站点时区（Asia/Shanghai，无夏令时）
  return `${String(d.getUTCHours()).padStart(2, '0')}:${String(d.getUTCMinutes()).padStart(2, '0')}`
}
export { hm as aiHhmm }

/**
 * 巡检条状态。data = GET /ai/latest 的返回。
 * kind：disabled（站点未启用，不显示）/ none（还没有过巡检）/ running / offline / failed / stale / ok
 * shown：要展示的那次巡检（最新失败时 = 上次成功）；asOf：「结果截至」时间（只在 shown 不是最新那次时给）
 */
export function patrolState(data) {
  if (!data || !data.enabled) return { kind: 'disabled', shown: null }
  const latest = data.latest
  const shown = latest?.status === 'ok' ? latest : (data.last_ok || null)
  const asOf = shown && latest && shown.id !== latest.id ? hm(shown.created_at) : null
  const base = { shown, asOf, latest, next: hm(data.next_patrol_at) }
  if (data.running) return { ...base, kind: 'running', since: hm(data.running.started_at) }
  if (!latest) return { ...base, kind: 'none' }
  const gw = latest.gateway
  if (gw && (gw.online === false)) {
    return { ...base, kind: 'offline', reason: `网关离线${gw.age_s ? ' ' + ageText(gw.age_s) : ''}` }
  }
  if (latest.status === 'failed') return { ...base, kind: 'failed', reason: `${hm(latest.created_at)} 巡检未完成${latest.error ? `（${shortErr(latest.error)}）` : ''}` }
  if (latest.status === 'skipped') return { ...base, kind: 'stale', reason: `${hm(latest.created_at)} 巡检已跳过${latest.error ? `（${shortErr(latest.error)}）` : ''}` }
  if (latest.status !== 'ok') return { ...base, kind: 'stale', reason: `${hm(latest.created_at)} 数据过期，未出结论` }
  return { ...base, kind: 'ok' }
}
export function ageText(s) {
  const m = Math.round(s / 60)
  return m < 1 ? `${Math.round(s)} s` : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`
}
const shortErr = (e) => {
  const s = String(e)
  if (/timeout|超时/i.test(s)) return '模型超时'
  if (/budget|上限|limit/i.test(s)) return '超出调用上限'
  return s.length > 24 ? s.slice(0, 24) + '…' : s
}

// ---------- 发现 / 节省 ----------
export const LEVEL_CLS = { 待改进: 'w', 提示: '', 正常: 'ok' }
const n1 = (v) => (v == null ? '—' : Math.abs(v) >= 100 ? String(Math.round(v)) : Number(v).toFixed(1))
const rng = (v, f = n1) => (Array.isArray(v) ? `${f(v[0])}–${f(v[1])}` : f(v))
/** saving → { v: '34.0' | '5.9–7.9', u: 'kWh/年', cny: '≈ 25.5 元/年', method, note } | null */
export function savingText(s) {
  if (!s || (s.kwh_per_year == null && s.cny_per_year == null)) return null
  // 后端判为量太小（saving.negligible，产品决策 A1，判定只在后端 newco/agent/saving_rule.py）：只写「可忽略（年省不足 10 元）」，不出区间数字
  if (s.negligible) return { v: s.negligible_text || '可忽略', u: '', cny: '', method: '', note: s.note || '', est: false, negligible: true }
  return {
    v: s.kwh_per_year != null ? rng(s.kwh_per_year) : rng(s.cny_per_year),
    u: s.kwh_per_year != null ? 'kWh/年' : '元/年',
    cny: s.kwh_per_year != null && s.cny_per_year != null ? `≈ ${rng(s.cny_per_year)} 元/年` : '',
    method: s.method || '', note: s.note || '', est: s.is_estimate !== false,
  }
}
/** 证据：同值同单位只留一个；没有中文的标签（内部字段名漏出来，如 ended_unacked）不显示 */
export function cleanEvidence(ev) {
  const seen = new Set()
  return (ev || []).filter((e) => {
    if (!/[\u4e00-\u9fa5]/.test(e?.label || '')) return false
    const k = JSON.stringify([e.value, e.unit])
    if (seen.has(k)) return false
    seen.add(k)
    return true
  })
}
/** 节省机会排序键（大的在前）：年节电上限；可忽略的排在最后（产品决策 A1），没有节省的再往后 */
export const savingSortKey = (s) => {
  if (s?.negligible) return -1
  const v = s?.kwh_per_year
  return Array.isArray(v) ? v[1] : v ?? -2
}
/** 秒数 → 人话时长，与后端 human_duration 同口径：45 秒、10 分钟 15 秒、3 小时 20 分钟、约 6 天 9 小时；没有值 / 负数 →「—」 */
export function humanDuration(sec) {
  if (sec == null || !Number.isFinite(+sec) || +sec < 0) return '—'
  const s = Math.floor(+sec)
  if (s < 60) return `${s} 秒`
  if (s < 3600) return `${Math.floor(s / 60)} 分钟` + (s % 60 ? ` ${s % 60} 秒` : '')
  if (s < 86400) { const m = Math.floor(s / 60); return `${Math.floor(m / 60)} 小时` + (m % 60 ? ` ${m % 60} 分钟` : '') }
  const h = Math.floor(s / 3600)
  return `约 ${Math.floor(h / 24)} 天` + (h % 24 ? ` ${h % 24} 小时` : '')
}
/** 依据的数值：后端给的 text（fmt_qty，与 markdown 同一写法）优先；旧记录没有 text 时，告警时长按人话写，其余照旧「数值 单位」 */
export const evText = (e) => {
  if (e?.text) return e.text
  if (e?.unit === 's' && /(^|\.)(total_)?duration_s$/.test(e.path || '')) return humanDuration(e.value)
  return `${Array.isArray(e.value) ? e.value.join('–') : e.value}${e.unit ? ' ' + e.unit : ''}`
}
/** 告警回顾「累计持续」：后端给的 duration_text（一次性事件写「一次性事件」）优先；旧记录按秒数写人话 */
export const reviewDurText = (a) => a?.duration_text || humanDuration(a?.total_duration_s)
/** 一次巡检里按 finding key 找发现 */
export const findingByKey = (insight, key) => (insight?.findings || []).find((f) => f.key === key) || null

/** 今日计数文字：{ attention, improve, normal } */
export function todayCounts(t) {
  if (!t) return { warn: 0, note: 0, ok: 0 }
  return { warn: t.attention ?? 0, ok: t.normal ?? 0, improve: t.improve ?? 0 }
}

// ---------- 实验台诊断发现（平台诊断数据，key 与 AI 一致）----------
/**
 * ov = /api/overview。只对启停式小机（diag.start_stop）出三条：leak、stop_pressure_high、starts_frequency。
 * evidence 元素：[文字, 数值, 单位] 或纯文字。
 */
export function diagFindings(ov, { maxStartsPerH = 12 } = {}) {
  const ss = ov?.diag?.start_stop
  const tank = ov?.tank
  if (!ss) return []
  const out = []
  const leak = ss.leak
  out.push(leak
    ? { key: 'leak', level: leak.share_of_fad_pct >= 5 || leak.q_lpm > 0.1 ? '待改进' : '提示', title: '无用气时段持续掉压（疑似泄漏）',
        evidence: [
          ['保压段掉压', +(Math.abs(leak.dpdt_mpa_per_min) * 1000).toFixed(2), 'kPa/min', `@ ${Number(leak.p_avg_mpa).toFixed(2)} MPa`],
          ['推算泄漏', +Number(leak.q_lpm).toFixed(2), 'L/min', `占排气 ${Number(leak.share_of_fad_pct).toFixed(1)}%`],
        ], est: true }
    : { key: 'leak', level: '提示', title: '泄漏：近 1 h 无足够长的保压段', evidence: ['需要 ≥ 5 min 停机保压段才能用掉压法估算'], est: true })
  if (tank && tank.unload_mpa != null && tank.min_demand_mpa != null) {
    const margin = tank.unload_mpa - tank.min_demand_mpa
    out.push({ key: 'stop_pressure_high', level: margin > 0.25 ? '提示' : '正常',
      title: margin > 0.25 ? '停机压力偏高，可下调' : '停机压力合适',
      evidence: [
        ['压力开关', `${Number(tank.load_mpa).toFixed(2)} 启 / ${Number(tank.unload_mpa).toFixed(2)} 停`, 'MPa', tank.p_mpa != null ? `当前罐压 ${Number(tank.p_mpa).toFixed(2)} MPa` : ''],
        ['末端最低需求', Number(tank.min_demand_mpa).toFixed(2), 'MPa', ss.starts_per_h != null ? `当前启停 ${Number(ss.starts_per_h).toFixed(1)} 次/h` : ''],
      ] })
  }
  const sph = ss.starts_per_h
  out.push({ key: 'starts_frequency', level: sph == null ? '提示' : sph > maxStartsPerH ? '待改进' : '正常',
    title: sph == null ? '启停频次：数据不足' : sph > maxStartsPerH ? '启停过于频繁' : '启停频次正常',
    evidence: [['近 1 h 启停', ss.starts ?? 0, '次', `平均充气 ${ss.avg_fill_s != null ? Math.round(ss.avg_fill_s) : '—'} s，阈值 ${maxStartsPerH} 次/h`]] })
  return out
}

// ---------- 日报 ----------
const WD = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']
/** 日报目录一项 → { date, label: '11-14 周六', sub } */
export function dayLabel(it, today) {
  const [y, m, d] = it.date.split('-').map(Number)
  const wd = WD[new Date(Date.UTC(y, m - 1, d)).getUTCDay()]
  const sub = it.status && it.status !== 'ok' ? '未完成' : it.date === today ? '草稿' : it.attention ? `${it.attention} 条发现` : '无异常'
  return { date: it.date, label: `${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')} ${wd}`, sub }
}

/** /api/runs 的 starts_by_hour（键 'MM-DD HH:00'）→ 24 个整点的数组（未到的小时 = null） */
export function startsByHour(byHour, date, nowHour = 23) {
  const md = date.slice(5)
  return Array.from({ length: 24 }, (_, h) => {
    if (h > nowHour) return null
    return byHour?.[`${md} ${String(h).padStart(2, '0')}:00`] ?? 0
  })
}

/**
 * 时间线：AI 巡检自身的「首次发现」不算站里发生的事，去掉；相关的告警合并成一件。
 *
 * 新记录（规划条目 21 起，告警行带 start_at / end_at / active / objects / gateway）：后一条告警并进前面某一件，只有两种情况——
 *   ① 同一个对象：这一件里同一个对象的告警还没恢复，或恢复后不到 gapMin 分钟（同一个对象反复报，算一件）；
 *   ② 上下级：这一件里有网关离线（对象键「网关/编号」），后一条是这个网关下面的设备告警，而且开始时网关离线还没恢复
 *      （按网关离线那一条自己的起止时间量；仍在持续 = 网关还断着）。
 *   同一个网关下的两台设备是平级，没有网关离线垫着就不合并——哪怕其中一条一直没恢复，也不会把同网关下之后的告警都吸过来。
 *   对象不明的不和任何一条合并。口径和 AI 提示词第 8 条一致：时间重叠，且对象同一或上下级。
 *   不相关的告警夹在中间不打断（17:51 网关离线、17:56 别处的告警、17:58 这个网关下的测点无数据 → 第一条和第三条合成一件）。
 * 旧记录（告警行没有 start_at）：没有恢复时间和对象，沿用旧办法——只看开始时间，和上一行相隔 ≤ gapMin 分钟就合并。
 *   这样旧日报的显示和改之前一样，不报错也不变差；要它也按对象分开，只能重新生成那天的日报。
 * → [{ time, end, ongoing, kind, level, title, events[] }]；end = 恢复时刻（旧记录 = 最后一条的开始时刻），ongoing = 还没恢复
 */
export function groupTimeline(items, gapMin = 20) {
  const mins = (t) => { const m = /^(\d{1,2}):(\d{2})/.exec(t || ''); return m ? +m[1] * 60 + +m[2] : NaN }
  const gap = gapMin * 60e3
  const out = []
  // 先按开始时刻排好（稳定排序）：后端同一分钟里的几行是接口给的倒序，网关离线可能排在它下面设备的后面。
  // 键 = 分钟（time）+ 新记录 start_at 里的秒；旧记录没有 start_at，秒算 0，同一分钟里原来的先后不变
  const sec = (x) => { const m = /T\d{2}:\d{2}:(\d{2})/.exec(typeof x?.start_at === 'string' ? x.start_at : ''); return m ? +m[1] : 0 }
  // 没有时刻的行跟着前一行走（键沿用前一行的），不挪位置
  let last = -1
  const keyed = (items || []).map((x, i) => { const m = mins(x?.time); if (!Number.isNaN(m)) last = m * 60 + sec(x); return [x, last, i] })
  const sorted = keyed.sort((a, b) => a[1] - b[1] || a[2] - b[2]).map((p) => p[0])
  for (const it of sorted) {
    const kind = it.kind || 'stat'
    if (kind === 'patrol') continue
    const t0 = kind === 'alarm' ? ms(it.start_at) : NaN
    if (kind === 'alarm' && !Number.isNaN(t0)) {
      const objs = Array.isArray(it.objects) ? it.objects.filter((o) => typeof o === 'string' && o) : []
      const t1 = it.active ? Infinity : Number.isNaN(ms(it.end_at)) ? t0 : ms(it.end_at)   // 恢复时间缺了：只当它持续到开始那一刻
      const down = it.gateway && objs.includes(`网关/${it.gateway}`)   // 这一行是网关离线
      let g = null
      for (let i = out.length - 1; i >= 0 && !g; i--) {
        const x = out[i]
        if (x.kind !== 'alarm' || x._t1 == null) continue
        const same = objs.some((o) => x._ends.has(o) && t0 <= x._ends.get(o) + gap)
        const up = !down && it.gateway ? x._down.get(it.gateway) : null
        if (same || (up && t0 >= up[0] && t0 <= up[1])) g = x
      }
      // 跨日行（前几天开始、跨进报告日）：恢复时刻按报告日 00:00（day_start_at）写「01:30 / 次日 03:00」，不按真实开始日
      const d0 = ms(it.day_start_at)
      if (!g) out.push(g = { time: it.time, kind, events: [], level: '', _t0: t0, _d0: Number.isNaN(d0) ? t0 : d0, _t1: t1, _ends: new Map(), _down: new Map() })
      g.events.push(it.event)
      for (const o of objs) g._ends.set(o, Math.max(t1, g._ends.get(o) ?? -Infinity))   // 每个对象记它自己的恢复时刻（后端一行只有一个对象）
      if (down) { const d = g._down.get(it.gateway); g._down.set(it.gateway, [Math.min(t0, d?.[0] ?? t0), Math.max(t1, d?.[1] ?? t1)]) }
      if (t1 > g._t1) g._t1 = t1
      if (levelOf(it) === 'c' || !g.level) g.level = levelOf(it)
      continue
    }
    const prev = out[out.length - 1]
    if (kind === 'alarm' && prev?.kind === 'alarm' && prev._t1 == null && mins(it.time) - mins(prev.end) <= gapMin) {
      prev.events.push(it.event)
      prev.end = it.time
      if (levelOf(it) === 'c') prev.level = 'c'
      continue
    }
    out.push({ time: it.time, end: it.time, ongoing: false, kind, events: [it.event], level: levelOf(it) })
  }
  for (const g of out) {
    const fresh = g._t1 != null   // 新记录合出来的一件
    if (fresh) {
      g.ongoing = g._t1 === Infinity
      g.end = g.ongoing || g._t1 === g._t0 ? g.time : endLabel(g._d0, g._t1)
      for (const k of ['_t0', '_d0', '_t1', '_ends', '_down']) delete g[k]
    }
    // 单条的新记录：还没恢复由时间列的「进行中」表示，标题里不重复（旧记录时间列不写，标题照旧）
    // 跨日行的「…，自 12-03 05:48 起仍在持续」同理：时间列已写「进行中」，标题去掉「仍在持续」
    if (g.events.length < 2) { g.title = fresh && g.ongoing ? String(g.events[0] ?? '').replace(/（进行中）$|仍在持续$/, '') : g.events[0]; continue }
    const heads = []
    for (const e of g.events) {
      let h = alarmHead(e).replace(/^(严重|警告|提示)·/, '')
      let w = 1
      if (fresh) {
        h = h.replace(/（进行中）$/, '')   // 新记录：还没恢复由这一行的 ongoing 表示，标题里不重复，同类才能数成 ×N
        // 后端把同一对象同一分钟的几条写成「测点无数据 × 2（…、…）」：标题只取「测点无数据」，按 2 条数（旧记录照旧不动）
        const n = /×\s*(\d+)\s*（/.exec(String(e))
        if (n) { h = h.replace(/\s*×.*$/, '').trim(); w = +n[1] }
      }
      const x = heads.find((y) => y.h === h)
      if (x) x.n += w; else heads.push({ h, n: w })
    }
    g.title = heads.map((x) => (x.n > 1 ? `${x.h} ×${x.n}` : x.h)).join(' · ')
    if (fresh) g.alarms = heads.reduce((t, x) => t + x.n, 0)   // 新记录：这一件里的告警条数（一个条目可能是「× 2」）
  }
  return out
}
/** 恢复时刻怎么写：同一天写 HH:MM；过了零点写「次日 HH:MM」，再往后写「MM-DD HH:MM」（按站点时区 UTC+8） */
const endLabel = (t0, t1) => {
  const day = (t) => Math.floor((t + 8 * 3600e3) / 86400e3)
  const d = new Date(t1 + 8 * 3600e3), n = day(t1) - day(t0)
  const p = (x) => String(x).padStart(2, '0'), t = `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`
  return n <= 0 ? t : n === 1 ? `次日 ${t}` : `${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())} ${t}`
}
const alarmHead = (e) => {
  const m = /^(严重|警告|提示)告警：([^，,]*)/.exec(e || '')
  if (!m) return e
  const what = m[2].replace(/[A-Za-z]*\d[A-Za-z0-9_-]*|[A-Za-z]+-[A-Za-z0-9_-]+/g, '').replace(/[：:\s]+$/, '').replace(/\s+/g, ' ').trim()
  return `${m[1]}·${what}`
}
function levelOf(it) {
  const e = it.event || ''
  if (it.kind === 'alarm') return /严重/.test(e) ? 'c' : 'w'
  if (it.kind === 'patrol') return /待改进/.test(e) ? 'w' : 'n'
  return ''
}
