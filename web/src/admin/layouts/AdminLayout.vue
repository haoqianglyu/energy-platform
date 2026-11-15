<script setup>
import { computed } from 'vue'
import { useRoute, RouterLink } from 'vue-router'
import { motion } from 'motion-v'
import { Sun, Moon } from '@lucide/vue'
import { SidebarInset, SidebarProvider, SidebarTrigger } from '@/components/ui/sidebar'
import { Separator } from '@/components/ui/separator'
import { Button } from '@/components/ui/button'
import { Breadcrumb, BreadcrumbItem, BreadcrumbLink, BreadcrumbList, BreadcrumbPage, BreadcrumbSeparator } from '@/components/ui/breadcrumb'
import AdminSidebar from './AdminSidebar.vue'
import { theme, setThemePref } from '../../theme.js'
import { Toaster } from '@/components/ui/sonner'
import { crumb } from '../crumb.js'
import { me } from '../me.js'

const route = useRoute()
// 详情页（meta.nav 指向的菜单不是本页）：管理平台 / 代理商 / 某代理商名
const parent = computed(() => (route.meta.nav && route.meta.nav.name !== route.name ? route.meta.nav : null))
// 只有平台范围才有列表可回（代理商管理员进 /agents 会被送回自己的详情），其他人只显示文字
const parentLink = computed(() => parent.value && me.value?.caps?.[parent.value.cap]?.scope === 'platform')
const title = computed(() => (parent.value && crumb.value) || route.meta.title || '')
const toggleTheme = () => setThemePref(theme.value === 'dark' ? 'light' : 'dark')
</script>

<template>
  <SidebarProvider class="ui-scope">
    <AdminSidebar />
    <SidebarInset>
      <header class="flex h-14 shrink-0 items-center gap-2 border-b px-4">
        <SidebarTrigger class="-ml-1" data-testid="sidebar-trigger" />
        <Separator orientation="vertical" class="mr-2 data-[orientation=vertical]:h-4" />
        <Breadcrumb>
          <BreadcrumbList>
            <BreadcrumbItem class="hidden md:block">管理平台</BreadcrumbItem>
            <BreadcrumbSeparator class="hidden md:block" />
            <template v-if="parent">
              <BreadcrumbItem class="hidden md:block"><BreadcrumbLink v-if="parentLink" as-child><RouterLink :to="parent.path">{{ parent.title }}</RouterLink></BreadcrumbLink><template v-else>{{ parent.title }}</template></BreadcrumbItem>
              <BreadcrumbSeparator class="hidden md:block" />
            </template>
            <BreadcrumbItem><BreadcrumbPage class="max-w-[50vw] truncate">{{ title }}</BreadcrumbPage></BreadcrumbItem>
          </BreadcrumbList>
        </Breadcrumb>
        <div class="ml-auto flex items-center gap-1">
          <Button variant="ghost" size="icon" class="size-8" :aria-label="theme === 'dark' ? '切换到浅色' : '切换到深色'" data-testid="theme" @click="toggleTheme">
            <Moon v-if="theme === 'dark'" class="size-4" /><Sun v-else class="size-4" />
          </Button>
        </div>
      </header>
      <motion.main :key="route.name" class="flex-1 p-4 md:p-6" :initial="{ opacity: 0, y: 4 }" :animate="{ opacity: 1, y: 0 }" :transition="{ duration: 0.18, ease: 'easeOut' }">
        <router-view />
      </motion.main>
    </SidebarInset>
    <Toaster :theme="theme" position="bottom-right" :duration="3500" rich-colors />
  </SidebarProvider>
</template>
