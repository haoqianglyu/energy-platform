<script setup>
// 3D 孪生（Three.js），和 2D 共用 layout / live。所有站走通用模型库（twin/library + twin/scene.js）：旧格式先经 twin/legacy3d.js 转换，
// 没手写摆位的设备按 2D 坐标推（twin/place3d.js）。旧套件 twin/models3d.js 只在旧格式转换出错时回退用（登录页也用它）。
// 按 fable-review-impl-v1 第 3、6、7、8 条和 codex-review-v1 第 8、12 条：
// - 取景：按全站包围盒自动取景，留 9% 安全边，并扣掉被 KPI 条 / 图例 / 侧边栏遮住的区域（props.insets）。
//   做法是 camera.setViewOffset 把投影中心移到「可见区域」中心，再二分求距离让包围盒 8 个角都落在可见区域内。
// - 标签：自己的 DOM 层（不用 CSS2DRenderer），每帧屏幕空间避让：按优先级逐个放，和已放的重叠就上移 / 左右错开，
//   离锚点远时画引线。远景只显示位号 + 状态点，靠近、选中或有告警才展开读数。
// - 选中：镜头飞到该设备，并把它放到侧边栏没挡住的那一半；选中态用白色描边 + 白地环（不占蓝）。
// - 巡航（展示模式）：全景 → 空压机组 → 储气罐压力带 → 告警点，每镜停留 + 一行字幕（emit('shot')）；
//   手动拖动后暂停 20 s；出现警告 / 严重告警时直接切到告警镜头。
// - 资源：所有 geometry / material / texture 经 kit 登记，重建 / 卸载时 kit.dispose() 统一释放。
// - 降级：整个初始化 / 建场景包在 try 里，任何异常、WebGL context 丢失都清理并 emit('error')，由页面切 2D。
import { ref, computed, watch, onMounted, onBeforeUnmount, markRaw } from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { nameOf, estMark } from './nodes/common.js'
import { bandFull, linkFlows, view, devView, mapView, stText, layout2D, primaryValue, fmtVal, SEV_RANK, SEV_NAME } from '../../twin/state.js'
import { viewsOf, shownOf } from '../../twin/views3d.js'
import { createKit, buildPlant, tankGauge, GAUGE_FULL_PX } from '../../twin/models3d.js'
import { createLibrary } from '../../twin/library/models.js'
import { buildScene, libStatusOf, derivedView } from '../../twin/scene.js'
import { nodes2dOf } from '../../twin/place3d.js'
import { shouldSwitch } from '../../twin/framing.js'
import { fromLegacy } from '../../twin/legacy3d.js'
import { stateIconSvg } from './stateIconSvg.js'
import { kindShort, simStation } from '../../twin/sim.js'
import { cssVar } from '../../format.js'
import { buildStage, qualityOf } from '../../twin/stage3d.js'

const props = defineProps({
  layout: Object, live: Object, selected: String, theme: String,
  cruise: { type: Boolean, default: false },
  insets: { type: Object, default: () => ({ top: 0, right: 0, bottom: 0, left: 0 }) },
  quality: { type: Object, default: null },   // stage3d.js qualityOf 的结果；不给 = 桌面高档
  views: { type: Boolean, default: false },   // 底部的视角按钮（看板卡片里给，展示模式有巡航不给）
})
const isJoint = (id) => props.layout?.devices?.find((d) => d.id === id)?.type === 'joint'   // 管接头：3D 里点不中、没有标签
const emit = defineEmits(['select', 'error', 'shot', 'slow'])
const Q = () => props.quality || qualityOf({ dpr: window.devicePixelRatio || 1 })
const host = ref(null)
const labelLayer = ref(null)
const leaderSvg = ref(null)

const S = markRaw({
  renderer: null, scene: null, camera: null, controls: null, kit: null, plant: null, raf: 0, clock: new THREE.Clock(),
  ro: null, pick: [], tanks: [], halos: new Map(), rings: new Map(), selRing: null, colors: {}, labels: new Map(), offset: { x: 0, y: 0 },
  fly: null, idleUntil: 0, shot: -1, shotUntil: 0, shotList: [], lastWorst: 0, running: false, failed: false, W: 1, H: 1,
  v2: false, lib: null, gaugeKit: null, boxes: new Map(), shotTargets: null, perf: { t: 0, n: 0, calm: 0 },
})
const HOLD_MS = 8000, IDLE_MS = 20000

// 颜色变量从画布容器上取（继承根上的）：管理平台里看板 token（--q-flow / --sel 等）只补在 .twin-host 容器内（admin/twin-host.css），根上没有
const hostVar = (n) => (host.value && getComputedStyle(host.value).getPropertyValue(n).trim()) || cssVar(n)
function colors() {
  const c = (n, f) => new THREE.Color(hostVar(n) || f)
  return {
    good: c('--st-good', '#0ca30c'), warn: c('--st-warn', '#fab219'), crit: c('--st-crit', '#d03b3b'), off: c('--st-off', '#6b747c'),
    unknown: c('--st-off', '#6b747c'), none: c('--st-off', '#6b747c'), neutral: c('--ink-2', '#a3abb3'), info: c('--st-info', '#8d98a5'),
    sel: c('--sel', '#ffffff'), flow: hostVar('--q-flow') || '#1a9e93', air: hostVar('--tw-air') || '#3aa7bf',
  }
}
const isDark = () => props.theme === 'dark'

function fail(e) {
  if (S.failed) return
  S.failed = true
  console.warn('[twin3d]', e?.message || e)
  dispose()
  emit('error', e)
}

// ---------------- 场景 ----------------
function build() {
  if (!S.scene || !props.layout) return
  try {
    clearPlant()
    S.colors = colors()
    // 旧格式（version 1）也转成模型库路径（组态孪生图-3D方案 §2.2）；转出来建场景出错时才回到旧套件路径
    S.v2 = true
    try { return buildV2() } catch (e) {
      if (props.layout.scene) throw e
      console.warn('[twin3d] 旧格式转模型库失败，用旧套件', e?.message || e)
      clearPlant(); S.v2 = false
    }
    S.kit = createKit({ dark: isDark(), flowColor: S.colors.flow })
    S.renderer.shadowMap.autoUpdate = true   // 旧套件路径照旧每帧画阴影（只在模型库转换失败时走到）
    S.camera.near = 0.1; S.camera.far = 300; S.camera.updateProjectionMatrix()
    S.controls.minDistance = 2.5; S.controls.maxDistance = 70
    Object.assign(S.sun.shadow.camera, { left: -16, right: 16, top: 12, bottom: -12, near: 1, far: 45 })
    S.sun.shadow.camera.updateProjectionMatrix(); S.sun.shadow.bias = -0.0004; S.sun.shadow.normalBias = 0
    if (S.scene.fog) { S.scene.fog.near = 40; S.scene.fog.far = 95 }
    const plant = S.plant = buildPlant(props.layout, S.kit)
    S.sun.target.position.copy(plant.center); S.sun.position.set(plant.center.x - 5, 16, plant.center.z + 10)
    S.scene.add(plant.root)
    S.pick = []
    plant.root.traverse((o) => { if (o.isMesh && o.userData.id && !o.userData.isOutline && !isJoint(o.userData.id)) S.pick.push(o) })
    // 储气罐悬浮刻度牌（有压力测点 + 压力带）
    S.tanks = []
    for (const [id, x] of plant.devices) {
      if (x.d.type !== 'tank' || !x.d.has_points || !bandFull(x.d.band)) continue
      const g = tankGauge(S.kit, x.d.band, { title: `${nameOf(x.d)} 罐压` })
      const gw = 2.1 * g.aspect
      g.sprite.scale.set(gw, 2.1, 1)
      g.sprite.position.set(x.p.x + x.size[0] / 2 + 0.3 + gw / 2, 0.35 + x.size[2] * 0.5, x.p.z + 0.35)
      plant.root.add(g.sprite)
      S.tanks.push({ id, g })
      x.box = x.box.clone().expandByPoint(new THREE.Vector3(g.sprite.position.x + gw / 2, g.sprite.position.y + 1.05, g.sprite.position.z))
    }
    // 告警光圈 / 选中地环
    const halo = S.kit.geo('halo', () => new THREE.RingGeometry(0.92, 1, 64))
    S.halos = new Map()
    S.haloMats = { critical: S.kit.ringMat(), warning: S.kit.ringMat(), info: S.kit.ringMat() }
    S.haloMats.critical.color.copy(S.colors.crit); S.haloMats.warning.color.copy(S.colors.warn); S.haloMats.info.color.copy(S.colors.info)
    for (const [id, x] of plant.devices) {
      const r = Math.max(x.size[0], x.size[1]) * 0.85 + 0.35
      const m = new THREE.Mesh(halo, S.haloMats.warning)
      m.rotation.x = -Math.PI / 2; m.scale.set(r, r, 1); m.position.set(x.p.x, 0.012, x.p.z); m.visible = false
      plant.root.add(m)
      S.halos.set(id, m)
      x.r = r
    }
    S.selMat = S.kit.ringMat(); S.selMat.color.copy(S.colors.sel)
    S.selRing = new THREE.Mesh(S.kit.geo('selring', () => new THREE.RingGeometry(0.95, 1, 64)), S.selMat)
    S.selRing.rotation.x = -Math.PI / 2; S.selRing.visible = false
    plant.root.add(S.selRing)
    buildLabels()
    buildShots()
    S.offset = { x: 0, y: 0 }
    goHome(false)
    applyLive()
  } catch (e) { fail(e) }
}

