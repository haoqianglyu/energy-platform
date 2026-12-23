<script setup>
// 展示模式（展厅大屏）：全屏 3D 孪生。按 fable-review-impl-v1 第 7 条：
// - 默认并锁定深色（不改用户的主题偏好，退出后恢复）
// - 顶部只留 4 个大号指标：总功率、管网压力、运行台数、年可省电费区间（估算；SHOW_MONEY 关闭时换成进行中告警）；启停式小机（实验台）换成
//   今日用电、启停次数、平均充气时间、运行率（站点配置 views.display.kpis = start_stop）
// - 站点 / 视图 / 退出收进右上角的角落菜单（悬停或聚焦才完整显示）；Esc 退出
// - 自动巡航按「全景 → 空压机组 → 储气罐压力带 → 告警点」分镜停留，每镜底部一行字幕
// - 模拟站：常驻「模拟数据」水印
// - 窄屏（< 760 宽或 < 500 高，含手机横屏）/ 无 WebGL / 3D 出错：全屏 2D 工艺图（横屏按 viewBox 等比缩放到全宽）
// 展示模式没有页头和总览：暂停全局 overview 轮询，只留孪生 live（codex-review-v1 第 9 条）
import { SHOW_MONEY } from '../config.js'
import { ref, computed, watch, onMounted, onBeforeUnmount, defineAsyncComponent, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useTwin, webglAvailable } from '../twin/useTwin.js'
import { stations, stationId, selectStation, now, pauseOverview, resumeOverview, products } from '../store.js'
import { forceTheme } from '../theme.js'
import { ymdhms, fmt } from '../format.js'
import { fmtVal, waterLegend } from '../twin/state.js'
import TwinProcess2D from '../components/twin/TwinProcess2D.vue'
import TwinSidebar from '../components/twin/TwinSidebar.vue'
import TwinLegend from '../components/twin/TwinLegend.vue'
import OutageBar from '../components/twin/OutageBar.vue'
import KindBadge from '../components/twin/KindBadge.vue'
import SiteSelector from '../components/SiteSelector.vue'
import { adminUrl } from '../admin/links.js'

// three.js 单独分包，只在 3D 时加载；分包加载失败（网络、发版后旧分包已删）时组件发不出 error，在这里接住退回 2D
const Twin3D = defineAsyncComponent({
  loader: () => import('../components/twin/Twin3D.vue'),
  onError(e, retry, fail) { console.warn('[twin3d] 3D 分包加载失败', e?.message || e); glFailed.value = true; fail() },
})
const route = useRoute()
const router = useRouter()
// 孪生属于设备运维（P1-12）：项目没开通就不调 /twin/*，舞台上给一句说明（角落菜单仍可切项目、退出）
const ops = computed(() => products.value.includes('ops'))
const { layout, live, held, outage, error, retry } = useTwin(2000, { enabled: ops })
const sel = ref(null)
const gl = webglAvailable()
const vw = ref(window.innerWidth), vh = ref(window.innerHeight)
const onResize = () => { vw.value = window.innerWidth; vh.value = window.innerHeight }
const narrow = computed(() => vw.value < 760 || vh.value < 500)
const landscape = computed(() => vh.value < 500 && vw.value > vh.value)
const glFailed = ref(false)
const use3D = computed(() => gl && !narrow.value && !glFailed.value && route.query.view !== '2d')
const selDev = computed(() => layout.value?.devices.find((d) => d.id === sel.value))
const station = computed(() => (stations.value?.stations || []).find((s) => s.id === stationId.value))
const caption = ref('')
const menuOpen = ref(false)
const editUrl = computed(() => (layout.value?.can_edit ? adminUrl(`/projects/${layout.value.station_id}?tab=twin`) : null))   // 同总览卡片

watch([stations, () => route.query.station], ([list, q]) => {
  const id = Number(q)
  if (list && id && id !== stationId.value && list.stations.some((s) => s.id === id)) selectStation(id)
}, { immediate: true })
watch(stationId, (id) => { if (id != null && String(id) !== String(route.query.station)) router.replace({ query: { ...route.query, station: id } }); sel.value = null })

