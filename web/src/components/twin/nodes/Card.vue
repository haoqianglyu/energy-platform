<script setup>
// 通用卡片：配电箱 / 采集模块 / 树莓派 / LoRa 网关 / 插座 / 多读数传感器，以及没有专门图元的类型（冷机、冷却塔…）；最多 4 行读数
import StateIcon from '../StateIcon.vue'
import { fmtVal, tw, RUN_ROW } from '../../../twin/state.js'
import { nodeProps, short, stLabel, fitText, wrapName } from './common.js'

defineProps(nodeProps)
const UNIT_W = 30   // 单位列宽（kWh / kPa / dBm / s 前，12px）
const QSHORT = { BAD_OPEN: '断线', BAD_OVER: '超量程', STALE: '超时', PENDING: '未接入', BAD_COMM: '通讯失败', BAD_CONFIG: '配置错' }
// 水泵（RUN_ROW）：后端按 run 测点判运行 / 停机（不进 values），卡里单列一行「运行状态」，读数取前 3 行
const cardRows = (x) => (x.d?.values || []).slice(0, RUN_ROW.has(x.dev.type) ? 3 : 4).map((v) => ({
  k: v.key, label: v.label, unit: v.unit === 's 前' ? 's 前' : v.unit || '',
  text: v.value == null ? (QSHORT[v.quality] || '—') : typeof v.value === 'string' ? v.value : fmtVal(v, v.unit === 'kW' ? 3 : undefined),
  bad: v.value == null || ['BAD_OPEN', 'BAD_OVER'].includes(v.quality),
})).concat(RUN_ROW.has(x.dev.type) ? [{ k: '_run', label: '运行状态', unit: '', text: stLabel(x.v.label) || '—', bad: !['RUN', 'STOP'].includes(x.d?.state) }] : [])
const ICON = { panel: 'AP', module: 'AI', pump: 'P', gateway: 'GW', lora_gw: 'LG', plug: 'XS', sensor: 'TE', chiller: 'CH', tower: 'CT', water_header: 'WH', zone: 'AHU' }
</script>

<template>
  <rect class="tw-card" :class="`tw-eqc-${x.v.cls}`" :x="-x.n.w / 2 + 6" :y="-x.n.h / 2 + 5" :width="x.n.w - 12" :height="x.n.h - 10" rx="8" />
  <text class="tw-tag" :x="-x.n.w / 2 + 14" :y="-x.n.h / 2 + 22">{{ x.dev.tag || ICON[x.dev.type] || '' }}</text>
  <StateIcon :icon="x.v.icon" :cls="x.v.cls" :x="x.n.w / 2 - 22 - tw(short(stLabel(x.v.label), 8))" :y="-x.n.h / 2 + 18" />
  <text class="tw-st" :class="`tw-c-${x.v.cls}`" :x="x.n.w / 2 - 14" text-anchor="end" :y="-x.n.h / 2 + 22">{{ short(stLabel(x.v.label), 8) }}</text>
  <text v-for="(ln, li) in wrapName(x.dev.name, x.n.w - 28)" :key="li" class="tw-lbl tw-card-name" :x="-x.n.w / 2 + 14" :y="-x.n.h / 2 + 41 + li * 15"><title>{{ x.dev.name }}</title>{{ ln }}</text>
  <g v-for="(r, i) in cardRows(x)" :key="r.k" :transform="`translate(0,${-x.n.h / 2 + 64 + (wrapName(x.dev.name, x.n.w - 28).length - 1) * 15 + i * 16})`">
    <!-- 数值右对齐到固定位置、单位放固定宽度列左对齐（11-12）：卡内各行数字右边缘对齐 -->
    <text class="tw-lbl" :x="-x.n.w / 2 + 14"><title>{{ r.label }}</title>{{ fitText(r.label, x.n.w - 40 - UNIT_W - tw(r.text || '')) }}</text>
    <text class="tw-val-s" :class="{ 'tw-bad': r.bad }" :x="x.n.w / 2 - 14 - UNIT_W" text-anchor="end">{{ r.text }}</text>
    <text v-if="!r.bad && r.unit" class="tw-unit" :x="x.n.w / 2 - 14 - UNIT_W + 4">{{ r.unit }}</text>
  </g>
</template>
