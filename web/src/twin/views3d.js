// 3D 底部视角条有哪些按钮（Twin3D.vue 用；纯函数）。
// 总览 / 俯视 / 正面之后是分区和设备组，按这个顺序取第一种有的：
// 1. 站点文件里带标题的分镜（views.3d.shots）；2. 带名字的 2D 区域框（views.2d.areas，镜头对准框里的设备；view: false 的不出）；
// 3. 自动设备组：同类两台以上才出。手机（画框窄）只出总览和分区、设备组：俯视、正面拖一下就到，分区是手机上最省事的。
import { areasOf, inside } from './marks.js'

export const MAX_ZONES = 6
export const DIRS = { top: [0, 1, 0.1], front: [0, 0.36, 1], iso: [0.55, 0.62, 1] }
const has = (o, k) => typeof k === 'string' && Object.hasOwn(o, k)
const GROUPS = [['comps', '空压机组', ['compressor']], ['treat', '后处理', ['dryer', 'filter']],
  ['chillers', '冷水机组', ['chiller'], true], ['pumps', '水泵', ['pump'], true], ['towers', '冷却塔', ['tower'], true]]   // true：冷站才出（空压站的冷却水泵不单独成组）

/** devices：3D 里有模型的设备 [{ id, type, host }]；shots：scene.shots；view2d：布局的 2D 段（nodes、areas）。→ [{ id, label, targets?, dir?, zone? }] */
export function viewsOf({ devices = [], shots = [], view2d = null } = {}) {
  const ids = new Set(devices.map((d) => d.id)), keep = (l) => (Array.isArray(l) ? l.filter((id) => ids.has(id)) : [])
  let zones = (shots || []).filter((s) => s.id !== 'home' && s.title).map((s) => ({ id: s.id, label: s.title, targets: keep(s.targets), dir: s.dir || [-0.45, 0.72, 1], tight: true })).filter((z) => z.targets.length)
  if (!zones.length) zones = areasOf(view2d).map(({ m, i }) => ({ id: `area-${i}`, label: m.view === false ? '' : String(m.label ?? '').trim(), targets: keep(inside(view2d, m.rect).ids), dir: has(DIRS, m.dir) ? DIRS[m.dir] : DIRS.iso }))
    .filter((z) => z.label && z.targets.length)
  if (!zones.length) {
    const cold = devices.some((d) => d.type === 'chiller')
    zones = GROUPS.filter((g) => !g[3] || cold).map(([id, label, types]) => ({ id, label, dir: DIRS.iso, targets: devices.filter((d) => !d.host && types.includes(d.type)).map((d) => d.id) })).filter((z) => z.targets.length > 1)
  }
  return [{ id: 'home', label: '总览' }, { id: 'top', label: '俯视', dir: DIRS.top, wide: true }, { id: 'front', label: '正面', dir: DIRS.front, wide: true },
    ...zones.slice(0, MAX_ZONES).map((z) => ({ ...z, zone: true }))]
}
/** 这个画框宽度下出哪几个 */
export const shownOf = (list, narrow) => (narrow ? list.filter((v) => !v.wide) : list)
