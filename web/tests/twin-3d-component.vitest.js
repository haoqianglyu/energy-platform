// 组态孪生图 PR-10a：挂真实的 Twin3D.vue（WebGLRenderer 换成不画图的桩，其余 three 对象照建）。
// ① 旧格式转模型库失败 → 回退旧套件，不报错切 2D；新格式出错不误走旧路径
// ② 六种状态在 3D 标签、侧边栏、2D、图例四处图标和文字一致（实际组件，不是辅助函数）
// ③ 同一视口（1280 × 800）默认视角下，st-demo-01 的空压机屏上宽度不小于合并前旧套件的 90%；默认视角不是「细长站」那一档
import { test, expect, vi, beforeAll, afterEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { mount, flushPromises } from '@vue/test-utils'

vi.mock('three', async (orig) => {
  const T = await orig()
  class WebGLRenderer {
    constructor() { this.domElement = document.createElement('canvas'); this.shadowMap = {}; this.info = { render: {} }; this.pr = 1 }
    setPixelRatio(p) { this.pr = p } getPixelRatio() { return this.pr } setSize() {} render() {} dispose() {} forceContextLoss() {}
  }
  return { ...T, WebGLRenderer }
})
const FAIL = vi.hoisted(() => ({ legacy: false, scene: false }))
vi.mock('@/twin/legacy3d.js', async (orig) => {
  const m = await orig()
  return { ...m, fromLegacy: (L) => { if (FAIL.legacy) throw new Error('转换失败（测试注入）'); return m.fromLegacy(L) } }
})
vi.mock('@/twin/scene.js', async (orig) => {
  const m = await orig()
  return { ...m, buildScene: (...a) => { if (FAIL.scene) throw new Error('建场景失败（测试注入）'); return m.buildScene(...a) } }
})
const KIT = vi.hoisted(() => ({ calls: 0 }))
vi.mock('@/twin/models3d.js', async (orig) => {
  const m = await orig()
  return { ...m, buildPlant: (...a) => { KIT.calls++; return m.buildPlant(...a) } }
})
vi.mock('@/api/client.js', async (orig) => ({ ...(await orig()), getSeries: async () => ({ series: [] }), getHistory: async () => ({ points: [] }) }))

HTMLCanvasElement.prototype.getContext = function () {
  return new Proxy({}, { get: (t, k) => (k in t ? t[k] : () => ({ addColorStop() {}, width: 0 })), set: (t, k, v) => ((t[k] = v), true) })
}
beforeAll(() => {
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, get() { return this.classList?.contains('tw3') ? 1280 : 0 } })
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, get() { return this.classList?.contains('tw3') ? 800 : 0 } })
})
const THREE = await import('three')
const Twin3D = (await import('@/components/twin/Twin3D.vue')).default
const TwinSidebar = (await import('@/components/twin/TwinSidebar.vue')).default
const TwinProcess2D = (await import('@/components/twin/TwinProcess2D.vue')).default
const TwinLegend = (await import('@/components/twin/TwinLegend.vue')).default
const { devView, stText } = await import('@/twin/state.js')

const read = (p) => JSON.parse(readFileSync(p, 'utf8'))
const demo = () => { const L = read('../config/twin/st-demo-01.json'); return { ...L, devices: L.devices.map((d) => ({ ...d, has_points: !!Object.keys(d.points || {}).length })) } }
const V = (key, value) => ({ key, label: key, unit: 'kW', value, quality: 'GOOD', kind: 'measured' })
// 六种状态：运行 / 故障（告警）/ 停机 / 离线 / 状态未知（hdr 有测点但没有实时数据）/ 无测点（f1）
const LIVE = { devices: { c1: { state: 'LOAD', values: [V('kw', 30)] }, c2: { state: 'FAULT', values: [V('kw', 0)] }, c3: { state: 'STOP', values: [V('kw', 0)] }, v1: { state: 'OFFLINE', values: [] } } }
const WANT = { c1: 'run', c2: 'alarm', c3: 'stop', v1: 'offline', hdr: 'unknown', f1: 'nopoint' }

let w = []
afterEach(() => { w.forEach((x) => x.unmount()); w = []; FAIL.legacy = FAIL.scene = false; KIT.calls = 0; vi.restoreAllMocks() })
async function mount3d(layout, live = LIVE) {
  const x = mount(Twin3D, { props: { layout, live, theme: 'warm' }, attachTo: document.body })
  w.push(x)
  await flushPromises()
  return { x, S: window.__twin3d.S }
}

