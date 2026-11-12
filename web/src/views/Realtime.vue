<script setup>
// 实时监控：本站按设备分组的测点最新值 + 数据质量（正常 / 超时 / 断线 / 未接入）+ 越限 + 工况摘要。
// 设计稿 design/monitoring/realtime.html，Fable 审稿修订 v2（质量和越限分开；工况层在最前；异常设备排前；断线显示最后值 + 时间）。
// 2 s 轮询 /api/realtime；点「详情」复用总览工艺图的设备侧栏（TwinSidebar），没有对应孪生设备时跳历史曲线。
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { stationId, stations } from '../store.js'
import { getRealtime } from '../api/client.js'
import { hms } from '../format.js'
import { Q, fmtNum, fmtPoint, fmtAge, filterDevices } from '../monitor.js'
import { useTwin } from '../twin/useTwin.js'
import TwinSidebar from '../components/twin/TwinSidebar.vue'

const router = useRouter()
const data = ref(null)
const err = ref('')
const lastOk = ref(0)
const type = ref('all')
const abnormal = ref(false)
const view = ref('cards')
const expanded = ref(new Set())
let timer = null, busy = false, gen = 0

async function load() {
  if (busy || stationId.value == null || document.hidden) return
  busy = true
  const my = gen, sid = stationId.value
  try {
    const r = await getRealtime(sid)
    if (my === gen) { data.value = r; err.value = ''; lastOk.value = Date.now() }
  } catch (e) {
    if (my === gen) err.value = e.message || '连接中断'
  } finally { busy = false }
}
watch(stationId, () => { gen++; data.value = null; busy = false; expanded.value = new Set(); load() })
onMounted(() => { load(); timer = setInterval(load, 2000) })
onBeforeUnmount(() => { clearInterval(timer); gen++ })

const stName = computed(() => {
  const s = (stations.value?.stations || []).find((x) => x.id === stationId.value)
  return s ? s.path.slice(1).join(' / ') : data.value?.station?.name || ''
})
const devs = computed(() => data.value?.devices || [])
const types = computed(() => {
  const m = new Map()
  for (const d of devs.value) m.set(d.type_name, (m.get(d.type_name) || 0) + 1)
  return [...m.entries()]
})
const nAbn = computed(() => devs.value.filter((d) => d.status === 'offline' || d.status === 'warn').length)
const shown = computed(() => filterDevices(devs.value, { type: type.value, abnormal: abnormal.value }))
const sum = computed(() => data.value?.summary)
const pendingSt = computed(() => data.value?.station?.status === 'pending')
const gw = computed(() => {
  const g = data.value?.gateways || []
  if (!g.length) return ''
  return g.map((x) => `网关 ${x.id} ${x.online == null ? '未接入' : x.online ? '在线' : `离线${x.age_s != null ? ' ' + fmtAge(x.age_s) : ''}`}`).join(' · ')
})
const proc = computed(() => {
  if (data.value?.scene) return data.value.scene.process.map((x) => ({ k: x.label, v: x.value ?? '—', u: x.unit, c: x.color }))
  const p = data.value?.process
  if (!p) return []
  return [
    { k: '出口压力', v: fmtNum(p.p_outlet, 'MPa'), u: 'MPa', c: 'var(--q-pressure)' },
    { k: '储气罐压力', v: fmtNum(p.p_tank, 'MPa'), u: 'MPa', c: 'var(--q-pressure)' },
    { k: '全站功率', v: p.total_kw != null ? fmtNum(p.total_kw, 'kW') : '—', u: 'kW', c: 'var(--q-power)',
      sub: p.total_partial ? `缺表：${p.total_partial.covered}/${p.total_partial.of} 块有数` : '' },
    { k: '运行台数', v: String(p.running), u: `/ ${p.machines}`, sub: '按电表功率推断' },
  ]
})
const STATE = { LOAD: '加载', UNLOAD: '卸载', RUN: '运行', STOP: '停机' }
const DRIVE = { fixed: '定频', vsd: '变频', start_stop: '启停式' }

const rows = (d) => (expanded.value.has(d.code) ? d.points : d.points.filter((p) => p.primary || p.q !== 'ok' || p.over))
const hidden = (d) => d.points.length - rows(d).length
function toggle(code) {
  const s = new Set(expanded.value)
  s.has(code) ? s.delete(code) : s.add(code)
  expanded.value = s
}
const ago = (iso) => (iso ? fmtAge((Date.now() - Date.parse(iso)) / 1000) + '前' : '')
const limText = (p) => {
  if (!p.over || !p.limit) return ''
  return p.over === 'high' ? `高于上限 ${p.limit.high} ${p.unit}` : `低于下限 ${p.limit.low} ${p.unit}`
}

