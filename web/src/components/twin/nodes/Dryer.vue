<script setup>
// 冷干机（界面设计 3.3）：圆角方块，左侧状态色竖条、雪花图标，右边主读数（露点；没有测点写「—」）。手机合并行里是小图标
import Tile from './Tile.vue'
import Lbl from './Lbl.vue'
import { fmtVal } from '../../../twin/state.js'
import { nodeProps } from './common.js'

defineProps(nodeProps)
const G = { h: { w: 116, h: 84 }, v: { w: 96, h: 64 } }
// 没有测点：只有图标，卡片窄一号（管道接口在卡片里面，不会露缝）
const gw = (x, o) => (x.pv ? G[o].w : o === 'h' ? 84 : 64)
const snow = (s) => `M0,${-s}v${2 * s}M${-0.87 * s},${-s / 2}l${1.73 * s},${s}M${-0.87 * s},${s / 2}l${1.73 * s},${-s}`
</script>

<template>
  <template v-if="x.n.mini">
    <Tile :x="x" :w="28" :h="24" :rx="6"><path :d="snow(7)" class="tw-sym thin" /></Tile>
    <text class="tw-chip-t" y="30" text-anchor="middle">{{ x.dev.tag }}</text>
  </template>
  <template v-else>
    <Tile :x="x" :w="gw(x, o)" :h="G[o].h" accent>
      <g :transform="`translate(${x.pv ? -G[o].w / 2 + (o === 'h' ? 32 : 28) : 4},0)`">
        <rect :x="o === 'h' ? -18 : -15" :y="o === 'h' ? -18 : -15" :width="o === 'h' ? 36 : 30" :height="o === 'h' ? 36 : 30" rx="8" class="tw-well" />
        <path :d="snow(o === 'h' ? 12 : 10)" class="tw-sym" :class="`st-${x.v.st}`" />
      </g>
      <text v-if="x.pv" class="tw-val big" :class="{ dim: x.pv.value == null }" :x="-G[o].w / 2 + (o === 'h' ? 58 : 50)" y="3">{{ fmtVal(x.pv) }}</text>
      <text v-if="x.pv?.unit" class="tw-unit" :x="-G[o].w / 2 + (o === 'h' ? 58 : 50)" y="17">{{ x.pv.unit }}</text>
    </Tile>
    <Lbl v-if="o === 'h'" :x="x" :at="[0, 61]" :w="x.n.w" />
    <Lbl v-else :x="x" :at="[gw(x, 'v') / 2 + 12, -4]" a="start" :w="x.n.w / 2 - gw(x, 'v') / 2 - 16" />
  </template>
</template>
