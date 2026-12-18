// 能源全景：路上和停车场的车（src/pano/cars.js + web/public/pano/cars*.glb）。
// ① GLB：四种车都在、每台面数不超预算、4 个材质、车头朝 +X、轮子着地、尺寸像真车；灯的位置和代码里的 LIGHTS 对得上
// ② 车流：每台车的前灯在车头、尾灯在车尾、光斑在车前；跑起来同一条道上不追尾穿过去；货车只走外侧道
// ③ 换 GLB：只换几何体，矩阵和颜色不动；旧几何体放掉；页面关了就不换；加载失败抛出、车还是程序版
import { test, expect, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { installCanvas } from './pano-canvas.js'

installCanvas()
const THREE = await import('three')
const { GLTFLoader } = await import('three/addons/loaders/GLTFLoader.js')
const { KINDS, PARTS, LIGHTS, carGeos, parkedCars, traffic, upgradeCars, shine } = await import('../src/pano/cars.js')
const { parkingSlots } = await import('../src/pano/ground.js')
const { DECK_LANES, DECK_TILE } = await import('../src/pano/site.js')

const load = async (url) => { const b = readFileSync('public/pano/' + url.split('/').pop()); return (await new GLTFLoader().parseAsync(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength), '')).scene }
const box = (g) => { g.computeBoundingBox(); return g.boundingBox }
const SIZE = { sedan: [4.7, 1.45], suv: [4.62, 1.7], mpv: [5, 1.8], truck: [6.1, 2.95] }

for (const [name, max] of [['cars.glb', 4500], ['cars-lo.glb', 1300]]) test(`${name}：车型、面数、尺寸、朝向、灯位`, async () => {
  const geos = carGeos(await load(name))
  expect(Object.keys(geos)).toEqual(KINDS)
  for (const kind of KINDS) {
    const all = new THREE.Box3(); let n = 0
    for (const p of PARTS) { all.union(box(geos[kind][p])); n += geos[kind][p].attributes.position.count / 3 }
    expect(n, kind).toBeLessThanOrEqual(max); expect(n, kind).toBeGreaterThan(500)
    const s = all.getSize(new THREE.Vector3()), [L, H] = SIZE[kind]
    expect(Math.abs(s.x - L), `${kind} 长 ${s.x}`).toBeLessThan(0.15); expect(Math.abs(s.y - H), `${kind} 高 ${s.y}`).toBeLessThan(0.1)
    expect(s.z).toBeGreaterThan(1.78); expect(s.z).toBeLessThan(2.45)
    expect(Math.abs(all.min.y), `${kind} 轮子着地`).toBeLessThan(0.02)
    // 灯：顶点色里蓝的那半是前灯（白），红的是尾灯；中心和 LIGHTS 差不超过 25 cm
    const { position: p, color: c } = geos[kind].light.attributes
    for (const end of ['head', 'tail']) {
      const b = new THREE.Box3(), [x, y, z] = LIGHTS[kind][end]
      for (let i = 0; i < p.count; i++) if ((c.getZ(i) > 0.4) === (end === 'head') && p.getZ(i) > 0) b.expandByPoint(new THREE.Vector3(p.getX(i), p.getY(i), p.getZ(i)))
      expect(b.isEmpty(), `${kind} 没有 ${end}`).toBe(false)
      const q = new THREE.Vector3(x, y, z); expect(b.distanceToPoint(q), `${kind} ${end} 灯位差 ${b.distanceToPoint(q).toFixed(2)}，灯罩 ${JSON.stringify(b)}`).toBeLessThan(0.1)
    }
  }
})

const matsOf = (g) => [...g.userData.kinds].flatMap(([kind, { idx, meshes }]) => idx.map((i, k) => { const m = new THREE.Matrix4(); meshes.paint.getMatrixAt(k, m); return { i, kind, m } })).sort((a, b) => a.i - b.i)

