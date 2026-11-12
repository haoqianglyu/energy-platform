<script setup>
// 坐标式 2D 工艺图（通用）：站点配置 views.2d 给出节点坐标、母管（bars）、管路折线（pipes，按拓扑 id）、区域框、环路摘要。
// 用于有环路的站（冷站：冷冻水 / 冷却水）；没有 views.2d 的站仍走自动排布（TwinProcess2D）。
// 管道按介质着色：冷冻供深蓝 / 冷冻回浅蓝、冷却供橙 / 冷却回浅橙；环路有流量且两端设备在运行时叠流向动画。
import { computed } from 'vue'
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
  return { id: p.id, d: 'M' + pts.map((q) => q.join(',')).join(' L'), m: p.medium, on, bypass: p.bypass, note: p.note }
}).filter(Boolean))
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
const sel = (id) => emit('select', id)
const key = (e, id) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); sel(id) } }
</script>

<template>
  <div class="tws-wrap">
    <svg class="tws" :viewBox="`0 0 ${W} ${H}`" :style="{ minWidth: W * 0.62 + 'px' }" role="group" :aria-label="`${layout.station_name || ''} 工艺流程图`">
      <defs>
        <marker v-for="m in ['chw_s', 'chw_r', 'cw_s', 'cw_r']" :id="`tws-a-${m}`" :key="m" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
          <path :class="`tws-fill-${m}`" d="M0,0 L8,4 L0,8 Z" />
        </marker>
      </defs>
      <g v-for="a in V.areas || []" :key="a.label" class="tws-area">
        <rect :x="a.rect[0]" :y="a.rect[1]" :width="a.rect[2]" :height="a.rect[3]" rx="6" />
        <text :x="a.rect[0] + 10" :y="a.rect[1] + a.rect[3] - 8">{{ a.label }}</text>
      </g>
      <!-- 管道：先画一圈底色（交叉处像「从后面过」），再画介质色；运行中叠流向动画 -->
      <g v-for="p in pipes" :key="p.id">
        <path class="tws-under" :d="p.d" />
        <path class="tws-pipe" :class="[`tws-${p.m}`, { 'tws-off': !p.on, 'tws-bp': p.bypass }]" :d="p.d" :marker-end="`url(#tws-a-${p.m})`"><title>{{ MED[p.m] }}{{ p.note ? '：' + p.note : '' }}</title></path>
        <path v-if="p.on" class="tws-flow" :d="p.d" />
      </g>
      <g v-for="b in bars" :key="b.id" class="tws-node" :class="{ 'tws-sel': selected === b.id }" role="button" tabindex="0" :aria-label="b.text" @click="sel(b.id)" @keydown="key($event, b.id)">
        <line class="tws-hit" :x1="b.a[0]" :y1="b.a[1]" :x2="b.b[0]" :y2="b.b[1]" />
        <line class="tws-bar" :class="[`tws-${b.m}`, { 'tws-bar-alarm': b.alarm }]" :x1="b.a[0]" :y1="b.a[1]" :x2="b.b[0]" :y2="b.b[1]" />
        <text class="tws-lbl" :x="b.lb.at[0]" :y="b.lb.at[1]" :text-anchor="b.lb.anchor || 'start'">{{ b.text }}</text>
      </g>
      <g v-for="x in nodes" :key="x.dev.id" class="tws-node" :class="[`tws-t-${x.dev.type}`, { 'tws-sel': selected === x.dev.id, 'tws-alarm': x.alarm }]"
         :transform="`translate(${x.x},${x.y})`" role="button" tabindex="0" :aria-label="`${x.dev.tag || ''} ${x.dev.name}：${stl(x.vw.label)}`" @click="sel(x.dev.id)" @keydown="key($event, x.dev.id)">
        <template v-if="x.kind === 'pump'">
          <circle class="tws-hit" r="30" />
          <circle class="tws-pump" :class="`tws-c-${x.vw.cls}`" r="22" />
          <path class="tws-pump-t" :class="`tws-c-${x.vw.cls}`" :transform="`rotate(${x.rot})`" d="M-9,-11 L13,0 L-9,11 Z" />
          <text class="tws-tag" x="-32" y="-10" text-anchor="end">{{ x.dev.tag }}<tspan class="tws-st" :class="`tws-c-${x.vw.cls}`"> {{ stl(x.vw.label) }}</tspan></text>
          <text class="tws-val" x="-32" y="6" text-anchor="end">{{ x.vals.map((v) => txt(v) + ' ' + (v.unit || '')).join(' · ') }}</text>
          <text v-if="x.alarm" class="tws-al" x="-32" y="22" text-anchor="end">{{ SEV_NAME[x.alarm.severity] }} · {{ x.alarm.title }}</text>
        </template>
        <template v-else-if="x.kind === 'fm'">
          <circle class="tws-hit" r="22" />
          <circle class="tws-fm" r="16" /><text class="tws-fm-t" y="4" text-anchor="middle">FM</text>
          <text v-if="x.lb" class="tws-val" :x="x.lb.at[0] - x.x" :y="x.lb.at[1] - x.y" :text-anchor="x.lb.anchor">{{ x.dev.tag }} {{ x.vals[0] ? txt(x.vals[0]) + ' ' + x.vals[0].unit : '' }}</text>
        </template>
        <template v-else>
          <rect class="tws-card" :class="`tws-b-${x.vw.cls}`" :x="-x.w / 2" :y="-x.h / 2" :width="x.w" :height="x.h" rx="6" />
          <text class="tws-tag" :x="-x.w / 2 + 10" :y="-x.h / 2 + 18">{{ x.dev.tag }}</text>
          <text class="tws-st" :class="`tws-c-${x.vw.cls}`" :x="x.w / 2 - 10" :y="-x.h / 2 + 18" text-anchor="end">{{ stl(x.vw.label) }}</text>
          <text class="tws-name" :x="-x.w / 2 + 10" :y="-x.h / 2 + 34">{{ x.dev.name }}</text>
          <g v-for="(v, i) in x.vals.slice(0, Math.floor((x.h - 44) / 15))" :key="v.key" :transform="`translate(0,${-x.h / 2 + 50 + i * 15})`">
            <text class="tws-k" :x="-x.w / 2 + 10">{{ v.label }}<tspan v-if="v.kind === 'estimated'" class="tws-est"> 估</tspan></text>
            <text class="tws-val" :x="x.w / 2 - 10" text-anchor="end">{{ txt(v) }} <tspan class="tws-u">{{ v.unit }}</tspan></text>
          </g>
          <text v-if="x.alarm" class="tws-al" :x="-x.w / 2" :y="x.h / 2 + 14">{{ SEV_NAME[x.alarm.severity] }} · {{ x.alarm.title }}</text>
        </template>
      </g>
      <g v-for="lp in loops" :key="lp.id" class="tws-loop" :transform="`translate(${lp.at[0]},${lp.at[1]})`">
        <rect class="tws-card" width="220" :height="22 + (lp.values.length) * 16" rx="6" />
        <line :class="`tws-bar tws-${lp.medium}`" x1="10" y1="14" x2="34" y2="14" style="stroke-width:5" />
        <text class="tws-tag" x="42" y="18">{{ lp.label }}</text>
        <g v-for="(v, i) in lp.live?.values || []" :key="v.key" :transform="`translate(0,${36 + i * 16})`">
          <text class="tws-k" x="12">{{ v.name }}</text>
          <text class="tws-val" x="208" text-anchor="end">{{ n(v.value, v.dp) }} <tspan class="tws-u">{{ v.unit }}</tspan></text>
        </g>
      </g>
      <g class="tws-legend" :transform="`translate(40,${H - 22})`">
        <g v-for="(m, i) in ['chw_s', 'chw_r', 'cw_s', 'cw_r']" :key="m" :transform="`translate(${i * 104},0)`">
          <line :class="`tws-pipe tws-${m}`" x1="0" y1="0" x2="22" y2="0" /><text class="tws-k" x="28" y="4">{{ MED[m] }}</text>
        </g>
      </g>
    </svg>
  </div>
