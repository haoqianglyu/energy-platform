// 孪生图编辑器 E1：改动层运算（编辑器设计 §3.6、§4.6）。全是纯函数：入参不改，返回新的改动层 / 布局。
// 改动层格式 newco.twin.overlay/1 见 newco/twin_store.py；applyOverlay 是 twin_store.apply 里简易档会碰到的那几段的前端镜像，
// 用于画布即时变化（服务端预览回来后以服务端为准）。两边一致由共用样例 tests/fixtures/twin_editor_cases.json 钉住。
//
// ctx（挪动 / 回到自动位置要用）：
//   auto   自动底图编译后的布局（preview?source=auto）：全部设备的台账名称、位号，底图坐标 view2d.nodes（冷站有、空压站没有）
//   layout 当前画布上的布局（固化用）。freeze 只按拓扑算自动位置、不看手工坐标（E0 freeze2D 即如此），所以已固化后也能用它算「回到自动位置」
//   freeze (layout) => { 设备 id: [x, y] }：整张图当前的自动位置（E0 的 freeze2D）
// 改动层里编辑器不管的部分（bindings 的其他项、views.2d.labels / notes / areas、views.3d…）原样保留。

export const OVERLAY_SCHEMA = 'newco.twin.overlay/1'
export const MAX_BYTES = 512 * 1024   // 草稿上限（UTF-8 紧凑 JSON，同 api_admin_twin.MAX_BYTES）
import { followPipes, followEnds } from './bends.js'
import { SCHEMATIC_TYPES } from './library.js'
import { mergeBindings, refOf, META_TYPES } from './bind.js'
import { tplOf, templatePorts, hasPort, portSide, inlinePorts, routes2D, portOffset, box2D, rotOf } from '../../twin/ports.js'
import { MEDIA, autoLook, canTurn } from '../../twin/state.js'
import { same as sameOverlay } from '../same.js'

const NODES = ['views', '2d', 'nodes']
/** 两个坐标是不是同一处、同一个朝向（-90 和 270 一样；同 twin_store 的 _at） */
const sameAt = (a, b) => a?.[0] === b?.[0] && a?.[1] === b?.[1] && rotOf(a) === rotOf(b)
// 固化那一刻整张图的自动位置（只给服务端算改动摘要用：没挪的不算「移动」；合并时 twin_store 不看）
const AUTO = ['views', '2d', 'auto']
const NODE_W = 200, NODE_H = 150, STEP_X = 260, STEP_Y = 190, X0 = 160, Y0 = 110   // twin_store 的摆放常数

export const emptyOverlay = () => ({ schema: OVERLAY_SCHEMA })
export const clone = (x) => JSON.parse(JSON.stringify(x))   // 改动层是 JSON；也能拷 Vue 的 reactive（structuredClone 不行）
const isObj = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const obj = (v) => (isObj(v) ? v : {})
const arr = (v) => (Array.isArray(v) ? v : [])
export const isPos = (v) => Array.isArray(v) && (v.length === 2 || v.length === 3) && v.every((x) => typeof x === 'number' && Number.isFinite(x))

function getIn(o, path) {
  for (const k of path) { if (!isObj(o)) return undefined; o = o[k] }
  return o
}
function setIn(o, path, v) {
  for (const k of path.slice(0, -1)) { if (!isObj(o[k])) o[k] = {}; o = o[k] }
  o[path.at(-1)] = v
}
/** 删掉叶子；因此变空的上级对象一并删掉。原来就空着的段不动（不认识的原样保留） */
function unsetIn(o, path) {
  const chain = [o]
  for (const k of path.slice(0, -1)) { o = o?.[k]; if (!isObj(o)) return; chain.push(o) }
  if (!(path.at(-1) in o)) return
  delete o[path.at(-1)]
  for (let i = chain.length - 1; i > 0 && !Object.keys(chain[i]).length; i--) delete chain[i - 1][path[i - 1]]
}

const autoDev = (ctx, id) => ctx?.auto?.devices?.find((d) => d.id === id) || {}
const baseXY = (ctx) => obj(ctx?.auto?.view2d?.nodes)
const hasBaseXY = (ctx) => Object.values(baseXY(ctx)).some(isPos)
const same = (a, b) => a.length === b.length && a.every((x, i) => x === b[i])
export const pinnedOf = (ov) => obj(getIn(ov, NODES))

/** 底图不带坐标（空压站）且改动层还没有坐标：第一次摆放前要先固化整张图（§2.2） */
export const needsFreeze = (ov, ctx) => !hasBaseXY(ctx) && !Object.keys(pinnedOf(ov)).length

/** 固化：把整张图当前的自动位置一次写进 views.2d.nodes（已有的不覆盖）。moveNode 在一次调用里先固化再挪，
 *  返回一份新状态，所以撤销栈里只算一步，撤销 = 回到完全自动排布 */
export function freezeNodes(ov, ctx) {
  const o = clone(ov), cur = pinnedOf(o)
  const auto = {}
  for (const [id, p] of Object.entries(ctx.freeze(ctx.layout) || {})) if (isPos(p)) { auto[id] = [p[0], p[1]]; if (!(id in cur)) setIn(o, [...NODES, id], [p[0], p[1]]) }
  if (Object.keys(auto).length) setIn(o, AUTO, auto)
  return o
}

/** 挪一台 / 把未摆放的摆上图：views.2d.nodes[id] = [x, y(, 朝向)]。底图带坐标时和底图一样就删掉这一项 */
export function moveNode(ov, id, [x, y], ctx) {
  const o = needsFreeze(ov, ctx) ? freezeNodes(ov, ctx) : clone(ov)
  const old = getIn(o, [...NODES, id]), base = baseXY(ctx)[id]
  const rot = (isPos(old) ? old : isPos(base) ? base : []).slice(2)
  const pos = [Math.round(x), Math.round(y), ...rot]
  if (isPos(base) && same(pos, base)) unsetIn(o, [...NODES, id])
  else setIn(o, [...NODES, id], pos)
  return o
}

/** 回到自动位置（单台）：底图带坐标 → 删掉这一项；不带坐标且已固化 → 写回自动排布现在给它的位置；没固化 → 本来就是自动的 */
export function resetNode(ov, id, ctx) {
  const base = baseXY(ctx)[id]
  const o = clone(ov)
  if (isPos(base)) { unsetIn(o, [...NODES, id]); return o }   // 连朝向一起回到底图（以前走 moveNode 会把改动层的朝向带回来，删不掉这一项）
  if (!Object.keys(pinnedOf(o)).length) return o
  const p = (ctx.freeze(ctx.layout) || {})[id]
  if (isPos(p)) setIn(o, [...NODES, id], [p[0], p[1], ...arr(getIn(o, [...NODES, id])).slice(2)])
  else unsetIn(o, [...NODES, id])
  return o
}

/** 重新自动排布：删掉整个 views.2d.nodes，手工走线一起删（折线是固定坐标，设备重排了就对不上）。
 *  手画图转来的（§4.10）：回到手画的样子，两头没换过的管道把手画的走线抄回来 */
export function relayout(ov, ctx, keep = false) {   // keep：图上有文字 / 区域框——没有坐标的图走自动排布、画不出它们，所以把自动位置写成固定坐标
  const o = clone(ov)
  unsetIn(o, NODES); unsetIn(o, AUTO); unsetIn(o, ROUTES)
  const doc = handOf(o), drawn = obj(getIn(doc, ROUTES)), was = new Map(withIds(arr(getIn(doc, ['topology', 'pipes']))).filter(isObj).map((p) => [p.id, `${p.from}>${p.to}`]))
  if (doc && isManual(o)) for (const p of manualPipes(o)) if (drawn[p.id] && was.get(p.id) === `${p.from}>${p.to}`) setIn(o, [...ROUTES, p.id], drawn[p.id])
  if (keep && needsFreeze(o, ctx)) return freezeNodes(o, ctx)
  return o
}

const ROUTES = ['views', '2d', 'pipes']
const HIDE_DROP = { node: NODES, patch: ['assets', 'patch'], binding: ['bindings'] }
/** 隐藏：assets.hide 加上 id，并拿掉它在 views.2d.nodes、assets.patch、bindings 里的项（否则服务端每项报一条 overlay_orphan）。
 *  返回 { overlay, stash }：stash 是拿掉的项，本次打开期间恢复时放回去 */
export function hideNode(ov, id) {
  const o = clone(ov), stash = {}
  for (const [k, path] of Object.entries(HIDE_DROP)) {
    const v = getIn(o, [...path, id])
    if (v !== undefined) { stash[k] = v; unsetIn(o, [...path, id]) }
  }
  // F2：管道归人管时，连着它的管道留在改动层里（两边都先不画、不占接口），恢复后原样回来；存过、重新打开也不会丢
  const hide = getIn(o, ['assets', 'hide'])
  if (!Array.isArray(hide)) setIn(o, ['assets', 'hide'], [id])
  else if (!hide.includes(id)) hide.push(id)
  return { overlay: o, stash }
}

