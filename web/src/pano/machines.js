// 农机整机：拖拉机、履带式全喂入联合收割机、乘坐式插秧机。全部用代码搭（不用外部模型），无任何真实品牌标识。
// 每种机型按材质合并成几块几何体：成品场几百台用实例绘制（每种材质一次绘制）。
// 朝向：车头朝 +x，原点在车下地面中心，单位米。
import * as THREE from 'three'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js'
import { canvas, tex } from './textures.js'

// ---------- 材质 ----------
let MATS = null
export function machineMats() {
  if (MATS) return MATS
  // 贴花图集：三行，各机型一行（虚构型号，无真实品牌）
  const decal = tex(canvas(512, 384, (g) => {
    g.clearRect(0, 0, 512, 384)
    for (const [i, a, b] of [[0, 'YM', '704'], [1, 'YM', '1180'], [2, 'YM', '6R']]) {
      const y = i * 128
      g.fillStyle = '#1c1d20'; g.fillRect(0, y + 70, 512, 22)
      g.fillStyle = '#f2f2f2'; g.font = 'italic 900 52px "Arial Black",Arial,sans-serif'; g.textBaseline = 'middle'; g.fillText(a, 14, y + 36)
      g.font = '800 30px Arial,sans-serif'; g.fillText(b, 104, y + 40)
      g.fillRect(14, y + 104, 300, 4)
    }
  }), { repeat: false })
  MATS = {
    red: new THREE.MeshPhysicalMaterial({ color: 0xb8141c, roughness: 0.34, metalness: 0.05, clearcoat: 0.7, clearcoatRoughness: 0.18 }),
    dark: new THREE.MeshStandardMaterial({ color: 0x2a2d31, roughness: 0.55, metalness: 0.45 }),
    rubber: new THREE.MeshStandardMaterial({ color: 0x141516, roughness: 0.92, metalness: 0 }),
    rim: new THREE.MeshStandardMaterial({ color: 0xbfbbb1, roughness: 0.42, metalness: 0.35, side: THREE.DoubleSide }),
    steel: new THREE.MeshStandardMaterial({ color: 0x9aa1a7, roughness: 0.3, metalness: 0.85 }),
    black: new THREE.MeshStandardMaterial({ color: 0x0e0f11, roughness: 0.5, metalness: 0.2 }),
    white: new THREE.MeshStandardMaterial({ color: 0xb9bbb8, roughness: 0.5, metalness: 0.05 }),
    glass: new THREE.MeshPhysicalMaterial({ color: 0x2a3a44, roughness: 0.04, metalness: 0.1, transparent: true, opacity: 0.28, depthWrite: false, envMapIntensity: 1.6 }),
    lamp: new THREE.MeshStandardMaterial({ color: 0xc9d0d4, emissive: 0xfff4dc, emissiveIntensity: 0.05, roughness: 0.45, metalness: 0.1 }), // 停着的车不开灯,
    amber: new THREE.MeshStandardMaterial({ color: 0xffa020, emissive: 0xff8a00, emissiveIntensity: 0.15, roughness: 0.3 }),
    tail: new THREE.MeshStandardMaterial({ color: 0x8a0b0b, emissive: 0x600000, emissiveIntensity: 0.6, roughness: 0.3 }),
    decal: new THREE.MeshStandardMaterial({ map: decal, transparent: true, roughness: 0.35, metalness: 0.05, polygonOffset: true, polygonOffsetFactor: -2 }),
    yellow: new THREE.MeshStandardMaterial({ color: 0xe0a41c, roughness: 0.45, metalness: 0.1 }),
    seedling: new THREE.MeshStandardMaterial({ color: 0x5d7448, roughness: 0.9 }),
  }
  return MATS
}

