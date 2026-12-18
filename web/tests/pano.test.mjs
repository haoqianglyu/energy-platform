// 能源全景（/pano）的纯数据：厂区布局、机位、模拟统计
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { SITE, BUILDINGS, GATES, COURT, PARKING, YARD, ROADS } from '../src/pano/layout/yanmar.js'
import { SHOTS, SHOT_ORDER, FLIGHT } from '../src/pano/shots.js'
import { snapshot, SHOPS, SPLIT, day } from '../src/pano/stats.js'

const inside = ([a, b, c, d], [x0, x1, z0, z1]) => a >= x0 && b <= x1 && c >= z0 && d <= z1
const overlap = ([a, b, c, d], [e, f, g, h]) => a < f && b > e && c < h && d > g

test('厂区：建筑、球场、停车场、堆场都在围墙内，矩形写法 x0<x1、z0<z1', () => {
  for (const r of [...BUILDINGS.map((b) => b.rect), COURT.rect, PARKING.rect, PARKING.carport, YARD.rect, ...ROADS]) {
    assert.ok(r[0] < r[1] && r[2] < r[3], `矩形写反了：${r}`)
    assert.ok(inside(r, SITE.bounds), `出了围墙：${r}`)
  }
})

test('厂区：建筑互不重叠', () => {
  for (let i = 0; i < BUILDINGS.length; i++) for (let j = i + 1; j < BUILDINGS.length; j++) {
    assert.ok(!overlap(BUILDINGS[i].rect, BUILDINGS[j].rect), `${BUILDINGS[i].id} 和 ${BUILDINGS[j].id} 重叠`)
  }
})

test('厂区：球场、停车场、光伏车棚、成品场不压建筑，彼此也不重叠', () => {
  const areas = [['篮球场', COURT.rect], ['停车场', PARKING.rect], ['光伏车棚', PARKING.carport], ['成品场', YARD.rect]]
  for (const [n, r] of areas) for (const b of BUILDINGS) assert.ok(!overlap(r, b.rect), `${n} 压到 ${b.id}`)
  for (let i = 0; i < areas.length; i++) for (let j = i + 1; j < areas.length; j++) assert.ok(!overlap(areas[i][1], areas[j][1]), `${areas[i][0]} 和 ${areas[j][0]} 重叠`)
})

test('沿街从左到右：大门 → 篮球场 → 后门（标注图）', () => {
  const main = GATES.find((g) => g.id === 'main'), back = GATES.find((g) => g.id === 'back'), court = (COURT.rect[0] + COURT.rect[1]) / 2
  assert.ok(main.x < court && court < back.x)
  // 篮球场靠街（离沿街围墙不到 10 m），门洞在围墙范围内
  assert.ok(SITE.bounds[3] - COURT.rect[3] < 10)
  for (const g of GATES) assert.ok(g.x - g.w / 2 > SITE.bounds[0] && g.x + g.w / 2 < SITE.bounds[1])
})

test('主厂房：车间分区首尾相接、覆盖整栋；采光带 10 条在屋面内', () => {
  const m = BUILDINGS.find((b) => b.kind === 'plant'), zs = m.zones
  assert.equal(zs[0].x[0], m.rect[0]); assert.equal(zs.at(-1).x[1], m.rect[1])
  for (let i = 1; i < zs.length; i++) assert.equal(zs[i].x[0], zs[i - 1].x[1])
  const s = m.skylights
  assert.equal(s.count, 10)
  assert.ok(s.first > m.rect[0] && s.first + (s.count - 1) * s.step < m.rect[1])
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
