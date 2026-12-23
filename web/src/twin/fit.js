// 自动排布图的横图：按容器宽度排（看板电脑版、平板、展示模式）。没有手工坐标的图才用；手工摆过的图照坐标画（TwinSchematic2D）。
// 规则（规划 T2 + Fable 12-23 补定）：图不缩放，1 个单位 = 屏幕 1 像素；一行放得下就一行，多余的宽度均分给管段（每段最长 96）；
// 放不下折到下一行，从左往右接着画，断点依次挑：干罐后、并联汇流后、湿罐后，取放得下的最靠后一处，都没有就在任意一处单根管断开；不断在并联组中间。
// 编辑器固化坐标（freeze2D）仍用 state.js 的 layout2D：手工图的占位尺寸不变。
import { depths, boxH, tw, isCard, pipePath, only3d, port } from './state.js'

const PAD = 16, TOP = 10, TITLE = 26, LANE = 48   // 四周留白；分区小标题那一行；两行之间的走管带
const SEG = 28, SEG_JOIN = 40, SEG_MAX = 96       // 管段（接口到接口）最短；汇流 / 分叉处；最长
const TAIL = 24, LEAD = 12                        // 折行：第一行末端往右伸多少再往下；第二行的管从左边距往里多少进来
const DETOUR = 16                                 // 绕过中间设备的管（旁通等）离设备多远

// 紧凑占位：w 宽；up / dn 从管道轴线往上 / 往下；i / o 进、出口离中心多远
const UNIT = {
  compressor: { w: 168, up: 38, dn: 38, i: -84, o: 84 },
  dryer: { w: 132, up: 38, dn: 38, i: -66, o: 66 },
  workshop: { w: 132, up: 38, dn: 38, i: -66, o: 66 },
  tank: { w: 72, up: 70, dn: 126, i: -24, o: 24 },
  filter: { w: 64, up: 22, dn: 58, i: -18, o: 18 },
  header: { w: 120, up: 54, dn: 48, i: -36, o: 36 },
  controller: { w: 178, up: 30, dn: 48, i: 0, o: 0 },
}
const clamp = (v, a, b) => Math.min(b, Math.max(a, v))
/** 一台设备的占位。c：用紧凑画法（nodes/*.vue 看 n.c）；没有紧凑画法的类型按原来的占位 */
export function unitOfDev(d) {
  const u = !isCard(d) && UNIT[d.type]
  if (!u) { const b = boxH(d), [i, o] = isCard(d) ? [-b.w / 2 + 6, b.w / 2 - 6] : port(d.type, 'h'); return { w: b.w, up: b.h / 2, dn: b.h / 2, i, o, ...(b.wrap && { wrap: b.wrap }) } }
  const name = Math.ceil(tw(d.name || '', 13)) + 6
  const w = d.type === 'tank' ? clamp(name, d.has_points ? 92 : u.w, 120) : d.type === 'filter' ? clamp(name, u.w, 100) : d.type === 'header' ? clamp(name, u.w, 150) : u.w
  return { ...u, w, c: true }
}
const zoneOf = (d) => (d.type === 'compressor' ? 'src' : ['header', 'workshop', 'vent'].includes(d.type) ? 'out' : 'post')

/** 排布。返回 { w, h, nodes: Map(id → { x, y, w, h, up, dn, c, depth, row }), links: [{ a, b, d, pts, bypass? }], titles: [{ zone, x, y, room }], lines: 行数 }。
 *  width：容器内容宽（图就是这么宽）；放不下最窄的一列时图比容器宽（不会发生在 ≥ 320 的容器里） */
