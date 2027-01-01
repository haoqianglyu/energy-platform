<script setup>
// 网关抽屉（第 13 段加配置下发、MQTT 账号 / 开通包）：所属项目（可跳）、数据状态（上报口径：接入中 / 正常 / 中断）、最近上报、设备数；操作 = 查看设备；拒收记录（二期第 9 段，游标分页）。一期没有网关详情页，也没有网关操作日志的数据来源，所以两块都不出。
import { computed, ref } from 'vue'
import { Cpu } from '@lucide/vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import ListDrawer from './ListDrawer.vue'
import GatewayRejects from './GatewayRejects.vue'
import GatewayPush from './GatewayPush.vue'
import GatewayCreds from './GatewayCreds.vue'
import GatewayOta from './GatewayOta.vue'
import GatewayLowFreq from './GatewayLowFreq.vue'
import { can } from '../../me.js'
import { GW_DATA, GW_DATA_ROW, GW_DOT, ago, stamp } from '../../ledger.js'

const props = defineProps({ gateway: Object, now: Number, narrow: Boolean })
defineEmits(['close', 'step', 'changed'])
const g = computed(() => props.gateway)
const rev = ref(0)   // 账号 / 启停变了 → 下发块重新取详情（Codex 第 2 轮必修 4）
</script>

<template>
  <ListDrawer :open="!!g" kind="网关" :title="g?.name" :code="g?.id" code-label="网关编号" :narrow="narrow" @close="$emit('close')" @step="(d) => $emit('step', d)">
    <template #status>
      <Badge v-if="g" variant="outline" class="gap-1.5" :class="g.status === 'offline' && 'border-destructive/40 text-destructive'"><span class="size-1.5 rounded-full" :class="GW_DOT[g.status]" />{{ GW_DATA[g.status] }}</Badge>
    </template>
    <template v-if="g">
      <dl class="grid grid-cols-[5.5rem_1fr] gap-x-4 gap-y-3 text-sm" data-testid="drawer-fields">
        <dt class="text-muted-foreground">所属项目</dt>
        <dd><RouterLink v-if="can('projects')" :to="`/projects/${g.project.id}`" class="underline-offset-4 hover:underline" data-testid="drawer-project">{{ g.project.name }}</RouterLink><span v-else>{{ g.project.name }}</span>
          <div v-if="g.tenant_name" class="text-xs text-muted-foreground">{{ g.tenant_name }}</div></dd>
        <dt class="text-muted-foreground">数据</dt><dd data-testid="drawer-data">{{ GW_DATA_ROW[g.status] }}</dd>
        <dt class="text-muted-foreground">最近上报</dt>
        <dd><template v-if="g.last_seen_at">{{ ago(g.last_seen_at, now) }}<div class="text-xs tabular-nums text-muted-foreground">{{ stamp(g.last_seen_at) }}</div></template><span v-else class="text-muted-foreground">{{ g.status === 'pending' ? '从未上报' : '30 天内无上报' }}</span></dd>
        <dt class="text-muted-foreground">程序版本</dt>
        <dd class="tabular-nums" data-testid="drawer-sw-version"><template v-if="g.sw_version">{{ g.sw_version }}</template><span v-else class="text-muted-foreground">暂无</span></dd>
        <dt class="text-muted-foreground">设备</dt><dd class="tabular-nums">{{ g.devices }} 台</dd>
      </dl>
      <div v-if="can('devices')" class="flex flex-wrap gap-2">
        <Button as-child variant="outline" size="sm"><RouterLink :to="{ path: '/devices', query: { gateway_id: g.id } }" data-testid="drawer-devices"><Cpu />查看设备</RouterLink></Button>
      </div>
      <GatewayPush :key="`p-${g.id}-${rev}`" :gateway-id="g.id" />
      <GatewayOta :key="`o-${g.id}`" :gateway-id="g.id" />
      <GatewayLowFreq :key="`l-${g.id}`" :gateway-id="g.id" @changed="$emit('changed')" />
      <GatewayCreds :key="`c-${g.id}`" :gateway-id="g.id" @changed="rev++; $emit('changed')" />
      <GatewayRejects :key="g.id" :gateway-id="g.id" :now="now" />
    </template>
  </ListDrawer>
</template>
