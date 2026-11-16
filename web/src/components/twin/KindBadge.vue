<script setup>
// 数据性质徽标：实测（实线框）/ 估算（虚线框）/ 示意（点线框、斜体）。形状不同，不只靠颜色。
// 模拟站：「实测」写成「模拟·实测通道」（走的是真实采集链路，源头是模拟器），避免「模拟的怎么是实测」。
import { computed } from 'vue'
import { KIND } from '../../twin/state.js'
import { simStation, kindShort } from '../../twin/sim.js'
const props = defineProps({ kind: String, title: String })
const text = computed(() => kindShort(props.kind, simStation.value))
const tip = computed(() => props.title || (props.kind === 'measured' && simStation.value
  ? '模拟站：数据经与真机相同的采集链路（Modbus → 网关 → MQTT → 数据库）上来，但源头是模拟器' : KIND[props.kind]?.long))
</script>

<template>
  <span class="tw-kb" :class="[`tw-kb-${kind}`, { 'tw-kb-sim': kind === 'measured' && simStation }]" :title="tip">{{ text }}</span>
</template>

<style>
.tw-kb{display:inline-flex;align-items:center;font-size:12px;line-height:16px;padding:0 5px;border:1px solid var(--axisline);color:var(--ink-2);white-space:nowrap;font-weight:400;letter-spacing:0;font-family:var(--font-sans)}
:is([data-theme="light"],[data-theme="warm"]) .tw-kb{border-radius:999px;padding:0 7px}
[data-theme="dark"] .tw-kb{border-radius:2px}
.tw-kb-estimated{border-style:dashed}
.tw-kb-illustrative{border-style:dotted;font-style:italic;color:var(--muted)}
.tw-kb-sim{border-color:color-mix(in srgb,var(--unload) 70%,var(--axisline))}
</style>
