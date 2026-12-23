<script setup>
// 单读数传感器（多读数的按通用卡片画，见 isCard）：仪表圈写类型（TE），名称和读数写在右边
import Lbl from './Lbl.vue'
import { fmtVal } from '../../../twin/state.js'
import { nodeProps, stLabel, unitOf, estMark, lostSt, lostVal } from './common.js'

defineProps(nodeProps)
const cx = (x, o) => -x.n.w / 2 + 24
const vals = (x) => (x.d?.values || []).map((v) => `${estMark(v) ? '≈' : ''}${fmtVal(v)} ${unitOf(v)}`).join(' · ')
</script>

<template>
  <circle class="tw-tile" :class="{ dashed: x.v.st === 'nopoint', lost: x.v.st === 'offline' }" :cx="cx(x, o)" r="15" />
  <circle v-if="x.v.st === 'offline'" class="tw-hatch" :cx="cx(x, o)" r="15" />
  <text class="tw-inst" :x="cx(x, o)" y="4.5" text-anchor="middle">{{ (x.dev.tag || 'TE').split('-')[0] }}</text>
  <Lbl :x="x" :at="[cx(x, o) + 22, -5]" a="start" :w="x.n.w - 50" :st="(x.d?.values || []).some((v) => v.value != null) ? vals(x) : lostSt(x) ? [lostSt(x, 72), lostVal(x, x.d.values?.[0])].filter(Boolean).join(' · ') : stLabel(x.v.label)" />
</template>
