<script setup>
// 设备履历时间线（抽屉里取最近 5 条，详情页全量）。真的是按时间排的序列，所以用竖线 + 圆点。
import { Skeleton } from '@/components/ui/skeleton'
import { stamp } from '../ledger.js'
import { ACTION, ASSET_STATUS, ASSET_TONE } from '../assets.js'
defineProps({ events: Array, compact: Boolean })
const extra = (e) => e.detail?.reason || e.detail?.note || ''
</script>

<template>
  <div v-if="!events" class="flex flex-col gap-2"><Skeleton v-for="i in 3" :key="i" class="h-9 w-full" /></div>
  <p v-else-if="!events.length" class="text-sm text-muted-foreground">没有履历。</p>
  <ol v-else class="relative flex flex-col gap-4 border-l pl-5" data-testid="asset-timeline">
    <li v-for="e in events" :key="e.id" class="relative text-sm">
      <span class="absolute top-1.5 -left-[25px] size-2 rounded-full ring-4 ring-background" :class="e.to_status === 'scrapped' ? 'bg-destructive' : e.to_status === 'repair' ? 'bg-[var(--ui-warning)]' : 'bg-muted-foreground/60'" />
      <div class="flex flex-wrap items-baseline gap-x-2">
        <span class="font-medium">{{ ACTION[e.action] || e.action }}</span>
        <span v-if="e.from_status !== e.to_status" class="text-xs text-muted-foreground">{{ e.from_status ? `${ASSET_STATUS[e.from_status]} → ` : '' }}<span class="ac-ink" :data-ac="ASSET_TONE[e.to_status]">{{ ASSET_STATUS[e.to_status] }}</span></span>
      </div>
      <div class="text-xs text-muted-foreground"><span class="tabular-nums">{{ stamp(e.at) }}</span> · {{ e.actor || '系统' }}</div>
      <div v-if="extra(e)" class="mt-0.5 text-xs" :class="compact ? 'text-muted-foreground' : ''">{{ extra(e) }}</div>
    </li>
  </ol>
</template>
