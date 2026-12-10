<script setup>
// 全局外框顶栏（shadcn 改版，设计稿 docs/design/shadcn/kanban.html）：品牌 + 站点切换 + 文字导航 + 右侧工具
// 宽 ≤ 1300：站点 / 账号收进 MobileMenu；≤ 600：导航交给底栏 MobileTabbar
import { computed, ref, onMounted, onBeforeUnmount, nextTick, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Monitor, Bell, LogOut, ExternalLink, KeyRound, UsersRound } from '@lucide/vue'
import { navGroups } from '../nav.js'
import { user, logout } from '../auth.js'
import { overview, stationId, products, productPages, features } from '../store.js'
import { dataSource } from '../api/client.js'
import { brand, isAgent } from '../brand.js'   // 经销商贴牌（P1-18）：有横版 logo 时 logo 里就有名称，不再并排写字
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import BrandLogo from './BrandLogo.vue'
import MobileMenu from './MobileMenu.vue'
import ThemeMenu from './ThemeMenu.vue'
import SiteSwitcher from './kd/SiteSwitcher.vue'
import ChangePassword from './account/ChangePassword.vue'
import StationAccess from './account/StationAccess.vue'
import { ACCESS_ROLES } from './account/roles.js'

const router = useRouter()
// 菜单按当前项目开通的模块分组（P1-12）：公共在前不带标题，能源管理 / 设备运维带组标题（前面一道竖线），组里没有可见项就整组不出；平台工具只有竖线
const nav = computed(() => navGroups(user.value, products.value, productPages.value, features.value))
const online = computed(() => overview.value?.gateway?.online)
const pending = computed(() => overview.value?.site?.status === 'pending')
const simulated = computed(() => !!overview.value?.site?.simulated)
const activeAlarms = computed(() => overview.value?.kpis?.alarms?.active || 0)
const gw = computed(() => (pending.value ? { text: '等待接入', dot: 'border border-muted-foreground bg-transparent', tip: '本站测点均未接入，网关还没有上报过数据' }
  : online.value === false ? { text: '网关离线', dot: 'bg-destructive' }
    : online.value ? { text: '网关在线', dot: 'bg-success shadow-[0_0_0_3px_color-mix(in_srgb,var(--ui-success)_22%,transparent)]' }
      : { text: '连接中', dot: 'bg-muted-foreground' }))
const uname = computed(() => user.value?.username || '')
const roleText = computed(() => (user.value?.scopes || []).map((s) => `${s.role_name} · ${s.label}`).join('；'))
const isOn = (n, isActive, isExactActive) => (n.path === '/' ? isExactActive : isActive)
const goDisplay = () => router.push({ name: 'display', query: { station: stationId.value } })
// 导航放不下（约 640–1000 宽）时右缘渐隐，提示可横滑；滑到底后去掉
const navEl = ref(null)
const navMore = ref(false)
function navCheck() { const el = navEl.value; navMore.value = !!el && el.scrollWidth - el.clientWidth - el.scrollLeft > 1 }
let ro
onMounted(() => { ro = new ResizeObserver(navCheck); if (navEl.value) ro.observe(navEl.value); navCheck() })
onBeforeUnmount(() => ro?.disconnect())
watch(nav, () => nextTick(navCheck))
async function doLogout() { await logout(); router.replace({ name: 'login' }) }
// 平台管理员 / 代理商管理员：用户菜单里多一个「管理平台」外链（同 UserMenu；线上 /admin.html 由 Caddy 跳到管理子域）
const ADMIN_URL = import.meta.env.VITE_ADMIN_URL || '/admin.html'
const canAdmin = computed(() => (user.value?.scopes || []).length > 0)   // 所有角色都能进管理平台（计划 §1.3），没有有效授权才不出
// 修改密码：所有人；谁能看我的数据：只给管理员一类角色（运维员、巡查员看不到入口）
const canAccess = computed(() => (user.value?.scopes || []).some((s) => ACCESS_ROLES.includes(s.role)))
const pwOpen = ref(false), accessOpen = ref(false)
</script>

