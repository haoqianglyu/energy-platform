<script setup>
// 总管：一根粗的实心条，颜色跟介质走；名字和压力写在上面（竖图写在右边）
import Lbl from './Lbl.vue'
import StateIcon from '../StateIcon.vue'
import { tw } from '../../../twin/state.js'
import { nodeProps, noteW } from './common.js'

defineProps(nodeProps)
const hw = (x) => (x.n.c ? 35 : 62)
// 自动排布图里总管窄：压降靠着总管出口那头对齐、往进口那头伸，不碰出口的竖管。x0：文字对齐点
const side = (x) => (x.n.flip ? -1 : 1)
const at = (x, o) => (o !== 'h' ? { x: 0, a: 'start' } : x.n.c ? { x: side(x) * (hw(x) + 6), a: x.n.flip ? 'start' : 'end' } : { x: 0, a: 'middle' })
</script>

<template>
  <g class="tsc-air" :class="{ 'tw-hdr-lost': x.v.st === 'offline' }">
    <rect v-if="o === 'h'" class="tw-hdr tw-pipe-hdr" :x="-hw(x)" :y="x.n.c ? -8 : -7" :width="hw(x) * 2" :height="x.n.c ? 16 : 14" :rx="x.n.c ? 8 : 7" />
    <rect v-else class="tw-hdr tw-pipe-hdr" x="-7" y="-22" width="14" height="44" rx="7" />
  </g>
  <template v-if="o === 'h'">
    <Lbl :x="x" :at="[0, x.v.st === 'offline' ? -50 : x.pv ? -37 : -17]" :w="x.n.lw || x.n.w" val :wrap="false" :st="x.pv?.value != null ? '' : undefined" :al="false" />
    <Lbl v-if="x.alarm" :x="x" :at="[0, 26]" :w="x.n.w" name="" st="" />
  </template>
  <Lbl v-else :x="x" :at="[18, x.pv ? -8 : 4]" a="start" :w="x.n.w / 2 - 22" val :st="x.pv?.value != null ? '' : undefined" />
  <!-- 压降：比湿罐低多少；超过阈值用警告色，写滤芯可能堵。转成竖着的总管（手工图）写在右边的字下面 -->
  <g v-if="x.drop && !(x.alarm && x.alarm.severity !== 'info')" class="tw-drop" :transform="o === 'h' ? null : `translate(18,${x.alarm ? 20 : 4})`">
    <StateIcon v-if="x.drop.warnText" sev="warning" :x="o !== 'h' ? 4 : !x.n.c ? -tw(x.drop.text) / 2 - 3 : x.n.flip ? at(x, o).x + 4 : at(x, o).x - noteW(x.drop.text) - 11" :y="22" />
    <text class="tw-drop-t" :class="{ warn: x.drop.warnText }" :x="at(x, o).x + (!x.drop.warnText ? 0 : o !== 'h' ? 13 : !x.n.c ? 5 : x.n.flip ? 13 : 0)" y="26" :text-anchor="at(x, o).a">{{ x.drop.text }}</text>
    <text v-if="x.drop.warnText" class="tw-drop-t warn" :x="at(x, o).x || null" y="42" :text-anchor="at(x, o).a">{{ x.drop.warnText }}</text>
  </g>
</template>
