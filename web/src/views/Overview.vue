<script setup>
import { computed } from 'vue'
import { overview, now, refreshNow } from '../store.js'
import { ackAlarm } from '../api/client.js'
import { fmt, range, hhmm, duration } from '../format.js'
import TrendPair from '../components/TrendPair.vue'
import ProcessCard from '../components/twin/ProcessCard.vue'
import Spark from '../components/Spark.vue'
import { trendArrow } from '../twin/state.js'

const o = overview
const STATE = { LOAD: '加载', UNLOAD: '卸载', STOP: '停机', UNKNOWN: '未知' }
const SEV = { critical: '严重', warning: '警告', info: '提示' }
// 本站测点都还没接入（实验台等新站）：各卡片和曲线显示「等待接入」，不显示 0 或报错
const pending = computed(() => o.value?.site?.status === 'pending')
const KIND = { compressor: '空压机', meter: '电表', ai_module: '采集模块', sensor: '传感器', other: '其他' }
const devices = computed(() => (o.value?.devices || []).map((d) => ({
  ...d, kindName: KIND[d.kind] || d.kind,
  pts: d.points.map((p) => p.name + (p.unit ? `（${p.unit}）` : '')).join('、'),
  nPending: d.points.filter((p) => p.status === 'pending').length,
})))

const kpis = computed(() => {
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
    { label: '今日用电', value: fmt(k.energy_today_kwh, 0), unit: 'kWh', sub: `${since}–${hhmm(now.value)} · 较昨日同时段 ${vs == null ? '—' : (vs >= 0 ? '+' : '−') + Math.abs(vs).toFixed(1) + '%'}`, ...tr('kwh', true, 'var(--q-power)', '每小时用电') },
    { label: '比功率', est: true, value: fmt(k.sp?.value, 2), unit: 'kW/(m³/min)', sub: `近 ${(k.sp?.window_min ?? 60) % 60 === 0 ? (k.sp?.window_min ?? 60) / 60 + ' h' : k.sp.window_min + ' min'} · 排气 ${fmt(k.sp?.outlet_mpa, 2)} MPa · 覆盖率 ${fmt(k.sp?.coverage_pct, 0)}%`, ...tr('sp', true, 'var(--q-power)', '每小时比功率') },
    { label: '加载率', value: fmt(k.load_rate_pct, 0), unit: '%', sub: '近 1 h · 运行机组平均', ...tr('load_rate', false, 'var(--ink-2)', '每小时加载率') },
    { label: '在线设备', value: String(k.devices.online), unit: `/ ${k.devices.total}`, sub: `运行 ${k.devices.running} · 停机 ${k.devices.stopped}` },
    // 告警口径统一：活动（未恢复）/ 未确认（含已恢复未确认）。展示模式、3D、工艺图同一套数
    { label: '告警', value: String(a.active ?? 0), unit: '条活动', sub: `未确认 ${a.unacked} · 今日 ${a.today} · 严重 ${a.critical}`, alert: (a.active ?? 0) > 0 },
  ]
})

