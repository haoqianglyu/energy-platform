// 能源全景：工人和叉车（src/pano/people.js + web/public/pano/people*.glb、forklift*.glb）。
// ① GLB：面数、身高、姿势齐全，每种姿势脚踩地（坐姿除外）；叉车尺寸、货叉朝 +X
// ② 路线：来回走首尾相接、不跳、朝向跟着前进方向；动作权重加起来不超过 1；走路脚不打滑
// ③ 站位：人不站进机器、不互相重叠，走动的人和叉车不碰柱子；叉车上都有司机
// ④ 换 GLB：颜色矩阵不丢，旧几何体放掉；页面关了不换；加载失败抛出、还是程序版；看不见的车间不更新
import { test, expect, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { installCanvas } from './pano-canvas.js'

installCanvas()
const THREE = await import('three')
const { GLTFLoader } = await import('three/addons/loaders/GLTFLoader.js')
const { workers, forklifts, along, poseWeights, crewGeos, upgradeCrews, STRIDE } = await import('../src/pano/people.js')
const { buildInterior, loadingBay, crewsOf } = await import('../src/pano/interior.js')

const load = async (url) => { const b = readFileSync('public/pano/' + url.split('/').pop()); return (await new GLTFLoader().parseAsync(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength), '')).scene }
const tris = (geos) => Object.values(geos).reduce((s, g) => s + (g.index ? g.index.count : g.attributes.position.count) / 3, 0)
const POSES = ['workA', 'workB', 'reach', 'squat', 'tablet', 'walk0', 'walk1', 'walk2', 'walk3', 'sit']
/** 某个姿势下全身的包围盒和顶点 */
function posed(geos, dict, name) {
  const pts = []
  for (const g of Object.values(geos)) { const p = g.attributes.position, d = name && g.morphAttributes.position[dict[name]]; for (let i = 0; i < p.count; i++) { const v = new THREE.Vector3().fromBufferAttribute(p, i); if (d) v.add(new THREE.Vector3().fromBufferAttribute(d, i)); pts.push(v) } }
  return { pts, box: new THREE.Box3().setFromPoints(pts) }
}

for (const [name, max] of [['people.glb', 2200], ['people-lo.glb', 800]]) test(`${name}：面数、身高、姿势`, async () => {
  const { geos, dict } = crewGeos(await load(name))
  expect(Object.keys(geos).sort()).toEqual(['body', 'coat', 'helmet']); expect(Object.keys(dict).sort()).toEqual([...POSES].sort())
  expect(tris(geos)).toBeLessThanOrEqual(max); expect(tris(geos)).toBeGreaterThan(400)
  const s = posed(geos, dict, null).box; expect(s.max.y).toBeGreaterThan(1.75); expect(s.max.y).toBeLessThan(1.88); expect(Math.abs(s.min.y)).toBeLessThan(0.03)
  for (const p of POSES) { const { min, max: top } = posed(geos, dict, p).box; if (p === 'sit') { expect(min.y).toBeGreaterThan(0.3); continue } expect(Math.abs(min.y), `${p} 脚离地 ${min.y.toFixed(3)}`).toBeLessThan(0.07); expect(top.y, p).toBeLessThan(2.3) }
  expect(posed(geos, dict, 'squat').box.max.y).toBeLessThan(1.4)
  expect(posed(geos, dict, 'workA').box.max.x, '干活时手伸在前面（+X）').toBeGreaterThan(0.4)
})

test('叉车：面数、尺寸、货叉朝 +X、轮子着地', async () => {
  for (const [name, max] of [['forklift.glb', 3500], ['forklift-lo.glb', 1100]]) {
    const { geos, dict } = crewGeos(await load(name)), { box } = posed(geos, null, null); expect(dict).toBe(null)
    expect(Object.keys(geos).sort()).toEqual(['body', 'light']); expect(tris(geos)).toBeLessThanOrEqual(max)
    expect(box.max.x).toBeGreaterThan(2); expect(box.min.x).toBeGreaterThan(-1.4); expect(box.max.y).toBeLessThan(2.4); expect(Math.abs(box.min.y)).toBeLessThan(0.02); expect(box.max.z - box.min.z).toBeLessThan(1.35)
  }
})

