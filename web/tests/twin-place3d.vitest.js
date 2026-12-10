// 组态孪生图 PR-10a：derivePlace 轨道法（3D 方案 §3）。纯函数：顺序、对齐、不重叠、手写优先、混合站、聚类边界、小件串在管上
import { test, expect } from 'vitest'
import { derivePlace, nodes2dOf } from '@/twin/place3d.js'

const SIZE = { big: { w: 1600, d: 1000 }, small: { w: 600, d: 600 }, tank: { w: 900, d: 900 }, filt: { w: 300, d: 200, inline: true } }
const sizeOf = (d) => ({ cx: 0, cz: 0, ...SIZE[d.kind || 'small'] })
const dev = (id, kind = 'small') => ({ id, kind, model3d: { type: kind } })
const site = (devices, extra = {}) => ({ devices, topology: { pipes: [] }, scene: { place: {} }, ...extra })
const n2d = (o) => new Map(Object.entries(o).map(([id, [x, y, rot]]) => [id, { x, y, rot: rot || 0 }]))
const rect = (p, d, turned = false) => {
  const s = sizeOf(d), w = turned ? s.d : s.w, dd = turned ? s.w : s.d
  return [p.pos[0] - w / 2, p.pos[1] - dd / 2, p.pos[0] + w / 2, p.pos[1] + dd / 2]
}
const hit = (a, b) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3]
function noOverlap(place, devices) {
  const r = devices.filter((d) => place[d.id]?.pos).map((d) => rect(place[d.id], d, Math.abs(place[d.id].rot || 0) % 180 === 90))
  for (let i = 0; i < r.length; i++) for (let j = i + 1; j < r.length; j++) expect(hit(r[i], r[j]), `${devices[i].id} / ${devices[j].id}`).toBe(false)
}

test('行列：2D 的左右 / 上下顺序保持，对齐的仍对齐，任意两台不重叠', () => {
  const ds = [dev('a', 'big'), dev('b'), dev('c', 'tank'), dev('d', 'big')]
  const { place, floor } = derivePlace(site(ds), n2d({ a: [0, 0], b: [300, 0], c: [0, 200], d: [300, 200] }), sizeOf)
  const X = (id) => place[id].pos[0], Z = (id) => place[id].pos[1]
  expect(X('a')).toBeLessThan(X('b')); expect(X('c')).toBeLessThan(X('d'))
  expect(Z('a')).toBeLessThan(Z('c')); expect(Z('b')).toBeLessThan(Z('d'))
  expect(X('a')).toBe(X('c')); expect(Z('a')).toBe(Z('b'))   // 同列同 X、同行同 Z
  noOverlap(place, ds)
  expect(floor.size[0]).toBeGreaterThan(X('b') - X('a'))
})

test('两台落进同一格（2D 里几乎重叠）：格内按 2D x 横向分开，不重叠', () => {
  const ds = [dev('a', 'big'), dev('b', 'big'), dev('c')]
  const { place } = derivePlace(site(ds), n2d({ a: [110, 100], b: [100, 105], c: [400, 100] }), sizeOf)
  expect(place.b.pos[0]).toBeLessThan(place.a.pos[0])
  expect(place.a.pos[1]).toBe(place.b.pos[1])
  noOverlap(place, ds)
})

test('不同坐标落入同一聚类：x = 100 / 120（差 20 px）归为同一列并对齐；0 / 24 / 48 / 72 不串成一列', () => {
  const ds = [dev('a'), dev('b', 'big')]
  let { place } = derivePlace(site(ds), n2d({ a: [100, 0], b: [120, 200] }), sizeOf)
  expect(place.a.pos[0]).toBe(place.b.pos[0])
  noOverlap(place, ds)
  const cs = ['p0', 'p24', 'p48', 'p72'].map((id) => dev(id))
  ;({ place } = derivePlace(site(cs), n2d({ p0: [0, 0], p24: [24, 100], p48: [48, 200], p72: [72, 300] }), sizeOf))
  expect(place.p0.pos[0]).toBe(place.p24.pos[0])           // 和组首差 ≤ 25：同列
  expect(place.p48.pos[0]).toBeGreaterThan(place.p24.pos[0]) // 48 和组首 0 差 48：新列（不和上一个 24 比）
  expect(place.p48.pos[0]).toBe(place.p72.pos[0])
  noOverlap(place, cs)
})

test('手写 place 优先：不输出；转角 90° 时占地按转过的宽深算', () => {
  const ds = [dev('h', 'big'), dev('r', 'big'), dev('s', 'big')]
  const L = site(ds, { scene: { place: { h: { pos: [0, 0] } } } })
  const { place } = derivePlace(L, n2d({ h: [0, 0], r: [300, 0, 90], s: [300, 200] }), sizeOf)
  expect(place.h).toBeUndefined()
  expect(place.r.rot).toBe(-90)
  noOverlap({ ...place, h: { pos: [0, 0] } }, ds)
})

