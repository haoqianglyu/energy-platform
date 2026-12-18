// 能源全景 3/5：厂区建得出来、主要设施都挂进场景；10 条屋脊气楼逐条建了；屋面按车间分区（id 和布局里的车间一一对应，舞台揭顶时按 id 取）；释放干净、能再建。
import { test, expect, vi } from 'vitest'
import { installCanvas } from './pano-canvas.js'

installCanvas()
const THREE = await import('three')
const { buildSite } = await import('../src/pano/site.js')
const { lampPoints, parkingSlots } = await import('../src/pano/ground.js')
const { BUILDINGS, YARD, PARKING, SITE, GATES, COURT, THROUGH, halls, axisZ, frontDoors, inPoly, edgeX } = await import('../src/pano/layout/yanmar.js')
const main = BUILDINGS.find((b) => b.kind === 'plant')

/** 一队车里每台的 { kind, m 矩阵 } */
const carMats = (g) => [...g.userData.kinds].flatMap(([kind, { meshes }]) => Array.from({ length: meshes.paint.count }, (_, i) => { const m = new THREE.Matrix4(); meshes.paint.getMatrixAt(i, m); return { kind, m } }))

test('屋面分区 = 布局里的车间，每区有自己的材质副本（揭顶单独淡出），10 条屋脊气楼都在', () => {
  const s = buildSite({ hi: false })
  expect([...s.mainRoof.zones.keys()]).toEqual(main.zones.map((z) => z.id))
  const seen = new Set()
  for (const g of s.mainRoof.zones.values()) {
    expect(g.userData.mats.length).toBeGreaterThan(0)
    for (const m of g.userData.mats) { expect(seen.has(m), '两个区共用了一份材质').toBe(false); seen.add(m) }
  }
  // 气楼：除最右一跨外每跨屋脊上一条，两侧透光板在屋脊 ± 宽/2，两头各空一个柱距
  const mo = main.monitor, at = []
  for (const g of s.mainRoof.zones.values()) g.traverse((o) => { if (o.isMesh && o.material === g.userData.mats[2]) { const p = o.geometry.attributes.position; for (let i = 0; i < p.count; i++) at.push([p.getX(i), p.getY(i), p.getZ(i)]) } })
  const hs = halls(main).slice(0, -1), hit = (x, z) => at.some(([a, , c]) => Math.abs(a - x) < 0.01 && Math.abs(c - z) < 0.01)
  expect(hs.length).toBe(10)
  for (const [a, c] of hs) for (const e of [-1, 1]) for (const i of [mo.inset, main.bays - mo.inset]) expect(hit((a + c) / 2 + e * mo.width / 2, axisZ(main, i)), `跨 ${a} 的气楼`).toBe(true)
  // 整个屋面（含气楼顶）：最低就在檐口、最高不超过檐口以上 3 m，气楼顶比那跨坡屋面的屋脊还高
  const pts = []; for (const g of s.mainRoof.zones.values()) g.traverse((o) => { if (o.isMesh) { const p = o.geometry.attributes.position; for (let i = 0; i < p.count; i++) pts.push([p.getX(i), p.getY(i)]) } })
  const ys = pts.map((q) => q[1]); expect(Math.min(...ys)).toBeGreaterThanOrEqual(main.h); expect(Math.max(...ys)).toBeLessThan(main.h + 3)
  for (const [a, c] of hs) { const m = (a + c) / 2; expect(Math.max(...pts.filter(([x]) => Math.abs(x - m) < 0.01).map((q) => q[1])), `跨 ${a} 气楼顶`).toBeGreaterThan(main.h + (c - a) / 2 * main.slope + 0.8) }
  // 11 跨都是双坡：往下打射线，屋脊两侧等距处一样高、都比檐口高，越靠屋脊越高（避开气楼，量前后两头）
  const ray = new THREE.Raycaster(), top = (x) => { ray.set(new THREE.Vector3(x, 60, axisZ(main, 0) + 2), new THREE.Vector3(0, -1, 0)); return ray.intersectObject(s.mainRoof.group, true)[0].point.y }
  s.mainRoof.group.updateMatrixWorld(true); expect(halls(main).length).toBe(11)
  for (const [a, c] of halls(main)) { const m = (a + c) / 2, y = [2, 6, 10].map((d) => [top(a + d), top(c - d)]); for (const [l, r] of y) expect(l, `跨 ${a} 左右对称`).toBeCloseTo(r, 3); expect(y[0][0] < y[1][0] && y[1][0] < y[2][0] && y[2][0] < top(m - 0.05), `跨 ${a} 双坡`).toBe(true) }
  expect(s.mainRoof.group.children.length).toBe(main.zones.length)
  s.dispose()
})

