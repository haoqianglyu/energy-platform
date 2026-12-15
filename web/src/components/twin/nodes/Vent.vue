<script setup>
// 球阀 + 消音器（放气 = 模拟用气）：管路终点
import Lbl from './Lbl.vue'
import { nodeProps } from './common.js'

defineProps(nodeProps)
</script>

<template>
  <g :transform="o === 'h' ? (x.rot === 180 ? 'scale(-1,1)' : null) : x.rot === 270 ? 'translate(0,-24) rotate(-90)' : 'translate(0,24) rotate(90)'">
    <path class="tw-tile" d="M-44,-9L-28,0L-44,9ZM-12,-9L-28,0L-12,9Z" />
    <path class="tw-sym thin" d="M-28,0V-14M-34,-14H-22" />
    <rect class="tw-tile" x="-10" y="-6" width="20" height="12" rx="6" />
    <path class="tw-sym thin" d="M14,-6l8,-4M14,0h9M14,6l8,4" />
  </g>
  <Lbl v-if="o === 'h'" :x="x" :at="[x.rot === 180 ? 10 : -10, 34]" :w="x.n.w - 10" name="球阀 + 消音器" st="放气（模拟用气）" />
  <Lbl v-else-if="x.rot" :x="x" :at="[26, x.rot === 270 ? -26 : 22]" a="start" :w="x.n.w / 2 - 30" name="球阀 + 消音器" st="放气（模拟用气）" />
  <Lbl v-else :x="x" :at="[0, 64]" :w="x.n.w" name="球阀 + 消音器" st="放气（模拟用气）" />
</template>