/** 恢复：assets.hide 去掉 id；有 stash（本次打开期间隐藏的）就把拿掉的项放回去（已有的不覆盖）。auto / own：自动底图、它收窄过的接口（同 applyOverlay） */
export function restoreNode(ov, id, stash, auto, own, types) {
  const o = clone(ov), hide = getIn(o, ['assets', 'hide'])
  if (Array.isArray(hide)) {
    const left = hide.filter((h) => h !== id)
    if (left.length) setIn(o, ['assets', 'hide'], left)
    else unsetIn(o, ['assets', 'hide'])
  }
  for (const [k, path] of Object.entries(HIDE_DROP)) {
    if (stash?.[k] !== undefined && getIn(o, [...path, id]) === undefined) setIn(o, [...path, id], clone(stash[k]))
  }
  if (!isManual(o)) { if (Array.isArray(getIn(o, ['assets', 'patch', id, 'ports']))) unsetIn(o, ['assets', 'patch', id, 'ports']); return o }   // 手画管道时加宽过的 ports，交还自动以后不带回来（null = 换过模板，留着）
  // 连着它的管道跟着回来：自动时替它接通的那根（id 是「a+b」，两头正是 a、b 的头）换回原来的两根；口这段时间接了别的管的，那根不要了
  const ps = manualPipes(o), mine = ps.filter((p) => touches(p, id)), byId = new Map(ps.map((p) => [p.id, p])), hid = hiddenOf(o)
  const bridged = (p) => {
    const parts = String(p.id ?? '').split('+').map((k) => byId.get(k)).filter(Boolean)
    const ends = new Set(parts.flatMap((x) => [x.from, x.to]))
    return parts.length > 1 && parts.some((x) => mine.includes(x)) && ends.has(p.from) && ends.has(p.to)
  }
  const rest = ps.filter((p) => !mine.includes(p) && !bridged(p))
  // 占接口的只有真画得出来的：连着别的隐藏设备的、一头的设备已经从清单里没了的，不能挤掉图上正画着的
  const devs = auto && new Map(applyOverlay(auto, o, types).devices.map((d) => [d.id, d]))
  const on = (p) => [p.from, p.to].every((e) => { const m = endOf(e), d = m && devs?.get(m[0]); return !!m && !hid.has(m[0]) && (!devs || (!!d && hasPort(d, m[1]))) })
  const used = usedPorts(rest.filter(on))
  const back = mine.filter((p) => !used.has(p.from) && !used.has(p.to))
  // 两台先后隐藏、再倒着恢复：新旧两根管这时才都在图上、抢同一个接口 → 留后画的（同合并规则），旧的那根不要了
  const keep = ps.filter((p) => rest.includes(p) || back.includes(p)), win = new Set(lastWins(keep.filter(on)))
  const gone = keep.filter((p) => on(p) && !win.has(p))
  o.topology.pipes = keep.filter((p) => !gone.includes(p))
  dropRoutes(o, gone.map((p) => p.id).filter((k) => typeof k === 'string'))
  if (stash?.node === undefined) dropRoutes(o, back.map((p) => p.id).filter((k) => typeof k === 'string'))   // 没有隐藏前的位置可放回（重新打开过）：它会落到未摆放，原来的拐点对不上了
  const dev = auto?.devices?.find((d) => d.id === id)
  if (dev) for (const p of back) for (const e of [endOf(p.from), endOf(p.to)]) if (e?.[0] === id && templatePorts(dev).includes(e[1])) widen(o, dev, e[1], own)
  return o
}

/** 改名 / 改位号（只改图上的显示，问题 C）：assets.patch[id] = { name, tag }。给 undefined 的字段不动。
 *  和台账一样 = 删掉这个键；名称清空 = 回到台账名；位号清空 = tag: null（图上不显示），台账本来没位号就删掉 */
export function renameNode(ov, id, { name, tag } = {}, ctx) {
  const o = clone(ov), led = autoDev(ctx, id), P = ['assets', 'patch', id]
  if (name !== undefined) {
    const n = String(name ?? '').trim()
    if (!n || n === (led.name ?? '')) unsetIn(o, [...P, 'name'])
    else setIn(o, [...P, 'name'], n)
  }
  if (tag !== undefined) {
    const t = String(tag ?? '').trim()
    if (t === (led.tag ?? '')) unsetIn(o, [...P, 'tag'])
    else setIn(o, [...P, 'tag'], t || null)
  }
  return o
}

/** 改图的标题：和自动底图一样或清空 = 删掉 */
export function setTitle(ov, title, ctx) {
  const o = clone(ov), t = String(title ?? '').trim()
  if (!t || t === (ctx?.auto?.title ?? '')) unsetIn(o, ['title'])
  else o.title = t
  return o
}

/** 打开时从哪份改起（§3.6）：草稿 → 已发布的改动层 → 空改动层；任一份是 full（整份导入）就不能编辑。
 *  draft：GET …/twin/draft 的返回（draft_rev 一律用它的，状态接口的只用来显示）；published：{ mode, content } | null */
export const opened = (v) => { const o = clone(v); if (isManual(o) && Array.isArray(o.topology.pipes)) o.topology.pipes = withIds(o.topology.pipes); return o }   // 每根管道都有固定编号，选中、删、走线才指得准
export function openOverlay(draft, published) {
  const rev = draft?.draft_rev ?? 0
  if (draft?.content) {
    if (draft.mode !== 'overlay' || draft.content.schema !== OVERLAY_SCHEMA) return { editable: false, reason: 'full', draft_rev: rev }
    return { editable: true, from: 'draft', overlay: opened(draft.content), draft_rev: rev }
  }
  if (published?.content) {
    if (published.mode !== 'overlay' || published.content.schema !== OVERLAY_SCHEMA) return { editable: false, reason: 'full', draft_rev: rev }
    return { editable: true, from: 'published', overlay: opened(published.content), draft_rev: rev }
  }
  return { editable: true, from: 'empty', overlay: emptyOverlay(), draft_rev: rev }
}

export { sameOverlay }
export const overlayBytes = (ov) => new TextEncoder().encode(JSON.stringify(ov)).length

/** 底图没给坐标、改动层也没摆过、却排在了「未摆放」行的设备（同 api_admin_twin._evaluate 的 new_device） */
export function unplacedIds(layout, ov, ctx) {
  const pinned = pinnedOf(ov), base = baseXY(ctx), placed = obj(layout?.view2d?.nodes)
  return (layout?.devices || []).filter((d) => d.id in placed && !(d.id in pinned) && !(d.id in base)).map((d) => d.id)
}

/** 改动层自带的底图（手画图转来的，编辑器设计 §4.10）：一份 schema 2 文档；没有 → null（底图是自动的）。同 twin_store.hand */
export const handOf = (ov) => (isObj(ov?.base) && ov.base.schema === 'newco.twin.site/2' && Array.isArray(ov.base.assets) ? ov.base : null)
/** compile_site：2D 供电虚线，交流供电链路上「数据设备 → 数据设备」（中间经过的插座、端子等部件折叠掉） */
function signalsOf(lay) {
  const part = new Map(lay.devices.map((d) => [d.id, d.type === 'part'])), adj = new Map(), out = []
  for (const e of arr(lay.topology?.power)) if ((e.kind ?? 'ac') === 'ac') adj.set(e.from, [...(adj.get(e.from) || []), e.to])
  for (const s of adj.keys()) {
    if (part.get(s)) continue
    const stack = [...adj.get(s)], seen = new Set()
    while (stack.length) {
      const n = stack.pop()
      if (seen.has(n)) continue
      seen.add(n)
      if (part.get(n)) stack.push(...(adj.get(n) || [])); else if (n !== s) out.push([s, n])
    }
  }
  return out
}
/** 手画图里隐藏设备（twin_store._with_parts、_forget）：跟着宿主的内含件、部件一起隐藏（加进 hidden），指向它们的供电、总线、挂载、线缆、分镜拿掉 */
function hideInHand(lay, hidden, written) {
  const place = obj(lay.scene?.place), on = (v) => hidden.has(v)
  for (let more = true; more;) {
    more = false
    for (const d of lay.devices) if (!on(d.id) && ((d.model3d === null && on(d.part_of)) || (d.type === 'part' && on(place[d.id]?.on)))) { hidden.add(d.id); more = true }
  }
  for (const d of lay.devices) for (const k of ['part_of', 'select', 'status_of']) if (on(d[k])) delete d[k]
  const t = lay.topology, s = lay.scene
  if (Array.isArray(t?.power)) t.power = t.power.filter((e) => !on(e.from) && !on(e.to))
  if (Array.isArray(t?.comm)) t.comm = t.comm.filter((b) => !on(b.master) && !on(b.via)).map((b) => ({ ...b, members: arr(b.members).filter((m) => !on(m)) }))
  if (written) lay.signals = arr(lay.signals).filter((x) => !x.some(on))   // 文件里写死的供电虚线；没写的按剩下的供电重算
  else if (Array.isArray(lay.signals)) lay.signals = signalsOf({ ...lay, devices: lay.devices.filter((d) => !on(d.id)) })
  if (isObj(s?.place)) s.place = Object.fromEntries(Object.entries(s.place).filter(([k, p]) => !on(k) && !on(p?.on)))
  if (Array.isArray(s?.cables)) s.cables = s.cables.filter((c) => !on(c.from) && !on(c.to))
  if (Array.isArray(s?.shots)) s.shots = s.shots.map((x) => ({ ...x, ...Object.fromEntries(['targets', 'show'].filter((k) => Array.isArray(x[k])).map((k) => [k, x[k].filter((v) => !on(v))])) })).filter((x) => !(Array.isArray(x.targets) && !x.targets.length))
}

