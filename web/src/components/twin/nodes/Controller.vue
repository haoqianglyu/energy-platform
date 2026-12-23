<script setup>
// 联控柜：没接数据（虚线框），只写名字；有告警时状态行写在框下方
import Tile from './Tile.vue'
import Lbl from './Lbl.vue'
import { nodeProps, fitText, nameOf } from './common.js'

defineProps(nodeProps)
</script>

<template>
  <Tile :x="x" :w="o === 'h' ? 170 : Math.min(170, x.n.w - 8)" :h="48">
    <rect x="-75" y="-15" width="30" height="30" rx="7" class="tw-well" />
    <path d="M-66,-8h12v16h-12zM-66,-2h12M-63,3h2M-58,3h2" class="tw-sym thin" />
    <text class="tw-tag" x="-36" y="4.5">{{ fitText(nameOf(x.dev), 114, 13) }}</text>
  </Tile>
  <Lbl :x="x" :at="[0, 43]" :w="x.n.w" name="" st="" />
</template>