test('厂区设施都挂进了场景：建筑、屋面、标识、堆场、邻厂、高架、城区、路灯（每盏一根杆）、光晕、停车场的车', () => {
  const s = buildSite({ hi: false })
  for (const n of ['ground', 'buildings', 'mainRoof', 'yard', 'neighbors', 'elevated', 'city', 'halos']) expect(s.root.getObjectByName(n), n).toBeTruthy()
  expect(s.root.getObjectByName('lamp-poles').count).toBe(lampPoints().length)
  // 标识（含山墙红色 V 标）、车流、行道树：各自挂进场景且不空
  const signs = s.root.getObjectByName('signs'); let signMeshes = 0; signs.traverse((o) => { if (o.isMesh) signMeshes++ })
  expect(signMeshes, '标识').toBeGreaterThan(0)
  let lights = 0; s.root.getObjectByName('traffic').traverse((o) => { if (o.isPoints) lights += o.geometry.attributes.position.count })
  expect(lights, '车流（车灯光点）').toBeGreaterThan(40)
  expect(s.root.getObjectByName('trees').count, '行道树').toBeGreaterThan(20)
  // 合并过的组也核内容：每栋建筑的两个对角、光伏车棚的两个对角都有顶点（删掉哪栋都会红）
  const corners = (name) => { const pts = []; s.root.getObjectByName(name).traverse((o) => { if (o.isMesh && !o.isInstancedMesh) { const p = o.geometry.attributes.position; for (let i = 0; i < p.count; i++) pts.push([p.getX(i), p.getZ(i)]) } }); return pts }
  const has = (pts, x, z) => pts.some(([a, b]) => Math.abs(a - x) < 0.6 && Math.abs(b - z) < 0.6)
  const bp = corners('buildings')
  for (const b of BUILDINGS) { const [x0, x1, z0, z1] = b.rect; expect(has(bp, x0, z0) && has(bp, x1, z1), `建筑 ${b.id}`).toBe(true) }
  const yp = corners('yard'), [cx0, cx1, cz0, cz1] = PARKING.carport
  expect(has(yp, cx0, cz0) && has(yp, cx1, cz1), '光伏车棚').toBe(true)
  // 围墙四角 + 沿街第一段栏杆的端点；每个门的雨棚两角；篮球场围网两角和两个篮圈；红色 V 标 4 块；每棵树都有树干
  const yp3 = []; s.root.getObjectByName('yard').traverse((o) => { if (o.isMesh) { const p = o.geometry.attributes.position; for (let i = 0; i < p.count; i++) yp3.push([p.getX(i), p.getY(i), p.getZ(i)]) } })
  const has3 = (x, y, z, t = 0.1) => yp3.some(([a, b, c]) => Math.abs(a - x) < t && Math.abs(b - y) < t && Math.abs(c - z) < t)
  const bz1 = SITE.bounds[3]
  for (const [x, z] of SITE.poly) expect(has(yp, x, z), `围墙角 ${x},${z}`).toBe(true)
  const firstCut = Math.min(...GATES.map((g) => g.x - g.w / 2))
  expect(has3(firstCut, 2.3, bz1), '沿街栏杆（顶边）').toBe(true)
  for (const g of GATES) expect(has3(g.x + g.w / 2, 1.45, bz1 - 0.15) && has3(g.x - g.w / 2 + 0.5, 1, bz1 - 1.5, 0.3), `门 ${g.id}：伸缩门、道闸`).toBe(true)
  const [k0, k1, kz0, kz1] = COURT.rect, kcx = (k0 + k1) / 2, kcz = (kz0 + kz1) / 2
  expect(has3(k0, 3.5, kz0) && has3(k1, 3.5, kz1), '篮球场围网（顶边）').toBe(true)
  for (const x of [kcx - 13.45, kcx + 13.45]) expect(has3(x - 0.25, 3.05, kcz, 0.05) || has3(x + 0.25, 3.05, kcz, 0.05), `篮圈 x=${x}`).toBe(true)
  let vLogos = 0; signs.traverse((o) => { if (o.isMesh && o.material.emissive?.getHex() === 0xff2020) vLogos++ })
  expect(vLogos, '红色 V 标').toBe(4)
  expect(s.root.getObjectByName('trunks').count, '树干').toBe(s.root.getObjectByName('trees').count)
  const slots = parkingSlots().length
  expect(slots).toBeGreaterThan(200)
  expect(carMats(s.root.getObjectByName('cars')).length).toBeGreaterThan(slots * 0.5)
  s.dispose()
})

test('成品场：每种车都有一排，实例总数 = 布局里的车位数减去随机空位（空位不超过 15%）', () => {
  const s = buildSite({ hi: false })
  const want = {}; for (const r of YARD.rows) want[r.kind] = (want[r.kind] || 0) + r.n
  for (const [kind, n] of Object.entries(want)) {
    const g = s.root.getObjectByName('yard-' + kind)
    expect(g, kind).toBeTruthy()
    const c = g.children[0].count
    expect(c).toBeLessThanOrEqual(n); expect(c).toBeGreaterThan(n * 0.85)
  }
  s.dispose()
})

test('dispose：几何体、材质（含各区副本）都放掉；放完能再建一次', () => {
  const s = buildSite({ hi: false })
  const zoneMat = [...s.mainRoof.zones.values()][0].userData.mats[0]
  const spy = vi.spyOn(zoneMat, 'dispose')
  let geo = null; s.root.traverse((o) => { if (!geo && o.isMesh) geo = o.geometry })
  const gspy = vi.spyOn(geo, 'dispose')
  s.dispose()
  expect(spy).toHaveBeenCalled(); expect(gspy).toHaveBeenCalled()
  const again = buildSite({ hi: false })
  expect(again.mainRoof.zones.size).toBe(main.zones.length)
  again.dispose()
})

