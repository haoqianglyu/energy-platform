<script setup>
// 通用卡片（自动排布图和坐标式图共用，PR-5b 把两套合成一套）：配电箱 / 采集模块 / 网关 / 插座 / 多读数传感器，
// 以及没有专门图元的类型（冷机、冷却塔、分集水器、末端…）。左侧状态色竖条；名字 + 状态、读数（按卡高放得下几行放几行，最多 4 行）；
// 没有读数的末端区域画成窄条，条的上面空着时名字写在上面（x.n.top）
// 告警写在卡内最后一行（卡外会压到相邻设备 / 管线），全文在悬停提示和侧栏里
import Tile from './Tile.vue'
import StateIcon from '../StateIcon.vue'
import { fmtVal, tw, RUN_ROW, stText, SEV_NAME } from '../../../twin/state.js'
import { nodeProps, short, stLabel, fitText, wrapName, nameOf, estMark, lostSt, lostVal } from './common.js'

const props = defineProps(nodeProps)
const UNIT_W = 30   // 单位列宽（kWh / kPa / dBm / s 前）
const QSHORT = { BAD_OPEN: '断线', BAD_OVER: '超量程', STALE: '超时', PENDING: '未接入', BAD_COMM: '通讯失败', BAD_CONFIG: '配置错' }
const ICON = { panel: 'AP', module: 'AI', pump: 'P', gateway: 'GW', lora_gw: 'LG', plug: 'XS', sensor: 'TE', chiller: 'CH', tower: 'CT', water_header: 'WH', zone: 'AHU' }
// 坐标式图的卡片就是占位框本身；自动排布图的占位框四周留 6 / 5
const W = () => props.x.n.w - (props.x.n.flush ? 0 : 12), H = () => props.x.n.h - (props.x.n.flush ? 0 : 10)
const Y = { name: 19, row: 38, step: 16, foot: 9 }   // 名字、第一行读数的基线，行距，底边
const name = () => nameOf(props.x.dev) || ICON[props.x.dev.type] || ''
// 水泵 / 冷机 / 冷却塔（RUN_ROW）：后端按 run 测点判运行 / 停机（不进读数），卡里另起一行「运行状态」，读数取前 3 行
function rows() {
  const x = props.x, run = RUN_ROW.has(x.dev.type) && !x.n.flush   // 坐标式卡片右上角已写状态：不另起「运行状态」行，读数放满
  const fit = Math.floor((H() - Y.foot - Y.row - (x.alarm ? Y.step : 0)) / Y.step) + 1
  return (x.d?.values || []).filter((v) => v.key !== 'run' && v.key !== 'fault').slice(0, run ? 3 : 4).map((v) => ({
    k: v.key, label: v.label, unit: v.unit === 's 前' ? 's 前' : v.unit === '℃' ? '°C' : v.unit || '',
    text: v.value == null ? lostVal(x, v) || (QSHORT[v.quality] || '—') : typeof v.value === 'string' ? v.value : (estMark(v) ? '≈' : '') + fmtVal(v, v.unit === 'kW' && !x.n.flush ? 3 : undefined),
    bad: (v.value == null && !lostVal(x, v)) || ['BAD_OPEN', 'BAD_OVER'].includes(v.quality),
  })).concat(run ? [{ k: '_run', label: '运行状态', unit: '', text: lostSt(x, 0) || stLabel(x.v.label) || '—', bad: !['RUN', 'STOP'].includes(x.d?.state) }] : []).slice(0, Math.max(0, fit))
}
// 只有读数、没有运行状态的（「实测」）和没接数据的，不写状态字
const st = () => (['meas', 'nopoint', ''].includes(props.x.v.st) && ['实测', '无测点', '', undefined].includes(props.x.v.label) ? '' : lostSt(props.x, W() - 44 - tw(name(), 13)) || short(stText(stLabel(props.x.v.label)), 8))
const al = () => `${SEV_NAME[props.x.alarm.severity] || ''} · ${props.x.alarm.title || ''}`
</script>

<template>
  <!-- 没有读数的末端区域：窄的竖向接入条 + 名称（写在条外侧、两个接入口中间），不留空框 -->
  <template v-if="x.n.strip">
    <Tile :x="x" :w="x.n.w" :h="x.n.h" :rx="7" cls="tw-card tw-strip" />
    <text v-for="{ ln, i, a } in wrapName(name(), 92, 13).map((ln, i, a) => ({ ln, i, a }))" :key="i" class="tw-tag" :x="x.n.top ? 0 : x.n.strip === 'start' ? 14 : -14" :y="x.n.top ? -x.n.h / 2 - 10 - (a.length - 1 - i) * 16 : -3 + i * 16" :text-anchor="x.n.top ? 'middle' : x.n.strip">{{ ln }}</text>
  </template>
  <template v-else>
  <Tile :x="x" :w="W()" :h="H()" accent cls="tw-card">
    <g :transform="`translate(${-W() / 2 + 14},${-H() / 2})`">
      <text class="tw-tag" :y="Y.name"><title>{{ name() }}</title>{{ fitText(name(), W() - 24 - (st() ? tw(st()) + 20 : 0), 13) }}</text>
      <StateIcon v-if="st()" :st="x.v.st" :x="W() - 33 - tw(st())" :y="Y.name - 4" />
      <text v-if="st()" class="tw-st" :class="`st-${x.v.st}`" :x="W() - 24" :y="Y.name" text-anchor="end">{{ st() }}</text>
      <g v-for="(r, i) in rows()" :key="r.k" :transform="`translate(0,${Y.row + i * Y.step})`">
        <!-- 数值右对齐到固定位置、单位放固定宽度列左对齐：卡内各行数字右边缘对齐 -->
        <text class="tw-lbl"><title>{{ r.label }}</title>{{ fitText(r.label, W() - 40 - UNIT_W - tw(r.text || '') ) }}</text>
        <text class="tw-val-s" :class="{ 'tw-bad': r.bad }" :x="W() - 28 - UNIT_W" text-anchor="end">{{ r.text }}</text>
        <text v-if="!r.bad && r.unit" class="tw-unit" :x="W() - 24 - UNIT_W">{{ r.unit }}</text>
      </g>
      <template v-if="x.alarm">
        <StateIcon :sev="x.alarm.severity" :x="4" :y="H() - 14" />
        <text class="tw-st tw-al" :class="`tw-sev-${x.alarm.severity}`" x="12" :y="H() - 10"><title>{{ al() }}</title>{{ fitText(al(), W() - 40) }}</text>
      </template>
    </g>
  </Tile>
  </template>
</template>
