// 储气罐侧栏：压力带缺数时不写 undefined、曲线照常画（#238 Opus 建议 2）。四个数都在时和原来一样。
import { test, expect, vi, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
const set = vi.hoisted(() => vi.fn())
vi.mock('echarts/core', async (o) => ({ ...(await o()), init: () => ({ setOption: set, resize() {}, dispose() {}, on() {} }) }))
const T0 = Date.now()
vi.mock('@/api/client.js', async (o) => ({ ...(await o()), getSeries: async () => ({ interval_s: 2, data: [0, 1, 2, 3].map((i) => [T0 - 8000 + i * 2000, 0.6 + i / 100, 'GOOD']) }) }))
import Sidebar from '@/components/twin/TwinSidebar.vue'
let w; afterEach(() => { w?.unmount(); set.mockClear(); vi.unstubAllGlobals() })
const FULL = { low_mpa: 0.5, load_mpa: 0.6, unload_mpa: 0.7, high_mpa: 0.8 }
async function show(band) {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  w = mount(Sidebar, { attachTo: document.body, props: { stationId: 1, dev: { id: 'v1', name: '罐', type: 'tank', has_points: true, points: { p: { point: 'a:p' } }, band }, d: { state: 'NORMAL', label: '压力正常', values: [{ key: 'p', label: '压力', unit: 'MPa(G)', value: 0.62, quality: 'GOOD', kind: 'measured', point: 'a:p' }] } }, global: { stubs: { RangePicker: true, CopyCode: true } } })
  for (let i = 0; i < 5; i++) await flushPromises()
  const s = set.mock.calls.at(-1)[0].series; return { text: w.text(), areas: JSON.stringify([s].flat().map((x) => x.markArea?.data || [])), lines: JSON.stringify([s].flat().map((x) => x.markLine?.data || [])) }
}
test('缺数：不列压力带、曲线没有空的区间', async () => {
  const x = await show({ load_mpa: 0.6, low_mpa: 0.5 }); expect(x.text).not.toContain('undefined'); expect(x.text).not.toContain('压力带'); expect(x.areas).not.toContain('{}'); expect(x.areas).not.toContain('0.6'); expect(x.lines).not.toContain('加载')
})
test('四个数都在：照旧', async () => {
  const x = await show(FULL); expect(x.text).toContain('0.6 / 0.7 MPa'); expect(x.text).toContain('0.5 / 0.8 MPa'); expect(x.areas).toContain('"yAxis":0.6'); expect(x.lines).toContain('末端最低 0.5')
})
