<script setup>
// 网关状态（第 15 段）：在线 / 离线 / 接入中 + 最后上报时间，只读。在线口径同后端 api._gateway_ages（stale_s 秒内有上报）。
// 不出网关的连接参数和配置（§1.3 细则 6）；一期没有远程控制，没有重启 / 下发之类的按钮。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, reactive, computed, watch, onMounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { Search, X, RotateCw, Router } from '@lucide/vue'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import FacetFilter from '../components/FacetFilter.vue'
import { api, errText } from '../api.js'
import { offline } from '../pending.js'
import { GW_STATUS, GW_DOT, GW_TONE, ago, stamp } from '../ledger.js'
import GatewayPanel from '../components/drawer/GatewayPanel.vue'
import { useListDrawer } from '../drawer.js'

const router = useRouter()
const data = ref(null), loadErr = ref(''), q = ref(''), busy = ref(false), now = ref(Date.now()), st = ref('')
const fProj = reactive(new Set())
const route = useRoute()
const fromQuery = () => { st.value = ['offline', 'online', 'pending'].includes(route.query.status) ? route.query.status : '' }   // 运营概览跳过来：?status=offline
fromQuery()
watch(() => route.query.status, fromQuery)
async function load() {
  busy.value = true
  try { data.value = await api.gateways(); offline.value = data.value.counts.offline; now.value = Date.now(); loadErr.value = '' }
  catch (e) { loadErr.value = `加载失败（${errText(e)}）`; data.value ||= { gateways: [], counts: { online: 0, offline: 0, pending: 0 }, stale_s: 15 } }
  finally { busy.value = false }
}
onMounted(load)
const ORDER = { offline: 0, pending: 1, online: 2 }   // 离线的排最前
const rows = computed(() => data.value ? [...data.value.gateways].sort((a, b) => ORDER[a.status] - ORDER[b.status]) : null)
const projOpts = computed(() => [...new Map((rows.value || []).map((g) => [g.project.id, g.project.name])).entries()].map(([v, t]) => ({ v, t, n: rows.value.filter((g) => g.project.id === v).length })))
const filtered = computed(() => {
  const k = q.value.trim().toLowerCase()
  return (rows.value || []).filter((g) => (!k || [g.name, g.id, g.project.name, g.project.code].some((v) => (v || '').toLowerCase().includes(k)))
    && (!fProj.size || fProj.has(g.project.id)) && (!st.value || g.status === st.value))
})
const anyFilter = computed(() => q.value || fProj.size || st.value)
// 点行开右侧抽屉（?open=<网关编号>）；一期没有网关详情页
const { current: cur, close: closeRow, step, rowAttrs, narrow } = useListDrawer(filtered, { all: rows })
const SEG = [['', '全部'], ['offline', '离线'], ['online', '在线'], ['pending', '接入中']]
const ok = computed(() => data.value && !loadErr.value)   // 加载失败时汇总不显示 0，免得读成「全部在线」
const n = (k) => (k ? data.value?.counts[k] ?? 0 : data.value?.gateways.length ?? 0)
const time = (t) => new Date(t).toLocaleTimeString('zh-CN', { hour12: false })
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="gateways-page">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />网关状态</h1>
        <p class="mt-1 text-sm text-muted-foreground">各项目边缘网关最近一次上报数据的时间。超过 {{ data?.stale_s ?? 15 }} 秒没有新数据即算离线。</p>
      </div>
      <div class="flex items-center gap-2 text-sm text-muted-foreground">
        <span v-if="data" class="tabular-nums">更新于 {{ time(now) }}</span>
        <Button variant="outline" size="sm" class="h-9" :disabled="busy" data-testid="gw-refresh" @click="load"><RotateCw :class="busy && 'animate-spin'" />刷新</Button>
      </div>
    </div>

    <!-- 状态汇总兼筛选：离线数单独放大，它是这页要回答的问题 -->
    <div class="ac-stat flex flex-col gap-4 rounded-lg border p-5 sm:flex-row sm:items-center sm:gap-8" data-ac="gateway" data-testid="gw-summary">
      <div class="flex items-baseline gap-2">
        <span class="ac-ico mr-1 self-center"><Router /></span>
        <span class="text-4xl font-semibold tabular-nums" :class="ok && n('offline') ? 'text-destructive' : ''">{{ ok ? n('offline') : '—' }}</span>
        <span class="text-sm text-muted-foreground"><template v-if="loadErr"><span class="text-destructive">{{ loadErr }}</span></template><template v-else>{{ data && !n('offline') ? '个离线，全部网关都在上报' : '个网关离线' }}</template></span>
      </div>
      <div class="flex flex-wrap items-center gap-x-6 gap-y-1 text-sm sm:ml-auto">
        <!-- 分段条：只画数量 > 0 的段，状态色 -->
        <div v-if="ok && n('')" class="ac-seg w-40" role="img" :aria-label="`在线 ${n('online')} · 接入中 ${n('pending')} · 离线 ${n('offline')}`" data-testid="gw-seg-bar">
          <i v-for="k in ['online', 'pending', 'offline'].filter((x) => n(x))" :key="k" :data-ac="GW_TONE[k]" :style="{ flex: n(k) }" />
        </div>
        <span v-for="k in ['online', 'pending']" :key="k" class="flex items-center gap-1.5 text-muted-foreground"><span class="ac-dot" :data-ac="ok && n(k) ? GW_TONE[k] : 'none'" />{{ GW_STATUS[k] }} <span class="font-medium text-foreground tabular-nums">{{ ok ? n(k) : '—' }}</span></span>
        <span class="text-muted-foreground">共 <span class="font-medium text-foreground tabular-nums">{{ ok ? n('') : '—' }}</span> 个</span>
      </div>
    </div>

    <div class="flex flex-wrap items-center gap-2">
      <div class="inline-flex h-9 items-center rounded-md border p-0.5" role="tablist" aria-label="按状态筛选">
        <button v-for="[k, t] in SEG" :key="k" type="button" role="tab" :aria-selected="st === k" :data-testid="`gw-seg-${k || 'all'}`"
          class="h-full rounded-[5px] px-2.5 text-sm transition-colors" :class="st === k ? 'bg-secondary font-medium text-foreground' : 'text-muted-foreground hover:text-foreground'" @click="st = k">
          {{ t }}<span v-if="k" class="ac-dot ml-1.5" :data-ac="n(k) ? GW_TONE[k] : 'none'" /><span class="ml-1 text-xs tabular-nums opacity-70">{{ n(k) }}</span>
        </button>
      </div>
      <div class="relative w-full sm:w-72">
        <Search class="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input v-model="q" placeholder="搜索网关或项目…" class="pl-8" data-testid="gw-search" />
      </div>
      <FacetFilter fkey="project" label="项目" :set="fProj" :opts="projOpts" />
      <Button v-if="anyFilter" variant="ghost" size="sm" class="h-9" @click="q = ''; fProj.clear(); st = ''">重置<X /></Button>
    </div>

    <div class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="gw-cards">
      <template v-if="!rows"><div v-for="i in 3" :key="i" class="p-4"><Skeleton class="h-10 w-full" /></div></template>
      <div v-for="g in filtered" v-else :key="g.id" v-bind="rowAttrs(g)" role="button" class="flex cursor-pointer flex-col gap-1 p-4 text-sm hover:bg-muted/50" :data-testid="`gw-card-${g.id}`">
        <div class="flex items-center justify-between gap-3">
          <span class="font-medium">{{ g.name }}</span>
          <span class="ac-badge" :data-ac="GW_TONE[g.status]">{{ GW_STATUS[g.status] }}</span>
        </div>
        <div class="text-xs text-muted-foreground">{{ g.project.name }}</div>
        <div class="text-xs text-muted-foreground">最后上报 {{ g.last_seen_at ? `${ago(g.last_seen_at, now)}（${stamp(g.last_seen_at)}）` : '从未' }}</div>
      </div>
      <div v-if="rows && !filtered.length" class="p-8 text-center text-sm text-muted-foreground">{{ loadErr || (anyFilter ? '没有符合条件的网关' : '还没有网关。') }}</div>
    </div>

    <div class="hidden overflow-x-auto rounded-lg border md:block">
      <Table>
        <TableHeader>
          <TableRow><TableHead class="min-w-52">网关</TableHead><TableHead class="min-w-44">项目</TableHead><TableHead>状态</TableHead><TableHead class="min-w-48">最后上报</TableHead><TableHead class="text-right">设备</TableHead></TableRow>
        </TableHeader>
        <TableBody>
          <template v-if="!rows"><TableRow v-for="i in 4" :key="i"><TableCell :colspan="5"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <TableRow v-for="g in filtered" v-else :key="g.id" v-bind="rowAttrs(g)" class="cursor-pointer" :data-testid="`gw-row-${g.id}`">
            <TableCell><div class="font-medium">{{ g.name }}</div></TableCell>
            <TableCell><button type="button" class="text-left hover:underline" @click.stop="router.push(`/projects/${g.project.id}`)">{{ g.project.name }}</button><div class="text-xs text-muted-foreground">{{ g.tenant_name }}</div></TableCell>
            <TableCell><span class="ac-badge" :data-ac="GW_TONE[g.status]">{{ GW_STATUS[g.status] }}</span></TableCell>
            <TableCell class="whitespace-nowrap"><template v-if="g.last_seen_at"><span>{{ ago(g.last_seen_at, now) }}</span><span class="ml-2 text-xs tabular-nums text-muted-foreground">{{ stamp(g.last_seen_at) }}</span></template><span v-else class="text-muted-foreground">从未上报</span></TableCell>
            <TableCell class="text-right"><button type="button" class="tabular-nums hover:underline" :aria-label="`查看 ${g.name} 下的设备`" @click.stop="router.push({ path: '/devices', query: { gateway: g.id } })">{{ g.devices }}</button></TableCell>
          </TableRow>
          <TableRow v-if="rows && !filtered.length"><TableCell :colspan="5" class="h-24 text-center text-muted-foreground">{{ loadErr || (anyFilter ? '没有符合条件的网关' : '还没有网关。') }}</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>
    <GatewayPanel :gateway="cur" :now="now" :narrow="narrow" @close="closeRow" @step="step" />
  </div>
</template>
