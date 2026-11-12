// 数字孪生：前端纯函数（不依赖 Vue / three），2D 工艺图和 3D 共用。node --test 覆盖（web/tests/twin-state.test.mjs）。
// 状态映射本身在后端（newco/twin.py，带单元测试）；这里只把状态翻译成显示用的 class / 图标 / 文字，并推断管道通断。

/** 状态 → 显示：cls 对应 CSS 颜色变量，icon 是形状（不只靠颜色区分） */
export const STATE_VIEW = {
  LOAD: { cls: 'good', icon: 'dot', label: '运行加载' },
  RUN: { cls: 'good', icon: 'dot', label: '运行' },
  UNLOAD: { cls: 'warn', icon: 'ring', label: '运行卸载' },
  STOP: { cls: 'off', icon: 'square', label: '停机' },
  OFFLINE: { cls: 'off', icon: 'unlink', label: '离线' },
  UNKNOWN: { cls: 'unknown', icon: 'question', label: 'UNKNOWN' },
  FAULT: { cls: 'crit', icon: 'cross', label: '故障' },
  NORMAL: { cls: 'good', icon: 'dot', label: '压力正常' },
  LOW: { cls: 'crit', icon: 'down', label: '低于下限' },
  HIGH: { cls: 'warn', icon: 'up', label: '超上限' },
  MEASURED: { cls: 'info', icon: 'dot', label: '实测' },
  NO_POINT: { cls: 'none', icon: 'none', label: '无测点' },
  NONE: { cls: 'none', icon: 'none', label: '' },
}
export const view = (d) => {
  const v = STATE_VIEW[d?.state] || STATE_VIEW.UNKNOWN
  return { ...v, label: d?.label || v.label }
}

export const KIND = {
  measured: { short: '实测', long: '实测：有测点的读数' },
  estimated: { short: '估算', long: '估算：由实测推算（无流量计）' },
  illustrative: { short: '示意', long: '示意：由状态推断，不是测量' },
}

export const TYPE_NAME = {
  compressor: '空压机', tank: '储气罐', filter: '过滤器', dryer: '冷干机', header: '总管',
  workshop: '用气车间', controller: '联控柜', sensor: '传感器',
}

export const SEV_RANK = { critical: 3, warning: 2, info: 1 }

/** 一台设备上最主要的读数（2D / 3D 标签用） */
export function primaryValue(dev, d) {
  if (!d) return null
  const key = dev.type === 'compressor' ? 'p_kw' : dev.type === 'sensor' ? Object.keys(dev.points || {})[0] : 'p'
  return d.values?.find((v) => v.key === key) || null
}

export function fmtVal(v, dp) {
  if (!v || v.value == null) return '—'
  if (typeof v.value === 'string') return v.value
  const d = dp ?? (v.unit === 'MPa(G)' ? 3 : v.unit === 'kW' ? 1 : v.unit === 'm³/min' ? 2 : 1)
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
  const anyDelivering = layout.devices.some((d) => d.type === 'compressor' && L[d.id]?.delivering)
  const pressurized = layout.devices.some((d) => (d.type === 'tank' || d.type === 'header') &&
    L[d.id]?.values?.some((v) => v.key === 'p' && v.quality === 'GOOD' && v.value > 0.15))
  const main = anyDelivering || pressurized
  for (const [a, b] of layout.links) out.set(`${a}>${b}`, types[a] === 'compressor' ? !!L[a]?.delivering : main)
  return out
}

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
const SIZE = {
  h: { compressor: [150, 124], tank: [150, 270], filter: [60, 70], dryer: [90, 70], header: [150, 70], workshop: [96, 70], sensor: [130, 56], controller: [110, 44] },
  v: { compressor: [150, 96], tank: [150, 236], filter: [62, 190], dryer: [64, 190], header: [70, 190], workshop: [56, 190], sensor: [64, 330], controller: [64, 330] },
}
const PORT = {
  h: { compressor: [-30, 30], tank: [-22, 22], filter: [-20, 20], dryer: [-35, 35], header: [-62, 62], workshop: [-40, -40] },
  v: { compressor: [-75, 46], tank: [-62, 62], filter: [-20, 20], dryer: [-24, 24], header: [-22, 22], workshop: [-14, -14] },
}
export const port = (type, orient) => (PORT[orient][type] || [-20, 20])

