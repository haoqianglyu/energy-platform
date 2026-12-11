<script setup>
// 孪生图编辑器 E2a / E2b：画布（编辑器设计 §3.2、§3.3，视觉稿 m1-main / m2-drag）。图用看板同一个坐标式渲染器 TwinSchematic2D 画，
// viewBox 由这里管（view.js）；原位虚框、选中框、对齐线、等间距、未摆放框画在它的 overlay 插槽里，和图同一套坐标。
// 未摆放的设备不算在图上：画在未摆放框里、不画它们的管道（看板照旧画）；正被拖出来的那一台管道跟着它走。
// 拖动：按下设备就能拖，不用先选中；跟手移动，吸附 / 对齐线用 snap.js（⌥ 按住或关掉「吸附」不吸）；连着的管道由渲染器实时重走。
// 松开抛 move(id, [x, y])，坐标和拖动中画的一样已取整；没挪动（点一下）不抛。Esc 回原位。拖到画布边上自动滚。
// 缩放 25%–400%：⌘ / Ctrl + 滚轮或触控板捏合，以鼠标为中心；平移：滚轮 / 双指、空格 + 拖、中键拖；⌘0 适应窗口、⌘1 100%。
// E3c 键盘（§6）：焦点在画布里时 Tab / ⇧Tab 一行一行地选（先按 y 从上到下，同一行再按 x 从左到右；被别的设备整个压住的也选得到）；方向键挪（抛 nudge，
// 单按 10 px 即一格、⇧ 微调 1 px）；↵ / F2 改名。选中的设备上方有小浮条：改名、隐藏、回到自动位置。
// 框和选中框贴着图元本体画（视觉稿 m1 / m2）：本体（卡片 / 罐身，不含名称行）的大小从渲染出来的 DOM 量（每台设备 > g 的第一个 g），量不到（测试环境）退回占位；吸附、重叠仍按占位。
import { ref, shallowRef, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { Minus, Plus, Grid3x3, Magnet, Hand, Pencil, EyeOff, Undo2 } from '@lucide/vue'
import TwinSchematic2D from '@/components/twin/TwinSchematic2D.vue'
import { boxH, frame2D, autoLook, pipes2D, routePts } from '@/twin/state.js'
import { snapMove, TOL } from './snap.js'
import { toGraph, zoomAt, fitView, clampZ, rnd, dropPipes, overlaps, placeLabel } from './view.js'
import { kbd, typing } from './keys.js'

const props = defineProps({ layout: Object, live: Object, unplaced: { type: Array, default: () => [] }, selected: String, hint: String, preview: Boolean })
const emit = defineEmits(['move', 'select', 'rename', 'nudge', 'hide', 'reset'])
const el = ref(null), size = ref({ w: 0, h: 0 }), v = ref({ x: 0, y: 0, z: 1 }), grid = ref(true), snapOn = ref(true)
const drag = shallowRef(null), pan = shallowRef(null), space = ref(false)
const vb = computed(() => [v.value.x, v.value.y, size.value.w / v.value.z, size.value.h / v.value.z])
const SVG_STYLE = { width: '100%', height: '100%' }

// 设备占位（中心 + 宽高，同自动排布图的 boxH）：吸附、选中框、未摆放框都按它
const boxes = computed(() => { const V = props.layout?.view2d || {}
  return (props.layout?.devices || []).filter((d) => V.nodes?.[d.id] && !V.bars?.[d.id]).map((d) => ({ id: d.id, name: d.name, x: +V.nodes[d.id][0], y: +V.nodes[d.id][1], ...boxH(d) })) })
const boxOf = (id) => boxes.value.find((b) => b.id === id)
// 拖动中：被拖的那台换成当前位置、排到最后（画在最上面）再交给渲染器，管道跟着重走
const shown = computed(() => { const d = drag.value, L = dropPipes(props.layout, new Set(props.unplaced.filter((id) => !(drag.value?.moved && id === drag.value.id)))), V = L?.view2d
  return d?.moved ? { ...L, devices: [...L.devices.filter((x) => x.id !== d.id), ...L.devices.filter((x) => x.id === d.id)],
    view2d: { ...V, nodes: { ...V.nodes, [d.id]: [d.x, d.y, ...V.nodes[d.id].slice(2)] } } } : L })
// 图元本体相对设备中心的框 { x, y, w, h }（不含名称行）：DOM 量，和类型、读数行数有关，和位置无关
const bodies = shallowRef(new Map()), extents = shallowRef(new Map())   // extents：整台画出来的范围（含名称、状态行），小浮条避让用
function measure() {
  const m = new Map(), x = new Map()
  el.value?.querySelectorAll('.tw-node[data-id]').forEach((g) => { const r = g.querySelector(':scope > g')?.getBBox?.(); if (r?.width) m.set(g.dataset.id, { x: r.x, y: r.y, w: r.width, h: r.height })
    // 屏幕上量（getBBox 不算子元素自己的 transform，名称行就量偏了），换回图的坐标、相对设备中心；不算透明的点击区
    const rs = [...g.children].filter((c) => !c.classList.contains('tw-hit')).map((c) => c.getBoundingClientRect?.()).filter((r) => r?.width)
    const S = el.value.getBoundingClientRect(), z = v.value.z, c = props.layout?.view2d?.nodes?.[g.dataset.id]
    if (rs.length && c) { const X = (px) => (px - S.left) / z + v.value.x - c[0], Y = (py) => (py - S.top) / z + v.value.y - c[1]
      const l = X(Math.min(...rs.map((r) => r.left))), t = Y(Math.min(...rs.map((r) => r.top)))
      x.set(g.dataset.id, { x: l, y: t, w: X(Math.max(...rs.map((r) => r.right))) - l, h: Y(Math.max(...rs.map((r) => r.bottom))) - t }) } })
  bodies.value = m; extents.value = x
}
watch(() => [props.layout, size.value.w], measure, { flush: 'post' })
const top = (b) => b.y + (bodies.value.get(b.id)?.y ?? -b.h / 2)
const tray = computed(() => {
  const bs = props.preview ? [] : boxes.value.filter((b) => props.unplaced.includes(b.id) && !(drag.value?.moved && b.id === drag.value.id))   // 正被拖出来的那台不算（原位有虚框）
  if (!bs.length) return null
  const x = Math.min(...bs.map((b) => b.x - b.w / 2)) - 16, y = Math.min(...bs.map(top)) - 30   // 上沿贴着本体，留出「未摆放 · N」一行
  return { x, y, w: Math.max(...bs.map((b) => b.x + b.w / 2)) + 16 - x, h: Math.max(...bs.map((b) => b.y + b.h / 2)) + 10 - y, n: bs.length }
})
// 未摆放框整个当一个障碍交给走线（绕行离它至少 40）：只按单台设备避，几台撑开的框中间的空地会被穿过去
const trayObs = computed(() => { const t = tray.value; return t ? [{ x: t.x + t.w / 2, y: t.y + t.h / 2, w: t.w, h: t.h, go: 40 }] : [] })
// 占位 b（中心）换成本体的框：选中框、原位虚框按它画
const tight = (b) => { const r = b && bodies.value.get(b.id); return r ? { ...b, x: b.x + r.x + r.w / 2, y: b.y + r.y + r.h / 2, w: r.w, h: r.h } : b }
const sel = computed(() => { const d = drag.value, b = boxOf(d?.id || props.selected); return tight(b && (d?.moved ? { ...b, x: d.x, y: d.y } : b)) })
const ghost = computed(() => { const d = drag.value; return d?.moved && tight({ id: d.id, x: d.ox, y: d.oy, w: d.w, h: d.h }) })

// 对齐线：每个方向只留一条（中线优先），文字「左对齐 · 总装车间」
const AX = { x: { start: '左对齐', center: '中线对齐', end: '右对齐' }, y: { start: '上对齐', center: '中线对齐', end: '下对齐' } }
const names = (g) => g.ids.map((i) => boxOf(i)?.name).join('、')
const guides = computed(() => ['x', 'y'].map((ax) => { const a = (drag.value?.guides || []).filter((g) => g.axis === ax); return a.find((g) => g.kind === 'center') || a[0] }).filter(Boolean)
  .map((g) => ({ ...g, lb: labelAt(g) })))
// 拖动中图上的设备占位（被拖的那台换成当前位置）和管道折线（同渲染器：有折线照折线，没有的 routePts 自动走线；
// 只在按自动排布样子画的图上算，冷站这类坐标式画法不算管道）：对齐线文字避让用
const live2 = computed(() => { const d = drag.value; return d?.moved ? boxes.value.map((b) => (b.id === d.id ? { ...b, x: d.x, y: d.y } : b)) : boxes.value })
const pipeSegs = computed(() => {
  const L = shown.value; if (!drag.value?.moved || !autoLook(L)) return []
  const bs = live2.value, m = new Map(bs.map((b) => [b.id, b])), type = Object.fromEntries(L.devices.map((x) => [x.id, x.type]))
  return pipes2D(L).flatMap((p) => { const pts = L.view2d.pipes?.[p.id] || routePts(m.get(p.a[0]), m.get(p.b[0]), 'h', type[p.a[0]], type[p.b[0]], [...bs, ...trayObs.value]) || []
    return pts.slice(1).map((q, i) => [pts[i], q]) })
})
// 对齐线文字放线的哪一头：竖线上端 / 下端，横线中间 / 左端 / 右端；避开设备、管道和坐标小黑条，都避不开就画成小胶囊（placeLabel）
const textW = (t) => [...t].reduce((a, c) => a + (c.charCodeAt(0) > 0x2e80 ? 11 : 6.8), 0)
function labelAt(g) {
  const z = v.value.z, w = (textW(`${AX[g.axis][g.kind]} · ${names(g)}`) + 12) / z, h = 18 / z
  const C = g.axis === 'x' ? [{ x: g.at + 8 / z, y: g.from - 12, a: 'start' }, { x: g.at + 8 / z, y: g.to + 24 + 14 / z, a: 'start' }]
    : [{ x: (g.from + g.to) / 2, y: g.at - 8 / z, a: 'middle' }, { x: g.from - 24, y: g.at - 8 / z, a: 'start' }, { x: g.to + 24, y: g.at - 8 / z, a: 'end' }]
  const t = tip.value, chip = t && { x: v.value.x + t.left / z, y: v.value.y + (t.top + 11) / z, w: (textW(t.text) + 16) / z, h: 22 / z }
  return placeLabel(C, w, h, [...live2.value, ...(chip ? [chip] : [])], pipeSegs.value)
}
// 等间距：按取整后的位置重算两段（snap.js 给的可能是半像素），各标各的长度
const gaps = computed(() => { const d = drag.value; if (!d?.moved) return []
  return d.gaps.map((g) => { const c = g.axis === 'x' ? d.x : d.y, half = (g.axis === 'x' ? d.w : d.h) / 2
    return { ...g, segs: [[g.segs[0][0], c - half], [c + half, g.segs[1][1]]] } }) })
const dragHint = computed(() => { if (!drag.value?.moved) return null
  const hits = drag.value.hits   // 重叠多台只写一句，提示条保持一行
  return [...(hits.length ? [`与「${hits[0].name}」${hits.length > 1 ? `等 ${hits.length} 台` : ''}重叠`] : []), ...guides.value.map((g) => `与「${names(g)}」${AX[g.axis][g.kind]}`), ...(gaps.value.length ? ['两边间距相等'] : [])].join(' · ') })
const tip = computed(() => { const d = drag.value; if (!d?.moved) return null
  const dx = d.x - d.ox, dy = d.y - d.oy
  return { text: [`X ${d.x} · Y ${d.y}`, dx && `${dx > 0 ? '右' : '左'}移 ${Math.abs(dx)}`, dy && `${dy > 0 ? '下' : '上'}移 ${Math.abs(dy)}`].filter(Boolean).join(' · '),
    left: Math.min(Math.max((d.x - v.value.x) * v.value.z, 130), size.value.w - 130), top: (d.y + d.h / 2 - v.value.y) * v.value.z + 10 } })

const rect = () => el.value.getBoundingClientRect()
const at = (e) => { const r = rect(); return toGraph(v.value, e.clientX - r.left, e.clientY - r.top) }
function nodeDown(id, e) {
  if (props.preview || e.button !== 0 || space.value || !boxOf(id)) return
  e.preventDefault(); nodeEl(id)?.focus({ preventScroll: true })   // 拦了默认行为焦点不会过来：手动给，点完就能用方向键挪、↵ 改名（byPointer 已由 ptrDown 置上）
  const b = boxOf(id)
  drag.value = { id, w: b.w, h: b.h, ox: b.x, oy: b.y, x: b.x, y: b.y, g0: at(e), c0: [e.clientX, e.clientY], moved: false, guides: [], gaps: [], hits: [], ev: e, fr: frame2D(props.layout) }
  listen(true)
}
const area = (a, b) => Math.max(0, Math.min(a.x + a.w / 2, b.x + b.w / 2) - Math.max(a.x - a.w / 2, b.x - b.w / 2)) * Math.max(0, Math.min(a.y + a.h / 2, b.y + b.h / 2) - Math.max(a.y - a.h / 2, b.y - b.h / 2))
function track(e) {
  const d = drag.value
  if (!d) return
  if (!d.moved && Math.hypot(e.clientX - d.c0[0], e.clientY - d.c0[1]) < 3) return
  const [gx, gy] = at(e), others = boxes.value.filter((b) => b.id !== d.id && !props.unplaced.includes(b.id))
  // 夹在整幅图 ± MARGIN 以内：拖到边上一直自动滚，设备也不会被甩到几万像素外（整幅图尺寸跟着它撑大、存进草稿）
  const cl = (val, a, len) => Math.min(Math.max(val, a - MARGIN), a + len + MARGIN)
  const s = snapMove({ x: cl(d.ox + gx - d.g0[0], d.fr.x, d.fr.w), y: cl(d.oy + gy - d.g0[1], d.fr.y, d.fr.h), w: d.w, h: d.h }, others, { tol: TOL / v.value.z, free: e.altKey || !snapOn.value })
  const x = rnd(s.x), y = rnd(s.y)   // 和别的设备占位相交：只提示（选中框变警示色、提示条写「与「干罐」重叠」），照样能放
  const me = { x, y, w: d.w, h: d.h }   // 重叠多台时压得最多的那台排第一（提示条只写它）
  drag.value = { ...d, moved: true, x, y, guides: s.guides, gaps: s.gaps, hits: overlaps(me, boxes.value.filter((b) => b.id !== d.id)).sort((p, q) => area(me, q) - area(me, p)), ev: e }
  edge(e)
}
function drop() {
  const d = drag.value
  stop()
  if (d?.moved && (d.x !== d.ox || d.y !== d.oy)) emit('move', d.id, [d.x, d.y])
}
function stop() { drag.value = null; pan.value = null; listen(false); cancelAnimationFrame(raf); raf = 0 }
const MARGIN = 400
// 拖到画布边上 28 px 以内：每帧往那边滚，越靠边越快
let raf = 0, push = [0, 0]
function edge(e) {
  const r = rect(), f = (a, b) => (a < 28 ? -(28 - a) / 2 : b < 28 ? (28 - b) / 2 : 0)
  push = [f(e.clientX - r.left, r.right - e.clientX), f(e.clientY - r.top, r.bottom - e.clientY)]
  if ((push[0] || push[1]) && !raf) raf = requestAnimationFrame(roll)
}
function roll() {
  raf = 0
  if (!drag.value || !(push[0] || push[1])) return
  v.value = { ...v.value, x: v.value.x + push[0] / v.value.z, y: v.value.y + push[1] / v.value.z }
  track(drag.value.ev)
}
function bgDown(e) {
  if (drag.value) return
  if (e.button === 1 || (e.button === 0 && space.value)) { e.preventDefault(); pan.value = { c: [e.clientX, e.clientY], v: v.value }; listen(true) }
  else if (e.button === 0 && !e.target.closest?.('.tw-node, .tsc-node')) emit('select', null)
}
function move(e) {
  if (drag.value) return track(e)
  const p = pan.value
  if (p) v.value = { ...p.v, x: p.v.x - (e.clientX - p.c[0]) / p.v.z, y: p.v.y - (e.clientY - p.c[1]) / p.v.z }
}
function listen(on) {
  const f = on ? addEventListener : removeEventListener
  f('pointermove', move); f('pointerup', drop); f('pointercancel', stop)
}
function wheel(e) {
  const r = rect(), k = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? size.value.h : 1, dx = e.deltaX * k, dy = e.deltaY * k   // Firefox 鼠标滚轮按行（deltaMode 1）报
  if (e.ctrlKey || e.metaKey) v.value = zoomAt(v.value, v.value.z * Math.exp(-Math.max(-60, Math.min(60, dy)) * 0.006), e.clientX - r.left, e.clientY - r.top)
  else v.value = { ...v.value, x: v.value.x + dx / v.value.z, y: v.value.y + dy / v.value.z }
  if (drag.value) track(drag.value.ev)
}
const zoomBy = (k) => { v.value = zoomAt(v.value, v.value.z * k, size.value.w / 2, size.value.h / 2) }
const zoomTo = (z) => zoomBy(clampZ(z) / v.value.z)
const fit = () => { if (props.layout && size.value.w) v.value = fitView(frame2D(props.layout), size.value.w, size.value.h - 44) }   // 底下 44 留给缩放条
/** 让一台设备露出来（右栏清单点名字、问题条「定位」、?select= 进来）：已经整个在可见区里（留 40 px 边，底下再让出缩放条）就不动，
 *  否则挪到画布正中；缩放不变 */
function focusOn(id) {
  const b = boxOf(id), { w, h } = size.value, z = v.value.z, m = 40 / z
  if (!b || !w) return
  const x0 = v.value.x, y0 = v.value.y, x1 = x0 + w / z, y1 = y0 + (h - 44) / z
  if (b.x - b.w / 2 >= x0 + m && b.x + b.w / 2 <= x1 - m && b.y - b.h / 2 >= y0 + m && b.y + b.h / 2 <= y1 - m) return
  v.value = { ...v.value, x: b.x - w / 2 / z, y: b.y - (h - 44) / 2 / z }   // 对着上面判断用的同一块可见区的中心
}
defineExpose({ fit, zoomTo, focusOn, focusNode: (id) => nodeEl(id)?.focus({ preventScroll: true }), order: () => order() })

// 键盘选设备的顺序：从上到下、从左到右（同一行按 x）；不看谁画在上面，所以被整个压住的设备也排得到
const order = () => [...boxes.value].sort((a, b) => a.y - b.y || a.x - b.x || (a.id < b.id ? -1 : 1)).map((b) => b.id)
const nodeEl = (id) => el.value?.querySelector(`.tw-node[data-id="${CSS.escape(id)}"]`)
function pickKey(id) { emit('select', id); focusOn(id); nodeEl(id)?.focus({ preventScroll: true }) }
// 画布里只有一台设备能被浏览器的 Tab 停到（roving tabindex）：选中的那台，没选中就是排序的第一台；别的都是 -1。
// 这样从顶栏 Tab 进来落在第一台（不是 DOM 里的第一台），之后的 Tab 由 nav() 按坐标顺序走，到头了交还浏览器就直接出画布
// 鼠标（任何键：左键、中键、右键）按在设备上引起的聚焦不算「键盘进来」：不选中、不挪视图。按下时置上，这一轮事件处理完清掉
let byPointer = false
function ptrDown(e) { if (!e.target.closest?.('.tw-node')) return; byPointer = true; setTimeout(() => { byPointer = false }) }
function roving() {
  const ids = order(), cur = ids.includes(props.selected) ? props.selected : ids[0]
  el.value?.querySelectorAll('.tw-node').forEach((n) => n.setAttribute('tabindex', n.dataset.id === cur ? '0' : '-1'))
}
watch(() => [props.selected, boxes.value, size.value.w, props.preview], roving, { flush: 'post' })
// 焦点进了某台设备：选中它（焦点和选中始终是同一台，进来就能用方向键）。从后面（右栏）⇧Tab 进来、还没选中时，落到排序的最后一台
function focusIn(e) {
  const n = e.target.closest?.('.tw-node'), id = n?.dataset.id
  if (!id || byPointer || props.preview || !order().includes(id)) return
  const from = e.relatedTarget, ids = order()
  if (!props.selected && from && !from.closest?.('.tw-node') && (n.compareDocumentPosition(from) & Node.DOCUMENT_POSITION_FOLLOWING) && id !== ids.at(-1)) return pickKey(ids.at(-1))
  if (id !== props.selected) { emit('select', id); focusOn(id) }
}
// 焦点在某台设备或画布本身上（不含缩放按钮、小浮条这些按钮），或者没有焦点（body）时，选中 / 挪 / 改名这几个键归画布
const onStage = (e) => e.target === el.value || !!(el.value?.contains(e.target) && e.target.closest?.('.tw-node'))
const mine = (e) => onStage(e) || e.target === document.body || !e.target
function nav(e) {
  const k = e.key, id = props.selected
  if (k === 'Tab' && onStage(e)) {
    const ids = order(), i = ids.indexOf(e.target.closest?.('.tw-node')?.dataset.id ?? id),   // 先看焦点在哪台：右栏点选的和焦点所在的不是同一台时，从焦点往下走
    j = i < 0 ? (e.shiftKey ? ids.length - 1 : 0) : i + (e.shiftKey ? -1 : 1)
    if (j < 0 || j >= ids.length) return false   // 到头了：让 Tab 照常离开画布
    pickKey(ids[j]); return true
  }
  if (!id || !mine(e)) return false
  const st = e.shiftKey ? 1 : 10, D = {   // 设计 §3.3：方向键挪一格网格（10），⇧ 微调 1
    ArrowLeft: [-st, 0], ArrowRight: [st, 0], ArrowUp: [0, -st], ArrowDown: [0, st] }[k]
  if (D) { emit('nudge', id, ...D); return true }
  if (k === 'Enter' || k === 'F2') { emit('rename', id); return true }
  return false
}
function key(e) {
  if (typing(e)) return
  const mod = e.metaKey || e.ctrlKey
  const down = e.type === 'keydown', d = drag.value
  if (e.key === ' ') { space.value = down; if (down && !e.target?.closest?.('button, a')) e.preventDefault() }
  else if (e.key === 'Alt' && d?.moved) track({ clientX: d.ev.clientX, clientY: d.ev.clientY, altKey: down })   // ⌥ 按下 / 松开：当场重算吸附
  else if (!down) return
  else if (e.key === 'Escape' && d) { e.stopImmediatePropagation(); stop() }
  else if (!mod && !e.altKey && !d && !props.preview && nav(e)) { e.preventDefault(); e.stopImmediatePropagation() }
  else if (mod && e.key === '0') { e.preventDefault(); fit() }
  else if (mod && e.key === '1') { e.preventDefault(); zoomTo(1) }
  else if (mod && (e.key === '=' || e.key === '+')) { e.preventDefault(); zoomBy(1.25) }
  else if (mod && e.key === '-') { e.preventDefault(); zoomBy(0.8) }
}
const blur = () => { space.value = false }   // 按着空格切走窗口收不到 keyup：回来时别卡在平移状态
let ro = null, fitted = false
onMounted(() => {
  addEventListener('blur', blur)
  ro = new ResizeObserver(([x]) => { size.value = { w: x.contentRect.width, h: x.contentRect.height } })
  ro.observe(el.value)
  addEventListener('keydown', key, true); addEventListener('keyup', key, true)
})
// 第一次量到尺寸：适应窗口；?select= 进来（问题清单「去摆放」）再对着那台
watch(() => [size.value.w, !!props.layout], () => { if (!fitted && size.value.w && props.layout) { fitted = true; fit(); if (props.selected) focusOn(props.selected) } })
onBeforeUnmount(() => { ro?.disconnect(); stop(); removeEventListener('keydown', key, true); removeEventListener('keyup', key, true); removeEventListener('blur', blur) })
// 点阵间距 = 吸附步长 10 px（snap.js GRID）× 缩放；缩到 75% 以下点太密，隔一个画一个（仍落在格点上）
const dots = computed(() => { if (!grid.value || props.preview) return { backgroundImage: 'none' }
  const s = 10 * (v.value.z < 0.75 ? 2 : 1) * v.value.z
  return { backgroundSize: `${s}px ${s}px`, backgroundPosition: `${-v.value.x * v.value.z}px ${-v.value.y * v.value.z}px` } })
// 选中设备上方的小浮条（视觉稿 m3）：屏幕坐标，放在选中框上方、隔 8 px；会盖到别的设备（比如上面那台的状态行）或者出了画布顶，
// 就依次试：这台整台（含名称、状态行）的下方、右边、左边；都会盖到时挑盖得最少的那个位置。拖动中、预览时不出
const MINI = { w: 100, h: 36, gap: 8 }
// 设备 b 整台画出来的框（中心 + 宽高）：量到了用量的（DOM），没量到（测试环境）用占位
const full = (b) => { const r = extents.value.get(b.id); return r ? { ...b, x: b.x + r.x + r.w / 2, y: b.y + r.y + r.h / 2, w: r.w, h: r.h } : b }
const bar = computed(() => { const b = sel.value, b0 = props.selected && boxOf(props.selected) && full(boxOf(props.selected)); if (!b || !b0 || drag.value?.moved || props.preview) return null
  const z = v.value.z, sx = (x) => (x - v.value.x) * z, sy = (y) => (y - v.value.y) * z, W = size.value.w, H = size.value.h - 52, { w, h, gap } = MINI
  const others = boxes.value.filter((o) => o.id !== b0.id && !(Math.abs(o.x - b.x) < b.w / 2 && Math.abs(o.y - b.y) < b.h / 2)).map(full)   // 中心落在这台本体里的（压住它的）不算
  // 盖住别的设备的面积，出了画布算无穷大。设备下部 40%（名称、状态行，文字）盖住了加倍算：宁可压到别人卡片的上边框，也不压字
  const area = (l1, r1, t1, b1, l2, r2, t2, b2) => Math.max(0, Math.min(r1, r2) - Math.max(l1, l2)) * Math.max(0, Math.min(b1, b2) - Math.max(t1, t2))
  const cover = ({ left, top }) => (left - w / 2 < 4 || left + w / 2 > W - 4 || top < 6 || top + h > H ? Infinity
    : others.reduce((a, o) => { const l = sx(o.x - o.w / 2), r = sx(o.x + o.w / 2), t = sy(o.y - o.h / 2), bt = sy(o.y + o.h / 2), lab = bt - (bt - t) * 0.4
      return a + area(left - w / 2, left + w / 2, top, top + h, l, r, t, bt) + area(left - w / 2, left + w / 2, top, top + h, l, r, lab, bt) }, 0))
  const cx = sx(b.x), cy = sy(b.y) - h / 2
  const spots = [{ side: 'above', left: cx, top: sy(b.y - b.h / 2) - gap - h }, { side: 'below', left: cx, top: sy(b0.y + b0.h / 2) + gap },
    { side: 'right', left: sx(b0.x + b0.w / 2) + gap + w / 2, top: cy }, { side: 'left', left: sx(b0.x - b0.w / 2) - gap - w / 2, top: cy }]
  const s = spots.find((p) => cover(p) === 0) || spots.reduce((a, p) => (cover(p) < cover(a) ? p : a))   // 都会盖到（排得密）：挑盖得最少的
  return { side: s.side, left: Math.min(Math.max(s.left, 60), W - 60), top: Math.max(s.top, 6) } })
const BTN = 'inline-flex h-7 items-center gap-1.5 rounded-md px-2 text-[12.5px] font-medium hover:bg-muted'
</script>

<template>
  <div ref="el" class="ted-stage" :class="{ 'ted-pan': space || pan, 'ted-dragging': drag?.moved, 'ted-preview': preview }" :style="dots" role="application" aria-label="孪生图画布" data-testid="twin-canvas" tabindex="-1" @focusin="focusIn" @pointerdown.capture="ptrDown"
       @pointerdown="bgDown" @wheel.prevent="wheel" @auxclick.prevent @dblclick="(e) => { const id = !preview && e.target.closest?.('.tw-node')?.dataset.id; if (id) emit('rename', id) }">
    <TwinSchematic2D v-if="layout && size.w" :layout="shown" :live="live" :view-box="vb" :svg-style="SVG_STYLE" :avoid="trayObs" @select="(id) => emit('select', id)" @node-pointerdown="nodeDown">
      <template #overlay>
        <g class="ted-ov" pointer-events="none" :style="{ fontSize: `${11 / v.z}px`, '--ted-halo': `${3 / v.z}px` }">
          <g v-if="tray" data-testid="twin-tray"><rect class="ted-tray" :x="tray.x" :y="tray.y" :width="tray.w" :height="tray.h" :rx="12" />
            <text class="ted-tray-t" :x="tray.x + 12" :y="tray.y + 18">未摆放 · {{ tray.n }}</text></g>
          <template v-if="drag?.moved">
            <rect class="ted-ghost" :x="ghost.x - ghost.w / 2" :y="ghost.y - ghost.h / 2" :width="ghost.w" :height="ghost.h" rx="10" />
            <g v-for="g in guides" :key="g.axis" data-testid="twin-guide">
              <path class="ted-guide" :d="g.axis === 'x' ? `M${g.at},${g.from - 24}V${g.to + 24}` : `M${g.from - 24},${g.at}H${g.to + 24}`" />
              <rect v-if="!g.lb.clear" class="ted-guide-pill" :x="g.lb.box.x - g.lb.box.w / 2" :y="g.lb.box.y - g.lb.box.h / 2" :width="g.lb.box.w" :height="g.lb.box.h" :rx="g.lb.box.h / 2" />
              <text class="ted-guide-t" :x="g.lb.x" :y="g.lb.y" :text-anchor="g.lb.a">{{ AX[g.axis][g.kind] }} · {{ names(g) }}</text>
            </g>
            <g v-for="g in gaps" :key="'gap' + g.axis" class="ted-gap">
              <template v-for="(s, i) in g.segs" :key="i">
                <path class="ted-guide-s" :d="g.axis === 'x' ? `M${s[0]},${g.cross}H${s[1]}M${s[0]},${g.cross - 4}v8M${s[1]},${g.cross - 4}v8` : `M${g.cross},${s[0]}V${s[1]}M${g.cross - 4},${s[0]}h8M${g.cross - 4},${s[1]}h8`" />
                <text class="ted-guide-t" :x="g.axis === 'x' ? (s[0] + s[1]) / 2 : g.cross + 8 / v.z" :y="g.axis === 'x' ? g.cross - 6 / v.z : (s[0] + s[1]) / 2" :text-anchor="g.axis === 'x' ? 'middle' : 'start'">{{ s[1] - s[0] }}</text>
              </template>
            </g>
          </template>
          <g v-if="sel && !preview" data-testid="twin-sel" :class="drag?.hits?.length && 'ted-warn'">
            <rect class="ted-sel" :x="sel.x - sel.w / 2 - 4" :y="sel.y - sel.h / 2 - 4" :width="sel.w + 8" :height="sel.h + 8" rx="12" />
            <rect v-for="(c, i) in [[-1, -1], [1, -1], [-1, 1], [1, 1]]" :key="i" class="ted-sel-h" :x="sel.x + c[0] * (sel.w / 2 + 4) - 3.5 / v.z" :y="sel.y + c[1] * (sel.h / 2 + 4) - 3.5 / v.z" :width="7 / v.z" :height="7 / v.z" :rx="1.5 / v.z" />
          </g>
        </g>
      </template>
    </TwinSchematic2D>
    <Transition name="ted-fade"><div v-if="dragHint !== null ? true : hint" class="ted-hint" data-testid="twin-hint">
      <template v-if="dragHint !== null"><span v-if="dragHint">{{ dragHint }}</span><span class="opacity-70">按住</span><kbd>{{ kbd('⌥') }}</kbd><span class="opacity-70">暂时不吸附 · Esc 放回原处</span></template>
      <template v-else><Hand class="size-4" />{{ hint }}</template>
    </div></Transition>
    <p class="sr-only" aria-live="polite">{{ dragHint || '' }}</p>
    <div v-if="tip" class="ted-tip" :style="{ left: tip.left + 'px', top: tip.top + 'px' }" data-testid="twin-drag-tip">{{ tip.text }}</div>
    <div v-if="bar && selected" class="ted-mini" :style="{ left: bar.left + 'px', top: bar.top + 'px' }" :data-side="bar.side" role="toolbar" aria-label="选中的设备" data-testid="twin-mini" @pointerdown.stop>
      <button type="button" :class="BTN" class="w-7 justify-center px-0" :title="kbd('改名（↵ / F2）')" aria-label="改名" data-testid="twin-mini-rename" @click="emit('rename', selected)"><Pencil class="size-3.5" /></button>
      <button type="button" :class="BTN" class="w-7 justify-center px-0" title="从图上隐藏（H）" aria-label="从图上隐藏" data-testid="twin-mini-hide" @click="emit('hide', selected)"><EyeOff class="size-3.5" /></button>
      <button type="button" :class="BTN" class="w-7 justify-center px-0" title="回到自动位置" aria-label="回到自动位置" data-testid="twin-mini-reset" @click="emit('reset', selected)"><Undo2 class="size-3.5" /></button>
    </div>
    <div class="ted-float" @pointerdown.stop>
      <button type="button" :class="BTN" class="w-7 justify-center px-0 text-muted-foreground" aria-label="缩小" @click="zoomBy(0.8)"><Minus class="size-3.5" /></button>
      <span class="min-w-11 text-center font-mono text-xs" data-testid="twin-zoom">{{ Math.round(v.z * 100) }}%</span>
      <button type="button" :class="BTN" class="w-7 justify-center px-0 text-muted-foreground" aria-label="放大" @click="zoomBy(1.25)"><Plus class="size-3.5" /></button>
      <span class="ted-sep" /><button type="button" :class="BTN" :title="kbd('⌘0')" @click="fit">适应窗口</button>
      <template v-if="!preview"><span class="ted-sep" />
        <button type="button" :class="[BTN, grid && 'ted-on']" :aria-pressed="grid" @click="grid = !grid"><Grid3x3 class="size-3.5" />网格</button>
        <button type="button" :class="[BTN, snapOn && 'ted-on']" :aria-pressed="snapOn" :title="kbd('按住 ⌥ 暂时不吸附')" @click="snapOn = !snapOn"><Magnet class="size-3.5" />吸附</button></template>
    </div>
  </div>
</template>

<style>
.ted-stage{--ted-guide:var(--tw-guide);--ted-sel-soft:rgb(8 39 86/.05)}   /* 对齐线色 --tw-guide 在 tailwind.css，三套主题进 contrast.mjs */
:root[data-theme="dark"] .ted-stage{--ted-sel-soft:rgb(255 255 255/.07)}
.ted-stage:focus{outline:none}.ted-stage:focus-visible{outline:2px solid var(--ui-ring);outline-offset:-2px}   /* Esc 取消选中后焦点在画布本身 */
.ted-stage{position:relative;flex:1;min-width:0;overflow:hidden;touch-action:none;user-select:none;background-color:var(--tw-bg);background-image:radial-gradient(var(--tw-dot) 1px,transparent 1.2px)}
.ted-stage .tsc-root,.ted-stage .tsc-wrap{height:100%}
.ted-stage .tw-node,.ted-stage .tsc-node{cursor:grab}
.ted-stage.ted-preview .tw-node{cursor:default}
.ted-stage.ted-dragging,.ted-stage.ted-dragging .tw-node{cursor:grabbing}
.ted-stage.ted-pan,.ted-stage.ted-pan .tw-node{cursor:grab}
.ted-ov text{font-family:var(--font-mono);font-weight:600}
.ted-tray{fill:none;stroke:var(--ui-warning);stroke-width:1.25;stroke-dasharray:5 4;vector-effect:non-scaling-stroke}
.ted-tray-t{fill:var(--ui-warning-ink);font-family:var(--font-sans)!important;font-weight:500!important}
.ted-ghost{fill:none;stroke:var(--tw-line);stroke-width:1.25;stroke-dasharray:4 3;vector-effect:non-scaling-stroke}
.ted-guide{stroke:var(--ted-guide);stroke-width:1;stroke-dasharray:4 3;fill:none;vector-effect:non-scaling-stroke}
.ted-guide-s{stroke:var(--ted-guide);stroke-width:1;fill:none;vector-effect:non-scaling-stroke}
.ted-guide-t{fill:var(--ted-guide);stroke:var(--tw-bg);stroke-width:var(--ted-halo);stroke-linejoin:round;paint-order:stroke}   /* 压在设备标题上也读得清 */
.ted-sel{fill:var(--ted-sel-soft);stroke:var(--tw-sel);stroke-width:1.5;vector-effect:non-scaling-stroke}
.ted-sel-h{fill:var(--tw-tile);stroke:var(--tw-sel);stroke-width:1.5;vector-effect:non-scaling-stroke}
.ted-guide-pill{fill:var(--ui-card);stroke:var(--ted-guide);stroke-width:1;vector-effect:non-scaling-stroke}
/* 渲染器悬停时给整个占位（含名称行）铺一层浅底：编辑器有自己贴着卡片的选中框，这层会盖住下面那台的名字，不要 */
.ted-stage .tw-node>.tw-hit{fill:transparent!important}
.ted-warn .ted-sel,.ted-warn .ted-sel-h{stroke:var(--ui-warning-ink)}.ted-warn .ted-sel{fill:color-mix(in srgb,var(--ui-warning) 10%,transparent)}   /* 描边用 ink：warning 在浅色画布上不到 3:1 */
.ted-hint{position:absolute;left:50%;top:14px;transform:translateX(-50%);display:flex;align-items:center;gap:8px;padding:6px 14px;border-radius:999px;background:var(--ui-foreground);color:var(--ui-background);font-size:12.5px;font-weight:500;box-shadow:0 4px 14px rgb(0 0 0/.18);white-space:nowrap;pointer-events:none;z-index:2}
.ted-hint kbd{display:inline-flex;min-width:18px;height:18px;align-items:center;justify-content:center;border-radius:4px;border:1px solid color-mix(in srgb,currentColor 45%,transparent);font:500 10.5px var(--font-mono)}
.ted-tip{position:absolute;transform:translateX(-50%);padding:3px 8px;border-radius:6px;background:var(--ui-foreground);color:var(--ui-background);font:500 11px var(--font-mono);white-space:nowrap;pointer-events:none;z-index:2}
.ted-float{position:absolute;left:14px;bottom:14px;display:flex;align-items:center;gap:2px;padding:3px;border-radius:10px;background:var(--ui-card);border:1px solid var(--ui-border);box-shadow:0 2px 8px rgb(0 0 0/.08);z-index:2}
.ted-float .ted-on{background:var(--ui-primary-soft);color:var(--ui-primary)}
:root[data-theme="dark"] .ted-float .ted-on{color:#8fd6cb}
.ted-mini{position:absolute;transform:translateX(-50%);display:flex;gap:2px;padding:3px;border-radius:10px;background:var(--ui-card);border:1px solid var(--ui-border);box-shadow:0 4px 12px rgb(0 0 0/.12);z-index:3}
.ted-sep{width:1px;height:16px;background:var(--ui-border);margin:0 3px}
.ted-fade-enter-active,.ted-fade-leave-active{transition:opacity .15s}.ted-fade-enter-from,.ted-fade-leave-to{opacity:0}
@media (prefers-reduced-motion:reduce){.ted-fade-enter-active,.ted-fade-leave-active{transition:none}}
</style>
