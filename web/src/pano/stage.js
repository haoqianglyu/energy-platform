// 全景舞台：渲染器、夜景灯光、后期（泛光 + 暗角）、镜头控制、固定机位和连续飞行、揭顶。
// 只建 three 对象；界面（大数字、右栏）在 Pano.vue 里。
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js'
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js'
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js'
import { ShaderPass } from 'three/addons/postprocessing/ShaderPass.js'
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js'
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js'
import { buildSite } from './site.js'
import { buildInterior, heroMachine, loadingBay, crewsOf } from './interior.js'
import { nightSky, disposeTextures } from './textures.js'
import { disposeMachines } from './machines.js'
import { SHOTS, FLIGHT } from './shots.js'

// 泛光前把异常像素压住：个别像素高光算出 Inf/NaN 时，泛光会把它放大成一个白球
const Clamp = {
  uniforms: { tDiffuse: { value: null } },
  vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.0); }',
  fragmentShader: 'uniform sampler2D tDiffuse; varying vec2 vUv; void main(){ vec4 c = texture2D(tDiffuse, vUv); if (any(isnan(c.rgb)) || any(isinf(c.rgb))) c.rgb = vec3(0.0); gl_FragColor = vec4(min(c.rgb, vec3(5.0)), c.a); }',
}
const Vignette = {
  uniforms: { tDiffuse: { value: null }, amount: { value: 0.32 }, wide: { value: 1 } },
  vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.0); }',
  fragmentShader: 'uniform sampler2D tDiffuse; uniform float amount; uniform float wide; varying vec2 vUv; void main(){ vec4 c = texture2D(tDiffuse, vUv); vec2 d = vec2(vUv.x * wide, vUv.y) - 0.5; float v = 1.0 - amount * smoothstep(0.25, 0.85, length(d * vec2(1.1, 1.0))); gl_FragColor = vec4(c.rgb * v, c.a); }',
}

/**
 * 建舞台。canvas：画布；opts.tier：'high' | 'low'（手机）。
 * 返回控制对象：{ setShot(id, { instant }), fly(), resize(), dispose(), stats(), onFrame(cb) }
 */
const MOON_OFF = new THREE.Vector3(-220, 380, 260), SHOP_OFF = new THREE.Vector3(-30, 100, 40)

export function createStage(canvas, { tier = 'high', pixelRatio = 1.5, model = null } = {}) {
  let made = null
  const track = (r) => (made = r)
  try { return model ? createStudio(canvas, model, pixelRatio, track) : buildStage(canvas, tier, pixelRatio, track) } catch (e) {
    made?.dispose(); made?.forceContextLoss()   // 建到一半出错：上下文先还掉再抛
    throw e
  }
}

