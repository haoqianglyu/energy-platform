<script setup>
// 3D 孪生（Three.js）：和 2D 共用 layout / live 数据。通用低模：螺杆空压机（箱体 + 散热格栅 + 控制面板）、立式储气罐、
// 冷干机、过滤器、管道、联控柜。按 twin/fable-review-v1.md 第 6 条：
// - three 对象全部放在闭包变量里（不进 Vue 响应式），卸载时 dispose 几何 / 材质 / 贴图 / renderer
// - 页面隐藏时停渲染；管道流动用贴图 UV 滚动（不用粒子），只表达通 / 断 + 方向，速度固定
// - 重复设备用 InstancedMesh；一套中性光照，切主题只换背景、地面、标签色
// - 风扇转动只作「运行」示意（不代表转速）；没有振动；表盘改用悬浮数据标签
import { ref, watch, onMounted, onBeforeUnmount, markRaw } from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { CSS2DRenderer, CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js'
import { depths, linkFlows, view, primaryValue, fmtVal, bandScale, SEV_RANK } from '../../twin/state.js'
import { cssVar } from '../../format.js'

const props = defineProps({
  layout: Object, live: Object, selected: String, theme: String,
  cruise: { type: Boolean, default: false }, // 展示模式：自动巡航 + 有告警时飞到告警设备
})
const emit = defineEmits(['select', 'error'])
const host = ref(null)

const PIPE_Y = 0.9
const DEF_SIZE = { compressor: [1.5, 1.0, 1.5], tank: [1.1, 1.1, 2.5], filter: [0.35, 0.35, 1.0], dryer: [1.2, 0.8, 1.2],
  header: [1.6, 0.3, 1.2], workshop: [0.4, 3.0, 2.2], controller: [0.8, 0.5, 1.9], sensor: [0.3, 0.2, 0.3] }

// ---------------- 非响应式状态 ----------------
const S = markRaw({
  renderer: null, labels: null, scene: null, camera: null, controls: null, root: null, raf: 0, clock: new THREE.Clock(),
  ro: null, devs: new Map(), pick: [], flowTex: null, mats: {}, links: [], tanks: [], halos: new Map(), selRing: null,
  comp: null, fly: null, idleUntil: 0, flyTarget: null, home: null, running: false, colors: {},
})

function colors() {
  const c = (n, f) => new THREE.Color(cssVar(n) || f)
  return {
    good: c('--st-good', '#0ca30c'), warn: c('--st-warn', '#fab219'), crit: c('--st-crit', '#d03b3b'), off: c('--st-off', '#6b747c'),
    info: c('--series-1', '#3987e5'), unknown: c('--st-off', '#6b747c'), none: c('--st-off', '#6b747c'),
  }
}
const isDark = () => props.theme === 'dark'

// ---------------- 贴图（canvas 生成，不需要外部资源） ----------------
function canvasTex(w, h, draw, repeat = true) {
  const cv = document.createElement('canvas')
  cv.width = w; cv.height = h
  draw(cv.getContext('2d'), w, h)
  const t = new THREE.CanvasTexture(cv)
  t.colorSpace = THREE.SRGBColorSpace
  if (repeat) t.wrapS = t.wrapT = THREE.RepeatWrapping
  t.anisotropy = 4
  return t
}
const grilleTex = () => canvasTex(128, 128, (g, w, h) => {
  g.fillStyle = '#3a4047'; g.fillRect(0, 0, w, h)
  g.fillStyle = '#1c2024'
  for (let y = 6; y < h; y += 12) g.fillRect(6, y, w - 12, 6)
})
const louverTex = () => canvasTex(128, 128, (g, w, h) => {
  g.fillStyle = '#d5d9dd'; g.fillRect(0, 0, w, h)
  g.fillStyle = '#9aa2a9'
  for (let x = 10; x < w - 6; x += 10) g.fillRect(x, 14, 4, h - 28)
})
// 管道流动：沿管道方向的箭头条纹（只表示方向；UV 滚动速度固定）
const flowTex = (accent) => canvasTex(64, 64, (g, w, h) => {
  g.fillStyle = '#8b949c'; g.fillRect(0, 0, w, h)
  g.strokeStyle = accent; g.lineWidth = 9; g.lineCap = 'round'
  g.beginPath(); g.moveTo(6, 18); g.lineTo(w / 2, 46); g.lineTo(w - 6, 18); g.stroke()
})

// ---------------- 场景 ----------------
function positions(layout) {
  const dm = depths(layout)
  const cols = new Map()
  for (const d of layout.devices) if (dm.has(d.id)) { const k = dm.get(d.id); if (!cols.has(k)) cols.set(k, []); cols.get(k).push(d.id) }
  const out = new Map()
  for (const d of layout.devices) {
    if (d.pos) { out.set(d.id, { x: d.pos[0], z: d.pos[1] }); continue }
    if (dm.has(d.id)) {
      const col = cols.get(dm.get(d.id)), i = col.indexOf(d.id)
      out.set(d.id, { x: dm.get(d.id) * 2.6, z: (i - (col.length - 1) / 2) * 3 })
    }
  }
  const maxZ = Math.max(0, ...[...out.values()].map((p) => Math.abs(p.z)))
  let ex = 2.6
  for (const d of layout.devices) if (!out.has(d.id)) { out.set(d.id, { x: ex, z: -(maxZ + 2.4) }); ex += 2 }
  return out
}

function build() {
  const L = props.layout
  if (!L || !S.scene) return
  clearRoot()
  const root = S.root = new THREE.Group()
  S.scene.add(root)
  const C = S.colors = colors()
  const pos = positions(L)
  const sz = (d) => d.size || DEF_SIZE[d.type] || [1, 1, 1]
  S.devs = new Map()
  S.pick = []

  // 地面
  const xs = [...pos.values()].map((p) => p.x), zs = [...pos.values()].map((p) => p.z)
  const cx = L.floor?.center?.[0] ?? (Math.min(...xs) + Math.max(...xs)) / 2
  const cz = L.floor?.center?.[1] ?? (Math.min(...zs) + Math.max(...zs)) / 2
  const fw = L.floor?.size?.[0] ?? Math.max(...xs) - Math.min(...xs) + 6
  const fd = L.floor?.size?.[1] ?? Math.max(...zs) - Math.min(...zs) + 7
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(fw, fd), S.mats.floor)
  floor.rotation.x = -Math.PI / 2
  floor.position.set(cx, 0, cz)
  floor.receiveShadow = true
  root.add(floor)
  const grid = new THREE.GridHelper(Math.max(fw, fd), Math.round(Math.max(fw, fd)), 0x888888, 0x888888)
  grid.material.transparent = true
  grid.material.opacity = 0.12
  grid.position.set(cx, 0.002, cz)
  root.add(grid)
  S.grid = grid
  S.home = { target: new THREE.Vector3(cx, 0.6, cz), pos: new THREE.Vector3(cx - fw * 0.28, Math.max(fw, fd) * 0.62, cz + fd * 0.95) }

  const byType = (t) => L.devices.filter((d) => d.type === t)
  const M4 = new THREE.Matrix4(), Q = new THREE.Quaternion(), V = new THREE.Vector3(), SC = new THREE.Vector3()
  const inst = (geo, mat, list, place, opts = {}) => {
    if (!list.length) return null
    const m = new THREE.InstancedMesh(geo, mat, list.length)
    list.forEach((d, i) => { place(d, i, M4); m.setMatrixAt(i, M4) })
    if (opts.color) list.forEach((_, i) => m.setColorAt(i, opts.color))
    m.castShadow = opts.shadow !== false
    m.receiveShadow = true
    m.userData.ids = list.map((d) => d.id)
    root.add(m)
    if (opts.pick !== false) S.pick.push(m)
    return m
  }
  const at = (m, x, y, z, sx, sy, sz2, ry = 0) => { Q.setFromAxisAngle(V.set(0, 1, 0), ry); m.compose(SC.set(x, y, z), Q, new THREE.Vector3(sx, sy, sz2)) }
  const box = new THREE.BoxGeometry(1, 1, 1)
  const cyl = new THREE.CylinderGeometry(0.5, 0.5, 1, 28)

  // ---- 空压机（instancing）----
  const cs = byType('compressor')
  const P = (d) => pos.get(d.id)
  S.comp = {
    list: cs,
    skid: inst(box, S.mats.dark, cs, (d, i, m) => { const [l, w] = sz(d); at(m, P(d).x, 0.05, P(d).z, l + 0.1, 0.1, w + 0.1) }),
    body: inst(box, S.mats.body, cs, (d, i, m) => { const [l, w, h] = sz(d); at(m, P(d).x, 0.1 + (h - 0.1) / 2, P(d).z, l, h - 0.1, w) }, { color: new THREE.Color(1, 1, 1) }),
    grille: inst(box, S.mats.grille, cs, (d, i, m) => { const [l, w, h] = sz(d); at(m, P(d).x - l * 0.18, 0.1 + h * 0.45, P(d).z + w / 2 + 0.006, l * 0.55, h * 0.6, 0.01) }),
    grilleBack: inst(box, S.mats.grille, cs, (d, i, m) => { const [l, w, h] = sz(d); at(m, P(d).x - l / 2 - 0.006, 0.1 + h * 0.45, P(d).z, 0.01, h * 0.6, w * 0.8) }),
    panel: inst(box, S.mats.panel, cs, (d, i, m) => { const [l, w, h] = sz(d); at(m, P(d).x + l * 0.3, 0.1 + h * 0.62, P(d).z + w / 2 + 0.012, l * 0.26, h * 0.32, 0.02) }),
    screen: inst(box, S.mats.screen, cs, (d, i, m) => { const [l, w, h] = sz(d); at(m, P(d).x + l * 0.3, 0.1 + h * 0.68, P(d).z + w / 2 + 0.025, l * 0.18, h * 0.1, 0.01) }, { pick: false, shadow: false }),
    lamp: inst(new THREE.SphereGeometry(0.06, 16, 12), S.mats.lamp, cs, (d, i, m) => { const [l, w, h] = sz(d); at(m, P(d).x + l * 0.3, 0.1 + h * 0.53, P(d).z + w / 2 + 0.04, 1, 1, 1) }, { color: C.off, pick: false, shadow: false }),
    fanRing: inst(new THREE.TorusGeometry(0.5, 0.04, 8, 32), S.mats.dark, cs, (d, i, m) => { const [l, w, h] = sz(d); const r = Math.min(l, w) * 0.34; Q.setFromAxisAngle(V.set(1, 0, 0), Math.PI / 2); m.compose(SC.set(P(d).x - l * 0.18, h + 0.02, P(d).z), Q, new THREE.Vector3(r * 2, r * 2, 1)) }, { pick: false }),
    fan: inst(new THREE.BoxGeometry(1, 0.02, 0.16), S.mats.dark, cs.flatMap((d) => [d, d]), () => {}, { pick: false }),
    ring: inst(new THREE.RingGeometry(0.62, 0.7, 48), S.mats.ring, cs, (d, i, m) => { const [l, w] = sz(d); Q.setFromAxisAngle(V.set(1, 0, 0), -Math.PI / 2); m.compose(SC.set(P(d).x, 0.012, P(d).z), Q, new THREE.Vector3(Math.max(l, w) * 1.05, Math.max(l, w) * 1.05, 1)) }, { color: C.off, pick: false, shadow: false }),
    angle: cs.map(() => Math.random() * Math.PI),
  }
  // ---- 储气罐 ----
  const ts = byType('tank')
  for (const d of ts) { // 罐的尺寸各不相同（球头不能非等比缩放），每台单独一个 mesh
    const [l, , h] = sz(d)
    const m = new THREE.Mesh(new THREE.CapsuleGeometry(l / 2, Math.max(0.01, h - l), 8, 28), S.mats.tank)
    m.position.set(P(d).x, 0.25 + h / 2, P(d).z)
    m.castShadow = m.receiveShadow = true
    m.userData.id = d.id
    root.add(m); S.pick.push(m)
  }
  inst(cyl, S.mats.dark, ts, (d, i, m) => { const [l] = sz(d); at(m, P(d).x, 0.13, P(d).z, l * 0.8, 0.26, l * 0.8) }, { pick: false })
  // 储气罐压力带：罐前的竖条（压力条 + 低于下限红区 + 超上限警示区 + 加载 / 卸载设定环）
  S.tanks = []
  for (const d of ts) {
    const s = bandScale(d.band)
    if (!s || !d.has_points) continue
    const [l, , h] = sz(d)
    const H = h * 0.7, y0 = 0.25 + (h - H) / 2, x = P(d).x, z = P(d).z + l / 2 + 0.12
    const g = new THREE.Group()
    g.position.set(x, y0, z)
    const bar = (y1, y2, mat, w = 0.1, dz = 0) => { const m = new THREE.Mesh(box, mat); m.scale.set(w, Math.max(0.001, y2 - y1), 0.03); m.position.set(0, (y1 + y2) / 2, dz); g.add(m); return m }
    bar(0, H, S.mats.track, 0.14, -0.01)
    bar(0, s.f(d.band.low_mpa) * H, S.mats.zoneLow, 0.14, 0)
    bar(s.f(d.band.high_mpa) * H, H, S.mats.zoneHigh, 0.14, 0)
    const fill = bar(0, 0.001, S.mats.fill.clone(), 0.08, 0.02)
    const ringAt = (p) => {
      const r = new THREE.Mesh(new THREE.TorusGeometry(l / 2 + 0.015, 0.012, 6, 48), S.mats.setline)
      r.rotation.x = Math.PI / 2
      r.position.set(x, y0 + s.f(p) * H, P(d).z)
      root.add(r)
    }
    ringAt(d.band.load_mpa)
    ringAt(d.band.unload_mpa)
    root.add(g)
    S.tanks.push({ id: d.id, fill, H, s })
  }
  // ---- 过滤器 ----
  const fs = byType('filter')
  inst(cyl, S.mats.body, fs, (d, i, m) => { const [l, , h] = sz(d); at(m, P(d).x, PIPE_Y - h * 0.3, P(d).z, l, h * 0.75, l) })
  inst(cyl, S.mats.dark, fs, (d, i, m) => { const [l, , h] = sz(d); at(m, P(d).x, PIPE_Y + 0.04, P(d).z, l * 1.25, 0.14, l * 1.25) }, { pick: false })
  inst(cyl, S.mats.dark, fs, (d, i, m) => { const [l] = sz(d); at(m, P(d).x, PIPE_Y / 2 - 0.2, P(d).z, 0.05, PIPE_Y - 0.2, 0.05) }, { pick: false })
  // ---- 冷干机 ----
  const ds = byType('dryer')
  inst(box, S.mats.body, ds, (d, i, m) => { const [l, w, h] = sz(d); at(m, P(d).x, h / 2, P(d).z, l, h, w) })
  inst(box, S.mats.louver, ds, (d, i, m) => { const [l, w, h] = sz(d); at(m, P(d).x, h * 0.5, P(d).z + w / 2 + 0.006, l * 0.8, h * 0.6, 0.01) }, { pick: false })
  // ---- 联控柜 ----
  const cc = byType('controller')
  inst(box, S.mats.cabinet, cc, (d, i, m) => { const [l, w, h] = sz(d); at(m, P(d).x, h / 2, P(d).z, l, h, w) })
  inst(box, S.mats.screen, cc, (d, i, m) => { const [l, w, h] = sz(d); at(m, P(d).x, h * 0.72, P(d).z + w / 2 + 0.006, l * 0.5, h * 0.14, 0.01) }, { pick: false, shadow: false })
  // ---- 传感器 ----
  const ss = byType('sensor')
  inst(box, S.mats.panel, ss, (d, i, m) => { at(m, P(d).x, 1.3, P(d).z, 0.24, 0.3, 0.12) })
  inst(cyl, S.mats.dark, ss, (d, i, m) => { at(m, P(d).x, 0.6, P(d).z, 0.04, 1.2, 0.04) }, { pick: false })
  // ---- 总管 / 车间 ----
  for (const d of byType('header')) {
    const [l] = sz(d)
    const p = new THREE.Mesh(cyl, S.mats.pipeIdle)
    p.scale.set(0.2, l, 0.2); p.rotation.z = Math.PI / 2; p.position.set(P(d).x, PIPE_Y, P(d).z)
    p.userData.id = d.id; p.castShadow = true
    root.add(p); S.pick.push(p)
    const gauge = new THREE.Mesh(cyl, S.mats.body)
    gauge.scale.set(0.16, 0.05, 0.16); gauge.rotation.x = Math.PI / 2; gauge.position.set(P(d).x, PIPE_Y + 0.32, P(d).z + 0.03)
    const stem = new THREE.Mesh(cyl, S.mats.dark)
    stem.scale.set(0.03, 0.22, 0.03); stem.position.set(P(d).x, PIPE_Y + 0.15, P(d).z)
    gauge.userData.id = d.id
    root.add(gauge, stem); S.pick.push(gauge)
  }
  for (const d of byType('workshop')) {
    const [l, w, h] = sz(d)
    const wall = new THREE.Mesh(box, S.mats.wall)
    wall.scale.set(l, h, w); wall.position.set(P(d).x, h / 2, P(d).z)
    wall.userData.id = d.id
    root.add(wall); S.pick.push(wall)
  }

  // ---- 管道（正交走线；UV 按长度缩放，共用一张滚动贴图）----
  S.links = []
  const out = (d) => { const [l] = sz(d); const p = P(d); return d.type === 'workshop' ? new THREE.Vector3(p.x - l / 2, PIPE_Y, p.z) : new THREE.Vector3(p.x + l / 2, PIPE_Y, p.z) }
  const inn = (d) => { const [l] = sz(d); const p = P(d); return new THREE.Vector3(p.x - l / 2, PIPE_Y, p.z) }
  const dev = Object.fromEntries(L.devices.map((d) => [d.id, d]))
  for (const [a, b] of L.links) {
    const A = out(dev[a]), B = inn(dev[b])
    const pts = Math.abs(A.z - B.z) < 0.01 ? [A, B] : (() => { const xm = (A.x + B.x) / 2; return [A, new THREE.Vector3(xm, PIPE_Y, A.z), new THREE.Vector3(xm, PIPE_Y, B.z), B] })()
    const r = dev[a].type === 'compressor' ? 0.055 : 0.075
    const segs = []
    for (let i = 0; i < pts.length - 1; i++) {
      const s = segment(pts[i], pts[i + 1], r)
      if (s) { root.add(s); segs.push(s) }
      if (i > 0) { const j = new THREE.Mesh(new THREE.SphereGeometry(r * 1.05, 12, 8), S.mats.pipeIdle); j.position.copy(pts[i]); root.add(j); segs.push(j) }
    }
    S.links.push({ key: `${a}>${b}`, segs })
  }

  // ---- 告警光圈 / 选中光圈（每台设备一个，按需显示）----
  const halo = new THREE.RingGeometry(0.85, 1, 64)
  S.halos = new Map()
  for (const d of L.devices) {
    const [l, w] = sz(d)
    const r = Math.max(l, w) * 0.85 + 0.25
    const m = new THREE.Mesh(halo, S.mats.haloWarn)
    m.rotation.x = -Math.PI / 2; m.scale.set(r, r, 1); m.position.set(P(d).x, 0.02, P(d).z); m.visible = false
    root.add(m)
    S.halos.set(d.id, m)
    S.devs.set(d.id, { d, p: P(d), size: sz(d), r })
  }
  S.selRing = new THREE.Mesh(halo, S.mats.sel)
  S.selRing.rotation.x = -Math.PI / 2; S.selRing.visible = false
  root.add(S.selRing)

  // ---- 悬浮数据标签（代替表盘指针）----
  for (const d of L.devices) {
    const el = document.createElement('div')
    el.className = `tw3-lbl tw3-t-${d.type}`
    el.addEventListener('pointerdown', (e) => e.stopPropagation())
    el.addEventListener('click', (e) => { e.stopPropagation(); emit('select', d.id) })
    const o = new CSS2DObject(el)
    const [, , h] = sz(d)
    const y = d.type === 'tank' ? h + 0.55 : d.type === 'header' ? PIPE_Y + 0.75 : d.type === 'filter' ? PIPE_Y + 0.45 : h + 0.45
    o.position.set(P(d).x, y, P(d).z)
    root.add(o)
    S.devs.get(d.id).label = el
  }
  // 默认视角
  S.camera.position.copy(S.home.pos)
  S.controls.target.copy(S.home.target)
  S.controls.update()
  S.flyTarget = null
  applyLive()
}

