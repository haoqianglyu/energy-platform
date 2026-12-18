// 孪生图编辑器：按冷站模板一键生成（计划 5「冷站半自动生成」）。纯函数，入参不改。
// 图上有冷机、还没有任何管道和手加图元时能用：补分水器、集水器、末端、母管，按台数摆开，把冷冻水和冷却水两个环路连上，画「冷却塔」「机房」两个区域框。
// 产出一份新改动层，撤销栈里算一步；不发布客户看不到。人要定的只有一件：每台水泵是冷冻泵还是冷却泵（流量计按名称归环路，认不出就不连）。
// 连法照 config/twin/st-chiller-01.json：集水器 → 冷冻泵 → 冷机蒸发器 → 分水器 → 末端 →（流量计）→ 集水器；塔 → 冷却泵 → 冷机冷凝器 →（流量计）→ 塔。
// 管子从图元左边进、右边出，所以从左往右排：冷却水在上，冷冻水在下，冷机在两者右边；回水从最上面 / 最下面绕回来。
import { moveNodes, addElement, addedOf, manualPipes, growSize, isPos } from './model.js'
import { addMark, marksIn } from './marks.js'
import { SCHEMATIC_TYPES } from './library.js'
import { tplOf, templatePorts, portOffset, box2D } from '../../twin/ports.js'

export const MAX = 4   // 分集水器 4 进 4 出：任一类超过 4 台，这个环路只摆不连
export const ROLES = [{ v: 'chw', t: '冷冻泵' }, { v: 'cw', t: '冷却泵' }, { v: 'none', t: '不连' }]
const DX = 260, DY = 170, X0 = 160, Y0 = 110, SH = 60   // SH：冷冻水的泵和出口母管往左、分水器往右错开一点，两个环路的竖管不叠在一条线上

const PAT = { chw: /冷冻|(?<![a-z])chw/i, cw: /冷却|(?<![a-z])cw/i }
/** 按名称、位号、编码认环路：'chw' 冷冻 / 'cw' 冷却；都不像、或两样都像 → ''（要人选） */
export function loopOf(d) {
  const s = [d?.name, d?.tag, d?.device, d?.id].filter((x) => typeof x === 'string').join(' '), hit = Object.keys(PAT).filter((k) => PAT[k].test(s))
  return hit.length === 1 ? hit[0] : ''
}
const kindOf = (d) => ({ 'chiller.screw': 'chiller', 'pump.vsd': 'pump', 'tower.crossflow': 'tower', 'flowmeter.emf': 'meter' }[tplOf(d)] || null)
export function partsOf(layout) {
  const out = { chiller: [], pump: [], tower: [], meter: [] }
  for (const d of layout?.devices || []) if (d.view !== '3d' && kindOf(d)) out[kindOf(d)].push(d)
  return out
}
/** 按钮出不出、能不能点。why：不能点的原因 */
export function starterState(layout, ov) {
  const show = partsOf(layout).chiller.length > 0
  const busy = !!(layout?.topology?.pipes?.length || layout?.links?.length || manualPipes(ov).length || addedOf(ov).length || layout?.devices?.some((d) => ['water_header', 'zone'].includes(d.type)))   // 手画图转来的：分集水器、末端在底图里
  return { show, ok: show && !busy, why: busy ? '图上已经有管道或手加的图元，先撤销或清掉再生成' : '' }
}
/** 水泵的预填：{ id: 'chw' | 'cw' | '' } */
export const guessRoles = (layout) => Object.fromEntries(partsOf(layout).pump.map((d) => [d.id, loopOf(d)]))

/** 全站恰好有一个这个 key 的测点才绑（冷机自己也有供回水温度时就不止一个，留空让人绑） */
const only = (points, key) => { const l = (points || []).filter((p) => p.key === key); return l.length === 1 ? l[0].ref : null }

/** 生成。roles = { 水泵 id: 'chw' | 'cw' | 'none' }；points = 本站测点（模板清单接口的）；newId = () => 不重复的图元 id。
 *  返回 { overlay, piped, skipped: [{ loop, n }], notes: [文字] } */
