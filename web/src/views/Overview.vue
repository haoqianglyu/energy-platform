<script setup>
// 总览页（2026-11 shadcn 改版，设计稿 docs/design/shadcn/kanban.html + kd.css）。
// 只换呈现：数据请求与轮询（store 的 overview 1 s、AI 巡检 60 s、今日启停 60 s、工艺图 / 曲线各自的刷新）都没变。
// 三种站：实验台（启停式小机，diag.start_stop）/ 螺杆机站（浪费估算）/ 场景模块站（冷站，scene 下发 KPI / 趋势 / 诊断）。
import { computed, ref, watch, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import {
  Zap, Power, Activity, Droplet, Gauge, TriangleAlert, Server, Percent, ChevronRight, ChevronDown, Calendar, Download, FileText, Thermometer, Snowflake, Cpu,
} from '@lucide/vue'
import { overview, now, refreshNow, stations, stationId, products, pageOk, features } from '../store.js'
import { ackAlarm, getRuns } from '../api/client.js'
import { fmt, range, hhmm, hms, duration, STATION_TZ } from '../format.js'
import { quickRange } from '../ranges.js'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import TrendPair from '../components/TrendPair.vue'
import SceneTrends from '../components/SceneTrends.vue'
import ProcessCard from '../components/twin/ProcessCard.vue'
import Spark from '../components/Spark.vue'
import { trendArrow } from '../twin/state.js'
import { SHOW_MONEY } from '../config.js'
import AiBar from '../components/ai/AiBar.vue'
import LicenseNote from '../components/LicenseNote.vue'
import AiRead from '../components/kd/AiRead.vue'
import RollNumber from '../components/kd/RollNumber.vue'
import FadeIn from '../components/kd/FadeIn.vue'
import AlarmTable from '../components/kd/AlarmTable.vue'
import PageHeader from '../components/kd/PageHeader.vue'
import SiteCode from '../components/kd/SiteCode.vue'
import StartsByHour from '../components/kd/StartsByHour.vue'
import LevelBadge from '../components/kd/LevelBadge.vue'
import Est from '../components/kd/Est.vue'
import Fresh from '../components/kd/Fresh.vue'
import MismatchCard from '../components/kd/MismatchCard.vue'
import { freshState, serverNow, useTick } from '@/lib/fresh.js'
import { useAiLatest } from '../components/ai/useAi.js'
import { patrolState, diagFindings, findingByKey, startsByHour, savingText } from '../ai.js'
import '../styles/ai.css'

const router = useRouter()
const o = overview
const STATE = { LOAD: '加载', UNLOAD: '卸载', RUN: '运行', STOP: '停机', UNKNOWN: '未知' }
// 本站测点都还没接入（实验台等新站）：各卡片和曲线显示「等待接入」，不显示 0 或报错
const pending = computed(() => o.value?.site?.status === 'pending')
// 模拟站（实验台模拟、华东模拟厂）：设备「已接入（模拟）」，数据来自模拟器但走真实采集链路
const simulated = computed(() => !!o.value?.site?.simulated)
// 启停式机（实验台无油机）诊断：diag.start_stop
const ss = computed(() => o.value?.diag?.start_stop || null)
const MAX_STARTS = 12   // 启停频次阈值（次/h），与 diagFindings 默认一致
const ssRows = computed(() => {
  const x = ss.value
  if (!x) return []
  const t = x.sim_truth
  return [
    { k: '启停次数', v: String(x.starts ?? '—'), u: '次', note: `折合 ${fmt(x.starts_per_h, 1)} 次/h · 阈值 ${MAX_STARTS} 次/h`, bar: x.starts_per_h != null ? Math.min(100, (x.starts_per_h / MAX_STARTS) * 100) : null },
    { k: '运行率', v: fmt(x.run_pct, 1), u: '%', note: `运行 ${Math.round((x.run_s || 0) / 60)} min / 近 1 h` },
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
// 只对启停式小机（diag.start_stop）取；换站 / 跨日重新取，旧站的数不显示。同一请求的 starts_by_hour 画每小时启停柱图
const todayRuns = ref(null)
let runsTimer = null, runsGen = 0
const cstDay = () => new Date(Date.now() + 8 * 3600e3).toISOString().slice(0, 10)
async function loadTodayRuns() {
  const sid = stationId.value, my = ++runsGen
  if (sid == null || !ss.value) { todayRuns.value = null; return }
  const day = cstDay()
  try {
    const r = await getRuns(sid, Date.parse(`${day}T00:00:00+08:00`), Date.now(), ss.value.machine)   // 与 diag.start_stop 同一台机
    if (my === runsGen) todayRuns.value = { sid, day, starts: r.starts, byHour: r.starts_by_hour || {} }
  } catch { if (my === runsGen && todayRuns.value?.sid !== sid) todayRuns.value = null }
}
watch([stationId, () => !!ss.value], () => {
  clearInterval(runsTimer); todayRuns.value = null; loadTodayRuns()
  if (ss.value) runsTimer = setInterval(loadTodayRuns, 60e3)
}, { immediate: true })
onBeforeUnmount(() => clearInterval(runsTimer))
const runsToday = computed(() => {
  const t = todayRuns.value
  return t && t.sid === stationId.value && t.day === cstDay() ? t : null
})
const todayStarts = computed(() => runsToday.value?.starts ?? null)
const nowHour = () => Number(new Intl.DateTimeFormat('en-GB', { timeZone: STATION_TZ, hour: '2-digit', hourCycle: 'h23' }).format(new Date()))
const hourly = computed(() => {
  const t = runsToday.value
  if (!t) return null
  const vals = startsByHour(t.byHour, t.day, nowHour())
  const night = vals.slice(0, 7).reduce((a, v) => a + (v || 0), 0)
  return { vals, total: t.starts, night }
})

const KIND = { compressor: '空压机', meter: '电表', ai_module: '采集模块', sensor: '传感器', other: '其他' }
const devices = computed(() => (o.value?.devices || []).map((d) => ({
  ...d, kindName: KIND[d.kind] || d.kind,
  nPending: d.points.filter((p) => p.status === 'pending').length,
})))

// ---------- 页头 ----------
const clean = (s) => String(s ?? '').replace(/\s*[（(]模拟[)）]\s*$/, '')
const station = computed(() => (stations.value?.stations || []).find((s) => s.id === stationId.value) || null)
const siteName = computed(() => clean(o.value?.site?.name || station.value?.name || ''))
const siteCode = computed(() => o.value?.site?.id || station.value?.code || '')
const crumbs = computed(() => (o.value?.site?.path || station.value?.path || []).slice(1).map(clean))
const machines = computed(() => (o.value?.machines || []).map((m) => {
  const cls = { LOAD: 'load', RUN: 'load', UNLOAD: 'unload', STOP: 'off' }[m.state] || 'off'
  let extra = `今日运行 ${fmt(m.run_h_today, 1)} h`
  if (m.role === '调节') extra = `加卸载 ${m.cycles_1h} 次/h`
  if (m.state === 'STOP' && m.stopped_since) extra = `已停机 ${duration(now.value - Date.parse(m.stopped_since))}`
  if (pending.value) return { ...m, role: null, cls: 'off', label: '等待接入', pct: 0, extra: '电表未接入' }
  return { ...m, cls, label: STATE[m.state] || m.state, pct: Math.min(100, ((m.p_kw || 0) / m.rated_kw) * 100), extra }
}))
// 一句话描述：机组 + 储气罐设定（启停式写「启 / 停」，加卸载写「加载 / 卸载」）；场景站写设备 / 测点数
const siteDesc = computed(() => {
  const x = o.value
  if (!x) return ''
  const ms = x.machines || []
  const out = []
  if (ms.length) {
    const kw = (v) => fmt(v, v != null && v < 10 ? 1 : 0)
    out.push(ms.length > 2 ? `${ms.length} 台空压机 · 额定合计 ${kw(ms.reduce((a, m) => a + (m.rated_kw || 0), 0))} kW` : ms.map((m) => `${m.name} ${kw(m.rated_kw)} kW`).join('、'))
    const t = x.tank
    if (t?.load_mpa != null && t?.unload_mpa != null) {
      out.push(ss.value ? `启停式（${fmt(t.load_mpa, 2)} 启 / ${fmt(t.unload_mpa, 2)} 停 MPa）` : `加载 ${fmt(t.load_mpa, 2)} / 卸载 ${fmt(t.unload_mpa, 2)} MPa`)
    }
  } else {
    if (x.devices?.length) out.push(`${x.devices.length} 台设备`)
    if (x.site?.points?.total) out.push(`${x.site.points.total} 个测点`)
  }
  return out.join(' · ')
})
const tick = useTick()
const LIVE_DOT = { ok: 'bg-success', late: 'bg-warning', dead: 'bg-destructive' }
const live = computed(() => {
  const x = o.value
  if (!x) return { dot: 'bg-muted-foreground', text: '连接中' }
  if (pending.value) return { dot: 'border border-muted-foreground bg-transparent', text: '等待接入' }
  if (x.gateway?.online === false) return { dot: 'bg-destructive', text: `网关离线${x.gateway.last_seen ? ` · 数据截至 ${hms(x.gateway.last_seen)}` : ''}`, at: true }
  // 请求卡住时手里还是上一次的「在线」：点的颜色跟着数据时间走，不和旁边的「没更新」打架
  tick.value
  const st = x.gateway?.last_seen ? freshState((serverNow() - Date.parse(x.gateway.last_seen)) / 1000, 'live') : 'dead'
  return { dot: LIVE_DOT[st], text: st === 'ok' ? '实时 · 5 s 刷新' : '最近一次上报', at: true }
})
// 时间范围（页头）：驱动曲线卡。空压站 → TrendPair（近 1 h / 24 h / 昨天 / 7 天，卡内还可选 10 min / 30 天 / 自定义）；场景站 → SceneTrends（24 h / 7 天）
const trendRange = ref({ key: '1h' })
const sceneRange = ref('24h')
watch(stationId, () => { trendRange.value = { key: '1h' }; sceneRange.value = '24h' })
const yday = () => quickRange('yesterday')
const RANGE_TABS = [['1h', '近 1 h'], ['24h', '近 24 h'], ['yesterday', '昨天'], ['7d', '近 7 天']]
const SCENE_TABS = [['24h', '近 24 h'], ['7d', '近 7 天']]
const rangeTab = computed(() => {
  if (sc.value) return sceneRange.value
  const r = trendRange.value
  if (r.key === 'custom') return r.start === yday().start && r.end === yday().end ? 'yesterday' : null
  return r.key
})
function pickRange(k) {
  if (sc.value) { sceneRange.value = k; return }
  trendRange.value = k === 'yesterday' ? { key: 'custom', ...yday() } : { key: k }
}
const md = (ms) => new Intl.DateTimeFormat('zh-CN', { timeZone: STATION_TZ, month: 'numeric', day: 'numeric' }).format(new Date(ms))
const dateText = computed(() => {
  const r = sc.value ? { key: sceneRange.value } : trendRange.value
  if (r.key === 'custom' && r.start) {
    const a = md(r.start), b = md(r.end - 1)
    return a === b ? a : `${a} – ${b}`
  }
  const span = { '10m': 600e3, '1h': 3600e3, '24h': 86400e3, '7d': 7 * 86400e3, '30d': 30 * 86400e3 }[r.key] || 0
  const a = md(now.value - span), b = md(now.value)
  return a === b ? b : `${a} – ${b}`
})

// ---------- KPI ----------
// 场景模块站（冷站）：KPI / 趋势 / 诊断发现全部由 api 按场景配置下发（config/scenes/{站码}.yaml），这里只负责画
const sc = computed(() => o.value?.scene || null)
const FSEV = { warn: '待改进', info: '提示', ok: '正常' }
// 类别色只点在 KPI 图标上（暖色 / 深色；冷浅色仍是 muted），数字不染色
// 加色稿 §5：告警 / 在线设备的图标和管理平台同一对象色；告警数字保持正文色，级别看状态徽标
const KOBJ = { 告警: 'alarm', 在线设备: 'device' }
const KCAT = { 今日用电: 'energy', 比功率: 'energy', 今日启停: 'cycles', 运行率: 'load', 加载率: 'load', 泄漏估算: 'leak', 储气罐压力: 'pressure', 总管压力: 'pressure', 冷站综合能效: 'energy', 冷站总功率: 'energy', 冷冻水供水温度: 'pressure', 运行主机: 'load' }
const ICON = {
  今日用电: Zap, 今日启停: Power, 运行率: Activity, 比功率: Gauge, 加载率: Percent, 在线设备: Server, 告警: TriangleAlert,
  泄漏估算: Droplet, 储气罐压力: Gauge, 总管压力: Gauge, 冷站综合能效: Gauge, 冷站总功率: Zap, 冷冻水供水温度: Thermometer, 运行主机: Snowflake,
}
const kpis = computed(() => {
  if (sc.value) return sc.value.kpis.map((x) => ({ ...x, value: x.value ?? '—' }))
  const k = o.value?.kpis
  if (!k) return []
  const since = k.energy_today_since ? hhmm(k.energy_today_since) : '00:00'
  const vs = k.energy_vs_yesterday_pct
  if (pending.value) {
    const p = o.value.site.points
    return ['今日用电', '比功率', '加载率', '在线设备', '储气罐压力', '告警'].map((label) => ({
      label, wait: true, est: label === '比功率', sub: `测点 ${p.pending}/${p.total} 未接入` }))
  }
  // 小趋势线：近 12 h 每小时（诊断小时聚合）；箭头 = 最后一个完整小时 vs 前 3 小时均值。
  // 用电、比功率「降是好」→ 降显示绿；加载率升是好（空载少）
  const H = o.value?.trend?.hours || []
  const tr = (key, lower, color, name) => ({ spark: H.map((h) => h[key]), arrow: trendArrow(H, key, lower), color, sparkLabel: `${name}近 ${H.length} 小时趋势` })
  const a = k.alarms
  const x = ss.value
  const mState = machines.value.length === 1 ? `空压机${machines.value[0].label}` : machines.value.length ? `运行 ${k.devices.running} 台 · 停机 ${k.devices.stopped} 台` : ''
  return [
    k.energy_today_partial
      ? { label: '今日用电', value: '—', unit: 'kWh', sub: `缺表：${k.energy_today_partial.covered}/${k.energy_today_partial.of} 块电表有数据（小计 ${fmt(k.energy_today_partial.subtotal, 1)} kWh，不当全站）` }
      : { label: '今日用电', value: fmt(k.energy_today_kwh, k.energy_today_kwh != null && k.energy_today_kwh < 10 ? 2 : 0), unit: 'kWh', sub: `${since}–${hhmm(now.value)} · 较昨日同时段`, delta: vs == null ? null : { text: (vs >= 0 ? '+' : '−') + Math.abs(vs).toFixed(1) + '%', good: vs < 0 }, ...(x ? {} : tr('kwh', true, 'var(--ui-chart-2)', '每小时用电')) },
    // 启停式小机（实验台）不显示比功率（审查 E2），换成今日启停（与 AI 巡检条同口径，/api/runs 今日 starts）；副文字给近 1 h
    x
      ? { label: '今日启停', value: String(todayStarts.value ?? '—'), unit: '次', sub: `近 1 h ${x.starts ?? '—'} 次 · 阈值 ${MAX_STARTS} 次/h` }
      : { label: '比功率', est: true, value: fmt(k.sp?.value, 2), unit: 'kW/(m³/min)', sub: `近 ${(k.sp?.window_min ?? 60) % 60 === 0 ? (k.sp?.window_min ?? 60) / 60 + ' h' : k.sp.window_min + ' min'} · 排气 ${fmt(k.sp?.outlet_mpa, 2)} MPa · 覆盖率 ${fmt(k.sp?.coverage_pct, 0)}%`, ...tr('sp', true, 'var(--ui-chart-2)', '每小时比功率') },
    x
      ? { label: '运行率', value: fmt(x.run_pct, 1), unit: '%', sub: `近 1 h · 运行 ${Math.round((x.run_s || 0) / 60)} min` }
      : { label: '加载率', value: fmt(k.load_rate_pct, 0), unit: '%', sub: '近 1 h · 运行机组平均', ...tr('load_rate', false, 'var(--ui-chart-1)', '每小时加载率') },
    x
      ? { label: '泄漏估算', est: true, value: x.leak ? fmt(x.leak.q_lpm, 2) : '—', unit: 'L/min', sub: x.leak ? `保压段压降法 · 占排气 ${fmt(x.leak.share_of_fad_pct, 1)}%` : '近 1 h 无足够长的保压段' }
      : { label: '在线设备', value: String(k.devices.online), unit: `/ ${k.devices.total}`, sub: `运行 ${k.devices.running} · 停机 ${k.devices.stopped}` },
    // 没接罐压测点的站不出这张卡（和工艺图同一个来源，见 presOf）
    presOf('tank').st !== 'none' && { label: '储气罐压力', value: presOf('tank').v, unit: presOf('tank').st === 'ok' ? 'MPa' : '', subs: [presOf('header').st === 'ok' && `${x ? '出口' : '总管'} ${presOf('header').v} MPa`, mState].filter(Boolean) },
    presOf('tank').st === 'none' && presOf('header').st !== 'none' && { label: '总管压力', value: presOf('header').v, unit: presOf('header').st === 'ok' ? 'MPa' : '', sub: mState },
    // 告警口径统一：活动（未恢复）/ 未确认（含已恢复未确认）。展示模式、3D、工艺图同一套数
    { label: '告警', value: String(a.active ?? 0), unit: '条进行中', sub: `未确认 ${a.unacked} · 今日 ${a.today} · 严重 ${a.critical}`, alert: (a.active ?? 0) > 0 },
  ].filter(Boolean)
})
const kpiCols = computed(() => Math.max(1, Math.min(6, kpis.value.length)))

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
const WICON = { unload: '空', leak: '漏', band: '压' }
const WCOLOR = { unload: 'var(--waste-unload)', leak: 'var(--waste-leak)', band: 'var(--waste-band)' }

const alarms = computed(() => o.value?.alarms || [])
const alarmSum = computed(() => {
  const a = o.value?.kpis?.alarms
  return a ? `进行中 ${a.active ?? 0} · 未确认 ${a.unacked} · 今日 ${a.today}` : ''
})
// 罐压（tank）、总管压力（header）：后端和工艺图取同一个来源。ok 有读数；lost 接了但断数；none 没接、或图上还没核对 → 整格不出，不留横杠
const presOf = (k) => {
  const p = o.value?.pressure?.[k], v = p ? p.p_mpa : o.value?.[k]?.p_mpa, st = p?.state ?? (v == null ? 'none' : 'ok')   // 后端还没更新时退回旧字段
  return { st, v: st === 'ok' ? fmt(v, 3) : '断数' }
}
const pres = (k, name) => { const p = presOf(k); return p.st === 'none' ? [] : [{ k: name, v: p.v, u: p.st === 'ok' ? 'MPa' : '', c: 'var(--ui-chart-1)' }] }
// 手机顶部固定摘要条（总功率 / 罐压 / 总管压力；场景站取 process 前 3 项）
const QCOLOR = { 'var(--q-power)': 'var(--ui-chart-2)', 'var(--q-pressure)': 'var(--ui-chart-1)' }
const msum = computed(() => {
  const x = o.value
  if (!x) return null
  if (sc.value) return sc.value.process.slice(0, 3).map((m) => ({ k: m.label, v: m.value ?? '—', u: m.unit, c: QCOLOR[m.color] || m.color || 'var(--ui-muted-foreground)' }))
  const p = x.total_kw_partial
  return [
    { k: '总功率', v: x.total_kw != null ? fmt(x.total_kw, 1) : p ? `小计 ${fmt(p.subtotal, 1)}` : '—', u: 'kW', c: 'var(--ui-chart-2)' },
    ...pres('tank', '罐压'), ...pres('header', '总管压力'),
  ]
})
// AI 巡检：站点未启用（冷站等）→ 不显示巡检条，也不显示 AI 解读
// 产品决策「总览卡片跟着模块显示」（P1-12）：没开通设备运维 = 不出 AI 巡检条 / 诊断报告入口、不出工艺图卡片，也不发 /ai/latest、/twin/* 请求
const ops = computed(() => products.value.includes('ops'))
const ai = useAiLatest(60000, ops)
const aiState = computed(() => patrolState(ai.data.value))
const aiOn = computed(() => aiState.value.kind !== 'disabled')
// 实验台（启停式小机）诊断发现：平台诊断数据生成，key 与 AI 发现一致，卡片下按 key 挂 AI 解读（匹配不到不显示）
const diagF = computed(() => (pending.value ? [] : diagFindings(o.value)).map((f) => {
  const fa = aiOn.value ? findingByKey(aiState.value.shown, f.key) : null
  return { ...f, ai: fa, sv: savingText(fa?.saving) }
}))
const DIAG_CHART = { leak: 'site:p_tank', stop_pressure_high: 'site:p_tank', starts_frequency: 'site:p_total,site:p_tank' }
// 诊断发现卡：第一条默认展开，其余点标题展开（设计稿）
const openF = ref(new Set())
const firstF = computed(() => diagF.value[0]?.key)
watch(firstF, (k) => { openF.value = new Set(k ? [k] : []) }, { immediate: true })
const toggleF = (k) => { const s = new Set(openF.value); s.has(k) ? s.delete(k) : s.add(k); openF.value = s }
async function ack(a) { await ackAlarm(a.id); refreshNow() }
// 批量确认：逐条调 ackAlarm（失败时返回 false），全部结束后只刷新一次；返回失败的 id 给表格保留选中
async function ackMany(list) {
  const failed = []
  for (const a of list) { if (!(await ackAlarm(a.id))) failed.push(a.id) }
  refreshNow()
  return failed
}
// 告警 subject（设备 code）→ 设备名
const devNames = computed(() => Object.fromEntries([...(o.value?.devices || []), ...(o.value?.machines || [])].filter((d) => d.id || d.code).map((d) => [d.code || d.id, d.name])))

// 诊断发现折叠：超过 3 条时默认只显示前 3 条（「待改进」排前），底部「查看全部」就地展开
const FOLD_N = 3
const LV_RANK = { 待改进: 0, 提示: 1, 正常: 2 }
const allF = ref({ diag: false, sc: false })
watch(stationId, () => { allF.value = { diag: false, sc: false } })
function folded(list, lv, k) {
  if (list.length <= FOLD_N) return list
  const s = [...list].sort((a, b) => (LV_RANK[lv(a)] ?? 1) - (LV_RANK[lv(b)] ?? 1))
  return allF.value[k] ? s : s.slice(0, FOLD_N)
}
const diagShown = computed(() => folded(diagF.value, (f) => f.level, 'diag'))
const scShown = computed(() => folded(sc.value?.findings || [], (f) => FSEV[f.severity] || f.severity, 'sc'))
const toggleAll = (k) => { allF.value = { ...allF.value, [k]: !allF.value[k] } }
const goReport = (print) => router.push({ path: '/report', query: print ? { print: '1' } : {} })

// 卡片外观（shadcn Card 的紧凑版：设计稿 kd.css .card / .card-h / .card-c）
const CARD = 'rounded-xl border bg-card text-card-foreground shadow-xs'
const LINK = 'inline-flex h-7 shrink-0 items-center gap-1 rounded-md px-2 text-xs font-medium hover:bg-accent [&_svg]:size-3'
</script>

<template>
  <main class="ui-scope kd-ov flex min-w-0 flex-col gap-4 px-6 pb-8 pt-5 text-sm text-foreground max-[600px]:gap-3 max-[600px]:px-3 max-[600px]:pt-0" :aria-busy="!o">
    <!-- 手机：顶部固定摘要条 -->
    <div v-if="msum" class="sticky top-0 z-15 -mx-3 hidden border-b bg-background/95 px-3 py-2 backdrop-blur max-[600px]:flex" aria-label="实时摘要">
      <div v-for="(m, i) in msum" :key="m.k" :class="cn('flex min-w-0 flex-1 flex-col gap-px', i && 'ml-2.5 border-l pl-2.5')">
        <small class="flex items-center gap-1.5 text-xs text-muted-foreground"><i class="inline-block h-0.5 w-3 rounded-sm" :style="{ background: m.c }" />{{ m.k }}</small>
        <span class="truncate"><span class="text-[17px] font-semibold tabular-nums">{{ m.v }}</span><span class="ml-0.5 text-xs text-muted-foreground">{{ m.u }}</span></span>
      </div>
    </div>

    <!-- 页头：面包屑 / 标题 + 站点码（悬停或点一下才显示，SiteCode）/ 描述；右侧实时状态、时间范围、日报 / 诊断报告 -->
    <PageHeader :crumbs="crumbs" current="总览" :title="siteName || '总览'" :desc="siteDesc">
      <template #title><SiteCode :code="siteCode" /></template>
      <span class="mr-1.5 inline-flex items-center gap-1.5 text-[12.5px] whitespace-nowrap text-muted-foreground tabular-nums" aria-live="off"><span :class="cn('size-1.5 rounded-full', live.dot)" />{{ live.text }}<template v-if="live.at"> · <Fresh :at="o.gateway?.last_seen" no-dot missing empty="超过 1 小时没更新" /></template></span>
      <span class="-mr-1 text-xs text-muted-foreground max-[1100px]:hidden" aria-hidden="true" title="只驱动曲线；KPI 固定为今日 / 近 1 h">曲线</span>
      <div class="inline-flex h-8 items-center rounded-lg bg-muted p-0.75 text-muted-foreground" role="group" aria-label="曲线时间范围">
        <button v-for="[k, l] in (sc ? SCENE_TABS : RANGE_TABS)" :key="k" type="button" :aria-pressed="rangeTab === k" @click="pickRange(k)"
                :class="cn('inline-flex h-full items-center rounded-md px-2.5 text-[13px] font-medium whitespace-nowrap transition-colors', rangeTab === k ? 'bg-background text-foreground shadow-sm dark:bg-input/[0.13]' : 'hover:text-foreground')">{{ l }}</button>
      </div>
      <span class="inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-[13px] font-medium whitespace-nowrap tabular-nums" title="曲线时间范围（北京时间）"><Calendar class="size-3.5 text-muted-foreground" />{{ dateText }}</span>
      <template v-if="aiOn">
        <Button variant="outline" size="sm" title="打开今日诊断报告并打印 / 导出 PDF" @click="goReport(true)"><Download class="size-3.5" />导出日报</Button>
        <Button size="sm" @click="goReport(false)"><FileText class="size-3.5" />诊断报告</Button>
      </template>
    </PageHeader>

    <LicenseNote v-if="ai.errorCode.value === 'license_suspended'" what="AI 巡检" class="mx-6 mb-3 max-[900px]:mx-3" />
    <AiBar v-else-if="aiOn" :ai="ai.data.value" :patrols="ai.patrols.value" :site="stationId" @open="ai.loadPatrols()" />
    <div v-if="sc?.notice" class="flex items-center gap-2 rounded-lg border border-l-[3px] border-l-warning bg-warning/7 px-3 py-2 text-[13px] text-muted-foreground" role="note">{{ sc.notice }}</div>

    <!-- KPI：6 张卡（场景站按下发的个数） -->
    <section class="grid gap-3 max-[1180px]:!grid-cols-3 max-[600px]:!grid-cols-2" :style="{ gridTemplateColumns: `repeat(${kpiCols}, minmax(0, 1fr))` }" aria-label="关键指标">
      <FadeIn v-for="(k, i) in kpis" :key="k.label" :delay="i * 0.04" :class="cn(CARD, 'min-w-0 px-[18px] pb-3.5 pt-4 max-[600px]:px-3.5 max-[600px]:pt-3')">
        <div class="flex items-center justify-between gap-2 text-[13px] font-medium">
          <span class="flex min-w-0 items-center gap-1.5"><span class="truncate">{{ k.label }}</span><Est v-if="k.est" />
            <span v-if="k.grade" :class="cn('inline-flex h-[18px] items-center rounded-sm border px-1.5 text-[11px] font-normal', k.grade.tone === 'good' ? 'border-success/30 text-success-ink' : k.grade.tone === 'warn' ? 'border-warning/40 text-warning-ink' : 'text-muted-foreground')" title="kW/RT 标尺：< 0.70 优、0.70–0.85 良、> 0.85 待改进">{{ k.grade.name }}</span></span>
          <component :is="ICON[k.label] || Cpu" :class="cn('size-4 shrink-0', KOBJ[k.label] || KCAT[k.label] ? '' : 'text-muted-foreground')" :style="KOBJ[k.label] ? { color: `var(--ui-obj-${KOBJ[k.label]})` } : KCAT[k.label] ? { color: `var(--ui-kpi-icon-${KCAT[k.label]})` } : null" aria-hidden="true" />
        </div>
        <div v-if="k.wait" class="mt-2.5 text-xl leading-[1.4] font-medium text-muted-foreground">等待接入</div>
        <div v-else class="mt-2.5 flex flex-wrap items-baseline gap-x-1">
          <RollNumber :value="k.value" :class="cn('font-serif text-[26px] leading-[1.1] font-semibold tracking-[-.02em] max-[600px]:text-[22px]')" />
          <span class="min-w-0 text-[13px] text-muted-foreground [overflow-wrap:anywhere]">{{ k.unit }}</span>
        </div>
        <div class="mt-1.5 text-xs leading-snug text-muted-foreground"><span v-for="s in k.subs || []" :key="s" class="mr-2 inline-block">{{ s }}</span>{{ k.sub }}<template v-if="k.delta"> <span :class="k.delta.good ? 'text-success-ink' : 'text-warning-ink'">{{ k.delta.text }}</span></template></div>
        <div v-if="k.spark && !k.wait" class="mt-2 flex min-h-5 items-center gap-2">
          <Spark :values="k.spark" :color="k.color" :label="k.sparkLabel" />
          <span v-if="k.arrow" :class="cn('inline-flex items-center gap-0.5 text-xs whitespace-nowrap tabular-nums', k.arrow.good == null ? 'text-muted-foreground' : k.arrow.good ? 'text-success-ink' : 'text-destructive')"
                :title="'最后一个完整小时 vs 前 3 小时均值' + (k.arrow.good == null ? '' : k.arrow.good ? '（向好）' : '（变差）')">
            {{ k.arrow.dir === 'up' ? '▲' : k.arrow.dir === 'down' ? '▼' : '—' }} {{ Math.abs(k.arrow.pct).toFixed(1) }}%<small class="text-muted-foreground">/h</small></span>
        </div>
      </FadeIn>
    </section>

    <div class="grid grid-cols-[minmax(0,1fr)_452px] items-start gap-4 max-[1280px]:grid-cols-[minmax(0,1fr)_400px] max-[1100px]:grid-cols-1 max-[600px]:gap-3">
      <div class="flex min-w-0 flex-col gap-4 max-[600px]:gap-3">
        <ProcessCard v-if="ops" />
        <SceneTrends v-if="sc" v-model:range="sceneRange" :trends="sc.trends" :notice="sc.notice" />
        <TrendPair v-else v-model:range="trendRange" />

        <section v-if="ss && hourly" :class="CARD">
          <div class="flex items-start gap-3 px-5 pt-4 max-[600px]:px-4">
            <div class="min-w-0"><h2 class="text-[15px] font-semibold leading-snug">每小时启停次数</h2>
              <p class="mt-0.5 text-[13px] text-muted-foreground">今日合计 {{ hourly.total ?? '—' }} 次 · 阈值 {{ MAX_STARTS }} 次/h<template v-if="hourly.night"> · 夜间 0–7 点仍有 {{ hourly.night }} 次启停 = 无人用气时在漏</template></p></div>
            <router-link :class="cn(LINK, 'ml-auto')" :to="{ path: '/history', query: { points: 'site:p_total,site:p_tank', range: '24h' } }">历史曲线<ChevronRight /></router-link>
          </div>
          <div class="px-5 pb-4 pt-3 max-[600px]:px-4"><StartsByHour :values="hourly.vals" :threshold="MAX_STARTS" /></div>
        </section>

        <section v-if="pending || simulated" :class="CARD">
          <div class="flex items-start gap-3 px-5 pt-4 max-[600px]:px-4">
            <div class="min-w-0"><h2 class="text-[15px] font-semibold leading-snug">接入清单</h2>
              <p class="mt-0.5 text-[13px] text-muted-foreground">{{ simulated && !pending ? '数据来自模拟器（走真实采集链路），真机到货后切换数据源' : '测点已建好，网关上报后自动变为已接入' }}</p></div>
            <router-link v-if="pageOk('realtime')" :class="cn(LINK, 'ml-auto')" to="/realtime" data-testid="ov-to-realtime">实时监控<ChevronRight /></router-link>
          </div>
          <!-- 每台设备一格（Fable 视觉审 4）：测点明细在实时监控页 -->
          <ul class="grid grid-cols-[repeat(auto-fill,minmax(240px,1fr))] gap-2.5 px-5 pb-4 pt-3 max-[600px]:px-4">
            <li v-for="d in devices" :key="d.code" class="min-w-0 rounded-lg border px-3 py-2.5 text-xs">
              <div class="flex items-center gap-1.5 text-[12.5px] font-medium"><span class="truncate">{{ d.name }}</span>
                <span :class="cn('ml-auto inline-flex shrink-0 items-center gap-1.5 text-[11.5px] font-normal', d.points.length && d.nPending ? 'text-warning-ink' : 'text-muted-foreground')">
                  <span :class="cn('size-1.5 rounded-full', !d.points.length ? 'bg-muted-foreground' : d.nPending ? 'border border-muted-foreground' : simulated ? 'bg-warning' : 'bg-success')" />
                  {{ d.points.length ? (d.nPending ? `${d.nPending} 个测点未接入` : simulated ? '已接入（模拟）' : '已接入') : d.kind === 'compressor' ? '由电表计量' : '经采集模块接入' }}</span></div>
              <div class="mt-1 truncate font-mono text-[11.5px] text-muted-foreground">{{ d.model }}<template v-if="d.points.length"> · {{ d.points.length }} 测点</template></div>
            </li>
          </ul>
        </section>
      </div>

      <div class="kd-sticky-aside flex min-w-0 flex-col gap-4 max-[600px]:gap-3">
        <!-- 场景站（冷站）诊断发现：api 下发 -->
        <section v-if="sc" :class="CARD">
          <div class="flex items-start gap-3 px-5 pt-4 max-[600px]:px-4">
            <div class="min-w-0"><h2 class="flex items-center gap-2 text-[15px] font-semibold leading-snug">诊断发现<Est /></h2>
              <p class="mt-0.5 text-[13px] text-muted-foreground">近 24 h · 自动识别<template v-if="sc.findings.length"> · {{ sc.findings.length }} 条</template><template v-if="sc.findings_at"> · <Fresh :at="sc.findings_at" tier="diag" /></template></p></div>
          </div>
          <div class="flex flex-col gap-2.5 px-5 pb-4 pt-3 max-[600px]:px-4">
            <p v-if="!sc.findings.length" class="text-[13px] text-muted-foreground">数据积累中（需要至少 1 h 运行数据）</p>
            <article v-for="f in scShown" :key="f.key" class="rounded-[10px] border p-3.5">
              <h3 class="flex items-start gap-2 text-sm font-semibold"><LevelBadge :level="FSEV[f.severity] || f.severity" class="mt-px" /><span class="min-w-0 leading-normal">{{ f.title }}</span></h3>
              <ul class="mt-2.5 flex flex-col gap-1.5 text-[13px] leading-relaxed text-muted-foreground">
                <li v-for="e in f.evidence" :key="e" class="flex items-baseline gap-2 before:size-1 before:shrink-0 before:-translate-y-0.5 before:rounded-full before:bg-muted-foreground">{{ e }}</li>
              </ul>
              <div v-if="f.estimate" class="mt-2.5 flex flex-wrap items-baseline gap-1.5"><span class="text-lg font-semibold tracking-tight tabular-nums">{{ f.estimate.kwh_yr[0] }}–{{ f.estimate.kwh_yr[1] }}</span><span class="text-xs text-muted-foreground">{{ f.estimate.unit }}</span><Est />
                <span class="basis-full text-[11.5px] leading-normal text-muted-foreground">{{ f.estimate.basis }}</span></div>
              <p v-if="f.suggestion" class="mt-2 text-[13px] leading-relaxed"><span class="text-muted-foreground">建议：</span>{{ f.suggestion }}</p>
              <div v-if="f.chart" class="mt-2"><router-link :class="cn(LINK, '-ml-2')" :to="{ path: '/history', query: { points: f.chart.join(','), range: '24h' } }">看曲线<ChevronRight /></router-link></div>
            </article>
            <p v-if="sc.findings_note" class="text-xs text-muted-foreground">{{ sc.findings_note }}</p>
          </div>
          <div v-if="sc.findings.length > FOLD_N" class="flex items-center border-t px-5 py-2 text-[13px] text-muted-foreground max-[600px]:px-4">
            <span v-if="!allF.sc">另有 {{ sc.findings.length - FOLD_N }} 条</span>
            <button type="button" :class="cn(LINK, 'ml-auto -mr-2')" :aria-expanded="allF.sc" @click="toggleAll('sc')">{{ allF.sc ? '收起' : `查看全部 ${sc.findings.length} 条` }}<ChevronRight :class="allF.sc && '-rotate-90'" /></button>
          </div>
        </section>

        <!-- 每年浪费估算（螺杆机站）：实验台（启停式小机）不显示（全是 0 没有意义）；金额行按 config.js:SHOW_MONEY 开关 -->
        <section v-if="!sc && !ss && (waste || pending)" :class="CARD">
          <div class="flex items-start gap-3 px-5 pt-4 max-[600px]:px-4">
            <div class="min-w-0"><h2 class="flex items-center gap-2 text-[15px] font-semibold leading-snug">每年浪费估算<Est /></h2>
              <p class="mt-0.5 text-[13px] text-muted-foreground">按近期实测外推</p></div>
            <router-link v-if="aiOn" :class="cn(LINK, 'ml-auto')" to="/report">诊断报告<ChevronRight /></router-link>
            <span v-else-if="ops" class="ml-auto text-xs text-muted-foreground">报告（规划中）</span>
          </div>
          <div class="px-5 pb-4 pt-3 max-[600px]:px-4">
            <template v-if="waste">
              <div v-if="waste.weak" class="mb-2 inline-flex rounded-md border border-dashed px-2 py-0.5 text-xs" :title="`外推只用了 ${waste.sampleText} 数据，不足 7 天：没有覆盖周末、班次和季节变化`">样本不足，仅示意 · 已有 {{ waste.sampleText }} 数据（不足 7 天）</div>
              <div class="flex flex-wrap items-baseline gap-1.5"><span :class="cn('font-semibold tracking-tight tabular-nums', waste.weak ? 'text-[22px] text-muted-foreground' : 'text-[28px]')">{{ range(waste.kwh_wan) }}</span><span class="text-[13px] text-muted-foreground">万 kWh / 年</span></div>
              <div v-if="SHOW_MONEY" class="mt-0.5 text-[13px] text-muted-foreground">折合 <span class="font-medium text-foreground tabular-nums">{{ range(waste.cny_wan) }}</span> 万元 / 年</div>
              <div v-if="waste.items.some((i) => i.unavailable)" class="mt-0.5 text-xs text-muted-foreground">合计不含：{{ waste.items.filter((i) => i.unavailable).map((i) => i.name).join('、') }}（暂不可估）</div>
              <div class="mt-3 flex flex-col">
                <!-- 每项：[图标][标题 / 说明][数值][单位] + 区间条；数值右对齐等宽数字 -->
                <div v-for="r in waste.items" :key="r.key" class="grid grid-cols-[18px_minmax(0,1fr)_auto_4.4em] items-baseline gap-x-2 gap-y-0.5 border-t py-2.5 first:border-t-0"
                     :title="r.unavailable ? `${r.name}：暂不可估` : `${r.name}：${range(r.kwh_wan)} 万 kWh` + (SHOW_MONEY ? `，${range(r.cny_wan)} 万元` : '')">
                  <span class="inline-flex size-[18px] items-center justify-center self-center rounded-[4px] text-[11px] font-bold text-white" :style="{ background: WCOLOR[r.key] || 'var(--ui-chart-5)' }" aria-hidden="true">{{ WICON[r.key] }}</span>
                  <span :class="cn('text-[13px]', r.unavailable && 'text-muted-foreground')">{{ r.name }}</span>
                  <span :class="cn('justify-self-end text-[13px] font-medium tabular-nums', r.unavailable && 'text-muted-foreground')">{{ r.unavailable ? '—' : range(r.kwh_wan) }}</span><span class="text-xs whitespace-nowrap text-muted-foreground">万 kWh</span>
                  <small class="col-start-2 text-xs leading-snug text-muted-foreground">{{ r.unavailable ? '暂不可估：' + r.method.replace(/.*（(.*)）/, '$1') : r.method }}</small>
                  <template v-if="SHOW_MONEY"><span class="col-start-3 justify-self-end text-xs tabular-nums text-muted-foreground">{{ r.unavailable ? '—' : range(r.cny_wan) }}</span><span class="text-xs text-muted-foreground">万元</span></template>
                  <div class="relative col-span-full mt-1.5 h-1.5 rounded-full bg-muted" role="img" :aria-label="r.unavailable ? '暂不可估' : `区间 ${range(r.kwh_wan)} 万 kWh`">
                    <span v-if="!r.unavailable" class="absolute inset-y-0 rounded-full" :style="{ left: pct(r.kwh_wan[0]), width: pct(r.kwh_wan[1] - r.kwh_wan[0]), background: WCOLOR[r.key] || 'var(--ui-chart-1)' }" />
                  </div>
                </div>
                <div class="mt-1 flex justify-between text-[11px] text-muted-foreground tabular-nums" aria-hidden="true"><span v-for="t in waste.ticks" :key="t">{{ t }}{{ t === waste.max ? ' 万 kWh' : '' }}</span></div>
              </div>
              <p class="mt-3 rounded-md bg-muted px-3 py-2 text-xs leading-normal text-muted-foreground">{{ waste.note }}</p>
            </template>
            <div v-else-if="pending" class="awaiting"><i aria-hidden="true"></i>等待接入</div>
          </div>
        </section>

        <!-- 实验台诊断发现 + AI 解读 -->
        <section v-if="diagF.length" :class="CARD">
          <div class="flex flex-wrap items-start gap-3 px-5 pt-4 max-[600px]:px-4">
            <div class="min-w-0"><h2 class="flex items-center gap-2 text-[15px] font-semibold leading-snug">诊断发现<Est /></h2>
              <p class="mt-0.5 text-[13px] text-muted-foreground">近 1 h · 自动识别 · {{ diagF.length }} 条<template v-if="o?.diag?.computed_at"> · <Fresh :at="o.diag.computed_at" tier="diag" /></template></p></div>
            <span v-if="aiOn" class="ml-auto inline-flex h-[22px] items-center rounded-md border border-ai-line bg-ai-soft px-2 text-xs text-ai">AI 建议均需人工确认</span>
          </div>
          <div class="flex flex-col gap-2.5 px-5 pb-4 pt-3 max-[600px]:px-4">
            <article v-for="f in diagShown" :key="f.key" class="rounded-[10px] border">
              <button type="button" class="flex w-full items-start gap-2 p-3.5 text-left text-sm font-semibold" :aria-expanded="openF.has(f.key)" @click="toggleF(f.key)">
                <LevelBadge :level="f.level" class="mt-px" /><span class="min-w-0 flex-1 leading-normal">{{ f.title }}</span>
                <span v-if="!openF.has(f.key) && f.sv" class="aiv shrink-0 font-normal">{{ f.sv.v }}<small>{{ f.sv.u }}</small></span>
                <ChevronDown :class="cn('mt-0.5 size-4 shrink-0 text-muted-foreground transition-transform', openF.has(f.key) && 'rotate-180')" />
              </button>
              <div v-if="openF.has(f.key)" class="-mt-1 px-3.5 pb-3.5">
                <ul class="flex flex-col gap-1.5 text-[13px] leading-relaxed text-muted-foreground">
                  <li v-for="(e, i) in f.evidence" :key="i" class="flex items-baseline gap-2 before:size-1 before:shrink-0 before:-translate-y-0.5 before:rounded-full before:bg-muted-foreground">
                    <span><template v-if="Array.isArray(e)">{{ e[0] }} <span class="aiv">{{ e[1] }}<small>{{ e[2] }}</small></span><template v-if="e[3]">，{{ e[3] }}</template></template><template v-else>{{ e }}</template></span></li>
                </ul>
                <AiRead v-if="f.ai" :site="stationId" :insight="aiState.shown" :finding="f.ai">
                  <template #foot><router-link :class="cn(LINK, '-ml-2')" :to="{ path: '/history', query: { points: DIAG_CHART[f.key], range: '24h' } }">看曲线<ChevronRight /></router-link></template>
                </AiRead>
                <div v-if="!f.ai || (f.ai.level === '正常' && !f.ai.saving)" class="mt-2"><router-link :class="cn(LINK, '-ml-2')" :to="{ path: '/history', query: { points: DIAG_CHART[f.key], range: '24h' } }">看曲线<ChevronRight /></router-link></div>
              </div>
            </article>
          </div>
          <div v-if="diagF.length > FOLD_N" class="flex items-center border-t px-5 py-2 text-[13px] text-muted-foreground max-[600px]:px-4">
            <span v-if="!allF.diag">另有 {{ diagF.length - FOLD_N }} 条</span>
            <button type="button" :class="cn(LINK, 'ml-auto -mr-2')" :aria-expanded="allF.diag" @click="toggleAll('diag')">{{ allF.diag ? '收起' : `查看全部 ${diagF.length} 条` }}<ChevronRight :class="allF.diag && '-rotate-90'" /></button>
          </div>
        </section>

        <!-- 启停机诊断（实验台） -->
        <section v-if="ss" :class="CARD">
          <div class="flex items-start gap-3 px-5 pt-4 max-[600px]:px-4">
            <div class="min-w-0"><h2 class="text-[15px] font-semibold leading-snug">启停机诊断</h2>
              <p class="mt-0.5 text-[13px] text-muted-foreground">近 1 h · 无油机启停式（无加卸载）</p></div>
            <Est class="ml-auto">部分估算</Est>
          </div>
          <div class="px-5 pb-4 pt-3 max-[600px]:px-4">
            <dl class="flex flex-col">
              <div v-for="r in ssRows" :key="r.k" class="grid grid-cols-[1fr_auto] gap-x-3 gap-y-0.5 border-t py-2.5 first:border-t-0 first:pt-0">
                <dt class="flex items-center gap-1.5 text-[13px]">{{ r.k }}<Est v-if="r.est" /></dt>
                <dd class="text-right text-sm font-semibold whitespace-nowrap tabular-nums">{{ r.v }}<small class="ml-0.5 text-xs font-normal text-muted-foreground">{{ r.u }}</small></dd>
                <dd v-if="r.bar != null" class="relative col-span-full mt-1.5 h-2 rounded-full bg-primary/15 warm:bg-muted"><span class="absolute inset-y-0 left-0 rounded-full bg-primary" :style="{ width: r.bar + '%' }" /></dd>
                <dd class="col-span-full text-xs leading-normal text-muted-foreground">{{ r.note }}</dd>
              </div>
            </dl>
            <ul class="mt-2 flex flex-col gap-1 border-t pt-3 text-xs leading-normal text-muted-foreground">
              <li v-for="a in ss.assumptions" :key="a">· {{ a }}</li><li>· P_atm：{{ ss.p_atm_source }}</li>
            </ul>
          </div>
        </section>
      </div>
    </div>

    <!-- 告警表 -->
    <section :class="CARD">
      <div class="flex items-start gap-3 px-5 pt-4 max-[600px]:px-4">
        <div class="min-w-0"><h2 class="text-[15px] font-semibold leading-snug">告警</h2>
          <p class="mt-0.5 text-[13px] text-muted-foreground">{{ alarmSum }}</p></div>
        <router-link :class="cn(LINK, 'ml-auto')" to="/alarms">全部告警<ChevronRight /></router-link>
      </div>
      <div class="overflow-x-auto px-5 pb-4 pt-3 max-[600px]:px-4">
        <AlarmTable :alarms="alarms" :now="now" :pending="pending" :names="devNames" :bulk-ack="ackMany" @ack="ack" />
      </div>
    </section>

    <MismatchCard v-if="features.mismatch" />
  </main>
</template>
