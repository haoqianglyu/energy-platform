<script setup>
// 服务商抽屉：负责市、联系人 / 手机（打码）、项目数、账号数、创建时间；操作只有「编辑资料」。
// 账号与授权、名下项目清单、完整日志、停用 / 启用只在详情页（决定第 8 条）。
import { bjDay } from '@/format.js'
import { computed } from 'vue'
import { Pencil } from '@lucide/vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import ListDrawer from './ListDrawer.vue'
import RecentLogs from './RecentLogs.vue'
import { can } from '../../me.js'
import { cityLabel } from '../../regions.js'

const props = defineProps({ agent: Object, narrow: Boolean })
defineEmits(['close', 'step', 'edit'])
const a = computed(() => props.agent)
const mask = (p) => (p && p.length === 11 ? `${p.slice(0, 3)} **** ${p.slice(7)}` : p || '—')
const day = (t) => bjDay(t)   // 北京时间取日期，不截 UTC 字符串
</script>

<template>
  <ListDrawer :open="!!a" kind="服务商" :title="a?.name" :code="a?.code" code-label="编码" :narrow="narrow" :detail-to="a && `/agents/${a.id}`" @close="$emit('close')" @step="(d) => $emit('step', d)">
    <template #status>
      <Badge v-if="a?.is_direct" variant="outline" class="border-primary/40 text-primary">直营</Badge>
      <Badge variant="outline" class="gap-1.5"><span class="size-1.5 rounded-full" :class="a?.status === 'active' ? 'bg-[var(--ui-success)]' : 'bg-muted-foreground/50'" />{{ a?.status === 'active' ? '启用' : '停用' }}</Badge>
    </template>
    <template v-if="a">
      <dl class="grid grid-cols-[5.5rem_1fr] gap-x-4 gap-y-3 text-sm" data-testid="drawer-fields">
        <dt class="text-muted-foreground">负责市</dt><dd>{{ a.region_codes?.length ? a.region_codes.map(cityLabel).join('、') : '未设负责区域' }}</dd>
        <dt class="text-muted-foreground">联系人</dt><dd>{{ a.contact_name || '—' }}<span v-if="a.contact_phone" class="ml-2 tabular-nums text-muted-foreground">{{ mask(a.contact_phone) }}</span></dd>
        <dt class="text-muted-foreground">项目</dt><dd class="tabular-nums">{{ a.project_count }} 个</dd>
        <dt class="text-muted-foreground">账号</dt><dd class="tabular-nums">{{ a.user_count }} 个</dd>
        <dt class="text-muted-foreground">创建时间</dt><dd class="tabular-nums">{{ day(a.created_at) }}</dd>
      </dl>
      <div v-if="can('agents', 'rw')" class="flex flex-wrap gap-2">
        <Button variant="outline" size="sm" data-testid="drawer-edit" @click="$emit('edit', a)"><Pencil />编辑资料</Button>
      </div>
      <RecentLogs v-if="can('audit')" :params="{ agent_id: a.id }" />
    </template>
  </ListDrawer>
</template>
