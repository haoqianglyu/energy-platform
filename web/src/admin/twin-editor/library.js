// 孪生图编辑器 F1：左栏设备库的纯函数（编辑器设计 §4.1 左栏、§4.3 示意图元、§4.7 搜不到）。
// 示意图元 = 图上画的、台账里没有的东西（罐、过滤器、干燥机、管接头、总管、分气块、车间、球阀），加在改动层 assets.add；本站设备不从这里加。
// 文字、区域框（§4.3）随 F3 加，这一版不出格子。

/** 示意图元格子：模板名（config/twin/templates.yaml）→ 格子上的字、新加时的默认名、类型（决定 2D 图元）。
 *  模板清单接口（GET …/twin/library）读到了就只出那边有的；读不到（老后端、断网）就按这张表出。type 是读不到时的后备 */
export const SCHEMATIC = [
  { template: 'tank.vertical', label: '储气罐', type: 'tank' },
  { template: 'filter.line', label: '过滤器', type: 'filter' },
  { template: 'dryer.refrigerated', label: '冷干机', type: 'dryer' },
  { template: 'dryer.adsorption', label: '吸干机', type: 'dryer' },
  { template: 'pipe.split', label: '分流接头', type: 'joint' },   // 一根分两根；并联、旁通用
  { template: 'pipe.merge', label: '汇流接头', type: 'joint' },   // 两根合一根
  { template: 'header.air', label: '总管', type: 'header' },
  { template: 'manifold.block', label: '分气块', type: 'header' },
  { template: 'zone.workshop', label: '车间', name: '用气车间', type: 'workshop' },
  { template: 'valve.vent', label: '球阀', type: 'vent' },
  { template: 'header.water', label: '分集水器', type: 'water_header', cold: true },   // cold：只在冷站的图上出（放上去整张图会换成冷站画法，空压站拖一个就变样）。分水器、集水器、冷却水母管都用它
  { template: 'zone.ahu', label: '末端', name: '空调末端', type: 'zone', cold: true },
]
/** 冷站的图：有冷机、冷却塔、分集水器、末端中的任何一种（水泵不算：空压站也有冷却水泵） */
export const isCold = (layout) => !!layout?.devices?.some((d) => ['chiller', 'tower', 'water_header', 'zone'].includes(d.type))
/** 模板 → { type, label }：applyOverlay 即时画 assets.add 用（同后端 compile_site 按模板定 type） */
export const SCHEMATIC_TYPES = Object.fromEntries(SCHEMATIC.map((s) => [s.template, { type: s.type, label: s.label }]))

/** 格子：templates = 模板清单接口的 templates（[{ name, label, type }]），null = 没读到，按内置表；cold：图上有没有冷站设备 */
export function schematicTiles(templates, cold = true) {
  const all = SCHEMATIC.filter((s) => cold || !s.cold)
  if (!Array.isArray(templates)) return all.map((s) => ({ ...s }))
  const by = new Map(templates.map((t) => [t.name, t]))
  return all.filter((s) => by.has(s.template) && by.get(s.template).type !== 'part').map((s) => ({ ...s, type: by.get(s.template).type || s.type }))
}
/** 模板清单接口的结果 → applyOverlay 用的 { 模板: { type, label, points, extra } }（内置表兜底，没有 points = 不知道有哪些标准测点） */
export const typesOf = (templates) => ({ ...SCHEMATIC_TYPES, ...Object.fromEntries((Array.isArray(templates) ? templates : []).map((t) => [t.name, { type: t.type, label: t.label, points: t.points, extra: t.extra_points, model: t.model }])) })

/** 右栏「模板」下拉（F4c）：只在 3D 里画的部件、离不开宿主的一体机内含件不列；同类型的排前面。现在这个总在里面。
 *  host：一体机，里面有内含件（机内储气罐）挂在它身上。换了模板内含件就没处挂、发布会被拦，所以不给换 */