test('高架：路面贴车道线、灯光池按灯距平铺；隔离墩、每跨双柱桥墩和盖梁；每 30 m 一根双臂路灯，灯头在光池正上方；8 条对向车道', async () => {
  const { ELEVATED } = await import('../src/pano/layout/yanmar.js')
  const { DECK_TILE, DECK_LAMP, DECK_LANES } = await import('../src/pano/site.js')
  const { opsOf } = await import('./pano-canvas.js')
  const s = buildSite({ hi: false })
  const { a, b, width, h } = ELEVATED, dx = b[0] - a[0], dz = b[1] - a[1], len = Math.hypot(dx, dz), ux = dx / len, uz = dz / len, nx = uz, nz = -ux
  const el = s.root.getObjectByName('elevated')
  // 局部坐标：沿路距离（从 a 起）、横向偏移（和代码同一个法向）
  const loc = (x, z) => [(x - a[0]) * ux + (z - a[1]) * uz, (x - a[0]) * nx + (z - a[1]) * nz]
  const verts = (pred) => { const out = []; el.traverse((o) => { if (o.isMesh && pred(o.material)) { const p = o.geometry.attributes.position; for (let i = 0; i < p.count; i++) out.push([...loc(p.getX(i), p.getZ(i)), p.getY(i)]) } }); return out }
  const near = (pts, along, side, y, t = 0.3) => pts.some(([u, v, w]) => Math.abs(u - along) < t && Math.abs(v - side) < t && (y == null || Math.abs(w - y) < t))

  // 路面：两张图都按 30 m 一块平铺
  let road = null; el.traverse((o) => { if (o.isMesh && o.material.emissiveMap) road = o })
  expect(road, '路面').toBeTruthy()
  for (const t of [road.material.map, road.material.emissiveMap]) expect(t.repeat.y).toBeCloseTo(len / DECK_TILE, 5)
  // 颜色图：4 条实线 + 6 条虚线各 2 段（6 m 一段），横向位置对
  const cv = road.material.map.image, W = cv.width, H = cv.height, k = W / width, mid = width / 2
  const marks = opsOf(cv).filter((e) => e.op === 'fillRect' && /^rgba\(217,217,210,1\)$/.test(e.fill))
  const xsOf = (hh) => marks.filter((e) => Math.abs(e.args[3] - hh) < 1).map((e) => (e.args[0] + 1.5) / k).sort((p, q) => p - q)
  expect(xsOf(H)).toEqual([1, mid - 1, mid + 1, width - 1].map((x) => expect.closeTo(x, 3)))
  const dashes = xsOf(H * 6 / DECK_TILE)
  expect(dashes.length).toBe(12)
  for (const o of [4.75, 8.5, 12.25]) for (const x of [mid - o, mid + o]) expect(dashes.filter((d) => Math.abs(d - x) < 0.01).length, `虚线 ${x}`).toBe(2)
  // 发光图：两个光池，在贴图正中（沿路方向半个周期）、横向 ±DECK_LAMP
  const lv = road.material.emissiveMap.image, pools = opsOf(lv).filter((e) => e.op === 'radial')
  expect(pools.length).toBe(2)
  const lk = lv.width * 2 / width
  expect(pools.map((e) => e.args[0] / lk - mid).sort((p, q) => p - q)).toEqual([-DECK_LAMP, DECK_LAMP].map((x) => expect.closeTo(x, 3)))
  for (const e of pools) expect(e.args[1] / (lv.height * 2)).toBeCloseTo(0.5, 5)
  for (const e of pools) expect(opsOf(lv).some((o) => o.op === 'fillRect' && o.fill === e.gr), '光池画上了').toBe(true)

  // 中央隔离墩：两端都有顶面顶点（h + 1.6）
  const conc = verts((m) => !m.emissiveMap && m.color?.getHex() === 0x8c8e8b)
  for (const u of [0, len]) expect(near(conc, u, 0.3, h + 1.6, 0.05) && near(conc, u, -0.3, h + 1.6, 0.05), `隔离墩 ${u}`).toBe(true)
  // 桥墩：每一跨两根落地的柱子，柱顶有盖梁（底面 h - 2.15，横向 ±width*0.4）
  const spans = Math.round(len / 38)
  for (let i = 0; i <= spans; i++) {
    const u = len * i / spans
    for (const o of [-width / 4, width / 4]) expect(near(conc, u, o, 0, 1.3), `第 ${i} 个墩 ${o}`).toBe(true)
    for (const o of [-width * 0.4, width * 0.4]) expect(near(conc, u, o, h - 2.15, 1.35), `第 ${i} 个盖梁`).toBe(true)
  }

  // 路灯：数量、沿路每 30 m 居中、横向 ±DECK_LAMP（= 光池）；每盏有灯杆顶（中线 h+11.6）、灯臂外端、灯头
  const lp = s.root.getObjectByName('elevated-lamps').geometry.attributes.position
  expect(lp.count).toBe(2 * Math.floor(len / DECK_TILE))
  const poleV = verts((m) => m.metalness === 0.6 && m.color?.getHex() === 0x5a6066), headV = verts((m) => m.emissive?.getHex() === 0xffd9a8)
  const fromB = (u) => len - u
  for (let i = 0; i < lp.count; i++) {
    const [u, v] = loc(lp.getX(i), lp.getZ(i))
    const f = (fromB(u) - DECK_TILE / 2) / DECK_TILE
    expect(Math.abs(f - Math.round(f)), `灯 ${i} 沿路`).toBeLessThan(1e-3)
    expect(Math.abs(v)).toBeCloseTo(DECK_LAMP, 3); expect(lp.getY(i)).toBeGreaterThan(h + 10)
    expect(poleV.some(([pu, pv, pw]) => Math.abs(pu - u) < 0.25 && Math.abs(pv) < 0.25 && Math.abs(pw - (h + 11.6)) < 0.01), `灯 ${i} 杆`).toBe(true)
    expect(near(poleV, u, v, null, 0.1), `灯 ${i} 臂`).toBe(true)
    expect(near(headV, u, v, null, 0.6), `灯 ${i} 灯头`).toBe(true)
  }

  // 车流：高架 8 条车道，偏移各不相同，两侧各 4 条且方向相反
  const lanes = s.traffic.lanes.filter((L) => L.o[1] > h)
  expect(lanes.length).toBe(DECK_LANES.length)
  const offs = lanes.map((L) => loc(L.o[0], L.o[2])[1])
  expect(new Set(offs.map((o) => o.toFixed(2))).size).toBe(8)
  for (const sgn of [-1, 1]) { const side = lanes.filter((_, i) => Math.sign(offs[i]) === sgn); expect(side.length).toBe(4); expect(new Set(side.map((L) => L.dir)).size).toBe(1) }
  expect(lanes.filter((L) => L.dir === 1).length).toBe(4)
  for (const L of lanes) expect(L.n).toBe(12)
  // 释放：路面两张贴图、路面材质、路灯光晕都放掉
  const eh = s.root.getObjectByName('elevated-lamps')
  const spies = [road.material.map, road.material.emissiveMap, road.material, eh.geometry, eh.material].map((o) => vi.spyOn(o, 'dispose'))
  s.dispose()
  for (const sp of spies) expect(sp).toHaveBeenCalled()
})

