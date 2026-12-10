// PR-10 调样页：用仓库里的模型库（twin/library/models.js）和场景拼装（twin/scene.js）原样建场景，
// 外面套一层候选的灯光、地台、分区、管道、状态表达、标签和取景，出效果图给强哥看。不改产品代码。
//
// ?s=air|chiller|auto-air  站（data/*.json 固定快照）
// &t=warm|dark             主题
// &cam=home|close|phone    机位：全景 / 预设近景 / 手机竖屏
// &mode=look|now           look = 目标效果；now = 原样挂现在的 Twin3D.vue（同数据、同机器，做对比）
import '/src/styles/tailwind.css'
import '/src/styles/base.css'
import '/src/styles/chart-tokens.css'
import '/src/styles/themes.css'
import '/src/components/twin/nodes/nodes.css'
import './look.css'
import * as THREE from 'three'
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js'
import { createApp, h, render } from 'vue'
import StateIcon from '/src/components/twin/StateIcon.vue'
import { createLibrary, pipeOD } from '/src/twin/library/models.js'
import { buildScene, roundedPath } from '/src/twin/scene.js'
import { devView, primaryValue, fmtVal, linkFlows, layout2D, stText, MEDIA } from '/src/twin/state.js'
import { derivePlace, nodes2dOf } from './derive-place.js'
import { fromLegacy } from './legacy.js'

const q = new URLSearchParams(location.search)
const STATION = q.get('s') || 'air'
const THEME = q.get('t') || 'warm'
const CAM = q.get('cam') || 'home'
const MODE = q.get('mode') || 'look'
const PHONE = CAM === 'phone'
document.documentElement.dataset.theme = THEME
document.body.classList.add(`lk-${THEME}`, PHONE ? 'lk-phone' : 'lk-desk')
const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim()
const done = (info) => { window.__look = { ready: true, ...info } }

const data = await (await fetch(`/__look/data/${STATION}.json`)).json()

if (MODE === 'now') {
  // 现状：原样挂产品里的 Twin3D（和 Fable 的 shoot3d-harness 一样，只是换成固定快照、真实显卡）
  const Twin3D = (await import('/src/components/twin/Twin3D.vue')).default
  document.body.classList.add('lk-now')
  createApp({ render: () => h('div', { style: 'position:fixed;inset:0;background:var(--ui-background)' }, [h(Twin3D, { layout: data.layout, live: data.live, theme: THEME })]) }).mount('#app')
  setTimeout(() => {
    const S = window.__twin3d?.S
    const i = S?.renderer?.info
    done({ calls: i?.render.calls, tris: i?.render.triangles, issues: S?.plant?.issues?.length })
  }, 4500)
} else {
  await look()
}

// =====================================================================================================
async function look() {
  const dark = THEME === 'dark'
  const P = palette()
  const raw = data.layout
  const layout = raw.version === 1 ? fromLegacy(raw) : structuredClone(raw)
  const live = data.live
  const byId = new Map(layout.devices.map((d) => [d.id, d]))
  const D = live.devices || {}

  // ---------- 模型库：主题色、状态色和 2D 同一套 ----------
  const lib = createLibrary({
    theme: dark ? 'dark' : 'light',
    statusColors: { run: P.good, unload: P.warn, stop: P.off, offline: P.off, alarm: P.crit },
    flowColors: { air: P.air },
  })
  tuneMaterials(lib, P, dark)

  // ---------- 摆位：手写的不动，其余按 2D 推（derivePlace 原型） ----------
  const sizeOf = (d) => {
    const m = lib.create(d.model3d.type, d.model3d.params || {})
    const b = m.userData.lib.bbox, s = b.getSize(new THREE.Vector3()), c = b.getCenter(new THREE.Vector3())
    m.dispose()
    return { w: s.x * 1000, d: s.z * 1000, cx: c.x * 1000, cz: c.z * 1000 }
  }
  const handPlaced = Object.keys(layout.scene?.place || {}).length
  const n2d = nodes2dOf(layout, layout2D)
  const der = derivePlace(layout, n2d, sizeOf)
  layout.scene = { ...(layout.scene || {}), place: { ...der.place, ...(layout.scene?.place || {}) } }
  if (der.floor && !handPlaced) layout.scene.floor = der.floor

  // 管道我们自己画（粗、彩色、带流向），buildScene 只管设备和端口对接
  const allPipes = layout.topology?.pipes || []
  const sceneLayout = { ...layout, topology: { ...(layout.topology || {}), pipes: allPipes.filter((p) => p.kind === 'direct' || p.kind === 'nipple' || p.kind === 'internal') } }
  const plant = buildScene(sceneLayout, lib, { lod: false })

  // 储气罐多进口（PR-10a 要在模型库里补的，这里在外面补出来看效果）
  addTankInlets(plant, allPipes, lib)
  // 串在管上的件（过滤器）、总管、车间管：抬到上游接口的高度，管道直通
  alignInline(plant, allPipes, new Set(Object.keys(der.place)), lib)
  plant.root.updateMatrixWorld(true)

  // ---------- 状态 ----------
  const stOf = (dev) => devView(dev, D[dev.id]).st
  for (const [id, x] of plant.devices) {
    if (x.host) continue
    const dev = byId.get(id), st = stOf(dev), state = D[id]?.state
    x.model.setStatus(st === 'run' ? (state === 'UNLOAD' ? 'unload' : 'run') : st === 'alarm' ? 'alarm' : st === 'offline' ? 'offline' : 'stop')
    if (st === 'nopoint' || st === '') for (const l of x.model.lamps) l.material = P.unlitLamp(lib)
    // 运行件摆个姿态（风扇、联轴器转一点，静帧也看得出不是同一个角度）
    if (st === 'run') x.model.userData.tick?.(0.37)
  }

  // ---------- 场景 ----------
  const host = document.getElementById('app')
  host.innerHTML = '<canvas id="c"></canvas><div id="lbl"><svg id="lead"></svg></div><div id="ui"></div>'
  const W = innerWidth, H = innerHeight
  const renderer = new THREE.WebGLRenderer({ canvas: document.getElementById('c'), antialias: true, alpha: true, preserveDrawingBuffer: true })
  renderer.setPixelRatio(devicePixelRatio)
  renderer.setSize(W, H)
  renderer.outputColorSpace = THREE.SRGBColorSpace
  renderer.toneMapping = THREE.NeutralToneMapping
  renderer.toneMappingExposure = dark ? 1.12 : 1.0
  renderer.shadowMap.enabled = true
  renderer.shadowMap.type = THREE.PCFSoftShadowMap
  const scene = new THREE.Scene()
  const pmrem = new THREE.PMREMGenerator(renderer)
  scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture
  scene.environmentIntensity = dark ? 0.55 : 0.42
  scene.add(plant.root)
  // buildScene 自带的地面 / 网格换成地台
  plant.root.children.filter((o) => o.type === 'GridHelper' || (o.isMesh && o.geometry?.type === 'PlaneGeometry' && o.receiveShadow && !o.userData.id)).forEach((o) => { o.visible = false })

  const boxes = [...plant.devices.values()].filter((x) => !x.host && x.box && !x.box.isEmpty())
  const all = new THREE.Box3(); boxes.forEach((x) => all.union(x.box))
  const sceneH = all.max.y || 2

  // 管道
  const flows = linkFlows(layout, live)
  const pipeInfo = drawPipes(scene, plant, allPipes, layout, flows, P, sceneH)
  for (const b of pipeInfo.boxes) all.union(b)

  // 地台 + 分区
  const zones = zonesOf(layout, plant, n2d)
  drawFloor(scene, all, zones, P, boxes.map((x) => x.box))

  // 告警地环
  for (const [id, x] of plant.devices) if (!x.host && stOf(byId.get(id)) === 'alarm') alarmRing(scene, x.box, P)

  // 灯
  const c = all.getCenter(new THREE.Vector3()), R = all.getSize(new THREE.Vector3()).length() / 2
  scene.add(new THREE.HemisphereLight(dark ? 0xd6e0ec : 0xffffff, dark ? 0x1b222b : 0xd9cfbd, dark ? 1.0 : 0.75))
  const sun = new THREE.DirectionalLight(dark ? 0xf2f5ff : 0xfff6ea, dark ? 1.9 : 2.2)
  sun.position.copy(c).add(new THREE.Vector3(-0.55, 1.15, 0.75).normalize().multiplyScalar(R * 2.2))
  sun.target.position.copy(c)
  sun.castShadow = true
  sun.shadow.mapSize.set(4096, 4096)
  Object.assign(sun.shadow.camera, { left: -R * 1.1, right: R * 1.1, top: R * 1.1, bottom: -R * 1.1, near: R * 0.5, far: R * 4 })
  sun.shadow.bias = -0.0002; sun.shadow.normalBias = 0.025; sun.shadow.radius = 4
  scene.add(sun, sun.target)
  const fill = new THREE.DirectionalLight(dark ? 0x9fb6d6 : 0xe8eef6, dark ? 0.55 : 0.45)
  fill.position.copy(c).add(new THREE.Vector3(0.8, 0.5, -0.4).multiplyScalar(R * 2))
  scene.add(fill)

  // ---------- 机位 ----------
  const camera = new THREE.PerspectiveCamera(PHONE ? 34 : 28, W / H, 0.1, 500)
  const preset = presets(STATION)[CAM]
  const focus = []
  for (const x of boxes) if (!preset.ids || preset.ids.includes(x.d.id)) focus.push(x.box)
  if (!preset.ids) focus.push(...pipeInfo.boxes)
  const ui = PHONE ? { top: 108, bottom: 64, left: 12, right: 12 } : { top: 40, bottom: 72, left: 28, right: 28 }
  fit(camera, focus, preset.dir, W, H, ui, preset.lift ?? 0.1)
  renderer.render(scene, camera)
  renderer.render(scene, camera)

  // ---------- 标签 / 界面 ----------
  const lab = labels(plant, layout, D, camera, W, H, { phone: PHONE, expanded: CAM === 'close', ui })
  chrome(layout, live, plant, P)
  const info = renderer.info
  done({ calls: info.render.calls, tris: info.render.triangles, issues: plant.issues, labels: lab, gpu: gpuName(renderer) })
}