export function buildStarter(ov, ctx, { roles = {}, points = [], newId }) {
  const P = partsOf(ctx.layout), at = {}, add = [], pipes = [], back = [], skipped = [], notes = [], bind = {}
  const pumps = (k) => P.pump.filter((d) => roles[d.id] === k), chw = pumps('chw'), cw = pumps('cw'), N = P.chiller
  const meter = (k) => { const l = P.meter.filter((d) => loopOf(d) === k); if (l.length > 1) notes.push(`${k === 'chw' ? '冷冻水' : '冷却水'}有 ${l.length} 台流量计，不知道哪台在总管上，没连`); return l.length === 1 ? l[0] : null }
  const el = (template, name, tag, xy, keys = {}) => {
    const id = newId(); add.push({ id, template, name, tag, xy })
    for (const [k, key] of Object.entries(keys)) { const ref = only(points, key); if (ref) (bind[id] ??= {})[k] = ref }
    return id
  }
  const water = (name, tag, xy, keys) => el('header.water', name, tag, xy, keys)
  // 列：塔进水分配管 | 塔 | 供水母管 / 集水器 | 泵 | 出口母管 | 冷机 | 回水母管 / 分水器 | 末端
  const X = (i) => X0 + i * DX, mid = (ys) => Math.round(ys.reduce((a, y) => a + y, 0) / (ys.length || 1) / 10) * 10
  const col = (list, x, y) => list.map((d, i) => { at[d.id] = [x, y + i * DY]; return y + i * DY })
  const top = Y0 + DY, rows = Math.max(1, cw.length, P.tower.length)
  const yCw = col(cw, X(3), top), yT = col(P.tower, X(1), top), yLow = top + rows * DY
  const yChw = col(chw, X(3) - SH, yLow), low = Math.max(1, chw.length), cwMid = mid(yCw.length ? yCw : yT.length ? yT : [top]), chwMid = mid(yChw.length ? yChw : [yLow])
  // 冷机在两组泵的中间；比两组泵加起来还多时从同一行开始往下排
  const h0 = top + Math.max(0, Math.round((rows + low - N.length) / 2 * DY / 10) * 10), yN = col(N, X(5), h0)
  const bottom = Math.max(yLow + low * DY, h0 + N.length * DY)

  // 一个环路的管道先都列出来；超过 4 台就一根也不连，只报根数
  function loop(name, over, make) {
    const l = []
    make((from, to, medium) => l.push({ from, to, medium }))
    if (over) skipped.push({ loop: name, n: l.length }); else pipes.push(...l)
  }
  /** 一组 a 接到一组 b：台数相等一对一；不等就经过一根母管 */
  const join = (put, a, b, m, head) => {
    if (a.length === b.length) return a.forEach((x, i) => put(x, b[i], m))
    const id = head()
    a.forEach((x, i) => put(x, `${id}:in${i + 1}`, m)); b.forEach((x, i) => put(`${id}:out${i + 1}`, x, m))
  }
  const e = (list, port) => list.map((d) => `${d.id}:${port}`)

  const lost = P.meter.filter((d) => !loopOf(d))
  if (lost.length) notes.push(`名称里看不出环路的流量计没连：${lost.map((d) => d.name || d.id).join('、')}`)

  // 冷冻水
  const rh = water('集水器', 'RH', [X(2), chwMid], { t: 'chw_return_c' }), sh = water('分水器', 'SH', [X(6) + SH, chwMid], { t: 'chw_supply_c', dp: 'dp_kpa' }), zone = el('zone.ahu', '空调末端', 'AHU', [X(7) + SH, chwMid])
  const fc = meter('chw')
  if (fc) at[fc.id] = [X(4), bottom, 180]
  loop('冷冻水', [N, chw].some((l) => l.length > MAX), (put) => {
    const evap = e(N, 'evapIn'), src = (n) => Array.from({ length: n }, (_, i) => `${rh}:out${i + 1}`)
    if (chw.length) {
      src(chw.length).forEach((x, i) => put(x, `${chw[i].id}:suction`, 'chw_r'))
      join(put, e(chw, 'discharge'), evap, 'chw_r', () => water('冷冻泵出口母管', 'CHD', [X(4) - SH, chwMid]))
    } else { src(N.length).forEach((x, i) => put(x, evap[i], 'chw_r')); notes.push('没有冷冻泵，集水器直接接到冷机') }
    N.forEach((d, i) => put(`${d.id}:evapOut`, `${sh}:in${i + 1}`, 'chw_s'))
    put(`${sh}:out1`, `${zone}:in`, 'chw_s')
    if (fc) { put(`${zone}:out`, `${fc.id}:a`, 'chw_r'); put(`${fc.id}:b`, `${rh}:in1`, 'chw_r') } else { put(`${zone}:out`, `${rh}:in1`, 'chw_r'); back.push([`${zone}:out`, bottom]) }
  })

  // 冷却水
  const T = P.tower, fw = meter('cw')
  if (fw) at[fw.id] = [X(4), Y0, 180]
  if (!T.length) notes.push('图上没有冷却塔，冷却水没连')
  else loop('冷却水', [N, cw, T].some((l) => l.length > MAX), (put) => {
    const cond = e(N, 'condIn'), out = e(T, 'out')
    let from = out
    // 供水母管：塔或泵有一边 ≥ 2 台才有
    const to = cw.length ? e(cw, 'suction') : cond, supply = () => water('冷却水供水母管', 'CWS', [X(2), cwMid], { t: 'cw_supply_c' })
    if (out.length > 1 || to.length > 1) { const id = supply(); out.forEach((x, i) => put(x, `${id}:in${i + 1}`, 'cw_s')); from = to.map((_, i) => `${id}:out${i + 1}`) }
    from.forEach((x, i) => put(x, to[i], 'cw_s'))
    if (cw.length) join(put, e(cw, 'discharge'), cond, 'cw_s', () => water('冷却泵出口母管', 'CWD', [X(4), cwMid]))
    else notes.push('没有冷却泵，冷却塔直接接到冷机')
    // 回水：冷机 ≥ 2 台才有回水母管，塔 ≥ 2 台才有分配管，流量计在中间
    let end = `${N[0].id}:condOut`
    if (N.length > 1) { const id = water('冷却水回水母管', 'CWR', [X(6), cwMid], { t: 'cw_return_c' }); N.forEach((d, i) => put(`${d.id}:condOut`, `${id}:in${i + 1}`, 'cw_r')); end = `${id}:out1` }
    if (fw) { put(end, `${fw.id}:a`, 'cw_r'); end = `${fw.id}:b` } else back.push([end, Y0])
    if (T.length > 1) { const id = water('塔进水分配管', 'CTD', [X(0), cwMid]); put(end, `${id}:in1`, 'cw_r'); T.forEach((d, i) => put(`${id}:out${i + 1}`, `${d.id}:in`, 'cw_r')) } else put(end, `${T[0].id}:in`, 'cw_r')
  })

  // 其余设备（没连的泵和流量计、室外温湿度、电表、采集模块…）排到下面，不压在图上
  const rest = (ctx.layout?.devices || []).filter((d) => d.view !== '3d' && !(d.id in at))
  rest.forEach((d, i) => { at[d.id] = [X(i % 8), bottom + DY + Math.floor(i / 8) * DY] })

  let o = moveNodes(ov, at, ctx)
  // 流量计朝左（回水从右往左走）：moveNode 沿用原来的朝向，这里单独写
  for (const [id, p] of Object.entries(at)) { const q = o.views?.['2d']?.nodes?.[id]; if (isPos(q) && (p[2] || q[2])) o.views['2d'].nodes[id] = p[2] ? [q[0], q[1], p[2]] : [q[0], q[1]]; else if (p[2] && !q) ((o.views ??= {})['2d'] ??= {}).nodes = { ...o.views['2d'].nodes, [id]: p } }
  const used = new Set(pipes.flatMap((p) => [p.from, p.to]))
  for (const a of add) {
    o = addElement(o, a, a.xy, ctx)
    // 分集水器收窄到接了的口，空着的不一个个报「没有连接」；以后手工接别的口时编辑器会自己加回来。这个环路没连的不收窄，留着提醒
    const on = a.template === 'header.water' ? templatePorts(a).filter((p) => used.has(`${a.id}:${p}`)) : []
    if (on.length) o.assets.add.at(-1).ports = on
  }
  for (const [id, b] of Object.entries(bind)) (o.bindings ??= {})[id] = b
  o.topology = { ...o.topology, pipes_mode: 'manual', pipes: pipes.map((p, i) => ({ id: `p${i + 1}`, ...p })) }
  // 环路上没有流量计时回水管没有落脚点，自动走线会从图中间穿过去：写一条从最下面 / 最上面绕回来的走线（以后挪设备，走线照编辑器的规则跟着改）
  const dev = (id) => (ctx.layout?.devices || []).find((d) => d.id === id) || { id, template: add.find((a) => a.id === id).template, type: SCHEMATIC_TYPES[add.find((a) => a.id === id).template].type }
  const spot = (e) => { const [id, port] = e.split(':'), d = dev(id), p = at[id] || add.find((a) => a.id === id).xy, q = portOffset(d, port, box2D(d, false, p)); return [p[0] + q[0], p[1] + q[1]] }
  for (const [from, y] of back) { const p = o.topology.pipes.find((x) => x.from === from); if (!p) continue   // 超过 4 台没连
    const a = spot(p.from), b = spot(p.to); ((o.views['2d'].pipes ??= {})[p.id] = [a, [a[0] + 30, a[1]], [a[0] + 30, y], [b[0] - 30, y], [b[0] - 30, b[1]], b]) }
  const boxOf = (ids, pad) => { const ps = ids.map((id) => at[id] || add.find((a) => a.id === id)?.xy).filter(Boolean), xs = ps.map((p) => p[0]), ys = ps.map((p) => p[1]); return [Math.min(...xs) - pad, Math.min(...ys) - pad + 20, Math.max(...xs) - Math.min(...xs) + 2 * pad, Math.max(...ys) - Math.min(...ys) + 2 * pad - 40] }
  const labels = new Set(marksIn(o, ctx, 'area').map((a) => a.label)), area = (label, ids) => { if (ids.length && !labels.has(label)) o = addMark(o, 'area', { rect: boxOf(ids, 120), label }, ctx) }
  area('冷却塔', [...T.map((d) => d.id), ...add.filter((a) => a.tag === 'CTD').map((a) => a.id)])
  area('机房', [...N, ...chw, ...cw].map((d) => d.id).concat(add.filter((a) => !['CTD', 'AHU'].includes(a.tag)).map((a) => a.id)))
  o = growSize(o, [...Object.keys(at), ...add.map((a) => a.id)], ctx)
  if (back.length) { const s = o.views['2d'].size || ctx.auto?.view2d?.size || [1400, 640]; if (s[1] < bottom + 60) o.views['2d'].size = [s[0], bottom + 60] }
  return { overlay: o, piped: pipes.length, added: add.length, skipped, notes }
}
