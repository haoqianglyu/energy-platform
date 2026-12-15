// 孪生图编辑器 F3：管道拐点（编辑器设计 §4.2「走线」）。都是纯函数：折线 [[x, y], …]（含两头），不改入参，结果只有横竖线段。
// 存在 views.2d.pipes[管道 id]；没动过拐点的管道不存、照旧自动走线（twin/ports.js routes2D）。
const same = (a, b) => a[0] === b[0] && a[1] === b[1]
const horiz = (a, b) => a[1] === b[1]
export const isOrtho = (pts) => pts.length > 1 && pts.every((q, i) => !i || q[0] === pts[i - 1][0] || q[1] === pts[i - 1][1])
/** 去掉重复的点和同一条直线上的中间点（折回去的也并掉） */
export function tidy(pts) {
  const out = []
  for (const q of pts) {
    if (out.length && same(out[out.length - 1], q)) continue
    while (out.length > 1) {
      const [a, b] = out.slice(-2)
      if ((a[0] === b[0] && b[0] === q[0]) || (a[1] === b[1] && b[1] === q[1])) out.pop()
      else break
    }
    if (!out.length || !same(out[out.length - 1], q)) out.push([q[0], q[1]])
  }
  return out
}
const len = (pts) => pts.reduce((s, q, i) => (i ? s + Math.abs(q[0] - pts[i - 1][0]) + Math.abs(q[1] - pts[i - 1][1]) : 0), 0)

// 两头进出设备的方向 [起点 x, y, 终点 x, y]（正负号）；改完方向变了 = 线倒着插回设备里
const dirs = (p) => [p[0], p[1], p[p.length - 2], p[p.length - 1]].reduce((o, q, i, a) => (i % 2 ? [...o, Math.sign(q[0] - a[i - 1][0]), Math.sign(q[1] - a[i - 1][1])] : o), [])
const sameDirs = (p, q) => p.length > 1 && q.length > 1 && String(dirs(p)) === String(dirs(q))
const STUB = 8   // 接口外面至少留这么长一截直管

/** 拖第 i 个拐点到 [x, y]：前后两段跟着平移，拖不过接口（线不倒插回设备）。挨着的是管道的头（接口上，不能动）时，在那一段中间补一个台阶，线还是横平竖直 */
export function moveBend(pts, i, [x, y]) {
  if (i <= 0 || i >= pts.length - 1) return pts.map((q) => [...q])
  const last = pts.length - 1, q = [x, y]
  const keep = (e, n) => {   // e：接口，n：它外面第一个拐点；那一段沿 k 轴，留在接口朝外的一侧
    const k = horiz(e, n) ? 0 : 1, s = Math.sign(n[k] - e[k]), m = Math.min(STUB, Math.abs(n[k] - e[k]))
    if ((q[k] - e[k]) * s < m) q[k] = e[k] + s * m
  }
  if (i <= 2) keep(pts[0], pts[1])
  if (i >= last - 2) keep(pts[last], pts[last - 1])
  ;[x, y] = q
  const side = (k, end) => {   // k：挨着的那个点；返回从 k 到 q 之间要画的点（不含 q）
    const n = pts[k]
    if (horiz(n, pts[i])) {
      if (!end) return [[n[0], y]]
      const m = Math.round((n[0] + x) / 2)
      return n[1] === y ? [n] : [n, [m, n[1]], [m, y]]
    }
    if (!end) return [[x, n[1]]]
    const m = Math.round((n[1] + y) / 2)
    return n[0] === x ? [n] : [n, [n[0], m], [x, m]]
  }
  const out = tidy([...pts.slice(0, i - 1), ...side(i - 1, i - 1 === 0), q, ...side(i + 1, i + 1 === last).reverse(), ...pts.slice(i + 2)])
  return sameDirs(out, pts) ? out : pts.map((p) => [...p])
}

const BUMP = 40, MIN = 24
/** 双击管道某处加拐点：那一段在点的地方拱出一个小台阶（离开原线 40，宽最多 60），四个角都能再拖。那一段太短（< 24）加不下 → null */
export function addBend(pts, [x, y]) {
  let best = null
  for (let i = 1; i < pts.length; i++) {
    const [a, b] = [pts[i - 1], pts[i]], cx = Math.max(Math.min(a[0], b[0]), Math.min(Math.max(a[0], b[0]), x)), cy = Math.max(Math.min(a[1], b[1]), Math.min(Math.max(a[1], b[1]), y))
    const d = Math.hypot(cx - x, cy - y)
    if (!best || d < best.d) best = { d, i }
  }
  if (!best) return null
  const { i } = best, [a, b] = [pts[i - 1], pts[i]], k = horiz(a, b) ? 0 : 1, L = Math.abs(b[k] - a[k])
  if (L < MIN) return null
  const s = Math.sign(b[k] - a[k]), w = Math.min(30, Math.floor(L / 4)), c = Math.max(Math.min(a[k], b[k]) + w + 1, Math.min(Math.max(a[k], b[k]) - w - 1, Math.round(k ? y : x)))
  const p = (along, off) => (k ? [a[0] + off, along] : [along, a[1] + off])
  return tidy([...pts.slice(0, i), p(c - s * w, 0), p(c - s * w, -BUMP), p(c + s * w, -BUMP), p(c + s * w, 0), ...pts.slice(i)])
}

