// 侧栏「项目」的待审核角标（只给平台管理员）。审核 / 登记 / 撤回后调 refreshPending()。
import { ref } from 'vue'
import { api } from './api.js'
import { me } from './me.js'

export const pending = ref(0)
/** 30 天内到期的项目数（平台 / 服务商侧；侧栏「项目」角标，只在站内提醒） */
export const expiring = ref(0)
/** 离线网关数（侧栏「网关状态」角标，所有能看网关的角色） */
export const offline = ref(0)
export async function refreshPending() {
  if (me.value?.caps?.gateways?.access && me.value.caps.gateways.access !== 'none') api.gateways({ page_size: 1 }).then((r) => { offline.value = r.counts.offline }).catch(() => {})
  else offline.value = 0
  const lic = me.value?.caps?.licenses
  if (lic && ['platform', 'agent'].includes(lic.scope)) api.licenses({ state: 'expiring', page_size: 1 }).then((r) => { expiring.value = r.total }).catch(() => {})
  else expiring.value = 0
  if (me.value?.caps?.projects?.scope !== 'platform') return (pending.value = 0)
  try { pending.value = (await api.applications({ status: 'pending', page_size: 1 })).total } catch { /* 角标不影响页面 */ }
}
