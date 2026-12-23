// 编辑器 E0（#148 第 1 轮 Opus 建议 1）：看板卡片（ProcessCard）和展示模式（Display）给图例的 water 接的是 waterLegend——
// 固化过的空压站（有 view2d、没有冷站类型）仍按空压站出 3D 图例（有「卸载」灯带）；冷站是水系统。改回 `!!layout?.view2d` 这里会失败
import { test, expect, vi, afterEach } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { mount, flushPromises } from '@vue/test-utils'
import { ref } from 'vue'
import { freeze2D } from '@/twin/state.js'

const TW = vi.hoisted(() => ({ layout: null, live: null }))
vi.mock('@/twin/useTwin.js', () => ({ webglAvailable: () => true, useTwin: () => ({ layout: TW.layout, live: TW.live, held: TW.live, outage: ref(null), error: ref(null), stale: ref(false), age: ref(0), retry: () => {} }) }))
vi.mock('@/api/client.js', async (orig) => ({ ...(await orig()), getSeries: async () => ({ series: [] }), getHistory: async () => ({ points: [] }) }))
vi.mock('vue-router', async (orig) => ({ ...(await orig()), useRoute: () => ({ query: {} }), useRouter: () => ({ replace: () => {} }) }))
import ProcessCard from '@/components/twin/ProcessCard.vue'
import Display from '@/views/Display.vue'
import TwinLegend from '@/components/twin/TwinLegend.vue'

const read = (p) => JSON.parse(readFileSync(resolve(process.cwd(), p), 'utf8'))
const demo = read('../config/twin/st-demo-01.json')
const air = { ...demo, devices: demo.devices.map((d) => ({ ...d, has_points: !!Object.keys(d.points || {}).length })) }
const frozen = { ...air, view2d: { nodes: freeze2D(air) } }
const chiller = read('tests/fixtures/twin-chiller-01.json').layout

let w
afterEach(() => { w?.unmount(); w = null })
const legendOf = async (Comp, layout, stubs = {}) => {
  TW.layout = ref(layout); TW.live = ref({ status: 'active', devices: {} })
  window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })
  Object.assign(window, { innerWidth: 1280, innerHeight: 800 })
  w = mount(Comp, { global: { stubs: { Twin3D: true, RouterLink: true, SiteSelector: true, ...stubs } } })
  for (let i = 0; i < 4; i++) { await flushPromises(); await new Promise((r) => setTimeout(r, 0)) }
  return w.findComponent(TwinLegend)
}

test.each([['ProcessCard', ProcessCard], ['Display', Display]])('%s：固化过的空压站图例不当水系统，冷站当水系统', async (_, Comp) => {
  for (const [lay, water] of [[frozen, false], [air, false], [chiller, true]]) {
    const lg = await legendOf(Comp, lay)
    expect(lg.exists()).toBe(true)
    expect(lg.props('water'), lay === frozen ? 'frozen' : lay === air ? 'air' : 'chiller').toBe(water)
    w.unmount(); w = null
  }
  // 3D 图例：固化过的空压站仍有「卸载」灯带
  w = mount(TwinLegend, { props: { layout: frozen, is3d: true, water: false } })
  expect(w.find('[data-testid=twl-unload]').exists()).toBe(true)
})
