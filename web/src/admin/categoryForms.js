// P2-04a 按类别的表单族（form_kind）分添加设备表单（规划 phase2-model-ai.md 2.2「P2-04a」，原规划 4.2 条目 4）。
// 开关 CATEGORY_FORMS 只认 /api/admin/me 的 features.category_forms === true（后端关时没有这个键）。规则照 newco/category_forms.py：
// 电表配入要接线方式 wiring（和型号 rated.phase 对得上），型号外接互感器（rated.ext_ct = true）时要互感器变比 ct_ratio，明确不外接（false）的不收；
// 带协议设备的区域 area_id 选填。温控器、传感器两套在 P2-04b。
export const formsOn = (me) => me?.features?.category_forms === true
export const KINDS_04A = ['meter', 'device']   // 这一版做了表单的表单族；gateway 不多填，thermostat / sensor 等 P2-04b
export const KIND_NAME = { thermostat: '温控器', sensor: '传感器' }
export const WIRING = { '1P2W': '单相两线', '3P3W': '三相三线', '3P4W': '三相四线' }
const BY_PHASE = { '1P': ['1P2W'], '3P': ['3P3W', '3P4W'] }
/** 接线方式的选项：型号填了相数只给对得上的，没填（老型号）三种都给 */
export const wiringOptions = (rated) => BY_PHASE[rated?.phase] || Object.keys(WIRING)
export const blankFormFields = () => ({ wiring: '', ct_ratio: '', area_id: '' })

/** 变比的问题（空串 = 没问题）；extCt = 型号的 rated.ext_ct */
export function ctError(v, extCt) {
  if (v === '' || v == null) return extCt === true ? '外接互感器的电表要填变比' : ''
  return Number.isFinite(+v) && +v > 0 && +v <= 100000 ? '' : '变比要大于 0、不超过 100000'
}

/** 表单族多填的字段还缺什么（并进对话框的「还差」） */
export function formMissing(kind, f, rated) {
  if (KIND_NAME[kind]) return [`${KIND_NAME[kind]}专用表单（下一版提供）`]
  if (kind !== 'meter') return []
  const m = []
  if (!wiringOptions(rated).includes(f.wiring)) m.push('接线方式')
  if (rated?.ext_ct !== false && ctError(f.ct_ratio, rated?.ext_ct)) m.push('互感器变比')
  return m
}

/** 配入请求体里的 form；没有要带的返回 null（请求体不带 form，和以前一样） */
export function formBody(kind, f, rated) {
  const b = {}
  if (kind === 'meter') {
    b.wiring = f.wiring
    if (rated?.ext_ct !== false && f.ct_ratio !== '' && f.ct_ratio != null) b.ct_ratio = +f.ct_ratio
  } else if (kind === 'device' && f.area_id !== '' && f.area_id != null) b.area_id = +f.area_id
  return Object.keys(b).length ? b : null
}
