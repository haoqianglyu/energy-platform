// 地面：把整座厂区的平面（路、停车位、篮球场、堆场、车间地坪、绿地、街道）画在一张大贴图上，一次绘制。
// 另画一张「灯光图」当自发光贴图：路灯光池、门口溢光、车间高棚灯光池（静态灯光预先画进去，不放几百盏真灯）。
import * as THREE from 'three'
import { canvas, tex, rng, groundDetail } from './textures.js'
import { SITE, BUILDINGS, ROADS, COURT, PARKING, YARD, GATES, edgeX, THROUGH, frontDoors } from './layout/yanmar.js'

export const GROUND = { x0: -300, x1: 260, z0: -115, z1: 150 }

/** 路灯位置（地面光池和灯杆共用） */
export function lampPoints() {
  const pts = [], r = rng(21)
  // 厂内道路：灯杆立在路边，不进路面。主路每 28 m 一盏
  for (let x = -160; x <= 204; x += 28) pts.push({ x, z: 82.5, h: 9 })
  for (let x = -150; x <= 236; x += 30) pts.push({ x, z: -98.7, h: 9 })
  for (let z = -78; z <= 66; z += 28) { pts.push({ x: -167, z, h: 9 }); pts.push({ x: 154.5, z, h: 9 }) }
  // 停车场
  for (const z of [-55, -36, -17, 2]) for (const x of [-182.6, -216.4]) pts.push({ x, z: z + 2.7, h: 8 }) // 背靠背两排中间
  // 成品堆场：高杆灯
  for (const [x, z] of [[183, -6], [238, -6], [183, 64], [238, 64], [210, 30]]) pts.push({ x, z, h: 14, flood: true })
  // 沿街路灯（街两侧；正对门口的挪到门的左边（右边是厂名牌），正对培训中心大字的挪到楼的左边）
  const tr = BUILDINGS.find((b) => b.id === 'train').rect
  for (let x = -282; x <= 250; x += 32) { const lx = x + r() * 2, gt = GATES.find((g) => Math.abs(g.x - lx) < g.w / 2 + 2), front = lx > tr[0] - 1 && lx < tr[1]; pts.push({ x: gt ? gt.x - gt.w / 2 - 2.5 : front ? tr[0] - 1 : lx, z: 104, h: 10, street: true }); pts.push({ x: x + 16, z: 138, h: 10, street: true }) }
  return pts
}

/** 门口、窗下溢光（暖色矩形光斑）：[x, z, 宽, 深, 强度] */
function spills() {
  const out = []
  const main = BUILDINGS.find((b) => b.id === 'main')
  const z1 = main.rect[3]
  for (const d of frontDoors(main)) if (d.open) out.push([d.x, z1 + 4, 9, 8, 0.9]) // 主厂房正面开着的大门
  for (const z of [THROUGH.rect[2], THROUGH.rect[3]]) out.push([(THROUGH.rect[0] + THROUGH.rect[1]) / 2, z, 14, 10, 0.6]) // 厂内通道两头透出来的光
  for (const g of GATES) out.push([g.x, 101, g.w + 6, 8, 0.9])
  return out
}

