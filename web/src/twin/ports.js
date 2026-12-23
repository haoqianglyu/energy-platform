// 接口位置表（编辑器设计 §4.6「接口位置表」，F2）：每个模板的每个接口在 2D 图元上的位置和朝向。画管道（接口圈、吸附）、
// 手画管道的图（pipes_mode = manual）的自动走线（routes2D）都靠它。和 config/twin/templates.yaml 的 ports 一一对应：
// web/tests/twin-ports.vitest.js 拿后端生成的 tests/fixtures/twin_template_ports.json 核对，模板加了接口而这里没有 → 测试失败。
//
// 每个接口：side = in（管道从这里进）/ out（从这里出）；x = 相对设备中心的横向偏移（不写 = 按类型：空压站画好的图元用渲染器原来的
// 进 / 出偏移 state.port()，其余贴着占位的左右边），dy = 纵向偏移（不写 = 0）。只有左右两侧，接口朝向就是 side（进口朝左、出口朝右）。
// 空压站这几类（储气罐 in1–in8、总管 b–b4、分气块 out1–out4）同一侧的口和看板一样共用一个接入点（看板一直是这么画的：
// 三台空压机的管道汇到罐的同一个进口点），编辑器里显示成一个圈，接到这个圈上 = 接到这一侧第一个空着的口。
// 这样空压站现有的图一个像素不变；冷站这类（冷机、分集水器）不同的口有不同的纵向位置。
// 只在 3D 里出现的部件（type: part，压力变送器的取压口等）不进 2D，不在表里。
import { port as typePort, boxH, nodeBox, isCard, DRAWN_TYPES, autoLook, pipes2D, routePts, rotOf, canTurn, turnOf, turnBox } from './state.js'

const I = { side: 'in' }, O = { side: 'out' }
const n = (k, s, from = 1) => Object.fromEntries(Array.from({ length: k }, (_, i) => [`${s}${i + from}`, s.startsWith('in') ? I : O]))

/** 模板 → { 接口: { side, x?, dy?, label? } }。键的顺序 = 模板 ports 的顺序（接口按这个顺序挑「第一个空的」） */
export const PORTS = {
  'compressor.screw': { out: O },
  'compressor.oilfree': { out: O },
  'tank.vertical': { ...n(8, 'in'), out: O },
  'tank.integrated': { in: I, out: O },
  'dryer.refrigerated': { in: I, out: O },
  'dryer.adsorption': { in: I, out: O },
  'pipe.split': { a: { side: 'in', x: 0, label: '进口' }, b: { side: 'out', x: 0, label: '出口' }, branch: { side: 'out', x: 0, label: '支路出口' } },   // 管接头：几个口都在圆点中心，管子画到一起
  'pipe.merge': { a: { side: 'in', x: 0, label: '进口' }, b: { side: 'out', x: 0, label: '出口' }, branch: { side: 'in', x: 0, label: '支路进口' } },
  'filter.line': { in: I, out: O },
  'regulator.frl': { in: I, out: O },
  'header.air': { a: { side: 'in', label: '进口' }, b: { side: 'out', label: '出口' }, b2: { side: 'out', label: '出口 2' }, b3: { side: 'out', label: '出口 3' }, b4: { side: 'out', label: '出口 4' } },
  'manifold.block': { in: I, ...n(4, 'out') },
  'zone.workshop': { a: { side: 'in', label: '进口' } },
  'valve.vent': { a: { side: 'in', label: '进口' }, b: { side: 'out', x: 24, label: '排气口' } },   // 球阀在左、消音器在右
  // 冷站：冷凝器（冷却水）在上、蒸发器（冷冻水）在下
  'chiller.screw': { evapIn: { side: 'in', dy: 24, label: '冷冻水进' }, evapOut: { side: 'out', dy: 24, label: '冷冻水出' },
    condIn: { side: 'in', dy: -24, label: '冷却水进' }, condOut: { side: 'out', dy: -24, label: '冷却水出' } },
  'pump.vsd': { suction: { side: 'in', label: '吸入口' }, discharge: { side: 'out', label: '排出口' } },
  'tower.crossflow': { in: I, out: O },
  'header.water': { in1: { side: 'in', dy: -20 }, in2: { side: 'in', dy: 20 }, in3: { side: 'in', dy: -38 }, in4: { side: 'in', dy: 38 },   // 3、4 排在 1、2 外侧：原来两进两出的位置不动
    out1: { side: 'out', dy: -20 }, out2: { side: 'out', dy: 20 }, out3: { side: 'out', dy: -38 }, out4: { side: 'out', dy: 38 }, bp: { side: 'out', dy: 0, label: '旁通口' } },
  'zone.ahu': { in: I, out: O },
  'flowmeter.emf': { a: { side: 'in', label: 'A 口' }, b: { side: 'out', label: 'B 口' } },
}

