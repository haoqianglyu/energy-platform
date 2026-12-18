// 工人和叉车（Blender 做的，web/public/pano/people*.glb、forklift*.glb，源脚本 web/scripts/pano/）。
// 一群人 = 三个 InstancedMesh（身体、上衣、安全帽，后两个按人染色）；姿势是模型里的形变目标，每人一组权重，混合出干活、走路的动作。
// 先用程序版（胶囊人、方盒叉车）顶着，GLB 到了整组换掉；加载失败就一直用程序版。
import * as THREE from 'three'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import { rng, glow } from './textures.js'

/** 走路一个循环（左右各一步）走多远，米：和模型的步幅对上，脚才不打滑 */
export const STRIDE = 1.45
/** 工装颜色（推断）：产线工装蓝，物流橙色反光衣，管理人员浅灰 */
export const COAT = { line: 0x3a6a98, move: 0xd8671c, lead: 0xb9bec2 }
const TURN = 0.75   // 来回走时两趟之间隔多远的一半 = 掉头半径

/** 每种动作在 t 秒时的形变权重：{ 目标名: 权重 }；ph = 每人错开的相位，dist = 走了多远 */
export function poseWeights(pose, t, ph = 0, dist = 0) {
  const s = Math.sin(t * 1.7 + ph), k = 0.5 + 0.5 * s
  switch (pose) {
    case 'work': return { workA: 1 - k, workB: k }
    case 'reach': return { reach: 0.94 + 0.06 * s }
    case 'squat': return { squat: 1 }   // 脚要踩实：不晃
    case 'tablet': return { tablet: 0.96 + 0.04 * s }
    case 'sit': return { sit: 1 }
    case 'walk': { const p = ((dist / STRIDE + ph) % 1) * 4, i = Math.floor(p) % 4, f = p - Math.floor(p); return { ['walk' + i]: 1 - f, ['walk' + ((i + 1) % 4)]: f } }
    default: return { tablet: 0.04 + 0.04 * s }   // 站着：轻轻动一点
  }
}

/** 沿跑道形路线（a → b 来回，两头掉头）走了 dist 米时在哪、朝哪：{ x, z, r } */
export function along({ a, b, turn = TURN }, dist) {
  const dx = b[0] - a[0], dz = b[1] - a[1], L = Math.hypot(dx, dz), ux = dx / L, uz = dz / L, nx = -uz, nz = ux, arc = Math.PI * turn, total = 2 * (L + arc)
  let d = ((dist % total) + total) % total, back = false
  if (d >= L + arc) { d -= L + arc; back = true }
  const k = back ? -1 : 1, o = back ? b : a, ox = ux * k, oz = uz * k, sx = nx * k, sz = nz * k   // 这一趟的前进方向和右手边
  if (d < L) return { x: o[0] + ox * d + sx * turn, z: o[1] + oz * d + sz * turn, r: Math.atan2(-oz, ox) }
  const th = (d - L) / turn, e = back ? a : b, c = Math.cos(th), s = Math.sin(th)   // 掉头半圈：从右手边绕到左手边
  return { x: e[0] + sx * turn * c + ox * turn * s, z: e[1] + sz * turn * c + oz * turn * s, r: Math.atan2(-(oz * c - sz * s), ox * c - sx * s) }
}