test('来回走的路线：一圈接得上、处处不跳、面朝前进方向、不偏离中线超过掉头半径', () => {
  const p = { a: [0, 3], b: [20, 3], turn: 0.8 }, total = 2 * (20 + Math.PI * 0.8), step = 0.02; let q = along(p, 0)
  for (let d = step; d <= total + step; d += step) {
    const n = along(p, d), mv = Math.hypot(n.x - q.x, n.z - q.z); expect(mv).toBeGreaterThan(step * 0.98); expect(mv).toBeLessThan(step * 1.02)
    expect((n.x - q.x) * Math.cos(n.r) - (n.z - q.z) * Math.sin(n.r), `${d.toFixed(2)} 米处倒着走`).toBeGreaterThan(step * 0.95)
    expect(Math.abs(n.z - 3)).toBeLessThan(0.81); q = n
  }
  const z = along(p, total); expect(z.x).toBeCloseTo(along(p, 0).x, 5); expect(z.z).toBeCloseTo(along(p, 0).z, 5)
})

test('动作权重：都在 0–1、总和不超过 1、名字模型里有', () => {
  for (const pose of ['stand', 'work', 'reach', 'squat', 'tablet', 'sit', 'walk']) for (let t = 0; t < 12; t += 0.13) {
    const w = poseWeights(pose, t, 0.7, t * 1.15); let s = 0
    for (const [k, v] of Object.entries(w)) { expect(POSES).toContain(k); expect(v).toBeGreaterThanOrEqual(0); s += v }
    expect(s).toBeLessThanOrEqual(1.0001)
  }
})

test('走路：着地的那只脚基本不滑', async () => {
  const { geos, dict } = crewGeos(await load('people.glb')), g = geos.body, p = g.attributes.position
  const soles = [1, -1].map((s) => { const out = []; for (let i = 0; i < p.count; i++) if (p.getY(i) < 0.04 && p.getZ(i) * s > 0) out.push(i); return out })
  const at = (ids, dist) => { const w = poseWeights('walk', 0, 0, dist), v = new THREE.Vector3(); for (const i of ids) { v.x += p.getX(i); v.y += p.getY(i); for (const [k, a] of Object.entries(w)) { const m = g.morphAttributes.position[dict[k]]; v.x += m.getX(i) * a; v.y += m.getY(i) * a } } return { x: v.x / ids.length + dist, y: v.y / ids.length } }
  let slip = 0, n = 0
  for (let d = 0; d < STRIDE; d += STRIDE / 40) { const [a, b] = soles.map((ids) => [at(ids, d), at(ids, d + STRIDE / 40)]), low = a[0].y < b[0].y ? a : b; slip += Math.abs(low[1].x - low[0].x); n++ }
  expect(slip / n / (STRIDE / 40), '着地脚的滑动占前进距离的比例').toBeLessThan(0.45)
})

const mat = (im, i) => { const m = new THREE.Matrix4(); im.getMatrixAt(i, m); return new THREE.Vector3().setFromMatrixPosition(m) }
test('站位：人和人、人和柱子不重叠；每台叉车都有司机跟着；跑 2 分钟都不碰柱子', () => {
  const it = buildInterior()
  for (const [id, zone] of it.zones) {
    zone.visible = true
    const crews = crewsOf(zone), ppl = crews.filter((c) => c.userData.kind === 'people'), fk = crews.filter((c) => c.userData.kind === 'forklift')
    const cols = []; zone.traverse((o) => { if (!o.isMesh || o.isInstancedMesh || o.material.name === 'x') return; const p = o.geometry.attributes.position; if (o.parent === zone && p.count) for (let i = 0; i < p.count; i++) if (p.getY(i) > 12) cols.push([p.getX(i), p.getZ(i)]) })
    for (let t = 0; t < 120; t += 0.9) {
      it.update(t)
      for (const c of crews) c.userData.list.forEach((p, i) => { if (!p.path) return; const v = mat(c.children[0], i), R = c.userData.kind === 'forklift' ? 0.62 : 0.3; for (const [x, z] of cols) expect(Math.hypot(v.x - x, v.z - z), `${id} ${c.name} 碰柱子 ${x},${z}`).toBeGreaterThan(R) })
      for (const f of fk) f.userData.list.forEach((_, i) => { const v = mat(f.children[0], i); expect(ppl.some((c) => c.userData.list.some((p, k) => p.pose === 'sit' && mat(c.children[0], k).distanceTo(v) < 0.4)), `${id} 叉车没人开`).toBe(true) })
    }
    const still = ppl.flatMap((c) => c.userData.list.filter((p) => !p.path && p.pose !== 'sit'))
    still.forEach((a, i) => still.slice(i + 1).forEach((b) => expect(Math.hypot(a.x - b.x, a.z - b.z), `${id} 两个人叠在一起 ${a.x.toFixed(1)},${a.z.toFixed(1)}`).toBeGreaterThan(0.6)))
  }
})

