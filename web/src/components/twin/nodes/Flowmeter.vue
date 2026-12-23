<script setup>
// 电磁流量计（坐标式图）：仪表圈 FM；读数写在配置给的标签位置（x.lb，自动底图没配就写在圈下面）
import Lbl from './Lbl.vue'
import { fmtVal } from '../../../twin/state.js'
import { nodeProps, nameOf, estMark, unitOf, lostSt, lostVal } from './common.js'

defineProps(nodeProps)
const txt = (x) => { const v = x.d?.values?.find((q) => q.key !== 'run' && q.key !== 'fault'); return v && x.v.st !== 'nopoint' ? (v.value == null && lostSt(x) && !lostVal(x, v) ? nameOf(x.dev) : `${estMark(v) ? '≈' : ''}${lostVal(x, v) || fmtVal(v)} ${unitOf(v)}`) : nameOf(x.dev) }   // 有读数只写数：圈里的 FM 和单位已经说明是流量
</script>

<template>
  <circle class="tw-tile" :class="{ dashed: x.v.st === 'nopoint' }" r="16" /><circle v-if="x.v.st === 'offline'" class="tw-hatch" r="16" /><text class="tw-inst" y="4.5" text-anchor="middle">FM</text>
  <text v-if="x.lb" class="tw-val-s" :x="x.lb.at[0] - x.n.x" :y="x.lb.at[1] - x.n.y" :text-anchor="x.lb.anchor">{{ txt(x) }}</text>
  <text v-else class="tw-val-s" y="34" text-anchor="middle">{{ txt(x) }}</text>
  <Lbl :x="x" :at="x.lb ? [x.lb.at[0] - x.n.x, x.lb.at[1] - x.n.y + 16] : [0, 50]" :a="x.lb?.anchor || 'middle'" :w="170" name="" :st="lostSt(x)" />
</template>
