<script setup>
// 点选设备后的侧边栏（2D / 3D 共用）：实时值（每个值带 实测 / 估算 / 示意 徽标）、近 1 h 曲线、诊断、告警。
// 桌面：右侧浮层；手机（≤ 600px）：底部抽屉。
import { computed, ref, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, MarkLineComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { getSeries } from '../../api/client.js'
import { theme } from '../../theme.js'
import { fmt, hhmm, hms, cssVar } from '../../format.js'
import { view, KIND, TYPE_NAME, fmtVal, primaryValue } from '../../twin/state.js'
import KindBadge from './KindBadge.vue'

echarts.use([LineChart, GridComponent, TooltipComponent, MarkLineComponent, CanvasRenderer])

const props = defineProps({ dev: Object, d: Object, stationId: [Number, String] })
const emit = defineEmits(['close'])

const v = computed(() => view(props.d))
const SEV = { critical: '严重', warning: '警告', info: '提示' }
const QUAL = { GOOD: '', STALE: '超时', PENDING: '未接入', BAD: '质量差', UNCERTAIN: '不确定' }
const values = computed(() => props.d?.values || [])
const chartPoint = computed(() => {
  const p = primaryValue(props.dev, props.d)
  return p?.kind === 'measured' && p.point ? p : null
})
const specs = computed(() => {
  const x = props.dev || {}
  const out = []
  if (x.type === 'compressor') {
    if (x.rated_kw) out.push(['额定功率', `${x.rated_kw} kW · ${x.drive_name || ''}`])
    if (x.fad_m3min) out.push(['标定排气量', `${x.fad_m3min} m³/min`])
    if (x.load_mpa) out.push(['加载 / 卸载压力', `${x.load_mpa} / ${x.unload_mpa} MPa`])
    if (x.target_mpa) out.push(['恒压目标', `${x.target_mpa} MPa`])
  }
  if (x.type === 'tank') {
    if (x.volume_m3) out.push(['容积', x.volume_m3 >= 0.1 ? `${x.volume_m3} m³` : `${Math.round(x.volume_m3 * 1000)} L`])
    if (x.band) {
      out.push([`${x.band.load_label || '加载'} / ${x.band.unload_label || '卸载'}设定`, `${x.band.load_mpa} / ${x.band.unload_mpa} MPa`])
      out.push(['压力带 下限 / 上限', `${x.band.low_mpa} / ${x.band.high_mpa} MPa`])
      if (x.band.low_note) out.push(['说明', x.band.low_note])
    }
  }
  if (x.model) out.push(['型号', x.model])
  return out
})
const diag = computed(() => props.d?.diag)

// ---------- 近 1 h 曲线 ----------
const el = ref(null)
let chart = null, timer = null, gen = 0
const empty = ref(false)
async function load() {
  const p = chartPoint.value
  if (!p || !el.value) return
  const my = ++gen
  try {
    const r = await getSeries(p.point, 60, null, props.stationId)
    if (my !== gen || !el.value) return
    const data = (r.data || []).map(([t, val, q]) => [t, q && q !== 'GOOD' ? null : val])
    empty.value = !data.some((x) => x[1] != null)
    draw(data, p)
  } catch (e) { console.warn('[twin series]', e.message) }
}
function draw(data, p) {
  if (!chart) chart = echarts.init(el.value, null, { renderer: 'canvas' })
  const k = { ink1: cssVar('--ink-1'), ink2: cssVar('--ink-2'), muted: cssVar('--muted'), grid: cssVar('--gridline'), axis: cssVar('--axisline'), s1: cssVar('--series-1'), mono: cssVar('--font-mono'), surface: cssVar('--chart-surface') }
  const b = props.dev?.band
  const marks = p.unit?.startsWith('MPa') && b ? [
    { yAxis: b.load_mpa, name: b.load_label || '加载' }, { yAxis: b.unload_mpa, name: b.unload_label || '卸载' }] : []
  const vals = data.map((x) => x[1]).filter((x) => x != null)
  const lo = Math.min(...vals, ...marks.map((m) => m.yAxis)), hi = Math.max(...vals, ...marks.map((m) => m.yAxis))
  const pad = (hi - lo) * 0.1 || 0.01
  chart.setOption({
    animation: false, backgroundColor: 'transparent',
    grid: { left: 44, right: 12, top: 10, bottom: 22 },
    tooltip: { trigger: 'axis', backgroundColor: k.surface, borderColor: k.axis, textStyle: { color: k.ink1, fontFamily: k.mono, fontSize: 12 },
      formatter: (ps) => ps[0] ? `${hms(ps[0].value[0])}<br><b>${fmt(ps[0].value[1], p.unit === 'kW' ? 1 : 3)}</b> ${p.unit}` : '' },
    xAxis: { type: 'time', splitNumber: 3, axisLine: { lineStyle: { color: k.axis } }, axisTick: { show: false },
      axisLabel: { color: k.muted, fontSize: 12, fontFamily: k.mono, formatter: (t) => hhmm(t) }, splitLine: { show: false } },
    yAxis: { type: 'value', min: vals.length ? +(lo - pad).toFixed(3) : null, max: vals.length ? +(hi + pad).toFixed(3) : null, splitNumber: 3,
      axisLabel: { color: k.muted, fontSize: 12, fontFamily: k.mono, formatter: (x) => (p.unit === 'kW' ? x.toFixed(0) : x.toFixed(2)) },
      splitLine: { lineStyle: { color: k.grid } } },
    series: [{ type: 'line', data, showSymbol: false, connectNulls: false, lineStyle: { width: 1.5, color: k.s1 }, itemStyle: { color: k.s1 },
      step: props.dev?.type === 'compressor' ? false : false,
      markLine: marks.length ? { symbol: 'none', silent: true, label: { color: k.ink2, fontSize: 12, formatter: (m) => m.name, position: 'insideEndTop' },
        lineStyle: { color: k.s1, type: 'dashed', width: 1, opacity: 0.7 }, data: marks } : undefined }],
  }, true)
}
watch(() => [props.dev?.id, props.stationId], async () => { chart?.clear(); await nextTick(); load() })
watch(theme, () => setTimeout(load, 0))
let ro = null
onMounted(() => {
  load()
  timer = setInterval(load, 15000)
  ro = new ResizeObserver(() => chart?.resize())
  if (el.value) ro.observe(el.value)
})
onBeforeUnmount(() => { clearInterval(timer); gen++; ro?.disconnect(); chart?.dispose(); chart = null })
const onKey = (e) => { if (e.key === 'Escape') { e.stopPropagation(); emit('close') } }
</script>

<template>
  <aside class="tws" role="dialog" aria-modal="false" :aria-label="`${dev?.name} 详情`" @keydown="onKey">
    <div class="tws-grip" aria-hidden="true"></div>
    <header class="tws-head">
      <div>
        <div class="tws-name">{{ dev?.tag ? dev.tag + ' · ' : '' }}{{ dev?.name }}</div>
        <div class="tws-sub">{{ TYPE_NAME[dev?.type] || dev?.type }}{{ dev?.drive_name ? ' · ' + dev.drive_name : '' }}</div>
      </div>
      <button type="button" class="tws-close" aria-label="关闭详情" @click="emit('close')">✕</button>
    </header>

    <div class="tws-body">
      <div v-if="v.label" class="tws-state" :class="`tws-st-${v.cls}`">
        <span class="tws-dot" :class="`tws-ic-${v.icon}`" aria-hidden="true"></span><b>{{ v.label }}</b>
        <small v-if="d?.basis">{{ d.basis }}</small>
      </div>

      <section v-if="d?.alarms?.length" class="tws-sec">
        <h3>告警</h3>
        <ul class="tws-alarms">
          <li v-for="a in d.alarms" :key="a.id" :class="`tws-sev-${a.severity}`">
            <span class="tws-sev">{{ SEV[a.severity] || a.severity }}</span>
            <div><div>{{ a.title }}</div><small>{{ a.desc }}<template v-if="a.time"> · {{ hhmm(a.time) }} 起</template>{{ a.acked ? ' · 已确认' : '' }}</small></div>
          </li>
        </ul>
      </section>

      <section class="tws-sec">
        <h3>实时值</h3>
        <p v-if="!dev?.has_points && dev?.type !== 'workshop'" class="tws-nopt">无测点：一期没有{{ dev?.type === 'dryer' ? '露点 / 压差' : dev?.type === 'filter' ? '压差' : dev?.type === 'controller' ? '联控通讯' : '' }}测点，图上静态显示，不代表实际运行状态。</p>
        <table v-else-if="values.length" class="tws-vals">
          <tr v-for="x in values" :key="x.key">
            <th>{{ x.label }}</th>
            <td class="num">{{ fmtVal(x) }}<span class="tws-u">{{ x.unit || '' }}</span>
              <div v-if="x.range" class="tws-range">区间 {{ x.range[0] }}–{{ x.range[1] }}</div>
              <div v-if="x.quality && QUAL[x.quality]" class="tws-q">{{ QUAL[x.quality] }}</div>
            </td>
            <td><KindBadge :kind="x.kind" :title="x.basis || KIND[x.kind]?.long" /></td>
          </tr>
        </table>
        <p v-else class="tws-nopt">没有数据</p>
        <p v-for="x in values.filter((y) => y.basis)" :key="'b' + x.key" class="tws-basis">{{ x.label }}：{{ x.basis }}</p>
      </section>

      <section v-if="chartPoint" class="tws-sec">
        <h3>近 1 h · {{ chartPoint.label }}<KindBadge kind="measured" /></h3>
        <div class="tws-chart-wrap"><div ref="el" class="tws-chart"></div><div v-if="empty" class="tws-empty">暂无数据</div></div>
      </section>

      <section v-if="diag" class="tws-sec">
        <h3>诊断（近 1 h）</h3>
        <table class="tws-vals">
          <tr><th>加载率</th><td class="num">{{ fmt(diag.load_rate_pct, 0) }}<span class="tws-u">%</span></td><td><KindBadge kind="estimated" title="按功率阈值判定的加载 / 卸载时长" /></td></tr>
          <tr><th>加卸载次数</th><td class="num">{{ fmt(diag.cycles_per_h, 0) }}<span class="tws-u">次/h</span></td><td><KindBadge kind="estimated" /></td></tr>
          <tr><th>电量</th><td class="num">{{ fmt(diag.kwh, 1) }}<span class="tws-u">kWh</span></td><td><KindBadge kind="measured" /></td></tr>
          <tr><th>其中卸载电量</th><td class="num">{{ fmt(diag.unload_kwh, 1) }}<span class="tws-u">kWh</span></td><td><KindBadge kind="estimated" /></td></tr>
          <tr><th>比功率</th><td class="num">{{ diag.sp == null ? '不可估' : fmt(diag.sp, 2) }}<span v-if="diag.sp != null" class="tws-u">kW/(m³/min)</span></td><td><KindBadge kind="estimated" :title="diag.sp_note || '无流量计：V = 标定 FAD × 加载时长'" /></td></tr>
        </table>
        <p class="tws-basis">数据覆盖率 {{ fmt(diag.coverage_pct, 0) }}%</p>
      </section>

      <section v-if="specs.length" class="tws-sec">
        <h3>参数</h3>
        <table class="tws-vals tws-specs"><tr v-for="s in specs" :key="s[0]"><th>{{ s[0] }}</th><td colspan="2">{{ s[1] }}</td></tr></table>
      </section>
    </div>
  </aside>
</template>

<style>
.tws{display:flex;flex-direction:column;width:360px;max-width:100%;max-height:100%;background:var(--panel);border:1px solid var(--line);box-shadow:0 12px 32px rgba(0,0,0,.22);color:var(--ink-1);font-size:13px;z-index:40}
[data-theme="light"] .tws{border-radius:10px}
[data-theme="dark"] .tws{border-radius:2px}
.tws-grip{display:none}
.tws-head{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;padding:12px 8px 10px 16px;border-bottom:1px solid var(--line)}
.tws-name{font-weight:600;font-size:14px}
.tws-sub{color:var(--muted);font-size:12px;margin-top:2px}
.tws-close{width:40px;height:40px;display:inline-flex;align-items:center;justify-content:center;color:var(--ink-2);font-size:14px;flex-shrink:0;border-radius:4px}
.tws-close:hover{background:var(--track);color:var(--ink-1)}
.tws-body{overflow:auto;padding:12px 16px 16px;display:flex;flex-direction:column;gap:14px;min-height:0}
.tws-state{display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px}
.tws-state small{flex-basis:100%;color:var(--muted);font-size:12px;line-height:1.5}
.tws-dot{width:10px;height:10px;display:inline-block;flex-shrink:0;border-radius:50%;background:currentColor}
.tws-ic-ring{background:none;border:2px solid currentColor}
.tws-ic-square{border-radius:1px}
.tws-ic-unlink,.tws-ic-question{background:none;border:1.5px dashed currentColor}
.tws-st-good{color:var(--st-good)}.tws-st-warn{color:var(--st-warn)}.tws-st-crit{color:var(--st-crit)}
.tws-st-off,.tws-st-unknown,.tws-st-none{color:var(--st-off)}.tws-st-info{color:var(--series-1)}
.tws-state b{color:var(--ink-1);font-weight:600}
.tws-sec h3{display:flex;align-items:center;gap:6px;font-size:12px;font-weight:600;color:var(--ink-2);letter-spacing:.06em;margin-bottom:6px}
.tws-vals{width:100%;border-collapse:collapse}
.tws-vals th{text-align:left;font-weight:400;color:var(--ink-2);padding:6px 8px 6px 0;vertical-align:top;font-size:13px}
.tws-vals td{padding:6px 0;text-align:right;vertical-align:top;white-space:nowrap}
.tws-vals td:last-child{width:1%;padding-left:8px}
.tws-specs td{text-align:left;white-space:normal;color:var(--ink-1)}
.tws-u{color:var(--muted);font-size:12px;margin-left:4px}
.tws-range,.tws-q{font-size:12px;color:var(--muted)}
.tws-q{color:var(--st-warn)}
.tws-vals tr+tr th,.tws-vals tr+tr td{border-top:1px solid var(--line)}
.tws-basis,.tws-nopt{font-size:12px;color:var(--muted);line-height:1.55}
.tws-nopt{font-style:italic}
.tws-chart-wrap{position:relative}
.tws-chart{height:150px}
.tws-empty{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;color:var(--muted);font-size:12px}
.tws-alarms{display:flex;flex-direction:column;gap:8px}
.tws-alarms li{display:flex;gap:8px;padding:8px 10px;border-left:3px solid var(--st-off);background:var(--track);font-size:13px}
.tws-alarms small{color:var(--muted);font-size:12px}
.tws-sev{font-size:12px;font-weight:600;white-space:nowrap}
.tws-sev-critical{border-left-color:var(--st-crit)!important}.tws-sev-critical .tws-sev{color:var(--st-crit)}
.tws-sev-warning{border-left-color:var(--st-warn)!important}
.tws-sev-info{border-left-color:var(--series-1)!important}
/* 手机：底部抽屉 */
@media (max-width:600px){
  .tws{position:fixed;left:0;right:0;bottom:0;width:auto;max-height:72vh;border-radius:14px 14px 0 0!important;border-bottom:0;box-shadow:0 -10px 30px rgba(0,0,0,.3);padding-bottom:env(safe-area-inset-bottom)}
  .tws-grip{display:block;width:40px;height:4px;border-radius:2px;background:var(--axisline);margin:8px auto 0}
  .tws-head{padding-top:6px}
}
@media (max-height:500px) and (orientation:landscape){
  .tws{position:fixed;top:0;right:0;bottom:0;left:auto;width:min(360px,50vw);max-height:none;border-radius:0!important}
  .tws-grip{display:none}
}
</style>
