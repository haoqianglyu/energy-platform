<script setup>
// 储气罐压力 + 总功率：上下两张图、各自一根 y 轴、共用时间轴（不做双轴）。
// 初次/切换时间窗时整段拉取；之后每 2 s 只拉增量并追加，setOption 合并更新，不重建图表，不闪烁。
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, MarkLineComponent, MarkAreaComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { getSeries, getSeriesBatch, getHistory, POINT } from '../api/client.js'
import { createPoller } from '../lib/usePolling.js'
import RangePicker from './RangePicker.vue'
import { MINUTES, RANGE_MS, bucketText, axisLabel } from '../ranges.js'
import { cst } from '../monitor.js'
import { overview, stationId } from '../store.js'
import { theme } from '../theme.js'
import { fmt, hhmm, hms, cssVar } from '../format.js'
import { withGaps } from '../twin/state.js'

echarts.use([LineChart, GridComponent, TooltipComponent, MarkLineComponent, MarkAreaComponent, CanvasRenderer])
// 版式（fable-review-impl-v1 第 2 条）：上下两张独立小图、各自固定高度、共用时间轴；当前值在各自标题行右侧；
// 设定线标签在图内左端；不再用 endLabel（会溢出到图外和刻度叠在一起）。断点（> 3 个采样间隔没有数据）断线 + 灰底。

// 时间范围（11-12 统一）：10 min / 1 h / 24 h 走原来的整段 + 2 s 增量刷新（行为不变）；7 天 / 30 天 / 自定义查
// /api/history（1 min 预聚合上再 time_bucket：7 天每 15 分钟、30 天每 1 小时平均），7 / 30 天每 60 s 整段刷新
// 时间范围可由页面（总览页头）v-model:range 控制；不传时组件自管，默认近 1 小时
const rng = defineModel('range', { default: () => ({ key: '1h' }) })
const minutes = computed(() => MINUTES[rng.value.key] || null)
const hist = ref(null)          // 历史模式：{ start_ms, end_ms, bucket_s }
const bucketS = ref(2)
const elP = ref(null)
const elW = ref(null)
let cP = null, cW = null, ro = null, gen = 0
let dataP = [], dataW = []

const tank = computed(() => overview.value?.tank)
const tankNow = computed(() => fmt(tank.value?.p_mpa, 3))
const partial = computed(() => overview.value?.total_kw_partial)
const powerNow = computed(() => (overview.value?.total_kw != null ? fmt(overview.value.total_kw, 1) : partial.value ? `小计 ${fmt(partial.value.subtotal, 1)}` : '—'))
const pending = computed(() => overview.value?.site?.status === 'pending')
const nMachines = computed(() => overview.value?.machines?.length)
const powerTitle = computed(() => (partial.value ? `总功率（${partial.value.covered}/${partial.value.of} 台有数据，总值不可用）` : nMachines.value > 1 ? `总功率（${nMachines.value} 台合计）` : '总功率'))
const emptyP = ref(true), emptyW = ref(true)
const sid = () => stationId.value
const RANGE_NAME = { '10m': '近 10 分钟', '1h': '近 1 小时', '24h': '近 24 小时', '7d': '近 7 天', '30d': '近 30 天' }
const subtitle = computed(() => {
  const r = rng.value
  const span = r.key === 'custom' && r.start ? `${cst(r.start).slice(5, 16)} – ${cst(r.end).slice(5, 16)}` : RANGE_NAME[r.key] || ''
  return `${span} · ${bucketText(bucketS.value)} · 共用时间轴`
})
const spanMs = () => (hist.value ? hist.value.end_ms - hist.value.start_ms : (minutes.value || 60) * 60e3)

const toXY = (r) => (r?.data || []).map(([t, v, q]) => [t, q && q !== 'GOOD' ? null : v])

// 配色读 shadcn token（tailwind.css 的 --ui-*，深浅色跟 <html data-theme>）：压力 chart-1、功率 chart-2、启停区间 chart-band
function tokens() {
  return {
    surface: cssVar('--ui-popover'), ink1: cssVar('--ui-foreground'), ink2: cssVar('--ui-muted-foreground'), muted: cssVar('--ui-muted-foreground'),
    grid: cssVar('--ui-chart-grid'), axis: cssVar('--ui-border'), mono: cssVar('--ui-font-mono'), sans: cssVar('--ui-font-sans'),
    pressure: cssVar('--ui-chart-1'), band: cssVar('--ui-chart-band'), power: cssVar('--ui-chart-2'), crit: cssVar('--ui-destructive'), gap: cssVar('--ui-muted'),
  }
}

