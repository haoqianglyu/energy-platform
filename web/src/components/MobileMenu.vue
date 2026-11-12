<script setup>
// 窄屏页头：站点选择器、数据 / 展示模式、主题、账号收进菜单
import { ref } from 'vue'
import SiteSelector from './SiteSelector.vue'
import ModeToggle from './ModeToggle.vue'
import ThemeToggle from './ThemeToggle.vue'
import UserMenu from './UserMenu.vue'
const open = ref(false)
</script>

<template>
  <div class="mmenu">
    <button type="button" class="mmenu-btn" :aria-expanded="open" aria-label="菜单" @click="open = !open"><span></span><span></span><span></span></button>
    <div v-if="open" class="mmenu-sheet" role="dialog" aria-label="菜单">
      <div class="mmenu-row"><small>站点</small><SiteSelector /></div>
      <div class="mmenu-row"><small>模式</small><ModeToggle @click="open = false" /></div>
      <div class="mmenu-row"><small>主题</small><ThemeToggle /></div>
      <div class="mmenu-row"><small>账号</small><UserMenu /></div>
    </div>
  </div>
</template>
