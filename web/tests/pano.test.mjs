// 能源全景（/pano）的纯数据：厂区布局、机位、模拟统计
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { SITE, BUILDINGS, GATES, COURT, PARKING, YARD, ROADS, NEIGHBORS, ELEVATED, LOADING, THROUGH, halls, openHall, frontDoors, edgeX, inPoly } from '../src/pano/layout/yanmar.js'
import { SHOTS, SHOT_ORDER, FLIGHT } from '../src/pano/shots.js'
import { snapshot, SHOPS, SPLIT, day } from '../src/pano/stats.js'

const inside = ([a, b, c, d], [x0, x1, z0, z1]) => a >= x0 && b <= x1 && c >= z0 && d <= z1
const bbox = (p) => [Math.min(...p.map((q) => q[0])), Math.max(...p.map((q) => q[0])), Math.min(...p.map((q) => q[1])), Math.max(...p.map((q) => q[1]))]
const overlap = ([a, b, c, d], [e, f, g, h]) => a < f && b > e && c < h && d > g

test('厂区：建筑、球场、停车场、堆场都在围墙内，矩形写法 x0<x1、z0<z1', () => {
  for (const r of [...BUILDINGS.map((b) => b.rect), COURT.rect, PARKING.carport, PARKING.island, YARD.rect, ...ROADS]) {
    assert.ok(r[0] < r[1] && r[2] < r[3], `矩形写反了：${r}`)
    for (const [x, z] of [[r[0], r[2]], [r[1], r[2]], [r[0], r[3]], [r[1], r[3]]]) assert.ok(inPoly(SITE.poly, x, z), `出了围墙：${r}`)
  }
})

test('厂区：建筑互不重叠', () => {
  for (let i = 0; i < BUILDINGS.length; i++) for (let j = i + 1; j < BUILDINGS.length; j++) {
    assert.ok(!overlap(BUILDINGS[i].rect, BUILDINGS[j].rect), `${BUILDINGS[i].id} 和 ${BUILDINGS[j].id} 重叠`)
  }
})

test('厂区：球场、停车场、光伏车棚、成品场不压建筑，彼此也不重叠', () => {
  const areas = [['篮球场', COURT.rect], ['停车场', bbox(PARKING.poly)], ['成品场', YARD.rect]]
  for (const [n, r] of areas) for (const b of BUILDINGS) assert.ok(!overlap(r, b.rect), `${n} 压到 ${b.id}`)
  for (let i = 0; i < areas.length; i++) for (let j = i + 1; j < areas.length; j++) assert.ok(!overlap(areas[i][1], areas[j][1]), `${areas[i][0]} 和 ${areas[j][0]} 重叠`)
})

test('厂内道路：建筑、球场、停车场、车棚、堆场都不压路；装车的平板车不占主路', () => {
  const areas = [...BUILDINGS.map((b) => [b.id, b.rect]), ['篮球场', COURT.rect], ['停车场', bbox(PARKING.poly)], ['成品场', YARD.rect], ['平板车', [LOADING.truck[0] - 5, LOADING.truck[0] + 5, LOADING.truck[1] - 1.5, LOADING.truck[1] + 1.5]]]
  for (const [n, r] of areas) for (const rd of ROADS) assert.ok(!overlap(r, rd), `${n} 压在道路 ${rd} 上`)
})

/** 从 from 出发，只走道路、离建筑至少留 side 米，能到的 1 m 格子；返回能不能到 to */
function reachable(from, to, roads, blocks, side = 1) {
  const free = (x, z) => roads.some(([a, b, c, d]) => x >= a && x <= b && z >= c && z <= d) && !blocks.some(([a, b, c, d]) => x > a - side && x < b + side && z > c - side && z < d + side)
  const key = (x, z) => `${x},${z}`, seen = new Set([key(...from)]), q = [from]
  if (!free(...from)) return false
  while (q.length) {
    const [x, z] = q.pop()
    if (x === to[0] && z === to[1]) return true
    for (const [u, v] of [[x + 1, z], [x - 1, z], [x, z + 1], [x, z - 1]]) if (!seen.has(key(u, v)) && free(u, v)) { seen.add(key(u, v)); q.push([u, v]) }
  }
  return false
}

test('大门到后门：沿街主路一条直通、全程 12 m 宽，只走这条路就能从大门开到后门；所有道路连成一张网', () => {
  const [g0, g1] = ['main', 'back'].map((id) => GATES.find((g) => g.id === id))
  const entry = (g) => ROADS.find(([a, b, , d]) => d === SITE.bounds[3] && a <= g.x - g.w / 2 && b >= g.x + g.w / 2)
  assert.ok(entry(g0) && entry(g1), '门口要有和门洞一样宽、通到围墙的路')
  const trunk = ROADS.find(([a, b]) => a <= g0.x - g0.w / 2 && b >= g1.x + g1.w / 2 && [entry(g0), entry(g1)].every((e) => e[2] <= ROADS[0][3]))
  assert.equal(trunk, ROADS[0]); assert.equal(trunk[3] - trunk[2], 12)
  const blocks = [...BUILDINGS.map((b) => b.rect), COURT.rect], at = (g) => [g.x, SITE.bounds[3] - 1]
  assert.ok(reachable(at(g0), at(g1), [trunk, entry(g0), entry(g1)], blocks), '大门到后门不通')
  // 检查本身能发现堵路：把原来那栋楼放回去就不通
  assert.ok(!reachable(at(g0), at(g1), [trunk, entry(g0), entry(g1)], [...blocks, [176, 206, 60, 96]]))
  for (const rd of ROADS) assert.ok(reachable(at(g0), [Math.round((rd[0] + rd[1]) / 2), Math.round((rd[2] + rd[3]) / 2)], ROADS, blocks), `道路 ${rd} 和别的路不通`)
})

