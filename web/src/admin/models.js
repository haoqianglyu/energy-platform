// 型号库页面共用的文案、状态色和品牌查重（纯函数）。状态色走 admin.css 的 data-ac（success / warning / none / destructive）。
export const MODEL_STATUS = { draft: '草稿', active: '启用', retired: '停产' }
export const MODEL_TONE = { draft: 'warning', active: 'success', retired: 'none' }
export const PROFILE_STATUS = { draft: '草稿', published: '已发布', retired: '已停用' }
export const PROFILE_TONE = { draft: 'warning', published: 'success', retired: 'none' }
export const ON_TONE = { active: 'success', disabled: 'none' }
export const VERIFY = { manual: '按手册', capture: '抓包核对', field: '现场核对' }
export const ROLE = { asset: '被测设备', acq: '采集设备', gateway: '网关' }
export const TRANSPORT = { modbus: 'Modbus', lorawan: 'LoRaWAN', miot: '米家 MIoT' }
export const SEVERITY = { critical: ['严重', 'destructive'], major: ['重要', 'warning'], minor: ['一般', 'info'], info: ['提示', 'none'] }

/** 同后端 _norm：全半角归一、忽略大小写、去掉空格 / 连字符 / 下划线 / 点 / 括号 */
export const normBrand = (s) => (s || '').normalize('NFKC').toLowerCase().replace(/[\s\-_.·()（）]+/g, '')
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
