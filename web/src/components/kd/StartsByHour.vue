<script setup>
// 每小时启停次数柱图（SVG）：夜间（0–7 点）浅色、阈值虚线、峰值标数；未到的小时不画
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
const props = defineProps({ values: { type: Array, default: () => [] }, threshold: { type: Number, default: 12 }, nightEnd: { type: Number, default: 7 } })
const el = ref(null), W = ref(640)
let ro
onMounted(() => { ro = new ResizeObserver(([e]) => { W.value = Math.max(240, Math.round(e.contentRect.width)) }); ro.observe(el.value) })
onBeforeUnmount(() => ro?.disconnect())
const H = 150, L = 32, R = 8, T = 12, B = 22
const g = computed(() => {
  const v = props.values
  const ok = v.filter((x) => x != null)
  const max = Math.max(props.threshold + 2, ...ok)
  const step = max <= 16 ? 4 : max <= 40 ? 10 : 20
  const top = Math.ceil(max / step) * step
  const iw = W.value - L - R, ih = H - T - B, bw = iw / 24
  const Y = (n) => T + (1 - n / top) * ih
  const ticks = []
  for (let t = 0; t <= top; t += step) ticks.push({ t, y: Y(t) })
  const peak = Math.max(0, ...ok)
  const bars = v.map((n, i) => (n ? { i, n, x: L + i * bw + bw * 0.2, w: bw * 0.6, y: Y(n), h: Y(0) - Y(n), night: i < props.nightEnd, peak: n === peak } : null)).filter(Boolean)
  return { ticks, bars, xl: [0, 3, 6, 9, 12, 15, 18, 21, 24].map((hh) => ({ hh, x: L + hh * bw })), yt: Y(props.threshold), nightX: L + (props.nightEnd / 2) * bw, y3: Y(Math.min(3, top / 4)) }
})
const label = computed(() => `每小时启停次数：${props.values.map((n, i) => (n == null ? null : `${i} 点 ${n} 次`)).filter(Boolean).join('，')}`)
</script>
<template>
  <div ref="el" class="w-full">
    <svg :width="W" :height="H" class="block overflow-visible text-[11px]" role="img" :aria-label="label">
      <g v-for="t in g.ticks" :key="t.t">
        <line :x1="L" :x2="W - R" :y1="t.y" :y2="t.y" stroke="var(--ui-border)" :stroke-dasharray="t.t ? '3 3' : null" />
        <text :x="L - 8" :y="t.y + 3.5" text-anchor="end" class="fill-muted-foreground tabular-nums">{{ t.t }}</text>
      </g>
      <line :x1="L" :x2="W - R" :y1="g.yt" :y2="g.yt" stroke="var(--ui-destructive)" stroke-width="1.25" stroke-dasharray="5 4" opacity=".8" />
      <text :x="W - R" :y="g.yt - 5" text-anchor="end" class="fill-muted-foreground">阈值 {{ threshold }} 次/h</text>
      <rect v-for="b in g.bars" :key="b.i" :x="b.x" :y="b.y" :width="b.w" :height="b.h" rx="3" fill="var(--ui-chart-1)" :opacity="b.night ? 0.45 : 1"><title>{{ String(b.i).padStart(2, '0') }}:00 · {{ b.n }} 次</title></rect>
      <text v-for="b in g.bars.filter((x) => x.peak)" :key="'p' + b.i" :x="b.x + b.w / 2" :y="b.y - 5" text-anchor="middle" class="fill-foreground font-medium tabular-nums">{{ b.n }}</text>
      <text v-for="x in g.xl" :key="x.hh" :x="x.x" :y="H - 5" text-anchor="middle" class="fill-muted-foreground tabular-nums">{{ String(x.hh).padStart(2, '0') }}:00</text>
      <text :x="g.nightX" :y="g.y3 - 6" text-anchor="middle" class="fill-muted-foreground">夜间（浅色）</text>
    </svg>
  </div>
</template>
