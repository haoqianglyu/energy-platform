<script setup>
import { computed } from 'vue'
import { themePref, theme, cycleTheme } from '../theme.js'
const label = computed(() => ({ auto: '跟随系统', light: '浅色', dark: '深色' })[themePref.value])
const next = computed(() => ({ auto: '浅色', light: '深色', dark: '跟随系统' })[themePref.value])
</script>

<template>
  <button class="theme-btn" type="button" @click="cycleTheme" :title="`主题：${label}（点击切换为${next}）`" :aria-label="`主题：${label}，点击切换为${next}`">
    <svg v-if="themePref === 'auto'" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M8 2a6 6 0 0 1 0 12z" fill="currentColor"/></svg>
    <svg v-else-if="theme === 'light'" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="3" fill="currentColor"/><g stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><path d="M8 1.5v1.5M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1 1M11.6 11.6l1 1M3.4 12.6l1-1M11.6 4.4l1-1"/></g></svg>
    <svg v-else viewBox="0 0 16 16" aria-hidden="true"><path d="M13.5 10A6 6 0 0 1 6 2.5a6 6 0 1 0 7.5 7.5z" fill="currentColor"/></svg>
    <span class="theme-label">{{ label }}</span>
  </button>
</template>
