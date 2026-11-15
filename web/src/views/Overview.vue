<script setup>
import { computed, ref, watch, onBeforeUnmount } from 'vue'
import { overview, now, refreshNow } from '../store.js'
import { ackAlarm, getRuns } from '../api/client.js'
import { fmt, range, hhmm, duration } from '../format.js'
import TrendPair from '../components/TrendPair.vue'
import SceneTrends from '../components/SceneTrends.vue'
import ProcessCard from '../components/twin/ProcessCard.vue'
import Spark from '../components/Spark.vue'
import { trendArrow } from '../twin/state.js'
import { SHOW_MONEY } from '../config.js'
import { stationId } from '../store.js'
import AiBar from '../components/ai/AiBar.vue'
import AiRead from '../components/ai/AiRead.vue'
import { useAiLatest } from '../components/ai/useAi.js'
import { patrolState, diagFindings, findingByKey, LEVEL_CLS } from '../ai.js'
import '../styles/ai.css'

const o = overview
const STATE = { LOAD: '加载', UNLOAD: '卸载', RUN: '运行', STOP: '停机', UNKNOWN: '未知' }
const SEV = { critical: '严重', warning: '警告', info: '提示' }
// 本站测点都还没接入（实验台等新站）：各卡片和曲线显示「等待接入」，不显示 0 或报错
const pending = computed(() => o.value?.site?.status === 'pending')
// 模拟站（实验台模拟、华东模拟厂）：设备「已接入（模拟）」，数据来自模拟器但走真实采集链路
const simulated = computed(() => !!o.value?.site?.simulated)
// 启停式机（实验台无油机）诊断：diag.start_stop
const ss = computed(() => o.value?.diag?.start_stop || null)
const ssRows = computed(() => {
  const x = ss.value
  if (!x) return []
  const t = x.sim_truth
  return [
    { k: '运行率', v: fmt(x.run_pct, 1), u: '%', note: `运行 ${Math.round((x.run_s || 0) / 60)} min / 近 1 h` },
    { k: '启停次数', v: String(x.starts ?? '—'), u: '次', note: `折合 ${fmt(x.starts_per_h, 1)} 次/h` },
    { k: '平均充气时间', v: fmt(x.avg_fill_s, 0), u: 's', note: `0.50 → 0.80 MPa，完整运行段 ${x.fills} 个` },
    { k: '排气量（充气法）', v: fmt(x.fad_fill_lpm, 1), u: 'L/min', est: true, note: `V·ΔP/P_atm/t，下限${t ? ` · 模拟真值 ≈ ${t.fad_lpm_at_0_65} L/min` : ''}` },
    // 比功率对 0.6 kW 启停式小机没有对标意义（审查 E2，螺杆机的 3 倍），实验台不显示
    { k: '泄漏（保压段压降法）', v: x.leak ? fmt(x.leak.q_lpm, 2) : '—', u: 'L/min', est: true,
      note: x.leak ? `${fmt(x.leak.dpdt_mpa_per_min * 1000, 1)} kPa/min @ ${fmt(x.leak.p_avg_mpa, 2)} MPa · 占排气 ${fmt(x.leak.share_of_fad_pct, 1)}%${t ? ` · 真值 ${t.leak_lpm} L/min` : ''}`
        : '近 1 h 没有足够长的停机保压段（≥ 5 min）' },
    { k: '启动冲击 / 常驻负载', v: fmt(x.peak_kw, 2), u: 'kW', note: `停机时电表 ${fmt((x.base_kw || 0) * 1000, 0)} W（24 V 电源等）` },
  ]
})
// 今日启停（与顶部 AI 巡检条同为「今日」口径）：/api/runs 今日 00:00（北京时间）至今的 starts，每分钟刷新一次。
// 只对启停式小机（diag.start_stop）取；换站 / 跨日重新取，旧站的数不显示
const todayRuns = ref(null)
let runsTimer = null, runsGen = 0
async function loadTodayRuns() {
  const sid = stationId.value, my = ++runsGen
  if (sid == null || !ss.value) { todayRuns.value = null; return }
  const day = new Date(Date.now() + 8 * 3600e3).toISOString().slice(0, 10)
  try {
    const r = await getRuns(sid, Date.parse(`${day}T00:00:00+08:00`), Date.now(), ss.value.machine)   // 与 diag.start_stop 同一台机
    if (my === runsGen) todayRuns.value = { sid, day, starts: r.starts }
  } catch { if (my === runsGen && todayRuns.value?.sid !== sid) todayRuns.value = null }
}
watch([stationId, () => !!ss.value], () => {
  clearInterval(runsTimer); todayRuns.value = null; loadTodayRuns()
  if (ss.value) runsTimer = setInterval(loadTodayRuns, 60e3)
}, { immediate: true })
onBeforeUnmount(() => clearInterval(runsTimer))
const todayStarts = computed(() => {
  const t = todayRuns.value
  return t && t.sid === stationId.value && t.day === new Date(Date.now() + 8 * 3600e3).toISOString().slice(0, 10) ? t.starts : null
})

