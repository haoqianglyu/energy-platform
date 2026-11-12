// 登录页 3D 站房（只在桌面宽度 + WebGL 可用时由 Login.vue 动态 import，three 单独分包）。
// 模型复用 twin/models3d.js（和展示模式同一套半写实低模），这里只做登录页的「样板间」处理：
// - 哑光单色：品牌色条 / 屏幕改中性灰；只有状态色（机身灯带 + 地环）和管道流光有颜色，不做泛光 / 振动
// - 演示状态由 Login.vue 的演示状态机通过 setDemo({ states, press }) 推进来：
//   加载 = 绿色灯带缓慢呼吸 + 支管流光；卸载 = 琥珀色慢闪、支管不流（卸载不产气）；停机 = 不亮、不流
//   汇管 → 湿罐 → 前置过滤 → 冷干机 → 精密过滤 → 干罐 → 总管始终流动（状态机保证至少一台加载）
// - 干罐上方悬浮压力刻度条是 HTML（调用方画，字清楚），这里只回传它的锚点（第 4 个）
// - 固定约 45° 等轴正交相机，±6° / 26 s 正弦微摆；取景按摆动两端的并集居中并留安全边
// - 动画 requestAnimationFrame + 时间增量（与帧率无关）；页面隐藏停渲染；dispose() 释放 kit + renderer + 监听
// - HTML 标签 / 刻度条由调用方摆放：每帧通过 onAnchors([[x, y] × 4]) 回传锚点像素坐标（总管、机组中心、冷干机、干罐顶）
// 演示站点布局是写死的（登录前不能请求需鉴权的 layout 接口）。
import * as THREE from 'three'
import { createKit, buildPlant, PIPE_Y } from '../twin/models3d.js'

// 空压机支管单独画（每台一条，汇到 xm 处的汇管），这样卸载 / 停机支管可以单独不流，又不会和汇管重叠闪烁
const LAYOUT = {
  devices: [
    { id: 'C1', type: 'compressor', pos: [0, -1.9] }, { id: 'C2', type: 'compressor', pos: [0, 0] }, { id: 'C3', type: 'compressor', pos: [0, 1.9] },
    { id: 'V1', type: 'tank', pos: [3.3, 0] }, { id: 'F1', type: 'filter', pos: [4.75, 0] }, { id: 'D1', type: 'dryer', pos: [6.05, 0] },
    { id: 'F2', type: 'filter', pos: [7.35, 0] }, { id: 'V2', type: 'tank', pos: [8.75, 0] }, { id: 'H', type: 'header', pos: [10.6, 0] },
  ],
  links: [['V1', 'F1'], ['F1', 'D1'], ['D1', 'F2'], ['F2', 'V2'], ['V2', 'H']],
}
const COMP = ['C1', 'C2', 'C3']
// L 形台面：空压机区宽、后处理段窄，少留空地
const SLAB = [[-1.5, -3.0], [2.4, -3.0], [2.4, -1.45], [11.9, -1.45], [11.9, 1.45], [2.4, 1.45], [2.4, 3.0], [-1.5, 3.0]]
const EL = THREE.MathUtils.degToRad(30), AZ = Math.PI / 4, DIST = 40
const SWAY = THREE.MathUtils.degToRad(6), SWAY_T = 26 // ±6°，周期 26 s
const FLOW_SPEED = 1.0 // 贴图坐标 / s（约 1 m/s）

/**
 * host：舞台元素（canvas 插在最前面）；colors：{ good, warn, off, accent }（CSS 色值）
 * demo：{ states: { C1: 'load' | 'unload' | 'off', … } }；onAnchors(pts)：标签锚点（舞台像素）
 * 返回 { setTheme(dark, colors), setDemo(demo), capture(), dispose() }；出错调用 onError（调用方退回静态海报）。
 */
