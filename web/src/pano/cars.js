// 路上和停车场的车：轿车、SUV、商务车、厢式货车（Blender 做的，web/public/pano/cars*.glb，源脚本 web/scripts/pano/cars.py）。
// 先用程序版方盒子车顶着，GLB 到了只换几何体；加载失败就一直用程序版。
// 每种车分 4 个材质、各一个 InstancedMesh，共用一份实例矩阵：paint 车漆（按台染色）、glass、trim（轮胎/轮辋/塑料）、light（灯）。
import * as THREE from 'three'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import { ELEVATED, SITE } from './layout/yanmar.js'
import { parkingSlots, lampPoints } from './ground.js'
import { rng, glow, canvas, tex } from './textures.js'

export const KINDS = ['sedan', 'suv', 'mpv', 'truck']
export const PARTS = ['paint', 'glass', 'trim', 'light']
/** 车头 / 车尾灯的位置：[离车中心的前后距离, 离地高, 离中线] */
export const LIGHTS = {
  sedan: { head: [2.2, 0.64, 0.68], tail: [-2.25, 0.85, 0.68] }, suv: { head: [2.18, 0.82, 0.72], tail: [-2.25, 0.96, 0.74] },
  mpv: { head: [2.36, 0.78, 0.7], tail: [-2.46, 0.94, 0.74] }, truck: { head: [3.0, 1.03, 0.8], tail: [-3.08, 0.75, 0.85] },
}
const LEN = { sedan: 4.7, suv: 4.62, mpv: 5, truck: 6.05 }
// 街上常见的车色：白、黑、银灰居多，少量蓝、红、棕
const COLORS = [0xb4b7ba, 0xb4b7ba, 0xabafb2, 0x1b1d21, 0x22252a, 0x868b90, 0xa9adb0, 0x55595e, 0x27364f, 0x6b1a1a, 0x4a3b30]
const TRUCK_COLORS = [0xa9adb0, 0x2a4f86, 0x2a4f86, 0x7d2323]

/** 几何体统一成非索引、只留 position / normal / color（缺颜色的补一个） */
function plain(g, color) {
  const o = g.index ? g.toNonIndexed() : g
  for (const k of Object.keys(o.attributes)) if (!['position', 'normal', 'color'].includes(k)) o.deleteAttribute(k)
  if (!o.attributes.color) { const c = new THREE.Color(color ?? 0xffffff), n = o.attributes.position.count, a = new Float32Array(n * 3); for (let i = 0; i < n; i++) c.toArray(a, i * 3); o.setAttribute('color', new THREE.BufferAttribute(a, 3)) }
  return o
}
/** 程序版：方盒子车身 + 玻璃 + 轮子 + 灯，尺寸和灯位跟 GLB 一致 */
function boxCar(kind) {
  const L = LEN[kind], big = kind === 'truck', W = big ? 2 : 1.82, H = { sedan: 1.45, suv: 1.69, mpv: 1.8, truck: 2.95 }[kind]
  const bx = (w, h, d, x, y, z = 0, c) => plain(new THREE.BoxGeometry(w, h, d).translate(x, y, z), c)
  const wheels = [-L * 0.29, L * 0.29].flatMap((x) => [-1, 1].map((s) => plain(new THREE.CylinderGeometry(0.34, 0.34, 0.22, 10).rotateX(Math.PI / 2).translate(x, 0.34, s * (W / 2 - 0.12)), 0x141516)))
  const { head, tail } = LIGHTS[kind], lamp = ([x, y, z], c) => [-1, 1].map((s) => bx(0.1, 0.12, 0.3, x, y, s * z, c))
  return {
    paint: big ? bx(1.5, 1.8, 1.96, 2.2, 1.24) : mergeGeometries([bx(L, 0.7, W, 0, 0.6), bx(L * 0.5, H - 0.95, W * 0.8, -0.2, 0.95 + (H - 0.95) / 2)]),
    glass: big ? bx(0.06, 0.6, 1.6, 2.96, 1.65) : bx(L * 0.5 + 0.06, (H - 0.95) * 0.7, W * 0.82, -0.2, 0.95 + (H - 0.95) * 0.45),
    trim: mergeGeometries([...wheels, ...(big ? [bx(4.34, 1.97, 2.1, -0.83, 1.96, 0, 0xc9cccd)] : [])]),
    light: mergeGeometries([...lamp(head, 0xfff4e0), ...lamp(tail, 0xff1c12)]),
  }
}

