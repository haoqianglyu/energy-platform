// 点表 AI 导入的模拟数据（P2-30b；开关 localStorage['newco.mockAiImport'] = '1'，关时 404，同后端）。
// 上传后按墙钟推进：4 秒排队 → 8 秒整理 → 等人核对。文字都是编的，不是任何厂家的说明书。
import { mockFlag, modelInfo, modelVariants } from './mockModels.js'

const ok = (json, status = 200) => ({ status, json }), err = (status, detail, code) => ({ status, json: { detail, code } })
const HOUR = 3600e3, iso = (ms) => new Date(ms).toISOString()
const C = (v, b, conf = 0.95, more = {}) => ({ v, conf, src: b == null ? [] : [{ b, page: 12, line: b + 1 }], ...more })
export const BLOCKS = ['表 4-1 测量数据寄存器（功能码 03H，只读）', '地址 名称 数据类型 单位 倍率', '0x0000 A 相电压 UINT16 V 0.1', '0x0001 A 相电流 UINT16 A 0.01',
  '0x0002 有功功率 INT32 W 1', '0x0004 功率因数 UINT16 0.001', '0x0005 频率 UINT16 Hz 0.01', '0x0006 正向有功电能 UINT32 kWh 0.01', '0x0010 通讯地址 UINT16 读写']
const ROW = (b, name, key, addr, type, unit, scale, more = {}) => ({ cells: { key: C(key, b, 0.8), name: C(name, b), addr: C(addr, b), fc: C('03', 0), type: C(type, b), order: C(null, null, 0),
  scale: C(scale, b), unit: C(unit, b), rw: C('r', 0), range: C(null, null, 0), ...more } })
const result = () => ({ version: 1, model: 'mock', passes: 2, chunks: 1, calls: [], rows: [
  ROW(2, 'A 相电压', 'u_a', '0x0000', 'uint16', 'V', 0.1), ROW(3, 'A 相电流', 'i_a', '0x0001', 'uint16', 'A', 0.01, { scale: C(0.01, 3, 0.5, { alt: 0.001, flag: ['disagree', 'low_conf'] }) }),
  ROW(4, '有功功率', 'p_total', '0x0002', 'int32', 'W', 1), ROW(5, '功率因数', 'pf_total', '0x0004', 'uint16', null, 0.001), ROW(6, '频率', 'freq', '0x0005', 'uint16', 'Hz', 0.01),
  ROW(7, '正向有功电能', 'energy_imp_kwh', '0x0006', 'uint32', 'kWh', 0.01), ROW(8, '通讯地址', null, '0x0010', 'uint16', null, 1, { rw: C('rw', 8) })] })
const T0 = Date.now()
const J = (id, filename, status, ago, more = {}) => ({ id, model_id: 2, variant_id: modelVariants(2)[0].id, filename, mime: 'application/pdf', size: 482113, sha256: '0'.repeat(64), scope: null, status,
  tokens: 0, cost_cny: 0, duration_s: null, error: null, profile_id: null, created_by: 1, created_at: iso(T0 - ago * HOUR), started_at: null, finished_at: null, extracted: null, result: null, review: null, ...more })
const DONE = () => ({ tokens: 18200, cost_cny: 0.06312, duration_s: 96, extracted: { blocks: BLOCKS.map((text, i) => ({ page: 12, line: i + 1, text })) }, result: result() })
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
  const m = p.match(/^\/admin\/profile-imports\/(\d+)(?:\/(cancel))?$/), x = m && all().find((y) => y.id === +m[1])
  if (!x) return err(404, '导入任务不存在', 'not_found')
  step(x)
  if (m[2] === 'cancel' && method === 'POST') {
    if (!['uploaded', 'running', 'need_review'].includes(x.status)) return err(409, `任务已是 ${x.status}，不能取消`, 'conflict')
    Object.assign(x, { status: 'cancelled', finished_at: iso(Date.now()) }); return ok(brief(x))
  }
  return ok(full(x))
}