</template>

<style>
.tws-wrap{width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain}
.tws{display:block;width:100%;height:auto}
.tws text{font-family:var(--font-mono);font-size:12px}
.tws .tws-chw_s{stroke:#2f86e8}.tws .tws-chw_r{stroke:#7db6ee}.tws .tws-cw_s{stroke:#e0802a}.tws .tws-cw_r{stroke:#e9b07a}
.tws .tws-fill-chw_s{fill:#2f86e8}.tws .tws-fill-chw_r{fill:#7db6ee}.tws .tws-fill-cw_s{fill:#e0802a}.tws .tws-fill-cw_r{fill:#e9b07a}
.tws .tws-under{fill:none;stroke:var(--panel);stroke-width:8}
.tws .tws-pipe{fill:none;stroke-width:3.5;stroke-linejoin:round}
.tws .tws-off{opacity:.45}
.tws .tws-bp{stroke-dasharray:6 4;stroke-width:2}
.tws .tws-flow{fill:none;stroke:#fff;stroke-opacity:.85;stroke-width:2;stroke-dasharray:2 16;stroke-linecap:round;animation:tws-flow 1.2s linear infinite}
@keyframes tws-flow{to{stroke-dashoffset:-18}}
@media (prefers-reduced-motion:reduce){.tws .tws-flow{animation:none}}
.tws .tws-bar{stroke-width:12;stroke-linecap:round}
.tws .tws-bar-alarm{stroke-dasharray:10 4}
.tws .tws-hit{fill:transparent;stroke:transparent;stroke-width:24;cursor:pointer}
.tws .tws-area rect{fill:color-mix(in srgb,var(--ink-2) 5%,transparent);stroke:var(--line);stroke-dasharray:5 4}
.tws .tws-area text{font-family:var(--font-sans);fill:var(--muted)}
.tws .tws-card{fill:var(--tw-sheet,var(--panel));stroke:var(--line);stroke-width:1.2}
.tws .tws-b-good{stroke:var(--st-good)}.tws .tws-b-crit{stroke:var(--st-crit);stroke-width:2}.tws .tws-b-warn{stroke:var(--st-warn)}
.tws .tws-pump{fill:var(--tw-sheet,var(--panel));stroke-width:2}
.tws .tws-pump-t{fill:none;stroke-width:1.6}
.tws .tws-c-good{fill:var(--st-good);stroke:var(--st-good)}.tws .tws-c-crit{fill:var(--st-crit);stroke:var(--st-crit)}
.tws .tws-c-warn{fill:var(--st-warn);stroke:var(--st-warn)}.tws .tws-c-off,.tws .tws-c-unknown,.tws .tws-c-none,.tws .tws-c-neutral{fill:var(--st-off);stroke:var(--st-off)}
.tws circle.tws-pump{fill:var(--tw-sheet,var(--panel))}
.tws text.tws-st{stroke:none;font-family:var(--font-sans);font-weight:500}
.tws .tws-tag{fill:var(--ink-1);font-weight:600}
.tws .tws-name,.tws .tws-k,.tws .tws-lbl{font-family:var(--font-sans);fill:var(--muted)}
.tws .tws-lbl{fill:var(--ink-2)}
.tws .tws-val{fill:var(--ink-1)}
.tws .tws-u,.tws .tws-est{fill:var(--muted)}
.tws .tws-al{font-family:var(--font-sans);fill:var(--st-crit);font-weight:600}
.tws .tws-alarm .tws-card{stroke:var(--st-crit);stroke-width:2}
.tws .tws-fm{fill:var(--tw-sheet,var(--panel));stroke:var(--ink-2);stroke-width:1.4}
.tws .tws-fm-t{fill:var(--ink-2);font-size:11px}
.tws .tws-sel .tws-card,.tws .tws-sel .tws-pump,.tws .tws-sel .tws-fm{stroke:var(--ink-1);stroke-width:2.5}
.tws .tws-node{cursor:pointer;outline:none}
.tws .tws-node:focus-visible .tws-card{stroke:var(--accent,var(--ink-1));stroke-width:2.5}
</style>
