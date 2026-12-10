<script setup>
// 总管 + 压力变送器
import { fmtVal, tw } from '../../../twin/state.js'
import { simStation } from '../../../twin/sim.js'
import { nodeProps, K } from './common.js'

defineProps(nodeProps)
</script>

<template>
  <path class="tw-pipe tw-pipe-hdr" :d="o === 'h' ? 'M-62,0 H62' : 'M0,-22 V22'" />
  <template v-if="o === 'h'">
    <text class="tw-lbl" x="-60" y="-12">{{ x.dev.name }}</text>
    <path class="tw-pipe-thin" d="M0,0 V14" />
    <circle class="tw-bub" cx="0" cy="32" r="18" />
    <text class="tw-bub-t" x="0" y="29">PT</text><text class="tw-bub-t" x="0" y="42">{{ (x.dev.tag || '').replace(/^PT-?/, '') }}</text>
    <template v-if="x.pv">
      <text class="tw-val" x="24" y="30">{{ fmtVal(x.pv) }}<tspan class="tw-unit" dx="4">MPa(G)</tspan></text>
      <g transform="translate(24,48)"><rect class="tw-k" :class="{ 'tw-k-sim': simStation }" x="0" y="-9" :width="tw(K('measured')) + 10" height="17" rx="2" /><text class="tw-k-t" :x="(tw(K('measured')) + 10) / 2" y="4">{{ K('measured') }}</text></g>
    </template>
    <text v-else class="tw-nopt" x="24" y="34">无测点</text>
  </template>
  <template v-else>
    <path class="tw-pipe-thin" d="M0,0 H14" />
    <circle class="tw-bub" cx="30" cy="0" r="15" />
    <text class="tw-bub-t" x="30" y="-2">PT</text><text class="tw-bub-t" x="30" y="9">{{ (x.dev.tag || '').replace(/^PT-?/, '') }}</text>
    <text class="tw-lbl" x="52" y="-12">{{ x.dev.name }}压力</text>
    <text v-if="x.pv" class="tw-val" x="52" y="8">{{ fmtVal(x.pv) }}<tspan class="tw-unit" dx="4">MPa(G)</tspan></text>
    <text class="tw-lbl" x="52" y="25">{{ K('measured') }}</text>
  </template>
</template>
