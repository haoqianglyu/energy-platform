// 点表 AI 导入的模拟数据（P2-30b；开关 localStorage['newco.mockAiImport'] = '1'，关时 404，同后端）。
// 上传后按墙钟推进：4 秒排队 → 8 秒整理 → 等人核对。文字都是编的，不是任何厂家的说明书。
import { addAiDraft, mockFlag, modelInfo, modelVariants } from './mockModels.js'

const ok = (json, status = 200) => ({ status, json }), err = (status, detail, code) => ({ status, json: { detail, code } })
const HOUR = 3600e3, iso = (ms) => new Date(ms).toISOString()
const C = (v, b, conf = 0.95, more = {}) => ({ v, conf, src: b == null ? [] : [{ b, page: 12, line: b + 1 }], ...more })
export const BLOCKS = ['表 4-1 测量数据寄存器（功能码 03H，只读）', '地址 名称 数据类型 单位 倍率', '0x0000 A 相电压 UINT16 V 0.1', '0x0001 A 相电流 UINT16 A 0.01',
  '0x0002 有功功率 INT32 W 1', '0x0004 功率因数 UINT16 0.001', '0x0005 频率 UINT16 Hz 0.01', '0x0006 正向有功电能 UINT32 kWh 0.01', '0x0010 通讯地址 UINT16 读写']
const ROW = (b, name, key, addr, type, unit, scale, more = {}) => ({ cells: { key: C(key, b, 0.8), name: C(name, b), addr: C(addr, b), fc: C('03', 0), type: C(type, b), order: C(null, null, 0),
  scale: C(scale, b), unit: C(unit, b), rw: C('r', 0), range: C(null, null, 0), ...more } })
const result = () => ({ version: 1, model: 'mock', passes: 2, chunks: 1, calls: [], rows: [
  ROW(2, 'A 相电压', 'u_a', '0x0000', 'uint16', 'V', 0.1), ROW(3, 'A 相电流', 'i_a', '0x0001', 'uint16', 'A', 0.01, { scale: C(0.01, 3, 0.5, { alt: 0.001, flag: ['disagree', 'low_conf'] }) }),
  ROW(4, '有功功率', 'p_total', '0x0002', 'int32', 'W', 1), ROW(5, '功率因数', 'pf_total', '0x0004', 'uint16', null, 0.001), ROW(6, '频率', 'freq', '0x0005', 'uint16', 'Hz', 0.01, { type: C('uint16', 6, 0.4, { flag: ['low_conf'] }) }),
  ROW(7, '正向有功电能', 'energy_imp_kwh', '0x0006', 'uint32', 'kWh', 0.01), { ...ROW(8, null, null, null, null, null, null, { addr: C('0x0010', 8, 0, { flag: ['missed'] }), name: C('通讯地址 UINT16 读写', 8, 0, { flag: ['missed'] }), fc: C(null, null, 0), rw: C(null, null, 0) }), flag: ['missed'] }] })
const T0 = Date.now()
const J = (id, filename, status, ago, more = {}) => ({ id, model_id: 2, variant_id: modelVariants(2)[0].id, filename, mime: 'application/pdf', size: 482113, sha256: '0'.repeat(64), scope: null, status,
  tokens: 0, cost_cny: 0, duration_s: null, error: null, profile_id: null, created_by: 1, created_at: iso(T0 - ago * HOUR), started_at: null, finished_at: null, extracted: null, result: null, review: null, ...more })
const DONE = () => readOrder({ tokens: 18200, cost_cny: 0.06312, duration_s: 96, extracted: { blocks: BLOCKS.map((text, i) => ({ page: 12, line: i + 1, text })) }, result: result() })
// 整表字节序卡（模拟 PROFILE_IMPORT_CARDS 开）：'newco.mockImportCards' = '1'；再加 'newco.mockImportOrder' = '1' → 32 位的行读到一种（不加就是原文没写）
const NOTE = '注：32 位数据占两个寄存器，字节序 ABCD（高字在前）'
function readOrder(d) {
  if (!mockFlag('newco.mockImportOrder')) return d
  d.extracted.blocks.push({ page: 14, line: 3, text: NOTE })
  const b = d.extracted.blocks.length - 1
  for (const i of [2, 5]) d.result.rows[i].cells.order = { ...C('ABCD', null, 0.5, { alt: null, flag: ['disagree'] }), src: [{ b, page: 14, line: 3 }] }
  return d
}
function cardOf(rows, pending) {
  if (!mockFlag('newco.mockImportCards')) return []
  const at = rows.flatMap((r, i) => (r.point && WIDE.includes(val(r, 'type')) && !r.flag ? [i] : [])), todo = at.filter((i) => pending.some((p) => p.row === i && p.field === 'order'))
  const read = [...new Set(rows.map((r) => val(r, 'order')).filter(Boolean))]
  if (todo.length < 2 || read.length > 1) return []
  const src = at.flatMap((i) => rows[i].cells.order.src || []).filter((x, k, a) => a.findIndex((y) => y.b === x.b) === k)
  return [{ id: 'order', kind: 'order', case: read[0] ? 'B' : 'A', read: read[0] || null, by_hand: !!read[0] && at.every((i) => !val(rows[i], 'order') || rows[i].cells.order.edited), n: todo.length, rows: at,
    agreed: at.filter((i) => !todo.includes(i) && val(rows[i], 'order')).length, one_side: todo.filter((i) => rows[i].cells.order.flag?.includes('disagree')).length, not_in_text: 0, src,
    choices: ['ABCD', 'CDAB', 'BADC', 'DCBA'], allow_blank: !read[0], gsig: `g${pending.filter((p) => p.field === 'order').map((p) => p.sig).join('')}` }]
}
let jobs = null
const all = () => (jobs ||= [J(401, '三相电表通讯协议 V2.1（示例）.pdf', 'need_review', 1, { scope: '12-15', ...DONE() }), J(402, '导轨表寄存器表.xlsx', 'running', 0.02),
  J(403, '扫描版说明书.pdf', 'failed', 30, { error: '文件里没有抽到文字（扫描件或图片暂不支持），请传文字版' }), J(404, '旧版点表.csv', 'cancelled', 52)])