const flat = (g) => { const o = g.index ? g.toNonIndexed() : g; for (const k of Object.keys(o.attributes)) if (!['position', 'normal'].includes(k)) o.deleteAttribute(k); return o }
const paint = (g, hex) => { const o = flat(g), c = new THREE.Color(hex), n = o.attributes.position.count, a = new Float32Array(n * 3); for (let i = 0; i < n; i++) c.toArray(a, i * 3); o.setAttribute('color', new THREE.BufferAttribute(a, 3)); return o }
/** 程序版工人和叉车 */
const basic = {
  people: () => ({
    body: mergeGeometries([paint(new THREE.BoxGeometry(0.2, 0.88, 0.32).translate(0, 0.44, 0), 0x2c3642), paint(new THREE.SphereGeometry(0.11, 10, 8).translate(0, 1.64, 0), 0xc08a66)]),
    coat: paint(new THREE.CapsuleGeometry(0.2, 0.5, 4, 8).translate(0, 1.15, 0), 0xffffff),
    helmet: flat(new THREE.SphereGeometry(0.135, 10, 6, 0, Math.PI * 2, 0, Math.PI / 2).translate(0, 1.69, 0)),
  }),
  forklift: () => {
    const b = (hex, w, h, d, x, y, z = 0) => paint(new THREE.BoxGeometry(w, h, d).translate(x, y, z), hex), P = [-1, 1]
    return {
      body: mergeGeometries([b(0xd08a12, 1.9, 0.7, 1.05, -0.2, 0.6), ...P.flatMap((s) => [b(0x5d646b, 0.1, 2.1, 0.08, 1.04, 1.1, s * 0.38), b(0x2e3236, 1.05, 0.04, 0.13, 1.68, 0.1, s * 0.27), b(0x24272b, 0.06, 1.15, 0.06, 0.5, 1.5, s * 0.47), b(0x24272b, 0.06, 1.15, 0.06, -0.75, 1.5, s * 0.47)]), b(0x24272b, 1.2, 0.05, 1, -0.14, 2.08),
        ...P.flatMap((s) => [0.62, -0.82].map((x) => paint(new THREE.CylinderGeometry(0.3, 0.3, 0.2, 10).rotateX(Math.PI / 2).translate(x, 0.3, s * 0.47), 0x141516)))]),
      light: b(0xff9a1a, 0.08, 0.1, 0.08, -0.62, 2.15, 0.3),
    }
  },
  load: () => { const b = (hex, w, h, d, x, y, z = 0) => paint(new THREE.BoxGeometry(w, h, d).translate(x, y, z), hex); return { body: mergeGeometries([...[-0.5, 0, 0.5].map((z) => b(0x8a6a44, 1.1, 0.1, 0.1, 1.86, 0.07, z)), b(0x9c7a52, 1.1, 0.03, 1.1, 1.86, 0.135), b(0xa9845a, 0.5, 0.42, 1.0, 1.6, 0.36), b(0xb28e62, 0.5, 0.42, 1.0, 2.12, 0.36), b(0xb28e62, 0.5, 0.4, 0.48, 1.6, 0.775, -0.25), b(0xa9845a, 1.0, 0.36, 0.46, 1.86, 0.755, 0.25)]) } },
}
const MATS = {
  body: () => new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.78 }),
  coat: () => new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.85 }),
  helmet: () => new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.35 }),
  light: () => new THREE.MeshBasicMaterial({ vertexColors: true }),
}

/**
 * 一组人、叉车或叉着的货。list：[{ x, y, z, r, back 往后挪多少, pose, ph, helmet, coat, path: { a, b, v, turn, d0 } }]；有 path 的沿路线走，其余站在原地。
 * kind = 'people' | 'forklift'。返回 Group，userData.tick(t) 每帧更新，userData.swap(geos, dict) 换成 GLB。
 */
