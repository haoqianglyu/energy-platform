<script setup>
// 设备台账（第 15 段）：跨项目只读列表。范围按能力表「设备台账」（平台全部 / 服务商本服务商 / 客户侧本租户、本项目），
// 字段按 §1.3 细则 6（与看板一致，不出连接参数和配置）。一期没有远程控制，这页没有任何写按钮。
// P1-10：搜索框可按资产编码、铭牌序列号找一台硬件（后端归一化：不分大小写、去横杠、后 4 位就行）；资产编码一列点进硬件详情（要 registry 能力，客户侧后端不给 asset）。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, computed, onMounted, watch } from 'vue'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import SortHead from '../components/SortHead.vue'
import { useRoute, useRouter } from 'vue-router'
import { Cpu, FolderClosed, Shapes, Search, X, List, ListTree } from '@lucide/vue'
import { Card, CardContent } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import FacetFilter from '../components/FacetFilter.vue'
import DeviceTree from '../components/DeviceTree.vue'
import { api, errText } from '../api.js'
import { can, me } from '../me.js'
import { canSeeEnergy } from '../energy.js'
import Fresh from '@/components/kd/Fresh.vue'
import { serverNow } from '@/lib/fresh.js'
import { ago, stamp, freshness } from '../ledger.js'

const KIND = { compressor: '空压机', meter: '电表', ai_module: '模拟量模块', sensor: '传感器', other: '其他' }   // 同后端 DEVICE_KINDS
import DevicePanel from '../components/drawer/DevicePanel.vue'
import { useListDrawer } from '../drawer.js'

const route = useRoute(), router = useRouter()
let dseq = 0
const now = ref(serverNow()), loadedAt = ref(null)   // now：算「多久前」用的时刻，跟着列表走，不自己往前跳
// 旧链接 ?project= / ?gateway=（网关状态页点设备数）换成接口参数名 station_id / gateway_id，再交给 useServerList 读地址栏
if (route.query.project || route.query.gateway) {
  const { project, gateway, ...rest } = route.query
  router.replace({ query: { ...rest, ...(project ? { station_id: project } : {}), ...(gateway ? { gateway_id: gateway } : {}) } })
}
// 服务端页码分页（列表分页规范第 12 项）：搜索 / 项目 / 类别 / 网关 / 排序 / 页码进请求和地址栏；筛选项计数和统计卡来自 facets
const list = useServerList({ mode: 'page', url: true, router, route, pageSize: 20, debounce: { q: 300 },
  filters: { q: '', station_id: [], kind: [], gateway_id: [], area_id: [] }, facets: ['kind', 'station_id'],
  fetch: async (p) => { const my = ++dseq; const r = await api.devices(p); if (my === dseq) now.value = loadedAt.value = serverNow(); return r } })   // 只认最后一次请求的时间
const rows = computed(() => (list.loaded || list.error ? list.items : null))
const loadErr = computed(() => (list.error ? `加载失败（${errText(list.error)}）` : ''))
const stations = ref([])
onMounted(() => { api.stations().then((s) => { stations.value = s }).catch(() => {}) })
const fc = (d) => list.facets?.[d] || {}
const stName = computed(() => new Map(stations.value.map((s) => [String(s.id), s.name])))
const facetDefs = computed(() => [
  { key: 'station_id', label: '项目', opts: Object.keys(fc('station_id')).concat(list.filters.station_id.filter((v) => !(v in fc('station_id')))).map((v) => ({ v, t: stName.value.get(v) || `项目 ${v}`, n: fc('station_id')[v] || 0 })) },
  { key: 'kind', label: '类别', opts: Object.entries(KIND).map(([v, t]) => ({ v, t, n: fc('kind')[v] || 0 })).filter((o) => o.n || list.filters.kind.includes(o.v)) }])
