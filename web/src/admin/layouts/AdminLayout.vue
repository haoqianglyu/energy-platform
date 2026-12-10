<script setup>
import { computed } from 'vue'
import { useRoute, RouterLink } from 'vue-router'
import { motion } from 'motion-v'
import { SidebarInset, SidebarProvider, SidebarTrigger } from '@/components/ui/sidebar'
import { Separator } from '@/components/ui/separator'
import { Breadcrumb, BreadcrumbItem, BreadcrumbLink, BreadcrumbList, BreadcrumbPage, BreadcrumbSeparator } from '@/components/ui/breadcrumb'
import AdminSidebar from './AdminSidebar.vue'
import { theme } from '../../theme.js'
import ThemeMenu from '../../components/ThemeMenu.vue'
import { Toaster } from '@/components/ui/sonner'
import { crumb } from '../crumb.js'
import { me } from '../me.js'
import AlarmBell from '../components/AlarmBell.vue'
import MultiTotalConfirm from '../components/MultiTotalConfirm.vue'
import { loadAlarmCounts } from '../alarmCounts.js'
import { usePolling } from '@/lib/usePolling.js'
import SiteFooter from '@/components/icp/SiteFooter.vue'

const route = useRoute()
// 详情页（meta.nav 指向的菜单不是本页）：管理平台 / 代理商 / 某代理商名
const parent = computed(() => (route.meta.nav && route.meta.nav.name !== route.name ? route.meta.nav : null))
// 只有平台范围才有列表可回（代理商管理员进 /agents 会被送回自己的详情），其他人只显示文字
const parentLink = computed(() => parent.value && me.value?.caps?.[parent.value.cap]?.scope === 'platform')
const title = computed(() => (parent.value && crumb.value) || route.meta.title || '')
// 顶栏未处理告警数：每 60 秒取一次，页面隐藏时停、回前台立即取、失败退避（不弹错，角标不显示）
usePolling(loadAlarmCounts, { interval: 60000, onError: () => {} })
</script>

<template>
  <SidebarProvider class="ui-scope">
    <AdminSidebar />
    <SidebarInset class="min-w-0">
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
          <AlarmBell />
          <ThemeMenu size="icon-sm" />
        </div>
      </header>
      <motion.main :key="route.name" class="w-full min-w-0 flex-1 p-4 md:p-6" :initial="{ opacity: 0, y: 4 }" :animate="{ opacity: 1, y: 0 }" :transition="{ duration: 0.18, ease: 'easeOut' }">
        <router-view />
      </motion.main>
      <SiteFooter />
    </SidebarInset>
    <Toaster :theme="theme === 'dark' ? 'dark' : 'light'" position="top-right" :duration="3500" rich-colors />
    <MultiTotalConfirm />
  </SidebarProvider>
</template>
