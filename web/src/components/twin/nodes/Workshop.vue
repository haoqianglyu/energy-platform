<script setup>
// 用气车间（界面设计 3.3）：圆角方块，厂房轮廓图标 +「至××」；有读数（用气量）写在名称下面，没读到时这一行写状态（离线…）。管路终点
import Tile from './Tile.vue'
import Lbl from './Lbl.vue'
import { fmtVal, stText } from '../../../twin/state.js'
import { nodeProps, fitText, fitState, stLabel } from './common.js'

defineProps(nodeProps)
const W = { h: 120, v: 140 }
const num = (v) => fmtVal(v, typeof v.value === 'number' && Math.abs(v.value) >= 1000 ? 0 : undefined)   // 上千的不写小数，不然出方块
</script>

<template>
  <Tile :x="x" :w="W[o]" :h="o === 'h' ? 52 : 44">
    <g :transform="`translate(${-W[o] / 2 + 24},0)`">
      <rect x="-15" y="-15" width="30" height="30" rx="7" class="tw-well" />
      <path d="M-9,9v-11l6,4v-4l6,4v-11h5v18z" class="tw-sym thin" />
    </g>
    <text class="tw-tag" :x="-W[o] / 2 + 46" :y="x.pv ? -3 : 4">{{ fitText(`至${x.dev.name}`, W[o] - 54) }}</text>
    <text v-if="x.pv && x.pv.value == null" class="tw-st" :class="`st-${x.v.st}`" :x="-W[o] / 2 + 46" y="13"><title>{{ stText(stLabel(x.v.label)) }}</title>{{ fitState(stText(stLabel(x.v.label)), W[o] - 54) }}</text>
    <text v-else-if="x.pv" class="tw-val" :x="-W[o] / 2 + 46" y="13">{{ num(x.pv) }}<tspan class="tw-unit" dx="3">{{ x.pv.unit }}</tspan></text>
  </Tile>
  <Lbl :x="x" :at="[0, o === 'h' ? 43 : 37]" :w="x.n.w" name="" tag="" st="" />
</template>
