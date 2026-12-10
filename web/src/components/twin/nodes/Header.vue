<script setup>
// 总管（界面设计 3.3）：一根粗的实心条，颜色跟介质走（压缩空气）；压力变送器是仪表圈（PT 101），细线引到总管，读数写在旁边
import Lbl from './Lbl.vue'
import { nodeProps, K } from './common.js'

defineProps(nodeProps)
const num = (x) => (x.dev.tag || '').replace(/^PT-?/, '')
</script>

<template>
  <g class="tsc-air">
    <rect v-if="o === 'h'" class="tw-hdr tw-pipe-hdr" x="-62" y="-7" width="124" height="14" rx="7" />
    <rect v-else class="tw-hdr tw-pipe-hdr" x="-7" y="-22" width="14" height="44" rx="7" />
  </g>
  <template v-if="o === 'h'">
    <template v-if="x.pv">
      <path class="tw-sym thin" d="M0,-7V-26" /><circle class="tw-tile" cy="-42" r="16" />
      <text class="tw-inst" y="-43" text-anchor="middle">PT</text><text class="tw-inst sm" y="-33" text-anchor="middle">{{ num(x) }}</text>
      <Lbl :x="x" :at="[22, -44]" a="start" :w="x.n.w / 2 - 22" name="" tag="" val kind st="" :al="false" />
    </template>
    <Lbl :x="x" :at="[0, 26]" :w="x.n.w" tag="" :st="x.pv ? '' : undefined" />
  </template>
  <template v-else>
    <template v-if="x.pv">
      <path class="tw-sym thin" d="M7,0H15" /><circle class="tw-tile" cx="30" r="15" />
      <text class="tw-inst" x="30" y="-1" text-anchor="middle">PT</text><text class="tw-inst sm" x="30" y="9" text-anchor="middle">{{ num(x) }}</text>
    </template>
    <Lbl :x="x" :at="[x.pv ? 52 : 18, -10]" a="start" :w="x.n.w / 2 - 56" :name="`${x.dev.name}压力`" tag="" val :st="x.pv ? K(x.pv.kind || 'measured') : undefined" />
  </template>
</template>