function segment(a, b, r) {
  const len = a.distanceTo(b)
  if (len < 0.01) return null
  const geo = new THREE.CylinderGeometry(r, r, len, 14, 1, true)
  const uv = geo.attributes.uv
  for (let i = 0; i < uv.count; i++) uv.setY(i, uv.getY(i) * len / 0.35) // 0.35 m 一个箭头
  const m = new THREE.Mesh(geo, S.mats.pipeIdle)
  m.position.copy(a).add(b).multiplyScalar(0.5)
  m.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), b.clone().sub(a).normalize()) // +Y（贴图 v 增大方向）= 气流方向
  m.castShadow = true
  return m
}

function makeMaterials() {
  const C = colors()
  const std = (o) => new THREE.MeshStandardMaterial({ roughness: 0.6, metalness: 0.15, ...o })
  S.flowTex = flowTex('#' + C.info.getHexString())
  const m = S.mats = {
    floor: std({ color: 0xffffff, roughness: 0.95, metalness: 0 }),
    body: std({ color: 0xc8cdd2 }),
    dark: std({ color: 0x3a4046, roughness: 0.7 }),
    grille: std({ map: grilleTex(), roughness: 0.8 }),
    louver: std({ map: louverTex() }),
    panel: std({ color: 0x2b3036 }),
    screen: new THREE.MeshBasicMaterial({ color: 0x4f86c6 }),
    lamp: new THREE.MeshBasicMaterial({ color: 0xffffff }),
    ring: new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.85, side: THREE.DoubleSide, depthWrite: false }),
    tank: std({ color: 0xd9dde1, metalness: 0.3, roughness: 0.45 }),
    cabinet: std({ color: 0xb9c0c7 }),
    wall: std({ color: 0x9aa3ab, transparent: true, opacity: 0.35, roughness: 0.9 }),
    pipeIdle: std({ color: 0x8b949c, metalness: 0.4, roughness: 0.4 }),
    pipeFlow: std({ map: S.flowTex, metalness: 0.3, roughness: 0.45 }),
    track: new THREE.MeshBasicMaterial({ color: 0x30363c }),
    zoneLow: new THREE.MeshBasicMaterial({ color: C.crit, transparent: true, opacity: 0.55 }),
    zoneHigh: new THREE.MeshBasicMaterial({ color: C.warn, transparent: true, opacity: 0.55 }),
    fill: new THREE.MeshBasicMaterial({ color: C.good }),
    setline: new THREE.MeshBasicMaterial({ color: C.info }),
    haloWarn: new THREE.MeshBasicMaterial({ color: C.warn, transparent: true, opacity: 0.8, side: THREE.DoubleSide, depthWrite: false }),
    haloCrit: new THREE.MeshBasicMaterial({ color: C.crit, transparent: true, opacity: 0.8, side: THREE.DoubleSide, depthWrite: false }),
    haloInfo: new THREE.MeshBasicMaterial({ color: C.info, transparent: true, opacity: 0.6, side: THREE.DoubleSide, depthWrite: false }),
    sel: new THREE.MeshBasicMaterial({ color: C.info, transparent: true, opacity: 0.95, side: THREE.DoubleSide, depthWrite: false }),
  }
  return m
}

