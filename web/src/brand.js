// 品牌：平台缺省（刻度云）+ 登录后按 GET /api/brand 覆盖成经销商的牌子（P1-18，规划 3.7）。图形标见 components/BrandLogo.vue。
// - PLATFORM：平台自己的牌子，常量。登录页、favicon / PWA 图标、页脚备案号一直用它（第二期才按网址换，规划 3.7）。
// - brand：响应式，页头 / 侧栏 / 页面标题 / 打印页眉 / 客服行都读它。未登录、取失败 = 平台缺省。
// - 一个账号跨两家代理商时按当前项目取（station_id）：切项目再取一次；先发的请求后回来不覆盖后发的（loadBrand 的序号）。
// 本文件只放状态和纯函数，不引数据层（登录页首屏也会引它）；取数函数由调用方传进来。
import { reactive } from 'vue'

export const PLATFORM = Object.freeze({
  name: '刻度云',
  en: 'KE DU CLOUD',   // 与定稿 logo 上的英文一致（2026-12-08）；只用于对用户可见的文字，标识符 / 站点编码不跟着改
  tagline: '工商业能源设备运维节能平台',
  slogan: '让每一度电都算得清',
})
export const POWERED_BY = `技术支持：${PLATFORM.name}`
const EMPTY_SUPPORT = { name: null, phone: null, email: null, hours: null }
const DEFAULT = () => ({ ...PLATFORM, source: 'default', logo_light_url: null, logo_dark_url: null, icon_url: null, support: { ...EMPTY_SUPPORT }, show_powered_by: false })

export const brand = reactive(DEFAULT())

/** 接口结果 → brand。source 不是 agent（平台缺省）或结果不像样 → 整体回到平台缺省（缺省时客服是平台设置里的，见 contactLine） */
export function applyBrand(b) {
  if (!b || b.source !== 'agent' || !b.name) return Object.assign(brand, DEFAULT(), b?.source === 'default' && b.support ? { support: { ...EMPTY_SUPPORT, ...b.support } } : {})
  Object.assign(brand, DEFAULT(), {
    source: 'agent', name: b.name, en: '', tagline: b.tagline || '', slogan: '',
    logo_light_url: b.logo_light_url || null, logo_dark_url: b.logo_dark_url || null, icon_url: b.icon_url || null,
    support: { ...EMPTY_SUPPORT, ...(b.support || {}) }, show_powered_by: b.show_powered_by !== false,
  })
}

let seq = 0
/** 退出登录 / 会话过期：回到平台缺省，正在路上的请求作废 */
export function resetBrand() { seq++; applyBrand(null) }
/** 取品牌并覆盖。fetcher(stationId) 返回 /api/brand 的结果；失败 = 平台缺省。只认最后一次调用的结果 */
export async function loadBrand(fetcher, stationId = null) {
  const my = ++seq
  let b = null
  try { b = await fetcher(stationId) } catch { b = null }
  if (my === seq) applyBrand(b)
  return my === seq
}

/** 经销商贴牌中（不是平台缺省） */
export const isAgent = (b = brand) => b.source === 'agent'
/** 页面标题里的牌子：「名称 · 副标题」（经销商没填副标题就只有名称） */
export const brandTitle = (b = brand) => (b.tagline ? `${b.name} · ${b.tagline}` : b.name)
/** 是否显示「技术支持：刻度云」：只在经销商贴牌、且没被平台关掉时 */
export const showPoweredBy = (b = brand) => isAgent(b) && !!b.show_powered_by
/** 客服联系方式一行：「称呼 电话 邮箱 · 服务时间」；四项都空 → ''（调用方不显示这一行，保留原文案） */
export function supportText(s) {
  if (!s) return ''
  const main = [s.name, s.phone, s.email].map((x) => (x || '').trim()).filter(Boolean).join(' ')
  const hours = (s.hours || '').trim()
  return [main, hours].filter(Boolean).join(' · ')
}
/** 看板上「续费请联系服务商」后面接的经销商联系方式：只有经销商贴牌时给（平台缺省维持原文案，现有页面不变） */
export const renewContact = (b = brand) => (isAgent(b) ? supportText(b.support) : '')
