// P2-05 新建型号按类别的表单族（form_kind）分表单、规格参数按类别的 spec_schema 生成（规划 phase2-model-ai.md 2.2「P2-05」）。
// 开关 CATEGORY_FORMS 只认 /api/admin/me 的 features.category_forms === true（后端关时没有这个键）；类别接口开时才带 form_kind / spec_schema。
// 必填照 newco/category_forms.py 的 model_issues（新建型号时后端只查这两族）：
//   电表 rated.phase ∈ 1P / 3P、rated.ext_ct 是布尔；传感器 rated.range = [下限, 上限]，都是数、下限小于上限。
// 设备（发布第一版点表时要有启用的规格：新建型号自动建默认规格）、温控器（点表要有 5 个标准点，发布时查）新建时后端不多查，只给提示。
// spec_schema 的必填（required）后端不查，前端挡；值是数字样子的存数，其余存字符串，空的不带。和表单族固定字段同名的键不重复出。
export const formsOn = (me) => me?.features?.category_forms === true
export const PHASE = { '1P': '单相', '3P': '三相' }
export const THERMOSTAT_POINTS = [['temp_c', '室温'], ['room_sp_c', '设定温度'], ['on_off', '开关'], ['hvac_mode', '模式'], ['fan_speed', '风速']]
const FIXED = { meter: ['phase', 'ext_ct'], sensor: ['range'] }
export const blankRated = () => ({ phase: '', ext_ct: null, lo: '', hi: '', spec: {} })

/** 这个类别要生成的规格参数字段（去掉表单族固定字段同名的） */
export const specFields = (kind, schema) => (Array.isArray(schema) ? schema : []).filter((s) => !(FIXED[kind] || []).includes(s.key))

const num = (v) => (v === '' || v == null || !Number.isFinite(+v) ? null : +v)
/** 量程的问题（空串 = 没问题；都没填时返回空串，由 missing 报「量程」） */
export function rangeError(f) {
  if (f.lo === '' && f.hi === '') return ''
  const lo = num(f.lo), hi = num(f.hi)
  if (lo == null || hi == null) return '下限、上限都要填数字'
  return lo < hi ? '' : '下限要小于上限'
}

/** 还差什么（并进按钮旁的「还差」，空数组 = 能提交） */
export function missing(kind, f, schema) {
  const m = []
  if (kind === 'meter') {
    if (!PHASE[f.phase]) m.push('相数')
    if (typeof f.ext_ct !== 'boolean') m.push('是否外接互感器')
  } else if (kind === 'sensor' && (rangeError(f) || f.lo === '' || f.hi === '')) m.push('量程')
  for (const s of specFields(kind, schema)) if (s.required && !String(f.spec[s.key] ?? '').trim()) m.push(s.name)
  return m
}

const specVal = (v) => { const t = String(v ?? '').trim(); return /^-?\d+(\.\d+)?$/.test(t) ? +t : t }
/** 请求体的 rated；什么都没有返回 null（请求体不带 rated，和开关关时一样） */
export function ratedBody(kind, f, schema) {
  const r = {}
  for (const s of specFields(kind, schema)) { const v = specVal(f.spec[s.key]); if (v !== '') r[s.key] = v }
  if (kind === 'meter') Object.assign(r, { phase: f.phase, ext_ct: f.ext_ct })
  if (kind === 'sensor') r.range = [num(f.lo), num(f.hi)]
  return Object.keys(r).length ? r : null
}