/** 删第 i 个拐点：连同挨着的一个一起去掉，再用最少的弯接上（弯数一样取短的）。两头进出设备的方向不变；做不到 → null（回到自动走线） */
export function removeBend(pts, i) {
  const last = pts.length - 1
  if (i <= 0 || i >= last) return null
  const cand = []
  for (const s of [i - 1, i]) {
    if (s < 1 || s + 1 >= last) continue
    const a = pts[s - 1], b = pts[s + 2]
    for (const c of [[b[0], a[1]], [a[0], b[1]]]) cand.push(tidy([...pts.slice(0, s), c, ...pts.slice(s + 2)]))
  }
  const best = cand.filter((p) => p.length < pts.length && sameDirs(p, pts)).sort((p, q) => p.length - q.length || len(p) - len(q))[0]
  return best || null
}

/** 两头的设备挪了（da / db：起点、终点那台挪了多少）：只调靠近设备的那一段，中间的拐点留着。
 *  两头一起挪了同样多 → 整根平移。保不住（直管错开了又放不下台阶、靠近设备的那一段会倒着插回设备里或缩没了）→ null（回到自动走线） */
export function followEnds(pts, da, db) {
  if (!da[0] && !da[1] && !db[0] && !db[1]) return pts
  if (!isOrtho(pts)) return null
  if (same(da, db)) return pts.map(([x, y]) => [x + da[0], y + da[1]])
  const n = pts.length, out = pts.map((q) => [...q])
  out[0] = [pts[0][0] + da[0], pts[0][1] + da[1]]
  out[n - 1] = [pts[n - 1][0] + db[0], pts[n - 1][1] + db[1]]
  if (n === 2) {   // 直管：还在一条线上就跟着伸缩；错开了在正中补一个台阶，两头仍从原来的地方、朝原来的方向进出（手画图的竖管靠这个，F5）
    const k = horiz(pts[0], pts[1]) ? 0 : 1, s = Math.sign(pts[1][k] - pts[0][k]), L = (out[1][k] - out[0][k]) * s
    if (isOrtho(out) && out[0][1 - k] === out[1][1 - k]) return L > 0 ? out : null
    if (L < 2 * STUB) return null   // 两头离得太近或者倒过来了，放不下台阶
    const m = Math.round((out[0][k] + out[1][k]) / 2), at = (q) => (k ? [q[0], m] : [m, q[1]])
    return [out[0], at(out[0]), at(out[1]), out[1]]
  }
  const k0 = horiz(pts[0], pts[1]) ? 1 : 0, k1 = horiz(pts[n - 2], pts[n - 1]) ? 1 : 0
  out[1][k0] = out[0][k0]; out[n - 2][k1] = out[n - 1][k1]
  if (!isOrtho(out)) return null
  const dir = (p, i, k) => Math.sign(p[i + 1][1 - k] - p[i][1 - k])
  if (dir(out, 0, k0) !== dir(pts, 0, k0) || dir(out, n - 2, k1) !== dir(pts, n - 2, k1)) return null
  const r = tidy(out)   // 中间段缩没了的（U 形管）并完再查一次
  return sameDirs(r, pts) ? r : null
}

/** 存了折线的管道跟着设备走：before / after 是挪之前、之后的坐标 { 设备 id: [x, y] }，ends：{ 管道 id: [起点设备, 终点设备] }。
 *  返回 { pipes, lost: 保不住、退回自动的管道 id }；两头都没动的、认不出两头的原样 */
export function followPipes(pipes, ends, before, after) {
  const out = {}, lost = []
  const d = (id) => (before[id] && after[id] ? [after[id][0] - before[id][0], after[id][1] - before[id][1]] : [0, 0])
  for (const [id, pts] of Object.entries(pipes || {})) {
    const e = ends[id], p = e && Array.isArray(pts) ? followEnds(pts, d(e[0]), d(e[1])) : pts
    if (p) out[id] = p
    else lost.push(id)
  }
  return { pipes: out, lost }
}
