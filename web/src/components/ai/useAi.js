// 当前站的 AI 巡检状态：GET /ai/latest，每 60 s 刷新（巡检每小时一次）；切站立即重拉。
// 失败不清空上一次结果（总览不因一次网络抖动丢掉巡检条）。
import { ref, shallowRef, watch, onUnmounted } from 'vue'
import { stationId } from '../../store.js'
import { getAiLatest, getAiPatrols } from '../../api/client.js'

// enabled（ref，可选）：false = 不拉（总览：项目没开通设备运维时不调 /ai/latest，P1-12）
export function useAiLatest(everyMs = 60000, enabled = null) {
  const on = () => !enabled || !!enabled.value
  const data = shallowRef(null)
  const patrols = shallowRef(null)     // 今天全部巡检（展开时才拉；今日发现里来自更早巡检的那几条要用）
  const error = ref(''), errorCode = ref(null)
  let gen = 0
  async function load() {
    const sid = stationId.value, my = ++gen
    if (sid == null || !on()) return
    try {
      const d = await getAiLatest(sid)
      if (my !== gen) return
      if (data.value?.latest?.id !== d.latest?.id) patrols.value = null
      data.value = d
      error.value = ''; errorCode.value = null
    } catch (e) { if (my === gen) { error.value = e.message; errorCode.value = e.code || null } }
  }
  async function loadPatrols() {
    const sid = stationId.value
    if (sid == null || patrols.value || !on()) return
    try { const r = await getAiPatrols(sid); if (sid === stationId.value) patrols.value = r.items || [] } catch { /* 展开时缺就只显示标题 */ }
  }
  watch([stationId, on], () => { data.value = null; patrols.value = null; error.value = ''; errorCode.value = null; load() }, { immediate: true })
  const t = setInterval(load, everyMs)
  onUnmounted(() => { clearInterval(t); gen++ })
  return { data, patrols, error, errorCode, load, loadPatrols }
}