const hdr = computed(() => {
  const t = layout.value?.devices.find((d) => d.type === 'header' && d.points?.p && d.points.p.status !== 'missing')
  const v = t ? live.value?.devices?.[t.id]?.values?.find((v) => v.key === 'p') : null
  return v && v.quality !== 'PENDING' ? v : null   // 图上没绑总管压力（默认图写着本站没有的标准测点也算没绑）、或还没接入：这一格不出，不留横杠
})
// 启停式小机（实验台 0.6 kW）：「年可省电费」没有意义，改成今日用电 / 启停次数 / 平均充气时间 / 运行率（大站不变）
const ssKpis = (s) => {
  const x = s.start_stop || {}
  const win = x.window_s ? `近 ${Math.round(x.window_s / 3600) || 1} h` : '近 1 h'
  const num = (v, dp) => (v == null ? '—' : fmt(v, dp))
  return [
    { k: '今日用电', v: num(x.energy_today_kwh, x.energy_today_kwh != null && x.energy_today_kwh < 10 ? 2 : 1), u: 'kWh', kind: 'measured', q: 'power', note: '电表电能读数差（含 24 V 电源常驻负载）' },
    { k: '启停次数', v: num(x.starts, 0), u: `次 · ${win}`, note: x.starts_per_h == null ? '' : `折合 ${fmt(x.starts_per_h, 1)} 次 / h` },
    { k: '平均充气时间', v: num(x.avg_fill_s, 0), u: 's', note: x.fills ? `启机 → 停机压力，完整运行段 ${x.fills} 个` : '启机 → 停机压力（完整运行段）' },
    { k: '运行率', v: num(x.run_pct, 1), u: `% · ${win}`, note: x.coverage_pct == null ? '' : `数据覆盖 ${fmt(x.coverage_pct, 0)}%` },
  ]
}
const kpis = computed(() => {
  const s = live.value?.summary
  if (!s) return []
  if (layout.value?.display?.kpis === 'start_stop') return ssKpis(s)
  if (live.value?.scene) return live.value.scene.kpis.slice(0, 4).map((x) => ({ k: x.label, v: x.value ?? '—', u: x.unit, note: x.grade ? `${x.grade.name} · ${x.sub}` : x.sub }))
  const tk = s.total_kw
  const partial = tk && tk.value == null && tk.subtotal != null
  const w = s.waste
  const weak = w && (w.sample_days == null || w.sample_days < 7)
  return [
    { k: '总功率', v: partial ? fmt(tk.subtotal, 1) : fmtVal(tk, 1), u: 'kW', kind: 'measured', q: 'power',
      note: partial ? `小计：${tk.covered[0]}/${tk.covered[1]} 台有数据` : '' },
    hdr.value && { k: '管网压力', v: hdr.value.value == null ? '断数' : fmtVal(hdr.value), u: hdr.value.value == null ? '' : 'MPa', kind: 'measured', q: 'pressure' },
    { k: '运行台数', v: s.running == null ? '—' : String(s.running), u: `/ ${s.compressors} 台` },
    // 金额（年可省电费）按 config.js:SHOW_MONEY 开关；现阶段关闭，换成进行中告警（11-12 用户决定，避免演示时被追问口径）
    SHOW_MONEY
      ? { k: '年可省电费', v: w?.cny_wan ? `${fmt(w.cny_wan[0], 1)}–${fmt(w.cny_wan[1], 1)}` : '—', u: '万元', kind: 'estimated', weak,
          note: weak ? `样本不足，仅示意 · 已有 ${w.sample_days >= 1 ? w.sample_days.toFixed(1) + ' 天' : (w.sample_days * 24).toFixed(1) + ' h'}数据（不足 7 天）` : '空载 + 泄漏 + 压力带过宽' }
      : { k: '进行中告警', v: s.alarms_active == null ? '—' : String(s.alarms_active), u: '条', note: s.alarms_unacked ? `未确认 ${s.alarms_unacked}` : '' },
  ].filter(Boolean)
})
const alarmText = computed(() => {
  const s = live.value?.summary
  return s ? `告警 进行中 ${s.alarms_active} · 未确认 ${s.alarms_unacked}` : ''
})

// 3D 取景要扣掉的遮挡区域：顶部指标条、底部字幕 / 图例、打开时的侧边栏
const topEl = ref(null)
const topH = ref(160)
const insets = computed(() => ({ top: topH.value, bottom: 84, left: 0, right: selDev.value ? 410 : 0 }))
let ro = null