function step(x) {
  if (!x.auto || !['uploaded', 'running'].includes(x.status)) return x
  const s = (Date.now() - Date.parse(x.created_at)) / 1000
  return Object.assign(x, s > 12 ? { status: 'need_review', ...DONE() } : s > 4 ? { status: 'running' } : {})
}
const brief = ({ extracted, result: r, review, auto, ...x }) => x   // eslint-disable-line no-unused-vars
const full = ({ auto, ...x }) => JSON.parse(JSON.stringify(x))   // eslint-disable-line no-unused-vars

// 核对用的简化检查：只够页面演示和截图，规则以 newco/profile_checks.py 为准
const FS = ['key', 'name', 'addr', 'fc', 'type', 'order', 'scale', 'unit', 'rw', 'range'], WIDE = ['uint32', 'int32', 'float32'], TYPES = ['uint16', 'int16', ...WIDE]
const val = (r, f) => r.cells[f]?.v ?? null
function reviewOf(x) {
  const done = x.review?.cells || {}, pending = [], errors = []
  const rows = x.result.rows.map((r0, i) => {
    const r = JSON.parse(JSON.stringify(r0)), issues = [], add = (code, level, field, msg) => issues.push({ code, level, row: i, field, msg })
    for (const f of FS) if (done[`${i}:${f}`] && 'v' in done[`${i}:${f}`]) { const { flag, ...c } = r.cells[f]; r.cells[f] = { ...c, v: done[`${i}:${f}`].v, edited: true } }   // eslint-disable-line no-unused-vars
    if (['w'].includes(val(r, 'rw'))) { add('write_only', 'skip', 'rw', '写寄存器，不导入（平台只读，网关只发 03 / 04）'); return { ...r, issues, point: null } }
    const t = val(r, 'type'), key = val(r, 'key'), point = { order: val(r, 'order'), key: key || `x_row${i + 1}`, addr: Number(val(r, 'addr')), fc: 3, type: t, unit: val(r, 'unit') || '', scale: Number(val(r, 'scale') ?? 1) }
    if (!TYPES.includes(t)) add('type_missing', 'error', 'type', t ? `数据类型「${t}」认不出，请改成 ${TYPES.join(' / ')}` : '没写数据类型，请补上')
    if (!/^(0x[0-9a-f]+|\d+)$/i.test(val(r, 'addr') || '')) add('addr_bad', 'error', 'addr', '地址认不出，请补上')
    if (WIDE.includes(t) && !val(r, 'order')) add('order_missing', 'warn', 'order', '字节序原文没写：存成草稿后按表里别的行的字节序，都没写就按网关默认 ABCD 读，请核对手册或改成具体字节序')
    if (key === 'p_total' && val(r, 'unit') === 'W') { add('unit_convert', 'warn', 'unit', '单位 W 换成标准点的 kW，倍率乘 0.001，请确认'); Object.assign(point, { unit: 'kW', scale: point.scale * 0.001 }) }
    if (!key) add('custom', 'info', 'key', `对不上标准点名，按自定义点 ${point.key} 导入（只显示和画曲线）`)
    return { ...r, issues, point }
  })
  rows.forEach((r, i) => {
    if (r.issues.some((y) => y.level === 'skip')) return
    for (const f of FS) { const ws = r.issues.filter((y) => y.field === f && y.level === 'warn').map((y) => y.msg), c = r.cells[f], fl = c?.flag && !(String(c.flag) === 'low_conf' && (['range', 'rw'].includes(f) || ['type', 'fc'].includes(f) && c.src?.length)) ? c.flag : null   // 同后端 _no_confirm
      if (ws.length || fl) { const sig = String([...JSON.stringify([ws, fl, FS.map((g) => val(r, g))])].reduce((h, c) => (h * 31 + c.codePointAt(0)) >>> 0, 7)); if (done[`${i}:${f}`]?.sig !== sig) pending.push({ row: i, field: f, sig }) } }
    errors.push(...r.issues.filter((y) => y.level === 'error'))
  })
  return { status: x.status, rows, issues: [], review: x.review || {}, pending, errors, cards: cardOf(rows, pending) }
}
function reviewPost(x, cells, card) {
  if (x.status !== 'need_review') return err(409, `任务是 ${x.status}，只有等人确认（need_review）的任务能确认`, 'conflict')
  if (card) {
    const s = reviewOf(x), c = s.cards[0]
    if (c?.gsig !== card.gsig) return err(409, '这张卡已变化或已确认过，请刷新', 'conflict')
    cells = card.v === c.read ? s.pending.filter((p) => p.field === 'order' && c.rows.includes(p.row)) : c.rows.map((row) => ({ row, field: 'order', v: card.v }))
  }
  const done = { ...(x.review?.cells || {}) }, k = (c) => `${c.row ?? '*'}:${c.field}`
  for (const c of cells) if ('v' in c) done[k(c)] = { v: c.v }
  const p = reviewOf({ ...x, review: { cells: done } }).pending
  for (const [j, c] of cells.entries()) if (!('v' in c)) { if (!p.some((y) => y.row === c.row && y.field === c.field && y.sig === c.sig)) return err(409, `第 ${j + 1} 格已变化或已不再标黄，请刷新`, 'conflict'); done[k(c)] = { ...done[k(c)], sig: c.sig } }
  x.review = { cells: done }; return ok(reviewOf(x))
}
function draftPost(x, body) {
  if (x.status !== 'need_review') return err(409, `任务是 ${x.status}，只有等人确认（need_review）的任务能确认`, 'conflict')
  const s = reviewOf(x)
  if (s.errors.length) return err(422, `还有必须改的问题：${s.errors.map((e) => `第 ${e.row + 1} 行 ${e.msg}`).join('；')}`, 'validation_failed')
  if (s.pending.length) return err(409, `还有 ${s.pending.length} 个标黄的格没确认`, 'review_incomplete')
  const points = s.rows.filter((r) => r.point).map((r) => r.point)
  const id = addAiDraft(x.model_id, x.variant_id, { polls: [{ fc: 3, start: 0, count: 8, interval_s: 5 }], points, manual: `AI 导入：${x.filename}` }, body?.note || '')
  Object.assign(x, { status: 'saved', profile_id: id, finished_at: iso(Date.now()) }); return ok(brief(x))
}