test('「高架」机位：在按钮栏里，镜头在高架外侧（和厂区隔着高架），看向停车场', async () => {
  const { ELEVATED } = await import('../src/pano/layout/yanmar.js')
  const { SHOTS, SHOT_ORDER } = await import('../src/pano/shots.js')
  expect(SHOT_ORDER).toContain('elevated')
  const { a, b } = ELEVATED, side = ([x, , z]) => Math.sign((b[0] - a[0]) * (z - a[1]) - (b[1] - a[1]) * (x - a[0]))
  const sh = SHOTS.elevated
  expect(side(sh.pos)).not.toBe(side([0, 0, 0]))
  const [px0, px1, pz0, pz1] = [PARKING.poly[0][0], PARKING.poly[1][0], PARKING.poly[0][1], PARKING.poly[2][1]]
  expect(sh.target[0]).toBeGreaterThan(px0 - 10); expect(sh.target[0]).toBeLessThan(px1 + 10)
  expect(sh.target[2]).toBeGreaterThan(pz0 - 10); expect(sh.target[2]).toBeLessThan(pz1 + 10)
})

test('灯杆和树不立在厂内道路、建筑、篮球场里，也不挡门口', async () => {
  const { treePoints } = await import('../src/pano/site.js')
  const { ROADS, COURT } = await import('../src/pano/layout/yanmar.js')
  const rects = [...GATES.map((g) => [g.x - g.w / 2, g.x + g.w / 2, 99, SITE.street.z0]), ...ROADS, COURT.rect, ...BUILDINGS.map((b) => b.rect)]
  for (const [n, pts] of [['灯', lampPoints()], ['树', treePoints()]]) for (const p of pts) {
    const hit = rects.find(([a, b, c, d]) => p.x > a && p.x < b && p.z > c && p.z < d)
    expect(hit, `${n} ${p.x.toFixed(1)},${p.z.toFixed(1)}`).toBeUndefined()
  }
})

const DOORS = [0xe2b21c, 0x000000] // site.js 里关着的、开着的卷帘门
test('窗带、卷帘门不伸出墙角', () => {
  const s = buildSite({ hi: false }), out = new Set(); let n = 0
  s.root.getObjectByName('buildings').traverse((o) => {
    if (!o.isMesh || !(o.material.emissiveMap || DOORS.includes(o.material.color.getHex()))) return
    const p = o.geometry.attributes.position
    for (let i = 0; i < p.count; i++, n++) {
      const x = p.getX(i), z = p.getZ(i)
      // 贴着墙面的允许凸出 0.3 m，沿墙方向不能超出墙角
      if (!BUILDINGS.some(({ rect: [a, b, c, d] }) => (x >= a - 0.01 && x <= b + 0.01 && z >= c - 0.3 && z <= d + 0.3) || (z >= c - 0.01 && z <= d + 0.01 && x >= a - 0.3 && x <= b + 0.3))) out.add(`${x.toFixed(1)},${z.toFixed(1)}`)
    }
  })
  s.dispose()
  expect(n).toBeGreaterThan(500)
  expect([...out]).toEqual([])
})