const pick = (id) => { sel.value = id && sel.value !== id ? id : null }
const exit = () => router.push('/')
const onKey = (e) => { if (e.key === 'Escape') { if (sel.value) sel.value = null; else if (menuOpen.value) menuOpen.value = false; else exit() } }
const switchView = () => router.replace({ query: { ...route.query, view: use3D.value ? '2d' : undefined } })
onMounted(async () => {
  forceTheme('dark')
  pauseOverview()
  window.addEventListener('keydown', onKey)
  window.addEventListener('resize', onResize)
  await nextTick()
  ro = new ResizeObserver(() => { if (topEl.value) topH.value = Math.ceil(topEl.value.getBoundingClientRect().bottom) + 8 })
  if (topEl.value) ro.observe(topEl.value)
})
onBeforeUnmount(() => {
  forceTheme(null)
  resumeOverview()
  ro?.disconnect()
  window.removeEventListener('keydown', onKey)
  window.removeEventListener('resize', onResize)
})
</script>

<template>
  <div class="dsp ui-scope" :class="{ 'dsp-2d': !use3D, 'dsp-land': landscape }" :style="{ '--dsp-side-top': topH + 'px' }">
    <div class="dsp-stage">
      <Twin3D v-if="use3D && layout" :layout="layout" :live="live" :selected="sel" theme="dark" cruise :insets="insets"
              @select="pick" @error="glFailed = true" @shot="(s) => (caption = s?.caption || '')" />
      <div v-else-if="layout" class="dsp-2dwrap">
        <TwinProcess2D :layout="layout" :live="held" :selected="sel" :orient="vw < 640 && !landscape ? 'v' : 'h'" :fit="!narrow || landscape" @select="pick" />
      </div>
      <div v-else-if="!ops" class="dsp-err awaiting" role="status" data-testid="display-no-ops">该项目未开通设备运维模块，展示模式的工艺图和孪生不可用。可在右上角菜单切换项目。</div>
      <div v-else-if="error" class="dsp-err awaiting" role="alert">孪生加载失败（{{ error }}），自动重试中 <button type="button" @click="retry">立即重试</button></div>
    </div>
    <div v-if="layout?.simulated" class="sim-wm" aria-hidden="true"><span>模拟数据</span></div>

    <header ref="topEl" class="dsp-top">
      <div class="dsp-title">
        <div class="dsp-name">{{ station?.name || layout?.station_name || '' }}</div>
        <div class="dsp-path">{{ station?.path?.slice(0, -1).join(' · ') }}<template v-if="live?.status === 'pending'"> · 等待接入</template></div>
        <span v-if="layout?.simulated" class="sim-mark dsp-sim" title="本站数据来自模拟器（经真实采集链路上报），不是现场实测"><i></i>模拟数据 · 非现场实测</span>
      </div>
      <section class="dsp-kpis" aria-label="关键指标">
        <div v-for="x in kpis" :key="x.k" class="dsp-kpi" :class="{ 'dsp-weak': x.weak }">
          <small><i v-if="x.q" class="tb-sw" :style="{ background: `var(--q-${x.q})` }"></i>{{ x.k }}<KindBadge v-if="x.kind" :kind="x.kind" /></small>
          <div><span class="num">{{ x.v }}</span><span class="dsp-u">{{ x.u }}</span></div>
          <em v-if="x.note">{{ x.note }}</em>
        </div>
      </section>
    </header>

    <OutageBar v-if="outage" class="dsp-banner" :outage="outage" :cleared="use3D" @retry="retry" />

    <!-- 角落菜单：悬停 / 聚焦才完整显示 -->
    <nav class="dsp-menu" :class="{ open: menuOpen }" aria-label="展示模式菜单" @mouseleave="menuOpen = false">
      <button type="button" class="dsp-menu-btn" :aria-expanded="menuOpen" aria-label="菜单" @click="menuOpen = !menuOpen" @mouseenter="menuOpen = true"><span></span><span></span><span></span></button>
      <div class="dsp-menu-pop">
        <div class="dsp-clock num">{{ ymdhms(now) }}</div>
        <div class="dsp-alarms">{{ alarmText }}</div>
        <SiteSelector class="dsp-site" />
        <button v-if="gl && !narrow" type="button" class="dsp-mbtn" @click="switchView">{{ use3D ? '切换到 2D 工艺图' : '切换到 3D' }}</button>
        <a v-if="editUrl" :href="editUrl" target="_blank" rel="noopener" class="dsp-mbtn dsp-edit" data-testid="twin-edit-link">编辑孪生图 ↗</a>
        <button type="button" class="dsp-mbtn dsp-exit" @click="exit">退出展示模式（Esc）</button>
      </div>
    </nav>

    <div v-if="use3D && caption && !selDev" class="dsp-caption" aria-live="polite">{{ caption }}</div>
    <TwinLegend v-if="ops && (!use3D || !caption || selDev)" class="dsp-legend" compact :water="waterLegend(layout)" :layout="layout" :live="use3D ? live : held" :is3d="use3D" />
    <div v-if="glFailed" class="dsp-note" data-testid="dsp-3d-failed">3D 不可用（分包没加载出来、WebGL 出错或上下文丢失），已切换为 2D 工艺图</div>
    <TwinSidebar v-if="selDev" class="dsp-side" :dev="selDev" :d="live?.devices?.[sel]" :station-id="stationId" @close="sel = null" />
  </div>
