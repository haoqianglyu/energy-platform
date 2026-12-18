// 能源全景 5/5：看板「全景」页的生命周期（舞台换成记账的桩，不画图）。
// ① 3D 代码还在下载就离开：不再建舞台（这条要第一个跑：桩模块第一次加载时卡在闸门上）
// ② 切到没有厂区的项目：放掉旧舞台、只出说明；切回来：在新画布上重新建
// ③ 没有厂区的项目直接打开：不建舞台；④ 这台手机不给 3D：不建舞台，统计面板直接展开
// ⑤ window.__pano 只在开发或 ?rec=1 时挂，离开时删掉；⑥ 离开页面放掉舞台
// ⑦ store.features.pano 跟着当前项目的站码走（菜单按它出）
import { test, expect, vi, beforeEach, afterEach } from 'vitest'
import { h } from 'vue'
import { nextTick } from 'vue'
import { mount, flushPromises } from '@vue/test-utils'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'

const S = vi.hoisted(() => {
  const S = { made: 0, disposed: 0, q: { tier: 'high' } }
  S.newGate = () => { S.gate = new Promise((r) => { S.open = r }) }   // 舞台模块下一次被 import 时卡在这里，直到 S.open()
  S.newGate()
  return S
})
vi.mock('../src/pano/stage.js', async () => {
  await S.gate
  return { createStage: () => { S.made++; return { setShot() {}, setInset() {}, resize() {}, onFrame() {}, fly() {}, fps: () => 60, info: () => ({}), dispose() { S.disposed++ } } } }
})
vi.mock('../src/twin/quality.js', () => ({ qualityOf: () => S.q, envNow: () => ({ phone: S.q == null }) }))
globalThis.ResizeObserver ||= class { observe() {} disconnect() {} }
const Pano = (await import('../src/views/Pano.vue')).default
const { stations, stationId, features } = await import('../src/store.js')

const LIST = { stations: [{ id: 291, code: 'st-49ed6416', name: '洋马农机（无锡）' }, { id: 1, code: 'st-lab-01', name: '实验台' }] }
const raf = () => new Promise((r) => requestAnimationFrame(() => r()))
const settle = async () => { for (let i = 0; i < 3; i++) { await flushPromises(); await raf() } await flushPromises() }
async function open(path = '/pano', sid = 291) {
  stations.value = LIST; stationId.value = sid
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/pano', name: 'pano', component: Pano }, { path: '/pano/show', name: 'pano-show', component: Pano }, { path: '/', component: { render: () => null } }] })
  router.push(path); await router.isReady()
  return mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body })
}
beforeEach(() => { S.made = 0; S.disposed = 0; S.q = { tier: 'high' } })
afterEach(() => { vi.unstubAllEnvs(); document.body.innerHTML = '' })

test('3D 代码还在下载就离开：不再建舞台', async () => {
  const w = await open()
  await raf(); await raf()   // start() 已经在等 import（闸门关着）
  w.unmount()
  S.open(); await settle()
  expect(S.made).toBe(0)
})

test('切到没有厂区的项目：放掉旧舞台、出说明；切回来重新建', async () => {
  const w = await open(); await settle()
  expect(S.made).toBe(1)
  stationId.value = 1; await settle()
  expect(w.find('[data-testid=pano-none]').exists()).toBe(true)
  expect(w.find('canvas').exists()).toBe(false)
  expect(S.disposed).toBe(1)
  stationId.value = 291; await settle()
  expect(w.find('canvas').exists()).toBe(true)
  expect(S.made).toBe(2)
  w.unmount(); expect(S.disposed).toBe(2)   // 离开页面放掉
})

test('没有厂区的项目直接打开：不建舞台，只有说明', async () => {
  const w = await open('/pano', 1); await settle()
  expect(S.made).toBe(0)
  expect(w.find('[data-testid=pano-none]').text()).toContain('实验台')
  w.unmount()
})

test('这台手机不给 3D：不建舞台，统计面板直接展开', async () => {
  S.q = null
  const w = await open(); await settle()
  expect(S.made).toBe(0)
  expect(w.find('canvas').exists()).toBe(false)
  expect(w.find('.side').exists()).toBe(true)
  w.unmount()
})

test('window.__pano：线上不挂；?rec=1 才挂，离开时删掉', async () => {
  vi.stubEnv('DEV', false)
  let w = await open(); await settle()
  expect(window.__pano).toBeUndefined()
  w.unmount()
  w = await open('/pano?rec=1'); await settle()
  expect(typeof window.__pano?.setShot).toBe('function')
  w.unmount()
  expect(window.__pano).toBeUndefined()
})

test('全屏演示：标题是项目名，有「退出演示」', async () => {
  const w = await open('/pano/show'); await settle()
  expect(w.find('.pn-brand').text()).toContain('洋马农机（无锡）')
  expect(w.find('[data-testid=pano-mode]').text()).toBe('退出演示')
  w.unmount()
})

test('store.features.pano 跟着当前项目的站码走', () => {
  stations.value = LIST
  stationId.value = 291; expect(features.value.pano).toBe(true)
  stationId.value = 1; expect(features.value.pano).toBe(false)
  stations.value = null; expect(features.value.pano).toBe(false)
})

test('机位条是横滑的：换机位后滚到当前那个按钮，居中', async () => {
  const w = await open(); await settle()
  const bar = w.find('.shots').element, got = []; bar.scrollTo = (o) => got.push(o)
  const btn = w.findAll('.shots button').find((b) => b.text() === '高架')
  Object.defineProperty(bar, 'clientWidth', { value: 360 }); Object.defineProperty(btn.element, 'offsetLeft', { value: 600 }); Object.defineProperty(btn.element, 'offsetWidth', { value: 60 })
  await btn.trigger('click'); await settle()
  expect(got.at(-1)?.left).toBe(450)
  w.unmount()
})

test('?shot= 直接打开靠后的机位：机位条一出来就滚过去', async () => {
  const got = [], old = Element.prototype.scrollTo; Element.prototype.scrollTo = function (o) { if (this.classList.contains('shots')) got.push(this.querySelector('.on').textContent) }
  const w = await open('/pano?shot=elevated'); await settle()
  expect(got).toContain('高架')
  w.unmount(); Element.prototype.scrollTo = old
})
