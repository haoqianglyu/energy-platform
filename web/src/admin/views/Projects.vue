<script setup>
// 项目（= 站）列表。按 §1.3：平台管理员全部 + 服务商筛选 + 换服务商；服务商管理员本服务商（没有服务商列）、可登记；
// 客户侧（租户管理员 / 管理员 / 运维员 / 巡查员）只读，接口已裁掉服务商 id / 编码、区划码、创建时间、登记单。
// P1-08：加「阶段」列和筛选（跟进 / 已签合同 / 已交付）；原「状态」改名「运行状态」免得两个「状态」混。跟进阶段写「已跟进 N 天」，
// 超过提醒天数（后端 lead_overdue，天数是后端配置）标出来。
import { bjDay } from '@/format.js'
import TitleIcon from '../components/TitleIcon.vue'
import { ref, computed, onMounted } from 'vue'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import Combobox from '@/components/form/Combobox.vue'
import FacetFilter from '../components/FacetFilter.vue'
import SortHead from '../components/SortHead.vue'
import { useAgentOptions } from '../agentOptions.js'
import { useRouter, useRoute } from 'vue-router'
import { FolderClosed, Activity, WifiOff, Cable, Search, MoreHorizontal, Plus, X, ClipboardList, Eye } from '@lucide/vue'
import { Card, CardContent } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import ApplicationDrawer from '../components/ApplicationDrawer.vue'
import ChangeAgentDialog from '../components/ChangeAgentDialog.vue'
import LicenseBadge from '../components/LicenseBadge.vue'
import { LIC_LABEL, LIC_KEYS } from '../../license.js'
import { productsText } from '../../products.js'   // 模块不单独占一列（表已 8–9 列）：只开一个模块的在许可格里多一行「仅…」（P1-12）
import { api, errText } from '../api.js'
import { me, can } from '../me.js'
import { pending } from '../pending.js'
import { STATUS, TONE } from '../projects.js'
import { STAGE, STAGE_KEYS, STAGE_BADGE, leadText } from '../stage.js'
import ProjectPanel from '../components/drawer/ProjectPanel.vue'
import { useListDrawer } from '../drawer.js'

const router = useRouter(), route = useRoute()
const scope = computed(() => me.value?.caps?.projects?.scope)
const platform = computed(() => scope.value === 'platform'), agentSide = computed(() => scope.value === 'agent')
const canApply = computed(() => can('projects', 'rw') && (platform.value || agentSide.value))
const drawer = ref(false), change = ref(null)
// 服务端页码分页（列表分页规范第 8 项）：搜索 / 状态 / 许可 / 服务商 / 站房类型 / 排序 / 页码都进请求和地址栏。
// 运营概览跳过来带 ?status= / ?license_state=（逗号分隔），由 useServerList 从地址栏读进筛选；统计卡和提醒来自 facets
// 站房类型（P7）：名称、停用标记、排序随 facets 返回（facet_labels），客户侧不用调字典接口
const typeLabels = ref({})
let lblSeq = 0
const typeName = (v) => typeLabels.value[v]?.name || list.items.find((p) => p.station_type === v)?.station_type_name || v
const list = useServerList({ mode: 'page', url: true, router, route, pageSize: 20, debounce: { q: 300 },
  filters: { q: '', stage: [], status: [], license_state: [], agent_id: '', station_type: [] }, facets: ['stage', 'status', 'license_state', 'station_type'],
  fetch: async (p) => { const my = ++lblSeq; const r = await api.projects(p); if (my === lblSeq && r.facet_labels) typeLabels.value = r.facet_labels.station_type || {}; return r } })   // 只认最后一次请求的 labels（同 useServerList 的请求序号）
const rows = computed(() => (list.loaded || list.error ? list.items : null))
const loadErr = computed(() => (list.error ? `加载失败（${errText(list.error)}）` : ''))
const LIC_STATES = LIC_KEYS.filter((k) => k !== 'internal')   // 接口的 license_state 只有这六种（内部许可算 active；未开通只在跟进阶段）
const fc = (d) => list.facets?.[d] || {}
const facetDefs = computed(() => [
  { key: 'stage', label: '阶段', opts: STAGE_KEYS.map((v) => ({ v, t: STAGE[v], n: fc('stage')[v] || 0 })) },
  { key: 'status', label: '运行状态', opts: Object.entries(STATUS).map(([v, t]) => ({ v, t, n: fc('status')[v] || 0 })) },
  { key: 'license_state', label: '许可', opts: LIC_STATES.map((v) => ({ v, t: LIC_LABEL[v], n: fc('license_state')[v] || 0 })).filter((o) => o.n || list.filters.license_state.includes(o.v)) },
  { key: 'station_type', label: '站房类型', opts: [...new Set([...Object.keys(fc('station_type')), ...list.filters.station_type])].sort((a, b) => (typeLabels.value[a]?.sort ?? 1e9) - (typeLabels.value[b]?.sort ?? 1e9) || a.localeCompare(b))
    .map((v) => ({ v, t: typeName(v) + (typeLabels.value[v]?.status === 'disabled' ? '（已停用）' : ''), n: fc('station_type')[v] || 0 })) }])