</template>

<style>
.dsp{position:fixed;inset:0;background:var(--ui-background);color:var(--ui-foreground);overflow:hidden;font-family:var(--ui-font-sans)}
.dsp .num{font-variant-numeric:tabular-nums}   /* 第 12 段：配色 / 字体对齐 --ui-*，版式与字号层级不动 */
.dsp-stage{position:absolute;inset:0}
.dsp-2dwrap{position:absolute;inset:var(--dsp-side-top,170px) 24px 70px;display:flex;align-items:center;justify-content:center}
.dsp-2dwrap .tw2d-wrap{height:100%}
.dsp-err{position:absolute;inset:0;flex-wrap:wrap;padding:0 24px;text-align:center}
.dsp-err button{padding:4px 12px;border:1px solid var(--ui-border);border-radius:4px}
.dsp-top{position:absolute;top:0;left:0;right:72px;display:flex;align-items:flex-start;gap:28px;padding:18px 24px;pointer-events:none;z-index:6}
.dsp-top>*{pointer-events:auto}
.dsp-title{flex-shrink:0;min-width:200px}
.dsp-name{font-size:22px;font-weight:600;letter-spacing:.04em}
.dsp-path{font-size:13px;color:var(--ui-muted-foreground);margin-top:3px}
.dsp-sim{position:static;margin-top:10px}
.dsp-kpis{display:flex;gap:14px;flex:1;min-width:0;pointer-events:none}   /* 4 卡铺满标题和菜单之间（Fable 11） */
.dsp-kpi{flex:1 1 0;min-width:0;background:color-mix(in srgb,var(--ui-card) 88%,transparent);border:1px solid var(--ui-border);border-radius:var(--ui-radius);padding:10px 18px 12px;backdrop-filter:blur(6px)}
.dsp-kpi small{display:flex;align-items:center;gap:8px;font-size:14px;color:var(--ui-muted-foreground)}
.dsp-kpi .num{font-size:48px;font-weight:500;line-height:1.1;letter-spacing:-0.02em}
.dsp-u{font-size:16px;color:var(--ui-muted-foreground);margin-left:6px}
.dsp-kpi em{display:block;font-style:normal;font-size:12px;color:var(--ui-muted-foreground);margin-top:2px}
.dsp-weak .num{font-size:36px;color:var(--ui-muted-foreground)}
.dsp-weak em{color:var(--ui-foreground);border:1px dashed var(--ui-border);padding:1px 6px;border-radius:3px;display:inline-block;margin-top:4px}
.dsp-banner{position:absolute;left:24px;right:24px;top:calc(100% - 140px);z-index:8}
.dsp-menu{position:absolute;top:16px;right:16px;z-index:30}
.dsp-menu-btn{width:44px;height:44px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:4px;border:1px solid var(--ui-border);border-radius:6px;background:color-mix(in srgb,var(--ui-card) 70%,transparent);opacity:.4;transition:opacity .2s}
.dsp-menu-btn span{width:16px;height:1.5px;background:var(--ui-foreground)}
.dsp-menu:hover .dsp-menu-btn,.dsp-menu.open .dsp-menu-btn,.dsp-menu-btn:focus-visible{opacity:1}
.dsp-menu-pop{display:none;position:absolute;right:0;top:52px;width:300px;padding:12px;background:var(--ui-card);border:1px solid var(--ui-border);border-radius:8px;box-shadow:0 12px 32px rgba(0,0,0,.35);flex-direction:column;gap:10px}
.dsp-menu.open .dsp-menu-pop,.dsp-menu:focus-within .dsp-menu-pop{display:flex}
/* 站点按钮占满菜单宽：默认 max-width 240px 时分厂名被挤到只剩一个孤立的「·」 */
.dsp-site{width:100%}
.dsp-site .site-btn{width:100%;max-width:none}
.dsp-site .sp-btn-org{flex:1 1 0}
.dsp-clock{font-size:14px;color:var(--ui-foreground)}
.dsp-alarms{font-size:12px;color:var(--ui-muted-foreground)}
.dsp-menu .site{padding-left:0;border-left:0}
.dsp-menu .site-btn{min-height:40px;padding:0 10px;border:1px solid var(--ui-border);border-radius:6px;width:100%}
.dsp-mbtn{min-height:40px;padding:0 12px;border:1px solid var(--ui-border);border-radius:6px;text-align:left}
.dsp-edit{display:flex;align-items:center;color:inherit;text-decoration:none}
.dsp-mbtn:hover{border-color:var(--ui-muted-foreground)}
.dsp-caption{position:absolute;left:50%;bottom:22px;transform:translateX(-50%);max-width:min(1100px,calc(100% - 48px));padding:10px 20px;font-size:18px;line-height:1.4;color:var(--ui-foreground);background:color-mix(in srgb,var(--ui-card) 86%,transparent);border:1px solid var(--ui-border);border-radius:6px;backdrop-filter:blur(6px);text-align:center;z-index:6}
.dsp-legend{position:absolute;left:24px;bottom:18px;background:color-mix(in srgb,var(--ui-card) 86%,transparent);border:1px solid var(--ui-border);padding:8px 12px;border-radius:4px;backdrop-filter:blur(6px);max-width:calc(100% - 48px);z-index:6}
.dsp-note{position:absolute;right:24px;bottom:18px;font-size:12px;color:var(--ui-muted-foreground);z-index:6}
.dsp .sim-wm{z-index:2}
.dsp .sim-wm span{opacity:.028}
/* 桌面：侧边栏右侧浮层。手机 / 横屏的抽屉定位在 TwinSidebar 里（这里不再覆盖，codex-review-v1 第 11 条） */
@media (min-width:601px) and (min-height:501px){
  .dsp-side{position:absolute;top:var(--dsp-side-top,170px);right:18px;bottom:16px;height:auto;max-height:calc(100% - 186px);width:380px}
}
@media (max-width:1280px){
  .dsp-kpi{padding:8px 12px}
  .dsp-kpi .num{font-size:40px}
  .dsp-top{flex-direction:column;gap:10px}
  .dsp-kpis{align-self:stretch}
}
/* 1280 展示模式（组态孪生图-3D方案 §4，验收：1280×800 下工艺图高 ≥ 65%）
   ① 宽 1024–1280：标题和 4 个指标回到同一行，指标数字 40 → 36 px，标题最多两行 */