// ---------------- schema 2：通用模型库按站点配置拼装（twin/scene.js） ----------------
const BOX_EDGES = new THREE.EdgesGeometry(new THREE.BoxGeometry(1, 1, 1))
function buildV2() {
  S.L = props.layout.scene ? props.layout : fromLegacy(props.layout)
  S.byId = new Map(S.L.devices.map((d) => [d.id, d]))
  S.derived = !Object.keys(S.L.scene.place || {}).length
  S.lib = createLibrary({ theme: isDark() ? 'dark' : 'light', flowColors: { air: S.colors.air } })
  S.lib.motion = !S.reduced   // 减少动态效果：流向短划线、风扇不动，镜头直接跳过去不飞
  S.lib.mat.edge.visible = S.q.tier !== 'low'   // 低档不画描边（省一批绘制调用，手机上细线也看不清）
  // 没手写摆位的设备按 2D 坐标推（place3d.js），2D 坐标取原布局（view2d 或 2D 自动排布）
  const plant = S.plant = buildScene(S.L, S.lib, { nodes2d: nodes2dOf(props.layout, layout2D) })
  if (plant.issues.length) console.info('[twin3d] 场景提示', plant.issues)
  S.stage = buildStage({ scene: S.scene, renderer: S.renderer, plant, theme: props.theme || 'warm', lights: S.lights, lib: S.lib })
  S.long = derivedView(plant) === 'long'
  S.scene.add(plant.root)
  S.pick = []
  plant.root.traverse((o) => { if (o.isMesh && o.userData.id && !o.userData.edge && !isJoint(o.userData.id)) S.pick.push(o) })
  const unit = plant.size.y || 1                       // 场景尺度（实验台 ≈ 1.7 m，大站 ≈ 3–4 m）
  // 储气罐刻度牌：按场景尺度缩放，放在罐右侧
  S.tanks = []
  const own = []
  S.gaugeKit = { T: (t) => (own.push(t), t), M: (m) => (own.push(m), m), dispose: () => own.forEach((o) => o.dispose()) }
  for (const [id, x] of plant.devices) {
    if (x.d.type !== 'tank' || !x.d.has_points || !bandFull(x.d.band)) continue
    const g = tankGauge(S.gaugeKit, x.d.band, { title: `${nameOf(x.d)} 罐压` })
    // 放宿主右后方、留 150 mm 空隙（不和机器 / 软管挤）；全景时隐藏，罐压看标签（layoutLabels）
    const h = Math.max(0.2, unit * 0.22)
    g.sprite.scale.set(h * g.aspect, h, 1)
    const hb = (x.host ? plant.devices.get(x.host).box : x.box)
    g.sprite.position.set(hb.max.x + 0.15 + h * g.aspect / 2, hb.min.y + h * 0.5 + 0.02, hb.min.z)
    plant.root.add(g.sprite)
    S.tanks.push({ id, g })
    x.box = x.box.clone().expandByPoint(new THREE.Vector3(g.sprite.position.x + h * g.aspect / 2, g.sprite.position.y + h / 2, g.sprite.position.z))
  }
  // 告警 / 选中：设备包围盒线框（小件挂在墙上 / 导轨上，地环不合适）
  S.boxes = new Map()
  S.haloMats = { critical: new THREE.LineBasicMaterial({ color: S.colors.crit, transparent: true }), warning: new THREE.LineBasicMaterial({ color: S.colors.warn, transparent: true }),
    info: new THREE.LineBasicMaterial({ color: S.colors.info, transparent: true }) }
  S.selMat = new THREE.LineBasicMaterial({ color: S.colors.sel, transparent: true, opacity: 0.9 })
  own.push(...Object.values(S.haloMats), S.selMat)
  for (const [id, x] of plant.devices) {
    if ((x.d.type === 'part' && !x.d.has_points) || x.d.type === 'joint') continue
    const m = new THREE.LineSegments(BOX_EDGES, S.haloMats.warning)
    const b = x.box.clone().expandByScalar(Math.max(0.008, x.box.getSize(new THREE.Vector3()).length() * 0.04))
    b.getCenter(m.position); b.getSize(m.scale)
    m.visible = false; m.raycast = () => {}
    plant.root.add(m)
    S.halos.set(id, m)
  }
  // 落地设备告警：脚下再加一圈呼吸的地环（方案 2.4「脚下红色地环呼吸」，旧套件原来就有）
  S.rings = new Map()
  const ringGeo = new THREE.RingGeometry(0.9, 1, 64)
  const ringMat = (c) => new THREE.MeshBasicMaterial({ color: c, transparent: true, depthWrite: false, side: THREE.DoubleSide })
  S.ringMats = { critical: ringMat(S.colors.crit), warning: ringMat(S.colors.warn), info: ringMat(S.colors.info) }
  own.push(ringGeo, ...Object.values(S.ringMats))
  for (const [id, x] of plant.devices) {
    if (x.host || x.model.userData.lib.mount !== 'floor' || x.box.min.y > 0.05) continue
    const sz = x.box.getSize(new THREE.Vector3()), r = Math.max(sz.x, sz.z) * 0.62 + 0.25
    const m = new THREE.Mesh(ringGeo, S.ringMats.critical)
    m.rotation.x = -Math.PI / 2; m.scale.set(r, r, 1); m.position.copy(x.box.getCenter(new THREE.Vector3())).setY(0.012)
    m.visible = false; m.raycast = () => {}
    plant.root.add(m)
    S.rings.set(id, m)
  }
  S.selRing = new THREE.LineSegments(BOX_EDGES, S.selMat)
  S.selRing.visible = false; S.selRing.raycast = () => {}
  plant.root.add(S.selRing)
  fitRig(plant)
  S.renderer.shadowMap.autoUpdate = false
  S.renderer.shadowMap.needsUpdate = true   // 阴影图只在建场景 / 换主题时画一次（设备不动，风扇的影子不重画），平时每帧省掉整个阴影通道
  buildLabels()
  buildShots()
  buildViews()
  S.offset = { x: 0, y: 0 }
  goHome(false)
  applyLive()
}
/** 按场景尺度设相机 / 控制器 / 阴影 / 雾（实验台是 1.7 m 的货架，大站是几十米的站房） */
function fitRig(plant) {
  const d = Math.max(plant.size.x, plant.size.y, plant.size.z)
  S.camera.near = Math.max(0.01, d * 0.004); S.camera.far = d * 60; S.camera.updateProjectionMatrix()
  S.controls.minDistance = Math.max(0.12, d * 0.08); S.controls.maxDistance = d * 8
  S.controls.target.copy(plant.center)
  const sun = S.sun
  if (sun) {
    const r = d * 0.9
    Object.assign(sun.shadow.camera, { left: -r, right: r, top: r, bottom: -r, near: 0.1, far: d * 12 })
    sun.shadow.camera.updateProjectionMatrix()
    sun.shadow.bias = -0.0002; sun.shadow.normalBias = 0.002
    sun.position.set(plant.center.x - d * 0.6, plant.center.y + d * 2.6, plant.center.z + d * 1.8)
    sun.target.position.copy(plant.center)
  }
  if (S.scene.fog) { S.scene.fog.near = d * 6; S.scene.fog.far = d * 20 }
}

function clearPlant() {
  if (S.plant) S.scene?.remove(S.plant.root)
  S.plant?.dispose?.()
  S.gaugeKit?.dispose(); S.gaugeKit = null
  S.lib?.dispose(); S.lib = null
  S.stage?.dispose(); S.stage = null
  S.kit?.dispose()
  S.kit = null; S.plant = null; S.tanks = []; S.halos = new Map(); S.rings = new Map(); S.ringMats = null; S.pick = []
  for (const l of S.labels.values()) l.el.remove()
  S.labels = new Map()
  if (leaderSvg.value) leaderSvg.value.innerHTML = ''
  S.fly = null   // 镜头还在飞时场景重建：旧目标作废，回总览
  S.shotTargets = null; S.shotCompact = false; S.shot = -1; S.homeShow = null; S.obstSkip = null; S.L = null; S.byId = new Map(); S.derived = false
  S.perf = { t: 0, n: 0, calm: 0, warmUntil: performance.now() + 3000 }
  S.slow = null; S.statusSig = ''; S.homeWall = false
}

