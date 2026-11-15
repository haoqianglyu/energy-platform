<script setup>
import { computed, watch, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Building2, Folder, Users, HardDrive, Router, Box, ScrollText, Settings, ChevronsUpDown, ChevronRight, ArrowUpRight, LogOut, LayoutDashboard, UserRound } from '@lucide/vue'
import {
  Sidebar, SidebarContent, SidebarFooter, SidebarGroup, SidebarGroupLabel, SidebarHeader,
  SidebarMenu, SidebarMenuBadge, SidebarMenuButton, SidebarMenuItem, SidebarRail, useSidebar,
} from '@/components/ui/sidebar'
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { Button } from '@/components/ui/button'
import { visibleGroups, roleLabel, scopeLabel } from '../nav.js'
import { pending, expiring, offline, refreshPending } from '../pending.js'
import { me } from '../me.js'
import { DASHBOARD_URL } from '../links.js'
import { user, logout } from '../../auth.js'

const ICONS = { building: Building2, folder: Folder, users: Users, drive: HardDrive, router: Router, box: Box, scroll: ScrollText, settings: Settings }
const route = useRoute(), router = useRouter()
const { isMobile, setOpenMobile, state } = useSidebar()
// 菜单分组可各自折叠：折叠状态记在 localStorage；当前页面所在的组强制展开；侧栏收成图标栏时全部展开（只剩图标）
const FOLD_KEY = 'newco.admin.navFolded'
const folded = ref((() => { try { return JSON.parse(localStorage.getItem(FOLD_KEY)) || {} } catch { return {} } })())
const activeName = computed(() => route.meta.nav?.name || route.name)
const hasActive = (g) => g.items.some((it) => it.name === activeName.value)
const isOpen = (g) => state.value === 'collapsed' || hasActive(g) || !folded.value[g.label]
function setFold(g, open) {
  if (hasActive(g) && !open) return
  folded.value = { ...folded.value, [g.label]: !open }
  try { localStorage.setItem(FOLD_KEY, JSON.stringify(folded.value)) } catch { /* 隐私模式 */ }
}
const groups = computed(() => visibleGroups(me.value))
watch(() => me.value?.username, () => refreshPending(), { immediate: true })
const role = computed(() => roleLabel(me.value))
const scope = computed(() => scopeLabel(me.value))
const name = computed(() => user.value?.display_name || user.value?.username || '')
const initial = computed(() => (user.value?.username || '?').slice(0, 1).toUpperCase())
// 手机抽屉：点了菜单就收起
watch(() => route.fullPath, () => { if (isMobile.value) setOpenMobile(false) })

async function doLogout() {
  await logout()
  router.replace({ name: 'login' })
}
</script>

