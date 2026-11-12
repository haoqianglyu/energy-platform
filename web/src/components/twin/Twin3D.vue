<script setup>
// 3D 孪生（Three.js），和 2D 共用 layout / live。模型在 twin/models3d.js（登录页也用同一套）。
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
import { ref, watch, onMounted, onBeforeUnmount, markRaw } from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { linkFlows, view, primaryValue, fmtVal, SEV_RANK, SEV_NAME } from '../../twin/state.js'
import { createKit, buildPlant, tankGauge } from '../../twin/models3d.js'
import { extendKitLab } from '../../twin/labModels3d.js'
import { kindShort, simStation } from '../../twin/sim.js'
import { cssVar } from '../../format.js'

const props = defineProps({
  layout: Object, live: Object, selected: String, theme: String,
  cruise: { type: Boolean, default: false },
  insets: { type: Object, default: () => ({ top: 0, right: 0, bottom: 0, left: 0 }) },
})
const emit = defineEmits(['select', 'error', 'shot'])
const host = ref(null)
const labelLayer = ref(null)
const leaderSvg = ref(null)

const S = markRaw({
  renderer: null, scene: null, camera: null, controls: null, kit: null, plant: null, raf: 0, clock: new THREE.Clock(),
  ro: null, pick: [], tanks: [], halos: new Map(), selRing: null, colors: {}, labels: new Map(), offset: { x: 0, y: 0 },
  fly: null, idleUntil: 0, shot: -1, shotUntil: 0, shotList: [], lastWorst: 0, running: false, failed: false, W: 1, H: 1,
})
const HOLD_MS = 8000, IDLE_MS = 20000

