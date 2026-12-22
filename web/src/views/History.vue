<script setup>
// 历史曲线：选测点（最多 6 条、最多 2 种单位）、时间范围（1 h / 24 h / 7 天 / 30 天 / 自定义），
// 后端按范围自动选粒度（≤ 2 h 原始；≤ 2 天 1 min；≤ 10 天 15 min；更长 1 h，> 2 h 一律查 1 min 连续聚合），
// 缺数处断开不连线 + 灰底标「无数据 x min」；聚合时画 最小–最大 淡色带；不同单位默认上下分栏（共享时间轴和十字线），可切叠加双轴。
// 导出 CSV：当前粒度，北京时间 +08:00，缺数留空。设计稿 design/monitoring/history.html + Fable 审稿修订 v2。
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import * as echarts from 'echarts/core'
import { LineChart, CustomChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, MarkAreaComponent, MarkLineComponent, AxisPointerComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { stationId, stations } from '../store.js'
import { getHistory, getHistoryPoints } from '../api/client.js'
import { theme } from '../theme.js'
import { cssVar } from '../format.js'
import { fmtNum, fmtAge, groupByUnit, canAdd, toCsv, cst, defaultPicks } from '../monitor.js'
import { quickRange, bucketText, axisLabel as axisFmt } from '../ranges.js'
import RangePicker from '../components/RangePicker.vue'
import PageHeader from '../components/kd/PageHeader.vue'
import Fresh from '../components/kd/Fresh.vue'
import { serverNow } from '@/lib/fresh.js'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetDescription } from '@/components/ui/sheet'
import { ChevronRight, ChevronDown, X, Download, ListFilter } from '@lucide/vue'
import { cn } from '@/lib/utils'

echarts.use([LineChart, CustomChart, GridComponent, TooltipComponent, MarkAreaComponent, MarkLineComponent, AxisPointerComponent, CanvasRenderer])

const route = useRoute()
const router = useRouter()
// 时间范围：10 min / 1 h / 24 h / 7 天 / 30 天 + 今天 / 昨天 / 本周 / 本月 + 自定义（RangePicker，北京时间）
const RKEYS = ['10m', '1h', '24h', '7d', '30d', 'today', 'yesterday', 'week', 'month']
// 地址里带 start / end（毫秒）= 自定义范围：问答的来源、复制出去的链接打开就是那一段
function queryRange() {
  const q = route.query, a = Number(q.start), b = Number(q.end)
  if (q.start && q.end && a > 0 && b > a) return { key: 'custom', start: a, end: b }
  const k = RKEYS.includes(q.range) ? q.range : '24h'
  return { key: k, ...(quickRange(k) || {}) }
}
const rng = ref(queryRange())
const groups = ref([])
const selected = ref([])          // [{id, name, unit, device_name}]
const open = ref(new Set())
const search = ref('')
const res = ref(null)
const err = ref('')
const loading = ref(false)
const mode = ref('split')          // split 分栏 / overlay 叠加
const drawer = ref(false)
const el = ref(null)
let chart = null, ro = null, gen = 0
const narrowMq = window.matchMedia('(max-width:600px)')

// 配色走 --ui-chart-*（明暗切换时 watch(theme) 重画）；第 6 条用前景色
// 色序 = tokens.md §2.5 的类别序（压力、电量、启停、运行率、泄漏），本身是色盲安全机制，不能跳色
const PALETTE = ['--ui-chart-1', '--ui-chart-2', '--ui-chart-3', '--ui-chart-4', '--ui-chart-5', '--ui-foreground']
const colorOf = (id) => cssVar(PALETTE[Math.max(0, selected.value.findIndex((s) => s.id === id)) % PALETTE.length])
const swatch = (id) => `var(${PALETTE[Math.max(0, selected.value.findIndex((s) => s.id === id)) % PALETTE.length]})`

