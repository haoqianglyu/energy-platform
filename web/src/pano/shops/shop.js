// 按布局数据建一个车间：设备（Blender 模型，没到时是同样大小的方盒）、每个工段一块带烘焙光的地坪、行车、管线、会动的焊接机器人和弧光。
import * as THREE from 'three'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import { BUILDINGS } from '../layout/yanmar.js'
import { workers, forklifts, drivers, loads, lift, COAT } from '../people.js'
import { rng, glow, canvas, tex } from '../textures.js'
import { expand, sectionsOf, bayZ, BAY, SIZE } from './plan.js'
import { ARM, solve } from './robot.js'

const P = BUILDINGS.find((b) => b.kind === 'plant'), BASE = (import.meta.env?.BASE_URL || '/') + 'pano/', RAIL = 7.35
const WELD = 0.42   // 一轮里有多大比例在焊，其余时间抬枪、回位、等上料
const X = new THREE.Vector3(1, 0, 0), Y = new THREE.Vector3(0, 1, 0), Z = new THREE.Vector3(0, 0, 1), ONE = new THREE.Vector3(1, 1, 1)
/** 揭顶后车间是画面里最亮的地方：外面的月光压低，车间里的设备和人自己提亮 */
const LIFT = 1.7
const MATS = {
  body: () => new THREE.MeshStandardMaterial({ vertexColors: true, color: new THREE.Color().setScalar(LIFT), roughness: 0.62, metalness: 0.05 }),
  metal: () => new THREE.MeshStandardMaterial({ vertexColors: true, color: new THREE.Color().setScalar(LIFT), roughness: 0.42, metalness: 0.65 }),
  glow: () => new THREE.MeshBasicMaterial({ vertexColors: true }),
  glass: () => new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.15, transparent: true, opacity: 0.36, depthWrite: false, side: THREE.DoubleSide }),
}
const bare = (g, hex) => { const o = g.index ? g.toNonIndexed() : g, c = new THREE.Color(hex), n = o.attributes.position.count, a = new Float32Array(n * 3); o.deleteAttribute('uv'); for (let i = 0; i < n; i++) c.toArray(a, i * 3); o.setAttribute('color', new THREE.BufferAttribute(a, 3)); return o }
const bx = (hex, w, h, d, x, y, z) => bare(new THREE.BoxGeometry(w, h, d).translate(x, y, z), hex)
/** GLB 没到时的替身：同样大小的方盒 */
const SUB = { robot0: [0.5, 0.95, 0.5], robot1: [0.4, 0.5, 0.4], robot2: [0.22, 0.95, 0.22], robot3: [1.1, 0.16, 0.16], fixture: [3.7, 0.3, 1.1], crane: [21.4, 0.9, 2.2], hoist: [1.6, 0.8, 1.8] }
const stub = (k) => { const s = SUB[k] || [SIZE[k][0], SIZE[k][2], SIZE[k][1]]; return { body: bx(/^robot/.test(k) ? 0xd8631a : 0x8a9196, s[0], s[1], s[2], k === 'robot3' ? 0.55 : 0, k === 'fixture' ? 0 : s[1] / 2, 0) } }

/** 一种设备的很多份。mats = 每份的矩阵数组；swap 换几何体，set 改一份的位置 */
function many(kind, mats, mat, live = false) {
  const g = new THREE.Group(); g.name = 'eq-' + kind; g.userData = { kind }
  const swap = (geos) => {
    for (const o of [...g.children]) { g.remove(o); o.geometry.dispose(); o.dispose() }
    for (const [k, geo] of Object.entries(geos)) {
      const im = new THREE.InstancedMesh(geo, mat(k), mats.length); im.name = `${kind}-${k}`
      mats.forEach((m, i) => im.setMatrixAt(i, m)); im.castShadow = k === 'body' || k === 'metal'; im.receiveShadow = k !== 'glow'
      if (live) im.frustumCulled = false; else im.computeBoundingSphere()
      g.add(im)
    }
  }
  g.userData.swap = swap; g.userData.mats = mats
  g.userData.flush = () => { for (const im of g.children) { mats.forEach((m, i) => im.setMatrixAt(i, m)); im.instanceMatrix.needsUpdate = true } }
  swap(stub(kind)); return g
}
const M4 = (x, y, z, r = 0) => new THREE.Matrix4().compose(new THREE.Vector3(x, y, z), new THREE.Quaternion().setFromAxisAngle(Y, r), ONE)

