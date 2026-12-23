<script setup>
// 图元外的标签块：名称 / 读数 / 状态行。位号、数据性质不上图（在侧栏里），估算的数前面加「≈」；没接数据的不写状态（虚线框 + 图例说一次）。
// 有告警时状态行换成「告警级别 · 原因」（半粗），按 w 截断不出占位框；全文在悬停提示（title）、读屏标签和点开后的侧栏里。
// fit：状态行也按 w 截断；wrap = false：名字只写一行（字写在图元上方，折行会压到图元）；给了 st 的是读数，一个字都不截。
// at：第一行基线位置；a：start | middle | end；w：最宽多少（不超出本设备的占位框，字就不会压到别的设备）
import { computed } from 'vue'
import StateIcon from '../StateIcon.vue'
import { tw, stText, SEV_NAME } from '../../../twin/state.js'
import { stLabel, fitText, fitState, wrapName, nameOf, estMark, unitOf, mapVal, lostNote, noteW } from './common.js'

const FS = 13, VS = 18
const p = defineProps({ x: { type: Object, required: true }, at: { type: Array, default: () => [0, 0] }, a: { type: String, default: 'middle' }, w: { type: Number, default: 140 },
  name: { type: String, default: undefined }, val: Boolean, wrap: { type: Boolean, default: true }, st: { type: String, default: undefined }, fit: Boolean, al: { type: Boolean, default: true } })
const off = (tot) => p.at[0] - (p.a === 'middle' ? tot / 2 : p.a === 'end' ? tot : 0)
const rows = computed(() => {
  const x = p.x, out = [], narrow = !!x.n?.narrow, nm = p.name ?? nameOf(x.dev)
  let y = 0
  const push = (r, gap) => { if (out.length) y += gap; out.push({ ...r, y }) }
  // 占位给了折行（x.n.wrap）且一行放不下：折两行（不把标点留在行首）；还放不下才省略
  const two = p.wrap && x.n?.wrap && tw(nm, FS) > p.w ? wrapName(nm, p.w, FS) : null
  const name = two ? two[0] : fitText(nm, p.w, FS), cut = two ? two.join('') !== nm : name !== nm
  if (name) push({ k: 'n', x0: off(tw(name, FS)), t: name, full: cut ? nm : '' }, 0)
  if (two?.[1]) push({ k: 'n2', x0: off(tw(two[1], FS)), t: two[1], full: cut ? nm : '' }, 16)
  if (p.val && x.pv?.value != null && x.v.st !== 'nopoint') {
    const v = mapVal(x.pv, ['LOW', 'HIGH'].includes(x.d?.state) ? 3 : undefined), u = unitOf(x.pv), est = estMark(x.pv)
    push({ k: 'v', x0: off(tw(v, VS) + (est ? 13 : 0) + (u ? 4 + tw(u) : 0)), v, u, est }, 20)
  }
  const lost = p.st == null && x.v.st === 'offline' && !/断线/.test(x.v.label || ''), ls = lost && p.val && lostNote(x)
  const ic = x.v.st === 'nopoint' ? '' : x.v.st, iw = ic ? 12 : 0   // 行首图标
  // 提示级告警：状态、读数照写，行尾加一个小标记（原因在侧栏里）；没有状态行时单独画标记
  const info = p.al && x.alarm?.severity === 'info', mw = info ? 14 : 0
  if (x.alarm && p.al && !info) {
    const full = `${x.v.st === 'offline' && p.st == null ? '离线' : SEV_NAME[x.alarm.severity] || ''} · ${x.alarm.title || ''}`, t = fitText(full, p.w - 12)   // 断数又有告警：两样都看得到（级别看图标）
    push({ k: 'a', x0: off(tw(t) + 12), t, full, sev: x.alarm.severity }, 18)
  } else if ((!x.alarm || info || p.st !== '') && (p.st || x.v.st !== 'nopoint')) {
    const t0 = p.st || (lost ? `断数${ls?.dur ? ` ${ls.dur}` : ''}` : p.st ?? stText(stLabel(x.v.label))), t = p.fit ? (p.st ? t0 : fitState(t0, p.w - iw - mw)) : narrow ? fitText(t0, p.w - iw - mw) : t0
    if (t) push({ k: 's', x0: off(tw(t) + iw + mw), t, full: p.fit && t !== t0 ? t0 : '', st: ic, info: info && iw + tw(t) + 9 }, 18)
  }
  // 断数：状态行写「断数 12 分钟」，另起一行写上次读数
  if (ls?.last && !(x.alarm && !info && p.al)) push({ k: 'l', x0: off(noteW(ls.last)), t: ls.last, full: ls.full }, 16)
  if (info && !out.some((r) => r.info)) push({ k: 'i', x0: off(8) }, 18)
  return out
})
</script>

<template>
  <g v-for="r in rows" :key="r.k" :transform="`translate(${r.x0},${at[1] + r.y})`">
    <text v-if="r.k === 'n' || r.k === 'n2'" class="tw-tag"><title v-if="r.full">{{ r.full }}</title>{{ r.t }}</text>
    <text v-else-if="r.k === 'v'" class="tw-val"><tspan v-if="r.est" class="tw-est">≈</tspan>{{ r.v }}<tspan v-if="r.u" class="tw-unit" dx="4">{{ r.u }}</tspan></text>
    <template v-else-if="r.k === 'a'"><StateIcon :sev="r.sev" :x="4" :y="-4" /><text class="tw-st tw-al" :class="`tw-sev-${r.sev}`" x="12"><title>{{ r.full }}</title>{{ r.t }}</text></template>
    <text v-else-if="r.k === 'l'" class="tw-note"><title>{{ r.full }}</title>{{ r.t }}</text>
    <StateIcon v-else-if="r.k === 'i'" sev="info" :x="4" :y="-4" />
    <template v-else><StateIcon v-if="r.st" :st="r.st" :x="4" :y="-4" /><text class="tw-st" :class="`st-${r.st}`" :x="r.st ? 12 : 0"><title v-if="r.full">{{ r.full }}</title>{{ r.t }}</text><StateIcon v-if="r.info" sev="info" :x="r.info" :y="-4" /></template>
  </g>
</template>