/** 设备没带模板（旧布局、看板模拟数据只给了类型）时按类型取默认模板（同 twin_auto 给这类设备的模板） */
export const TYPE_TPL = { compressor: 'compressor.screw', tank: 'tank.vertical', dryer: 'dryer.refrigerated', filter: 'filter.line', regulator: 'regulator.frl',
  header: 'header.air', workshop: 'zone.workshop', vent: 'valve.vent', chiller: 'chiller.screw', pump: 'pump.vsd', tower: 'tower.crossflow',
  water_header: 'header.water', zone: 'zone.ahu' }
export const tplOf = (dev) => dev?.template || TYPE_TPL[dev?.type] || null
const specs = (dev) => PORTS[tplOf(dev)] || {}
/** 模板的全部接口（模板顺序） */
export const templatePorts = (dev) => Object.keys(specs(dev))
/** 这台有没有这个接口。只在 3D 里画的部件（压力变送器的取压口…）不在表里，接在它上面的管道都算接得上（手画图里有，服务端按模板判） */
export const hasPort = (dev, p) => templatePorts(dev).includes(p) || (dev?.type === 'part' && !!p)
export const portSide = (dev, p) => specs(dev)[p]?.side || null

const NAME = { in: '进口', out: '出口' }
/** 接口的中文名：「进口」「出口 2」「冷冻水进」 */
export function portLabel(dev, p) {
  const s = specs(dev)[p]
  if (s?.label) return s.label
  const m = /^(in|out)(\d+)$/.exec(p)
  if (m) return `${NAME[m[1]]} ${m[2]}`
  return NAME[p] || `接口 ${p}`
}

/** 设备在坐标式图上的占位 { w, h }（同 TwinSchematic2D：autoLook 按自动排布的占位，否则按坐标式规格） */
const CARD_SIZE = { chiller: [196, 106], tower: [176, 96], zone: [150, 140], panel: [220, 104], sensor: [220, 86] }
const airDrawn = (dev) => DRAWN_TYPES.has(dev.type) && dev.type !== 'sensor' && !isCard(dev)
/*  at：这台的坐标 [x, y, 朝向]，转过的多带 rot，竖着时占位跟着换 */
export function box2D(dev, look, at) {
  const rot = turnOf(dev, at, look), b = size2D(dev, look)
  return rot ? { ...b, ...turnBox(dev, at, look), rot } : b
}
function size2D(dev, look) {
  if (look) return boxH(dev)
  const kind = airDrawn(dev) ? undefined : dev.type === 'pump' ? 'pump' : dev.template === 'flowmeter.emf' ? 'fm' : undefined
  const [w, h] = airDrawn(dev) ? nodeBox(dev.type) : kind === 'pump' ? [60, 60] : kind === 'fm' ? [44, 44] : CARD_SIZE[dev.type] || [200, 90]
  return { w, h, kind }
}