const LINE = '#c2a033'
/** 工段地坪：环氧地坪 + 通道、工位线、磨损；烘焙光贴图到了再亮起来（没到时用均匀的光） */
function floor(s, shop, px) {
  const [x0, x1, z0, z1] = s.rect, w = x1 - x0, d = z1 - z0, r = rng(Math.round(z0 * 7 + x0)), half = shop.aisleW / 2
  const cross = shop.cross.map((b) => bayZ(b)).filter((z) => z > z0 && z < z1)
  const map = tex(canvas(Math.round(w * px), Math.round(d * px), (g) => {
    g.scale(px, px); g.translate(-x0, -z0)
    const R = (c, a, b, e, f) => { g.fillStyle = c; g.fillRect(a, b, e - a, f - b) }
    R('#a9b2b3', x0, z0, x1, z1)
    for (let i = 0; i < w * d * 0.35; i++) { g.fillStyle = r() < 0.5 ? `rgba(38,46,46,${r() * 0.07})` : `rgba(214,222,218,${r() * 0.06})`; const q = 0.2 + r() * r() * 3.2; g.fillRect(x0 + r() * w, z0 + r() * d, q, q * (0.3 + r())) }
    g.strokeStyle = 'rgba(30,36,36,0.28)'; g.lineWidth = 0.03; for (let x = x0; x <= x1; x += 5.75) { g.beginPath(); g.moveTo(x, z0); g.lineTo(x, z1); g.stroke() }
    for (let z = Math.ceil(z0 / 6) * 6; z < z1; z += 6) { g.beginPath(); g.moveTo(x0, z); g.lineTo(x1, z); g.stroke() }
    // 通道：深一点的底色、两侧黄线、叉车磨出来的轮印；横向通道对着内墙的门
    for (const a of shop.aisles) R('#8b9496', a - half, z0, a + half, z1)
    for (const z of cross) R('#8b9496', x0, z - 2.2, x1, z + 2.2)
    const open = (z) => cross.some((c) => Math.abs(z - c) < 2.2)
    for (const a of shop.aisles) for (const e of [-1, 1]) for (let z = z0; z < z1; z += 0.5) if (!open(z + 0.25)) R(LINE, a + e * half - 0.06, z, a + e * half + 0.06, Math.min(z1, z + 0.5))
    for (const z of cross) for (const e of [-1, 1]) for (let x = x0; x < x1; x += 0.5) if (!shop.aisles.some((a) => Math.abs(x + 0.25 - a) < half)) R(LINE, x, z + e * 2.2 - 0.06, x + 0.5, z + e * 2.2 + 0.06)
    for (const z of cross) for (const a of shop.aisles) for (let k = -3; k <= 3; k++) R('rgba(226,228,222,0.75)', a + k * 0.56 - 0.16, z - 2.1, a + k * 0.56 + 0.16, z - 0.5)   // 人行横道
    for (const a of shop.aisles) for (const o of [-1.25, -0.35, 0.45, 1.3]) for (let i = 0; i < d / 3; i++) { const z = z0 + r() * d; R(`rgba(20,22,22,${0.03 + r() * 0.07})`, a + o - 0.1 + r() * 0.12, z, a + o + 0.1 + r() * 0.12, z + 2 + r() * 7) }
    // 工位框：黄线；危险区斜纹；设备脚下的油渍、焊接工位的黑灰
    for (const b of s.blocks) {
      g.save(); g.translate(b.x, b.z); g.rotate(-b.r); const W = b.w / 2 + 0.1, D = b.d / 2 + 0.1, big = b.d > 5
      if (big) { const gr = g.createRadialGradient(0, 0, 0, 0, 0, 3.6); gr.addColorStop(0, 'rgba(22,22,22,0.4)'); gr.addColorStop(1, 'rgba(22,22,22,0)'); g.fillStyle = gr; g.fillRect(-W, -D, W * 2, D * 2) }
      g.strokeStyle = big ? LINE : 'rgba(214,216,210,0.7)'; g.lineWidth = 0.08; g.strokeRect(-W, -D, W * 2, D * 2)
      if (b.hatch) { const [a, e, c, f] = b.hatch; g.beginPath(); g.rect(a, c, e - a, f - c); g.clip(); R(LINE, a, c, e, f); g.strokeStyle = '#2e3033'; g.lineWidth = 0.2; for (let x = a - 1; x < e + 1; x += 0.5) { g.beginPath(); g.moveTo(x, f); g.lineTo(x + f - c, c); g.stroke() } }
      g.restore()
    }
  }), { repeat: false, aniso: 16 })
  const geo = new THREE.PlaneGeometry(w, d).rotateX(-Math.PI / 2).translate((x0 + x1) / 2, 0.02, (z0 + z1) / 2); geo.setAttribute('uv1', geo.attributes.uv)
  const mat = new THREE.MeshStandardMaterial({ map, color: 0xb0b0b0, roughness: 0.48, metalness: 0.05, envMapIntensity: 0.5 }), m = new THREE.Mesh(geo, mat)
  m.receiveShadow = true; m.name = 'floor-' + s.id; m.userData.light = s.id
  return m
}

