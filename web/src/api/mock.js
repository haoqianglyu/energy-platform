import { PROVINCES } from '../admin/regions.js'
import { modelsApi } from './mockModels.js'
import { reviewApi } from './mockReview.js'
import { importApi } from './mockImport.js'
import { assetsApi, assetRows } from './mockAssets.js'
import { alarmsApi } from './mockAlarms.js'
import { devcfgApi, devcfgAsset, devcfgDevices } from './mockDevcfg.js'
import { energyApi, longNames } from './mockEnergy.js'
import { brandApi, mockBrand as brandBoard } from './mockBrand.js'
import { twinApi } from './mockTwin.js'
import { rulesApi } from './mockRules.js'
import { otaApi } from './mockOta.js'
import { provisionApi } from './mockProvision.js'
import { mockList, MockListError, isDate } from '../lib/listing.js'
import { freeze2D } from '../twin/state.js'
import { mockAiUsage } from './mockAiChat.js'
const AUDIT_LIST = { mode: 'cursor', defaultSort: '-at', sorts: { '-at': [['at', true], ['id', true]], at: [['at', false], ['id', false]] } }
// 前端内置模拟数据：后端不可用时使用。
// 3 台 37 kW 定频机：1# 常加载（主机），2# 在 0.65 / 0.75 MPa 之间加卸载（调节），3# 备用停机（压力跌破 0.60 才启动）。
// 储气罐压力呈 0.65–0.75 MPa 锯齿。按 1 s 步长推演，用墙钟时间驱动，刷新页面后曲线连续（种子固定）。

const DT = 1 // s
const KEEP_S = 24 * 3600
const RATED = 37
const FAD = [6.2, 6.2, 6.0] // m³/min
const LOAD_MPA = 0.65
const UNLOAD_MPA = 0.75
const BACKUP_MPA = 0.6
const PRICE = 0.75

function rng(seed) {
  return () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296)
}

class Sim {
  constructor() {
    const now = Math.floor(Date.now() / 1000)
    const d = new Date(now * 1000)
    d.setHours(0, 0, 0, 0)
    this.todayStart = d.getTime() / 1000
    this.t = this.todayStart - 86400 // 从昨天 0 点推演，用来算「较昨日同时段」
    this.r = rng(20261111)
    this.P = 0.7
    this.st = ['LOAD', 'LOAD', 'STOP']
    this.tu = [0, 999, 0] // 卸载/停机已持续秒数
    this.stopSince = [null, null, now - 2 * 3600 - 14 * 60] // 3# 演示为 2 h 14 min 前停机
    this.energyByDay = new Map() // dayStart -> kWh
    this.energyAtSec = new Float64Array(86400) // 昨日每秒累计电量，用于同时段对比
    // 环形缓冲（最近 24 h，每秒一点）
    this.buf = { t: new Float64Array(KEEP_S), P: new Float64Array(KEEP_S), kw: [0, 1, 2].map(() => new Float64Array(KEEP_S)), st: [0, 1, 2].map(() => new Uint8Array(KEEP_S)) }
    this.n = 0
    this.head = 0
    this.advanceTo(now)
  }

  step() {
    const r = this.r
    const t = (this.t += DT)
    // 用气负荷慢变化（无量纲），决定升压/降压速度
    const slow = Math.sin(t / 1100) * 0.18 + Math.sin(t / 370) * 0.08
    const loaded = this.st.filter((s) => s === 'LOAD').length
    if (loaded >= 2) this.P += DT * (0.1 / 110) * (1 - slow + (r() - 0.5) * 0.2) * (loaded - 1)
    else this.P -= DT * (0.1 / 140) * (1 + slow + (r() - 0.5) * 0.2) * (loaded === 0 ? 3 : 1)
    // 2# 调节机
    if (this.st[1] === 'LOAD' && this.P >= UNLOAD_MPA) { this.st[1] = 'UNLOAD'; this.tu[1] = 0 }
    else if (this.st[1] !== 'LOAD' && this.P <= LOAD_MPA) { this.st[1] = 'LOAD'; this.stopSince[1] = null }
    // 3# 备用
    if (this.st[2] === 'STOP' && this.P < BACKUP_MPA) { this.st[2] = 'LOAD'; this.stopSince[2] = null }
    else if (this.st[2] === 'LOAD' && this.P >= 0.7) { this.st[2] = 'UNLOAD'; this.tu[2] = 0 }
    else if (this.st[2] === 'UNLOAD' && this.tu[2] > 180) { this.st[2] = 'STOP'; this.stopSince[2] = t }
    for (let i = 0; i < 3; i++) this.tu[i] += DT

    const kw = this.st.map((s, i) => {
      const nz = (r() - 0.5) * 0.6
      if (s === 'LOAD') return 36.0 + i * 0.6 + (this.P - 0.65) * 8 + nz
      if (s === 'UNLOAD') return 10.4 + 8 * Math.exp(-this.tu[i] / 12) + nz * 0.6
      return 0
    })
    const total = kw[0] + kw[1] + kw[2]
    const day = t >= this.todayStart ? this.todayStart : this.todayStart - 86400
    const e = (this.energyByDay.get(day) || 0) + (total * DT) / 3600
    this.energyByDay.set(day, e)
    if (day < this.todayStart) this.energyAtSec[Math.min(86399, t - day)] = e

    const b = this.buf, h = this.head
    b.t[h] = t * 1000
    b.P[h] = this.P + (r() - 0.5) * 0.003
    for (let i = 0; i < 3; i++) { b.kw[i][h] = kw[i]; b.st[i][h] = s2n(this.st[i]) }
    this.head = (h + 1) % KEEP_S
    this.n = Math.min(KEEP_S, this.n + 1)
  }

  advanceTo(sec) {
    // 跨过午夜时滚动 todayStart
    while (this.t < sec) {
      if (this.t + DT >= this.todayStart + 86400) this.todayStart += 86400
      this.step()
    }
  }

  // 取最近 seconds 秒，按 stride 秒分桶（桶内求均值）
  window(seconds, stride, pick) {
    const n = Math.min(this.n, seconds)
    const out = []
    for (let k = n; k > 0; k -= stride) {
      let sum = 0, c = 0, tt = 0
      for (let j = 0; j < stride && k - j > 0; j++) {
        const idx = (this.head - (k - j) + KEEP_S) % KEEP_S
        sum += pick(idx); c++; tt = this.buf.t[idx]
      }
      out.push([tt, sum / c])
    }
    return out
  }

  statsLastHour() {
    const n = Math.min(this.n, 3600)
    const load = [0, 0, 0], unload = [0, 0, 0], cycles = [0, 0, 0]
    let e = 0
    let prev = null
    for (let k = n; k > 0; k--) {
      const idx = (this.head - k + KEEP_S) % KEEP_S
      const cur = []
      for (let i = 0; i < 3; i++) {
        const s = this.buf.st[i][idx]
        cur.push(s)
        if (s === 1) load[i]++
        else if (s === 2) unload[i]++
        if (prev && prev[i] === 1 && s === 2) cycles[i]++
        e += this.buf.kw[i][idx] / 3600
      }
      prev = cur
    }
    return { load, unload, cycles, e, seconds: n }
  }
}

const s2n = (s) => ({ LOAD: 1, UNLOAD: 2, STOP: 0 })[s]

let sim = null
function getSim() {
  if (!sim) sim = new Sim()
  sim.advanceTo(Math.floor(Date.now() / 1000))
  return sim
}

const pad = (n) => String(n).padStart(2, '0')
const hhmm = (ms) => { const d = new Date(ms); return `${pad(d.getHours())}:${pad(d.getMinutes())}` }

const POINTS = {
  'site:p_tank': { unit: 'MPa', pick: (s) => (i) => s.buf.P[i] },
  'site:p_total': { unit: 'kW', pick: (s) => (i) => s.buf.kw[0][i] + s.buf.kw[1][i] + s.buf.kw[2][i] },
  'meter-c1:p_total': { unit: 'kW', pick: (s) => (i) => s.buf.kw[0][i] },
  'meter-c2:p_total': { unit: 'kW', pick: (s) => (i) => s.buf.kw[1][i] },
  'meter-c3:p_total': { unit: 'kW', pick: (s) => (i) => s.buf.kw[2][i] },
}

export function mockSeries(pointId, minutes = 60, since = null) {
  const s = getSim()
  const def = POINTS[pointId]
  if (!def) return { point_id: pointId, unit: null, interval_s: 1, data: [] }
  const sec = Math.min(24 * 60, Math.max(1, minutes)) * 60
  const stride = sec <= 600 ? 1 : sec <= 3600 ? 2 : 60
  let data = s.window(sec, stride, def.pick(s)).map(([t, v]) => [t, round(v, 4), 'GOOD'])
  if (since != null) data = data.filter((d) => d[0] > since)
  return { point_id: pointId, unit: def.unit, interval_s: stride, data }
}

const round = (v, n) => Math.round(v * 10 ** n) / 10 ** n

const ackState = new Map()
export function mockAck(id) { ackState.set(id, true) }

export function mockOverview() {
  const s = getSim()
  const nowMs = s.t * 1000
  const idx = (s.head - 1 + KEEP_S) % KEEP_S
  const P = s.buf.P[idx]
  const kw = [0, 1, 2].map((i) => s.buf.kw[i][idx])
  const h = s.statsLastHour()
  const lr = (i) => (h.load[i] + h.unload[i] ? h.load[i] / (h.load[i] + h.unload[i]) : null)
  const running = s.st.filter((x) => x !== 'STOP').length
  const runLR = [0, 1, 2].filter((i) => lr(i) != null && h.load[i] + h.unload[i] > 0)
  const avgLR = runLR.length ? runLR.reduce((a, i) => a + lr(i), 0) / runLR.length : null
  // 比功率（估算）：SP = 60 × E / V，V = Σ FAD × t_load(min)
  const V = [0, 1, 2].reduce((a, i) => a + FAD[i] * (h.load[i] / 60), 0)
  const sp = V > 0 ? (60 * h.e) / V : null
  const eToday = s.energyByDay.get(s.todayStart) || 0
  const secOfDay = Math.min(86399, s.t - s.todayStart)
  const eYest = s.energyAtSec[secOfDay]
  const runToday = [0, 1, 2].map((i) => {
    const sec = Math.min(s.n, secOfDay)
    let c = 0
    for (let k = sec; k > 0; k--) if (s.buf.st[i][(s.head - k + KEEP_S) % KEEP_S] !== 0) c++
    return c / 3600
  })

  const alarms = [
    { id: 'a4', time: nowMs - 11 * 60e3, severity: 'warning', title: '2# 加卸载频繁', desc: `近 1 h ${h.cycles[1]} 次，阈值 12 次/h` },
    { id: 'a3', time: nowMs - 87 * 60e3, severity: 'info', title: '储气罐压力带偏宽', desc: 'P95−P5 = 0.11 MPa，建议 ≤ 0.08 MPa' },
    { id: 'a2', time: nowMs - 165 * 60e3, severity: 'warning', title: '3# 电表通讯中断 38 s', desc: '已恢复，期间数据质量码 BAD', acked: true },
    { id: 'a1', time: nowMs - 320 * 60e3, severity: 'info', title: '无生产时段疑似泄漏', desc: '00:00–05:00 加载率 23%', acked: true },
  ].map((a) => ({ ...a, time: new Date(a.time).toISOString(), acked: !!(a.acked || ackState.get(a.id)) }))

  const pres = { tank: mockPressure('tank'), header: mockPressure('header') }
  return {
    ts: new Date(nowMs).toISOString(),
    site: { id: 'lab-sim', name: '1 号空压站', path: ['试点集团', '试点站', '1 号空压站'] },
    gateway: { online: true, last_seen: new Date(nowMs).toISOString() },
    kpis: {
      energy_today_kwh: eToday,
      energy_today_since: new Date(s.todayStart * 1000).toISOString(),
      energy_vs_yesterday_pct: eYest > 0 ? ((eToday - eYest) / eYest) * 100 : null,
      sp: { value: sp, estimate: true, window_min: 60, outlet_mpa: 0.7, coverage_pct: 96 },
      load_rate_pct: avgLR == null ? null : avgLR * 100,
      devices: { online: 3, total: 3, running, stopped: 3 - running },
      alarms: { unacked: alarms.filter((a) => !a.acked).length, today: alarms.length, critical: 0 },
    },
    tank: { p_mpa: twinBoard() ? pres.tank[1] : P, load_mpa: LOAD_MPA, unload_mpa: UNLOAD_MPA }, header: { p_mpa: pres.header[1] },
    pressure: { tank: { state: pres.tank[0], p_mpa: twinBoard() ? pres.tank[1] : P }, header: { state: pres.header[0], p_mpa: pres.header[1] } },
    total_kw: twinJson()?.live?.summary?.total_kw?.value ?? kw[0] + kw[1] + kw[2],
    machines: [
      { id: 'c1', name: '1# 空压机', rated_kw: RATED, drive: '定频', role: '主机' },
      { id: 'c2', name: '2# 空压机', rated_kw: RATED, drive: '定频', role: '调节' },
      { id: 'c3', name: '3# 空压机', rated_kw: RATED, drive: '定频', role: '备用' },
    ].map((m, i) => ({
      ...m,
      state: s.st[i],
      p_kw: kw[i],
      outlet_mpa: s.st[i] === 'STOP' ? null : P + [0.016, 0.004, 0.01][i],
      load_rate_1h_pct: lr(i) == null ? null : lr(i) * 100,
      cycles_1h: h.cycles[i],
      run_h_today: runToday[i],
      stopped_since: s.st[i] === 'STOP' && s.stopSince[i] ? new Date(s.stopSince[i] * 1000).toISOString() : null,
    })),
    waste: {
      estimate: true,
      kwh_wan: [6.9, 9.5],
      cny_wan: [5.2, 7.1],
      items: [
        { key: 'unload', name: '空载电耗', method: '卸载区间功率积分', kwh_wan: [3.2, 4.1], cny_wan: [2.4, 3.1] },
        { key: 'leak', name: '泄漏', method: '无用气时段法', kwh_wan: [2.6, 3.8], cny_wan: [2.0, 2.9] },
        { key: 'band', name: '压力带过宽', method: '每降 0.1 MPa 约 6–8%', kwh_wan: [1.1, 1.6], cny_wan: [0.8, 1.2] },
      ],
      sample_days: 14,
      assumptions: { price_cny_per_kwh: PRICE, price_note: '峰谷加权', hours_per_year: 6000, extrapolation: '按近 14 天外推', coverage_pct: 92, flowmeter: false },
    },
    // 近 12 小时逐时趋势（KPI 小趋势线 / 涨跌箭头用；与后端 trend.hours 同结构）
    trend: {
      hours: Array.from({ length: 12 }, (_, i) => ({
        t: new Date((Math.floor(nowMs / 3600e3) - 11 + i) * 3600e3).toISOString(),
        kwh: 95 + 18 * Math.sin(i / 2) + i,
        load_rate: 62 + 9 * Math.sin(i / 3 + 1),
        sp: 7.1 + 0.25 * Math.cos(i / 2),
      })),
    },
    alarms,
  }
}

export { hhmm }

