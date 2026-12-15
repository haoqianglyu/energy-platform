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
const { layout2D } = await import('@/twin/state.js')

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
