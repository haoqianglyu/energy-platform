<script setup>
// 品牌图形标（刻度云定稿 logo，2026-12-08：带刻度线的 K，深蓝 #082756 + 青绿 #41a99a）。
// 浅色主题用 kedu-mark，深色主题（html[data-theme=dark]）用反白版 kedu-mark-rev（整个 K 都是青绿，旁边的文字白色：设计师《VI 使用规范》深色底用法 ②），纯 CSS 切换，跟随平台主题。
// 两个 SVG 是从设计原件里取出的纯图形元素（3 个多边形 + 轮廓），各约 1 KB；K 本身宽 210、高 242，放在 262 见方的画板中间：上下各留约 4%，左右各留约 10%。
import { brand } from '../brand.js'
import mark from '../assets/brand/kedu-mark.svg'
import markRev from '../assets/brand/kedu-mark-rev.svg'
defineProps({ size: { type: [Number, String], default: 22 } })
</script>

<template>
  <span class="brand-logo" :style="{ width: `${size}px`, height: `${size}px` }" :data-brand="brand.en" aria-hidden="true">
    <img class="lt" :src="mark" alt="" draggable="false" />
    <img class="dk" :src="markRev" alt="" draggable="false" />
  </span>
</template>

<style scoped>
.brand-logo{display:inline-block;flex-shrink:0;position:relative;line-height:0}
.brand-logo img{width:100%;height:100%;display:block;user-select:none}
.brand-logo .dk{display:none}
</style>

<style>
/* 主题切换：不走 scoped，直接按 html[data-theme] 选 */
html[data-theme='dark'] .brand-logo .lt{display:none}
html[data-theme='dark'] .brand-logo .dk{display:block}
</style>