// ---------------- 取景：view offset + 包围盒二分 ----------------
// 视角按钮条压在画面底部：取景和标签都要让开（条高 + 边距；手机按钮 40 px 高）
function insets() {
  const i = props.insets || {}
  if (!props.views || !shownViews.value.length) return i
  return { ...i, bottom: Math.max(i.bottom || 0, S.q?.tier === 'low' || narrowW.value ? 58 : 50) }
}
function safeRect() {
  const W = S.W, H = S.H, i = insets()
  const x0 = i.left || 0, x1 = W - (i.right || 0), y0 = i.top || 0, y1 = H - (i.bottom || 0)
  const mx = (x1 - x0) * 0.09, my = (y1 - y0) * 0.09
  return { x0: x0 + mx, x1: x1 - mx, y0: y0 + my, y1: y1 - my, cx: (x0 + x1) / 2, cy: (y0 + y1) / 2 }
}
function setOffset(o) {
  S.offset = o
  S.camera.setViewOffset(S.W, S.H, o.x, o.y, S.W, S.H)
}
const PV = new THREE.Vector3()
// 投影一组包围盒（每台设备一个，比整站一个大盒子贴得紧：斜视角下大盒子的空角会把画面撑空）
function projectBox(boxes, pos, target, off) {
  const cam = S.camera
  cam.position.copy(pos); cam.lookAt(target); cam.updateMatrixWorld()
  cam.setViewOffset(S.W, S.H, off.x, off.y, S.W, S.H)
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity
  for (const { min: a, max: b } of boxes) {
    for (const x of [a.x, b.x]) for (const y of [a.y, b.y]) for (const z of [a.z, b.z]) {
      PV.set(x, y, z).project(cam)
      const px = (PV.x + 1) / 2 * S.W, py = (1 - PV.y) / 2 * S.H
      x0 = Math.min(x0, px); x1 = Math.max(x1, px); y0 = Math.min(y0, py); y1 = Math.max(y1, py)
    }
  }
  return { x0, x1, y0, y1 }
}
/** 求一个镜头：方向 dir（从目标指向相机），让 box（或一组 box）完整落在可见区域里。返回 { pos, target, off } */
function frame(boxIn, dir) {
  const box = Array.isArray(boxIn) ? boxIn : [boxIn]
  const target = box.reduce((u, b) => u.union(b), new THREE.Box3()).getCenter(new THREE.Vector3())
  const R = safeRect()
  const d = dir.clone().normalize()
  let off = { x: S.W / 2 - R.cx, y: S.H / 2 - R.cy }
  let pos = null
  const save = { p: S.camera.position.clone(), q: S.camera.quaternion.clone(), off: { ...S.offset } }
  for (let pass = 0; pass < 3; pass++) {
    let lo = S.v2 ? 0.02 : 1, hi = S.v2 ? Math.max(4, S.controls.maxDistance) : 120
    for (let k = 0; k < 28; k++) {
      const mid = (lo + hi) / 2
      const r = projectBox(box, target.clone().addScaledVector(d, mid), target, off)
      const fits = r.x0 >= R.x0 && r.x1 <= R.x1 && r.y0 >= R.y0 && r.y1 <= R.y1
      fits ? (hi = mid) : (lo = mid)
    }
    pos = target.clone().addScaledVector(d, hi)
    // 透视下包围盒投影不一定以目标为中心：按偏差平移 view offset 再算一遍
    const r = projectBox(box, pos, target, off)
    const dx = (r.x0 + r.x1) / 2 - R.cx, dy = (r.y0 + r.y1) / 2 - R.cy
    if (Math.abs(dx) < 2 && Math.abs(dy) < 2) break
    off = { x: off.x + dx, y: off.y + dy }
  }
  S.camera.position.copy(save.p); S.camera.quaternion.copy(save.q); setOffset(save.off); S.camera.updateMatrixWorld()
  return { pos, target, off }
}
const DIR_HOME = new THREE.Vector3(-0.45, 0.72, 1)
const allBoxes = () => [...S.plant.devices.values()].map((x) => x.box)
// 全景取景框哪些盒子：从 2D 推出来的站只框落地设备和有测点的设备（总管上有压力测点要看得到；车间管尾可以出画，不为它把整站缩小）
const homeBoxes = () => {   // 推出来的站：落地设备 + 有测点的 + 车间墙（工艺终点，连同「用气车间」标签；只框墙，不框整段车间管）
  const fl = S.v2 && S.derived ? [...S.plant.devices.values()].filter((x) => !x.host && (x.model.userData.lib.mount === 'floor' || x.d.has_points || x.wall)).map((x) => x.wall || x.box) : []
  return fl.length ? fl : allBoxes()
}
// 全部从 2D 推出来的站（自动图、旧格式）：设备按 2D 行列摆开、有前后几排，俯角抬到约 45°，前排不挡后排；
// 细长的站（长 > 2 × 宽）从长轴一端斜着看，长条在画面里斜放，不缩成中间一条细带
const DIR_DERIVED = new THREE.Vector3(0.55, 1.15, 1), DIR_LONG = new THREE.Vector3(1, 1.2, 0.62)
const derivedDir = () => (S.long ? DIR_LONG : DIR_DERIVED)   // 细长与否按落地设备算（scene.js derivedView），管尾不算
const homeDir = () => {   // 每次先清 homeWall（只有 bestDerivedDir 换了方向才置上）；schema 2：全景方向可在 scene.shots 的 home 里配（货架这种有层板的，要从前方低一点看，俯视会被层板挡住）
  S.homeWall = false
  // 竖屏（手机）：站房尺度的站从长轴一端斜着看，长条竖在画面里（横着放只剩中间一条细带）；货架类小场景照旧
  if (S.v2 && S.W / S.H < 0.8 && S.plant.size.x > 5) {
    const u = new THREE.Box3(); homeBoxes().forEach((b) => u.union(b))
    const s = u.getSize(new THREE.Vector3())
    return s.x >= s.z ? new THREE.Vector3(1, 1.4, 0.38) : new THREE.Vector3(0.38, 1.4, 1)
  }
  const d = S.v2 && (S.L.scene.shots || []).find((s) => s.id === 'home')?.dir
  return d ? new THREE.Vector3(...d) : S.v2 && S.derived ? bestDerivedDir() : DIR_HOME
}
// 推出来的站（横屏）：「正面斜看」和「从长轴一端斜看」两个方向都试一下，取整站在这个画框里显得大的那个（镜头离得近 = 画面用得满）。
// 细长站放进宽画框（电脑看板 / 管理平台 3D 预览）时，从一端斜看会斜成一条对角线、两边大片空白（Fable 12-12 评审），正面看反而更满；
// 画框窄的时候仍是从一端看更满。差不多大（10% 以内）时按站形（derivedDir）定，不来回跳
// 换方向时连整块车间墙一起框（取景平时只框墙上的标签点，墙身贴着总管；换个方向墙身会出画）：带着墙还明显更大才换
function bestDerivedDir() {
  const pref = derivedDir()
  if (!S.long) return pref                                     // 只改细长站；宽站照旧
  const other = DIR_DERIVED, boxes = homeBoxes()
  const walls = [...S.plant.devices.values()].map((x) => x.wallBox).filter(Boolean)
  const a = frame(boxes, pref), b = frame([...boxes, ...walls], other)
  if (!shouldSwitch(a.pos.distanceTo(a.target), b.pos.distanceTo(b.target))) return pref   // 近 10% 以上才换（twin/framing.js）
  S.homeWall = walls.length > 0
  return other
}
// 全景框的盒子：换了方向（bestDerivedDir）时加上整块车间墙
const homeFrameBoxes = () => (S.homeWall ? [...homeBoxes(), ...[...S.plant.devices.values()].map((x) => x.wallBox).filter(Boolean)] : homeBoxes())
function goHome(animate = true) {
  if (!S.plant) return
  const d = homeDir(), f = frame(homeFrameBoxes(), d)   // 先定方向（bestDerivedDir 会定要不要连墙一起框）
  S.homeDist = f.pos.distanceTo(f.target)
  animate ? startFly(f) : jump(f)
}
function jump(f) { S.camera.position.copy(f.pos); S.controls.target.copy(f.target); setOffset(f.off); S.controls.update() }
function startFly(f, dur = 1.6) {
  if (S.reduced) { S.fly = null; jump(f); return }
  S.fly = { t: 0, dur, p0: S.camera.position.clone(), t0: S.controls.target.clone(), o0: { ...S.offset }, ...f }
}
function flyToDevice(id) {
  const x = S.plant?.devices.get(id)
  if (!x) return
  const box = S.v2 ? x.box.clone().expandByScalar(Math.max(0.06, x.box.getSize(new THREE.Vector3()).length() * 0.45))
    : x.box.clone().expandByVector(new THREE.Vector3(x.size[0] * 0.7 + 0.6, 0.3, x.size[1] * 0.7 + 0.6))
  const cur = S.camera.position.clone().sub(S.controls.target).setY(0)
  const dir = cur.lengthSq() < 0.01 ? DIR_HOME.clone() : cur.normalize().setY(0.85)
  startFly(frame(box, dir))
}
function flyToBox(box, dir) { startFly(frame(box, dir)) }

