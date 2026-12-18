// 能源全景：Blender 拖拉机（web/public/pano/*.glb）。
// ① 面数和材质预算：高模 ≤ 60k 三角形、低模 ≤ 12k、材质 ≤ 8，没有贴图外链
// ② 真解析低模：按材质合并后尺寸对（长约 4.6、高约 2.9、宽约 2.3）、轮子着地、后轴挪到程序版的位置（x = -0.95）；停着的车灯调暗
// ③ 换上：成排的实例矩阵沿用原来的、接地阴影留着；单台换车身、阴影留着；加载失败时 upgradeTractors 抛出（舞台那边接住、继续用程序版）
import { test, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { installCanvas } from './pano-canvas.js'

installCanvas()
const THREE = await import('three')
const { GLTFLoader } = await import('three/addons/loaders/GLTFLoader.js')
const { bakeByMaterial, swapRows, swapSingle, upgradeTractors, TRACTOR_SHIFT } = await import('../src/pano/assets.js')
const { machine, machineRows } = await import('../src/pano/machines.js')

const file = (n) => readFileSync(`public/pano/${n}`)   // vitest 在 web/ 下跑
function glbJson(buf) {   // GLB：12 字节头 + JSON 块
  const len = buf.readUInt32LE(12)
  return JSON.parse(buf.subarray(20, 20 + len).toString('utf8'))
}
const tris = (j) => j.meshes.flatMap((m) => m.primitives).reduce((s, p) => s + j.accessors[p.indices].count / 3, 0)
const parse = async (n) => { const b = file(n); return (await new GLTFLoader().parseAsync(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength), '')).scene }

test('面数和材质预算', () => {
  const hi = glbJson(file('tractor.glb')), lo = glbJson(file('tractor-lo.glb'))
  expect(tris(hi)).toBeLessThanOrEqual(60000); expect(tris(lo)).toBeLessThanOrEqual(12000)
  for (const j of [hi, lo]) {
    expect(j.materials.length).toBeLessThanOrEqual(8)
    expect((j.images || []).every((im) => !im.uri)).toBe(true)   // 没有外链贴图
  }
})

test('低模：按材质合并、尺寸对、着地、后轴在 x = -0.95；车灯调暗', async () => {
  const baked = bakeByMaterial(await parse('tractor-lo.glb'), TRACTOR_SHIFT)
  expect(baked.length).toBeLessThanOrEqual(8)
  const b = new THREE.Box3()
  for (const x of baked) { x.geo.computeBoundingBox(); b.union(x.geo.boundingBox) }
  const s = b.getSize(new THREE.Vector3())
  expect(s.x).toBeGreaterThan(4.2); expect(s.x).toBeLessThan(4.9)
  expect(s.y).toBeGreaterThan(2.6); expect(s.y).toBeLessThan(3.1)
  expect(s.z).toBeGreaterThan(2.0); expect(s.z).toBeLessThan(2.5)
  expect(Math.abs(b.min.y)).toBeLessThan(0.02)
  expect(b.min.x).toBeCloseTo(-1.05 + TRACTOR_SHIFT, 1)
  const lamp = baked.find((x) => x.name === 'lamp')
  expect(lamp.mat.emissiveIntensity).toBeLessThan(0.2)
})

test('换上：成排的矩阵沿用、阴影留着；单台换车身、阴影留着', async () => {
  const baked = bakeByMaterial(await parse('tractor-lo.glb'), TRACTOR_SHIFT)
  const rows = machineRows('tractor', [{ x: 1, z: 2 }, { x: 7, z: 2, rot: 0.5 }])
  const before = new THREE.Matrix4(); rows.children[0].getMatrixAt(1, before)
  swapRows(rows, baked)
  const glb = rows.children.filter((c) => c.name.startsWith('glb-'))
  expect(glb.length).toBe(baked.length)
  const m = new THREE.Matrix4()
  for (const im of glb) { expect(im.count).toBe(2); im.getMatrixAt(1, m); expect(m.equals(before)).toBe(true) }
  expect(rows.children.filter((c) => c.renderOrder === -1).length).toBe(1)
  const one = machine('tractor'); swapSingle(one, baked)
  expect(one.children.filter((c) => c.name.startsWith('glb-')).length).toBe(baked.length)
  expect(one.children.filter((c) => c.renderOrder === -1).length).toBe(1)
})

test('加载失败：upgradeTractors 抛出，车还是程序版', async () => {
  const hero = machine('tractor'), n = hero.children.length
  await expect(upgradeTractors({ hero, hi: false }, () => Promise.reject(new Error('404')))).rejects.toThrow('404')
  expect(hero.children.length).toBe(n)
})

// 成功路径（Opus 第 1 轮）：主角拿高模（低档拿低模）、成品场拿低模；返回的释放函数放掉全部几何体和材质
const load = async (url) => { const b = readFileSync('public/pano/' + url.split('/').pop()); return (await new GLTFLoader().parseAsync(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength), '')).scene }
const triOf = (g) => g.children.filter((c) => c.name.startsWith('glb-')).reduce((s, m) => s + (m.geometry.index ? m.geometry.index.count : m.geometry.attributes.position.count) / 3, 0)

for (const hi of [true, false]) test(`hi=${hi}：主角${hi ? '高' : '低'}模、成品场低模；释放函数放掉全部几何体和材质`, async () => {
  const hero = machine('tractor'), rows = machineRows('tractor', [{ x: 1, z: 2 }, { x: 7, z: 2 }])
  const drop = await upgradeTractors({ hero, rows, hi }, load)
  const h = triOf(hero), r = triOf(rows)
  expect(r).toBeGreaterThan(5000); expect(r).toBeLessThanOrEqual(12000)
  if (hi) expect(h).toBeGreaterThan(40000); else expect(h).toBe(r)
  const used = [...hero.children, ...rows.children].filter((c) => c.name.startsWith('glb-'))
  const gone = new Set(); for (const m of used) { m.geometry.addEventListener('dispose', () => gone.add(m.geometry)); m.material.addEventListener('dispose', () => gone.add(m.material)) }
  drop()
  for (const m of used) { expect(gone.has(m.geometry)).toBe(true); expect(gone.has(m.material)).toBe(true) }
})

test('建模脚本和 GLB 对得上：材质名一样，脚本里的面数预算和这里一样', () => {
  const py = readFileSync('scripts/pano/tractor.py', 'utf8')
  const names = JSON.parse(py.match(/^MAT_NAMES = (\[.*\])$/m)[1].replace(/'/g, '"'))
  for (const n of ['tractor.glb', 'tractor-lo.glb']) expect(glbJson(file(n)).materials.map((m) => m.name).sort()).toEqual([...names].sort())
  expect(py).toMatch(/BUDGET = 60000 if HI else 12000/)
})
