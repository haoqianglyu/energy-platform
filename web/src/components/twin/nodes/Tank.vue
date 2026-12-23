<script setup>
// 储气罐（界面设计 3.3）：竖的胶囊，里面一根压力条——蓝色段是压力带（加载到卸载）、上下限外铺淡红 / 淡琥珀（刻度数字在侧栏里），
// 黑色横线加小三角是当前压力；名称、读数（实测）、状态写在下方（手机写在左边）。手机合并行里是小图标
import Tile from './Tile.vue'
import Lbl from './Lbl.vue'
import { bandFull, bandScale } from '../../../twin/state.js'
import { nodeProps, fitText, nameOf } from './common.js'

defineProps(nodeProps)
const SZ = { c: { w: 48, h: 132 }, h: { w: 56, h: 176 }, v: { w: 48, h: 140 } }
const size = (x, o) => SZ[x.n.c ? 'c' : o]   // n.c：自动排布的紧凑占位
function tankBar(dev, d, H) {
  const s = dev.has_points !== false && bandFull(dev.band) && bandScale(dev.band)   // 没绑压力、压力带不全都不画
  if (!s) return null
  const y = (p) => (p == null ? null : H / 2 - s.f(p) * H)
  const pv = d?.values?.find((x) => x.key === 'p'), p = pv?.quality === 'GOOD' ? pv.value : null, b = dev.band
  return { H, yLow: y(b.low_mpa), yHigh: y(b.high_mpa), yLoad: y(b.load_mpa), yUnload: y(b.unload_mpa), yP: y(p), b,
    fill: d?.state === 'LOW' ? 'crit' : d?.state === 'HIGH' ? 'warn' : 'q',
    tip: `压力带：${b.load_label || '加载'} ${b.load_mpa.toFixed(2)} – ${b.unload_label || '卸载'} ${b.unload_mpa.toFixed(2)} MPa（人工录入）；下限 ${b.low_mpa.toFixed(2)} / 上限 ${b.high_mpa.toFixed(2)}` }
}
// 有读数、压力也正常：只写数，不再写「压力正常」「实测」
const okSt = (x) => ['MEASURED', 'NORMAL'].includes(x.d?.state)
</script>

<template>
  <template v-if="x.n.mini">
    <Tile :x="x" :w="16" :h="28" :rx="8" />
    <text class="tw-mini-t" y="27" text-anchor="middle">{{ fitText(nameOf(x.dev), x.n.w) }}</text>
  </template>
  <template v-for="G in [size(x, o)]" v-else :key="'g'">
    <Tile :x="x" :w="G.w" :h="G.h" :rx="G.w / 2">
      <path class="tw-seam" :d="`M${-G.w / 2 + 3},${-G.h / 2 + 24}h${G.w - 6}M${-G.w / 2 + 3},${G.h / 2 - 24}h${G.w - 6}`" />
      <template v-for="tb in [tankBar(x.dev, x.d, G.h - (o === 'h' && !x.n.c ? 60 : 44))]" :key="'tb'">
        <g v-if="tb" class="tw-bar">
          <title>{{ tb.tip }}</title>
          <rect class="tw-track" x="-5" :y="-tb.H / 2" width="10" :height="tb.H" rx="5" />
          <rect class="tw-bar-zone-low" x="-5" :y="tb.yLow" width="10" :height="tb.H / 2 - tb.yLow" />
          <rect class="tw-bar-zone-high" x="-5" :y="-tb.H / 2" width="10" :height="tb.yHigh + tb.H / 2" />
          <rect class="tw-bar-band" x="-5" :y="tb.yUnload" width="10" :height="tb.yLoad - tb.yUnload" />
          <path class="tw-bandline" :d="`M-9,${tb.yUnload}h18M-9,${tb.yLoad}h18`" />
          <rect v-if="tb.yP != null" class="tw-bar-fill" :class="`tw-fill-${tb.fill}`" x="-2" :y="tb.yP" width="4" :height="tb.H / 2 - tb.yP" rx="1" />
          <path v-if="tb.yP != null" class="tw-ptr" :d="`M-13,${tb.yP - 0.8}h26v1.6h-26z M-13,${tb.yP} l-6,-4v8z`" />
          <path class="tw-lim-low" :d="`M-13,${tb.yLow}h6`" /><path class="tw-lim-high" :d="`M-13,${tb.yHigh}h6`" />
        </g>
      </template>
    </Tile>
    <Lbl v-if="o === 'h'" :x="x" :at="[0, G.h / 2 + 19]" :w="x.n.lw || x.n.w" :wrap="false" val :st="okSt(x) ? '' : undefined" fit />
    <Lbl v-else :x="x" :at="[-G.w / 2 - 12, -10]" a="end" :w="x.n.w / 2 - 36" val :st="okSt(x) ? '' : undefined" fit />
  </template>
</template>
