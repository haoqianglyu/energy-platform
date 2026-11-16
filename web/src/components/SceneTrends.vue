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
// 时间范围可由页面（总览页头）v-model:range 控制：'24h' / '7d'
const range = defineModel('range', { default: '24h' })
const els = ref([])
const meta = ref([])
let charts = [], timer = null, ro = null
// 配色读 shadcn token（--ui-chart-1…5，深浅色跟 <html data-theme>）
const COLORS = () => [1, 2, 3, 4, 5].map((i) => cssVar(`--ui-chart-${i}`))

async function load() {
  const sid = stationId.value
  const out = await Promise.all((props.trends || []).map((t) => getHistory(sid, t.series, { range: range.value }).catch(() => null)))
  meta.value = out.map((r, i) => ({ title: props.trends[i].title, bucket: r?.bucket_label, series: r?.series || [] }))
  await nextTick()
  const ink = cssVar('--ui-muted-foreground'), grid = cssVar('--ui-chart-grid'), muted = cssVar('--ui-muted-foreground'), colors = COLORS()
  meta.value.forEach((m, i) => {
    const el = els.value[i]
    if (!el) return
    if (!charts[i]) charts[i] = echarts.init(el)
    const units = [...new Set(m.series.map((s) => s.unit))]
    charts[i].setOption({
      animation: false, color: colors, grid: { left: 52, right: units.length > 1 ? 52 : 16, top: 52, bottom: 26 },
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
  <section class="rounded-xl border bg-card text-card-foreground shadow-xs">
    <div class="flex flex-wrap items-start gap-x-4 gap-y-2 px-5 pt-4 max-[600px]:px-4">
      <div class="min-w-0">
        <h2 class="text-[15px] font-semibold leading-snug">趋势</h2>
        <p class="mt-0.5 text-[13px] text-muted-foreground">{{ range === '7d' ? '近 7 天' : '近 24 小时' }}{{ meta[0]?.bucket ? ` · ${meta[0].bucket.startsWith('每') ? meta[0].bucket : `每 ${meta[0].bucket}`}` : '' }}{{ notice ? ' · 模拟夏季工况' : '' }}</p>
      </div>
      <div class="ml-auto inline-flex h-8 items-center rounded-lg bg-muted p-0.75 text-muted-foreground" role="group" aria-label="时间范围">
        <button v-for="r in ['24h', '7d']" :key="r" type="button" :aria-pressed="range === r" @click="range = r"
                :class="['inline-flex h-full items-center rounded-md px-2.5 text-[13px] font-medium transition-colors', range === r ? 'bg-background text-foreground shadow-sm dark:bg-input/[0.13]' : 'hover:text-foreground']">{{ r === '24h' ? '24 小时' : '7 天' }}</button>
      </div>
    </div>
    <div class="px-5 pb-4 pt-1 max-[600px]:px-4">
      <div v-for="(t, i) in trends" :key="t.title" :class="i && 'mt-3 border-t border-dashed pt-3'">
        <div class="mb-1 mt-2 text-xs font-medium text-muted-foreground">{{ t.title }}</div>
        <div :ref="(el) => (els[i] = el)" class="h-[240px] w-full"></div>
      </div>
    </div>
  </section>
</template>