/**
 * 2D 自动布局。orient = 'h'（横向，桌面）| 'v'（纵向，手机）。
 * 返回 { w, h, nodes: Map(id → {x, y, w, h, depth?, extra?}), links: [{a, b, d}], extras: [id], orient }
 * 深度（工艺顺序）→ 沿工艺方向排列；同一深度多台（并联空压机）横向排开。工艺外设备（联控柜、传感器）另起一排。
 */
export function layout2D(layout, orient = 'h') {
  const S = SIZE[orient]
  const sz = (d) => S[d.type] || [80, 60]
  const dmap = depths(layout)
  const cols = []
  for (const d of layout.devices) if (dmap.has(d.id)) (cols[dmap.get(d.id)] ||= []).push(d)
  const GAP = orient === 'h' ? 30 : 22
  const PAD = orient === 'h' ? 36 : 14
  const along = cols.map((c) => Math.max(...c.map((d) => sz(d)[0])))
  const across = cols.map((c) => c.reduce((s, d) => s + sz(d)[1], 0))
  const span = Math.max(...across, 120)
  const nodes = new Map()
  let pos = PAD
  cols.forEach((c, k) => {
    let off = PAD + (span - across[k]) / 2
    for (const d of c) {
      const [a, b] = sz(d)
      const ca = pos + along[k] / 2, cb = off + b / 2
      nodes.set(d.id, orient === 'h' ? { x: ca, y: cb, w: a, h: b, depth: k } : { x: cb, y: ca, w: b, h: a, depth: k })
      off += b
    }
    pos += along[k] + GAP
  })
  const lenAlong = pos - GAP + PAD
  const lenAcross = span + PAD * 2
  const extras = layout.devices.filter((d) => !dmap.has(d.id)).map((d) => d.id)
  let extra = 0
  if (orient === 'h') {
    let p = PAD
    for (const id of extras) {
      const [a, b] = sz(layout.devices.find((x) => x.id === id))
      nodes.set(id, { x: p + a / 2, y: lenAcross + b / 2, w: a, h: b, extra: true })
      p += a + GAP
      extra = Math.max(extra, b + 16)
    }
  } else {
    for (const id of extras) {
      const [a] = sz(layout.devices.find((x) => x.id === id))
      nodes.set(id, { x: lenAcross / 2, y: lenAlong + extra + a / 2, w: lenAcross - PAD * 2, h: a, extra: true })
      extra += a + 8
    }
  }
  const types = Object.fromEntries(layout.devices.map((d) => [d.id, d.type]))
  const links = layout.links.map(([a, b]) => ({ a, b, d: route(nodes.get(a), nodes.get(b), orient, types[a], types[b]) }))
  return orient === 'h'
    ? { w: lenAlong, h: lenAcross + extra, nodes, links, extras, orient }
    : { w: lenAcross, h: lenAlong + extra, nodes, links, extras, orient }
}

function route(A, B, orient, ta, tb) {
  if (!A || !B) return ''
  const o1 = port(ta, orient)[1], i2 = port(tb, orient)[0]
  if (orient === 'h') {
    const x1 = A.x + o1, x2 = B.x + i2
    if (Math.abs(A.y - B.y) < 1) return `M${x1},${A.y} H${x2}`
    const mx = (A.x + A.w / 2 + B.x - B.w / 2) / 2
    return `M${x1},${A.y} H${mx} V${B.y} H${x2}`
  }
  const y1 = A.y + o1, y2 = B.y + i2
  if (Math.abs(A.x - B.x) < 1) return `M${A.x},${y1} V${y2}`
  const my = (A.y + A.h / 2 + B.y - B.h / 2) / 2
  return `M${A.x},${y1} V${my} H${B.x} V${y2}`
}

/** 储气罐压力条：value → 0..1（按 band.scale，缺省 [low−0.05, high+0.05]） */
export function bandScale(band) {
  if (!band) return null
  const [lo, hi] = band.scale || [band.low_mpa - 0.05, band.high_mpa + 0.05]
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