/** 车底的接地阴影：四边淡出的黑块（车不像浮在地上） */
function underTex() {
  return tex(canvas(128, 64, (g) => {
    const im = g.createImageData(128, 64), e = (t) => { const k = Math.min(1, Math.min(t, 1 - t) * 4); return k * k * (3 - 2 * k) }
    for (let y = 0; y < 64; y++) for (let x = 0; x < 128; x++) im.data[(y * 128 + x) * 4 + 3] = 255 * e(x / 127) * e(y / 63)
    g.putImageData(im, 0, 0)
  }), { repeat: false })
}

/**
 * 一队车。list：[{ x, y, z, r, kind, color }]；lit = 开着灯（车流），不开灯的只剩灯罩本色。
 * 返回 Group：userData.kinds = Map(kind → { idx: 在 list 里的下标, meshes })
 */
function fleet(name, list, lit) {
  const g = new THREE.Group(); g.name = name; g.userData.kinds = new Map()
  const mats = {
    paint: new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.3, metalness: 0.3 }),
    glass: new THREE.MeshStandardMaterial({ color: 0x0c141b, roughness: 0.18, metalness: 0.4 }),
    trim: new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.6, metalness: 0.1 }),
    light: lit ? new THREE.MeshBasicMaterial({ vertexColors: true, color: new THREE.Color(1.25, 1.25, 1.25) }) : new THREE.MeshStandardMaterial({ vertexColors: true, color: 0x7f8a94, roughness: 0.34, metalness: 0.4 }),
  }
  mats.under = new THREE.MeshBasicMaterial({ map: underTex(), transparent: true, opacity: 0.85, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -1 })
  const m = new THREE.Matrix4(), c = new THREE.Color()
  for (const kind of KINDS) {
    const idx = list.flatMap((p, i) => (p.kind === kind ? [i] : [])); if (!idx.length) continue
    const geos = boxCar(kind), meshes = {}; let shared = null
    for (const part of PARTS) {
      const im = new THREE.InstancedMesh(geos[part], mats[part], idx.length); im.name = `${name}-${kind}-${part}`
      if (shared) im.instanceMatrix = shared; else shared = im.instanceMatrix
      im.castShadow = part === 'paint' || (part === 'trim' && kind === 'truck'); im.receiveShadow = part !== 'light'; im.frustumCulled = !lit
      meshes[part] = im; g.add(im)
    }
    const under = new THREE.InstancedMesh(new THREE.PlaneGeometry(LEN[kind] + 1.2, kind === 'truck' ? 3.4 : 3).rotateX(-Math.PI / 2).translate(0, 0.035, 0), mats.under, idx.length)
    under.instanceMatrix = shared; under.name = `${name}-${kind}-under`; under.frustumCulled = !lit; under.renderOrder = -1; g.add(under)
    idx.forEach((i, k) => {
      const p = list[i]
      meshes.paint.setMatrixAt(k, m.makeRotationY(p.r || 0).setPosition(p.x, p.y || 0, p.z)); meshes.paint.setColorAt(k, c.set(p.color))
    })
    for (const im of [...Object.values(meshes), under]) im.computeBoundingSphere()
    g.userData.kinds.set(kind, { idx, meshes })
  }
  return g
}

const pick = (r, a) => a[Math.floor(r() * a.length)]
/** 停车场：停了大半。商务车长，只停标准车位 */
export function parkedCars() {
  const r = rng(12), list = []
  for (const p of parkingSlots()) {
    if (r() >= 0.74) continue
    const k = r(), kind = k < 0.52 ? 'sedan' : k < 0.86 || p.l < 5.2 ? 'suv' : 'mpv'
    list.push({ x: p.x, z: p.z + (r() - 0.5) * 0.2, r: p.r + (r() < 0.5 ? Math.PI : 0) + (r() - 0.5) * 0.05, kind, color: pick(r, COLORS) })
  }
  return fleet('cars', list, false)
}

