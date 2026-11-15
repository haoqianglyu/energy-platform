<script setup>
// KPI 数字滚动（motion-v animate）：首次从 0 滚到值，之后变化时短滚；非数字原样显示；prefers-reduced-motion 直接显示
import { ref, watch, onBeforeUnmount } from 'vue'
import { animate } from 'motion-v'
const props = defineProps({ value: { type: [String, Number], default: '—' } })
const shown = ref(String(props.value ?? '—'))
const reduce = window.matchMedia('(prefers-reduced-motion: reduce)')
let ctl = null, prev = null
const parse = (v) => { const s = String(v ?? ''); return /^-?\d+(\.\d+)?$/.test(s) ? { n: +s, dp: (s.split('.')[1] || '').length } : null }
watch(() => props.value, (v) => {
  const p = parse(v)
  ctl?.stop()
  if (!p || reduce.matches || prev === p.n) { shown.value = String(v ?? '—'); prev = p?.n ?? null; return }
  const from = prev ?? 0, first = prev == null
  prev = p.n
  ctl = animate(from, p.n, { duration: first ? 0.8 : 0.35, ease: [0.22, 1, 0.36, 1],
    onUpdate: (x) => { shown.value = x.toFixed(p.dp) }, onComplete: () => { shown.value = String(v) } })
}, { immediate: true })
onBeforeUnmount(() => ctl?.stop())
</script>
<template><span class="tabular-nums">{{ shown }}</span></template>
