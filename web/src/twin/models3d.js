// 空压站半写实低模（Three.js）。孪生展示模式和以后的登录页共用这一套（fable-review-impl-v1 第 6 条）。
//
// 风格：哑光单色金属漆 + 少量品牌色条 + 细描边，倒角低模，接触阴影；状态只用机身灯带 + 细地环表达。
// - 螺杆空压机：封闭钣金柜（正面门缝 + 控制屏、两侧散热格栅、顶部排风口，没有顶部大风扇）
// - 立式储气罐：支腿、安全阀、压力表、排污阀、进出口法兰
// - 冷干机：前面百叶、侧面冷凝器格栅、控制面板；过滤器：头座 + 滤筒 + 排水阀
// - 管道架空（PIPE_Y），带支架、法兰、球阀；用气车间是半透明厂房轮廓
//
// 资源所有权（codex-review-v1 第 8 条）：所有 geometry / material / texture 都经 kit 创建并登记，
// kit.dispose() 一次全部释放；布局重建 = 丢掉旧 kit 建新 kit。调用方不要自己 new 了再挂到场景里。
import * as THREE from 'three'
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js'

export const PIPE_Y = 1.1
export const DEF_SIZE = {
  compressor: [1.5, 1.0, 1.5], pump: [1.0, 0.6, 0.8], tank: [1.1, 1.1, 2.5], filter: [0.35, 0.35, 1.0], dryer: [1.2, 0.8, 1.2],
  header: [1.6, 0.3, 1.2], workshop: [0.4, 3.0, 2.2], controller: [0.8, 0.5, 1.9], sensor: [0.3, 0.2, 0.3],
}

const PALETTE = {
  dark: { body: 0xb9c0c7, trim: 0x2b3137, brand: 0x2f5f73, dark: 0x262b30, steel: 0x9aa3ab, pipe: 0x8d969e, screen: 0x15303a,
    edge: 0x0d1013, edgeOpacity: 0.55, floor: 0x12171c, grid: 0x2a323a, zone: 0x3a444e, wall: 0x9fb3c4, sel: 0xffffff, text: '#c9d0d6' },
  light: { body: 0xd3d8dc, trim: 0x3a4148, brand: 0x2f5f73, dark: 0x3a4046, steel: 0xa9b1b8, pipe: 0x98a1a9, screen: 0x1d3a46,
    edge: 0x50585f, edgeOpacity: 0.45, floor: 0xe9ecee, grid: 0xcfd5da, zone: 0xb3bcc4, wall: 0x7d93a6, sel: 0x0b0b0b, text: '#3a4148' },
}

function canvasTex(w, h, draw) {
  const cv = document.createElement('canvas')
  cv.width = w; cv.height = h
  draw(cv.getContext('2d'), w, h)
  const t = new THREE.CanvasTexture(cv)
  t.colorSpace = THREE.SRGBColorSpace
  t.anisotropy = 4
  return t
}

/**
 * 建一套模型工具。opts.dark：深 / 浅色调色板。opts.flowColor：管道气流箭头色（气量青）。
 * 返回 kit：mat（共享材质）、各设备构建函数、dispose()。
 */
