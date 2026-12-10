<script setup>
// 空压机（横向：电表 + 机组 + 状态 / 功率一行；纵向：位号、功率、状态、读数，下面是机器）
import StateIcon from '../StateIcon.vue'
import { fmtVal, tw } from '../../../twin/state.js'
import { nodeProps, short, stLabel } from './common.js'

defineProps(nodeProps)
const kw = (dev) => (dev.rated_kw ? `${dev.rated_kw} kW` : '')
// 机组标签：位号；没有位号（自动底图、老的默认图）用名称，不显示设备编码
const devLabel = (dev) => dev.tag || short(dev.name, 8) || dev.id
</script>

<template>
  <template v-if="o === 'h'">
    <!-- 电表框离告警框左边线 ≥ 10 px（Fable 4c：黄框边线切「EM-02」） -->
    <rect class="tw-eq" x="-64" y="-11" width="30" height="22" />
    <text class="tw-bub-t" x="-49" y="3">kWh</text>
    <text class="tw-tag-s" x="-49" y="-16" text-anchor="middle">{{ x.dev.meter_tag || 'EM' }}</text>
    <path class="tw-pipe-thin" d="M-34,0 H-29" />
    <circle class="tw-eq" :class="`tw-eqc-${x.v.cls}`" r="28" />
    <path class="tw-eq-l" d="M-24,-14 L26,-7 M-24,14 L26,7" />
    <text class="tw-tag" y="45" text-anchor="middle">{{ devLabel(x.dev) }} · {{ kw(x.dev) }} {{ x.dev.drive_name }}</text>
    <StateIcon :icon="x.v.icon" :cls="x.v.cls" :x="-64" :y="58" />
    <text class="tw-st" :class="`tw-c-${x.v.cls}`" x="-56" y="62">{{ short(stLabel(x.v.label), 7) }}</text>
    <text class="tw-val-s" x="70" y="62" text-anchor="end">{{ fmtVal(x.pv) }}<tspan class="tw-unit"> kW</tspan></text>
  </template>
  <template v-else>
    <!-- 纵向（手机）：位号一行、功率一行，状态、读数，下面是机器 -->
    <text class="tw-tag" y="-60" text-anchor="middle">{{ devLabel(x.dev) }}</text>
    <text class="tw-tag-s" y="-46" text-anchor="middle">{{ kw(x.dev) }}{{ x.dev.drive === 'vsd' ? ' 变频' : '' }}</text>
    <StateIcon :icon="x.v.icon" :cls="x.v.cls" :x="-tw(short(stLabel(x.v.label), 5)) / 2 - 4" :y="-31" />
    <text class="tw-st" :class="`tw-c-${x.v.cls}`" :x="-tw(short(stLabel(x.v.label), 5)) / 2 + 4" y="-27">{{ short(stLabel(x.v.label), 5) }}</text>
    <text class="tw-val-s" y="-11" text-anchor="middle">{{ fmtVal(x.pv) }}<tspan class="tw-unit"> kW</tspan></text>
    <circle class="tw-eq" :class="`tw-eqc-${x.v.cls}`" cy="22" r="22" />
    <path class="tw-eq-l" d="M-19,12 L20,17 M-19,32 L20,27" />
  </template>
</template>