// 主题：一套中性光照不变，只换背景、地面、网格、标签色（标签走 CSS 变量）
function applyTheme() {
  if (!S.scene) return
  const dark = isDark()
  S.scene.background = new THREE.Color(dark ? 0x0b0f13 : 0xeef0f2)
  S.scene.fog = new THREE.Fog(S.scene.background, 30, 70)
  S.mats.floor.color.set(dark ? 0x161c22 : 0xffffff)
  if (S.grid) S.grid.material.opacity = dark ? 0.16 : 0.1
  S.colors = colors()
}

// ---------------- 实时数据 → 场景 ----------------
const tmpC = new THREE.Color()
function applyLive() {
  if (!S.root || !props.layout) return
  const D = props.live?.devices || {}
  const C = S.colors
  const comp = S.comp
  if (comp?.list.length) {
    comp.list.forEach((d, i) => {
      const v = view(D[d.id])
      comp.lamp.setColorAt(i, C[v.cls] || C.off)
      comp.ring.setColorAt(i, C[v.cls] || C.off)
      comp.body.setColorAt(i, tmpC.setRGB(1, 1, 1).multiplyScalar(['off', 'unknown'].includes(v.cls) ? 0.72 : 1))
    })
    comp.lamp.instanceColor.needsUpdate = comp.ring.instanceColor.needsUpdate = comp.body.instanceColor.needsUpdate = true
  }
  const flows = linkFlows(props.layout, props.live)
  for (const l of S.links) { const on = flows.get(l.key); for (const s of l.segs) if (s.geometry.type === 'CylinderGeometry') s.material = on ? S.mats.pipeFlow : S.mats.pipeIdle }
  for (const t of S.tanks) {
    const pv = D[t.id]?.values?.find((x) => x.key === 'p')
    const p = pv?.quality === 'GOOD' ? pv.value : null
    const f = p == null ? 0 : t.s.f(p)
    t.fill.scale.y = Math.max(0.001, f * t.H)
    t.fill.position.y = (f * t.H) / 2
    t.fill.visible = p != null
    t.fill.material.color.copy(C[view(D[t.id]).cls] || C.info)
  }
  for (const [id, h] of S.halos) {
    const a = D[id]?.alarm
    h.visible = !!a
    if (a) h.material = a.severity === 'critical' ? S.mats.haloCrit : a.severity === 'warning' ? S.mats.haloWarn : S.mats.haloInfo
  }
  for (const [id, x] of S.devs) if (x.label) renderLabel(x.label, x.d, D[id])
  applySelected()
  if (props.cruise) cruiseTarget()
}