function buildStage(canvas, tier, pixelRatio, track) {
  const hi = tier === 'high'
  const renderer = track(new THREE.WebGLRenderer({ canvas, antialias: false, powerPreference: 'high-performance', stencil: false }))
  renderer.setPixelRatio(pixelRatio)
  renderer.toneMapping = THREE.ACESFilmicToneMapping
  renderer.toneMappingExposure = 1.0
  renderer.shadowMap.enabled = true
  renderer.shadowMap.type = hi ? THREE.PCFSoftShadowMap : THREE.PCFShadowMap

  const scene = new THREE.Scene()
  scene.background = nightSky().map
  scene.fog = new THREE.FogExp2(0x262529, 0.0012)
  const pm = new THREE.PMREMGenerator(renderer), room = new RoomEnvironment()
  const env = pm.fromScene(room, 0.04).texture; pm.dispose(); room.dispose()
  scene.environment = env; scene.environmentIntensity = 0.16

  // 灯光：月光（带阴影）+ 天光；成品场和揭顶区再补几盏真灯
  const hemi = new THREE.HemisphereLight(0x50648a, 0x221e18, 0.55)
  const moon = new THREE.DirectionalLight(0xb4c8ec, 0.95)
  moon.castShadow = true
  moon.shadow.mapSize.set(hi ? 4096 : 1024, hi ? 4096 : 1024)
  moon.shadow.bias = -0.0004; moon.shadow.normalBias = 0.04
  const sc = moon.shadow.camera; sc.near = 1; sc.far = 900
  scene.add(hemi, moon, moon.target)
  const yardLights = []
  for (const [x, z] of [[183, -6], [238, -6], [183, 64], [238, 64], [210, 30]]) {
    const s = new THREE.SpotLight(0xe8efff, 520, 70, 0.8, 0.7, 2)
    s.position.set(x, 14, z); s.target.position.set(x + (210 - x) * 0.45, 0, z + (30 - z) * 0.45); s.castShadow = hi && x === 238 && z === 64 // 低档（手机）不开； 各自照自己那片，少重叠
    if (s.castShadow) { s.shadow.mapSize.set(2048, 2048); s.shadow.bias = -0.0005; s.shadow.camera.far = 120 }
    scene.add(s, s.target); yardLights.push(s)
  }
  // 车间里的补光：揭顶时打开（屋顶没了，车间灯光要能把设备照亮）
  const shopLight = new THREE.DirectionalLight(0xfff4e6, 0)
  scene.add(shopLight, shopLight.target)

  const site = buildSite({ hi, env })
  scene.add(site.root)
  const interior = buildInterior({ hi })
  scene.add(interior.group)
  // 近景主角：堆场最前排正中那台拖拉机前面再放一台（略转角度，像刚开出来）
  const hero = heroMachine('tractor'); hero.position.set(213, 0, 63.5); hero.rotation.y = -Math.PI / 2 + 0.75; scene.add(hero)
  // 发车：平板车上装一台收割机，旁边叉车和几个人
  const bay = loadingBay(), bayCrews = crewsOf(bay); scene.add(bay)
  const heroLight = new THREE.SpotLight(0xfff1dc, 220, 40, 0.5, 0.7, 2)
  heroLight.position.set(224, 10, 72); heroLight.target = hero; heroLight.castShadow = hi; heroLight.shadow.mapSize.set(1024, 1024); heroLight.shadow.bias = -0.0006
  scene.add(heroLight)
  // Blender 拖拉机（GLB）到了就换上主角和成品场那排；没到 / 失败一直用程序版
  let alive = true, dropGlb = null
  import('./assets.js').then((a) => a.upgradeTractors({ hero, rows: site.root.getObjectByName('yard-tractor'), hi }))
    .then((d) => { if (alive) dropGlb = d; else d() })
    .catch((e) => console.warn('[pano] Blender 拖拉机没加载上，用程序版：', e?.message || e))

  // 路上和停车场的车同样：先是程序版，GLB 到了换几何体（换上的由 site.dispose 一起放掉）
  import('./cars.js').then((c) => c.upgradeCars(site.fleets, { hi, alive: () => alive }))
    .catch((e) => console.warn('[pano] Blender 车没加载上，用程序版：', e?.message || e))
  import('./people.js').then((c) => c.upgradeCrews([...interior.crews, ...bayCrews], { hi, alive: () => alive }))
    .catch((e) => console.warn('[pano] Blender 工人叉车没加载上，用程序版：', e?.message || e))

  import('./shops/shop.js').then((c) => c.upgradeShops([...interior.zones.values()].filter((g) => g.userData.kit), { hi, alive: () => alive }))
    .catch((e) => console.warn('[pano] 车间设备模型没加载上，用方盒代替：', e?.message || e))

  const camera = new THREE.PerspectiveCamera(40, 1, 0.5, 4000)
  const controls = new OrbitControls(camera, canvas)
  controls.enableDamping = true; controls.dampingFactor = 0.08; controls.maxPolarAngle = Math.PI * 0.47; controls.minDistance = 4; controls.maxDistance = 1200
  controls.screenSpacePanning = false

  // 后期
  const size = new THREE.Vector2()
  const rt = new THREE.WebGLRenderTarget(1, 1, { type: THREE.HalfFloatType, samples: hi ? 4 : 2 })
  const composer = new EffectComposer(renderer, rt)
  composer.addPass(new RenderPass(scene, camera))
  composer.addPass(new ShaderPass(Clamp))
  const bloom = new UnrealBloomPass(new THREE.Vector2(256, 256), hi ? 0.4 : 0.3, 0.4, 0.92)
  composer.addPass(bloom)
  const vignette = new ShaderPass(Vignette); composer.addPass(vignette)
  composer.addPass(new OutputPass())

  // ---------- 揭顶 ----------
  const roofs = site.mainRoof.zones
  const roofState = new Map([...roofs.keys()].map((k) => [k, { open: 0, target: 0 }]))
  function setOpen(ids) {
    for (const [k, s] of roofState) s.target = ids.includes(k) ? 1 : 0
  }
  function stepRoofs(dt) {
    let any = 0
    for (const [k, s] of roofState) {
      if (s.open !== s.target) s.open = s.target > s.open ? Math.min(1, s.open + dt * 1.2) : Math.max(0, s.open - dt * 1.2)
      const g = roofs.get(k), op = 1 - s.open, inner = interior.zones.get(k)
      if (!g || !inner) continue   // 屋面分区和车间对不上（改布局时）：不揭这一区，不至于每帧报错
      g.visible = op > 0.001
      for (const m of g.userData.mats) { const tr = op < 0.999; if (m.transparent !== tr) { m.transparent = tr; m.needsUpdate = true } m.opacity = op; m.depthWrite = !tr }
      g.position.y = s.open * 6
      inner.visible = s.open > 0.001
      any = Math.max(any, s.open)
    }
    shopLight.intensity = any * 0.3
    moon.intensity = 0.95 - any * 0.2   // 外面压暗，车间成为最亮的地方
    hemi.intensity = 0.55 - any * 0.2  // 揭顶时压环境光，让车间有明暗
  }

  // ---------- 镜头 ----------
  let flight = null
  // 竖屏（手机）视野加宽，主体放得下
  let fovK = 1
  const setFov = (f) => { camera.userData.fov = f; camera.fov = f * fovK; camera.updateProjectionMatrix() }
  function lookAt(p, t) { camera.position.set(...p); controls.target.set(...t); controls.update() }
  const view = (id) => { const s = SHOTS[id]; return s && camera.aspect < 1 && s.tall ? { ...s, ...s.tall } : s } // 竖屏有自己的构图就用它
  let curShot = null, upright = null   // 当前机位（用户拖动过就不算了）；现在是不是竖屏
  function setShot(id, { instant = false } = {}) {
    const s = view(id); if (!s) return
    curShot = id
    setOpen(s.open || [])
    if (instant) { flight = null; lookAt(s.pos, s.target); setFov(s.fov || 40); for (const st of roofState.values()) st.open = st.target; return }
    const from = { pos: camera.position.toArray(), target: controls.target.toArray(), fov: camera.userData.fov || 40 }
    flight = { keys: [from, s], t: 0, dur: s.dur || 3 }
  }
  /** 连续飞行（M1 录屏用）：按 FLIGHT 里的关键帧走一遍 */
  function fly(onDone) {
    curShot = null
    const k0 = view(FLIGHT[0].shot)
    lookAt(k0.pos, k0.target); setFov(k0.fov || 40); setOpen(k0.open || [])
    for (const st of roofState.values()) st.open = st.target
    flight = { seq: FLIGHT.map((f) => ({ ...view(f.shot), dur: f.dur, hold: f.hold || 0 })), i: 0, t: 0, onDone }
  }
  const lerp3 = (a, b, k) => a.map((v, i) => v + (b[i] - v) * k)
  const ease = (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2)
  function stepFlight(dt) {
    if (!flight) return
    if (flight.keys) {
      flight.t += dt / flight.dur
      const k = ease(Math.min(1, flight.t)), [a, b] = flight.keys
      // 中途抬高一点（弧线飞行，不贴地穿楼）
      const lift = Math.sin(k * Math.PI) * Math.min(80, Math.hypot(a.pos[0] - b.pos[0], a.pos[1] - b.pos[1], a.pos[2] - b.pos[2]) * 0.25)
      const p = lerp3(a.pos, b.pos, k); p[1] += lift
      lookAt(p, lerp3(a.target, b.target, k)); setFov(a.fov + ((b.fov || 40) - a.fov) * k)
      if (flight.t >= 1) flight = null
      return
    }
    const seq = flight.seq, cur = seq[flight.i], nxt = seq[flight.i + 1]
    flight.t += dt
    if (!nxt) { if (flight.t < cur.hold) { orbitDrift(cur, flight.t); return } const d = flight.onDone; flight = null; d?.(); return }   // 最后一站也停够 hold
    if (flight.t < cur.hold) { orbitDrift(cur, flight.t); return }
    const k = Math.min(1, (flight.t - cur.hold) / nxt.dur), e = ease(k)
    if (k > 0.05 && nxt.open) setOpen(nxt.open)
    if (k > 0.5 && !nxt.open) setOpen([])
    const from = cur.drift ? driftPos(cur, cur.hold) : { pos: cur.pos, target: cur.target }
    const lift = Math.sin(e * Math.PI) * (nxt.lift ?? 40)
    const p = lerp3(from.pos, nxt.pos, e); p[1] += lift
    lookAt(p, lerp3(from.target, nxt.target, e)); setFov((cur.fov || 40) + ((nxt.fov || 40) - (cur.fov || 40)) * e)
    if (k >= 1) { flight.i++; flight.t = 0 }
  }
  // 停留时缓慢环绕（画面不死）
  function driftPos(s, t) {
    if (!s.drift) return { pos: s.pos, target: s.target }
    const [tx, , tz] = s.target, dx = s.pos[0] - tx, dz = s.pos[2] - tz, a = s.drift * t
    return { pos: [tx + dx * Math.cos(a) - dz * Math.sin(a), s.pos[1], tz + dx * Math.sin(a) + dz * Math.cos(a)], target: s.target }
  }
  function orbitDrift(s, t) { const d = driftPos(s, t); lookAt(d.pos, d.target) }
  controls.addEventListener('start', () => { curShot = null; const d = flight?.onDone; flight = null; d?.() })   // 用户拖动打断飞行：也算飞完，等着的人别挂住

  // 阴影相机跟着视点走（近处阴影清楚，远处也有）
  const snap = new THREE.Vector3()
  function fitShadow() {
    const t = controls.target, dist = camera.position.distanceTo(t), ext = THREE.MathUtils.clamp(dist * 0.9, 30, 330)
    snap.copy(t); const step = (ext * 2) / moon.shadow.mapSize.x; snap.x = Math.round(snap.x / step) * step; snap.z = Math.round(snap.z / step) * step
    moon.target.position.copy(snap); moon.position.copy(snap).add(MOON_OFF)
    if (sc.right !== ext) { sc.left = -ext; sc.right = ext; sc.top = ext; sc.bottom = -ext; sc.updateProjectionMatrix() }
    shopLight.target.position.copy(t); shopLight.position.copy(t).add(SHOP_OFF)
  }

  // ---------- 循环 ----------
  const clock = new THREE.Clock(), frames = []
  let raf = 0, t = 0, frameCbs = []
  // 右侧面板盖住画面右边多宽：inset = 现在，goal = 要去的。滑动途中画布铺满整宽、只移构图（不重建缓冲，画面不拉伸）；
  // 停下后画布收到面板左边为止，不白画被挡住的部分。投影按「露出来的那块」算，所以画布换宽度的那一刻画面不跳。
  const SLIDE = 0.32   // 秒，和 Pano.vue 的 --slide 一致
  let inset = 0, goal = 0, slide = null, sized = ''
  const cssWidth = () => { canvas.style.width = !slide && goal ? `calc(100% - ${goal}px)` : '100%' }
  function resize({ instant = true } = {}) {
    const w = canvas.clientWidth, h = canvas.clientHeight
    if (!w || !h) return
    if (sized !== `${w}x${h}`) {   // 尺寸没变就不动缓冲：重设会清空画面，闪一下
      sized = `${w}x${h}`; renderer.setSize(w, h, false); composer.setSize(w, h)
      renderer.getDrawingBufferSize(size); bloom.resolution.set(size.x / 2, size.y / 2)
    }
    const seen = slide ? Math.max(1, w - inset) : w
    camera.aspect = seen / h
    if (seen < w) camera.setViewOffset(seen, h, 0, 0, w, h); else camera.clearViewOffset()
    vignette.uniforms.wide.value = w / seen
    fovK = camera.aspect < 1 ? Math.min(1.6, Math.max(1, 0.75 / camera.aspect)) : 1; setFov(camera.userData.fov || 40)
    const was = upright; upright = camera.aspect < 1
    if (was !== null && was !== upright && SHOTS[curShot]?.tall) setShot(curShot, { instant })   // 转屏：换成那一套构图（面板滑动引起的就平滑飞过去）
  }
  function setInset(px, { instant = false } = {}) {
    if (px === goal && !(instant && slide)) return
    goal = px
    if (instant) { slide = null; inset = px } else slide = { from: inset, t: 0 }
    if (instant) { cssWidth(); resize() }   // 平滑的那种等下一帧再换宽度，和画面同一刻出来
  }
  function stepSlide(dt) {
    if (!slide) return
    slide.t = Math.min(1, slide.t + dt / SLIDE)
    inset = slide.from + (goal - slide.from) * (1 - Math.pow(1 - slide.t, 3))
    if (slide.t >= 1) slide = null
    cssWidth(); resize({ instant: false })
  }
  let manual = false   // 录屏：逐帧推进（固定步长），画面和实时一样，只是不受机器快慢影响
  function frame(dt) {
    t += dt
    stepSlide(dt); stepFlight(dt); stepRoofs(dt)
    if (!flight) controls.update()
    site.traffic.update(dt); interior.update(t); for (const c of bayCrews) c.userData.tick(t)
    fitShadow()
    renderer.info.reset()
    composer.render()
    for (const f of frameCbs) f(dt, t)
  }
  function loop() {
    raf = requestAnimationFrame(loop)
    const dt = Math.min(0.05, clock.getDelta())
    frames.push(performance.now()); if (frames.length > 240) frames.shift()
    if (!manual) frame(dt)
  }
  renderer.info.autoReset = false
  resize(); setShot('overview', { instant: true })
  frame(0); raf = requestAnimationFrame(loop)   // 第一帧同步画：出错直接抛给 createStage（还上下文），不会留下一个每帧报错的循环

  return {
    renderer, scene, camera, controls,
    setShot, fly, resize, setOpen,
    /** 右侧面板占多宽（CSS 像素，0 = 收起）：平滑铺满 / 让出；instant = 立即（窗口换版式、刚打开页面） */
    setInset,
    /** 截图自查用：镜头直接放到任意位置（不动揭顶） */
    view(pos, target, fov = 40) { flight = null; curShot = null; lookAt(pos, target); setFov(fov) },
    /** 录屏用：停掉实时推进，之后每次 advance(dt) 画一帧 */
    manual(on = true) { manual = on },
    advance(dt) { frame(dt) },
    onFrame(f) { frameCbs.push(f); return () => { frameCbs = frameCbs.filter((x) => x !== f) } },
    /** 最近 2 秒平均帧率 */
    fps() { const n = frames.length; if (n < 2) return 0; const now = frames[n - 1]; let i = n - 1; while (i > 0 && now - frames[i - 1] < 2000) i--; return ((n - 1 - i) * 1000) / Math.max(1, now - frames[i]) },
    info() { return { calls: renderer.info.render.calls, tris: renderer.info.render.triangles, geos: renderer.info.memory.geometries, tex: renderer.info.memory.textures, samples: rt.samples } },
    dispose() {
      cancelAnimationFrame(raf); controls.dispose(); alive = false; dropGlb?.()
      site.dispose(); disposeMachines(); disposeTextures()
      interior.dispose()
      rt.dispose(); composer.dispose?.(); env.dispose(); renderer.dispose(); renderer.forceContextLoss()   // 不还上下文的话来回进出会攒到浏览器上限
    },
  }
}