// ---------------------------------------------------------------------------------------------------
function palette() {
  const c = (n, f) => css(n) || f
  const dark = THEME === 'dark'
  const P = {
    good: c('--st-good', '#0ca30c'), warn: c('--st-warn', '#fab219'), crit: c('--st-crit', '#d03b3b'), off: c('--st-off', '#6b747c'),
    air: c('--tw-air', '#3aa7bf'), airEdge: c('--tw-air-edge', '#197d94'), idle: c('--tw-idle', '#d9d1c1'), idleEdge: c('--tw-idle-edge', '#a69c86'),
    flow: c('--tw-flow', '#ffffff'), bg: c('--tw-bg', '#f1ece1'), well: c('--tw-well', '#efe9dc'), line: c('--tw-line', '#b5a98f'),
    dot: c('--tw-dot', '#d5ccb9'), ink: c('--tw-ink', '#2b2620'), muted: c('--tw-muted', '#645d50'), tile: c('--tw-tile', '#fffdf8'),
    media: { chw_s: '#2f86e8', chw_r: '#7db6ee', cw_s: '#e0802a', cw_r: '#e9b07a', water: '#6f8fb3' },
  }
  // 地台：比页面底深一档；分区地块再深一点
  P.platform = new THREE.Color(P.bg).offsetHSL(0, dark ? 0.01 : -0.02, dark ? 0.02 : -0.05)
  P.zone = new THREE.Color(P.bg).offsetHSL(0, dark ? 0.01 : 0.0, dark ? 0.045 : -0.085)
  let unlit = null
  P.unlitLamp = (lib) => unlit || (unlit = new THREE.MeshStandardMaterial({ color: new THREE.Color(lib.mat.body2.color).lerp(new THREE.Color(P.off), 0.4), roughness: 0.6 }))
  return P
}

/** 材质两档（方案 §2.1）：漆面 0.1 / 0.6，不锈钢和管件 0.5 / 0.35；描边调淡；浅色主题机身提亮一点（中性浅灰） */
function tuneMaterials(lib, P, dark) {
  const M = lib.mat
  for (const k of ['body', 'body2', 'func', 'dark', 'plastic', 'plate', 'face', 'duct']) { M[k].metalness = 0.1; M[k].roughness = 0.6 }
  for (const k of ['steel', 'pipe', 'alu']) { M[k].metalness = 0.5; M[k].roughness = 0.35 }
  if (!dark) { M.body.color.set(0xd5d8da); M.body2.color.set(0x7d858c); M.plate.color.set(0xe4e6e7) }
  M.edge.opacity = dark ? 0.16 : 0.28
  M.shadow.opacity = dark ? 0.55 : 0.32
}

