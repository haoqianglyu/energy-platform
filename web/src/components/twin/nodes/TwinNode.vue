<script setup>
// 一台设备的 2D 图元（可点选）：点选区（悬停淡底、选中 / 键盘焦点 = 选中框）+ 按类型的图元（nodes/*.vue）。
// 自动排布图（TwinProcess2D）和坐标式图（TwinSchematic2D）都用它；x 的形状见 common.js。
// 告警不再画在占位框上沿（会压到别的图元，PR-5b 验收 1）：图元本身告警色描边 + 光晕 + 感叹号圆标，原因写在状态行（Lbl.vue）
import { fmtVal, SEV_NAME } from '../../../twin/state.js'
import { stLabel } from './common.js'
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
import Pump from './Pump.vue'
import Flowmeter from './Flowmeter.vue'
import Joint from './Joint.vue'

const props = defineProps({ x: { type: Object, required: true }, o: { type: String, default: 'h' }, selected: Boolean, held: Boolean })   // held：连不上平台、画的是最后一包读数
const emit = defineEmits(['select'])
// 有专门图元的类型（和 state.js 的 DRAWN_TYPES 一致）；x.card 为真的一律按通用卡片画；坐标式图的泵 / 流量计按 x.kind
const NODES = { compressor: Compressor, tank: Tank, filter: Filter, dryer: Dryer, header: Header, workshop: Workshop,
  controller: Controller, sensor: Sensor, regulator: Regulator, vent: Vent, pump: Pump, fm: Flowmeter, joint: Joint }
const sel = () => emit('select', props.x.dev.id)
const onKey = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); sel() } }
const lastOf = (x) => (x.pv?.value == null && x.pv?.last?.value != null ? `，上次 ${fmtVal({ ...x.pv, value: x.pv.last.value })} ${x.pv.unit || ''}` : '')
const label = (x) => `${props.held ? '最后读数，' : ''}${x.dev.name}${x.dev.tag ? ' ' + x.dev.tag : ''}${stLabel(x.v.label) ? '：' + stLabel(x.v.label) : ''}${x.pv ? '，' + fmtVal(x.pv) + ' ' + (x.pv.unit || '') : ''}${lastOf(x)}${x.alarm ? `，${SEV_NAME[x.alarm.severity] || ''}告警：${x.alarm.title}` : ''}`
</script>

<template>
  <g class="tw-node" :class="[`tw-t-${x.dev.type}`, `st-${x.v.st || 'none'}`, { 'tw-sel': selected, 'tw-has-alarm': x.alarm, 'tw-mini': x.n.mini, 'tw-turned': x.rot && o === 'v' }]"
     :transform="`translate(${x.n.x},${x.n.y})`" :data-id="x.dev.id" role="button" tabindex="0" :aria-label="label(x)" :aria-pressed="selected"
     @click="sel" @keydown="onKey">
    <rect class="tw-hit" :x="-(x.n.lw || x.n.w) / 2 + 2" :y="-(x.n.up ?? x.n.h / 2) + 2" :width="(x.n.lw || x.n.w) - 4" :height="x.n.h - 4" rx="10" />
    <component :is="x.kind ? NODES[x.kind] : x.card ? Card : NODES[x.dev.type]" v-if="x.kind || x.card || NODES[x.dev.type]" :x="x" :o="o" />
    <!-- 选中 / 焦点框画在图元之上：坐标式卡片和占位框一样大（flush），画在下面会被卡片整块盖住 -->
    <rect v-if="x.n.flush" class="tw-ring" :x="-x.n.w / 2 - 3" :y="-x.n.h / 2 - 3" :width="x.n.w + 6" :height="x.n.h + 6" rx="13" />
  </g>
</template>

<style src="./nodes.css"></style>
