<script setup>
// 运营概览：平台管理员 / 服务商管理员的落地页（能力 overview）。一行待办 + 四块：告警 30 天、网关在线率 7 天、年费、项目状态。
// P1-08：跟进超过提醒天数的项目在这里标出来（只显示，不自动处理）。概览接口没有阶段字段，前端另取 /api/admin/projects?stage=lead
// （按页取全，带 facets=license_state 顺便得到「未开通」数），超期只认后端的 lead_overdue（天数是后端配置）。
// ECharts 只在这一页按需加载（tree-shake 后的 core + Bar/Line），不进管理平台首屏。颜色读 CSS 变量，换主题重绘。
import TitleIcon from '../components/TitleIcon.vue'
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { RotateCw, ArrowUpRight } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import SystemStatus from '../components/SystemStatus.vue'
import { me } from '../me.js'
import Fresh from '@/components/kd/Fresh.vue'
import { api, errText } from '../api.js'
import { dashboardUrl } from '../links.js'
import { STATUS } from '../projects.js'
import { leadText } from '../stage.js'
import { theme } from '../../theme.js'

const router = useRouter()
const data = ref(null), loadErr = ref(''), busy = ref(false)
async function load() {
  busy.value = true
  loadLeads()   // 跟进项目单独取、不等它：挂起或失败都不挡概览主体（评审第 1 轮）
  try { data.value = await api.overview(); loadErr.value = '' } catch (e) { loadErr.value = `加载失败（${errText(e)}）` } finally { busy.value = false }
}
// 跟进中的项目：在途时整块不出；失败只在这一块显示「跟进项目加载失败」+ 重试，不影响概览其余部分。
// 最多取 LEAD_PAGES 页（每页 100），取不全时标「只统计了前 N 个」，超期数和空状态都按「已取到的」说。
// 刷新或离开页面后旧的一轮每页之前看序号就停（leadSeq 变了），不再白发后面的页，也不会盖掉新结果
const LEAD_PAGES = 50
const leads = ref(null), leadsErr = ref(false), leadsBusy = ref(false)
let leadSeq = 0
async function loadLeads() {
  const my = ++leadSeq
  leadsBusy.value = true; leadsErr.value = false
  try {
    const items = []; let facets = null, total = null
    for (let page = 1; page <= LEAD_PAGES; page++) {
      if (my !== leadSeq) return
      const r = await api.projects({ stage: 'lead', page, page_size: 100, ...(page === 1 ? { facets: 'license_state' } : {}) })
      if (page === 1) { facets = r.facets; total = r.total ?? null }
      items.push(...r.items)
      if (r.items.length < 100 || items.length >= (r.total ?? Infinity)) break
    }
    if (my !== leadSeq) return
    leads.value = { total: Math.max(items.length, total ?? 0), fetched: items.length, truncated: total != null && items.length < total,
      overdue: items.filter((p) => p.lead_overdue).sort((a, b) => (b.lead_days ?? 0) - (a.lead_days ?? 0)), notActivated: facets?.license_state?.not_activated || 0 }
  } catch { if (my === leadSeq) { leads.value = null; leadsErr.value = true } } finally { if (my === leadSeq) leadsBusy.value = false }
}
const LEAD_SHOW = 8

// 看板告警页：status=all + since=30 对上「近 30 天」；station 由看板 store.js 处理（有权限才切站）
const alarmsUrl = (q) => dashboardUrl('/alarms?' + new URLSearchParams(q))
const s = computed(() => data.value?.summary)
const SUMMARY = computed(() => s.value ? [
  { k: 'apps', n: s.value.applications_pending, t: '个项目登记待审', to: '/projects/applications' },
  { k: 'gw', n: s.value.gateways_offline, t: '台网关离线', to: '/gateways?status=offline' },
  { k: 'lic', n: s.value.licenses_expiring_30d, t: '个项目年费 30 天内到期', to: '/projects?license_state=expiring' },
  { k: 'alarm', n: s.value.alarms_critical_active, t: '条严重告警未恢复', href: alarmsUrl({ status: 'active', severity: 'critical', scope: 'all' }) },
  // 链到全部跟进项目（列表不能只筛超期），所以数字写跟进总数，超期数放在后半句
  ...(leads.value?.total ? [{ k: 'lead', n: leads.value.total, t: `个项目跟进中${leads.value.overdue.length ? `（${leads.value.truncated ? `已取的前 ${leads.value.fetched} 个里 ` : ''}${leads.value.overdue.length} 个超过提醒天数）` : ''}`, to: '/projects?stage=lead', warn: leads.value.overdue.length > 0 }] : []),
] : [])

