<script setup>
// 账号表格（照设计稿 admin-detail-accounts）：成员、角色、可见项目、最近登录、状态、「更多」。
// 用户与权限页和代理商详情的「账号」页签共用。行内只有「更多」菜单，危险项进确认框（由父组件处理 emit('act')）。
import { bjDay } from '@/format.js'
import { computed } from 'vue'
import { MoreHorizontal } from '@lucide/vue'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuGroup, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { me } from '../me.js'
import { rowActions } from '../users.js'

const props = defineProps({ users: Array, stations: Array, empty: { type: String, default: '没有账号' }, actions: { type: Boolean, default: true } })
const emit = defineEmits(['act'])
const ago = (t) => {
  if (!t) return '从未登录'
  const m = Math.round((Date.now() - new Date(t)) / 60000)
  return m < 60 ? `${Math.max(1, m)} 分钟前` : m < 1440 ? `${Math.round(m / 60)} 小时前` : m < 43200 ? `${Math.round(m / 1440)} 天前` : bjDay(t)
}
// 角色徽标分档：管理类实心、运维员描边、巡查员弱化（虚线 + 次要文字）
const ROLE_RANK = { platform_admin: 0, agent_admin: 1, tenant_admin: 2, site_manager: 3, operator: 4, viewer: 5 }
const roleClass = (code) => (code === 'viewer' ? 'border-dashed text-muted-foreground font-normal'
  : code === 'operator' ? 'border-foreground/30 text-foreground' : '')
const roleVariant = (code) => (code === 'operator' || code === 'viewer' ? 'outline' : 'default')
// 「更多」菜单按 section 分段：top → account → 每条授权一段
const sections = (acts) => acts.reduce((o, a) => {
  const last = o[o.length - 1]
  if (last && last.section === a.section) last.items.push(a); else o.push({ section: a.section, group: a.group, items: [a] })
  return o
}, []).sort((a, b) => SEC_RANK(a.section) - SEC_RANK(b.section))   // 账号级（重置 / 停用）紧跟「追加授权」，不被各站分组挤到滚动区下面
const SEC_RANK = (s) => (s === 'top' ? 0 : s === 'account' ? 1 : 2)
const rows = computed(() => (props.users || []).map((u) => {
  const roles = [...new Map(u.grants.map((g) => [g.role, { code: g.role, name: g.role_name }])).values()].sort((a, b) => (ROLE_RANK[a.code] ?? 9) - (ROLE_RANK[b.code] ?? 9))
  const sts = [...new Set(u.grants.map((g) => g.station_name).filter(Boolean))]
  const soon = u.grants.filter((g) => g.expires_at).map((g) => g.expires_at).sort()[0]
  const acts = props.actions ? rowActions(me.value, u, props.stations) : []
  return { u, roles, sts, soon, acts, secs: sections(acts) }
}))
</script>

<template>
  <div class="overflow-x-auto rounded-lg border">
    <Table class="min-w-[720px]">
      <TableHeader>
        <TableRow><TableHead class="sticky left-0 z-10 bg-background max-sm:border-r">成员</TableHead><TableHead>角色</TableHead><TableHead>可见项目</TableHead><TableHead class="w-28">最近登录</TableHead><TableHead class="w-20">状态</TableHead><TableHead class="w-12"><span class="sr-only">操作</span></TableHead></TableRow>
      </TableHeader>
      <TableBody>
        <TableRow v-for="r in rows" :key="r.u.id" :data-testid="`user-${r.u.login}`">
          <TableCell class="sticky left-0 z-10 bg-background max-sm:max-w-40 max-sm:border-r">
            <div class="flex items-center gap-3">
              <span class="flex size-8 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-semibold" aria-hidden="true">{{ (r.u.display_name || r.u.login).slice(0, 1) }}</span>
              <div class="min-w-0"><div class="truncate font-medium">{{ r.u.display_name }}</div><div class="truncate text-xs text-muted-foreground">{{ r.u.login }}</div></div>
            </div>
          </TableCell>
          <TableCell><div class="flex flex-wrap gap-1"><Badge v-for="x in r.roles" :key="x.code" :variant="roleVariant(x.code)" :class="roleClass(x.code)" :data-role="x.code">{{ x.name }}</Badge></div></TableCell>
          <TableCell class="max-w-64">
            <div class="truncate" :title="r.sts.join('、')">{{ r.sts.length ? (r.sts.length > 2 ? `${r.sts.slice(0, 2).join('、')} 等 ${r.sts.length} 个` : r.sts.join('、')) : '整个组织' }}</div>
            <div v-if="r.soon" class="text-xs text-muted-foreground">{{ bjDay(r.soon) }} 到期</div>
          </TableCell>
          <TableCell class="whitespace-nowrap text-muted-foreground">{{ ago(r.u.last_login_at) }}</TableCell>
          <TableCell>
            <span :class="['inline-flex items-center gap-1.5 whitespace-nowrap rounded-md border px-2 py-0.5 text-xs font-medium', r.u.status === 'active' ? 'border-emerald-600/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400' : 'border-border bg-muted text-muted-foreground']"><span :class="['size-1.5 rounded-full', r.u.status === 'active' ? 'bg-emerald-500' : 'bg-muted-foreground/60']" />{{ r.u.status === 'active' ? '启用' : '已停用' }}</span>
          </TableCell>
          <TableCell class="text-right">
            <DropdownMenu v-if="r.acts.length" :modal="false">
              <DropdownMenuTrigger as-child><Button variant="ghost" size="icon" class="size-8" :aria-label="`${r.u.display_name} 的更多操作`" data-testid="row-more"><MoreHorizontal /></Button></DropdownMenuTrigger>
              <DropdownMenuContent align="end" class="max-h-80 w-56 overflow-y-auto">
                <template v-for="(sec, i) in r.secs" :key="sec.section">
                  <DropdownMenuSeparator v-if="i" />
                  <DropdownMenuGroup>
                    <DropdownMenuLabel v-if="sec.group" class="truncate text-xs font-normal text-muted-foreground" :title="sec.group">{{ sec.group }}</DropdownMenuLabel>
                    <DropdownMenuItem v-for="a in sec.items" :key="a.key" :class="a.danger && 'text-destructive focus:text-destructive'" :data-testid="`act-${a.key}`" @select="emit('act', a, r.u)">{{ a.label }}</DropdownMenuItem>
                  </DropdownMenuGroup>
                </template>
              </DropdownMenuContent>
            </DropdownMenu>
          </TableCell>
        </TableRow>
        <TableRow v-if="!rows.length"><TableCell colspan="6" class="h-24 text-center text-muted-foreground">{{ empty }}</TableCell></TableRow>
      </TableBody>
    </Table>
  </div>
</template>
