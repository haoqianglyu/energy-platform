// 孪生图编辑器：系统猜的地方，逐条核对（规划 G3，图 03 第二步）。纯函数，入参不改。
// 改动层里的 review：{ "bind:<图元>.<测点>" | "asset:<图元>" | "pipe:<管道>": { src: 'rule' | 'ai', conf: 'high' | 'mid' | 'low' | 'chosen', why, ref? } }
// 猜的测点只写在 review 的 ref 里，点了「对」才挪进 bindings：客户那边天然是「没接数据」，回退代码也不会把猜的数给客户看。
// 编辑器里画图时临时把猜的叠上去（withGuesses），好让人看着读数核对。
import { clone, addedOf } from './model.js'

export const CONF = { high: '把握高', mid: '把握中', low: '把握低', chosen: '按你选的' }
const J = JSON.stringify, own = (o, k) => !!o && typeof o === 'object' && Object.hasOwn(o, k)
/** 'bind:v1.p' → { kind: 'bind', id: 'v1', key: 'p' }；认不出 → null。图元编号里可以有点，测点名里没有 */
export function parseKey(k) {
  const m = /^(bind|asset|pipe):(.+)$/.exec(k || '')
  if (!m) return null
  if (m[1] !== 'bind') return { kind: m[1], id: m[2] }
  const i = m[2].lastIndexOf('.')
  return i > 0 ? { kind: 'bind', id: m[2].slice(0, i), key: m[2].slice(i + 1) } : null
}
/** 画图用的改动层：猜的绑定叠上去（已经有人绑过的不动）。不存、不发布 */
export function withGuesses(ov) {
  const g = Object.entries(ov?.review || {}).map(([k, r]) => [parseKey(k), r]).filter(([p, r]) => p?.kind === 'bind' && typeof r?.ref === 'string' && !own(ov.bindings?.[p.id], p.key))
  if (!g.length) return ov
  const o = clone(ov)
  for (const [p, r] of g) ((o.bindings ??= {})[p.id] ??= {})[p.key] = r.ref
  return o
}
/** 待核对清单，带编号（图上圈里的数字和右栏一样）。顺序：绑定、图元、管道，各按写进去的先后；图上没有了的不列 */
export function reviewList(ov, layout) {
  const devs = new Map((layout?.devices || []).map((d) => [d.id, d])), pipes = new Map((layout?.topology?.pipes || []).map((p) => [p.id, p]))
  const all = Object.entries(ov?.review || {}).flatMap(([k, r]) => { const p = parseKey(k); if (!p || !r || typeof r !== 'object') return []
    if (p.kind === 'pipe' ? !pipes.has(p.id) : !devs.has(p.id)) return []
    return [{ k, ...p, src: r.src, conf: r.conf, why: r.why, ref: r.ref, dev: devs.get(p.id), pipe: pipes.get(p.id) }] })
  const at = { bind: 0, asset: 1, pipe: 2 }
  return all.sort((a, b) => at[a.kind] - at[b.kind]).map((x, i) => ({ ...x, n: i + 1 }))
}
const without = (o, k) => { delete o.review[k]; if (!Object.keys(o.review).length) delete o.review; return o }
/** 「对」：绑定挪进 bindings；图元、管道只去掉标记 */
export function confirmReview(ov, k) {
  if (!own(ov?.review, k)) return ov
  const o = clone(ov), p = parseKey(k), r = o.review[k]
  if (p?.kind === 'bind' && r.ref) ((o.bindings ??= {})[p.id] ??= {})[p.key] = r.ref
  return without(o, k)
}
/** 载入草稿时：标着待核对、却已经写进 bindings 的（导入或接口写进来的），挪回 review 的 ref，免得随手一改就变成真绑定 */
export function tidyReview(ov) {
  const ks = Object.keys(ov?.review || {}).filter((k) => { const p = parseKey(k); return p?.kind === 'bind' && own(ov.bindings?.[p.id], p.key) })
  if (!ks.length) return ov
  const o = clone(ov)
  for (const k of ks) { const p = parseKey(k), v = o.bindings[p.id][p.key], ref = typeof v === 'string' ? v : v?.point; if (ref) o.review[k].ref = ref; delete o.bindings[p.id][p.key]; if (!Object.keys(o.bindings[p.id]).length) delete o.bindings[p.id] }
  if (!Object.keys(o.bindings).length) delete o.bindings
  return o
}
/** 把打着标记的绑定都摘掉（和后端 twin_store._unbind 一条规则：整段比、不分大小写）：改动层里写了的删掉，自动底图绑着的写成 null。only：只摘这一条 */
function unbound(ov, auto, only) {
  const marks = new Set(Object.keys(ov.review || {}).filter((k) => k.startsWith('bind:') && (!only || k === only)).map((k) => k.slice(5).trim().toLowerCase())), o = clone(ov), hit = (id, key) => marks.has(`${id}.${key}`.trim().toLowerCase())
  for (const [id, b] of Object.entries(o.bindings || {})) { for (const key of Object.keys(b || {})) if (b[key] !== null && hit(id, key)) delete b[key]; if (!Object.keys(b || {}).length) delete o.bindings[id] }
  for (const d of auto?.devices || []) for (const key of Object.keys(d.points || {})) if (hit(d.id, key)) ((o.bindings ??= {})[d.id] ??= {})[key] = null
  if (o.bindings && !Object.keys(o.bindings).length) delete o.bindings
  return o
}
/** 预览用：和客户看到的一样，没核对的都当没绑 */
export const asSeen = (ov, auto) => (ov?.review ? unbound(ov, auto) : ov)
/** 「先不绑」：去掉标记，按没接数据画；自动底图或改动层里本来绑着的一起摘掉 */
export const dropReview = (ov, k, auto) => (own(ov?.review, k) ? without(k.startsWith('bind:') ? unbound(ov, auto, k) : clone(ov), k) : ov)
/** 人手改过的那一项自动去掉标记：绑定动过、换过模板、改过名、管道改过 / 删过、图元删了。act() 每一步都过一遍 */
export function pruneReview(prev, next) {
  if (!next?.review || prev === next) return next
  const adds = (o) => new Map(addedOf(o).map((a) => [a.id, a])), a0 = adds(prev), a1 = adds(next), pipes = (o) => new Map((o?.topology?.pipes || []).map((p) => [p.id, J([p.from, p.to, !!p.bypass])]))
  const p0 = pipes(prev), p1 = pipes(next), gone = Object.keys(next.review).filter((k) => {
    if (!own(prev?.review, k) || J(prev.review[k]) !== J(next.review[k])) return false   // 这一步刚写进来的
    const p = parseKey(k); if (!p) return true
    if (p.kind === 'pipe') return p0.get(p.id) !== p1.get(p.id)
    if (a0.has(p.id) && !a1.has(p.id)) return true
    if (p.kind === 'bind') return J(prev.bindings?.[p.id]?.[p.key]) !== J(next.bindings?.[p.id]?.[p.key]) 
    const of = (o, a) => J([o.assets?.patch?.[p.id]?.template, o.assets?.patch?.[p.id]?.name, a.get(p.id)?.template, a.get(p.id)?.name])
    return of(prev, a0) !== of(next, a1)
  })
  if (!gone.length) return next
  const o = clone(next); for (const k of gone) delete o.review[k]
  if (!Object.keys(o.review).length) delete o.review
  return o
}
