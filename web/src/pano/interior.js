// 主厂房车间内部（揭顶时看到）：柱网、行车、高棚灯、总装线、焊接机器人工位、机加工、试车、涂装悬挂链、工人和叉车。
// 每个车间一组，屋顶揭开的那个区才显示（不揭顶时不画，省绘制）。
import * as THREE from 'three'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js'
import { BUILDINGS, LOADING } from './layout/yanmar.js'
import { machine, machineRows } from './machines.js'
import { workers, forklifts, drivers, loads, COAT } from './people.js'
import { rng, glow, canvas, tex } from './textures.js'

const MAIN = BUILDINGS.find((b) => b.kind === 'plant')
export const BANDS = [[-85, -68], [-64, -31], [-27, 4], [8, 39], [43, 69]] // 黄色主通道之间的作业带（沿 z）
const COL_Z = [-64, -27, 8, 43]

let MAT = null, ANDON = null
/** 安灯看板：深色底，绿色数字（节拍 / 产量） */
function andonTex() {
  ANDON ||= tex(canvas(256, 80, (g) => {
    g.fillStyle = '#0d1013'; g.fillRect(0, 0, 256, 80); g.fillStyle = '#2bd47e'; g.font = '700 30px monospace'; g.fillText('540s  41/48', 12, 34)
    g.fillStyle = '#e8eaec'; g.font = '600 20px sans-serif'; g.fillText('OK', 12, 66); g.fillStyle = '#f6c35b'; g.fillRect(200, 50, 40, 16)
  }), { repeat: false })
  return ANDON
}
function mats() {
  if (MAT) return MAT
  const screen = tex(canvas(64, 64, (g) => { g.fillStyle = '#1d2a30'; g.fillRect(0, 0, 64, 64); g.fillStyle = '#3fb0d0'; g.fillRect(8, 10, 48, 4); g.fillStyle = '#2f8f6a'; g.fillRect(8, 20, 30, 4) }), { repeat: false })
  const mesh = tex(canvas(64, 64, (g) => { g.clearRect(0, 0, 64, 64); g.strokeStyle = '#d8b21e'; g.lineWidth = 2; for (let i = 0; i <= 64; i += 8) { g.beginPath(); g.moveTo(i, 0); g.lineTo(i, 64); g.moveTo(0, i); g.lineTo(64, i); g.stroke() } }))
  MAT = {
    column: new THREE.MeshStandardMaterial({ color: 0xb4bcc2, roughness: 0.6, metalness: 0.3 }),
    crane: new THREE.MeshStandardMaterial({ color: 0xc99a1e, roughness: 0.5, metalness: 0.3 }),
    rail: new THREE.MeshStandardMaterial({ color: 0xa7b0b6, roughness: 0.55, metalness: 0.4 }),
    lamp: new THREE.MeshStandardMaterial({ color: 0xffffff, emissive: 0xfff3e0, emissiveIntensity: 0.6 }),
    pallet: new THREE.MeshStandardMaterial({ color: 0x9c7a52, roughness: 0.9 }),
    crate: new THREE.MeshStandardMaterial({ color: 0xb08a5a, roughness: 0.85 }),
    cage: new THREE.MeshStandardMaterial({ color: 0x8f989e, roughness: 0.5, metalness: 0.6, wireframe: false }),
    andon: new THREE.MeshStandardMaterial({ map: andonTex(), emissive: 0xffffff, emissiveMap: andonTex(), emissiveIntensity: 0.7, roughness: 0.4 }),
    duct: new THREE.MeshStandardMaterial({ color: 0xa8b0b5, roughness: 0.35, metalness: 0.8 }),
    tray: new THREE.MeshStandardMaterial({ color: 0x7c868c, roughness: 0.5, metalness: 0.6 }),
    line: new THREE.MeshStandardMaterial({ color: 0x3b4248, roughness: 0.6, metalness: 0.5 }),
    lineEdge: new THREE.MeshStandardMaterial({ color: 0xe0b020, roughness: 0.5 }),
    bench: new THREE.MeshStandardMaterial({ color: 0x4a7fb0, roughness: 0.55, metalness: 0.3 }),
    benchTop: new THREE.MeshStandardMaterial({ color: 0xb9bec2, roughness: 0.4, metalness: 0.5 }),
    rack: new THREE.MeshStandardMaterial({ color: 0x2e5fa8, roughness: 0.5, metalness: 0.4 }),
    beam: new THREE.MeshStandardMaterial({ color: 0xe0661c, roughness: 0.5, metalness: 0.3 }),
    bin: new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.7 }),
    cnc: new THREE.MeshStandardMaterial({ color: 0xd7dadc, roughness: 0.45, metalness: 0.2 }),
    cncDark: new THREE.MeshStandardMaterial({ color: 0x2c3237, roughness: 0.4, metalness: 0.5 }),
    screen: new THREE.MeshStandardMaterial({ map: screen, emissive: 0xffffff, emissiveMap: screen, emissiveIntensity: 0.8 }),
    glass: new THREE.MeshStandardMaterial({ color: 0x223038, roughness: 0.05, metalness: 0.6, transparent: true, opacity: 0.5 }),
    robot: new THREE.MeshStandardMaterial({ color: 0xe8701a, roughness: 0.4, metalness: 0.2 }),
    robotDark: new THREE.MeshStandardMaterial({ color: 0x2a2d30, roughness: 0.5, metalness: 0.5 }),
    fence: new THREE.MeshStandardMaterial({ map: mesh, transparent: true, alphaTest: 0.3, side: THREE.DoubleSide, roughness: 0.5 }),
    post: new THREE.MeshStandardMaterial({ color: 0xe0b020, roughness: 0.5 }),
    frame: new THREE.MeshStandardMaterial({ color: 0x8e1a17, roughness: 0.5, metalness: 0.3 }),
    steel: new THREE.MeshStandardMaterial({ color: 0x6d757c, roughness: 0.4, metalness: 0.8 }),
    window: new THREE.MeshStandardMaterial({ color: 0x2a3338, emissive: 0xffe2b0, emissiveIntensity: 0.7, roughness: 0.3 }),
    booth: new THREE.MeshStandardMaterial({ color: 0xb9c2c8, roughness: 0.5, metalness: 0.1 }),
    oven: new THREE.MeshStandardMaterial({ color: 0xaeb5ba, roughness: 0.3, metalness: 0.8 }),
    tire: new THREE.MeshStandardMaterial({ color: 0x151515, roughness: 0.9 }),
  }
  return MAT
}

