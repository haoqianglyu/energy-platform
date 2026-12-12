<script setup>
// 品牌图形标。平台缺省：刻度云定稿 logo（2026-12-08：带刻度线的 K，深蓝 #082756 + 青绿 #41a99a）；
// 浅色主题用 kedu-mark，深色主题（html[data-theme=dark]）用反白版 kedu-mark-rev（整个 K 都是青绿，旁边的文字白色：设计师《VI 使用规范》深色底用法 ②），纯 CSS 切换，跟随平台主题。
// 两个 SVG 是从设计原件里取出的纯图形元素（3 个多边形 + 轮廓），各约 1 KB；K 本身宽 210、高 242，放在 262 见方的画板中间：上下各留约 4%，左右各留约 10%。
// 服务商贴牌（P1-18）：wide 时有 logo 就用横版 logo（深色主题用深色底那张，没传退回浅色底那张），否则用方形图标，
// 都没传就是名称首字的方块（不用刻度云的 K，免得两家的牌子混在一起）。platform = 固定平台的 K（登录页）。
// b / theme 给品牌设置页的预览用：按传入的品牌、固定浅色或深色底画，不跟页面主题。
import { computed } from 'vue'
import { brand, isAgent, PLATFORM } from '../brand.js'
import mark from '../assets/brand/kedu-mark.svg'
import markRev from '../assets/brand/kedu-mark-rev.svg'
const props = defineProps({ size: { type: [Number, String], default: 22 }, wide: Boolean, platform: Boolean, b: { type: Object, default: null }, theme: { type: String, default: null } })
const cur = computed(() => props.b || brand)
const mode = computed(() => {
  const x = cur.value
  if (props.platform || !isAgent(x)) return 'platform'
  if (props.wide && x.logo_light_url) return 'wide'
  return x.icon_url ? 'icon' : 'letter'
})
const pick = (lt, dk) => (props.theme === 'dark' ? dk : props.theme === 'light' ? lt : null)
const px = computed(() => `${props.size}px`)
</script>

<template>
  <span v-if="mode === 'wide'" class="brand-logo brand-wide" :style="{ height: px }" data-brand-mode="wide">
    <img v-if="theme" :src="pick(cur.logo_light_url, cur.logo_dark_url || cur.logo_light_url)" :alt="cur.name" draggable="false" />
    <template v-else>
      <img class="lt" :src="cur.logo_light_url" :alt="cur.name" draggable="false" />
      <img class="dk" :src="cur.logo_dark_url || cur.logo_light_url" :alt="cur.name" draggable="false" />
    </template>
  </span>
  <span v-else class="brand-logo" :style="{ width: px, height: px }" :data-brand="mode === 'platform' ? PLATFORM.en : undefined" :data-brand-mode="mode" aria-hidden="true">
    <template v-if="mode === 'platform'">
      <img v-if="theme" :src="pick(mark, markRev)" alt="" draggable="false" />
      <template v-else><img class="lt" :src="mark" alt="" draggable="false" /><img class="dk" :src="markRev" alt="" draggable="false" /></template>
    </template>
    <img v-else-if="mode === 'icon'" :src="cur.icon_url" alt="" draggable="false" class="rounded-[22%]" />
    <span v-else class="brand-letter" :style="{ fontSize: `${Math.round(size * 0.55)}px` }">{{ (cur.name || '?').slice(0, 1) }}</span>
  </span>
</template>

<style scoped>
.brand-logo{display:inline-block;flex-shrink:0;position:relative;line-height:0}
.brand-logo img{width:100%;height:100%;display:block;user-select:none}
.brand-logo .dk{display:none}
.brand-wide img{width:auto;max-width:min(180px,32vw);object-fit:contain}
.brand-letter{display:grid;place-items:center;width:100%;height:100%;border-radius:22%;background:var(--ui-primary,#082756);color:var(--ui-primary-foreground,#fff);font-weight:600;line-height:1}
</style>

<style>
/* 主题切换：不走 scoped，直接按 html[data-theme] 选（预览 theme 固定时只有一张图，不受影响） */
html[data-theme='dark'] .brand-logo .lt{display:none}
html[data-theme='dark'] .brand-logo .dk{display:block}
</style>