const crumbs = computed(() => (stations.value?.stations || []).find((x) => x.id === stationId.value)?.path?.slice(1) || [])
const CARD = 'rounded-xl border bg-card text-card-foreground shadow-xs'
const SEG = 'inline-flex h-[26px] items-center rounded-md px-2.5 text-[12.5px] font-medium whitespace-nowrap transition-colors'
const SEG_ON = 'bg-background text-foreground shadow-sm dark:bg-input/[0.13]'
const stName = computed(() => {
  const s = (stations.value?.stations || []).find((x) => x.id === stationId.value)
  return s ? s.path.slice(1).join(' / ') : ''
})
// 已移出项目的设备：测点还能选（看它移出前的历史），名字后面标出来；后端已经把这些组排在最后
const devName = (g) => g.name + (g.retired ? '（已移出）' : '')
const allPoints = computed(() => groups.value.flatMap((g) => g.points.map((p) => ({ ...p, device_name: devName(g), group: g.device, retired: !!g.retired }))))
const filtered = computed(() => {
  const q = search.value.trim().toLowerCase()
  return groups.value.map((g) => ({ ...g, points: g.points.filter((p) => !q || (g.name + p.name + p.key + g.device).toLowerCase().includes(q)) }))
    .filter((g) => g.points.length)
})
const isOn = (id) => selected.value.some((s) => s.id === id)
const why = (p) => canAdd(selected.value, p).why

function toggle(p, g) {
  if (isOn(p.id)) { selected.value = selected.value.filter((s) => s.id !== p.id); return }
  if (!canAdd(selected.value, p).ok) return
  selected.value = [...selected.value, { id: p.id, name: p.name, unit: p.unit, device_name: devName(g), caveat: p.caveat }]
}
function toggleGroup(dev) {
  const s = new Set(open.value)
  s.has(dev) ? s.delete(dev) : s.add(dev)
  open.value = s
}

let pgen = 0
async function loadPoints() {
  loading.value = false   // 作废中的曲线请求不再复位 loading：这里先复位，免得「重试」一直禁用
  const my = ++pgen
  gen++                       // 切站：旧站的曲线请求立即作废（Codex 14）
  groups.value = []
  if (stationId.value == null) return
  try {
    const r = await getHistoryPoints(stationId.value)
    if (my !== pgen) return
    groups.value = r.groups
    const want = String(route.query.points || '').split(',').filter(Boolean)
    const byId = Object.fromEntries(allPoints.value.map((p) => [p.id, p]))
    let pick = want.map((id) => byId[id]).filter(Boolean)
    if (!pick.length) pick = defaultPicks(allPoints.value)   // 默认：储气罐压力 + 全站总功率（跳过已移出设备的测点）
    selected.value = []
    for (const p of pick) if (canAdd(selected.value, p).ok) selected.value.push({ id: p.id, name: p.name, unit: p.unit, device_name: p.device_name, caveat: p.caveat })
    open.value = new Set([...groups.value.slice(0, 2).map((g) => g.device), ...pick.map((p) => p.group)])
    return true
  } catch (e) { err.value = `测点列表加载失败：${cnErr(e)}`; errRetry.value = loadPoints }
}


// 错误文案中文化：浏览器 / 网络层的英文原文不直接给用户看
function cnErr(e) {
  const m = String(e?.message || '')
  if (/^HTTP 5\d\d/.test(m)) return '服务器暂时出错，请稍后重试'
  if (/^HTTP 40[13]/.test(m)) return '没有权限或登录已过期，请重新登录'
  if (/^HTTP 404/.test(m)) return '没有找到这些测点的数据'
  if (/abort|timeout/i.test(m)) return '请求超时，请重试'
  if (/fetch|network|load failed/i.test(m)) return '网络连接失败，请检查网络后重试'
  return '请稍后重试'
}
const errRetry = ref(null)   // 出错时「重试」调哪个加载函数
function retry() { const f = errRetry.value; err.value = ''; errRetry.value = null; f?.() }

