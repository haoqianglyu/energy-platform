<script setup>
// 角落图例：状态形状（颜色 + 形状 + 文字）+ 管道。只在图上出现了才写的：状态未知、不知道有没有气、旁通、≈ 估算。
// 2D：空压站的管道写「有气，箭头是流向 / 没气」，冷站按本图用到的水列介质；没接数据的图元画虚线框，图例也画虚线框。
// 3D（is3d）：同一套 StateIcon（离线、无测点用 3D 标签上的说法），另加卸载的黄灯带（空压站）、告警地环、压力 / 功率色、气流动画说明
import { computed } from 'vue'
import StateIcon from './StateIcon.vue'
import { MEDIA, legendMedia, mapView, linkStates, primaryValue, isCard } from '../../twin/state.js'
const props = defineProps({ compact: Boolean, water: Boolean, layout: Object, is3d: Boolean, live: Object })   // water：水系统（冷站）——没有加载 / 卸载、压力 / 功率曲线
const media = computed(() => legendMedia(props.layout)), airOnly = computed(() => media.value.length === 1 && media.value[0] === 'air')
const devs = computed(() => (props.layout?.devices || []).filter((d) => d.view !== '3d').map((d) => mapView(d, props.live?.devices?.[d.id]).st))
const warned = computed(() => Object.values(props.live?.devices || {}).some((d) => d.alarm?.severity === 'warning'))
// 图上真写了估算的数才出「≈」：主读数是估的、变频机的负载百分数、多读数卡片里有估的（flow_est 这类只在侧栏里的不算）
const est = computed(() => (props.layout?.devices || []).some((dev) => { const d = props.live?.devices?.[dev.id]; if (!d || dev.view === '3d') return false
  const is = (v) => v?.kind === 'estimated' && v.value != null
  return is(primaryValue(dev, d)) || (dev.type === 'compressor' && d.state === 'RUN' && d.load_pct != null) || (isCard(dev) && d.values?.some(is)) }))
const pipes = computed(() => (props.live ? [...linkStates(props.layout, props.live).values()] : [])), flowing = computed(() => pipes.value.includes('on'))
const unk = computed(() => pipes.value.includes('unknown'))
const bypass = computed(() => (props.layout?.topology?.pipes || []).some((p) => p.bypass))
const ST = computed(() => (props.is3d
  ? [['run', '运行'], !props.water && ['unload', '卸载'], ['stop', '停机'], ['alarm', '告警'], ['offline', '离线'], ['nopoint', '无测点'], ['unknown', '状态未知']]
  : [['run', '运行'], !props.water && ['unload', '卸载'], ['stop', '停机'], ['alarm', '告警'], warned.value && ['warn', '警告'], ['offline', '断数'], ['nopoint', '未接数据'], devs.value.includes('unknown') && ['unknown', '状态未知']]).filter(Boolean))
</script>

<template>
  <div class="twl" :class="{ 'twl-compact': compact }" aria-label="图例">
    <div class="twl-row twl-states">
      <span v-for="[s, t] in ST" :key="s" :data-st="s"><i v-if="s === 'nopoint' && !is3d" class="twl-dash" aria-hidden="true"></i><svg v-else class="twl-svg" viewBox="-6 -6 12 12" aria-hidden="true"><StateIcon :st="s" /></svg>{{ t }}</span>
      <span v-if="est && !is3d" data-testid="twl-est">≈ 估算</span>
    </div>
    <div v-if="is3d" class="twl-row twl-states">
      <span v-if="!water" data-testid="twl-unload"><i class="twl-lamp"></i>机身灯带黄 = 卸载（在运行、不出气）</span>
      <span><i class="twl-gring"></i>脚下地环 = 告警（红：严重，黄：警告）</span>
      <template v-if="!water"><span><i class="twl-line" style="background:var(--q-pressure)"></i>压力</span><span><i class="twl-line" style="background:var(--q-power)"></i>功率</span></template>
      <span class="twl-note">管上白色短划线流动 = 有流量，白箭头 = 流向（示意：只表示通断和方向，速度固定）</span>
    </div>
    <div v-if="media.length" class="twl-row twl-states" data-testid="twl-pipes">
      <template v-if="airOnly && !is3d"><span><svg class="twl-pipe-on" viewBox="0 0 26 8" aria-hidden="true"><path class="c" d="M3,4H23" /><path class="w" d="M11,1.6L14,4L11,6.4" /></svg>有气，箭头是流向</span><span><i class="twl-pipe twl-idle"></i>没气</span></template>
      <template v-else><span v-for="m in media" :key="m"><i class="twl-pipe" :class="`tsc-${m}`"></i>{{ MEDIA[m] }}</span>
        <span><i class="twl-pipe twl-idle"></i>{{ is3d ? '未流动' : '没水' }}</span><span v-if="!is3d && flowing">箭头是流向</span></template>
      <template v-if="!is3d"><span v-if="unk"><i class="twl-dots"></i>不知道有没有{{ airOnly ? '气' : '水' }}</span><span v-if="bypass"><i class="twl-bp"></i>旁通（常闭）</span></template>
    </div>
  </div>
</template>

<style>
.twl{display:flex;flex-direction:column;gap:5px;font-size:12px;color:var(--ink-2);line-height:1.4}
.twl-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.twl-states{gap:4px 12px}
.twl-states span{display:inline-flex;align-items:center;gap:5px}
.twl-svg{width:12px;height:12px;flex-shrink:0}
.twl-lamp{display:inline-block;width:14px;height:4px;border-radius:2px;background:var(--st-warn);flex-shrink:0}
.twl-gring{display:inline-block;width:14px;height:7px;border-radius:50%;border:2px solid var(--st-crit);flex-shrink:0}
.twl-line{display:inline-block;width:14px;height:3px;border-radius:2px}
.twl-pipe{display:inline-block;width:22px;height:6px;border-radius:3px;background:var(--m);box-shadow:0 0 0 1px var(--me,color-mix(in srgb,var(--m) 68%,#000))}
.twl-pipe.twl-idle{background:var(--tw-idle);box-shadow:0 0 0 1px var(--tw-idle-edge)}
.twl-pipe-on{width:26px;height:8px;flex-shrink:0;--m:var(--tw-air);--me:var(--tw-air-edge)}.twl-pipe-on path{fill:none;stroke-linecap:round;stroke-linejoin:round}.twl-pipe-on .c{stroke:var(--m);stroke-width:6}.twl-pipe-on .w{stroke:#fff;stroke-width:1.6}
.twl-dots{display:inline-block;width:22px;height:6px;background:repeating-linear-gradient(90deg,var(--tw-idle-edge) 0 2.5px,transparent 2.5px 6.5px);flex-shrink:0}
.twl-bp{display:inline-block;width:22px;border-top:2px dashed var(--tw-idle-edge);flex-shrink:0}
.twl-dash{display:inline-block;width:16px;height:11px;border-radius:3px;border:1.25px dashed var(--tw-line);background:var(--tw-tile-dim);flex-shrink:0}
.twl-note{color:var(--muted)}
.twl-compact{flex-direction:row;flex-wrap:wrap;gap:6px 14px}
</style>