// 设备详情：复用工艺图侧栏（孪生布局里引用了本设备测点的设备，优先空压机）
const { layout, live } = useTwin(2000)
const sel = ref(null)
const twinFor = (code) => {
  const ds = (layout.value?.devices || []).filter((x) => Object.values(x.points || {}).some((p) => String(p.point).startsWith(code + ':')))
  return ds.find((x) => x.type === 'compressor') || ds[0] || null
}
const selDev = computed(() => (sel.value ? (layout.value?.devices || []).find((x) => x.id === sel.value) : null))
function detail(d) {
  const t = twinFor(d.code)
  if (t) { sel.value = sel.value === t.id ? null : t.id; return }
  openHistory(d)
}
function openHistory(d) {
  const keys = d.points.filter((p) => p.primary && p.unit).slice(0, 2).map((p) => `${d.code}:${p.key}`)
  router.push({ path: '/history', query: { points: keys.join(',') } })
}
</script>

<template>
  <main class="page" :aria-busy="!data">
    <div class="pg-head">
      <h1>实时监控</h1><span class="pg-sub d-only">{{ stName }} · 2 s 刷新 · 北京时间</span>
      <span class="sp"></span>
      <span class="pg-sub">{{ gw }}</span>
      <span class="pg-sub" v-if="data">更新 <b class="num">{{ hms(data.ts) }}</b></span>
    </div>
    <div v-if="err" class="err-line" role="alert">数据刷新失败（{{ err }}），{{ data ? `显示的是 ${hms(lastOk)} 的数据，` : '' }}自动重试中</div>

    <div v-if="data" class="rt-top">
      <section class="strip" :class="proc.length > 4 ? 'c3' : 'c4'" aria-label="工况">
        <div v-for="x in proc" :key="x.k"><small><i v-if="x.c" class="tb-sw" :style="{ background: x.c }"></i>{{ x.k }}</small>
          <span><span class="num">{{ pendingSt ? '—' : x.v }}</span><span class="u">{{ x.u }}</span></span><span v-if="x.sub" class="sub">{{ x.sub }}</span></div>
      </section>
      <section class="strip c5" aria-label="数据质量汇总">
        <div><small>设备在线</small><span><span class="num">{{ sum.devices_online }}</span><span class="u">/ {{ sum.devices }}</span></span></div>
        <div><small><span class="q q-ok"><i></i></span>测点正常</small><span><span class="num">{{ sum.ok }}</span><span class="u">/ {{ sum.points }}</span></span></div>
        <div :class="sum.stale ? 's-warn' : 's-zero'"><small><span class="q q-stale"><i></i></span>超时</small><span class="num">{{ sum.stale }}</span></div>
        <div :class="sum.offline ? 's-off' : 's-zero'"><small><span class="q q-off"><i></i></span>断线</small><span class="num">{{ sum.offline }}</span></div>
        <div :class="sum.over ? 's-warn' : 's-zero'"><small><span class="over">▲▼</span>越限</small><span class="num">{{ sum.over }}</span></div>
      </section>
    </div>

    <div v-if="data" class="bar scroll-x" role="toolbar" aria-label="筛选">
      <button type="button" class="chip abn" :class="{ on: abnormal }" :aria-pressed="abnormal" @click="abnormal = !abnormal">只看异常 <b>{{ nAbn }}</b></button>
      <button type="button" class="chip" :class="{ on: type === 'all' }" @click="type = 'all'">全部 <b>{{ devs.length }}</b></button>
      <button v-for="[t, n] in types" :key="t" type="button" class="chip" :class="{ on: type === t }" @click="type = t">{{ t }} <b>{{ n }}</b></button>
      <span class="sp d-only"></span>
      <span class="seg d-only"><button type="button" :class="{ on: view === 'cards' }" @click="view = 'cards'">卡片</button><button type="button" :class="{ on: view === 'table' }" @click="view = 'table'">列表</button></span>
    </div>

    <div v-if="data" class="grp"><h2>{{ stName }}</h2><small>{{ pendingSt ? '测点已建好，网关上报后自动接入' : '异常设备排在前面 · 断线 / 超时显示最后一次有效值' }}</small></div>

    <div v-if="data && !shown.length" class="awaiting">{{ abnormal ? '没有异常设备' : '本站没有可显示的设备' }}</div>

    <div v-if="data && view === 'cards'" class="devgrid">
      <article v-for="d in shown" :key="d.code" class="dc" :class="`dc-${d.status}`">
        <div class="dc-h">
          <div class="nm"><b>{{ d.name }}</b><small>{{ d.type_name }}{{ d.model ? ' · ' + d.model : '' }}<template v-if="d.last_good && d.status !== 'offline'"> · 更新 <span class="num">{{ hms(d.last_good) }}</span></template></small></div>
          <div class="dc-st">
            <span class="dst">{{ d.status_text }}</span>
            <span v-if="d.machine" class="mach" :class="`mach-${d.machine.state || 'none'}`" :title="`所计量的空压机：${d.machine.name}（${d.machine.rated_kw} kW ${DRIVE[d.machine.drive] || ''}），状态按电表功率推断`">
              <i v-if="d.machine.state" aria-hidden="true"></i>{{ d.machine.name.replace(/（.*）/, '') }} · {{ STATE[d.machine.state] || '未知' }}</span>
          </div>
        </div>
        <div v-if="d.status === 'offline'" class="dc-banner" role="status">
          {{ d.status_text }}<template v-if="d.last_good"> · 最后有效数据 <span class="num">{{ hms(d.last_good) }}</span>（{{ ago(d.last_good) }}）· 下面是最后值，仅供参考</template><template v-else> · 24 h 内没有有效数据</template>
        </div>
        <div class="pts">
          <div v-for="p in rows(d)" :key="p.key" class="pt" :class="[`p-${p.q}`, { 'p-over': p.over }]">
            <span class="k" :title="`${p.name}（${d.code}:${p.key}）· 预期 ${p.expected_interval_s} s 一次${p.measures ? ' · 测 ' + p.measures.name : ''}`">{{ p.name }}</span>
            <span class="v"><span v-if="p.q === 'stale' || p.q === 'offline'" class="last">最后值</span><span v-if="p.over" class="over" aria-hidden="true">{{ p.over === 'high' ? '▲' : '▼' }}</span><span class="num">{{ fmtPoint(p) }}</span></span><span class="u">{{ p.unit }}</span>
            <span class="t">{{ p.q === 'ok' ? '' : p.time ? hms(p.time) : '—' }}</span>
            <span class="qq"><span class="q" :class="Q[p.q].cls" :title="p.reason || Q[p.q].name" :aria-label="Q[p.q].name"><i aria-hidden="true"></i><template v-if="p.q !== 'ok'">{{ Q[p.q].name }}</template></span></span>
            <span v-if="p.over" class="lim">{{ limText(p) }}（越限只提示，不是告警阈值）</span>
            <span v-else-if="p.q === 'stale' && d.status !== 'offline'" class="why">{{ p.reason }}（预期 {{ p.expected_interval_s }} s 一次）</span>
            <span v-else-if="p.q === 'offline' && d.status !== 'offline'" class="why">断线：{{ p.reason }}</span>
          </div>
        </div>
        <div class="dc-foot">
          <button type="button" class="lnk" @click="detail(d)">详情 ›</button>
          <button type="button" class="lnk" @click="openHistory(d)">历史曲线 ›</button>
          <span class="sp"></span>
          <button v-if="hidden(d) > 0 || expanded.has(d.code)" type="button" class="lnk" @click="toggle(d.code)">{{ expanded.has(d.code) ? '收起' : `另有 ${hidden(d)} 个测点 · 展开` }}</button>
        </div>
      </article>
    </div>

    <section v-if="data && view === 'table'" class="panel">
      <table class="rt-table">
        <thead><tr><th>设备</th><th>测点</th><th class="r">值</th><th class="ucol">单位</th><th>更新时间</th><th>质量</th><th>说明</th></tr></thead>
        <tbody>
          <template v-for="d in shown" :key="d.code">
            <tr v-for="p in d.points" :key="d.code + p.key" :class="`p-${p.q}`">
              <td>{{ d.name }}</td><td :title="`${d.code}:${p.key}`">{{ p.name }}</td>
              <td class="r num" :style="p.over ? 'color:var(--unload);font-weight:600' : ''">{{ p.over === 'high' ? '▲ ' : p.over === 'low' ? '▼ ' : '' }}{{ fmtPoint(p) }}</td>
              <td class="ucol">{{ p.unit }}</td><td class="num">{{ p.time ? hms(p.time) : '—' }}</td>
              <td><span class="q" :class="Q[p.q].cls"><i aria-hidden="true"></i>{{ Q[p.q].name }}</span></td>
              <td class="pg-sub">{{ p.over ? limText(p) : p.reason }}</td>
            </tr>
          </template>
        </tbody>
      </table>
    </section>

    <p v-if="data" class="note">数据质量：<b>正常</b> = 预期周期内收到有效值；<b>超时</b> = 超过 max(15 s, 3 × 预期周期) 没有新值；<b>断线</b> = 网关离线、设备超过 max(60 s, 3 × 预期周期) 无应答（与告警「测点无数据」同一阈值）、4–20 mA 断线（&lt; 3.8 mA）或通讯失败；<b>越限</b>（▲▼）= 有效值超出该测点上下限，只是提示（压力上限 = 最高卸载设定 + 0.05 MPa，下限 = 出口压力告警下限；功率上限 = 额定 × 1.15）。时间为北京时间。</p>
    <div v-if="!data && !err" class="awaiting"><i aria-hidden="true"></i>加载中</div>

    <TwinSidebar v-if="selDev" class="rt-side" :dev="selDev" :d="live?.devices?.[sel]" :station-id="stationId" @close="sel = null" />
  </main>
</template>