test('装车区：平板车、叉车、人按实际模型量，不占道路、不碰灯杆，互不穿插', async () => {
  const { loadingBay } = await import('../src/pano/interior.js')
  const { ROADS } = await import('../src/pano/layout/yanmar.js')
  const g = loadingBay(); g.updateMatrixWorld(true)
  const boxes = ['truck', 'onBed', 'forklift', 'worker'].map((n) => [n, new THREE.Box3().setFromObject(g.getObjectByName(n), true)])
  for (const [n, b] of boxes) {
    expect(b.isEmpty(), n).toBe(false)
    for (const [x0, x1, z0, z1] of ROADS) expect(b.min.x < x1 && b.max.x > x0 && b.min.z < z1 && b.max.z > z0, `${n} 占了路 ${[x0, x1, z0, z1]}`).toBe(false)
    for (const p of lampPoints()) expect(p.x > b.min.x - 0.2 && p.x < b.max.x + 0.2 && p.z > b.min.z - 0.2 && p.z < b.max.z + 0.2, `${n} 碰到灯杆 ${p.x},${p.z}`).toBe(false)
  }
  for (const [a, b] of [[0, 2], [0, 3], [2, 3]]) expect(boxes[a][1].intersectsBox(boxes[b][1]), `${boxes[a][0]} 和 ${boxes[b][0]}`).toBe(false)
})

test('远处城市的楼不穿高架桥面', async () => {
  const { buildCity } = await import('../src/pano/city.js')
  const { ELEVATED: { a, b, width } } = await import('../src/pano/layout/yanmar.js')
  const c = buildCity(), m = new THREE.Matrix4(), len = Math.hypot(b[0] - a[0], b[1] - a[1]); let n = 0
  c.group.traverse((o) => {
    if (!o.isInstancedMesh || o.name !== 'city-boxes') return
    for (let i = 0; i < o.count; i++, n++) {
      o.getMatrixAt(i, m); const box = new THREE.Box3(new THREE.Vector3(-0.5, 0, -0.5), new THREE.Vector3(0.5, 1, 0.5)).applyMatrix4(m)
      const s = [[box.min.x, box.min.z], [box.max.x, box.min.z], [box.min.x, box.max.z], [box.max.x, box.max.z]].map(([x, z]) => ((x - a[0]) * (b[1] - a[1]) - (z - a[1]) * (b[0] - a[0])) / len)
      expect(Math.min(...s) < width / 2 && Math.max(...s) > -width / 2, `楼 ${box.min.x.toFixed(0)},${box.min.z.toFixed(0)}`).toBe(false)
    }
  })
  expect(n).toBeGreaterThan(50); c.dispose()
})

// 树：面数有上限（手机也要跑得动），树冠不穿进建筑，培训中心的大字和厂名牌不被树、灯杆挡住。
test('树：高低两档面数都在预算内，尺寸和 TREE 一致', async () => {
  const { crownGeometry, trunkGeometry, TREE } = await import('../src/pano/trees.js')
  const { treePoints } = await import('../src/pano/site.js')
  const tris = (g) => (g.index ? g.index.count : g.attributes.position.count) / 3, n = treePoints().length
  for (const [hi, cards, max] of [[true, 260, 200e3], [false, 90, 70e3]]) {
    const s = buildSite({ hi }), c = s.root.getObjectByName('trees'), t = s.root.getObjectByName('trunks')
    expect(tris(c.geometry), hi ? '高档' : '低档').toBe(tris(crownGeometry(cards, hi)))
    expect((tris(c.geometry) + tris(t.geometry)) * n, hi ? '高档' : '低档').toBeLessThan(max)
    expect(tris(t.geometry)).toBe(tris(trunkGeometry(hi)))
    // 叶簇片总面积：半透明边的片叠得越多，手机填充越重
    const P = c.geometry.attributes.position, v = (i) => new THREE.Vector3().fromBufferAttribute(P, i); let area = 0
    for (let i = 0; i < cards * 6; i += 3) area += new THREE.Triangle(v(i), v(i + 1), v(i + 2)).getArea()
    expect(area / (Math.PI * TREE.r ** 2), '每棵叶簇片总面积 ÷ 树冠投影').toBeLessThan(20)
    expect(c.material.alphaTest, '叶子要有透明边').toBeGreaterThan(0)
    const sh = { fragmentShader: THREE.ShaderLib.standard.fragmentShader }; c.material.onBeforeCompile(sh)
    expect(sh.fragmentShader, '背面不翻法线的改写没生效（three 升级改了这段？）').toContain('vec3 normal = normalize( vNormal );')
    const drop = vi.spyOn(c.material.map, 'dispose')
    c.geometry.computeBoundingBox(); const b = c.geometry.boundingBox
    expect(Math.abs(b.max.y - TREE.h)).toBeLessThan(1.2); expect(b.min.y, '树冠下面露出树干').toBeGreaterThan(2)
    for (const v of [b.max.x, -b.min.x, b.max.z, -b.min.z]) expect(Math.abs(v - TREE.r)).toBeLessThan(1.3)
    s.dispose(); expect(drop, '叶子贴图要释放').toHaveBeenCalled()
  }
})