/** 行车轨道梁、桥架和气管、除尘风管：都沿进深走，按柱列来（示意） */
function lines(shop, secs, halls) {
  const z0 = P.rect[2] + 0.5, z1 = P.rect[3] - 0.5, L = z1 - z0, zc = (z0 + z1) / 2, out = []
  halls.forEach((x, i) => { for (const e of [-1, 1]) { if ((i === 0 && e < 0) || (i === halls.length - 1 && e > 0)) continue; const o = i === 0 ? 0.5 : i === halls.length - 1 ? -0.5 : 0; out.push(bx(0x7d848a, 0.26, 0.46, L, x + o + e * 0.45, RAIL - 0.26, zc)) } })
  for (const x of halls.slice(1, -1)) { [0x2f6fa5, 0x4b8a63, 0xb7bcbd].forEach((c, k) => out.push(bare(new THREE.CylinderGeometry(0.07, 0.07, L, 8).rotateX(Math.PI / 2).translate(x - 0.28 + k * 0.2, 5.6, zc), c))); out.push(bx(0x747c81, 0.5, 0.1, L, x, 5.95, zc)) }
  // 除尘总管：有机器人工位的那几排，沿工位背后走，每个工位一根支管
  const rows = new Map(); for (const s of secs) for (const p of s.items.posi || []) { const back = Math.round((p.x - Math.sin(p.r) * 4.2) * 10) / 10; if (!rows.has(back)) rows.set(back, []); rows.get(back).push(p.z) }
  for (const [x, zs] of rows) { const a = Math.min(...zs) - 3, b = Math.max(...zs) + 3; out.push(bare(new THREE.CylinderGeometry(0.2, 0.2, b - a, 14).rotateX(Math.PI / 2).translate(x, 4.9, (a + b) / 2), 0x70777b)); for (const z of zs) out.push(bare(new THREE.CylinderGeometry(0.1, 0.1, 2.3, 10).translate(x, 3.7, z), 0x70777b)) }
  return mergeGeometries(out.map((g) => { g.deleteAttribute('uv'); return g }), false)
}