test('车流：灯跟着车走，前灯在车头、尾灯在车尾，光斑在车前；货车只走外侧道', () => {
  const t = traffic(DECK_LANES); for (let i = 0; i < 30; i++) t.update(0.05)
  const cars = matsOf(t.fleet), W = t.group.getObjectByName('head-glow').geometry.attributes.position, R = t.group.getObjectByName('tail-glow').geometry.attributes.position, beam = t.group.getObjectByName('head-beam')
  expect(cars.length * 2).toBe(W.count); expect(beam.count).toBe(cars.length)
  const outer = t.lanes.flatMap((L) => Array(L.n).fill(!!L.outer)), v = new THREE.Vector3(), bm = new THREE.Matrix4()
  expect(cars.filter((c) => c.kind === 'truck').length).toBeGreaterThan(3)
  for (const { i, kind, m } of cars) {
    const inv = m.clone().invert()
    for (const [p, [d, y, z]] of [[W, LIGHTS[kind].head], [R, LIGHTS[kind].tail]]) for (const k of [0, 1]) {
      v.fromBufferAttribute(p, i * 2 + k).applyMatrix4(inv)
      expect(Math.abs(v.x - d), `第 ${i} 台`).toBeLessThan(0.2); expect(v.y).toBeCloseTo(y, 2); expect(Math.abs(v.z)).toBeCloseTo(z, 2)
    }
    beam.getMatrixAt(i, bm); box(beam.geometry).getCenter(v).applyMatrix4(bm).applyMatrix4(inv); expect(v.x, '光斑在车前').toBeGreaterThan(SIZE[kind][0] / 2 + 2); expect(Math.abs(v.z)).toBeLessThan(0.01)
    if (kind === 'truck') expect(outer[i], `第 ${i} 台货车走了内侧道`).toBe(true)
  }
})

test('每帧都把新位置交给显卡：车身、光斑、前后灯的版本号一起涨', () => {
  const t = traffic(DECK_LANES), P = (n) => t.group.getObjectByName(n), all = () => [...[...t.fleet.userData.kinds.values()].flatMap(({ meshes: m }) => [m.paint.instanceMatrix, m.paint.instanceColor, m.trim.instanceColor]), P('head-beam').instanceMatrix, P('head-glow').geometry.attributes.position, P('tail-glow').geometry.attributes.position].map((a) => a.version)
  const a = all(); t.update(0.05); all().forEach((v, i) => expect(v).toBeGreaterThan(a[i]))
})

test('跑 3 分钟，每一帧同一条道上的车都隔开（车头到车尾至少 2 米，不穿车）', () => {
  const t = traffic(DECK_LANES), kinds = matsOf(t.fleet).map((c) => c.kind), slots = []
  for (const { idx, meshes } of t.fleet.userData.kinds.values()) idx.forEach((i, k) => { slots[i] = [meshes.paint.instanceMatrix.array, k * 16] })
  let min = Infinity
  for (let f = 0; f < 3600; f++) {
    t.update(0.05); let at = 0
    for (const L of t.lanes) { for (let i = at; i < at + L.n; i++) for (let j = i + 1; j < at + L.n; j++) { const [A, a] = slots[i], [B, b] = slots[j]; min = Math.min(min, Math.hypot(A[a + 12] - B[b + 12], A[a + 14] - B[b + 14]) - (SIZE[kinds[i]][0] + SIZE[kinds[j]][0]) / 2) } at += L.n }
  }
  expect(min).toBeGreaterThan(2)
})

test('路灯下的车偏亮偏暖，灯间压暗；大门口两台停着不动，不占马路、不压门墙', async () => {
  const t = traffic(DECK_LANES, DECK_TILE), deck = t.lanes[0], c = new THREE.Color(), { a, b } = (await import('../src/pano/layout/yanmar.js')).ELEVATED
  // 高架灯位和 site.js 立灯杆的算法一样：t = 1 - (i + 0.5) / tiles
  const len = Math.hypot(b[0] - a[0], b[1] - a[1]), tiles = len / DECK_TILE
  for (const i of [0, 7, 20]) { const at = (1 - (i + 0.5) / tiles) * len; expect(deck.lit(at)).toBeLessThan(0.01); expect(deck.lit(at + DECK_TILE / 2)).toBeCloseTo(DECK_TILE / 2, 1) }
  const all = matsOf(t.fleet), gate = all.slice(-2).map((x) => x.m.elements.slice(12, 15)); let at = 0, warm = 0, dim = 0
  const { kinds } = t.fleet.userData, trimAt = (i) => { for (const { idx, meshes } of kinds.values()) if (idx.includes(i)) return meshes.trim.getColorAt(idx.indexOf(i), c) ?? c }
  for (const L of t.lanes.slice(0, 8)) for (let k = 0; k < L.n; k++, at++) {
    const p = new THREE.Vector3().setFromMatrixPosition(all[at].m), d = L.lit(Math.hypot(p.x - L.o[0], p.z - L.o[2])); trimAt(at)
    if (d < 2) { warm++; expect(c.r).toBeGreaterThan(1.1); expect(c.b).toBeLessThan(0.85) } else if (d > 12) { dim++; expect(c.r).toBeLessThan(0.7) }
  }
  expect(warm).toBeGreaterThan(3); expect(dim).toBeGreaterThan(3)
  for (let i = 0; i < 50; i++) t.update(0.05)
  matsOf(t.fleet).slice(-2).forEach((x, i) => expect(x.m.elements.slice(12, 15)).toEqual(gate[i]))
  const { GATES, SITE } = await import('../src/pano/layout/yanmar.js'), g = GATES[0], v = new THREE.Vector3()
  for (const { kind, m } of all.slice(-2)) for (const sx of [-1, 1]) for (const sz of [-1, 1]) {   // 整台车的四个角：在门洞宽度里、不伸到马路上
    v.set(sx * SIZE[kind][0] / 2, 0, sz * 1.05).applyMatrix4(m); expect(Math.abs(v.x - g.x), `${kind} 压门墙`).toBeLessThan(g.w / 2); expect(v.z, `${kind} 占马路`).toBeLessThan(SITE.street.z0)
  }
})