// 站点树（本地开发模拟）：和后端 /api/stations 同结构（11-12 组织树 + 显式顺序：实验台第一；名称不带「（模拟）」，
// 用 simulated 标记）。各站都返回同一份模拟数据。localStorage['newco.mock.many'] = '1' 时多给 8 个站，用来看 > 8 站的搜索 / 最近。
export function mockStations() {
  const T = 'AI 节能示范项目'
  // products：项目开通的产品模块（P1-11，同后端：没有许可行也按两个都开）。按站码接到管理平台许可 mock 的当前行，加购后跟着变
  const st = (id, code, name, status, online, simulated) => ({ type: 'station', id, code, name, status, online, simulated, products: stationProducts(code) })
  const ou = (id, name, sts) => ({ type: 'org_unit', id, name, kind: 'factory', simulated: sts.every((x) => x.simulated), children: sts })
  const groups = [
    ou(4, '无锡实验室', [st(2, 'st-lab-01', '实验台空压站', 'active', true, true)]),
    ou(1, '华东一厂', [st(1, 'st-demo-01', '1 号空压站', 'active', true, true)]),
    ou(2, '华东二厂', [st(3, 'st-demo-02', '2 号空压站', 'active', false, true)]),
    ou(3, '华南分厂', [st(4, 'st-demo-03', '3 号空压站', 'pending', null, true)]),
  ]
  // localStorage['newco.mock.pano'] = '1'：多给一个有 3D 厂区的项目（站码同线上洋马项目，看板出「全景」菜单，pano/sites.js）
  let pano = false
  try { pano = localStorage.getItem('newco.mock.pano') === '1' } catch { /* 无 localStorage */ }
  if (pano) groups.push(ou(5, '洋马农机（无锡）', [st(291, 'st-49ed6416', '洋马农机（无锡）', 'active', true, true)]))
  let many = false
  try { many = localStorage.getItem('newco.mock.many') === '1' } catch { /* 无 localStorage */ }
  const tree = [{ type: 'tenant', id: 't-demo', name: T, children: groups }]
  if (many) {
    const east = { type: 'org_unit', id: 10, name: '华东', kind: 'branch', simulated: true, children: [] }
    for (let k = 0; k < 2; k++) {
      const f = ou(11 + k, ['三厂', '四厂'][k], Array.from({ length: 4 }, (_, i) => st(20 + k * 4 + i, `st-x-${k}${i}`, `${i + 1} 号空压站`, i === 3 ? 'pending' : 'active', i === 3 ? null : i !== 2, true)))
      east.children.push(f)
    }
    tree[0].children.push(east)
  }
  const stations = []
  const walk = (n, path) => {
    const here = n.type === 'tenant' ? [n.name] : [...path, n.name]
    for (const c of n.children || []) {
      if (c.type === 'station') stations.push({ id: c.id, code: c.code, name: c.name, status: c.status, online: c.online, simulated: c.simulated, products: c.products, path: [...here, c.name], roles: ['platform_admin'] })
      else walk(c, here)
    }
  }
  walk(tree[0], [])
  let enforced = false   // localStorage['newco.mock.productEnforce'] = '1' 模拟后端 PRODUCT_ENFORCE 开
  try { enforced = localStorage.getItem('newco.mock.productEnforce') === '1' } catch { /* 无 localStorage */ }
  let energy = false   // localStorage['newco.mockEnergy'] = '1' 模拟 ENERGY_CONFIG 开（同管理平台用电分类、mockEnergyAnalysis.js）
  try { energy = localStorage.getItem('newco.mockEnergy') === '1' } catch { /* 无 localStorage */ }
  let aiChat = false   // localStorage['newco.mockAiChat'] = '1' 模拟 AI_CHAT 开且是平台管理员（后端只在这时带 ai_chat 字段，其余不带）
  try { aiChat = localStorage.getItem('newco.mockAiChat') === '1' } catch { /* 无 localStorage */ }
  let aiFiles = false   // localStorage['newco.mockAiFiles'] = '1' 模拟问答能传附件（ai_chat_files）
  try { aiFiles = localStorage.getItem('newco.mockAiFiles') === '1' } catch { /* 无 localStorage */ }
  let mismatch = false   // localStorage['newco.mockMismatch'] = '1' 模拟 DATA_MISMATCH 开；'empty' / 'pending' 换内容（mockMismatches）
  try { mismatch = !!localStorage.getItem('newco.mockMismatch') } catch { /* 无 localStorage */ }
  return { default_station_id: 2, tenant: { id: 't-demo', name: T }, tree, stations, product_enforced: enforced, energy_config: energy,
    product_pages: { energy_analysis: 'energy', realtime: 'ops', report: 'ops' }, ...(aiChat ? { ai_chat: true } : {}), ...(aiChat && aiFiles ? { ai_chat_files: true } : {}), ...(mismatch ? { mismatch: true } : {}) }   // 同后端 newco/products.py PAGE_PRODUCT
}

// ---------- 对不上的数（newco/mismatch.py 的几种条目各来一条）----------
export function mockMismatches() {
  let kase = ''
  try { kase = localStorage.getItem('newco.mockMismatch') || '' } catch { /* 无 localStorage */ }
  const it = (kind, level, key, title, reason, hint, type, code, gw = 'gw-st-lab-01-01') => ({ id: `${kind}:${key}`, kind, level, title, reason, hint, target: { type, code, gateway_id: type === 'energy' ? null : gw } })
  const items = kase !== '1' ? [] : [
    it('energy_over', 'act', '12-17', '分表加起来比总表还多', '12-17：总表 1200.0 kWh，5 块分表合计 1288.4 kWh，多出 88.4 kWh', '常见原因：分表里有一块其实是另一块的下级、电流互感器变比填错，或者少勾了一块总表', 'energy', 'em-main'),
    it('silent', 'act', 'em-03', '3# 空压机电表 没有数据', '最后一次有效数据在 12-16 08 点多', '网关这 24 小时有上报，常见原因：设备断电、通信线松了、设备地址或串口参数不对，或者配置还没下发', 'device', 'em-03'),
    it('silent', 'act', 'gw:gw-2', '网关 二号网关 没有数据', '超过 24 小时没有上报，下面 3 台设备都没有数据：4# 空压机电表、干燥机电表、露点仪', '常见原因：网关断电、断网，或者还没装好', 'gateway', null, 'gw-st-lab-01-02'),
    it('reject', 'act', 'gw-1:em-09', '网关 gw-st-lab-01-01 多报了 em-09', '网关在上报这台设备，但平台没有配它', '把它配进项目，或者在网关配置里去掉', 'gateway', 'em-09'),
    it('reject', 'act', 'gw-1:em-01', '网关 gw-st-lab-01-01 多报了 em-01', '网关在上报这些测点，但这台设备的点表里没有：thd_ia、thd_ib、thd_ic', '把测点加进点表重新下发，或者在网关配置里去掉', 'gateway', 'em-01'),
    it('points', 'note', 'ai8', '压力露点模块：2 个测点没有数据', '2 个从来没有过有效数据：露点温度、湿罐压力', '常见原因：点表里的地址不对，这个型号没有这个测点，或者配置还没下发', 'device', 'ai8-01')]
  return { station_id: 2, computed_at: new Date().toISOString(), pending: kase === 'pending', checks: { energy: kase === 'pending' ? 'pending' : kase === '1' ? 'ok' : 'no_total' }, items, total: items.length, truncated: false }
}

// 罐压、总管压力和工艺图同一个来源（同后端 twin.pressure_of）：[状态, 值]
function mockPressure(type) {
  const d = mockTwinLayout().devices.find((x) => x.type === type && x.points?.p), v = d && mockTwinLive().devices?.[d.id]?.values?.find((x) => x.key === 'p')
  return !v || v.quality === 'PENDING' ? ['none', null] : v.value == null ? ['lost', null] : ['ok', v.value]
}
// ---------- 数字孪生（本地开发用的最小模拟数据；真实数据见 /api/stations/{id}/twin/*） ----------
// localStorage['newco.mock.twinBoard']：看板孪生图换一种站形（手机竖排折行的检查和截图用，计划 §9.3）。
//   'frozen' = 默认图固化成 views.2d.nodes（编辑器设计 §2.2）；'chiller' = 冷站 st-chiller-01（手写 3D 摆位 + 2D 图纸，PR-10b 截图 / 1280 展示模式检查）；'chillerAuto' = 同一个冷站只有设备、没有管道；'c1' / 'c2' = 只留 1 / 2 台；'c4' / 'c6' / 'c7' = 4 / 6 / 7 台空压机（照 3# 抄，都接进湿罐）；'dryers2' = 两台并联冷干机（湿罐 → 1#、2# 冷干机 → 总管 → 车间）。不设 = 3 台的默认图
const twinBoard = () => { try { return localStorage.getItem('newco.mock.twinBoard') || '' } catch { return '' } }
// 冷站夹具（和测试共用 tests/fixtures 那一份）只在本地开发时带上：管理平台的模拟模式也会打包本文件，生产构建里不能有测试数据（scripts/check-dist.mjs 构建后检查）
const chillerTwin = import.meta.env.DEV ? Object.values(import.meta.glob('../../tests/fixtures/twin-chiller-01.json', { eager: true, import: 'default' }))[0] : null
// 'chillerAuto' = 冷站的自动底图（设备一排排摆着、没有管道和分集水器），看「按冷站模板生成」用
const chillerAuto = (lay) => {
  const on = lay.devices.filter((d) => d.device && d.view !== '3d'), at = Object.fromEntries(on.map((d, i) => [d.id, [160 + (i % 5) * 260, 110 + Math.floor(i / 5) * 190]]))
  return { ...lay, title: '1 号冷站', devices: on, links: [], topology: { pipes: [], power: [], comm: [] }, view2d: { nodes: at, size: [1400, 790] }, scene: {} }
}
// 'json' = 画 localStorage['newco.mock.twinJson'] 里的 { layout, live }（改前改后截图比对用）
const twinJson = () => { if (twinBoard() !== 'json') return null; try { return JSON.parse(localStorage.getItem('newco.mock.twinJson')) } catch { return null } }
export function mockTwinLayout() {
  const own = twinJson()
  if (own) return own.layout
  if (chillerTwin && twinBoard() === 'chillerAuto') return chillerAuto(structuredClone(chillerTwin.layout))
  if (chillerTwin && twinBoard() === 'chiller') return structuredClone(chillerTwin.layout)
  const lay = mockTwinLayoutBase(), k = twinBoard(), n = +(k.match(/^c(\d)$/)?.[1] || 0)
  if (n && n < 3) {
    const gone = new Set(['c1', 'c2', 'c3'].slice(n))
    lay.devices = lay.devices.filter((d) => !gone.has(d.id)); lay.links = lay.links.filter(([a]) => !gone.has(a))
  }
  if (n > 3) {
    const c3 = lay.devices.find((d) => d.id === 'c3'), add = []
    for (let i = 4; i <= n; i++) add.push({ ...c3, id: `c${i}`, name: `${i}# 空压机`, tag: `C-0${i}`, meter_tag: `EM-0${i}`, points: { p_kw: { point: `meter-c${i}:p_total`, status: 'active' } } })
    lay.devices.splice(3, 0, ...add); lay.links.unshift(...add.map((d) => [d.id, 'v1']))
  }
  if (k === 'dryers2') {
    const keep = new Set(['c1', 'c2', 'v1', 'hdr', 'ws'])
    lay.devices = [...lay.devices.filter((d) => keep.has(d.id)).slice(0, 3),
      { id: 'd1', type: 'dryer', name: '1# 冷干机', tag: 'D-01', pos: [7.4, -1.5], has_points: true, points: {} },
      { id: 'd2', type: 'dryer', name: '2# 冷干机', tag: 'D-02', pos: [7.4, 1.5], has_points: true, points: {} },
      ...lay.devices.filter((d) => d.id === 'hdr' || d.id === 'ws')]
    lay.links = [['c1', 'v1'], ['c2', 'v1'], ['v1', 'd1'], ['v1', 'd2'], ['d1', 'hdr'], ['d2', 'hdr'], ['hdr', 'ws']]
  }
  if (k === 'frozen') lay.view2d = { nodes: freeze2D(lay) }   // 编辑器 E0：默认图固化成坐标（走坐标式渲染器），截图比对固化前后一样
  return lay
}
function mockTwinLayoutBase() {
  const c = (i, z) => ({ id: `c${i}`, type: 'compressor', name: `${i}# 空压机`, tag: `C-0${i}`, drive: 'fixed', drive_name: '定频', rated_kw: 37, fad_m3min: 6.2,
    pos: [0, z], size: [1.5, 1, 1.5], meter_tag: `EM-0${i}`, has_points: true, points: { p_kw: { point: `meter-c${i}:p_total`, status: 'active' } } })
  const band = { low_mpa: 0.52, high_mpa: 0.78, load_mpa: 0.57, unload_mpa: 0.75, scale: [0.45, 0.85], low_note: '下限（假定）' }
  return {
    version: 1, station_id: 1, station_code: 'st-demo-01', station_name: '1 号空压站（模拟）', title: '模拟数据', can_edit: true,   // 模拟账号是平台管理员
    devices: [c(1, -3), c(2, 0), c(3, 3),
      { id: 'v1', type: 'tank', name: '湿罐', tag: 'V-01', pos: [3.6, 0], size: [1.1, 1.1, 2.5], volume_m3: 1.5, band, has_points: true, points: { p: { point: 'ai8-01:p_tank', status: 'active' } } },
      { id: 'f1', type: 'filter', name: '前置过滤器', tag: 'F-01', pos: [5.6, 0], points: {} },
      { id: 'd1', type: 'dryer', name: '冷干机', tag: 'D-01', pos: [7.4, 0], points: {} },
      { id: 'f2', type: 'filter', name: '精密过滤器', tag: 'F-02', pos: [9.2, 0], points: {} },
      { id: 'v2', type: 'tank', name: '干罐', tag: 'V-02', pos: [11, 0], size: [1.3, 1.3, 2.8], points: {} },
      { id: 'hdr', type: 'header', name: '总管', tag: 'PT-101', pos: [13.2, 0], has_points: true, points: { p: { point: 'ai8-01:p_outlet', status: 'active' } } },
      { id: 'ws', type: 'workshop', name: '用气车间', pos: [15.6, 0], points: {} },
      { id: 'cc', type: 'controller', name: '联控柜', tag: 'CP-01', pos: [3.6, -4.2], points: {} }],
    links: [['c1', 'v1'], ['c2', 'v1'], ['c3', 'v1'], ['v1', 'f1'], ['f1', 'd1'], ['d1', 'f2'], ['f2', 'v2'], ['v2', 'hdr'], ['hdr', 'ws']],
  }
}
// localStorage['newco.mock.twinLive']：'alarm' = 每台都挂一条长告警；'offline' = 每台都离线、没有读数（量字会不会出框、互相压用）；
// 'states' = 六种状态各来一台（配 twinBoard = c7 看）；'gw' = 整站断数（网关不上报）
export function mockTwinLive() {
  const l = mockTwinLiveBase(), k = (() => { try { return localStorage.getItem('newco.mock.twinLive') } catch { return null } })()
  const lost = (d, s) => (d.values?.length ? { ...d, state: 'OFFLINE', label: '离线', delivering: false, running: false, since_s: s, alarm: null, values: d.values.map((v) => ({ ...v, value: null, quality: 'STALE', age_s: s, last: { value: v.value, age_s: s } })) } : d)
  if (k === 'gw') return { ...l, gateway: { online: false, age_s: 190 }, devices: Object.fromEntries(Object.entries(l.devices).map(([id, d]) => [id, lost(d, 190)])) }
  if (k === 'states') {
    const D = { ...l.devices }
    D.c3 = { ...D.c3, since_s: 12000 }; D.c4 = lost(D.c4, 740); D.c5 = { ...D.c5, alarm: { severity: 'critical', title: '超温' } }
    D.c6 = { state: 'OFFLINE', label: '离线（未接入）', values: D.c6.values.map((v) => ({ ...v, value: null, quality: 'PENDING' })) }; D.c7 = { ...D.c7, alarm: { severity: 'warning', title: '排气温度偏高' } }
    return { ...l, devices: D }
  }
  if (k !== 'alarm' && k !== 'offline') return l
  return { ...l, devices: Object.fromEntries(Object.entries(l.devices).map(([id, d], i) => [id, k === 'alarm' ? { ...d, alarm: { severity: ['critical', 'warning', 'info'][i % 3], title: '排气温度过高，油冷却器可能堵塞' } }
    : d.values?.length ? { ...d, state: 'OFFLINE', label: '离线（未接入）', delivering: false, running: false, alarm: null, values: d.values.map((v) => ({ ...v, value: null, quality: 'STALE' })) } : d])) }
}
function mockTwinLiveBase() {
  const own = twinJson()
  if (own) return { station_id: 1, status: 'active', ...own.live }
  if (chillerTwin && twinBoard().startsWith('chiller')) return { station_id: 1, status: 'active', ...structuredClone(chillerTwin.live), ts: new Date().toISOString() }
  const t = Date.now() / 1000
  const p = 0.66 + 0.06 * Math.sin(t / 30)
  const m = (state, kw) => ({ state, label: { LOAD: '运行加载', UNLOAD: '运行卸载', STOP: '停机' }[state], delivering: state === 'LOAD', running: state !== 'STOP',
    values: [{ key: 'p_kw', label: '有功功率', value: kw, unit: 'kW', kind: 'measured', quality: 'GOOD', age_s: 0.5 }], alarm: null })
  const pv = (v) => ({ key: 'p', label: '压力', value: v, unit: 'MPa(G)', kind: 'measured', quality: 'GOOD', age_s: 0.5 })
  return {
    station_id: 1, status: 'active', gateway: { online: true, age_s: 0.5 },
    summary: { total_kw: { value: 48, unit: 'kW', kind: 'measured' }, supply_est: { value: 6.2, unit: 'm³/min', kind: 'estimated' }, running: 2, compressors: 3, alarms_active: 1,
      treatment_drop: { from: 'v1', to: 'hdr', value: 0.061, warn: true, threshold: 0.05 } },   // 处理段压降带警示：手机竖排那一行最长的样子（test:mobile 量它不出图）
    devices: { c1: m('LOAD', 36.2), c2: m('UNLOAD', 11.8), c3: m('STOP', 0),
      v1: { state: 'NORMAL', label: '压力正常', values: [pv(p)], alarm: { severity: 'info', title: '储气罐压力带偏宽' } },
      v2: { state: 'NO_POINT', label: '无测点', values: [] }, f1: { state: 'NO_POINT', values: [] }, f2: { state: 'NO_POINT', values: [] },
      d1: { state: 'NO_POINT', values: [] }, cc: { state: 'NO_POINT', values: [] }, ws: { state: 'NONE', values: [] },
      hdr: { state: 'MEASURED', label: '实测', values: [pv(p - 0.02)] },
      c4: m('LOAD', 35.1), c5: m('UNLOAD', 12.4), c6: m('STOP', 0), c7: m('LOAD', 30.6),   // 'newco.mock.twinBoard' 换站形时多出来的几台（见 mockTwinLayout）
      d2: { state: 'NO_POINT', values: [] } },
  }
}

