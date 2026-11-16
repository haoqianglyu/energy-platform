<script setup>
// 3D 图元库（原「模型库」，二期改名，免得和管理平台的「型号库」混；只给平台管理员）：通用 3D 模型库（twin/library → web/src/twin/library/models.js）的陈列页搬进平台。
// - 权限：路由守卫按角色拦（nav.js roles），数据接口 /api/admin/model-library 后端再校验 platform_admin（非管理员 403）。
// - 主题：跟平台深 / 浅色走（lib.setTheme），不再有自己的主题按钮。
// - 一个 WebGL 画布 fixed 盖在页面上（pointer-events: none），按每个格子的位置 scissor 渲染；
//   裁剪上沿 = 本页工具栏底边（原陈列页详情右栏被页头挡住：详情改成页面内的两栏，不再 fixed 盖全屏）。
// - 网格里的格子在视口外不画；详情打开时只画详情一个视图。离开页面释放全部 GPU 资源。
import { ref, computed, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { createLibrary, SPECS, STATUSES, STATUS_LABEL } from '../twin/library/models.js'
import { theme } from '../theme.js'
import { getModelLibrary } from '../api/client.js'
import PageHeader from '../components/kd/PageHeader.vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { Separator } from '@/components/ui/separator'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { ArrowLeft, Box, Play, DoorOpen, Waypoints, ShieldAlert } from '@lucide/vue'

const VARIANTS = [
  ['ballValve', { actuator: 'electric', dn: 50, ends: 'flange' }, '电动 · DN50 法兰'],
  ['pressureTransmitter', { style: 'display' }, '带表头'],
  ['networkSwitch', { ports: 24, rack: true, sfp: 2 }, '24 口 1U'],
  ['networkSwitch', { ports: 5, width: 100, depth: 98 }, '5 口桌面（100 × 98）'],
  ['edgeGateway', { antennas: 2, ethPorts: 4, mount: 'wall' }, '壁挂 · 双天线'],
  ['wirelessSensor', { antenna: 'stub', probe: true }, '外置天线 + 探头'],
  ['wireDuct', { cover: false }, '无盖板'],
  ['controlCabinet', { open: true, doors: 2 }, '开门'],
  ['centrifugalPump', { type: 'inline', dn: 65 }, '立式管道泵'],
  ['coolingTower', { type: 'round', width: 2600, depth: 2600, height: 3600 }, '圆形逆流'],
  ['chiller', { compressor: 'centrifugal', length: 4200 }, '离心机'],
  ['butterflyValve', { actuator: 'electric', dn: 200 }, '电动 · DN200'],
  ['tempSensor', { head: 'transmitter' }, '带显示'],
  ['pipeElbow', { ends: 'flange', dn: 80 }, 'DN80 法兰端'],
  ['cableTray', { kind: 'ladder', width: 400, length: 1500 }, '梯式'],
  ['rackCabinet', { door: 'mesh' }, '网孔门'],
  ['pegboardShelf', { width: 900, depth: 460, height: 1700, levels: [100, 620, 1140, 1660], boards: 2, pegPitch: 25 }, '实验台 170 × 90 × 46'],
  ['pipe', { path: [[0, 1200, 0], [0, 400, 0], [900, 400, 0], [900, 400, 700]], dn: 80, medium: 'water', supports: true }, 'DN80 水管 + 支架'],
  ['distributionBox', { width: 600, height: 700, rows: 3, door: 'closed' }, '600×700 · 关门'],
  ['manifold', { outlets: 4, dn: 8, inletDn: 8, valves: false, pitch: 26, section: 26 }, '1 进 4 出 2 分（无阀）'],
  ['dinModule', { modules: 4, screen: true, terminals: 4, leds: 2 }, '带液晶（温湿度变送器）'],
]
const CAT_ORDER = ['空压站', '电气', '网络', '冷站/水泵房', '管路附件', '通用']
const TIER = { s: '小', m: '中', l: '大' }

const allowed = ref(null)        // null = 校验中；false = 无权限；true = 可用
const templates = ref({})
const status = ref('cycle')
const flowOn = ref(true), doorOn = ref(true), portsOn = ref(false)
const cur = ref(null)
const shown = ref(new Set())   // 已画过至少一帧的格子（没画前显示骨架，首屏以外滚动进来也不留空白）
const dsec = ref(null)
const stat = ref('')
const items = ref([])            // 只放展示用的纯数据；three 对象挂在 raw 里
const toolbar = ref(null), dview = ref(null), canvasEl = ref(null)
const cellEls = new Map()

const usedBy = computed(() => {  // 模型类型 → 用到它的平台设备模板（config/twin/templates.yaml）
  const m = {}
  for (const [name, t] of Object.entries(templates.value)) if (t?.model?.type) (m[t.model.type] ||= []).push({ name, label: t.label })
  return m
})
const sections = computed(() => CAT_ORDER.map((c) => ({ cat: c, list: items.value.filter((it) => SPECS[it.type].cat === c) })).filter((s) => s.list.length))

let lib = null, renderer = null, raf = 0, dcam = null, controls = null, lastSwitch = 0, ci = 0
const raw = []
const clock = new THREE.Clock()
const own = new Set()
const O = (x) => (own.add(x), x)

function makeScene() {
  const s = new THREE.Scene()
  s.add(new THREE.HemisphereLight(0xe8eef4, 0x4a525a, 1.9))
  s.add(new THREE.AmbientLight(0xffffff, 0.35))
  const sun = new THREE.DirectionalLight(0xffffff, 1.6); sun.position.set(-4, 16, 10); s.add(sun)
  const fill = new THREE.DirectionalLight(0xbfd2e6, 0.6); fill.position.set(12, 6, -8); s.add(fill)
  return s
}
const DIR = new THREE.Vector3(0.75, 0.55, 1.25).normalize()
const _c = new THREE.Vector3()
function frame(cam, box, fill = 0.65, aspect = 1 / 0.86) {
  const center = box.getCenter(new THREE.Vector3()), r = box.getSize(new THREE.Vector3()).length() / 2 || 0.05
  cam.aspect = aspect
  const corners = []
  for (const x of [box.min.x, box.max.x]) for (const y of [box.min.y, box.max.y]) for (const z of [box.min.z, box.max.z]) corners.push(new THREE.Vector3(x, y, z))
  let lo = r * 0.5, hi = r * 40
  for (let i = 0; i < 32; i++) {
    const d = (lo + hi) / 2
    cam.position.copy(center).addScaledVector(DIR, d); cam.near = d / 100; cam.far = d * 10
    cam.lookAt(center); cam.updateProjectionMatrix(); cam.updateMatrixWorld()
    let e = 0
    for (const c of corners) { _c.copy(c).project(cam); e = Math.max(e, Math.abs(_c.x), Math.abs(_c.y)) }
    if (e > fill) lo = d; else hi = d
  }
  return center
}
// 参照物：小件 100 mm 标尺，落地大件 1.7 m 人形；地面网格 + 非落地件接触阴影
let refMat = null, PERSON = null
const grids = []
function personGeo() {
  const sh = new THREE.Shape(), w = 0.2, h = 1.45
  sh.moveTo(-w, 0); sh.lineTo(-w * 0.9, h * 0.62); sh.lineTo(-w * 1.25, h * 0.6); sh.lineTo(-w * 1.15, h * 0.95); sh.quadraticCurveTo(0, h * 1.02, w * 1.15, h * 0.95)
  sh.lineTo(w * 1.25, h * 0.6); sh.lineTo(w * 0.9, h * 0.62); sh.lineTo(w, 0); sh.lineTo(w * 0.15, 0); sh.lineTo(0, h * 0.45); sh.lineTo(-w * 0.15, 0); sh.closePath()
  const g = O(new THREE.ExtrudeGeometry(sh, { depth: 0.02, bevelEnabled: false }))
  const head = O(new THREE.CircleGeometry(0.11, 20)); head.translate(0, 1.59, 0.01)
  return [g, head]
}
function addRefs(r) {
  const info = r.model.userData.lib, bb = info.bodyBox.clone(), fb = bb.clone(), grp = new THREE.Group()
  if (info.tier === 's') {
    const y = bb.min.y, z = bb.max.z + 0.025, x0 = (bb.min.x + bb.max.x) / 2 - 0.05
    const bar = new THREE.Mesh(O(new THREE.BoxGeometry(0.1, 0.0015, 0.006)), refMat); bar.position.set(x0 + 0.05, y, z); grp.add(bar)
    for (const dx of [0, 0.05, 0.1]) { const t = new THREE.Mesh(O(new THREE.BoxGeometry(0.0015, dx === 0.05 ? 0.004 : 0.008, 0.006)), refMat); t.position.set(x0 + dx, y + 0.003, z); grp.add(t) }
    fb.expandByPoint(new THREE.Vector3(x0, y, z + 0.004)); fb.expandByPoint(new THREE.Vector3(x0 + 0.1, y, z))
    r.refNote = '标尺 100 mm'
  } else if (info.tier === 'l' && info.mount === 'floor') {
    const x = bb.max.x + 0.45, z = bb.min.z + 0.15
    for (const g of PERSON) { const m = new THREE.Mesh(g, refMat); m.position.set(x, 0, z); m.rotation.y = -0.5; grp.add(m) }
    fb.expandByPoint(new THREE.Vector3(x + 0.3, 1.7, z)); fb.expandByPoint(new THREE.Vector3(x - 0.3, 0, z))
    r.refNote = '人形 1.7 m'
  }
  const span = Math.max(fb.max.x - fb.min.x, fb.max.z - fb.min.z), cell = span < 0.3 ? 0.025 : span < 1.5 ? 0.1 : 0.5
  const n = Math.ceil((span * 1.6) / cell / 2) * 2
  const grid = new THREE.GridHelper(n * cell, n, 0x808890, 0x808890)
  O(grid.geometry); O(grid.material)
  grid.material.transparent = true; grid.material.depthWrite = false
  grid.position.set((bb.min.x + bb.max.x) / 2, bb.min.y - 0.0005, (bb.min.z + bb.max.z) / 2); grp.add(grid); grids.push(grid)
  if (info.mount !== 'floor') {
    const sh = new THREE.Mesh(O(new THREE.PlaneGeometry(1, 1)), lib.mat.shadow); sh.rotation.x = -Math.PI / 2
    sh.scale.set((bb.max.x - bb.min.x) * 1.4 + 0.02, (bb.max.z - bb.min.z) * 1.4 + 0.02, 1); sh.position.set((bb.min.x + bb.max.x) / 2, bb.min.y + 0.0004, (bb.min.z + bb.max.z) / 2); grp.add(sh)
  }
  r.scene.add(grp)
  return fb
}

function build() {
  lib = createLibrary({ theme: theme.value === 'dark' ? 'dark' : 'light' })
  refMat = O(new THREE.MeshBasicMaterial({ color: 0x6b747c }))
  PERSON = personGeo()
  const order = Object.keys(SPECS).sort((a, b) => CAT_ORDER.indexOf(SPECS[a].cat) - CAT_ORDER.indexOf(SPECS[b].cat))
  const list = []
  let total = 0
  for (const t of order) for (const [params, note] of [[{}, ''], ...VARIANTS.filter((v) => v[0] === t).map((v) => [v[1], v[2]])]) {
    let model
    try { model = lib.create(t, params) } catch (e) { console.warn('[library]', t, e); continue }
    const r = { type: t, params, note, model, scene: makeScene(), cam: new THREE.PerspectiveCamera(28, 1, 0.01, 100) }
    r.scene.add(model)
    r.frameBox = addRefs(r)
    r.center = frame(r.cam, r.frameBox)
    const info = model.userData.lib, mm = (v) => Math.round(v * 1000)
    total += info.tris
    raw.push(r)
    list.push({ i: raw.length - 1, type: t, note, label: SPECS[t].label, fn: SPECS[t].fn, tier: info.tier, tris: info.tris, budget: info.budget,
      dims: `${mm(info.size.x)} × ${mm(info.size.z)} × ${mm(info.size.y)} mm`, aux: info.aux, refNote: r.refNote })
  }
  items.value = list
  stat.value = `${list.length} 个模型 · ${Object.keys(SPECS).length} 类 · 总 ▲ ${total.toLocaleString()}`
  applyTheme(); applyStatus('run'); applyFlow(); applyDoor()
}
function applyTheme() {
  const t = theme.value === 'dark' ? 'dark' : 'light'
  lib?.setTheme(t)
  refMat?.color.set(t === 'dark' ? 0x6b747c : 0x8a9299)
  for (const g of grids) g.material.opacity = t === 'dark' ? 0.16 : 0.3
}
watch(theme, applyTheme)
function applyStatus(s) {
  for (const r of raw) {
    r.model.setStatus(s)
    if (/Valve$/.test(r.type)) r.model.setValve(s === 'run' ? 1 : s === 'unload' ? 0.5 : 0)
    if (['pressureGauge', 'airTank', 'regulatorFilter', 'oilFreeCompressor'].includes(r.type)) r.model.setReading(s === 'run' ? 0.62 : s === 'unload' ? 0.7 : s === 'stop' ? 0.55 : 0)
  }
}
function setStatus(s) { status.value = s; if (s !== 'cycle') applyStatus(s) }
function applyFlow() { for (const r of raw) if (r.type === 'pipe' || r.type === 'hose') r.model.setFlow(flowOn.value) }
function applyDoor() {
  for (const r of raw) {
    if (r.type === 'distributionBox' && r.params.door !== 'closed') r.model.setDoor(doorOn.value)
    else if (r.type === 'rackCabinet') r.model.setDoor(doorOn.value && r.params.door === 'mesh')
    else if (r.type === 'controlCabinet' && r.params.open) r.model.setDoor(doorOn.value)
  }
}
watch(flowOn, applyFlow)
watch(doorOn, applyDoor)
const portMats = []
function showPorts(r, on) {
  if (!r.portViz && on) {
    if (!portMats.length) portMats.push(O(new THREE.MeshBasicMaterial({ color: 0x1a9e93, depthTest: false, transparent: true })), O(new THREE.MeshBasicMaterial({ color: 0xfab219, depthTest: false, transparent: true })), O(new THREE.SphereGeometry(1, 10, 8)))
    const [pm, am, sg] = portMats
    const g = new THREE.Group(), rr = r.model.userData.lib.size.length() * 0.012
    for (const p of Object.values(r.model.ports)) {
      const s = new THREE.Mesh(sg, pm); s.position.copy(p.pos); s.scale.setScalar(rr); s.renderOrder = 10; g.add(s)
      const a = new THREE.ArrowHelper(p.dir, p.pos, rr * 6, 0x1a9e93, rr * 2.4, rr * 1.6); a.renderOrder = 10; g.add(a)
      O(a.line.material); O(a.cone.material)
    }
    const la = new THREE.Mesh(sg, am); la.position.copy(r.model.anchors.label); la.scale.setScalar(rr); la.renderOrder = 10; g.add(la)
    r.portViz = g; r.model.add(g)
  }
  if (r.portViz) r.portViz.visible = on
}
watch(portsOn, (on) => { for (const r of raw) showPorts(r, on) })

// ---------- 详情（页面内两栏，不再 fixed 盖住页头） ----------
const detail = computed(() => {
  if (cur.value == null) return null
  const r = raw[cur.value], spec = SPECS[r.type], info = r.model.userData.lib
  const params = Object.entries(spec.schema).map(([k, sp]) => ({
    k, v: typeof info.params[k] === 'object' ? JSON.stringify(info.params[k]) : String(info.params[k]),
    range: Array.isArray(sp[1]) ? sp[1].join(' / ') : sp[1] === 'bool' ? '布尔' : sp[1] === 'array' ? '数组' : `${sp[1]} – ${sp[2]}`,
  }))
  const ports = Object.values(r.model.ports).map((p) => ({ name: p.name, pos: [p.pos.x, p.pos.y, p.pos.z].map((v) => Math.round(v * 1000)).join(', '), dn: `DN${p.dn} ${p.medium}` }))
  const slots = Object.values(r.model.slots || {}).map((s) => ({ name: s.name, kind: s.kind, size: s.size.map((v) => Math.round(v * 1000)).join(' × ') }))
  const it = items.value.find((x) => x.i === cur.value)
  return { spec, info, params, ports, slots, it, lamps: r.model.lamps.length, used: usedBy.value[r.type] || [] }
})
async function openDetail(i) {
  cur.value = i
  await nextTick()
  const r = raw[i], el = dview.value
  dcam ||= new THREE.PerspectiveCamera(30, 1, 0.01, 100)
  frame(dcam, r.frameBox, 0.5, el.clientWidth / Math.max(1, el.clientHeight))
  controls?.dispose()
  controls = new OrbitControls(dcam, el)
  controls.target.copy(r.center); controls.enableDamping = true; controls.update()
  // 矮屏（宽屏但视口 < 760 高）：详情区改为贴着吸顶工具栏、占满剩余视口高，只在右栏内滚动，不再整页 + 右栏双重滚动
  const sec = dsec.value, tb = toolbar.value
  if (sec && window.innerHeight < 760 && window.innerWidth > 900) window.scrollTo({ top: Math.max(0, sec.getBoundingClientRect().top + scrollY - (tb?.offsetHeight || 0) - 12) })
  else window.scrollTo({ top: 0 })
}
function closeDetail() { cur.value = null; controls?.dispose(); controls = null }
const onKey = (e) => { if (e.key === 'Escape' && cur.value != null) closeDetail() }

// ---------- 渲染 ----------
function draw(scene, cam, el, clipTop) {
  const r = el.getBoundingClientRect(), H = window.innerHeight
  const top = Math.max(r.top, clipTop)
  if (r.bottom <= top || r.top > H || r.width < 2) return false
  cam.aspect = r.width / r.height; cam.updateProjectionMatrix()
  renderer.setViewport(r.left, H - r.bottom, r.width, r.height)
  renderer.setScissor(r.left, H - r.bottom, r.width, r.bottom - top)
  renderer.render(scene, cam)
  return true
}
let frames = 0, fpsT = 0
function loop() {
  raf = requestAnimationFrame(loop)
  if (document.hidden || !renderer) return
  const dt = Math.min(0.1, clock.getDelta()), t = clock.elapsedTime
  if (status.value === 'cycle' && t - lastSwitch > 1.6) { lastSwitch = t; applyStatus(STATUSES[ci++ % STATUSES.length]) }
  lib.tick(dt, t)
  const cv = canvasEl.value, w = window.innerWidth, h = window.innerHeight
  if (cv.width !== Math.floor(w * renderer.getPixelRatio()) || cv.height !== Math.floor(h * renderer.getPixelRatio())) renderer.setSize(w, h, false)
  renderer.info.reset()   // autoReset 关掉：统计整页所有预览格子的 draw call
  renderer.setScissorTest(false); renderer.clear(); renderer.setScissorTest(true)
  const clipTop = toolbar.value ? toolbar.value.getBoundingClientRect().bottom : 0
  if (cur.value != null && dview.value) { controls?.update(); draw(raw[cur.value].scene, dcam, dview.value, clipTop) }
  else for (const r of raw) { const el = cellEls.get(r); if (el && draw(r.scene, r.cam, el, clipTop) && !r.shown) { r.shown = true; shown.value = new Set(shown.value).add(raw.indexOf(r)) } }
  frames++; fpsT += dt
  if (fpsT > 1) { fpsBox.value = `${Math.round(frames / fpsT)} fps · draw ${renderer.info.render.calls}`; frames = 0; fpsT = 0 }
}
const fpsBox = ref('')
const setCell = (it) => (el) => { if (el) cellEls.set(raw[it.i], el); else cellEls.delete(raw[it.i]) }

let alive = true   // 请求没回就离开页面：不再建 WebGL / 起渲染循环
onMounted(async () => {
  try {
    const res = await getModelLibrary()
    if (!alive) return
    templates.value = res.templates || {}
    allowed.value = true
  } catch (e) {
    allowed.value = false
    return
  }
  await nextTick()
  if (!alive) return
  try {
    renderer = new THREE.WebGLRenderer({ canvas: canvasEl.value, antialias: true, alpha: true })
    renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1))
    renderer.outputColorSpace = THREE.SRGBColorSpace
    renderer.toneMapping = THREE.ACESFilmicToneMapping
    renderer.setClearColor(0x000000, 0)
    renderer.autoClear = false
    renderer.info.autoReset = false
    build()
    window.addEventListener('keydown', onKey)
    loop()
  } catch (e) {
    console.warn('[library]', e)
    stat.value = '3D 不可用（WebGL 出错）'
  }
})
onBeforeUnmount(() => {
  alive = false
  cancelAnimationFrame(raf)
  window.removeEventListener('keydown', onKey)
  controls?.dispose()
  for (const r of raw) r.model.dispose()
  lib?.dispose()
  for (const x of own) x.dispose?.()
  renderer?.dispose(); renderer?.forceContextLoss?.()
  renderer = null
})
</script>

