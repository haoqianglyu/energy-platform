<script setup>
// 实时监控：本站按设备分组的测点最新值 + 数据质量（正常 / 超时 / 断线 / 未接入）+ 越限 + 工况摘要。
// 设计稿 design/monitoring/realtime.html，Fable 审稿修订 v2（质量和越限分开；工况层在最前；异常设备排前；断线显示最后值 + 时间）。
// 2 s 轮询 /api/realtime；点「详情」复用总览工艺图的设备侧栏（TwinSidebar），没有对应孪生设备时跳历史曲线。
import { ref, computed, watch, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { stationId, stations, products } from '../store.js'
import { getRealtime } from '../api/client.js'
import { NOT_ENABLED } from '../products.js'
import { hms } from '../format.js'
import { Q, fmtNum, fmtPoint, fmtAge, filterDevices, totalPowerHints } from '../monitor.js'
import { useTwin } from '../twin/useTwin.js'
import { usePolling } from '@/lib/usePolling.js'
import TwinSidebar from '../components/twin/TwinSidebar.vue'
import { cn } from '@/lib/utils'
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from '@/components/ui/table'
import { ChevronRight, ChevronDown, ChevronUp } from '@lucide/vue'
import PageHeader from '../components/kd/PageHeader.vue'
import QualityBadge from '../components/kd/QualityBadge.vue'
import Fresh from '../components/kd/Fresh.vue'

const router = useRouter()
const data = ref(null)
const err = ref(''), notOn = ref(false)   // notOn：403 product_not_enabled（项目没开通设备运维）→ 显示原话、停止自动重试，切站再试
const lastOk = ref(0)
const type = ref('all')
const abnormal = ref(false)
const view = ref('cards')
const expanded = ref(new Set())
let gen = 0

async function load() {
  if (stationId.value == null) return
  const my = gen, sid = stationId.value
  try {
    const r = await getRealtime(sid)
    if (my === gen) { data.value = r; err.value = ''; lastOk.value = Date.now() }
  } catch (e) {
    if (my === gen) err.value = e.message || '连接中断'
    if (my === gen && e?.code === NOT_ENABLED) { notOn.value = true; poll.stop(); return }
    throw e   // 交给 poller 退避
  }
}
// 2 s 轮询：页面隐藏暂停、出错退避、不叠发（lib/usePolling）
const poll = usePolling(load, { interval: 2000, onError() {} })
function resume() { notOn.value = false; err.value = ''; poll.start() }   // 停过的轮询：start（refresh 在停着时不发）
watch(stationId, () => { gen++; data.value = null; expanded.value = new Set(); if (notOn.value) resume(); else poll.refresh() })
// 同一个站被管理平台加回设备运维（站点列表重拉后 products 里又有 ops）：不用刷新页面就恢复
watch(() => products.value.includes('ops'), (on) => { if (on && notOn.value) resume() })
onBeforeUnmount(() => { gen++ })

const stName = computed(() => {
  const s = (stations.value?.stations || []).find((x) => x.id === stationId.value)
  return s ? s.path.slice(1).join(' / ') : data.value?.station?.name || ''
})
const curSt = computed(() => (stations.value?.stations || []).find((x) => x.id === stationId.value))
const crumbs = computed(() => curSt.value?.path?.slice(1) || [])
const simSt = computed(() => !!curSt.value && (curSt.value.simulated ?? /（模拟）$/.test(curSt.value.name || '')))
const devs = computed(() => data.value?.devices || [])
const types = computed(() => {
  const m = new Map()
  for (const d of devs.value) m.set(d.type_name, (m.get(d.type_name) || 0) + 1)
  return [...m.entries()]
})
const nAbn = computed(() => devs.value.filter((d) => d.status === 'offline' || d.status === 'warn').length)
const shown = computed(() => filterDevices(devs.value, { type: type.value, abnormal: abnormal.value }))
const sum = computed(() => data.value?.summary)
const pendingSt = computed(() => data.value?.station?.status === 'pending')
const gw = computed(() => {
  const g = data.value?.gateways || []
  if (!g.length) return ''
  return g.map((x) => `网关 ${x.id} ${x.online == null ? '未接入' : x.online ? '在线' : `离线${x.age_s != null ? ' ' + fmtAge(x.age_s) : ''}`}`).join(' · ')
})
// 页头角标：最近一次网关上报的时间（和总览同一口径；哪台网关离线由左边的文字说）
const dataAt = computed(() => {
  const ages = (data.value?.gateways || []).map((x) => x.age_s).filter((x) => x != null)
  return ages.length ? Date.parse(data.value.ts) - Math.min(...ages) * 1000 : null
})
// 设备卡的颜色跟后端对测点的判定走，不另算阈值；只是越限（数据是新的）不算迟
const devFresh = (d) => (d.points.some((p) => p.q === 'stale' || p.q === 'offline') ? 'late' : 'ok')
const proc = computed(() => {
  if (data.value?.scene) return data.value.scene.process.map((x) => ({ k: x.label, v: x.value ?? '—', u: x.unit, c: x.color }))
  const p = data.value?.process
  if (!p) return []
  // 压力和工艺图同一个来源：没接（或图上还没核对）的整格不出，断数写「断数」
  const pr = (k, name, old) => { const v = p.pressure ? p.pressure[k]?.p_mpa : old, s = p.pressure?.[k]?.state ?? (v == null ? 'none' : 'ok'); return s === 'none' ? [] : [{ k: name, v: s === 'ok' ? fmtNum(v, 'MPa') : '断数', u: s === 'ok' ? 'MPa' : '', c: 'var(--q-pressure)' }] }
  return [
    ...pr('header', '出口压力', p.p_outlet), ...pr('tank', '储气罐压力', p.p_tank),
    { k: '全站功率', v: p.total_kw != null ? fmtNum(p.total_kw, 'kW') : '—', u: 'kW', c: 'var(--q-power)',
      subs: totalPowerHints(p) },
    { k: '运行台数', v: String(p.running), u: `/ ${p.machines}`, subs: ['按电表功率推断'] },
  ]
})
// 呈现（Tailwind，样式随 --ui-* token）
const CARD = 'rounded-xl border bg-card text-card-foreground shadow-xs'
const CHIP = 'inline-flex h-8 items-center gap-1.5 rounded-md border border-input px-2.5 text-[13px] font-medium whitespace-nowrap shadow-xs transition-colors hover:bg-accent dark:bg-input/[0.13] max-[600px]:h-10'
const CHIP_ON = 'border-primary bg-primary text-primary-foreground hover:bg-primary/90 dark:bg-primary'
const CELL = 'flex min-w-0 flex-col gap-0.5 border-r border-b px-3.5 py-2.5 max-[600px]:px-2.5 max-[600px]:py-2'
const LNK = 'inline-flex h-9 items-center gap-0.5 rounded-md px-2 text-[13px] text-muted-foreground transition-colors hover:bg-accent hover:text-foreground max-[600px]:h-10'
// 设备状态：左侧色条 + 状态字颜色
const DC = { warn: 'shadow-[inset_3px_0_0_var(--ui-warning)]', offline: 'shadow-[inset_3px_0_0_var(--ui-destructive)]', pending: 'border-dashed' }
const DST = { ok: 'font-normal text-muted-foreground', warn: 'text-warning-ink', offline: 'text-destructive', pending: 'font-normal text-muted-foreground' }
const MACH = { LOAD: 'rounded-full bg-success', RUN: 'rounded-full bg-success', UNLOAD: 'rounded-full border-2 border-warning', STOP: 'rounded-[1px] bg-muted-foreground/60' }
const STATE = { LOAD: '加载', UNLOAD: '卸载', RUN: '运行', STOP: '停机' }
const DRIVE = { fixed: '定频', vsd: '变频', start_stop: '启停式' }

const rows = (d) => (expanded.value.has(d.code) ? d.points : d.points.filter((p) => p.primary || p.q !== 'ok' || p.over))
const hidden = (d) => d.points.length - rows(d).length
function toggle(code) {
  const s = new Set(expanded.value)
  s.has(code) ? s.delete(code) : s.add(code)
  expanded.value = s
}
const ago = (iso) => (iso ? fmtAge(Math.max(0, (Date.now() - Date.parse(iso)) / 1000)) + '前' : '')
const limText = (p) => {
  if (!p.over || !p.limit) return ''
  return p.over === 'high' ? `高于上限 ${p.limit.high} ${p.unit}` : `低于下限 ${p.limit.low} ${p.unit}`
}

// 设备详情：复用工艺图侧栏（孪生布局里引用了本设备测点的设备，优先空压机）
const { layout, live } = useTwin(2000, { enabled: computed(() => !notOn.value) })   // 没开通时孪生也别一直重试 403
const sel = ref(null)
const twinFor = (code) => {
  const ds = (layout.value?.devices || []).filter((x) => Object.values(x.points || {}).some((p) => String(p.point).startsWith(code + ':')))
  return ds.find((x) => x.type === 'compressor') || ds[0] || null
}
const selDev = computed(() => (sel.value ? (layout.value?.devices || []).find((x) => x.id === sel.value) : null))
function detail(d) {
  const t = twinFor(d.code)
  if (t) { sel.value = sel.value === t.id ? null : t.id; return }
  openHistory(d)
}
function openHistory(d) {
  const keys = d.points.filter((p) => p.primary && p.unit).slice(0, 2).map((p) => `${d.code}:${p.key}`)
  router.push({ path: '/history', query: { points: keys.join(',') } })
}
</script>

<template>
  <main class="ui-scope flex min-w-0 flex-col gap-4 px-6 pb-8 pt-5 text-sm text-foreground max-[600px]:gap-3 max-[600px]:px-3 max-[600px]:pt-0" :aria-busy="!data">
    <PageHeader :crumbs="crumbs" current="实时监控" title="实时监控">
      <template #title>
        <QualityBadge v-if="simSt" q="sim" title="模拟站：数据来自模拟器" />
        <QualityBadge v-if="pendingSt" q="pending" label="等待接入" title="测点已建好，网关上报后自动接入" />
      </template>
      <template #desc><span class="max-[600px]:hidden">{{ stName }} · </span>2 s 刷新 · 北京时间</template>
      <span v-if="gw" class="text-xs text-muted-foreground">{{ gw }}</span>
      <Fresh v-if="data && !pendingSt" :at="dataAt" missing empty="超过 1 小时没更新" />
    </PageHeader>

    <div v-if="err" class="rounded-lg border border-destructive/40 border-l-4 border-l-destructive bg-destructive/8 px-3 py-2 text-[13px]" role="alert"><template v-if="notOn">{{ err }}。可以切换到其他项目，或联系服务商开通。</template><template v-else>数据刷新失败（{{ err }}），{{ data ? `显示的是 ${hms(lastOk)} 的数据，` : '' }}自动重试中</template></div>

    <div v-if="data" class="grid grid-cols-[minmax(0,4fr)_minmax(0,5fr)] gap-4 max-[1100px]:grid-cols-1 max-[600px]:gap-3">
      <section :class="cn(CARD, 'flex flex-col overflow-hidden')" aria-label="工况">
        <div :class="cn('-mr-px -mb-px grid flex-1', proc.length > 4 || proc.length === 3 ? 'grid-cols-3' : proc.length === 2 ? 'grid-cols-2' : 'grid-cols-4', 'max-[600px]:grid-cols-2')">
          <div v-for="x in proc" :key="x.k" :class="CELL">
            <small class="flex items-center gap-1.5 text-xs whitespace-nowrap text-muted-foreground"><i v-if="x.c" class="size-2 shrink-0 rounded-[2px]" :style="{ background: x.c }" aria-hidden="true"></i>{{ x.k }}</small>
            <span class="whitespace-nowrap"><span class="font-mono text-[22px] leading-tight font-medium tabular-nums max-[600px]:text-lg">{{ pendingSt ? '—' : x.v }}</span><span class="ml-1 text-xs text-muted-foreground">{{ x.u }}</span></span>
            <!-- 数值下面的小字，一句一行（缺表提示、口径说明可能同时有）；窄屏上一句太长自己折行，不顶出格子 -->
            <span v-for="s in x.subs || []" :key="s" class="text-xs text-muted-foreground" data-testid="proc-sub">{{ s }}</span>
          </div>
        </div>
      </section>
      <section :class="cn(CARD, 'flex flex-col overflow-hidden')" aria-label="数据质量汇总">
        <div :class="cn('-mr-px -mb-px grid flex-1 max-[600px]:grid-cols-3', sum.pending ? 'grid-cols-6' : 'grid-cols-5')">
          <div :class="CELL"><small class="text-xs text-muted-foreground">设备在线</small><span><span class="font-mono text-[22px] leading-tight font-medium tabular-nums max-[600px]:text-lg">{{ sum.devices_online }}</span><span class="ml-1 text-xs text-muted-foreground">/ {{ sum.devices }}</span></span></div>
          <div :class="CELL"><small class="flex items-center gap-1.5 text-xs text-muted-foreground"><i :class="cn('size-[7px] rounded-full', sum.ok ? 'bg-success' : 'bg-muted-foreground/50')" aria-hidden="true"></i>测点正常</small><span><span :class="cn('font-mono text-[22px] leading-tight font-medium tabular-nums max-[600px]:text-lg', !sum.ok && 'text-muted-foreground')">{{ sum.ok }}</span><span class="ml-1 text-xs text-muted-foreground">/ {{ sum.points }}</span></span></div>
          <div v-if="sum.pending" :class="CELL"><small class="flex items-center gap-1.5 text-xs text-muted-foreground"><QualityBadge q="pending" /></small><span class="font-mono text-[22px] leading-tight font-medium tabular-nums text-muted-foreground max-[600px]:text-lg">{{ sum.pending }}</span></div>
          <div :class="CELL"><small class="flex items-center gap-1.5 text-xs text-muted-foreground"><QualityBadge q="stale" :class="!sum.stale && 'opacity-60 grayscale'" /></small><span :class="cn('font-mono text-[22px] leading-tight font-medium tabular-nums max-[600px]:text-lg', sum.stale ? 'text-warning-ink' : 'text-muted-foreground')">{{ sum.stale }}</span></div>
          <div :class="CELL"><small class="flex items-center gap-1.5 text-xs text-muted-foreground"><QualityBadge q="offline" :class="!sum.offline && 'opacity-60 grayscale'" /></small><span :class="cn('font-mono text-[22px] leading-tight font-medium tabular-nums max-[600px]:text-lg', sum.offline ? 'text-destructive' : 'text-muted-foreground')">{{ sum.offline }}</span></div>
          <div :class="CELL"><small class="flex h-[22px] items-center gap-1.5 text-xs text-muted-foreground"><span :class="cn('text-xs font-semibold text-warning-ink', !sum.over && 'opacity-60 grayscale')" aria-hidden="true">▲▼</span>越限</small><span :class="cn('font-mono text-[22px] leading-tight font-medium tabular-nums max-[600px]:text-lg', sum.over ? 'text-warning-ink' : 'text-muted-foreground')">{{ sum.over }}</span></div>
        </div>
      </section>
    </div>

    <div v-if="data" class="flex flex-wrap items-center gap-2 max-[600px]:-mx-3 max-[600px]:flex-nowrap max-[600px]:overflow-x-auto max-[600px]:px-3 max-[600px]:pb-0.5 max-[600px]:[scrollbar-width:none]" role="toolbar" aria-label="筛选">
      <button type="button" :class="cn(CHIP, abnormal && 'border-warning bg-warning/12 text-warning-ink hover:bg-warning/20 dark:bg-warning/12')" :aria-pressed="abnormal" @click="abnormal = !abnormal">只看异常 <b class="font-mono font-medium tabular-nums">{{ nAbn }}</b></button>
      <button type="button" :class="cn(CHIP, type === 'all' && CHIP_ON)" :aria-pressed="type === 'all'" @click="type = 'all'">全部 <b class="font-mono font-medium tabular-nums">{{ devs.length }}</b></button>
      <button v-for="[t, n] in types" :key="t" type="button" :class="cn(CHIP, type === t && CHIP_ON)" :aria-pressed="type === t" @click="type = t">{{ t }} <b class="font-mono font-medium tabular-nums">{{ n }}</b></button>
      <div class="ml-auto inline-flex h-8 items-center rounded-lg bg-muted p-0.75 text-muted-foreground max-[600px]:hidden" role="group" aria-label="视图">
        <button v-for="[k, l] in [['cards', '卡片'], ['table', '列表']]" :key="k" type="button" :aria-pressed="view === k" @click="view = k"
                :class="cn('inline-flex h-full items-center rounded-md px-2.5 text-[13px] font-medium whitespace-nowrap transition-colors', view === k ? 'bg-background text-foreground shadow-sm dark:bg-input/[0.13]' : 'hover:text-foreground')">{{ l }}</button>
      </div>
    </div>

    <div v-if="data" class="flex flex-wrap items-baseline gap-x-2.5 gap-y-1"><h2 class="text-[15px] font-semibold">{{ stName }}</h2><small class="text-xs text-muted-foreground">{{ pendingSt ? '测点已建好，网关上报后自动接入' : '异常设备排在前面 · 断线 / 超时显示最后一次有效值' }}</small></div>

    <div v-if="data && !shown.length" :class="cn(CARD, 'px-5 py-10 text-center text-muted-foreground')">{{ abnormal ? '没有异常设备' : '本站没有可显示的设备' }}</div>

    <div v-if="data && view === 'cards'" class="grid grid-cols-[repeat(auto-fill,minmax(min(100%,380px),1fr))] items-start gap-4 max-[600px]:gap-2.5">
      <article v-for="d in shown" :key="d.code" :class="cn(CARD, 'flex min-w-0 flex-col', DC[d.status])">
        <div class="flex items-start gap-2.5 border-b px-4 pt-3 pb-2.5">
          <div class="min-w-0 flex-1"><b class="block text-sm font-semibold">{{ d.name }}</b><small class="mt-0.5 block text-xs text-muted-foreground">{{ d.type_name }}{{ d.model ? ' · ' + d.model : '' }}<template v-if="d.last_good && d.status !== 'offline'"> · <Fresh :at="d.last_good" :state="devFresh(d)" /></template></small></div>
          <div class="flex flex-col items-end gap-1 text-right">
            <span :class="cn('text-xs font-semibold whitespace-nowrap', DST[d.status])">{{ d.status_text }}</span>
            <span v-if="d.machine" class="inline-flex items-center gap-1.5 text-xs whitespace-nowrap text-muted-foreground" :title="`所计量的空压机：${d.machine.name}（${d.machine.rated_kw} kW ${DRIVE[d.machine.drive] || ''}），状态按电表功率推断`">
              <i v-if="d.machine.state" :class="cn('inline-block size-2', MACH[d.machine.state])" aria-hidden="true"></i>{{ d.machine.name.replace(/（.*）/, '') }} · {{ STATE[d.machine.state] || '未知' }}</span>
          </div>
        </div>
        <div v-if="d.status === 'offline'" class="mx-4 mt-2.5 rounded-md border border-destructive/40 bg-destructive/8 px-2.5 py-1.5 text-xs leading-normal" role="status">
          {{ d.status_text }}<template v-if="d.last_good"> · 最后有效数据 <span class="font-mono tabular-nums">{{ hms(d.last_good) }}</span>（{{ ago(d.last_good) }}）· 下面是最后值，仅供参考</template><template v-else> · 24 h 内没有有效数据</template>
        </div>
        <div class="flex flex-col px-4 pt-0.5 pb-1.5">
          <div v-for="p in rows(d)" :key="p.key" class="grid min-h-9 grid-cols-[minmax(0,1fr)_100px_34px_62px_52px] items-center gap-x-2.5 border-b border-dashed py-1.5 last:border-b-0 max-[600px]:grid-cols-[minmax(0,1fr)_80px_30px_56px_50px] max-[600px]:gap-x-1.5">
            <span :class="cn('min-w-0 text-[13px] leading-snug [overflow-wrap:anywhere]', p.q === 'offline' ? 'text-muted-foreground' : 'text-foreground/80')" :title="`${p.name}（${d.code}:${p.key}）· 预期 ${p.expected_interval_s} s 一次${p.measures ? ' · 测 ' + p.measures.name : ''}`">{{ p.name }}</span>
            <span class="text-right whitespace-nowrap"><span v-if="p.q === 'stale' || p.q === 'offline'" class="mr-1 text-[11px] text-muted-foreground max-[600px]:hidden">最后值</span><span v-if="p.over" class="text-xs font-semibold text-warning-ink" aria-hidden="true">{{ p.over === 'high' ? '▲' : '▼' }}</span><span :class="cn('font-mono text-base tabular-nums', p.over ? 'font-semibold text-warning-ink' : p.q === 'stale' || p.q === 'offline' ? 'text-muted-foreground' : 'text-foreground')">{{ fmtPoint(p) }}</span></span>
            <span class="text-xs whitespace-nowrap text-muted-foreground">{{ p.unit }}</span>
            <span class="text-right font-mono text-xs text-muted-foreground tabular-nums max-[600px]:text-[11px]">{{ p.q === 'ok' ? '' : p.time ? hms(p.time) : '—' }}</span>
            <span class="flex justify-end"><QualityBadge :q="p.q" compact :title="p.reason || Q[p.q].name" /></span>
            <span v-if="p.over" class="col-span-full pt-0.5 text-xs text-warning-ink">{{ limText(p) }}（越限只提示，不是告警阈值）</span>
            <span v-else-if="p.q === 'stale' && d.status !== 'offline'" class="col-span-full text-xs text-muted-foreground">{{ p.reason }}（预期 {{ p.expected_interval_s }} s 一次）</span>
            <span v-else-if="p.q === 'offline' && d.status !== 'offline'" class="col-span-full text-xs text-muted-foreground">断线：{{ p.reason }}</span>
          </div>
        </div>
        <div class="mt-auto flex items-center gap-1 border-t px-2 py-1">
          <button type="button" :class="LNK" @click="detail(d)">详情<ChevronRight class="size-3.5" /></button>
          <button type="button" :class="LNK" @click="openHistory(d)">历史曲线<ChevronRight class="size-3.5" /></button>
          <button v-if="hidden(d) > 0 || expanded.has(d.code)" type="button" :class="cn(LNK, 'ml-auto')" :aria-expanded="expanded.has(d.code)" @click="toggle(d.code)">
            <template v-if="expanded.has(d.code)">收起<ChevronUp class="size-3.5" /></template><template v-else>另有 {{ hidden(d) }} 个测点 · 展开<ChevronDown class="size-3.5" /></template></button>
        </div>
      </article>
    </div>

    <section v-if="data && view === 'table'" :class="cn(CARD, 'overflow-hidden')">
      <Table class="text-[13px]">
        <TableHeader><TableRow>
          <TableHead class="w-[180px]">设备</TableHead><TableHead>测点</TableHead><TableHead class="w-[112px] text-right">值</TableHead><TableHead class="w-[52px] pl-0">单位</TableHead><TableHead class="w-[88px]">更新时间</TableHead><TableHead class="w-[90px]">质量</TableHead><TableHead>说明</TableHead>
        </TableRow></TableHeader>
        <TableBody>
          <template v-for="d in shown" :key="d.code">
            <TableRow v-for="p in d.points" :key="d.code + p.key" :class="p.q === 'offline' && 'text-muted-foreground'">
              <TableCell>{{ d.name }}</TableCell><TableCell :title="`${d.code}:${p.key}`">{{ p.name }}</TableCell>
              <TableCell :class="cn('text-right font-mono tabular-nums', p.over && 'font-semibold text-warning-ink')">{{ p.over === 'high' ? '▲ ' : p.over === 'low' ? '▼ ' : '' }}{{ fmtPoint(p) }}</TableCell>
              <TableCell class="pl-0 text-muted-foreground">{{ p.unit }}</TableCell><TableCell class="font-mono tabular-nums">{{ p.time ? hms(p.time) : '—' }}</TableCell>
              <TableCell><QualityBadge :q="p.q" /></TableCell>
              <TableCell class="text-xs text-muted-foreground">{{ p.over ? limText(p) : p.reason }}</TableCell>
            </TableRow>
          </template>
        </TableBody>
      </Table>
    </section>

    <p v-if="data" class="text-xs leading-relaxed text-muted-foreground [&_b]:font-medium [&_b]:text-foreground/80">数据质量：<b>正常</b> = 预期周期内收到有效值；<b>超时</b> = 超过 max(15 s, 3 × 预期周期) 没有新值；<b>断线</b> = 网关离线、设备超过 max(60 s, 3 × 预期周期) 无应答（与告警「测点无数据」同一阈值）、4–20 mA 断线（&lt; 3.8 mA）或通讯失败（连续 3 个周期失败；偶发 1–2 次、最近 3 个周期里有过有效值的不算）；<b>越限</b>（▲▼）= 有效值超出该测点上下限，只是提示（压力上限 = 最高卸载设定 + 0.05 MPa，下限 = 出口压力告警下限；功率上限 = 额定 × 1.15）。时间为北京时间。</p>
    <div v-if="!data && !err" :class="cn(CARD, 'px-5 py-10 text-center text-muted-foreground')">加载中</div>

    <TwinSidebar v-if="selDev" class="fixed top-[72px] right-4 z-60 max-h-[calc(100vh-92px)] max-[600px]:static" :dev="selDev" :d="live?.devices?.[sel]" :station-id="stationId" @close="sel = null" />
  </main>
</template>
