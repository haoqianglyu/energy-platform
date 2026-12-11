// 点表普通上传（规划 3.9，P1-20）：把 Excel / CSV / JSON 解析成测点行，交给后端「点表上传预演」逐行校验、自动生成轮询块。
// 这里只管把文件读懂（地址十六进制 / 十进制、功能码缺省 03、类型别名、是否累计量……），测点键 / 单位 / 重叠这些以后端为准。
// 标准模板 web/public/templates/pointmap-template.xlsx（开关 POINT_TYPES_EXT 开时换 pointmap-template-ext.xlsx）由 scripts/gen-pointmap-template.py 生成，列名改了两边一起改。
import { parseCsv } from './assets.js'

export const TEMPLATE_URL = 'templates/pointmap-template.xlsx'
export const TEMPLATE_EXT_URL = 'templates/pointmap-template-ext.xlsx'   // 开关开时：多一列「位」、多两种 32 位整数的示例
export const MAX_ROWS = 1000   // 同后端 MAX_PLAN_ROWS

// 表头 → 字段。表头去掉括号里的注释、空格后比较（「读周期（秒）」「读周期(s)」都认）
const COLS_BASE = {
  序号: 'no', 功能码: 'fc', 地址: 'addr', 寄存器地址: 'addr', 名称: 'name', 平台测点键: 'key', 测点键: 'key', 单位: 'unit', 倍率: 'scale',
  数据类型: 'type', 类型: 'type', 读周期: 'interval_s', 量程下限: 'lo', 量程上限: 'hi', 是否累计量: 'counter', 累计量: 'counter', 说明: 'desc', 备注: 'desc',
}
const REQUIRED = ['addr', 'key', 'type']
const TYPES = {
  float32: 'float32', float: 'float32', real: 'float32', 浮点: 'float32', 浮点数: 'float32', '32位浮点': 'float32', 单精度浮点: 'float32',
  uint16: 'uint16', u16: 'uint16', word: 'uint16', unsigned: 'uint16', 无符号: 'uint16', '16位无符号整数': 'uint16', 无符号整数: 'uint16',
  int16: 'int16', i16: 'int16', short: 'int16', signed: 'int16', 有符号: 'int16', '16位有符号整数': 'int16', 有符号整数: 'int16',
}
// P2-27b：后端开关 POINT_TYPES_EXT 开时（GET /api/admin/me 的 features.point_types_ext === true，键缺失、false、别的值都按关）
// 另认 uint32 / int32 和「位」列。关时上面三张表原样用，解析结果与改动前逐字相同（tests/p227b-point-types.vitest.js 的快照）
export const pointTypesExt = (me) => me?.features?.point_types_ext === true
const COLS_EXT = { ...COLS_BASE, 位: 'bit', 位号: 'bit', bit: 'bit', BIT: 'bit', Bit: 'bit', 按位取值: 'bit' }
const TYPES_EXT = { ...TYPES,
  uint32: 'uint32', u32: 'uint32', dword: 'uint32', udint: 'uint32', '32位无符号整数': 'uint32',
  int32: 'int32', i32: 'int32', dint: 'int32', long: 'int32', '32位有符号整数': 'int32' }
export const UPLOAD_TYPES = (ext) => (ext ? ['float32', 'uint16', 'int16', 'uint32', 'int32'] : ['float32', 'uint16', 'int16'])
// 同后端 newco/pollplan.py 的预演文案：位号不是 0–15 的整数时后端整批 422，前端先拦下、不发给后端
const BIT_PROBLEM = '按位取值（bit）只能用在 uint16 / int16 上、位号 0–15，且不能再带倍率'
const BYTE_ORDERS = ['ABCD', 'CDAB', 'BADC', 'DCBA']
const YES = ['是', 'y', 'yes', 'true', '1', '√', '✓'], NO = ['否', 'n', 'no', 'false', '0', '']

