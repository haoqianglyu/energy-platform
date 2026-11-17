// 公共轮询：看板各页共用（总览 overview、孪生 live、趋势曲线、实时监控、告警页）。
// - 页面隐藏（visibilitychange）全停，不发请求；回到前台立即刷新一次，再按间隔继续
// - 不叠发：用 setTimeout 链，上一次 fn 返回（或失败）后才排下一次；refresh() 撞上进行中的请求时，等它回来再补一次
// - 出错退避：fn 抛错 → 下一次延迟 2 → 4 → 8 … 30 s（不短于正常间隔）；一次成功复位
// fn 自己负责丢弃过期结果（切站时的 gen 计数）；要触发退避就把错误抛出来。
import { onMounted, onBeforeUnmount } from 'vue'

export const BACKOFF_MIN = 2000
export const BACKOFF_MAX = 30000

/** 失败次数 → 下一次延迟（ms）：2 s 起翻倍，封顶 30 s，且不短于正常间隔 */
export function backoffDelay(failures, interval) {
  if (!failures) return interval
  return Math.max(interval, Math.min(BACKOFF_MIN * 2 ** (failures - 1), BACKOFF_MAX))
}

/**
 * @param {() => any} fn 每轮执行（可 async）；抛错计一次失败
 * @param {{ interval: number, immediate?: boolean, onError?: (e) => void }} opts
 * @returns {{ start, stop, refresh, failures: () => number }}
 */
export function createPoller(fn, { interval, immediate = true, onError = (e) => console.warn('[poll]', e?.message || e) } = {}) {
  let timer = null, running = false, inflight = false, again = false, failures = 0
  const hidden = () => typeof document !== 'undefined' && document.hidden

  function schedule(ms) {
    clearTimeout(timer)
    timer = null
    if (running && !hidden()) timer = setTimeout(run, ms)
  }
  async function run() {
    timer = null
    if (!running || hidden()) return
    if (inflight) { again = true; return }
    inflight = true
    try {
      await fn()
      failures = 0
    } catch (e) {
      failures++
      onError(e)
    } finally { inflight = false }
    if (again) { again = false; return schedule(0) }
    schedule(backoffDelay(failures, interval))
  }
  function onVis() {
    if (hidden()) { clearTimeout(timer); timer = null } else if (running) refresh()
  }
  function start() {
    if (running) return
    running = true
    if (typeof document !== 'undefined') document.addEventListener('visibilitychange', onVis)
    if (immediate) run(); else schedule(interval)
  }
  function stop() {
    running = false
    again = false
    clearTimeout(timer)
    timer = null
    if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVis)
  }
  /** 立即刷新一次（切站、手动重试、回前台）；进行中则等它返回后补一次（不叠发优先：切站最坏等旧请求一个超时，旧结果由调用方 gen 丢弃） */
  function refresh() {
    if (!running) return
    if (inflight) { again = true; return }
    clearTimeout(timer)
    run()
  }
  return { start, stop, refresh, failures: () => failures }
}

/** 组件里用：挂载开始、卸载停止 */
export function usePolling(fn, opts) {
  const p = createPoller(fn, opts)
  onMounted(p.start)
  onBeforeUnmount(p.stop)
  return p
}
