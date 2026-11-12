// 登录页 3D 站房（只在桌面宽度 + WebGL 可用时由 Login.vue 动态 import，three 单独分包）。
// 模型复用 twin/models3d.js（和展示模式同一套半写实低模），这里只做登录页的「样板间」处理：
// - 哑光单色：品牌色条 / 屏幕改中性灰，金属度压低；只有空压机状态灯带 + 地环、管道气流有颜色
// - 固定约 45° 等轴正交相机，只做缓慢微摆，不可拖拽、不拾取
// - 3 个 HTML 叠加标签（总管压力 / 总功率 / 比功率）由调用方传入，这里只按锚点投影定位
// - 页面隐藏停渲染；dispose() 释放 kit（几何 / 材质 / 贴图）+ renderer + 监听
// 演示站点布局是写死的（登录前不能请求需鉴权的 layout 接口）。
import * as THREE from 'three'
import { createKit, buildPlant } from '../twin/models3d.js'

const LAYOUT = {
  devices: [
    { id: 'C1', type: 'compressor', pos: [0, -1.9] }, { id: 'C2', type: 'compressor', pos: [0, 0] }, { id: 'C3', type: 'compressor', pos: [0, 1.9] },
    { id: 'V1', type: 'tank', pos: [3.3, 0] }, { id: 'F1', type: 'filter', pos: [4.75, 0] }, { id: 'D1', type: 'dryer', pos: [6.05, 0] },
    { id: 'F2', type: 'filter', pos: [7.35, 0] }, { id: 'V2', type: 'tank', pos: [8.75, 0] }, { id: 'H', type: 'header', pos: [10.6, 0] },
  ],
  links: [['C1', 'V1'], ['C2', 'V1'], ['C3', 'V1'], ['V1', 'F1'], ['F1', 'D1'], ['D1', 'F2'], ['F2', 'V2'], ['V2', 'H']],
}
const STATE = { C1: 'good', C2: 'warn', C3: 'off' } // 加载 / 卸载 / 停机
const NO_FLOW = new Set(['C2>V1', 'C3>V1'])
const ANCHORS = ['H', 'C1', 'D1'] // 总管压力、总功率（机组）、比功率（放在后处理段中部）
const SLAB = { x0: -1.5, x1: 11.9, z0: -3.1, z1: 3.1 }
const EL = THREE.MathUtils.degToRad(30), AZ = Math.PI / 4, DIST = 40, SWAY = THREE.MathUtils.degToRad(2.2)

/**
 * host：舞台元素（canvas 插在最前面）；labels：3 个标签元素；colors：{ good, warn, off, accent }（CSS 色值）
 * 返回 { setTheme(dark, colors), capture(), dispose() }；出错调用 onError（调用方退回静态海报）。
 */
