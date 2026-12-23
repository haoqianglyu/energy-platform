// 数字孪生数据：layout 按站加载一次；live 每 2 s 轮询（lib/usePolling：页面隐藏暂停、出错退避、不叠发）。
// 结果用 shallowRef（整包替换），不做深层响应式。
// - 断连 / 超时（codex-review-v1 第 1 条）：记最后一次成功时间，前端自己算数据年龄；超过 STALE_MS 把读数置空、
//   状态置「离线（数据中断）」、管道动画停掉（maskStale）；2D 图另用 held（留着最后一包读数）+ outage（提示条）。页面从隐藏恢复时先按年龄判，不先显示旧状态。
// - layout 失败（第 7 条）：退避重试（2 s → 30 s），error 给页面显示，retry() 立即重试。
import { shallowRef, ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { getTwinLayout, getTwinLive } from '../api/client.js'
import { stationId } from '../store.js'
import { maskStale, holdStale, holdLost, STALE_MS } from './state.js'
import { simStation } from './sim.js'
import { createPoller } from '../lib/usePolling.js'
import { serverNow } from '../lib/fresh.js'

// enabled（ref，可选）：false = 不拉布局、不轮询（展示模式：项目没开通设备运维时不调 /twin/*，P1-12）
export function useTwin(intervalMs = 2000, { enabled = null } = {}) {
  const on = () => !enabled || !!enabled.value
  const layout = shallowRef(null)
  const raw = shallowRef(null)
  const error = ref('')
  const lastOk = ref(0)
  const dataAt = ref(null)   // 最近一次网关上报的时间（服务器时钟，毫秒）；null = 后端没给（1 小时内没有）
  const clock = ref(Date.now())
  let gen = 0, retryT = null, backoff = 2000, clockT = null

  const age = computed(() => (lastOk.value ? clock.value - lastOk.value : null))
  const stale = computed(() => !!raw.value && age.value != null && age.value > STALE_MS)
  const live = computed(() => (stale.value ? maskStale(raw.value, age.value) : raw.value))

  // 数据中断的提示条：前端连不上，或者网关不上报、全站有读数的设备都断了（只断一部分的不出，图上看那几台）。{ s 断了多少秒, at 最后读数的时间（毫秒）, net 是不是前端连不上, none 后端一个上次读数都没给 }
  const outage = computed(() => {
    if (stale.value) return { s: age.value / 1000, at: dataAt.value ?? lastOk.value, net: true }
    // 只看有实测读数的设备：没绑压力的总管也会带一条「供气量」估算值，不能算进来。没绑运行点的泵、冷机后端一直给 NO_POINT，看它的实测读数是不是都没了
    const g = raw.value?.gateway, metered = Object.values(raw.value?.devices || {}).filter((d) => d.values?.some((v) => v.kind === 'measured'))
    if (raw.value?.status === 'pending' || g?.online !== false || !metered.length || !metered.every((d) => d.state === 'OFFLINE' || d.values.every((v) => v.kind !== 'measured' || v.value == null))) return null
    return { s: g.age_s ?? null, at: dataAt.value, net: false, none: !metered.some((d) => d.values.some((v) => v.last?.value != null)) }   // 断了 1 小时以上后端不给 age_s：照样出提示条，写「超过 1 小时」
  })

  // 2D 图用：整站断数时留着最后读数（整图变淡），不清空
  const held = computed(() => (stale.value ? holdStale(raw.value, age.value) : outage.value ? holdLost(raw.value) : raw.value))

  async function loadLayout(sid) {
    const my = ++gen
    clearTimeout(retryT)
    raw.value = null
    lastOk.value = 0
    dataAt.value = null
    error.value = ''
    if (sid == null || !on()) { layout.value = null; return }
    // 先用本地缓存的布局立即画出来（布局很少变），后台再拉最新的；拉失败时继续用缓存，不显示「加载失败」
    const key = `twin-layout:${sid}`
    let cached = null
    try { cached = JSON.parse(localStorage.getItem(key) || 'null') } catch { cached = null }
    // 读的时候也去掉按人字段：升级前写进去的缓存还带着上一个人的提示 / 编辑链接（#140 Codex 第 1 轮必须修 3）
    if (cached && typeof cached === 'object') cached = { ...cached, can_edit: false, layout_warning: null }
    layout.value = cached
    if (cached) { simStation.value = !!cached.simulated; poller.refresh() }
    try {
      const l = await getTwinLayout(sid)
      if (my !== gen) return
      layout.value = l
      simStation.value = !!l.simulated
      // 按人给的字段（编辑链接、问题提示）不进本地缓存：缓存只按站分，换了账号先画缓存时不该带上一个人的（PR-9a 自审建议 2）
      try { localStorage.setItem(key, JSON.stringify({ ...l, can_edit: false, layout_warning: null })) } catch { /* 存储满了就不缓存 */ }
      backoff = 2000
      poller.refresh()
    } catch (e) {
      if (my !== gen) return
      if (!cached) error.value = e.message || '加载失败'
      retryT = setTimeout(() => loadLayout(stationId.value), backoff)
      backoff = Math.min(backoff * 2, 30000)
    }
  }
  async function tick() {
    clock.value = Date.now()
    if (stationId.value == null || !layout.value || !on()) return
    const my = gen
    try {
      const l = await getTwinLive(stationId.value)
      if (my === gen) { raw.value = l; lastOk.value = Date.now(); clock.value = lastOk.value; error.value = ''; dataAt.value = l.gateway?.age_s == null ? null : serverNow() - l.gateway.age_s * 1000 }
    } catch (e) {
      if (my === gen) error.value = e.message || '连接中断'
      throw e   // 交给 poller 退避
    }
  }
  const poller = createPoller(tick, { interval: intervalMs, immediate: false, onError() {} })
  const retry = () => { backoff = 2000; layout.value ? poller.refresh() : loadLayout(stationId.value) }
  // 数据年龄（stale 判定）靠 clock：每秒走一次，不发请求；回前台先按年龄判（poller 自己会立即刷新）
  const onVis = () => { clock.value = Date.now() }
  watch([stationId, on], ([sid]) => loadLayout(sid))
  onMounted(() => {
    poller.start()   // 先启动，loadLayout 缓存命中时的 refresh 才生效
    loadLayout(stationId.value)
    clockT = setInterval(() => { clock.value = Date.now() }, 1000)
    document.addEventListener('visibilitychange', onVis)
  })
  onBeforeUnmount(() => {
    poller.stop()
    clearInterval(clockT)
    clearTimeout(retryT)
    gen++
    document.removeEventListener('visibilitychange', onVis)
  })
  return { layout, live, held, outage, error, stale, age, dataAt, retry }
}

export function webglAvailable() {
  try {
    const c = document.createElement('canvas')
    const ok = !!(window.WebGLRenderingContext && (c.getContext('webgl2') || c.getContext('webgl')))
    return ok
  } catch { return false }
}