/** 即时预览：把改动层合并到自动底图编译后的布局上（twin_store.apply 的 hide / patch 名称位号 / add / title / views.2d 的镜像）。
 *  add（F1 示意图元）：按模板定类型（types = { 模板: { type, label } }，默认内置表 library.SCHEMATIC_TYPES），没有读数。
 *  管道（F2）：自动时去掉连着隐藏设备的，隐藏的设备恰好一进一出、介质相同就把前后两台接起来（twin_store._bridge）；
 *  manual 时整套用改动层的 topology.pipes，接口不在模板里的、被后画的管占了的去掉（twin_store），再按 compile_site 的规则
 *  去掉重复 id、两端同一个口、介质不认识的，工艺连线按管道重算。
 *  绑点位（F4b）：改动层 bindings 合到 devices[].points（bind.mergeBindings）。换模板、压力带（F4c）：patch 的 template / band；
 *  模板清单没读到（types 里没有这个模板）时照旧画原来的 */
export function applyOverlay(auto, ov, types = SCHEMATIC_TYPES) {
  const lay = clone(auto)
  if (ov?.schema !== OVERLAY_SCHEMA) ov = {}
  const oa = obj(ov.assets)
  const ids = new Set(lay.devices.map((d) => d.id))
  const hidden = new Set(arr(oa.hide).filter((h) => typeof h === 'string' && ids.has(h))), hand = handOf(ov)
  if (hand && hidden.size) hideInHand(lay, hidden, 'signals' in hand)
  lay.devices = lay.devices.filter((d) => !hidden.has(d.id))
  hidden.forEach((h) => ids.delete(h))
  lay.links = arr(lay.links).filter((l) => !hidden.has(l[0]) && !hidden.has(l[1]))
  let relink = false
  const ovRoutes = isObj(obj(obj(ov.views)['2d']).pipes) ? clone(ov.views['2d'].pipes) : undefined
  if (Array.isArray(lay.topology?.pipes)) {
    const touch = (p) => hidden.has(p.a?.[0]) || hidden.has(p.b?.[0])
    const R = [[lay.view2d?.pipes, join2d], [ovRoutes, join2d], [lay.scene?.pipes, join3d]].filter(([r]) => isObj(r)), gone = lay.topology.pipes.filter(touch)
    const br = bridge(lay.topology.pipes, hidden, obj(ov.topology).pipes_mode === 'manual' ? [] : R)
    relink = br.n > 0
    if (hand) for (const [r] of obj(ov.topology).pipes_mode === 'manual' ? R.slice(-1) : R) for (const p of gone) delete r[p.id]
    lay.topology.pipes = br.pipes.filter((p) => !touch(p))
  }
  const byid = new Map(lay.devices.map((d) => [d.id, d])), swapped = new Set()
  for (const [k, p] of Object.entries(obj(oa.patch))) {
    if (!byid.has(k) || !isObj(p)) continue
    for (const f of ['name', 'tag']) {
      if (!(f in p)) continue
      if (p[f] === null) delete byid.get(k)[f]
      else byid.get(k)[f] = p[f]
    }
    if (p.band === null) delete byid.get(k).band
    else if (p.band !== undefined) byid.get(k).band = clone(p.band)
    if (typeof p.template === 'string' && p.template !== tplOf(byid.get(k)) && types?.[p.template]) { retype(byid.get(k), p.template, types); swapped.add(k) }
  }
  // 换了模板：自动的管道里接口对不上的去掉（twin_store 同样去掉；手画的在 manualMerge 里按模板判）
  if (swapped.size && Array.isArray(lay.topology?.pipes)) {
    const on = (e) => !swapped.has(e?.[0]) || templatePorts(byid.get(e[0])).includes(e[1]), n = lay.topology.pipes.length
    lay.topology.pipes = lay.topology.pipes.filter((p) => on(p.a) && on(p.b))
    if (lay.topology.pipes.length < n) relink = true
  }
  // add：同 twin_store.apply——没有 id、和底图（含隐藏的）同 id 的忽略；人加的节点没有设备行
  for (const a of arr(oa.add)) {
    if (!isObj(a) || typeof a.id !== 'string' || ids.has(a.id) || hidden.has(a.id)) continue
    const t = obj(types?.[a.template])
    const dev = { ...Object.fromEntries(['name', 'tag'].filter((k) => a[k] != null).map((k) => [k, a[k]])), id: a.id, type: t.type || 'sensor', template: a.template, type_label: t.label, points: {}, ...(a.band != null && { band: clone(a.band) }), ...(t.model && { model3d: clone(t.model) }) }
    if (t.type === 'part' || a.view === '3d') dev.view = '3d'
    lay.devices.push(dev); ids.add(a.id)
  }
  mergeBindings(lay.devices, ov.bindings, types)
  const ot = obj(ov.topology)
  if (ot.pipes_mode === 'manual') {
    const ends = (l) => new Map(arr(l?.topology?.pipes).map((p) => [p.id, String([p.a, p.b])])), was = ends(auto)
    manualMerge(lay, ot); relink = true
    const now = ends(lay)
    if (hand && isObj(lay.scene?.pipes)) lay.scene.pipes = Object.fromEntries(Object.entries(lay.scene.pipes).filter(([k]) => !was.has(k) || was.get(k) === now.get(k)))   // 3D 走线：管道没了、两头换了的不带
  }
  if (relink && !(hand && 'links' in hand && ot.pipes_mode !== 'manual')) lay.links = linksOf(lay)   // 文件里写死的连线照旧，管道归人管以后才按管道算
  if (typeof ov.title === 'string') lay.title = ov.title
  const ov2 = obj(obj(ov.views)['2d'])
  const b2d = obj(lay.view2d)
  const baseNodes = Object.fromEntries(Object.entries(obj(b2d.nodes)).filter(([k]) => ids.has(k)))
  const pinned = Object.fromEntries(Object.entries(obj(ov2.nodes)).filter(([k, p]) => ids.has(k) && isPos(p)))
  const v2d = Object.fromEntries(Object.entries(b2d).filter(([k]) => k !== 'nodes'))
  for (const k of ['size', 'pipes', 'labels', 'notes', 'areas']) if (k in ov2) v2d[k] = k === 'pipes' && ovRoutes ? ovRoutes : ov2[k]
  if (hand && ot.pipes_mode === 'manual' && !('pipes' in ov2)) delete v2d.pipes   // 归人管的手画图：走线只认改动层的（同 twin_store）
  if (ot.pipes_mode === 'manual' && isObj(v2d.pipes)) {   // 同 twin_store：没画出来的管道（连着隐藏设备…），走线也先不带
    const on = new Set(lay.topology.pipes.map((p) => p.id)), off = new Set(withIds(arr(ot.pipes)).filter(isObj).map((p) => p.id).filter((k) => !on.has(k)))
    v2d.pipes = Object.fromEntries(Object.entries(v2d.pipes).filter(([k]) => !off.has(k)))
  }
  if (hand && isObj(v2d.bars)) v2d.bars = Object.fromEntries(Object.entries(v2d.bars).filter(([k]) => ids.has(k)))
  const baseEnds = hand && ot.pipes_mode !== 'manual' && !('pipes' in ov2) && isObj(v2d.pipes) ? [...arr(auto.topology?.pipes), ...arr(lay.topology?.pipes)] : []   // 自动接通的「a+b」也算
  // 管道没归人管的手画图：存着的走线是固定坐标，一头的设备挪了就对不上，这根退回自动走线（接长母管的自动走不了，留着；同 twin_store）
  const went = (k) => pinned[k] && !sameAt(pinned[k], baseNodes[k])
  for (const p of baseEnds) if ([p.a[0], p.b[0]].some(went) && ![p.a[0], p.b[0]].some((k) => v2d.bars?.[k])) v2d.pipes = Object.fromEntries(Object.entries(v2d.pipes).filter(([k]) => k !== p.id))
  if (isObj(v2d.labels)) v2d.labels = Object.fromEntries(Object.entries(v2d.labels).filter(([k]) => ids.has(k)))
  if (Object.keys(pinned).length || Object.keys(baseNodes).length) {
    // 手画的坐标原样用、不避让，图幅也不因为它们撑大；只有后来补进来的、人加的排到「未摆放」行（手画图里本来就没坐标的照旧不画）
    const drawn = hand && new Set(hand.assets.map((a) => a?.id)), drew = !!Object.keys(obj(b2d.nodes)).length
    const flat = lay.devices.filter((d) => d.view !== '3d').map((d) => d.id)
    const nodes = hand ? place(flat.filter((k) => k in pinned || k in baseNodes || !drawn.has(k) || !drew), {}, { ...Object.fromEntries(Object.entries(baseNodes).filter(([, p]) => isPos(p))), ...pinned })
      : place(flat, baseNodes, pinned)
    const far = Object.entries(nodes).filter(([k, p]) => !hand || String(baseNodes[k]) !== String(p)).map(([, p]) => p), ps = far.length ? far : [[0, 0]]
    if (Object.keys(nodes).length) {
      v2d.nodes = nodes
      const [w, h] = isPos(v2d.size) && v2d.size.length === 2 ? v2d.size : [1400, 640]
      v2d.size = [Math.max(w, Math.max(...ps.map((p) => p[0])) + X0), Math.max(h, Math.max(...ps.map((p) => p[1])) + Y0)]
    }
  }
  if (Object.keys(v2d).length) lay.view2d = v2d
  else delete lay.view2d
  return lay
}