const resAt = ref(null)   // 这张图什么时候取的：本页不自动刷新，看「近 1 h / 24 h」时要知道是不是旧图；点一下重取
async function load() {
  if (stationId.value == null || !selected.value.length) { res.value = null; return }
  const my = ++gen
  loading.value = true
  err.value = ''
  const ids = selected.value.map((s) => s.id)
  const r = rng.value
  const fixed = ['10m', '1h', '24h', '7d', '30d'].includes(r.key)
  const q = fixed ? { range: r.key } : r.key === 'custom' ? { start: r.start, end: r.end } : quickRange(r.key)   // 快捷项每次按当前时间重算
  if (r.key === '24h' && narrowMq.matches) q.bucket = 300   // 手机 24 h：1 440 点挤在 ~330 px 里看不清，改 5 分钟平均
  router.replace({ query: { ...route.query, points: ids.join(','), range: r.key === 'custom' ? undefined : r.key,
    start: r.key === 'custom' ? r.start : undefined, end: r.key === 'custom' ? r.end : undefined } })
  try {
    const r = await getHistory(stationId.value, ids, q)
    if (my !== gen) return
    res.value = r
    resAt.value = { at: serverNow(), live: ['10m', '1h', '24h'].includes(rng.value.key) }
    await nextTick()
    draw()
  } catch (e) {
    if (my === gen) { err.value = e.message === 'HTTP 400' ? '时间范围无效（最长 3 年）' : `历史曲线加载失败：${cnErr(e)}`; errRetry.value = e.message === 'HTTP 400' ? null : load }
  } finally { if (my === gen) loading.value = false }
}

const series = computed(() => (res.value?.series || []).filter((s) => !s.missing))
const units = computed(() => groupByUnit(series.value))
const split = computed(() => mode.value === 'split' && units.value.length > 1)

function tokens() {
  return { ink2: cssVar('--ui-muted-foreground'), muted: cssVar('--ui-muted-foreground'), grid: cssVar('--ui-chart-grid'), axis: cssVar('--ui-border'),
    mono: cssVar('--ui-font-mono'), sans: cssVar('--ui-font-sans'), gap: cssVar('--ui-muted'), panel: cssVar('--ui-popover'), line: cssVar('--ui-border'), ink1: cssVar('--ui-popover-foreground') }
}
const axisTime = (ms, spanMs) => axisFmt(ms, spanMs)

