// 数字孪生：前端纯函数（不依赖 Vue / three），2D 工艺图和 3D 共用。node --test 覆盖（web/tests/twin-state.test.mjs）。
// 状态映射本身在后端（newco/twin.py，带单元测试）；这里只把状态翻译成显示用的 class / 图标 / 文字，并推断管道通断。

/** 状态 → 显示：cls 对应 CSS 颜色变量，icon 是形状（不只靠颜色区分）；3D、侧栏用 cls / icon。
 *  st 是 2D 图（组态孪生图-界面设计 3.4）的五种状态：运行 run / 卸载 unload（在转、不出气）/ 停机 stop / 告警 alarm / 离线 offline / 无测点 nopoint，
 *  另有压力超上限 warn（琥珀三角）、只有读数没有运行状态的 meas（中性实心圆）。形状见 nodes/StateIcon.vue */
import { markBoxes } from './marks.js'
export const STATE_VIEW = {
  LOAD: { cls: 'good', icon: 'dot', label: '运行加载', st: 'run' },
  RUN: { cls: 'good', icon: 'dot', label: '运行', st: 'run' },
  UNLOAD: { cls: 'warn', icon: 'ring', label: '运行卸载', st: 'unload' },
  STOP: { cls: 'off', icon: 'square', label: '停机', st: 'stop' },
  OFFLINE: { cls: 'off', icon: 'unlink', label: '离线', st: 'offline' },
  // 后端 STATE_LABEL 写的是英文 UNKNOWN（判不出状态：电表数据质量不是 GOOD），界面上一律写中文，见 view()
  UNKNOWN: { cls: 'unknown', icon: 'question', label: '状态未知', st: 'unknown' },
  FAULT: { cls: 'crit', icon: 'cross', label: '故障', st: 'alarm' },
  NORMAL: { cls: 'good', icon: 'dot', label: '压力正常', st: 'run' },
  LOW: { cls: 'crit', icon: 'down', label: '低于下限', st: 'alarm' },
  HIGH: { cls: 'warn', icon: 'up', label: '超上限', st: 'warn' },
  MEASURED: { cls: 'neutral', icon: 'dot', label: '实测', st: 'meas' },
  NO_POINT: { cls: 'none', icon: 'none', label: '无测点', st: 'nopoint' },
  NONE: { cls: 'none', icon: 'none', label: '', st: '' },
}
export const view = (d) => {
  const v = STATE_VIEW[d?.state] || STATE_VIEW.UNKNOWN
  return { ...v, label: d?.label && d.label !== 'UNKNOWN' ? d.label : v.label }
}
/** 2D 图用：没有实时数据、本来也没有测点的设备（过滤器、冷干机等）按「无测点」，不当成判不出状态 */
export const devView = (dev, d) => view(d || (dev.has_points ? d : { state: dev.type === 'workshop' ? 'NONE' : 'NO_POINT' }))   // 车间是管路终点，后端同样给 NONE
/** 2D 图上画的状态：绑了点、但点位还没接入（「离线（未接入）」）的按「没接数据」画虚线框，和断数分开；断数的状态字写「断数」 */
export const mapView = (dev, d) => {
  if (d?.state === 'OFFLINE' && (d.reason === 'pending' || /未接入/.test(d.label || '') || (d.values?.length && d.values.every((v) => v.quality === 'PENDING')))) return { ...STATE_VIEW.NO_POINT, label: '未接入' }
  if (dev?.type === 'workshop' && !dev.has_points) return STATE_VIEW.NO_POINT   // 没绑流量的车间和别的没接数据的图元一样画虚线框
  // 没绑运行点、只绑了功率等读数的泵 / 冷机 / 塔：后端给 NO_POINT，读数全超时了同样是断数
  if (d?.state === 'NO_POINT' && lostVals(d)) return STATE_VIEW.OFFLINE
  return devView(dev, d)
}
const lostVals = (d) => { const m = (d.values || []).filter((v) => v.kind === 'measured'); return m.length > 0 && m.every((v) => v.value == null || v.held) && m.some((v) => v.quality === 'STALE') }
const LOOP = { chw_s: 'chw', chw_r: 'chw', cw_s: 'cw', cw_r: 'cw' }, EQ = new Set(['chiller', 'pump', 'tower'])
/** 环路有没有水靠流量判：流量测点断数时后端按 0 算，不能画成「没水」 */
const lostFlow = (live, lp) => { const v = live?.scene?.loops?.[lp]?.values?.find((x) => x.unit === 'm³/h'); return !!v && (v.value == null || !!v.held) }
/** 时长：不到 1 分钟 / N 分钟 / H 小时 M 分 / D 天 H 小时 */
export function durText(s) {
  if (!Number.isFinite(s) || s < 0) return ''
  const m = Math.floor(s / 60), h = Math.floor(m / 60)
  return m < 1 ? '不到 1 分钟' : m < 60 ? `${m} 分钟` : h < 24 ? `${h} 小时${m % 60 ? ` ${m % 60} 分` : ''}` : `${Math.floor(h / 24)} 天${h % 24 ? ` ${h % 24} 小时` : ''}`
}
/** 2D 状态字：带子状态的写成「运行 · 加载」（界面设计 3.4） */
export const stText = (l) => (/^运行(加载|卸载)$/.test(l || '') ? `运行 · ${l.slice(2)}` : l || '')

/** 管道介质：冷冻 / 冷却水四种按原值；普通水 water；压缩空气、没写介质的都算 air。legendMedia 给图例「只列本图用到的介质」 */
export const MEDIA = { air: '压缩空气', water: '水', chw_s: '冷冻水供水', chw_r: '冷冻水回水', cw_s: '冷却水供水', cw_r: '冷却水回水' }
export const medium = (m) => (MEDIA[m] ? m : 'air')
export function legendMedia(layout) {
  if (!layout) return []
  const pipes = layout.view2d?.nodes ? pipes2D(layout) : null
  const used = new Set(pipes ? pipes.map((p) => medium(p.medium)) : layout.links?.length ? ['air'] : [])
  return Object.keys(MEDIA).filter((m) => used.has(m))
}

export const KIND = {
  measured: { short: '实测', long: '实测：有测点的读数' },
  estimated: { short: '估算', long: '估算：由实测推算（无流量计）' },
  illustrative: { short: '示意', long: '示意：由状态推断，不是测量' },
}

export const TYPE_NAME = {
  compressor: '空压机', tank: '储气罐', filter: '过滤器', dryer: '干燥机', joint: '管接头', header: '总管',
  workshop: '用气车间', controller: '联控柜', sensor: '传感器',
  regulator: '调压过滤器', vent: '放气球阀', panel: '配电箱', module: '采集模块', gateway: '采集网关',
  lora_gw: 'LoRa 网关', plug: '智能插座', shelf: '货架', pump: '水泵',
  chiller: '冷水机组', tower: '冷却塔', water_header: '分集水器', zone: '末端负荷',
}

/** 「通用卡片」类型（2D 画带标签的圆角框 + 读数列表）：实验台的配电箱、模块、网关、插座等 */
export const CARD_TYPES = new Set(['panel', 'module', 'gateway', 'lora_gw', 'plug', 'pump'])   // pump：空压站里的冷却水泵（不在气路上）按卡片显示频率 / 功率 / 压力 / 状态
/** 自动排布图（TwinProcess2D）里有专门图元的类型；其余类型一律按通用卡片画（冷机、冷却塔、分集水器、末端、以后新加的类型），
 *  不再「不认识就画不出来」（组态孪生图计划 §1.4 第 3 条、PR-2） */
export const DRAWN_TYPES = new Set(['compressor', 'tank', 'filter', 'dryer', 'header', 'workshop', 'controller', 'sensor', 'regulator', 'vent', 'joint'])
/** 多读数的传感器（温湿度 + 大气压 + RSSI…）、自动底图的通用卡片（generic.card，模板类型是 sensor）也用卡片画 */
export const isCard = (d) => CARD_TYPES.has(d.type) || !DRAWN_TYPES.has(d.type) || d.template === 'generic.card' ||
  (d.type === 'sensor' && Object.keys(d.values_meta || {}).length > 1)