// ---------- 管理平台（第 6 段）：/api/admin/agents*、/api/admin/audit 的模拟（含写操作，状态存在内存里） ----------
// 只在本地开发用（admin/api.js：DEV 且 localStorage['newco.adminMock'] = '1'）。字段与 newco/api_admin.py 一致。
const AG = (id, code, name, codes, status, contact, phone, credit, created, projects, users, extra = {}) => ({
  id, code, name, region: null, region_codes: codes, status, is_direct: false, contact_name: contact, contact_phone: phone,
  credit_code: credit, note: null, created_at: created, updated_at: created, project_count: projects, user_count: users, ...extra })
const adminDb = {
  next: 100,
  agents: [
    AG(1, 'ag-direct', '刻度云直营', [], 'active', null, null, null, '2026-06-01T08:00:00+08:00', 4, 0, { is_direct: true, note: '未归属服务商的项目' }),
    AG(2, 'agt-wuxi', '示例服务商（无锡）', ['320200', '320500'], 'active', '李明', '13900000512', '91320200MA1XYZ0512', '2026-09-18T10:12:00+08:00', 3, 2),
    AG(3, 'agt-zibo', '鲁中压缩空气服务（淄博）', ['370300'], 'active', '王建国', '13800002716', null, '2026-10-02T09:00:00+08:00', 0, 1),
    AG(4, 'agt-xiamen', '闽南工业运维（厦门）', ['350200', '350500'], 'active', '林志伟', '15900006620', '91350200MA2B6620XA', '2026-10-11T14:30:00+08:00', 1, 1),
    AG(5, 'agt-hefei', '皖江绿能（合肥）', ['340100'], 'disabled', '吴静', '15500009183', null, '2026-08-21T11:00:00+08:00', 2, 1),
    AG(6, 'agt-suzhou', '苏南节能科技（苏州）', ['320500', '320400', '321100'], 'active', '周海峰', '13800002261', '91320500MA1N2261XB', '2026-07-30T16:20:00+08:00', 7, 2),
    AG(7, 'agt-ningbo', '浙东能效服务（宁波）', ['330200'], 'active', '陈思远', '18600007730', null, '2026-09-05T10:00:00+08:00', 5, 1),
    AG(8, 'agt-shanghai', '沪西机电工程（上海）', ['310100'], 'active', '顾文斌', '13700004408', null, '2026-10-20T15:45:00+08:00', 4, 1),
    AG(9, 'agt-shaoguan', '粤北能源管家（韶关）', ['440200', '441800'], 'active', '黄嘉欣', '13300005047', null, '2026-11-03T09:30:00+08:00', 1, 1),
  ],
  stations: {
    1: [['st-lab-01', '实验台空压站', '刻度云实验室', '无锡实验室'], ['lab-chiller', '实验台冷站', '刻度云实验室', '无锡实验室']],
    // 服务商 2 第一站原来也叫 st-lab-01，和服务商 1 名下的实验台撞码（P1-12 统一站码后暴露），换成本服务商自己的站
    2: [['st-xs-01', '锡山试制车间空压站', '无锡锡山机械', '锡山'], ['st-east-01c', '1 号冷站', '华东一厂', '华东一厂'], ['st-xs-02', '锡山机加车间空压站', '无锡锡山机械', '锡山']],
  },
  users: { 2: [[21, 'agent_demo', '李明', 'active', '2026-11-15T09:12:00+08:00'], [22, 'wx-ops', '张晓', 'active', null]] },
  audit: [],
}
const ACT = [['agent.create', 'agent', 2, { code: 'agt-wuxi' }], ['agent.create_user', 'user', 21, { login: 'agent_demo', role: 'agent_admin' }],
  ['agent.assign_station', 'station', 'st-east-01c', { station_name: '1 号冷站' }], ['agent.update', 'agent', 2, { after: { contact_phone: '13900000512' } }],
  ['auth.login', 'user', 21, {}], ['agent.assign_station', 'station', 'st-xs-02', { station_name: '锡山机加车间空压站' }]]
for (let i = 0; i < 26; i++) {
  const [action, tt, tid, detail] = ACT[i % ACT.length]
  adminDb.audit.push({ id: 1000 - i, at: new Date(Date.parse('2026-11-15T10:00:00+08:00') - i * 5.3 * 3600e3).toISOString(), actor_id: i % 3 ? 1 : 21,
    actor_login: i % 3 ? 'admin' : 'agent_demo', actor_name: i % 3 ? '平台管理员' : '李明', action, target_type: tt, target_id: String(tid),
    agent_id: 2, station_id: tt === 'station' ? tid : null, result: 'ok', ip: '10.0.0.' + (i + 2), detail })
}
const err = (status, detail, code) => ({ status, json: code ? { detail, code } : { detail } })
// 第 17 段：客户可见的许可 / 授权 / 告警 / 账号记录（station_id 对应 projDb 的站 id；操作人有平台管理员，客户侧会被打码）
;[['license.renew', 11, 'admin', 'platform_admin', { station_name: '实验台空压站', ends_on: '2027-11-30' }, 2],
  ['grant.create', 11, 'lab', 'site_manager', { login: 'viewer', role: 'viewer', station_name: '实验台空压站' }, 9],
  ['alarm.ack', 11, 'east', 'operator', { station_name: '实验台空压站', alarm: '排气压力低' }, 20],
  ['license.set_end', 21, 'admin', 'platform_admin', { station_name: '惠山一号空压站', ends_on: '2027-03-31' }, 30],
  ['user.reset_password', 12, 'lab', 'site_manager', { login: 'east' }, 44],
  ['license.renew', 12, 'admin', 'platform_admin', { station_name: '实验台冷站', ends_on: '2027-06-30', note: '合同 KD-2026-031' }, 70],
  ['auth.login_failed', null, 'wx-ops', 'agent_admin', { reason: '密码错误' }, 3, 'fail'],
  ['settings.update', null, 'admin', 'platform_admin', { before: { 'support.phone': '' }, after: { 'support.phone': '400-820-1234' } }, 96]]
  .forEach(([action, sid, login, role, detail, hrs, result = 'ok'], i) => adminDb.audit.push({ id: 2000 + i, at: new Date(Date.parse('2026-11-15T10:00:00+08:00') - hrs * 3600e3).toISOString(),
    actor_id: 1, actor_login: login, actor_role: role, action, target_type: sid ? 'station' : action.split('.')[0], target_id: sid ? String(sid) : null,
    agent_id: sid === 21 ? 2 : sid ? 1 : null, station_id: sid, result, ip: '10.0.1.' + (i + 2), detail }))
// 系统账号（巡检）：每小时登录一次，默认不列；登录失败照常列
for (let i = 0; i < 6; i++) adminDb.audit.push({ id: 3000 + i, at: new Date(Date.parse('2026-11-15T10:05:00+08:00') - i * 3600e3).toISOString(), actor_id: 90, actor_login: 'ai-agent', actor_name: 'AI 巡检', actor_role: 'viewer',
  action: i === 4 ? 'auth.login_failed' : 'auth.login', target_type: 'user', target_id: '90', agent_id: null, station_id: null, result: i === 4 ? 'failed' : 'ok', ip: '10.0.2.9', detail: i === 4 ? { login: 'ai-agent' } : {} })
adminDb.audit.sort((a, b) => b.at.localeCompare(a.at))
const agentOf = (id) => adminDb.agents.find((a) => a.id === id)
// P5 列表分页：模拟数据也按页返回（筛选 / 搜索 / facets / summary 只做页面用到的那几样）
let MQ = new URLSearchParams()
const mMulti = (k) => (MQ.get(k) ? MQ.get(k).split(',') : null)
function mPage(rows, { facet = {} } = {}) {
  const size = Math.min(Math.max(1, Number(MQ.get('page_size')) || 20), 100), page = Math.max(1, Number(MQ.get('page')) || 1)
  const out = { items: rows.slice((page - 1) * size, page * size), page, page_size: size, total: rows.length }
  if (MQ.get('facets')) out.facets = Object.fromEntries(Object.entries(facet).map(([d, [all, key]]) => [d, all.reduce((o, r) => { for (const k of [].concat(key(r))) o[k] = (o[k] || 0) + 1; return o }, {})]))
  return out
}
// 多维筛选 + facets（每个维度不应用自己的筛选，同后端 listing.facet_counts）。dims: 参数名 → 取值函数（可返回数组）
function mFilter(rows, q, dims) {
  const sel = Object.fromEntries(Object.keys(dims).map((d) => [d, q.get(d) ? q.get(d).split(',') : null]))
  const pass = (r, skip) => Object.entries(dims).every(([d, f]) => d === skip || !sel[d] || [].concat(f(r)).some((v) => sel[d].includes(String(v))))
  const facet = Object.fromEntries(Object.entries(dims).map(([d, f]) => [d, [rows.filter((r) => pass(r, d)), f]]))
  return { rows: rows.filter((r) => pass(r)), facet }
}
const mSort = (rows, q, table, def) => { const k = q.get('sort') || def, f = table[k.replace(/^-/, '')]; if (!f && k !== def) return null; if (!f) return rows; const d = k.startsWith('-') ? -1 : 1; return [...rows].sort((a, b) => { const x = f(a), y = f(b); return (x < y ? -1 : x > y ? 1 : 0) * d || a.id - b.id }) }
const mQ = (...vals) => { const k = (MQ.get('q') || '').trim().toLowerCase(); return !k || vals.some((v) => (v || '').toLowerCase().includes(k)) }

function adminAudit(action, tt, tid, agentId, detail, me) {
  adminDb.audit.unshift({ id: ++adminDb.next + 5000, at: new Date().toISOString(), actor_id: 1, actor_login: me?.username || 'admin',
    actor_name: me?.display_name || '平台管理员', action, target_type: tt, target_id: String(tid), agent_id: agentId, result: 'ok', ip: '127.0.0.1', detail })
}
const CREDIT = /^[0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10}$/

/** 模拟 /api/admin/* 。me = GET /api/admin/me 的结果（决定范围与能否写）；返回 { status, json } */

// ---- 用户与权限（第 9 段，模拟数据；规则近似 authz.GRANTABLE / can_manage_user，后端才是最终裁决） ----
const RN = { site_manager: '管理员', operator: '运维员', viewer: '巡查员', agent_admin: '服务商管理员', tenant_admin: '租户管理员' }
const mStations = [
  { id: 11, code: 'st-lab-01', name: '实验台空压站', tenant: 'lab', agent: 1, path: ['刻度云实验室', '实验台空压站'] },
  { id: 12, code: 'lab-chiller', name: '实验台冷站', tenant: 'lab', agent: 1, path: ['刻度云实验室', '实验台冷站'] },
  { id: 21, code: 'wx-hs-01', name: '惠山一号空压站', tenant: 'wx', agent: 2, path: ['无锡惠山精密', '一号空压站'] },
  { id: 22, code: 'wx-hs-02', name: '惠山二号空压站', tenant: 'wx', agent: 2, path: ['无锡惠山精密', '二号空压站'] },
  { id: 31, code: 'st-demo-01', name: '演示空压站', tenant: 'demo', agent: 1, path: ['刻度云演示', '演示空压站'] },
]
const ago = (h) => new Date(Date.now() - h * 3600e3).toISOString()
const usersDb = { next: 900, gnext: 5000, list: [
  [101, 'lab', '陈立群', 'active', ago(2), [[11, 'site_manager'], [12, 'site_manager']]],
  [102, 'east', '王海东', 'active', ago(20), [[11, 'operator'], [12, 'operator']]],
  [103, 'viewer', '赵敏', 'active', ago(75), [[11, 'viewer', '2026-12-31T00:00:00+08:00']]],
  [104, 'lab-night', '孙晓峰', 'disabled', ago(400), [[11, 'operator']]],
  [105, 'li.na', '李娜', 'active', null, [[12, 'viewer']]],
  [201, 'wx-zhou', '周建国', 'active', ago(5), [[21, 'site_manager'], [22, 'site_manager']]],
  [202, 'wx-ops1', '吴磊', 'active', ago(9), [[21, 'operator']]],
  [203, 'wx-qa', '郑雅文', 'active', ago(30), [[22, 'viewer'], [21, 'viewer']]],
  [301, 'demo-op', '演示运维', 'active', ago(50), [[31, 'operator']]],
  [401, 'agent_demo', '示例服务商管理员', 'active', ago(1), [[null, 'agent_admin', null, 2]]],
].map(([id, login, display_name, status, last, gs]) => ({ id, login, display_name, status, last_login_at: last, phone: null,
  grants: gs.map(([sid, role, exp, ag]) => ({ id: id * 10 + gs.findIndex((x) => x[0] === sid && x[1] === role), station_id: sid, role, expires_at: exp || null, agent_id: ag || null, granted_at: ago(900), granted_by: 'admin' })) })) }
function myRoles(me, st) {
  const out = new Set()
  for (const s of me?.scopes || []) {
    if (s.kind === 'platform') out.add('platform_admin')
    else if (s.kind === 'agent' && s.agent?.id === st.agent) out.add('agent_admin')
    else if (s.kind === 'tenant' && s.tenant_id === st.tenant) out.add('tenant_admin')
    else if (s.kind === 'station' && s.station === st.code) out.add(s.role)
  }
  return [...out]
}
function canGrantM(me, role, sid) {
  if (me?.caps?.users?.access !== 'rw') return false
  const st = mStations.find((s) => s.id === sid); if (!st) return false
  const r = myRoles(me, st)
  if (r.includes('platform_admin') || r.includes('agent_admin') || r.includes('tenant_admin')) return ['site_manager', 'operator', 'viewer'].includes(role)
  return r.includes('site_manager') && ['operator', 'viewer'].includes(role)
}
const live = (g) => !g.expires_at || new Date(g.expires_at) > new Date()
function usersApi(method, p, body, me) {
  const plat = me?.caps?.users?.scope === 'platform'
  const vis = (sid) => plat || (sid != null && myRoles(me, mStations.find((s) => s.id === sid) || {}).length > 0)
  const self = (u) => u.login === me?.username
  const manageable = (u) => !self(u) && u.grants.filter(live).every((g) => g.station_id != null && canGrantM(me, g.role, g.station_id))
  if (p === '/stations' && method === 'GET')
  {
    const l = mStations.filter((s) => vis(s.id) && mQ(s.name, s.code))
    if (MQ.get('view') === 'brief') return { status: 200, json: { items: l.map((s) => ({ id: s.id, code: s.code, name: s.name, tenant: { id: s.tenant ?? s.tenant_id ?? null, name: s.tenant_name ?? null } })) } }
    return { status: 200, json: { stations: l.map((s) => ({ ...s, roles: myRoles(me, s) })) } }
  }
  if (!me?.caps?.users || me.caps.users.access === 'none') return err(403, 'forbidden')
  if (p === '/admin/users' && method === 'GET') {
    const users = usersDb.list.map((u) => ({ ...u, manageable: manageable(u), grants: u.grants.filter(live).filter((g) => (g.agent_id ? plat || me.scopes.some((s) => s.agent?.id === g.agent_id) : vis(g.station_id)))
      .map((g) => { const st = mStations.find((s) => s.id === g.station_id); return { ...g, role_name: RN[g.role], station_name: st?.name || null, station_code: st?.code || null, editable: !self(u) && (g.agent_id ? plat : canGrantM(me, g.role, g.station_id)) } }) }))
      .map((u) => ({ ...u, grants: u.grants.filter((g) => (!MQ.get('station_id') || g.station_id === +MQ.get('station_id')) && (!MQ.get('agent_id') || g.agent_id === +MQ.get('agent_id'))) }))
      .filter((u) => u.grants.length && mQ(u.login, u.display_name))
    const rl = mMulti('role'), out = mPage(users.filter((u) => !rl || u.grants.some((g) => rl.includes(g.role))), { facet: { role: [users, (u) => [...new Set(u.grants.map((g) => g.role))]] } })
    if (out.facets) out.total_all = users.length
    return { status: 200, json: { ...out, max_grants_per_station: 50, role_names: { site_manager: RN.site_manager, operator: RN.operator, viewer: RN.viewer } } }
  }
  if (p === '/admin/users' && method === 'POST') {
    if (!canGrantM(me, body.role, body.station_id)) return err(403, 'cannot grant this role here')
    let u = usersDb.list.find((x) => x.login === body.login)
    if (u && u.grants.some((g) => mStations.find((s) => s.id === g.station_id)?.tenant !== mStations.find((s) => s.id === body.station_id).tenant)) return err(409, `login ${body.login} already exists`)
    const created = !u
    if (!u) { u = { id: ++usersDb.next, login: body.login, display_name: body.display_name, phone: body.phone, status: 'active', last_login_at: null, grants: [] }; usersDb.list.push(u) }
    const g = { id: ++usersDb.gnext, station_id: body.station_id, role: body.role, expires_at: body.expires_at, granted_at: new Date().toISOString(), granted_by: me.username }
    u.grants.push(g); adminAudit('grant.create', 'user', u.id, null, { login: u.login, role: body.role }, me)
    return { status: created ? 201 : 200, json: { id: u.id, login: u.login, created, grant: g } }
  }
  let m
  if ((m = p.match(/^\/admin\/users\/(\d+)\/(grants|disable|enable|reset-password)$/)) && method === 'POST') {
    const u = usersDb.list.find((x) => x.id === +m[1]); if (!u) return err(403, 'forbidden')
    if (m[2] === 'grants') {
      if (!canGrantM(me, body.role, body.station_id)) return err(403, 'cannot grant this role here')
      const g = { id: ++usersDb.gnext, station_id: body.station_id, role: body.role, expires_at: body.expires_at, granted_at: new Date().toISOString(), granted_by: me.username }
      u.grants.push(g); return { status: 201, json: g }
    }
    if (!manageable(u)) return err(403, 'user has grants outside your scope')
    if (body?.confirm !== u.login) return err(400, 'confirm: 请求体要带 confirm，值等于登录名')
    if (m[2] !== 'reset-password') u.status = m[2] === 'disable' ? 'disabled' : 'active'
    return { status: 200, json: { id: u.id, login: u.login } }
  }
  if ((m = p.match(/^\/admin\/grants\/(\d+)$/)) && method === 'PATCH') {
    const u = usersDb.list.find((x) => x.grants.some((g) => g.id === +m[1])), g = u?.grants.find((x) => x.id === +m[1])
    if (!g || !live(g) || self(u) || !canGrantM(me, g.role, g.station_id)) return err(403, 'cannot change this grant')
    if (body.expires_at && new Date(body.expires_at) <= new Date()) return err(400, 'expires_at: 必须晚于现在（撤销用 revoke）')
    g.expires_at = body.expires_at; return { status: 200, json: { id: g.id, expires_at: g.expires_at } }
  }
  if ((m = p.match(/^\/admin\/grants\/(\d+)\/revoke$/)) && method === 'POST') {
    const u = usersDb.list.find((x) => x.grants.some((g) => g.id === +m[1])), g = u?.grants.find((x) => x.id === +m[1])
    if (!g || self(u) || !canGrantM(me, g.role, g.station_id)) return err(403, 'forbidden')
    if (body?.confirm !== u.login) return err(400, 'confirm: 请求体要带 confirm，值等于登录名')
    g.expires_at = new Date(Date.now() - 1000).toISOString(); return { status: 200, json: { id: g.id, revoked: true } }
  }
  return null
}