function extent(data) {
  let lo = Infinity, hi = -Infinity
  for (const d of data) if (d[1] != null) { if (d[1] < lo) lo = d[1]; if (d[1] > hi) hi = d[1] }
  return [lo, hi]
}
function yRangeP() {
  const [lo, hi] = extent(dataP)
  const l = Math.min(tank.value?.load_mpa ?? 0.65, tank.value?.min_demand_mpa ?? 9), u = tank.value?.unload_mpa ?? 0.75
  const min = Math.floor((Math.min(lo, l) - 0.01) / 0.05) * 0.05
  const max = Math.ceil((Math.max(hi, u) + 0.01) / 0.05) * 0.05
  return { min: +min.toFixed(2), max: +max.toFixed(2), interval: 0.05 }
}
// 功率轴按本站额定功率之和定（实验台 0.6 kW 的机子不能用 0–90 kW 的轴）；3 格，步长取 1/2/5 × 10^n
function yRangeW() {
  const [, hi] = extent(dataW)
  const rated = (overview.value?.machines || []).reduce((a, m) => a + (m.rated_kw || 0), 0) || 90
  const top = Math.max(hi === -Infinity ? 0 : hi, rated * 1.1)
  const raw = top / 3, mag = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((v) => v >= raw)
  return { min: 0, max: +(step * 3).toFixed(6), interval: step }
}
const xRange = () => {
  if (hist.value) return { min: hist.value.start_ms, max: Math.min(hist.value.end_ms, Date.now()) }
  const end = dataP.at(-1)?.[0] ?? Date.now(); return { min: end - minutes.value * 60e3, max: end }
}

function option(cfg, data, y, x) {
  const k = tokens()
  const narrow = (cfg.el.value?.clientWidth || 600) < 500
  const sp = spanMs()
  const fmtTime = (v) => axisLabel(v, sp)
  const color = k[cfg.color]
  const g = withGaps(data, cfg.gapMs())
  return {
    animation: false,
    backgroundColor: 'transparent',
    textStyle: { fontFamily: k.sans },
    grid: { left: narrow ? 40 : 48, right: 12, top: 8, bottom: cfg.showX ? 24 : 6 },
    tooltip: {
      trigger: 'axis', backgroundColor: k.surface, borderColor: k.axis, borderWidth: 1, padding: [6, 10],
      textStyle: { color: k.ink1, fontFamily: k.mono, fontSize: 12 },
      axisPointer: { type: 'line', lineStyle: { color: k.muted, width: 1, type: 'solid' } },
      formatter: (ps) => {
        const p = ps[0]
        if (!p) return ''
        const t = hist.value ? cst(p.value[0]).slice(5, 16) : hms(p.value[0])
        return `<span style="color:${k.ink2}">${t}${bucketS.value > 2 ? `（${bucketText(bucketS.value)}）` : ''}</span><br>${cfg.name} <b>${p.value[1] == null ? '无数据' : fmt(p.value[1], cfg.dp)}</b> ${cfg.unit}`
      },
    },
    xAxis: {
      type: 'time', min: x.min, max: x.max, splitNumber: narrow ? 3 : 6,
      axisLine: { lineStyle: { color: k.axis } }, axisTick: { show: false },
      axisLabel: { show: cfg.showX, color: k.muted, fontFamily: k.mono, fontSize: 11, formatter: (v) => fmtTime(v), hideOverlap: true },
      splitLine: { show: false },
    },
    yAxis: {
      type: 'value', ...y,
      axisLine: { show: false }, axisTick: { show: false },
      axisLabel: { color: k.muted, fontFamily: k.mono, fontSize: 11, formatter: (v) => v.toFixed(Math.max(cfg.axisDp, v && Math.abs(v) < 1 ? 2 : Math.abs(v % 1) > 1e-9 ? 1 : 0)) },
      splitLine: { lineStyle: { color: k.grid, width: 1, type: 'solid' } },
    },
    series: [{
      id: 'main', type: 'line', name: cfg.name, showSymbol: false, symbolSize: 8, sampling: 'lttb', connectNulls: false,
      lineStyle: { width: 2, color }, itemStyle: { color, borderColor: k.surface, borderWidth: 2 },
      emphasis: { disabled: true },
      data: g.data,
      markLine: cfg.marks ? {
        silent: true, symbol: 'none', animation: false,
        label: { show: true, position: 'insideStartTop', color: k.ink2, fontFamily: k.mono, fontSize: 11, formatter: (p) => p.name, distance: 2 },
        data: cfg.marks(k),
      } : undefined,
      markArea: { silent: true, data: [...(cfg.bands ? cfg.bands(k) : []), ...gapAreas(g.gaps, k)] },
    }],
  }
}
// 断点灰底：数据中断的时段（采集 / 网络断）画浅灰底，曲线在此断开，不连到 0
const gapAreas = (gaps, k) => gaps.map(([a, b]) => [{ xAxis: a, itemStyle: { color: k.gap, opacity: 0.9 } }, { xAxis: b }])
const stepMs = () => (hist.value ? Math.max(1, bucketS.value) * 1000 : minutes.value <= 10 ? 1000 : minutes.value <= 60 ? 2000 : 60000)

