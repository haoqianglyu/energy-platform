<script setup>
// 品牌图形标（刻度云 v2 正式图形：深青 K + 绿色弧与刻度）。
// 浅色主题用 v2-mark / v2-small，深色主题（html[data-theme=dark]）用反白版 -rev，纯 CSS 切换，跟随平台主题。
// ≤32px 用简化版 v2-small（刻度更少，小尺寸更清楚）。SVG 已清洗为纯图形元素，见 assets/brand/。
import { computed } from 'vue'
import { brand } from '../brand.js'
import mark from '../assets/brand/v2-mark.svg'
import markRev from '../assets/brand/v2-mark-rev.svg'
import small from '../assets/brand/v2-small.svg'
import smallRev from '../assets/brand/v2-small-rev.svg'
const props = defineProps({ size: { type: [Number, String], default: 22 } })
const isSmall = computed(() => Number.parseFloat(props.size) <= 32)
</script>

<template>
  <span class="brand-logo" :style="{ width: `${size}px`, height: `${size}px` }" :data-brand="brand.en" aria-hidden="true">
    <img class="lt" :src="isSmall ? small : mark" alt="" draggable="false" />
    <img class="dk" :src="isSmall ? smallRev : markRev" alt="" draggable="false" />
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
