// 全局实时状态：overview 每 5 s 拉一次（lib/usePolling：页面隐藏停、出错退避、不叠发；时钟 now 仍每 1 s 走，不发请求），页头（网关状态）、底部 tabbar（告警角标）和总览页共用。
// 站点：登录后拉 /api/stations（只含当前用户可见的站），所选站记在 localStorage['newco.station']，
// 下次进来如果仍可见就用它，否则用后端给的默认站。切站后 overview / 曲线跟着刷新。
import { ref, shallowRef, computed, watch } from 'vue'
import { getOverview, getStations, getBrand, setNotEnabledHandler } from './api/client.js'
import { loadBrand, resetBrand, primeBrand } from './brand.js'
import { user } from './auth.js'
import { stationProducts, pagesOf } from './products.js'
import { NAV, productOk, featureOk } from './nav.js'
import { createPoller } from './lib/usePolling.js'
import { hasPano } from './pano/sites.js'

const STATION_KEY = 'newco.station'
const RECENT_KEY = 'newco.station.recent'
export const overview = shallowRef(null)
export const now = ref(Date.now())
/** { default_station_id, tree, stations } | null */
export const stations = shallowRef(null)
/** 当前所选站 id（数字）；null = 还没确定 / 无可见站 */
export const stationId = ref(null)
// 当前项目开通的产品模块、页面归属、后端开关（P1-12）：菜单、底栏、总览卡片、展示模式都按这个；切项目跟着变
export const products = computed(() => stationProducts(stations.value, stationId.value))
export const productPages = computed(() => pagesOf(stations.value))
export const productEnforced = computed(() => !!stations.value?.product_enforced)
/** 当前项目能不能去某个看板页（按路由名；公共页总是能）：页面里指向别的页的入口（「实时监控」「诊断报告」）用它藏掉，和菜单同一口径 */
export const pageOk = (name) => { const n = NAV.find((x) => x.name === name); return !n || (productOk(n, products.value, productPages.value) && featureOk(n, features.value)) }
// 后端功能开关（P1-16）：/api/stations 顶层 energy_config = ENERGY_CONFIG（用能分析接口关时 404）；缺这个字段按关
// ai_chat（P2-13a）：AI_CHAT 开且是平台管理员时后端才带，只认 === true
// ai_chat_files：问答能不能传附件（默认关；后端还没有这个字段，只有本地假数据会带），只认 === true
// mismatch：DATA_MISMATCH 开时才带，只认 === true（总览「对不上的数」卡）
// pano：当前项目有 3D 厂区（pano/sites.js 按站码列；前端定，不走后端开关）
export const features = computed(() => ({ energy: stations.value?.energy_config === true, aiChat: stations.value?.ai_chat === true, aiChatFiles: stations.value?.ai_chat_files === true, mismatch: stations.value?.mismatch === true,
  pano: hasPano((stations.value?.stations || []).find((s) => s.id === stationId.value)?.code) }))
/** 最近手动选过的站（id，新的在前，最多 5 个；站点选择器 > 8 站时置顶前 3 个） */
export const recentStations = ref(readRecent())
function readRecent() {
  try { const v = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]'); return Array.isArray(v) ? v.filter(Number.isFinite) : [] } catch { return [] }
}
let timer = null
let gen = 0
let life = 0   // 登录周期：stopPolling +1，异步初始化回来发现变了就作废
const OVERVIEW_MS = 5000
// 展示模式没有页头 / 总览，overview 没有消费者：暂停轮询，只留孪生 live（codex-review-v1 第 9 条）
let paused = 0
export function pauseOverview() { paused++ }
export function resumeOverview() { paused = Math.max(0, paused - 1); if (!paused) refreshNow() }

async function fetchOverview() {
  if (paused || stationId.value == null) return
  const my = gen, sid = stationId.value
  const o = await getOverview(sid)   // 失败抛出 → poller 退避
  if (my !== gen) return // 切站期间返回的旧站数据丢掉
  overview.value = o
  // 管理平台改了项目名：总览先拿到新名，项目切换处的列表跟着重拉（最多一分钟一次，名字对不上时不会每 5 秒拉一遍）
  const listed = stations.value?.stations?.find((s) => s.id === sid)
  if (listed && o?.site?.name && o.site.name !== listed.name && Date.now() - renameAt > 60000) { renameAt = Date.now(); refreshStations() }
}
let renameAt = 0
const poller = createPoller(fetchOverview, { interval: OVERVIEW_MS, immediate: false })

async function loadStations() {
  const my = life
  try {
    const s = await getStations()
    if (my !== life) return
    stations.value = s
  } catch (e) {
    console.warn('[stations]', e.message)
    return
  }
  const list = stations.value.stations || []
  const saved = Number(localStorage.getItem(STATION_KEY))
  // 管理平台「打开看板」带 ?station=<id>：有权限就打开这个站并记住；没有权限就照旧
  const want = Number(new URLSearchParams(location.search).get('station'))
  const fromUrl = want ? list.find((s) => s.id === want) : null
  if (fromUrl) localStorage.setItem(STATION_KEY, String(fromUrl.id))
  const pick = fromUrl || list.find((s) => s.id === saved) || list.find((s) => s.id === stations.value.default_station_id) || list[0]
  stationId.value = pick ? pick.id : null
  if (!pick) loadBrand(getBrand)   // 一个项目都看不到：不带 station_id 取（名下还没项目的服务商管理员看自己的牌子）
  // 用完就从地址栏去掉，不然切到别的站再刷新又被拉回来（fable）；大屏页自己同步 station 参数，不动
  if (want && !location.pathname.startsWith('/display')) {
    const u = new URL(location.href); u.searchParams.delete('station')
    history.replaceState(history.state, '', u.pathname + u.search + u.hash)
  }
}

// 接口报 403 product_not_enabled（管理平台改了模块）：只重拉站点列表（不动所选站），菜单 / 底栏 / ProductGate 按新模块走
export async function refreshStations() {
  const my = life
  try { const s = await getStations(); if (my === life && stations.value) stations.value = s } catch (e) { console.warn('[stations]', e.message) }
}
setNotEnabledHandler(refreshStations)

export function selectStation(id) {
  if (id === stationId.value) return
  localStorage.setItem(STATION_KEY, String(id))
  recentStations.value = [id, ...recentStations.value.filter((x) => x !== id)].slice(0, 5)
  localStorage.setItem(RECENT_KEY, JSON.stringify(recentStations.value))
  gen++
  overview.value = null
  stationId.value = id
  refreshNow()
}

// 品牌（P1-18）：按当前项目取，切项目带 station_id 重取（跨两家服务商的账号按所选项目显示）；旧请求后回来不覆盖新的（brand.js loadBrand）
watch(stationId, (sid) => { if (sid != null) loadBrand(getBrand, sid) })

export async function startPolling() {
  if (timer) return
  timer = setInterval(() => { now.value = Date.now() }, 1000)
  primeBrand(user.value?.username)   // 先用这个账号上次的品牌，站点和品牌取回来再换（P1-18，免得贴牌客户每次先闪刻度云）
  const my = life
  if (stationId.value == null) await loadStations()
  if (my !== life || !timer) return   // 等站点列表期间已登出：不再启动（codex / fable 审查）
  poller.start()
  poller.refresh()
}
export function stopPolling() {
  clearInterval(timer)
  timer = null
  poller.stop()
  life++
  gen++
  overview.value = null
  stations.value = null
  stationId.value = null
  resetBrand()
}
export function refreshNow() { now.value = Date.now(); poller.refresh() }