export function createKit({ dark = true, flowColor = '#1a9e93', palette = null, flowStyle = 'chevron' } = {}) {
  const P = { ...(dark ? PALETTE.dark : PALETTE.light), ...palette } // palette：调用方覆盖个别颜色（登录页把品牌色条 / 屏幕改成中性灰）
  const geos = new Set(), mats = new Set(), texs = new Set()
  const G = (g) => (geos.add(g), g)
  const M = (m) => (mats.add(m), m)
  const T = (t) => (texs.add(t), t)
  const cache = new Map()
  const geo = (key, make) => { if (!cache.has(key)) cache.set(key, G(make())); return cache.get(key) }
  const edgeCache = new Map()

  const std = (o) => M(new THREE.MeshStandardMaterial({ roughness: 0.78, metalness: 0.08, ...o }))
  const tex = {
    grille: T(canvasTex(64, 64, (g, w, h) => { g.fillStyle = P.grilleBg || '#3d444b'; g.fillRect(0, 0, w, h); g.fillStyle = P.grilleSlot || '#16191c'; for (let y = 4; y < h; y += 8) g.fillRect(3, y, w - 6, 4) })),
    louver: T(canvasTex(64, 64, (g, w, h) => { g.fillStyle = P.louverBg || '#c7cdd2'; g.fillRect(0, 0, w, h); g.fillStyle = P.louverSlot || '#7f878e'; for (let x = 5; x < w; x += 8) g.fillRect(x, 4, 3, h - 8) })),
    shadow: T(canvasTex(128, 128, (g, w, h) => {
      const r = g.createRadialGradient(w / 2, h / 2, 4, w / 2, h / 2, w / 2)
      r.addColorStop(0, 'rgba(0,0,0,0.75)'); r.addColorStop(0.55, 'rgba(0,0,0,0.35)'); r.addColorStop(1, 'rgba(0,0,0,0)')
      g.fillStyle = r; g.fillRect(0, 0, w, h)
    })),
    gauge: T(canvasTex(128, 128, (g, w) => {
      g.fillStyle = '#f2f3f4'; g.beginPath(); g.arc(w / 2, w / 2, w / 2 - 4, 0, Math.PI * 2); g.fill()
      g.strokeStyle = '#2a2f34'; g.lineWidth = 6; g.stroke()
      g.lineWidth = 3
      for (let i = 0; i <= 10; i++) { const a = Math.PI * (0.75 + i * 0.15); g.beginPath(); g.moveTo(w / 2 + Math.cos(a) * 44, w / 2 + Math.sin(a) * 44); g.lineTo(w / 2 + Math.cos(a) * 54, w / 2 + Math.sin(a) * 54); g.stroke() }
      g.strokeStyle = '#c23b3b'; g.lineWidth = 4; g.beginPath(); g.moveTo(w / 2, w / 2); g.lineTo(w / 2 + 38, w / 2 - 22); g.stroke()
    })),
    flow: T(flowStyle === 'streak' ? streakTex(false) : canvasTex(64, 64, (g, w, h) => {
      g.fillStyle = '#8d969e'; g.fillRect(0, 0, w, h)
      g.strokeStyle = flowColor; g.lineWidth = 9; g.lineCap = 'round'
      g.beginPath(); g.moveTo(8, 18); g.lineTo(w / 2, 44); g.lineTo(w - 8, 18); g.stroke()
    })),
  }
  // 'streak'：一段渐亮的流光（尾在上游、亮头在下游；画布顶 = 管段下游端），另配一张只有流光的自发光贴图，
  // 保证流光在暗面也看得清（只是颜色本身，不做泛光）。周期 = 3 × 0.35 m。
  function streakTex(glow) {
    const pipeHex = '#' + new THREE.Color(P.pipe).getHexString()
    return canvasTex(8, 256, (g, w, h) => {
      g.fillStyle = glow ? '#000' : pipeHex; g.fillRect(0, 0, w, h)
      const head = h * 0.12, tail = h * 0.62
      const gr = g.createLinearGradient(0, tail, 0, head)
      gr.addColorStop(0, glow ? 'rgba(0,0,0,0)' : pipeHex)
      gr.addColorStop(0.75, flowColor); gr.addColorStop(1, glow ? '#fff' : flowColor)
      g.fillStyle = gr; g.fillRect(0, head, w, tail - head)
    })
  }
  if (flowStyle === 'streak') {
    tex.flowGlow = T(streakTex(true))
    for (const t of [tex.flow, tex.flowGlow]) { t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(1, 1 / 3) }
  }
  tex.grille.wrapS = tex.grille.wrapT = THREE.RepeatWrapping
  tex.louver.wrapS = tex.louver.wrapT = THREE.RepeatWrapping
  tex.flow.wrapS = tex.flow.wrapT = THREE.RepeatWrapping

  const mat = {
    body: std({ color: P.body, metalness: 0.12, roughness: 0.72 }),
    trim: std({ color: P.trim, roughness: 0.6 }),
    brand: std({ color: P.brand, roughness: 0.6 }),
    dark: std({ color: P.dark, roughness: 0.7 }),
    steel: std({ color: P.steel, metalness: 0.45, roughness: 0.42 }),
    pipe: std({ color: P.pipe, metalness: 0.45, roughness: 0.4 }),
    pipeFlow: flowStyle === 'streak'
      ? std({ map: tex.flow, emissive: new THREE.Color(flowColor), emissiveMap: tex.flowGlow, emissiveIntensity: 0.55, metalness: 0.15, roughness: 0.55 })
      : std({ map: tex.flow, metalness: 0.3, roughness: 0.45 }),
    grille: std({ map: tex.grille, roughness: 0.85 }),
    louver: std({ map: tex.louver, roughness: 0.8 }),
    screen: M(new THREE.MeshStandardMaterial({ color: P.screen, emissive: 0x0f2a33, roughness: 0.3, metalness: 0 })),
    gauge: M(new THREE.MeshStandardMaterial({ map: tex.gauge, roughness: 0.4 })),
    shadow: M(new THREE.MeshBasicMaterial({ map: tex.shadow, transparent: true, depthWrite: false, opacity: dark ? 0.75 : 0.45 })),
    floor: std({ color: P.floor, roughness: 0.95, metalness: 0 }),
    grid: M(new THREE.LineBasicMaterial({ color: P.grid, transparent: true, opacity: 0.6 })),
    zone: M(new THREE.LineBasicMaterial({ color: P.zone, transparent: true, opacity: 0.9 })),
    wall: M(new THREE.MeshStandardMaterial({ color: P.wall, transparent: true, opacity: 0.07, depthWrite: false, side: THREE.DoubleSide, roughness: 1 })),
    wallEdge: M(new THREE.LineBasicMaterial({ color: P.wall, transparent: true, opacity: 0.55 })),
    edge: M(new THREE.LineBasicMaterial({ color: P.edge, transparent: true, opacity: P.edgeOpacity })),
    selEdge: M(new THREE.LineBasicMaterial({ color: P.sel, transparent: true, opacity: 0.95 })),
  }

  // ---- 几何（共享） ----
  const box = geo('box', () => new THREE.BoxGeometry(1, 1, 1))
  const cyl = geo('cyl', () => new THREE.CylinderGeometry(0.5, 0.5, 1, 24))
  const rbox = (l, h, w, r = 0.035) => geo(`rb:${l}:${h}:${w}:${r}`, () => new RoundedBoxGeometry(l, h, w, 2, r))
  const plane = geo('plane', () => new THREE.PlaneGeometry(1, 1))

  function mesh(g, m, { x = 0, y = 0, z = 0, sx = 1, sy = 1, sz = 1, rx = 0, ry = 0, rz = 0, shadow = true, outline = false } = {}) {
    const o = new THREE.Mesh(g, m)
    o.position.set(x, y, z); o.scale.set(sx, sy, sz); o.rotation.set(rx, ry, rz)
    o.castShadow = shadow; o.receiveShadow = true
    if (outline) o.userData.outline = true
    return o
  }
  /** 细描边：只给主体（userData.outline）加，倒角圆角按 35° 阈值取边 */
  function outlineOf(o) {
    const key = o.geometry.uuid
    if (!edgeCache.has(key)) edgeCache.set(key, G(new THREE.EdgesGeometry(o.geometry, 35)))
    const l = new THREE.LineSegments(edgeCache.get(key), mat.edge)
    l.position.copy(o.position); l.scale.copy(o.scale); l.rotation.copy(o.rotation)
    l.userData.isOutline = true
    return l
  }
  function finish(group) {
    const outlines = []
    for (const o of [...group.children]) if (o.userData.outline) { const l = outlineOf(o); group.add(l); outlines.push(l) }
    return outlines
  }
  function contactShadow(w, d, y = 0.004) {
    return mesh(plane, mat.shadow, { y, sx: w, sy: d, rx: -Math.PI / 2, shadow: false })
  }
  /** 状态灯带材质：每台一份（颜色随状态变），也登记在 kit 里 */
  const lampMat = () => M(new THREE.MeshStandardMaterial({ color: 0x6b747c, emissive: 0x6b747c, emissiveIntensity: 0.9, roughness: 0.4 }))
  const ringMat = () => M(new THREE.MeshBasicMaterial({ color: 0x6b747c, transparent: true, opacity: 0.85, side: THREE.DoubleSide, depthWrite: false }))
  function statusRing(r, width = 0.035) {
    const g = geo(`ring:${r.toFixed(2)}:${width}`, () => new THREE.RingGeometry(r, r + width, 64))
    const m = new THREE.Mesh(g, ringMat())
    m.rotation.x = -Math.PI / 2; m.position.y = 0.008
    return m
  }
  function flange(r, len = 0.03, at = {}) { return mesh(cyl, mat.steel, { sx: r * 2, sy: len, sz: r * 2, ...at }) }

  // ---------------- 设备 ----------------
  /** 螺杆空压机：封闭钣金柜。返回 { group, strip（灯带材质）, ring, outlines } */
  function compressor([l, w, h] = DEF_SIZE.compressor) {
    const gr = new THREE.Group()
    const H = h - 0.1
    gr.add(mesh(rbox(l + 0.08, 0.1, w + 0.08, 0.015), mat.dark, { y: 0.05 }))
    gr.add(mesh(rbox(l, H, w), mat.body, { y: 0.1 + H / 2, outline: true }))
    gr.add(mesh(box, mat.brand, { y: 0.1 + 0.2, sx: l + 0.012, sy: 0.07, sz: w + 0.012, shadow: false }))
    const strip = lampMat()
    gr.add(mesh(box, strip, { y: 0.1 + H - 0.1, sx: l + 0.014, sy: 0.028, sz: w + 0.014, shadow: false }))
    // 正面（+z）：门缝 + 进风格栅 + 控制面板
    const fz = w / 2 + 0.003
    for (const x of [-l * 0.06, l * 0.16]) gr.add(mesh(box, mat.trim, { x, y: 0.1 + H * 0.5, z: fz, sx: 0.008, sy: H * 0.78, sz: 0.004, shadow: false }))
    gr.add(mesh(box, mat.grille, { x: -l * 0.28, y: 0.1 + H * 0.36, z: fz, sx: l * 0.36, sy: H * 0.34, sz: 0.004, shadow: false }))
    gr.add(mesh(rbox(l * 0.22, H * 0.26, 0.03, 0.008), mat.trim, { x: l * 0.33, y: 0.1 + H * 0.64, z: w / 2 + 0.012 }))
    gr.add(mesh(box, mat.screen, { x: l * 0.33, y: 0.1 + H * 0.68, z: w / 2 + 0.029, sx: l * 0.15, sy: H * 0.09, sz: 0.004, shadow: false }))
    for (const dx of [-0.05, 0.0, 0.05]) gr.add(mesh(cyl, mat.steel, { x: l * 0.33 + dx, y: 0.1 + H * 0.56, z: w / 2 + 0.03, sx: 0.025, sy: 0.012, sz: 0.025, rx: Math.PI / 2, shadow: false }))
    // 两侧散热格栅
    for (const s of [-1, 1]) gr.add(mesh(box, mat.grille, { x: s * (l / 2 + 0.003), y: 0.1 + H * 0.5, sx: 0.004, sy: H * 0.46, sz: w * 0.66, shadow: false }))
    // 顶部排风口（低矮的罩 + 格栅，不是大风扇）
    gr.add(mesh(rbox(l * 0.44, 0.07, w * 0.58, 0.012), mat.trim, { x: -l * 0.16, y: h + 0.03 }))
    gr.add(mesh(box, mat.grille, { x: -l * 0.16, y: h + 0.067, sx: l * 0.38, sy: 0.004, sz: w * 0.5, shadow: false }))
    // 出口短管 + 法兰（+x 侧，管道高度）
    gr.add(mesh(cyl, mat.pipe, { x: l / 2 + 0.08, y: PIPE_Y, sx: 0.1, sy: 0.16, sz: 0.1, rz: Math.PI / 2 }))
    gr.add(flange(0.09, 0.03, { x: l / 2 + 0.16, y: PIPE_Y, z: 0, rz: Math.PI / 2 }))
    gr.add(contactShadow(l * 1.35, w * 1.5))
    const ring = statusRing(Math.max(l, w) * 0.72)
    gr.add(ring)
    return { group: gr, strip, ring, outlines: finish(gr), anchorY: h + 0.25 }
  }

  /** 立式储气罐：l = 直径，h = 罐体高（不含支腿） */
  function tank([l, , h] = DEF_SIZE.tank) {
    const gr = new THREE.Group()
    const r = l / 2, LEG = 0.35
    for (let i = 0; i < 3; i++) {
      const a = Math.PI / 2 + (i * Math.PI * 2) / 3
      const x = Math.cos(a) * r * 0.72, z = Math.sin(a) * r * 0.72
      gr.add(mesh(cyl, mat.trim, { x, y: (LEG + 0.15) / 2, z, sx: 0.06, sy: LEG + 0.15, sz: 0.06 }))
      gr.add(mesh(box, mat.trim, { x, y: 0.01, z, sx: 0.16, sy: 0.02, sz: 0.16 }))
    }
    const shell = geo(`tank:${l}:${h}`, () => new THREE.CapsuleGeometry(r, Math.max(0.01, h - l), 6, 32))
    gr.add(mesh(shell, mat.body, { y: LEG + h / 2, outline: true }))
    for (const y of [LEG + r, LEG + h - r]) gr.add(mesh(geo(`seam:${r}`, () => new THREE.TorusGeometry(r + 0.004, 0.008, 6, 48)), mat.steel, { y, rx: Math.PI / 2, shadow: false }))
    gr.add(mesh(box, mat.brand, { y: LEG + h * 0.3, sx: l + 0.012, sy: 0.06, sz: l + 0.012, shadow: false }))
    // 安全阀（顶部）
    gr.add(mesh(cyl, mat.steel, { y: LEG + h + 0.05, sx: 0.07, sy: 0.12, sz: 0.07 }))
    gr.add(mesh(cyl, mat.brand, { y: LEG + h + 0.13, sx: 0.1, sy: 0.05, sz: 0.1 }))
    // 压力表（面向 +z）
    gr.add(mesh(cyl, mat.steel, { y: LEG + h * 0.62, z: r + 0.06, sx: 0.025, sy: 0.12, sz: 0.025, rx: Math.PI / 2 }))
    gr.add(mesh(cyl, mat.trim, { y: LEG + h * 0.62, z: r + 0.13, sx: 0.18, sy: 0.035, sz: 0.18, rx: Math.PI / 2 }))
    gr.add(mesh(plane, mat.gauge, { y: LEG + h * 0.62, z: r + 0.15, sx: 0.15, sy: 0.15, shadow: false }))
    // 排污阀（底部）
    gr.add(mesh(cyl, mat.pipe, { y: LEG - 0.08, sx: 0.04, sy: 0.18, sz: 0.04 }))
    gr.add(mesh(box, mat.dark, { y: LEG - 0.2, sx: 0.08, sy: 0.06, sz: 0.06 }))
    gr.add(mesh(box, mat.trim, { y: LEG - 0.2, z: 0.07, sx: 0.12, sy: 0.015, sz: 0.02 }))
    // 进出口接管（管道高度，±x）
    for (const s of [-1, 1]) {
      gr.add(mesh(cyl, mat.pipe, { x: s * (r + 0.07), y: PIPE_Y, sx: 0.11, sy: 0.16, sz: 0.11, rz: Math.PI / 2 }))
      gr.add(flange(0.1, 0.03, { x: s * (r + 0.15), y: PIPE_Y, z: 0, rz: Math.PI / 2 }))
    }
    gr.add(contactShadow(l * 1.7, l * 1.7))
    const ring = statusRing(r + 0.32, 0.03)
    gr.add(ring)
    return { group: gr, ring, outlines: finish(gr), anchorY: LEG + h + 0.4, top: LEG + h }
  }

  /** 卧式离心水泵（电机 + 联轴器罩 + 蜗壳，公共底座）：l 沿电机轴（x），w 底座宽，h 总高。灯带在电机尾部，地环随状态 */
  function pump([l, w, h] = DEF_SIZE.pump) {
    const gr = new THREE.Group()
    const B = 0.08, R = Math.min(w * 0.42, (h - B) * 0.36)   // 底座高、电机半径
    const ay = B + 0.04 + R                                 // 电机轴高
    gr.add(mesh(rbox(l, B, w, 0.012), mat.dark, { y: B / 2 }))
    // 电机（-x 侧，占 55%）：机身 + 散热筋 + 尾罩
    const ml = l * 0.55, mx = -l / 2 + ml / 2 + 0.02
    gr.add(mesh(cyl, mat.body, { x: mx, y: ay, sx: R * 2, sy: ml, sz: R * 2, rz: Math.PI / 2, outline: true }))
    for (let i = -2; i <= 2; i++) gr.add(mesh(box, mat.trim, { x: mx + i * ml * 0.16, y: ay, sx: 0.012, sy: R * 2.06, sz: R * 2.06, shadow: false }))
    gr.add(mesh(cyl, mat.trim, { x: mx - ml / 2 - 0.03, y: ay, sx: R * 1.7, sy: 0.06, sz: R * 1.7, rz: Math.PI / 2 }))
    const strip = lampMat()
    gr.add(mesh(cyl, strip, { x: mx - ml / 2 + 0.03, y: ay, sx: R * 2.04, sy: 0.025, sz: R * 2.04, rz: Math.PI / 2, shadow: false }))
    gr.add(mesh(box, mat.dark, { x: mx, y: ay + R + 0.03, sx: ml * 0.3, sy: 0.06, sz: R * 0.9 }))   // 接线盒
    for (const s of [-1, 1]) gr.add(mesh(box, mat.trim, { x: mx, y: B + 0.02 + R * 0.4, z: s * R * 0.7, sx: ml * 0.7, sy: R * 0.8, sz: 0.04 }))   // 电机支脚
    // 联轴器罩
    const cx = -l / 2 + ml + 0.08
    gr.add(mesh(rbox(0.14, R * 1.3, R * 1.3, 0.01), mat.brand, { x: cx, y: ay }))
    // 蜗壳（+x 侧，轴线沿 x 的扁圆盘）+ 吸入口（+x）+ 排出口（朝上）
    const vr = Math.min(R * 1.35, (h - B) * 0.45), vx = l / 2 - vr * 0.55 - 0.08
    gr.add(mesh(cyl, mat.body, { x: vx, y: B + 0.02 + vr, sx: vr * 2, sy: vr * 0.9, sz: vr * 2, rz: Math.PI / 2, outline: true }))
    gr.add(mesh(cyl, mat.trim, { x: vx, y: B + 0.02 + vr * 0.5, sx: vr * 1.2, sy: vr * 1.0, sz: w * 0.6 }))   // 泵座
    gr.add(mesh(cyl, mat.pipe, { x: vx + vr * 0.45 + 0.06, y: B + 0.02 + vr, sx: vr * 0.8, sy: 0.12, sz: vr * 0.8, rz: Math.PI / 2 }))
    gr.add(flange(vr * 0.55, 0.03, { x: vx + vr * 0.45 + 0.13, y: B + 0.02 + vr, rz: Math.PI / 2 }))
    const top = B + 0.02 + vr * 2
    gr.add(mesh(cyl, mat.pipe, { x: vx, y: Math.max(top, h - 0.08) - 0.06, sx: vr * 0.6, sy: Math.max(0.12, h - top + 0.04), sz: vr * 0.6 }))
    gr.add(flange(vr * 0.45, 0.03, { x: vx, y: Math.max(top, h - 0.08) }))
    gr.add(contactShadow(l * 1.3, w * 1.6))
    const ring = statusRing(Math.max(l, w) * 0.68)
    gr.add(ring)
    return { group: gr, strip, ring, outlines: finish(gr), anchorY: h + 0.25 }
  }

  function dryer([l, w, h] = DEF_SIZE.dryer) {
    const gr = new THREE.Group()
    gr.add(mesh(rbox(l + 0.06, 0.08, w + 0.06, 0.012), mat.dark, { y: 0.04 }))
    gr.add(mesh(rbox(l, h - 0.08, w), mat.body, { y: 0.08 + (h - 0.08) / 2, outline: true }))
    gr.add(mesh(box, mat.louver, { x: -l * 0.12, y: h * 0.48, z: w / 2 + 0.003, sx: l * 0.6, sy: h * 0.5, sz: 0.004, shadow: false }))
    gr.add(mesh(box, mat.grille, { x: l / 2 + 0.003, y: h * 0.5, sx: 0.004, sy: h * 0.55, sz: w * 0.7, shadow: false }))
    gr.add(mesh(rbox(l * 0.2, h * 0.2, 0.03, 0.008), mat.trim, { x: l * 0.3, y: h * 0.66, z: w / 2 + 0.012 }))
    gr.add(mesh(box, mat.screen, { x: l * 0.3, y: h * 0.69, z: w / 2 + 0.029, sx: l * 0.12, sy: h * 0.07, sz: 0.004, shadow: false }))
    gr.add(mesh(box, mat.brand, { y: 0.08 + 0.12, sx: l + 0.012, sy: 0.05, sz: w + 0.012, shadow: false }))
    for (const s of [-1, 1]) gr.add(flange(0.09, 0.03, { x: s * (l / 2 + 0.04), y: Math.min(PIPE_Y, h - 0.1), z: 0, rz: Math.PI / 2 }))
    gr.add(contactShadow(l * 1.35, w * 1.6))
    return { group: gr, outlines: finish(gr), anchorY: h + 0.3 }
  }

  function filter([l, , h] = DEF_SIZE.filter) {
    const gr = new THREE.Group()
    const head = PIPE_Y
    gr.add(mesh(rbox(l * 0.9, 0.16, l * 0.9, 0.02), mat.trim, { y: head, outline: true }))
    gr.add(mesh(cyl, mat.body, { y: head - 0.08 - h * 0.28, sx: l * 0.7, sy: h * 0.56, sz: l * 0.7, outline: true }))
    gr.add(mesh(cyl, mat.brand, { y: head - 0.12, sx: l * 0.72, sy: 0.04, sz: l * 0.72, shadow: false }))
    gr.add(mesh(cyl, mat.pipe, { y: head - 0.08 - h * 0.56 - 0.06, sx: 0.03, sy: 0.12, sz: 0.03 }))
    gr.add(mesh(cyl, mat.trim, { y: head + 0.13, z: 0.0, sx: 0.08, sy: 0.04, sz: 0.08 }))  // 压差指示器（无测点）
    // 落地支架
    gr.add(mesh(cyl, mat.trim, { x: -l * 0.6, y: head / 2, sx: 0.04, sy: head, sz: 0.04 }))
    gr.add(mesh(box, mat.trim, { x: -l * 0.6, y: 0.01, sx: 0.14, sy: 0.02, sz: 0.14 }))
    gr.add(contactShadow(l * 2.2, l * 2.2))
    return { group: gr, outlines: finish(gr), anchorY: head + 0.4 }
  }

  function controller([l, w, h] = DEF_SIZE.controller) {
    const gr = new THREE.Group()
    gr.add(mesh(rbox(l + 0.04, 0.1, w + 0.04, 0.01), mat.dark, { y: 0.05 }))
    gr.add(mesh(rbox(l, h - 0.1, w, 0.02), mat.body, { y: 0.1 + (h - 0.1) / 2, outline: true }))
    gr.add(mesh(box, mat.trim, { y: 0.1 + (h - 0.1) / 2, z: w / 2 + 0.003, sx: 0.006, sy: h * 0.86, sz: 0.004, shadow: false }))
    gr.add(mesh(box, mat.screen, { x: -l * 0.22, y: h * 0.72, z: w / 2 + 0.004, sx: l * 0.34, sy: h * 0.12, sz: 0.004, shadow: false }))
    for (let i = 0; i < 3; i++) gr.add(mesh(cyl, mat.steel, { x: -l * 0.32 + i * 0.07, y: h * 0.6, z: w / 2 + 0.01, sx: 0.035, sy: 0.015, sz: 0.035, rx: Math.PI / 2, shadow: false }))
    gr.add(mesh(box, mat.trim, { x: l * 0.12, y: h * 0.5, z: w / 2 + 0.02, sx: 0.02, sy: 0.16, sz: 0.02 }))
    gr.add(contactShadow(l * 1.5, w * 1.8))
    return { group: gr, outlines: finish(gr), anchorY: h + 0.3 }
  }

  /** 总管 + 压力变送器（PT） */
  function header([l] = DEF_SIZE.header) {
    const gr = new THREE.Group()
    gr.add(mesh(cyl, mat.pipe, { y: PIPE_Y, sx: 0.2, sy: l, sz: 0.2, rz: Math.PI / 2, outline: true }))
    for (const s of [-1, 1]) gr.add(flange(0.14, 0.04, { x: s * l / 2, y: PIPE_Y, z: 0, rz: Math.PI / 2 }))
    gr.add(mesh(cyl, mat.steel, { y: PIPE_Y + 0.17, sx: 0.03, sy: 0.16, sz: 0.03 }))
    gr.add(mesh(cyl, mat.brand, { y: PIPE_Y + 0.3, sx: 0.09, sy: 0.12, sz: 0.09, outline: true }))
    gr.add(mesh(cyl, mat.trim, { y: PIPE_Y + 0.38, sx: 0.1, sy: 0.04, sz: 0.1 }))
    for (const x of [-l * 0.3, l * 0.3]) gr.add(...support(PIPE_Y - 0.1, x, 0))
    return { group: gr, outlines: finish(gr), anchorY: PIPE_Y + 0.7 }
  }

  /** 用气车间：半透明厂房轮廓（墙 + 坡屋顶描边），不是灰板 */
  function workshop([l, w, h] = DEF_SIZE.workshop) {
    const gr = new THREE.Group()
    const L = Math.max(l, 2.4), W = Math.max(w, 3)
    gr.add(mesh(box, mat.wall, { x: L / 2 - l / 2, y: h / 2, sx: L, sy: h, sz: W, shadow: false }))
    const r = h + W * 0.22
    const pts = [
      [0, 0, -W / 2], [0, h, -W / 2], [0, r, 0], [0, h, W / 2], [0, 0, W / 2], [0, 0, -W / 2],
    ]
    const v = []
    for (const xx of [0, L]) for (let i = 0; i < pts.length - 1; i++) v.push(xx, pts[i][1], pts[i][2], xx, pts[i + 1][1], pts[i + 1][2])
    for (const [, y, z] of pts.slice(0, 5)) v.push(0, y, z, L, y, z)
    const eg = G(new THREE.BufferGeometry())
    eg.setAttribute('position', new THREE.Float32BufferAttribute(v, 3))
    const lines = new THREE.LineSegments(eg, mat.wallEdge)
    lines.position.x = -l / 2
    gr.add(lines)
    return { group: gr, outlines: [], anchorY: r + 0.3 }
  }

  function sensor() {
    const gr = new THREE.Group()
    gr.add(mesh(cyl, mat.trim, { y: 0.6, sx: 0.04, sy: 1.2, sz: 0.04 }))
    gr.add(mesh(rbox(0.24, 0.3, 0.12, 0.02), mat.body, { y: 1.3, outline: true }))
    gr.add(mesh(box, mat.screen, { y: 1.33, z: 0.062, sx: 0.16, sy: 0.08, sz: 0.004, shadow: false }))
    return { group: gr, outlines: finish(gr), anchorY: 1.7 }
  }

  /** 管道支架：立柱 + 底板 + 托架，顶到 y */
  function support(y, x, z) {
    return [
      mesh(cyl, mat.trim, { x, y: y / 2, z, sx: 0.05, sy: y, sz: 0.05 }),
      mesh(box, mat.trim, { x, y: 0.01, z, sx: 0.16, sy: 0.02, sz: 0.16 }),
      mesh(box, mat.trim, { x, y, z, sx: 0.2, sy: 0.03, sz: 0.06 }),
    ]
  }
  /** 球阀：阀体 + 手柄（深色，不用状态色） */
  function valve(r, along = 'x') {
    const gr = new THREE.Group()
    gr.add(mesh(geo('vball', () => new THREE.SphereGeometry(1, 16, 12)), mat.steel, { sx: r * 1.7, sy: r * 1.7, sz: r * 1.7 }))
    gr.add(mesh(cyl, mat.steel, { sx: r * 2.6, sy: 0.18, sz: r * 2.6, rz: along === 'x' ? Math.PI / 2 : 0, rx: along === 'z' ? Math.PI / 2 : 0 }))
    gr.add(mesh(cyl, mat.trim, { y: r * 1.9, sx: 0.025, sy: r * 1.2, sz: 0.025 }))
    gr.add(mesh(box, mat.trim, { y: r * 2.5, x: along === 'x' ? 0 : 0.08, z: along === 'x' ? 0.08 : 0, sx: along === 'x' ? 0.03 : 0.2, sy: 0.02, sz: along === 'x' ? 0.2 : 0.03 }))
    return gr
  }

  /** 一段管（UV 按长度缩放，气流贴图沿 +Y = 气流方向滚动） */
  function segment(a, b, r) {
    const len = a.distanceTo(b)
    if (len < 0.01) return null
    const g = G(new THREE.CylinderGeometry(r, r, len, 14, 1, true))
    const uv = g.attributes.uv
    for (let i = 0; i < uv.count; i++) uv.setY(i, uv.getY(i) * len / 0.35)
    const m = new THREE.Mesh(g, mat.pipe)
    m.position.copy(a).add(b).multiplyScalar(0.5)
    m.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), b.clone().sub(a).normalize())
    m.castShadow = true
    m.userData.flowable = true
    return m
  }
  /** 一条管路：各段 + 弯头 + 水平段下的支架。返回 { objects, segs }（segs 用来切换气流材质） */
  function pipeRun(pts, r) {
    const objects = [], segs = []
    for (let i = 0; i < pts.length - 1; i++) {
      const s = segment(pts[i], pts[i + 1], r)
      if (s) { objects.push(s); segs.push(s) }
      if (i > 0) objects.push(mesh(geo(`elb:${r}`, () => new THREE.SphereGeometry(r * 1.15, 12, 8)), mat.pipe, { x: pts[i].x, y: pts[i].y, z: pts[i].z }))
      const a = pts[i], b = pts[i + 1], len = a.distanceTo(b)
      if (Math.abs(a.y - b.y) < 0.01 && len > 1.4) {
        const n = Math.floor(len / 1.8)
        for (let k = 1; k <= n; k++) { const t = k / (n + 1); const p = a.clone().lerp(b, t); objects.push(...support(p.y - r, p.x, p.z)) }
      }
    }
    return { objects, segs }
  }

  /** 地面：底板 + 1 m 网格线 */
  function floor(cx, cz, fw, fd) {
    const gr = new THREE.Group()
    gr.add(mesh(plane, mat.floor, { x: cx, z: cz, sx: fw, sy: fd, rx: -Math.PI / 2, shadow: false }))
    const v = []
    for (let x = Math.ceil(cx - fw / 2); x <= cx + fw / 2; x++) v.push(x, 0.002, cz - fd / 2, x, 0.002, cz + fd / 2)
    for (let z = Math.ceil(cz - fd / 2); z <= cz + fd / 2; z++) v.push(cx - fw / 2, 0.002, z, cx + fw / 2, 0.002, z)
    const g = G(new THREE.BufferGeometry())
    g.setAttribute('position', new THREE.Float32BufferAttribute(v, 3))
    gr.add(new THREE.LineSegments(g, mat.grid))
    return gr
  }
  /** 地面分区线 + 区名（平铺在地上的文字） */
  function zone(x0, z0, x1, z1, name) {
    const gr = new THREE.Group()
    const g = G(new THREE.BufferGeometry())
    const y = 0.004
    g.setAttribute('position', new THREE.Float32BufferAttribute([x0, y, z0, x1, y, z0, x1, y, z0, x1, y, z1, x1, y, z1, x0, y, z1, x0, y, z1, x0, y, z0], 3))
    const ls = new THREE.LineSegments(g, mat.zone)
    gr.add(ls)
    if (name) {
      const t = T(canvasTex(512, 96, (c, w, h) => { c.fillStyle = P.text; c.globalAlpha = 0.6; c.font = '600 52px "PingFang SC",sans-serif'; c.textBaseline = 'middle'; c.fillText(name, 8, h / 2) }))
      const m = M(new THREE.MeshBasicMaterial({ map: t, transparent: true, depthWrite: false }))
      gr.add(mesh(plane, m, { x: x0 + 1.35, z: z1 - 0.3, y: 0.005, sx: 2.6, sy: 0.49, rx: -Math.PI / 2, shadow: false }))
    }
    return gr
  }

  return {
    mat, tex, geo, G, M, T, mesh, box, cyl, plane,
    compressor, tank, pump, dryer, filter, controller, header, workshop, sensor, support, valve, flange, pipeRun, segment, floor, zone,
    contactShadow, statusRing, lampMat, ringMat,
    dispose() {
      for (const t of texs) t.dispose()
      for (const m of mats) m.dispose()
      for (const g of geos) g.dispose()
      texs.clear(); mats.clear(); geos.clear(); cache.clear(); edgeCache.clear()
    },
  }
}