test('旧格式转模型库失败：回退旧套件（buildPlant），不 emit error，留一条警告；新格式出错照常 emit error、不走旧路径', async () => {
  const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
  FAIL.legacy = true
  const { x, S } = await mount3d(demo())
  expect(x.emitted('error')).toBeUndefined()
  expect(KIT.calls).toBe(1)
  expect(S.v2).toBe(false)
  expect(S.plant.devices.has('c1')).toBe(true)
  expect(S.labels.size).toBeGreaterThan(0)
  expect(S.lib).toBeNull()                                        // 没有残留的模型库场景
  expect(S.scene.children.filter((o) => o.name === 'site')).toEqual([])
  expect(warn.mock.calls.some((c) => String(c[0]).includes('旧格式转模型库失败'))).toBe(true)

  FAIL.legacy = false; FAIL.scene = true
  const auto = read('../docs/platform-plan/组态孪生图-3D效果图/src/data/auto-air.json').layout
  const y = await mount3d(auto, { devices: {} })
  expect(y.x.emitted('error')).toBeTruthy()
  expect(KIT.calls).toBe(1)                                       // 新格式没有走旧套件
})

test('六种状态在 3D 标签、侧边栏、2D、图例四处：图标形状（StateIcon 的 st-*）和文字一致', async () => {
  const layout = demo()
  const { S } = await mount3d(layout)
  const p2 = mount(TwinProcess2D, { props: { layout, live: LIVE, orient: 'h' } }); w.push(p2)
  const lg = mount(TwinLegend, { props: { layout } }); w.push(lg)
  for (const [id, st] of Object.entries(WANT)) {
    const dev = layout.devices.find((d) => d.id === id), d = LIVE.devices[id]
    const text = stText(devView(dev, d).label)
    expect(devView(dev, d).st, id).toBe(st)
    // 3D 标签（实际 DOM）
    const el = S.labels.get(id).el
    expect(el.querySelector('.tw-ic').classList.contains(`st-${st}`), `3D ${id}`).toBe(true)
    expect(el.textContent, `3D ${id}`).toContain(text)
    // 侧边栏
    const sb = mount(TwinSidebar, { props: { dev, d } }); w.push(sb)
    expect(sb.find('.tws-state .tw-ic').classes(), `侧栏 ${id}`).toContain(`st-${st}`)
    expect(sb.find('.tws-state').text(), `侧栏 ${id}`).toContain(text)
    // 2D 图元
    const node = p2.find(`[data-id="${id}"]`)
    expect(node.find('.tw-ic').classes(), `2D ${id}`).toContain(`st-${st}`)
    expect(node.text() + node.attributes('aria-label'), `2D ${id}`).toContain(text)
    // 图例：同一个图标形状
    expect(lg.find(`.tw-ic.st-${st}`).exists(), `图例 ${st}`).toBe(true)
  }
})

test('st-demo-01 默认视角：不是细长站那一档；1280 × 800 下空压机屏上宽度 ≥ 合并前旧套件的 90%', async () => {
  const width = (S, id) => {
    const b = S.plant.devices.get(id).box, v = new THREE.Vector3()
    let x0 = Infinity, x1 = -Infinity
    for (const x of [b.min.x, b.max.x]) for (const y of [b.min.y, b.max.y]) for (const z of [b.min.z, b.max.z]) {
      v.set(x, y, z).project(S.camera)
      x0 = Math.min(x0, v.x); x1 = Math.max(x1, v.x)
    }
    return ((x1 - x0) / 2) * 1280
  }
  const { S } = await mount3d(demo())
  expect(S.v2).toBe(true)
  expect(S.long).toBe(false)
  const now = ['c1', 'c2', 'c3'].map((id) => width(S, id))
  w.forEach((x) => x.unmount()); w = []
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  FAIL.legacy = true                                            // 同一视口下的旧套件（合并前的样子）
  const { S: O } = await mount3d(demo())
  expect(O.v2).toBe(false)
  const before = ['c1', 'c2', 'c3'].map((id) => width(O, id))
  now.forEach((v, i) => expect(v, `c${i + 1}：现在 ${v.toFixed(0)} px，合并前 ${before[i].toFixed(0)} px`).toBeGreaterThanOrEqual(before[i] * 0.9))
})
