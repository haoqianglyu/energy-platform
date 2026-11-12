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
import { fmtNum, fmtAge, groupByUnit, canAdd, toCsv, cst } from '../monitor.js'
import { quickRange, bucketText, axisLabel as axisFmt } from '../ranges.js'
import RangePicker from '../components/RangePicker.vue'

echarts.use([LineChart, CustomChart, GridComponent, TooltipComponent, MarkAreaComponent, MarkLineComponent, AxisPointerComponent, CanvasRenderer])

const route = useRoute()
const router = useRouter()
// 时间范围：10 min / 1 h / 24 h / 7 天 / 30 天 + 今天 / 昨天 / 本周 / 本月 + 自定义（RangePicker，北京时间）
const RKEYS = ['10m', '1h', '24h', '7d', '30d', 'today', 'yesterday', 'week', 'month']
const rk = RKEYS.includes(route.query.range) ? route.query.range : '24h'
const rng = ref({ key: rk, ...(quickRange(rk) || {}) })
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

const PALETTE = ['--q-pressure', '--q-power', '--q-flow', '--unload', '--waste-leak', '--series-1']
const colorOf = (id) => cssVar(PALETTE[Math.max(0, selected.value.findIndex((s) => s.id === id)) % PALETTE.length])
const swatch = (id) => `var(${PALETTE[Math.max(0, selected.value.findIndex((s) => s.id === id)) % PALETTE.length]})`

const stName = computed(() => {
  const s = (stations.value?.stations || []).find((x) => x.id === stationId.value)
  return s ? s.path.slice(1).join(' / ') : ''
})
const allPoints = computed(() => groups.value.flatMap((g) => g.points.map((p) => ({ ...p, device_name: g.name, group: g.device }))))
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
  selected.value = [...selected.value, { id: p.id, name: p.name, unit: p.unit, device_name: g.name }]
}
function toggleGroup(dev) {
  const s = new Set(open.value)
  s.has(dev) ? s.delete(dev) : s.add(dev)
  open.value = s
}

let pgen = 0
async function loadPoints() {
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
    if (!pick.length) {   // 默认：全站总功率（多表站）或第一块表的功率 + 储气罐压力
      const kw = byId['site:p_total'] || allPoints.value.find((p) => p.key === 'p_total' && p.status === 'active')
      const tank = allPoints.value.find((p) => p.key === 'p_tank')
      pick = [tank, kw].filter(Boolean)
    }
    selected.value = []
    for (const p of pick) if (canAdd(selected.value, p).ok) selected.value.push({ id: p.id, name: p.name, unit: p.unit, device_name: p.device_name })
    open.value = new Set([...groups.value.slice(0, 2).map((g) => g.device), ...pick.map((p) => p.group)])
  } catch (e) { err.value = `测点列表加载失败（${e.message}）` }
}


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
  router.replace({ query: { ...route.query, points: ids.join(','), range: r.key === 'custom' ? undefined : r.key } })
  try {
    const r = await getHistory(stationId.value, ids, q)
    if (my !== gen) return
    res.value = r
    await nextTick()
    draw()
  } catch (e) {
    if (my === gen) err.value = e.message === 'HTTP 400' ? '时间范围无效（最长 90 天）' : `加载失败（${e.message}）`
  } finally { if (my === gen) loading.value = false }
}

const series = computed(() => (res.value?.series || []).filter((s) => !s.missing))
const units = computed(() => groupByUnit(series.value))
const split = computed(() => mode.value === 'split' && units.value.length > 1)

