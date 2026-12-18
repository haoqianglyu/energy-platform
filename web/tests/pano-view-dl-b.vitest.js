// 能源全景 5/5：3D 代码下载中换项目的时序——下载中换走、import 在换走期间回来，再换回来：在新画布上建起来（started 复位）。
// 闸门每个文件只能开一次（舞台模块只 import 一次），所以和 pano-view.vitest.js 分开放；文件头同那边。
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
beforeEach(() => { S.made = 0; S.disposed = 0 })

test('下载中换走、import 在换走期间回来，再换回来：在新画布上建起来', async () => {
  const w = await open(); await raf(); await raf()
  stationId.value = 1; await nextTick()
  S.open(); await settle()
  expect(S.made).toBe(0)
  stationId.value = 291; await settle()
  expect(w.find('canvas').exists()).toBe(true)
  expect(S.made).toBe(1)
  w.unmount(); expect(S.disposed).toBe(1)
})