// ---------- 搭建工具 ----------
const V = (x, y, z) => new THREE.Vector3(x, y, z)
const M4 = (p = [0, 0, 0], r = [0, 0, 0], s = [1, 1, 1]) => new THREE.Matrix4().compose(V(...p), new THREE.Quaternion().setFromEuler(new THREE.Euler(...r)), V(...s))
class Kit {
  constructor() { this.parts = {} }
  add(mat, geo, p, r, s) {
    let g = geo.index ? geo.toNonIndexed() : geo.clone()
    for (const k of Object.keys(g.attributes)) if (!['position', 'normal', 'uv'].includes(k)) g.deleteAttribute(k)
    if (!g.attributes.uv) g.setAttribute('uv', new THREE.Float32BufferAttribute(new Float32Array(g.attributes.position.count * 2), 2))
    g.applyMatrix4(p instanceof THREE.Matrix4 ? p : M4(p, r, s))
    ;(this.parts[mat] ||= []).push(g)
    return this
  }
  box(mat, [w, h, d], p, r) { return this.add(mat, new THREE.BoxGeometry(w, h, d), p, r) }
  rbox(mat, [w, h, d], rad, p, r) { return this.add(mat, new RoundedBoxGeometry(w, h, d, 3, Math.min(rad, w / 2.01, h / 2.01, d / 2.01)), p, r) }
  cyl(mat, rt, rb, h, p, r, seg = 20) { return this.add(mat, new THREE.CylinderGeometry(rt, rb, h, seg), p, r) }
  /** 侧面轮廓（x-y 平面的点）沿 z 挤出 depth，居中 */
  extrude(mat, pts, depth, p = [0, 0, 0], bevel = 0.03, r) {
    const s = new THREE.Shape(pts.map(([x, y]) => new THREE.Vector2(x, y)))
    const g = new THREE.ExtrudeGeometry(s, { depth: depth - bevel * 2, bevelEnabled: bevel > 0, bevelSize: bevel, bevelThickness: bevel, bevelSegments: 2, curveSegments: 8 })
    g.translate(0, 0, -(depth - bevel * 2) / 2)
    return this.add(mat, g, p, r)
  }
  merge(other, m) { for (const [k, arr] of Object.entries(other.parts)) for (const g of arr) this.add(k, g, m); return this }
  /** 贴花：row = 图集第几行（0 拖拉机、1 收割机、2 插秧机） */
  decal(w, h, row, p, r) {
    const g = new THREE.PlaneGeometry(w, h), uv = g.attributes.uv
    for (let i = 0; i < uv.count; i++) uv.setY(i, (2 - row + uv.getY(i)) / 3)
    return this.add('decal', g, p, r)
  }
  build() {
    const out = {}
    for (const [k, arr] of Object.entries(this.parts)) { const g = mergeGeometries(arr, false); g.computeBoundingSphere(); out[k] = g }
    return out
  }
}

// ---------- 轮胎和轮辋 ----------
/** 农用轮胎：轴沿 z，R 外半径，w 宽，ri 轮辋半径；lugs 人字花纹条数（每侧） */
function wheel({ R, w, ri, lugs = 20, lugH = 0.045, rimMat = 'rim', dish = 0.06 }) {
  const k = new Kit(), seg = 40
  const h = w / 2
  const prof = [[ri, -h * 0.92], [ri + (R - ri) * 0.25, -h], [R - 0.07, -h * 0.96], [R - 0.02, -h * 0.78], [R, -h * 0.5], [R, h * 0.5], [R - 0.02, h * 0.78], [R - 0.07, h * 0.96], [ri + (R - ri) * 0.25, h], [ri, h * 0.92]]
  const tire = new THREE.LatheGeometry(prof.map(([r, y]) => new THREE.Vector2(r, y)).reverse(), seg)
  tire.rotateX(Math.PI / 2)
  k.add('rubber', tire)
  // 人字花纹：两侧交错斜条
  const lug = new THREE.BoxGeometry(lugH, 0.07, h * 0.95)
  for (let s = -1; s <= 1; s += 2) for (let i = 0; i < lugs; i++) {
    const th = (i + (s > 0 ? 0.5 : 0)) / lugs * Math.PI * 2
    const m = new THREE.Matrix4().makeRotationZ(th).multiply(M4([R + lugH / 2 - 0.012, 0, s * h * 0.47], [s * 0.62, 0, 0]))
    k.add('rubber', lug, m)
  }
  // 轮辋：碟形 + 轮缘 + 轮毂和螺栓
  const rim = new THREE.LatheGeometry([[0.001, dish + 0.02], [ri * 0.32, dish + 0.02], [ri * 0.38, dish], [ri * 0.9, -0.01], [ri * 0.97, -h * 0.7], [ri * 1.02, -h * 0.82], [ri * 1.02, -h * 0.9]].map(([r, y]) => new THREE.Vector2(r, y)), 28)
  rim.rotateX(Math.PI / 2)
  k.add(rimMat, rim)
  const lip = new THREE.TorusGeometry(ri * 1.0, 0.018, 6, 32)
  k.add(rimMat, lip, [0, 0, h * 0.86]); k.add(rimMat, lip, [0, 0, -h * 0.86])
  k.cyl('dark', ri * 0.22, ri * 0.24, 0.12, [0, 0, dish + 0.07], [Math.PI / 2, 0, 0], 16)
  for (let i = 0; i < 8; i++) { const a = i / 8 * Math.PI * 2; k.cyl('steel', 0.018, 0.018, 0.04, [Math.cos(a) * ri * 0.3, Math.sin(a) * ri * 0.3, dish + 0.04], [Math.PI / 2, 0, 0], 6) }
  // 碟面上的减重孔（深色圆片）
  for (let i = 0; i < 6; i++) { const a = (i + 0.5) / 6 * Math.PI * 2; k.cyl('black', ri * 0.09, ri * 0.09, 0.01, [Math.cos(a) * ri * 0.62, Math.sin(a) * ri * 0.62, dish * 0.5 + 0.012], [Math.PI / 2, 0, 0], 10) }
  return k
}
/** 把轮子放到 (x, y, z)；z < 0 一侧转 180°，两边碟面都朝外 */
const placeWheel = (k, wk, x, y, z) => k.merge(wk, M4([x, y, z], [0, z > 0 ? 0 : Math.PI, 0]))

