<script setup>
// 品牌图形标（占位）：方框 + 字母 K，跟随文字色（currentColor），浅色 / 深色主题通用。
// 正式 logo 选定后只需替换本组件（或改成引用 public 下的资源），调用处不用动。
import { brand } from '../brand.js'
defineProps({ size: { type: [Number, String], default: 18 } })
</script>

<template>
  <svg class="brand-logo" :width="size" :height="size" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-width="2" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true" focusable="false"
    :data-brand="brand.en">
    <rect x="2" y="2" width="20" height="20" rx="2" />
    <path d="M9 7v10M15.5 7L9.5 12.5l6 4.5" />
  </svg>
</template>

<style scoped>
.brand-logo{display:inline-block;flex-shrink:0;color:var(--ink-1)}
</style>
