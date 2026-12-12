// 管理平台 3D 预览的加载态（Fable 12-12）：three 分包还在下载时，区域保持原高度、转圈 +「正在加载 3D…」；
// 4 秒还没好加「网络有点慢」和「回到 2D」；15 秒算没加载出来（emit fallback）。分包换成永远不返回的桩。
import { test, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'

vi.mock('../src/components/twin/Twin3D.vue', () => new Promise(() => {}))
vi.mock('../src/admin/twin3d.js', () => ({ twin3dOk: () => true, env3d: () => ({ phone: false, webgl2: true, dpr: 1 }) }))
import TwinView3D from '../src/admin/components/TwinView3D.vue'
import { mockTwinLayout } from '../src/api/mock.js'

const settle = async () => { for (let i = 0; i < 5; i++) { await flushPromises(); await nextTick() } }
let w
beforeEach(() => { vi.useFakeTimers() })
afterEach(() => { w?.unmount(); vi.useRealTimers() })

test('加载中：转圈和文字；4 秒后「网络有点慢」+「回到 2D」（emit back）；15 秒算失败（emit fallback）', async () => {
  w = mount(TwinView3D, { props: { layout: mockTwinLayout(), live: null } }); await settle()
  expect(w.find('[data-testid=twin-3d-loading]').text()).toContain('正在加载 3D')
  expect(w.find('[data-testid=twin-3d-back]').exists()).toBe(false)
  vi.advanceTimersByTime(4000); await settle()
  expect(w.find('[data-testid=twin-3d-loading]').text()).toContain('网络有点慢')
  await w.find('[data-testid=twin-3d-back]').trigger('click'); expect(w.emitted('back')).toHaveLength(1)
  expect(w.emitted('fallback')).toBeUndefined()
  vi.advanceTimersByTime(11000); await settle()
  expect(w.emitted('fallback')[0][0]).toContain('没加载出来')
})

test('卸载后计时不再抛事件（切回 2D 之后不会冒出「没加载出来」）', async () => {
  w = mount(TwinView3D, { props: { layout: mockTwinLayout(), live: null } }); await settle()
  const em = w.emitted(); w.unmount(); w = null
  vi.advanceTimersByTime(20000); await settle()
  expect(em.fallback).toBeUndefined()
})
