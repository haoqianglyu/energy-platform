// 旧格式（version 1：st-demo-01、演示工厂 B 等手写文件）→ 模型库路径用的 schema 2（组态孪生图-3D方案 §2.2「所有站都走模型库一条路径」）。
// 只给 3D 用：2D 仍读原布局。类型 → 模型库模型，links → topology.pipes（端口名同 newco/twin_auto.py：储气罐多进口 in1…inN）；
// 旧格式的 pos（m）不再用，位置交给 place3d 从 2D 推，和自动图走同一条路。models3d.js 只留给登录页。
const mm = (v, f) => Math.round((Number.isFinite(v) ? v : f) * 1000)
const cab = (d) => ({ type: 'controlCabinet', params: { width: mm(d.size?.[0], 0.8), depth: mm(d.size?.[1], 0.6), height: mm(d.size?.[2], 1.9), doors: 1 } })
const MODEL = {
  compressor: (d) => ({ type: 'screwCompressor', params: { width: mm(d.size?.[0], 1.4), depth: mm(d.size?.[1], 1), height: mm(d.size?.[2], 1.5), outletDn: 50 } }),
  tank: (d) => ({ type: 'airTank', params: { diameter: mm((d.size?.[0] ?? 1) * 0.9), height: mm(d.size?.[2], 2.5) - 450, legHeight: 300, inletDn: 50, outletDn: 50 } }),
  dryer: () => ({ type: 'refrigeratedDryer', params: { width: 900, depth: 1100, height: 1150, dn: 50 } }),
  filter: () => ({ type: 'lineFilter', params: { dn: 50 } }),
  regulator: () => ({ type: 'regulatorFilter', params: {} }),
  sensor: () => ({ type: 'pressureTransmitter', params: { style: 'display' } }),
  pump: () => ({ type: 'centrifugalPump', params: {} }),
  header: () => ({ type: 'pipe', params: { path: [[-800, 0, 0], [800, 0, 0]], dn: 80, medium: 'air' } }),
  workshop: () => ({ type: 'pipe', params: { path: [[0, 0, 0], [1200, 0, 0]], dn: 80, medium: 'air', flanges: 'start' } }),
  controller: cab, panel: cab, module: cab, gateway: cab,
}
const PORT_OUT = { header: 'b', workshop: 'b', regulator: 'out' }
const PORT_IN = { header: 'a', workshop: 'a', regulator: 'in' }

export function fromLegacy(L) {
  const devices = L.devices.map((d) => ({ ...d, model3d: MODEL[d.type]?.(d) || null }))
  const type = Object.fromEntries(devices.map((d) => [d.id, d.type]))
  const ups = {}
  for (const [a, b] of L.links || []) (ups[b] ||= []).push(a)
  const pipes = (L.links || []).filter(([a, b]) => MODEL[type[a]] && MODEL[type[b]]).map(([a, b], i) => {
    const multi = type[b] === 'tank' && ups[b].length > 1
    const pa = [a, PORT_OUT[type[a]] || 'out'], pb = [b, multi ? `in${ups[b].indexOf(a) + 1}` : PORT_IN[type[b]] || 'in']
    return { id: `l${i + 1}`, a: pa, b: pb, pa, pb, medium: 'air', kind: 'pipe' }
  })
  // 展示模式巡航：旧路径的「空压机组 / 储气罐」两个分镜照旧有
  const comps = devices.filter((d) => d.type === 'compressor').map((d) => d.id)
  const tank = devices.find((d) => d.type === 'tank' && d.has_points)
  const shots = [{ id: 'home' }, comps.length && { id: 'compressors', targets: comps, caption: 'auto', dir: [-1, 0.62, 0.7] },
    tank && { id: 'tank', targets: [tank.id], caption: 'tank', dir: [0.25, 0.42, 1] }].filter(Boolean)
  return { ...L, version: 2, devices, topology: { pipes, power: [], comm: [] }, scene: { place: {}, shots } }
}
