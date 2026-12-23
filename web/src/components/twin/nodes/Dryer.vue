<script setup>
// 干燥机：横图是横卡（UnitCard，名字、状态、一个数；没有数据只写名字、虚线框）；竖图是雪花图标 + 右边的字。手机合并行里是小图标
import Tile from './Tile.vue'
import Lbl from './Lbl.vue'
import UnitCard from './UnitCard.vue'
import { fmtVal } from '../../../twin/state.js'
import { nodeProps, fitText, nameOf, unitOf, estMark } from './common.js'

defineProps(nodeProps)
const gw = (x) => (x.pv ? 96 : 64)   // 竖图没有测点：只有图标，卡片窄一号
const snow = (s) => `M0,${-s}v${2 * s}M${-0.87 * s},${-s / 2}l${1.73 * s},${s}M${-0.87 * s},${s / 2}l${1.73 * s},${-s}`
</script>

<template>
  <template v-if="x.n.mini">
    <Tile :x="x" :w="28" :h="24" :rx="6"><path :d="snow(7)" class="tw-sym thin" /></Tile>
    <text class="tw-mini-t" y="27" text-anchor="middle">{{ fitText(nameOf(x.dev), x.n.w) }}</text>
  </template>
  <UnitCard v-else-if="o === 'h'" :x="x" :w="x.n.c ? x.n.w : 124" :h="x.n.c ? 56 : 64" />
  <template v-else>
    <Tile :x="x" :w="gw(x)" :h="64" accent>
      <g :transform="`translate(${x.pv ? -20 : 4},0)`">
        <rect x="-15" y="-15" width="30" height="30" rx="8" class="tw-well" />
        <path :d="snow(10)" class="tw-sym" :class="`st-${x.v.st}`" />
      </g>
      <text v-if="x.pv" class="tw-val sm" :class="{ dim: x.pv.value == null }" x="2" y="1">{{ estMark(x.pv) ? '≈' : '' }}{{ fmtVal(x.pv) }}</text>
      <text v-if="unitOf(x.pv)" class="tw-unit" x="2" y="16">{{ unitOf(x.pv) }}</text>
    </Tile>
    <Lbl :x="x" :at="[gw(x) / 2 + 12, -4]" a="start" :w="x.n.w / 2 - gw(x) / 2 - 16" fit />
  </template>
</template>