test('周边：邻厂不进围墙、不压街道、互不重叠；高架在围墙外，不穿邻厂', () => {
  const st = [-1e4, 1e4, SITE.street.z0, SITE.street.z1]
  NEIGHBORS.forEach((n, i) => {
    assert.ok(!overlap(n.rect, SITE.bounds) && !overlap(n.rect, st), `邻厂 ${n.rect}`)
    for (const m of NEIGHBORS.slice(i + 1)) assert.ok(!overlap(n.rect, m.rect), `${n.rect} 和 ${m.rect} 重叠`)
  })
  assert.equal(ELEVATED.width, 36)
  const { a, b, width } = ELEVATED, half = width / 2 * Math.hypot(b[0] - a[0], b[1] - a[1]) / (b[1] - a[1])
  for (let z = a[1]; z <= b[1]; z += 2) {
    const x = a[0] + (b[0] - a[0]) * (z - a[1]) / (b[1] - a[1]), deck = [x - half, x + half, z, z + 2]
    if (z >= -100 && z <= 100) assert.ok(x + half < edgeX(z) - 10, `高架 z=${z} 离围墙不到 10 m`)
    for (const r of NEIGHBORS.map((n) => n.rect)) assert.ok(!overlap(deck, r), `高架 z=${z} 压到 ${r}`)
  }
})

test('沿街从左到右：大门 → 篮球场 → 后门（标注图）', () => {
  const main = GATES.find((g) => g.id === 'main'), back = GATES.find((g) => g.id === 'back'), court = (COURT.rect[0] + COURT.rect[1]) / 2
  assert.ok(main.x < court && court < back.x)
  // 篮球场靠街（离沿街围墙不到 10 m），门洞在围墙范围内
  assert.ok(SITE.bounds[3] - COURT.rect[3] < 10)
  for (const g of GATES) assert.ok(g.x - g.w / 2 > SITE.bounds[0] && g.x + g.w / 2 < SITE.bounds[1])
})

test('主厂房：11 跨首尾相接、每跨 22–24 m；车间分区、内墙都落在跨的分界上；大门每跨一个，敞开的跨没有', () => {
  const m = BUILDINGS.find((b) => b.kind === 'plant'), zs = m.zones, hs = halls(m)
  assert.equal(hs.length, 11); assert.equal(m.halls[0], m.rect[0]); assert.equal(m.halls.at(-1), m.rect[1])
  for (const [a, c] of hs) assert.ok(c - a >= 22 && c - a <= 24, `${a}–${c}`)
  assert.equal(zs[0].x[0], m.rect[0]); assert.equal(zs.at(-1).x[1], m.rect[1])
  for (let i = 1; i < zs.length; i++) assert.equal(zs[i].x[0], zs[i - 1].x[1])
  for (const x of [...zs.map((z) => z.x[0]), ...m.inner.map((w) => w.x)]) assert.ok(m.halls.includes(x), `x=${x} 不在柱列上`)
  const ds = frontDoors(m); assert.equal(ds.length, 9)
  for (const [a, c] of hs) assert.equal(ds.filter((d) => d.x - 2.5 > a && d.x + 2.5 < c).length, openHall(m, a) ? 0 : 1, `跨 ${a}`)
  assert.ok(m.doors.every((d) => Number.isInteger(d) && d >= 0 && d < m.bays))
})

test('厂内通道：正好占敞开的那一跨，前后都接到路上；从沿街主路能开到厂房背面，停着的货车不挡', () => {
  const m = BUILDINGS.find((b) => b.kind === 'plant'), [x0, x1, z0, z1] = THROUGH.rect
  assert.deepEqual(m.zones.find((z) => z.id === 'road').x, [x0, x1])
  assert.ok(THROUGH.h < m.h && THROUGH.h > 4.5)
  const solid = [[m.rect[0], x0, m.rect[2], m.rect[3]], [x1, m.rect[1], m.rect[2], m.rect[3]], ...THROUGH.trucks.map(([x, z]) => [x - 1.5, x + 1.5, z - 5.5, z + 5.5])]
  for (const t of solid.slice(2)) assert.ok(inside(t, [x0 + 1, x1 - 1, z0, z1]), `货车 ${t} 出了通道`)
  const roads = [ROADS[0], ROADS[1], THROUGH.rect], from = [-2, 76], to = [-2, -92]
  assert.ok(reachable(from, to, roads, solid, 1.5)); assert.ok(!reachable(from, to, roads.slice(0, 2), solid, 1.5), '不走通道就到不了')
})

