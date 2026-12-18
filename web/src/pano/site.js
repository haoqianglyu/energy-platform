// 厂区生成器：读 layout/yanmar.js，生成建筑、围墙、门卫、树、路灯、停车场、篮球场、高架、邻厂、成品堆场。
// 同材质的静态几何体合并成一块（绘制次数少）；成排重复的东西（车、树、灯、整机）用实例绘制。
import * as THREE from 'three'
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js'
import { corrugated, pvRoof, plainRoof, windowBand, glow, wallWash, textTexture, vLogo, canvas, tex, rng } from './textures.js'
import { crownGeometry, trunkGeometry, leafMaterial } from './trees.js'
import { SITE, BUILDINGS, GATES, COURT, PARKING, YARD, ELEVATED, NEIGHBORS, edgeX } from './layout/yanmar.js'
import { buildGround, lampPoints, parkingSlots } from './ground.js'
import { machineRows } from './machines.js'
import { buildCity } from './city.js'

// ---------- 几何工具：贴图坐标按米（同一张平铺贴图在所有楼上尺度一致） ----------
/** 竖直矩形面：从 (x0,z0) 到 (x1,z1)，高 y0..y1，法线朝 out 一侧。u = 沿墙米数 / su，v = 高度 / sv */
function wallQuad(x0, z0, x1, z1, y0, y1, su = 4, sv = 4, u0 = 0) {
  const len = Math.hypot(x1 - x0, z1 - z0)
  const g = new THREE.BufferGeometry()
  g.setAttribute('position', new THREE.Float32BufferAttribute([x0, y0, z0, x1, y0, z1, x1, y1, z1, x0, y1, z0], 3))
  g.setAttribute('uv', new THREE.Float32BufferAttribute([u0 / su, y0 / sv, (u0 + len) / su, y0 / sv, (u0 + len) / su, y1 / sv, u0 / su, y1 / sv], 2))
  g.setIndex([0, 1, 2, 0, 2, 3]); g.computeVertexNormals()
  return g.toNonIndexed()
}
/** 盒子四面墙（逆时针一圈，法线朝外） */
function walls([x0, x1, z0, z1], y0, y1, su, sv) {
  return [wallQuad(x0, z1, x1, z1, y0, y1, su, sv), wallQuad(x1, z1, x1, z0, y0, y1, su, sv), wallQuad(x1, z0, x0, z0, y0, y1, su, sv), wallQuad(x0, z0, x0, z1, y0, y1, su, sv)]
}
/** 翻转面朝向（外墙的内侧面） */
function flipQuad(g) { const p = g.attributes.position; for (let i = 0; i < p.count; i += 3) { for (const k of [0, 1, 2]) { const a = p.getComponent(i + 1, k); p.setComponent(i + 1, k, p.getComponent(i + 2, k)); p.setComponent(i + 2, k, a) } } g.computeVertexNormals(); return g }
/** 水平矩形（朝上），uv 按米 / s */
function flat([x0, x1, z0, z1], y, s = 20) {
  const g = new THREE.PlaneGeometry(x1 - x0, z1 - z0); g.rotateX(-Math.PI / 2); g.translate((x0 + x1) / 2, y, (z0 + z1) / 2)
  const p = g.attributes.position, uv = g.attributes.uv
  for (let i = 0; i < p.count; i++) uv.setXY(i, p.getX(i) / s, -p.getZ(i) / s)
  return g.toNonIndexed()
}
function box(w, h, d, x, y, z, ry = 0) { const g = new THREE.BoxGeometry(w, h, d); if (ry) g.rotateY(ry); g.translate(x, y, z); return g.toNonIndexed() }
const clean = (g) => { for (const k of Object.keys(g.attributes)) if (!['position', 'normal', 'uv'].includes(k)) g.deleteAttribute(k); if (!g.attributes.uv) g.setAttribute('uv', new THREE.Float32BufferAttribute(new Float32Array(g.attributes.position.count * 2), 2)); return g.index ? g.toNonIndexed() : g }

