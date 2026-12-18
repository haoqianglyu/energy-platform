// 能源全景 6：舞台建好后按需换上 Blender 拖拉机。assets.js 换成记账的桩，看舞台把什么交给它：
// ① 主角那台（成品场门口那台单独的拖拉机）和成品场那排拖拉机都交过去；高档要高模、低档（手机）不要
// ② 加载失败：舞台照常、车还是程序版；③ 加载回来时已经离开：立刻放掉；正常时 dispose 一起放
// ④ 打开全景前不加载：只有舞台引用 assets.js，而且是动态 import
import { test, expect, vi, beforeEach } from 'vitest'
import { readFileSync, readdirSync } from 'node:fs'
import { installCanvas } from './pano-canvas.js'

const R = vi.hoisted(() => ({ made: [], calls: [], fail: false, gate: null, dropped: 0, cars: [], carsFail: false, crews: [], crewsFail: false }))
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
vi.mock('../src/pano/assets.js', () => ({
  upgradeTractors: async (o) => { R.calls.push(o); if (R.gate) await R.gate; if (R.fail) throw new Error('404'); return () => { R.dropped++ } },
}))
vi.mock('../src/pano/cars.js', async (orig) => ({ ...(await orig()), upgradeCars: async (fleets, o) => { R.cars.push({ fleets, ...o }); if (R.carsFail) throw new Error('404') } }))
vi.mock('../src/pano/people.js', async (orig) => ({ ...(await orig()), upgradeCrews: async (groups, o) => { R.crews.push({ groups, ...o }); if (R.crewsFail) throw new Error('404') } }))
installCanvas()
Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get: () => 800 })
Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get: () => 600 })
const { createStage } = await import('../src/pano/stage.js')
const cv = () => document.createElement('canvas')
const tick = () => new Promise((r) => setTimeout(r, 0))
beforeEach(() => { R.made.length = 0; R.calls.length = 0; R.fail = false; R.gate = null; R.dropped = 0; R.cars.length = 0; R.carsFail = false; R.crews.length = 0; R.crewsFail = false })

test('主角和成品场那排都交给加载器；高档要高模、低档不要', async () => {
  for (const tier of ['high', 'low']) {
    R.calls.length = 0
    const st = createStage(cv(), { tier }); await tick()
    expect(R.calls.length).toBe(1)
    const { hero, rows, hi } = R.calls[0]
    expect(hi).toBe(tier === 'high')
    expect(rows).toBe(st.scene.getObjectByName('yard-tractor'))
    expect(hero.userData.kind).toBe('tractor')
    expect(hero.position.toArray()).toEqual([213, 0, 63.5])
    st.dispose()
  }
})

test('路上和停车场两队车都交给加载器；高低档对应；离开后 alive 变 false；加载失败舞台照常', async () => {
  for (const tier of ['high', 'low']) {
    R.cars.length = 0
    const st = createStage(cv(), { tier }); await tick()
    expect(R.cars.length).toBe(1)
    const { fleets, hi, alive } = R.cars[0]
    expect(hi).toBe(tier === 'high')
    expect(fleets.map((f) => f.name).sort()).toEqual(['cars', 'traffic-cars'])
    for (const f of fleets) expect(st.scene.getObjectByName(f.name)).toBe(f)
    expect(alive()).toBe(true); st.dispose(); expect(alive()).toBe(false)
  }
  R.carsFail = true; const warn = vi.spyOn(console, 'warn').mockImplementation(() => {}), st = createStage(cv(), { tier: 'low' }); await tick(); await tick()
  expect(warn.mock.calls.some((c) => String(c[0]).includes('Blender 车'))).toBe(true); st.manual(true); expect(() => st.advance(1 / 30)).not.toThrow(); st.dispose(); warn.mockRestore()
})

test('工人和叉车：车间里和装车区的都交给加载器；高低档对应；离开后 alive 变 false；失败舞台照常；装车区的人每帧在动', async () => {
  for (const tier of ['high', 'low']) {
    R.crews.length = 0
    const st = createStage(cv(), { tier }); await tick()
    expect(R.crews.length).toBe(1)
    const { groups, hi, alive } = R.crews[0], all = []; st.scene.traverse((o) => { if (o.userData.tick) all.push(o) })
    expect(hi).toBe(tier === 'high'); expect(new Set(groups)).toEqual(new Set(all)); expect(all.length).toBeGreaterThan(6)
    const bay = groups.find((g) => g.name === 'worker'); let n = 0; const was = bay.userData.tick; bay.userData.tick = (t) => { n++; was(t) }
    st.manual(true); st.advance(1 / 30); expect(n).toBe(1)
    expect(alive()).toBe(true); st.dispose(); expect(alive()).toBe(false)
  }
  R.crewsFail = true; const warn = vi.spyOn(console, 'warn').mockImplementation(() => {}), st = createStage(cv(), { tier: 'low' }); await tick(); await tick()
  expect(warn.mock.calls.some((c) => String(c[0]).includes('工人叉车'))).toBe(true); st.manual(true); expect(() => st.advance(1 / 30)).not.toThrow(); st.dispose(); warn.mockRestore()
})

test('加载失败：舞台照常，不抛', async () => {
  R.fail = true
  const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
  const st = createStage(cv(), { tier: 'low' }); await tick(); await tick()
  expect(warn).toHaveBeenCalled()
  st.manual(true); expect(() => st.advance(1 / 30)).not.toThrow()
  st.dispose()
})

test('加载回来时已经离开：立刻放掉；正常时 dispose 一起放', async () => {
  let open; R.gate = new Promise((r) => { open = r })
  const a = createStage(cv(), { tier: 'low' }); await tick()
  a.dispose(); open(); await tick(); await tick()
  expect(R.dropped).toBe(1)
  R.gate = null
  const b = createStage(cv(), { tier: 'low' }); await tick(); await tick()
  expect(R.dropped).toBe(1)
  b.dispose()
  expect(R.dropped).toBe(2)
})

test('打开全景前不加载：只有舞台引用 assets.js，而且是动态 import', () => {
  const dir = 'src', hits = []
  for (const f of readdirSync(dir, { recursive: true })) if (/\.(js|vue)$/.test(f)) { const s = readFileSync(`${dir}/${f}`, 'utf8'); if (/pano\/assets\.js/.test(s) || (f.startsWith('pano/') && /['"]\.\/assets\.js['"]/.test(s))) hits.push([f, s]) }
  expect(hits.map(([f]) => f)).toEqual(['pano/stage.js'])
  expect(hits[0][1]).toMatch(/import\('\.\/assets\.js'\)/)
  expect(hits[0][1]).not.toMatch(/^import .*assets\.js/m)
})