// ---------------------------------------------------------------------------------------------------
/** 储气罐补多进口：in1…inN 沿罐身左侧从下往上排开（和 twin_auto.py 生成的端口名一致） */
function addTankInlets(plant, pipes, lib) {
  for (const [id, x] of plant.devices) {
    if (x.host || x.d.model3d?.type !== 'airTank') continue
    const want = [...new Set(pipes.flatMap((p) => [p.pb, p.pa]).filter((e) => e[0] === id && /^in\d+$/.test(e[1])).map((e) => e[1]))].sort()
    if (!want.length) continue
    const base = x.model.ports.in
    const prm = x.model.userData.lib.params
    const R = prm.diameter / 2000, y0 = prm.legHeight / 1000, Ht = prm.height / 1000
    const od = pipeOD(prm.inletDn) / 1000
    want.forEach((name, i) => {
      const y = y0 + Ht * (0.2 + (0.42 * i) / Math.max(1, want.length - 1))
      const len = 0.15
      const nz = new THREE.Mesh(new THREE.CylinderGeometry(od / 2, od / 2, len, 16), lib.mat.pipe)
      nz.rotation.z = Math.PI / 2; nz.position.set(-R - len / 2 + 0.01, y, 0); nz.castShadow = true
      const fl = new THREE.Mesh(new THREE.CylinderGeometry(od * 0.95, od * 0.95, 0.022, 20), lib.mat.steel)
      fl.rotation.z = Math.PI / 2; fl.position.set(-R - len + 0.011, y, 0)
      x.model.add(nz, fl)
      x.model.ports[name] = { name, pos: new THREE.Vector3(-R - len + 0.01, y, 0), dir: new THREE.Vector3(-1, 0, 0), dn: prm.inletDn, medium: 'air' }
    })
    // 原来那个单进口藏起来（多进口的罐不用它）
    if (base) x.model.traverse((o) => { if (o.isMesh && Math.abs(o.position.y * 0.001 - base.pos.y) < 0.02 && o.position.x < 0) o.visible = false })
  }
}

/** 管路上的件（过滤器、总管、车间管）抬到上游接口高度：按管道顺序逐个对齐，管就是直的 */
function alignInline(plant, pipes, derived, lib) {
  const INLINE = new Set(['lineFilter', 'pipe', 'magFlowmeter'])
  const wp = (x, name) => { const p = x.model.ports?.[name]; if (!p) return null; x.holder.updateMatrixWorld(true); return p.pos.clone().applyMatrix4(x.holder.matrixWorld) }
  for (let pass = 0; pass < 3; pass++) for (const p of pipes) {
    const A = plant.devices.get(p.pa[0]), B = plant.devices.get(p.pb[0])
    if (!A || !B || B.host || !derived.has(B.d.id) || !INLINE.has(B.d.model3d?.type)) continue
    const a = wp(A, p.pa[1]), b = wp(B, p.pb[1])
    if (!a || !b) continue
    const dy = a.y - b.y, dz = a.z - b.z
    if (Math.abs(dy) < 1e-4 && Math.abs(dz) < 1e-4) continue
    // 同一行的直通件：z 也对齐（2D 里在一条线上的，3D 里管道是一根直管）
    const sameRow = Math.abs(dz) < 0.9
    B.holder.position.y += dy
    if (sameRow) B.holder.position.z += dz
    B.holder.updateMatrixWorld(true)
    const t = new THREE.Vector3(0, dy, sameRow ? dz : 0)
    B.box.translate(t); B.anchor.add(t)
  }
  // 压力变送器装在总管上（PT-101），车间管末端加一面「到车间」的墙
  for (const [id, x] of plant.devices) {
    if (x.host || x.d.model3d?.type !== 'pipe' || !derived.has(id)) continue
    const pa = x.model.ports.a, pb = x.model.ports.b
    if (x.d.type === 'header' && x.d.has_points) {
      const t = lib.create('pressureTransmitter', { style: 'display' })
      const mid = pa.pos.clone().add(pb.pos).multiplyScalar(0.5)
      t.position.copy(mid).add(new THREE.Vector3(0, pipeOD(x.d.model3d.params.dn) / 2000, 0))
      x.model.add(t)
      x.anchor = new THREE.Vector3().copy(mid).applyMatrix4(x.holder.matrixWorld).add(new THREE.Vector3(0, 0.28, 0))
    }
    if (x.d.type === 'workshop') {
      // 车间不画房子（会抢画面），管道末端一块接墙法兰板 + 标签「用气车间」，同 2D 的车间图块只是个终点
      const end = pb.pos.clone()
      const plate = new THREE.Mesh(new THREE.BoxGeometry(0.03, 0.36, 0.36), lib.mat.body2)
      plate.position.copy(end).add(new THREE.Vector3(0.015, 0, 0)); plate.castShadow = true
      x.model.add(plate)
      x.box.expandByObject(plate)
      x.anchor = end.clone().applyMatrix4(x.holder.matrixWorld).add(new THREE.Vector3(0, 0.3, 0))
    }
  }
}

// ---------------------------------------------------------------------------------------------------
/**
 * 管道（方案 §2.3）：和 2D 同色；最小可见外径 = 场景高度 3%；横平竖直；水平段落进别的设备包围盒就抬到它顶上 300 mm；
 * 有流量 = 管顶一条白色短划线（同 2D 的管内短划线）；流向 = 管顶白色箭头（同 2D 管端箭头），未流动的管箭头是灰的。
 */
