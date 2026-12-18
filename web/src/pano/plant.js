// 联合厂房的外壳：外墙、前后敞开的厂内通道、跨之间带大门的内墙、双坡屋面和屋脊气楼。尺寸全部读 layout/yanmar.js。
import * as THREE from 'three'
import { wallQuad, walls, flat, box, band, Batch } from './geo.js'
import { BUILDINGS, THROUGH, halls, axisZ, openHall, frontDoors } from './layout/yanmar.js'

const P = BUILDINGS.find((b) => b.kind === 'plant'), DOOR = { w: 6, h: 5 }, WIN = { w: 6, low: [1.4, 3], high: [7.2, 8.6] }

/** 留门洞的墙：沿 a→b（[x, z]），法线朝前进方向的左侧；holes = [{ s: 离 a 多远, w, h }]，按 s 从小到大 */
export function holed(a, b, y1, holes = [], sv = 4) {
  const L = Math.hypot(b[0] - a[0], b[1] - a[1]), at = (s) => [a[0] + (b[0] - a[0]) * s / L, a[1] + (b[1] - a[1]) * s / L], out = []
  const add = (s0, s1, y0) => { if (s1 > s0 + 0.01 && y1 > y0 + 0.01) out.push(wallQuad(...at(s0), ...at(s1), y0, y1, 4, sv, s0)) }
  let s = 0
  for (const h of holes) { add(s, h.s, 0); add(h.s, h.s + h.w, h.h); s = h.s + h.w }
  add(s, L, 0)
  return out
}

/** 外墙、内墙、门窗 */
export function plantWalls(B, M, winMat) {
  const [x0, x1, z0, z1] = P.rect, h = P.h, top = h + P.parapet, T = 0.35
  // 外墙：外皮、内皮、勒脚；通道那跨前后开大洞
  const L = x1 - x0, cut = { s: THROUGH.rect[0] + 0.5 - x0, w: THROUGH.rect[1] - THROUGH.rect[0] - 1, h: THROUGH.h }, back = { ...cut, s: L - cut.s - cut.w }
  B.add(M.wall, ...holed([x0, z1], [x1, z1], h, [cut]), ...holed([x1, z0], [x0, z0], h, [back]), wallQuad(x0, z0, x0, z1, 0, h), wallQuad(x1, z1, x1, z0, 0, h))
  B.add(M.inner, ...holed([x1, z1 - T], [x0, z1 - T], h, [back], h), ...holed([x0, z0 + T], [x1, z0 + T], h, [cut], h), wallQuad(x0 + T, z1, x0 + T, z0, 0, h, 4, h), wallQuad(x1 - T, z0, x1 - T, z1, 0, h, 4, h))
  B.add(M.concrete, ...holed([x0, z1 + 0.05], [x1, z1 + 0.05], 0.8, [cut]), ...holed([x1, z0 - 0.05], [x0, z0 - 0.05], 0.8, [back]), wallQuad(x0 - 0.05, z0, x0 - 0.05, z1, 0, 0.8), wallQuad(x1 + 0.05, z1, x1 + 0.05, z0, 0, 0.8))
  // 女儿墙一圈 + 压顶
  B.add(M.trim, ...walls([x0 - 0.3, x1 + 0.3, z0 - 0.3, z1 + 0.3], h, top))
  B.add(M.inner, wallQuad(x1 - T, z1 - T, x0 + T, z1 - T, h, top), wallQuad(x0 + T, z0 + T, x1 - T, z0 + T, h, top), wallQuad(x0 + T, z1 - T, x0 + T, z0 + T, h, top), wallQuad(x1 - T, z0 + T, x1 - T, z1 - T, h, top))
  for (const r of [[x0 - 0.3, x1 + 0.3, z0 - 0.3, z0 + T], [x0 - 0.3, x1 + 0.3, z1 - T, z1 + 0.3], [x0 - 0.3, x0 + T, z0, z1], [x1 - T, x1 + 0.3, z0, z1]]) B.add(M.trimLight, flat(r, top, 4))
  // 每跨山墙：一个大门（门上小雨棚、坡道），旁边一段低窗，上面两段高窗
  halls(P).forEach(([a], i) => {
    if (openHall(P, a)) return
    const door = frontDoors(P).find((d) => d.x > a && d.x < a + 23), dx = door.x
    for (const [z, s] of [[z1, 1], [z0, -1]]) {
      const win = (xa, y0, y1, lit, k) => B.add(winMat(i + k, lit), s > 0 ? band(xa, z, xa + WIN.w, z, y0, y1) : band(xa + WIN.w, z, xa, z, y0, y1))
      B.add(s > 0 && door.open ? M.doorOpen : M.door, box(DOOR.w, DOOR.h, 0.2, dx, DOOR.h / 2, z + s * 0.1))
      B.add(M.trim, box(DOOR.w + 0.8, 0.25, 0.35, dx, DOOR.h + 0.12, z + s * 0.2), ...[-1, 1].map((e) => box(0.25, DOOR.h, 0.35, dx + e * (DOOR.w / 2 + 0.12), DOOR.h / 2, z + s * 0.2)))
      B.add(M.trimLight, box(DOOR.w + 1.4, 0.18, 2.2, dx, DOOR.h + 0.5, z + s * 1.1)); B.add(M.concrete, box(DOOR.w + 0.6, 0.1, 2.4, dx, 0.05, z + s * 1.2))
      win(a + 13, ...WIN.low, 0.85, s > 0 ? 0 : 50)
      if (i || s < 0) { win(a + 4, ...WIN.high, 0.75, 100); win(a + 13, ...WIN.high, 0.75, 130) } // 第一跨正面上方是红色 V 标
    }
  })
  // 跨之间的内墙：两面都有皮，隔几个柱距一个推拉大门（门扇推开停在旁边）；朝外那面有窗
  const bay = (z1 - z0) / P.bays
  for (const { x, out } of P.inner) {
    const hole = P.doors.map((d) => ({ s: (d + 0.5) * bay - DOOR.w / 2, ...DOOR })), rev = hole.map((q) => ({ ...q, s: z1 - z0 - q.s - q.w })).reverse()
    // 朝 -x 的面沿 z0→z1 走，朝 +x 的面沿 z1→z0 走
    B.add(out < 0 ? M.wall : M.inner, ...holed([x - 0.12, z0], [x - 0.12, z1], h, hole, out < 0 ? 4 : h)); B.add(out > 0 ? M.wall : M.inner, ...holed([x + 0.12, z1], [x + 0.12, z0], h, rev, out > 0 ? 4 : h))
    for (let i = 0; i < P.bays; i++) {
      const za = z0 + i * bay + (bay - WIN.w) / 2, zb = za + WIN.w, X = x + out * 0.12, win = (y0, y1, k) => B.add(winMat(i + k, 0.8), out < 0 ? band(X, za, X, zb, y0, y1) : band(X, zb, X, za, y0, y1))
      win(...WIN.high, 100)
      if (!P.doors.includes(i)) win(...WIN.low, 0)
      else { const zc = z0 + (i + 0.5) * bay; B.add(M.trim, box(0.4, 0.25, DOOR.w + 0.5, x, DOOR.h + 0.1, zc), ...[-1, 1].map((e) => box(0.4, DOOR.h, 0.2, x, DOOR.h / 2, zc + e * DOOR.w / 2))); B.add(M.door, box(0.1, DOOR.h, DOOR.w, X + out * 0.12, DOOR.h / 2, zc + DOOR.w)) }
    }
  }
  // 右端外墙：窗和大门；通道顶下的灯
  for (let i = 0; i < P.bays; i++) {
    const z = axisZ(P, i), zc = z + bay / 2
    B.add(winMat(i + 60, 0.6), band(x1, zc + WIN.w / 2, x1, zc - WIN.w / 2, ...WIN.high))
    if (P.doors.includes(i)) B.add(M.door, box(0.2, DOOR.h, DOOR.w, x1 + 0.1, DOOR.h / 2, zc)), B.add(M.trim, box(0.35, 0.25, DOOR.w + 0.8, x1 + 0.2, DOOR.h + 0.12, zc))
    for (const [a, c] of halls(P)) if (openHall(P, a)) for (const t of [0.25, 0.75]) B.add(M.lampCool, box(0.5, 0.12, 1.3, a + (c - a) * t, h - 0.9, zc))
  }
}

