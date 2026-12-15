<script setup>
// 图元外的标签块（界面设计 3.3）：名称 + 位号小框 / 读数（+ 数据性质）/ 状态行，行距 17。
// 有告警时状态行换成「告警级别 · 原因」（红、半粗），按 w 截断不出占位框；全文在悬停提示（title）、读屏标签和点开后的侧栏里。
// fit：状态行也按 w 截断（过滤器绑了点以后会有「离线（数据中断 125 s）」这类长状态字）。
//      和挪下来的位号一起放不下时不写位号（位号在侧栏里）；给了 st 的是读数，一个字都不截
// at：第一行基线位置；a：start | middle | end；w：最宽多少（不超出本设备的占位框，告警行就不会压到别的设备）
import { computed } from 'vue'
import StateIcon from '../StateIcon.vue'
import { fmtVal, tw, stText, SEV_NAME } from '../../../twin/state.js'
import { simStation } from '../../../twin/sim.js'
import { K, stLabel, fitText, fitState, wrapName } from './common.js'

const p = defineProps({ x: { type: Object, required: true }, at: { type: Array, default: () => [0, 0] }, a: { type: String, default: 'middle' }, w: { type: Number, default: 140 },
  name: { type: String, default: undefined }, tag: { type: String, default: undefined }, val: Boolean, kind: Boolean, st: { type: String, default: undefined }, fit: Boolean, unit: String, al: { type: Boolean, default: true } })
const off = (tot) => p.at[0] - (p.a === 'middle' ? tot / 2 : p.a === 'end' ? tot : 0)
const rows = computed(() => {
  // 窄手机（x.n.narrow，计划 §9.3 第 2 条）：放不下时读数行先去掉「实测」等数据性质徽标，状态行按宽度截断（…）；字号不变。不窄时照旧
  const x = p.x, out = [], narrow = !!x.n?.narrow
  const tag0 = p.tag ?? x.dev.tag ?? ''
    // 名称就是设备编码（库里没起名，如 c1）时不写，只留位号
  const nm = p.name ?? ([x.dev.id, x.dev.device].includes(x.dev.name) && tag0 ? '' : x.dev.name || '')
  // 窄手机：名称和位号一行放不下时不写位号（不挪到状态行去挤状态字；位号在侧栏里）
  const tag = narrow && nm && tag0 && tw(nm) + 5 + tw(tag0, 10) + 10 > p.w ? '' : tag0, cw = tag ? tw(tag, 10) + 10 : 0
  // 长名字：名称和位号一行放不下时，名称独占一行（用满宽度），位号挪到状态 / 告警行行首；还放不下才省略，悬停看全文
  const split = !!(nm && tag && tw(nm) + 5 + cw > p.w)
  // 占位给了折行（x.n.wrap）且名称独占一行也放不下：折两行（不把标点留在行首），两行还放不下才省略
  const two = split && x.n?.wrap && tw(nm) > p.w ? wrapName(nm, p.w) : null
  const name = two ? two[0] : fitText(nm, p.w - (cw && !split ? cw + 5 : 0)), cut = two ? two.join('') !== nm : name !== nm
  if (name || tag) { const t2 = split ? '' : tag, c2 = split ? 0 : cw, nw = name ? tw(name) : 0, tot = nw + (name && c2 ? 5 : 0) + c2; out.push({ k: 'n', x0: off(tot), name, tag: t2, cw: c2, cx: tot - c2, full: cut ? nm : '' }) }
  if (two?.[1]) out.push({ k: 'n2', x0: off(tw(two[1])), name: two[1], tag: '', cw: 0, cx: 0, full: cut ? nm : '' })
  const t0 = p.st ?? stText(stLabel(x.v.label)), iw = x.v.st ? 12 : 0   // iw：行首图标
  const lead = split && !(p.fit && !(x.alarm && p.al) && cw + 6 + iw + tw(t0, 11) > p.w) ? cw + 6 : 0   // 挪下来的位号小框占的宽度
  if (p.val && x.pv) {
    const v = fmtVal(x.pv), u = p.unit ?? x.pv.unit ?? '', vw = tw(v, 13)
    let kt = p.kind ? K(x.pv.kind || 'measured') : ''
    let tot = vw + (u ? 3 + tw(u, 10) : 0) + (kt ? 8 + tw(kt, 10) + 8 : 0)
    if (narrow && kt && tot > p.w) { tot -= 8 + tw(kt, 10) + 8; kt = '' }
    out.push({ k: 'v', x0: off(tot), v, u, vw, kt, kx: tot - (kt ? tw(kt, 10) + 8 : 0), dim: x.pv.value == null })
  }
  if (x.alarm && p.al) {
    const full = `${SEV_NAME[x.alarm.severity] || ''} · ${x.alarm.title || ''}`, t = fitText(full, p.w - 12 - lead)
    out.push({ k: 'a', x0: off(lead + tw(t, 11) + 12), t, full, sev: x.alarm.severity, lead, tag, cw })
  } else if (!x.alarm || p.st !== '') {
    const t = p.fit ? (p.st ? t0 : fitState(t0, p.w - lead - iw)) : narrow ? fitText(t0, p.w - lead - iw, 11) : t0
    if (t || lead) out.push({ k: 's', x0: off(lead + (t ? tw(t, 11) + iw : -6)), t, full: p.fit && t !== t0 ? t0 : '', st: x.v.st, lead, tag, cw })
  } else if (lead) {
    out.push({ k: 's', x0: off(cw), t: '', lead, tag, cw })
  }
  return out
})
</script>

<template>
  <g v-for="(r, i) in rows" :key="r.k" :transform="`translate(${r.x0},${at[1] + i * 17})`">
    <template v-if="r.k === 'n' || r.k === 'n2'">
      <text v-if="r.name" class="tw-tag"><title v-if="r.full">{{ r.full }}</title>{{ r.name }}</text>
      <g v-if="r.tag" :transform="`translate(${r.cx},0)`"><rect class="tw-chip" y="-10.5" :width="r.cw" height="15" rx="4" /><text class="tw-chip-t" :x="r.cw / 2" text-anchor="middle">{{ r.tag }}</text></g>
    </template>
    <template v-else-if="r.k === 'v'">
      <text class="tw-val" :class="{ dim: r.dim }">{{ r.v }}<tspan v-if="r.u" class="tw-unit" dx="3">{{ r.u }}</tspan></text>
      <g v-if="r.kt" :transform="`translate(${r.kx},0)`"><rect class="tw-kb-r" :class="{ sim: simStation }" y="-10" :width="r.kt.length * 10 + 8" height="14" rx="3" /><text class="tw-kb-t" x="4" y="0.5">{{ r.kt }}</text></g>
    </template>
    <template v-else>
      <g v-if="r.lead"><rect class="tw-chip" y="-10.5" :width="r.cw" height="15" rx="4" /><text class="tw-chip-t" :x="r.cw / 2" text-anchor="middle">{{ r.tag }}</text></g>
      <g :transform="r.lead ? `translate(${r.lead},0)` : undefined">
        <template v-if="r.k === 'a'"><StateIcon :sev="r.sev" :x="4" :y="-4" /><text class="tw-st tw-al" :class="`tw-sev-${r.sev}`" x="12"><title>{{ r.full }}</title>{{ r.t }}</text></template>
        <template v-else-if="r.t"><StateIcon v-if="r.st" :st="r.st" :x="4" :y="-4" /><text class="tw-st" :class="`st-${r.st}`" :x="r.st ? 12 : 0"><title v-if="r.full">{{ r.full }}</title>{{ r.t }}</text></template>
      </g>
    </template>
  </g>
</template>