const KIND = { compressor: '空压机', meter: '电表', ai_module: '采集模块', sensor: '传感器', other: '其他' }
const devices = computed(() => (o.value?.devices || []).map((d) => ({
  ...d, kindName: KIND[d.kind] || d.kind,
  pts: d.points.map((p) => p.name + (p.unit ? `（${p.unit}）` : '')).join('、'),
  nPending: d.points.filter((p) => p.status === 'pending').length,
})))

// 场景模块站（冷站）：KPI / 趋势 / 诊断发现全部由 api 按场景配置下发（config/scenes/{站码}.yaml），这里只负责画
const sc = computed(() => o.value?.scene || null)
const FSEV = { warn: '待改进', info: '提示', ok: '正常' }
const kpis = computed(() => {
  if (sc.value) return sc.value.kpis.map((x) => ({ ...x, value: x.value ?? '—' }))
  const k = o.value?.kpis
  if (!k) return []
  const since = k.energy_today_since ? hhmm(k.energy_today_since) : '00:00'
  const vs = k.energy_vs_yesterday_pct
  if (pending.value) {
    const p = o.value.site.points
    return ['今日用电', '比功率', '加载率', '在线设备', '告警'].map((label) => ({
      label, wait: true, est: label === '比功率', sub: `测点 ${p.pending}/${p.total} 未接入` }))
  }
  // 小趋势线：近 12 h 每小时（诊断小时聚合）；箭头 = 最后一个完整小时 vs 前 3 小时均值。
  // 用电、比功率「降是好」→ 降显示绿；加载率升是好（空载少）
  const H = o.value?.trend?.hours || []
  const tr = (key, lower, color, name) => ({ spark: H.map((h) => h[key]), arrow: trendArrow(H, key, lower), color, sparkLabel: `${name}近 ${H.length} 小时趋势` })
  const a = k.alarms
  return [
    k.energy_today_partial
      ? { label: '今日用电', value: '—', unit: 'kWh', sub: `缺表：${k.energy_today_partial.covered}/${k.energy_today_partial.of} 块电表有数据（小计 ${fmt(k.energy_today_partial.subtotal, 1)} kWh，不当全站）` }
      : { label: '今日用电', value: fmt(k.energy_today_kwh, k.energy_today_kwh != null && k.energy_today_kwh < 10 ? 2 : 0), unit: 'kWh', sub: `${since}–${hhmm(now.value)} · 较昨日同时段 ${vs == null ? '—' : (vs >= 0 ? '+' : '−') + Math.abs(vs).toFixed(1) + '%'}`, ...(ss.value ? {} : tr('kwh', true, 'var(--q-power)', '每小时用电')) },
    // 启停式小机（实验台）不显示比功率（审查 E2），换成今日启停（与 AI 巡检条同口径，/api/runs 今日 starts）；副文字给近 1 h
    ss.value
      ? { label: '今日启停', value: String(todayStarts.value ?? '—'), unit: '次', sub: `近 1 h ${ss.value.starts ?? '—'} 次` }
      : { label: '比功率', est: true, value: fmt(k.sp?.value, 2), unit: 'kW/(m³/min)', sub: `近 ${(k.sp?.window_min ?? 60) % 60 === 0 ? (k.sp?.window_min ?? 60) / 60 + ' h' : k.sp.window_min + ' min'} · 排气 ${fmt(k.sp?.outlet_mpa, 2)} MPa · 覆盖率 ${fmt(k.sp?.coverage_pct, 0)}%`, ...tr('sp', true, 'var(--q-power)', '每小时比功率') },
    ss.value
      ? { label: '运行率', value: fmt(ss.value.run_pct, 0), unit: '%', sub: `近 1 h · 运行 ${Math.round((ss.value.run_s || 0) / 60)} min` }
      : { label: '加载率', value: fmt(k.load_rate_pct, 0), unit: '%', sub: '近 1 h · 运行机组平均', ...tr('load_rate', false, 'var(--ink-2)', '每小时加载率') },
    { label: '在线设备', value: String(k.devices.online), unit: `/ ${k.devices.total}`, sub: `运行 ${k.devices.running} · 停机 ${k.devices.stopped}` },
    // 告警口径统一：活动（未恢复）/ 未确认（含已恢复未确认）。展示模式、3D、工艺图同一套数
    { label: '告警', value: String(a.active ?? 0), unit: '条进行中', sub: `未确认 ${a.unacked} · 今日 ${a.today} · 严重 ${a.critical}`, alert: (a.active ?? 0) > 0 },
  ]
})