const HAS_TYPE_PORT = new Set(['compressor', 'tank', 'filter', 'dryer', 'header', 'workshop', 'regulator', 'vent'])
export { rotOf }
const turn = ([x, y], r) => (r === 90 ? [-y, x] : r === 180 ? [-x, -y] : r === 270 ? [y, -x] : [x, y]).map((v) => v + 0)
/** 接口朝外的方向 [±1, 0] / [0, ±1]（转过 rot 以后的） */
export const portDir = (dev, p, rot = 0) => { const s = portSide(dev, p); return s && turn([s === 'in' ? -1 : 1, 0], rot) }
/** 接口相对设备中心的偏移 [dx, dy]（box：设备在图上的占位，不在表里的接口按 side 贴边；box.rot：朝向，接口跟着图元转）。不认识的接口 → null */
export function portOffset(dev, p, box) {
  const s = specs(dev)[p]
  if (!s) return null
  const i = s.side === 'in' ? 0 : 1
  const rot = box?.rot || 0
  // 竖着：空压站图元用手机竖排的那套画法（nodes/*.vue 的 o = 'v'），接口也用那一套；放气阀的排气口在阀往下 24 + 24
  if (rot % 180 && HAS_TYPE_PORT.has(dev.type)) { const y = s.x != null ? s.x + 24 : typePort(dev.type, 'v')[i]; return [0, rot === 90 ? y : -y] }
  const dx = s.x ?? (HAS_TYPE_PORT.has(dev.type) ? typePort(dev.type, 'h')[i] : (i ? 1 : -1) * (box?.w ?? 40) / 2)
  return turn([dx, s.dy ?? 0], rot)
}

/** 一台设备的接入点（同一位置的几个口合成一个）：[{ x, y, side, ports: [口…], label }]，x / y 是图上的坐标。
 *  allowed：这台能用的口（资产收窄过的接口；不给 = 模板全部）。label：一个口写它自己的名字，几个口共用写「进口」「出口」 */
export function anchorsOf(dev, at, box, allowed) {
  const out = new Map()
  for (const p of templatePorts(dev)) {
    if (allowed && !allowed.includes(p)) continue
    const o = portOffset(dev, p, box)
    if (!o) continue
    const k = `${o[0]},${o[1]}`
    if (!out.has(k)) out.set(k, { x: at[0] + o[0], y: at[1] + o[1], side: portSide(dev, p), ports: [] })
    out.get(k).ports.push(p)
  }
  return [...out.values()].map((a) => ({ ...a, label: a.ports.length === 1 ? portLabel(dev, a.ports[0]) : NAME[a.side] }))
}

/** 一进一出的图元（过滤器、冷干机、球阀…）：能串进一根管道。返回 { in, out } 两个口名，不是 → null */
export function inlinePorts(dev) {
  const ps = templatePorts(dev), ins = ps.filter((p) => portSide(dev, p) === 'in'), outs = ps.filter((p) => portSide(dev, p) === 'out')
  return ins.length === 1 && outs.length === 1 ? { in: ins[0], out: outs[0] } : null
}

const STUB = 16   // 转过的接口外面至少留这么长一截直管
/** 有一头转过朝向的自动走线：两头各按接口朝向直着出一小段，再用最少的弯接上；不倒着插回接口，尽量不穿过设备，一样好取短的。
 *  P / Q：接口的位置，dp / dq：接口朝外的方向，obs：设备占位（含两头自己） */
