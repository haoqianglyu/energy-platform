<script setup>
// 储气罐压力 + 总功率：上下两张图、各自一根 y 轴、共用时间轴（不做双轴）。
// 初次/切换时间窗时整段拉取；之后每 2 s 只拉增量并追加，setOption 合并更新，不重建图表，不闪烁。
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, MarkLineComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { getSeries, POINT } from '../api/client.js'
import { overview, stationId } from '../store.js'
import { theme } from '../theme.js'
import { fmt, hhmm, hms, cssVar } from '../format.js'

echarts.use([LineChart, GridComponent, TooltipComponent, MarkLineComponent, CanvasRenderer])

const WINDOWS = [{ m: 10, label: '10 分钟' }, { m: 60, label: '1 小时' }, { m: 1440, label: '24 小时' }]
const minutes = ref(60)
const elP = ref(null)
const elW = ref(null)
let cP = null, cW = null, ro = null, timer = null, gen = 0
let dataP = [], dataW = []

const tank = computed(() => overview.value?.tank)
const tankNow = computed(() => fmt(tank.value?.p_mpa, 3))
const powerNow = computed(() => fmt(overview.value?.total_kw, 1))
const pending = computed(() => overview.value?.site?.status === 'pending')
const nMachines = computed(() => overview.value?.machines?.length)
const powerTitle = computed(() => (nMachines.value > 1 ? `总功率（${nMachines.value} 台合计）` : '总功率'))
const emptyP = ref(true), emptyW = ref(true)
const sid = () => stationId.value
const subtitle = computed(() => `近 ${WINDOWS.find((w) => w.m === minutes.value).label} · 共用时间轴`)

const toXY = (r) => (r?.data || []).map(([t, v, q]) => [t, q && q !== 'GOOD' ? null : v])

function tokens() {
  return {
    surface: cssVar('--chart-surface'), ink1: cssVar('--ink-1'), ink2: cssVar('--ink-2'), muted: cssVar('--muted'),
    grid: cssVar('--gridline'), axis: cssVar('--axisline'), s1: cssVar('--series-1'), mono: cssVar('--font-mono'), sans: cssVar('--font-sans'),
  }
}

function extent(data) {
  let lo = Infinity, hi = -Infinity
  for (const d of data) if (d[1] != null) { if (d[1] < lo) lo = d[1]; if (d[1] > hi) hi = d[1] }
  return [lo, hi]
}
function yRangeP() {
  const [lo, hi] = extent(dataP)
  const l = tank.value?.load_mpa ?? 0.65, u = tank.value?.unload_mpa ?? 0.75
  const min = Math.floor((Math.min(lo, l) - 0.01) / 0.05) * 0.05
  const max = Math.ceil((Math.max(hi, u) + 0.01) / 0.05) * 0.05
  return { min: +min.toFixed(2), max: +max.toFixed(2), interval: 0.05 }
}
function yRangeW() {
  const [, hi] = extent(dataW)
  return { min: 0, max: Math.max(90, Math.ceil((hi + 1) / 30) * 30), interval: 30 }
}
const xRange = () => { const end = dataP.at(-1)?.[0] ?? Date.now(); return { min: end - minutes.value * 60e3, max: end } }

function option(cfg, data, y, x) {
  const k = tokens()
  const narrow = (cfg.el.value?.clientWidth || 600) < 500
  const fmtTime = minutes.value <= 10 ? hms : hhmm
  return {
    animation: false,
    backgroundColor: 'transparent',
    textStyle: { fontFamily: k.sans },
    grid: { left: narrow ? 40 : 48, right: narrow ? 10 : 64, top: 12, bottom: cfg.showX ? 24 : 8 },
    tooltip: {
      trigger: 'axis', backgroundColor: k.surface, borderColor: k.axis, borderWidth: 1, padding: [6, 10],
      textStyle: { color: k.ink1, fontFamily: k.mono, fontSize: 12 },
      axisPointer: { type: 'line', lineStyle: { color: k.muted, width: 1, type: 'solid' } },
      formatter: (ps) => {
        const p = ps[0]
        if (!p) return ''
        return `<span style="color:${k.ink2}">${hms(p.value[0])}</span><br>${cfg.name} <b>${fmt(p.value[1], cfg.dp)}</b> ${cfg.unit}`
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
      axisLabel: { color: k.muted, fontFamily: k.mono, fontSize: 11, formatter: (v) => v.toFixed(cfg.axisDp) },
      splitLine: { lineStyle: { color: k.grid, width: 1, type: 'solid' } },
    },
    series: [{
      id: 'main', type: 'line', name: cfg.name, showSymbol: false, symbolSize: 8, sampling: 'lttb', connectNulls: false,
      lineStyle: { width: 2, color: k.s1 }, itemStyle: { color: k.s1, borderColor: k.surface, borderWidth: 2 },
      emphasis: { disabled: true },
      data,
      markLine: cfg.marks ? {
        silent: true, symbol: 'none', animation: false,
        lineStyle: { color: k.muted, width: 1, type: 'solid', opacity: 0.8 },
        label: { show: !narrow, position: 'end', color: k.ink2, fontFamily: k.mono, fontSize: 10, formatter: (p) => p.name },
        data: cfg.marks(),
      } : undefined,
      endLabel: { show: !narrow, color: k.ink1, fontFamily: k.mono, fontSize: 11, formatter: (p) => fmt(p.value[1], cfg.dp) },
    }],
  }
}

const CFG_P = {
  el: elP, name: '储气罐压力', unit: 'MPa', dp: 3, axisDp: 2, showX: false,
  marks: () => [
    { yAxis: tank.value?.unload_mpa ?? 0.75, name: `卸载 ${fmt(tank.value?.unload_mpa ?? 0.75, 2)}` },
    { yAxis: tank.value?.load_mpa ?? 0.65, name: `加载 ${fmt(tank.value?.load_mpa ?? 0.65, 2)}` },
  ],
}
const CFG_W = { el: elW, name: '总功率', unit: 'kW', dp: 1, axisDp: 0, showX: true }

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
  cP.setOption({ xAxis: x, yAxis: yRangeP(), series: [{ id: 'main', data: dataP }] }, { lazyUpdate: true })
  cW.setOption({ xAxis: x, yAxis: yRangeW(), series: [{ id: 'main', data: dataW }] }, { lazyUpdate: true })
}