// 图表和 ResizeObserver 一起销毁（Codex 17：重建时不留旧观察器）
function disposeChart() { ro?.disconnect(); ro = null; chart?.dispose(); chart = null }
function draw() {
  if (!el.value) return
  if (!chart || chart.getDom() !== el.value) {
    disposeChart()
    chart = echarts.init(el.value, null, { renderer: 'canvas' })
    ro = new ResizeObserver(() => chart?.resize())
    ro.observe(el.value)
  }
  const r = res.value
  if (!r) return
  const T = tokens()
  const span = r.end_ms - r.start_ms
  const agg = r.bucket_s > 0
  const panes = split.value ? units.value.map((u) => [u]) : [units.value]
  const nP = panes.length
  const top = 28, bottom = 30, gapH = 46
  const h = el.value.clientHeight || 400
  const paneH = (h - top - bottom - gapH * (nP - 1)) / nP
  const grids = panes.map((_, i) => ({ left: 56, right: !split.value && units.value.length > 1 ? 60 : 24, top: top + i * (paneH + gapH), height: paneH }))
  const xAxis = grids.map((_, i) => ({ type: 'time', gridIndex: i, min: r.start_ms, max: r.end_ms,
    axisLine: { lineStyle: { color: T.axis } }, axisTick: { show: false }, splitLine: { show: false },
    axisLabel: { show: i === nP - 1, color: T.muted, fontFamily: T.mono, fontSize: 11, hideOverlap: true, formatter: (v) => axisTime(v, span) } }))
  const yAxis = [], unitAxis = {}
  panes.forEach((us, gi) => us.forEach((u, k) => {
    unitAxis[u.unit] = yAxis.length
    yAxis.push({ type: 'value', gridIndex: gi, position: k === 0 ? 'left' : 'right', scale: u.unit !== 'kW', min: u.unit === 'kW' ? 0 : undefined, name: u.unit || '（无单位）',   // 功率轴从 0 起
      nameLocation: 'end', nameGap: 10, nameTextStyle: { color: T.ink2, fontSize: 11, align: k === 0 ? 'right' : 'left', padding: k === 0 ? [0, 6, 0, 0] : [0, 0, 0, 6] },
      splitLine: { show: k === 0, lineStyle: { color: T.grid } }, axisLabel: { color: T.muted, fontFamily: T.mono, fontSize: 11 },
      axisLine: { show: false } })
  }))
  const out = []
  series.value.forEach((s, si) => {
    const c = colorOf(s.id)
    const yi = unitAxis[s.unit || '']
    const xi = yAxis[yi].gridIndex
    const gapsArea = s.gaps.filter((g) => g[1] - g[0] > 0).map((g) => [{ xAxis: g[0], name: `无数据 ${fmtAge((g[1] - g[0]) / 1000)}` }, { xAxis: g[1] }])
    if (agg && !s.virtual) {   // 最小–最大淡色带：每个聚合格画一个矩形（custom series，不用堆叠面积——堆叠遇到空值会画成整块色块）
      const w = r.bucket_s * 1000
      out.push({ type: 'custom', xAxisIndex: xi, yAxisIndex: yi, silent: true, z: 1, tooltip: {  show: false },
        data: s.data.filter((d) => d[2] != null && d[3] != null).map((d) => [d[0], d[2], d[3]]),
        encode: { x: 0, y: [1, 2] },
        renderItem: (params, api) => {
          const p0 = api.coord([api.value(0), api.value(2)]), p1 = api.coord([api.value(0) + w, api.value(1)])
          const cs = params.coordSys
          const x = Math.max(p0[0], cs.x), x2 = Math.min(p1[0], cs.x + cs.width)
          if (x2 <= x) return null
          return { type: 'rect', shape: { x, y: p0[1], width: x2 - x + 0.5, height: Math.max(1, p1[1] - p0[1]) },
            style: { fill: c, opacity: 0.1 } }
        } })
    }
    out.push({ type: 'line', name: s.id, xAxisIndex: xi, yAxisIndex: yi, showSymbol: false, symbol: 'none', sampling: 'lttb',
      data: s.data.map((d) => [d[0], d[1]]), connectNulls: false, lineStyle: { width: 1.5, color: c }, itemStyle: { color: c }, z: 3,
      markArea: si === 0 || split.value ? { silent: true, itemStyle: { color: T.gap, opacity: 0.6 },
        label: { color: T.muted, fontSize: 11, position: 'insideBottom', distance: 2 }, data: gapsArea } : undefined })
  })
  const nameOf = Object.fromEntries(series.value.map((s) => [s.id, s]))
  chart.setOption({
    animation: false, textStyle: { fontFamily: T.sans }, grid: grids, xAxis, yAxis, series: out,
    axisPointer: { link: [{ xAxisIndex: 'all' }], lineStyle: { color: T.axis } },
    tooltip: { trigger: 'axis', confine: true, extraCssText: 'max-width:calc(100vw - 32px);white-space:normal;', backgroundColor: T.panel, borderColor: T.line, textStyle: { color: T.ink1, fontSize: 12 },
      formatter: (ps) => {
        const list = (Array.isArray(ps) ? ps : [ps]).filter((p) => nameOf[p.seriesName])
        if (!list.length) return ''
        const t = list[0].value[0]
        const head = `${cst(t).slice(0, agg ? 16 : 19)}${agg ? `（${bucketText(r.bucket_s)}）` : ''}`
        return head + list.map((p) => {
          const s = nameOf[p.seriesName]
          const d = s.data.find((x) => x[0] === p.value[0])
          const rng = agg && d && d[2] != null ? `  <span style="opacity:.7">${fmtNum(d[2], s.unit)}–${fmtNum(d[3], s.unit)}</span>` : ''
          return `<br><span style="display:inline-block;width:10px;height:3px;background:${p.color};margin-right:6px;vertical-align:3px"></span>${s.device_name === '全站（各电表之和）' ? '' : s.device_name + ' '}${s.name}  <b>${p.value[1] == null ? '无数据' : fmtNum(p.value[1], s.unit)}</b> ${s.unit}${rng}`
        }).join('')
      } },
  }, true)
}