function drawPipes(scene, plant, pipes, layout, flows, P, sceneH) {
  const sc = layout.scene || {}
  const out = { boxes: [] }
  const minOD = Math.max(0.06, sceneH * 0.03)
  const obstacles = [...plant.devices.values()].filter((x) => !x.host && x.box && x.d.model3d?.type !== 'pipe')
  const wp = (x, name) => { const p = x?.model.ports?.[name]; if (!p) return null; x.holder.updateMatrixWorld(true); return { pos: p.pos.clone().applyMatrix4(x.holder.matrixWorld), dir: p.dir.clone().transformDirection(x.holder.matrixWorld) } }
  const mats = new Map()
  const matOf = (medium, on) => {
    const k = medium + on
    if (!mats.has(k)) {
      const base = medium === 'air' ? P.air : P.media[medium] || P.air
      const col = on ? new THREE.Color(base) : medium === 'air' ? new THREE.Color(P.idle) : new THREE.Color(P.idle).lerp(new THREE.Color(base), 0.3)
      mats.set(k, new THREE.MeshPhysicalMaterial({ color: col, roughness: 0.34, metalness: 0.05, clearcoat: 0.6, clearcoatRoughness: 0.25 }))
    }
    return mats.get(k)
  }
  const ringMat = new THREE.MeshStandardMaterial({ color: THEME === 'dark' ? 0x8b949c : 0x9aa1a6, metalness: 0.5, roughness: 0.35 })
  const dashTex = (() => {
    const cv = document.createElement('canvas'); cv.width = 64; cv.height = 4
    const g = cv.getContext('2d'); g.fillStyle = '#000'; g.fillRect(0, 0, 64, 4); g.fillStyle = '#fff'; g.fillRect(4, 0, 22, 4)
    const t = new THREE.CanvasTexture(cv); t.wrapS = THREE.RepeatWrapping; return t
  })()
  const arrowGeo = (() => { const s = new THREE.Shape(); s.moveTo(0.5, 0); s.lineTo(-0.5, 0.42); s.lineTo(-0.22, 0); s.lineTo(-0.5, -0.42); s.closePath(); return new THREE.ShapeGeometry(s) })()
  const arrowOn = new THREE.MeshBasicMaterial({ color: P.flow, side: THREE.DoubleSide })
  const arrowOff = new THREE.MeshBasicMaterial({ color: THEME === 'dark' ? 0x6b747c : P.idleEdge, side: THREE.DoubleSide })
  const supMat = new THREE.MeshStandardMaterial({ color: THEME === 'dark' ? 0x5b646c : 0x9b9a94, metalness: 0.3, roughness: 0.6 })

  const hits = (a, b, r, skip) => {
    const seg = new THREE.Box3().setFromPoints([a, b]).expandByScalar(r + 0.04)
    return obstacles.filter((x) => !skip.includes(x) && x.box.intersectsBox(seg))
  }
  /** 画一根管：pts 折线（世界坐标 m），r 半径。flange = 两端加法兰环 */
  function drawRun(pts, r, medium, on, { flange = true, dirs = null } = {}) {
    const curve = roundedPath(pts, Math.max(r * 2.2, 0.08))
    const n = Math.min(400, Math.max(16, Math.round(curve.getLength() / 0.12) + pts.length * 8))
    const tube = new THREE.Mesh(new THREE.TubeGeometry(curve, n, r, 18, false), matOf(medium, on))
    tube.castShadow = true; tube.receiveShadow = true
    scene.add(tube)
    tube.geometry.computeBoundingBox(); out.boxes.push(tube.geometry.boundingBox.clone())
    if (flange && dirs) for (const [pt, d] of [[pts[0], dirs[0]], [pts[pts.length - 1], dirs[1]]]) {
      const ring = new THREE.Mesh(new THREE.CylinderGeometry(r * 1.32, r * 1.32, Math.max(0.02, r * 0.35), 24), ringMat)
      ring.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), d.clone().normalize())
      ring.position.copy(pt).addScaledVector(d, -Math.max(0.01, r * 0.18))
      ring.castShadow = true
      scene.add(ring)
    }
    const cut = Math.max(r * 2.2, 0.08)
    for (let i = 0; i < pts.length - 1; i++) {
      const a = pts[i], b = pts[i + 1]
      const len = a.distanceTo(b)
      if (len < cut * 2 + 0.05) continue
      const d = b.clone().sub(a).normalize()
      const s0 = i === 0 ? a.clone().addScaledVector(d, 0.03) : a.clone().addScaledVector(d, cut)
      const e0 = i === pts.length - 2 ? b.clone().addScaledVector(d, -0.03) : b.clone().addScaledVector(d, -cut)
      const isH = Math.abs(d.y) < 0.5
      // 管顶的白色短划线（只在有流量时，同 2D 管内短划线）
      if (on) {
        const off = isH ? new THREE.Vector3(0, r * 0.985, 0) : new THREE.Vector3(0.42, 0, 0.9).normalize().multiplyScalar(r * 0.985)
        const L = s0.distanceTo(e0)
        const rd = Math.min(0.02, Math.max(0.007, r * 0.13))
        const g = new THREE.CylinderGeometry(rd, rd, L, 8, 1, true)
        const per = Math.min(0.55, Math.max(0.14, r * 4.2))
        const uv = g.attributes.uv
        for (let k = 0; k < uv.count; k++) uv.setXY(k, uv.getY(k) * L / per, 0.5)
        const m = new THREE.MeshBasicMaterial({ color: P.flow, alphaMap: dashTex, transparent: true, depthWrite: false, opacity: 0.95 })
        const dash = new THREE.Mesh(g, m)
        dash.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), d)
        dash.position.copy(s0).add(e0).multiplyScalar(0.5).add(off)
        scene.add(dash)
      }
      // 箭头：水平段，每 2.6 m 一个，至少一个（靠近下游端，像 2D 的管端箭头）
      if (isH && len > r * 8) {
        const k = Math.max(1, Math.floor(len / 2.6))
        for (let j = 1; j <= k; j++) {
          const f = k === 1 ? 0.7 : j / (k + 1)
          const pos = a.clone().lerp(b, f)
          const ar = new THREE.Mesh(arrowGeo, on ? arrowOn : arrowOff)
          const sz = Math.max(0.09, r * 1.7)
          ar.scale.set(sz, sz, 1)
          ar.rotation.set(-Math.PI / 2, 0, Math.atan2(-d.z, d.x))
          ar.position.copy(pos).add(new THREE.Vector3(0, r + 0.006, 0))
          ar.renderOrder = 2
          scene.add(ar)
        }
      }
      // 架空水平段的落地支架（每 2.4 m 一个，落点在设备里就跳过）
      if (isH && a.y - r > 0.45 && len > 1.6) {
        const k = Math.max(1, Math.floor(len / 4.2))
        for (let j = 1; j <= k; j++) {
          const pos = a.clone().lerp(b, j / (k + 1))
          const foot = new THREE.Box3(new THREE.Vector3(pos.x - 0.2, 0, pos.z - 0.2), new THREE.Vector3(pos.x + 0.2, pos.y, pos.z + 0.2))
          if (obstacles.some((x) => x.box.intersectsBox(foot))) continue
          if (posts.some((q) => Math.hypot(q.x - pos.x, q.z - pos.z) < 1.6)) continue
          posts.push(pos)
          const hgt = pos.y - r
          const post = new THREE.Mesh(new THREE.BoxGeometry(0.05, hgt, 0.05), supMat)
          post.position.set(pos.x, hgt / 2, pos.z); post.castShadow = true
          const along = Math.abs(d.x) > 0.5
          const cradle = new THREE.Mesh(new THREE.BoxGeometry(along ? 0.05 : r * 3, 0.04, along ? r * 3 : 0.05), supMat)
          cradle.position.set(pos.x, hgt - 0.02, pos.z)
          const plate = new THREE.Mesh(new THREE.BoxGeometry(0.18, 0.015, 0.18), supMat)
          plate.position.set(pos.x, 0.0075, pos.z)
          scene.add(post, cradle, plate)
        }
      }
    }
  }
  out.drawRun = drawRun
  const laid = []
  const overlapRun = (q, a, b, r) => {
    if (Math.abs(q.a.y - a.y) > q.r + r + 0.02 || a.distanceTo(b) < 1e-3) return false
    const ax = Math.abs(a.x - b.x) > 1e-3, qx = Math.abs(q.a.x - q.b.x) > 1e-3
    if (ax !== qx) return false
    const [u, v] = ax ? ['x', 'z'] : ['z', 'x']
    if (Math.abs(a[v] - q.a[v]) > q.r + r + 0.02) return false
    const lo = Math.max(Math.min(a[u], b[u]), Math.min(q.a[u], q.b[u])), hi = Math.min(Math.max(a[u], b[u]), Math.max(q.a[u], q.b[u]))
    return hi - lo > 0.05
  }
  var posts = []

  for (const p of pipes) {
    if (p.kind === 'internal' || p.kind === 'direct' || p.kind === 'nipple') continue
    const A = plant.devices.get(p.pa[0]), B = plant.devices.get(p.pb[0])
    const PA = wp(A, p.pa[1]), PB = wp(B, p.pb[1])
    if (!PA || !PB) { plant.issues.push(`管路 ${p.id}：端点没有 3D 接口`); continue }
    const r0 = (pipeOD(p.dn || sc.pipes?.[p.id]?.dn || 50) / 2000)
    const ins = p.medium === 'chw_s' || p.medium === 'chw_r'
    const r = Math.max(minOD / 2, r0 + (ins ? 0.05 : 0))
    const lead = Math.max(0.15, r * 2.4)
    const a1 = PA.pos.clone().addScaledVector(PA.dir, lead), b1 = PB.pos.clone().addScaledVector(PB.dir, lead)
    const ov = sc.pipes?.[p.id] || {}
    const rack = ov.y ?? sc.rack?.[p.medium] ?? sc.rack?.default
    let best = null
    for (const order of ov.order ? [ov.order] : ['zx', 'xz']) {
      let Hy = rack != null ? rack / 1000 : Math.max(a1.y, b1.y)
      for (let k = 0; k < 6; k++) {
        const m1 = new THREE.Vector3(a1.x, Hy, a1.z), m3 = new THREE.Vector3(b1.x, Hy, b1.z)
        const m2 = order === 'zx' ? new THREE.Vector3(a1.x, Hy, b1.z) : new THREE.Vector3(b1.x, Hy, a1.z)
        const hit = [...hits(m1, m2, r, [A, B]), ...hits(m2, m3, r, [A, B])]
        // 和已画的水平管重叠（同一标高、同一条线上）：再抬一层，并排不打架（避免两根管叠在一起闪面）
        if (!hit.length && laid.some((q) => overlapRun(q, m1, m2, r) || overlapRun(q, m2, m3, r))) { Hy += r * 2 + 0.08; continue }
        if (!hit.length) { if (!best || Hy < best.Hy - 1e-3) best = { Hy, pts: [PA.pos, a1, m1, m2, m3, b1, PB.pos] }; break }
        Hy = Math.max(...hit.map((x) => x.box.max.y)) + 0.3 + r
      }
    }
    if (!best) { const Hy = Math.max(a1.y, b1.y); best = { Hy, pts: [PA.pos, a1, new THREE.Vector3(a1.x, Hy, a1.z), new THREE.Vector3(a1.x, Hy, b1.z), new THREE.Vector3(b1.x, Hy, b1.z), b1, PB.pos] } }
    const on = !!flows.get(`${p.a[0]}>${p.b[0]}`)
    const sp = simplify(best.pts)
    for (let i = 0; i < sp.length - 1; i++) if (Math.abs(sp[i].y - sp[i + 1].y) < 1e-3) laid.push({ a: sp[i], b: sp[i + 1], r })
    drawRun(sp, r, p.medium || 'air', on, { dirs: [PA.dir.clone().negate(), PB.dir.clone().negate()] })
  }
  // 管道形式的设备（总管、车间进气管）：库里的管身换成同一种彩色管，接口法兰保留
  for (const x of plant.devices.values()) {
    if (x.host || x.d.model3d?.type !== 'pipe') continue
    const a = wp(x, 'a'), b = wp(x, 'b')
    const r = Math.max(minOD / 2, pipeOD(x.d.model3d.params?.dn || 50) / 2000)
    const on = [...flows].some(([k, v]) => v && k.split('>').includes(x.d.id))
    x.model.traverse((o) => { if (o.isMesh && o.userData.flowMedium) o.visible = false })
    drawRun([a.pos, b.pos], r, x.d.model3d.params?.medium || 'air', on, { flange: false })
  }
  return out
}
function simplify(pts) {
  const o = []
  for (const p of pts) { if (!o.length || o[o.length - 1].distanceTo(p) > 1e-3) o.push(p.clone()) }
  for (let i = o.length - 2; i > 0; i--) {
    const a = o[i - 1], b = o[i], c = o[i + 1]
    const u = b.clone().sub(a).normalize(), v = c.clone().sub(b).normalize()
    if (u.dot(v) > 0.9999) o.splice(i, 1)
  }
  return o
}

