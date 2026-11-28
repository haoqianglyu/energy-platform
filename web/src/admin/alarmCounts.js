// 顶栏未处理告警数（方案 s18-design §1.2，照 pending.js）：GET /api/admin/alarm-counts，只认最后一次请求。
// AdminLayout 用 usePolling 每 60 秒调 loadAlarmCounts（失败抛出，好让轮询退避）；告警中心的页签数也读这里。
// 本人做完写操作（确认、指派、关闭、开 / 结束窗口）后调 refreshAlarmCounts()。取失败不弹错，counts 置空、角标不显示。
import { ref } from 'vue'
import { api } from './api.js'
import { can } from './me.js'

/** { open, active, unacked, critical, mine }；null = 没取到或没有告警中心读能力 */
export const counts = ref(null)
let seq = 0
export async function loadAlarmCounts() {
  const my = ++seq
  if (!can('alarms')) { counts.value = null; return }
  try {
    const r = await api.alarmCounts()
    if (my === seq) counts.value = r
  } catch (e) {
    if (my === seq) counts.value = null
    throw e
  }
}
export const refreshAlarmCounts = () => loadAlarmCounts().catch(() => {})
