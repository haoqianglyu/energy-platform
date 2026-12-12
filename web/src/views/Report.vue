<script setup>
// 诊断报告 · 日报（设计稿 A-report + C 版「今天发生了什么」时间线）。
// 数字由平台计算（kpis / 曲线 / 告警回顾），文字由 AI 撰写（结论、原因、建议）；导出 PDF 走浏览器打印。
// 站点未启用 AI（enabled=false，如冷站）→ 仍显示原「规划中」页。
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { overview, stationId, stations } from '../store.js'
import { getAiLatest, getAiDaily, getAiReports, getHistory, getRuns, POINT } from '../api/client.js'
import { dayLabel, startsByHour, groupTimeline, savingText, unverifiedFor, LEVEL_CLS, evText, aiHhmm, cleanEvidence, reviewDurText } from '../ai.js'
import { STATION_TZ } from '../format.js'
import { NOT_ENABLED } from '../products.js'   // 403 没开通设备运维：显示原话，不写「稍后自动重试」
import Planned from './Planned.vue'
import ListPager from '@/components/list/ListPager.vue'
import { useServerList } from '@/lib/useServerList.js'
import AiSpark from '../components/ai/AiSpark.vue'
import AiText from '../components/ai/AiText.vue'
import AiRead from '../components/kd/AiRead.vue'
import AiFeedback from '../components/kd/AiFeedback.vue'
import LevelBadge from '../components/kd/LevelBadge.vue'
import Est from '../components/kd/Est.vue'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Button } from '@/components/ui/button'
import { Tool, ToolHeader, ToolContent } from '@/components/ai-elements/tool'
import { Download } from '@lucide/vue'
import BrandLogo from '../components/BrandLogo.vue'
import { brand, isAgent, showPoweredBy, POWERED_BY } from '../brand.js'
import '../styles/ai.css'

