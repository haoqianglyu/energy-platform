<script setup>
// 设备台账（第 15 段）：跨项目只读列表。范围按能力表「设备台账」（平台全部 / 代理商本代理商 / 客户侧本租户、本项目），
// 字段按 §1.3 细则 6（与看板一致，不出连接参数和配置）。一期没有远程控制，这页没有任何写按钮。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, reactive, computed, watch, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Cpu, Gauge, Activity, CircleOff, Search, X, ChevronLeft, ChevronRight } from '@lucide/vue'
import { Card, CardContent } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import FacetFilter from '../components/FacetFilter.vue'
import { api, errText } from '../api.js'
import { ago, stamp, freshness } from '../ledger.js'
import DevicePanel from '../components/drawer/DevicePanel.vue'
import { useListDrawer } from '../drawer.js'

const PAGE = 25
const route = useRoute(), router = useRouter()
const rows = ref(null), loadErr = ref(''), q = ref(''), page = ref(1), now = ref(Date.now())
const fProj = reactive(new Set(route.query.project ? [+route.query.project] : [])), fKind = reactive(new Set())
const fGw = ref(typeof route.query.gateway === 'string' ? route.query.gateway : '')   // 从网关状态页点设备数过来：只看这台网关
async function load() { try { rows.value = await api.devices(); now.value = Date.now() } catch (e) { loadErr.value = `加载失败（${errText(e)}）`; rows.value = [] } }
onMounted(load)
const count = (pred) => (rows.value || []).filter(pred).length
const facets = computed(() => {
  const r = rows.value || []
  return [{ key: 'project', label: '项目', set: fProj, opts: [...new Map(r.map((d) => [d.project.id, d.project.name])).entries()].map(([v, t]) => ({ v, t, n: count((d) => d.project.id === v) })) },
    { key: 'kind', label: '类别', set: fKind, opts: [...new Map(r.map((d) => [d.kind, d.kind_name])).entries()].map(([v, t]) => ({ v, t, n: count((d) => d.kind === v) })) }]
})
const filtered = computed(() => {
  const k = q.value.trim().toLowerCase()
  return (rows.value || []).filter((d) => (!k || [d.name, d.code, d.model, d.gateway?.name, d.gateway?.id, d.project.name].some((v) => (v || '').toLowerCase().includes(k)))
    && (!fProj.size || fProj.has(d.project.id)) && (!fKind.size || fKind.has(d.kind)) && (!fGw.value || d.gateway?.id === fGw.value))
})
const pages = computed(() => Math.max(1, Math.ceil(filtered.value.length / PAGE)))
const shown = computed(() => filtered.value.slice((page.value - 1) * PAGE, page.value * PAGE))
watch([q, () => fProj.size, () => fKind.size, fGw], () => { page.value = 1 })
const anyFilter = computed(() => q.value || fProj.size || fKind.size || fGw.value)
// 点行开右侧抽屉（?open=<id>）；一期没有设备详情页
const { current: cur, close: closeRow, step, rowAttrs, narrow } = useListDrawer(filtered, { all: rows, page, size: PAGE })
const lastText = (d) => (d.last_data_at ? ago(d.last_data_at, now.value) : d.points ? '7 天内没有数据' : '无测点')
const fresh = (d) => freshness(d.last_data_at, now.value)
const DOT = { fresh: 'bg-[var(--ui-success)]', stale: 'bg-[var(--ui-warning)]', none: 'bg-muted-foreground/40' }
const points = computed(() => (rows.value || []).reduce((a, d) => a + d.points, 0))
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="devices-page">
    <div>
      <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />设备台账</h1>
      <p class="mt-1 text-sm text-muted-foreground">各项目网关上报的设备与测点。设备由实施人员在网关配置里维护，这里只能查看。</p>
    </div>

    <div class="grid grid-cols-2 gap-4 lg:grid-cols-4">
      <Card v-for="c in [{ k: '设备', v: rows?.length, icon: Cpu, tone: 'device', sub: `${new Set((rows || []).map((d) => d.project.id)).size} 个项目` },
        { k: '测点', v: points, icon: Gauge, tone: 'device', sub: '已配置的采集点' },
        { k: '数据正常', v: count((d) => fresh(d) === 'fresh'), icon: Activity, tone: 'success', st: 1, sub: '5 分钟内有数据' },
        { k: '没有新数据', v: count((d) => d.points && fresh(d) !== 'fresh'), icon: CircleOff, tone: 'warning', st: 1, sub: '有测点但 5 分钟内没有数据' }]" :key="c.k" class="ac-stat gap-0 py-4" :data-ac="!c.tone ? undefined : !c.st || (rows && c.v) ? c.tone : 'none'">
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
        <Input v-model="q" placeholder="搜索设备、编码、型号或网关…" class="pl-8" data-testid="device-search" />
      </div>
      <FacetFilter v-for="fc in facets" :key="fc.key" :fkey="fc.key" :label="fc.label" :set="fc.set" :opts="fc.opts" />
      <Button v-if="anyFilter" variant="ghost" size="sm" class="h-9" @click="q = ''; fProj.clear(); fKind.clear(); fGw = ''">重置<X /></Button>
    </div>

    <div v-if="fGw" class="flex items-center gap-2 text-sm text-muted-foreground" data-testid="device-gw-filter">
      <span>只看网关 <span class="font-mono text-foreground">{{ fGw }}</span> 下的设备</span>
      <Button variant="link" size="sm" class="h-auto p-0" @click="fGw = ''; router.replace({ query: { ...route.query, gateway: undefined } })">显示全部</Button>
    </div>

    <!-- 手机：每台设备一张卡片，不用横向滚动 -->
    <div class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="device-cards">
      <template v-if="!rows"><div v-for="i in 4" :key="i" class="p-4"><Skeleton class="h-10 w-full" /></div></template>
      <div v-for="d in shown" v-else :key="d.id" v-bind="rowAttrs(d)" role="button" class="flex cursor-pointer flex-col gap-1 p-4 text-sm hover:bg-muted/50" :data-testid="`device-card-${d.project.code}-${d.code}`">
        <div class="flex items-baseline justify-between gap-3"><span class="font-medium">{{ d.name }}</span><span class="shrink-0 text-xs text-muted-foreground">{{ d.kind_name }}</span></div>
        <div class="text-xs text-muted-foreground">{{ d.project.name }} · {{ d.model || '型号未填' }}</div>
        <div class="text-xs text-muted-foreground">网关 <span class="font-mono">{{ d.gateway?.id || '—' }}</span></div>
        <div class="flex items-center justify-between text-xs text-muted-foreground">
          <span>{{ d.points ? `${d.points} 个测点` : '无测点' }}</span>
          <span class="flex items-center gap-1.5"><span class="size-1.5 rounded-full" :class="DOT[fresh(d)]" />{{ lastText(d) }}</span>
        </div>
      </div>
      <div v-if="rows && !filtered.length" class="p-8 text-center text-sm text-muted-foreground">{{ loadErr || (anyFilter ? '没有符合条件的设备' : '还没有设备。网关接入并下发点表后，设备会出现在这里。') }}</div>
    </div>

    <div class="hidden overflow-x-auto rounded-lg border md:block">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead class="min-w-44">设备</TableHead><TableHead>类别</TableHead><TableHead>型号</TableHead><TableHead class="min-w-44">项目</TableHead>
            <TableHead>所属网关</TableHead><TableHead class="text-right">测点</TableHead><TableHead class="min-w-28">最近数据</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          <template v-if="!rows"><TableRow v-for="i in 6" :key="i"><TableCell :colspan="7"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <TableRow v-for="d in shown" v-else :key="d.id" v-bind="rowAttrs(d)" class="cursor-pointer" :data-testid="`device-row-${d.project.code}-${d.code}`">
            <TableCell><div class="font-medium">{{ d.name }}</div></TableCell>
            <TableCell class="whitespace-nowrap">{{ d.kind_name }}</TableCell>
            <TableCell class="whitespace-nowrap text-muted-foreground">{{ d.model || '—' }}</TableCell>
            <TableCell><button type="button" class="text-left hover:underline" @click.stop="router.push(`/projects/${d.project.id}`)">{{ d.project.name }}</button></TableCell>
            <TableCell class="whitespace-nowrap"><span v-if="d.gateway" class="font-mono text-xs">{{ d.gateway.id }}</span><span v-else class="text-muted-foreground">—</span></TableCell>
            <TableCell class="text-right tabular-nums">{{ d.points || '—' }}</TableCell>
            <TableCell class="whitespace-nowrap" :title="stamp(d.last_data_at)">
              <span class="flex items-center gap-1.5"><span class="size-1.5 rounded-full" :class="DOT[fresh(d)]" /><span :class="fresh(d) === 'none' && 'text-muted-foreground'">{{ lastText(d) }}</span></span>
            </TableCell>
          </TableRow>
          <TableRow v-if="rows && !filtered.length"><TableCell :colspan="7" class="h-24 text-center text-muted-foreground">{{ loadErr || (anyFilter ? '没有符合条件的设备' : '还没有设备。网关接入并下发点表后，设备会出现在这里。') }}</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>
    <div class="flex items-center justify-between text-sm text-muted-foreground">
      <span>共 {{ filtered.length }} 台</span>
      <div v-if="pages > 1" class="flex items-center gap-2">
        <span class="tabular-nums">{{ page }} / {{ pages }}</span>
        <Button variant="outline" size="icon" class="size-8" aria-label="上一页" :disabled="page <= 1" @click="page--"><ChevronLeft /></Button>
        <Button variant="outline" size="icon" class="size-8" aria-label="下一页" data-testid="device-next" :disabled="page >= pages" @click="page++"><ChevronRight /></Button>
      </div>
    </div>
    <DevicePanel :device="cur" :now="now" :narrow="narrow" @close="closeRow" @step="step" />
  </div>
</template>
