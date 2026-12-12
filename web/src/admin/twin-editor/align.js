// 孪生图编辑器 F1：多选的对齐、等距、整体挪动（编辑器设计 §4.5，视觉稿 f4-multi）。纯几何函数。
// 框 b = { id, x, y, w, h }：x / y 是中心（同 views.2d.nodes），w / h 是占位宽高（同吸附用的 boxH）。
// 返回 { id: [x, y] }：只含位置变了的，坐标取整（存进改动层的就是整数）。

export const ALIGNS = [
  { k: 'left', label: '左对齐', axis: 'x' }, { k: 'hcenter', label: '水平居中', axis: 'x' }, { k: 'right', label: '右对齐', axis: 'x' },
  { k: 'top', label: '顶对齐', axis: 'y' }, { k: 'vcenter', label: '垂直居中', axis: 'y' }, { k: 'bottom', label: '底对齐', axis: 'y' },
]
export const DISTS = [{ k: 'x', label: '横向等距' }, { k: 'y', label: '纵向等距' }]
const r = (v) => Math.round(v) + 0

/** 一组框的外框 { l, t, r, b } */
export function bounds(bs) {
  return { l: Math.min(...bs.map((b) => b.x - b.w / 2)), t: Math.min(...bs.map((b) => b.y - b.h / 2)),
    r: Math.max(...bs.map((b) => b.x + b.w / 2)), b: Math.max(...bs.map((b) => b.y + b.h / 2)) }
}
const changed = (bs, f) => Object.fromEntries(bs.map((b) => [b.id, f(b)]).map(([id, p]) => [id, [r(p[0]), r(p[1])]])
  .filter(([id, p]) => { const b = bs.find((x) => x.id === id); return p[0] !== r(b.x) || p[1] !== r(b.y) }))

/** 对齐：以最靠边的那个为准（左对齐 = 都对到最左那台的左边）；居中 = 对到整组外框的中线。少于 2 个不动 */
export function align(bs, kind) {
  if (bs.length < 2) return {}
  const o = bounds(bs), cx = (o.l + o.r) / 2, cy = (o.t + o.b) / 2
  const f = {
    left: (b) => [o.l + b.w / 2, b.y], right: (b) => [o.r - b.w / 2, b.y], hcenter: (b) => [cx, b.y],
    top: (b) => [b.x, o.t + b.h / 2], bottom: (b) => [b.x, o.b - b.h / 2], vcenter: (b) => [b.x, cy],
  }[kind]
  return f ? changed(bs, f) : {}
}

/** 等距：按中心排序，两头的不动，中间的挪到「相邻两台之间的空隙都一样」。少于 3 个不动 */
export function distribute(bs, axis) {
  if (bs.length < 3) return {}
  const X = axis === 'x', c = (b) => (X ? b.x : b.y), s = (b) => (X ? b.w : b.h)
  const sorted = [...bs].sort((a, b) => c(a) - c(b) || (a.id < b.id ? -1 : 1))
  const first = sorted[0], last = sorted.at(-1)
  const lo = c(first) - s(first) / 2, hi = c(last) + s(last) / 2
  const gap = (hi - lo - sorted.reduce((a, b) => a + s(b), 0)) / (sorted.length - 1)
  const at = new Map()
  let edge = lo
  for (const b of sorted) { at.set(b.id, b === first || b === last ? c(b) : edge + s(b) / 2); edge += s(b) + gap }
  return changed(bs, (b) => (X ? [at.get(b.id), b.y] : [b.x, at.get(b.id)]))
}

/** 按中心排好后相邻两台之间的空隙（右栏「现在左右间距是 56、56」） */
export function gaps(bs, axis) {
  const X = axis === 'x', c = (b) => (X ? b.x : b.y), s = (b) => (X ? b.w : b.h)
  const sorted = [...bs].sort((a, b) => c(a) - c(b))
  return sorted.slice(1).map((b, i) => r(c(b) - s(b) / 2 - (c(sorted[i]) + s(sorted[i]) / 2)))
}

/** 整体挪：每台都挪 (dx, dy)，相对位置不变 */
export const shift = (bs, dx, dy) => Object.fromEntries(bs.map((b) => [b.id, [r(b.x + dx), r(b.y + dy)]]))

/** 悬停对齐按钮时的预告（「点『左对齐』后 2# 空压机 会左移 18」）：names = { id: 名字 }；挪得最多的那台写出来，其余写「等 N 台」 */
export function preview(bs, kind, names = {}) {
  const a = ALIGNS.find((x) => x.k === kind), d = DISTS.find((x) => x.k === kind)
  const to = a ? align(bs, kind) : d ? distribute(bs, kind) : {}
  const moves = Object.entries(to).map(([id, p]) => { const b = bs.find((x) => x.id === id); return { id, dx: p[0] - r(b.x), dy: p[1] - r(b.y) } })
  const label = (a || d)?.label
  if (!moves.length) return `已经${d ? '等距' : label}了，点了不会变`
  const m = moves.reduce((p, q) => (Math.abs(q.dx) + Math.abs(q.dy) > Math.abs(p.dx) + Math.abs(p.dy) ? q : p))
  const dir = [m.dx && `${m.dx > 0 ? '右' : '左'}移 ${Math.abs(m.dx)}`, m.dy && `${m.dy > 0 ? '下' : '上'}移 ${Math.abs(m.dy)}`].filter(Boolean).join('、')
  return `点「${label}」后 ${names[m.id] || m.id} 会${dir}${moves.length > 1 ? `，另有 ${moves.length - 1} 台跟着挪` : ''}`
}