// ---------------------------------------------------------------------------------------------------
/** 分区：2D 的区域框（view2d.areas）→ 框里设备的 3D 包围盒；没有区域框的空压站给一个「空压机区」 */
function zonesOf(layout, plant, n2d) {
  const out = []
  const boxOf = (ids) => { const b = new THREE.Box3(); for (const id of ids) { const x = plant.devices.get(id); if (x?.box && !x.host) b.union(x.box) } return b }
  const areas = layout.view2d?.areas
  if (areas?.length) {
    for (const a of areas) {
      const [x, y, w, h] = a.rect
      const ids = [...n2d].filter(([, n]) => n.x >= x && n.x <= x + w && n.y >= y && n.y <= y + h).map(([id]) => id)
      const b = boxOf(ids)
      if (!b.isEmpty()) out.push({ label: a.label, box: b })
    }
  } else {
    const comp = layout.devices.filter((d) => d.type === 'compressor').map((d) => d.id)
    if (comp.length > 1) out.push({ label: '空压机区', box: boxOf(comp) })
    const treat = layout.devices.filter((d) => ['filter', 'dryer'].includes(d.type)).map((d) => d.id)
    if (treat.length > 1) out.push({ label: '后处理区', box: boxOf(treat) })
  }
  return out
}

function roundRect(w, h, r) {
  const s = new THREE.Shape(), x = -w / 2, y = -h / 2
  s.moveTo(x + r, y); s.lineTo(x + w - r, y); s.quadraticCurveTo(x + w, y, x + w, y + r); s.lineTo(x + w, y + h - r)
  s.quadraticCurveTo(x + w, y + h, x + w - r, y + h); s.lineTo(x + r, y + h); s.quadraticCurveTo(x, y + h, x, y + h - r)
  s.lineTo(x, y + r); s.quadraticCurveTo(x, y, x + r, y)
  return s
}
function textTex(text, color, px = 64) {
  const cv = document.createElement('canvas'), g = cv.getContext('2d')
  const font = `600 ${px}px "PingFang SC","Inter",system-ui,sans-serif`
  g.font = font
  cv.width = Math.ceil(g.measureText(text).width) + 8; cv.height = Math.ceil(px * 1.3)
  g.font = font; g.fillStyle = color; g.textBaseline = 'middle'; g.fillText(text, 4, cv.height / 2)
  const t = new THREE.CanvasTexture(cv); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8
  return { t, aspect: cv.width / cv.height }
}
function drawFloor(scene, all, zones, P, devBoxes = []) {
  const dark = THEME === 'dark'
  const s = all.getSize(new THREE.Vector3()), c = all.getCenter(new THREE.Vector3())
  const m = Math.max(1.6, Math.max(s.x, s.z) * 0.08)
  const w = s.x + m * 2, d = s.z + m * 2
  const geo = new THREE.ExtrudeGeometry(roundRect(w, d, Math.min(1.2, m)), { depth: 0.14, bevelEnabled: true, bevelSize: 0.05, bevelThickness: 0.05, bevelSegments: 3, curveSegments: 10 })
  // 点阵（同 2D 画布的点底）
  const cv = document.createElement('canvas'); cv.width = cv.height = 64
  const g = cv.getContext('2d'); g.fillStyle = '#' + P.platform.getHexString(); g.fillRect(0, 0, 64, 64)
  g.fillStyle = new THREE.Color(P.platform).lerp(new THREE.Color(P.dot), dark ? 0.75 : 0.9).getStyle(); g.beginPath(); g.arc(32, 32, 2.4, 0, Math.PI * 2); g.fill()
  const tex = new THREE.CanvasTexture(cv); tex.wrapS = tex.wrapT = THREE.RepeatWrapping; tex.repeat.set(1 / 0.75, 1 / 0.75); tex.colorSpace = THREE.SRGBColorSpace; tex.anisotropy = 8
  const top = new THREE.MeshStandardMaterial({ map: tex, roughness: 0.92, metalness: 0 })
  const side = new THREE.MeshStandardMaterial({ color: new THREE.Color(P.platform).offsetHSL(0, 0, dark ? -0.02 : -0.08), roughness: 0.9 })
  const slab = new THREE.Mesh(geo, [top, side])
  slab.rotation.x = -Math.PI / 2; slab.position.set(c.x, -0.19, c.z)
  slab.receiveShadow = true
  scene.add(slab)
  // 分区地块：圆角、虚线边（同 2D 区域框），标题写在地块前沿左侧
  for (const z of zones) {
    const zs = z.box.getSize(new THREE.Vector3()), zc = z.box.getCenter(new THREE.Vector3())
    const zw = zs.x + 1.1, zd = zs.z + 1.4
    const tile = new THREE.Mesh(new THREE.ShapeGeometry(roundRect(zw, zd, 0.35), 8), new THREE.MeshStandardMaterial({ color: P.zone, roughness: 0.95, transparent: true, opacity: dark ? 0.9 : 0.75 }))
    tile.rotation.x = -Math.PI / 2; tile.position.set(zc.x, 0.003, zc.z + 0.15); tile.receiveShadow = true
    scene.add(tile)
    const edge = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(roundRect(zw, zd, 0.35).getPoints(10).map((p) => new THREE.Vector3(p.x, p.y, 0))), new THREE.LineDashedMaterial({ color: P.line, dashSize: 0.22, gapSize: 0.16, transparent: true, opacity: dark ? 0.7 : 0.85 }))
    edge.computeLineDistances(); edge.rotation.x = -Math.PI / 2; edge.position.copy(tile.position).setY(0.006)
    scene.add(edge)
    const { t, aspect } = textTex(z.label, P.muted)
    const th = Math.min(0.6, Math.max(0.42, zw * 0.07))
    const lbl = new THREE.Mesh(new THREE.PlaneGeometry(th * aspect, th), new THREE.MeshBasicMaterial({ map: t, transparent: true, depthWrite: false }))
    lbl.rotation.x = -Math.PI / 2
    const lw = th * aspect, fz = zc.z + 0.15 + zd / 2 - 0.25 - th / 2, bz = zc.z + 0.15 - zd / 2 + 0.25 + th / 2
    const cands = [[zc.x - zw / 2 + 0.3 + lw / 2, fz], [zc.x + zw / 2 - 0.3 - lw / 2, fz], [zc.x - zw / 2 + 0.3 + lw / 2, bz]]
    const free = cands.find(([x, zz]) => !devBoxes.some((b) => b.min.x < x + lw / 2 && b.max.x > x - lw / 2 && b.min.z < zz + th && b.max.z > zz - th)) || cands[0]
    lbl.position.set(free[0], 0.008, free[1])
    scene.add(lbl)
  }
}
function alarmRing(scene, box, P) {
  const s = box.getSize(new THREE.Vector3()), c = box.getCenter(new THREE.Vector3())
  const r = Math.max(s.x, s.z) * 0.56 + 0.15
  const ring = new THREE.Mesh(new THREE.RingGeometry(r - Math.max(0.05, r * 0.035), r, 96), new THREE.MeshBasicMaterial({ color: P.crit, transparent: true, opacity: 0.8, depthWrite: false }))
  ring.rotation.x = -Math.PI / 2; ring.position.set(c.x, 0.01, c.z)
  const cv = document.createElement('canvas'); cv.width = cv.height = 128
  const g = cv.getContext('2d'), gr = g.createRadialGradient(64, 64, 10, 64, 64, 64)
  const col = new THREE.Color(P.crit)
  gr.addColorStop(0, `rgba(${col.r * 255 | 0},${col.g * 255 | 0},${col.b * 255 | 0},0)`); gr.addColorStop(0.72, `rgba(${col.r * 255 | 0},${col.g * 255 | 0},${col.b * 255 | 0},0.05)`); gr.addColorStop(0.97, `rgba(${col.r * 255 | 0},${col.g * 255 | 0},${col.b * 255 | 0},0.38)`); gr.addColorStop(1, 'rgba(0,0,0,0)')
  g.fillStyle = gr; g.fillRect(0, 0, 128, 128)
  const t = new THREE.CanvasTexture(cv)
  const glow = new THREE.Mesh(new THREE.CircleGeometry(r * 1.02, 72), new THREE.MeshBasicMaterial({ map: t, transparent: true, depthWrite: false }))
  glow.rotation.x = -Math.PI / 2; glow.position.set(c.x, 0.008, c.z)
  scene.add(glow, ring)
}