/** 换图元画法（twin_site.compile_site 按新模板重算的那几项）：类型、3D 模型、留下来的绑定和它们的名称单位 */
function retype(d, name, types) {
  const was = types[tplOf(d)], t = types[name], spec = (x, k) => x?.points?.find((p) => p.key === k)
  Object.assign(d, { template: name, type: t.type, type_label: t.label })
  if (t.model) d.model3d = clone(t.model)
  else if (t.model === null) d.model3d = null
  const keep = Object.entries(obj(d.points)).filter(([k]) => !t.points || t.extra || spec(t, k)), old = obj(d.values_meta)
  d.points = Object.fromEntries(keep)
  if ('has_points' in d) d.has_points = keep.length > 0
  // 原来模板里没有的测点（通用卡片），名称单位写在绑定里，跟着走
  const meta = Object.fromEntries(keep.map(([k]) => [k, { ...Object.fromEntries(['label', 'unit', 'dp', 'ma'].filter((f) => spec(t, k)?.[f] != null).map((f) => [f, spec(t, k)[f]])), ...(was?.points && !spec(was, k) && old[k]) }]))
  if (keep.length && META_TYPES.has(t.type)) d.values_meta = meta
  else delete d.values_meta
}

/** twin_store._place：人摆过的原样；其余用底图坐标，和已占的重叠就沿同一行往右挪；底图没坐标的放到最下面一行 */
function place(order, base, pinned) {
  const out = Object.fromEntries(Object.entries(pinned).map(([k, v]) => [k, [...v]]))
  const free = (x, y) => {
    while (Object.values(out).some((p) => Math.abs(x - p[0]) < NODE_W && Math.abs(y - p[1]) < NODE_H)) x += STEP_X
    return x
  }
  const later = []
  for (const k of order) {
    if (k in out) continue
    if (!isPos(base[k])) { later.push(k); continue }
    const [x, y, ...rest] = base[k]
    out[k] = [free(x, y), y, ...rest]
  }
  if (later.length) {
    const ys = Object.values(out).map((p) => p[1])
    const y = (ys.length ? Math.max(...ys) : Y0 - STEP_Y) + STEP_Y
    let x = X0
    for (const k of later) { x = free(x, y); out[k] = [x, y] }
  }
  return out
}

// ---------------- F1：示意图元、多选（编辑器设计 §4.3、§4.5、§4.6） ----------------
const ADD = ['assets', 'add']
/** 改动层里加的示意图元（assets.add 里像样的项） */
export const addedOf = (ov) => arr(getIn(ov, ADD)).filter((a) => isObj(a) && typeof a.id === 'string')
export const isAdded = (ov, id) => addedOf(ov).some((a) => a.id === id)

/** 加一个示意图元：assets.add 加 { id, template, name(, tag) }，坐标进 views.2d.nodes。底图不带坐标、还没固化的站先固化（同 moveNode），
 *  一次调用一份新状态（撤销栈里一步） */
export function addElement(ov, { id, template, name, tag }, [x, y], ctx) {
  const o = needsFreeze(ov, ctx) ? freezeNodes(ov, ctx) : clone(ov)
  const item = { id, template, name, ...(tag ? { tag } : {}) }
  const add = getIn(o, ADD)
  if (Array.isArray(add)) add.push(item)
  else setIn(o, ADD, [item])
  setIn(o, [...NODES, id], [Math.round(x), Math.round(y)])
  return o
}

/** 删示意图元（真删除，§4.3）：从 assets.add、views.2d.nodes、assets.patch、bindings、views.2d.labels / bars、views.3d.place 里拿掉，
 *  连着它的管道（topology.pipes 的 from / to 指向它）一起删，那几根管道的走线（views.2d.pipes、views.3d.pipes）也删。
 *  不是改动层加的（本站设备）不动：本站设备只能隐藏 */
export function deleteElement(ov, id) {
  const o = clone(ov)
  if (!isAdded(o, id)) return o
  const left = arr(getIn(o, ADD)).filter((a) => !(isObj(a) && a.id === id))
  if (left.length) setIn(o, ADD, left)
  else unsetIn(o, ADD)
  for (const path of [NODES, ['assets', 'patch'], ['bindings'], ['views', '2d', 'labels'], ['views', '2d', 'bars'], AUTO, ['views', '3d', 'place']]) unsetIn(o, [...path, id])
  // 3D 里放在它上面的（place.X.on === id）：位置是相对它的，它没了就一起拿掉，回到自动摆放（留着服务端会忽略并报 overlay_orphan）
  const P = getIn(o, ['views', '3d', 'place'])
  if (isObj(P)) for (const [k, v] of Object.entries(P)) if (isObj(v) && v.on === id) unsetIn(o, ['views', '3d', 'place', k])
  const pipes = getIn(o, ['topology', 'pipes'])
  // F2：人管的管道里它恰好串在两根管中间（一进一出）→ 两段并回一根（§4.2「把图元串进管道」反过来）
  const tpl = addedOf(ov).find((a) => a.id === id)?.template
  const m = isManual(o) && Array.isArray(pipes) ? mergeThrough(pipes.filter(isObj), { id, template: tpl }) : null
  if (m) {
    o.topology.pipes = pipes.filter((p) => p !== m.gone[1]).map((p) => (p === m.gone[0] ? m.keep : p))
    dropRoutes(o, m.gone.map((p) => p.id).filter((k) => typeof k === 'string'))
  } else if (Array.isArray(pipes)) {
    const end = (e) => (typeof e === 'string' ? e.split(':')[0] : null)
    const gone = pipes.filter((p) => isObj(p) && (end(p.from) === id || end(p.to) === id))
    if (gone.length) {
      o.topology.pipes = pipes.filter((p) => !gone.includes(p))
      for (const p of gone) if (typeof p.id === 'string') { unsetIn(o, ['views', '2d', 'pipes', p.id]); unsetIn(o, ['views', '3d', 'pipes', p.id]) }
    }
  }
  return o
}

/** ⌘D 再来一个同样的示意图元：同模板，新 id、新名字，放在 at（调用方挑空位）。位号不带（位号该是唯一的） */
export function duplicateElement(ov, id, newId, name, at, ctx) {
  const src = addedOf(ov).find((a) => a.id === id)
  if (!src) return clone(ov)
  const o = addElement(ov, { id: newId, template: src.template, name }, at, ctx), r = rotOf(getIn(ov, [...NODES, id])), to = getIn(o, [...NODES, newId])
  if (r && isPos(to)) setIn(o, [...NODES, newId], [to[0], to[1], r])   // 朝向也带上
  return o
}

/** 改示意图元的名称 / 位号：直接改 assets.add 里那一项（patch 在 add 之前合并，指不到人加的节点）。名称清空不改；位号清空 = 去掉 */
export function renameElement(ov, id, { name, tag } = {}) {
  const o = clone(ov), a = addedOf(o).find((x) => x.id === id)
  if (!a) return o
  if (name !== undefined && String(name ?? '').trim()) a.name = String(name).trim()
  if (tag !== undefined) { const t = String(tag ?? '').trim(); if (t) a.tag = t; else delete a.tag }
  return o
}

/** 一次挪好几台（多选拖动、方向键、对齐、等距）：moves = { id: [x, y] }。先固化（要的话）再逐台同 moveNode，撤销栈里一步 */
export function moveNodes(ov, moves, ctx) {
  let o = needsFreeze(ov, ctx) && Object.keys(moves).length ? freezeNodes(ov, ctx) : clone(ov)
  for (const [id, xy] of Object.entries(moves)) o = moveNode(o, id, xy, { ...ctx, freeze: () => ({}) })
  return o
}

/** 画布变大（§4.6）：东西放到离图幅右边 / 下边不到 margin 时，把 views.2d.size 加大到再留出 grow。
 *  size = 改动层的 → 底图的 → 1400 × 640（同 twin_store）。ids：这次放的那几台（只看它们，别的不管）；坐标从改动层取 */
