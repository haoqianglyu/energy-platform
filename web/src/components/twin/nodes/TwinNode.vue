<script setup>
// 一台设备的 2D 图元（可点选）：点选区、选中外发光、告警框 + 按类型的图元（nodes/*.vue）。
// 自动排布图（TwinProcess2D）和坐标式图（TwinSchematic2D）都用它；x 的形状见 common.js。
// 版式规则（fable-review-impl-v1）：告警框 = 告警色 + 图标 + 级别文字（不是含义不明的蓝虚线框）；选中 = 白 / 墨色描边（不占蓝）
import { fmtVal, SEV_NAME } from '../../../twin/state.js'
import { stLabel, short } from './common.js'
import Card from './Card.vue'
import Compressor from './Compressor.vue'
import Tank from './Tank.vue'
import Filter from './Filter.vue'
import Dryer from './Dryer.vue'
import Header from './Header.vue'
import Workshop from './Workshop.vue'
import Controller from './Controller.vue'
import Sensor from './Sensor.vue'
import Regulator from './Regulator.vue'
import Vent from './Vent.vue'

const props = defineProps({ x: { type: Object, required: true }, o: { type: String, default: 'h' }, selected: Boolean, gw: { type: Number, default: 0 } })
const emit = defineEmits(['select'])
// 有专门图元的类型（和 state.js 的 DRAWN_TYPES 一致）；x.card 为真的一律按通用卡片画
const NODES = { compressor: Compressor, tank: Tank, filter: Filter, dryer: Dryer, header: Header, workshop: Workshop,
  controller: Controller, sensor: Sensor, regulator: Regulator, vent: Vent }
const sel = () => emit('select', props.x.dev.id)
const onKey = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); sel() } }
const label = (x) => `${x.dev.name}${x.dev.tag ? ' ' + x.dev.tag : ''}：${stLabel(x.v.label)}${x.pv ? '，' + fmtVal(x.pv) + ' ' + (x.pv.unit || '') : ''}${x.alarm ? '，告警：' + x.alarm.title : ''}`
// 告警框标签按框宽截断（12 px：汉字 12、其他约 7）；连两个字的标题都放不下就只写级别
const tw12 = (s) => [...s].reduce((a, c) => a + (c.charCodeAt(0) > 0x2e80 ? 12 : 7), 0)
const haloText = (x) => {
  const sev = SEV_NAME[x.alarm.severity]
  if (props.o === 'v' && x.dev.type === 'compressor') return sev
  const avail = x.n.w - 6 - 9 - 10 - 8, head = sev + ' · '
  let t = short(x.alarm.title || '', props.o === 'h' ? 11 : x.dev.type === 'tank' ? 6 : 8)
  while (t && tw12(head + t) > avail) t = t.length > 2 ? t.slice(0, -2) + '…' : ''
  return t && t !== '…' ? head + t : sev
}
</script>

<template>
  <g class="tw-node" :class="[`tw-t-${x.dev.type}`, { 'tw-sel': selected, 'tw-has-alarm': x.alarm, 'tw-mini': x.n.mini }]"
     :transform="`translate(${x.n.x},${x.n.y})`" role="button" tabindex="0" :aria-label="label(x)" :aria-pressed="selected"
     @click="sel" @keydown="onKey">
    <rect class="tw-hit" :x="-x.n.w / 2 + 3" :y="-x.n.h / 2 + 2" :width="x.n.w - 6" :height="x.n.h - 4" rx="4" />
    <rect v-if="selected" class="tw-glow" :style="{ stroke: ({ good: 'var(--st-good)', warn: 'var(--st-warn)', crit: 'var(--st-crit)' })[x.v.cls] || 'var(--st-off)' }" :x="-x.n.w / 2 + 0.75" :y="-x.n.h / 2 - 0.25" :width="x.n.w - 1.5" :height="x.n.h + 0.5" rx="6.25" />
    <!-- 告警框：告警色 + 图标 + 级别（框扩到包住全部标签） -->
    <g v-if="x.alarm" class="tw-halo" :class="`tw-sev-${x.alarm.severity}`">
      <rect :x="-x.n.w / 2 + 3" :y="-x.n.h / 2 + 2" :width="x.n.w - 6" :height="x.n.h - 4" rx="4" />
      <g :transform="`translate(${-x.n.w / 2 + 12},${o === 'v' && x.dev.type === 'tank' ? x.n.h / 2 - 14 : o === 'h' && x.dev.type === 'header' ? -x.n.h / 2 - 8 : -x.n.h / 2 + 13})`">
        <path v-if="x.alarm.severity === 'warning'" class="tw-halo-ic" d="M0,-6 L6,5 L-6,5 Z" />
        <rect v-else-if="x.alarm.severity === 'critical'" class="tw-halo-ic" x="-5" y="-5" width="10" height="10" />
        <circle v-else class="tw-halo-ic tw-halo-ring" r="5" />
        <text class="tw-halo-t" x="10" y="4"><title>{{ SEV_NAME[x.alarm.severity] }} · {{ x.alarm.title }}</title>{{ haloText(x) }}</text>
      </g>
    </g>
    <Card v-if="x.card" :x="x" :o="o" />
    <component :is="NODES[x.dev.type]" v-else-if="NODES[x.dev.type]" :x="x" :o="o" :gw="gw" />
  </g>
</template>

<style src="./nodes.css"></style>
