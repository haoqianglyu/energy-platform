// 点表 AI 导入的逐格核对（P2-30b-2）用到的纯函数。数据形状见 newco/agent/profile_organize.py（格、出处、flag）和
// newco/api_admin_import.py 的确认进度（rows / issues / pending / errors）。
import { KEYS } from './pointKeys.js'
import { UPLOAD_TYPES } from './pointmapUpload.js'

export const FIELDS = [['name', '名称'], ['key', '标准测点'], ['addr', '地址'], ['fc', '功能码'], ['type', '数据类型'], ['order', '字节序'], ['scale', '倍率'], ['unit', '单位'], ['range', '量程'], ['rw', '读写']]
export const FIELD_NAME = Object.fromEntries(FIELDS)
/** 下拉的选项：标准写法，加上这一格现在的值和另一遍的值（原文写法如 UINT16 不在标准写法里也要选得中）。不是下拉的字段返回 null */
export function choices(f, ext, ...more) { const std = STD(ext)[f]; return std && [...new Set([...more.map(show).filter(Boolean), ...std])] }
const STD = (ext) => ({ fc: ['03', '04'], type: UPLOAD_TYPES(ext), order: ['ABCD', 'CDAB', 'BADC', 'DCBA'], rw: ['r', 'rw', 'w'] })
export const RW_NAME = { r: '只读', rw: '可读可写', w: '只写（不导入）' }
export const cellOf = (row, f) => row?.cells?.[f] || {}
export const show = (v) => (v == null ? '' : String(v))
export const keyName = (k) => KEYS[k]?.[1] || ''

/** 输入框的字 → 发给后端的值：空 = null；倍率能当数字就发数字；没改过（发出去和原值一样，如 0.10 和 0.1）返回 undefined */
export function editValue(f, text, old) {
  const t = String(text ?? '').trim()
  if (t === show(old).trim()) return undefined
  if (t === '') return null
  const v = f === 'scale' && /^[-+]?\d+(\.\d+)?(e[-+]?\d+)?$/i.test(t) && Number.isFinite(Number(t)) ? Number(t) : t
  return show(v) === show(old).trim() ? undefined : v
}

const FLAG = { low_conf: 'AI 把握不大', one_pass: '整理了两遍，只有一遍有这一行', ambiguous: '有相似的行，AI 分不清对应关系', no_source: 'AI 没指出依据的原文', from_note: '倍率来自表格外面的一段话，请核对说的是不是这张表',
  missed: 'AI 没整理出这一行，这里照抄的是原文', addr_filled: 'AI 没写地址，这里照原文补的，请核对', addr_source: '地址和 AI 指的那行原文对不上，请核对', row_mismatch: '地址和名称取自原文的不同行，请核对有没有错行',
  not_in_text: '原文里找不到这个写法，可能是 AI 猜的，请核对',
  scale_unsaid: '原文像是写了换算，AI 没填倍率（空着按 1 算），请核对',
  scale_mixed: '同一列的放大倍数，有的行取了倒数、有的照抄，请核对（原文写放大 10 倍的应填 0.1）' }
/** AI 漏掉、照原文补的占位行，人还没改过地址也没排除 */
export const isMissed = (row) => !!cellOf(row, 'addr').flag?.includes('missed')
/** AI 自己标的疑点 → 给人看的话 */
export const flagText = (c) => (c?.flag || []).map((k) => (k === 'disagree' ? `整理了两遍，结果不一样：另一遍是「${c.alt == null ? '空' : c.alt}」` : FLAG[k] || k))

/** 一行的状态：skip 不导入 / error 必须改 / pending 等核对 / ok */
export function rowState(row, i, pending) {
  if (row.issues.some((x) => x.level === 'skip')) return 'skip'
  if (row.issues.some((x) => x.level === 'error')) return 'error'
  return pending.some((p) => p.row === i) ? 'pending' : 'ok'
}
export const ROW_STATE = { skip: ['不导入', 'none'], error: ['要改', 'destructive'], pending: ['等核对', 'warning'], ok: ['没问题', 'success'] }
/** 这一行不导入是不是人点的（把读写改成了只写），是才给「恢复导入」 */
/** 后端会当成只写、跳过的写法（同 profile_checks._skip） */
export const isWrite = (v) => ['w', 'wo', 'write', '写', '只写', 'writeonly'].includes(show(v).replace(/[\s\-_–]/g, '').toLowerCase())
export const droppedByUser = (row) => cellOf(row, 'rw').edited === true && cellOf(row, 'rw').v === 'w'

/** 存进点表的样子：地址减过偏移、倍率乘过单位换算，和格子里的原文写法可能不同，给人一起看 */
export const pointText = (p) => (p ? [p.addr == null ? null : `地址 ${p.addr}（0x${Number(p.addr).toString(16).toUpperCase().padStart(4, '0')}）`, `功能码 ${String(p.fc).padStart(2, '0')}`, p.type, p.order, `倍率 ${+Number(p.scale).toPrecision(6)}`, p.unit, p.key].filter(Boolean).join('，') : '')

// ---------- 原文 ----------
const num = (n) => `第 ${n} 行`
const place = (b) => (b.page != null ? `第 ${b.page} 页${num(b.line)}` : b.sheet != null ? `${b.sheet} ${num(b.row)}` : b.table != null ? `表 ${b.table} ${num(b.row)}` : b.para != null ? `第 ${b.para} 段` : b.row != null ? num(b.row) : '')
/** 抽出的文字块按原文的一行归拢（表格一行的几格合在一起）。返回 { lines: [{ at, cells: [{ b, text }] }], lineOf: 块下标 → 第几条 } */
export function sourceLines(blocks) {
  const lines = [], lineOf = []
  let last = null
  ;(Array.isArray(blocks) ? blocks : []).forEach((b, i) => {
    const at = place(b || {})
    if (!at || at !== last) lines.push({ at, cells: [] })
    last = at; lineOf[i] = lines.length - 1
    lines[lines.length - 1].cells.push({ b: i, text: show(b?.text) })
  })
  return { lines, lineOf }
}
export const srcIds = (c) => [...(c?.src || []), ...(c?.alt_src || [])].map((s) => s?.b).filter(Number.isInteger)
/** 一行测点要对照的原文：各格出处所在的那几行，前后各带一行。出处一行都不省（省了人就核对不全），max 只管要不要带前后行。不连着的地方 gap = true */
export function contextLines(src, row, max = 14) {
  const hit = [...new Set(FIELDS.flatMap(([f]) => srcIds(cellOf(row, f))).map((b) => src.lineOf[b]).filter((n) => n != null))].sort((a, b) => a - b)
  const want = new Set(hit)
  for (const n of hit) for (const k of [n - 1, n + 1]) if (want.size < max && src.lines[k]) want.add(k)
  return [...want].sort((a, b) => a - b).map((n, i, all) => ({ ...src.lines[n], n, gap: i > 0 && n !== all[i - 1] + 1 }))
}
