// 能源全景：按布局数据建的车间（焊接）。设备不重叠、不压通道、不挡门；机器人枪尖真到焊点；模型换上后尺寸和数据里写的一致；放得干净。
import { test, expect, vi } from 'vitest'
import { readFileSync, existsSync } from 'node:fs'
import { installCanvas } from './pano-canvas.js'

installCanvas()
const THREE = await import('three')
const { GLTFLoader } = await import('three/addons/loaders/GLTFLoader.js')
const { SHOP_PLAN } = await import('../src/pano/layout/shops-demo.js')
const { BUILDINGS } = await import('../src/pano/layout/yanmar.js')
const { expand, sectionsOf, bayZ, SIZE, MODULES } = await import('../src/pano/shops/plan.js')
const { ARM, solve } = await import('../src/pano/shops/robot.js')
const { buildShop, upgradeShops } = await import('../src/pano/shops/shop.js')
const { buildInterior } = await import('../src/pano/interior.js')
const main = BUILDINGS.find((b) => b.kind === 'plant'), IDS = Object.keys(SHOP_PLAN.shops)
const glb = (n) => { const b = readFileSync(`public/pano/${n}`); return new GLTFLoader().parseAsync(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength), '').then((g) => g.scene) }
const foot = (b) => { const c = Math.abs(Math.cos(b.r)), s = Math.abs(Math.sin(b.r)), w = b.w * c + b.d * s, d = b.w * s + b.d * c; return [b.x - w / 2, b.x + w / 2, b.z - d / 2, b.z + d / 2] }
const hit = (a, b, e = 0.01) => a[0] < b[1] - e && a[1] > b[0] + e && a[2] < b[3] - e && a[3] > b[2] + e

test('布局数据：工段首尾相接铺满车间；每块设备在自己工段里、互不重叠、不压主通道和横向通道（门前要空着）', () => {
  for (const id of IDS) {
    const zn = main.zones.find((z) => z.id === id), shop = SHOP_PLAN.shops[id], secs = sectionsOf(id)
    expect(secs[0].bays[0]).toBe(0); expect(secs.at(-1).bays[1]).toBe(main.bays - 1)
    for (let i = 1; i < secs.length; i++) expect(secs[i].bays[0]).toBe(secs[i - 1].bays[1] + 1)
    for (const d of main.doors) expect(shop.cross, `第 ${d} 个柱距的门对着横向通道`).toContain(d)
    const all = secs.flatMap((s) => { const e = expand(s); for (const b of e.blocks) { const f = foot(b); expect(f[0] >= zn.x[0] && f[1] <= zn.x[1] && f[2] >= e.rect[2] - 0.01 && f[3] <= e.rect[3] + 0.01, `${s.id} 里 ${b.x},${b.z} 出界`).toBe(true) } return e.blocks.map(foot) })
    expect(all.length).toBeGreaterThan(50)
    const lanes = [...shop.aisles.map((x) => [x - shop.aisleW / 2, x + shop.aisleW / 2, main.rect[2], main.rect[3]]), ...shop.cross.map((b) => [zn.x[0], zn.x[1], bayZ(b) - 2.2, bayZ(b) + 2.2])]
    all.forEach((a, i) => { for (const l of lanes) expect(hit(a, l), `第 ${i} 块压在通道上`).toBe(false); for (let j = i + 1; j < all.length; j++) expect(hit(a, all[j]), `第 ${i} 和 ${j} 块重叠 ${a} / ${all[j]}`).toBe(false) })
  }
})

test('柱子不落在设备占地和通道里；走动的人和叉车只在主通道上', () => {
  for (const id of IDS) {
    const shop = SHOP_PLAN.shops[id], secs = sectionsOf(id).map((s) => expand(s)), cols = secs.flatMap((s) => s.items.column)
    expect(cols.length).toBeGreaterThan(20)
    for (const c of cols) { const f = [c.x - 0.35, c.x + 0.35, c.z - 0.38, c.z + 0.38]; for (const b of secs.flatMap((s) => s.blocks)) expect(hit(f, foot(b)), `柱子 ${c.x},${c.z}`).toBe(false); for (const a of shop.aisles) expect(Math.abs(c.x - a)).toBeGreaterThan(shop.aisleW / 2 + 0.35) }
    for (const [x, a, b] of [...shop.walks, ...shop.trucks]) { expect(shop.aisles).toContain(x); expect(a >= 0 && b <= main.bays - 1 && b > a).toBe(true) }
  }
})

