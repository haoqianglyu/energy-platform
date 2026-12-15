// 没转换过（改动层没有 base）的图，画面不变（#240、#244 的放行条件）：前后端共用样例里没有 base 的全部布局（F6 的旋转样例除外），含管道归人管的，
// 看板 2D 组件（横、竖）画出来的和 F5a 之前（f2b490c9）逐字节一样。
// 样例的 expect 不含「归人管」的标记，这里补上；没有坐标的另出一份固化的（freeze2D），管道才按接口走线。
// 基准 fixtures/twin-manual-golden.json 由那时的画图组件生成（每项是内容的 sha256）。有意改画面时：UPDATE_TWIN_MANUAL=1 npx vitest run tests/twin-manual-golden.vitest.js
import { test, expect, vi } from 'vitest'
import { createHash } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { mount } from '@vue/test-utils'
vi.mock('@/api/client.js', async (o) => ({ ...(await o()), getSeries: async () => ({ series: [] }), getHistory: async () => ({ points: [] }) }))
const P2 = (await import('@/components/twin/TwinProcess2D.vue')).default
const { freeze2D } = await import('@/twin/state.js')
const GOLD = 'tests/fixtures/twin-manual-golden.json', read = (p) => JSON.parse(readFileSync(p, 'utf8'))
const cases = read('../tests/fixtures/twin_editor_cases.json').cases.filter((c) => !c.overlay?.base && !c.name.startsWith('F6 '))
test('没转换过的图（含管道归人管的）：2D 横、竖和 F5a 之前一样', () => {
  const now = {}, manual = cases.filter((c) => c.overlay?.topology?.pipes_mode === 'manual')
  for (const c of cases) {
    const man = c.overlay?.topology?.pipes_mode === 'manual', L = { ...c.expect, devices: c.expect.devices.map((d) => ({ points: {}, ...d, name: d.name || d.id })), ...(man && { topology: { ...c.expect.topology, pipes_mode: 'manual' } }) }
    const all = Object.keys(L.view2d?.nodes || {}).length ? [['', L]] : [['', L], [' · 固化', { ...L, view2d: { ...L.view2d, nodes: freeze2D(L) } }]]
    for (const [tag, layout] of all) for (const orient of ['h', 'v']) {
      const w = mount(P2, { props: { layout, live: { devices: {} }, orient }, global: { config: { errorHandler(e) { throw e } } } }), html = w.html(), k = `${c.name}${tag} · ${orient}`
      expect(html, k).not.toMatch(/undefined|NaN/); if (man && layout.view2d?.nodes && orient === 'h') expect(w.findAll('path.tsc-pipe').length, k).toBeGreaterThan(0)
      now[k] = createHash('sha256').update(html).digest('hex').slice(0, 16); w.unmount()
    }
  }
  if (process.env.UPDATE_TWIN_MANUAL) writeFileSync(GOLD, JSON.stringify(now, null, 1) + '\n')
  expect(manual.length).toBeGreaterThanOrEqual(7); expect(now).toEqual(read(GOLD))
})