// 服务商筛选（只有平台管理员）：远程搜索下拉，单选
const ag = useAgentOptions()
const agentOpts = ag.options(computed(() => list.filters.agent_id), (a) => ({ value: String(a.id), label: a.name, hint: a.code }))
onMounted(() => { if (platform.value) { ag.search(''); if (list.filters.agent_id) ag.ensure(list.filters.agent_id) } })
// 点行开右侧抽屉（?open=<id>）；行菜单「查看详情」仍直接进详情页
const { current: cur, close: closeRow, step, rowAttrs, narrow } = useListDrawer(rows)
const anyFilter = computed(() => !!(list.filters.q || list.filters.stage.length || list.filters.status.length || list.filters.agent_id || list.filters.station_type.length || list.filters.license_state.length))
const resetFilters = () => Object.assign(list.filters, { q: '', stage: [], status: [], license_state: [], agent_id: '', station_type: [] })
const sum = (o) => Object.values(o).reduce((a, n) => a + n, 0)
const stat = computed(() => ({ all: sum(fc('status')), ...fc('status') }))
// 站内提醒：列表上方一行，点一下只看该状态（30 天内到期 / 宽限期 / 已停服）
const remind = computed(() => ['expiring', 'grace', 'suspended'].map((k) => ({ k, n: fc('license_state')[k] || 0 })).filter((x) => x.n))
const onlyLic = computed(() => (list.filters.license_state.length === 1 ? list.filters.license_state[0] : null))
const only = (k) => { list.filters.license_state = onlyLic.value === k ? [] : [k] }
const day = (t) => bjDay(t)   // 北京时间取日期，不截 UTC 字符串
const cols = computed(() => 6 + (agentSide.value ? 0 : 1) + (platform.value || agentSide.value ? 1 : 0) + 1)
const onSaved = () => list.reload()
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="projects-page">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />项目</h1>
        <p class="mt-1 text-sm text-muted-foreground">{{ platform ? '全部项目。新项目先由服务商登记，平台审核通过后建站。' : agentSide ? '你名下的项目。新项目先登记，平台审核通过后出现在这里。' : '你能查看的项目。项目信息由服务商和平台维护。' }}</p>
      </div>
      <div class="flex flex-wrap gap-2">
        <Button v-if="platform || agentSide" variant="outline" data-testid="go-applications" @click="router.push('/projects/applications')">
          <ClipboardList />{{ platform ? '登记审核' : '我的登记' }}<Badge v-if="platform && pending" class="ml-0.5 rounded-full bg-[var(--ui-warning)]/15 px-1.5 text-[var(--ui-warning-ink)] tabular-nums" variant="secondary">{{ pending }}</Badge>
        </Button>
        <Button v-if="canApply" data-testid="project-apply" @click="drawer = true"><Plus />登记项目</Button>
        <Badge v-if="!can('projects', 'rw')" variant="outline" class="h-9 gap-1.5 px-3 text-muted-foreground"><Eye class="size-3.5" />只读</Badge>
      </div>
    </div>

    <div class="grid grid-cols-2 gap-4 lg:grid-cols-4">
      <Card v-for="c in [{ k: '项目', v: stat.all, icon: FolderClosed, tone: 'project', sub: anyFilter ? '符合其他筛选条件' : '可见范围内' },
        { k: '运行', v: stat.online || 0, icon: Activity, tone: 'success', st: 1, sub: '近 30 秒有数据' }, { k: '离线', v: stat.offline || 0, icon: WifiOff, tone: 'destructive', st: 1, sub: '网关已接入但无数据' },
        { k: '接入中', v: stat.pending || 0, icon: Cable, tone: 'warning', st: 1, sub: '已建站，网关未接通' }]" :key="c.k" class="ac-stat gap-0 py-4" :data-ac="!c.tone ? undefined : !c.st || (list.facets && c.v) ? c.tone : 'none'">
        <CardContent class="px-5">
          <div class="flex items-center justify-between text-sm text-muted-foreground">{{ c.k }}<span class="ac-ico -my-1"><component :is="c.icon" /></span></div>
          <div class="mt-1 font-serif text-3xl font-semibold tabular-nums">{{ list.facets ? c.v : '—' }}</div>
          <div class="mt-1 text-xs text-muted-foreground">{{ c.sub }}</div>
        </CardContent>
      </Card>
    </div>

    <div class="flex flex-wrap items-center gap-2">
      <div class="relative w-full sm:w-80">
        <Search class="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input v-model="list.filters.q" placeholder="搜索项目、站码、客户或地址…" class="pl-8" data-testid="project-search" />
      </div>
      <FacetFilter v-for="f in facetDefs" :key="f.key" :fkey="f.key" :label="f.label" :opts="f.opts" :sel="list.filters[f.key]" @update:sel="(v) => (list.filters[f.key] = v)" />
      <Combobox v-if="platform" v-model="list.filters.agent_id" :options="agentOpts" remote placeholder="全部服务商" search-placeholder="搜索服务商…" clear-text="全部服务商" empty="没有匹配的服务商" class="h-9 w-full border-dashed sm:w-48" data-testid="facet-agent" @search="ag.search" />
      <Button v-if="anyFilter" variant="ghost" size="sm" class="h-9" @click="resetFilters">重置<X /></Button>
    </div>

    <div v-if="remind.length" class="-mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm" data-testid="license-remind">
      <span class="text-muted-foreground">年费许可：</span>
      <button v-for="r in remind" :key="r.k" type="button" :data-testid="`remind-${r.k}`" class="rounded-md px-1.5 py-0.5 underline-offset-4 hover:underline"
        :class="[{ expiring: 'text-[var(--ui-warning-ink)]', grace: 'text-[var(--ui-orange-ink)]', suspended: 'text-destructive' }[r.k], onlyLic === r.k && 'bg-accent']"
        @click="only(r.k)">{{ LIC_LABEL[r.k] }} {{ r.n }} 个</button>
    </div>

    <div class="overflow-x-auto rounded-lg border" data-testid="projects-table" :class="list.loading && rows ? 'opacity-60' : ''">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead class="sm:min-w-52"><span class="flex flex-wrap items-center gap-x-4"><SortHead :list="list" field="name" label="项目" /><!-- 手机上别的列收起了，按它们排序放到这里 --><span class="flex items-center gap-x-4 sm:hidden" data-testid="projects-sort-m"><SortHead :list="list" field="license_end" label="年费许可" /><SortHead v-if="platform || agentSide" :list="list" field="created_at" label="创建时间" first="desc" /></span></span></TableHead><TableHead class="min-w-40 max-sm:hidden">客户</TableHead>
            <TableHead v-if="!agentSide" class="max-sm:hidden">服务商</TableHead><TableHead class="max-sm:hidden">站房类型</TableHead><TableHead class="max-sm:hidden">阶段</TableHead><TableHead class="max-sm:hidden">运行状态</TableHead><TableHead class="max-sm:hidden"><SortHead :list="list" field="license_end" label="年费许可" /></TableHead>
            <TableHead v-if="platform || agentSide" class="max-sm:hidden"><SortHead :list="list" field="created_at" label="创建时间" first="desc" /></TableHead><TableHead class="w-10" />
          </TableRow>
        </TableHeader>
        <TableBody>
          <template v-if="!rows"><TableRow v-for="i in 5" :key="i"><TableCell :colspan="cols"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <TableRow v-for="p in rows" v-else :key="p.id" v-bind="rowAttrs(p)" class="cursor-pointer" :data-testid="`project-row-${p.code}`">
            <TableCell class="max-sm:whitespace-normal max-sm:[overflow-wrap:anywhere]"><div class="font-medium">{{ p.name }}</div>
              <!-- 手机只有「项目 + 操作」两列：客户、阶段、运行状态、年费许可并到这一格，不用横着滑 -->
              <div class="mt-1 flex flex-col gap-1.5 sm:hidden" :data-testid="`project-sub-${p.code}`">
                <span class="text-xs text-muted-foreground">{{ p.tenant.name }}</span>
                <span class="flex flex-wrap items-start gap-x-2 gap-y-1">
                  <Badge v-if="p.stage" variant="outline" class="whitespace-nowrap" :class="STAGE_BADGE[p.stage]">{{ STAGE[p.stage] || p.stage_name }}</Badge>
                  <span v-if="leadText(p)" class="whitespace-nowrap text-xs leading-5.5 tabular-nums" :class="p.lead_overdue ? 'font-medium text-[var(--ui-warning-ink)]' : 'text-muted-foreground'">{{ leadText(p) }}<template v-if="p.lead_overdue"> · 超期</template></span>
                  <span class="ac-badge" :data-ac="TONE[p.status]">{{ STATUS[p.status] }}</span><LicenseBadge :lic="p.license" days />
                  <span v-if="p.license?.products?.length === 1" class="text-xs leading-5.5 text-muted-foreground">仅{{ productsText(p.license.products) }}</span>
                </span>
              </div></TableCell>
            <TableCell class="max-sm:hidden"><div class="max-w-64 truncate">{{ p.tenant.name }}</div><div class="max-w-64 truncate text-xs text-muted-foreground">{{ p.address }}</div></TableCell>
            <TableCell v-if="!agentSide" class="whitespace-nowrap max-sm:hidden">
              <span class="flex items-center gap-1.5">{{ p.agent.name }}<Badge v-if="p.agent.is_direct" variant="outline" class="border-primary/40 text-primary">直营</Badge></span>
            </TableCell>
            <TableCell class="whitespace-nowrap max-sm:hidden">{{ p.station_type_name }}</TableCell>
            <TableCell class="max-sm:hidden" :data-testid="`stage-cell-${p.code}`">
              <span v-if="p.stage" class="inline-flex flex-col items-start gap-0.5">
                <Badge variant="outline" class="whitespace-nowrap" :class="STAGE_BADGE[p.stage]" :data-stage="p.stage">{{ STAGE[p.stage] || p.stage_name }}</Badge>
                <span v-if="leadText(p)" class="whitespace-nowrap pl-0.5 text-xs tabular-nums" :class="p.lead_overdue ? 'font-medium text-[var(--ui-warning-ink)]' : 'text-muted-foreground'"
                  :data-overdue="p.lead_overdue ? '1' : undefined" :title="p.lead_overdue ? '跟进超过提醒天数（只提醒，不自动处理）' : undefined">{{ leadText(p) }}<template v-if="p.lead_overdue"> · 超期</template></span>
              </span>
              <span v-else class="text-muted-foreground">—</span>
            </TableCell>
            <TableCell class="max-sm:hidden"><span class="ac-badge" :data-ac="TONE[p.status]">{{ STATUS[p.status] }}</span></TableCell>
            <TableCell class="max-sm:hidden" :data-testid="`lic-cell-${p.code}`"><LicenseBadge :lic="p.license" days /><div v-if="p.license?.products?.length === 1" class="mt-0.5 text-xs text-muted-foreground" data-testid="lic-cell-products">仅{{ productsText(p.license.products) }}</div></TableCell>
            <TableCell v-if="platform || agentSide" class="whitespace-nowrap max-sm:hidden tabular-nums text-muted-foreground">{{ day(p.created_at) }}</TableCell>
            <TableCell @click.stop>
              <DropdownMenu :modal="false">
                <DropdownMenuTrigger as-child><Button variant="ghost" size="icon" class="size-8 max-sm:size-10" aria-label="操作" :data-testid="`project-menu-${p.code}`"><MoreHorizontal /></Button></DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem @select="router.push(`/projects/${p.id}`)">查看详情</DropdownMenuItem>
                  <template v-if="platform && can('projects', 'rw')"><DropdownMenuSeparator /><DropdownMenuItem variant="destructive" data-testid="menu-change-agent" @select="change = p">换服务商…</DropdownMenuItem></template>
                </DropdownMenuContent>
              </DropdownMenu>
            </TableCell>
          </TableRow>
          <TableRow v-if="rows && !rows.length"><TableCell :colspan="cols" class="h-24 text-center text-muted-foreground">{{ loadErr || (anyFilter ? '没有符合条件的项目' : canApply ? '还没有项目。点「登记项目」提交第一个。' : '还没有可查看的项目') }}</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>
    <ListPager :list="list" />

    <ProjectPanel :project="cur" :narrow="narrow" @close="closeRow" @step="step" />
    <ApplicationDrawer v-model:open="drawer" @view="router.push('/projects/applications')" />
    <ChangeAgentDialog :open="!!change" :project="change" @update:open="(o) => !o && (change = null)" @saved="onSaved" />
  </div>
</template>
