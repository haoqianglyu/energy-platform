// 看板 AI 问答（P2-13a）的纯函数：给人看的固定说明、候选和数据来源的显示。接口见 docs/api/CHANGELOG.md 的 P2-12a / 12b 段。
import { bjMinute } from '../../format.js'

// 失败、拒答、建任务出错一律用这里的固定说明，不显示后端或网络的原始错误文本。
export const POLL_MS = 1000              // 轮询间隔
export const POLL_MAX_MS = 240_000       // 建任务起最长 240 秒（同后端「建任务起总时长」，起点 = POST 响应的 created_at）
const SKEW_MS = 30_000                   // created_at 和本机时间差不到 30 秒才用它；差 30 秒及以上（本机时钟不准）改用发 POST 前的本机时间

/** 轮询截止时刻（本机毫秒）：created_at + 240 秒；拿不到 created_at 或本机时钟明显不准时用发 POST 前的本机时间 */
export function deadlineOf(createdAt, before) {
  const c = Date.parse(createdAt ?? '')
  return (Number.isFinite(c) && Math.abs(c - before) < SKEW_MS ? c : before) + POLL_MAX_MS
}
export const OPEN = ['queued', 'running']

export const FAIL_TEXT = {
  queue_timeout: '排队超时，没有开始回答，请稍后再问',
  timeout: '回答超时，请换个问法或稍后再问',
  internal: '问答出错了，请稍后再问',
}
export const FAIL_DEFAULT = FAIL_TEXT.internal
export const REFUSED_TEXT = '本站今天的 AI 问答费用已到上限，明天再问'
export const SCOPE_TEXT = '我只能回答本站设备、用能、告警和平台使用相关的问题'   // 同后端 newco/agent_chat.py
export const USER_DAILY_TEXT = '你今天的提问次数已到上限（200 次），明天再问'
export const WAIT_TEXT = '等了 4 分钟还没有结果，请稍后再问'
export const LOST_TEXT = '取结果失败，请稍后再问'
export const SENT_MAYBE_TEXT = '可能已提交，请稍候查看或重试'

/** 一轮结束后给人看的说明（failed / refused / 超时）；其他状态 null */
export function endNote(r) {
  if (r?.status === 'failed') return FAIL_TEXT[r.fail_reason] || FAIL_DEFAULT
  if (r?.status === 'refused') return r.refuse_reason === 'out_of_scope' ? SCOPE_TEXT : REFUSED_TEXT
  return [...OPEN, 'done', 'need_pick'].includes(r?.status) ? null : FAIL_DEFAULT   // 约定外的状态：按出错说
}

const wait = (s) => (s >= 3600 ? `${Math.ceil(s / 3600)} 小时` : s >= 60 ? `${Math.ceil(s / 60)} 分钟` : `${s} 秒`)
/** 建任务失败 → 固定说明（429 限流 / 当日费用满给友好提示） */
export function askError(e, picking = false) {
  if (e?.timeout) return SENT_MAYBE_TEXT   // 建任务请求超时：服务端可能已经建了（接口没有幂等键，前端没法去重）
  if (e?.status === 429 && e.code === 'daily_quota_exceeded') return REFUSED_TEXT
  if (e?.status === 429 && e.code === 'user_daily_limit') return USER_DAILY_TEXT
  if (e?.status === 429) return e.retryAfter ? `问得太快了，请 ${wait(e.retryAfter)}后再问` : '问得太快了，请稍后再问'
  if (e?.status === 422) return picking ? '这组候选已失效，请重新提问' : '问题要 1–500 字，请改一下再问'
  if (e?.status === 402) return '项目年费已到期，暂停使用'
  if (e?.status === 403 || e?.status === 404) return 'AI 问答目前不可用（未开启或没有权限）'
  return '提交失败，请稍后再问'
}

/** 候选设备：名称（位号） */
// 「名称（位号）」；名称自己以括号结尾（「1# 空压机（75 kW 定频）」）时并进同一个括号，不套两层（同 newco/agent/chat.py device_label）
export const deviceLabel = (c) => {
  if (!c?.code) return c?.name || ''
  const m = /^(.+?)\s*[（(]([^（）()]+)[)）]\s*$/.exec(c.name || '')
  return m ? `${m[1]}（${m[2]}，${c.code}）` : `${c.name || ''}（${c.code}）`
}
/** 区域路径：数组用「 / 」连 */
export const areaText = (a) => (Array.isArray(a) ? a : [a]).filter(Boolean).join(' / ')