// 压力图：加载–卸载之间铺浅蓝带（正常循环区间），另画末端最低需求线（布局里的压力带下限）
const CFG_P = {
  el: elP, name: '储气罐压力', unit: 'MPa', dp: 3, axisDp: 2, showX: false, color: 'pressure', gapMs: () => stepMs() * 3,
  marks: (k) => [
    ...(tank.value?.min_demand_mpa != null ? [{ yAxis: tank.value.min_demand_mpa, name: `末端最低需求 ${fmt(tank.value.min_demand_mpa, 2)}`,
      lineStyle: { color: k.crit, width: 1, type: [4, 3] } }] : []),
  ],
  bands: (k) => {
    const l = tank.value?.load_mpa, u = tank.value?.unload_mpa
    if (l == null || u == null) return []
    return [[{ yAxis: l, name: `加载 ${fmt(l, 2)} – 卸载 ${fmt(u, 2)}（人工录入）`, itemStyle: { color: k.band },
      label: { show: false } }, { yAxis: u }]]
  },
}
const CFG_W = { el: elW, name: '总功率', unit: 'kW', dp: 1, axisDp: 0, showX: true, color: 'power', gapMs: () => stepMs() * 3 }

// 整图设置（首次、切窗口、换主题、宽窄切换时）
function renderFull() {
  if (!cP || !cW || cP.isDisposed()) return
  const x = xRange()
  cP.setOption(option(CFG_P, dataP, yRangeP(), x), { notMerge: true })
  cW.setOption(option(CFG_W, dataW, yRangeW(), x), { notMerge: true })
}

// 增量更新：只改数据和坐标范围
function renderData() {
  if (!cP || cP.isDisposed()) return
  const x = xRange()
  const k = tokens()
  const gp = withGaps(dataP, CFG_P.gapMs()), gw = withGaps(dataW, CFG_W.gapMs())
  cP.setOption({ xAxis: x, yAxis: yRangeP(), series: [{ id: 'main', data: gp.data, markArea: { data: [...CFG_P.bands(k), ...gapAreas(gp.gaps, k)] } }] }, { lazyUpdate: true })
  cW.setOption({ xAxis: x, yAxis: yRangeW(), series: [{ id: 'main', data: gw.data, markArea: { data: gapAreas(gw.gaps, k) } }] }, { lazyUpdate: true })
}

