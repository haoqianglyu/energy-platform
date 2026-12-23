<script setup>
// 状态图标（SVG 片段，放在 <svg> 里用；界面设计 3.4）：形状区分状态，颜色只是辅助。x/y 为中心。
// st：run 实心圆 / unload 空心圆 / stop 空心方 / alarm 实心三角 / warn 空心三角 / offline 圆 + 斜杠 / nopoint 虚线环 / unknown 灰底「?」/ meas 中性实心圆；
// sev（告警级别）给了就按告警画：严重实心三角、警告空心三角、提示圈里一个 i
defineProps({ st: String, sev: String, x: { type: Number, default: 0 }, y: { type: Number, default: 0 } })
</script>

<template>
  <g class="tw-ic" :class="sev ? `tw-sev-${sev}` : `st-${st}`" :transform="`translate(${x},${y})`">
    <path v-if="sev === 'warning' || (!sev && st === 'warn')" class="r" d="M0,-4L4.2,3.4H-4.2Z" stroke-linejoin="round" />
    <path v-else-if="sev ? sev !== 'info' : st === 'alarm'" class="f" d="M0,-4.6L4.8,3.8H-4.8Z" />
    <g v-else-if="sev" class="r"><circle r="4.4" /><path d="M0,-.4V2.2M0,-2.2v.1" /></g>
    <circle v-else-if="st === 'unload'" class="r" r="3.4" style="stroke-width:2" />
    <rect v-else-if="st === 'stop'" class="r" x="-3.3" y="-3.3" width="6.6" height="6.6" rx="1.2" />
    <g v-else-if="st === 'offline'" class="r"><circle r="3.25" /><path d="M-2.3,2.3L2.3,-2.3" /></g>
    <circle v-else-if="st === 'nopoint'" class="r d" r="3.25" />
    <g v-else-if="st === 'unknown'"><circle class="f" r="4.4" /><path class="q" d="M-1.5,-1.1a1.5,1.5 0 1 1 2.1,1.4q-.6,.3 -.6,.9M0,2.7v.1" /></g>
    <circle v-else-if="st" class="f" :r="st === 'meas' ? 3.25 : 4" />
  </g>
</template>

<style>
/* 随组件加载：2D 图、3D 标签、侧边栏共用。状态色同 nodes.css 的 .st-*（3D、侧边栏不加载 nodes.css，这里再给一次） */
.tw-ic.st-run{--s:var(--st-good)}.tw-ic.st-unload{--s:var(--st-warn)}.tw-ic:is(.st-stop,.st-offline,.st-nopoint,.st-unknown){--s:var(--st-off)}.tw-ic.st-alarm{--s:var(--st-crit)}.tw-ic.st-warn{--s:var(--st-warn)}.tw-ic.st-meas{--s:var(--tw-ink2)}
.tw-ic .f{fill:var(--s)}.tw-ic .r{fill:none;stroke:var(--s);stroke-width:1.5;stroke-linecap:round}.tw-ic .r.d{stroke-dasharray:2 2}.tw-ic .q{fill:none;stroke:var(--tw-tile);stroke-width:1.1;stroke-linecap:round}
.tw-ic.tw-sev-critical{--s:var(--st-crit)}.tw-ic.tw-sev-warning{--s:var(--st-warn)}.tw-ic.tw-sev-info{--s:var(--st-info)}
</style>
