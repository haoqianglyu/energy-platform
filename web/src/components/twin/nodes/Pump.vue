<script setup>
// 水泵（坐标式图，冷站）：圆形泵体，里面的三角按出口方向转（x.rot），符号线按状态着色；名字 + 状态、读数、告警写在左边（最左边那台会把图撑宽时全部写在右边，x.right）；手画管道的图里管道横着穿过泵时（x.up）写在上面、告警在下面，不压在管道上
import Tile from './Tile.vue'
import Lbl from './Lbl.vue'
import { fmtVal, stText } from '../../../twin/state.js'
import { nodeProps, stLabel, nameOf, estMark, unitOf, lostSt, lostVal } from './common.js'

defineProps(nodeProps)
const P = (r, a) => `${(r * Math.cos(a * Math.PI / 180)).toFixed(1)},${(r * Math.sin(a * Math.PI / 180)).toFixed(1)}`
const BLADES = [0, 60, 120, 180, 240, 300].map((a) => `M${P(3.5, a)}Q${P(9, a + 8)} ${P(12.5, a + 48)}`).join('')
const vals = (x) => (x.d?.values || []).filter((v) => v.key !== 'run' && v.key !== 'fault').filter((v) => v.value != null || x.v.st !== 'offline' || lostVal(x, v)).map((v) => `${estMark(v) ? '≈' : ''}${lostVal(x, v) || fmtVal(v)} ${unitOf(v)}`).join(' · ').replace(/(· )上次 /g, '$1')
/** 文字放哪：[x, 名字 y, 读数 y, 告警 y, 对齐] */
const at = (x) => (x.up ? [0, -44, -29, 42, 'middle'] : x.right ? [32, -10, 6, 22, 'start'] : [-32, -10, 6, 22, 'end'])
</script>

<template>
  <Tile :x="x" :w="44" :h="44" :rx="22">
    <!-- 蜗壳 + 出口管嘴（沿出口轴线居中，和接上来的管道对齐）（按出口方向转 x.rot），里面叶轮六片弯叶，叶片按状态着色；运行时叶轮慢转（reduced-motion 不转） -->
    <g :transform="`rotate(${x.rot || 0})`">
      <path class="tw-tile" :class="{ dashed: x.v.st === 'nopoint', lost: x.v.st === 'offline' }" d="M0,-6.5H28V6.5H0Z" />
      <circle class="tw-tile" r="21" style="stroke:none" /><circle v-if="x.v.st === 'offline'" class="tw-hatch" r="21" />
      <circle class="tw-well" r="15" />
      <g class="tw-imp"><path class="tw-sym tw-blade" :class="`st-${x.alarm ? 'alarm' : x.v.st}`" :d="BLADES" /><circle r="3.2" class="tw-hub" :class="`st-${x.alarm ? 'alarm' : x.v.st}`" /></g>
    </g>
  </Tile>
  <text class="tw-tag" :x="at(x)[0]" :y="at(x)[1]" :text-anchor="at(x)[4]">{{ nameOf(x.dev) }}<tspan class="tw-st" :class="`st-${x.v.st}`" dx="6">{{ lostSt(x) || stText(stLabel(x.v.label)) }}</tspan></text>
  <text class="tw-val-s" :x="at(x)[0]" :y="at(x)[2]" :text-anchor="at(x)[4]">{{ vals(x) }}</text>
  <Lbl :x="x" :at="[at(x)[0], at(x)[3]]" :a="at(x)[4]" :w="170" name="" st="" />
</template>
