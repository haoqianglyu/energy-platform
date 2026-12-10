<script setup>
// 项目抽屉：客户、代理商 / 服务商、地址、站房类型、年费许可、网关在线数 / 设备数、跨区标记；操作 = 打开看板、查看设备。
// 字段沿用列表接口的角色裁剪（客户侧没有代理商编码、报备单）；报备单、换代理商、改许可、保留天数、谁能访问只在详情页。
import { ref, computed, watch } from 'vue'
import { MonitorPlay, Cpu } from '@lucide/vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import ListDrawer from './ListDrawer.vue'
import RecentLogs from './RecentLogs.vue'
import LicenseBadge from '../LicenseBadge.vue'
import ProjectFlags from '../ProjectFlags.vue'
import { api } from '../../api.js'
import { me, can } from '../../me.js'
import { dashboardUrl } from '../../links.js'
import { STATUS, dot } from '../../projects.js'
import { STAGE, leadText } from '../../stage.js'

const props = defineProps({ project: Object, narrow: Boolean })
defineEmits(['close', 'step'])
const p = computed(() => props.project)
const scope = computed(() => me.value?.caps?.projects?.scope)
const gw = ref(null), flags = ref(null)
let gen = 0
watch(() => p.value?.id, async (id) => {
  const my = ++gen; gw.value = null; flags.value = null
  if (!id) return
  // 网关数 = counts 之和（不受分页影响）；设备数另取一次 page_size=1 的 total（设备台账没权限时不显示）
  if (can('gateways')) Promise.all([api.gateways({ station_id: id, page_size: 1 }), can('devices') ? api.devices({ station_id: id, page_size: 1 }).then((r) => r.total, () => null) : null])
    .then(([r, devices]) => { if (my === gen) gw.value = { online: r.counts.online, total: r.total, devices } }).catch(() => {})
  if (['platform', 'agent'].includes(scope.value)) api.project(id).then((d) => { if (my === gen) flags.value = d.application?.flags || null }).catch(() => {})
}, { immediate: true })
</script>

<template>
  <ListDrawer :open="!!p" kind="项目" :title="p?.name" :code="p?.code" code-label="站码" :narrow="narrow" :detail-to="p && `/projects/${p.id}`" @close="$emit('close')" @step="(d) => $emit('step', d)">
    <template #status>
      <Badge v-if="p" variant="outline" class="gap-1.5"><span class="size-1.5 rounded-full" :class="dot[p.status]" />{{ STATUS[p.status] }}</Badge>
      <ProjectFlags v-if="flags?.cross_region" :flags="{ cross_region: true }" />
    </template>
    <template v-if="p">
      <dl class="grid grid-cols-[5.5rem_1fr] gap-x-4 gap-y-3 text-sm" data-testid="drawer-fields">
        <dt class="text-muted-foreground">客户</dt><dd>{{ p.tenant?.name || '—' }}</dd>
        <template v-if="scope !== 'agent' && p.agent"><dt class="text-muted-foreground">{{ scope === 'platform' ? '代理商' : '服务商' }}</dt>
          <dd class="flex items-center gap-1.5">{{ p.agent.name }}<Badge v-if="scope === 'platform' && p.agent.is_direct" variant="outline" class="border-primary/40 text-primary">直营</Badge></dd></template>
        <dt class="text-muted-foreground">地址</dt><dd>{{ p.address || '—' }}</dd>
        <dt class="text-muted-foreground">站房类型</dt><dd>{{ p.station_type_name || '—' }}</dd>
        <template v-if="p.stage"><dt class="text-muted-foreground">阶段</dt>
          <dd data-testid="drawer-stage">{{ STAGE[p.stage] || p.stage_name }}<span v-if="leadText(p)" class="ml-2 text-xs tabular-nums" :class="p.lead_overdue ? 'text-[var(--ui-warning-ink)]' : 'text-muted-foreground'">{{ leadText(p) }}{{ p.lead_overdue ? ' · 超期' : '' }}</span></dd></template>
        <dt class="text-muted-foreground">年费许可</dt><dd class="flex flex-wrap items-center gap-2"><LicenseBadge :lic="p.license" days /><span v-if="p.license?.ends_on" class="text-xs tabular-nums text-muted-foreground">到 {{ p.license.ends_on }}</span></dd>
        <template v-if="can('gateways')"><dt class="text-muted-foreground">网关</dt>
          <dd class="tabular-nums" data-testid="drawer-gw">{{ gw ? (gw.total ? `${gw.online} / ${gw.total} 在线` : '还没有网关') : '…' }}<span v-if="gw?.total && gw.devices != null" class="ml-2 text-muted-foreground">设备 {{ gw.devices }} 台</span></dd></template>
      </dl>
      <div class="flex flex-wrap gap-2">
        <Button as-child variant="outline" size="sm"><a :href="dashboardUrl(`/?station=${p.id}`)" target="_blank" rel="noopener" data-testid="drawer-dashboard"><MonitorPlay />打开看板</a></Button>
        <Button v-if="can('devices')" as-child variant="outline" size="sm"><RouterLink :to="{ path: '/devices', query: { station_id: p.id } }" data-testid="drawer-devices"><Cpu />查看设备</RouterLink></Button>
      </div>
      <RecentLogs v-if="can('audit')" :params="{ station_id: p.id }" />
    </template>
  </ListDrawer>
</template>
