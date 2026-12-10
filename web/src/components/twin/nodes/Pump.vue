<script setup>
// 水泵（坐标式图，冷站）：圆形泵体，里面的三角按出口方向转（x.rot），符号线按状态着色；位号 + 状态、读数、告警写在左边
import Tile from './Tile.vue'
import Lbl from './Lbl.vue'
import { fmtVal, stText } from '../../../twin/state.js'
import { nodeProps, stLabel } from './common.js'

defineProps(nodeProps)
const P = (r, a) => `${(r * Math.cos(a * Math.PI / 180)).toFixed(1)},${(r * Math.sin(a * Math.PI / 180)).toFixed(1)}`
const BLADES = [0, 60, 120, 180, 240, 300].map((a) => `M${P(3.5, a)}Q${P(9, a + 8)} ${P(12.5, a + 48)}`).join('')
const vals = (x) => (x.d?.values || []).filter((v) => v.key !== 'run' && v.key !== 'fault').map((v) => `${fmtVal(v)} ${v.unit === '℃' ? '°C' : v.unit || ''}`).join(' · ')
</script>

<template>
  <Tile :x="x" :w="44" :h="44" :rx="22">
    <!-- 蜗壳 + 出口管嘴（沿出口轴线居中，和接上来的管道对齐）（按出口方向转 x.rot），里面叶轮六片弯叶，叶片按状态着色；运行时叶轮慢转（reduced-motion 不转） -->
    <g :transform="`rotate(${x.rot || 0})`">
      <path class="tw-tile" :class="{ dashed: x.v.st === 'offline' || x.v.st === 'nopoint' }" d="M0,-6.5H28V6.5H0Z" />
      <circle class="tw-tile" r="21" style="stroke:none" />
      <circle class="tw-well" r="15" />
      <g class="tw-imp"><path class="tw-sym tw-blade" :class="`st-${x.alarm ? 'alarm' : x.v.st}`" :d="BLADES" /><circle r="3.2" class="tw-hub" :class="`st-${x.alarm ? 'alarm' : x.v.st}`" /></g>
    </g>
  </Tile>
  <text class="tw-tag" x="-32" y="-10" text-anchor="end">{{ x.dev.tag || x.dev.name }}<tspan class="tw-st" :class="`st-${x.v.st}`" dx="6">{{ stText(stLabel(x.v.label)) }}</tspan></text>
  <text class="tw-val-s" x="-32" y="6" text-anchor="end">{{ vals(x) }}</text>
  <Lbl :x="x" :at="[-32, 22]" a="end" :w="170" name="" tag="" st="" />
</template>
