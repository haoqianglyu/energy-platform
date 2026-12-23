<script setup>
// 坐标式 2D 工艺图（通用）：站点配置 views.2d 给出节点坐标、母管（bars）、管路折线（pipes，按拓扑 id）、区域框、环路摘要。
// 用于有环路的站（冷站：冷冻水 / 冷却水）；没有 views.2d 的站仍走自动排布（TwinProcess2D）。
// 管道按介质着色：冷冻供深蓝 / 冷冻回浅蓝、冷却供橙 / 冷却回浅橙；环路有流量且两端设备在运行时叠流向动画。
// 设备全部用和自动排布图同一套图元（nodes/*.vue，横向画法）：空压站各类、泵（Pump）、流量计（Flowmeter），其余按通用卡片（Card）。
// 管道（界面设计 3.5）：有厚度的介质色管，拐角圆角，后画的管在交叉处起小拱（跳线），跨过母管的也起拱；
// 压缩空气 / 水按 linkFlows 判有没有流，冷站环路有流量且两端设备在运行才有流向动画。
// 编辑器设计 §2（E0）：没有折线的管道按两端接口自动走线（state.js routePts，和自动排布图同一个函数）；
// 图里没有冷站类型（SCHEMATIC_ONLY）的（固化过的空压站，autoLook）按自动排布的样子画：设备占位同自动排布、信息卡留在图内、
// 水泵画卡片、总管下写压降、视窗按整幅（frame2D）。冷站照旧。
// 给编辑器用：viewBox（给了就不自己量、不自己横滑）、overlay 插槽（同一套坐标）、节点上按下指针抛 node-pointerdown（设备 id, 事件）。
import { computed, ref, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { Card } from '@/components/ui/card'
import HatchDef from './HatchDef.vue'
import FlowArrows from './FlowArrows.vue'
import TwinNode from './nodes/TwinNode.vue'
import { mapView, fmtVal, SEV_NAME, primaryValue, isCard, linkStates, flowArrows, byLabel, nodeBox, DRAWN_TYPES, MEDIA, medium, pipePath, stText,
  autoLook, frame2D, dropNote, tw } from '../../twin/state.js'
import { box2D, routes2D } from '../../twin/ports.js'
import { notesOf, areasOf, labelPos, notePx } from '../../twin/marks.js'
import { nameOf, estMark, lostSt, lostVal } from './nodes/common.js'
import { simStation } from '../../twin/sim.js'

// fit：展示模式等比缩放填满，不横滑；viewBox：[x, y, w, h]，给了就按它画（编辑器控制视窗）；svgStyle：autoLook 时 TwinProcess2D 按自动排布图的规则给的尺寸
const props = defineProps({ layout: Object, live: Object, selected: String, fit: Boolean, viewBox: { type: Array, default: null }, svgStyle: { type: Object, default: null },
  avoid: { type: Array, default: () => [] } })   // 绕行要另外避开的框（编辑器的未摆放框）：{ x, y, w, h, go }，看板不传
const emit = defineEmits(['select', 'node-pointerdown'])
const look = computed(() => autoLook(props.layout))
const measured = computed(() => !props.viewBox && !look.value)   // 视窗自己量内容（冷站，现有画法）
const ownScroll = computed(() => !props.viewBox && !props.svgStyle)   // 放不下自己横滑（给了 viewBox / svgStyle 就由外面管）
const V = computed(() => props.layout.view2d)
const notes = computed(() => notesOf(V.value)), areas = computed(() => areasOf(V.value))   // key 用序号：同名的区域框、一样的文字不撞
const W = computed(() => V.value.size?.[0] || 1400), H = computed(() => V.value.size?.[1] || 640)
const D = computed(() => props.live?.devices || {})
const byId = computed(() => Object.fromEntries(props.layout.devices.map((d) => [d.id, d])))
const LOOP_OF = { chw_s: 'chw', chw_r: 'chw', cw_s: 'cw', cw_r: 'cw' }
const EQUIP = new Set(['chiller', 'pump', 'tower'])
const states = computed(() => linkStates(props.layout, props.live))
const stl = (l) => (l === '实测' && simStation.value ? '模拟' : l)
const segs = (pts) => pts.slice(1).map((q, i) => [pts[i], q])
// 设备占位 { x, y, w, h }：autoLook 同自动排布图（boxH），否则按坐标式的规格；没有折线的管道按它自动走线
// 占位的规格在 ports.js 的 box2D（编辑器算接口位置用同一份）
const boxes = computed(() => new Map(props.layout.devices.filter((d) => V.value.nodes?.[d.id] && !V.value.bars?.[d.id]).map((dev) => {
  const [x, y] = V.value.nodes[dev.id], b = box2D(dev, look.value, V.value.nodes[dev.id]), r = b.rot && { rot: b.rot }
  return [dev.id, look.value ? { x, y, w: b.w, h: b.h, ...(b.wrap && { wrap: b.wrap }), ...r } : { x, y, w: b.w, h: b.h, kind: b.kind, ...r }]
})))
// 走线（ports.js routes2D，编辑器点选管道用同一份）：有折线照折线，没有的自动走线；同一对设备只画一根（手画的图每根都画）。
// avoid：只在 A 跑到 B 右边的绕行里用（自动排布不会出现），避开别的设备
const pipes = computed(() => {
  const drawn = [], all = routes2D(props.layout, props.avoid).map(({ p, pts }) => {
    const loop = props.live?.scene?.loops?.[LOOP_OF[p.medium]]
    const ends = [p.a[0], p.b[0]].map((id) => byId.value[id]).filter((d) => d && EQUIP.has(d.type))
    const m = medium(p.medium)
    const on = LOOP_OF[p.medium] ? !!loop?.flow && !p.bypass && ends.every((d) => D.value[d.id]?.running) : !p.bypass && states.value.get(`${p.a[0]}>${p.b[0]}`) === 'on'
    // 断数、看不出来有没有的（图例用同一个判法）
    const unk = !p.bypass && states.value.get(`${p.a[0]}>${p.b[0]}`) === 'unknown'
    return { p, pts, m, on: on && !unk, unk, over: crossesBar(pts) }
  })
  // 空压站图：几台设备共用的那段管，有气流的后画、压在上面（同 TwinProcess2D）。先排好先后再算拱，拱总在上面那根。冷站图照原来的先后
  if (look.value) all.sort((a, b) => !!a.on - !!b.on)
  return all.map(({ p, pts, m, on, unk, over }) => {
    const d = pipePath(pts, drawn)   // 跨母管不起拱（母管粗，拱像在母管上咬了个缺口）：压在母管上面直接过，靠管壳描边分开
    drawn.push(...segs(pts))
    return { id: p.id, d, pts, m, med: p.medium, on, unk, bypass: p.bypass, note: p.note, over }
  }).filter(Boolean)
})
// 管线中段穿过母管（不是接在母管上）→ 画在母管之上、在母管处起拱，读作「从母管前面跨过」，不会误读成接入
function crossesBar(pts) {
  for (const [[a, b], [c, d]] of Object.values(V.value.bars || {})) {
    for (let i = 1; i < pts.length; i++) {
      const [x1, y1] = pts[i - 1], [x2, y2] = pts[i]
      if (x1 === x2 && b === d && x1 > Math.min(a, c) && x1 < Math.max(a, c) && b > Math.min(y1, y2) + 3 && b < Math.max(y1, y2) - 3) return true
      if (y1 === y2 && a === c && y1 > Math.min(b, d) && y1 < Math.max(b, d) && a > Math.min(x1, x2) + 3 && a < Math.max(x1, x2) - 3) return true
    }
  }
  return false
}
// 流向箭头按介质分开算（冷站几种水的管沿颜色不同）
const arrows = computed(() => [...new Set(pipes.value.filter((p) => p.on).map((p) => p.m))].map((m) => ({ m, list: flowArrows(pipes.value.filter((p) => p.on && p.m === m).map((p) => p.pts)) })))
const marks = computed(() => [...new Set(pipes.value.map((p) => p.m))])
const pipesUnder = computed(() => pipes.value.filter((p) => !p.over))
const pipesOver = computed(() => pipes.value.filter((p) => p.over))
const bars = computed(() => Object.entries(V.value.bars || {}).map(([id, [a, b]]) => {
  const dev = byId.value[id], d = D.value[id]
  const lb = V.value.labels?.[id] || { at: [b[0], a[1] - 12], anchor: 'end' }
  const v = d?.values?.find((x) => x.value != null)
  const med = (props.layout.topology?.pipes || []).find((p) => p.a[0] === id || p.b[0] === id)?.medium
  return { id, a, b, dev, lb, text: `${dev?.name || id}${v ? ' · ' + (estMark(v) ? '≈' : '') + fmtVal(v) + ' ' + (v.unit || '') : ''}`, m: medium(med), alarm: d?.alarm }
}))
// 图上占着的地方（冷站放文字用）：设备、母管、管道、说明文字、母管名。r = [左, 上, 右, 下]；skip：不算哪一台
const taken = computed(() => {
  const at = (x, w, a) => (a === 'end' ? [x - w, x] : a === 'middle' ? [x - w / 2, x + w / 2] : [x, x + w]), line = (t, [x, y], a, px = 12) => { const [l, r] = at(x, tw(t, px), a); return [l, y - px, r, y + 4] }
  return [...[...boxes.value].map(([id, b]) => ({ id, r: [b.x - b.w / 2, b.y - b.h / 2, b.x + b.w / 2, b.y + b.h / 2] })),
    ...bars.value.flatMap((b) => [{ r: [Math.min(b.a[0], b.b[0]) - 7, Math.min(b.a[1], b.b[1]) - 7, Math.max(b.a[0], b.b[0]) + 7, Math.max(b.a[1], b.b[1]) + 7] }, { r: line(`${b.dev?.name || b.id} · 00.0 °C`, b.lb.at, b.lb.anchor) }]),
    ...pipes.value.flatMap((p) => segs(p.pts).map(([p1, p2]) => ({ r: [Math.min(p1[0], p2[0]) - 5, Math.min(p1[1], p2[1]) - 5, Math.max(p1[0], p2[0]) + 5, Math.max(p1[1], p2[1]) + 5] }))),
    ...[...boxes.value.keys()].flatMap((id) => { const lb = V.value.labels?.[id]; return lb ? [{ id, r: line('000.0 m³/h', lb.at, lb.anchor) }] : [] }),
    ...areas.value.filter(({ m }) => m.label).map(({ m }) => ({ r: line(m.label, labelPos(m), m.labelAt ? labelPos(m)[2] : 'start') })),
    ...notes.value.map(({ m }) => ({ r: line(m.text || '', m.at, m.anchor, notePx(m)) }))]
})
const clear = (r, skip) => !taken.value.some((t) => t.id !== skip && t.r[0] < r[2] && t.r[2] > r[0] && t.r[1] < r[3] && t.r[3] > r[1])
const pumpUp = (id) => (V.value.nodes[id][2] || 0) % 180 === 0 && props.layout.topology?.pipes_mode === 'manual'   // 管道横着穿过的泵：字写在上面
// 泵的字平常写在左边。最左边那台的字把整张图撑宽、右边又都空着时，全部改写在右边（按 150 宽算，不跟着读数变来变去）
const PUMP_W = 150
const pumpRight = computed(() => {
  if (look.value) return false
  const bs = [...boxes.value], ps = bs.filter(([id, b]) => b.kind === 'pump' && !pumpUp(id)); if (!ps.length) return false
  const left = Math.min(...ps.map(([, b]) => b.x)) - 32 - PUMP_W, rest = Math.min(...bs.filter(([id, b]) => b.kind !== 'pump' && !INFO.has(byId.value[id]?.type)).map(([, b]) => b.x - b.w / 2), ...areas.value.map((a) => a.m.rect[0]), ...bars.value.map((b) => Math.min(b.a[0], b.b[0])))
  return left < rest && ps.every(([id, b]) => clear([b.x + 30, b.y - 24, b.x + 32 + PUMP_W, b.y + 26], id))
})
// 通用卡片的大小（冷站各类）；空压站类型按自动排布图的占位（nodeBox）；泵、流量计是圆
// 没有读数的卡片（如末端区域 AHU）：不留大空框，缩成名字标签——贴着管道接入的那一侧，高度只包住接入点
function compact(id, b) {
  const ends = (props.layout.topology?.pipes || []).flatMap((p) => {
    const pts = V.value.pipes?.[p.id]
    return !pts?.length ? [] : [p.a[0] === id && pts[0], p.b[0] === id && pts[pts.length - 1]].filter(Boolean)
  })
  // 画成一根窄的竖向接入条（包住各接入口），名称写在条的另一侧、两个接入口中间
  const W = 14
  if (!ends.length) return null
  const ys = ends.map((e) => e[1]), h = Math.max(40, Math.max(...ys) - Math.min(...ys) + 24), y = (Math.max(...ys) + Math.min(...ys)) / 2
  const left = ends.every((e) => e[0] < b.x), right = ends.every((e) => e[0] > b.x)
  if (!left && !right) return null
  const x = left ? b.x - b.w / 2 + W / 2 : b.x + b.w / 2 - W / 2
  return { x, y, w: W, h, strip: left ? 'start' : 'end', top: clear([x - 46, y - h / 2 - 44, x + 46, y - h / 2 - 4], id) }   // 上面空着：名字写在条的上面，不把图撑宽
}
// 空压站图：总管下面写比湿罐低多少（同自动排布图）
const drops = computed(() => { const t = props.live?.summary?.treatment_drop, n = look.value && dropNote(props.layout, t, props.live); return n ? { [t.to]: n } : {} })
const AIR = (dev) => DRAWN_TYPES.has(dev.type) && dev.type !== 'sensor' && !isCard(dev)
// 管接头只在编辑器里画（给了 viewBox），看板上只看到管子交汇
const nodes = computed(() => props.layout.devices.filter((d) => boxes.value.has(d.id) && (d.type !== 'joint' || props.viewBox)).map((dev) => {
  const rot = V.value.nodes[dev.id][2] || 0
  const d = D.value[dev.id]
  // autoLook：和自动排布图（TwinProcess2D）给 TwinNode 的完全一样——按 isCard 画卡片（水泵也是卡片），信息卡留在图内
  if (look.value) return { dev, n: boxes.value.get(dev.id), d, v: mapView(dev, d), pv: primaryValue(dev, d), alarm: d?.alarm, card: isCard(dev), rot: boxes.value.get(dev.id).rot, drop: drops.value[dev.id] }
  const { x, y, w, h, kind } = boxes.value.get(dev.id)
  const vals = (d?.values || []).filter((v) => v.key !== 'run' && v.key !== 'fault'), info = !AIR(dev) && !kind && INFO.has(dev.type)
  const n = (!AIR(dev) && !kind && !info && !vals.length && !d?.alarm && compact(dev.id, { x, y, w, h })) || { x, y, w, h }
  return { dev, d, v: mapView(dev, d), pv: primaryValue(dev, d), alarm: d?.alarm, card: !AIR(dev) && !kind, kind, rot: kind ? rot : boxes.value.get(dev.id).rot, lb: V.value.labels?.[dev.id], up: kind === 'pump' && pumpUp(dev.id), right: kind === 'pump' && pumpRight.value,
    vals, info, n: { ...n, flush: true } }
}))
// 室外温湿度 / 配电箱这类信息卡和环路摘要不在工艺流程里：移出横滑区，图上方单独一排卡片（Fable 4c ①）
const INFO = new Set(['sensor', 'panel'])
const infoNodes = computed(() => nodes.value.filter((x) => x.info))
const flowNodes = computed(() => nodes.value.filter((x) => !x.info))
// 视窗只框住流程部分：挂载后量内容实际范围（含左侧泵标签），量到前按区域框左缘 - 140 估；
// 没有区域框（自动底图）从 0 起整幅显示（以前按 W - 140 起算，只露出最右边 140 宽）。
// 给了 viewBox 就用它；autoLook 按整幅（frame2D，同自动排布图的 w × h）
const bb = ref(null)
const content = ref(null)
const VB = computed(() => {
  if (props.viewBox) return props.viewBox
  if (look.value) { const f = frame2D(props.layout); return [f.x, f.y, f.w, f.h] }
  if (bb.value) return bb.value
  const xs = areas.value.map((a) => a.m.rect[0])
  const x0 = xs.length ? Math.max(0, Math.min(...xs, W.value) - 140) : 0
  return [x0, 0, W.value - x0, H.value]
})
function measure() {
  if (!measured.value) return
  try {
    const b = content.value?.getBBox()
    if (b && b.width > 0) {
      bb.value = [Math.floor(b.x - 4), Math.floor(b.y - 8), Math.ceil(b.width + 8), Math.ceil(b.height + 16)]
      refit()
    }
  } catch { /* 未渲染 */ }
}
// 环路摘要卡：后端场景（scene.loops）有就用；没有就拿本环路上已有测点拼——供 / 回水温度（供水侧、回水侧集管的 t）、
// 温差、流量（环路上的流量计）、运行泵数；一行都拼不出来就不显示这张卡（以前是空卡）
const loopRows = (lp) => {
  const live = props.live?.scene?.loops?.[lp.id]?.values
  if (live?.length && !(props.live.stale && live.every((v) => v.value == null))) return live.map((v) => ({ key: v.key, name: v.name, val: n(v.value, v.dp), unit: un(v.unit) }))
  const fam = String(lp.medium || '').replace(/_[sr]$/, ''), pipes = props.layout.topology?.pipes || []
  const on = (side) => new Set(pipes.filter((p) => p.medium === `${fam}_${side}`).flatMap((p) => [p.a[0], p.b[0]]))
  const all = new Set([...on('s'), ...on('r')]), devs = props.layout.devices
  const val = (id, key) => D.value[id]?.values?.find((v) => v.key === key)?.value
  // 集管归哪一侧：按连着的供 / 回水管根数多少算（分水器到集水器的旁通管不算数）
  const cnt = (id, side) => pipes.filter((p) => p.medium === `${fam}_${side}` && (p.a[0] === id || p.b[0] === id)).length
  const hdrT = (a, b) => devs.filter((d) => d.type === 'water_header' && cnt(d.id, a) > cnt(d.id, b)).map((d) => val(d.id, 't')).find((v) => v != null)
  const ts = hdrT('s', 'r'), tr = hdrT('r', 's')
  const flow = devs.filter((d) => all.has(d.id)).map((d) => D.value[d.id]?.values?.find((v) => v.key === 'flow')).find((v) => v?.value != null)
  const pumps = devs.filter((d) => d.type === 'pump' && all.has(d.id))
  const rows = []
  if (ts != null) rows.push({ key: 'ts', name: '供水温度', val: n(ts, 1), unit: '°C' })
  if (tr != null) rows.push({ key: 'tr', name: '回水温度', val: n(tr, 1), unit: '°C' })
  if (ts != null && tr != null) rows.push({ key: 'dt', name: '温差', val: n(Math.abs(tr - ts), 1), unit: 'K' })
  if (flow != null) rows.push({ key: 'f', name: '流量', val: n(flow.value, /min$/.test(flow.unit || '') ? 2 : 0), unit: flow.unit || 'm³/h' })   // 单位跟流量计走
  // 只数状态已知的泵（运行 / 停机 / 故障：故障算已知、未运行，另注台数）；离线、状态未知、没绑定数据的单独注明「状态不明」；
  // 一台都不知道就不写这行
  const stOf = (d) => D.value[d.id]?.state, known = pumps.filter((d) => ['RUN', 'STOP', 'LOAD', 'UNLOAD', 'FAULT'].includes(stOf(d)))
  const fault = known.filter((d) => stOf(d) === 'FAULT').length, unk = pumps.length - known.length
  if (known.length) rows.push({ key: 'p', name: '运行泵', val: `${known.filter((d) => stOf(d) !== 'FAULT' && D.value[d.id]?.running).length} / ${known.length}`, unit: ['台', fault && `${fault} 台故障`, unk && `${unk} 台状态不明`].filter(Boolean).join(' · ') })
  return rows
}
const loops = computed(() => (V.value.loops || []).map((lp) => ({ ...lp, rows: loopRows(lp) })).filter((lp) => lp.rows.length))
const txt = (v) => (v.value == null ? '—' : typeof v.value === 'string' ? v.value : fmtVal(v))
const n = (v, dp) => (v == null ? '—' : Number(v).toFixed(dp))
// 等宽字体缺「℃」字形，回退字体在 tspan 里被裁成「(」：图内单位统一写成 °C
const un = (u) => (u === '℃' ? '°C' : u || '')
// 比图框宽一点的整张缩进去，不横滑：最多缩到 0.9 倍，字同时放大，屏幕上仍不小于 12 像素（fs = 字放大几倍）；再放不下才横滑
const MIN_K = 0.9, fs = ref(1), boxW = ref(0)
let tries = 0
function refit(fresh) {
  if (fresh) tries = 0
  const want = measured.value && !props.fit && boxW.value && bb.value ? Math.min(1 / MIN_K, Math.max(1, bb.value[2] / boxW.value)) : 1
  if (Math.abs(want - fs.value) < 0.002 || ++tries > 6) return   // 字大了图会再宽一点：量几遍就稳
  fs.value = want; nextTick(measure)
}
const minW = computed(() => (ownScroll.value ? VB.value[2] / (measured.value ? fs.value : 1) : 0))
const wrap = ref(null), over = ref(false), scrolled = ref(false)
let ro = null, aimed = false
// 放不下需横滑时，初始位置让第一台告警设备（卡片、泵、空压站图元都算）整台露出（默认视图要看得到告警）
function aim() {
  const el = wrap.value
  if (aimed || !el || !over.value) return
  const a = flowNodes.value.find((x) => x.alarm)
  if (!a && !props.live) return
  aimed = true
  const k = el.scrollWidth / VB.value[2]
  // 没有告警：对齐到最左边的设备（左边不留一大片空白）；泵的字写在左边，连字一起露出来
  if (!a) { el.scrollLeft = Math.max(0, (Math.min(...flowNodes.value.map((x) => x.n.x - (x.kind === 'pump' && !x.up && !x.right ? 32 + 150 : x.n.w / 2))) - VB.value[0]) * k - 12); return }
  const right = (a.n.x + (a.right ? 32 + PUMP_W + 20 : a.n.w / 2) - VB.value[0]) * k   // 泵的字写在右边的，连字一起露出来
  if (right > el.clientWidth - 48) el.scrollLeft = right - el.clientWidth + 56
}
const onScroll = () => { scrolled.value = (wrap.value?.scrollLeft || 0) > 4 }
onMounted(() => {
  measure()
  ro = new ResizeObserver(([e]) => { boxW.value = e.contentRect.width; refit(true) })
  if (wrap.value) ro.observe(wrap.value)
})
watch([boxW, minW], () => { over.value = ownScroll.value && !props.fit && boxW.value > 0 && boxW.value < minW.value - 1; nextTick(aim) })
watch(() => [props.layout, props.viewBox], () => { tries = 0; nextTick(measure) })   // 编辑器把 viewBox 拿掉后重新量
watch(() => flowNodes.value.map((x) => x.n.strip || '').join(), () => { tries = 0; nextTick(measure) })   // 末端来了告警，窄条变回卡片：重新量
watch(() => !!props.live, () => { tries = 0; nextTick(() => { measure(); aim() }) })
onBeforeUnmount(() => ro?.disconnect())
const clsColor = (c) => ({ good: 'var(--st-good)', crit: 'var(--st-crit)', warn: 'var(--st-warn)' }[c] || 'var(--st-off)')
const MED_COLOR = { chw_s: '#2f86e8', chw_r: '#7db6ee', cw_s: '#e0802a', cw_r: '#e9b07a' }
const sel = (id) => emit('select', id)
const down = (e, id) => emit('node-pointerdown', id, e)
const key = (e, id) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); sel(id) } }
</script>

