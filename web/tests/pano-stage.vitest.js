// 能源全景 4/5：渲染舞台的建和拆（WebGLRenderer 换成记账的桩，其余 three 对象照建）。
// ① dispose：取消 rAF、放掉 renderer、还 WebGL 上下文（来回进出不会攒到浏览器上限）
// ② 建到一半出错：先还上下文再抛；③ 低档（手机）：投光灯和主角灯不投影，月光阴影 1024
// ④ 揭顶：打开的车间屋面淡出、车间内部出现，关上反过来；看不见的车间动画不更新 ⑤ 连续飞行最后一站停够才回调，被拖动打断也会回调 ⑥ 机位切换到位
import { test, expect, vi, beforeEach } from 'vitest'
import { installCanvas } from './pano-canvas.js'

const R = vi.hoisted(() => ({ made: [], failSite: false }))
vi.mock('three', async (orig) => {
  const T = await orig()
  class WebGLRenderer {
    constructor() {
      this.domElement = document.createElement('canvas'); this.shadowMap = {}; this.info = { render: { calls: 0, triangles: 0 }, memory: {}, reset() {} }
      this.capabilities = { isWebGL2: true, maxSamples: 4 }; this.calls = { dispose: 0, lost: 0 }; this.pr = 1; this.target = null
      this.coordinateSystem = T.WebGLCoordinateSystem; this.xr = { enabled: false }; this.autoClear = true; this.toneMapping = 0; this.outputColorSpace = T.SRGBColorSpace; this.shadowMap = { enabled: false }
      R.made.push(this)
      return new Proxy(this, { get: (t, k) => (k in t ? t[k] : () => {}) })
    }
    setPixelRatio(p) { this.pr = p } getPixelRatio() { return this.pr }
    getSize(v) { return v.set(800, 600) } getDrawingBufferSize(v) { return v.set(800, 600) }
    getRenderTarget() { return this.target } setRenderTarget(t) { this.target = t }
    getClearColor(c) { return c } getClearAlpha() { return 1 } getContext() { return { getExtension: () => null, getParameter: () => 0 } }
    dispose() { this.calls.dispose++ } forceContextLoss() { this.calls.lost++ }
  }
  return { ...T, WebGLRenderer }
})
vi.mock('../src/pano/site.js', async (orig) => {
  const m = await orig()
  return { ...m, buildSite: (...a) => { if (R.failSite) throw new Error('建厂区失败（测试注入）'); return m.buildSite(...a) } }
})
installCanvas()
Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => 800 })
Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get: () => 600 })
const { createStage } = await import('../src/pano/stage.js')
const { SHOTS, FLIGHT } = await import('../src/pano/shots.js')
const cv = () => document.createElement('canvas')
beforeEach(() => { R.made.length = 0; R.failSite = false })

test('dispose：取消 rAF、放掉 renderer、还上下文', () => {
  const caf = vi.spyOn(globalThis, 'cancelAnimationFrame')
  const st = createStage(cv(), { tier: 'high' })
  const r = R.made[0]
  st.dispose()
  expect(caf).toHaveBeenCalled()
  expect(r.calls.dispose).toBe(1); expect(r.calls.lost).toBe(1)
})

test('建到一半出错：先还上下文再抛', () => {
  R.failSite = true
  expect(() => createStage(cv(), { tier: 'high' })).toThrow('建厂区失败')
  expect(R.made[0].calls.lost).toBe(1)
})

test('低档：投光灯和主角灯都不投影，月光阴影 1024；高档有', () => {
  const shadows = (st) => { const n = []; st.scene.traverse((o) => { if (o.isSpotLight && o.castShadow) n.push(o) }); return n }
  const moon = (st) => { let m = null; st.scene.traverse((o) => { if (o.isDirectionalLight && o.castShadow) m = o }); return m }
  const lo = createStage(cv(), { tier: 'low' })
  expect(shadows(lo).length).toBe(0); expect(moon(lo).shadow.mapSize.x).toBe(1024)
  lo.dispose()
  const hi = createStage(cv(), { tier: 'high' })
  expect(shadows(hi).length).toBeGreaterThan(0); expect(moon(hi).shadow.mapSize.x).toBeGreaterThan(1024)
  hi.dispose()
})

test('揭顶：打开的车间屋面淡出、内部出现；关上后反过来', () => {
  const st = createStage(cv(), { tier: 'low' })
  st.manual(true)
  const roof = st.scene.getObjectByName('roof-weld'), inner = st.scene.getObjectByName('in-weld')
  expect(roof.visible).toBe(true); expect(inner.visible).toBe(false)
  st.setOpen(['weld'])
  for (let i = 0; i < 60; i++) st.advance(1 / 30)
  expect(roof.visible).toBe(false); expect(inner.visible).toBe(true)
  expect(st.scene.getObjectByName('in-asm').visible).toBe(false)
  st.setOpen([])
  for (let i = 0; i < 60; i++) st.advance(1 / 30)
  expect(roof.visible).toBe(true); expect(inner.visible).toBe(false)
  st.dispose()
})

