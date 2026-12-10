<script setup>
// 状态图标（SVG 片段，放在 <svg> 里用；界面设计 3.4）：形状区分状态，颜色只是辅助。x/y 为中心。
// st：run 实心圆 / stop 空心环 / alarm、warn 实心三角 / offline 圆 + 斜杠 / nopoint 虚线环 / unknown 灰底「?」/ meas 中性实心圆；
// sev（告警级别）给了就按告警画：严重、警告实心三角，提示空心环
defineProps({ st: String, sev: String, x: { type: Number, default: 0 }, y: { type: Number, default: 0 } })
</script>

<template>
  <g class="tw-ic" :class="sev ? `tw-sev-${sev}` : `st-${st}`" :transform="`translate(${x},${y})`">
    <path v-if="sev ? sev !== 'info' : st === 'alarm' || st === 'warn'" class="f" d="M0,-4.6L4.8,3.8H-4.8Z" />
    <circle v-else-if="sev || st === 'stop'" class="r" r="3.25" />
    <g v-else-if="st === 'offline'" class="r"><circle r="3.25" /><path d="M-2.3,2.3L2.3,-2.3" /></g>
    <circle v-else-if="st === 'nopoint'" class="r d" r="3.25" />
    <g v-else-if="st === 'unknown'"><circle class="f" r="4.4" /><text class="q" y="2.6" text-anchor="middle">?</text></g>
    <circle v-else-if="st" class="f" :r="st === 'meas' ? 3.25 : 4" />
  </g>
</template>

<style>
/* 随组件加载：2D 图、3D 标签、侧边栏共用。状态色同 nodes.css 的 .st-*（3D、侧边栏不加载 nodes.css，这里再给一次） */
.tw-ic.st-run{--s:var(--st-good)}.tw-ic:is(.st-stop,.st-offline,.st-nopoint,.st-unknown){--s:var(--st-off)}.tw-ic.st-alarm{--s:var(--st-crit)}.tw-ic.st-warn{--s:var(--st-warn)}.tw-ic.st-meas{--s:var(--tw-ink2)}
.tw-ic .f{fill:var(--s)}.tw-ic .r{fill:none;stroke:var(--s);stroke-width:1.5;stroke-linecap:round}.tw-ic .r.d{stroke-dasharray:2 2}.tw-ic .q{fill:var(--tw-tile);font:700 7px var(--font-sans)}
.tw-ic.tw-sev-critical{--s:var(--st-crit)}.tw-ic.tw-sev-warning{--s:var(--st-warn)}.tw-ic.tw-sev-info{--s:var(--st-info)}
</style>
