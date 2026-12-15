// 看板画面基准（F4c，#238 的放行条件）：改储气罐压力带的判断以后，现有站的 2D（横、竖）和 3D 场景和改之前逐字节一样；
// 以前画得出来的不变，以前画不出来的（压力带缺数、不是数，整张画布空白）现在画得出来。
// 基准 fixtures/twin-board-golden.json 由改之前的画图组件生成（每项是内容的 sha256）。以后有意改画面时：UPDATE_TWIN_BOARD=1 npx vitest run tests/twin-board-golden.vitest.js
import { test, expect, vi } from 'vitest'
import { createHash } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { mount } from '@vue/test-utils'
vi.mock('@/api/client.js', async (o) => ({ ...(await o()), getSeries: async () => ({ series: [] }), getHistory: async () => ({ points: [] }) }))
HTMLCanvasElement.prototype.getContext = function () { return new Proxy({}, { get: (t, k) => (k in t ? t[k] : () => ({ addColorStop() {}, width: 0 })), set: (t, k, v) => ((t[k] = v), true) }) }
vi.mock('three', async (orig) => { const T = await orig()
  class WebGLRenderer { constructor() { this.domElement = document.createElement('canvas'); this.shadowMap = {}; this.info = { render: {} }; this.pr = 1 } setPixelRatio(p) { this.pr = p } getPixelRatio() { return this.pr } setSize() {} render() {} dispose() {} forceContextLoss() {} }
  return { ...T, WebGLRenderer } })
const P2 = (await import('@/components/twin/TwinProcess2D.vue')).default, T3 = (await import('@/components/twin/Twin3D.vue')).default
const read = (p) => JSON.parse(readFileSync(p, 'utf8')), prep = (L) => ({ ...L, devices: L.devices.map((d) => ({ ...d, name: d.name || d.id, has_points: d.has_points ?? !!Object.keys(d.points || {}).length })) })
const S = { d1: prep(read('../config/twin/st-demo-01.json')), d2: prep(read('../config/twin/st-demo-02.json')), d3: prep(read('../config/twin/st-demo-03.json')), b: prep(read('../tests/fixtures/twin_demo_site.json')),
  air: read('../docs/platform-plan/组态孪生图-3D效果图/src/data/auto-air.json').layout, ch: read('tests/fixtures/twin-chiller-01.json').layout, lab: read('tests/fixtures/twin-lab-01.json').layout }
const F = { low_mpa: 0.5, load_mpa: 0.6, unload_mpa: 0.7, high_mpa: 0.8 }, K = Object.keys(F)
for (let m = 0; m < 16; m++) S[`part-${K.filter((_, i) => m >> i & 1).map((k) => k.split('_')[0]).join('+') || 'none'}`] = (() => { const L = structuredClone(S.d1), t = L.devices.find((d) => d.id === 'v1'); t.band = Object.fromEntries(K.filter((_, i) => m >> i & 1).map((k) => [k, F[k]])); return L })()
S['str'] = (() => { const L = structuredClone(S.d1); L.devices.find((d) => d.id === 'v1').band = { ...F, high_mpa: '0.8' }; return L })()
for (const [i, scale] of [5, {}, [0.4], [0.9, 0.4], ['0', 1]].entries()) S[`str-scale${i}`] = (() => { const L = structuredClone(S.d1); L.devices.find((d) => d.id === 'v1').band = { ...F, scale }; return L })()
const GOLD = 'tests/fixtures/twin-board-golden.json', BAD = (k) => k.startsWith('str') || (k.startsWith('part-') && !k.startsWith('part-low+load+unload+high'))
test('现有站和完整压力带：画面和基准一样；缺数、不是数的：照样画得出来', async () => {
  vi.spyOn(console, 'warn').mockImplementation(() => {}); const out = {}
  for (const [n, L] of Object.entries(S)) {
    const live = { devices: Object.fromEntries(L.devices.filter((d) => d.type === 'tank').map((d) => [d.id, { state: 'NORMAL', label: '压力正常', values: [{ key: 'p', label: '压力', unit: 'MPa(G)', value: 0.65, quality: 'GOOD', kind: 'measured' }] }])) }
    for (const o of ['h', 'v']) { try { const w = mount(P2, { props: { layout: L, live, orient: o }, global: { config: { warnHandler() {}, errorHandler(e) { throw e } } } }); out[`${n}:${o}`] = w.html(); w.unmount() } catch (e) { out[`${n}:${o}`] = 'ERR ' + e.message } }
    try { const w = mount(T3, { props: { layout: L, live, theme: 'warm' }, attachTo: document.body }); await new Promise((r) => setTimeout(r, 5)); const s = window.__twin3d?.S; out[`${n}:3d`] = w.emitted('error') ? 'ERR ' + (w.emitted('error')[0][0]?.message) : JSON.stringify({ v2: s.v2, dev: [...s.plant.devices].map(([k, x]) => [k, x.box.min.toArray(), x.box.max.toArray()]), tanks: s.tanks.map((t) => [t.id, t.g.sprite.position.toArray(), t.g.sprite.scale.toArray()]), cap: s.shotList?.map((x) => [x.name, x.caption()]) }); w.unmount() } catch (e) { out[`${n}:3d`] = 'ERR ' + e.message }
  }
  const ok = Object.entries(out).filter(([k]) => !BAD(k)), sum = Object.fromEntries(ok.map(([k, v]) => [k, createHash('sha256').update(v).digest('hex').slice(0, 16)]))
  expect(ok.filter(([, v]) => v.startsWith('ERR'))).toEqual([]); expect(ok.length).toBe(24)
  if (process.env.UPDATE_TWIN_BOARD) writeFileSync(GOLD, JSON.stringify(sum, null, 1) + '\n')
  expect(sum).toEqual(read(GOLD))
  for (const [k, v] of Object.entries(out)) if (BAD(k)) { expect(v, k).not.toMatch(/^ERR|undefined|NaN/); if (k.endsWith(':3d') && !k.includes('scale')) expect(JSON.parse(v).tanks, k).toEqual([]) }
}, 20000)   // 24 份画面 + 缺数的逐个挂载，机器忙时 5 秒不够