export function growSize(ov, ids, ctx, { margin = 160, grow = 200 } = {}) {
  const nodes = pinnedOf(ov), cur = getIn(ov, ['views', '2d', 'size']), base = ctx?.auto?.view2d?.size
  const [w, h] = isPos(cur) && cur.length === 2 ? cur : isPos(base) && base.length === 2 ? base : [1400, 640]
  const ps = ids.map((id) => nodes[id]).filter(isPos)
  if (!ps.length) return ov
  const up = (v) => Math.ceil(v / 20) * 20
  const nw = Math.max(...ps.map((p) => p[0])) + margin > w ? up(Math.max(...ps.map((p) => p[0])) + margin + grow) : w
  const nh = Math.max(...ps.map((p) => p[1])) + margin > h ? up(Math.max(...ps.map((p) => p[1])) + margin + grow) : h
  if (nw === w && nh === h) return ov
  const o = clone(ov)
  setIn(o, ['views', '2d', 'size'], [nw, nh])
  return o
}

// ---------------- F2：管道（编辑器设计 §4.2、§4.6） ----------------
// 管道归谁管：改动层没有 topology.pipes_mode = "manual" 时跟着自动底图（隐藏设备时自动接通，twin_store._bridge）；
// 第一次动管道（画、删、改介质、对调）时 takeover 把图上现在的全部管道（id 不变）抄进 topology.pipes，之后整套由人管。
// 管道在改动层里是 { id, from: "节点:接口", to: "节点:接口", medium(, kind…) }，编译后的布局里多了 a / b = [节点, 接口]。
const TOPO = ['topology']
export const PIPE_KINDS = ['internal', 'direct', 'nipple', 'hose', 'pipe']   // twin_site.PIPE_KINDS
const ref = (id, p) => `${id}:${p}`
/** "节点:接口" → [节点, 接口]；不是这个样子 → null */
export const endOf = (e) => (typeof e === 'string' && e.includes(':') ? [e.slice(0, e.indexOf(':')), e.slice(e.indexOf(':') + 1)] : null)
export const isManual = (ov) => getIn(ov, [...TOPO, 'pipes_mode']) === 'manual'
export const manualPipes = (ov) => arr(getIn(ov, [...TOPO, 'pipes'])).filter(isObj)

/** twin_store._join2d：两段走线首尾相接，去掉重复点和同一直线上同向的中间点；格式不对 → null */
function join2d(a, b) {
  if (![a, b].every((r) => Array.isArray(r) && r.length && r.every((q) => isPos(q) && q.length === 2))) return null
  const pts = []
  for (const q of [...a, ...b]) {
    if (pts.length && q[0] === pts.at(-1)[0] && q[1] === pts.at(-1)[1]) continue
    while (pts.length >= 2) {
      const [[x0, y0], [x1, y1]] = pts.slice(-2)
      if (!((x1 - x0) * (q[1] - y1) === (y1 - y0) * (q[0] - x1) && (x1 - x0) * (q[0] - x1) + (y1 - y0) * (q[1] - y1) > 0)) break
      pts.pop()
    }
    pts.push([...q])
  }
  return pts.length >= 2 ? pts : null
}
/** twin_store._join3d：via 两段都有就接起来，其它键两根一样才留 */
function join3d(a, b) {
  if (!isObj(a) || !isObj(b)) return null
  const j = Object.fromEntries(Object.entries(a).filter(([k, v]) => k !== 'via' && sameOverlay(v ?? null, b[k] ?? null)))
  if (Array.isArray(a.via) && Array.isArray(b.via)) j.via = [...a.via, ...b.via]
  return Object.keys(j).length ? j : null
}
/** twin_store._bridge 的镜像（编译后的管道，a / b 是 [节点, 接口]）：隐藏的节点恰好一进一出、介质相同、前后不是同一台 →
 *  routes：[[走线表, 拼接函数]]，两根都有走线时拼成新管道的，旧的拿掉（就地改）。
 *  两根换成一根，id = 两根的 id 用「+」连起来，只带 id / from / to / medium（kind 两根相同才留）。返回 { pipes, n: 接了几处 } */
function bridge(pipes, hidden, routes = []) {
  let out = [...pipes], n = 0
  const node = (e) => (Array.isArray(e) ? e[0] : null)
  for (const h of [...hidden].sort()) {
    const near = out.filter((p) => node(p.a) === h || node(p.b) === h)
    const ins = near.filter((p) => node(p.b) === h && node(p.a) !== h), outs = near.filter((p) => node(p.a) === h && node(p.b) !== h)
    if (near.length !== 2 || ins.length !== 1 || outs.length !== 1) continue
    const [a, b] = [ins[0], outs[0]]
    if (a.medium !== b.medium || node(a.a) === node(b.b)) continue
    const p = { id: `${a.id}+${b.id}`, from: ref(...a.a), to: ref(...b.b), ...(a.medium != null && { medium: a.medium }), kind: a.kind != null && a.kind === b.kind ? a.kind : 'pipe', a: [...a.a], b: [...b.b], pa: [...(a.pa || a.a)], pb: [...(b.pb || b.b)] }
    for (const [r, join] of routes) {
      const j = r[a.id] !== undefined && r[b.id] !== undefined ? join(r[a.id], r[b.id]) : null
      delete r[a.id]; delete r[b.id]
      if (j) r[p.id] = j
    }
    out = out.filter((x) => x !== b).map((x) => (x === a ? p : x)); n++
  }
  return { pipes: out, n }
}
/** compile_site：工艺连线按管道算（两端不是同一台、不是部件，同一对只留一条） */
function linksOf(lay) {
  const part = new Set(lay.devices.filter((d) => d.type === 'part').map((d) => d.id)), seen = new Set(), out = []
  for (const p of arr(lay.topology?.pipes)) {
    const [x, y] = [p.a?.[0], p.b?.[0]], k = `${x}>${y}`
    if (p.bypass && (p.medium ?? 'air') === 'air') continue   // 压缩空气的旁通不进工艺连线（同后端 compile_site）
    if (x !== y && !part.has(x) && !part.has(y) && !seen.has(k)) { seen.add(k); out.push([x, y]) }
  }
  return out
}
/** 一台设备服务端认的接口：模板接口，资产收窄过（patch 的 ports > 改动层加的那一项的 ports > 底图的 ports）就取交集（同 twin_store.port_ok） */
export function allowedPorts(dev, ov, own) {
  if (!dev) return []
  const tp = templatePorts(dev), add = addedOf(ov).find((a) => a.id === dev.id), pt = getIn(ov, ['assets', 'patch', dev.id, 'ports'])
  const mine = add ? add.ports : pt === null ? null : Array.isArray(pt) ? pt : own?.[dev.id]   // null：换过模板，底图按原模板收窄的不作数
  return Array.isArray(mine) ? tp.filter((p) => mine.includes(p)) : tp
}
/** 同一个接口被两根管占着：留后画的（同 twin_store） */
function lastWins(pipes) {
  const taken = new Set()
  return pipes.filter(isObj).reverse().filter((p) => { if (taken.has(p.from) || taken.has(p.to)) return false; taken.add(p.from); taken.add(p.to); return true }).reverse()
}
/** 没写 id 的管道（手写导入的）按原来的位置补 p1、p2…：先补再去断管，编号才不会因为少了一根就往前串；
 *  和别的管道写明的 id 撞了就在后面加「_」。id 是数组、对象的整根不要（同 twin_store.pipe_ids） */
function withIds(pipes) {
  const taken = new Set(pipes.filter(isObj).map((p) => p.id).filter((k) => typeof k === 'string'))
  return pipes.filter((p) => !isObj(p) || !p.id || typeof p.id !== 'object').map((p) => {
    if (!isObj(p) || p.id) return p
    let id = `p${pipes.indexOf(p) + 1}`
    while (taken.has(id)) id += '_'
    taken.add(id)
    return { ...p, id }
  })
}
function manualMerge(lay, ot) {
  const byid = new Map(lay.devices.map((d) => [d.id, d])), ok = []
  const end = (e) => { const m = endOf(e), d = m && byid.get(m[0]); return !!d && hasPort(d, m[1]) }
  ok.push(...lastWins(withIds(arr(ot.pipes)).filter((p) => isObj(p) && end(p.from) && end(p.to))))   // twin_store：一端的节点或接口图上没有、接口被后画的管占了 → 去掉
  // 3D 用的实际接口 pa / pb（compile_site 的 physical）：一体机内含件的口落在宿主身上，从底图编译好的管道里认；认不出的就是它自己。少了这两个 3D 预览会报错
  const phys = new Map(arr(lay.topology?.pipes).flatMap((p) => [[p.a, p.pa], [p.b, p.pb]]).filter(([e, q]) => e && q).map(([e, q]) => [e.join(':'), q]))
  const pids = new Set(), used = new Set(), pipes = []
  ok.forEach((p, i) => {   // compile_site：重复 id、同一个口、kind / medium 不认识、一个口接两根（先到先得）都不画
    const pid = p.id || `p${i + 1}`, a = endOf(p.from), b = endOf(p.to), kind = p.kind ?? 'pipe'
    if (pids.has(pid)) return
    pids.add(pid)
    if ((a[0] === b[0] && a[1] === b[1]) || !PIPE_KINDS.includes(kind) || used.has(p.from) || used.has(p.to) || (p.medium != null && !(p.medium in MEDIA))) return
    used.add(p.from); used.add(p.to)
    pipes.push({ ...p, id: pid, a, b, pa: phys.get(p.from) || a, pb: phys.get(p.to) || b, kind })
  })
  lay.topology = { ...obj(lay.topology), pipes, pipes_mode: 'manual' }   // 同 compile_site：routes2D 看它决定按接口走线
}

