<script setup>
// 告警：当前（未恢复）/ 未确认 / 历史 / 全部 + 站点（默认跟随页头所选站，可选全部可见站）/ 级别 / 时间筛选；确认（单条 + 批量，
// 批量二次确认）；详情带触发前后曲线（开始前 30 min 到恢复后 10 min）。计数来自后端独立 count 查询，页头、底栏、列表同一套。
// 防抖规则（最短持续时间 + 滞回 + 10 min 内复发合并）在详情「规则」行写明。设计稿 design/monitoring/alarms.html + Fable 修订 v2。
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { useRoute } from 'vue-router'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, MarkAreaComponent, MarkLineComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { stationId, stations, refreshNow } from '../store.js'
import { getAlarms, getAlarm, ackAlarms } from '../api/client.js'
import { theme } from '../theme.js'
import { cssVar } from '../format.js'
import { SEV, fmtNum, fmtDur, cst } from '../monitor.js'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { TriangleAlert, CircleAlert, Info, ChevronRight } from '@lucide/vue'
import AlarmTable from '../components/kd/AlarmTable.vue'
import PageHeader from '../components/kd/PageHeader.vue'

echarts.use([LineChart, GridComponent, TooltipComponent, MarkAreaComponent, MarkLineComponent, CanvasRenderer])
const route = useRoute()
const STATUS = [['active', '当前'], ['unacked', '未确认'], ['history', '历史'], ['all', '全部']]
const SINCE = [['1', '今天'], ['7', '近 7 天'], ['30', '近 30 天']]
// 管理平台运营概览跳过来带 ?status=all&since=30&severity=critical&scope=all（station 由 store.js 处理）
const Q = route.query
const status = ref(['active', 'unacked', 'history', 'all'].includes(Q.status) ? Q.status : 'active')
const scope = ref(Q.scope === 'all' ? 'all' : 'current')          // current = 页头所选站；all = 全部可见站
const sevs = ref(String(Q.severity || '').split(',').filter((v) => ['critical', 'warning', 'info'].includes(v)))
const since = ref(['1', '7', '30'].includes(Q.since) ? Q.since : '7')
const data = ref(null)
const err = ref('')
const selId = ref(route.query.id ? String(route.query.id) : null)
const detail = ref(null)
const busyAck = ref(false)
const offset = ref(0)
const LIMIT = 100
const el = ref(null)
const detailEl = ref(null)
let chart = null, ro = null, timer = null, gen = 0, dgen = 0

const multi = computed(() => (stations.value?.stations || []).length > 1)
const stName = computed(() => (stations.value?.stations || []).find((x) => x.id === stationId.value)?.name || '')
function sinceMs() {
  const d = new Date()
  const today = Date.parse(cst(d.getTime()).slice(0, 10) + 'T00:00:00+08:00')
  return today - (Number(since.value) - 1) * 86400000
}
async function load() {
  if (stationId.value == null) return
  const my = ++gen
  try {
    const r = await getAlarms({ station_id: scope.value === 'all' ? 'all' : stationId.value, status: status.value,
      severity: sevs.value.join(','), since: status.value === 'active' ? null : sinceMs(), limit: LIMIT, offset: offset.value })
    if (my !== gen) return
    data.value = r
    err.value = ''
    if (!selId.value && r.items.length && window.innerWidth > WIDE) selId.value = r.items[0].id
  } catch (e) { if (my === gen) err.value = `告警加载失败（${e.message}）` }
}
async function loadDetail() {
  const id = selId.value
  const my = ++dgen          // 先作废旧请求，再判断（Codex 15：清空选择后旧详情不能回填）
  if (!id) { detail.value = null; return }
  try {
    const d = await getAlarm(id)
    if (my !== dgen) return
    detail.value = d
    await nextTick()
    draw()
  } catch (e) { if (my === dgen) detail.value = { error: e.message } }
}
watch([status, scope, sevs, since], () => { offset.value = 0; load() }, { deep: true })
watch(stationId, () => { dgen++; selId.value = null; detail.value = null; offset.value = 0; load() })
watch(selId, loadDetail)
watch(theme, () => nextTick(() => { disposeChart(); draw() }))
onMounted(() => { load(); loadDetail(); timer = setInterval(() => { load(); if (detail.value?.active) loadDetail() }, 10000) })
onBeforeUnmount(() => { clearInterval(timer); gen++; dgen++; disposeChart() })

