<script setup>
// 联控柜：一期不接入，不画信号线
import { tw } from '../../../twin/state.js'
import { nodeProps } from './common.js'

const props = defineProps(nodeProps)
const ctlNote = (x) => `${x.dev.tag} · 一期未接入（不读设定值）`
// 居中文字贴图边时往里挪，左右各留 ≥ 24px（Fable 10：CP-01 首字被左缘裁掉）；gw = 0（坐标式图）不挪
const EDGE = 28
const edgeDx = (s, px = 12) => {
  if (!props.gw) return 0
  const hw = tw(s, px) / 2, L = props.x.n.x - hw - EDGE, R = props.gw - EDGE - (props.x.n.x + hw)
  return L < 0 ? -L : R < 0 ? R : 0
}
</script>

<template>
  <rect class="tw-eq tw-ctl" x="-45" :y="o === 'h' ? -15 : -26" width="90" height="30" />
  <text class="tw-ctl-t" :y="o === 'h' ? 4 : -7" text-anchor="middle">{{ x.dev.name }}</text>
  <text class="tw-nopt" :x="edgeDx(ctlNote(x))" :y="o === 'h' ? 30 : 22" text-anchor="middle">{{ ctlNote(x) }}</text>
</template>