async function loadAll() {
  const my = ++gen
  const s = sid()
  if (s == null) return
  if (!minutes.value) {   // 7 天 / 30 天 / 自定义：历史接口（预聚合）
    const r = rng.value
    const q = r.key === 'custom' ? { start: r.start, end: r.end } : { range: r.key }
    let h = null, err = null
    try { h = await getHistory(s, [POINT.tank, POINT.totalPower], q) } catch (e) { err = e }
    if (my !== gen) return
    // 失败：已有曲线就保留不动、抛给 poller 退避；还没画过才用空窗口画坐标轴
    if (err && (dataP.length || dataW.length)) throw err
    hist.value = h ? { start_ms: h.start_ms, end_ms: h.end_ms } : { start_ms: Date.now() - (RANGE_MS[r.key] || 86400e3), end_ms: Date.now() }
    bucketS.value = h?.bucket_s || 0
    const xy = (sr) => (sr?.data || []).map((d) => [d[0], d[1]])
    dataP = xy(h?.series?.[0])
    dataW = xy(h?.series?.[1])
    markEmpty()
    renderFull()
    if (err) throw err
    return
  }
  hist.value = null
  // 404 = 本站没有这个测点 → 空曲线；其他失败（任一条）整次作废：保留已有曲线、不更新 lastFetch，抛给 poller 退避，
  // 恢复后再整段重拉（不能只覆盖成功的那条：失败那条之后按 since 只会从当前往后长，历史补不回来）
  const one = (pt) => getSeries(pt, minutes.value, null, s).catch((e) => { if (e?.status === 404) return null; throw e })
  const [p, w] = await Promise.all([one(POINT.tank), one(POINT.totalPower)])
  if (my !== gen) return
  bucketS.value = p?.interval_s || w?.interval_s || (minutes.value <= 10 ? 1 : minutes.value <= 60 ? 2 : 60)
  dataP = toXY(p)
  dataW = toXY(w)
  lastFetch = Date.now()
  markEmpty()
  renderFull()
}

const markEmpty = () => { emptyP.value = !dataP.some((d) => d[1] != null); emptyW.value = !dataW.some((d) => d[1] != null) }

function trim(arr, from) {
  let i = 0
  while (i < arr.length && arr[i][0] < from) i++
  if (i) arr.splice(0, i)
}

let histTick = 0
let lastFetch = 0   // 上次成功取到实时曲线的时间：隐藏 / 退避久了增量窗口（2 min）补不齐，改整段重拉
let alive = true
async function append() {
  if (!minutes.value) {   // 历史模式：7 / 30 天每 60 s 整段刷新一次；自定义不刷新
    if (rng.value.key !== 'custom' && ++histTick % 12 === 0) return loadAll()   // 5 s × 12
    return
  }
  if (!dataP.length && !dataW.length) return loadAll() // 首次加载失败（后端暂不可用）→ 重新整段加载
  if (Date.now() - lastFetch > 90e3) return loadAll()   // 页面隐藏 / 退避超过 90 s：2 min 增量会留缺口（codex / fable 审查）
  const my = gen
  const lastP = dataP.at(-1)?.[0] ?? null
  const lastW = dataW.at(-1)?.[0] ?? null
  const s = sid()
  // 两条一次请求（批量接口）；since 取两条里较早的末点，多回来的按时间戳去重。失败抛出 → poller 退避
  const since = lastP == null ? lastW : lastW == null ? lastP : Math.min(lastP, lastW)
  const r = await getSeriesBatch([POINT.tank, POINT.totalPower], 2, since, s)
  if (my !== gen) return
  lastFetch = Date.now()
  const p = r.series?.[POINT.tank], w = r.series?.[POINT.totalPower]
  // 后端若忽略 since，这里按时间戳去重
  for (const d of toXY(p)) if (lastP == null || d[0] > lastP) dataP.push(d)
  for (const d of toXY(w)) if (lastW == null || d[0] > lastW) dataW.push(d)
  const from = (dataP.at(-1)?.[0] ?? Date.now()) - minutes.value * 60e3
  trim(dataP, from)
  trim(dataW, from)
  markEmpty()
  renderData()
}

// 5 s 增量刷新（实时范围）/ 历史范围 60 s 整段刷新：页面隐藏暂停、出错退避、不叠发
const poller = createPoller(append, { interval: 5000, immediate: false, onError: (e) => console.warn('[trend]', e.message) })

