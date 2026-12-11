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

/** 即时预览：把改动层合并到自动底图编译后的布局上（twin_store.apply 的 hide / patch 名称位号 / title / views.2d 的镜像）。
 *  不处理 add、bindings、manual 管道、模板（简易档不产生；保存后的服务端预览会带上） */
export function applyOverlay(auto, ov) {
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