function esc(s) { return String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]) }
function renderLabel(el, dev, d) {
  const v = view(d)
  const pv = primaryValue(dev, d)
  const head = `<b>${esc(dev.tag || '')}</b> ${esc(dev.name)}`
  let body = ''
  if (dev.type === 'workshop') body = ''
  else if (!dev.has_points) body = '<span class="tw3-nopt">无测点</span>'
  else {
    body = `<span class="tw3-st tw3-c-${v.cls}"><i class="tw3-i tw3-i-${v.icon}"></i>${esc(v.label)}</span>`
    if (pv) body += `<span class="tw3-v"><span class="num">${esc(fmtVal(pv))}</span> <small>${esc(pv.unit || '')}</small><em class="tw-kb tw-kb-${pv.kind}">${pv.kind === 'measured' ? '实测' : pv.kind === 'estimated' ? '估算' : '示意'}</em></span>`
  }
  const alarm = d?.alarm ? `<span class="tw3-al tw3-al-${d.alarm.severity}">${esc(d.alarm.title)}</span>` : ''
  const html = `<div class="tw3-h">${head}</div>${body ? `<div class="tw3-b">${body}</div>` : ''}${alarm}`
  if (el._html !== html) { el.innerHTML = html; el._html = html }
  el.classList.toggle('tw3-sel', props.selected === dev.id)
  el.classList.toggle('tw3-alarm', !!d?.alarm)
}