// ---------- 拖拉机（约 70 马力带驾驶室，含前配重和后悬挂长约 4.5，宽 2.0，高 2.75） ----------
function tractor() {
  const k = new Kit()
  const rearX = -0.95, frontX = 1.3, Rr = 0.74, Rf = 0.47
  placeWheel(k, wheel({ R: Rr, w: 0.42, ri: 0.46, lugs: 22 }), rearX, Rr, 0.83)
  placeWheel(k, wheel({ R: Rr, w: 0.42, ri: 0.46, lugs: 22 }), rearX, Rr, -0.83)
  const fwk = wheel({ R: Rf, w: 0.28, ri: 0.3, lugs: 26, lugH: 0.022 })
  placeWheel(k, fwk, frontX, Rf, 0.74); placeWheel(k, fwk, frontX, Rf, -0.74)
  // 底盘：变速箱、后桥壳、前桥
  k.rbox('dark', [2.6, 0.5, 0.62], 0.06, [0.15, 0.68, 0])
  k.cyl('dark', 0.16, 0.16, 1.5, [rearX, Rr, 0], [Math.PI / 2, 0, 0], 16)
  k.box('dark', [0.22, 0.2, 1.3], [frontX, Rf + 0.02, 0])
  k.rbox('dark', [1.25, 0.45, 0.5], 0.05, [1.2, 0.82, 0]) // 发动机
  // 引擎盖（侧面轮廓挤出）：前端略低、圆角
  const hood = [[-0.05, 0.92], [1.95, 0.92], [2.02, 0.98], [2.05, 1.24], [1.96, 1.36], [1.7, 1.42], [0.25, 1.62], [-0.05, 1.63]]
  k.extrude('red', hood, 0.86, [0.05, 0, 0], 0.06)
  k.box('black', [0.04, 0.26, 0.62], [2.155, 1.1, 0]) // 进气格栅
  for (let i = 0; i < 5; i++) k.box('dark', [0.03, 0.014, 0.6], [2.18, 0.99 + i * 0.05, 0])
  for (const z of [-0.24, 0.24]) { k.box('black', [0.3, 0.09, 0.22], [1.98, 1.37, z], [0, 0, -0.35]); k.box('lamp', [0.26, 0.05, 0.18], [1.99, 1.4, z], [0, 0, -0.35]) }
  k.decal(1.3, 0.33, 0, [1.0, 1.2, 0.432]) // 侧面字和腰线
  k.decal(1.3, 0.33, 0, [1.0, 1.2, -0.432], [0, Math.PI, 0])
  k.rbox('black', [0.3, 0.2, 0.62], 0.04, [2.28, 0.74, 0]) // 前配重
  k.box('dark', [0.32, 0.36, 0.5], [2.05, 0.75, 0])
  // 排气管（右前）
  k.cyl('black', 0.05, 0.05, 1.2, [0.18, 2.0, 0.3], [0, 0, 0], 12)
  k.cyl('black', 0.075, 0.075, 0.45, [0.18, 1.85, 0.3], [0, 0, 0], 12)
  // 驾驶室
  const cx0 = -1.45, cx1 = 0.12, cy0 = 1.18, cy1 = 2.55, cz = 0.66
  k.rbox('dark', [cx1 - cx0, 0.18, cz * 2 + 0.06], 0.04, [(cx0 + cx1) / 2, cy0 - 0.05, 0])
  for (const [x, z] of [[cx0, cz], [cx0, -cz], [cx1, cz], [cx1, -cz]]) k.box('black', [0.07, cy1 - cy0, 0.07], [x, (cy0 + cy1) / 2, z])
  k.box('black', [0.05, 0.05, cz * 2], [cx1, cy0 + 0.55, 0])
  k.box('glass', [0.02, cy1 - cy0 - 0.08, cz * 2 - 0.06], [cx1 + 0.01, (cy0 + cy1) / 2, 0])
  k.box('glass', [0.02, cy1 - cy0 - 0.1, cz * 2 - 0.06], [cx0 - 0.01, (cy0 + cy1) / 2 + 0.03, 0])
  for (const s of [-1, 1]) {
    k.box('glass', [cx1 - cx0 - 0.06, cy1 - cy0 - 0.06, 0.02], [(cx0 + cx1) / 2, (cy0 + cy1) / 2, s * (cz + 0.01)])
    k.box('black', [0.04, cy1 - cy0, 0.04], [cx0 + 0.55, (cy0 + cy1) / 2, s * cz]) // 门框
    k.box('steel', [0.14, 0.02, 0.03], [cx0 + 0.7, cy0 + 0.75, s * (cz + 0.04)]) // 门把手
    k.box('black', [0.04, 0.28, 0.16], [cx1 + 0.05, cy1 - 0.42, s * (cz + 0.36)]) // 后视镜
    k.box('black', [0.03, 0.03, 0.34], [cx1 - 0.0, cy1 - 0.3, s * (cz + 0.18)])
    k.box('black', [0.32, 0.06, 0.4], [cx0 + 0.55, 0.62, s * 0.66]) // 上车踏板
    k.box('black', [0.28, 0.04, 0.3], [cx0 + 0.6, 0.92, s * 0.78])
  }
  k.rbox('red', [cx1 - cx0 + 0.22, 0.16, cz * 2 + 0.26], 0.06, [(cx0 + cx1) / 2 - 0.03, cy1 + 0.07, 0]) // 顶棚
  k.rbox('white', [cx1 - cx0 - 0.1, 0.06, cz * 2 - 0.1], 0.03, [(cx0 + cx1) / 2 - 0.03, cy1 + 0.17, 0])
  for (const z of [-0.45, 0.45]) { k.box('lamp', [0.05, 0.07, 0.14], [cx1 + 0.13, cy1 + 0.04, z]); k.box('lamp', [0.05, 0.07, 0.14], [cx0 - 0.13, cy1 + 0.04, z], [0, Math.PI, 0]) }
  k.cyl('amber', 0.06, 0.07, 0.12, [cx0 + 0.3, cy1 + 0.26, 0.42], [0, 0, 0], 12) // 警示灯
  k.rbox('black', [0.5, 0.55, 0.5], 0.08, [cx0 + 0.5, cy0 + 0.45, 0]) // 座椅
  k.add('black', new THREE.TorusGeometry(0.19, 0.02, 6, 20), [cx1 - 0.35, cy0 + 0.75, 0], [0, Math.PI / 2, 0.5])
  k.box('dark', [0.32, 0.6, 0.5], [cx1 - 0.15, cy0 + 0.3, 0]) // 仪表台
  // 后挡泥板（弧形挤出）
  for (const s of [-1, 1]) {
    const pts = []
    for (let i = 0; i <= 14; i++) { const a = 0.15 + (Math.PI - 0.3) * i / 14; pts.push([Math.cos(a) * (Rr + 0.1), Math.sin(a) * (Rr + 0.1)]) }
    for (let i = 14; i >= 0; i--) { const a = 0.15 + (Math.PI - 0.3) * i / 14; pts.push([Math.cos(a) * (Rr + 0.04), Math.sin(a) * (Rr + 0.04)]) }
    k.extrude('red', pts, 0.55, [rearX, Rr, s * 0.84], 0.015)
    k.box('tail', [0.03, 0.08, 0.12], [rearX - 0.82, Rr + 0.45, s * 0.96])
  }
  // 后悬挂（三点）和动力输出
  for (const s of [-1, 1]) k.box('dark', [0.75, 0.07, 0.07], [rearX - 0.75, 0.52, s * 0.4], [0, s * 0.15, -0.25])
  k.box('dark', [0.6, 0.06, 0.06], [rearX - 0.6, 1.12, 0], [0, 0, 0.15])
  k.cyl('steel', 0.04, 0.04, 0.2, [rearX - 0.32, 0.7, 0], [0, 0, Math.PI / 2], 10)
  k.rbox('dark', [0.45, 0.5, 0.35], 0.04, [rearX - 0.15, 0.95, 0]) // 后桥中央
  k.rbox('dark', [0.5, 0.3, 0.28], 0.04, [-0.2, 0.75, 0.52]) // 油箱
  return k.build()
}