const route = useRoute()
const router = useRouter()
const enabled = ref(null)          // null = 还不知道
const daily = shallowRef(null)
const err = ref(''), errCode = ref(null)
import LicenseNote from '../components/LicenseNote.vue'
const hist = shallowRef(null)
const runs = shallowRef(null)
const ymd = (t) => new Intl.DateTimeFormat('en-CA', { timeZone: STATION_TZ, year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date(t))
const today = ref(ymd(Date.now()))
const rep = computed(() => daily.value?.report || null)
const date = computed(() => route.query.date || daily.value?.date || rep.value?.date || null)
// 日报目录：游标分页（GET /ai/reports，报告日期倒序，每页 30 份）；接口出错时退回 /ai/daily 带的最近 30 份 index
let repSid = null
const reports = useServerList({ fetch: (p) => (repSid == null ? Promise.resolve({ items: [], next_cursor: null }) : getAiReports(repSid, p)),
  mode: 'cursor', sort: '-date', pageSize: 30, timeSort: { desc: '-date', asc: 'date' }, anchorDir: 'desc' })   // 日期侧栏跳日期后仍是新的在前
const days = computed(() => (reports.error ? daily.value?.index || [] : reports.items).map((it) => dayLabel(it, today.value)))
const stationName = computed(() => (stations.value?.stations || []).find((s) => s.id === stationId.value)?.name || overview.value?.site?.name || '')
const isDraft = computed(() => date.value === today.value)

let gen = 0
async function load() {
  const sid = stationId.value, my = ++gen
  if (sid == null) return
  err.value = ''; errCode.value = null
  try {
    if (enabled.value == null) {
      const l = await getAiLatest(sid)
      if (my !== gen) return
      enabled.value = !!l.enabled
    }
    if (!enabled.value) return
    if (repSid !== sid) { repSid = sid; reports.latest() }
    const d = await getAiDaily(sid, route.query.date || undefined)
    if (my !== gen) return
    daily.value = d
    loadCharts(sid, d.date || d.report?.date, my)
  } catch (e) { if (my === gen) { err.value = e.message; errCode.value = e.code || null } }
}
async function loadCharts(sid, day, my) {
  hist.value = null; runs.value = null
  if (!day) return
  const t0 = Date.parse(`${day}T00:00:00+08:00`), t1 = Math.min(t0 + 86400e3, Date.now())
  getHistory(sid, [POINT.tank, POINT.totalPower], { start: t0, end: t1 }).then((h) => { if (my === gen) hist.value = { ...h, t0 } }).catch(() => {})
  getRuns(sid, t0, t1).then((r) => { if (my === gen) runs.value = { ...r, t0, t1 } }).catch(() => {})
}
watch(stationId, () => { enabled.value = null; daily.value = null; load() }, { immediate: true })
watch(() => route.query.date, () => { if (enabled.value) { daily.value = null; load() } })
const pick = (d) => router.replace({ query: { ...route.query, date: d } })

// ---------- 关键数字 ----------
const fmtV = (v) => (v == null ? '—' : Array.isArray(v) ? v.join('–') : typeof v === 'number' ? (Math.abs(v) < 10 && !Number.isInteger(v) ? String(+v.toFixed(3)) : String(+v.toFixed(1))) : String(v))
const kpis = computed(() => (rep.value?.kpis || []).map((k) => ({ ...k, label: String(k.label || '').replace(/（估算）$/, ''), v: fmtV(k.value) })))

// ---------- 时间线 ----------
const KIND = { stat: '统计', alarm: '告警' }
const tlText = (e) => String(e || '').replace(/^(严重|警告|提示)告警：/, '$1 · ')
const timeline = computed(() => groupTimeline(rep.value?.timeline).map((g) => ({
  ...g, cls: g.level, span: g.ongoing ? '进行中' : g.end !== g.time ? g.end : '',
  title: g.events.length === 1 ? tlText(g.title) : `${g.title}（${g.alarms ?? g.events.length} 条告警）`,
  items: g.events.map(tlText),
})))

// ---------- 曲线（SVG：设计稿同款细线，跟主题走） ----------
const W = 560, H = 200, PL = 34, PR = 8, PT = 8
const PB_P = 132, PW_TOP = 148, PW_BOT = 182   // 罐压区 PT..PB_P；功率条 PW_TOP..PW_BOT；x 轴 PW_BOT+14
const xOf = (t, t0) => PL + ((t - t0) / 86400e3) * (W - PL - PR)
const pchart = computed(() => {
  const h = hist.value
  if (!h?.series) return null
  const tank = h.series.find((s) => s.key === 'p_tank' || s.id === POINT.tank)
  const pw = h.series.find((s) => s.key === 'p_total' || s.id === POINT.totalPower)
  if (!tank?.data?.length) return null
  const lo = Math.max(0, Math.floor(((tank.stats?.min ?? 0.4) - 0.02) * 10) / 10), hi = Math.ceil(((tank.stats?.max ?? 0.8) + 0.02) * 10) / 10
  const y = (v) => PB_P - ((v - lo) / (hi - lo)) * (PB_P - PT)
  const step = (h.bucket_s || 60) * 1000 * 3
  // 罐压：每格 min–max 连成锯齿（1 分钟平均会把 80 s 一个的充放气抹平）；缺数据处断开
  const paths = (rows, f) => {
    let d = '', prev = null
    for (const r of rows) {
      if (r[1] == null) { prev = null; continue }
      d += f(r, prev == null || r[0] - prev > step)
      prev = r[0]
    }
    return d
  }
  const tankD = paths(tank.data, (r, gap) => `${gap ? 'M' : 'L'}${xOf(r[0], h.t0).toFixed(1)},${y(r[3] ?? r[1]).toFixed(1)}L${xOf(r[0], h.t0).toFixed(1)},${y(r[2] ?? r[1]).toFixed(1)}`)
  const pmax = Math.max(0.1, ...(pw?.data || []).map((r) => r[3] ?? r[1] ?? 0))
  const yp = (v) => PW_BOT - (v / pmax) * (PW_BOT - PW_TOP)
  const pwD = pw ? paths(pw.data, (r, gap) => `${gap ? 'M' : 'L'}${xOf(r[0], h.t0).toFixed(1)},${yp(r[3] ?? r[1]).toFixed(1)}`) : ''
  const ticks = []
  for (let v = lo; v <= hi + 1e-9; v += 0.1) ticks.push({ v: v.toFixed(2), y: y(v) })
  const demand = overview.value?.tank?.min_demand_mpa
  const nowX = h.end_ms && h.end_ms < h.t0 + 86400e3 ? xOf(h.end_ms, h.t0) : null
  return { tankD, pwD, ticks, demandY: demand != null && demand >= lo && demand <= hi ? y(demand) : null, demand, nowX, pmax }
})
const xticks = [0, 3, 6, 9, 12, 15, 18, 21, 24].map((hh) => ({ x: PL + (hh / 24) * (W - PL - PR), t: String(hh).padStart(2, '0') }))
const schart = computed(() => {
  const r = runs.value
  if (!r || !date.value) return null
  const isToday = date.value === today.value
  const nowHour = isToday ? Number(new Intl.DateTimeFormat('en-GB', { timeZone: STATION_TZ, hour: '2-digit', hourCycle: 'h23' }).format(new Date())) : 23
  const vals = startsByHour(r.starts_by_hour, date.value, nowHour)
  const max = Math.max(4, ...vals.filter((v) => v != null))
  const top = Math.ceil(max / 2) * 2
  const bw = (W - PL - PR) / 24
  const bh = (v) => (v / top) * (H - 22 - PT - 12)
  const peak = Math.max(...vals.filter((v) => v != null))
  const bars = vals.map((v, i) => (v == null ? { i, x: PL + i * bw, future: true } : { i, v, x: PL + i * bw + bw * 0.18, w: bw * 0.64, y: H - 22 - bh(v), h: bh(v), peak: v === peak && v > 0 }))
  const yt = [0, top / 2, top].map((v) => ({ v, y: H - 22 - bh(v) }))
  const firstFuture = vals.findIndex((v) => v == null)
  return { bars, yt, total: r.starts, peak, futureX: firstFuture >= 0 ? PL + firstFuture * bw : null, bw }
})

// ---------- 发现 / 告警 / 依据 ----------
const findings = computed(() => (rep.value?.findings || []).map((f, i) => ({
  ...f, evidence: cleanEvidence(f.evidence), no: String(i + 1).padStart(2, '0'), sev: LEVEL_CLS[f.level] ?? '', sv: savingText(f.saving),
})))
const repOk = computed(() => !rep.value || rep.value.status === 'ok')
const bad = (k, field) => unverifiedFor(rep.value, k, field)
const alarms = computed(() => rep.value?.alarm_review || [])
const basis = computed(() => (rep.value?.basis || []).filter((b) => b?.label))
const genAt = computed(() => aiHhmm(rep.value?.created_at))
const range = computed(() => rep.value?.range || (rep.value?.period_start ? `${aiHhmm(rep.value.period_start)}–${aiHhmm(rep.value.period_end)}` : ''))
const basisState = (b) => (b.error ? 'error' : b.ok === false ? 'missing' : 'ok')

// 打印 / 导出 PDF：printing=true 时所有折叠区（依据 Tool 卡、发现的依据 Sources、时间线多条告警）全部展开。
// 折叠组件按 printing 重挂（key 带 printing），打印结束后回到默认展开状态。
const printing = ref(false)
let mq = null
const onMq = () => { if (mq?.matches) onBefore(); else printing.value = false }
const onBefore = () => { printing.value = true; document.querySelectorAll('.rpt details').forEach((d) => { d.open = true }) }
const onAfter = () => { printing.value = !!mq?.matches }
onMounted(() => {
  mq = window.matchMedia('print'); mq.addEventListener('change', onMq)
  window.addEventListener('beforeprint', onBefore); window.addEventListener('afterprint', onAfter)
})
// 重挂后的折叠内容带入场动画（opacity 0 起），等两帧再打印；打印媒体里另把动画关掉（见末尾 @media print）
async function exportPdf() { onBefore(); await nextTick(); await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))); window.print() }
// 总览「导出日报」：/report?print=1 → 日报和曲线取到后（最多等 4 s）弹打印，再把 print 参数去掉
let printT = null, exportT = null
watch(daily, (d) => {
  if (!d || route.query.print !== '1') return
  clearTimeout(printT)
  const t0 = Date.now()
  const go = () => {
    if ((!hist.value || !runs.value) && Date.now() - t0 < 4000) { printT = setTimeout(go, 200); return }
    const { print, ...q } = route.query
    router.replace({ query: q })
    clearTimeout(exportT); exportT = setTimeout(exportPdf, 300)
  }
  printT = setTimeout(go, 200)
})
onBeforeUnmount(() => {
  clearTimeout(printT); clearTimeout(exportT)
  mq?.removeEventListener('change', onMq)
  window.removeEventListener('beforeprint', onBefore); window.removeEventListener('afterprint', onAfter)
})
</script>