const machines = computed(() => (o.value?.machines || []).map((m) => {
  const cls = { LOAD: 'load', RUN: 'load', UNLOAD: 'unload', STOP: 'off' }[m.state] || 'off'
  let extra = `今日运行 ${fmt(m.run_h_today, 1)} h`
  if (m.role === '调节') extra = `加卸载 ${m.cycles_1h} 次/h`
  if (m.state === 'STOP' && m.stopped_since) extra = `已停机 ${duration(now.value - Date.parse(m.stopped_since))}`
  if (pending.value) return { ...m, role: null, cls: 'off', label: '等待接入', pct: 0, extra: '电表未接入' }
  return { ...m, cls, label: STATE[m.state] || m.state, pct: Math.min(100, ((m.p_kw || 0) / m.rated_kw) * 100), extra }
}))

const waste = computed(() => {
  const w = o.value?.waste
  if (!w) return null
  const max = Math.max(5, Math.ceil(Math.max(...w.items.map((i) => i.kwh_wan[1]))))
  const a = w.assumptions
  // 数据不足 7 天：降级显示「样本不足，仅示意」，字号降一档（fable 第 4 条）
  const weak = w.sample_days == null || w.sample_days < 7
  const sampleText = w.sample_days == null ? '' : w.sample_days >= 1 ? `${w.sample_days.toFixed(1)} 天` : `${(w.sample_days * 24).toFixed(1)} h`
  const note = `假设：${SHOW_MONEY ? `电价 ${a.price_cny_per_kwh} 元/kWh（${a.price_note}）· ` : ''}年运行 ${a.hours_per_year.toLocaleString('en-US')} h · ${a.extrapolation} · 数据覆盖率 ${a.coverage_pct}%${a.flowmeter ? '' : ' · 无流量计'}`
  return { ...w, max, ticks: Array.from({ length: max + 1 }, (_, i) => i), note, weak, sampleText }
})
const pct = (v) => (v / waste.value.max) * 100 + '%'

const alarms = computed(() => o.value?.alarms || [])
const alarmSum = computed(() => {
  const a = o.value?.kpis?.alarms
  return a ? `活动 ${a.active ?? 0} · 未确认 ${a.unacked} · 今日 ${a.today}` : ''
})
const WICON = { unload: '空', leak: '漏', band: '压' }
const msum = computed(() => {
  const x = o.value
  if (!x) return null
  if (sc.value) return sc.value.process.slice(0, 3).map((m) => ({ k: m.label, v: m.value ?? '—', u: m.unit, c: m.color || 'var(--ink-2)' }))
  const p = x.total_kw_partial
  return [
    { k: '总功率', v: x.total_kw != null ? fmt(x.total_kw, 1) : p ? `小计 ${fmt(p.subtotal, 1)}` : '—', u: 'kW', c: 'var(--q-power)' },
    { k: '罐压', v: fmt(x.tank?.p_mpa, 3), u: 'MPa', c: 'var(--q-pressure)' },
    { k: '总管压力', v: fmt(x.header?.p_mpa, 3), u: 'MPa', c: 'var(--q-pressure)' },
  ]
})
// AI 巡检：站点未启用（冷站等）→ 不显示巡检条，也不显示 AI 解读
const ai = useAiLatest()
const aiState = computed(() => patrolState(ai.data.value))
const aiOn = computed(() => aiState.value.kind !== 'disabled')
// 实验台（启停式小机）诊断发现：平台诊断数据生成，key 与 AI 发现一致，卡片下按 key 挂 AI 解读（匹配不到不显示）
const diagF = computed(() => (pending.value ? [] : diagFindings(o.value)).map((f) => ({
  ...f, sev: LEVEL_CLS[f.level] ?? '', ai: aiOn.value ? findingByKey(aiState.value.shown, f.key) : null })))
