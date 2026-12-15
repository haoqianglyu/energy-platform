// 孪生图编辑器 F3b：文字（views.2d.notes）和区域框（views.2d.areas）的改动层运算（编辑器设计 §4.3、§4.6）。纯函数，不改入参。
// 一条文字 / 一个框用 { kind: 'note' | 'area', i: 在数组里的序号 } 指。改动层里有这一段就整段替换底图的，所以第一次改时先把底图的抄进来。
// 位置是固定坐标：空压站没固化的先整张固化（同挪设备）——没有坐标的图走自动排布，画不出文字和区域框。
import { needsFreeze, freezeNodes, moveNodes, growSize } from './model.js'
import { notesOf, areasOf, noteBox, labelBox } from '../../twin/marks.js'
const KEY = { note: 'notes', area: 'areas' }
export const MIN_AREA = 40
const clone = (v) => JSON.parse(JSON.stringify(v ?? null))
const view = (o) => o?.views?.['2d']
const baseOf = (ctx, kind) => { const l = ctx?.auto?.view2d?.[KEY[kind]]; return Array.isArray(l) ? l : [] }
export const marksIn = (ov, ctx, kind) => { const l = view(ov)?.[KEY[kind]]; return Array.isArray(l) ? l : baseOf(ctx, kind) }
export const hasMarks = (ov, ctx) => marksIn(ov, ctx, 'note').length + marksIn(ov, ctx, 'area').length > 0
function edit(ov, ctx, kind, run) {
  const o = needsFreeze(ov, ctx) ? freezeNodes(ov, ctx) : clone(ov), l = clone(marksIn(ov, ctx, kind))
  if (run(l) === false) return ov
  if (l.length || baseOf(ctx, kind).length) { o.views ??= {}; o.views['2d'] ??= {}; o.views['2d'][KEY[kind]] = l }
  else if (view(o)) delete view(o)[KEY[kind]]
  return o
}
export const addMark = (ov, kind, item, ctx) => edit(ov, ctx, kind, (l) => { l.push(clone(item)) })
/** 改几个字段；给 undefined 的字段删掉 */
export const setMark = (ov, { kind, i }, patch, ctx) => edit(ov, ctx, kind, (l) => {
  if (!l[i]) return false
  for (const [k, v] of Object.entries(patch)) if (v === undefined) delete l[i][k]; else l[i][k] = clone(v)
})
export const removeMark = (ov, { kind, i }, ctx) => edit(ov, ctx, kind, (l) => { if (!l[i]) return false; l.splice(i, 1) })
export const shiftNote = (n, [dx, dy]) => ({ ...n, at: [n.at[0] + dx, n.at[1] + dy] })
export const shiftArea = (a, [dx, dy]) => ({ ...a, rect: [a.rect[0] + dx, a.rect[1] + dy, a.rect[2], a.rect[3]], ...(Array.isArray(a.labelAt) && { labelAt: [a.labelAt[0] + dx, a.labelAt[1] + dy, ...a.labelAt.slice(2)] }) })
/** 框里有什么：设备（中心在框里）和文字（起点在框里）。拖区域框时一起走 */
export function inside(v2d, rect, skip = []) {
  const [x, y, w, h] = rect, hit = (p) => p[0] >= x && p[0] <= x + w && p[1] >= y && p[1] <= y + h
  return { ids: Object.entries(v2d?.nodes || {}).filter(([id, p]) => !skip.includes(id) && hit(p)).map(([id]) => id), notes: notesOf(v2d).filter(({ m }) => hit(m.at)).map(({ i }) => i) }
}
/** 挪一条文字 / 一个框（框带着里面的设备和文字）；nodes：图上现在的坐标 */
export function moveMark(ov, mark, d, ctx, { nodes = {}, ids = [], notes = [] } = {}) {
  let o = edit(ov, ctx, mark.kind, (l) => { if (!l[mark.i]) return false; l[mark.i] = (mark.kind === 'note' ? shiftNote : shiftArea)(l[mark.i], d) })
  if (mark.kind !== 'area') return o
  if (notes.length) o = edit(o, ctx, 'note', (l) => { for (const i of notes) if (l[i]) l[i] = shiftNote(l[i], d) })
  if (ids.length) o = growSize(moveNodes(o, Object.fromEntries(ids.map((id) => [id, [nodes[id][0] + d[0], nodes[id][1] + d[1]]])), ctx), ids, ctx)
  return o
}
const inBox = (b, x, y, pad) => b && x >= b.x - pad && x <= b.x + b.w + pad && y >= b.y - pad && y <= b.y + b.h + pad
export const noteAt = (v2d, x, y, pad = 0) => { const n = notesOf(v2d).filter(({ m }) => inBox(noteBox(m), x, y, pad)).at(-1); return n ? { kind: 'note', i: n.i } : null }
/** 区域框只认边线和标题：框里面要留给框选设备 */
export const areaAt = (v2d, x, y, tol) => { const n = areasOf(v2d).filter(({ m }) => { const [ax, ay, w, h] = m.rect, b = { x: ax, y: ay, w, h }
  return inBox(labelBox(m), x, y, tol) || (inBox(b, x, y, tol) && !(x > ax + tol && x < ax + w - tol && y > ay + tol && y < ay + h - tol)) }).at(-1); return n ? { kind: 'area', i: n.i } : null }
/** 两个对角点 → 正的矩形 */
export const rectOf = (a, b) => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.abs(a[0] - b[0]), Math.abs(a[1] - b[1])]
/** 拖第 c 个角（0 左上、1 右上、2 左下、3 右下）到 p：对角不动，最小 MIN_AREA */
export function resize([x, y, w, h], c, p) {
  const R = c % 2, D = c > 1, l = R ? x : Math.min(p[0], x + w - MIN_AREA), t = D ? y : Math.min(p[1], y + h - MIN_AREA)
  return [l, t, (R ? Math.max(p[0], x + MIN_AREA) : x + w) - l, (D ? Math.max(p[1], y + MIN_AREA) : y + h) - t]
}
