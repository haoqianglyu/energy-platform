<script setup>
// 主题分段切换（管理平台登录页、看板窄屏菜单）：浅色 / 深色 / 跟随系统
import { Sun, Moon, SunMoon } from '@lucide/vue'
import { themePref, setThemePref, THEME_OPTIONS } from '../theme.js'
const ICONS = { light: Sun, dark: Moon, auto: SunMoon }
</script>

<template>
  <div class="ui-scope inline-flex rounded-lg border border-border bg-background p-0.5" role="group" aria-label="主题" data-testid="theme-seg">
    <button v-for="o in THEME_OPTIONS" :key="o.value" type="button" :aria-pressed="themePref === o.value" :data-testid="`theme-${o.value}`" @click="setThemePref(o.value)"
            class="inline-flex h-7 items-center gap-[5px] rounded-md px-[9px] text-xs whitespace-nowrap text-muted-foreground transition-colors hover:text-foreground aria-pressed:bg-muted aria-pressed:font-medium aria-pressed:text-foreground focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring">
      <component :is="ICONS[o.value]" class="size-[13px]" />{{ o.label }}
    </button>
  </div>
</template>