let wasNarrow = null
onMounted(async () => {
  cP = echarts.init(elP.value, null, { renderer: 'canvas' })
  cW = echarts.init(elW.value, null, { renderer: 'canvas' })
  cP.group = cW.group = 'trend'
  echarts.connect('trend')
  ro = new ResizeObserver(() => {
    cP.resize(); cW.resize()
    const narrow = elP.value.clientWidth < 500
    if (narrow !== wasNarrow) { wasNarrow = narrow; renderFull() }
  })
  ro.observe(elP.value)
  await loadAll().catch((e) => console.warn('[trend]', e.message))
  if (alive) poller.start()   // await 期间已卸载就不启动
})
onBeforeUnmount(() => {
  gen++ // 让未返回的请求作废
  alive = false
  poller.stop()
  ro?.disconnect()
  cP?.dispose(); cW?.dispose(); cP = cW = null
})
watch(rng, () => { gen++; dataP = []; dataW = []; markEmpty(); renderFull(); loadAll().catch((e) => console.warn('[trend]', e.message)) }, { deep: true })
// 切站：清空曲线，整段重拉
watch(stationId, () => { dataP = []; dataW = []; markEmpty(); renderFull(); loadAll().catch((e) => console.warn('[trend]', e.message)) })
watch(theme, () => nextTick(renderFull))
// 加载/卸载阈值来自 overview，变化时更新参考线
watch(() => [tank.value?.load_mpa, tank.value?.unload_mpa, tank.value?.min_demand_mpa].join(), () => renderFull())
</script>

<template>
  <section class="rounded-xl border bg-card text-card-foreground shadow-xs">
    <div class="flex flex-wrap items-start gap-x-4 gap-y-2 px-5 pt-4 max-[600px]:px-4">
      <div class="min-w-0">
        <h2 class="text-[15px] font-semibold leading-snug">储气罐压力 · 总功率</h2>
        <p class="mt-0.5 text-[13px] text-muted-foreground">{{ subtitle }}</p>
      </div>
      <RangePicker v-model="rng" compact />
    </div>
    <div class="px-5 pb-4 pt-3 max-[600px]:px-4">
      <div class="mb-1 flex items-baseline justify-between gap-3 text-xs text-muted-foreground">
        <span class="inline-flex flex-wrap items-center gap-x-3.5 gap-y-1">
          <span class="inline-flex items-center gap-1.5"><i class="inline-block h-0.5 w-3 rounded-sm bg-chart-1" />储气罐压力 MPa</span>
          <span v-if="tank?.load_mpa != null && tank?.unload_mpa != null" class="inline-flex items-center gap-1.5"><i class="inline-block size-2.5 rounded-[2px] bg-[var(--ui-chart-band)]" />加载–卸载 {{ fmt(tank.load_mpa, 2) }}–{{ fmt(tank.unload_mpa, 2) }}（人工录入）</span>
          <span v-if="tank?.min_demand_mpa != null" class="inline-flex items-center gap-1.5"><i class="inline-block w-3 border-t-[1.5px] border-dashed border-destructive" />末端最低需求 {{ fmt(tank.min_demand_mpa, 2) }}</span>
        </span>
        <span class="whitespace-nowrap"><b class="text-sm font-semibold text-foreground tabular-nums">{{ tankNow }}</b> MPa</span>
      </div>
      <div class="chart-wrap">
        <div ref="elP" class="h-[200px] w-full max-[600px]:h-[160px]" role="img" :aria-label="`储气罐压力曲线，当前 ${tankNow} MPa`"></div>
        <div v-if="emptyP && (pending || overview)" class="awaiting"><i aria-hidden="true"></i>{{ pending ? '等待接入' : '暂无数据' }}</div>
      </div>
      <div class="mb-1 mt-3 flex items-baseline justify-between gap-3 border-t border-dashed pt-3 text-xs text-muted-foreground">
        <span class="inline-flex items-center gap-1.5"><i class="inline-block h-0.5 w-3 rounded-sm bg-chart-2" />{{ powerTitle }} kW</span>
        <span class="whitespace-nowrap"><b class="text-sm font-semibold text-foreground tabular-nums">{{ powerNow }}</b> kW</span>
      </div>
      <div class="chart-wrap">
        <div ref="elW" class="h-[150px] w-full max-[600px]:h-[130px]" role="img" :aria-label="`总功率曲线，当前 ${powerNow} kW`"></div>
        <div v-if="emptyW && (pending || overview)" class="awaiting"><i aria-hidden="true"></i>{{ pending ? '等待接入' : '暂无数据' }}</div>
      </div>
    </div>
  </section>
</template>