<template>
  <Planned v-if="enabled === false" />
  <div v-else class="rpt ui-scope grid grid-cols-[220px_minmax(0,1fr)] items-start gap-6 px-6 pb-8 text-foreground max-[900px]:grid-cols-1 max-[900px]:px-3 max-[900px]:pb-6" :aria-busy="!daily && !err">
    <aside class="rpt-aside kd-sticky-aside min-w-0" data-stack="900">
      <Tabs model-value="daily" class="mb-1.5">
        <TabsList class="grid w-full grid-cols-[auto_auto_1fr]">
          <TabsTrigger value="daily" class="text-xs">日报</TabsTrigger>
          <TabsTrigger value="weekly" disabled class="text-xs" title="规划中">周报</TabsTrigger>
          <TabsTrigger value="diag" disabled class="text-xs" title="规划中">诊断报告</TabsTrigger>
        </TabsList>
      </Tabs>
      <p class="mb-3 ml-0.5 text-[11px] text-muted-foreground">周报、诊断报告规划中</p>
      <ul class="m-0 list-none p-0 max-[900px]:flex max-[900px]:gap-1.5 max-[900px]:overflow-x-auto">
        <li v-for="d in days" :key="d.date">
          <button type="button" :aria-current="d.date === date ? 'page' : null" @click="pick(d.date)"
                  :class="['flex w-full items-center justify-between gap-1.5 rounded-md px-2.5 py-2 text-left text-[13px] whitespace-nowrap transition-colors hover:bg-accent hover:text-foreground',
                           d.date === date ? 'bg-muted font-medium text-foreground' : 'text-muted-foreground']">
            <span>{{ d.label }}</span><small class="text-[11px] font-normal text-muted-foreground">{{ d.sub }}</small></button>
        </li>
      </ul>
      <ListPager :list="reports" embedded class="mt-2" data-testid="report-pager" />
    </aside>

    <article class="min-w-0 max-w-[1120px]">
      <LicenseNote v-if="errCode === 'license_suspended'" what="日报" class="my-6" />
      <p v-else-if="errCode === NOT_ENABLED" class="py-12 text-[13px] text-muted-foreground" data-testid="report-not-enabled">{{ err }}。可以切换到其他项目，或联系服务商开通。</p>
      <p v-else-if="err" class="py-12 text-[13px] text-muted-foreground">日报没有取到（{{ err }}），稍后自动重试或刷新页面。</p>
      <div v-else-if="daily && !rep" class="my-6 rounded-lg border border-dashed px-6 py-10 text-center" role="status">
        <p class="text-sm font-medium">这一天还没有日报</p>
        <p class="mt-1.5 text-[13px] text-muted-foreground">日报每天 {{ daily?.schedule?.daily_at || '07:00' }} 起草，巡检有结果后生成。可以在左侧选别的日期。</p>
      </div>
      <template v-else-if="rep">
        <!-- 打印 / 导出 PDF 的页眉：页头在打印时藏掉，服务商贴牌时这里补一行服务商的牌子（P1-18；平台缺省不加，打印件和原来一样；纸是白的，固定用浅色底的图） -->
        <div v-if="isAgent()" class="mb-3 hidden items-center gap-2 border-b pb-2 text-sm font-semibold print:flex" data-testid="print-brand">
          <BrandLogo :size="20" wide theme="light" /><span v-if="!brand.logo_light_url">{{ brand.name }}</span>
          <span v-if="showPoweredBy()" class="ml-auto text-xs font-normal text-muted-foreground">{{ POWERED_BY }}</span>
        </div>
        <header class="flex flex-wrap items-end gap-4 border-b pb-4">
          <div class="min-w-0">
            <h1 class="m-0 font-serif text-[22px] font-semibold tracking-tight">{{ stationName }} · 日报 {{ date }}</h1>
            <div class="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <span class="inline-flex h-5 items-center gap-1 rounded-full border border-ai-line bg-ai-soft px-2 text-ai"><AiSpark class="size-3" />AI 起草</span>
              <span v-if="range">统计区间 <span class="font-mono tabular-nums">{{ range }}</span></span><span aria-hidden="true">·</span>
              <span>{{ !repOk ? '未完成' : isDraft ? '草稿' : '定稿' }} · {{ genAt }} 生成</span><span aria-hidden="true">·</span>
              <span>数字由平台计算，文字由 AI 撰写</span></div>
          </div>
          <div class="ml-auto print:hidden"><Button variant="outline" size="sm" @click="exportPdf"><Download />导出 PDF</Button></div>
        </header>

        <p v-if="!repOk" class="mt-4 rounded-md border border-dashed border-warning px-3 py-2 text-[13px] text-warning-ink" role="status">这份日报没有完整生成（{{ rep.status === 'failed' ? '生成失败' : rep.status === 'skipped' ? '已跳过' : '数据过期' }}<template v-if="rep.error">：{{ rep.error }}</template>），下面的内容不完整，不能当作「无异常」。</p>

        <section class="rpt-sec">
          <h2 class="rpt-h2">今日结论</h2>
          <div class="rounded-lg border border-ai-line/70 bg-[color-mix(in_oklab,var(--ui-ai-soft)_40%,var(--ui-card))] px-4 py-3">
            <div class="mb-1.5 flex items-center gap-1 text-xs font-semibold text-ai"><AiSpark class="size-3" />AI 撰写</div>
            <p class="m-0 text-[15px] leading-[1.85]"><AiText :text="rep.summary" :bad="unverifiedFor(rep, 'summary')" /></p>
          </div>
        </section>

        <section v-if="kpis.length" class="rpt-sec">
          <h2 class="rpt-h2">关键数字</h2>
          <div :class="['grid gap-px overflow-hidden rounded-lg border bg-border max-[900px]:grid-cols-2', kpis.length % 3 === 0 && kpis.length % 4 !== 0 ? 'grid-cols-3' : 'grid-cols-4']">
            <div v-for="k in kpis" :key="k.key" class="min-w-0 bg-background px-4 py-3.5 max-[900px]:odd:last:col-span-2">
              <div class="flex items-center gap-1.5 text-xs text-muted-foreground">{{ k.label }}<Est v-if="k.is_estimate" /></div>
              <div class="mt-1 mb-0.5 font-mono text-[22px] font-medium tabular-nums">{{ k.v }}<small class="ml-1 font-sans text-xs font-normal text-muted-foreground">{{ k.unit }}</small></div>
              <p class="m-0 text-xs text-muted-foreground">{{ k.sub }}</p>
            </div>
          </div>
        </section>

        <section v-if="timeline.length" class="rpt-sec">
          <h2 class="rpt-h2">今天发生了什么 <span class="text-xs font-normal text-muted-foreground">按时间 · {{ timeline.length }} 件</span></h2>
          <div>
            <div v-for="(e, i) in timeline" :key="i" class="tl-ev" :class="e.cls">
              <span class="t">{{ e.time }}<template v-if="e.span"> –<small>{{ e.span }}</small></template></span><span class="r"><i aria-hidden="true"></i></span>
              <div class="b">
                <template v-if="e.items.length === 1"><span class="k">{{ KIND[e.kind] || e.kind }}</span>{{ e.title }}</template>
                <details v-else><summary><span class="k">{{ KIND[e.kind] || e.kind }}</span>{{ e.title }}<small>展开</small></summary><ul><li v-for="(x, j) in e.items" :key="j">{{ x }}</li></ul></details>
              </div>
            </div>
          </div>
        </section>

        <section class="rpt-sec">
          <h2 class="rpt-h2">今日曲线</h2>
          <div class="grid grid-cols-2 gap-5 max-[900px]:grid-cols-1">
            <div class="min-w-0">
              <h3 class="rpt-h3">储气罐压力 · 功率<span class="rpt-legend"><span><i style="background:var(--ui-chart-1)"></i>罐压 MPa</span><span><i style="background:var(--ui-chart-3)"></i>功率</span></span></h3>
              <svg v-if="pchart" class="rpt-chart" :viewBox="`0 0 ${W} ${H}`" role="img" :aria-label="`${date} 储气罐压力与总功率曲线`">
                <line v-for="t in pchart.ticks" :key="t.v" :x1="PL" :x2="W - PR" :y1="t.y" :y2="t.y" stroke="var(--ui-chart-grid)" />
                <text v-for="t in pchart.ticks" :key="'l' + t.v" :x="PL - 4" :y="t.y + 3" text-anchor="end">{{ t.v }}</text>
                <template v-if="pchart.demandY != null">
                  <line :x1="PL" :x2="W - PR" :y1="pchart.demandY" :y2="pchart.demandY" stroke="var(--ui-destructive)" stroke-dasharray="3 3" opacity=".6" />
                  <text class="halo" :x="PL + 4" :y="pchart.demandY + 11">末端最低 {{ pchart.demand }} MPa</text>
                </template>
                <path :d="pchart.tankD" fill="none" stroke="var(--ui-chart-1)" stroke-width="1" />
                <line :x1="PL" :x2="W - PR" :y1="PW_BOT" :y2="PW_BOT" stroke="var(--ui-border)" />
                <path :d="pchart.pwD" fill="none" stroke="var(--ui-chart-3)" stroke-width="1" />
                <text :x="PL - 4" :y="PW_TOP + 6" text-anchor="end">{{ pchart.pmax.toFixed(1) }}</text>
                <text :x="PL - 4" :y="PW_BOT" text-anchor="end">kW</text>
                <line v-if="pchart.nowX" :x1="pchart.nowX" :x2="pchart.nowX" :y1="PT" :y2="PW_BOT" stroke="var(--ui-chart-5)" stroke-dasharray="2 3" />
                <text v-for="t in xticks" :key="'x' + t.t" :x="t.x" :y="H - 4" text-anchor="middle">{{ t.t }}</text>
              </svg>
              <p v-else class="py-10 text-[13px] text-muted-foreground">曲线加载中…</p>
            </div>
            <div class="min-w-0">
              <h3 class="rpt-h3">每小时启停次数<span v-if="schart" class="rpt-legend">合计 {{ schart.total }} 次 · 最多 {{ schart.peak }} 次/h · 阈值 12 次/h</span></h3>
              <svg v-if="schart" class="rpt-chart" :viewBox="`0 0 ${W} ${H}`" role="img" :aria-label="`${date} 每小时启停次数，合计 ${schart.total} 次`">
                <rect v-if="schart.futureX" :x="schart.futureX" :y="PT" :width="W - PR - schart.futureX" :height="H - 22 - PT" fill="var(--ui-chart-band)" />
                <text v-if="schart.futureX" :x="(schart.futureX + W - PR) / 2" :y="(H - 22 + PT) / 2" text-anchor="middle">未到</text>
                <template v-for="t in schart.yt" :key="t.v"><line :x1="PL" :x2="W - PR" :y1="t.y" :y2="t.y" stroke="var(--ui-chart-grid)" /><text :x="PL - 4" :y="t.y + 3" text-anchor="end">{{ t.v }}</text></template>
                <template v-for="b in schart.bars" :key="b.i"><rect v-if="!b.future && b.h > 0" :x="b.x" :y="b.y" :width="b.w" :height="b.h" :fill="b.peak ? 'var(--ui-chart-1)' : 'var(--ui-chart-5)'" :opacity="b.peak ? 1 : .45" rx="1"><title>{{ String(b.i).padStart(2, '0') }}:00 · {{ b.v }} 次</title></rect><text v-if="b.peak" :x="b.x + b.w / 2" :y="b.y - 4" text-anchor="middle">{{ b.v }}</text></template>
                <text v-for="t in xticks" :key="'x' + t.t" :x="t.x" :y="H - 4" text-anchor="middle">{{ t.t }}</text>
              </svg>
              <p v-else class="py-10 text-[13px] text-muted-foreground">曲线加载中…</p>
            </div>
          </div>
        </section>

        <section class="rpt-sec">
          <h2 class="rpt-h2">发现与建议 <span class="inline-flex items-center gap-1 text-xs font-semibold text-ai"><AiSpark class="size-3" />AI 撰写</span><span class="rounded-sm border px-1.5 text-[11px] font-normal text-muted-foreground">以下均为建议，需人工确认</span></h2>
          <p v-if="!findings.length" class="text-[13px] text-muted-foreground">{{ repOk ? '今天没有需要处理的发现。' : '日报未完整生成，没有发现列表。' }}</p>
          <div v-for="f in findings" :key="f.key" class="rpt-sg grid grid-cols-[28px_minmax(0,1fr)] gap-x-3.5 border-t border-dashed py-4 first-of-type:border-t-0 first-of-type:pt-1">
            <span class="pt-0.5 font-mono text-[13px] text-muted-foreground">{{ f.no }}</span>
            <div class="min-w-0">
              <h3 class="m-0 flex flex-wrap items-center gap-2 text-sm font-semibold"><LevelBadge :level="f.level" /><AiText :text="f.title" :bad="bad(f.key, 'title')" /></h3>
              <AiRead :key="`${f.key}-${printing}`" :site="stationId" :insight="rep" :finding="f" label="" show-evidence evidence-open :feedback="false" />
              <div class="mt-2 flex justify-end print:hidden"><AiFeedback :site="stationId" :insight="rep" :fkey="f.key" /></div>
            </div>
          </div>
        </section>

        <section v-if="alarms.length" class="rpt-sec">
          <h2 class="rpt-h2">告警回顾</h2>
          <table class="w-full border-collapse text-[13px]"><thead><tr class="border-b text-xs text-muted-foreground"><th class="px-2 py-1.5 text-left font-medium">类型</th><th class="px-2 py-1.5 text-right font-medium">条数</th><th class="px-2 py-1.5 text-left font-medium">级别</th><th class="px-2 py-1.5 text-right font-medium">累计持续</th><th class="px-2 py-1.5 text-left font-medium">首次</th></tr></thead><tbody>
            <tr v-for="a in alarms" :key="a.rule" class="border-b align-top"><td class="px-2 py-2">{{ a.rule }}</td><td class="px-2 py-2 text-right font-mono tabular-nums">{{ a.count }}</td><td class="px-2 py-2">{{ a.severity }}</td><td class="px-2 py-2 text-right font-mono whitespace-nowrap tabular-nums">{{ reviewDurText(a) }}</td><td class="px-2 py-2"><span class="font-mono tabular-nums">{{ aiHhmm(a.first) }}</span> {{ a.title }}</td></tr>
          </tbody></table>
        </section>

        <section class="rpt-sec">
          <h2 class="rpt-h2">依据与口径 <span class="text-xs font-normal text-muted-foreground">生成日报时查了这些数据</span></h2>
          <div class="grid grid-cols-3 items-start gap-2 max-[900px]:grid-cols-1">
            <Tool v-for="(b, i) in basis" :key="`${i}-${printing}`" :default-open="printing || basisState(b) !== 'ok'"
                  :class="basisState(b) !== 'ok' && 'border-warning/60'" data-basis>
              <ToolHeader :title="b.label" :range="b.range" :state="basisState(b)" :by-model="!!b.by_model" />
              <ToolContent class="border-t px-2.5 py-2 text-xs leading-relaxed text-muted-foreground">
                <p v-if="b.note">{{ b.note }}</p>
                <p v-if="b.error" class="text-destructive">出错：{{ b.error }}</p>
                <p v-else-if="b.ok === false" class="text-warning-ink">这项数据没取到，相关结论仅供参考。</p>
                <p v-if="b.tool" class="mt-1 font-mono print:hidden text-[11px] text-muted-foreground/80">{{ b.tool }}</p>
                <p v-if="!b.note && !b.error && b.ok !== false && !b.tool">无更多说明。</p>
              </ToolContent>
            </Tool>
          </div>
          <p v-if="rep.patrols" class="mt-3 text-xs text-muted-foreground">当日巡检 <span class="font-mono tabular-nums text-foreground">{{ rep.patrols.ok }} / {{ rep.patrols.total }}</span> 次成功</p>
          <div class="mt-4 flex items-center gap-3 text-xs text-muted-foreground print:hidden"><span class="mr-auto">这份日报对你有帮助吗？</span><AiFeedback :site="stationId" :insight="rep" fkey="" /></div>
        </section>
      </template>
      <p v-else-if="!err" class="py-12 text-[13px] text-muted-foreground">加载中…</p>
    </article>
  </div>