const machines = computed(() => (o.value?.machines || []).map((m) => {
  const cls = { LOAD: 'load', UNLOAD: 'unload', STOP: 'off' }[m.state] || 'off'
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
  const note = `假设：电价 ${a.price_cny_per_kwh} 元/kWh（${a.price_note}）· 年运行 ${a.hours_per_year.toLocaleString('en-US')} h · ${a.extrapolation} · 数据覆盖率 ${a.coverage_pct}%${a.flowmeter ? '' : ' · 无流量计'}`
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
  const p = x.total_kw_partial
  return [
    { k: '总功率', v: x.total_kw != null ? fmt(x.total_kw, 1) : p ? `小计 ${fmt(p.subtotal, 1)}` : '—', u: 'kW', c: 'var(--q-power)' },
    { k: '罐压', v: fmt(x.tank?.p_mpa, 3), u: 'MPa', c: 'var(--q-pressure)' },
    { k: '总管压力', v: fmt(x.header?.p_mpa, 3), u: 'MPa', c: 'var(--q-pressure)' },
  ]
})
async function ack(a) { await ackAlarm(a.id); refreshNow() }
</script>

<template>
  <main class="grid" :aria-busy="!o">
    <div v-if="msum" class="m-sum" aria-label="实时摘要">
      <div v-for="m in msum" :key="m.k"><small><i class="tb-sw" :style="{ background: m.c }"></i>{{ m.k }}</small><span><span class="num">{{ m.v }}</span><span class="u">{{ m.u }}</span></span></div>
    </div>
    <section class="kpis" aria-label="关键指标">
      <div v-for="k in kpis" :key="k.label" class="kpi">
        <div class="kpi-label">{{ k.label }}<span v-if="k.est" class="tag-est">估算</span></div>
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

    <div class="col-main">
      <TrendPair />
    </div>

    <div class="col-side">
      <section class="panel p-waste">
        <div class="ph"><h2>每年浪费估算</h2><span class="tag-est">估算</span><router-link class="ph-link" to="/report">查看报告</router-link></div>
        <div v-if="waste" :class="{ 'w-weak': waste.weak }">
          <div v-if="waste.weak" class="w-weak-tag" :title="`外推只用了 ${waste.sampleText} 数据，不足 7 天：没有覆盖周末、班次和季节变化`">样本不足，仅示意 · 已有 {{ waste.sampleText }} 数据（不足 7 天）</div>
          <div class="w-hero">
            <div class="w-hero-k"><span class="num">{{ range(waste.kwh_wan) }}</span><span class="unit">万 kWh / 年</span></div>
            <div class="w-hero-c">折合 <span class="num">{{ range(waste.cny_wan) }}</span> 万元 / 年</div>
          </div>
          <div class="w-rows">
            <div v-for="r in waste.items" :key="r.key" class="w-row" :class="`w-${r.key}`" :title="`${r.name}：${range(r.kwh_wan)} 万 kWh，${range(r.cny_wan)} 万元`">
              <div class="w-name"><span class="w-ico" aria-hidden="true">{{ WICON[r.key] }}</span>{{ r.name }}<small>{{ r.method }}</small></div>
              <div class="w-val"><span class="num">{{ range(r.kwh_wan) }}</span> 万 kWh<br><span class="num">{{ range(r.cny_wan) }}</span> 万元</div>
              <div class="w-bar" role="img" :aria-label="`区间 ${range(r.kwh_wan)} 万 kWh`"><span :style="{ left: pct(r.kwh_wan[0]), width: pct(r.kwh_wan[1] - r.kwh_wan[0]) }"></span></div>
            </div>
            <div class="w-axis" aria-hidden="true"><span v-for="t in waste.ticks" :key="t" class="num">{{ t }}{{ t === waste.max ? ' 万 kWh' : '' }}</span></div>
          </div>
          <div class="w-note">{{ waste.note }}</div>
        </div>
        <div v-else-if="pending" class="awaiting"><i aria-hidden="true"></i>等待接入</div>
      </section>

      <section v-if="pending" class="panel p-devs">
        <div class="ph"><h2>接入清单</h2><span class="ph-sub">测点已建好，网关上报后自动变为已接入</span></div>
        <ul class="dev-list">
          <li v-for="d in devices" :key="d.code">
            <div class="dev-name"><span>{{ d.name }}<small> · {{ d.kindName }} · {{ d.model }}</small></span>
              <small>{{ d.points.length ? (d.nPending ? `${d.nPending} 个测点未接入` : '已接入') : d.kind === 'compressor' ? '由电表计量' : '经采集模块接入' }}</small></div>
            <div v-if="d.points.length" class="dev-pts">{{ d.pts }}</div>
          </li>
        </ul>
      </section>

      <section class="panel p-alarm">
        <div class="ph"><h2>告警</h2><span class="ph-sub">{{ alarmSum }}</span><router-link class="ph-link" to="/alarms">全部</router-link></div>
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
