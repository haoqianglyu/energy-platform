<script setup>
// 诊断报告 · 日报（设计稿 A-report + C 版「今天发生了什么」时间线）。
// 数字由平台计算（kpis / 曲线 / 告警回顾），文字由 AI 撰写（结论、原因、建议）；导出 PDF 走浏览器打印。
// 站点未启用 AI（enabled=false，如冷站）→ 仍显示原「规划中」页。
import { computed, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { overview, stationId, stations } from '../store.js'
import { getAiLatest, getAiDaily, getHistory, getRuns, POINT } from '../api/client.js'
import { dayLabel, startsByHour, groupTimeline, savingText, unverifiedFor, LEVEL_CLS, evText, aiHhmm, cleanEvidence } from '../ai.js'
import { STATION_TZ } from '../format.js'
import Planned from './Planned.vue'
import AiMark from '../components/ai/AiMark.vue'
import AiText from '../components/ai/AiText.vue'
import AiFeedback from '../components/ai/AiFeedback.vue'
import '../styles/ai.css'

const route = useRoute()
const router = useRouter()
const enabled = ref(null)          // null = 还不知道
const daily = shallowRef(null)
const err = ref('')
const hist = shallowRef(null)
const runs = shallowRef(null)
const ymd = (t) => new Intl.DateTimeFormat('en-CA', { timeZone: STATION_TZ, year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date(t))
const today = ref(ymd(Date.now()))
const rep = computed(() => daily.value?.report || null)
const date = computed(() => route.query.date || daily.value?.date || rep.value?.date || null)
const days = computed(() => (daily.value?.index || []).map((it) => dayLabel(it, today.value)))
const stationName = computed(() => (stations.value?.stations || []).find((s) => s.id === stationId.value)?.name || overview.value?.site?.name || '')
const isDraft = computed(() => date.value === today.value)

let gen = 0
async function load() {
  const sid = stationId.value, my = ++gen
  if (sid == null) return
  err.value = ''
  try {
    if (enabled.value == null) {
      const l = await getAiLatest(sid)
      if (my !== gen) return
      enabled.value = !!l.enabled
    }
    if (!enabled.value) return
    const d = await getAiDaily(sid, route.query.date || undefined)
    if (my !== gen) return
    daily.value = d
    loadCharts(sid, d.date || d.report?.date, my)
  } catch (e) { if (my === gen) err.value = e.message }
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
  ...g, cls: g.level, span: g.end !== g.time ? g.end : '',
  title: g.events.length === 1 ? tlText(g.title) : `${g.title}（${g.events.length} 条告警）`,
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
const durText = (s) => (s == null ? '—' : s < 120 ? `${Math.round(s)} s` : `${Math.round(s / 60)} min`)
const alarms = computed(() => rep.value?.alarm_review || [])
const basis = computed(() => (rep.value?.basis || []).filter((b) => b?.label))
const genAt = computed(() => aiHhmm(rep.value?.created_at))
const range = computed(() => rep.value?.range || (rep.value?.period_start ? `${aiHhmm(rep.value.period_start)}–${aiHhmm(rep.value.period_end)}` : ''))
function exportPdf() { window.print() }
// 总览「导出日报」：/report?print=1 → 日报和曲线取到后（最多等 4 s）弹打印，再把 print 参数去掉
let printT = null
watch(daily, (d) => {
  if (!d || route.query.print !== '1') return
  clearTimeout(printT)
  const t0 = Date.now()
  const go = () => {
    if ((!hist.value || !runs.value) && Date.now() - t0 < 4000) { printT = setTimeout(go, 200); return }
    const { print, ...q } = route.query
    router.replace({ query: q })
    setTimeout(exportPdf, 300)
  }
  printT = setTimeout(go, 200)
})
</script>

<template>
  <Planned v-if="enabled === false" />
  <div v-else class="rpt" :aria-busy="!daily && !err">
    <aside>
      <div class="rp-seg" role="tablist"><span class="on" role="tab" aria-selected="true">日报</span><span title="规划中">周报</span><span title="规划中">诊断报告</span></div>
      <p class="ai-muted" style="font-size:11px;margin:-8px 0 12px 2px">周报、诊断报告规划中</p>
      <ul class="rp-days">
        <li v-for="d in days" :key="d.date"><button type="button" :class="{ on: d.date === date }" :aria-current="d.date === date ? 'page' : null" @click="pick(d.date)"><span>{{ d.label }}</span><small>{{ d.sub }}</small></button></li>
      </ul>
    </aside>

    <article class="rp-doc">
      <p v-if="err" class="rp-empty">日报没有取到（{{ err }}），稍后自动重试或刷新页面。</p>
      <p v-else-if="daily && !rep" class="rp-empty">这一天还没有日报。日报每天 {{ daily?.schedule?.daily_at || '07:00' }} 起草，巡检有结果后生成。</p>
      <template v-else-if="rep">
        <div class="rp-h">
          <div><h1>{{ stationName }} · 日报 {{ date }}</h1>
            <div class="sub"><span class="ai-draft"><AiMark label="" style="color:inherit;font-weight:400" />AI 起草</span>
              <span v-if="range">统计区间 <span class="num">{{ range }}</span></span><span class="ai-sep">·</span>
              <span>{{ !repOk ? '未完成' : isDraft ? '草稿' : '定稿' }} · {{ genAt }} 生成</span><span class="ai-sep">·</span>
              <span>数字由平台计算，文字由 AI 撰写</span></div></div>
          <div class="act"><button type="button" class="btn" @click="exportPdf">导出 PDF</button></div>
        </div>

        <p v-if="!repOk" class="rp-warn" role="status">这份日报没有完整生成（{{ rep.status === 'failed' ? '生成失败' : rep.status === 'skipped' ? '已跳过' : '数据过期' }}<template v-if="rep.error">：{{ rep.error }}</template>），下面的内容不完整，不能当作「无异常」。</p>
        <section class="rp-sec">
          <h2>今日结论 <AiMark label="AI 撰写" /></h2>
          <p class="rp-lead"><AiText :text="rep.summary" :bad="unverifiedFor(rep, 'summary')" /></p>
        </section>

        <section v-if="kpis.length" class="rp-sec">
          <h2>关键数字</h2>
          <div class="rp-nums" :class="{ c3: kpis.length % 3 === 0 && kpis.length % 4 !== 0 }">
            <div v-for="k in kpis" :key="k.key"><label>{{ k.label }}<span v-if="k.is_estimate" class="tag-est">估算</span></label><span class="num">{{ k.v }}<small>{{ k.unit }}</small></span><p>{{ k.sub }}</p></div>
          </div>
        </section>

        <section v-if="timeline.length" class="rp-sec">
          <h2>今天发生了什么 <span class="ph-sub">按时间 · {{ timeline.length }} 件</span></h2>
          <div class="tl">
            <div v-for="(e, i) in timeline" :key="i" class="tl-ev" :class="e.cls">
              <span class="t">{{ e.time }}<small v-if="e.span">– {{ e.span }}</small></span><span class="r"><i aria-hidden="true"></i></span>
              <div class="b">
                <template v-if="e.items.length === 1"><span class="k">{{ KIND[e.kind] || e.kind }}</span>{{ e.title }}</template>
                <details v-else><summary><span class="k">{{ KIND[e.kind] || e.kind }}</span>{{ e.title }}<small>展开</small></summary><ul><li v-for="(x, j) in e.items" :key="j">{{ x }}</li></ul></details>
              </div>
            </div>
          </div>
        </section>

        <section class="rp-sec">
          <h2>今日曲线</h2>
          <div class="rp-charts">
            <div>
              <h3>储气罐压力 · 功率<span class="rp-legend"><span><i style="background:var(--q-pressure)"></i>罐压 MPa</span><span><i style="background:var(--q-power)"></i>功率</span></span></h3>
              <svg v-if="pchart" class="rp-chart" :viewBox="`0 0 ${W} ${H}`" role="img" :aria-label="`${date} 储气罐压力与总功率曲线`">
                <line v-for="t in pchart.ticks" :key="t.v" :x1="PL" :x2="W - PR" :y1="t.y" :y2="t.y" stroke="var(--gridline)" />
                <text v-for="t in pchart.ticks" :key="'l' + t.v" :x="PL - 4" :y="t.y + 3" text-anchor="end">{{ t.v }}</text>
                <template v-if="pchart.demandY != null">
                  <line :x1="PL" :x2="W - PR" :y1="pchart.demandY" :y2="pchart.demandY" stroke="var(--st-crit)" stroke-dasharray="3 3" opacity=".6" />
                  <text class="halo" :x="PL + 4" :y="pchart.demandY + 11">末端最低 {{ pchart.demand }} MPa</text>
                </template>
                <path :d="pchart.tankD" fill="none" stroke="var(--q-pressure)" stroke-width="1" />
                <line :x1="PL" :x2="W - PR" :y1="PW_BOT" :y2="PW_BOT" stroke="var(--axisline)" />
                <path :d="pchart.pwD" fill="none" stroke="var(--q-power)" stroke-width="1" />
                <text :x="PL - 4" :y="PW_TOP + 6" text-anchor="end">{{ pchart.pmax.toFixed(1) }}</text>
                <text :x="PL - 4" :y="PW_BOT" text-anchor="end">kW</text>
                <line v-if="pchart.nowX" :x1="pchart.nowX" :x2="pchart.nowX" :y1="PT" :y2="PW_BOT" stroke="var(--axisline)" stroke-dasharray="2 3" />
                <text v-for="t in xticks" :key="'x' + t.t" :x="t.x" :y="H - 4" text-anchor="middle">{{ t.t }}</text>
              </svg>
              <p v-else class="ai-muted" style="padding:40px 0">曲线加载中…</p>
            </div>
            <div>
              <h3>每小时启停次数<span v-if="schart" class="rp-legend">合计 {{ schart.total }} 次 · 最多 {{ schart.peak }} 次/h · 阈值 12 次/h</span></h3>
              <svg v-if="schart" class="rp-chart" :viewBox="`0 0 ${W} ${H}`" role="img" :aria-label="`${date} 每小时启停次数，合计 ${schart.total} 次`">
                <rect v-if="schart.futureX" :x="schart.futureX" :y="PT" :width="W - PR - schart.futureX" :height="H - 22 - PT" fill="var(--track)" opacity=".6" />
                <text v-if="schart.futureX" :x="(schart.futureX + W - PR) / 2" :y="(H - 22 + PT) / 2" text-anchor="middle">未到</text>
                <template v-for="t in schart.yt" :key="t.v"><line :x1="PL" :x2="W - PR" :y1="t.y" :y2="t.y" stroke="var(--gridline)" /><text :x="PL - 4" :y="t.y + 3" text-anchor="end">{{ t.v }}</text></template>
                <template v-for="b in schart.bars" :key="b.i"><rect v-if="!b.future && b.h > 0" :x="b.x" :y="b.y" :width="b.w" :height="b.h" :fill="b.peak ? 'var(--ink-1)' : 'var(--axisline)'" rx="1"><title>{{ String(b.i).padStart(2, '0') }}:00 · {{ b.v }} 次</title></rect><text v-if="b.peak" :x="b.x + b.w / 2" :y="b.y - 4" text-anchor="middle">{{ b.v }}</text></template>
                <text v-for="t in xticks" :key="'x' + t.t" :x="t.x" :y="H - 4" text-anchor="middle">{{ t.t }}</text>
              </svg>
              <p v-else class="ai-muted" style="padding:40px 0">曲线加载中…</p>
            </div>
          </div>
        </section>

        <section class="rp-sec">
          <h2>发现与建议 <AiMark label="AI 撰写" /><span class="tag-confirm">以下均为建议，需人工确认</span></h2>
          <p v-if="!findings.length" class="ai-muted">{{ repOk ? '今天没有需要处理的发现。' : '日报未完整生成，没有发现列表。' }}</p>
          <div v-for="f in findings" :key="f.key" class="rp-sg">
            <span class="no">{{ f.no }}</span>
            <div><h3><span class="fd-sev" :class="f.sev">{{ f.level }}</span><AiText :text="f.title" :bad="bad(f.key, 'title')" /></h3>
              <p v-if="f.evidence?.length" class="rp-ev"><template v-for="(e, j) in f.evidence" :key="e.fact"><template v-if="j">；</template>{{ e.label }} <span class="aiv">{{ evText(e) }}</span></template></p>
              <p v-if="f.cause"><b>原因</b><AiText :text="f.cause" :bad="bad(f.key, 'cause')" /></p>
              <p v-if="f.suggestion"><b>建议</b><AiText :text="f.suggestion" :bad="bad(f.key, 'suggestion')" /></p></div>
            <div class="est">
              <template v-if="f.sv"><span class="big">{{ f.sv.v }}</span> <span class="u">{{ f.sv.u }}</span> <span v-if="f.sv.est" class="tag-est">估算</span><small>{{ f.sv.cny }}<br v-if="f.sv.cny">{{ f.sv.method }}<template v-if="f.sv.note">；{{ f.sv.note }}</template></small></template>
              <template v-else><span class="ai-muted" style="font-size:13px">不估节省量</span></template>
              <div><AiFeedback :site="stationId" :insight="rep" :fkey="f.key" /></div>
            </div>
          </div>
        </section>

        <section v-if="alarms.length" class="rp-sec">
          <h2>告警回顾</h2>
          <table class="rp-table"><thead><tr><th>类型</th><th class="n">条数</th><th>级别</th><th class="n">累计持续</th><th>首次</th></tr></thead><tbody>
            <tr v-for="a in alarms" :key="a.rule"><td>{{ a.rule }}</td><td class="n">{{ a.count }}</td><td>{{ a.severity }}</td><td class="n">{{ durText(a.total_duration_s) }}</td><td><span class="num">{{ aiHhmm(a.first) }}</span> {{ a.title }}</td></tr>
          </tbody></table>
        </section>

        <section class="rp-sec">
          <h2>依据与口径</h2>
          <div class="rp-basis">
            <div v-for="(b, i) in basis" :key="i"><b>{{ b.label }}</b><span class="num">{{ b.range }}</span><template v-if="b.note"> · {{ b.note }}</template><template v-if="b.ok === false"> · 未取到</template></div>
            <div v-if="rep.patrols"><b>当日巡检</b>{{ rep.patrols.ok }} / {{ rep.patrols.total }} 次成功</div>
          </div>
          <div class="rp-foot"><span>这份日报对你有帮助吗？</span><AiFeedback :site="stationId" :insight="rep" fkey="" /></div>
        </section>
      </template>
      <p v-else-if="!err" class="rp-empty">加载中…</p>
    </article>
  </div>
</template>