/** 按材质收集几何体，最后合并 */
class Batch {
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

// ---------- 材质 ----------
function makeMats() {
  const wallC = corrugated('#c4c9cd'), wallD = corrugated('#8c949b'), wallB = corrugated('#7b8896'), pv = pvRoof(), roof = plainRoof('#9aa0a5'), roofD = plainRoof('#4d545a'), roofB = plainRoof('#7d8fa8')
  const brick = tex(canvas(256, 256, (g) => {
    const r = rng(4); g.fillStyle = '#5a2a22'; g.fillRect(0, 0, 256, 256)
    for (let y = 0; y < 32; y++) for (let x = 0; x < 9; x++) { const t = 0.8 + r() * 0.35; g.fillStyle = `rgb(${128 * t},${52 * t},${40 * t})`; g.fillRect(x * 30 + (y % 2) * 15 - 15, y * 8 + 1, 28, 6) }
  }))
  const fence = tex(canvas(128, 128, (g) => { g.clearRect(0, 0, 128, 128); g.fillStyle = '#1c1f22'; for (let x = 0; x < 128; x += 8) g.fillRect(x, 0, 2, 128); g.fillRect(0, 6, 128, 4); g.fillRect(0, 112, 128, 4) }))
  const M = {
    wall: new THREE.MeshStandardMaterial({ ...wallC, roughness: 0.62, metalness: 0.25, normalScale: new THREE.Vector2(0.5, 0.5) }),
    wallDark: new THREE.MeshStandardMaterial({ ...wallD, roughness: 0.6, metalness: 0.3 }),
    nWall: new THREE.MeshStandardMaterial({ ...corrugated('#6d757c'), roughness: 0.7, metalness: 0.2 }),
    nRoof: new THREE.MeshStandardMaterial({ ...plainRoof('#6a717b'), roughness: 0.7, metalness: 0.25 }),
    nRoofBlue: new THREE.MeshStandardMaterial({ ...plainRoof('#5a6c84'), roughness: 0.55, metalness: 0.3 }),
    inner: new THREE.MeshStandardMaterial({ color: 0x8f989e, roughness: 0.8, metalness: 0.1 }),
    wallBlue: new THREE.MeshStandardMaterial({ ...wallB, roughness: 0.45, metalness: 0.4 }),
    pv: new THREE.MeshStandardMaterial({ ...pv, metalness: 0.3 }),
    roof: new THREE.MeshStandardMaterial({ ...roof, roughness: 0.7, metalness: 0.3 }),
    roofDark: new THREE.MeshStandardMaterial({ ...roofD, roughness: 0.75, metalness: 0.2 }),
    roofBlue: new THREE.MeshStandardMaterial({ ...roofB, roughness: 0.5, metalness: 0.3 }),
    trim: new THREE.MeshStandardMaterial({ color: 0x5f666c, roughness: 0.6, metalness: 0.4 }),
    trimLight: new THREE.MeshStandardMaterial({ color: 0xb4b9bc, roughness: 0.55, metalness: 0.2 }),
    door: new THREE.MeshStandardMaterial({ color: 0xe2b21c, roughness: 0.5, metalness: 0.2 }),
    doorOpen: new THREE.MeshStandardMaterial({ color: 0x000000, emissive: 0xffd9a0, emissiveIntensity: 0.75 }),
    skylight: new THREE.MeshStandardMaterial({ color: 0x9aa3ad, emissive: 0xffd9a8, emissiveIntensity: 0.22, roughness: 0.3, metalness: 0.1 }),
    brick: new THREE.MeshStandardMaterial({ map: brick, roughness: 0.85 }),
    fence: new THREE.MeshStandardMaterial({ map: fence, alphaTest: 0.5, side: THREE.DoubleSide, roughness: 0.6, metalness: 0.5 }),
    concrete: new THREE.MeshStandardMaterial({ color: 0x8c8e8b, roughness: 0.9 }),
    deck: new THREE.MeshStandardMaterial({ color: 0x5b5e60, roughness: 0.85 }),
    pole: new THREE.MeshStandardMaterial({ color: 0x5a6066, roughness: 0.5, metalness: 0.6 }),
    lamp: new THREE.MeshStandardMaterial({ color: 0xffffff, emissive: 0xffd9a8, emissiveIntensity: 3 }),
    lampCool: new THREE.MeshStandardMaterial({ color: 0xffffff, emissive: 0xe6efff, emissiveIntensity: 0.8 }),
    equip: new THREE.MeshStandardMaterial({ color: 0xa9afb3, roughness: 0.5, metalness: 0.5 }),
    hoop: new THREE.MeshStandardMaterial({ color: 0xe8e8e8, roughness: 0.4 }),
    orange: new THREE.MeshStandardMaterial({ color: 0xd8471c, roughness: 0.5 }),
    signRed: new THREE.MeshStandardMaterial({ color: 0xc8161e, emissive: 0xff1a22, emissiveIntensity: 1.6, roughness: 0.4 }),
  }
  return M
}

/** 窗带材质（每种亮窗比例一种） */
const winMats = new Map()
function winMat(seed, lit, warm = true) {
  const k = `${seed}_${lit}_${warm}`
  if (!winMats.has(k)) { const t = windowBand(seed, lit, warm); winMats.set(k, new THREE.MeshStandardMaterial({ map: t.map, emissiveMap: t.emissiveMap, emissive: 0xffffff, emissiveIntensity: 1.25, roughness: 0.15, metalness: 0.6 })) }
  return winMats.get(k)
}
/** 一段窗带：沿墙 (x0,z0)→(x1,z1)，离墙 off，高 y0..y1，一张贴图 12 m */
function band(x0, z0, x1, z1, y0, y1, off = 0.06) {
  const dx = x1 - x0, dz = z1 - z0, l = Math.hypot(dx, dz), nx = -dz / l, nz = dx / l // 朝外（和 walls() 的绕向一致）
  const g = wallQuad(x0 + nx * off, z0 + nz * off, x1 + nx * off, z1 + nz * off, y0, y1, 12, 1)
  const uv = g.attributes.uv; for (let i = 0; i < uv.count; i++) uv.setY(i, uv.getY(i) > y0 + 0.001 ? 1 : 0) // v 0..1
  return g
}
// 注：wallQuad 的 uv.y = y / sv；上面把 v 归一化到 0..1，所以要按原 y 判断：
function bandFix(g, y0, y1) { const p = g.attributes.position, uv = g.attributes.uv; for (let i = 0; i < p.count; i++) uv.setY(i, (p.getY(i) - y0) / (y1 - y0)); return g }

// ---------- 建筑 ----------
function buildBuildings(M, roofs) {
  const B = new Batch()
  for (const b of BUILDINGS) {
    const [x0, x1, z0, z1] = b.rect, h = b.h
    if (b.kind === 'plant') {
      B.add(M.wall, ...walls(b.rect, 0, h))
      B.add(M.inner, ...walls([x0 + 0.35, x1 - 0.35, z0 + 0.35, z1 - 0.35], 0, h).map(flipQuad)) // 内墙面（揭顶时看得到）
      B.add(M.trim, ...walls([x0 - 0.3, x1 + 0.3, z0 - 0.3, z1 + 0.3], h, h + 1.1, 4, 4)) // 女儿墙
      B.add(M.inner, ...walls([x0 + 0.35, x1 - 0.35, z0 + 0.35, z1 - 0.35], h, h + 1.1).map(flipQuad))
      for (const r of [[x0 - 0.3, x1 + 0.3, z0 - 0.3, z0 + 0.35], [x0 - 0.3, x1 + 0.3, z1 - 0.35, z1 + 0.3], [x0 - 0.3, x0 + 0.35, z0, z1], [x1 - 0.35, x1 + 0.3, z0, z1]]) B.add(M.trimLight, flat(r, h + 1.1, 4)) // 墙顶压顶（揭顶时是「剖切边」）
      B.add(M.trim, ...walls([x0 - 0.05, x1 + 0.05, z0 - 0.05, z1 + 0.05], 0, 0.6, 4, 4)) // 勒脚
      // 两道窗带（长边）；正面上排第一段空着，墙上是红色 V 标
      for (const [za, zb, dir] of [[z1, z1, 1], [z0, z0, -1]]) {
        for (let x = x0 + 4, i = 0; x + 20 < x1; x += 24, i++) {
          const xa = dir > 0 ? x : x + 20, xb = dir > 0 ? x + 20 : x
          B.add(winMat(i + (dir > 0 ? 0 : 50), 0.85), bandFix(band(xa, za, xb, zb, 3.2, 4.6), 3.2, 4.6))
          if (i || dir < 0) B.add(winMat(i + 100, 0.7), bandFix(band(xa, za, xb, zb, 8.6, 10.2), 8.6, 10.2))
        }
      }
      // 正面卷帘门（黄色），隔一个开着透出车间灯光；门上雨棚
      let n = 0
      for (let x = x0 + 30; x < x1 - 10; x += 46, n++) {
        B.add(n % 2 ? M.door : M.doorOpen, box(6, 6, 0.2, x, 3, z1 + 0.1))
        B.add(M.trim, box(7.2, 0.25, 0.3, x, 6.2, z1 + 0.2), box(0.3, 6.2, 0.35, x - 3.3, 3.1, z1 + 0.18), box(0.3, 6.2, 0.35, x + 3.3, 3.1, z1 + 0.18))
        B.add(M.trimLight, box(8, 0.2, 2.2, x, 6.8, z1 + 1.1))
      }
      for (let z = z0 + 18; z < z1 - 8; z += 40) B.add(M.door, box(0.2, 6, 6, x1 + 0.1, 3, z))
    } else if (b.kind === 'office') {
      B.add(M.wallBlue, ...walls(b.rect, 0, h, 3, 3))
      B.add(M.trim, ...walls([x0 - 0.2, x1 + 0.2, z0 - 0.2, z1 + 0.2], h, h + 0.8, 4, 4))
      B.add(M.roofDark, flat(b.rect, h + 0.05, 8))
      // 竖向窗：长边一排（冷白）
      for (let x = x0 + 2; x < x1 - 1; x += 3.2) for (let fl = 0; fl < Math.floor((h - 1) / 4); fl++) {
        const y = 1.2 + fl * 4
        B.add(winMat(Math.floor(x * 7 + fl), 0.55, false), bandFix(band(x, z0, x - 1.6, z0, y, y + 2.4), y, y + 2.4))
      }
      for (let z = z0 + 2; z < z1 - 8; z += 3.2) for (let fl = 0; fl < Math.floor((h - 1) / 4); fl++) { const y = 1.2 + fl * 4; B.add(winMat(Math.floor(z * 5 + fl) + 300, 0.5, false), bandFix(band(x0, z, x0, z + 1.6, y, y + 2.4), y, y + 2.4)) }
      B.add(winMat(77, 0.9), bandFix(band(x1 - 26, z1, x1 - 6, z1, 0.4, 3.4), 0.4, 3.4)) // 一层大厅
    } else if (b.kind === 'brick') {
      B.add(M.brick, ...walls(b.rect, 0, h, 3, 3))
      B.add(M.trimLight, ...walls([x0 - 0.3, x1 + 0.3, z0 - 0.3, z1 + 0.3], h, h + 0.5, 4, 4))
      B.add(M.roofDark, flat([x0 - 0.3, x1 + 0.3, z0 - 0.3, z1 + 0.3], h + 0.5, 8))
      B.add(winMat(5, 1), bandFix(band(x0 + 1, z1, x1 - 1, z1, 1.0, 2.4), 1.0, 2.4))
      B.add(winMat(6, 1), bandFix(band(x1, z1 - 1, x1, z0 + 1, 1.0, 2.4), 1.0, 2.4))
    } else {
      const wm = b.roof === 'dark' ? M.wallDark : M.wall
      B.add(wm, ...walls(b.rect, 0, h))
      B.add(M.trim, ...walls([x0 - 0.2, x1 + 0.2, z0 - 0.2, z1 + 0.2], h, h + 0.6, 4, 4))
      const wy = Math.min(h * 0.45, 3.2)
      if (x1 - x0 > z1 - z0) for (let x = x0 + 3, i = 0; x + 10 < x1; x += 14, i++) { B.add(winMat(i * 13 + b.h * 10, b.roof === 'dark' ? 0.6 : 0.4), bandFix(band(x, z1, x + 10, z1, wy, wy + 1.3), wy, wy + 1.3)); B.add(winMat(i * 7 + 400, 0.3), bandFix(band(x + 10, z0, x, z0, wy, wy + 1.3), wy, wy + 1.3)) }
      else for (let z = z0 + 3, i = 0; z + 10 < z1; z += 14, i++) { B.add(winMat(i * 11 + b.h * 10, 0.45), bandFix(band(x1, z + 10, x1, z, wy, wy + 1.3), wy, wy + 1.3)); B.add(winMat(i * 5 + 450, 0.3), bandFix(band(x0, z, x0, z + 10, wy, wy + 1.3), wy, wy + 1.3)); if (i % 3 === 1) B.add(M.door, box(0.2, 4.5, 5, x1 + 0.1, 2.25, z + 5)) }
      for (let z = z0 + 10; z < z1 - 6; z += 30) B.add(M.door, box(0.2, 4.5, 5, x0 - 0.1, 2.25, z))
      const rm = b.roof === 'pv' ? M.pv : b.roof === 'dark' ? M.roofDark : M.roof
      ;(roofs.static ||= []).push([rm, flat(b.rect, h + 0.08, b.roof === 'pv' ? 20 : 8)])
      if (b.roof === 'equip') {
        // 冷却塔 2×2，后面一排机组，靠边一根总管
        for (let i = 0; i < 4; i++) { const x = (x0 + x1) / 2 + (i % 2 ? 3.2 : -2.4), z = z0 + 4 + (i >> 1) * 6; B.add(M.equip, box(5, 2.6, 5, x, h + 1.4, z)); B.add(M.trim, new THREE.CylinderGeometry(1.9, 1.9, 0.5, 20).translate(x, h + 2.9, z)) }
        B.add(M.equip, box(x1 - x0 - 5, 1.4, 3, (x0 + x1) / 2 + 0.5, h + 0.8, z1 - 5), box(1, 1, z1 - z0 - 2, x0 + 1, h + 0.6, (z0 + z1) / 2))
      }
    }
  }
  return B
}

/** 主厂房屋面：按车间分区拆开，揭顶时按区淡出。返回 { group, zones: Map(id → Group) } */
function buildMainRoof(M) { // eslint-disable-line no-param-reassign
  const b = BUILDINGS.find((x) => x.kind === 'plant'), [x0, x1, z0, z1] = b.rect, h = b.h + 0.1, sk = b.skylights
  const group = new THREE.Group(); group.name = 'mainRoof'
  const zones = new Map()
  for (const zn of b.zones) {
    const Bz = new Batch(), [a, c] = zn.x
    // 每区一套材质副本：揭顶时单独淡出（贴图共用）
    const C = {}, cl = (m) => (C[m.uuid] ||= m.clone())
    const M0 = M
    M = { pv: cl(M0.pv), roof: cl(M0.roof), skylight: cl(M0.skylight), trimLight: cl(M0.trimLight), equip: cl(M0.equip) }
    const noPv = b.pvSkip.some(([p, q]) => a >= p && c <= q)
    Bz.add(noPv ? M.roof : M.pv, flat([a, c, z0, z1], h, noPv ? 8 : 20))
    for (let i = 0; i < sk.count; i++) {
      const x = sk.first + i * sk.step
      if (x < a || x > c) continue
      const w = sk.width, za = z0 + sk.inset, zb = z1 - sk.inset
      Bz.add(M.skylight, flat([x - w / 2, x + w / 2, za, zb], h + 0.7, 4))
      Bz.add(M.trimLight, wallQuad(x - w / 2 - 0.4, za, x - w / 2 - 0.4, zb, h, h + 0.7, 4, 4), wallQuad(x + w / 2 + 0.4, zb, x + w / 2 + 0.4, za, h, h + 0.7))
    }
    // 屋面风机（一排小圆罩）
    for (let x = a + 6; x < c - 4; x += 11.5) for (const z of [z0 + 2.2, z1 - 2.2]) Bz.add(M.equip, new THREE.CylinderGeometry(0.45, 0.6, 0.8, 10).translate(x, h + 0.4, z))
    const g = Bz.build('roof-' + zn.id, { cast: true })
    g.userData.zone = zn.id; g.userData.mats = Object.values(M)
    M = M0
    zones.set(zn.id, g); group.add(g)
  }
  return { group, zones }
}

// ---------- 标识 ----------
function buildSigns(M) {
  const g = new THREE.Group(); g.name = 'signs'
  const lg = vLogo(), lm = new THREE.MeshStandardMaterial({ map: lg.map, transparent: true, emissive: 0xff2020, emissiveMap: lg.map, emissiveIntensity: 0.9, roughness: 0.4 })
  const add = (mat, w, h, x, y, z, ry) => { const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), mat); m.position.set(x, y, z); m.rotation.y = ry; g.add(m); return m }
  const main = BUILDINGS.find((b) => b.kind === 'plant')
  add(lm, 9, 9 / lg.aspect, main.rect[0] + 16, main.h - 2.2, main.rect[3] + 0.08, 0) // 主厂房正面东北角
  add(lm, 7, 7 / lg.aspect, main.rect[0] - 0.08, main.h - 2.5, 55, -Math.PI / 2)
  const strip = BUILDINGS.find((b) => b.id === 'strip')
  add(lm, 6, 6 / lg.aspect, (strip.rect[0] + strip.rect[1]) / 2, strip.h - 2, strip.rect[3] + 0.08, 0)
  const tr = BUILDINGS.find((b) => b.id === 'train')
  const t = textTexture(tr.sign, { color: '#ff2a2a', px: 120, weight: 900, italic: true })
  const tm = new THREE.MeshStandardMaterial({ map: t.tex, transparent: true, emissive: 0xff1a1a, emissiveMap: t.tex, emissiveIntensity: 2.2 })
  const word = add(tm, 16, 16 / t.aspect, (tr.rect[0] + tr.rect[1]) / 2 - 1, tr.h - 2.6, tr.rect[3] + 0.08, 0); word.name = 'train-sign'
  add(lm, 4, 4 / lg.aspect, tr.rect[1] - 3.5, tr.h - 2.6, tr.rect[3] + 0.08, 0)
  // 大门旁厂名牌（白底红字，贴在砖墙上）
  const nm = textTexture(SITE.name, { color: '#b0141c', bg: '#eef0f0', px: 64, weight: 700, font: '"PingFang SC","Microsoft YaHei",sans-serif', pad: 24 })
  const nmm = new THREE.MeshStandardMaterial({ map: nm.tex, emissive: 0xffffff, emissiveMap: nm.tex, emissiveIntensity: 0.35 })
  const gx = GATES[0].x + GATES[0].w / 2 + 6
  add(nmm, 9, 9 / nm.aspect, gx, 1.7, 100.45, 0).name = 'plate'
  return g
}

