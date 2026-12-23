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
 *  guessed：系统猜的、人没改过的流量计（设备编码），不直接绑，由 airReview 写成待核对。
 *  返回 { overlay, piped, added, bound, skipped: 没连的原因 | '' , notes, outlets: [出口图元 id], flows: { 出口 id: 流量测点 } } */
export function buildAir(ctx, params, { types = {}, points = [], newId, guessed = new Set() }) {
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
  const shops = pool(P.workshops), used = new Set(), outIds = [], flows = {}
  outlets.forEach((w, i) => {
    const s = shops.shift(), id = s ? rename(s, w.name || `用气点 ${i + 1}`) : el('zone.workshop', w.name || `用气点 ${i + 1}`)
    outIds.push(id)
    if (!skipped) pipe([hdr, ['b', 'b2', 'b3', 'b4'][i]], [id, 'a'])
    if (w.meter) {   // 流量计并进这一路：读数写在出口上，流量计自己不再单独出一张卡
      const ref = w.point || points.find((p) => p.device === w.meter && /flow/i.test(p.key))?.ref
      if (ref) { flows[id] = ref; if (!guessed.has(w.meter)) (bind[id] ??= {}).flow = ref; used.add(w.meter) } else notes.push(`${w.name || `第 ${i + 1} 路`}的流量计没有流量测点，没绑`)
    }
  })
  for (const s of shops) if (!own(s)) hide.add(s.id)
  for (const d of P.meters) if (used.has(d.device) || used.has(d.id)) hide.add(d.id)
  // 采集模块这类：自己有测点、但一个都没上卡（测点绑到罐、总管上去了），只剩一张写着名字的空卡，收起来
  const blank = main2d(layout).filter((d) => own(d) && d.template === 'generic.card' && !Object.keys(d.points || {}).length && !dryers.some((x) => x.id === d.id) && points.some((p) => p.device === d.device))
  for (const d of blank) hide.add(d.id)
  if (blank.length) notes.push(`${blank.map((d) => d.name || d.id).join('、')}没有放上图（卡片上没有读数），左下角可以恢复`)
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
  return { outlets: outIds, flows, overlay: o, piped: skipped ? 0 : pipes.length, added: add.filter((a) => !a.template.startsWith('pipe.')).length, bound: Object.values(bind).reduce((n, b) => n + Object.keys(b).length, 0), skipped, notes }
}

/** 从名称、型号看出来的后处理设备和出口流量计（向导预填用，人要核对）。只有台账里、现在落成读数卡或已经是干燥机的才算；电表、流量计不算设备本身。
 *  返回 { dryers: [{ id, name, kind, conf: 'high' | 'mid' | 'low', why }], outlets: [{ name, meter, conf, why }], mainMeter } */
export function airGuess(layout) {
  const ds = main2d(layout).filter(own), txt = (d) => [d.name, d.model].filter(Boolean).join(' ')
  const dryers = ds.filter((d) => d.type === 'dryer' || d.template === 'generic.card').flatMap((d) => {
    const s = txt(d), it = (kind, conf, why) => [{ id: d.id, name: d.name || d.id, kind, conf, why }]
    if (d.type === 'dryer') return it(d.template === 'dryer.adsorption' ? 'adsorption' : 'refrigerated', 'high', '台账型号')
    if (/露点仪|流量|电表|压力/.test(s)) return []
    if (/吸干|吸附/.test(s)) return it('adsorption', 'mid', `名称里有「${s.match(/吸干|吸附/)[0]}」`)
    if (/冷干|冷冻式/.test(s)) return it('refrigerated', 'mid', `名称里有「${s.match(/冷干|冷冻式/)[0]}」`)
    return /干燥|干机/.test(s) ? it('refrigerated', 'low', '名称里有「干燥」，看不出是哪种') : []
  })
  const meters = airParts(layout).meters.filter(own), isMain = (d) => /总/.test(d.name || '')
  const outlets = meters.filter((d) => !isMain(d)).map((d) => ({ name: (d.name || '').replace(/(用气|压缩空气|空气|供气)?流量(计|表|仪)?$/, '').trim() || d.name || d.id, meter: d.device, conf: /车间|厂房|线|号楼|用气/.test(d.name || '') ? 'high' : 'mid', why: `按流量计名称「${d.name || d.id}」` }))
  return { dryers, outlets, mainMeter: meters.find(isMain)?.device || null }
}
/** 向导打开时填好的答案：上次生成过就用上次的；没有就按台账和名称猜 */
export function airPrefill(layout, starter) {
  const g = airGuess(layout), last = starter?.template === 'air' && starter.params
  if (last) return { params: { ...airDefaults(layout), ...clone(last) }, guess: g, again: true }
  return { params: { ...airDefaults(layout), dryers: g.dryers.slice(0, MAX_DRYER).map(({ id, kind }) => ({ id, kind })), ...(g.outlets.length && { outlets: g.outlets.slice(0, MAX_OUT).map(({ name, meter }) => ({ name, meter })) }) }, guess: g, again: false }
}