const txt = (v) => (v == null ? '' : String(v).trim())
const normHead = (v) => txt(v).replace(/[（(][^）)]*[）)]/g, '').replace(/\s+/g, '')

/** 地址：数字原样；0x1001 / 1001H 按十六进制；纯数字按十进制。看不懂返回 NaN，空返回 null */
export function parseAddr(v) {
  if (v == null || txt(v) === '') return null
  if (typeof v === 'number') return Number.isInteger(v) ? v : NaN
  const s = txt(v).replace(/\s+/g, '')
  let m
  if ((m = s.match(/^0x([0-9a-f]+)$/i))) return parseInt(m[1], 16)
  if ((m = s.match(/^([0-9a-f]+)h$/i))) return parseInt(m[1], 16)
  if (/^\d+$/.test(s)) return parseInt(s, 10)
  return NaN
}

/** 功能码：空 = null（后端按 03）；03 / 3 / 0x03 都认 */
export function parseFc(v) {
  const s = txt(v)
  if (!s) return null
  const n = parseAddr(s)
  return Number.isNaN(n) ? NaN : n
}

export function normType(v, { ext = false } = {}) {
  const s = txt(v).toLowerCase().replace(/\s+/g, '')
  return (ext ? TYPES_EXT : TYPES)[s] || s
}

const num = (v) => { const s = txt(v); if (!s) return null; const n = typeof v === 'number' ? v : Number(s); return Number.isFinite(n) ? n : NaN }

/** 一行单元格（按字段名取好的）→ 测点行 + 本地问题 */
export function toRow(get, line, { ext = false } = {}) {
  const problems = []
  const r = { row: line, key: txt(get('key')), unit: txt(get('unit')), type: normType(get('type'), { ext }), counter: false }
  for (const [f, n, name] of [['key', 60, '平台测点键'], ['unit', 20, '单位'], ['type', 20, '数据类型']]) {
    if (cpLen(r[f]) > n) { problems.push(`${name}超过 ${n} 个字`); r[f] = cpCut(r[f], n) }   // 按码点（同后端），不拆代理对   // 后端按这些长度收，超了整批 422
  }
  const addr = parseAddr(get('addr'))
  if (addr == null) problems.push('地址没填')
  else if (Number.isNaN(addr) || addr > 0xFFFFFF) problems.push(`地址「${txt(get('addr'))}」看不懂（十六进制写 0x1001 或 1001H，十进制直接写数字）`)
  r.addr = addr == null || Number.isNaN(addr) || addr > 0xFFFFFF ? null : addr
  const fc = parseFc(get('fc'))
  const fcBad = Number.isNaN(fc) || (fc != null && fc > 255)
  if (fcBad) problems.push(`功能码「${txt(get('fc'))}」看不懂`)
  r.fc = fcBad ? null : fc
  if (!r.key) problems.push('平台测点键没填')
  if (!r.type) problems.push('数据类型没填')
  if (ext && txt(get('bit')) !== '') {   // 类型对不对、带没带倍率交给后端预演查（同一句文案）
    const b = /^\d+$/.test(txt(get('bit'))) ? Number(txt(get('bit'))) : NaN   // 只认十进制整数（0x3、1e1 不认）
    if (b >= 0 && b <= 15) r.bit = b
    else { problems.push(`位「${txt(get('bit')).slice(0, 20)}」不对：${BIT_PROBLEM}`); r._skip = true }
  }
  const scale = num(get('scale'))
  if (Number.isNaN(scale)) problems.push(`倍率「${txt(get('scale'))}」不是数字`)
  else if (scale != null) r.scale = scale
  const iv = num(get('interval_s'))
  if (Number.isNaN(iv) || (iv != null && (iv < 0.1 || iv > 86400))) problems.push(`读周期「${txt(get('interval_s'))}」要是 0.1–86400 之间的秒数`)
  else if (iv != null) r.interval_s = iv
  const lo = num(get('lo')), hi = num(get('hi'))
  if (Number.isNaN(lo) || Number.isNaN(hi)) problems.push('量程要填数字')
  else if ((lo == null) !== (hi == null)) problems.push('量程下限和上限要么都填，要么都不填')
  else if (lo != null) r.range = [lo, hi]
  const c = txt(get('counter')).toLowerCase()
  if (YES.includes(c)) r.counter = true
  else if (!NO.includes(c)) problems.push(`是否累计量「${txt(get('counter'))}」请填 是 / 否`)
  const note = [txt(get('name')), txt(get('desc'))].filter(Boolean).join('；')
  if (cpLen(note) > NOTE_MAX) problems.push(`名称和说明合起来超过 ${NOTE_MAX} 字（现在 ${cpLen(note)} 字），请删短`)   // 不悄悄截断（Codex 第 1 轮必须修）
  if (note) r.note = note
  if (txt(get('name'))) r.name = txt(get('name')).slice(0, 60)   // 只在前端用（列出丢弃了哪些行），不发给后端
  // 原始格子留在行上（只在前端用）：预览里改一行时以它为底，只盖用户改过的项，解析失败被丢掉的字段不会变成「没填」
  r._cells = Object.fromEntries((ext ? [...CELLS, 'bit'] : CELLS).map((f) => [f, get(f)]))
  return { row: r, problems }
}
const NOTE_MAX = 300, MANUAL_MAX = 500
// 字数按 Unicode 码点算（同后端 max_length），截断也按码点，不拆开表情等代理对（Codex 第 3 轮必须修）
const cpLen = (t) => [...t].length
const cpCut = (t, n) => [...t].slice(0, n).join('')
const manualProblem = (meta) => (meta.manual && cpLen(meta.manual) > MANUAL_MAX ? `手册出处超过 ${MANUAL_MAX} 字（现在 ${cpLen(meta.manual)} 字），请删短` : '')
const CELLS = ['fc', 'addr', 'key', 'unit', 'scale', 'type', 'interval_s', 'lo', 'hi', 'counter', 'name', 'desc']

