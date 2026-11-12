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

echarts.use([LineChart, GridComponent, TooltipComponent, MarkAreaComponent, MarkLineComponent, CanvasRenderer])
const route = useRoute()
const STATUS = [['active', '当前'], ['unacked', '未确认'], ['history', '历史'], ['all', '全部']]
const SINCE = [['1', '今天'], ['7', '近 7 天'], ['30', '近 30 天']]
const status = ref('active')
const scope = ref('current')          // current = 页头所选站；all = 全部可见站
const sevs = ref([])
const since = ref('7')
const data = ref(null)
const err = ref('')
const selId = ref(route.query.id ? String(route.query.id) : null)
const detail = ref(null)
const checked = ref(new Set())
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
    if (!selId.value && r.items.length && window.innerWidth > 1100) selId.value = r.items[0].id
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
watch([status, scope, sevs, since], () => { offset.value = 0; checked.value = new Set(); load() }, { deep: true })
watch(stationId, () => { dgen++; selId.value = null; detail.value = null; checked.value = new Set(); offset.value = 0; load() })
watch(selId, loadDetail)
watch(theme, () => nextTick(() => { disposeChart(); draw() }))
onMounted(() => { load(); loadDetail(); timer = setInterval(() => { load(); if (detail.value?.active) loadDetail() }, 10000) })
onBeforeUnmount(() => { clearInterval(timer); gen++; dgen++; disposeChart() })

