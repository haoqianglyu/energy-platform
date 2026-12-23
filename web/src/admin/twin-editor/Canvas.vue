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
// F1（§4.3、§4.5，视觉稿 f2-library / f4-multi）：
// - 多选：空白处拖出选框（⇧ 加选）、⇧ 点设备加选 / 减选，抛 group(ids)；group（≥ 2 个）里的按下就整体拖，按整组外框吸附，松开抛 moveMany；方向键抛 nudgeMany。
// - 从左栏拖上来：startLib(项, 指针事件)，跟手的影子（在画布外是小胶囊，进了画布是半透明的图元），对齐线照常，松开抛 place(项, [x, y])；
//   点一下格子再点画布（placing）也抛 place。放下的点不出图幅的左边、上边（往右、往下放会撑大图幅，见 model.growSize）。
// - ghosts：悬停对齐按钮时预告的位置（虚框）。小地图在右下，点 / 拖 = 平移视窗。
// F2（§4.2，视觉稿 f1-pipe）画管道：tool = 'pipe' 时所有接口显形（空心圈 = 还能接，灰色小实心点 = 已占用）；选择工具下鼠标移到设备上显出它的接口。
// - 从空着的接口按下拖出：一条介质色虚线跟着指针（L / Z 形）；离另一台的接口 20 px 内吸过去，空着 → 绿圈、提示「松开即接到『xx · 进口』」，
//   占用了 → 红圈、提示要分支拖分气块，松开不生效；拖到空白处松开什么都不做；Esc 取消。接上抛 connect({ from, to }，各 { id, port })。
//   接口位置来自 twin/ports.js（同一侧共用一个接入点的几个口合成一个圈，接到第一个空着的口）。
// - 点管道（选择 / 管道工具都行）抛 pickPipe(id)，选中的管道描一圈高亮。
// - 串进管道：拖一个一进一出的图元（左栏拖来的，或图上还没接管的示意图元）到一根管道上，管道高亮，松开 place / move 多带这根管道的 id。
// F3（§4.2「走线」）拐点：选中的管道在每个弯上显出小圆点，直接拖（按网格吸附，⌥ 或关掉「吸附」不吸），前后两段跟着平移、始终横平竖直（bends.js）；
//   双击管道某处拱出一个台阶 = 加拐点；点一下圆点选中它、按 Del 删掉。都抛 bend(管道 id, 折线 | null = 回到自动)，加不下抛 bend(id)。
//   拖设备时，存了折线的管道两头跟着走，保不住的当场按自动走线画。
// F3b（§4.3）文字和区域框：tool = note 点一下画布就地打字，tool = area 拖出矩形、松开打标题；点选（框只认边线和标题）、拖动、拖四角改大小、双击改字。
//   拖区域框时框里的设备和文字一起走。都只抛事件（mark-*），改动层由 TwinEditor 算。
// - dangling：悬空管道还接着的那一端（图上坐标），画红圈。
import { ref, shallowRef, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { Minus, Plus, Grid3x3, Magnet, Hand, Pencil, EyeOff, Undo2, Trash2, Copy, RotateCw } from '@lucide/vue'
import TwinSchematic2D from '@/components/twin/TwinSchematic2D.vue'
import { byLabel, boxH, frame2D, autoLook, canTurn, turnBox, MEDIA } from '@/twin/state.js'
import { anchorsOf, box2D, inlinePorts, routes2D } from '@/twin/ports.js'
import { bounds } from './align.js'
import { moveBend, addBend, removeBend, followPipes } from './bends.js'
import { inside, noteAt, areaAt, rectOf, resize, shiftNote, shiftArea, MIN_AREA } from './marks.js'
import { notesOf, areasOf, noteBox, labelPos, notePx } from '@/twin/marks.js'
import { snapMove, snapGrid, TOL } from './snap.js'
import { toGraph, zoomAt, fitView, clampZ, rnd, dropPipes, overlaps, placeLabel } from './view.js'
import { kbd, typing } from './keys.js'

const props = defineProps({ layout: Object, live: Object, unplaced: { type: Array, default: () => [] }, selected: String, hint: String, preview: Boolean, hand: Boolean,
  group: { type: Array, default: () => [] }, added: { type: Array, default: () => [] }, placing: Object, ghosts: Object,
  tool: { type: String, default: 'select' }, used: { type: Array, default: () => [] }, pipe: String, medium: { type: String, default: 'air' },
  dangling: { type: Array, default: () => [] }, mark: Object, review: { type: Array, default: () => [] }, reviewAt: String })   // review：待核对清单（review.js 的 reviewList），图上画紫色虚线圈加编号
const emit = defineEmits(['move', 'select', 'rename', 'nudge', 'hide', 'reset', 'group', 'moveMany', 'nudgeMany', 'place', 'unplace', 'rotate', 'delete', 'duplicate', 'connect', 'pickPipe', 'bend', 'markPick', 'markAdd', 'markText', 'markMove', 'markRect', 'markNudge', 'markCancel'])
// 待核对的圈：绑定、图元圈整台（同一台几条叠成一个圈、几个号），管道圈在最长的横段中间
const rings = computed(() => {
  if (props.preview || !props.review.length) return []
  const by = new Map(), R = new Map(routes2D(props.layout).map(({ p, pts }) => [p.id, pts]))
  for (const r of props.review) {
    const k = `${r.kind === 'pipe' ? 'pipe' : 'dev'}:${r.id}`
    if (!by.has(k)) {
      if (r.kind === 'pipe') { const pts = R.get(r.id); if (!pts) continue; const c = byLabel(pts); by.set(k, { k, x: c.x - 52, y: c.y - 30, w: 104, h: 40, ns: [] }) } else { const b = boxes.value.find((q) => q.id === r.id); if (!b) continue; const f = FACE[r.dev?.type] || [b.w, b.h, 0]; by.set(k, { k, x: b.x - f[0] / 2, y: b.y - f[1] / 2 + f[2], w: f[0], h: f[1], ns: [] }) }
    }
    by.get(k).ns.push({ n: r.n, on: r.k === props.reviewAt })
  }
  return [...by.values()]
})
const FACE = { dryer: [140, 80, 0], workshop: [148, 72, 0], header: [140, 74, -20], tank: [104, 250, 34], compressor: [148, 80, 0] }   // 画出来的样子占多大（宽、高、往下挪多少），圈贴着它画，不圈整个占位
const el = ref(null), size = ref({ w: 0, h: 0 }), v = ref({ x: 0, y: 0, z: 1 }), grid = ref(true), snapOn = ref(true)
// 正在拖的拐点 { id: 管道, base: 原来的折线, i: 第几个点, pts: 拖成的折线, c0, moved }
const bd = shallowRef(null)
const drag = shallowRef(null), pan = shallowRef(null), space = ref(false)
const vb = computed(() => [v.value.x, v.value.y, size.value.w / v.value.z, size.value.h / v.value.z])
const SVG_STYLE = { width: '100%', height: '100%' }

// 手画的冷站图：温湿度、配电柜画在图上方那排读数卡里，图上没有本体，不参与选框、吸附、小地图（看板一直这么画，TwinSchematic2D 的 INFO）
const inStrip = (d) => !autoLook(props.layout) && (d.type === 'sensor' || d.type === 'panel') && d.template !== 'flowmeter.emf'   // 流量计画在图上
// 那排读数卡浮在画布顶上（不占高度，图上的坐标和鼠标才对得上）；strip = 它占的高度，适应窗口、提示条让开它
const strip = ref(0)
const measureStrip = () => { const h = el.value?.querySelector('.tsc-info')?.offsetHeight; strip.value = h ? h + 10 : 0 }
// 设备占位（中心 + 宽高，同自动排布图的 boxH）：吸附、选中框、未摆放框都按它
const boxes = computed(() => { const V = props.layout?.view2d || {}
  return (props.layout?.devices || []).filter((d) => V.nodes?.[d.id] && !V.bars?.[d.id] && !(inStrip(d) && !props.unplaced.includes(d.id))).map((d) => ({ id: d.id, name: d.name, x: +V.nodes[d.id][0], y: +V.nodes[d.id][1], ...boxH(d), ...turnBox(d, V.nodes[d.id], look.value) })) })
const turnable = computed(() => canTurn(props.layout?.devices?.find((d) => d.id === props.selected), look.value) && !props.unplaced.includes(props.selected))
const boxOf = (id) => boxes.value.find((b) => b.id === id)
// 拖动中：被拖的那几台换成当前位置、排到最后（画在最上面）再交给渲染器，管道跟着重走。从左栏拖示意图元时多一台影子（PHANTOM）
const PHANTOM = '__twin-new__'
const at2 = (d, id) => (d.ids.length === 1 ? [d.x, d.y] : [rnd(d.starts[id][0] + d.x - d.ox), rnd(d.starts[id][1] + d.y - d.oy)])
const shown = computed(() => { const d = drag.value, mv = d?.moved && !d.out ? d : null
  const L0 = dropPipes(props.layout, new Set(props.unplaced.filter((id) => !mv?.ids.includes(id))))
  if (md.value?.moved && md.value.mode !== 'new') return markShift(L0)
  if (bd.value?.moved) return { ...L0, view2d: { ...L0.view2d, pipes: { ...L0.view2d?.pipes, [bd.value.id]: bd.value.pts } } }
  if (!mv) return L0
  const L = mv.lib?.kind === 'element' ? { ...L0, devices: [...L0.devices, { id: PHANTOM, type: mv.lib.type, name: mv.lib.name || mv.lib.label, template: mv.lib.template, points: {} }] } : L0, V = L.view2d || {}
  const nodes = { ...V.nodes }
  for (const id of mv.ids) nodes[id] = [...at2(mv, id), ...(V.nodes?.[id] || []).slice(2)]
  return { ...L, devices: [...L.devices.filter((x) => !mv.ids.includes(x.id)), ...L.devices.filter((x) => mv.ids.includes(x.id))], view2d: { ...V, nodes, ...(V.pipes && { pipes: followPipes(V.pipes, pipeEnds.value, V.nodes || {}, nodes).pipes }) } } })
// 正在拖的文字 / 区域框：{ mode: 'move' | 'size' | 'new', kind, i, c: 第几个角, m: 原来那条, g0, c0, d: [dx, dy], rect, ids, notes, moved }
const md = shallowRef(null)
function markShift(L) {
  const k = md.value, V = L.view2d, at3 = (list, i, f) => (Array.isArray(list) ? list : []).map((x, n) => (n === i ? f(x) : x))
  if (k.mode === 'size') return { ...L, view2d: { ...V, areas: at3(V.areas, k.i, (a) => ({ ...a, rect: k.rect, labelAt: undefined })) } }
  if (k.kind === 'note') return { ...L, view2d: { ...V, notes: at3(V.notes, k.i, (n) => shiftNote(n, k.d)) } }
  const nodes = { ...V.nodes }
  for (const id of k.ids) if (nodes[id]) nodes[id] = [nodes[id][0] + k.d[0], nodes[id][1] + k.d[1], ...nodes[id].slice(2)]
  return { ...L, view2d: { ...V, nodes, areas: at3(V.areas, k.i, (a) => shiftArea(a, k.d)), ...(Array.isArray(V.notes) && { notes: V.notes.map((n, i) => (k.notes.includes(i) ? shiftNote(n, k.d) : n)) }),
    ...(V.pipes && { pipes: followPipes(V.pipes, pipeEnds.value, V.nodes || {}, nodes).pipes }) } }
}
const pipeEnds = computed(() => Object.fromEntries((props.layout?.topology?.pipes || []).map((p) => [p.id, [p.a?.[0], p.b?.[0]]])))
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
  const bs = props.preview ? [] : boxes.value.filter((b) => props.unplaced.includes(b.id) && !(drag.value?.moved && !drag.value.out && b.id === drag.value.id))   // 正被拖出来的那台不算（原位有虚框）
  if (!bs.length) return null
  const x = Math.min(...bs.map((b) => b.x - b.w / 2)) - 16, y = Math.min(...bs.map(top)) - 30   // 上沿贴着本体，留出「未摆放 · N」一行
  return { x, y, w: Math.max(...bs.map((b) => b.x + b.w / 2)) + 16 - x, h: Math.max(...bs.map((b) => b.y + b.h / 2)) + 10 - y, n: bs.length }
})
// 未摆放框整个当一个障碍交给走线（绕行离它至少 40）：只按单台设备避，几台撑开的框中间的空地会被穿过去
const trayObs = computed(() => { const t = tray.value; return t ? [{ x: t.x + t.w / 2, y: t.y + t.h / 2, w: t.w, h: t.h, go: 40 }] : [] })
// 占位 b（中心）换成本体的框：选中框、原位虚框按它画
const tight = (b) => { const r = b && bodies.value.get(b.id); return r ? { ...b, x: b.x + r.x + r.w / 2, y: b.y + r.y + r.h / 2, w: r.w, h: r.h } : b }
const sel = computed(() => { const d = drag.value
  if (d?.lib) return d.moved && !d.out ? tight({ ...(boxOf(d.id) || { id: d.id, w: d.w, h: d.h }), x: d.x, y: d.y }) : null   // 从左栏拖：进了画布才有框
  if (d && d.ids.length === 1) { const b = boxOf(d.id); return tight(b && (d.moved ? { ...b, x: d.x, y: d.y } : b)) }
  if (d?.moved || props.group.length > 1) return null
  return tight(boxOf(props.selected)) })
