<script setup>
// 单读数传感器（多读数的按通用卡片画，见 isCard）
import { fmtVal } from '../../../twin/state.js'
import { nodeProps, stLabel } from './common.js'

defineProps(nodeProps)
</script>

<template>
  <circle class="tw-bub" :cx="o === 'h' ? -44 : -x.n.w / 2 + 24" cy="0" r="15" />
  <text class="tw-bub-t" :x="o === 'h' ? -44 : -x.n.w / 2 + 24" y="3">{{ (x.dev.tag || 'TE').split('-')[0] }}</text>
  <text class="tw-lbl" :x="o === 'h' ? -24 : -x.n.w / 2 + 46" y="-6">{{ x.dev.name }}</text>
  <text class="tw-val-s" :x="o === 'h' ? -24 : -x.n.w / 2 + 46" y="9">
    <tspan v-for="(v, i) in x.d?.values || []" :key="v.key">{{ i ? ' · ' : '' }}{{ fmtVal(v) }} {{ v.unit }}</tspan>
    <tspan v-if="!(x.d?.values || []).some((v) => v.value != null)" class="tw-nopt"> {{ stLabel(x.v.label) }}</tspan>
  </text>
</template>