/** 会动的焊接机器人 + 慢慢翻转的工装 + 弧光、焊花 */
function weldCells(secs, mat) {
  const bots = [], fix = []
  for (const s of secs) { for (const p of s.items.robot || []) bots.push(p); for (const p of s.items.fixture || []) fix.push(p) }
  const cell = (b) => fix.reduce((m, p) => (Math.hypot(p.x - b.x, p.z - b.z) < Math.hypot(m.x - b.x, m.z - b.z) ? p : m))
  const jobs = bots.map((b, i) => { const c = cell(b), ux = Math.cos(c.r), uz = -Math.sin(c.r), side = Math.sign((b.x - c.x) * ux + (b.z - c.z) * uz), k = Math.hypot(c.x - b.x, c.z - b.z); return { b, c, ux, uz, side, nx: (b.x - c.x - side * 1.1 * ux) / k, nz: (b.z - c.z - side * 1.1 * uz) / k, ph: (i * 2.399) % 6.28 } })
  const mk = (k, n) => many(k, Array.from({ length: n }, () => new THREE.Matrix4()), mat, true), L = ['robot0', 'robot1', 'robot2', 'robot3'].map((k) => mk(k, bots.length)), F = mk('fixture', fix.length)
  const tips = new Float32Array(bots.length * 3), N = 10, sp = new Float32Array(bots.length * N * 3), attr = (a) => new THREE.BufferGeometry().setAttribute('position', new THREE.BufferAttribute(a, 3))
  const pt = (a, c, size, op) => { const p = new THREE.Points(attr(a), new THREE.PointsMaterial({ map: glow(c, 1).map, size, transparent: true, depthWrite: false, opacity: op, blending: THREE.AdditiveBlending })); p.frustumCulled = false; return p }
  const core = pt(tips, '214,232,255', 0.7, 1), halo = pt(tips, '150,190,255', 2.6, 0.4), fly = pt(sp, '255,180,84', 0.16, 1)
  // 弧光照在地上的一圈冷光
  const pools = new THREE.InstancedMesh(new THREE.PlaneGeometry(7, 7).rotateX(-Math.PI / 2), new THREE.MeshBasicMaterial({ map: glow('170,205,255', 1).map, transparent: true, opacity: 0.5, depthWrite: false, blending: THREE.AdditiveBlending }), bots.length)
  pools.name = 'arc-pools'; pools.frustumCulled = false; const m4 = new THREE.Matrix4(), tint = new THREE.Color()
  const q = new THREE.Quaternion(), e = new THREE.Quaternion(), v = new THREE.Vector3(), rr = rng(5)
  const g = new THREE.Group(); g.name = 'weld-cells'; g.add(...L, F, core, halo, fly, pools)
  g.userData.tick = (t) => {
    fix.forEach((p, i) => { q.setFromAxisAngle(Y, p.r).multiply(e.setFromAxisAngle(X, Math.sin(t * 0.12 + i * 1.3) * 0.35)); F.userData.mats[i].compose(v.set(p.x, p.y, p.z), q, ONE) })
    jobs.forEach(({ b, ux, uz, side, nx, nz, c, ph }, i) => {
      const cyc = (t * 0.06 + ph) % 1, on = cyc < WELD, s = side * (0.35 + 1.25 * (on ? cyc / WELD : 1 - (cyc - WELD) / (1 - WELD))), y = on ? 1.16 : 1.16 + 0.45 * Math.sin(Math.PI * (cyc - WELD) / (1 - WELD))   // 焊一道，抬枪回来
      const K = solve(b.x, b.z, [c.x + ux * s + nx * 0.4, y, c.z + uz * s + nz * 0.4]), turn = (a) => q.setFromAxisAngle(Y, K.yaw).multiply(e.setFromAxisAngle(Z, a))
      L[0].userData.mats[i].compose(v.set(b.x, 0, b.z), q.setFromAxisAngle(Y, b.r), ONE)
      L[1].userData.mats[i].compose(v.set(b.x, ARM.base, b.z), turn(0), ONE)
      L[2].userData.mats[i].compose(v.set(...K.shoulder), turn(K.up), ONE); L[3].userData.mats[i].compose(v.set(...K.elbow), turn(K.fore), ONE)
      const lit = on && Math.sin(t * 31 + i * 7) > -0.75
      pools.setMatrixAt(i, m4.makeTranslation(K.tip[0], lit ? 0.04 : -50, K.tip[2])); pools.setColorAt(i, tint.setScalar(0.75 + 0.25 * Math.sin(t * 60 + i * 5)))
      tips.set(lit ? K.tip : [0, -50, 0], i * 3)
      for (let j = 0; j < N; j++) { const o = (i * N + j) * 3, life = (t * 1.9 + j / N + i * 0.37) % 1, a = j * 2.4 + i + Math.floor(t * 1.9 + j / N + i * 0.37) * 1.7, d = 0.3 + rr() * 0.05 + (j % 3) * 0.28; if (on) { sp[o] = K.tip[0] + Math.cos(a) * d * life; sp[o + 1] = Math.max(0.05, K.tip[1] + 0.5 * life - 2.2 * life * life); sp[o + 2] = K.tip[2] + Math.sin(a) * d * life } else sp[o + 1] = -50 }
    })
    pools.instanceMatrix.needsUpdate = true; pools.instanceColor.needsUpdate = true
    for (const x of [...L, F]) x.userData.flush()
    for (const p of [core, fly]) p.geometry.attributes.position.needsUpdate = true
    halo.geometry.attributes.position.needsUpdate = true
  }
  g.userData.tick(0)
  return g
}

