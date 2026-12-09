<script setup>
// 报备单的标记：跨区、疑似重复（暖色软底 + 图标，不闪不抖）；省市不一致（P1-04，所选与地址解析的市不同）用红色，审核时要先核对。
// 平台管理员拿到 flags.duplicates（命中对象）；代理商只有 flags.duplicate_hint（「与已有项目疑似重复」，不说是谁）。
import { computed } from 'vue'
import { MapPinned, Copy, MapPinX } from '@lucide/vue'

const props = defineProps({ flags: { type: Object, default: () => ({}) }, compact: Boolean })
const dupText = computed(() => {
  const f = props.flags || {}
  if (f.duplicates?.length) return f.dup_level === 'strong' ? '疑似重复 · 信用代码相同' : '疑似重复 · 地址相近'
  return f.duplicate_hint ? '疑似重复' : null
})
</script>

<template>
  <span v-if="flags?.cross_region || flags?.city_mismatch || dupText" class="inline-flex flex-wrap items-center gap-1.5">
    <span v-if="flags.city_mismatch" class="inline-flex items-center gap-1 rounded-md bg-destructive/10 px-1.5 py-0.5 text-xs font-medium whitespace-nowrap text-destructive ring-1 ring-destructive/30 ring-inset" data-testid="flag-city">
      <MapPinX class="size-3.5" />{{ compact ? '省市不一致' : '所选与地址不一致' }}
    </span>
    <span v-if="flags.cross_region" class="inline-flex items-center gap-1 rounded-md bg-[var(--ui-warning)]/12 px-1.5 py-0.5 text-xs font-medium whitespace-nowrap text-[var(--ui-warning-ink)] ring-1 ring-[var(--ui-warning)]/30 ring-inset" data-testid="flag-cross">
      <MapPinned class="size-3.5" />跨区
    </span>
    <span v-if="dupText" class="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-xs font-medium whitespace-nowrap ring-1 ring-inset bg-[var(--ui-warning)]/12 text-[var(--ui-warning-ink)] ring-[var(--ui-warning)]/30" data-testid="flag-dup">
      <Copy class="size-3.5" />{{ compact ? '疑似重复' : dupText }}
    </span>
  </span>
</template>
