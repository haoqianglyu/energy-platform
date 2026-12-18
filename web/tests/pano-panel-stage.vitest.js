// 能源全景：右侧统计面板收起 / 展开时 3D 怎么跟（stage.js 的 setInset）。真正的面板样式、贴边在 e2e/pano-layout 里量。
// ① 滑动全程画面不拉伸、不跳：主体中心一路平滑移动，同样的东西在屏幕上一样大；② 一次开合最多重设一次画布尺寸；
// ③ 停下后构图和直接在那个宽度打开一样；④ 滑到一半反悔从当前位置接着走；⑤ 横竖构图切换是飞过去；⑥ 立即模式一步到位
import { test, expect, vi } from 'vitest'
import * as THREE0 from 'three'
import { installCanvas } from './pano-canvas.js'

vi.mock('three', async (orig) => {
  const T = await orig()
  class WebGLRenderer {
    constructor() {
      this.domElement = document.createElement('canvas'); this.shadowMap = {}; this.info = { render: {}, memory: {}, reset() {} }; this.capabilities = { isWebGL2: true, maxSamples: 4 }; this.target = null
      this.coordinateSystem = T.WebGLCoordinateSystem; this.xr = { enabled: false }; this.autoClear = true; this.toneMapping = 0; this.outputColorSpace = T.SRGBColorSpace; this.sizes = []
      return new Proxy(this, { get: (t, k) => (k in t ? t[k] : () => {}) })
    }
    setSize(w, h) { this.sizes.push(`${w}x${h}`) } getPixelRatio() { return 1 }
    getSize(v) { return v.set(800, 600) } getDrawingBufferSize(v) { return v.set(800, 600) } getRenderTarget() { return this.target } setRenderTarget(t) { this.target = t }
    getClearColor(c) { return c } getClearAlpha() { return 1 } getContext() { return { getExtension: () => null, getParameter: () => 0 } }
  }
  return { ...T, WebGLRenderer }
})
installCanvas()
const { createStage } = await import('../src/pano/stage.js')
const { SHOTS } = await import('../src/pano/shots.js')

/** 画布：宽跟着 style.width 走（外框 W 宽），像真的排版一样 */
function make(W, H, px = 0) {
  const c = document.createElement('canvas')
  Object.defineProperty(c, 'clientWidth', { get: () => W - (Number(c.style.width.match(/- (\d+)px/)?.[1]) || 0) }); Object.defineProperty(c, 'clientHeight', { get: () => H })
  const st = createStage(c, { tier: 'low' }); st.manual(true); st.setInset(px, { instant: true }); st.setShot('weld', { instant: true }); st.advance(0)
  /** 世界坐标 → 画布上的像素位置 */
  const px2 = (v) => { const q = new THREE0.Vector3(...v).project(st.camera); return [(q.x + 1) / 2 * c.clientWidth, (1 - q.y) / 2 * H] }
  return { st, c, px2, mid: () => px2(SHOTS.weld.target)[0], gap: () => { const [x, , z] = SHOTS.weld.target, a = px2([x - 5, 0, z]), b = px2([x + 5, 0, z]); return Math.hypot(a[0] - b[0], a[1] - b[1]) } }
}

test.each([['收起', 380, 0], ['展开', 0, 380]])('%s：一路平滑、不拉伸，停下后和直接打开一样，画布只改一次大小', (_, from, to) => {
  const a = make(1400, 800, from), x0 = a.mid(), g0 = a.gap(), n0 = a.st.renderer.sizes.length; let x = x0
  expect(x0).toBeCloseTo((1400 - from) / 2, 1)
  a.st.setInset(to)
  for (let i = 0; i < 30; i++) {
    a.st.advance(1 / 60); const n = a.mid(); expect(Math.sign(from - to) * (n - x)).toBeGreaterThanOrEqual(-1e-6); expect(Math.abs(n - x), `第 ${i} 帧跳了`).toBeLessThan(40)
    expect(a.gap(), `第 ${i} 帧拉伸了`).toBeCloseTo(g0, 1); x = n
  }
  const b = make(1400, 800, to); expect(a.mid()).toBeCloseTo(b.mid(), 3); expect(a.c.clientWidth).toBe(1400 - to); expect(a.st.camera.aspect).toBeCloseTo(b.st.camera.aspect, 6); expect(a.st.camera.view?.enabled || false).toBe(false)
  expect(a.st.renderer.sizes.length - n0).toBe(1); a.st.resize(); expect(a.st.renderer.sizes.length - n0, '尺寸没变又清了一次画面').toBe(1)
  a.st.dispose(); b.st.dispose()
})

test('滑到一半反悔：从当前位置接着走，不跳回头', () => {
  const a = make(1400, 800, 380); a.st.setInset(0); for (let i = 0; i < 5; i++) a.st.advance(1 / 60)
  const x = a.mid(); expect(x).toBeGreaterThan(520); a.st.setInset(380); a.st.advance(0.001); expect(Math.abs(a.mid() - x)).toBeLessThan(5)
  for (let i = 0; i < 30; i++) a.st.advance(1 / 60); expect(a.mid()).toBeCloseTo(510, 1); expect(a.c.clientWidth).toBe(1020); a.st.dispose()
})

test('面板开合让画面在竖构图和横构图之间切换：镜头飞过去，不瞬移', () => {
  const a = make(1000, 700, 380), pos = () => a.st.camera.position.toArray(); a.st.setShot('court', { instant: true }); pos().forEach((v, i) => expect(v).toBeCloseTo(SHOTS.court.tall.pos[i], 3))
  a.st.setInset(0); let p = pos(), top = 0
  const far = new THREE0.Vector3(...SHOTS.court.tall.pos).distanceTo(new THREE0.Vector3(...SHOTS.court.pos))
  for (let i = 0; i < 400; i++) { a.st.advance(1 / 60); const q = pos(); top = Math.max(top, Math.hypot(...q.map((v, k) => v - p[k]))); p = q }
  p.forEach((v, i) => expect(v).toBeCloseTo(SHOTS.court.pos[i], 3)); expect(top, '瞬移了').toBeLessThan(far * 0.2); a.st.dispose()
})

test('立即模式：一步到位，不留滑动', () => {
  const a = make(1400, 800, 380); a.st.setInset(0); a.st.advance(1 / 60); a.st.setInset(0, { instant: true }); expect(a.mid()).toBeCloseTo(700, 1)
  a.st.setInset(380, { instant: true }); expect(a.c.clientWidth).toBe(1020); expect(a.mid()).toBeCloseTo(510, 1); const x = a.mid(); a.st.advance(1 / 60); expect(a.mid()).toBeCloseTo(x, 3); a.st.dispose()
})

test('看模型的摄影棚也有 setInset：让出面板、收起铺满', () => {
  const c = document.createElement('canvas'), st = createStage(c, { tier: 'low', model: 'tractor' })
  st.setInset(380, { instant: true }); expect(c.style.width).toContain('380px'); st.setInset(0); expect(c.style.width).toBe('100%'); st.dispose()
})