/** 图上现在的管道 → 改动层格式（id 不变）。编译后的布局有 topology.pipes 就用它；旧布局只有工艺连线 links（看板模拟数据）时
 *  按连线补：id = 「上游>下游」，接口挑两端第一个空着的出口 / 进口 */
export function currentPipes(layout) {
  const pipes = arr(layout?.topology?.pipes).filter((p) => isObj(p) && Array.isArray(p.a) && Array.isArray(p.b))
  if (pipes.length || !arr(layout?.links).length) {
    return pipes.map(({ a, b, pa, pb, kind, ...rest }) => ({ ...rest, from: ref(...a), to: ref(...b), ...(kind && kind !== 'pipe' && { kind }) }))
  }
  const devs = new Map((layout.devices || []).map((d) => [d.id, d])), used = new Set(), out = []
  for (const [a, b] of layout.links) {
    const da = devs.get(a), db = devs.get(b)
    const pa = da && templatePorts(da).find((p) => portSide(da, p) === 'out' && !used.has(ref(a, p)))
    const pb = db && templatePorts(db).find((p) => portSide(db, p) === 'in' && !used.has(ref(b, p)))
    if (!pa || !pb) continue
    used.add(ref(a, pa)); used.add(ref(b, pb))
    out.push({ id: `${a}>${b}`, from: ref(a, pa), to: ref(b, pb), medium: 'air' })
  }
  return out
}
/** 现在在用的管道（改动层格式）：人管的用改动层的，自动的按图上现在的 */
export const pipesNow = (ov, layout) => (isManual(ov) ? manualPipes(ov) : currentPipes(layout))
const touches = (p, id) => endOf(p.from)?.[0] === id || endOf(p.to)?.[0] === id
const hiddenOf = (ov) => new Set(arr(getIn(ov, ['assets', 'hide'])).filter((h) => typeof h === 'string'))
/** 两头都还在图上的管道：占接口的只有它们。连着隐藏设备的（先不画、恢复后回来）、连着已经没了的设备的不占 */
export function livePipes(ov, layout) {
  const devs = new Map(arr(layout?.devices).map((d) => [d.id, d]))
  const on = (e) => { const m = endOf(e), d = m && devs.get(m[0]); return !!d && hasPort(d, m[1]) }
  return lastWins(pipesNow(ov, layout).filter((p) => on(p.from) && on(p.to)))
}
/** 画不出来的管道：人管的管道里有一头的设备、接口已经没了（设备清单里删了、换了模板），或者接口被后画的管占了。连着隐藏设备的不算；
 *  auto（自动底图）给了：隐藏之后又从清单里删掉的设备不算隐藏（同 twin_store） */
export function brokenPipes(ov, layout, auto) {
  if (!isManual(ov)) return []
  const known = auto && new Set(arr(auto.devices).map((d) => d.id)), hid = new Set([...hiddenOf(ov)].filter((h) => !known || known.has(h))), live = new Set(livePipes(ov, layout))
  return manualPipes(ov).filter((p) => !live.has(p) && ![p.from, p.to].some((e) => hid.has(endOf(e)?.[0])))
}
/** 清掉断头管道（连同手工走线） */
export function dropBroken(ov, layout, auto) {
  const o = clone(ov), bad = new Set(brokenPipes(o, layout, auto))
  if (!bad.size) return o
  o.topology.pipes = o.topology.pipes.filter((p) => !bad.has(p))
  dropRoutes(o, [...bad].map((p) => p.id).filter((k) => typeof k === 'string'))
  return o
}
/** 已经接了管的接口 "节点:接口" */
export const usedPorts = (pipes) => new Set(pipes.flatMap((p) => [p.from, p.to]).filter((e) => typeof e === 'string'))

/** 第一次动管道：pipes_mode = manual，图上现在的全部管道（id 不变）抄进 topology.pipes；已经是人管的原样返回（复制一份）。
 *  auto（自动底图）给了：连着隐藏设备的那几根也抄进来（先不画），恢复它时管道才回得来 */
export function takeover(ov, layout, auto) {
  const o = clone(ov)
  if (isManual(o)) return o
  setIn(o, [...TOPO, 'pipes_mode'], 'manual')
  const now = currentPipes(layout), ids = new Set(now.map((p) => p.id)), hid = hiddenOf(o)
  // 手画图里存着的走线一起接过来：归人管以后只认改动层的走线，不抄就全退回自动走线了
  // 一头已经挪走的（接长母管的，没归人管时留着旧线）不抄：归人管以后能按母管重新走
  const N = obj(layout?.view2d?.nodes), N0 = obj(getIn(handOf(o), NODES)), off = (e) => { const k = endOf(e)[0]; return !layout?.view2d?.bars?.[k] && !!N0[k] && !!N[k] && !sameAt(N0[k], N[k]) }
  const went = new Set(now.filter((p) => off(p.from) || off(p.to)).map((p) => p.id)), drawn = Object.fromEntries(Object.entries(obj(layout?.view2d?.pipes)).filter(([k]) => !went.has(k)))
  if (handOf(o) && Object.keys(drawn).length && !getIn(o, ROUTES)) setIn(o, ROUTES, clone(drawn))
  o.topology.pipes = hid.size && auto ? [...now, ...currentPipes(auto).filter((p) => !ids.has(p.id) && [p.from, p.to].some((e) => hid.has(endOf(e)[0])))] : now
  return o
}

/** 能不能连：from / to = { id, port }。不能 → { ok: false, why }：missing 设备不在图上；port 不是这台模板的接口；self 同一台；used 接口已经接了管 */
export function canConnect(ov, layout, from, to) {
  const dev = (id) => layout?.devices?.find((d) => d.id === id && d.view !== '3d')
  for (const e of [from, to]) {
    const d = dev(e?.id)
    if (!d) return { ok: false, why: 'missing' }
    if (!templatePorts(d).includes(e.port)) return { ok: false, why: 'port' }
  }
  if (from.id === to.id) return { ok: false, why: 'self' }
  const used = usedPorts(livePipes(ov, layout))
  if (used.has(ref(from.id, from.port)) || used.has(ref(to.id, to.port))) return { ok: false, why: 'used' }
  return { ok: true }
}
/** 接口用到了资产收窄掉的口（自动底图的总管只给 [a, b]，接第二个车间要 b2）：把这个口加回 ports（assets.patch / assets.add 那一项） */
function widen(o, dev, port, own) {
  if (allowedPorts(dev, o, own).includes(port)) return
  const tp = templatePorts(dev), add = addedOf(o).find((a) => a.id === dev.id)
  if (add) { add.ports = tp.filter((p) => p === port || add.ports.includes(p)); return }
  const cur = allowedPorts(dev, o, own)
  setIn(o, ['assets', 'patch', dev.id, 'ports'], tp.filter((p) => p === port || cur.includes(p)))
}
/** 画一根管：{ id, from: { id, port }, to: { id, port }, medium }。先接管（要的话），再加进 topology.pipes；连不上原样返回（复制一份）。
 *  own：同 applyOverlay（接口被收窄掉的要加回去） */
export function connectPipe(ov, layout, { id, from, to, medium = 'air' }, own) {
  const o = takeover(ov, layout)
  if (!canConnect(o, layout, from, to).ok) return clone(ov)
  o.topology.pipes.push({ id, from: ref(from.id, from.port), to: ref(to.id, to.port), medium })
  for (const e of [from, to]) widen(o, layout.devices.find((d) => d.id === e.id), e.port, own)
  return o
}
const dropRoutes = (o, ids) => { for (const k of ids) { unsetIn(o, ['views', '2d', 'pipes', k]); unsetIn(o, ['views', '3d', 'pipes', k]) } }
/** 新管道的 id：p- + 8 位小写字母数字，不和 taken（现在的管道 id）撞 */
export function newPipeId(taken, rand = Math.random) {
  const has = taken instanceof Set ? (x) => taken.has(x) : (x) => taken.includes(x), A = 'abcdefghijklmnopqrstuvwxyz0123456789'
  for (let i = 0; i < 1000; i++) {
    let s = 'p-'
    for (let k = 0; k < 8; k++) s += A[Math.floor(rand() * A.length) % A.length]
    if (!has(s)) return s
  }
  throw new Error('生成不出不重复的 id')
}
/** 删一根管（连同它的手工走线） */
export function deletePipe(ov, layout, id) {
  const o = takeover(ov, layout)
  o.topology.pipes = o.topology.pipes.filter((p) => p.id !== id)
  dropRoutes(o, [id])
  return o
}
/** 对调流向：from 和 to 互换；手工走线跟着倒过来 */
export function swapPipe(ov, layout, id) {
  const o = takeover(ov, layout), p = o.topology.pipes.find((x) => x.id === id)
  if (!p) return o
  ;[p.from, p.to] = [p.to, p.from]
  const r = getIn(o, ['views', '2d', 'pipes', id])
  if (Array.isArray(r)) r.reverse()
  return o
}
// ---------------- F3：拐点（编辑器设计 §4.2「走线」；几何在 bends.js） ----------------
/** 一根管（改动层格式）两头的接口在图上的位置 [起点, 终点]；算不出的、画成长母管（bars）的是 null。N：坐标 */
function portsAt(ov, p, layout, N) {
  const look = layout && autoLook(layout), bars = { ...obj(layout?.view2d?.bars), ...obj(getIn(ov, ['views', '2d', 'bars'])) }   // 自动底图合并出来的不带 bars，看改动层；手画的底图自己带
  return [p.from, p.to].map((e) => {
    const m = endOf(e), d = m && arr(layout?.devices).find((x) => x.id === m[0]), o = d && isPos(N[m[0]]) && !bars[m[0]] && portOffset(d, m[1], box2D(d, look, N[m[0]]))
    return o ? [N[m[0]][0] + o[0], N[m[0]][1] + o[1]] : null
  })
}
export const routesOf = (ov) => obj(getIn(ov, ROUTES))
/** 存 / 删（pts = null：回到自动走线）一根管的手工走线。折线是固定坐标，所以两头的设备也得是固定坐标：
 *  空压站没固化的先整张固化（同 moveNode）；底图带坐标的站（冷站）把两头那两台写进 views.2d.nodes，免得加减设备后底图网格挪了、线和设备脱开 */