// 多选：每台一个选中框 + 整组的虚线外框（拖动中跟着走）
const grouped = computed(() => { const d = drag.value
  const ids = d?.moved && d.ids.length > 1 ? d.ids : props.group.length > 1 ? props.group : []
  const bs = ids.map(boxOf).filter(Boolean).map((b) => tight(d?.moved && d.ids.length > 1 ? { ...b, x: at2(d, b.id)[0], y: at2(d, b.id)[1] } : b))
  if (!bs.length) return null
  const o = bounds(bs)
  return { bs, x: o.l - 10, y: o.t - 10, w: o.r - o.l + 20, h: o.b - o.t + 20 } })
const ghost = computed(() => { const d = drag.value; return d?.moved && !d.lib && d.ids.length === 1 && tight({ id: d.id, x: d.ox, y: d.oy, w: d.w, h: d.h }) })
// 对齐按钮悬停预告：挪到的位置画虚框
const ghostsAt = computed(() => Object.entries(props.ghosts || {}).map(([id, p]) => { const b = boxOf(id); return b && tight({ ...b, x: p[0], y: p[1] }) }).filter(Boolean))

// 对齐线：每个方向只留一条（中线优先），文字「左对齐 · 总装车间」
const AX = { x: { start: '左对齐', center: '中线对齐', end: '右对齐' }, y: { start: '上对齐', center: '中线对齐', end: '下对齐' } }
const names = (g) => g.ids.map((i) => boxOf(i)?.name).join('、')
const dragName = computed(() => { const d = drag.value; return d?.lib ? d.lib.name || d.lib.label : d?.ids.length > 1 ? `${d.ids.length} 台` : boxOf(d?.id)?.name })
const guides = computed(() => ['x', 'y'].map((ax) => { const a = (drag.value?.guides || []).filter((g) => g.axis === ax); return a.find((g) => g.kind === 'center') || a[0] }).filter(Boolean)
  .map((g) => ({ ...g, lb: labelAt(g) })))
// 拖动中图上的设备占位（被拖的那台换成当前位置）和管道折线（同渲染器 routes2D；
// 只在按自动排布样子画的图上算，冷站这类坐标式画法不算管道）：对齐线文字避让用
const live2 = computed(() => { const d = drag.value; return d?.moved ? boxes.value.map((b) => (d.ids.includes(b.id) ? { ...b, x: at2(d, b.id)[0], y: at2(d, b.id)[1] } : b)) : boxes.value })
const pipeSegs = computed(() => {
  if (!drag.value?.moved || !autoLook(shown.value)) return []
  return routes.value.flatMap(({ pts }) => pts.slice(1).map((q, i) => [pts[i], q]))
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
  if (drag.value.out) return `拖到画布上放下「${dragName.value}」`
  const hits = drag.value.hits   // 重叠多台只写一句，提示条保持一行
  if (insertAt.value) return `松开就把「${dragName.value}」串进这根管道`
  return [...(drag.value.ids.length > 1 ? [`整体挪 ${drag.value.ids.length} 台`] : []), ...(hits.length ? [`与「${hits[0].name}」${hits.length > 1 ? `等 ${hits.length} 台` : ''}重叠`] : []), ...guides.value.map((g) => `与「${names(g)}」${AX[g.axis][g.kind]}`), ...(gaps.value.length ? ['两边间距相等'] : [])].join(' · ') })
const tip = computed(() => { const d = drag.value; if (!d?.moved || d.out) return null
  const dx = d.lib ? 0 : d.x - d.ox, dy = d.lib ? 0 : d.y - d.oy   // 从左栏拖进来的没有原位，只写坐标
  return { text: [`X ${d.x} · Y ${d.y}`, dx && `${dx > 0 ? '右' : '左'}移 ${Math.abs(dx)}`, dy && `${dy > 0 ? '下' : '上'}移 ${Math.abs(dy)}`].filter(Boolean).join(' · '),
    left: Math.min(Math.max((d.x - v.value.x) * v.value.z, 130), size.value.w - 130), top: (d.y + d.h / 2 - v.value.y) * v.value.z + 10 } })

