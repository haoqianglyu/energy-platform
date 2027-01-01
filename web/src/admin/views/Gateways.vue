<script setup>
// 网关状态（第 15 段）：在线 / 离线 / 接入中 + 最后上报时间，只读。在线口径同后端 api._gateway_ages（stale_s 秒内有上报）；从未上报过 = 接入中（diag_task.NEVER_REPORTED_SQL）。
// 不出网关的连接参数（§1.3 细则 6）。第 13 段：平台管理员可登记网关；下发 / 回滚 / 开通包在右侧面板。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, computed, onMounted } from 'vue'
import { useServerList } from '@/lib/useServerList.js'
import ListPager from '@/components/list/ListPager.vue'
import Combobox from '@/components/form/Combobox.vue'
import SortHead from '../components/SortHead.vue'
import { useRouter, useRoute } from 'vue-router'
import { Search, X, RotateCw, Router } from '@lucide/vue'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { api, errText } from '../api.js'
import { offline } from '../pending.js'
import Fresh from '@/components/kd/Fresh.vue'
import { serverNow } from '@/lib/fresh.js'
import { GW_STATUS, GW_DOT, GW_TONE, ago, stamp } from '../ledger.js'
import GatewayPanel from '../components/drawer/GatewayPanel.vue'
import { useListDrawer } from '../drawer.js'
import RegisterGatewayDialog from '../components/RegisterGatewayDialog.vue'
import { me, canPlatformWrite } from '../me.js'
import { uc100On } from '../devcfg.js'
import { Plus } from '@lucide/vue'

const router = useRouter(), route = useRoute()
const now = ref(serverNow()), meta = ref(null)
// 服务端页码分页（列表分页规范第 11 项）：状态页签 / 搜索 / 项目 / 排序 / 页码进请求和地址栏（运营概览跳过来带 ?status=offline）。
// 汇总和页签数量来自 counts：只受可见范围和项目筛选影响，不随状态页签和搜索变
let gseq = 0   // counts 只认最后一次请求（快速切项目时旧响应不覆盖页签数字）
const list = useServerList({ mode: 'page', url: true, router, route, pageSize: 20, debounce: { q: 300 },
  filters: { q: '', status: '', station_id: '' },
  fetch: async (p) => { const my = ++gseq; const r = await api.gateways(p); if (my === gseq) { meta.value = { counts: r.counts, stale_s: r.stale_s, config_push: !!r.config_push }; if (!p.station_id) offline.value = r.counts.offline; now.value = serverNow() } return r } })
