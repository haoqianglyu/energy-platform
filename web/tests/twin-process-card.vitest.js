// 组态孪生图 PR-10b：总览「工艺流程」卡片的 3D 入口和退回 2D 的接线（组态孪生图-3D方案 §2.7）
// - 设备不够（内存 < 4 GB / 核数 < 6 / 没有 WebGL2）不出切换按钮；手机默认 2D，多一个「3D」按钮，点开是低档；桌面高档
// - Twin3D 报太卡（slow）/ 出错（error）/ 分包加载失败 → 回到 2D 工艺图并提示，3D 按钮收起
// Twin3D 用桩（能 emit slow / error）；分包加载失败用 vi.doMock 让 import 拒绝（每条用例 resetModules 后重新引入卡片）
import { test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { shallowRef, ref } from 'vue'

vi.mock('../src/components/twin/Twin3D.vue', async () => {
  const { defineComponent, h } = await import('vue')   // 和卡片同一份 vue（每条用例 resetModules）
  return {
    __esModule: true,   // defineAsyncComponent 看到它才取 default
    default: defineComponent({
      name: 'Twin3DStub',
      props: { quality: Object, layout: Object, live: Object, selected: String, theme: String, views: Boolean },
      emits: ['slow', 'error', 'select'],
      setup: (p) => () => h('div', { 'data-testid': 'tw3-stub', 'data-tier': p.quality?.tier }),
    }),
  }
})
const LAYOUT = { station_id: 1, can_edit: true, devices: [{ id: 'c1', type: 'compressor', tag: 'C-01' }], links: [] }
vi.mock('../src/twin/useTwin.js', async (orig) => ({
  ...(await orig()),
  useTwin: () => ({ layout: shallowRef(LAYOUT), live: shallowRef({ status: 'active', devices: {} }), held: shallowRef({ status: 'active', devices: {} }), outage: ref(null), error: ref(''), stale: ref(false), retry() {} }),
}))
const STUBS = { TwinProcess2D: { template: '<div data-testid="p2d" />' }, TwinLegend: true, TwinSidebar: true, 'router-link': { template: '<a><slot /></a>' } }

let saved
function setEnv({ desktop = false, phone = true, memory = 8, cores = 8, webgl2 = true } = {}) {
  window.matchMedia = (q) => ({ matches: q.includes('min-width:1024px') ? desktop : q.includes('pointer: coarse') ? phone : false, media: q, addEventListener() {}, removeEventListener() {} })
  Object.defineProperty(window.screen, 'width', { value: desktop ? 1440 : 390, configurable: true })
  Object.defineProperty(window.screen, 'height', { value: desktop ? 900 : 844, configurable: true })
  Object.defineProperty(navigator, 'deviceMemory', { value: memory, configurable: true })
  Object.defineProperty(navigator, 'hardwareConcurrency', { value: cores, configurable: true })
  window.WebGLRenderingContext = function () {}
  HTMLCanvasElement.prototype.getContext = (k) => (k === 'webgl2' ? (webgl2 ? { getExtension: () => null } : null) : k === 'webgl' ? {} : null)
}
beforeEach(() => {
  saved = { mm: window.matchMedia, gc: HTMLCanvasElement.prototype.getContext }
  vi.resetModules()
})
const mounted = []
afterEach(() => {
  mounted.splice(0).forEach((w) => w.unmount())
  window.matchMedia = saved.mm; HTMLCanvasElement.prototype.getContext = saved.gc
})
async function card(env) {
  setEnv(env)
  const ProcessCard = (await import('../src/components/twin/ProcessCard.vue')).default
  const w = mount(ProcessCard, { global: { stubs: STUBS } })
  mounted.push(w)
  await flushPromises()
  return w
}
const btn3d = (w) => w.find('[data-testid=twin-view-switch]').findAll('button').find((b) => /3D/.test(b.text()))
async function open3d(w) {
  await btn3d(w).trigger('click')
  for (let i = 0; i < 5; i++) { await flushPromises(); await new Promise((r) => setTimeout(r, 0)) }
}

test('手机：默认 2D；有「2D / 3D」切换；点 3D 是低档；「编辑孪生图」手机上不出（让切换和「展示模式」排一行）', async () => {
  const w = await card()
  expect(w.find('[data-testid=p2d]').exists()).toBe(true)
  expect(w.find('[data-testid=tw3-stub]').exists()).toBe(false)
  const sw = w.find('[data-testid=twin-view-switch]')
  expect(sw.exists()).toBe(true)
  expect(sw.findAll('button').map((b) => b.text())).toEqual(['2D', '3D'])
  expect(w.find('[data-testid=twin-edit-link]').classes()).toContain('max-[600px]:hidden')
  await open3d(w)
  expect(w.find('[data-testid=tw3-stub]').attributes('data-tier')).toBe('low')
  expect(w.find('[data-testid=p2d]').exists()).toBe(false)
})

test('桌面：有切换，3D 是高档', async () => {
  const w = await card({ desktop: true, phone: false })
  await open3d(w)
    expect(w.find('[data-testid=tw3-stub]').attributes('data-tier')).toBe('high')
})

test('设备不够不出 3D 按钮：内存 < 4 GB、核数 < 6、没有 WebGL2', async () => {
  for (const env of [{ memory: 2 }, { cores: 4 }, { webgl2: false }]) {
    const w = await card(env)
    expect(w.find('[data-testid=twin-view-switch]').exists(), JSON.stringify(env)).toBe(false)
    expect(w.find('[data-testid=p2d]').exists()).toBe(true)
    vi.resetModules()
  }
})

test('太卡（Twin3D emit slow）：回到 2D 工艺图并提示平均帧时间，3D 按钮收起', async () => {
  const w = await card()
  await open3d(w)
  w.findComponent({ name: 'Twin3DStub' }).vm.$emit('slow', 60)
  await flushPromises()
  expect(w.find('[data-testid=tw3-stub]').exists()).toBe(false)
  expect(w.find('[data-testid=p2d]').exists()).toBe(true)
  expect(w.find('[data-testid=twin-slow]').text()).toContain('60 ms')
  expect(w.find('[data-testid=twin-view-switch]').exists()).toBe(false)
})

test('3D 出错（Twin3D emit error）：回到 2D 并提示', async () => {
  const w = await card()
  await open3d(w)
  w.findComponent({ name: 'Twin3DStub' }).vm.$emit('error', new Error('context lost'))
  await flushPromises()
  expect(w.find('[data-testid=p2d]').exists()).toBe(true)
  expect(w.text()).toContain('3D 不可用')
})

test('3D 分包加载失败（import 拒绝）：不留空框，回到 2D 并提示', async () => {
  vi.doMock('../src/components/twin/Twin3D.vue', () => Promise.reject(new TypeError('Failed to fetch dynamically imported module: /assets/Twin3D-xxxx.js')))
  const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
  const w = await card()
  await open3d(w)
  expect(w.find('[data-testid=p2d]').exists()).toBe(true)
  expect(w.find('[data-testid=twin-load-failed]').exists()).toBe(true)
  expect(w.find('[data-testid=twin-view-switch]').exists()).toBe(false)
  expect(warn).toHaveBeenCalled()
  warn.mockRestore()
  vi.doUnmock('../src/components/twin/Twin3D.vue')
})
