<script setup>
// 顶栏主题菜单（看板 AppHeader、管理平台 AdminLayout 共用）：浅色 / 深色 / 跟随系统 三档，写 theme.js 的同一个偏好
import { computed } from 'vue'
import { Sun, Moon, SunMoon } from '@lucide/vue'
import { themePref, theme, setThemePref, THEME_OPTIONS } from '../theme.js'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'

defineProps({ size: { type: String, default: 'icon-sm' } })
const ICONS = { light: Sun, dark: Moon, auto: SunMoon }
const current = computed(() => THEME_OPTIONS.find((o) => o.value === themePref.value))
// 跟随系统时图标用半日半月，手动选择时直接显示所选
const icon = computed(() => ICONS[themePref.value === 'auto' ? 'auto' : theme.value])
const sysText = computed(() => (theme.value === 'dark' ? '深色' : '浅色'))
</script>

<template>
  <DropdownMenu :modal="false">
    <DropdownMenuTrigger as-child>
      <Button variant="ghost" :size="size" :title="`主题：${current.label}`" :aria-label="`主题：${current.label}`" data-testid="theme">
        <component :is="icon" />
      </Button>
    </DropdownMenuTrigger>
    <DropdownMenuContent align="end" :side-offset="6" class="min-w-40" data-testid="theme-menu">
      <DropdownMenuLabel class="text-xs font-normal text-muted-foreground">主题</DropdownMenuLabel>
      <DropdownMenuSeparator />
      <DropdownMenuRadioGroup :model-value="themePref" @update:model-value="setThemePref">
        <DropdownMenuRadioItem v-for="o in THEME_OPTIONS" :key="o.value" :value="o.value" :data-testid="`theme-${o.value}`">
          <component :is="ICONS[o.value]" class="text-muted-foreground" />{{ o.label }}
          <span v-if="o.value === 'auto'" class="ml-auto pl-3 text-xs text-muted-foreground">{{ sysText }}</span>
        </DropdownMenuRadioItem>
      </DropdownMenuRadioGroup>
    </DropdownMenuContent>
  </DropdownMenu>
</template>
