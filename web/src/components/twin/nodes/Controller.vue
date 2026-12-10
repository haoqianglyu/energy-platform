<script setup>
// 联控柜：一期不接入（虚线框，不画信号线）；告警写在框下方的状态行，不压框（PR-5b 验收 1）
import Tile from './Tile.vue'
import Lbl from './Lbl.vue'
import { nodeProps } from './common.js'

defineProps(nodeProps)
</script>

<template>
  <Tile :x="x" :w="170" :h="48">
    <rect x="-75" y="-15" width="30" height="30" rx="7" class="tw-well" />
    <path d="M-66,-8h12v16h-12zM-66,-2h12M-63,3h2M-58,3h2" class="tw-sym thin" />
    <text class="tw-tag" x="-36" y="-3">{{ x.dev.name }}</text>
    <text class="tw-unit" x="-36" y="12">一期未接入 · 不读设定值</text>
  </Tile>
  <Lbl :x="x" :at="[0, 43]" :w="x.n.w" name="" st="" />
</template>
