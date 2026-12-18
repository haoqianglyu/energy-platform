// 远处城市：厂区四周一圈工业园（成片厂房、路网、路灯和零星亮窗），只为夜景有纵深。全部实例绘制，几次绘制调用。
import * as THREE from 'three'
import { canvas, tex, rng, glow, pvRoof } from './textures.js'
import { NEIGHBORS, ELEVATED } from './layout/yanmar.js'

const R = 1100, BLOCK = 150, ROAD = 22

/** 远处地面：深色地块 + 路网（1 px ≈ 1 m） */
function farGround() {
  const S = 2048, k = S / (R * 2)
  const cv = canvas(S, S, (g) => {
    g.fillStyle = '#1b1f1c'; g.fillRect(0, 0, S, S)
    const r = rng(14)
    for (let i = 0; i < 3000; i++) { g.fillStyle = `rgba(${r() < 0.5 ? '40,46,38' : '28,30,32'},0.5)`; g.fillRect(r() * S, r() * S, 4 + r() * 30, 4 + r() * 30) }
    g.fillStyle = '#2c2f33'
    for (let v = -R; v <= R; v += BLOCK) { g.fillRect((v + R - ROAD / 2) * k, 0, ROAD * k, S); g.fillRect(0, (v + R - ROAD / 2) * k, S, ROAD * k) }
  })
  const map = tex(cv, { repeat: false })
  const m = new THREE.Mesh(new THREE.PlaneGeometry(R * 2, R * 2).rotateX(-Math.PI / 2), new THREE.MeshStandardMaterial({ map, roughness: 1 }))
  m.position.y = -0.08; m.receiveShadow = true; m.name = 'far-ground'
  return m
}

const near = (x, z, pad) => x > -305 - pad && x < 275 + pad && z > -120 - pad && z < 150 + pad
const hitsNeighbor = (x0, x1, z0, z1) => NEIGHBORS.some(({ rect: [a, b, c, d] }) => x0 < b + 8 && x1 > a - 8 && z0 < d + 8 && z1 > c - 8)
/** 楼的矩形离高架桥面边不到 8 m（四个角分在中线两侧 = 横跨过去，也算） */
function nearElevated(x0, x1, z0, z1) {
  const { a, b, width } = ELEVATED, dx = b[0] - a[0], dz = b[1] - a[1], len = Math.hypot(dx, dz)
  const s = [[x0, z0], [x1, z0], [x0, z1], [x1, z1]].map(([x, z]) => ((x - a[0]) * dz - (z - a[1]) * dx) / len), pad = width / 2 + 8
  return Math.min(...s) < pad && Math.max(...s) > -pad
}

export function buildCity() {
  const group = new THREE.Group(); group.name = 'city'
  const far = farGround(); group.add(far)
  const r = rng(99), boxes = [], lights = [], lamps = []
  for (let bx = -R; bx < R; bx += BLOCK) for (let bz = -R; bz < R; bz += BLOCK) {
    // 每个街区切 1–4 栋
    const n = 1 + Math.floor(r() * 3.5)
    for (let i = 0; i < n; i++) {
      const w = 35 + r() * (BLOCK - ROAD - 45), d = 25 + r() * (BLOCK / n - 30)
      const x0 = bx + ROAD / 2 + 4 + r() * (BLOCK - ROAD - 8 - w), z0 = bz + ROAD / 2 + 4 + i * (BLOCK - ROAD) / n
      const x1 = x0 + w, z1 = Math.min(z0 + d, bz + BLOCK - ROAD / 2 - 4)
      const cx = (x0 + x1) / 2, cz = (z0 + z1) / 2
      if (near(cx, cz, Math.max(w, d) / 2) || hitsNeighbor(x0, x1, z0, z1) || nearElevated(x0, x1, z0, z1) || z1 - z0 < 12) continue
      const h = 7 + r() * (r() < 0.12 ? 30 : 10)
      boxes.push({ x: cx, z: cz, w: x1 - x0, d: z1 - z0, h, pv: r() < 0.45, shade: 0.75 + r() * 0.4 })
      // 零星亮窗（长边一排）
      if (r() < 0.6) for (let wx = x0 + 3; wx < x1 - 3; wx += 3 + r() * 6) if (r() < 0.45) lights.push([wx, h * (0.3 + r() * 0.4), z1 + 0.3, r() < 0.7])
    }
    // 路灯：沿路每 36 m
    for (let t = 0; t < BLOCK; t += 72) { const xx = bx + t, zz = bz + t; if (!near(xx, bz, 0)) lamps.push([xx, 9, bz + ROAD / 2 - 2]); if (!near(bx, zz, 0)) lamps.push([bx + ROAD / 2 - 2, 9, zz]) }
  }
  // 墙体：单位立方体实例
  const wallG = new THREE.BoxGeometry(1, 1, 1).translate(0, 0.5, 0)
  const walls = new THREE.InstancedMesh(wallG, new THREE.MeshStandardMaterial({ color: 0x8b9297, roughness: 0.8, metalness: 0.2 }), boxes.length)
  const roofG = new THREE.PlaneGeometry(1, 1).rotateX(-Math.PI / 2)
  const pvMap = pvRoof().map.clone(); pvMap.repeat.set(4, 3)
  const pvBoxes = boxes.filter((b) => b.pv), plain = boxes.filter((b) => !b.pv)
  const roofPv = new THREE.InstancedMesh(roofG, new THREE.MeshStandardMaterial({ map: pvMap, roughness: 0.5, metalness: 0.3 }), pvBoxes.length)
  const roofPlain = new THREE.InstancedMesh(roofG, new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.75, metalness: 0.2 }), plain.length)
  walls.name = 'city-boxes'
  const m = new THREE.Matrix4(), c = new THREE.Color()
  boxes.forEach((b, i) => { walls.setMatrixAt(i, m.makeScale(b.w, b.h, b.d).setPosition(b.x, 0, b.z)); walls.setColorAt(i, c.setScalar(b.shade * 0.4)) })
  pvBoxes.forEach((b, i) => roofPv.setMatrixAt(i, m.makeScale(b.w - 1, 1, b.d - 1).setPosition(b.x, b.h + 0.05, b.z)))
  plain.forEach((b, i) => { roofPlain.setMatrixAt(i, m.makeScale(b.w, 1, b.d).setPosition(b.x, b.h + 0.05, b.z)); roofPlain.setColorAt(i, c.set([0x59606b, 0x4d5560, 0x5a6878, 0x646a70][Math.floor(b.shade * 10) % 4]).multiplyScalar(0.85)) })
  for (const im of [walls, roofPv, roofPlain]) { im.receiveShadow = true; im.computeBoundingSphere(); group.add(im) }
  // 亮窗和路灯：点精灵
  const pts = (arr, color, size, op = 1) => {
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(arr.flatMap((p) => p.slice(0, 3)), 3))
    const p = new THREE.Points(g, new THREE.PointsMaterial({ map: glow(color, 1).map, size, transparent: true, opacity: op, depthWrite: false, blending: THREE.AdditiveBlending }))
    return p
  }
  group.add(pts(lamps, '255,190,120', 3.5, 0.5))
  // 远处地面的路网贴图是这里自己画的，要自己释放（光晕贴图是 textures.js 的缓存，由 disposeTextures 统一放）
  return { group, dispose() { pvMap.dispose(); far.material.map.dispose(); group.traverse((o) => { o.geometry?.dispose(); o.material?.dispose() }) } }
}