</template>

<style>
/* 报告页专用（原 styles/ai.css「日报页」段迁来，颜色改 --ui-*）；Tailwind 写不顺的时间线轨道 / SVG 文字 / 打印放这里 */
.rpt-sec{padding:22px 0;border-bottom:1px solid var(--ui-border)}
.rpt-sec:last-child{border-bottom:0}
.rpt-h2{font-size:15px;font-weight:600;margin:0 0 12px;display:flex;align-items:center;gap:10px}
.rpt-h3{font-size:12px;font-weight:500;color:var(--ui-muted-foreground);margin:0 0 6px;display:flex;gap:12px;align-items:center}
.rpt-legend{display:inline-flex;gap:12px;font-size:11px;font-weight:400;margin-left:auto}
.rpt-legend i{display:inline-block;width:12px;height:2px;margin-right:5px;vertical-align:3px}
.rpt-chart{width:100%;display:block}
.rpt-chart text{font-family:var(--ui-font-mono);font-size:10px;fill:var(--ui-muted-foreground)}
.rpt-chart text.halo{paint-order:stroke;stroke:var(--ui-background);stroke-width:3px;fill:var(--ui-foreground)}
/* 时间线（设计稿 C「今天发生了什么」） */
.rpt .tl-ev{display:grid;grid-template-columns:84px 22px minmax(0,1fr);column-gap:12px}
.rpt .tl-ev .t{font-family:var(--ui-font-mono);font-size:12px;color:var(--ui-muted-foreground);text-align:right;padding-top:2px;line-height:1.5}
.rpt .tl-ev .t small{display:block;font-size:12px;padding-bottom:8px;white-space:nowrap}
.rpt .tl-ev .r{position:relative;display:flex;justify-content:center}
.rpt .tl-ev .r::before{content:"";position:absolute;top:0;bottom:0;width:2px;background:var(--ui-border)}
.rpt .tl-ev:first-child .r::before{top:8px}
.rpt .tl-ev:last-child .r::before{bottom:auto;height:8px}
.rpt .tl-ev .r i{position:relative;margin-top:4px;width:12px;height:12px;border-radius:50%;background:var(--ui-background);border:2px solid var(--ui-chart-5)}
.rpt .tl-ev.w .r i{border-color:var(--ui-warning);background:var(--ui-warning)}
.rpt .tl-ev.c .r i{border-color:var(--ui-destructive);background:var(--ui-destructive);border-radius:2px}
.rpt .tl-ev.n .r i{border-color:var(--ui-success)}
.rpt .tl-ev.p .r i{border-color:var(--ui-ai)}
.rpt .tl-ev .b{padding-bottom:14px;font-size:13px;line-height:1.6;min-width:0}
.rpt .tl-ev .b .k{font-size:12px;color:var(--ui-muted-foreground);margin-right:6px}
.rpt .tl-ev .b ul{margin:2px 0 0;padding-left:16px;list-style:disc;color:var(--ui-muted-foreground);font-size:12.5px}
/* 可点区域 ≥ 40px：上下各撑 10px，再用负外边距收回来，文字位置不变 */
.rpt .tl-ev .b details summary{cursor:pointer;padding:10px 0;margin:-10px 0}
.rpt .tl-ev .b details summary small{color:var(--ui-muted-foreground);margin-left:6px;font-size:12px}

/* 导出 PDF：浏览器打印，只留正文；折叠区由脚本在 beforeprint / print 媒体时全部展开 */
@media print{
  .top,.tabbar,.m-tabbar,.nav-progress,.rpt-aside{display:none!important}
  .rpt{display:block!important;padding:0!important}
  .rpt-sec,.rpt-sg,.rpt [data-basis]{break-inside:avoid}
  .rpt .tl-ev .b details summary small{display:none}
  body{background:#fff}
  .rpt [data-slot=collapsible-content],.rpt [data-slot=collapsible-content] *{animation:none!important;opacity:1!important;transform:none!important}
  .rpt [data-slot=collapsible-content]{height:auto!important;overflow:visible!important}
}
</style>
