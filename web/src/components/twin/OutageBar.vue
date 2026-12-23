<script setup>
// 整站断数的提示条，两种原因字不一样：看的人连不上平台「连不上平台 3 分钟，下面是 14:02 的最后读数」（带「立即重试」）；
// 现场网关没上报「网关 3 分钟没上报，下面是 …」
import { durText } from '../../twin/state.js'
import { hhmm } from '../../format.js'
defineProps({ outage: { type: Object, required: true }, cleared: Boolean })   // cleared：这一屏没有留着读数（3D 断连时清空），不说「下面是…」；后端没给上次读数（outage.none）时同样不说
defineEmits(['retry'])
const dur = (s) => (s == null ? '超过 1 小时' : s < 60 ? `${Math.round(s)} 秒` : durText(s))
</script>

<template>
  <div class="twin-outage" role="alert" data-testid="twin-outage">
    <span>{{ outage.net ? `连不上平台 ${dur(outage.s)}` : `网关 ${dur(outage.s)}没上报` }}<template v-if="outage.at">，{{ cleared || outage.none ? `最后读数是 ${hhmm(outage.at)} 的` : `下面是 ${hhmm(outage.at)} 的最后读数` }}</template></span>
    <button v-if="outage.net" type="button" @click="$emit('retry')">立即重试</button>
  </div>
</template>

<style>
.twin-outage{display:flex;align-items:center;gap:8px;padding:6px 12px;border-radius:8px;font-size:13px;font-weight:600;color:var(--ui-warning-ink);background:color-mix(in srgb,var(--ui-warning) 18%,transparent)}
.twin-outage button{margin-left:auto;padding:3px 10px;border:1px solid currentColor;border-radius:6px;font-size:12px;font-weight:500;min-height:28px}
@media (max-width:600px){.twin-outage button{min-height:40px}}
</style>