const anyFilter = computed(() => !!(list.filters.q || list.filters.station_id.length || list.filters.kind.length || list.filters.gateway_id.length || list.filters.area_id.length))
// 一次改几个筛选：整份写进地址栏，只请求一次；分级里点一层留一条历史，手机按返回键回上一层
const goTo = (f, how = 'push') => { const { q, station_id, kind, gateway_id, area_id, page, ...rest } = route.query; router[how]({ query: { ...rest, ...Object.fromEntries(Object.entries(f).filter(([, v]) => v)) } }) }
const resetFilters = () => { list.filters.q = ''; goTo({}) }   // 刚输入的搜索词还没进地址栏
// 列表 / 分级：默认列表，选择记在这台电脑上。分级选中的节点就是项目 + 区域 + 类别三个筛选
const VIEW_KEY = 'newco.devices.view', saved = () => { try { return localStorage.getItem(VIEW_KEY) } catch { return null } }
const view = ref(saved() === 'tree' ? 'tree' : 'list'), tree = computed(() => view.value === 'tree')
const one = (k) => (list.filters[k].length === 1 ? String(list.filters[k][0]) : null)
const sel = computed(() => ({ sid: one('station_id'), area: one('station_id') && canSeeEnergy(me.value) ? one('area_id') : null, kind: one('station_id') ? one('kind') : null }))
const select = ({ sid, area, kind }, how) => goTo({ q: list.filters.q, station_id: sid, area_id: area, kind }, how)
// 看不见的筛选不留：树上没有对应节点的组合（按网关、多选、没选项目先选了类别）用列表看；带区域的用分级看（列表里没有区域筛选）
const picked = () => ['station_id', 'area_id', 'kind'].filter((k) => list.filters[k].length).join()
const onNode = () => !list.filters.gateway_id.length && picked() === Object.entries({ station_id: sel.value.sid, area_id: sel.value.area, kind: sel.value.kind }).filter(([, v]) => v).map(([k]) => k).join()
watch(() => JSON.stringify([list.filters.station_id, list.filters.area_id, list.filters.kind, list.filters.gateway_id]), () => {
  if (list.filters.area_id.length) { view.value = 'tree'; if (!onNode()) select(sel.value, 'replace') } else if (tree.value && !onNode()) view.value = 'list'
}, { immediate: true })
function setView(v) {
  view.value = v
  try { localStorage.setItem(VIEW_KEY, v) } catch { /* 存不了就只管这一次 */ }
  if (v === 'list') list.filters.area_id = []
  else if (!onNode()) select(sel.value, 'replace')   // 列表里多选的项目 / 类别、按网关筛在树上没有对应的节点，去掉
}
// 手机分级：到类别、在搜索、或点了「看这一层」才出设备卡片；搜索和「看这一层」时下一级的列表让开，不压在结果上面
const showAll = ref(false), flat = computed(() => !!list.filters.q || showAll.value), cards = computed(() => !tree.value || !!sel.value.kind || flat.value)
watch(sel, (a, b) => { if (JSON.stringify(a) !== JSON.stringify(b)) showAll.value = false })
const hideProj = computed(() => tree.value && !!sel.value.sid)   // 选了项目，项目列每行都一样
const EMPTY = computed(() => (tree.value && !list.filters.q ? '这一层下面没有设备' : '没有符合条件的设备'))
// 点行开右侧抽屉（?open=<id>）；一期没有设备详情页
const { current: cur, close: closeRow, step, rowAttrs, narrow } = useListDrawer(rows)
const lastText = (d) => (d.last_data_at ? ago(d.last_data_at, now.value) : d.points ? '7 天内没有数据' : '无测点')
const fresh = (d) => freshness(d.last_data_at, now.value)
const DOT = { fresh: 'bg-[var(--ui-success)]', stale: 'bg-[var(--ui-warning)]', none: 'bg-muted-foreground/40' }
const sum = (o) => Object.values(o).reduce((a, n) => a + n, 0)
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="devices-page">
    <div class="flex flex-wrap items-end justify-between gap-3"><div>
      <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />设备台账</h1>
      <p class="mt-1 text-sm text-muted-foreground">各项目网关上报的设备与测点。设备由实施人员在网关配置里维护，这里只能查看。</p>
      </div>
      <div class="flex flex-wrap items-center gap-3">
        <Fresh label="更新于" v-if="loadedAt" :at="loadedAt" tier="loaded" refreshable :busy="list.loading" @refresh="list.reload()" />
        <div class="inline-flex rounded-lg border p-0.5" role="group" aria-label="显示方式">
          <button v-for="[v, t, I] in [['list', '列表', List], ['tree', '分级', ListTree]]" :key="v" type="button" class="inline-flex h-10 items-center gap-1.5 rounded-md px-3 text-sm md:h-8" :class="view === v ? 'bg-accent font-medium' : 'text-muted-foreground hover:text-foreground'" :aria-pressed="view === v" :data-testid="`device-view-${v}`" @click="setView(v)"><component :is="I" class="size-4" />{{ t }}</button>
        </div>
      </div>
    </div>

    <!-- 分级时不出统计卡：台数树上都有，手机上还占掉一屏 -->
    <div v-if="!tree" class="grid grid-cols-2 gap-4 lg:grid-cols-3">
      <Card v-for="c in [{ k: '设备', v: sum(fc('kind')), icon: Cpu, sub: anyFilter ? '符合其他筛选条件' : '可见范围内' },
        { k: '项目', v: Object.keys(fc('station_id')).length, icon: FolderClosed, sub: '有设备的项目' },
        { k: '类别', v: Object.keys(fc('kind')).length, icon: Shapes, sub: '空压机、电表、传感器等' }]" :key="c.k" class="ac-stat gap-0 py-4" data-ac="device">
        <CardContent class="px-5">
          <div class="flex items-center justify-between text-sm text-muted-foreground">{{ c.k }}<span class="ac-ico -my-1"><component :is="c.icon" /></span></div>
          <div class="mt-1 font-serif text-3xl font-semibold tabular-nums">{{ list.facets ? c.v : '—' }}</div>
          <div class="mt-1 text-xs text-muted-foreground">{{ c.sub }}</div>
        </CardContent>
      </Card>
    </div>

    <div class="flex flex-wrap items-center gap-2">
      <div class="relative w-full sm:w-96">
        <Search class="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input v-model="list.filters.q" placeholder="搜索设备、位号、型号、网关、资产编码或铭牌序列号…" aria-label="搜索设备" class="pl-8" data-testid="device-search" />
      </div>
      <template v-if="!tree"><FacetFilter v-for="f in facetDefs" :key="f.key" :fkey="f.key === 'station_id' ? 'project' : f.key" :label="f.label" :opts="f.opts" :sel="list.filters[f.key]" @update:sel="(v) => (list.filters[f.key] = v)" /></template>
      <Button v-if="anyFilter" variant="ghost" size="sm" class="h-9" @click="resetFilters">重置<X /></Button>
    </div>

    <div v-if="list.filters.gateway_id.length" class="flex min-w-0 items-center gap-2 text-sm text-muted-foreground" data-testid="device-gw-filter">
      <span class="min-w-0 truncate">只看网关 <span class="font-mono text-foreground">{{ list.filters.gateway_id.join('、') }}</span> 下的设备</span>
      <Button variant="link" size="sm" class="h-auto shrink-0 p-0" @click="list.filters.gateway_id = []">显示全部</Button>
    </div>

    <div :class="tree ? 'grid min-w-0 gap-4 md:grid-cols-[260px_minmax(0,1fr)] md:items-start' : 'contents'">
    <DeviceTree v-if="tree" :stations="stations" :kinds="KIND" :sel="sel" :hide="flat" @select="select" />
    <div :class="tree ? ['flex min-w-0 flex-col gap-6', !cards && 'max-md:gap-3'] : 'contents'">
    <Button v-if="tree && !cards && list.total" variant="outline" class="h-10 md:hidden" data-testid="drill-show" @click="showAll = true">看这一层全部 {{ list.total }} 台</Button>
    <Button v-if="tree && showAll && !list.filters.q && !sel.kind" variant="outline" class="h-10 md:hidden" data-testid="drill-back" @click="showAll = false">回到分级</Button>
    <!-- 手机：每台设备一张卡片，不用横向滚动 -->
    <div v-if="cards" class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="device-cards">
      <template v-if="!rows"><div v-for="i in 4" :key="i" class="p-4"><Skeleton class="h-10 w-full" /></div></template>
      <div v-for="d in rows" v-else :key="d.id" v-bind="rowAttrs(d)" role="button" class="flex cursor-pointer flex-col gap-1 p-4 text-sm hover:bg-muted/50" :data-testid="`device-card-${d.project.code}-${d.code}`">
        <div class="flex items-baseline justify-between gap-3"><span class="font-medium">{{ d.name }}</span><span class="shrink-0 text-xs text-muted-foreground">{{ d.kind_name }}</span></div>
        <div class="text-xs text-muted-foreground">{{ d.project.name }} · {{ d.spec || d.model || '型号未填' }}</div>
        <div class="text-xs text-muted-foreground">网关 <span class="font-mono">{{ d.gateway?.id || '—' }}</span></div>
        <div v-if="d.asset" class="flex items-center gap-1 text-xs text-muted-foreground">资产编码
          <RouterLink v-if="can('registry')" :to="`/hardware/${d.asset.id}`" class="inline-flex min-h-10 items-center font-mono text-foreground underline underline-offset-4 decoration-muted-foreground/40" data-testid="device-asset-link" @click.stop>{{ d.asset.asset_code }}</RouterLink>
          <span v-else class="font-mono">{{ d.asset.asset_code }}</span></div>
        <div class="flex items-center justify-between text-xs text-muted-foreground">
          <span>{{ d.points ? `${d.points} 个测点` : '无测点' }}</span>
          <span class="flex items-center gap-1.5"><span class="size-1.5 rounded-full" :class="DOT[fresh(d)]" />{{ lastText(d) }}</span>
        </div>
      </div>
      <div v-if="rows && !rows.length" class="p-8 text-center text-sm text-muted-foreground">{{ loadErr || (anyFilter ? EMPTY : '还没有设备。网关接入并下发点表后，设备会出现在这里。') }}</div>
    </div>

    <div class="hidden overflow-x-auto rounded-lg border md:block">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead class="min-w-44"><SortHead :list="list" field="name" label="设备" /></TableHead><TableHead>类别</TableHead><TableHead>型号</TableHead><TableHead v-if="!hideProj" class="min-w-44">项目</TableHead>
            <TableHead>所属网关</TableHead><TableHead>资产编码</TableHead><TableHead class="text-right">测点</TableHead><TableHead class="min-w-28"><SortHead :list="list" field="last_seen_at" label="最近数据" first="desc" /></TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          <template v-if="!rows"><TableRow v-for="i in 6" :key="i"><TableCell :colspan="hideProj ? 7 : 8"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <TableRow v-for="d in rows" v-else :key="d.id" v-bind="rowAttrs(d)" class="cursor-pointer" :data-testid="`device-row-${d.project.code}-${d.code}`">
            <TableCell><div class="font-medium">{{ d.name }}</div></TableCell>
            <TableCell class="whitespace-nowrap">{{ d.kind_name }}</TableCell>
            <TableCell class="whitespace-nowrap text-muted-foreground" :title="d.spec ? `型号 ${d.model} · 规格 ${d.spec}` : undefined" data-testid="dev-model">{{ d.spec || d.model || '—' }}</TableCell>
            <TableCell v-if="!hideProj"><button type="button" class="text-left hover:underline" @click.stop="router.push(`/projects/${d.project.id}`)">{{ d.project.name }}</button></TableCell>
            <TableCell class="whitespace-nowrap"><span v-if="d.gateway" class="font-mono text-xs">{{ d.gateway.id }}</span><span v-else class="text-muted-foreground">—</span></TableCell>
            <TableCell class="whitespace-nowrap"><template v-if="d.asset"><RouterLink v-if="can('registry')" :to="`/hardware/${d.asset.id}`" class="font-mono text-xs underline underline-offset-4 decoration-muted-foreground/40 hover:decoration-foreground" data-testid="device-asset-link" @click.stop>{{ d.asset.asset_code }}</RouterLink><span v-else class="font-mono text-xs">{{ d.asset.asset_code }}</span></template><span v-else class="text-muted-foreground">—</span></TableCell>
            <TableCell class="text-right tabular-nums">{{ d.points || '—' }}</TableCell>
            <TableCell class="whitespace-nowrap" :title="stamp(d.last_data_at)">
              <span class="flex items-center gap-1.5"><span class="size-1.5 rounded-full" :class="DOT[fresh(d)]" /><span :class="fresh(d) === 'none' && 'text-muted-foreground'">{{ lastText(d) }}</span></span>
            </TableCell>
          </TableRow>
          <TableRow v-if="rows && !rows.length"><TableCell :colspan="hideProj ? 7 : 8" class="h-24 text-center text-muted-foreground">{{ loadErr || (anyFilter ? EMPTY : '还没有设备。网关接入并下发点表后，设备会出现在这里。') }}</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>
    <ListPager :list="list" :class="!cards && 'max-md:hidden'" />
    </div>
    </div>
    <DevicePanel :device="cur" :now="now" :narrow="narrow" @close="closeRow" @step="step" />
  </div>
</template>
