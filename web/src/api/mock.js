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
    tank: { p_mpa: P, load_mpa: LOAD_MPA, unload_mpa: UNLOAD_MPA },
    total_kw: kw[0] + kw[1] + kw[2],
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
  const st = (id, code, name, status, online, simulated) => ({ type: 'station', id, code, name, status, online, simulated })
  const ou = (id, name, sts) => ({ type: 'org_unit', id, name, kind: 'factory', simulated: sts.every((x) => x.simulated), children: sts })
  const groups = [
    ou(4, '无锡实验室', [st(2, 'st-lab-01', '实验台空压站', 'active', true, true)]),
    ou(1, '华东一厂', [st(1, 'st-demo-01', '1 号空压站', 'active', true, true)]),
    ou(2, '华东二厂', [st(3, 'st-demo-02', '2 号空压站', 'active', false, true)]),
    ou(3, '华南分厂', [st(4, 'st-demo-03', '3 号空压站', 'pending', null, true)]),
  ]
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
      if (c.type === 'station') stations.push({ id: c.id, code: c.code, name: c.name, status: c.status, online: c.online, simulated: c.simulated, path: [...here, c.name], roles: ['platform_admin'] })
      else walk(c, here)
    }
  }
  walk(tree[0], [])
  return { default_station_id: 2, tenant: { id: 't-demo', name: T }, tree, stations }
}