// ---------------------------------------------------------------------------------------------------
/** 预设机位。dir = 从目标指向相机；ids = 近景要框进来的设备 */
function presets(s) {
  const P = {
    air: { home: { dir: [0.7, 0.85, 1] }, close: { dir: [0.62, 0.62, 1], ids: ['c1', 'c2', 'c3', 'v1'], lift: 0.06, name: '空压机组' }, phone: { dir: [1, 1.35, 0.42], lift: 0.04 } },
    'auto-air': { home: { dir: [0.62, 0.85, 1] }, close: { dir: [0.6, 0.6, 1], ids: ['c1', 'c2', 'c3', 'v1'], name: '空压机组' }, phone: { dir: [1, 1.35, 0.42] } },
    chiller: { home: { dir: [0.3, 0.86, 1] }, close: { dir: [0.35, 0.72, 1], ids: ['ch1', 'ch2', 'chwp1', 'chwp2', 'cwp1', 'cwp2'], lift: 0.05, name: '冷水机组' }, phone: { dir: [1, 1.5, 0.3], lift: 0.03 } },
  }
  const o = P[s]
  for (const k in o) o[k].dir = new THREE.Vector3(...o[k].dir).normalize()
  return o
}
/** 取景：包围盒 8 个角落进「可见区」（扣掉上下界面），平移让内容居中；lift = 内容整体往下压一点给标签留头顶空间 */
function fit(camera, list, dir, W, H, ui, lift) {
  // 每个设备 / 管道包围盒各自的角点（不用总包围盒：细长斜放的站，总盒子的空角会把画面撑空）
  const box = new THREE.Box3(); list.forEach((b) => box.union(b))
  const target = box.getCenter(new THREE.Vector3())
  const corners = []
  for (const b of list) for (const x of [b.min.x, b.max.x]) for (const y of [b.min.y, b.max.y]) for (const z of [b.min.z, b.max.z]) corners.push(new THREE.Vector3(x, y, z))
  // 可见区（NDC）
  const vx0 = -1 + (2 * ui.left) / W, vx1 = 1 - (2 * ui.right) / W, vy0 = -1 + (2 * ui.bottom) / H, vy1 = 1 - (2 * ui.top) / H
  const vcx = (vx0 + vx1) / 2, vcy = (vy0 + vy1) / 2 - lift, hw = (vx1 - vx0) / 2, hh = (vy1 - vy0) / 2
  const ext = (dist) => {
    camera.position.copy(target).addScaledVector(dir, dist); camera.lookAt(target); camera.updateMatrixWorld(); camera.updateProjectionMatrix()
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity
    for (const c of corners) { const p = c.clone().project(camera); x0 = Math.min(x0, p.x); x1 = Math.max(x1, p.x); y0 = Math.min(y0, p.y); y1 = Math.max(y1, p.y) }
    return { x0, x1, y0, y1 }
  }
  let dist = box.getSize(new THREE.Vector3()).length() * 1.5
  for (let it = 0; it < 4; it++) {
    let lo = 0.5, hi = dist * 4
    for (let i = 0; i < 40; i++) {
      const mid = (lo + hi) / 2, e = ext(mid)
      const k = Math.max((e.x1 - e.x0) / 2 / hw, (e.y1 - e.y0) / 2 / hh)
      if (k > 1) lo = mid; else hi = mid
    }
    dist = hi
    const e = ext(dist)
    const dx = (e.x0 + e.x1) / 2 - vcx, dy = (e.y0 + e.y1) / 2 - vcy
    // NDC 偏移 → 世界平移（按目标处的视锥半宽 / 半高）
    const halfH = Math.tan((camera.fov * Math.PI) / 360) * dist, halfW = halfH * camera.aspect
    const right = new THREE.Vector3().setFromMatrixColumn(camera.matrixWorld, 0), up = new THREE.Vector3().setFromMatrixColumn(camera.matrixWorld, 1)
    target.addScaledVector(right, dx * halfW).addScaledVector(up, dy * halfH)
  }
  ext(dist)
}

