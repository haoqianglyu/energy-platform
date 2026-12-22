<script setup>
// 用能分析（P1-16，规划 3.6 条目 9；接口 P1-15 /api/stations/{站}/energy/breakdown、/trend，口径见 PR #119）。
// 顶部一排数（总用电、分项合计、未分项、环比）→ 环形图 + 表格（大类 → 细分 → 设备，面包屑返回；可切按区域）→ 堆叠柱。
// 「未分项」一直在图和表里；超总表时不给数值、顶部提示。最下一层点一行跳这块表的历史曲线。
// 请求：每类请求一个序号，切范围 / 下钻 / 切项目时旧请求回来直接丢掉；自定义日期改完 400 ms 再查（防抖）。
// 开关：/api/stations 的 energy_config（store.features，缺字段按关）关着时不发请求、整页换成一句说明；接口仍回 404（列表是旧的）时同样处理。
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import DatePicker from '@/components/form/DatePicker.vue'
import { stationId, stations, features } from '../store.js'
import { getEnergyBreakdown, getEnergyTrend } from '../api/client.js'
import { bjMinute } from '../format.js'
import { RANGES, rangeQuery, trendInterval, customError, bjDate, fmtKwh, fmtPct, mom, tags, notices, rows, drill, levelQuery, rootLevel,
  historyLink, donutOption, trendOption, colorAt, UNCLASSIFIED, uncState, UNC_TEXT, totalNoData } from '../energy.js'
import PageHeader from '../components/kd/PageHeader.vue'
import Fresh from '../components/kd/Fresh.vue'
import EnergyChart from '../components/EnergyChart.vue'
import { ChevronRight, ArrowUpRight, ArrowDownRight } from '@lucide/vue'
import { cn } from '@/lib/utils'

const DEBOUNCE_MS = 400
const CARD = 'rounded-xl border bg-card text-card-foreground shadow-xs'
const SEG = 'inline-flex h-[26px] items-center rounded-md px-2.5 text-[13px] font-medium whitespace-nowrap transition-colors max-[600px]:h-10 max-[600px]:min-w-10 max-[600px]:px-3'
const SEG_ON = 'bg-background text-foreground shadow-sm dark:bg-input/[0.13]'
const TAG = { incomplete: 'border-warning/40 bg-warning/10 text-warning-ink', estimated: 'border-border bg-muted text-muted-foreground' }
const NOTE = { error: 'border-destructive/30 bg-destructive/7 text-destructive', warn: 'border-warning/40 bg-warning/10 text-warning-ink', info: 'border-border bg-muted/60 text-muted-foreground' }

const rk = ref('today')                       // 选中的范围键
const cStart = ref(bjDate(6)), cEnd = ref(bjDate(0)), today = bjDate(0)
const applied = ref({ key: 'today' })         // 真正拿去请求的范围（自定义防抖后才变）
const mode = ref('category')                  // category 按分类 / area 按区域
const stack = ref([rootLevel('category')])    // 下钻层级（面包屑）
const level = computed(() => stack.value[stack.value.length - 1])
const bd = ref(null), tr = ref(null)
const bdErr = ref(''), trErr = ref('')
const bdLoading = ref(false), trLoading = ref(false)
const gone = ref(false)                       // 接口回了 404（站点列表里的开关是旧的）
const on = computed(() => features.value.energy && !gone.value)
const off = computed(() => (stations.value != null && !features.value.energy) || gone.value)
let bdSeq = 0, trSeq = 0, timer = null

const crumbs = computed(() => (stations.value?.stations || []).find((x) => x.id === stationId.value)?.path?.slice(1) || [])
const cErr = computed(() => (rk.value === 'custom' ? customError(cStart.value, cEnd.value) : ''))
const list = computed(() => rows(bd.value))
const notes = computed(() => notices(bd.value))
const change = computed(() => mom(bd.value))
const isDevice = computed(() => level.value.by === 'device')
const unc = computed(() => bd.value?.unclassified)
const uState = computed(() => uncState(bd.value))
const ROW_UNC = { nodata: '—（总表无数据）', partial: '暂不可用', over: '超过总表' }