/** 旋转（编辑器设计 §4.6，F6）。朝向 = views.2d.nodes[id] 的第三项，顺时针；只认 0 / 90 / 180 / 270，别的当 0 */
export const rotOf = (at) => { const r = ((+(at?.[2] ?? 0) % 360) + 360) % 360; return r % 90 === 0 ? r : 0 }
const TURN = { filter: [260, 80], regulator: [260, 80], header: [260, 90], vent: [240, 150] }   // 转成竖着时的占位：用手机竖排的画法，文字在右边
/** 能转的图元：管道从中间穿过、上下左右都说得通的。罐、空压机、冷干机、各种卡片有上下之分或者满是字，不转。look：autoLook，泵画成卡片 */
export const canTurn = (d, look) => !!d && (TURN[d.type] ? !isCard(d) : !look && (d.type === 'pump' || d.template === 'flowmeter.emf'))
/** 这台现在的朝向（不能转的图元不看坐标里的第三项） */
export const turnOf = (d, at, look) => (canTurn(d, look) ? rotOf(at) : 0)
/** 竖着时占位换成 { w, h }；不用换 → null */
export const turnBox = (d, at, look) => { const t = turnOf(d, at, look) % 180 && TURN[d.type]; return t ? { w: t[0], h: t[1] } : null }
/** 只在 3D 里出现的布局对象（货架等家具）：2D 工艺图不画 */
export const only3d = (layout) => (!layout ? layout : { ...layout, devices: layout.devices.filter((d) => d.view !== '3d') })
/** 自动排布画不了的类型（冷机、冷却塔、分集水器、末端）：和后端 twin_auto.SCHEMATIC_ONLY 同一张清单（tests/twin-e0.vitest.js 钉住两边一致）。
 *  图里一台都没有（空压站）→ 坐标式图按自动排布的样子画（autoLook）；有任何一台（冷站）→ 维持坐标式画法（编辑器设计 §2.2） */
export const SCHEMATIC_ONLY = new Set(['chiller', 'tower', 'water_header', 'zone'])
export const autoLook = (layout) => !!layout && !layout.devices.some((d) => d.view !== '3d' && SCHEMATIC_ONLY.has(d.type))
/** 图例按水系统（冷站）出：有坐标式图、且不是按自动排布样子画的（固化过的空压站仍按空压站：有卸载灯带、压力 / 功率） */
export const waterLegend = (layout) => !!layout?.view2d && !autoLook(layout)
/** 去掉管接头，两头直接连起来：自动排布图、手机清单用（接头只是数据里的分叉点，图上只看到管子交汇）。没有接头时原样返回 */
export function mergeJoints(layout) {
  const J = new Set((layout?.devices || []).filter((d) => d.type === 'joint').map((d) => d.id))
  if (!J.size) return layout
  const links = layout.links || [], pipes = layout.topology?.pipes || []
  // 从一个接头往上 / 往下找到的真设备（不走旁通）
  const reach = (id, up, seen = new Set()) => (!J.has(id) ? [id] : seen.has(id) ? [] : (seen.add(id), links.filter((l) => l[up ? 1 : 0] === id).flatMap((l) => reach(l[up ? 0 : 1], up, seen))))
  const out = [], has = new Set(), add = (a, b) => { const k = `${a}>${b}`; if (a !== b && !has.has(k)) { has.add(k); out.push([a, b]) } }
  for (const [a, b] of links) for (const x of reach(a, true)) for (const y of reach(b, false)) add(x, y)
  const bypass = pipes.filter((p) => p.bypass).map((p) => ({ ...p, a: [reach(p.a[0], true)[0]], b: [reach(p.b[0], false)[0]] })).filter((p) => p.a[0] && p.b[0] && p.a[0] !== p.b[0])
  return { ...layout, devices: layout.devices.filter((d) => !J.has(d.id)), links: out, topology: { ...layout.topology, pipes: [...pipes.filter((p) => !p.bypass && !J.has(p.a?.[0]) && !J.has(p.b?.[0])), ...bypass] } }
}
/** 坐标式图要画的管道：topology.pipes（旧格式没有拓扑时用工艺连线 links 补，id 写成「a>b」），
 *  有折线（view2d.pipes）的照折线画，没有折线、两端设备都有坐标（不是母管）的按接口自动走线（编辑器设计 §2.1） */
export function pipes2D(layout) {
  const v = layout.view2d || {}, topo = layout.topology?.pipes || []
  let all = topo.length ? topo : (layout.links || []).map(([a, b]) => ({ id: `${a}>${b}`, a: [a], b: [b] }))
  // 按自动排布样子画的图（autoLook）：自动走线只画工艺连线 links（同自动排布图；links 可能被站点文件覆盖、不等于拓扑），手画了折线的照旧画。
  // 管道是手画的图（pipes_mode = manual）每根都画：连线就是按管道算的，同一对设备之间也可能有两根
  if (topo.length && autoLook(layout) && layout.topology.pipes_mode !== 'manual') {
    const byPair = new Map()
    for (const p of topo) if (!byPair.has(`${p.a?.[0]}>${p.b?.[0]}`)) byPair.set(`${p.a?.[0]}>${p.b?.[0]}`, p)
    const out = [...new Set((layout.links || []).map(([a, b]) => `${a}>${b}`))].map((k) => byPair.get(k) || { id: k, a: [k.split('>')[0]], b: [k.split('>')[1]] })
    all = [...out, ...topo.filter((p) => (v.pipes?.[p.id] || p.bypass) && !out.includes(p))]
  }
  // 画成长母管的节点没有占位，接它的管道没折线就画不出来；管道归人管的图由 ports.js 的 barRoute 走线，照算
  const manual = layout.topology?.pipes_mode === 'manual', on2d = new Set(layout.devices.filter((d) => v.nodes?.[d.id] && (manual || !v.bars?.[d.id])).map((d) => d.id))
  return all.filter((p) => v.pipes?.[p.id] || (on2d.has(p.a?.[0]) && on2d.has(p.b?.[0]) && p.a[0] !== p.b[0]))
}

export const SEV_RANK = { critical: 3, warning: 2, info: 1 }
export const SEV_NAME = { critical: '严重', warning: '警告', info: '提示' }

/** 前端判定「数据中断」的阈值：和后端离线判定（STALE_S = 15 s）一致 */
export const STALE_MS = 15000

/**
 * 断连 / 超时：把整包 live 变成「离线（数据中断）」——读数置空（原来的数挪到 last）、状态离线、支路无气流（管道动画停）。3D、侧栏、大屏指标用它；
 * 2D 图用 holdStale：最后一包读数留着、整图变淡，图上方写断了多久。
 * 不改原对象（live 是 shallowRef 整包）。
 */