// ---------- 围墙、门、篮球场、停车场、车棚 ----------
function buildYardBits(M) {
  const B = new Batch(), [bx0, bx1, bz0, bz1] = SITE.bounds
  // 沿街：红砖矮墙 + 铁艺栏杆 + 砖柱，门洞处断开
  const cuts = GATES.map((g) => [g.x - g.w / 2, g.x + g.w / 2]).sort((a, b) => a[0] - b[0])
  let x = bx0
  for (const [a, c] of [...cuts, [bx1, bx1]]) {
    if (a > x) {
      B.add(M.brick, box(a - x, 0.7, 0.4, (x + a) / 2, 0.35, bz1))
      B.add(M.fence, wallQuad(x, bz1, a, bz1, 0.7, 2.3, 2, 1.6))
      for (let p = x; p <= a; p += 6) B.add(M.brick, box(0.5, 2.5, 0.5, p, 1.25, bz1))
    }
    x = c
  }
  // 其他三边：灰色实体围墙
  B.add(M.concrete, box(bx1 - edgeX(bz0), 2.4, 0.3, (edgeX(bz0) + bx1) / 2, 1.2, bz0), box(0.3, 2.4, bz1 - bz0, bx1, 1.2, 0))
  const tx = edgeX(bz0), ldx = bx0 - tx, ldz = bz1 - bz0 // 左边那道跟着高架斜
  B.add(M.concrete, box(0.3, 2.4, Math.hypot(ldx, ldz), (bx0 + tx) / 2, 1.2, 0, Math.atan2(ldx, ldz)))
  // 门：伸缩门（半开）+ 道闸
  for (const gt of GATES) {
    // 伸缩门收在右边（栅条，能看穿），道闸在左边
    const l = gt.w * 0.38, x1 = gt.x + gt.w / 2, n = Math.round(l / 0.42)
    for (let i = 0; i <= n; i++) { const px = x1 - (i / n) * l; B.add(M.hoop, box(0.06, 1.35, 0.06, px, 0.78, bz1 - 0.15), box(0.06, 1.35, 0.06, px, 0.78, bz1 - 0.5)); if (i < n) B.add(M.pole, box(0.05, 0.05, 0.5, px - 0.2, 1.2, bz1 - 0.32), box(0.4, 0.04, 0.04, px - 0.2, 0.5, bz1 - 0.15), box(0.4, 0.04, 0.04, px - 0.2, 1.1, bz1 - 0.15)) }
    B.add(M.trim, box(0.5, 1.6, 0.6, x1 - l - 0.25, 0.8, bz1 - 0.32))
    const x0 = gt.x - gt.w / 2
    B.add(M.door, box(0.35, 1.0, 0.35, x0 + 0.5, 0.5, bz1 - 1.5))
    B.add(M.hoop, box(gt.w * 0.5, 0.1, 0.08, x0 + 0.5 + gt.w * 0.25, 1.0, bz1 - 1.5))
  }
  B.add(M.brick, box(11.5, 2.5, 0.5, GATES[0].x + GATES[0].w / 2 + 5.75, 1.25, bz1)) // 厂名牌后面的实心砖墙
  // 篮球场：围网、篮架
  const [cx0, cx1, cz0, cz1] = COURT.rect, ccx = (cx0 + cx1) / 2, ccz = (cz0 + cz1) / 2
  B.add(M.fence, ...walls([cx0, cx1, cz0, cz1], 0, 3.5, 2, 1.75))
  for (const s of [-1, 1]) {
    const x = ccx + s * 15
    B.add(M.pole, box(0.25, 3.3, 0.25, x, 1.65, ccz), box(1.4, 0.15, 0.15, x - s * 0.7, 3.1, ccz))
    B.add(M.hoop, box(0.08, 1.05, 1.8, x - s * 1.25, 3.4, ccz))
    B.add(M.orange, new THREE.TorusGeometry(0.23, 0.02, 6, 16).rotateX(Math.PI / 2).translate(x - s * 1.55, 3.05, ccz))
  }
  for (const [x, z] of [[cx0, cz0], [cx1, cz0], [cx0, cz1], [cx1, cz1]]) B.add(M.pole, box(0.25, 9, 0.25, x, 4.5, z))
  // 光伏车棚：立柱 + 斜顶
  const [qx0, qx1, qz0, qz1] = PARKING.carport
  for (let px = qx0 + 3; px < qx1; px += 8) for (const pz of [qz0 + 6, qz1 - 6]) B.add(M.pole, box(0.3, 3.6, 0.3, px, 1.8, pz))
  const roofG = flat([qx0, qx1, qz0, qz1], 0, 20)
  roofG.rotateX(0); roofG.translate(0, 3.9, 0)
  return { B, carportRoof: roofG }
}

