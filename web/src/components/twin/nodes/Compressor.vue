<script setup>
// 空压机（界面设计 3.3）：132 × 84 圆角卡片，左侧状态色竖条、圆里两条收拢的线（符号线按状态着色），右边功率读数 + 额定 / 驱动；
// 名称 + 位号、状态（告警）写在下方。手机（纵向）三台一排：卡片小一号，名称和状态写在上方
import Tile from './Tile.vue'
import Lbl from './Lbl.vue'
import { fmtVal, NARROW_TILE } from '../../../twin/state.js'
import { nodeProps } from './common.js'

defineProps(nodeProps)
const sub = (dev) => [dev.rated_kw ? `${dev.rated_kw} kW` : '', dev.drive_name || (dev.drive === 'vsd' ? '变频' : '')].filter(Boolean).join(' ')
// 手机一排三台，名称省掉「空压机」（「1#」+ 位号，同设计稿）；名称就是设备编码时只写位号
const vName = (dev) => (!dev.tag ? undefined : [dev.id, dev.device].includes(dev.name) ? '' : (dev.name || '').replace('空压机', '').trim())
const G0 = { h: { w: 132, h: 84, cy: 0, r: 18, pad: 13 }, v: { w: 86, h: 56, cy: 20, r: 12, pad: 10 } }
// 窄手机（计划 §9.3 第 2 条）：一格宽 < NARROW_TILE 时卡片宽 min(86, 格宽 − 6)、圆 r12 → r10、左内边距 10 → 8；功率字号不变
const narrowV = (x, o) => o === 'v' && x.n.w < NARROW_TILE
const geo = (x, o) => (narrowV(x, o) ? { ...G0.v, w: Math.min(G0.v.w, x.n.w - 6), r: 10, pad: 8 } : G0[o])
</script>

<template>
  <template v-for="G in [geo(x, o)]" :key="'g'">
    <Tile :x="x" :w="G.w" :h="G.h" :cy="G.cy" accent>
      <g :transform="`translate(${-G.w / 2 + G.pad + G.r},0)`">
        <circle :r="G.r" class="tw-well" />
        <path :d="`M${-G.r + 4},${-G.r * 0.55}L${G.r - 3},${-G.r * 0.22}M${-G.r + 4},${G.r * 0.55}L${G.r - 3},${G.r * 0.22}`" class="tw-sym" :class="`st-${x.v.st}`" />
        <circle :r="G.r" class="tw-sym" />
      </g>
      <g :transform="`translate(${-G.w / 2 + G.pad + (o === 'h' ? 8 : 7) + G.r * 2},0)`">
        <text class="tw-val" :class="{ big: o === 'h', dim: x.v.st !== 'run' }" :y="o === 'h' ? -3 : 1">{{ fmtVal(x.pv) }}</text>
        <text class="tw-unit" :y="o === 'h' ? 12 : 15">kW<tspan v-if="o === 'h' && x.dev.meter_tag"> · {{ x.dev.meter_tag }}</tspan></text>
        <text v-if="o === 'h' && sub(x.dev)" class="tw-unit" y="27">{{ sub(x.dev) }}</text>
      </g>
    </Tile>
  </template>
  <Lbl v-if="o === 'h'" :x="x" :at="[0, 61]" :w="x.n.w" />
  <!-- 窄手机：名称行只留「1#」，位号不写（点开侧栏能看到）；状态行照旧 -->
  <Lbl v-else :x="x" :at="[0, -36]" :w="x.n.w - 2" :name="narrowV(x, o) ? vName(x.dev) || x.dev.tag : vName(x.dev)" :tag="narrowV(x, o) ? '' : undefined" />
</template>
