<script setup>
// 项目（= 站）列表。按 §1.3：平台管理员全部 + 代理商筛选 + 换代理商；代理商管理员本代理商（没有代理商列）、可报备；
// 客户侧（租户管理员 / 管理员 / 运维员 / 巡查员）只读，接口已裁掉代理商 id / 编码、区划码、创建时间、报备单。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, reactive, computed, watch, onMounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { FolderClosed, Activity, WifiOff, Cable, Search, CirclePlus, Check, MoreHorizontal, Plus, X, ClipboardList, Eye } from '@lucide/vue'
import { Card, CardContent } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import ApplicationDrawer from '../components/ApplicationDrawer.vue'
import ChangeAgentDialog from '../components/ChangeAgentDialog.vue'
import LicenseBadge from '../components/LicenseBadge.vue'
import { LIC_LABEL, LIC_KEYS, licKey } from '../../license.js'
import { api, errText } from '../api.js'
import { me, can } from '../me.js'
import { pending } from '../pending.js'
import { STATUS, dot, TONE } from '../projects.js'
import ProjectPanel from '../components/drawer/ProjectPanel.vue'
import { useListDrawer } from '../drawer.js'

const router = useRouter()
const scope = computed(() => me.value?.caps?.projects?.scope)
const platform = computed(() => scope.value === 'platform'), agentSide = computed(() => scope.value === 'agent')
const canApply = computed(() => can('projects', 'rw') && (platform.value || agentSide.value))
const rows = ref(null), loadErr = ref(''), q = ref('')
const fStatus = reactive(new Set()), fAgent = reactive(new Set()), fType = reactive(new Set()), fLic = reactive(new Set())
const drawer = ref(false), change = ref(null)
// 运营概览跳过来带 ?status= / ?license_state=（逗号分隔），初始化成筛选
const route = useRoute()
const Q_OK = { status: new Set(Object.keys(STATUS)), license_state: new Set(LIC_KEYS) }   // 白名单：未知值不变成看不见的筛选
function fromQuery() {
  for (const [k, set] of [['status', fStatus], ['license_state', fLic]]) {
    set.clear(); String(route.query[k] || '').split(',').filter((v) => Q_OK[k].has(v)).forEach((v) => set.add(v))
  }
}
fromQuery()
watch(() => [route.query.status, route.query.license_state], fromQuery)   // 同一路由只改 query（组件复用）也同步；去掉参数 = 清空