/** 套件里的设备模型（kit 上另有 zone / floor / valve 等不是设备的造型函数，类型同名（如冷站末端 zone）不能拿来画设备） */
export const MODEL_TYPES = new Set(['compressor', 'tank', 'pump', 'dryer', 'filter', 'controller', 'header', 'workshop', 'sensor'])
/** 合并 PR-2 前就在 twin.TYPES 里、3D 一直画成传感器小杆的类型：保持小杆（演示工厂 B 等手写站的 3D 不变） */
export const POLE_TYPES = new Set(['regulator', 'vent', 'panel', 'module', 'gateway', 'lora_gw', 'plug', 'shelf', 'part'])
/** 画成机柜的：自动底图的通用卡片（generic.card），以及以前 3D 不认识的类型（冷机、冷却塔、分集水器、末端、以后新加的类型），
 *  不再退成传感器小杆（组态孪生图计划 §1.4 第 4 条） */
export const isCabinet = (d) => d.template === 'generic.card' || (!MODEL_TYPES.has(d.type) && !POLE_TYPES.has(d.type))
export const modelMaker = (kit, d) => (isCabinet(d) ? kit.controller : MODEL_TYPES.has(d.type) ? kit[d.type] : kit.sensor)

/**
 * 按孪生 layout 搭整站（登录页也可直接用：buildPlant(layout, kit) 后把 root 加进自己的场景）。
 * 返回 { root, devices: Map(id → { d, p, size, model, box }), links: [{ key, segs }], bbox, home }
 */