// ---------- 履带式全喂入联合收割机（长 5.4 宽 2.3 高 2.85） ----------
function combine() {
  const k = new Kit()
  // 履带：跑道形轮廓挤出 + 履齿 + 支重轮
  const tL = 2.3, tH = 0.56, tr = tH / 2, tx = -0.55
  for (const s of [-1, 1]) {
    const z = s * 0.78
    const pts = []
    for (let i = 0; i <= 10; i++) { const a = -Math.PI / 2 + Math.PI * i / 10; pts.push([tL / 2 - tr + Math.cos(a) * tr, tr + Math.sin(a) * tr]) }
    for (let i = 0; i <= 10; i++) { const a = Math.PI / 2 + Math.PI * i / 10; pts.push([-tL / 2 + tr + Math.cos(a) * tr * 0.9, tr * 0.95 + Math.sin(a) * tr * 0.9]) }
    k.extrude('rubber', pts, 0.46, [tx, 0, z], 0.02)
    for (let i = 0; i < 34; i++) { const xx = tx - tL / 2 + tr + i * (tL - 2 * tr) / 33; k.box('rubber', [0.05, 0.03, 0.46], [xx, 0.005, z]); k.box('rubber', [0.04, 0.02, 0.47], [xx, tH + 0.005, z]) } // 履带板（上下两面）
    for (let i = 0; i < 14; i++) { const a = Math.PI / 2 + Math.PI * i / 13, ex = tx - tL / 2 + tr, fx = tx + tL / 2 - tr; k.box('rubber', [0.04, 0.02, 0.47], [ex + Math.cos(a) * (tr * 0.9 + 0.01), tr * 0.95 + Math.sin(a) * (tr * 0.9 + 0.01), z], [0, 0, a]); k.box('rubber', [0.04, 0.02, 0.47], [fx - Math.cos(a) * (tr + 0.01), tr + Math.sin(a) * (tr + 0.01), z], [0, 0, -a]) }
    for (const xx of [tx - 0.35, tx + 0.35]) k.cyl('dark', 0.06, 0.06, 0.3, [xx, tH - 0.07, z], [Math.PI / 2, 0, 0], 10) // 托带轮
    for (let i = 0; i < 4; i++) k.cyl('dark', 0.11, 0.11, 0.48, [tx - 0.62 + i * 0.42, 0.16, z], [Math.PI / 2, 0, 0], 14)
    k.cyl('dark', 0.21, 0.21, 0.48, [tx + tL / 2 - tr, tr, z], [Math.PI / 2, 0, 0], 18) // 驱动轮
    k.cyl('dark', 0.2, 0.2, 0.48, [tx - tL / 2 + tr, tr * 0.95, z], [Math.PI / 2, 0, 0], 18)
    k.box('dark', [tL - 0.5, 0.14, 0.2], [tx, 0.38, z - s * 0.06]) // 履带架
  }
  k.box('dark', [3.0, 0.18, 1.7], [-0.4, 0.66, 0]) // 底架
  // 脱粒部（左后，红色）
  k.rbox('red', [2.2, 1.25, 1.2], 0.08, [-1.05, 1.38, -0.5])
  for (let i = 0; i < 7; i++) k.box('dark', [0.22, 0.03, 0.02], [-1.75 + i * 0.12, 1.25, -1.11]) // 散热百叶
  k.rbox('dark', [0.85, 0.5, 0.02], 0.01, [-1.6, 1.2, -1.105])
  k.decal(1.4, 0.36, 1, [-0.95, 1.65, -1.112], [0, Math.PI, 0])
  // 粮箱（右侧，高）
  k.rbox('red', [1.95, 1.55, 0.95], 0.09, [-0.85, 1.52, 0.55])
  k.rbox('white', [1.95, 0.1, 0.95], 0.04, [-0.85, 2.32, 0.55])
  k.decal(1.4, 0.36, 1, [-0.85, 1.6, 1.032])
  // 卸粮筒：后部立管 + 顶部横管 + 出口
  k.cyl('red', 0.14, 0.14, 1.6, [-1.85, 1.85, 0.75], [0, 0, 0], 14)
  k.cyl('red', 0.13, 0.13, 3.3, [-0.3, 2.62, 0.75], [0, 0, Math.PI / 2], 14)
  k.add('dark', new THREE.TorusGeometry(0.16, 0.025, 6, 16), [-1.0, 2.62, 0.75], [0, Math.PI / 2, 0]); k.add('dark', new THREE.TorusGeometry(0.16, 0.025, 6, 16), [0.4, 2.62, 0.75], [0, Math.PI / 2, 0])
  k.cyl('dark', 0.13, 0.11, 0.3, [1.35, 2.45, 0.75], [0, 0, 0], 12)
  k.box('dark', [0.08, 0.6, 0.08], [1.05, 2.25, 0.75]) // 托架
  // 发动机罩（驾驶室后、粮箱前）
  k.rbox('red', [0.8, 0.9, 1.0], 0.08, [0.4, 1.2, 0.45])
  for (let i = 0; i < 6; i++) k.box('dark', [0.55, 0.025, 0.02], [0.42, 0.95 + i * 0.08, 0.96])
  // 驾驶室（左前）
  const cx0 = -0.05, cx1 = 1.05, cy0 = 0.85, cy1 = 2.45, z0 = -1.1, z1 = -0.05
  k.rbox('dark', [cx1 - cx0, 0.25, z1 - z0], 0.04, [(cx0 + cx1) / 2, cy0, (z0 + z1) / 2])
  for (const [x, z] of [[cx0, z0], [cx0, z1], [cx1, z0], [cx1, z1]]) k.box('black', [0.06, cy1 - cy0, 0.06], [x, (cy0 + cy1) / 2, z])
  k.box('glass', [0.02, cy1 - cy0 - 0.1, z1 - z0 - 0.06], [cx1 + 0.01, (cy0 + cy1) / 2, (z0 + z1) / 2])
  k.box('glass', [cx1 - cx0 - 0.06, cy1 - cy0 - 0.1, 0.02], [(cx0 + cx1) / 2, (cy0 + cy1) / 2, z0 - 0.01])
  k.box('glass', [cx1 - cx0 - 0.06, cy1 - cy0 - 0.4, 0.02], [(cx0 + cx1) / 2, (cy0 + cy1) / 2 + 0.15, z1 + 0.01])
  k.rbox('red', [cx1 - cx0 + 0.25, 0.15, z1 - z0 + 0.2], 0.06, [(cx0 + cx1) / 2 + 0.05, cy1 + 0.07, (z0 + z1) / 2])
  k.rbox('white', [cx1 - cx0 - 0.1, 0.05, z1 - z0 - 0.15], 0.02, [(cx0 + cx1) / 2 + 0.05, cy1 + 0.16, (z0 + z1) / 2])
  for (const z of [z0 + 0.2, z1 - 0.2]) k.box('lamp', [0.05, 0.08, 0.16], [cx1 + 0.18, cy1 + 0.04, z])
  k.cyl('amber', 0.06, 0.07, 0.12, [cx0 + 0.25, cy1 + 0.25, z0 + 0.25], [0, 0, 0], 12)
  k.rbox('black', [0.45, 0.6, 0.5], 0.08, [cx0 + 0.4, cy0 + 0.45, (z0 + z1) / 2])
  k.box('black', [0.04, 0.42, 0.18], [cx1 + 0.12, cy1 - 0.45, z0 - 0.22]); k.box('black', [0.03, 0.03, 0.26], [cx1 + 0.04, cy1 - 0.3, z0 - 0.1]) // 后视镜
  // 输送槽（从割台斜向上到脱粒部）
  k.box('red', [1.3, 0.42, 0.62], [1.45, 0.85, -0.55], [0, 0, 0.3])
  // 割台：侧面 U 形轮廓沿 z 挤出（底板 + 后壁）
  const hx = 2.2, hw = 2.25, hz = -0.1
  k.extrude('dark', [[-0.55, 0.15], [0.55, 0.15], [0.62, 0.2], [0.5, 0.26], [-0.4, 0.3], [-0.45, 1.05], [-0.6, 1.05]], hw, [hx, 0, hz], 0.02)
  k.box('red', [0.18, 0.75, hw + 0.04], [hx - 0.52, 0.72, hz]) // 后壁外的红罩
  k.cyl('steel', 0.14, 0.14, hw - 0.1, [hx - 0.15, 0.45, hz], [Math.PI / 2, 0, 0], 16) // 搅龙
  for (let i = 0; i < 18; i++) k.box('steel', [0.05, 0.02, 0.06], [hx + 0.62, 0.17, hz - hw / 2 + 0.1 + i * (hw - 0.2) / 17]) // 割刀护指
  for (const s of [-1, 1]) {
    k.extrude('red', [[-0.6, 0.12], [0.8, 0.12], [1.05, 0.08], [0.2, 0.7], [-0.6, 1.1]], 0.05, [hx, 0, hz + s * (hw / 2 + 0.03)], 0.01) // 侧板
    k.extrude('black', [[0, 0], [0.45, 0.03], [0, 0.22]], 0.06, [hx + 0.75, 0.06, hz + s * (hw / 2 + 0.03)], 0.01) // 分禾器尖
  }
  // 拨禾轮：轴 + 五根压板 + 辐条
  const rx = hx + 0.25, ry = 1.25, rr = 0.48
  k.cyl('dark', 0.04, 0.04, hw, [rx, ry, hz], [Math.PI / 2, 0, 0], 10)
  for (let i = 0; i < 5; i++) {
    const a = i / 5 * Math.PI * 2
    k.box('yellow', [0.05, 0.05, hw - 0.1], [rx + Math.cos(a) * rr, ry + Math.sin(a) * rr, hz])
    for (const s of [-1, 0, 1]) k.box('dark', [rr, 0.025, 0.025], [rx + Math.cos(a) * rr / 2, ry + Math.sin(a) * rr / 2, hz + s * (hw / 2 - 0.12)], [0, 0, a])
    for (let j = 0; j < 9; j++) k.box('steel', [0.012, 0.22, 0.012], [rx + Math.cos(a) * rr, ry + Math.sin(a) * rr - 0.11, hz - hw / 2 + 0.15 + j * (hw - 0.3) / 8])
  }
  for (const s of [-1, 1]) k.box('red', [1.3, 0.06, 0.06], [hx - 0.35, 1.2, hz + s * (hw / 2 - 0.05)], [0, 0, -0.1]) // 拨禾轮支臂
  // 后部排草口
  k.rbox('dark', [0.3, 0.6, 1.0], 0.05, [-2.2, 1.0, -0.5])
  k.box('tail', [0.03, 0.08, 0.12], [-2.16, 1.75, -0.9]); k.box('tail', [0.03, 0.08, 0.12], [-1.84, 1.75, 0.9])
  // 粮箱分缝、检修门、扶梯
  for (const x of [-1.35, -0.35]) k.box('dark', [0.02, 1.3, 0.01], [x, 1.5, 1.034])
  k.box('red', [0.7, 0.6, 0.03], [-1.55, 1.1, -1.12]); k.box('dark', [0.08, 0.03, 0.04], [-1.3, 1.1, -1.14])
  for (let i = 0; i < 5; i++) k.box('steel', [0.03, 0.03, 0.42], [cx0 - 0.08, 0.6 + i * 0.3, z0 - 0.06 + 0.0])
  for (const dz of [-0.2, 0.2]) k.box('steel', [0.03, 1.5, 0.03], [cx0 - 0.08, 1.2, z0 + dz - 0.06])
  return k.build()
}