// ---------- 数字孪生（本地开发用的最小模拟数据；真实数据见 /api/stations/{id}/twin/*） ----------
export function mockTwinLayout() {
  const c = (i, z) => ({ id: `c${i}`, type: 'compressor', name: `${i}# 空压机`, tag: `C-0${i}`, drive: 'fixed', drive_name: '定频', rated_kw: 37, fad_m3min: 6.2,
    pos: [0, z], size: [1.5, 1, 1.5], meter_tag: `EM-0${i}`, has_points: true, points: { p_kw: { point: `meter-c${i}:p_total`, status: 'active' } } })
  const band = { low_mpa: 0.52, high_mpa: 0.78, load_mpa: 0.57, unload_mpa: 0.75, scale: [0.45, 0.85], low_note: '下限（假定）' }
  return {
    version: 1, station_id: 1, station_code: 'st-demo-01', station_name: '1 号空压站（模拟）', title: '模拟数据',
    devices: [c(1, -3), c(2, 0), c(3, 3),
      { id: 'v1', type: 'tank', name: '湿罐', tag: 'V-01', pos: [3.6, 0], size: [1.1, 1.1, 2.5], band, has_points: true, points: { p: { point: 'ai8-01:p_tank', status: 'active' } } },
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
export function mockTwinLive() {
  const t = Date.now() / 1000
  const p = 0.66 + 0.06 * Math.sin(t / 30)
  const m = (state, kw) => ({ state, label: { LOAD: '运行加载', UNLOAD: '运行卸载', STOP: '停机' }[state], delivering: state === 'LOAD', running: state !== 'STOP',
    values: [{ key: 'p_kw', label: '有功功率', value: kw, unit: 'kW', kind: 'measured', quality: 'GOOD', age_s: 0.5 }], alarm: null })
  const pv = (v) => ({ key: 'p', label: '压力', value: v, unit: 'MPa(G)', kind: 'measured', quality: 'GOOD', age_s: 0.5 })
  return {
    station_id: 1, status: 'active', gateway: { online: true, age_s: 0.5 },
    summary: { total_kw: { value: 48, unit: 'kW', kind: 'measured' }, supply_est: { value: 6.2, unit: 'm³/min', kind: 'estimated' }, running: 2, compressors: 3, alarms_active: 1 },
    devices: { c1: m('LOAD', 36.2), c2: m('UNLOAD', 11.8), c3: m('STOP', 0),
      v1: { state: 'NORMAL', label: '压力正常', values: [pv(p)], alarm: { severity: 'info', title: '储气罐压力带偏宽' } },
      v2: { state: 'NO_POINT', label: '无测点', values: [] }, f1: { state: 'NO_POINT', values: [] }, f2: { state: 'NO_POINT', values: [] },
      d1: { state: 'NO_POINT', values: [] }, cc: { state: 'NO_POINT', values: [] }, ws: { state: 'NONE', values: [] },
      hdr: { state: 'MEASURED', label: '实测', values: [pv(p - 0.02)] } },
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
    AG(1, 'ag-direct', '刻度云直营', [], 'active', null, null, null, '2026-06-01T08:00:00+08:00', 4, 0, { is_direct: true, note: '未归属代理商的项目' }),
    AG(2, 'agt-wuxi', '示例代理商（无锡）', ['320200', '320500'], 'active', '李明', '13900000512', '91320200MA1XYZ0512', '2026-09-18T10:12:00+08:00', 3, 2),
    AG(3, 'agt-zibo', '鲁中压缩空气服务（淄博）', ['370300'], 'active', '王建国', '13800002716', null, '2026-10-02T09:00:00+08:00', 0, 1),
    AG(4, 'agt-xiamen', '闽南工业运维（厦门）', ['350200', '350500'], 'active', '林志伟', '15900006620', '91350200MA2B6620XA', '2026-10-11T14:30:00+08:00', 1, 1),
    AG(5, 'agt-hefei', '皖江绿能（合肥）', ['340100'], 'disabled', '吴静', '15500009183', null, '2026-08-21T11:00:00+08:00', 2, 1),
    AG(6, 'agt-suzhou', '苏南节能科技（苏州）', ['320500', '320400', '321100'], 'active', '周海峰', '13800002261', '91320500MA1N2261XB', '2026-07-30T16:20:00+08:00', 7, 2),
    AG(7, 'agt-ningbo', '浙东能效服务（宁波）', ['330200'], 'active', '陈思远', '18600007730', null, '2026-09-05T10:00:00+08:00', 5, 1),
    AG(8, 'agt-shanghai', '沪西机电工程（上海）', ['310100'], 'active', '顾文斌', '13700004408', null, '2026-10-20T15:45:00+08:00', 4, 1),
    AG(9, 'agt-shaoguan', '粤北能源管家（韶关）', ['440200', '441800'], 'active', '黄嘉欣', '13300005047', null, '2026-11-03T09:30:00+08:00', 1, 1),
  ],
  stations: {
    1: [['lab-air', '实验台空压站', '刻度云实验室', '无锡实验室'], ['lab-chiller', '实验台冷站', '刻度云实验室', '无锡实验室']],
    2: [['st-lab-01', '实验台空压站', '无锡实验室', '无锡实验室'], ['st-east-01c', '1 号冷站', '华东一厂', '华东一厂'], ['st-xs-02', '锡山机加车间空压站', '无锡锡山机械', '锡山']],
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
const err = (status, detail) => ({ status, json: { detail } })
const agentOf = (id) => adminDb.agents.find((a) => a.id === id)
function adminAudit(action, tt, tid, agentId, detail, me) {
  adminDb.audit.unshift({ id: ++adminDb.next + 5000, at: new Date().toISOString(), actor_id: 1, actor_login: me?.username || 'admin',
    actor_name: me?.display_name || '平台管理员', action, target_type: tt, target_id: String(tid), agent_id: agentId, result: 'ok', ip: '127.0.0.1', detail })
}
const CREDIT = /^[0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10}$/

/** 模拟 /api/admin/* 。me = GET /api/admin/me 的结果（决定范围与能否写）；返回 { status, json } */

// ---- 用户与权限（第 9 段，模拟数据；规则近似 authz.GRANTABLE / can_manage_user，后端才是最终裁决） ----
const RN = { site_manager: '管理员', operator: '运维员', viewer: '巡查员', agent_admin: '代理商管理员', tenant_admin: '租户管理员' }
const mStations = [
  { id: 11, code: 'lab-air', name: '实验台空压站', tenant: 'lab', agent: 1, path: ['刻度云实验室', '实验台空压站'] },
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
  [401, 'agent_demo', '示例代理商管理员', 'active', ago(1), [[null, 'agent_admin', null, 2]]],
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
    return { status: 200, json: { stations: mStations.filter((s) => vis(s.id)).map((s) => ({ ...s, roles: myRoles(me, s) })) } }
  if (!me?.caps?.users || me.caps.users.access === 'none') return err(403, 'forbidden')
  if (p === '/admin/users' && method === 'GET') {
    const users = usersDb.list.map((u) => ({ ...u, manageable: manageable(u), grants: u.grants.filter(live).filter((g) => (g.agent_id ? plat || me.scopes.some((s) => s.agent?.id === g.agent_id) : vis(g.station_id)))
      .map((g) => { const st = mStations.find((s) => s.id === g.station_id); return { ...g, role_name: RN[g.role], station_name: st?.name || null, station_code: st?.code || null, editable: !self(u) && (g.agent_id ? plat : canGrantM(me, g.role, g.station_id)) } }) }))
      .filter((u) => u.grants.length)
    return { status: 200, json: { users, max_grants_per_station: 50, role_names: { site_manager: RN.site_manager, operator: RN.operator, viewer: RN.viewer } } }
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
  const url = new URL(path, 'http://x'), p = url.pathname.replace(/^\/api/, ''), q = url.searchParams
  if (/^\/api\/(stations$|admin\/(users|grants))/.test(new URL(path, 'http://x').pathname.replace(/^(?!\/api)/, '/api'))) { const r = usersApi(method, new URL(path, 'http://x').pathname.replace(/^\/api/, ''), body, me); if (r) return r }
  const cap = me?.caps?.agents, platform = cap?.scope === 'platform'
  const mine = new Set((me?.scopes || []).map((s) => s.agent?.id).filter(Boolean))
  const see = (id) => platform || mine.has(id)
  const write = () => cap?.access === 'rw' && platform
  let m
  if (p === '/admin/agents' && method === 'GET') {
    if (!cap || cap.access === 'none') return err(403, 'forbidden')
    return { status: 200, json: { agents: adminDb.agents.filter((a) => see(a.id)).map((a) => ({ ...a })) } }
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
      const sts = (adminDb.stations[a.id] || []).map(([code, name, tenant, org], i) => ({ id: a.id * 100 + i, code, name, tenant_id: 't' + a.id, tenant, org_unit: org, created_at: a.created_at }))
      const us = (adminDb.users[a.id] || []).map(([id, login, display_name, status, last]) => ({ id, login, display_name, status, last_login_at: last }))
      return { status: 200, json: { ...a, stations: sts, users: us } }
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
      if (body?.confirm !== a.code) return err(400, 'confirm: 请求体要带 confirm，值等于代理商编码')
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
  if (p === '/admin/audit' && method === 'GET') {
    let items = adminDb.audit.filter((it) => platform || mine.has(it.agent_id))
    if (q.get('agent_id')) items = items.filter((it) => it.agent_id === +q.get('agent_id'))
    if (q.get('action')) items = items.filter((it) => it.action.startsWith(q.get('action')))
    const page = +(q.get('page') || 1), size = +(q.get('page_size') || 50)
    return { status: 200, json: { items: items.slice((page - 1) * size, page * size), total: items.length, page, page_size: size } }
  }
  return err(404, 'Not Found')
}