/** 斜的屋面板：x 从 xa 到 xb，高从 ya 到 yb；贴图按米 / s */
function slope(xa, xb, ya, yb, za, zb, s = 20) {
  const g = flat([xa, xb, za, zb], 0, s), p = g.attributes.position
  for (let i = 0; i < p.count; i++) p.setY(i, ya + (yb - ya) * (p.getX(i) - xa) / (xb - xa))
  g.computeVertexNormals()
  return g
}

/** 主厂房屋面：按车间分区拆开，揭顶时按区淡出。返回 { group, zones: Map(id → Group) } */
export function plantRoof(M0) {
  const [, x1, z0, z1] = P.rect, h = P.h + 0.1, mo = P.monitor, za = axisZ(P, mo.inset), zb = axisZ(P, P.bays - mo.inset)
  const group = new THREE.Group(), zones = new Map(); group.name = 'mainRoof'
  for (const zn of P.zones) {
    // 每区一套材质副本：揭顶时单独淡出（贴图共用）
    const B = new Batch(), M = Object.fromEntries(['pv', 'roof', 'skylight', 'trimLight'].map((k) => [k, M0[k].clone()]))
    for (const [a, c] of halls(P).filter(([x]) => x >= zn.x[0] && x < zn.x[1])) {
      const m = (a + c) / 2, w = mo.width / 2, up = h + (m - a) * P.slope
      if (c === x1) { B.add(M.roof, slope(a, c, h + 0.5, h, z0, z1, 8)); continue } // 最右一跨：单坡，没有气楼，不铺光伏
      B.add(M.pv, slope(a, m, h, up, z0, z1), slope(m, c, up, h, z0, z1))
      // 屋脊气楼：两侧下面一条百叶、上面一条透光板，双坡小屋面挑出 0.4 m
      const y0 = h + (m - w - a) * P.slope, y1 = y0 + mo.rise - 0.2, yt = y0 + mo.rise, g0 = y0 + 0.5, g1 = y1 - 0.25
      for (const [p, q] of [[y0, g0], [g1, y1]]) B.add(M.trimLight, wallQuad(m - w, za, m - w, zb, p, q), wallQuad(m + w, zb, m + w, za, p, q))
      B.add(M.skylight, wallQuad(m - w, za, m - w, zb, g0, g1), wallQuad(m + w, zb, m + w, za, g0, g1))
      B.add(M.trimLight, wallQuad(m - w, zb, m + w, zb, y0, y1), wallQuad(m + w, za, m - w, za, y0, y1))
      B.add(M.roof, slope(m - w - 0.4, m, y1, yt, za - 0.4, zb + 0.4, 8), slope(m, m + w + 0.4, yt, y1, za - 0.4, zb + 0.4, 8))
    }
    const g = B.build('roof-' + zn.id)
    g.userData.zone = zn.id; g.userData.mats = Object.values(M)
    zones.set(zn.id, g); group.add(g)
  }
  return { group, zones }
}
