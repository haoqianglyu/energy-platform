// 孪生图编辑器 E1：拖动时的吸附和对齐线（编辑器设计 §3.2、§3.3）。纯几何函数，坐标都是图上的坐标（节点位置是中心点）。
// 优先级：和其他设备的左 / 中 / 右（上 / 中 / 下）对齐 > 和左右（上下）两个邻居间距相等 > 网格（10 px）。按住 ⌥ 时都不吸。

export const GRID = 10
export const TOL = 6   // 离对齐线多近就吸过去（图上的 px；画布缩放时调用方按 TOL / 缩放比传）

export const snapGrid = (v, step = GRID) => Math.round(v / step) * step + 0   // + 0：不返回 -0

const lines = (b, ax) => (ax === 'x' ? [b.x - b.w / 2, b.x, b.x + b.w / 2] : [b.y - b.h / 2, b.y, b.y + b.h / 2])
const span = (b, ax) => (ax === 'x' ? [b.y - b.h / 2, b.y + b.h / 2] : [b.x - b.w / 2, b.x + b.w / 2])
const KIND = ['start', 'center', 'end']

/** 一个方向上的吸附：返回 { v: 吸附后的中心坐标, by: 'align' | 'gap' | 'grid' } */
function snapAxis(m, others, ax, grid, tol) {
  const mine = lines(m, ax)
  let best = null
  for (const o of others) {
    for (const l of lines(o, ax)) {
      for (const ml of mine) {
        const d = l - ml
        if (Math.abs(d) <= tol && (!best || Math.abs(d) < Math.abs(best))) best = d
      }
    }
  }
  if (best !== null) return { v: m[ax] + best, by: 'align' }
  const g = gapSnap(m, others, ax, tol)
  if (g) return { v: g.v, by: 'gap', gap: g }
  return { v: snapGrid(m[ax], grid), by: 'grid' }
}

/** 同一行（列）里前后两个最近的邻居之间：移动的这台放在正中时两边间距相等。
 *  v 可能是半像素（不取整）：调用方（moveNode）统一取整后，间距标注按取整后的位置再算 */
function gapSnap(m, others, ax, tol) {
  const [a, b] = span(m, ax), half = ax === 'x' ? m.w / 2 : m.h / 2
  const row = others.filter((o) => { const [c, d] = span(o, ax); return c < b && d > a })
  const before = row.filter((o) => lines(o, ax)[2] <= m[ax] - half + tol).sort((p, q) => lines(q, ax)[2] - lines(p, ax)[2])[0]
  const after = row.filter((o) => lines(o, ax)[0] >= m[ax] + half - tol).sort((p, q) => lines(p, ax)[0] - lines(q, ax)[0])[0]
  if (!before || !after) return null
  const lo = lines(before, ax)[2], hi = lines(after, ax)[0], v = (lo + hi) / 2, size = (hi - lo) / 2 - half
  if (size <= 0 || Math.abs(v - m[ax]) > tol) return null
  return { v, size, at: [[lo, v - half], [v + half, hi]] }
}

/**
 * 拖动中的一帧：moving = { x, y, w, h }（中心点 + 占位宽高），others = [{ id, x, y, w, h }]（不含正在拖的）。
 * 返回 { x, y, guides, gaps }：
 *   guides 对齐线 [{ axis: 'x' | 'y', at, from, to, ids, kind }]（axis = 'x' 是竖线，画在 x = at，从 from 到 to）
 *   gaps   等间距标注 [{ axis, size, segs: [[a, b], [a, b]], cross }]（cross 是标注所在的另一方向坐标）
 */
export function snapMove(moving, others, { grid = GRID, tol = TOL, free = false } = {}) {
  if (free) return { x: moving.x, y: moving.y, guides: [], gaps: [] }
  const sx = snapAxis(moving, others, 'x', grid, tol), sy = snapAxis(moving, others, 'y', grid, tol)
  const m = { ...moving, x: sx.v, y: sy.v }
  const guides = []
  for (const ax of ['x', 'y']) {
    if ((ax === 'x' ? sx : sy).by !== 'align') continue
    lines(m, ax).forEach((ml, i) => {
      const hit = others.filter((o) => lines(o, ax).some((l) => Math.abs(l - ml) < 0.5))
      if (!hit.length) return
      const ends = [m, ...hit].flatMap((b) => span(b, ax))
      guides.push({ axis: ax, at: ml, from: Math.min(...ends), to: Math.max(...ends), ids: hit.map((o) => o.id), kind: KIND[i] })
    })
  }
  const gaps = [['x', sx], ['y', sy]].filter(([, s]) => s.by === 'gap')
    .map(([ax, s]) => ({ axis: ax, size: s.gap.size, segs: s.gap.at, cross: ax === 'x' ? m.y : m.x }))
  return { x: m.x, y: m.y, guides, gaps }
}
