<script setup>
// 用气车间（管路终点）：横图是横卡（名字、状态、用气量）；竖图矮一号
import UnitCard from './UnitCard.vue'
import { nodeProps } from './common.js'

defineProps(nodeProps)
const big = (x) => (typeof x.pv?.value === 'number' && Math.abs(x.pv.value) >= 1000 ? 0 : undefined)   // 上千的不写小数，不然出方块
</script>

<template>
  <UnitCard :x="x" :w="o === 'h' ? (x.n.c ? x.n.w : 132) : 140" :h="56" :dp="big(x)" />
</template>