// 400 显示后端原话（如「start 不能晚于今天」）；404 只有 code = feature_disabled 才算没开（站 / 大类不存在是 not_found）
const OFF_CODE = 'feature_disabled'
const errText = (e) => (e?.code === 'product_not_enabled' ? e.message : e?.status === 403 ? '没有这个项目的权限' : e?.status === 400 ? (e.detail || '时间范围或参数不对') : '加载失败，请稍后重试')
async function loadBreakdown() {
  if (stationId.value == null || !on.value) return
  const my = ++bdSeq
  bdLoading.value = true; bdErr.value = ''
  try {
    const r = await getEnergyBreakdown(stationId.value, { ...rangeQuery(applied.value), ...levelQuery(level.value) })
    if (my !== bdSeq) return
    bd.value = r
  } catch (e) {
    if (my !== bdSeq) return
    bd.value = null
    if (e?.code === OFF_CODE) { gone.value = true } else bdErr.value = errText(e)
  } finally { if (my === bdSeq) bdLoading.value = false }
}
async function loadTrend() {
  if (stationId.value == null || !on.value) return
  const my = ++trSeq
  trLoading.value = true; trErr.value = ''
  try {
    const r = await getEnergyTrend(stationId.value, { ...rangeQuery(applied.value), interval: trendInterval(applied.value.key) })
    if (my === trSeq) tr.value = r
  } catch (e) {
    if (my === trSeq) { tr.value = null; trErr.value = e?.code === OFF_CODE ? '' : errText(e) }
  } finally { if (my === trSeq) trLoading.value = false }
}
const reload = () => { loadBreakdown(); loadTrend() }
// 这页不自动刷新：标数据是什么时候算的，点一下重取（上面的数和下面的柱子分开算，按早的那个标）
const anyErr = computed(() => !!(bdErr.value || trErr.value))   // 取失败时数和时间都清了，角标留着当重试入口
const retrying = ref(false)   // 失败后点了重取、还没回来：按钮留着转圈，不要一点就消失
watch(() => [anyErr.value, bdLoading.value || trLoading.value], ([e, busy]) => { if (e) retrying.value = true; else if (!busy) retrying.value = false })
const dataAt = computed(() => [bd.value, tr.value].map((x) => x?.computed_at).filter(Boolean).sort((a, b) => Date.parse(a) - Date.parse(b))[0])

function pickRange(k) {
  if (k !== 'custom') dropQuery()
  rk.value = k
  clearTimeout(timer)
  if (k !== 'custom') applied.value = { key: k }
  else schedule()
}
function schedule() {   // 自定义：日期停手 400 ms、合法了才查
  clearTimeout(timer)
  timer = setTimeout(() => {
    const a = applied.value
    if (rk.value !== 'custom' || cErr.value || (a.key === 'custom' && a.start === cStart.value && a.end === cEnd.value)) return   // 和现在的一样（地址带来的）不重取
    if (cStart.value !== route?.query.start || cEnd.value !== route?.query.end) dropQuery()
    applied.value = { key: 'custom', start: cStart.value, end: cEnd.value }
  }, DEBOUNCE_MS)
}
// 地址带 start / end（日期）= 自定义那几天：问答的来源点过来
const route = useRoute(), router = useRouter()
/** 自己换了范围：地址里的日期就不算了，去掉，再点同一条来源才有反应 */
function dropQuery() {
  if (!route?.query.start && !route?.query.end) return
  const { start: _s, end: _e, ...rest } = route.query
  router.replace({ query: rest })
}
function fromQuery() {
  const { start, end } = route?.query || {}
  if (!start || !end || customError(start, end)) return
  rk.value = 'custom'; cStart.value = start; cEnd.value = end
  applied.value = { key: 'custom', start, end }
}
fromQuery()
watch(() => [route?.query.start, route?.query.end].join('|'), fromQuery)
watch([cStart, cEnd], () => { if (rk.value === 'custom') schedule() })
watch(applied, reload)
watch(() => features.value.energy, (v) => { gone.value = false; if (v) reload() })
watch(stationId, () => { gone.value = false; stack.value = [rootLevel(mode.value)]; bd.value = null; tr.value = null; reload() })
watch(mode, (m) => { stack.value = [rootLevel(m)]; loadBreakdown() })
function go(row) {
  if (bdLoading.value) return   // 上一次下钻还没回来：列表还是上一层的，再点会拿上一层的键去拼这一层的请求（Codex 第 1 轮建议 2）
  const next = drill(level.value, row)
  if (next) { stack.value = [...stack.value, next]; loadBreakdown() }
}
function back(i) { if (i < stack.value.length - 1) { stack.value = stack.value.slice(0, i + 1); loadBreakdown() } }
const onPick = (key) => go(list.value.find((r) => r.key === key))
const linkOf = (r) => (isDevice.value ? historyLink(r, applied.value.key) : null)
const canGo = (r) => !!drill(level.value, r)