function exportCsv() {
  const r = res.value
  if (!r) return
  const blob = new Blob([toCsv(series.value, r.bucket_s)], { type: 'text/csv;charset=utf-8' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `历史曲线_${stName.value.replace(/[ /]+/g, '_')}_${cst(r.start_ms).slice(0, 16).replace(/[: ]/g, '')}-${cst(r.end_ms).slice(0, 16).replace(/[: ]/g, '')}_${bucketText(r.bucket_s).replace(/ /g, "")}.csv`
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}

const statsOf = (s) => s.stats || {}
const coverage = computed(() => {
  const r = res.value
  if (!r || !series.value.length) return null
  const span = Math.min(r.end_ms, Date.now()) - r.start_ms
  const gap = Math.max(...series.value.map((s) => s.gaps.reduce((a, g) => a + (g[1] - g[0]), 0)))
  return { pct: Math.max(0, 100 - (gap / span) * 100), gap }
})

watch(stationId, async () => { hold = false; turn++; res.value = null; await loadPoints(); load() })
let hold = false, turn = 0   // 正在照新地址换测点和范围：两样都换好再取一次，中途取会把旧测点写回地址
watch([selected, rng], () => { if (!hold) load() }, { deep: true })
// 已经在这一页时又从别处（问答的来源）点进来：地址里的测点、范围和现在的不一样就照新的来
watch(() => [route.query.points, route.query.start, route.query.end, route.query.range].join('|'), async () => {
  if (route.name && route.name !== 'history') return
  const q = route.query, r = rng.value
  const same = q.points === selected.value.map((s) => s.id).join(',') && (r.key === 'custom' ? q.start === String(r.start) && q.end === String(r.end) : q.range === r.key)
  if (same || !q.points) return
  const my = ++turn
  hold = true
  rng.value = queryRange()
  const ok = await loadPoints()
  await nextTick()
  if (my !== turn) return   // 又点了另一条，或换了站：由后一次收尾
  hold = false
  if (ok) load()
})
watch([split, theme], () => nextTick(() => { disposeChart(); draw() }))
const onNarrow = () => { if (rng.value.key === '24h') load() }
onMounted(async () => { narrowMq.addEventListener('change', onNarrow); await loadPoints(); load() })
onBeforeUnmount(() => { gen++; pgen++; narrowMq.removeEventListener('change', onNarrow); disposeChart() })
</script>

<template>
  <main class="ui-scope mx-auto flex w-full max-w-[1600px] flex-col gap-4 px-6 pt-5 pb-8 max-[600px]:gap-3 max-[600px]:px-3 max-[600px]:pt-3">
    <PageHeader :crumbs="crumbs" current="历史曲线" title="历史曲线" :desc="`${stName} · 北京时间`">
      <RangePicker v-model="rng" quick />
      <Button variant="outline" size="sm" class="max-[600px]:hidden" :disabled="!res" :title="res ? `导出当前范围、当前粒度（${bucketText(res.bucket_s)}）的数据，时间为北京时间 +08:00，缺数留空` : ''" @click="exportCsv"><Download />导出 CSV</Button>
    </PageHeader>
    <div class="hidden gap-2 max-[1100px]:flex">
      <Button variant="outline" class="h-10 flex-1 justify-between" aria-haspopup="dialog" @click="drawer = true"><span class="inline-flex items-center gap-2"><ListFilter />测点</span><span class="text-muted-foreground">已选 {{ selected.length }} / 6</span></Button>
      <Button variant="outline" class="h-10 min-[601px]:hidden" :disabled="!res" @click="exportCsv"><Download />导出 CSV</Button>
    </div>

    <div class="grid grid-cols-[290px_minmax(0,1fr)] items-start gap-4 max-[1100px]:grid-cols-1">
      <section :class="cn(CARD, 'kd-sticky-aside p-4 max-[1100px]:hidden')" aria-label="测点">
        <div class="mb-3 flex items-baseline gap-2"><h2 class="text-[15px] font-semibold">测点</h2><span class="text-xs text-muted-foreground">已选 {{ selected.length }} / 6 · 最多 2 种单位</span></div>
        <Input v-model="search" placeholder="搜索测点 / 设备" aria-label="搜索测点" class="h-8 text-base sm:text-[13px]" />
        <div class="-mx-1 mt-2 flex max-h-[calc(100vh-260px)] min-h-40 flex-col overflow-y-auto px-1">
          <template v-for="g in filtered" :key="g.device">
            <button type="button" class="flex w-full items-center gap-1.5 rounded-md px-1.5 py-1.5 text-left text-[13px] font-medium hover:bg-accent max-[600px]:py-2.5" :aria-expanded="open.has(g.device) || !!search" @click="toggleGroup(g.device)">
              <component :is="open.has(g.device) || search ? ChevronDown : ChevronRight" class="size-3.5 shrink-0 text-muted-foreground" /><span class="truncate">{{ g.name }}</span><span v-if="g.retired" class="shrink-0 rounded bg-muted px-1 py-px text-[11px] font-normal text-muted-foreground" data-testid="retired-tag">已移出</span><small class="ml-auto shrink-0 text-xs font-normal text-muted-foreground">{{ g.type_name }}</small></button>
            <template v-if="open.has(g.device) || search">
              <template v-for="p in g.points" :key="p.id"><label :class="cn('flex cursor-pointer items-center gap-2 rounded-md py-1 pr-1.5 pl-6 text-[13px] hover:bg-accent max-[600px]:py-2', isOn(p.id) && 'bg-accent/60 font-medium', !isOn(p.id) && why(p) && 'cursor-not-allowed opacity-50 hover:bg-transparent')" :title="!isOn(p.id) && why(p) ? why(p) : p.note || p.id">
                <input type="checkbox" class="size-3.5 shrink-0 appearance-auto accent-primary" :checked="isOn(p.id)" :disabled="!isOn(p.id) && !!why(p)" @change="toggle(p, g)">
                <span v-if="isOn(p.id)" class="h-[3px] w-2.5 shrink-0 rounded-full" :style="{ background: swatch(p.id) }"></span><span class="min-w-0 truncate">{{ p.name }}</span><small class="ml-auto shrink-0 font-mono text-xs font-normal text-muted-foreground">{{ p.unit || '—' }}</small>
              </label>
              <!-- 口径说明（后端给的 caveat，例：总表已移出，按分表合计）：直接写在这一行下面，手机上没有悬停提示 -->
              <p v-if="p.caveat" class="pr-1.5 pb-1 pl-6 text-xs leading-snug font-normal text-muted-foreground" data-testid="point-caveat">{{ p.caveat }}</p></template>
            </template>
          </template>
        </div>
      </section>

      <section :class="cn(CARD, 'min-w-0 p-5 max-[600px]:p-3.5')">
        <div class="flex flex-wrap items-center gap-x-3 gap-y-2"><h2 class="text-[15px] font-semibold">{{ stName }}</h2><span v-if="res" class="font-mono text-xs text-muted-foreground tabular-nums">{{ cst(res.start_ms).slice(0, 16) }} – {{ cst(res.end_ms).slice(0, 16) }}</span>
          <span v-if="units.length > 1" class="ml-auto inline-flex h-8 items-center rounded-lg bg-muted p-0.75 text-muted-foreground" role="group" aria-label="多单位显示">
            <button v-for="[k, l] in [['split', '分栏'], ['overlay', '叠加双轴']]" :key="k" type="button" :aria-pressed="mode === k" :class="cn(SEG, mode === k ? SEG_ON : 'hover:text-foreground')" @click="mode = k">{{ l }}</button></span></div>
        <div class="mt-3 mb-1.5 flex flex-wrap items-center gap-2">
          <span v-for="s in selected" :key="s.id" class="inline-flex h-7 max-w-full items-center gap-1.5 rounded-md border bg-background pr-1 pl-2 text-xs dark:bg-input/[0.13]" data-testid="picked-chip"><i class="h-[3px] w-3 shrink-0 rounded-full" :style="{ background: swatch(s.id) }"></i><span class="min-w-0 truncate" :title="s.device_name + ' · ' + s.name">{{ s.device_name === '全站' ? '' : s.device_name + ' · ' }}{{ s.name }}</span> <span class="shrink-0 text-muted-foreground">{{ s.unit }}</span>
            <button type="button" class="inline-flex size-5 items-center justify-center rounded text-muted-foreground hover:bg-accent hover:text-foreground" :aria-label="`移除 ${s.name}`" @click="selected = selected.filter((x) => x.id !== s.id)"><X class="size-3.5" /></button></span>
          <span v-if="res" class="ml-auto text-xs text-muted-foreground">聚合 <b class="font-medium text-foreground">{{ bucketText(res.bucket_s) }}</b>{{ res.bucket_s ? ' · 淡色带 = 每格最小–最大' : '' }}{{ loading ? ' · 加载中…' : '' }}<Fresh v-if="resAt?.live" class="ml-1.5" :at="resAt.at" tier="loaded" refreshable :busy="loading" @refresh="load" /></span>
        </div>
        <!-- 口径说明（后端给的 caveat，例：总表已移出，按分表合计）：图例下面单独一行，手机上也看得到，长了自己折行 -->
        <p v-for="s in selected.filter((x) => x.caveat)" :key="s.id + ':caveat'" class="mb-1.5 flex items-start gap-1.5 text-xs leading-snug text-muted-foreground" data-testid="legend-caveat"><i class="mt-[7px] h-[3px] w-3 shrink-0 rounded-full" :style="{ background: swatch(s.id) }"></i><span class="min-w-0">{{ s.name }}：{{ s.caveat }}</span></p>
        <div v-if="err" class="my-2 rounded-md border border-destructive/30 bg-destructive/10 px-3 py-2 text-[13px] text-destructive" role="alert"><div class="flex flex-wrap items-center gap-x-3 gap-y-1.5"><span class="min-w-0 flex-1">{{ err }}</span><Button v-if="errRetry" variant="outline" size="sm" class="h-7 border-destructive/40 text-destructive hover:bg-destructive/10 hover:text-destructive" :disabled="loading" @click="retry">重试</Button></div></div>
        <div v-if="!selected.length" class="flex min-h-[300px] items-center justify-center text-muted-foreground">在左侧选择测点（最多 6 条）</div>
        <div v-show="selected.length" ref="el" :class="split ? 'h-[480px] max-[600px]:h-[420px]' : 'h-[420px] max-[600px]:h-[300px]'" role="img" :aria-label="`历史曲线：${selected.map((s) => s.name).join('、')}`"></div>
        <div v-if="res && series.length" class="mt-3 grid grid-cols-[repeat(auto-fill,minmax(260px,1fr))] overflow-hidden rounded-lg border" aria-label="统计">
          <div v-for="s in series" :key="s.id" class="-mr-px -mb-px flex flex-col gap-0.5 border-r border-b px-3.5 py-2.5">
            <small class="flex items-center gap-1.5 text-xs text-muted-foreground"><i class="h-[3px] w-3 rounded-full" :style="{ background: swatch(s.id) }"></i>{{ s.name }} · 最小 / 均值 / 最大</small>
            <span class="font-mono text-[15px] font-medium tabular-nums">{{ fmtNum(statsOf(s).min, s.unit) }} / {{ fmtNum(statsOf(s).avg, s.unit) }} / {{ fmtNum(statsOf(s).max, s.unit) }} <span class="text-xs font-normal text-muted-foreground">{{ s.unit }}</span></span>
            <small v-if="statsOf(s).kwh != null" class="text-xs text-muted-foreground">区间电量 <b class="font-mono font-medium text-foreground tabular-nums">{{ fmtNum(statsOf(s).kwh, 'kWh') }} kWh</b></small>
          </div>
          <div v-if="coverage" class="-mr-px -mb-px flex flex-col gap-0.5 border-r border-b px-3.5 py-2.5">
            <small class="text-xs text-muted-foreground">数据完整率</small>
            <span class="font-mono text-[15px] font-medium tabular-nums">{{ coverage.pct.toFixed(1) }} %</span>
            <small v-if="coverage.gap > 0" class="text-xs text-muted-foreground">缺 {{ fmtAge(coverage.gap / 1000) }}</small>
          </div>
        </div>
        <p v-if="res?.bucket_s" class="mt-2 text-xs text-muted-foreground">最小 / 最大为区间内原始极值。</p>
        <p class="mt-2 text-xs leading-relaxed text-muted-foreground">聚合随范围自动选：≤ 2 h 原始值，≤ 2 天每 1 分钟平均（手机上 24 h 用每 5 分钟平均），≤ 10 天每 15 分钟平均，更长每 1 小时平均（大范围查 1 分钟预聚合，不拉原始数据）。无数据的时段曲线断开、灰底标时长，不连线、不补 0。全站总功率 = 各电表之和，某一时刻缺任一块表就留空。区间电量 = 功率对时间积分（估算，以电能表为准）。</p>
      </section>
    </div>

    <Sheet v-model:open="drawer">
      <SheetContent side="bottom" class="ui-scope max-h-[85vh] gap-0 rounded-t-xl p-4">
        <SheetHeader class="p-0 pb-3"><SheetTitle>测点</SheetTitle><SheetDescription>已选 {{ selected.length }} / 6 · 最多 2 种单位</SheetDescription></SheetHeader>
        <Input v-model="search" placeholder="搜索测点 / 设备" aria-label="搜索测点" class="h-8 text-base sm:text-[13px]" />
        <div class="-mx-1 mt-2 flex max-h-[calc(100vh-260px)] min-h-40 flex-col overflow-y-auto px-1 max-h-[55vh]">
          <template v-for="g in filtered" :key="g.device">
            <button type="button" class="flex w-full items-center gap-1.5 rounded-md px-1.5 py-1.5 text-left text-[13px] font-medium hover:bg-accent max-[600px]:py-2.5" :aria-expanded="open.has(g.device) || !!search" @click="toggleGroup(g.device)">
              <component :is="open.has(g.device) || search ? ChevronDown : ChevronRight" class="size-3.5 shrink-0 text-muted-foreground" /><span class="truncate">{{ g.name }}</span><span v-if="g.retired" class="shrink-0 rounded bg-muted px-1 py-px text-[11px] font-normal text-muted-foreground" data-testid="retired-tag">已移出</span><small class="ml-auto shrink-0 text-xs font-normal text-muted-foreground">{{ g.type_name }}</small></button>
            <template v-if="open.has(g.device) || search">
              <template v-for="p in g.points" :key="p.id"><label :class="cn('flex cursor-pointer items-center gap-2 rounded-md py-1 pr-1.5 pl-6 text-[13px] hover:bg-accent max-[600px]:py-2', isOn(p.id) && 'bg-accent/60 font-medium', !isOn(p.id) && why(p) && 'cursor-not-allowed opacity-50 hover:bg-transparent')" :title="!isOn(p.id) && why(p) ? why(p) : p.note || p.id">
                <input type="checkbox" class="size-3.5 shrink-0 appearance-auto accent-primary" :checked="isOn(p.id)" :disabled="!isOn(p.id) && !!why(p)" @change="toggle(p, g)">
                <span v-if="isOn(p.id)" class="h-[3px] w-2.5 shrink-0 rounded-full" :style="{ background: swatch(p.id) }"></span><span class="min-w-0 truncate">{{ p.name }}</span><small class="ml-auto shrink-0 font-mono text-xs font-normal text-muted-foreground">{{ p.unit || '—' }}</small>
              </label>
              <!-- 口径说明（后端给的 caveat，例：总表已移出，按分表合计）：直接写在这一行下面，手机上没有悬停提示 -->
              <p v-if="p.caveat" class="pr-1.5 pb-1 pl-6 text-xs leading-snug font-normal text-muted-foreground" data-testid="point-caveat">{{ p.caveat }}</p></template>
            </template>
          </template>
        </div>
        <Button class="mt-3 h-10" @click="drawer = false">完成</Button>
      </SheetContent>
    </Sheet>
  </main>
</template>