test('成品堆场：每行不出堆场', () => {
  for (const r of YARD.rows) assert.ok(r.x0 >= YARD.rect[0] && r.x0 + (r.n - 1) * r.gap <= YARD.rect[1] && r.z > YARD.rect[2] && r.z < YARD.rect[3])
})

test('机位：揭顶的车间都存在；视角条和飞行只用已定义的机位', () => {
  const zones = new Set(BUILDINGS.find((b) => b.kind === 'plant').zones.map((z) => z.id))
  for (const [id, s] of Object.entries(SHOTS)) {
    assert.equal(s.pos.length, 3); assert.equal(s.target.length, 3)
    for (const z of s.open || []) assert.ok(zones.has(z), `${id} 揭的 ${z} 不存在`)
  }
  for (const k of SHOT_ORDER) assert.ok(SHOTS[k])
  for (const f of FLIGHT) assert.ok(SHOTS[f.shot])
})

test('统计：18:30 设定值合计 2,318 kW；各车间之和等于总数；同一秒结果相同', () => {
  assert.equal(SHOPS.reduce((a, s) => a + s.kw, 0), 2318)
  assert.equal(SPLIT.reduce((a, s) => a + s.pct, 0), 100)
  for (const sec of [0, 1, 59, 3600]) {
    const a = snapshot(sec), b = snapshot(sec)
    assert.deepEqual(a, b)
    assert.equal(a.shops.reduce((x, s) => x + s.kw, 0), a.total)
    assert.equal(a.grid + a.battery + a.pv, a.total)
    assert.ok(Math.abs(a.total - 2318) < 2318 * 0.03)
  }
})

test('24 小时曲线：24 个整点，购电不为负，中午光伏压下购电', () => {
  const d = day()
  assert.equal(d.length, 24)
  for (const p of d) assert.ok(p.grid >= 0)
  assert.ok(d[12].grid < d[12].load && d[0].pv === 0)
})

test('不讲钱：统计里没有电价、费用字段', () => {
  const keys = JSON.stringify(snapshot(0))
  for (const k of ['price', 'cost', 'yuan', '元', '费']) assert.ok(!keys.includes(k), k)
})

test('全景菜单：只在有 3D 厂区的项目下出（按站码），其余项目没有', async () => {
  const { hasPano, PANO_SITES } = await import('../src/pano/sites.js')
  const { navFor } = await import('../src/nav.js')
  assert.ok(hasPano('st-49ed6416'))
  for (const c of ['st-lab-01', '', null, undefined, 'toString', '__proto__']) assert.equal(hasPano(c), false, String(c))
  assert.ok(Object.isFrozen(PANO_SITES))
  const u = { roles: ['platform_admin'] }
  assert.ok(navFor(u, undefined, undefined, { pano: true }).some((n) => n.path === '/pano'))
  assert.ok(!navFor(u, undefined, undefined, { pano: false }).some((n) => n.path === '/pano'))
  assert.ok(!navFor(u, undefined, undefined, {}).some((n) => n.path === '/pano'))
})

test('公开仓库：全景代码里不出现真实厂址线索', async () => {
  const { readdirSync, readFileSync } = await import('node:fs')
  const dir = new URL('../src/pano/', import.meta.url)
  const files = readdirSync(dir, { recursive: true }).filter((f) => /\.(js|vue)$/.test(f)).map((f) => new URL(f, dir))
  files.push(new URL('../src/views/Pano.vue', import.meta.url))
  for (const f of files) assert.doesNotMatch(readFileSync(f, 'utf8'), /黄山路|机场|卫星图|街景/, f.pathname)
})

test('左边界和高架平行，上窄下宽；停车场左边也跟着斜，在围墙里；其他三边是直的', () => {
  const { a, b } = ELEVATED, k = (b[0] - a[0]) / (b[1] - a[1])
  const left = (poly) => { const c = [...poly].sort((p, q) => p[0] - q[0]).slice(0, 2).sort((p, q) => p[1] - q[1]); return (c[1][0] - c[0][0]) / (c[1][1] - c[0][1]) }
  assert.ok(Math.abs(left(SITE.poly) - k) < 1e-9, '围墙左边没和高架平行'); assert.ok(Math.abs(left(PARKING.poly) - k) < 1e-9, '停车场左边没和高架平行')
  assert.ok(k < -0.15); assert.ok(edgeX(100) < edgeX(-100) - 30)
  for (const [x, z] of PARKING.poly) assert.ok(inPoly(SITE.poly, x, z, 0.5), `停车场角 ${x},${z} 出了围墙`)
  for (const [x, z] of SITE.poly) assert.ok(x === SITE.bounds[1] || Math.abs(x - edgeX(z)) < 1e-9)
})