export function buildGround({ hi = true } = {}) {
  const G = GROUND, W = hi ? 4096 : 2048, H = Math.round(W * (G.z1 - G.z0) / (G.x1 - G.x0)), k = W / (G.x1 - G.x0)
  const X = (x) => (x - G.x0) * k, Z = (z) => (z - G.z0) * k
  const R = (g, [a, b, c, d]) => g.fillRect(X(a), Z(c), (b - a) * k, (d - c) * k)
  const P = (g, poly) => { g.beginPath(); poly.forEach(([x, z], i) => (i ? g.lineTo(X(x), Z(z)) : g.moveTo(X(x), Z(z)))); g.closePath() }
  const r = rng(9)

  const col = canvas(W, H, (g) => {
    // 厂外：草地和土
    g.fillStyle = '#26301f'; g.fillRect(0, 0, W, H)
    for (let i = 0; i < 9000; i++) { g.fillStyle = `rgba(${20 + r() * 30},${30 + r() * 30},${18 + r() * 14},0.35)`; g.fillRect(r() * W, r() * H, 2 + r() * 8, 2 + r() * 8) }
    // 街道和人行道
    const st = SITE.street
    g.fillStyle = '#6b6c6a'; R(g, [G.x0, G.x1, 100.5, st.z0]); R(g, [G.x0, G.x1, st.z1, st.z1 + 6])
    g.fillStyle = '#2f3134'; R(g, [G.x0, G.x1, st.z0, st.z1])
    g.fillStyle = '#d8d8d2'
    for (const zz of [st.z0 + 0.6, st.z1 - 0.8]) R(g, [G.x0, G.x1, zz, zz + 0.18])
    for (let x = G.x0; x < G.x1; x += 9) for (const zz of [st.z0 + 7.5, st.z1 - 7.5]) R(g, [x, x + 4.5, zz, zz + 0.16])
    g.fillStyle = '#c9a530'; const mid = (st.z0 + st.z1) / 2; R(g, [G.x0, G.x1, mid - 0.3, mid - 0.15]); R(g, [G.x0, G.x1, mid + 0.15, mid + 0.3])
    g.fillStyle = '#d8d8d2'; for (const gt of GATES) for (let i = 0; i < 7; i++) R(g, [gt.x - 6 + i * 1.8, gt.x - 5.1 + i * 1.8, st.z0 + 1, st.z1 - 1]) // 门口斑马线
    // 围墙内：混凝土地坪 + 伸缩缝
    const [bx0, bx1, bz0, bz1] = SITE.bounds
    g.save(); P(g, SITE.poly); g.clip() // 左边是斜的，只画围墙里面
    g.fillStyle = '#7f817e'; R(g, [bx0, bx1, bz0, bz1])
    g.strokeStyle = 'rgba(40,40,40,0.25)'; g.lineWidth = 1
    for (let x = bx0; x < bx1; x += 6) { g.beginPath(); g.moveTo(X(x), Z(bz0)); g.lineTo(X(x), Z(bz1)); g.stroke() }
    for (let z = bz0; z < bz1; z += 6) { g.beginPath(); g.moveTo(X(bx0), Z(z)); g.lineTo(X(bx1), Z(z)); g.stroke() }
    for (let i = 0; i < 2500; i++) { g.fillStyle = `rgba(${r() < 0.5 ? '30,30,28' : '200,200,190'},${r() * 0.05})`; const s = 4 + r() * 40; g.fillRect(X(bx0 + r() * (bx1 - bx0)), Z(bz0 + r() * (bz1 - bz0)), s, s * (0.3 + r())) }
    // 沿街绿化带（围墙内侧）
    g.fillStyle = '#2b3a24'; R(g, [bx0, bx1, 96.5, 100])
    R(g, [-241, -174, 63, 72]); P(g, [[edgeX(62), 62], [-247, 62], [-247, 97], [edgeX(97), 97]]); g.fill() // 综合楼后面一条、左边一块
    g.restore()
    // 围墙外到高架之间：绿化带
    g.fillStyle = '#22301c'; P(g, [[edgeX(-112), -112], [edgeX(-112) - 18, -112], [edgeX(100) - 18, 100], [edgeX(100), 100]]); g.fill()
    // 道路
    g.fillStyle = '#3b3e41'
    for (const rd of ROADS) R(g, rd)
    g.fillStyle = 'rgba(230,230,220,0.8)'
    for (const [a, b, c, d] of ROADS) {
      if (b - a > d - c) { const zm = (c + d) / 2; for (let x = a + 2; x < b - 2; x += 8) R(g, [x, x + 4, zm - 0.08, zm + 0.08]) } else { const xm = (a + b) / 2; for (let z = c + 2; z < d - 2; z += 8) R(g, [xm - 0.08, xm + 0.08, z, z + 4]) }
    }
    // 停车场：沥青 + 车位线
    g.fillStyle = '#35383b'; P(g, PARKING.poly); g.fill()
    g.fillStyle = '#2b3a24'; R(g, PARKING.island)
    g.fillStyle = 'rgba(235,235,225,0.85)'
    for (const { x, z, r: a, w, l } of parkingSlots()) { // 每个车位画两侧边线（相邻的重在一起）
      g.save(); g.translate(X(x), Z(z)); g.rotate(-a)
      for (const s of [-1, 1]) g.fillRect(-l / 2 * k, (s * w / 2 - 0.07) * k, l * k, 0.14 * k)
      g.restore()
    }
    // 篮球场
    const [cx0, cx1, cz0, cz1] = COURT.rect
    g.fillStyle = '#6b3a2e'; R(g, [cx0, cx1, cz0, cz1])
    const ccx = (cx0 + cx1) / 2, ccz = (cz0 + cz1) / 2
    g.fillStyle = '#2f5d73'; R(g, [ccx - 14, ccx + 14, ccz - 7.5, ccz + 7.5])
    g.strokeStyle = '#eef'; g.lineWidth = Math.max(1, 0.06 * k)
    g.strokeRect(X(ccx - 14), Z(ccz - 7.5), 28 * k, 15 * k)
    g.beginPath(); g.moveTo(X(ccx), Z(ccz - 7.5)); g.lineTo(X(ccx), Z(ccz + 7.5)); g.stroke()
    g.beginPath(); g.arc(X(ccx), Z(ccz), 1.8 * k, 0, Math.PI * 2); g.stroke()
    for (const s of [-1, 1]) {
      const bx = ccx + s * 14
      g.fillStyle = '#7a3f30'; g.fillRect(X(Math.min(bx, bx - s * 5.8)), Z(ccz - 2.45), 5.8 * k, 4.9 * k)
      g.strokeRect(X(Math.min(bx, bx - s * 5.8)), Z(ccz - 2.45), 5.8 * k, 4.9 * k)
      g.beginPath(); g.arc(X(bx - s * 5.8), Z(ccz), 1.8 * k, 0, Math.PI * 2); g.stroke()
      g.beginPath(); g.arc(X(bx - s * 1.575), Z(ccz), 6.75 * k, s > 0 ? Math.PI * 0.5 : -Math.PI * 0.5, s > 0 ? Math.PI * 1.5 : Math.PI * 0.5); g.stroke()
    }
    // 成品堆场：每行黄色停放线
    const [yx0, yx1, yz0, yz1] = YARD.rect
    g.fillStyle = '#868884'; R(g, [yx0, yx1, yz0, yz1])
    g.fillStyle = 'rgba(214,170,40,0.9)'
    for (const row of YARD.rows) { R(g, [yx0 + 2, yx1 - 1, row.z - 3.4, row.z - 3.25]); for (let i = 0; i <= row.n; i++) R(g, [row.x0 - row.gap / 2 + i * row.gap - 0.06, row.x0 - row.gap / 2 + i * row.gap + 0.06, row.z - 3.4, row.z - 2.6]) }
    // 主厂房地坪（揭顶时看得到）：环氧地坪 + 黄色通道线 + 区名
    const main = BUILDINGS.find((b) => b.id === 'main'), [mx0, mx1, mz0, mz1] = main.rect
    g.fillStyle = '#5c6669'; R(g, [mx0, mx1, mz0, mz1])
    for (let i = 0; i < 1600; i++) { g.fillStyle = `rgba(${r() < 0.5 ? '60,70,70' : '230,235,235'},${r() * 0.05})`; const s = 3 + r() * 30; g.fillRect(X(mx0 + r() * (mx1 - mx0)), Z(mz0 + r() * (mz1 - mz0)), s, s) }
    g.fillStyle = '#d9ad22'
    const shops = main.zones.filter((zn) => !zn.open)
    for (const { x: [a, b] } of shops) for (const zz of [-68, -31, 4, 39]) R(g, [a + 1, b - 1, zz - 0.06, zz + 0.06]), R(g, [a + 1, b - 1, zz + 3.9, zz + 4.02]) // 主通道两侧黄线
    g.fillStyle = 'rgba(60,140,110,0.35)'
    for (const { x: [a, b] } of shops) for (const zz of [-64, -27, 8, 43]) R(g, [a + 1, b - 1, zz - 3.9, zz - 0.1]) // 绿色作业区底色（浅）
    // 厂内通道：沥青路面一直通到前后两条路，中间虚线、两侧边线
    const [tx0, tx1, tz0, tz1] = THROUGH.rect
    g.fillStyle = '#3b3e41'; R(g, THROUGH.rect)
    g.fillStyle = 'rgba(230,230,220,0.8)'; for (let z = tz0 + 2; z < tz1 - 2; z += 8) R(g, [(tx0 + tx1) / 2 - 0.08, (tx0 + tx1) / 2 + 0.08, z, z + 4])
    g.fillStyle = '#d9ad22'; for (const x of [tx0 + 1.6, tx1 - 1.6]) R(g, [x - 0.06, x + 0.06, mz0, mz1])
    g.fillStyle = '#7d7f7c'; R(g, [main.zones.at(-1).x[0] + 0.5, mx1, mz0, mz1]) // 装车雨棚：水泥地
    g.fillStyle = 'rgba(255,255,255,0.38)'; g.textAlign = 'center'; g.textBaseline = 'middle'
    for (const zn of shops) { g.font = `700 ${Math.min(7, (zn.x[1] - zn.x[0]) * 0.8 / zn.name.length) * k}px "PingFang SC",sans-serif`; g.save(); g.translate(X((zn.x[0] + zn.x[1]) / 2), Z(mz1 - (zn.id === 'paint' ? 22 : 13))); g.fillText(zn.name, 0, 0); g.restore() }
    // 其他建筑底面
    g.fillStyle = '#5c5f60'
    for (const b of BUILDINGS) if (b.id !== 'main') R(g, b.rect)
  })

  // 灯光图（自发光）
  const LW = hi ? 2048 : 1024, LH = Math.round(LW * H / W), lk = LW / (G.x1 - G.x0)
  const LX = (x) => (x - G.x0) * lk, LZ = (z) => (z - G.z0) * lk
  const pool = (g, x, z, rad, a, c = '255,200,140') => { const gr = g.createRadialGradient(LX(x), LZ(z), 0, LX(x), LZ(z), rad * lk); gr.addColorStop(0, `rgba(${c},${a})`); gr.addColorStop(0.45, `rgba(${c},${a * 0.38})`); gr.addColorStop(1, `rgba(${c},0)`); g.fillStyle = gr; g.fillRect(LX(x - rad), LZ(z - rad), rad * 2 * lk, rad * 2 * lk) }
  const light = canvas(LW, LH, (g) => {
    g.fillStyle = '#000'; g.fillRect(0, 0, LW, LH)
    g.globalCompositeOperation = 'lighter'
    for (const p of lampPoints()) pool(g, p.x + (p.street ? 0 : 0), p.z + (p.street ? (p.z > 120 ? -4 : 4) : 0), p.flood ? 30 : p.h * 1.5, p.flood ? 0.75 : 0.55, p.flood ? '235,240,255' : '255,196,130')
    for (const [x, z, w, d, a] of spills()) pool(g, x, z, Math.max(w, d), a, '255,226,180')
    const [cx0, cx1, cz0, cz1] = COURT.rect
    for (const s of [-0.3, 0.3]) pool(g, (cx0 + cx1) / 2 + s * 28, (cz0 + cz1) / 2, 18, 0.75, '230,238,255')
    // 车间高棚灯：主厂房地坪上均匀的光池
    const main = BUILDINGS.find((b) => b.id === 'main'), [mx0, mx1, mz0, mz1] = main.rect
    for (let x = mx0 + 5; x < mx1; x += 9) for (let z = mz0 + 5; z < mz1; z += 9) pool(g, x, z, 7, 0.09, '255,246,230')
  })
  const map = tex(col, { repeat: false, aniso: 16 }), emissiveMap = tex(light, { repeat: false })
  const det = groundDetail()
  const geo = new THREE.PlaneGeometry(G.x1 - G.x0, G.z1 - G.z0)
  geo.rotateX(-Math.PI / 2); geo.translate((G.x0 + G.x1) / 2, 0, (G.z0 + G.z1) / 2)
  // 第二套 UV：按米平铺细节
  const pos = geo.attributes.position, uv1 = new Float32Array(pos.count * 2)
  for (let i = 0; i < pos.count; i++) { uv1[i * 2] = pos.getX(i) / 3; uv1[i * 2 + 1] = pos.getZ(i) / 3 }
  geo.setAttribute('uv1', new THREE.BufferAttribute(uv1, 2))
  const mat = new THREE.MeshStandardMaterial({ map, emissiveMap, emissive: 0xffffff, emissiveIntensity: 0.9, roughness: 0.92, metalness: 0, bumpMap: det.bump, bumpScale: 0.6 })
  const mesh = new THREE.Mesh(geo, mat)
  mesh.receiveShadow = true; mesh.name = 'ground'
  // 厂外大地（很大，淡入雾里）
  const far = new THREE.Mesh(new THREE.PlaneGeometry(6000, 6000).rotateX(-Math.PI / 2), new THREE.MeshStandardMaterial({ color: 0x1d211b, roughness: 1 }))
  far.position.y = -0.2; far.receiveShadow = true
  const g = new THREE.Group(); g.add(mesh, far); g.name = 'ground'
  return { group: g, dispose: () => { geo.dispose(); mat.dispose(); map.dispose(); emissiveMap.dispose(); far.geometry.dispose(); far.material.dispose() } }
}

