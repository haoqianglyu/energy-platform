<script setup>
// 状态图标（SVG 片段，放在 <svg> 里用）：形状区分状态，颜色只是辅助。x/y 为中心。
defineProps({ icon: String, cls: String, x: { type: Number, default: 0 }, y: { type: Number, default: 0 }, r: { type: Number, default: 4 } })
</script>

<template>
  <g :class="`tw-ic tw-c-${cls}`" :transform="`translate(${x},${y})`">
    <circle v-if="icon === 'dot'" :r="r" class="tw-fill" />
    <circle v-else-if="icon === 'ring'" :r="r - 0.6" class="tw-stroke" stroke-width="2" fill="none" />
    <rect v-else-if="icon === 'square'" :x="-r" :y="-r" :width="r * 2" :height="r * 2" rx="1" class="tw-fill" />
    <g v-else-if="icon === 'unlink'" class="tw-stroke" fill="none" stroke-width="1.4" stroke-linecap="round">
      <path :d="`M${-r - 1},${r - 1} L${-1},${1 - r + 2} M${1},${r - 2 - 1} L${r + 1},${1 - r}`" />
      <path :d="`M${-r},${-r} L${r},${r}`" stroke-dasharray="1.5 2" />
    </g>
    <g v-else-if="icon === 'question'">
      <circle :r="r + 0.5" class="tw-stroke" fill="none" stroke-width="1.2" stroke-dasharray="2 1.5" />
      <text y="2.8" text-anchor="middle" class="tw-ic-t">?</text>
    </g>
    <path v-else-if="icon === 'cross'" :d="`M${-r},${-r} L${r},${r} M${r},${-r} L${-r},${r}`" class="tw-stroke" stroke-width="2" />
    <path v-else-if="icon === 'down'" :d="`M${-r},${-r * 0.7} H${r} L0,${r} Z`" class="tw-fill" />
    <path v-else-if="icon === 'up'" :d="`M${-r},${r * 0.7} H${r} L0,${-r} Z`" class="tw-fill" />
  </g>
</template>