// ---------------- 巡航分镜 ----------------
function buildShots() {
  const P = S.plant
  if (S.v2) {
    const list = []
    for (const sh of S.L.scene.shots || []) {
      const xs = (sh.targets || []).map((id) => P.devices.get(id)).filter(Boolean)
      if (sh.id !== 'home' && !xs.length) continue
      const dir = new THREE.Vector3(...(sh.dir || [-0.45, 0.72, 1]))
      const cap = sh.caption === 'auto' ? captionComps : sh.caption === 'tank' && bandFull(xs[0]?.d.band) ? () => captionTank(xs[0].d) : () => sh.caption || ''
      if (sh.id === 'home' && Array.isArray(sh.show)) S.homeShow = new Set(sh.show)
      list.push(sh.id === 'home'
        ? { name: 'home', run: () => goHome(), caption: () => sh.caption || captionHome() }
        : { name: sh.id, targets: new Set(sh.targets), compact: sh.labels === 'compact', run: () => flyToBox(xs.map((x) => x.box.clone().expandByScalar(0.015)), dir), caption: cap })
    }
    if (!list.some((s) => s.name === 'home')) list.unshift({ name: 'home', run: () => goHome(), caption: captionHome })
    list.push({ name: 'alarm', run: () => { const id = worstAlarm(1); if (id) flyToDevice(id) }, caption: captionAlarm, when: () => !!worstAlarm(1) })
    S.shotList = list
    return
  }
  const comps = [...P.devices.values()].filter((x) => x.d.type === 'compressor')
  const tank = [...P.devices.values()].find((x) => x.d.type === 'tank' && x.d.has_points)
  S.shotList = [
    { name: 'home', run: () => goHome(), caption: captionHome },
    comps.length && { name: 'compressors', run: () => flyToBox(comps.map((x) => x.box.clone().expandByScalar(0.25)), new THREE.Vector3(-1, 0.62, 0.7)), caption: captionComps },
    tank && { name: 'tank', run: () => flyToBox(tank.box.clone().expandByScalar(0.45), new THREE.Vector3(0.25, 0.42, 1)), caption: () => captionTank(tank.d) },
    { name: 'alarm', run: () => { const id = worstAlarm(1); if (id) flyToDevice(id) }, caption: captionAlarm, when: () => !!worstAlarm(1) },
  ].filter(Boolean)
}
// ---------------- 预设视角（底部一排按钮）：总览 / 俯视 / 正面 + 分区或设备组 + 回到默认；有哪些见 twin/views3d.js ----------------
const viewList = ref([]), curView = ref('home'), narrowW = ref(false), viewBar = ref(null)
function buildViews() {
  const P = S.plant, list = viewsOf({ devices: [...P.devices.values()].map((x) => ({ id: x.d.id, type: x.d.type, host: x.host })), shots: S.v2 ? S.L.scene.shots : [], view2d: props.layout.view2d })
  viewList.value = list.map(({ id, label, wide }) => ({ id, label, wide: !!wide }))
  S.viewRun = new Map(list.map((v) => [v.id, () => {
    if (v.id === 'home') return goHome()
    const pad = v.tight ? 0.015 : S.v2 ? 0.2 : 0.4
    flyToBox(v.targets ? v.targets.map((id) => P.devices.get(id).box.clone().expandByScalar(pad)) : homeBoxes(), new THREE.Vector3(...v.dir))
  }]))
  curView.value = 'home'
}
function pickView(id) {
  curView.value = id
  S.idleUntil = performance.now() + IDLE_MS
  viewBar.value?.querySelector(`[data-view="${CSS.escape(id)}"]`)?.scrollIntoView?.({ block: 'nearest', inline: 'center', behavior: S.reduced ? 'auto' : 'smooth' })   // 手机一排放不下时，点到的那个滑到中间
  if (props.selected) { S.pendingView = id; emit('select', null) } else S.viewRun?.get(id)?.()
}
function resetView() { S.pendingView = null; curView.value = 'home'; S.idleUntil = 0; if (props.selected) emit('select', null); else goHome() }
const shownViews = computed(() => shownOf(viewList.value, narrowW.value))
function worstAlarm(minRank = 2) {
  let best = null, rank = minRank - 1
  for (const d of props.layout?.devices || []) {
    const a = props.live?.devices?.[d.id]?.alarm
    const r = a ? SEV_RANK[a.severity] || 0 : 0
    if (r > rank) { rank = r; best = d.id }
  }
  return best
}
const L = (id) => props.live?.devices?.[id]
function captionHome() {
  if (props.layout.caption) return props.layout.caption
  const n = props.layout.devices.filter((d) => d.type === 'compressor').length
  return `全景 · ${props.layout.station_name || ''}：${n} 台空压机 → 储气罐 → 后处理 → 用气车间`
}
function captionComps() {
  return '空压机组 · ' + props.layout.devices.filter((d) => d.type === 'compressor').map((d) => {
    const x = L(d.id), pv = primaryValue(d, x)
    return `${nameOf(d)} ${view(x).label}${pv && pv.value != null && x?.running ? ' ' + fmtVal(pv) + ' kW' : ''}`
  }).join(' · ')
}
function captionTank(d) {
  const pv = primaryValue(d, L(d.id)), b = d.band
  return `${nameOf(d) || '储气罐'} 压力带 · 当前 ${pv && pv.value != null ? fmtVal(pv) + ' MPa' : '—'}，加载 ${b.load_mpa} / 卸载 ${b.unload_mpa}（人工录入，带宽 ${(b.unload_mpa - b.load_mpa).toFixed(2)} MPa）`
}
function captionAlarm() {
  const id = worstAlarm(1)
  const a = id && L(id)?.alarm
  return a ? `告警点 · ${SEV_NAME[a.severity]}：${a.title}${a.desc ? ' — ' + a.desc : ''}` : ''
}
function nextShot(force) {
  const list = S.shotList
  if (!list.length) return
  let i = force ?? S.shot
  for (let k = 0; k < list.length; k++) {
    i = force != null && k === 0 ? force : (i + 1) % list.length
    if (!list[i].when || list[i].when()) break
  }
  S.shot = i
  S.shotTargets = list[i].targets || null
  S.shotCompact = !!list[i].compact
  S.shotUntil = performance.now() + HOLD_MS
  list[i].run()
  emitShot()
}
function emitShot() {
  const s = S.shotList[S.shot]
  const cap = s ? s.caption() : ''
  if (cap !== S.lastCaption) { S.lastCaption = cap; emit('shot', { name: s?.name, caption: cap }) }
}
function cruiseTick(now) {
  if (!props.cruise || props.selected || now < S.idleUntil) { if (S.lastCaption) { S.lastCaption = ''; emit('shot', null) } return }
  if (S.fly) return
  const worst = SEV_RANK[props.live?.devices?.[worstAlarm(2)]?.alarm?.severity] || 0
  const ai = S.shotList.findIndex((s) => s.name === 'alarm')
  if (worst >= 2 && worst > S.lastWorst && ai >= 0) { S.lastWorst = worst; return nextShot(ai) }
  S.lastWorst = worst
  if (now >= S.shotUntil) nextShot()
  else emitShot()
}

// ---------------- 实时数据 → 场景 ----------------
function applyLive() {
  if (!S.plant || !props.layout) return
  if (S.v2) return applyLiveV2()
  const D = props.live?.devices || {}
  const C = S.colors
  for (const [id, x] of S.plant.devices) {
    const v = view(D[id])
    const col = C[v.cls] || C.off
    if (x.model.strip) { x.model.strip.color.copy(col); x.model.strip.emissive.copy(col) }
    if (x.model.ring) { x.model.ring.material.color.copy(col); x.model.ring.visible = x.d.has_points }
  }
  const flows = linkFlows(props.layout, props.live)
  for (const l of S.plant.links) { const on = !!flows.get(l.key); for (const s of l.segs) s.material = on ? S.kit.mat.pipeFlow : S.kit.mat.pipe }
  for (const t of S.tanks) {
    const pv = D[t.id]?.values?.find((x) => x.key === 'p')
    t.g.update(pv?.quality === 'GOOD' ? pv.value : null, D[t.id]?.state)
  }
  for (const [id, h] of S.halos) {
    const a = D[id]?.alarm
    h.visible = !!a
    if (a) h.material = S.haloMats[a.severity] || S.haloMats.info
  }
  for (const [id, lb] of S.labels) renderLabel(lb, D[id])
  applySelected()
}

function pval(D, id, key = 'p') {
  const v = D[id]?.values?.find((x) => x.key === key)
  return v && v.quality === 'GOOD' && typeof v.value === 'number' ? v.value : null
}
function upstreamTank(id, depth = 0) {
  if (depth > 6) return null
  for (const p of S.L.topology?.pipes || []) {
    if (p.b[0] !== id) continue
    const up = S.plant.devices.get(p.a[0])
    if (up?.d.type === 'tank' && up.d.has_points) return up.d.id
    const r = upstreamTank(p.a[0], depth + 1)
    if (r) return r
  }
  return null
}
function applyLiveV2() {
  const D = props.live?.devices || {}
  const P = S.plant
  let sig = ''
  for (const [id, x] of P.devices) {
    if (x.host) continue                                   // 一体机里的罐：灯在宿主上
    const src = x.d.status_of || (x.d.type === 'part' ? null : id)
    const st = src && S.byId.has(src) ? libStatusOf(S.byId.get(src), D[src]) : 'stop'
    x.model.setStatus(st); sig += st[0]
  }
  if (sig !== S.statusSig) { S.statusSig = sig; S.renderer.shadowMap.needsUpdate = true }   // 状态姿态（如阀门、门）变了才重画阴影图
  // 表盘：分气块上的 Y60 / 调压过滤器 / 空压机罐压表按压力测点转（0–1.6 MPa 表）
  // 数据来源：压力表 = select 指向的设备；空压机 = 自己的内含罐（part_of）；调压过滤器 = 管路上游最近的罐。量程 params.range（MPa，默认 1.6）
  for (const [id, x] of P.devices) {
    if (x.host) continue
    const t = x.d.model3d?.type
    let src = null
    if (t === 'pressureGauge') src = x.d.select || id
    else if (t === 'oilFreeCompressor' || t === 'pistonCompressor') src = [...P.devices.values()].find((y) => y.host === id && y.d.type === 'tank')?.d.id
    else if (t === 'regulatorFilter') src = upstreamTank(id)
    const p = src ? pval(D, src) : null
    if (p != null) x.model.setReading(p / (x.d.model3d.params?.range || 1.6))
  }
  const flows = linkFlows(S.L, props.live)
  for (const l of P.links) { const on = !!flows.get(l.key); for (const o of l.objs) { o.setStatus(on ? 'run' : 'stop'); o.setFlow(on) } }
  P.arrows?.set(flows)
  for (const t of S.tanks) {
    const pv = D[t.id]?.values?.find((x) => x.key === 'p')
    t.g.update(pv?.quality === 'GOOD' ? pv.value : null, D[t.id]?.state)
  }
  for (const [id, h] of S.halos) {
    const a = D[id]?.alarm
    h.visible = !!a
    if (a) h.material = S.haloMats[a.severity] || S.haloMats.info
  }
  for (const [id, m] of S.rings) {
    const a = D[id]?.alarm
    m.visible = !!a && a.severity !== 'info'
    if (a) m.material = S.ringMats[a.severity] || S.ringMats.info
  }
  for (const [id, lb] of S.labels) renderLabel(lb, D[lb.src || id])
  applySelected()
}