const items = computed(() => data.value?.items || [])
const counts = computed(() => data.value?.counts)
const ackable = computed(() => items.value.filter((a) => !a.acked && a.can_ack))
const hhmmss = (iso) => (iso ? iso.slice(11, 19) : '')
const md = (iso) => (iso ? iso.slice(5, 10) : '')
function toggleSev(s) { sevs.value = sevs.value.includes(s) ? sevs.value.filter((x) => x !== s) : [...sevs.value, s] }
function toggleCheck(id) { const s = new Set(checked.value); s.has(id) ? s.delete(id) : s.add(id); checked.value = s }
function select(a) {
  selId.value = a.id
  if (window.innerWidth <= 1100) nextTick(() => detailEl.value?.scrollIntoView({ behavior: 'smooth', block: 'start' }))
}
async function ack(ids, confirmMany = false) {
  if (!ids.length) return
  if (confirmMany && !window.confirm(`确认这 ${ids.length} 条告警？确认只表示「已看到」，不会关闭告警；会记录确认人和时间。`)) return
  busyAck.value = true
  try {
    const r = await ackAlarms(ids)
    if (r.skipped?.length) err.value = `${r.skipped.length} 条没有确认权限（只读账号不能确认）`
    checked.value = new Set()
    await load()
    if (selId.value) loadDetail()
    refreshNow()
  } catch (e) { err.value = `确认失败（${e.message}）` } finally { busyAck.value = false }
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
  <main class="page">
    <div class="pg-head">
      <h1>告警</h1>
      <span class="seg" role="group" aria-label="状态"><button v-for="[k, l] in STATUS" :key="k" type="button" :class="{ on: status === k }" @click="status = k">{{ l }}</button></span>
      <span class="sp"></span>
      <span v-if="counts" class="pg-sub">进行中 <b class="num">{{ counts.active }}</b> · 未确认 <b class="num">{{ counts.unacked }}</b>（其中已恢复 {{ counts.ended_unacked }}）· 今日 <b class="num">{{ counts.today }}</b></span>
    </div>
    <div class="bar al-filters" role="toolbar" aria-label="筛选">
      <select v-if="multi" v-model="scope" class="sel" aria-label="站点"><option value="current">当前站：{{ stName }}</option><option value="all">全部可见站点（{{ stations?.stations?.length }}）</option></select>
      <button type="button" class="chip" :class="{ on: !sevs.length }" @click="sevs = []">全部级别</button>
      <button v-for="s in ['critical', 'warning', 'info']" :key="s" type="button" class="chip" :class="{ on: sevs.includes(s) }" @click="toggleSev(s)">
        <span class="sev" :class="`sev-${s}`"><i aria-hidden="true"></i>{{ SEV[s] }}</span><b v-if="counts && status === 'active'">{{ counts.active_by_severity[s] }}</b></button>
      <select v-if="status !== 'active'" v-model="since" class="sel" aria-label="时间"><option v-for="[k, l] in SINCE" :key="k" :value="k">{{ l }}</option></select>
    </div>
    <div v-if="err" class="err-line" role="alert">{{ err }}</div>

    <div class="split">
      <section class="panel">
        <div class="ph"><h2>告警列表</h2><span class="ph-sub">进行中置顶，其余按开始时间倒序 · {{ data ? `共 ${data.total} 条` : '' }}</span>
          <button v-if="ackable.length" type="button" class="btn ph-link d-only" :disabled="busyAck || !checked.size" @click="ack([...checked], true)">批量确认（{{ checked.size }}）</button></div>
        <div class="alist" role="list">
          <div v-if="items.length" class="ar head" aria-hidden="true"><span><input type="checkbox" :checked="ackable.length && checked.size === ackable.length" :disabled="!ackable.length"
            @click.stop="checked = checked.size === ackable.length ? new Set() : new Set(ackable.map((a) => a.id))"></span><span>开始 – 恢复</span><span>级别</span><span>告警</span><span>站点</span><span>状态</span><span>确认</span></div>
          <div v-for="a in items" :key="a.id" class="ar" :class="{ sel: a.id === selId }" role="listitem" tabindex="0" @click="select(a)" @keydown.enter="select(a)">
            <span class="c-chk"><input v-if="!a.acked && a.can_ack" type="checkbox" :checked="checked.has(a.id)" :aria-label="`选择 ${a.title}`" @click.stop="toggleCheck(a.id)"></span>
            <span class="tm">{{ md(a.started_at) }} {{ hhmmss(a.started_at) }}<template v-if="a.ended_at"><br>– {{ md(a.ended_at) === md(a.started_at) ? '' : md(a.ended_at) + ' ' }}{{ hhmmss(a.ended_at) }}</template></span>
            <span class="c-sev"><span class="sev" :class="`sev-${a.severity}`"><i aria-hidden="true"></i>{{ SEV[a.severity] }}</span></span>
            <div class="c-main"><div class="ttl">{{ a.title }}</div><div class="ds">{{ a.desc }}</div></div>
            <span class="site">{{ a.station_name }}</span>
            <span class="c-st"><span class="ast" :class="a.active ? 'act' : 'end'"><i aria-hidden="true"></i>{{ a.active ? '进行中' : '已恢复' }}</span><span class="c-dur pg-sub">{{ a.active ? '已' : '' }}持续 {{ fmtDur(a.duration_s) }}</span></span>
            <span class="c-ack"><span v-if="a.acked" class="ack-tag">已确认</span><span v-else class="ack-need">未确认</span></span>
          </div>
          <div v-if="data && !items.length" class="awaiting al-empty">
            <template v-if="status === 'active'">当前没有进行中的告警<template v-if="counts?.ended_unacked"> · {{ counts.ended_unacked }} 条已恢复待确认 <button type="button" class="btn" @click="status = 'unacked'">查看 ›</button></template></template>
            <template v-else>没有符合条件的告警</template></div>
          <div v-if="!data && !err" class="awaiting"><i aria-hidden="true"></i>加载中</div>
        </div>
        <div v-if="data && data.total > LIMIT" class="pager">
          <button type="button" class="btn" :disabled="offset === 0" @click="offset -= LIMIT; load()">上一页</button>
          <span>{{ offset + 1 }}–{{ Math.min(offset + LIMIT, data.total) }} / {{ data.total }}</span>
          <button type="button" class="btn" :disabled="offset + LIMIT >= data.total" @click="offset += LIMIT; load()">下一页</button>
        </div>
      </section>

      <section ref="detailEl" class="panel" aria-label="告警详情">
        <div class="ph"><h2>告警详情</h2><span class="ph-sub">{{ detail && !detail.error ? '' : '点列表行查看' }}</span></div>
        <div v-if="detail?.error" class="err-line">详情加载失败（{{ detail.error }}）</div>
        <template v-else-if="detail">
          <div class="ad-head"><span class="sev" :class="`sev-${detail.severity}`"><i aria-hidden="true"></i>{{ SEV[detail.severity] }}</span><b>{{ detail.title }}</b>
            <span class="ast" :class="detail.active ? 'act' : 'end'"><i aria-hidden="true"></i>{{ detail.active ? '进行中' : '已恢复' }}</span></div>
          <dl class="kv">
            <dt>站点</dt><dd>{{ detail.station_name }}</dd>
            <dt>规则</dt><dd>{{ detail.rule_name }}<span v-if="detail.subject" class="pg-sub"> · {{ detail.subject }}</span></dd>
            <dt>条件</dt><dd>{{ detail.rule_text || '—' }}</dd>
            <dt>说明</dt><dd>{{ detail.desc }}</dd>
            <dt>开始</dt><dd class="num">{{ cst(Date.parse(detail.started_at)) }}</dd>
            <dt>{{ detail.active ? '已持续' : '恢复' }}</dt><dd class="num">{{ detail.active ? fmtDur(detail.duration_s) : `${cst(Date.parse(detail.ended_at))}（持续 ${fmtDur(detail.duration_s)}）` }}</dd>
            <dt>确认</dt><dd>{{ detail.acked ? `${detail.acked_by || '（未记录确认人）'} · ${cst(Date.parse(detail.acked_at))}` : '未确认' }}</dd>
          </dl>
          <div class="ad-sec"><b>触发前后曲线</b><span v-if="detail.series?.length" class="pg-sub">{{ detail.series[0].device_name === '全站（各电表之和）' ? '' : detail.series[0].device_name + ' · ' }}{{ detail.series[0].name }} · 前 30 min 至恢复后 10 min · {{ detail.window.bucket_label }}</span>
            <router-link v-if="detail.points?.length" class="ph-link" :to="{ path: '/history', query: { points: detail.points.join(','), range: '24h' } }">在历史曲线中打开 ›</router-link></div>
           <p v-if="detail.series?.length" class="note">红色竖线 = 告警开始{{ detail.ended_at ? '、灰色竖线 = 恢复' : '' }}，浅色底 = 告警持续时段，灰底 = 无数据</p>
          <div v-show="detail.series?.length" ref="el" class="achart" role="img" :aria-label="`${detail.title} 触发前后曲线`"></div>
          <p v-if="!detail.series?.length" class="note">这条告警没有对应的测点曲线。</p>
          <div class="bar" style="margin-top:12px">
            <button v-if="!detail.acked && detail.can_ack" type="button" class="btn pri" :disabled="busyAck" @click="ack([detail.id])">确认告警</button>
            <span v-else-if="!detail.can_ack" class="pg-sub">只读账号不能确认</span>
            <router-link class="btn" to="/realtime">查看实时监控</router-link>
          </div>
        </template>
        <div v-else class="awaiting">选择一条告警</div>
      </section>
    </div>
    <p class="note">防抖：「压力带偏宽」「加卸载频繁」条件需持续 5 min 才开告警，回落到恢复阈值以下（0.07 MPa / 10 次/h）并持续 2 min 才恢复；其余规则见详情「条件」。恢复后 10 min 内同一对象再次触发，重新打开原告警，不新增一条。确认只表示已看到，不关闭告警。时间为北京时间。</p>
  </main>
</template>