export function mockAdmin(method, path, body, me) {
  MQ = new URLSearchParams(path.split('?')[1] || '')
  const url = new URL(path, 'http://x'), p = url.pathname.replace(/^\/api/, ''), q = url.searchParams
  if (p === '/admin/overview' && method === 'GET') return overviewApi(me)
  if (p === '/admin/system/status' && method === 'GET') return opsStatusApi(me)
  { const r = twinApi(method, p, q, body, me, { stationOf: (id) => projDb.stations.find((s) => s.id === id), layout: mockTwinLayout, live: mockTwinLive }); if (r) return r }   // 孪生图页签（PR-6）
  { const ss = me?.scopes || [], plat = ss.some((s) => s.kind === 'platform'), ags = new Set(ss.map((s) => s.agent?.id).filter(Boolean))   // 自动化规则（R6）；客户侧的站和孪生图页签一样只用 31
    const r = rulesApi(method, p, q, body, me, (sid) => { const st = projDb.stations.find((s) => s.id === sid); return !!st && (plat || ags.has(st.agent_id) || (me?.customer_side && sid === 31)) }); if (r) return r }
  { const r = importApi(method, p, q, body, me); if (r) return r }   // 点表 AI 导入（P2-30b）
  { const r = otaApi(method, p, q, body, me); if (r) return r }   // 网关远程升级
  { const r = lowFreqApi(method, p, body, me); if (r) return r }   // 低频网关登记（开关 UC100_SPLIT）
  { const r = provisionApi(method, p, q, body, me); if (r) return r }   // 开通包
  { const r = reviewApi(method, p, q, body, me); if (r) return r }   // 型号提交公共库、复制为我的型号（P2-10）
  { const r = modelsApi(method, p, q, body, me); if (r) return r }
  { const m = method === 'GET' && p.match(/^\/admin\/assets\/(\d+)(\/events)?$/), r = m && devcfgAsset(+m[1], me, adminDb.agents, !!m[2],
    { nameOf: (sid) => projDb.stations.find((s) => s.id === sid)?.name, stations: projDb.stations.map((s) => s.id), gwsOf: (sid) => ledgerRows().gws.filter((g) => g.project.id === sid) }); if (r) return r }   // 设备配置假数据自带的台账
  { const r = assetsApi(method, p, q, body, me, adminDb.agents); if (r) return r }
  { const ss = me?.scopes || [], plat = ss.some((s) => s.kind === 'platform'), ags = new Set(ss.map((s) => s.agent?.id).filter(Boolean))
    const sees = (sid) => { const st = mStations.find((s) => s.id === sid); return !!st && (plat || ags.has(st.agent) || ss.some((s) => (s.kind === 'tenant' && s.tenant_id === st.tenant) || s.station === st.code)) }
    const r = alarmsApi(method, p, q, me, sees, body, () => ledgerRows().devs); if (r) return r }
  { const mine = new Set((me?.scopes || []).map((s) => s.agent?.id).filter(Boolean)), plat = me?.caps?.devices?.scope === 'platform'
    const r = devcfgApi(method, p, q, body, me, { visible: () => projDb.stations.filter((s) => plat || mine.has(s.agent_id)).map((s) => s.id),
      gwsOf: (sid) => ledgerRows().gws.filter((g) => g.project.id === sid), agentOf: (sid) => projDb.stations.find((s) => s.id === sid)?.agent_id, agents: adminDb.agents })
    if (r) return r }
  { const mine = new Set((me?.scopes || []).map((s) => s.agent?.id).filter(Boolean)), plat = me?.caps?.devices?.scope === 'platform'
    const r = energyApi(method, p, me, { visible: () => projDb.stations.filter((s) => plat || mine.has(s.agent_id)).map((s) => s.id),
      devices: (sid) => devcfgDevices(sid, (x) => ledgerRows().gws.filter((g) => g.project.id === x)) }, body || {}); if (r) return r }
  { const r = projectsApi(method, p, q, body, me); if (r) return r }
  { const ss = me?.scopes || [], mine = ss.map((s) => s.agent?.id).filter(Boolean)
    // 不带 station_id：能看到项目的按缺省项目（这里取看得到的 id 最小的项目），名下没项目的服务商管理员按 id 最小的服务商
    const defaultAgent = () => mStations.filter((st) => mine.includes(st.agent) || ss.some((s) => (s.kind === 'tenant' && s.tenant_id === st.tenant) || s.station === st.code))
      .sort((a, b) => a.id - b.id)[0]?.agent ?? (mine.length ? Math.min(...mine) : null)
    const r = brandApi(method, p, q, body, me, { agents: adminDb.agents, stationAgent: (sid) => projDb.stations.find((s) => s.id === sid)?.agent_id, defaultAgent, support: platformSupport,
      sees: (sid) => { const st = projDb.stations.find((x) => x.id === sid); return !!st && (mine.includes(st.agent_id) || ss.some((s) => (s.kind === 'tenant' && s.tenant_id === st.tenant) || s.station === st.code)) } }); if (r) return r }   // 贴牌（P1-18）
  if (/^\/api\/(stations$|admin\/(users|grants))/.test(new URL(path, 'http://x').pathname.replace(/^(?!\/api)/, '/api'))) { const r = usersApi(method, new URL(path, 'http://x').pathname.replace(/^\/api/, ''), body, me); if (r) return r }
  const cap = me?.caps?.agents, platform = cap?.scope === 'platform'
  const mine = new Set((me?.scopes || []).map((s) => s.agent?.id).filter(Boolean))
  const see = (id) => platform || mine.has(id)
  const write = () => cap?.access === 'rw' && platform
  let m
  if (p === '/admin/agents' && method === 'GET') {
    if (!cap || cap.access === 'none') return err(403, 'forbidden')
    const vis = adminDb.agents.filter((a) => see(a.id)), st = mMulti('status'), pv = mMulti('province'), ids = mMulti('ids')
    const base = vis.filter((a) => (!ids || ids.includes(String(a.id))) && mQ(a.name, a.code, a.contact_name, a.contact_phone))
    const byPv = (a) => !pv || a.region_codes.some((c) => pv.includes(c.slice(0, 2) + '0000')), bySt = (a) => !st || st.includes(a.status)
    const rows = base.filter((a) => byPv(a) && bySt(a)).sort((a, b) => (b.is_direct - a.is_direct) || (b.created_at || '').localeCompare(a.created_at || ''))
    const out = mPage(rows.map((a) => ({ ...a })), { facet: { status: [base.filter(byPv), (a) => a.status], province: [base.filter(bySt), (a) => [...new Set(a.region_codes.map((c) => c.slice(0, 2) + '0000'))]] } })
    if (MQ.get('summary')) out.summary = { agents: vis.length, active: vis.filter((a) => a.status === 'active').length, disabled: vis.filter((a) => a.status !== 'active').length,
      projects: vis.reduce((x, a) => x + a.project_count, 0), direct_projects: vis.find((a) => a.is_direct)?.project_count || 0, users: vis.reduce((x, a) => x + a.user_count, 0) }
    return { status: 200, json: out }
  }
  if (p === '/admin/agents' && method === 'POST') {
    if (!write()) return err(403, 'platform admin only')
    if (!/^[a-z0-9][a-z0-9-]{1,39}$/.test(body.code || '')) return err(400, 'code: 小写字母、数字、连字符，2–40 位')
    if (adminDb.agents.some((a) => a.code === body.code)) return err(409, 'agent code already exists')
    if (body.credit_code && !CREDIT.test(body.credit_code)) return err(400, 'credit_code: 统一社会信用代码应为 18 位')
    if (body.credit_code && adminDb.agents.some((a) => a.credit_code === body.credit_code)) return err(409, 'agent credit_code already exists')
    const a = AG(++adminDb.next, body.code, body.name, body.region_codes || [], 'active', body.contact_name || null, body.contact_phone || null,
      body.credit_code || null, new Date().toISOString(), 0, 0, { note: body.note || null })
    adminDb.agents.push(a); adminAudit('agent.create', 'agent', a.id, a.id, { code: a.code }, me)
    return { status: 201, json: { ...a } }
  }
  if ((m = p.match(/^\/admin\/agents\/(\d+)(?:\/(disable|enable|users))?$/))) {
    const a = agentOf(+m[1])
    if (!a) return platform ? err(404, `agent ${m[1]} not found`) : err(403, 'not your agent')
    if (!see(a.id)) return err(403, 'not your agent')
    if (method === 'GET' && !m[2]) {
      return { status: 200, json: { ...a } }   // 项目页签改用 /admin/projects?agent_id=（列表分页规范第 19 项）
    }
    if (!write()) return err(403, 'platform admin only')
    if (method === 'PATCH') {
      if ('code' in body) return err(422, 'code 不能改')
      if (body.credit_code && !CREDIT.test(body.credit_code)) return err(400, 'credit_code: 统一社会信用代码应为 18 位')
      const before = Object.fromEntries(Object.keys(body).map((k) => [k, a[k]]))
      Object.assign(a, body, { updated_at: new Date().toISOString() }); adminAudit('agent.update', 'agent', a.id, a.id, { before, after: body }, me)
      return { status: 200, json: { ...a } }
    }
    if (m[2] === 'disable' || m[2] === 'enable') {
      if (body?.confirm !== a.code) return err(400, 'confirm: 请求体要带 confirm，值等于服务商编码')
      if (a.is_direct && m[2] === 'disable') return err(400, '直营不能停用')
      a.status = m[2] === 'disable' ? 'disabled' : 'active'; adminAudit('agent.' + m[2], 'agent', a.id, a.id, { code: a.code }, me)
      return { status: 200, json: { ...a } }
    }
    if (m[2] === 'users' && method === 'POST') {
      if (Object.values(adminDb.users).flat().some((u) => u[1] === body.login)) return err(409, `login ${body.login} already exists`)
      const id = ++adminDb.next; (adminDb.users[a.id] ||= []).push([id, body.login, body.display_name, 'active', null]); a.user_count++
      adminAudit('agent.create_user', 'user', id, a.id, { login: body.login, role: 'agent_admin' }, me)
      return { status: 201, json: { id, login: body.login, display_name: body.display_name, role: 'agent_admin', agent_id: a.id } }
    }
  }
  { const r = seg17Api(method, p, q, body, me, platform, mine); if (r) return r }
  return err(404, 'Not Found')
}

// ── 第 11 段：项目登记 / 审核 / 项目列表（结构照 newco/api_admin.py _app_json / _project_json）──
const STYPES = [{ code: 'air_compressor', name: '空压站', sort: 10, status: 'active' }, { code: 'chiller', name: '冷站', sort: 20, status: 'active' }, { code: 'other', name: '其他', sort: 30, status: 'active' }]
const STYPE = new Proxy({}, { get: (_, k) => STYPES.find((t) => t.code === k)?.name })   // 名称随字典改动
const DUP_HIDDEN = '与已有项目疑似重复'
const TEN = { lab: ['刻度云实验室', null, '江苏省无锡市新吴区菱湖大道 200 号'], wx: ['无锡惠山精密机械有限公司', '91320206MA1W8K3P2Q', '江苏省无锡市惠山区堰新路 311 号'],
  demo: ['刻度云演示', null, '江苏省无锡市滨湖区太湖新城'], sz: ['苏州吴中纺织集团', '91320506MA1Q7HT21C', '江苏省苏州市吴中区木渎镇金枫南路 88 号'],
  nb: ['宁波北仑港机械', '91330206MA2CL4N70E', '浙江省宁波市北仑区新碶街道明州路 501 号'] }
const PS = (id, code, name, tenant, type, city, agent, created, status, extra = {}) => ({ id, code, name, tenant, station_type: type, city_code: city, agent_id: agent, created_at: created, status, address: TEN[tenant][2],
  stage: 'delivered', stage_since: null, contract_no: null, signed_on: null, delivered_on: null, ...extra })
function daysAgoIso(n) { return new Date(Date.now() - n * 864e5).toISOString() }
function bjDate(iso) { return new Date(new Date(iso).getTime() + 8 * 3600e3).toISOString().slice(0, 10) }   // 北京日期
// 项目阶段字段（同后端 newco/stage.py info）：lead_days 按北京时间的日期差；合同编号只给平台 / 本服务商。
// 提醒天数后端读 PROJECT_LEAD_REMIND_DAYS（缺省 90），模拟数据用缺省值；前端只认 lead_overdue
const LEAD_REMIND_DAYS = 90, STAGE_NAME = { lead: '跟进', signed: '已签合同', delivered: '已交付' }
function stageJson(s, internal) {
  const lead = s.stage === 'lead' && s.stage_since ? Math.max(0, Math.round((new Date(bjDate(new Date().toISOString())) - new Date(bjDate(s.stage_since))) / 864e5)) : null
  const d = { stage: s.stage, stage_name: STAGE_NAME[s.stage], stage_since: s.stage_since, signed_on: s.signed_on, delivered_on: s.delivered_on, lead_days: lead, lead_overdue: lead != null && lead > LEAD_REMIND_DAYS }
  if (internal) d.contract_no = s.contract_no
  return d
}
const projDb = { next: 200, snext: 100, stations: [   // snext：新建项目的 id 从 101 起，不和下面的种子撞
  PS(11, 'st-lab-01', '实验台空压站', 'lab', 'air_compressor', '320200', 1, '2026-06-01T08:00:00+08:00', 'online'),
  PS(12, 'lab-chiller', '实验台冷站', 'lab', 'chiller', '320200', 1, '2026-06-01T08:00:00+08:00', 'online'),
  PS(21, 'wx-hs-01', longNames() ? '华东精密机械制造有限公司惠山工业园一期动力中心空压站（含余热回收）Huishan-Phase-1-Compressed-Air-Utility-Center' : '惠山一号空压站', 'wx', 'air_compressor', '320200', 2, '2026-09-20T10:00:00+08:00', 'online'),
  PS(22, 'wx-hs-02', '惠山二号空压站', 'wx', 'air_compressor', '320200', 2, '2026-10-08T14:20:00+08:00', 'offline', { application_id: 105 }),
  PS(31, 'st-demo-01', '演示空压站', 'demo', 'air_compressor', '320200', 1, '2026-06-01T08:00:00+08:00', 'online'),
  PS(41, 'st-7k2m9q4d', '木渎老厂区空压站', 'sz', 'air_compressor', '320500', 6, '2026-08-12T09:40:00+08:00', 'offline'),
  PS(51, 'st-3h8w1n6e', '北仑冷站', 'nb', 'chiller', '330200', 7, '2026-09-26T16:00:00+08:00', 'pending'),
  // 项目阶段（P1-07 / P1-08）：两个跟进中的（一个超过提醒天数）、一个已签合同还没交付的；日期相对今天
  PS(61, 'st-6a1l9d2q', '北仑二期空压站', 'nb', 'air_compressor', '330200', 7, daysAgoIso(120), 'pending', { stage: 'lead', stage_since: daysAgoIso(120) }),
  PS(62, 'st-6b4m2x7r', '惠山三号空压站', 'wx', 'air_compressor', '320200', 2, daysAgoIso(12), 'pending', { stage: 'lead', stage_since: daysAgoIso(12) }),
  PS(63, 'st-6c8n5y3s', '木渎新厂空压站', 'sz', 'air_compressor', '320500', 6, daysAgoIso(40), 'pending',
    { stage: 'signed', stage_since: daysAgoIso(6), contract_no: 'HT-2026-0063', signed_on: bjDate(daysAgoIso(6)) }),
], apps: [], retention: {} }
const APP = (id, agent, customer, credit, address, city, project, type, contact, phone, status, flags, created, extra = {}) => ({
  id, agent_id: agent, submitted_by: agent === 2 ? 21 : 30 + agent, customer_name: customer, credit_code: credit, address, city_code: city, project_name: project,
  station_type: type, contact_name: contact, contact_phone: phone, note: null, status, flags, reviewed_by: null, reviewed_at: null, review_comment: null,
  tenant_id: null, station_id: null, created_at: created, updated_at: created, submitted_by_login: agent === 2 ? 'agent_demo' : `agt${agent}-admin`, reviewed_by_login: null, ...extra })
