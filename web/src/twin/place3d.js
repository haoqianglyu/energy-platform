// 3D 落地位置从 2D 坐标推（组态孪生图-3D方案 §3「轨道法」）。纯函数，不依赖 three / Vue，同输入同输出。
//
//   derivePlace(layout, nodes2d, sizeOf, opt) → { place }
//   nodes2d：Map(id → { x, y, rot? })，2D 中心坐标（px），见 nodes2dOf
//   sizeOf(dev) → { w, d, cx, cz, inline? }：设备真实占地（mm，未旋转）、本地包围盒中心（模型原点不一定在中心），
//                  inline = 串在管上的小件（模型库 mount: 'inline'，过滤器、流量计）；path = 管段件（mount: 'path'，自动图 / 旧格式的总管、车间管）
//
// 每台设备按顺序取：① layout.scene.place[id] 手写的原样用（buildScene 里手写覆盖推导）；② 串在管上的小件：
// 上下游都有设备时不占格子，输出 { between, i, n, ports }，buildScene 把它放到上下游接口之间的管线上；
// 管段件有上游时也不占格子，输出 { follow, port, gap }：按真实长度接在上游（跳过中间的小件）出口后面（车间是终点，不多留 0.6 m，全景好把它框进来）；
// ③ 有 2D 坐标：x 聚成「列」、y 聚成「行」（和本组第一个值差 tol px 以内算一组），列宽 = 该列各格占地 + 通道 aisle，
// 行深同理，设备放在格子中心；同一格落了几台就按 2D x 横向分开。2D 转角 → 绕竖轴转角。
// 混合站（另有手写摆位的落地设备）：推出来的整块接在手写设备的 +X 外侧。
// 冲突时的优先级：手写位置不动 > 任意两台不重叠 > 2D 的左右 / 上下顺序（方案 §3）。
// 不推的：一体机里的件（part_of）、被 direct / nipple 管拧在别的设备上的件（pb 一侧，buildScene 按端口对接）。

/** 2D 坐标：按设备取，view2d.nodes 里有的用它，没有的（编辑 2D 之后新加的设备）用 2D 自动排布（横排）补 */
export function nodes2dOf(layout, layout2D) {
  const m = new Map()
  for (const [id, a] of Object.entries(layout.view2d?.nodes || {})) if (Array.isArray(a)) m.set(id, { x: +a[0] || 0, y: +a[1] || 0, rot: +a[2] || 0 })
  if (layout.devices.some((d) => !m.has(d.id))) {
    let auto
    try { auto = layout2D(layout, 'h').nodes } catch { auto = new Map() }
    for (const [id, n] of auto) if (!m.has(id)) m.set(id, { x: n.x, y: n.y, rot: 0 })
  }
  return m
}

function cluster(vals, tol) {
  const groups = []
  for (const v of [...new Set(vals)].sort((a, b) => a - b)) {
    const g = groups[groups.length - 1]
    if (g && v - g[0] <= tol) g.push(v); else groups.push([v])   // 和组首比：0 / 24 / 48 / 72 不会串成一组
  }
  const of = new Map()
  groups.forEach((g, i) => g.forEach((v) => of.set(v, i)))
  return { n: groups.length, of }
}