export const PICK_TEXT = '找到几台可能的设备，请点选你问的是哪一台'
export const PICK_NEAR_TEXT = '本站没有完全对得上的设备，下面是相近的，请点选你问的是哪一台'   // 同后端 newco/agent_chat.py
const sameName = (c) => String(c.name || '').replace(/[#＃]/g, '号').replace(/\s+/g, '')
/** 候选的两行字：名称一样（「1# 空压机」和「1号空压机」也算）的，把不同的地方（区域，其次类型）提到第一行；都一样就说明只有位号不同 */
export function pickRows(cands) {
  const names = cands.map(sameName)
  return cands.map((c, i) => {
    const twins = cands.filter((x, j) => j !== i && names[j] === names[i])
    const area = areaText(c.area)
    const sub = [area || '未分区域', c.type_name]
    if (!twins.length) return { title: deviceLabel(c), sub: sub.filter(Boolean).join(' · ') }
    const diff = [[area, (x) => areaText(x.area)], [c.type_name, (x) => x.type_name]].find(([v, get]) => v && twins.every((x) => get(x) !== v))?.[0]
    if (!diff) sub.push('名称相同，看位号区分')
    return { title: deviceLabel(diff ? { ...c, name: `${c.name} · ${diff}` } : c), sub: sub.filter(Boolean).join(' · ') }
  })
}

// ---------- 过程行 ----------
const uniq = (a) => [...new Set(a)]
const files = (t) => (t.sources || []).filter((s) => s.kind === 'attachment')
export const dataSources = (t) => (t.sources || []).filter((s) => s.kind !== 'attachment')
export const NO_DATA_HEAD = '这次没有查到可用的数据'   // 同后端 newco/agent_chat.py NO_DATA_TEXT 的开头
/** 步骤文字去掉「正在」（做完了还写「正在」不对） */
export const stepName = (s) => String(s || '').replace(/^正在/, '')
const shortStep = (s) => (/^正在查「/.test(s) ? '查数据' : stepName(s))
/** 用时：6 秒、1 分 05 秒 */
export function secs(ms) {
  const s = Math.max(0, Math.round(ms / 1000))
  return s < 60 ? `${s} 秒` : `${Math.floor(s / 60)} 分 ${String(s % 60).padStart(2, '0')} 秒`
}
export const FAILED = ['failed', 'timeout', 'lost']
/** 一轮结束后的过程总结（不含用时）；不该有过程行的（被拦下、没建成）返回空 */
export function processText(t) {
  if (FAILED.includes(t.status) || (t.note && t.status !== 'refused' && t.status !== 'error')) {
    const last = t.steps[t.steps.length - 1]?.text
    return last ? `出错了，停在「${shortStep(last)}」这一步` : '出错了'
  }
  if (t.status === 'need_pick') return t.candidates.length ? `找到 ${t.candidates.length} 台可能的设备` : '没有找到对得上的设备'
  if (t.status !== 'done') return ''
  const src = dataSources(t), n = files(t).length, out = n ? [`看了 ${n} 个附件`] : []
  if (!src.length) return n ? out[0] : t.answer.startsWith(NO_DATA_HEAD) ? '没有取到数据' : t.steps.length ? `${t.steps.length} 步` : ''
  const dev = uniq(src.flatMap((s) => s.devices || [])).length, pts = uniq(src.flatMap((s) => s.points || [])).length
  if (pts || dev) out.push(...[dev && `查了 ${dev} 台设备`, pts && `${dev ? '' : '查了 '}${pts} 个测点`].filter(Boolean))
  else out.push(`查了${uniq(src.map((s) => s.label)).join('、')}`)
  return out.join('、')
}

// ---------- 来源 ----------
// agent 写的是站本地「YYYY-MM-DD HH:MM」；带时区的时间戳按北京时间
const t16 = (s) => (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/.test(String(s)) ? String(s) : bjMinute(s, String(s)))
export const msOf = (s) => (s ? Date.parse(`${t16(s).replace(' ', 'T')}:00+08:00`) : NaN)
/** 来源的时间：12-10 全天 / 12-10 14:00–17:00 / 12-09 00:00 – 12-11 00:00 / 12-11 09:30；不是今年的带年份 */
export function sourceTime(s, now = Date.now()) {
  const year = `${bjMinute(now).split('-')[0]}-`
  const short = (x) => (x.startsWith(year) ? x.replace(year, '') : x)
  if (!s?.start || !s?.end) return s?.at ? short(t16(s.at)) : ''
  const a = t16(s.start), b = t16(s.end), [d1, h1] = a.split(' '), [d2, h2] = b.split(' ')
  if (h1 === '00:00' && msOf(b) - msOf(a) === 86400e3) return `${short(d1)} 全天`
  return d1 === d2 ? `${short(a)}–${h2}` : `${short(a)} – ${short(b)}`
}
const AGG = { last: '', sum: '合计 ', avg: '平均 ', max: '最高 ', min: '最低 ' }
const num = (v) => Number(v).toLocaleString('en-US', { maximumFractionDigits: 6 })
/** 一条来源的测点行：[{name, vals: [{pre, text}]}]；后端没给 items（中文名和数值）时空 */
export const sourceItems = (s) => (Array.isArray(s.items) ? s.items : []).filter((x) => x?.name).map((x) => ({
  name: x.device ? `${x.device} ${x.name}` : /^全站/.test(x.name) ? x.name : `全站 ${x.name}`,
  vals: (x.values || []).filter((v) => Number.isFinite(v?.value)).map((v) => ({ pre: AGG[v.agg] ?? '', text: `${num(v.value)}${x.unit ? ` ${x.unit}` : ''}` })),
}))
/** 没有测点行时的一句话：1# 空压机（c1）等 2 台 · 3 个测点 */
export function sourceBrief(s) {
  const d = s.devices || [], n = (s.points || []).length
  return [d.length > 1 ? `${d[0]}等 ${d.length} 台` : d[0], n && `${n} 个测点`].filter(Boolean).join(' · ')
}
/** 历史曲线一次最多 6 条线、2 种单位（monitor.js canAdd）：超出的不带 */
function curvePoints(s) {
  const unit = Object.fromEntries((s.items || []).map((x) => [x.point, x.unit || ''])), units = new Set(), out = []
  for (const p of s.points || []) {
    const u = unit[p] ?? ''
    if (out.length >= 6 || (units.size >= 2 && !units.has(u))) continue
    units.add(u); out.push(p)
  }
  return out.join(',')
}
/** 来源点去哪：{text, to} | null。can(页面名) = 本站能不能去那一页 */
export function sourceLink(s, can = () => true, now = Date.now()) {
  const pts = s.points || []
  if (s.label === '站点总览') return { text: '看总览', to: { path: '/' } }
  if (s.label === '告警记录') {
    if (!can('alarms')) return null
    // 告警页的「近 N 天」从 N−1 天前的 0 点算：按日历天数，不按 24 小时
    const back = (msOf(`${dayText(now)} 00:00`) - msOf(`${t16(s.start || s.at).split(' ')[0]} 00:00`)) / 86400e3, since = [1, 7, 30].find((d) => back < d)
    return since ? { text: '看告警', to: { path: '/alarms', query: { status: 'all', since: String(since) } } } : null
  }
  if (!pts.length) return null
  if (s.label === '按日汇总' && pts.every((p) => /kwh$/i.test(p)) && can('energy')) {
    const a = t16(s.start).split(' ')[0], b = dayText(msOf(s.end) - 60e3)
    return { text: '看用能分析', to: { path: '/energy', ...(a <= b ? { query: { start: a, end: b } } : {}) } }
  }
  if (!can('history')) return null
  // 实时数据：前后各半小时；一小时以内的就看「近 1 小时」
  const at = msOf(s.at), old = !s.start && now - at > 3000e3, a = old ? at - 1800e3 : msOf(s.start), b = old ? at + 1800e3 : msOf(s.end)
  return { text: '看曲线', to: { path: '/history', query: { points: curvePoints(s), ...(a < b ? { start: String(a), end: String(b) } : { range: '1h' }) } } }
}
const code = (label) => /[（(]([^（()）]*)[)）]\s*$/.exec(label)?.[1].split(/[，,]/).pop().trim()
const short = (label) => label.replace(/\s*[（(][^（()）]*[)）]\s*$/, '')
const dayText = (ms) => bjMinute(ms).split(' ')[0]
/** 这一行在正文里会怎么称呼：设备（自己的，和它计量的那台）、哪一天 */
function names(s, x) {
  const dev = [x.device, x.of, ...((s.devices || []).length === 1 && x.device ? s.devices : [])].filter(Boolean)
  return dev.length ? [...new Set(dev.flatMap((d) => [d, short(d), code(d)]))].filter((y) => y && y.length > 1) : ['全站', '本站', x.name]
}
function days(s, now) {
  const a = msOf(s.start), b = msOf(s.end)
  if (!(a < b) || b - a > 86400e3) return []
  const d = dayText(a), [y, m, n] = d.split('-').map(Number), back = Math.round((msOf(`${dayText(now)} 00:00`) - msOf(`${d} 00:00`)) / 86400e3)
  return [d, `${d.split('-')[1]}-${d.split('-')[2]}`, `${m}月${n}日`, `${m}/${n}`, `${y}年${m}月${n}日`, ['今天', '昨天', '前天'][back]].filter(Boolean)
}
/** 按数字前面的字挑：离得最近的称呼是谁就留谁；只有一个候选、但前面说的明明是别人，也不留 */
function pickBy(before, cands, all, aliases) {
  const at = (r) => Math.max(-1, ...aliases(r).map((a) => { const k = before.lastIndexOf(a); return k < 0 ? -1 : k + a.length }))
  const best = Math.max(-1, ...all.map(at))
  if (best < 0) return cands
  if (cands.length === 1) return at(cands[0]) >= 0 || !aliases(cands[0]).length ? cands : []
  return cands.filter((r) => at(r) === best)
}
// 数字前面写着这些：是算出来的差、铭牌上的额定值，数值碰巧一样也不是来源里那个
const DERIVED = /(?:相差|差|多|少|(?<!最)[高低](?:了|出|于|约)?\s*$|增加|减少|上升|下降|节省|额定|铭牌|附件里)[^，。；、\d]{0,6}$/
/** 正文里的「数字 + 单位」在来源里对应哪一行：'来源序号-行序号'；对不上、分不清是哪一行都给 null，宁可不能点也不指错。
 *  before = 同一句里这个数前面的字（表格是行名 + 列名），几行数值一样时靠它分。按正文的小数位比，单位要一样；
 *  取整后不到 3 位有效数字的不猜（「不低于 0.6 MPa」不是来源里的 0.612），除非两边本来就相等 */
export function matchSource(sources, n, u, before = '', now = Date.now()) {
  const same = (x) => ({ 度: 'kWh', '°C': '℃' })[x] || x
  if (!u || !/^[-−]?[\d,]+(\.\d+)?$/.test(n) || DERIVED.test(before)) return null
  const v = Number(n.replace(/,/g, '').replace('−', '-')), dp = (n.split('.')[1] || '').length
  const near = n.replace(/\D/g, '').replace(/^0+/, '').length >= 3   // 有效数字够多，才认「四舍五入后相等」
  const all = (sources || []).flatMap((s, i) => (Array.isArray(s.items) ? s.items : []).filter((y) => y?.name).map((x, k) => ({ s, x, key: `${i}-${k}` })))
  let hit = all.filter(({ x }) => same(x.unit) === same(u) && (x.values || []).some((y) => Number.isFinite(y?.value) && (y.value === v || (near && Number(y.value.toFixed(dp)) === v))))
  if (hit.length) hit = pickBy(before, hit, all, ({ s, x }) => names(s, x))
  if (hit.length) hit = pickBy(before, hit, all, ({ s }) => days(s, now))
  const one = hit[0]
  return one && hit.every(({ s, x }) => x.point === one.x.point && s.start === one.s.start) ? one.key : null
}

// ---------- 附件（开关 ai_chat_files，默认关）。上限只在这里写一份，界面上的话都从这里取 ----------
export const FILES = { max: 4, imageMB: 20, fileMB: 8, image: ['jpg', 'jpeg', 'png', 'webp', 'heic'], file: ['pdf', 'xlsx', 'csv', 'docx'] }
export const FILE_ACCEPT = [...FILES.image, ...FILES.file].map((x) => `.${x}`).join(',')
export const FILE_LIMIT_TEXT = `最多 ${FILES.max} 个，图片不超过 ${FILES.imageMB} MB，文件不超过 ${FILES.fileMB} MB`
export const FILE_ONLY_TEXT = '看看这个附件'   // 只有附件、没写字时替他问的话
const ext = (n) => (/\.([a-z0-9]+)$/i.exec(n || '')?.[1] || '').toLowerCase()
export const fileKind = (f) => (FILES.image.includes(ext(f.name)) || /^image\//.test(f.type || '') ? 'image' : 'file')
/** 选中的文件能不能传：不能传返回红字（服务器还会按内容再查一遍） */
export function fileProblem(f) {
  const kind = fileKind(f), mb = kind === 'image' ? FILES.imageMB : FILES.fileMB
  if (kind === 'image' ? f.type && !/^image\/(jpeg|png|webp|heic|heif)$/.test(f.type) : !FILES.file.includes(ext(f.name))) return '不支持这种文件'
  return f.size > mb * 1048576 ? `超过 ${mb} MB` : ''
}
export const sizeText = (b) => (b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round((b || 0) / 1024))} KB`)
/** 长文件名从中间截断，留住扩展名 */
export const midName = (n, max = 18) => (n.length <= max ? n : `${n.slice(0, max - 8)}…${n.slice(-7)}`)