/** 看模型用的摄影棚（?model=tractor）：灰底、三点光，方便逐台打磨整机 */
function createStudio(canvas, kind, pixelRatio, track) {
  const renderer = track(new THREE.WebGLRenderer({ canvas, antialias: true }))
  renderer.setPixelRatio(pixelRatio); renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.shadowMap.enabled = true
  const scene = new THREE.Scene(); scene.background = new THREE.Color(0x3a3f45)
  const pm = new THREE.PMREMGenerator(renderer), room = new RoomEnvironment()
  scene.environment = pm.fromScene(room, 0.04).texture; scene.environmentIntensity = 0.5; pm.dispose(); room.dispose()
  const key = new THREE.DirectionalLight(0xffffff, 2.2); key.position.set(6, 9, 7); key.castShadow = true; key.shadow.mapSize.set(2048, 2048)
  Object.assign(key.shadow.camera, { left: -6, right: 6, top: 6, bottom: -6 }); key.shadow.bias = -0.0005
  scene.add(key, new THREE.HemisphereLight(0xdfe8f0, 0x3a332c, 0.8))
  const floor = new THREE.Mesh(new THREE.CircleGeometry(9, 48).rotateX(-Math.PI / 2), new THREE.MeshStandardMaterial({ color: 0x8a8f94, roughness: 0.85 })); floor.receiveShadow = true; scene.add(floor)
  const m = heroMachine(kind); scene.add(m)
  const camera = new THREE.PerspectiveCamera(32, 1, 0.1, 200)
  const controls = new OrbitControls(camera, canvas); controls.target.set(0, 1.1, 0); camera.position.set(6.5, 3.2, 6.5); controls.update()
  const frames = []; let raf = 0
  function resize() { const w = canvas.clientWidth, h = canvas.clientHeight; renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix() }
  function loop() { raf = requestAnimationFrame(loop); frames.push(performance.now()); if (frames.length > 120) frames.shift(); controls.update(); renderer.render(scene, camera); cbs.forEach((f) => f()) }
  let cbs = []
  resize(); loop()
  const views = { front: [6.5, 2.6, 2.2], side: [0, 1.6, 8.5], back: [-6.5, 3.2, -4], top: [3, 9, 3], q: [6.5, 3.2, 6.5] }
  return {
    renderer, scene, camera, controls, resize, fly() {}, setOpen() {}, setInset(px) { canvas.style.width = px ? `calc(100% - ${px}px)` : '100%' },
    setShot(id) { const p = views[id] || views.q; camera.position.set(...p); controls.update() },
    onFrame(f) { cbs.push(f); return () => { cbs = cbs.filter((x) => x !== f) } },
    fps: () => 60, info: () => ({ calls: renderer.info.render.calls, tris: renderer.info.render.triangles }),
    dispose() { cancelAnimationFrame(raf); controls.dispose(); renderer.dispose(); renderer.forceContextLoss() },
  }
}