const clean = (g) => { for (const k of Object.keys(g.attributes)) if (!['position', 'normal', 'uv'].includes(k)) g.deleteAttribute(k); return g.index ? g.toNonIndexed() : g }
const bx = (w, h, d, x, y, z, ry = 0) => { const g = new THREE.BoxGeometry(w, h, d); if (ry) g.rotateY(ry); return g.translate(x, y, z) }
export class Batch {
  constructor() { this.m = new Map() }
  add(mat, ...gs) { if (!this.m.has(mat)) this.m.set(mat, []); this.m.get(mat).push(...gs.map(clean)); return this }
  into(group, cast = true) { for (const [m, a] of this.m) { const mesh = new THREE.Mesh(mergeGeometries(a, false), m); mesh.castShadow = cast && !m.transparent; mesh.receiveShadow = true; group.add(mesh) } return group }
}
/** 同一几何体放很多份 */
function inst(geo, mat, list, colorFn) {
  const im = new THREE.InstancedMesh(geo, mat, list.length), m = new THREE.Matrix4(), q = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0)
  list.forEach((p, i) => { im.setMatrixAt(i, m.compose(new THREE.Vector3(p.x, p.y || 0, p.z), q.setFromAxisAngle(up, p.r || 0), new THREE.Vector3(p.sx || 1, p.sy || 1, p.sz || 1))); if (colorFn) im.setColorAt(i, new THREE.Color(colorFn(i, p))) })
  im.castShadow = true; im.receiveShadow = true; im.computeBoundingSphere()
  return im
}