export function importApi(method, p, q, body, me) {
  if (!p.startsWith('/admin/profile-imports')) return null
  if (!mockFlag('newco.mockAiImport')) return err(404, '点表 AI 导入未开启', 'not_found')
  if (me?.role !== 'platform_admin') return err(403, '点表 AI 导入目前只给平台管理员', 'forbidden')
  if (p === '/admin/profile-imports' && method === 'GET') {
    const rows = all().map(step).filter((x) => (!q.get('model_id') || x.model_id === +q.get('model_id')) && (!q.get('status') || x.status === q.get('status'))).sort((a, b) => b.created_at.localeCompare(a.created_at))
    const size = +(q.get('page_size') || 20), page = +(q.get('page') || 1)
    return ok({ items: rows.slice((page - 1) * size, page * size).map(brief), page, page_size: size, total: rows.length })
  }
  if (p === '/admin/profile-imports') {
    if (q.get('confirm') !== 'true') return err(422, '要先确认「文件内容会发给大模型服务整理」（confirm=true）', 'validation_failed')
    if (!modelInfo(+q.get('model_id'))) return err(404, '型号不存在', 'not_found')
    const x = J(Math.max(...all().map((y) => y.id)) + 1, q.get('filename'), 'uploaded', 0, { model_id: +q.get('model_id'), variant_id: +q.get('variant_id'), size: body?.size || 0, scope: q.get('scope') || null, created_at: iso(Date.now()), auto: true })
    all().push(x); return ok(brief(x), 201)
  }
  const m = p.match(/^\/admin\/profile-imports\/(\d+)(?:\/(cancel|review|draft))?$/), x = m && all().find((y) => y.id === +m[1])
  if (!x) return err(404, '导入任务不存在', 'not_found')
  step(x)
  if (m[2] === 'cancel' && method === 'POST') {
    if (!['uploaded', 'running', 'need_review'].includes(x.status)) return err(409, `任务已是 ${x.status}，不能取消`, 'conflict')
    Object.assign(x, { status: 'cancelled', finished_at: iso(Date.now()) }); return ok(brief(x))
  }
  if ((m[2] === 'review' || m[2] === 'draft') && !x.result) return err(409, 'AI 还没整理完', 'conflict')
  if (m[2] === 'review') return method === 'POST' ? reviewPost(x, body?.cells || [], body?.card) : ok(reviewOf(x))
  if (m[2] === 'draft') return draftPost(x, body)
  return ok(full(x))
}
