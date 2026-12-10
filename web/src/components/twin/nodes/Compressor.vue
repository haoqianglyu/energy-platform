<script setup>
// 空压机（界面设计 3.3）：132 × 84 圆角卡片，左侧状态色竖条、圆里两条收拢的线（符号线按状态着色），右边功率读数 + 额定 / 驱动；
// 名称 + 位号、状态（告警）写在下方。手机（纵向）三台一排：卡片小一号，名称和状态写在上方
import Tile from './Tile.vue'
import Lbl from './Lbl.vue'
import { fmtVal } from '../../../twin/state.js'
import { nodeProps } from './common.js'

defineProps(nodeProps)
const sub = (dev) => [dev.rated_kw ? `${dev.rated_kw} kW` : '', dev.drive_name || (dev.drive === 'vsd' ? '变频' : '')].filter(Boolean).join(' ')
// 手机一排三台，名称省掉「空压机」（「1#」+ 位号，同设计稿）；名称就是设备编码时只写位号
const vName = (dev) => (!dev.tag ? undefined : [dev.id, dev.device].includes(dev.name) ? '' : (dev.name || '').replace('空压机', '').trim())
const G = { h: { w: 132, h: 84, cy: 0, r: 18 }, v: { w: 86, h: 56, cy: 20, r: 12 } }
</script>

<template>
  <Tile :x="x" :w="G[o].w" :h="G[o].h" :cy="G[o].cy" accent>
    <g :transform="`translate(${-G[o].w / 2 + (o === 'h' ? 13 : 10) + G[o].r},0)`">
      <circle :r="G[o].r" class="tw-well" />
      <path :d="`M${-G[o].r + 4},${-G[o].r * 0.55}L${G[o].r - 3},${-G[o].r * 0.22}M${-G[o].r + 4},${G[o].r * 0.55}L${G[o].r - 3},${G[o].r * 0.22}`" class="tw-sym" :class="`st-${x.v.st}`" />
      <circle :r="G[o].r" class="tw-sym" />
    </g>
    <g :transform="`translate(${-G[o].w / 2 + (o === 'h' ? 21 : 17) + G[o].r * 2},0)`">
      <text class="tw-val" :class="{ big: o === 'h', dim: x.v.st !== 'run' }" :y="o === 'h' ? -3 : 1">{{ fmtVal(x.pv) }}</text>
      <text class="tw-unit" :y="o === 'h' ? 12 : 15">kW<tspan v-if="o === 'h' && x.dev.meter_tag"> · {{ x.dev.meter_tag }}</tspan></text>
      <text v-if="o === 'h' && sub(x.dev)" class="tw-unit" y="27">{{ sub(x.dev) }}</text>
    </g>
  </Tile>
  <Lbl v-if="o === 'h'" :x="x" :at="[0, 61]" :w="x.n.w" />
  <Lbl v-else :x="x" :at="[0, -36]" :w="x.n.w - 2" :name="vName(x.dev)" />
</template>