// ---------------------------------------------------------------------------------------------------
/** 标签（方案 §2.5）：PR-5b 卡片样式；图标直接用 2D 的 StateIcon.vue。屏幕空间贪心避让 */
function labels(plant, layout, D, camera, W, H, { phone, expanded, ui }) {
  const layer = document.getElementById('lbl'), svg = document.getElementById('lead')
  svg.setAttribute('width', W); svg.setAttribute('height', H)
  const MAIN = { compressor: 3, chiller: 3, tower: 3, pump: 2, tank: 2, dryer: 1, header: 1, water_header: 1, workshop: 0, filter: 0, controller: 0, sensor: 0, zone: 1, panel: 0 }
  const items = []
  for (const [id, x] of plant.devices) {
    if (x.host || !x.anchor) continue
    const dev = x.d, d = D[id], v = devView(dev, d), st = v.st
    const pv = primaryValue(dev, d)
    const alarm = d?.alarm
    let val = null, unit = '', note = ''
    if (st === 'stop') note = '停机'
    else if (st === 'unknown') note = '状态未知'
    else if (st === 'offline') note = '离线'
    else if (pv) { val = fmtVal(pv); unit = pv.unit || '' }
    if (st === 'nopoint' && expanded) note = '无测点'
    const pri = (alarm ? 100 : 0) + (MAIN[dev.type] ?? 0) * 10 + (val ? 5 : 0) + (st === 'unknown' ? 4 : 0)
    items.push({ id, dev, st, val, unit, note, alarm, pri, anchor: x.anchor, label: v.label })
  }
  items.sort((a, b) => b.pri - a.pri)
  const shown = phone ? items.filter((i) => i.alarm || (MAIN[i.dev.type] ?? 0) >= 2 || i.val).slice(0, 8) : items
  const placed = []
  const anchors = shown.map((i) => i.anchor.clone().project(camera)).map((p) => ({ x: (p.x + 1) / 2 * W, y: (1 - p.y) / 2 * H }))
  const ov = (a, b) => a.x < b.x + b.w + 4 && b.x < a.x + a.w + 4 && a.y < b.y + b.h + 3 && b.y < a.y + a.h + 3
  shown.forEach((it, k) => {
    const el = document.createElement('div')
    el.className = `lk-lb st-${it.st}${it.alarm ? ' lk-al' : ''}${phone ? ' lk-sm' : ''}`
    const icon = document.createElement('span'); icon.className = 'lk-ic'
    const tag = it.dev.tag || it.dev.name
    const row = document.createElement('div'); row.className = 'lk-row'; el.appendChild(row)
    row.appendChild(icon)
    if (it.st) render(h('svg', { viewBox: '-6 -6 12 12', width: phone ? 12 : 14, height: phone ? 12 : 14 }, [h(StateIcon, { st: it.alarm ? undefined : it.st, sev: it.alarm?.severity })]), icon)
    else icon.remove()
    const t = document.createElement('span'); t.className = 'lk-tag'; t.textContent = tag; row.appendChild(t)
    if (it.val != null) { const v = document.createElement('span'); v.className = 'lk-val'; v.innerHTML = `${it.val}<small>${it.unit}</small>`; row.appendChild(v) }
    else if (it.note) { const v = document.createElement('span'); v.className = 'lk-note'; v.textContent = it.note; row.appendChild(v) }
    if (it.alarm || (expanded && !phone && (MAIN[it.dev.type] ?? 0) >= 1)) {
      const v = document.createElement('div'); v.className = 'lk-sub'
      v.textContent = it.alarm ? `${it.label} · ${it.alarm.title}` : `${it.dev.name}${it.label && !it.note && it.st !== 'meas' ? ' · ' + stText(it.label) : ''}`
      el.appendChild(v)
    }
    layer.appendChild(el)
    const w = el.offsetWidth, hgt = el.offsetHeight
    const a = anchors[k]
    let best = null
    const stems = phone ? [10, 24, 38, 52] : [14, 30, 46, 62, 78, 96]
    const shifts = [0, -0.5, 0.5, -1, 1, -1.5, 1.5]
    outer: for (const s of stems) for (const f of shifts) {
      const r = { x: a.x - w / 2 + f * w * 0.6, y: a.y - s - hgt, w, h: hgt }
      if (r.x < ui.left || r.x + w > W - ui.right || r.y < (phone ? ui.top : 6) || r.y + hgt > H - ui.bottom) continue
      if (placed.some((p) => ov(r, p))) continue
      best = { ...r, s }; break outer
    }
    if (!best) { el.remove(); return }
    placed.push(best)
    el.style.left = best.x + 'px'; el.style.top = best.y + 'px'
    // 引线 + 锚点
    const ln = document.createElementNS('http://www.w3.org/2000/svg', 'path')
    const bx = Math.min(Math.max(a.x, best.x + 10), best.x + w - 10)
    ln.setAttribute('d', `M${a.x},${a.y} L${bx},${best.y + hgt}`)
    ln.setAttribute('class', `lk-ln${it.alarm ? ' lk-ln-al' : ''}`)
    const dot = document.createElementNS('http://www.w3.org/2000/svg', 'circle')
    dot.setAttribute('cx', a.x); dot.setAttribute('cy', a.y); dot.setAttribute('r', 2.4); dot.setAttribute('class', 'lk-dot')
    svg.append(ln, dot)
  })
  return placed.length
}

