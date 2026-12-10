<script setup>
// 储气罐：压力条（加载–卸载带、上下限、设定线）+ 读数；手机合并行里是小图标
import StateIcon from '../StateIcon.vue'
import { fmtVal, bandScale, tw } from '../../../twin/state.js'
import { simStation } from '../../../twin/sim.js'
import { nodeProps, K, stLabel } from './common.js'

defineProps(nodeProps)

// 储气罐压力条（局部坐标，条高 H，中心 0）
function tankBar(dev, d, H) {
  const s = bandScale(dev.band)
  if (!s) return null
  const y = (p) => (p == null ? null : H / 2 - s.f(p) * H)
  const pv = d?.values?.find((x) => x.key === 'p')
  const p = pv?.quality === 'GOOD' ? pv.value : null
  const b = dev.band
  const st = d?.state
  return {
    yLow: y(b.low_mpa), yHigh: y(b.high_mpa), yLoad: y(b.load_mpa), yUnload: y(b.unload_mpa), yP: y(p), p, b,
    fill: st === 'LOW' ? 'crit' : st === 'HIGH' ? 'warn' : 'q',
    loadLabel: b.load_label || '加载', unloadLabel: b.unload_label || '卸载',
  }
}
const TANK = { h: { w: 44, h: 160 }, v: { w: 40, h: 124 } }
// 组态格式里没配压力带的储气罐（自动底图）：状态就是「实测」，和左边的「实测」徽标重复，不再写一遍
const dupSt = (x) => !!x.dev.template && x.d?.state === 'MEASURED'
</script>