function tokens() {
  return { ink2: cssVar('--ink-2'), muted: cssVar('--muted'), grid: cssVar('--gridline'), axis: cssVar('--axisline'),
    mono: cssVar('--font-mono'), sans: cssVar('--font-sans'), gap: cssVar('--track'), panel: cssVar('--panel'), line: cssVar('--line'), ink1: cssVar('--ink-1') }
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
      out.push({ type: 'custom', xAxisIndex: xi, yAxisIndex: yi, silent: true, z: 1, tooltip: { show: false },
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
    tooltip: { trigger: 'axis', backgroundColor: T.panel, borderColor: T.line, textStyle: { color: T.ink1, fontSize: 12 },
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

watch(stationId, async () => { res.value = null; await loadPoints(); load() })
watch([selected, rng], () => load(), { deep: true })
watch([split, theme], () => nextTick(() => { disposeChart(); draw() }))
const onNarrow = () => { if (rng.value.key === '24h') load() }
onMounted(async () => { narrowMq.addEventListener('change', onNarrow); await loadPoints(); load() })
onBeforeUnmount(() => { gen++; pgen++; narrowMq.removeEventListener('change', onNarrow); disposeChart() })
</script>

<template>
  <main class="page">
    <div class="pg-head">
      <h1>历史曲线</h1><span class="pg-sub d-only">{{ stName }} · 北京时间</span><span class="sp"></span>
      <RangePicker v-model="rng" quick />
      <button type="button" class="btn d-only" :disabled="!res" @click="exportCsv" :title="res ? `导出当前范围、当前粒度（${bucketText(res.bucket_s)}）的数据，时间为北京时间 +08:00，缺数留空` : ''">导出 CSV</button>
    </div>
    <div class="bar m-only">
      <button type="button" class="btn" style="flex:1" @click="drawer = true">测点（已选 {{ selected.length }}）▾</button>
      <button type="button" class="btn" :disabled="!res" @click="exportCsv">导出 CSV</button>
    </div>

    <div class="hist">
      <section class="panel d-only" aria-label="测点">
        <div class="ph"><h2>测点</h2><span class="ph-sub">已选 {{ selected.length }} / 6 · 最多 2 种单位</span></div>
        <input v-model="search" class="sel pk-search" placeholder="搜索测点 / 设备" aria-label="搜索测点">
        <div class="picker">
          <template v-for="g in filtered" :key="g.device">
            <button type="button" class="dv" :aria-expanded="open.has(g.device) || !!search" @click="toggleGroup(g.device)">{{ open.has(g.device) || search ? '▾' : '▸' }} {{ g.name }}<small>{{ g.type_name }}</small></button>
            <template v-if="open.has(g.device) || search">
              <label v-for="p in g.points" :key="p.id" :class="{ on: isOn(p.id), dis: !isOn(p.id) && why(p) }" :title="!isOn(p.id) && why(p) ? why(p) : p.note || p.id">
                <input type="checkbox" :checked="isOn(p.id)" :disabled="!isOn(p.id) && !!why(p)" @change="toggle(p, g)">
                <span v-if="isOn(p.id)" class="sw" :style="{ background: swatch(p.id) }"></span>{{ p.name }}<small>{{ p.unit || '—' }}</small>
              </label>
            </template>
          </template>
        </div>
      </section>

      <section class="panel">
        <div class="ph"><h2>{{ stName }}</h2><span class="ph-sub" v-if="res">{{ cst(res.start_ms).slice(0, 16) }} – {{ cst(res.end_ms).slice(0, 16) }}</span>
          <span v-if="units.length > 1" class="seg" role="group" aria-label="多单位显示"><button type="button" :class="{ on: mode === 'split' }" @click="mode = 'split'">分栏</button><button type="button" :class="{ on: mode === 'overlay' }" @click="mode = 'overlay'">叠加双轴</button></span></div>
        <div class="bar" style="margin-bottom:6px">
          <div class="legend">
            <span v-for="s in selected" :key="s.id"><i :style="{ background: swatch(s.id) }"></i>{{ s.device_name === '全站' ? '' : s.device_name + ' · ' }}{{ s.name }} {{ s.unit }}
              <button type="button" :aria-label="`移除 ${s.name}`" @click="selected = selected.filter((x) => x.id !== s.id)">×</button></span>
          </div><span class="sp"></span>
          <span v-if="res" class="agg">聚合 <b>{{ bucketText(res.bucket_s) }}</b>{{ res.bucket_s ? ' · 淡色带 = 每格最小–最大' : '' }}{{ loading ? ' · 加载中…' : '' }}</span>
        </div>
        <div v-if="err" class="err-line" role="alert">{{ err }}</div>
        <div v-if="!selected.length" class="hist-empty">在左侧选择测点（最多 6 条）</div>
        <div v-show="selected.length" ref="el" class="hchart" :class="{ two: split }" role="img" :aria-label="`历史曲线：${selected.map((s) => s.name).join('、')}`"></div>
        <div v-if="res && series.length" class="statrow">
          <div v-for="s in series" :key="s.id"><i :style="{ background: swatch(s.id) }"></i>{{ s.name }} 最小 / 均值 / 最大{{ res.bucket_s ? '（最小 / 最大为区间内原始极值）' : '' }}
            <b>{{ fmtNum(statsOf(s).min, s.unit) }} / {{ fmtNum(statsOf(s).avg, s.unit) }} / {{ fmtNum(statsOf(s).max, s.unit) }} {{ s.unit }}</b>
            <template v-if="statsOf(s).kwh != null">区间电量 <b>{{ fmtNum(statsOf(s).kwh, 'kWh') }} kWh</b></template></div>
          <div v-if="coverage">数据完整率<b>{{ coverage.pct.toFixed(1) }} %</b>{{ coverage.gap > 0 ? `缺 ${fmtAge(coverage.gap / 1000)}` : '' }}</div>
        </div>
        <p class="note" style="margin-top:8px">聚合随范围自动选：≤ 2 h 原始值，≤ 2 天每 1 分钟平均（手机上 24 h 用每 5 分钟平均），≤ 10 天每 15 分钟平均，更长每 1 小时平均（大范围查 1 分钟预聚合，不拉原始数据）。无数据的时段曲线断开、灰底标时长，不连线、不补 0。全站总功率 = 各电表之和，某一时刻缺任一块表就留空。区间电量 = 功率对时间积分（估算，以电能表为准）。</p>
      </section>
    </div>

    <template v-if="drawer">
      <div class="drawer-bg" @click="drawer = false"></div>
      <div class="drawer" role="dialog" aria-label="选择测点">
        <div class="bar" style="margin-bottom:8px"><b>测点</b><span class="pg-sub">已选 {{ selected.length }} / 6 · 最多 2 种单位</span><span class="sp"></span><button type="button" class="btn" @click="drawer = false">完成</button></div>
        <input v-model="search" class="sel pk-search" placeholder="搜索测点 / 设备">
        <div class="picker">
          <template v-for="g in filtered" :key="g.device">
            <button type="button" class="dv" @click="toggleGroup(g.device)">{{ open.has(g.device) || search ? '▾' : '▸' }} {{ g.name }}<small>{{ g.type_name }}</small></button>
            <template v-if="open.has(g.device) || search">
              <label v-for="p in g.points" :key="p.id" :class="{ on: isOn(p.id), dis: !isOn(p.id) && why(p) }">
                <input type="checkbox" :checked="isOn(p.id)" :disabled="!isOn(p.id) && !!why(p)" @change="toggle(p, g)">
                <span v-if="isOn(p.id)" class="sw" :style="{ background: swatch(p.id) }"></span>{{ p.name }}<small>{{ p.unit || '—' }}</small>
              </label>
            </template>
          </template>
        </div>
      </div>
    </template>
  </main>
</template>
