<script setup>
// 告警详情正文（告警页右栏 / 窄屏右侧 Sheet 共用）：级别、规则、起止、确认状态 + 触发前后曲线（开始前 30 min 到恢复后 10 min）。
// 确认按钮旁「去管理平台处理 / 在管理平台查看」外链（二期第 18 段 PR-I）。
// 从 Alarms.vue 拆出：宽屏 sticky 右栏和 < 1100 的非模态 Sheet 渲染同一份内容；曲线容器换了会重新绑定（Codex 16）。
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, MarkAreaComponent, MarkLineComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { theme } from '../../theme.js'
import { cssVar } from '../../format.js'
import { SEV, fmtNum, fmtDur, cst } from '../../monitor.js'
import { cn } from '@/lib/utils'
import { isEventAlarm, conditionText } from '@/lib/alarmKinds.js'
import { Button } from '@/components/ui/button'
import { TriangleAlert, CircleAlert, Info, ChevronRight, ExternalLink } from '@lucide/vue'
import { user } from '../../auth.js'
import { pageOk } from '../../store.js'
import { adminUrl } from '../../admin/links.js'

echarts.use([LineChart, GridComponent, TooltipComponent, MarkAreaComponent, MarkLineComponent, CanvasRenderer])
const props = defineProps({ detail: { type: Object, required: true }, busyAck: Boolean })
const emit = defineEmits(['ack'])
const SEVI = { critical: { icon: TriangleAlert, cls: 'text-destructive' }, warning: { icon: CircleAlert, cls: 'text-warning' }, info: { icon: Info, cls: 'text-muted-foreground' } }
const LINK = 'inline-flex h-7 shrink-0 items-center gap-1 rounded-md px-2 text-xs font-medium hover:bg-accent [&_svg]:size-3'
// 去管理平台（二期第 18 段 PR-I，方案 §1.7）：能确认的人「去管理平台处理」，巡查员「在管理平台查看」；没有任何有效授权的人不出（同用户菜单的「管理平台」）
const canAdmin = computed(() => (user.value?.scopes || []).length > 0)
const hhmmss = (iso) => (iso ? iso.slice(11, 19) : '')
const el = ref(null)
let chart = null, ro = null
watch(() => props.detail, () => nextTick(draw))
watch(theme, () => nextTick(() => { disposeChart(); draw() }))
onMounted(() => nextTick(draw))
onBeforeUnmount(disposeChart)

function disposeChart() { ro?.disconnect(); ro = null; chart?.dispose(); chart = null }
function draw() {
  const d = props.detail
  if (!el.value || !d?.series?.length) { chart?.clear(); return }
  // 详情区被 v-if 移除再出现时容器换了：重新绑定（Codex 16）
  if (!chart || chart.getDom() !== el.value) { disposeChart(); chart = echarts.init(el.value); ro = new ResizeObserver(() => chart?.resize()); ro.observe(el.value) }
  const s = d.series[0]
  const c = { ink2: cssVar('--ink-2'), muted: cssVar('--muted'), grid: cssVar('--gridline'), axis: cssVar('--axisline'), mono: cssVar('--font-mono'),
    crit: cssVar(d.severity === 'critical' ? '--st-crit' : d.severity === 'warning' ? '--st-warn' : '--st-info'),
    line: s.unit === 'MPa' ? cssVar('--q-pressure') : s.unit === 'kW' ? cssVar('--q-power') : cssVar('--series-1'), gap: cssVar('--track'),
    panel: cssVar('--panel'), border: cssVar('--line'), ink1: cssVar('--ink-1') }
  const t0 = Date.parse(d.started_at), t1 = d.ended_at ? Date.parse(d.ended_at) : d.window.end_ms
  const marks = [{ xAxis: t0, label: { formatter: `${hhmmss(d.started_at)} 开始`, color: c.crit } }]
  if (d.ended_at) marks.push({ xAxis: t1, lineStyle: { color: c.muted, type: 'dashed' } })
  const thr = d.rule === 'pressure_low' && d.threshold != null ? [{ yAxis: d.threshold, lineStyle: { color: c.crit, type: 'dashed' }, label: { formatter: `下限 ${d.threshold}`, position: 'insideStartTop', color: c.crit } }] : []
  chart.setOption({
    animation: false,
    grid: { left: 46, right: 14, top: 26, bottom: 26 },
    xAxis: { type: 'time', min: d.window.start_ms, max: d.window.end_ms, axisLine: { lineStyle: { color: c.axis } }, splitLine: { show: false },
      axisLabel: { color: c.muted, fontFamily: c.mono, fontSize: 11, hideOverlap: true, formatter: (v) => cst(v).slice(11, 16) } },
    yAxis: { type: 'value', scale: true, name: s.unit, nameTextStyle: { color: c.ink2, fontSize: 11, align: 'right' }, splitLine: { lineStyle: { color: c.grid } },
      axisLabel: { color: c.muted, fontFamily: c.mono, fontSize: 11 } },
    tooltip: { trigger: 'axis', backgroundColor: c.panel, borderColor: c.border, textStyle: { color: c.ink1, fontSize: 12 },
      formatter: (ps) => { const p = ps[0]; return `${cst(p.value[0]).slice(11, 19)}<br>${s.name} <b>${p.value[1] == null ? '无数据' : fmtNum(p.value[1], s.unit)}</b> ${s.unit}` } },
    series: [{ type: 'line', data: s.data.map((x) => [x[0], x[1]]), showSymbol: false, connectNulls: false, lineStyle: { width: 1.5, color: c.line }, itemStyle: { color: c.line },
      markArea: { silent: true, data: [[{ xAxis: t0, itemStyle: { color: c.crit, opacity: 0.08 } }, { xAxis: t1 }],
        ...s.gaps.map((g) => [{ xAxis: g[0], itemStyle: { color: c.gap, opacity: 0.7 }, name: '无数据', label: { color: c.muted, fontSize: 11, position: 'insideTop' } }, { xAxis: g[1] }])] },
      markLine: { silent: true, symbol: 'none', lineStyle: { color: c.crit, width: 1.2 }, label: { show: false }, data: [...marks, ...thr.map((x) => ({ ...x, label: { ...x.label, show: true } }))] } }],
  }, true)
}
</script>