// ---------- 通用件 ----------
/** 两点之间的方梁（机器人手臂） */
function beam(a, b, t) {
  const A = new THREE.Vector3(...a), Bv = new THREE.Vector3(...b), L = A.distanceTo(Bv)
  const g = new THREE.BoxGeometry(t, L, t * 1.1).translate(0, L / 2, 0)
  g.applyMatrix4(new THREE.Matrix4().makeRotationFromQuaternion(new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), Bv.clone().sub(A).normalize())))
  return g.translate(...a)
}
/** 货架（蓝立柱橙横梁，参照仓库图的料架）+ 料箱；沿 x 长 len，3 层 */
function racks(B, x0, x1, z, binsOut, depth = 1.2, levels = 3) {
  const M = mats(), bay = 2.7
  for (let x = x0; x <= x1 + 0.01; x += bay) for (const dz of [-depth / 2, depth / 2]) B.add(M.rack, bx(0.08, levels * 1.1 + 0.4, 0.08, x, (levels * 1.1 + 0.4) / 2, z + dz))
  for (let l = 0; l < levels; l++) for (const dz of [-depth / 2, depth / 2]) B.add(M.beam, bx(x1 - x0, 0.1, 0.06, (x0 + x1) / 2, 0.3 + l * 1.1, z + dz))
  const r = rng(Math.round(x0 * 13 + z * 7))
  for (let x = x0 + 0.2; x < x1 - 0.4; x += 0.62) for (let l = 0; l < levels; l++) if (r() < 0.82) binsOut.push({ x: x + 0.28, y: 0.36 + l * 1.1 + 0.25, z, sx: 0.55, sy: 0.4 + r() * 0.25, sz: depth * 0.85, c: r() })
}

const face = (s) => s * Math.PI / 2   // 站在 +z 那侧（s = 1）面朝 -z，反过来也一样
/** 厂内主通道：AISLES[i] 是第 i 条通道中线的 z */
const AISLES = BANDS.slice(1).map((b, i) => (BANDS[i][1] + b[0]) / 2)
const walk = (i, x0, x1, d0, v = 1.15) => ({ pose: 'walk', coat: COAT.move, path: { a: [x0, AISLES[i]], b: [x1, AISLES[i]], v, d0 } })
const trucks = (list) => [forklifts(list), workers(drivers(list)), loads(list)]
/** 站着的人在干什么：k 取 0–1 */
const jobAt = (k) => (k < 0.48 ? 'work' : k < 0.68 ? 'reach' : k < 0.8 ? 'squat' : k < 0.92 ? 'tablet' : 'stand')
// 站的位置：离中线多远、多高（拖拉机和插秧机窄，人站在线体边沿上，手够得到机器）
const REACH = { tractor: [1.62, 0.25], transplanter: [1.5, 0.25], combine: [2.02, 0] }

