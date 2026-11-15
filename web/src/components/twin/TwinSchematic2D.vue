<script setup>
// 坐标式 2D 工艺图（通用）：站点配置 views.2d 给出节点坐标、母管（bars）、管路折线（pipes，按拓扑 id）、区域框、环路摘要。
// 用于有环路的站（冷站：冷冻水 / 冷却水）；没有 views.2d 的站仍走自动排布（TwinProcess2D）。
// 管道按介质着色：冷冻供深蓝 / 冷冻回浅蓝、冷却供橙 / 冷却回浅橙；环路有流量且两端设备在运行时叠流向动画。
import { computed, ref, onMounted, onBeforeUnmount } from 'vue'
import { view, fmtVal, SEV_NAME } from '../../twin/state.js'
import { simStation } from '../../twin/sim.js'

const props = defineProps({ layout: Object, live: Object, selected: String })
const emit = defineEmits(['select'])
const V = computed(() => props.layout.view2d)
const W = computed(() => V.value.size?.[0] || 1400), H = computed(() => V.value.size?.[1] || 640)
const D = computed(() => props.live?.devices || {})
const byId = computed(() => Object.fromEntries(props.layout.devices.map((d) => [d.id, d])))
const LOOP_OF = { chw_s: 'chw', chw_r: 'chw', cw_s: 'cw', cw_r: 'cw' }
const EQUIP = new Set(['chiller', 'pump', 'tower'])
const MED = { chw_s: '冷冻水供水', chw_r: '冷冻水回水', cw_s: '冷却水供水', cw_r: '冷却水回水' }
const stl = (l) => (l === '实测' && simStation.value ? '模拟' : l)
const pipes = computed(() => (props.layout.topology?.pipes || []).map((p) => {
  const pts = V.value.pipes?.[p.id]
  if (!pts) return null
  const loop = props.live?.scene?.loops?.[LOOP_OF[p.medium]]
  const ends = [p.a[0], p.b[0]].map((id) => byId.value[id]).filter((d) => d && EQUIP.has(d.type))
  const on = !!loop?.flow && !p.bypass && ends.every((d) => D.value[d.id]?.running)
  return { id: p.id, d: 'M' + pts.map((q) => q.join(',')).join(' L'), m: p.medium, on, bypass: p.bypass, note: p.note, over: crossesBar(pts) }
}).filter(Boolean))
// 管线中段穿过母管（不是接在母管上）→ 画在母管之上并带底色描边，读作「从母管前面跨过」，不会误读成接入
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
const pipesUnder = computed(() => pipes.value.filter((p) => !p.over))
const pipesOver = computed(() => pipes.value.filter((p) => p.over))
const bars = computed(() => Object.entries(V.value.bars || {}).map(([id, [a, b]]) => {
  const dev = byId.value[id], d = D.value[id]
  const lb = V.value.labels?.[id] || { at: [b[0], a[1] - 12], anchor: 'end' }
  const v = d?.values?.find((x) => x.value != null)
  const med = (props.layout.topology?.pipes || []).find((p) => p.a[0] === id || p.b[0] === id)?.medium
  return { id, a, b, dev, lb, text: `${dev?.name || id}${v ? ' · ' + fmtVal(v) + ' ' + (v.unit || '') : ''}`, m: med, alarm: d?.alarm }
}))
const SIZE = { chiller: [196, 106], tower: [176, 96], zone: [150, 140], panel: [220, 104], sensor: [220, 86] }
const nodes = computed(() => props.layout.devices.filter((d) => V.value.nodes?.[d.id] && !V.value.bars?.[d.id]).map((dev) => {
  const [x, y, rot = 0] = V.value.nodes[dev.id]
  const d = D.value[dev.id] || {}
  const vw = view(d)
  const small = dev.template === 'flowmeter.emf'
  const kind = dev.type === 'pump' ? 'pump' : small ? 'fm' : 'card'
  const [w, h] = SIZE[dev.type] || [200, 90]
  const vals = (d.values || []).filter((v) => v.key !== 'run' && v.key !== 'fault')
  return { dev, d, x, y, rot, kind, w, h, vw, vals, lb: V.value.labels?.[dev.id], alarm: d.alarm }
}))
const loops = computed(() => (V.value.loops || []).map((lp) => ({ ...lp, live: props.live?.scene?.loops?.[lp.id] })))
const txt = (v) => (v.value == null ? '—' : typeof v.value === 'string' ? v.value : fmtVal(v))
const n = (v, dp) => (v == null ? '—' : Number(v).toFixed(dp))
// 等宽字体缺「℃」字形，回退字体在 tspan 里被裁成「(」：图内单位统一写成 °C
const un = (u) => (u === '℃' ? '°C' : u || '')
const alShort = (x) => { const s = `${SEV_NAME[x.alarm.severity]} · ${x.alarm.title}`, n = Math.floor((x.w - 20) / 12); return s.length > n ? s.slice(0, n - 1) + '…' : s }
const wrap = ref(null), over = ref(false)
let ro = null
onMounted(() => { ro = new ResizeObserver(([e]) => { over.value = e.contentRect.width < W.value * 11 / 12 - 1 }); if (wrap.value) ro.observe(wrap.value) })
onBeforeUnmount(() => ro?.disconnect())
const sel = (id) => emit('select', id)
const key = (e, id) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); sel(id) } }
</script>

