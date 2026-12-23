<script setup>
// 图元底板（界面设计 3.3 / 3.4）：圆角浅底卡片 + 1.5 px 淡影；没接数据虚线；断数铺斜纹（.tw-hatch，图案在 TwinNode 之外由两个渲染器的 <HatchDef> 给）；严重 / 警告 = 告警色描边 + 外圈淡光晕 + 右上角感叹号圆标（提示级不描边）。
// accent：左侧 3 px 状态色竖条（空压机、冷干机、通用卡片）。cx / cy：底板中心（相对图元中心）
import StateIcon from '../StateIcon.vue'
defineProps({ x: { type: Object, required: true }, w: Number, h: Number, rx: { type: Number, default: 10 }, cx: { type: Number, default: 0 }, cy: { type: Number, default: 0 },
  accent: Boolean, badge: { type: Boolean, default: true }, cls: String })
</script>

<template>
  <g :transform="cx || cy ? `translate(${cx},${cy})` : null">
    <rect v-if="x.alarm && x.alarm.severity !== 'info'" class="tw-halo" :class="`tw-sev-${x.alarm.severity}`" :x="-w / 2 - 4" :y="-h / 2 - 4" :width="w + 8" :height="h + 8" :rx="rx + 4" />
    <rect class="tw-lift" :x="-w / 2" :y="-h / 2 + 1.5" :width="w" :height="h" :rx="rx" />
    <rect class="tw-tile" :class="[cls, { dashed: x.v.st === 'nopoint' }, x.alarm && `al-${x.alarm.severity}`]" :x="-w / 2" :y="-h / 2" :width="w" :height="h" :rx="rx" />
    <rect v-if="x.v.st === 'offline'" class="tw-hatch" :x="-w / 2" :y="-h / 2" :width="w" :height="h" :rx="rx" />
    <rect v-if="accent" class="tw-accent" :class="`st-${x.alarm?.severity === 'critical' ? 'alarm' : x.alarm?.severity === 'warning' ? 'warn' : x.v.st}`" :x="-w / 2 + 5" :y="-h / 2 + 10" width="3" :height="h - 20" rx="1.5" />
    <slot />
    <!-- 手机合并行的小图标没有字：提示级告警标在角上 -->
    <StateIcon v-if="x.n?.mini && x.alarm?.severity === 'info'" sev="info" :x="w / 2" :y="-h / 2" />
    <g v-if="x.alarm && x.alarm.severity !== 'info' && badge" :transform="`translate(${w / 2 - 3},${-h / 2 + 3})`"><circle class="tw-badge" :class="`tw-sev-${x.alarm.severity}`" r="8" /><path class="tw-badge-ink" d="M0,-4v4.6M0,3.6v.2" /></g>
  </g>
</template>