/**
 * 二维表（Excel 第一个工作表 / CSV）→ { meta: {byte_order, manual}, rows: [{row, problems, ...}], fileProblems: [] }。
 * 表头行 = 第一行同时有「地址」「平台测点键」的行；它上面的行是表头区（字节序、手册出处写在标签右边那一格）。行号从 1 起，和 Excel 一致。
 */
export function tableToPoints(table, { ext = false } = {}) {
  const COLS = ext ? COLS_EXT : COLS_BASE
  const t = (table || []).map((r) => (Array.isArray(r) ? r : []))
  const hi = t.findIndex((r) => { const f = r.map((h) => COLS[normHead(h)]); return f.includes('addr') && f.includes('key') })
  if (hi < 0) return { meta: {}, rows: [], fileProblems: ['没找到表头：要有一行写着「地址」「平台测点键」「数据类型」……，请用标准模板'] }
  const idx = {}
  t[hi].forEach((h, i) => { const f = COLS[normHead(h)]; if (f && !(f in idx)) idx[f] = i })
  const miss = REQUIRED.filter((f) => !(f in idx))
  const NAMES = { addr: '地址', key: '平台测点键', type: '数据类型' }
  if (miss.length) return { meta: {}, rows: [], fileProblems: [`表头缺少：${miss.map((f) => NAMES[f]).join('、')}`] }
  const meta = {}
  for (const r of t.slice(0, hi)) {
    r.forEach((v, i) => {
      const h = normHead(v), val = () => txt(r.slice(i + 1).find((x) => txt(x) !== ''))
      if (h === '字节序' && !meta.byte_order) meta.byte_order = val().toUpperCase()
      if ((h === '手册出处' || h === '手册') && !meta.manual) meta.manual = val()
    })
  }
  if (meta.manual && /^（.*）$/.test(meta.manual)) delete meta.manual   // 模板里的占位提示没改
  const boProblem = badByteOrder(meta)
  const rows = []
  for (let i = hi + 1; i < t.length; i++) {
    const cells = t[i]
    if (!cells.some((v) => txt(v) !== '')) continue
    const { row, problems } = toRow((f) => (f in idx ? cells[idx[f]] : null), i + 1, { ext })
    rows.push({ ...row, problems })
  }
  const fileProblems = rows.length ? [] : ['表头下面没有测点']
  if (rows.length > MAX_ROWS) fileProblems.push(`测点超过 ${MAX_ROWS} 行，请拆成几份`)
  if (boProblem) fileProblems.push(boProblem)
  if (manualProblem(meta)) fileProblems.push(manualProblem(meta))
  return { meta, rows, fileProblems }
}

