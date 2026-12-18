// 型号库页面共用的文案、状态色和品牌查重（纯函数）。状态色走 admin.css 的 data-ac（success / warning / none / destructive）。
import { DIALOG_TOUCH } from './devcfg.js'

export const MODEL_STATUS = { draft: '草稿', active: '启用', retired: '停产' }
export const MODEL_TONE = { draft: 'warning', active: 'success', retired: 'none' }
export const PROFILE_STATUS = { draft: '草稿', published: '已发布', retired: '已停用' }
export const PROFILE_TONE = { draft: 'warning', published: 'success', retired: 'none' }
export const ON_TONE = { active: 'success', disabled: 'none' }
export const VERIFY = { manual: '按手册', capture: '抓包核对', field: '现场核对' }
export const ROLE = { asset: '被测设备', acq: '采集设备', gateway: '网关' }
export const TRANSPORT = { modbus: 'Modbus', lorawan: 'LoRaWAN', miot: '米家 MIoT' }

/** 同后端 _norm：全半角归一、忽略大小写、去掉空格 / 连字符 / 下划线 / 点 / 括号 */
export const normBrand = (s) => (s || '').normalize('NFKC').toLowerCase().replace(/[\s\-_.·()（）]+/g, '')
// ---------- 服务商自己的型号和品牌（P2-06b / P2-07，开关 AGENT_MODELS）----------
/** 开关只认 /api/admin/me 的 features.agent_models === true。开时列表 / 详情每项多 visibility、mine、owner_id、owner_name（只给平台） */
export const agentModelsOn = (me) => me?.features?.agent_models === true
/** 服务商管理员能建、改自己的（平台管理员走 can('models', 'rw')，不算在这里） */
export const ownModels = (me) => agentModelsOn(me) && me?.caps?.models_own?.access === 'rw' && me?.caps?.models?.access !== 'rw'
/** 服务商能在哪些类别下建型号：类别接口带 model_scope 时只列 agent 的；没带（开关 CATEGORY_FORMS 关）就都列，不能建的后端会说明 */
export const ownCat = (c) => c.model_scope == null || c.model_scope === 'agent'
/** 新建（b 为空）/ 编辑品牌 b 时和谁比重名，同后端：公共的和所有公共的比，私有的和启用的公共的、同一家的比 */
export const dupScope = (brands, b, platform) => {
  const priv = b ? b.visibility === 'private' : !platform
  return (brands || []).filter((x) => (x.visibility !== 'private' ? !priv || x.status === 'active' : priv && (!b || x.owner_id === b.owner_id)))
}
/** 型号 m（新建时传 null）能挂品牌 b 吗：公共型号只能挂公共品牌，私有型号还能挂同一家的。和后端同一规则，选了不能挂的会 403 */
export const brandFits = (b, m, platform) => b.visibility !== 'private' || (m ? m.visibility === 'private' && b.owner_id === m.owner_id : !platform)
/** 手机上对话框里的输入框、按钮不小于 40px（P2-07，只在服务商能写时加） */
export const TOUCH = `${DIALOG_TOUCH} max-md:[&_input]:h-10 max-md:[&_button]:h-10 max-md:[&_button]:min-w-10`

/** 名称 / 别名和已加载的品牌撞上 → 一句提示（空串 = 没撞）。exceptId = 正在编辑的那个品牌 */
export function brandDupHint(brands, names, exceptId = null) {
  for (const n of names) {
    const k = normBrand(n)
    if (!k) continue
    for (const b of brands || []) {
      if (b.id === exceptId) continue
      if (normBrand(b.name) === k) return `与已有品牌「${b.name}」重复`
      const a = (b.aliases || []).find((x) => normBrand(x) === k)
      if (a) return `与已有品牌「${b.name}」（别名 ${a}）重复`
      if (normBrand(b.code) === k) return `与已有品牌「${b.name}」（编码 ${b.code}）重复`
    }
  }
  return ''
}
/** 422 / 发布失败的 detail（「点表校验不通过：a；b」或数组）→ 问题清单 */
export const splitProblems = (d) => (Array.isArray(d) ? d.map(String) : String(d || '').replace(/^点表校验不通过[:：]\s*/, '').split(/[；;]\s*/).filter(Boolean))
// 没发布过就停用的草稿 = 作废
export const profileStatus = (p) => (p.status === 'retired' && !p.published_at ? '已作废' : PROFILE_STATUS[p.status])
export const hex = (n) => (n == null || n === '' ? '' : '0x' + Number(n).toString(16).toUpperCase().padStart(4, '0'))