const LOOSE = new Set(['cart', 'stillage'])   // 随手放的东西摆得不那么齐
/** 建一个车间。返回 Group：里面的设备组带 userData.swap（GLB 到了换），带 tick 的每帧更新 */
export function buildShop(id, { hi = true } = {}) {
  const shop = P.shops[id], zn = P.zones.find((z) => z.id === id), secs = sectionsOf(id).map((s) => expand(s)), g = new THREE.Group(), own = {}, mat = (k) => (own[k] ||= MATS[k]()), r = rng(11)
  const halls = P.halls.filter((h) => h >= zn.x[0] && h <= zn.x[1]), by = {}
  for (const s of secs) { g.add(floor(s, shop, hi ? 26 : 13)); for (const [k, list] of Object.entries(s.items)) if (k !== 'robot' && k !== 'fixture') (by[k] ||= []).push(...list) }
  for (const [k, list] of Object.entries(by)) g.add(many(k, list.map((p) => M4(p.x, p.y || 0, p.z, p.r + (LOOSE.has(k) ? (r() - 0.5) * 0.16 : 0))), mat))
  const steel = new THREE.Mesh(lines(shop, secs, halls), mat('metal')); steel.name = 'steel'; steel.castShadow = hi; steel.receiveShadow = true; g.add(steel)
  g.add(many('crane', shop.cranes.map(([x, b]) => M4(x, RAIL, bayZ(b))), mat), many('hoist', shop.cranes.map(([x, b, o]) => M4(x + o, RAIL, bayZ(b))), mat))
  if (secs.some((s) => s.items.robot)) g.add(weldCells(secs, mat))
  // 人：工位上的 + 走动的；叉车沿主通道来回
  const ppl = secs.flatMap((s) => s.people).filter(() => r() < 0.72).map((p) => { const c = r(); return { ...p, x: p.x + (r() - 0.5) * 0.25, z: p.z + (r() - 0.5) * 0.5, r: p.r + (r() - 0.5) * 0.5, ph: r() * 6, coat: c < 0.18 ? COAT.lead : c < 0.28 ? COAT.move : undefined } })
  const lane = (x, a, b, o) => ({ a: [x + o, bayZ(a)], b: [x + o, bayZ(b)] })
  shop.walks.forEach(([x, a, b], i) => ppl.push({ pose: 'walk', coat: i % 2 ? COAT.move : undefined, path: { ...lane(x, a, b, 1.3), v: 1.15, turn: 0.35, d0: i * 23 } }))
  const fk = shop.trucks.map(([x, a, b], i) => ({ path: { ...lane(x, a, b, -0.8), v: 2, turn: 0.65, d0: 30 + i * 41 } }))
  g.add(...[workers(ppl), forklifts(fk), workers(drivers(fk)), loads(fk)].map((c) => lift(c, LIFT)))
  g.userData.kit = own
  return g
}

/** 设备模型和烘焙光：车间显示前后都行，到了就换。加载失败：方盒和均匀光照常能看 */
export async function upgradeShops(groups, { hi = true, alive = () => true } = {}, load = async (u) => (await new (await import('three/addons/loaders/GLTFLoader.js')).GLTFLoader().loadAsync(u)).scene, loadTex = (u) => new THREE.TextureLoader().loadAsync(u)) {
  const floors = []; for (const g of groups) g.traverse((o) => { if (o.userData.light) floors.push(o) })
  const lit = Promise.all(floors.map(async (f) => {
    const t = await loadTex(`${BASE}light-${f.userData.light}.webp`); if (!alive()) { t.dispose(); return }
    t.colorSpace = THREE.SRGBColorSpace; f.material.lightMap = t; f.material.lightMapIntensity = 5; t.channel = 1; f.material.needsUpdate = true
  }))
  const scene = await load(`${BASE}shop${hi ? '' : '-lo'}.glb`), geos = {}
  // 一个节点几种材质时，加载器给的是一组网格：按上一级的名字收
  scene.traverse((o) => { if (o.isMesh) { const k = o.parent && o.parent !== scene && o.parent.name ? o.parent.name : o.name; (geos[k] ||= {})[o.material.name] = o.geometry } })
  if (alive()) for (const g of groups) g.traverse((o) => { const k = o.userData.kind; if (o.name.startsWith('eq-') && geos[k]) o.userData.swap(Object.fromEntries(Object.entries(geos[k]).map(([m, x]) => [m, x.clone()]))) })
  for (const s of Object.values(geos)) for (const x of Object.values(s)) x.dispose()
  await lit
}
