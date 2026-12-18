// 把布局数据（layout/shops-demo.js）展开成一件件设备、人、叉车的位置。纯计算，不碰 three：网页摆放、Blender 烘焙光（scripts/pano/light.py）、测试用的是同一份。
import { BUILDINGS } from '../layout/yanmar.js'

const P = BUILDINGS.find((b) => b.kind === 'plant')
export const BAY = (P.rect[3] - P.rect[2]) / P.bays
/** 第 b 个柱距中心的 z（可以是小数） */
export const bayZ = (b) => P.rect[2] + (b + 0.5) * BAY
/** 设备占地（宽 × 深，米，按模型量的）和高：测试查不重叠，GLB 没到时先摆同样大小的方盒 */
export const SIZE = {
  posi: [5.6, 0.9, 1.3], wps: [2.1, 0.9, 1.5], panel: [0.45, 0.35, 1.1], robot0: [0.9, 0.9, 0.95], bench: [2.4, 1.2, 0.9], curtain: [3, 0.6, 2], fence: [2, 0.06, 2.1], stillage: [1.5, 1.1, 1],
  frames: [3.4, 1.2, 1.25], rack: [2.75, 1.1, 3.3], cart: [1.2, 0.7, 1.2], vmc: [4.7, 2.6, 2.7], turn: [4.3, 1.8, 2.2], cmm: [2.8, 2.6, 2.75], column: [0.7, 0.75, 9.6], hydrant: [0.75, 0.25, 1.85],
}
const H = Math.PI / 2
// 模块：自己的坐标里 x 沿通道、+z 朝通道。w × d = 整块占地；items = [设备, x, z, 转角, y]；people = [x, z, 朝向, 动作]
export const MODULES = {
  robotCell: {
    w: 8.4, d: 7.6, hatch: [-3.9, 2.6, 3.3, 3.8],
    items: [['posi', 0, 0.9], ['fixture', 0, 0.9, 0, 1], ['robot', -1.1, -0.95], ['robot', 1.1, -0.95], ['wps', -2.5, -3], ['wps', 2.5, -3], ['panel', 3.3, 2.9],
      ...[-3, -1, 1, 3].map((x) => ['fence', x, -3.75]), ...[-1, 1].flatMap((s) => [-2.7, -0.7, 1.3].map((z) => ['fence', s * 4.1, z, H]))],
    people: [[3.3, 3.6, H, 'tablet']],
  },
  handCell: {
    w: 8.4, d: 7.6,
    items: [['bench', -2.4, -0.9], ['bench', 1.9, -0.9], ['curtain', -2, -3.5], ['curtain', 2, -3.5], ...[-4.1, -0.1, 4.1].map((x) => ['curtain', x, -1.5, H]), ['stillage', -3.2, 2.7], ['cart', 3.2, 2.9]],
    people: [[-2.5, 0.1, H, 'work'], [1.7, 0.1, H, 'work']],
  },
}
const put = ([x, z, r = 0], lx, lz, lr = 0) => ({ x: x + lx * Math.cos(r) + lz * Math.sin(r), z: z - lx * Math.sin(r) + lz * Math.cos(r), r: r + lr })

/** 一个工段 → { rect, items: { 设备: [{ x, y, z, r }] }, blocks: [{ x, z, w, d, r, hatch }], people: [{ x, z, r, pose }] } */
export function expand(sec, halls = P.halls) {
  const zn = P.zones.find((z) => z.id === sec.shop), z0 = P.rect[2] + sec.bays[0] * BAY, z1 = P.rect[2] + (sec.bays[1] + 1) * BAY
  const out = { id: sec.id, rect: [zn.x[0], zn.x[1], z0, z1], items: {}, blocks: [], people: [] }, add = (k, p) => (out.items[k] ||= []).push(p)
  for (const [name, at] of Object.entries(sec.put)) for (const [x, b, r = 0] of at) {
    const o = [x, bayZ(b), r], m = MODULES[name]
    if (!m) { add(name, { x, y: 0, z: o[1], r }); out.blocks.push({ x, z: o[1], w: SIZE[name][0], d: SIZE[name][1], r }); continue }
    for (const [k, lx, lz, lr, y = 0] of m.items) add(k, { ...put(o, lx, lz, lr), y })
    out.blocks.push({ x, z: o[1], w: m.w, d: m.d, r, hatch: m.hatch })
    for (const [lx, lz, lr, pose] of m.people) out.people.push({ ...put(o, lx, lz, lr), pose })
  }
  // 柱子：这个车间里每条柱列、每个柱距一根；靠内墙的贴墙放
  for (const x of halls.filter((h) => h >= zn.x[0] && h <= zn.x[1])) for (let i = sec.bays[0]; i <= sec.bays[1]; i++) if (i > 0) add('column', { x: x + (x === zn.x[0] ? 0.5 : x === zn.x[1] ? -0.5 : 0), y: 0, z: P.rect[2] + i * BAY, r: 0 })
  return out
}
export const sectionsOf = (shop) => P.sections.filter((s) => s.shop === shop)