// ---------- 各车间 ----------
function assembly(zone, out) {
  const M = mats(), B = new Batch(), [x0, x1] = zone.x, bins = [], people = [], r = rng(41)
  const lines = [{ band: BANDS[1], kind: 'combine', gap: 8.2 }, { band: BANDS[2], kind: 'tractor', gap: 6.4 }, { band: BANDS[3], kind: 'transplanter', gap: 5.2 }]
  for (const L of lines) {
    const z = (L.band[0] + L.band[1]) / 2, xa = x0 + 4, xb = x1 - 4
    B.add(M.line, bx(xb - xa, 0.25, 3.4, (xa + xb) / 2, 0.125, z))
    B.add(M.lineEdge, bx(xb - xa, 0.06, 0.12, (xa + xb) / 2, 0.28, z - 1.75), bx(xb - xa, 0.06, 0.12, (xa + xb) / 2, 0.28, z + 1.75))
    const list = []
    for (let x = xa + 3; x < xb - 2; x += L.gap) list.push({ x, y: 0.25, z, rot: 0 })
    out.add(machineRows(L.kind, list))
    // 工位：两侧工作台、料架、拧紧枪吊杆；工人站在机器旁
    for (const [k, m] of list.entries()) {
      for (const s of [-1, 1]) {
        const zz = z + s * 4.8
        if (k % 2 === 0) { B.add(M.bench, bx(2.0, 0.85, 0.8, m.x - 1.5, 0.425, zz)); B.add(M.benchTop, bx(2.1, 0.06, 0.9, m.x - 1.5, 0.88, zz)); B.add(M.screen, bx(0.5, 0.35, 0.04, m.x - 1.5, 1.35, zz + s * 0.3)) }
        else racks(B, m.x - 1.6, m.x + 1.0, zz + s * 0.3, bins, 0.9, 2)
        // 每个工位每侧 0–2 人，两人时错开站
        const n = r() < 0.2 ? 0 : r() < 0.72 ? 1 : 2, [off, y] = REACH[L.kind], x = m.x + (r() - 0.5) * 1.4
        for (let i = 0; i < n; i++) people.push({ x: x + i * (1 + r() * 0.5), y, z: z + s * off, r: face(s) + (r() - 0.5) * 0.5, pose: jobAt(r()), ph: r() * 6, helmet: r() < 0.22 ? 0xe8b81c : undefined, coat: r() < 0.18 ? COAT.move : undefined })
      }
    }
    // 线边：托盘货箱、物料小车、安灯看板、线槽
    for (let x = xa + 6; x < xb - 4; x += 11) for (const s of [-1, 1]) {
      const zz = z + s * (L.band[1] - L.band[0]) * 0.36
      B.add(M.pallet, bx(1.2, 0.14, 1.0, x, 0.07, zz)); B.add(M.crate, bx(1.1, 0.7 + r() * 0.4, 0.95, x, 0.5, zz))
      B.add(M.pallet, bx(1.2, 0.14, 1.0, x + 1.6, 0.07, zz)); for (let l = 0; l < 3; l++) B.add(M.cage, bx(1.1, 0.04, 0.9, x + 1.6, 0.3 + l * 0.38, zz))
      B.add(M.bench, bx(0.9, 0.06, 0.6, x - 2.2, 0.75, zz), bx(0.06, 0.75, 0.6, x - 2.6, 0.37, zz), bx(0.06, 0.75, 0.6, x - 1.8, 0.37, zz))
      bins.push({ x: x - 2.2, y: 1.0, z: zz, sx: 0.7, sy: 0.4, sz: 0.5, c: r() })
    }
    for (let x = xa + 10; x < xb; x += 22) { B.add(M.andon, bx(2.4, 0.75, 0.1, x, 5.2, z)); B.add(M.rail, bx(0.04, 4.2, 0.04, x - 1.0, 7.6, z), bx(0.04, 4.2, 0.04, x + 1.0, 7.6, z)) }
    B.add(M.tray, bx(xb - xa, 0.12, 0.6, (xa + xb) / 2, 8.2, z - 2.4))
    // 行车：横跨作业带
    const cx = xb - 1.5 // 行车停在跨端，不挡视线
    B.add(M.crane, bx(0.8, 0.9, L.band[1] - L.band[0] - 1, cx, 10.2, z), bx(1.3, 0.8, 1.3, cx, 9.5, z + (r() - 0.5) * 8))
    for (const zz of [L.band[0] + 0.5, L.band[1] - 0.5]) B.add(M.rail, bx(x1 - x0, 0.3, 0.25, (x0 + x1) / 2, 9.4, zz))
  }
  // 零件超市（靠沿街侧作业带）：成排货架
  for (let z = BANDS[4][0] + 2.5; z < BANDS[4][1] - 3; z += 4.2) racks(B, x0 + 3, x1 - 4, z, bins)
  // 背面作业带：发动机分装（发动机台架）
  for (let x = x0 + 4; x < x1 - 4; x += 4.5) { B.add(M.robotDark, new RoundedBoxGeometry(1.4, 1.0, 0.9, 2, 0.08).translate(x, 1.1, -76.5)); B.add(M.steel, bx(1.6, 0.6, 1.0, x, 0.3, -76.5)); if (r() < 0.6) people.push({ x: x + 0.2, z: -75.6, r: face(1), pose: 'work', ph: r() * 6 }) }
  // 两台叉车在通道里来回跑，另两条通道有人走
  const fk = [1, 3].map((i, k) => ({ path: { a: [x0 + 5, AISLES[i]], b: [x1 - 5, AISLES[i]], v: 2.2, turn: 0.85, d0: 20 + k * 37 } }))
  people.push(walk(0, x0 + 3, x1 - 3, 10), walk(2, x0 + 3, x1 - 3, 0), walk(2, x0 + 3, x1 - 3, 96, 1.15), { ...walk(2, x0 + 3, x1 - 3, 61, 1.15), helmet: 0xc8372d, coat: COAT.lead })
  out.add(B.into(new THREE.Group()))
  out.add(binsMesh(bins), workers(people), ...trucks(fk))
}

function binsMesh(bins) {
  const g = new RoundedBoxGeometry(1, 1, 1, 1, 0.06)
  const pal = [0xb39a6b, 0xb39a6b, 0xa98f60, 0xbfa678, 0xb39a6b, 0xe4e4df, 0xd9dad5, 0x3b66a0, 0x8d969c]
  return inst(g, mats().bin, bins, (i, p) => pal[Math.floor(p.c * pal.length)])
}