<template>
  <template v-if="x.n.mini">
    <rect class="tw-eq" x="-9" y="-16" width="18" height="32" rx="9" />
    <text class="tw-tag-s" y="30" text-anchor="middle">{{ x.dev.tag }}</text>
  </template>
  <template v-else>
    <rect class="tw-eq" :x="-TANK[o].w / 2" :y="-TANK[o].h / 2" :width="TANK[o].w" :height="TANK[o].h" :rx="TANK[o].w / 2" />
    <template v-for="tb in [tankBar(x.dev, x.d, TANK[o].h - 36)]" :key="'tb'">
      <g v-if="tb" class="tw-bar">
        <rect class="tw-bar-track" x="-5" :y="-(TANK[o].h - 36) / 2" width="10" :height="TANK[o].h - 36" />
        <rect class="tw-bar-zone-low" x="-5" :y="tb.yLow" width="10" :height="(TANK[o].h - 36) / 2 - tb.yLow" />
        <rect class="tw-bar-zone-high" x="-5" :y="-(TANK[o].h - 36) / 2" width="10" :height="tb.yHigh + (TANK[o].h - 36) / 2" />
        <rect class="tw-bar-band" x="-5" :y="tb.yUnload" width="10" :height="tb.yLoad - tb.yUnload" />
        <rect v-if="tb.yP != null" class="tw-bar-fill" :class="`tw-fill-${tb.fill}`" x="-3" :y="tb.yP" width="6" :height="(TANK[o].h - 36) / 2 - tb.yP" />
        <!-- 当前值指针：罐体内、压力条左侧（不压右侧设定线文字） -->
        <path v-if="tb.yP != null" class="tw-ptr" :d="`M-7,${tb.yP} l-7,-4 v8 z`" />
        <!-- 右侧：加载 / 卸载设定线（正常循环，不是告警），人工录入 -->
        <path class="tw-set" :d="`M${-TANK[o].w / 2},${tb.yLoad} h${TANK[o].w + 4}`" />
        <path class="tw-set" :d="`M${-TANK[o].w / 2},${tb.yUnload} h${TANK[o].w + 4}`" />
        <text class="tw-set-t" :x="TANK[o].w / 2 + 7" :y="tb.yUnload + 4">{{ tb.unloadLabel }} {{ tb.b.unload_mpa.toFixed(2) }}</text>
        <text class="tw-set-t" :x="TANK[o].w / 2 + 7" :y="tb.yLoad + 4">{{ tb.loadLabel }} {{ tb.b.load_mpa.toFixed(2) }}</text>
        <text class="tw-src-t" :x="TANK[o].w / 2 + 7" :y="tb.yLoad + 19">人工录入</text>
        <!-- 左侧：上下限（横向写数；纵向空间不够，只画刻度，数值在底部一行） -->
        <path class="tw-lim-low" :d="`M${-TANK[o].w / 2 - 7},${tb.yLow} h9`" />
        <path class="tw-lim-high" :d="`M${-TANK[o].w / 2 - 7},${tb.yHigh} h9`" />
        <template v-if="o === 'h'">
          <text class="tw-lim-t" :x="-TANK[o].w / 2 - 10" :y="tb.yLow + 4" text-anchor="end">下限 {{ tb.b.low_mpa.toFixed(2) }}</text>
          <text class="tw-lim-t" :x="-TANK[o].w / 2 - 10" :y="tb.yHigh + 4" text-anchor="end">上限 {{ tb.b.high_mpa.toFixed(2) }}</text>
        </template>
        <text v-else class="tw-src-t" :x="TANK[o].w / 2 + 7" :y="TANK.v.h / 2 + 4">上下限 {{ tb.b.low_mpa.toFixed(2) }} / {{ tb.b.high_mpa.toFixed(2) }}</text>
      </g>
    </template>
    <template v-if="o === 'h'">
      <text class="tw-tag" :y="TANK.h.h / 2 + 18" text-anchor="middle">{{ x.dev.tag }} · {{ x.dev.name }}<tspan v-if="x.dev.volume_m3 >= 0.1" class="tw-tag-s"> · {{ x.dev.volume_m3 }} m³</tspan></text>
      <template v-if="x.pv">
        <text class="tw-val" :y="TANK.h.h / 2 + 40" text-anchor="middle">{{ fmtVal(x.pv) }}<tspan class="tw-unit" dx="4">MPa(G)</tspan></text>
        <g :transform="`translate(${-(tw(K('measured')) + 10 + (dupSt(x) ? 0 : 22 + tw(stLabel(x.v.label)))) / 2},${TANK.h.h / 2 + 58})`">
          <rect class="tw-k" :class="{ 'tw-k-sim': simStation }" x="0" y="-9" :width="tw(K('measured')) + 10" height="17" rx="2" />
          <text class="tw-k-t" :x="(tw(K('measured')) + 10) / 2" y="4">{{ K('measured') }}</text>
          <template v-if="!dupSt(x)">
            <StateIcon :icon="x.v.icon" :cls="x.v.cls" :x="tw(K('measured')) + 22" :y="0" />
            <text class="tw-st" :class="`tw-c-${x.v.cls}`" :x="tw(K('measured')) + 30" y="4">{{ stLabel(x.v.label) }}</text>
          </template>
        </g>
      </template>
      <text v-else class="tw-nopt" :y="TANK.h.h / 2 + 38" text-anchor="middle">无测点</text>
    </template>
    <template v-else>
      <text class="tw-tag" :x="-TANK.v.w / 2 - 12" y="-40" text-anchor="end">{{ x.dev.tag }}</text>
      <text class="tw-lbl" :x="-TANK.v.w / 2 - 12" y="-25" text-anchor="end">{{ x.dev.name }}{{ x.dev.volume_m3 >= 0.1 ? ` · ${x.dev.volume_m3} m³` : '' }}</text>
      <template v-if="x.pv">
        <text class="tw-val" :x="-TANK.v.w / 2 - 12" y="0" text-anchor="end">{{ fmtVal(x.pv) }}</text>
        <text class="tw-unit" :x="-TANK.v.w / 2 - 12" y="15" text-anchor="end">MPa(G)</text>
        <text class="tw-lbl" :x="-TANK.v.w / 2 - 12" y="30" text-anchor="end">{{ K('measured') }}</text>
        <text v-if="!dupSt(x)" class="tw-st" :class="`tw-c-${x.v.cls}`" :x="-TANK.v.w / 2 - 12" y="46" text-anchor="end">{{ stLabel(x.v.label) }}</text>
      </template>
      <text v-else class="tw-nopt" :x="-TANK.v.w / 2 - 12" y="6" text-anchor="end">无测点</text>
    </template>
  </template>
</template>