export function maskStale(live, ageMs) {
  if (!live) return live
  const s = Math.round((ageMs || 0) / 1000)
  const label = `离线（数据中断 ${s} s）`
  const devices = {}
  for (const [id, d] of Object.entries(live.devices || {})) {
    const hasVal = (d.values || []).length > 0
    devices[id] = {
      ...d, delivering: false, running: false, load_pct: null,
      values: (d.values || []).map((v) => ({ ...v, ...(v.value != null && v.kind !== 'illustrative' && { last: { value: v.value, age_s: (v.age_s || 0) + s } }), value: v.kind === 'illustrative' ? '—' : null, range: null, quality: 'STALE' })),
      ...(hasVal || ['LOAD', 'UNLOAD', 'RUN', 'STOP', 'NORMAL', 'LOW', 'HIGH', 'MEASURED', 'UNKNOWN'].includes(d.state)
        ? { state: 'OFFLINE', label, basis: `前端已 ${s} s 没有拿到实时数据（网络或后端中断），读数不再显示` } : {}),
    }
  }
  const sm = live.summary || {}
  const sc = live.scene   // 冷站的大屏指标、环路读数：同样不显示旧值
  return {
    ...live, stale: true, stale_s: s, devices,
    ...(sc && { scene: { ...sc, ...(Array.isArray(sc.kpis) && { kpis: sc.kpis.map((k) => ({ ...k, value: null, grade: null, sub: '' })) }), ...(sc.loops && { loops: Object.fromEntries(Object.entries(sc.loops).map(([k, l]) => [k, { ...l, flow: false, values: (l.values || []).map((v) => ({ ...v, value: null })) }])) }) } }),
    summary: {
      ...sm, running: null, delivering: 0,
      total_kw: sm.total_kw && { ...sm.total_kw, value: null, subtotal: null },
      supply_est: sm.supply_est && { ...sm.supply_est, value: null },
      treatment_drop: sm.treatment_drop && { ...sm.treatment_drop, value: null, warn: false },
      // 启停式小机大屏指标（今日用电 / 启停次数 / 充气时间 / 运行率）：断连后同样不再显示旧值
      start_stop: sm.start_stop && Object.fromEntries(Object.keys(sm.start_stop).map((k) => [k, null])),
    },
  }
}

/** 断连时 2D 图用的那一份：最后一包读数原样留着，标上 stale（画的人据此整图变淡、停掉管内流动；各台的状态、读数、箭头都是断开前的样子） */
export const holdStale = (live, ageMs) => live && { ...live, stale: true, stale_s: Math.round((ageMs || 0) / 1000) }
/** 2D 图用：网关不上报、全站都断了，提示条已经写了「下面是 hh:mm 的最后读数」。读数照平常的样子写（有上次读数的填回去），
 *  整图变淡加斜纹，不再逐台写断了多久。设备状态仍是断数，管子仍是「不知道」；只给图用，侧栏、大屏指标、3D 用清空的那份 */
export const holdLost = (live) => {
  const back = (v) => { if (v.value != null || v.last?.value == null) return v; const { last, age_s: _a, ...r } = v; return { ...r, value: last.value, held: true } }
  const devices = Object.fromEntries(Object.entries(live.devices || {}).map(([id, d]) => { const { since_s, ...r } = d; return [id, { ...(d.state === 'OFFLINE' ? r : d), values: (d.values || []).map(back) }] }))
  const lp = live.scene?.loops
  return { ...live, stale: true, devices, ...(lp && { scene: { ...live.scene, loops: Object.fromEntries(Object.entries(lp).map(([k, l]) => [k, { ...l, values: (l.values || []).map(back) }])) } }) }
}

/**
 * 时间序列断点：相邻两点间隔 > maxGapMs（或该点为 null）→ 在中间插一个 null，曲线断开而不是连成直线 / 掉到 0；
 * 同时返回断点区间（画灰底）。data: [[t, v], ...]，t 毫秒，按时间升序。
 */
/**
 * 曲线实际点距（秒）：取「接口声明的聚合粒度」和「相邻点时间差中位数」的较大者。
 * LoRa / 环境传感器 10–60 s 才报一次，1 h 窗口按 2 s 分桶时每桶最多一个点；若按 2 s 判断断档，
 * 每两个点之间都会被插空值，孤立点画不出线（11-15 侧栏空图）。1 s 高频测点中位数 = 粒度，不受影响。
 */
export function sampleStepS(data, intervalS = 0) {
  const dts = []
  for (let i = 1; i < (data?.length || 0); i++) { const d = data[i][0] - data[i - 1][0]; if (d > 0) dts.push(d) }
  if (!dts.length) return intervalS || 0
  dts.sort((a, b) => a - b)
  const med = Math.round(dts[dts.length >> 1] / 1000)
  return Math.max(intervalS || 0, med)
}

/**
 * 粒度文字用的「平均点距」（秒，未取整）：剔除 > 3 × 中位数的断档后取平均。
 * 冷站约 5 s 一点、按 2 s 分桶后相邻点距在 4 / 6 s 间交替，中位数每次刷新在 4、6 间跳；平均值稳定在 5。
 */
export function meanStepS(data) {
  const dts = []
  for (let i = 1; i < (data?.length || 0); i++) { const d = data[i][0] - data[i - 1][0]; if (d > 0) dts.push(d) }
  if (!dts.length) return 0
  const sorted = [...dts].sort((a, b) => a - b)
  const lim = sorted[sorted.length >> 1] * 3
  const kept = dts.filter((d) => d <= lim)
  return kept.reduce((a, b) => a + b, 0) / kept.length / 1000
}

export function withGaps(data, maxGapMs) {
  const out = [], gaps = []
  let gapStart = null
  for (let i = 0; i < data.length; i++) {
    const [t, v] = data[i]
    const prev = data[i - 1]
    if (prev && t - prev[0] > maxGapMs) {
      out.push([prev[0] + 1, null])
      if (gapStart == null) gapStart = prev[0]
    }
    if (v == null) { if (gapStart == null) gapStart = prev ? prev[0] : t } else if (gapStart != null) { gaps.push([gapStart, t]); gapStart = null }
    out.push([t, v])
  }
  if (gapStart != null && data.length) gaps.push([gapStart, data.at(-1)[0]])
  return { data: out, gaps }
}

/**
 * KPI 涨跌：最后一个完整小时 vs 之前（最多 3 个）完整小时均值。pts 最后一个是当前未满的小时，不参与。
 * lowerIsBetter：比功率、用电「降是好」→ 降显示绿。返回 { dir: 'up'|'down'|'flat', pct, good } 或 null。
 */
export function trendArrow(pts, key, lowerIsBetter = false, flatPct = 1) {
  const full = (pts || []).slice(0, -1).map((p) => p[key]).filter((v) => v != null)
  if (full.length < 2) return null
  const last = full.at(-1)
  const prev = full.slice(-4, -1)
  const base = prev.reduce((a, b) => a + b, 0) / prev.length
  if (!base) return null
  const pct = ((last - base) / base) * 100
  const dir = Math.abs(pct) < flatPct ? 'flat' : pct > 0 ? 'up' : 'down'
  return { dir, pct, good: dir === 'flat' ? null : (dir === 'down') === lowerIsBetter }
}

/** 一台设备上最主要的读数（2D / 3D 标签用） */
export function primaryValue(dev, d) {
  if (!d) return null
  if (dev.type === 'dryer') { const by = (k) => d.values?.find((v) => v.key === k), [a, b] = dev.template === 'dryer.adsorption' ? ['dew_c', 'p_kw'] : ['p_kw', 'dew_c']; return by(a) || by(b) || d.values?.[0] || null }   // 吸干机看露点，冷干机看功率
  const key = dev.type === 'compressor' ? 'p_kw' : ['tank', 'header'].includes(dev.type) ? 'p' : Object.keys(dev.points || {})[0]
  return d.values?.find((v) => v.key === key) || d.values?.[0] || null
}

export function fmtVal(v, dp) {
  if (!v || v.value == null) return '—'
  if (typeof v.value === 'string') return v.value
  const d = dp ?? (v.unit === 'MPa(G)' || v.unit === 'MPa' ? 3 : v.unit === 'kW' ? 1 : /^N?m[³3]\/(min|s)$/.test(v.unit || '') ? 2 : 1)
  return Number(v.value).toFixed(d)
}

/**
 * 管道通断（示意）：空压机出口支路只在该机「加载 / 运行」时有气流（卸载时进气阀关闭，支路无气流）；
 * 储气罐之后的主管：有机组在供气，或总管 / 罐压有有效读数（罐在放气供车间）时为通。
 * 返回 Map("a>b" → boolean)
 */