function welding(zone, out, fx) {
  const M = mats(), B = new Batch(), [x0, x1] = zone.x, r = rng(17), people = [], sparks = []
  for (const band of BANDS.slice(1, 4)) {
    const zc = (band[0] + band[1]) / 2
    for (let x = x0 + 9; x < x1 - 6; x += 16) {
      // 围栏：黄柱 + 网
      const w = 12, d = band[1] - band[0] - 6
      for (const [a, b] of [[[x - w / 2, zc - d / 2], [x + w / 2, zc - d / 2]], [[x + w / 2, zc - d / 2], [x + w / 2, zc + d / 2]], [[x - w / 2, zc + d / 2], [x - w / 2, zc - d / 2]]]) {
        const len = Math.hypot(b[0] - a[0], b[1] - a[1]), g = new THREE.PlaneGeometry(len, 2.2)
        g.rotateY(-Math.atan2(b[1] - a[1], b[0] - a[0])).translate((a[0] + b[0]) / 2, 1.1, (a[1] + b[1]) / 2)
        B.add(M.fence, g)
        for (let t = 0; t <= len; t += 2) B.add(M.post, bx(0.08, 2.3, 0.08, a[0] + (b[0] - a[0]) * t / len, 1.15, a[1] + (b[1] - a[1]) * t / len))
      }
      // 变位机 + 红色车架工件
      B.add(M.robotDark, bx(5, 0.8, 1.4, x, 0.4, zc), bx(0.6, 1.6, 0.6, x - 2.6, 0.8, zc), bx(0.6, 1.6, 0.6, x + 2.6, 0.8, zc))
      B.add(M.frame, bx(4.2, 0.18, 0.18, x, 1.35, zc - 0.5), bx(4.2, 0.18, 0.18, x, 1.35, zc + 0.5))
      for (let k = -2; k <= 2; k++) B.add(M.frame, bx(0.14, 0.14, 1.0, x + k * 0.95, 1.35, zc))
      // 两台机器人（底座 + 大臂 + 小臂 + 焊枪）
      for (const s of [-1, 1]) {
        const rx = x + s * 1.2, rz = zc + s * 2.6, a1 = 0.35 + r() * 0.3
        B.add(M.robotDark, new THREE.CylinderGeometry(0.4, 0.5, 0.5, 14).translate(rx, 0.25, rz))
        B.add(M.robot, new THREE.CylinderGeometry(0.35, 0.38, 0.5, 14).translate(rx, 0.75, rz))
        const base = [rx, 1.05, rz], elbow = [rx + (r() - 0.5) * 0.4, 1.05 + Math.cos(a1) * 1.5, rz + s * Math.sin(a1) * 1.5]
        const tip = [rx + (x - rx) * 0.5 + (r() - 0.5), 1.55, zc + s * 0.5]
        B.add(M.robot, beam(base, elbow, 0.32), beam(elbow, tip, 0.22), new THREE.SphereGeometry(0.21, 10, 8).translate(...elbow), new THREE.SphereGeometry(0.24, 10, 8).translate(...base))
        B.add(M.robotDark, new THREE.CylinderGeometry(0.05, 0.05, 0.45, 8).translate(tip[0], tip[1] + 0.2, tip[2]))
        sparks.push(tip)
      }
      B.add(M.cncDark, bx(1.2, 1.8, 0.8, x - w / 2 + 1, 0.9, zc + d / 2 - 0.6)) // 控制柜
      B.add(M.screen, bx(0.5, 0.4, 0.04, x - w / 2 + 1, 1.5, zc + d / 2 - 0.18))
      if (r() < 0.6) people.push({ x: x - w / 2 + 1 + (r() - 0.5) * 0.3, z: zc + d / 2 + 0.35, r: face(1) + (r() - 0.5) * 0.4, pose: r() < 0.5 ? 'tablet' : 'stand', ph: r() * 6 })
      else for (const s of [-1, 1]) people.push({ x: x + 2.6 + s * 0.45, z: zc + d / 2 + 1.6, r: s > 0 ? Math.PI - 0.3 : -0.3, pose: s > 0 ? 'tablet' : 'stand', ph: r() * 6, coat: s > 0 ? COAT.lead : undefined })   // 两个人说话
    }
    for (const zz of [band[0] + 0.5, band[1] - 0.5]) B.add(M.rail, bx(x1 - x0, 0.5, 0.4, (x0 + x1) / 2, 9.4, zz))
    // 除尘风管：每个工位上方一根竖管接到顶部主管
    for (let x = x0 + 9; x < x1 - 6; x += 16) { B.add(M.duct, new THREE.CylinderGeometry(0.3, 0.3, 3, 12).translate(x, 5.8, zc)); B.add(M.duct, bx(2.2, 0.6, 1.6, x, 4.0, zc)) }
    // 工位之间：待焊件料架和托盘
    for (let x = x0 + 1; x < x1; x += 16) { for (let l = 0; l < 3; l++) B.add(M.frame, bx(1.6, 0.2, 2.2, x, 0.3 + l * 0.5, zc - 5)); B.add(M.rack, bx(0.08, 1.6, 0.08, x - 0.8, 0.8, zc - 6.1), bx(0.08, 1.6, 0.08, x + 0.8, 0.8, zc - 6.1)); B.add(M.pallet, bx(1.2, 0.14, 1.0, x, 0.07, zc + 5)); B.add(M.steel, bx(1.1, 0.5, 0.9, x, 0.4, zc + 5)) }
  }
  // 沿街侧：焊好的车架堆放
  for (let x = x0 + 4; x < x1 - 4; x += 5.5) for (let l = 0; l < 3; l++) B.add(M.frame, bx(4.2, 0.35, 1.2, x, 0.2 + l * 0.42, 50 + (l % 2) * 0.1), bx(4.2, 0.35, 1.2, x, 0.2 + l * 0.42, 56))
  for (let x = x0 + 4; x < x1 - 4; x += 8) B.add(M.steel, bx(6, 0.6, 1.6, x, 0.3, -77))
  people.push(walk(2, x0 + 3, x1 - 3, 8), walk(0, x0 + 3, x1 - 3, 30))
  out.add(B.into(new THREE.Group()), workers(people), ...trucks([{ x: x0 + 20, z: AISLES[3], r: Math.PI }]))
  // 焊花：每个焊点一团闪烁的点
  const N = sparks.length * 14, pos = new Float32Array(N * 3)
  const pg = new THREE.BufferGeometry(); pg.setAttribute('position', new THREE.BufferAttribute(pos, 3))
  const pm = new THREE.PointsMaterial({ map: glow('255,190,90', 1).map, size: 0.55, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending })
  const pts = new THREE.Points(pg, pm); pts.frustumCulled = false; out.add(pts)
  const core = new THREE.Points(new THREE.BufferGeometry().setAttribute('position', new THREE.Float32BufferAttribute(sparks.flat(), 3)), new THREE.PointsMaterial({ map: glow('220,235,255', 1).map, size: 2.4, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }))
  out.add(core)
  const rr = rng(5)
  fx.push((t) => {
    sparks.forEach((s, i) => {
      const on = Math.sin(t * (3 + (i % 5)) + i * 1.7) > -0.2
      for (let k = 0; k < 14; k++) {
        const j = (i * 14 + k) * 3, life = (t * 2.2 + k / 14 + i * 0.37) % 1
        if (!on) { pos[j + 1] = -10; continue }
        const a = rr() * 6.28, v = 0.6 + rr() * 1.4
        pos[j] = s[0] + Math.cos(a) * v * life; pos[j + 1] = s[1] + 0.6 * life - 2.5 * life * life; pos[j + 2] = s[2] + Math.sin(a) * v * life
      }
    })
    pg.attributes.position.needsUpdate = true
    core.material.opacity = 0.6 + 0.4 * Math.abs(Math.sin(t * 23))
  })
}