// ---------- 乘坐式插秧机（长 3.0 宽 2.0 高 1.7） ----------
function transplanter() {
  const k = new Kit()
  const rw = wheel({ R: 0.46, w: 0.08, ri: 0.36, lugs: 12, lugH: 0.08, dish: 0.02 }), fw = wheel({ R: 0.36, w: 0.07, ri: 0.27, lugs: 10, lugH: 0.07, dish: 0.02 }) // 水田轮：细、高花纹
  for (const s of [-1, 1]) { placeWheel(k, rw, -0.45, 0.46, s * 0.62); placeWheel(k, fw, 0.85, 0.36, s * 0.55) }
  k.box('dark', [1.7, 0.18, 0.55], [0.2, 0.5, 0])
  // 车身：前部引擎罩（红）+ 白色踏板
  k.extrude('red', [[0.35, 0.62], [1.3, 0.62], [1.42, 0.74], [1.38, 0.98], [0.95, 1.06], [0.35, 1.1]], 0.62, [0, 0, 0], 0.05)
  // 遮阳棚
  for (const [x, z] of [[-0.75, -0.5], [-0.75, 0.5], [0.15, -0.5], [0.15, 0.5]]) k.box('steel', [0.035, 1.35, 0.035], [x, 1.38, z])
  k.rbox('white', [1.15, 0.05, 1.25], 0.02, [-0.3, 2.07, 0])
  // 划线杆（收起，斜立在两侧）
  for (const s of [-1, 1]) k.box('yellow', [0.03, 1.1, 0.03], [-0.85, 1.2, s * 1.0], [s * 0.35, 0, 0])
  k.rbox('white', [1.6, 0.08, 1.35], 0.03, [-0.05, 0.68, 0])
  for (const z of [-0.18, 0.18]) k.box('lamp', [0.03, 0.06, 0.12], [1.44, 0.95, z])
  k.decal(0.75, 0.2, 2, [0.85, 0.86, 0.322])
  k.decal(0.75, 0.2, 2, [0.85, 0.86, -0.322], [0, Math.PI, 0])
  // 方向盘柱、座椅、遮阳顶
  k.cyl('black', 0.045, 0.045, 0.55, [0.25, 1.22, 0], [0, 0, 0.4], 8)
  k.rbox('dark', [0.25, 0.3, 0.5], 0.04, [0.32, 1.1, 0])
  k.add('black', new THREE.TorusGeometry(0.17, 0.018, 6, 18), [0.18, 1.45, 0], [Math.PI / 2 - 0.4, 0, 0])
  k.rbox('black', [0.4, 0.15, 0.45], 0.05, [-0.4, 1.0, 0]); k.rbox('black', [0.1, 0.4, 0.45], 0.04, [-0.62, 1.2, 0])
  // 后部插秧部：倾斜的秧箱架（6 行）+ 浮板
  k.box('dark', [0.25, 0.25, 0.4], [-0.95, 0.65, 0])
  k.box('steel', [0.08, 0.08, 1.95], [-1.15, 0.55, 0])
  for (let i = 0; i < 6; i++) {
    const z = -0.83 + i * 0.333
    k.box('rim', [0.85, 0.03, 0.28], [-1.35, 1.05, z], [0, 0, 0.55]) // 秧箱底板
    k.box('seedling', [0.8, 0.05, 0.25], [-1.33, 1.09, z], [0, 0, 0.55])
    k.box('dark', [0.06, 0.35, 0.05], [-1.2, 0.35, z]) // 插秧爪
    k.box('rim', [0.6, 0.03, 0.22], [-1.35, 0.12, z]) // 浮板
  }
  k.box('steel', [0.04, 0.6, 0.04], [-1.0, 0.95, 0.95]); k.box('steel', [0.04, 0.6, 0.04], [-1.0, 0.95, -0.95])
  // 侧面预备秧架
  for (const s of [-1, 1]) {
    for (let j = 0; j < 2; j++) { k.box('steel', [0.6, 0.02, 0.32], [0.2, 1.0 + j * 0.25, s * 0.86]); k.box('seedling', [0.55, 0.04, 0.28], [0.2, 1.03 + j * 0.25, s * 0.86]) }
    for (const x of [-0.08, 0.48]) k.box('steel', [0.03, 0.62, 0.03], [x, 1.0, s * 0.86])
  }
  return k.build()
}