/** 车灯照在路面上的光斑：一头亮、往前散开 */
function beamTex() {
  return tex(canvas(128, 64, (g) => {
    const im = g.createImageData(128, 64)
    for (let y = 0; y < 64; y++) for (let x = 0; x < 128; x++) {
      const u = x / 127, w = 0.22 + u * 0.75, v = Math.abs(y / 63 - 0.5) * 2 / w, a = v < 1 ? (1 - v * v) ** 2 * Math.min(1, u * 7) * (1 - u) ** 1.6 : 0
      im.data.set([255 * a, 240 * a, 214 * a, 255], (y * 128 + x) * 4)
    }
    g.putImageData(im, 0, 0)
  }), { repeat: false })
}
/** 车灯光晕：近处小，远处最小也留 px 像素（全厂视角还能看到车流） */
function glowPoints(n, color, size, px, opacity) {
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(n * 3), 3))
  const m = new THREE.PointsMaterial({ map: glow(color, 1).map, size, opacity, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending })
  m.onBeforeCompile = (s) => { s.vertexShader = s.vertexShader.replace('#include <logdepthbuf_vertex>', `gl_PointSize = max(gl_PointSize, ${px.toFixed(1)});\n#include <logdepthbuf_vertex>`) }
  m.customProgramCacheKey = () => 'glow' + px
  const p = new THREE.Points(g, m); p.frustumCulled = false; return p
}

// 灯下偏暖偏亮、灯间压暗：车身颜色跟着路面灯光池走（路灯光池是画在贴图里的，照不到车）
const DIM = new THREE.Color(0.62, 0.64, 0.7), WARM = new THREE.Color(1.2, 1.0, 0.76)
/** 车流：高架（deckLanes：[离中线的横向偏移, 方向]，灯距 tile 米）和沿街两条路来回跑，大门口停两台等道闸的；每帧更新 */
export function traffic(deckLanes, tile = 30) {
  const r = rng(77), lanes = []
  const { a, b, h } = ELEVATED, dx = b[0] - a[0], dz = b[1] - a[1], len = Math.hypot(dx, dz), ux = dx / len, uz = dz / len, nx = uz, nz = -ux
  for (const [off, dir] of deckLanes) lanes.push({ o: [a[0] + nx * off, h + 0.79, a[1] + nz * off], u: [ux, 0, uz], len, dir, n: 12, v: 20 + Math.abs(off) * 0.6 + r() * 6, outer: Math.abs(off) > 10, lit: (t) => Math.abs((((len - t) / len * Math.floor(len / tile * 1e6) / 1e6) % 1) - 0.5) * tile })
  const st = SITE.street, lampX = lampPoints().filter((p) => p.street).map((p) => p.x)
  const near = (t) => Math.min(...lampX.map((x) => Math.abs(x - t + 420)))
  for (const [z, dir, outer] of [[st.z0 + 4, 1, true], [st.z0 + 11, 1], [st.z1 - 11, -1], [st.z1 - 4, -1, true]]) lanes.push({ o: [-420, 0.02, z], u: [1, 0, 0], len: 840, dir, n: 11, v: 12 + r() * 3, outer, lit: near })
  for (const [x, z, dir, kind] of [[-122, 103, -1, 'sedan'], [-113.5, 91, 1, 'truck']]) lanes.push({ o: [x, 0.02, z], u: [0, 0, 1], len: 1, dir, n: 1, v: 0, kind, outer: true, lit: () => 4 })
  // 同一条道上车速一样、错开排：不会互相追尾穿过去；货车只走外侧道
  const cars = []
  for (const L of lanes) for (let i = 0; i < L.n; i++) {
    const k = r(), kind = L.kind || (L.outer && k < 0.3 ? 'truck' : k < 0.62 ? 'sedan' : k < 0.88 ? 'suv' : 'mpv')
    cars.push({ L, t: (i + 0.1 + r() * 0.7) * L.len / L.n, x: 0, y: 0, z: 0, r: 0, kind, color: pick(r, kind === 'truck' ? TRUCK_COLORS : COLORS) })
  }
  const N = cars.length, body = fleet('traffic-cars', cars, true)
  const white = glowPoints(N * 2, '255,244,220', 0.9, 2.2, 0.75), red = glowPoints(N * 2, '255,40,30', 0.75, 2.2, 0.7); white.name = 'head-glow'; red.name = 'tail-glow'
  const beam = new THREE.InstancedMesh(new THREE.PlaneGeometry(12, 4.6).rotateX(-Math.PI / 2).translate(6, 0.06, 0),
    new THREE.MeshBasicMaterial({ map: beamTex(), transparent: true, opacity: 0.4, depthWrite: false, blending: THREE.AdditiveBlending, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 }), N)
  beam.name = 'head-beam'; beam.frustumCulled = false
  const slot = cars.map((c, i) => { const { idx, meshes } = body.userData.kinds.get(c.kind); return { ...meshes, k: idx.indexOf(i), base: new THREE.Color(c.color) } })
  for (const { meshes } of body.userData.kinds.values()) meshes.trim.setColorAt(0, DIM)   // 轮胎、货厢那块也跟着灯光变，先建好颜色表
  const tint = new THREE.Color(), col = new THREE.Color()
  const m = new THREE.Matrix4(), bm = new THREE.Matrix4(), W = white.geometry.attributes.position, R = red.geometry.attributes.position
  const update = (dt) => {
    cars.forEach((c, i) => {
      const { o, u, len: l, dir, v } = c.L, fx = u[0] * dir, fz = u[2] * dir
      c.t = (c.t + v * dt * dir + l) % l
      const x = o[0] + u[0] * c.t, y = o[1], z = o[2] + u[2] * c.t, { head, tail } = LIGHTS[c.kind]
      m.makeRotationY(Math.atan2(-fz, fx)).setPosition(x, y, z); const S = slot[i]; S.paint.setMatrixAt(S.k, m)
      tint.lerpColors(WARM, DIM, THREE.MathUtils.smoothstep(c.L.lit(c.t), 2, 12)); S.trim.setColorAt(S.k, tint); S.paint.setColorAt(S.k, col.copy(S.base).multiply(tint))
      beam.setMatrixAt(i, bm.copy(m).setPosition(x + fx * head[0], y, z + fz * head[0]))
      for (const [p, [d, up, s], out] of [[W, head, 0.12], [R, tail, -0.1]]) for (const k of [0, 1]) { const q = k ? -s : s; p.setXYZ(i * 2 + k, x + fx * (d + out) - fz * q, y + up, z + fz * (d + out) + fx * q) }
    })
    for (const { meshes } of body.userData.kinds.values()) meshes.paint.instanceMatrix.needsUpdate = meshes.paint.instanceColor.needsUpdate = meshes.trim.instanceColor.needsUpdate = true
    beam.instanceMatrix.needsUpdate = W.needsUpdate = R.needsUpdate = true
  }
  update(0)
  const g = new THREE.Group(); g.add(body, beam, white, red)
  return { group: g, update, lanes, fleet: body }
}