export function linkFlows(layout, live) {
  const out = new Map()
  if (!layout) return out
  const types = Object.fromEntries(layout.devices.map((d) => [d.id, d.type]))
  const L = live?.devices || {}
  // delivering 后端没给时按状态推：加载 / 运行在供气，卸载 / 停机不供气
  const dlv = (id) => L[id]?.delivering ?? ['LOAD', 'RUN'].includes(L[id]?.state)
  const anyDelivering = layout.devices.some((d) => d.type === 'compressor' && dlv(d.id))
  const pressurized = layout.devices.some((d) => (d.type === 'tank' || d.type === 'header') &&
    L[d.id]?.values?.some((v) => v.key === 'p' && v.quality === 'GOOD' && v.value > 0.15))
  const main = anyDelivering || pressurized
  for (const [a, b] of layout.links) out.set(`${a}>${b}`, types[a] === 'compressor' ? dlv(a) : main)
  // 水系统（冷站，11-12）：按 topology.pipes 的介质找环路；环路有流量、两端的主机 / 泵 / 塔都在运行才算有流（同 2D 工艺图）
  for (const p of layout.topology?.pipes || []) {
    const lp = LOOP[p.medium]
    if (!lp || p.bypass) continue
    const k = `${p.a[0]}>${p.b[0]}`
    const ends = [p.a[0], p.b[0]].filter((id) => EQ.has(types[id]))
    const on = !!live?.scene?.loops?.[lp]?.flow && ends.every((id) => L[id]?.running)
    out.set(k, on)
  }
  return out
}

/** 每根管画成哪种：'on' 有气 / 'off' 没气 / 'unknown' 不知道（上游或这一路的设备断数了）。Map("a>b" → …)，口径同 linkFlows */
export function linkStates(layout, live) {
  const flows = linkFlows(layout, live), out = new Map(), L = live?.devices || {}
  const types = Object.fromEntries((layout?.devices || []).map((d) => [d.id, d.type])), cut = (id) => ['OFFLINE', 'UNKNOWN'].includes(L[id]?.state)
  const byId = new Map((layout?.devices || []).map((d) => [d.id, d])), noData = (id) => mapView(byId.get(id), L[id]).st === 'nopoint'   // 还没接入的出口和没绑流量的一样，跟着主管画
  const src = (layout?.devices || []).filter((d) => ['compressor', 'tank', 'header'].includes(d.type)).some((d) => cut(d.id) && (d.type === 'compressor' || !noData(d.id)))   // 主管没气时：是真没气，还是有设备断数看不出来（还没接入的罐、总管不算断数）
  const WATER = new Map((layout?.topology?.pipes || []).filter((p) => LOOP[p.medium]).map((p) => [`${p.a[0]}>${p.b[0]}`, LOOP[p.medium]])), eq = (id) => EQ.has(types[id]) && cut(id)
  for (const [k, on] of flows) {
    const [a, b] = k.split('>')
    const lost = !!live && (WATER.has(k) ? !on && (eq(a) || eq(b) || lostFlow(live, WATER.get(k))) : types[a] === 'compressor' ? cut(a) : types[b] === 'workshop' && cut(b) && !noData(b) ? true : !on && src)
    out.set(k, lost ? 'unknown' : on ? 'on' : 'off')
  }
  return out
}

/** 管上的流向箭头：每段直管上大约每 step 一个，离拐角、接头 ≥ 12；几根管共用一段时不重复画。
 *  lines：[[点…], …] 只给有气的；min：比它短的不画。返回 [{ x, y, a }]（a：朝向角度，0 = 向右） */
export function flowArrows(lines, step = 46, min = 24) {
  const out = []
  for (const pts of lines) for (let i = 1; i < pts.length; i++) {
    const [p, q] = [pts[i - 1], pts[i]], len = Math.hypot(q[0] - p[0], q[1] - p[1])
    if (len < min) continue
    const n = Math.max(1, Math.round(len / step)), ux = (q[0] - p[0]) / len, uy = (q[1] - p[1]) / len
    for (let k = 0; k < n; k++) {
      const t = (len * (k + 0.5)) / n, x = p[0] + ux * t, y = p[1] + uy * t
      if (!out.some((o) => Math.abs(o.x - x) + Math.abs(o.y - y) < step * 0.6)) out.push({ x: +x.toFixed(1), y: +y.toFixed(1), a: Math.round((Math.atan2(uy, ux) * 180) / Math.PI) })
    }
  }
  return out
}

/** 旁通的字写在哪：最长的横段下面 */
export const byLabel = (pts) => { const s = pts.slice(1).map((q, i) => [pts[i], q]).sort((a, b) => Math.abs(b[1][0] - b[0][0]) - Math.abs(a[1][0] - a[0][0]))[0]; return { x: (s[0][0] + s[1][0]) / 2, y: s[0][1] + 18 } }
/** 工艺深度：从源头（没有上游的设备）出发的最长路径 */
export function depths(layout) {
  const ids = layout.devices.map((d) => d.id)
  const up = new Map(ids.map((i) => [i, []]))
  for (const [a, b] of layout.links) up.get(b)?.push(a)
  const inFlow = new Set(layout.links.flat())
  const memo = new Map()
  const depth = (id, seen = new Set()) => {
    if (memo.has(id)) return memo.get(id)
    if (seen.has(id)) return 0 // 有环时不死循环
    seen.add(id)
    const ups = up.get(id) || []
    const v = ups.length ? Math.max(...ups.map((u) => depth(u, seen))) + 1 : 0
    memo.set(id, v)
    return v
  }
  const out = new Map()
  for (const id of ids) if (inFlow.has(id)) out.set(id, depth(id))
  return out
}

// 2D 每类设备占位 [沿工艺方向, 横向]（px，viewBox 坐标）和管道端口（相对中心、沿工艺方向的进 / 出偏移）
// 图元规格见组态孪生图-界面设计 3.3；占位包住图元和下方 / 右侧的名称、状态（告警）行，告警行不会伸到别的设备上（PR-5b）
const SIZE = {
  h: { joint: [24, 24], compressor: [150, 170], tank: [130, 300], filter: [124, 190], dryer: [130, 190], header: [140, 150], workshop: [140, 100], sensor: [190, 70], controller: [190, 140],
    regulator: [130, 170], vent: [150, 120], panel: [236, 110], module: [236, 110], gateway: [236, 110], lora_gw: [236, 110], plug: [236, 110] },
  v: { joint: [24, 24], compressor: [150, 100], tank: [190, 300], filter: [80, 300], dryer: [100, 300], header: [90, 300], workshop: [80, 150], sensor: [80, 300], controller: [140, 300],
    regulator: [80, 300], vent: [170, 150], panel: [104, 300], module: [104, 300], gateway: [72, 300], lora_gw: [88, 300], plug: [72, 300] },
}
const PORT = {
  h: { joint: [0, 0], compressor: [-60, 60], tank: [-28, 28], filter: [-22, 22], dryer: [-42, 42], header: [-62, 62], workshop: [-60, -60], regulator: [-20, 20], vent: [-44, -44] },
  v: { joint: [0, 0], compressor: [-10, 50], tank: [-70, 70], filter: [-28, 28], dryer: [-30, 30], header: [-22, 22], workshop: [-22, -22], regulator: [-20, 20], vent: [-16, -16] },
}
export const port = (type, orient) => (PORT[orient][type] || [-20, 20])
/** 有专门图元的类型在自动排布图里的占位 [宽, 高]（坐标式图按它画点选区 / 告警框） */
export const nodeBox = (type, orient = 'h') => SIZE[orient][type] || [80, 60]
const MINI = new Set(['filter', 'dryer', 'tank'])
const MINI_ALONG = 92 // 手机：连续的无测点处理设备压成一行小图标，这一行沿工艺方向的高度
// 手机竖排：同一段设备横排的总宽超过 V_SPAN 就按网格折成几行（计划 §5.4 / Q5 / §9.3：简单图手机上竖排、不横滑）。
// V_SPAN = 300：竖排里最宽的单台占位（罐 / 过滤器 / 冷干机 / 总管都是 300），也是 3 台空压机一排的宽度。图宽 = V_SPAN + 2 × PAD（竖排 8）= 316：
// 看板 390 宽手机上工艺图的内容宽 = 390 − 2×12（Overview 的 px-3）− 2×1（卡片边框）− 2×16（卡片 px-4）− 2×8（画布 .tw-canvas 内边距）= 316，
// 竖排按 1:1（minScale 1）正好放下、不横滑；管理平台孪生图页签手机预览是 340、「手机效果」弹窗是 334。
// 折行后每格之间留 V_GUT 宽的竖缝、行与行之间留 V_ROWGAP 高的横缝，上面几行的支管走这些缝汇到下面的母线（见 route），不穿别的设备
const V_SPAN = 300
// 窄手机（计划 §9.3 第 2 条，Fable 定）：竖排的可用宽度 vspan 由调用方按容器宽度给（TwinProcess2D：容器内容宽 − 16，夹在 270–300 之间），
// 代替固定的 V_SPAN。vspan = 300 时输出和以前逐字节相同；< 300 时只收窄占位、去掉次要的一行字（位号、容积、「实测」），字号不变（不低于原来的字号）。
// 270 = 360 宽手机（看板内容宽 286 − 16）；再窄（320 宽手机）不管，照旧横滑
export const V_SPAN_MIN = 270
export const vspanOf = (w) => Math.min(V_SPAN, Math.max(V_SPAN_MIN, Math.floor(w - 16)))
// 一格空压机宽度低于它（390 宽手机 6 台一行 3 台时正好 92）就用窄版卡片：圆 r12 → r10、左内边距 10 → 8，名称行只留「1#」（位号在侧栏里）
export const NARROW_TILE = 92
const V_GUT = 12, V_ROWGAP = 16, V_IOGAP = 20   // V_IOGAP：段里既有进口又有出口时行间横缝再加高多少，出口横线走横缝上部、进口横线走下部，两线中心相距 V_IOGAP（见 layout2D）
// 只有一列的折行（并联的处理设备）：进口管从左边竖缝拐过来，从卡片顶边的左角进设备，不回到中轴（中轴是上一台出口管往下落的地方，
// 回到中轴看起来像上一台接下一台）。数值 = 进口点离中轴往左多少：落在卡片顶边的平直段上（冷干机卡片最窄 64 宽、圆角 10）。
// 没列的类型（罐的顶是圆的、过滤器卡片太窄）照旧从中轴进，只靠行间横缝加高把两根横线分开
const ENTRY_DX = { dryer: 20 }

