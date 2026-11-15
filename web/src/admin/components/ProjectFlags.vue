<script setup>
// 报备单的两个标记：跨区、疑似重复。醒目但不吵：同一种暖色软底 + 图标，不闪不抖。
// 平台管理员拿到 flags.duplicates（命中对象）；代理商只有 flags.duplicate_hint（「与已有项目疑似重复」，不说是谁）。
import { computed } from 'vue'
import { MapPinned, Copy } from '@lucide/vue'

const props = defineProps({ flags: { type: Object, default: () => ({}) }, compact: Boolean })
const dupText = computed(() => {
  const f = props.flags || {}
  if (f.duplicates?.length) return f.dup_level === 'strong' ? '疑似重复 · 信用代码相同' : '疑似重复 · 地址相近'
  return f.duplicate_hint || null
})
</script>

<template>
  <span v-if="flags?.cross_region || dupText" class="inline-flex flex-wrap items-center gap-1.5">
    <span v-if="flags.cross_region" class="inline-flex items-center gap-1 rounded-md bg-[var(--ui-warning)]/12 px-1.5 py-0.5 text-xs font-medium whitespace-nowrap text-[var(--ui-warning-ink)] ring-1 ring-[var(--ui-warning)]/30 ring-inset" data-testid="flag-cross">
      <MapPinned class="size-3.5" />跨区
    </span>
    <span v-if="dupText" class="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-medium whitespace-nowrap ring-1 ring-inset"
      :class="flags.dup_level === 'strong' ? 'bg-destructive/10 text-destructive ring-destructive/30' : 'bg-[var(--ui-warning)]/12 text-[var(--ui-warning-ink)] ring-[var(--ui-warning)]/30'" data-testid="flag-dup">
      <Copy class="size-3.5" />{{ compact ? '疑似重复' : dupText }}
    </span>
  </span>
</template>
