<script setup>
// 坐标式 2D 工艺图（通用）：站点配置 views.2d 给出节点坐标、母管（bars）、管路折线（pipes，按拓扑 id）、区域框、环路摘要。
// 用于有环路的站（冷站：冷冻水 / 冷却水）；没有 views.2d 的站仍走自动排布（TwinProcess2D）。
// 管道按介质着色：冷冻供深蓝 / 冷冻回浅蓝、冷却供橙 / 冷却回浅橙；环路有流量且两端设备在运行时叠流向动画。
// 设备全部用和自动排布图同一套图元（nodes/*.vue，横向画法）：空压站各类、泵（Pump）、流量计（Flowmeter），其余按通用卡片（Card）。
// 管道（界面设计 3.5）：有厚度的介质色管，拐角圆角，后画的管在交叉处起小拱（跳线），跨过母管的也起拱；
// 压缩空气 / 水按 linkFlows 判有没有流，冷站环路有流量且两端设备在运行才有流向动画。
import { computed, ref, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { Card } from '@/components/ui/card'
import TwinNode from './nodes/TwinNode.vue'
import { devView, fmtVal, SEV_NAME, primaryValue, isCard, linkFlows, nodeBox, DRAWN_TYPES, MEDIA, medium, pipePath, stText } from '../../twin/state.js'
import { simStation } from '../../twin/sim.js'

const props = defineProps({ layout: Object, live: Object, selected: String, fit: Boolean })   // fit：展示模式等比缩放填满，不横滑
const emit = defineEmits(['select'])
const V = computed(() => props.layout.view2d)
const W = computed(() => V.value.size?.[0] || 1400), H = computed(() => V.value.size?.[1] || 640)
const D = computed(() => props.live?.devices || {})
const byId = computed(() => Object.fromEntries(props.layout.devices.map((d) => [d.id, d])))
const LOOP_OF = { chw_s: 'chw', chw_r: 'chw', cw_s: 'cw', cw_r: 'cw' }
const EQUIP = new Set(['chiller', 'pump', 'tower'])
const flows = computed(() => linkFlows(props.layout, props.live))
const stl = (l) => (l === '实测' && simStation.value ? '模拟' : l)
const segs = (pts) => pts.slice(1).map((q, i) => [pts[i], q])
const pipes = computed(() => {
  const drawn = []
  return (props.layout.topology?.pipes || []).map((p) => {
    const pts = V.value.pipes?.[p.id]
    if (!pts) return null
    const loop = props.live?.scene?.loops?.[LOOP_OF[p.medium]]
    const ends = [p.a[0], p.b[0]].map((id) => byId.value[id]).filter((d) => d && EQUIP.has(d.type))
    const m = medium(p.medium)
    const on = LOOP_OF[p.medium] ? !!loop?.flow && !p.bypass && ends.every((d) => D.value[d.id]?.running) : !p.bypass && !!flows.value.get(`${p.a[0]}>${p.b[0]}`)
    const over = crossesBar(pts)
    const d = pipePath(pts, drawn)   // 跨母管不起拱（母管粗，拱像在母管上咬了个缺口）：压在母管上面直接过，靠管壳描边分开
    drawn.push(...segs(pts))
    return { id: p.id, d, m, med: p.medium, on, bypass: p.bypass, note: p.note, over }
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
const marks = computed(() => [...new Set(pipes.value.map((p) => p.m))])
const pipesUnder = computed(() => pipes.value.filter((p) => !p.over))
const pipesOver = computed(() => pipes.value.filter((p) => p.over))
const bars = computed(() => Object.entries(V.value.bars || {}).map(([id, [a, b]]) => {
  const dev = byId.value[id], d = D.value[id]
  const lb = V.value.labels?.[id] || { at: [b[0], a[1] - 12], anchor: 'end' }
  const v = d?.values?.find((x) => x.value != null)
  const med = (props.layout.topology?.pipes || []).find((p) => p.a[0] === id || p.b[0] === id)?.medium
  return { id, a, b, dev, lb, text: `${dev?.name || id}${v ? ' · ' + fmtVal(v) + ' ' + (v.unit || '') : ''}`, m: medium(med), alarm: d?.alarm }
}))
// 通用卡片的大小（冷站各类）；空压站类型按自动排布图的占位（nodeBox）；泵、流量计是圆
const SIZE = { chiller: [196, 106], tower: [176, 96], zone: [150, 140], panel: [220, 104], sensor: [220, 86] }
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
  return { x: left ? b.x - b.w / 2 + W / 2 : b.x + b.w / 2 - W / 2, y, w: W, h, strip: left ? 'start' : 'end' }
}
const AIR = (dev) => DRAWN_TYPES.has(dev.type) && dev.type !== 'sensor' && !isCard(dev)
const nodes = computed(() => props.layout.devices.filter((d) => V.value.nodes?.[d.id] && !V.value.bars?.[d.id]).map((dev) => {
  const [x, y, rot = 0] = V.value.nodes[dev.id]
  const d = D.value[dev.id]
  const kind = AIR(dev) ? undefined : dev.type === 'pump' ? 'pump' : dev.template === 'flowmeter.emf' ? 'fm' : undefined
  const [w, h] = AIR(dev) ? nodeBox(dev.type) : kind === 'pump' ? [60, 60] : kind === 'fm' ? [44, 44] : SIZE[dev.type] || [200, 90]
  const vals = (d?.values || []).filter((v) => v.key !== 'run' && v.key !== 'fault'), info = !AIR(dev) && !kind && INFO.has(dev.type)
  const n = (!AIR(dev) && !kind && !info && !vals.length && !d?.alarm && compact(dev.id, { x, y, w, h })) || { x, y, w, h }
  return { dev, d, v: devView(dev, d), pv: primaryValue(dev, d), alarm: d?.alarm, card: !AIR(dev) && !kind, kind, rot, lb: V.value.labels?.[dev.id],
    vals, info, n: { ...n, flush: true } }
}))
// 室外温湿度 / 配电箱这类信息卡和环路摘要不在工艺流程里：移出横滑区，图上方单独一排卡片（Fable 4c ①）
const INFO = new Set(['sensor', 'panel'])
const infoNodes = computed(() => nodes.value.filter((x) => x.info))
const flowNodes = computed(() => nodes.value.filter((x) => !x.info))
// 视窗只框住流程部分：挂载后量内容实际范围（含左侧泵标签），量到前按区域框左缘 - 140 估；
// 没有区域框（自动底图）从 0 起整幅显示（以前按 W - 140 起算，只露出最右边 140 宽）
const bb = ref(null)
const content = ref(null)
const VB = computed(() => {
  if (bb.value) return bb.value
  const xs = (V.value.areas || []).map((a) => a.rect[0])
  const x0 = xs.length ? Math.max(0, Math.min(...xs, W.value) - 140) : 0
  return [x0, 0, W.value - x0, H.value]
})
function measure() {
  try {
    const b = content.value?.getBBox()
    if (b && b.width > 0) bb.value = [Math.floor(b.x - 12), Math.floor(b.y - 8), Math.ceil(b.width + 24), Math.ceil(b.height + 16)]
  } catch { /* 未渲染 */ }
}
// 环路摘要卡：后端场景（scene.loops）有就用；没有就拿本环路上已有测点拼——供 / 回水温度（供水侧、回水侧集管的 t）、
// 温差、流量（环路上的流量计）、运行泵数；一行都拼不出来就不显示这张卡（以前是空卡）
const loopRows = (lp) => {
  const live = props.live?.scene?.loops?.[lp.id]?.values
  if (live?.length) return live.map((v) => ({ key: v.key, name: v.name, val: n(v.value, v.dp), unit: un(v.unit) }))
  const fam = String(lp.medium || '').replace(/_[sr]$/, ''), pipes = props.layout.topology?.pipes || []
  const on = (side) => new Set(pipes.filter((p) => p.medium === `${fam}_${side}`).flatMap((p) => [p.a[0], p.b[0]]))
  const all = new Set([...on('s'), ...on('r')]), devs = props.layout.devices
  const val = (id, key) => D.value[id]?.values?.find((v) => v.key === key)?.value
  // 集管归哪一侧：按连着的供 / 回水管根数多少算（分水器到集水器的旁通管不算数）
  const cnt = (id, side) => pipes.filter((p) => p.medium === `${fam}_${side}` && (p.a[0] === id || p.b[0] === id)).length
  const hdrT = (a, b) => devs.filter((d) => d.type === 'water_header' && cnt(d.id, a) > cnt(d.id, b)).map((d) => val(d.id, 't')).find((v) => v != null)
  const ts = hdrT('s', 'r'), tr = hdrT('r', 's')
  const flow = devs.filter((d) => all.has(d.id)).map((d) => val(d.id, 'flow')).find((v) => v != null)
  const pumps = devs.filter((d) => d.type === 'pump' && all.has(d.id))
  const rows = []
  if (ts != null) rows.push({ key: 'ts', name: '供水温度', val: n(ts, 1), unit: '°C' })
  if (tr != null) rows.push({ key: 'tr', name: '回水温度', val: n(tr, 1), unit: '°C' })
  if (ts != null && tr != null) rows.push({ key: 'dt', name: '温差', val: n(Math.abs(tr - ts), 1), unit: 'K' })
  if (flow != null) rows.push({ key: 'f', name: '流量', val: n(flow, 0), unit: 'm³/h' })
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
const minW = computed(() => VB.value[2] * 11 / 12)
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
  // 没有告警：对齐到最左边的设备（左边不留一大片空白）
  if (!a) { el.scrollLeft = Math.max(0, (Math.min(...flowNodes.value.map((x) => x.n.x - x.n.w / 2)) - VB.value[0]) * k - 12); return }
  const right = (a.n.x + a.n.w / 2 - VB.value[0]) * k
  if (right > el.clientWidth - 48) el.scrollLeft = right - el.clientWidth + 56
}
const onScroll = () => { scrolled.value = (wrap.value?.scrollLeft || 0) > 4 }
onMounted(() => {
  measure()
  ro = new ResizeObserver(([e]) => { over.value = !props.fit && e.contentRect.width < minW.value - 1; nextTick(aim) })
  if (wrap.value) ro.observe(wrap.value)
})
watch(() => props.layout, () => nextTick(measure))
watch(() => !!props.live, () => nextTick(() => { measure(); aim() }))
onBeforeUnmount(() => ro?.disconnect())
const clsColor = (c) => ({ good: 'var(--st-good)', crit: 'var(--st-crit)', warn: 'var(--st-warn)' }[c] || 'var(--st-off)')
const MED_COLOR = { chw_s: '#2f86e8', chw_r: '#7db6ee', cw_s: '#e0802a', cw_r: '#e9b07a' }
const sel = (id) => emit('select', id)
const key = (e, id) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); sel(id) } }
</script>

<template>
  <div class="tsc-root">
  <div v-if="infoNodes.length || loops.length" class="tsc-info">
    <Card v-for="x in infoNodes" :key="x.dev.id" role="button" tabindex="0" class="tsc-ic gap-1 px-3 py-2.5 text-left" :class="{ 'tsc-ic-sel': selected === x.dev.id, 'tsc-ic-al': x.alarm }" :style="{ '--glow': clsColor(x.v.cls) }"
          :aria-label="`${x.dev.tag || ''} ${x.dev.name}：${stl(x.v.label)}`" @click="sel(x.dev.id)" @keydown="key($event, x.dev.id)">
      <div class="flex items-baseline justify-between gap-2">
        <span class="font-mono text-[13px] font-semibold">{{ x.dev.tag }}</span>
        <span class="text-xs font-medium" :style="{ color: clsColor(x.v.cls) }">{{ stText(stl(x.v.label)) }}</span>
      </div>
      <div class="truncate text-xs text-muted-foreground">{{ x.dev.name }}</div>
      <div v-for="v in x.vals.slice(0, 4)" :key="v.key" class="flex justify-between gap-2 text-xs">
        <span class="truncate text-muted-foreground">{{ v.label }}<span v-if="v.kind === 'estimated'"> 估</span></span>
        <span class="whitespace-nowrap font-mono">{{ txt(v) }} <span class="text-muted-foreground">{{ un(v.unit) }}</span></span>
      </div>
      <div v-if="x.alarm" class="text-xs font-semibold text-destructive-ink" :title="x.alarm.title">{{ SEV_NAME[x.alarm.severity] }} · {{ x.alarm.title }}</div>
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
  <div ref="wrap" class="tsc-wrap" :class="{ 'tsc-scroll': over, 'tsc-scrolled': over && scrolled }" @scroll.passive="onScroll">
    <svg class="tsc" :viewBox="VB.join(' ')" :style="{ minWidth: minW + 'px' }" role="group" :aria-label="`${layout.station_name || ''} 工艺流程图`">
      <defs>
        <marker v-for="m in marks" :id="`tsc-a-${m}`" :key="m" :class="`tsc-${m}`" viewBox="0 0 8 8" refX="6" refY="4" markerUnits="userSpaceOnUse" markerWidth="8" markerHeight="8" orient="auto">
          <path class="tsc-arrow" d="M0,0 L8,4 L0,8 Z" />
        </marker>
      </defs>
      <g ref="content">
      <g v-for="a in V.areas || []" :key="a.label" class="tsc-area">
        <rect :x="a.rect[0]" :y="a.rect[1]" :width="a.rect[2]" :height="a.rect[3]" rx="12" />
        <text v-if="a.labelAt" :x="a.labelAt[0]" :y="a.labelAt[1]" :text-anchor="a.labelAt[2] || 'start'">{{ a.label }}</text>
        <text v-else :x="a.rect[0] + 10" :y="a.rect[1] + a.rect[3] - 8">{{ a.label }}</text>
      </g>
      <!-- 管道：外沿 + 内芯的介质色，运行中叠流向动画；先画的在下面，后画的在交叉处起拱 -->
      <g v-for="p in [...pipesUnder, null, ...pipesOver]" :key="p ? p.id : '_bars'">
        <template v-if="p">
          <path class="tsc-case" :class="[`tsc-${p.m}`, { 'tsc-off': !p.on, 'tsc-bp': p.bypass }]" :d="p.d" />
          <path class="tsc-pipe" :class="[`tsc-${p.m}`, { 'tsc-off': !p.on, 'tsc-bp': p.bypass }]" :d="p.d" :marker-end="`url(#tsc-a-${p.m})`"><title>{{ MEDIA[p.med] || '' }}{{ p.note ? '：' + p.note : '' }}</title></path>
          <path v-if="p.on" class="tsc-flow" :d="p.d" />
        </template>
        <template v-else><g v-for="b in bars" :key="b.id" class="tsc-node" :class="{ 'tsc-sel': selected === b.id }" role="button" tabindex="0" :aria-label="b.text" @click="sel(b.id)" @keydown="key($event, b.id)">
          <line class="tsc-hit" :x1="b.a[0]" :y1="b.a[1]" :x2="b.b[0]" :y2="b.b[1]" />
          <line class="tsc-bar-case" :class="`tsc-${b.m}`" :x1="b.a[0]" :y1="b.a[1]" :x2="b.b[0]" :y2="b.b[1]" />
          <line class="tsc-bar" :class="[`tsc-${b.m}`, { 'tsc-bar-alarm': b.alarm }]" :x1="b.a[0]" :y1="b.a[1]" :x2="b.b[0]" :y2="b.b[1]" />
          <text class="tsc-lbl" :x="b.lb.at[0]" :y="b.lb.at[1]" :text-anchor="b.lb.anchor || 'start'">{{ b.text }}</text>
        </g></template>
      </g>
      <text v-for="t in V.notes || []" :key="t.text" class="tsc-note" :x="t.at[0]" :y="t.at[1]" :text-anchor="t.anchor || 'start'">{{ t.text }}</text>
      <g class="tw2d">
        <TwinNode v-for="x in flowNodes" :key="x.dev.id" :x="x" :selected="selected === x.dev.id" @select="sel" />
      </g>
      </g>
    </svg>
  </div>
  <div v-if="over" class="tsc-legend"><span class="tsc-hint">← 横向滑动查看全图 →</span></div>
  </div>
</template>

<style>
.tsc-wrap{width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain}
.tsc{display:block;width:100%;height:auto}
.tsc-scroll{-webkit-mask-image:linear-gradient(to right,#000 calc(100% - 40px),transparent);mask-image:linear-gradient(to right,#000 calc(100% - 40px),transparent)}
.tsc-scrolled{-webkit-mask-image:linear-gradient(to right,transparent,#000 40px,#000 calc(100% - 40px),transparent);mask-image:linear-gradient(to right,transparent,#000 40px,#000 calc(100% - 40px),transparent)}
.tsc-info{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:8px;margin-bottom:10px}
@media (max-width:600px){.tsc-info{grid-template-columns:repeat(2,minmax(0,1fr))}.tsc-info .tsc-ic{padding-inline:10px}}
.tsc-info .tsc-ic{font-family:var(--font-sans);cursor:default}
.tsc-info [role=button].tsc-ic{cursor:pointer}
.tsc-info .tsc-ic-sel{outline:2px solid var(--tw-sel);outline-offset:-1px}
.tsc-info .tsc-ic-al{border-color:var(--st-crit)}
.tsc-legend{display:flex;justify-content:flex-end;margin-top:6px;font-size:12px;color:var(--tw-muted)}
.tsc-lp-bar{display:inline-block;width:24px;height:6px;border-radius:3px;flex:none}
.tsc .tsc-note{font-size:12px;fill:var(--tw-muted)}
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
