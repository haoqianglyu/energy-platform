// 品牌：平台缺省（刻度云）+ 登录后按 GET /api/brand 覆盖成服务商的牌子（P1-18，规划 3.7）。图形标见 components/BrandLogo.vue。
// - PLATFORM：平台自己的牌子，常量。登录页、favicon / PWA 图标、页脚备案号一直用它（第二期才按网址换，规划 3.7）。
// - brand：响应式，页头 / 侧栏 / 页面标题 / 打印页眉 / 客服行都读它。未登录、取失败 = 平台缺省。
// - 一个账号跨两家服务商时按当前项目取（station_id）：切项目再取一次；先发的请求后回来不覆盖后发的（loadBrand 的序号）。
// 本文件只放状态和纯函数，不引数据层（登录页首屏也会引它）；取数函数由调用方传进来。
import { reactive, watch } from 'vue'

export const PLATFORM = Object.freeze({
  name: '刻度云',
  en: 'KE DU CLOUD',   // 与定稿 logo 上的英文一致（2026-12-08）；只用于对用户可见的文字，标识符 / 站点编码不跟着改
  tagline: '工商业能源设备运维节能平台',
  slogan: '让每一度电都算得清',
})
export const POWERED_BY = `技术支持：${PLATFORM.name}`
const EMPTY_SUPPORT = { name: null, phone: null, email: null, hours: null }
const DEFAULT = () => ({ ...PLATFORM, source: 'default', logo_light_url: null, logo_dark_url: null, icon_url: null, support: { ...EMPTY_SUPPORT }, show_powered_by: false, ready: false })

export const brand = reactive(DEFAULT())

/** 接口结果 → brand。source 不是 agent（平台缺省）或结果不像样 → 整体回到平台缺省（缺省时客服是平台设置里的，见 contactLine）。
 *  ready = 已经按当前账号定下来（取到了、取失败按缺省、或用了上次的缓存）；复位后是 false，客服行等它为 true 才显示，免得先闪平台客服 */
export function applyBrand(b, ready = true) {
  if (!b || b.source !== 'agent' || !b.name) {
    Object.assign(brand, DEFAULT(), b?.source === 'default' && b.support ? { support: { ...EMPTY_SUPPORT, ...b.support } } : {}, { ready })
    return
  }
  Object.assign(brand, DEFAULT(), {
    source: 'agent', name: b.name, en: '', tagline: b.tagline || '', slogan: '',
    logo_light_url: b.logo_light_url || null, logo_dark_url: b.logo_dark_url || null, icon_url: b.icon_url || null,
    support: { ...EMPTY_SUPPORT, ...(b.support || {}) }, show_powered_by: b.show_powered_by !== false, ready,
  })
}

// 上次取到的品牌按登录名存一份（localStorage，只存一个账号的）：下次打开页面先用它，不用等 /api/stations + /api/brand 两个请求回来，
// 贴牌客户刷新时不会先闪一下刻度云。换账号不用别人的；退出登录 / 会话过期清掉。
const CACHE_KEY = 'newco.brand.last'
const ls = () => { try { return globalThis.localStorage || null } catch { return null } }
let cacheUser = null
/** 登录后、取品牌之前调用：记住当前账号，有这个账号上次的品牌就先用上 */
export function primeBrand(username) {
  cacheUser = username || null
  if (!cacheUser) return
  try {
    const c = JSON.parse(ls()?.getItem(CACHE_KEY) || 'null')
    if (c?.u === cacheUser) applyBrand(c.b)
    else ls()?.removeItem(CACHE_KEY)
  } catch { /* 缓存坏了就当没有 */ }
}

let seq = 0
/** 退出登录 / 会话过期：回到平台缺省，正在路上的请求作废，清掉缓存 */
export function resetBrand() {
  seq++; cacheUser = null; applyBrand(null, false)
  try { ls()?.removeItem(CACHE_KEY) } catch { /* 隐私模式 */ }
}
/** 取品牌并覆盖。fetcher(stationId) 返回 /api/brand 的结果；失败 = 平台缺省（ready = false）。只认最后一次调用的结果；取到了就记进缓存 */
export async function loadBrand(fetcher, stationId = null) {
  const my = ++seq
  let b = null
  try { b = await fetcher(stationId) } catch { b = null }
  if (my !== seq) return false
  applyBrand(b, !!b)   // 取失败：显示上按平台缺省，但 ready 保持 false——不知道是谁的客户，客服行不显示（不给贴牌客户看平台客服）
  if (b && cacheUser) try { ls()?.setItem(CACHE_KEY, JSON.stringify({ u: cacheUser, b })) } catch { /* 存不下就算了 */ }
  return true
}

/** 服务商贴牌中（不是平台缺省） */
export const isAgent = (b = brand) => b.source === 'agent'
/** 页面标题里的牌子：「名称 · 副标题」（服务商没填副标题就只有名称） */
export const brandTitle = (b = brand) => (b.tagline ? `${b.name} · ${b.tagline}` : b.name)
/** 是否显示「技术支持：刻度云」：只在服务商贴牌、且没被平台关掉时 */
export const showPoweredBy = (b = brand) => isAgent(b) && !!b.show_powered_by
/** 客服联系方式一行：「称呼 电话 邮箱 · 服务时间」；四项都空 → ''（调用方不显示这一行，保留原文案） */
export function supportText(s) {
  if (!s) return ''
  const main = [s.name, s.phone, s.email].map((x) => (x || '').trim()).filter(Boolean).join(' ')
  const hours = (s.hours || '').trim()
  return [main, hours].filter(Boolean).join(' · ')
}
/** 看板上「续费请联系服务商」后面接的服务商联系方式：只有服务商贴牌时给（平台缺省维持原文案，现有页面不变） */
export const renewContact = (b = brand) => (isAgent(b) ? supportText(b.support) : '')

// 页面标题（看板 / 管理平台）：跳页时写，牌子换了（取到服务商的、切项目、退出复位）再写一次
export const boardTitle = (to) => (to.meta.title ? `${to.meta.title} · ${brand.name}` : brandTitle())
export const adminTitle = (to) => `${to.meta.title ? to.meta.title + ' · ' : ''}${brand.name}管理平台`
export function syncTitle(router, fmt) {
  const set = (to) => { document.title = fmt(to) }
  router.afterEach(set)
  watch(() => [brand.name, brand.tagline], () => set(router.currentRoute.value))
}
