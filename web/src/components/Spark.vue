<script setup>
// KPI 小趋势线（单系列，不需要图例；颜色按物理量，数值文字仍用墨色）。null 断开。
import { computed } from 'vue'
const props = defineProps({ values: Array, color: { type: String, default: 'var(--ink-2)' }, label: String })
const W = 84, H = 20, P = 2
const path = computed(() => {
  const v = props.values || []
  const ok = v.filter((x) => x != null)
  if (ok.length < 2) return null
  const lo = Math.min(...ok), hi = Math.max(...ok), span = hi - lo || 1
  const x = (i) => P + (i * (W - 2 * P)) / Math.max(1, v.length - 1)
  const y = (n) => H - P - ((n - lo) / span) * (H - 2 * P)
  let d = '', pen = false
  v.forEach((n, i) => { if (n == null) { pen = false; return } d += `${pen ? 'L' : 'M'}${x(i).toFixed(1)},${y(n).toFixed(1)}`; pen = true })
  const li = v.length - 1 - [...v].reverse().findIndex((n) => n != null)
  return { d, cx: x(li), cy: y(v[li]) }
})
</script>

<template>
  <svg v-if="path" class="kpi-spark" :viewBox="`0 0 ${W} ${H}`" role="img" :aria-label="label">
    <path :d="path.d" fill="none" :stroke="color" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round" />
    <circle :cx="path.cx" :cy="path.cy" r="2.2" :fill="color" />
  </svg>
</template>