const donut = computed(() => { const l = list.value; return (c) => donutOption(l, c) })
const bars = computed(() => { const t = tr.value; return (c) => trendOption(t, c) })
const swatch = (r, i) => colorAt({ cat: ['var(--ui-chart-1)', 'var(--ui-chart-2)', 'var(--ui-chart-3)', 'var(--ui-chart-4)', 'var(--ui-chart-5)', 'var(--series-1)'], grey: 'var(--st-off)' }, r.key, i)
const rangeText = computed(() => (bd.value ? `${bjMinute(bd.value.start)} 至 ${bjMinute(bd.value.end)}` : ''))

onMounted(reload)
onBeforeUnmount(() => clearTimeout(timer))
</script>

<template>
  <main class="ui-scope flex min-w-0 flex-col gap-4 px-6 pb-8 pt-5 text-sm text-foreground max-[600px]:gap-3 max-[600px]:px-3 max-[600px]:pt-3" data-testid="energy-page">
    <PageHeader :crumbs="crumbs" current="用能分析" title="用能分析" :desc="rangeText">
      <Fresh v-if="on && (dataAt || anyErr || retrying)" label="更新于" empty="重新加载" :at="dataAt" tier="loaded" refreshable :busy="bdLoading || trLoading" @refresh="reload" />
      <div class="inline-flex max-w-full flex-wrap items-center rounded-lg bg-muted p-0.75 text-muted-foreground" role="group" aria-label="时间范围">
        <button v-for="[k, l] in RANGES" :key="k" type="button" :data-testid="`er-${k}`" :aria-pressed="rk === k" :class="cn(SEG, rk === k ? SEG_ON : 'hover:text-foreground')" @click="pickRange(k)">{{ l }}</button>
      </div>
    </PageHeader>
    <div v-if="rk === 'custom'" class="flex flex-wrap items-center gap-2 text-[13px] text-muted-foreground" data-testid="energy-custom">
      <span class="flex items-center gap-2">从 <DatePicker v-model="cStart" aria-label="开始日期" :max="today" class="h-10 w-[10.5rem] text-foreground" data-testid="ec-start" /></span>
      <span class="flex items-center gap-2">到 <DatePicker v-model="cEnd" aria-label="结束日期" :max="today" class="h-10 w-[10.5rem] text-foreground" data-testid="ec-end" /></span>
      <span>北京时间，含结束当天，最长 366 天</span>
      <span v-if="cErr" class="text-destructive" role="alert" data-testid="ec-err">{{ cErr }}</span>
    </div>

    <div v-if="!on && !off" class="py-14 text-center text-[13px] text-muted-foreground" role="status" data-testid="energy-wait">加载中…</div>
    <section v-else-if="off" :class="cn(CARD, 'px-6 py-14 text-center')" data-testid="energy-off">
      <p class="font-medium" role="status">用能分析未开启</p>
      <p class="mt-2 text-[13px] text-muted-foreground">服务端还没有打开用能分析（和用电分类同一个开关）。需要时请联系服务商开通。</p>
    </section>

    <template v-else>
      <div v-for="n in notes" :key="n.key" :class="cn('rounded-lg border px-3 py-2 text-[13px]', NOTE[n.level])" :role="n.level === 'error' ? 'alert' : 'status'" :data-testid="`energy-notice-${n.key}`">{{ n.text }}</div>
      <div v-if="bdErr" :class="cn('rounded-lg border px-3 py-2 text-[13px]', NOTE.error)" role="alert" data-testid="energy-err">{{ bdErr }}</div>

      <!-- 顶部一排数 -->
      <div class="grid grid-cols-4 gap-3 max-[1000px]:grid-cols-2" data-testid="energy-kpis">
        <div :class="cn(CARD, 'p-4 max-[600px]:p-3')" data-testid="kpi-total">
          <div class="text-[13px] text-muted-foreground">总用电</div>
          <div class="mt-1 text-2xl font-semibold tabular-nums max-[600px]:text-xl">{{ fmtKwh(totalNoData(bd) ? null : bd?.total.kwh) }} <span class="text-[13px] font-normal text-muted-foreground">kWh</span></div>
          <div v-if="bd" class="mt-1 text-xs text-muted-foreground">{{ bd.total.source === 'total_meters' ? `总表 ${bd.total.meters} 块${bd.total.meters > 1 ? '，相加' : ''}` : '未配置总表，全部分表之和' }}</div>
          <div v-if="bd" class="mt-1 flex flex-wrap gap-1"><span v-for="t in tags(bd.total)" :key="t.kind" :class="cn('rounded border px-1.5 text-xs', TAG[t.kind])">{{ t.text }}</span></div>
        </div>
        <div :class="cn(CARD, 'p-4 max-[600px]:p-3')" data-testid="kpi-classified">
          <div class="text-[13px] text-muted-foreground">分项合计</div>
          <div class="mt-1 text-2xl font-semibold tabular-nums max-[600px]:text-xl">{{ fmtKwh(bd?.classified.kwh) }} <span class="text-[13px] font-normal text-muted-foreground">kWh</span></div>
          <div v-if="bd" class="mt-1 text-xs text-muted-foreground">已归类分表 {{ bd.classified.meters }} 块</div>
          <div v-if="bd" class="mt-1 flex flex-wrap gap-1"><span v-for="t in tags(bd.classified)" :key="t.kind" :class="cn('rounded border px-1.5 text-xs', TAG[t.kind])">{{ t.text }}</span></div>
        </div>
        <div :class="cn(CARD, 'p-4 max-[600px]:p-3')" data-testid="kpi-unclassified">
          <div class="text-[13px] text-muted-foreground">未分项</div>
          <template v-if="bd?.no_total"><div class="mt-1 text-[15px] font-medium text-muted-foreground" data-testid="kpi-unc-none">未配置总表</div><div class="mt-1 text-xs text-muted-foreground">没有总表时不算未分项</div></template>
          <div v-else-if="bd && uState !== 'ok' && uState !== 'none'" :class="cn('mt-1 text-[15px] font-medium', uState === 'over' ? 'text-destructive' : 'text-muted-foreground')" :data-testid="`kpi-unc-${uState}`">{{ UNC_TEXT[uState] }}</div>
          <template v-else>
            <div class="mt-1 text-2xl font-semibold tabular-nums max-[600px]:text-xl">{{ fmtKwh(unc?.kwh) }} <span class="text-[13px] font-normal text-muted-foreground">kWh</span></div>
            <div v-if="bd" class="mt-1 text-xs text-muted-foreground">总用电 − 分项合计（没装分表的部分）</div>
          </template>
        </div>
        <div :class="cn(CARD, 'p-4 max-[600px]:p-3')" data-testid="kpi-mom">
          <div class="text-[13px] text-muted-foreground">环比（上一个同长周期）</div>
          <div class="mt-1 flex items-center gap-1 text-2xl font-semibold tabular-nums max-[600px]:text-xl">
            <template v-if="change"><component :is="change.pct >= 0 ? ArrowUpRight : ArrowDownRight" class="size-5" />{{ (change.pct >= 0 ? '+' : '') + fmtPct(change.pct) }}</template><template v-else>—</template>
          </div>
          <div v-if="bd" class="mt-1 text-xs text-muted-foreground">上期 {{ fmtKwh(bd.prev.total_kwh) }} kWh<template v-if="change?.rough">，数据不全，仅供参考</template></div>
        </div>
      </div>

      <!-- 环形图 + 表格（手机上图在上、列表在下，一层层点进去） -->
      <section :class="cn(CARD, 'min-w-0 p-4 max-[600px]:p-3')" aria-label="分项占比">
        <div class="mb-3 flex flex-wrap items-center gap-x-3 gap-y-2">
          <h2 class="text-base font-semibold">分项占比</h2>
          <div class="inline-flex items-center rounded-lg bg-muted p-0.75 text-muted-foreground" role="group" aria-label="切分方式">
            <button v-for="[k, l] in [['category', '按分类'], ['area', '按区域']]" :key="k" type="button" :data-testid="`em-${k}`" :aria-pressed="mode === k" :class="cn(SEG, mode === k ? SEG_ON : 'hover:text-foreground')" @click="mode = k">{{ l }}</button>
          </div>
          <nav class="flex flex-wrap items-center gap-1 text-[13px]" aria-label="下钻位置" data-testid="energy-crumbs">
            <template v-for="(l, i) in stack" :key="i">
              <ChevronRight v-if="i" class="size-3.5 text-muted-foreground" />
              <button v-if="i < stack.length - 1" type="button" class="min-h-10 min-w-10 rounded px-1.5 text-primary hover:underline" :data-testid="`crumb-${i}`" @click="back(i)">{{ l.label }}</button>
              <span v-else class="px-1.5 font-medium" :data-testid="`crumb-${i}`">{{ l.label }}</span>
            </template>
          </nav>
        </div>
        <div v-if="bdLoading && !bd" class="py-10 text-center text-[13px] text-muted-foreground">加载中…</div>
        <div v-else-if="bd && !list.length" class="py-10 text-center text-[13px] text-muted-foreground">这一层没有电表</div>
        <div v-else-if="bd" class="grid items-start gap-4 min-[1001px]:grid-cols-[300px_minmax(0,1fr)]">
          <div class="mx-auto h-60 w-full max-w-[300px]"><EnergyChart :build="donut" label="分项占比环形图" @pick="onPick" /></div>
          <ul :class="cn('flex min-w-0 flex-col divide-y', bdLoading && 'pointer-events-none opacity-60')" :aria-busy="bdLoading" data-testid="energy-rows">
            <li v-for="(r, i) in list" :key="r.key" :data-row="r.key">
              <component :is="linkOf(r) ? 'router-link' : canGo(r) ? 'button' : 'div'" v-bind="linkOf(r) ? { to: linkOf(r) } : canGo(r) ? { type: 'button' } : {}"
                         :class="cn('flex min-h-11 w-full items-center gap-3 px-1 py-2 text-left', (linkOf(r) || canGo(r)) && 'rounded-md hover:bg-muted/60')" @click="canGo(r) && go(r)">
                <span class="size-2.5 shrink-0 rounded-full" :style="{ background: swatch(r, i) }" />
                <span class="min-w-0 flex-1">
                  <span class="block truncate font-medium">{{ r.name }}</span>
                  <span class="mt-0.5 flex flex-wrap gap-1 empty:hidden">
                    <span v-for="t in tags(r)" :key="t.kind" :class="cn('rounded border px-1.5 text-xs', TAG[t.kind])" :data-testid="`tag-${t.kind}`">{{ t.text }}</span>
                    <span v-if="isDevice && r.device_code == null" class="text-xs text-muted-foreground">电表 {{ r.meter_code }}</span>
                  </span>
                </span>
                <span class="shrink-0 text-right tabular-nums">
                  <span v-if="r.key === UNCLASSIFIED && r.state !== 'ok'" :class="cn('text-[13px]', r.state === 'over' ? 'text-destructive' : 'text-muted-foreground')">{{ ROW_UNC[r.state] }}</span>
                  <template v-else><span class="font-medium">{{ fmtKwh(r.kwh) }}</span> <span class="text-xs text-muted-foreground">kWh</span></template>
                  <span class="block text-xs text-muted-foreground">{{ isDevice ? `平均 ${r.avg_kw == null ? '—' : fmtKwh(r.avg_kw)} kW` : fmtPct(r.share) }}</span>
                </span>
                <ChevronRight v-if="linkOf(r) || canGo(r)" class="size-4 shrink-0 text-muted-foreground" />
              </component>
            </li>
          </ul>
        </div>
        <p v-if="isDevice && bd" class="mt-2 text-xs text-muted-foreground">点一行看这块表的历史曲线</p>
      </section>

      <!-- 按日 / 按小时堆叠柱 -->
      <section :class="cn(CARD, 'min-w-0 p-4 max-[600px]:p-3')" aria-label="用电趋势">
        <h2 class="mb-2 text-base font-semibold">{{ trendInterval(applied.key) === 'hour' ? '按小时' : '按日' }}用电</h2>
        <div v-if="trErr" :class="cn('rounded-lg border px-3 py-2 text-[13px]', NOTE.error)" role="alert">{{ trErr }}</div>
        <div v-else-if="trLoading && !tr" class="py-10 text-center text-[13px] text-muted-foreground">加载中…</div>
        <div v-else-if="tr" class="h-72 w-full" data-testid="energy-trend" :data-start="tr.start"><EnergyChart :build="bars" label="分项用电堆叠柱" /></div>
      </section>
    </template>
  </main>
</template>
