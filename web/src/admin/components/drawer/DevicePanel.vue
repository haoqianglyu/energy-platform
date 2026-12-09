<script setup>
// 设备抽屉：型号、所属项目 / 网关（可跳）、状态、最近上报；操作 = 在看板打开。
// 一期没有设备详情页，也没有设备操作日志的数据来源，两块都不出。P1-10：资产编码点进硬件详情（台账、履历、报修报废）。
import { computed } from 'vue'
import { MonitorPlay } from '@lucide/vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import ListDrawer from './ListDrawer.vue'
import { can } from '../../me.js'
import { dashboardUrl } from '../../links.js'
import { ago, stamp, freshness } from '../../ledger.js'

const props = defineProps({ device: Object, now: Number, narrow: Boolean })
defineEmits(['close', 'step'])
const d = computed(() => props.device)
const fresh = computed(() => (d.value?.points ? freshness(d.value.last_data_at, props.now) : 'nopt'))
const ST = { fresh: ['数据正常', 'bg-[var(--ui-success)]'], stale: ['没有新数据', 'bg-[var(--ui-warning)]'], none: ['没有新数据', 'bg-[var(--ui-warning)]'], nopt: ['无测点', 'bg-muted-foreground/40'] }
</script>

<template>
  <ListDrawer :open="!!d" kind="设备" :title="d?.name" :code="d?.code" code-label="设备编码" :narrow="narrow" @close="$emit('close')" @step="(x) => $emit('step', x)">
    <template #status>
      <Badge v-if="d" variant="outline" class="gap-1.5"><span class="size-1.5 rounded-full" :class="ST[fresh][1]" />{{ ST[fresh][0] }}</Badge>
    </template>
    <template v-if="d">
      <dl class="grid grid-cols-[5.5rem_1fr] gap-x-4 gap-y-3 text-sm" data-testid="drawer-fields">
        <dt class="text-muted-foreground">类别</dt><dd>{{ d.kind_name || '—' }}</dd>
        <dt class="text-muted-foreground">型号</dt><dd>{{ d.model || '型号未填' }}</dd>
        <dt class="text-muted-foreground">所属项目</dt>
        <dd><RouterLink v-if="can('projects')" :to="`/projects/${d.project.id}`" class="underline-offset-4 hover:underline" data-testid="drawer-project">{{ d.project.name }}</RouterLink><span v-else>{{ d.project.name }}</span></dd>
        <dt class="text-muted-foreground">所属网关</dt>
        <dd><template v-if="d.gateway"><RouterLink v-if="can('gateways')" :to="{ path: '/gateways', query: { q: d.gateway.id, open: d.gateway.id } }" class="underline-offset-4 hover:underline" data-testid="drawer-gateway">{{ d.gateway.name }}</RouterLink><span v-else>{{ d.gateway.name }}</span></template><span v-else class="text-muted-foreground">—</span></dd>
        <template v-if="d.asset"><dt class="text-muted-foreground">资产编码</dt>
          <dd><RouterLink v-if="can('registry')" :to="`/hardware/${d.asset.id}`" class="font-mono underline-offset-4 hover:underline" data-testid="drawer-asset">{{ d.asset.asset_code }}</RouterLink><span v-else class="font-mono">{{ d.asset.asset_code }}</span></dd></template>
        <dt class="text-muted-foreground">测点</dt><dd class="tabular-nums">{{ d.points ? `${d.points} 个` : '无测点' }}</dd>
        <dt class="text-muted-foreground">最近上报</dt>
        <dd><template v-if="d.last_data_at">{{ ago(d.last_data_at, now) }}<div class="text-xs tabular-nums text-muted-foreground">{{ stamp(d.last_data_at) }}</div></template><span v-else class="text-muted-foreground">{{ d.points ? '7 天内没有数据' : '—' }}</span></dd>
      </dl>
      <div class="flex flex-wrap gap-2">
        <Button as-child variant="outline" size="sm"><a :href="dashboardUrl(`/?station=${d.project.id}`)" target="_blank" rel="noopener" data-testid="drawer-dashboard"><MonitorPlay />在看板打开</a></Button>
      </div>
    </template>
  </ListDrawer>
</template>
