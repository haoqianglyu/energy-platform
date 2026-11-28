<script setup>
// 告警时间线（方案 s18-design §1.4）：最新的在上，每种事件一句中文，操作人为空写「系统」；写法照 AssetTimeline.vue（竖线 + 圆点）。
// 接口最多给最新 500 条（events_truncated = true 时底部一行提示）。
import { computed } from 'vue'
import { stamp } from '../../ledger.js'
import { eventLine, actorName, newestFirst } from '../../alarms.js'
const props = defineProps({ events: Array, truncated: Boolean })
const rows = computed(() => newestFirst(props.events).map((e) => ({ e, ...eventLine(e) })))
const DOT = { triggered: 'bg-destructive', reopened: 'bg-destructive', recovered: 'bg-[var(--ui-success)]', closed: 'bg-foreground/70' }
</script>

<template>
  <p v-if="!rows.length" class="text-sm text-muted-foreground">没有记录。</p>
  <ol v-else class="relative flex flex-col gap-4 border-l pl-5" data-testid="alarm-timeline">
    <li v-for="r in rows" :key="r.e.id" class="relative text-sm" :data-kind="r.e.kind" data-testid="alarm-event">
      <span class="absolute top-1.5 -left-[25px] size-2 rounded-full ring-4 ring-background" :class="DOT[r.e.kind] || 'bg-muted-foreground/60'" />
      <div class="font-medium" data-testid="alarm-event-text">{{ r.text }}</div>
      <div class="text-xs text-muted-foreground"><span class="tabular-nums">{{ stamp(r.e.at) }}</span> · <span data-testid="alarm-event-actor">{{ actorName(r.e) }}</span></div>
      <div v-if="r.extra" class="mt-0.5 text-xs break-words whitespace-pre-line" data-testid="alarm-event-extra">{{ r.extra }}</div>
    </li>
  </ol>
  <p v-if="truncated" class="mt-3 text-xs text-muted-foreground" data-testid="alarm-events-truncated">只显示最近 500 条</p>
</template>