/** 停车场全部车位：{ x, z 中心, r 车头方向（绕 y 转，0 = 沿 x）, w 宽, l 长 }。左端按斜边收，不出停车场 */
export function parkingSlots() {
  const { rows, right, lane, carport: [cx0, cx1, cz0, cz1], edge: e } = PARKING, out = []
  for (const { z, along } of rows) {
    const [p, w, l] = along ? [6, 2.4, 5.6] : [2.6, 2.6, 5.2]
    for (let x = right - p / 2; x - p / 2 >= edgeX(z - (along ? w : l) / 2) + lane; x -= p) out.push({ x, z, r: along ? 0 : Math.PI / 2, w, l })
  }
  for (const z of [cz0 + 7, cz1 - 7]) for (let x = cx0 + 3.3; x < cx1 - 2; x += 2.6) out.push({ x, z, r: Math.PI / 2, w: 2.6, l: 5.2 }) // 光伏车棚下面
  // 靠墙一列：沿斜边排，车头朝里偏上
  const t = Math.atan2(edgeX(1) - edgeX(0), 1), c = Math.cos(t), s = Math.sin(t)
  for (let z = e.z0; z <= e.z1; z += e.step * c) out.push({ x: edgeX(z) + e.off * c, z: z - e.off * s, r: t + e.turn, w: 2.4, l: 4.8 })
  return out
}
