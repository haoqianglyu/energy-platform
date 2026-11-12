// 数字孪生数据：layout 按站加载一次；live 每 1 s 轮询，页面隐藏时暂停（document.hidden）。
// 结果用 shallowRef（整包替换），不做深层响应式。
import { shallowRef, ref, watch, onMounted, onBeforeUnmount } from 'vue'
import { getTwinLayout, getTwinLive } from '../api/client.js'
import { stationId } from '../store.js'

export function useTwin(intervalMs = 1000) {
  const layout = shallowRef(null)
  const live = shallowRef(null)
  const error = ref('')
  let timer = null, busy = false, gen = 0

  async function loadLayout(sid) {
    const my = ++gen
    layout.value = null
    live.value = null
    error.value = ''
    if (sid == null) return
    try {
      const l = await getTwinLayout(sid)
      if (my === gen) layout.value = l
      tick()
    } catch (e) { if (my === gen) error.value = e.message }
  }
  async function tick() {
    if (busy || document.hidden || stationId.value == null || !layout.value) return
    busy = true
    const my = gen
    try {
      const l = await getTwinLive(stationId.value)
      if (my === gen) live.value = l
    } catch (e) { console.warn('[twin]', e.message) } finally { busy = false }
  }
  const onVis = () => { if (!document.hidden) tick() }
  watch(stationId, (sid) => loadLayout(sid))
  onMounted(() => {
    loadLayout(stationId.value)
    timer = setInterval(tick, intervalMs)
    document.addEventListener('visibilitychange', onVis)
  })
  onBeforeUnmount(() => {
    clearInterval(timer)
    gen++
    document.removeEventListener('visibilitychange', onVis)
  })
  return { layout, live, error }
}

export function webglAvailable() {
  try {
    const c = document.createElement('canvas')
    const ok = !!(window.WebGLRenderingContext && (c.getContext('webgl2') || c.getContext('webgl')))
    return ok
  } catch { return false }
}
