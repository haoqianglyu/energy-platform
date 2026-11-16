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
export const hex = (n) => (n == null || n === '' ? '' : '0x' + Number(n).toString(16).toUpperCase().padStart(4, '0'))