<template>
  <Sidebar variant="inset" collapsible="icon">
    <SidebarHeader>
      <SidebarMenu>
        <SidebarMenuItem>
          <SidebarMenuButton size="lg" as-child>
            <router-link to="/">
              <span class="flex aspect-square size-8 items-center justify-center rounded-lg border bg-background"><img src="/favicon.svg" alt="" class="size-5"></span>
              <span class="grid flex-1 text-left leading-tight"><span class="truncate text-sm font-semibold">刻度云</span><span class="truncate text-xs text-muted-foreground">管理平台</span></span>
            </router-link>
          </SidebarMenuButton>
        </SidebarMenuItem>
      </SidebarMenu>
      <!-- 当前身份：角色名 + 范围（只读 /api/admin/me） -->
      <div class="mx-2 rounded-md border bg-background px-2.5 py-2 group-data-[collapsible=icon]:hidden" data-testid="whoami">
        <div class="truncate text-xs font-medium">{{ role }}</div>
        <div v-if="scope" class="truncate text-xs text-muted-foreground" :title="scope">{{ scope }}</div>
      </div>
    </SidebarHeader>

    <SidebarContent>
      <Collapsible v-for="g in groups" :key="g.label" as-child :open="isOpen(g)" @update:open="setFold(g, $event)">
        <SidebarGroup :data-testid="`nav-group-${g.label}`">
          <SidebarGroupLabel as-child>
            <CollapsibleTrigger class="group/fold w-full cursor-pointer select-none hover:text-sidebar-foreground" :disabled="hasActive(g)" :aria-label="`${g.label}：${isOpen(g) ? '收起' : '展开'}`">
              {{ g.label }}<ChevronRight class="ml-auto transition-transform duration-200 group-data-[state=open]/fold:rotate-90" :class="hasActive(g) && 'opacity-0'" />
            </CollapsibleTrigger>
          </SidebarGroupLabel>
          <CollapsibleContent>
            <SidebarMenu>
              <SidebarMenuItem v-for="it in g.items" :key="it.name">
                <SidebarMenuButton as-child :is-active="activeName === it.name" :tooltip="it.title" class="data-[active=true]:[&>svg]:text-sidebar-primary [&>svg]:text-muted-foreground">
                  <router-link :to="it.path"><component :is="ICONS[it.icon]" /><span>{{ it.title }}</span></router-link>
                </SidebarMenuButton>
                <SidebarMenuBadge v-if="it.name === 'projects' && (pending || expiring)" class="gap-1 text-[11px] font-medium tabular-nums" data-testid="nav-pending"
                  :title="[pending && `${pending} 条报备待审核`, expiring && `${expiring} 个项目 30 天内到期`].filter(Boolean).join('，')">
                  <span v-if="pending" class="rounded-full bg-[var(--ui-warning)]/15 px-1.5 text-[var(--ui-warning-ink)]">{{ pending }}</span>
                  <span v-if="expiring" class="rounded-full border border-[var(--ui-warning)]/40 px-1.5 text-[var(--ui-warning-ink)]" data-testid="nav-expiring">{{ expiring }} 到期</span>
                </SidebarMenuBadge>
                <SidebarMenuBadge v-if="it.name === 'gateways' && offline" class="text-[11px] font-medium tabular-nums" data-testid="nav-offline" :title="`${offline} 个网关离线`">
                  <span class="rounded-full bg-destructive/12 px-1.5 text-destructive">{{ offline }} 离线</span>
                </SidebarMenuBadge>
              </SidebarMenuItem>
            </SidebarMenu>
          </CollapsibleContent>
        </SidebarGroup>
      </Collapsible>
    </SidebarContent>

    <SidebarFooter>
      <div class="rounded-lg border bg-background p-3 text-xs group-data-[collapsible=icon]:hidden">
        <div class="text-[13px] font-semibold">看板平台</div>
        <div class="mt-1 mb-2.5 text-muted-foreground">去现场看板查看实时数据和 AI 巡检</div>
        <Button as="a" :href="DASHBOARD_URL" variant="outline" size="sm" class="h-7 w-full text-xs">打开看板<ArrowUpRight class="size-3" /></Button>
      </div>
      <SidebarMenu>
        <SidebarMenuItem>
          <DropdownMenu :modal="false">
            <DropdownMenuTrigger as-child>
              <SidebarMenuButton size="lg" class="data-[state=open]:bg-sidebar-accent" data-testid="user-menu">
                <Avatar class="size-8 rounded-lg"><AvatarFallback class="rounded-lg">{{ initial }}</AvatarFallback></Avatar>
                <span class="grid flex-1 text-left leading-tight"><span class="truncate text-sm font-semibold">{{ user?.username }}</span><span class="truncate text-xs text-muted-foreground">{{ role }}</span></span>
                <ChevronsUpDown class="ml-auto size-4 text-muted-foreground" />
              </SidebarMenuButton>
            </DropdownMenuTrigger>
            <DropdownMenuContent class="min-w-56 rounded-lg" :side="isMobile ? 'bottom' : 'right'" align="end" :side-offset="4">
              <DropdownMenuLabel class="font-normal"><div class="text-sm font-medium">{{ name }}</div><div class="text-xs text-muted-foreground">{{ role }}</div></DropdownMenuLabel>
              <DropdownMenuSeparator />
              <DropdownMenuItem as-child data-testid="menu-account"><router-link to="/account"><UserRound />我的账号</router-link></DropdownMenuItem>
              <DropdownMenuItem as-child><a :href="DASHBOARD_URL"><LayoutDashboard />打开看板</a></DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem @select="doLogout"><LogOut />退出登录</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </SidebarMenuItem>
      </SidebarMenu>
    </SidebarFooter>
    <SidebarRail />
  </Sidebar>
</template>