// ---------- 平板运输车（发车用，长 9.5 m，白色车头） ----------
function truck() {
  const k = new Kit()
  const tw = wheel({ R: 0.5, w: 0.3, ri: 0.3, lugs: 18, lugH: 0.02, rimMat: 'steel', dish: 0.04 })
  for (const x of [3.2, -1.6, -2.85]) for (const s of [-1, 1]) placeWheel(k, tw, x, 0.5, s * 1.0)
  k.box('dark', [8.6, 0.35, 0.9], [-0.2, 0.75, 0]) // 大梁
  k.rbox('white', [2.0, 2.3, 2.4], 0.12, [3.55, 2.05, 0]) // 驾驶室
  k.box('glass', [0.04, 0.9, 2.1], [4.56, 2.55, 0]); for (const s of [-1, 1]) k.box('glass', [1.2, 0.8, 0.04], [3.75, 2.55, s * 1.21])
  k.box('dark', [0.1, 0.5, 2.3], [4.58, 1.15, 0]); for (const s of [-1, 1]) k.box('lamp', [0.04, 0.16, 0.34], [4.6, 1.2, s * 0.85])
  k.rbox('red', [2.05, 0.18, 2.45], 0.05, [3.55, 3.2, 0])
  k.box('dark', [6.4, 0.22, 2.5], [-1.0, 1.08, 0]) // 平板
  for (const s of [-1, 1]) { k.box('yellow', [6.4, 0.08, 0.04], [-1.0, 1.16, s * 1.25]); k.box('tail', [0.04, 0.1, 0.2], [-4.22, 0.95, s * 1.0]) }
  for (const x of [-3.9, 1.8]) k.box('dark', [0.08, 0.5, 2.4], [x, 1.45, 0])
  return k.build()
}

