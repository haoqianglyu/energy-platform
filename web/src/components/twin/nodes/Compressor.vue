<script setup>
// 空压机：横图是横卡（UnitCard，名字、状态、功率）；竖图一排三台，卡片小一号，名字和状态写在上方
import Tile from './Tile.vue'
import Lbl from './Lbl.vue'
import UnitCard from './UnitCard.vue'
import { fmtVal, NARROW_TILE } from '../../../twin/state.js'
import { nodeProps, estMark } from './common.js'

defineProps(nodeProps)
// 一格宽 < NARROW_TILE（360 宽手机）时卡片宽 min(86, 格宽 − 6)、圆 r12 → r10、左内边距 10 → 8；字号不变
const geo = (x) => (x.n.w < NARROW_TILE ? { w: Math.min(86, x.n.w - 6), h: 56, cy: 20, r: 10, pad: 8 } : { w: 86, h: 56, cy: 20, r: 12, pad: 10 })
</script>

<template>
  <UnitCard v-if="o === 'h'" :x="x" :w="x.n.c ? x.n.w : 132" big />
  <template v-else>
    <template v-for="G in [geo(x)]" :key="'g'">
      <Tile :x="x" :w="G.w" :h="G.h" :cy="G.cy" accent>
        <g :transform="`translate(${-G.w / 2 + G.pad + G.r},0)`">
          <circle :r="G.r" class="tw-well" />
          <path :d="`M${-G.r + 4},${-G.r * 0.55}L${G.r - 3},${-G.r * 0.22}M${-G.r + 4},${G.r * 0.55}L${G.r - 3},${G.r * 0.22}`" class="tw-sym" :class="`st-${x.v.st}`" />
          <circle :r="G.r" class="tw-sym" />
        </g>
        <g :transform="`translate(${-G.w / 2 + G.pad + 7 + G.r * 2},0)`">
          <text class="tw-val sm" :class="{ dim: x.v.st !== 'run' }" y="1">{{ estMark(x.pv) ? '≈' : '' }}{{ fmtVal(x.pv) }}</text>
          <text class="tw-unit" y="16">kW</text>
        </g>
      </Tile>
    </template>
    <Lbl :x="x" :at="[0, -36]" :w="x.n.w - 2" fit />
  </template>
</template>
