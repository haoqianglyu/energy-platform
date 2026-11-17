<script setup>
// 网关抽屉 · 拒收记录（二期第 9 段）：ingest 准入控制丢弃的点，按 设备 + 测点 key + 原因 去重计数。
// 只增不改的流水 → 游标分页（列表分页规范 §3），最近在前，「加载更多」走 ListPager embedded。
import { ref } from 'vue'
import { ShieldAlert } from '@lucide/vue'
import { Badge } from '@/components/ui/badge'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import { api, errText } from '../../api.js'
import { ago, stamp } from '../../ledger.js'

const props = defineProps({ gatewayId: { type: String, required: true }, now: Number })
const enforce = ref(null)
const list = useServerList({ mode: 'cursor', sort: '-last_at', pageSize: 20,
  fetch: async (p) => { const r = await api.gatewayRejects(props.gatewayId, p); enforce.value = r.enforce; return r } })
// 设备类原因整台设备合并（point_key 为空）；测点类给出具体 key
const DEVICE_REASON = new Set(['device_unknown', 'device_wrong_gateway', 'device_unregistered'])
</script>

<template>
  <section class="flex flex-col gap-2" aria-labelledby="gw-rej-h" data-testid="gw-rejects">
    <h3 id="gw-rej-h" class="flex items-center gap-1.5 text-sm font-semibold"><ShieldAlert class="size-4 text-muted-foreground" />拒收记录</h3>
    <p v-if="enforce === false" class="text-xs text-muted-foreground" data-testid="gw-rejects-off">准入开关未开：只记录未建档、不归本网关采的设备，其余照常入库。</p>
    <p v-if="list.error" class="text-sm text-destructive">拒收记录加载失败（{{ errText(list.error) }}）</p>
    <p v-else-if="list.loaded && !list.items.length" class="text-sm text-muted-foreground" data-testid="gw-rejects-empty">没有拒收记录</p>
    <ul v-else class="flex flex-col divide-y divide-border rounded-md border border-border text-sm">
      <li v-for="r in list.items" :key="r.id" class="flex items-start justify-between gap-3 px-3 py-2" data-testid="gw-reject-row">
        <div class="min-w-0">
          <div class="truncate font-mono text-xs">{{ r.device_code }}<template v-if="!DEVICE_REASON.has(r.reason)"> · {{ r.point_key }}</template></div>
          <Badge variant="outline" class="mt-1" :class="r.reason === 'device_unregistered' && 'border-destructive/40 text-destructive'">{{ r.reason_name }}</Badge>
        </div>
        <div class="shrink-0 text-right">
          <div class="tabular-nums">{{ r.count.toLocaleString() }} 点</div>
          <div class="text-xs text-muted-foreground" :title="stamp(r.last_at)">{{ ago(r.last_at, now ?? Date.now()) }}</div>
        </div>
      </li>
    </ul>
    <ListPager :list="list" embedded />
  </section>
</template>