/**
 * 2D 自动布局。orient = 'h'（横向，桌面）| 'v'（纵向，手机）。
 * 返回 { w, h, nodes: Map(id → {x, y, w, h, depth?, extra?}), links: [{a, b, d}], extras: [id], orient }
 * 深度（工艺顺序）→ 沿工艺方向排列；同一深度多台（并联空压机）横向排开。工艺外设备（联控柜、传感器）另起一排。
 */
// 文字宽度估算（12px 字号：中文 1em，ASCII 0.62em）；TwinProcess2D 画卡片时用同一把尺
export const tw = (s, px = 12) => [...String(s)].reduce((a, c) => a + (c.charCodeAt(0) > 255 ? px : px * 0.62), 0)
// 通用卡片需要的高度（与 nodes/Card.vue 排版对应，CARD_Y）：名称首行基线 34、续行 +15；读数首行基线 50、每行 +15、最多 4 行；
// 末行下面再留一行告警（有告警时不挤掉读数）和 9 的底边。读数行数按 values_meta 计，没有元数据的按 4 行留足。
export const CARD_Y = { tag: 18, name: 34, row: 50, step: 15, foot: 9 }
const CARD_ROWS_MAX = 4
/** 卡里另加一行「运行状态」的类型（水泵：后端按 run 测点判运行 / 停机，不进 values），读数只取前 3 行 */
export const RUN_ROW = new Set(['pump', 'chiller', 'tower'])   // 冷机、冷却塔同水泵：后端按 run / fault 判状态
export function cardNeedH(d, w) {
  const n = Object.keys(d.values_meta || {}).length
  const rows = RUN_ROW.has(d.type) ? Math.min(CARD_ROWS_MAX, n + 1) : Math.min(CARD_ROWS_MAX, n || CARD_ROWS_MAX)
  const lines = d.name && tw(d.name) > w - 28 ? 2 : 1
  return 10 + CARD_Y.row + (lines - 1) * CARD_Y.step + rows * CARD_Y.step + CARD_Y.foot   // 10：卡片在占位框里上下各缩 5
}

// 一台设备在自动排布图里的占位 [沿工艺方向, 横向, 名称折行?]。
// 卡片：卡高取「默认占位」和「按行数算的高度」较大者（横向是 [1]、纵向是 [0]），宽度不变
function sizeOf(d, orient, S, w) {
  const s = S[isCard(d) ? 'panel' : d.type] || [80, 60]
  // 横向图：名称一行放不下（标签块按占位宽度排）就折两行，占位加高一行（第三项 true 告诉标签块可以折行）
  if (!isCard(d)) return orient === 'h' && d.name && tw(d.name) > s[0] ? [s[0], s[1] + 28, true] : s
  const hi = orient === 'h' ? 1 : 0
  const need = cardNeedH(d, w ?? s[orient === 'h' ? 0 : 1])
  if (need <= s[hi]) return s
  return hi ? [s[0], need] : [need, s[1]]
}
/** 横向自动排布图里这台设备的占位 { w, h, wrap? }：坐标式图按自动排布的样子画（autoLook）时用同一把尺 */
export const boxH = (d) => { const [w, h, wrap] = sizeOf(d, 'h', SIZE.h); return { w, h, ...(wrap && { wrap }) } }

