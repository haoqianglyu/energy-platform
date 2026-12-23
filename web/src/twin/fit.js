// 自动排布图的横图：按容器宽度排（看板电脑版、平板、展示模式）。没有手工坐标的图才用；手工摆过的图照坐标画（TwinSchematic2D）。
// 规则（设计图 01 + Fable 12-23 定的尺寸）：图不缩放，1 个单位 = 屏幕 1 像素。占位宽按图元本体算，罐、过滤器、总管的字可以往两边伸出一点。
// 两档尺寸：放得下 A 档用 A，否则 B 档；都放不下折行，走 S 形：第一行从左往右，行末一根短竖管接到下一行，下一行从右往左，再下一行又从左往右。
// 编辑器固化坐标（freeze2D）仍用 state.js 的 layout2D：手工图的占位尺寸不变。
import { depths, boxH, tw, isCard, pipePath, only3d, port, mergeJoints } from './state.js'

const TOP = 10, TITLE = 26, ROW = 36, LANE = 48      // 顶上留白；分区小标题那一行；折行时两行之间；有跨行的连线时两行之间要留走管带
const TURN = 20, TURN_PAD = 28                       // 折行：竖管离行末那台多远；行末那一侧一共留多少
const SEG_MAX = 72, SEG_MAX_FOLD = 64, WIDEN = 16    // 管段最长（一行 / 折行）；宽屏时横卡最多再加宽多少
const DETOUR = 16                                    // 绕过中间设备的管（旁通等）在它们下面多远
// 两档尺寸：卡片宽，左右留白，管段最短（直管 / 空压机汇流 / 并联的分叉和汇流 / 总管左边 / 总管到多路出口）
const TIER = {
  A: { compressor: 168, dryer: 132, workshop: 128, pad: 10, seg: 20, src: 36, par: 36, hdr: 24, out: 28, srcX: 14 },
  B: { compressor: 148, dryer: 120, workshop: 112, pad: 8, seg: 16, src: 30, par: 30, hdr: 24, out: 24, srcX: 12 },
}
const OUT_X = 12                                     // 多路出口的竖管离车间多远（空压机汇流的竖管离空压机 srcX）

// 紧凑占位：b 本体宽；ext 字每侧可以伸出多少；max 占位最宽；up / dn 从管道轴线往上 / 往下（含字）
const UNIT = {
  compressor: { up: 38, dn: 38 }, dryer: { up: 38, dn: 38 }, workshop: { up: 38, dn: 38 },
  tank: { b: 48, ext: 14, max: 76, up: 70, dn: 126 }, filter: { b: 40, ext: 10, max: 72, up: 22, dn: 58 },
  header: { b: 70, ext: 6, max: 110, up: 62, dn: 48 }, controller: { b: 178, ext: 0, max: 178, up: 30, dn: 48 },
}
const CARDS = new Set(['compressor', 'dryer', 'workshop'])
const clamp = (v, a, b) => Math.min(b, Math.max(a, v))
/** 一台设备的占位 { w 占位宽, lw 字最宽多少, up, dn, i / o 进出口离中心多远, c：用紧凑画法 }；没有紧凑画法的类型按原来的占位 */
export function unitOfDev(d, T = TIER.A) {
  const u = !isCard(d) && UNIT[d.type]
  if (!u) { const b = boxH(d), [i, o] = isCard(d) ? [-b.w / 2 + 6, b.w / 2 - 6] : port(d.type, 'h'); return { w: b.w, up: b.h / 2, dn: b.h / 2, i, o, ...(b.wrap && { wrap: b.wrap }) } }
  if (CARDS.has(d.type)) return { w: T[d.type], lw: T[d.type], up: u.up, dn: u.dn, i: -T[d.type] / 2, o: T[d.type] / 2, c: true }
  const w = clamp(Math.ceil(tw(d.name || '', 13)) + 2 - 2 * u.ext, u.b, u.max)
  return { w, lw: w + 2 * u.ext, up: u.up, dn: u.dn, i: d.type === 'controller' ? 0 : -u.b / 2, o: d.type === 'controller' ? 0 : u.b / 2, c: true }
}
const zoneOf = (d) => (d.type === 'compressor' ? 'src' : ['header', 'workshop', 'vent'].includes(d.type) ? 'out' : 'post')

/** 排布。返回 { w, h, nodes: Map(id → { x, y, w, lw, h, up, dn, i, o, c, depth, row, flip }), links: [{ a, b, d, pts, bypass? }], titles: [{ zone, x, y, room, end }], lines: 行数, tier }。
 *  flip：在从右往左的那几行里（进口在右、出口在左）。width：容器内容宽（图就是这么宽） */
