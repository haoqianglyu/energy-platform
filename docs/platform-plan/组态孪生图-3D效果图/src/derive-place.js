// derivePlace 原型（方案 §3「轨道法」）：从 2D 坐标推 3D 落地位置。纯函数，不依赖 three。
// PR-10a 落地时搬到 web/src/twin/place3d.js，这里只为出效果图。
//
//   derivePlace(layout, nodes2d, sizeOf, opt) → { place, floor, grid }
//   nodes2d：Map(id → { x, y, rot? })，2D 中心坐标（px）。来源：view2d.nodes，没有就 layout2D(layout, 'h').nodes
//   sizeOf(dev) → { w, d, cx, cz }：设备真实占地（mm，未旋转）和本地包围盒中心（模型原点不一定在中心，管道件原点在起点）
//
// 规则（顺序取）：
//   1. layout.scene.place[id] 手写了：原样保留（冷站、实验台不变）
//   2. 有 2D 坐标：2D x → 3D X，2D y → 3D Z；x 聚成「列」、y 聚成「行」（差 tol px 内算同一列 / 行）；
//      列宽 = 该列最宽设备占地 + 通道 aisle，行深同理；设备放在所在格子中心。2D 转角 → 绕竖轴转角
//   3. 都没有：不写，buildScene 的兜底照旧（落到场地前沿）
// 保证：2D 里谁在谁左 / 上，3D 里一样；2D 里对齐的，3D 里也对齐；任意两台占地不相交（格子不重叠）。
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
      if (g && v - g[g.length - 1] <= tol) g.push(v); else groups.push([v])
    }
    const of = new Map()
    groups.forEach((g, i) => g.forEach((v) => of.set(v, i)))
    return { n: groups.length, of }
  }
  const cx = cluster(todo.map((d) => nodes2d.get(d.id).x))
  const cy = cluster(todo.map((d) => nodes2d.get(d.id).y))
  const colW = Array(cx.n).fill(0), rowD = Array(cy.n).fill(0)
  for (const d of todo) {
    const n = nodes2d.get(d.id), f = fp.get(d.id)
    colW[cx.of.get(n.x)] = Math.max(colW[cx.of.get(n.x)], f.W + aisle)
    rowD[cy.of.get(n.y)] = Math.max(rowD[cy.of.get(n.y)], f.D + aisle)
  }
  const starts = (arr) => { const o = []; let s = 0; for (const v of arr) { o.push(s + v / 2); s += v } return { c: o, total: s } }
  const X = starts(colW), Z = starts(rowD)
  for (const d of todo) {
    const n = nodes2d.get(d.id), f = fp.get(d.id)
    const x = X.c[cx.of.get(n.x)] - X.total / 2, z = Z.c[cy.of.get(n.y)] - Z.total / 2
    // 格子中心对准设备占地中心（不是模型原点）
    const a = (-f.rot * Math.PI) / 180, ox = f.cx * Math.cos(a) + f.cz * Math.sin(a), oz = -f.cx * Math.sin(a) + f.cz * Math.cos(a)
    place[d.id] = { pos: [Math.round(x - ox), Math.round(z - oz)], ...(f.rot ? { rot: -f.rot } : {}) }
  }
  return {
    place,
    floor: { center: [0, 0], size: [Math.round(X.total + 4000), Math.round(Z.total + 4000)], grid: 1000 },
    grid: { cols: colW, rows: rowD },
  }
}

/** 2D 坐标：手写 / 编辑器的 view2d.nodes 优先，没有就用 2D 自动排布（横排）的结果 */
export function nodes2dOf(layout, layout2D) {
  const m = new Map()
  const v = layout.view2d?.nodes
  if (v) for (const [id, a] of Object.entries(v)) m.set(id, { x: a[0], y: a[1], rot: a[2] || 0 })
  else for (const [id, n] of layout2D(layout, 'h').nodes) m.set(id, { x: n.x, y: n.y, rot: 0 })
  return m
}