export function buildPlant(layout, kit, positions) {
  const root = new THREE.Group()
  const sz = (d) => d.size || (isCabinet(d) ? DEF_SIZE.controller : DEF_SIZE[d.type] || [1, 1, 1])
  const pos = positions || defaultPositions(layout)
  const P = (d) => pos.get(d.id)
  const devices = new Map()
  const bbox = new THREE.Box3()

  // 地面 + 分区
  const xs = [...pos.values()].map((p) => p.x), zs = [...pos.values()].map((p) => p.z)
  const cx = layout.floor?.center?.[0] ?? (Math.min(...xs) + Math.max(...xs)) / 2
  const cz = layout.floor?.center?.[1] ?? (Math.min(...zs) + Math.max(...zs)) / 2
  const fw = layout.floor?.size?.[0] ?? Math.max(...xs) - Math.min(...xs) + 6
  const fd = layout.floor?.size?.[1] ?? Math.max(...zs) - Math.min(...zs) + 7
  root.add(kit.floor(cx, cz, fw + 6, fd + 6))
  const zoneOf = (types, name, pad = 0.9) => {
    const ds = layout.devices.filter((d) => types.includes(d.type) && pos.has(d.id))
    if (!ds.length) return
    const x0 = Math.min(...ds.map((d) => P(d).x - sz(d)[0] / 2)) - pad, x1 = Math.max(...ds.map((d) => P(d).x + sz(d)[0] / 2)) + pad
    const z0 = Math.min(...ds.map((d) => P(d).z - sz(d)[1] / 2)) - pad, z1 = Math.max(...ds.map((d) => P(d).z + sz(d)[1] / 2)) + pad
    root.add(kit.zone(x0, z0, x1, z1, name))
  }
  zoneOf(['compressor'], '空压机区')
  zoneOf(['filter', 'dryer'], '后处理区', 0.7)

  for (const d of layout.devices) {
    const p = P(d)
    if (!p) continue
    const s = sz(d)
    const make = modelMaker(kit, d)
    const model = make(s)
    model.group.position.set(p.x, 0, p.z)
    model.group.traverse((o) => { if (o.isMesh) o.userData.id = d.id })
    root.add(model.group)
    const h = model.top ?? (d.type === 'workshop' ? s[2] : d.type === 'filter' ? PIPE_Y + 0.2 : d.type === 'header' ? PIPE_Y + 0.4 : s[2])
    const b = new THREE.Box3(new THREE.Vector3(p.x - s[0] / 2, 0, p.z - s[1] / 2), new THREE.Vector3(p.x + s[0] / 2, h, p.z + s[1] / 2))
    if (d.type !== 'workshop') bbox.union(b)
    devices.set(d.id, { d, p, size: s, model, box: b, anchor: new THREE.Vector3(p.x, model.anchorY, p.z) })
  }

  // 管道：架空在 PIPE_Y，正交走线；空压机支路出口加球阀
  const links = []
  const byId = Object.fromEntries(layout.devices.map((d) => [d.id, d]))
  const portX = (d, side) => {
    const s = sz(d), p = P(d)
    if (d.type === 'tank') return p.x + side * (s[0] / 2 + 0.17)
    if (d.type === 'compressor') return p.x + side * (s[0] / 2 + 0.17)
    if (d.type === 'workshop') return p.x - s[0] / 2
    return p.x + side * (s[0] / 2 + 0.04)
  }
  for (const [a, b] of layout.links) {
    const A = byId[a], B = byId[b]
    if (!A || !B || !P(A) || !P(B)) continue
    const pa = new THREE.Vector3(portX(A, 1), PIPE_Y, P(A).z), pb = new THREE.Vector3(portX(B, -1), PIPE_Y, P(B).z)
    const pts = Math.abs(pa.z - pb.z) < 0.01 ? [pa, pb] : (() => { const xm = (pa.x + pb.x) / 2; return [pa, new THREE.Vector3(xm, PIPE_Y, pa.z), new THREE.Vector3(xm, PIPE_Y, pb.z), pb] })()
    const r = A.type === 'compressor' ? 0.05 : 0.07
    const run = kit.pipeRun(pts, r)
    for (const o of run.objects) root.add(o)
    if (A.type === 'compressor' || A.type === 'tank') {
      const v = kit.valve(r)
      v.position.set(pa.x + 0.32, PIPE_Y, pa.z)
      root.add(v)
    }
    links.push({ key: `${a}>${b}`, segs: run.segs })
  }
  if (bbox.isEmpty()) bbox.set(new THREE.Vector3(-1, 0, -1), new THREE.Vector3(1, 2, 1))
  return { root, devices, links, bbox, center: new THREE.Vector3(cx, 0, cz) }
}

