<script setup>
// 电磁流量计（坐标式图）：仪表圈 FM；读数写在配置给的标签位置（x.lb，自动底图没配就写在圈下面）
import Lbl from './Lbl.vue'
import { fmtVal } from '../../../twin/state.js'
import { nodeProps } from './common.js'

defineProps(nodeProps)
const txt = (x) => { const v = x.d?.values?.find((q) => q.key !== 'run' && q.key !== 'fault'); return `${x.dev.tag || x.dev.name}${v ? ` ${fmtVal(v)} ${v.unit === '℃' ? '°C' : v.unit || ''}` : ''}` }
</script>

<template>
  <circle class="tw-tile" r="16" /><text class="tw-inst" y="3.5" text-anchor="middle">FM</text>
  <text v-if="x.lb" class="tw-val-s" :x="x.lb.at[0] - x.n.x" :y="x.lb.at[1] - x.n.y" :text-anchor="x.lb.anchor">{{ txt(x) }}</text>
  <text v-else class="tw-val-s" y="34" text-anchor="middle">{{ txt(x) }}</text>
  <Lbl :x="x" :at="x.lb ? [x.lb.at[0] - x.n.x, x.lb.at[1] - x.n.y + 16] : [0, 50]" :a="x.lb?.anchor || 'middle'" :w="170" name="" tag="" st="" />
</template>
