<script setup>
// 数据性质徽标：实测（实线框）/ 估算（虚线框）/ 示意（点线框、斜体）。形状不同，不只靠颜色。
import { KIND } from '../../twin/state.js'
defineProps({ kind: String, title: String })
</script>

<template>
  <span class="tw-kb" :class="`tw-kb-${kind}`" :title="title || KIND[kind]?.long">{{ KIND[kind]?.short || kind }}</span>
</template>

<style>
.tw-kb{display:inline-flex;align-items:center;font-size:12px;line-height:16px;padding:0 5px;border:1px solid var(--axisline);color:var(--ink-2);white-space:nowrap;font-weight:400;letter-spacing:0;font-family:var(--font-sans)}
[data-theme="light"] .tw-kb{border-radius:999px;padding:0 7px}
[data-theme="dark"] .tw-kb{border-radius:2px}
.tw-kb-estimated{border-style:dashed}
.tw-kb-illustrative{border-style:dotted;font-style:italic;color:var(--muted)}
</style>
