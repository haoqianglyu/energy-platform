<script setup>
// 用能分析的两张图（环形 / 堆叠柱）：ECharts 按安装模块引（同 admin/charts.js，不把整套图表打进来）。
// build(colors) 返回配置；颜色每次从 CSS 变量取，切主题时重画。点环形图的某一块 → emit('pick', key)
import { ref, watch, onMounted, onBeforeUnmount } from 'vue'
import { use, init } from 'echarts/core'
import { install as PieChart } from 'echarts/lib/chart/pie/install.js'
import { install as BarChart } from 'echarts/lib/chart/bar/install.js'
import { install as GridComponent } from 'echarts/lib/component/grid/install.js'
import { install as TooltipComponent } from 'echarts/lib/component/tooltip/install.js'
import { install as LegendComponent } from 'echarts/lib/component/legend/install.js'
import { install as CanvasRenderer } from 'echarts/lib/renderer/installCanvasRenderer.js'
import { theme } from '../theme.js'
import { cssVar } from '../format.js'

use([PieChart, BarChart, GridComponent, TooltipComponent, LegendComponent, CanvasRenderer])
const props = defineProps({ build: { type: Function, required: true }, label: String })
const emit = defineEmits(['pick'])
const el = ref(null)
let chart = null, ro = null
const CAT = ['--ui-chart-1', '--ui-chart-2', '--ui-chart-3', '--ui-chart-4', '--ui-chart-5', '--series-1']
const colors = () => ({ cat: CAT.map(cssVar), grey: cssVar('--st-off'), text: cssVar('--ui-muted-foreground'), grid: cssVar('--ui-chart-grid'), axis: cssVar('--ui-chart-axis'), bg: cssVar('--ui-card') })
function draw() {
  if (!el.value) return
  if (!chart) {
    chart = init(el.value)
    chart.on('click', (p) => { if (p.data?.key) emit('pick', p.data.key) })
    ro = new ResizeObserver(() => chart?.resize())
    ro.observe(el.value)
  }
  chart.setOption(props.build(colors()), true)
}
onMounted(draw)
watch(() => props.build, draw)
watch(theme, () => setTimeout(draw, 0))
onBeforeUnmount(() => { ro?.disconnect(); chart?.dispose(); chart = null })
</script>

<template>
  <div ref="el" role="img" :aria-label="label" class="h-full w-full" />
</template>
