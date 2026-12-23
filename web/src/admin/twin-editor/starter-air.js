// 孪生图编辑器：按空压站模板一键生成（规划 G2a）。纯函数，入参不改。冷站的在 starter.js。
// 从左到右：空压机 → 湿罐 → 前置过滤 → 干燥（并联上下排 / 串联冷干在前，可带旁通）→ 后置过滤 → 干罐 → 总管 → 出口（1–4 路）。
// 产出一份新改动层，撤销栈里算一步；只进草稿，不发布客户看不到。人答的几个问题 = params，记在改动层的 starter 里，下次带着上次的答案打开。
// 不写坐标：没有坐标的图按容器宽度自动排（twin/fit.js），电脑上一屏看全；以后拖动过哪台，编辑器再把整张图固化成坐标。
// 一个接口只接一根管：分叉、汇合用管接头（pipe.split / pipe.merge，看板上不画）。
// 只做规则能确定的事；流量计归哪一路、压力点是哪个，猜的那部分由调用方（向导）给，这里照 params 生成。
import { clone, setTemplate, OVERLAY_SCHEMA } from './model.js'

export const MAX_COMP = 8, MAX_OUT = 4, MAX_DRYER = 4   // 超过就只摆不连，提示手工连（同冷站超过 4 台的处理）
export const DRY = { refrigerated: { template: 'dryer.refrigerated', name: '冷干机' }, adsorption: { template: 'dryer.adsorption', name: '吸干机' } }
const own = (d) => !!d.device   // 台账里有的（示意图元没有 device）
const main2d = (layout) => (layout?.devices || []).filter((d) => d.view !== '3d')

/** 图上的设备按用途分好：空压机（能出气的）、台账里的和自动底图补的罐 / 总管/ 车间、过滤器、干燥机、流量计 */
export function airParts(layout) {
  const ds = main2d(layout), of = (t) => ds.filter((d) => d.type === t)
  return { comps: of('compressor'), tanks: of('tank'), headers: of('header').filter((d) => d.template === 'header.air' || !d.template), workshops: of('workshop'), filters: of('filter'), dryers: of('dryer'), meters: ds.filter((d) => d.template === 'flowmeter.emf') }
}
/** 按钮出不出、能不能点：有空压机、没有冷站设备；图上已经有手画的管道或手加的图元时不能直接生成（重新生成走 G2b 的确认） */
export function airState(layout, ov) {
  const ds = main2d(layout), show = ds.some((d) => d.type === 'compressor') && !ds.some((d) => ['chiller', 'tower', 'water_header', 'zone'].includes(d.type)) && !ov?.base
  const made = !!ov?.starter && ov.starter.template === 'air', busy = ov?.topology?.pipes_mode === 'manual' || !!ov?.assets?.add?.length
  return { show, ok: show && (!busy || made), again: made && busy, why: busy && !made ? '图上已经有手画的管道或手加的图元，先撤销或清掉再生成' : '' }
}
/** 默认答案：湿罐有、前后各一级过滤；干燥机、出口按台账。旁通和干罐留空（null）要人选 */
export function airDefaults(layout) {
  const p = airParts(layout)
  return { wet: true, dryers: p.dryers.map((d) => ({ id: d.id, kind: d.template === 'dryer.adsorption' ? 'adsorption' : 'refrigerated' })), mode: 'parallel', bypass: null, pre: 1, post: 1, dry: null, outlets: [{ name: '用气车间', meter: null }] }
}

/** 生成。ctx = { auto, layout, base }（base：没有改动时的图，重新生成时从它算起；不给就用 layout）；types：模板 → { type, points }；newId()：不重复的 id；
 *  points：本站测点 [{ ref, key, device, measures }]。params 见 airDefaults；另可给 pressure: { wet: 测点, main: 测点 }、dryers[i].id（台账里的那台）/ name。
 *  返回 { overlay, piped, added, bound, skipped: 没连的原因 | '' , notes } */
