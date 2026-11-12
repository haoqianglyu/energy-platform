<script setup>
// 展示模式：全屏 3D 孪生（隐藏导航 / 表格），只留站名、时间、少量关键 KPI、图例、退出。
// - 自动巡航：镜头缓慢环绕；有「警告 / 严重」告警时飞到告警设备，告警消失后回到巡航（提示级只高亮）
// - Esc 或「退出」回数据模式；#/display?station=<id> 可直接打开（展厅大屏）
// - 窄屏（< 760 宽或 < 500 高，含手机横屏）/ 无 WebGL：全屏 2D 工艺图
import { ref, computed, watch, onMounted, onBeforeUnmount, defineAsyncComponent } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useTwin, webglAvailable } from '../twin/useTwin.js'
import { stations, stationId, selectStation, now } from '../store.js'
import { theme } from '../theme.js'
import { ymdhms } from '../format.js'
import { fmtVal } from '../twin/state.js'
import TwinProcess2D from '../components/twin/TwinProcess2D.vue'
import TwinSidebar from '../components/twin/TwinSidebar.vue'
import TwinLegend from '../components/twin/TwinLegend.vue'
import KindBadge from '../components/twin/KindBadge.vue'
import SiteSelector from '../components/SiteSelector.vue'
import ThemeToggle from '../components/ThemeToggle.vue'

const Twin3D = defineAsyncComponent(() => import('../components/twin/Twin3D.vue')) // three.js 单独分包，只在 3D 时加载
const route = useRoute()
const router = useRouter()
const { layout, live } = useTwin()
const sel = ref(null)
const gl = webglAvailable()
const vw = ref(window.innerWidth), vh = ref(window.innerHeight)
const onResize = () => { vw.value = window.innerWidth; vh.value = window.innerHeight }
const narrow = computed(() => vw.value < 760 || vh.value < 500)
const glFailed = ref(false)
const use3D = computed(() => gl && !narrow.value && !glFailed.value && route.query.view !== '2d')
const selDev = computed(() => layout.value?.devices.find((d) => d.id === sel.value))
const station = computed(() => (stations.value?.stations || []).find((s) => s.id === stationId.value))

// URL ?station= → 选站（站点列表加载后，且在管辖范围内）；之后切站同步回 URL
watch([stations, () => route.query.station], ([list, q]) => {
  const id = Number(q)
  if (list && id && id !== stationId.value && list.stations.some((s) => s.id === id)) selectStation(id)
}, { immediate: true })
watch(stationId, (id) => { if (id != null && String(id) !== String(route.query.station)) router.replace({ query: { ...route.query, station: id } }); sel.value = null })

const tank = computed(() => {
  const t = layout.value?.devices.find((d) => d.type === 'tank' && d.has_points)
  return t ? live.value?.devices?.[t.id]?.values?.find((v) => v.key === 'p') : null
})
const hdr = computed(() => {
  const t = layout.value?.devices.find((d) => d.type === 'header' && d.has_points)
  return t ? live.value?.devices?.[t.id]?.values?.find((v) => v.key === 'p') : null
})
const kpis = computed(() => {
  const s = live.value?.summary
  if (!s) return []
  return [
    { k: '总功率', v: fmtVal(s.total_kw, 1), u: 'kW', kind: 'measured' },
    { k: '储气罐压力', v: fmtVal(tank.value), u: 'MPa', kind: 'measured' },
    { k: '总管压力', v: fmtVal(hdr.value), u: 'MPa', kind: 'measured' },
    { k: '供气量', v: s.supply_est?.value == null ? '不可估' : fmtVal(s.supply_est, 1), u: s.supply_est?.value == null ? '' : 'm³/min', kind: 'estimated' },
    { k: '运行', v: `${s.running}/${s.compressors}`, u: '台' },
    { k: '告警', v: String(s.alarms_active), u: '条', alert: s.alarms_active > 0 },
  ]
})
const pick = (id) => { sel.value = id && sel.value !== id ? id : null }
const exit = () => router.push('/')
const onKey = (e) => { if (e.key === 'Escape') { if (sel.value) sel.value = null; else exit() } }
onMounted(() => { window.addEventListener('keydown', onKey); window.addEventListener('resize', onResize) })
onBeforeUnmount(() => { window.removeEventListener('keydown', onKey); window.removeEventListener('resize', onResize) })
</script>