function colors() {
  const c = (n, f) => new THREE.Color(cssVar(n) || f)
  return {
    good: c('--st-good', '#0ca30c'), warn: c('--st-warn', '#fab219'), crit: c('--st-crit', '#d03b3b'), off: c('--st-off', '#6b747c'),
    unknown: c('--st-off', '#6b747c'), none: c('--st-off', '#6b747c'), neutral: c('--ink-2', '#a3abb3'), info: c('--st-info', '#8d98a5'),
    sel: c('--sel', '#ffffff'), flow: cssVar('--q-flow') || '#1a9e93',
  }
}
const isDark = () => props.theme !== 'light'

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
    S.kit = createKit({ dark: isDark(), flowColor: S.colors.flow })
    if (props.layout.models3d === 'lab') extendKitLab(S.kit)   // 实验台：小型无油机、调压过滤器、分气块、导轨小件、货架
    const plant = S.plant = buildPlant(props.layout, S.kit)
    S.scene.add(plant.root)
    S.pick = []
    plant.root.traverse((o) => { if (o.isMesh && o.userData.id && !o.userData.isOutline) S.pick.push(o) })
    // 储气罐悬浮刻度牌（有压力测点 + 压力带）
    S.tanks = []
    for (const [id, x] of plant.devices) {
      if (x.d.type !== 'tank' || !x.d.has_points || !x.d.band) continue
      const g = tankGauge(S.kit, x.d.band, { title: `${x.d.tag || ''} 罐压` })
      g.sprite.scale.set(1.05, 2.1, 1)
      g.sprite.position.set(x.p.x + x.size[0] / 2 + 0.85, 0.35 + x.size[2] * 0.5, x.p.z + 0.35)
      plant.root.add(g.sprite)
      S.tanks.push({ id, g })
      x.box = x.box.clone().expandByPoint(new THREE.Vector3(g.sprite.position.x + 0.55, g.sprite.position.y + 1.05, g.sprite.position.z))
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

function clearPlant() {
  if (S.plant) S.scene?.remove(S.plant.root)
  S.kit?.dispose()
  S.kit = null; S.plant = null; S.tanks = []; S.halos = new Map(); S.pick = []
  for (const l of S.labels.values()) l.el.remove()
  S.labels = new Map()
  if (leaderSvg.value) leaderSvg.value.innerHTML = ''
}

// ---------------- 取景：view offset + 包围盒二分 ----------------
function safeRect() {
  const W = S.W, H = S.H, i = props.insets || {}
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
    let lo = 1, hi = 120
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
function goHome(animate = true) {
  if (!S.plant) return
  const f = frame(allBoxes(), DIR_HOME)
  S.homeDist = f.pos.distanceTo(f.target)
  animate ? startFly(f) : jump(f)
}
function jump(f) { S.camera.position.copy(f.pos); S.controls.target.copy(f.target); setOffset(f.off); S.controls.update() }
function startFly(f, dur = 1.6) {
  S.fly = { t: 0, dur, p0: S.camera.position.clone(), t0: S.controls.target.clone(), o0: { ...S.offset }, ...f }
}
function flyToDevice(id) {
  const x = S.plant?.devices.get(id)
  if (!x) return
  const box = x.box.clone().expandByVector(new THREE.Vector3(x.size[0] * 0.7 + 0.6, 0.3, x.size[1] * 0.7 + 0.6))
  const cur = S.camera.position.clone().sub(S.controls.target).setY(0)
  const dir = cur.lengthSq() < 0.01 ? DIR_HOME.clone() : cur.normalize().setY(0.85)
  startFly(frame(box, dir))
}
function flyToBox(box, dir) { startFly(frame(box, dir)) }

// ---------------- 巡航分镜 ----------------
function buildShots() {
  const P = S.plant
  const comps = [...P.devices.values()].filter((x) => x.d.type === 'compressor')
  const tank = [...P.devices.values()].find((x) => x.d.type === 'tank' && x.d.has_points)
  S.shotList = [
    { name: 'home', run: () => goHome(), caption: captionHome },
    comps.length && { name: 'compressors', run: () => flyToBox(comps.map((x) => x.box.clone().expandByScalar(0.25)), new THREE.Vector3(-1, 0.62, 0.7)), caption: captionComps },
    tank && { name: 'tank', run: () => flyToBox(tank.box.clone().expandByScalar(0.45), new THREE.Vector3(0.25, 0.42, 1)), caption: () => captionTank(tank.d) },
    { name: 'alarm', run: () => { const id = worstAlarm(1); if (id) flyToDevice(id) }, caption: captionAlarm, when: () => !!worstAlarm(1) },
  ].filter(Boolean)
}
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
    return `${d.tag || d.id} ${view(x).label}${pv && pv.value != null && x?.running ? ' ' + fmtVal(pv) + ' kW' : ''}`
  }).join(' · ')
}
function captionTank(d) {
  const pv = primaryValue(d, L(d.id)), b = d.band
  return `储气罐 ${d.tag || ''} 压力带 · 当前 ${pv && pv.value != null ? fmtVal(pv) + ' MPa' : '—'}，加载 ${b.load_mpa} / 卸载 ${b.unload_mpa}（人工录入，带宽 ${(b.unload_mpa - b.load_mpa).toFixed(2)} MPa）`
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

function esc(s) { return String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]) }
function buildLabels() {
  const layer = labelLayer.value
  if (!layer) return
  const prio = { compressor: 5, tank: 4, header: 4, controller: 1, workshop: 1 }
  for (const [id, x] of S.plant.devices) {
    const el = document.createElement('div')
    el.className = `tw3-lbl tw3-t-${x.d.type}`
    el.addEventListener('click', (e) => { e.stopPropagation(); emit('select', id) })
    layer.appendChild(el)
    S.labels.set(id, { el, x, prio: prio[x.d.type] ?? 2, html: '', w: 0, h: 0, compact: null })
  }
}
function renderLabel(lb, d) {
  const dev = lb.x.d
  const v = view(d)
  const pv = primaryValue(dev, d)
  const dot = dev.type === 'workshop' || !dev.has_points ? '' : `<i class="tw3-i tw3-i-${v.icon} tw3-c-${v.cls}"></i>`
  const head = dev.tag ? `<span class="tw3-h">${dot}<b>${esc(dev.tag)}</b><span class="tw3-n"> ${esc(dev.name)}</span></span>`
    : `<span class="tw3-h">${dot}<b>${esc(dev.name)}</b></span>`
  let body = ''
  if (dev.type !== 'workshop') {
    if (!dev.has_points) body = '<span class="tw3-nopt">无测点</span>'
    else {
      body = `<span class="tw3-st tw3-c-${v.cls}">${esc(v.label)}</span>`
      if (pv) body += `<span class="tw3-v"><span class="num">${esc(fmtVal(pv))}</span> <small>${esc(pv.unit || '')}</small><em class="tw-kb tw-kb-${pv.kind}">${esc(kindShort(pv.kind, simStation.value))}</em></span>`
    }
  }
  const alarm = d?.alarm ? `<span class="tw3-al tw3-al-${d.alarm.severity}"><i></i>${esc(SEV_NAME[d.alarm.severity])} · ${esc(d.alarm.title)}</span>` : ''
  const html = `${head}${body ? `<div class="tw3-b">${body}</div>` : ''}${alarm}`
  if (lb.html !== html) { lb.el.innerHTML = html; lb.html = html; lb.w = 0 }
  lb.el.classList.toggle('tw3-alarm', !!d?.alarm)
  lb.alarm = !!d?.alarm
}
function applySelected() {
  const id = props.selected
  const x = id && S.plant?.devices.get(id)
  if (!S.selRing) return
  S.selRing.visible = !!x
  if (x) { S.selRing.position.set(x.p.x, 0.016, x.p.z); S.selRing.scale.set(x.r + 0.12, x.r + 0.12, 1) }
  for (const [did, y] of S.plant.devices) for (const o of y.model.outlines || []) o.material = did === id ? S.kit.mat.selEdge : S.kit.mat.edge
  for (const [did, lb] of S.labels) lb.el.classList.toggle('tw3-sel', did === id)
}