export function layoutFit(input, width) {
  const layout = mergeJoints(only3d(input)), dm = depths(layout), raw = []
  for (const d of layout.devices) if (dm.has(d.id)) (raw[dm.get(d.id)] ||= []).push(d)
  const groups = raw.filter(Boolean), N = groups.length, W = Math.max(320, Math.floor(width))
  const colOf = new Map(groups.flatMap((ds, k) => ds.map((d) => [d.id, k])))
  // 连线：工艺连线 + 旁通；lane：不走直线、从中间设备下面绕过去的
  const pairs = [...(layout.links || []).map(([a, b]) => ({ a, b })), ...(layout.topology?.pipes || []).filter((p) => p.bypass).map((p) => ({ a: p.a[0], b: p.b[0], bypass: true, id: p.id }))]
    .filter((l) => colOf.has(l.a) && colOf.has(l.b) && l.a !== l.b)
  const seen = new Set(), links = pairs.filter((l) => { const k = `${l.a}>${l.b}${l.bypass ? '~' : ''}`; return !seen.has(k) && seen.add(k) }).map((l) => ({ ...l, ka: colOf.get(l.a), kb: colOf.get(l.b) }))

  const build = (T) => {
    const cols = groups.map((ds) => {
      const u = ds.map((d) => ({ id: d.id, d, ...unitOfDev(d, T) })), many = u.length > 1
      let y = 0
      for (const e of u) { const gap = many && !['compressor', 'workshop'].includes(e.d.type) ? 10 : 0; e.y = y + e.up + gap; y = e.y + e.dn + gap }
      const mid = many ? (u[0].y + u.at(-1).y) / 2 : u[0].y
      for (const e of u) e.y -= mid
      return { u, many, w: Math.max(...u.map((e) => e.w)), type: ds[0].type }
    })
    const is = (k, t) => cols[k]?.type === t, fork = new Set(links.filter((l) => l.bypass || l.kb - l.ka > 1).flatMap((l) => (l.kb > l.ka ? [l.ka, l.kb - 1] : [])))   // 有绕行的管从这里分出去 / 汇进来
    const gapMin = (k) => Math.max(is(k, 'compressor') ? T.src : is(k + 1, 'workshop') && cols[k + 1].many ? T.out : cols[k].many || cols[k + 1].many || fork.has(k) ? T.par : T.seg,
      is(k, 'tank') && is(k + 1, 'tank') ? 32 : is(k, 'filter') && is(k + 1, 'filter') ? 24 : 0,   // 两个罐、两个过滤器挨着：两边的字都往外伸
      is(k + 1, 'header') ? (is(k, 'tank') ? T.hdr : T.par) : 0)   // 总管下面写压降，往上一台那边伸：罐的字在低处，别的设备要多留
    return { T, cols, gapMin, len: (a, b) => { let s = 0; for (let k = a; k <= b; k++) s += cols[k].w + (k < b ? gapMin(k) : 0); return s } }
  }
  let B = build(TIER.A), tier = 'A'
  const one = (x) => x.len(0, N - 1) + 2 * x.T.pad <= W
  let single = N === 0 || one(B)
  if (!single) { const b = build(TIER.B); if (one(b)) { B = b; tier = 'B'; single = true } }
  const { T, cols, gapMin, len } = B

  // ---- 分行 ----
  const rows = []
  if (N) {
    if (single) rows.push({ a: 0, b: N - 1 })
    else {
      const room = (first, last) => W - (first ? T.pad : TURN_PAD) - (last ? T.pad : TURN_PAD)
      const inSpan = (k) => links.some((l) => (l.bypass || l.kb - l.ka > 1) && k >= l.ka && k < l.kb)
      const good = (k) => !cols[k].many && !cols[k + 1].many && !inSpan(k) && cols[k + 1].type !== 'workshop' && cols[k].type !== 'compressor'
      // 没有合适的断点时依次放宽：断在并联组前面；哪儿都行，但车间不自己占一行；真没办法才随便断
      const rules = [good, (k) => !cols[k].many && !inSpan(k) && cols[k + 1].type !== 'workshop', (k) => cols[k + 1].type !== 'workshop', () => true]
      // 空压机多（≥ 4 台）、第二行短的：第二行塞进空压机右边、后处理下面，不另占一大片
      const side = T.pad + cols[0].w + ROW, tuck = (k) => cols[0].type === 'compressor' && cols[0].u.length >= 4 && k > 0 && len(k + 1, N - 1) <= W - TURN_PAD - side
      const cuts = (a, b, ok) => { const r = []; for (let k = a; k < b; k++) if (ok(k)) r.push(k); return r }
      const two = (a) => { for (const ok of rules.slice(0, 2)) { const c = cuts(a, N - 1, ok).filter((k) => len(a, k) <= room(!a, false) && len(k + 1, N - 1) <= room(false, true)); const t = a ? [] : c.filter(tuck); if (c.length) return (t.length ? t : c).sort((p, q) => Math.abs(len(a, p) - len(p + 1, N - 1)) - Math.abs(len(a, q) - len(q + 1, N - 1)))[0] } return null }
      for (let a = 0; a < N;) {
        if (a && len(a, N - 1) <= room(false, true)) { rows.push({ a, b: N - 1, wall: rows.length === 1 && tuck(a - 1) ? side : T.pad }); break }
        let b = two(a)   // 剩下的两行放得下：两行差不多宽
        if (b == null) for (const ok of rules) { b = cuts(a, N - 1, ok).filter((k) => len(a, k) <= room(!a, false)).at(-1); if (b != null) break }
        b ??= Math.min(a, N - 1); rows.push({ a, b }); a = b + 1
      }
    }
  }
  const rowOf = (k) => rows.findIndex((r) => k >= r.a && k <= r.b), folded = rows.length > 1
  for (const l of links) { l.ra = rowOf(l.ka); l.rb = rowOf(l.kb); l.turn = l.rb === l.ra + 1 && l.ka === rows[l.ra].b && l.kb === rows[l.rb].a; l.far = l.ra !== l.rb && !l.turn }
  const corridor = links.some((l) => l.far)   // 有不挨着的两行之间的连线：两行之间留走管带，下一行不往空压机旁边塞

  // ---- 横向 ----  s / e：一行开头、末尾那台的外沿；dir：1 往右走、-1 往左走
  let start = T.pad
  rows.forEach((r, ri) => {
    r.dir = ri % 2 ? -1 : 1
    const n = r.b - r.a, last = ri === rows.length - 1, gaps = Array.from({ length: n }, (_, i) => gapMin(r.a + i)), cap = folded ? SEG_MAX_FOLD : SEG_MAX, min = len(r.a, r.b)
    const end = (q, qi) => (qi === rows.length - 1 ? q.wall ?? T.pad : TURN_PAD), inset = r.dir > 0 ? start : W - start, avail = W - inset - end(r, ri)   // inset：这一行开头离它那边的墙多远
    let extra = Math.max(0, avail - min)
    const next = rows[ri + 1], must = next ? clamp(len(next.a, next.b) + end(next, ri + 1) - inset - min, 0, extra) : 0   // 下一行从这一行末尾往回排，这一行至少要这么长
    const share = (list, get, set, max, want = Infinity) => {   // 平均分给每一项，各到上限为止
      for (let left = list.length; Math.min(extra, want) > 0.5 && left;) {
        const open = list.filter((i) => get(i) < max(i) - 0.01); left = open.length; if (!left) break
        const each = Math.min(extra, want) / left; for (const i of open) { const add = Math.min(each, max(i) - get(i)); set(i, add); extra -= add; want -= add }
      }
    }
    const idx = gaps.map((_, i) => i), before = extra
    share(idx, (i) => gaps[i], (i, v) => { gaps[i] += v }, () => cap)
    if (before - extra < must) share(idx, (i) => gaps[i], (i, v) => { gaps[i] += v }, () => Infinity, must - (before - extra))
    if (!folded) share(cols.map((_, k) => k).filter((k) => CARDS.has(cols[k].type)), (k) => cols[k].w, (k, v) => { cols[k].w += v; for (const e of cols[k].u) if (e.c) { e.w += v; e.lw += v; e.i -= v / 2; e.o += v / 2 } }, (() => { const w0 = cols.map((c) => c.w + WIDEN); return (k) => w0[k] })())
    let x = start + (folded ? (n ? 0 : must) : extra / 2) * r.dir   // 只有一台、没有管可拉长的行：整个往前挪
    r.s = x
    for (let k = r.a; k <= r.b; k++) { cols[k].x = Math.round(x + r.dir * cols[k].w / 2); cols[k].row = ri; cols[k].dir = r.dir; x += r.dir * (cols[k].w + (gaps[k - r.a] || 0)) }
    r.e = x; r.turnX = Math.round(clamp(r.e + r.dir * TURN, 8, W - 8)); start = r.e
  })
  const L = (k) => cols[k].x - cols[k].w / 2, R = (k) => cols[k].x + cols[k].w / 2
  // 同一行里第 k、k+1 列之间竖管的位置：空压机汇流的靠空压机，多路出口的靠车间，其余在正中
  const between = (k) => { const d = cols[k].dir, a = d > 0 ? R(k) : L(k), b = d > 0 ? L(k + 1) : R(k + 1); return Math.round(cols[k].type === 'compressor' ? a + d * T.srcX : cols[k + 1].type === 'workshop' && cols[k + 1].many ? b - d * OUT_X : (a + b) / 2) }
  const outX = (k) => (k < rows[cols[k].row].b ? between(k) : rows[cols[k].row].turnX)
  const inX = (k) => (k > rows[cols[k].row].a ? between(k - 1) : cols[k].row ? rows[cols[k].row - 1].turnX : 7)

  // ---- 竖向 ----
  const put = [], low = (x0, x1) => Math.max(0, ...put.filter((b) => b.r > x0 && b.l < x1).map((b) => b.b)), titles = []
  rows.forEach((r, ri) => {
    const cs = cols.slice(r.a, r.b + 1), lo = Math.min(r.s, r.e), hi = Math.max(r.s, r.e), top = (c) => Math.max(...c.u.map((e) => e.up - e.y)), src = ri === 0 && folded && cs.length > 1 && cs[0].many && cs[0].type === 'compressor'
    const up = Math.max(...(src ? cs.slice(1) : cs).map(top))
    const prev = rows[ri - 1]
    r.top = ri === 0 ? TOP + TITLE : (corridor ? low(-1, W + 1) + LANE : low(Math.min(lo - ROW, prev.turnX - 8), Math.max(hi + ROW, prev.turnX + 8)) + ROW)
    r.axis = r.top + up
    if (src) {   // 折行时第一行尽量靠上，后处理下面空出来给第二行；空压机从顶上排起，汇流管不出空压机这一列的上下范围
      const c = cs[0], y0 = r.top + top(c); r.axis = Math.max(r.axis, y0 + c.u[0].y); c.dy = Math.max(y0, r.axis - c.u.at(-1).y) - r.axis   // 后面的列比空压机高：空压机这一列往下挪
    }
    const lanes = []
    for (const l of links) {
      if (l.ra !== ri || l.rb !== ri) continue
      const ka = Math.min(l.ka, l.kb), kb = Math.max(l.ka, l.kb), at = (id, k) => cols[k].u.find((e) => e.id === id).y + (cols[k].dy || 0), ya = at(l.a, l.ka), yb = at(l.b, l.kb)
      const inner = cols.slice(ka + 1, kb).flatMap((c) => c.u.map((e) => ({ ...e, y: e.y + (c.dy || 0) })))
      if (!(l.bypass || l.kb <= l.ka || inner.some((e) => e.y + e.dn > Math.min(ya, yb) - 4 && e.y - e.up < Math.max(ya, yb) + 4))) continue
      const x0 = l.kb > l.ka ? outX(l.ka) : outX(l.ka), x1 = inX(l.kb), a = Math.min(x0, x1), b = Math.max(x0, x1)
      const under = cs.flatMap((c) => c.u.filter(() => c.x + c.w / 2 > a - 4 && c.x - c.w / 2 < b + 4).map((e) => e.y + (c.dy || 0) + e.dn))
      l.y = Math.round(r.axis + Math.max(0, ...under, ...lanes.filter((q) => q.a < b + 8 && q.b > a - 8).map((q) => q.y)) + DETOUR); lanes.push({ a, b, y: l.y - r.axis + (l.bypass ? 6 : 0) })
      l.box = { l: a, r: b, b: l.y + (l.bypass ? 22 : 8) }
    }
    for (const c of cs) for (const e of c.u) { const y = r.axis + e.y + (c.dy || 0); put.push({ l: c.x - (e.lw || c.w) / 2, r: c.x + (e.lw || c.w) / 2, t: y - e.up, b: y + e.dn }); e.at = Math.round(y) }
    for (const l of links) if (l.box && l.ra === ri) put.push({ ...l.box, t: r.axis })
    r.bottom = Math.max(...cs.flatMap((c) => c.u.map((e) => e.at + e.dn)), ...links.filter((l) => l.box && l.ra === ri).map((l) => l.box.b))
    cs.forEach((c, i) => {
      const z = zoneOf(c.u[0].d); if (titles.some((t) => t.zone === z)) return
      titles.push({ zone: z, row: ri, x: Math.round(r.dir > 0 ? L(r.a + i) : R(r.a + i)), y: ri ? r.top - 10 : TOP + 14, ...(r.dir < 0 && { end: true }) })
    })
  })
  titles.forEach((t, i) => { const n = titles[i + 1]; t.room = (n?.row === t.row ? Math.abs(n.x - t.x) : t.end ? t.x - T.pad : W - T.pad - t.x) - 12 })
  // 空压机那句只写在自己那一列上面，不伸到后处理头顶（两句连着读像一句话）
  titles.forEach((t) => { if (t.zone === 'src') t.room = Math.min(t.room, Math.max(...cols.filter((c) => zoneOf(c.u[0].d) === 'src' && c.row === t.row).map((c) => c.w))) })
  const nodes = new Map()
  cols.forEach((c, k) => { for (const e of c.u) nodes.set(e.id, { x: c.x, y: e.at, w: Math.round(e.w), h: e.up + e.dn, up: e.up, dn: e.dn, depth: k, row: c.row, i: c.dir * e.i, o: c.dir * e.o, ...(e.lw && { lw: Math.round(e.lw) }), ...(c.dir < 0 && { flip: true }), ...(e.c && { c: true }), ...(e.wrap && { wrap: e.wrap }) }) })

  // ---- 走管 ----
  const band = (ri) => Math.round(rows[ri].bottom + LANE / 2)   // 第 ri 行下面的走管带
  const out = links.map((l) => {
    const A = nodes.get(l.a), B = nodes.get(l.b), p = [A.x + A.o, A.y], q = [B.x + B.i, B.y], x1 = outX(l.ka), x2 = inX(l.kb)
    let pts
    if (l.turn) pts = [p, [x1, p[1]], [x1, q[1]], q]
    else if (l.far) {
      const fwd = l.rb > l.ra, d = band(fwd ? l.ra : l.ra - 1), u = band(fwd ? l.rb - 1 : l.rb)   // 往下走：从 A 下面的走管带出、B 上面的进；回头的反过来
      pts = d === u ? [p, [x1, p[1]], [x1, d], [x2, d], [x2, q[1]], q] : [p, [x1, p[1]], [x1, d], [7, d], [7, u], [x2, u], [x2, q[1]], q]
    } else if (l.y) pts = [p, [x1, p[1]], [x1, l.y], [x2, l.y], [x2, q[1]], q]
    else pts = p[1] === q[1] ? [p, q] : [p, [x2, p[1]], [x2, q[1]], q]
    pts = pts.filter((s, i) => !i || s[0] !== pts[i - 1][0] || s[1] !== pts[i - 1][1])
    return { a: l.a, b: l.b, ...(l.bypass && { bypass: true, id: l.id }), pts, d: pipePath(pts, [], 8) }
  })

  // ---- 不在气路上的设备（联控柜、电表、传感器…）：先放最后一行末尾的空处，放不下排在下面 ----
  const last = rows.at(-1), rest = layout.devices.filter((d) => !dm.has(d.id)).map((d) => { const u = unitOfDev(d); return { d, ...u, w: Math.max(u.w, u.lw || 0) } })   // 排成一排：按字宽占位，名字不挨着
  const [sx, ex] = !last ? [T.pad, W - T.pad] : last.dir > 0 ? [last.e + 28, W - T.pad] : [T.pad, last.e - 28]
  let x = sx, y = last ? last.top : TOP, rowH = 0, beside = !!last
  const hits = (e, h) => put.some((b) => b.r > x - 12 && b.l < x + e.w + 12 && b.b > y - 8 && b.t < y + h + 8)
  const under = () => { beside = false; x = T.pad; y = Math.max(TOP, ...put.map((b) => b.b + 20)); rowH = 0 }
  if (!last) beside = false
  for (const e of rest) {
    const h = e.up + e.dn
    if (beside && (x + e.w > ex || y + h > last.bottom || hits(e, h))) under()
    if (!beside && x > T.pad && x + e.w > W - T.pad) { x = T.pad; y += rowH + 8; rowH = 0 }
    nodes.set(e.d.id, { x: Math.round(x + e.w / 2), y: Math.round(y + e.up), w: e.w, h, up: e.up, dn: e.dn, extra: true, ...(e.lw && { lw: e.lw }), ...(e.c && { c: true }), ...(e.wrap && { wrap: e.wrap }) })
    x += e.w + 12; rowH = Math.max(rowH, h)
  }
  const w = Math.max(W, ...[...nodes.values()].map((n) => Math.ceil(n.x + n.w / 2 + T.pad - 2)))   // 2：坐标取整的误差
  const h = Math.max(TOP, ...put.map((b) => b.b), ...[...nodes.values()].map((n) => n.y + n.dn))
  return { w, h: Math.ceil(h + 14), nodes, links: out, titles, rows: [], lines: rows.length, tier: single ? tier : 'A', orient: 'h', fit: true }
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