export function turnRoute(P, dp, Q, dq, all = []) {
  // 只看两头附近的设备：候选线按它们的边取，全算的话几十台的图拖起来会卡
  const M = 160, [l, r, t, u] = [Math.min(P[0], Q[0]) - M, Math.max(P[0], Q[0]) + M, Math.min(P[1], Q[1]) - M, Math.max(P[1], Q[1]) + M]
  const obs = all.filter((o) => o.x + o.w / 2 > l && o.x - o.w / 2 < r && o.y + o.h / 2 > t && o.y - o.h / 2 < u)
  const out = (p, d) => [p[0] + d[0] * STUB, p[1] + d[1] * STUB], a = out(P, dp), b = out(Q, dq)
  const xs = [(a[0] + b[0]) / 2], ys = [(a[1] + b[1]) / 2]
  for (const o of obs) { xs.push(o.x - o.w / 2 - STUB, o.x + o.w / 2 + STUB); ys.push(o.y - o.h / 2 - STUB, o.y + o.h / 2 + STUB) }
  const cand = [[], ...xs.map((x) => [[x, a[1]], [x, b[1]]]), ...ys.map((y) => [[a[0], y], [b[0], y]]), [[b[0], a[1]]], [[a[0], b[1]]]]   // 一样好的取前面的：在正中间拐
  let best = null
  for (const mid of cand) {
    const pts = [P, a, ...mid, b, Q].map(([x, y]) => [Math.round(x), Math.round(y)]).filter((q, i, l) => !i || q[0] !== l[i - 1][0] || q[1] !== l[i - 1][1])
    let bad = 0, back = false, len = 0
    for (let i = 1; i < pts.length; i++) {
      const [p, q] = [pts[i - 1], pts[i]], v = [Math.sign(q[0] - p[0]), Math.sign(q[1] - p[1])]
      if (v[0] && v[1]) back = true   // 斜的
      const w = i > 1 && [Math.sign(p[0] - pts[i - 2][0]), Math.sign(p[1] - pts[i - 2][1])]
      if (w && w[0] === -v[0] && w[1] === -v[1]) back = true   // 折回去
      len += Math.abs(q[0] - p[0]) + Math.abs(q[1] - p[1])
      const [x1, x2] = [Math.min(p[0], q[0]), Math.max(p[0], q[0])], [y1, y2] = [Math.min(p[1], q[1]), Math.max(p[1], q[1])]
      if (i > 1 && i < pts.length - 1) bad += obs.filter((o) => x2 > o.x - o.w / 2 + 1 && x1 < o.x + o.w / 2 - 1 && y2 > o.y - o.h / 2 + 1 && y1 < o.y + o.h / 2 - 1).length
    }
    if (back) continue
    const line = pts.filter((q, i, l) => !i || i === l.length - 1 || !((l[i - 1][0] === q[0] && q[0] === l[i + 1][0]) || (l[i - 1][1] === q[1] && q[1] === l[i + 1][1])))
    const cost = bad * 1e6 + line.length * 1e3 + len
    if (!best || cost < best.cost) best = { cost, line }
  }
  return best?.line || null
}

/** 能转的图元（泵、流量计、过滤器…）接长母管：从接口朝着它的方向出来，落到母管上最近的地方（其余设备从朝着母管的那条边出来，见 barRoute）。
 *  返回设备 → 母管的折线；接口正好和母管齐平 → null */
export function barTurn(bar, box, dev, port) {
  const o = portOffset(dev, port, box), d = portDir(dev, port, box.rot || 0)
  if (!o || !d) return null
  const [p, q] = bar, k = p[1] === q[1] ? 0 : 1, c = p[1 - k], P = [box.x + o[0], box.y + o[1]], side = Math.sign(P[1 - k] - c)   // k：母管走向的轴
  if (!side) return null
  const on = Math.max(Math.min(p[k], q[k]), Math.min(Math.max(p[k], q[k]), P[k] + d[k] * STUB)), Q = k ? [c, on] : [on, c], dq = k ? [side, 0] : [0, side]
  if (on === P[k] && d[1 - k] === -side) return [P, Q].map((r) => r.map(Math.round))   // 正对着母管：直连
  return turnRoute(P, d, Q, dq, [box])
}

/** 一头或两头接在长母管（view2d.bars）上的自动走线（只用于 pipes_mode = manual）：从设备朝着母管的那条边出来，落到母管上最近的地方；
 *  设备够不着母管的范围时中间折一下。A / B：{ bar } 或设备占位。两根母管：在共同的范围中间直连，没有共同范围就折一下 */
export function barRoute(A, B) {
  if (!A || !B) return null
  if (!A.bar) return barRoute(B, A)?.reverse() || null
  const [p, q] = A.bar, k = p[1] === q[1] ? 0 : 1, lo = Math.min(p[k], q[k]), hi = Math.max(p[k], q[k]), c = p[1 - k]   // k：母管走向的轴，c：它在另一轴上的位置
  let at, to
  if (B.bar) {
    const [r, s] = B.bar
    if ((r[1] === s[1] ? 0 : 1) !== k) return null   // 一横一竖两根母管：没有合适的画法，不猜
    const l = Math.max(lo, Math.min(r[k], s[k])), h = Math.min(hi, Math.max(r[k], s[k]))
    at = l <= h ? (l + h) / 2 : r[k] > hi ? Math.min(r[k], s[k]) : Math.max(r[k], s[k]); to = r[1 - k]
  } else {
    at = k ? B.y : B.x
    const m = k ? B.x : B.y, half = (k ? B.w : B.h) / 2
    to = m + Math.sign(c - m || 1) * half
  }
  const on = Math.max(lo, Math.min(hi, at)), mid = (c + to) / 2, P = (along, across) => (k ? [across, along] : [along, across]).map(Math.round)
  if (c === to) return on === at ? null : [P(on, c), P(at, c)]   // 设备的边正好和母管齐平：够得着时没有线可画，够不着就直直接过去
  return on === at ? [P(on, c), P(on, to)] : [P(on, c), P(on, mid), P(at, mid), P(at, to)]
}