async function loadAll() {
  const my = ++gen
  const s = sid()
  if (s == null) return
  const [p, w] = await Promise.all([getSeries(POINT.tank, minutes.value, null, s).catch(() => null),
    getSeries(POINT.totalPower, minutes.value, null, s).catch(() => null)])
  if (my !== gen) return
  dataP = toXY(p)
  dataW = toXY(w)
  markEmpty()
  renderFull()
}

const markEmpty = () => { emptyP.value = !dataP.some((d) => d[1] != null); emptyW.value = !dataW.some((d) => d[1] != null) }

function trim(arr, from) {
  let i = 0
  while (i < arr.length && arr[i][0] < from) i++
  if (i) arr.splice(0, i)
}

async function append() {
  if (!dataP.length && !dataW.length) return loadAll() // 首次加载失败（后端暂不可用）→ 重新整段加载
  const my = gen
  const lastP = dataP.at(-1)?.[0] ?? null
  const lastW = dataW.at(-1)?.[0] ?? null
  const s = sid()
  const [p, w] = await Promise.all([getSeries(POINT.tank, 2, lastP, s).catch(() => null),
    getSeries(POINT.totalPower, 2, lastW, s).catch(() => null)])
  if (my !== gen) return
  // 后端若忽略 since，这里按时间戳去重
  for (const d of toXY(p)) if (lastP == null || d[0] > lastP) dataP.push(d)
  for (const d of toXY(w)) if (lastW == null || d[0] > lastW) dataW.push(d)
  const from = (dataP.at(-1)?.[0] ?? Date.now()) - minutes.value * 60e3
  trim(dataP, from)
  trim(dataW, from)
  markEmpty()
  renderData()
}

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
  timer = setInterval(() => append().catch((e) => console.warn('[trend]', e.message)), 2000)
})
onBeforeUnmount(() => {
  gen++ // 让未返回的请求作废
  clearInterval(timer)
  ro?.disconnect()
  cP?.dispose(); cW?.dispose(); cP = cW = null
})
watch(minutes, loadAll)
// 切站：清空曲线，整段重拉
watch(stationId, () => { dataP = []; dataW = []; markEmpty(); renderFull(); loadAll().catch((e) => console.warn('[trend]', e.message)) })
watch(theme, () => nextTick(renderFull))
// 加载/卸载阈值来自 overview，变化时更新参考线
watch(() => [tank.value?.load_mpa, tank.value?.unload_mpa].join(), () => renderFull())
</script>

<template>
  <section class="panel p-trend">
    <div class="ph">
      <h2>储气罐压力 · 总功率</h2><span class="ph-sub">{{ subtitle }}</span>
      <div class="seg" role="group" aria-label="时间窗">
        <button v-for="w in WINDOWS" :key="w.m" type="button" :class="{ on: minutes === w.m }" :aria-pressed="minutes === w.m" @click="minutes = w.m">{{ w.label }}</button>
      </div>
    </div>
    <div class="tb">
      <div class="tb-head"><span>储气罐压力</span><span class="tb-now"><span class="num">{{ tankNow }}</span> MPa</span></div>
      <div class="chart-wrap">
        <div class="chart" ref="elP" role="img" :aria-label="`储气罐压力曲线，当前 ${tankNow} MPa`"></div>
        <div v-if="emptyP && (pending || overview)" class="awaiting"><i aria-hidden="true"></i>{{ pending ? '等待接入' : '暂无数据' }}</div>
      </div>
    </div>
    <div class="tb">
      <div class="tb-head"><span>{{ powerTitle }}</span><span class="tb-now"><span class="num">{{ powerNow }}</span> kW</span></div>
      <div class="chart-wrap">
        <div class="chart" ref="elW" role="img" :aria-label="`总功率曲线，当前 ${powerNow} kW`"></div>
        <div v-if="emptyW && (pending || overview)" class="awaiting"><i aria-hidden="true"></i>{{ pending ? '等待接入' : '暂无数据' }}</div>
      </div>
    </div>
  </section>
</template>
