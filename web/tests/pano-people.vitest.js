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
const { workers, forklifts, along, poseWeights, crewGeos, upgradeCrews, STRIDE, COAT, drivers, loads } = await import('../src/pano/people.js')
const { buildInterior, loadingBay, crewsOf, BANDS } = await import('../src/pano/interior.js')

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

test('每帧更新真的送到显卡：矩阵和形变贴图版本号都涨；走的人腿在换步；上衣颜色换 GLB 后还在', async () => {
  const g = workers([{ pose: 'walk', path: { a: [0, 0], b: [9, 0], v: 1 }, coat: COAT.move }, { x: 2, z: 5 }]); await upgradeCrews([g], { hi: false }, load)
  const im = g.children[0], coat = g.getObjectByName('people-coat'), c = new THREE.Color(), v = () => [im.instanceMatrix.version, im.morphTexture.version], a = v()
  coat.getColorAt(0, c); expect(c.getHex()).toBe(COAT.move); coat.getColorAt(1, c); expect(c.getHex()).toBe(COAT.line)
  const legs = (t) => { g.userData.tick(t); const o = { morphTargetInfluences: Array(POSES.length).fill(-1) }; im.getMorphAt(0, o); return o.morphTargetInfluences }, dict = crewGeos(await load('people-lo.glb')).dict
  for (const t of [0.2, 1.1, 2.5]) { const got = legs(t), want = poseWeights('walk', t, 0, t); for (const [k, j] of Object.entries(dict)) expect(got[j], `${t} 秒 ${k}`).toBeCloseTo(want[k] || 0, 5) }
  v().forEach((n, i) => expect(n, ['矩阵', '形变'][i]).toBe(a[i] + 3))
})

test('叉车、司机、货是一体的：一直同一个朝向，司机在车中心后面、货在车中心上', () => {
  const list = [{ path: { a: [0, 0], b: [12, 4], v: 2 } }, { x: 5, z: 9, r: 1 }], [f, d, l] = [forklifts(list), workers(drivers(list)), loads(list)], M = (g, i) => { const m = new THREE.Matrix4(); g.children[0].getMatrixAt(i, m); return m }
  for (let t = 0; t < 20; t += 0.7) { for (const g of [f, d, l]) g.userData.tick(t); for (const i of [0, 1]) {
    const inv = M(f, i).invert(), [a, b] = [d, l].map((g) => inv.clone().multiply(M(g, i))); expect(a.elements[0], `${t} 秒司机朝向`).toBeCloseTo(1, 4); expect(b.elements[0], `${t} 秒货的朝向`).toBeCloseTo(1, 4)
    expect(a.elements[12]).toBeCloseTo(-0.36, 4); expect(a.elements[14]).toBeCloseTo(0, 4); expect(Math.hypot(b.elements[12], b.elements[14])).toBeLessThan(1e-4) } }
})

test('总装线上的人都面朝自己那条线的机器', () => {
  const zone = buildInterior().zones.get('asm'), ppl = crewsOf(zone).filter((c) => c.userData.kind === 'people').flatMap((c) => c.userData.list).filter((p) => !p.path && p.pose !== 'sit')
  let n = 0
  for (const p of ppl) { const z = BANDS.slice(1, 4).map(([a, b]) => (a + b) / 2).find((v) => Math.abs(v - p.z) < 2.5); if (z === undefined) continue; n++; expect(-Math.sin(p.r) * Math.sign(z - p.z), `${p.x.toFixed(1)},${p.z.toFixed(1)} 背对机器`).toBeGreaterThan(0.9) }
  expect(n).toBeGreaterThan(30)
})