/** 空压站图里的旁通：从两头之间的设备下面绕过去（没有设备挡着也绕，免得和主管画成一条线） */
function under(A, B, oa, ob, boxes) {
  const p = [A.x + (oa?.[0] ?? A.w / 2), A.y + (oa?.[1] ?? 0)], q = [B.x + (ob?.[0] ?? -B.w / 2), B.y + (ob?.[1] ?? 0)], [l, r] = [Math.min(p[0], q[0]), Math.max(p[0], q[0])]
  const y = Math.max(p[1] + 60, q[1] + 60, ...[...boxes.values()].filter((o) => o !== A && o !== B && o.x > l && o.x < r && Math.abs(o.y - p[1]) < 400).map((o) => o.y + o.h / 2 + 16))
  return [p, [p[0], y], [q[0], y], q].map((k) => k.map(Math.round))
}

/**
 * 坐标式图要画的每根管道的折线（TwinSchematic2D 画、编辑器点选 / 串进管道判断用同一份）：[{ p, pts }]。
 * 有折线（view2d.pipes）照折线；没有的自动走线（routePts）。管道是手画的图（topology.pipes_mode = manual）按接口走：
 * 接口位置来自本表，从一台的进口画到另一台的出口（流向对调过的）时按正常方向走线再倒过来，路线不变、只是流向反了；
 * 其余的图照看板原来的走法（两端类型的进 / 出偏移，不看接口），现有的图不变（twin-routes-golden 钉住）。
 * 同一对设备之间没有折线的多根管道只画一根（自动走线会重合，同自动排布图的 links）；手画的图按接口走、不一定重合，每根都画。
 */
export function routes2D(layout, avoid = []) {
  const V = layout.view2d || {}, look = autoLook(layout)
  const devs = new Map(layout.devices.map((d) => [d.id, d]))
  const boxes = new Map(layout.devices.filter((d) => V.nodes?.[d.id] && !V.bars?.[d.id]).map((d) => [d.id, { x: V.nodes[d.id][0], y: V.nodes[d.id][1], ...box2D(d, look, V.nodes[d.id]) }]))
  const obs = [...boxes.values(), ...avoid], seen = new Set(), out = []
  // 按接口走线（接口位置表的位置、从进口画到出口的管道倒过来走、上下错开时的 L / Z）只用于管道是在编辑器里手画的图（topology.pipes_mode = manual）；
  // 别的图（站点文件、自动底图、没动过管道的改动层）照看板原来的走法：按两端类型的进 / 出偏移（state.port），看板现有的图一个点都不变
  const byPort = layout.topology?.pipes_mode === 'manual'
  for (const p of pipes2D(layout)) {
    const ab = `${p.a[0]}>${p.b[0]}`
    if (!byPort && !V.pipes?.[p.id] && seen.has(ab)) continue
    let pts = V.pipes?.[p.id]
    if (!pts) {
      seen.add(ab)
      const A = boxes.get(p.a[0]), B = boxes.get(p.b[0]), da = devs.get(p.a[0]), db = devs.get(p.b[0])
      if (byPort && (V.bars?.[p.a[0]] || V.bars?.[p.b[0]])) {
        const end = (id, box) => (V.bars?.[id] ? { bar: V.bars[id] } : box)
        // 一头是写了朝向的图元（转回 0 的也算）：从它的接口走。没写过朝向的照旧从朝着母管的那条边走
        const ba = V.bars[p.a[0]], bb = V.bars[p.b[0]], faced = (d) => canTurn(d, look) && V.nodes[d.id]?.[2] != null
        if (bb && !ba && A && faced(da)) pts = barTurn(bb, A, da, p.a[1])
        else if (ba && !bb && B && faced(db)) pts = barTurn(ba, B, db, p.b[1])?.reverse()
        pts ||= barRoute(end(p.a[0], A), end(p.b[0], B)); if (pts) out.push({ p, pts }); continue
      }
      const ra = A?.rot || 0, rb = B?.rot || 0
      const oa = p.a[1] != null && A ? portOffset(da, p.a[1], A) : null, ob = p.b[1] != null && B ? portOffset(db, p.b[1], B) : null
      if ((ra || rb) && oa && ob) {   // 有一头转过：不管管道归谁管都按接口走，不然线接在图元的旁边
        pts = turnRoute([A.x + oa[0], A.y + oa[1]], portDir(da, p.a[1], ra), [B.x + ob[0], B.y + ob[1]], portDir(db, p.b[1], rb), obs)
        if (pts) { out.push({ p, pts }); continue }
      }
      if (p.bypass && look && A && B) { out.push({ p, pts: under(A, B, oa, ob, boxes) }); continue }
      if (!byPort) { pts = routePts(A, B, 'h', da?.type, db?.type, obs); if (pts) out.push({ p, pts }); continue }
      if (portSide(da, p.a[1]) === 'in' && portSide(db, p.b[1]) === 'out') pts = routePts(B, A, 'h', db.type, da.type, obs, { o: ob, i: oa })?.reverse()
      else pts = routePts(A, B, 'h', da?.type, db?.type, obs, (oa || ob) && { o: oa, i: ob })
    }
    if (pts) out.push({ p, pts })
  }
  return out
}

