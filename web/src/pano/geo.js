// 生成器共用的几何工具：墙、平面、盒子、窗带，按材质合并。
import * as THREE from 'three'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'

// ---------- 几何工具：贴图坐标按米（同一张平铺贴图在所有楼上尺度一致） ----------
/** 竖直矩形面：从 (x0,z0) 到 (x1,z1)，高 y0..y1，法线朝 out 一侧。u = 沿墙米数 / su，v = 高度 / sv */
export function wallQuad(x0, z0, x1, z1, y0, y1, su = 4, sv = 4, u0 = 0) {
  const len = Math.hypot(x1 - x0, z1 - z0)
  const g = new THREE.BufferGeometry()
  g.setAttribute('position', new THREE.Float32BufferAttribute([x0, y0, z0, x1, y0, z1, x1, y1, z1, x0, y1, z0], 3))
  g.setAttribute('uv', new THREE.Float32BufferAttribute([u0 / su, y0 / sv, (u0 + len) / su, y0 / sv, (u0 + len) / su, y1 / sv, u0 / su, y1 / sv], 2))
  g.setIndex([0, 1, 2, 0, 2, 3]); g.computeVertexNormals()
  return g.toNonIndexed()
}
/** 盒子四面墙（逆时针一圈，法线朝外） */
export function walls([x0, x1, z0, z1], y0, y1, su, sv) {
  return [wallQuad(x0, z1, x1, z1, y0, y1, su, sv), wallQuad(x1, z1, x1, z0, y0, y1, su, sv), wallQuad(x1, z0, x0, z0, y0, y1, su, sv), wallQuad(x0, z0, x0, z1, y0, y1, su, sv)]
}
/** 水平矩形（朝上），uv 按米 / s */
export function flat([x0, x1, z0, z1], y, s = 20) {
  const g = new THREE.PlaneGeometry(x1 - x0, z1 - z0); g.rotateX(-Math.PI / 2); g.translate((x0 + x1) / 2, y, (z0 + z1) / 2)
  const p = g.attributes.position, uv = g.attributes.uv
  for (let i = 0; i < p.count; i++) uv.setXY(i, p.getX(i) / s, -p.getZ(i) / s)
  return g.toNonIndexed()
}
export function box(w, h, d, x, y, z, ry = 0) { const g = new THREE.BoxGeometry(w, h, d); if (ry) g.rotateY(ry); g.translate(x, y, z); return g.toNonIndexed() }
const clean = (g) => { for (const k of Object.keys(g.attributes)) if (!['position', 'normal', 'uv'].includes(k)) g.deleteAttribute(k); if (!g.attributes.uv) g.setAttribute('uv', new THREE.Float32BufferAttribute(new Float32Array(g.attributes.position.count * 2), 2)); return g.index ? g.toNonIndexed() : g }

/** 一段窗带：沿墙 (x0,z0)→(x1,z1)，离墙 off，高 y0..y1，一张贴图 12 m 长、一条窗高 */
export function band(x0, z0, x1, z1, y0, y1, off = 0.06) {
  const dx = x1 - x0, dz = z1 - z0, l = Math.hypot(dx, dz), nx = -dz / l, nz = dx / l // 朝外（和 walls() 的绕向一致）
  const g = wallQuad(x0 + nx * off, z0 + nz * off, x1 + nx * off, z1 + nz * off, y0, y1, 12, 1)
  const p = g.attributes.position, uv = g.attributes.uv; for (let i = 0; i < uv.count; i++) uv.setY(i, (p.getY(i) - y0) / (y1 - y0))
  return g
}

/** 按材质收集几何体，最后合并 */
export class Batch {
  constructor() { this.m = new Map() }
  add(mat, ...geos) { if (!this.m.has(mat)) this.m.set(mat, []); this.m.get(mat).push(...geos.map(clean)); return this }
  build(name, { cast = true, receive = true } = {}) {
    const grp = new THREE.Group(); grp.name = name
    for (const [mat, arr] of this.m) {
      if (!arr.length) continue
      const mesh = new THREE.Mesh(mergeGeometries(arr, false), mat)
      mesh.castShadow = cast && !mat.transparent; mesh.receiveShadow = receive
      grp.add(mesh)
    }
    return grp
  }
}
