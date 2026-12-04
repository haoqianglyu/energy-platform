<script setup>
// 代理商列表（平台管理员）。代理商管理员按矩阵「只有自己的档案页，没有列表和按钮」：直接跳到自己的详情。
// 写按钮只认 can('agents', 'rw')（GET /api/admin/me）。
import { bjDay } from '@/format.js'
import TitleIcon from '../components/TitleIcon.vue'
import { ref, reactive, computed, onMounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import { Building2, FolderClosed, Users, Search, CirclePlus, Check, MoreHorizontal, Plus, X } from '@lucide/vue'
import { Card, CardContent } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import AgentDrawer from '../components/AgentDrawer.vue'
import ConfirmDanger from '../components/ConfirmDanger.vue'
import { api, errText } from '../api.js'
import { me, can } from '../me.js'
import { PROVINCES, regionsLabel } from '../regions.js'
import AgentPanel from '../components/drawer/AgentPanel.vue'
import { useListDrawer } from '../drawer.js'

const router = useRouter(), route = useRoute()
const drawer = reactive({ open: false, agent: null })
const danger = reactive({ open: false, agent: null, busy: false, error: '' })
const flash = ref(null)
const rw = computed(() => can('agents', 'rw'))
const platform = computed(() => me.value?.caps?.agents?.scope === 'platform')

// 服务端页码分页（列表分页规范第 7 项）：搜索 / 地区 / 状态 / 页码都进请求和地址栏；统计卡来自 summary，筛选项计数来自 facets
const summary = ref(null)
const list = useServerList({ mode: 'page', url: true, router, route, pageSize: 20, debounce: { q: 300 },
  filters: { q: '', province: [], status: [] }, facets: ['status', 'province'],
  fetch: async (p) => { const r = await api.agents(p.facets ? { ...p, summary: 1 } : p); if (r.summary) summary.value = r.summary; return r } })
const rows = computed(() => (list.loaded || list.error ? list.items : null))
const loadErr = computed(() => (list.error ? `加载失败（${errText(list.error)}）` : ''))
// 代理商管理员按矩阵没有列表：取自己那一家（page_size=1）直接跳详情
onMounted(async () => {
  if (platform.value) return
  try { const r = await api.agents({ page_size: 1 }); if (r.items.length) router.replace(`/agents/${r.items[0].id}`) } catch { /* 列表照常显示错误 */ }
})

const STATUS = { active: '启用', disabled: '停用' }
const provOpts = computed(() => {
  const n = list.facets?.province || {}, sel = list.filters.province
  return PROVINCES.filter((p) => n[p.code] || sel.includes(p.code)).map((p) => ({ code: p.code, name: p.name, n: n[p.code] || 0 }))
})
const anyFilter = computed(() => !!(list.filters.q || list.filters.province.length || list.filters.status.length))
const resetFilters = () => Object.assign(list.filters, { q: '', province: [], status: [] })
// 点行开右侧抽屉（?open=<id>）；行菜单「查看详情」仍直接进详情页
const { current: cur, close: closeRow, step, rowAttrs, narrow } = useListDrawer(rows)
const stats = computed(() => {
  const m = summary.value || {}
  return { n: m.agents ?? 0, on: m.active ?? 0, off: m.disabled ?? 0, projects: m.projects ?? 0, direct: m.direct_projects ?? 0, users: m.users ?? 0 }
})
const toggle = (key, v) => { const cur = list.filters[key]; list.filters[key] = cur.includes(v) ? cur.filter((x) => x !== v) : [...cur, v] }
const mask = (p) => (p && p.length === 11 ? `${p.slice(0, 3)} **** ${p.slice(7)}` : p || '')
const day = (t) => bjDay(t)   // 北京时间取日期，不截 UTC 字符串

function openNew() { drawer.agent = null; drawer.open = true }
function openEdit(a) { drawer.agent = a; drawer.open = true }
async function onSaved(a) {
  // 重新拉列表和统计：新建时管理员账号是第二个请求，账号数 / 统计卡要以后端为准
  api.agents({ page_size: 1, summary: 1 }).then((r) => { summary.value = r.summary }).catch(() => {})
  await list.reload()
  flash.value = a.id; setTimeout(() => { if (flash.value === a.id) flash.value = null }, 2400)
}
function askStatus(a) { Object.assign(danger, { open: true, agent: a, busy: false, error: '' }) }
async function doStatus(confirm) {
  const a = danger.agent; danger.busy = true; danger.error = ''
  try { onSaved(await api.setAgentStatus(a.id, a.status !== 'active', confirm)); danger.open = false }
  catch (e) { danger.error = errText(e) } finally { danger.busy = false }
}
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="agents-page">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />代理商</h1>
        <p class="mt-1 text-sm text-muted-foreground">管理代理商及其名下项目与账号。代理商管理员只能看到分配给自己的项目。</p>
      </div>
      <Button v-if="rw" data-testid="agent-new" @click="openNew"><Plus />新建代理商</Button>
    </div>

    <div class="grid gap-4 sm:grid-cols-3">
      <Card v-for="c in [
        { k: '代理商', v: stats.n, icon: Building2, tone: 'agent', sub: `启用 ${stats.on} · 停用 ${stats.off}` },
        { k: '名下项目', v: stats.projects, icon: FolderClosed, tone: 'project', sub: `其中直营 ${stats.direct}` },
        { k: '代理商账号', v: stats.users, icon: Users, tone: 'account', sub: '代理商管理员（有效）' }]" :key="c.k" class="ac-stat gap-0 py-4" :data-ac="!c.tone ? undefined : !c.st || (rows && c.v) ? c.tone : 'none'">
        <CardContent class="px-5">
          <div class="flex items-center justify-between text-sm text-muted-foreground">{{ c.k }}<span class="ac-ico -my-1"><component :is="c.icon" /></span></div>
          <div class="mt-1 font-serif text-3xl font-semibold tabular-nums">{{ rows ? c.v : '—' }}</div>
          <div class="mt-1 text-xs text-muted-foreground">{{ c.sub }}</div>
        </CardContent>
      </Card>
    </div>

    <div class="flex flex-wrap items-center gap-2">
      <div class="relative w-full sm:w-80">
        <Search class="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input v-model="list.filters.q" placeholder="搜索名称、编码、联系人或手机号…" class="pl-8" data-testid="agent-search" />
      </div>
      <Popover v-for="fc in [{ key: 'province', tid: 'region', label: '地区', sel: list.filters.province, opts: provOpts.map((p) => ({ v: p.code, t: p.name, n: p.n })) },
        { key: 'status', tid: 'status', label: '状态', sel: list.filters.status, opts: Object.entries(STATUS).map(([v, t]) => ({ v, t, n: list.facets?.status?.[v] ?? 0 })) }]" :key="fc.key" :modal="false">
        <PopoverTrigger as-child>
          <Button variant="outline" size="sm" class="h-9 border-dashed" :data-testid="`facet-${fc.tid}`">
            <CirclePlus />{{ fc.label }}
            <template v-if="fc.sel.length"><span class="mx-1 h-4 w-px bg-border" /><Badge variant="secondary" class="rounded-sm px-1 font-normal">{{ fc.sel.length > 2 ? `已选 ${fc.sel.length}` : fc.opts.filter((o) => fc.sel.includes(o.v)).map((o) => o.t).join('、') }}</Badge></template>
          </Button>
        </PopoverTrigger>
        <PopoverContent align="start" class="w-52 p-1">
          <button v-for="o in fc.opts" :key="o.v" type="button" role="checkbox" :aria-checked="fc.sel.includes(o.v)" class="flex w-full items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-accent" @click="toggle(fc.key, o.v)">
            <span class="flex size-4 items-center justify-center rounded-[4px] border" :class="fc.sel.includes(o.v) ? 'border-primary bg-primary text-primary-foreground' : 'border-input'"><Check v-if="fc.sel.includes(o.v)" class="size-3" /></span>
            <span class="flex-1 text-left">{{ o.t }}</span><span class="text-xs tabular-nums text-muted-foreground">{{ o.n }}</span>
          </button>
          <p v-if="!fc.opts.length" class="px-2 py-1.5 text-sm text-muted-foreground">无</p>
          <button v-if="fc.sel.length" type="button" class="mt-1 w-full border-t px-2 pt-1.5 pb-1 text-center text-sm hover:bg-accent" @click="list.filters[fc.key] = []">清除筛选</button>
        </PopoverContent>
      </Popover>
      <Button v-if="anyFilter" variant="ghost" size="sm" class="h-9" @click="resetFilters">重置<X /></Button>
    </div>

    <div class="overflow-x-auto rounded-lg border">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead class="min-w-56">名称</TableHead><TableHead>地区</TableHead><TableHead class="text-right">项目数</TableHead>
            <TableHead class="text-right">账号数</TableHead><TableHead>状态</TableHead><TableHead>创建时间</TableHead><TableHead class="w-10" />
          </TableRow>
        </TableHeader>
        <TableBody>
          <template v-if="!rows"><TableRow v-for="i in 5" :key="i"><TableCell colspan="7"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <TableRow v-for="a in rows" v-else :key="a.id" v-bind="rowAttrs(a)" class="cursor-pointer transition-colors" :class="flash === a.id ? 'bg-primary/10 warm:bg-accent' : ''" :data-testid="`agent-row-${a.code}`">
            <TableCell>
              <div class="flex items-center gap-3">
                <span class="flex size-8 shrink-0 items-center justify-center rounded-md text-sm font-medium" :class="a.is_direct ? 'bg-primary text-primary-foreground' : 'bg-muted text-muted-foreground'">{{ a.name.slice(0, 1) }}</span>
                <div class="min-w-0">
                  <div class="flex items-center gap-2 font-medium">{{ a.name }}<Badge v-if="a.is_direct" variant="outline" class="border-primary/40 text-primary">直营</Badge></div>
                  <div v-if="a.contact_name" class="text-xs text-muted-foreground">{{ a.contact_name }} · {{ mask(a.contact_phone) }}</div>
                </div>
              </div>
            </TableCell>
            <TableCell class="whitespace-nowrap">{{ regionsLabel(a.region_codes) }}</TableCell>
            <TableCell class="text-right tabular-nums">{{ a.project_count }}</TableCell>
            <TableCell class="text-right tabular-nums">{{ a.user_count }}</TableCell>
            <TableCell>
              <span class="ac-badge" :data-ac="a.status === 'active' ? 'success' : 'info'">{{ STATUS[a.status] || a.status }}</span>
            </TableCell>
            <TableCell class="whitespace-nowrap tabular-nums text-muted-foreground">{{ day(a.created_at) }}</TableCell>
            <TableCell @click.stop>
              <DropdownMenu :modal="false">
                <DropdownMenuTrigger as-child><Button variant="ghost" size="icon" class="size-8" aria-label="操作" :data-testid="`agent-menu-${a.code}`"><MoreHorizontal /></Button></DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem @select="router.push(`/agents/${a.id}`)">查看详情</DropdownMenuItem>
                  <template v-if="rw">
                    <DropdownMenuItem data-testid="menu-edit" @select="openEdit(a)">编辑</DropdownMenuItem>
                    <template v-if="!a.is_direct">
                      <DropdownMenuSeparator />
                      <DropdownMenuItem :variant="a.status === 'active' ? 'destructive' : 'default'" data-testid="menu-status" @select="askStatus(a)">{{ a.status === 'active' ? '停用…' : '启用…' }}</DropdownMenuItem>
                    </template>
                  </template>
                </DropdownMenuContent>
              </DropdownMenu>
            </TableCell>
          </TableRow>
          <TableRow v-if="rows && !rows.length"><TableCell colspan="7" class="h-24 text-center text-muted-foreground">{{ loadErr || '没有符合条件的代理商' }}</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>
    <ListPager :list="list" />

    <AgentPanel :agent="cur" :narrow="narrow" @close="closeRow" @step="step" @edit="openEdit" />
    <AgentDrawer v-model:open="drawer.open" :agent="drawer.agent" @saved="onSaved" />
    <ConfirmDanger v-if="danger.agent" v-model:open="danger.open" :expect="danger.agent.code" :busy="danger.busy" :error="danger.error"
      :title="danger.agent.status === 'active' ? `停用「${danger.agent.name}」？` : `启用「${danger.agent.name}」？`"
      :description="danger.agent.status === 'active' ? '停用后该代理商的管理员立即退出且无法登录；名下项目不受影响，数据照常采集。' : '启用后该代理商的管理员可重新登录。'"
      :confirm-text="danger.agent.status === 'active' ? '停用' : '启用'" @confirm="doStatus" />
  </div>
</template>