export function setRoute(ov, id, pts, ctx) {
  let o = clone(ov)
  if (!pts) { unsetIn(o, [...ROUTES, id]); return o }
  if (needsFreeze(o, ctx)) o = freezeNodes(o, ctx)
  const p = manualPipes(o).find((x) => x.id === id)
  if (!p) return o   // 管道已经没了
  // 自动走线绕行时从图元外框边上起笔：存下来之前把两头接到接口上，不然线头和图元之间一直留一段空
  // 只补横向差的那一截：线头和接口一样高、横着出线。接口在出线的反方向（从设备另一边绕出去的）不接，不然线会横穿设备
  const N = { ...obj(ctx?.layout?.view2d?.nodes), ...pinnedOf(o) }, at = portsAt(o, p, ctx?.layout, N), mid = [p.from, p.to].map((e) => N[endOf(e)?.[0]]?.[0])
  const gap = (i, q, n) => { const e = at[i], s = Math.sign(n[0] - q[0]); return e && s && n[1] === q[1] && Math.abs(e[1] - q[1]) <= 1 && (e[0] - mid[i]) * s > 0 ? [e[0] - q[0], 0] : [0, 0] }
  pts = followEnds(pts, gap(0, pts[0], pts[1]), gap(1, pts[pts.length - 1], pts[pts.length - 2])) || pts
  const a = pts[0], z = pts[pts.length - 1], r = (v, k) => (v === a[k] || v === z[k] ? v : Math.round(v))   // 自动走线的中点可能带半像素；和接口对齐的不动
  setIn(o, [...ROUTES, id], pts.map((q) => [r(q[0], 0), r(q[1], 1)]))
  return pinEnds(o, obj(ctx?.layout?.view2d?.nodes))
}
/** 有手工走线的管道，两头的设备都写上固定坐标（N：图上现在的坐标）：挪回原位、「回到自动位置」会删掉那一项，线就靠不住了 */
function pinEnds(o, N) {
  const R = routesOf(o)
  for (const p of manualPipes(o)) if (R[p.id]) for (const e of [endOf(p.from)?.[0], endOf(p.to)?.[0]]) if (e && isPos(N[e]) && !getIn(o, [...NODES, e])) setIn(o, [...NODES, e], [...N[e]])
  return o
}
/** 设备挪了：存了折线的管道跟着走（bends.followPipes）。before / after：挪之前、之后图上的坐标。返回 { overlay, lost: 保不住、退回自动的管道 id } */
export function followRoutes(ov, before, after, layout) {
  if (!isManual(ov) || !Object.keys(routesOf(ov)).length) return { overlay: ov, lost: [] }
  // 管道已经不在的走线清掉（恢复设备时换回原来两根、串图元时让位…），免得服务端一直报「走线不是拓扑里的管路」
  const all = new Set(manualPipes(ov).map((p) => p.id)), dead = Object.keys(routesOf(ov)).filter((k) => !all.has(k))
  ov = pinEnds(clone(ov), after)
  dropRoutes(ov, dead)
  const R = routesOf(ov)
  const ends = Object.fromEntries(manualPipes(ov).map((p) => [p.id, [endOf(p.from)?.[0], endOf(p.to)?.[0]]]))
  const r = followPipes(R, ends, before, after)
  // 刚恢复到图上的设备：没有「挪之前」可比，直接看线头还在不在接口上
  const fresh = Object.keys(r.pipes).filter((k) => ends[k]?.some((e) => e && after[e] && !before[e]))
  if (fresh.length && layout) {
    const free = new Map(routes2D({ ...layout, view2d: { ...layout.view2d, nodes: after, pipes: {} } }).map((x) => [x.p.id, x.pts]))
    const near = (a, b) => Math.abs(a[0] - b[0]) <= 1 && Math.abs(a[1] - b[1]) <= 1
    for (const k of fresh) {   // 线头在接口上，或者在自动走线现在起笔的地方，都算没脱开
      const f = free.get(k), p = r.pipes[k], at = portsAt(ov, manualPipes(ov).find((x) => x.id === k), layout, after), ok = (q, i) => [at[i], f[i ? f.length - 1 : 0]].some((e) => e && near(e, q))
      if (f && !(ok(p[0], 0) && ok(p[p.length - 1], 1))) { delete r.pipes[k]; r.lost.push(k) }
    }
  }
  if (!r.lost.length && Object.keys(R).every((k) => r.pipes[k] === R[k])) return { overlay: ov, lost: [] }
  const o = clone(ov)
  for (const k of r.lost) unsetIn(o, [...ROUTES, k])
  for (const [k, p] of Object.entries(r.pipes)) setIn(o, [...ROUTES, k], p)
  return { overlay: o, lost: r.lost }
}
/** 改介质（MEDIA 里的键） */
export function setPipeMedium(ov, layout, id, medium) {
  const o = takeover(ov, layout), p = o.topology.pipes.find((x) => x.id === id)
  if (p && medium in MEDIA) p.medium = medium
  return o
}
/** 标成旁通（常闭，画细虚线、不算气流）/ 取消 */
export function setPipeBypass(ov, layout, id, on) {
  const o = takeover(ov, layout), p = o.topology.pipes.find((x) => x.id === id)
  if (p) { if (on) p.bypass = true; else delete p.bypass }
  return o
}
/** 把管道交还自动：topology 整段删掉、views.2d.pipes 删掉；手画时加宽过的接口（assets.patch.ports，widen 写的数组；null 是换模板写的，留着）也收回，免得和自动管道抢口、误报没接 */
export function giveBackPipes(ov) {
  const o = clone(ov)
  delete o.topology
  unsetIn(o, ['views', '2d', 'pipes'])
  for (const id of Object.keys(obj(getIn(o, ['assets', 'patch'])))) if (Array.isArray(getIn(o, ['assets', 'patch', id, 'ports']))) unsetIn(o, ['assets', 'patch', id, 'ports'])
  return o
}
/** 把一进一出的图元串进管道：这根管断成两段，前一段 id 不变、接到图元的进口，后一段（newId）从图元的出口接到原来的终点；
 *  介质、kind 照旧。dev：图元（要模板），不是一进一出、管道不在、图元的口已经接了管 → 原样（复制一份） */
export function splitPipe(ov, layout, pipeId, dev, newId) {
  const o = takeover(ov, layout), inl = inlinePorts(dev)
  let i = o.topology.pipes.findIndex((p) => p.id === pipeId)
  if (!inl || i < 0) return o
  const live = new Set(livePipes(o, layout).map((p) => p.id)), at = o.topology.pipes[i]
  o.topology.pipes = o.topology.pipes.filter((p) => p === at || !touches(p, dev.id) || live.has(p.id))   // 它身上连着隐藏设备的旧管道让位
  i = o.topology.pipes.indexOf(at)
  const used = usedPorts(o.topology.pipes)
  if (used.has(ref(dev.id, inl.in)) || used.has(ref(dev.id, inl.out))) return o
  const p = o.topology.pipes[i]
  o.topology.pipes.splice(i, 1, { ...p, to: ref(dev.id, inl.in) }, { ...p, id: newId, from: ref(dev.id, inl.out), to: p.to })
  dropRoutes(o, [pipeId])
  return o
}
/** 删掉串在中间的图元时两段并回一根（deleteElement 里用）：一进一出的图元（过滤器、球阀…），恰好两根管、一根接进口一根接出口、
 *  两头不是同一台 → 并成一根，用进来那根的 id、介质。储气罐、总管这类多口的不并（它们不是「串进去」的） */
function mergeThrough(pipes, dev) {
  const id = dev.id, inl = inlinePorts(dev)
  if (!inl) return null
  const near = pipes.filter((p) => endOf(p.from)?.[0] === id || endOf(p.to)?.[0] === id)
  const ins = near.filter((p) => p.to === ref(id, inl.in) && endOf(p.from)?.[0] !== id), outs = near.filter((p) => p.from === ref(id, inl.out) && endOf(p.to)?.[0] !== id)
  if (near.length !== 2 || ins.length !== 1 || outs.length !== 1 || endOf(ins[0].from)[0] === endOf(outs[0].to)[0]) return null
  return { keep: { ...ins[0], to: outs[0].to }, gone: [ins[0], outs[0]] }
}