<template>
  <div>
    <div class="mb-3 flex flex-wrap items-center gap-2.5">
            <span class="inline-flex items-center gap-1.5 text-[13px]"><component :is="(SEVI[detail.severity] || SEVI.info).icon" :class="cn('size-3.5', (SEVI[detail.severity] || SEVI.info).cls)" />{{ SEV[detail.severity] }}</span>
            <b class="text-[15px] font-semibold">{{ detail.title }}</b>
            <span :class="cn('inline-flex h-[22px] items-center gap-1.5 rounded-sm border px-2 text-xs font-medium', detail.active && 'border-destructive/30 text-destructive')">
              <span :class="cn('size-1.5 rounded-full', detail.active ? 'bg-destructive' : 'bg-muted-foreground')" />{{ conditionText(detail, '进行中') }}</span>
          </div>
          <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3.5 gap-y-1.5 text-[13px] [&_dd]:m-0 [&_dd]:min-w-0 [&_dt]:whitespace-nowrap [&_dt]:text-muted-foreground">
            <dt>站点</dt><dd>{{ detail.station_name }}</dd>
            <dt>规则</dt><dd>{{ detail.rule_name }}<span v-if="detail.subject" class="text-muted-foreground"> · {{ detail.subject }}</span></dd>
            <dt>条件</dt><dd>{{ detail.rule_text || '—' }}</dd>
            <dt>说明</dt><dd>{{ detail.desc }}</dd>
            <dt>{{ isEventAlarm(detail) ? '发生于' : '开始' }}</dt><dd class="tabular-nums">{{ cst(Date.parse(detail.started_at)) }}</dd>
            <template v-if="!isEventAlarm(detail)"><dt>{{ detail.active ? '已持续' : '恢复' }}</dt><dd class="tabular-nums">{{ detail.active ? fmtDur(detail.duration_s) : `${cst(Date.parse(detail.ended_at))}（持续 ${fmtDur(detail.duration_s)}）` }}</dd></template>
            <dt>确认</dt><dd>{{ detail.acked ? `${detail.acked_by || '（未记录确认人）'} · ${cst(Date.parse(detail.acked_at))}` : '未确认' }}</dd>
          </dl>
          <div class="mt-4 mb-1 flex flex-wrap items-baseline gap-x-2 gap-y-1"><b class="text-[13px] font-semibold">触发前后曲线</b>
            <span v-if="detail.series?.length" class="text-xs text-muted-foreground">{{ detail.series[0].device_name === '全站（各电表之和）' ? '' : detail.series[0].device_name + ' · ' }}{{ detail.series[0].name }} · 前 30 min 至恢复后 10 min · {{ detail.window.bucket_label }}</span>
            <router-link v-if="detail.points?.length" :class="cn(LINK, 'ml-auto -mr-2')" :to="{ path: '/history', query: { points: detail.points.join(','), range: '24h' } }">在历史曲线中打开<ChevronRight /></router-link></div>
          <p v-if="detail.series?.length" class="text-xs text-muted-foreground">红色竖线 = 告警开始{{ detail.ended_at ? '、灰色竖线 = 恢复' : '' }}，浅色底 = 告警持续时段，灰底 = 无数据</p>
          <div v-show="detail.series?.length" ref="el" class="h-[220px]" role="img" :aria-label="`${detail.title} 触发前后曲线`"></div>
          <p v-if="!detail.series?.length" class="text-xs text-muted-foreground">这条告警没有对应的测点曲线。</p>
          <div class="mt-3 flex flex-wrap items-center gap-2">
            <Button v-if="!detail.acked && detail.can_ack" size="sm" :disabled="busyAck" @click="emit('ack', detail.id)">确认告警</Button>
            <span v-else-if="!detail.can_ack" class="text-[13px] text-muted-foreground">巡查员不能确认告警</span>
            <Button v-if="canAdmin" variant="outline" size="sm" as-child><a :href="adminUrl(`/alarms/${detail.id}`)" target="_blank" rel="noopener" data-testid="alarm-admin-link">{{ detail.can_ack ? '去管理平台处理' : '在管理平台查看' }}<ExternalLink /></a></Button>
            <Button v-if="pageOk('realtime')" variant="outline" size="sm" as-child><router-link to="/realtime" data-testid="alarm-to-realtime">查看实时监控</router-link></Button>
          </div>
  </div>
</template>