export function layout2D(layout, orient = 'h', vspan = V_SPAN) {
  // 窄手机：竖排里 300 宽的占位（罐 / 过滤器 / 冷干机 / 总管 / 通用卡片等）收到 vspan，空压机一格收到 vspan / 3（取整，三台一排正好放下）。
  // 符号大小不变，只是文字区变窄（各图元按 n.w 截断）；narrow 标在节点上，图元据此去掉次要信息（只在 vspan < 300 时）
  const narrow = orient === 'v' && vspan < V_SPAN
  const S = !narrow ? SIZE[orient] : Object.fromEntries(Object.entries(SIZE.v).map(([k, [a, b]]) => [k, [a, k === 'compressor' ? Math.min(b, Math.floor(vspan / 3)) : Math.min(b, vspan)]]))
  const sz = (d, w) => sizeOf(d, orient, S, w)
  const dmap = depths(layout)
  const raw = []
  for (const d of layout.devices) if (dmap.has(d.id)) (raw[dmap.get(d.id)] ||= []).push(d)
  // 纵向（手机）：连续 ≥ 2 个只有一台、且没有测点的处理设备（过滤器 / 冷干机 / 无测点的罐）合并成一行
  const cols = []
  for (let k = 0; k < raw.length; k++) {
    const c = raw[k] || []
    const mini = (x) => x && x.length === 1 && !x[0].has_points && MINI.has(x[0].type)
    if (orient === 'v' && mini(c) && mini(raw[k + 1])) {
      const run = []
      while (mini(raw[k])) run.push(raw[k++][0])
      k--
      cols.push({ devs: run, row: true })
    } else cols.push({ devs: c })
  }
  // 横向收紧到 1280 宽桌面总览（工艺图卡片整行）能按 1:1 显示，SVG 里 12px 字就是屏幕上的 12px
  // 竖排四周留 8（以前 14）：画布本身还有 8 的内边距，图宽 316 才放得进 390 宽手机的看板卡片（见 V_SPAN）
  const GAP = orient === 'h' ? 16 : 22
  const PAD = orient === 'h' ? 20 : 8
  // 纵向：一段放不下就折行（网格）。per 每行几台（各行尽量一样多），tile 每格宽（放 per 台时按 V_SPAN 收窄，不超过原占位）。
  // 只有一列（单台就有 300 宽的罐 / 冷干机等）时两侧各留一条竖缝：进口走左边、出口走右边，设备仍在中轴上。
  // 段里既有进口又有出口（并联的处理设备）时行间横缝加高 V_IOGAP，出口横线走上部、进口横线走下部，进口再按 ENTRY_DX 从卡片左角进，上一台的出口和下一台的进口不接成一根（不画成串联）
  const ins = new Set(layout.links.map((l) => l[1])), outs = new Set(layout.links.map((l) => l[0]))
  for (const c of cols) {
    const n = c.devs.length
    if (orient !== 'v' || c.row || n < 2 || c.devs.reduce((s, d) => s + sz(d)[1], 0) <= vspan) continue
    const cw = Math.max(...c.devs.map((d) => sz(d)[1]))
    const nr = Math.ceil(n / Math.max(1, Math.floor(vspan / cw))), per = Math.ceil(n / nr)
    const tile = Math.min(cw, per > 1 ? (vspan - (per - 1) * V_GUT) / per : vspan - 2 * V_GUT)
    const rowAlong = Math.max(...c.devs.map((d) => sz(d, tile)[0]))
    const io = c.devs.some((d) => ins.has(d.id)) && c.devs.some((d) => outs.has(d.id)), rg = io ? V_ROWGAP + V_IOGAP : V_ROWGAP
    c.grid = { nr, per, tile, rowAlong, rg, io, w: per > 1 ? per * tile + (per - 1) * V_GUT : tile + 2 * V_GUT, along: nr * rowAlong + (nr - 1) * rg }
  }
  const along = cols.map((c) => (c.row ? MINI_ALONG : c.grid ? c.grid.along : Math.max(...c.devs.map((d) => sz(d)[0]))))
  const across = cols.map((c) => (c.row ? 0 : c.grid ? c.grid.w : c.devs.reduce((s, d) => s + sz(d)[1], 0)))
  const span = Math.max(...across, 120)
  const nodes = new Map()
  const rows = []
  let pos = PAD
  cols.forEach((c, k) => {
    if (c.row) {
      const cell = span / c.devs.length
      c.devs.forEach((d, i) => nodes.set(d.id, { x: PAD + cell * (i + 0.5), y: pos + along[k] / 2 + 6, w: Math.min(cell, 84), h: 64, depth: k, mini: true, row: true, ...(narrow && { narrow }) }))
      rows.push({ x: PAD, y: pos, w: span, h: along[k], ids: c.devs.map((d) => d.id) })
    } else if (c.grid) {
      // 网格：第 r 行第 j 列。最后一行台数少时居中（差奇数台时偏左）。
      // top / bot：整段的上下沿（母线位置照不折行时算）；exit：不在最后一行的设备出口支管先落到本行下方的横缝、再横到竖缝 [x, y]；
      // entry：不在第一行的设备进口支管从竖缝下到本行上方的横缝 [x, y, 进设备的 x]（只有一列时按 ENTRY_DX 从卡片左角进）。竖缝取右边那条，最右一列取左边那条（只有一列时进左出右）
      const { nr, per, tile, rowAlong, rg, io } = c.grid, x0 = PAD + (span - c.grid.w) / 2 + (per > 1 ? 0 : V_GUT), dy = io ? V_IOGAP / 2 : 0
      const lane = (j, out) => (per > 1 ? x0 + (j === per - 1 ? j - 1 : j) * (tile + V_GUT) + tile + V_GUT / 2 : out ? x0 + tile + V_GUT / 2 : x0 - V_GUT / 2)
      c.devs.forEach((d, i) => {
        const r = Math.floor(i / per), m = r === nr - 1 ? c.devs.length - r * per : per, j = (i - r * per) + Math.floor((per - m) / 2)
        const y0 = pos + r * (rowAlong + rg)
        nodes.set(d.id, { x: x0 + j * (tile + V_GUT) + tile / 2, y: y0 + rowAlong / 2, w: tile, h: sz(d, tile)[0], depth: k, top: pos, bot: pos + along[k], ...(narrow && { narrow }),
          ...(r < nr - 1 && { exit: [lane(j, true), y0 + rowAlong + rg / 2 - dy] }),
          ...(r > 0 && { entry: [lane(j, false), y0 - rg / 2 + dy, x0 + j * (tile + V_GUT) + tile / 2 - (per > 1 ? 0 : ENTRY_DX[d.type] || 0)] }) })
      })
    } else {
      let off = PAD + (span - across[k]) / 2
      for (const d of c.devs) {
        const [a, b, wrap] = sz(d)
        const ca = pos + along[k] / 2, cb = off + b / 2
        nodes.set(d.id, orient === 'h' ? { x: ca, y: cb, w: a, h: b, depth: k, ...(wrap && { wrap }) } : { x: cb, y: ca, w: b, h: a, depth: k, ...(narrow && { narrow }) })
        off += b
      }
    }
    pos += along[k] + GAP
  })
  const lenAlong = pos - GAP + PAD
  const lenAcross = span + PAD * 2
  const extras = layout.devices.filter((d) => !dmap.has(d.id)).map((d) => d.id)
  let extra = 0
  if (orient === 'h') {
    // 工艺外设备先塞进主线下方的空处（底边对齐、从第 2 列起、不碰已有占位），图就不会因为它多出一截高度；
    // 塞不下的排在下方，超过工艺图宽度（至少 760）就换行，不把整张图撑宽
    const maxW = Math.max(lenAlong, 760)
    const free = (b) => ![...nodes.values()].some((o) => Math.abs(o.x - b.x) * 2 < o.w + b.w + 8 && Math.abs(o.y - b.y) * 2 < o.h + b.h + 8)
    let tx = PAD + along[0] + GAP
    const left = []
    for (const id of extras) {
      const [a, b] = sz(layout.devices.find((x) => x.id === id))
      let put = null
      for (let x0 = tx; !put && x0 + a <= lenAlong - PAD; x0 += 8) {
        const c = { x: x0 + a / 2, y: lenAcross - PAD - b / 2, w: a, h: b, extra: true }
        if (free(c)) put = c
      }
      if (put) { nodes.set(id, put); tx = put.x + a / 2 + GAP } else left.push(id)
    }
    let p = PAD, rowY = lenAcross, rowH = 0
    for (const id of left) {
      const [a, b] = sz(layout.devices.find((x) => x.id === id))
      if (p > PAD && p + a > maxW - PAD) { p = PAD; rowY += rowH + 8; rowH = 0 }
      nodes.set(id, { x: p + a / 2, y: rowY + b / 2, w: a, h: b, extra: true })
      p += a + GAP
      rowH = Math.max(rowH, b)
      extra = Math.max(extra, rowY - lenAcross + b + 16)
    }
  } else {
    for (const id of extras) {
      const [a] = sz(layout.devices.find((x) => x.id === id), lenAcross - PAD * 2)
      nodes.set(id, { x: lenAcross / 2, y: lenAlong + extra + a / 2, w: lenAcross - PAD * 2, h: a, extra: true, ...(narrow && { narrow }) })
      extra += a + 8
    }
  }
  const types = Object.fromEntries(layout.devices.map((d) => [d.id, d.type]))
  const links = layout.links.map(([a, b]) => { const pts = routePts(nodes.get(a), nodes.get(b), orient, types[a], types[b]); return { a, b, d: pts ? pipePath(pts) : '', pts: pts || [] } })
  return orient === 'h'
    ? { w: lenAlong, h: lenAcross + extra, nodes, links, extras, orient, rows }
    : { w: lenAcross, h: lenAlong + extra, nodes, links, extras, orient, rows }
}

/** A 在 B 右边（横向）时的绕行：从 A 右侧出外框，走两台之外的一条横道（上下有空当走空当正中，没有就绕到两台的上面或下面、取近的），
 *  到 B 左边再拐进进口 x2。不从 A 身体底下往回穿，也不和两台之间的主干线重合。竖向用 flip 换轴后调它。
 *  obs：要避开的框 { x, y, w, h, go? }（中心 + 宽高）：图上别的设备占位，加上编辑器画出来的未摆放框（整个框当一个障碍，go = 40）。
 *  横道碰到就往外推到框外 go（没给就是 OBS_GO = 40 + 16：未摆放框比占位左右多 16、下多 10，单台设备也按离框 40 留）。
 *  只看横道（竖段贴着 A、B 两台走，不避） */
