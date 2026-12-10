// derivePlace 原型（方案 §3「轨道法」）：从 2D 坐标推 3D 落地位置。纯函数，不依赖 three。
// PR-10a 落地时搬到 web/src/twin/place3d.js，这里只为出效果图。
//
//   derivePlace(layout, nodes2d, sizeOf, opt) → { place, floor, grid }
//   nodes2d：Map(id → { x, y, rot? })，2D 中心坐标（px）。来源：view2d.nodes，没有就 layout2D(layout, 'h').nodes
//   sizeOf(dev) → { w, d, cx, cz }：设备真实占地（mm，未旋转）和本地包围盒中心（模型原点不一定在中心，管道件原点在起点）
//
// 规则（顺序取）：
//   1. layout.scene.place[id] 手写了：原样保留（冷站、实验台不变）
//   2. 有 2D 坐标：2D x → 3D X，2D y → 3D Z；x 聚成「列」、y 聚成「行」（和本组第一个值差 tol px 内算同一组，不会串成长链）；
//      列宽 = 该列各格占地 + 通道 aisle，行深同理；设备放在所在格子中心；同一格落了几台就在格内横向分开（按 2D x 排序）。
//      2D 转角 → 绕竖轴转角。站里另有手写摆位的落地设备时，推出来的整块接在手写设备的 +X 外侧，不和它们重叠
//   3. 都没有：不写，buildScene 的兜底照旧（落到场地前沿）
// 保证：2D 里谁在谁左 / 上，3D 里一样；2D 里对齐的，3D 里也对齐；任意两台占地不相交（格子不重叠，同格分开）。
// 原型没做的（PR-10a 补）：串在管上的小件不占格子、2D 母管（bars）→ 集管。
export function derivePlace(layout, nodes2d, sizeOf, { aisle = 1400, tol = 25 } = {}) {
  const hand = layout.scene?.place || {}
  const todo = layout.devices.filter((d) => d.model3d && !hand[d.id] && !d.part_of && nodes2d.has(d.id))
  const place = {}
  if (!todo.length) return { place, floor: null, grid: null }

  const fp = new Map()
  for (const d of todo) {
    const s = sizeOf(d)
    const rot = ((nodes2d.get(d.id).rot || 0) % 360 + 360) % 360
    const turned = rot === 90 || rot === 270
    fp.set(d.id, { ...s, rot, W: turned ? s.d : s.w, D: turned ? s.w : s.d })
  }
  const cluster = (vals) => {
    const sorted = [...new Set(vals)].sort((a, b) => a - b)
    const groups = []
    for (const v of sorted) {
      const g = groups[groups.length - 1]
      if (g && v - g[0] <= tol) g.push(v); else groups.push([v])   // 和组首比：0 / 24 / 48 / 72 不会串成一组
    }
    const of = new Map()
    groups.forEach((g, i) => g.forEach((v) => of.set(v, i)))
    return { n: groups.length, of }
  }
  const cx = cluster(todo.map((d) => nodes2d.get(d.id).x))
  const cy = cluster(todo.map((d) => nodes2d.get(d.id).y))
  // 格子：同一格可能落几台（2D 里本来就几乎重叠），格内按 2D x 排、横向分开
  const cells = new Map()
  for (const d of todo) {
    const n = nodes2d.get(d.id), k = `${cx.of.get(n.x)},${cy.of.get(n.y)}`
    if (!cells.has(k)) cells.set(k, [])
    cells.get(k).push(d)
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
  const starts = (arr) => { const o = []; let s = 0; for (const v of arr) { o.push(s + v / 2); s += v } return { c: o, total: s } }
  const X = starts(colW), Z = starts(rowD)
  // 混合站：有手写摆位的落地设备时，推出来的整块接在它们的 +X 外侧
  let x0 = -X.total / 2
  const handX = Object.entries(hand).filter(([, p]) => p.pos).map(([id, p]) => {
    const d = layout.devices.find((e) => e.id === id); const s = d?.model3d ? sizeOf(d) : { w: 0, d: 0 }
    return p.pos[0] + Math.max(s.w, s.d) / 2
  })
  if (handX.length) x0 = Math.max(...handX) + aisle * 2
  for (const d of todo) {
    const n = nodes2d.get(d.id), f = fp.get(d.id)
    const x = x0 + X.c[cx.of.get(n.x)] + inCell.get(d.id), z = Z.c[cy.of.get(n.y)] - Z.total / 2
    // 格子中心对准设备占地中心（不是模型原点）
    const a = (-f.rot * Math.PI) / 180, ox = f.cx * Math.cos(a) + f.cz * Math.sin(a), oz = -f.cx * Math.sin(a) + f.cz * Math.cos(a)
    place[d.id] = { pos: [Math.round(x - ox), Math.round(z - oz)], ...(f.rot ? { rot: -f.rot } : {}) }
  }
  return {
    place,
    floor: { center: [Math.round(x0 + X.total / 2), 0], size: [Math.round(X.total + 4000), Math.round(Z.total + 4000)], grid: 1000 },
    grid: { cols: colW, rows: rowD },
  }
}

/** 2D 坐标：按设备取，手写 / 编辑器的 view2d.nodes 里有的用它，没有的（编辑 2D 之后新加的设备）用 2D 自动排布（横排）补 */
export function nodes2dOf(layout, layout2D) {
  const m = new Map()
  const v = layout.view2d?.nodes || {}
  for (const [id, a] of Object.entries(v)) m.set(id, { x: a[0], y: a[1], rot: a[2] || 0 })
  if (layout.devices.some((d) => !m.has(d.id))) for (const [id, n] of layout2D(layout, 'h').nodes) if (!m.has(id)) m.set(id, { x: n.x, y: n.y, rot: 0 })
  return m
}