/** 没有手写坐标的设备：按工艺深度排（每级 2.6 m，同级并排 3 m）；工艺外设备（联控柜等）放后排 */
export function defaultPositions(layout) {
  const ups = new Map(layout.devices.map((d) => [d.id, []]))
  for (const [a, b] of layout.links) ups.get(b)?.push(a)
  const inFlow = new Set(layout.links.flat())
  const memo = new Map()
  const depth = (id, seen = new Set()) => {
    if (memo.has(id)) return memo.get(id)
    if (seen.has(id)) return 0
    seen.add(id)
    const u = ups.get(id) || []
    const v = u.length ? Math.max(...u.map((x) => depth(x, seen))) + 1 : 0
    memo.set(id, v)
    return v
  }
  const cols = new Map()
  for (const d of layout.devices) if (inFlow.has(d.id)) { const k = depth(d.id); if (!cols.has(k)) cols.set(k, []); cols.get(k).push(d.id) }
  const out = new Map()
  for (const d of layout.devices) {
    if (d.pos) { out.set(d.id, { x: d.pos[0], z: d.pos[1] }); continue }
    if (inFlow.has(d.id)) { const k = depth(d.id), col = cols.get(k), i = col.indexOf(d.id); out.set(d.id, { x: k * 2.6, z: (i - (col.length - 1) / 2) * 3 }) }
  }
  const maxZ = Math.max(0, ...[...out.values()].map((p) => Math.abs(p.z)))
  let ex = 2.6
  for (const d of layout.devices) if (!out.has(d.id)) { out.set(d.id, { x: ex, z: -(maxZ + 2.4) }); ex += 2 }
  return out
}