const rows = computed(() => (list.loaded || list.error ? list.items : null))
const loadErr = computed(() => (list.error ? `加载失败（${errText(list.error)}）` : ''))
const busy = computed(() => list.loading)
const load = () => list.reload()
// 项目下拉：可见站点全量（/api/stations，规范第 18 项本期保留全量）
const stations = ref([])
onMounted(() => { api.stations().then((s) => { stations.value = s }).catch(() => {}) })
const projOpts = computed(() => stations.value.map((s) => ({ value: String(s.id), label: s.name, hint: s.code })))
const anyFilter = computed(() => !!(list.filters.q || list.filters.station_id || list.filters.status))
const resetFilters = () => Object.assign(list.filters, { q: '', status: '', station_id: '' })
// 点行开右侧抽屉（?open=<网关编号>）；一期没有网关详情页
const { current: cur, close: closeRow, step, rowAttrs, narrow } = useListDrawer(rows)
const SEG = [['', '全部'], ['offline', '离线'], ['online', '在线'], ['pending', '接入中']]
const ok = computed(() => meta.value && !loadErr.value)   // 加载失败时汇总不显示 0，免得读成「全部在线」
const n = (k) => { const c = meta.value?.counts || {}; return k ? c[k] ?? 0 : (c.online ?? 0) + (c.offline ?? 0) + (c.pending ?? 0) }
// 登记网关（第 13 段）：只有平台管理员看得到；登记成功后刷新并打开新网关的面板
const regOpen = ref(false), isPlatform = computed(() => canPlatformWrite('gateways'))
// 清筛选、按新编号搜索再打开，保证新网关在当前页（Codex 必修 3）
const onCreated = async (g) => { await router.replace({ query: { q: g.id } }); await list.reload(); router.replace({ query: { ...route.query, open: g.id } }) }
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="gateways-page">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />网关状态</h1>
        <p class="mt-1 text-sm text-muted-foreground">状态按数据上报算：{{ meta?.stale_s ?? 15 }} 秒内有新数据 = 在线，超过即离线{{ uc100On(me) ? '（登记过周期的低频网关是 3 倍周期）' : '' }}；登记后还没上报过数据 = 接入中，不算离线。MQTT 连接状态在网关详情「配置下发」里看。</p>
      </div>
      <div class="flex items-center gap-2 text-sm text-muted-foreground">
        <Fresh label="更新于" v-if="meta" :at="now" tier="loaded" />
        <Button v-if="isPlatform" size="sm" class="h-9" data-testid="gw-register-btn" @click="regOpen = true"><Plus />登记网关</Button>
        <Button variant="outline" size="sm" class="h-9" :disabled="busy" data-testid="gw-refresh" @click="load"><RotateCw :class="busy && 'animate-spin'" />刷新</Button>
      </div>
    </div>

    <!-- 状态汇总兼筛选：离线数单独放大，它是这页要回答的问题 -->
    <div class="ac-stat flex flex-col gap-4 rounded-lg border p-5 sm:flex-row sm:items-center sm:gap-8" data-ac="gateway" data-testid="gw-summary">
      <div class="flex items-baseline gap-2">
        <span class="ac-ico mr-1 self-center"><Router /></span>
        <span class="text-4xl font-semibold tabular-nums" :class="ok && n('offline') ? 'text-destructive' : ''">{{ ok ? n('offline') : '—' }}</span>
        <span class="text-sm text-muted-foreground"><template v-if="loadErr"><span class="text-destructive">{{ loadErr }}</span></template><template v-else>{{ meta && !n('offline') ? '个离线，全部网关都在上报' : '个网关离线' }}</template></span>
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
        <button v-for="[k, t] in SEG" :key="k" type="button" role="tab" :aria-selected="list.filters.status === k" :data-testid="`gw-seg-${k || 'all'}`"
          class="h-full rounded-[5px] px-2.5 text-sm transition-colors" :class="list.filters.status === k ? 'bg-secondary font-medium text-foreground' : 'text-muted-foreground hover:text-foreground'" @click="list.filters.status = k">
          {{ t }}<span v-if="k" class="ac-dot ml-1.5" :data-ac="n(k) ? GW_TONE[k] : 'none'" /><span class="ml-1 text-xs tabular-nums opacity-70">{{ ok ? n(k) : '' }}</span>
        </button>
      </div>
      <div class="relative w-full sm:w-72">
        <Search class="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input v-model="list.filters.q" placeholder="搜索网关或项目…" class="pl-8" data-testid="gw-search" />
      </div>
      <Combobox v-model="list.filters.station_id" :options="projOpts" placeholder="全部项目" search-placeholder="搜索项目或站码…" clear-text="全部项目" empty="没有匹配的项目" class="h-9 w-full border-dashed sm:w-48" data-testid="facet-project" />
      <Button v-if="anyFilter" variant="ghost" size="sm" class="h-9" @click="resetFilters">重置<X /></Button>
    </div>

    <div class="flex flex-col divide-y rounded-lg border md:hidden" data-testid="gw-cards">
      <template v-if="!rows"><div v-for="i in 3" :key="i" class="p-4"><Skeleton class="h-10 w-full" /></div></template>
      <div v-for="g in rows" v-else :key="g.id" v-bind="rowAttrs(g)" role="button" class="flex cursor-pointer flex-col gap-1 p-4 text-sm hover:bg-muted/50" :data-testid="`gw-card-${g.id}`">
        <div class="flex items-center justify-between gap-3">
          <span class="font-medium">{{ g.name }}</span>
          <span class="ac-badge" :data-ac="GW_TONE[g.status]">{{ GW_STATUS[g.status] }}</span>
        </div>
        <div class="text-xs text-muted-foreground">{{ g.project.name }}</div>
        <div class="text-xs text-muted-foreground">最后上报 {{ g.last_seen_at ? `${ago(g.last_seen_at, now)}（${stamp(g.last_seen_at)}）` : g.status === 'pending' ? '从未' : '30 天内无' }}</div>
        <div v-if="g.sw_version" class="text-xs tabular-nums text-muted-foreground">程序版本 {{ g.sw_version }}</div>
      </div>
      <div v-if="rows && !rows.length" class="p-8 text-center text-sm text-muted-foreground">{{ loadErr || (anyFilter ? '没有符合条件的网关' : '还没有网关。') }}</div>
    </div>

    <div class="hidden overflow-x-auto rounded-lg border md:block">
      <Table>
        <TableHeader>
          <TableRow><TableHead class="min-w-52">网关</TableHead><TableHead class="min-w-44">项目</TableHead><TableHead>状态</TableHead><TableHead class="min-w-48"><SortHead :list="list" field="last_seen_at" label="最后上报" first="desc" /></TableHead><TableHead class="whitespace-nowrap">程序版本</TableHead><TableHead class="text-right">设备</TableHead></TableRow>
        </TableHeader>
        <TableBody>
          <template v-if="!rows"><TableRow v-for="i in 4" :key="i"><TableCell :colspan="6"><Skeleton class="h-8 w-full" /></TableCell></TableRow></template>
          <TableRow v-for="g in rows" v-else :key="g.id" v-bind="rowAttrs(g)" class="cursor-pointer" :data-testid="`gw-row-${g.id}`">
            <TableCell><div class="font-medium">{{ g.name }}</div></TableCell>
            <TableCell><button type="button" class="text-left hover:underline" @click.stop="router.push(`/projects/${g.project.id}`)">{{ g.project.name }}</button><div class="text-xs text-muted-foreground">{{ g.tenant_name }}</div></TableCell>
            <TableCell><span class="ac-badge" :data-ac="GW_TONE[g.status]">{{ GW_STATUS[g.status] }}</span></TableCell>
            <TableCell class="whitespace-nowrap"><template v-if="g.last_seen_at"><span>{{ ago(g.last_seen_at, now) }}</span><span class="ml-2 text-xs tabular-nums text-muted-foreground">{{ stamp(g.last_seen_at) }}</span></template><span v-else class="text-muted-foreground">{{ g.status === 'pending' ? '从未上报' : '30 天内无上报' }}</span></TableCell>
            <TableCell class="tabular-nums" :class="!g.sw_version && 'text-muted-foreground'" :data-testid="`gw-sw-${g.id}`">{{ g.sw_version || '—' }}</TableCell>
            <TableCell class="text-right"><button type="button" class="tabular-nums hover:underline" :aria-label="`查看 ${g.name} 下的设备`" @click.stop="router.push({ path: '/devices', query: { gateway_id: g.id } })">{{ g.devices }}</button></TableCell>
          </TableRow>
          <TableRow v-if="rows && !rows.length"><TableCell :colspan="6" class="h-24 text-center text-muted-foreground">{{ loadErr || (anyFilter ? '没有符合条件的网关' : '还没有网关。') }}</TableCell></TableRow>
        </TableBody>
      </Table>
    </div>
    <ListPager :list="list" />
    <GatewayPanel :gateway="cur" :now="now" :narrow="narrow" @close="closeRow" @step="step" @changed="load" />
    <RegisterGatewayDialog v-model:open="regOpen" :config-push="!!meta?.config_push" @created="onCreated" />
  </div>
</template>
