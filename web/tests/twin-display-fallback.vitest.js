// 组态孪生图 PR-10b（#143 第 2 轮 Codex 必须修）：展示模式 3D 分包加载失败（动态 import 拒绝）→ 退回全屏 2D 工艺图并提示，不留空白舞台
import { test, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { ref, shallowRef } from 'vue'

vi.mock('@/components/twin/Twin3D.vue', () => { throw new TypeError('Failed to fetch dynamically imported module: /assets/Twin3D-xxxx.js') })
const LAY = { version: 1, station_id: 42, station_code: 'st-x', station_name: '某站', devices: [{ id: 'c1', type: 'compressor', name: '1# 机', points: {}, has_points: false }], links: [] }
vi.mock('@/twin/useTwin.js', () => ({ webglAvailable: () => true, useTwin: () => ({ layout: shallowRef(LAY), live: shallowRef({ status: 'active', devices: {} }), held: shallowRef({ status: 'active', devices: {} }), outage: ref(null), error: ref(null), stale: ref(false), age: ref(0), retry: () => {} }) }))
vi.mock('vue-router', async (orig) => ({ ...(await orig()), useRoute: () => ({ query: {} }), useRouter: () => ({ replace: () => {} }) }))
import Display from '@/views/Display.vue'

test('展示模式：Twin3D 分包加载失败 → 2D 工艺图和「3D 不可用」提示都出现', async () => {
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })
  Object.assign(window, { innerWidth: 1280, innerHeight: 800 })
  const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
  const w = mount(Display, { global: { stubs: { TwinProcess2D: { template: '<div data-testid="p2d" />' }, RouterLink: true, SiteSelector: true } } })
  for (let i = 0; i < 6; i++) { await flushPromises(); await new Promise((r) => setTimeout(r, 0)) }
  expect(w.find('[data-testid=p2d]').exists()).toBe(true)
  expect(w.find('[data-testid=dsp-3d-failed]').exists()).toBe(true)
  expect(warn).toHaveBeenCalled()
  warn.mockRestore()
  w.unmount()
})
