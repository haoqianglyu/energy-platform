<script setup>
// 窄屏页头：站点选择器、主题、账号收进菜单（展示模式按钮常驻页头，手机只显示图标）
import { ref } from 'vue'
import { Menu } from '@lucide/vue'
import SiteSelector from './SiteSelector.vue'
import ThemeSeg from './ThemeSeg.vue'
import UserMenu from './UserMenu.vue'
const open = ref(false)
const ROWS = ['站点', '主题', '账号']
</script>

<template>
  <div class="mmenu">
    <button type="button" class="ui-scope inline-flex size-8 items-center justify-center rounded-md border bg-background text-foreground shadow-xs hover:bg-accent dark:border-input dark:bg-input/[0.13]" :aria-expanded="open" aria-label="菜单" @click="open = !open"><Menu class="size-4" aria-hidden="true" /></button>
    <div v-if="open" class="ui-scope absolute right-0 top-[calc(100%+6px)] z-40 flex w-[min(320px,calc(100vw-24px))] flex-col rounded-lg border bg-popover p-2 text-popover-foreground shadow-lg" role="dialog" aria-label="菜单">
      <div v-for="(r, i) in ROWS" :key="r" :class="['mmenu-row', i && 'border-t']"><small class="text-xs text-muted-foreground">{{ r }}</small><SiteSelector v-if="i === 0" /><ThemeSeg v-else-if="i === 1" compact class="[&_button]:h-9" /><UserMenu v-else /></div>
    </div>
  </div>
</template>
