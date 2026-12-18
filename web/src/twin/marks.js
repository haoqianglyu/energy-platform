// 孪生图上的文字（views.2d.notes）和区域框（views.2d.areas）：看板和编辑器共用的大小、占位。
// 文字 { at: [x, y], text, size?: 's' | 'm' | 'l', anchor? }，at 是基线的起点；区域框 { rect: [x, y, w, h], label?, labelAt?, view?: false, dir?: 'top' | 'front' }
// view、dir 是 3D 视角条（views3d.js）用的：view: false = 不作视角按钮（默认作），dir = 从哪边看（默认斜看，不写）
export const NOTE_PX = { s: 12, m: 16, l: 22 }
export const notePx = (n) => (typeof NOTE_PX[n?.size] === 'number' ? NOTE_PX[n.size] : 12)   // 没写字号的（以前导入的）照旧 12
const nums = (a, n) => Array.isArray(a) && a.length >= n && a.slice(0, n).every((v) => Number.isFinite(v))
const text1 = (v) => typeof v === 'string' || Number.isFinite(v)   // 手写导入的会把文字写成数字，照样显示
const okNote = (n) => nums(n?.at, 2) && text1(n.text)
const okArea = (a) => nums(a?.rect, 4)
// 位置、内容是好的，其余字段写坏了（手写导入，后端不查这些）：只去掉坏的那个字段，画的时候不会报错。都好的原样返回
const AREA_DIRS = ['top', 'front', 'iso']
const ANCHOR = ['start', 'middle', 'end']
const drop = (m, bad) => (bad.length ? Object.fromEntries(Object.entries(m).filter(([k]) => !bad.includes(k))) : m)
const cleanNote = (n) => drop(typeof n.text === 'number' ? { ...n, text: String(n.text) } : n, [n.size != null && typeof n.size !== 'string' && 'size', n.anchor != null && !ANCHOR.includes(n.anchor) && 'anchor'].filter(Boolean))
const cleanArea = (a) => drop(a, [a.label != null && !text1(a.label) && 'label', a.labelAt != null && !(nums(a.labelAt, 2) && (a.labelAt[2] == null || ANCHOR.includes(a.labelAt[2]))) && 'labelAt',
  a.view != null && typeof a.view !== 'boolean' && 'view', a.dir != null && !AREA_DIRS.includes(a.dir) && 'dir'].filter(Boolean))
const list = (v, ok, clean) => (Array.isArray(v) ? v.map((m, i) => ({ m, i })).filter((x) => ok(x.m)).map((x) => ({ m: clean(x.m), i: x.i })) : [])   // i：在原数组里的序号（坏的项跳过，序号不变）
export const notesOf = (view) => list(view?.notes, okNote, cleanNote)
export const areasOf = (view) => list(view?.areas, okArea, cleanArea)
/** 框里有什么：设备（中心在框里）和文字（起点在框里）。编辑器拖区域框时一起走，3D 视角条按它定分区 */
export function inside(v2d, rect, skip = []) {
  const [x, y, w, h] = rect, hit = (p) => p[0] >= x && p[0] <= x + w && p[1] >= y && p[1] <= y + h
  return { ids: Object.entries(v2d?.nodes || {}).filter(([id, p]) => !skip.includes(id) && hit(p)).map(([id]) => id), notes: notesOf(v2d).filter(({ m }) => hit(m.at)).map(({ i }) => i) }
}
const wide = (c) => (c.charCodeAt(0) > 0x2e80 ? 1 : /[MW@%]/.test(c) ? 0.95 : /[A-Zmw]/.test(c) ? 0.76 : 0.58)
const textBox = (text, x, y, px, anchor) => {
  const w = [...text].reduce((s, c) => s + px * wide(c), 0)
  return { x: anchor === 'end' ? x - w : anchor === 'middle' ? x - w / 2 : x, y: y - px, w, h: px * 1.3 }
}
/** 一条文字占的框（左上角 + 宽高，按字数估） */
export const noteBox = (n) => textBox(n.text, n.at[0], n.at[1], notePx(n), n.anchor)
/** 区域框标题写在哪：labelAt，没有就左下角 */
export const labelPos = (a) => (nums(a.labelAt, 2) ? a.labelAt : [a.rect[0] + 10, a.rect[1] + a.rect[3] - 8])
export const labelBox = (a) => (a.label ? textBox(String(a.label), labelPos(a)[0], labelPos(a)[1], 12, labelPos(a)[2]) : null)
/** 全部文字、区域框（连标题）占的框：整幅图的范围要包住它们 */
export const markBoxes = (view) => [...notesOf(view).map((x) => noteBox(x.m)), ...areasOf(view).flatMap(({ m }) => [{ x: m.rect[0], y: m.rect[1], w: m.rect[2], h: m.rect[3] }, labelBox(m)].filter(Boolean))]
