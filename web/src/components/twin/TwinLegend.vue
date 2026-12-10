<script setup>
// 角落图例：数据性质 + 状态形状（颜色 + 形状 + 文字）+ 管道介质。介质只列本图实际用到的（空压站不出冷冻水 / 冷却水，PR-5b 验收 2）。
// 状态六种（运行 / 停机 / 告警 / 离线 / 无测点 / 状态未知）2D、3D 同一套 StateIcon 和文字（界面设计 3.4，3D 方案 §2.5）；
// 3D（is3d）另加：卸载的黄灯带（空压站）、告警地环、压力 / 功率色、气流动画说明
import { computed } from 'vue'
import KindBadge from './KindBadge.vue'
import StateIcon from './StateIcon.vue'
import { MEDIA, legendMedia } from '../../twin/state.js'
const props = defineProps({ compact: Boolean, water: Boolean, layout: Object, is3d: Boolean })   // water：水系统（冷站）——没有加载 / 卸载、压力 / 功率曲线
const media = computed(() => legendMedia(props.layout))
const band = computed(() => (props.layout?.devices || []).some((d) => d.band))
const ST = [['run', '运行'], ['stop', '停机'], ['alarm', '告警'], ['offline', '离线'], ['nopoint', '无测点'], ['unknown', '状态未知']]
</script>

<template>
  <div class="twl" :class="{ 'twl-compact': compact }" aria-label="图例">
    <div class="twl-row"><KindBadge kind="measured" /><span>有测点的读数</span></div>
    <div class="twl-row"><KindBadge kind="estimated" /><span>由实测推算（无流量计）</span></div>
    <div class="twl-row"><KindBadge kind="illustrative" /><span>由状态推断，不是测量</span></div>
    <div class="twl-row twl-states">
      <span v-for="[s, t] in ST" :key="s" :data-st="s"><svg class="twl-svg" viewBox="-6 -6 12 12" aria-hidden="true"><StateIcon :st="s" /></svg>{{ t }}</span>
    </div>
    <div v-if="is3d" class="twl-row twl-states">
      <span v-if="!water" data-testid="twl-unload"><i class="twl-lamp"></i>机身灯带黄 = 卸载（在运行、不出气）</span>
      <span><i class="twl-gring"></i>脚下地环 = 告警（红：严重，黄：警告）</span>
      <template v-if="!water"><span><i class="twl-line" style="background:var(--q-pressure)"></i>压力</span><span><i class="twl-line" style="background:var(--q-power)"></i>功率</span></template>
      <span class="twl-note">管上白色短划线流动 = 有流量，白箭头 = 流向（示意：只表示通断和方向，速度固定）</span>
    </div>
    <div v-if="media.length" class="twl-row twl-states">
      <span v-for="m in media" :key="m"><i class="twl-pipe" :class="`tsc-${m}`"></i>{{ MEDIA[m] }}</span>
      <span><i class="twl-pipe twl-idle"></i>未流动</span>
      <span v-if="band && !is3d"><i class="twl-band"></i>压力带（加载 — 卸载）</span>
      <span v-if="!is3d" class="twl-note">管内白色短划线流动 = 有流量（示意：只表示通断和方向，速度固定）</span>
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
.twl-band{display:inline-block;width:8px;height:14px;border-radius:2px;background:color-mix(in srgb,var(--q-pressure) 30%,transparent);border-block:1px solid var(--q-pressure)}
.twl-note{color:var(--muted)}
.twl-compact{flex-direction:row;flex-wrap:wrap;gap:6px 14px}
.twl-compact .twl-row:not(.twl-states)>span:not(.tw-kb){display:none}
</style>
