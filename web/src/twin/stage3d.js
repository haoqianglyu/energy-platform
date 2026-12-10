// 3D 的「摄影棚」：灯光、环境图、背景、地台、分区地块、材质两档，三套主题（暖色 / 浅色 / 深色），和画质分档。
// 组态孪生图-3D方案 §2.1、§2.7；调样页（docs/platform-plan/组态孪生图-3D效果图/src/look.js）里定下来的参数搬过来。
// 只建 three 对象，不碰 DOM 以外的东西；颜色从页面 CSS 变量取（--tw-bg / --tw-well / --tw-line / --tw-dot / --tw-muted），取不到用各主题的默认值。
import * as THREE from 'three'
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js'

const LOOK = {
  warm: { bg: '#f1ece1', well: '#efe9dc', line: '#b5a98f', dot: '#d5ccb9', muted: '#645d50', exposure: 1.0, env: 0.42, hemi: [0xffffff, 0xd9cfbd, 0.75], sun: [0xfff6ea, 2.2], fill: [0xe8eef6, 0.45] },
  light: { bg: '#eef0f2', well: '#e7eaed', line: '#aab3bb', dot: '#cdd3d8', muted: '#59626a', exposure: 1.0, env: 0.42, hemi: [0xffffff, 0xcfd6dc, 0.75], sun: [0xffffff, 2.2], fill: [0xe8eef6, 0.45] },
  dark: { bg: '#0f1318', well: '#1a2028', line: '#3e4852', dot: '#2a323b', muted: '#9aa3ab', exposure: 1.12, env: 0.55, hemi: [0xd6e0ec, 0x1b222b, 1.0], sun: [0xf2f5ff, 1.9], fill: [0x9fb6d6, 0.55] },
}
export const lookOf = (theme) => LOOK[theme] || LOOK.warm

export { qualityOf, envNow } from './quality.js'   // 测试和旧引用照旧从这里取

/** 材质两档（§2.1）：漆面 0.1 / 0.6，不锈钢和管件 0.5 / 0.35；描边调淡；浅色主题机身提亮一点（中性浅灰） */
export function tuneMaterials(lib, dark) {
  const M = lib.mat
  for (const k of ['body', 'body2', 'func', 'dark', 'plastic', 'plate', 'face', 'duct']) { M[k].metalness = 0.1; M[k].roughness = 0.6 }
  for (const k of ['steel', 'pipe', 'alu']) { M[k].metalness = 0.5; M[k].roughness = 0.35 }
  if (!dark) { M.body.color.set(0xd5d8da); M.body2.color.set(0x7d858c); M.plate.color.set(0xe4e6e7) }
  M.edge.opacity = dark ? 0.16 : 0.28
  M.shadow.opacity = dark ? 0.55 : 0.32
}

const css = (n, f) => (getComputedStyle(document.documentElement).getPropertyValue(n).trim() || f)
function roundRect(w, h, r) {
  const s = new THREE.Shape(), x = -w / 2, y = -h / 2
  s.moveTo(x + r, y); s.lineTo(x + w - r, y); s.quadraticCurveTo(x + w, y, x + w, y + r); s.lineTo(x + w, y + h - r)
  s.quadraticCurveTo(x + w, y + h, x + w - r, y + h); s.lineTo(x + r, y + h); s.quadraticCurveTo(x, y + h, x, y + h - r)
  s.lineTo(x, y + r); s.quadraticCurveTo(x, y, x + r, y)
  return s
}
function canvasTex(w, h, draw) {
  const cv = document.createElement('canvas'); cv.width = w; cv.height = h
  const g = cv.getContext('2d')
  if (g) draw(g, w, h)
  const t = new THREE.CanvasTexture(cv); t.colorSpace = THREE.SRGBColorSpace
  return t
}

/**
 * 布置舞台：背景渐变、环境图、灯光颜色、地台、分区地块。plant 是 buildScene 的结果（站房尺度的才画地台）；
 * lights：{ hemi, sun, fill }（Twin3D 建的）。返回 { dispose, groundY }。
 */