test('换 GLB：矩阵和颜色接着用、旧的放掉、有姿势；关了页面不换；失败抛出；看不见的车间不更新', async () => {
  const list = [{ x: 1, z: 2, r: 0.5, pose: 'work', helmet: 0xff0000 }, { pose: 'walk', path: { a: [0, 0], b: [9, 0], v: 1 } }], g = workers(list), f = forklifts([{ x: 4, z: 4 }])
  const old = g.children[0].geometry, at = mat(g.children[0], 0); let gone = 0; old.addEventListener('dispose', () => gone++)
  await expect(upgradeCrews([g, f], { hi: false }, () => Promise.reject(new Error('404')))).rejects.toThrow('404')
  await upgradeCrews([g, f], { hi: false, alive: () => false }, load); expect(g.children[0].geometry).toBe(old); expect(gone).toBe(0)
  await upgradeCrews([g, f], { hi: false }, load)
  expect(gone).toBe(1); expect(g.children.map((c) => c.name).sort()).toEqual(['people-body', 'people-coat', 'people-helmet']); expect(f.children.map((c) => c.name).sort()).toEqual(['forklift-body', 'forklift-light'])
  expect(mat(g.children[0], 0).distanceTo(at)).toBeLessThan(1e-6)
  for (const c of g.children) { expect(c.instanceMatrix).toBe(g.children[0].instanceMatrix); expect(c.morphTexture).toBe(g.children[0].morphTexture) }
  const c = new THREE.Color(); g.getObjectByName('people-helmet').getColorAt(0, c); expect(c.getHex()).toBe(0xff0000)
  const a = mat(g.children[0], 1), tex = () => [...g.children[0].morphTexture.image.data], t0 = tex(); g.userData.tick(1.3)
  expect(mat(g.children[0], 1).distanceTo(a)).toBeGreaterThan(1); expect(tex()).not.toEqual(t0)
  const it = buildInterior(); let n = 0; for (const k of it.crews) { const was = k.userData.tick; k.userData.tick = (t) => { n++; was(t) } }
  it.update(1); expect(n).toBe(0); it.zones.get('asm').visible = true; it.update(1); expect(n).toBeGreaterThan(1)
  expect(crewsOf(loadingBay()).length).toBe(3)
})

test('默认加载路径：高低档各下载人和叉车两个文件并换上', async () => {
  const urls = [], spy = vi.spyOn(GLTFLoader.prototype, 'loadAsync').mockImplementation(async (u) => { urls.push(u.split('/').pop()); return { scene: await load(u) } })
  for (const [hi, files] of [[true, ['people.glb', 'forklift.glb']], [false, ['people-lo.glb', 'forklift-lo.glb']]]) {
    const g = workers([{ x: 0, z: 0 }]), f = forklifts([{ x: 4, z: 4 }]), a = g.children[0].geometry, b = f.children[0].geometry; urls.length = 0
    await (hi ? upgradeCrews([g, f]) : upgradeCrews([g, f], { hi })); expect(urls).toEqual(files); expect(g.children[0].geometry).not.toBe(a); expect(f.children[0].geometry).not.toBe(b)
  }
  spy.mockRestore()
})

test('道具：干活、举手时扳手在右手，看平板时平板在身前；其余姿势都藏在身体里', async () => {
  const { geos, dict } = crewGeos(await load('people.glb')), p = geos.body.attributes.position, c = geos.body.attributes.color, pts = (n) => { const d = n && geos.body.morphAttributes.position[dict[n]], out = []; for (let i = 0; i < p.count; i++) if (c.getX(i) > 0.4 && c.getY(i) < 0.25 && c.getZ(i) < 0.05) { const v = new THREE.Vector3().fromBufferAttribute(p, i); if (d) v.add(new THREE.Vector3().fromBufferAttribute(d, i)); out.push(v) } return new THREE.Box3().setFromPoints(out).getCenter(new THREE.Vector3()) }   // 橙色的扳手机身
  for (const n of ['workA', 'workB']) { const v = pts(n); expect(v.x, n).toBeGreaterThan(0.35); expect(v.z, `${n} 在右手`).toBeGreaterThan(0.02) }
  expect(pts('reach').y).toBeGreaterThan(1.7)
  for (const n of [null, 'walk0', 'walk2', 'tablet', 'sit']) { const v = pts(n); expect(Math.hypot(v.x, v.z), `${n} 扳手露在外面`).toBeLessThan(0.1) }
})

test('建模脚本里的面数预算和这里一样', () => {
  expect(readFileSync('scripts/pano/people.py', 'utf8')).toMatch(/BUDGET = 2200 if HI else 800/); expect(readFileSync('scripts/pano/forklift.py', 'utf8')).toMatch(/BUDGET = 3500 if HI else 1100/)
})