<template>
  <header class="ui-scope print:hidden relative z-20 flex h-14 min-w-0 shrink-0 items-center gap-4 border-b bg-background px-6 text-sm text-foreground max-[600px]:gap-2.5 max-[600px]:px-4">
    <router-link to="/" class="flex shrink-0 items-center gap-2 text-[15px] font-semibold tracking-[.02em]" :title="[[brand.name, brand.en].filter(Boolean).join(' '), brand.tagline].filter(Boolean).join(' · ')" data-testid="board-brand">
      <BrandLogo :size="24" wide /><span v-if="!(isAgent() && brand.logo_light_url)" class="max-w-[10em] truncate">{{ brand.name }}</span>
    </router-link>
    <div class="h-4 w-px shrink-0 bg-border max-[1300px]:hidden" />
    <SiteSwitcher class="max-[1300px]:hidden" />
    <nav ref="navEl" @scroll.passive="navCheck"
         :class="cn('ml-2 flex min-w-0 items-center gap-0.5 overflow-x-auto [scrollbar-width:none] max-[1300px]:ml-0 max-[600px]:hidden',
                    navMore && '[mask-image:linear-gradient(to_right,#000_calc(100%-40px),transparent)]')" aria-label="主导航">
      <template v-for="g in nav" :key="g.key">
        <span v-if="g.key !== 'common'" :aria-hidden="g.title ? undefined : 'true'" class="ml-1.5 flex h-8 shrink-0 items-center whitespace-nowrap border-l pl-2 pr-0.5 text-xs text-muted-foreground max-[1180px]:ml-1 max-[1180px]:pl-1" :data-testid="`nav-group-${g.key}`">{{ g.title }}</span>
        <router-link v-for="n in g.items" :key="n.name" v-slot="{ href, navigate, isActive, isExactActive }" :to="n.path" custom>
          <a :href="href" :aria-current="isOn(n, isActive, isExactActive) ? 'page' : undefined" @click="navigate" :data-nav="n.name"
             :class="cn('inline-flex h-8 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md px-2.5 text-sm font-medium transition-colors max-[1180px]:px-2',
                        isOn(n, isActive, isExactActive) ? 'bg-accent text-foreground' : 'text-muted-foreground hover:text-foreground')">
            {{ n.title }}
          </a>
        </router-link>
      </template>
    </nav>
    <div class="ml-auto flex shrink-0 items-center gap-2">
      <span v-if="dataSource === 'mock' || simulated" role="status"
            :title="dataSource === 'mock' ? '本地开发：后端 /api 不可用，当前显示前端内置模拟数据（每 30 s 重试后端）' : '本站数据来自模拟器（按实际采购设备的协议和寄存器模拟），经真实采集链路上报；真机到货后在配置里切换数据源即为实测'"
            class="inline-flex h-[22px] items-center gap-1.5 rounded-sm border border-dashed border-warning/70 px-2 text-xs whitespace-nowrap text-warning-ink max-[440px]:hidden">
        <span class="size-1.5 rounded-full bg-warning" />模拟数据</span>
      <span v-if="dataSource === 'error'" role="status" title="接口暂时没有响应，数据停止更新，自动重试中"
            class="inline-flex h-[22px] items-center gap-1.5 rounded-sm border border-warning/40 bg-warning/12 px-2 text-xs whitespace-nowrap text-warning-ink">
        <span class="size-1.5 animate-pulse rounded-full bg-warning" />重连中</span>
      <span v-else class="inline-flex items-center gap-1.5 px-1.5 text-[13px] whitespace-nowrap text-muted-foreground max-[440px]:px-0" :title="gw.tip">
        <span :class="cn('size-1.5 rounded-full', gw.dot)" aria-hidden="true" /><span class="max-[440px]:sr-only">{{ gw.text }}</span></span>
      <Button variant="outline" size="sm" class="max-[600px]:size-8 max-[600px]:px-0" aria-label="展示模式" title="进入展示模式：全屏 3D 孪生（大屏 / 展厅）" @click="goDisplay">
        <Monitor class="size-3.5" /><span class="max-[600px]:hidden">展示模式</span></Button>
      <ThemeMenu />
      <Button as-child variant="ghost" size="icon-sm" class="relative max-[1300px]:hidden">
        <router-link to="/alarms" :aria-label="activeAlarms ? `告警：${activeAlarms} 条进行中` : '告警'" :title="activeAlarms ? `${activeAlarms} 条进行中` : '告警'">
          <Bell /><span v-if="activeAlarms" class="absolute right-1.5 top-1.5 size-1.5 rounded-full bg-destructive" /></router-link>
      </Button>
      <DropdownMenu :modal="false">
        <DropdownMenuTrigger as-child>
          <button type="button" class="inline-flex size-8 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-semibold outline-none focus-visible:ring-3 focus-visible:ring-ring/50 max-[1300px]:hidden" :title="roleText" aria-label="账号菜单">
            {{ uname.slice(0, 1).toUpperCase() }}</button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" class="w-64">
          <DropdownMenuLabel class="flex flex-col gap-0.5">
            <span class="text-sm font-medium">{{ user?.display_name || uname }}</span>
            <span v-if="roleText" class="text-xs font-normal text-muted-foreground">{{ roleText }}</span>
          </DropdownMenuLabel>
          <DropdownMenuSeparator />
          <DropdownMenuItem v-if="canAccess" data-testid="menu-access" @select="accessOpen = true"><UsersRound />谁能看我的数据</DropdownMenuItem>
          <DropdownMenuItem data-testid="menu-password" @select="pwOpen = true"><KeyRound />修改密码</DropdownMenuItem>
          <DropdownMenuSeparator />
          <template v-if="canAdmin">
            <DropdownMenuItem as-child><a :href="ADMIN_URL" target="_blank" rel="noopener"><ExternalLink />管理平台 ↗</a></DropdownMenuItem>
            <DropdownMenuSeparator />
          </template>
          <DropdownMenuItem @select="doLogout"><LogOut />退出登录</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <ChangePassword v-model:open="pwOpen" />
      <StationAccess v-model:open="accessOpen" :station-id="stationId" :station-name="overview?.site?.name" :admin-url="ADMIN_URL" />
      <MobileMenu />
    </div>
  </header>
</template>