test('反光：停着的和跑着的车漆、玻璃都挂上环境贴图；没有环境贴图时不碰', () => {
  const env = new THREE.Texture(), g = parkedCars(), t = traffic(DECK_LANES); shine([g, t.fleet], env)
  for (const f of [g, t.fleet]) { const { meshes } = f.userData.kinds.get('suv'); expect(meshes.paint.material.envMap).toBe(env); expect(meshes.glass.material.envMapIntensity).toBeGreaterThan(meshes.paint.material.envMapIntensity) }
})

test('停着的车：同一台的几块共用一份矩阵；灯不发光；商务车不停短车位', () => {
  const g = parkedCars()
  for (const { meshes } of g.userData.kinds.values()) { for (const p of PARTS) expect(meshes[p].instanceMatrix).toBe(meshes.paint.instanceMatrix); expect(meshes.light.material.isMeshBasicMaterial).toBeFalsy() }
  expect(g.userData.kinds.has('truck')).toBe(false)
  const slots = parkingSlots(), near = (m) => slots.reduce((a, p) => { const d = Math.hypot(p.x - m.elements[12], p.z - m.elements[14]); return d < a[0] ? [d, p] : a }, [Infinity])[1], mpv = matsOf(g).filter((c) => c.kind === 'mpv')
  expect(mpv.length).toBeGreaterThan(5); for (const { m } of mpv) expect(near(m).l).toBeGreaterThanOrEqual(SIZE.mpv[0])
})

test('换 GLB：只换几何体，矩阵颜色不动，旧的放掉；关了页面不换；失败抛出', async () => {
  const g = parkedCars(), t = traffic(DECK_LANES), { meshes } = g.userData.kinds.get('sedan'), before = meshes.paint.geometry, mat = meshes.paint.instanceMatrix, col = meshes.paint.instanceColor
  let gone = 0; before.addEventListener('dispose', () => gone++)
  await expect(upgradeCars([g, t.fleet], { hi: false }, () => Promise.reject(new Error('404')))).rejects.toThrow('404')
  await upgradeCars([g, t.fleet], { hi: false, alive: () => false }, load)
  expect(meshes.paint.geometry).toBe(before); expect(gone).toBe(0)
  await upgradeCars([g, t.fleet], { hi: false }, load)
  expect(meshes.paint.geometry).not.toBe(before); expect(gone).toBe(1)
  expect(meshes.paint.instanceMatrix).toBe(mat); expect(meshes.paint.instanceColor).toBe(col)
  expect(t.fleet.userData.kinds.get('sedan').meshes.paint.geometry).toBe(meshes.paint.geometry)   // 两队车共用一份几何体
})

test('默认加载路径：真的下载对应档位的 GLB 并换上（不传假加载器）', async () => {
  const urls = [], spy = vi.spyOn(GLTFLoader.prototype, 'loadAsync').mockImplementation(async (u) => { urls.push(u); return { scene: await load(u) } })
  for (const [hi, file] of [[true, 'cars.glb'], [false, 'cars-lo.glb']]) {
    const g = parkedCars(), before = g.userData.kinds.get('sedan').meshes.paint.geometry
    await (hi ? upgradeCars([g]) : upgradeCars([g], { hi }))
    expect(urls.pop()).toMatch(new RegExp(`/pano/${file}$`)); expect(readFileSync('public/pano/' + file).length).toBeGreaterThan(1e5)
    expect(g.userData.kinds.get('sedan').meshes.paint.geometry).not.toBe(before)
  }
  spy.mockRestore()
})

test('建模脚本里的面数预算和这里一样', () => {
  expect(readFileSync('scripts/pano/cars.py', 'utf8')).toMatch(/BUDGET = 4500 if HI else 1300/)
})