test('混合站：2D 中新设备位于手写设备左侧 → 放到手写设备 +X 外侧、不重叠，手写设备坐标不变', () => {
  const ds = [dev('h1', 'big'), dev('h2', 'tank'), dev('n1', 'big'), dev('n2')]
  const hand = { h1: { pos: [0, 0] }, h2: { pos: [3000, 500], rot: 90 } }
  const L = site(ds, { scene: { place: structuredClone(hand) } })
  const { place } = derivePlace(L, n2d({ n1: [-500, 0], n2: [-200, 0], h1: [0, 0], h2: [300, 0] }), sizeOf)
  expect(Object.keys(place).sort()).toEqual(['n1', 'n2'])
  expect(L.scene.place).toEqual(hand)
  const right = 3000 + 900 / 2
  for (const id of ['n1', 'n2']) expect(rect(place[id], ds.find((d) => d.id === id))[0]).toBeGreaterThan(right)
  expect(place.n1.pos[0]).toBeLessThan(place.n2.pos[0])   // 推出来的设备之间仍按 2D 顺序
  noOverlap({ ...hand, ...place }, ds)
})

test('模型原点不在占地中心（cx / cz ≠ 0）且转 90°：格子中心对准的是转过之后的占地中心', () => {
  const off = (d) => ({ w: 2000, d: 800, cx: 600, cz: -200 })   // 原点偏在占地左后方
  const ds = [dev('a'), dev('b'), dev('c')]
  const { place } = derivePlace(site(ds), n2d({ a: [0, 0, 90], b: [300, 0], c: [0, 200, 90] }), off)
  // 世界里的占地中心 = 原点 + 绕 Y 转过的 (cx, cz)；转 rot 度（three 的 rotation.y = rot）
  const world = (p) => { const r = ((p.rot || 0) * Math.PI) / 180; return [p.pos[0] + 600 * Math.cos(r) + -200 * Math.sin(r), p.pos[1] - 600 * Math.sin(r) + -200 * Math.cos(r)] }
  const box = (p) => { const [x, z] = world(p), t = Math.abs(p.rot || 0) % 180 === 90, w = t ? 800 : 2000, d = t ? 2000 : 800; return [x - w / 2, z - d / 2, x + w / 2, z + d / 2] }
  expect(world(place.a)[0]).toBeCloseTo(world(place.c)[0], 6)   // 同列：占地中心对齐（不是原点对齐）
  for (const [i, j] of [['a', 'b'], ['a', 'c'], ['b', 'c']]) expect(hit(box(place[i]), box(place[j])), `${i} / ${j}`).toBe(false)
})

test('串在管上的小件不占格子：上下游之间按顺序均分；两端没有设备时照常占格', () => {
  const ds = [dev('t', 'tank'), dev('f1', 'filt'), dev('f2', 'filt'), dev('d', 'big'), dev('fx', 'filt')]
  const pipes = [['t', 'out', 'f1', 'in'], ['f1', 'out', 'f2', 'in'], ['f2', 'out', 'd', 'in']].map(([a, pa, b, pb], i) => ({ id: `p${i}`, a: [a, pa], b: [b, pb], pa: [a, pa], pb: [b, pb], kind: 'pipe' }))
  const L = site(ds, { topology: { pipes } })
  const { place } = derivePlace(L, n2d({ t: [0, 0], f1: [100, 0], f2: [200, 0], d: [300, 0], fx: [0, 300] }), sizeOf)
  expect(place.f1).toEqual({ between: [['t', 'out'], ['d', 'in']], i: 0, n: 2, ports: ['in', 'out'] })
  expect(place.f2.i).toBe(1)
  expect(place.fx.pos).toBeTruthy()
  // 小件不占列：t 和 d 相邻两列，间距 = 两者半宽 + 通道
  expect(place.d.pos[0] - place.t.pos[0]).toBe(900 / 2 + 1600 / 2 + 1400)
})

test('2D 坐标按设备取：view2d.nodes 缺的用 2D 自动排布补；同输入两次结果相同；空清单不报错', () => {
  const ds = [dev('a'), dev('b')]
  const L = site(ds, { view2d: { nodes: { a: [10, 20] } } })
  const m = nodes2dOf(L, () => ({ nodes: new Map([['a', { x: 999, y: 999 }], ['b', { x: 300, y: 40 }]]) }))
  expect(m.get('a')).toEqual({ x: 10, y: 20, rot: 0 })
  expect(m.get('b')).toEqual({ x: 300, y: 40, rot: 0 })
  expect(derivePlace(L, m, sizeOf)).toEqual(derivePlace(structuredClone(L), m, sizeOf))
  expect(derivePlace(site([]), new Map(), sizeOf)).toEqual({ place: {}, floor: null })
  expect(nodes2dOf(L, () => { throw new Error('x') }).has('b')).toBe(false)
})