function machining(zone, out) {
  const M = mats(), B = new Batch(), [x0, x1] = zone.x, people = [], r = rng(23)
  const cncs = []
  for (const band of [BANDS[2], BANDS[3]]) for (let x = x0 + 5; x < x1 - 4; x += 5.2) for (const dz of [-6, 6]) { const z = (band[0] + band[1]) / 2 + dz; cncs.push({ x, z }); if (r() < 0.4) people.push({ x: x + 1.1, z: z + 1.75, r: face(1), pose: r() < 0.6 ? 'work' : 'tablet', ph: r() * 6 }) }
  const body = new RoundedBoxGeometry(3.2, 2.5, 2.2, 2, 0.08).translate(0, 1.25, 0)
  out.add(inst(body, M.cnc, cncs), inst(new THREE.BoxGeometry(1.6, 1.0, 0.05).translate(-0.3, 1.5, 1.12), M.glass, cncs), inst(new THREE.BoxGeometry(0.5, 0.4, 0.05).translate(1.1, 1.6, 1.12), M.screen, cncs), inst(new THREE.BoxGeometry(3.3, 0.35, 2.3).translate(0, 0.17, 0), M.cncDark, cncs))
  // 激光切割机：长床 + 龙门
  for (let x = x0 + 8; x < x1 - 8; x += 16) {
    const z = (BANDS[1][0] + BANDS[1][1]) / 2
    B.add(M.cncDark, bx(13, 0.9, 3.4, x, 0.45, z)); B.add(M.cnc, bx(0.8, 1.0, 3.8, x - 2 + r() * 4, 1.4, z)); B.add(M.beam, bx(0.3, 0.3, 3.8, x, 1.95, z))
    B.add(M.glass, bx(13, 1.4, 0.05, x, 1.6, z + 1.9))
    B.add(M.steel, bx(3, 0.5, 1.5, x - 4, 0.25, z + 5), bx(3, 0.35, 1.5, x + 3, 0.18, z + 5))
  }
  for (let x = x0 + 6; x < x1 - 4; x += 7) for (let l = 0; l < 4; l++) B.add(M.steel, bx(6, 0.12, 1.5, x, 0.1 + l * 0.13, 55 + (x % 3)))
  racks(B, x0 + 3, x1 - 3, -77, [], 1.2, 3)
  out.add(B.into(new THREE.Group()), workers(people))
}