/** 串进管道时图元放哪（F2）：at 是松手的位置。落在横段上 → 上下对齐到那一段（进出口正好在线上，直着串进去）；
 *  落在竖段上 → 左右挪到「进口不在上游出口左边、出口不在下游进口右边」，两半各是一个弯的 L；左右放不下就让出口对着下游、
 *  和上游之间上下留缝（上游那半从缝里横过去）。
 *  找不到这根管 / 不是一进一出 → 原样返回 */
export function insertSpot(layout, pipeId, dev, at) {
  const r = routes2D(layout).find((x) => x.p.id === pipeId), inl = inlinePorts(dev)
  if (!r || !inl || r.pts.length < 2) return at
  const box = box2D(dev, autoLook(layout)), oi = portOffset(dev, inl.in, box), oo = portOffset(dev, inl.out, box)
  let best = null
  for (let i = 1; i < r.pts.length; i++) {
    const [p, q] = [r.pts[i - 1], r.pts[i]], t = Math.max(0, Math.min(1, ((at[0] - p[0]) * (q[0] - p[0]) + (at[1] - p[1]) * (q[1] - p[1])) / ((q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 || 1)))
    const d = Math.hypot(p[0] + t * (q[0] - p[0]) - at[0], p[1] + t * (q[1] - p[1]) - at[1])
    if (!best || d < best.d) best = { d, p, q }
  }
  const { p, q } = best, [x1] = r.pts[0], [x2] = r.pts[r.pts.length - 1]
  if (p[1] === q[1]) return [Math.round(at[0]), Math.round(p[1] - oi[1])]
  if (p[0] !== q[0] || x1 > x2) return at
  const lo = x1 - oi[0], hi = x2 - oo[0], mid = p[0] - (oi[0] + oo[0]) / 2
  // 上下：夹在两台中间、上下都留出缝（放得下的话），两半才能从缝里走
  const N = layout.view2d?.nodes || {}, look = autoLook(layout), ext = (id) => { const d = layout.devices.find((x) => x.id === id); return d && N[id] && [N[id][1], box2D(d, look).h / 2] }
  const ea = ext(r.p.a[0]), eb = ext(r.p.b[0]), G = 8
  let y = at[1]
  const t = ea && eb && ea[0] < eb[0] ? ea[0] + ea[1] + box.h / 2 + G : null, b = t != null ? eb[0] - eb[1] - box.h / 2 - G : null
  if (lo <= hi) { if (t != null && t <= b) y = Math.max(t, Math.min(b, y)); return [Math.round(Math.max(lo, Math.min(hi, mid))), Math.round(y)] }
  // 左右放不下：出口对着下游（下游那半是 L），往下挪到和上游之间有缝（上游那半从缝里横过去）
  return [Math.round(hi), Math.round(t != null ? Math.max(t, y) : y)]
}
