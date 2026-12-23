<script setup>
// 横卡（空压机、干燥机、车间共用）：左侧状态色竖条；第一行名字 + 状态（文字 + 形状），第二行一个读数，右下角只写解释状态的字（不出气、告警原因）。
// 位号、电表编号、额定参数都在侧栏里。没有数据的图元只写名字（虚线框由 Tile 画）。
// 卡片居中画在占位里，占位和接口位置不变：手工摆过的图字变大也不会互相压
import { computed } from 'vue'
import Tile from './Tile.vue'
import StateIcon from '../StateIcon.vue'
import { tw } from '../../../twin/state.js'
import { nodeProps, nameOf, cardState, fitText, estMark, unitOf, mapVal, lostNote, fitNote, noteW } from './common.js'

const p = defineProps({ ...nodeProps, w: { type: Number, default: 132 }, h: { type: Number, default: 64 }, big: Boolean, dp: Number })
// 两行字的基线；自动排布图里窄卡写不下「12 分钟 · 上次 8.1」时拆成两行，卡高一点（占位高 76，放得下）
const H = computed(() => (c.value.note2 ? Math.max(p.h, 70) : p.h))
const y1 = computed(() => (c.value.note2 ? 20 - H.value / 2 : c.value.val || c.value.note ? 22 - p.h / 2 : 4.5)), y2 = computed(() => (c.value.note2 ? 7 : p.h / 2 - 13))
const L = 14, R = 10, FS = 13
const c = computed(() => {
  const x = p.x, inner = p.w - L - R, name = nameOf(x.dev), s = cardState(x)
  // 名字和「变频 82%」一行放不下时，百分数挪到右下角
  const ls = s.lost && lostNote(x, inner - (s.info ? 14 : 0) + 2)
  const split = ls && x.n.c && ls.dur && ls.last && ls.text !== `${ls.dur} · ${ls.last}`
  let st = s.text, note = split ? ls.dur : ls ? ls.text : s.note
  const sw = (t) => (t ? tw(t) + 14 : 0)
  if (s.pct && !note && tw(name, FS) + 6 + sw(`${st} ${s.pct}`) > inner) note = s.pct
  else if (s.pct && !note) st = `${st} ${s.pct}`
  const has = x.pv?.value != null && x.v.st !== 'nopoint' && !s.only,   // 没读到不写「— kW」，原因在右上的状态里
     unit0 = has ? unitOf(x.pv) : '', est = has && estMark(x.pv)
  let val = has ? mapVal(x.pv, p.dp) : ''
  const fits = (v) => !x.n.c || (noteW(v) * (p.big ? 18 : 16)) / 12 + (est ? 14 : 0) + 4 + noteW(unit0) <= inner
  while (/\.\d+$/.test(val) && !fits(val)) val = Number(x.pv.value).toFixed(val.split('.')[1].length - 1)   // 窄卡写不下「24.80 m³/min」：少写一位小数，单位不丢
  const vw0 = tw(val, p.big ? 18 : 16) + (est ? 14 : 0), room = inner - vw0 - 4 - (s.info ? 14 : 0)
  const unit = s.sev && note && noteW(note) > room - 8 - tw(unit0) ? '' : unit0, vw = vw0 + (unit ? 4 + tw(unit) : 0)   // 告警原因放不下：先不写单位
  const n = fitText(name, inner - (sw(st) ? sw(st) + 6 : 0), FS)
  return { inner, note2: split ? ls.last : '', name, n, st, icon: s.icon, sev: s.sev, info: s.info, note: note && (ls || s.only ? note : fitNote(note, inner - vw - 8 - (s.info ? 14 : 0))), noteFull: ls ? ls.full : note, val, unit, est, dim: has && x.v.st === 'stop' }
})
</script>

<template>
  <Tile :x="x" :w="w" :h="H" accent :badge="false">
    <text class="tw-tag" :x="-w / 2 + L" :y="y1"><title v-if="c.n !== c.name">{{ c.name }}</title>{{ c.n }}</text>
    <g v-if="c.st" :transform="`translate(${w / 2 - R},${y1})`">
      <StateIcon v-if="c.st" :st="c.icon" :sev="c.sev" :x="-4" :y="-4" />
      <text v-if="c.st" class="tw-st" :class="c.sev ? `tw-al tw-sev-${c.sev}` : `st-${x.v.st}`" x="-13" text-anchor="end">{{ c.st }}</text>
    </g>
    <text v-if="c.val" class="tw-val" :class="{ big, dim: c.dim }" :x="-w / 2 + L" :y="y2"><tspan v-if="c.est" class="tw-est">≈</tspan>{{ c.val }}<tspan v-if="c.unit" class="tw-unit" dx="4">{{ c.unit }}</tspan></text>
    <!-- 提示级告警：状态图标正下方加一个小标记，原因在侧栏里 -->
    <StateIcon v-if="c.info" sev="info" :x="w / 2 - R - 4" :y="y2 - 4" />
    <text v-if="c.note" class="tw-note" :x="c.val ? w / 2 - R - (c.info ? 14 : 0) : -w / 2 + L" :y="y2" :text-anchor="c.val ? 'end' : 'start'"><title v-if="c.note !== c.noteFull">{{ c.noteFull }}</title>{{ c.note }}</text>
    <text v-for="t in c.note2 ? [c.note2] : []" :key="t" class="tw-note" :x="-w / 2 + L" :y="y2 + 17">{{ t }}</text>
  </Tile>
</template>
