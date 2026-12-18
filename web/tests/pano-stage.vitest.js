// 能源全景 4/5：渲染舞台的建和拆（WebGLRenderer 换成记账的桩，其余 three 对象照建）。
// ① dispose：取消 rAF、放掉 renderer、还 WebGL 上下文（来回进出不会攒到浏览器上限）
// ② 建到一半出错：先还上下文再抛；③ 低档（手机）：投光灯和主角灯不投影，月光阴影 1024
// ④ 揭顶：打开的车间屋面淡出、车间内部出现，关上反过来；看不见的车间动画不更新 ⑤ 连续飞行能飞完，被拖动打断也会回调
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

test('连续飞行：一直推进能飞完并回调；中途被拖动打断也回调', () => {
  const st = createStage(cv(), { tier: 'low' })
  st.manual(true)
  const done = vi.fn()
  st.fly(done)
  for (let i = 0; i < 30 * 60 && !done.mock.calls.length; i++) st.advance(1 / 30)
  expect(done).toHaveBeenCalledTimes(1)
  const cut = vi.fn()
  st.fly(cut); st.advance(1 / 30)
  st.controls.dispatchEvent({ type: 'start' })
  expect(cut).toHaveBeenCalledTimes(1)
  st.dispose()
})