test('树冠不穿进建筑；培训中心大字、厂名牌、两个门口从机位和街对面看都不被挡住', async () => {
  const { treePoints } = await import('../src/pano/site.js')
  const { TREE } = await import('../src/pano/trees.js')
  const { SHOTS } = await import('../src/pano/shots.js')
  const trees = treePoints()
  const { NEIGHBORS } = await import('../src/pano/layout/yanmar.js')
  for (const p of trees) for (const l of lampPoints().filter((l) => l.street)) expect(Math.hypot(l.x - p.x, l.z - p.z), `树 ${p.x.toFixed(1)},${p.z.toFixed(1)} 离灯杆`).toBeGreaterThanOrEqual(2.5)
  for (const p of trees) for (const b of [...BUILDINGS, ...NEIGHBORS.map((n) => ({ id: `邻厂 ${n.rect}`, rect: n.rect }))]) {
    const [a, c, d, e] = b.rect, gap = Math.hypot(Math.max(a - p.x, 0, p.x - c), Math.max(d - p.z, 0, p.z - e))
    expect(gap, `树 ${p.x.toFixed(1)},${p.z.toFixed(1)} 和 ${b.id}`).toBeGreaterThan(TREE.r * p.s * 0.7)
  }
  const s = buildSite({ hi: false }); s.root.updateMatrixWorld(true)
  const signBox = (n) => new THREE.Box3().setFromObject(s.root.getObjectByName(n)), street = (b) => [-12, 0, 12].map((d) => [(b.min.x + b.max.x) / 2 + d, 1.7, 134])
  const word = signBox('train-sign'), plate = signBox('plate')
  const gates = GATES.map((g) => new THREE.Box3(new THREE.Vector3(g.x - g.w / 2, 0.5, 100), new THREE.Vector3(g.x + g.w / 2, 4, 100)))
  // [名字, 目标框, 镜头位置, 查不查灯杆]
  const views = [['大字', word, [SHOTS.court.pos, SHOTS.court.tall.pos, ...street(word)], true], ['厂名牌', plate, [SHOTS.gate.pos, ...street(plate)], true], ...gates.map((b, i) => [`${GATES[i].id} 门`, b, [...(i ? [] : [SHOTS.gate.pos]), ...street(b)], false])]
  expect(GATES[0].id).toBe('main')
  for (const [name, box, cams, poles] of views) for (const c of cams) for (let i = 0; i <= 16; i++) for (const y of [box.min.y, box.max.y]) {
    const to = new THREE.Vector3(box.min.x + (box.max.x - box.min.x) * i / 16, y, box.max.z), from = new THREE.Vector3(...c)
    const at = (p) => { // 视线在平面上离这个点最近处：距离和高度
      const dx = to.x - from.x, dz = to.z - from.z, k = Math.min(1, Math.max(0, ((p.x - from.x) * dx + (p.z - from.z) * dz) / (dx * dx + dz * dz)))
      return [Math.hypot(from.x + dx * k - p.x, from.z + dz * k - p.z), from.y + (to.y - from.y) * k]
    }
    for (const p of trees) { const [d, h] = at(p); expect(d < TREE.r * p.s && h < (TREE.h + 0.5) * p.s, `树 ${p.x.toFixed(1)},${p.z.toFixed(1)} 挡${name}`).toBe(false) }
    if (poles) for (const p of lampPoints()) { const [d, h] = at(p); expect(d < 0.3 && h < p.h, `灯杆 ${p.x.toFixed(1)},${p.z.toFixed(1)} 挡${name}`).toBe(false) }
  }
  s.dispose()
})

/** 一个车位 / 一台车的四个角 */
const cornersOf = ({ x, z, r }, w, l) => [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([i, j]) => [x + i * l / 2 * Math.cos(r) + j * w / 2 * Math.sin(r), z - i * l / 2 * Math.sin(r) + j * w / 2 * Math.cos(r)])
/** 两个凸四边形有没有重叠（分离轴） */
const cross = (p, q) => ![p, q].some((poly) => poly.some(([ax, az], i) => {
  const [bx, bz] = poly[(i + 1) % 4], nx = bz - az, nz = ax - bx, l = Math.hypot(nx, nz), d = (s) => s.map(([x, z]) => (x * nx + z * nz) / l), a = d(p), b = d(q)
  return Math.max(...a) <= Math.min(...b) + 0.02 || Math.max(...b) <= Math.min(...a) + 0.02
}))

