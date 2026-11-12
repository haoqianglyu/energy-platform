<script setup>
import { computed } from 'vue'
import { overview, now, refreshNow } from '../store.js'
import { ackAlarm } from '../api/client.js'
import { fmt, range, hhmm, duration } from '../format.js'
import TrendPair from '../components/TrendPair.vue'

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
  return [
    { label: '今日用电', value: fmt(k.energy_today_kwh, 0), unit: 'kWh', sub: `${since}–${hhmm(now.value)} · 较昨日同时段 ${vs == null ? '—' : (vs >= 0 ? '+' : '−') + Math.abs(vs).toFixed(1) + '%'}` },
    { label: '比功率', est: true, value: fmt(k.sp?.value, 2), unit: 'kW/(m³/min)', sub: `近 ${(k.sp?.window_min ?? 60) % 60 === 0 ? (k.sp?.window_min ?? 60) / 60 + ' h' : k.sp.window_min + ' min'} · 排气 ${fmt(k.sp?.outlet_mpa, 2)} MPa · 覆盖率 ${fmt(k.sp?.coverage_pct, 0)}%` },
    { label: '加载率', value: fmt(k.load_rate_pct, 0), unit: '%', sub: '近 1 h · 运行机组平均' },
    { label: '在线设备', value: String(k.devices.online), unit: `/ ${k.devices.total}`, sub: `运行 ${k.devices.running} · 停机 ${k.devices.stopped}` },
    { label: '告警', value: String(k.alarms.unacked), unit: '条未确认', sub: `今日 ${k.alarms.today} 条 · 严重 ${k.alarms.critical}`, alert: k.alarms.unacked > 0 },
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
  const note = `假设：电价 ${a.price_cny_per_kwh} 元/kWh（${a.price_note}）· 年运行 ${a.hours_per_year.toLocaleString('en-US')} h · ${a.extrapolation} · 数据覆盖率 ${a.coverage_pct}%${a.flowmeter ? '' : ' · 无流量计'}`
  return { ...w, max, ticks: Array.from({ length: max + 1 }, (_, i) => i), note }
})
const pct = (v) => (v / waste.value.max) * 100 + '%'

const alarms = computed(() => o.value?.alarms || [])
async function ack(a) { await ackAlarm(a.id); refreshNow() }
</script>

<template>
  <main class="grid" :aria-busy="!o">
    <section class="kpis" aria-label="关键指标">
      <div v-for="k in kpis" :key="k.label" class="kpi">
        <div class="kpi-label">{{ k.label }}<span v-if="k.est" class="tag-est">估算</span></div>
        <div v-if="k.wait" class="kpi-value kpi-wait">等待接入</div>
        <div v-else class="kpi-value"><i v-if="k.alert" class="ico-warn" aria-hidden="true"></i><span class="num">{{ k.value }}</span><span class="unit">{{ k.unit }}</span></div>
        <div class="kpi-sub">{{ k.sub }}</div>
      </div>
    </section>

    <div class="col-main">
      <section class="panel p-mach">
        <div class="ph"><h2>机组状态</h2><span class="ph-sub">{{ pending ? '等待接入' : '实时 · 1 s 刷新' }}</span></div>
        <div class="machines">
          <article v-for="m in machines" :key="m.id" class="mc" :class="`mc-${m.cls}`">
            <header class="mc-head">
              <div><div class="mc-name">{{ m.name }}</div><div class="mc-spec">{{ m.rated_kw }} kW {{ m.drive }}{{ m.role ? ' · ' + m.role : '' }}</div></div>
              <span class="state" :class="`state-${m.cls}`"><i aria-hidden="true"></i>{{ m.label }}</span>
            </header>
            <div class="mc-metrics">
              <div class="mc-metric"><label>功率</label><div><span class="num">{{ fmt(m.p_kw, 1) }}</span><span class="unit">kW</span></div></div>
              <div class="mc-metric"><label>出口压力</label><div><span class="num">{{ fmt(m.outlet_mpa, 3) }}</span><span class="unit">MPa</span></div></div>
            </div>
            <div class="meter" role="meter" :aria-valuenow="Math.round(m.pct)" aria-valuemin="0" aria-valuemax="100" :title="`功率 / 额定 ${m.rated_kw} kW`"><span :style="{ width: m.pct + '%' }"></span></div>
            <footer class="mc-foot"><span>近 1 h 加载率 <b class="num">{{ m.load_rate_1h_pct == null ? '—' : fmt(m.load_rate_1h_pct, 0) + '%' }}</b></span><span>{{ m.extra }}</span></footer>
          </article>
        </div>
      </section>
      <TrendPair />
    </div>

    <div class="col-side">
      <section class="panel p-waste">
        <div class="ph"><h2>每年浪费估算</h2><span class="tag-est">估算</span><router-link class="ph-link" to="/report">查看报告</router-link></div>
        <div v-if="waste">
          <div class="w-hero">
            <div class="w-hero-k"><span class="num">{{ range(waste.kwh_wan) }}</span><span class="unit">万 kWh / 年</span></div>
            <div class="w-hero-c">折合 <span class="num">{{ range(waste.cny_wan) }}</span> 万元 / 年</div>
          </div>
          <div class="w-rows">
            <div v-for="r in waste.items" :key="r.key" class="w-row" :title="`${r.name}：${range(r.kwh_wan)} 万 kWh，${range(r.cny_wan)} 万元`">
              <div class="w-name">{{ r.name }}<small>{{ r.method }}</small></div>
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
        <div class="ph"><h2>告警</h2><span class="ph-sub">今日 {{ alarms.length }} 条</span><router-link class="ph-link" to="/alarms">全部</router-link></div>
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