// ---------- 实例：树、路灯、车 ----------
function instanced(geo, mat, list, { cast = true, colors } = {}) {
  const im = new THREE.InstancedMesh(geo, mat, list.length), m = new THREE.Matrix4(), q = new THREE.Quaternion(), up = new THREE.Vector3(0, 1, 0)
  list.forEach((p, i) => {
    im.setMatrixAt(i, m.compose(new THREE.Vector3(p.x, p.y || 0, p.z), q.setFromAxisAngle(up, p.r || 0), new THREE.Vector3(p.s || 1, p.sy || p.s || 1, p.s || 1)))
    if (colors) im.setColorAt(i, new THREE.Color(colors(i, p)))
  })
  im.castShadow = cast; im.receiveShadow = true; im.computeBoundingSphere()
  return im
}
/** 门口、厂名牌、培训中心大字前面这几段不种树，保证看得见：[x0, x1] */
export function treeGaps() {
  const tr = BUILDINGS.find((b) => b.id === 'train').rect, g0 = GATES[0]
  return [...GATES.map((g) => [g.x - g.w / 2 - 7, g.x + g.w / 2 + 7]), [g0.x, g0.x + g0.w / 2 + 16], [tr[0] - 6, tr[1]]]
}
/** 行道树、厂内树的位置（[x, z]，s = 大小）。沿街两排大树，树冠基本相接；围墙内一排小一号 */
export function treePoints() {
  const pts = [], r = rng(31), gaps = treeGaps(), open = (x) => !gaps.some(([a, b]) => x > a && x < b)
  for (let x = -281; x <= 255; x += 8.5) { const p = { x: x + r() * 2, z: 103 + r() }; if (open(p.x)) pts.push(p); pts.push({ x: x + 4 + r() * 2, z: 140 + r() }) }
  for (let x = -262; x <= 236; x += 9) { const p = { x: x + r() * 2, z: 98.6 + r() * 0.6, s: 0.48 }; if (open(p.x) && (x < COURT.rect[0] - 4 || x > COURT.rect[1] + 2)) pts.push(p) }
  for (let z = -82; z < 60; z += 10) pts.push({ x: -171 + r(), z, s: 0.55 }) // 停车场边
  for (let x = -238; x < -170; x += 8) pts.push({ x, z: 66.5 + r() * 2, s: 0.5 }) // 综合楼后面
  const [ix0, ix1, iz0, iz1] = PARKING.island
  for (let x = ix0 + 5; x < ix1 - 2; x += 8) for (let z = iz0 + 5; z < iz1 - 2; z += 8) pts.push({ x: x + r() * 2, z: z + r() * 2, s: 0.5 + r() * 0.25 }) // 停车场上端的绿岛
  for (let z = 68; z < 95; z += 8) pts.push({ x: edgeX(z) + 8 + r() * 3, z, s: 0.65 }) // 综合楼左边
  for (let z = -95; z < 100; z += 9) pts.push({ x: 246 + r(), z, s: 0.8 })
  for (let z = -98; z < 98; z += 8) { pts.push({ x: edgeX(z) - 4.5 - r(), z, s: 0.85 }); pts.push({ x: edgeX(z + 4) - 11 - r(), z: z + 4, s: 0.95 }) } // 左边围墙外、高架下：两排跟着斜的绿化带
  const street = lampPoints().filter((l) => l.street)
  const clear = pts.filter((p) => !street.some((l) => Math.hypot(l.x - p.x, l.z - p.z) < 2.5)) // 灯杆不插在树干边上
  return clear.map((p) => ({ ...p, r: r() * 6.28, s: (p.s || 1) * (0.85 + r() * 0.3) }))
}
function carGeo() {
  const body = new THREE.BoxGeometry(4.4, 0.75, 1.8).translate(0, 0.62, 0)
  const cab = new THREE.BoxGeometry(2.3, 0.6, 1.6).translate(-0.2, 1.28, 0)
  const p = cab.attributes.position; for (let i = 0; i < p.count; i++) if (p.getY(i) > 1.4) p.setX(i, p.getX(i) * 0.78 - 0.1)
  const wheels = [-1.4, 1.4].flatMap((x) => [-0.8, 0.8].map((z) => new THREE.CylinderGeometry(0.33, 0.33, 0.22, 10).rotateX(Math.PI / 2).translate(x, 0.33, z)))
  return { body: mergeGeometries([body, cab].map(clean)), wheels: mergeGeometries(wheels.map(clean)), glass: new THREE.BoxGeometry(2.0, 0.42, 1.64).translate(-0.25, 1.28, 0) }
}

