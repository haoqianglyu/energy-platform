// 孪生图编辑器 E1：改动层运算（编辑器设计 §3.6、§4.6）。全是纯函数：入参不改，返回新的改动层 / 布局。
// 改动层格式 newco.twin.overlay/1 见 newco/twin_store.py；applyOverlay 是 twin_store.apply 里简易档会碰到的那几段的前端镜像，
// 用于画布即时变化（服务端预览回来后以服务端为准）。两边一致由共用样例 tests/fixtures/twin_editor_cases.json 钉住。
//
// ctx（挪动 / 回到自动位置要用）：
//   auto   自动底图编译后的布局（preview?source=auto）：全部设备的台账名称、位号，底图坐标 view2d.nodes（冷站有、空压站没有）
//   layout 当前画布上的布局（固化用）。freeze 只按拓扑算自动位置、不看手工坐标（E0 freeze2D 即如此），所以已固化后也能用它算「回到自动位置」
//   freeze (layout) => { 设备 id: [x, y] }：整张图当前的自动位置（E0 的 freeze2D）
// 改动层里编辑器不管的部分（topology、bindings 的其他项、views.2d.labels / notes / areas、views.3d…）原样保留。

export const OVERLAY_SCHEMA = 'newco.twin.overlay/1'
export const MAX_BYTES = 512 * 1024   // 草稿上限（UTF-8 紧凑 JSON，同 api_admin_twin.MAX_BYTES）
import { SCHEMATIC_TYPES } from './library.js'

const NODES = ['views', '2d', 'nodes']
// 固化那一刻整张图的自动位置（只给服务端算改动摘要用：没挪的不算「移动」；合并时 twin_store 不看）
const AUTO = ['views', '2d', 'auto']
const NODE_W = 200, NODE_H = 150, STEP_X = 260, STEP_Y = 190, X0 = 160, Y0 = 110   // twin_store 的摆放常数

export const emptyOverlay = () => ({ schema: OVERLAY_SCHEMA })
const clone = (x) => JSON.parse(JSON.stringify(x))   // 改动层是 JSON；也能拷 Vue 的 reactive（structuredClone 不行）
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

/** 重新自动排布：删掉整个 views.2d.nodes */
export function relayout(ov) {
  const o = clone(ov)
  unsetIn(o, NODES); unsetIn(o, AUTO)
  return o
}

const HIDE_DROP = { node: NODES, patch: ['assets', 'patch'], binding: ['bindings'] }
/** 隐藏：assets.hide 加上 id，并拿掉它在 views.2d.nodes、assets.patch、bindings 里的项（否则服务端每项报一条 overlay_orphan）。
 *  返回 { overlay, stash }：stash 是拿掉的项，本次打开期间恢复时放回去 */
export function hideNode(ov, id) {
  const o = clone(ov), stash = {}
  for (const [k, path] of Object.entries(HIDE_DROP)) {
    const v = getIn(o, [...path, id])
    if (v !== undefined) { stash[k] = v; unsetIn(o, [...path, id]) }
  }
  const hide = getIn(o, ['assets', 'hide'])
  if (!Array.isArray(hide)) setIn(o, ['assets', 'hide'], [id])
  else if (!hide.includes(id)) hide.push(id)
  return { overlay: o, stash }
}

/** 恢复：assets.hide 去掉 id；有 stash（本次打开期间隐藏的）就把拿掉的项放回去（已有的不覆盖） */
export function restoreNode(ov, id, stash) {
  const o = clone(ov), hide = getIn(o, ['assets', 'hide'])
  if (Array.isArray(hide)) {
    const left = hide.filter((h) => h !== id)
    if (left.length) setIn(o, ['assets', 'hide'], left)
    else unsetIn(o, ['assets', 'hide'])
  }
  for (const [k, path] of Object.entries(HIDE_DROP)) {
    if (stash?.[k] !== undefined && getIn(o, [...path, id]) === undefined) setIn(o, [...path, id], clone(stash[k]))
  }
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
export function openOverlay(draft, published) {
  const rev = draft?.draft_rev ?? 0
  if (draft?.content) {
    if (draft.mode !== 'overlay' || draft.content.schema !== OVERLAY_SCHEMA) return { editable: false, reason: 'full', draft_rev: rev }
    return { editable: true, from: 'draft', overlay: clone(draft.content), draft_rev: rev }
  }
  if (published?.content) {
    if (published.mode !== 'overlay' || published.content.schema !== OVERLAY_SCHEMA) return { editable: false, reason: 'full', draft_rev: rev }
    return { editable: true, from: 'published', overlay: clone(published.content), draft_rev: rev }
  }
  return { editable: true, from: 'empty', overlay: emptyOverlay(), draft_rev: rev }
}

/** 内容一样（键的顺序不算）：没改过就不发保存请求 */
export function sameOverlay(a, b) {
  const canon = (v) => (Array.isArray(v) ? v.map(canon) : isObj(v) ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, canon(v[k])])) : v)
  return JSON.stringify(canon(a)) === JSON.stringify(canon(b))
}
export const overlayBytes = (ov) => new TextEncoder().encode(JSON.stringify(ov)).length

