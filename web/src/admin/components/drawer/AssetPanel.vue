<script setup>
// 设备库抽屉（AssetDrawer）：只读——头部（型号 + 状态 + 资产编码复制）→ 摘要 → 常用跳转 → 最近 5 条履历 → 「查看完整详情」。
// 报修 / 修好 / 报废都只在详情页（要输 SN 确认的危险操作不放抽屉，开发计划「决定」第 8 条）。暂定，按 Fable。
import { ref, computed, watch } from 'vue'
import { Badge } from '@/components/ui/badge'
import ListDrawer from './ListDrawer.vue'
import AssetTimeline from '../AssetTimeline.vue'
import { can } from '../../me.js'
import { api } from '../../api.js'
import { ago, stamp } from '../../ledger.js'
import { ASSET_STATUS, ASSET_TONE, OWNERSHIP, SN_SOURCE, runState, RUN } from '../../assets.js'

const props = defineProps({ asset: Object, now: Number, narrow: Boolean })
defineEmits(['close', 'step'])
const a = computed(() => props.asset)
const events = ref(null)
watch(() => a.value?.id, async (id) => { events.value = null; if (id == null) return; try { const d = await api.asset(id); if (a.value?.id === id) events.value = d.events } catch { if (a.value?.id === id) events.value = [] } }, { immediate: true })
const link = 'underline-offset-4 hover:underline'
</script>

<template>
  <ListDrawer :open="!!a" kind="设备" :title="a ? `${a.model.model_no}` : ''" :code="a?.asset_code" code-label="资产编码" :narrow="narrow" :detail-to="a ? `/registry/${a.id}` : null" @close="$emit('close')" @step="(x) => $emit('step', x)">
    <template #status>
      <span v-if="a" class="ac-badge" :data-ac="ASSET_TONE[a.status]" data-testid="drawer-status">{{ ASSET_STATUS[a.status] }}</span>
      <Badge v-if="a && runState(a) !== 'na'" variant="outline" class="gap-1.5"><span class="size-1.5 rounded-full" :class="RUN[runState(a)][1]" />{{ RUN[runState(a)][0] }}</Badge>
    </template>
    <template v-if="a">
      <dl class="grid grid-cols-[5.5rem_1fr] gap-x-4 gap-y-3 text-sm" data-testid="drawer-fields">
        <dt class="text-muted-foreground">型号</dt>
        <dd><RouterLink v-if="can('models')" :to="`/models/${a.model.id}`" :class="link">{{ a.brand.name }} {{ a.model.model_no }}</RouterLink><span v-else>{{ a.brand.name }} {{ a.model.model_no }}</span>
          <div class="text-xs text-muted-foreground">{{ a.category.name }}<template v-if="a.model.name"> · {{ a.model.name }}</template></div></dd>
        <dt class="text-muted-foreground">SN</dt><dd><span class="font-mono text-[13px] break-all">{{ a.sn }}</span><div v-if="a.sn_source !== 'vendor'" class="text-xs text-muted-foreground">{{ SN_SOURCE[a.sn_source] }}</div></dd>
        <dt class="text-muted-foreground">归属</dt><dd>{{ OWNERSHIP[a.ownership] || a.ownership }}</dd>
        <dt class="text-muted-foreground">代理商</dt><dd :class="!a.agent && 'text-muted-foreground'">{{ a.agent?.name || '未分配（在平台库里）' }}</dd>
        <dt class="text-muted-foreground">所在项目</dt>
        <dd><template v-if="a.project"><RouterLink v-if="can('projects')" :to="{ path: '/projects', query: { open: a.project.id } }" :class="link" data-testid="drawer-project">{{ a.project.name }}</RouterLink><span v-else>{{ a.project.name }}</span></template><span v-else class="text-muted-foreground">—</span></dd>
        <template v-if="a.status === 'installed'"><dt class="text-muted-foreground">最近数据</dt>
          <dd><template v-if="a.last_data_at">{{ ago(a.last_data_at, now) }}<div class="text-xs tabular-nums text-muted-foreground">{{ stamp(a.last_data_at) }}</div></template><span v-else class="text-muted-foreground">—</span></dd></template>
        <dt class="text-muted-foreground">质保到期</dt><dd class="tabular-nums" :class="!a.warranty_until && 'text-muted-foreground'">{{ a.warranty_until || '—' }}</dd>
      </dl>
      <div v-if="a.device_id && can('devices')" class="flex flex-wrap gap-2 text-sm">
        <RouterLink :to="{ path: '/devices', query: { project: a.project?.id } }" :class="[link, 'text-muted-foreground']" data-testid="drawer-ledger">在设备台账里看这个项目的设备 →</RouterLink>
      </div>
      <section class="flex flex-col gap-3" aria-label="最近履历">
        <h3 class="text-sm font-semibold">最近履历</h3>
        <AssetTimeline :events="events ? events.slice(0, 5) : null" compact />
      </section>
    </template>
  </ListDrawer>
</template>
