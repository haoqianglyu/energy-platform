<script setup>
import CopyCode from '@/admin/components/CopyCode.vue'
import { simStation } from '../../twin/sim.js'
// 点选设备后的侧边栏（2D / 3D 共用）：实时值（每个值带 实测 / 估算 / 示意 徽标）、近 1 h 曲线、诊断、告警。
// 桌面：右侧浮层；手机（≤ 600px）：底部抽屉；手机横屏：右侧全高。
// - 曲线、诊断、告警同一套状态判定（config/diag.yaml:state，live.diag.thresholds）和同一个统计窗口
//   （诊断任务的近 1 h：computed_at 往前 window_s），曲线按阈值把加载 / 卸载 / 停机段分色，卸载段琥珀色
//   （和「空载电耗」同色）；断点画断线 + 灰底，不连到 0（fable-review-impl-v1 第 1 条）
// - 图表实例绑定在容器上：容器被 v-if 移除时 dispose，新容器出现再 init（codex-review-v1 第 10 条）
import { computed, ref, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, MarkLineComponent, MarkAreaComponent, VisualMapComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { getSeries, getHistory } from '../../api/client.js'
import RangePicker from '../RangePicker.vue'
import StateIcon from './StateIcon.vue'
import { MINUTES, bucketText, seriesAggText, axisLabel } from '../../ranges.js'
import { cst } from '../../monitor.js'
import { theme } from '../../theme.js'
import { fmt, hhmm, hms, cssVar } from '../../format.js'
import { bandFull, devView, stText, KIND, TYPE_NAME, SEV_NAME, fmtVal, durText as lastText, primaryValue, withGaps, sampleStepS, meanStepS } from '../../twin/state.js'
import KindBadge from './KindBadge.vue'

echarts.use([LineChart, GridComponent, TooltipComponent, MarkLineComponent, MarkAreaComponent, VisualMapComponent, CanvasRenderer])

const props = defineProps({ dev: Object, d: Object, stationId: [Number, String] })
const emit = defineEmits(['close'])

const v = computed(() => devView(props.dev || {}, props.d))   // 没测点的设备写「无测点」，不当成状态未知（和 2D、3D 标签同一来源）
const QUAL = { GOOD: '', STALE: '超时', PENDING: '未接入', BAD: '质量差', BAD_COMM: '通讯失败', UNCERTAIN: '不确定' }
const QUAL_F4 = { BAD_OPEN: '断线', BAD_OVER: '超量程' }   // 绑了点的过滤器、车间（F4a）；别的设备照旧写原码，画面不变
const qualText = (q) => QUAL[q] || (['filter', 'workshop'].includes(props.dev?.type) && QUAL_F4[q]) || q
const values = computed(() => props.d?.values || [])
const chartPoint = computed(() => {
  const p = primaryValue(props.dev, props.d)
  return p?.kind === 'measured' && p.point ? p : null
})
const isPower = computed(() => chartPoint.value?.unit === 'kW')
const specs = computed(() => {
  const x = props.dev || {}
  const out = []
  if (x.type === 'compressor') {
    if (x.meter_tag) out.push(['电表', x.meter_tag])
    if (x.rated_kw) out.push(['额定功率', `${x.rated_kw} kW · ${x.drive_name || ''}`])
    if (x.fad_m3min) out.push(['标定排气量', `${x.fad_m3min} m³/min`])
    if (x.load_mpa) out.push(['加载 / 卸载压力', `${x.load_mpa} / ${x.unload_mpa} MPa`, '人工录入'])
    if (x.target_mpa) out.push(['恒压目标', `${x.target_mpa} MPa`, '人工录入'])
  }
  if (x.type === 'tank') {
    if (x.volume_m3) out.push(['容积', x.volume_m3 >= 0.1 ? `${x.volume_m3} m³` : `${Math.round(x.volume_m3 * 1000)} L`])
    if (bandFull(x.band)) {   // 缺数的不列（同工艺图、3D）
      out.push([`${x.band.load_label || '加载'} / ${x.band.unload_label || '卸载'}设定`, `${x.band.load_mpa} / ${x.band.unload_mpa} MPa`, '人工录入'])
      out.push(['压力带 下限 / 上限', `${x.band.low_mpa} / ${x.band.high_mpa} MPa`, '人工录入'])
      if (x.band.low_note) out.push(['说明', x.band.low_note])
    }
  }
  if (x.model) out.push(['型号', x.model])
  if (x.point_note) out.push(['安装', x.point_note])
  if (x.note) out.push(['说明', x.note])
  return out
})
const diag = computed(() => props.d?.diag)
// 诊断窗口：computed_at 往前 window_s（缺省近 1 h 到现在）
const win = computed(() => {
  const dg = diag.value
  if (!dg?.computed_at) return null
  const t1 = Date.parse(dg.computed_at)
  return { t0: t1 - (dg.window_s || 3600) * 1000, t1 }
})
const winText = computed(() => (win.value ? `${hhmm(win.value.t0)}–${hhmm(win.value.t1)}` : '近 1 h'))
const range2 = (r) => (r ? `${fmt(r[0], 2)}–${fmt(r[1], 2)}` : '')

// ---------- 曲线 ----------
const el = ref(null)
let chart = null, chartEl = null, timer = null, gen = 0, ro = null
const empty = ref(false)
// ---------- 布尔量（通电 / 断电）：不画数值曲线，画状态时间条 ----------
// 判定：测点元数据（type / unit / 二值枚举）或 值集合只有 0 / 1（且无物理单位，避免把一直为 0 的功率当成布尔量）
const BOOL_UNITS = new Set(['bool', 'boolean', 'on/off', '开关'])
function isBoolPt(p, data) {
  const t = String(p.type || p.dtype || p.data_type || '').toLowerCase()
  if (t === 'bool' || t === 'boolean' || typeof p.value === 'boolean') return true
  if (BOOL_UNITS.has(String(p.unit || '').toLowerCase())) return true
  const en = p.enum || p.labels
  if (Array.isArray(en) && en.length === 2) return true
  if (p.unit) return false
  const vs = data.map((x) => x[1]).filter((x) => x != null)
  return vs.length > 0 && vs.every((x) => x === 0 || x === 1 || x === true || x === false)
}
const boolBar = ref(null)
const boolTip = ref(null)
const boolLabels = computed(() => {
  const en = chartPoint.value?.enum || chartPoint.value?.labels
  return Array.isArray(en) && en.length === 2 ? { off: en[0], on: en[1] } : { off: '断电', on: '通电' }
})
const durText = (ms) => {
  const m = Math.round(ms / 60e3)
  return m < 1 ? `${Math.round(ms / 1e3)} s` : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ''}`
}
function buildBool(raw, stepMs, x0, x1) {
  const pts = raw.filter(([t]) => t >= x0 && t <= x1).map(([t, v]) => [t, v == null ? null : (v === true || Number(v) >= 0.5 ? 1 : 0)])
  const gapMs = stepMs * 3, segs = []
  const push = (a, b, s) => { if (b <= a) return; const L = segs[segs.length - 1]; if (L && L.s === s && L.b >= a) L.b = b; else segs.push({ a, b, s }) }
  if (!pts.length) push(x0, x1, null)
  else {
    const f = pts[0]
    push(x0, f[0], f[0] - x0 > gapMs ? null : f[1])
    pts.forEach(([t, s], i) => {
      const e = i + 1 < pts.length ? pts[i + 1][0] : x1
      if (s == null) return push(t, e, null)
      if (e - t > gapMs) { const m = Math.min(e, t + stepMs); push(t, m, s); push(m, e, null) } else push(t, e, s)
    })
  }
  const W = x1 - x0 || 1, L = boolLabels.value
  const tf = (t) => (W > 86400e3 ? cst(t).slice(5, 16) : hhmm(t))
  let on = 0, off = 0
  for (const g of segs) {
    if (g.s === 1) on += g.b - g.a; else if (g.s === 0) off += g.b - g.a
    g.l = ((g.a - x0) / W) * 100; g.w = ((g.b - g.a) / W) * 100
    g.tip = `${g.s == null ? '无数据' : g.s ? L.on : L.off} ${tf(g.a)}–${tf(g.b)}，持续 ${durText(g.b - g.a)}`
  }
  const known = pts.filter((x) => x[1] != null)
  let sw = 0
  for (let i = 1; i < known.length; i++) if (known[i][1] !== known[i - 1][1]) sw++
  return { segs, onPct: on + off ? (on / (on + off)) * 100 : null, sw, t0: tf(x0), t1: tf(x1), na: segs.some((g) => g.s == null) }
}
const gapN = ref(0)

function bindChart(node) {
  if (chartEl === node) return
  chart?.dispose()
  ro?.disconnect()
  chart = null
  chartEl = node
  if (!node) return
  chart = echarts.init(node, null, { renderer: 'canvas' })
  ro = new ResizeObserver(() => chart?.resize())
  ro.observe(node)
}

// 时间范围（11-12 统一）：默认 1 h = 诊断窗口（和下面诊断同一窗口，行为不变）；10 min / 24 h 走原接口；
// 7 天 / 30 天 / 自定义查 /api/history（预聚合，图上标「每 15 分钟平均」等）
const rng = ref({ key: '1h' })
const bucketS = ref(2)
const aggText = ref(bucketText(2))
const span = ref(3600e3)
const xr = ref(null)
const diagWin = computed(() => rng.value.key === '1h' && isPower.value && !!win.value)
async function load() {
  const p = chartPoint.value
  await nextTick()
  bindChart(el.value)
  if (!p || !chart) return
  const my = ++gen
  const k = rng.value.key
  try {
    let data, step
    if (MINUTES[k]) {
      const r = await getSeries(p.point, MINUTES[k], null, props.stationId)
      if (my !== gen || !chart) return
      data = (r.data || []).map(([t, val, q]) => [t, q && q !== 'GOOD' ? null : val])
      if (diagWin.value) data = data.filter(([t]) => t >= win.value.t0 && t <= win.value.t1)
      bucketS.value = r.interval_s || 2
      // 低频测点（LoRa 60 s、UC100 30 s、环境 10 s）按实际点距判断断档，否则每个点都被当成孤立点、整图空白
      const stepS = sampleStepS(data, bucketS.value)
      aggText.value = seriesAggText(bucketS.value, meanStepS(data))
      step = stepS * 1000
      span.value = MINUTES[k] * 60e3
      xr.value = null
    } else {
      const q = k === 'custom' ? { start: rng.value.start, end: rng.value.end } : { range: k }
      const h = await getHistory(props.stationId, [p.point], q)
      if (my !== gen || !chart) return
      data = (h.series?.[0]?.data || []).map((d) => [d[0], d[1]])
      bucketS.value = h.bucket_s
      aggText.value = bucketText(h.bucket_s)
      step = Math.max(1, sampleStepS(data, h.bucket_s)) * 1000
      span.value = h.end_ms - h.start_ms
      xr.value = { min: h.start_ms, max: Math.min(h.end_ms, Date.now()) }
    }
    empty.value = !data.some((x) => x[1] != null)
    if (isBoolPt(p, data)) {
      const x1 = xr.value ? xr.value.max : Date.now()
      boolBar.value = buildBool(data, step, xr.value ? xr.value.min : x1 - span.value, x1)
      return
    }
    boolBar.value = null
    draw(data, p, step)
  } catch (e) { console.warn('[twin series]', e.message) }
}
const rangeTitle = computed(() => {
  const k = rng.value.key
  if (diagWin.value) return `诊断窗口 ${winText.value}`
  if (k === 'custom' && rng.value.start) return `${cst(rng.value.start).slice(5, 16)} – ${cst(rng.value.end).slice(5, 16)}`
  return { '10m': '近 10 分钟', '1h': '近 1 小时', '24h': '近 24 小时', '7d': '近 7 天', '30d': '近 30 天' }[k]
})
watch(rng, () => load(), { deep: true })

function draw(raw, p, stepMs) {
  const k = { ink1: cssVar('--ink-1'), ink2: cssVar('--ink-2'), muted: cssVar('--muted'), grid: cssVar('--gridline'), axis: cssVar('--axisline'),
    mono: cssVar('--font-mono'), surface: cssVar('--chart-surface'), pressure: cssVar('--q-pressure'), band: cssVar('--q-pressure-band'),
    power: cssVar('--q-power'), unload: cssVar('--unload'), off: cssVar('--st-off'), crit: cssVar('--st-crit'), gap: cssVar('--track') }
  const g = withGaps(raw, stepMs * 3)
  gapN.value = g.gaps.length
  const b = bandFull(props.dev?.band) ? props.dev.band : null
  const pres = p.unit?.startsWith('MPa')
  const vals = raw.map((x) => x[1]).filter((x) => x != null)
  // 点少（低频测点 10 min 窗口只有 10 个点）时显示数据点，单点 / 被断档隔开的点也看得见
  const sparse = vals.length <= 120
  const th = diag.value?.thresholds
  const rated = props.dev?.rated_kw
  const fixed = props.dev?.drive === 'fixed' || !props.dev?.drive
  const extra = pres && b ? [b.load_mpa, b.unload_mpa, b.low_mpa] : []
  let lo = Math.min(...vals, ...extra), hi = Math.max(...vals, ...extra)
  if (isPower.value) { lo = 0; hi = Math.max(hi, rated || 0) }
  const pad = (hi - lo) * 0.08 || 0.01
  const markArea = [...g.gaps.map(([a, c]) => [{ xAxis: a, itemStyle: { color: k.gap, opacity: 0.9 } }, { xAxis: c }])]
  if (pres && b) markArea.unshift([{ yAxis: b.load_mpa, itemStyle: { color: k.band } }, { yAxis: b.unload_mpa }])
  const marks = pres && b ? [
    { yAxis: b.load_mpa, name: `${b.load_label || '加载'} ${b.load_mpa}`, lineStyle: { color: k.pressure, type: [4, 3], width: 1 } },
    { yAxis: b.unload_mpa, name: `${b.unload_label || '卸载'} ${b.unload_mpa}`, lineStyle: { color: k.pressure, type: [4, 3], width: 1 } },
    ...(b.low_mpa != null ? [{ yAxis: b.low_mpa, name: `末端最低 ${b.low_mpa}`, lineStyle: { color: k.crit, type: [2, 3], width: 1 } }] : []),
  ] : isPower.value && th && rated && fixed ? [
    { yAxis: th.load_ratio * rated, name: `加载 ≥ ${Math.round(th.load_ratio * 100)}%`, lineStyle: { color: k.muted, type: [3, 3], width: 1 } },
  ] : []
  // 功率曲线按同一阈值分段着色：≥ 加载阈值 紫（加载 / 运行）；停机阈值–加载阈值 琥珀（卸载）；< 停机阈值 灰（停机）
  const visualMap = isPower.value && th && rated ? [{
    show: false, type: 'piecewise', dimension: 1, seriesIndex: 0,
    pieces: fixed
      ? [{ lt: th.stop_ratio * rated, color: k.off }, { gte: th.stop_ratio * rated, lt: th.load_ratio * rated, color: k.unload }, { gte: th.load_ratio * rated, color: k.power }]
      // 两段时最后一段必须给上界：ECharts 5 两段 piecewise 末段无上界会在 getVisualGradient 抛 'coord'，整条线不画（变频 / 启停机）
      : [{ lt: th.stop_ratio * rated, color: k.off }, { gte: th.stop_ratio * rated, lte: 1e6, color: k.power }],
  }] : undefined
  const color = isPower.value ? k.power : pres ? k.pressure : k.ink2
  chart.setOption({
    animation: false, backgroundColor: 'transparent',
    grid: { left: 40, right: 10, top: 10, bottom: 22 },
    tooltip: { trigger: 'axis', backgroundColor: k.surface, borderColor: k.axis, textStyle: { color: k.ink1, fontFamily: k.mono, fontSize: 12 },
      formatter: (ps) => ps[0] && ps[0].value[1] != null ? `${span.value > 2 * 86400e3 ? cst(ps[0].value[0]).slice(5, 16) : hms(ps[0].value[0])}<br><b>${fmt(ps[0].value[1], p.unit === 'kW' ? 1 : 3)}</b> ${p.unit}` : '' },
    visualMap,
    xAxis: { type: 'time', splitNumber: 3, min: diagWin.value ? win.value.t0 : xr.value ? xr.value.min : 'dataMin', max: diagWin.value ? win.value.t1 : xr.value ? xr.value.max : 'dataMax',
      axisLine: { lineStyle: { color: k.axis } }, axisTick: { show: false },
      axisLabel: { color: k.muted, fontSize: 12, fontFamily: k.mono, formatter: (t) => axisLabel(t, span.value), hideOverlap: true }, splitLine: { show: false } },
    yAxis: { type: 'value', min: vals.length ? +(lo - (isPower.value ? 0 : pad)).toFixed(3) : null, max: vals.length ? +(hi + pad).toFixed(3) : null, splitNumber: 3,
      axisLabel: { color: k.muted, fontSize: 12, fontFamily: k.mono, formatter: (x) => (p.unit === 'kW' && Math.abs(hi) >= 10 ? x.toFixed(0) : x.toFixed(2)) },
      splitLine: { lineStyle: { color: k.grid } } },
    // 有 visualMap 时不能给 lineStyle.color（会盖掉分段着色）
    series: [{ type: 'line', data: g.data, showSymbol: sparse, symbol: 'circle', symbolSize: 3, connectNulls: false, lineStyle: visualMap ? { width: 1.5 } : { width: 1.5, color }, itemStyle: visualMap ? {} : { color },
      markArea: markArea.length ? { silent: true, data: markArea } : undefined,
      markLine: marks.length ? { symbol: 'none', silent: true, label: { color: k.ink2, fontSize: 11, fontFamily: k.mono, formatter: (m) => m.name, position: 'insideStartTop' },
        data: marks } : undefined }],
  }, true)
}
watch(() => [props.dev?.id, props.stationId, !!chartPoint.value], () => { gen++; load() })
watch(() => diag.value?.computed_at, () => load())
watch(theme, () => setTimeout(load, 0))
onMounted(() => { load(); timer = setInterval(load, 15000) })
onBeforeUnmount(() => { clearInterval(timer); gen++; bindChart(null) })
const onKey = (e) => { if (e.key === 'Escape') { e.stopPropagation(); emit('close') } }
</script>

<template>
  <aside class="tws" role="dialog" aria-modal="false" :aria-label="`${dev?.name} 详情`" @keydown="onKey">
    <div class="tws-stbar" :class="`tws-stbar-${v.cls || 'none'}`" aria-hidden="true"></div>
    <div class="tws-grip" aria-hidden="true"></div>
    <header class="tws-head">
      <div>
        <div class="tws-name">{{ dev?.tag ? dev.tag + ' · ' : '' }}{{ dev?.name }}</div>
        <div class="tws-sub">{{ TYPE_NAME[dev?.type] || dev?.type }}{{ dev?.drive_name ? ' · ' + dev.drive_name : '' }}</div>
        <div v-if="dev?.device" class="tws-sub tws-code">编码 <span class="tws-code-v" data-testid="tws-code">{{ dev.device }}</span><CopyCode :value="String(dev.device)" label="设备编码" /></div>
      </div>
      <button type="button" class="tws-close" aria-label="关闭详情" @click="emit('close')">✕</button>
    </header>

    <div class="tws-body">
      <div v-if="v.label" class="tws-state" :class="`tws-st-${v.cls}`">
        <svg class="tws-dot" viewBox="-6 -6 12 12" aria-hidden="true"><StateIcon :st="v.st" /></svg><b>{{ v.label === '实测' && simStation ? '模拟' : stText(v.label) }}</b>
        <small v-if="d?.basis">{{ d.basis }}</small>
      </div>

      <section v-if="d?.alarms?.length" class="tws-sec">
        <h3>活动告警</h3>
        <ul class="tws-alarms">
          <li v-for="a in d.alarms" :key="a.id" :class="`tws-sev-${a.severity}`">
            <span class="tws-sev">{{ SEV_NAME[a.severity] || a.severity }}</span>
            <div><div>{{ a.title }}</div><small>{{ a.desc }}<template v-if="a.time"> · {{ hhmm(a.time) }} 起</template>{{ a.acked ? ' · 已确认' : ' · 未确认' }}</small></div>
          </li>
        </ul>
      </section>

      <section class="tws-sec">
        <h3>实时值</h3>
        <p v-if="!dev?.has_points && dev?.type !== 'workshop'" class="tws-nopt">无测点：一期没有{{ dev?.type === 'dryer' ? '露点 / 压差' : dev?.type === 'filter' ? '压差' : dev?.type === 'controller' ? '联控通讯' : dev?.type === 'regulator' ? '电子压力（只有机械表）' : '' }}测点，图上静态显示，不代表实际运行状态。</p>
        <table v-else-if="values.length" class="tws-vals">
          <tr v-for="x in values" :key="x.key">
            <th>{{ x.label }}</th>
            <td class="num">{{ fmtVal(x) }}<span class="tws-u">{{ x.unit || '' }}</span>
              <div v-if="x.range" class="tws-range">区间 {{ range2(x.range) }}</div>
              <div v-if="x.quality && QUAL[x.quality] !== ''" class="tws-q">{{ qualText(x.quality) }}</div>
              <div v-if="x.value == null && x.last?.value != null" class="tws-q" data-testid="tws-last">上次 {{ fmtVal({ ...x, value: x.last.value }) }}<template v-if="x.last.age_s >= 60"> · {{ lastText(x.last.age_s) }}前</template></div>
            </td>
            <td><KindBadge :kind="x.kind" :title="x.basis || KIND[x.kind]?.long" /></td>
          </tr>
        </table>
        <p v-else class="tws-nopt">没有数据</p>
        <p v-for="x in values.filter((y) => y.basis)" :key="'b' + x.key" class="tws-basis">{{ x.label }}：{{ x.basis }}</p>
        <p v-if="values.some((y) => y.key === 'flow_est' && y.range)" class="tws-basis">产气量区间只向下修正：标定 FAD 是额定工况上限，排气压力偏高、机头磨损只会让实际产气更少。</p>
      </section>

      <section v-if="chartPoint" class="tws-sec">
        <h3>{{ rangeTitle }} · {{ chartPoint.label }}<KindBadge kind="measured" /></h3>
        <div class="tws-rng"><RangePicker v-model="rng" compact inline /><span class="tws-agg">{{ aggText }}</span></div>
        <div v-show="!boolBar" class="tws-chart-wrap"><div ref="el" class="tws-chart"></div><div v-if="empty" class="tws-empty">暂无数据</div></div>
        <div v-if="boolBar" class="tws-bool">
          <div class="tws-bool-bar" role="img" :aria-label="`${chartPoint.label}状态时间条`" @mouseleave="boolTip = null">
            <div v-for="(g, i) in boolBar.segs" :key="i" class="tws-bool-seg" :class="`tws-bool-${g.s == null ? 'na' : g.s ? 'on' : 'off'}`"
                 :style="{ left: g.l + '%', width: g.w + '%' }" @mouseenter="boolTip = g"></div>
          </div>
          <div v-if="boolTip" class="tws-bool-tip" :style="{ left: Math.min(Math.max(boolTip.l + boolTip.w / 2, 22), 78) + '%' }">{{ boolTip.tip }}</div>
          <div class="tws-bool-ax"><span>{{ boolBar.t0 }}</span><span>{{ boolBar.t1 }}</span></div>
          <p class="tws-legend">
            <span><i class="tws-bool-on"></i>{{ boolLabels.on }}</span>
            <span><i class="tws-bool-off"></i>{{ boolLabels.off }}</span>
            <span><i class="tws-bool-na"></i>无数据</span>
          </p>
          <p class="tws-bool-sum">{{ boolLabels.on }}占比 <b>{{ boolBar.onPct == null ? '—' : fmt(boolBar.onPct, 0) + '%' }}</b> · 切换 <b>{{ boolBar.sw }}</b> 次</p>
        </div>
        <p v-else-if="!isPower && gapN" class="tws-legend"><span><i class="tws-gap"></i>无数据 {{ gapN }} 处</span></p>
        <p v-if="isPower && diag?.thresholds" class="tws-legend">
          <span><i style="background:var(--q-power)"></i>{{ dev?.drive === 'fixed' ? '加载' : '运行' }}</span>
          <span v-if="dev?.drive === 'fixed'"><i style="background:var(--unload)"></i>卸载（{{ Math.round(diag.thresholds.stop_ratio * 100) }}–{{ Math.round(diag.thresholds.load_ratio * 100) }}% 额定）</span>
          <span><i style="background:var(--st-off)"></i>停机</span>
          <span><i class="tws-gap"></i>断点{{ gapN ? ` ${gapN} 处` : '' }}</span>
        </p>
      </section>

      <section v-if="diag" class="tws-sec">
        <h3>诊断（{{ winText }}，与曲线同一窗口）</h3>
        <table class="tws-vals">
          <template v-if="diag.mode === 'load_unload'">
            <tr><th>加载率</th><td class="num">{{ fmt(diag.load_rate_pct, 0) }}<span class="tws-u">%</span></td><td><KindBadge kind="estimated" title="按功率阈值判定的加载 / 卸载时长：t加载 / (t加载 + t卸载)" /></td></tr>
            <tr><th>加卸载次数</th><td class="num">{{ diag.cycles ?? '—' }}<span class="tws-u">次</span> <span class="tws-x">（{{ fmt(diag.cycles_per_h, 0) }} 次/h）</span></td><td><KindBadge kind="estimated" title="加载 → 卸载 的切换次数" /></td></tr>
            <tr><th>其中卸载电量</th><td class="num">{{ fmt(diag.unload_kwh, 1) }}<span class="tws-u">kWh</span></td><td><KindBadge kind="estimated" title="卸载段功率积分" /></td></tr>
          </template>
          <template v-else-if="diag.mode === 'vsd'">
            <tr><th>运行率</th><td class="num">{{ fmt(diag.run_pct, 0) }}<span class="tws-u">%</span></td><td><KindBadge kind="estimated" title="功率 ≥ 停机阈值的时长占比；变频机没有加载 / 卸载二态" /></td></tr>
          </template>
          <template v-else>
            <tr><th>运行率</th><td class="num">{{ fmt(diag.run_pct, 0) }}<span class="tws-u">%</span></td><td><KindBadge kind="estimated" /></td></tr>
            <tr><th>启停次数</th><td class="num">{{ diag.starts ?? '—' }}<span class="tws-u">次</span> <span class="tws-x">（{{ fmt(diag.starts_per_h, 0) }} 次/h）</span></td><td><KindBadge kind="estimated" title="停机 → 运行 的次数" /></td></tr>
          </template>
          <tr><th>电量</th><td class="num">{{ fmt(diag.kwh, 1) }}<span class="tws-u">kWh</span></td><td><KindBadge kind="estimated" :title="diag.kwh_basis" /></td></tr>
          <tr v-if="diag.mode !== 'start_stop'"><th>比功率</th><td class="num">{{ diag.sp == null ? '不可估' : fmt(diag.sp, 2) }}<span class="tws-u">{{ diag.sp != null ? 'kW/(m³/min)' : '' }}</span></td><td><KindBadge kind="estimated" :title="diag.sp_note || '无流量计：V = 标定 FAD × 加载时长'" /></td></tr>
        </table>
        <p class="tws-basis">电量：{{ diag.kwh_basis }}。数据覆盖率 {{ fmt(diag.coverage_pct, 0) }}%<template v-if="diag.computed_at"> · {{ hhmm(diag.computed_at) }} 计算</template></p>
      </section>

      <section v-if="specs.length" class="tws-sec">
        <h3>参数</h3>
        <dl class="tws-specs">
          <div v-for="s in specs" :key="s[0]" class="tws-spec" :class="{ 'tws-spec-stack': ['型号','说明','备注','安装位置'].includes(s[0]) || String(s[1] ?? '').length > 24 }">
            <dt>{{ s[0] }}</dt><dd>{{ s[1] }}<span v-if="s[2]" class="tws-src">{{ s[2] }}</span></dd>
          </div>
        </dl>
      </section>
    </div>
  </aside>
</template>

<style>
/* 抽屉：比卡片高一级的浮层底 + 左边界 + 左向阴影，贴右边缘通高，只留左上 / 左下圆角（非模态，不加遮罩） */
.tws{display:flex;flex-direction:column;width:360px;max-width:100%;max-height:100%;overflow:hidden;background:var(--ui-surface-overlay,var(--panel));border:0;border-left:1px solid var(--ui-border-strong,var(--line));box-shadow:var(--ui-shadow-overlay,0 12px 32px rgba(0,0,0,.22));border-radius:12px 0 0 12px;color:var(--ink-1);font-size:13px;z-index:40}
/* 顶部 2px 状态色条：与设备状态同色（通电 / 在线绿，告警黄 / 红，离线灰） */
.tws-stbar{flex:0 0 2px;height:2px;background:var(--st-off)}
.tws-stbar-good{background:var(--st-good)}.tws-stbar-warn{background:var(--st-warn)}.tws-stbar-crit{background:var(--st-crit)}
.tws-grip{display:none}
.tws-head{position:sticky;top:0;z-index:1;display:flex;align-items:flex-start;justify-content:space-between;gap:8px;padding:12px 8px 10px 16px;background:var(--ui-surface-overlay-head,var(--panel));border-bottom:1px solid var(--ui-border-strong,var(--line))}
.tws-name{font-weight:600;font-size:14px}
.tws-sub{color:var(--muted);font-size:12px;margin-top:2px}
.tws-code{display:flex;align-items:center;gap:2px;margin-top:0}
.tws-code-v{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;margin-left:4px}
.tws-close{width:40px;height:40px;display:inline-flex;align-items:center;justify-content:center;color:var(--ink-2);font-size:14px;flex-shrink:0;border-radius:4px}
.tws-close:hover{background:var(--track);color:var(--ink-1)}
.tws-body{overflow:auto;overscroll-behavior:contain;padding:12px 16px 16px;display:flex;flex-direction:column;gap:14px;min-height:0}
.tws-state{display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px}
.tws-state small{flex-basis:100%;color:var(--muted);font-size:12px;line-height:1.5}
.tws-dot{width:13px;height:13px;flex-shrink:0;overflow:visible}
.tws-st-good{color:var(--st-good)}.tws-st-warn{color:var(--st-warn)}.tws-st-crit{color:var(--st-crit)}
.tws-st-off,.tws-st-unknown,.tws-st-none{color:var(--st-off)}.tws-st-neutral{color:var(--ink-2)}
.tws-state b{color:var(--ink-1);font-weight:600}
.tws-sec h3{display:flex;align-items:center;flex-wrap:wrap;gap:6px;font-size:12px;font-weight:600;color:var(--ink-2);letter-spacing:.04em;margin-bottom:6px}
.tws-vals{width:100%;border-collapse:collapse}
.tws-vals th{text-align:left;font-weight:400;color:var(--ink-2);padding:6px 8px 6px 0;vertical-align:top;font-size:13px}
.tws-vals td{padding:6px 0;text-align:right;vertical-align:top;white-space:nowrap}
.tws-vals td:last-child{width:1%;padding-left:8px}
.tws-specs{margin:0}
.tws-spec{display:flex;gap:8px;padding:6px 0;font-size:13px;line-height:1.5}
.tws-spec dt{flex:0 0 auto;min-width:4.5em;white-space:nowrap;color:var(--ink-2);font-weight:400}
.tws-spec dd{flex:1 1 auto;min-width:0;margin:0;text-align:left;color:var(--ink-1);white-space:normal;overflow-wrap:break-word;word-break:normal}
.tws-spec-stack{flex-direction:column;gap:2px}
.tws-spec-stack dt{flex-basis:auto;width:auto}
.tws-src{margin-left:8px;font-size:12px;color:var(--muted);border:1px dashed var(--axisline);padding:0 5px;border-radius:3px;white-space:nowrap}
/* 单位固定宽度、左对齐：同一表里数字右边缘对齐（11-12） */
.tws-rng{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:0 0 6px}
.tws-rng .kd-range{margin-left:0}
.tws-agg{font-size:12px;color:var(--muted)}
.tws-u{display:inline-block;width:6.2em;text-align:left;color:var(--muted);font-size:12px;margin-left:4px;vertical-align:baseline}
.tws-x{display:block;color:var(--muted);font-size:12px}
.tws-vals td.num{font-variant-numeric:tabular-nums}
.tws-range,.tws-q{font-size:12px;color:var(--muted)}
.tws-q{color:var(--st-crit)}
.tws-vals tr+tr th,.tws-vals tr+tr td{border-top:1px solid var(--line)}
.tws-basis,.tws-nopt{font-size:12px;color:var(--muted);line-height:1.55}
.tws-nopt{font-style:italic}
.tws-chart-wrap{position:relative}
.tws-chart{height:150px}
.tws-empty{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;color:var(--muted);font-size:12px}
.tws-legend{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:12px;color:var(--ink-2);margin-top:4px}
.tws-legend span{display:inline-flex;align-items:center;gap:5px}
.tws-legend i{display:inline-block;width:12px;height:3px;border-radius:2px}
.tws-legend .tws-gap{height:10px;width:12px;background:var(--track);border:1px solid var(--axisline)}
.tws-bool{position:relative;padding-top:4px}
.tws-bool-bar{position:relative;height:24px;border-radius:3px;overflow:hidden;background:var(--track)}
.tws-bool-seg{position:absolute;top:0;bottom:0}
.tws-bool-on{background:var(--st-good)}
.tws-bool-off{background:var(--st-off);opacity:.55}
.tws-bool-na{background:repeating-linear-gradient(135deg,var(--axisline) 0 2px,transparent 2px 6px)}
.tws-bool-seg:hover{filter:brightness(1.15)}
.tws-legend i.tws-bool-on,.tws-legend i.tws-bool-off,.tws-legend i.tws-bool-na{height:10px;width:14px;border-radius:2px}
.tws-legend i.tws-bool-na{border:1px solid var(--axisline)}
.tws-bool-tip{position:absolute;top:-24px;transform:translateX(-50%);white-space:nowrap;padding:2px 8px;font-size:12px;border-radius:4px;background:var(--chart-surface,var(--panel));border:1px solid var(--axisline);color:var(--ink-1);pointer-events:none;z-index:2}
.tws-bool-ax{display:flex;justify-content:space-between;font-size:12px;color:var(--muted);font-family:var(--font-mono);margin-top:2px}
.tws-bool-sum{font-size:12px;color:var(--ink-2);margin-top:4px}
.tws-bool-sum b{color:var(--ink-1);font-weight:600;font-variant-numeric:tabular-nums}
.tws-alarms{display:flex;flex-direction:column;gap:8px}
.tws-alarms li{display:flex;gap:8px;padding:8px 10px;border-left:3px solid var(--st-off);background:var(--track);font-size:13px}
.tws-alarms small{color:var(--muted);font-size:12px}
.tws-sev{font-size:12px;font-weight:600;white-space:nowrap}
.tws-sev-critical{border-left-color:var(--st-crit)!important}.tws-sev-critical .tws-sev{color:var(--st-crit)}
.tws-sev-warning{border-left-color:var(--st-warn)!important}
.tws-sev-info{border-left-color:var(--st-info)!important}
/* 手机：底部抽屉 */
@media (max-width:600px){
  .tws{position:fixed!important;top:auto!important;left:0!important;right:0!important;bottom:0!important;width:auto;height:auto!important;max-height:72vh!important;border-radius:14px 14px 0 0!important;border-left:0;border-top:1px solid var(--ui-border-strong,var(--line));box-shadow:0 -10px 30px rgba(0,0,0,.3);padding-bottom:env(safe-area-inset-bottom)}
  .tws-grip{display:block;width:40px;height:4px;border-radius:2px;background:var(--axisline);margin:8px auto 0}
  .tws-head{padding-top:6px}
}
@media (max-height:500px) and (orientation:landscape){
  .tws{position:fixed!important;top:0!important;right:0!important;bottom:0!important;left:auto!important;width:min(360px,50vw);height:auto!important;max-height:none!important;border-radius:0!important}
  .tws-grip{display:none}
}
</style>