// ---------------- F4c：换模板、压力带（编辑器设计 §4.4） ----------------
/** 旋转 90°（F6）：ids 里能转的各转一次（顺时针），朝向写在 views.2d.nodes[id] 的第三项；还是自动排布的图先固化。
 *  接在它们上面的管道，手工走线回到自动（接口换了位置和方向）。返回 { overlay, n: 转了几台, lost: 几根走线回到自动 } */
export function rotateNodes(ov, ids, ctx) {
  const look = autoLook(ctx.layout), ok = new Set(ids.filter((id) => canTurn(ctx.layout?.devices?.find((d) => d.id === id), look)))
  if (!ok.size) return { overlay: ov, n: 0, lost: 0 }
  const o = needsFreeze(ov, ctx) ? freezeNodes(ov, ctx) : clone(ov), base = baseXY(ctx)
  let n = 0
  for (const id of ok) {
    const at = [getIn(o, [...NODES, id]), base[id], ctx.layout.view2d?.nodes?.[id]].find(isPos)
    if (!at) continue
    const r = (rotOf(at) + 90) % 360, b = base[id]; n++
    if (isPos(b) && b[0] === at[0] && b[1] === at[1] && rotOf(b) === r) unsetIn(o, [...NODES, id])
    else setIn(o, [...NODES, id], r || (isPos(b) && rotOf(b)) ? [at[0], at[1], r] : [at[0], at[1]])   // 底图带朝向的转到 0 也写明：和「没转过」分得开（routes2D 接母管时要用）
  }
  const R = routesOf(o), lost = manualPipes(o).filter((p) => R[p.id] && [p.from, p.to].some((e) => ok.has(endOf(e)?.[0]))).map((p) => p.id)
  dropRoutes(o, lost)
  return { overlay: o, n, lost: lost.length }
}
/** 换图元的模板：本站设备写 assets.patch[id].template（和自动底图一样就删掉），示意图元直接改 assets.add 那一项。
 *  ports: null 去掉底图按原模板收窄的接口；新模板没有的测点解除绑定，没有的接口上的手画管道（连走线）一起删；不是储气罐就不留压力带。
 *  layout：改之前图上的样子；types：typesOf(模板清单)，没读到清单不改 */
export function setTemplate(ov, id, name, { auto, layout }, types) {
  const o = clone(ov), d = layout?.devices?.find((x) => x.id === id), t = types?.[name]
  if (!d || !t || tplOf(d) === name) return o
  const led = autoDev({ auto }, id), add = addedOf(o).find((a) => a.id === id), P = ['assets', 'patch', id], was = types[tplOf(d)]
  if (add) { add.template = name; delete add.ports; if (t.type !== 'tank') delete add.band }
  else {
    const back = name === tplOf(led)
    for (const [k, v] of [['template', name], ['ports', null]]) if (back) unsetIn(o, [...P, k]); else setIn(o, [...P, k], v)
    if (t.type !== 'tank') unsetIn(o, [...P, 'band'])
  }
  const has = (x, k) => !!x?.points?.some((p) => p.key === k), base = obj(led.points), b = { ...obj(getIn(o, ['bindings', id])) }
  for (const k of new Set([...Object.keys(base), ...Object.keys(b)])) {
    const old = has(was, k) || was?.extra
    if (!has(t, k) && !t.extra) { if (k in base) b[k] = null; else delete b[k]; continue }
    if (b[k] === null && !old) delete b[k]   // 上次换模板时解除的，换回来就恢复
    const ref = refOf(d.points?.[k]), back = !add && name === tplOf(led) && ref === refOf(base[k])
    if (!has(t, k)) {   // 新模板不认识的测点（通用卡片）：名称单位跟绑定一起存，看板没处取
      const m = d.values_meta?.[k] || was?.points?.find((p) => p.key === k)
      const a = led.values_meta?.[k]   // 原来就是自动绑的（通用卡片换出去又换回来）：还给自动
      if (back && (!isObj(b[k]) || Object.keys(b[k]).every((f) => f === 'point' || b[k][f] === a?.[f]))) delete b[k]
      if (ref && !back && typeof b[k] !== 'object') b[k] = { point: ref, ...Object.fromEntries(['label', 'unit'].filter((f) => m?.[f]).map((f) => [f, m[f]])) }
    } else if (isObj(b[k]) && !has(was, k)) {   // 上面那样补过名称单位、又换回认识它的模板：还原
      const p = t.points.find((x) => x.key === k)
      if (back) delete b[k]
      else if (Object.keys(b[k]).every((f) => f === 'point' || b[k][f] === p[f])) b[k] = ref
    }
  }
  if (Object.keys(b).length) setIn(o, ['bindings', id], b)
  else unsetIn(o, ['bindings', id])
  if (isManual(o)) {
    const ports = templatePorts({ template: name }), bad = (e) => { const m = endOf(e); return m?.[0] === id && !ports.includes(m[1]) }
    const gone = manualPipes(o).filter((p) => bad(p.from) || bad(p.to))
    o.topology.pipes = o.topology.pipes.filter((p) => !gone.includes(p))
    // 留下来的管道：接口在图元上的位置变了，拖过的拐点线头就对不上，回到自动走线
    const look = autoLook(layout), nd = { ...d, template: name, type: t.type }, at = (x, p) => String(portOffset(x, p, box2D(x, look, layout.view2d?.nodes?.[id])))
    const off = (e) => { const m = endOf(e); return m?.[0] === id && at(d, m[1]) !== at(nd, m[1]) }
    dropRoutes(o, [...gone, ...manualPipes(o).filter((p) => off(p.from) || off(p.to))].map((p) => p.id).filter((k) => typeof k === 'string'))
  }
  return o
}
/** 换模板会丢什么：{ pipes: 少几根管道（hid：其中几根连着隐藏的设备、现在没画）, routes: 几根的手工走线回到自动, binds: 解除的测点名, band: 压力带没了 }。before / after：换之前、之后的布局 */
export function templateLoss(ov, next, before, after, id, types) {
  const d = before.devices.find((x) => x.id === id), e = after.devices.find((x) => x.id === id), was = types?.[tplOf(d)]
  const left = new Set(livePipes(next, after).map((p) => p.id)), name = (k) => was?.points?.find((p) => p.key === k)?.label || d.values_meta?.[k]?.label || k
  const seen = livePipes(ov, before).filter((p) => !left.has(p.id)).length, kept = new Set(manualPipes(next)), ids = new Set([...kept].map((p) => p.id)), r0 = routesOf(ov), r1 = routesOf(next)
  const hid = isManual(ov) ? Math.max(0, manualPipes(ov).length - kept.size - seen) : 0
  return { pipes: seen + hid, hid, routes: Object.keys(r0).filter((k) => ids.has(k) && !(k in r1)).length, binds: Object.keys(obj(d.points)).filter((k) => !(k in obj(e?.points))).map(name), band: !!d.band && !e?.band }
}

export const BAND = [['low_mpa', '下限'], ['load_mpa', '加载'], ['unload_mpa', '卸载'], ['high_mpa', '上限']]
/** 压力带四个数（输入框里的字）→ { band } 或 { err }；四个都空 = { band: null }（不要压力带） */
export function parseBand(f) {
  const s = BAND.map(([k]) => String(f[k] ?? '').trim())
  if (s.every((x) => !x)) return { band: null }
  if (s.some((x) => !x)) return { err: `还差${BAND.filter((_, i) => !s[i]).map(([, t]) => t).join('、')}，四个数都填上才画` }
  const v = s.map(Number)
  if (v.some((x) => !Number.isFinite(x) || x < 0)) return { err: '要填不小于 0 的数' }
  if (v[3] > 10) return { err: '单位是 MPa：7 bar 填 0.7' }
  if (!(v[0] <= v[1] && v[1] < v[2] && v[2] <= v[3])) return { err: '要从小到大：下限 ≤ 加载 < 卸载 ≤ 上限' }
  return { band: Object.fromEntries(BAND.map(([k], i) => [k, v[i]])) }
}
/** 改压力带：四个数换掉，别的说明（手写的 low_note…）留着；刻度范围 scale 装不下新的数就去掉（看板按上下限自己定） */
export function setBand(ov, id, band, auto) {
  const o = clone(ov), add = addedOf(o).find((a) => a.id === id), led = autoDev({ auto }, id).band, P = ['assets', 'patch', id, 'band']
  const cur = add ? add.band : getIn(o, P) ?? led
  const next = band && { ...obj(cur), ...band }
  if (next && !(Array.isArray(next.scale) && next.scale[0] <= next.low_mpa && next.scale[1] >= next.high_mpa)) delete next.scale
  if (add) { if (next) add.band = next; else delete add.band }
  else if (next) setIn(o, P, next)
  else if (led) setIn(o, P, null)
  else unsetIn(o, P)
  return o
}