const BUILDERS = { tractor, combine, transplanter, truck }
// 接地阴影（贴地的柔和暗斑）：车身尺寸 [长, 宽]，中心偏移 x
const FOOT = { tractor: [4.6, 2.5, 0.4], combine: [6.2, 2.8, 0.2], transplanter: [3.8, 2.4, -0.2], truck: [10, 2.9, 0] }
let blobTex = null
function blob(kind) {
  blobTex ||= tex(canvas(128, 128, (g) => {
    const gr = g.createRadialGradient(64, 64, 8, 64, 64, 64); gr.addColorStop(0, 'rgba(0,0,0,0.85)'); gr.addColorStop(0.55, 'rgba(0,0,0,0.5)'); gr.addColorStop(1, 'rgba(0,0,0,0)')
    g.fillStyle = gr; g.fillRect(0, 0, 128, 128)
  }), { repeat: false })
  const [l, w, ox] = FOOT[kind]
  const geo = new THREE.PlaneGeometry(l, w).rotateX(-Math.PI / 2).translate(ox, 0.03, 0)
  return { geo, mat: new THREE.MeshBasicMaterial({ map: blobTex, transparent: true, depthWrite: false, opacity: 0.75 }) }
}
const GEOS = {}
export const geosOf = (kind) => (GEOS[kind] ||= BUILDERS[kind]())