const rect = () => el.value.getBoundingClientRect()
const at = (e) => { const r = rect(); return toGraph(v.value, e.clientX - r.left, e.clientY - r.top) }
function nodeDown(id, e) {
  if (props.preview || e.button !== 0 || space.value || !boxOf(id)) return
  e.preventDefault(); nodeEl(id)?.focus({ preventScroll: true })   // 拦了默认行为焦点不会过来：手动给，点完就能用方向键挪、↵ 改名（byPointer 已由 ptrDown 置上）
  if (props.placing) return emit('unplace')   // 点格子后又点了设备：不放了
  // 按下后渲染器还会因为 click 抛一次 select：⇧ 点、在多选里按下（拖完或没拖）都不该把多选拆回单选，这一次吞掉
  skipSel = e.shiftKey || (props.group.length > 1 && props.group.includes(id))
  if (e.shiftKey) {   // ⇧ 点：加选 / 减选（不拖）
    if (props.unplaced.includes(id)) return
    const cur = props.group.length > 1 ? props.group : props.selected ? [props.selected] : []
    return emit('group', cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id])
  }
  const ids = props.group.length > 1 && props.group.includes(id) ? props.group.filter((x) => boxOf(x)) : [id]
  const bs = ids.map(boxOf), o = bounds(bs), b = ids.length === 1 ? bs[0] : { x: (o.l + o.r) / 2, y: (o.t + o.b) / 2, w: o.r - o.l, h: o.b - o.t }
  drag.value = { id, ids, starts: Object.fromEntries(bs.map((x) => [x.id, [x.x, x.y]])), w: b.w, h: b.h, ox: b.x, oy: b.y, x: b.x, y: b.y, g0: at(e), c0: [e.clientX, e.clientY],
    moved: false, guides: [], gaps: [], hits: [], ev: e, fr: frame2D(props.layout) }
  listen(true)
}
/** 从左栏拖：item = { kind: 'device', id }（未摆放的本站设备）| { kind: 'element', template, type, label, name }（示意图元）。
 *  动了 3 px 才算拖；在画布外显示小胶囊，进了画布按指针位置放（图元中心对着指针），吸附同拖设备 */
let skipSel = false
function nodeSel(id) { if (marking.value || tx.value) return; if (skipSel) { skipSel = false; return } emit('select', id) }
function startLib(item, e) {
  if (props.preview || drag.value) return
  const b = item.kind === 'device' ? boxOf(item.id) : { ...boxH({ type: item.type, name: item.name || item.label }) }
  if (!b) return
  const id = item.kind === 'device' ? item.id : PHANTOM
  drag.value = { id, ids: [id], starts: {}, lib: item, w: b.w, h: b.h, ox: NaN, oy: NaN, x: 0, y: 0, c0: [e.clientX, e.clientY], moved: false, out: true, guides: [], gaps: [], hits: [], ev: e,
    fr: frame2D(props.layout), cx: e.clientX, cy: e.clientY }
  listen(true)
}
const area = (a, b) => Math.max(0, Math.min(a.x + a.w / 2, b.x + b.w / 2) - Math.max(a.x - a.w / 2, b.x - b.w / 2)) * Math.max(0, Math.min(a.y + a.h / 2, b.y + b.h / 2) - Math.max(a.y - a.h / 2, b.y - b.h / 2))
function track(e) {
  const d = drag.value
  if (!d) return
  if (!d.moved && Math.hypot(e.clientX - d.c0[0], e.clientY - d.c0[1]) < 3) return
  const others = boxes.value.filter((b) => !d.ids.includes(b.id) && !props.unplaced.includes(b.id))
  if (d.lib) {   // 从左栏拖：指针在画布外只跟着画小胶囊
    const r = rect(), out = e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom
    if (out) { drag.value = { ...d, moved: true, out, cx: e.clientX, cy: e.clientY, ev: e }; return }
  }
  const [gx, gy] = at(e)
  // 夹在整幅图 ± MARGIN 以内：拖到边上一直自动滚，设备也不会被甩到几万像素外（整幅图尺寸跟着它撑大、存进草稿）
  const cl = (val, a, len) => Math.min(Math.max(val, a - MARGIN), a + len + MARGIN)
  // 从左栏拖进来的：不出图幅的左边、上边（看板的图从 0 起画，放到负坐标上会被裁掉）
  const px = d.lib ? Math.max(gx, d.w / 2 + 20) : cl(d.ox + gx - d.g0[0], d.fr.x, d.fr.w), py = d.lib ? Math.max(gy, d.h / 2 + 20) : cl(d.oy + gy - d.g0[1], d.fr.y, d.fr.h)
  const s = snapMove({ x: px, y: py, w: d.w, h: d.h }, others, { tol: TOL / v.value.z, free: e.altKey || !snapOn.value })
  const x = rnd(s.x), y = rnd(s.y)   // 和别的设备占位相交：只提示（选中框变警示色、提示条写「与「干罐」重叠」），照样能放
  const me = { x, y, w: d.w, h: d.h }   // 重叠多台时压得最多的那台排第一（提示条只写它）
  const ox = Number.isNaN(d.ox) ? x : d.ox, oy = Number.isNaN(d.oy) ? y : d.oy   // 从左栏拖进来的没有原位：移动量从进画布那一刻算
  drag.value = { ...d, moved: true, out: false, ox, oy, x, y, guides: s.guides, gaps: s.gaps, hits: overlaps(me, boxes.value.filter((b) => !d.ids.includes(b.id))).sort((p, q) => area(me, q) - area(me, p)), ev: e, cx: e.clientX, cy: e.clientY }
  edge(e)
}
function drop() {
  const d = drag.value, m = box.value, ins = insertAt.value
  if (pd.value) { dropPipe(); return stop() }
  if (md.value) { const k = md.value; stop(); return dropMark(k) }
  if (bd.value) { const b = bd.value; stop(); if (b.moved) { bendSel.value = null; if (JSON.stringify(b.pts) !== JSON.stringify(b.base)) emit('bend', b.id, b.pts) } else bendSel.value = b.i; return }
  stop()
  if (m) return pickBox(m)
  if (!d?.moved) return
  if (d.lib) { if (!d.out) emit('place', d.lib, [d.x, d.y], ins || undefined); return }
  if (d.x === d.ox && d.y === d.oy) return
  if (d.ids.length === 1) emit('move', d.id, [d.x, d.y], ins || undefined)
  else emit('moveMany', Object.fromEntries(d.ids.map((id) => [id, at2(d, id)])))
}
function stop() { drag.value = null; pan.value = null; box.value = null; pd.value = null; bd.value = null; md.value = null; listen(false); cancelAnimationFrame(raf); raf = 0 }
// 选框：空白处按下拖出一个框，松开选中和它相交的（未摆放的不算）；按着 ⇧ 是在原来选中的基础上加。拖不到 3 px 算点一下（取消选中，按下时已做）
const box = shallowRef(null)
const boxRect = computed(() => { const m = box.value; if (!m?.moved) return null
  return { x: Math.min(m.a[0], m.b[0]), y: Math.min(m.a[1], m.b[1]), w: Math.abs(m.b[0] - m.a[0]), h: Math.abs(m.b[1] - m.a[1]) } })