function applySelected() {
  const x = props.selected && S.devs.get(props.selected)
  if (!S.selRing) return
  S.selRing.visible = !!x
  if (x) { S.selRing.position.set(x.p.x, 0.025, x.p.z); S.selRing.scale.set(x.r + 0.2, x.r + 0.2, 1) }
  for (const [id, y] of S.devs) y.label?.classList.toggle('tw3-sel', props.selected === id)
}

// ---------------- 相机：飞到设备 / 巡航 ----------------
function flyTo(id, dist) {
  const x = S.devs.get(id)
  if (!x || !S.camera) return
  const target = new THREE.Vector3(x.p.x, Math.min(1.2, x.size[2] / 2), x.p.z)
  const r = dist ?? Math.max(5, x.r * 6)
  const dir = S.camera.position.clone().sub(S.controls.target).setY(0).normalize()
  if (dir.lengthSq() < 0.1) dir.set(0, 0, 1)
  const pos = target.clone().add(dir.multiplyScalar(r)).setY(r * 0.75)
  startFly(pos, target)
}
function flyHome() { if (S.home) startFly(S.home.pos.clone(), S.home.target.clone()) }
function startFly(pos, target) {
  S.fly = { t: 0, dur: 1.4, p0: S.camera.position.clone(), t0: S.controls.target.clone(), p1: pos, t1: target }
}
// 巡航：没有告警（警告 / 严重）时绕全站缓慢环绕；有告警飞到最严重的那台并绕它转；告警消失回到全站巡航
function cruiseTarget() {
  let best = null, rank = 1 // 「提示」级（如压力带偏宽）只高亮，不打断巡航
  for (const d of props.layout?.devices || []) {
    const a = props.live?.devices?.[d.id]?.alarm
    const r = a ? SEV_RANK[a.severity] || 0 : 0
    if (r > rank) { rank = r; best = d.id }
  }
  if (best === S.flyTarget) return
  S.flyTarget = best
  if (performance.now() < S.idleUntil) return
  best ? flyTo(best) : flyHome()
}