function esc(s) { return String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]) }
function buildLabels() {
  const layer = labelLayer.value
  if (!layer) return
  const prio = { compressor: 5, tank: 4, header: 4, controller: 1, workshop: 1, part: 0 }
  for (const [id, x] of S.plant.devices) {
    if (x.d.label_mode === 'none' || x.d.type === 'joint') continue   // 管接头只是一小段三通：不挂标签
    const el = document.createElement('div')
    el.className = `tw3-lbl tw3-t-${x.d.type}`
    const target = x.d.select || id
    el.addEventListener('click', (e) => { e.stopPropagation(); emit('select', target) })
    layer.appendChild(el)
    S.labels.set(id, { el, x, prio: prio[x.d.type] ?? 2, html: '', w: 0, h: 0, compact: null, part: x.d.type === 'part' || x.d.label_mode === 'focus', target,
      src: S.v2 ? x.d.status_of : undefined, side: x.d.label_side })
  }
}
function renderLabel(lb, d) {
  const dev = lb.x.d
  const v = devView(dev, d)
  const pv = primaryValue(dev, d)
  if (dev.type === 'part') {   // 无数据部件：只写名称（点它选中所属的数据设备）
    const html = `<span class="tw3-h"><b>${esc(dev.short || dev.name || dev.tag)}</b></span>`
    if (lb.html !== html) { lb.el.innerHTML = html; lb.html = html; lb.w = 0 }
    lb.el.classList.add('tw3-part')
    return
  }
  // 卡片（PR-5b 样式）：全景一行「图标 + 名称 + 主读数」；靠近 / 选中 / 告警展开状态字。位号不写（侧栏里有）。没接数据的默认不出标签，点了才出（见 layoutLabels 的 idle）
  lb.idle = mapView(dev, d).st === 'nopoint' && pv?.value == null   // 只绑了功率、没绑运行信号的泵也有数，照写
  const dot = v.st ? stateIconSvg(v.st) : ''
  const val = dev.has_points && pv ? `<span class="tw3-v"><span class="num">${estMark(pv) ? '≈' : ''}${esc(fmtVal(pv))}</span><small>${esc(pv.unit || '')}</small></span>` : ''
  const head = `<span class="tw3-h">${dot}<b class="tw3-name" title="${esc(nameOf(dev))}">${esc(nameOf(dev))}</b>${val}</span>`
  let body = ''
  if (dev.type === 'workshop') {   // 车间绑了流量（F4）但没读到：写明为什么（断线 / 离线…）；有读数、没绑照旧只有第一行
    if (dev.has_points && pv?.value == null && v.label) body = `<span class="tw3-st tw3-c-${v.cls}">${esc(stText(v.label))}</span>`
  } else {
    if (!dev.has_points) body = '<span class="tw3-nopt">无测点</span>'
    else {
      body = `<span class="tw3-st tw3-c-${v.cls}">${esc(v.label === '实测' && simStation.value ? '模拟' : stText(v.label))}</span>`
      if (pv) body += `<em class="tw-kb tw-kb-${pv.kind}">${esc(kindShort(pv.kind, simStation.value))}</em>`
    }
  }
  const alarm = d?.alarm ? `<span class="tw3-al tw3-al-${d.alarm.severity}"><i></i>${esc(SEV_NAME[d.alarm.severity])} · ${esc(d.alarm.title)}</span>` : ''
  const html = `${head}${body ? `<div class="tw3-b">${body}</div>` : ''}${alarm}`
  if (lb.html !== html) { lb.el.innerHTML = html; lb.html = html; lb.w = 0 }
  lb.el.classList.toggle('tw3-alarm', !!d?.alarm)
  lb.el.classList.toggle('tw3-crit', d?.alarm?.severity === 'critical')
  lb.alarm = !!d?.alarm
}
function applySelected() {
  const id = props.selected
  const x = id && S.plant?.devices.get(id)
  if (!S.selRing) return
  S.selRing.visible = !!x
  if (S.v2) {
    if (x) { const b = x.box.clone().expandByScalar(Math.max(0.006, x.box.getSize(new THREE.Vector3()).length() * 0.03)); b.getCenter(S.selRing.position); b.getSize(S.selRing.scale) }
  } else {
    if (x) { S.selRing.position.set(x.p.x, 0.016, x.p.z); S.selRing.scale.set(x.r + 0.12, x.r + 0.12, 1) }
    for (const [did, y] of S.plant.devices) for (const o of y.model.outlines || []) o.material = did === id ? S.kit.mat.selEdge : S.kit.mat.edge
  }
  for (const [did, lb] of S.labels) lb.el.classList.toggle('tw3-sel', did === id)
}