export function derivePlace(layout, nodes2d, sizeOf, { aisle = 1400, tol = 25 } = {}) {
  const hand = layout.scene?.place || {}
  const pipes = layout.topology?.pipes || []
  // 被拧在别的设备上的件：direct / nipple 管的下游端；上游端的另一头是手写摆位时上游端也算（buildScene 按端口对接到手写设备上）
  const mounted = new Set(pipes.filter((p) => p.kind === 'direct' || p.kind === 'nipple').flatMap((p) => (hand[p.pb[0]] && !hand[p.pa[0]] ? [p.pa[0]] : [p.pb[0]])))
  const byId = new Map(layout.devices.map((d) => [d.id, d]))
  const free = layout.devices.filter((d) => d.model3d && !hand[d.id] && !d.part_of && !mounted.has(d.id))
  const size = new Map(free.map((d) => [d.id, sizeOf(d)]))
  const place = {}

  // ---- 串在管上的小件：沿拓扑找到上下游第一台非小件设备，整串均分在两者之间 ----
  const isInline = (id) => !!size.get(id)?.inline
  const ins = new Map(), outs = new Map()
  for (const p of pipes) {
    if (p.kind === 'internal' || p.kind === 'direct') continue
    ;(outs.get(p.pa[0]) || outs.set(p.pa[0], []).get(p.pa[0])).push(p)
    ;(ins.get(p.pb[0]) || ins.set(p.pb[0], []).get(p.pb[0])).push(p)
  }
  const one = (m, id) => (m.get(id)?.length === 1 ? m.get(id)[0] : null)
  for (const d of free) {
    if (!isInline(d.id) || place[d.id]) continue
    const chain = [d.id]
    let up = one(ins, d.id), down = one(outs, d.id)
    while (up && isInline(up.pa[0]) && one(outs, up.pa[0]) && !chain.includes(up.pa[0])) { chain.unshift(up.pa[0]); up = one(ins, up.pa[0]) }
    while (down && isInline(down.pb[0]) && one(ins, down.pb[0]) && !chain.includes(down.pb[0])) { chain.push(down.pb[0]); down = one(outs, down.pb[0]) }
    const ok = (e) => e && byId.get(e[0])?.model3d && !isInline(e[0])
    if (!up || !down || !ok(up.pa) || !ok(down.pb) || up.pa[0] === down.pb[0]) continue
    chain.forEach((id, i) => {
      place[id] = { between: [up.pa, down.pb], i, n: chain.length, ports: [one(ins, id).pb[1], one(outs, id).pa[1]] }
    })
  }

  // ---- 管段件：接在上游第一台非小件设备的出口后面（中间每串一个小件多留 0.5 m），不占一整列加通道 ----
  for (const d of free) {
    const into = one(ins, d.id)
    if (!size.get(d.id)?.path || place[d.id] || !into) continue
    let up = into, n = 0
    while (up && isInline(up.pa[0]) && n < 10) { up = one(ins, up.pa[0]); n++ }
    if (!up || !byId.get(up.pa[0])?.model3d || up.pa[0] === d.id || isInline(up.pa[0])) continue
    place[d.id] = { follow: up.pa, port: into.pb[1], gap: (d.type === 'workshop' ? 0 : 600) + 500 * n }
  }

  // ---- 其余：轨道法 ----
  const todo = free.filter((d) => !place[d.id] && nodes2d.has(d.id))
  if (!todo.length) return { place }
  const fp = new Map()
  for (const d of todo) {
    const s = size.get(d.id)
    const rot = (((nodes2d.get(d.id).rot || 0) % 360) + 360) % 360
    const turned = rot === 90 || rot === 270
    fp.set(d.id, { ...s, rot, W: turned ? s.d : s.w, D: turned ? s.w : s.d })
  }
  let cx = cluster(todo.map((d) => nodes2d.get(d.id).x), tol)
  // 2D 拖得歪歪扭扭、列数超过设备数 60%：列的容差放宽到 40 px（放宽后同格多台更常见，靠同格横向分开兜住；方案 §5 风险）
  if (todo.length >= 4 && cx.n > todo.length * 0.6) cx = cluster(todo.map((d) => nodes2d.get(d.id).x), Math.max(tol, 40))
  const cy = cluster(todo.map((d) => nodes2d.get(d.id).y), tol)
  const cells = new Map()
  for (const d of todo) {
    const n = nodes2d.get(d.id), k = `${cx.of.get(n.x)},${cy.of.get(n.y)}`
    ;(cells.get(k) || cells.set(k, []).get(k)).push(d)
  }
  const colW = Array(cx.n).fill(0), rowD = Array(cy.n).fill(0)
  const inCell = new Map()   // id → 格内中心相对格中心的 x 偏移
  for (const [k, ds] of cells) {
    const [ci, ri] = k.split(',').map(Number)
    ds.sort((a, b) => nodes2d.get(a.id).x - nodes2d.get(b.id).x || (a.id < b.id ? -1 : 1))
    const ws = ds.map((d) => fp.get(d.id).W + aisle), tot = ws.reduce((a, b) => a + b, 0)
    let acc = -tot / 2
    ds.forEach((d, i) => { inCell.set(d.id, acc + ws[i] / 2); acc += ws[i] })
    colW[ci] = Math.max(colW[ci], tot)
    rowD[ri] = Math.max(rowD[ri], ...ds.map((d) => fp.get(d.id).D + aisle))
  }
  const starts = (arr) => { const c = []; let s = 0; for (const v of arr) { c.push(s + v / 2); s += v } return { c, total: s } }
  const X = starts(colW), Z = starts(rowD)
  // 混合站：推出来的整块接在手写落地设备包围的 +X 外侧（2D 里在手写设备左边的新设备，3D 里也在右边：不重叠优先于顺序）
  let x0 = -X.total / 2
  const handX = Object.entries(hand).filter(([, p]) => p?.pos).map(([id, p]) => {
    const d = byId.get(id), s = d?.model3d ? sizeOf(d) : { w: 0, d: 0 }
    return p.pos[0] + Math.max(s.w, s.d) / 2 + Math.hypot(s.cx || 0, s.cz || 0)
  })
  if (handX.length) x0 = Math.max(...handX) + aisle
  for (const d of todo) {
    const n = nodes2d.get(d.id), f = fp.get(d.id)
    const x = x0 + X.c[cx.of.get(n.x)] + inCell.get(d.id), z = Z.c[cy.of.get(n.y)] - Z.total / 2
    // 格子中心对准占地中心（不是模型原点）：原点偏移按转角转过去再减掉
    const a = (-f.rot * Math.PI) / 180, ox = f.cx * Math.cos(a) + f.cz * Math.sin(a), oz = -f.cx * Math.sin(a) + f.cz * Math.cos(a)
    place[d.id] = { pos: [Math.round(x - ox), Math.round(z - oz)], ...(f.rot ? { rot: -f.rot } : {}), derived: true }
  }
  return { place }
}

/** 默认视角用：只看落地设备的占地（管段件、小件不算），长 > 2 × 宽算细长站。boxes：[{ min: {x, z}, max: {x, z} }] */
export function longSite(boxes) {
  if (!boxes.length) return false
  const x0 = Math.min(...boxes.map((b) => b.min.x)), x1 = Math.max(...boxes.map((b) => b.max.x))
  const z0 = Math.min(...boxes.map((b) => b.min.z)), z1 = Math.max(...boxes.map((b) => b.max.z))
  return x1 - x0 > 2 * (z1 - z0)
}