function testing(zone, out) {
  const M = mats(), B = new Batch(), [x0, x1] = zone.x
  const list = []
  for (const band of BANDS.slice(1, 4)) {
    const z = (band[0] + band[1]) / 2
    for (let x = x0 + 6; x < x1 - 5; x += 10) { B.add(M.cncDark, bx(7, 0.3, 4, x, 0.15, z)); B.add(M.lineEdge, bx(7, 0.05, 0.12, x, 0.31, z - 2), bx(7, 0.05, 0.12, x, 0.31, z + 2)); list.push({ x, y: 0.3, z, rot: 0 }) }
    B.add(M.glass, bx(x1 - x0 - 6, 3, 0.06, (x0 + x1) / 2, 1.5, band[1] - 1))
  }
  out.add(machineRows('tractor', list.filter((_, i) => i % 2 === 0)), machineRows('combine', list.filter((_, i) => i % 2 === 1)))
  out.add(B.into(new THREE.Group()))
}

/** 喷房 / 烘房：箱体 + 踢脚、两端门洞、侧面一排亮窗、顶上风机和风管（不然从上面看就是一个白盒子） */
function booth(B, mat, w, h, len, x, z) {
  const M = mats(), z0 = z - len / 2
  B.add(mat, bx(w, h, len, x, h / 2, z))
  B.add(M.cncDark, bx(w + 0.12, 0.35, len + 0.12, x, 0.18, z), bx(w * 0.55, h * 0.72, len + 0.16, x, h * 0.36, z))
  for (const s of [-1, 1]) for (let d = 2.5; d < len - 2; d += 5) { B.add(M.window, bx(0.08, 1.3, 3.2, x + s * w / 2, h * 0.55, z0 + d + 1)); B.add(M.tray, bx(0.12, h, 0.14, x + s * w / 2, h / 2, z0 + d - 1.2)) }
  for (let d = 5; d < len - 3; d += 8) { B.add(M.tray, bx(2.4, 0.9, 2.4, x - w * 0.2, h + 0.45, z0 + d)); B.add(M.cncDark, new THREE.CylinderGeometry(0.9, 0.9, 0.2, 14).translate(x - w * 0.2, h + 0.98, z0 + d)) }
  B.add(M.duct, bx(0.8, 0.7, len - 3, x + w * 0.27, h + 0.6, z))
}
function painting(zone, out, fx) {
  const M = mats(), B = new Batch(), [x0, x1] = zone.x, xm = (x0 + x1) / 2
  booth(B, M.booth, 8, 5.5, 40, xm - 6, -40); booth(B, M.booth, 8, 5.5, 34, xm - 6, 15)
  booth(B, M.oven, 9, 4.5, 50, xm + 6, -20)
  for (let z = -78; z < 64; z += 6) B.add(M.screen, bx(0.05, 0.6, 1.5, xm - 10.05, 3, z))
  // 悬挂链：环形轨道 + 挂着的红色车架（随时间走）
  const path = new THREE.CurvePath(), y = 7.2, a = x0 + 3, b = x1 - 3, c = -80, d = 62
  path.add(new THREE.LineCurve3(new THREE.Vector3(a, y, c), new THREE.Vector3(a, y, d))); path.add(new THREE.LineCurve3(new THREE.Vector3(a, y, d), new THREE.Vector3(b, y, d)))
  path.add(new THREE.LineCurve3(new THREE.Vector3(b, y, d), new THREE.Vector3(b, y, c))); path.add(new THREE.LineCurve3(new THREE.Vector3(b, y, c), new THREE.Vector3(a, y, c)))
  for (const [p, q] of [[[a, c], [a, d]], [[a, d], [b, d]], [[b, d], [b, c]], [[b, c], [a, c]]]) { const len = Math.hypot(q[0] - p[0], q[1] - p[1]); B.add(M.rail, bx(Math.abs(q[0] - p[0]) + 0.3, 0.25, Math.abs(q[1] - p[1]) + 0.3, (p[0] + q[0]) / 2, y, (p[1] + q[1]) / 2)); void len }
  out.add(B.into(new THREE.Group()))
  const N = 60, hang = new THREE.InstancedMesh(mergeGeometries([bx(0.06, 2.2, 0.06, 0, -1.1, 0), bx(1.2, 0.3, 2.6, 0, -2.4, 0), bx(1.0, 0.8, 0.2, 0, -2.0, 1.0)].map(clean)), M.frame, N)
  hang.castShadow = true; out.add(hang)
  const m = new THREE.Matrix4(), L = path.getLength(), p = new THREE.Vector3()
  fx.push((t) => { for (let i = 0; i < N; i++) { path.getPointAt(((t * 0.4 + i * L / N) % L) / L, p); hang.setMatrixAt(i, m.makeTranslation(p.x, p.y, p.z)) } hang.instanceMatrix.needsUpdate = true })
}