// ---------------- 标签屏幕空间避让 ----------------
const tmpV = new THREE.Vector3()
const OFFS = [[0, 0], [0, -30], [0, -60], [-70, -14], [70, -14], [-70, -44], [70, -44], [0, -90], [-120, -30], [120, -30]]
// 不把哪些设备的模型当成某个标签的障碍物：自己、同宿主（一体机里的罐 ↔ 机组）、3D 上包含它的容器（货架 / 配电箱 / 导轨）
function obstSkip(id) {
  if (!S.obstSkip) S.obstSkip = new Map()
  let set = S.obstSkip.get(id)
  if (set) return set
  set = new Set([id])
  const x = S.plant.devices.get(id)
  const root = x?.host || id
  set.add(root)
  const own = x?.box
  for (const [oid, y] of S.plant.devices) {
    if (y.host === root || y.host === id) set.add(oid)
    else if (own && y.box && !own.isEmpty() && y.box.clone().expandByScalar(0.01).containsBox(own)) set.add(oid)
  }
  S.obstSkip.set(id, set)
  return set
}
const OC = new THREE.Vector3()
function modelRects() {
  const out = []
  const R = insets()
  const area = (S.W - (R.left || 0) - (R.right || 0)) * (S.H - (R.top || 0) - (R.bottom || 0))
  for (const [id, x] of S.plant.devices) {
    if (!x.box || x.box.isEmpty() || x.d.type === 'workshop' || (S.v2 && x.d.label_mode === 'none')) continue
    const { min: a, max: b } = x.box
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity, behind = false
    for (const px of [a.x, b.x]) for (const py of [a.y, b.y]) for (const pz of [a.z, b.z]) {
      OC.set(px, py, pz).project(S.camera)
      if (OC.z >= 1) { behind = true; break }
      const sx = (OC.x + 1) / 2 * S.W, sy = (1 - OC.y) / 2 * S.H
      x0 = Math.min(x0, sx); x1 = Math.max(x1, sx); y0 = Math.min(y0, sy); y1 = Math.max(y1, sy)
    }
    if (behind || x1 < 0 || x0 > S.W || y1 < 0 || y0 > S.H) continue
    if ((x1 - x0) * (y1 - y0) > area * 0.3) continue   // 镜头贴得很近的大件（特写主角）：避不开，不算
    // 轴对齐盒的 8 角投影比实际轮廓宽（斜视角的空角），四边各收 8%
    const ix = (x1 - x0) * 0.08, iy = (y1 - y0) * 0.08
    out.push({ id, r: [x0 + ix, y0 + iy, x1 - ix, y1 - iy] })
  }
  return out
}
function layoutLabels() {
  if (!S.plant || !labelLayer.value) return
  const camPos = S.camera.position
  const homeDist = S.homeDist || 20
  const items = []
  for (const [id, lb] of S.labels) {
    tmpV.copy(lb.x.anchor).project(S.camera)
    const axp = (tmpV.x + 1) / 2 * S.W
    // 锚点被侧边栏挡住的设备不显示标签（不硬塞进可见区，避免和别的标签叠）
    const vis = tmpV.z < 1 && tmpV.x > -1.1 && tmpV.x < 1.1 && tmpV.y > -1.1 && tmpV.y < 1.1 && axp < S.W - (insets().right || 0) - 8
    const dist = camPos.distanceTo(lb.x.anchor)
    const sel = props.selected === id
    let show = vis, focus = false
    if (vis && S.v2) {
      // schema 2：全景只放数据设备的短标签；分镜只放本镜头的设备（展开）；部件在分镜、选中所属设备或镜头很近时才出现
      const near = dist < (S.plant.size.y || 1) * (lb.near ? 0.46 : 0.40); lb.near = near
      if (sel || lb.alarm) show = true
      else if (props.selected) show = lb.target === props.selected || (near && !lb.part)
      else if (S.shotTargets) { show = S.shotTargets.has(id); focus = show && !S.shotCompact }
      else if (near) show = true
      else show = !lb.part && (!S.homeShow || S.homeShow.has(id))   // 全景：只显示 home 分镜 show 白名单里的设备
      if (lb.part && props.selected && lb.target === props.selected) focus = true
    }
    if (lb.idle && !lb.part && !sel && !lb.alarm && !focus) show = false   // 没接数据的：点了、有告警、镜头点名才出
    if (!show) { lb.el.style.display = 'none'; continue }
    lb.el.style.display = ''
    const compact = !sel && !lb.alarm && !focus && (S.q.tier === 'low' || dist > homeDist * (lb.compact ? 0.58 : 0.66))   // 带回差，镜头在临界距离附近时不来回切
    if (compact !== lb.compact) { lb.el.classList.toggle('tw3-compact', compact); lb.compact = compact; lb.w = 0 }
    if (!lb.w) { lb.w = lb.el.offsetWidth; lb.h = lb.el.offsetHeight }
    items.push({ lb, id, ax: (tmpV.x + 1) / 2 * S.W, ay: (1 - tmpV.y) / 2 * S.H, p: (sel ? 100 : 0) + (lb.alarm ? 50 : 0) + lb.prio, depth: tmpV.z })
  }
  items.sort((a, b) => b.p - a.p || a.depth - b.depth)
  // 低档（手机）：只放主设备的标签，最多 q.labels 个（选中 / 告警排在前面），不往远处引长线
  const low = S.q.tier === 'low'
  if (low) {
    const keep = items.filter((it) => !it.lb.part || it.p >= 50).slice(0, S.q.labels)   // 选中 / 告警的部件照样出
    for (const it of items) if (!keep.includes(it)) it.lb.el.style.display = 'none'
    items.splice(0, items.length, ...keep)
  }
  const placed = []
  const R = insets()
  // 储气罐刻度牌也是障碍物：标签不压在它上面。schema 2：全景（镜头离得远）隐藏刻度牌，靠近 / 分镜 / 选中才出现
  for (const t of S.tanks) {
    const sp = t.g.sprite
    if (S.v2) sp.visible = props.selected === t.id || camPos.distanceTo(S.controls.target) < homeDist * 0.75
    if (!sp.visible) continue
    const c = tmpV.copy(sp.position).project(S.camera)
    if (c.z >= 1) continue
    const cx = (c.x + 1) / 2 * S.W, cy = (1 - c.y) / 2 * S.H
    const top = tmpV.copy(sp.position).setY(sp.position.y + sp.scale.y / 2).project(S.camera)
    const hh = Math.abs(cy - (1 - top.y) / 2 * S.H)
    // 屏上牌太小（字 < 12 px）只画色柱；带回差免得镜头推拉时来回闪
    const compact = 2 * hh < GAUGE_FULL_PX - (t.compact ? 0 : 15)
    t.compact = compact
    t.g.setCompact(compact)
    const hw = compact ? hh * 100 / 512 : hh * t.g.aspect
    placed.push([cx - hw - 6, cy - hh - 6, cx + hw + 6, cy + hh + 6])   // 外扩 6 px：标签不贴着刻度牌
  }
  // 设备模型本身也是障碍物（11-12：全景里 C-02 的紧凑标签压在 C-01 机身上）：每台设备的世界包围盒投影成屏幕矩形；
  // 标签自己的设备、同一宿主的件、把它装在里面的容器（货架 / 配电箱 / 导轨）、房间 / 墙、占画面很大的盒子不算
  const obs = modelRects()
  const lines = []
  for (const it of items) {
    const { w, h } = it.lb
    let best = null, bestO = Infinity
    // 候选位置：默认在锚点上方；label_side = below / right 的（贴着层板下沿的气路件、带天线的网关）先试下方 / 右侧；都挤时再试另一侧
    const below = [[0, h + 24], [-90, h + 24], [90, h + 24], [0, h + 60]], right = [[w / 2 + 18, h / 2 + 10], [w / 2 + 18, h / 2 + 40], [w / 2 + 18, h / 2 - 20]]
    // 两侧（与锚点同高）：上方几档都被相邻标签占住时（C-01 / C-02 这类斜排的机组）往旁边让，不压在一起
    const side = [[-w / 2 - 16, h / 2 + 10], [w / 2 + 16, h / 2 + 10]]
    // 远处候选（带引线）：近处都压着别的标签或机身时，把标签引到空处
    const far = [[-w / 2 - 60, -40], [w / 2 + 60, -40], [0, -140], [-w / 2 - 60, -90], [w / 2 + 60, -90], [-w - 40, 20], [w + 40, 20], [0, -200], [-w / 2 - 110, -150], [w / 2 + 110, -150]]
    const cands = [...(it.lb.side === 'below' ? [...below, ...OFFS] : it.lb.side === 'right' ? [...right, ...OFFS] : S.v2 ? [...OFFS, ...below, ...side] : [...OFFS, ...side, ...below]), ...(low ? [] : far)]
    const skip = obstSkip(it.id)
    const minY = (R.top || 0) + 4, maxY = S.H - (R.bottom || 0) - h - 4, maxX = S.W - (R.right || 0) - w - 4
    // 防闪（11/13 他的反馈：某些角度标签来回跳）：上一帧选中的位置优先试，换位置要多扣分，几个位置分数差不多时不来回切
    const li = it.lb.lastCand
    const order = li != null && li < cands.length ? [li, ...cands.keys()].filter((v, i, a) => a.indexOf(v) === i) : [...cands.keys()]
    let bestI = -1
    for (const ci of order) {
      const [dx, dy] = cands[ci]
      // 先夹回可见区（不进 KPI 条 / 底部字幕 / 侧边栏）再算重叠，免得夹回后叠在一起
      const x0 = Math.max(4, Math.min(maxX, it.ax + dx - w / 2)), y0 = Math.max(minY, Math.min(maxY, it.ay + dy - h - 10))
      const rect = [x0, y0, x0 + w, y0 + h]
      let o = Math.hypot(x0 + w / 2 - it.ax - dx, y0 + h + 10 - it.ay - dy) * 2   // 被夹回的位置略扣分
      for (const q of placed) o += 4 * Math.max(0, Math.min(rect[2], q[2]) - Math.max(rect[0], q[0]) + 8) * Math.max(0, Math.min(rect[3], q[3]) - Math.max(rect[1], q[1]) + 8)   // 标签间至少留 8 px
      for (const q of obs) if (!skip.has(q.id)) o += 2 * Math.max(0, Math.min(rect[2], q.r[2]) - Math.max(rect[0], q.r[0]) + 4) * Math.max(0, Math.min(rect[3], q.r[3]) - Math.max(rect[1], q.r[1]) + 4)   // 机身留 4 px
      if (S.derived) { const q = obs.find((q) => q.id === it.id); if (q) o += Math.max(0, Math.min(rect[2], q.r[2]) - Math.max(rect[0], q.r[0])) * Math.max(0, Math.min(rect[3], q.r[3]) - Math.max(rect[1], q.r[1])) }   // 自动摆的站：也尽量不盖住自己那台
      if (rect[1] < (R.top || 0) || rect[0] < 0 || rect[2] > S.W - (R.right || 0)) o += w * h * 0.5
      if (ci !== li) o += 600 + w * h * 0.04   // 换位置的门槛
      if (o < bestO) { bestO = o; best = rect; bestI = ci }
      if (o === 0) break
    }
    it.lb.lastCand = bestI
    placed.push(best)
    it.lb.el.style.transform = `translate(${Math.round(best[0])}px,${Math.round(best[1])}px)`
    const bx = (best[0] + best[2]) / 2, by = best[1] > it.ay ? best[1] : best[3]   // 标签在锚点下方时连到上沿
    if (Math.hypot(bx - it.ax, by - it.ay) > 16) lines.push(`<line x1="${it.ax.toFixed(1)}" y1="${it.ay.toFixed(1)}" x2="${Math.max(best[0] + 6, Math.min(best[2] - 6, it.ax)).toFixed(1)}" y2="${by.toFixed(1)}"/>`)
    lines.push(`<circle cx="${it.ax.toFixed(1)}" cy="${it.ay.toFixed(1)}" r="2.2"/>`)
  }
  const svg = lines.join('')
  if (leaderSvg.value && leaderSvg.value._svg !== svg) { leaderSvg.value.innerHTML = svg; leaderSvg.value._svg = svg }
}

