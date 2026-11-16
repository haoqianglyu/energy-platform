<script setup>
// 主题分段切换（管理平台登录页、看板窄屏菜单）：浅色 / 暖色 / 深色 / 跟随系统（「跟随系统时的浅色」在顶栏主题菜单里选）
import { Sun, SunDim, Moon, SunMoon } from '@lucide/vue'
import { themePref, setThemePref, THEME_OPTIONS } from '../theme.js'
const ICONS = { light: Sun, warm: SunDim, dark: Moon, auto: SunMoon }
// compact：窄屏（≤480）只留图标，文字转给读屏和 title
defineProps({ compact: Boolean })
</script>

<template>
  <div class="ui-scope inline-flex rounded-lg border border-border bg-background p-0.5" role="group" aria-label="主题" data-testid="theme-seg">
    <button data-slot="theme-seg-item" v-for="o in THEME_OPTIONS" :key="o.value" type="button" :aria-pressed="themePref === o.value" :data-testid="`theme-${o.value}`" :title="o.label" @click="setThemePref(o.value)"
            class="inline-flex h-7 items-center gap-[5px] rounded-md px-[9px] text-xs whitespace-nowrap text-muted-foreground transition-colors hover:text-foreground aria-pressed:bg-muted aria-pressed:font-medium aria-pressed:shadow-xs aria-pressed:text-foreground focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring">
      <component :is="ICONS[o.value]" class="size-[13px]" /><span :class="compact && 'max-[480px]:sr-only'">{{ o.label }}</span>
    </button>
  </div>
</template>