<template>
  <div>
  <div ref="wrap" class="tsc-wrap" :class="{ 'tsc-scroll': over }">
    <svg class="tsc" :viewBox="`0 0 ${W} ${H}`" :style="{ minWidth: W * 11 / 12 + 'px' }" role="group" :aria-label="`${layout.station_name || ''} 工艺流程图`">
      <defs>
        <marker v-for="m in ['chw_s', 'chw_r', 'cw_s', 'cw_r']" :id="`tsc-a-${m}`" :key="m" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
          <path :class="`tsc-fill-${m}`" d="M0,0 L8,4 L0,8 Z" />
        </marker>
      </defs>
      <g v-for="a in V.areas || []" :key="a.label" class="tsc-area">
        <rect :x="a.rect[0]" :y="a.rect[1]" :width="a.rect[2]" :height="a.rect[3]" rx="6" />
        <text v-if="a.labelAt" :x="a.labelAt[0]" :y="a.labelAt[1]" :text-anchor="a.labelAt[2] || 'start'">{{ a.label }}</text>
        <text v-else :x="a.rect[0] + 10" :y="a.rect[1] + a.rect[3] - 8">{{ a.label }}</text>
      </g>
      <!-- 管道：先画一圈底色（交叉处像「从后面过」），再画介质色；运行中叠流向动画 -->
      <g v-for="p in pipesUnder" :key="p.id">
        <path class="tsc-under" :d="p.d" />
        <path class="tsc-pipe" :class="[`tsc-${p.m}`, { 'tsc-off': !p.on, 'tsc-bp': p.bypass }]" :d="p.d" :marker-end="`url(#tsc-a-${p.m})`"><title>{{ MED[p.m] }}{{ p.note ? '：' + p.note : '' }}</title></path>
        <path v-if="p.on" class="tsc-flow" :d="p.d" />
      </g>
      <g v-for="b in bars" :key="b.id" class="tsc-node" :class="{ 'tsc-sel': selected === b.id }" role="button" tabindex="0" :aria-label="b.text" @click="sel(b.id)" @keydown="key($event, b.id)">
        <line class="tsc-hit" :x1="b.a[0]" :y1="b.a[1]" :x2="b.b[0]" :y2="b.b[1]" />
        <line class="tsc-bar" :class="[`tsc-${b.m}`, { 'tsc-bar-alarm': b.alarm }]" :x1="b.a[0]" :y1="b.a[1]" :x2="b.b[0]" :y2="b.b[1]" />
        <text class="tsc-lbl" :x="b.lb.at[0]" :y="b.lb.at[1]" :text-anchor="b.lb.anchor || 'start'">{{ b.text }}</text>
      </g>
      <g v-for="p in pipesOver" :key="p.id">
        <path class="tsc-under tsc-under-x" :d="p.d" />
        <path class="tsc-pipe" :class="[`tsc-${p.m}`, { 'tsc-off': !p.on }]" :d="p.d" :marker-end="`url(#tsc-a-${p.m})`"><title>{{ MED[p.m] }}{{ p.note ? '：' + p.note : '' }}</title></path>
        <path v-if="p.on" class="tsc-flow" :d="p.d" />
      </g>
      <text v-for="t in V.notes || []" :key="t.text" class="tsc-note" :x="t.at[0]" :y="t.at[1]" :text-anchor="t.anchor || 'start'">{{ t.text }}</text>
      <g v-for="x in nodes" :key="x.dev.id" class="tsc-node" :class="[`tsc-t-${x.dev.type}`, { 'tsc-sel': selected === x.dev.id, 'tsc-alarm': x.alarm }]"
         :transform="`translate(${x.x},${x.y})`" role="button" tabindex="0" :aria-label="`${x.dev.tag || ''} ${x.dev.name}：${stl(x.vw.label)}`" @click="sel(x.dev.id)" @keydown="key($event, x.dev.id)">
        <template v-if="x.kind === 'pump'">
          <circle class="tsc-hit" r="30" />
          <circle class="tsc-pump" :class="`tsc-c-${x.vw.cls}`" r="22" />
          <path class="tsc-pump-t" :class="`tsc-c-${x.vw.cls}`" :transform="`rotate(${x.rot})`" d="M-9,-11 L13,0 L-9,11 Z" />
          <text class="tsc-tag" x="-32" y="-10" text-anchor="end">{{ x.dev.tag }}<tspan class="tsc-st" :class="`tsc-c-${x.vw.cls}`" dx="6">{{ stl(x.vw.label) }}</tspan></text>
          <text class="tsc-val" x="-32" y="6" text-anchor="end">{{ x.vals.map((v) => txt(v) + ' ' + (v.unit || '')).join(' · ') }}</text>
          <text v-if="x.alarm" class="tsc-al" x="-32" y="22" text-anchor="end">{{ SEV_NAME[x.alarm.severity] }} · {{ x.alarm.title }}</text>
        </template>
        <template v-else-if="x.kind === 'fm'">
          <circle class="tsc-hit" r="22" />
          <circle class="tsc-fm" r="16" /><text class="tsc-fm-t" y="4" text-anchor="middle">FM</text>
          <text v-if="x.lb" class="tsc-val" :x="x.lb.at[0] - x.x" :y="x.lb.at[1] - x.y" :text-anchor="x.lb.anchor">{{ x.dev.tag }} {{ x.vals[0] ? txt(x.vals[0]) + ' ' + x.vals[0].unit : '' }}</text>
        </template>
        <template v-else>
          <rect class="tsc-card" :class="`tsc-b-${x.vw.cls}`" :x="-x.w / 2" :y="-x.h / 2" :width="x.w" :height="x.h" rx="6" />
          <text class="tsc-tag" :x="-x.w / 2 + 10" :y="-x.h / 2 + 18">{{ x.dev.tag }}</text>
          <text class="tsc-st" :class="`tsc-c-${x.vw.cls}`" :x="x.w / 2 - 10" :y="-x.h / 2 + 18" text-anchor="end">{{ stl(x.vw.label) }}</text>
          <text class="tsc-name" :x="-x.w / 2 + 10" :y="-x.h / 2 + 34">{{ x.dev.name }}</text>
          <g v-for="(v, i) in x.vals.slice(0, Math.floor((x.h - 44) / 15) - (x.alarm ? 1 : 0))" :key="v.key" :transform="`translate(0,${-x.h / 2 + 50 + i * 15})`">
            <text class="tsc-k" :x="-x.w / 2 + 10">{{ v.label }}<tspan v-if="v.kind === 'estimated'" class="tsc-est"> 估</tspan></text>
            <text class="tsc-val" :x="x.w / 2 - 10" text-anchor="end">{{ txt(v) }} <tspan class="tsc-u">{{ un(v.unit) }}</tspan></text>
          </g>
          <!-- 告警写在卡内最后一行（卡外会压到相邻设备 / 管线，Fable 关口 A ②） -->
          <text v-if="x.alarm" class="tsc-al" :x="-x.w / 2 + 10" :y="x.h / 2 - 9"><title>{{ SEV_NAME[x.alarm.severity] }} · {{ x.alarm.title }}</title>{{ alShort(x) }}</text>
        </template>
      </g>
      <g v-for="lp in loops" :key="lp.id" class="tsc-loop" :transform="`translate(${lp.at[0]},${lp.at[1]})`">
        <rect class="tsc-card" width="220" :height="32 + (lp.live?.values?.length ?? lp.values.length) * 16" rx="6" />
        <line :class="`tsc-bar tsc-${lp.medium}`" x1="10" y1="14" x2="34" y2="14" style="stroke-width:5" />
        <text class="tsc-tag" x="42" y="18">{{ lp.label }}</text>
        <g v-for="(v, i) in lp.live?.values || []" :key="v.key" :transform="`translate(0,${36 + i * 16})`">
          <text class="tsc-k" x="12">{{ v.name }}</text>
          <text class="tsc-val" x="208" text-anchor="end">{{ n(v.value, v.dp) }} <tspan class="tsc-u">{{ un(v.unit) }}</tspan></text>
        </g>
      </g>
      <g class="tsc-legend" :transform="`translate(40,${H - 30})`">
        <g v-for="(m, i) in ['chw_s', 'chw_r', 'cw_s', 'cw_r']" :key="m" :transform="`translate(${(i % 2) * 112},${Math.floor(i / 2) * 18})`">
          <line :class="`tsc-pipe tsc-${m}`" x1="0" y1="0" x2="22" y2="0" /><text class="tsc-k" x="28" y="4">{{ MED[m] }}</text>
        </g>
      </g>
    </svg>
  </div>
  <p v-if="over" class="tsc-hint">← 横向滑动查看全图（保证图内文字 ≥ 11 px）→</p>
  </div>
