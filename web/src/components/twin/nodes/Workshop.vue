<script setup>
// 用气车间（界面设计 3.3）：圆角方块，厂房轮廓图标 +「至××」；有读数（用气量）写在名称下面。管路终点
import Tile from './Tile.vue'
import Lbl from './Lbl.vue'
import { fmtVal } from '../../../twin/state.js'
import { nodeProps, fitText } from './common.js'

defineProps(nodeProps)
const W = { h: 120, v: 140 }
</script>

<template>
  <Tile :x="x" :w="W[o]" :h="o === 'h' ? 52 : 44">
    <g :transform="`translate(${-W[o] / 2 + 24},0)`">
      <rect x="-15" y="-15" width="30" height="30" rx="7" class="tw-well" />
      <path d="M-9,9v-11l6,4v-4l6,4v-11h5v18z" class="tw-sym thin" />
    </g>
    <text class="tw-tag" :x="-W[o] / 2 + 46" :y="x.pv ? -3 : 4">{{ fitText(`至${x.dev.name}`, W[o] - 54) }}</text>
    <text v-if="x.pv" class="tw-val" :x="-W[o] / 2 + 46" y="13">{{ fmtVal(x.pv) }}<tspan class="tw-unit" dx="3">{{ x.pv.unit }}</tspan></text>
  </Tile>
  <Lbl :x="x" :at="[0, o === 'h' ? 43 : 37]" :w="x.n.w" name="" tag="" st="" />
</template>