// 草稿内容的形状检查：后端不论校验过没过都保存草稿，详情页要能显示「格式有误」而不是 .map / .join / 字符串化报错
// （JSON 里可能出现 {"toString": null} 这种对象，模板里拼字符串、查字典、Number() 都会抛，所以叶子字段一律要求是原始值）
const isObj = (x) => x != null && typeof x === 'object' && !Array.isArray(x)
const isPrim = (x) => x == null || ['string', 'number', 'boolean'].includes(typeof x)
const isPair = (x) => Array.isArray(x) && x.length === 2 && x.every((v) => typeof v === 'number')
const show = (x) => { try { return typeof x === 'string' ? x : JSON.stringify(x) ?? '?' } catch { return '?' } }
const NESTED = { range: 1, convert: 1, bounds: 1 }
function leaves(o, where, out) {
  for (const [k, v] of Object.entries(o)) if (!NESTED[k] && !isPrim(v)) out.push(`${where} 的 ${k} 要是文字或数字`)
}
export function contentProblems(c) {
  if (!isObj(c)) return ['点表内容要是一个 JSON 对象']
  const out = []
  for (const k of ['transport', 'decoder']) if (!isPrim(c[k])) out.push(`${k} 要是文字`)
  if (c.byte_order != null && !(typeof c.byte_order === 'string' || (isObj(c.byte_order) && Object.values(c.byte_order).every(isPrim)))) out.push('byte_order 格式不对')
  if (c.polls != null && !Array.isArray(c.polls)) out.push('polls 要是数组')
  else (c.polls || []).forEach((p, i) => { if (!isObj(p)) out.push(`polls[${i}] 要是对象`); else leaves(p, `polls[${i}]`, out) })
  if (c.points != null && !Array.isArray(c.points)) out.push('points 要是数组')
  else (c.points || []).forEach((p, i) => {
    if (!isObj(p)) return out.push(`points[${i}] 要是对象`)
    const w = `points[${i}]（${show(p.key)}）`
    leaves(p, w, out)
    if (p.range != null && !isPair(p.range)) out.push(`${w}的 range 要是 [下限, 上限]`)
    if (p.convert != null && (!isObj(p.convert) || !isPrim(p.convert.kind) || (p.convert.in != null && !isPair(p.convert.in)) || (p.convert.out != null && !isPair(p.convert.out)))) out.push(`${w}的 convert 格式不对`)
  })
  if (c.alarms != null && !Array.isArray(c.alarms)) out.push('alarms 要是数组')
  else (c.alarms || []).forEach((a, i) => {
    if (!isObj(a)) return out.push(`alarms[${i}] 要是对象`)
    const w = `alarms[${i}]（${show(a.code)}）`
    leaves(a, w, out)
    if (a.bounds != null && !isPair(a.bounds)) out.push(`${w}的 bounds 要是 [下限, 上限]`)
  })
  return out
}

/** 3D 图元模板下拉（P1-05）：tpls = GET /api/admin/models/twin-templates 的 items；current = 型号当前值。
 *  设备模板在前、部件（type=part）一组在后；当前值不在清单里（上线前手敲的）时单列一项「清单外，请改选」，不改它照样能保存。
 *  tpls = null（清单还没返回或加载失败）：不知道清单，不判「清单外」，只原样列出当前值。 */
