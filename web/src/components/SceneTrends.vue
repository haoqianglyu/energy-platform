<script setup>
// 场景模块趋势图（冷站等）：按场景配置 trends（每张图若干测点 / 派生测点）画近 24 h / 7 天曲线，/api/history 同一口径，60 s 刷新。
import { ref, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, LegendComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { getHistory } from '../api/client.js'
import { stationId } from '../store.js'
import { theme } from '../theme.js'
import { cssVar } from '../format.js'
import { axisLabel } from '../ranges.js'

echarts.use([LineChart, GridComponent, TooltipComponent, LegendComponent, CanvasRenderer])
const props = defineProps({ trends: Array, notice: String })
const range = ref('24h')
const els = ref([])
const meta = ref([])
let charts = [], timer = null, ro = null
const COLORS = ['#7a5af0', '#2f86e8', '#7db6ee', '#e0802a', '#1a9e93']

async function load() {
  const sid = stationId.value
  const out = await Promise.all((props.trends || []).map((t) => getHistory(sid, t.series, { range: range.value }).catch(() => null)))
  meta.value = out.map((r, i) => ({ title: props.trends[i].title, bucket: r?.bucket_label, series: r?.series || [] }))
  await nextTick()
  const ink = cssVar('--ink-2'), grid = cssVar('--gridline'), muted = cssVar('--muted')
  meta.value.forEach((m, i) => {
    const el = els.value[i]
    if (!el) return
    if (!charts[i]) charts[i] = echarts.init(el)
    const units = [...new Set(m.series.map((s) => s.unit))]
    charts[i].setOption({
      animation: false, color: COLORS, grid: { left: 52, right: units.length > 1 ? 52 : 16, top: 52, bottom: 26 },
      legend: { top: 0, left: 0, textStyle: { color: ink, fontSize: 12 }, itemWidth: 14 },
      tooltip: { trigger: 'axis', valueFormatter: (v) => (v == null ? '—' : Number(v).toFixed(2)) },
      // 图例在最上一行，轴名（单位）在图例下方、网格上方，互不重叠；时间刻度同 TrendPair（24 h 显示时:分、7 天显示月-日）
      xAxis: { type: 'time', axisLabel: { color: muted, fontSize: 12, hideOverlap: true, formatter: (v) => axisLabel(v, range.value === '7d' ? 7 * 86400e3 : 86400e3) }, axisLine: { lineStyle: { color: grid } } },
      yAxis: units.slice(0, 2).map((u, k) => ({ type: 'value', scale: true, name: u, nameTextStyle: { color: muted }, position: k ? 'right' : 'left',
        axisLabel: { color: muted, fontSize: 12 }, splitLine: { show: !k, lineStyle: { color: grid } } })),
      series: m.series.map((s, k) => ({ name: s.name + (s.device === 'calc' ? '' : ''), type: 'line', showSymbol: false, connectNulls: false,
        yAxisIndex: Math.max(0, units.indexOf(s.unit)) > 1 ? 1 : Math.max(0, units.indexOf(s.unit)), lineStyle: { width: k ? 1.5 : 2 },
        data: (s.data || []).map((p) => [p[0], p[1]]) })),
    }, true)
  })
}
onMounted(() => {
  load()
  timer = setInterval(load, 60000)
  ro = new ResizeObserver(() => charts.forEach((c) => c?.resize()))
  els.value.forEach((e) => e && ro.observe(e))
})
onBeforeUnmount(() => { clearInterval(timer); ro?.disconnect(); charts.forEach((c) => c?.dispose()) })
watch([range, stationId, theme], () => { charts.forEach((c) => c?.dispose()); charts = []; load() })
</script>

<template>
  <section class="panel p-trend p-scene-trend">
    <div class="ph"><h2>趋势</h2><span class="ph-sub">{{ meta[0]?.bucket ? (meta[0].bucket.startsWith('每') ? meta[0].bucket : `每 ${meta[0].bucket}`) : '' }}{{ notice ? ' · 模拟夏季工况' : '' }}</span>
      <div class="st-rng" role="group" aria-label="时间范围">
        <button v-for="r in ['24h', '7d']" :key="r" type="button" :class="{ on: range === r }" @click="range = r">{{ r === '24h' ? '24 小时' : '7 天' }}</button>
      </div>
    </div>
    <div v-for="(t, i) in trends" :key="t.title" class="st-block">
      <div class="st-title">{{ t.title }}</div>
      <div :ref="(el) => (els[i] = el)" class="st-chart"></div>
    </div>
  </section>
</template>

<style>
.p-scene-trend .st-rng{margin-left:auto;display:flex;gap:4px}
.p-scene-trend .st-rng button{min-height:32px;padding:0 10px;border:1px solid var(--line);background:transparent;color:var(--ink-2);border-radius:4px;font-size:13px;cursor:pointer}
.p-scene-trend .st-rng button.on{background:var(--ink-1);color:var(--panel);border-color:var(--ink-1)}
.p-scene-trend .st-title{font-size:13px;color:var(--ink-2);margin:10px 0 2px}
.p-scene-trend .st-chart{height:240px;width:100%}
</style>