test('模块里的设备跟着整块一起转：和 three 的转法一致（转角写反，工位会左右翻）', () => {
  const s = sectionsOf('weld').find((x) => x.put.robotCell), e = expand(s), at = s.put.robotCell, n = MODULES.robotCell.items.filter(([k]) => k === 'panel'); expect(n.length).toBe(1)
  at.forEach(([x, b, r], i) => { const [, lx, lz] = n[0], v = new THREE.Vector3(lx, 0, lz).applyAxisAngle(new THREE.Vector3(0, 1, 0), r); expect(e.items.panel[i].x).toBeCloseTo(x + v.x, 5); expect(e.items.panel[i].z).toBeCloseTo(bayZ(b) + v.z, 5) })
})

test('机器人：够得着的目标枪尖正好到；三节首尾相连；够不着时朝目标伸直，不出 NaN', () => {
  for (const t of [[1.4, 1.16, 0.3], [1.2, 1.5, -0.9], [0.9, 0.8, 1.1], [-1.5, 1.2, 0.2]]) {
    const k = solve(5, -3, [5 + t[0], t[1], -3 + t[2]]); for (let i = 0; i < 3; i++) expect(k.tip[i]).toBeCloseTo([5 + t[0], t[1], -3 + t[2]][i], 4)
    expect(Math.hypot(...k.elbow.map((v, i) => v - k.shoulder[i]))).toBeCloseTo(ARM.upper, 4); expect(Math.hypot(...k.tip.map((v, i) => v - k.elbow[i]))).toBeCloseTo(Math.hypot(...ARM.tip), 4)
    expect(k.elbow[1], '肘朝上').toBeGreaterThan(k.tip[1])
    // 按模型的装配方式把枪尖放回去，也要落在目标上（转角方向写反会红）
    const q = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 1, 0), k.yaw).multiply(new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0, 0, 1), k.fore))
    const p = new THREE.Vector3(...ARM.tip, 0).applyQuaternion(q).add(new THREE.Vector3(...k.elbow)); expect(p.distanceTo(new THREE.Vector3(...k.tip))).toBeLessThan(1e-4)
  }
  const far = solve(0, 0, [9, 1, 0]); expect(far.tip.every(Number.isFinite)).toBe(true); expect(far.tip[0]).toBeGreaterThan(1.8); expect(far.tip[0]).toBeLessThan(2.4)
})

test('动起来：弧光跟着枪尖、都在工件上方，会熄灭也会再起弧；工人和叉车在走', () => {
  const g = buildShop('weld', { hi: false }), w = g.getObjectByName('weld-cells'), tips = w.children.find((o) => o.isPoints).geometry.attributes.position, posi = sectionsOf('weld').flatMap((s) => expand(s).items.posi || [])
  const pool = w.getObjectByName('arc-pools'), m = new THREE.Matrix4(), x0 = (i) => tips.getX(i), z0 = (i) => tips.getZ(i); let lit = 0, dark = 0
  for (let t = 0; t < 12; t += 0.37) { w.userData.tick(t); for (let i = 0; i < tips.count; i++) { pool.getMatrixAt(i, m); if (tips.getY(i) < 0) { dark++; expect(m.elements[13], '熄了光圈也没了').toBeLessThan(0); continue } lit++; const x = tips.getX(i), z = tips.getZ(i); expect(tips.getY(i)).toBeCloseTo(1.16, 1); expect(m.elements[13], '地上的光圈跟着亮').toBeCloseTo(0.04, 2); expect(Math.hypot(m.elements[12] - x0(i), m.elements[14] - z0(i))).toBeLessThan(1e-3); expect(Math.min(...posi.map((p) => Math.hypot(p.x - x, p.z - z)))).toBeLessThan(1.75) } }
  const k = lit / (lit + dark); expect(k, '同时在焊的比例').toBeGreaterThan(0.2); expect(k).toBeLessThan(0.55)
  const moving = []; g.traverse((o) => { if (o.userData.kind === 'forklift' || (o.userData.kind === 'people' && o.userData.list.some((p) => p.path && p.pose !== 'sit'))) moving.push(o) })
  expect(moving.length).toBeGreaterThanOrEqual(2)
  // 车间里的人和叉车：提亮，脚下有软影，跟着走；开车坐着的人没有
  for (const c of moving) { expect(c.children[0].material.color.r).toBeGreaterThan(1.2); const s = c.getObjectByName('ground'); expect(s.instanceMatrix).toBe(c.children[0].instanceMatrix); c.userData.swap({ body: new THREE.BoxGeometry() }); expect(c.getObjectByName('ground').instanceMatrix, '换模型后').toBe(c.children[0].instanceMatrix); expect(c.children[0].material.color.r).toBeGreaterThan(1.2) }
  g.traverse((o) => { if (o.userData.kind === 'people' && o.userData.list.every((p) => p.pose === 'sit')) expect(o.getObjectByName('ground')).toBeFalsy() })
})