// ---------------- 标签屏幕空间避让 ----------------
const tmpV = new THREE.Vector3()
const OFFS = [[0, 0], [0, -30], [0, -60], [-70, -14], [70, -14], [-70, -44], [70, -44], [0, -90], [-120, -30], [120, -30]]
function layoutLabels() {
  if (!S.plant || !labelLayer.value) return
  const camPos = S.camera.position
  const homeDist = S.homeDist || 20
  const items = []
  for (const [id, lb] of S.labels) {
    tmpV.copy(lb.x.anchor).project(S.camera)
    const axp = (tmpV.x + 1) / 2 * S.W
    // 锚点被侧边栏挡住的设备不显示标签（不硬塞进可见区，避免和别的标签叠）
    const vis = tmpV.z < 1 && tmpV.x > -1.1 && tmpV.x < 1.1 && tmpV.y > -1.1 && tmpV.y < 1.1 && axp < S.W - ((props.insets || {}).right || 0) - 8
    if (!vis) { lb.el.style.display = 'none'; continue }
    lb.el.style.display = ''
    const dist = camPos.distanceTo(lb.x.anchor)
    const sel = props.selected === id
    const compact = !sel && !lb.alarm && dist > homeDist * 0.62
    if (compact !== lb.compact) { lb.el.classList.toggle('tw3-compact', compact); lb.compact = compact; lb.w = 0 }
    if (!lb.w) { lb.w = lb.el.offsetWidth; lb.h = lb.el.offsetHeight }
    items.push({ lb, id, ax: (tmpV.x + 1) / 2 * S.W, ay: (1 - tmpV.y) / 2 * S.H, p: (sel ? 100 : 0) + (lb.alarm ? 50 : 0) + lb.prio, depth: tmpV.z })
  }
  items.sort((a, b) => b.p - a.p || a.depth - b.depth)
  const placed = []
  const R = props.insets || {}
  // 储气罐刻度牌也是障碍物：标签不压在它上面
  for (const t of S.tanks) {
    const sp = t.g.sprite
    const c = tmpV.copy(sp.position).project(S.camera)
    if (c.z >= 1) continue
    const cx = (c.x + 1) / 2 * S.W, cy = (1 - c.y) / 2 * S.H
    const top = tmpV.copy(sp.position).setY(sp.position.y + sp.scale.y / 2).project(S.camera)
    const hh = Math.abs(cy - (1 - top.y) / 2 * S.H)
    placed.push([cx - hh / 2, cy - hh, cx + hh / 2, cy + hh])
  }
  const lines = []
  for (const it of items) {
    const { w, h } = it.lb
    let best = null, bestO = Infinity
    for (const [dx, dy] of OFFS) {
      const x0 = it.ax + dx - w / 2, y0 = it.ay + dy - h - 10
      const rect = [x0, y0, x0 + w, y0 + h]
      let o = 0
      for (const q of placed) o += Math.max(0, Math.min(rect[2], q[2]) - Math.max(rect[0], q[0]) + 4) * Math.max(0, Math.min(rect[3], q[3]) - Math.max(rect[1], q[1]) + 4)
      if (rect[1] < (R.top || 0) || rect[0] < 0 || rect[2] > S.W - (R.right || 0)) o += w * h * 0.5
      if (o < bestO) { bestO = o; best = rect }
      if (o === 0) break
    }
    // 不进 KPI 条 / 底部字幕 / 侧边栏区域：夹回可见区
    const minY = (R.top || 0) + 4, maxY = S.H - (R.bottom || 0) - h - 4
    if (best[1] < minY) { const d = minY - best[1]; best = [best[0], best[1] + d, best[2], best[3] + d] }
    if (best[1] > maxY) { const d = best[1] - maxY; best = [best[0], best[1] - d, best[2], best[3] - d] }
    const maxX = S.W - (R.right || 0) - w - 4
    if (best[0] > maxX) { const d = best[0] - maxX; best = [best[0] - d, best[1], best[2] - d, best[3]] }
    if (best[0] < 4) { const d = 4 - best[0]; best = [best[0] + d, best[1], best[2] + d, best[3]] }
    placed.push(best)
    it.lb.el.style.transform = `translate(${Math.round(best[0])}px,${Math.round(best[1])}px)`
    const bx = (best[0] + best[2]) / 2, by = best[3]
    if (Math.hypot(bx - it.ax, by - it.ay) > 16) lines.push(`<line x1="${it.ax.toFixed(1)}" y1="${it.ay.toFixed(1)}" x2="${Math.max(best[0] + 6, Math.min(best[2] - 6, it.ax)).toFixed(1)}" y2="${by.toFixed(1)}"/>`)
    lines.push(`<circle cx="${it.ax.toFixed(1)}" cy="${it.ay.toFixed(1)}" r="2.2"/>`)
  }
  const svg = lines.join('')
  if (leaderSvg.value && leaderSvg.value._svg !== svg) { leaderSvg.value.innerHTML = svg; leaderSvg.value._svg = svg }
}