/** 底图没给坐标、改动层也没摆过、却排在了「未摆放」行的设备（同 api_admin_twin._evaluate 的 new_device） */
export function unplacedIds(layout, ov, ctx) {
  const pinned = pinnedOf(ov), base = baseXY(ctx), placed = obj(layout?.view2d?.nodes)
  return (layout?.devices || []).filter((d) => d.id in placed && !(d.id in pinned) && !(d.id in base)).map((d) => d.id)
}

/** 即时预览：把改动层合并到自动底图编译后的布局上（twin_store.apply 的 hide / patch 名称位号 / add / title / views.2d 的镜像）。
 *  add（F1 示意图元）：按模板定类型（types = { 模板: { type, label } }，默认内置表 library.SCHEMATIC_TYPES），没有读数。
 *  不处理 bindings、manual 管道、换模板（保存后的服务端预览会带上） */
export function applyOverlay(auto, ov, types = SCHEMATIC_TYPES) {
  const lay = clone(auto)
  if (ov?.schema !== OVERLAY_SCHEMA) ov = {}
  const oa = obj(ov.assets)
  const ids = new Set(lay.devices.map((d) => d.id))
  const hidden = new Set(arr(oa.hide).filter((h) => typeof h === 'string' && ids.has(h)))
  lay.devices = lay.devices.filter((d) => !hidden.has(d.id))
  hidden.forEach((h) => ids.delete(h))
  lay.links = arr(lay.links).filter((l) => !hidden.has(l[0]) && !hidden.has(l[1]))
  if (Array.isArray(lay.topology?.pipes)) lay.topology.pipes = lay.topology.pipes.filter((p) => !hidden.has(p.a?.[0]) && !hidden.has(p.b?.[0]))
  const byid = new Map(lay.devices.map((d) => [d.id, d]))
  for (const [k, p] of Object.entries(obj(oa.patch))) {
    if (!byid.has(k) || !isObj(p)) continue
    for (const f of ['name', 'tag']) {
      if (!(f in p)) continue
      if (p[f] === null) delete byid.get(k)[f]
      else byid.get(k)[f] = p[f]
    }
  }
  // add：同 twin_store.apply——没有 id、和底图（含隐藏的）同 id 的忽略；人加的节点没有设备行
  for (const a of arr(oa.add)) {
    if (!isObj(a) || typeof a.id !== 'string' || ids.has(a.id) || hidden.has(a.id)) continue
    const t = obj(types?.[a.template])
    const dev = { ...Object.fromEntries(['name', 'tag'].filter((k) => a[k] != null).map((k) => [k, a[k]])), id: a.id, type: t.type || 'sensor', template: a.template, type_label: t.label, points: {} }
    if (t.type === 'part' || a.view === '3d') dev.view = '3d'
    lay.devices.push(dev); ids.add(a.id)
  }
  if (typeof ov.title === 'string') lay.title = ov.title
  const ov2 = obj(obj(ov.views)['2d'])
  const b2d = obj(lay.view2d)
  const baseNodes = Object.fromEntries(Object.entries(obj(b2d.nodes)).filter(([k]) => ids.has(k)))
  const pinned = Object.fromEntries(Object.entries(obj(ov2.nodes)).filter(([k, p]) => ids.has(k) && isPos(p)))
  const v2d = Object.fromEntries(Object.entries(b2d).filter(([k]) => k !== 'nodes'))
  for (const k of ['size', 'pipes', 'labels', 'notes', 'areas']) if (k in ov2) v2d[k] = ov2[k]
  if (isObj(v2d.labels)) v2d.labels = Object.fromEntries(Object.entries(v2d.labels).filter(([k]) => ids.has(k)))
  if (Object.keys(pinned).length || Object.keys(baseNodes).length) {
    const nodes = place(lay.devices.filter((d) => d.view !== '3d').map((d) => d.id), baseNodes, pinned)
    const ps = Object.values(nodes)
    if (ps.length) {
      v2d.nodes = nodes
      const [w, h] = isPos(v2d.size) && v2d.size.length === 2 ? v2d.size : [1400, 640]
      v2d.size = [Math.max(w, Math.max(...ps.map((p) => p[0])) + X0), Math.max(h, Math.max(...ps.map((p) => p[1])) + Y0)]
    }
  }
  if (Object.keys(v2d).length) lay.view2d = v2d
  else delete lay.view2d
  return lay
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
  if (Array.isArray(pipes)) {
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
  return addElement(ov, { id: newId, template: src.template, name }, at, ctx)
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