export function twinOptions(tpls, current = '') {
  if (tpls == null) return current ? [{ value: current, label: current, group: '当前值' }] : []
  const opts = tpls.map((t) => ({ value: t.name, label: t.label, hint: t.name, group: t.type === 'part' ? '部件' : '设备' }))
  if (current && !opts.some((o) => o.value === current)) opts.unshift({ value: current, label: `${current}（清单外，请改选）`, group: '当前值' })
  return opts
}

// ---------- 规格（P2-01b / P2-02，开关 MODEL_SPEC）----------
// 现有型号当「系列」，规格是系列下的一个具体型号（后缀、完整型号、额定参数、默认用法）。每个系列有一条默认规格（后缀空，跟随系列）。
/** 开关只认 /api/admin/me 的 features.model_spec === true；键缺失、false 都当关（关时三处页面和以前一样） */
export const specOn = (me) => me?.features?.model_spec === true
export const SPEC_STATUS = { active: '启用', retired: '停用' }
export const SPEC_MAX_BATCH = 200
/** 额定参数 → 一行字：rated_kw 37 · fad_m3min 6.2（空 = ''） */
export const ratedText = (r) => Object.entries(r && typeof r === 'object' ? r : {}).map(([k, v]) => `${k} ${typeof v === 'object' ? JSON.stringify(v) : v}`).join(' · ')
/** 额定参数 → [{ key, name, text }]：中文名和单位取类别的 spec_schema（没配的用键名） */
export const ratedVal = (v, unit = '') => (v == null ? '—' : `${typeof v === 'object' ? JSON.stringify(v) : v}${unit ? ` ${unit}` : ''}`)
// 不在 spec_schema 里的常用键：[中文名, 单位]（诊断、实时页读的那几个也在这里，类别没配 spec_schema 时照样显示中文）
const RATED_NAMES = { phase: ['相数'], ext_ct: ['外接互感器'], ct_ratio: ['互感器变比'], wiring: ['接线方式'], access: ['接入方式'], range: ['量程'], role: ['主机 / 备用'],
  drive: ['驱动方式'], rated_kw: ['额定功率', 'kW'], fad_m3min: ['额定排气量', 'm³/min'], rated_mpa: ['额定排气压力', 'MPa'], tank_l: ['储气罐容积', 'L'],
  load_mpa: ['加载压力', 'MPa'], unload_mpa: ['卸载压力', 'MPa'], target_mpa: ['目标压力', 'MPa'], min_speed: ['最低转速', '%'] }
