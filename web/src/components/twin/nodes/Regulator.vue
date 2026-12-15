<script setup>
// 调压过滤器（带机械压力表，无测点）：管道穿过的阀头 + 上方机械表
import Tile from './Tile.vue'
import Lbl from './Lbl.vue'
import { nodeProps } from './common.js'

defineProps(nodeProps)
</script>

<template>
  <g :transform="o === 'h' ? (x.rot === 180 ? 'scale(-1,1)' : null) : 'rotate(90)'">
    <Tile :x="x" :w="40" :h="20" :rx="5"><path d="M-9,5L9,-5M-3,-5h12v4" class="tw-sym thin" /></Tile>
    <path class="tw-sym thin" d="M0,-10V-22" /><circle class="tw-tile" cy="-31" r="9" /><path class="tw-sym thin" d="M0,-31l4,-5" />
  </g>
  <Lbl v-if="o === 'h'" :x="x" :at="[0, 30]" :w="x.n.w" st="机械表 · 无测点" />
  <Lbl v-else :x="x" :at="[48, -4]" a="start" :w="x.n.w / 2 - 52" st="机械表 · 无测点" />
</template>