const DIAG_CHART = { leak: 'site:p_tank', stop_pressure_high: 'site:p_tank', starts_frequency: 'site:p_total,site:p_tank' }
async function ack(a) { await ackAlarm(a.id); refreshNow() }
</script>

<template>
  <main class="ov-grid" :aria-busy="!o">
    <div v-if="msum" class="m-sum" aria-label="实时摘要">
      <div v-for="m in msum" :key="m.k"><small><i class="tb-sw" :style="{ background: m.c }"></i>{{ m.k }}</small><span><span class="num">{{ m.v }}</span><span class="u">{{ m.u }}</span></span></div>
    </div>
    <AiBar v-if="aiOn" :ai="ai.data.value" :patrols="ai.patrols.value" :site="stationId" @open="ai.loadPatrols()" />
    <div v-if="sc?.notice" class="scene-notice" role="note"><i aria-hidden="true"></i>{{ sc.notice }}</div>
    <section class="kpis" aria-label="关键指标">
      <div v-for="k in kpis" :key="k.label" class="kpi">
        <div class="kpi-label">{{ k.label }}<span v-if="k.est" class="tag-est">估算</span><span v-if="k.grade" class="kpi-grade" :class="`g-${k.grade.tone}`" :title="'kW/RT 标尺：< 0.70 优、0.70–0.85 良、> 0.85 待改进'">{{ k.grade.name }}</span></div>
        <div v-if="k.wait" class="kpi-value kpi-wait">等待接入</div>
        <div v-else class="kpi-value"><i v-if="k.alert" class="ico-warn" aria-hidden="true"></i><span class="num">{{ k.value }}</span><span class="unit">{{ k.unit }}</span></div>
        <div class="kpi-sub">{{ k.sub }}</div>
        <div v-if="k.spark && !k.wait" class="kpi-trend">
          <Spark :values="k.spark" :color="k.color" :label="k.sparkLabel" />
          <span v-if="k.arrow" class="kpi-arrow" :class="k.arrow.good == null ? 'flat' : k.arrow.good ? 'good' : 'bad'"
                :title="'最后一个完整小时 vs 前 3 小时均值' + (k.arrow.good == null ? '' : k.arrow.good ? '（向好）' : '（变差）')">
            {{ k.arrow.dir === 'up' ? '▲' : k.arrow.dir === 'down' ? '▼' : '—' }} {{ Math.abs(k.arrow.pct).toFixed(1) }}%<small>/h</small></span>
        </div>
      </div>
    </section>

    <!-- 工艺图卡片桌面上整行宽：按 1:1 显示，图上文字不小于 12px（以前挤在左栏里缩到约 9px） -->
    <ProcessCard />

    <!-- 桌面两栏同高（11-12 强哥）：接入清单放左栏曲线下方（多列），曲线卡伸高补齐到右栏（浪费估算 + 告警）高度 -->
    <div class="col-main">
      <SceneTrends v-if="sc" :trends="sc.trends" :notice="sc.notice" />
      <TrendPair v-else />
      <section v-if="pending || simulated" class="panel p-devs">
        <div class="ph"><h2 style="white-space:nowrap">接入清单</h2><router-link class="ph-link" to="/realtime">实时监控 ›</router-link></div>
        <p class="dev-intro">{{ simulated && !pending ? '数据来自模拟器（走真实采集链路），真机到货后切换数据源' : '测点已建好，网关上报后自动变为已接入' }}</p>
        <ul class="dev-list">
          <li v-for="d in devices" :key="d.code">
            <div class="dev-name"><span>{{ d.name }}<small> · {{ d.model }}{{ d.points.length ? ` · ${d.points.length} 测点` : '' }}</small></span>
              <small :class="{ 'dev-sim': simulated && d.points.length && !d.nPending }">{{ d.points.length ? (d.nPending ? `${d.nPending} 个测点未接入` : simulated ? '已接入（模拟）' : '已接入') : d.kind === 'compressor' ? '由电表计量' : '经采集模块接入' }}</small></div>
            <!-- 每台设备一行（Fable 视觉审 4）：测点明细在实时监控页 -->
          </li>
        </ul>
      </section>
    </div>

    <div class="col-side">
      <!-- 浪费估算：实验台（启停式小机）不显示（全是 0 没有意义）；金额行按 config.js:SHOW_MONEY 开关 -->
      <section v-if="sc" class="panel p-find">
        <div class="ph"><h2>诊断发现</h2><span class="tag-est">估算</span><span class="ph-sub">近 24 h · 自动识别</span></div>
        <p v-if="!sc.findings.length" class="dev-intro">数据积累中（需要至少 1 h 运行数据）</p>
        <article v-for="f in sc.findings" :key="f.key" class="fd" :class="`fd-${f.severity}`">
          <h3><span class="fd-sev">{{ FSEV[f.severity] || f.severity }}</span>{{ f.title }}</h3>
          <ul><li v-for="e in f.evidence" :key="e">{{ e }}</li></ul>
          <div v-if="f.estimate" class="fd-est"><span class="num">{{ f.estimate.kwh_yr[0] }}–{{ f.estimate.kwh_yr[1] }}</span> {{ f.estimate.unit }}<small>{{ f.estimate.basis }}</small></div>
          <p v-if="f.suggestion" class="fd-sug">建议：{{ f.suggestion }}</p>
          <router-link v-if="f.chart" class="ph-link" :to="{ path: '/history', query: { points: f.chart.join(','), range: '24h' } }">看曲线 ›</router-link>
        </article>
        <p class="dev-intro">{{ sc.findings_note }}</p>
      </section>
      <section v-if="!sc && !ss && (waste || pending)" class="panel p-waste">
        <div class="ph"><h2>每年浪费估算</h2><span class="tag-est">估算</span><router-link class="ph-link" to="/report">{{ aiOn ? '诊断报告 ›' : '报告（规划中）' }}</router-link></div>
        <div v-if="waste" :class="{ 'w-weak': waste.weak }">
          <div v-if="waste.weak" class="w-weak-tag" :title="`外推只用了 ${waste.sampleText} 数据，不足 7 天：没有覆盖周末、班次和季节变化`">样本不足，仅示意 · 已有 {{ waste.sampleText }} 数据（不足 7 天）</div>
          <div class="w-hero">
            <div class="w-hero-k"><span class="num">{{ range(waste.kwh_wan) }}</span><span class="unit">万 kWh / 年</span></div>
            <div v-if="SHOW_MONEY" class="w-hero-c">折合 <span class="num">{{ range(waste.cny_wan) }}</span> 万元 / 年</div>
            <div v-if="waste.items.some((i) => i.unavailable)" class="w-hero-c w-excl">合计不含：{{ waste.items.filter((i) => i.unavailable).map((i) => i.name).join('、') }}（暂不可估）</div>
          </div>
          <div class="w-rows">
            <!-- 每项 2 行 × 4 列：[图标][标题 / 说明][数值][单位]；数值右对齐等宽数字、单位固定宽度左对齐，所有行数字右边缘对齐；
                 同一行左右按基线对齐；说明文字对齐标题首字；金额行隐藏时说明仍占第 2 行 -->
            <div v-for="r in waste.items" :key="r.key" class="w-row w-g" :class="[`w-${r.key}`, { 'w-na': r.unavailable }]" :title="r.unavailable ? `${r.name}：暂不可估` : `${r.name}：${range(r.kwh_wan)} 万 kWh` + (SHOW_MONEY ? `，${range(r.cny_wan)} 万元` : '')">
              <span class="w-ico" aria-hidden="true">{{ WICON[r.key] }}</span>
              <span class="w-t">{{ r.name }}</span>
              <span class="num w-n">{{ r.unavailable ? '—' : range(r.kwh_wan) }}</span><span class="w-u">万 kWh</span>
              <small class="w-d">{{ r.unavailable ? '暂不可估：' + r.method.replace(/.*（(.*)）/, '$1') : r.method }}</small>
              <template v-if="SHOW_MONEY"><span class="num w-n w-n2">{{ r.unavailable ? '—' : range(r.cny_wan) }}</span><span class="w-u w-u2">万元</span></template>
              <div class="w-bar" role="img" :aria-label="r.unavailable ? '暂不可估' : `区间 ${range(r.kwh_wan)} 万 kWh`"><span v-if="!r.unavailable" :style="{ left: pct(r.kwh_wan[0]), width: pct(r.kwh_wan[1] - r.kwh_wan[0]) }"></span></div>
            </div>
            <div class="w-axis" aria-hidden="true"><span v-for="t in waste.ticks" :key="t" class="num">{{ t }}{{ t === waste.max ? ' 万 kWh' : '' }}</span></div>
          </div>
          <div class="w-note">{{ waste.note }}</div>
        </div>
        <div v-else-if="pending" class="awaiting"><i aria-hidden="true"></i>等待接入</div>
      </section>

      <section v-if="diagF.length" class="panel p-diag">
        <div class="ph"><h2>诊断发现</h2><span class="tag-est">估算</span><span class="ph-sub">近 1 h · 自动识别</span><span v-if="aiOn" class="tag-confirm">AI 建议均需人工确认</span></div>
        <article v-for="f in diagF" :key="f.key" class="fd">
          <h3><span class="fd-sev" :class="f.sev">{{ f.level }}</span>{{ f.title }}</h3>
          <ul class="ev">
            <li v-for="(e, i) in f.evidence" :key="i"><template v-if="Array.isArray(e)">{{ e[0] }} <span class="aiv">{{ e[1] }}<small>{{ e[2] }}</small></span><template v-if="e[3]">，{{ e[3] }}</template></template><template v-else>{{ e }}</template></li>
          </ul>
          <AiRead v-if="f.ai" :site="stationId" :insight="aiState.shown" :finding="f.ai">
            <template #foot><router-link class="ph-link" style="margin:0" :to="{ path: '/history', query: { points: DIAG_CHART[f.key], range: '24h' } }">看曲线 ›</router-link></template>
          </AiRead>
          <div v-if="!f.ai || (f.ai.level === '正常' && !f.ai.saving)" class="fd-foot"><router-link class="ph-link" :to="{ path: '/history', query: { points: DIAG_CHART[f.key], range: '24h' } }">看曲线 ›</router-link></div>
        </article>
      </section>

      <section v-if="ss" class="panel p-ss">
        <div class="ph"><h2>启停机诊断</h2><span class="tag-est">估算</span><span class="ph-sub">近 1 h · 无油机启停式（无加卸载）</span></div>
        <dl class="ss-list">
          <div v-for="r in ssRows" :key="r.k" class="ss-row">
            <dt>{{ r.k }}<span v-if="r.est" class="tag-est">估算</span></dt>
            <dd class="vu"><span class="num">{{ r.v }}</span><small class="vu-u">{{ r.u }}</small></dd>
            <dd class="ss-note">{{ r.note }}</dd>
          </div>
        </dl>
        <ul class="ss-asm"><li v-for="a in ss.assumptions" :key="a">{{ a }}</li><li>P_atm：{{ ss.p_atm_source }}</li></ul>
      </section>


      <section class="panel p-alarm">
        <div class="ph"><h2>告警</h2><span class="ph-sub">{{ alarmSum }}</span><router-link class="ph-link" to="/alarms">全部告警 ›</router-link></div>
        <div v-if="pending && !alarms.length" class="awaiting"><i aria-hidden="true"></i>等待接入</div>
        <ul class="alarms">
          <li v-for="a in alarms" :key="a.id" class="al" :class="{ 'al-acked': a.acked }">
            <span class="al-time num">{{ hhmm(a.time) }}</span>
            <span class="sev" :class="`sev-${a.severity}`"><i aria-hidden="true"></i>{{ SEV[a.severity] || a.severity }}</span>
            <div class="al-body"><div class="al-title">{{ a.title }}</div><div class="al-desc">{{ a.desc }}</div></div>
            <span class="al-ack"><template v-if="a.acked">已确认</template><button v-else type="button" @click="ack(a)">确认</button></span>
          </li>
        </ul>
      </section>
    </div>
  </main>