</template>

<style>
.tsc-wrap{width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain}
.tsc{display:block;width:100%;height:auto}
.tsc-scroll{-webkit-mask-image:linear-gradient(to right,#000 calc(100% - 40px),transparent);mask-image:linear-gradient(to right,#000 calc(100% - 40px),transparent)}
.tsc-hint{margin:4px 0 0;font-size:12px;color:var(--muted);text-align:center}
.tsc text{font-family:var(--font-mono);font-size:12px}
.tsc .tsc-chw_s{stroke:#2f86e8}.tsc .tsc-chw_r{stroke:#7db6ee}.tsc .tsc-cw_s{stroke:#e0802a}.tsc .tsc-cw_r{stroke:#e9b07a}
.tsc .tsc-fill-chw_s{fill:#2f86e8}.tsc .tsc-fill-chw_r{fill:#7db6ee}.tsc .tsc-fill-cw_s{fill:#e0802a}.tsc .tsc-fill-cw_r{fill:#e9b07a}
.tsc .tsc-under{fill:none;stroke:var(--panel);stroke-width:8}
.tsc .tsc-under-x{stroke-width:10}
.tsc .tsc-note{font-family:var(--font-sans);font-size:12px;fill:var(--muted)}
.tsc .tsc-pipe{fill:none;stroke-width:3.5;stroke-linejoin:round}
.tsc .tsc-off{opacity:.45}
.tsc .tsc-bp{stroke-dasharray:6 4;stroke-width:2}
.tsc .tsc-flow{fill:none;stroke:#fff;stroke-opacity:.85;stroke-width:2;stroke-dasharray:2 16;stroke-linecap:round;animation:tsc-flow 1.2s linear infinite}
@keyframes tsc-flow{to{stroke-dashoffset:-18}}
@media (prefers-reduced-motion:reduce){.tsc .tsc-flow{animation:none}}
.tsc .tsc-bar{stroke-width:12;stroke-linecap:round}
.tsc .tsc-bar-alarm{stroke-dasharray:10 4}
.tsc .tsc-hit{fill:transparent;stroke:transparent;stroke-width:24;cursor:pointer}
.tsc .tsc-area rect{fill:color-mix(in srgb,var(--ink-2) 5%,transparent);stroke:var(--line);stroke-dasharray:5 4}
.tsc .tsc-area text{font-family:var(--font-sans);fill:var(--muted)}
.tsc .tsc-card{fill:var(--tw-sheet,var(--panel));stroke:var(--line);stroke-width:1.2}
.tsc .tsc-b-good{stroke:var(--st-good)}.tsc .tsc-b-crit{stroke:var(--st-crit);stroke-width:2}.tsc .tsc-b-warn{stroke:var(--st-warn)}
.tsc .tsc-pump{fill:var(--tw-sheet,var(--panel));stroke-width:2}
.tsc .tsc-pump-t{fill:none;stroke-width:1.6}
.tsc .tsc-c-good{fill:var(--st-good);stroke:var(--st-good)}.tsc .tsc-c-crit{fill:var(--st-crit);stroke:var(--st-crit)}
.tsc .tsc-c-warn{fill:var(--st-warn);stroke:var(--st-warn)}.tsc .tsc-c-off,.tsc .tsc-c-unknown,.tsc .tsc-c-none,.tsc .tsc-c-neutral{fill:var(--st-off);stroke:var(--st-off)}
.tsc circle.tsc-pump{fill:var(--tw-sheet,var(--panel))}
.tsc text.tsc-st,.tsc tspan.tsc-st{stroke:none;font-family:var(--font-sans);font-weight:500}
.tsc .tsc-tag{fill:var(--ink-1);font-weight:600}
.tsc .tsc-name,.tsc .tsc-k,.tsc .tsc-lbl{font-family:var(--font-sans);fill:var(--muted)}
.tsc .tsc-lbl{fill:var(--ink-2)}
.tsc .tsc-val{fill:var(--ink-1)}
.tsc .tsc-u,.tsc .tsc-est{fill:var(--muted)}
.tsc .tsc-al{font-family:var(--font-sans);fill:var(--st-crit);font-weight:600}
.tsc .tsc-alarm .tsc-card{stroke:var(--st-crit);stroke-width:2}
.tsc .tsc-fm{fill:var(--tw-sheet,var(--panel));stroke:var(--ink-2);stroke-width:1.4}
.tsc .tsc-fm-t{fill:var(--ink-2);font-size:12px}
.tsc .tsc-sel .tsc-card,.tsc .tsc-sel .tsc-pump,.tsc .tsc-sel .tsc-fm{stroke:var(--ink-1);stroke-width:2.5}
.tsc .tsc-node{cursor:pointer;outline:none}
.tsc .tsc-node:focus-visible .tsc-card{stroke:var(--accent,var(--ink-1));stroke-width:2.5}
</style>