/** 画面上的界面：桌面 = 左下图例 + 右下视角按钮；手机 = 顶部标题 + 2D / 3D 切换（方案 Q2：手机默认 2D，3D 是按钮） */
function chrome(layout, live, plant, P) {
  const ui = document.getElementById('ui')
  const media = [...new Set((layout.topology?.pipes || []).map((p) => p.medium || 'air'))]
  const ST = [['run', '运行'], ['stop', '停机'], ['alarm', '告警'], ['offline', '离线'], ['nopoint', '无测点'], ['unknown', '状态未知']]
  const legend = document.createElement('div'); legend.className = 'lk-legend'
  for (const [s, t] of ST) {
    const e = document.createElement('span'); const i = document.createElement('i'); e.appendChild(i)
    render(h('svg', { viewBox: '-6 -6 12 12', width: 12, height: 12 }, [h(StateIcon, { st: s })]), i)
    e.append(t); legend.appendChild(e)
  }
  const sep = document.createElement('b'); legend.appendChild(sep)
  for (const m of media) {
    const e = document.createElement('span'); e.innerHTML = `<i class="lk-pipe" style="background:${m === 'air' ? P.air : P.media[m]}"></i>${MEDIA[m] || m}`; legend.appendChild(e)
  }
  const idle = document.createElement('span'); idle.innerHTML = `<i class="lk-pipe" style="background:${P.idle}"></i>未流动`; legend.appendChild(idle)
  if (!PHONE) { const n = document.createElement('span'); n.className = 'lk-mut'; n.textContent = '管顶白色短划线 = 有流量，箭头 = 流向（示意）'; legend.appendChild(n) }
  ui.appendChild(legend)

  const pr = presets(STATION)
  const views = STATION === 'chiller' ? (layout.scene?.shots || []).filter((s) => s.title).map((s) => s.title) : ['空压机组', '后处理']
  const vb = document.createElement('div'); vb.className = 'lk-views'
  const cur = CAM === 'close' ? pr.close.name : '全景'
  for (const t of ['全景', ...views.slice(0, PHONE ? 2 : 4)]) { const b = document.createElement('button'); b.textContent = t; if (t === cur) b.className = 'on'; vb.appendChild(b) }
  const home = document.createElement('button'); home.className = 'lk-home'; home.title = '回到默认'; home.innerHTML = '<svg viewBox="0 0 16 16" width="14" height="14"><path d="M3 7.5 8 3l5 4.5M4.5 6.5V13h7V6.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/></svg>'
  vb.appendChild(home)
  ui.appendChild(vb)

  if (PHONE) {
    const top = document.createElement('div'); top.className = 'lk-ptop'
    const name = layout.title?.split('·')[0]?.trim() || { air: '1 号空压站', chiller: '1 号冷站', 'auto-air': '空压站' }[STATION]
    top.innerHTML = `<div><b>${STATION === 'chiller' ? '1 号冷站' : name}</b><small>工艺图</small></div><div class="lk-seg"><button>2D</button><button class="on">3D</button></div>`
    ui.appendChild(top)
  }
}

function gpuName(renderer) {
  const gl = renderer.getContext(), e = gl.getExtension('WEBGL_debug_renderer_info')
  return e ? gl.getParameter(e.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER)
}
