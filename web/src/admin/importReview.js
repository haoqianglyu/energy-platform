// 点表 AI 导入的逐格核对（P2-30b-2）用到的纯函数。数据形状见 newco/agent/profile_organize.py（格、出处、flag）和
// newco/api_admin_import.py 的确认进度（rows / issues / pending / errors）。
import { KEYS } from './pointKeys.js'
import { UPLOAD_TYPES } from './pointmapUpload.js'

export const FIELDS = [['name', '名称'], ['key', '标准测点'], ['addr', '地址'], ['fc', '功能码'], ['type', '数据类型'], ['order', '字节序'], ['scale', '倍率'], ['unit', '单位'], ['range', '量程'], ['rw', '读写']]
export const FIELD_NAME = Object.fromEntries(FIELDS)
/** 下拉的选项；原文的写法（如 UINT16）不在里面时由页面另加一项 */
export const choices = (f, ext) => ({ fc: ['03', '04'], type: UPLOAD_TYPES(ext), order: ['ABCD', 'CDAB', 'BADC', 'DCBA'], rw: ['r', 'rw', 'w'] })[f] || null
export const RW_NAME = { r: '只读', rw: '可读可写', w: '只写（不导入）' }
export const cellOf = (row, f) => row?.cells?.[f] || {}
export const show = (v) => (v == null ? '' : String(v))
export const keyName = (k) => KEYS[k]?.[1] || ''

/** 输入框的字 → 发给后端的值：空 = null；倍率能当数字就发数字；没改过（和原值显示一样）返回 undefined */
export function editValue(f, text, old) {
  const t = String(text ?? '').trim()
  if (t === show(old).trim()) return undefined
  if (t === '') return null
  return f === 'scale' && /^[-+]?\d+(\.\d+)?(e[-+]?\d+)?$/i.test(t) && Number.isFinite(Number(t)) ? Number(t) : t
}

const FLAG = { low_conf: 'AI 把握不大', one_pass: '整理了两遍，只有一遍有这一行', ambiguous: '有相似的行，AI 分不清对应关系', no_source: 'AI 没指出依据的原文' }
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
export const droppedByUser = (row) => cellOf(row, 'rw').edited === true && cellOf(row, 'rw').v === 'w'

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
/** 一行测点要对照的原文：各格出处所在的那几行，前后各带一行；最多 max 行（出处那几行优先）。不连着的地方 gap = true */
export function contextLines(src, row, max = 14) {
  const hit = [...new Set(FIELDS.flatMap(([f]) => srcIds(cellOf(row, f))).map((b) => src.lineOf[b]).filter((n) => n != null))].sort((a, b) => a - b)
  const want = new Set(hit.slice(0, max))
  for (const n of hit) for (const k of [n - 1, n + 1]) if (want.size < max && src.lines[k]) want.add(k)
  return [...want].sort((a, b) => a - b).map((n, i, all) => ({ ...src.lines[n], n, gap: i > 0 && n !== all[i - 1] + 1 }))
}
