// 旧格式的手画图转成可编辑的（编辑器设计 §4.10，F5b）：2D、3D 和转之前一样。样例由 tests/test_twin_legacy.py 生成（old = 转之前看板拿到的布局，new = 转完合并编译的）。
import { describe, test, expect } from 'vitest'
import { readFileSync } from 'node:fs'

HTMLCanvasElement.prototype.getContext = function () {
  return new Proxy({}, { get: (t, k) => (k in t ? t[k] : () => ({ addColorStop() {}, width: 0 })), set: (t, k, v) => ((t[k] = v), true) })
}
const { createLibrary } = await import('@/twin/library/models.js')
const { buildScene } = await import('@/twin/scene.js')
const { nodes2dOf } = await import('@/twin/place3d.js')
const { fromLegacy } = await import('@/twin/legacy3d.js')
const { layout2D, freeze2D } = await import('@/twin/state.js')
const { routes2D } = await import('@/twin/ports.js')
const { applyOverlay, unplacedIds, brokenPipes } = await import('@/admin/twin-editor/model.js')

const FX = JSON.parse(readFileSync('../tests/fixtures/twin_legacy_upgrade.json', 'utf8'))
const SITES = ['st-demo-01', 'st-demo-02', 'st-demo-03']
const flat = (o) => ({ ...o, nodes: [...o.nodes] })
const scene = (L0) => { const L = L0.scene ? L0 : fromLegacy(L0), P = buildScene(L, createLibrary({ theme: 'light' }), { nodes2d: nodes2dOf(L0, layout2D) }); P.root.updateMatrixWorld(true); return { L, P } }
const r = (v) => v.toArray().map((x) => +x.toFixed(4))

describe.each(SITES)('%s', (name) => {
  const { old, new: cur } = FX[name]
  test.each(['h', 'v'])('2D 自动排布（%s）：每台的位置、大小、每根线都一样', (o) => {
    const strip = (x) => JSON.parse(JSON.stringify(flat(x), (k, v) => (k === 'dev' || k === 'd' ? undefined : v)))
    expect(strip(layout2D(cur, o))).toEqual(strip(layout2D(old, o)))
  })
  test('3D：模型参数、摆位、管道、分区、分镜一样', () => {
    const A = scene(old), B = scene(cur)
    expect(B.P.issues).toEqual(A.P.issues)
    for (const d of A.L.devices) {
      const a = A.P.devices.get(d.id), b = B.P.devices.get(d.id)
      expect(!!b, d.id).toBe(!!a); if (!a) continue
      expect(b.d.model3d.type, d.id).toBe(a.d.model3d.type); expect([r(b.box.min), r(b.box.max)], d.id).toEqual([r(a.box.min), r(a.box.max)])
    }
    const pipes = (P) => P.links.flatMap((l) => l.objs.map((o) => [l.key, o.userData.lib.params.path, o.userData.lib.params.dn])), b = pipes(B.P)
    for (const [i, [key, path, dn]] of pipes(A.P).entries()) {
      if (key !== 'f2>v2') { expect(b[i]).toEqual([key, path, dn]); continue }
      // 唯一的差别：只进一根管的罐，转完接 in1，进口低一点（同自动图）；平面位置不变
      expect([b[i][0], b[i][2], b[i][1].length]).toEqual([key, dn, path.length])
      path.forEach((q, k) => { expect([b[i][1][k][0], b[i][1][k][2]]).toEqual([q[0], q[2]]); expect(q[1] - b[i][1][k][1]).toBeGreaterThanOrEqual(0); expect(q[1] - b[i][1][k][1]).toBeLessThan(400) })
    }
    expect(B.L.scene.zones).toEqual(A.L.scene.zones); expect(B.L.scene.shots).toEqual(A.L.scene.shots)
  })
})

// 转完接着改（§4.10 验收）：第一次拖动会把自动排布的样子写成坐标（freeze2D），之后隐藏、新录设备，别的都不动
describe.each(SITES)('%s 转完接着编辑', (name) => {
  const { base: auto, ov, old } = FX[name], on = (o) => applyOverlay(auto, o), at = (L) => new Map([...layout2D(L, 'h').nodes].map(([id, n]) => [id, [n.x, n.y]]))
  const nodes = freeze2D(on(ov)), kept = { ...ov, views: { '2d': { nodes } } }, ids = old.devices.map((d) => d.id), extra = (o) => { const { assets, ...x } = o; return x }
  test('写成坐标的就是原来自动排布的位置，没有未摆放', () => {
    expect(on(ov).devices.map((d) => d.id)).toEqual(ids); expect(nodes).toEqual(freeze2D(old))
    expect(on(kept).view2d.nodes).toEqual(nodes); expect(unplacedIds(on(kept), kept, { auto })).toEqual([]); expect(brokenPipes(kept, on(kept), auto)).toEqual([])
  })
  test('拖一台：只有它的坐标变', () => {
    for (const id of Object.keys(nodes)) expect(on({ ...ov, views: { '2d': { nodes: { ...nodes, [id]: [nodes[id][0] + 30, nodes[id][1] + 20] } } } }).view2d.nodes, id).toEqual({ ...nodes, [id]: [nodes[id][0] + 30, nodes[id][1] + 20] })
  })
  test.each(ids)('隐藏 %s：只少它，别的坐标不动，没有断头管道', (gone) => {
    const o = { ...kept, assets: { hide: ['zz-new', gone] } }, L = on(o), { [gone]: _, ...rest } = nodes
    expect(L.devices.map((d) => d.id)).toEqual(ids.filter((x) => x !== gone)); expect(L.view2d.nodes).toEqual(rest)
    expect(unplacedIds(L, o, { auto })).toEqual([]); expect(brokenPipes(o, L, auto)).toEqual([]); expect(L.links.flat()).not.toContain(gone)
    expect(() => routes2D(L)).not.toThrow()
  })
  test('后录一台：只多它一个未摆放，别的坐标不动；还没摆过的图照自动排布，它直接进图（同自动图的站）', () => {
    const o = extra(kept), L = on(o), { 'zz-new': fresh, ...rest } = L.view2d.nodes
    expect(rest).toEqual(nodes); expect(unplacedIds(L, o, { auto })).toEqual(['zz-new']); expect(fresh[1]).toBeGreaterThan(Math.max(...Object.values(nodes).map((p) => p[1])))
    const a = at(on(ov)), b = at(on(extra(ov))); expect([...b.keys()].filter((k) => !a.has(k))).toEqual(['zz-new']); expect(on(extra(ov)).view2d?.nodes).toBeUndefined()
  })
})