test('停车场：车位都在斜边以内，不压绿岛、路灯、树，互不重叠；横排左端跟着斜边收', async () => {
  const { treePoints } = await import('../src/pano/site.js')
  const slots = parkingSlots().map((p) => ({ ...p, c: cornersOf(p, p.w, p.l) })), [a, b, c, d] = PARKING.island, isl = [[a, c], [b, c], [b, d], [a, d]]
  slots.forEach((s, i) => {
    const at = `车位 ${s.x.toFixed(1)},${s.z.toFixed(1)}`
    for (const [x, z] of s.c) expect(inPoly(PARKING.poly, x, z), `${at} 出了停车场`).toBe(true)
    expect(cross(s.c, isl), `${at} 压绿岛`).toBe(false)
    for (const t of slots.slice(i + 1)) if (Math.hypot(t.x - s.x, t.z - s.z) < 8) expect(cross(s.c, t.c), `${at} 和 ${t.x.toFixed(1)},${t.z.toFixed(1)} 重叠`).toBe(false)
    const car = cornersOf(s, 1.9, 4.6)
    for (const p of [...lampPoints(), ...treePoints()]) { const e = 0.2; expect(cross(car, [[p.x - e, p.z - e], [p.x + e, p.z - e], [p.x + e, p.z + e], [p.x - e, p.z + e]]), `${at} 的车碰到 ${p.x.toFixed(1)},${p.z.toFixed(1)}`).toBe(false) }
  })
  const [q0, q1, q2, q3] = PARKING.carport
  expect(slots.filter((p) => p.x > q0 && p.x < q1 && p.z > q2 && p.z < q3).length, '光伏车棚下面的车位').toBeGreaterThan(40)
  const first = (z) => Math.min(...slots.filter((s) => s.r === Math.PI / 2 && Math.abs(s.z - z) < 0.1).map((s) => s.x))
  expect(first(21)).toBeLessThan(first(-55) - 10)
  // 真摆进场景的车也都在里面
  const s = buildSite({ hi: false }), v = new THREE.Vector3()
  const LEN = { sedan: 4.74, suv: 4.65, mpv: 5.04 }   // 按各车型的实际车长查整台车（不是只查中间一段）
  for (const { kind, m } of carMats(s.root.getObjectByName('cars'))) for (const x of [-LEN[kind] / 2, LEN[kind] / 2]) for (const z of [-0.95, 0.95]) { v.set(x, 0, z).applyMatrix4(m); expect(inPoly(PARKING.poly, v.x, v.z), `${kind} ${v.x.toFixed(1)},${v.z.toFixed(1)}`).toBe(true) }
  s.dispose()
})

test('树、灯不骑在围墙上，也不在高架桥面底下；左边绿化带跟着围墙斜', async () => {
  const { treePoints } = await import('../src/pano/site.js')
  const { ELEVATED: { a, b, width } } = await import('../src/pano/layout/yanmar.js')
  const { TREE } = await import('../src/pano/trees.js')
  const len = Math.hypot(b[0] - a[0], b[1] - a[1]), off = (p) => Math.abs((p.x - a[0]) * (b[1] - a[1]) - (p.z - a[1]) * (b[0] - a[0])) / len
  for (const p of [...treePoints(), ...lampPoints()]) {
    const at = `${p.x.toFixed(1)},${p.z.toFixed(1)}`
    if (p.z > -100 && p.z < 100) expect(Math.abs(p.x - edgeX(p.z)), `${at} 骑在左边围墙上`).toBeGreaterThan(1)
    expect(off(p), `${at} 在高架底下`).toBeGreaterThan(width / 2 + (p.s ? TREE.r * p.s * 0.5 : 0))
  }
  for (let z = -95; z < 95; z += 10) expect(treePoints().filter((p) => p.x < edgeX(p.z) && Math.abs(p.z - z) < 8).length, `z=${z} 围墙外没有绿化带`).toBeGreaterThan(1)
})

test('主厂房正面的红色 V 标后面没有窗带穿过去', () => {
  const s = buildSite({ hi: false }), [, , , z1] = main.rect; s.root.updateMatrixWorld(true)
  const v = s.root.getObjectByName('signs').children.find((o) => o.position.z > z1 && o.position.z < z1 + 0.5 && o.position.x < 0), box = new THREE.Box3().setFromObject(v); let n = 0
  s.root.getObjectByName('buildings').traverse((o) => {
    if (!o.isMesh || !o.material.emissiveMap) return
    const p = o.geometry.attributes.position
    for (let i = 0; i < p.count; i += 3) { // 逐个三角形比包围盒
      const t = new THREE.Box3().setFromPoints([0, 1, 2].map((k) => new THREE.Vector3().fromBufferAttribute(p, i + k))); if (Math.abs(t.max.z - z1) > 0.2 || Math.abs(t.min.z - z1) > 0.2) continue
      n++; expect(t.min.x < box.max.x && t.max.x > box.min.x && t.min.y < box.max.y && t.max.y > box.min.y, '窗带压在 V 标后面').toBe(false)
    }
  })
  expect(n).toBeGreaterThan(10); s.dispose()
})