const items = computed(() => data.value?.items || [])
const counts = computed(() => data.value?.counts)
// 复用总览告警表：列表字段 started_at → time；没有 subject 的列表不显示「设备 / 测点」列
const rows = computed(() => items.value.map((a) => ({ ...a, time: a.started_at })))
const hideCols = computed(() => (items.value.some((a) => a.subject) ? [] : ['dev']))
const crumbs = computed(() => (stations.value?.stations || []).find((x) => x.id === stationId.value)?.path?.slice(1) || [])
const SEVI = { critical: { icon: TriangleAlert, cls: 'text-destructive' }, warning: { icon: CircleAlert, cls: 'text-warning' }, info: { icon: Info, cls: 'text-muted-foreground' } }
const CARD = 'rounded-xl border bg-card text-card-foreground shadow-xs'
const LINK = 'inline-flex h-7 shrink-0 items-center gap-1 rounded-md px-2 text-xs font-medium hover:bg-accent [&_svg]:size-3'
const SEL = 'h-8 gap-1.5 px-2.5 text-[13px] max-[600px]:w-full'
const CHIP = 'inline-flex h-8 items-center gap-1.5 rounded-md border border-input px-2.5 text-[13px] font-medium whitespace-nowrap shadow-xs transition-colors hover:bg-accent dark:bg-input/[0.13]'
const CHIP_ON = 'border-primary bg-primary text-primary-foreground hover:bg-primary/90 dark:bg-primary [&_svg]:text-current'
const WIDE = 1280 // 宽于此左右分栏，否则详情排在列表下方
const hhmmss = (iso) => (iso ? iso.slice(11, 19) : '')
const md = (iso) => (iso ? iso.slice(5, 10) : '')
function toggleSev(s) { sevs.value = sevs.value.includes(s) ? sevs.value.filter((x) => x !== s) : [...sevs.value, s] }
function select(a) {
  selId.value = a.id
  if (window.innerWidth <= WIDE) nextTick(() => detailEl.value?.scrollIntoView({ behavior: 'smooth', block: 'start' }))
}
async function ack(ids) {
  if (!ids.length) return
  busyAck.value = true
  try {
    const r = await ackAlarms(ids)
    if (r.skipped?.length) err.value = `${r.skipped.length} 条没有确认权限（巡查员不能确认告警）`
    await load()
    if (selId.value) loadDetail()
    refreshNow()
  } catch (e) { err.value = `确认失败（${e.message}）` } finally { busyAck.value = false }
}

// 批量二次确认：shadcn Dialog（模态；滚动锁走 base.css 8b 段修法，打开时页面不跳）。resolve(true/false)
const bulkDlg = ref({ open: false, n: 0, resolve: null })
function askBulk(n) { return new Promise((resolve) => { bulkDlg.value = { open: true, n, resolve } }) }
function closeBulk(ok) { const r = bulkDlg.value.resolve; bulkDlg.value = { open: false, n: bulkDlg.value.n, resolve: null }; r?.(ok) }
// 表格批量确认：二次确认；取消返回 null（保留选中），请求失败返回全部 id（保留选中）
async function bulkAck(list) {
  const ids = list.map((a) => a.id)
  err.value = ''
  if (!ids.length || !(await askBulk(ids.length))) return null
  try { await ack(ids); return err.value.startsWith('确认失败') ? ids : [] } catch { return ids }
}