function crew(kind, list) {
  const g = new THREE.Group(), n = list.length, m = new THREE.Matrix4(); g.name = kind
  let parts = [], names = null, w = null
  const at = (p, t) => { const q = p.path ? along(p.path, (p.path.d0 || 0) + t * p.path.v) : { x: p.x, z: p.z, r: p.r || 0 }, b = p.back || 0; return { x: q.x - Math.cos(q.r) * b, y: p.y || 0, z: q.z + Math.sin(q.r) * b, r: q.r } }
  // 高矮胖瘦各人略有不同（坐着的不变，免得穿出座椅）；叉车一样大
  const k = rng(list.length * 7 + 3), size = list.map((p) => (kind === 'people' && p.pose !== 'sit' ? [0.93 + k() * 0.14, 0.95 + k() * 0.1] : [1, 1])), S = new THREE.Vector3()
  function fill(t, all) {
    if (!n) return
    list.forEach((p, i) => {
      if (!all && !p.path && !names) return
      if (all || p.path) { const q = at(p, t); m.makeRotationY(q.r).scale(S.set(size[i][0], size[i][1], size[i][0])).setPosition(q.x, q.y, q.z); parts[0].setMatrixAt(i, m) }
      if (!names) return
      const on = poseWeights(p.pose, t, p.ph || 0, p.path ? (p.path.d0 || 0) + t * p.path.v : 0)
      names.forEach((k, j) => { w.morphTargetInfluences[j] = on[k] || 0 }); parts[0].setMorphAt(i, w)
    })
    parts[0].instanceMatrix.needsUpdate = true
    if (names) { for (const im of parts) im.morphTexture = parts[0].morphTexture; parts[0].morphTexture.needsUpdate = true }
  }
  function swap(geos, dict = null) {
    for (const im of parts) { g.remove(im); im.geometry.dispose(); im.material.dispose(); if (im === parts[0]) im.dispose() }   // dispose 会放掉共用的形变贴图
    names = dict && Object.entries(dict).sort((a, b) => a[1] - b[1]).map(([k]) => k); w = names && { morphTargetInfluences: names.map(() => 0) }
    parts = Object.entries(geos).map(([k, geo]) => { const im = new THREE.InstancedMesh(geo, MATS[k](), n); im.name = `${kind}-${k}`; im.castShadow = k !== 'light'; im.receiveShadow = true; im.frustumCulled = false; g.add(im); return im })
    for (const im of parts) im.instanceMatrix = parts[0].instanceMatrix
    const c = new THREE.Color()
    for (const [k, dflt] of [['helmet', 0xe9e9e4], ['coat', COAT.line]]) { const im = parts.find((x) => x.name === `people-${k}`); if (im) list.forEach((p, i) => im.setColorAt(i, c.set(p[k] ?? dflt))) }
    fill(0, true); if (g.userData.lift) lift(g, g.userData.lift)
  }
  swap(basic[kind]())
  Object.assign(g.userData, { kind, list, swap, tick: (t) => fill(t, false) })
  return g
}
/** 揭顶的车间里用：整组提亮，脚下 / 车下加一圈软影（位置和人共用一份矩阵）。之后换上的模型也算 */
export function lift(g, k) {
  g.userData.lift = k; const old = g.getObjectByName('ground')
  if (old) { g.remove(old); old.geometry.dispose(); old.material.dispose() }
  const [a] = g.children
  for (const o of g.children) o.material.color?.setScalar(k)
  const R = { people: [0.95, 0.95], forklift: [3.4, 2] }[g.userData.kind]
  if (!R || g.userData.list.every((p) => p.pose === 'sit')) return g
  const s = new THREE.InstancedMesh(new THREE.PlaneGeometry(...R).rotateX(-Math.PI / 2).translate(0, 0.03, 0), new THREE.MeshBasicMaterial({ map: glow('0,0,0', 1).map, transparent: true, opacity: 0.45, depthWrite: false }), a.count)
  s.instanceMatrix = a.instanceMatrix; s.name = 'ground'; s.frustumCulled = false; g.add(s)
  return g
}
export const workers = (list) => crew('people', list)
export const forklifts = (list) => crew('forklift', list)
/** 叉着的货：木托盘 + 纸箱，跟着叉车走 */
export const loads = (list) => crew('load', list)
/** 开叉车的人：坐姿，跟着叉车走（座椅在车中心后 0.36 m） */
export const drivers = (list) => list.map((p) => ({ ...p, y: 0.115, back: 0.36, pose: 'sit', helmet: 0xe8b81c, coat: COAT.move }))

/** GLB → { geos: { 材质名: 几何体 }, dict: 形变目标名 → 序号 | null } */
export function crewGeos(scene) {
  const geos = {}; let dict = null
  scene.traverse((o) => { if (!o.isMesh) return; geos[o.material.name] = o.geometry; dict ||= o.morphTargetDictionary || null })
  return { geos, dict }
}
/** 加载器用到才下载，不拖慢首帧 */
const loadGlb = async (url) => (await new (await import('three/addons/loaders/GLTFLoader.js')).GLTFLoader().loadAsync(url)).scene
/** 加载工人和叉车的 GLB，把各组换掉。各组各拿一份几何体（有的组先被放掉也不影响别的）。页面已经关了就不换 */
export async function upgradeCrews(groups, { hi = true, alive = () => true } = {}, load = loadGlb) {
  const url = (k) => (import.meta.env?.BASE_URL || '/') + `pano/${k}${hi ? '' : '-lo'}.glb`, kinds = ['people', 'forklift'], all = await Promise.all(kinds.map((k) => load(url(k))))
  kinds.forEach((kind, i) => {
    const { geos, dict } = crewGeos(all[i])
    if (alive()) for (const g of groups) if (g.userData.kind === kind) g.userData.swap(Object.fromEntries(Object.entries(geos).map(([k, x]) => [k, x.clone()])), dict)
    for (const x of Object.values(geos)) x.dispose()
  })
}
