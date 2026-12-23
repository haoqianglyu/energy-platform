<script setup>
// 总管：一根粗的实心条，颜色跟介质走；名字和压力写在上面（竖图写在右边）
import Lbl from './Lbl.vue'
import { nodeProps } from './common.js'

defineProps(nodeProps)
</script>

<template>
  <g class="tsc-air">
    <rect v-if="o === 'h'" class="tw-hdr tw-pipe-hdr" x="-62" y="-7" width="124" height="14" rx="7" />
    <rect v-else class="tw-hdr tw-pipe-hdr" x="-7" y="-22" width="14" height="44" rx="7" />
  </g>
  <template v-if="o === 'h'">
    <Lbl :x="x" :at="[0, x.pv ? -37 : -17]" :w="x.n.w" val :wrap="false" :st="x.pv?.value != null ? '' : undefined" :al="false" />
    <Lbl v-if="x.alarm" :x="x" :at="[0, 26]" :w="x.n.w" name="" st="" />
  </template>
  <Lbl v-else :x="x" :at="[18, x.pv ? -8 : 4]" a="start" :w="x.n.w / 2 - 22" val :st="x.pv?.value != null ? '' : undefined" />
</template>
