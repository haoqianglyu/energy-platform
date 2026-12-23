<script setup>
// 管上的流向箭头：白色小「>」加一圈管沿色的描边（浅色、深色两套管色上都看得清）。位置由 state.js 的 flowArrows 算
defineProps({ list: { type: Array, default: () => [] }, m: { type: String, default: 'air' } })
const d = 'M-2.2,-3.2L1.6,0L-2.2,3.2'
</script>

<template>
  <g class="tsc-chev" :class="`tsc-${m}`" aria-hidden="true">
    <g v-for="(a, i) in list" :key="i" :transform="`translate(${a.x},${a.y}) rotate(${a.a})`"><path class="e" :d="d" /><path class="w" :d="d" /></g>
  </g>
</template>