test('左边围墙每一段都在斜线上', () => {
  const s = buildSite({ hi: false }), yard = s.root.getObjectByName('yard'); s.root.updateMatrixWorld(true)
  for (const z of [-90, -45, 0, 45, 90]) {
    const hit = new THREE.Raycaster(new THREE.Vector3(edgeX(z) - 3, 1.2, z), new THREE.Vector3(1, 0, 0), 0, 6).intersectObject(yard, true)[0]
    expect(hit, `z=${z} 没有围墙`).toBeTruthy(); expect(Math.abs(hit.point.x - edgeX(z)), `z=${z}`).toBeLessThan(0.3)
  }
  s.dispose()
})

test('厂房外壳：通道前后打通、净高以上有墙；内墙的大门是真洞、门边是实墙', () => {
  const s = buildSite({ hi: false }), b = s.root.getObjectByName('buildings'), ray = new THREE.Raycaster(); b.updateMatrixWorld(true)
  b.traverse((o) => { if (o.isMesh) o.material.side = THREE.DoubleSide })   // 两面都算挡
  const hits = (from, to) => { const a = new THREE.Vector3(...from), d = new THREE.Vector3(...to).sub(a); ray.set(a, d.clone().normalize()); ray.far = d.length(); return ray.intersectObject(b, true).length }
  for (const x of [-12.2, -6, -1.5, 4, 9.2]) for (const y of [0.5, 2.5, THROUGH.h - 0.2]) expect(hits([x, y, 75], [x, y, -90]), `通道 x=${x} y=${y}`).toBe(0)
  for (const z of [69, -85]) expect(hits([-1.5, THROUGH.h + 0.4, z + 3], [-1.5, THROUGH.h + 0.4, z - 3]), '门洞上面的墙').toBeGreaterThan(0)
  const bay = (main.rect[3] - main.rect[2]) / main.bays
  for (const { x } of main.inner) for (let i = 0; i < main.bays; i++) {
    const z = axisZ(main, i) + bay / 2, n = hits([x - 3, 2, z], [x + 3, 2, z])
    if (main.doors.includes(i)) expect(n, `内墙 x=${x} 第 ${i} 个柱距的门`).toBe(0); else expect(n, `内墙 x=${x} 第 ${i} 个柱距`).toBeGreaterThanOrEqual(2)
    if (main.doors.includes(i)) for (const e of [-1, 1]) expect(hits([x - 3, 2, z + e * 3.4], [x + 3, 2, z + e * 3.4]), `内墙 x=${x} 第 ${i} 个柱距的门边`).toBeGreaterThanOrEqual(2)
  }
  // 前后山墙：每个封闭的跨都建了一个大门（从外面看过去，门宽以内是门、门边和门上面不是）
  const doorAt = (x, y, e) => { const z = e > 0 ? 69 : -85; ray.set(new THREE.Vector3(x, y, z + e * 6), new THREE.Vector3(0, 0, -e)); ray.far = 8; const m = ray.intersectObject(b, true)[0]?.object.material; return !!m && (m.color.getHex() === 0xe2b21c || m.emissive.getHex() === 0xffd9a0) }
  for (const e of [1, -1]) for (const [a, c] of halls(main)) {
    const d = frontDoors(main).find((q) => q.x > a && q.x < c)
    if (!d) { for (let x = a + 1; x < c; x++) expect(doorAt(x, 2, e), `敞开的跨 ${a} 不该有门`).toBe(false); continue }
    for (const [dx, y, on] of [[0, 2, true], [-2.8, 0.6, true], [2.8, 4.8, true], [-3.5, 2, false], [3.5, 2, false], [0, 6.2, false]]) expect(doorAt(d.x + dx, y, e), `跨 ${a} 的门 ${dx},${y}`).toBe(on)
  }
  expect(hits([130, 3, 60], [120, 3, 60]), '右端山墙').toBeGreaterThan(0)
  expect(hits([-140, 3, 50], [-120, 3, 50]), '左端山墙').toBeGreaterThan(0)
  // 停着的货车：按实际模型的大小，两台都在通道里、不碰墙；中间留得出 6 m 宽的直路
  const g = s.root.getObjectByName('road-trucks'), m4 = new THREE.Matrix4(), boxes = []
  g.updateMatrixWorld(true); g.traverse((o) => { if (o.isInstancedMesh) for (let i = 0; i < o.count; i++) { o.getMatrixAt(i, m4); o.geometry.computeBoundingBox(); (boxes[i] ||= new THREE.Box3()).union(o.geometry.boundingBox.clone().applyMatrix4(m4)) } })
  expect(boxes.length).toBe(THROUGH.trucks.length); expect(boxes.length).toBe(2)
  for (const q of boxes) { expect(q.max.z - q.min.z).toBeGreaterThan(5); expect(q.min.x > THROUGH.rect[0] + 0.3 && q.max.x < THROUGH.rect[1] - 0.3 && q.max.y < THROUGH.h, '货车碰墙').toBe(true) }
  const free = []; for (let x = THROUGH.rect[0] + 0.5; x <= THROUGH.rect[1] - 0.5; x += 0.25) if (boxes.every((q) => x < q.min.x || x > q.max.x)) free.push(x)
  expect(free.some((x) => free.filter((v) => v >= x && v <= x + 6).length === 25), '货车挡住了通道').toBe(true)
  s.dispose()
})