function disposeChart() { ro?.disconnect(); ro = null; chart?.dispose(); chart = null }
function draw() {
  const d = detail.value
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
  <main class="ui-scope flex min-w-0 flex-col gap-4 px-6 pb-8 pt-5 text-sm text-foreground max-[600px]:gap-3 max-[600px]:px-3 max-[600px]:pt-3">
    <PageHeader :crumbs="crumbs" current="告警" title="告警">
      <template v-if="counts" #desc>进行中 <b class="font-semibold text-foreground tabular-nums">{{ counts.active }}</b> · 未确认 <b class="font-semibold text-foreground tabular-nums">{{ counts.unacked }}</b>（其中已恢复 {{ counts.ended_unacked }}）· 今日 <b class="font-semibold text-foreground tabular-nums">{{ counts.today }}</b></template>
      <div class="inline-flex h-8 items-center rounded-lg bg-muted p-0.75 text-muted-foreground" role="group" aria-label="状态">
        <button v-for="[k, l] in STATUS" :key="k" type="button" :aria-pressed="status === k" @click="status = k"
                :class="cn('inline-flex h-full items-center rounded-md px-2.5 text-[13px] font-medium whitespace-nowrap transition-colors', status === k ? 'bg-background text-foreground shadow-sm dark:bg-input/[0.13]' : 'hover:text-foreground')">{{ l }}</button>
      </div>
    </PageHeader>
    <div v-if="err" class="rounded-lg border border-destructive/30 bg-destructive/7 px-3 py-2 text-[13px] text-destructive" role="alert">{{ err }}</div>

    <div class="grid items-start gap-4 min-[1281px]:grid-cols-[minmax(0,1fr)_400px]">
      <section :class="cn(CARD, 'min-w-0 p-4 max-[600px]:p-3')" aria-label="告警列表">
        <div class="mb-3 flex flex-wrap items-baseline gap-x-2.5 gap-y-1"><h2 class="text-base font-semibold">告警列表</h2>
          <span class="text-[13px] text-muted-foreground">默认进行中置顶、其余按开始时间倒序；点表头在已加载的 {{ items.length }} 条内排序</span></div>
        <div v-if="!data && !err" class="py-10 text-center text-[13px] text-muted-foreground">加载中…</div>
        <!-- 列定义在 AlarmTable 建表时固定：站点列 / 隐藏列变化时用 key 重建 -->
        <AlarmTable v-else :key="`${scope}|${hideCols.join()}`" :alarms="rows" :page-size="20" :filters="false" :show-station="scope === 'all'" :hide="hideCols" :default-sort="[]" clickable :sel-key="`${stationId}|${status}|${[...sevs].join()}|${since}`"
                    :selected-id="selId" :total="data?.total" :bulk-ack="bulkAck" :ack-busy="busyAck" @select="select" @ack="(a) => ack([a.id])">
          <template #toolbar>
            <Select v-if="multi" v-model="scope"><SelectTrigger size="sm" :class="SEL" aria-label="站点"><SelectValue /></SelectTrigger><SelectContent position="popper" class="z-[80]"><SelectItem value="current">当前站：{{ stName }}</SelectItem><SelectItem value="all">全部可见站点（{{ stations?.stations?.length }}）</SelectItem></SelectContent></Select>
            <div class="inline-flex flex-wrap items-center gap-1.5" role="group" aria-label="级别">
              <button type="button" :aria-pressed="!sevs.length" :class="cn(CHIP, !sevs.length && CHIP_ON)" @click="sevs = []">全部级别</button>
              <button v-for="k in ['critical', 'warning', 'info']" :key="k" type="button" :aria-pressed="sevs.includes(k)" :class="cn(CHIP, sevs.includes(k) && CHIP_ON)" @click="toggleSev(k)">
                <component :is="SEVI[k].icon" :class="cn('size-3.5', SEVI[k].cls)" />{{ SEV[k] }}<b v-if="counts && status === 'active'" class="font-semibold tabular-nums">{{ counts.active_by_severity[k] }}</b></button>
            </div>
            <Select v-if="status !== 'active'" v-model="since"><SelectTrigger size="sm" :class="SEL" aria-label="时间"><SelectValue /></SelectTrigger><SelectContent position="popper" class="z-[80]"><SelectItem v-for="[k, l] in SINCE" :key="k" :value="k">{{ l }}</SelectItem></SelectContent></Select>
          </template>
          <template #empty>
            <template v-if="status === 'active'">当前没有进行中的告警<template v-if="counts?.ended_unacked"> · {{ counts.ended_unacked }} 条已恢复待确认
              <Button variant="outline" size="sm" class="ml-1 h-8 min-h-8" @click="status = 'unacked'">查看<ChevronRight /></Button></template></template>
            <template v-else>没有符合条件的告警</template>
          </template>
        </AlarmTable>
        <div v-if="data && data.total > LIMIT" class="mt-3 flex items-center justify-center gap-3 border-t pt-3 text-[13px] text-muted-foreground">
          <Button variant="outline" size="sm" :disabled="offset === 0" @click="offset -= LIMIT; load()">上一批</Button>
          <span class="tabular-nums">第 {{ offset + 1 }}–{{ Math.min(offset + LIMIT, data.total) }} 条 / 共 {{ data.total }} 条</span>
          <Button variant="outline" size="sm" :disabled="offset + LIMIT >= data.total" @click="offset += LIMIT; load()">下一批</Button>
        </div>
      </section>

      <section ref="detailEl" :class="cn(CARD, 'min-w-0 scroll-mt-4 p-4 max-[600px]:p-3')" aria-label="告警详情">
        <div class="mb-3 flex flex-wrap items-baseline gap-x-2.5"><h2 class="text-base font-semibold">告警详情</h2>
          <span v-if="!detail || detail.error" class="text-[13px] text-muted-foreground">点列表行查看</span></div>
        <div v-if="detail?.error" class="text-[13px] text-destructive">详情加载失败（{{ detail.error }}）</div>
        <template v-else-if="detail">
          <div class="mb-3 flex flex-wrap items-center gap-2.5">
            <span class="inline-flex items-center gap-1.5 text-[13px]"><component :is="(SEVI[detail.severity] || SEVI.info).icon" :class="cn('size-3.5', (SEVI[detail.severity] || SEVI.info).cls)" />{{ SEV[detail.severity] }}</span>
            <b class="text-[15px] font-semibold">{{ detail.title }}</b>
            <span :class="cn('inline-flex h-[22px] items-center gap-1.5 rounded-sm border px-2 text-xs font-medium', detail.active && 'border-destructive/30 text-destructive')">
              <span :class="cn('size-1.5 rounded-full', detail.active ? 'bg-destructive' : 'bg-muted-foreground')" />{{ detail.active ? '进行中' : '已恢复' }}</span>
          </div>
          <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3.5 gap-y-1.5 text-[13px] [&_dd]:m-0 [&_dd]:min-w-0 [&_dt]:whitespace-nowrap [&_dt]:text-muted-foreground">
            <dt>站点</dt><dd>{{ detail.station_name }}</dd>
            <dt>规则</dt><dd>{{ detail.rule_name }}<span v-if="detail.subject" class="text-muted-foreground"> · {{ detail.subject }}</span></dd>
            <dt>条件</dt><dd>{{ detail.rule_text || '—' }}</dd>
            <dt>说明</dt><dd>{{ detail.desc }}</dd>
            <dt>开始</dt><dd class="tabular-nums">{{ cst(Date.parse(detail.started_at)) }}</dd>
            <dt>{{ detail.active ? '已持续' : '恢复' }}</dt><dd class="tabular-nums">{{ detail.active ? fmtDur(detail.duration_s) : `${cst(Date.parse(detail.ended_at))}（持续 ${fmtDur(detail.duration_s)}）` }}</dd>
            <dt>确认</dt><dd>{{ detail.acked ? `${detail.acked_by || '（未记录确认人）'} · ${cst(Date.parse(detail.acked_at))}` : '未确认' }}</dd>
          </dl>
          <div class="mt-4 mb-1 flex flex-wrap items-baseline gap-x-2 gap-y-1"><b class="text-[13px] font-semibold">触发前后曲线</b>
            <span v-if="detail.series?.length" class="text-xs text-muted-foreground">{{ detail.series[0].device_name === '全站（各电表之和）' ? '' : detail.series[0].device_name + ' · ' }}{{ detail.series[0].name }} · 前 30 min 至恢复后 10 min · {{ detail.window.bucket_label }}</span>
            <router-link v-if="detail.points?.length" :class="cn(LINK, 'ml-auto -mr-2')" :to="{ path: '/history', query: { points: detail.points.join(','), range: '24h' } }">在历史曲线中打开<ChevronRight /></router-link></div>
          <p v-if="detail.series?.length" class="text-xs text-muted-foreground">红色竖线 = 告警开始{{ detail.ended_at ? '、灰色竖线 = 恢复' : '' }}，浅色底 = 告警持续时段，灰底 = 无数据</p>
          <div v-show="detail.series?.length" ref="el" class="h-[220px]" role="img" :aria-label="`${detail.title} 触发前后曲线`"></div>
          <p v-if="!detail.series?.length" class="text-xs text-muted-foreground">这条告警没有对应的测点曲线。</p>
          <div class="mt-3 flex flex-wrap items-center gap-2">
            <Button v-if="!detail.acked && detail.can_ack" size="sm" :disabled="busyAck" @click="ack([detail.id])">确认告警</Button>
            <span v-else-if="!detail.can_ack" class="text-[13px] text-muted-foreground">巡查员不能确认告警</span>
            <Button variant="outline" size="sm" as-child><router-link to="/realtime">查看实时监控</router-link></Button>
          </div>
        </template>
        <div v-else class="py-10 text-center text-[13px] text-muted-foreground">选择一条告警</div>
      </section>
    </div>
    <p class="text-xs leading-relaxed text-muted-foreground">防抖：「压力带偏宽」「加卸载频繁」条件需持续 5 min 才开告警，回落到恢复阈值以下（0.07 MPa / 10 次/h）并持续 2 min 才恢复；其余规则见详情「条件」。恢复后 10 min 内同一对象再次触发，重新打开原告警，不新增一条。确认只表示已看到，不关闭告警。时间为北京时间。</p>
    <Dialog :open="bulkDlg.open" @update:open="(v) => { if (!v) closeBulk(false) }">
      <DialogContent class="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>确认 {{ bulkDlg.n }} 条告警？</DialogTitle>
          <DialogDescription>确认只表示「已看到」，不会关闭告警；会记录确认人和时间。</DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" @click="closeBulk(false)">取消</Button>
          <Button @click="closeBulk(true)">确认 {{ bulkDlg.n }} 条</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  </main>
</template>
