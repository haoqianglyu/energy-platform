<script setup>
// 角落图例：数据性质 + 状态形状 + 颜色语义（绿 / 黄 / 红只表示状态；物理量：压力蓝、功率紫、气量青）+ 管道动画含义
import KindBadge from './KindBadge.vue'
defineProps({ compact: Boolean, water: Boolean })   // water：水系统（冷站）——没有加载 / 卸载、压力 / 功率曲线，动画是水流
</script>

<template>
  <div class="twl" :class="{ 'twl-compact': compact }" aria-label="图例">
    <div class="twl-row"><KindBadge kind="measured" /><span>有测点的读数</span></div>
    <div class="twl-row"><KindBadge kind="estimated" /><span>由实测推算（无流量计）</span></div>
    <div class="twl-row"><KindBadge kind="illustrative" /><span>由状态推断，不是测量</span></div>
    <div class="twl-row twl-states">
      <span><i class="twl-i twl-dot twl-good"></i>{{ water ? '运行' : '加载 / 运行' }}</span>
      <span v-if="!water"><i class="twl-i twl-ring"></i>卸载</span>
      <span><i class="twl-i twl-sq"></i>停机</span>
      <span><i class="twl-i twl-off"></i>离线</span>
    </div>
    <div v-if="water" class="twl-row twl-states">
      <span class="twl-note"><i class="twl-flow"></i>水流动画（示意：只表示通断和方向，速度固定；颜色 = 介质，见工艺图左下）</span>
    </div>
    <div v-else class="twl-row twl-states">
      <span><i class="twl-line" style="background:var(--q-pressure)"></i>压力</span>
      <span><i class="twl-line" style="background:var(--q-power)"></i>功率</span>
      <span class="twl-note"><i class="twl-flow"></i>气流动画（示意：只表示通断和方向，速度固定）</span>
    </div>
  </div>
</template>

<style>
.twl{display:flex;flex-direction:column;gap:5px;font-size:12px;color:var(--ink-2);line-height:1.4}
.twl-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.twl-states{gap:4px 12px}
.twl-states span{display:inline-flex;align-items:center;gap:5px}
.twl-i{display:inline-block;width:9px;height:9px;flex-shrink:0}
.twl-dot{border-radius:50%;background:var(--st-good)}
.twl-ring{border-radius:50%;border:2px solid var(--st-warn)}
.twl-sq{background:var(--st-off);border-radius:1px}
.twl-off{border:1.5px dashed var(--st-off);border-radius:50%}
.twl-line{display:inline-block;width:14px;height:3px;border-radius:2px}
.twl-note{color:var(--muted)}
.twl-flow{display:inline-block;width:22px;height:2px;background:repeating-linear-gradient(90deg,var(--q-flow) 0 3px,transparent 3px 8px)}
.twl-compact{flex-direction:row;flex-wrap:wrap;gap:6px 14px}
.twl-compact .twl-row:not(.twl-states)>span:not(.tw-kb){display:none}
</style>