/** 场景里的各组人和叉车（等 GLB 到了一起换） */
export const crewsOf = (root) => { const out = []; root.traverse((o) => { if (o.userData.tick) out.push(o) }); return out }

/** 生成全部车间。返回 { group, zones: Map(id → Group), update(t) } */
export function buildInterior() {
  const M = mats(), group = new THREE.Group(); group.name = 'interior'
  const [x0, x1, z0, z1] = MAIN.rect, H = MAIN.h
  // 柱网（每区自己的柱子跟着区显示）+ 高棚灯
  const zones = new Map(), fx = []
  const builders = { asm: assembly, weld: welding, cut: machining, test: testing, paint: painting }
  for (const zn of MAIN.zones) {
    const g = new THREE.Group(); g.name = 'in-' + zn.id; g.visible = false
    const B = new Batch()
    for (let x = x0; x <= x1 + 0.1; x += 23) if (x >= zn.x[0] - 0.1 && x < zn.x[1] - 0.1 && x > x0 + 1) for (const z of COL_Z) B.add(M.column, bx(0.3, H, 0.4, x, H / 2, z))
    // 内墙面（外墙内侧，浅色）
    B.into(g)
    const mine = []; builders[zn.id]?.(zn, g, mine)
    for (const f of mine) fx.push((t) => { if (g.visible) f(t) })   // 揭顶看得见的车间才动
    zones.set(zn.id, g); group.add(g)
  }
  const crews = crewsOf(group)   // 看得见的车间里的人和叉车才动
  return { group, zones, crews, update: (t) => { fx.forEach((f) => f(t)); for (const c of crews) if (c.parent.visible) c.userData.tick(t) } }
}

/** 主角：一台单独的拖拉机（近景用，精度和成排的一样，但能单独打光） */
export const heroMachine = (kind) => machine(kind)

/** 发车：平板车上装一台收割机，旁边叉车和人（位置在布局的 LOADING 里） */
export function loadingBay() {
  const g = new THREE.Group(), { truck: [tx, tz], forklift: [fx, fz], worker: [wx, wz] } = LOADING; g.name = 'loading'
  const put = (o, name) => { o.name = name; g.add(o); return o }
  const tk = put(heroMachine('truck'), 'truck'); tk.position.set(tx, 0, tz); tk.rotation.y = Math.PI
  const on = put(heroMachine('combine'), 'onBed'); on.position.set(tx + 1, 1.2, tz); on.rotation.y = Math.PI
  const fk = [{ x: fx, z: fz, r: 0.25 }]
  put(forklifts(fk), 'forklift'); put(workers(drivers(fk)), 'driver')
  put(workers([{ x: wx, z: wz, r: -2.65, pose: 'reach', ph: 1, coat: COAT.move }]), 'worker')   // 指挥的人在叉车侧前方，面朝司机
  return g
}