<template>
  <div class="tsc-root" :class="{ 'tw2d-held': live?.stale }">
  <div v-if="infoNodes.length || loops.length" class="tsc-info">
    <Card v-for="x in infoNodes" :key="x.dev.id" role="button" tabindex="0" class="tsc-ic gap-1 px-3 py-2.5 text-left" :class="{ 'tsc-ic-sel': selected === x.dev.id, 'tsc-ic-al': x.alarm }" :style="{ '--glow': clsColor(x.v.cls) }"
          :aria-label="`${nameOf(x.dev)}：${stl(x.v.label)}`" @click="sel(x.dev.id)" @keydown="key($event, x.dev.id)">
      <div class="flex items-baseline justify-between gap-2">
        <span class="truncate text-[13px] font-semibold" :title="nameOf(x.dev)">{{ nameOf(x.dev) }}</span>
        <span v-if="x.v.st !== 'meas'" class="flex-none whitespace-nowrap text-xs font-medium" :style="{ color: clsColor(x.v.cls) }">{{ lostSt(x) || stText(stl(x.v.label)) }}</span>
      </div>
      <div v-for="v in x.vals.slice(0, 4)" :key="v.key" class="flex justify-between gap-2 text-xs">
        <span class="truncate text-muted-foreground">{{ v.label }}</span>
        <span class="whitespace-nowrap font-mono">{{ estMark(v) ? '≈' : '' }}{{ lostVal(x, v) || txt(v) }} <span class="text-muted-foreground">{{ un(v.unit) }}</span></span>
      </div>
      <div v-if="x.alarm" class="tsc-alarm text-xs font-semibold text-destructive-ink" :title="x.alarm.title">{{ SEV_NAME[x.alarm.severity] }} · {{ x.alarm.title }}</div>
    </Card>
    <Card v-for="lp in loops" :key="lp.id" class="tsc-ic gap-1 px-3 py-2.5">
      <div class="flex items-center gap-2">
        <span class="tsc-lp-bar" :style="{ background: MED_COLOR[lp.medium] }" />
        <span class="text-[13px] font-semibold">{{ lp.label }}</span>
      </div>
      <div v-for="v in lp.rows" :key="v.key" class="flex justify-between gap-2 text-xs">
        <span class="text-muted-foreground">{{ v.name }}</span>
        <span class="whitespace-nowrap font-mono">{{ v.val }} <span class="text-muted-foreground">{{ v.unit }}</span></span>
      </div>
    </Card>
  </div>
  <div ref="wrap" class="tsc-wrap" :class="{ 'tsc-ext': !ownScroll, 'tsc-scroll': over, 'tsc-scrolled': over && scrolled }" @scroll.passive="onScroll">
    <svg class="tsc" :class="{ 'tsc-sm': fs > 1 }" :viewBox="VB.join(' ')" :style="svgStyle || (ownScroll ? { minWidth: minW + 'px', ...(measured && !fit && { maxWidth: VB[2] * 1.35 + 'px', marginInline: 'auto' }), ...(fs > 1 && { '--fs': fs }) } : null)" role="group" :aria-label="`${layout.station_name || ''} 工艺流程图`">
      <defs>
        <HatchDef />
        <marker v-for="m in marks" :id="`tsc-a-${m}`" :key="m" :class="`tsc-${m}`" viewBox="0 0 8 8" refX="6" refY="4" markerUnits="userSpaceOnUse" markerWidth="8" markerHeight="8" orient="auto">
          <path class="tsc-arrow" d="M0,0 L8,4 L0,8 Z" />
        </marker>
      </defs>
      <g ref="content">
      <g v-for="{ m: a, i } in areas" :key="i" class="tsc-area">
        <rect :x="a.rect[0]" :y="a.rect[1]" :width="a.rect[2]" :height="a.rect[3]" rx="12" />
        <text :x="labelPos(a)[0]" :y="labelPos(a)[1]" :text-anchor="a.labelAt ? labelPos(a)[2] || 'start' : null">{{ a.label }}</text>
      </g>
      <!-- 管道：外沿 + 内芯的介质色，运行中叠流向动画；先画的在下面，后画的在交叉处起拱 -->
      <g v-for="p in [...pipesUnder, null, ...pipesOver]" :key="p ? p.id : '_bars'">
        <template v-if="p">
          <path v-if="!p.unk" class="tsc-case" :class="[`tsc-${p.m}`, { 'tsc-off': !p.on, 'tsc-bp': p.bypass }]" :d="p.d" />
          <path class="tsc-pipe" :class="[`tsc-${p.m}`, { 'tsc-off': !p.on, 'tsc-unk': p.unk, 'tsc-bp': p.bypass }]" :d="p.d" :marker-end="look || p.unk ? null : `url(#tsc-a-${p.m})`"><title>{{ MEDIA[p.med] || '' }}{{ p.note ? '：' + p.note : '' }}</title></path>
          <path v-if="p.on" class="tsc-flow" :d="p.d" />
        </template>
        <template v-else><g v-for="b in bars" :key="b.id" class="tsc-node" :class="{ 'tsc-sel': selected === b.id }" role="button" tabindex="0" :aria-label="b.text" @click="sel(b.id)" @keydown="key($event, b.id)" @pointerdown="down($event, b.id)">
          <line class="tsc-hit" :x1="b.a[0]" :y1="b.a[1]" :x2="b.b[0]" :y2="b.b[1]" />
          <line class="tsc-bar-case" :class="`tsc-${b.m}`" :x1="b.a[0]" :y1="b.a[1]" :x2="b.b[0]" :y2="b.b[1]" />
          <line class="tsc-bar" :class="[`tsc-${b.m}`, { 'tsc-bar-alarm': b.alarm }]" :x1="b.a[0]" :y1="b.a[1]" :x2="b.b[0]" :y2="b.b[1]" />
          <text class="tsc-lbl" :x="b.lb.at[0]" :y="b.lb.at[1]" :text-anchor="b.lb.anchor || 'start'">{{ b.text }}</text>
        </g></template>
      </g>
      <text v-for="p in pipes.filter((q) => q.bypass && look)" :key="'bp' + p.id" class="tsc-note" :x="byLabel(p.pts).x" :y="byLabel(p.pts).y" text-anchor="middle">旁通 · 常闭</text>
      <FlowArrows v-for="a in arrows" :key="a.m" :list="a.list" :m="a.m" />
      <text v-for="{ m: t, i } in notes" :key="i" class="tsc-note" :style="t.size ? { fontSize: `${Math.max(notePx(t), 12 * fs)}px` } : null" :x="t.at[0]" :y="t.at[1]" :text-anchor="t.anchor || 'start'">{{ t.text }}</text>
      <g class="tw2d">
        <TwinNode v-for="x in flowNodes" :held="live?.stale" :key="x.dev.id" :x="x" :o="(x.rot || 0) % 180 && !x.kind ? 'v' : 'h'" :selected="selected === x.dev.id" @select="sel" @pointerdown="down($event, x.dev.id)" />
      </g>
      </g>
      <!-- 编辑器的叠加层（选中框、对齐线、接口圈）：和图同一套坐标，不算进内容范围 -->
      <slot name="overlay" :view-box="VB" />
    </svg>
  </div>
  <div v-if="over" class="tsc-legend"><span class="tsc-hint">← 横向滑动查看全图 →</span></div>
  </div>