function pickBox(m) {
  if (!m.moved) return
  const r = boxRect.value || { x: Math.min(m.a[0], m.b[0]), y: Math.min(m.a[1], m.b[1]), w: Math.abs(m.b[0] - m.a[0]), h: Math.abs(m.b[1] - m.a[1]) }
  const hit = boxes.value.filter((b) => !props.unplaced.includes(b.id) && b.x + b.w / 2 > r.x && b.x - b.w / 2 < r.x + r.w && b.y + b.h / 2 > r.y && b.y - b.h / 2 < r.y + r.h).map((b) => b.id)
  const ids = [...new Set([...m.base, ...order().filter((id) => hit.includes(id))])]
  emit('group', ids)
}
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
  else if (e.button === 0 && !e.target.closest?.('.tw-node, .tsc-node')) {
    if (!props.placing && !props.preview && !e.shiftKey) {   // 点在管道上（离折线 6 px 以内）：选中这根管道
      const [gx, gy] = at(e), tol = 6 / v.value.z, V = shown.value?.view2d, sel0 = props.tool === 'select', nt = sel0 ? noteAt(V, gx, gy, 2) : null
      if (nt) return markDown(nt, e)
      const id = pipeAt(gx, gy, tol)
      if (id) { e.preventDefault(); return emit('pickPipe', id) }
      if (props.pipe) emit('pickPipe', null)
      const ar = sel0 ? areaAt(V, gx, gy, tol) : null
      if (ar) return markDown(ar, e)
      if (props.mark) emit('markPick', null)
    }
    if (props.placing && !props.preview) {   // 点了格子再点画布：放在点的地方（最近的网格点），不出图幅左边、上边
      const b = boxH({ type: props.placing.type, name: props.placing.name || props.placing.label }), [gx, gy] = at(e)
      return emit('place', props.placing, [rnd(snapGrid(Math.max(gx, b.w / 2 + 20))), rnd(snapGrid(Math.max(gy, b.h / 2 + 20)))])
    }
    const base = e.shiftKey ? (props.group.length > 1 ? props.group : props.selected ? [props.selected] : []) : []
    if (!e.shiftKey) emit('select', null)
    if (!props.preview) { box.value = { a: at(e), b: at(e), c0: [e.clientX, e.clientY], base, moved: false }; listen(true) }
  }
}
function move(e) {
  if (pd.value) return trackPipe(e)
  if (bd.value) return trackBend(e)
  if (md.value) return trackMark(e)
  if (drag.value) return track(e)
  const m = box.value
  if (m) { if (m.moved || Math.hypot(e.clientX - m.c0[0], e.clientY - m.c0[1]) >= 3) box.value = { ...m, b: at(e), moved: true }; return }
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
const fit = () => { if (!props.layout || !size.value.w) return
  measureStrip()
  const f = fitView(frame2D(props.layout), size.value.w, size.value.h - 44 - strip.value)   // 底下 44 留给缩放条，顶上让开读数卡
  v.value = { ...f, y: f.y - strip.value / f.z } }
/** 让一台设备露出来（右栏清单点名字、问题条「定位」、?select= 进来）：已经整个在可见区里（留 40 px 边，底下再让出缩放条）就不动，
 *  否则挪到画布正中；缩放不变 */
function focusOn(id) {
  const b = boxOf(id), { w, h } = size.value, z = v.value.z, m = 40 / z
  if (!b || !w) return
  const x0 = v.value.x, y0 = v.value.y, x1 = x0 + w / z, y1 = y0 + (h - 44) / z
  if (b.x - b.w / 2 >= x0 + m && b.x + b.w / 2 <= x1 - m && b.y - b.h / 2 >= y0 + m && b.y + b.h / 2 <= y1 - m) return
  v.value = { ...v.value, x: b.x - w / 2 / z, y: b.y - (h - 44) / 2 / z }   // 对着上面判断用的同一块可见区的中心
}
/** 对齐 / 等距 / 间距用的框：图元本体（卡片、罐身，不含名称行；同选中框 tight，DOM 量不到时退回占位）。
 *  x / y 是本体的中心，dx / dy = 本体中心 − 节点坐标（换回节点坐标用） */
const drawn = (ids) => ids.map(boxOf).filter(Boolean).map((b) => { const t = tight(b); return { id: b.id, x: t.x, y: t.y, w: t.w, h: t.h, dx: t.x - b.x, dy: t.y - b.y } })
/** 可见区中心（图上的坐标）：键盘放示意图元放这里 */
const center = () => { const { w, h } = size.value, z = v.value.z; return [v.value.x + w / 2 / z, v.value.y + (h - 44) / 2 / z] }
defineExpose({ fit, zoomTo, focusOn, focusNode: (id) => nodeEl(id)?.focus({ preventScroll: true }), order: () => order(), startLib, openText: (m) => openText(m), center, drawn })

// ---------- F2：接口、画管道、点选管道、串进管道 ----------
const look = computed(() => autoLook(props.layout))
const usedSet = computed(() => new Set(props.used))
// 接入点：每台在图上的设备（不含未摆放、母管条）按接口位置表合成的圈 { dev, name, x, y, side, ports, free, label }
const anchors = computed(() => { const L = shown.value, V = L?.view2d || {}
  return (L?.devices || []).filter((d) => V.nodes?.[d.id] && !V.bars?.[d.id] && d.id !== PHANTOM && !props.unplaced.includes(d.id))
    .flatMap((d) => anchorsOf(d, V.nodes[d.id], box2D(d, look.value, V.nodes[d.id])).map((a) => ({ ...a, dev: d.id, name: d.name, free: a.ports.filter((p) => !usedSet.value.has(`${d.id}:${p}`)) }))) })
const hov = ref(null)   // 选择工具下鼠标停在哪台设备上（显出它的接口）
function over(e) { if (props.tool === 'pipe') return; const t = e.target.closest?.('.tw-node, .ted-port')
  hov.value = t ? (t.dataset.dev || t.dataset.id || null) : null }
const shownAnchors = computed(() => (props.preview || drag.value?.moved ? [] : props.tool === 'pipe' || pd.value ? anchors.value : hov.value ? anchors.value.filter((a) => a.dev === hov.value) : []))
// 正在拉的管道：{ a: 起点圈, port: 起点口, cur: [x, y], snap: 吸到的圈 | null, ok: 吸到的圈还有空口 }
const pd = shallowRef(null)
function portDown(a, e) {
  if (props.preview || e.button !== 0 || space.value) return
  e.preventDefault(); e.stopPropagation()
  // 口挨得近时点击圈会互相盖住（分集水器 18 px 一个）：同一台上按离指针最近的口算
  const g = at(e), far = (q) => Math.hypot(q.x - g[0], q.y - g[1])
  for (const q of shownAnchors.value) if (q.dev === a.dev && far(q) < far(a)) a = q
  if (!a.free.length) return
  pd.value = { a, port: a.free[0], cur: at(e), snap: null, ok: false }
  listen(true)
}
const SNAP_PX = 20
function trackPipe(e) {
  const g = at(e), r = SNAP_PX / v.value.z, d = pd.value
  let best = null
  for (const a of anchors.value) { if (a.dev === d.a.dev) continue; const k = Math.hypot(a.x - g[0], a.y - g[1]); if (k <= r && (!best || k < best.k)) best = { a, k } }
  pd.value = { ...d, cur: g, snap: best?.a || null, ok: !!best?.a.free.length }
}
function dropPipe() {
  const d = pd.value
  if (d?.snap && d.ok) emit('connect', { from: { id: d.a.dev, port: d.port }, to: { id: d.snap.dev, port: d.snap.free[0] } })   // 拖到空白处 / 占用的口：什么都不做
}
// 拉线中的虚线：吸到了按两头的接口走 Z 形，没吸到先横后竖（L 形）跟着指针
const rubber = computed(() => { const d = pd.value; if (!d) return null
  const [x1, y1] = [d.a.x, d.a.y], [x2, y2] = d.snap ? [d.snap.x, d.snap.y] : d.cur
  const pts = Math.abs(y1 - y2) < 1 ? [[x1, y1], [x2, y2]] : d.snap ? [[x1, y1], [(x1 + x2) / 2, y1], [(x1 + x2) / 2, y2], [x2, y2]] : [[x1, y1], [x2, y1], [x2, y2]]
  return pts.map((q, i) => `${i ? 'L' : 'M'}${q[0]},${q[1]}`).join('') })
const pipeHint = computed(() => { const d = pd.value
  if (!d) return props.tool === 'pipe' && !props.preview ? 'idle' : null
  if (!d.snap) return '拖到另一台设备的接口上'
  return d.ok ? `松开即接到「${d.snap.name} · ${d.snap.label}」` : '这个接口已经接了管。要分支，拖一个「分气块」上来' })
const snapTip = computed(() => { const d = pd.value; if (!d?.snap) return null
  // 圈旁边的小标签：短句（整句在顶上的提示条），夹在画布里不出边
  const text = d.ok ? `${d.snap.name} · ${d.snap.label}` : '已接了管', w = text.length * 12 + 20
  return { text, left: Math.min(Math.max((d.snap.x - v.value.x) * v.value.z, w / 2 + 8), size.value.w - w / 2 - 8), top: (d.snap.y - v.value.y) * v.value.z - 44 } })
// 管道折线（同渲染器 routes2D）：点选、高亮、串进管道判断用
const routes = computed(() => (props.layout ? routes2D(shown.value, trayObs.value) : []))
const distSeg = (x, y, [x1, y1], [x2, y2]) => { const dx = x2 - x1, dy = y2 - y1, l = dx * dx + dy * dy, t = l ? Math.max(0, Math.min(1, ((x - x1) * dx + (y - y1) * dy) / l)) : 0
  return Math.hypot(x - x1 - t * dx, y - y1 - t * dy) }
/** 离 (x, y) 最近、在 tol 以内的管道 id（未摆放的、正拖着的设备连着的不算） */
function pipeAt(x, y, tol, skip = []) {
  let best = null
  for (const { p, pts } of routes.value) {
    if (skip.includes(p.a[0]) || skip.includes(p.b[0])) continue
    for (let i = 1; i < pts.length; i++) { const k = distSeg(x, y, pts[i - 1], pts[i]); if (k <= tol && (!best || k < best.k)) best = { id: p.id, k } }
  }
  return best?.id ?? null
}
const pathOf = (id) => { const r = routes.value.find((x) => x.p.id === id); return r ? r.pts.map((q, i) => `${i ? 'L' : 'M'}${q[0]},${q[1]}`).join('') : null }
const pipeSel = computed(() => (props.pipe && !props.preview ? pathOf(props.pipe) : null))
// ---------- F3：拐点 ----------
const selPts = computed(() => (props.pipe && !props.preview ? routes.value.find((x) => x.p.id === props.pipe)?.pts : null) || null)
const bends = computed(() => (selPts.value || []).slice(1, -1))
const bendSel = ref(null)   // 点选的拐点（第几个点），Del 删它
watch(() => [props.pipe, props.layout, props.preview], () => { bendSel.value = null })
function bendDown(i, e) {
  if (props.preview || e.button !== 0 || space.value) return
  e.preventDefault(); e.stopPropagation(); el.value.focus({ preventScroll: true })
  bd.value = { id: props.pipe, base: selPts.value, i, pts: selPts.value, c0: [e.clientX, e.clientY], moved: false }; listen(true)
}
function trackBend(e) {
  const b = bd.value
  if (!b.moved && Math.hypot(e.clientX - b.c0[0], e.clientY - b.c0[1]) < 3) return
  const free = e.altKey || !snapOn.value, r = (n) => (free ? Math.round(n) : rnd(snapGrid(n))), g = at(e)
  // 吸附先认它原来的位置（只想横着或竖着拖时另一边不跳格）和前后隔一个的点（拉平了那个弯就没了），再认网格
  const near = (k, n) => { if (!free) for (const q of [b.base[b.i], b.base[b.i - 2], b.base[b.i + 2], b.base[0], b.base[b.base.length - 1]]) if (q && Math.abs(q[k] - n) <= 6 / v.value.z) return q[k]; return r(n) }
  bd.value = { ...b, moved: true, pts: moveBend(b.base, b.i, [near(0, g[0]), near(1, g[1])]) }
}
function dbl(e) {
  if (props.preview || marking.value || tx.value) return
  const id = e.target.closest?.('.tw-node')?.dataset.id
  if (id) return emit('rename', id)
  if (e.target.closest?.('.ted-bend, .ted-port, .ted-minimap, .ted-float, .ted-mini, button')) return
  const [x, y] = at(e), V = shown.value?.view2d, n = noteAt(V, x, y, 2), p = n ? null : pipeAt(x, y, 6 / v.value.z), a = n || p ? null : areaAt(V, x, y, 6 / v.value.z)
  if (n || a) return openText(n || a)
  if (p) emit('bend', p, addBend(routes.value.find((r) => r.p.id === p).pts, [x, y]) || undefined)
}
function delBend() { const i = bendSel.value; bendSel.value = null; emit('bend', props.pipe, removeBend(selPts.value, i)) }
// ---------- F3b：文字、区域框 ----------
const marking = computed(() => !props.preview && (props.tool === 'note' || props.tool === 'area'))
const markOf = (m) => m && (m.kind === 'note' ? notesOf : areasOf)(shown.value?.view2d).find((x) => x.i === m.i)?.m
const markBox = computed(() => { const m = props.preview ? null : markOf(props.mark); if (!m) return null
  if (props.mark.kind === 'area') { const [x, y, w, h] = m.rect; return { x, y, w, h, area: true } }
  const b = noteBox(m); return { x: b.x - 4, y: b.y - 2, w: b.w + 8, h: b.h + 4 } })
const newRect = computed(() => (md.value?.mode === 'new' && md.value.moved ? md.value.rect : tx.value?.rect) || null)
const gridAt = (e, p) => (e.altKey || !snapOn.value ? p.map((n) => Math.round(n)) : p.map((n) => rnd(snapGrid(n))))
/** 选中并开始拖。框带着里面的设备和文字（未摆放的不算） */
function markDown(m, e) {
  e.preventDefault(); el.value.focus({ preventScroll: true }); emit('markPick', m)
  const it = markOf(m)
  md.value = { mode: 'move', ...m, m: it, g0: at(e), c0: [e.clientX, e.clientY], d: [0, 0], moved: false, ...(m.kind === 'area' ? inside(props.layout.view2d, it.rect, props.unplaced) : { ids: [], notes: [] }) }
  listen(true)
}
function cornerDown(c, e) {
  if (props.preview || e.button !== 0 || space.value) return
  e.preventDefault(); e.stopPropagation()
  const it = markOf(props.mark)
  md.value = { mode: 'size', ...props.mark, c, m: it, rect: it.rect, g0: at(e), c0: [e.clientX, e.clientY], moved: false }; listen(true)
}
function trackMark(e) {
  const k = md.value, g = at(e)
  if (!k.moved && Math.hypot(e.clientX - k.c0[0], e.clientY - k.c0[1]) < 3) return
  if (k.mode === 'new') { md.value = { ...k, moved: true, rect: rectOf(k.p0, gridAt(e, g)) }; return }
  if (k.mode === 'size') { const [x, y, w, h] = k.m.rect; md.value = { ...k, moved: true, rect: resize(k.m.rect, k.c, gridAt(e, [(k.c % 2 ? x + w : x) + g[0] - k.g0[0], (k.c > 1 ? y + h : y) + g[1] - k.g0[1]])) }; return }
  const p = k.kind === 'note' ? k.m.at : k.m.rect, q = gridAt(e, [p[0] + g[0] - k.g0[0], p[1] + g[1] - k.g0[1]])
  md.value = { ...k, moved: true, d: [q[0] - p[0], q[1] - p[1]] }
}
function dropMark(k) {
  if (k.mode === 'new') { if (k.moved && k.rect[2] >= MIN_AREA && k.rect[3] >= MIN_AREA) startText({ kind: 'area', rect: k.rect, text: '' }); return }   // 太小：当没画，工具留着再拖
  if (!k.moved || JSON.stringify(markOf(k)) !== JSON.stringify(k.m)) return   // 拖的时候图换了（载入了别人的版本）：序号可能指到另一条，不动
  if (k.mode === 'size') { if (String(k.rect) !== String(k.m.rect)) emit('markRect', k.i, k.rect) }
  else if (k.d[0] || k.d[1]) emit('markMove', { kind: k.kind, i: k.i }, k.d, { ids: k.ids, notes: k.notes })
}
// 就地打字：{ kind, i（改已有的）| at（新文字）| rect（新框）, text }。回车 / 点别处 = 完成，Esc = 不要这次的
const tx = ref(null), txEl = ref(null)
function startText(t) { tx.value = t; nextTick(() => { txEl.value?.focus(); txEl.value?.select() }) }
function openText(m) { const it = markOf(m); if (!it) return; stop(); emit('markPick', m); startText({ ...m, text: String((m.kind === 'note' ? it.text : it.label) ?? ''), m: it }) }
function doneText(keep) {
  const t = tx.value
  if (!t) return
  const text = txEl.value?.value ?? t.text   // 直接读输入框：输入法还没上屏的字也算
  tx.value = null
  const s = text.trim()
  if (t.i != null) { if (keep && (s || t.kind === 'area')) emit('markText', { kind: t.kind, i: t.i }, s) }
  else if (keep && t.kind === 'area') emit('markAdd', 'area', { rect: t.rect, ...(s && { label: s }) })
  else if (keep && s) emit('markAdd', 'note', { at: t.at, text: s, size: 'm' })
  else emit('markCancel')
  el.value?.focus({ preventScroll: true })
}
function txKey(e) {
  e.stopPropagation()
  if (e.isComposing || e.keyCode === 229) return   // 输入法选词的回车不算完成
  if (e.key === 'Enter') { e.preventDefault(); doneText(true) } else if (e.key === 'Escape') { e.preventDefault(); doneText(false) }
}
const txStyle = computed(() => { const t = tx.value; if (!t) return null
  const z = v.value.z, px = t.kind === 'area' ? 12 : t.m ? notePx(t.m) : 16, p = t.at || (t.m ? (t.kind === 'note' ? [noteBox(t.m).x, t.m.at[1]] : labelPos(t.m)) : labelPos({ rect: t.rect })), f = Math.max(px * z, 12)
  return { left: `${(p[0] - v.value.x) * z - 7}px`, top: `${(p[1] - v.value.y) * z - f - 7}px`, fontSize: `${f}px`, width: `${Math.max(140, [...t.text].length * f + 28)}px` } })
watch(() => [props.preview, props.tool], () => { if (tx.value && (props.preview || (tx.value.i == null && !marking.value))) tx.value = null })
// 串进管道：拖的是一进一出的图元（左栏拖来的，或图上还没接管道的示意图元），中心压在一根管道上
const inlineDrag = (d) => d && (d.lib ? d.lib.kind === 'element' && !!inlinePorts(d.lib)
  : d.ids.length === 1 && props.added.includes(d.id) && !!inlinePorts(props.layout.devices.find((x) => x.id === d.id) || {}) && !props.used.some((u) => u.startsWith(`${d.id}:`)))
const insertAt = computed(() => { const d = drag.value; return d?.moved && !d.out && inlineDrag(d) ? pipeAt(d.x, d.y, 14 / v.value.z, d.ids) : null })
const insertPath = computed(() => (insertAt.value ? pathOf(insertAt.value) : null))
const MED = MEDIA

// 键盘选设备的顺序：从上到下、从左到右（同一行按 x）；不看谁画在上面，所以被整个压住的设备也排得到
const order = () => [...boxes.value].sort((a, b) => a.y - b.y || a.x - b.x || (a.id < b.id ? -1 : 1)).map((b) => b.id)
const nodeEl = (id) => el.value?.querySelector(`.tw-node[data-id="${CSS.escape(id)}"]`)
function pickKey(id) { emit('select', id); focusOn(id); nodeEl(id)?.focus({ preventScroll: true }) }
// 画布里只有一台设备能被浏览器的 Tab 停到（roving tabindex）：选中的那台，没选中就是排序的第一台；别的都是 -1。
// 这样从顶栏 Tab 进来落在第一台（不是 DOM 里的第一台），之后的 Tab 由 nav() 按坐标顺序走，到头了交还浏览器就直接出画布
// 鼠标（任何键：左键、中键、右键）按在设备上引起的聚焦不算「键盘进来」：不选中、不挪视图。按下时置上，这一轮事件处理完清掉
let byPointer = false
function ptrDown(e) {
  if (tx.value && !e.target.closest?.('.ted-text')) doneText(true)   // 打着字点别处：先记下这一笔，这一下照常算
  else if (marking.value && e.button === 0 && !space.value && !e.target.closest?.('.ted-text, .ted-minimap, .ted-float, .ted-mini, button')) {   // 点在设备上也一样：从这里开始
    e.preventDefault(); e.stopPropagation()
    const g = at(e), p = gridAt(e, g)
    if (props.tool === 'note') return startText({ kind: 'note', at: p, text: '' })
    md.value = { mode: 'new', kind: 'area', p0: p, rect: [...p, 0, 0], c0: [e.clientX, e.clientY], moved: false }; return listen(true)
  }
  if (!e.target.closest?.('.tw-node')) return; byPointer = true; setTimeout(() => { byPointer = false }) }
function roving() {
  const ids = order(), cur = ids.includes(props.selected) ? props.selected : ids[0]
  el.value?.querySelectorAll('.tw-node').forEach((n) => n.setAttribute('tabindex', n.dataset.id === cur ? '0' : '-1'))
}
watch(() => [props.selected, boxes.value, size.value.w, props.preview], roving, { flush: 'post' })
// 焦点进了某台设备：选中它（焦点和选中始终是同一台，进来就能用方向键）。从后面（右栏）⇧Tab 进来、还没选中时，落到排序的最后一台
// 焦点在哪台（画布里的选中框给它加粗，当焦点框用；渲染器自己的焦点圈在编辑器里不画，见 style）
const focusId = ref(null)
const focusOut = () => { focusId.value = null }
function focusIn(e) {
  const n = e.target.closest?.('.tw-node'), id = n?.dataset.id
  focusId.value = id || null
  if (!id || byPointer || props.preview || !order().includes(id) || props.group.includes(id)) return   // 多选里的：焦点进来不拆掉多选（方向键接着整体挪）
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
  const multi = props.group.length > 1
  if (props.mark && !id && !multi && mine(e)) {
    const st = e.shiftKey ? 1 : 10, D = { ArrowLeft: [-st, 0], ArrowRight: [st, 0], ArrowUp: [0, -st], ArrowDown: [0, st] }[k]
    if (D) { emit('markNudge', ...D); return true }
    if (k === 'Enter' || k === 'F2') { openText(props.mark); return true }
    return false
  }
  if ((!id && !multi) || !mine(e)) return false
  const st = e.shiftKey ? 1 : 10, D = {   // 设计 §3.3：方向键挪一格网格（10），⇧ 微调 1
    ArrowLeft: [-st, 0], ArrowRight: [st, 0], ArrowUp: [0, -st], ArrowDown: [0, st] }[k]
  if (D) { multi ? emit('nudgeMany', ...D) : emit('nudge', id, ...D); return true }
  if (multi) return false
  if (k === 'Enter' || k === 'F2') { emit('rename', id); return true }
  return false
}
const dialogUp = () => !!document.querySelector('[role="dialog"], [role="alertdialog"]')
function key(e) {
  if (typing(e)) return
  const mod = e.metaKey || e.ctrlKey
  const down = e.type === 'keydown', d = drag.value
  if (e.key === ' ') { space.value = down; if (down && !e.target?.closest?.('button, a')) e.preventDefault() }
  else if (e.key === 'Alt' && d?.moved) track({ clientX: d.ev.clientX, clientY: d.ev.clientY, altKey: down })   // ⌥ 按下 / 松开：当场重算吸附
  else if (!down) return
  else if (e.key === 'Escape' && !d && !bd.value && !dialogUp() && bendSel.value != null) { e.stopImmediatePropagation(); bendSel.value = null }
  else if (mod && /^[zy]$/i.test(e.key) && (d || pd.value || bd.value || md.value)) { e.preventDefault(); e.stopImmediatePropagation() }   // 手里正拖着东西：先不撤销
  else if ((e.key === 'Delete' || e.key === 'Backspace') && (bd.value || md.value)) { e.preventDefault(); e.stopImmediatePropagation() }   // 正拖着拐点、文字、框：不删
  else if ((e.key === 'Delete' || e.key === 'Backspace') && !mod && !e.repeat && !dialogUp() && bendSel.value != null && bends.value[bendSel.value - 1]) { e.preventDefault(); e.stopImmediatePropagation(); delBend() }
  else if (e.key === 'Escape' && (d || box.value || pd.value || bd.value || md.value)) { e.stopImmediatePropagation(); stop() }
  else if (e.key === 'Escape' && props.placing) { e.stopImmediatePropagation(); emit('unplace') }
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
watch(() => [size.value.w, !!props.layout], () => { if (!fitted && size.value.w && props.layout) { fitted = true; fit(); if (props.selected) focusOn(props.selected); nextTick(() => { measureStrip(); if (strip.value) { fit(); if (props.selected) focusOn(props.selected) } }) } })   // 读数卡要等图画出来才量得到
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
const isEl = computed(() => props.added.includes(props.selected))

// 小地图（§4.1，视觉稿 f2 / f4 右下）：整幅图 + 当前视窗；点一下 / 拖 = 把视窗中心挪到那里。拖动期间换算比例固定（不随视窗变而抖）
const MM = { w: 184, h: 116, pad: 6 }
const mmMap = () => {
  const f = frame2D(props.layout), [x0, y0, vw, vh] = vb.value
  const l = Math.min(f.x, x0), t = Math.min(f.y, y0), r = Math.max(f.x + f.w, x0 + vw), b = Math.max(f.y + f.h, y0 + vh)
  const k = Math.min((MM.w - 2 * MM.pad) / (r - l || 1), (MM.h - 2 * MM.pad) / (b - t || 1))
  return { k, ox: (MM.w - (r - l) * k) / 2 - l * k, oy: (MM.h - (b - t) * k) / 2 - t * k }
}
const mmDrag = shallowRef(null)
const mini = computed(() => {
  if (!props.layout?.view2d?.nodes || !size.value.w || props.preview) return null
  const m = mmDrag.value || mmMap(), [x0, y0, vw, vh] = vb.value, X = (x) => x * m.k + m.ox, Y = (y) => y * m.k + m.oy
  return { bs: boxes.value.filter((b) => !props.unplaced.includes(b.id)).map((b) => ({ id: b.id, x: X(b.x - b.w / 2), y: Y(b.y - b.h / 2), w: b.w * m.k, h: b.h * m.k,
    on: b.id === props.selected || props.group.includes(b.id) })), view: { x: X(x0), y: Y(y0), w: vw * m.k, h: vh * m.k } }
})
function mmGo(e) {
  const m = mmDrag.value, r = e.currentTarget.getBoundingClientRect?.() || mmEl.value.getBoundingClientRect()
  const gx = (e.clientX - r.left - m.ox) / m.k, gy = (e.clientY - r.top - m.oy) / m.k, z = v.value.z
  v.value = { ...v.value, x: gx - size.value.w / 2 / z, y: gy - (size.value.h - 44) / 2 / z }
}
const mmEl = ref(null)
function mmDown(e) {
  if (e.button !== 0) return
  e.preventDefault(); e.stopPropagation(); mmDrag.value = mmMap()
  const r = mmEl.value.getBoundingClientRect(), go = (ev) => mmGo({ clientX: ev.clientX, clientY: ev.clientY, currentTarget: { getBoundingClientRect: () => r } })
  const up = () => { mmDrag.value = null; removeEventListener('pointermove', go); removeEventListener('pointerup', up) }
  go(e); addEventListener('pointermove', go); addEventListener('pointerup', up)
}
// 小地图的键盘：方向键平移视窗（每次一个画布的四分之一）
function mmKey(e) {
  const D = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key]
  if (!D) return
  e.preventDefault(); e.stopPropagation()
  const z = v.value.z; v.value = { ...v.value, x: v.value.x + D[0] * size.value.w / 4 / z, y: v.value.y + D[1] * size.value.h / 4 / z }
}
</script>

<template>
  <div ref="el" class="ted-stage" :class="{ 'ted-pan': space || pan, 'ted-dragging': drag?.moved, 'ted-preview': preview, 'ted-placing': placing && !preview, 'ted-pipe-tool': tool === 'pipe' && !preview, 'ted-piping': pd, 'ted-marking': marking }" :style="dots" role="application" aria-label="孪生图画布" data-testid="twin-canvas" :data-tool="preview ? 'preview' : tool" tabindex="-1" @focusin="focusIn" @focusout="focusOut" @pointerdown.capture="ptrDown" @pointerover="over" @pointerleave="hov = null"
       @pointerdown="bgDown" @wheel.prevent="wheel" @auxclick.prevent @dblclick="dbl">
    <TwinSchematic2D v-if="layout && size.w" :layout="shown" :live="live" :view-box="vb" :svg-style="SVG_STYLE" :avoid="trayObs" @select="nodeSel" @node-pointerdown="nodeDown">
      <template #overlay>
        <g v-for="r in rings" :key="r.k" class="ted-rv" :class="{ on: r.ns.some((x) => x.on) }" pointer-events="none" data-testid="twin-ring" :data-k="r.k">
          <rect :x="r.x" :y="r.y" :width="r.w" :height="r.h" rx="10" />
          <g v-for="(x, i) in r.ns" :key="x.n" :transform="`translate(${r.x + r.w - i * 20},${r.y})`"><circle r="9" /><text y="4" text-anchor="middle">{{ x.n }}</text></g>
        </g>
        <g class="ted-ov" pointer-events="none" :style="{ fontSize: `${11 / v.z}px`, '--ted-halo': `${3 / v.z}px` }">
          <g v-if="tray" data-testid="twin-tray"><rect class="ted-tray" :x="tray.x" :y="tray.y" :width="tray.w" :height="tray.h" :rx="12" />
            <text class="ted-tray-t" :x="tray.x + 12" :y="tray.y + 18">未摆放 · {{ tray.n }}</text></g>
          <template v-if="drag?.moved">
            <rect v-if="ghost" class="ted-ghost" :x="ghost.x - ghost.w / 2" :y="ghost.y - ghost.h / 2" :width="ghost.w" :height="ghost.h" rx="10" />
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
          <g v-for="g in ghostsAt" :key="'gh' + g.id" data-testid="twin-align-ghost"><rect class="ted-ghost ted-ghost-a" :x="g.x - g.w / 2" :y="g.y - g.h / 2" :width="g.w" :height="g.h" rx="10" /></g>
          <g v-if="grouped && !preview" data-testid="twin-group" :data-n="grouped.bs.length">
            <rect class="ted-group" :x="grouped.x" :y="grouped.y" :width="grouped.w" :height="grouped.h" rx="14" />
            <rect v-for="b in grouped.bs" :key="b.id" class="ted-sel" :class="b.id === focusId && 'ted-focus'" :data-id="b.id" :x="b.x - b.w / 2 - 4" :y="b.y - b.h / 2 - 4" :width="b.w + 8" :height="b.h + 8" rx="12" />
          </g>
          <rect v-if="markBox" class="ted-sel ted-sel-m" :x="markBox.x" :y="markBox.y" :width="markBox.w" :height="markBox.h" :rx="markBox.area ? 12 : 4" data-testid="twin-mark-sel" :data-kind="mark.kind" />
          <rect v-if="newRect" class="ted-marquee" :x="newRect[0]" :y="newRect[1]" :width="newRect[2]" :height="newRect[3]" rx="12" data-testid="twin-area-new" />
          <rect v-if="boxRect" class="ted-marquee" :x="boxRect.x" :y="boxRect.y" :width="boxRect.w" :height="boxRect.h" data-testid="twin-marquee" />
          <g v-if="sel && !preview" data-testid="twin-sel" :class="drag?.hits?.length && 'ted-warn'">
            <rect class="ted-sel" :class="sel.id === focusId && 'ted-focus'" :x="sel.x - sel.w / 2 - 4" :y="sel.y - sel.h / 2 - 4" :width="sel.w + 8" :height="sel.h + 8" rx="12" />
            <rect v-for="(c, i) in [[-1, -1], [1, -1], [-1, 1], [1, 1]]" :key="i" class="ted-sel-h" :x="sel.x + c[0] * (sel.w / 2 + 4) - 3.5 / v.z" :y="sel.y + c[1] * (sel.h / 2 + 4) - 3.5 / v.z" :width="7 / v.z" :height="7 / v.z" :rx="1.5 / v.z" />
          </g>
          <path v-if="pipeSel" class="ted-pipe-sel" :d="pipeSel" data-testid="twin-pipe-sel" :data-id="pipe" />
          <path v-if="insertPath" class="ted-pipe-ins" :d="insertPath" data-testid="twin-pipe-insert" :data-id="insertAt" />
          <path v-if="rubber" class="ted-rubber" :class="`tsc-${MED[medium] ? medium : 'air'}`" :d="rubber" data-testid="twin-rubber" />
          <g v-for="(q, i) in preview ? [] : dangling" :key="'dg' + i" data-testid="twin-dangling"><circle class="ted-dangling" :cx="q.x" :cy="q.y" :r="9 / v.z" /></g>
          <circle v-if="pd?.snap" class="ted-snap" :class="pd.ok ? 'ted-snap-ok' : 'ted-snap-bad'" :cx="pd.snap.x" :cy="pd.snap.y" :r="11 / v.z" data-testid="twin-snap" :data-ok="pd.ok" />
        </g>
        <g v-if="markBox?.area && !(md?.moved && md.mode === 'move')" class="ted-bends" data-testid="twin-area-corners">
          <g v-for="c in 4" :key="c" class="ted-corner" :class="`ted-corner-${c}`" data-testid="twin-area-corner" @pointerdown="cornerDown(c - 1, $event)">
            <title>拖动改大小</title>
            <circle class="ted-port-hit" :cx="markBox.x + ((c - 1) % 2) * markBox.w" :cy="markBox.y + (c > 2 ? markBox.h : 0)" :r="12 / v.z" />
            <circle class="ted-bend-o" :cx="markBox.x + ((c - 1) % 2) * markBox.w" :cy="markBox.y + (c > 2 ? markBox.h : 0)" :r="5 / v.z" /></g>
        </g>
        <g v-if="bends.length && !drag?.moved" class="ted-bends" data-testid="twin-bends">
          <g v-for="(q, i) in bends" :key="i" class="ted-bend" :class="bendSel === i + 1 && 'ted-bend-on'" data-testid="twin-bend" :data-i="i + 1" @pointerdown="bendDown(i + 1, $event)">
            <title>拖动改走线；点一下再按 Del 删掉这个拐点</title>
            <circle class="ted-port-hit" :cx="q[0]" :cy="q[1]" :r="12 / v.z" /><circle class="ted-bend-o" :cx="q[0]" :cy="q[1]" :r="5 / v.z" /></g>
        </g>
        <g v-if="shownAnchors.length" class="ted-ports" data-testid="twin-ports">
          <g v-for="a in shownAnchors" :key="a.dev + a.x + ',' + a.y" class="ted-port" :class="{ 'ted-port-used': !a.free.length, 'ted-port-src': pd && pd.a.dev === a.dev && pd.a.x === a.x && pd.a.y === a.y }"
             :data-dev="a.dev" :data-port="a.ports[0]" :data-free="a.free.length" data-testid="twin-port" @pointerdown="portDown(a, $event)">
            <circle class="ted-port-hit" :cx="a.x" :cy="a.y" :r="12 / v.z" />
            <circle v-if="a.free.length" class="ted-port-o" :cx="a.x" :cy="a.y" :r="5 / v.z" />
            <circle v-else class="ted-port-u" :cx="a.x" :cy="a.y" :r="3 / v.z" />
            <title>{{ a.name }} · {{ a.label }}{{ a.free.length ? '' : '（已接管道）' }}</title>
          </g>
        </g>
      </template>
    </TwinSchematic2D>
    <input v-if="tx" ref="txEl" :value="tx.text" @input="tx && (tx.text = $event.target.value)" class="ted-text" :style="txStyle" :maxlength="tx.kind === 'area' ? 30 : 80" :aria-label="tx.kind === 'area' ? '区域框标题' : '文字内容'" :placeholder="tx.kind === 'area' ? '标题，可以不写' : '打字，回车完成'" data-testid="twin-text" @keydown="txKey" @blur="doneText(true)" @pointerdown.stop @dblclick.stop />
    <Transition name="ted-fade"><div v-if="marking || dragHint !== null || (placing && !preview) || pipeHint ? true : hint" class="ted-hint" :style="strip ? { top: `${strip + 14}px` } : null" :class="pd?.snap && (pd.ok ? 'ted-hint-ok' : 'ted-hint-bad')" data-testid="twin-hint">
      <template v-if="marking"><span>{{ tool === 'note' ? '在画布上点一下，直接打字 · 回车完成' : '在画布上拖出一个框 · 松开打标题' }}</span><kbd>Esc</kbd><span class="opacity-70">回到选择</span></template>
      <template v-else-if="pipeHint === 'idle'"><span>从接口拖到另一个接口 · 松开完成</span><kbd>Esc</kbd><span class="opacity-70">取消</span><kbd>V</kbd><span class="opacity-70">回到选择</span></template>
      <template v-else-if="pipeHint"><span>{{ pipeHint }}</span><kbd>Esc</kbd><span class="opacity-70">取消</span></template>
      <template v-else-if="dragHint !== null"><span v-if="dragHint">{{ dragHint }}</span><span class="opacity-70">按住</span><kbd>{{ kbd('⌥') }}</kbd><span class="opacity-70">暂时不吸附 · Esc {{ drag?.lib ? '不放了' : '放回原处' }}</span></template>
      <template v-else-if="placing && !preview"><span>在画布上点一下，放下「{{ placing.name || placing.label }}」</span><span class="opacity-70">Esc 不放了</span></template>
      <template v-else><Hand class="size-4" />{{ hint }}</template>
    </div></Transition>
    <p class="sr-only" aria-live="polite">{{ (pd && pipeHint) || dragHint || '' }}</p>
    <div v-if="snapTip && pipeHint" class="ted-tip ted-snap-tip" :class="pd.ok ? 'ted-tip-ok' : 'ted-tip-bad'" :style="{ left: snapTip.left + 'px', top: snapTip.top + 'px' }" data-testid="twin-snap-tip">{{ snapTip.text }}</div>
    <div v-if="tip" class="ted-tip" :style="{ left: tip.left + 'px', top: tip.top + 'px' }" data-testid="twin-drag-tip">{{ tip.text }}</div>
    <div v-if="bar && selected" class="ted-mini" :style="{ left: bar.left + 'px', top: bar.top + 'px' }" :data-side="bar.side" role="toolbar" :aria-label="isEl ? '选中的示意图元' : '选中的设备'" data-testid="twin-mini" @pointerdown.stop>
      <button type="button" :class="BTN" class="w-7 justify-center px-0" :title="kbd('改名（↵ / F2）')" aria-label="改名" data-testid="twin-mini-rename" @click="emit('rename', selected)"><Pencil class="size-3.5" /></button>
      <button v-if="turnable" type="button" :class="BTN" class="w-7 justify-center px-0" :title="kbd('旋转 90°（⇧R）')" aria-label="旋转 90°" data-testid="twin-mini-rotate" @click="emit('rotate', [selected])"><RotateCw class="size-3.5" /></button>
      <template v-if="isEl">
        <button type="button" :class="BTN" class="w-7 justify-center px-0" :title="kbd('再来一个（⌘D）')" aria-label="再来一个" data-testid="twin-mini-dup" @click="emit('duplicate', selected)"><Copy class="size-3.5" /></button>
        <button type="button" :class="BTN" class="w-7 justify-center px-0" title="删除（Del）" aria-label="删除" data-testid="twin-mini-delete" @click="emit('delete', selected)"><Trash2 class="size-3.5" /></button>
      </template>
      <template v-else>
        <button type="button" :class="BTN" class="w-7 justify-center px-0" title="从图上隐藏（H）" aria-label="从图上隐藏" data-testid="twin-mini-hide" @click="emit('hide', selected)"><EyeOff class="size-3.5" /></button>
        <button type="button" :class="BTN" class="w-7 justify-center px-0" :title="hand ? '回到原来的位置' : '回到自动位置'" :aria-label="hand ? '回到原来的位置' : '回到自动位置'" data-testid="twin-mini-reset" @click="emit('reset', selected)"><Undo2 class="size-3.5" /></button>
      </template>
    </div>
    <div v-if="drag?.lib && drag.moved && drag.out" class="ted-libghost" :style="{ left: drag.cx + 'px', top: drag.cy + 'px' }" data-testid="twin-lib-ghost">{{ dragName }}</div>
    <div v-if="mini" ref="mmEl" class="ted-minimap" role="group" tabindex="0" aria-label="小地图：点一下或拖动移到图上那一块，方向键平移" data-testid="twin-minimap"
         @pointerdown="mmDown" @keydown="mmKey">
      <svg :width="MM.w" :height="MM.h" aria-hidden="true">
        <rect v-for="b in mini.bs" :key="b.id" :x="b.x" :y="b.y" :width="Math.max(b.w, 2)" :height="Math.max(b.h, 2)" rx="1.5" :class="b.on ? 'ted-mm-on' : 'ted-mm-b'" />
        <rect class="ted-mm-view" :x="mini.view.x" :y="mini.view.y" :width="mini.view.w" :height="mini.view.h" rx="3" data-testid="twin-minimap-view" />
      </svg>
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
.ted-rv>rect{fill:none;stroke:var(--ui-review);stroke-width:1.75;stroke-dasharray:5 4}.ted-rv.on>rect{stroke-width:2.75}.ted-rv circle{fill:var(--ui-review)}.ted-rv text{fill:#fff;font:600 12px var(--font-sans)}[data-theme=dark] .ted-rv text{fill:#111}
.ted-stage{--ted-guide:var(--tw-guide);--ted-sel-soft:rgb(8 39 86/.05)}   /* 对齐线色 --tw-guide 在 tailwind.css，三套主题进 contrast.mjs */
:root[data-theme="dark"] .ted-stage{--ted-sel-soft:rgb(255 255 255/.07)}
.ted-stage:focus{outline:none}.ted-stage:focus-visible{outline:2px solid var(--ui-ring);outline-offset:-2px}   /* Esc 取消选中后焦点在画布本身 */
.ted-stage{position:relative;flex:1;min-width:0;overflow:hidden;touch-action:none;user-select:none;background-color:var(--tw-bg);background-image:radial-gradient(var(--tw-dot) 1px,transparent 1.2px)}
.ted-stage .tsc-root,.ted-stage .tsc-wrap{height:100%}
.ted-stage .tsc-info{position:absolute;inset:10px 10px auto;z-index:1;margin:0;pointer-events:none}
.ted-stage .tsc-info .tsc-ic{pointer-events:auto}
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
.ted-stage .tw-node[data-id="__twin-new__"]{opacity:.6}
/* 渲染器的焦点圈罩着整台（含名称行），和编辑器贴着本体的选中框叠成两个框：编辑器里不画它，焦点那台的选中框加粗当焦点框（§6 的 2 px 焦点框） */
.ted-stage .tw2d .tw-node:focus-visible>.tw-ring,.ted-stage .tw2d .tw-node:focus-visible>.tw-hit{stroke-opacity:0!important;fill-opacity:0!important}
.ted-stage .ted-sel.ted-focus{stroke-width:2.25}
.ted-stage.ted-placing,.ted-stage.ted-placing .tw-node{cursor:crosshair}
.ted-group{fill:none;stroke:var(--tw-sel);stroke-width:1.25;stroke-dasharray:5 4;vector-effect:non-scaling-stroke}
.ted-marquee{fill:color-mix(in srgb,var(--tw-sel) 8%,transparent);stroke:var(--tw-sel);stroke-width:1;stroke-dasharray:4 3;vector-effect:non-scaling-stroke}
.ted-ghost-a{stroke:var(--ted-guide)}
.ted-libghost{position:fixed;transform:translate(-50%,-50%);padding:6px 12px;border-radius:8px;background:var(--ui-card);border:1px dashed var(--tw-sel);box-shadow:0 6px 18px rgb(0 0 0/.16);font-size:13px;font-weight:500;opacity:.92;pointer-events:none;z-index:50;white-space:nowrap}
.ted-minimap{position:absolute;right:14px;bottom:14px;padding:0;border-radius:10px;background:var(--ui-card);border:1px solid var(--ui-border);box-shadow:0 2px 8px rgb(0 0 0/.08);z-index:2;cursor:pointer;line-height:0}
.ted-minimap:focus-visible{outline:2px solid var(--ui-ring);outline-offset:2px}
.ted-mm-b{fill:var(--tw-line)}.ted-mm-on{fill:var(--tw-sel)}
.ted-mm-view{fill:color-mix(in srgb,var(--tw-sel) 8%,transparent);stroke:var(--tw-sel);stroke-width:1.5}
/* F2 画管道：接口圈 10 px（点击范围 24 px）、拉线虚线用介质色、吸附绿圈 / 占用红圈、选中的管道描边、串进管道高亮、悬空端红圈 */
.ted-ports{pointer-events:all}
.ted-port{cursor:crosshair}.ted-port-used{cursor:not-allowed}
.ted-port-hit{fill:transparent;stroke:none}
.ted-port-o{fill:var(--tw-tile);stroke:var(--tw-sel);stroke-width:1.75;vector-effect:non-scaling-stroke}
.ted-port-src .ted-port-o{fill:var(--tw-sel)}
.ted-port:hover .ted-port-o{stroke-width:2.5}
.ted-bends{pointer-events:all}.ted-bend{cursor:move}
.ted-bend-o{fill:var(--tw-tile);stroke:var(--tw-sel);stroke-width:2;vector-effect:non-scaling-stroke}
.ted-ov .ted-sel-m{fill:none}
.ted-marking,.ted-marking .tw-node{cursor:crosshair}
.ted-corner-1,.ted-corner-4{cursor:nwse-resize}.ted-corner-2,.ted-corner-3{cursor:nesw-resize}
.ted-text{position:absolute;z-index:3;padding:4px 6px;border:1px solid var(--ui-ring);border-radius:6px;background:var(--ui-card);color:var(--tw-ink);outline:none;box-shadow:0 2px 8px rgb(0 0 0/.12);font-weight:500;max-width:60%}
.ted-bend:hover .ted-bend-o{stroke-width:3}.ted-bend-on .ted-bend-o{fill:var(--tw-sel)}
.ted-port-u{fill:var(--tw-line);opacity:.85}
.ted-stage.ted-pipe-tool,.ted-stage.ted-piping,.ted-stage.ted-piping .tw-node{cursor:crosshair}
.ted-rubber{fill:none;stroke:var(--m,var(--tw-air));stroke-width:4.5;stroke-dasharray:9 6;stroke-linecap:round;vector-effect:non-scaling-stroke;opacity:.9}
.ted-snap{stroke-width:1.75;vector-effect:non-scaling-stroke}
.ted-snap-ok{fill:color-mix(in srgb,var(--ui-success) 22%,transparent);stroke:var(--ui-success)}
.ted-snap-bad{fill:color-mix(in srgb,var(--ui-destructive) 18%,transparent);stroke:var(--ui-destructive)}
.ted-pipe-sel{fill:none;stroke:var(--tw-sel);stroke-width:12;stroke-opacity:.18;stroke-linecap:round;stroke-linejoin:round;vector-effect:non-scaling-stroke}
.ted-pipe-ins{fill:none;stroke:var(--tw-guide);stroke-width:12;stroke-opacity:.35;stroke-linecap:round;stroke-linejoin:round;vector-effect:non-scaling-stroke}
.ted-dangling{fill:color-mix(in srgb,var(--ui-destructive) 14%,transparent);stroke:var(--ui-destructive);stroke-width:2;vector-effect:non-scaling-stroke}
.ted-hint.ted-hint-ok{background:var(--ui-success-ink, var(--ui-success))}
.ted-hint.ted-hint-bad{background:var(--ui-destructive-ink, var(--ui-destructive))}
.ted-snap-tip{transform:translateX(-50%);font-family:var(--font-sans)}
.ted-tip-ok{background:var(--ui-success-ink, var(--ui-success))}.ted-tip-bad{background:var(--ui-destructive-ink, var(--ui-destructive))}
.ted-fade-enter-active,.ted-fade-leave-active{transition:opacity .15s}.ted-fade-enter-from,.ted-fade-leave-to{opacity:0}
@media (prefers-reduced-motion:reduce){.ted-fade-enter-active,.ted-fade-leave-active{transition:none}}
</style>