export function buildStage({ scene, renderer, plant, theme, lights, lib }) {
  const L = lookOf(theme), dark = theme === 'dark', own = []
  const P = { bg: css('--tw-bg', L.bg), well: css('--tw-well', L.well), line: css('--tw-line', L.line), dot: css('--tw-dot', L.dot), muted: css('--tw-muted', L.muted) }
  const bg = new THREE.Color(P.bg)
  renderer.toneMapping = THREE.NeutralToneMapping
  renderer.toneMappingExposure = L.exposure
  // 背景：上下很轻的渐变（上浅下深一点）
  const top = bg.clone().offsetHSL(0, 0, dark ? 0.03 : 0.02), bot = bg.clone().offsetHSL(0, 0, dark ? -0.02 : -0.03)
  const bgTex = canvasTex(2, 256, (g, w, h) => { const gr = g.createLinearGradient(0, 0, 0, h); gr.addColorStop(0, '#' + top.getHexString()); gr.addColorStop(1, '#' + bot.getHexString()); g.fillStyle = gr; g.fillRect(0, 0, w, h) })
  scene.background = bgTex; own.push(bgTex)
  scene.fog = null
  // 环境图：three 自带的 RoomEnvironment，不下载资源
  try {
    const pm = new THREE.PMREMGenerator(renderer), room = new RoomEnvironment(), env = pm.fromScene(room, 0.04).texture
    pm.dispose(); room.dispose(); own.push(env)
    scene.environment = env; scene.environmentIntensity = L.env
  } catch (e) { console.info('[twin3d] 环境图不可用，只用灯光', e?.message || e); scene.environment = null }
  lights.hemi.color.set(L.hemi[0]); lights.hemi.groundColor.set(L.hemi[1]); lights.hemi.intensity = L.hemi[2]
  lights.sun.color.set(L.sun[0]); lights.sun.intensity = L.sun[1]
  lights.fill.color.set(L.fill[0]); lights.fill.intensity = L.fill[1]
  if (lib) tuneMaterials(lib, dark)
  const dispose = () => {
    if (scene.background === bgTex) scene.background = null
    if (own.includes(scene.environment)) scene.environment = null
    own.forEach((o) => o.dispose())
  }
  if (!plant || plant.kind !== 'lib') return { dispose }

  // 地台：圆角厚板，顶面点阵（同 2D 画布的点底），颜色比页面底深一档；buildScene 自带的地面 / 网格藏起来
  for (const o of plant.root.children) if (o.name === 'floor' || o.type === 'GridHelper') o.visible = false
  const all = new THREE.Box3()
  for (const x of plant.devices.values()) if (!x.host && x.box && !x.box.isEmpty()) all.union(x.box)
  for (const o of plant.root.children) if (o.userData.pipes || o.name === 'supports') all.union(new THREE.Box3().setFromObject(o))
  const s = all.getSize(new THREE.Vector3()), c = all.getCenter(new THREE.Vector3())
  const m = Math.max(0.25, Math.min(1.6, Math.max(s.x, s.z) * 0.08)), w = s.x + m * 2, d = s.z + m * 2, th = Math.min(0.14, m * 0.2)
  const plat = bg.clone().offsetHSL(0, dark ? 0.01 : -0.02, dark ? 0.02 : -0.05)
  const geo = new THREE.ExtrudeGeometry(roundRect(w, d, Math.min(1.2, m)), { depth: th, bevelEnabled: true, bevelSize: th * 0.35, bevelThickness: th * 0.35, bevelSegments: 3, curveSegments: 10 })
  const step = Math.max(0.12, Math.max(w, d) / 40)
  const dots = canvasTex(64, 64, (g) => {
    g.fillStyle = '#' + plat.getHexString(); g.fillRect(0, 0, 64, 64)
    g.fillStyle = plat.clone().lerp(new THREE.Color(P.dot), dark ? 0.75 : 0.9).getStyle(); g.beginPath(); g.arc(32, 32, 2.4, 0, Math.PI * 2); g.fill()
  })
  dots.wrapS = dots.wrapT = THREE.RepeatWrapping; dots.repeat.set(1 / step, 1 / step); dots.anisotropy = 8
  const topM = new THREE.MeshStandardMaterial({ map: dots, roughness: 0.92, metalness: 0 }), sideM = new THREE.MeshStandardMaterial({ color: plat.clone().offsetHSL(0, 0, dark ? -0.02 : -0.08), roughness: 0.9 })
  const slab = new THREE.Mesh(geo, [topM, sideM])
  slab.rotation.x = -Math.PI / 2; slab.position.set(c.x, -th - th * 0.35 - 0.002, c.z); slab.receiveShadow = true; slab.raycast = () => {}; slab.name = 'platform'
  plant.root.add(slab); own.push(geo, dots, topM, sideM)

  // 分区地块：圆角、虚线边（同 2D 区域框），标题写在地块前沿，避开设备占地（11-12：「后处理区」被 CP-01 挡住）
  const zoneM = new THREE.MeshStandardMaterial({ color: bg.clone().offsetHSL(0, 0.01, dark ? 0.045 : -0.085), roughness: 0.95, transparent: true, opacity: dark ? 0.9 : 0.75, depthWrite: false })
  const edgeM = new THREE.LineDashedMaterial({ color: P.line, dashSize: 0.22, gapSize: 0.16, transparent: true, opacity: dark ? 0.7 : 0.85 })
  own.push(zoneM, edgeM)
  const devBoxes = [...plant.devices.values()].filter((x) => !x.host && x.box && !x.box.isEmpty()).map((x) => x.box)
  for (const z of plant.zones || []) {
    const zs = z.box.getSize(new THREE.Vector3()), zc = z.box.getCenter(new THREE.Vector3()), zw = zs.x + 0.4, zd = zs.z + 0.4, rr = Math.min(0.35, zw / 4, zd / 4)
    const tg = new THREE.ShapeGeometry(roundRect(zw, zd, rr), 8), tile = new THREE.Mesh(tg, zoneM)
    tile.rotation.x = -Math.PI / 2; tile.position.set(zc.x, 0.003, zc.z); tile.receiveShadow = true; tile.raycast = () => {}; tile.renderOrder = -2
    const eg = new THREE.BufferGeometry().setFromPoints(roundRect(zw, zd, rr).getPoints(10).map((p) => new THREE.Vector3(p.x, p.y, 0)))
    const edge = new THREE.LineLoop(eg, edgeM)
    edge.computeLineDistances(); edge.rotation.x = -Math.PI / 2; edge.position.set(zc.x, 0.006, zc.z); edge.raycast = () => {}
    const { t, aspect } = textTex(z.label, P.muted)
    const lh = Math.min(0.6, Math.max(0.3, zw * 0.07)), lw = lh * aspect, lg = new THREE.PlaneGeometry(lw, lh), lm = new THREE.MeshBasicMaterial({ map: t, transparent: true, depthWrite: false })
    const lbl = new THREE.Mesh(lg, lm)
    lbl.rotation.x = -Math.PI / 2; lbl.raycast = () => {}
    const fz = zc.z + zd / 2 - 0.2 - lh / 2, lx = zc.x - zw / 2 + 0.25 + lw / 2, rx = zc.x + zw / 2 - 0.25 - lw / 2
    // 不压在设备脚下，也不躲在高设备后面（默认视角从 +z 斜上方看：设备往 −z 方向挡住大约一个机身高度的地面）
    const free = (x, zz) => !devBoxes.some((b) => b.min.x < x + lw / 2 + 0.1 && b.max.x > x - lw / 2 - 0.1 && b.min.z - b.max.y * 0.8 < zz + lh / 2 + 0.1 && b.max.z > zz - lh / 2 - 0.1)
    const at = [[lx, fz], [rx, fz]].find(([x, zz]) => free(x, zz)) || [lx, zc.z + zd / 2 + lh / 2 + 0.12]   // 前沿两角都挡着就放到地块前沿外面（后沿在默认视角里会被设备挡住）
    lbl.position.set(at[0], 0.008, at[1])
    lbl.userData.zone = z.label
    plant.root.add(tile, edge, lbl); own.push(tg, eg, lg, lm, t)
  }
  return { dispose }
}

function textTex(text, color, px = 64) {
  const cv = document.createElement('canvas'), g = cv.getContext('2d')
  const font = `600 ${px}px "PingFang SC","Inter",system-ui,sans-serif`
  if (!g) { const t = new THREE.CanvasTexture(cv); return { t, aspect: 4 } }
  g.font = font
  cv.width = Math.ceil(g.measureText(text).width || px * text.length) + 8; cv.height = Math.ceil(px * 1.3)
  g.font = font; g.fillStyle = color; g.textBaseline = 'middle'; g.fillText(text, 4, cv.height / 2)
  const t = new THREE.CanvasTexture(cv); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8
  return { t, aspect: cv.width / cv.height }
}