/**
 * 储气罐悬浮刻度牌（面向镜头的 Sprite）：刻度、加载–卸载浅蓝带、低于下限红区、超上限黄区、当前值。
 * 返回 { sprite, aspect, update(p, state), setCompact(bool) }；贴图 / 材质登记在 kit 里。
 * 字号：贴图上最小字 28 px（屏上牌高 ≥ GAUGE_FULL_PX − 15 回差时仍 ≥ 12 px）；牌在屏上更小时 setCompact(true) 只画色柱、不画字（Fable 11）。
 */
export const GAUGE_FULL_PX = 245
export function tankGauge(kit, band, { title = '', colors = {} } = {}) {
  const W = 320, H = 512
  const cv = document.createElement('canvas')
  cv.width = W; cv.height = H
  const t = kit.T(new THREE.CanvasTexture(cv))
  t.colorSpace = THREE.SRGBColorSpace
  const m = kit.M(new THREE.SpriteMaterial({ map: t, transparent: true, depthWrite: false }))
  const sprite = new THREE.Sprite(m)
  const aspect = W / H
  sprite.scale.set(1.56 * aspect, 1.56, 1)
  const C = { panel: 'rgba(17,22,27,0.86)', ink: '#e8eaec', muted: '#9aa3ab', pressure: '#4a95ee', band: 'rgba(74,149,238,0.28)',
    crit: '#d03b3b', warn: '#fab219', track: '#232a31', ...colors }
  const [lo, hi] = band.scale || [band.low_mpa - 0.05, band.high_mpa + 0.05]
  let p = null, state = null, compact = false, last = ''
  function draw() {
    const key = `${p == null ? '-' : p.toFixed(3)}|${state}|${compact}`
    if (key === last) return
    last = key
    const g = cv.getContext('2d')
    g.clearRect(0, 0, W, H)
    // 精简：只留色柱（居中，上下撑满）；完整：标题 + 当前值 + 色柱 + 两侧刻度
    const top = compact ? 24 : 128, bot = compact ? H - 24 : H - 58, bw = compact ? 56 : 30, x0 = compact ? (W - bw) / 2 : 100
    const y = (v) => bot - ((Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo)) * (bot - top)
    g.fillStyle = C.panel
    g.beginPath()
    if (compact) g.roundRect(x0 - 22, 6, bw + 44, H - 12, 12); else g.roundRect(4, 4, W - 8, H - 8, 16)
    g.fill()
    if (!compact) {
      g.fillStyle = C.muted; g.font = '500 30px "PingFang SC",sans-serif'; g.fillText(title, 20, 42)
      g.fillStyle = C.ink; g.font = '600 52px "JetBrains Mono",ui-monospace,monospace'
      g.fillText(p == null ? '—' : p.toFixed(3), 20, 100)
      g.fillStyle = C.muted; g.font = '28px "JetBrains Mono",ui-monospace,monospace'; g.fillText('MPa', 196, 100)
    }
    g.fillStyle = C.track; g.fillRect(x0, top, bw, bot - top)
    g.globalAlpha = 0.35; g.fillStyle = C.crit; g.fillRect(x0, y(band.low_mpa), bw, bot - y(band.low_mpa))
    g.fillStyle = C.warn; g.fillRect(x0, top, bw, y(band.high_mpa) - top); g.globalAlpha = 1
    g.fillStyle = C.band; g.fillRect(x0 - 8, y(band.unload_mpa), bw + 16, y(band.load_mpa) - y(band.unload_mpa))
    const pad = Math.round(bw * 0.24)
    if (p != null) { g.fillStyle = state === 'LOW' ? C.crit : state === 'HIGH' ? C.warn : C.pressure; g.fillRect(x0 + pad, y(p), bw - 2 * pad, bot - y(p)) }
    g.font = '28px "JetBrains Mono",ui-monospace,monospace'
    const tick = (v, txt, col, left) => {
      g.strokeStyle = col; g.lineWidth = compact ? 4 : 2; g.beginPath(); g.moveTo(x0 - 10, y(v)); g.lineTo(x0 + bw + 10, y(v)); g.stroke()
      if (compact) return
      g.fillStyle = col === C.pressure ? C.ink : C.muted
      g.textAlign = left ? 'right' : 'left'; g.fillText(txt, left ? x0 - 14 : x0 + bw + 12, y(v) + 10); g.textAlign = 'left'
    }
    // 启停式小机：设定线叫「停机 / 启机」（band.unload_label / load_label），螺杆机叫「卸 / 加」
    tick(band.unload_mpa, `${band.unload_label?.[0] || '卸'}${band.unload_mpa.toFixed(2)}`, C.pressure, false)
    tick(band.load_mpa, `${band.load_label?.[0] || '加'}${band.load_mpa.toFixed(2)}`, C.pressure, false)
    tick(band.high_mpa, `${band.high_mpa.toFixed(2)}`, C.warn, true)
    tick(band.low_mpa, `${band.low_mpa.toFixed(2)}`, C.crit, true)
    if (p != null) { const a = compact ? 16 : 10; g.fillStyle = C.ink; g.beginPath(); g.moveTo(x0 - 4, y(p)); g.lineTo(x0 - 4 - 2 * a, y(p) - a); g.lineTo(x0 - 4 - 2 * a, y(p) + a); g.fill() }
    if (!compact) { g.fillStyle = C.muted; g.font = '28px "PingFang SC",sans-serif'; g.fillText('设定值 人工录入', 20, H - 18) }
    t.needsUpdate = true
  }
  const update = (v, st) => { p = v; state = st; draw() }
  const setCompact = (c) => { if (c !== compact) { compact = c; draw() } }
  return { sprite, aspect, update, setCompact }
}
