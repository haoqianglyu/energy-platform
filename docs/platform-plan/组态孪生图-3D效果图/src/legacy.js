// 旧格式（version 1，st-demo-01 等）→ schema 2 的最小转换（方案 §2.2「所有站都走模型库一条路径」的原型）。
// 类型 → 模型库模型；links → topology.pipes（端口名和 newco/twin_auto.py 生成的一致：储气罐多进口 in1…inN）。
// 旧格式的 pos（m）不再用：位置交给 derivePlace 从 2D 推，和自动图走同一条路。
const mm = (v) => Math.round(v * 1000)
const MODEL = {
  compressor: (d) => ({ type: 'screwCompressor', params: { width: mm(d.size[0]), depth: mm(d.size[1]), height: mm(d.size[2]), outletDn: 50 } }),
  tank: (d) => ({ type: 'airTank', params: { diameter: mm(d.size[0] * 0.9), height: mm(d.size[2]) - 450, legHeight: 300, inletDn: 50, outletDn: 50 } }),
  dryer: () => ({ type: 'refrigeratedDryer', params: { width: 900, depth: 1100, height: 1150, dn: 50 } }),
  filter: () => ({ type: 'lineFilter', params: { dn: 50, bowlLength: 420 } }),
  header: () => ({ type: 'pipe', params: { path: [[-800, 0, 0], [800, 0, 0]], dn: 80, medium: 'air' } }),
  workshop: () => ({ type: 'pipe', params: { path: [[0, 0, 0], [1200, 0, 0]], dn: 80, medium: 'air', flanges: 'start' } }),
  controller: (d) => ({ type: 'controlCabinet', params: { width: mm(d.size[0]), depth: mm(d.size[1]), height: mm(d.size[2]) } }),
}
const OUT = { header: 'b', workshop: 'b' }
const IN = { header: 'a', workshop: 'a' }

export function fromLegacy(L) {
  const devices = L.devices.map((d) => ({ ...d, model3d: MODEL[d.type]?.(d) || null }))
  const type = Object.fromEntries(devices.map((d) => [d.id, d.type]))
  const ups = {}
  for (const [a, b] of L.links) (ups[b] ||= []).push(a)
  const pipes = L.links.map(([a, b], i) => {
    const multi = type[b] === 'tank' && ups[b].length > 1
    const pa = [a, OUT[type[a]] || 'out'], pb = [b, multi ? `in${ups[b].indexOf(a) + 1}` : IN[type[b]] || 'in']
    return { id: `p${i + 1}`, a: pa, b: pb, pa, pb, medium: 'air', kind: 'pipe' }
  })
  return { ...L, version: 2, schema: 'newco.twin.site/2', devices, topology: { pipes, power: [], comm: [] }, scene: { place: {} }, _legacy: true }
}