</template>

<style>
.scene-notice{grid-column:1/-1;display:flex;align-items:center;gap:8px;padding:8px 12px;border:1px solid var(--line);border-left:3px solid var(--unload);border-radius:4px;font-size:13px;color:var(--ink-2);background:color-mix(in srgb,var(--unload) 7%,transparent)}
.kpi-grade{margin-left:6px;padding:1px 6px;border-radius:3px;font-size:12px;border:1px solid currentColor}
.kpi-grade.g-good{color:var(--st-good)}.kpi-grade.g-neutral{color:var(--ink-2)}.kpi-grade.g-warn{color:var(--st-warn)}
.p-find .fd{padding:10px 0;border-top:1px solid var(--line)}
.p-find .fd h3{margin:0 0 4px;font-size:14px;color:var(--ink-1);display:flex;gap:8px;align-items:center}
.p-find .fd-sev{font-size:12px;padding:1px 6px;border-radius:3px;border:1px solid var(--line);color:var(--ink-2);white-space:nowrap}
.p-find .fd-warn .fd-sev{color:var(--st-warn);border-color:var(--st-warn)}
.p-find .fd-ok .fd-sev{color:var(--st-good);border-color:var(--st-good)}
.p-find ul{margin:2px 0 6px;padding-left:18px;font-size:13px;line-height:1.6;color:var(--ink-2)}
.p-find .fd-est{font-size:13px;color:var(--ink-2)}
.p-find .fd-est .num{font-size:18px;color:var(--ink-1)}
.p-find .fd-est small{display:block;color:var(--muted);font-size:12px;line-height:1.5}
.p-find .fd-sug{margin:6px 0 2px;font-size:13px;color:var(--ink-1);line-height:1.5}
.p-ss .ss-list{margin:0}
.p-ss .ss-row{display:grid;grid-template-columns:1fr auto;column-gap:10px;padding:6px 0}
.p-ss .ss-row+.ss-row{border-top:1px solid var(--line)}
.p-ss dt{color:var(--muted);font-size:13px}
.p-ss dd{margin:0;text-align:right;white-space:nowrap}
.p-ss dd .num{font-size:15px;color:var(--ink-1)}
.p-ss .ss-note{grid-column:1/-1;text-align:left;white-space:normal;color:var(--muted);font-size:12px;line-height:1.5}
.p-ss .ss-asm{margin:8px 0 0;padding-left:16px;color:var(--muted);font-size:12px;line-height:1.6}
.p-ss .tag-est{margin-left:4px}
.dev-sim{color:var(--unload)}
@media (max-width:600px){.p-ss{order:3}.p-devs{order:6}}
/* 桌面：两栏拉成同高，左栏曲线卡吃掉多余高度（图表随 ResizeObserver 重排）；接入清单在宽左栏里排多列 */
@media (min-width:601px){
  .ov-grid{align-items:stretch}
  .col-main>.p-trend{flex:1 1 auto;display:flex;flex-direction:column}
  .col-main>.p-trend>.tb{flex:1 1 150px;min-height:0}
  .col-main>.p-trend>.tb-x{flex-grow:1.15}
  .col-main>.p-trend .chart-wrap{flex:1;min-height:0;display:flex;flex-direction:column}
  .col-main>.p-trend .chart{flex:1;min-height:150px;max-height:440px;height:auto}
  .col-main>.p-trend .tb-x .chart{min-height:172px}
  .col-main .dev-list{grid-template-columns:repeat(auto-fill,minmax(360px,1fr));column-gap:40px}
  .col-main .dev-name>small{white-space:nowrap}
}
</style>