<template>
  <main class="ui-scope relative flex min-w-0 flex-col px-6 pb-10 pt-5 text-sm text-foreground max-[600px]:px-3 max-[600px]:pt-3">
    <PageHeader :crumbs="['平台管理']" current="3D 图元库" title="3D 图元库" desc="通用 3D 设备模型陈列：点格子看详情、参数、接口与挂载点。仅平台管理员可见。">
      <template v-if="allowed === true" #title><Badge variant="outline" class="gap-1 font-normal text-muted-foreground"><Box class="size-3" />平台管理员</Badge></template>
    </PageHeader>

    <Card v-if="allowed === false" class="mt-5 max-w-xl gap-2 py-5" role="alert">
      <CardContent class="flex items-start gap-3">
        <ShieldAlert class="mt-0.5 size-5 shrink-0 text-destructive" />
        <div><h2 class="text-base font-semibold">无权限</h2><p class="mt-1 text-muted-foreground">3D 图元库只对平台管理员开放。</p></div>
      </CardContent>
    </Card>
    <template v-else>
      <canvas ref="canvasEl" class="pointer-events-none fixed inset-0 z-10 block h-screen w-screen" aria-hidden="true"></canvas>
      <div ref="toolbar" class="sticky top-0 z-[12] -mx-6 mt-4 flex flex-wrap items-center gap-x-4 gap-y-2 border-b bg-background/95 px-6 py-2.5 backdrop-blur max-[600px]:-mx-3 max-[600px]:px-3">
        <div class="flex items-center gap-2 text-[13px] text-muted-foreground">状态
          <div class="inline-flex items-center gap-0.5 rounded-md border bg-muted p-0.5" role="group" aria-label="状态">
            <Button v-for="s in ['cycle', ...STATUSES]" :key="s" type="button" variant="ghost" size="xs" :aria-pressed="status === s"
              class="h-7 px-2.5 text-[13px] font-normal text-muted-foreground hover:bg-background/60 aria-pressed:bg-background aria-pressed:font-medium aria-pressed:text-foreground aria-pressed:shadow-xs"
              @click="setStatus(s)">{{ s === 'cycle' ? '循环' : STATUS_LABEL[s] }}</Button>
          </div>
        </div>
        <div class="flex items-center gap-1.5">
          <Button type="button" variant="outline" size="sm" :aria-pressed="flowOn" class="font-normal aria-pressed:border-primary/50 aria-pressed:bg-primary/5 warm:aria-pressed:bg-accent aria-pressed:text-primary warm:aria-pressed:text-foreground" @click="flowOn = !flowOn"><Play />流光</Button>
          <Button type="button" variant="outline" size="sm" :aria-pressed="doorOn" class="font-normal aria-pressed:border-primary/50 aria-pressed:bg-primary/5 warm:aria-pressed:bg-accent aria-pressed:text-primary warm:aria-pressed:text-foreground" @click="doorOn = !doorOn"><DoorOpen />开门</Button>
          <Button type="button" variant="outline" size="sm" :aria-pressed="portsOn" class="font-normal aria-pressed:border-primary/50 aria-pressed:bg-primary/5 warm:aria-pressed:bg-accent aria-pressed:text-primary warm:aria-pressed:text-foreground" @click="portsOn = !portsOn"><Waypoints />接口点</Button>
        </div>
        <div class="text-xs text-muted-foreground">尺寸 = 本体 宽 × 深 × 高 mm（附件另注）· ▲ 面数 / 预算：<span class="text-chart-4">小 ≤400</span> <span class="text-chart-1">中 ≤1500</span> <span class="text-chart-2">大 ≤3000</span></div>
        <div class="ml-auto text-xs tabular-nums text-muted-foreground">{{ stat }} · {{ fpsBox }}</div>
      </div>

      <section v-if="detail" ref="dsec" class="mt-4 grid h-[calc(100dvh-290px)] min-h-[420px] [@media(max-height:759px)_and_(min-width:901px)]:h-[calc(100dvh-104px)] [@media(max-height:759px)_and_(min-width:901px)]:min-h-[340px] grid-cols-[1fr_360px] overflow-hidden rounded-xl border bg-card shadow-xs max-[900px]:h-auto max-[900px]:grid-cols-1 max-[900px]:grid-rows-[55vh_auto]">
        <div ref="dview" class="relative cursor-grab touch-none"><div class="absolute bottom-3.5 left-4 text-xs text-muted-foreground">拖动旋转 · 滚轮缩放 · 右键平移</div></div>
        <aside class="min-h-0 overflow-auto overscroll-contain border-l p-4 text-[13px] max-[900px]:border-t max-[900px]:border-l-0">
          <Button type="button" variant="outline" size="sm" @click="closeDetail"><ArrowLeft />返回陈列（Esc）</Button>
          <h3 class="mt-4 text-base font-semibold">{{ detail.spec.label }}<small v-if="detail.it?.note" class="text-sm font-normal text-muted-foreground"> · {{ detail.it.note }}</small></h3>
          <div class="mt-0.5 font-mono text-xs text-muted-foreground">{{ detail.spec.fn }}(params) · mount={{ detail.info.mount }}</div>
          <p class="mt-2 text-muted-foreground">{{ detail.spec.desc }}</p>
          <div class="mt-3 rounded-md bg-muted px-2.5 py-2 text-xs text-muted-foreground tabular-nums">本体 {{ detail.it?.dims }}<template v-if="detail.info.aux">（+{{ detail.info.aux }}）</template> · ▲ {{ detail.info.tris.toLocaleString() }} / {{ TIER[detail.info.tier] }}件预算 {{ detail.info.budget.toLocaleString() }} · 灯 {{ detail.lamps }}</div>
          <Separator class="my-4" />
          <h4 class="mb-1.5 text-[13px] font-medium">平台设备模板</h4>
          <p v-if="!detail.used.length" class="text-xs text-muted-foreground">还没有设备模板用到这个模型</p>
          <ul v-else class="flex flex-col gap-1 text-muted-foreground"><li v-for="u in detail.used" :key="u.name"><code class="rounded bg-muted px-1 py-0.5 font-mono text-xs text-foreground">{{ u.name }}</code> {{ u.label }}</li></ul>
          <h4 class="mt-5 mb-1.5 text-[13px] font-medium">参数（mm）</h4>
          <Table class="text-xs">
            <TableHeader><TableRow><TableHead class="h-8 px-1.5">键</TableHead><TableHead class="h-8 px-1.5">当前</TableHead><TableHead class="h-8 px-1.5">范围</TableHead></TableRow></TableHeader>
            <TableBody><TableRow v-for="p in detail.params" :key="p.k"><TableCell class="px-1.5 py-1 font-mono">{{ p.k }}</TableCell><TableCell class="px-1.5 py-1 font-mono whitespace-normal break-all">{{ p.v }}</TableCell><TableCell class="px-1.5 py-1 whitespace-normal text-muted-foreground">{{ p.range }}</TableCell></TableRow></TableBody>
          </Table>
          <h4 class="mt-5 mb-1.5 text-[13px] font-medium">接口 ports（mm，相对原点）</h4>
          <Table class="text-xs"><TableBody>
            <TableRow v-for="p in detail.ports" :key="p.name"><TableCell class="px-1.5 py-1 font-mono">{{ p.name }}</TableCell><TableCell class="px-1.5 py-1 font-mono">{{ p.pos }}</TableCell><TableCell class="px-1.5 py-1 text-muted-foreground">{{ p.dn }}</TableCell></TableRow>
            <TableRow v-if="!detail.ports.length"><TableCell colspan="3" class="px-1.5 py-1 text-muted-foreground">—</TableCell></TableRow>
          </TableBody></Table>
          <template v-if="detail.slots.length">
            <h4 class="mt-5 mb-1.5 text-[13px] font-medium">挂载点 slots（编辑器吸附用）</h4>
            <Table class="text-xs"><TableBody><TableRow v-for="s in detail.slots" :key="s.name"><TableCell class="px-1.5 py-1 font-mono">{{ s.name }}</TableCell><TableCell class="px-1.5 py-1">{{ s.kind }}</TableCell><TableCell class="px-1.5 py-1 font-mono">{{ s.size }}</TableCell></TableRow></TableBody></Table>
          </template>
        </aside>
      </section>

      <div v-show="!detail">
        <p v-if="allowed == null" class="mt-5 text-xs text-muted-foreground">校验权限…</p>
        <template v-for="sec in sections" :key="sec.cat">
          <h2 class="mt-6 mb-2.5 flex items-center gap-2 text-sm font-semibold">{{ sec.cat }}<span class="text-xs font-normal text-muted-foreground tabular-nums">{{ sec.list.length }}</span></h2>
          <div class="grid grid-cols-[repeat(auto-fill,minmax(240px,1fr))] gap-3 max-[600px]:grid-cols-2 max-[600px]:gap-2">
            <button v-for="it in sec.list" :key="it.i" type="button"
              class="flex cursor-pointer flex-col justify-start overflow-hidden rounded-xl border bg-card p-0 text-left text-card-foreground shadow-xs outline-none transition-colors hover:border-foreground/30 focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50"
              @click="openDetail(it.i)">
              <div :ref="setCell(it)" class="relative aspect-[1/0.86] w-full shrink-0"><Skeleton v-if="!shown.has(it.i)" class="absolute inset-3 rounded-lg" aria-hidden="true" /></div>
              <div class="flex min-w-0 flex-1 flex-col gap-0.5 border-t px-3 pt-2 pb-2.5 text-[13px] max-[600px]:px-2 max-[600px]:text-xs">
                <div class="truncate"><b class="font-medium">{{ it.label }}</b><span v-if="it.note" class="text-muted-foreground"> · {{ it.note }}</span></div>
                <div class="truncate font-mono text-xs text-muted-foreground" :title="`${it.fn}()`">{{ it.fn }}()</div>
                <div class="flex items-center justify-between gap-x-1.5 gap-y-0.5 whitespace-nowrap text-xs leading-[18px] max-[600px]:flex-wrap text-muted-foreground tabular-nums">
                  <span class="truncate">{{ it.dims }}<span v-if="it.aux" class="opacity-70"> +{{ it.aux }}</span></span>
                  <span class="flex items-center gap-1"><span class="inline-flex h-[18px] items-center rounded-sm border border-current px-1 text-[11px] leading-none" :class="{ s: 'text-chart-4', m: 'text-chart-1', l: 'text-chart-2' }[it.tier]">{{ TIER[it.tier] }}</span><span :class="{ 'font-medium text-warning-ink': it.tris > it.budget }">▲ {{ it.tris.toLocaleString() }}</span></span>
                </div>
                <div v-if="it.refNote" class="text-xs text-muted-foreground">{{ it.refNote }}</div>
                <div v-if="usedBy[it.type]" class="truncate text-xs text-muted-foreground">模板：{{ usedBy[it.type].map((u) => u.name).join('、') }}</div>
              </div>
            </button>
          </div>
        </template>
      </div>
    </template>
  </main>
</template>