const GO = 20, OBS_GO = 56
function around(A, B, x2, obs = []) {
  const ex = A.x + A.w / 2 + GO, bx = B.x - B.w / 2 - GO, at = A.y - A.h / 2, ab = A.y + A.h / 2, bt = B.y - B.h / 2, bb = B.y + B.h / 2
  const others = obs.filter((o) => o && o !== A && o !== B && !(o.x === A.x && o.y === A.y) && !(o.x === B.x && o.y === B.y))
  const g = (o) => o.go ?? OBS_GO
  const hit = (y) => others.find((o) => o.x + o.w / 2 + g(o) > bx && o.x - o.w / 2 - g(o) < ex && y > o.y - o.h / 2 - g(o) && y < o.y + o.h / 2 + g(o))
  const push = (y, dir) => { for (let o, n = 0; (o = hit(y)) && n < 50; n++) y = dir > 0 ? o.y + o.h / 2 + g(o) : o.y - o.h / 2 - g(o); return y }
  const up = push(Math.min(at, bt) - GO, -1), dn = push(Math.max(ab, bb) + GO, 1), cost = (y) => Math.abs(A.y - y) + Math.abs(B.y - y)
  const gap = bt - ab >= 2 * GO ? (ab + bt) / 2 : at - bb >= 2 * GO ? (bb + at) / 2 : null
  const ly = gap != null && !hit(gap) ? gap : cost(up) <= cost(dn) ? up : dn
  return [[A.x + A.w / 2, A.y], [ex, A.y], [ex, ly], [bx, ly], [bx, B.y], [x2, B.y]]
}
// 线段穿过占位内部（边上不算）
const cuts = (p, q, o) => { const l = o.x - o.w / 2 + 1, r = o.x + o.w / 2 - 1, t = o.y - o.h / 2 + 1, b = o.y + o.h / 2 - 1
  return Math.max(p[0], q[0]) > l && Math.min(p[0], q[0]) < r && Math.max(p[1], q[1]) > t && Math.min(p[1], q[1]) < b }
function ell(A, B, P, Q, so, si, obs = []) {
  // 占位框含名字、比符号宽：出口 / 进口那一侧收到接口上（管道贴着符号边进出不算穿过）
  const edge = (o, x, side) => { const l = side > 0 ? o.x - o.w / 2 : x, r = side > 0 ? x : o.x + o.w / 2; return { ...o, x: (l + r) / 2, w: r - l } }
  const a = edge(A, P[0], so), b = edge(B, Q[0], si)
  const others = obs.filter((o) => o && !(o.x === A.x && o.y === A.y) && !(o.x === B.x && o.y === B.y))
  const ym = A.y < B.y ? (A.y + A.h / 2 + B.y - B.h / 2) / 2 : (B.y + B.h / 2 + A.y - A.h / 2) / 2
  for (const mid of [[[Q[0], P[1]]], [[P[0], Q[1]]], [[P[0], ym], [Q[0], ym]]]) {
    const pts = [P, ...mid, Q].filter((q, i, arr) => !i || q[0] !== arr[i - 1][0] || q[1] !== arr[i - 1][1])
    if (pts.length > 1 && pts[1][1] === P[1] && (pts[1][0] - P[0]) * so < 0) continue   // 横着出：得朝接口那一侧出
    const pv = pts[pts.length - 2]
    if (pv[1] === Q[1] && (pv[0] - Q[0]) * si < 0) continue                              // 横着进：得从接口那一侧进
    let bad = false
    for (let i = 1; i < pts.length && !bad; i++) bad = [a, b, ...others].some((o) => cuts(pts[i - 1], pts[i], o))
    if (!bad) return pts
  }
  return null
}
const flip = (o) => ({ ...o, x: o.y, y: o.x, w: o.h, h: o.w })
/** 管道走线（自动排布图和坐标式图共用，编辑器设计 §2.1）：A、B 是两端设备的占位 { x, y, w, h }（中心坐标），
 *  ta、tb 是类型（按 port() 取出口 / 进口偏移）。横向：同高直连，否则 Z 形（在两台中间拐）；A 跑到 B 右边（编辑器里拖过去）时绕行（around）。
 *  竖向同理（A 跑到 B 下面）。obs：绕行时要避开的别的设备占位（只在绕行时用）。返回折线点 [[x, y], …]，没有一端时返回 null */
export function routePts(A, B, orient, ta, tb, obs, ends) {
  if (!A || !B) return null
  let o1 = port(ta, orient)[1], i2 = port(tb, orient)[0], ya = A.y, yb = B.y
  // ends（F2 接口位置表，ports.js）：{ o: 出发那一端的接口偏移 [dx, dy], i: 到达那一端的 }，给了就替换按类型的进 / 出偏移。只用于横向
  if (orient === 'h' && ends) {
    if (ends.o) { o1 = ends.o[0]; ya = A.y + ends.o[1] }
    if (ends.i) { i2 = ends.i[0]; yb = B.y + ends.i[1] }
  }
  let pts
  if (orient === 'h') {
    const x1 = A.x + o1, x2 = B.x + i2, mx = (A.x + A.w / 2 + B.x - B.w / 2) / 2
    if (A.x + A.w / 2 > B.x - B.w / 2) {
      // 上下错开的两台（F2 串进竖着的管道）：先试一个弯的 L，再试在两台之间的缝里横过去的 Z；侧口可以竖着进出，不穿过两台、不碰别的设备才用；否则绕行
      if (ends && (pts = ell(A, B, [x1, ya], [x2, yb], o1, i2, obs))) return pts
      pts = around(A, B, x2, obs)
      if (ya !== A.y || yb !== B.y) pts = pts.map(([x, y], i) => [x, i < 2 ? ya : i > 3 ? yb : y])
    } else pts = Math.abs(ya - yb) < 1 ? [[x1, ya], [x2, ya]] : [[x1, ya], [mx, ya], [mx, yb], [x2, yb]]
  } else if (A.row && B.row) pts = [[A.x + 16, A.y], [B.x - 16, A.y]]   // 同一行小图标之间横向连
  else {
    // 母线 my：上一段下沿和下一段上沿的正中（折行的段按整段算，见 layout2D 的 top / bot）
    const y1 = A.y + (A.mini ? 16 : o1), y2 = B.y + (B.mini ? -16 : i2), my = ((A.bot ?? A.y + A.h / 2) + (B.top ?? B.y - B.h / 2)) / 2
    if (A.exit || B.entry) {
      // 折行的段：出口先落到本行下方横缝、走竖缝下到母线；进口从母线走竖缝下到本行上方横缝再进设备。共线的中间点去掉
      const head = A.mini ? [[A.x + 16, A.y], [A.x + 26, A.y], [A.x + 26, my]] : [[A.x, y1], ...(A.exit ? [[A.x, A.exit[1]], A.exit, [A.exit[0], my]] : [[A.x, my]])]
      const tail = B.entry ? [[B.entry[0], my], [B.entry[0], B.entry[1]], [B.entry[2], B.entry[1]], [B.entry[2], y2]] : [[B.x, my], [B.x, y2]]
      pts = [...head, ...tail].filter((q, i, a) => !i || q[0] !== a[i - 1][0] || q[1] !== a[i - 1][1])
      pts = pts.filter((q, i, a) => !i || i === a.length - 1 || !((a[i - 1][0] === q[0] && q[0] === a[i + 1][0]) || (a[i - 1][1] === q[1] && q[1] === a[i + 1][1])))
    } else {
      pts = !A.mini && !B.mini && A.y + A.h / 2 > B.y - B.h / 2 ? around(flip(A), flip(B), y2, obs?.map(flip)).map(([y, x]) => [x, y])
        : Math.abs(A.x - B.x) < 1 ? [[A.x, y1], [A.x, y2]]
        : A.mini ? [[A.x + 16, A.y], [A.x + 26, A.y], [A.x + 26, my], [B.x, my], [B.x, y2]]   // 行末从右侧出，不穿过位号
          : [[A.x, y1], [A.x, my], [B.x, my], [B.x, y2]]
    }
  }
  return pts
}
export const route = (A, B, orient, ta, tb) => { const pts = routePts(A, B, orient, ta, tb); return pts ? pipePath(pts) : '' }

