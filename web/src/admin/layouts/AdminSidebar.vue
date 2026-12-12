<script setup>
import { computed, watch, ref, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Gauge, Building2, Folder, Users, HardDrive, Router, Box, ScrollText, Settings, ChevronsUpDown, ChevronRight, ArrowUpRight, X, LogOut, LayoutDashboard, UserRound } from '@lucide/vue'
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
import BrandLogo from '../../components/BrandLogo.vue'
import { brand, showPoweredBy, POWERED_BY } from '../../brand.js'   // 服务商贴牌（P1-18）：方形图标 / 首字 + 名称
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { visibleGroups, roleLabel, scopeLabel } from '../nav.js'
import { pending, expiring, offline, refreshPending } from '../pending.js'
import { me } from '../me.js'
import { DASHBOARD_URL } from '../links.js'
import { loadFolded, saveFolded, setOpen, unfoldFor } from '../navFold.js'
import { user, logout } from '../../auth.js'

import { ICONS } from '../navIcons.js'
const route = useRoute(), router = useRouter()
const { isMobile, setOpenMobile, state } = useSidebar()
// 菜单分组可各自折叠（含当前页所在的组），状态记在 localStorage；侧栏收成图标栏时全部展开（只剩图标）
// 当前组被折叠：组标题高亮并带上当前页名；跳到新页面时目标页所在的组自动展开
// 禁用存储的浏览器里读 localStorage 本身就会抛 SecurityError，取 storage 也放进保护
const store = () => { try { return globalThis.localStorage } catch { return null } }
const folded = ref(loadFolded(store()))
const activeName = computed(() => route.meta.nav?.name || route.name)
const activeItem = (g) => g.items.find((it) => it.name === activeName.value)
const iconBar = computed(() => state.value === 'collapsed' && !isMobile.value)   // 手机抽屉里不算图标栏
const isOpen = (g) => iconBar.value || !folded.value[g.label]
const showCurrent = (g) => !isOpen(g) && !!activeItem(g)
function save(next) { folded.value = next; saveFolded(store(), next) }
const setFold = (g, open) => save(setOpen(folded.value, g.label, open))
const groups = computed(() => visibleGroups(me.value))
// 任何一次跳页（含列表 → 详情、同组内跳转）都检查目标页所在的组
watch(() => route.fullPath, () => { const next = unfoldFor(folded.value, groups.value, activeName.value); if (next !== folded.value) save(next) })
watch(() => me.value?.username, () => refreshPending(), { immediate: true })
const role = computed(() => roleLabel(me.value))
const scope = computed(() => scopeLabel(me.value))
const name = computed(() => user.value?.display_name || user.value?.username || '')
const initial = computed(() => (user.value?.username || '?').slice(0, 1).toUpperCase())
// 左下角「看板平台」卡片可关闭，关闭后记住；用户菜单里的「打开看板」入口一直在
const CARD_KEY = 'newco.admin.dashCardClosed'
const cardClosed = ref((() => { try { return localStorage.getItem(CARD_KEY) === '1' } catch { return false } })())
function closeCard() {
  cardClosed.value = true
  try { localStorage.setItem(CARD_KEY, '1') } catch { /* 隐私模式 */ }
  // 按钮随卡片移除，焦点交给用户菜单（「打开看板」入口在那里）
  nextTick(() => document.querySelector('[data-testid=user-menu]')?.focus())
}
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
              <span class="flex aspect-square size-8 shrink-0 items-center justify-center" data-testid="admin-logo"><BrandLogo :size="30" /></span>
              <span class="grid flex-1 text-left leading-tight"><span class="truncate text-sm font-semibold" data-testid="admin-brand-name">{{ brand.name }}</span><span class="truncate text-xs text-muted-foreground">管理平台</span></span>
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
            <CollapsibleTrigger class="group/fold w-full cursor-pointer select-none hover:text-sidebar-foreground data-[current=true]:bg-sidebar-accent data-[current=true]:text-sidebar-accent-foreground"
                                :data-current="showCurrent(g)" :aria-label="`${g.label}${showCurrent(g) ? `（当前页：${activeItem(g).title}）` : ''}`"
                                :tabindex="iconBar ? -1 : undefined" :aria-hidden="iconBar || undefined">
              <span class="shrink-0" :class="showCurrent(g) && 'font-semibold'">{{ g.label }}</span>
              <span v-if="showCurrent(g)" class="ml-2 inline-flex min-w-0 items-center gap-1.5 font-normal" data-testid="nav-fold-current">
                <span class="size-1.5 shrink-0 rounded-full bg-sidebar-primary warm:bg-sidebar-accent-foreground" /><span class="truncate">{{ activeItem(g).title }}</span>
              </span>
              <ChevronRight class="ml-auto shrink-0 transition-transform duration-200 group-data-[state=open]/fold:rotate-90" />
            </CollapsibleTrigger>
          </SidebarGroupLabel>
          <CollapsibleContent>
            <SidebarMenu>
              <SidebarMenuItem v-for="it in g.items" :key="it.name">
                <SidebarMenuButton as-child :is-active="activeName === it.name" :tooltip="it.title" class="data-[active=true]:[&>svg]:text-sidebar-primary warm:data-[active=true]:[&>svg]:text-sidebar-accent-foreground [&>svg]:text-muted-foreground">
                  <router-link :to="it.path"><component :is="ICONS[it.icon]" /><span>{{ it.title }}</span></router-link>
                </SidebarMenuButton>
                <SidebarMenuBadge v-if="it.name === 'projects' && (pending || expiring)" class="gap-1 text-[11px] font-medium tabular-nums" data-testid="nav-pending"
                  :title="[pending && `${pending} 条登记待审核`, expiring && `${expiring} 个项目 30 天内到期`].filter(Boolean).join('，')">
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
      <p v-if="showPoweredBy()" class="px-2 text-xs text-muted-foreground group-data-[collapsible=icon]:hidden" data-testid="powered-by">{{ POWERED_BY }}</p>
      <div v-if="!cardClosed" class="relative rounded-lg border bg-background p-3 text-xs group-data-[collapsible=icon]:hidden" data-testid="dash-card">
        <Tooltip>
          <TooltipTrigger as-child>
            <Button variant="ghost" size="icon" class="absolute top-1.5 right-1.5 size-6 text-muted-foreground hover:text-foreground" aria-label="关闭" data-testid="dash-card-close" @click="closeCard"><X class="size-3.5" /></Button>
          </TooltipTrigger>
          <TooltipContent side="top">关闭（用户菜单里仍可打开看板）</TooltipContent>
        </Tooltip>
        <div class="pr-6 text-[13px] font-semibold">看板平台</div>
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
