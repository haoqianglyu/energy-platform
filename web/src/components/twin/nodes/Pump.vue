<script setup>
// 水泵（坐标式图，冷站）：圆形泵体，里面的三角按出口方向转（x.rot），符号线按状态着色；位号 + 状态、读数、告警写在左边
import Tile from './Tile.vue'
import Lbl from './Lbl.vue'
import { fmtVal, stText } from '../../../twin/state.js'
import { nodeProps, stLabel } from './common.js'

defineProps(nodeProps)
const vals = (x) => (x.d?.values || []).filter((v) => v.key !== 'run' && v.key !== 'fault').map((v) => `${fmtVal(v)} ${v.unit || ''}`).join(' · ')
</script>

<template>
  <Tile :x="x" :w="44" :h="44" :rx="22">
    <path class="tw-sym" :class="`st-${x.alarm ? 'alarm' : x.v.st}`" :transform="`rotate(${x.rot || 0})`" d="M-8,-10 L12,0 L-8,10 Z" />
  </Tile>
  <text class="tw-tag" x="-32" y="-10" text-anchor="end">{{ x.dev.tag || x.dev.name }}<tspan class="tw-st" :class="`st-${x.v.st}`" dx="6">{{ stText(stLabel(x.v.label)) }}</tspan></text>
  <text class="tw-val-s" x="-32" y="6" text-anchor="end">{{ vals(x) }}</text>
  <Lbl :x="x" :at="[-32, 22]" a="end" :w="170" name="" tag="" st="" />
</template>