for (const [tier, file] of [['高模', 'shop.glb'], ['低模', 'shop-lo.glb']]) test(`${tier}：每种设备都有模型，大小和数据里写的占地一致，落在地上；换上后没有方盒留下`, async () => {
  const scene = await glb(file), g = buildShop('weld', { hi: false }), eq = []; g.traverse((o) => { if (o.name.startsWith('eq-')) eq.push(o) })
  const before = new Map(eq.map((o) => [o, o.children[0].geometry])), gone = eq.map((o) => vi.spyOn(o.children[0].geometry, 'dispose'))
  await upgradeShops([g], { hi: tier === '高模' }, async () => scene, async () => new THREE.Texture())
  expect(eq.length).toBeGreaterThan(15); for (const s of gone) expect(s).toHaveBeenCalled()
  for (const o of eq) {
    const k = o.userData.kind, b = new THREE.Box3(); expect(o.children.some((c) => c.geometry === before.get(o)), k).toBe(false)
    let tris = 0; for (const c of o.children) { c.geometry.computeBoundingBox(); b.union(c.geometry.boundingBox); tris += c.geometry.index.count / 3; expect(c.geometry.attributes.color, k).toBeTruthy() }
    expect(tris, k).toBeLessThan(tier === '高模' ? 1300 : 450)
    if (!SIZE[k]) continue
    const s = b.getSize(new THREE.Vector3()); expect(b.min.y, `${k} 着地`).toBeCloseTo(0, 1)
    if (k !== 'bench' && k !== 'column') { expect(s.x, `${k} 宽`).toBeLessThan(SIZE[k][0] + 0.12); expect(s.z, `${k} 深`).toBeLessThan(SIZE[k][1] + 0.12) }
  }
  const tip = new THREE.Box3(); for (const c of eq.find((o) => o.userData.kind === 'robot3').children) { c.geometry.computeBoundingBox(); tip.union(c.geometry.boundingBox) }
  expect(tip.max.x, '枪尖位置和 ARM 对得上').toBeCloseTo(ARM.tip[0], 1)
})

test('烘焙光：每个工段一张、文件在、合计不到 200 KB；加载好才挂上；页面关了就不挂并放掉', async () => {
  const ids = IDS.flatMap((i) => sectionsOf(i).map((s) => s.id)); let kb = 0
  for (const id of ids) { const f = `public/pano/light-${id}.webp`; expect(existsSync(f), f).toBe(true); kb += readFileSync(f).length / 1024 }
  expect(kb).toBeLessThan(200)
  const empty = async () => new THREE.Group(), floors = (g) => g.children.filter((o) => o.userData.light)
  const a = buildShop('weld', { hi: false }), asked = []; await upgradeShops([a], {}, empty, async (u) => { asked.push(u); return new THREE.Texture() })
  expect(floors(a).length).toBe(sectionsOf('weld').length); for (const f of floors(a)) expect(f.material.lightMap, f.name).toBeTruthy(); expect(asked.length).toBe(floors(a).length)
  const b = buildShop('weld', { hi: false }), t = new THREE.Texture(), off = vi.spyOn(t, 'dispose'); await upgradeShops([b], { alive: () => false }, empty, async () => t)
  expect(floors(b).every((f) => !f.material.lightMap)).toBe(true); expect(off).toHaveBeenCalled()
})

test('放掉：几何体、材质、地坪贴图和烘焙光都释放', async () => {
  const it = buildInterior({ hi: false }), g = it.zones.get('weld'); await upgradeShops([g], {}, async () => new THREE.Group(), async () => new THREE.Texture())
  const spies = [], watch = (o, n) => spies.push([n, vi.spyOn(o, 'dispose')])
  g.traverse((o) => { if (o.geometry) watch(o.geometry, `${o.name} 几何体`); if (o.userData.light) { watch(o.material, '地坪'); watch(o.material.map, '地坪贴图'); watch(o.material.lightMap, '烘焙光') } if (o.isPoints) watch(o.material, '弧光') })
  for (const [k, m] of Object.entries(g.userData.kit)) watch(m, `材质 ${k}`)
  it.dispose(); expect(spies.length).toBeGreaterThan(40); for (const [n, s] of spies) expect(s, n).toHaveBeenCalled()
})