projDb.apps.push(
  APP(101, 2, '常州武进精工科技有限公司', '91320412MA1T3R8F5K', '江苏省常州市武进区湖塘镇长虹西路 18 号', '320200', '武进一期空压站', 'air_compressor', '孙立', '13861200418', 'pending',
    { cross_region: true, city_source: 'manual', address_city: '320400', city_mismatch: true, dup_level: null, duplicates: [] }, '2026-11-15T09:20:00+08:00'),
  APP(102, 6, '苏州吴中纺织集团', null, '江苏省苏州市吴中区木渎镇金枫南路 88 号', '320500', '木渎新厂空压站', 'air_compressor', '沈建国', '13900005512', 'pending',
    { cross_region: false, city_source: 'address', dup_level: 'weak', duplicates: [{ kind: 'station', id: 41, name: '苏州吴中纺织集团 / 木渎老厂区空压站', agent_id: 6, level: 'weak' }] }, '2026-11-14T16:05:00+08:00'),
  APP(103, 7, '宁波镇海石化配套', '91330211MA2GK06Q1R', '浙江省宁波市镇海区蛟川街道 66 号', '330200', '镇海冷站', 'chiller', '陈思远', '18600007730', 'pending',
    { cross_region: false, city_source: 'address', dup_level: null, duplicates: [] }, '2026-11-13T11:30:00+08:00'),
  APP(104, 2, '江阴澄星化工', null, '江苏省无锡市江阴市澄江街道', '320200', '澄星空压站', 'air_compressor', '马超', '13961600031', 'rejected',
    { cross_region: false, city_source: 'address', dup_level: null, duplicates: [] }, '2026-11-02T10:00:00+08:00',
    { reviewed_by: 1, reviewed_by_login: 'admin', reviewed_at: '2026-11-03T15:00:00+08:00', review_comment: '客户已与直营签约，请勿重复登记。' }),
  APP(105, 2, '无锡惠山精密机械有限公司', '91320206MA1W8K3P2Q', '江苏省无锡市惠山区堰新路 311 号', '320200', '惠山二号空压站', 'air_compressor', '何伟', '13771500022', 'approved',
    { cross_region: false, city_source: 'address', dup_level: 'strong', duplicates: [{ kind: 'station', id: 21, name: '无锡惠山精密机械有限公司 / 惠山一号空压站', agent_id: 2, level: 'strong' }] }, '2026-10-06T09:00:00+08:00',
    { reviewed_by: 1, reviewed_by_login: 'admin', reviewed_at: '2026-10-08T14:20:00+08:00', tenant_id: 'wx', station_id: 22, station_code: 'wx-hs-02' }),
)
const CITIES = PROVINCES.flatMap((p) => (p.cities || p.children || []).map((c) => ({ ...c, prov: p.name })))
// 地址 → 市码：与后端 newco/dedup.resolve_city 同一套规则（只在假数据里照抄，生产前端不解析，走 resolve-city 接口）；
// web/tests/p1-04-lead-city.vitest.js 用 tests/test_dedup.py 的同一组样例地址核对两边一致
const MUNI_P = new Set(['11', '12', '31', '50']), PROV_SUF = /^(省|市|壮族自治区|回族自治区|维吾尔自治区|自治区|特别行政区)/, CITY_SUF = ['市', '州', '地区', '盟']
const normCity = (c) => (c.slice(0, 4) === '5002' ? '500100' : c.slice(2, 4) === '90' ? c : c.slice(0, 4) + '00')
const cityName = new Map(CITIES.map((c) => [c.code, c.name]))
function matchStart(s, cands, needSuffix) {
  let best = null
  for (const c of cands) if (s.startsWith(c.name) && (!needSuffix || CITY_SUF.some((x) => s.slice(c.name.length).startsWith(x))) && (!best || c.name.length > cityName.get(best).length)) best = c.code
  return best
}
function resolveCity(addr) {
  const s = (addr || '').replace(/\s+/g, '')
  if (!s) return null
  const hit = matchStart(s, CITIES, true)
  if (hit) return normCity(hit)
  const prov = PROVINCES.filter((p) => s.startsWith(p.name)).sort((a, b) => b.name.length - a.name.length)[0]
  if (prov) {
    const p2 = prov.code.slice(0, 2)
    if (MUNI_P.has(p2)) return p2 + '0100'
    const rest = s.slice(prov.name.length).replace(PROV_SUF, ''), cands = CITIES.filter((c) => c.code.startsWith(p2))
    return matchStart(rest, cands, false) || [...cands].sort((a, b) => b.name.length - a.name.length).find((c) => CITY_SUF.some((x) => rest.includes(c.name + x)))?.code || null
  }
  return matchStart(s, CITIES, false)
}
const normAddr = (s) => (s || '').replace(/[\s,，。.、（）()#-]/g, '').replace(/省|市|区|县/g, '')
function findDups(credit, address, exclude) {
  const cands = projDb.stations.map((s) => ({ kind: 'station', id: s.id, name: `${TEN[s.tenant][0]} / ${s.name}`, credit: TEN[s.tenant][1], address: s.address, agent_id: s.agent_id }))
    .concat(projDb.apps.filter((a) => a.status === 'pending' && a.id !== exclude).map((a) => ({ kind: 'application', id: a.id, name: `${a.customer_name} / ${a.project_name}`, credit: a.credit_code, address: a.address, agent_id: a.agent_id })))
  const na = normAddr(address), out = []
  for (const c of cands) {
    const nb = normAddr(c.address)
    const lv = credit && c.credit === credit ? 'strong' : na.length >= 6 && nb.length >= 6 && (na === nb || na.includes(nb) || nb.includes(na)) ? 'weak' : null
    if (lv) out.push({ kind: c.kind, id: c.id, name: c.name, agent_id: c.agent_id, level: lv })
  }
  return out.sort((a, b) => (a.level !== 'strong') - (b.level !== 'strong'))
}
const agentBrief = (id) => { const a = agentOf(id); return { id, name: a?.name, code: a?.code } }
function appJson(a, platform) {
  const d = { ...a, agent: agentBrief(a.agent_id), station_type_name: STYPE[a.station_type], flags: { ...a.flags } }
  if (!platform) { const dups = d.flags.duplicates || []; delete d.flags.duplicates; d.flags.duplicate_hint = dups.length ? DUP_HIDDEN : null; delete d.reviewed_by_login }
  return JSON.parse(JSON.stringify(d))
}
function projJson(s, kind) {
  const a = agentOf(s.agent_id)
  const d = { id: s.id, code: s.code, name: s.name, tenant: { id: s.tenant, name: TEN[s.tenant][0] }, address: s.address, station_type: s.station_type,
    station_type_name: STYPE[s.station_type], status: s.status, online: s.status === 'online', retention_days: projDb.retention[s.tenant] ?? 90, license: licInfo(s.id, kind !== 'platform' && kind !== 'agent'), agent: { name: a?.name, contact_name: a?.contact_name, contact_phone: a?.contact_phone },
    ...stageJson(s, kind === 'platform' || kind === 'agent') }
  if (kind === 'platform' || kind === 'agent') { Object.assign(d.agent, { id: a?.id, code: a?.code, is_direct: !!a?.is_direct }); Object.assign(d, { city_code: s.city_code, created_at: s.created_at, application_id: s.application_id || null }) }
  return d
}
// ---- 年费许可（第 13 段接口的模拟；规则照 newco/license.py）。日期相对今天，截图时各区间都有一条。
const ymdOf = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
const todayL = () => ymdOf(new Date())
const shiftL = (n, from) => { const d = from ? new Date(`${from}T00:00:00`) : new Date(); d.setHours(0, 0, 0, 0); d.setDate(d.getDate() + n); return ymdOf(d) }
const daysTo = (s) => Math.round((new Date(`${s}T00:00:00`) - new Date(`${todayL()}T00:00:00`)) / 864e5)
const LR = (id, sid, kind, starts, ends, note, by, at, products = ['energy', 'ops']) => ({ id, station_id: sid, kind, starts_on: starts, ends_on: ends, note, created_by: by, created_at: at || `${starts}T09:00:00+08:00`, products })
const PRODUCTS = ['energy', 'ops']
const normProducts = (v) => (Array.isArray(v) && v.length && v.every((x) => PRODUCTS.includes(x)) ? PRODUCTS.filter((x) => v.includes(x)) : null)
const licDb = { next: 20, rows: [
  LR(1, 11, 'internal', '2026-06-01', null, '迁移时补的内部许可', null), LR(2, 12, 'internal', '2026-06-01', null, null, null),
  LR(3, 11, 'paid', shiftL(-360), shiftL(5), '实验台空压站转外部试点，首年', '刻度云平台运维'),
  LR(4, 21, 'paid', shiftL(-160), shiftL(205), '合同 KD-2026-021', '刻度云平台运维'),
  LR(5, 22, 'paid', shiftL(-343), shiftL(22), null, '刻度云平台运维', undefined, ['ops']),   // 只买了设备运维（P1-11）
  LR(6, 31, 'internal', '2026-06-01', null, null, null),
  LR(7, 41, 'paid', shiftL(-371), shiftL(-6), '客户在走付款流程', '刻度云平台运维'),
  LR(8, 51, 'paid', shiftL(-405), shiftL(-40), null, '刻度云平台运维'),
  LR(9, 63, 'paid', shiftL(-6), shiftL(358), null, '刻度云平台运维'),   // 63 已签合同：签约时建的许可
] }
export const _mockTestDb = { stations: projDb.stations, licenses: licDb.rows }   // 只给测试用（tests/p107-mock-license.vitest.js）：直接放站和许可行
// 看板站点的开通模块 = 管理平台许可 mock 里该站当前那一行（同后端 products.effective）。两边按站码对上（P1-12 起实验台两边都是 st-lab-01，同线上）。
// 本地看单模块效果：localStorage['newco.mock.products'] = '{"st-lab-01":["energy"]}'（看板和管理平台是两个页面、各有一份模拟数据，管理平台里改了看板看不到）
function stationProducts(code) {
  let o = null
  try { o = JSON.parse(localStorage.getItem('newco.mock.products') || 'null') } catch { /* 无 localStorage / 不是 JSON */ }
  if (normProducts(o?.[code])) return normProducts(o[code])
  const s = projDb.stations.find((x) => x.code === code), l = s && curLic(s.id)
  return PRODUCTS.filter((p) => (l?.products || PRODUCTS).includes(p))
}
const curLic = (sid) => licDb.rows.filter((r) => r.station_id === sid).sort((a, b) => b.id - a.id)[0] || null
function licState(l, stage) {
  if (!l) return stage === 'lead' ? 'not_activated' : 'suspended'   // 同后端 newco/license.py：只有跟进阶段没许可才是未开通（P1-07），其它没许可按停用
  if (l.kind === 'internal' || !l.ends_on) return 'active'
  const d = daysTo(l.ends_on)
  if (d > 30) return 'active'
  if (d >= 0) return 'expiring'
  if (d >= -15) return 'grace'
  return shiftL(0, l.ends_on) < shiftL(-183) ? 'archive_due' : 'suspended'
}
function licInfo(sid, customer) {
  const l = curLic(sid), st = licState(l, projDb.stations.find((x) => x.id === sid)?.stage), d = l?.ends_on ? daysTo(l.ends_on) : null
  const o = { state: st, starts_on: l?.starts_on || null, ends_on: l?.ends_on || null, days_left: d, reminder: st === 'expiring' ? (d <= 7 ? 'd7' : 'd30') : null, blocked: false,
    products: l ? [...(l.products || PRODUCTS)] : null }   // 产品模块客户侧也给；没有许可行 = null（同后端 license.info）；行上没写 = 列缺省两个都开
  if (!customer) Object.assign(o, { kind: l?.kind || null, note: l?.note || null, license_id: l?.id || null })
  return o
}
function licensesApi(method, p, body, me, seesSt) {
  const cap = me?.caps?.licenses
  if (!cap || cap.access === 'none') return err(403, 'forbidden')
  const customer = !['platform', 'agent'].includes(cap.scope)
  if (p === '/admin/licenses' && method === 'GET')
  {
    const all = projDb.stations.filter(seesSt).filter((s) => mQ(s.name, s.code, TEN[s.tenant][0])).map((s) => ({ id: s.id, station_id: s.id, code: s.code, name: s.name, tenant: { id: s.tenant, name: TEN[s.tenant][0] }, ...licInfo(s.id, customer) }))
    const { rows, facet } = mFilter(all, MQ, { state: (x) => x.state })
    const sorted = mSort(rows, MQ, { ends_on: (x) => x.ends_on || '9999' }, 'default'); if (!sorted) return err(400, 'invalid_sort')
    return { status: 200, json: { ...mPage(sorted.map(({ id, ...x }) => x), { facet }), enforced: false, today: todayL() } }
  }
  const m = p.match(/^\/admin\/projects\/(\d+)\/license(\/renew|\/end-date|\/products)?$/)
  const s = m && projDb.stations.find((x) => x.id === +m[1])
  if (!s) return err(cap.scope === 'platform' ? 404 : 403, 'project not found')
  if (!seesSt(s)) return err(403, 'not your project')
  const detail = () => ({ station_id: s.id, code: s.code, name: s.name, enforced: false, ...licInfo(s.id, customer),
    ...(customer ? {} : { history: licDb.rows.filter((r) => r.station_id === s.id).sort((a, b) => b.id - a.id).map(({ station_id, ...r }) => r) }) })
  if (method === 'GET' && !m[2]) return { status: 200, json: detail() }
  if (method === 'POST' && m[2]) {
    if (cap.access !== 'rw' || cap.scope !== 'platform') return err(403, 'platform admin only')
    if (s.stage === 'lead') return err(409, '项目还在跟进阶段，请先标记已签合同', 'state_changed')
    if (body?.confirm !== s.code) return err(400, 'confirm: 请求体要带 confirm，值等于站码')
    const cur = curLic(s.id), from = licState(cur, s.stage)
    const prods = body.products == null ? null : normProducts(body.products)
    if (body.products != null && !prods) return err(422, 'products: 只能是 energy、ops 中的一个或多个')
    const curProds = cur?.products || PRODUCTS
    if (m[2] === '/products') {   // 加购 / 减购：追加一行，类型和起止日期对齐当前许可（P1-11）
      if (!prods) return err(422, 'products: 必填')
      if (!cur) return err(400, '当前没有许可，请先续费')
      if (prods.join() === curProds.join()) return err(400, 'products: 和当前开通的模块相同')
      licDb.rows.push(LR(++licDb.next, s.id, cur.kind, cur.starts_on, cur.ends_on, (body.note || '').trim() || null, me.display_name, new Date().toISOString(), prods))
      adminAudit('license.set_products', 'station', s.id, s.agent_id, { station_code: s.code, starts_on: cur.starts_on, ends_on: cur.ends_on, products: prods, from_products: [...curProds] }, me)
      return { status: 200, json: detail() }
    }
    const starts = m[2] === '/renew' ? body.starts_on : cur?.kind === 'paid' ? cur.starts_on : null
    if (!starts) return err(400, '当前没有付费许可，请用续费')
    if (!body.ends_on || body.ends_on < starts) return err(400, 'ends_on: 到期日不能早于起始日')
    licDb.rows.push(LR(++licDb.next, s.id, 'paid', starts, body.ends_on, (body.note || '').trim() || null, me.display_name, new Date().toISOString(), prods || [...curProds]))   // 不带模块 = 沿用当前那一行
    adminAudit(m[2] === '/renew' ? 'license.renew' : 'license.set_end', 'station', s.id, s.agent_id, { station_code: s.code, starts_on: starts, ends_on: body.ends_on, from_state: from, to_state: licState(curLic(s.id), s.stage), products: prods || [...curProds], from_products: cur ? [...curProds] : null }, me)
    return { status: 200, json: detail() }
  }
  return err(404, 'Not Found')
}
// 系统状态（GET /api/admin/system/status）：平台自检。localStorage 的 mock_ops 可切 ok / warn / crit / stale / absent 看各种样子
function opsStatusApi(me) {
  if (me?.caps?.projects?.scope !== 'platform') return err(403, 'platform admins only')
  const mode = globalThis.localStorage?.getItem('mock_ops') || 'ok', bad = mode === 'crit' || mode === 'stale'
  if (mode === 'absent') return { status: 200, json: { state: 'absent', checks: [] } }
  const age = mode === 'stale' ? 7200 : 130
  return { status: 200, json: { state: mode, age_s: age, checked_at: new Date(Date.now() - age * 1000).toISOString(), checks: [
    { id: 'disk', level: mode === 'ok' ? 'ok' : 'warn', used_pct: mode === 'ok' ? 41 : 83, inode_pct: 6 }, { id: 'memory', level: 'ok', available_pct: 38 },
    { id: 'db', level: 'ok', up: 1, connections: 11, max_connections: 30, size_mb: 5320 }, { id: 'ingest', level: bad ? 'crit' : 'ok', gateways: 6, silent: bad ? 6 : 1, last_min: bad ? 25 : 0 },
    { id: 'backup', level: 'ok', hours: 7, failed: 0 },
    { id: 'containers', level: bad ? 'crit' : 'ok', running: 14, restarts_15m: bad ? 4 : 0, down: bad ? ['ingest'] : [], restarted: bad ? ['ingest'] : [] }] } }
}

// 运营概览（GET /api/admin/overview）：列表数字从同一份模拟数据算（点过去筛出来的条数一致），趋势用确定性伪随机凑 30 天
function overviewApi(me) {
  if (!['platform', 'agent'].includes(me?.caps?.overview?.scope)) return err(403, 'no read access to overview')
  const get = (p) => projectsApi('GET', p, new URLSearchParams('_all=1'), null, me).json
  const projects = get('/admin/projects').items, gw = get('/admin/gateways'), apps = projDb.apps
  const rnd = (i) => { const x = Math.sin(i * 12.9898 + projects.length * 78.233) * 43758.5453; return x - Math.floor(x) }
  const day = (k) => { const d = new Date(Date.now() - k * 86400000); return d.toLocaleDateString('sv-SE', { timeZone: 'Asia/Shanghai' }) }
  const k = projects.length / 7
  const days = Array.from({ length: 30 }, (_, i) => ({ date: day(29 - i), critical: Math.round(rnd(i) * 3 * k * (i > 20 && i < 24 ? 3 : 1)),
    warning: Math.round((2 + rnd(i + 40) * 9) * k), info: Math.round((4 + rnd(i + 80) * 12) * k) }))
  const top = projects.map((p, i) => ({ station_id: p.id, code: p.code, name: p.name, count: Math.round(8 + rnd(i + 120) * 60) })).sort((a, b) => b.count - a.count).slice(0, 5)
  const lic = (st) => projects.filter((p) => p.license?.kind !== 'internal' && p.license?.state === st)
  const soonest = projects.filter((p) => p.license?.ends_on && p.license.kind !== 'internal' && p.license.days_left >= 0)
    .sort((a, b) => a.license.ends_on.localeCompare(b.license.ends_on)).slice(0, 5)
    .map((p) => ({ station_id: p.id, code: p.code, name: p.name, expires_at: p.license.ends_on, days_left: p.license.days_left }))
  const total = gw.items.length
  return { status: 200, json: { generated_at: new Date().toISOString(),
    summary: { applications_pending: apps.filter((a) => a.status === 'pending').length, gateways_offline: gw.counts.offline,
      licenses_expiring_30d: lic('expiring').length, alarms_critical_active: Math.round(2 * k) },
    alarms: { from: days[0].date, to: days[29].date, days, top },
    gateways: { days: Array.from({ length: 7 }, (_, i) => ({ date: day(6 - i), online_rate: !total || i === 2 ? null : Math.min(1, 0.9 + rnd(i + 200) * 0.1) })), offline: gw.counts.offline, total },
    licenses: { expiring: lic('expiring').length, grace: lic('grace').length, suspended: lic('suspended').length, soonest },
    projects: { by_status: ['pending', 'online', 'offline'].map((status) => ({ status, count: projects.filter((p) => p.status === status).length })) } } }
}
function projectsApi(method, p, q, body, me) {
  if (!/^\/admin\/(applications|projects|licenses|devices|gateways|station-types)/.test(p)) return null
  const cap = me?.caps?.projects, kind = cap?.scope
  if (!cap || cap.access === 'none') return err(403, 'forbidden')
  const platform = kind === 'platform', mine = new Set((me?.scopes || []).map((s) => s.agent?.id).filter(Boolean))
  const myStations = new Set((me?.scopes || []).filter((s) => s.kind === 'station').map((s) => s.station))
  const myTenants = new Set((me?.scopes || []).filter((s) => s.kind === 'tenant').map((s) => s.tenant_id))
  const seesSt = (s) => platform || (kind === 'agent' ? mine.has(s.agent_id) : myStations.has(s.code) || myTenants.has(s.tenant))
  const now = new Date().toISOString()
  let m
  if (p === '/admin/licenses' || /^\/admin\/projects\/\d+\/license/.test(p)) return licensesApi(method, p, body, me, seesSt)
  if (p.startsWith('/admin/applications')) {
    if (!platform && kind !== 'agent') return err(403, 'project applications: platform / agent admins only')
    const load = (id) => { const a = projDb.apps.find((x) => x.id === +id); if (!a) return [null, err(platform ? 404 : 403, `application ${id} not found`)]; if (!platform && !mine.has(a.agent_id)) return [null, err(403, 'not your application')]; return [a] }
    if (p === '/admin/applications' && method === 'GET') {
      let l = projDb.apps.filter((a) => platform || mine.has(a.agent_id))
      if (q.get('agent_id')) l = l.filter((a) => q.get('agent_id').split(',').includes(String(a.agent_id)))
      const all = l.sort((a, b) => b.id - a.id), st = q.get('status')?.split(','), pend = all.filter((a) => a.status === 'pending')
      const out = mPage(all.filter((a) => !st || st.includes(a.status)).map((a) => appJson(a, platform)), { facet: { status: [all, (a) => a.status] } })
      if (q.get('summary')) out.summary = { pending: pend.length, pending_cross_region: pend.filter((a) => a.flags.cross_region).length, pending_duplicate: pend.filter((a) => a.flags.duplicates?.length).length }
      return { status: 200, json: out }
    }
    if (p === '/admin/applications/resolve-city' && method === 'GET') return { status: 200, json: { city_code: resolveCity(q.get('address')) } }
    if (p === '/admin/applications' && method === 'POST') {
      if (cap.access !== 'rw') return err(403, 'forbidden')
      const stt = STYPES.find((t) => t.code === body.station_type)
      if (!stt) return err(400, `station_type: ${STYPES.filter((t) => t.status === 'active').map((t) => t.code).join(' / ')}`)
      if (stt.status !== 'active') return { status: 409, json: { detail: `站房类型 ${stt.code} 已停用，请刷新后重选`, code: 'station_type_disabled' } }
      for (const k of ['customer_name', 'address', 'project_name']) if (!(body[k] || '').trim()) return err(400, `${k} required`)
      const credit = (body.credit_code || '').trim().toUpperCase() || null
      if (credit && !CREDIT.test(credit)) return err(400, 'credit_code: 统一社会信用代码应为 18 位（数字和大写字母，不含 I O Z S V）')
      if (body.contact_phone && !/^1\d{10}$/.test(body.contact_phone)) return err(400, 'contact_phone: 11 位手机号')
      // P1-04：市必填（缺失 / null → 422）、在字典里（不在 → 400，超长也是 400），以所选为准；和地址解析不一致记 city_mismatch，跨区两个市都算（同后端 dedup.city_flags）
      if (body.city_code == null) return { status: 422, json: { detail: [{ loc: ['body', 'city_code'], msg: 'Field required' }], code: 'validation_failed' } }
      const city = body.city_code, parsed = resolveCity(body.address), mism = !!parsed && parsed !== city
      if (!CITIES.some((c) => c.code === city)) return err(400, 'city_code: 请选择项目所在市（市级区划码，要在省市字典里）')
      const aid = platform ? body.agent_id : mine.size === 1 ? [...mine][0] : body.agent_id
      if (!platform && !mine.has(aid)) return err(403, '只能以自己的服务商提交')
      const ag = agentOf(aid); if (!ag) return err(400, 'agent_id required'); if (ag.status !== 'active') return err(400, '服务商已停用，不能登记')
      const dups = findDups(credit, body.address), out = (c) => !ag.is_direct && !ag.region_codes.includes(c)
      const a = APP(++projDb.next, aid, body.customer_name.trim(), credit, body.address.trim(), city, body.project_name.trim(), body.station_type, body.contact_name || null, body.contact_phone || null, 'pending',
        { cross_region: out(city) || (mism && out(parsed)), city_source: parsed === city ? 'address' : 'manual', address_city: parsed, city_mismatch: mism, dup_level: dups[0]?.level || null, duplicates: dups }, now,
        { note: body.note || null, submitted_by_login: me.username })
      projDb.apps.push(a); adminAudit('project.submit', 'application', a.id, aid, { project_name: a.project_name, customer_name: a.customer_name }, me)
      return { status: 201, json: appJson(a, platform) }
    }
    if ((m = p.match(/^\/admin\/applications\/(\d+)$/)) && method === 'GET') { const [a, e] = load(m[1]); return e || { status: 200, json: appJson(a, platform) } }
    if ((m = p.match(/^\/admin\/applications\/(\d+)\/(withdraw|approve|reject)$/)) && method === 'POST') {
      const [a, e] = load(m[1]); if (e) return e
      if (m[2] !== 'withdraw' && !platform) return err(403, 'platform admin only')
      if (m[2] === 'withdraw' && cap.access !== 'rw') return err(403, 'forbidden')
      if (a.status !== 'pending') return err(409, m[2] === 'withdraw' ? `application is ${a.status}` : '登记单已审核或已撤回')
      if (m[2] === 'withdraw') { a.status = 'withdrawn'; a.updated_at = now; adminAudit('project.withdraw', 'application', a.id, a.agent_id, { project_name: a.project_name }, me) }
      if (m[2] === 'reject') {
        const c = (body?.comment || '').trim(); if (!c) return err(400, 'comment: 驳回要填意见')
        if (body?.confirm !== a.project_name) return err(400, 'confirm: 请求体要带 confirm，值等于项目名')
        Object.assign(a, { status: 'rejected', reviewed_by: 1, reviewed_by_login: me.username, reviewed_at: now, review_comment: c, updated_at: now })
        adminAudit('project.reject', 'application', a.id, a.agent_id, { project_name: a.project_name, comment: c }, me)
      }
      if (m[2] === 'approve') {
        // PROJECT_STAGE_FLOW（me.features.project_stage_flow）开：通过 = 跟进，不建许可，许可日期传了也忽略；关：照旧必须带许可日期
        const flow = me?.features?.project_stage_flow === true, ls = body?.license_starts_on, le = body?.license_ends_on
        if (!flow && (!ls || !le)) return err(400, 'license_starts_on / license_ends_on: 通过时要给年费许可起止日期')
        if (!flow && le < ls) return err(400, 'license_ends_on: 到期日不能早于起始日')
        const tenant = Object.entries(TEN).find(([, t]) => a.credit_code && t[1] === a.credit_code)?.[0] || (() => { const k = 't-' + Math.random().toString(36).slice(2, 10); TEN[k] = [a.customer_name, a.credit_code, a.address]; return k })()
        const sid = ++projDb.snext, code = 'st-' + Math.random().toString(36).slice(2, 10)
        projDb.stations.push(PS(sid, code, a.project_name, tenant, a.station_type, a.city_code, a.agent_id, now, 'pending', { address: a.address, application_id: a.id, ...(flow ? { stage: 'lead', stage_since: now } : {}) }))
        if (!flow) licDb.rows.push(LR(++licDb.next, sid, 'paid', ls, le, null, me.display_name, now))
        Object.assign(a, { status: 'approved', reviewed_by: 1, reviewed_by_login: me.username, reviewed_at: now, review_comment: (body?.comment || '').trim() || null, tenant_id: tenant, station_id: sid, station_code: code, updated_at: now })
        adminAudit('project.approve', 'application', a.id, a.agent_id, { project_name: a.project_name, station_code: code }, me)
      }
      return { status: 200, json: appJson(a, platform) }
    }
    return err(404, 'Not Found')
  }
  if (p === '/admin/devices' || p === '/admin/gateways') return ledgerApi(method, p, q, me, seesSt, body)
  if ((m = p.match(/^\/admin\/projects\/(\d+)\/retention$/)) && method === 'PATCH') {
    const s = projDb.stations.find((x) => x.id === +m[1])
    if (!platform || cap.access !== 'rw') return err(403, 'platform admin only')
    if (!s) return err(404, `project ${m[1]} not found`)
    if (body?.confirm !== s.code) return err(400, 'confirm: 请求体要带 confirm，值等于站码')
    if (!Number.isInteger(body.days) || body.days < 90 || body.days > 3650) return err(422, 'days: 90–3650')
    projDb.retention[s.tenant] = body.days
    return { status: 200, json: projJson(s, kind) }
  }
  // 改项目地址（api_admin.project_address）：开关关 404；平台 / 本服务商；同值不记审计；不动客户地址
  if ((m = p.match(/^\/admin\/projects\/(\d+)\/address$/)) && method === 'PATCH') {
    if (!me?.features?.station_address_edit) return err(404, '修改项目地址未开启')
    const s = projDb.stations.find((x) => x.id === +m[1])
    if (!['platform', 'agent'].includes(kind) || cap.access !== 'rw') return err(403, 'forbidden')
    const addr = (body?.address || '').trim()
    if (addr.length < 4) return err(400, addr ? 'address: 请填写项目地址（至少 4 个字）' : 'address required')
    if (!CITIES.some((c) => c.code === body?.city_code)) return err(400, 'city_code: 请选择项目所在市（市级区划码，要在省市字典里）')
    if (!s) return err(platform ? 404 : 403, `project ${m[1]} not found`)
    if (!seesSt(s)) return err(403, 'not your project')
    if (s.address !== addr || s.city_code !== body.city_code) {
      adminAudit('station.address', 'station', s.id, s.agent_id, { station_code: s.code, from_address: s.address, to_address: addr, from_city_code: s.city_code, to_city_code: body.city_code }, me)
      Object.assign(s, { address: addr, city_code: body.city_code })
    }
    return { status: 200, json: projJson(s, kind) }
  }
  // 改项目名称（api_admin.project_name）：开关、权限同改地址；同值不记审计
  if ((m = p.match(/^\/admin\/projects\/(\d+)\/name$/)) && method === 'PATCH') {
    if (!me?.features?.station_address_edit) return err(404, '修改项目地址 / 名称未开启')
    const s = projDb.stations.find((x) => x.id === +m[1])
    if (!['platform', 'agent'].includes(kind) || cap.access !== 'rw') return err(403, 'forbidden')
    const name = (body?.name || '').trim()
    if (!name) return err(400, 'name: 请填写项目名称')
    if (name.length > 100) return err(400, 'name: 项目名称最多 100 字，不能换行')
    if (!s) return err(platform ? 404 : 403, `project ${m[1]} not found`)
    if (!seesSt(s)) return err(403, 'not your project')
    if (s.name !== name) {
      adminAudit('station.rename', 'station', s.id, s.agent_id, { station_code: s.code, from_name: s.name, to_name: name }, me)
      s.name = name
    }
    return { status: 200, json: projJson(s, kind) }
  }
  // 站房类型字典（P7）：平台全部 + 引用数；服务商只读启用的；客户 403
  if (p === '/admin/station-types' || (m = p.match(/^\/admin\/station-types\/([a-z0-9_]+)(\/enable|\/disable)?$/))) {
    const sc = me?.caps?.models
    if (!sc || !['ro', 'rw'].includes(sc.access)) return err(403, 'forbidden')
    const full = kind === 'platform', refs = (c) => projDb.stations.filter((s) => s.station_type === c).length
    const row = (t) => (full ? { ...t, project_count: refs(t.code), locked: refs(t.code) > 0 || projDb.apps.some((a) => a.station_type === t.code) } : { ...t })
    if (method === 'GET') return { status: 200, json: { items: STYPES.filter((t) => full || t.status === 'active').sort((a, b) => a.sort - b.sort || a.code.localeCompare(b.code)).map(row) } }
    if (sc.access !== 'rw') return err(403, 'forbidden')
    const RE = /^[a-z][a-z0-9_]{1,39}$/
    if (method === 'POST' && !m) {
      if (!RE.test(body.code || '')) return err(400, 'code: 小写字母开头，字母、数字、下划线，2–40 位')
      if (STYPES.some((t) => t.code === body.code)) return err(409, 'station type code already exists', 'already_exists')
      const t = { code: body.code, name: (body.name || '').trim(), sort: +body.sort || 0, status: 'active' }; STYPES.push(t); return { status: 201, json: row(t) }
    }
    const t = STYPES.find((x) => x.code === m[1])
    if (!t) return err(404, 'station type not found')
    if (method === 'POST') {
      const on = m[2] === '/enable'
      if (!on && t.status === 'active' && !STYPES.some((x) => x !== t && x.status === 'active')) return err(409, '至少保留一个启用的站房类型', 'last_active')
      t.status = on ? 'active' : 'disabled'; return { status: 200, json: row(t) }
    }
    if (method === 'PATCH') {
      if (body.code && body.code !== t.code) { if (!RE.test(body.code)) return err(400, 'code: 格式不对'); if (row({ ...t }).locked ?? true) return err(409, `站房类型 ${t.code} 已被项目或登记单引用，编码不能改`, 'conflict'); if (STYPES.some((x) => x.code === body.code)) return err(409, 'station type code already exists', 'already_exists'); t.code = body.code }
      if (body.name != null) t.name = body.name.trim(); if (body.sort != null) t.sort = +body.sort
      return { status: 200, json: row(t) }
    }
  }
  if (p === '/admin/projects' && method === 'GET') {
    let l = projDb.stations.filter(seesSt)
    if (q.get('_all')) return { status: 200, json: { items: l.map((s) => projJson(s, kind)) } }   // 运营概览内部用
    if (q.get('agent_id') && (platform || kind === 'agent')) l = l.filter((s) => q.get('agent_id').split(',').includes(String(s.agent_id)))   // 客户侧没有服务商筛选
    l = l.filter((s) => mQ(s.name, s.code, TEN[s.tenant][0], s.address))
    const { rows, facet } = mFilter(l, q, { status: (s) => s.status, license_state: (s) => licState(curLic(s.id), s.stage), station_type: (s) => s.station_type, stage: (s) => s.stage })
    const sorted = mSort(rows, q, { name: (s) => s.name, created_at: (s) => s.created_at || '', license_end: (s) => curLic(s.id)?.ends_on || '9999' }, 'default')
    if (!sorted) return err(400, 'invalid_sort')
    const items = q.get('view') === 'brief' ? sorted.map((s) => ({ id: s.id, code: s.code, name: s.name, stage: s.stage, agent_id: s.agent_id })) : sorted.map((s) => projJson(s, kind))
    const out = mPage(items, { facet: Object.fromEntries(Object.entries(facet).map(([d, [r, f]]) => [d, [r, f]])) })
    if (out.facets?.station_type) out.facet_labels = { station_type: Object.fromEntries(STYPES.map((t) => [t.code, { name: t.name, status: t.status, sort: t.sort }])) }
    return { status: 200, json: out }
  }
  if ((m = p.match(/^\/admin\/projects\/(\d+)\/(sign|deliver)$/)) && method === 'POST') return stageApi(m[2], +m[1], body, me, platform && cap.access === 'rw')
  if ((m = p.match(/^\/admin\/projects\/(\d+)(\/agent)?$/))) {
    const s = projDb.stations.find((x) => x.id === +m[1])
    if (!s) return err(platform ? 404 : 403, `project ${m[1]} not found`)
    if (!seesSt(s)) return err(403, 'not your project')
    if (method === 'GET' && !m[2]) { const d = projJson(s, kind); if (d.application_id) d.application = appJson(projDb.apps.find((a) => a.id === d.application_id), platform); return { status: 200, json: d } }
    if (method === 'POST' && m[2]) {
      if (!platform) return err(403, 'platform admin only')
      const to = agentOf(body?.agent_id); if (!to) return err(404, `agent ${body?.agent_id} not found`)
      if (to.status !== 'active') return err(400, '不能换到已停用的服务商')
      if (body.confirm !== s.code) return err(400, 'confirm: 请求体要带 confirm，值等于站码')
      if (to.id === s.agent_id) return err(400, '已经属于该服务商')
      const from = agentOf(s.agent_id); s.agent_id = to.id
      adminAudit('project.change_agent', 'station', s.id, to.id, { station_code: s.code, from_agent_name: from?.name, to_agent_name: to.name }, me)
      return { status: 200, json: projJson(s, kind) }
    }
  }
  return err(404, 'Not Found')
}

// 标记已签合同 / 已交付（P1-07 POST /api/admin/projects/{id}/sign|deliver，只给平台管理员）：规则照 api_admin.project_sign / project_deliver
// 请求体先校验（同后端 pydantic：缺字段 / 不是真实日期 → 422，在进接口函数查权限、confirm、阶段之前）
function stageBody(act, b) {
  const req = act === 'sign' ? ['contract_no', 'signed_on', 'license_starts_on', 'license_ends_on'] : ['delivered_on']
  for (const k of req) if (b?.[k] == null || b[k] === '') return err(422, `${k}: Field required`)
  for (const k of req.filter((k) => k !== 'contract_no')) if (!isDate(b[k])) return err(422, `${k}: Input should be a valid date`)
  return null
}
function stageApi(act, id, body, me, platformRw) {
  const bad = stageBody(act, body); if (bad) return bad
  if (!platformRw) return err(403, 'platform admin only')
  const s = projDb.stations.find((x) => x.id === id)
  if (!s) return err(404, `project ${id} not found`)
  const now = new Date().toISOString(), online = s.status === 'online'
  if (act === 'sign') {
    const b = body || {}, contract = (b.contract_no || '').trim()
    if (b.license_ends_on < b.license_starts_on) return err(400, 'license_ends_on: 到期日不能早于起始日')
    if (!contract) return err(400, 'contract_no: 合同编号不能为空')
    const prods = b.products == null ? null : normProducts(b.products)   // P1-12：签合同带模块（同后端 sign 的 products）
    if (b.products != null && !prods) return err(422, 'products: 只能是 energy、ops 中的一个或多个')
    if (b.confirm !== s.code) return err(400, 'confirm: 请求体要带 confirm，值等于站码', 'confirm_required')
    if (s.stage !== 'lead') return err(409, '项目不在跟进阶段（已签合同或已交付）', 'state_changed')
    if (licDb.rows.some((r) => r.station_id === s.id && r.kind === 'paid')) return err(409, '项目已有付费许可（不是经签合同建的），请先核对许可记录再签合同', 'state_changed')
    licDb.rows.push(LR(++licDb.next, s.id, 'paid', b.license_starts_on, b.license_ends_on, null, me?.display_name, now, prods || [...PRODUCTS]))   // 不带模块 = 两个都开（同后端 6 参数版）
    Object.assign(s, { stage: 'signed', stage_since: now, contract_no: contract, signed_on: b.signed_on })
    adminAudit('project.sign', 'station', s.id, s.agent_id, { station_code: s.code, from_stage: 'lead', to_stage: 'signed', contract_no: contract, signed_on: b.signed_on, license_id: licDb.next }, me)
    adminAudit('license.create', 'station', s.id, s.agent_id, { station_code: s.code, license_id: licDb.next, kind: 'paid', starts_on: b.license_starts_on, ends_on: b.license_ends_on, products: prods || [...PRODUCTS] }, me)
  } else {
    if (body?.confirm !== s.code) return err(400, 'confirm: 请求体要带 confirm，值等于站码', 'confirm_required')
    if (s.stage !== 'signed') return err(409, '项目不在已签合同阶段', 'state_changed')
    if (s.signed_on && body.delivered_on < s.signed_on) return err(400, 'delivered_on: 交付日期不能早于签约日期')
    Object.assign(s, { stage: 'delivered', stage_since: now, delivered_on: body.delivered_on })
    adminAudit('project.deliver', 'station', s.id, s.agent_id, { station_code: s.code, from_stage: 'signed', to_stage: 'delivered', delivered_on: body.delivered_on, gateway_online: online }, me)
  }
  const l = curLic(s.id)
  return { status: 200, json: { id: s.id, code: s.code, name: s.name, ...stageJson(s, true), license_state: licState(l, s.stage), license_id: l?.id || null, gateway_online: online,
    ...(act === 'deliver' && !online ? { warning_code: 'no_gateway_online', warning: '还没有网关在线' } : {}) } }
}

// ---- 设备台账 / 网关状态（第 15 段接口的模拟）。按 projDb.stations 生成；运行站的网关几秒前上报，离线站的停在几小时前，接入中的从未上报。
const DEV_KIND = { compressor: '空压机', meter: '电表', ai_module: '模拟量模块', sensor: '传感器', other: '其他' }
function ledgerRows() {
  const now = Date.now(), iso = (ms) => (ms == null ? null : new Date(now - ms).toISOString())
  const gws = [], devs = []
  let did = 1000
  for (const s of projDb.stations) {
    if (s.stage === 'lead') continue   // 跟进阶段还没签合同，没有网关和设备
    const n = s.station_type === 'chiller' ? 1 : s.id === 21 ? 2 : 1
    for (let g = 1; g <= n; g++) {
      const id = `gw-${s.code}-${String(g).padStart(2, '0')}`
      const lag = s.status === 'pending' ? null : s.status === 'offline' ? (s.id === 22 ? 3.2 * 3600e3 : 2 * 86400e3 + 5 * 3600e3) : (s.id === 21 && g === 2 ? 47 * 60e3 : 4e3 + (s.id % 7) * 1e3)
      gws.push({ id, display_code: id.startsWith('kd-') ? id.toUpperCase() : id, name: n > 1 ? `${s.name} ${g} 号网关` : `${s.name}网关`, project: { id: s.id, code: s.code, name: s.name }, tenant_name: TEN[s.tenant][0],
        status: s.status === 'pending' ? 'pending' : lag < 15e3 ? 'online' : 'offline', last_seen_at: iso(lag), devices: 0, sw_version: lag != null && lag < 86400e3 ? '0.3.0' : null, _lag: lag })   // sw_version：停了两天多的那台是还不报版本的老程序
    }
    const list = s.station_type === 'chiller'
      ? [['ch1', '1# 冷水机组', 'other', '约克 YK-850', 14], ['ch2', '2# 冷水机组', 'other', '约克 YK-850', 14], ['m-ch', '冷站总电表', 'meter', '安科瑞 DTSD1352', 9], ['t-chw', '冷冻水温度', 'sensor', 'PT100 变送器', 2]]
      : [['c1', '1# 空压机', 'compressor', '阿特拉斯 GA37', 0], ['c2', '2# 空压机', 'compressor', '阿特拉斯 GA37', 0], ['c3', '3# 空压机', 'compressor', '复盛 SA-37A', 0],
         ['meter-c1', '1# 空压机电表', 'meter', '安科瑞 ADW300', 8], ['meter-c2', '2# 空压机电表', 'meter', '安科瑞 ADW300', 8], ['meter-c3', '3# 空压机电表', 'meter', '安科瑞 ADW300', 8],
         ['ai-1', '压力露点模块', 'ai_module', '研华 ADAM-4117', 4], ['dp-1', '储气罐压力', 'sensor', '麦克 MPM489', 1]]
    list.forEach(([code, name, kind, model, points], i) => {
      const gw = gws.filter((g) => g.project.id === s.id)[n > 1 && i >= 4 ? 1 : 0]
      gw.devices++
      const lag = points && gw._lag != null && gw._lag < 7 * 86400e3 ? gw._lag + 1e3 : null
      devs.push({ id: ++did + s.id * 100, code, name, kind, kind_name: DEV_KIND[kind], model, gateway: { id: gw.id, name: gw.name }, project: { id: s.id, code: s.code, name: s.name },
        tenant_name: TEN[s.tenant][0], points, last_data_at: s.status === 'pending' ? null : lag == null ? null : iso(lag) })
    })
  }
  for (const g of regGws) { const s = projDb.stations.find((x) => x.id === g.project.id); if (s) gws.push({ ...g, project: { id: s.id, code: s.code, name: s.name }, tenant_name: TEN[s.tenant][0] }) }
  return { gws: gws.map(({ _lag, ...g }) => g), devs }
}
// 登记网关（P1-09 / P1-10）：不给 asset_id 时平台生成 kd-gw- + 6 位（Crockford base32 小写，不含 i l o u），给了用那台网关资产的资产编码小写；
// display_code 大写。规则照 newco/api_admin_gateways.py，后端才是最终裁决
const regGws = []
const GW_ALPHA = '0123456789abcdefghjkmnpqrstvwxyz'
function registerGw(body, me) {
  if (me?.role !== 'platform_admin') return err(403, '只有平台管理员能登记网关')
  const s = projDb.stations.find((x) => x.id === body?.station_id); if (!s) return err(404, '项目不存在')
  if (!String(body?.name || '').trim()) return { status: 422, json: { detail: 'name: 必填', code: 'validation_failed' } }
  let id
  if (body.asset_id != null) {
    const a = assetRows(adminDb.agents).find((x) => x.id === body.asset_id && x.category.code === 'edge_gateway' && ['in_stock', 'allocated'].includes(x.status))
    if (!a) return err(404, '设备库里没有这台设备')
    id = a.asset_code.toLowerCase(); a.status = 'installed'; a.project = { id: s.id, code: s.code, name: s.name }
  } else do { id = 'kd-gw-' + Array.from({ length: 6 }, () => GW_ALPHA[Math.floor(Math.random() * 32)]).join('') } while (regGws.some((g) => g.id === id))
  if (regGws.some((g) => g.id === id) || ledgerRows().gws.some((g) => g.id === id)) return { status: 409, json: { detail: `网关编号 ${id} 已被占用`, code: 'already_exists' } }
  const g = { id, display_code: id.startsWith('kd-') ? id.toUpperCase() : id, name: body.name.trim(), project: { id: s.id }, status: 'pending', last_seen_at: null, devices: 0, sw_version: null,
    config_source: body.config_source || 'yaml', lifecycle: 'registered', lifecycle_name: '已登记未开通' }
  regGws.push(g)
  return { status: 201, json: { ...g, project: { id: s.id, code: s.code, name: s.name } } }
}
const AREA = { c1: 2, c2: 2, 'meter-c1': 2, 'meter-c2': 2, 'ai-1': 1, ch1: 2, ch2: 2 }   // 设备在哪个区域：1 = 1 号楼、2 = 1 层，别的没划
const lowFreq = {}   // 网关编号 → 登记的周期（秒）
function lowFreqApi(method, p, body, me) {
  const m = me?.features?.uc100_split === true && p.match(/^\/admin\/gateways\/([^/]+)(\/low-freq)?$/)
  if (!m || (method === 'POST') !== !!m[2] || (method === 'GET' && me.features.gateway_provision)) return null
  if (m[2]) lowFreq[m[1]] = body?.period_s ?? null
  return { status: 200, json: { id: m[1], low_freq_period_s: lowFreq[m[1]] ?? null } }
}
function ledgerApi(method, p, q, me, seesSt, body) {
  const cap = me?.caps?.[p.endsWith('devices') ? 'devices' : 'gateways']
  if (!cap || cap.access === 'none') return err(403, 'forbidden')
  if (method === 'POST' && p === '/admin/gateways') return registerGw(body, me)
  if (method !== 'GET') return err(405, 'Method Not Allowed')
  const ok = new Set(projDb.stations.filter(seesSt).map((s) => s.id))
  const { gws, devs } = ledgerRows()
  if (p.endsWith('devices')) {
    // 台账（P1-10）：设备库假数据里已安装在同一项目的硬件按顺序挂上；只给平台 / 服务商侧（同后端 devices_list 的 hw），搜索也认资产编码 / 铭牌序列号
    // 按行判（同后端 _privileged）：平台，或这台设备的站和台账都归自己管辖的服务商
    const mine = new Set((me?.scopes || []).map((x) => x.agent?.id).filter(Boolean)), stAgent = (sid) => projDb.stations.find((x) => x.id === sid)?.agent_id
    const hw = (d, a) => cap.scope === 'platform' || (cap.scope === 'agent' && mine.has(stAgent(d.project.id)) && mine.has(a.agent?.id)), lib = assetRows(adminDb.agents).filter((a) => a.status === 'installed' && a.project), used = new Map()
    for (const d of devs) { const i = used.get(d.project.id) || 0, a = lib.filter((x) => x.project.id === d.project.id)[i]; used.set(d.project.id, i + 1); d.asset = a ? { id: a.id, asset_code: a.asset_code, sn: a.sn, ok: hw(d, a) } : null }
    const base = devs.filter((d) => ok.has(d.project.id) && mQ(d.name, d.code, d.model, d.gateway?.name, d.gateway?.id, d.asset?.asset_code, d.asset?.sn))
      .map(({ asset, ...d }) => ({ ...d, asset: asset?.ok ? { id: asset.id, asset_code: asset.asset_code } : null }))
    const { rows, facet } = mFilter(base, q, { station_id: (d) => d.project.id, kind: (d) => d.kind, gateway_id: (d) => d.gateway?.id, area_id: (d) => (AREA[d.code] ? (AREA[d.code] === 2 ? [d.project.id * 10 + 1, d.project.id * 10 + 2] : [d.project.id * 10 + 1]) : 'none') })   // 区域同 mockEnergy：1 号楼 › 1 层，含下级
    if (q.get('facets')?.includes('area_id') && !/^\d+$/.test(q.get('station_id') || '')) return err(400, 'facets=area_id needs exactly one station_id')
    const direct = [facet.area_id[0], (d) => (AREA[d.code] ? String(d.project.id * 10 + AREA[d.code]) : 'none')]
    const sorted = mSort(rows, q, { name: (d) => d.name, last_seen_at: (d) => d.last_data_at || '' }, 'default'); if (!sorted) return err(400, 'invalid_sort')
    return { status: 200, json: mPage(sorted, { facet: { kind: facet.kind, station_id: facet.station_id, area_id: direct } }) }
  }
  // counts 只受可见范围和 station_id 影响（同后端），不受 status / q 影响
  const sid = q.get('station_id') && +q.get('station_id'), l = gws.filter((g) => ok.has(g.project.id) && (!sid || g.project.id === sid)), counts = { online: 0, offline: 0, pending: 0 }
  l.forEach((g) => counts[g.status]++)
  if (q.get('_all')) return { status: 200, json: { items: l, counts, stale_s: 15 } }
  const ORDER = { offline: 0, pending: 1, online: 2 }, st = q.get('status')?.split(',')
  const rows = l.filter((g) => (!st || st.includes(g.status)) && mQ(g.name, g.id, g.project.name, g.project.code)).map((g, i) => ({ ...g, _i: i }))
  const k = q.get('sort') || 'default', d = k.startsWith('-') ? -1 : 1
  if (!['default', 'last_seen_at', '-last_seen_at'].includes(k)) return err(400, 'invalid_sort')
  rows.sort(k === 'default' ? (a, b) => ORDER[a.status] - ORDER[b.status] || a._i - b._i : (a, b) => ((a.last_seen_at || '') < (b.last_seen_at || '') ? -1 : (a.last_seen_at || '') > (b.last_seen_at || '') ? 1 : 0) * d || a._i - b._i)
  return { status: 200, json: { ...mPage(rows.map(({ _i, ...g }) => g)), counts, stale_s: 15 } }
}

// ── 第 17 段：模型库 / 平台设置 / 操作日志筛选与导出（规则照 newco/api_settings.py、api_admin.audit_*，后端才是最终裁决）──
const ACTION_NAME = { 'agent.create': '新建服务商', 'agent.update': '修改服务商档案', 'agent.disable': '停用服务商', 'agent.enable': '启用服务商',
  'agent.create_user': '新建服务商管理员', 'agent.assign_station': '分配项目', 'agent.unassign_station': '项目移回直营', 'auth.login': '登录',
  'auth.logout': '退出登录', 'auth.login_failed': '登录失败', 'alarm.ack': '确认告警', 'project.submit': '提交登记', 'project.approve': '通过登记', 'project.sign': '标记已签合同', 'project.deliver': '标记已交付', 'station.address': '修改项目地址', 'station.rename': '修改项目名称', 'license.create': '开通许可',
  'license.renew': '续费', 'license.set_end': '改到期日', 'license.set_products': '改开通模块', 'user.reset_password': '重置密码', 'grant.create': '新增授权',
  'settings.update': '修改平台设置', 'audit.export': '导出操作日志' }
const CATS = { user: 'user.', grant: 'grant.', auth: 'auth.', project: ['project.', 'station.'], agent: 'agent.', license: 'license.', alarm: 'alarm.', tenant: 'tenant.', settings: 'settings.', audit: 'audit.', model: 'model.', station_type: 'station_type.' }
const CUST_PREFIX = ['user.', 'grant.', 'alarm.ack', 'license.']
const ROLE_NAME = { platform_admin: '平台管理员', agent_admin: '服务商管理员', tenant_admin: '租户管理员', site_manager: '管理员', operator: '运维员', viewer: '巡查员' }
const TPL = {
  'compressor.oilfree': { type: 'compressor', label: '无油静音空压机（一体机，自带储气罐）', model: { type: 'oilFreeCompressor' }, ports: ['out'],
    points: { p_kw: { label: '有功功率', unit: 'kW', dp: 3, required: true }, energy: { label: '有功总电能', unit: 'kWh', dp: 2 } } },
  'compressor.screw': { type: 'compressor', label: '螺杆空压机', model: { type: 'screwCompressor', params: { kw: 37 } }, ports: ['out'],
    points: { p_kw: { label: '有功功率', unit: 'kW', dp: 2, required: true }, p_out: { label: '排气压力', unit: 'MPa(G)', dp: 3, required: true }, t_out: { label: '排气温度', unit: '℃', dp: 1 }, run: { label: '运行状态', unit: '', dp: 0 } } },
  'tank.integrated': { type: 'tank', label: '储气罐（机组自带）', model: null, ports: ['in', 'out'], points: { p: { label: '压力', unit: 'MPa(G)', dp: 3, required: true } } },
  'tank.vertical': { type: 'tank', label: '立式储气罐', model: { type: 'airTank', params: { volume: 1 } }, ports: ['in', 'out'], points: { p: { label: '压力', unit: 'MPa(G)', dp: 3, required: true } } },
  'dryer.refrigerated': { type: 'dryer', label: '冷冻式干燥机', model: { type: 'refDryer' }, ports: ['in', 'out'], points: { p_kw: { label: '有功功率', unit: 'kW', dp: 2 }, dew: { label: '压力露点', unit: '℃', dp: 1 } } },
  'regulator.frl': { type: 'regulator', label: '调压过滤器', model: { type: 'regulatorFilter', params: { dn: 8 } }, ports: ['in', 'out'], points: {} },
  'manifold.block': { type: 'header', label: '分气块', model: { type: 'manifold', params: { outlets: 4 } }, ports: ['in', 'out1', 'out2', 'out3', 'out4'], points: { p: { label: '压力', unit: 'MPa(G)', dp: 3, required: true } } },
  'flowmeter.thermal': { type: 'flowmeter', label: '热式流量计', model: { type: 'flowMeter', params: { dn: 50 } }, ports: ['in', 'out'],
    points: { q: { label: '瞬时流量', unit: 'm³/min', dp: 2, required: true }, total: { label: '累计流量', unit: 'm³', dp: 0 } } },
  'valve.vent': { type: 'vent', label: '放气球阀', model: { type: 'ballValve', params: { dn: 8 } }, ports: ['a', 'b'], points: {} },
  'panel.distribution': { type: 'panel', label: '配电箱（含导轨电表）', model: { type: 'distributionBox' }, ports: [], points: {} },
  'chiller.screw': { type: 'chiller', label: '螺杆冷水机组', model: { type: 'screwChiller' }, ports: ['chw_in', 'chw_out', 'cw_in', 'cw_out'],
    points: { p_kw: { label: '有功功率', unit: 'kW', dp: 1, required: true }, t_chw_out: { label: '冷冻水出水温度', unit: '℃', dp: 1, required: true }, t_chw_in: { label: '冷冻水回水温度', unit: '℃', dp: 1 } } },
  'gateway.lora': { type: 'gateway', label: 'LoRa 网关', model: { type: 'loraGateway' }, ports: [], extra_points: true, points: { rssi: { label: '信号强度', unit: 'dBm', dp: 0 } } },
}
const settingsDb = { 'support.name': ['刻度云客户服务', '2026-11-10T09:20:00+08:00', 'admin'], 'support.phone': ['400-820-1234', '2026-11-11T09:20:00+08:00', 'admin'],
  'support.email': ['', null, null], 'support.hours': ['工作日 9:00–18:00', '2026-11-10T09:20:00+08:00', 'admin'] }
const EDIT = { 'support.name': ['联系人称呼', 40], 'support.phone': ['服务电话', 20], 'support.email': ['服务邮箱', 100], 'support.hours': ['服务时间', 40] }
const RO = (group, key, label, value, display, source, effect, note = '') => ({ group, key, label, value, display, source, effect, note })
const settingsJson = () => ({
  editable: Object.entries(EDIT).map(([key, [label, max_len]]) => ({ key, label, max_len, value: settingsDb[key][0], updated_at: settingsDb[key][1], updated_by: settingsDb[key][2] })),
  readonly: [RO('年费许可', 'LICENSE_ENFORCE', '到期停服', false, '关闭（只提醒，不停服）', 'env', 'restart', '打开后，过期超过宽限期的项目会停报告和 AI'),
    RO('年费许可', 'license.remind_days', '到期提醒', 30, '到期前 30 天', 'code', 'release', 'license.py / 99g 视图 / 看板三处一致，随版本发布改'),
    RO('年费许可', 'license.urgent_days', '紧急提醒', 7, '到期前 7 天', 'code', 'release'),
    RO('年费许可', 'license.grace_days', '宽限期', 15, '到期后 15 天', 'code', 'release', '宽限期内照常使用，过后停服'),
    RO('年费许可', 'license.archive_months', '停服后归档', 6, '停服 6 个月后', 'code', 'release'),
    RO('数据保留', 'raw_retention_days.default', '原始数据（默认）', 90, '90 天', 'db', 'db', '按客户单独设置：项目详情 → 数据保留'),
    ...[['telemetry_1m', '1 分钟聚合', '25 个月'], ['telemetry_1h_1d', '1 小时 / 1 天聚合', '永久'], ['audit_log', '操作日志', '永久，只追加'], ['agent_insight_patrol', 'AI 小时巡检', '1 年'],
      ['llm_call', '大模型调用记录', '180 天'], ['ingest_batch', '入库批次', '30 天']].map(([k, l, v]) => RO('数据保留', 'retention.' + k, l, v, v, 'db', 'db', '以库脚本为准')),
    RO('账号与安全', 'SESSION_HOURS', '登录有效期', 12, '12 小时', 'env', 'restart'),
    RO('账号与安全', 'ADMIN_READONLY_LOGINS', '只读账号', ['demo-ro'], 'demo-ro', 'env', 'restart', '这些账号在管理平台只能看，不能写'),
    RO('账号与安全', 'ALLOWED_ORIGINS', '允许的写请求来源', [], '同源', 'env', 'restart'),
    RO('账号与安全', 'COOKIE_SECURE', '登录 Cookie 仅 HTTPS', true, '是', 'env', 'restart'),
    RO('账号与安全', 'MAX_GRANTS_PER_STATION', '每个项目授权上限', 50, '50 个', 'code', 'release')],
})
const csvCell = (v) => { const s = v == null ? '' : typeof v === 'object' ? JSON.stringify(v) : String(v); const t = /^[=+\-@]/.test(s) ? "'" + s : s; return /[",\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t }

function seg17Api(method, p, q, body, me, platform, mine) {
  const cap = (f) => me?.caps?.[f]?.access
  if (p === '/admin/model-library' && method === 'GET') return cap('twin_models') && cap('twin_models') !== 'none' ? { status: 200, json: { templates: TPL, schema: 2 } } : err(403, 'forbidden')
  if (p === '/admin/settings/public' && method === 'GET') return { status: 200, json: { support: Object.fromEntries(Object.keys(EDIT).map((k) => [k.split('.')[1], settingsDb[k][0]])) } }
  if (p === '/admin/ai/chat-usage' && method === 'GET') return me?.role === 'platform_admin' ? { status: 200, json: mockAiUsage(q.get('range') || '7d') } : err(403, 'forbidden')
  if (p === '/admin/settings' && method === 'GET') return cap('settings') && cap('settings') !== 'none' ? { status: 200, json: settingsJson() } : err(403, 'forbidden')
  if (p === '/admin/settings' && method === 'PUT') {
    if (cap('settings') !== 'rw') return err(403, 'forbidden')
    if (body?.confirm !== true) return err(400, 'confirm: 请求体要带 confirm: true')
    const errs = [], clean = {}
    for (const [k, v0] of Object.entries(body.values || {})) {
      const v = (v0 || '').trim()
      if (!EDIT[k]) { errs.push(`${k}: 不能在界面上修改`); continue }
      if (v.length > EDIT[k][1]) errs.push(`${EDIT[k][0]}: 最多 ${EDIT[k][1]} 个字`)
      else if (k === 'support.phone' && !/^[0-9+\- ]*$/.test(v)) errs.push('服务电话: 只能填数字、+、- 和空格')
      else if (k === 'support.email' && v && v.split('@').length !== 2) errs.push('服务邮箱: 邮箱格式不对')
      clean[k] = v
    }
    if (errs.length) return err(400, errs.join('；'))
    const changed = Object.fromEntries(Object.entries(clean).filter(([k, v]) => settingsDb[k][0] !== v))
    if (Object.keys(changed).length) {
      const before = Object.fromEntries(Object.keys(changed).map((k) => [k, settingsDb[k][0]]))
      for (const [k, v] of Object.entries(changed)) settingsDb[k] = [v, new Date().toISOString(), me?.username || 'admin']
      adminAudit('settings.update', 'settings', '', null, { before, after: changed }, me); adminDb.audit[0].actor_role = me?.role
    }
    return { status: 200, json: settingsJson() }
  }
  if ((p === '/admin/audit' || p === '/admin/audit/export') && method === 'GET') {
    const role = me?.role, cust = !platform && !mine.size
    const sids = new Set((me?.scopes || []).map((s) => s.station).filter(Boolean).map((c) => projDb.stations.find((x) => x.code === c)?.id).filter(Boolean))
    if (role === 'tenant_admin') projDb.stations.filter((x) => x.tenant === me.scopes[0]?.tenant_id).forEach((x) => sids.add(x.id))
    let items = adminDb.audit.filter((it) => platform || (mine.size ? mine.has(it.agent_id) : sids.has(it.station_id) && CUST_PREFIX.some((x) => it.action.startsWith(x))))
    const cat = q.get('category')
    if (cat && !CATS[cat]) return err(400, `category: 未知类别 ${cat}`)
    if (cat) items = items.filter((it) => [].concat(CATS[cat]).some((x) => it.action.startsWith(x)))
    if (q.get('result')) items = items.filter((it) => (q.get('result') === 'fail' ? it.result !== 'ok' : it.result === q.get('result')))
    if (q.get('actor')) items = items.filter((it) => (it.actor_login || '').toLowerCase().includes(q.get('actor').toLowerCase()) && !(cust && it.actor_role === 'platform_admin'))
    if (q.get('system') !== '1' && !q.get('mine')) items = items.filter((it) => !(it.action === 'auth.login' && it.result === 'ok' && ['ai-agent', 'ai-chat'].includes(it.actor_login)))
    if (q.get('since')) items = items.filter((it) => it.at >= new Date(q.get('since')).toISOString())
    if (q.get('until')) items = items.filter((it) => it.at < new Date(q.get('until')).toISOString())
    if (q.get('agent_id')) items = items.filter((it) => it.agent_id === +q.get('agent_id'))
    if (q.get('station_id')) items = items.filter((it) => it.station_id === +q.get('station_id'))
    if (q.get('action')) items = items.filter((it) => it.action.startsWith(q.get('action')))
    if (q.get('target_type')) items = items.filter((it) => it.target_type === q.get('target_type') && (!q.get('target_id') || it.target_id === q.get('target_id')))
    const view = (it) => {
      const r = { ...it, actor_role: it.actor_role || (it.actor_login === 'agent_demo' ? 'agent_admin' : 'platform_admin'), action_name: ACTION_NAME[it.action] || it.action }
      if (cust) { delete r.ip; delete r.agent_id; if (r.actor_role === 'platform_admin') { r.actor_login = '刻度云平台运维'; r.actor_name = null } }
      return r
    }
    if (p.endsWith('/export')) {
      if (!q.get('since')) return err(422, 'since: 必填')
      const names = Object.fromEntries(projDb.stations.map((x) => [x.id, x.name]))
      const head = ['时间', '操作人', '角色', '操作', '动作码', '对象类型', '对象', '项目', '结果', ...(cust ? [] : ['IP']), '详情']
      const lines = items.map(view).map((r) => [new Date(r.at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }), r.actor_login, ROLE_NAME[r.actor_role], r.action_name, r.action, r.target_type, r.action.startsWith('auth.') ? r.detail?.login || r.actor_login : r.target_id,
        names[r.station_id], r.result === 'ok' ? '成功' : '失败', ...(cust ? [] : [r.ip]), r.detail])
      adminAudit('audit.export', 'audit', '', null, { rows: items.length }, me)
      return { status: 200, json: {}, text: '﻿' + [head, ...lines].map((l) => l.map(csvCell).join(',')).join('\n') }
    }
    if (!q.get('page')) {   // 游标分页（P3）：不带 page 的请求按 cursor / anchor / sort / with_total 走
      try { return { status: 200, json: mockList(items.map(view), Object.fromEntries(q), AUDIT_LIST) } }
      catch (e) { if (e instanceof MockListError) return err(400, { code: e.code, message: e.message }); throw e }
    }
    const page = +(q.get('page') || 1), size = +(q.get('page_size') || 50)   // 旧式 page（已废弃）
    return { status: 200, json: { items: items.slice((page - 1) * size, page * size).map(view), total: items.length, page, page_size: size } }
  }
  return null
}
export { mockList, MockListError } from '../lib/listing.js'   // 模拟数据公共函数（列表分页规范 §7.3）
export { mockEnergyBreakdown, mockEnergyTrend } from './mockEnergyAnalysis.js'   // 看板用能分析（P1-16）
export { mockAiAsk, mockAiChat, mockAiUpload } from './mockAiChat.js'   // 看板 AI 问答（P2-13a）

// 贴牌（P1-18）：平台缺省的客服 = 平台设置里的（同后端）；看板 GET /api/brand 的模拟
function platformSupport() { return Object.fromEntries(Object.entries(settingsDb).filter(([k]) => k.startsWith('support.')).map(([k, v]) => [k.slice(8), v[0] || null])) }
export const mockBrand = (stationId) => brandBoard(stationId, platformSupport())