export function buildAir(ctx, params, { types = {}, points = [], newId }) {
  const layout = ctx.base || ctx.layout, P = airParts(layout), q = { ...airDefaults(layout), ...params }, notes = []
  let o = { schema: OVERLAY_SCHEMA, starter: { template: 'air', params: clone(q) } }
  const add = [], pipes = [], patch = {}, hide = new Set(), bind = {}, ports = new Map()
  const outlets = q.outlets.slice(0, MAX_OUT)
  let skipped = P.comps.length > MAX_COMP ? `空压机 ${P.comps.length} 台，超过 ${MAX_COMP} 台只摆好、没有连管，要手工连` : q.outlets.length > MAX_OUT ? `出口 ${q.outlets.length} 路，超过 ${MAX_OUT} 路：只摆了前 ${MAX_OUT} 路、没有连管，其余要手工加` : ''

  // 用现成的（台账里的优先，其次自动底图补的），没有才加示意图元
  const pool = (list) => [...list.filter(own), ...list.filter((d) => !own(d))]
  const el = (template, name, tag) => { const id = newId(); add.push({ id, template, name, ...(tag && { tag }) }); return id }
  const rename = (d, name) => { if (d && !own(d) && d.name !== name) (patch[d.id] ??= {}).name = name; return d?.id }
  const use = (id, p) => { if (!ports.has(id)) ports.set(id, []); if (!ports.get(id).includes(p)) ports.get(id).push(p); return `${id}:${p}` }
  const pipe = (from, to, extra) => { const [a, ap] = from, [b, bp] = to; pipes.push({ id: `p${pipes.length + 1}`, from: use(a, ap), to: use(b, bp), medium: 'air', ...extra }) }

  // ---- 罐 ----
  const tanks = pool(P.tanks), dryName = (d) => /干罐|干气|dry/i.test(d.name || ''), take = (pred) => { const i = tanks.findIndex(pred); return i < 0 ? null : tanks.splice(i, 1)[0] }
  const dry0 = q.dry ? take((d) => own(d) && dryName(d)) : null
  const wet0 = q.wet ? take((d) => !dryName(d)) : null, wet = q.wet ? (wet0 ? rename(wet0, '湿罐') : el('tank.vertical', '湿罐', 'V-01')) : null
  const dry1 = q.dry ? dry0 || take(() => true) : null, dry = q.dry ? (dry1 ? rename(dry1, '干罐') : el('tank.vertical', '干罐', 'V-02')) : null
  for (const d of tanks) if (!own(d)) hide.add(d.id)   // 自动底图补的、这次用不上的
  // ---- 进罐：各自进罐；没有湿罐、台数比罐的进口多、超过 4 台时先汇到一起 ----
  let cur = null
  const join = (ends) => { let a = ends[0]; for (const b of ends.slice(1)) { const j = el('pipe.merge', '汇流接头'); pipe(a, [j, 'a']); pipe(b, [j, 'branch']); a = [j, 'b'] } return a }
  const outs = P.comps.map((d) => [d.id, 'out']), inlets = (wet0 && types[wet0.template]?.ports?.filter((p) => /^in/.test(p)).length) || (wet0?.template === 'tank.integrated' ? 1 : 8)
  if (!skipped && outs.length) {
    if (wet && outs.length <= Math.min(4, inlets)) { outs.forEach((e, i) => pipe(e, [wet, inlets === 1 ? 'in' : `in${i + 1}`])); cur = [wet, 'out'] }
    else { cur = join(outs); if (wet) { pipe(cur, [wet, inlets === 1 ? 'in' : 'in1']); cur = [wet, 'out'] } }
  }
  const through = (id, i = 'in', out = 'out') => { if (cur) { pipe(cur, [id, i]); cur = [id, out] } }

  // ---- 过滤、干燥、过滤、干罐 ----
  const filters = pool(P.filters), isPost = (d) => /后|精|除油|除尘|活性炭/.test(d.name || '')
  const pickFilter = (post, n, i) => {
    const k = filters.findIndex((d) => own(d) && isPost(d) === post)
    if (k >= 0) return filters.splice(k, 1)[0].id
    return el('filter.line', `${post ? '后置过滤' : '前置过滤'}${n > 1 ? ` ${i + 1}` : ''}`)
  }
  for (let i = 0; i < q.pre; i++) through(pickFilter(false, q.pre, i))
  if (q.dryers.length > MAX_DRYER) notes.push(`干燥机 ${q.dryers.length} 台，只连了前 ${MAX_DRYER} 台，其余要手工连`)
  const D = q.dryers.slice(0, MAX_DRYER), order = q.mode === 'series' ? [...D].sort((a, b) => (a.kind === 'adsorption') - (b.kind === 'adsorption')) : D
  const seen = {}, count = {}; for (const d of D) if (!d.id) count[d.kind] = (count[d.kind] || 0) + 1
  const dryers = order.map((d) => {
    const t = DRY[d.kind] || DRY.refrigerated
    if (d.id) return { id: d.id, template: t.template }
    seen[d.kind] = (seen[d.kind] || 0) + 1
    return { id: el(t.template, d.name || (count[d.kind] > 1 ? `${seen[d.kind]}# ${t.name}` : t.name)) }
  })
  if (dryers.length) {
    let s0 = null
    if (q.bypass && cur) { s0 = el('pipe.split', '分流接头'); pipe(cur, [s0, 'a']); cur = [s0, 'b'] }
    if (q.mode === 'series' || dryers.length === 1) for (const d of dryers) through(d.id)
    else if (cur) {
      const ends = []
      dryers.forEach((d, i) => {
        if (i < dryers.length - 1) { const s = el('pipe.split', '分流接头'); pipe(cur, [s, 'a']); pipe([s, 'b'], [d.id, 'in']); cur = [s, 'branch'] } else pipe(cur, [d.id, 'in'])
        ends.push([d.id, 'out'])
      })
      cur = join(ends)
    }
    if (s0) { const m = el('pipe.merge', '汇流接头'); pipe(cur, [m, 'a']); pipe([s0, 'branch'], [m, 'branch'], { bypass: true }); cur = [m, 'b'] }
  } else if (q.bypass) notes.push('没有干燥机，旁通没画')
  for (let i = 0; i < q.post; i++) through(pickFilter(true, q.post, i))
  if (dry) through(dry, dry1?.template === 'tank.integrated' ? 'in' : 'in1')

  // ---- 总管和出口 ----
  const h0 = pool(P.headers)[0]; for (const d of P.headers) if (d !== h0 && !own(d)) hide.add(d.id)   // 台账里有总管时，自动底图补的那根用不上
  const hdr = h0 ? rename(h0, '供气总管') : el('header.air', '供气总管', 'PT-101')
  through(hdr, 'a', 'b')
  const shops = pool(P.workshops), used = new Set()
  outlets.forEach((w, i) => {
    const s = shops.shift(), id = s ? rename(s, w.name || `用气点 ${i + 1}`) : el('zone.workshop', w.name || `用气点 ${i + 1}`)
    if (!skipped) pipe([hdr, ['b', 'b2', 'b3', 'b4'][i]], [id, 'a'])
    if (w.meter) {   // 流量计并进这一路：读数写在出口上，流量计自己不再单独出一张卡
      const ref = w.point || points.find((p) => p.device === w.meter && /flow/i.test(p.key))?.ref
      if (ref) { (bind[id] ??= {}).flow = ref; used.add(w.meter) } else notes.push(`${w.name || `第 ${i + 1} 路`}的流量计没有流量测点，没绑`)
    }
  })
  for (const s of shops) if (!own(s)) hide.add(s.id)
  for (const d of P.meters) if (used.has(d.device) || used.has(d.id)) hide.add(d.id)
  if (q.pressure?.wet && wet) (bind[wet] ??= {}).p = q.pressure.wet
  if (q.pressure?.main) (bind[hdr] ??= {}).p = q.pressure.main

  // ---- 写成改动层 ----
  for (const a of add) { const ps = ports.get(a.id); if (ps && ['tank.vertical', 'header.air'].includes(a.template)) a.ports = ps }   // 只留接了的口：空着的不一个个报「没有连接」；以后手工接别的口时编辑器会自己加回来
  for (const d of [wet0, dry1, h0]) if (d && ports.has(d.id)) (patch[d.id] ??= {}).ports = ports.get(d.id)
  const assets = { ...(hide.size && { hide: [...hide] }), ...(Object.keys(patch).length && { patch }), ...(add.length && { add }) }
  if (Object.keys(assets).length) o.assets = assets
  // 台账里的干燥机在自动底图上多半是读数卡：换成干燥机图元（测点跟着模板对，见 setTemplate），它的电表功率、露点对得上的直接绑
  const ledger = new Map(main2d(layout).map((d) => [d.id, d]))
  for (const d of dryers) if (d.template && ledger.has(d.id)) {
    o = setTemplate(o, d.id, d.template, { auto: ctx.auto || layout, layout }, types)
    const kw = points.filter((p) => p.measures === ledger.get(d.id).device && p.key === 'p_total')
    if (kw.length === 1) (bind[d.id] ??= {}).p_kw = kw[0].ref
  }
  for (const [id, b] of Object.entries(bind)) (o.bindings ??= {})[id] = { ...o.bindings?.[id], ...b }
  o.topology = { pipes_mode: 'manual', pipes: skipped ? [] : pipes }
  return { overlay: o, piped: skipped ? 0 : pipes.length, added: add.filter((a) => !a.template.startsWith('pipe.')).length, bound: Object.values(bind).reduce((n, b) => n + Object.keys(b).length, 0), skipped, notes }
}