async function load() { try { rows.value = await api.projects() } catch (e) { loadErr.value = `加载失败（${errText(e)}）`; rows.value = [] } }
onMounted(load)
const count = (pred) => (rows.value || []).filter(pred).length
const facets = computed(() => {
  const r = rows.value || [], out = [
    { key: 'status', label: '状态', set: fStatus, opts: Object.entries(STATUS).map(([v, t]) => ({ v, t, n: count((p) => p.status === v) })) },
    { key: 'lic', label: '许可', set: fLic, opts: LIC_KEYS.map((v) => ({ v, t: LIC_LABEL[v], n: count((p) => licKey(p.license) === v) })).filter((o) => o.n || fLic.has(o.v)) },
    { key: 'type', label: '站房类型', set: fType, opts: [...new Map(r.map((p) => [p.station_type, p.station_type_name])).entries()].map(([v, t]) => ({ v, t, n: count((p) => p.station_type === v) })) }]
  if (platform.value) out.splice(1, 0, { key: 'agent', label: '代理商', set: fAgent, opts: [...new Map(r.map((p) => [p.agent.id, p.agent.name])).entries()].map(([v, t]) => ({ v, t, n: count((p) => p.agent.id === v) })) })
  return out
})
const filtered = computed(() => {
  const k = q.value.trim().toLowerCase()
  return (rows.value || []).filter((p) => (!k || [p.name, p.code, p.tenant.name, p.agent.name, p.address].some((v) => (v || '').toLowerCase().includes(k)))
    && (!fStatus.size || fStatus.has(p.status)) && (!fAgent.size || fAgent.has(p.agent.id)) && (!fType.size || fType.has(p.station_type)) && (!fLic.size || fLic.has(licKey(p.license))))
})
// 点行开右侧抽屉（?open=<id>）；行菜单「查看详情」仍直接进详情页
const { current: cur, close: closeRow, step, rowAttrs, narrow } = useListDrawer(filtered, { all: rows })
const anyFilter = computed(() => q.value || fStatus.size || fAgent.size || fType.size || fLic.size)
// 站内提醒：列表上方一行，点一下只看该状态（30 天内到期 / 宽限期 / 已停服）
const remind = computed(() => ['expiring', 'grace', 'suspended'].map((k) => ({ k, n: count((p) => licKey(p.license) === k) })).filter((x) => x.n))
const only = (k) => { const on = fLic.size === 1 && fLic.has(k); fLic.clear(); if (!on) fLic.add(k) }
const toggle = (set, v) => (set.has(v) ? set.delete(v) : set.add(v))
const day = (t) => (t ? t.slice(0, 10) : '—')
const cols = computed(() => 5 + (agentSide.value ? 0 : 1) + (platform.value || agentSide.value ? 1 : 0) + 1)
function onSaved(p) { const i = rows.value.findIndex((x) => x.id === p.id); if (i >= 0) rows.value[i] = { ...rows.value[i], ...p } }
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="projects-page">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />项目</h1>
        <p class="mt-1 text-sm text-muted-foreground">{{ platform ? '全部项目。新项目先由代理商报备，平台审核通过后建站。' : agentSide ? '你名下的项目。新项目先报备，平台审核通过后出现在这里。' : '你能查看的项目。项目信息由代理商和平台维护。' }}</p>
      </div>
      <div class="flex flex-wrap gap-2">
        <Button v-if="platform || agentSide" variant="outline" data-testid="go-applications" @click="router.push('/projects/applications')">
          <ClipboardList />{{ platform ? '报备审核' : '我的报备' }}<Badge v-if="platform && pending" class="ml-0.5 rounded-full bg-[var(--ui-warning)]/15 px-1.5 text-[var(--ui-warning-ink)] tabular-nums" variant="secondary">{{ pending }}</Badge>
        </Button>
        <Button v-if="canApply" data-testid="project-apply" @click="drawer = true"><Plus />报备项目</Button>
        <Badge v-if="!can('projects', 'rw')" variant="outline" class="h-9 gap-1.5 px-3 text-muted-foreground"><Eye class="size-3.5" />只读</Badge>
      </div>
    </div>

    <div class="grid grid-cols-2 gap-4 lg:grid-cols-4">
      <Card v-for="c in [{ k: '项目', v: rows?.length, icon: FolderClosed, tone: 'project', sub: platform ? `${new Set((rows || []).map((p) => p.agent.id)).size} 个代理商` : '可见范围内' },
        { k: '运行', v: count((p) => p.status === 'online'), icon: Activity, tone: 'success', st: 1, sub: '近 30 秒有数据' }, { k: '离线', v: count((p) => p.status === 'offline'), icon: WifiOff, tone: 'destructive', st: 1, sub: '网关已接入但无数据' },
        { k: '接入中', v: count((p) => p.status === 'pending'), icon: Cable, tone: 'warning', st: 1, sub: '已建站，网关未接通' }]" :key="c.k" class="ac-stat gap-0 py-4" :data-ac="!c.tone ? undefined : !c.st || (rows && c.v) ? c.tone : 'none'">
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
        <Input v-model="q" placeholder="搜索项目、站码、客户或地址…" class="pl-8" data-testid="project-search" />
      </div>
      <Popover v-for="fc in facets" :key="fc.key" :modal="false">
        <PopoverTrigger as-child>
          <Button variant="outline" size="sm" class="h-9 border-dashed" :data-testid="`facet-${fc.key}`">
            <CirclePlus />{{ fc.label }}
            <template v-if="fc.set.size"><span class="mx-1 h-4 w-px bg-border" /><Badge variant="secondary" class="rounded-sm px-1 font-normal">{{ fc.set.size > 2 ? `已选 ${fc.set.size}` : fc.opts.filter((o) => fc.set.has(o.v)).map((o) => o.t).join('、') }}</Badge></template>
          </Button>
        </PopoverTrigger>
        <PopoverContent align="start" class="w-60 p-1">
          <button v-for="o in fc.opts" :key="o.v" type="button" role="checkbox" :aria-checked="fc.set.has(o.v)" :data-testid="`opt-${fc.key}-${o.v}`" class="flex w-full items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-accent" @click="toggle(fc.set, o.v)">
            <span class="flex size-4 items-center justify-center rounded-[4px] border" :class="fc.set.has(o.v) ? 'border-primary bg-primary text-primary-foreground' : 'border-input'"><Check v-if="fc.set.has(o.v)" class="size-3" /></span>
            <span class="flex-1 truncate text-left">{{ o.t }}</span><span class="text-xs tabular-nums text-muted-foreground">{{ o.n }}</span>
          </button>
          <button v-if="fc.set.size" type="button" class="mt-1 w-full border-t px-2 pt-1.5 pb-1 text-center text-sm hover:bg-accent" @click="fc.set.clear()">清除筛选</button>
        </PopoverContent>
      </Popover>
      <Button v-if="anyFilter" variant="ghost" size="sm" class="h-9" @click="q = ''; fStatus.clear(); fAgent.clear(); fType.clear(); fLic.clear()">重置<X /></Button>
    </div>

    <div v-if="remind.length" class="-mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm" data-testid="license-remind">
      <span class="text-muted-foreground">年费许可：</span>
      <button v-for="r in remind" :key="r.k" type="button" :data-testid="`remind-${r.k}`" class="rounded-md px-1.5 py-0.5 underline-offset-4 hover:underline"
        :class="[{ expiring: 'text-[var(--ui-warning-ink)]', grace: 'text-[var(--ui-orange-ink)]', suspended: 'text-destructive' }[r.k], fLic.size === 1 && fLic.has(r.k) && 'bg-accent']"
        @click="only(r.k)">{{ LIC_LABEL[r.k] }} {{ r.n }} 个</button>
    </div>

    <div class="overflow-x-auto rounded-lg border">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead class="min-w-52">项目</TableHead><TableHead class="min-w-40">客户</TableHead>
            <TableHead v-if="!agentSide">{{ platform ? '代理商' : '服务商' }}</TableHead><TableHead>站房类型</TableHead><TableHead>状态</TableHead><TableHead>年费许可</TableHead>
            <TableHead v-if="platform || agentSide">创建时间</TableHead><TableHead class="w-10" />
          </TableRow>
        </TableHeader>
        <TableBody>
          <template v-if="!rows"><TableRow v-for="i in 5" :key="i"><TableCell :colspan="cols"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <TableRow v-for="p in filtered" v-else :key="p.id" v-bind="rowAttrs(p)" class="cursor-pointer" :data-testid="`project-row-${p.code}`">
            <TableCell><div class="font-medium">{{ p.name }}</div></TableCell>
            <TableCell><div class="max-w-64 truncate">{{ p.tenant.name }}</div><div class="max-w-64 truncate text-xs text-muted-foreground">{{ p.address }}</div></TableCell>
            <TableCell v-if="!agentSide" class="whitespace-nowrap">
              <span class="flex items-center gap-1.5">{{ p.agent.name }}<Badge v-if="p.agent.is_direct" variant="outline" class="border-primary/40 text-primary">直营</Badge></span>
            </TableCell>
            <TableCell class="whitespace-nowrap">{{ p.station_type_name }}</TableCell>
            <TableCell><span class="ac-badge" :data-ac="TONE[p.status]">{{ STATUS[p.status] }}</span></TableCell>
            <TableCell :data-testid="`lic-cell-${p.code}`"><LicenseBadge :lic="p.license" days /></TableCell>
            <TableCell v-if="platform || agentSide" class="whitespace-nowrap tabular-nums text-muted-foreground">{{ day(p.created_at) }}</TableCell>
            <TableCell @click.stop>
              <DropdownMenu :modal="false">
                <DropdownMenuTrigger as-child><Button variant="ghost" size="icon" class="size-8" aria-label="操作" :data-testid="`project-menu-${p.code}`"><MoreHorizontal /></Button></DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem @select="router.push(`/projects/${p.id}`)">查看详情</DropdownMenuItem>
                  <template v-if="platform && can('projects', 'rw')"><DropdownMenuSeparator /><DropdownMenuItem variant="destructive" data-testid="menu-change-agent" @select="change = p">换代理商…</DropdownMenuItem></template>
                </DropdownMenuContent>
              </DropdownMenu>
            </TableCell>
          </TableRow>
          <TableRow v-if="rows && !filtered.length"><TableCell :colspan="cols" class="h-24 text-center text-muted-foreground">{{ loadErr || (anyFilter ? '没有符合条件的项目' : canApply ? '还没有项目。点「报备项目」提交第一个。' : '还没有可查看的项目') }}</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>
    <div class="text-sm text-muted-foreground">共 {{ filtered.length }} 个</div>

    <ProjectPanel :project="cur" :narrow="narrow" @close="closeRow" @step="step" />
    <ApplicationDrawer v-model:open="drawer" @view="router.push('/projects/applications')" />
    <ChangeAgentDialog :open="!!change" :project="change" @update:open="(o) => !o && (change = null)" @saved="onSaved" />
  </div>
</template>
