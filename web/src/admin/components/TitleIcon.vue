<script setup>
// 页面标题旁的 32px 品牌深青图标块（docs/design/accent-pass/tokens.md §3）：图标 = 侧栏里当前页的图标，每页一个
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { NAV } from '../nav.js'
import { ICONS } from '../navIcons.js'

const route = useRoute()
const BY_LEN = [...NAV].sort((a, b) => b.path.length - a.path.length)
const icon = computed(() => {
  const it = BY_LEN.find((i) => route.path === i.path || route.path.startsWith(i.path + '/'))
  return it && ICONS[it.icon]
})
</script>

<template>
  <span v-if="icon" class="ac-title-ico" aria-hidden="true"><component :is="icon" /></span>
</template>