/** 单台（主角近景用）：Group，按材质一块 Mesh */
export function machine(kind) {
  const M = machineMats(), g = new THREE.Group()
  for (const [mk, geo] of Object.entries(geosOf(kind))) {
    const m = new THREE.Mesh(geo, M[mk]); m.castShadow = mk !== 'glass' && mk !== 'decal'; m.receiveShadow = true; g.add(m)
  }
  const b = blob(kind), s = new THREE.Mesh(b.geo, b.mat); s.renderOrder = -1; g.add(s)
  g.userData.kind = kind
  return g
}

/** 成排：list = [{ x, z, rot }]，每种材质一个 InstancedMesh */
export function machineRows(kind, list) {
  const M = machineMats(), g = new THREE.Group(), m4 = new THREE.Matrix4(), q = new THREE.Quaternion(), up = V(0, 1, 0), one = V(1, 1, 1)
  for (const [mk, geo] of Object.entries(geosOf(kind))) {
    const im = new THREE.InstancedMesh(geo, M[mk], list.length)
    list.forEach((p, i) => { im.setMatrixAt(i, m4.compose(V(p.x, p.y || 0, p.z), q.setFromAxisAngle(up, p.rot || 0), one)) })
    im.castShadow = mk !== 'glass' && mk !== 'decal'; im.receiveShadow = true
    im.computeBoundingSphere()
    g.add(im)
  }
  const b = blob(kind), sh = new THREE.InstancedMesh(b.geo, b.mat, list.length)
  list.forEach((p, i) => sh.setMatrixAt(i, m4.compose(V(p.x, p.y || 0, p.z), q.setFromAxisAngle(up, p.rot || 0), one)))
  sh.renderOrder = -1; sh.computeBoundingSphere(); g.add(sh)
  return g
}

export function disposeMachines() {
  for (const k of Object.keys(GEOS)) { for (const g of Object.values(GEOS[k])) g.dispose(); delete GEOS[k] }
  if (MATS) { for (const m of Object.values(MATS)) { m.map?.dispose(); m.dispose() } MATS = null }
  blobTex?.dispose(); blobTex = null
}
