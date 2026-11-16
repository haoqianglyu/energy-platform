<script setup>
// 数据质量徽标（与 LevelBadge 同一套外观）：正常 / 超时 / 断线 / 未接入 / 模拟。
// 图形与告警级别（■ ▲ ○）不同形：正常实心点、超时时钟、断线断链、未接入虚线圈、模拟虚线框。
// compact：正常时只画一个点（列表里每行都有，避免满屏绿字）。
import { computed } from 'vue'
import { cn } from '@/lib/utils'
import { Clock3, Unplug } from '@lucide/vue'

const props = defineProps({ q: String, label: String, title: String, compact: Boolean })
const K = {
  ok: { name: '正常', cls: 'border-success/25 bg-success/12 text-success-ink' },
  stale: { name: '超时', cls: 'border-warning/30 bg-warning/12 text-warning-ink' },
  offline: { name: '断线', cls: 'border-destructive/30 bg-destructive/10 text-destructive' },
  pending: { name: '未接入', cls: 'border-dashed border-muted-foreground/50 bg-transparent text-muted-foreground' },
  sim: { name: '模拟', cls: 'border-dashed border-muted-foreground/60 bg-transparent text-muted-foreground' },
}
const k = computed(() => K[props.q] || K.pending)
</script>

<template>
  <span v-if="compact && q === 'ok'" class="inline-flex size-[22px] items-center justify-end" :title="title || k.name" :aria-label="k.name" role="img">
    <i class="size-[7px] rounded-full bg-success" aria-hidden="true" />
  </span>
  <span v-else :class="cn('inline-flex h-[22px] shrink-0 items-center gap-1 rounded-sm border px-1.5 text-xs font-medium whitespace-nowrap', k.cls)" :title="title || undefined">
    <i v-if="q === 'ok'" class="size-[7px] rounded-full bg-current" aria-hidden="true" />
    <Clock3 v-else-if="q === 'stale'" class="size-3" aria-hidden="true" />
    <Unplug v-else-if="q === 'offline'" class="size-3" aria-hidden="true" />
    <i v-else-if="q === 'pending'" class="size-[9px] rounded-full border-[1.5px] border-dashed border-current" aria-hidden="true" />
    {{ label ?? k.name }}
  </span>
</template>
