// 组态孪生图 PR-9a：看板「编辑孪生图 ↗」只给能编辑这个站的人（后端 layout.can_edit），指向管理平台「项目详情 → 孪生图」页签
// （adminUrl：本地开发 /admin.html#/…，线上 /go/admin/…，由 Caddy 跳到管理子域）。总览卡片和展示模式的角落菜单各一处。
import { test, expect, afterEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { ref } from 'vue'

const TW = vi.hoisted(() => ({ layout: null }))
vi.mock('@/twin/useTwin.js', () => ({ webglAvailable: () => false, useTwin: () => ({ layout: TW.layout, live: ref(null), held: ref(null), outage: ref(null), error: ref(null), stale: ref(false), age: ref(0), retry: () => {} }) }))
vi.mock('vue-router', async (orig) => ({ ...(await orig()), useRoute: () => ({ query: {} }), useRouter: () => ({ replace: () => {} }) }))
import ProcessCard from '@/components/twin/ProcessCard.vue'
import Display from '@/views/Display.vue'
import { adminUrl } from '@/admin/links.js'

const LAY = (canEdit) => ({ version: 1, station_id: 42, station_code: 'st-x', station_name: '某站', layout_warning: canEdit ? '手写布局有 1 项…' : null,
  can_edit: canEdit, devices: [{ id: 'c1', type: 'compressor', name: '1# 机', points: {}, has_points: false }], links: [] })
let w
afterEach(() => { w?.unmount(); w = null })
const MM = () => { window.matchMedia = (q) => ({ matches: true, media: q, addEventListener() {}, removeEventListener() {} }) }

for (const [name, Comp] of [['总览卡片', ProcessCard], ['展示模式菜单', Display]]) {
  test(`${name}：can_edit 为真才有「编辑孪生图」链接，指向管理平台本站的孪生图页签`, async () => {
    MM()
    for (const canEdit of [true, false, undefined]) {
      TW.layout = ref(LAY(canEdit))
      w = mount(Comp, { global: { stubs: { Twin3D: true, RouterLink: true, SiteSelector: true } } })
      await flushPromises()
      const a = w.find('[data-testid="twin-edit-link"]')
      expect(a.exists()).toBe(canEdit === true)
      if (canEdit) {
        expect(a.attributes('href')).toBe(adminUrl('/projects/42?tab=twin'))
        expect(a.attributes('href')).toMatch(/\/projects\/42\?tab=twin$/)
        expect(a.attributes('target')).toBe('_blank')
      }
      w.unmount(); w = null
    }
  })
}