// ---------------- 渲染循环（页面隐藏时停） ----------------
function loop() {
  S.raf = 0
  if (!S.renderer || document.hidden) { S.running = false; return }
  S.running = true
  const dt = Math.min(0.1, S.clock.getDelta())
  const t = S.clock.elapsedTime
  if (S.flowTex) S.flowTex.offset.y -= dt * 0.9 // 固定速度，不随估算流量变化
  // 风扇：只作「运行」示意
  const comp = S.comp
  if (comp?.fan) {
    const D = props.live?.devices || {}
    const M = new THREE.Matrix4(), Q = new THREE.Quaternion(), P = new THREE.Vector3(), Sc = new THREE.Vector3()
    comp.list.forEach((d, i) => {
      if (D[d.id]?.running) comp.angle[i] += dt * 7
      const [l, w, h] = d.size || DEF_SIZE.compressor
      const x = S.devs.get(d.id).p, r = Math.min(l, w) * 0.66
      for (let k = 0; k < 2; k++) {
        Q.setFromAxisAngle(new THREE.Vector3(0, 1, 0), comp.angle[i] + (k * Math.PI) / 2)
        M.compose(P.set(x.x - l * 0.18, h + 0.03, x.z), Q, Sc.set(r, 1, 1))
        comp.fan.setMatrixAt(i * 2 + k, M)
      }
    })
    comp.fan.instanceMatrix.needsUpdate = true
  }
  // 告警光圈呼吸
  const pulse = 0.45 + 0.4 * (0.5 + 0.5 * Math.sin(t * 4))
  S.mats.haloCrit.opacity = S.mats.haloWarn.opacity = pulse
  S.mats.haloInfo.opacity = 0.25 + pulse * 0.5
  if (S.fly) {
    S.fly.t += dt / S.fly.dur
    const k = S.fly.t >= 1 ? 1 : 1 - Math.pow(1 - S.fly.t, 3)
    S.camera.position.lerpVectors(S.fly.p0, S.fly.p1, k)
    S.controls.target.lerpVectors(S.fly.t0, S.fly.t1, k)
    if (S.fly.t >= 1) S.fly = null
  }
  S.controls.autoRotate = props.cruise && !S.fly && performance.now() >= S.idleUntil
  if (props.cruise && S.flyTarget !== undefined && !S.fly && S.resumePending && performance.now() >= S.idleUntil) {
    S.resumePending = false
    S.flyTarget ? flyTo(S.flyTarget) : flyHome()
  }
  S.controls.update(dt)
  S.renderer.render(S.scene, S.camera)
  S.labels.render(S.scene, S.camera)
  S.raf = requestAnimationFrame(loop)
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
  const hit = ray.intersectObjects(S.pick, false)[0]
  if (!hit) return emit('select', null)
  const id = hit.object.isInstancedMesh ? hit.object.userData.ids[hit.instanceId] : hit.object.userData.id
  emit('select', id || null)
}