// ---------- 高架和车流 ----------
/** 高架路面贴图：沥青 + 车道线（中央隔离带两侧各 4 条车道，虚线 6 m 实 9 m 空）。一张贴图管 30 m（= 一个灯距）；
 *  另出一张发光图：中间一圈暖色灯光池（路灯照在路面上）+ 淡淡的车道线 */
export const DECK_TILE = 30
/** 路灯灯头离中线的横向距离 = 发光图里光池中心离中线的距离（灯在光池正上方） */
export const DECK_LAMP = 5.5
/** 高架车道：[离中线的横向偏移 m, 方向]，两侧各 4 条、对向行驶 */
export const DECK_LANES = [[-14.1, 1], [-10.4, 1], [-6.6, 1], [-2.9, 1], [2.9, -1], [6.6, -1], [10.4, -1], [14.1, -1]]
export function deckTexture() {
  const W = 256, H = 1024, k = W / ELEVATED.width, mid = ELEVATED.width / 2, kv = H / DECK_TILE
  const r = rng(5)
  const lines = (g, a) => {
    g.fillStyle = `rgba(217,217,210,${a})`
    for (const x of [1.0, ELEVATED.width - 1.0, mid - 1.0, mid + 1.0]) g.fillRect(x * k - 1.5, 0, 3, H) // 实线：两侧边线、隔离带边线
    for (const o of [4.75, 8.5, 12.25]) for (const x of [mid - o, mid + o]) for (const y0 of [0, 15]) g.fillRect(x * k - 1.5, y0 * kv, 3, 6 * kv)
  }
  const col = canvas(W, H, (g) => {
    g.fillStyle = '#2b2d2f'; g.fillRect(0, 0, W, H)
    for (let i = 0; i < 2800; i++) { const v = 34 + Math.floor(r() * 22); g.fillStyle = `rgb(${v},${v},${v + 2})`; g.fillRect(r() * W, r() * H, 2, 2) }
    g.fillStyle = 'rgba(0,0,0,0.25)'; for (const o of [-8.5, -4.8, 4.8, 8.5]) g.fillRect((mid + o) * k - 6, 0, 12, H) // 轮迹
    lines(g, 1)
  })
  const light = canvas(W / 2, H / 2, (g) => {
    g.fillStyle = '#000'; g.fillRect(0, 0, W / 2, H / 2); g.save(); g.scale(0.5, 0.5)
    for (const s of [-1, 1]) {
      const cx = (mid + s * DECK_LAMP) * k, cy = H / 2, gr = g.createRadialGradient(cx, cy, 0, cx, cy, 15 * kv)
      gr.addColorStop(0, 'rgba(255,196,130,0.55)'); gr.addColorStop(0.5, 'rgba(255,186,120,0.18)'); gr.addColorStop(1, 'rgba(255,180,110,0)')
      g.fillStyle = gr; g.fillRect(0, 0, W, H)
    }
    lines(g, 0.12); g.restore()
  })
  return { map: tex(col, { aniso: 16 }), emissiveMap: tex(light) }
}

