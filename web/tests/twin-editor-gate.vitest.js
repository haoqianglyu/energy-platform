// 孪生图编辑器 E2：手机宽度（< 768）打开 /projects/:id/twin 不加载编辑器代码（编辑器设计 §5、§3.7「路由层判断」），
// 只显示「请在电脑上编辑」+ 草稿的只读预览。TwinEditor.vue 换成计数的假模块：被 import 一次就会加 1。
import { test, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick } from 'vue'
import { createRouter, createMemoryHistory, RouterView } from 'vue-router'
import { fixtureMe } from './admin-me-fixtures.mjs'

const loaded = vi.hoisted(() => ({ n: 0 }))
vi.mock('../src/admin/views/TwinEditor.vue', () => { loaded.n++; return { __esModule: true, default: { render: () => h('div', { 'data-testid': 'twin-editor' }) } } })
const api = vi.hoisted(() => ({}))
vi.mock('../src/admin/api.js', async (orig) => ({ ...(await orig()), api: new Proxy({}, { get: (_, k) => (...a) => api[k](...a) }) }))
import { me } from '../src/admin/me.js'
import { mockTwinLayout } from '../src/api/mock.js'

const settle = async () => { for (let i = 0; i < 10; i++) { await flushPromises(); await nextTick() } }
const $ = (s) => document.body.querySelector(`[data-testid="${s}"]`)
async function open(phone) {
  window.matchMedia = (q) => ({ matches: phone, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }] })
  router.push('/projects/21/twin'); await router.isReady()
  const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); await settle(); return w
}

test('手机：「请在电脑上编辑」+ 草稿只读预览，编辑器那个包没加载；同一个账号在电脑宽度才加载', async () => {
  me.value = fixtureMe('platform_admin')
  Object.assign(api, { project: async () => ({ id: 21, name: '一号空压站', tenant: { name: '华东精密' } }), twin: async () => ({ can_edit: true, draft: { changes: 1 } }),
    twinPreview: vi.fn(async () => ({ layout: mockTwinLayout() })), twinLive: async () => null })
  const w = await open(true)
  expect($('twin-notice').textContent).toContain('请在电脑上编辑'); expect($('twin-notice').textContent).not.toContain('发布和回滚'); expect($('twin-copy-link')).not.toBeNull()
  expect($('twin-back-tab').getAttribute('href')).toBe('/projects/21?tab=twin')
  expect($('twin-phone-preview').textContent).toContain('草稿 · 只读预览'); expect(api.twinPreview).toHaveBeenCalledWith(21, { source: 'draft' })
  expect($('twin-editor')).toBeNull(); expect(loaded.n).toBe(0)
  w.unmount(); document.body.innerHTML = ''
  await open(false)
  expect($('twin-editor')).not.toBeNull(); expect(loaded.n).toBe(1)
})

test('手机：预览读失败写原因、给重试，不一直转骨架；重试成功出图', async () => {
  me.value = fixtureMe('platform_admin')
  Object.assign(api, { project: async () => ({ id: 21, name: '一号空压站' }), twin: vi.fn().mockRejectedValueOnce(Object.assign(new Error('网络断了'), { status: 0 })).mockResolvedValue({ can_edit: true, draft: null }),
    twinPreview: vi.fn(async () => ({ layout: mockTwinLayout() })), twinLive: async () => null })
  const w = await open(true)
  expect($('twin-phone-error').textContent).toContain('没读到图：网络断了'); expect($('twin-phone-preview').querySelector('.tw2d-wrap, .animate-pulse')).toBeNull()
  $('twin-phone-retry').click(); await settle()
  expect($('twin-phone-error')).toBeNull(); expect(api.twinPreview).toHaveBeenCalledWith(21, { source: 'current' }); expect($('twin-phone-preview').querySelector('.tw2d-wrap')).not.toBeNull()
  w.unmount(); document.body.innerHTML = ''
})

test('提示条真的显示出来（这条路由不在 AdminLayout 里，门口自己挂了 Toaster；这里不 mock vue-sonner）', async () => {
  me.value = fixtureMe('platform_admin')
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: vi.fn(async () => {}) } })
  const w = await open(true)
  $('twin-copy-link').click(); await settle(); await new Promise((r) => setTimeout(r, 50)); await settle()
  expect(document.body.textContent).toContain('链接已复制，到电脑上打开')
  w.unmount(); document.body.innerHTML = ''
})

test('横过来的大屏手机（触屏、短边 < 760，宽度过 768）也按手机：不进编辑器、不加载编辑器代码（Opus #192 第 1 轮）', async () => {
  me.value = fixtureMe('platform_admin')
  Object.assign(api, { project: async () => ({ id: 21, name: '一号空压站' }), twin: async () => ({ can_edit: true, draft: null }),
    twinPreview: vi.fn(async () => ({ layout: mockTwinLayout() })), twinLive: async () => null })
  const sw = Object.getOwnPropertyDescriptor(window.screen, 'width'), sh = Object.getOwnPropertyDescriptor(window.screen, 'height')
  Object.defineProperty(window.screen, 'width', { configurable: true, get: () => 932 }); Object.defineProperty(window.screen, 'height', { configurable: true, get: () => 430 })
  const n0 = loaded.n, mm = window.matchMedia
  try {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/projects/:id(\\d+)/twin', component: () => import('../src/admin/views/TwinEditorGate.vue') }, { path: '/:p(.*)*', component: { render: () => null } }] })
    window.matchMedia = (q) => ({ matches: /pointer: coarse/.test(q), media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} })   // 宽度不算窄，只有触屏
    router.push('/projects/21/twin'); await router.isReady()
    const w = mount({ render: () => h(RouterView) }, { global: { plugins: [router] }, attachTo: document.body }); await settle()
    expect($('twin-notice').textContent).toContain('请在电脑上编辑'); expect($('twin-phone-preview')).not.toBeNull()
    expect($('twin-editor')).toBeNull(); expect(loaded.n).toBe(n0)
    w.unmount(); document.body.innerHTML = ''
  } finally {
    for (const [k, d] of [['width', sw], ['height', sh]]) d ? Object.defineProperty(window.screen, k, d) : delete window.screen[k]
    window.matchMedia = mm
  }
})
