<script setup>
// 顶栏未处理告警数（方案 s18-design §1.2）：到 /alarms 的链接（默认页签「未处理」，列表总数和角标是同一个数）。
// 数 = alarm-counts.open；0 或没取到不显示角标；> 99 显示 99+；有严重级用严重色。没有告警中心读能力时整个按钮不出。
import { computed } from 'vue'
import { RouterLink } from 'vue-router'
import { Bell } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { counts } from '../alarmCounts.js'
import { bellBadge } from '../alarms.js'
import { can } from '../me.js'

const show = computed(() => can('alarms'))
const b = computed(() => bellBadge(counts.value))
</script>

<template>
  <Button v-if="show" variant="ghost" size="icon-sm" class="relative" as-child>
    <RouterLink to="/alarms" :aria-label="b.label" :title="b.label" data-testid="alarm-bell">
      <Bell />
      <span v-if="b.text" class="absolute -top-0.5 -right-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-[var(--ac)] px-1 text-[10px] leading-none font-semibold text-[var(--ui-background)] tabular-nums"
        :data-ac="b.tone" aria-hidden="true" data-testid="alarm-bell-badge">{{ b.text }}</span>
    </RouterLink>
  </Button>
</template>