/** 固化（编辑器设计 §2.2）：把当前的横向自动排布（layout2D(…, 'h')，货架等只在 3D 的不算）一次写成显式坐标，
 *  给 views.2d.nodes 用：{ 设备 id: [x, y] }。纯函数；固化后坐标式图（autoLook）画出来和自动排布图一样 */
export function freeze2D(layout) {
  const g = layout2D(only3d(layout), 'h')
  return Object.fromEntries([...g.nodes].map(([id, n]) => [id, [n.x, n.y]]))
}
/** 按自动排布样子画的坐标式图（autoLook）的整幅 { x, y, w, h }：从 0 起，包住全部设备占位，规则同 layout2D 横向——
 *  右、下各留 20（PAD），只有工艺外设备（不在连线里）伸到最下面时下边留 16（layout2D 另起一排的 extra）。
 *  固化后正好等于自动排布图的 w × h（例外：工艺线很短、工艺外设备排出一排比 760 宽时，自动排布图会把超出 w 的裁掉，这里包住）。
 *  不用 view2d.size：后端合并时会把它撑到至少 1400 × 640（twin_store 合并改动层） */
export function frame2D(layout) {
  const v = layout.view2d || {}, P = 20, flow = new Set((layout.links || []).flat())
  const bs = layout.devices.filter((d) => v.nodes?.[d.id] && !v.bars?.[d.id]).map((d) => ({ ...boxH(d), ...turnBox(d, v.nodes[d.id], true), x: +v.nodes[d.id][0], y: +v.nodes[d.id][1], ex: !flow.has(d.id) }))
  // 手画的母管 / 折线也包进来（固化出来的图没有这些，不影响和自动排布图一样）
  for (const q of [...Object.values(v.bars || {}).flat(), ...Object.values(v.pipes || {}).flat()]) if (Array.isArray(q)) bs.push({ x: +q[0], y: +q[1], w: 0, h: 0 })
  for (const m of markBoxes(v)) bs.push({ x: m.x + m.w / 2, y: m.y + m.h / 2, w: m.w, h: m.h })   // 文字、区域框
  if (!bs.length) return { x: 0, y: 0, w: 1400, h: 640 }
  const x = Math.min(0, ...bs.map((b) => b.x - b.w / 2 - P)), y = Math.min(0, ...bs.map((b) => b.y - b.h / 2 - P))
  return { x, y, w: Math.max(...bs.map((b) => b.x + b.w / 2 + P)) - x, h: Math.max(...bs.map((b) => b.y + b.h / 2 + (b.ex ? 16 : P))) - y }
}
/** 总管下面的压降提示：{ text, warnText }。差 ≤ 0.005 或有一端没数 → null（不写）。t：live.summary.treatment_drop（两端实测相减） */
export function dropNote(layout, t, live) {
  if (!t || t.value == null || [t.from, t.to].some((id) => live?.devices?.[id]?.state === 'OFFLINE') || (!t.warn && t.value <= 0.005) || !layout?.devices.some((d) => d.id === t.to)) return null
  const from = layout.devices.find((d) => d.id === t.from)?.name || ''
  return { text: `比${from && tw(from) <= 48 ? from : '储气罐'}低 ${t.value.toFixed(2)}`, warnText: t.warn ? '滤芯可能堵' : '' }
}

/**
 * 管道路径（界面设计 3.5）：只有横竖线段，拐角圆角 r；和 cross 里先画的线段（[[x1,y1],[x2,y2]]，可带第三项拱半径）相交处起一个小拱（跳线）。
 * 返回 SVG path 的 d。
 */
export function pipePath(pts, cross = [], r = 10, hop = 6) {
  const p = pts.filter((q, i) => !i || q[0] !== pts[i - 1][0] || q[1] !== pts[i - 1][1])
  if (p.length < 2) return ''
  const f = (n) => +n.toFixed(2)
  let d = `M${f(p[0][0])},${f(p[0][1])}`
  for (let i = 0; i < p.length - 1; i++) {
    const [a, b] = [p[i], p[i + 1]], len = Math.hypot(b[0] - a[0], b[1] - a[1]), ux = (b[0] - a[0]) / len, uy = (b[1] - a[1]) / len
    const rIn = i ? Math.min(r, len / 2, Math.hypot(a[0] - p[i - 1][0], a[1] - p[i - 1][1]) / 2) : 0
    const rOut = i < p.length - 2 ? Math.min(r, len / 2, Math.hypot(p[i + 2][0] - b[0], p[i + 2][1] - b[1]) / 2) : 0
    // 跳线：和本段正交、交点在两条线段内部（离端点 > 拱半径 + 圆角）
    const hops = []
    for (const [[x1, y1], [x2, y2], hr = hop] of cross) {
      const t = ux ? (x1 - a[0]) / ux : (y1 - a[1]) / uy
      const lo = ux ? Math.min(y1, y2) : Math.min(x1, x2), hi = ux ? Math.max(y1, y2) : Math.max(x1, x2), at = ux ? a[1] : a[0]
      if ((ux ? x1 !== x2 : y1 !== y2) || at <= lo + 1 || at >= hi - 1) continue
      if (t > rIn + hr + 1 && t < len - rOut - hr - 1) hops.push([t, hr])
    }
    hops.sort((m, n) => m[0] - n[0])
    for (const [t, hr] of hops) {
      const s0 = [a[0] + ux * (t - hr), a[1] + uy * (t - hr)], s1 = [a[0] + ux * (t + hr), a[1] + uy * (t + hr)]
      d += `L${f(s0[0])},${f(s0[1])}A${hr},${hr} 0 0 ${ux > 0 || uy < 0 ? 1 : 0} ${f(s1[0])},${f(s1[1])}`
    }
    if (rOut) {
      const c = p[i + 2], l2 = Math.hypot(c[0] - b[0], c[1] - b[1])
      d += `L${f(b[0] - ux * rOut)},${f(b[1] - uy * rOut)}Q${f(b[0])},${f(b[1])} ${f(b[0] + ((c[0] - b[0]) / l2) * rOut)},${f(b[1] + ((c[1] - b[1]) / l2) * rOut)}`
    } else d += `L${f(b[0])},${f(b[1])}`
  }
  return d
}

/** 压力带四个数都在、都是数才画得出来（手写的草稿、旧版本可能缺） */
export const bandFull = (b) => !!b && ['low_mpa', 'load_mpa', 'unload_mpa', 'high_mpa'].every((k) => Number.isFinite(b[k]))
/** 压力条刻度的两头：band.scale 是两个从小到大的数就用它，没写、写坏了按上下限各放宽 0.05 */
export const bandEnds = (b) => (Array.isArray(b.scale) && b.scale.length === 2 && b.scale.every(Number.isFinite) && b.scale[0] < b.scale[1] ? b.scale : [b.low_mpa - 0.05, b.high_mpa + 0.05])
/** 储气罐压力条：value → 0..1（按 band.scale，缺省 [low−0.05, high+0.05]） */
export function bandScale(band) {
  if (!band) return null
  const [lo, hi] = bandEnds(band)
  const f = (p) => (p == null ? null : Math.max(0, Math.min(1, (p - lo) / (hi - lo))))
  return { lo, hi, f }
}

/** 最需要关注的告警设备 id（严重度最高；同级按布局顺序） */
export function worstAlarmDevice(layout, live) {
  let best = null, rank = 0
  for (const d of layout?.devices || []) {
    const a = live?.devices?.[d.id]?.alarm
    const r = a ? SEV_RANK[a.severity] || 0 : 0
    if (r > rank) { rank = r; best = d.id }
  }
  return best
}
