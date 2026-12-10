<script setup>
// 角落图例：数据性质 + 状态形状（颜色 + 形状 + 文字）+ 管道介质。介质只列本图实际用到的（空压站不出冷冻水 / 冷却水，PR-5b 验收 2）。
// 2D（界面设计 3.4）：运行 / 停机 / 告警 / 离线 / 无测点五种；3D 仍是加载 / 卸载 / 停机 / 离线和压力、功率色（is3d）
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
    <div v-if="is3d" class="twl-row twl-states">
      <span><i class="twl-i twl-dot twl-good"></i>{{ water ? '运行' : '加载 / 运行' }}</span>
      <span v-if="!water"><i class="twl-i twl-ring"></i>卸载</span>
      <span><i class="twl-i twl-sq"></i>停机</span>
      <span><i class="twl-i twl-off"></i>离线</span>
      <template v-if="!water"><span><i class="twl-line" style="background:var(--q-pressure)"></i>压力</span><span><i class="twl-line" style="background:var(--q-power)"></i>功率</span></template>
      <span class="twl-note">{{ water ? '水流' : '气流' }}动画（示意：只表示通断和方向，速度固定）</span>
    </div>
    <div v-else class="twl-row twl-states">
      <span v-for="[s, t] in ST" :key="s"><svg class="twl-svg" viewBox="-6 -6 12 12" aria-hidden="true"><StateIcon :st="s" /></svg>{{ t }}</span>
    </div>
    <div v-if="media.length && !is3d" class="twl-row twl-states">
      <span v-for="m in media" :key="m"><i class="twl-pipe" :class="`tsc-${m}`"></i>{{ MEDIA[m] }}</span>
      <span><i class="twl-pipe twl-idle"></i>未流动</span>
      <span v-if="band"><i class="twl-band"></i>压力带（加载 — 卸载）</span>
      <span class="twl-note">管内白色短划线流动 = 有流量（示意：只表示通断和方向，速度固定）</span>
    </div>
  </div>
</template>

<style>
.twl{display:flex;flex-direction:column;gap:5px;font-size:12px;color:var(--ink-2);line-height:1.4}
.twl-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.twl-states{gap:4px 12px}
.twl-states span{display:inline-flex;align-items:center;gap:5px}
.twl-svg{width:12px;height:12px;flex-shrink:0}
.twl-i{display:inline-block;width:9px;height:9px;flex-shrink:0}
.twl-dot{border-radius:50%;background:var(--st-good)}
.twl-ring{border-radius:50%;border:2px solid var(--st-warn)}
.twl-sq{background:var(--st-off);border-radius:1px}
.twl-off{border:1.5px dashed var(--st-off);border-radius:50%}
.twl-line{display:inline-block;width:14px;height:3px;border-radius:2px}
.twl-pipe{display:inline-block;width:22px;height:6px;border-radius:3px;background:var(--m);box-shadow:0 0 0 1px var(--me,color-mix(in srgb,var(--m) 68%,#000))}
.twl-pipe.twl-idle{background:var(--tw-idle);box-shadow:0 0 0 1px var(--tw-idle-edge)}
.twl-band{display:inline-block;width:8px;height:14px;border-radius:2px;background:color-mix(in srgb,var(--q-pressure) 30%,transparent);border-block:1px solid var(--q-pressure)}
.twl-note{color:var(--muted)}
.twl-compact{flex-direction:row;flex-wrap:wrap;gap:6px 14px}
.twl-compact .twl-row:not(.twl-states)>span:not(.tw-kb){display:none}
</style>
