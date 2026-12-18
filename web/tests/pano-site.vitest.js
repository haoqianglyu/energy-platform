// 能源全景 3/5：厂区建得出来、主要设施都挂进场景；10 条采光带逐条建了；屋面按车间分区（id 和布局里的车间一一对应，舞台揭顶时按 id 取）；释放干净、能再建。
import { test, expect, vi } from 'vitest'
import { installCanvas } from './pano-canvas.js'

installCanvas()
const THREE = await import('three')
const { buildSite } = await import('../src/pano/site.js')
const { lampPoints, parkingRows } = await import('../src/pano/ground.js')
const { BUILDINGS, YARD } = await import('../src/pano/layout/yanmar.js')
const main = BUILDINGS.find((b) => b.kind === 'plant')

test('屋面分区 = 布局里的车间，每区有自己的材质副本（揭顶单独淡出），10 条采光带都在', () => {
  const s = buildSite({ hi: false })
  expect([...s.mainRoof.zones.keys()]).toEqual(main.zones.map((z) => z.id))
  const seen = new Set()
  for (const g of s.mainRoof.zones.values()) {
    expect(g.userData.mats.length).toBeGreaterThan(0)
    for (const m of g.userData.mats) { expect(seen.has(m), '两个区共用了一份材质').toBe(false); seen.add(m) }
  }
  // 采光带：逐条核对——本区采光带网格里有这一条两侧边（x ± 宽/2）的顶点
  const sk = main.skylights, xs = []
  for (const g of s.mainRoof.zones.values()) g.traverse((o) => { if (o.isMesh && o.material === g.userData.mats[2]) { const p = o.geometry.attributes.position; for (let i = 0; i < p.count; i++) xs.push(p.getX(i)) } })
  for (let i = 0; i < sk.count; i++) {
    const x = sk.first + i * sk.step
    for (const e of [x - sk.width / 2, x + sk.width / 2]) expect(xs.some((v) => Math.abs(v - e) < 0.01), `第 ${i + 1} 条采光带（x=${x}）没建`).toBe(true)
  }
  expect(s.mainRoof.group.children.length).toBe(main.zones.length)
  s.dispose()
})

test('厂区设施都挂进了场景：建筑、屋面、标识、堆场、邻厂、高架、城区、路灯（每盏一根杆）、光晕、停车场的车', () => {
  const s = buildSite({ hi: false })
  for (const n of ['ground', 'buildings', 'mainRoof', 'yard', 'neighbors', 'elevated', 'city', 'halos']) expect(s.root.getObjectByName(n), n).toBeTruthy()
  expect(s.root.getObjectByName('lamp-poles').count).toBe(lampPoints().length)
  const slots = parkingRows().reduce((a, r) => a + r.n, 0)
  expect(s.root.getObjectByName('cars').count).toBeGreaterThan(slots * 0.5)
  s.dispose()
})

test('成品场：每种车都有一排，实例总数 = 布局里的车位数减去随机空位（空位不超过 15%）', () => {
  const s = buildSite({ hi: false })
  const want = {}; for (const r of YARD.rows) want[r.kind] = (want[r.kind] || 0) + r.n
  for (const [kind, n] of Object.entries(want)) {
    const g = s.root.getObjectByName('yard-' + kind)
    expect(g, kind).toBeTruthy()
    const c = g.children[0].count
    expect(c).toBeLessThanOrEqual(n); expect(c).toBeGreaterThan(n * 0.85)
  }
  s.dispose()
})

test('dispose：几何体、材质（含各区副本）都放掉；放完能再建一次', () => {
  const s = buildSite({ hi: false })
  const zoneMat = [...s.mainRoof.zones.values()][0].userData.mats[0]
  const spy = vi.spyOn(zoneMat, 'dispose')
  let geo = null; s.root.traverse((o) => { if (!geo && o.isMesh) geo = o.geometry })
  const gspy = vi.spyOn(geo, 'dispose')
  s.dispose()
  expect(spy).toHaveBeenCalled(); expect(gspy).toHaveBeenCalled()
  const again = buildSite({ hi: false })
  expect(again.mainRoof.zones.size).toBe(main.zones.length)
  again.dispose()
})