<template>
  <div class="dsp" :class="{ 'dsp-2d': !use3D }">
    <div class="dsp-stage">
      <Twin3D v-if="use3D && layout" :layout="layout" :live="live" :selected="sel" :theme="theme" cruise @select="pick" @error="glFailed = true" />
      <div v-else-if="layout" class="dsp-2dwrap">
        <TwinProcess2D :layout="layout" :live="live" :selected="sel" :orient="vw < 640 ? 'v' : 'h'" :fit="vw >= 640 && vh >= 500" :min-scale="vh < 500 ? 1 : 0" @select="pick" />
      </div>
    </div>

    <header class="dsp-top">
      <div class="dsp-title">
        <div class="dsp-name">{{ station?.name || layout?.station_name || '' }}</div>
        <div class="dsp-path">{{ station?.path?.slice(0, -1).join(' · ') }}<template v-if="live?.status === 'pending'"> · 等待接入</template></div>
      </div>
      <div class="dsp-clock num">{{ ymdhms(now) }}</div>
      <div class="dsp-actions">
        <SiteSelector class="dsp-site" />
        <ThemeToggle />
        <button type="button" class="dsp-exit" title="退出展示模式（Esc）" @click="exit">退出</button>
      </div>
    </header>

    <section class="dsp-kpis" aria-label="关键指标">
      <div v-for="x in kpis" :key="x.k" class="dsp-kpi" :class="{ 'dsp-alert': x.alert }">
        <small>{{ x.k }}<KindBadge v-if="x.kind" :kind="x.kind" /></small>
        <div><span class="num">{{ x.v }}</span><span class="dsp-u">{{ x.u }}</span></div>
      </div>
    </section>

    <TwinLegend class="dsp-legend" :compact="narrow" />
    <div v-if="use3D" class="dsp-hint">自动巡航 · 拖动查看（20 s 后恢复）· 点设备看详情 · Esc 退出</div>
    <TwinSidebar v-if="selDev" class="dsp-side" :dev="selDev" :d="live?.devices?.[sel]" :station-id="stationId" @close="sel = null" />
  </div>
</template>

<style>
.dsp{position:fixed;inset:0;background:var(--page);color:var(--ink-1);overflow:hidden}
[data-theme="dark"] .dsp{background:#0b0f13}
[data-theme="light"] .dsp{background:#eef0f2}
.dsp-stage{position:absolute;inset:0}
.dsp-2dwrap{position:absolute;inset:150px 16px 96px;display:flex;align-items:center;justify-content:center}
.dsp-2dwrap .tw2d-wrap{height:100%}
.dsp-top{position:absolute;top:0;left:0;right:0;display:flex;align-items:center;gap:16px;padding:14px 18px;pointer-events:none}
.dsp-top>*{pointer-events:auto}
.dsp-name{font-size:20px;font-weight:600;letter-spacing:.04em}
.dsp-path{font-size:12px;color:var(--ink-2);margin-top:2px}
.dsp-clock{margin-left:auto;font-size:14px;color:var(--ink-2)}
.dsp-actions{display:flex;align-items:center;gap:10px}
.dsp-actions .site{padding-left:0;border-left:0}
.dsp-site .site-btn{min-height:40px;padding:0 10px;border:1px solid var(--line);background:color-mix(in srgb,var(--panel) 85%,transparent);border-radius:6px}
.dsp-actions .theme-btn{height:40px;background:color-mix(in srgb,var(--panel) 85%,transparent)}
.dsp-exit{height:40px;padding:0 16px;border:1px solid var(--axisline);background:var(--panel);font-size:13px;font-weight:500;border-radius:6px}
.dsp-exit:hover{border-color:var(--ink-2)}
.dsp-kpis{position:absolute;top:76px;left:18px;display:flex;gap:10px;flex-wrap:wrap;pointer-events:none;max-width:calc(100% - 36px)}
.dsp-kpi{background:color-mix(in srgb,var(--panel) 86%,transparent);border:1px solid var(--line);padding:8px 12px;min-width:118px;backdrop-filter:blur(6px)}
[data-theme="light"] .dsp-kpi{border-radius:8px}
.dsp-kpi small{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--ink-2)}
.dsp-kpi .num{font-size:22px;font-weight:500}
.dsp-u{font-size:12px;color:var(--muted);margin-left:4px}
.dsp-alert{border-color:var(--st-warn)}
.dsp-alert .num{color:var(--st-warn)}
.dsp-legend{position:absolute;left:18px;bottom:16px;background:color-mix(in srgb,var(--panel) 86%,transparent);border:1px solid var(--line);padding:10px 12px;backdrop-filter:blur(6px);max-width:calc(100% - 36px)}
[data-theme="light"] .dsp-legend{border-radius:8px}
.dsp-hint{position:absolute;right:18px;bottom:16px;font-size:12px;color:var(--muted)}
.dsp-side{position:absolute;top:76px;right:18px;bottom:16px;height:auto;max-height:calc(100% - 92px)}
/* 窄屏 / 手机：全屏 2D */
@media (max-width:759px),(max-height:499px){
  .dsp{overflow:auto;position:fixed}
  .dsp-top{position:sticky;padding:10px 12px;gap:8px;flex-wrap:wrap;background:var(--page)}
  .dsp-name{font-size:16px}
  .dsp-clock{display:none}
  .dsp-actions{margin-left:auto}
  .dsp-actions .theme-label{display:none}
  .dsp-kpis{position:static;padding:0 12px;gap:6px;max-width:none}
  .dsp-kpi{min-width:0;flex:1 1 30%;padding:6px 8px}
  .dsp-kpi .num{font-size:17px}
  .dsp-stage{position:static}
  .dsp-2dwrap{position:static;padding:10px 12px;display:block}
  .dsp-legend{position:static;margin:0 12px 16px;max-width:none}
}
@media (max-width:600px){.dsp-site{display:none}}
@media (max-height:499px) and (orientation:landscape){
  .dsp-kpi{flex:1 1 14%}
  .dsp-2dwrap{padding:6px 12px}
}
</style>
