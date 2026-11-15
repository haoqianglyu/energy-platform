// 侧栏「项目」的待审核角标（只给平台管理员）。审核 / 报备 / 撤回后调 refreshPending()。
import { ref } from 'vue'
import { api } from './api.js'
import { me } from './me.js'

export const pending = ref(0)
export async function refreshPending() {
  if (me.value?.caps?.projects?.scope !== 'platform') return (pending.value = 0)
  try { pending.value = (await api.applications({ status: 'pending' })).length } catch { /* 角标不影响页面 */ }
}