/**
 * JSON 文件：点表内容（同 pointmap.yaml 的一个模板，可带 polls / alarms / params），或者测点数组。
 * 轮询块不沿用文件里的，统一重新生成（读周期取测点所在旧块的 interval_s）；alarms / params 等其余字段原样带上（extra）。
 */
export function jsonToPoints(text, { ext = false } = {}) {
  let o
  try { o = JSON.parse(String(text).replace(/^﻿/, '')) } catch (e) { return { meta: {}, rows: [], fileProblems: [`JSON 格式不对：${e.message}`] } }
  const doc = Array.isArray(o) ? { points: o } : o
  if (!doc || typeof doc !== 'object' || !Array.isArray(doc.points)) return { meta: {}, rows: [], fileProblems: ['JSON 里要有 points 数组（点表内容）或者本身就是测点数组'] }
  if (doc.transport && doc.transport !== 'modbus') return { meta: {}, rows: [], fileProblems: [`这是 ${doc.transport} 点表，上传只支持 Modbus；请用「从空白开始」粘贴 JSON`] }
  const polls = Array.isArray(doc.polls) ? doc.polls : []
  const meta = {}
  if (typeof doc.byte_order === 'string') meta.byte_order = doc.byte_order.toUpperCase()
  const boProblem = doc.byte_order != null && typeof doc.byte_order !== 'string' ? 'byte_order 只认 ABCD / CDAB / BADC / DCBA 这种写法' : badByteOrder(meta)
  if (doc.manual) meta.manual = String(doc.manual)
  const extra = Object.fromEntries(Object.entries(doc).filter(([k]) => !['points', 'polls', 'byte_order', 'manual'].includes(k)))
  const rows = doc.points.map((p, i) => {
    if (!p || typeof p !== 'object') return { row: i + 1, key: '', unit: '', type: '', addr: null, fc: null, counter: false, problems: ['不是对象'], _cells: {}, _extra: ['不是对象'] }
    const a = typeof p.addr === 'number' ? p.addr : parseAddr(p.addr)
    const pl = polls.find((x) => Number.isInteger(a) && x && a >= x.start && a < x.start + x.count)
    const get = (f) => ({ fc: p.fc ?? pl?.fc, addr: p.addr, key: p.key, unit: p.unit, scale: p.scale, type: p.type ?? 'float32',
      interval_s: p.interval_s ?? pl?.interval_s, lo: p.range?.[0], hi: p.range?.[1],
      counter: p.counter === true ? '是' : '', name: '', desc: p.note, bit: p.bit === true || p.bit === false ? String(p.bit) : p.bit })[f]
    const { row, problems } = toRow(get, i + 1, { ext })
    // 文件里带了、上传会丢掉的字段：预览里改不到，改别的项重新检查时也照旧带上（_extra）
    let _extra = [['convert', 'convert（mA 换算）'], ['expected_interval_s', 'expected_interval_s（超时判定周期）'], ['field', 'field（推送型字段名）']]
      .filter(([k]) => p[k] != null).map(([, what]) => `带 ${what} 的测点上传暂不支持（会丢掉），请用「从空白开始」粘贴 JSON`)
    // range 只认 [下限, 上限] 两个数；多一项、少一项都不悄悄改成别的值（Codex 第 1 轮必须修），改一行重新检查时照旧带上
    if (p.range != null && !(Array.isArray(p.range) && p.range.length === 2)) _extra.push(`range 要写成 [下限, 上限] 两个数（现在是 ${JSON.stringify(p.range).slice(0, 40)}）`)
    return { ...row, problems: [...problems, ..._extra], _extra }
  })
  const fileProblems = rows.length ? [] : ['points 是空的']
  if (rows.length > MAX_ROWS) fileProblems.push(`测点超过 ${MAX_ROWS} 行，请拆成几份`)
  if (boProblem) fileProblems.push(boProblem)
  if (manualProblem(meta)) fileProblems.push(manualProblem(meta))
  return { meta, rows, fileProblems, extra }
}