export function templateChoices(templates, dev, cur, host) {
  if (host) return []
  const ok = (templates || []).filter((t) => t.name === cur || (t.type !== 'part' && t.model !== null))
  return [{ label: '同类', items: ok.filter((t) => t.type === dev.type) }, { label: '其他', items: ok.filter((t) => t.type !== dev.type) }].filter((g) => g.items.length)
}

const ALPHA = 'abcdefghijklmnopqrstuvwxyz0123456789'
/** 示意图元的 id：m- + 8 位小写字母数字，不和 taken（设备编码、图上已有的 id、改动层里加过的）撞。rand 可换（测试用） */
export function newElementId(taken, rand = Math.random) {
  const has = taken instanceof Set ? (x) => taken.has(x) : (x) => taken.includes(x)
  for (let i = 0; i < 1000; i++) {
    let s = 'm-'
    for (let k = 0; k < 8; k++) s += ALPHA[Math.floor(rand() * ALPHA.length) % ALPHA.length]
    if (!has(s)) return s
  }
  throw new Error('生成不出不重复的 id')
}
/** 新图元的默认名：「储气罐」被占了就「储气罐 2」「储气罐 3」… */
export function nextName(base, names) {
  const used = new Set(names)
  if (!used.has(base)) return base
  for (let i = 2; ; i++) if (!used.has(`${base} ${i}`)) return `${base} ${i}`
}

// 本站设备的分组（视觉稿 f2：空压机 / 后处理 / 仪表…），按这个顺序；没列到的进「其他」
const GROUPS = [
  ['空压机', ['compressor']], ['储气罐', ['tank']], ['后处理', ['filter', 'dryer', 'regulator', 'joint']], ['总管和车间', ['header', 'workshop', 'vent']],
  ['冷站设备', ['chiller', 'pump', 'tower', 'water_header', 'zone']], ['仪表', ['sensor', 'meter', 'flowmeter']],
  ['柜子和采集', ['controller', 'panel', 'module', 'gateway', 'lora_gw', 'plug']],
]
const groupOf = (t) => GROUPS.find(([, ts]) => ts.includes(t))?.[0] || '其他'
const hit = (q, ...xs) => !q || xs.some((x) => x != null && String(x).toLowerCase().includes(q))

/**
 * 左栏的内容（一个滚动列表，搜索框同时筛全部）：
 *   stations  本站设备（自动底图的全部 2D 设备 { id, name, tag, type }，图上的名字优先：names[id]）
 *   unplaced  未摆放的 id；hidden 已隐藏的 id；tiles 示意图元格子；q 搜索词
 * 返回 { unplaced: [行], groups: [{ label, rows }], tiles, hidden: [行], placedN, empty }；行 = { id, name, tag, type, on }（on = 已上图）
 */
export function libraryView({ stations = [], unplaced = [], hidden = [], tiles = [], q = '' }) {
  const k = String(q || '').trim().toLowerCase()
  const un = new Set(unplaced), hid = new Set(hidden)
  const match = (d) => hit(k, d.name, d.tag, d.id, groupOf(d.type))
  const rows = stations.map((d) => ({ id: d.id, name: d.name ?? d.id, tag: d.tag, type: d.type, on: !un.has(d.id) && !hid.has(d.id) }))
  const groups = []
  for (const r of rows.filter((r) => !un.has(r.id) && !hid.has(r.id) && match(r))) {
    const g = groupOf(r.type), at = groups.find((x) => x.label === g)
    at ? at.rows.push(r) : groups.push({ label: g, rows: [r] })
  }
  const order = [...GROUPS.map(([l]) => l), '其他']
  groups.sort((a, b) => order.indexOf(a.label) - order.indexOf(b.label))
  const out = {
    unplaced: rows.filter((r) => un.has(r.id) && match(r)),
    groups,
    tiles: tiles.filter((t) => hit(k, t.label, t.name, t.template, '示意图元')),
    hidden: rows.filter((r) => hid.has(r.id)),   // 栏底「已隐藏 N 台」不随搜索变
    placedN: rows.filter((r) => r.on).length,
  }
  out.empty = !!k && !out.unplaced.length && !out.groups.length && !out.tiles.length
  return out
}