// ---------------- 渲染循环（页面隐藏时停） ----------------
function loop() {
  S.raf = 0
  if (!S.renderer || document.hidden || S.offscreen) { S.running = false; return }
  S.running = true
  // 低档限帧（30 帧）：没到时间就只排下一帧
  const now = performance.now()
  if (S.q.fps && now - (S.lastFrame || 0) < 1000 / S.q.fps - 2) { S.raf = requestAnimationFrame(loop); return }
  S.lastFrame = now
  try {
    const dt = Math.min(0.1, S.clock.getDelta())
    if (watchSlow(dt)) return
    const t = S.clock.elapsedTime
    if (S.kit && !S.reduced) S.kit.tex.flow.offset.y -= dt * 0.9 // 固定速度，只表示通断和方向
    if (S.lib) S.lib.tick(dt, t)
    adaptPixelRatio(dt)
    const pulse = 0.35 + 0.45 * (0.5 + 0.5 * Math.sin(t * 4))
    if (S.haloMats) { S.haloMats.critical.opacity = S.haloMats.warning.opacity = pulse; S.haloMats.info.opacity = 0.25 + pulse * 0.4 }
    if (S.ringMats) S.ringMats.critical.opacity = S.ringMats.warning.opacity = 0.25 + pulse
    if (S.fly) {
      S.fly.t += dt / S.fly.dur
      const k = S.fly.t >= 1 ? 1 : 1 - Math.pow(1 - S.fly.t, 3)
      S.camera.position.lerpVectors(S.fly.p0, S.fly.pos, k)
      S.controls.target.lerpVectors(S.fly.t0, S.fly.target, k)
      setOffset({ x: S.fly.o0.x + (S.fly.off.x - S.fly.o0.x) * k, y: S.fly.o0.y + (S.fly.off.y - S.fly.o0.y) * k })
      if (S.fly.t >= 1) { S.fly = null; if (S.plant?.lod) S.renderer.shadowMap.needsUpdate = true }   // 视角按钮 / 飞到设备不触发 controls 的 end：LOD 换级后阴影也要跟着换
    }
    cruiseTick(performance.now())
    S.controls.update(dt)
    S.renderer.render(S.scene, S.camera)
    layoutLabels()
  } catch (e) { return fail(e) }
  S.raf = requestAnimationFrame(loop)
}
// 自适应分辨率：连续 2 s 平均帧时间 > 20 ms（< 50 fps）就把像素比降 0.25（最低 1）；很流畅（< 12 ms）再慢慢升回去
// 建场景后前 3 s（shader 编译）不计；升回要连续 3 个窗口都不超过 20 ms（60 Hz 屏 rAF 本身就是 16.7 ms）
// 低档（手机主动点开的 3D）：建场景 3 s 后，连续 4 s 平均帧时间 > 45 ms（约 22 帧）就退回 2D（emit('slow')，页面提示一句）。
// 低档本身限 30 帧 = 33.3 ms，阈值不能贴着上限
function watchSlow(dt) {
  if (S.q.tier !== 'low') return false
  const f = S.slow || (S.slow = { t: 0, n: 0 })
  if (performance.now() < (S.perf.warmUntil || 0)) return false
  f.t += dt; f.n++
  if (f.t < 4) return false
  const avg = f.t / f.n
  f.t = 0; f.n = 0
  if (avg <= 0.045) return false
  S.failed = true
  dispose()
  emit('slow', Math.round(avg * 1000))
  return true
}
function adaptPixelRatio(dt) {
  const f = S.perf
  if (performance.now() < (f.warmUntil || 0)) return
  f.t += dt; f.n++
  if (f.t < 2) return
  const avg = f.t / f.n
  f.t = 0; f.n = 0
  const max = S.q.pixelRatio
  let pr = S.renderer.getPixelRatio()
  if (avg > 0.02) { f.calm = 0; if (pr <= 1) return; pr = Math.max(1, pr - 0.25) }
  else if (++f.calm >= 3 && pr < max) { f.calm = 0; pr = Math.min(max, pr + 0.25) }
  else return
  S.renderer.setPixelRatio(pr)
  S.renderer.setSize(S.W, S.H)
}
const start = () => { if (!S.raf && S.renderer && !document.hidden) { S.clock.getDelta(); S.raf = requestAnimationFrame(loop) } }
const onVis = () => { if (!document.hidden) start() }

// ---------------- 拾取 ----------------
let down = null
function onDown(e) { down = { x: e.clientX, y: e.clientY } }
function onUp(e) {
  if (!down || Math.hypot(e.clientX - down.x, e.clientY - down.y) > 6) { down = null; return }
  down = null
  const r = S.renderer.domElement.getBoundingClientRect()
  const ndc = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1)
  const ray = new THREE.Raycaster()
  ray.setFromCamera(ndc, S.camera)
  const shown = (o) => { for (let p = o; p; p = p.parent) if (!p.visible) return false; return true }   // LOD 隐藏的那一级不算
  const hit = ray.intersectObjects(S.pick, false).find((h) => shown(h.object))
  emit('select', hit?.object.userData.id || null)
}
function onLost(e) { e.preventDefault(); fail(new Error('WebGL context lost')) }

// ---------------- 生命周期 ----------------
function init() {
  try {
    const el = host.value
    const q = S.q = Q()
    const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: q.tier === 'low' ? 'default' : 'high-performance' })
    renderer.setPixelRatio(q.pixelRatio)
    renderer.shadowMap.enabled = q.shadows            // 低档（手机）关实时阴影，只留模型自带的接触阴影
    renderer.shadowMap.type = THREE.PCFShadowMap   // three r18x 起 PCF 自带软边（shadow.radius），PCFSoft 已并进来
    renderer.shadowMap.autoUpdate = false
    renderer.outputColorSpace = THREE.SRGBColorSpace
    renderer.toneMapping = THREE.ACESFilmicToneMapping
    renderer.toneMappingExposure = 1.0
    el.insertBefore(renderer.domElement, el.firstChild)
    renderer.domElement.addEventListener('webglcontextlost', onLost)
    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 300)
    const hemi = new THREE.HemisphereLight(0xe4ebf2, 0x2a3036, 1.25)
    scene.add(hemi)
    const sun = new THREE.DirectionalLight(0xffffff, 2.1)
    sun.position.set(-4, 16, 10)
    sun.castShadow = true
    sun.shadow.mapSize.set(2048, 2048)
    sun.shadow.radius = 4
    Object.assign(sun.shadow.camera, { left: -16, right: 16, top: 12, bottom: -12, near: 1, far: 45 })
    sun.shadow.bias = -0.0004
    scene.add(sun)
    const fill = new THREE.DirectionalLight(0xbfd2e6, 0.55)
    fill.position.set(12, 6, -8)
    scene.add(fill)
    S.lights = { hemi, sun, fill }
    const controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.maxPolarAngle = Math.PI * 0.47
    controls.minDistance = 2.5
    controls.maxDistance = 70
    controls.addEventListener('end', () => { if (S.plant?.lod) renderer.shadowMap.needsUpdate = true })   // 大场景有 LOD：换级后阴影跟着换
    controls.addEventListener('start', () => { curView.value = ''; S.idleUntil = performance.now() + IDLE_MS; S.fly = null; S.shotUntil = 0; S.shot = -1; S.shotTargets = null })
    Object.assign(S, { renderer, scene, camera, controls, sun, failed: false })
    scene.add(sun.target)
    S.rm = matchMedia('(prefers-reduced-motion: reduce)'); S.reduced = S.rm.matches
    S.onRm = () => { S.reduced = S.rm.matches; if (S.lib) S.lib.motion = !S.reduced }
    S.rm.addEventListener?.('change', S.onRm)
    applyTheme()
    renderer.domElement.addEventListener('pointerdown', onDown)
    renderer.domElement.addEventListener('pointerup', onUp)
    S.ro = new ResizeObserver(resize)
    S.ro.observe(el)
    // 滚出屏幕停渲染（新增，§2.7 耗电）；滚回来接着画
    S.io = typeof IntersectionObserver === 'function' ? new IntersectionObserver(([e]) => { S.offscreen = !e.isIntersecting; if (!S.offscreen) start() }) : null
    S.io?.observe(el)
    resize()
    build()
    if (S.plant && !S.v2) {
      sun.target.position.copy(S.plant.center)
      const c = S.plant.center
      sun.position.set(c.x - 5, 16, c.z + 10)
    }
    document.addEventListener('visibilitychange', onVis)
    start()
  } catch (e) { fail(e) }
}
function applyTheme() {
  if (!S.scene) return
  const bg = new THREE.Color(isDark() ? 0x0b0f13 : props.theme === 'warm' ? 0xefeae0 : 0xeef0f2)
  S.scene.background = bg
  S.scene.fog = new THREE.Fog(bg, 40, 95)
}
function resize() {
  const el = host.value
  if (!el || !S.renderer) return
  S.W = el.clientWidth || 1; S.H = el.clientHeight || 1
  narrowW.value = S.W < 600
  S.renderer.setSize(S.W, S.H)
  S.camera.aspect = S.W / S.H
  S.camera.updateProjectionMatrix()
  setOffset(S.offset)
  refit(false)
}
// 尺寸 / 遮挡区域变化后重新取景（选中设备时对准设备，否则回当前镜头 / 全景）
function refit(animate = true) {
  if (!S.plant) return
  if (props.selected) return flyToDevice(props.selected)
  const d = homeDir(), f = frame(homeFrameBoxes(), d)   // 先定方向（bestDerivedDir 会定要不要连墙一起框）
  S.homeDist = f.pos.distanceTo(f.target)
  if (props.cruise && S.shot >= 0 && S.shotList[S.shot]) return S.shotList[S.shot].run()
  // 点着某个视角时画框变了（转屏、拉窗口）：照这个视角重新取景，不跳回总览
  if (curView.value && !shownViews.value.some((v) => v.id === curView.value)) curView.value = 'home'   // 窄画框没有俯视、正面：回总览，不留一个没有按钮的视角
  const run = curView.value && curView.value !== 'home' && S.viewRun?.get(curView.value)
  if (run) { run(); if (!animate && S.fly) { const g = S.fly; S.fly = null; jump(g) } return }
  curView.value = 'home'   // 手动拖过的也回总览，按钮跟着高亮
  if (!animate) S.fly = null   // 点了「总览」还在飞时画框变了：旧的目标作废
  animate ? startFly(f) : jump(f)
}
function dispose() {
  cancelAnimationFrame(S.raf)
  S.raf = 0
  document.removeEventListener('visibilitychange', onVis)
  S.ro?.disconnect()
  S.io?.disconnect(); S.io = null
  S.rm?.removeEventListener?.('change', S.onRm); S.rm = null
  clearPlant()
  S.controls?.dispose()
  if (S.renderer) {
    const c = S.renderer.domElement
    c.removeEventListener('pointerdown', onDown)
    c.removeEventListener('pointerup', onUp)
    c.removeEventListener('webglcontextlost', onLost)
    S.renderer.dispose()
    S.renderer.forceContextLoss()
    c.remove()
  }
  Object.assign(S, { renderer: null, scene: null, camera: null, controls: null })
}