@media (min-width:1024px) and (max-width:1280px){
  .dsp-top{flex-direction:row;gap:16px;padding:14px 24px}
  .dsp-title{min-width:0;max-width:190px}
  .dsp-name{font-size:19px;line-height:1.3;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
  .dsp-kpis{align-self:auto;gap:10px}
  .dsp-kpi{padding:6px 12px 7px}
  .dsp-kpi .num{font-size:36px}
  .dsp-kpi em{margin-top:0}
}
/* ② 高 < 900：2D 信息卡换成一行的紧凑条「位号 + 两个主要读数」（点卡片仍开侧边栏看全部）；③ 图例压成一行，只留状态和管道，读数类型说明在侧边栏 */
@media (max-height:899px) and (min-width:1024px){
  .dsp .tsc-info{grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:6px;margin-bottom:6px}
  .dsp .tsc-info .tsc-ic{flex-direction:row;flex-wrap:nowrap;align-items:baseline;gap:10px;padding:5px 10px;border-radius:8px;overflow:hidden;white-space:nowrap}
  .dsp .tsc-info .tsc-ic > div:first-child{gap:6px;flex-shrink:0}
  .dsp .tsc-info .tsc-ic > div:first-child > span:last-child,.dsp .tsc-info .tsc-ic > div:nth-child(2),.dsp .tsc-info .tsc-ic > div:nth-child(n+5),
  .dsp .tsc-info .tsc-ic > div:nth-child(n+3) > span:first-child{display:none}
  .dsp .tsc-info .tsc-ic > div:nth-child(n+3){gap:3px;min-width:0}
  .dsp .tsc-info .tsc-ic > div.tsc-alarm{display:block;overflow:hidden;text-overflow:ellipsis}
  .dsp-legend.twl{flex-direction:row;flex-wrap:nowrap;gap:16px;padding:6px 12px;white-space:nowrap;overflow:hidden}
  .dsp-legend .twl-row:not(.twl-states),.dsp-legend .twl-note{display:none}
}
/* 窄屏 / 手机：全屏 2D，页面滚动 */
@media (max-width:759px),(max-height:499px){
  .dsp{overflow:auto}
  .dsp-top{position:sticky;right:0;flex-direction:column;gap:8px;padding:10px 64px 8px 12px;background:var(--ui-background);border-bottom:1px solid var(--ui-border)}
  .dsp-name{font-size:16px}
  .dsp-path{display:none}
  .dsp-title{display:flex;align-items:center;gap:10px;flex-wrap:wrap;min-width:0}
  .dsp-sim{margin-top:0}
  .dsp-kpis{gap:6px;flex-wrap:nowrap;width:100%}
  .dsp-kpi{min-width:0;flex:1 1 0;padding:6px 8px}
  .dsp-kpi small{font-size:12px;gap:4px;white-space:nowrap;overflow:hidden}
  .dsp-kpi small .tw-kb{display:none}
  .dsp-kpi .num{font-size:20px}
  .dsp-weak .num{font-size:16px}
  .dsp-u{font-size:12px;margin-left:3px}
  .dsp-kpi em{display:none}
  .dsp-menu{position:fixed;top:8px;right:8px}
  .dsp-stage{position:static}
  .dsp-2dwrap{position:static;padding:10px 12px;display:block}
  .dsp-legend{position:static;margin:0 12px 16px;max-width:none}
  .dsp-banner{position:static;margin:8px 12px}
  .dsp .sim-wm{position:fixed}
}
@media (max-width:420px){.dsp-kpi:nth-child(4) .num{font-size:15px}}
/* 手机竖屏：标题 + KPI 固定在最上（2 × 2 紧凑格，名称左、数值右），舞台在下方占满剩余高度、在舞台内滚动
   （以前 dsp-top 在 DOM 里排在舞台后面，sticky 不生效，一打开顶上看不到标题和指标） */
@media (max-width:759px) and (orientation:portrait){
  .dsp{display:flex;flex-direction:column;overflow:hidden}
  .dsp-top{order:-1;position:relative;flex:none;gap:6px;padding:8px 60px 8px 12px}
  .dsp-kpis{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:6px}
  .dsp-kpi{display:flex;align-items:baseline;justify-content:space-between;gap:6px;padding:5px 8px}
  .dsp-kpi small{flex-shrink:1;min-width:0;text-overflow:ellipsis}
  .dsp-kpi>div{flex-shrink:0;white-space:nowrap}
  .dsp-kpi .num,.dsp-kpi:nth-child(4) .num{font-size:18px}
  .dsp-weak .num{font-size:15px}
  .dsp-u{font-size:11px}
  .dsp-banner{order:0;flex:none}
  .dsp-stage{order:1;flex:1;min-height:0;position:relative;overflow:auto;overscroll-behavior:contain}
  .dsp-legend{order:2;flex:none;margin:6px 12px 10px}
  .dsp-note{order:3;position:static;margin:0 12px 8px}
}
/* 手机横屏：标题和 4 个指标压成一行，工艺图按 viewBox 等比缩放到全宽（不再横向拖动、不裁设备） */
@media (max-height:499px) and (orientation:landscape){
  .dsp{display:flex;flex-direction:column;overflow:hidden}
  .dsp-top{order:-1;flex-direction:row;align-items:center;gap:10px;padding:6px 60px 6px 12px}
  .dsp-title .dsp-sim{display:none}
  .dsp-title{flex-shrink:0;max-width:30%}
  .dsp-kpi{padding:4px 8px}
  .dsp-kpi .num{font-size:18px}
  .dsp-stage{flex:1;min-height:0;position:relative}
  .dsp-2dwrap{position:absolute;inset:4px 8px;padding:0;display:flex}
  .dsp-legend{display:none}
}
</style>