export function mountLoginScene(host, { dark = true, colors, labels = [], onReady = () => {}, onError = () => {} }) {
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
  let raf = 0, t = 0, first = true, dead = false
  const clock = new THREE.Clock()

  function build(isDark, C) {
    if (plant) scene.remove(plant.root)
    kit?.dispose()
    // 哑光单色：品牌色条、屏幕都改成中性灰
    kit = createKit({ dark: isDark, flowColor: C.accent, palette: isDark ? { brand: 0x7d868e, screen: 0x2a3036 } : { brand: 0xaab1b7, screen: 0x50585f, floor: 0xf1f2f3 } })
    kit.mat.screen.emissive.set(0x000000)
    for (const k of ['pipe', 'steel']) { kit.mat[k].metalness = 0.15; kit.mat[k].roughness = 0.6 }
    // 登录页不要地面网格 / 分区字：换成一块带细描边的模型台面
    const k2 = { ...kit, zone: () => new THREE.Group(), floor: () => slab() }
    plant = buildPlant(LAYOUT, k2)
    scene.add(plant.root)
    for (const [id, x] of plant.devices) {
      const st = STATE[id]
      if (x.model.ring) x.model.ring.visible = !!st
      if (!st) continue
      const col = new THREE.Color(C[st])
      x.model.strip.color.copy(col); x.model.strip.emissive.copy(col)
      x.model.ring.material.color.copy(col)
    }
    for (const l of plant.links) if (!NO_FLOW.has(l.key)) for (const s of l.segs) s.material = kit.mat.pipeFlow
    hemi.intensity = isDark ? 1.6 : 1.5
    sun.intensity = isDark ? 2.4 : 2.0
    anchors = ANCHORS.map((id) => plant.devices.get(id).anchor)
    // 取景点：每个网格包围盒的 8 个角（世界坐标）
    plant.root.updateMatrixWorld(true)
    pts = []
    const b = new THREE.Box3(), v = new THREE.Vector3()
    plant.root.traverse((o) => {
      if (!o.isMesh || !o.geometry) return
      if (!o.geometry.boundingBox) o.geometry.computeBoundingBox()
      b.copy(o.geometry.boundingBox)
      for (const x of [b.min.x, b.max.x]) for (const y of [b.min.y, b.max.y]) for (const z of [b.min.z, b.max.z]) { v.set(x, y, z).applyMatrix4(o.matrixWorld); pts.push(v.x, v.y, v.z) }
    })
    ctr.set((SLAB.x0 + SLAB.x1) / 2, 0.8, 0)
    sun.position.set(ctr.x - 2, 16, ctr.z + 9)
    sun.target.position.copy(ctr)
  }
  function slab() {
    const gr = new THREE.Group()
    const sx = SLAB.x1 - SLAB.x0, sz = SLAB.z1 - SLAB.z0
    const m = kit.mesh(kit.box, kit.mat.floor, { x: (SLAB.x0 + SLAB.x1) / 2, y: -0.06, sx, sy: 0.12, sz, shadow: false })
    gr.add(m)
    const e = new THREE.LineSegments(kit.G(new THREE.EdgesGeometry(kit.box)), kit.mat.edge)
    e.position.copy(m.position); e.scale.copy(m.scale)
    gr.add(e)
    return gr
  }

  const camAt = (a) => new THREE.Vector3(ctr.x + DIST * Math.cos(EL) * Math.sin(a), ctr.y + DIST * Math.sin(EL), ctr.z + DIST * Math.cos(EL) * Math.cos(a))
  function fit() {
    W = host.clientWidth; H = host.clientHeight
    if (!W || !H) return
    renderer.setSize(W, H, false)
    camera.position.copy(camAt(AZ)); camera.lookAt(ctr); camera.updateMatrixWorld()
    const inv = camera.matrixWorldInverse, v = new THREE.Vector3()
    let x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9
    for (let i = 0; i < pts.length; i += 3) {
      v.set(pts[i], pts[i + 1], pts[i + 2]).applyMatrix4(inv)
      x0 = Math.min(x0, v.x); x1 = Math.max(x1, v.x); y0 = Math.min(y0, v.y); y1 = Math.max(y1, v.y)
    }
    const padT = Math.min(70, H * 0.13), padB = 6, padX = Math.max(18, W * 0.03) // 上方留给标签，左右留给微摆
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
    anchors.forEach((a, i) => { const [x, y] = proj(a); if (labels[i]) labels[i].style.transform = `translate(${x.toFixed(1)}px,${y.toFixed(1)}px) translate(-50%,calc(-100% - 22px))` })
  }

  function loop() {
    raf = 0
    if (dead || document.hidden) return
    try {
      const dt = Math.min(0.05, clock.getDelta())
      if (!RM) {
        t += dt
        kit.tex.flow.offset.y -= dt * 0.8
        camera.position.copy(camAt(AZ + SWAY * Math.sin(t * 0.16))); camera.lookAt(ctr)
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
    kit?.dispose(); kit = null; plant = null; pts = []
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
    setTheme(isDark, C) { if (dead) return; try { build(isDark, C); fit(); if (RM) go() } catch (e) { fail(e) } },
    /** 导出静态海报（开发时用：public/login-poster-*.webp + 标签锚点比例） */
    capture(q = 0.82) {
      camera.position.copy(camAt(AZ)); camera.lookAt(ctr); camera.updateMatrixWorld()
      renderer.render(scene, camera)
      return { img: cv.toDataURL('image/webp', q), labels: anchors.map((a) => { const [x, y] = proj(a); return [+(x / W).toFixed(4), +(y / H).toFixed(4)] }) }
    },
    dispose,
  }
}