function buildElevated(M) {
  const B = new Batch(), { a, b, width, h } = ELEVATED
  const dx = b[0] - a[0], dz = b[1] - a[1], len = Math.hypot(dx, dz), ang = Math.atan2(dx, dz)
  const cx = (a[0] + b[0]) / 2, cz = (a[1] + b[1]) / 2, ux = dx / len, uz = dz / len, nx = uz, nz = -ux
  const at = (t, o, y) => [a[0] + dx * t + nx * o, y, a[1] + dz * t + nz * o]
  B.add(M.deck, box(width, 1.4, len, cx, h, cz, ang))
  // 路面（贴车道线 + 灯光池）
  const dt = deckTexture(), tiles = len / DECK_TILE
  for (const t of [dt.map, dt.emissiveMap]) t.repeat.set(1, tiles)
  // 路面比桥面盒子顶面（h + 0.7）高 8 cm，再加 polygonOffset：俯视那么远也不闪
  const road = new THREE.MeshStandardMaterial({ ...dt, roughness: 0.82, emissive: 0xffffff, emissiveIntensity: 1, polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -1 })
  B.add(road, new THREE.PlaneGeometry(width - 0.6, len).rotateX(-Math.PI / 2).rotateY(ang).translate(cx, h + 0.78, cz))
  // 两侧防撞墙、中央隔离墩
  for (const o of [width / 2, -width / 2]) { const [x, , z] = at(0.5, o, 0); B.add(M.concrete, box(0.5, 1.1, len, x, h + 1.25, z, ang)) }
  B.add(M.concrete, box(0.6, 0.9, len, cx, h + 1.15, cz, ang))
  // 桥墩：圆柱双柱 + 盖梁，约 38 m 一跨
  const spans = Math.round(len / 38)
  for (let i = 0; i <= spans; i++) {
    const t = i / spans
    for (const o of [-width * 0.25, width * 0.25]) { const [x, , z] = at(t, o, 0); B.add(M.concrete, new THREE.CylinderGeometry(1.1, 1.25, h - 1.2, 14).translate(x, (h - 1.2) / 2, z)) }
    const [x, , z] = at(t, 0, 0); B.add(M.concrete, box(width * 0.8, 1.5, 2.6, x, h - 1.4, z, ang))
  }
  // 中央隔离带路灯：一个贴图周期一根（灯下正好是路面上的光池），双臂伸向两侧车道
  const lamps = []
  for (let i = 0; i < Math.floor(tiles); i++) {
    const t = 1 - (i + 0.5) / tiles, [x, , z] = at(t, 0, 0), top = h + 1.6 + 10
    B.add(M.pole, new THREE.CylinderGeometry(0.12, 0.2, 10, 8).translate(x, h + 1.6 + 5, z))
    for (const s of [-1, 1]) {
      B.add(M.pole, box(0.1, 0.1, DECK_LAMP, x + nx * s * DECK_LAMP / 2, top - 0.1, z + nz * s * DECK_LAMP / 2, ang + Math.PI / 2))
      B.add(M.lamp, box(0.4, 0.14, 1.0, x + nx * s * DECK_LAMP, top - 0.2, z + nz * s * DECK_LAMP, ang + Math.PI / 2))
      lamps.push([x + nx * s * DECK_LAMP, top - 0.35, z + nz * s * DECK_LAMP])
    }
  }
  return { B, ang, len, cx, cz, lamps }
}