const top = computed(() => data.value?.alarms.top || [])
const topMax = computed(() => Math.max(1, ...top.value.map((t) => t.count)))
const alarmTotal = computed(() => (data.value?.alarms.days || []).reduce((a, d) => a + d.critical + d.warning + d.info, 0))
const lic = computed(() => data.value?.licenses)
const LIC3 = [['expiring', '30 天内到期'], ['grace', '宽限期'], ['suspended', '已停服']]
const proj = computed(() => (data.value?.projects.by_status || []).filter((x) => x.count))
const projTotal = computed(() => proj.value.reduce((a, x) => a + x.count, 0))
const PROJ_COLOR = { online: 'var(--ui-success)', offline: 'var(--muted-foreground, #8f8e87)', pending: 'var(--ui-warning)' }
const rateNow = computed(() => { const d = (data.value?.gateways.days || []).filter((x) => x.online_rate != null); return d.length ? d[d.length - 1].online_rate : null })
const pct = (v) => (v == null ? '—' : `${(v * 100).toFixed(1)}%`)
const md = (d) => d.slice(5).replace('-', '/')

// ---- ECharts（懒加载） ----
const alarmEl = ref(null), gwEl = ref(null)
let ec = null, charts = [], ro = null
const css = (n, fb) => getComputedStyle(document.documentElement).getPropertyValue(n).trim() || fb
let disposed = false
const chartErr = ref(false)
async function loadEcharts() {
  if (ec) return ec
  try { ec = await import('../charts.js'); chartErr.value = false } catch { chartErr.value = true }
  return ec
}
async function retryCharts() { await loadEcharts(); if (!disposed) { await nextTick(); draw(); observe() } }
function base() {
  // 文字 / 底色跟管理平台的 --ui-*；网格、系列、状态色来自 styles/chart-tokens.css
  const ink2 = css('--ui-foreground', '#09090b'), muted = css('--ui-muted-foreground', '#6a6a73')
  return { ink2, muted, surface: css('--ui-card', '#fff'), grid: css('--gridline', '#efeeea'), axis: css('--axisline', '#d6d5ce'),
    tooltip: { backgroundColor: css('--ui-popover', '#fff'), borderColor: css('--ui-border', '#e4e4e7'), textStyle: { color: ink2, fontSize: 12 } } }
}
function draw() {
  if (disposed || !ec || !data.value) return
  charts.forEach((c) => c.dispose()); charts = []
  const b = base(), axisLabel = { color: b.muted, fontSize: 11 }
  if (alarmEl.value) {
    const c = ec.init(alarmEl.value); charts.push(c)
    const d = data.value.alarms.days
    const SER = [['critical', '严重', '--st-crit', '#d03b3b'], ['warning', '警告', '--st-warn', '#fab219'], ['info', '提示', '--st-info', '#6f7a86']]
    c.setOption({
      animation: false, grid: { left: 32, right: 8, top: 34, bottom: 22 }, tooltip: { trigger: 'axis', axisPointer: { type: 'shadow', shadowStyle: { color: b.grid, opacity: 0.7 } }, ...b.tooltip },
      legend: { top: 0, left: 0, itemWidth: 10, itemHeight: 10, icon: 'roundRect', textStyle: { color: b.ink2, fontSize: 12 } },
      xAxis: { type: 'category', data: d.map((x) => md(x.date)), axisLine: { lineStyle: { color: b.axis } }, axisTick: { show: false }, axisLabel: { ...axisLabel, interval: 6 } },
      yAxis: { type: 'value', minInterval: 1, splitLine: { lineStyle: { color: b.grid } }, axisLabel },
      series: SER.map(([k, name, v, fb], i) => ({ name, type: 'bar', stack: 'a', barMaxWidth: 12, data: d.map((x) => x[k]),
        itemStyle: { color: css(v, fb), borderColor: b.surface, borderWidth: 1, borderRadius: i === SER.length - 1 ? [4, 4, 0, 0] : 0 },
        emphasis: { focus: 'none' } })),
    })
    c.getZr().on('click', () => window.open(alarmsUrl({ status: 'all', since: '30', scope: 'all' }), '_blank', 'noopener'))
  }
  if (gwEl.value) {
    const c = ec.init(gwEl.value); charts.push(c)
    const d = data.value.gateways.days, vals = d.map((x) => (x.online_rate == null ? null : +(x.online_rate * 100).toFixed(1)))
    const lo = Math.max(0, Math.floor((Math.min(...vals.filter((v) => v != null), 100) - 2) / 5) * 5)
    c.setOption({
      animation: false, grid: { left: 40, right: 12, top: 12, bottom: 22 }, tooltip: { trigger: 'axis', valueFormatter: (v) => (v == null ? '无数据' : v + '%'), ...b.tooltip },
      xAxis: { type: 'category', data: d.map((x) => md(x.date)), boundaryGap: false, axisLine: { lineStyle: { color: b.axis } }, axisTick: { show: false }, axisLabel },
      yAxis: { type: 'value', min: lo, max: 100, splitNumber: 3, splitLine: { lineStyle: { color: b.grid } }, axisLabel: { ...axisLabel, formatter: '{value}%' } },
      series: [{ name: '在线率', type: 'line', data: vals, connectNulls: false, lineStyle: { width: 2, color: css('--series-1', '#2a78d6') }, itemStyle: { color: css('--series-1', '#2a78d6'), borderColor: b.surface, borderWidth: 2 }, symbol: 'circle', symbolSize: 8, showSymbol: true }],
    })
    c.getZr().on('click', () => router.push('/gateways?status=offline'))
  }
}
function observe() {
  if (disposed || ro || !ec) return
  ro = new ResizeObserver(() => charts.forEach((c) => c.resize())); [alarmEl.value, gwEl.value].forEach((e) => e && ro.observe(e))
}
onMounted(async () => {
  await Promise.all([load(), loadEcharts()]); if (disposed) return
  await nextTick(); draw(); observe()
})
watch(theme, () => nextTick(draw))
watch(data, () => nextTick(draw))
onBeforeUnmount(() => { leadSeq++; disposed = true; ro?.disconnect(); ro = null; charts.forEach((c) => c.dispose()); charts = [] })
const platform = computed(() => me.value?.caps?.projects?.scope === 'platform'), sys = ref(null)
const reload = async () => { sys.value?.load(); await load() }
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="overview-page">
    <div class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 class="flex items-center gap-3 font-serif text-2xl font-semibold tracking-tight"><TitleIcon />运营概览</h1>
        <p class="mt-1 text-sm text-muted-foreground">需要处理的事，和近 30 天的告警、网关、年费与项目状态。</p>
      </div>
      <div class="flex items-center gap-2">
        <Fresh label="更新于" v-if="data" :at="data.generated_at" tier="loaded" />
        <Button variant="outline" size="sm" class="h-9" :disabled="busy" data-testid="ov-refresh" @click="reload"><RotateCw :class="busy && 'animate-spin'" />刷新</Button>
      </div>
    </div>

    <p v-if="loadErr" class="text-sm text-destructive">{{ loadErr }}</p>
    <p v-if="chartErr" class="flex items-center gap-2 text-sm text-destructive" data-testid="ov-chart-err">图表组件加载失败，可能是网络中断。<Button variant="outline" size="sm" class="h-7" @click="retryCharts">重新加载图表</Button></p>

    <SystemStatus v-if="platform" ref="sys" />

    <!-- 一行待办：每段可点，零值淡出 -->
    <div class="rounded-lg border px-5 py-4 text-[15px] leading-7" data-testid="ov-summary">
      <Skeleton v-if="!data && !loadErr" class="h-6 w-3/4" />
      <template v-for="(it, i) in SUMMARY" :key="it.k">
        <span v-if="i" class="mx-2 text-muted-foreground" aria-hidden="true">·</span>
        <component :is="it.href ? 'a' : 'router-link'" v-bind="it.href ? { href: it.href, target: '_blank', rel: 'noopener' } : { to: it.to }"
          class="rounded-sm underline-offset-4 hover:underline focus-visible:outline-2" :class="it.n ? 'text-foreground' : 'text-muted-foreground'" :data-testid="`ov-sum-${it.k}`">
          <span class="font-semibold tabular-nums" :class="it.n && (it.k === 'alarm' ? 'text-destructive' : it.warn && 'text-[var(--ui-warning-ink)]')">{{ it.n }}</span> {{ it.t }}</component>
      </template>
    </div>

    <!-- 1 告警 30 天 -->
    <section class="rounded-lg border p-5" data-testid="ov-alarms">
      <div class="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h2 class="text-base font-semibold">近 30 天告警 <span class="ml-1 text-sm font-normal tabular-nums text-muted-foreground">共 {{ alarmTotal }} 条</span></h2>
        <a :href="alarmsUrl({ status: 'all', since: '30', scope: 'all' })" target="_blank" rel="noopener" class="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground" data-testid="ov-alarms-link">在看板查看<ArrowUpRight class="size-3.5" /></a>
      </div>
      <div class="grid gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <div>
          <div ref="alarmEl" class="h-56 w-full cursor-pointer" role="img" aria-label="近 30 天每日告警数，按严重 / 警告 / 提示堆叠" data-testid="ov-alarm-chart" />
          <p class="mt-2 text-xs text-muted-foreground">按告警开始时间统计；看板告警列表还包含更早开始、仍未恢复的告警，条数可能多于此处。</p>
        </div>
        <div>
          <h3 class="mb-2 text-sm text-muted-foreground">告警最多的项目</h3>
          <ol class="flex flex-col gap-1.5" data-testid="ov-top">
            <li v-for="t in top" :key="t.station_id">
              <a :href="alarmsUrl({ station: t.station_id, status: 'all', since: '30' })" target="_blank" rel="noopener" class="group block rounded-md px-1.5 py-1 hover:bg-muted" :data-testid="`ov-top-${t.code}`">
                <div class="flex items-baseline justify-between gap-2 text-sm"><span class="truncate">{{ t.name }}</span><span class="tabular-nums text-muted-foreground">{{ t.count }}</span></div>
                <div class="mt-1 h-1.5 rounded-full bg-muted"><div class="h-full rounded-full bg-muted-foreground" :style="{ width: `${(t.count / topMax) * 100}%` }" /></div>
              </a>
            </li>
            <li v-if="data && !top.length" class="text-sm text-muted-foreground">近 30 天没有告警</li>
          </ol>
        </div>
      </div>
    </section>

    <div class="grid gap-6 lg:grid-cols-2">
      <!-- 2 网关在线率 7 天 -->
      <section class="flex flex-col rounded-lg border p-5" data-testid="ov-gateways">
        <div class="mb-3 flex items-baseline justify-between gap-2">
          <h2 class="text-base font-semibold">网关在线率 · 近 7 天</h2>
          <router-link to="/gateways?status=offline" class="text-sm text-muted-foreground hover:text-foreground" data-testid="ov-gw-link">
            <span class="font-semibold tabular-nums" :class="data?.gateways.offline ? 'text-destructive' : 'text-foreground'">{{ data?.gateways.offline ?? '—' }}</span> / {{ data?.gateways.total ?? '—' }} 台离线</router-link>
        </div>
        <p class="text-sm text-muted-foreground">今日 <span class="font-semibold tabular-nums text-foreground">{{ pct(rateNow) }}</span></p>
        <div ref="gwEl" class="mt-2 h-40 w-full cursor-pointer" role="img" aria-label="近 7 天每日网关在线率" data-testid="ov-gw-chart" />
      </section>

      <!-- 3 年费：不画图，三个数 + 最近到期 5 个 -->
      <section class="rounded-lg border p-5" data-testid="ov-licenses">
        <h2 class="mb-3 text-base font-semibold">年费</h2>
        <div class="grid grid-cols-3 divide-x rounded-md border">
          <router-link v-for="[k, t] in LIC3" :key="k" :to="`/projects?license_state=${k}`" class="px-3 py-2.5 hover:bg-muted" :data-testid="`ov-lic-${k}`">
            <div class="text-2xl font-semibold tabular-nums" :class="lic?.[k] && k !== 'expiring' ? 'text-destructive' : ''">{{ lic?.[k] ?? '—' }}</div>
            <div class="text-xs text-muted-foreground">{{ t }}</div>
          </router-link>
        </div>
        <router-link v-if="leads?.notActivated" to="/projects?license_state=not_activated" class="mt-2 block text-xs text-muted-foreground hover:text-foreground" data-testid="ov-lic-not-activated">
          另有 <span class="tabular-nums text-foreground">{{ leads.notActivated }}</span> 个项目未开通（跟进中，签合同后开通）</router-link>
        <h3 class="mt-4 mb-1 text-sm text-muted-foreground">最近到期</h3>
        <ul class="divide-y text-sm" data-testid="ov-soonest">
          <li v-for="x in lic?.soonest || []" :key="x.station_id">
            <router-link :to="`/projects/${x.station_id}`" class="flex items-baseline justify-between gap-2 px-1 py-1.5 hover:bg-muted">
              <span class="truncate">{{ x.name }}</span>
              <span class="shrink-0 tabular-nums text-muted-foreground">{{ x.expires_at }}<span class="ml-2" :class="x.days_left != null && x.days_left <= 7 && 'text-destructive'">{{ x.days_left == null ? '' : x.days_left >= 0 ? `${x.days_left} 天后` : `已过 ${-x.days_left} 天` }}</span></span>
            </router-link>
          </li>
          <li v-if="lic && !lic.soonest.length" class="py-1.5 text-muted-foreground">没有待到期的项目</li>
        </ul>
      </section>
    </div>

    <!-- 跟进中的项目（P1-08）：超过提醒天数的标出来；没有跟进中的项目整块不出 -->
    <p v-if="leadsErr && !leadsBusy" class="flex flex-wrap items-center gap-2 text-sm text-destructive" role="alert" data-testid="ov-leads-err">跟进项目加载失败
      <Button variant="outline" size="sm" class="h-10" data-testid="ov-leads-retry" @click="loadLeads">重试</Button></p>
    <section v-if="leads?.total" class="rounded-lg border p-5" data-testid="ov-leads">
      <div class="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h2 class="text-base font-semibold">跟进中的项目</h2>
        <router-link to="/projects?stage=lead" class="text-sm tabular-nums text-muted-foreground hover:text-foreground" data-testid="ov-leads-link">共 {{ leads.total }} 个<template v-if="leads.overdue.length">，<span class="text-[var(--ui-warning-ink)]">{{ leads.truncated ? `前 ${leads.fetched} 个里 ` : '' }}{{ leads.overdue.length }} 个超过提醒天数</span></template></router-link>
      </div>
      <ul v-if="leads.overdue.length" class="divide-y text-sm" data-testid="ov-leads-overdue">
        <li v-for="x in leads.overdue.slice(0, LEAD_SHOW)" :key="x.id">
          <router-link :to="`/projects/${x.id}`" class="flex min-h-10 items-center justify-between gap-2 px-1 py-1.5 hover:bg-muted" :data-testid="`ov-lead-${x.code}`">
            <span class="truncate">{{ x.name }}</span><span class="shrink-0 tabular-nums text-[var(--ui-warning-ink)]">{{ leadText(x) }}</span>
          </router-link>
        </li>
      </ul>
      <p v-else class="text-sm text-muted-foreground" data-testid="ov-leads-none">{{ leads.truncated ? `已取的前 ${leads.fetched} 个里没有超过提醒天数的，其余的没有统计。` : '没有超过提醒天数的项目。' }}</p>
      <p v-if="leads.truncated" class="mt-2 text-xs text-[var(--ui-warning-ink)]" data-testid="ov-leads-truncated">跟进项目太多，只统计了前 {{ leads.fetched }} 个，超期名单可能不全；到项目列表按阶段筛选查看全部。</p>
      <p class="mt-2 text-xs text-muted-foreground">跟进超过提醒天数只在这里标出，不会自动释放或停用。</p>
    </section>

    <!-- 4 项目状态：一条分段条 + 图例 -->
    <section class="rounded-lg border p-5" data-testid="ov-projects">
      <div class="mb-3 flex items-baseline justify-between"><h2 class="text-base font-semibold">项目运行状态</h2><router-link to="/projects" class="text-sm tabular-nums text-muted-foreground hover:text-foreground">共 {{ projTotal }} 个</router-link></div>
      <div class="flex h-3 gap-0.5" role="img" :aria-label="proj.map((x) => `${STATUS[x.status]} ${x.count}`).join('，')">
        <router-link v-for="(x, i) in proj" :key="x.status" :to="`/projects?status=${x.status}`" :title="`${STATUS[x.status]} ${x.count}`"
          class="h-full hover:opacity-80" :class="[i === 0 && 'rounded-l', i === proj.length - 1 && 'rounded-r']" :style="{ flexGrow: x.count, background: PROJ_COLOR[x.status] }" :data-testid="`ov-proj-${x.status}`" />
      </div>
      <ul class="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-sm">
        <li v-for="x in proj" :key="x.status"><router-link :to="`/projects?status=${x.status}`" class="inline-flex items-center gap-1.5 hover:underline">
          <span class="size-2 rounded-sm" :style="{ background: PROJ_COLOR[x.status] }" />{{ STATUS[x.status] }}<span class="tabular-nums text-muted-foreground">{{ x.count }}</span></router-link></li>
      </ul>
    </section>
  </div>
</template>
