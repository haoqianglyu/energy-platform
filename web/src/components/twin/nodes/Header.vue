<script setup>
// 总管：一根粗的实心条，颜色跟介质走；名字和压力写在上面（竖图写在右边）
import Lbl from './Lbl.vue'
import StateIcon from '../StateIcon.vue'
import { tw } from '../../../twin/state.js'
import { nodeProps } from './common.js'

defineProps(nodeProps)
const hw = (x) => (x.n.c ? 36 : 62)
</script>

<template>
  <g class="tsc-air" :class="{ 'tw-hdr-lost': x.v.st === 'offline' }">
    <rect v-if="o === 'h'" class="tw-hdr tw-pipe-hdr" :x="-hw(x)" :y="x.n.c ? -8 : -7" :width="hw(x) * 2" :height="x.n.c ? 16 : 14" :rx="x.n.c ? 8 : 7" />
    <rect v-else class="tw-hdr tw-pipe-hdr" x="-7" y="-22" width="14" height="44" rx="7" />
  </g>
  <template v-if="o === 'h'">
    <Lbl :x="x" :at="[0, x.v.st === 'offline' ? -50 : x.pv ? -37 : -17]" :w="x.n.w" val :wrap="false" :st="x.pv?.value != null ? '' : undefined" :al="false" />
    <Lbl v-if="x.alarm" :x="x" :at="[0, 26]" :w="x.n.w" name="" st="" />
  </template>
  <Lbl v-else :x="x" :at="[18, x.pv ? -8 : 4]" a="start" :w="x.n.w / 2 - 22" val :st="x.pv?.value != null ? '' : undefined" />
  <!-- 压降：比湿罐低多少；超过阈值用警告色，写滤芯可能堵。转成竖着的总管（手工图）写在右边的字下面 -->
  <g v-if="x.drop && !(x.alarm && x.alarm.severity !== 'info')" class="tw-drop" :transform="o === 'h' ? null : `translate(18,${x.alarm ? 20 : 4})`">
    <StateIcon v-if="x.drop.warnText" sev="warning" :x="o === 'h' ? -tw(x.drop.text) / 2 - 3 : 4" :y="22" />
    <text class="tw-drop-t" :class="{ warn: x.drop.warnText }" :x="!x.drop.warnText ? 0 : o === 'h' ? 5 : 13" y="26" :text-anchor="o === 'h' ? 'middle' : 'start'">{{ x.drop.text }}</text>
    <text v-if="x.drop.warnText" class="tw-drop-t warn" y="42" :text-anchor="o === 'h' ? 'middle' : 'start'">{{ x.drop.warnText }}</text>
  </g>
</template>
