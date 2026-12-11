// 孪生图编辑器 E2：画布视窗的几何（编辑器设计 §3.2）。视窗 v = { x, y, z }：画布左上角对着图上的 (x, y)，z 是缩放（1 = 100%）。
// 渲染器的 viewBox = [x, y, 画布宽 / z, 画布高 / z]，所以缩放、平移只改这三个数，叠加层和图同一套坐标。
export const ZMIN = 0.25, ZMAX = 4
export const clampZ = (z) => Math.min(ZMAX, Math.max(ZMIN, z))
/** 画布上的点（相对画布左上角的 px）→ 图上的坐标 */
export const toGraph = (v, sx, sy) => [v.x + sx / v.z, v.y + sy / v.z]
/** 以画布上的点 (sx, sy) 为中心缩放到 z：这个点下面的图坐标不变（⌘ + 滚轮 / 捏合以鼠标为中心） */
export function zoomAt(v, z, sx, sy) {
  const k = clampZ(z), [gx, gy] = toGraph(v, sx, sy)
  return { x: gx - sx / k, y: gy - sy / k, z: k }
}
/** 适应窗口：整幅 f = { x, y, w, h } 居中放进 w × h 的画布，四周留 pad，最大 100%（小图不放大） */
export function fitView(f, w, h, pad = 40) {
  const z = clampZ(Math.min((w - 2 * pad) / f.w, (h - 2 * pad) / f.h, 1))
  return { x: f.x + f.w / 2 - w / 2 / z, y: f.y + f.h / 2 - h / 2 / z, z }
}
/** 吸附后的坐标取整：snap.js 等间距可能给半像素，moveNode 存的是 Math.round；拖动中画的位置和松开后存的必须是同一个数 */
export const rnd = (v) => Math.round(v) + 0   // + 0：不出 -0
/** 编辑器里未摆放的设备不在图上（视觉稿 m1-main）：去掉连着它们的管道（工艺连线 links 和拓扑管道），设备照画在未摆放框里 */
export function dropPipes(L, ids) {
  if (!L || !ids.size) return L
  const keep = (a, b) => !ids.has(a) && !ids.has(b)
  return { ...L, ...(L.links && { links: L.links.filter(([a, b]) => keep(a, b)) }),
    ...(L.topology?.pipes && { topology: { ...L.topology, pipes: L.topology.pipes.filter((p) => keep(p.a?.[0], p.b?.[0])) } }) }
}
/** 和 b 相交的占位（中心 + 宽高，贴边不算）：拖动中的重叠提示、对齐线文字避让用 */
export const overlaps = (b, others) => others.filter((o) => Math.abs(o.x - b.x) < (o.w + b.w) / 2 - 0.5 && Math.abs(o.y - b.y) < (o.h + b.h) / 2 - 0.5)
/** 对齐线文字放哪（编辑器拖动中）：候选 cands [{ x, y, a }]（a = text-anchor，y 是基线），文字框 w × h（已含左右留白）。
 *  挑压到东西最少的那个：rects（设备占位、坐标小黑条，中心 + 宽高）、segs（管道的横竖线段 [[x1, y1], [x2, y2]]）各算 1，一样少取前面的。
 *  都压到东西时 clear = false：画成带底色的小胶囊，照样读得清 */
export function placeLabel(cands, w, h, rects, segs = []) {
  const boxOf = (c) => ({ x: c.a === 'start' ? c.x + w / 2 - h / 3 : c.a === 'end' ? c.x - w / 2 + h / 3 : c.x, y: c.y - h * 0.32, w, h })
  const hitSeg = (b, [[x1, y1], [x2, y2]]) => Math.max(x1, x2) > b.x - b.w / 2 && Math.min(x1, x2) < b.x + b.w / 2 && Math.max(y1, y2) > b.y - b.h / 2 && Math.min(y1, y2) < b.y + b.h / 2
  const n = (c) => { const b = boxOf(c); return overlaps(b, rects).length + segs.filter((s) => hitSeg(b, s)).length }
  const best = cands.map((c) => ({ ...c, n: n(c) })).reduce((m, c) => (c.n < m.n ? c : m))
  return { ...best, box: boxOf(best), clear: best.n === 0 }
}
