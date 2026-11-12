// 全局实时状态：overview 每 1 s 拉一次，页头（网关状态）、底部 tabbar（告警角标）和总览页共用。
import { ref, shallowRef } from 'vue'
import { getOverview } from './api/client.js'

export const overview = shallowRef(null)
export const now = ref(Date.now())
let timer = null
let busy = false

async function tick() {
  now.value = Date.now()
  if (busy) return // 上一次请求还没回来就跳过，避免堆积
  busy = true
  try { overview.value = await getOverview() } catch (e) { console.warn(e) } finally { busy = false }
}

export function startPolling() {
  if (timer) return
  tick()
  timer = setInterval(tick, 1000)
}
export function stopPolling() {
  clearInterval(timer)
  timer = null
  overview.value = null
}
export function refreshNow() { busy = false; tick() }
