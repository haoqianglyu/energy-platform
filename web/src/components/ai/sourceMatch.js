// 正文里的「数字 + 单位」对应来源里哪一行。原则：宁可不能点，也不指错。
// 先看数：值和单位在所有来源里只对得上一行才往下走（两台、两天数值一样 → 不标）；再看话：前后文说的是别的设备、别的日期 → 不标。
import { bjMinute } from '../../format.js'
import { msOf } from './chat.js'

const day = (ms) => bjMinute(ms).split(' ')[0]
const DAY = 86400e3
// 比对用的写法：去空格和加粗号、「1号」=「1#」（「12月10号」是日期，不动）
const norm = (s) => String(s || '').replace(/[^\S\n]|[*「」]/g, '').replace(/＃/g, '#').replace(/（/g, '(').replace(/）/g, ')').replace(/(?<![月\d])(\d+)号/g, '$1#')
const same = (u) => ({ 度: 'kWh', '°C': '℃' })[u] || u
// 数字前面写着这些：是算出来的差、额定值、设定值，数值碰巧一样也不是来源里那个
const DERIVED = /(?:差|(?<!最)[多少]|(?<!最)[高低](?:了|出|于|约|过)*$|增加|减少|上升|下降|升|降|涨|省|超|额定|铭牌|附件|阈值|设定|设为|设置|标准|目标|限|要求|应|约定)[^，。；、\d]{0,6}$/
// 没点名设备的小句里只有这些词，才当是接着前面说的那台；冒出别的词（可能是另一台设备）就不标
const PLAIN = /有功|无功|功率|用电量?|耗电量?|电量|电耗|平均|最[高低大小多少]|峰值|现在|当前|目前|实时|只有|达到?|其中|累计|每[小时天日]+|左右|大约|仍然?|都|也|还|就|在|为|是|约|了|到|仅|的|有|用|共|总|合计|值|而|则|从|由|升至|降至|分别|[:：()、,和~～\-–—/=]/g
const NUMS = /[-−+]?\d[\d,.:]*(?:kWh|kW|MPa|kPa|bar|Hz|℃|°C|%|度|A|V|h|m³\/min|m³|台|个|次)?/g
const SPLIT = /[，。；！？;!?\n]|(?<=\d(?:kWh|kW|MPa|kPa|bar|Hz|℃|°C|%|度|A|V|h|m³\/min|m³))[、和(]/

/** 一段字里提到的日期 → [日期 | '?'（说了但算不出）] */
function daysIn(s, today) {
  const out = [], y = today.slice(0, 4), p2 = (x) => String(x).padStart(2, '0')
  const re = /(大前天|前天|昨[天日]|今[天日]|现在|当前|目前|实时)|(?:(\d{4})[-年/])?(?<![\w.:-])(\d{1,2})(?:月(\d{1,2})[日号]?|[-/](\d{1,2})(?![\w.:]))|(\d{4})-(\d\d)-(\d\d)|周[一二三四五六日天]|星期|上周|上个?月|去年|同期|[一二两三四五六七八九十\d]+(?:天|周|个月|年)前/g
  for (const m of s.matchAll(re)) {
    if (m[1]) out.push(day(msOf(`${today} 00:00`) - ({ 大前天: 3, 前天: 2, 昨天: 1, 昨日: 1 }[m[1]] || 0) * DAY))
    else if (m[6]) out.push(`${m[6]}-${m[7]}-${m[8]}`)
    else if (m[3]) out.push(`${m[2] || y}-${p2(m[3])}-${p2(m[4] || m[5])}`)
    else out.push('?')
  }
  return out
}

/** 一段字里提到的设备 → [行的集合]；集合空 = 说的是来源里没有的设备 */
function devicesIn(s, rows, alias) {
  const out = []
  for (let i = 0; i < s.length;) {
    const a = alias.find(([k]) => s.startsWith(k, i) && !(/\d/.test(k[0]) && /\d/.test(s[i - 1] || '')) && !(/\w$/.test(k) && /[\w-]/.test(s[i + k.length] || '')) && !(/^[\w]/.test(k) && /[A-Za-z-]/.test(s[i - 1] || '')))
    if (a) { out.push(a[1]); i += a[0].length; continue }
    const m = /^(\d+)#([一-龥]{2})?/.exec(s.slice(i))
    if (m && !/[\w-]/.test(s[i - 1] || '')) {
      const no = new RegExp(`(?<!\\d)${m[1]}#`), noun = m[2] && m[2].replace(PLAIN, '').length === 2 ? m[2] : ''
      out.push(new Set(rows.filter((r) => r.names.some((x) => no.test(x) && x.includes(noun)))))
      i += m[1].length + 1; continue
    }
    const c = /^\(([A-Za-z][\w-]*)\)/.exec(s.slice(i))   // 来源里没有的位号
    if (c) { out.push(new Set()); i += c[0].length; continue }
    i++
  }
  return out
}

/** matchSource(来源, 数字, 单位, 同一段里前面的字, 现在, 后面的字) → '来源序号-行序号' | null。表格的前面 = 行名 + 列名。
 *  按正文的小数位比，单位要一样；取整后不到 3 位有效数字的不猜（「不低于 0.6 MPa」不是来源里的 0.612），除非两边本来就相等 */
export function matchSource(sources, n, u, before = '', now = Date.now(), after = '') {
  if (!u || !/^[-−]?[\d,]+(\.\d+)?$/.test(n)) return null
  const text = norm(before).replace(/(\d(?:[A-Za-z%℃³/°]+|度))\([^()]*(?:\([^()]*\))?[^()]*\)/g, '$1')   // 「39.4 kW（1#）」括号里说的是那个数，不管后面
  if (DERIVED.test(text)) return null
  const v = Number(n.replace(/,/g, '').replace('−', '-')), dp = (n.split('.')[1] || '').length
  const near = n.replace(/\D/g, '').replace(/^0+/, '').length >= 3   // 有效数字够多，才认「四舍五入后相等」
  const rows = (sources || []).flatMap((s, i) => (Array.isArray(s.items) ? s.items : []).filter((y) => y?.name).map((x, k) => ({ s, x, key: `${i}-${k}`, names: [x.device, x.of].filter(Boolean).map(norm) })))
  let hit = rows.filter(({ x }) => same(x.unit) === same(u) && (x.values || []).some((y) => Number.isFinite(y?.value) && (y.value === v || (near && Number(y.value.toFixed(dp)) === v))))
  if (!hit.length || hit.some((r) => r.x.point !== hit[0].x.point || r.s.start !== hit[0].s.start)) return null

  // 称呼 → 行：全名、去掉位号的名称、位号；来源提到但没有数的设备也要认得（集合空）
  const map = new Map(), add = (label, r) => {
    const f = norm(label), code = /\(([^()]*)\)$/.exec(f)?.[1].split(/[,，]/).pop()
    for (const k of [f, f.replace(/\([^()]*\)$/, ''), code]) if (k && k.length > 1) { if (!map.has(k)) map.set(k, new Set()); if (r) map.get(k).add(r) }
  }
  rows.forEach((r) => r.names.forEach((l) => add(l, r)))
  ;(sources || []).forEach((s) => (s.devices || []).forEach((l) => add(l)))
  const alias = [...map].sort((a, b) => b[0].length - a[0].length)

  // 数字是设备名里的（「1# 空压机（110 kW 定频，c1）」）：不是读数
  const raw = norm(before)
  if (raw.lastIndexOf('(') > raw.lastIndexOf(')') && [...map.keys()].some((k) => k.includes(norm(n + u)))) return null

  const clauses = text.split(SPLIT), own = clauses.at(-1)
  // 紧跟的括号里写了是谁、哪天的，先认它；同一小句后面提到的只用来否定（「39.4 kW 是 2# 的」「和前天持平」），不用来认
  const next = norm(after), inner = /^\(([^()]*(?:\([^()]*\))?[^()]*)\)/.exec(next)?.[1]
  const paren = inner && !/\d(?:[A-Za-z%℃³/°]+|度)(?![\w-])/.test(inner) ? inner : '', tail = inner || next[0] === '、' ? '' : next.split(SPLIT)[0]   // 括号里另有带单位的数：说的是那个数
  const back = [...(paren ? [paren] : []), ...clauses.reverse()]
  /** 从近到远第一个点了名的小句；一句里点了几个不同的 → null */
  const nearest = (find, meet) => {
    for (const c of back) {
      const got = find(c)
      if (got.length) return got.reduce((a, b) => (a && b ? meet(a, b) : null))
    }
    return undefined
  }
  const inOwn = devicesIn(own, rows, alias).length || (paren && devicesIn(paren, rows, alias).length)
  const later = devicesIn(tail, rows, alias)
  if (later.length && !later.some((d) => d.has(hit[0]))) return null
  const total = !inOwn && /全站|本站|总(?!表)|合计|一共|(?<!公)共|\d+台|[两二三四五六七八九十]台/.test(own)
  if (total) hit = hit.filter((r) => !r.x.device)
  else {
    const who = nearest((c) => { const d = devicesIn(c, rows, alias); return d.length ? d : /全站|本站/.test(c) ? [new Set(rows.filter((r) => !r.x.device))] : [] },
      (a, b) => { const x = new Set([...a].filter((r) => b.has(r))); return x.size || !(a.size || b.size) ? x : null })
    if (who === null) return null
    if (!inOwn) {
      if (v === 0) return null   // 0 到处都是：同一小句里点了名才算
      const left = (r) => [r.x.name, ...['出口压力', '压力', '温度', '流量', '电流', '电压', '频率', '加载率'].filter((w) => r.x.name.includes(w))].reduce((t, w) => t.replaceAll(norm(w), ''), own)
        .replace(/大?前天|[昨今][天日]|\d{1,2}月\d{1,2}[日号]?/g, '').replace(NUMS, '').replace(PLAIN, '')
      hit = hit.filter((r) => !left(r))
    }
    const named = rows.filter((r) => !r.x.device && r.x.name.length > 2 && own.includes(norm(r.x.name)))   // 写了站级测点的全名（储气罐压力）：说的就是它，不是前面那台的
    if (named.length) hit = hit.filter((r) => named.includes(r))
    if (who) hit = hit.filter((r) => who.has(r) || named.includes(r))   // 站级的点（储气罐压力）写了全名就认
  }
  const when = nearest((c) => daysIn(c, day(now)), (a, b) => (a === b ? a : null))
  if (when === null) return null
  const on = (w) => ({ s }) => { const a = msOf(s.start || s.at), b = s.start ? msOf(s.end) : a + 1, d = msOf(`${w} 00:00`); return w !== '?' && a < d + DAY && b > d }
  for (const w of [when, ...daysIn(tail, day(now))]) if (w) hit = hit.filter(on(w))
  return hit[0]?.key ?? null
}