/** 车漆和玻璃的反光：给整队车单独挂环境贴图（场景总的环境光压得很低，夜里车会像橡皮泥） */
export function shine(fleets, env) {
  for (const f of fleets) for (const { meshes } of f.userData.kinds.values()) for (const [p, k] of [['paint', 0.22], ['glass', 0.5], ['light', 0.4]]) { const m = meshes[p].material; if (m.isMeshStandardMaterial) { m.envMap = env; m.envMapIntensity = k } }
}

/** GLB 场景 → { 车型: { 材质名: 几何体 } } */
export function carGeos(scene) {
  const out = {}
  scene.updateMatrixWorld(true)
  for (const kind of KINDS) {
    const node = scene.getObjectByName(kind), by = {}
    node?.traverse((o) => { if (o.isMesh) by[o.material.name] = plain(o.geometry.clone().applyMatrix4(o.matrixWorld)) })
    for (const p of PARTS) if (!by[p]) throw new Error(`${kind} 缺 ${p}`)
    out[kind] = by
  }
  return out
}
/** 加载器用到才下载：场景代码静态引用本文件，写在顶上会拖慢首帧 */
const loadGlb = async (url) => (await new (await import('three/addons/loaders/GLTFLoader.js')).GLTFLoader().loadAsync(url)).scene
/** 加载车的 GLB，换掉各队车的几何体（实例矩阵和颜色不动）。页面已经关了就不换 */
export async function upgradeCars(fleets, { hi = true, alive = () => true } = {}, load = loadGlb) {
  const geos = carGeos(await load((import.meta.env?.BASE_URL || '/') + `pano/cars${hi ? '' : '-lo'}.glb`)), old = new Set()
  if (!alive()) { for (const k of Object.values(geos)) for (const g of Object.values(k)) g.dispose(); return }
  for (const f of fleets) for (const [kind, { meshes }] of f.userData.kinds) for (const part of PARTS) { old.add(meshes[part].geometry); meshes[part].geometry = geos[kind][part]; meshes[part].computeBoundingSphere() }
  for (const g of old) g.dispose()
}