export function layoutFit(input, width) {
  const layout = only3d(input), byId = new Map(layout.devices.map((d) => [d.id, d]))
  const dm = depths(layout), raw = []
  for (const d of layout.devices) if (dm.has(d.id)) (raw[dm.get(d.id)] ||= []).push(d)
  const cols = raw.filter(Boolean).map((devs) => {
    const u = devs.map((d) => ({ id: d.id, d, ...unitOfDev(d) })), many = u.length > 1
    let y = 0
    for (const e of u) { const gap = many && !['compressor', 'workshop'].includes(e.d.type) ? 10 : 0; e.y = y + e.up + gap; y = e.y + e.dn + gap }
    const mid = many ? (u[0].y + u.at(-1).y) / 2 : u[0].y
    for (const e of u) e.y -= mid
    return { u, many, w: Math.max(...u.map((e) => e.w)), i: Math.min(...u.map((e) => e.i)), o: Math.max(...u.map((e) => e.o)), type: devs[0].type }
  })
  const N = cols.length, colOf = new Map(cols.flatMap((c, k) => c.u.map((e) => [e.id, k])))
  const firstTank = cols.findIndex((c) => c.type === 'tank')
  // 相邻两列占位框之间最少留多少：接口到接口不短于 SEG（有一边是并联的不短于 SEG_JOIN）
  const segMin = (k) => (cols[k].many || cols[k + 1].many ? SEG_JOIN : SEG)
  const slack = (k) => cols[k].w / 2 - cols[k].o + cols[k + 1].w / 2 + cols[k + 1].i   // 接口缩在占位框里面的那两截
  const gapMin = (k) => Math.max(cols[k].many || cols[k + 1].many ? 16 : 4, segMin(k) - slack(k)), gapMax = (k) => Math.max(gapMin(k), SEG_MAX - slack(k))
  const lead = (a) => (a ? LEAD + SEG : 0)
  const need = (a, b) => { let s = PAD * 2 + lead(a) + (b < N - 1 ? TAIL : 0); for (let k = a; k <= b; k++) s += cols[k].w + (k < b ? gapMin(k) : 0); return s }

  // ---- 分行 ----
  const W = Math.max(320, Math.floor(width)), rows = []
  for (let a = 0; a < N;) {
    let b = N - 1
    if (need(a, b) > W) {
      const fits = []; for (let k = a; k < N - 1; k++) if (need(a, k) <= W) fits.push(k)
      const single = fits.filter((k) => !cols[k + 1].many)
      const merge = (k) => cols[k].many && cols[k].type !== 'compressor'
      const good = single.filter((k) => (cols[k].type === 'tank' && k > 0) || merge(k) || (k === firstTank))
      b = good.at(-1) ?? single.at(-1) ?? fits.at(-1) ?? a
    }
    rows.push({ a, b }); a = b + 1
  }
  // 跨过中间设备的管（旁通、跳过一段的连线）：从中间设备下面绕过去，一根一条道
  const pairs = [...(layout.links || []).map(([a, b]) => ({ a, b })), ...(layout.topology?.pipes || []).filter((p) => p.bypass).map((p) => ({ a: p.a[0], b: p.b[0], bypass: true, id: p.id }))]
    .filter((l) => colOf.has(l.a) && colOf.has(l.b) && l.a !== l.b)
  const seen = new Set(), links = pairs.filter((l) => { const k = `${l.a}>${l.b}${l.bypass ? '~' : ''}`; return !seen.has(k) && seen.add(k) })
  const rowOf = (k) => rows.findIndex((r) => k >= r.a && k <= r.b), ent = (id) => cols[colOf.get(id)].u.find((e) => e.id === id)
  for (const l of links) {
    const ka = colOf.get(l.a), kb = colOf.get(l.b), ra = rowOf(ka)
    if (ra !== rowOf(kb)) continue
    const ya = ent(l.a).y, yb = ent(l.b).y, lo = Math.min(ya, yb), hi = Math.max(ya, yb)
    const between = cols.slice(Math.min(ka, kb) + 1, Math.max(ka, kb)).flatMap((c) => c.u)
    if (l.bypass || kb <= ka || between.some((e) => e.y + e.dn > lo - 4 && e.y - e.up < hi + 4)) { const r = rows[ra]; l.lane = (r.lanes = (r.lanes || 0) + 1) }
  }

  // ---- 坐标 ----
  const nodes = new Map(), titles = []
  let y = TOP
  rows.forEach((r, ri) => {
    const cs = cols.slice(r.a, r.b + 1), up = Math.max(...cs.flatMap((c) => c.u.map((e) => e.up - e.y))), dn = Math.max(...cs.flatMap((c) => c.u.map((e) => e.y + e.dn)))
    // 多余的宽度均分给管段，每段到上限为止；还有多的：只有一行时整图居中，折行的靠左
    const gaps = []; for (let k = r.a; k < r.b; k++) gaps.push(gapMin(k))
    let extra = W - need(r.a, r.b)
    for (let left = gaps.length; extra > 0.5 && left > 0;) {
      const open = gaps.map((g, i) => i).filter((i) => gaps[i] < gapMax(r.a + i) - 0.01); left = open.length
      if (!left) break
      const each = extra / left
      for (const i of open) { const add = Math.min(each, gapMax(r.a + i) - gaps[i]); gaps[i] += add; extra -= add }
    }
    let x = PAD + lead(r.a) + (rows.length === 1 ? Math.max(0, extra) / 2 : 0)
    r.axis = y + TITLE + up; r.top = y; r.bottom = r.axis + dn + (r.lanes ? DETOUR * r.lanes + 14 : 0); r.dn = dn
    cs.forEach((c, i) => {
      c.x = x + c.w / 2
      for (const e of c.u) nodes.set(e.id, { x: Math.round(c.x), y: Math.round(r.axis + e.y), w: e.w, h: e.up + e.dn, up: e.up, dn: e.dn, depth: r.a + i, row: ri, i: e.i, o: e.o, ...(e.c && { c: true }), ...(e.wrap && { wrap: e.wrap }) })
      const z = zoneOf(c.u[0].d)
      if (titles.at(-1)?.zone !== z || titles.at(-1).row !== ri) titles.push({ zone: z, row: ri, x: Math.round(x), y: y + 14 })
      x += c.w + (gaps[i] || 0)
    })
    r.right = x
    y = r.bottom + LANE
  })
  for (const [i, t] of titles.entries()) t.room = (titles[i + 1]?.row === t.row ? titles[i + 1].x : W - PAD) - t.x - 12
  y -= LANE

  // ---- 走管 ----
  const mid = (k) => Math.round((cols[k].x + cols[k].w / 2 + cols[k + 1].x - cols[k + 1].w / 2) / 2)   // 两列之间竖管的位置：两边占位框的正中（框包着名字，竖管就不压字）；几台汇到一起时共用一根
  const out = links.map((l) => {
    const A = nodes.get(l.a), B = nodes.get(l.b), ka = colOf.get(l.a), kb = colOf.get(l.b), ra = rows[A.row], rb = rows[B.row]
    const p = [A.x + A.o, A.y], q = [B.x + B.i, B.y]
    const x1 = ka < ra.b ? mid(ka) : Math.min(ra.right + TAIL - 8, W - 7), x2 = kb > rb.a ? mid(kb - 1) : rb.a ? PAD + LEAD : 7   // 第一列左边没有留走管的位置：贴着图边走，不压设备
    let pts
    if (ra !== rb) {
      const down = rows[Math.min(A.row, B.row)].bottom + LANE / 2, up = rows[Math.max(A.row, B.row) - 1].bottom + LANE / 2
      pts = down === up ? [p, [x1, p[1]], [x1, down], [x2, down], [x2, q[1]], q] : [p, [x1, p[1]], [x1, down], [PAD + LEAD, down], [PAD + LEAD, up], [x2, up], [x2, q[1]], q]
    } else if (l.lane) {
      const ly = ra.axis + ra.dn + DETOUR * l.lane
      pts = [p, [x1, p[1]], [x1, ly], [x2, ly], [x2, q[1]], q]
    } else pts = p[1] === q[1] ? [p, q] : [p, [mid(kb - 1), p[1]], [mid(kb - 1), q[1]], q]
    pts = pts.filter((s, i) => !i || s[0] !== pts[i - 1][0] || s[1] !== pts[i - 1][1])
    return { a: l.a, b: l.b, ...(l.bypass && { bypass: true, id: l.id }), pts, d: pipePath(pts, [], 8) }
  })

  // ---- 不在气路上的设备（联控柜、电表、传感器…）：先放最后一行右边的空处，放不下排在下面 ----
  const rest = layout.devices.filter((d) => !dm.has(d.id)).map((d) => ({ d, ...unitOfDev(d) })), last = rows.at(-1)
  let ex = last ? last.right + 28 : PAD, ey = last ? last.top + TITLE : TOP, rowH = 0, beside = !!last
  if (!last) y = TOP
  for (const e of rest) {
    const h = e.up + e.dn
    if (beside && (ex + e.w > W - PAD || ey + h > last.bottom)) { beside = false; ex = PAD; ey = y + 20; rowH = 0 }
    if (!beside && ex > PAD && ex + e.w > W - PAD) { ex = PAD; ey += rowH + 8; rowH = 0 }
    nodes.set(e.d.id, { x: Math.round(ex + e.w / 2), y: Math.round(ey + e.up), w: e.w, h, up: e.up, dn: e.dn, extra: true, ...(e.c && { c: true }), ...(e.wrap && { wrap: e.wrap }) })
    ex += e.w + 12; rowH = Math.max(rowH, h)
    if (!beside) y = Math.max(y, ey + rowH)
  }
  const w = Math.max(W, ...[...nodes.values()].map((n) => Math.ceil(n.x + n.w / 2 + PAD)))
  return { w, h: Math.ceil(y + 14), nodes, links: out, titles, rows: [], lines: rows.length, orient: 'h', fit: true }
}

/** 展示模式 / 横屏：容器有固定的宽高，图等比缩放填满。试几种宽度，挑放大倍数最大的那种排法 */
export function layoutBest(layout, cw, ch) {
  let best = null
  for (let w = 700; w <= 2200; w += 100) {
    const g = layoutFit(layout, w), k = Math.min(cw / g.w, ch / g.h)
    if (!best || k > best.k + 0.005) best = { g, k }
  }
  return best.g
}