export function mountLoginScene(host, { dark = true, colors, demo, onAnchors = () => {}, onReady = () => {}, onError = () => {} }) {
  const RM = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'low-power' })
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
  renderer.setClearColor(0x000000, 0)
  renderer.shadowMap.enabled = true
  renderer.shadowMap.type = THREE.PCFShadowMap
  renderer.outputColorSpace = THREE.SRGBColorSpace
  const cv = renderer.domElement
  cv.className = 'lp3-gl'
  cv.setAttribute('aria-hidden', 'true')
  host.prepend(cv)

  const scene = new THREE.Scene()
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.1, 200)
  const hemi = new THREE.HemisphereLight(0xffffff, 0x8a8f94, 1.3)
  const sun = new THREE.DirectionalLight(0xffffff, 2.2)
  sun.castShadow = true
  sun.shadow.mapSize.set(2048, 2048)
  sun.shadow.bias = -0.0006
  sun.shadow.normalBias = 0.02
  Object.assign(sun.shadow.camera, { left: -10, right: 10, top: 10, bottom: -10, near: 1, far: 60 })
  scene.add(hemi, sun, sun.target)

  let kit = null, plant = null, pts = [], anchors = [], ctr = new THREE.Vector3(), W = 0, H = 0
  let raf = 0, t = 0, first = true, dead = false, C = colors
  let units = {}
  const state = { states: { C1: 'load', C2: 'unload', C3: 'off' }, ...demo }
  const clock = new THREE.Clock()

  function build(isDark, cols) {
    C = cols
    if (plant) scene.remove(plant.root)
    kit?.dispose()
    kit = createKit({
      dark: isDark, flowColor: C.accent, flowStyle: 'streak',
      palette: isDark
        ? { brand: 0x7d868e, screen: 0x2a3036, pipe: 0xa7b0b8 }
        : { brand: 0xaab1b7, screen: 0x50585f, floor: 0xf1f2f3, grilleBg: '#a3aab0', grilleSlot: '#7c848b', louverBg: '#e3e6e8', louverSlot: '#b4bac0', edge: 0x7d858c, trim: 0x68717a, dark: 0x5f676f },
    })
    kit.mat.screen.emissive.set(0x000000)
    for (const k of ['pipe', 'steel']) { kit.mat[k].metalness = 0.15; kit.mat[k].roughness = 0.6 }
    kit.mat.shadow.opacity = isDark ? 0.6 : 0.16
    // 登录页不要地面网格 / 分区字：换成一块带细描边的 L 形模型台面
    const k2 = { ...kit, zone: () => new THREE.Group(), floor: () => slab() }
    plant = buildPlant(LAYOUT, k2)
    scene.add(plant.root)
    // 主流程全部流动
    for (const l of plant.links) for (const s of l.segs) s.material = kit.mat.pipeFlow
    // 空压机支管 + 汇管
    const dev = (id) => plant.devices.get(id)
    const v1 = dev('V1'), c0 = dev('C1')
    const ax = c0.p.x + c0.size[0] / 2 + 0.17, bx = v1.p.x - v1.size[0] / 2 - 0.17, xm = (ax + bx) / 2
    const V = (x, z) => new THREE.Vector3(x, PIPE_Y, z)
    units = {}
    for (const id of COMP) {
      const d = dev(id), z = d.p.z
      const run = kit.pipeRun(Math.abs(z) < 0.01 ? [V(ax, 0), V(xm, 0)] : [V(ax, z), V(xm, z), V(xm, 0)], 0.05)
      for (const o of run.objects) plant.root.add(o)
      const v = kit.valve(0.05); v.position.set(ax + 0.32, PIPE_Y, z); plant.root.add(v)
      // 灯带加高一点，呼吸 / 慢闪才看得出
      d.model.group.traverse((o) => { if (o.isMesh && o.material === d.model.strip) o.scale.y = 0.055 })
      units[id] = { segs: run.segs, strip: d.model.strip, ring: d.model.ring, col: new THREE.Color(C.off), flow: null, st: null }
    }
    const trunk = kit.pipeRun([V(xm, 0), V(bx, 0)], 0.07)
    for (const o of trunk.objects) plant.root.add(o)
    for (const s of trunk.segs) s.material = kit.mat.pipeFlow
    plant.root.add(kit.mesh(kit.geo('tee', () => new THREE.SphereGeometry(0.085, 14, 10)), kit.mat.pipe, { x: xm, y: PIPE_Y, z: 0 }))
    applyStates(true)

    hemi.intensity = isDark ? 1.6 : 2.0
    sun.intensity = isDark ? 2.4 : 1.6
    sun.shadow.intensity = isDark ? 0.85 : 0.4
    const cAnchor = new THREE.Vector3()
    for (const id of COMP) cAnchor.add(dev(id).anchor)
    cAnchor.multiplyScalar(1 / COMP.length)
    const v2 = dev('V2')
    const gTop = new THREE.Vector3(v2.p.x, v2.model.top + 0.25, v2.p.z)
    anchors = [dev('H').anchor.clone().setY(PIPE_Y + 0.42), cAnchor, dev('D1').anchor, gTop]
    // 取景点：每个网格包围盒的 8 个角（世界坐标）+ 干罐上方给刻度条留的高度
    plant.root.updateMatrixWorld(true)
    pts = []
    const b = new THREE.Box3(), v = new THREE.Vector3()
    plant.root.traverse((o) => {
      if (!o.isMesh || !o.geometry) return
      if (!o.geometry.boundingBox) o.geometry.computeBoundingBox()
      b.copy(o.geometry.boundingBox)
      for (const x of [b.min.x, b.max.x]) for (const y of [b.min.y, b.max.y]) for (const z of [b.min.z, b.max.z]) { v.set(x, y, z).applyMatrix4(o.matrixWorld); pts.push(v.x, v.y, v.z) }
    })
    pts.push(gTop.x, gTop.y + 2.4, gTop.z)
    let x0 = 1e9, x1 = -1e9, z0 = 1e9, z1 = -1e9
    for (let i = 0; i < pts.length; i += 3) { x0 = Math.min(x0, pts[i]); x1 = Math.max(x1, pts[i]); z0 = Math.min(z0, pts[i + 2]); z1 = Math.max(z1, pts[i + 2]) }
    ctr.set((x0 + x1) / 2, 0.8, (z0 + z1) / 2)
    sun.position.set(ctr.x - 2, 16, ctr.z + 9)
    sun.target.position.copy(ctr)
  }
  function slab() {
    const gr = new THREE.Group()
    const sh = new THREE.Shape(SLAB.map(([x, z]) => new THREE.Vector2(x, z)))
    const g = kit.G(new THREE.ExtrudeGeometry(sh, { depth: 0.12, bevelEnabled: false }))
    const m = kit.mesh(g, kit.mat.floor, { rx: Math.PI / 2, shadow: false }) // 形状 y → 世界 z，挤出向下
    gr.add(m)
    const e = new THREE.LineSegments(kit.G(new THREE.EdgesGeometry(g)), kit.mat.edge)
    e.rotation.copy(m.rotation)
    gr.add(e)
    return gr
  }

  /** 状态 → 灯带颜色目标、支管材质（立即切换，颜色在 loop 里渐变） */
  function applyStates(snap = false) {
    if (!kit) return
    for (const id of COMP) {
      const u = units[id], st = state.states[id] || 'off'
      const flow = st === 'load'
      if (u.flow !== flow) { u.flow = flow; for (const s of u.segs) s.material = flow ? kit.mat.pipeFlow : kit.mat.pipe }
      u.st = st
      if (snap) u.col.set(C[st === 'load' ? 'good' : st === 'unload' ? 'warn' : 'off'])
    }
    animUnits(0, snap)
  }
  const target = new THREE.Color()
  function animUnits(dt, snap) {
    const k = snap ? 1 : 1 - Math.exp(-dt * 5)
    for (const id of COMP) {
      const u = units[id]
      target.set(C[u.st === 'load' ? 'good' : u.st === 'unload' ? 'warn' : 'off'])
      u.col.lerp(target, k)
      // 加载：3.6 s 一次缓慢呼吸；卸载：2.4 s 一次慢闪（亮的时间短）；停机：不亮
      let e = 0
      if (u.st === 'load') e = 0.35 + 0.65 * (0.5 - 0.5 * Math.cos((t * 2 * Math.PI) / 3.6))
      else if (u.st === 'unload') e = 0.08 + 0.92 * Math.pow(0.5 - 0.5 * Math.cos((t * 2 * Math.PI) / 2.4), 2.2)
      const lit = u.st !== 'off'
      u.strip.color.copy(lit ? u.col : target)
      u.strip.emissive.copy(u.col)
      u.strip.emissiveIntensity = RM ? (lit ? 0.8 : 0) : e
      u.ring.material.color.copy(u.col)
      u.ring.material.opacity = lit ? (RM ? 0.85 : 0.45 + 0.45 * e) : 0.5
    }
  }

  const camAt = (a) => new THREE.Vector3(ctr.x + DIST * Math.cos(EL) * Math.sin(a), ctr.y + DIST * Math.sin(EL), ctr.z + DIST * Math.cos(EL) * Math.cos(a))
  function setCam(a) { camera.position.copy(camAt(a)); camera.lookAt(ctr); camera.updateMatrixWorld() }
  function fit() {
    W = host.clientWidth; H = host.clientHeight
    if (!W || !H) return
    renderer.setSize(W, H, false)
    // 摆动两端 + 中间三个角度的投影范围取并集，整段摆动都不出画、不贴边
    let x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9
    const v = new THREE.Vector3()
    for (const a of RM ? [AZ] : [AZ - SWAY, AZ, AZ + SWAY]) {
      setCam(a)
      const inv = camera.matrixWorldInverse
      for (let i = 0; i < pts.length; i += 3) {
        v.set(pts[i], pts[i + 1], pts[i + 2]).applyMatrix4(inv)
        x0 = Math.min(x0, v.x); x1 = Math.max(x1, v.x); y0 = Math.min(y0, v.y); y1 = Math.max(y1, v.y)
      }
    }
    setCam(AZ)
    const padT = Math.max(40, H * 0.08), padB = Math.max(16, H * 0.04), padX = Math.max(28, W * 0.05) // 安全边
    const s = Math.max((x1 - x0) / (W - 2 * padX), (y1 - y0) / (H - padT - padB))
    const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2 + ((padT - padB) / 2) * s
    Object.assign(camera, { left: cx - (W / 2) * s, right: cx + (W / 2) * s, bottom: cy - (H / 2) * s, top: cy + (H / 2) * s })
    camera.updateProjectionMatrix()
    render()
  }
  const tmp = new THREE.Vector3()
  const proj = (a) => { tmp.copy(a).project(camera); return [(tmp.x * 0.5 + 0.5) * W, (-tmp.y * 0.5 + 0.5) * H] }
  function render() {
    if (!W || !kit || document.hidden) return // 隐藏时尺寸 / 主题回调也不渲染（codex 4），恢复可见由 go() 补帧
    renderer.render(scene, camera)
    onAnchors(anchors.map(proj))
  }

  function loop() {
    raf = 0
    if (dead || document.hidden) return
    try {
      const dt = Math.min(0.05, clock.getDelta()) // 时间增量驱动，帧率高低不影响速度
      if (!RM) {
        t += dt
        kit.tex.flow.offset.y -= dt * FLOW_SPEED
        kit.tex.flowGlow.offset.y = kit.tex.flow.offset.y
        setCam(AZ + SWAY * Math.sin((t * 2 * Math.PI) / SWAY_T))
        animUnits(dt)
      }
      render()
      if (first) { first = false; requestAnimationFrame(() => !dead && onReady()) }
    } catch (e) { return fail(e) }
    if (!RM) raf = requestAnimationFrame(loop) // 减少动态效果：只渲染静止帧
  }
  const go = () => { if (!raf && !dead && !document.hidden) { clock.getDelta(); raf = requestAnimationFrame(loop) } }
  const onVis = () => { if (RM && !document.hidden) { raf = 0 } go() }
  const onLost = (e) => { e.preventDefault(); fail(new Error('WebGL context lost')) }
  const ro = new ResizeObserver(() => { fit(); if (RM) go() })

  function fail(e) {
    if (dead) return
    console.warn('[login3d]', e?.message || e)
    dispose()
    onError(e)
  }
  function dispose() {
    if (dead) return
    dead = true
    cancelAnimationFrame(raf); raf = 0
    document.removeEventListener('visibilitychange', onVis)
    cv.removeEventListener('webglcontextlost', onLost)
    ro.disconnect()
    if (plant) scene.remove(plant.root)
    kit?.dispose(); kit = null; plant = null; pts = []; units = {}
    renderer.dispose()
    renderer.forceContextLoss()
    cv.remove()
  }

  try {
    build(dark, colors)
    cv.addEventListener('webglcontextlost', onLost)
    document.addEventListener('visibilitychange', onVis)
    ro.observe(host)
    fit()
    go()
  } catch (e) { fail(e) }

  return {
    setTheme(isDark, cols) { if (dead) return; try { build(isDark, cols); fit(); if (RM) go() } catch (e) { fail(e) } },
    setDemo(d) {
      if (dead) return
      if (d.states) state.states = { ...d.states }
      try { applyStates(); if (RM) render() } catch (e) { fail(e) }
    },
    /** 导出静态海报（开发时用：public/login-poster-*.webp + 标签锚点比例） */
    capture(q = 0.82) {
      setCam(AZ)
      renderer.render(scene, camera)
      return { img: cv.toDataURL('image/webp', q), labels: anchors.map((a) => { const [x, y] = proj(a); return [+(x / W).toFixed(4), +(y / H).toFixed(4)] }) }
    },
    dispose,
  }
}
