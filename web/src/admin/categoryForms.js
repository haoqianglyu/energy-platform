// P2-04a 按类别的表单族（form_kind）分添加设备表单（规划 phase2-model-ai.md 2.2「P2-04a」，原规划 4.2 条目 4）。
// 开关 CATEGORY_FORMS 只认 /api/admin/me 的 features.category_forms === true（后端关时没有这个键）。规则照 newco/category_forms.py：
// 电表配入要接线方式 wiring（和型号 rated.phase 对得上），型号外接互感器（rated.ext_ct = true）时要互感器变比 ct_ratio，明确不外接（false）的不收；
// 带协议设备的区域 area_id 选填。P2-04b：温控器要房间 area_id；传感器要接入方式 access（两种 LoRa 待接入线，后端先拒），
// 直连 485 要接网关、接在采集模块通道上的不接网关，测的是哪台设备 measures_device_id / 哪个区域 area_id 至少一个。
export const formsOn = (me) => me?.features?.category_forms === true
export const ACCESS = { rs485: '直连 485（接网关总线）', ai_channel: '接在采集模块的通道上', lora_direct: 'LoRa 直连', lora_node: '挂在 LoRa 节点下' }
export const ACCESS_PENDING = []   // 待接入线的接入方式（置灰）；两种 LoRa 12/18 放开（同 newco/category_forms.py）
/** 不接网关的接入方式：通道在采集模块 / LoRa 节点的测点上指过来（同 newco/category_forms.py VIA_GATEWAY 之外的） */
export const NO_GATEWAY = ['ai_channel', 'lora_node']
export const WIRING = { '1P2W': '单相两线', '3P3W': '三相三线', '3P4W': '三相四线' }
const BY_PHASE = { '1P': ['1P2W'], '3P': ['3P3W', '3P4W'] }
/** 接线方式的选项：型号填了相数只给对得上的，没填（老型号）三种都给 */
export const wiringOptions = (rated) => BY_PHASE[rated?.phase] || Object.keys(WIRING)
export const blankFormFields = () => ({ wiring: '', ct_ratio: '', area_id: '', access: '', measures_device_id: '' })
const has = (v) => v !== '' && v != null

/** 变比的问题（空串 = 没问题）；extCt = 型号的 rated.ext_ct */
export function ctError(v, extCt) {
  if (v === '' || v == null) return extCt === true ? '外接互感器的电表要填变比' : ''
  return Number.isFinite(+v) && +v > 0 && +v <= 100000 ? '' : '变比要大于 0、不超过 100000'
}

/** 表单族多填的字段还缺什么（并进对话框的「还差」） */
export function formMissing(kind, f, rated) {
  if (kind === 'thermostat') return has(f.area_id) ? [] : ['房间']
  if (kind === 'sensor') return [...(ACCESS[f.access] && !ACCESS_PENDING.includes(f.access) ? [] : ['接入方式']), ...(has(f.measures_device_id) || has(f.area_id) ? [] : ['测的是哪台设备或区域'])]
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
  } else if (kind === 'sensor') {
    b.access = f.access; if (has(f.measures_device_id)) b.measures_device_id = +f.measures_device_id
  }
  if (['device', 'thermostat', 'sensor'].includes(kind) && has(f.area_id)) b.area_id = +f.area_id
  return Object.keys(b).length ? b : null
}

// ---- 温控器「一次加一层楼」（P2-04b）：前端按房号范围逐台调配入接口，不加批量接口 ----
// 规则：房号 = 起止之间的整数，按起始房号的位数补零（0801 → 0802）；每间的房间区域 = 所选楼层下名称恰好是这个房号的下级区域；
// 位号 = 位号前缀-房号（rt → rt-301），名称 = 房号 + 空格 + 名称（301 房间温控器）；Modbus 从站地址从填的地址起逐间加 1。
export const BATCH_MAX = 50
const CODE_RE = /^[a-z0-9][a-z0-9_-]{0,31}$/   // 同后端 api_admin_devcfg.Code
/** → { rows: [{ room, code, name, area_id, unit_id }], errs: [问题] }；unit = 起始从站地址（null = 这条总线没有从站地址） */
export function floorPlan({ from, to, floor, areas = [], code, name, unit = null }) {
  const a = String(from ?? '').trim(), b = String(to ?? '').trim()
  if (!/^\d{1,6}$/.test(a) || !/^\d{1,6}$/.test(b)) return { rows: [], errs: ['房号范围（整数）'] }
  const n = +b - +a + 1
  if (n < 1) return { rows: [], errs: ['房号范围（起始不能大于结束）'] }
  if (n > BATCH_MAX) return { rows: [], errs: [`房号范围（一次最多 ${BATCH_MAX} 间，现在 ${n} 间）`] }
  if (!has(floor)) return { rows: [], errs: ['楼层'] }
  const rows = Array.from({ length: n }, (_, i) => {
    const room = String(+a + i).padStart(a.length, '0')
    return { room, code: `${code}-${room}`, name: `${room} ${name}`.slice(0, 60), area_id: areas.find((x) => x.parent_id === +floor && x.name.trim() === room)?.id ?? null, unit_id: unit == null ? null : +unit + i }
  })
  const errs = [], nope = rows.filter((r) => r.area_id == null).map((r) => r.room)
  if (nope.length) errs.push(`房间区域（楼层下没有 ${nope.slice(0, 5).join('、')}${nope.length > 5 ? ` 等 ${nope.length} 间` : ''}）`)
  if (unit != null && rows.at(-1).unit_id > 247) errs.push(`从站地址（顺延到 ${rows.at(-1).unit_id}，超过 247）`)
  if (code && !rows.every((r) => CODE_RE.test(r.code))) errs.push('位号前缀（小写字母数字，加房号后不超过 32 位）')
  return { rows, errs }
}