// ---------------- 生命周期 ----------------
function init() {
  const el = host.value
  let renderer
  try {
    renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' })
  } catch (e) { emit('error', e); return }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
  renderer.shadowMap.enabled = true
  renderer.shadowMap.type = THREE.PCFSoftShadowMap
  renderer.outputColorSpace = THREE.SRGBColorSpace
  renderer.toneMapping = THREE.ACESFilmicToneMapping
  renderer.toneMappingExposure = 1.05
  el.appendChild(renderer.domElement)
  const labels = new CSS2DRenderer()
  labels.domElement.className = 'tw3-labels'
  el.appendChild(labels.domElement)
  const scene = new THREE.Scene()
  const camera = new THREE.PerspectiveCamera(40, 1, 0.1, 200)
  // 一套中性光照（两个主题共用）
  scene.add(new THREE.HemisphereLight(0xffffff, 0x8a8f94, 1.6))
  const sun = new THREE.DirectionalLight(0xffffff, 2.2)
  sun.position.set(-6, 14, 9)
  sun.castShadow = true
  sun.shadow.mapSize.set(1024, 1024)
  Object.assign(sun.shadow.camera, { left: -16, right: 16, top: 12, bottom: -12, near: 1, far: 40 })
  sun.shadow.bias = -0.0005
  scene.add(sun)
  const controls = new OrbitControls(camera, renderer.domElement)
  controls.enableDamping = true
  controls.maxPolarAngle = Math.PI * 0.47
  controls.minDistance = 3
  controls.maxDistance = 45
  controls.autoRotateSpeed = 0.5
  controls.addEventListener('start', () => { S.idleUntil = performance.now() + 20000; S.fly = null; S.resumePending = true }) // 手动操作后暂停巡航 20 s
  Object.assign(S, { renderer, labels, scene, camera, controls })
  sun.target.position.set(7, 0, 0)
  scene.add(sun.target)
  makeMaterials()
  applyTheme()
  renderer.domElement.addEventListener('pointerdown', onDown)
  renderer.domElement.addEventListener('pointerup', onUp)
  S.ro = new ResizeObserver(resize)
  S.ro.observe(el)
  resize()
  build()
  document.addEventListener('visibilitychange', onVis)
  start()
}
function resize() {
  const el = host.value
  if (!el || !S.renderer) return
  const w = el.clientWidth || 1, h = el.clientHeight || 1
  S.renderer.setSize(w, h)
  S.labels.setSize(w, h)
  S.camera.aspect = w / h
  S.camera.updateProjectionMatrix()
}
function disposeObj(o) {
  o.traverse((x) => {
    if (x.geometry) x.geometry.dispose()
    if (x.isCSS2DObject) x.element.remove()
  })
}
function clearRoot() {
  if (!S.root) return
  disposeObj(S.root)
  S.scene.remove(S.root)
  for (const t of S.tanks) t.fill.material.dispose()
  S.root = null
}
function dispose() {
  cancelAnimationFrame(S.raf)
  S.raf = 0
  document.removeEventListener('visibilitychange', onVis)
  S.ro?.disconnect()
  clearRoot()
  for (const m of Object.values(S.mats)) { m.map?.dispose(); m.dispose() }
  S.flowTex?.dispose()
  S.controls?.dispose()
  if (S.renderer) {
    S.renderer.domElement.removeEventListener('pointerdown', onDown)
    S.renderer.domElement.removeEventListener('pointerup', onUp)
    S.renderer.dispose()
    S.renderer.forceContextLoss()
    S.renderer.domElement.remove()
  }
  S.labels?.domElement.remove()
  Object.assign(S, { renderer: null, labels: null, scene: null, camera: null, controls: null, comp: null, mats: {} })
}