// 取值的中文（spec_schema 的 choice 选项优先）：同 newco/device_spec.py DRIVES
const VALUE_NAMES = { drive: { fixed: '定频', vsd: '变频', start_stop: '启停式' }, ext_ct: { true: '是', false: '否' }, phase: { '1P': '单相', '3P': '三相' } }
export const SITE_RATED = ['role', 'wiring', 'ct_ratio', 'access']   // 现场的，不随型号变（同 newco/device_spec.py SITE_KEYS）
export const ratedName = (k, schema) => {
  const f = (schema || []).find((x) => x.key === k), d = Object.hasOwn(RATED_NAMES, k) ? RATED_NAMES[k] : []
  return { name: f?.name || d[0] || k, unit: f ? f.unit || '' : d[1] || '', options: f?.options || null }
}
const valueName = (k, v, n) => n.options?.find((o) => o.value === v)?.label ?? (Object.hasOwn(VALUE_NAMES, k) ? VALUE_NAMES[k][String(v)] : undefined)
export const ratedRows = (r, schema) => Object.entries(r && typeof r === 'object' ? r : {}).map(([key, v]) => {
  const n = ratedName(key, schema), named = valueName(key, v, n)
  return { key, name: n.name, text: named ?? ratedVal(v, n.unit) }
})
/** 额定参数一行字：「额定功率 37 kW · 驱动方式 定频」（规格页、台账用；编辑框里照旧是键名） */
export const ratedPretty = (r, schema) => ratedRows(r, schema).map((x) => `${x.name} ${x.text}`).join(' · ')
/** 额定参数编辑框：每行「键 = 值」 */
const ratedLine = (k, v) => `${k} = ${typeof v === 'object' ? JSON.stringify(v) : v}`
export const ratedLines = (r) => Object.entries(r && typeof r === 'object' ? r : {}).map(([k, v]) => ratedLine(k, v)).join('\n')
// 数字按数字存（有前导零的如 0402 当文字，免得变成 402）；{…} / […] 按 JSON 解析（解析不了当文字）
const cellVal = (s) => {
  if (/^-?(0|[1-9]\d*)(\.\d+)?$/.test(s)) return Number(s)
  if (s === 'true' || s === 'false' || s === 'null') return JSON.parse(s)
  if (/^[[{]/.test(s)) { try { return JSON.parse(s) } catch { /* 当文字 */ } }
  return s
}
/** 「键 = 值」逐行解析（也认「键: 值」「键：值」）。数字按数字存。返回 { o } 或 { e: 第几行哪里不对 }。
 *  orig = 编辑前的额定参数：和原来那一行一字不差的（没改过的行）用原值，保住类型（true / null / 字符串 "37" 等），只解析改过的行 */
export function parseRated(text, orig = null) {
  const same = new Map(Object.entries(orig && typeof orig === 'object' ? orig : {}).map(([k, v]) => [ratedLine(k, v), [k, v]]))
  const o = {}
  const lines = String(text || '').split(/\r?\n/)
  for (let i = 0; i < lines.length; i++) {
    const t = lines[i].trim()
    if (!t) continue
    const m = t.match(/^([^=:：]+?)\s*[=:：]\s*(.*)$/)
    if (!m || !m[1].trim()) return { e: `第 ${i + 1} 行要写成「键 = 值」，如 rated_kw = 37` }
    if (m[2] === '') return { e: `第 ${i + 1} 行（${m[1]}）没有值` }
    if (Object.hasOwn(o, m[1])) return { e: `第 ${i + 1} 行：${m[1]} 重复` }
    const kept = same.get(t)
    o[m[1]] = kept && kept[0] === m[1] ? kept[1] : cellVal(m[2].trim())
  }
  return { o }
}
/** 同后端查重的归一：忽略大小写、空白、- 和 _ */
export const specKey = (s) => String(s || '').toLowerCase().replace(/[\s_-]+/g, '')
/** 规格接口的报错原话（中文，带型号号）直接给人看，不走 errText 按关键词的翻译（型号里带 50、code 会被误翻） */
export const specErrText = (e) => (e?.status === 403 ? '没有权限执行此操作' : typeof e?.detail === 'string' ? e.detail : e?.message || '请求失败')
/** 不填完整型号时后端用的：系列型号号 + 后缀（后缀里的连续空白并成一个） */
export const specModelNo = (seriesNo, suffix) => (seriesNo || '') + String(suffix || '').trim().split(/\s+/).filter(Boolean).join(' ')
const HEAD = { 后缀: 'suffix', suffix: 'suffix', 完整型号: 'model_no', 型号: 'model_no', model_no: 'model_no', 排序: 'sort', sort: 'sort', 用法: 'variant', variant: 'variant' }
/** 粘贴的规格表 → 批量接口的行。第一行是表头：后缀（必有）、完整型号、排序、用法（填用法编码），其余列都当额定参数（列名 = 键）。
 *  列用制表符分（从 Excel 复制）；整张表没有制表符时按逗号分。variants = 系列的点表用法 [{id, code, name, status}]（停用的不认）。
 *  existing = 系列已有的规格、seriesNo = 系列型号号：本地先查后缀 / 完整型号和已有的、和本批别的行重复（同后端的归一：忽略大小写、空白、-、_），
 *  长度、排序上限也按后端先拦，免得后端在请求体校验阶段整批 422、落不到具体哪一行。
 *  返回 { items: [{suffix, model_no?, rated, sort?, variant_id?}], rows: [{row, cells, errors}], keys: 额定参数列, error: 整表的问题 } */
export function parseSpecTable(text, variants = [], existing = [], seriesNo = '') {
  const lines = String(text || '').split(/\r?\n/).map((l) => l.replace(/\s+$/, '')).filter((l) => l.trim())
  if (!lines.length) return { items: [], rows: [], keys: [], error: '' }
  const sep = lines.some((l) => l.includes('\t')) ? '\t' : /[,，]/
  const split = (l) => l.split(sep).map((c) => c.trim())
  const head = split(lines[0]).map((h) => HEAD[h] || HEAD[h.toLowerCase()] || h)
  if (!head.includes('suffix')) return { items: [], rows: [], keys: [], error: '第一行要是表头，至少有「后缀」一列' }
  const dup = head.find((h, i) => h && head.indexOf(h) !== i)
  if (dup) return { items: [], rows: [], keys: [], error: `表头「${dup}」重复` }
  if (head.some((h) => !h)) return { items: [], rows: [], keys: [], error: '表头有空列名' }
  const body = lines.slice(1)
  if (!body.length) return { items: [], rows: [], keys: [], error: '表头下面还没有数据行' }
  if (body.length > SPEC_MAX_BATCH) return { items: [], rows: [], keys: [], error: `一次最多 ${SPEC_MAX_BATCH} 行，现在 ${body.length} 行，请分批粘贴` }
  const keys = head.filter((h) => !['suffix', 'model_no', 'sort', 'variant'].includes(h))
  const items = [], rows = [], seen = { suffix: new Map(), no: new Map() }
  body.forEach((l, i) => {
    const cells = split(l), x = { rated: {} }, errors = []
    head.forEach((h, j) => {
      const v = cells[j] ?? ''
      if (h === 'suffix') x.suffix = v
      else if (h === 'model_no') { if (v) x.model_no = v }
      else if (h === 'sort') { if (v !== '') { if (/^\d+$/.test(v) && +v <= 100000) x.sort = +v; else errors.push(`排序「${v}」要是 0–100000 的整数`) } }
      else if (h === 'variant') {
        if (v) { const hit = variants.find((y) => (y.code === v || y.name === v) && y.status !== 'retired'); if (hit) x.variant_id = hit.id; else errors.push(`没有用法「${v}」（或已停用）`) }
      } else if (v !== '') x.rated[h] = cellVal(v)
    })
    if (cells.length > head.length) errors.push(`比表头多 ${cells.length - head.length} 列`)
    if (!x.suffix) errors.push('后缀没填')
    else if (x.suffix.length > 40) errors.push('后缀最多 40 个字')
    else if (!specKey(x.suffix)) errors.push('后缀不能只有空白和 -、_')
    if (x.model_no && x.model_no.length > 80) errors.push('完整型号最多 80 个字')
    if (x.suffix) {
      const sk = specKey(x.suffix), nk = specKey(x.model_no || specModelNo(seriesNo, x.suffix))
      const hit = existing.find((y) => y.suffix && specKey(y.suffix) === sk)
      if (hit) errors.push(`本系列已有后缀 ${hit.suffix}`)
      else if (seen.suffix.has(sk)) errors.push(`后缀和第 ${seen.suffix.get(sk)} 行重复`)
      const nhit = existing.find((y) => specKey(y.model_no) === nk)
      if (nhit) errors.push(`完整型号和已有的 ${nhit.model_no} 重复`)
      else if (seen.no.has(nk)) errors.push(`完整型号和第 ${seen.no.get(nk)} 行重复`)
      if (!seen.suffix.has(sk)) seen.suffix.set(sk, i + 1)
      if (!seen.no.has(nk)) seen.no.set(nk, i + 1)
    }
    items.push(x); rows.push({ row: i + 1, cells, errors })
  })
  return { items, rows, keys, error: '' }
}