/** 车流灯：高架和沿街两条路上来回跑的车灯点（白色车头灯 + 红色尾灯），每帧更新 */
function traffic() {
  const r = rng(77), lanes = []
  const { a, b, h } = ELEVATED, dx = b[0] - a[0], dz = b[1] - a[1], len = Math.hypot(dx, dz), ux = dx / len, uz = dz / len, nx = uz, nz = -ux
  for (const [off, dir] of DECK_LANES) lanes.push({ o: [a[0] + nx * off, h + 1.4, a[1] + nz * off], u: [ux, 0, uz], len, dir, n: 12, v: 20 + Math.abs(off) * 0.6 + r() * 6 })
  const st = SITE.street
  for (const [z, dir] of [[st.z0 + 4, 1], [st.z0 + 11, 1], [st.z1 - 11, -1], [st.z1 - 4, -1]]) lanes.push({ o: [-420, 0.7, z], u: [1, 0, 0], len: 840, dir, n: 5, v: 12 + r() * 4 })
  const cars = []
  for (const L of lanes) for (let i = 0; i < L.n; i++) cars.push({ L, t: r() * L.len, v: L.v * (0.85 + r() * 0.3) })
  const N = cars.length, posW = new Float32Array(N * 2 * 3), posR = new Float32Array(N * 2 * 3)
  const mk = (arr, color, size) => {
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(arr, 3))
    const m = new THREE.PointsMaterial({ map: glow(color, 1).map, color: 0xffffff, size, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, sizeAttenuation: true })
    const p = new THREE.Points(g, m); p.frustumCulled = false; return p
  }
  const white = mk(posW, '255,244,220', 2.2), red = mk(posR, '255,40,30', 1.7)
  // 车身：深色小盒子跟着灯走，近看不只是光点
  const bodyG = mergeGeometries([new THREE.BoxGeometry(4.3, 0.7, 1.8).translate(0, -0.2, 0), new THREE.BoxGeometry(2.3, 0.55, 1.55).translate(-0.25, 0.4, 0)].map(clean))
  const body = new THREE.InstancedMesh(bodyG, new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.4, metalness: 0.4 }), N), bm = new THREE.Matrix4(); body.name = 'traffic-cars'; body.frustumCulled = false
  cars.forEach((c, i) => body.setColorAt(i, new THREE.Color([0x8e9296, 0x22262b, 0x5a6067, 0xb9bcbe, 0x5c1c1c, 0x27364d][Math.floor(r() * 6)])))
  const update = (dt) => {
    cars.forEach((c, i) => {
      const L = c.L
      c.t = (c.t + c.v * dt * L.dir + L.len) % L.len
      const x = L.o[0] + L.u[0] * c.t, y = L.o[1], z = L.o[2] + L.u[2] * c.t
      const fx = L.u[0] * L.dir, fz = L.u[2] * L.dir, sx = -fz * 0.75, sz = fx * 0.75
      body.setMatrixAt(i, bm.makeRotationY(Math.atan2(-fz, fx)).setPosition(x, y, z))
      posW.set([x + fx * 2.2 + sx, y, z + fz * 2.2 + sz, x + fx * 2.2 - sx, y, z + fz * 2.2 - sz], i * 6)
      posR.set([x - fx * 2.2 + sx, y + 0.1, z - fz * 2.2 + sz, x - fx * 2.2 - sx, y + 0.1, z - fz * 2.2 - sz], i * 6)
    })
    body.instanceMatrix.needsUpdate = true; white.geometry.attributes.position.needsUpdate = true; red.geometry.attributes.position.needsUpdate = true
  }
  update(0)
  const g = new THREE.Group(); g.add(body, white, red)
  return { group: g, update, lanes }
}

