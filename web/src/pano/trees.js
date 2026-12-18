// 树：常绿阔叶行道树（圆而密的树冠，下面露一截树干）。树冠 = 几团球形上铺「叶簇片」（带透明边的小方片），法线按树冠朝外，
// 受光像一整团叶子，不会一片片发亮；里面一个偏暗的核挡住缝隙。贴图在画布上现画，没有外部素材。
import * as THREE from 'three'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import { canvas, tex, rng } from './textures.js'

export const TREE = { h: 10, r: 4.6 } // s = 1 时的树高和树冠半径（米，含叶簇片的透明边）

/** 叶簇贴图：一簇重叠的叶子，四周透明 */
export function leafTexture() {
  const S = 256, r = rng(41)
  return tex(canvas(S, S, (g) => {
    g.clearRect(0, 0, S, S)
    for (let i = 0; i < 260; i++) {
      const a = r() * 6.28, d = Math.sqrt(r()) * S * 0.4, x = S / 2 + Math.cos(a) * d, y = S / 2 + Math.sin(a) * d
      const v = 120 + Math.floor((i / 260) * 100 + r() * 35) // 先画的在下面，暗一点
      g.fillStyle = `rgb(${v - 6},${v},${Math.floor(v * 0.72)})`
      g.beginPath(); g.ellipse(x, y, 11 + r() * 6, 4.5 + r() * 2.5, r() * 6.28, 0, 6.28); g.fill()
    }
  }), { repeat: false })
}

const LOBES = [[0, 6.6, 0, 2.9], [2.0, 6.0, 0.5, 2.0], [-1.9, 6.2, -0.7, 2.1], [0.4, 5.9, 2.0, 2.0], [-0.5, 5.8, -2.1, 2.0], [0.5, 8.0, -0.3, 1.9], [-1.1, 7.6, 1.2, 1.7], [1.5, 7.5, -1.3, 1.6]]

/** 树冠几何体：cards = 叶簇片数 */
export function crownGeometry(cards, hi = true) {
  const r = rng(43), pos = [], nor = [], uv = [], col = [], c = new THREE.Vector3(0, 6, 0)
  const n = new THREE.Vector3(), p = new THREE.Vector3(), t = new THREE.Vector3(), b = new THREE.Vector3(), out = new THREE.Vector3(), q = new THREE.Vector3()
  const size = Math.sqrt(150 / cards) * 2.6
  for (let i = 0; i < cards; i++) {
    const L = LOBES[i % LOBES.length], z = 1 - 2 * ((i + 0.5) / cards), a = i * 2.39996 + r() * 0.5
    n.set(Math.cos(a) * Math.sqrt(1 - z * z), z * 0.95 + 0.05, Math.sin(a) * Math.sqrt(1 - z * z)).normalize()
    p.set(L[0], L[1], L[2]).addScaledVector(n, L[3] * (0.66 + r() * 0.3))
    // 片的朝向：大致朝外，再随机歪一点
    q.copy(n).add(t.set(r() - 0.5, r() - 0.5, r() - 0.5).multiplyScalar(1.3)).normalize()
    t.set(r() - 0.5, r() - 0.5, r() - 0.5).cross(q).normalize(); b.crossVectors(q, t)
    const s = size * (0.8 + r() * 0.4) / 2
    const quad = [[-1, -1], [1, -1], [1, 1], [-1, -1], [1, 1], [-1, 1]]
    for (const [x, y] of quad) {
      const X = p.x + (t.x * x + b.x * y) * s, Y = Math.max(2.7, p.y + (t.y * x + b.y * y) * s), Z = p.z + (t.z * x + b.z * y) * s
      pos.push(X, Y, Z); uv.push((x + 1) / 2, (y + 1) / 2)
      out.set(X, Y, Z).sub(c).normalize(); nor.push(out.x, out.y, out.z)
      const k = 0.5 + 0.5 * THREE.MathUtils.smoothstep(Y, 3, 8.5); col.push(k, k, k) // 下面和里面暗
    }
  }
  const cardG = new THREE.BufferGeometry()
  cardG.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); cardG.setAttribute('normal', new THREE.Float32BufferAttribute(nor, 3))
  cardG.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2)); cardG.setAttribute('color', new THREE.Float32BufferAttribute(col, 3))
  const core = LOBES.map(([x, y, z, rad]) => {
    const g = new THREE[hi ? 'IcosahedronGeometry' : 'OctahedronGeometry'](rad * (hi ? 0.68 : 0.72), 0).translate(x, y, z), m = g.attributes.position.count
    g.setAttribute('color', new THREE.Float32BufferAttribute(new Float32Array(m * 3).fill(0.5), 3))
    for (let i = 0; i < m; i++) g.attributes.uv.setXY(i, 0.5 + [0.22, -0.22, 0][i % 3], 0.5 + [-0.15, -0.15, 0.24][i % 3]) // 核也贴叶子最密的那块，从缝里看是深处的叶子
    return g
  })
  return mergeGeometries([cardG, ...core])
}

export function trunkGeometry(hi = true) {
  const stem = new THREE.CylinderGeometry(0.17, 0.27, 5.4, hi ? 7 : 5, 1, true).translate(0, 2.7, 0)
  if (!hi) return stem
  const limb = (x, z, len, tilt, a) => new THREE.CylinderGeometry(0.07, 0.13, len, 5).translate(0, len / 2, 0).rotateZ(tilt).rotateY(a).translate(x, 2.9, z)
  return mergeGeometries([stem, limb(0, 0, 3, 0.7, 0.4), limb(0, 0, 3, 0.75, 2.5), limb(0, 0, 2.8, 0.65, 4.5)])
}

export function leafMaterial() {
  const m = new THREE.MeshStandardMaterial({ map: leafTexture(), vertexColors: true, alphaTest: 0.45, side: THREE.DoubleSide, roughness: 0.85 })
  // 叶簇片两面都用树冠朝外的法线（默认背面会把法线翻过来，一片亮一片黑）
  m.onBeforeCompile = (s) => { s.fragmentShader = s.fragmentShader.replace('#include <normal_fragment_begin>', 'float faceDirection = 1.0;\nvec3 normal = normalize( vNormal );\nvec3 nonPerturbedNormal = normal;') }
  return m
}