// ---------------- 渲染循环（页面隐藏时停） ----------------
function loop() {
  S.raf = 0
  if (!S.renderer || document.hidden) { S.running = false; return }
  S.running = true
  try {
    const dt = Math.min(0.1, S.clock.getDelta())
    const t = S.clock.elapsedTime
    if (S.kit) S.kit.tex.flow.offset.y -= dt * 0.9 // 固定速度，只表示通断和方向
    const pulse = 0.35 + 0.45 * (0.5 + 0.5 * Math.sin(t * 4))
    if (S.haloMats) { S.haloMats.critical.opacity = S.haloMats.warning.opacity = pulse; S.haloMats.info.opacity = 0.25 + pulse * 0.4 }
    if (S.fly) {
      S.fly.t += dt / S.fly.dur
      const k = S.fly.t >= 1 ? 1 : 1 - Math.pow(1 - S.fly.t, 3)
      S.camera.position.lerpVectors(S.fly.p0, S.fly.pos, k)
      S.controls.target.lerpVectors(S.fly.t0, S.fly.target, k)
      setOffset({ x: S.fly.o0.x + (S.fly.off.x - S.fly.o0.x) * k, y: S.fly.o0.y + (S.fly.off.y - S.fly.o0.y) * k })
      if (S.fly.t >= 1) S.fly = null
    }
    cruiseTick(performance.now())
    S.controls.update(dt)
    S.renderer.render(S.scene, S.camera)
    layoutLabels()
  } catch (e) { return fail(e) }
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
  emit('select', hit?.object.userData.id || null)
}
function onLost(e) { e.preventDefault(); fail(new Error('WebGL context lost')) }

// ---------------- 生命周期 ----------------
function init() {
  try {
    const el = host.value
    const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' })
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    renderer.shadowMap.enabled = true
    renderer.shadowMap.type = THREE.PCFShadowMap
    renderer.outputColorSpace = THREE.SRGBColorSpace
    renderer.toneMapping = THREE.ACESFilmicToneMapping
    renderer.toneMappingExposure = 1.0
    el.insertBefore(renderer.domElement, el.firstChild)
    renderer.domElement.addEventListener('webglcontextlost', onLost)
    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 300)
    scene.add(new THREE.HemisphereLight(0xe4ebf2, 0x2a3036, 1.25))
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
    const controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.maxPolarAngle = Math.PI * 0.47
    controls.minDistance = 2.5
    controls.maxDistance = 70
    controls.addEventListener('start', () => { S.idleUntil = performance.now() + IDLE_MS; S.fly = null; S.shotUntil = 0; S.shot = -1 })
    Object.assign(S, { renderer, scene, camera, controls, failed: false })
    applyTheme()
    renderer.domElement.addEventListener('pointerdown', onDown)
    renderer.domElement.addEventListener('pointerup', onUp)
    S.ro = new ResizeObserver(resize)
    S.ro.observe(el)
    resize()
    build()
    if (S.plant) {
      sun.target.position.copy(S.plant.center)
      scene.add(sun.target)
      const c = S.plant.center
      sun.position.set(c.x - 5, 16, c.z + 10)
    }
    document.addEventListener('visibilitychange', onVis)
    start()
  } catch (e) { fail(e) }
}
function applyTheme() {
  if (!S.scene) return
  const bg = new THREE.Color(isDark() ? 0x0b0f13 : 0xeef0f2)
  S.scene.background = bg
  S.scene.fog = new THREE.Fog(bg, 40, 95)
}
function resize() {
  const el = host.value
  if (!el || !S.renderer) return
  S.W = el.clientWidth || 1; S.H = el.clientHeight || 1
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
  const f = frame(allBoxes(), DIR_HOME)
  S.homeDist = f.pos.distanceTo(f.target)
  if (props.cruise && S.shot >= 0 && S.shotList[S.shot]) return S.shotList[S.shot].run()
  animate ? startFly(f) : jump(f)
}
function dispose() {
  cancelAnimationFrame(S.raf)
  S.raf = 0
  document.removeEventListener('visibilitychange', onVis)
  S.ro?.disconnect()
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
  if (id) { S.idleUntil = performance.now() + 4000; flyToDevice(id) } else { S.shotUntil = 0; props.cruise ? (S.shot = -1) : goHome() }
})
watch(() => props.insets, () => refit(true), { deep: true })
watch(() => props.theme, () => { applyTheme(); build() })
watch(() => props.cruise, (c) => { if (c) { S.shot = -1; S.shotUntil = 0 } })
onMounted(init)
onBeforeUnmount(dispose)
defineExpose({ goHome, flyToDevice })
</script>