</template>

<style>
.tsc-wrap{width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain}
/* 横滑由外面管（TwinProcess2D 的 .tw2d-scroll / 编辑器）：这里不再套一层滚动框——否则可见区被裁到外层内边距以内（比自动排布图窄约 8 px），SVG 栅格化也和自动排布图不同 */
.tsc-wrap.tsc-ext{overflow:visible}
.tsc{display:block;width:100%;height:auto}
.tsc-scroll{-webkit-mask-image:linear-gradient(to right,#000 calc(100% - 40px),transparent);mask-image:linear-gradient(to right,#000 calc(100% - 40px),transparent)}
.tsc-scrolled{-webkit-mask-image:linear-gradient(to right,transparent,#000 40px,#000 calc(100% - 40px),transparent);mask-image:linear-gradient(to right,transparent,#000 40px,#000 calc(100% - 40px),transparent)}
.tw2d-bleed .tsc-info,.tw2d-bleed .tsc-legend{margin-inline:8px}
.tsc-info{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:8px;margin-bottom:10px}
@media (max-width:600px){.tsc-info{grid-template-columns:repeat(2,minmax(0,1fr))}.tsc-info .tsc-ic{padding-inline:10px}}
.tsc-info .tsc-ic{font-family:var(--font-sans);cursor:default}
.tsc-info [role=button].tsc-ic{cursor:pointer}
.tsc-info .tsc-ic-sel{outline:2px solid var(--tw-sel);outline-offset:-1px}
.tsc-info .tsc-ic-al{border-color:var(--st-crit)}
.tsc-legend{display:flex;justify-content:flex-end;margin-top:6px;font-size:12px;color:var(--tw-muted)}
.tsc-lp-bar{display:inline-block;width:24px;height:6px;border-radius:3px;flex:none}
.tsc .tsc-note{font-size:12px;fill:var(--tw-muted)}
/* 图缩小时字反过来放大：屏幕上不小于 12 */
.tsc.tsc-sm text:not(.tw-tag):not(.tw-val),.tsc.tsc-sm tspan.tw-st{font-size:calc(12px*var(--fs,1))}
.tsc.tsc-sm .tw-tag{font-size:max(13px,calc(12px*var(--fs,1)))}
.tsc .tsc-bar-case{stroke:var(--me,color-mix(in srgb,var(--m) 68%,#000));stroke-width:14;stroke-linecap:round}
.tsc .tsc-bar{stroke:var(--m);stroke-width:11;stroke-linecap:round}
.tsc .tsc-bar-alarm{stroke-dasharray:10 4}
.tsc .tsc-hit{fill:transparent;stroke:transparent;stroke-width:24;cursor:pointer}
.tsc .tsc-area rect{fill:color-mix(in srgb,var(--tw-ink) 3%,transparent);stroke:var(--tw-line);stroke-dasharray:4 3}
.tsc .tsc-area text{font-size:12px;font-weight:600;fill:var(--tw-ink2)}
.tsc .tsc-lbl{font-size:12px;font-weight:600;fill:var(--tw-ink2)}
.tsc .tsc-node{cursor:pointer;outline:none}
.tsc .tsc-sel .tsc-bar-case,.tsc .tsc-node:focus-visible .tsc-bar-case{stroke:var(--tw-sel);stroke-width:17}
</style>