test('连续飞行：最后一站停够 hold 才回调；中途被拖动打断也回调', () => {
  const st = createStage(cv(), { tier: 'low' })
  st.manual(true)
  const total = FLIGHT.reduce((a, f, i) => a + (f.hold || 0) + (i ? f.dur : 0), 0), last = FLIGHT[FLIGHT.length - 1].hold || 0
  expect(last).toBeGreaterThan(0.5)
  const done = vi.fn()
  st.fly(done)
  const dt = 1 / 30
  for (let t = 0; t < total - last / 2; t += dt) st.advance(dt)
  expect(done, '最后一站还没停够就回调了').not.toHaveBeenCalled()
  for (let t = 0; t < last + 1; t += dt) st.advance(dt)
  expect(done).toHaveBeenCalledTimes(1)
  const cut = vi.fn()
  st.fly(cut); st.advance(dt)
  st.controls.dispatchEvent({ type: 'start' })
  expect(cut).toHaveBeenCalledTimes(1)
  st.dispose()
})

test('机位：立即切到位；平滑切换飞完后到位', () => {
  const st = createStage(cv(), { tier: 'low' })
  st.manual(true)
  st.setShot('weld', { instant: true })
  expect(st.camera.position.toArray().map((v) => +v.toFixed(3))).toEqual(SHOTS.weld.pos)
  expect(st.controls.target.toArray().map((v) => +v.toFixed(3))).toEqual(SHOTS.weld.target)
  st.setShot('overview')
  for (let i = 0; i < 30 * 10; i++) st.advance(1 / 30)
  expect(st.camera.position.distanceTo({ x: SHOTS.overview.pos[0], y: SHOTS.overview.pos[1], z: SHOTS.overview.pos[2] })).toBeLessThan(SHOTS.overview.pos[1] * 0.1)   // 慢慢环绕漂移，允许一点偏
  st.dispose()
})

test('车间动画只在揭顶看得见时更新', () => {
  const st = createStage(cv(), { tier: 'low' })
  st.manual(true)
  const paint = st.scene.getObjectByName('in-paint')
  let hang = null; paint.traverse((o) => { if (o.isInstancedMesh && o.count === 60) hang = o })
  const snap = () => Array.from(hang.instanceMatrix.array.slice(0, 16))
  const a = snap(); for (let i = 0; i < 10; i++) st.advance(1 / 30)
  expect(snap(), '车间没揭顶，悬挂链不该动').toEqual(a)
  st.setOpen(['paint']); for (let i = 0; i < 40; i++) st.advance(1 / 30)
  const b = snap(); st.advance(1 / 30)
  expect(snap()).not.toEqual(b)
  st.dispose()
})

test('竖屏（手机）：写了 tall 的机位用竖屏构图，没写的照旧；横屏都用原来的', () => {
  const at = (st, id) => { st.setShot(id, { instant: true }); return [st.camera.position, st.controls.target].map((v) => v.toArray().map((n) => +n.toFixed(3))) }
  const tall = Object.entries(SHOTS).filter(([, s]) => s.tall); expect(tall.map(([id]) => id).sort()).toEqual(['court', 'paint', 'top'])
  const wide = createStage(cv(), { tier: 'low' })
  for (const [id, s] of tall) expect(at(wide, id)).toEqual([s.pos, s.target])
  wide.dispose()
  const c = cv(); Object.defineProperty(c, 'clientWidth', { value: 390 }); Object.defineProperty(c, 'clientHeight', { value: 800 })
  const st = createStage(c, { tier: 'low' })
  for (const [id, s] of tall) expect(at(st, id), id).toEqual([s.tall.pos, s.tall.target])
  expect(at(st, 'weld')).toEqual([SHOTS.weld.pos, SHOTS.weld.target])
  st.dispose()
})

test('抗锯齿：电脑 4 倍，手机低档 2 倍（画到离屏目标，画布自带的抗锯齿用不上）', () => {
  for (const [tier, n] of [['high', 4], ['low', 2]]) { const st = createStage(cv(), { tier }); expect(st.info().samples, tier).toBe(n); st.dispose() }
})

test('转屏：停在有竖屏构图的机位时换成对应那套；用户拖动过就不动', () => {
  let w = 390, h = 800; const c = cv(); Object.defineProperty(c, 'clientWidth', { get: () => w }); Object.defineProperty(c, 'clientHeight', { get: () => h })
  const st = createStage(c, { tier: 'low' }), pos = () => st.camera.position.toArray().map((n) => +n.toFixed(3)), turn = () => { [w, h] = [h, w]; st.resize() }
  st.setShot('court', { instant: true }); expect(pos()).toEqual(SHOTS.court.tall.pos)
  turn(); expect(pos()).toEqual(SHOTS.court.pos)
  turn(); expect(pos()).toEqual(SHOTS.court.tall.pos)
  st.manual(true); st.setShot('overview', { instant: true }); st.setShot('court'); st.advance(0.5); turn()   // 飞到一半转屏：停在新构图上
  for (let i = 0; i < 200; i++) st.advance(0.05)
  expect(pos(), '飞行途中转屏').toEqual(SHOTS.court.pos); turn()
  st.controls.dispatchEvent({ type: 'start' }); turn(); expect(pos(), '拖动过').toEqual(SHOTS.court.tall.pos)
  w = 768; h = 900; st.resize(); expect(st.camera.fov, '竖屏视野不比原来窄').toBeGreaterThanOrEqual(SHOTS.court.fov)
  st.dispose()
})
