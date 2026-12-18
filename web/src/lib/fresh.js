// 数据新鲜度（「3 秒前」「12 分钟前」）：看板和管理平台共用的口径。显示组件是 components/kd/Fresh.vue。
// - 年龄按服务器时间算：两个接口客户端把响应的 Date 头交给 noteServerDate，记下「服务器 − 本机」的差，手机时钟不准也不会全屏变红
// - 全站只有一个每秒走的钟（useTick），没人用就停，页面隐藏也停
import { ref, onMounted, onBeforeUnmount } from 'vue'

/** 各档 [变黄, 变红]（秒）；null = 没有这一级。到了阈值还算正常，超过才变 */
export const TIERS = {
  live: [15, 60],            // 实时块：同网关在线 15 s、测点断线下限 60 s
  diag: [180, 600],          // 诊断 60 s 算一次，超过 10 分钟接口就不再返回
  patrol: [5400, 10800],     // AI 巡检每小时一次（间隔更长的站按倍数放宽，见 patrolTier）
  poll: [30, 120],           // 10 s 轮询的计数
  loaded: [300, null],       // 打开时算一次、不自动刷新的块：只提示「这是几分钟前的」
}
export const patrolTier = (hours) => TIERS.patrol.map((s) => s * Math.max(1, Number(hours) || 1))

/** 秒数 → 「N 秒前 / 分钟前 / 小时前 / 天前」 */
export function agoText(s) {
  const n = Math.max(0, Math.round(s))
  if (n < 60) return `${n} 秒前`
  if (n < 3600) return `${Math.floor(n / 60)} 分钟前`
  if (n < 86400) return `${Math.floor(n / 3600)} 小时前`
  return `${Math.floor(n / 86400)} 天前`
}

/** 年龄 → 'ok' | 'late' | 'dead'（和 agoText 同样先取整，显示 15 秒就不会已经变黄） */
export function freshState(s, tier) {
  const [warn, dead] = Array.isArray(tier) ? tier : TIERS[tier]
  const n = Math.round(s)
  return dead != null && n > dead ? 'dead' : warn != null && n > warn ? 'late' : 'ok'
}

// ---------- 服务器时间 ----------
let skew = 0   // 服务器 − 本机（毫秒）
let best = null   // 现在这个差是哪次响应算的：{ rtt, at, d }
const MIN_SKEW = 2000   // Date 头只到秒，再加上网络来回：差不到 2 s 当作没差
const MAX_RTT = 2000    // 来回太久的响应算不准，不用
const KEEP_MS = 600e3   // 来回越短越准：10 分钟内只让同样快或更快的响应来改，慢接口不会把准的改偏
/** sentAt / gotAt = 发请求、收到响应头时的本机时间。没有 Date 头、走了缓存（Age）、来回太久的忽略 */
export function noteServerDate(headers, sentAt, gotAt = Date.now()) {
  const t = Date.parse(headers?.get?.('date') || '')
  if (!Number.isFinite(t) || headers.get('age') || gotAt - sentAt > MAX_RTT || gotAt < sentAt) return
  const rtt = gotAt - sentAt, d = t + 500 - (sentAt + gotAt) / 2
  // 差得比来回能解释的还多：本机时钟刚被校正过，马上改用新的
  const jumped = best && Math.abs(d - best.d) > (rtt + best.rtt) / 2 + MIN_SKEW
  if (best && !jumped && rtt > best.rtt && Math.abs(gotAt - best.at) < KEEP_MS) return
  best = { rtt, at: gotAt, d }
  skew = Math.abs(d) < MIN_SKEW ? 0 : d
}
/** 按服务器时钟的现在（毫秒） */
export const serverNow = () => Date.now() + skew
export function resetServerClock() { skew = 0; best = null }

// ---------- 共用的钟 ----------
const tick = ref(0)
let users = 0, timer = null
const hidden = () => typeof document !== 'undefined' && document.hidden
function sync() {
  const run = users > 0 && !hidden()
  if (run && !timer) { tick.value++; timer = setInterval(() => { tick.value++ }, 1000) }
  if (!run && timer) { clearInterval(timer); timer = null }
}
/** 组件里用：读 tick.value 就会每秒重算；挂载时开、卸载时停 */
export function useTick() {
  onMounted(() => { if (!users++) document.addEventListener('visibilitychange', sync); sync() })
  onBeforeUnmount(() => { if (!--users) document.removeEventListener('visibilitychange', sync); sync() })
  return tick
}