// 字节序只认四种写法；不认识的不发给后端（后端限 8 个字，写成「CDAB（低字在前）」会让整批 422），当文件问题报
function badByteOrder(meta) {
  if (!meta.byte_order || BYTE_ORDERS.includes(meta.byte_order)) return ''
  const s = meta.byte_order; delete meta.byte_order
  return `字节序「${s.slice(0, 20)}」不认识，只填 ABCD / CDAB / BADC / DCBA 之一`
}

/** 读文件：xlsx 用 read-excel-file（按需加载，只读第一个工作表），csv 按 UTF-8，json 直接解析 */
export async function readPointFile(f, opts = {}) {
  if (/\.json$/i.test(f.name)) return jsonToPoints(await f.text(), opts)
  if (/\.csv$/i.test(f.name)) return tableToPoints(parseCsv(await f.text()), opts)
  if (/\.xlsx$/i.test(f.name)) { const { readSheet } = await import('read-excel-file/browser'); return tableToPoints(await readSheet(f), opts) }
  return { meta: {}, rows: [], fileProblems: ['只支持 .xlsx、.csv、.json 文件'] }
}

/** 预览里改一行：以这一行在文件里的原始格子为底，只盖用户改过的项（字符串，同文件里的写法），重新解析出新行和问题。
 *  没改的项按原文重新解析，原来的问题照旧在；JSON 行上传会丢掉的字段（convert 等）的问题也照旧带上 */
export function reparse(r, edits, opts = {}) {
  const base = r._cells || {}
  const { row, problems } = toRow((f) => (f in edits ? edits[f] : base[f]), r.row, opts)
  const _extra = r._extra || []
  return { ...row, problems: [...problems, ..._extra], ...(_extra.length ? { _extra } : {}) }
}

/** 发给后端的测点行（去掉本地问题字段） */
export const planBody = (parsed) => ({
  ...(parsed.meta.byte_order ? { byte_order: parsed.meta.byte_order } : {}),
  ...(parsed.meta.manual ? { manual: parsed.meta.manual } : {}),   // 超长已作为文件问题挡住保存，这里不截
  // 这几个只在前端用。说明超长的行本地已报问题、挡保存；发去预演时截到后端上限，免得整批 422 让行问题显示不出来（Codex 第 2 轮必须修）
  // 位号不对的行（只在开关开时有 _skip）不发：按整个 16 位发过去会占住寄存器和测点键，让同一寄存器上正常的按位行被误报重叠 / 重复（自审建议 1）
  points: sendRows(parsed.rows).map(({ problems, name, _cells, _extra, _skip, ...r }) => (r.note && cpLen(r.note) > NOTE_MAX ? { ...r, note: cpCut(r.note, NOTE_MAX) } : r)),
})
// 全是位号不对的行时照旧全发（后端要求至少一行），本地问题照样挡保存
const sendRows = (rows) => { const ok = rows.filter((r) => !r._skip); return ok.length ? ok : rows }

export const hex4 = (a) => (Number.isInteger(a) ? '0x' + a.toString(16).toUpperCase().padStart(4, '0') : '—')