const n = (x) => (x && typeof x === 'object' ? Object.keys(x).length : 0)
// 比内容不比键的先后：草稿存进库（jsonb）再读回来，键的顺序会变
const J = (x) => JSON.stringify(x, (_, v) => (v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : 1))) : v))
const keyDiff = (a = {}, b = {}) => [...new Set([...Object.keys(a || {}), ...Object.keys(b || {})])].filter((k) => J(a?.[k]) !== J(b?.[k])).length
/** 重新生成会丢掉的手工改动，说人话的一条条：now 现在的改动层；was 刚生成出来时的样子（没生成过就是空改动层） */
export function airLost(now, was) {
  const v = (o) => o?.views?.['2d'] || {}, ids = (o) => new Map((o?.assets?.add || []).map((a) => [a.id, a])), a = ids(now), b = ids(was), out = []
  const add = (label, k, unit) => k && out.push(`${label} ${k} ${unit}`)
  if (n(v(now).nodes)) out.push('手工摆的位置')
  add('手加的图元', [...a.keys()].filter((id) => !b.has(id)).length, '个')
  add('删掉的图元', [...b.keys()].filter((id) => !a.has(id)).length, '个')
  add('改名称、模板、压力带', keyDiff(now?.assets?.patch, was?.assets?.patch) + [...a].filter(([id, x]) => b.has(id) && J(x) !== J(b.get(id))).length, '处')
  if (J(now?.assets?.hide || []) !== J(was?.assets?.hide || [])) out.push('隐藏 / 恢复的设备')
  { const k = keyDiff(now?.bindings, was?.bindings); if (k) out.push(`${k} 台绑好或核对过的测点`) }
  const ps = (o) => Object.fromEntries((o?.topology?.pipes || []).map((p) => [p.id, p]))
  add('改管道', keyDiff(ps(now), ps(was)), '根'); add('手工走线', n(v(now).pipes), '根')
  add('文字和区域框', (v(now).notes?.length || 0) + (v(now).areas?.length || 0), '个')
  if (now?.title && now.title !== was?.title) out.push('标题')
  if (n(now?.views?.['3d'])) out.push('3D 摆放')
  return out
}
/** 生成用的编号：按顺序给（m-ga000001…），同样的答案每次生成出一样的结果，才比得出生成后人手改了什么 */
export function airIds(taken = []) { const has = new Set(taken); let i = 0; return () => { let id; do id = `m-ga${String(++i).padStart(6, '0')}`; while (has.has(id)); return id } }

/** 哪几台流量计是系统猜着放上去的（人在下拉里自己选的不算；只改出口名称不算核对过） */
export const guessedMeters = (params) => new Set(params.outlets.filter((w) => w.meter && !w.picked).map((w) => w.meter))
const only = (l) => (l.length === 1 ? l[0] : null), said = (p) => [p.name, p.key, p.device_name].filter(Boolean).join(' ')
/** 生成以后还要人核对的地方（写进 review）：向导里照系统建议没动过的、按名称猜的测点、旁通的位置。
 *  标准 key 完全对得上的由自动底图直接绑，不在这里。layout：生成后的布局；r：buildAir 的返回；g：airGuess 的返回 */