watch(() => props.layout, () => { build(); refit(false) })
watch(() => props.live, () => { try { applyLive() } catch (e) { fail(e) } })
watch(() => props.selected, (id) => {
  applySelected()
  if (id) { curView.value = ''; S.idleUntil = performance.now() + 4000; flyToDevice(id) } else if (S.pendingView) { const v = S.pendingView; S.pendingView = null; S.viewRun?.get(v)?.() } else { S.shotUntil = 0; curView.value = 'home'; props.cruise ? (S.shot = -1) : goHome() }
})
watch(() => props.insets, () => refit(true), { deep: true })
watch(() => props.theme, () => { applyTheme(); build() })
watch(() => props.cruise, (c) => { if (c) { S.shot = -1; S.shotUntil = 0 } })
onMounted(init)
onBeforeUnmount(dispose)
defineExpose({ goHome, flyToDevice })
// 开发 / 截图用：window.__twin3d.shot('power') 直接切分镜；线上构建不暴露
if (import.meta.env.DEV) window.__twin3d = { shot: (n) => { S.idleUntil = 0; nextShot(S.shotList.findIndex((s) => s.name === n)) }, S, watchSlow, layoutLabels, pickView, resize }
</script>

<template>
  <div ref="host" class="tw3" :class="{ 'tw3-low': (quality || {}).tier === 'low' }">
    <svg ref="leaderSvg" class="tw3-leaders" aria-hidden="true"></svg>
    <div ref="labelLayer" class="tw3-labels"></div>
    <div v-if="views && shownViews.length" ref="viewBar" class="tw3-views" :class="{ 'tw3-vnarrow': narrowW }" role="group" aria-label="视角" data-testid="tw3-views">
      <button v-for="v in shownViews" :key="v.id" type="button" :data-view="v.id" :aria-pressed="curView === v.id" :title="v.label.length > 8 ? v.label : undefined" @click="pickView(v.id)">{{ v.label }}</button>
      <button v-if="!narrowW" type="button" class="tw3-home" aria-label="回到默认视角" title="回到默认视角" @click="resetView"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.5 7.5 8 3l5.5 4.5M4 6.5V13h3V9.5h2V13h3V6.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg></button>
    </div>
  </div>
</template>

<style>
.tw3{position:relative;width:100%;height:100%;overflow:hidden;touch-action:none}
.tw3 canvas{display:block}
.tw3-leaders{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
.tw3-leaders line{stroke:var(--ink-2);stroke-width:1;opacity:.7}
.tw3-leaders circle{fill:var(--ink-1);opacity:.85}
.tw3-labels{position:absolute;inset:0;pointer-events:none}
.tw3-lbl{position:absolute;left:0;top:0;pointer-events:auto;cursor:pointer;font-size:12px;line-height:18px;color:var(--tw-ink);background:color-mix(in srgb,var(--tw-tile) 94%,transparent);border:1px solid color-mix(in srgb,var(--tw-line) 70%,transparent);border-radius:8px;padding:4px 9px 4px 7px;white-space:nowrap;box-shadow:0 1px 2px var(--tw-lift),0 4px 14px var(--tw-lift);user-select:none;will-change:transform}
.tw3-lbl b{font-weight:600;color:var(--tw-ink)}
.tw3-lbl .tw3-name{max-width:12em;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tw3-h{display:flex;align-items:center;gap:6px}
.tw3-ic{flex-shrink:0;overflow:visible}
.tw3-b{display:flex;align-items:center;gap:8px;margin-top:2px;padding-left:19px}
.tw3-st{font-weight:600}
.tw3-v{display:inline-flex;align-items:baseline;gap:3px}
.tw3-v .num{font:600 13.5px var(--font-mono);font-variant-numeric:tabular-nums}
.tw3-v small{color:var(--tw-muted);font-size:11px}
.tw3-b .tw-kb{font-style:normal}
.tw3-nopt{color:var(--tw-muted)}
.tw3-compact{padding:2px 7px 2px 5px;font-size:11px;line-height:16px;border-radius:7px}
.tw3-compact .tw3-h{gap:4px}
.tw3-compact .tw3-name{max-width:8em}
.tw3-compact .tw3-v .num{font-size:12px}
.tw3-compact .tw3-b{display:none}
.tw3-c-good{color:var(--st-good)}.tw3-c-warn{color:var(--st-warn)}.tw3-c-crit{color:var(--st-crit)}
.tw3-c-off,.tw3-c-unknown,.tw3-c-none{color:var(--st-off)}.tw3-c-neutral{color:var(--ink-2)}
.tw3-al{display:flex;align-items:center;gap:5px;margin-top:3px;font-size:12px;font-weight:600;color:var(--ink-1)}
.tw3-al i{width:8px;height:8px;flex-shrink:0}
.tw3-al-critical i{background:var(--st-crit)}
.tw3-al-warning i{width:0;height:0;border-left:5px solid transparent;border-right:5px solid transparent;border-bottom:9px solid var(--st-warn)}
.tw3-al-info i{border-radius:50%;border:2px solid var(--st-info)}
.tw3-alarm{border:1.5px solid var(--st-warn)}
.tw3-alarm.tw3-crit{border-color:var(--st-crit);box-shadow:0 0 0 3px color-mix(in srgb,var(--st-crit) 16%,transparent),0 4px 14px var(--tw-lift)}
.tw3-part{font-size:12px;padding:2px 7px}
.tw3-part b{font-weight:600}
.tw3-views{position:absolute;left:50%;bottom:12px;transform:translateX(-50%);max-width:calc(100% - 24px);overflow-x:auto;scrollbar-width:none;touch-action:pan-x;display:flex;align-items:center;gap:2px;padding:3px;border-radius:10px;background:color-mix(in srgb,var(--tw-tile) 94%,transparent);border:1px solid color-mix(in srgb,var(--tw-line) 70%,transparent);box-shadow:0 2px 10px var(--tw-lift)}
.tw3-views::-webkit-scrollbar{display:none}
.tw3-views button{flex-shrink:0;max-width:11em;overflow:hidden;text-overflow:ellipsis;height:30px;padding:0 11px;border-radius:7px;font-size:13px;color:var(--tw-ink2);white-space:nowrap}
.tw3-views button:hover{color:var(--tw-ink)}
.tw3-views button:focus-visible{outline:2px solid var(--tw-ink);outline-offset:1px}
.tw3-views button[aria-pressed=true]{background:var(--tw-ink);color:var(--tw-tile)}
.tw3-views .tw3-home{display:inline-flex;align-items:center;margin-left:2px;border-left:1px solid var(--tw-line);border-radius:0 7px 7px 0;padding:0 10px}
.tw3-views .tw3-home svg{width:16px;height:16px}
/* 手机低档：字不小于 12 px（强哥的规矩），长名字截断不缩字；按钮高 40 */
.tw3-low .tw3-lbl,.tw3-low .tw3-compact{font-size:12px;line-height:17px}
.tw3-low .tw3-v small,.tw3-low .tw3-compact .tw3-v .num{font-size:12px}
.tw3-low .tw3-lbl .tw3-name{max-width:7em}
.tw3-views.tw3-vnarrow{left:8px;right:8px;bottom:8px;transform:none;max-width:none}   /* 通栏，放不下横滑；放得下时居中（用外边距：justify-content 居中会把左边滑不到的部分裁掉） */
.tw3-vnarrow button:first-child{margin-left:auto}
.tw3-vnarrow button:last-child{margin-right:auto}
.tw3-low .tw3-views button,.tw3-vnarrow button{height:40px;min-width:44px;padding:0 10px;font-size:13px}   /* 手机上可点的 ≥ 40 px（mobile e2e strict 量） */
.tw3-low .tw3-views .tw3-home{padding:0 9px;justify-content:center}
.tw3-lbl.tw3-sel{border-color:var(--sel);box-shadow:0 0 0 1px var(--sel),0 2px 10px rgba(0,0,0,.25)}
</style>