// ---------- 邻厂、远处城市灯 ----------
function buildNeighbors(M) {
  const B = new Batch(), r = rng(55)
  for (const n of NEIGHBORS) {
    const [x0, x1, z0, z1] = n.rect
    B.add(M.nWall, ...walls(n.rect, 0, n.h))
    B.add(n.roof === 'pv' ? M.pv : n.roof === 'blue' ? M.nRoofBlue : n.roof === 'dark' ? M.roofDark : M.nRoof, flat(n.rect, n.h, n.roof === 'pv' ? 20 : 8))
    B.add(M.trim, ...walls([x0 - 0.2, x1 + 0.2, z0 - 0.2, z1 + 0.2], n.h, n.h + 0.5))
    if (r() < 0.8) B.add(winMat(Math.floor(r() * 50) + 500, 0.4), bandFix(band(x0 + 3, z1, Math.min(x1 - 3, x0 + 3 + 12 * Math.floor((x1 - x0 - 6) / 12)), z1, n.h * 0.4, n.h * 0.4 + 1.2), n.h * 0.4, n.h * 0.4 + 1.2))
  }
  return B
}
// ---------- 总装配 ----------
export function buildSite({ hi = true } = {}) {
  const root = new THREE.Group(); root.name = 'site'
  const M = makeMats(), roofs = {}
  const disposables = []
  const ground = buildGround({ hi }); root.add(ground.group); disposables.push(ground.dispose)

  const B = buildBuildings(M, roofs)
  for (const [m, g] of roofs.static || []) B.add(m, g)
  root.add(B.build('buildings'))
  const mainRoof = buildMainRoof(M); root.add(mainRoof.group)
  const signs = buildSigns(M); signs.name = 'signs'; root.add(signs)

  const yb = buildYardBits(M); yb.B.add(M.pv, yb.carportRoof); root.add(yb.B.build('yard'))
  root.add(buildNeighbors(M).build('neighbors', { cast: false }))
  const el = buildElevated(M); root.add(el.B.build('elevated'))
  const ehp = new Float32Array(el.lamps.flat()), ehg = new THREE.BufferGeometry(); ehg.setAttribute('position', new THREE.BufferAttribute(ehp, 3))
  const eh = new THREE.Points(ehg, new THREE.PointsMaterial({ map: glow('255,200,140', 1).map, size: 5, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: 0.85 }))
  eh.name = 'elevated-lamps'; root.add(eh)
  const tr = traffic(); tr.group.name = 'traffic'; root.add(tr.group)
  const city = buildCity(); root.add(city.group); disposables.push(city.dispose)

  // 树
  const tp = treePoints(), tr2 = rng(3)
  const crowns = instanced(crownGeometry(hi ? 260 : 90, hi), leafMaterial(), tp, { colors: () => new THREE.Color().setHSL(0.24 + tr2() * 0.05, 0.3 + tr2() * 0.12, 0.2 + tr2() * 0.08) }); crowns.name = 'trees'
  const trunks = instanced(trunkGeometry(hi), new THREE.MeshStandardMaterial({ color: 0x3a2e25, roughness: 1 }), tp); trunks.name = 'trunks'
  root.add(crowns, trunks)

  // 路灯：灯杆 + 灯头 + 光晕点
  const lamps = lampPoints()
  const poleG = new THREE.CylinderGeometry(0.09, 0.14, 1, 8).translate(0, 0.5, 0), headG = new THREE.BoxGeometry(0.9, 0.14, 0.36).translate(0.45, 0, 0)
  const floodG = new THREE.BoxGeometry(1.2, 0.5, 0.25)
  const poles = lamps.map((p) => ({ x: p.x, z: p.z, sy: p.h, s: 1 }))
  const poleIm = new THREE.InstancedMesh(poleG, M.pole, lamps.length), m4 = new THREE.Matrix4()
  lamps.forEach((p, i) => poleIm.setMatrixAt(i, m4.makeScale(1, p.h, 1).setPosition(p.x, 0, p.z)))
  poleIm.castShadow = true; poleIm.name = 'lamp-poles'; root.add(poleIm)
  const heads = lamps.filter((p) => !p.flood), floods = lamps.filter((p) => p.flood)
  root.add(instanced(headG, M.lamp, heads.map((p) => ({ x: p.x, y: p.h, z: p.z, r: p.street ? (p.z > 120 ? Math.PI / 2 : -Math.PI / 2) : 0 })), { cast: false }))
  for (const p of floods) for (let k = 0; k < 2; k++) { const f = new THREE.Mesh(floodG, M.lampCool); f.position.set(p.x + Math.cos(k * 1.57) * 0.7, p.h, p.z + Math.sin(k * 1.57) * 0.7); f.rotation.y = -k * 1.57; f.rotation.z = 0.5; root.add(f) }
  const hp = new Float32Array(lamps.length * 3)
  lamps.forEach((p, i) => hp.set([p.x, p.flood ? -50 : p.h - 0.15, p.z], i * 3)) // 高杆灯不画大光晕（近景会爆白）
  const hg = new THREE.BufferGeometry(); hg.setAttribute('position', new THREE.BufferAttribute(hp, 3))
  const halos = new THREE.Points(hg, new THREE.PointsMaterial({ map: glow('255,210,150', 1).map, size: 4, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: 0.9 }))
  halos.name = 'halos'; root.add(halos)
  // 篮球场灯光晕（冷白）
  const [cx0, cx1, cz0, cz1] = COURT.rect
  const cp = new Float32Array([cx0, 9, cz0, cx1, 9, cz0, cx0, 9, cz1, cx1, 9, cz1]), cg = new THREE.BufferGeometry(); cg.setAttribute('position', new THREE.BufferAttribute(cp, 3))
  root.add(new THREE.Points(cg, new THREE.PointsMaterial({ map: glow('230,240,255', 1).map, size: 4.5, opacity: 0.8, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending })))
  for (const [x, z] of [[cx0, cz0], [cx1, cz0], [cx0, cz1], [cx1, cz1]]) { const f = new THREE.Mesh(floodG, M.lampCool); f.position.set(x, 9, z); f.lookAt((cx0 + cx1) / 2, 0, (cz0 + cz1) / 2); root.add(f) }
  // 墙面投光（主厂房正面、培训中心）
  const wash = wallWash(), washM = new THREE.MeshBasicMaterial({ map: wash.map, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: 0.55 })
  const main = BUILDINGS.find((b) => b.kind === 'plant')
  for (let x = main.rect[0] + 7; x < main.rect[1]; x += 23) { const w = new THREE.Mesh(new THREE.PlaneGeometry(9, 11), washM); w.position.set(x + 11.5, 5.5, main.rect[3] + 0.15); root.add(w) }
  const tc = BUILDINGS.find((b) => b.id === 'train')
  for (const x of [tc.rect[0] + 6, tc.rect[1] - 6]) { const w = new THREE.Mesh(new THREE.PlaneGeometry(10, tc.h - 1), washM); w.position.set(x, (tc.h - 1) / 2, tc.rect[3] + 0.15); root.add(w) }

  // 停车场的车（夜里中班还在，停了大半）
  const cg2 = carGeo(), cr = rng(12), cars = []
  for (const p of parkingSlots()) if (cr() < 0.74) cars.push({ x: p.x, z: p.z + (cr() - 0.5) * 0.3, r: p.r + (cr() < 0.5 ? Math.PI : 0) + (cr() - 0.5) * 0.06 })
  const carCols = [0xe8e8e8, 0xd9dadb, 0x1a1b1d, 0x6d7276, 0x9aa0a6, 0x2b3d5a, 0x7a1b1b, 0xb0b4b8]
  const carM = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.35, metalness: 0.5 })
  const carIm = instanced(cg2.body, carM, cars, { colors: () => carCols[Math.floor(cr() * carCols.length)] }); carIm.name = 'cars'; root.add(carIm)
  root.add(instanced(cg2.wheels, new THREE.MeshStandardMaterial({ color: 0x111111, roughness: 0.9 }), cars, { cast: false }))
  root.add(instanced(cg2.glass, new THREE.MeshStandardMaterial({ color: 0x15191d, roughness: 0.1, metalness: 0.8 }), cars, { cast: false }))

  // 成品堆场：成排整机
  const byKind = {}
  const yr = rng(61)
  for (const row of YARD.rows) for (let i = 0; i < row.n; i++) { if (yr() < 0.06) continue; (byKind[row.kind] ||= []).push({ x: row.x0 + i * row.gap + (yr() - 0.5) * 0.15, z: row.z + (yr() - 0.5) * 0.3, rot: -Math.PI / 2 + (yr() - 0.5) * 0.06 }) } // 停得不完全齐，偶尔空一个位
  for (const [kind, list] of Object.entries(byKind)) { const g = machineRows(kind, list); g.name = 'yard-' + kind; root.add(g) }

  return {
    root, mainRoof, traffic: tr,
    dispose() {
      disposables.forEach((f) => f())
      // 场景里用到的全部材质和贴图（含屋面各区的材质副本、标识、车辆、灯光精灵）都放掉；缓存里的贴图再放一次无害
      const mats = new Set(Object.values(M))
      root.traverse((o) => { if (o.isMesh || o.isPoints || o.isSprite) { o.geometry?.dispose(); for (const m of [o.material].flat()) if (m) mats.add(m) } })
      for (const m of mats) { for (const k of ['map', 'emissiveMap', 'normalMap', 'bumpMap', 'alphaMap']) m[k]?.dispose(); m.dispose() }
      for (const m of winMats.values()) m.dispose()
      winMats.clear()
    },
  }
}