export function airReview(layout, params, r, g, points = [], ai = null) {
  const out = {}, devs = layout?.devices || [], at = (type) => devs.filter((d) => d.type === type), has = (d, k) => !!d?.points?.[k], used = new Set(devs.flatMap((d) => Object.values(d.points || {}).map((v) => (typeof v === 'string' ? v : v?.point))))
  const free = points.filter((p) => !used.has(p.ref) && p.status !== 'pending'), bind = (d, k, p, conf, why) => { if (d && p && !has(d, k)) { out[`bind:${d.id}.${k}`] = { src: 'rule', conf, why: `${why}：测点叫「${String(p.name || p.key).slice(0, 40)}」${p.unit ? `，单位 ${p.unit}` : ''}`, ref: p.ref }; used.add(p.ref) } }
  // 压力：单位是 MPa、名称像「湿罐 / 储气罐 / 总管 / 出口」的，全站只有一个才给
  const mpa = free.filter((p) => /^MPa/i.test(p.unit || '') && !p.measures), wet = at('tank').find((d) => /湿/.test(d.name || '')) || at('tank')[0], hdr = at('header')[0]
  const pick = (re, not) => only(mpa.filter((p) => re.test(said(p)) && !not.test(said(p))))
  bind(wet, 'p', pick(/湿罐|储气?罐|罐压|tank/i, /总管|出口|干罐|供气/), 'mid', '按测点名称猜的')
  bind(hdr, 'p', pick(/总管|出口|供气|管网|header|outlet/i, /罐/), 'mid', '按测点名称猜的')
  const rest = mpa.filter((p) => !Object.values(out).some((x) => x.ref === p.ref))
  if (hdr && !has(hdr, 'p') && !out[`bind:${hdr.id}.p`] && (has(wet, 'p') || out[`bind:${wet?.id}.p`])) bind(hdr, 'p', only(rest), 'low', '本站只剩这一个压力点，名称看不出在哪')
  // 露点：吸干机优先，只有一个露点才给
  const dew = only(free.filter((p) => /露点|dew/i.test(said(p)))), dryers = at('dryer')
  bind(only(dryers.filter((d) => d.template === 'dryer.adsorption')) || only(dryers), 'dew_c', dew, 'mid', '本站只有一个露点')
  // 出口流量计：向导里照建议没改的
  for (const [i, w] of params.outlets.entries()) { const s = g.outlets.find((x) => x.meter === w.meter), id = r.outlets?.[i]; if (w.meter && !w.picked && r.flows?.[id]) out[`bind:${id}.flow`] = { src: 'rule', conf: s?.conf || 'low', why: s?.why || '沿用上次的答案，现在看名称认不出是哪一路', ref: r.flows[id] }; if (r.flows?.[id]) used.add(r.flows[id]) }
  for (const d of params.dryers) { const s = d.id && g.dryers.find((x) => x.id === d.id && x.kind === d.kind); if (s && s.conf !== 'high' && devs.some((x) => x.id === d.id)) out[`asset:${d.id}`] = { src: s.src || 'rule', conf: s.conf, why: s.why } }
  // AI 的：规则没给出来的才补，标 src: 'ai'
  const all = new Map(points.filter((p) => p.status !== 'pending').map((p) => [p.ref, p])), dry = at('tank').find((d) => d !== wet && /干/.test(d.name || '')), to = { wet_p: [wet, 'p'], dry_p: [dry, 'p'], main_p: [hdr, 'p'], dew: [only(dryers.filter((d) => d.template === 'dryer.adsorption')) || only(dryers), 'dew_c'] }
  for (const x of ai?.points || []) {
    const [d, k] = x.role === 'flow' ? [devs.find((e) => e.type === 'workshop' && e.name === x.outlet), 'flow'] : to[x.role] || []
    if (!d || has(d, k) || out[`bind:${d.id}.${k}`] || used.has(x.ref) || !all.has(x.ref)) continue
    out[`bind:${d.id}.${k}`] = { src: 'ai', conf: x.conf, why: x.why, ref: x.ref }; used.add(x.ref)
  }
  const by = layout?.topology?.pipes?.find((p) => p.bypass); if (by) out[`pipe:${by.id}`] = { src: 'rule', conf: 'chosen', why: '默认接在干燥机组两头，过滤器不在旁通里' }
  return out
}

/** 把 AI 的建议并进来（规则已经认出来的不动）：g = airGuess 的返回，q = 向导现在的答案，touched = 人动过的几项（不盖）。
 *  返回 { guess, params, by: 哪几项是 AI 填的（只有干燥机）, hint: 其余几项它的看法 } */
export function mergeAi(layout, g, q, ai, touched = new Set()) {
  const guess = clone(g), params = clone(q), by = [], KINDS = { 'dryer.refrigerated': 'refrigerated', 'dryer.adsorption': 'adsorption' }
  const devs = new Map((layout?.devices || []).filter((d) => d.device && d.template === 'generic.card').map((d) => [d.device, d]))   // 只有还是读数卡的才归它管
  for (const t of ai?.templates || []) {
    const d = devs.get(t.device), kind = KINDS[t.template]; if (!d || !kind) continue
    const i = guess.dryers.findIndex((x) => x.id === d.id), item = { id: d.id, name: d.name || d.id, kind, conf: t.conf, why: t.why, src: 'ai' }
    if (i >= 0 && guess.dryers[i].conf !== 'low') continue   // 规则看得出来的听规则的
    if (i >= 0) guess.dryers[i] = item; else guess.dryers.push(item)
    if (touched.has('dryers')) continue
    const j = params.dryers.findIndex((x) => x.id === d.id)
    if (j >= 0) params.dryers[j].kind = kind; else if (params.dryers.length < MAX_DRYER) params.dryers.push({ id: d.id, kind })
    by.push('dryers')
  }
  // 湿罐、干罐、旁通、几级过滤：只在旁边写它怎么看，不替人选
  const hint = {}; for (const [k, ok] of [['wet', 'boolean'], ['dry', 'boolean'], ['bypass', 'boolean'], ['pre', 'number'], ['post', 'number']]) { const v = ai?.answers?.[k]; if (typeof v === ok && params[k] !== v && !touched.has(k)) hint[k] = v }
  return { guess, params, by: [...new Set(by)], hint }
}