watch(() => props.layout, build)
watch(() => props.live, applyLive)
watch(() => props.selected, applySelected)
watch(() => props.theme, () => {
  // 状态色是 CSS 变量，主题切换后重读；材质颜色同步
  applyTheme()
  const C = S.colors
  S.mats.zoneLow?.color.copy(C.crit); S.mats.zoneHigh?.color.copy(C.warn); S.mats.setline?.color.copy(C.info)
  applyLive()
})
watch(() => props.cruise, (c) => { if (c) { S.flyTarget = undefined; cruiseTarget() } })
onMounted(init)
onBeforeUnmount(dispose)
defineExpose({ flyTo, flyHome })
</script>

<template>
  <div ref="host" class="tw3"></div>
</template>

<style>
.tw3{position:relative;width:100%;height:100%;overflow:hidden;touch-action:none}
.tw3 canvas{display:block}
.tw3-labels{position:absolute;inset:0;pointer-events:none}
.tw3-lbl{pointer-events:auto;cursor:pointer;font-size:12px;line-height:1.35;color:var(--ink-1);background:color-mix(in srgb,var(--panel) 88%,transparent);border:1px solid var(--line);padding:4px 8px;white-space:nowrap;box-shadow:0 2px 10px rgba(0,0,0,.18);transform-origin:50% 100%;user-select:none}
[data-theme="light"] .tw3-lbl{border-radius:6px}
[data-theme="dark"] .tw3-lbl{border-radius:2px}
.tw3-lbl b{font-family:var(--font-mono);font-weight:500;color:var(--ink-2)}
.tw3-h{font-size:12px}
.tw3-b{display:flex;align-items:center;gap:10px;margin-top:1px}
.tw3-st{display:inline-flex;align-items:center;gap:5px;font-weight:600}
.tw3-v{display:inline-flex;align-items:baseline;gap:2px}
.tw3-v .num{font-size:14px}
.tw3-v small{color:var(--muted);font-size:12px}
.tw3-v .tw-kb{margin-left:6px;font-style:normal;align-self:center}
.tw3-nopt{color:var(--muted);font-style:italic}
.tw3-i{display:inline-block;width:9px;height:9px;border-radius:50%;background:currentColor}
.tw3-i-ring{background:none;border:2px solid currentColor}
.tw3-i-square{border-radius:1px}
.tw3-i-unlink,.tw3-i-question{background:none;border:1.5px dashed currentColor}
.tw3-i-none{display:none}
.tw3-c-good{color:var(--st-good)}.tw3-c-warn{color:var(--st-warn)}.tw3-c-crit{color:var(--st-crit)}
.tw3-c-off,.tw3-c-unknown,.tw3-c-none{color:var(--st-off)}.tw3-c-info{color:var(--series-1)}
.tw3-al{display:block;margin-top:2px;font-size:12px;font-weight:600}
.tw3-al-critical{color:var(--st-crit)}.tw3-al-warning{color:var(--st-warn)}.tw3-al-info{color:var(--series-1)}
.tw3-alarm{border-color:var(--st-warn)}
.tw3-sel{border-color:var(--series-1);box-shadow:0 0 0 1px var(--series-1),0 2px 10px rgba(0,0,0,.18)}
.tw3-t-workshop{opacity:.85}
</style>