<template>
  <div ref="host" class="tw3">
    <svg ref="leaderSvg" class="tw3-leaders" aria-hidden="true"></svg>
    <div ref="labelLayer" class="tw3-labels"></div>
  </div>
</template>

<style>
.tw3{position:relative;width:100%;height:100%;overflow:hidden;touch-action:none}
.tw3 canvas{display:block}
.tw3-leaders{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
.tw3-leaders line{stroke:var(--ink-2);stroke-width:1;opacity:.7}
.tw3-leaders circle{fill:var(--ink-1);opacity:.85}
.tw3-labels{position:absolute;inset:0;pointer-events:none}
.tw3-lbl{position:absolute;left:0;top:0;pointer-events:auto;cursor:pointer;font-size:12px;line-height:1.35;color:var(--ink-1);background:color-mix(in srgb,var(--panel) 90%,transparent);border:1px solid var(--line);padding:4px 8px;white-space:nowrap;box-shadow:0 2px 10px rgba(0,0,0,.25);user-select:none;will-change:transform}
[data-theme="light"] .tw3-lbl{border-radius:6px}
[data-theme="dark"] .tw3-lbl{border-radius:3px}
.tw3-lbl b{font-family:var(--font-mono);font-weight:600;color:var(--ink-1)}
.tw3-h{display:inline-flex;align-items:center;gap:5px;font-size:12px}
.tw3-n{color:var(--ink-2)}
.tw3-b{display:flex;align-items:center;gap:10px;margin-top:2px}
.tw3-st{font-weight:600}
.tw3-v{display:inline-flex;align-items:baseline;gap:2px}
.tw3-v .num{font-size:15px}
.tw3-v small{color:var(--muted);font-size:12px}
.tw3-v .tw-kb{margin-left:6px;font-style:normal;align-self:center}
.tw3-nopt{color:var(--muted);font-style:italic}
.tw3-compact{padding:2px 7px}
.tw3-compact .tw3-n,.tw3-compact .tw3-b{display:none}
.tw3-i{display:inline-block;width:9px;height:9px;border-radius:50%;background:currentColor;flex-shrink:0}
.tw3-i-ring{background:none;border:2px solid currentColor}
.tw3-i-square{border-radius:1px}
.tw3-i-unlink,.tw3-i-question{background:none;border:1.5px dashed currentColor}
.tw3-i-none{display:none}
.tw3-c-good{color:var(--st-good)}.tw3-c-warn{color:var(--st-warn)}.tw3-c-crit{color:var(--st-crit)}
.tw3-c-off,.tw3-c-unknown,.tw3-c-none{color:var(--st-off)}.tw3-c-neutral{color:var(--ink-2)}
.tw3-al{display:flex;align-items:center;gap:5px;margin-top:3px;font-size:12px;font-weight:600;color:var(--ink-1)}
.tw3-al i{width:8px;height:8px;flex-shrink:0}
.tw3-al-critical i{background:var(--st-crit)}
.tw3-al-warning i{width:0;height:0;border-left:5px solid transparent;border-right:5px solid transparent;border-bottom:9px solid var(--st-warn)}
.tw3-al-info i{border-radius:50%;border:2px solid var(--st-info)}
.tw3-alarm{border-color:var(--st-warn)}
.tw3-sel{border-color:var(--sel);box-shadow:0 0 0 1px var(--sel),0 2px 10px rgba(0,0,0,.25)}
</style>
