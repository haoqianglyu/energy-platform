// 管理平台 3D 预览：分包第一次没加载出来（断网 / 发版后旧分包没了）→ emit fallback；网恢复后再进 3D（「再试一次」会重新挂一个 TwinView3D）重新取分包、正常显示。
// 每个 TwinView3D 实例各建一个异步组件，失败那次不会被复用（Codex #192 第 1 轮）
import { test, expect, vi, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { h, nextTick, defineComponent } from 'vue'

const net = vi.hoisted(() => ({ down: true, tries: 0 }))
vi.mock('../src/components/twin/Twin3D.vue', () => {
  net.tries++
  if (net.down) throw new Error('Failed to fetch dynamically imported module')
  return { __esModule: true, default: defineComponent({ props: ['layout'], setup: () => () => h('div', { 'data-testid': 'twin3d-stub' }) }) }
})
vi.mock('../src/admin/twin3d.js', () => ({ twin3dOk: () => true, env3d: () => ({ phone: false, webgl2: true, dpr: 1 }) }))
import TwinView3D from '../src/admin/components/TwinView3D.vue'
import { mockTwinLayout } from '../src/api/mock.js'

const settle = async () => { for (let i = 0; i < 8; i++) { await flushPromises(); await nextTick() } }
const ws = []
afterEach(() => { ws.forEach((w) => w.unmount()); ws.length = 0 })

test('分包加载失败 → fallback「没加载出来」；恢复后新实例重新取分包并显示 3D', async () => {
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  const a = mount(TwinView3D, { props: { layout: mockTwinLayout(), live: null } }); ws.push(a); await settle()
  expect(a.emitted('fallback')?.[0]?.[0]).toBe('3D 没加载出来，已切回 2D')
  expect(a.find('[data-testid=twin3d-stub]').exists()).toBe(false)
  const t0 = net.tries
  net.down = false
  const b = mount(TwinView3D, { props: { layout: mockTwinLayout(), live: null } }); ws.push(b); await settle()
  expect(net.tries).toBeGreaterThan(t0)                              // 重新取了分包
  expect(b.find('[data-testid=twin3d-stub]').exists()).toBe(true)
  expect(b.find('[data-testid=twin-3d-loading]').exists()).toBe(false)
  expect(b.emitted('fallback')).toBeUndefined()
})