test('贴图里的权重和动作一致：用到的照写，没用到的是 0', async () => {
  const g = workers([{ x: 0, z: 0, pose: 'squat' }, { x: 2, z: 0, pose: 'work', ph: 1 }]); await upgradeCrews([g], { hi: false }, load); g.userData.tick(2)
  const im = g.children[0], names = Object.entries(crewGeos(await load('people-lo.glb')).dict)
  for (const [i, w] of [[0, poseWeights('squat', 2)], [1, poseWeights('work', 2, 1)]]) { const o = { morphTargetInfluences: names.map(() => -1) }; im.getMorphAt(i, o); for (const [k, j] of names) expect(o.morphTargetInfluences[j], k).toBeCloseTo(w[k] || 0, 5) }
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
/** 量很多遍的距离检查：只在太近时才报，省掉几十万次断言（慢机器上会超时） */
const apart = (d, min, what) => { if (!(d > min)) expect.fail(`${what()}：相距 ${d.toFixed(2)}，至少要 ${min}`) }
test('站位：人和人、人和柱子不重叠；每台叉车都有司机跟着；跑 2 分钟都不碰柱子', () => {
  const it = buildInterior()
  for (const [id, zone] of it.zones) {
    zone.visible = true
    const crews = crewsOf(zone).filter((c) => c.userData.list), ppl = crews.filter((c) => c.userData.kind === 'people'), fk = crews.filter((c) => c.userData.kind === 'forklift')
    const cols = []; zone.traverse((o) => { if (!o.isMesh || o.isInstancedMesh || o.material.name === 'x') return; const p = o.geometry.attributes.position; if (o.parent === zone && p.count) for (let i = 0; i < p.count; i++) if (p.getY(i) > 9.9) cols.push([p.getX(i), p.getZ(i)]) })
    if (id === 'asm') expect(cols.length, '没找到柱子，等于没查').toBeGreaterThan(8)   // 按数据建的车间，柱子在 pano-shop 里查
    for (let t = 0; t < 120; t += 0.9) {
      it.update(t)
      for (const c of crews) c.userData.list.forEach((p, i) => { if (!p.path) return; const v = mat(c.children[0], i), R = c.userData.kind === 'forklift' ? 0.62 : 0.3; for (const [x, z] of cols) apart(Math.hypot(v.x - x, v.z - z), R, () => `${id} ${c.name} 碰柱子 ${x},${z}`) })
      for (const f of fk) f.userData.list.forEach((_, i) => { const v = mat(f.children[0], i); expect(ppl.some((c) => c.userData.list.some((p, k) => p.pose === 'sit' && mat(c.children[0], k).distanceTo(v) < 0.4)), `${id} 叉车没人开`).toBe(true) })
    }
    // 走动的人、跑着的叉车和所有人：一路都不撞（叉车按圆算：中心到人 1 m；司机坐在车上，不算）
    const all = crews.filter((c) => c.userData.kind !== 'load').flatMap((c) => c.userData.list.map((p, i) => ({ p, i, c, R: c.userData.kind === 'forklift' ? 0.75 : 0.25 })).filter((o) => o.p.pose !== 'sit'))
    const movers = all.filter((o) => o.p.path)
    for (let t = 0; movers.length && t < 240; t += 0.5) {
      it.update(t); const pos = all.map((o) => mat(o.c.children[0], o.i))
      movers.forEach((a) => { const k = all.indexOf(a); all.forEach((b, j) => { if (a === b) return; apart(Math.hypot(pos[k].x - pos[j].x, pos[k].z - pos[j].z), a.R + b.R, () => `${id} 第 ${t} 秒 ${a.c.name}#${a.i} 撞上 ${b.c.name}#${b.i}`) }) })
    }
    const still = ppl.flatMap((c) => c.userData.list.filter((p) => !p.path && p.pose !== 'sit'))
    still.forEach((a, i) => still.slice(i + 1).forEach((b) => expect(Math.hypot(a.x - b.x, a.z - b.z), `${id} 两个人叠在一起 ${a.x.toFixed(1)},${a.z.toFixed(1)}`).toBeGreaterThan(0.6)))
  }
})

test('人不站进机器、料架和柱子里：站着的位置、走动的整条路线，躯干范围内没有别的东西', () => {
  for (const [id, zone] of buildInterior().zones) {
    const cells = new Map(), key = (x, z) => x * 10007 + z, crews = crewsOf(zone).filter((c) => c.userData.list), all = [], at = new THREE.Vector3(); let n = 0
    const put = (x, y, z, who) => { const b = new THREE.Box3(new THREE.Vector3(x - 0.12, y + 1, z - 0.12), new THREE.Vector3(x + 0.12, y + 1.4, z + 0.12)), c = { b, who, ray: new THREE.Ray(new THREE.Vector3(x, y + 1.21, z), new THREE.Vector3(1, 0, 0)), near: 4, inside: '' }; n++; all.push(c); for (let i = 0; i < 4; i++) { const k = key(Math.floor(x) + i, Math.floor(z)); cells.set(k, [...(cells.get(k) || []), c]) } }
    for (const c of crews) if (c.userData.kind === 'people') c.userData.list.forEach((p, i) => { const who = `${id} ${p.pose}#${i}`; if (p.path) for (let d = 0; d < 400; d += 0.4) { const q = along(p.path, d); put(q.x, 0, q.z, who) } else if (p.pose !== 'sit') put(p.x, p.y || 0, p.z, who) })
    if (['asm', 'weld'].includes(id)) expect(n).toBeGreaterThan(1000)
    const tri = new THREE.Triangle(), V = [tri.a, tri.b, tri.c], m = new THREE.Matrix4(), hit = new Set(); zone.updateMatrixWorld(true)
    zone.traverse((o) => {
      for (let q = o; q; q = q.parent) if (crews.includes(q)) return
      if (!o.isMesh) return
      const p = o.geometry.attributes.position, ix = o.geometry.index, cnt = ix ? ix.count : p.count
      for (let k = 0; k < (o.isInstancedMesh ? o.count : 1); k++) {
        if (o.isInstancedMesh) { o.getMatrixAt(k, m); m.premultiply(o.matrixWorld) } else m.copy(o.matrixWorld)
        for (let i = 0; i < cnt; i += 3) {
          V.forEach((v, j) => v.fromBufferAttribute(p, ix ? ix.getX(i + j) : i + j).applyMatrix4(m))
          if (Math.max(V[0].y, V[1].y, V[2].y) < 1 || Math.min(V[0].y, V[1].y, V[2].y) > 1.7) continue
          const xs = V.map((v) => v.x), zs = V.map((v) => v.z)
          for (let x = Math.floor(Math.min(...xs) - 0.12); x <= Math.max(...xs) + 0.12; x++) for (let z = Math.floor(Math.min(...zs) - 0.12); z <= Math.max(...zs) + 0.12; z++) for (const c of cells.get(key(x, z)) || []) {
            if (c.b.intersectsTriangle(tri)) hit.add(`${c.who} 碰到东西 @${c.b.min.x.toFixed(1)},${c.b.min.z.toFixed(1)}`)
            // 整个人在大箱子里碰不到面：往 +x 看，最近的一面是背面就是在里头
            if (c.ray.intersectTriangle(...V, false, at) && at.x - c.ray.origin.x < c.near) { c.near = at.x - c.ray.origin.x; c.inside = tri.getNormal(new THREE.Vector3()).x > 0 }
          }
        }
      }
    })
    for (const c of all) if (c.inside) hit.add(`${c.who} 在东西里面 @${c.ray.origin.x.toFixed(1)},${c.ray.origin.z.toFixed(1)}`)
    expect([...hit].slice(0, 20)).toEqual([])
  }
})

test('换 GLB：矩阵和颜色接着用、旧的放掉、有姿势；关了页面不换；失败抛出；看不见的车间不更新', async () => {
  const list = [{ x: 1, z: 2, r: 0.5, pose: 'work', helmet: 0xff0000 }, { pose: 'walk', path: { a: [0, 0], b: [9, 0], v: 1 } }], g = workers(list), f = forklifts([{ x: 4, z: 4 }])
  const old = g.children[0].geometry, at = mat(g.children[0], 0), left = new Set(); let gone = 0; old.addEventListener('dispose', () => gone++)
  const watch = () => { for (const im of [...g.children, ...f.children]) for (const r of [im.geometry, im.material, im.morphTexture]) if (r) { left.add(r); r.addEventListener('dispose', () => left.delete(r)) } return left.size }   // 记下现在用着的几何体、材质、形变贴图，放掉一个划掉一个
  await expect(upgradeCrews([g, f], { hi: false }, () => Promise.reject(new Error('404')))).rejects.toThrow('404')
  await upgradeCrews([g, f], { hi: false, alive: () => false }, load); expect(g.children[0].geometry).toBe(old); expect(gone).toBe(0)
  expect(watch()).toBe(10); await upgradeCrews([g, f], { hi: false }, load); expect(left.size, '程序版没放干净').toBe(0)
  expect(watch()).toBe(11); await upgradeCrews([g, f], { hi: false }, load); expect(left.size, '带形变的没放干净').toBe(0)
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

// 道具按颜色认：橙色的扳手机身、蓝灰的平板屏幕
const PROP = { 扳手: { hex: [0.584, 0.162, 0.012], used: ['workA', 'workB', 'reach'] }, 平板: { hex: [0.275, 0.485, 0.584], used: ['tablet'] } }
for (const name of ['people.glb', 'people-lo.glb']) test(`${name} 道具：扳手只在干活、举手时拿在右手，平板只在看平板时端在身前；其余姿势都藏在身体里`, async () => {
  const { geos, dict } = crewGeos(await load(name)), p = geos.body.attributes.position, c = geos.body.attributes.color
  const at = (hex, pose) => { const d = pose && geos.body.morphAttributes.position[dict[pose]], out = []; for (let i = 0; i < p.count; i++) if (hex.every((h, k) => Math.abs(c.getComponent(i, k) - h) < 0.01)) { const v = new THREE.Vector3().fromBufferAttribute(p, i); if (d) v.add(new THREE.Vector3().fromBufferAttribute(d, i)); out.push(v) } expect(out.length).toBeGreaterThan(7); return new THREE.Box3().setFromPoints(out) }
  for (const [what, { hex, used }] of Object.entries(PROP)) for (const pose of [null, ...POSES]) {
    const b = at(hex, pose), v = b.getCenter(new THREE.Vector3()), size = b.getSize(new THREE.Vector3()).length()
    if (used.includes(pose)) { expect(Math.hypot(v.x, v.z), `${pose} 的${what}该拿在手里`).toBeGreaterThan(0.35); expect(size).toBeGreaterThan(0.15); if (what === '扳手') expect(v.z, `${pose} 在右手`).toBeGreaterThan(0.1) }
    else { expect(Math.hypot(v.x, v.z), `${pose} 的${what}露在外面`).toBeLessThan(0.1); expect(size, `${pose} 的${what}没缩起来`).toBeLessThan(0.13) }
  }
  expect(at(PROP.扳手.hex, 'reach').getCenter(new THREE.Vector3()).y).toBeGreaterThan(1.7)
})

test('建模脚本里的面数预算和这里一样', () => {
  expect(readFileSync('scripts/pano/people.py', 'utf8')).toMatch(/BUDGET = 2200 if HI else 800/); expect(readFileSync('scripts/pano/forklift.py', 'utf8')).toMatch(/BUDGET = 3500 if HI else 1100/)
})
